"""Launch long ops commands and probe their lifetime locks."""
import os
from pathlib import Path
import subprocess
import sys

from sdlc_harness.application.hoc_read import _lock_held, _path


PROCESS_ACTIONS = frozenset({
    "answer_markdown_questions", "choose_run_setup", "approve_checkpoint", "continue_run", "rerun_qa", "rerun_ux",
    "restart_design", "restart_plan", "rerun_qa_review", "acceptance_lane", "preview_app", "onboard_repo", "answer_repo_profile",
})


def alive(directory):
    return _lock_held(_path(directory, "alive.lock"))


def open_process(job_path):
    argv = [sys.executable, "-m", "sdlc_server.operations", str(job_path)]
    with _path(job_path.parent, "output.log").open("ab") as log:
        options = dict(cwd=Path(__file__).resolve().parents[2], stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        if os.name != "nt":
            return subprocess.Popen(argv, start_new_session=True, **options)
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
        except OSError:
            return subprocess.Popen(argv, creationflags=flags, **options)
