"""Kiểm đề xuất cách chạy mà Refiner viết ngay sau bản nháp Requirement.

Refiner nêu dấu hiệu, file dự kiến sửa, kiểu chạy và mục cấu hình muốn đổi. Owner chọn
trước khi run đi tiếp.

    cấu hình hiện tại → `presets` → `settings_table` (vào prompt)
    file JSON của Refiner → `proposal_issues` → `resolve` → cấu hình của run

Máy kiểm hình dạng, file có thật, giới hạn giá trị và mức tối thiểu. Mức của từng dấu hiệu
do agent chịu trách nhiệm."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import json
from pathlib import PurePosixPath

ROUTES = ("one_turn", "final_review", "full")  # light to heavy
SIGNS = ("change_scope", "database", "access", "existing_behavior", "concurrency", "open_questions")
MAX_REVIEWS = 2
# Provisional (owner 2026-12-27): above this many product files a change does not fit one agent turn.
MAX_ONE_TURN_FILES = 5

_REVIEWS = tuple(range(MAX_REVIEWS + 1))
_SWITCH = (True, False)
_SETTINGS: dict[str, tuple[tuple[object, ...], str]] = {
    "requirement_reviews": (_REVIEWS, "most review-and-revise rounds of the requirements"),
    "questions_by": (("owner", "agent"), "who settles the open questions"),
    "design_reviews": (_REVIEWS, "most review-and-revise rounds of the design"),
    "stop_requirement": (_SWITCH, "wait for the owner's approval of the requirements"),
    "stop_design": (_SWITCH, "wait for the owner's approval of the design"),
    "stop_plan": (_SWITCH, "wait for the owner's approval of the plan"),
    "stop_base": (_SWITCH, "wait for the owner's approval of the shared base code"),
    "execution": (("serial", "parallel", "auto"), "one coding agent, several, or decided from the plan"),
    "base_review": (_SWITCH, "independent review of the shared base code"),
    "qa": (_SWITCH, "browser and API checks of every scenario"),
    "acceptance_lane": (_SWITCH, "acceptance tests written blind, in parallel with the design"),
    "ux": (_SWITCH, "review of the finished user interface"),
}


def presets(default: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """What each route sets. The full route is the configuration the run would use without a choice."""

    return {
        "one_turn": {"requirement_reviews": 0},
        "final_review": {
            "requirement_reviews": 0, "questions_by": "owner", "design_reviews": 0, "stop_requirement": False,
            "stop_design": False, "stop_plan": False, "stop_base": False, "execution": "serial", "base_review": False,
            "qa": True,
        },
        "full": dict(default),
    }


def settings_table(route_presets: Mapping[str, Mapping[str, object]]) -> str:
    lines = ["| Setting | Meaning | Values | " + " | ".join(f"`{route}`" for route in ROUTES) + " |",
             "| --- | --- | --- |" + " --- |" * len(ROUTES)]
    for name, (values, meaning) in _SETTINGS.items():
        cells = [json.dumps(route_presets[route][name]) if name in route_presets[route] else "-" for route in ROUTES]
        lines.append(f"| `{name}` | {meaning} | {', '.join(json.dumps(value) for value in values)} | "
                     + " | ".join(cells) + " |")
    return "\n".join(lines)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _repo_path(value: object) -> bool:
    return (_text(value) and "\\" not in value and ":" not in value
            and not value.startswith("/") and ".." not in PurePosixPath(value).parts)


def proposal_issues(raw_text: str, data: dict, repo_file_exists: Callable[[str], bool]) -> list[str]:
    """Mechanical checks. `data` holds the presets, the schema folder and the test suffixes of the project."""

    try:
        proposal = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return [f"The file is not valid JSON ({exc.msg} at line {exc.lineno})."]
    if not isinstance(proposal, dict):
        return ["The file must be one JSON object."]
    issues = []
    route = proposal.get("route")
    if route not in ROUTES:
        issues.append(f"route must be one of {list(ROUTES)}.")
    if not _text(proposal.get("why")):
        issues.append("why must say in one or two sentences why this route fits.")

    signs = proposal.get("signs")
    if not isinstance(signs, dict) or set(signs) != set(SIGNS) or not all(isinstance(item, dict) for item in signs.values()):
        issues.append(f"signs must be an object with exactly these entries: {', '.join(SIGNS)}.")
        signs = {}
    for name, sign in signs.items():
        if sign.get("level") not in ROUTES:
            issues.append(f"signs.{name}: level must be one of {list(ROUTES)}.")
        elif route in ROUTES and ROUTES.index(sign["level"]) > ROUTES.index(route):
            issues.append(f"route {route} is lighter than the sign {name} ({sign['level']}); the heaviest sign decides.")
        if not _text(sign.get("why")):
            issues.append(f"signs.{name}: why must be one sentence.")
        files = sign.get("files")
        if not isinstance(files, list):
            issues.append(f"signs.{name}: files must be a list of repository paths.")
            continue
        missing = [str(path) for path in files if not _repo_path(path) or not repo_file_exists(path)]
        if missing:
            issues.append(f"signs.{name}: these files are not in the repository: {missing}.")
        if not files and name != "open_questions" and sign.get("level") in ROUTES[1:]:
            issues.append(f"signs.{name}: a level above {ROUTES[0]} needs at least one repository file as evidence.")

    issues += _file_issues(proposal.get("expected_files"), route, data, repo_file_exists)
    issues += _change_issues(proposal.get("changes"), data["presets"].get(route) if route in ROUTES else None, route)
    return issues


def _file_issues(files: object, route: object, data: dict, repo_file_exists: Callable[[str], bool]) -> list[str]:
    if not isinstance(files, list) or not files or not all(
        isinstance(item, dict) and _repo_path(item.get("path")) and isinstance(item.get("new"), bool) for item in files
    ):
        return ['expected_files must be a non-empty list of {"path": "<relative path with />", "new": true or false}.']
    paths = [item["path"] for item in files]
    issues = [f"expected_files names {path} more than once." for path in sorted({p for p in paths if paths.count(p) > 1})]
    for item in files:
        if item["new"] == repo_file_exists(item["path"]):
            issues.append(f"expected_files: {item['path']} " + ("already exists, so new is false."
                                                                if item["new"] else "does not exist, so new is true."))
    if route == ROUTES[0]:
        root = data["schema_root"].rstrip("/") + "/"
        schema = [path for path in paths if path.startswith(root)]
        if schema:
            issues.append(f"A change to the database schema ({', '.join(schema)}) cannot use {ROUTES[0]}.")
        product = [path for path in paths if not path.endswith(tuple(data["test_suffixes"]))]
        if len(product) > MAX_ONE_TURN_FILES:
            issues.append(f"{len(product)} product files cannot use {ROUTES[0]}; the most is {MAX_ONE_TURN_FILES}.")
    return issues


def _change_issues(changes: object, preset: Mapping[str, object] | None, route: object) -> list[str]:
    if not isinstance(changes, list) or not all(isinstance(item, dict) for item in changes):
        return ['changes must be a list of {"setting", "value", "why"} objects, or [].']
    issues, seen = [], set()
    for item in changes:
        name, value = item.get("setting"), item.get("value")
        if not isinstance(name, str) or name in seen:
            issues.append(f"changes names {name!r} more than once or without a setting name.")
            continue
        seen.add(name)
        if preset is not None and name not in preset:
            issues.append(f"changes: {name} is not a setting of the route {route}.")
        elif name in _SETTINGS and not any(type(value) is type(option) and value == option for option in _SETTINGS[name][0]):
            issues.append(f"changes: {name} must be one of {json.dumps(_SETTINGS[name][0])}.")
        elif preset is not None and value == preset[name]:
            issues.append(f"changes: {name} already has the value {json.dumps(value)} in the route {route}; drop the row.")
        if not _text(item.get("why")):
            issues.append(f"changes: {name} needs a why.")
    return issues


def resolve(proposal: Mapping[str, object], route_presets: Mapping[str, Mapping[str, object]]) -> dict[str, object]:
    """The run configuration a checked proposal stands for."""

    route = str(proposal["route"])
    return {"route": route,
            "values": {**route_presets[route], **{item["setting"]: item["value"] for item in proposal["changes"]}}}
