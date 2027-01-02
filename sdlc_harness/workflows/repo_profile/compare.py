"""Đối chiếu hồ sơ với file trong repo, không chạy lệnh nào.

`scan` liệt kê những gì repo có, để agent viết hồ sơ khỏi phải dò. `guarded` tính file nào phải cấm sửa.

`compare` trả về danh sách lỗi, rỗng là khớp. Nó kiểm năm điều:

    1. Việc nào cũng được khai: có lệnh kèm file làm bằng chứng, hoặc nói rõ là không cần hay còn thiếu
    2. Khai "không cần" thì repo không được có dấu hiệu ngược lại, ví dụ có `schema.prisma` mà bảo không có database
    3. File, thư mục và script mà hồ sơ nhắc tới đều có thật
    4. File cấu hình quyết định kết quả kiểm nằm trong danh sách cấm sửa, để agent viết code không nới được bước kiểm
    5. Các mục ăn khớp với nhau: trang web nằm ở đúng cổng mà test trình duyệt mở, thư mục schema có cả file sinh ra mã
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
import json
from pathlib import Path, PurePosixPath
import re

from ...profiles import RepoProfile
from ...profiles.repo_profile import FUNCTIONS

# Dấu hiệu cho thấy repo có một việc. Mỗi dòng đem so có dạng "file:…", "dependency:…" hoặc "script:…".
# `checks` không có dấu hiệu chung nào, nên chỉ chủ dự án đọc lý do.
_SIGNS = {
    "install": r"file:(.*/)?(package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml)",
    "generate": r"file:.*\.prisma|script:(.*\W)?(generate|codegen)(\W.*)?",
    "static_check": r"file:(.*/)?tsconfig[^/]*\.json",
    "unit": r"file:.*\.test\.[cm]?[jt]sx?|dependency:(vitest|jest|mocha|ava)",
    "database": r"file:.*\.prisma|dependency:(pg|postgres|prisma|@prisma/client|drizzle-orm|typeorm|knex|sequelize|mysql2?"
                r"|mongodb|mongoose|sqlite3|better-sqlite3)",
    "database.seed": r"file:(.*/)?seeds?(\.[^/]+|/.*)|script:(.*\W)?seed(\W.*)?",
    "app": r"script:(dev|start|serve|preview)(:.*)?",
    "browser_tests": r"file:(.*/)?playwright\.config\.[^/]+|dependency:(@playwright/test|playwright|cypress)",
}
# File khai báo gói, lockfile, cấu hình kiểu, build, test, Compose và CI.
_GUARDED = re.compile(
    r"(.*/)?(package\.json|package-lock\.json|npm-shrinkwrap\.json|tsconfig[^/]*\.json|[^/]+\.config\.[cm]?[jt]s"
    r"|(docker-)?compose[^/]*\.ya?ml)|\.github/.*"
)


def _packages(root: Path, tracked: Collection[str]) -> dict[str, dict]:
    return {path: json.loads((root / path).read_text(encoding="utf-8")) for path in tracked
            if PurePosixPath(path).name == "package.json"}


def _found_signs(name: str, packages: dict[str, dict], tracked: Collection[str]) -> list[str]:
    """Các dấu hiệu cho thấy repo có việc `name`."""

    signs = [*(f"file:{path}" for path in tracked),
             *(f"dependency:{name}" for package in packages.values() for group in ("dependencies", "devDependencies")
               for name in package.get(group) or {}),
             *(f"script:{name}" for package in packages.values() for name in package.get("scripts") or {})]
    return sorted({sign for sign in signs if re.fullmatch(_SIGNS[name], sign)})


def _inside(path: str, folders: Collection[str]) -> bool:
    return any(path == folder or path.startswith(f"{folder}/") for folder in folders)


def guarded(tracked: Collection[str], evidence: Collection[str], editable: Collection[str]) -> list[str]:
    """Các file quyết định kết quả kiểm, nên agent viết code không được sửa.

    Bằng chứng hoặc file x.config.ts nằm trong vùng sửa là mã của sản phẩm, ví dụ script nạp dữ liệu mẫu."""

    return [path for path in sorted(tracked) if (_GUARDED.fullmatch(path) or path in evidence)
            and not (_inside(path, editable) and (".config." in path or not _GUARDED.fullmatch(path)))]


def unit_roots(profile: RepoProfile) -> list[str]:
    """Các vùng sửa có thể chứa unit test: mọi vùng, trừ thư mục test trình duyệt."""

    browser = profile.browser_tests
    return [path for path in profile.project.editable_roots if not browser or path != browser.folder]


def scan(root: Path, tracked: Collection[str]) -> dict[str, object]:
    """Những gì máy thấy trong repo mà không cần hiểu: dấu hiệu của từng việc, file cấu hình, script và gói."""

    packages = _packages(root, tracked)
    return {
        "signs": {name: _found_signs(name, packages, tracked)[:20] for name in _SIGNS},
        "config_files": guarded(tracked, (), ()),
        "packages": {path: {key: package.get(key) or {} for key in ("scripts", "dependencies", "devDependencies")}
                     for path, package in packages.items()},
    }


def compare(profile: RepoProfile, root: Path, tracked: Collection[str]) -> list[tuple[str, str]]:
    """Các chỗ hồ sơ không khớp repo: (tên việc, lỗi). `tracked` là mọi file Git theo dõi, `root` là nơi đọc chúng."""

    problems = []
    packages = _packages(root, tracked)
    known = {*tracked, *(str(parent) for path in tracked for parent in PurePosixPath(path).parents)}
    absent, evidence = dict(profile.absent), dict(profile.evidence)

    for name in (*FUNCTIONS, *(("database.seed",) if profile.database else ())):
        used = profile.database.seed if name == "database.seed" else getattr(profile, name)
        if not used and name not in absent:
            problems.append((name, "chưa khai: ghi lệnh, hoặc ghi status not_needed hay missing kèm lý do"))
        if used and name in FUNCTIONS and name not in evidence:
            problems.append((name, "thiếu evidence: file nào trong repo cho thấy lệnh này đúng"))
        if name in absent and absent[name].status == "not_needed" and name in _SIGNS:
            found = _found_signs(name, packages, tracked)
            if found:
                problems.append((name, f"khai là không cần, nhưng repo có {', '.join(found[:3])}"))

    if profile.unit and not profile.unit.folders:
        problems.append(("unit", "chưa khai folders: lệnh unit test nhận file mới ở những thư mục nào, với đuôi nào"))
    problems += [(name, f"không có trong repo: {path}") for name, path in _paths(profile) if path not in known]
    if profile.database and not any(path.startswith(f"{profile.database.schema_root}/") and path.endswith(profile.database.schema_suffixes)
                                    for path in tracked):
        problems.append(("database", f"{profile.database.schema_root} không có file {', '.join(profile.database.schema_suffixes)} nào"))

    generate, database = profile.generate, profile.database
    if (generate and database and generate.trigger in evidence.get("database", ()) and not _GUARDED.fullmatch(generate.trigger)
            and not (_inside(generate.trigger, (database.schema_root,)) and generate.trigger.endswith(database.schema_suffixes))):
        problems.append(("database", f"{generate.trigger} vừa sinh ra mã vừa là evidence của database, nên là file schema: "
                         "chọn schema_root chứa cả nó, và thêm đuôi của nó vào schema_suffixes"))
    if profile.app and profile.browser_tests and "{web_port}" not in profile.app.web_url:
        problems.append(("app", f"web_url phải dùng {{web_port}}: test trình duyệt mở trang ở cổng {profile.browser_tests.web_port}, "
                         "và lúc đó Harness bật app với {web_port} bằng đúng số này. Một chương trình phục vụ cả web lẫn API "
                         "thì nghe ở {web_port}"))

    for name, run, cwd in _commands(profile):
        scripts = packages.get(str(PurePosixPath(cwd) / "package.json"), {}).get("scripts") or {}
        if run[:2] == ("npm", "run") and (len(run) < 3 or run[2] not in scripts):
            problems.append((name, f"package.json ở {cwd} không có script của lệnh: {' '.join(run)}"))
        if run[0] == "npx" and run[1:2] != ("--no-install",):  # nếu không, npx âm thầm tải gói lạ về chạy
            problems.append((name, f"lệnh npx phải có --no-install ngay sau npx: {' '.join(run[:3])}"))

    editable, protected = profile.project.editable_roots, profile.project.protected_paths
    problems += [("components", f"vùng sửa phải là thư mục, không phải file: {path}") for path in editable if path in tracked]
    problems += [("unit", f"folders chỉ nhận thư mục nằm trong vùng sửa, trừ chỗ của test trình duyệt: {folder}")
                 for folder, _ in (profile.unit.folders if profile.unit else ()) if not _inside(folder, unit_roots(profile))]
    for path in guarded(tracked, {path for paths in evidence.values() for path in paths}, editable):
        if not _inside(path, protected):
            within = next((root for root in editable if _inside(path, (root,))), None)
            problems.append(("components", f"vùng sửa {within} chứa file cấu hình {path}; chọn thư mục con chỉ có mã nguồn")
                            if within else ("protected_paths", f"phải cấm sửa {path}"))
    return problems


def _commands(profile: RepoProfile) -> Iterator[tuple[str, tuple[str, ...], str]]:
    """Mọi lệnh trong hồ sơ: (tên việc, lệnh, thư mục chạy)."""

    for name in ("install", "generate"):
        if preparation := getattr(profile, name):
            yield name, preparation.command.run, preparation.command.cwd
    if profile.static_check:
        yield "static_check", profile.static_check.run, profile.static_check.cwd
    if unit := profile.unit:
        yield from (("unit", run, unit.command.cwd) for run in (unit.command.run, unit.run_all, unit.run_file))
    if database := profile.database:
        yield from (("database", run, database.migrate.cwd) for run in (database.migrate.run, database.seed) if run)
    yield from (("checks", check.command.run, check.command.cwd) for check in profile.checks)
    if app := profile.app:
        yield from (("app", item.run, item.cwd) for item in (app.build, *app.processes) if item)
    if profile.browser_tests:
        yield "browser_tests", profile.browser_tests.command.run, profile.browser_tests.command.cwd


def _paths(profile: RepoProfile) -> Iterator[tuple[str, str]]:
    """Mọi file và thư mục mà hồ sơ nói là có trong repo: (tên việc, đường dẫn)."""

    yield from ((name, path) for name, paths in profile.evidence for path in paths)
    yield from (("components", path) for path in profile.project.editable_roots)
    yield from (("protected_paths", path) for path in profile.project.protected_paths)
    yield from (("required_paths", path) for path in profile.project.required_paths)
    yield from ((name, cwd) for name, _, cwd in _commands(profile))
    for name in ("install", "generate"):
        if preparation := getattr(profile, name):
            yield from ((name, path) for path in dict.fromkeys((preparation.trigger, *preparation.inputs)))
    if profile.unit:
        yield from (("unit", path) for path in (profile.unit.sample_folder, *dict(profile.unit.folders)) if path)
    if profile.database:
        yield "database", profile.database.schema_root
    if profile.browser_tests:
        yield from (("browser_tests", path) for path in (profile.browser_tests.folder, profile.browser_tests.config))
