"""Mở dịch vụ cho lượt tích hợp và chạy các test trình duyệt được chỉ định.

Harness chuẩn bị môi trường để agent có thể dùng Playwright trên đúng ứng dụng
và database của run. Với finding, Harness có thể chạy riêng các selector cần kiểm.

    `integration_e2e_session` → tạo bảng, nạp dữ liệu → bật app theo hồ sơ → cấp môi trường cho lượt
    `run_selected_tests` → chọn spec hoặc case → đọc JSON Playwright → lưu kết quả

Kết quả chạy gắn với selector và báo cáo của lần thử. Phiên đóng tiến trình do
Harness mở khi rời lượt, kể cả khi có lỗi."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
from threading import Lock
from typing import Literal, Protocol, TypedDict
from uuid import uuid4

from ....core.errors import HarnessError
from ....core.files import retry_sharing
from ....profiles.repo_profile import AppProcess, BrowserTests
from ....verification.policy import VerificationStagePolicy
from ....storage.runtime import RuntimeStore
from ....verification.registry import allowed_environment, resolve_verification_stage_specs
from ....core.process import run_bounded
from ....verification.runner import DATABASE_STAGES, VerificationRunner, run_scoped_env

AGENT_CONFIG = "docs/sdlc-local/playwright.harness.config.ts"
_BROWSER_PREFIXES = ("chromium_headless_shell-", "ffmpeg-", "winldd-")

_AGENT_CONFIG_TEXT = """import base from __CONFIG__;

// Written by the SDLC Harness for one integration turn: the services already run, started by the Harness.
export default { ...base, testDir: __FOLDER__, outputDir: "../../test-results", webServer: undefined,
  ...(!process.env.SEED_CASE_API_URL ? { testIgnore: [base.testIgnore ?? [], __SEED__].flat() } : {}) };
