# SDLC Harness Working Context

Khi làm việc trong repo này, nói tiếng Việt với chủ dự án, tự xưng là "em" và gọi người dùng là "anh". Giải thích bằng
tiếng Việt đơn giản.

Đọc `docs/viec-dang-lam.md` trước khi bắt đầu và cập nhật file đó sau mỗi phiên. Khi trạng thái chung đổi, cập nhật cả mục
"Session Handoff: SDLC_Harness" của `../Niko_Agent/AGENTS.md`. Không ghi tiến độ, ghi chú báo cáo hay thông tin cá nhân
vào file này vì repo công khai. Các bản cũ ở `docs/archive/AGENTS-harness-*.md`, bằng chứng và số đo ở `docs/`.

## Repo này là gì

- **SDLC_Harness** là workflow execution harness của đồ án: giữ state, artifact, checkpoint, journal và điều khiển agent
  đi từ use case tới code đã kiểm. **Niko_Agent** là lớp hội thoại (Telegram), chỉ gọi Harness qua HTTP và đọc JSON
  trạng thái; việc đưa trạng thái H-OC sang Niko đang hoãn.
- **Chỉ còn H-OC:** Harness điều khiển Codex CLI ở mọi phase. H-API (vòng tool-call qua DeepSeek API) và OpenCode đã
  khai tử (13-12-2026); code cũ còn trong lịch sử git.
- Target thật: `../SDLC_Target_Conduit` (Conduit: Express 5 + Prisma 7 + Postgres, React 19 + Vite). Run dùng worktree
  riêng `../SDLC_Target_Conduit-worktrees/<run_id>` (gọi là H).

```text
UC text
 -> Phase 1 Requirement (markdown_first_v3): draft -> frame check -> agent đề xuất cách chạy, owner chọn -> review -> owner trả lời câu chặn một lượt
    -> answered review -> requirement_trace_v1 -> checkpoint
 -> Phase 2 Design (design_markdown_v1): unit U-n (Files, Serves, Uses), DD-n -> review B' song song, Designer chỉ
    nhận finding blocking -> <= 2 revise -> checkpoint
 -> Phase 3 Plan: DAG task từ Design + repo facts -> base task, nhóm, LPT trên k agent -> một lượt Planner -> checkpoint
    (duyệt Plan = ghim config Phase 4, bắt đầu S0)
 -> Phase 4 H-OC (Codex): S0-S2 base + checkpoint base -> S3 k agent, merge queue sau gate typecheck/unit (mode B;
    mode A: k = 1) -> S4 tích hợp + pipeline -> S5 reviewer-final, mỗi finding có test đỏ rồi xanh
    -> SQ QA theo SC (nhóm <= 3 SC, song song theo RAM đo được, reviewer-qa chấm từng SC/AC)
       hoặc SA nếu run bật luồng nghiệm thu (bộ test nghiệm thu viết mù song song Design, khóa trước Phase 4)
    -> SU UX (tắt mặc định; kiểu review cuối: bản nhẹ, <= 2 vòng): U0 evidence + axe -> U1 reviewer-ux -> U2 agent ux sửa web
       -> U3 journeys + pipeline -> U4 recheck -> ux_evidence_v1.html
    -> S6 báo cáo -> checkpoint cuối -> hoc_execution_approved
```

## Việc đang làm

Ghi chú tiến độ là tài liệu local, không commit:

- `docs/viec-dang-lam.md`: điểm dừng, việc tiếp theo, run đang dừng, lỗi đã biết, việc treo. Đọc trước khi bắt đầu.
- `docs/bao-cao.md`: ghi chú viết báo cáo và quy ước viết. Đọc khi sửa `../bao_cao`.

## Quy tắc của owner

- **Commit và push:** hỏi trước khi commit và trước khi push. Không stage `docs/`, `.runtime/`. Mỗi commit kiểm trong
  worktree sạch bằng `docs/maintenance/a-d-tools/clean_check.sh <tests>`: bản nhanh (import mọi module, `--help` mọi
  script, test phủ phần sửa). Không gọi `clean_check.sh` mà không truyền test (sẽ chạy cả repo).
