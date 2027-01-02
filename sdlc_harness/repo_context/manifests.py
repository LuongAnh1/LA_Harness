"""Đọc package.json và các dependency của từng gói trong worktree đích.

Plan, bộ phân giải import và các lượt thực thi dùng danh sách này để nhận diện package."""

from __future__ import annotations

import json
import os
from pathlib import Path

SKIPPED_PARTS = frozenset({"node_modules", "generated", "dist", "build", "coverage", ".codegraph"})


def package_workspaces(root: Path) -> list[dict[str, object]]:
    """Mọi thư mục có package.json, gói gốc đứng đầu. Repo đặt gói con ở đâu cũng được, không riêng `apps/` và `packages/`."""

    manifests = []
    for folder, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name not in SKIPPED_PARTS and not name.startswith(".")]
        if "package.json" in files:
            manifests.append(Path(folder) / "package.json")
    result = []
    for path in sorted(manifests, key=lambda item: (item.parent != root, item.relative_to(root).as_posix())):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        result.append(
            {
                "manifest": path.relative_to(root).as_posix(),
                "name": str(payload.get("name") or ""),
                "version": str(payload.get("version") or ""),
                "dependencies": sorted(dict(payload.get("dependencies") or {})),
                "dev_dependencies": sorted(dict(payload.get("devDependencies") or {})),
            }
        )
    return result
