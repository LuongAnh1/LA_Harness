"""Đổi hồ sơ repo của run thành các bước chuẩn bị và bước kiểm chứng mà bộ chạy thực hiện.

Hồ sơ cho lệnh, thư mục, biến riêng và thời hạn. Tên bước, thứ tự, bước nào luôn chạy, và cách bật tắt Postgres
(`postgres.compose.yaml`) là của Harness, giống nhau cho mọi repo.

    `resolve_verification_stage_specs` → `VerificationStageSpec` theo thứ tự `RepoProfile.stage_ids`
    `resolve_verification_preparation_specs` → `VerificationPreparationSpec` cho cài đặt và sinh mã
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

from ..profiles.repo_profile import Command, Preparation, UnitTests
from .policy import VerificationStagePolicy


_POSTGRES = ("docker", "compose", "-f", str(Path(__file__).with_name("postgres.compose.yaml")))
_POSTGRES_UP = Command(run=(*_POSTGRES, "up", "-d", "--wait", "postgres"), timeout=300)
_POSTGRES_DOWN = Command(run=(*_POSTGRES, "down", "--volumes", "--remove-orphans"), timeout=180)
PROFILED_ENV_ALLOWLIST = (
    "PATH",
    "PATHEXT",
    "SystemRoot",
    "SYSTEMROOT",
    "ComSpec",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "ProgramFiles",  # Playwright tìm Chrome cài sẵn ở đây khi cấu hình của repo ghi channel "chrome"
    "ProgramFiles(x86)",
)
PROFILED_FIXED_ENV = (
    ("CI", "1"),
    ("NO_COLOR", "1"),
    ("FORCE_COLOR", "0"),
)


def allowed_environment() -> dict[str, str]:
    """Các biến của máy mà lệnh của repo được thấy. Khóa API và cấu hình của Harness không nằm trong này."""

    allowed = {key.casefold() for key in PROFILED_ENV_ALLOWLIST}
    return {key: value for key, value in os.environ.items() if key.casefold() in allowed}


@dataclass(frozen=True)
class VerificationStageSpec:
    """Cấu hình thực thi bất biến của một stage."""

    stage_id: str
    argv: tuple[str, ...]
    cwd: str
    fixed_env: tuple[tuple[str, str], ...]
    timeout_seconds: int
    additional_argv: tuple[tuple[str, ...], ...] = ()
    run_scoped: bool = False  # sees the run's database
    always_run: bool = False
    result_report: UnitTests | None = None


@dataclass(frozen=True)
class VerificationPreparationSpec:
    """Bước chuẩn bị cố định, tách khỏi ordered stage contract của plan."""

    preparation_id: str
    argv: tuple[str, ...]
    cwd: str
    fixed_env: tuple[tuple[str, str], ...]
    timeout_seconds: int
    trigger_path: str
    fingerprint_paths: tuple[str, ...]
    success_marker_path: str


def _command_fields(command: Command) -> dict[str, object]:
    return {"argv": command.run, "cwd": command.cwd, "fixed_env": (*PROFILED_FIXED_ENV, *command.env),
            "timeout_seconds": command.timeout}


def resolve_verification_preparation_specs(policy: VerificationStagePolicy) -> tuple[VerificationPreparationSpec, ...]:
    """Cài đặt, rồi sinh mã nếu repo có."""

    def spec(preparation_id: str, preparation: Preparation) -> VerificationPreparationSpec:
        return VerificationPreparationSpec(
            preparation_id=preparation_id,
            **_command_fields(preparation.command),
            trigger_path=preparation.trigger,
            fingerprint_paths=preparation.inputs,
            success_marker_path=f"node_modules/.sdlc-harness-{preparation_id.replace('_', '-')}.json",
        )

    profile = policy.profile
    generated = (spec("generated_source_setup", profile.generate),) if profile.generate else ()
    return (spec("dependency_setup", profile.install), *generated)


def resolve_verification_stage_specs(policy: VerificationStagePolicy) -> tuple[VerificationStageSpec, ...]:
    """Mọi stage của run, đúng thứ tự `policy.stage_ids`. Việc nào hồ sơ khai là không có thì không có stage."""

    def spec(stage_id: str, command: Command, **options: object) -> VerificationStageSpec:
        return VerificationStageSpec(stage_id=stage_id, **_command_fields(command), **options)

    profile, database = policy.profile, policy.profile.database
    stages = []
    if database:
        stages += [
            spec("database_ready", _POSTGRES_UP, run_scoped=True),
            # The seed runs twice: a second run on seeded data must also pass.
            spec("migrate_and_seed", database.migrate, run_scoped=True,
                 additional_argv=(database.seed, database.seed) if database.seed else ()),
        ]
    if profile.static_check:
        stages.append(spec("typecheck", profile.static_check))
    if profile.unit:
        stages.append(spec("unit", profile.unit.command, result_report=profile.unit, run_scoped=profile.unit.needs_database))
    stages += [spec(check.check_id, check.command, run_scoped=check.needs_database) for check in profile.checks]
    if profile.browser_tests:
        stages.append(spec("browser_e2e", profile.browser_tests.command, run_scoped=database is not None))
    if database:
        stages.append(spec("cleanup", _POSTGRES_DOWN, run_scoped=True, always_run=True))
    return tuple(stages)