- **Sửa Harness:** chỉ commit sau khi một run thật chứng minh, `clean_check.sh` xanh và owner duyệt. Tính năng mới chứng
  minh trước bằng test fake LLM. Gỡ rối, xóa code, sắp xếp lại: chứng minh bằng test (+ run fake H-OC khi đụng luồng).
- **Test:** chỉ chạy test phủ phần sửa. Bộ đầy đủ (khoảng 1.320 test, 25–35 phút, chạy ngoài sandbox) chỉ khi sửa
  đường dùng chung và owner muốn, hoặc một lần trước push. Không chạy hai lượt test cùng lúc, kể cả khi một run nền
  hay Codex đang chạy test. Codex chạy lệnh dưới user sandbox `CodexSandboxOffline`, test chậm 2–4 lần: giao Codex chỉ
  chạy test phủ phần sửa.
- **Lượt test dài** (ước trên 10 phút theo thời gian từng test của lần chạy trước: bộ đầy đủ, `clean_check.sh` có
  `tests/execution`, `test_flow_late`, …): người dẫn không tự chạy mà gửi anh lệnh (Git Bash và PowerShell, kèm
  `--durations=25 --junitxml=<file>`) để anh chạy riêng, rồi đọc kết quả anh báo lại (owner 17-12: cùng bộ đầy đủ chạy
  qua công cụ Bash của người dẫn mất 51 phút rồi quá 1 tiếng 36 phút, anh tự chạy mất 34 phút).
- **Run thật:** đọc kết quả từng bước trước bước sau; gặp lỗi đầu vào/đầu ra của Harness thì dừng và báo owner kèm số
  dòng và cách sửa chung. Không bao giờ duyệt checkpoint thay owner; chỉ duyệt khi owner nói rõ "duyệt".
- **Lỗi của agent:** nếu gate hoặc reviewer bắt được thì để Harness xử lý; nếu không bắt được thì đó là lỗi Harness: báo
  và đề xuất cách sửa chung. Không reject tay để lái run.
- **Model và effort (owner 27-12):** run mới dùng `gpt-6-sol` mức `medium` cho mọi vai, cả làm việc lẫn review. Giảm chi phí
  tiếp bằng cách bỏ kiểm lại và dữ liệu thừa.
- **Fail closed:** output rỗng, bị cắt, không parse được, lỗi transport hoặc sai hợp đồng hai lần là inconclusive: không
  sửa, không tạo checkpoint.
- **Không sửa artifact của run bằng tay.** Dùng owner action trước; recovery của driver chỉ cho việc owner action không
  làm được (kiểm điều kiện, backup `state.json` vào `audit/`, ghi vào `state.recoveries`, có dry run).
- **Phase 4 đóng băng Requirement, Design, Plan.** Design đã duyệt mâu thuẫn thì theo cách hiểu thỏa Requirement và ghi
  cả hai ID Design.
- **Requirement hơn Design:** QA chấm theo AC. Thiếu AC là `product_defect`; đạt AC mà khác Design là
  `design_deviation` (ghi cho owner, không gửi đi sửa).
- **Design ở run sau (owner 05-12):** ghi unit sản phẩm chịu trách nhiệm cho từng unit test; phép kiểm xuyên nhiều phần
  ghi rõ giao tích hợp. Reviewer Design soát lý do gán test theo hành vi.
- **Agent lượt dài bất thường** so với các agent song song là dấu hiệu Harness truyền thiếu ngữ cảnh hoặc tool lỗi: đọc
  lệnh của lượt đó ngay.
