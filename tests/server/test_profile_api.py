"""API của trang Hồ sơ repo: bắt đầu nhận diện, đọc một lần nhận diện và kho hồ sơ."""

from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from sdlc_harness.storage.runtime import RuntimeStore
from sdlc_server.http import ApiServerConfig, create_server
from sdlc_server.operations import OperationManager, OperationStore
from sdlc_server.operations.process import PROCESS_ACTIONS

TOKEN = "profile-api-token"


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("SDLC_API_TOKEN", TOKEN)
    monkeypatch.setattr("sdlc_server.operations.process.PROCESS_ACTIONS", frozenset())
    commands = []

    class Service:
        root = tmp_path

        def execute(self, command):
            commands.append(command)
            return {"ok": True, "run_id": command.arguments["run_id"], "status": "waiting_approval"}

    runtime = tmp_path / ".runtime"
    manager = OperationManager(store=OperationStore(runtime_root=runtime), application_service=Service(), queue_limit=4,
                               public_value=lambda value: value)
    server = create_server(config=ApiServerConfig(port=0, token=TOKEN, queue_limit=4, shutdown_timeout_seconds=1),
                           root=tmp_path, runtime_root=runtime, operation_manager=manager)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call(path, body=None, token=TOKEN):
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Idempotency-Key": "k-1"}
        request = Request(f"http://127.0.0.1:{server.server_address[1]}/api/v1{path}", headers=headers,
                          data=None if body is None else json.dumps(body).encode("utf-8"))
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    call.runtime, call.commands, call.manager = runtime, commands, manager
    yield call
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


def _record(runtime: Path, run_id: str, **changes) -> None:
    folder = runtime / "runs" / run_id
    folder.mkdir(parents=True)
    record = {"run_id": run_id, "status": "waiting_approval", "step": None, "repo": str(runtime / "secret-place" / "shop"), "base_branch": "main",
              "commit": "a" * 40, "created_at": "2026-12-31T00:00:00Z", "questions": [], "rounds": [],
              "profile": {"unit": {"adapter_source": "open('C:/x')"}}, **changes}
    (folder / "onboarding.json").write_text(json.dumps(record), encoding="utf-8")


def test_the_page_starts_an_onboarding_and_knows_its_id_at_once(server):
    body = {"repo": "D:/shop", "base_branch": "main", "requested_by": "owner"}
    status, receipt = server("/repo-profiles/onboardings", body)
    assert status == 202 and receipt["run_id"].startswith("onboard_")
    assert server("/repo-profiles/onboardings", body)[1]["operation_id"] == receipt["operation_id"]  # gửi lại không tạo lần hai
    server.manager._queue.join()
    command, = server.commands
    assert command.name == "onboard-repo" and dict(command.arguments) == {**body, "run_id": receipt["run_id"]}
    assert server("/repo-profiles/onboardings", {"requested_by": "owner"})[0] == 400
    assert server("/repo-profiles", token="wrong")[0] == 401


def test_a_running_onboarding_without_its_lock_is_reported_as_interrupted(server):
    _record(server.runtime, "onboard_dead", status="running", step="check", check_id="check_1")
    _record(server.runtime, "onboard_live", status="running", step="check", check_id="check_1")
    (server.runtime / "runs" / "check_1").mkdir()
    (server.runtime / "runs" / "check_1" / "report.json").write_text(json.dumps({"rows": [{"function": "unit"}]}), encoding="utf-8")
    with RuntimeStore(repo_root=server.runtime.parent, runtime_root=server.runtime).run_lock("onboard_live"):
        found = {row["run_id"]: row["status"] for row in server("/repo-profiles")[1]["onboardings"]}
        live = server("/repo-profiles/onboardings/onboard_live")[1]
    assert found == {"onboard_dead": "interrupted", "onboard_live": "running"}
    assert live["trial"] == [{"function": "unit"}]


def test_a_reader_sees_the_exact_profile_but_not_where_the_repo_is(server):
    _record(server.runtime, "onboard_done")
    status, record = server("/repo-profiles/onboardings/onboard_done")
    assert status == 200 and record["repo_name"] == "shop" and "secret-place" not in json.dumps(record)
    assert record["profile"]["unit"]["adapter_source"] == "open('C:/x')"
    assert server("/repo-profiles/onboardings/onboard_none")[0] == 404
    assert server("/repo-profiles/onboardings/..%2F..")[0] == 400


def test_long_onboarding_steps_survive_a_server_restart():
    assert {"onboard_repo", "answer_repo_profile"} <= PROCESS_ACTIONS and "approve_repo_profile" not in PROCESS_ACTIONS
