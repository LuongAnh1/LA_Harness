"""Hồ sơ repo: cho Harness biết phải chạy lệnh nào để cài đặt, kiểm thử và bật app của một repo.

Repo nào Harness cũng làm những việc như nhau, chỉ câu lệnh là khác. Vì vậy câu lệnh nằm trong hồ sơ (một file JSON),
không nằm trong code. Hồ sơ của Conduit là `typescript_fullstack_v1.json` ở cùng thư mục.

Mỗi mục trong hồ sơ là một việc:

    install         cài thư viện
    generate        sinh mã từ schema (repo không có thì bỏ mục này)
    static_check    kiểm kiểu
    unit            chạy unit test và ghi báo cáo
    database        tạo bảng, nạp dữ liệu mẫu (Harness tự bật và tắt Postgres)
    checks          các bước kiểm riêng của repo (không có thì bỏ mục này)
    app             dựng web và bật app
    browser_tests   chạy test trình duyệt

Ba mục còn lại nói về file trong repo, và được đưa vào `ProjectProfile` ở `model.py`:

    components        repo gồm những phần nào, agent được sửa ở thư mục nào
    protected_paths   file agent không được sửa
    required_paths    file và thư mục bắt buộc phải có

Lệnh có thể chứa chỗ trống như `{api_port}`. Harness điền giá trị thật ngay trước khi chạy, bằng hàm `fill`.

Repo không có một việc nào đó thì mục đó ghi lý do, thay cho câu lệnh:

    "generate": {"status": "not_needed", "reason": "Repo không sinh mã."}
    "browser_tests": {"status": "missing", "reason": "Repo chưa có test trình duyệt."}

Mỗi mục có lệnh được kèm `evidence`: các file trong repo cho thấy lệnh đó đúng, ví dụ ["package.json"].

File gồm ba phần:

    1. Các class: mỗi mục của hồ sơ có những gì
    2. `RepoProfile.from_dict`: đọc JSON thành các class đó. `load_repo_profile` đọc từ file
    3. Các hàm `_...` ở cuối: kiểm từng mục, sai là từ chối cả hồ sơ

Hồ sơ đúng mẫu chưa chắc đã chạy được. Lệnh `check-repo-profile` (`workflows/repo_profile/`) chạy thử để biết.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Any

from .model import (
    ComponentProfile,
    ProjectProfile,
    _invalid,
    _require_identifier,
    _require_repo_path,
    _require_suffix,
)

REPO_PROFILE_SCHEMA_VERSION = "repo_profile_v1"
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")  # một chỗ trống, ví dụ {api_port}
# Chỗ trống được dùng trong mục `app`. Hai địa chỉ api_url, web_url chỉ được chứa số cổng.
_APP_PORTS = frozenset({"api_port", "web_port"})
_APP_VALUES = _APP_PORTS | {"api_url", "web_url", "database_url", "out_dir"}
_DATABASE_VALUES = frozenset({"database_url"})
# Các việc trong hồ sơ. Run cần đủ sáu việc trong `RUN_FUNCTIONS`; hai việc còn lại tùy repo.
RUN_FUNCTIONS = ("install", "static_check", "unit", "database", "app", "browser_tests")
FUNCTIONS = ("install", "generate", "static_check", "unit", "database", "checks", "app", "browser_tests")
# Các file unit test mẫu mà hồ sơ phải kèm, để thử xem báo cáo có được đọc đúng không (xem `UnitTests.samples`).
SAMPLE_KINDS = ("passed", "failed", "skipped", "syntax", "missing_file", "setup", "empty")


@dataclass(frozen=True)
class Absent:
    """Một việc mà hồ sơ khai là repo không có."""

    status: str  # "not_needed": repo không cần; "missing": repo cần nhưng chưa làm được
    reason: str


@dataclass(frozen=True)
class Command:
    """Một lệnh và cách chạy nó."""

    run: tuple[str, ...]  # từng từ của lệnh, ví dụ ("npm", "run", "typecheck"); không chạy qua shell
    timeout: int  # số giây tối đa
    cwd: str = "."  # thư mục chạy, tính từ gốc repo
    env: tuple[tuple[str, str], ...] = ()  # biến môi trường thêm vào


@dataclass(frozen=True)
class Preparation:
    """Việc chuẩn bị trước khi kiểm: cài thư viện hoặc sinh mã. Đã làm rồi thì lần sau bỏ qua."""

    command: Command
    trigger: str  # repo không có file này thì không cần chạy, ví dụ package-lock.json
    inputs: tuple[str, ...]  # một trong các file này đổi thì phải chạy lại


@dataclass(frozen=True)
class UnitTests:
    """Ba cách chạy unit test. Hai cách sau có ghi báo cáo để Harness biết từng test đạt hay hỏng."""

    command: Command  # chạy bình thường, chỉ cần biết đạt hay hỏng
    run_all: tuple[str, ...]  # chạy tất cả và ghi báo cáo vào {report}
    run_file: tuple[str, ...]  # chạy một file {file} và ghi báo cáo vào {report}
    adapter: str  # bộ đổi báo cáo: tên bộ có sẵn trong `verification/unit_report.py`, ví dụ "vitest", hoặc tên file .py
    suffixes: tuple[str, ...]  # đuôi tên file unit test, ví dụ ".test.ts"
    needs_database: bool  # True thì Harness dựng một database riêng cho mỗi lần chạy unit test
    adapter_source: str | None = None  # nội dung file .py ở trên; chạy trong sandbox. Bộ có sẵn thì None
    # Nơi đặt được unit test mới: thư mục, và các đuôi file mà lệnh test nhận ở đó. Conduit nhận ".test.tsx" trong apps/
    # nhưng không nhận trong packages/. Hồ sơ ghim trong run cũ chưa có mục này thì rỗng, và Harness không kiểm nơi đặt test.
    folders: tuple[tuple[str, tuple[str, ...]], ...] = ()
    sample_folder: str | None = None  # thư mục đặt các file mẫu khi thử, ví dụ "apps/api/src"
    # Mã nguồn của từng file mẫu, theo tên ở SAMPLE_KINDS. Harness thay {name} bằng tên test ngẫu nhiên, và thay
    # {missing} bằng tên một file không tồn tại, ví dụ: import { x } from "./{missing}";
    samples: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Database:
    """Database của repo. Harness tự dựng Postgres riêng cho mỗi run, repo chỉ cần tạo bảng và nạp dữ liệu.

    Repo không có dữ liệu mẫu thì `seed` và `sample_accounts` là None."""

    image: str  # ảnh Docker của Postgres, ví dụ "postgres:17.11-alpine3.24"
    env: tuple[tuple[str, str], ...]  # biến mà code của repo đọc để biết địa chỉ, ví dụ DATABASE_URL = "{database_url}"
    migrate: Command  # tạo bảng
    seed: tuple[str, ...] | None  # nạp dữ liệu mẫu, dùng chung thư mục, biến và thời hạn với migrate
    schema_root: str  # thư mục chứa schema
    schema_suffixes: tuple[str, ...]  # đuôi file schema, ví dụ ".prisma"
    sample_accounts: tuple[str, tuple[str, ...]] | None  # bảng và cột chứa tài khoản mẫu

    def environment(self, url: str) -> dict[str, str]:
        """Các biến ở `env` với địa chỉ thật, để đưa cho lệnh của repo."""

        return {name: fill(value, {"database_url": url}) for name, value in self.env}


@dataclass(frozen=True)
class Check:
    """Một bước kiểm riêng của repo, ví dụ dựng thử web."""

    check_id: str
    command: Command
    needs_database: bool  # True thì lệnh nhận được địa chỉ database của run


@dataclass(frozen=True)
class AppProcess:
    """Một chương trình phải bật để dùng được app, ví dụ API hoặc web."""

    name: str
    run: tuple[str, ...]
    cwd: str
    env: tuple[tuple[str, str], ...]
    ready: str  # địa chỉ để hỏi thử; trả lời được là chương trình đã sẵn sàng


@dataclass(frozen=True)
class App:
    """Cách bật một bản app. Harness có thể bật nhiều bản cùng lúc, mỗi bản một cổng và một database."""

    api_url: str  # ví dụ "http://127.0.0.1:{api_port}"
    web_url: str
    build: Command | None  # dựng web trước khi bật; có thể không có
    processes: tuple[AppProcess, ...]  # bật lần lượt theo thứ tự này

    def values(self, *, api_port: int, web_port: int, database_url: str, out_dir: object = "") -> dict[str, str]:
        """Giá trị thật cho từng chỗ trống trong mục `app`, để đưa vào `fill`."""

        ports = {"api_port": str(api_port), "web_port": str(web_port)}
        return {**ports, "api_url": fill(self.api_url, ports), "web_url": fill(self.web_url, ports),
                "database_url": database_url, "out_dir": str(out_dir)}

    @property
    def api_processes(self) -> tuple[AppProcess, ...]:
        """Chỉ các chương trình phục vụ API, cho lúc không cần mở web.

        Nhận ra chúng nhờ địa chỉ `ready` bắt đầu bằng `api_url`."""

        # Điền hai địa chỉ nhưng giữ nguyên {api_port}, {web_port}, vì lúc này chưa có số cổng để so.
        urls = {"api_url": self.api_url, "web_url": self.web_url, **{port: f"{{{port}}}" for port in _APP_PORTS}}
        return tuple(process for process in self.processes if fill(process.ready, urls).startswith(self.api_url))


@dataclass(frozen=True)
class BrowserTests:
    """Test trình duyệt có sẵn của repo, viết bằng Playwright.

    Lệnh `command` tự bật app theo cấu hình của repo. Khi agent cần chạy vài test trong lượt của mình, Harness bật app
    trước, ở đúng hai cổng mà các test đó gọi tới."""

    command: Command  # chạy tất cả
    folder: str  # thư mục chứa test, ví dụ "tests/e2e"
    config: str  # file cấu hình Playwright, ví dụ "playwright.config.ts"
    suffixes: tuple[str, ...]  # đuôi tên file test, ví dụ ".spec.ts"
    api_port: int  # cổng API ghi trong test hoặc cấu hình của repo, ví dụ 3001
    web_port: int  # cổng web, ví dụ 4173

    @property
    def seed_suffix(self) -> str:
        """Đuôi của test cần dữ liệu mẫu riêng, ví dụ ".seed.spec.ts". Harness đặt ra để nhận ra chúng."""

        return f".seed{self.suffixes[0]}"


def fill(text: str, values: Mapping[str, str]) -> str:
    """Điền giá trị vào chỗ trống: "--port {web_port}" thành "--port 4173"."""

    return _PLACEHOLDER.sub(lambda match: values[match[1]], text)


@dataclass(frozen=True)
class RepoProfile:
    """Toàn bộ hồ sơ của một repo, đã kiểm xong.

    Việc nào repo không có thì mục đó là None và nằm trong `absent`. Hồ sơ thiếu việc mà run cần (`missing_for_run`) vẫn
    lưu và kiểm được, nhưng không tạo được run."""

    project: ProjectProfile  # các phần của repo, file cấm sửa, thứ tự các bước kiểm
    install: Preparation
    generate: Preparation | None
    static_check: Command
    unit: UnitTests
    database: Database
    checks: tuple[Check, ...]
    app: App
    browser_tests: BrowserTests
    source: str  # chính hồ sơ này ở dạng chữ JSON; run lưu lại để về sau vẫn chạy đúng bản cũ
    absent: tuple[tuple[str, Absent], ...] = ()  # các việc repo không có, kể cả "database.seed"
    evidence: tuple[tuple[str, tuple[str, ...]], ...] = ()  # việc nào dựa vào file nào của repo

    @classmethod
    def from_dict(cls, value: object) -> "RepoProfile":
        """Đọc hồ sơ từ JSON. Thiếu mục, thừa mục hoặc sai kiểu thì báo lỗi `profile_registry_invalid`."""

        try:
            source = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise _invalid("Repo profile must be a JSON object.") from exc
        # Đọc lại từ chữ JSON đã xếp khóa theo thứ tự, để hồ sơ lấy từ run cũ ra giống hệt hồ sơ lúc lưu.
        row = _object(json.loads(source), "profile", {
            "schema", "id", "language", "components", "protected_paths", "required_paths", *RUN_FUNCTIONS,
        }, {"generate", "checks"})
        if row["schema"] != REPO_PROFILE_SCHEMA_VERSION:
            raise _invalid(f"Unsupported repo profile schema: {row['schema']!r}")
        absent = _take_absent(row, FUNCTIONS)
        if isinstance(row.get("database"), dict):
            absent += tuple((f"database.{name}", item) for name, item in _take_absent(row["database"], ("seed",)))
        evidence = _take_evidence(row)
        checks = tuple(_check(item) for item in _list(row.get("checks", []), "checks"))
        database_stages = ("database_ready", "migrate_and_seed") if "database" in row else ()
        project = ProjectProfile(
            profile_id=row["id"],
            schema_version="project_profile_v1",
            language_profile_id=row["language"],
            target_manifest_schema="target_profile_manifest_v1",
            components=tuple(ComponentProfile(
                component_id=_object(item, "components", {"component_id", "editable_roots"})["component_id"],
                editable_roots=_strings(item["editable_roots"], "components.editable_roots"),
            ) for item in _list(row["components"], "components")),
            protected_paths=_strings(row["protected_paths"], "protected_paths"),
            required_paths=_strings(row["required_paths"], "required_paths"),
            # Thứ tự chạy, giống nhau cho mọi repo. Các bước kiểm riêng đứng giữa unit test và test trình duyệt.
            # Bước kiểm riêng đặt trùng tên một bước có sẵn thì ProjectProfile báo lỗi.
            verification_stage_ids=("dependency_setup", *database_stages, *(("typecheck",) if "static_check" in row else ()),
                                    *(("unit",) if "unit" in row else ()), *(check.check_id for check in checks),
                                    *(("browser_e2e",) if "browser_tests" in row else ()),
                                    *(("cleanup",) if database_stages else ())),
        )

        def read(name, parse, *context):
            return parse(row[name], *context) if name in row else None

        profile = cls(
            project=project,
            install=read("install", _preparation, "install"),
            generate=read("generate", _preparation, "generate"),
            static_check=read("static_check", _command, "static_check"),
            unit=read("unit", _unit),
            database=read("database", _database),
            checks=checks,
            app=read("app", _app),
            browser_tests=read("browser_tests", _browser_tests, project),
            source=source,
            absent=absent,
            evidence=evidence,
        )
        if profile.database is None and (any(check.needs_database for check in checks) or profile.unit and profile.unit.needs_database):
            raise _invalid("Repo profile needs a database that it does not describe.")
        return profile

    def to_dict(self) -> dict[str, Any]:
        return json.loads(self.source)

    @property
    def digest(self) -> str:
        """Dấu SHA-256 của hồ sơ, để phát hiện hồ sơ lưu trong run bị sửa."""

        return "sha256:" + hashlib.sha256(self.source.encode("utf-8")).hexdigest()

    @property
    def missing_for_run(self) -> tuple[str, ...]:
        """Các việc run cần mà hồ sơ chưa có. Rỗng thì mới tạo được run."""

        return tuple(name for name in RUN_FUNCTIONS if getattr(self, name) is None)

    @property
    def test_suffixes(self) -> tuple[str, ...]:
        """Đuôi của mọi file test, cả unit lẫn trình duyệt."""

        return tuple(dict.fromkeys((*self.unit.suffixes, *self.browser_tests.suffixes)))

    @property
    def stage_ids(self) -> tuple[str, ...]:
        """Tên các bước kiểm theo thứ tự chạy. Bỏ mục đầu vì cài thư viện là việc chuẩn bị, không phải bước kiểm."""

        return self.project.verification_stage_ids[1:]


def load_repo_profile(path: Path) -> RepoProfile:
    """Đọc hồ sơ từ file JSON."""

    return RepoProfile.from_dict(read_profile_file(path))


def read_profile_file(path: Path) -> Any:
    """JSON của hồ sơ, chưa kiểm mẫu.

    Bộ đổi báo cáo viết bằng Python nằm cạnh file này. Nội dung của nó được chép vào hồ sơ, để run chỉ phải ghim một
    thứ và không bị đổi khi file bộ đổi đổi."""

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        unit = value.get("unit") if isinstance(value, dict) else None
        if isinstance(unit, dict) and str(unit.get("adapter")).endswith(".py"):
            unit["adapter_source"] = path.with_name(str(unit["adapter"])).read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        raise _invalid(f"Could not read the repo profile {path.name}: {exc}") from exc
    return value


# Các hàm kiểm bên dưới. `name` là tên mục, chỉ để câu báo lỗi nói rõ sai ở đâu.


def _take_absent(row: dict[str, Any], names: tuple[str, ...]) -> tuple[tuple[str, Absent], ...]:
    """Lấy ra khỏi `row` các việc được khai là không có, để phần còn lại chỉ gồm các việc có lệnh."""

    absent = []
    for name in names:
        if isinstance(row.get(name), dict) and "status" in row[name]:
            item = _object(row.pop(name), name, {"status", "reason"})
            if item["status"] not in ("not_needed", "missing"):
                raise _invalid(f"Repo profile {name}.status must be not_needed or missing: {item['status']!r}")
            absent.append((name, Absent(item["status"], _text(item["reason"], f"{name}.reason"))))
    return tuple(absent)


def _take_evidence(row: dict[str, Any]) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Lấy khóa `evidence` ra khỏi từng việc. `checks` là danh sách nên gộp chung các file của mọi bước."""

    evidence = []
    for name in FUNCTIONS:
        items = row.get(name)
        paths = [path for item in (items if isinstance(items, list) else [items]) if isinstance(item, dict) and "evidence" in item
                 for path in _strings(item.pop("evidence"), f"{name}.evidence")]
        if paths:
            evidence.append((name, tuple(dict.fromkeys(_require_repo_path(path, field_name=f"{name}.evidence") for path in paths))))
    return tuple(evidence)


