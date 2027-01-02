from pathlib import Path

from sdlc_harness.repo_context.landscape import _literal_route_anchors, after_mount_middleware
from sdlc_harness.repo_context.manifests import package_workspaces


def test_api_routes_carry_the_prefix_of_every_router_mount(tmp_path: Path) -> None:
    root = tmp_path
    api = root / "apps/api/src"
    (api / "routes").mkdir(parents=True)
    (api / "app.ts").write_text(
        'import articles from "./routes/articles.js";\n'
        'import { userRoutes as users } from "./routes/users";\n'
        "export function createApp() {}\n"
        'app.get("/health", async () => ({}));\n'
        "app.get(HEALTH_ENDPOINT, health);\n"
        'app.use("/api/articles", articles);\n'
        'app.register(users, { prefix: "/api/users" });\n',
        encoding="utf-8",
    )
    (api / "routes/articles.ts").write_text(
        'import comments from "./comments";\n'
        "const router = Router();\n"
        'router.get("/", list);\n'
        "router.put('/:slug', update);\n"
        'router.use("/:slug/comments", comments);\n'
        "export default router;\n",
        encoding="utf-8",
    )
    (api / "routes/comments.ts").write_text(
        'const router = Router();\nrouter.delete("/:id", remove);\nexport default router;\n',
        encoding="utf-8",
    )
    (api / "routes/users.ts").write_text(
        'export async function userRoutes(fastify) {\n  fastify.post("/login", login);\n}\n',
        encoding="utf-8",
    )
    # Request calls in tests are not route registrations.
    (api / "routes/articles.test.ts").write_text('agent.get("/not-a-route");\n', encoding="utf-8")

    sources = {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
               for p in api.rglob("*.ts") if not p.name.endswith(".test.ts")}
    anchors = _literal_route_anchors(sources, component_id="api")
    routes = sorted((item["path"], item["symbol"]) for item in anchors)
    assert routes == [
        ("apps/api/src/app.ts", 'GET "/health"'),
        ("apps/api/src/routes/articles.ts", 'GET "/api/articles"'),
        ("apps/api/src/routes/articles.ts", "PUT '/api/articles/:slug'"),
        ("apps/api/src/routes/comments.ts", 'DELETE "/api/articles/:slug/comments/:id"'),
        ("apps/api/src/routes/users.ts", 'POST "/api/users/login"'),
    ]


def _routes(sources: dict[str, str]) -> list[str]:
    return sorted(item["symbol"].replace('"', "") for item in _literal_route_anchors(sources, component_id="api"))


def test_each_router_of_a_file_keeps_its_own_prefix() -> None:
    """Theo kiểu viết của flowsketch: gắn router không kèm đường dẫn, kiểu TypeScript trước dấu ngoặc, hai router một file."""

    sources = {
        "server/index.ts": 'import { apiRouter } from "./router";\nimport { sharedRouter } from "./sharing";\n'
                           'app.use("/api", createLimiter());\napp.all("/api/auth/*splat", handler);\n'
                           'app.use("/api/shared", limit, sharedRouter);\napp.use("/api", apiRouter);\n',
        "server/auth.ts": "export function requireAuth(req, res, next) { next(); }\n",
        "server/router.ts": 'import { requireAuth } from "./auth";\nimport { sharingRouter } from "./sharing";\n'
                            "export const apiRouter = Router();\napiRouter.use(requireAuth);\n"
                            "apiRouter.put<{ id: string }, unknown, Body>(\n  \"/diagrams/:id\", update);\n"
                            "apiRouter.use(sharingRouter);\n",
        "server/sharing.ts": "export const sharingRouter = Router();\nexport const sharedRouter = Router();\n"
                             'sharingRouter.post("/diagrams/:id/share", share);\nsharedRouter.get("/:token", read);\n',
    }
    assert _routes(sources) == ["ALL /api/auth/*splat", "GET /api/shared/:token", "POST /api/diagrams/:id/share",
                                "PUT /api/diagrams/:id"]


def test_a_router_is_followed_through_barrels_factories_and_the_same_file() -> None:
    sources = {
        "api/app.ts": 'import { users, createTags } from "./routes";\nconst admin = Router();\nadmin.get("/stats", stats);\n'
                      'app.use("/admin", admin);\napp.use("/users", users);\napp.use("/tags", createTags(db));\n',
        "api/routes/index.ts": 'export { default as users } from "./users";\nexport { createTags } from "./tags";\n',
        "api/routes/users.ts": 'const router = Router();\nrouter.get("/", list);\nexport default router;\n',
        "api/routes/tags.ts": 'export function createTags(db) {\n  const tags = Router();\n  tags.get("/", list);\n  return tags;\n}\n',
    }
    assert _routes(sources) == ["GET /admin/stats", "GET /tags", "GET /users"]


def test_an_error_handler_after_a_router_is_found_when_the_router_has_no_path(tmp_path: Path) -> None:
    sources = {
        "app.ts": 'import { api } from "./api";\nimport { onError } from "./errors";\napp.use("/api", api);\napp.use(onError);\n',
        "api.ts": 'import { folders } from "./folders";\nimport { tags } from "./tags";\napi.use(folders);\napi.use(tags);\n'
                  "export { api };\n",
        "folders.ts": 'folders.get("/folders", list);\nexport { folders };\n',
        "tags.ts": 'tags.get("/tags", list);\nexport { tags };\n',
        "errors.ts": "export function onError(err, req, res, next) {}\n",
    }
    for path, text in sources.items():
        (tmp_path / path).write_text(text, encoding="utf-8")
    found = after_mount_middleware(tmp_path, files=["folders.ts"], source_files=list(sources))
    assert {path: [row["path"] for row in rows] for path, rows in found.items()} == {"folders.ts": ["errors.ts"]}


def test_packages_are_found_wherever_the_repo_keeps_them(tmp_path: Path) -> None:
    for folder in ("", "client", "services/users", "packages/db", "node_modules/left-pad", "client/dist", ".cache/x"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / "package.json").write_text('{"name": "x"}', encoding="utf-8")
    assert [row["manifest"] for row in package_workspaces(tmp_path)] == [
        "package.json", "client/package.json", "packages/db/package.json", "services/users/package.json"]
