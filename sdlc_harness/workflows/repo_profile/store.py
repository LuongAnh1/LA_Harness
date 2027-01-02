"""Kho hồ sơ repo đã được chủ dự án duyệt, và cách run mới lấy hồ sơ từ đó.

Kho nằm cạnh cấu hình runtime, cùng kiểu với kho prompt. Repo đích không bị thêm file nào.

    repo-profiles/<tên repo>-<mã>/index.json     các phiên bản, bản cuối là bản đang dùng
    repo-profiles/<tên repo>-<mã>/v1/            profile.json, bộ đổi báo cáo (.py), report.json

`save_profile` thêm một phiên bản. `snapshot_for_new_run` chọn hồ sơ cho run mới:

    1. Repo có hồ sơ trong kho: ghim bản cuối. File cấu hình của repo đã đổi thì chạy thử lại trước, không gọi agent
    2. Repo chưa có, nhưng có `.sdlc/target-profile.json`: dùng hồ sơ có sẵn của Harness, như trước đây
    3. Không có cả hai: báo `repo_profile_missing`

Run đã tạo giữ nguyên bản nó ghim, dù kho có bản mới."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import re

from ...core.config import Settings
from ...core.errors import HarnessError
from ...profiles import TARGET_PROFILE_MANIFEST_PATH, RepoProfile, build_profile_snapshot
from ...profiles.repo_profile import load_repo_profile
from ...profiles.snapshot import ProfileSnapshotV1
from ...storage.locks import RuntimeActionLock
from ...storage.runtime import utc_now_iso
from ...workspaces.manager import _normalized_remote
from ..prompt_store import _read_index, _write_index
from .check import _FAILURES, _git, check_repo_profile
from .compare import guarded


def store_folder(settings: Settings) -> Path:
    return settings.runtime_config_path.parent / "repo-profiles"


def _repo_folder(settings: Settings, address: str) -> Path:
    """Thư mục của một repo trong kho. `address` là remote của nó, hoặc đường dẫn nếu repo không có remote."""

    address = _normalized_remote(address)
    name = re.sub(r"[^a-z0-9]+", "-", address.rsplit("/", 1)[-1]).strip("-") or "repo"
    return store_folder(settings) / f"{name}-{sha256(address.encode('utf-8')).hexdigest()[:8]}"


def config_files(profile: RepoProfile, repo: Path, commit: str) -> dict[str, str]:
    """Mã nội dung (Git blob) của các file mà hồ sơ dựa vào. Bảng này đổi nghĩa là hồ sơ có thể không còn đúng."""

    rows = (row.split("\t", 1) for row in _git(repo, "ls-tree", "-r", "-z", "--full-tree", commit).split("\0") if row)
    blobs = {path: mode.split()[2] for mode, path in rows}
    used = {path for _, paths in profile.evidence for path in paths}
    used |= {path for item in (profile.install, profile.generate) if item for path in (item.trigger, *item.inputs)}
    # Script và lệnh khai trong package.json quyết định mọi thứ, nên lấy cả file cấu hình nằm trong vùng sửa.
    return {path: blobs[path] for path in guarded(blobs, used, ())}


def save_profile(settings: Settings, *, address: str, repo: Path, profile: RepoProfile, report: Mapping[str, object],
                 approved_by: str, onboarding: str) -> dict[str, object]:
    """Lưu một phiên bản mới; từ lúc này run mới của repo dùng nó."""

    folder = _repo_folder(settings, address)
    files = config_files(profile, repo, str(report["commit"]))
    with RuntimeActionLock(folder.parent / ".lock", run_id=None):
        index = _read_index(folder)
        version = max((row["version"] for row in index["versions"]), default=0) + 1
        while (folder / f"v{version}").exists():  # một lần lưu trước bị ngắt trước khi ghi index.json
            version += 1
        target = folder / f"v{version}"
        target.mkdir(parents=True)
        value = profile.to_dict()
        if source := (value.get("unit") or {}).pop("adapter_source", None):
            (target / value["unit"]["adapter"]).write_text(source, encoding="utf-8", newline="\n")
        for name, data in (("profile.json", value), ("report.json", dict(report))):
            (target / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
        row = {"version": version, "profile_id": profile.project.profile_id, "digest": profile.digest,
               "commit": report["commit"], "can_run": report["can_run"], "missing_for_run": report["missing_for_run"],
               "test_first": report["test_first"], "files": files, "onboarding": onboarding, "approved_by": approved_by,
               "created_at": utc_now_iso()}
        index["address"] = address
        index["versions"].append(row)
        index["active"] = version
        _write_index(folder, index)
        return row


def stored_profile(settings: Settings, address: str) -> tuple[dict[str, object], RepoProfile] | None:
    """Bản đang dùng của một repo; None khi kho chưa có. File trong kho bị sửa tay thì báo lỗi."""

    folder = _repo_folder(settings, address)
    index = _read_index(folder)
    if index["active"] is None:
        return None
    row = next(row for row in index["versions"] if row["version"] == index["active"])
    profile = load_repo_profile(folder / f"v{row['version']}" / "profile.json")
    if profile.digest != row["digest"]:
        raise HarnessError("repo_profile_invalid", f"The stored repo profile was changed by hand: {folder.name}/v{row['version']}")
    return row, profile


def snapshot_for_new_run(settings: Settings) -> ProfileSnapshotV1:
    """Hồ sơ mà run mới ghim. Có thể mất vài phút khi file cấu hình của repo đã đổi và phải chạy thử lại."""

    repo, branch = settings.target_repo_path, f"origin/{settings.target_base_branch}"
    identity = {"project_profile_id": settings.project_profile_id, "target_remote": settings.target_repo_remote,
                "target_base_branch": settings.target_base_branch}
    stored = stored_profile(settings, settings.target_repo_remote)
    if stored is None:
        if _lacks_manifest(repo, branch):
            raise HarnessError("repo_profile_missing", f"No approved repo profile for {settings.target_repo_remote}, and {branch} "
                               f"has no {TARGET_PROFILE_MANIFEST_PATH}. Run onboard-repo and approve its profile first.")
        return build_profile_snapshot(**identity)

    row, profile = stored
    snapshot = build_profile_snapshot(**identity, stored=(row["version"], profile), test_first=row["test_first"])
    try:
        _git(repo, "fetch", "--quiet", "origin")
        commit = _git(repo, "rev-parse", "--verify", f"{branch}^{{commit}}").strip()
        files = config_files(profile, repo, commit)
    except _FAILURES as exc:
        raise HarnessError("workspace_fetch_failed", f"Could not read {branch} of {repo}: {exc}") from exc
    if files == row["files"] and profile.unit.folders:  # hồ sơ duyệt trước khi có mục này thì phải xét lại
        return snapshot
    report = check_repo_profile(settings, repo=repo, profile=profile, ref=commit)
    if not report["ok"]:
        failed = "; ".join(f"{item['function']}: {item['check']}" for item in report["rows"] if item["status"] == "failed")
        raise HarnessError("repo_profile_stale", f"Profile v{row['version']} no longer fits the repo or this Harness "
                           f"({failed}). Run onboard-repo again. Report: {report['report']}")
    _record_proof(settings, row, files, report)
    return replace(snapshot, test_first=report["test_first"])


def _record_proof(settings: Settings, row: dict[str, object], files: dict[str, str], report: Mapping[str, object]) -> None:
    """Hồ sơ vẫn đúng với cấu hình mới của repo: ghi lại, để run sau không phải thử lần nữa."""

    folder = _repo_folder(settings, settings.target_repo_remote)
    with RuntimeActionLock(folder.parent / ".lock", run_id=None):
        index = _read_index(folder)
        for item in index["versions"]:
            if item["version"] == row["version"]:
                item.update(files=files, commit=report["commit"], test_first=report["test_first"])
        _write_index(folder, index)
        (folder / f"v{row['version']}" / "report.json").write_text(
            json.dumps(dict(report), ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _lacks_manifest(repo: Path, branch: str) -> bool:
    """True khi đọc được nhánh gốc và nó không có manifest. Không đọc được thì để bước tạo worktree báo lỗi của nó."""

    try:
        tree = _git(repo, "ls-tree", "--name-only", "--full-tree", branch, "--", TARGET_PROFILE_MANIFEST_PATH)
    except _FAILURES:
        return False
    return not tree.strip()


def settings_for_snapshot(settings: Settings, snapshot: ProfileSnapshotV1) -> Settings:
    """Tắt những bước mà repo của run không dùng được, dù cấu hình chung đang bật."""

    accounts = snapshot.resolve_repo_profile().database.sample_accounts
    return replace(settings, hoc_test_first=settings.hoc_test_first and snapshot.test_first,
                   acceptance_lane=settings.acceptance_lane and bool(accounts))