def _object(value: object, name: str, required: set[str] | None = None, optional: set[str] = frozenset()) -> dict[str, Any]:
    """Phải là object. Có `required` thì kiểm luôn: đủ các khóa đó và không có khóa lạ."""

    if not isinstance(value, dict):
        raise _invalid(f"Repo profile {name} must be an object.")
    if required is not None:
        missing, unknown = sorted(required - value.keys()), sorted(value.keys() - required - optional)
        if missing or unknown:
            raise _invalid(f"Repo profile {name} has invalid keys: missing={missing}, unknown={unknown}")
    return value


def _list(value: object, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise _invalid(f"Repo profile {name} must be an array.")
    return value


def _text(value: object, name: str, allowed: frozenset[str] = frozenset()) -> str:
    """Phải là chữ, không rỗng, và chỉ dùng các chỗ trống có trong `allowed`."""

    if not isinstance(value, str) or not value.strip():
        raise _invalid(f"Repo profile {name} must be non-empty text.")
    unknown = sorted(set(_PLACEHOLDER.findall(value)) - allowed)
    if unknown:
        raise _invalid(f"Repo profile {name} uses unknown placeholders: {unknown}")
    return value


def _strings(value: object, name: str, allowed: frozenset[str] = frozenset()) -> tuple[str, ...]:
    items = tuple(_text(item, name, allowed) for item in _list(value, name))
    if not items:
        raise _invalid(f"Repo profile {name} must not be empty.")
    return items


def _cwd(row: dict[str, Any], name: str) -> str:
    cwd = row.get("cwd", ".")
    return cwd if cwd == "." else _require_repo_path(cwd, field_name=f"{name}.cwd")


def _env(row: dict[str, Any], name: str, allowed: frozenset[str]) -> tuple[tuple[str, str], ...]:
    env = _object(row.get("env", {}), f"{name}.env")
    return tuple((_text(key, f"{name}.env"), _text(value, f"{name}.env.{key}", allowed)) for key, value in env.items())


def _command(value: object, name: str, *, allowed: frozenset[str] = frozenset(), extra: set[str] = frozenset(),
             optional: set[str] = frozenset()) -> Command:
    """Kiểm một lệnh. `extra`, `optional` là các khóa mà riêng mục đó có thêm (bắt buộc, không bắt buộc)."""

    row = _object(value, name, {"run", "timeout"} | extra, {"cwd", "env"} | optional)
    timeout = row["timeout"]
    if type(timeout) is not int or timeout < 1:
        raise _invalid(f"Repo profile {name}.timeout must be a positive number of seconds.")
    return Command(run=_strings(row["run"], f"{name}.run", allowed), timeout=timeout, cwd=_cwd(row, name),
                   env=_env(row, name, allowed))


def _preparation(value: object, name: str) -> Preparation:
    command = _command(value, name, extra={"trigger", "inputs"})
    return Preparation(
        command=command,
        trigger=_require_repo_path(value["trigger"], field_name=f"{name}.trigger"),
        inputs=tuple(_require_repo_path(path, field_name=f"{name}.inputs")
                     for path in _strings(value["inputs"], f"{name}.inputs")),
    )


def _suffixes(row: dict[str, Any], name: str) -> tuple[str, ...]:
    return tuple(_require_suffix(item, field_name=name) for item in _strings(row["suffixes"], name))


def _needs_database(row: dict[str, Any], name: str) -> bool:
    needs = _list(row.get("needs", []), f"{name}.needs")
    if needs not in ([], ["database"]):
        raise _invalid(f"Repo profile {name}.needs may only name the database: {needs!r}")
    return bool(needs)


def _unit(value: object) -> UnitTests:
    command = _command(value, "unit", extra={"run_all", "run_file", "adapter", "suffixes"},
                       optional={"needs", "adapter_source", "samples", "folders"})
    run_all = _strings(value["run_all"], "unit.run_all", frozenset({"report"}))
    run_file = _strings(value["run_file"], "unit.run_file", frozenset({"report", "file"}))
    if "{report}" not in "".join(run_all) or not all(slot in "".join(run_file) for slot in ("{report}", "{file}")):
        raise _invalid("Repo profile unit must place {report} in run_all and run_file, and {file} in run_file.")
    adapter, source = value["adapter"], value.get("adapter_source")
    if isinstance(adapter, str) and re.fullmatch(r"[a-z][a-z0-9_]*\.py", adapter):
        if not isinstance(source, str) or not source.strip():
            raise _invalid(f"Repo profile unit.adapter_source must hold the code of {adapter}.")
    elif source is not None:
        raise _invalid("Repo profile unit.adapter_source belongs to an adapter that is a .py file.")
    else:
        _require_identifier(adapter, field_name="unit.adapter")
    suffixes = _suffixes(value, "unit.suffixes")
    folders = tuple((_require_repo_path(path, field_name="unit.folders"), _strings(ends, f"unit.folders.{path}"))
                    for path, ends in _object(value.get("folders", {}), "unit.folders").items())
    if unknown := sorted({end for _, ends in folders for end in ends} - set(suffixes)):
        raise _invalid(f"Repo profile unit.folders uses endings that unit.suffixes lacks: {unknown}")
    folder, samples = _samples(value["samples"]) if "samples" in value else (None, ())
    return UnitTests(command=command, run_all=run_all, run_file=run_file, adapter=adapter, adapter_source=source,
                     suffixes=suffixes, needs_database=_needs_database(value, "unit"), folders=folders,
                     sample_folder=folder, samples=samples)


def _samples(value: object) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Các file unit test mẫu. Mã nguồn có dấu ngoặc nhọn riêng của nó, nên chỉ kiểm hai chỗ trống Harness thay."""

    row = _object(value, "unit.samples", {"folder", *SAMPLE_KINDS})
    for kind in SAMPLE_KINDS:
        if not isinstance(row[kind], str) or not row[kind].strip():
            raise _invalid(f"Repo profile unit.samples.{kind} must be the text of a test file.")
        slot = {"passed": "{name}", "failed": "{name}", "skipped": "{name}", "missing_file": "{missing}"}.get(kind, "")
        if slot not in row[kind]:
            raise _invalid(f"Repo profile unit.samples.{kind} must contain {slot}.")
    return (_require_repo_path(row["folder"], field_name="unit.samples.folder"),
            tuple((kind, row[kind]) for kind in SAMPLE_KINDS))


def _database(value: object) -> Database:
    row = _object(value, "database", {"image", "env", "migrate", "schema_root", "schema_suffixes"},
                  {"seed", "sample_accounts"})
    env = _env(row, "database", _DATABASE_VALUES)
    if not any("{database_url}" in item for _, item in env):
        raise _invalid("Repo profile database.env must hand {database_url} to the repository's commands.")
    accounts = None
    if "sample_accounts" in row:
        sample = _object(row["sample_accounts"], "database.sample_accounts", {"table", "fields"})
        accounts = (_text(sample["table"], "database.sample_accounts.table"),
                    _strings(sample["fields"], "database.sample_accounts.fields"))
    return Database(
        image=_text(row["image"], "database.image"),
        env=env,
        migrate=_command(row["migrate"], "database.migrate"),
        seed=_strings(row["seed"], "database.seed") if "seed" in row else None,
        schema_root=_require_repo_path(row["schema_root"], field_name="database.schema_root"),
        schema_suffixes=tuple(_require_suffix(item, field_name="database.schema_suffixes")
                              for item in _strings(row["schema_suffixes"], "database.schema_suffixes")),
        sample_accounts=accounts,
    )


def _check(value: object) -> Check:
    command = _command(value, "checks", extra={"id"}, optional={"needs"})
    return Check(check_id=_require_identifier(value["id"], field_name="checks.id"), command=command,
                 needs_database=_needs_database(value, "checks"))


def _browser_tests(value: object, project: ProjectProfile) -> BrowserTests:
    command = _command(value, "browser_tests", extra={"folder", "config", "suffixes", "ports"})
    folder = _require_repo_path(value["folder"], field_name="browser_tests.folder")
    # Plan, reviewer và khóa test nhận ra test trình duyệt qua phần "e2e" của repo, nên hai chỗ phải khớp nhau.
    roots = next((item.editable_roots for item in project.components if item.component_id == "e2e"), ())
    if folder not in roots:
        raise _invalid(f"Repo profile browser_tests.folder must be an editable root of the component e2e: {folder!r}")
    ports = _object(value["ports"], "browser_tests.ports", set(_APP_PORTS))
    if any(type(port) is not int or not 0 < port < 65536 for port in ports.values()):
        raise _invalid(f"Repo profile browser_tests.ports must be port numbers: {ports!r}")
    return BrowserTests(command=command, folder=folder,
                        config=_require_repo_path(value["config"], field_name="browser_tests.config"),
                        suffixes=_suffixes(value, "browser_tests.suffixes"), **ports)


def _app(value: object) -> App:
    row = _object(value, "app", {"api_url", "web_url", "processes"}, {"build"})
    processes = []
    for item in _list(row["processes"], "app.processes"):
        name = _require_identifier(_object(item, "app.processes", {"name", "run", "ready"}, {"cwd", "env"})["name"],
                                   field_name="app.processes.name")
        label = f"app.{name}"
        processes.append(AppProcess(
            name=name, run=_strings(item["run"], f"{label}.run", _APP_VALUES), cwd=_cwd(item, label),
            env=_env(item, label, _APP_VALUES), ready=_text(item["ready"], f"{label}.ready", _APP_VALUES),
        ))
    if len({process.name for process in processes}) != len(processes):
        raise _invalid("Repo profile app.processes repeats a name.")
    app = App(
        api_url=_text(row["api_url"], "app.api_url", _APP_PORTS),
        web_url=_text(row["web_url"], "app.web_url", _APP_PORTS),
        build=_command(row["build"], "app.build", allowed=_APP_VALUES) if "build" in row else None,
        processes=tuple(processes),
    )
    if not app.api_processes:
        raise _invalid("Repo profile app has no process whose ready address starts with api_url.")
    return app
