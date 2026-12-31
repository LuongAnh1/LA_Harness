"""Đọc kho hồ sơ repo và các lần nhận diện repo cho trang ops. Không ghi gì.

    `profile_catalog`   các repo đã có hồ sơ được duyệt, và các lần nhận diện
    `onboarding`        một lần nhận diện, kèm kết quả đang có khi hồ sơ còn đang được chạy thử"""

from __future__ import annotations

import json
from pathlib import Path

from ..core.config import Settings
from ..core.errors import HarnessError
from ..workflows.prompt_store import _read_index
from ..workflows.repo_profile.onboard import RECORD
from ..workflows.repo_profile.store import store_folder
from .hoc_read import _lock_held, _path


def _record(run: Path) -> dict[str, object]:
    record = json.loads((run / RECORD).read_bytes())
    # Lệnh nhận diện giữ khóa suốt lúc chạy. Sổ ghi "running" mà khóa đã nhả nghĩa là tiến trình đã tắt giữa chừng.
    if record["status"] == "running" and not _lock_held(run.parent.parent / "locks" / f"run-{run.name}.lock"):
        record["status"] = "interrupted"
    record["repo_name"] = Path(record.pop("repo")).name
    return record


def profile_catalog(settings: Settings) -> dict[str, object]:
    root = store_folder(settings)
    repos = [_read_index(path.parent) for path in sorted(root.glob("*/index.json"))]
    records = [_record(path.parent) for path in (settings.runtime_root / "runs").glob(f"onboard_*/{RECORD}")]
    keys = ("run_id", "status", "step", "repo_name", "base_branch", "commit", "created_at", "stored_version")
    return {"repos": [{"address": index["address"], "active": index["active"],
                       "versions": [{key: value for key, value in row.items() if key != "files"} for row in index["versions"]]}
                      for index in repos],
            "onboardings": [{key: record.get(key) for key in keys} | {"questions": len(record["questions"])}
                            for record in sorted(records, key=lambda record: record["created_at"], reverse=True)]}


def onboarding(settings: Settings, run_id: str) -> dict[str, object]:
    run = _path(settings.runtime_root, f"runs/{run_id}")
    if not (run / RECORD).is_file():
        raise HarnessError("run_not_found", "Onboarding not found.", run_id=run_id)
    record = _record(run)
    if record["status"] == "running" and record["step"] == "check":
        report = _path(settings.runtime_root, f"runs/{record['check_id']}") / "report.json"
        record["trial"] = json.loads(report.read_bytes())["rows"] if report.is_file() else []
    return record
