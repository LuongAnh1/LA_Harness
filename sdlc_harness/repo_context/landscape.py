"""Xác định đường dẫn route cho Design và thứ tự đăng ký middleware cho Plan.

Design ghép tiền tố nơi gắn router với đường dẫn viết trực tiếp trong mã nguồn.
Plan lần ngược nơi gắn module để tìm middleware đăng ký sau nó mà không chỉ định đường dẫn.

    `_literal_route_anchors` → `_router_mounts` → `_mount_prefixes` → `_join_route` → `_anchor`
    `after_mount_middleware` → `_router_mounts` → `_declared`"""

from __future__ import annotations

import hashlib
from pathlib import Path
import posixpath
import re
from typing import NamedTuple


_NAME = r"[A-Za-z_$][A-Za-z0-9_$]*"
# Any receiver (app, router, plugin instance) registering a literal "/..." path is an HTTP route.
# TypeScript may put types before the arguments: `router.put<{ id: string }>("/:id", update)`.
# shortcut: chained `router.route("/x").get(list)` is not read, add it when a target repo writes routes that way.
_LITERAL_ROUTE = re.compile(
    rf"\b({_NAME})\.(get|post|put|patch|delete|options|head|all)"
    r"\s*(?:<[^()]*?>\s*)?\(\s*([\"'`])(/[^\"'`\n]*)\3"
)
# Routers mounted with or without a prefix: `x.use("/p", auth, router)`, `x.use(router)`, `x.route("/p", router)`.
_ARGUMENT = rf"{_NAME}(?:\.{_NAME})*(?:\([^()]*\))?"
_MOUNT = re.compile(
    rf"(?:\b({_NAME})|\))\s*\.(?:use|route)\s*\(\s*(?:([\"'`])(/[^\"'`\n]*)\2\s*,\s*)?"
    rf"({_ARGUMENT}(?:\s*,\s*{_ARGUMENT})*)\s*,?\s*\)"
)
# `x.register(plugin, { prefix: "/p" })`, `x.register(plugin)`.
_REGISTER = re.compile(
    rf"(?:\b({_NAME})|\))\s*\.register\s*\(\s*({_NAME})\s*"
    r"(?:,\s*\{[^}]*?\bprefix\s*:\s*([\"'`])(/[^\"'`\n]*)\3)?"
)
# The clause excludes quotes so a side-effect import (`import "./x"`) never swallows the next statement.
_RELATIVE_IMPORT = re.compile(r"import\s+(?:type\s+)?([^;\"'`]*?)\s*from\s*[\"'](\.{1,2}/[^\"']+)[\"']")
_MAX_MOUNT_DEPTH = 8
# Middleware registered without a path (`app.use(handler)`), e.g. Express error handlers.
_PATHLESS_USE = re.compile(r"\.use\s*\(\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\)")
_EXPORT_LIST = re.compile(r"export\s*\{([^}]*)\}(?:\s*from\s*[\"'](\.{1,2}/[^\"']+)[\"'])?")
_EXPORT_DEFAULT = re.compile(rf"export\s+default\s+({_NAME})\s*(?:;|\n|$)")


class _Mount(NamedTuple):
    """Một chỗ gắn router. Ví dụ `app.use("/api/shared", sharedRouter)` trong index.ts."""

    parent: str  # index.ts
    receiver: str  # app
    child: str  # sharing.ts
    router: str  # sharedRouter; rỗng khi module con là một hàm nhận app, hoặc hàm tạo router
    prefix: str  # /api/shared; rỗng khi gắn không kèm đường dẫn
    end: int  # vị trí ngay sau lời gọi, để biết cái gì được đăng ký sau nó


def _anchor(kind: str, component_id: str, path: str, *, symbol: str = "") -> dict[str, object]:
    canonical = f"{kind}\0{component_id}\0{path}\0{symbol}".encode("utf-8")
    return {
        "anchor_id": "RLA-" + hashlib.sha256(canonical).hexdigest()[:16],
        "kind": kind,
        "component_id": component_id,
        "path": path,
        "symbol": symbol,
        "evidence_source": "bounded_profile_scan",
    }


def _literal_route_anchors(sources: dict[str, str], *, component_id: str) -> list[dict[str, object]]:
    """Route anchors for literal paths, prefixed by every mount of the router that registers them."""

    mounts, _ = _router_mounts(sources)
    anchors: list[dict[str, object]] = []
    for path, text in sources.items():
        for router, method, quote, route in _LITERAL_ROUTE.findall(text):
            for prefix in sorted(_mount_prefixes(mounts, path, router)):
                full = _join_route(prefix, route)[:160]
                anchors.append(_anchor("api_route", component_id, path, symbol=f"{method.upper()} {quote}{full}{quote}"))
    return anchors


def _router_mounts(sources: dict[str, str]) -> tuple[list[_Mount], dict[str, set[str]]]:
    """Mọi chỗ gắn router, và tên các biến đăng ký route hoặc gắn router trong từng module.

    Một module có thể có hai router gắn ở hai nơi khác nhau, nên phải theo từng biến chứ không theo file."""

    calls, routers = {}, {}
    for path, text in sources.items():
        calls[path] = [(match.group(1) or "", match.group(3) or "", item.strip(), match.end()) for match in _MOUNT.finditer(text)
                       for item in re.sub(r"\([^()]*\)", "", match.group(4)).split(",")]
        calls[path] += [(match.group(1) or "", match.group(4) or "", match.group(2), match.end())
                        for match in _REGISTER.finditer(text)]
        routers[path] = ({call[0] for call in calls[path]} | {row[0] for row in _LITERAL_ROUTE.findall(text)}) - {""}
    mounts = []
    for path, text in sources.items():
        imports = _relative_imports(path, text, sources)
        for receiver, prefix, item, end in calls[path]:
            if item in imports:
                child, name = imports[item]
                if routers[child]:  # module không đăng ký gì thì chỉ là middleware
                    mounts.append(_Mount(path, receiver, child, name if name in routers[child] else "", prefix, end))
            elif item in routers[path] and item != receiver:
                mounts.append(_Mount(path, receiver, path, item, prefix, end))
    return mounts, routers


