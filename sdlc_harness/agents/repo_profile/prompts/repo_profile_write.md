# Write the profile of this repository

The Harness will build features in this repository. It does the same jobs in every repository: install, check types, run
unit tests, prepare a database, start the app, run browser tests. Only the commands differ. Read this repository and write
down its commands in one JSON file, the profile.

After your turn the Harness tries the profile on a clean copy: it runs every command, then plants mistakes and expects the
right check to turn red. A guess that looks right but is wrong costs a repair round, so read the files that decide.

## How to work

- The repository is your working directory. `{{SCAN_REF}}` lists what a machine found in it: signs for each job, config
  files, scripts and dependencies. `{{FILES_REF}}` lists every tracked file. Start there.
- Nothing is installed here and you have no network. Do not install, build, test or start anything. Read files.
- Stay inside this repository. Do not look for other copies of it, or for profiles of other repositories, on this machine.
- Write only the files under "What to write". Do not change the repository.
- The commands will run on {{PLATFORM}}. Each command is a list of arguments and does not go through a shell, so `&&`, `$VAR`,
  globs and `NAME=value cmd` do not work. When a script needs such a shell, call the program it wraps and put the variables
  in `env`.
- `npx` must be followed by `--no-install`.
- Commands see a small fixed environment that always has `CI=1`, not the owner's variables. A variable the repository needs
  goes in `env` with a value that is only good for tests. Never write a real secret. If the repository cannot run without a
  real one, ask.

## What to write

1. `{{PROFILE_REF}}`: the profile.
2. An adapter `{{FOLDER_REF}}/<name>.py`, unless a built-in adapter fits (see "Unit test results").
3. `{{QUESTIONS_REF}}`: a JSON list of what you are not sure about, or `[]`.

A question looks like this; the profile already follows `assumed`:

```json
[{"id": "Q-1", "job": "database", "question": "…", "assumed": "…"}]
```

Ask when files disagree, when a value is not in the repository, or when two readings are possible and the owner knows which
one is right. Do not ask about what the files settle. An assumption that you do not mention here and that turns out wrong is
worse than a question. Write `question`, `assumed` and every `reason` in simple Vietnamese: the owner reads them.

## The profile

An example for an imaginary repository; use its shape, not its values:

```json
{
  "schema": "repo_profile_v1",
  "id": "library_v1",
  "language": "typescript_v1",
  "components": [
    {"component_id": "api", "editable_roots": ["server/src"]},
    {"component_id": "web", "editable_roots": ["ui/src"]},
    {"component_id": "database", "editable_roots": ["server/migrations"]},
    {"component_id": "e2e", "editable_roots": ["ui/browser"]}
  ],
  "protected_paths": ["server/generated"],
  "required_paths": ["package.json", "server", "ui"],
  "install": {"run": ["yarn", "install", "--frozen-lockfile"], "timeout": 600, "trigger": "yarn.lock",
              "inputs": ["yarn.lock"], "evidence": ["yarn.lock"]},
  "generate": {"status": "not_needed", "reason": "Repo không sinh mã."},
  "static_check": {"run": ["yarn", "types"], "timeout": 180, "evidence": ["package.json", "tsconfig.json"]},
  "unit": {
    "run": ["yarn", "unit"], "timeout": 300,
    "run_all": ["yarn", "unit", "--report", "{report}"],
    "run_file": ["yarn", "unit", "--report", "{report}", "{file}"],
    "adapter": "library_adapter.py", "suffixes": [".check.ts"],
    "folders": {"server/src": [".check.ts"], "ui/src": [".check.ts"]}, "env": {"SESSION_KEY": "test-only"},
    "evidence": ["package.json"],
    "samples": {"folder": "server/src", "passed": "…{name}…", "failed": "…{name}…", "skipped": "…{name}…",
                "syntax": "…", "missing_file": "…{missing}…", "setup": "…", "empty": "…"}
  },
  "database": {
    "image": "postgres:16-alpine", "env": {"PG_URL": "{database_url}"},
    "migrate": {"run": ["yarn", "migrate"], "timeout": 180, "cwd": "server"},
    "seed": ["yarn", "fill"], "schema_root": "server/migrations", "schema_suffixes": [".sql"],
    "sample_accounts": {"table": "members", "fields": ["login"]},
    "evidence": ["server/package.json"]
  },
  "checks": [{"id": "web_build", "run": ["yarn", "build"], "timeout": 300, "evidence": ["package.json"]}],
  "app": {
    "api_url": "http://127.0.0.1:{api_port}", "web_url": "http://127.0.0.1:{web_port}",
    "processes": [
      {"name": "api", "run": ["yarn", "serve"], "cwd": "server",
       "env": {"PORT": "{api_port}", "PG_URL": "{database_url}"}, "ready": "{api_url}/ping"},
      {"name": "web", "run": ["yarn", "ui", "--port", "{web_port}"], "env": {"API_BASE": "{api_url}"}, "ready": "{web_url}"}
    ],
    "evidence": ["package.json", "server/src/main.ts"]
  },
  "browser_tests": {"run": ["yarn", "browser"], "timeout": 600, "folder": "ui/browser", "config": "ui/playwright.config.ts",
                    "suffixes": [".spec.ts"], "ports": {"api_port": 8080, "web_port": 5000}, "evidence": ["package.json"]}
}
```

