"""Lệnh `check-repo-profile`: hồ sơ đúng thì đạt, hồ sơ sai bị từ chối đúng chỗ sai.

Repo thử là một repo Git nhỏ có bộ chạy unit test và bộ kiểm kiểu viết bằng Python, nên không cần npm hay Docker. Database,
app và test trình duyệt được khai là còn thiếu; ba việc đó chỉ thử được với repo thật."""

from __future__ import annotations

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
from threading import Thread

import pytest

from sdlc_harness import cli
from sdlc_harness.core.config import load_settings
from sdlc_harness.core.errors import HarnessError
from sdlc_harness.profiles import RepoProfile, get_repo_profile
from sdlc_harness.profiles.repo_profile import load_repo_profile
from sdlc_harness.verification import unit_report
from sdlc_harness.workflows.repo_profile import check
from sdlc_harness.workflows.repo_profile.compare import compare

# Mỗi file test là một dòng: việc nó làm, rồi tên test. Báo cáo ghi theo mẫu riêng của bộ chạy này.
UNIT = '''import json, re, sys
from pathlib import Path
quiet = "--quiet" in sys.argv
args = [arg for arg in sys.argv[1:] if arg != "--quiet"]
report = args.pop(0)[9:] if args and args[0].startswith("--report=") else None
rows = []
for path in [Path(arg) for arg in args] or sorted(Path("src").rglob("*.test.ts")):
    kind, _, name = path.read_text(encoding="utf-8").strip().partition(" ")
    rows.append({"file": path.as_posix(), "kind": kind, "name": name})
if report:
    Path(report).write_text(json.dumps(rows), encoding="utf-8")
sys.exit(0 if quiet or all(row["kind"] in ("pass", "skip") for row in rows) else 1)
'''
TYPES = '''import sys
from pathlib import Path
bad = [str(path) for folder in sys.argv[1:] for path in Path(folder).rglob("*.ts") if ': number = "' in path.read_text(encoding="utf-8")]
print(*bad)
sys.exit(bool(bad))
'''
ADAPTER = '''import json, posixpath, sys
files = []
for row in json.load(open(sys.argv[1], encoding="utf-8")):
    item = {"path": row["file"], "tests": []}
    if row["kind"] in ("pass", "fail", "skip"):
        item["tests"] = [{"name": row["name"], "status": {"pass": "passed", "fail": "failed", "skip": "skipped"}[row["kind"]]}]
    elif row["kind"] == "import":
        item["load_error"] = "missing " + row["name"]
        item["unresolved"] = [posixpath.normpath(posixpath.join(posixpath.dirname(row["file"]), row["name"]))]
    else:
        item["load_error"] = "broken " + row["kind"]
    files.append(item)
print(json.dumps({"files": files}))
'''
# Bộ đổi viết ẩu: bước chuẩn bị hỏng (`beforeAll`) bị đọc thành test bị bỏ qua.
NAIVE = ADAPTER.replace('    else:\n', '''    elif row["kind"] == "setup":
        item["tests"] = [{"name": row["name"], "status": "skipped"}]
    else:
''')
FILES = {
    ".gitignore": "node_modules/\n", "package.json": '{"scripts": {}}\n', "tsconfig.json": "{}\n", "tools/unit.py": UNIT, "tools/types.py": TYPES,
    "tools/install.py": "print('ok')\n", "src/api/sum.ts": "export const sum = 1;\n", "src/web/page.ts": "export const page = 1;\n",
    "src/api/sum.test.ts": "pass adds\n", "shared/text.ts": "export const text = 1;\n", "e2e/.gitkeep": "",
}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args], cwd=root,
                          check=True, capture_output=True, text=True).stdout


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("target")
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8", newline="\n")
    _git(root, "init", "--quiet")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "target")
    return root


