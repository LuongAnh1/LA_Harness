"""Exercise the public H-OC command chain with a local target and deterministic tool results."""

from contextlib import closing, nullcontext
from dataclasses import replace
from functools import partial
from types import SimpleNamespace
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess

import pytest

from sdlc_harness.application.commands import ApplicationCommand
from sdlc_harness.application.hoc_read import HocReadService
from sdlc_harness.application.service import ApplicationService
from sdlc_harness.core.errors import HarnessError
from sdlc_harness.workflows.design import flow as design_flow
from sdlc_harness.workflows.requirement import flow as requirement_flow
from sdlc_harness.workflows.execution import workflow as hoc_execution, flow as hoc_execution_flow
from sdlc_harness.workflows.plan import flow as plan_flow
from sdlc_harness.workflows.requirement import workflow as hoc_requirement
from sdlc_harness.workflows.design.flow import DesignMarkdownResult
from sdlc_harness.workflows.design.workflow import HocDesignWorkflow
from sdlc_harness.workflows.plan.flow import PlanGraphResult
from sdlc_harness.workflows.requirement.flow import (
    ANSWERS_RECORD, MarkdownQuestionsPending, MarkdownRequirementResult, RunSetupPending,
)
from sdlc_harness.workspaces.agent_worktrees import AgentWorktrees
from tests.execution import test_flow_early as early
from tests.execution import test_flow_late as late
from tests._support import REPO_ROOT, GitRepositoryTemplate, populate_typescript_target


def _guard_tools(monkeypatch):
    popen = subprocess.Popen

    def only_git(args, *positional, **kwargs):
        if (not isinstance(args, (tuple, list)) or kwargs.get("shell")
                or Path(kwargs.get("executable") or args[0]).stem.lower() != "git"):
            pytest.fail(f"Unexpected external process: {args!r}")
        return popen(args, *positional, **kwargs)

    def no_network(*args, **kwargs):
        pytest.fail("Unexpected network access in the fake H-OC chain")

    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setattr(subprocess, "Popen", only_git)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)


def _text_ref(store, run_id, filename, content):
    path = store.artifact_path(run_id, filename)
    path.write_text(content, encoding="utf-8")
    return store.relative(path)


def _requirement_turn(*, store, run_id, setup_default, **kwargs):
    if setup_default is not None:
        light = {"route": "one_turn", "values": {"requirement_reviews": 0}}
        raise RunSetupPending({"checkpoint": "run_setup", "proposal": {"route": "one_turn", "setup": light}, "proposal_issues": [],
                               "default": {"route": "full", "values": setup_default}, "questions": []}, {})
    answers = store.artifact_path(run_id, ANSWERS_RECORD)
    if not answers.exists():
        raise MarkdownQuestionsPending([
            {"id": "Q-1", "recommended_option": "original"},
            {"id": "Q-2", "recommended_option": "A", "options": [{"key": "A", "answer": "private"}]},
        ], {}, {})
    rows = json.loads(answers.read_text(encoding="utf-8"))["answers"]
    assert [(r["question_id"], r["answer"], r["source"], r["answered_by"]) for r in rows] == [
        ("Q-1", "updated", "owner", "owner"), ("Q-2", "private", "recommended_option", "owner"),
    ]
    trace = {
        "uc_clauses": [{"id": "UC-1"}], "acceptance_criteria": [{"id": "AC-1"}],
        "implied_obligations": [], "questions": [],
        "decisions": [{"id": row["question_id"], "answer": row["answer"]} for row in rows],
    }
    md = _text_ref(store, run_id, "requirement.md", "# UC-1\nAC-1: Use the approved visibility.")
    return MarkdownRequirementResult(trace, md, {"requirement_markdown_draft": md}, {})


