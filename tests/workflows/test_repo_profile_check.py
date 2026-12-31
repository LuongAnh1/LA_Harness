"""Lệnh `check-repo-profile`: hồ sơ đúng thì đạt, hồ sơ sai bị từ chối đúng chỗ sai.

Repo thử là một repo Git nhỏ có bộ chạy unit test và bộ kiểm kiểu viết bằng Python, nên không cần npm hay Docker. Database,
app và test trình duyệt được khai là còn thiếu; ba việc đó chỉ thử được với repo thật."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from sdlc_harness import cli
from sdlc_harness.core.config import load_settings
from sdlc_harness.core.errors import HarnessError
from sdlc_harness.profiles import RepoProfile, get_repo_profile
from sdlc_harness.profiles.repo_profile import load_repo_profile
from sdlc_harness.verification import unit_report
from sdlc_harness.workflows.repo_profile import check
from sdlc_harness.workflows.repo_profile.compare import compare

# Mỗi file test là một dòng: việc nó làm, rồi tên test. Báo cáo ghi theo mẫu riêng của bộ chạy này.
UNIT = '''import json, re, sys
from pathlib import Path
quiet = "--quiet" in sys.argv
args = [arg for arg in sys.argv[1:] if arg != "--quiet"]
report = args.pop(0)[9:] if args and args[0].startswith("--report=") else None
rows = []
for path in [Path(arg) for arg in args] or sorted(Path("src").rglob("*.test.ts")):
    kind, _, name = path.read_text(encoding="utf-8").strip().partition(" ")
    rows.append({"file": path.as_posix(), "kind": kind, "name": name})
if report:
    Path(report).write_text(json.dumps(rows), encoding="utf-8")
sys.exit(0 if quiet or all(row["kind"] in ("pass", "skip") for row in rows) else 1)
'''
TYPES = '''import sys
from pathlib import Path
bad = [str(path) for folder in sys.argv[1:] for path in Path(folder).rglob("*.ts") if ': number = "' in path.read_text(encoding="utf-8")]
print(*bad)
sys.exit(bool(bad))
'''
ADAPTER = '''import json, posixpath, sys
files = []
for row in json.load(open(sys.argv[1], encoding="utf-8")):
    item = {"path": row["file"], "tests": []}
    if row["kind"] in ("pass", "fail", "skip"):
        item["tests"] = [{"name": row["name"], "status": {"pass": "passed", "fail": "failed", "skip": "skipped"}[row["kind"]]}]
    elif row["kind"] == "import":
        item["load_error"] = "missing " + row["name"]
        item["unresolved"] = [posixpath.normpath(posixpath.join(posixpath.dirname(row["file"]), row["name"]))]
    else:
        item["load_error"] = "broken " + row["kind"]
    files.append(item)
print(json.dumps({"files": files}))
'''
# Bộ đổi viết ẩu: bước chuẩn bị hỏng (`beforeAll`) bị đọc thành test bị bỏ qua.
NAIVE = ADAPTER.replace('    else:\n', '''    elif row["kind"] == "setup":
        item["tests"] = [{"name": row["name"], "status": "skipped"}]
    else:
''')
FILES = {
    ".gitignore": "node_modules/\n", "package.json": '{"scripts": {}}\n', "tsconfig.json": "{}\n", "tools/unit.py": UNIT, "tools/types.py": TYPES,
    "tools/install.py": "print('ok')\n", "src/api/sum.ts": "export const sum = 1;\n", "src/web/page.ts": "export const page = 1;\n",
    "src/api/sum.test.ts": "pass adds\n", "e2e/.gitkeep": "",
}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args], cwd=root,
                          check=True, capture_output=True, text=True).stdout


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("target")
    for path, text in FILES.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8", newline="\n")
    _git(root, "init", "--quiet")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "target")
    return root


def _profile() -> dict:
    run = [sys.executable, "tools/unit.py"]
    absent = {"status": "missing", "reason": "Repo thử không có."}
    return {
        "schema": "repo_profile_v1", "id": "small_repo_v1", "language": "typescript_v1",
        "components": [{"component_id": "api", "editable_roots": ["src/api"]}, {"component_id": "web", "editable_roots": ["src/web"]},
                       {"component_id": "e2e", "editable_roots": ["e2e"]}],
        "protected_paths": ["package.json", "tsconfig.json", "tools"], "required_paths": ["package.json"],
        "install": {"run": [sys.executable, "tools/install.py"], "timeout": 60, "trigger": "package.json",
                    "inputs": ["package.json"], "evidence": ["tools/install.py"]},
        "generate": {"status": "not_needed", "reason": "Repo không sinh mã."},
        "static_check": {"run": [sys.executable, "tools/types.py", "src/api", "src/web"], "timeout": 60, "evidence": ["tools/types.py"]},
        "unit": {"run": run, "timeout": 60, "run_all": [*run, "--report={report}"], "run_file": [*run, "--report={report}", "{file}"],
                 "adapter": "small.py", "suffixes": [".test.ts"], "evidence": ["tools/unit.py"], "samples": {
                     "folder": "src/api", "passed": "pass {name}", "failed": "fail {name}", "skipped": "skip {name}",
                     "syntax": "syntax", "missing_file": "import ./{missing}", "setup": "setup {name}", "empty": "nothing"}},
        "checks": {"status": "not_needed", "reason": "Không có bước nào khác."},
        "database": dict(absent), "app": dict(absent), "browser_tests": dict(absent),
    }


def _load(tmp_path: Path, value: dict, adapter: str = ADAPTER) -> RepoProfile:
    (tmp_path / "small.py").write_text(adapter, encoding="utf-8")
    (tmp_path / "small.json").write_text(json.dumps(value), encoding="utf-8")
    return load_repo_profile(tmp_path / "small.json")


@pytest.fixture
def without_sandbox(monkeypatch):
    """Chạy bộ đổi thẳng bằng Python. Lệnh vẫn phải là lệnh có sandbox; bản thân sandbox được thử với Codex thật."""

    run = unit_report.run_bounded

    def direct(argv, **options):
        assert argv[:2] == ["codex", "sandbox"] and 'sandbox_mode="read-only"' in argv
        return run(argv[argv.index("--") + 1:], **options)

    monkeypatch.setattr(unit_report, "run_bounded", direct)
    monkeypatch.setattr(unit_report, "find_codex", lambda: "codex")
    monkeypatch.setattr(check, "find_codex", lambda: "codex")


def _check(tmp_path: Path, repo: Path, value: dict, adapter: str = ADAPTER) -> dict:
    settings = load_settings(root=tmp_path, runtime_root=tmp_path / "runtime")
    return check.check_repo_profile(settings, repo=repo, profile=_load(tmp_path, value, adapter))


def _failed(report: dict) -> dict[str, str]:
    return {row["check"]: row.get("detail", "") for row in report["rows"] if row["status"] != "passed"}


def test_a_right_profile_passes_but_cannot_run_while_functions_are_missing(tmp_path, repo, without_sandbox):
    before = _git(repo, "status", "--porcelain")
    report = _check(tmp_path, repo, _profile())
    assert not _failed(report) and report["ok"] and report["test_first"]
    assert not report["can_run"] and report["missing_for_run"] == ["database", "app", "browser_tests"]
    assert {row["function"] for row in report["rows"]} == {"profile", "install", "static_check", "unit"}
    assert json.loads((tmp_path / report["report"]).read_text(encoding="utf-8")) == report
    assert _git(repo, "status", "--porcelain") == before


@pytest.mark.parametrize("break_it, adapter, wanted", [
    (None, NAIVE, "Thử sai: file mẫu setup chạy riêng"),
    (lambda row: row["static_check"].update(run=[sys.executable, "tools/types.py", "src/api"]), ADAPTER,
     "Thử sai: lỗi kiểu ở thành phần web phải bị bắt"),
    (lambda row: row["unit"]["run"].append("--quiet"), ADAPTER, "Thử sai: lệnh thường phải đỏ khi có test hỏng"),
    (lambda row: row["unit"]["run_all"].append("src/api/sum.test.ts"), ADAPTER, "Thử sai: chạy tất cả cùng các file mẫu"),
    (lambda row: row["install"].update(run=[sys.executable, "-c", "open('left.txt', 'w')"]), ADAPTER,
     "Chạy thử: không để lại file lạ trong repo"),
    (None, "print('no JSON')", "Chạy thử: test có sẵn đều xanh"),
], ids=["adapter-misses-beforeAll", "types-miss-a-component", "exit-code-hidden", "run-all-misses-files", "install-litters",
        "adapter-prints-no-report"])
def test_a_wrong_profile_is_refused_at_the_step_that_is_wrong(tmp_path, repo, without_sandbox, break_it, adapter, wanted):
    value = _profile()
    if break_it:
        break_it(value)
    report = _check(tmp_path, repo, value, adapter)
    assert not report["ok"] and wanted in _failed(report), _failed(report)
    if adapter is NAIVE:
        assert "không được là bỏ qua" in _failed(report)[wanted]


def test_a_repo_that_cannot_name_a_missing_file_only_loses_test_first(tmp_path, repo, without_sandbox):
    report = _check(tmp_path, repo, _profile(), ADAPTER.replace('item["unresolved"] =', "_ ="))
    assert report["ok"] and report["test_first"] is False and any("missing_file" in note for note in report["notes"])


def test_nothing_runs_when_the_profile_disagrees_with_the_repo(tmp_path, repo, monkeypatch):
    monkeypatch.setattr(check._Trial, "run", lambda self: pytest.fail("ran a command"))
    monkeypatch.setattr(check, "find_codex", lambda: "codex")
    value = _profile()
    value["install"]["trigger"] = "yarn.lock"
    report = _check(tmp_path, repo, value)
    assert not report["ok"] and list(_failed(report).values()) == ["không có trong repo: yarn.lock"]


@pytest.mark.parametrize("edit, function, words", [
    (lambda row: row.pop("generate"), "generate", "chưa khai"),
    (lambda row: row["unit"].pop("evidence"), "unit", "thiếu evidence"),
    (lambda row: row.update(unit={"status": "not_needed", "reason": "Không có test."}), "unit", "src/api/sum.test.ts"),
    (lambda row: row["static_check"].update(run=["npm", "run", "types"]), "static_check", "types"),
    (lambda row: row["static_check"].update(run=["npx", "tsc"]), "static_check", "--no-install"),
    (lambda row: row["protected_paths"].remove("tsconfig.json"), "protected_paths", "tsconfig.json"),
    (lambda row: row["components"][0].update(editable_roots=["src/api/sum.ts"]), "components", "không phải file: src/api/sum.ts"),
    (lambda row: row["protected_paths"].remove("tools"), "protected_paths", "tools/unit.py"),
    (lambda row: row["unit"]["samples"].update(folder="src/none"), "unit", "src/none"),
], ids=["undeclared", "no-evidence", "signs-disagree", "no-such-script", "npx-may-download", "config-unprotected", "file-as-root",
        "evidence-unprotected", "no-such-folder"])
def test_compare_names_the_function_that_disagrees(tmp_path, repo, edit, function, words):
    value, tracked = _profile(), _git(repo, "ls-files").split()
    assert compare(_load(tmp_path, value), repo, tracked) == []
    edit(value)
    problems = compare(_load(tmp_path, value), repo, tracked)
    assert problems and all(name == function for name, _ in problems) and any(words in problem for _, problem in problems), problems


def test_the_adapter_code_is_part_of_the_profile(tmp_path):
    profile = _load(tmp_path, _profile())
    assert profile.unit.adapter_source == ADAPTER and RepoProfile.from_dict(profile.to_dict()) == profile
    assert _load(tmp_path, _profile(), ADAPTER + "# đổi\n").digest != profile.digest


@pytest.mark.parametrize("printed", ["{}", '{"files": [{"path": "a.test.ts"}]}', '{"files": [{"path": "a", "tests": [{"name": "x"}]}]}',
                                     '{"files": [{"path": "a", "tests": [], "note": 1}]}'])
def test_adapter_output_outside_the_common_shape_is_refused(tmp_path, without_sandbox, printed):
    (tmp_path / "report.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        unit_report.convert_unit_report("small.py", tmp_path / "report.json", tmp_path, source=f"print({printed!r})")


def test_a_broken_setup_step_is_a_file_that_did_not_load(tmp_path):
    """Vitest xếp test sau `beforeAll` hỏng vào loại bỏ qua; chỉ mã thoát là đỏ."""

    path = tmp_path / "report.json"
    path.write_text(json.dumps({"success": False, "numFailedTests": 0, "testResults": [
        {"name": (tmp_path / "src/hook.test.ts").as_posix(), "status": "failed", "message": "no database",
         "assertionResults": [{"fullName": "never runs", "status": "skipped"}]}]}), encoding="utf-8")
    files = unit_report.convert_unit_report("vitest", path, tmp_path)
    assert unit_report.check_unit_report(files, 1, unit_file="src/hook.test.ts").load_error == "no database"


def test_the_command_reaches_the_check_and_exits_red_when_the_profile_is_wrong(monkeypatch, capsys, tmp_path, repo):
    _load(tmp_path, _profile())
    calls = []
    monkeypatch.setattr("sdlc_harness.application.service.check_repo_profile",
                        lambda settings, **options: calls.append(options) or {"ok": options["ref"] == "main"})
    argv = ["check-repo-profile", "--repo", str(repo), "--profile", str(tmp_path / "small.json"), "--runtime-root", str(tmp_path / "r")]
    assert cli.main(argv) == 1 and cli.main([*argv, "--ref", "main"]) == 0
    assert calls[0]["repo"] == repo and calls[0]["ref"] == "HEAD" and calls[0]["profile"].unit.adapter_source == ADAPTER


def test_the_built_in_profile_declares_what_the_check_needs():
    profile = get_repo_profile("typescript_fullstack_v1")
    assert not profile.missing_for_run and profile.unit.samples and len(profile.evidence) == 8


def test_unknown_commit_is_an_error_of_the_caller(tmp_path, repo, monkeypatch):
    monkeypatch.setattr(check, "find_codex", lambda: "codex")
    settings = load_settings(root=tmp_path, runtime_root=tmp_path / "runtime")
    with pytest.raises(HarnessError) as error:
        check.check_repo_profile(settings, repo=repo, profile=_load(tmp_path, _profile()), ref="no-such-branch")
    assert error.value.error_code == "repo_profile_check_invalid"