def _profile() -> dict:
    run = [sys.executable, "tools/unit.py"]
    absent = {"status": "missing", "reason": "Repo thử không có."}
    return {
        "schema": "repo_profile_v1", "id": "small_repo_v1", "language": "typescript_v1",
        "components": [{"component_id": "api", "editable_roots": ["src/api"]}, {"component_id": "web", "editable_roots": ["src/web"]},
                       {"component_id": "shared", "editable_roots": ["shared"]},
                       {"component_id": "e2e", "editable_roots": ["e2e"]}],
        "protected_paths": ["package.json", "tsconfig.json", "tools"], "required_paths": ["package.json"],
        "install": {"run": [sys.executable, "tools/install.py"], "timeout": 60, "trigger": "package.json",
                    "inputs": ["package.json"], "evidence": ["tools/install.py"]},
        "generate": {"status": "not_needed", "reason": "Repo không sinh mã."},
        "static_check": {"run": [sys.executable, "tools/types.py", "src/api", "src/web", "shared"], "timeout": 60, "evidence": ["tools/types.py"]},
        "unit": {"run": run, "timeout": 60, "run_all": [*run, "--report={report}"], "run_file": [*run, "--report={report}", "{file}"],
                 "adapter": "small.py", "suffixes": [".test.ts"], "evidence": ["tools/unit.py"],
                 "folders": {"src/api": [".test.ts"], "src/web": [".test.ts"]}, "samples": {
                     "folder": "src/api", "passed": "pass {name}", "failed": "fail {name}", "skipped": "skip {name}",
                     "syntax": "syntax", "missing_file": "import ./{missing}", "setup": "setup {name}", "empty": "nothing"}},
        "checks": {"status": "not_needed", "reason": "Không có bước nào khác."},
        "database": dict(absent), "app": dict(absent), "browser_tests": dict(absent),
    }


def _load(tmp_path: Path, value: dict, adapter: str = ADAPTER) -> RepoProfile:
    (tmp_path / "small.py").write_text(adapter, encoding="utf-8")
    (tmp_path / "small.json").write_text(json.dumps(value), encoding="utf-8")
    return load_repo_profile(tmp_path / "small.json")


@pytest.fixture
def without_sandbox(monkeypatch):
    """Chạy bộ đổi thẳng bằng Python. Lệnh vẫn phải là lệnh có sandbox; bản thân sandbox được thử với Codex thật."""

    run = unit_report.run_bounded

    def direct(argv, **options):
        assert argv[:2] == ["codex", "sandbox"] and 'sandbox_mode="read-only"' in argv
        return run(argv[argv.index("--") + 1:], **options)

    monkeypatch.setattr(unit_report, "run_bounded", direct)
    monkeypatch.setattr(unit_report, "find_codex", lambda: "codex")
    monkeypatch.setattr(check, "find_codex", lambda: "codex")


def _check(tmp_path: Path, repo: Path, value: dict, adapter: str = ADAPTER) -> dict:
    settings = load_settings(root=tmp_path, runtime_root=tmp_path / "runtime")
    return check.check_repo_profile(settings, repo=repo, profile=_load(tmp_path, value, adapter))


def _failed(report: dict) -> dict[str, str]:
    return {row["check"]: row.get("detail", "") for row in report["rows"] if row["status"] != "passed"}


def test_a_right_profile_passes_but_cannot_run_while_functions_are_missing(tmp_path, repo, without_sandbox):
    before = _git(repo, "status", "--porcelain")
    report = _check(tmp_path, repo, _profile())
    assert not _failed(report) and report["ok"] and report["test_first"]
    assert not report["can_run"] and report["missing_for_run"] == ["database", "app", "browser_tests"]
    assert {row["function"] for row in report["rows"]} == {"profile", "install", "static_check", "unit"}
    assert json.loads((tmp_path / report["report"]).read_text(encoding="utf-8")) == report
    assert _git(repo, "status", "--porcelain") == before


