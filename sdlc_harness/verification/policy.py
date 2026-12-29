"""Đưa hồ sơ repo đã ghim của run tới các bước kiểm chứng.

Thứ tự stage và lệnh của từng stage đều lấy từ hồ sơ này, không lấy từ output của LLM.

    `verification_policy_for_state` → `verification_stage_policy_from_snapshot` → `VerificationStagePolicy`"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.errors import HarnessError
from ..profiles.repo_profile import RepoProfile
from ..profiles.snapshot import FULLSTACK_VERIFICATION_POLICY_VERSION, ProfileSnapshotV1, read_profile_snapshot


@dataclass(frozen=True)
class VerificationStagePolicy:
    """Hồ sơ mà mọi bước kiểm chứng của run phải dùng."""

    profile: RepoProfile

    @property
    def stage_ids(self) -> tuple[str, ...]:
        return self.profile.stage_ids


def verification_policy_for_state(
    state: dict[str, object],
    *,
    run_id: str,
) -> VerificationStagePolicy:
    """Resolve executable stage identity chỉ từ run snapshot bất biến."""

    snapshot = read_profile_snapshot(state, run_id=run_id)
    if snapshot is None:
        raise HarnessError(
            "legacy_execution_profile_retired",
            "Phase 4 verification requires an immutable project profile snapshot.",
            run_id=run_id,
        )
    return verification_stage_policy_from_snapshot(snapshot, run_id=run_id)


def verification_stage_policy_from_snapshot(
    snapshot: ProfileSnapshotV1,
    *,
    run_id: str | None = None,
) -> VerificationStagePolicy:
    """Chỉ nhận snapshot đã gắn workspace và còn dùng bộ stage hiện hành."""

    if not snapshot.is_workspace_bound:
        raise HarnessError(
            "profile_snapshot_mismatch",
            "Phase 3 verification planning requires a workspace-bound profile snapshot.",
            run_id=run_id,
        )
    if snapshot.verification_policy_version != FULLSTACK_VERIFICATION_POLICY_VERSION:
        raise HarnessError(
            "verification_stage_policy_invalid",
            f"Verification policy is retired: {snapshot.verification_policy_version}",
            run_id=run_id,
        )
    return VerificationStagePolicy(snapshot.resolve_repo_profile(run_id=run_id))