def _design_turn(*, store, run_id, requirement_trace, requirement_markdown, **kwargs):
    ac, = requirement_trace["acceptance_criteria"]
    assert ac["id"] == "AC-1" and ac["id"] in requirement_markdown
    trace = {
        "units": [
            {"id": "U-1", "status": "new", "files": ["src/base.ts"], "serves": [ac["id"]]},
            {"id": "U-2", "status": "new", "files": ["src/a.ts"], "serves": [ac["id"]]},
        ],
        "design_decisions": [], "scenario_paths": [{"scenario": "SC-1", "units": ["U-1", "U-2"]}],
    }
    md = _text_ref(store, run_id, "design.md", "# Design\nSC-1: U-1 and U-2 serve AC-1.")
    diagram = _text_ref(store, run_id, "design_flow.md", "U-1 -> U-2")
    return DesignMarkdownResult(trace, md, diagram, {"design_markdown": md}, [], None)


def _plan_turn(*, store, run_id, design_trace, requirement_trace, k, **kwargs):
    base, feature = design_trace["units"]
    ac, = requirement_trace["acceptance_criteria"]
    assert base["serves"] == feature["serves"] == [ac["id"]]
    plan = early.plan()
    plan["k"] = k
    plan["base"].update(units=[base["id"]], files=base["files"])
    group = plan["groups"][0]
    group.update(units=[feature["id"]], files=feature["files"])
    plan["groups"] = [group]
    for mode in plan["schedule"].values():
        mode.update(agents=[{"agent_id": "agent-1", "groups": ["G-1"], "turns": [["G-1"]]}], T=1)
    plan["test_rules"] = {"e2e_roots": ["tests/e2e"]}
    plan["integration"]["new_tests"] = ["tests/api.spec.ts", "tests/ui.spec.ts"]
    plan["test_intents"] = [
        {"task": "integration", "level": level, "proves": [ac["id"]], "path": f"tests/{level}.spec.ts",
         "intent": f"Verify {level} visibility"}
        for level in ("api", "ui")
    ]
    refs = {
        "plan_graph": store.relative(store.write_json_artifact(run_id, "plan_graph_v1.json", plan)),
        "plan_repo_facts": store.relative(store.write_json_artifact(run_id, "plan_repo_facts_v1.json", {"barrels": []})),
        "plan_graph_report": _text_ref(store, run_id, "plan_graph_v1.md", "# Approved Plan"),
        "plan_task_graph": _text_ref(store, run_id, "plan_task_graph.md", "base -> G-1"),
    }
    return PlanGraphResult(plan, refs)


