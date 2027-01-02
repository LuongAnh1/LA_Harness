"""Repository facts for the H-OC Phase 3 Plan graph, read from a small temporary workspace (no LLM)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from sdlc_harness.agents.plan.task_graph import classify_edges
from sdlc_harness.profiles import get_repo_profile
from sdlc_harness.repo_context.plan_facts import RepoFacts, build_repo_facts, design_rules, is_barrel, repo_facts_for_profile

MANIFESTS = {
    "package.json": {
        "name": "root",
        "workspaces": ["apps/*", "packages/*"],
        "scripts": {"db:smoke": "npm run smoke --workspace @t/db", "test:e2e": "playwright test"},
    },
    "apps/api/package.json": {"name": "@t/api", "dependencies": {"@t/db": "*", "@t/contracts": "*"}},
    "apps/web/package.json": {"name": "@t/web", "dependencies": {"@t/contracts": "*"}},
    "packages/db/package.json": {"name": "@t/db", "main": "src/index.ts", "scripts": {"smoke": "tsx src/smoke.ts"}},
    "packages/contracts/package.json": {"name": "@t/contracts", "main": "src/index.ts"},
}
FILES = {
    "packages/db/prisma/schema.prisma": "model Thing { id String @id }\n",
    "packages/db/src/index.ts": (
        "// barrel\n"
        'export { default as readThing } from "./read";\n'
        'export type { Row } from "./types";\n'
    ),
    "packages/db/src/read.ts": "export default async function readThing() {}\n",
    "packages/db/src/types.ts": "export type Row = { id: string };\n",
    "packages/db/src/smoke.ts": 'import { readThing } from "./index";\nreadThing();\n',
    "packages/contracts/src/index.ts": "export interface Thing { id: string }\n",
    "apps/api/src/app.ts": (
        'import thingsRouter from "./routes/things";\n'
        'import errorHandler from "./middleware/errorHandler";\n'
        'app.use("/api/things", thingsRouter);\n'
        "app.use(errorHandler);\n"
    ),
    "apps/api/src/routes/things.ts": (
        'import { getThing } from "../controllers";\n'
        'router.get("/:id", getThing);\n'
        "export default router;\n"
    ),
    "apps/api/src/controllers/index.ts": 'export { getThing } from "./getThing";\n',
    "apps/api/src/controllers/getThing.ts": (
        'import { readThing } from "@t/db";\n'
        'import type { Thing } from "@t/contracts";\n'
        "export async function getThing() {}\n"
    ),
    "apps/api/src/middleware/errorHandler.ts": "export default function errorHandler(err, _req, res) {}\n",
    "tests/e2e/things.spec.ts": "test('x', async () => {});\n",
    # Existing tests: one imports a name, one only mocks a module, one e2e spec, one touches no unit.
    "apps/api/src/controllers/getThing.test.ts": 'import { getThing } from "./getThing";\ntest("x", () => getThing());\n',
    "apps/api/src/controllers/handler.test.ts": 'vi.mock("../middleware/errorHandler");\ntest("y", () => {});\n',
    "tests/e2e/extra.spec.ts": 'import type { Thing } from "@t/contracts";\ntest("z", async () => {});\n',
    "apps/web/src/lonely.test.ts": 'test("w", () => {});\n',
}
UNITS = {
    "U-1": ["packages/db/prisma/schema.prisma"],
    "U-2": ["packages/contracts/src/index.ts"],
    "U-3": ["packages/db/src/read.ts", "packages/db/src/index.ts"],
    "U-4": ["apps/api/src/controllers/getThing.ts"],
    "U-5": ["apps/api/src/middleware/errorHandler.ts"],
    "U-6": ["packages/db/src/smoke.ts"],
    "U-7": ["tests/e2e/things.spec.ts"],
    "U-8": ["apps/api/src/controllers/newThing.ts (new)"],
}


class PlanFactsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for path, payload in MANIFESTS.items():
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_text(json.dumps(payload), encoding="utf-8")
        for path, text in FILES.items():
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            (self.root / path).write_text(text, encoding="utf-8")
        self.facts = build_repo_facts(
            self.root,
            UNITS,
            component_roots={"api": ["apps/api/src"], "database": ["packages/db/src", "packages/db/prisma"],
                             "contracts": ["packages/contracts/src"], "e2e": ["tests/e2e"]},
            protected_paths=["package.json"],
            stage_argvs=[(("npm", "run", "db:smoke"), "."), (("npm", "run", "test:e2e"), ".")],
            generate_triggers=["packages/db/prisma/schema.prisma"],
            test_suffixes=(".test.ts", ".test.tsx", ".spec.ts"),
            schema_roots=["packages/db/prisma/"],
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_packages_and_imports_come_from_the_manifests(self) -> None:
        self.assertEqual(self.facts.package_dirs, ("", "apps/api", "apps/web", "packages/contracts", "packages/db"))
        self.assertEqual(self.facts.imports["apps/api"], frozenset({"apps/api", "packages/db", "packages/contracts"}))
        self.assertEqual(self.facts.imports["apps/web"], frozenset({"apps/web", "packages/contracts"}))
        self.assertEqual(self.facts.package_of("apps/api/src/app.ts"), "apps/api")
        self.assertEqual(self.facts.package_of("tests/e2e/things.spec.ts"), "")

    def test_generated_code_consumers_and_check_files(self) -> None:
        self.assertEqual(self.facts.generate_inputs, frozenset({"packages/db/prisma/schema.prisma"}))
        self.assertEqual(self.facts.generated_consumers, frozenset({"packages/db", "apps/api"}))
        # smoke.ts through `npm run db:smoke` -> `npm run smoke --workspace @t/db` -> `tsx src/smoke.ts`
        self.assertEqual(self.facts.check_files, frozenset({"packages/db/src/smoke.ts", "tests/e2e/things.spec.ts"}))

    def test_design_and_plan_read_the_same_places_from_the_profile(self) -> None:
        profile = get_repo_profile("typescript_fullstack_v1")
        rules = design_rules(profile, {"api": ["apps/api/src"], "contracts": ["packages/contracts/src"]})
        facts = repo_facts_for_profile(self.root, {}, profile=profile)
        self.assertEqual(rules["unit_folders"], facts.to_dict()["unit_folders"])
        self.assertEqual(rules["unit_folders"]["packages/contracts/src"], [".test.ts"])
        self.assertEqual(rules["editable_roots"], ["apps/api/src", "packages/contracts/src"])
        self.assertIn("package.json", rules["protected_paths"])

    def test_barrels(self) -> None:
        self.assertEqual(self.facts.barrels, frozenset({"packages/db/src/index.ts"}))
        self.assertTrue(is_barrel('export * from "./a";\n/* c */ export { b as c } from "./b";'))
        self.assertFalse(is_barrel('export { a } from "./a";\nexport const b = 1;'))
        self.assertFalse(is_barrel(""))

    def test_reliance_candidates_follow_runtime_imports_to_the_mounting_router(self) -> None:
        pairs = {(c["from"], c["to"]) for c in self.facts.reliance_candidates}
        # controller -> barrel -> router mounted by app.ts before errorHandler; the db read is imported at runtime too
        self.assertEqual(pairs, {("U-3", "U-5"), ("U-4", "U-5")})
        evidence = next(c for c in self.facts.reliance_candidates if c["from"] == "U-4")["evidence"][0]
        self.assertEqual(evidence["registered_by"], "apps/api/src/app.ts")
        self.assertEqual(evidence["middleware"], "errorHandler")
        self.assertEqual(evidence["mounted_file"], "apps/api/src/routes/things.ts")

    def test_existing_tests_are_attached_to_the_units_they_import_or_mock(self) -> None:
        self.assertEqual(
            list(self.facts.tests),
            [
                {"path": "apps/api/src/controllers/getThing.test.ts", "units": ["U-4"], "check": False},
                {"path": "apps/api/src/controllers/handler.test.ts", "units": ["U-5"], "check": False},
                {"path": "tests/e2e/extra.spec.ts", "units": ["U-2"], "check": True},
            ],
        )  # unit files (things.spec.ts, smoke.ts) and tests touching no unit are left out
        self.assertEqual(self.facts.check_roots, ("tests/e2e",))

    def test_round_trip(self) -> None:
        self.assertEqual(self.facts.schema_roots, ("packages/db/prisma",))
        self.assertEqual(RepoFacts.from_dict(self.facts.to_dict()).to_dict(), self.facts.to_dict())


# One package.json for the whole repo: the server draws with a module of the web code, the web code only calls the API.
ONE_PACKAGE = {
    "package.json": json.dumps({"name": "one", "dependencies": {"express": "5", "@ui/kit": "1"}}),
    "prisma/schema.prisma": "model Thing { id String @id }\n",
    "shared/types.ts": "export interface Thing { id: string }\n",
    "server/router.ts": (
        'import express from "express";\nimport type { Thing } from "../shared/types.js";\n'
        'const draw = await import("../src/lib/draw.js");\n'
    ),
    "server/access.test.ts": 'import type { Thing } from "../shared/types.js";\n',
    "src/lib/draw.ts": "export const draw = 1;\n",
    "src/lib/draw.test.ts": 'import { router } from "../../server/router";\nimport { draw } from "./draw";\n',
    "src/Page.tsx": 'import { Button } from "@ui/kit";\nimport type { Thing } from "../shared/types";\n// from "../server/router"\n',
}
ONE_PACKAGE_COMPONENTS = {
    "api": ["server"], "web": ["src"], "shared": ["shared"], "database": ["prisma"], "e2e": ["e2e"],
}
ONE_PACKAGE_UNITS = {
    "U-1": ["prisma/schema.prisma"], "U-2": ["shared/types.ts"], "U-3": ["server/router.ts"], "U-4": ["src/Page.tsx"],
    "U-5": ["src/lib/draw.ts"], "U-6": ["server/limits.ts (new)"],
}


def one_package_facts(root: Path, files: dict[str, str], components: dict[str, list[str]]) -> RepoFacts:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return build_repo_facts(root, ONE_PACKAGE_UNITS, component_roots=components, test_suffixes=(".test.ts", ".spec.ts"),
                            generate_triggers=["prisma/schema.prisma"])


def test_components_of_one_package_are_told_apart_by_their_imports(tmp_path) -> None:
    facts = one_package_facts(tmp_path, ONE_PACKAGE, ONE_PACKAGE_COMPONENTS)
    assert facts.package_dirs == ("",)  # the web package the UX stage serves is still the whole repo
    assert facts.imports["src"] == {"", "src", "shared"}  # neither the test nor the comment makes it import the server
    assert facts.imports["server"] == {"", "server", "shared", "src"}
    uses = {"U-3": ["U-1", "U-2", "U-5"], "U-4": ["U-2", "U-3", "U-6"]}
    trace = {"units": [{"id": unit, "kind": "endpoint" if unit == "U-3" else "other", "files": files,
                        "uses": uses.get(unit, [])} for unit, files in ONE_PACKAGE_UNITS.items()]}
    kinds = {(edge["from"], edge["to"]): edge["type"] for edge in classify_edges(trace, facts)}
    assert kinds == {("U-3", "U-1"): "build", ("U-3", "U-2"): "import", ("U-3", "U-5"): "import",
                     ("U-4", "U-2"): "import", ("U-4", "U-3"): "http",
                     ("U-4", "U-6"): "import"}  # the page's first import from the server, which is no endpoint
    assert [(row["path"], row["units"]) for row in facts.tests] == [
        ("server/access.test.ts", ["U-2"]), ("src/lib/draw.test.ts", ["U-3", "U-5"])]
    assert RepoFacts.from_dict(facts.to_dict()) == facts


def test_a_path_alias_may_lead_to_any_component(tmp_path) -> None:
    files = {**ONE_PACKAGE, "src/Page.tsx": 'import { router } from "@/server/router";\n'}
    facts = one_package_facts(tmp_path, files, ONE_PACKAGE_COMPONENTS)
    assert "server" in facts.imports["src"] and "src" not in facts.imports["shared"]


def test_a_package_with_one_component_keeps_its_own_tests(tmp_path) -> None:
    facts = one_package_facts(tmp_path, ONE_PACKAGE, {"api": ["server"], "e2e": ["e2e"]})
    assert facts.code_dirs == () and facts.imports == {"": {""}}
    assert [row["path"] for row in facts.tests] == ["server/access.test.ts"]


if __name__ == "__main__":
    unittest.main()
