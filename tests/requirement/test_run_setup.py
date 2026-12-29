"""The proposal of how to run a use case: machine checks, presets and the stop for the owner."""

import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from sdlc_harness.agents.requirement.run_setup import (
    MAX_ONE_TURN_FILES, MAX_REVIEWS, ROUTES, SIGNS, default_setup, document_note, execution_mode, owner_setup, presets,
    proposal_issues, resolve, run_values, settings_table,
)
from sdlc_harness.core.config import load_settings
from sdlc_harness.core.errors import HarnessError
from sdlc_harness.workflows.design.flow import REVISION_LIMIT
from sdlc_harness.workflows.manifest import PHASE_PROMPT_DIRS
from sdlc_harness.workflows.requirement.flow import (
    _DRAFT_STAGE, REVIEW_REPAIR_LIMIT, RunSetupPending, _MarkdownFlow, agent_defaults, question_file_issues,
)
from sdlc_harness.workflows.requirement import workflow as workflow_module
from tests._support import bound_profile_snapshot
from tests.requirement.test_flow import DOCUMENT, SOURCE

PAGE, TEST, SCHEMA = "apps/web/Page.tsx", "apps/web/Page.test.tsx", "packages/db/prisma/schema.prisma"
EXISTING = {PAGE, TEST, SCHEMA, "src/list.ts"}
DEFAULT = {"requirement_reviews": 2, "questions_by": "owner", "design_reviews": 2, "stop_requirement": True,
           "stop_design": True, "stop_plan": True, "stop_base": True, "execution": "parallel", "base_review": True,
           "qa": True, "acceptance_lane": False, "ux": False}
DATA = {"presets": presets(DEFAULT), "schema_root": "packages/db/prisma", "test_suffixes": [".test.tsx"]}


def proposal(route="one_turn", **over):
    return {"route": route, "why": "One page.", "changes": [],
            "why_not_lighter": None if route == "one_turn" else "It skips QA.",
            "expected_files": [{"path": PAGE, "new": False}],
            "signs": {name: {"finding": "Nothing else.", "files": []} for name in SIGNS}, **over}


def issues(value):
    return proposal_issues(value if isinstance(value, str) else json.dumps(value), DATA, EXISTING.__contains__)


@pytest.mark.parametrize("route", ROUTES)
def test_a_complete_proposal_passes_for_every_route(route):
    assert issues(proposal(route)) == []


def _sign(name, **over):
    value = proposal()
    value["signs"][name].update(over)
    return value


@pytest.mark.parametrize("value, expected", [
    ("{", "not valid JSON"),
    ("[]", "one JSON object"),
    (proposal("fast"), "route must be one of"),
    (proposal(why=" "), "why must say"),
    (proposal(signs={}), "exactly these entries"),
    (proposal("full", why_not_lighter=None), "why_not_lighter must say"),
    (_sign("access", finding=""), "signs.access: finding"),
    (_sign("access", files=None), "signs.access: files must be a list"),
    (_sign("access", files=["apps/web/Gone.tsx"]), "not in the repository: ['apps/web/Gone.tsx']"),
    (_sign("access", files=["../secret"]), "not in the repository"),
    (proposal(expected_files=[]), "expected_files must be a non-empty list"),
    (proposal(expected_files=[{"path": "C:/x.ts", "new": True}]), "expected_files must be a non-empty list"),
    (proposal(expected_files=[{"path": PAGE, "new": True}]), "already exists"),
    (proposal(expected_files=[{"path": "a.ts", "new": False}]), "does not exist"),
    (proposal(expected_files=[{"path": PAGE, "new": False}] * 2), "more than once"),
    (proposal(expected_files=[{"path": SCHEMA, "new": False}]), "database schema"),
    (proposal(expected_files=[{"path": f"{n}.ts", "new": True} for n in range(MAX_ONE_TURN_FILES + 1)]), "6 product files"),
    (proposal(changes=None), "changes must be a list"),
    (proposal(changes=[{"setting": "qa", "value": True, "why": "x"}]), "qa is not a setting of the route one_turn"),
    (proposal(changes=[{"setting": "requirement_reviews", "value": 3, "why": "x"}]), "must be one of [0, 1, 2]"),
    (proposal(changes=[{"setting": "requirement_reviews", "value": True, "why": "x"}]), "must be one of [0, 1, 2]"),
    (proposal(changes=[{"setting": "requirement_reviews", "value": 0, "why": "x"}]), "already has the value 0"),
    (proposal(changes=[{"setting": "requirement_reviews", "value": 1}]), "needs a why"),
    (proposal("final_review", changes=[{"setting": "ux", "value": True, "why": "x"}, {"setting": "qa", "value": False, "why": "x"}]),
     "ux needs qa or acceptance_lane"),
    (proposal(changes=[{"setting": "requirement_reviews", "value": 1, "why": "x"}] * 2), "more than once"),
])
def test_each_broken_proposal_names_its_problem(value, expected):
    found = issues(value)
    assert any(expected in issue for issue in found), found


