"""Chạy thử một hồ sơ repo trên bản chép sạch, rồi thử sai: cài lỗi vào và đòi bước kiểm phải báo đỏ.

Mọi lệnh chạy qua đúng bộ chạy mà run thật dùng (`VerificationRunner`, `start_app`, `run_selected_tests`), nên hồ sơ đạt
ở đây thì chạy được trong run. Thứ tự đi từ việc không cần gì tới việc cần nhiều thứ. Unit test và bước kiểm không khai
`needs` được chạy khi chưa bật database, nên khai thiếu sẽ lộ ra ngay.

    `check_repo_profile` → chép repo → `compare` → `_Trial.run` → từng hàm cùng tên với việc trong hồ sơ

Mỗi điều kiểm là một dòng trong `runs/<mã lần kiểm>/report.json`. File được ghi lại sau mỗi dòng, nên mở ra lúc đang
chạy cũng xem được. Bản chép và database bị xóa khi xong.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.request import urlopen
from uuid import uuid4

from ...agents.design.trace import route_inventory
from ...core.config import Settings
from ...core.errors import HarnessError
from ...core.process import find_codex, run_bounded
from ...profiles import RepoProfile, get_language_profile
from ...storage.runtime import RuntimeStore
from ...verification.policy import VerificationStagePolicy
from ...verification.registry import PROFILED_FIXED_ENV, allowed_environment
from ...verification.runner import VerificationResult, VerificationRunner, run_database_port, run_scoped_env
from ...verification.unit_report import missing_new_module
from ..execution.engine.e2e import database_client, fresh_run_database, run_selected_tests
from ..execution.qa.copies import _port_free, _resolve, _stop, pick_ports, start_app
from ..execution.qa.evidence import _report_specs
from .compare import compare, unit_roots

LOST_TEST_FIRST = "Repo không dùng được bước viết test trước code"  # đầu một dòng trong `notes`
_FAILURES = (HarnessError, OSError, ValueError, KeyError, subprocess.TimeoutExpired)
# Một dòng sai kiểu cho từng ngôn ngữ, để xem bước kiểm tĩnh có soi tới từng thành phần không.
_TYPE_ERROR = {"typescript_v1": 'export const sdlcProbe: number = "text";\n'}
# Đếm số dòng và ghi tên cột của mọi bảng trong database Harness cấp. Bảng ngoài schema public có tên "schema.bảng".
_TABLES_SCRIPT = """
const { Client } = require("pg");
const client = new Client({ connectionString: process.env.DATABASE_URL, connectionTimeoutMillis: 5000 });
(async () => {
  await client.connect();
  const found = await client.query(`SELECT table_schema AS folder, table_name AS name, array_agg(column_name::text) AS columns
    FROM information_schema.columns WHERE table_schema NOT IN ('pg_catalog', 'information_schema') GROUP BY 1, 2`);
  const tables = {};
  for (const { folder, name, columns } of found.rows) {
    const from = client.escapeIdentifier(folder) + "." + client.escapeIdentifier(name);
    const { rows } = await client.query("SELECT count(*)::int AS total FROM " + from);
    tables[folder === "public" ? name : folder + "." + name] = { rows: rows[0].total, columns };
  }
  await client.end();
  console.log(JSON.stringify(tables));
})().catch(error => { console.error(String(error)); process.exit(1); });
"""
# Mở trang web và ghi lại từng lời gọi dữ liệu của trang: địa chỉ, và có được trả lời không.
_CALLS_SCRIPT = """
const { chromium } = require("@playwright/test");
(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  const calls = {};
  const note = (request, answered) => {
    if (["xhr", "fetch"].includes(request.resourceType())) calls[request.url()] = answered;
  };
  page.on("response", response => note(response.request(), response.status() < 500));
  page.on("requestfailed", request => note(request, false));
  await page.goto(process.argv[1]);
  await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => undefined);
  await browser.close();
  console.log(JSON.stringify(calls));
})().catch(error => { console.error(String(error)); process.exit(1); });
"""
_BROWSER_PROBE = """import { expect, test } from "@playwright/test";

test("sdlc probe passes", async ({ page }) => {
  await page.goto(process.env.SDLC_QA_WEB_URL!);
  await expect(page.locator("body")).toBeAttached();
});

