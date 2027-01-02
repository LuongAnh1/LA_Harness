"""Thư mục chỉ mục `.codegraph/` không được làm worktree của run bẩn, kể cả khi repo không có dòng nào về nó."""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

from sdlc_harness.repo_context import hide_index

WRITTEN_BY_CODEGRAPH = "*\n!.gitignore\n"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args], cwd=root,
                          check=True, capture_output=True, text=True).stdout


@pytest.mark.parametrize("ignored, tracked, kept", [("", False, False), (".codegraph/\n", False, True), ("", True, True)],
                         ids=["repo-says-nothing", "repo-ignores-it", "repo-tracks-it"])
def test_the_code_index_leaves_the_worktree_clean(tmp_path, ignored, tracked, kept):
    _git(tmp_path, "init", "--quiet")
    index = tmp_path / ".codegraph"
    index.mkdir()
    (tmp_path / ".gitignore").write_text(ignored, encoding="utf-8", newline="\n")
    (index / ".gitignore").write_text(WRITTEN_BY_CODEGRAPH, encoding="utf-8", newline="\n")
    (index / "codegraph.db").write_text("x", encoding="utf-8")
    _git(tmp_path, "add", ".gitignore", *([".codegraph/.gitignore"] if tracked else []))
    _git(tmp_path, "commit", "--quiet", "-m", "target")

    for _ in range(2):  # mỗi lần run đi tiếp đều gọi lại
        hide_index(tmp_path)
        assert _git(tmp_path, "status", "--porcelain", "--untracked-files=all") == ""
    assert ((index / ".gitignore").read_text(encoding="utf-8") == WRITTEN_BY_CODEGRAPH) is kept