@pytest.mark.parametrize("break_it, adapter, wanted", [
    (None, NAIVE, "Thử sai: file mẫu setup chạy riêng"),
    (lambda row: row["static_check"].update(run=[sys.executable, "tools/types.py", "src/api"]), ADAPTER,
     "Thử sai: lỗi kiểu ở thành phần web phải bị bắt"),
    (lambda row: row["unit"]["run"].append("--quiet"), ADAPTER, "Thử sai: lệnh thường phải đỏ khi có test hỏng"),
    (lambda row: row["unit"]["run_all"].append("src/api/sum.test.ts"), ADAPTER, "Thử sai: chạy tất cả cùng các file mẫu"),
    (lambda row: row["install"].update(run=[sys.executable, "-c", "open('left.txt', 'w')"]), ADAPTER,
     "Chạy thử: không để lại file lạ trong repo"),
    (None, "print('no JSON')", "Chạy thử: test có sẵn đều xanh"),
], ids=["adapter-misses-beforeAll", "types-miss-a-component", "exit-code-hidden", "run-all-misses-files", "install-litters",
        "adapter-prints-no-report"])
def test_a_wrong_profile_is_refused_at_the_step_that_is_wrong(tmp_path, repo, without_sandbox, break_it, adapter, wanted):
    value = _profile()
    if break_it:
        break_it(value)
    report = _check(tmp_path, repo, value, adapter)
    assert not report["ok"] and wanted in _failed(report), _failed(report)
    if adapter is NAIVE:
        assert "không được là bỏ qua" in _failed(report)[wanted]


@pytest.mark.parametrize("folders, problem, note", [
    ({"src/api": [".test.ts"], "src/web": [".test.ts"], "shared": [".test.ts"]}, "shared với đuôi .test.ts: test mới không được chạy khi chạy tất cả", ""),
    ({"src/web": [".test.ts"]}, "src/api với đuôi .test.ts: hồ sơ chưa khai, mà repo đang có src/api/sum.test.ts", ""),
    ({"src/api": [".test.ts"]}, "", "Test .test.ts đặt ở src/web cũng chạy"),
], ids=["a-folder-the-command-skips", "a-used-folder-left-out", "an-empty-folder-left-out"])
def test_the_places_for_new_unit_tests_are_proven(tmp_path, repo, without_sandbox, folders, problem, note):
    # flowsketch: lệnh unit test bỏ qua `shared/`, nên Design đặt test ở đó thì test không bao giờ chạy.
    value = _profile()
    value["unit"]["folders"] = folders
    report = _check(tmp_path, repo, value)
    assert _failed(report) == ({"Thử sai: folders khai đúng nơi nhận test mới": problem} if problem else {})
    assert [text[:len(note)] for text in report["notes"] if text.startswith("Test ")] == ([note] if note else [])


def test_a_repo_that_cannot_name_a_missing_file_only_loses_test_first(tmp_path, repo, without_sandbox):
    report = _check(tmp_path, repo, _profile(), ADAPTER.replace('item["unresolved"] =', "_ ="))
    assert report["ok"] and report["test_first"] is False and any("missing_file" in note for note in report["notes"])


def test_nothing_runs_when_the_profile_disagrees_with_the_repo(tmp_path, repo, monkeypatch):
    monkeypatch.setattr(check._Trial, "run", lambda self: pytest.fail("ran a command"))
    monkeypatch.setattr(check, "find_codex", lambda: "codex")
    value = _profile()
    value["install"]["trigger"] = "yarn.lock"
    report = _check(tmp_path, repo, value)
    assert not report["ok"] and list(_failed(report).values()) == ["không có trong repo: yarn.lock"]


