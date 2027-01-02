"""Nhận lệnh của người vận hành và script tự động, rồi trả kết quả của Harness dưới dạng JSON.

Luồng nghiệm thu chạy `python -m sdlc_harness.cli acceptance-lane` để tiếp tục trong tiến trình riêng.

    `main` → `build_parser` → `run`
    `run` → `command_from_args` → `ApplicationService.execute`"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import json
from pathlib import Path
import sys

from .application import ApplicationCommand, ApplicationService
from .core.config import repo_root
from .core.errors import HarnessError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sdlc-harness")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start-or-get-run")
    start.add_argument("--dataset", required=True)
    start.add_argument("--use-case", required=True)
    start.add_argument("--requested-by", required=True)
    _add_sync_mode_argument(start)
    start.add_argument("--runtime-root", default=None)

    start_jira = subparsers.add_parser("start-from-jira")
    start_jira.add_argument("--issue-key", required=True)
    start_jira.add_argument("--requested-by", required=True)
    _add_sync_mode_argument(start_jira)
    start_jira.add_argument("--runtime-root", default=None)

    status = subparsers.add_parser("get-status")
    status.add_argument("--run-id", required=True)
    status.add_argument("--runtime-root", default=None)

    acceptance = subparsers.add_parser("acceptance-lane")
    acceptance.add_argument("--run-id", required=True)
    acceptance.add_argument("--resume", action="store_true")
    acceptance.add_argument("--restart-step", type=int, default=None)
    acceptance.add_argument("--restart-baseline", action="store_true",
                            help="Restore the step 1 tests and rerun the old-code control with the accepted adapter")
    acceptance.add_argument("--reason")
    acceptance.add_argument("--runtime-root", default=None)

    continue_run = subparsers.add_parser("continue-run")
    continue_run.add_argument("--run-id", required=True)
    continue_run.add_argument("--step-review", action="store_true")
    continue_run.add_argument("--step-review-input", action="store_true")
    continue_run.add_argument("--step-review-output", action="store_true")
    continue_run.add_argument("--step-review-call-id", default=None)
    continue_run.add_argument("--step-review-decision", choices=["approve", "reject"], default=None)
    continue_run.add_argument("--step-review-note", default=None)
    _add_sync_mode_argument(continue_run)
    continue_run.add_argument("--runtime-root", default=None)

    adjust_budget = subparsers.add_parser("adjust-budget")
    adjust_budget.add_argument("--run-id", required=True)
    adjust_budget.add_argument("--budget-id", required=True)
    adjust_budget.add_argument("--limit", required=True)
    adjust_budget.add_argument("--reason", required=True)
    adjust_budget.add_argument("--runtime-root", default=None)

    restart_design = subparsers.add_parser("restart-design")
    restart_design.add_argument("--run-id", required=True)
    restart_design.add_argument("--reason", required=True)
    restart_design.add_argument("--runtime-root", default=None)

    restart_plan = subparsers.add_parser("restart-plan")
    restart_plan.add_argument("--run-id", required=True)
    restart_plan.add_argument("--reason", required=True)
    restart_plan.add_argument("--runtime-root", default=None)

    restart_execution = subparsers.add_parser("restart-execution")
    restart_execution.add_argument("--run-id", required=True)
    restart_execution.add_argument("--reason", required=True)
    restart_execution.add_argument("--runtime-root", default=None)

    resume_execution = subparsers.add_parser("resume-execution")
    resume_execution.add_argument("--run-id", required=True)
    resume_execution.add_argument("--reason", required=True)
    resume_execution.add_argument("--runtime-root", default=None)

    rerun_qa_review = subparsers.add_parser("rerun-qa-review")
    rerun_qa_review.add_argument("--run-id", required=True)
    rerun_qa_review.add_argument("--reason", required=True)
    rerun_qa_review.add_argument("--runtime-root", default=None)

    rerun_ux = subparsers.add_parser("rerun-ux")
    rerun_ux.add_argument("--run-id", required=True)
    rerun_ux.add_argument("--reason", required=True)
    rerun_ux.add_argument("--from-commit", default=None)
    rerun_ux.add_argument("--runtime-root", default=None)

    rerun_qa = subparsers.add_parser("rerun-qa")
    rerun_qa.add_argument("--run-id", required=True)
    rerun_qa.add_argument("--reason", required=True)
    rerun_qa.add_argument("--from-commit", default=None)
    rerun_qa.add_argument("--runtime-root", default=None)

    for name in ("cancel-run", "reopen-run"):
        closing = subparsers.add_parser(name)
        closing.add_argument("--run-id", required=True)
        closing.add_argument("--runtime-root", default=None)

    approve = subparsers.add_parser("approve-checkpoint")
    approve.add_argument("--run-id", required=True)
    approve.add_argument("--checkpoint-id", default=None)
    _add_sync_mode_argument(approve)
    approve.add_argument("--runtime-root", default=None)

    answer_markdown = subparsers.add_parser("answer-markdown-questions")
    answer_markdown.add_argument("--run-id", required=True)
    answer_markdown.add_argument("--answered-by", required=True)
    answer_markdown.add_argument("--answer", dest="answers", action="append", default=[], metavar="ID=ANSWER",
                                help="Repeat for each question. Omitted answers use their recommended defaults.")
    _add_sync_mode_argument(answer_markdown)
    answer_markdown.add_argument("--runtime-root", default=None)

    onboard = subparsers.add_parser("onboard-repo")
    onboard.add_argument("--repo", required=True, help="Folder of the Git repository.")
    onboard.add_argument("--base-branch", default=None)
    onboard.add_argument("--requested-by", required=True)
    onboard.add_argument("--run-id", default=None)
    onboard.add_argument("--runtime-root", default=None)

    answer_profile = subparsers.add_parser("answer-repo-profile")
    answer_profile.add_argument("--run-id", required=True)
    answer_profile.add_argument("--answered-by", required=True)
    answer_profile.add_argument("--answer", dest="answers", action="append", default=[], metavar="ID=ANSWER",
                                help="Repeat for each question. An empty answer accepts what the agent assumed.")
    answer_profile.add_argument("--runtime-root", default=None)

    approve_profile = subparsers.add_parser("approve-repo-profile")
    approve_profile.add_argument("--run-id", required=True)
    approve_profile.add_argument("--approved-by", required=True)
    approve_profile.add_argument("--runtime-root", default=None)

    run_setup = subparsers.add_parser("choose-run-setup")
    run_setup.add_argument("--run-id", required=True)
    run_setup.add_argument("--choice", required=True, choices=["proposal", "default", "custom"])
    run_setup.add_argument("--route", default=None, help="Route of a custom choice, for example final_review.")
    run_setup.add_argument("--set", dest="values", action="append", default=[], metavar="SETTING=VALUE",
                           help="Repeat for each setting of a custom choice that differs from its route.")
    run_setup.add_argument("--chosen-by", required=True)
    _add_sync_mode_argument(run_setup)
    run_setup.add_argument("--runtime-root", default=None)

    check_profile = subparsers.add_parser("check-repo-profile", help="Try a repo profile on a clean copy of the repo.")
    check_profile.add_argument("--repo", required=True, help="The Git repository; it is copied, never changed.")
    check_profile.add_argument("--profile", required=True, help="The profile's JSON file; a .py unit adapter sits beside it.")
    check_profile.add_argument("--ref", default="HEAD", help="Branch or commit to check.")
    check_profile.add_argument("--runtime-root", default=None)

    cleanup_workspace = subparsers.add_parser("cleanup-run-workspace")
    cleanup_workspace.add_argument("--run-id", required=True)
    cleanup_workspace.add_argument("--runtime-root", default=None)
    return parser


def _add_sync_mode_argument(parser: argparse.ArgumentParser) -> None:
    """Các lệnh có side effect tool mặc định mock; real phải được chỉ rõ."""

    parser.add_argument("--sync-mode", choices=["mock", "real", "both"], default="mock")


_COMMAND_ARGUMENTS: dict[str, tuple[str, ...]] = {
    "start-or-get-run": ("dataset", "use_case", "requested_by"),
    "start-from-jira": ("issue_key", "requested_by"),
    "get-status": ("run_id",),
    "acceptance-lane": ("run_id", "resume", "reason", "restart_step", "restart_baseline"),
    "continue-run": (
        "run_id",
        "step_review",
        "step_review_input",
        "step_review_output",
        "step_review_call_id",
        "step_review_decision",
        "step_review_note",
    ),
    "restart-design": ("run_id", "reason"),
    "restart-plan": ("run_id", "reason"),
    "restart-execution": ("run_id", "reason"),
    "resume-execution": ("run_id", "reason"),
    "rerun-qa": ("run_id", "reason", "from_commit"),
    "rerun-ux": ("run_id", "reason", "from_commit"),
    "rerun-qa-review": ("run_id", "reason"),
    "adjust-budget": ("run_id", "budget_id", "limit", "reason"),
    "approve-checkpoint": ("run_id", "checkpoint_id"),
    "answer-markdown-questions": ("run_id", "answers", "answered_by"),
    "choose-run-setup": ("run_id", "choice", "route", "values", "chosen_by"),
    "cancel-run": ("run_id",),
    "reopen-run": ("run_id",),
    "cleanup-run-workspace": ("run_id",),
    "check-repo-profile": ("repo", "profile", "ref"),
    "onboard-repo": ("repo", "base_branch", "requested_by", "run_id"),
    "answer-repo-profile": ("run_id", "answers", "answered_by"),
    "approve-repo-profile": ("run_id", "approved_by"),
}

_SETTINGS_OVERRIDE_ARGUMENTS: dict[str, str] = {
    "sync_mode": "SDLC_SYNC_MODE",
}


def _pairs(entries: list[str], error_code: str, usage: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for entry in entries:
        name, separator, value = entry.partition("=")
        name = name.strip()
        if not separator or not name or name in pairs:
            raise HarnessError(error_code, usage)
        pairs[name] = value
    return pairs


def command_from_args(args: argparse.Namespace) -> ApplicationCommand:
    """Chuyển argparse Namespace thành command không phụ thuộc transport."""

    runtime_value = getattr(args, "source_runtime_root", None) or getattr(args, "runtime_root", None)
    runtime_root = Path(runtime_value) if runtime_value else None
    argument_names = _COMMAND_ARGUMENTS.get(str(args.command), ())
    arguments = {name: getattr(args, name) for name in argument_names}
    if args.command == "answer-markdown-questions":
        arguments["answers"] = _pairs(args.answers, "requirement_answers_invalid", "Use --answer ID=ANSWER once per question.")
    if args.command == "answer-repo-profile":
        arguments["answers"] = _pairs(args.answers, "repo_profile_answer_invalid", "Use --answer ID=ANSWER once per question.")
    if args.command == "choose-run-setup":
        arguments["values"] = _pairs(args.values, "run_setup_choice_invalid", "Use --set SETTING=VALUE once per setting.")
    overrides: dict[str, str] = {}
    for argument_name, setting_name in _SETTINGS_OVERRIDE_ARGUMENTS.items():
        value = getattr(args, argument_name, None)
        if value is not None:
            overrides[setting_name] = str(value)
    return ApplicationCommand(
        name=str(args.command),
        arguments=arguments,
        settings_overrides=overrides,
        runtime_root=runtime_root,
    )


def _settings_from_args(args: argparse.Namespace):
    """Compatibility helper; settings ownership now belongs to ApplicationService."""

    service = ApplicationService(root=repo_root())
    return service.settings_for(command_from_args(args))


def run(args: argparse.Namespace) -> dict[str, object]:
    """CLI adapter delegates the structured command to the application service."""

    return ApplicationService(root=repo_root()).execute(command_from_args(args))


def run_cli(
    parser: argparse.ArgumentParser,
    run_command: Callable[[argparse.Namespace], dict[str, object]],
    argv: list[str] | None,
) -> int:
    """Chạy lệnh CLI và in kết quả hoặc lỗi dưới dạng JSON UTF-8."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parser.parse_args(argv)
    try:
        payload = run_command(args)
        exit_code = 0 if payload.get("ok", True) else 1  # a check that ran and found the profile wrong is a failure
    except HarnessError as exc:
        payload = exc.to_response()
        exit_code = 1
    except Exception as exc:  # pragma: no cover - lớp bảo vệ cuối cùng cho CLI.
        payload = {"ok": False, "error_code": "internal_error", "message": str(exc)}
        exit_code = 1
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return exit_code


def main(argv: list[str] | None = None) -> int:
    return run_cli(build_parser(), run, argv)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