def test_the_floors_hold_only_for_one_turn_and_do_not_count_tests():
    many = [{"path": f"{n}.ts", "new": True} for n in range(9)] + [{"path": SCHEMA, "new": False}]
    assert issues(proposal("final_review", expected_files=many)) == []
    tests = [{"path": f"{n}.test.tsx", "new": True} for n in range(9)]
    assert issues(proposal(expected_files=[{"path": PAGE, "new": False}, *tests])) == []


def test_resolve_applies_the_changes_to_the_route():
    setup = resolve(proposal("final_review", changes=[{"setting": "design_reviews", "value": 1, "why": "x"}]), DATA["presets"])
    assert setup["route"] == "final_review" and setup["values"]["design_reviews"] == 1
    assert setup["values"]["execution"] == "serial" and setup["values"]["ux"] is False
    assert resolve(proposal("full"), DATA["presets"]) == {"route": "full", "values": DEFAULT}


def test_the_default_is_todays_process(tmp_path):
    assert MAX_REVIEWS == REVIEW_REPAIR_LIMIT == REVISION_LIMIT
    default = default_setup(load_settings(root=tmp_path))
    assert default.keys() == DEFAULT.keys()
    assert default["execution"] == "parallel" and default["questions_by"] == "owner"


def test_the_owner_changes_only_the_settings_of_the_picked_route():
    routes = presets(DEFAULT)
    setup = owner_setup("final_review", {"design_reviews": "1", "stop_plan": "true", "execution": "auto"}, routes)
    assert setup == {"route": "final_review", "values": {**routes["final_review"], "design_reviews": 1, "stop_plan": True,
                                                         "execution": "auto"}}
    assert owner_setup("full", {}, routes) == {"route": "full", "values": DEFAULT}
    assert owner_setup("final_review", {"ux": "true"}, routes)["values"]["ux"] is True  # one coding agent has it too
    assert routes["final_review"]["design_reviews"] == 0  # the preset itself stays
    for route, written, message in [
        ("fast", {}, "route must be one of"), ("final_review", {"acceptance_lane": "true"}, "not a setting of the route"),
        ("final_review", {"ux": "true", "qa": "false"}, "ux needs qa or acceptance_lane"),
        ("full", {"design_reviews": "3"}, "must be one of 0, 1, 2"), ("full", {"qa": "yes"}, "must be one of true, false"),
    ]:
        with pytest.raises(ValueError, match=message):
            owner_setup(route, written, routes)


def test_a_run_follows_its_own_choice_and_an_older_run_the_configuration(tmp_path):
    settings = load_settings(root=tmp_path, overrides={"SDLC_ACCEPTANCE_LANE": "on", "SDLC_HOC_EXECUTION_MODE": "b"})
    assert run_values({}, settings) == run_values({"run_setup": {"version": "run_setup_v1"}}, settings) == default_setup(settings)
    assert default_setup(settings)["ux"] is True  # the lane brings it along
    chosen = {"run_setup": {"route": "final_review", "values": presets(DEFAULT)["final_review"]}}
    values = run_values(chosen, settings)
    assert values["execution"] == "serial" and values["acceptance_lane"] is False and values["ux"] is False
    # An older run whose Design has started keeps the lane it started with, whatever the configuration says now.
    assert run_values({"design_opencode_flow": "v1"}, settings)["acceptance_lane"] is False
    assert run_values({"design_opencode_flow": "v1", "acceptance_lane_config": {"target": 3}}, settings)["ux"] is True
    assert run_values({"approved_artifacts": {"x": "y"}}, settings)["acceptance_lane"] is True


@pytest.mark.parametrize("parallel, mode", [(60, "b"), (75, "b"), (76, "a"), (100, "a")])
def test_auto_codes_in_parallel_only_when_the_plan_saves_a_quarter(parallel, mode):
    schedule = {"mode_a": {"T": 100}, "mode_b": {"T": parallel}}
    assert execution_mode("auto", schedule) == mode
    assert (execution_mode("serial", schedule), execution_mode("parallel", schedule)) == ("a", "b")