@pytest.mark.parametrize("edit, function, words", [
    (lambda row: row.pop("generate"), "generate", "chưa khai"),
    (lambda row: row["unit"].pop("evidence"), "unit", "thiếu evidence"),
    (lambda row: row.update(unit={"status": "not_needed", "reason": "Không có test."}), "unit", "src/api/sum.test.ts"),
    (lambda row: row["static_check"].update(run=["npm", "run", "types"]), "static_check", "types"),
    (lambda row: row["static_check"].update(run=["npx", "tsc"]), "static_check", "--no-install"),
    (lambda row: row["protected_paths"].remove("tsconfig.json"), "protected_paths", "tsconfig.json"),
    (lambda row: row["components"][2].update(editable_roots=["shared/text.ts"]), "components", "không phải file: shared/text.ts"),
    (lambda row: row["protected_paths"].remove("tools"), "protected_paths", "tools/unit.py"),
    (lambda row: row["unit"]["samples"].update(folder="src/none"), "unit", "src/none"),
    (lambda row: row["unit"].pop("folders"), "unit", "chưa khai folders"),
    (lambda row: row["unit"]["folders"].update({"tools": [".test.ts"]}), "unit", "folders chỉ nhận"),
], ids=["undeclared", "no-evidence", "signs-disagree", "no-such-script", "npx-may-download", "config-unprotected", "file-as-root",
        "evidence-unprotected", "no-such-folder", "no-unit-folders", "unit-folder-outside"])
def test_compare_names_the_function_that_disagrees(tmp_path, repo, edit, function, words):
    value, tracked = _profile(), _git(repo, "ls-files").split()
    assert compare(_load(tmp_path, value), repo, tracked) == []
    edit(value)
    problems = compare(_load(tmp_path, value), repo, tracked)
    assert problems and all(name == function for name, _ in problems) and any(words in problem for _, problem in problems), problems


def _one_process_profile() -> dict:
    """Repo chạy web và API trong cùng một chương trình; test trình duyệt mở trang ở cổng 5199."""

    serve = {"run": [sys.executable, "tools/serve.py"], "timeout": 60}
    url = "http://localhost:{web_port}"
    value = _profile()
    value["components"].append({"component_id": "database", "editable_roots": ["db"]})
    value.update(
        generate={**serve, "trigger": "db/model.prisma", "inputs": ["db/model.prisma"], "evidence": ["db/model.prisma"]},
        database={"image": "postgres:16-alpine", "env": {"DB": "{database_url}"}, "migrate": serve,
                  "seed": {"status": "not_needed", "reason": "Repo không có dữ liệu mẫu."}, "schema_root": "db",
                  "schema_suffixes": [".prisma", ".sql"], "evidence": ["db/model.prisma"]},
        app={"api_url": url, "web_url": url, "evidence": ["package.json"], "processes": [
            {"name": "app", "run": [*serve["run"], "{web_port}"], "ready": "{web_url}"}]},
        browser_tests={**serve, "folder": "e2e", "config": "browser.config.ts", "suffixes": [".spec.ts"],
                       "ports": {"api_port": 3001, "web_port": 5199}, "evidence": ["package.json"]})
    return value


@pytest.mark.parametrize("edit, function, words", [
    (lambda row: row["app"].update(dict.fromkeys(("api_url", "web_url"), "http://localhost:{api_port}")), "app", "cổng 5199"),
    (lambda row: row["database"].update(schema_root="db/changes", schema_suffixes=[".sql"]), "database", "db/model.prisma vừa sinh ra mã"),
    (lambda row: row["database"].update(schema_suffixes=[".sql"]), "database", "db/model.prisma vừa sinh ra mã"),
    # File cấu hình gói cũng có thể là trigger và evidence, nhưng nó không phải file schema.
    (lambda row: (row["generate"].update(trigger="package.json"), row["database"].update(evidence=["package.json"])), None, ""),
], ids=["page-on-another-port", "schema-outside-the-root", "schema-suffix-missing", "trigger-is-configuration"])
def test_compare_ties_the_jobs_together(tmp_path, repo, edit, function, words):
    value = _one_process_profile()
    tracked = [*_git(repo, "ls-files").split(), "db/model.prisma", "db/changes/1.sql", "browser.config.ts"]
    value["protected_paths"].append("browser.config.ts")
    assert compare(_load(tmp_path, value), repo, tracked) == []
    edit(value)
    problems = compare(_load(tmp_path, value), repo, tracked)
    assert [name for name, _ in problems] == ([function] if function else []) and all(words in text for _, text in problems), problems