"""
_PG_VERSION = "8.23.1"
_TOOLS_LOCK = Lock()


class SelectedTest(TypedDict):
    path: str
    line: int | None
    level: Literal["api", "ui"]


class SelectedTestResult(TypedDict):
    status: Literal["passed", "failed", "not_found"]
    log_ref: str


class SelectedTestRunner(Protocol):
    def __call__(
        self, root: Path, tests: list[SelectedTest], *, run_id: str, policy: VerificationStagePolicy, store: RuntimeStore,
    ) -> list[SelectedTestResult]: ...


def _npx(failure: Callable[[str], HarnessError]) -> str:
    npx = shutil.which("npx")
    if npx is None:
        raise failure("npx was not found.")
    return npx


def e2e_command(config: str = AGENT_CONFIG) -> str:
    """The one browser-test command the integration agent may run (G15 allows only this config)."""

    npx = "npx.cmd" if os.name == "nt" else "npx"  # the sandbox's PowerShell refuses the npx.ps1 shim
    return f"{npx} playwright test <spec files> --config {config}"


def base_config(tests: BrowserTests, folder: str) -> str:
    """Đường dẫn để file cấu hình của Harness nằm trong `folder` nạp cấu hình Playwright của repo."""

    return "../" * len(PurePosixPath(folder).parts) + str(PurePosixPath(tests.config).with_suffix(""))


def _agent_config(tests: BrowserTests) -> str:
    text = _AGENT_CONFIG_TEXT
    for slot, value in (("__CONFIG__", base_config(tests, "docs/sdlc-local")), ("__FOLDER__", f"../../{tests.folder}"),
                        ("__SEED__", f"**/*{tests.seed_suffix}")):
        text = text.replace(slot, json.dumps(value))
    return text


def database_client(runtime_root: Path) -> Path:
    """Thư mục có gói `pg` của Harness, để đọc database mà không mượn thư viện của repo. Chưa có thì cài một lần."""

    tools = runtime_root.resolve() / "qa-tools"
    installed = tools / "node_modules/pg/package.json"
    with _TOOLS_LOCK:
        if not installed.is_file() or json.loads(installed.read_bytes()).get("version") != _PG_VERSION:
            npm = shutil.which("npm")
            if npm is None:
                raise HarnessError("hoc_e2e_session_failed", "npm was not found, so the Harness cannot install pg.")
            tools.mkdir(parents=True, exist_ok=True)
            if not (tools / "package.json").is_file():  # without one, npm installs into a parent folder that has it
                (tools / "package.json").write_text('{"name": "sdlc-qa-tools", "private": true}', encoding="utf-8")
            result = run_bounded([npm, "install", "--save-exact", "--ignore-scripts", "--no-audit", "--no-fund",
                                  f"pg@{_PG_VERSION}"], cwd=str(tools), env=dict(os.environ), timeout=300)
            if result.returncode:
                raise HarnessError("hoc_e2e_session_failed", f"Installing pg@{_PG_VERSION} into {tools} failed: "
                                   f"{(result.stderr or result.stdout)[-600:]}")
    return tools


def sandbox_browsers(runtime_root: Path) -> Path | None:
    """A copy of the installed Playwright browsers the Codex sandbox account can read (Windows only).

    shortcut: copies the browsers once from the user's install; upgrade to installing them into a shared path at
    bootstrap when a second machine or a Playwright upgrade needs it.
    """

    if os.name != "nt":
        return None
    source = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright")
    target = runtime_root / "ms-playwright"
    if not source.is_dir():
        raise HarnessError("hoc_e2e_session_failed", "No installed Playwright browsers to share with the agent.")
    for entry in sorted(source.iterdir()):
        if entry.is_dir() and entry.name.startswith(_BROWSER_PREFIXES) and not (target / entry.name).is_dir():
            temporary = target / f".{entry.name}.{uuid4().hex}"
            shutil.copytree(entry, temporary)
            retry_sharing(lambda: temporary.rename(target / entry.name))  # Defender may still be reading the copy
    return target


def fresh_run_database(
    root: Path, *, store: RuntimeStore, run_id: str, verification_policy: VerificationStagePolicy, **name: str,
) -> None:
    """Start the run's database and recreate it empty, so the next migrations and seed fill it alone (owner
    2026-11-30 for QA runs; 2026-12-01 for every pipeline: red journeys left published rows that broke an e2e spec).
    `database_name` picks another database of the same Postgres."""

    from ..qa.copies import recreate_database  # imports this module

    ready = VerificationRunner().run_harness_stages(
        target_path=root, run_id=run_id, verification_policy=verification_policy, stage_ids=("database_ready",),
    )
    if ready.status != "passed":
        raise HarnessError("hoc_e2e_session_failed", f"Starting the run database failed: {ready.reason}", run_id=run_id)
    recreate_database(database_client(store.runtime_root),
                      run_scoped_env(run_id, verification_policy.profile.database, **name)["DATABASE_URL"])


@contextmanager
def integration_e2e_session(
    root: Path, *, store: RuntimeStore, run_id: str, verification_policy: VerificationStagePolicy,
    artifact_prefix: str = "hoc_e2e", fresh_database: bool = False, dev_server: tuple[str, ...] | None = None,
) -> Iterator[dict[str, str]]:
    """Yield the extra environment of one integration turn while the run's services are up, on the ports the
    repository's browser tests call. `fresh_database` first drops and recreates the run's database, so migrations and
    the seed fill it alone (SQ, owner 2026-11-30). `dev_server` serves the web from its sources instead of a build, so
    an agent sees its edits (SU)."""

    from ..qa.copies import _port_free, start_app  # imports this module

    def failure(message: str) -> HarnessError:
        return HarnessError("hoc_e2e_session_failed", message, run_id=run_id)

    if fresh_database:
        fresh_run_database(root, store=store, run_id=run_id, verification_policy=verification_policy)
    prepared = VerificationRunner().run_harness_stages(
        target_path=root, run_id=run_id, verification_policy=verification_policy, stage_ids=DATABASE_STAGES,
    )
    prepared_log = store.write_json_artifact(run_id, f"{artifact_prefix}_prepare_{uuid4().hex}.json", prepared.to_dict())
    if prepared.status != "passed":
        raise failure(f"Preparing the database failed: {prepared.reason} ({store.relative(prepared_log)})")

    app, tests = verification_policy.profile.app, verification_policy.profile.browser_tests
    if dev_server:
        web = AppProcess(name="web", run=dev_server, cwd=".", env=app.build.env if app.build else (), ready="{web_url}")
        app = replace(app, build=None, processes=(*app.api_processes, web))
    ports = (tests.api_port, tests.web_port)
    if busy := sorted({port for port in ports if not _port_free(port)}):
        raise failure(f"Port {', '.join(map(str, busy))} is in use, and the repository's browser tests call it.")
    spec = next(item for item in resolve_verification_stage_specs(verification_policy) if item.stage_id == "browser_e2e")
    env = {**dict(spec.fixed_env), **run_scoped_env(run_id, verification_policy.profile.database)}
    browsers = sandbox_browsers(store.runtime_root)
    if browsers is not None:
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)
    with ExitStack() as cleanup:
        config = root / AGENT_CONFIG
        config.parent.mkdir(parents=True, exist_ok=True)
        cleanup.callback(config.unlink, missing_ok=True)
        config.write_text(_agent_config(tests), encoding="utf-8")
        try:
            api_url, web_url, _ = start_app(
                cleanup, root, app, name="the turn", env=env, database_url=env["DATABASE_URL"], ports=ports,
                # Outside the worktree: the repository's browser tests empty test-results when they start.
                out_dir=store.run_dir(run_id).resolve() / f"{artifact_prefix}_web_{uuid4().hex}",
                log_path=lambda name: store.artifact_path(run_id, f"{artifact_prefix}_{name}_{uuid4().hex}.log"),
            )
        except HarnessError as exc:
            raise failure(f"The services did not start for the turn: {exc.message}") from exc
        yield {**env, "SDLC_E2E_CONFIG": AGENT_CONFIG, "SDLC_QA_API_URL": api_url, "SDLC_QA_WEB_URL": web_url}


def _selected_status(report, root: Path, test: SelectedTest, returncode: int) -> Literal["passed", "failed", "not_found"]:
    if report["errors"]:
        raise ValueError("Playwright reported errors outside the selected tests")
    statuses = []
    report_root = Path(report["config"]["rootDir"])
    expected = root / test["path"]

    def visit(suite):
        for spec in suite.get("specs", []):
            if report_root / spec["file"] != expected or (test["line"] is not None and spec["line"] != test["line"]):
                raise ValueError("Playwright reported a test outside the selected file or line")
            for case in spec["tests"]:
                attempts = case["results"]
                if (case["expectedStatus"] != "passed" or len(attempts) != 1
                        or attempts[0]["status"] not in {"passed", "failed", "timedOut"}):
                    raise ValueError("The selected test must run once with an expected passing status")
                statuses.append(attempts[0]["status"])
        for child in suite.get("suites", []):
            visit(child)

    for suite in report["suites"]:
        visit(suite)
    if not statuses and returncode == 0:
        return "not_found"
    if statuses and set(statuses) == {"passed"} and returncode == 0:
        return "passed"
    if any(status != "passed" for status in statuses) and returncode == 1:
        return "failed"
    raise ValueError("Playwright exit code disagrees with its selected test report")


def run_selected_tests(
    root: Path, tests: list[SelectedTest], *, run_id: str, policy: VerificationStagePolicy, store: RuntimeStore,
    seed_session=None,
) -> list[SelectedTestResult]:
    """Run browser selectors against Harness-started services and audit Playwright's JSON result."""

    def failure(message: str) -> HarnessError:
        return HarnessError("hoc_selected_tests_failed", message, run_id=run_id)

    logs = []
    name = f"hoc_selected_tests_{uuid4().hex}.json"
    report_path = root / "docs" / "sdlc-local" / name
    try:
        browser_tests = policy.profile.browser_tests
        npx = _npx(failure)
        with integration_e2e_session(root, store=store, run_id=run_id, verification_policy=policy) as scoped, \
                (seed_session(root) if seed_session else nullcontext({})) as seed_env:
            for test in tests:
                entry = {"test": test}
                logs.append(entry)
                path, line = Path(test["path"]), test["line"]
                if (test["level"] not in {"api", "ui"} or path.anchor or not path.parts or ".." in path.parts
                        or not (root / path).resolve().is_relative_to(root.resolve()) or (line is not None and line < 1)):
                    raise ValueError("Expected a repo-relative api or ui test and an optional positive line")
                # Playwright interprets file filters as regexes. Match a literal path suffix on either OS.
                parts = ["".join(ch if not ch.isascii() or ch.isalnum() or ch in "_-" else f"\\x{ord(ch):02x}"
                                 for ch in part) for part in path.parts]
                separator = r"[/\\]"
                selector = separator + separator.join(parts) + "$"
                if line is not None:
                    selector += f":{line}"
                argv = [npx, "playwright", "test", selector, "--config", AGENT_CONFIG, "--reporter=json",
                        "--retries=0", "--pass-with-no-tests"]
                try:
                    env = {**allowed_environment(), **scoped, **seed_env}
                    portable = path.name.endswith(browser_tests.seed_suffix)
                    from ....verification.seed_spec import child_env, seed_spec_environment
                    with (seed_spec_environment(seed_env) if portable else nullcontext({})) as case:
                        result = run_bounded(
                            argv, cwd=str(root), timeout=browser_tests.command.timeout,
                            env={**(child_env(env, case) if portable else env),
                                 "PLAYWRIGHT_JSON_OUTPUT_FILE": str(report_path)},
                        )
                    entry.update(argv=argv, returncode=result.returncode, stdout=result.stdout, stderr=result.stderr)
                    report = json.loads(report_path.read_text(encoding="utf-8"))
                    entry["report"] = report
                    entry["status"] = _selected_status(report, root.resolve(), test, result.returncode)
                finally:
                    report_path.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, TypeError, HarnessError, subprocess.TimeoutExpired) as exc:
        store.write_json_artifact(run_id, name, {"tests": logs, "error": str(exc)})
        raise failure(f"Could not verify selected tests ({name}): {exc}") from exc
    log_ref = store.relative(store.write_json_artifact(run_id, name, {"tests": logs}))
    return [{"status": entry["status"], "log_ref": log_ref} for entry in logs]
