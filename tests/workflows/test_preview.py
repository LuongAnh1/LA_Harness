"""The web of a resting run: its own database project, the real services helper, and a clean stop (no Docker)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import shutil
from threading import Thread
import time
from types import SimpleNamespace
from urllib.request import urlopen

import pytest

from sdlc_harness.application.hoc_read import _preview
from sdlc_harness.core.errors import HarnessError
from sdlc_harness.profiles import RepoProfile, get_repo_profile
from sdlc_harness.storage.runtime import RuntimeStore
from sdlc_harness.verification.policy import VerificationStagePolicy
from sdlc_harness.verification.runner import run_scoped_env
from sdlc_harness.workflows import preview
from sdlc_harness.workflows.execution.qa.copies import _port_free

from tests._support import REPO_ROOT

RUN = "run_20261227_000000_abcdef12"
DATABASE = get_repo_profile("typescript_fullstack_v1").database
_SERVE = "require('http').createServer((q, r) => r.end(process.env.DATABASE_URL || 'web')).listen(%s, '127.0.0.1')"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    if shutil.which("node") is None:
        pytest.skip("Node is unavailable.")
    store = RuntimeStore(repo_root=REPO_ROOT, runtime_root=tmp_path / "runtime")
    store.run_dir(RUN).mkdir(parents=True)
    root = tmp_path / "worktree"
    root.mkdir()
    source = get_repo_profile("typescript_fullstack_v1").to_dict()
    source["app"].update(
        build={"run": ["node", "-e", "require('fs').mkdirSync(process.argv[1])", "{out_dir}"], "timeout": 30},
        processes=[
            {"name": "api", "run": ["node", "-e", _SERVE % "process.env.API_PORT"],
             "env": {"API_PORT": "{api_port}", "DATABASE_URL": "{database_url}"}, "ready": "{api_url}/health"},
            {"name": "web", "run": ["node", "-e", "delete process.env.DATABASE_URL;" + _SERVE % "+process.argv[1]", "{web_port}"],
             "ready": "{web_url}"},
        ])
    policy = VerificationStagePolicy(RepoProfile.from_dict(source))
    commands, broken = [], set()
    names = {"postgres": "up", "--remove-orphans": "down"}  # the last word of the Harness's two compose commands

    def command(_root, argv, env, **_):
        name = names.get(argv[-1], argv[-1])
        commands.append((name, env.get("COMPOSE_PROJECT_NAME")))
        if name in broken:
            raise ValueError(f"{name} broke")

    monkeypatch.setattr(preview, "_must_run", command)
    monkeypatch.setattr(preview, "verification_policy_for_state", lambda _state, run_id: policy)
    monkeypatch.setattr(preview, "AgentWorktrees", lambda _settings, run_id: SimpleNamespace(
        root=lambda _agent: root, _git=lambda *_: SimpleNamespace(stdout=b"0123456789\n")))
    monkeypatch.setattr(preview.VerificationRunner, "prepare_worktree", lambda _self, **_: ())
    return SimpleNamespace(store=store, commands=commands, broken=broken, run=store.run_dir(RUN),
                           serve=lambda: preview.run_preview(None, store, {"run_id": RUN, "status": "requirement_paused"}))


def request_stop(rig, at=None):
    rig.store._write_json(rig.run / "stop_request.json",
                          {"requested_at": (at or datetime.now(timezone.utc)).isoformat(), "reason": "xong"})


def test_the_web_runs_on_its_own_database_until_the_owner_stops_it(rig):
    request_stop(rig, datetime.now(timezone.utc) - timedelta(minutes=1))  # left by an earlier command: ignored
    result = {}
    worker = Thread(target=lambda: result.update(rig.serve()), daemon=True)
    worker.start()
    deadline = time.monotonic() + 30
    while (_preview(rig.run) or {}).get("step") != "ready":
        assert worker.is_alive() and time.monotonic() < deadline
        time.sleep(0.05)
    status = _preview(rig.run)
    own = run_scoped_env(status["scope"], DATABASE)
    assert own["COMPOSE_PROJECT_NAME"] != run_scoped_env(RUN, DATABASE)["COMPOSE_PROJECT_NAME"]
    assert urlopen(status["api_url"]).read().decode() == own["DATABASE_URL"]
    assert urlopen(status["web_url"]).read() == b"web" and status["commit"] == "0123456789"
    request_stop(rig)
    worker.join(timeout=30)
    assert result == {"ok": True, "run_id": RUN, "status": "requirement_paused"}
    assert [name for name, _ in rig.commands] == ["info", "up", "db:migrate", "db:seed", "db:seed", "down"]
    assert {project for _, project in rig.commands[1:]} == {own["COMPOSE_PROJECT_NAME"]}
    assert _port_free(int(status["web_url"].rsplit(":", 1)[1])) and not (rig.run / "preview/web").exists()
    assert _preview(rig.run) is None and not (rig.run / "preview/status.json").exists()


def test_a_failure_is_shown_and_a_database_left_behind_is_removed_first_next_time(rig):
    rig.broken.update({"db:migrate", "down"})
    with pytest.raises(HarnessError, match="db:migrate broke"):
        rig.serve()
    left = _preview(rig.run)
    assert left["step"] == "failed" and left["error_code"] == "preview_failed" and left["scope"]
    rig.broken.clear()
    rig.commands.clear()
    rig.broken.add("db:seed")
    with pytest.raises(HarnessError):
        rig.serve()
    assert [name for name, _ in rig.commands] == ["info", "down", "up", "db:migrate", "db:seed", "down"]
    assert {project for _, project in rig.commands[1:]} == {run_scoped_env(left["scope"], DATABASE)["COMPOSE_PROJECT_NAME"]}
    assert "scope" not in _preview(rig.run)


def test_docker_off_has_its_own_code_and_a_killed_preview_is_not_reported_as_running(rig):
    rig.broken.add("info")
    with pytest.raises(HarnessError) as error:
        rig.serve()
    assert error.value.error_code == _preview(rig.run)["error_code"] == "preview_docker_unavailable"
    (rig.run / "preview/status.json").write_text(json.dumps({"step": "ready", "scope": "x"}), encoding="utf-8")
    assert _preview(rig.run) is None