@pytest.fixture
def browser_trial(tmp_path, monkeypatch):
    """Một lần kiểm chỉ có bước test trình duyệt. `trial.selected` là kết quả của từng file, `trial.calls` là thứ tự các lượt chạy."""

    root = tmp_path / "copy"
    (root / "e2e").mkdir(parents=True)
    for path, size in (("big.spec.ts", 99), ("small.spec.ts", 9), ("helper.ts", 1)):
        (root / "e2e" / path).write_text("x" * size, encoding="utf-8")
    _git(root, "init", "--quiet")
    _git(root, "add", "-A")
    store = check.RuntimeStore(repo_root=tmp_path, runtime_root=tmp_path / "runtime")
    trial = check._Trial(root, store, "check_browser", _load(tmp_path, _one_process_profile()), "HEAD")
    trial.calls, trial.selected, trial.red_output = [], {"small": "passed"}, "1) e2e/{probe} failed"
    refused = "\x1b[31mnet::ERR_CONNECTION_REFUSED at http://localhost:5199/\x1b[39m"

    def selected(tests):
        trial.calls.append([Path(test["path"]).name.split("-")[0].split(".")[0] for test in tests])
        statuses = [trial.selected["small"] if "small" in test["path"] else ("passed", "failed")[index] for index, test in enumerate(tests)]
        report = {"suites": [{"suites": [{"specs": [{"tests": [{"results": [{"error": {"message": refused}}]}]}]}]}]}
        log = store.write_json_artifact(trial.run_id, "selected.json", {"tests": [{"report": report} for _ in tests]})
        return [{"status": status, "log_ref": store.relative(log)} for status in statuses]

    def suite():
        files = sorted(path.name for path in (root / "e2e").iterdir())
        trial.calls.append([name.split("-")[0] for name in files])
        probes = [name for name in files if name.startswith("sdlc") and name.endswith(".spec.ts")]  # bộ test chỉ nhận đuôi này
        return type("Result", (), {"status": "failed" if probes else "passed", "reason": "", "stderr": "",
                                   "stdout": trial.red_output.format(probe=probes and probes[0])})()

    monkeypatch.setattr(trial, "_selected", selected)
    monkeypatch.setattr(trial, "_suite", suite)
    monkeypatch.setattr(check, "fresh_run_database", lambda *args, **options: None)
    return trial


def test_a_few_browser_tests_run_before_the_whole_suite_and_the_red_pass_runs_only_the_probe(browser_trial):
    browser_trial.browser_tests()
    assert [row["status"] for row in browser_trial.rows] == ["passed"] * 4
    assert browser_trial.calls == [["sdlc", "sdlc", "small"], ["big.spec.ts", "helper.ts", "small.spec.ts"], ["helper.ts", "sdlc"]]


def test_an_app_the_tests_cannot_reach_is_reported_with_the_address_and_the_real_error(browser_trial):
    browser_trial.selected["small"] = "failed"
    browser_trial.browser_tests()
    assert browser_trial.calls == [["sdlc", "sdlc", "small"], ["small"] * 4]  # không chạy cả bộ
    detail = browser_trial.rows[-1]["detail"]
    assert "web_url http://localhost:5199" in detail and "Playwright ghi: net::ERR_CONNECTION_REFUSED at http://localhost:5199/" in detail


def test_a_command_that_finds_no_test_is_not_taken_for_a_red_test(browser_trial):
    browser_trial.red_output = "Error: No tests found"
    browser_trial.browser_tests()
    assert browser_trial.rows[-1]["status"] == "failed" and "No tests found" in browser_trial.rows[-1]["detail"]


