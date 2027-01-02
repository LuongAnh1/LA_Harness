"""Chuẩn bị worktree và chạy các bước kiểm chứng đã ghim cho run H-OC.

Bộ chạy lấy lệnh từ hồ sơ repo của run, kiểm thư mục chạy và thu kết quả từng bước.
Các bước cần cơ sở dữ liệu riêng nhận biến môi trường theo mã run. Bước chuẩn bị
có thể dùng lại kết quả khi dấu kiểm đầu vào còn khớp.

    `VerificationRunner.prepare_worktree` → `_run_preparations` → `_run_profiled_preparation`
    `VerificationRunner.run_harness_stages` → `_run_profiled_stages` → `VerificationResult`"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, replace
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from typing import Any

from ..core.errors import HarnessError
from ..core.process import run_bounded
from ..profiles.repo_profile import Database, fill
from .policy import VerificationStagePolicy
from .registry import (
    VerificationPreparationSpec,
    VerificationStageSpec,
    allowed_environment,
    resolve_verification_preparation_specs,
    resolve_verification_stage_specs,
)
from .seed_spec import seed_spec_environment
from .unit_report import ADAPTERS, UnitResults, check_unit_report, convert_unit_report

MAX_OUTPUT_CHARS = 20000
# Test có sẵn chạy riêng 0,4 giây vẫn có thể quá hạn 5 giây trong bộ đầy đủ khi máy chậm (flowsketch UC1, 2027-01-01).
# Tối đa ngần này file trượt ngoài dự kiến thì chạy lại riêng từng file; nhiều hơn thì coi là lỗi thật.
RERUN_ALONE_LIMIT = 3
# Run-scoped database identity; Compose creates it and DATABASE_URL points at it.
_RUN_DATABASE_USER = "postgres"
_RUN_DATABASE_PASSWORD = "postgres"
_RUN_DATABASE_NAME = "sdlc_app"
DATABASE_STAGES = ("database_ready", "migrate_and_seed")


@dataclass(frozen=True)
class VerificationStageResult:
    """Bằng chứng thực thi của một stage profile-owned."""

    stage_id: str
    status: str
    argv: tuple[str, ...]
    cwd: str
    timeout_seconds: int
    exit_code: int | None
    duration_seconds: float
    stdout: str
    stderr: str
    reason: str
    failure_kind: str = ""
    timed_out: bool = False
    selected_test_files: tuple[str, ...] = ()
    verified_test_files: tuple[str, ...] = ()
    # Env the stage ran with, by source; names only except reviewed constants (L5.5.1, Documentation Closure).
    env_keys: dict[str, object] | None = None
    unit_tests: dict[str, list[tuple[str, str]]] | None = None
    unit_load_error: str | None = None
    unit_unresolved: tuple[str, ...] = ()
    # What the adapter reported file by file, also when the Harness then refused the report; not part of the artifact.
    unit_files: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "stage_id": self.stage_id,
            "status": self.status,
            "argv": list(self.argv),
            "cwd": self.cwd,
            "timeout_seconds": self.timeout_seconds,
            "exit_code": self.exit_code,
            "duration_seconds": round(self.duration_seconds, 3),
            "stdout": self.stdout,
            "stderr": self.stderr,
            "reason": self.reason,
            "failure_kind": self.failure_kind,
            "timed_out": self.timed_out,
            "selected_test_files": list(self.selected_test_files),
            "verified_test_files": list(self.verified_test_files),
        }
        if self.unit_tests is not None:
            payload["unit_tests"] = self.unit_tests
        if self.unit_load_error is not None:
            payload["unit_load_error"] = self.unit_load_error
            payload["unit_unresolved"] = list(self.unit_unresolved)
        if self.env_keys is not None:
            payload["env_keys"] = dict(self.env_keys)
        return payload


@dataclass(frozen=True)
class VerificationResult:
    """Kết quả chạy compile/unit test command của target repo."""

    status: str
    command: str
    cwd: str
    exit_code: int | None
    duration_seconds: float
    stdout: str
    stderr: str
    reason: str
    failure_kind: str = ""
    timed_out: bool = False
    discovered_test_entrypoints: tuple[str, ...] = ()
    executed_test_entrypoints: tuple[str, ...] = ()
    planned_stage_ids: tuple[str, ...] = ()
    executed_stage_ids: tuple[str, ...] = ()
    stage_results: tuple[VerificationStageResult, ...] = ()
    preparation_results: tuple[VerificationStageResult, ...] = ()
    selected_test_files: tuple[str, ...] = ()
    verified_test_files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "command": self.command,
            "cwd": self.cwd,
            "exit_code": self.exit_code,
            "duration_seconds": round(self.duration_seconds, 3),
            "stdout": self.stdout,
            "stderr": self.stderr,
            "reason": self.reason,
            "failure_kind": self.failure_kind,
            "timed_out": self.timed_out,
            "discovered_test_entrypoints": list(self.discovered_test_entrypoints),
            "executed_test_entrypoints": list(self.executed_test_entrypoints),
            "planned_stage_ids": list(self.planned_stage_ids),
            "executed_stage_ids": list(self.executed_stage_ids),
            "stage_results": [item.to_dict() for item in self.stage_results],
            "preparation_results": [item.to_dict() for item in self.preparation_results],
            "selected_test_files": list(self.selected_test_files),
            "verified_test_files": list(self.verified_test_files),
        }


class VerificationRunner:
    """Chạy ordered profile stages và phân loại kết quả."""

    def run_harness_stages(
        self,
        *,
        target_path: Path,
        run_id: str,
        verification_policy: VerificationStagePolicy,
        stage_ids: tuple[str, ...],
        report_unit_tests: bool = False,
        unit_file: str | None = None,
        seed_test_env: dict[str, str] | None = None,
        database_name: str = _RUN_DATABASE_NAME,
        rerun_unit_alone: bool = False,
    ) -> VerificationResult:
        """Run an ordered selection of pinned stages with optional Harness-owned unit evidence, on the run's database
        or on another one of the same Postgres. `rerun_unit_alone`: see `_rerun_unit`."""

        selected = set(stage_ids)
        if (not selected
                or tuple(stage for stage in verification_policy.stage_ids if stage in selected) != stage_ids
                or (report_unit_tests and "unit" not in selected)
                or (unit_file is not None and (not report_unit_tests or selected - set(DATABASE_STAGES) != {"unit"}))):
            raise HarnessError(
                "verification_stage_policy_invalid", "Invalid Harness stage selection for the run policy.", run_id=run_id,
            )
        return self._run_profiled_stages(
            target_path=target_path,
            verification_policy=verification_policy,
            selected_stage_ids=stage_ids,
            run_id=run_id,
            report_unit_tests=report_unit_tests,
            unit_file=unit_file,
            seed_test_env=seed_test_env,
            database_name=database_name,
            rerun_unit_alone=rerun_unit_alone,
        )

    def _rerun_unit(self, failed: VerificationStageResult, target_root: Path, **options: Any) -> VerificationStageResult:
        """Bộ unit test trượt thì chạy lại cả bộ một lần, có báo cáo từng file; còn ít file trượt thì chạy riêng từng
        file. Đạt thì bước unit là đạt và lý do ghi rõ file nào; không thì giữ nguyên kết quả trượt ban đầu."""

        def run(file: str | None = None) -> VerificationStageResult | None:
            result = self._run_profiled_stages(target_path=target_root, selected_stage_ids=("unit",),
                                               report_unit_tests=True, unit_file=file, **options)
            return result.stage_results[0] if result.stage_results else None

        again = run()
        if again is None or again.unit_tests is None:
            return failed
        red = sorted(path for path, rows in again.unit_tests.items() if any(status == "failed" for _, status in rows))
        if len(red) > RERUN_ALONE_LIMIT or not all((target_root / path).is_file() for path in red):
            return failed
        if any(alone is None or alone.status != "passed" for alone in map(run, red)):
            return failed
        return replace(failed, status="passed", failure_kind="", reason=(
            f"Unit tests failed in the full suite but passed when run alone: {', '.join(red)}" if red
            else "Unit tests failed once and passed in a second full run."))

    def prepare_worktree(
        self,
        *,
        target_path: Path,
        run_id: str,
        verification_policy: VerificationStagePolicy,
        preparation_ids: tuple[str, ...] | None = None,
    ) -> tuple[VerificationStageResult, ...]:
        """Run the pinned fingerprinted preparations, optionally selecting a subset."""

        target_root = target_path.resolve()
        if not target_root.is_dir():
            raise HarnessError("verification_preparation_failed", "Preparation target is not a directory.", run_id=run_id)
        specs = resolve_verification_preparation_specs(verification_policy)
        if preparation_ids is not None:
            requested = set(preparation_ids)
            specs = tuple(spec for spec in specs if spec.preparation_id in requested)
            if len(specs) != len(preparation_ids):
                raise HarnessError(
                    "verification_stage_policy_invalid", "Invalid worktree preparation selection.", run_id=run_id,
                )
        return tuple(_run_preparations(target_root, specs))

    def _run_profiled_stages(
        self,
        *,
        target_path: Path,
        verification_policy: VerificationStagePolicy,
        selected_stage_ids: tuple[str, ...],
        run_id: str,
        report_unit_tests: bool = False,
        unit_file: str | None = None,
        seed_test_env: dict[str, str] | None = None,
        database_name: str = _RUN_DATABASE_NAME,
        rerun_unit_alone: bool = False,
    ) -> VerificationResult:
        """Chạy ordered smoke suite bằng registry, không đọc executable data từ packet."""

        database, tests = verification_policy.profile.database, verification_policy.profile.browser_tests
        specs = resolve_verification_stage_specs(verification_policy)
        # Harness-owned env reaches exactly one stage each; no other stage sees these keys.
        stage_extra_env = {
            "browser_e2e": {k: seed_test_env[k] for k in ("SDLC_SEED_TOOL", "SDLC_SEED_URL", "SDLC_SEED_TOKEN")}
                           if seed_test_env else {},
        }
        selected = set(selected_stage_ids)
        specs = tuple(spec for spec in specs if spec.stage_id in selected)
        if tuple(spec.stage_id for spec in specs) != selected_stage_ids:
            raise HarnessError(
                "verification_stage_policy_invalid",
                "Developer unit stage selection does not match the immutable verification policy.",
                run_id=run_id,
            )
        preparation_specs = resolve_verification_preparation_specs(verification_policy)
        planned_stage_ids = tuple(spec.stage_id for spec in specs)
        target_root = target_path.resolve()
        if not target_root.is_dir():
            return _profiled_preflight_failure(
                target_path=target_root,
                planned_stage_ids=planned_stage_ids,
                reason="Verification target repository does not exist or is not a directory.",
            )
        selected_test_files = ()
        if unit_file is not None:
            file = Path(unit_file)
            if (not unit_file or file.anchor or ".." in file.parts or file.as_posix() != unit_file
                    or not (target_root / file).resolve().is_relative_to(target_root)
                    or not (target_root / file).is_file()):
                raise HarnessError("qa_test_unsafe_path", f"Invalid Harness unit test path: {unit_file}", run_id=run_id)
            selected_test_files = (unit_file,)
        scripts, manifest_error = _package_scripts(target_root)
        if manifest_error:
            return _profiled_preflight_failure(
                target_path=target_root,
                planned_stage_ids=planned_stage_ids,
                reason=manifest_error,
                selected_test_files=selected_test_files,
                failure_kind="policy",
            )

        preparation_results = _run_preparations(target_root, preparation_specs)
        if preparation_results and preparation_results[-1].status != "passed":
            return _profiled_result(
                target_path=target_root,
                planned_stage_ids=planned_stage_ids,
                stage_results=[],
                preparation_results=preparation_results,
                terminal=preparation_results[-1],
                selected_test_files=selected_test_files,
            )

        prepared: list[tuple[VerificationStageSpec, Path, tuple[tuple[str, ...], ...], dict[str, str], dict[str, str]]] = []
        for spec in specs:
            first_argv = spec.argv
            if spec.stage_id == "unit" and report_unit_tests:
                if spec.result_report is None or not (spec.result_report.adapter_source or spec.result_report.adapter in ADAPTERS):
                    raise HarnessError(
                        "verification_stage_policy_invalid", "The unit stage has no supported result report.", run_id=run_id,
                    )
                first_argv = spec.result_report.run_file if unit_file else spec.result_report.run_all
            argvs = (first_argv, *spec.additional_argv)
            required_scripts = {argv[2] for argv in argvs if argv[:2] == ("npm", "run") and len(argv) > 2}
            missing_scripts = sorted(required_scripts - scripts)
            if missing_scripts:
                return _profiled_preflight_failure(
                    target_path=target_root,
                    planned_stage_ids=planned_stage_ids,
                    reason=f"package.json is missing required scripts: {missing_scripts}",
                    selected_test_files=selected_test_files,
                    failure_kind="policy",
                )
            stage_cwd = (target_root / spec.cwd).resolve()
            try:
                stage_cwd.relative_to(target_root)
            except ValueError as exc:
                raise HarnessError(
                    "verification_stage_policy_invalid",
                    f"Verification stage cwd escapes target repository: {spec.cwd}",
                    run_id=run_id,
                ) from exc
            if not stage_cwd.is_dir():
                return _profiled_preflight_failure(
                    target_path=target_root,
                    planned_stage_ids=planned_stage_ids,
                    reason=f"Verification stage cwd does not exist: {spec.cwd}",
                    selected_test_files=selected_test_files,
                    failure_kind="policy",
                )
            env = _profiled_verification_env(
                spec,
                run_id=run_id,
                database=database,
                database_name=database_name,
                extra_env=stage_extra_env.get(spec.stage_id) or None,
            )
            programs = {argv[0]: shutil.which(argv[0], path=_environment_value(env, "PATH") or "") for argv in argvs}
            missing_programs = [name for name, found in programs.items() if not found]
            if missing_programs:
                return _profiled_preflight_failure(
                    target_path=target_root,
                    planned_stage_ids=planned_stage_ids,
                    reason=f"Verification executable was not found: {missing_programs[0]}",
                    selected_test_files=selected_test_files,
                    failure_kind="environment",
                )
            prepared.append((spec, stage_cwd, argvs, programs, env))
        env_keys_by_stage = {
            spec.stage_id: _stage_env_keys(
                spec,
                run_id=run_id,
                database=database,
                extra_env=stage_extra_env.get(spec.stage_id) or {},
            )
            for spec, *_ in prepared
        }

        stage_results: list[VerificationStageResult] = []
        first_failure: VerificationStageResult | None = None
        for spec, stage_cwd, argvs, programs, env in prepared:
            if first_failure is not None and not spec.always_run:
                continue
            stage_selected_files = selected_test_files if spec.stage_id == "unit" else ()
            logical_argv = argvs[0]
            executable_argv = [programs[logical_argv[0]], *logical_argv[1:]]
            report_directory: tempfile.TemporaryDirectory[str] | None = None
            report_path: Path | None = None
            unit_evidence = spec.stage_id == "unit" and report_unit_tests
            if unit_evidence:
                local = target_root / "docs" / "sdlc-local"
                if local.resolve() != local:
                    raise HarnessError("qa_test_unsafe_path", "Unit report directory escapes the target.", run_id=run_id)
                local.mkdir(parents=True, exist_ok=True)
                report_directory = tempfile.TemporaryDirectory(prefix="sdlc-harness-unit-", dir=local)
                report_path = Path(report_directory.name) / "report.json"
                slots = {"report": "<temporary-unit-report>", "file": unit_file or ""}
                logical_argv = tuple(fill(item, slots) for item in argvs[0])
                slots["report"] = str(report_path)
                executable_argv = [programs[argvs[0][0]], *(fill(item, slots) for item in argvs[0][1:])]
            start = time.monotonic()
            try:
                command_steps = [
                    (logical_argv, executable_argv),
                    *[
                        (argv, [programs[argv[0]], *argv[1:]])
                        for argv in argvs[1:]
                    ],
                ]
                completed_steps: list[subprocess.CompletedProcess[str]] = []
                for _, step_argv in command_steps:
                    portable = (spec.stage_id == "browser_e2e" and seed_test_env
                                and any((target_root / tests.folder).rglob(f"*{tests.seed_suffix}")))
                    with (seed_spec_environment(seed_test_env) if portable else nullcontext({})) as case:
                        completed_step = run_bounded(
                            step_argv, cwd=str(stage_cwd), env={**env, **case}, timeout=spec.timeout_seconds,
                        )
                    completed_steps.append(completed_step)
                    if completed_step.returncode != 0:
                        break
                completed = completed_steps[-1]
                logical_parts: list[str] = []
                for index, (step, _) in enumerate(command_steps[: len(completed_steps)]):
                    if index:
                        logical_parts.append("&&")
                    logical_parts.extend(step)
                logical_argv = tuple(logical_parts)
            except subprocess.TimeoutExpired as exc:
                stage_result = VerificationStageResult(
                    stage_id=spec.stage_id,
                    status="failed",
                    argv=logical_argv,
                    cwd=spec.cwd,
                    timeout_seconds=spec.timeout_seconds,
                    exit_code=None,
                    duration_seconds=time.monotonic() - start,
                    stdout=_truncate_output(_decode_timeout_output(exc.stdout)),
                    stderr=_truncate_output(_decode_timeout_output(exc.stderr)),
                    reason=f"Verification stage timed out after {spec.timeout_seconds}s: {spec.stage_id}",
                    failure_kind="environment",
                    timed_out=True,
                    selected_test_files=stage_selected_files,
                )
            except OSError as exc:
                stage_result = VerificationStageResult(
                    stage_id=spec.stage_id,
                    status="failed",
                    argv=logical_argv,
                    cwd=spec.cwd,
                    timeout_seconds=spec.timeout_seconds,
                    exit_code=None,
                    duration_seconds=time.monotonic() - start,
                    stdout="",
                    stderr=_truncate_output(str(exc)),
                    reason=f"Verification stage could not start: {spec.stage_id}",
                    failure_kind="environment",
                    selected_test_files=stage_selected_files,
                )
            else:
                combined_stdout = "\n".join(
                    item.stdout for item in completed_steps if item.stdout
                )
                combined_stderr = "\n".join(
                    item.stderr for item in completed_steps if item.stderr
                )
                verified_test_files: tuple[str, ...] = ()
                unit, unit_files = UnitResults(), ()
                report_error = ""
                report_failure_kind = ""
                if unit_evidence:
                    try:
                        unit_files = convert_unit_report(spec.result_report.adapter, report_path, target_root,
                                                         source=spec.result_report.adapter_source)
                        unit = check_unit_report(unit_files, completed.returncode, unit_file=unit_file)
                        report_error = unit.load_error or ""
                        verified_test_files = tuple(unit.tests or ())
                    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
                        report_error, report_failure_kind = f"Invalid unit report: {exc}", "policy"
                stage_passed = completed.returncode == 0 and not report_error
                failure_kind = ""
                if not stage_passed:
                    failure_kind = (
                        report_failure_kind
                        if report_error and report_failure_kind
                        else _command_failure_kind(stdout=combined_stdout, stderr=combined_stderr)
                    )
                stage_result = VerificationStageResult(
                    stage_id=spec.stage_id,
                    status="passed" if stage_passed else "failed",
                    argv=logical_argv,
                    cwd=spec.cwd,
                    timeout_seconds=spec.timeout_seconds,
                    exit_code=completed.returncode,
                    duration_seconds=time.monotonic() - start,
                    stdout=_truncate_output(combined_stdout),
                    stderr=_truncate_output(combined_stderr),
                    reason=(
                        f"Verification stage completed successfully: {spec.stage_id}"
                        if stage_passed
                        else report_error
                        or f"Verification stage exited with code {completed.returncode}: {spec.stage_id}"
                    ),
                    failure_kind=failure_kind,
                    selected_test_files=stage_selected_files,
                    verified_test_files=verified_test_files,
                    unit_tests=unit.tests,
                    unit_load_error=unit.load_error,
                    unit_unresolved=unit.unresolved,
                    unit_files=unit_files,
                )
            finally:
                if report_directory is not None:
                    report_directory.cleanup()
            stage_result = replace(stage_result, env_keys=env_keys_by_stage[spec.stage_id])
            if (rerun_unit_alone and spec.stage_id == "unit" and stage_result.status != "passed"
                    and spec.result_report is not None):
                stage_result = self._rerun_unit(stage_result, target_root, verification_policy=verification_policy,
                                                run_id=run_id, database_name=database_name)
            stage_results.append(stage_result)
            if stage_result.status != "passed":
                first_failure = first_failure or stage_result

        terminal = first_failure or stage_results[-1]
        return _profiled_result(
            target_path=target_root,
            planned_stage_ids=planned_stage_ids,
            stage_results=stage_results,
            preparation_results=preparation_results,
            terminal=terminal,
            reason=(
                first_failure.reason
                if first_failure is not None
                else "All profile-owned verification stages completed successfully."
            ),
            selected_test_files=selected_test_files,
        )

def _package_scripts(target_root: Path) -> tuple[set[str], str]:
    manifest_path = target_root / "package.json"
    if not manifest_path.is_file():
        return set(), "Verification target is missing package.json."
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return set(), "Verification target package.json is not valid UTF-8 JSON."
    scripts = payload.get("scripts") if isinstance(payload, dict) else None
    if not isinstance(scripts, dict):
        return set(), "Verification target package.json has no scripts object."
    return {str(key) for key, value in scripts.items() if isinstance(value, str) and value.strip()}, ""


def _profiled_verification_env(
    spec: VerificationStageSpec | VerificationPreparationSpec,
    *,
    run_id: str | None = None,
    database: Database | None = None,
    database_name: str = _RUN_DATABASE_NAME,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    env = allowed_environment()
    env.update(dict(spec.fixed_env))
    env.update(extra_env or {})
    if run_id and isinstance(spec, VerificationStageSpec) and spec.run_scoped:
        env.update(run_scoped_env(run_id, database, database_name))
    return env


def run_database_port(run_id: str) -> int:
    return 50000 + (int(hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:8], 16) % 10000)


def run_scoped_env(run_id: str, database: Database, database_name: str = _RUN_DATABASE_NAME) -> dict[str, str]:
    """Biến môi trường trỏ tới Postgres riêng của run.

    `postgres.compose.yaml` đọc các biến tên dự án, ảnh, cổng và tài khoản. `DATABASE_URL` là tên Harness tự dùng; code
    của repo đọc địa chỉ qua các biến khai ở `database.env` trong hồ sơ. `database_name` khác tên mặc định thì địa chỉ
    trỏ tới database đó, vẫn trong cùng Postgres."""

    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    port = run_database_port(run_id)
    url = f"postgresql://{_RUN_DATABASE_USER}:{_RUN_DATABASE_PASSWORD}@127.0.0.1:{port}/{database_name}"
    return {
        "COMPOSE_PROJECT_NAME": f"sdlc_{digest[:10]}",
        "SDLC_POSTGRES_IMAGE": database.image,
        "SDLC_POSTGRES_PORT": str(port),
        "POSTGRES_USER": _RUN_DATABASE_USER,
        "POSTGRES_PASSWORD": _RUN_DATABASE_PASSWORD,
        "POSTGRES_DB": _RUN_DATABASE_NAME,
        "DATABASE_URL": url,
        **database.environment(url),
    }


def _stage_env_keys(
    spec: VerificationStageSpec,
    *,
    run_id: str | None,
    database: Database,
    extra_env: dict[str, str],
) -> dict[str, object]:
    """Record fixed environment values and the names of inherited, run-scoped and seed keys."""

    return {
        "inherited": sorted(allowed_environment()),
        "fixed": dict(spec.fixed_env),
        "run_scoped": (
            sorted(run_scoped_env(run_id, database)) if run_id and spec.run_scoped else []
        ),
        "harness": sorted(extra_env),
        "harness_constants": {},
    }


def _environment_value(env: dict[str, str], key: str) -> str:
    expected = key.casefold()
    return next((value for name, value in env.items() if name.casefold() == expected), "")


def _profiled_preflight_failure(
    *,
    target_path: Path,
    planned_stage_ids: tuple[str, ...],
    reason: str,
    selected_test_files: tuple[str, ...] = (),
    failure_kind: str = "environment",
) -> VerificationResult:
    return VerificationResult(
        status="failed",
        command="",
        cwd=str(target_path),
        exit_code=None,
        duration_seconds=0.0,
        stdout="",
        stderr="",
        reason=reason,
        failure_kind=failure_kind,
        planned_stage_ids=planned_stage_ids,
        selected_test_files=selected_test_files,
    )


def _profiled_result(
    *,
    target_path: Path,
    planned_stage_ids: tuple[str, ...],
    stage_results: list[VerificationStageResult],
    preparation_results: list[VerificationStageResult] | None = None,
    terminal: VerificationStageResult,
    reason: str | None = None,
    selected_test_files: tuple[str, ...] = (),
) -> VerificationResult:
    return VerificationResult(
        status=terminal.status,
        command="",
        cwd=str(target_path),
        exit_code=terminal.exit_code,
        duration_seconds=sum(
            item.duration_seconds for item in [*(preparation_results or []), *stage_results]
        ),
        stdout=terminal.stdout,
        stderr=terminal.stderr,
        reason=reason or terminal.reason,
        failure_kind=terminal.failure_kind,
        timed_out=terminal.timed_out,
        planned_stage_ids=planned_stage_ids,
        executed_stage_ids=tuple(item.stage_id for item in stage_results),
        stage_results=tuple(stage_results),
        preparation_results=tuple(preparation_results or []),
        selected_test_files=selected_test_files,
        verified_test_files=tuple(
            path
            for item in stage_results
            for path in item.verified_test_files
        ),
    )


def _run_preparations(
    target_root: Path, specs: tuple[VerificationPreparationSpec, ...]
) -> list[VerificationStageResult]:
    results = []
    for spec in specs:
        result = _run_profiled_preparation(target_root=target_root, spec=spec)
        if result is not None:
            results.append(result)
            if result.status != "passed":
                break
    return results


def _run_profiled_preparation(
    *,
    target_root: Path,
    spec: VerificationPreparationSpec | None,
) -> VerificationStageResult | None:
    """Chạy một preparation theo fingerprint và trả evidence tách biệt."""

    if spec is None:
        return None
    trigger_path = (target_root / spec.trigger_path).resolve()
    try:
        trigger_path.relative_to(target_root)
    except ValueError:
        return _preparation_failure(spec, reason="Verification preparation trigger escapes target repository.")
    if not trigger_path.is_file():
        return None

    fingerprint = _preparation_fingerprint(target_root=target_root, spec=spec)
    if not fingerprint:
        return _preparation_failure(spec, reason="Verification preparation fingerprint could not be computed.")
    marker_path = (target_root / spec.success_marker_path).resolve()
    try:
        marker_path.relative_to(target_root)
    except ValueError:
        return _preparation_failure(spec, reason="Verification preparation marker escapes target repository.")
    if _preparation_marker_matches(marker_path, fingerprint=fingerprint):
        return VerificationStageResult(
            stage_id=spec.preparation_id,
            status="passed",
            argv=spec.argv,
            cwd=spec.cwd,
            timeout_seconds=spec.timeout_seconds,
            exit_code=0,
            duration_seconds=0.0,
            stdout="",
            stderr="",
            reason="Verification preparation already completed for the current inputs.",
        )

    stage_cwd = (target_root / spec.cwd).resolve()
    try:
        stage_cwd.relative_to(target_root)
    except ValueError:
        return _preparation_failure(spec, reason="Verification preparation cwd escapes target repository.")
    if not stage_cwd.is_dir():
        return _preparation_failure(spec, reason=f"Verification preparation cwd does not exist: {spec.cwd}")
    env = _profiled_verification_env(spec)
    executable = shutil.which(spec.argv[0], path=_environment_value(env, "PATH") or "")
    if not executable:
        return _preparation_failure(
            spec,
            reason=f"Verification preparation executable was not found: {spec.argv[0]}",
        )

    started = time.monotonic()
    try:
        completed = run_bounded(
            [executable, *spec.argv[1:]],
            cwd=str(stage_cwd),
            env=env,
            timeout=spec.timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        return VerificationStageResult(
            stage_id=spec.preparation_id,
            status="failed",
            argv=spec.argv,
            cwd=spec.cwd,
            timeout_seconds=spec.timeout_seconds,
            exit_code=None,
            duration_seconds=time.monotonic() - started,
            stdout=_truncate_output(_decode_timeout_output(exc.stdout)),
            stderr=_truncate_output(_decode_timeout_output(exc.stderr)),
            reason=f"Verification preparation timed out after {spec.timeout_seconds}s.",
            failure_kind="environment",
            timed_out=True,
        )
    except OSError as exc:
        return VerificationStageResult(
            stage_id=spec.preparation_id,
            status="failed",
            argv=spec.argv,
            cwd=spec.cwd,
            timeout_seconds=spec.timeout_seconds,
            exit_code=None,
            duration_seconds=time.monotonic() - started,
            stdout="",
            stderr=_truncate_output(str(exc)),
            reason="Verification preparation could not start.",
            failure_kind="environment",
        )

    stdout = _truncate_output(completed.stdout)
    stderr = _truncate_output(completed.stderr)
    if completed.returncode != 0:
        return VerificationStageResult(
            stage_id=spec.preparation_id,
            status="failed",
            argv=spec.argv,
            cwd=spec.cwd,
            timeout_seconds=spec.timeout_seconds,
            exit_code=completed.returncode,
            duration_seconds=time.monotonic() - started,
            stdout=stdout,
            stderr=stderr,
            reason=f"Verification preparation exited with code {completed.returncode}.",
            failure_kind=_dependency_setup_failure_kind(stdout=stdout, stderr=stderr),
        )
    try:
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(
            json.dumps({"fingerprint": fingerprint}, ensure_ascii=True, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        return _preparation_failure(
            spec,
            reason="Verification preparation succeeded but its success marker could not be written.",
            stderr=str(exc),
        )
    return VerificationStageResult(
        stage_id=spec.preparation_id,
        status="passed",
        argv=spec.argv,
        cwd=spec.cwd,
        timeout_seconds=spec.timeout_seconds,
        exit_code=0,
        duration_seconds=time.monotonic() - started,
        stdout=stdout,
        stderr=stderr,
        reason="Verification preparation completed successfully.",
    )


def _preparation_failure(
    spec: VerificationPreparationSpec,
    *,
    reason: str,
    stderr: str = "",
) -> VerificationStageResult:
    return VerificationStageResult(
        stage_id=spec.preparation_id,
        status="failed",
        argv=spec.argv,
        cwd=spec.cwd,
        timeout_seconds=spec.timeout_seconds,
        exit_code=None,
        duration_seconds=0.0,
        stdout="",
        stderr=_truncate_output(stderr),
        reason=reason,
        failure_kind="environment",
    )


def _preparation_fingerprint(*, target_root: Path, spec: VerificationPreparationSpec) -> str:
    digest = hashlib.sha256()
    for relative_path in spec.fingerprint_paths:
        path = (target_root / relative_path).resolve()
        try:
            path.relative_to(target_root)
            payload = path.read_bytes()
        except (OSError, ValueError):
            return ""
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(payload)
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def _preparation_marker_matches(path: Path, *, fingerprint: str) -> bool:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(payload, dict) and payload.get("fingerprint") == fingerprint


def _command_failure_kind(*, stdout: str, stderr: str) -> str:
    combined = f"{stdout}\n{stderr}".casefold()
    environment_markers = (
        "is not recognized as an internal or external command",
        "command not found",
        "could not determine executable to run",
        # Busy ports and an unreachable database are machine state, not code defects.
        "eaddrinuse",
        "address already in use",
        "port is already allocated",
        "is already used, make sure that nothing is running on the port",
        "can't reach database server",
        # Database credentials come from the run-scoped env, never from target code.
        "authentication failed against database server",
    )
    return "environment" if any(marker in combined for marker in environment_markers) else "implementation"


def _dependency_setup_failure_kind(*, stdout: str, stderr: str) -> str:
    combined = f"{stdout}\n{stderr}".casefold()
    environment_markers = (
        "enotfound",
        "eai_again",
        "econnreset",
        "etimedout",
        "unable to get local issuer certificate",
        "network request to",
        "proxy",
    )
    if any(marker in combined for marker in environment_markers):
        return "environment"
    return _command_failure_kind(stdout=stdout, stderr=stderr)


def _truncate_output(value: str) -> str:
    if len(value) <= MAX_OUTPUT_CHARS:
        return value
    return value[:MAX_OUTPUT_CHARS].rstrip() + "\n... truncated ..."


def _decode_timeout_output(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)
