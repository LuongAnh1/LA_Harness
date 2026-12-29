"""The integration agent's e2e session with a fake runner and a fake service process (no Docker, no browser)."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from hashlib import sha256
from io import BytesIO
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import threading
from types import SimpleNamespace

import pytest

from sdlc_harness.core.errors import HarnessError
from sdlc_harness.verification.policy import VerificationStagePolicy
from sdlc_harness.profiles import RepoProfile, get_repo_profile
from sdlc_harness.storage.runtime import RuntimeStore
from sdlc_harness.workflows.execution.engine import e2e as e2e
from sdlc_harness.workflows.execution.qa import copies as hoc_qa_copies
from sdlc_harness.workflows.execution.ux import runtime as ux_runtime
from sdlc_harness.workflows.execution.qa.control import control_server
from sdlc_harness.workflows.execution.agent_tools.seed_tool import _case_server
from sdlc_harness.verification import seed_spec
from sdlc_harness.verification.seed_spec import child_env, run as run_seed_spec, seed_spec_environment

RUN = "run_20261128_120000_00000003"
POLICY = VerificationStagePolicy(get_repo_profile("typescript_fullstack_v1"))


def test_portable_seed_spec_has_its_own_api_and_role_and_releases_failed_case():
    closed = []

    @contextmanager
    def disposable():
        try:
            yield {"apiUrl": "http://127.0.0.1:32123", "databaseUrl": "postgresql://case/table_test"}
        finally:
            closed.append(True)

    with _case_server(lambda: pytest.fail("unexpected legacy seed session"), disposable) as control:
        repo = {"database_env": {"DATABASE_URL": "{database_url}", "STORE_DSN": "{database_url}?schema=public"}}
        session = {**control, seed_spec.REPO: json.dumps(repo)}
        with pytest.raises(RuntimeError, match="assertion failed"):
            with seed_spec_environment(session) as case:
                env = child_env({**session, "DATABASE_URL": "shared", "POSTGRES_PASSWORD": "admin",
                                 "SOME_PRIVATE_TOKEN": "credential"}, case)
                assert env["DATABASE_URL"] == env["SEED_CASE_DATABASE_URL"] == "postgresql://case/table_test"
                assert env["STORE_DSN"] == "postgresql://case/table_test?schema=public"
                assert env["SEED_CASE_API_URL"] == "http://127.0.0.1:32123"
                assert not {"SDLC_SEED_TOKEN", "POSTGRES_PASSWORD", "SOME_PRIVATE_TOKEN"}.intersection(env)
                raise RuntimeError("assertion failed")
        assert closed == [True]


@pytest.mark.parametrize("path", ["../other.seed.spec.ts", "tests/e2e/../../other.seed.spec.ts",
                                  "tests/e2e/ordinary.spec.ts", "tests/e2e/missing.seed.spec.ts"])
def test_file_seed_runner_rejects_invalid_spec_before_opening_database(tmp_path, monkeypatch, path):
    monkeypatch.setenv(seed_spec.REPO, json.dumps({"folder": "tests/e2e", "suffix": ".seed.spec.ts"}))
    with pytest.raises(ValueError, match="repo-relative"):
        run_seed_spec(tmp_path.resolve(), path)


def test_seed_tool_reseeds_the_open_case_and_cleans_up_abandoned_cases(tmp_path):
    opened, closed, writes = [], [], []

    @contextmanager
    def open_case():
        database = f"case-{len(opened)}"
        opened.append(database)

        def seed(argv, *, cwd, timeout, env):
            writes.append((env["DATABASE_URL"], argv))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with control_server(tmp_path, database, env={}, argv=["pinned-seed"], runner=seed,
                            database=POLICY.profile.database) as control:
            try:
                yield {"apiUrl": database, "controlUrl": control["SDLC_QA_CONTROL_URL"],
                       "token": control["SDLC_QA_CONTROL_TOKEN"]}
            finally:
                closed.append(database)

    with _case_server(open_case) as env:
        subprocess.run(["node", "--input-type=module", "-e", """
            import assert from 'node:assert/strict';
            const { openSeedDatabase } = await import(process.env.SDLC_SEED_TOOL);
            const denied = await fetch(process.env.SDLC_SEED_URL + '/open', { method: 'POST' });
            assert.equal(denied.status, 403);
            const first = await openSeedDatabase();
            const other = await openSeedDatabase();
            assert.notEqual(first.apiUrl, other.apiUrl);
            await first.reseed();
            await first.reseed();
            await first.close();
        """], env={**os.environ, **env}, check=True, timeout=20)
        assert closed == ["case-0"]
    assert closed == opened == ["case-0", "case-1"]
    assert writes == [("case-0", ["pinned-seed"])] * 2


@pytest.fixture
def session(tmp_path, monkeypatch):
    store = RuntimeStore(repo_root=tmp_path, runtime_root=tmp_path / "runtime")
    root = tmp_path / "h"
    root.mkdir()
    seen = {"stages": [], "apps": [], "stopped": [], "busy": (), "prepared": "passed", "boots": True}

    class Runner:
        def run_harness_stages(self, *, target_path, run_id, verification_policy, stage_ids):
            assert target_path == root and run_id == RUN
            seen["stages"].append(stage_ids)
            return SimpleNamespace(status=seen["prepared"], reason="prepare failed", to_dict=lambda: {})

    def start_app(stack, where, app, *, name, env, database_url, ports, out_dir, log_path):
        assert where == root and database_url == env["DATABASE_URL"] and not out_dir.is_relative_to(root)
        if not seen["boots"]:
            raise HarnessError("hoc_qa_copy_failed", "api exited with 1")
        seen["apps"].append((app, ports, env))
        stack.callback(seen["stopped"].append, "app")
        return "http://127.0.0.1:3001", "http://127.0.0.1:4173", []

    monkeypatch.setattr(e2e, "VerificationRunner", Runner)
    monkeypatch.setattr(e2e, "sandbox_browsers", lambda runtime_root: tmp_path / "browsers")
    monkeypatch.setattr(e2e.shutil, "which", lambda name: "npx-fake")
    monkeypatch.setattr(e2e, "database_client", lambda runtime_root: tmp_path / "qa-tools")
    monkeypatch.setattr(hoc_qa_copies, "start_app", start_app)
    monkeypatch.setattr(hoc_qa_copies, "_port_free", lambda port: port not in seen["busy"])
    return store, root, seen, tmp_path


def test_session_prepares_the_database_starts_the_profile_app_and_cleans_up(session):
    store, root, seen, tmp_path = session
    with e2e.integration_e2e_session(root, store=store, run_id=RUN, verification_policy=POLICY) as env:
        config = (root / e2e.AGENT_CONFIG).read_text(encoding="utf-8")
        assert 'import base from "../../playwright.config"' in config and "webServer: undefined" in config
        assert 'testDir: "../../tests/e2e"' in config and '"**/*.seed.spec.ts"' in config
        assert (env["SDLC_QA_API_URL"], env["SDLC_QA_WEB_URL"]) == ("http://127.0.0.1:3001", "http://127.0.0.1:4173")
        assert not seen["stopped"]
        assert env["SDLC_E2E_CONFIG"] == e2e.AGENT_CONFIG and env["CI"] == "1"
        assert env["DATABASE_URL"].startswith("postgresql://") and env["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path / "browsers")
    assert seen["stages"] == [("database_ready", "migrate_and_seed")]
    (app, ports, app_env), = seen["apps"]
    assert app == POLICY.profile.app and ports == (3001, 4173)  # where Conduit's browser specs call the app
    assert app_env["DATABASE_URL"] == env["DATABASE_URL"] and seen["stopped"] == ["app"]
    assert list((root / "docs/sdlc-local").iterdir()) == []
    assert e2e.e2e_command().endswith("playwright test <spec files> --config " + e2e.AGENT_CONFIG)


def test_session_reads_the_browser_test_folder_config_and_ports_from_the_profile(session):
    store, root, seen, _ = session
    source = POLICY.profile.to_dict()
    source["components"][-1]["editable_roots"] = ["checks/browser"]
    source["browser_tests"].update(folder="checks/browser", config="checks/pw.config.ts", suffixes=[".pw.ts"],
                                   ports={"api_port": 5001, "web_port": 5002})
    policy = VerificationStagePolicy(RepoProfile.from_dict(source))
    with e2e.integration_e2e_session(root, store=store, run_id=RUN, verification_policy=policy):
        config = (root / e2e.AGENT_CONFIG).read_text(encoding="utf-8")
        assert 'import base from "../../checks/pw.config"' in config
        assert 'testDir: "../../checks/browser"' in config and '"**/*.seed.pw.ts"' in config
    assert seen["apps"][0][1] == (5001, 5002)
    seen["busy"] = (5002,)  # another app there would answer the specs in place of this one
    with pytest.raises(HarnessError, match="Port 5002 is in use"):
        with e2e.integration_e2e_session(root, store=store, run_id=RUN, verification_policy=policy):
            raise AssertionError("the turn must not start")


def test_the_harness_installs_its_own_database_client_once(tmp_path, monkeypatch):
    calls = []

    def npm(argv, *, cwd, env, timeout):
        calls.append(argv)
        package = Path(cwd) / "node_modules/pg/package.json"
        package.parent.mkdir(parents=True, exist_ok=True)
        package.write_text(json.dumps({"version": argv[-1].removeprefix("pg@")}), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(e2e, "run_bounded", npm)
    monkeypatch.setattr(e2e.shutil, "which", lambda name: name)
    tools = e2e.database_client(tmp_path)
    assert tools == tmp_path.resolve() / "qa-tools" and e2e.database_client(tmp_path) == tools and len(calls) == 1
    assert "--ignore-scripts" in calls[0] and (tools / "package.json").is_file()
    (tools / "node_modules/pg/package.json").write_text('{"version": "0.0.1"}', encoding="utf-8")
    e2e.database_client(tmp_path)
    assert len(calls) == 2
    (tools / "node_modules/pg/package.json").unlink()
    monkeypatch.setattr(e2e, "run_bounded", lambda *_, **__: SimpleNamespace(returncode=1, stdout="", stderr="no network"))
    with pytest.raises(HarnessError, match="no network"):
        e2e.database_client(tmp_path)


def test_a_fresh_database_session_recreates_the_run_database_before_migrations(session, monkeypatch):
    """Owner 2026-11-30 (r4 epoch 4): QA sessions and evidence runs start from migrations and the seed alone; S4's
    sessions keep the database as it is."""

    from sdlc_harness.workflows.execution.qa import copies as hoc_qa_copies

    store, root, seen, tmp_path = session
    recreated = []
    monkeypatch.setattr(hoc_qa_copies, "recreate_database",
                        lambda where, admin: recreated.append((where, admin, list(seen["stages"]))))
    with e2e.integration_e2e_session(root, store=store, run_id=RUN, verification_policy=POLICY, fresh_database=True):
        pass
    assert len(recreated) == 1 and recreated[0][0] == tmp_path / "qa-tools" and recreated[0][1].startswith("postgresql://")
    assert recreated[0][2] == [("database_ready",)]  # the server is up, nothing migrated yet
    assert seen["stages"] == [("database_ready",), ("database_ready", "migrate_and_seed")]


@pytest.mark.parametrize("opens_app", [True, False])
def test_ux_session_requires_an_app_page_and_cleans_up_on_error(session, monkeypatch, opens_app):
    store, root, seen, tmp_path = session
    web, api, tools = "http://127.0.0.1:4173", "http://127.0.0.1:3001", tmp_path / "qa-tools"
    monkeypatch.setattr(ux_runtime, "database_client", lambda runtime_root: tools)
    entry = store.runtime_root / "qa-tools/node_modules/chrome-devtools-mcp/mcp.js"
    register = store.runtime_root / "qa-tools/node_modules/react-devtools-cdt-mcp/dist/register.js"
    axe = store.runtime_root / "qa-tools/node_modules/axe-core/axe.min.js"
    guidance = store.runtime_root / "qa-tools/node_modules/modern-web-guidance/skills/modern-web-guidance/modern-web.mjs"
    monkeypatch.setattr(ux_runtime, "mcp_tools", lambda _: {"entry": entry, "register": register, "guidance": guidance})
    monkeypatch.setattr(ux_runtime, "axe_script", lambda _: axe)
    node, browser = tmp_path / "node.exe", tmp_path / "chromium.exe"
    browser.touch()
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setattr(ux_runtime.shutil, "which", lambda name: str(node) if name == "node" else "npx-fake")

    def chromium_path(argv, *, cwd, env, timeout):
        assert argv[:2] == [str(node), "-e"] and "chromium.executablePath()" in argv[2] and cwd == str(root)
        return SimpleNamespace(returncode=0, stdout=f"{browser}\n")

    monkeypatch.setattr(ux_runtime, "run_bounded", chromium_path)
    db, bound, checked, stopped, launched = [], [], [], [], []
    monkeypatch.setattr(hoc_qa_copies, "recreate_database",
                        lambda where, admin: db.append((where, admin, list(seen["stages"]))))
    base = 41000 + int(sha256(RUN.encode()).hexdigest(), 16) % 4000 * 4
    clock = SimpleNamespace(now=0.0)

    def sleep(seconds):
        clock.now += seconds

    monkeypatch.setattr(ux_runtime, "time", SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))

    def port_free(port):
        if port >= base:
            bound.append(port)
        return port != base  # reserved by Windows

    def answer(url, *, timeout):
        checked.append(url)
        clock.now += 5  # waiting for CDP uses part of the app page's startup budget
        return nullcontext(SimpleNamespace(status=200))

    def list_targets(url, *, timeout):
        checked.append(url)
        targets = [{"type": "page", "url": "about:blank"}, {"type": "page", "url": web + "0/"},
                   {"type": "service_worker", "url": web + "/sw.js"}]
        if opens_app and len(checked) > 2:
            targets.append({"type": "page", "url": web + "/#/"})
        return BytesIO(json.dumps(targets).encode())

    monkeypatch.setattr(ux_runtime, "pick_ports",
                        lambda run_id, count: hoc_qa_copies.pick_ports(run_id, count, free=port_free))
    monkeypatch.setattr(hoc_qa_copies, "urlopen", answer)
    monkeypatch.setattr(ux_runtime, "urlopen", list_targets)
    monkeypatch.setattr(hoc_qa_copies, "kill_process_tree", stopped.append)
    chrome = SimpleNamespace(poll=lambda: None, wait=lambda *, timeout: None)

    def launch(argv, **kwargs):
        assert Path(argv[3].removeprefix("--user-data-dir=")).is_dir()
        launched.append((argv, kwargs))
        return chrome

    monkeypatch.setattr(ux_runtime.subprocess, "Popen", launch)
    # ux runs the journeys it adapts (owner 2026-12-01): a read-only role and the reseed control for its turn
    test_services = []

    @contextmanager
    def database_role(where, admin, *, seed=False):
        name = "writable" if seed else "readonly"
        test_services.append((name, where, admin))
        try:
            yield f"postgresql://{name}@127.0.0.1:5432/conduit"
        finally:
            test_services.append((name + " dropped", where, admin))

    @contextmanager
    def control_server(where, admin, *, env, argv, database):
        assert database is POLICY.profile.database
        test_services.append(("control", where, admin))
        try:
            yield {"SDLC_QA_CONTROL_URL": "http://127.0.0.1:9", "SDLC_QA_CONTROL_TOKEN": "t"}
        finally:
            test_services.append(("control stopped", where, admin))

    monkeypatch.setattr(ux_runtime, "readonly_role", database_role)
    monkeypatch.setattr(ux_runtime, "database_role", database_role)
    monkeypatch.setattr(ux_runtime, "control_server", control_server)
    cdp = f"http://127.0.0.1:{base + 1}"
    with pytest.raises(RuntimeError if opens_app else HarnessError) as error:
        with ux_runtime.ux_session(root, store=store, run_id=RUN, verification_policy=POLICY,
                                   web_package="apps/web") as services:
            assert opens_app, "the session must not yield without an app page"
            vite = (root / ux_runtime.VITE_CONFIG).read_text(encoding="utf-8")
            assert 'import base from "../../../apps/web/vite.config"' in vite
            assert 'import "react-devtools-cdt-mcp/register";' in vite and '"index.html"' in vite
            assert f'replacement: "{register.as_posix()}"' in vite
            assert f'allow: [workspace, "{(store.runtime_root / "qa-tools").as_posix()}"]' in vite
            assert "port:" not in vite and "strictPort" not in vite
            app = seen["apps"][0][0]  # the profile's API, and the web served from its sources
            assert app.build is None and app.processes[:-1] == POLICY.profile.app.api_processes
            assert app.processes[-1].run == ux_runtime._DEV_SERVER and ux_runtime.VITE_CONFIG in ux_runtime._DEV_SERVER
            assert dict(app.processes[-1].env) == {"VITE_API_BASE_URL": "{api_url}"} and app.processes[-1].cwd == "."
            assert (services["web_url"], services["api_url"], services["cdp_url"]) == (web, api, cdp)
            assert services["env"]["CI"] == "1"
            mcp = services["mcp"]("reviewer-ux", tmp_path / "review_mcp.log")
            assert mcp.node == node and mcp.log_path == tmp_path / "review_mcp.log"
            assert mcp.args == (entry.as_posix(), f"--browserUrl={cdp}", "--category-experimental-third-party",
                                "--no-usage-statistics", "--no-performance-crux", "--javascriptEvaluation=false",
                                f"--allowedUrlPattern={web}/*", f"--allowedUrlPattern={api}/*")
            assert services["mcp"]("ux", tmp_path / "ux_mcp.log").args == mcp.args
            tests = services["test_env"]
            # journeys only read; browser specs clean up by SQL in this session's fresh database (owner 2026-12-27)
            assert tests["SDLC_QA_DATABASE_URL"] == "postgresql://readonly@127.0.0.1:5432/conduit"
            assert tests["DATABASE_URL"] == "postgresql://writable@127.0.0.1:5432/conduit"
            assert (tests["SDLC_QA_WEB_URL"], tests["SDLC_QA_API_URL"]) == (web, api)
            assert tests["SDLC_QA_CONTROL_URL"] == "http://127.0.0.1:9" and tests["SDLC_E2E_CONFIG"] == e2e.AGENT_CONFIG
            assert tests.get("POSTGRES_PASSWORD", "") == ""  # never the admin credentials
            assert (tests["SDLC_QA_UX"], tests["SDLC_QA_UX_PRINT"], tests["SDLC_QA_AXE_PATH"]) == ("1", "1", str(axe))
            raise RuntimeError("turn interrupted")

    (argv, options), = launched
    profile = Path(argv[3].removeprefix("--user-data-dir="))
    assert argv == [str(browser), "--headless=new", f"--remote-debugging-port={base + 1}",
                    f"--user-data-dir={profile}", "--no-first-run", web]
    assert options["cwd"] == root
    assert checked[0] == f"{cdp}/json/version" and set(checked[1:]) == {f"{cdp}/json/list"}
    if opens_app:
        assert str(error.value) == "turn interrupted" and len(checked) == 3
    else:
        assert error.value.error_code == "hoc_ux_session_failed" and clock.now == 30
        chrome_log, = store.run_dir(RUN).glob("artifacts/hoc_ux_chrome_*.log")
        assert str(browser) in str(error.value) and str(chrome_log) in str(error.value)
    assert seen["stages"] == [("database_ready",), ("database_ready", "migrate_and_seed")]
    assert bound == [base, base + 1]
    assert stopped == [chrome] and not profile.exists() and seen["stopped"] == ["app"]
    admin = seen["apps"][0][2]["DATABASE_URL"]
    assert db == [(tools, admin, [("database_ready",)])]
    for name in (ux_runtime.VITE_CONFIG, e2e.AGENT_CONFIG):
        assert not (root / name).exists()
    # the roles and the control server end before the services (their ExitStack closes first)
    assert test_services == [(name, root if name.startswith("control") else tools, admin) for name in (
        "readonly", "writable", "control", "control stopped", "writable dropped", "readonly dropped")]


@pytest.mark.parametrize("install", ["PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"])
def test_chrome_prefers_installed_google_chrome(tmp_path, monkeypatch, install):
    for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(tmp_path / key))
    chrome = tmp_path / install / "Google/Chrome/Application/chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.touch()
    monkeypatch.setattr(ux_runtime, "run_bounded", lambda *args, **kwargs: pytest.fail("unexpected Chromium lookup"))
    assert ux_runtime._chrome(tmp_path, tmp_path / "node.exe", RUN) == chrome


def test_recreate_database_drops_and_creates_the_run_database_from_the_maintenance_database(tmp_path, monkeypatch):
    from sdlc_harness.workflows.execution.qa import copies as hoc_qa_copies

    calls = []
    monkeypatch.setattr(hoc_qa_copies, "run_bounded",
                        lambda argv, **kwargs: calls.append((argv, kwargs["env"]["DATABASE_URL"]))
                        or SimpleNamespace(returncode=0, stderr=""))
    hoc_qa_copies.recreate_database(tmp_path, "postgresql://postgres:postgres@127.0.0.1:50233/sdlc_app")
    (argv, url), = calls
    assert argv[-3:] == ["fresh", "postgres", "sdlc_app"] and url.endswith(":50233/postgres")
    assert 'if (action === "fresh") await client.query("CREATE DATABASE " + copy);' in argv[2]


@pytest.mark.parametrize(("prepared", "boots", "message"), [
    ("failed", True, "Preparing the database failed"),
    ("passed", False, "The services did not start.*api exited with 1"),
])
def test_session_fails_closed_and_leaves_nothing_staged(session, prepared, boots, message):
    store, root, seen, _ = session
    seen.update(prepared=prepared, boots=boots)
    with pytest.raises(HarnessError, match=message) as error:
        with e2e.integration_e2e_session(root, store=store, run_id=RUN, verification_policy=POLICY):
            raise AssertionError("the turn must not start")
    assert error.value.error_code == "hoc_e2e_session_failed"
    assert not (root / e2e.AGENT_CONFIG).exists()


@pytest.mark.skipif(os.name != "nt", reason="the browser copy is for the Windows Codex sandbox")
def test_sandbox_browsers_copies_the_needed_browsers_once(tmp_path, monkeypatch):
    source = tmp_path / "ms-playwright"
    for name in ("chromium_headless_shell-1248", "ffmpeg-1013", "chromium-1248"):
        (source / name).mkdir(parents=True)
        (source / name / "marker.txt").write_text(name, encoding="utf-8")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(source))
    target = e2e.sandbox_browsers(tmp_path / "runtime")
    assert sorted(path.name for path in target.iterdir()) == ["chromium_headless_shell-1248", "ffmpeg-1013"]
    (target / "ffmpeg-1013" / "marker.txt").write_text("kept", encoding="utf-8")
    e2e.sandbox_browsers(tmp_path / "runtime")
    assert (target / "ffmpeg-1013" / "marker.txt").read_text(encoding="utf-8") == "kept"


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to rename a folder with an open file")
def test_sandbox_browsers_waits_while_another_process_reads_the_copy(tmp_path, monkeypatch):
    source = tmp_path / "ms-playwright" / "ffmpeg-1013"
    source.mkdir(parents=True)
    (source / "marker.txt").write_text("browser", encoding="utf-8")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(source.parent))
    copytree = shutil.copytree

    def scanned(entry, temporary):  # the virus scanner opens the new files for a moment
        copytree(entry, temporary)
        threading.Timer(0.3, (temporary / "marker.txt").open("rb").close).start()

    monkeypatch.setattr(shutil, "copytree", scanned)
    target = e2e.sandbox_browsers(tmp_path / "runtime")
    assert [path.name for path in target.iterdir()] == ["ffmpeg-1013"]
    assert (target / "ffmpeg-1013" / "marker.txt").read_text(encoding="utf-8") == "browser"


@pytest.mark.parametrize(("status", "code", "expected"), [
    ("passed", 0, "passed"),
    ("failed", 1, "failed"),
    ("timedOut", 1, "failed"),
    (None, 0, "not_found"),
    ("skipped", 0, None),
    ("failed", 0, None),
    ("wrong_file", 0, None),
    ("global_error", 1, None),
])
def test_selected_tests_uses_json_report_and_logs_each_call(session, monkeypatch, status, code, expected):
    store, root, seen, _ = session
    report_paths = []

    def run(argv, *, cwd, env, timeout):
        assert argv[:3] == ["npx-fake", "playwright", "test"]
        pattern, line = argv[3].rsplit(":", 1)
        assert line == "7"
        assert re.search(pattern, str(root / "tests/e2e/nested/a[1].spec.ts"))
        assert not re.search(pattern, str(root / "tests/e2e/nested/aX1Y.spec.ts"))
        assert argv[4:] == ["--config", e2e.AGENT_CONFIG, "--reporter=json", "--retries=0", "--pass-with-no-tests"]
        assert env["DATABASE_URL"].startswith("postgresql://") and env["SDLC_E2E_CONFIG"] == e2e.AGENT_CONFIG
        assert env["SDLC_SEED_TOOL"] == "test-tool"
        assert cwd == str(root) and timeout > 0
        report = {"config": {"rootDir": str(root / "tests/e2e")}, "errors": [], "suites": []}
        if status == "global_error":
            report["errors"].append({"message": "load failure"})
        elif status:
            spec = {"file": "nested/a[1].spec.ts" if status != "wrong_file" else "unrelated.spec.ts", "line": 7,
                    "tests": [{"expectedStatus": "passed", "results": [{"status": status}]}]}
            report["suites"] = [{"suites": [{"specs": [spec]}]}]
        path = Path(env["PLAYWRIGHT_JSON_OUTPUT_FILE"])
        path.write_text(json.dumps(report), encoding="utf-8")
        report_paths.append(path)
        return SimpleNamespace(returncode=code, stdout="conflicting prose: 1 failed", stderr="")

    monkeypatch.setattr(e2e, "run_bounded", run)
    tests = [{"path": "tests/e2e/nested/a[1].spec.ts", "line": 7, "level": "ui"}]
    def seed_session(path):
        assert path == root
        return nullcontext({"SDLC_SEED_TOOL": "test-tool"})
    if expected:
        results = e2e.run_selected_tests(root, tests, run_id=RUN, policy=POLICY, store=store, seed_session=seed_session)
        assert [result["status"] for result in results] == [expected]
        artifact = store.repo_root / results[0]["log_ref"]
    else:
        with pytest.raises(HarnessError) as error:
            e2e.run_selected_tests(root, tests, run_id=RUN, policy=POLICY, store=store, seed_session=seed_session)
        assert error.value.error_code == "hoc_selected_tests_failed"
        artifact, = (store.run_dir(RUN) / "artifacts").glob("hoc_selected_tests_*.json")

    result = json.loads(artifact.read_bytes())
    assert result["tests"][0]["test"] == tests[0]
    assert ("error" in result) == (not expected)
    assert len(seen["apps"]) == len(report_paths) == 1
    assert report_paths[0].parent == root / "docs/sdlc-local"
    assert not report_paths[0].exists()