def test_the_note_names_only_documents_that_nobody_checked():
    assert document_note(DEFAULT) == ""
    light = presets(DEFAULT)["final_review"]
    assert "the requirements and the design did not go through" in document_note(light)
    assert "the design did not" in document_note({**light, "requirement_reviews": 1})
    assert document_note({**light, "stop_requirement": True, "design_reviews": 1}) == ""


def _review_loop(reviews, verdicts):
    """The kinds of turns the loop took, with a reviewer that answers `verdicts` in order."""
    flow = object.__new__(_MarkdownFlow)
    flow.run_id, flow.reviews, flow._write_record = "run_x", reviews, Mock()
    flow._settle_frame = lambda stage, rounds, *rest: rounds[-1]
    answers = iter(verdicts)

    def review(stage, rounds, current, *rest):
        current["review"] = {"status": next(answers), "feedback_artifact": f"r{current['round']}.md"}
        return current["review"]

    def revise(stage, rounds, *rest):
        rounds.append({"round": len(rounds) + 1, "kind": "revise", "markdown_artifact": "d.md"})

    flow._review, flow._revise = review, revise
    rounds = [{"round": 1, "kind": "draft", "markdown_artifact": "d.md"}]
    limit = flow._review_loop(_DRAFT_STAGE, rounds, "source.txt", "draft.md", {})
    return [row["kind"] for row in rounds], sum("review" in row for row in rounds), limit


def test_the_number_of_review_rounds_follows_the_setup():
    assert _review_loop(0, []) == (["draft"], 0, None)
    kinds, reviews, limit = _review_loop(1, ["needs_fix"])
    assert (kinds, reviews) == (["draft", "revise"], 1)
    assert limit["reviewed"] is False and limit["feedback_artifact"] == "r1.md"
    assert _review_loop(1, ["ok"]) == (["draft"], 1, None)
    kinds, reviews, _ = _review_loop(2, ["needs_fix", "needs_fix"])
    assert (kinds, reviews) == (["draft", "revise", "revise"], 2)


OPEN = {"id": "Q-1", "question": "Which status answers a refused request?", "source": "uc_ambiguity", "affects": ["AC-1"],
        "proposed_disposition": "human_required", "proposed_blocking": True, "answer_mode": "multiple_choice",
        "options": [{"key": "a", "answer": "403"}, {"key": "b", "answer": "409"}], "recommended_option": None}


def test_an_agent_that_answers_itself_needs_a_recommendation_for_every_question():
    def problems(question, **kwargs):
        return [issue for issue in question_file_issues([question], DOCUMENT, **kwargs) if "left the questions" in issue]

    assert problems(OPEN) == [] and len(problems(OPEN, agent_answers=True)) == 1
    answered = {**OPEN, "recommended_option": "b"}
    assert problems(answered, agent_answers=True) == []
    assert agent_defaults([answered]) == []
    row, = agent_defaults([answered], agent_answers=True)
    assert (row["answer"], row["source"], row["answered_by"]) == ("409", "agent_default", "refiner")


def test_stored_answers_may_change_what_the_agent_settled(tmp_path):
    flow = object.__new__(_MarkdownFlow)
    path = tmp_path / "answers.json"
    flow.run_id, flow.store = "run_x", SimpleNamespace(artifact_path=lambda run_id, name: path)
    for stored, valid in [(["Q-1"], True), (["Q-1", "Q-2"], True), (["Q-2"], False), (["Q-1", "Q-3"], False), (["Q-1"] * 2, False)]:
        path.write_text(json.dumps({"answers": [{"question_id": ident, "answer": "x"} for ident in stored]}), encoding="utf-8")
        if valid:
            assert len(flow._read_answers([{"id": "Q-1"}], [{"id": "Q-2"}])) == len(stored)
        else:
            with pytest.raises(HarnessError):
                flow._read_answers([{"id": "Q-1"}], [{"id": "Q-2"}])


