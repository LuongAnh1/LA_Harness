"""Kiểm đề xuất cách chạy mà Refiner viết ngay sau bản nháp Requirement và giữ cấu hình owner chọn.

Refiner nêu điều tìm thấy ở từng dấu hiệu, file dự kiến sửa, kiểu chạy và mục cấu hình muốn
đổi. Owner chọn trước khi run đi tiếp.

    cấu hình hiện tại → `default_setup` → `presets` → `settings_table` (vào prompt)
    file JSON của Refiner → `proposal_issues` → `resolve` → cấu hình của run
    mục owner tự chỉnh → `owner_setup` → cấu hình của run
    mọi phase đọc cấu hình đó qua `run_values`

Máy kiểm hình dạng, file có thật, giới hạn giá trị và mức tối thiểu của "một lượt". Cân nhắc
các dấu hiệu để chọn kiểu chạy là việc của agent."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
import json
from pathlib import PurePosixPath

from ...core.config import Settings

ROUTES = ("one_turn", "final_review", "full")  # light to heavy
SIGNS = ("change_scope", "database", "access", "existing_behavior", "concurrency", "open_questions")
MAX_REVIEWS = 2
# Provisional (owner 2026-12-27): above this many product files a change does not fit one agent turn.
MAX_ONE_TURN_FILES = 5
# Provisional (owner 2026-12-27): `auto` codes in parallel only when the plan's estimate drops by at least this share.
AUTO_PARALLEL_GAIN = 0.25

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
    "acceptance_lane": (_SWITCH, "acceptance tests written blind, in parallel with the design; they replace `qa`"),
    "ux": (_SWITCH, "after the scenario checks pass, look at the finished pages and polish them; true when the use case "
                    "adds or changes something people see"),
}


def default_setup(settings: Settings) -> dict[str, object]:
    """The configuration a run follows when the owner changes nothing."""

    parallel = settings.hoc_execution_mode == "b"
    return {
        "requirement_reviews": MAX_REVIEWS, "questions_by": "owner", "design_reviews": MAX_REVIEWS,
        "stop_requirement": True, "stop_design": True, "stop_plan": True, "stop_base": settings.hoc_base_review_pause,
        "execution": "parallel" if parallel else "serial", "base_review": True,
        "qa": settings.hoc_qa_enabled, "acceptance_lane": settings.acceptance_lane,
        # The acceptance lane brings the UX stage along unless the configuration says otherwise.
        "ux": settings.hoc_ux_enabled or (settings.acceptance_lane and parallel and not settings.hoc_ux_enabled_explicit),
    }


def run_values(state: Mapping[str, object], settings: Settings) -> dict[str, object]:
    """The configuration of this run: what the owner chose, or today's for a run that has no choice."""

    chosen = (state.get("run_setup") or {}).get("values")
    if chosen is None:
        if "design_opencode_flow" in state or "acceptance_lane_config" in state:  # the lane was fixed when Design started
            settings = replace(settings, acceptance_lane=bool(state.get("acceptance_lane_config")))
        return default_setup(settings)
    return {"acceptance_lane": False, "ux": False, **chosen}  # runs that chose before these settings existed


def execution_mode(execution: object, schedule: Mapping[str, Mapping[str, object]]) -> str:
    """Mode of the coding stage; `auto` compares the plan's two estimates, which count the same work."""

    if execution == "auto":
        return "b" if schedule["mode_b"]["T"] <= (1 - AUTO_PARALLEL_GAIN) * schedule["mode_a"]["T"] else "a"
    return "b" if execution == "parallel" else "a"


def document_note(values: Mapping[str, object]) -> str:
    """What the task texts of the coding stage would otherwise get wrong: documents nobody checked are not approved."""

    unread = [name for name, reviews, stop in (("requirements", "requirement_reviews", "stop_requirement"),
                                               ("design", "design_reviews", "stop_design"))
              if not values[reviews] and not values[stop]]
    if not unread:
        return ""
    return (f"Note on this run: the {' and the '.join(unread)} did not go through a review or an approval of the owner. "
            "They are still the contract of this task. Where the design contradicts the requirements, the requirements win.")


def presets(default: Mapping[str, object]) -> dict[str, dict[str, object]]:
    """What each route sets. The full route is the configuration the run would use without a choice."""

    return {
        "one_turn": {"requirement_reviews": 0},
        "final_review": {
            "requirement_reviews": 0, "questions_by": "owner", "design_reviews": 0, "stop_requirement": False,
            "stop_design": False, "stop_plan": False, "stop_base": False, "execution": "serial", "base_review": False,
            "qa": True, "ux": False,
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
        issues.append("why must say why this route fits.")
    if route in ROUTES[1:] and not _text(proposal.get("why_not_lighter")):
        issues.append("why_not_lighter must say what the next lighter route would miss.")

    signs = proposal.get("signs")
    if not isinstance(signs, dict) or set(signs) != set(SIGNS) or not all(isinstance(item, dict) for item in signs.values()):
        issues.append(f"signs must be an object with exactly these entries: {', '.join(SIGNS)}.")
        signs = {}
    for name, sign in signs.items():
        if not _text(sign.get("finding")):
            issues.append(f"signs.{name}: finding must say what you found.")
        files = sign.get("files")
        if not isinstance(files, list):
            issues.append(f"signs.{name}: files must be a list of repository paths.")
            continue
        missing = [str(path) for path in files if not _repo_path(path) or not repo_file_exists(path)]
        if missing:
            issues.append(f"signs.{name}: these files are not in the repository: {missing}.")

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
    if preset is not None and not issues and (conflict := _conflict({**preset, **{i["setting"]: i["value"] for i in changes}})):
        issues.append(f"changes: {conflict}")
    return issues


def _conflict(values: Mapping[str, object]) -> str:
    if values.get("ux") and not (values.get("qa") or values.get("acceptance_lane")):
        return "ux needs qa or acceptance_lane: the pages are polished only after they passed their checks."
    return ""


def setting_options() -> dict[str, list[object]]:
    return {name: list(options) for name, (options, _) in _SETTINGS.items()}


def owner_setup(route: str, written: Mapping[str, str], route_presets: Mapping[str, Mapping[str, object]]) -> dict[str, object]:
    """The setup the owner wrote: the values of the route, except where `written` names another one as text."""

    if route not in ROUTES:
        raise ValueError(f"route must be one of {list(ROUTES)}.")
    values = dict(route_presets[route])
    for name, text in written.items():
        if name not in values:
            raise ValueError(f"{name} is not a setting of the route {route}.")
        options = {str(option).lower(): option for option in _SETTINGS[name][0]}
        if text not in options:
            raise ValueError(f"{name} must be one of {', '.join(options)}.")
        values[name] = options[text]
    if conflict := _conflict(values):
        raise ValueError(conflict)
    return {"route": route, "values": values}


def resolve(proposal: Mapping[str, object], route_presets: Mapping[str, Mapping[str, object]]) -> dict[str, object]:
    """The run configuration a checked proposal stands for."""

    route = str(proposal["route"])
    return {"route": route,
            "values": {**route_presets[route], **{item["setting"]: item["value"] for item in proposal["changes"]}}}
