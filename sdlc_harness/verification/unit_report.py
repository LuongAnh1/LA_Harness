"""Đưa báo cáo unit test của mọi công cụ về một mẫu chung, rồi kiểm mẫu đó theo luật của Harness.

Bộ đổi chỉ hiểu báo cáo của công cụ mình và trả về:

    {"files": [{"path": "src/a.test.ts", "tests": [{"name": "adds", "status": "passed"}]},
               {"path": "src/b.test.ts", "tests": [], "load_error": "Cannot find module '../x'", "unresolved": ["x"]}]}

`status` là `passed`, `failed` hoặc `skipped`. `unresolved` là đường dẫn trong repo mà file test nạp nhưng không có.

    `convert_unit_report` chạy bộ đổi: bộ có sẵn trong `ADAPTERS`, hoặc file Python của hồ sơ repo trong sandbox của Codex
    `check_unit_report` áp luật chung (mã thoát, đủ file, đủ test) → `UnitResults`
    `missing_new_module` so `unresolved` với các file mới trong Design"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
import json
from pathlib import Path
import posixpath
import re
import subprocess
import sys
from typing import Any

from ..core.errors import HarnessError
from ..core.process import find_codex, run_bounded
from .registry import allowed_environment

_SCRIPT_TIMEOUT = 60


@dataclass(frozen=True)
class UnitResults:
    """Kết quả từng test theo file; `load_error` chỉ có khi chạy đúng một file và file đó không nạp được."""

    tests: dict[str, list[tuple[str, str]]] | None = None
    load_error: str | None = None
    unresolved: tuple[str, ...] = ()


def convert_unit_report(
    adapter: str, report_path: Path, target_root: Path, *, source: str | None = None,
) -> tuple[dict[str, Any], ...]:
    """Kết quả từng file theo mẫu chung. `source` là mã của bộ đổi do hồ sơ repo mang theo; không có thì dùng bộ có sẵn."""

    if source is None:
        report = ADAPTERS[adapter](json.loads(report_path.read_text(encoding="utf-8")), target_root)
    else:
        report = _run_script(source, report_path, target_root)
    return tuple(report["files"])


def _run_script(source: str, report_path: Path, target_root: Path) -> dict[str, Any]:
    """Chạy bộ đổi của hồ sơ repo: `python <bộ đổi> <báo cáo> <gốc repo>`, in kết quả ra stdout.

    Sandbox của Codex chặn mạng và ghi file, và bộ đổi không thấy biến môi trường của máy. Nó vẫn đọc được file."""

    codex = find_codex()
    if codex is None:
        raise HarnessError("unit_adapter_sandbox_failed", "Codex CLI was not found, so the unit adapter has no sandbox to run in.")
    script = report_path.with_name("unit_adapter.py")
    script.write_text(source, encoding="utf-8")
    try:
        done = run_bounded(
            [codex, "sandbox", "-c", 'windows.sandbox="elevated"', "-c", 'sandbox_mode="read-only"',
             "-c", 'shell_environment_policy.inherit="none"', "--",
             sys.executable, "-I", "-X", "utf8", str(script), str(report_path), str(target_root)],
            cwd=str(report_path.parent), env=allowed_environment(), timeout=_SCRIPT_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"The unit adapter did not finish within {_SCRIPT_TIMEOUT} s.") from exc
    if done.returncode:
        raise ValueError(f"The unit adapter failed: {(done.stderr or done.stdout).strip()[-1500:]}")
    report = json.loads(done.stdout)
    files = report.get("files") if isinstance(report, dict) else None
    if not isinstance(files, list) or not all(
        isinstance(item, dict) and item.keys() <= {"path", "tests", "load_error", "unresolved"}
        and isinstance(item.get("path"), str) and isinstance(item.get("tests"), list)
        and all(isinstance(row, dict) and row.keys() == {"name", "status"} and isinstance(row["status"], str) for row in item["tests"])
        and isinstance(item.get("load_error", ""), str)
        and isinstance(item.get("unresolved", []), list) and all(isinstance(path, str) for path in item.get("unresolved", []))
        for item in files
    ):
        raise ValueError("The unit adapter did not print results in the common shape.")
    return report


def check_unit_report(files: Collection[dict[str, Any]], exit_code: int, *, unit_file: str | None = None) -> UnitResults:
    """Áp luật chung lên kết quả của bộ đổi; ValueError khi không giải thích được mã thoát hoặc thiếu kết quả."""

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
    """Vitest's JSON reporter. A failed suite without a failed assertion (a broken `beforeAll`) did not load: Vitest
    lists its tests as skipped, and only the exit status is red."""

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
        rows = []
        for assertion in assertions:
            if assertion["status"] not in {"passed", "failed", "skipped", "pending", "todo", "disabled"}:
                raise ValueError(f"Invalid unit assertion result for {path}.")
            status = assertion["status"] if assertion["status"] in {"passed", "failed"} else "skipped"
            rows.append({"name": assertion["fullName"], "status": status})
        failures = sum(row["status"] == "failed" for row in rows)
        if not failures and item["status"] == "failed" and isinstance(message, str) and (message.strip() or rows):
            message = message.strip() or "A setup or teardown step failed outside the tests."
            files.append({"path": path, "tests": [], "load_error": message, "unresolved": _vitest_unresolved(message, path)})
            continue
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
