"""Nhận diện một repo mới: agent viết hồ sơ, Harness chạy thử, chủ dự án duyệt.

    `start_onboarding`    quét repo → agent viết → đối chiếu, chạy thử, thử sai → chờ chủ dự án
                          sai ở đâu thì trả agent đúng việc đó, tối đa `MAX_REPAIRS` lần
    `answer_onboarding`   chủ dự án trả lời câu hỏi; trả lời khác điều agent giả định thì agent sửa và chạy thử lại
    `approve_onboarding`  lưu hồ sơ thành một phiên bản trong kho (`store.py`)

Mỗi lần nhận diện có thư mục `runs/onboard_…` riêng, không có `state.json` nên không lẫn với các run:

    onboarding.json   trạng thái, hồ sơ đang xét, câu hỏi, kết quả chạy thử, từng lượt của agent
    repo/             bản chép để agent đọc; agent chỉ viết vào `docs/sdlc-local/repo-profile/` ở đó
    artifacts/        lời giao, câu trả lời và các lệnh của agent

Trạng thái: running, waiting_approval, failed, approved. Máy tắt giữa chừng thì trạng thái vẫn là running nhưng không còn ai
giữ khóa; khi đó nhận diện lại từ đầu."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from contextlib import contextmanager
import json
from pathlib import Path

from ...agents.repo_profile import writer
from ...core.config import Settings
from ...core.console import utf8_console
from ...core.errors import HarnessError
from ...events import bind_current_run
from ...profiles import RepoProfile
from ...profiles.repo_profile import _take_evidence, read_profile_file
from ...storage.runtime import RuntimeStore, utc_now_iso
from ...workers.codex import CodexWorker
from .check import LOST_TEST_FIRST, _FAILURES, _free_id, _git, check_repo_profile, require_check_tools
from .compare import _inside, compare, guarded, scan
from .store import save_profile

MAX_REPAIRS = 2
RECORD = "onboarding.json"
_BLOCKED_RETURNS = 2  # số lần trả lượt lại cho agent sau khi nó gõ một lệnh bị cấm
_CHECK_SCRIPT = """import sys
from pathlib import Path
sys.path.insert(0, {source!r})
from sdlc_harness.workflows.repo_profile.onboard import self_check
raise SystemExit(self_check(Path(__file__).resolve().parent, Path(__file__).resolve().parents[3]))
"""


def read_draft(folder: Path, root: Path, tracked: Collection[str]) -> tuple[RepoProfile | None, list, list[tuple[str, str]]]:
    """Hồ sơ và câu hỏi agent vừa viết, kèm các chỗ sai thấy được mà không cần chạy lệnh nào: (tên việc, lỗi)."""

    profile, questions, problems = None, [], []
    try:
        questions = json.loads((folder / writer.QUESTIONS).read_text(encoding="utf-8"))
        if wrong := writer.question_problems(questions):
            questions, problems = [], [("questions", problem) for problem in wrong]
    except (OSError, ValueError) as exc:
        problems.append(("questions", f"không đọc được {writer.QUESTIONS}: {exc}"))
    try:
        profile = RepoProfile.from_dict(_with_guarded_files(read_profile_file(folder / writer.PROFILE), tracked))
        problems += compare(profile, root, tracked)
    except HarnessError as exc:
        problems.append(("profile", exc.message))
    return profile, questions, problems


def _with_guarded_files(value, tracked: Collection[str]):
    """Thêm các file máy tính ra được vào danh sách cấm sửa; agent chỉ thêm được, không bớt được.

    Hồ sơ sai mẫu thì trả lại nguyên vẹn, vì `from_dict` nói rõ hơn nó sai ở đâu."""

    try:
        evidence = {path for _, paths in _take_evidence(json.loads(json.dumps(value))) for path in paths}
        editable = [root for item in value["components"] for root in item["editable_roots"]]
        own = [*value["protected_paths"]]
        files = [path for path in guarded(tracked, evidence, editable) if not _inside(path, [*own, *editable])]
        return {**value, "protected_paths": [*own, *files]}
    except (HarnessError, KeyError, TypeError, AttributeError):
        return value


def self_check(folder: Path, root: Path) -> int:
    """Lệnh agent gọi ngay trong lượt. In các chỗ sai, hoặc OK."""

    utf8_console()
    _, _, problems = read_draft(folder, root, (folder / writer.FILES).read_text(encoding="utf-8").splitlines())
    print("\n".join(f"- {job}: {problem}" for job, problem in problems) or "OK")
    return 1 if problems else 0


def start_onboarding(settings: Settings, *, repo: Path, base_branch: str, requested_by: str,
                     run_id: str | None = None) -> dict[str, object]:
    """Nhận diện `repo` tại nhánh gốc của nó: `origin/<nhánh>`, hoặc nhánh trên máy nếu repo không có remote."""

    repo = repo.resolve()
    commit = _commit(repo, base_branch)
    flow = _Onboarding(settings, run_id or _free_id("onboard"))
    with flow.locked():
        if flow.path.exists():
            raise HarnessError("repo_profile_not_ready", "This onboarding already exists.", run_id=flow.run_id)
        flow.record = {"version": "repo_onboarding_v1", "run_id": flow.run_id, "status": "running", "step": "scan", "repo": str(repo),
                       "address": _address(repo), "base_branch": base_branch, "commit": commit, "requested_by": requested_by,
                       "created_at": utc_now_iso(), "rounds": [], "questions": [], "answers": [], "profile": None, "report": None,
                       "last_error": None}
        with flow.failing_to("failed"):
            flow.prepare(repo, commit)
            flow.prove(writer.write_packet(), "write")
        return flow.response()


def answer_onboarding(settings: Settings, *, run_id: str, answers: Mapping[str, str], answered_by: str) -> dict[str, object]:
    """Ghi câu trả lời. Câu để trống nghĩa là đồng ý với điều agent đã giả định, và không tốn lượt nào."""

    flow = _Onboarding(settings, run_id)
    with flow.locked():
        record = flow.load("waiting_approval")
        questions = {row["id"]: row for row in record["questions"]}
        if not answers or not answers.keys() <= questions.keys():
            raise HarnessError("repo_profile_answer_invalid", f"Expected answers to: {', '.join(questions) or 'nothing'}.", run_id=run_id)
        rows = [{**questions[key], "answer": answers[key].strip()} for key in questions if key in answers]
        before = json.loads(json.dumps(record))
        record["answers"] += [{**row, "answered_by": answered_by, "answered_at": utc_now_iso()} for row in rows]
        record["questions"] = [row for row in record["questions"] if row["id"] not in answers]
        changed = [row for row in rows if row["answer"]]
        if not changed:
            flow.save()
            return flow.response()
        with flow.failing_to("waiting_approval", before):
            flow.save(status="running", step="write", last_error=None)
            flow.prove(writer.answers_packet(changed), "answers")
            if record["status"] == "failed":
                raise HarnessError("repo_profile_onboarding_failed", "Hồ sơ sửa theo câu trả lời vẫn sai: " + "; ".join(
                    f"{row['job']}: {row['problem']}" for row in record["rounds"][-1]["problems"]), run_id=run_id)
        return flow.response()


def approve_onboarding(settings: Settings, *, run_id: str, approved_by: str) -> dict[str, object]:
    """Lưu hồ sơ đã được chứng minh. Câu hỏi còn lại coi như đồng ý với điều agent đã giả định."""

    flow = _Onboarding(settings, run_id)
    with flow.locked():
        record = flow.load("waiting_approval")
        profile = RepoProfile.from_dict(record["profile"])
        if profile.digest != record["report"]["profile_digest"]:
            raise HarnessError("repo_profile_invalid", "The profile is not the one that was tried.", run_id=run_id)
        try:
            row = save_profile(settings, address=record["address"], repo=Path(record["repo"]), profile=profile,
                               report=record["report"], approved_by=approved_by, onboarding=run_id)
        except (OSError, ValueError) as exc:
            raise HarnessError("repo_profile_onboarding_failed", f"Could not store the profile: {exc}", run_id=run_id) from exc
        flow.save(status="approved", stored_version=row["version"], approved_by=approved_by, approved_at=row["created_at"],
                  last_error=None)
        return flow.response()


def _commit(repo: Path, branch: str) -> str:
    for name in (f"origin/{branch}", branch):
        try:
            return _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}").strip()
        except _FAILURES:
            continue
    raise HarnessError("repo_profile_check_invalid", f"{repo} is not a Git repository with a branch {branch!r}.")


def _address(repo: Path) -> str:
    try:
        return _git(repo, "remote", "get-url", "origin").strip()
    except _FAILURES:
        return repo.as_posix()


class _Onboarding:
    """Một lần nhận diện: thư mục, sổ ghi và phiên Codex của nó."""

    def __init__(self, settings: Settings, run_id: str):
        self.settings, self.run_id = settings, run_id
        self.store = RuntimeStore(repo_root=settings.repo_root, runtime_root=settings.runtime_root)
        self.path = self.store.run_dir(run_id) / RECORD
        self.root = self.store.run_dir(run_id) / "repo"
        self.folder = self.root / writer.FOLDER
        self.record: dict[str, object] = {}

    @contextmanager
    def locked(self):
        with self.store.run_lock(self.run_id):
            bind_current_run(self.run_id)
            yield

    def load(self, status: str) -> dict[str, object]:
        try:
            self.record = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise HarnessError("run_not_found", "Onboarding not found.", run_id=self.run_id) from exc
        if self.record["status"] != status:
            raise HarnessError("repo_profile_not_ready", f"This onboarding is {self.record['status']}, not {status}.", run_id=self.run_id)
        return self.record

    def save(self, **changes) -> None:
        self.record.update(changes, updated_at=utc_now_iso())
        self.store._write_json(self.path, self.record)

    @contextmanager
    def failing_to(self, status: str, before: dict[str, object] | None = None):
        """Lỗi giữa chừng thì ghi lại lý do; `before` là sổ ghi lúc chưa làm, để chủ dự án gửi lại được."""

        try:
            yield
        except _FAILURES as exc:
            error = exc if isinstance(exc, HarnessError) else HarnessError("repo_profile_onboarding_failed", str(exc), run_id=self.run_id)
            rounds = self.record["rounds"]
            self.record = before or self.record
            self.save(status=status, step=None, rounds=rounds, last_error={"error_code": error.error_code, "message": error.message})
            raise error from exc

    def response(self) -> dict[str, object]:
        record = self.record
        text = {"waiting_approval": "Hồ sơ đã chạy thử đạt; chờ chủ dự án đọc và duyệt.",
                "failed": f"Hồ sơ vẫn sai sau {MAX_REPAIRS} lần sửa.",
                "approved": f"Đã lưu hồ sơ bản {record.get('stored_version')}; run mới của repo sẽ dùng bản này."}
        return {"ok": record["status"] != "failed", "run_id": self.run_id, "status": record["status"], "questions": record["questions"],
                "problems": record["rounds"][-1]["problems"] if record["rounds"] else [],
                "missing_for_run": (record["report"] or {}).get("missing_for_run"), "record": self.store.relative(self.path),
                "summary_for_user": text[record["status"]]}

    def prepare(self, repo: Path, commit: str) -> None:
        """Chép repo cho agent đọc, và để sẵn những gì máy liệt kê được cùng lệnh tự kiểm."""

        self.save()
        _git(repo, "clone", "--quiet", "--no-checkout", str(repo), str(self.root))
        _git(self.root, "checkout", "--quiet", "--detach", commit)
        _git(self.root, "remote", "remove", "origin")  # agent chỉ làm việc trong bản chép này
        with (self.root / ".git/info/exclude").open("a", encoding="utf-8") as handle:
            handle.write("\n/docs/sdlc-local/\n")
        tracked = self._tracked()
        found = scan(self.root, tracked)
        require_check_tools(self.settings, database=bool(found["signs"]["database"]), sandbox=True)
        self.folder.mkdir(parents=True)
        for name, text in ((writer.SCAN, json.dumps(found, ensure_ascii=False, indent=1)), (writer.FILES, "\n".join(tracked)),
                           (writer.CHECK, _CHECK_SCRIPT.format(source=str(Path(__file__).resolve().parents[3])))):
            (self.folder / name).write_text(text + "\n", encoding="utf-8")

    def _tracked(self) -> list[str]:
        return [path for path in _git(self.root, "ls-files", "-z").split("\0") if path]

    def prove(self, task: str, kind: str) -> None:
        """Agent viết, Harness chạy thử; sai thì trả lại đúng việc sai, tới khi đạt hoặc hết lần sửa."""

        passed = None  # bản đạt gần nhất: (hồ sơ, câu hỏi, báo cáo)
        for _ in range(MAX_REPAIRS + 1):
            self.save(step="write")
            started, reply = utc_now_iso(), self._turn(task)
            if changed := _git(self.root, "status", "--porcelain"):  # hồ sơ phải đúng với repo như nó vốn có
                _git(self.root, "reset", "--quiet", "--hard")
                _git(self.root, "clean", "--quiet", "-fd")
            profile, questions, problems = read_draft(self.folder, self.root, self._tracked())
            report = None
            if passed and profile and not problems and profile.digest == passed[0].digest:
                passed = (profile, questions, passed[2])  # agent giữ nguyên hồ sơ đã đạt, nên không phải thử lại
            elif not problems:
                check_id = _free_id("check")
                self.save(step="check", check_id=check_id)
                report = check_repo_profile(self.settings, repo=Path(self.record["repo"]), profile=profile,
                                            ref=self.record["commit"], run_id=check_id)
                problems = [(row["function"], f"{row['check']}\n{row.get('detail', '')}".strip()) for row in report["rows"]
                            if row["status"] == "failed"]
            self.record["rounds"].append({
                "kind": kind, "started_at": started, "finished_at": utc_now_iso(), "answer": reply.completion.content,
                "usage": reply.completion.usage, "profile": profile and profile.to_dict(), "questions": questions,
                "problems": [{"job": job, "problem": problem} for job, problem in problems],
                "report": report and report["report"], "test_first": report and report["test_first"], "undone_edits": changed,
            })
            first_pass = not problems and passed is None
            if not problems and report:
                passed = (profile, questions, report)
            if not problems and not (first_pass and profile.unit and not report["test_first"]):
                break
            # Hồ sơ đạt nhưng mất bước viết test trước code: cho agent một lần xem lại bộ đổi, có khi repo dùng được.
            task = writer.repair_packet(problems or [("unit", note) for note in report["notes"] if note.startswith(LOST_TEST_FIRST)])
            kind = "repair"
        if passed is None:
            self.save(status="failed", step=None, questions=questions)
            return
        profile, questions, report = passed
        self.save(status="waiting_approval", step=None, profile=profile.to_dict(), questions=questions, report=report)

    def _turn(self, task: str):
        settings = self.settings
        worker = CodexWorker(settings, run_id=self.run_id, model=settings.phase_codex_model, effort=settings.phase_codex_effort,
                             reviewer_model=settings.phase_codex_reviewer_model, reviewer_effort=settings.phase_codex_reviewer_effort,
                             repo_known=False)
        for blocked in range(_BLOCKED_RETURNS + 1):
            try:
                reply = worker.turn(role="repo-profile", root=self.root, task=task, timeout=settings.hoc_turn_timeout)
            except HarnessError as exc:
                if exc.error_code != "hoc_forbidden_command" or blocked == _BLOCKED_RETURNS:
                    raise
                task = (f"The Harness stopped one of your commands as it started.\n{exc.message}\nDo not run it again. Continue the "
                        "same task without it.")
                continue
            if reply.outside:
                raise HarnessError("repo_profile_agent_failed", f"The agent edited files outside its folder: {', '.join(reply.outside)}",
                                   run_id=self.run_id)
            return reply