@pytest.fixture
def chain(tmp_path, monkeypatch):
    """A run that a local target and fake agents take up to the choice of how to run."""

    _guard_tools(monkeypatch)
    root = tmp_path / "harness"
    fixture = REPO_ROOT / "fixtures/etour/UC1.txt"
    destination = root / "fixtures/etour/UC1.txt"
    destination.parent.mkdir(parents=True)
    shutil.copyfile(fixture, destination)
    with closing(GitRepositoryTemplate(populate_typescript_target)) as template:
        target = template.materialize(tmp_path)

    monkeypatch.setattr(hoc_requirement.CodeGraphContextProvider, "prepare_index",
                        lambda self, root: (root / ".codegraph").mkdir())
    def fake_flow(turn):
        return lambda **kwargs: SimpleNamespace(run=partial(turn, **kwargs))

    monkeypatch.setattr(requirement_flow, "_MarkdownFlow", fake_flow(_requirement_turn))
    monkeypatch.setattr(design_flow, "_DesignFlow", fake_flow(_design_turn))
    monkeypatch.setattr(plan_flow, "_PlanFlow", fake_flow(_plan_turn))

    def turn(role, root, task, read_only):
        if role == "integration":
            filename = "api" if "Work on check files" in task else "ui"
            early.WRITE(root, f"tests/{filename}.spec.ts", "spec\n")
            return "DONE"
        if role == "reviewer-final":
            assert read_only
            return "none"
        return None  # early.Worker implements base, reviewer-base and agent-1.

    worker = early.Worker(turn)
    pipeline = late.Pipeline()
    monkeypatch.setattr(hoc_execution, "CodexWorker", lambda *args, **kwargs: worker)
    monkeypatch.setattr(hoc_execution, "make_merge_gate", lambda **kwargs: lambda root: early.GREEN)
    monkeypatch.setattr(hoc_execution, "integration_e2e_session", lambda *args, **kwargs: nullcontext({}))
    monkeypatch.setattr(hoc_execution, "qa_session", lambda *args, **kwargs: nullcontext({}))
    monkeypatch.setattr(AgentWorktrees, "prepare", lambda *args, **kwargs: ())
    monkeypatch.setattr(hoc_execution, "run_hoc_execution",
                        lambda ctx: hoc_execution_flow.run_hoc_execution(replace(ctx, pipeline_runner=pipeline)))

    overrides = {
        "SDLC_PHASE_WORKER": "codex", "SDLC_SYNC_MODE": "mock",
        "SDLC_HOC_QA_ENABLED": "off", "SDLC_HOC_UX_ENABLED": "off", "SDLC_ACCEPTANCE_LANE": "off",
        "SDLC_TARGET_REPO_PATH": str(target.canonical), "SDLC_TARGET_REPO_REMOTE": str(target.remote),
        "SDLC_TARGET_BASE_BRANCH": "main", "SDLC_TARGET_WORKTREE_ROOT": str(tmp_path / "worktrees"),
        "SDLC_PROJECT_PROFILE": "typescript_fullstack_v1", "SDLC_HOC_EXECUTION_MODE": "a",
        "SDLC_HOC_PARALLEL_AGENTS": "1", "SDLC_HOC_BASE_REVIEW_PAUSE": "on",
    }
    service = ApplicationService(root=root)
    run_id = None

    def execute(name, **args):
        if run_id is not None:
            args["run_id"] = run_id
        return service.execute(ApplicationCommand(name=name, arguments=args, runtime_root=root / "runtime",
                                                  settings_overrides=overrides))

    def checkpoint(response, status, kind, *, progressing=()):
        for _ in range(6):
            if response["status"] == status:
                pending = response["pending_checkpoint"]
                assert (pending.get("type") or pending.get("checkpoint")) == kind
                return pending
            assert response["status"] in progressing, response
            assert response["pending_checkpoint"] is None
            response = execute("continue-run")
        pytest.fail(f"Did not reach {status}: {response}")

    response = execute("start-or-get-run", dataset="eTour", use_case="UC1", requested_by="owner")
    run_id = response["run_id"]
    offer = checkpoint(response, "waiting_run_setup", "run_setup", progressing=("requirement_drafting",))
    return SimpleNamespace(execute=execute, checkpoint=checkpoint, offer=offer, worker=worker, pipeline=pipeline,
                           root=root, run_dir=root / "runtime/runs" / run_id)