Rules for every job:

- A job the repository does not need: `{"status": "not_needed", "reason": "…"}`. A job the Harness needs but the repository
  cannot do yet: `{"status": "missing", "reason": "…"}`. The Harness needs all of them except `generate` and `checks`. Never
  invent a command to fill a gap, and do not add files to the repository to make one work.
- `evidence` names the repository files that show the commands are right.
- Paths are relative to the repository, with `/`. `timeout` is in seconds; be generous, the machine may be slow.
- `cwd` and `env` are optional in every command. Placeholders such as `{api_port}` work only where this text names them.

### The parts of the repository

- `language`: `typescript_v1` is the only one supported.
- `components`: every part where a feature may need changes. `editable_roots` are folders, not files: the highest folder of the
  part that holds only product source, without listing what is below it. A folder that also holds `package.json`, a lockfile
  or tool configuration is too high. Use the ids `api` for the server code with the HTTP routes, `web` for the browser app,
  `database` for schema, migrations, seed and a separate package of database code, and `e2e` for the browser tests. Database
  code inside the server's source folder stays with `api`. Any other part, such as a shared package, is a component with its
  own name.
- `protected_paths`: files a coding agent must not change. The Harness adds config files and evidence by itself; list only
  others, or `[]`.
- `required_paths`: the files and folders without which this would be another project.

### Install, generate, static check

- `install` starts from a clean clone and must not leave files that `git status` shows. `trigger` is the file that says there
  is something to install, `inputs` the files whose change means installing again.
- `generate` makes code that the other jobs need and that Git does not track, for example a database client. It has the same
  fields as `install`. It is not needed only if `install` already does it for certain.
- `static_check` must check the types of every component, tests included when the repository does so. The Harness plants a
  type error in each component and expects this command to name the file.

### Unit test results

- `run` is the plain command. `run_all` and `run_file` run the same tests and also write a machine-readable report to
  `{report}`; `run_file` runs exactly the one file `{file}`, a path from the repository root. `run_all` must go on after a file that
  fails or does not load, so that no result is lost.
- `suffixes` are the endings of the unit test files.
- `folders` says where a new unit test may go: each folder in which the test command picks up new files, with the endings it
  picks up there. Read the patterns in the runner's configuration, not where tests happen to be: a folder may have none yet,
  and a folder that no pattern covers must be left out, even if it holds product code. Take the editable roots themselves
  when the whole root is covered, never the folder of the browser tests. The Harness puts a test in each and expects it to run.
- Tests that need the database: add `"needs": ["database"]`. They then get a prepared database through `database.env`.
- The built-in adapter `vitest` reads the report of Vitest's `json` reporter. For any other tool, or another report, write an
  adapter.

An adapter is one Python file that uses only the standard library. The Harness runs `python <adapter> <report> <repository
root>` without network or write access, and reads one JSON object from its output:

```json
{"files": [
  {"path": "src/a.test.ts", "tests": [{"name": "adds", "status": "passed"}]},
  {"path": "src/b.test.ts", "tests": [], "load_error": "Cannot find module '../src/extra'", "unresolved": ["src/extra"]}
]}
```