def _flow(tmp_path, answers):
    """A flow with a finished draft whose Refiner answers the proposal turn from `answers`."""
    flow = object.__new__(_MarkdownFlow)
    flow.run_id, flow.source_text, flow.refiner_timeout = "run_x", SOURCE, 1
    flow.setup_default = DEFAULT
    flow.record = {"rounds": [{"round": 1, "kind": "draft", "markdown_artifact": "draft.md"}]}
    flow.record_path = tmp_path / "record.json"
    flow.store = SimpleNamespace(relative=lambda path: path.name, read_state=lambda run_id: {"profile_snapshot": bound_profile_snapshot()})
    flow._template = lambda name: (PHASE_PROMPT_DIRS["requirement"] / name).read_text(encoding="utf-8")
    texts = {"draft.md": DOCUMENT}
    flow._artifact_text = texts.__getitem__
    flow._archive = lambda name, text: texts.setdefault(name, text) and name
    flow._write_record = Mock()
    flow.worker = Mock()
    flow.worker.repo_file_checker.return_value = EXISTING.__contains__
    flow.worker.stage.return_value = flow.worker.reserve.return_value = "out.json"
    flow.worker.turn.return_value = (Mock(), {})
    flow.worker.read.side_effect = [json.dumps(answer) for answer in answers]
    flow._review = Mock(side_effect=AssertionError("No review may run before the owner chose"))
    flow._reviewed = lambda key, label, prompt, call: call(prompt)[1]
    return flow


def test_the_flow_stops_with_the_proposal_before_any_review(tmp_path):
    flow = _flow(tmp_path, [proposal("fast"), proposal()])
    with pytest.raises(RunSetupPending) as pending:
        flow._propose_setup(flow.record["rounds"], "draft.md", {"source": SOURCE})
    checkpoint = pending.value.checkpoint
    assert checkpoint["type"] == "run_setup"
    assert checkpoint["proposal"]["setup"] == {"route": "one_turn", "values": {"requirement_reviews": 0}}
    assert checkpoint["default"] == {"route": "full", "values": DEFAULT} and checkpoint["proposal_issues"] == []
    assert checkpoint["questions"] == [{"id": "Q-1", "title": "Refusal status", "question": "Which status answers a refused request?"}]
    first, second = (call.kwargs["task"] for call in flow.worker.turn.call_args_list)
    assert "{{" not in first and settings_table(DATA["presets"]) in first
    assert "route must be one of" in second

    # A run that stopped here and continues asks the same thing again without another agent turn.
    with pytest.raises(RunSetupPending) as again:
        flow._propose_setup(flow.record["rounds"], "draft.md", {"source": SOURCE})
    assert again.value.checkpoint == checkpoint and flow.worker.turn.call_count == 2


def test_an_invalid_proposal_leaves_the_choice_to_the_owner(tmp_path):
    flow = _flow(tmp_path, [proposal("fast")] * 3)
    with pytest.raises(RunSetupPending) as pending:
        flow._propose_setup(flow.record["rounds"], "draft.md", {"source": SOURCE})
    assert pending.value.checkpoint["proposal"] is None
    assert "route must be one of" in pending.value.checkpoint["proposal_issues"][0]


def test_a_failed_agent_turn_is_not_an_invalid_proposal(tmp_path):
    flow = _flow(tmp_path, [])
    flow.worker.turn.side_effect = HarnessError("llm_transport_failed", "lost")
    with pytest.raises(HarnessError) as error:
        flow._propose_setup(copy.deepcopy(flow.record["rounds"]), "draft.md", {"source": SOURCE})
    assert error.value.error_code == "llm_transport_failed"


@pytest.mark.parametrize("setup, stops", [
    (None, False),  # created before this stop existed
    ({"version": "run_setup_v1"}, True),
    ({"version": "run_setup_v1", "route": "full", "values": DEFAULT}, False),  # already chosen
])
def test_only_a_new_run_without_a_choice_stops(tmp_path, monkeypatch, setup, stops):
    state = {"run_id": "run_x", "latest_artifacts": {}, **({"run_setup": setup} if setup else {})}
    workflow = object.__new__(workflow_module.HocRequirementWorkflow)
    workflow.settings, workflow.requirement_step_review = load_settings(root=tmp_path), {}
    workflow.store = SimpleNamespace(read_state=lambda run_id: dict(state))
    workflow._finish_markdown_requirement = Mock()
    (tmp_path / ".codegraph").mkdir()
    monkeypatch.setattr(workflow_module, "RunWorkspaceManager", lambda settings: SimpleNamespace(
        create_for_run=lambda run_id: SimpleNamespace(worktree_path=str(tmp_path))))
    run = Mock()
    monkeypatch.setattr(workflow_module, "run_markdown_requirement", run)
    workflow._run_markdown_requirement(state=dict(state), source=Mock(), source_catalog=Mock())
    assert (run.call_args.kwargs["setup_default"] is not None) is stops