test("sdlc probe fails", async ({ page }) => {
  await page.goto(process.env.SDLC_QA_WEB_URL!);
  expect("right").toBe("wrong");
});
"""


def require_check_tools(settings: Settings, *, database: bool, sandbox: bool) -> None:
    """Máy thiếu Docker hoặc Codex thì báo lỗi ngay, không tính là hồ sơ sai."""

    if database and run_bounded(_resolve(("docker", "info")), cwd=str(settings.repo_root), env=allowed_environment(),
                                timeout=60).returncode:
        raise HarnessError("repo_profile_check_unavailable", "Docker does not answer; the database needs it.")
    if sandbox and find_codex() is None:
        raise HarnessError("repo_profile_check_unavailable", "Codex CLI was not found; the unit adapter needs its sandbox.")


def require_browser(root: Path) -> None:
    """Repo đã cài xong mà máy chưa có đúng bản Chromium của nó thì báo lỗi của máy: agent sửa hồ sơ cũng không có thêm
    trình duyệt."""

    done = run_bounded(_resolve(("node", "-e", "console.log(require('@playwright/test').chromium.executablePath())")),
                       cwd=str(root), env=allowed_environment(), timeout=60)
    browser = done.stdout.strip()
    if not done.returncode and browser and not Path(browser).is_file():
        raise HarnessError("repo_profile_check_unavailable", f"This machine lacks the browser of the repo's Playwright "
                           f"({browser}). Run `npx playwright install chromium` in the repo, then start again.")


def check_repo_profile(settings: Settings, *, repo: Path, profile: RepoProfile, ref: str = "HEAD",
                       run_id: str | None = None) -> dict[str, object]:
    """Kiểm `profile` trên commit `ref` của `repo`. Báo cáo có `ok` đúng khi mọi việc có lệnh đều đạt cả hai phần thử.

    `can_run` chỉ đúng khi hồ sơ còn đủ các việc run cần. `run_id` là mã lần kiểm do `_free_id` cấp, khi nơi gọi cần
    biết trước để theo dõi báo cáo."""

    store = RuntimeStore(repo_root=settings.repo_root, runtime_root=settings.runtime_root)
    require_check_tools(settings, database=profile.database is not None,
                        sandbox=bool(profile.unit and profile.unit.adapter_source))
    try:
        commit = _git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()
    except _FAILURES as exc:
        raise HarnessError("repo_profile_check_invalid", f"No commit {ref!r} in {repo}: {exc}") from exc
    run_id = run_id or _free_id("check")
    # Thư mục tạm có đường dẫn ngắn: node_modules nằm sâu trong runtime sẽ vượt 260 ký tự của Windows.
    with tempfile.TemporaryDirectory(prefix="sdlc-", ignore_cleanup_errors=True) as folder:
        root = Path(folder).resolve() / "repo"
        _git(repo, "clone", "--quiet", "--no-checkout", str(repo.resolve()), str(root))
        _git(root, "checkout", "--quiet", "--detach", commit)
        trial = _Trial(root, store, run_id, profile, commit)
        for function, problem in compare(profile, root, trial.tracked):
            trial.row(function, "Đối chiếu: khớp với repo", problem)
        if not trial.rows:
            trial.row("profile", "Đối chiếu: khớp với repo")
            trial.run()
        return trial.save(finished=True)


def _git(root: Path, *args: str) -> str:
    done = run_bounded(_resolve(("git", *args)), cwd=str(root), env=allowed_environment(), timeout=300)
    if done.returncode:
        raise ValueError(f"git {args[0]}: {done.stderr.strip()[-600:]}")
    return done.stdout


def _free_id(kind: str) -> str:
    """Mã mới mà cổng Postgres tính từ nó đang trống. Windows giữ riêng một số dải cổng."""

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return next(name for name in (f"{kind}_{stamp}_{uuid4().hex[:8]}" for _ in range(100))
                if _port_free(run_database_port(name)))


def _output(result) -> str:
    """Lý do và phần cuối của output, đủ để biết lệnh hỏng vì sao."""

    return f"{result.reason}\n{(result.stdout + chr(10) + result.stderr).strip()[-1500:]}".strip()


def _red_tests(files) -> list[str]:
    return [f"{item['path']}: {row['name']}" for item in files for row in item["tests"] if row["status"] == "failed"] + [
        f"{item['path']}: không nạp được" for item in files if item.get("load_error")]


def _sample_problem(kind: str, item: dict | None, name: str, missing: set[str]) -> str:
    """Kết quả đọc được của một file mẫu sai ở đâu, rỗng là đúng. `item` là None khi báo cáo không có file đó."""

    tests, unresolved = (item["tests"], item.get("unresolved", [])) if item else ([], [])
    unloaded = bool(item and item.get("load_error"))
    status = next((row["status"] for row in tests if name in row["name"]), None)
    ok, wanted = {
        "syntax": (unloaded and not unresolved, "file không nạp được, và không nêu file nào bị thiếu"),
        "missing_file": (unloaded and len(unresolved) == 1 and missing_new_module(unresolved, missing),
                         f"file không nạp được, và unresolved nêu đúng file bị thiếu ({min(missing)})"),
        "setup": (unloaded or status == "failed", "test hỏng hoặc file không nạp được, không được là bỏ qua"),
        "empty": (all(row["status"] != "passed" for row in tests), "không có test nào đạt"),
    }.get(kind, (status == kind, f"test có trạng thái {kind}"))
    return "" if ok else f"cần: {wanted}; đọc được: {json.dumps(item, ensure_ascii=False)[:600]}"


class _Trial:
    """Một lần kiểm: bản chép của repo, database riêng và báo cáo."""

    def __init__(self, root: Path, store: RuntimeStore, run_id: str, profile: RepoProfile, commit: str):
        self.root, self.store, self.run_id, self.profile, self.commit = root, store, run_id, profile, commit
        self.policy = VerificationStagePolicy(profile)
        self.tracked = [path for path in _git(root, "ls-files", "-z").split("\0") if path]
        self.rows: list[dict[str, str]] = []
        self.notes: list[str] = []  # điều chủ dự án nên biết nhưng không làm hồ sơ trượt
        self.test_first = profile.unit is not None  # False: repo không dùng được bước viết test trước code

    def row(self, function: str, check: str, problem: str = "", *, skipped: bool = False) -> bool:
        """Ghi một điều đã kiểm; `problem` rỗng là đạt."""

        status = "skipped" if skipped else "failed" if problem else "passed"
        self.rows.append({"function": function, "check": check, "status": status, **({"detail": problem} if problem else {})})
        self.save()
        return status == "passed"

    def save(self, *, finished: bool = False) -> dict[str, object]:
        path = self.store.run_dir(self.run_id) / "report.json"
        ok = finished and all(row["status"] == "passed" for row in self.rows)
        report = {
            "ok": ok, "finished": finished, "can_run": ok and not self.profile.missing_for_run,
            "missing_for_run": list(self.profile.missing_for_run), "test_first": self.test_first,
            "profile_id": self.profile.project.profile_id, "profile_digest": self.profile.digest, "commit": self.commit,
            "rows": self.rows, "notes": self.notes, "report": self.store.relative(path),
        }
        self.store._write_json(path, report)
        return report

    def run(self) -> None:
        """Chạy mọi việc. Việc này hỏng không chặn việc khác, trừ khi việc kia cần nó."""

        profile = self.profile
        if profile.install and not self.prove("install", self.install):
            return
        if profile.app or profile.browser_tests:
            require_browser(self.root)
        if profile.static_check:
            self.prove("static_check", self.static_check)
        if profile.unit and not profile.unit.needs_database:
            self.prove("unit", self.unit)
        self.checks(needs_database=False)
        later = [("unit", self.unit)] if profile.unit and profile.unit.needs_database else []
        later += [("checks", lambda: self.checks(needs_database=True))] if any(check.needs_database for check in profile.checks) else []
        later += [("app", self.app)] if profile.app else []
        later += [("browser_tests", self.browser_tests)] if profile.browser_tests else []
        try:
            ready = profile.database is None or self.prove("database", self.database)
            for function, action in later:
                if ready:
                    self.prove(function, action)
                else:
                    self.row(function, "Chạy thử", "chưa thử được vì database chưa chạy", skipped=True)
        finally:
            if profile.database:
                self.stages("cleanup")

    def prove(self, function: str, action: Callable[[], object]) -> bool:
        """Chạy một việc; trả True khi mọi dòng nó ghi đều đạt."""

        before = len(self.rows)
        try:
            action()
        except _FAILURES as exc:
            self.row(function, "Chạy thử: chạy tới cùng", str(exc) or type(exc).__name__)
        return all(row["status"] == "passed" for row in self.rows[before:])

    def stages(self, *stage_ids: str, run_id: str | None = None, profile: RepoProfile | None = None, **options) -> VerificationResult:
        return VerificationRunner().run_harness_stages(
            target_path=self.root, run_id=run_id or self.run_id, stage_ids=stage_ids,
            verification_policy=VerificationStagePolicy(profile) if profile else self.policy, **options)

    @contextmanager
    def planted(self, files: dict[str, str]) -> Iterator[None]:
        """Đặt tạm các file vào bản chép, xong thì xóa."""

        try:
            for path, text in files.items():
                (self.root / path).write_text(text, encoding="utf-8")
            yield
        finally:
            for path in files:
                (self.root / path).unlink(missing_ok=True)

    @contextmanager
    def broken(self) -> Iterator[None]:
        """Thêm một dòng sai cú pháp vào cuối mọi file agent được sửa, xong thì trả lại như cũ.

        Trừ file mà bước cài và bước sinh mã đọc, ví dụ schema.prisma: hỏng thì hai bước đó đỏ trước, lệnh kiểm chưa kịp chạy."""

        roots = tuple(f"{root}/" for component in self.profile.project.components for root in component.editable_roots)
        kept = {name for job in (self.profile.install, self.profile.generate) if job for name in (job.trigger, *job.inputs)}
        files = {path: path.read_bytes() for path in (self.root / name for name in self.tracked
                                                      if name.startswith(roots) and name not in kept) if path.is_file()}
        try:
            for path, data in files.items():
                if b"\0" not in data:  # bỏ qua ảnh và file nhị phân khác
                    path.write_bytes(data + b"\n= sdlc probe (;\n")
            yield
        finally:
            for path, data in files.items():
                path.write_bytes(data)

    # Các hàm dưới đây cùng tên với việc trong hồ sơ. Phần đầu là Chạy thử, phần sau là Thử sai.

    def install(self) -> None:
        for function, preparation in (("install", "dependency_setup"), ("generate", "generated_source_setup")):
            if not getattr(self.profile, function):
                continue
            result, = VerificationRunner().prepare_worktree(
                target_path=self.root, run_id=self.run_id, verification_policy=self.policy, preparation_ids=(preparation,))
            if not self.row(function, "Chạy thử: lệnh chạy xong", "" if result.status == "passed" else _output(result)):
                return
            stray = _git(self.root, "status", "--porcelain")
            self.row(function, "Chạy thử: không để lại file lạ trong repo", stray and f"git status:\n{stray[:1500]}")

    def static_check(self) -> None:
        result = self.stages("typecheck")
        if not self.row("static_check", "Chạy thử: repo đang xanh", "" if result.status == "passed" else _output(result)):
            return
        language = self.profile.project.language_profile_id
        suffixes = get_language_profile(language).source_suffixes
        for component in self.profile.project.components:
            source = next((path for root in component.editable_roots for path in self.tracked
                           if path.startswith(f"{root}/") and path.endswith(suffixes)), None)
            if source is None:
                self.notes.append(f"Thành phần {component.component_id} chưa có file mã nguồn nào, nên không thử kiểm tĩnh ở đó.")
                continue
            probe = f"{PurePosixPath(source).parent}/sdlc_probe_{uuid4().hex[:8]}{PurePosixPath(source).suffix}"
            with self.planted({probe: _TYPE_ERROR[language]}):
                result = self.stages("typecheck")
            named = PurePosixPath(probe).name in result.stdout + result.stderr
            self.row("static_check", f"Thử sai: lỗi kiểu ở thành phần {component.component_id} phải bị bắt",
                     f"vẫn xanh khi {probe} sai kiểu" if result.status == "passed"
                     else "" if named else f"báo đỏ nhưng không nêu {probe}\n{_output(result)}")

    def _unit(self, file: str | None = None):
        result = self.stages("unit", report_unit_tests=True, unit_file=file)
        if not result.stage_results:
            raise ValueError(_output(result))
        return result.stage_results[-1]

    def unit(self) -> None:
        unit = self.profile.unit
        stage = self._unit()
        if stage.status != "passed":
            first, stage = stage, self._unit()
            if stage.status == "passed":
                self.notes.append("Unit test đỏ lần đầu, chạy lại thì xanh: " + "; ".join(_red_tests(first.unit_files) or [first.reason]))
        passed = sum(status == "passed" for rows in (stage.unit_tests or {}).values() for _, status in rows)
        problem = ("; ".join(_red_tests(stage.unit_files)[:20]) + "\n" + _output(stage) if stage.status != "passed"
                   else "" if passed else "không có test nào đạt")
        if not self.row("unit", "Chạy thử: test có sẵn đều xanh", problem):
            return
        existing = set(stage.unit_tests)
        if ignored := sorted(path for path in self.tracked if path.endswith(unit.suffixes) and path not in existing):
            self.notes.append(f"File unit test không được chạy: {', '.join(ignored)}")
        if not unit.samples:
            self.row("unit", "Thử sai: đọc đúng kết quả các file mẫu", "hồ sơ chưa có unit.samples")
            return

        token, folder = uuid4().hex[:8], unit.sample_folder
        name, missing = f"sdlc probe {token}", f"sdlc-missing-{token}"
        absent = {f"{folder}/{missing}{suffix}" for suffix in get_language_profile(self.profile.project.language_profile_id).source_suffixes}
        paths = {kind: f"{folder}/sdlc-probe-{token}-{kind.replace('_', '-')}{unit.suffixes[0]}" for kind, _ in unit.samples}
        files = {paths[kind]: text.replace("{name}", name).replace("{missing}", missing) for kind, text in unit.samples}
        for kind, path in paths.items():
            with self.planted({path: files[path]}):
                stage = self._unit(path)
            item = next((item for item in stage.unit_files if item["path"] == path), None)
            refused = stage.unit_tests is None and stage.unit_load_error is None  # báo cáo trái luật mã thoát, hoặc thiếu file
            if kind == "empty":
                problem = "file không có test mà vẫn được tính là đạt" if stage.status == "passed" else ""
            else:
                problem = "\n".join(filter(None, (_sample_problem(kind, item, name, absent), _output(stage) if refused else "")))
            if kind == "missing_file" and problem:  # vẫn dùng được repo, chỉ mất bước viết test trước
                self.test_first = False
                self.notes.append(f"{LOST_TEST_FIRST}. File mẫu {kind}: {problem}")
                del files[path]
                continue
            self.row("unit", f"Thử sai: file mẫu {kind} chạy riêng", problem)

        # Đặt một test đúng vào từng chỗ của vùng sửa. Chỗ hồ sơ khai thì test phải chạy, cả khi chạy riêng lẫn chạy tất cả.
        declared = [(folder, suffix) for folder, ends in unit.folders for suffix in ends]
        places = {(folder, suffix): f"{folder}/sdlc-probe-{token}-place{suffix}"
                  for folder, suffix in dict.fromkeys((*declared, *((root, end) for root in unit_roots(self.profile) for end in unit.suffixes)))}
        extra = dict.fromkeys(places.values(), dict(unit.samples)["passed"].replace("{name}", name))
        unheard = {}
        for place in declared:
            with self.planted({places[place]: extra[places[place]]}):
                items = self._unit(places[place]).unit_files
            if _sample_problem("passed", next((item for item in items if item["path"] == places[place]), None), name, absent):
                unheard[place] = "chạy riêng file"

        with self.planted({**files, **extra}):
            stage, plain = self._unit(), self.stages("unit")
        seen = {item["path"]: item for item in stage.unit_files}
        for place, path in places.items():
            runs = not _sample_problem("passed", seen.get(path), name, absent)
            if place in declared and not runs:
                unheard.setdefault(place, "chạy tất cả")
            elif place not in declared and runs:
                folder, suffix = place
                if used := next((item for item in sorted(existing) if item.startswith(f"{folder}/") and item.endswith(suffix)), None):
                    unheard[place] = f"hồ sơ chưa khai, mà repo đang có {used}"
                else:
                    self.notes.append(f"Test {suffix} đặt ở {folder} cũng chạy, nhưng hồ sơ không khai, nên agent sẽ không đặt test mới ở đó.")
        self.row("unit", "Thử sai: folders khai đúng nơi nhận test mới", "\n".join(
            f"{folder} với đuôi {suffix}: {why if why.startswith('hồ sơ') else f'test mới không được chạy khi {why}'}"
            for (folder, suffix), why in unheard.items()))
        problems = [f"{kind}: {problem}" for kind, path in paths.items() if path in files
                    and (problem := _sample_problem(kind, seen.get(path), name, absent))]
        problems += [f"mất kết quả của {path}" for path in sorted(existing - seen.keys())[:5]]
        problems += [] if stage.exit_code else [f"mã thoát phải báo đỏ, nhận được {stage.exit_code}"]
        self.row("unit", "Thử sai: chạy tất cả cùng các file mẫu", "\n".join(problems) + (f"\n{_output(stage)}" if problems else ""))
        self.row("unit", "Thử sai: lệnh thường phải đỏ khi có test hỏng", "lệnh vẫn xanh" if plain.status == "passed" else "")

    def checks(self, *, needs_database: bool) -> None:
        for check in self.profile.checks:
            if check.needs_database is needs_database:
                result = self.stages(check.check_id)
                if not self.row("checks", f"Chạy thử: {check.check_id}", "" if result.status == "passed" else _output(result)):
                    continue
                with self.broken():
                    result = self.stages(check.check_id)
                if result.status == "passed":
                    # Không chặn: `service_health` của Conduit chỉ đọc file cấu hình, và máy không phân biệt được với lệnh nuốt lỗi.
                    self.notes.append(f"Bước {check.check_id} vẫn xanh khi mọi file code đều sai cú pháp: hoặc nó chỉ kiểm thứ khác, "
                                      "ví dụ file cấu hình, hoặc lệnh bỏ qua lỗi.")
                    continue
                self.row("checks", f"Thử sai: {check.check_id} đỏ khi code hỏng",
                         "" if result.stage_results else f"chưa chạy tới lệnh này\n{_output(result)}")

    def _tables(self) -> dict[str, dict]:
        """{tên bảng: {rows, columns}} của database Harness cấp cho lần kiểm này."""

        url = run_scoped_env(self.run_id, self.profile.database)["DATABASE_URL"]
        done = run_bounded(_resolve(("node", "-e", _TABLES_SCRIPT)), cwd=str(database_client(self.store.runtime_root)),
                           env={**allowed_environment(), "DATABASE_URL": url}, timeout=60)
        if done.returncode:
            raise ValueError(f"Không đọc được database: {done.stderr.strip()[-600:]}")
        return json.loads(done.stdout)

    def database(self) -> None:
        database = self.profile.database
        fresh_run_database(self.root, store=self.store, run_id=self.run_id, verification_policy=self.policy)
        without_seed = replace(self.profile, database=replace(database, seed=None))
        result = self.stages("migrate_and_seed", profile=without_seed)
        if not self.row("database", "Chạy thử: tạo bảng chạy xong", "" if result.status == "passed" else _output(result)):
            return
        tables = self._tables()
        if not self.row("database", "Chạy thử: bảng nằm trong database Harness cấp", "" if tables else
                        "lệnh chạy xong nhưng database Harness cấp không có bảng nào; lệnh đang dùng địa chỉ khác?"):
            return
        if database.seed:
            counts = [{name: table["rows"] for name, table in tables.items()}]
            for _ in range(2):  # mỗi lượt của bộ chạy nạp dữ liệu hai lần, nên đây là lần nạp thứ 1–2 rồi 3–4
                result = self.stages("migrate_and_seed")
                if result.status != "passed":
                    self.row("database", "Chạy thử: nạp dữ liệu mẫu chạy xong", _output(result))
                    return
                tables = self._tables()
                counts.append({name: table["rows"] for name, table in tables.items()})
            empty, once, again = counts
            self.row("database", "Chạy thử: có dữ liệu mẫu trong database Harness cấp",
                     "" if sum(once.values()) > sum(empty.values()) else "nạp xong mà không bảng nào có thêm dòng")
            changed = {name: [once.get(name), again[name]] for name in again if once.get(name) != again[name]}
            self.row("database", "Chạy thử: nạp lại không sinh thêm dòng", f"số dòng đổi: {changed}" if changed else "")
        if not database.sample_accounts:
            self.notes.append("Hồ sơ không khai tài khoản mẫu, nên run của repo không bật được luồng nghiệm thu.")
        else:
            name, fields = database.sample_accounts
            table = tables.get(name, {"rows": 0, "columns": []})
            self.row("database", "Chạy thử: có bảng và cột chứa tài khoản mẫu",
                     "" if table["rows"] and set(fields) <= set(table["columns"]) else f"{name} {list(fields)}: đọc được {table}")
        # Mã khác thì địa chỉ khác, và không có Postgres nào ở đó. Lệnh vẫn xanh nghĩa là nó không dùng địa chỉ Harness đưa.
        result = self.stages("migrate_and_seed", run_id=_free_id("nowhere"), profile=without_seed)
        self.row("database", "Thử sai: địa chỉ database không tồn tại thì tạo bảng phải đỏ",
                 "vẫn xanh, nên lệnh đang lấy địa chỉ từ chỗ khác, ví dụ file .env" if result.status == "passed" else "")

    def _page_calls(self, url: str) -> dict[str, bool]:
        done = run_bounded(_resolve(("node", "-e", _CALLS_SCRIPT, url)), cwd=str(self.root), env=allowed_environment(), timeout=90)
        if done.returncode:
            raise ValueError(f"Không mở được {url} bằng Playwright của repo: {done.stderr.strip()[-600:]}")
        return json.loads(done.stdout)

    def _note_wrong_routes(self, api_url: str) -> None:
        """Ghi chú khi danh sách route API mà Harness sẽ đưa cho Design không khớp với app đang chạy.

        Chỉ gọi route GET, vì các lệnh khác có thể ghi dữ liệu. Route sai là route mà app trả lời 404 y như một địa chỉ bịa ra."""

        def answer(path: str) -> tuple[int, str]:
            try:
                with urlopen(api_url + path, timeout=20) as reply:
                    return reply.status, ""
            except HTTPError as exc:
                return exc.code, exc.read(2000).decode("utf-8", "replace").replace(path, "")
            except OSError:  # quá giờ hay đứt kết nối thì không kết luận được gì
                return 0, ""

        roots = [root for item in self.profile.project.components if item.component_id == "api" for root in item.editable_roots]
        routes = route_inventory(self.root, {"api": roots}, self.profile.unit.suffixes if self.profile.unit else ())
        nowhere = answer(f"/sdlc-probe-{uuid4().hex[:8]}")
        wrong = [route for route in routes if route.startswith("GET ") and "*" not in route and nowhere[0] == 404
                 and answer(re.sub(r":\w+\??", "sdlc-probe", route[4:])) == nowhere]
        if not routes or wrong:
            self.notes.append("Danh sách route API đưa cho Design có thể sai: " + (
                f"app không nhận {', '.join(wrong)}" if wrong else "Harness không đọc được route nào từ code của thành phần api") + ".")

    def app(self) -> None:
        app, database = self.profile.app, self.profile.database
        scoped = run_scoped_env(self.run_id, database) if database else {}
        with ExitStack() as stack:
            try:
                api_url, web_url, processes = start_app(
                    stack, self.root, app, name="the trial", env={**dict(PROFILED_FIXED_ENV), **scoped},
                    database_url=scoped.get("DATABASE_URL", ""), ports=tuple(pick_ports(self.run_id, 2)),
                    out_dir=self.store.run_dir(self.run_id) / "web",
                    log_path=lambda name: self.store.artifact_path(self.run_id, f"app_{name}.log"),
                )
            except HarnessError as exc:
                logs = sorted((self.store.run_dir(self.run_id) / "artifacts").glob("app_*.log"))
                self.row("app", "Chạy thử: bật được ở cổng khác mặc định", exc.message + "".join(
                    f"\n{log.name}: {log.read_text(encoding='utf-8', errors='replace')[-1200:]}" for log in logs))
                return
            with urlopen(web_url, timeout=30) as page:
                self.row("app", "Chạy thử: bật được ở cổng khác mặc định", "" if page.status < 400 else f"{web_url}: {page.status}")
            self._note_wrong_routes(api_url)
            api = [process for process, item in zip(processes, app.processes, strict=True) if item in app.api_processes]
            if len(api) == len(processes):
                return  # một chương trình phục vụ cả web lẫn API thì trang không thể gọi nhầm
            answered = {url for url, ok in self._page_calls(web_url).items() if ok}
            if not answered:
                self.row("app", "Chạy thử: trang web gọi đúng API vừa bật", f"trang {web_url} không có lời gọi dữ liệu nào được trả lời")
                return
            for process in api:
                _stop(process)
            # API vừa bật đã tắt; lời gọi nào vẫn được trả lời là đang tới một API khác.
            other = sorted(answered & {url for url, ok in self._page_calls(web_url).items() if ok})
            self.row("app", "Chạy thử: trang web gọi đúng API vừa bật", other and f"đã tắt API mà vẫn có trả lời: {other[:5]}")

    def _suite(self) -> VerificationResult:
        if not self.profile.database:
            return self.stages("browser_e2e")
        fresh_run_database(self.root, store=self.store, run_id=self.run_id, verification_policy=self.policy)
        return self.stages("migrate_and_seed", "browser_e2e")

    def _selected(self, tests: list[dict]) -> list[dict]:
        return run_selected_tests(self.root, tests, run_id=self.run_id, policy=self.policy, store=self.store)

    def _first_error(self, rows: list[dict]) -> str:
        """Nơi Harness đã bật app và lỗi Playwright ghi cho test đầu tiên trong `rows`, để agent khỏi đoán vì sao đỏ."""

        app, tests = self.profile.app, self.profile.browser_tests
        values = app.values(api_port=tests.api_port, web_port=tests.web_port, database_url="")
        log = json.loads((self.store.repo_root / rows[0]["log_ref"]).read_text(encoding="utf-8"))
        errors = [result["error"].get("message", "") for spec in _report_specs(log["tests"][0]["report"]["suites"])
                  for case in spec["tests"] for result in case["results"] if result.get("error")]
        error = re.sub(r"\x1b\[[0-9;]*m", "", errors[0])[:800] if errors else "không có lỗi nào được ghi"
        return f"Harness đã bật app ở web_url {values['web_url']}, api_url {values['api_url']}. Playwright ghi: {error}"

    def browser_tests(self) -> None:
        """Chạy vài test trước: chỉ mất khoảng một phút, còn chạy cả bộ có repo mất hơn mười phút."""

        tests = self.profile.browser_tests
        existing = [path for path in self.tracked if path.startswith(f"{tests.folder}/") and path.endswith(tests.suffixes)]
        probe = f"{tests.folder}/sdlc-probe-{uuid4().hex[:8]}{tests.suffixes[0]}"
        chosen = [{"path": probe, "line": number, "level": "ui"} for number, line in enumerate(_BROWSER_PROBE.splitlines(), 1)
                  if line.startswith("test(")]
        # File test nhỏ nhất có sẵn: Harness bật app ở hai cổng ghi trong hồ sơ, test phải tìm thấy app ở đó.
        specs = sorted((path for path in existing if not path.endswith(tests.seed_suffix) and not any(
                            word in (self.root / path).read_text(encoding="utf-8") for word in (".skip(", ".fixme(", ".fail("))),
                       key=lambda path: (self.root / path).stat().st_size)
        chosen += [{"path": path, "line": None, "level": "ui"} for path in specs[:1]]
        if self.profile.database:
            fresh_run_database(self.root, store=self.store, run_id=self.run_id, verification_policy=self.policy)
        with self.planted({probe: _BROWSER_PROBE}):
            rows = self._selected(chosen)
        statuses = [row["status"] for row in rows]
        if not self.row("browser_tests", "Thử sai: chạy riêng một ca đúng và một ca sai", "" if statuses[:2] == ["passed", "failed"]
                        else f"cần passed rồi failed, nhận được {statuses[:2]}. {self._first_error(rows)}"):
            return
        if specs:
            # Khai sai cổng thì lần nào cũng đỏ. Test chập chờn của repo thì không: Conduit có một ca đỏ 4/10 lần (30-12-2026).
            again = self._selected(chosen[2:] * 4) if statuses[2] != "passed" else []
            if any(row["status"] == "passed" for row in again):
                self.notes.append(f"{specs[0]} chập chờn: đỏ lần đầu, chạy lại thì có lần xanh ({again[0]['log_ref']})")
                again = []
            if not self.row("browser_tests", "Chạy thử: test có sẵn chạy được khi Harness bật app", again and
                            f"{specs[0]} đỏ cả năm lần ({again[0]['log_ref']}). {self._first_error(again)}\n"
                            "App phải trả lời ở đúng cổng và tên máy mà test mở: xem mục app và browser_tests.ports."):
                return

        result = self._suite()
        if result.status != "passed":
            first, result = result, self._suite()
            if result.status == "passed":
                self.notes.append(f"Test trình duyệt đỏ lần đầu, chạy lại thì xanh: {_output(first)}")
        if not self.row("browser_tests", "Chạy thử: test có sẵn đều xanh", "" if result.status == "passed" else _output(result)):
            return
        # Chỉ để lại file test cài vào, nên lượt này không tốn thời gian chạy cả bộ. Các file kia không cần nữa.
        for path in existing:
            (self.root / path).unlink()
        probes = [probe, *(probe.removesuffix(tests.suffixes[0]) + f"-{index}{suffix}" for index, suffix in enumerate(tests.suffixes[1:], 2))]
        with self.planted(dict.fromkeys(probes, _BROWSER_PROBE)):
            red = self._suite()
        # Không thấy file test nào thì lệnh cũng đỏ, nên phải đòi nó nêu tên file cài vào, đủ từng đuôi hồ sơ khai.
        unheard = [path for path in probes if PurePosixPath(path).name not in red.stdout + red.stderr]
        self.row("browser_tests", "Thử sai: lệnh thường phải đỏ khi có test hỏng", "lệnh vẫn xanh" if red.status == "passed" else unheard and
                 f"báo đỏ nhưng không nêu {', '.join(unheard)}. Lệnh có chạy mọi file trong {tests.folder}, với đủ các đuôi "
                 f"{', '.join(tests.suffixes)}, và in tên test hỏng không?\n{_output(red)}")