- **Run dừng vì lỗi:** chỉ phân tích và báo owner (lỗi gì, do Harness hay agent, bằng chứng, cách sửa chung), rồi chờ.
  Mọi bản sửa Harness trong run cần owner nói "đồng ý" trước khi dùng cho run; viết test trượt khi chưa sửa và qua khi
  đã sửa; ghi vào file phát hiện của run. Thấy run đang chạy trên bằng chứng sai (vd thiếu địa chỉ app) thì dừng tiến
  trình ngay rồi báo.
- **Sửa Harness giữa run:** mặc định chạy lại phần bị ảnh hưởng cho sạch (mỗi phần một phiên bản Harness), không duyệt
  output cũ để gate mới từ chối; nói rõ chi phí.
- **Vòng sửa hội tụ:** không ép reviewer nêu hết lỗi ở vòng 1; quan sát vòng sửa rồi mới sửa prompt/Harness/tool. Sửa
  output tối đa 2 lần, lần 2 chỉ kiểm bằng máy, lỗi còn lại ghi lại.
- **Không dựa vào owner nhúng tay giữa run:** Harness tự xử lý lỗ hổng đã biết bằng gate hoặc bước bắt buộc; chỉ dừng
  ở checkpoint cố định.
- **Năng lực model/API:** không khẳng định model làm được gì chỉ từ trí nhớ; kiểm docs và gọi thật một lần.
- **Lỗi có sẵn trong code cũ** mà tích hợp/closure gặp thì để vòng sửa xử lý, không coi là ngoài phạm vi.
- **Giao tiếp:** nói tiếng Việt đơn giản, xưng "em", gọi owner là "anh"; báo lỗi kèm đường dẫn/số dòng và cách sửa chung.

## Ranh giới Harness / Validator (bắt buộc)

- Harness chỉ chặn cứng những gì máy quyết định được: schema, kiểu, ID ổn định, endpoint hợp lệ, ánh xạ field đã khai báo,
  binding runtime/repo, tương thích ranh giới, đường đi liên thông, tính liên tục, một tương tác kết thúc quan sát được.
- Reviewer/Validator ngữ nghĩa sở hữu mọi phán đoán cần hiểu nghĩa của Requirement hay Design.
- Phép thử trước khi thêm gate: suy ra được từ artifact có kiểu mà không cần hiểu văn bản miền thì là luật Harness; cần
  hiểu nghĩa thì thuộc reviewer.
- Không sửa lỗi ngữ nghĩa bằng cách thêm từ khóa use case, tên component đoán mò, tên field áp đặt hay chuỗi
  `UI -> API -> business_rule -> data` cố định vào gate.
- Mọi điều kiện đầu ra kiểm được bằng máy của agent song song phải là tool tự kiểm do Harness cấp
  (`docs/sdlc-local/qa/self_check.py`, `docs/sdlc-local/turn_check.py`, `repair_check.py`), agent gọi trong phiên.

## Cách làm việc

- **Người dẫn** (agent làm việc trong checkout này, Codex hoặc Claude) đọc, sửa code Harness và điều khiển run theo các
  quy tắc trên.
- **Giao Codex TUI một lát:** viết brief ở `docs/maintenance/codex-tools/task-*.md` và một prompt ngắn `prompt-*.txt`,
  dán bằng `docs/maintenance/codex-tools/cx_send.ps1 -Handle <h> -Files <prompt>` (chụp màn hình kiểm), rồi
  `-Keys "{ENTER}"`. Chờ bằng `cx_wait_rollout.py <rollout>` chạy nền (thoát khi `task_complete` hoặc `turn_aborted`; phiên
  mới chỉ sinh rollout sau tin đầu tiên; owner tự ngắt rồi gõ "tiếp tục" thì gắn lại). **Chạy thử mọi lệnh kiểm của brief
  trên HEAD trước khi giao** (B7 bị BLOCKED vì hai lệnh kiểm sai; `git grep` kiểm file mới phải có `--untracked`). Codex không `git mv` được (sandbox chặn
  `.git/index.lock`): người dẫn stage, git tự nhận rename.