def test_every_declared_browser_ending_must_be_picked_up(browser_trial):
    tests = browser_trial.profile.browser_tests
    browser_trial.profile = replace(browser_trial.profile, browser_tests=replace(tests, suffixes=(".spec.ts", ".spec.tsx")))
    browser_trial.browser_tests()
    assert browser_trial.rows[-1]["status"] == "failed" and "-2.spec.tsx" in browser_trial.rows[-1]["detail"]


@pytest.mark.parametrize("command, rows, noted", [
    ("import pathlib, sys; sys.exit(any('= sdlc probe (' in p.read_text(encoding='utf-8') for p in pathlib.Path('src').rglob('*.ts')))",
     ["passed", "passed"], False),
    ("", ["passed"], True),
    ("import sys; sys.exit(1)", ["failed"], False),
], ids=["reads-the-code", "always-green", "red-from-the-start"])
def test_the_owner_learns_which_check_stays_green_on_broken_code(tmp_path, repo, command, rows, noted):
    value = _profile()
    value["checks"] = [{"id": "lint", "run": [sys.executable, "-c", command or "pass"], "timeout": 60, "evidence": ["package.json"]}]
    # Bước sinh mã đọc model.ts. Nó đỏ thay cho lệnh kiểm thì lệnh luôn xanh cũng được nhận (flowsketch, 01-01-2027).
    (repo / "src/web/model.ts").write_text("model\n", encoding="utf-8")
    value["generate"] = {"run": [sys.executable, "-c", "import sys; sys.exit('probe' in open('src/web/model.ts').read())"], "timeout": 60,
                         "trigger": "src/web/model.ts", "inputs": ["src/web/model.ts"], "evidence": ["package.json"]}
    store = check.RuntimeStore(repo_root=tmp_path, runtime_root=tmp_path / "runtime")
    (repo / "src/logo.png").write_bytes(b"\x89PNG\0")
    _git(repo, "add", "-A")
    before = {path: path.read_bytes() for path in repo.glob("src/**/*") if path.is_file()}
    trial = check._Trial(repo, store, "check_lint", _load(tmp_path, value), "HEAD")
    trial.checks(needs_database=False)
    assert [row["status"] for row in trial.rows] == rows, trial.rows
    assert len(trial.notes) == noted and ("lint vẫn xanh" in "".join(trial.notes)) == noted
    assert {path: path.read_bytes() for path in repo.glob("src/**/*") if path.is_file()} == before


@pytest.mark.parametrize("code, words", [
    ('api.get("/items/:id", read);\napi.get("/wrong", list);\napi.post("/gone", save);\n', "app không nhận GET /wrong"),
    ('api.get("/items/:id", read);\n', ""),
    ("", "không đọc được route nào"),
], ids=["a-route-the-app-does-not-have", "right", "no-route-read"])
def test_routes_the_app_does_not_answer_are_noted(tmp_path, repo, code, words):
    class Api(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"error": "no such item"}' if self.path.startswith("/items/") else f"Cannot GET {self.path}".encode()
            self.send_response(404)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    (repo / "src/api/routes.ts").write_text(code, encoding="utf-8")
    store = check.RuntimeStore(repo_root=tmp_path, runtime_root=tmp_path / "runtime")
    trial = check._Trial(repo, store, "check_routes", _load(tmp_path, _profile()), "HEAD")
    with ThreadingHTTPServer(("127.0.0.1", 0), Api) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        trial._note_wrong_routes(f"http://127.0.0.1:{server.server_port}")
        server.shutdown()
    assert len(trial.notes) == bool(words) and words in "".join(trial.notes)


def test_the_adapter_code_is_part_of_the_profile(tmp_path):
    profile = _load(tmp_path, _profile())
    assert profile.unit.adapter_source == ADAPTER and RepoProfile.from_dict(profile.to_dict()) == profile
    assert _load(tmp_path, _profile(), ADAPTER + "# đổi\n").digest != profile.digest


