"""Đưa báo cáo unit test của mọi công cụ về một mẫu chung, rồi kiểm mẫu đó theo luật của Harness.

Bộ đổi chỉ hiểu báo cáo của công cụ mình và trả về:

    {"files": [{"path": "src/a.test.ts", "tests": [{"name": "adds", "status": "passed"}]},
               {"path": "src/b.test.ts", "tests": [], "load_error": "Cannot find module '../x'", "unresolved": ["x"]}]}

`status` là `passed`, `failed` hoặc `skipped`. `unresolved` là đường dẫn trong repo mà file test nạp nhưng không có.

    `read_unit_report` → bộ đổi trong `ADAPTERS` → luật chung (mã thoát, đủ file, đủ test) → `UnitResults`
    `missing_new_module` so `unresolved` với các file mới trong Design"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
import json
from pathlib import Path
import posixpath
import re
from typing import Any


@dataclass(frozen=True)
class UnitResults:
    """Kết quả từng test theo file; `load_error` chỉ có khi chạy đúng một file và file đó không nạp được."""

    tests: dict[str, list[tuple[str, str]]] | None = None
    load_error: str | None = None
    unresolved: tuple[str, ...] = ()


def read_unit_report(
    adapter: str, report_path: Path, target_root: Path, exit_code: int, *, unit_file: str | None = None,
) -> UnitResults:
    """Đọc báo cáo của một lượt chạy; ValueError khi báo cáo không giải thích được mã thoát hoặc thiếu kết quả."""

    files = ADAPTERS[adapter](json.loads(report_path.read_text(encoding="utf-8")), target_root)["files"]
    tests: dict[str, list[tuple[str, str]]] = {}
    unloaded: dict[str, UnitResults] = {}
    for item in files:
        path, rows, load_error = item["path"], item["tests"], item.get("load_error")
        if path in tests or path in unloaded or bool(rows) == bool(load_error):
            raise ValueError(f"Missing or duplicate unit test results for {path}.")
        if load_error:
            unloaded[path] = UnitResults(load_error=load_error, unresolved=tuple(item.get("unresolved", ())))
            continue
        for row in rows:
            if not isinstance(row["name"], str) or not row["name"].strip() or row["status"] not in {
                "passed", "failed", "skipped",
            }:
                raise ValueError(f"Invalid unit test result for {path}.")
        tests[path] = [(row["name"], row["status"]) for row in rows]
    red = bool(unloaded) or any(status == "failed" for rows in tests.values() for _, status in rows)
    if not files or exit_code != int(red):
        raise ValueError("The report does not account for the exit status and all failing tests.")
    if unit_file is not None and tests.keys() | unloaded.keys() != {unit_file}:
        raise ValueError("The report does not match the selected unit file.")
    if unloaded and unit_file is None:
        raise ValueError(f"Missing or duplicate unit test results for {min(unloaded)}.")
    return unloaded[unit_file] if unloaded else UnitResults(tests=tests)


def _vitest(report: Any, target_root: Path) -> dict[str, Any]:
    """Vitest's JSON reporter. A failed suite without a failed assertion (a broken `beforeAll`) is refused."""

    if not isinstance(report["testResults"], list):
        raise ValueError("Expected a testResults array.")
    files = []
    failed = 0
    for item in report["testResults"]:
        raw_name = item["name"]
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("Missing unit test file path.")
        path = (target_root / raw_name).resolve().relative_to(target_root).as_posix()
        assertions = item.get("assertionResults", [])
        message = item.get("message")
        if not isinstance(assertions, list):
            raise ValueError(f"Missing or duplicate unit test results for {path}.")
        if not assertions and item["status"] == "failed" and isinstance(message, str) and message.strip():
            files.append({"path": path, "tests": [], "load_error": message, "unresolved": _vitest_unresolved(message, path)})
            continue
        rows = []
        for assertion in assertions:
            if assertion["status"] not in {"passed", "failed", "skipped", "pending", "todo", "disabled"}:
                raise ValueError(f"Invalid unit assertion result for {path}.")
            status = assertion["status"] if assertion["status"] in {"passed", "failed"} else "skipped"
            rows.append({"name": assertion["fullName"], "status": status})
        failures = sum(row["status"] == "failed" for row in rows)
        if item["status"] != ("failed" if failures else "passed"):
            raise ValueError(f"Unit suite result is inconsistent or has a non-assertion failure in {path}.")
        files.append({"path": path, "tests": rows})
        failed += failures
    # Vitest counts nested describe blocks as suites, independently of testResults files.
    green = failed == 0 and not any("load_error" in item for item in files)
    if report["numFailedTests"] != failed or report["success"] is not green:
        raise ValueError("Vitest's totals do not match its test results.")
    return {"files": files}


def _vitest_unresolved(message: str, test_path: str) -> list[str]:
    """The repo path of a relative import Vitest could not find; a trailing slash names the folder's index."""

    clean = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", message).strip()
    match = re.fullmatch(r"Cannot find module '(\.\.?/[^'\\:\x00-\x1f]*)'(?: imported from [^\r\n]+)?", clean)
    if not match:
        return []
    path = posixpath.normpath(posixpath.join(posixpath.dirname(test_path), match[1]))
    if path in {"..", "/"} or path.startswith(("../", "/")):
        return []
    return [posixpath.normpath(posixpath.join(path, "index")) if match[1].endswith("/") else path]


ADAPTERS = {"vitest": _vitest}


def missing_new_module(unresolved: Collection[str], new_files: Collection[str]) -> bool:
    """Whether a test file fails to load because it imports a file Design declares new."""

    return any(_names_new_file(path, new_files) for path in unresolved)


def _names_new_file(path: str, new_files: Collection[str]) -> bool:
    if path in new_files:
        return True
    extensions = (".ts", ".tsx", ".js", ".jsx")
    stem, suffix = posixpath.splitext(path)
    if suffix == ".js":
        return any(stem + ext in new_files for ext in (".ts", ".tsx"))
    if suffix == ".jsx":
        return stem + ".tsx" in new_files
    if suffix in extensions:
        return False
    index = posixpath.normpath(posixpath.join(path, "index"))
    return any(base + ext in new_files for base in (path, index) for ext in extensions)