- **Kiểm một lát chuyển code:** `docs/maintenance/codex-tools/check_execution_moves.py --root <pkg>…` so AST mọi định
  nghĩa với HEAD (`--rename old=new`, `--strip-module <file>` khi nơi gọi đổi từ `module.x` sang import thẳng; cần
  `--root sdlc_harness` để có `_Execution`); `check_shadowed_imports.py` bắt biến cục bộ che tên vừa import;
  `check_docstring_only.py`, `check_docstring_names.py` (chỉ lập danh mục từ `sdlc_harness`). Test patch tên module phải
  patch ở mọi module đọc tên đó (ví dụ `_FIX_BUDGET` ở `engine.journal`, `wave`, `qa.stage`, `ux.stage`).
- **Agent Codex của Harness** được dùng skill cá nhân của owner (`~/.codex/skills`, `~/.agents/skills`). Skill cần mạng
  hay cài package phải được Harness cài cố định và chỉ lệnh thay thế (ví dụ `modern-web-guidance` trong `qa-tools`).
- Mỗi run thật đọc: journal `hoc_execution/agent_events.jsonl`, `flow_v1.json`, `artifacts/codex_<vai>_<id>_{answer,
  commands,mcp,stderr}`, `hoc_gate_*`, `hoc_pipeline_*`, evidence `hoc_execution/qa|ux/<bước>/`, chi phí từng lượt ở
  `events.jsonl` (`codex_call_completed`: model, effort, vai, phase, token, giây). Suy nghĩ của Codex nằm trong
  `~/.codex/sessions/.../rollout-*-<thread_id>.jsonl` (thread id ở `codex_<vai>_session_v1.json`).

## Chạy run (Git Bash, từ thư mục repo)

```bash
source .runtime/<run-root>/env.sh        # ví dụ N6: .runtime/conduit-uc4-hoc-r6-retry2
R=<run_id>
python -m sdlc_harness.cli <action> --run-id $R --runtime-root "$SDLC_RUNTIME_ROOT_UC1" ...
```

- Harness tự gọi Codex CLI, Docker, Postgres và Playwright, nên phiên điều khiển cần quyền đầy đủ (không sandbox) hoặc
  owner tự chạy lệnh. Codex TUI và các agent Codex của Harness dùng chung hạn mức gói ChatGPT của owner. Không chạy run
  thật khi đang sửa code Harness trong cùng checkout. Không còn LLM fake ngoài test: `start` một run qua CLI hay server
  là gọi Codex thật.
- Cần Docker Desktop bật (Postgres theo run). Kiểm RAM trống trước SQ/SA/SU.
- Run mới trên Conduit: chép `env.sh` của N6 sang `.runtime/conduit-<uc>-r<n>`, trỏ `SDLC_RUNTIME_ROOT_UC1` vào đó,
  bỏ các khóa `SDLC_PHASE1_OPENCODE_*` (thừa, được bỏ qua), rồi `python -m sdlc_harness.cli start-or-get-run --dataset
  conduit --use-case <UC> --requested-by owner --sync-mode mock --runtime-root <root>`. Kiểm cổng Postgres theo run với
  `netsh interface ipv4 show excludedportrange protocol=tcp`.
- Owner action H-OC: `choose-run-setup --choice proposal|default|custom --chosen-by owner` (sau bản nháp Requirement;
  `custom` kèm `--route full|final_review` và `--set <mục>=<giá trị>` cho từng mục khác với kiểu đó; kiểu `one_turn` chưa
  chạy được), `answer-markdown-questions --answered-by owner --answer Q-n=...` (câu bỏ trống lấy phương án đề xuất; trả
  lời được cả câu agent đã tự chọn), `approve-checkpoint --checkpoint-id` (chỉ khi owner nói "duyệt"), `continue-run`,
  `rerun-qa [--from-commit]`, `rerun-qa-review`, `rerun-ux [--from-commit]`, `resume-execution`, `adjust-budget --budget-id
  hoc_qa_repairs|hoc_integration_repairs|hoc_ux_repairs --limit N`, `restart-execution`, `restart-plan`, `restart-design`,
  `acceptance-lane --resume|--restart-step N|--restart-baseline --reason ...`. Mỗi action ghi vào `state.recoveries`.
