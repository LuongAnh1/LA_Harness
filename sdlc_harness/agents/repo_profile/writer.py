"""Lời giao việc cho agent viết hồ sơ repo, và kiểm mẫu của các câu hỏi nó gửi chủ dự án.

    `write_packet`    lượt đầu: đọc repo rồi viết hồ sơ, bộ đổi báo cáo và câu hỏi
    `repair_packet`   Harness chạy thử thấy sai: nêu đúng các việc sai
    `answers_packet`  chủ dự án trả lời khác với điều agent đã giả định

Workflow `workflows/repo_profile/onboard.py` gọi agent và chạy thử hồ sơ."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
import platform
import re

from ...profiles.repo_profile import FUNCTIONS

FOLDER = "docs/sdlc-local/repo-profile"  # trong bản chép repo giao cho agent
PROFILE, QUESTIONS, SCAN, FILES, CHECK = "profile.json", "questions.json", "scan.json", "files.txt", "check.py"
QUESTION_KEYS = {"id", "job", "question", "assumed"}
_PROMPT = Path(__file__).with_name("prompts") / "repo_profile_write.md"
# Mục trong hồ sơ mà một câu hỏi có thể nói tới.
_JOBS = (*FUNCTIONS, "components", "protected_paths", "required_paths")
_CLOSING = (f"\n\nThe same rules hold as before. Update the files in `{FOLDER}`, keep `{QUESTIONS}` to what is still open, run "
            f"`python -B {FOLDER}/{CHECK}` until it prints OK, and reply with one short sentence per change.")


def write_packet() -> str:
    text = _PROMPT.read_text(encoding="utf-8")
    slots = {"FOLDER_REF": FOLDER, "PROFILE_REF": f"{FOLDER}/{PROFILE}", "QUESTIONS_REF": f"{FOLDER}/{QUESTIONS}",
             "SCAN_REF": f"{FOLDER}/{SCAN}", "FILES_REF": f"{FOLDER}/{FILES}", "CHECK_REF": f"{FOLDER}/{CHECK}",
             "PLATFORM": platform.system()}
    return re.sub(r"\{\{([A-Z_]+)\}\}", lambda match: slots[match[1]], text)


def repair_packet(problems: Iterable[tuple[str, str]]) -> str:
    rows = "\n\n".join(f"### {job}\n\n{problem}" for job, problem in problems)
    return ("The Harness tried your profile on a clean copy of the repository. These points failed:\n\n" + rows +
            "\n\nFind the cause of each in the repository and correct those jobs; leave the others as they are. Do not weaken a "
            "command to make a check pass. If a point fails because the repository itself is broken or cannot do it, keep the right "
            "command and say so in a question." + _CLOSING)


def answers_packet(rows: Iterable[Mapping[str, str]]) -> str:
    text = "\n\n".join(f"### {row['id']} ({row['job']})\n\nQuestion: {row['question']}\n\nYou assumed: {row['assumed']}\n\n"
                       f"The owner answers: {row['answer']}" for row in rows)
    return ("The owner answered questions about the profile. Change the profile where an answer differs from what you assumed, and "
            "drop the answered questions.\n\n" + text + _CLOSING)


def question_problems(value: object) -> list[str]:
    """Các chỗ sai mẫu trong danh sách câu hỏi."""

    if not isinstance(value, list) or not all(isinstance(item, dict) and item.keys() == QUESTION_KEYS for item in value):
        return [f"phải là một danh sách JSON, mỗi câu có đúng các khóa {sorted(QUESTION_KEYS)}"]
    problems = [f"{item['id']}: {key} phải là chữ và không được rỗng" for item in value for key in sorted(QUESTION_KEYS)
                if not isinstance(item[key], str) or not item[key].strip()]
    ids = [str(item["id"]) for item in value]
    problems += [f"mã câu hỏi phải có dạng Q-1: {name}" for name in ids if not re.fullmatch(r"Q-[1-9][0-9]*", name)]
    problems += [f"mã câu hỏi bị lặp: {name}" for name in sorted({name for name in ids if ids.count(name) > 1})]
    problems += [f"{item['id']}: job phải là một trong {', '.join(_JOBS)}" for item in value if item["job"] not in _JOBS]
    return problems
