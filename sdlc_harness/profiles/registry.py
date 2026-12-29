"""Khai báo profile ngôn ngữ và nạp các hồ sơ repo có sẵn trong Harness.

Hồ sơ có sẵn là file JSON cùng thư mục, viết theo hợp đồng ở `repo_profile.py`. Run ghim cả hồ sơ, nên sửa file này
chỉ đổi run tạo sau đó."""

from __future__ import annotations

import json
from pathlib import Path

from .model import LanguageProfile, ProfileRegistry, ProjectProfile
from .repo_profile import RepoProfile


_TYPESCRIPT = LanguageProfile(
    profile_id="typescript_v1",
    schema_version="language_profile_v1",
    source_suffixes=(".ts", ".tsx"),
    test_suffixes=(".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx"),
    prompt_directive_id="typescript_prompt_v1",
    symbol_extractor_id="typescript_compiler_ast_v1",
    diagnostic_classifier_id="typescript_diagnostics_v1",
)

# The app recipe calls Vite directly: Conduit's own `build` and `preview` scripts pin dist/ and port 4173.
_REPO_PROFILES = tuple(
    RepoProfile.from_dict(json.loads(Path(__file__).with_name(name).read_text(encoding="utf-8")))
    for name in ("typescript_fullstack_v1.json",)
)

_REGISTRY = ProfileRegistry(
    language_profiles=(_TYPESCRIPT,),
    project_profiles=tuple(profile.project for profile in _REPO_PROFILES),
)


def get_language_profile(profile_id: str) -> LanguageProfile:
    """Resolve one built-in language profile or fail closed."""

    return _REGISTRY.language(profile_id)


def get_project_profile(profile_id: str) -> ProjectProfile:
    """Resolve one built-in project profile or fail closed."""

    return _REGISTRY.project(profile_id)


def get_repo_profile(profile_id: str) -> RepoProfile:
    """Resolve one built-in repo profile or fail closed."""

    project = _REGISTRY.project(profile_id)
    return next(profile for profile in _REPO_PROFILES if profile.project is project)


def list_project_profile_ids() -> tuple[str, ...]:
    """List supported project profile IDs in deterministic registry order."""

    return _REGISTRY.project_ids()