- Harness tự đi hết các công đoạn tới điểm duyệt sau; `continue-run` chỉ để đi tiếp khi bị dừng hoặc bị ngắt. Dừng vì
  lỗi thì `resume-execution` (đọc cả lần dừng chỉ có trong sổ) rồi `continue-run`; SA/SQ làm lại bằng `rerun-qa` (epoch
  mới). Lệnh chạy lâu thì cho chạy nền và đọc journal thay vì chờ.
- Dừng một run đang chạy: kill cây tiến trình Harness (`taskkill /PID <python> /T /F`); `rerun-*` sau đó cất phần dở
  vào `audit/` rồi chạy lại sạch.
- Repo mới không có `.sdlc/target-profile.json` thì nhận diện một lần trước khi tạo run: `onboard-repo --repo --base-branch
  --requested-by` (gọi Codex thật), `answer-repo-profile --run-id --answered-by --answer Q-n=...`, `approve-repo-profile
  --run-id --approved-by` (chỉ khi owner nói "duyệt"), hoặc trang Hồ sơ repo trên Ops.
- Server API (cho Niko và trang ops): `python -m sdlc_server`. Đồng bộ checkpoint của run H-API cũ:
  `python -m sdlc_sync sync-run --run-id R`.
- Run cũ: run H-API (state không có `requirement_opencode_flow`) chỉ còn `get-status`, `sync-run`,
  `cleanup-run-workspace`, lệnh khác trả `h_api_run_retired`; run ghim OpenCode trả `phase_worker_pin_invalid` (Phase 1–3)
  hoặc `hoc_worker_unavailable` (Phase 4). Không đổi tên trường state có chữ "opencode" (dùng để nhận biết H-OC).
  `config.json` của runtime còn khóa đã bỏ thì bỏ qua (`_RETIRED_KEYS` trong `core/runtime_config.py`).

## Bẫy trên Windows

