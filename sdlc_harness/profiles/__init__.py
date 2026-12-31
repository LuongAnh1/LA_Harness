"""Cung cấp profile dự án, manifest của target và snapshot đã ghim cho run.

`model.py` định nghĩa các kiểu profile ngôn ngữ, thành phần và dự án.
`repo_profile.py` là hợp đồng chức năng và hồ sơ repo: repo chạy từng chức năng Harness cần bằng lệnh nào.
`registry.py` khai báo ngôn ngữ, nạp và tra cứu các hồ sơ repo có sẵn.
`manifest.py` đọc và kiểm manifest mà repository đích công bố.
`snapshot.py` ghim profile vào state và cung cấp thông tin profile khi đọc trạng thái."""

from .model import ComponentProfile, LanguageProfile, ProfileRegistry, ProjectProfile
from .manifest import (
    TARGET_PROFILE_MANIFEST_PATH,
    ResolvedTargetManifest,
    TargetProfileManifestV1,
    load_and_validate_target_manifest,
    resolve_component_roots,
)
from .registry import get_language_profile, get_project_profile, get_repo_profile, list_project_profile_ids
from .repo_profile import RepoProfile
from .snapshot import (
    PROFILE_SNAPSHOT_STATE_KEY,
    PROFILE_SNAPSHOT_VERSION,
    ProfileSnapshotV1,
    build_profile_snapshot,
    profile_status_metadata,
    read_profile_snapshot,
)

__all__ = [
    "ComponentProfile",
    "LanguageProfile",
    "ProfileRegistry",
    "ProjectProfile",
    "RepoProfile",
    "ResolvedTargetManifest",
    "TargetProfileManifestV1",
    "TARGET_PROFILE_MANIFEST_PATH",
    "PROFILE_SNAPSHOT_STATE_KEY",
    "PROFILE_SNAPSHOT_VERSION",
    "ProfileSnapshotV1",
    "build_profile_snapshot",
    "get_language_profile",
    "get_project_profile",
    "get_repo_profile",
    "list_project_profile_ids",
    "load_and_validate_target_manifest",
    "profile_status_metadata",
    "read_profile_snapshot",
    "resolve_component_roots",
]
