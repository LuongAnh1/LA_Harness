# LA Harness

**Turns a written use case into reviewed, tested code by orchestrating multiple coding agents through requirements, design, planning and execution, with a human approving each stage.**

`Python` · `Codex CLI` · `Git worktrees` · `Docker` · `PostgreSQL` · `Playwright` · `pytest`

Individual university project. I designed and built the orchestration engine, the HTTP API, the ops dashboard and the evaluation. AI coding assistants wrote part of the code; the commit history shows where. The Python packages keep the project's original name, `sdlc_harness`.

![Ops dashboard: the run has stopped and is waiting for the owner to approve the design](assets/ops-approval.png)

*The ops dashboard (Vietnamese UI). The agents have finished the design and the run waits for approval. The first tab lists the decisions the agents made on their own, so the reviewer sees them before approving.*

## The problem

A coding agent can write a feature from one prompt, but it also fills in unclear requirements silently, edits files it should not touch, and reviews its own work. Someone has to split the work, answer questions, check each step and recover when a run fails.

LA Harness moves that coordination into software. The agents write; the harness decides what runs next, what each agent may change, and whether the result is accepted.

## Results

I compared the harness with a developer guiding one agent through prepared step-by-step prompts. Both added the same feature, saving articles as drafts, to [Conduit](https://github.com/realworld-apps/realworld), a full-stack TypeScript app. Both started from the same commit, and the agents were not given the scoring tests.

| | Guided step by step | LA Harness |
| --- | ---: | ---: |
| Acceptance criteria met | 28 / 29 | **29 / 29** |
| Known defects left in the final code (of 10) | 4 | **0** |
| Test cases written by the agents | 26 | **75** |
| Agent processing time | **57 min** | 4 h 47 min |
| Input tokens | **26.4 M** | 143.6 M |

A single prompt with no guidance met 24 of 29. The harness left fewer defects but cost about five times more, and about 70% of its time went to review and repair. This is one feature with one scored run per approach, so it shows a trade-off, not a general benchmark.

## How it works

![Architecture of LA Harness](assets/architecture.png)

1. **Requirements.** One agent turns the use case into acceptance criteria and another reviews them. Open questions go to the owner in one batch.
2. **Design.** The change is split into units, each listing its files, the criteria it serves and the units it depends on.
3. **Plan.** The harness builds a dependency graph and schedules the units across parallel agents.
4. **Execution.** Each agent works in its own Git worktree. Finished commits pass through checks and a merge queue, then integration tests and a final review.

The owner approves the output of every stage. The harness never approves on its own.

## Engineering highlights

- **Dependency-aware scheduling.** The harness groups dependency cycles, tries different sets of shared work to build first, and balances the rest across agents with the longest-processing-time rule. [`task_graph.py`](sdlc_harness/agents/plan/task_graph.py)
- **Merge queue for parallel agents.** Commits are merged one at a time. If a merge conflicts or breaks the checks it is rolled back, and later commits from that agent wait for the fix. [`merge_queue.py`](sdlc_harness/workflows/execution/engine/merge_queue.py)
- **Tests the agent cannot quietly weaken.** Tests written before the code are locked by Git blob hash. Changing one requires a reason and a separate reviewer. [`locked_tests.py`](sdlc_harness/workflows/execution/engine/locked_tests.py)
- **Command rules that parse, not search.** Shell commands are parsed, including nested PowerShell and Bash, so the harness blocks the program being run and ignores the same word inside a string. [`command_rules.py`](sdlc_harness/workers/command_rules.py)
- **Recovery after a crash.** Execution state is rebuilt from an event journal, so a stopped run can continue from recorded work. [`journal.py`](sdlc_harness/workflows/execution/engine/journal.py)
- **Checked by its own tests.** The suite has about 1,390 tests, including a full run with fake agents and tests that enforce the dependency direction between packages. [`tests/`](tests)

## Try it

The end-to-end test runs all four stages with fake agents. It needs only Python 3.12+ and Git, and takes about 30 seconds.

```bash
git clone https://github.com/LuongAnh1/LA_Harness.git
cd LA_Harness
python -m pip install "pytest>=7.4,<9"
python -m pytest tests/workflows/test_fake_chain.py -q
```

To open the dashboard, run `python -m sdlc_server` and go to `http://127.0.0.1:7788`.

A real run also needs a signed-in Codex CLI, Docker, Node.js, Playwright and a target repository. Setup, commands and configuration are in [OPERATIONS.md](OPERATIONS.md) (Vietnamese).

## Repository layout

```text
sdlc_harness/   engine: stages, agents, checks, worktrees, state
sdlc_server/    HTTP API and ops dashboard
sdlc_sync/      Jira and Confluence sync, kept from an earlier version
tests/          tests, grouped by package and stage
fixtures/       sample use cases
```

## Limitations

- Every task goes through the full four stages, which is too expensive for small changes.
- It has been evaluated on one TypeScript application and one coding agent, Codex CLI.
- The scored code was taken after the final review. The later QA stage was not part of that run; it has completed only on an earlier version of the harness.