- Every test file of the report appears once, with its path from the repository root and `/` between folders.
- `status` is `passed`, `failed` or `skipped`. `name` contains the title written in the test.
- A file whose code could not be loaded has no tests and a `load_error` with the tool's message.
- `unresolved` lists the files of this repository that the test file imports and that do not exist: the import, resolved
  against the folder of the test file, with or without its extension. Only when that is the reason; a syntax error has none.
- A failed setup step (`beforeAll` and the like) must come out as `failed` tests or as a `load_error`, never as `skipped`. Some
  tools report such tests as skipped and show the failure only elsewhere in the report.
- The Harness refuses results that do not explain the exit code: something must be red exactly when the command failed.

Read the tool's version in the lockfile and write the adapter for the report that version produces.

`samples` are the sources of seven small test files, written the way this repository writes tests. The Harness puts them into
`folder`, one at a time and then together, and compares what your adapter reads with what each file does:

| Sample | Contains |
| --- | --- |
| `passed`, `failed`, `skipped` | one test titled `{name}` that passes, fails on an assertion, or is skipped |
| `syntax` | a test file that cannot be parsed |
| `missing_file` | an import of `./{missing}`, a file that does not exist, and a test that uses it |
| `setup` | a setup step that throws, and one test titled `{name}` |
| `empty` | valid code without any test |

The Harness replaces `{name}` and `{missing}`; other braces in the source stay as they are. The type rules of the repository
apply to the samples too.

### Database

- Only PostgreSQL is supported; the Harness starts an empty server for each run. `image` is the Docker image: the one the
  repository uses, or the version that fits it.
- `env` hands the address `{database_url}` to the repository's code under the names it reads. The commands must use that address
  and nothing else. Check where the code gets it: a `.env` file or a fixed address in a config file must not win.
- `migrate` creates the tables in an empty database. `seed` fills in sample data with the `cwd`, `env` and `timeout` of `migrate`;
  running it twice must not add rows twice. No sample data: `"seed": {"status": "not_needed", "reason": "…"}`.
- `schema_root` and `schema_suffixes` cover every schema file: the one that code is generated from as well as the migrations.
  Take the folder that holds them all.
- `sample_accounts` is optional: the table and columns, by their names in the database, that identify the people in the sample
  data. Never a password or token column.

### Checks

Other checks a change must pass, usually those of the repository's CI: a build, a smoke test. Each has its own `id` in
snake_case, and `"needs": ["database"]` when it uses the database. Leave out what the other jobs already cover and what
needs the network or a secret. The Harness breaks the syntax of the files under the editable roots and tells the owner which
checks still pass, so never take a command that hides errors.

### App

- `processes` start in this order; each must answer at `ready` before the next one starts. `api_url` and `web_url` may contain only
  the two port placeholders, and `web_url` uses `{web_port}`. At least one `ready` address starts with `{api_url}`.
- When one process serves both the pages and the API, it listens on `{web_port}`, and `api_url` is the same as `web_url`.
- `run`, `env` and `ready` may use `{api_port}`, `{web_port}`, `{api_url}`, `{web_url}`, `{database_url}` and `{out_dir}`. The
  Harness picks the ports, and starts several copies at once, so no port, address or output folder may be fixed.
- When the web app is built with the address of the API inside, add `build`, a command that writes to `{out_dir}`, and serve that
  folder. The pages must call exactly the API that was started with them.
- An app without a web page is `missing`.

### Browser tests

- Only Playwright is supported. `run` runs the whole suite and starts the app the way the repository's config says. `folder`
  must be an editable root of the component `e2e`. `suffixes` are only the endings that the config's `testMatch` picks up: the
  Harness plants a test with each of them, and the suite must run it.
- `ports` are the two ports that the config and the tests expect by default. To run single tests, the Harness itself starts the
  app from the `app` section, with `{api_port}` and `{web_port}` set to these numbers.
- The tests must then find the pages at `web_url`, so its host name must be the one the tests open, for example in `baseURL`.
  `localhost` and `127.0.0.1` are not the same: a sign-in accepted on one may be refused on the other.

## Before you reply

Run `python -B {{CHECK_REF}}` from the repository root. It checks the shape of the files and compares the profile with the
repository; it runs none of the commands. Fix what it reports and run it again until it prints OK. Then go through the profile
once more: for each command, which file shows that it is right?

Reply with one short sentence per job on how the repository does it.