@pytest.mark.parametrize("printed", ["{}", '{"files": [{"path": "a.test.ts"}]}', '{"files": [{"path": "a", "tests": [{"name": "x"}]}]}',
                                     '{"files": [{"path": "a", "tests": [], "note": 1}]}'])
def test_adapter_output_outside_the_common_shape_is_refused(tmp_path, without_sandbox, printed):
    (tmp_path / "report.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        unit_report.convert_unit_report("small.py", tmp_path / "report.json", tmp_path, source=f"print({printed!r})")


def test_a_broken_setup_step_is_a_file_that_did_not_load(tmp_path):
    """Vitest xếp test sau `beforeAll` hỏng vào loại bỏ qua; chỉ mã thoát là đỏ."""

    path = tmp_path / "report.json"
    path.write_text(json.dumps({"success": False, "numFailedTests": 0, "testResults": [
        {"name": (tmp_path / "src/hook.test.ts").as_posix(), "status": "failed", "message": "no database",
         "assertionResults": [{"fullName": "never runs", "status": "skipped"}]}]}), encoding="utf-8")
    files = unit_report.convert_unit_report("vitest", path, tmp_path)
    assert unit_report.check_unit_report(files, 1, unit_file="src/hook.test.ts").load_error == "no database"


def test_the_command_reaches_the_check_and_exits_red_when_the_profile_is_wrong(monkeypatch, capsys, tmp_path, repo):
    _load(tmp_path, _profile())
    calls = []
    monkeypatch.setattr("sdlc_harness.application.service.check_repo_profile",
                        lambda settings, **options: calls.append(options) or {"ok": options["ref"] == "main"})
    argv = ["check-repo-profile", "--repo", str(repo), "--profile", str(tmp_path / "small.json"), "--runtime-root", str(tmp_path / "r")]
    assert cli.main(argv) == 1 and cli.main([*argv, "--ref", "main"]) == 0
    assert calls[0]["repo"] == repo and calls[0]["ref"] == "HEAD" and calls[0]["profile"].unit.adapter_source == ADAPTER


def test_the_built_in_profile_declares_what_the_check_needs():
    profile = get_repo_profile("typescript_fullstack_v1")
    assert not profile.missing_for_run and profile.unit.samples and len(profile.evidence) == 8


def test_a_browser_missing_on_this_machine_is_not_blamed_on_the_profile(tmp_path):
    check.require_browser(tmp_path)  # repo không có Playwright: bước sau sẽ nói
    package = tmp_path / "node_modules/@playwright/test/index.js"
    package.parent.mkdir(parents=True)
    for path, missing in ((sys.executable, False), (str(tmp_path / "chromium-9/chrome.exe"), True)):
        package.write_text(f"exports.chromium = {{ executablePath: () => {json.dumps(path)} }};", encoding="utf-8")
        if not missing:
            check.require_browser(tmp_path)
            continue
        with pytest.raises(HarnessError, match="chromium-9.*playwright install chromium") as raised:
            check.require_browser(tmp_path)
        assert raised.value.error_code == "repo_profile_check_unavailable"


def test_repo_commands_can_find_programs_installed_on_windows(monkeypatch):
    monkeypatch.setenv("ProgramFiles", "C:/Program Files")
    monkeypatch.setenv("SDLC_SECRET", "no")
    environment = {key.casefold(): value for key, value in check.allowed_environment().items()}
    assert environment["programfiles"] == "C:/Program Files" and "sdlc_secret" not in environment


def test_unknown_commit_is_an_error_of_the_caller(tmp_path, repo, monkeypatch):
    monkeypatch.setattr(check, "find_codex", lambda: "codex")
    settings = load_settings(root=tmp_path, runtime_root=tmp_path / "runtime")
    with pytest.raises(HarnessError) as error:
        check.check_repo_profile(settings, repo=repo, profile=_load(tmp_path, _profile()), ref="no-such-branch")
    assert error.value.error_code == "repo_profile_check_invalid"
