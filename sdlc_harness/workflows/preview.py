"""Chạy thử web của một run đang nghỉ cho tới khi chủ dự án bấm dừng.

API và web chạy thẳng từ worktree của run, theo công thức của QA. Database là một project Compose riêng, dựng từ
migration và seed của worktree, nên không đụng tới database của run; khi dừng thì xóa cả container lẫn volume.
Nơi gọi giữ khóa của run, nên không lệnh nào khác đổi được worktree trong lúc này. Không ghi vào `state.json`.

    `run_preview` → `_serve` → `start_app` → chờ `stop_request.json`

`runs/<id>/preview/status.json` cho trang ops biết bước đang làm và địa chỉ web. Tệp còn khóa `scope` khi không có lần
chạy thử nào nghĩa là lần trước bị ngắt trước khi xóa database, nên lần sau dùng lại đúng project đó và xóa trước."""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
import json
import subprocess
import time

from ..core.config import Settings
from ..core.errors import HarnessError
from ..core.files import retry_sharing
from ..storage.locks import RuntimeActionLock
from ..storage.runtime import RuntimeStore, utc_now_iso
from ..verification.parallel_services import parallel_services_spec
from ..verification.policy import verification_policy_for_state
from ..verification.registry import resolve_verification_stage_specs
from ..verification.runner import VerificationRunner, run_scoped_env
from ..workspaces.agent_worktrees import AgentWorktrees
from .acceptance.runtime import _must_run
from .execution.qa.copies import _port_free, pick_ports, start_app

_FAILURES = (HarnessError, OSError, ValueError, subprocess.TimeoutExpired)


def _free_scope(run_id: str) -> str:
    """A Compose project of its own whose port is free; Windows reserves port ranges that change between boots."""

    scopes = (f"{run_id}-preview-{n}" for n in range(50))
    scope = next((s for s in scopes if _port_free(int(run_scoped_env(s)["SDLC_POSTGRES_PORT"]))), None)
    if scope is None:
        raise HarnessError("preview_failed", "No free port for the preview database.", run_id=run_id)
    return scope


def run_preview(settings: Settings, store: RuntimeStore, state: dict[str, object]) -> dict[str, object]:
    """Serve the run's web until a stop request, then drop its database. The status file keeps the last failure."""

    run_id = str(state["run_id"])
    began = datetime.now(timezone.utc)
    directory = store.run_dir(run_id) / "preview"
    status = directory / "status.json"
    left = json.loads(status.read_bytes()).get("scope") if status.is_file() else None
    policy = verification_policy_for_state(state, run_id=run_id)
    stages = {item.stage_id: item for item in resolve_verification_stage_specs(policy, run_id=run_id)}
    app = parallel_services_spec(policy.project_profile_id)
    if app is None or not {"database_ready", "migrate_and_seed", "browser_e2e", "cleanup"} <= stages.keys():
        raise HarnessError("preview_unavailable", "The run's profile has no recipe to serve the app.", run_id=run_id)
    worktrees = AgentWorktrees(settings, run_id=run_id)
    root = worktrees.root(None)
    note = {"scope": left or _free_scope(run_id), "started_at": utc_now_iso(),
            "commit": worktrees._git(root, "rev-parse", "HEAD").stdout.decode("ascii").strip()}
    env = {**dict(stages["browser_e2e"].fixed_env), **run_scoped_env(note["scope"])}

    def step(name: str, **more: str) -> None:
        store._write_json(status, {**note, "step": name, **more})

    def run(stage: str) -> None:
        item = stages[stage]
        for argv in (item.argv, *item.additional_argv):
            _must_run(root / item.cwd, argv, env, timeout=item.timeout_seconds)

    def stopped() -> bool:
        try:
            request = json.loads(retry_sharing((directory.parent / "stop_request.json").read_bytes))
        except FileNotFoundError:
            return False
        return datetime.fromisoformat(request["requested_at"]) >= began  # an older one was for another command

    step("install")
    with RuntimeActionLock(store.runtime_root / "locks" / f"preview-{run_id}.lock", run_id=run_id):
        failure = None
        try:
            _serve(root, directory, run_id, policy, app, env, leftover=bool(left), step=step, run=run, stopped=stopped)
        except _FAILURES as exc:
            failure = exc
        step("stopping")
        try:
            run("cleanup")
            note.pop("scope")
        except _FAILURES as exc:
            failure = failure or exc
        if failure is None:
            status.unlink()
            return {"ok": True, "run_id": run_id, "status": state.get("status")}
        code = failure.error_code if isinstance(failure, HarnessError) else "preview_failed"
        message = failure.message if isinstance(failure, HarnessError) else str(failure)
        step("failed", error_code=code, error=message)
    raise HarnessError(code, message, run_id=run_id) from failure


def _serve(root, directory, run_id, policy, app, env, *, leftover, step, run, stopped) -> None:
    """Install, database, build, then hold the services; a stop request is honoured between the steps."""

    try:
        _must_run(root, ("docker", "info"), {}, timeout=60)
    except _FAILURES as exc:
        raise HarnessError("preview_docker_unavailable", f"Docker does not answer: {exc}", run_id=run_id) from exc
    failed = next((result for result in VerificationRunner().prepare_worktree(
        target_path=root, run_id=run_id, verification_policy=policy) if result.status != "passed"), None)
    if failed is not None:
        raise ValueError(f"{failed.reason} {(failed.stderr or failed.stdout)[-1600:]}")
    if stopped():
        return
    step("database")
    if leftover:
        run("cleanup")
    run("database_ready")
    run("migrate_and_seed")
    if stopped():
        return
    step("build")
    with ExitStack() as stack:
        api_url, web_url, processes = start_app(
            stack, root, app, name="the preview", env=env, database_url=env["DATABASE_URL"],
            ports=tuple(pick_ports(f"{run_id}:preview", 2)),
            out_dir=directory / "web", log_path=lambda kind: directory / f"{kind}.log",
        )
        step("ready", web_url=web_url, api_url=api_url)
        while not stopped():
            if any(process.poll() is not None for process in processes):
                raise ValueError("The API or the web exited by itself (see preview/api.log and preview/web.log).")
            time.sleep(0.5)
        step("stopping")
