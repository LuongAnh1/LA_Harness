"""Mở các bản ứng dụng riêng để nhiều nhóm QA chạy đồng thời.

Mỗi nhóm dùng một bản database, API và web trên cổng riêng. Cách khởi động dịch vụ
lấy từ mục `app` của hồ sơ repo. `Copies` giữ thông tin kết nối cho từng vai.

    `app_copies` → chuẩn bị database gốc → `pick_ports`
        → `Copies.add` → `start_app` dựng web, `start_processes` mở dịch vụ → `_wait_up` đợi sẵn sàng

Dịch vụ chưa sẵn sàng gây lỗi trước khi agent nhận môi trường. Context manager
thu hồi tiến trình và các tài nguyên đã cấp khi kết thúc."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
from urllib.error import URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen
from uuid import uuid4

from ....core.errors import HarnessError
from ....profiles.repo_profile import App, AppProcess, fill
from ....verification.registry import allowed_environment, resolve_verification_stage_specs
from ....core.process import kill_process_tree, run_bounded
from ....verification.runner import VerificationRunner, run_scoped_env
from ..engine.e2e import database_client, sandbox_browsers

_PREPARATION = ("database_ready", "migrate_and_seed")
_READY_TIMEOUT = 180
_COPY_SQL = r"""
const { Client } = require("pg");
const [action, template, copy] = process.argv.slice(1);
if (!/^[a-z0-9_]+$/.test(template) || !/^[a-z0-9_]+$/.test(copy) || template === copy) throw Error("Invalid database");
const client = new Client({ connectionString: process.env.DATABASE_URL, connectionTimeoutMillis: 5000 });
(async () => {
  await client.connect();
  try {
    await client.query("DROP DATABASE IF EXISTS " + copy + " WITH (FORCE)");
    if (action === "copy") {
      await client.query("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1 AND pid <> pg_backend_pid()", [template]);
      await client.query("CREATE DATABASE " + copy + " TEMPLATE " + template);
    }
    if (action === "fresh") await client.query("CREATE DATABASE " + copy);
  } finally {
    await client.end();
  }
})().catch(error => { console.error(error.code || "", error.message); process.exitCode = 1; });
"""


def _failure(message: str) -> HarnessError:
    return HarnessError("hoc_qa_copy_failed", message)


def _resolve(argv: tuple[str, ...]) -> list[str]:
    program = shutil.which(argv[0])
    if program is None:
        raise _failure(f"{argv[0]} was not found")
    return [program, *argv[1:]]


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:  # in use, or inside a range Windows reserves (WSAEACCES)
            return False
    return True


def pick_ports(run_id: str, count: int, *, free=_port_free) -> list[int]:
    """`count` free ports from a run-derived block (like the run's Postgres port), skipping used or reserved ones."""

    base = 41000 + int(sha256(run_id.encode()).hexdigest(), 16) % 4000 * 4
    ports, port = [], base
    while len(ports) < count:
        if port > 65000:
            raise _failure("No free ports for the QA app copies")
        if free(port):
            ports.append(port)
        port += 1
    return ports


def _wait_up(url: str, process: subprocess.Popen, log: Path, *, timeout: float = _READY_TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise _failure(f"{url} exited before it answered (see {log.name})")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status < 500:
                    return
        except (URLError, OSError):
            pass
        time.sleep(0.5)
    raise _failure(f"{url} did not answer within {timeout:.0f} s (see {log.name})")


def _database(tools: Path, admin: str, action: str, template: str, copy: str) -> None:
    maintenance = urlunsplit(urlsplit(admin)._replace(path="/postgres"))
    result = run_bounded([shutil.which("node") or "node", "-e", _COPY_SQL, action, template, copy], cwd=str(tools),
                          env={**os.environ, "DATABASE_URL": maintenance}, timeout=120)
    if result.returncode:
        raise _failure(f"Could not {action} database {copy}: {(result.stderr or '')[-400:]}")


def recreate_database(tools: Path, admin: str) -> None:
    """Drop the database `admin` names and create it again, empty, for migrations and the seed to fill (owner
    2026-11-30: every QA batch and evidence run starts from them alone; in r4 epoch 4 reviewer g1 read earlier epochs'
    published `qa-draft-only-tag-*` rows as draft-only tags). `tools` is `database_client`."""

    _database(tools, admin, "fresh", "postgres", urlsplit(admin).path.lstrip("/"))


class Copies(dict):
    """{name: copy} of one session; `add(name)` starts one more inside it, which the session also stops and drops
    (owner 2026-11-30: copies grow while groups wait and RAM frees up). One caller adds at a time."""

    def __init__(self, build):
        super().__init__()
        self._build = build

    def add(self, name):
        self[name] = self._build(name)
        return self[name]


def start_processes(stack: ExitStack, root: Path, processes: tuple[AppProcess, ...], values: dict[str, str], *,
                    env: dict[str, str], log_path) -> list[subprocess.Popen]:
    """Start each process and wait until it answers before the next; `stack` stops them."""

    started = []
    for item in processes:
        log = log_path(item.name)
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = stack.enter_context(log.open("wb"))
        process = subprocess.Popen(_resolve(tuple(fill(arg, values) for arg in item.run)), cwd=root / item.cwd,
                                   stdout=handle, stderr=subprocess.STDOUT,
                                   env={**allowed_environment(), **env, **{key: fill(value, values) for key, value in item.env}})
        stack.callback(_stop, process)
        _wait_up(fill(item.ready, values), process, log)
        started.append(process)
    return started


def start_app(stack: ExitStack, root: Path, app: App, *, name: str, env: dict[str, str],
              database_url: str, ports: tuple[int, int], out_dir: Path, log_path):
    """Build the web against its own API, start the app and wait until it answers; `stack` stops it.
    Returns (api_url, web_url, processes). `log_path(name)` names the log of each process of the profile."""

    values = app.values(api_port=ports[0], web_port=ports[1], database_url=database_url, out_dir=out_dir)
    stack.callback(shutil.rmtree, out_dir, True)
    if app.build:
        built = run_bounded(
            _resolve(tuple(fill(arg, values) for arg in app.build.run)), cwd=str(root / app.build.cwd),
            timeout=app.build.timeout,
            env={**allowed_environment(), **env, **{key: fill(value, values) for key, value in app.build.env}},
        )
        if built.returncode:
            raise _failure(f"The web build for {name} failed: {(built.stderr or built.stdout or '')[-600:]}")
    processes = start_processes(stack, root, app.processes, values, env=env, log_path=log_path)
    return values["api_url"], values["web_url"], processes


@contextmanager
def app_copies(root: Path, roles: list[str], *, store, run_id: str, verification_policy):
    """Yield Copies {role: {"env", "admin_url", "api_url", "web_url"}} while one app copy per role runs; `add` starts
    another. A copy is made from the run's database, which must have no other connection then (the copy SQL ends
    them), so no service may run on the main database during the session."""

    e2e = next(item for item in resolve_verification_stage_specs(verification_policy)
               if item.stage_id == "browser_e2e")
    database = verification_policy.profile.database
    scoped = {**dict(e2e.fixed_env), **run_scoped_env(run_id, database)}
    admin = scoped["DATABASE_URL"]
    tools = database_client(store.runtime_root)
    runner = VerificationRunner()
    for stages in (_PREPARATION[:1], _PREPARATION[1:]):  # the database server up, then migrations and seed
        prepared = runner.run_harness_stages(
            target_path=root, run_id=run_id, verification_policy=verification_policy, stage_ids=stages,
        )
        if prepared.status != "passed":
            raise _failure(f"Preparing the run database failed: {prepared.reason}")
        if stages == _PREPARATION[:1]:
            recreate_database(tools, admin)  # the copies start from migrations and seed alone (owner 2026-11-30)
    browsers = sandbox_browsers(store.runtime_root)
    if browsers is not None:
        scoped["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers)
    template = urlsplit(admin).path.lstrip("/")
    used: set[int] = set()
    with ExitStack() as stack:
        def build(role):
            name = f"{template}_{role.replace('-', '_')}"
            _database(tools, admin, "copy", template, name)
            stack.callback(_database, tools, admin, "drop", template, name)
            copy_admin = urlunsplit(urlsplit(admin)._replace(path=f"/{name}"))
            env = {**scoped, "DATABASE_URL": copy_admin, **database.environment(copy_admin)}
            api_port, web_port = pick_ports(run_id, 2, free=lambda port: port not in used and _port_free(port))
            used.update((api_port, web_port))
            api_url, web_url, _ = start_app(
                stack, root, verification_policy.profile.app, name=role, env=env, database_url=copy_admin, ports=(api_port, web_port),
                out_dir=root / "test-results" / f"hoc-qa-web-{role}",
                log_path=lambda kind: store.artifact_path(run_id, f"hoc_qa_copy_{role}_{kind}_{uuid4().hex}.log"),
            )
            return {"env": {**env, "SDLC_QA_COPY": name}, "admin_url": copy_admin, "api_url": api_url,
                    "web_url": web_url}

        copies = Copies(build)
        for role in roles:
            copies.add(role)
        yield copies


def _stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        kill_process_tree(process)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