def test_public_hoc_fake_chain(chain):
    execute, checkpoint, offer, worker, pipeline = chain.execute, chain.checkpoint, chain.offer, chain.worker, chain.pipeline
    for name, args, code in [
        ("continue-run", {}, "run_not_continuable"), ("approve-checkpoint", {}, "checkpoint_not_current"),
        ("answer-markdown-questions", {"answers": {}, "answered_by": "owner"}, "requirement_clarification_not_ready"),
        ("choose-run-setup", {"choice": "proposal", "chosen_by": "owner"}, "run_setup_not_supported"),
        ("choose-run-setup", {"choice": "other", "chosen_by": "owner"}, "run_setup_choice_invalid"),
        ("choose-run-setup", {"choice": "default", "route": "full", "chosen_by": "owner"}, "run_setup_choice_invalid"),
        ("choose-run-setup", {"choice": "custom", "chosen_by": "owner"}, "run_setup_choice_invalid"),
        ("choose-run-setup", {"choice": "custom", "route": "one_turn", "chosen_by": "owner"}, "run_setup_not_supported"),
        ("choose-run-setup", {"choice": "custom", "route": "final_review", "values": {"ux": "true"}, "chosen_by": "owner"},
         "hoc_ux_tools_missing"),
    ]:
        with pytest.raises(HarnessError) as refused:
            execute(name, **args)
        assert refused.value.error_code == code
    without_accounts = SimpleNamespace(resolve_repo_profile=lambda: SimpleNamespace(database=SimpleNamespace(sample_accounts=None)))
    with pytest.MonkeyPatch.context() as patched, pytest.raises(HarnessError, match="sample accounts") as refused:
        patched.setattr("sdlc_harness.workflows.requirement.workflow.read_profile_snapshot", lambda *args, **options: without_accounts)
        execute("choose-run-setup", choice="custom", route="full", values={"acceptance_lane": "true"}, chosen_by="owner")
    assert refused.value.error_code == "run_setup_choice_invalid"
    assert execute("get-status")["status"] == "waiting_run_setup"
    response = execute("choose-run-setup", choice="default", chosen_by="owner")
    checkpoint(response, "waiting_requirement_clarification", "requirement_markdown_questions",
               progressing=("requirement_drafting",))
    with pytest.raises(HarnessError) as repeated:
        execute("choose-run-setup", choice="default", chosen_by="owner")
    assert repeated.value.error_code == "run_setup_not_ready"
    response = execute("answer-markdown-questions", answers={"Q-1": "updated", "Q-2": ""}, answered_by="owner")
    for status, kind, progressing in [
        ("waiting_requirement_approval", "requirement_approval", ()),
        ("waiting_design_approval", "design_approval", ("design_investigating",)),
        ("waiting_implementation_plan_review", "implementation_plan_review", ("implementation_planning",)),
        ("waiting_hoc_base_review", "hoc_base_review", ("hoc_executing",)),
        ("waiting_hoc_execution_review", "hoc_execution_review", ("hoc_executing",)),
    ]:
        pending = checkpoint(response, status, kind, progressing=progressing)
        response = execute("approve-checkpoint", checkpoint_id=pending["checkpoint_id"])
    assert response["status"] == "hoc_execution_approved", response
    assert response["pending_checkpoint"] is None
    assert pipeline.calls
    assert {"base", "reviewer-base", "agent-1", "integration", "reviewer-final"} <= {
        role for role, _, _ in worker.calls
    }

    run_dir = chain.run_dir
    state = json.loads((run_dir / "state.json").read_bytes())
    setup = state["run_setup"]
    assert "skipped_approvals" not in setup
    assert not any(row.get("by_setup") for row in _story(chain))
    assert {**offer["default"], "choice": "default", "chosen_by": "owner"}.items() <= setup.items()
    assert setup["values"]["execution"] == "serial" and setup["values"]["qa"] is False  # what this run was started with
    for phase, count in (("requirement", 9), ("design", 3), ("plan", 1), ("execution", 0)):
        manifest = json.loads((run_dir / "artifacts" / f"harness_manifest_{phase}_v1.json").read_bytes())
        assert manifest["phase"] == phase and manifest["started_mid_phase"] is False
        assert len(list((run_dir / "prompts" / phase).glob("*.md"))) == len(manifest["prompts"]) == count
        assert manifest["prompts_in_code"] is (phase == "execution")
        config = state["hoc_execution"]["config"] if phase == "execution" else state["phase_worker_config"]
        assert manifest["models"] == {k: config[k] for k in ("model", "effort", "reviewer_model", "reviewer_effort")}


def _story(chain):
    return HocReadService(chain.root, [chain.root / "runtime"]).progress(chain.run_dir.name)["story"]