def _relative_imports(path: str, text: str, sources: dict[str, str]) -> dict[str, tuple[str, str]]:
    """Local binding name -> (repo path of the module that declares it, its name there); only modules in ``sources``."""

    targets: dict[str, tuple[str, str]] = {}
    for clause, spec in _RELATIVE_IMPORT.findall(text):
        target = _resolve_relative(path, spec, sources)
        if not target:
            continue
        default, _, named = clause.partition("{")
        default = default.strip().strip(",").strip()
        names = [(default.removeprefix("* as ").strip(), "" if default.startswith("*") else "default")]
        for item in named.rstrip("}").split(","):
            exported, _, local = item.strip().removeprefix("type ").partition(" as ")
            names.append((local.strip() or exported.strip(), exported.strip()))
        for local, exported in names:
            if re.fullmatch(_NAME, local):
                targets[local] = _declared(target, exported, sources)
    return targets


def _declared(module: str, name: str, sources: dict[str, str]) -> tuple[str, str]:
    """Nơi khai báo thật của một tên được export, kèm tên biến ở đó.

    Đi qua `export { x as name }`, `export { x as name } from "./y"` và `export default x`."""

    for _ in range(_MAX_MOUNT_DEPTH):
        listed = next(((local.strip(), spec) for clause, spec in _EXPORT_LIST.findall(sources[module]) for item in clause.split(",")
                       for local, _, alias in [item.strip().partition(" as ")] if (alias.strip() or local.strip()) == name), None)
        if listed is None:
            default = _EXPORT_DEFAULT.search(sources[module]) if name == "default" else None
            return module, default.group(1) if default else name
        name, spec = listed
        target = _resolve_relative(module, spec, sources) if spec else ""
        if not target:
            return module, name
        module = target
    return module, name


def _resolve_relative(path: str, spec: str, sources: dict[str, str]) -> str:
    stem = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
    stem = re.sub(r"\.(?:m?js|cjs)$", "", stem)  # ESM TypeScript imports "./x.js" for "./x.ts"
    return next(
        (
            candidate
            for candidate in (stem, f"{stem}.ts", f"{stem}.tsx", f"{stem}.mts", f"{stem}/index.ts")
            if candidate in sources
        ),
        "",
    )


def after_mount_middleware(
    target_path: Path, *, files: list[str], source_files: list[str]
) -> dict[str, list[dict[str, object]]]:
    """Middleware that the modules mounting each file (up the mount chain) register without a path
    after that mount, such as Express error handlers: they answer what the mounted code passes on."""

    root = target_path.resolve()
    sources = {
        path: (root / path).read_text(encoding="utf-8", errors="replace")
        for path in source_files
        if path.endswith((".ts", ".tsx", ".mts")) and (root / path).is_file()
    }
    mounts, routers = _router_mounts(sources)
    imports = {path: _relative_imports(path, text, sources) for path, text in sources.items()}
    mounted_by: dict[str, list[tuple[str, int]]] = {}
    for mount in mounts:
        if mount.child != mount.parent:
            mounted_by.setdefault(mount.child, []).append((mount.parent, mount.end))
    result: dict[str, list[dict[str, object]]] = {}
    for start in files:
        found: list[dict[str, object]] = []
        frontier, seen = [start], {start}
        for _ in range(_MAX_MOUNT_DEPTH):
            parents = [item for child in frontier for item in mounted_by.get(child, [])]
            for parent, offset in parents:
                text = sources[parent]
                for use in _PATHLESS_USE.finditer(text, offset):
                    module, name = imports[parent].get(use.group(1), ("", ""))
                    if not module or name in routers[module]:  # a router mounted later is not a middleware
                        continue
                    entry = {
                        "registered_by": parent,
                        "line": text.count("\n", 0, use.start()) + 1,
                        "name": use.group(1),
                        "path": module,
                    }
                    if entry not in found:
                        found.append(entry)
            frontier = [parent for parent, _ in parents if parent not in seen]
            seen.update(frontier)
            if not frontier:
                break
        if found:
            result[start] = found
    return result


def _mount_prefixes(mounts: list[_Mount], path: str, router: str, seen: frozenset[tuple[str, str]] = frozenset()) -> set[str]:
    """Mọi tiền tố của một router, tính từ app xuống. Không ai gắn nó thì tiền tố là rỗng."""

    here = [mount for mount in mounts if mount.child == path]
    here = [mount for mount in here if mount.router == router] or [mount for mount in here if not mount.router or not router]
    if not here or (path, router) in seen or len(seen) >= _MAX_MOUNT_DEPTH:
        return {""}
    return {_join_route(parent, mount.prefix) if mount.prefix else parent for mount in here
            for parent in _mount_prefixes(mounts, mount.parent, mount.receiver, seen | {(path, router)})}


def _join_route(prefix: str, route: str) -> str:
    if prefix in {"", "/"}:
        return route or "/"
    if route in {"", "/"}:
        return prefix.rstrip("/") or "/"
    return f"{prefix.rstrip('/')}/{route.lstrip('/')}"