- Claude Code ở auto mode kèm hook rtk: lệnh Bash bị báo “no verdict” thì gửi lại đúng nguyên văn lệnh trong thông báo, một mình trong một lượt.
- Heredoc của Git Bash ăn dấu `\`: viết script bằng công cụ Write; sửa file theo byte bằng
  `docs/maintenance/h-oc-phase4-tools/patch_bytes.py`.
- Repo trộn LF và CRLF (`core.autocrlf=true`): giữ kiểu xuống dòng của từng file; `sed -i` làm mất CRLF.
- Đường dẫn có dấu tiếng Việt: agent gõ tay dễ sai (2026-12-01 Codex gõ "Д" Cyrillic trong "Dự án", lỗi os 267).
- `[WinError 5]` khi thay `state.json`: do tiến trình khác (server ops, Defender) đang mở file; từ O6 ghi và đọc tự thử
  lại (`core/files.py`). Số đo: `docs/maintenance/2026-12-17-winerror5-state-replace.md`.
- Không còn test hỏng sẵn. Bốn ca hỏng chập chờn: `test_ops_process.py::test_live_process_reattaches_and_stop_kills_grandchild`
  (hỏng 1 lần khi máy bận, chạy riêng 3/3 đạt), ca 401 trong `tests/server/test_write_api.py` (quanh dòng 315),
  `test_read_api.py::test_stop_route_requires_token_and_cli_lock` (cùng kiểu ngắt kết nối, 2/6 lần trên `0cd9755`) và
  `tests/execution/test_qa.py::test_control_server_serves_browser_slots_behind_its_token` (`WinError 10053`, khoảng 2/8
  lần). `test_timeout_kills_the_grandchild_that_holds_the_pipes` chỉ hỏng trong sandbox Codex.
- `ln -s` của Git Bash (không có quyền symlink) chép cả thư mục. Bản chép `.runtime` chứa junction trỏ về bản gốc:
  xóa bằng `cmd /c rmdir /s /q`, không dùng `rm -rf`.

## Bố cục package

Ba package ở gốc repo, phụ thuộc một chiều `sdlc_server` → `sdlc_sync` → `sdlc_harness` (engine không bao giờ import
hai package kia). Luật tầng kiểm bằng `tests/test_import_contracts.py::test_packages_import_only_lower_layers`; package
mới phải được xếp tầng trong `_LAYERS`.

- **`sdlc_harness/`** (engine), từ dưới lên:
  - `core/`: module lá `errors`, `coerce`, `console`, `run_state`, `process` (`run_bounded`, `kill_process_tree`) không
    import package khác; `config`, `config_schema`, `runtime_config` đọc `profiles`.
  - `profiles/` (`repo_profile.py` hợp đồng chức năng và bộ đọc hồ sơ repo, hồ sơ Conduit là file JSON cùng thư mục,
    profile ngôn ngữ, manifest repo đích, snapshot ghim cả hồ sơ vào run); `storage/` (state, artifact, khóa
    `RuntimeActionLock`/`WorkspaceFileLock`) và `events/` cùng tầng; `sources/` (nguồn UC, Jira); `verification/`
    (`registry.py` đổi hồ sơ thành các bước kiểm, `postgres.compose.yaml` Postgres của Harness cho mỗi run,
    `unit_report.py` mẫu kết quả test chung, `runner.py`, `run_scoped_env` DB riêng theo run, `seed_spec.py` cũng chép
    vào H thành `run_finding.py`, `policy.py`); `workspaces/` (`manager.py`
    worktree theo run, `agent_worktrees.py` theo agent, `github.py` đọc PR cho dọn workspace); `repo_context/` (đọc code
    TypeScript/npm của repo đích: CodeGraph, route, `package.json`, dữ kiện cho Plan, lần import).
  - `workers/`: `codex.py` (Codex worker), `command_rules.py` (G15, cấm cả các lệnh hồ sơ giao cho Harness), `phase.py` (ghim worker Phase 1–3), `step_review.py`,
    `answers.py`.
  - `agents/` (theo phase, bản đồ ở `agents/__init__.py`): `repo_profile/` (viết hồ sơ repo), `requirement/`, `design/`,
    `plan/` (`task_graph.py`, `planner.py`), `execution/` (`turn.py`, `scope.py`, `review.py`, `findings.py`, `answers.py`,
    `qa.py`, `ux.py`); prompt của hồ sơ repo và Phase 1–3 ở `agents/<phase>/prompts/`.
  - `workflows/` (theo phase, bản đồ ở `workflows/__init__.py`): dùng chung `graph.py`, `run_intake.py` (tạo run,
    `get-status`), `retirement.py`, `phase_self_check.py`, `workspace_cleanup.py`. Mỗi phase có `workflow.py` (lệnh owner,
    checkpoint) và `flow.py` (vòng gọi agent). `execution/flow.py` ghép mixin theo stage: `base.py` (S0–S2), `wave.py`
    (S3), `integration.py` (S4), `final_review.py` (S5), `qa/stage.py` (SQ), `ux/stage.py` (SU), `checkpoint.py` (S6),
    `report.py`; `engine/` máy dùng chung (`shared.py`, `journal.py`, `turns.py`, `locked_tests.py`, `e2e.py`,
    `merge_queue.py`, `merge_gate.py`, `agent_state.py`); `agent_tools/` công cụ đưa cho agent; `acceptance/` (SA);
    `repo_profile/` (`compare.py`, `check.py`: đối chiếu, chạy thử, thử sai một hồ sơ repo, lệnh `check-repo-profile`;
    `onboard.py`: nhận diện repo mới; `store.py`: kho hồ sơ đã duyệt, chọn hồ sơ cho run mới); `assets/` (script chép vào H).
  - `application/` (command, settings, dispatch dùng chung cho CLI/HTTP; `action_specs.py`; `profile_read.py` đọc hồ sơ cho
    trang Ops; `ApplicationService(commands=…)` nhận lệnh đăng ký từ ngoài như `sync-run`); `cli.py`
    (`python -m sdlc_harness.cli`).
- **`sdlc_sync/`**: đồng bộ checkpoint Jira/Confluence, chỉ hiểu artifact của run H-API cũ (run H-OC nhận
  `sync_not_ready`); server và `python -m sdlc_sync` đăng ký lệnh `sync-run`; `SDLC_SYNC_ENABLED` tắt được.
- **`sdlc_server/`**: `http.py` (API `/api/v1` cho Niko), `operations/` (hàng đợi operation bền vững), `dashboard/` (trang
  ops ở `/` và `/ops`).
- **`tests/`** theo package và phase (`core/`, `profiles/`, …, `requirement/`, `design/`, `plan/`, `execution/`,
  `acceptance/`, `server/`, `sync/`, `workflows/` có `test_intake.py` và `test_fake_chain.py`); gốc chỉ còn
  `test_import_contracts.py` và helper (`_support.py` có `REPO_ROOT`, `FIXTURES`). Marker integration/journey đặt theo
  đường dẫn trong `conftest.py`.

## Tài liệu

`docs/` là tài liệu local, không commit.

- Plan đang hiệu lực: `docs/maintenance/2026-11-26-h-oc-phase1-markdown-first-plan.md`, `...-phase2-design-plan.md`,
  `2026-11-27-h-oc-phase3-plan-graph.md`, `2026-11-27-h-oc-phase4-execution-plan.md`, `2026-11-29-h-oc-qa-per-sc-plan.md`,
  `2026-11-29-h-oc-ux-stage-plan.md`, `2026-11-29-g15-review.md`, `2026-12-03-h-oc-test-first-plan.md`,
  `2026-12-15-ops-plan.md`. Đã xong: `2026-12-01-h-api-retirement-execution-plan.md`,
  `2026-12-14-package-layout-plan.md`. Ý tưởng: `2026-12-15-adaptive-route-idea.md`,
  `2026-12-15-stack-onboarding-idea.md`.
- Bằng chứng và số đo: `docs/evaluation/UC4/H-OC-r4/` … `H-OC-r6/`; so sánh ba bên `docs/evaluation/UC4-arms-comparison.md`
  (cùng `.xlsx`), cấu hình A1/A2 `docs/evaluation/UC4-codex-arms.md`, nhật ký câu hỏi `docs/evaluation/UC4-question-log.md`.
- Đã khai tử (lịch sử): `docs/archive/h-api/`, `docs/archive/opencode/tools/`, các bản AGENTS cũ trong `docs/archive/`.

## Ranh giới với Niko

Niko_Agent là lớp hội thoại. SDLC_Harness sở hữu source intake, mọi phase, state, artifact, checkpoint và tool sync.
Niko chỉ gọi action qua HTTP API (`niko/sdlc/`), đọc JSON trạng thái và trả lời người dùng; không đọc Jira, không ghi
artifact, không sync thay Harness. Niko hiện chỉ biết status và action của H-API cũ; trên run mới, các action riêng
của H-API bị từ chối. Status H-OC (`hoc_executing`, `waiting_hoc_base_review`, `waiting_hoc_execution_review`,
`hoc_execution_approved`) và action `answer_markdown_questions`, `rerun_qa`, `rerun_ux`, `resume_execution`,
`restart_execution`, `restart_plan` chưa đưa sang Niko (hoãn tới sau trang ops). Lệnh có side effect mặc định
`sync_mode` mock; chỉ dùng `real` khi chủ ý. Harness không bao giờ merge PR hay bật auto-merge.