def test_a_final_review_run_waits_for_the_owner_only_at_the_questions_and_the_result(chain):
    response = chain.execute("choose-run-setup", choice="custom", route="final_review", values={"qa": "false"}, chosen_by="owner")
    chain.checkpoint(response, "waiting_requirement_clarification", "requirement_markdown_questions",
                     progressing=("requirement_drafting",))
    response = chain.execute("answer-markdown-questions", answers={"Q-1": "updated", "Q-2": ""}, answered_by="owner")
    # One command carries the run through every stage; nobody has to start the next one.
    pending = chain.checkpoint(response, "waiting_hoc_execution_review", "hoc_execution_review")
    roles = [role for role, _, _ in chain.worker.calls]
    assert "reviewer-base" not in roles and {"base", "agent-1", "integration", "reviewer-final"} <= set(roles)
    assert all(task.startswith("Note on this run: the requirements and the design did not") for _, task, _ in chain.worker.calls)

    state = json.loads((chain.run_dir / "state.json").read_bytes())
    kinds = ["requirement_approval", "design_approval", "implementation_plan_review"]
    assert [row["type"] for row in state["run_setup"]["skipped_approvals"]] == kinds
    assert state["run_setup"]["values"]["qa"] is False and state["hoc_execution"]["config"]["base_review"] is False
    story = _story(chain)
    passed = [row["checkpoint_type"] for row in story if row["type"] == "checkpoint_approved" and row.get("by_setup")]
    assert passed == kinds
    # The owner's own steps are still told as such.
    assert not any(row.get("by_setup") for row in story if row.get("checkpoint_type") not in kinds)

    response = chain.execute("approve-checkpoint", checkpoint_id=pending["checkpoint_id"])
    assert response["status"] == "hoc_execution_approved"


@pytest.mark.parametrize("code", ["run_stop_requested", "llm_transport_failed"])
def test_a_stop_between_two_stages_is_kept_and_continue_run_goes_on(chain, monkeypatch, code):
    response = chain.execute("choose-run-setup", choice="custom", route="final_review", values={"qa": "false"}, chosen_by="owner")
    chain.checkpoint(response, "waiting_requirement_clarification", "requirement_markdown_questions",
                     progressing=("requirement_drafting",))
    run, stages = hoc_execution.run_hoc_execution, []

    def stop_before_the_second_stage(ctx):
        stages.append(ctx)
        if len(stages) == 2:
            raise HarnessError(code, "Stopped here.")
        return run(ctx)

    monkeypatch.setattr(hoc_execution, "run_hoc_execution", stop_before_the_second_stage)
    response = chain.execute("answer-markdown-questions", answers={"Q-1": "updated", "Q-2": ""}, answered_by="owner")
    assert response["status"] == "hoc_executing" and len(stages) == 2
    assert json.loads((chain.run_dir / "state.json").read_bytes())["last_error"]["error_code"] == code
    chain.checkpoint(chain.execute("continue-run"), "waiting_hoc_execution_review", "hoc_execution_review")


def test_an_approval_that_fails_to_pass_is_left_to_the_owner(chain, monkeypatch):
    def refuse(self, **kwargs):
        raise HarnessError("artifact_missing", "The document is gone.")

    response = chain.execute("choose-run-setup", choice="custom", route="final_review", values={}, chosen_by="owner")
    chain.checkpoint(response, "waiting_requirement_clarification", "requirement_markdown_questions",
                     progressing=("requirement_drafting",))
    monkeypatch.setattr(HocDesignWorkflow, "approve_checkpoint", refuse)
    with pytest.raises(HarnessError, match="gone"):
        chain.execute("answer-markdown-questions", answers={"Q-1": "updated", "Q-2": ""}, answered_by="owner")
    state = json.loads((chain.run_dir / "state.json").read_bytes())
    assert state["pending_checkpoint"]["type"] == "requirement_approval"
    assert state["run_setup"]["skipped_approvals"] == []
