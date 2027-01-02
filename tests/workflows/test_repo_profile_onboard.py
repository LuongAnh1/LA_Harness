"""Nhận diện repo mới với agent giả: vòng viết, chạy thử, sửa; câu hỏi và duyệt; kho hồ sơ cho run mới.

Dùng lại repo thử nhỏ của `test_repo_profile_check.py`. Agent giả chỉ ghi file mà một lượt thật sẽ ghi."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from sdlc_harness import cli
from sdlc_harness.agents.repo_profile import writer
from sdlc_harness.core.config import load_settings
from sdlc_harness.core.errors import HarnessError
from sdlc_harness.profiles import build_profile_snapshot
from sdlc_harness.workers.answers import LlmCompletion
from sdlc_harness.workers.codex import CodexTurn
from sdlc_harness.workflows.repo_profile import onboard, store
from sdlc_harness.workspaces.manager import RunWorkspaceManager

from .test_repo_profile_check import ADAPTER, FILES, _git, _profile, without_sandbox  # noqa: F401  (fixture)

QUESTION = {"id": "Q-1", "job": "static_check", "question": "Kiểm cả web không?", "assumed": "Có."}


@pytest.fixture
def repo(tmp_path) -> Path:
    """Repo thử có remote riêng, vì run mới đọc `origin/main`."""

    origin, root = tmp_path / "origin.git", tmp_path / "target"
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8", newline="\n")
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "target")
    _git(tmp_path, "init", "--quiet", "--bare", str(origin))
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "--quiet", "origin", "main")
    return root


@pytest.fixture
def settings(tmp_path, repo):
    base = load_settings(root=tmp_path, runtime_root=tmp_path / "runtime")
    return replace(base, target_repo_path=repo, target_repo_remote=str(tmp_path / "origin.git"), target_base_branch="main",
                   runtime_config_path=tmp_path / "config" / "config.json", hoc_test_first=True, acceptance_lane=True)


@pytest.fixture
def agent(monkeypatch, without_sandbox):  # noqa: F811
    """Agent giả: mỗi lượt lấy một mục (hồ sơ, bộ đổi, câu hỏi, việc làm thêm) trong `turns`, và ghi lại lời giao."""

    class Agent:
        turns: list = []
        tasks: list[str] = []

    fake = Agent()
    fake.turns, fake.tasks = [], []

    def turn(self, *, role, root, task, timeout):
        assert role == "repo-profile" and not self.repo_known
        fake.tasks.append(task)
        value, adapter, questions, extra = fake.turns.pop(0)
        folder = root / writer.FOLDER
        (folder / writer.PROFILE).write_text(json.dumps(value), encoding="utf-8")
        (folder / "small.py").write_text(adapter, encoding="utf-8")
        (folder / writer.QUESTIONS).write_text(json.dumps(questions), encoding="utf-8")
        if extra:
            extra(root)
        return CodexTurn(LlmCompletion("Xong.", finish_reason="stop", usage={"total_tokens": 5}), "thread", (), ())

    monkeypatch.setattr(onboard.CodexWorker, "turn", turn)
    monkeypatch.setattr("sdlc_harness.workflows.repo_profile.check.find_codex", lambda: "codex")
    return fake


def _start(settings, repo):
    return onboard.start_onboarding(settings, repo=repo, base_branch="main", requested_by="owner", run_id="onboard_test")


def _record(settings) -> dict:
    return json.loads((settings.runtime_root / "runs" / "onboard_test" / onboard.RECORD).read_text(encoding="utf-8"))


def _wrong_types() -> dict:
    value = _profile()
    value["static_check"]["run"] = [sys.executable, "tools/types.py", "src/api", "shared"]
    return value


def test_a_wrong_job_goes_back_to_the_agent_and_the_owner_approves_the_proven_profile(settings, repo, agent):
    value = _profile()
    value["protected_paths"] = []  # máy tự thêm file cấu hình và file bằng chứng
    agent.turns = [(_wrong_types(), ADAPTER, [], lambda root: (root / "src/api/sum.ts").write_text("đã sửa", encoding="utf-8")),
                   (value, ADAPTER, [], None)]
    result = _start(settings, repo)

    assert result["status"] == "waiting_approval" and not agent.turns
    assert "### static_check" in agent.tasks[1] and "thành phần web" in agent.tasks[1] and "### unit" not in agent.tasks[1]
    record = _record(settings)
    assert [(row["kind"], len(row["problems"])) for row in record["rounds"]] == [("write", 1), ("repair", 0)]
    assert "src/api/sum.ts" in record["rounds"][0]["undone_edits"] and not record["rounds"][1]["undone_edits"]
    assert {"package.json", "tsconfig.json", "tools/unit.py", "tools/types.py"} <= set(record["profile"]["protected_paths"])
    assert store.stored_profile(settings, settings.target_repo_remote) is None

    assert onboard.approve_onboarding(settings, run_id="onboard_test", approved_by="owner")["status"] == "approved"
    row, profile = store.stored_profile(settings, settings.target_repo_remote)
    assert row["version"] == 1 and row["approved_by"] == "owner" and profile.to_dict() == record["profile"]
    assert _git(repo, "status", "--porcelain") == ""
    with pytest.raises(HarnessError, match="approved, not waiting_approval"):
        onboard.approve_onboarding(settings, run_id="onboard_test", approved_by="owner")


def test_the_agent_gets_two_repairs_then_the_onboarding_fails(settings, repo, agent):
    agent.turns = [(_wrong_types(), ADAPTER, [], None)] * 3
    result = _start(settings, repo)
    assert result["status"] == "failed" and not result["ok"] and [row["job"] for row in result["problems"]] == ["static_check"]
    assert len(agent.tasks) == 1 + onboard.MAX_REPAIRS
    with pytest.raises(HarnessError, match="failed, not waiting_approval"):
        onboard.approve_onboarding(settings, run_id="onboard_test", approved_by="owner")


def test_losing_test_first_is_shown_to_the_agent_once_and_the_proven_profile_is_kept(settings, repo, agent):
    blind = ADAPTER.replace('item["unresolved"] =', "_ =")
    agent.turns = [(_profile(), blind, [], None), (_wrong_types(), blind, [], None), (_profile(), blind, [], None)]
    assert _start(settings, repo)["status"] == "waiting_approval"
    record = _record(settings)
    assert "missing_file" in agent.tasks[1] and record["report"]["ok"] and record["report"]["test_first"] is False


def test_only_an_answer_that_differs_costs_a_turn_and_a_new_proof(settings, repo, agent):
    agent.turns = [(_profile(), ADAPTER, [QUESTION, {**QUESTION, "id": "Q-2"}], None)]
    assert [row["id"] for row in _start(settings, repo)["questions"]] == ["Q-1", "Q-2"]

    accepted = onboard.answer_onboarding(settings, run_id="onboard_test", answers={"Q-2": " "}, answered_by="owner")
    assert [row["id"] for row in accepted["questions"]] == ["Q-1"] and len(agent.tasks) == 1

    changed = _profile()
    changed["static_check"]["timeout"] = 90
    agent.turns = [(changed, ADAPTER, [], None)]
    answered = onboard.answer_onboarding(settings, run_id="onboard_test", answers={"Q-1": "Cần 90 giây."}, answered_by="owner")
    record = _record(settings)
    assert answered["status"] == "waiting_approval" and not answered["questions"] and "Cần 90 giây." in agent.tasks[-1]
    assert record["profile"]["static_check"]["timeout"] == 90 and [row["id"] for row in record["answers"]] == ["Q-2", "Q-1"]
    with pytest.raises(HarnessError, match="Expected answers"):
        onboard.answer_onboarding(settings, run_id="onboard_test", answers={"Q-9": "x"}, answered_by="owner")


def test_an_answer_that_cannot_be_applied_leaves_the_question_open(settings, repo, agent):
    agent.turns = [(_profile(), ADAPTER, [QUESTION], None)]
    _start(settings, repo)
    agent.turns = [(_wrong_types(), ADAPTER, [], None)] * 3
    with pytest.raises(HarnessError) as error:
        onboard.answer_onboarding(settings, run_id="onboard_test", answers={"Q-1": "Bỏ web."}, answered_by="owner")
    record = _record(settings)
    assert error.value.error_code == "repo_profile_onboarding_failed" and "static_check" in record["last_error"]["message"]
    assert record["status"] == "waiting_approval" and record["questions"] == [QUESTION] and len(record["rounds"]) == 4
    assert record["profile"]["static_check"]["run"][-2:] == ["src/web", "shared"]


def test_a_forbidden_command_goes_back_to_the_agent_and_other_errors_stop(settings, repo, agent, monkeypatch):
    fake, errors = onboard.CodexWorker.turn, ["hoc_forbidden_command", "llm_transport_failed"]

    def turn(self, **options):
        if errors:
            agent.tasks.append(options["task"])
            raise HarnessError(errors.pop(0), "lý do")
        return fake(self, **options)

    monkeypatch.setattr(onboard.CodexWorker, "turn", turn)
    with pytest.raises(HarnessError, match="lý do"):
        _start(settings, repo)
    assert "Do not run it again" in agent.tasks[1]
    assert _record(settings)["status"] == "failed" and _record(settings)["last_error"]["error_code"] == "llm_transport_failed"


@pytest.mark.parametrize("questions, words", [
    ({"id": "Q-1"}, "danh sách"), ([{**QUESTION, "id": "1"}], "Q-1"), ([QUESTION, QUESTION], "bị lặp"),
    ([{**QUESTION, "job": "deploy"}], "job"), ([{**QUESTION, "question": ""}], "không được rỗng"), ([QUESTION], None),
])
def test_the_self_check_names_what_is_wrong(tmp_path, settings, repo, agent, questions, words):
    outcome = []

    def check(root):
        done = subprocess.run([sys.executable, "-B", f"{writer.FOLDER}/{writer.CHECK}"], cwd=root, capture_output=True, text=True,
                              encoding="utf-8")
        outcome.append((done.returncode, done.stdout, done.stderr))
        raise HarnessError("llm_transport_failed", "đủ để thử")

    agent.turns = [(_profile(), ADAPTER, questions, check)]
    with pytest.raises(HarnessError):
        _start(settings, repo)
    (code, printed, stderr), = outcome
    assert (code, printed.strip()) == (0, "OK") if words is None else code == 1 and words in printed, (printed, stderr)


# Kho hồ sơ và run mới -------------------------------------------------------------------------------------------

def _approve(settings, repo, agent, adapter=ADAPTER):
    agent.turns = [(_profile(), adapter, [], None)] * 2
    _start(settings, repo)
    onboard.approve_onboarding(settings, run_id="onboard_test", approved_by="owner")


def test_a_new_run_needs_a_profile_that_has_every_job(settings, repo, agent):
    with pytest.raises(HarnessError) as missing:
        store.snapshot_for_new_run(settings)
    assert missing.value.error_code == "repo_profile_missing"
    _approve(settings, repo, agent)
    with pytest.raises(HarnessError, match="database"):
        store.snapshot_for_new_run(settings)


@pytest.fixture
def runnable(monkeypatch):
    """Repo thử thiếu database, app và test trình duyệt; coi như đủ để thử việc chọn và ghim hồ sơ."""

    from sdlc_harness.profiles.repo_profile import RepoProfile
    monkeypatch.setattr(RepoProfile, "missing_for_run", property(lambda self: ()))


def _push(repo: Path, path: str, text: str) -> None:
    (repo / path).write_text(text, encoding="utf-8")
    _git(repo, "commit", "--quiet", "-am", "change")
    _git(repo, "push", "--quiet", "origin", "main")


def test_a_changed_configuration_is_tried_again_before_a_run_may_use_the_profile(settings, repo, agent, runnable, monkeypatch):
    _approve(settings, repo, agent)
    checks = []
    real = store.check_repo_profile
    monkeypatch.setattr(store, "check_repo_profile", lambda *args, **options: checks.append(1) or real(*args, **options))

    snapshot = store.snapshot_for_new_run(settings)
    assert snapshot.repo_profile_version == 1 and snapshot.test_first and not checks

    _push(repo, "src/api/sum.ts", "export const sum = 2;\n")  # mã nguồn đổi thì hồ sơ vẫn đúng
    store.snapshot_for_new_run(settings)
    assert not checks

    _push(repo, "package.json", '{"scripts": {"a": "b"}}\n')
    store.snapshot_for_new_run(settings)
    store.snapshot_for_new_run(settings)
    assert len(checks) == 1  # lần sau dùng lại kết quả vừa thử

    _push(repo, "tools/types.py", "raise SystemExit(1)\n")
    with pytest.raises(HarnessError, match="static_check") as stale:
        store.snapshot_for_new_run(settings)
    assert stale.value.error_code == "repo_profile_stale"


def test_a_run_binds_its_worktree_to_the_stored_profile_without_a_manifest(settings, repo, agent, runnable):
    _approve(settings, repo, agent)
    snapshot = store.snapshot_for_new_run(settings)
    manager = RunWorkspaceManager(settings)
    state = {"run_id": "run_x", "profile_snapshot": snapshot.to_dict()}
    record = SimpleNamespace(run_id="run_x", remote=settings.target_repo_remote, base_ref="origin/main", worktree_path=str(repo),
                             base_sha=_git(repo, "rev-parse", "HEAD").strip())
    assert manager._bind_or_validate_profile(record, state=state, allow_bind=True)
    assert not manager._bind_or_validate_profile(record, state=state, allow_bind=False)
    bound = state["profile_snapshot"]
    assert bound["repo_profile_version"] == 1 and bound["target_manifest_digest"] == snapshot.repo_profile.digest


def test_steps_the_repo_cannot_support_are_turned_off_for_its_runs(settings, repo, agent, runnable):
    built_in = build_profile_snapshot(project_profile_id=settings.project_profile_id, target_remote="r", target_base_branch="main")
    same = store.settings_for_snapshot(settings, built_in)
    assert same.hoc_test_first and same.acceptance_lane
    lost = store.settings_for_snapshot(settings, replace(built_in, repo_profile_version=1, test_first=False))
    assert not lost.hoc_test_first and lost.acceptance_lane


def test_a_profile_edited_by_hand_is_refused(settings, repo, agent):
    _approve(settings, repo, agent)
    path = next((settings.runtime_config_path.parent / "repo-profiles").glob("*/v1/small.py"))
    path.write_text(path.read_text(encoding="utf-8") + "\n# sửa tay\n", encoding="utf-8")
    with pytest.raises(HarnessError, match="changed by hand"):
        store.stored_profile(settings, settings.target_repo_remote)


def test_the_cli_passes_answers_as_pairs(monkeypatch):
    seen = {}
    monkeypatch.setattr("sdlc_harness.application.service.answer_onboarding", lambda settings, **options: seen.update(options) or {"ok": True})
    assert cli.main(["answer-repo-profile", "--run-id", "onboard_x", "--answered-by", "owner", "--answer", "Q-1=a=b", "--answer", "Q-2="]) == 0
    assert seen == {"run_id": "onboard_x", "answers": {"Q-1": "a=b", "Q-2": ""}, "answered_by": "owner"}
