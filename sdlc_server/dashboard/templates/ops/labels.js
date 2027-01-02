// Vietnamese names for the codes Harness stores. An unknown code is shown as it is, never hidden.
export const phaseNames = { requirement: "Làm rõ yêu cầu", design: "Thiết kế", plan: "Lập kế hoạch", execution: "Thực thi" };

const statuses = {
  requirement_drafting: "Giai đoạn làm rõ yêu cầu", requirement_paused: "Tạm dừng ở bước yêu cầu",
  waiting_run_setup: "Chờ chọn cách chạy", waiting_requirement_clarification: "Chờ trả lời câu hỏi", waiting_requirement_approval: "Chờ duyệt bản yêu cầu",
  design_investigating: "Giai đoạn thiết kế", design_paused: "Tạm dừng ở bước thiết kế", design_blocked: "Thiết kế bị dừng",
  waiting_design_approval: "Chờ duyệt thiết kế", implementation_planning: "Giai đoạn lập kế hoạch",
  implementation_plan_step_review_required: "Tạm dừng ở bước kế hoạch",
  waiting_implementation_plan_review: "Chờ duyệt kế hoạch", hoc_executing: "Giai đoạn thực thi",
  waiting_hoc_base_review: "Chờ duyệt phần nền", waiting_hoc_execution_review: "Chờ duyệt kết quả cuối",
  waiting_approval: "Chờ duyệt hồ sơ", approved: "Đã duyệt",
  hoc_execution_approved: "Đã hoàn thành", blocked: "Bị dừng vì lỗi", failed: "Thất bại", cancelled: "Đã đóng",
};
export const statusLabel = status => statuses[status] ?? status ?? "—";

const stages = { S0: "Chuẩn bị", S1: "Viết phần nền", S2: "Kiểm phần nền", S3: "Viết mã từng nhóm việc", S4: "Tích hợp",
  S5: "Đánh giá toàn bộ thay đổi", SQ: "Kiểm thử theo tiêu chí", SA: "Nghiệm thu độc lập", SU: "Xem lại giao diện", S6: "Báo cáo" };
export const stageLabel = stage => stages[stage] ?? stage;

const checkpoints = { run_setup: "chọn cách chạy", requirement_clarification: "trả lời câu hỏi", requirement_approval: "duyệt bản yêu cầu",
  design_approval: "duyệt thiết kế", implementation_plan_review: "duyệt kế hoạch", hoc_base_review: "duyệt phần nền",
  hoc_execution_review: "duyệt kết quả cuối" };
export const checkpointLabel = type => checkpoints[type] ?? "duyệt " + (type ?? "bước này");

const commands = { start_or_get_run: "Tạo lần chạy", choose_run_setup: "Chọn cách chạy", answer_markdown_questions: "Gửi câu trả lời", approve_checkpoint: "Duyệt",
  continue_run: "Chạy tiếp", resume_execution: "Mở lại thực thi", restart_execution: "Làm lại phần thực thi",
  restart_design: "Viết lại thiết kế", restart_plan: "Lập lại kế hoạch", rerun_qa: "Chạy lại kiểm thử", rerun_qa_review: "Chấm lại kiểm thử",
  rerun_ux: "Chạy lại phần giao diện", adjust_budget: "Đổi giới hạn sửa", acceptance_lane: "Nghiệm thu độc lập",
  cancel_run: "Đóng lần chạy", reopen_run: "Mở lại lần chạy", preview_app: "Chạy thử web",
  interrupted_resume: "Chạy tiếp sau khi bị ngắt", onboard_repo: "Nhận diện repo", answer_repo_profile: "Gửi câu trả lời về hồ sơ",
  approve_repo_profile: "Duyệt hồ sơ repo" };
export const commandLabel = command => commands[command?.replaceAll("-", "_")] ?? command;

const routes = { one_turn: "Một lượt", final_review: "Review cuối", full: "Đầy đủ" };
export const routeLabel = route => routes[route] ?? route;
const settings = { requirement_reviews: "Số vòng đánh giá yêu cầu", questions_by: "Ai trả lời câu hỏi", design_reviews: "Số vòng đánh giá thiết kế",
  stop_requirement: "Dừng để duyệt yêu cầu", stop_design: "Dừng để duyệt thiết kế", stop_plan: "Dừng để duyệt kế hoạch",
  stop_base: "Dừng để duyệt phần nền", execution: "Cách viết mã", base_review: "Đánh giá phần nền", qa: "Kiểm thử theo tiêu chí",
  acceptance_lane: "Nghiệm thu độc lập (thay kiểm thử theo tiêu chí)", ux: "Xem và sửa giao diện sau khi kiểm thử đạt" };
export const settingLabel = name => settings[name] ?? name;
const settingHints = { execution: "Để Harness chọn: nhiều agent viết song song khi nhanh hơn ít nhất 25%, không thì một agent viết lần lượt." };
export const settingHint = name => settingHints[name] ?? "";
const settingValues = { true: "Có", false: "Không", owner: "Chủ dự án", agent: "Agent tự quyết", serial: "Lần lượt, một agent",
  parallel: "Song song, nhiều agent", auto: "Để Harness chọn khi có kế hoạch" };
export const settingValue = value => settingValues[value] ?? String(value);
const signs = { change_scope: "Phạm vi sửa", database: "Database", access: "Quyền xem, sửa", existing_behavior: "Hành vi đang có",
  concurrency: "Thao tác cùng lúc", open_questions: "Câu hỏi còn mở" };
export const signLabel = sign => signs[sign] ?? sign;

const budgets = { hoc_qa_repairs: "Sửa sau kiểm thử", hoc_integration_repairs: "Sửa khi tích hợp", hoc_ux_repairs: "Sửa giao diện" };
export const budgetLabel = id => budgets[id] ?? id;

// In the order Harness uses them.
const prompts = { "requirement_markdown_draft.md": "Viết bản yêu cầu", "requirement_run_setup.md": "Đề xuất cách chạy", "requirement_markdown_review.md": "Đánh giá bản yêu cầu",
  "requirement_markdown_revise.md": "Sửa bản yêu cầu theo góp ý", "requirement_markdown_questions.md": "Soạn câu hỏi cho chủ dự án",
  "requirement_markdown_answers.md": "Đưa câu trả lời vào bản yêu cầu", "requirement_markdown_answer_review.md": "Đánh giá bản đã cập nhật",
  "requirement_markdown_answer_revise.md": "Sửa bản đã cập nhật", "requirement_json_conversion.md": "Chuyển yêu cầu thành dữ liệu truy vết",
  "design_markdown_draft.md": "Viết bản thiết kế", "design_review_common.md": "Đánh giá bản thiết kế",
  "design_json_conversion.md": "Chuyển thiết kế thành dữ liệu truy vết", "hoc_planner.md": "Lập kế hoạch" };
export const promptLabel = id => prompts[id] ?? id;
export function promptOrder(a, b) {
  const place = id => (Object.keys(prompts).indexOf(id) + 1) || Infinity;
  return place(a.id) === place(b.id) ? 0 : place(a.id) - place(b.id);
}

const counts = { uc_clauses: "Mệnh đề của use case", acceptance_criteria: "Tiêu chí chấp nhận", implied_obligations: "Yêu cầu suy ra thêm",
  questions: "Câu hỏi", decisions: "Quyết định", units: "Đơn vị thiết kế", design_decisions: "Quyết định thiết kế",
  scenario_paths: "Luồng tình huống", agent_decisions: "Quyết định agent tự chọn", base_units: "Đơn vị ở phần nền", groups: "Nhóm việc",
  integration_units: "Đơn vị tích hợp", reliance_kept: "Phụ thuộc giữ lại", reliance_dropped: "Phụ thuộc bỏ đi" };
export const countLabel = key => counts[key] ?? key;

const operations = { queued: "Đang xếp hàng", running: "Đang chạy", succeeded: "Xong", failed: "Lỗi", interrupted: "Bị ngắt" };
export const operationLabel = status => operations[status] ?? status;

export function roleLabel(role = "") {
  const name = (role ?? "").replace(/^phase-/, "");
  if (name.startsWith("reviewer-scope")) return "Agent xét phạm vi";
  const group = /^(reviewer-)?qa(?:-g(\d+))?$/.exec(name);
  if (group) return (group[1] ? "Reviewer kiểm thử" : "Agent kiểm thử") + (group[2] ? " nhóm " + group[2] : "");
  if (name === "reviewer-final") return "Reviewer cuối";
  if (name === "reviewer-base") return "Reviewer phần nền";
  if (name === "reviewer-ux") return "Reviewer giao diện";
  if (name.startsWith("reviewer") || name === "acceptance-reviewer") return "Agent đánh giá";
  if (name.startsWith("agent-")) return "Agent " + name.slice(6);
  if (name.startsWith("acceptance")) return "Agent nghiệm thu";
  return { refiner: "Agent soạn yêu cầu", designer: "Agent thiết kế", planner: "Agent lập kế hoạch", base: "Agent phần nền",
    integration: "Agent tích hợp", ux: "Agent giao diện" }[name] ?? "Agent " + name;
}

// step: [what the agent is doing, what it has done]
const steps = {
  requirement_draft: ["đang đọc mã nguồn và viết bản yêu cầu đầu tiên", "Viết xong bản yêu cầu đầu tiên"],
  requirement_run_setup: ["đang đề xuất cách chạy", "Đề xuất xong cách chạy"],
  requirement_review: ["đang kiểm tra bản yêu cầu", "Đánh giá bản yêu cầu"],
  requirement_revise: ["đang sửa bản yêu cầu theo góp ý", "Sửa xong bản yêu cầu theo góp ý"],
  requirement_questions: ["đang soạn câu hỏi cho chủ dự án", "Soạn xong câu hỏi cho chủ dự án"],
  requirement_answers: ["đang đưa câu trả lời vào bản yêu cầu", "Đưa xong câu trả lời vào bản yêu cầu"],
  requirement_answer_review: ["đang kiểm tra bản yêu cầu đã cập nhật", "Đánh giá bản yêu cầu đã cập nhật"],
  requirement_answer_revise: ["đang sửa bản yêu cầu đã cập nhật", "Sửa xong bản yêu cầu đã cập nhật"],
  requirement_json: ["đang chuyển bản yêu cầu thành dữ liệu truy vết", "Chuyển xong bản yêu cầu thành dữ liệu truy vết"],
  design_draft: ["đang đọc mã nguồn và viết bản thiết kế", "Viết xong bản thiết kế"],
  design_json: ["đang chuyển thiết kế thành dữ liệu truy vết", "Chuyển xong thiết kế thành dữ liệu truy vết"],
  plan: ["đang lập kế hoạch", "Lập xong kế hoạch"],
  base: ["đang viết phần nền", "Viết xong phần nền"],
  test_first: ["đang viết test trước khi viết mã", "Viết xong test trước khi viết mã"],
  group: ["đang viết mã nguồn", "Viết xong mã nguồn"],
  reasons: ["đang nêu lý do sửa thêm file", "Nêu lý do sửa thêm file"],
  "reviewer-scope": ["đang xét những file sửa ngoài phạm vi được giao", "Xét file sửa thêm"],
  "reviewer-base": ["đang đánh giá phần nền", "Đánh giá phần nền"],
  base_recheck: ["đang xem lại phần nền sau khi sửa", "Xem lại phần nền sau khi sửa"],
  integration: ["đang viết test tích hợp", "Viết xong test tích hợp"],
  "reviewer-final": ["đang đánh giá toàn bộ thay đổi", "Đánh giá toàn bộ thay đổi"],
  finding_tests: ["đang viết test tái hiện lỗi reviewer nêu", "Viết xong test tái hiện lỗi reviewer nêu"],
  finding_recheck: ["đang xem lại các lỗi đã sửa", "Xem lại các lỗi đã sửa"],
  qa: ["đang viết và chạy test kịch bản", "Viết xong test kịch bản"],
  qa_review: ["đang chấm bằng chứng kiểm thử", "Chấm bằng chứng kiểm thử"],
  ux_review: ["đang xem giao diện các trang", "Xem giao diện các trang"],
  ux_fix: ["đang sửa giao diện", "Sửa xong giao diện"],
  ux_recheck: ["đang xem lại giao diện sau khi sửa", "Xem lại giao diện sau khi sửa"],
};
const parts = { 1: ["đang viết test cho API", "Viết xong test cho API"], 2: ["đang viết test cho giao diện", "Viết xong test cho giao diện"] };
const causes = { scope_rejected: "các file bị từ chối", own_gate_failed: "lỗi Harness kiểm ra", integration_gate_failed: "lỗi khi gộp mã",
  integration: "lỗi khi kiểm toàn bộ", reviewer: "theo góp ý của reviewer" };
const words = turn => turn.step === "integration" && parts[turn.part]
  || turn.step === "fix" && [`đang sửa ${causes[turn.cause] ?? "lỗi"}`, `Sửa xong ${causes[turn.cause] ?? "lỗi"}`] || steps[turn.step];
export const doing = turn => words(turn)?.[0] ?? "đang làm việc";
export const done = turn => words(turn)?.[1] ?? "Xong một lượt";

// What a Phase 4 turn came to, read from the journal; "" when the journal says nothing more.
export function outcome(turn) {
  if (turn.cut_off) return "bị ngắt giữa chừng";
  if (turn.step === "reviewer-scope") return turn.rejected ? `từ chối ${turn.rejected} trên ${turn.total} file`
    : [turn.total && `đồng ý ${turn.total} file`, turn.tests && `đồng ý sửa ${turn.tests} test đã khóa`].filter(Boolean).join(", ");
  if (turn.step === "reviewer-final" && turn.found != null) return turn.found ? `nêu ${turn.found} lỗi` : "không nêu lỗi nào";
  if (turn.step === "ux_review" && turn.found != null) return turn.found ? `nêu ${turn.found} góp ý` : "không có góp ý nào";
  if (turn.step === "ux_recheck" && turn.total) return `${turn.passed}/${turn.total} góp ý đã ổn`;
  if (turn.step === "finding_recheck" && turn.total) return `${turn.passed}/${turn.total} lỗi đã ổn`;
  if (turn.step === "qa" && turn.total) return turn.result === "rejected" ? "chưa nhận, có chỗ sai quy định" : `tự báo đạt ${turn.passed}/${turn.total} kịch bản`;
  if (turn.step === "qa_review" && turn.total) return `${turn.passed}/${turn.total} kịch bản đạt`;
  return "";
}
export const wentWrong = turn => turn.cut_off || turn.rejected > 0 || turn.found > 0 || turn.result === "rejected"
  || (["finding_recheck", "ux_recheck", "qa", "qa_review"].includes(turn.step) && turn.passed < turn.total);

const failures = { typecheck: "lỗi kiểu dữ liệu", unit: "test đơn vị hỏng", frontend_build: "không build được web",
  migrate_and_seed: "không dựng được database", service_health: "API hoặc web không chạy lên", runtime_probe: "API hoặc web không trả lời đúng",
  api_database_integration: "test API hỏng", browser_e2e: "test giao diện hỏng" };
const failure = event => failures[event.failed_stage] ?? event.failed_stage ?? "chưa đạt";
// One finding of the Harness: [what it says, whether it is good].
export function checkText(event) {
  const ok = event.result === "passed", who = roleLabel(event.agent);
  return {
    turn: () => event.result === "queued" ? [`Kiểm kết quả của ${who}: đạt`, true] : event.result === "no_changes" ? [`${who} không đổi gì`, true]
      : [`Kiểm kết quả của ${who}: ${event.result === "scope_rejected" ? "sửa file không được phép" : failure(event)}`, false],
    extra_files: () => [`Ghi lại ${event.files} file ${who} sửa thêm, reviewer cuối sẽ xét`, true],
    merge: () => event.result === "merged" ? [`Gộp mã của ${who} rồi kiểm lại: đạt`, true] : [`Gộp mã của ${who}: ${failure(event)}`, false],
    test_first: () => ok ? ["Kiểm test viết trước: đạt", true] : ["Kiểm test viết trước: chưa chạy được, cần sửa", false],
    pipeline: () => [`Kiểm toàn bộ${event.attempt > 1 ? " lần " + event.attempt : ""}: ${ok ? "đạt" : failure(event)}`, ok],
    finding: () => event.test === "red" ? [ok ? `Test không tái hiện được lỗi ${event.finding}` : `Test đã tái hiện được lỗi ${event.finding}`, !ok]
      : event.test === "coverage" ? [`Test bổ sung cho ${event.finding}: ${ok ? "đạt" : "hỏng"}`, ok]
        : [`Chạy lại test của lỗi ${event.finding}: ${ok ? "đạt, lỗi đã sửa" : "vẫn hỏng"}`, ok],
    qa_groups: () => [`Chia ${event.scenarios} kịch bản thành ${event.groups} nhóm`, true],
    ux_run: () => [`Chạy test kịch bản và chụp các trang ${event.tag === "before" ? "trước" : "sau"} khi sửa giao diện: ${ok ? "đạt" : "có test hỏng"}`, ok],
    ux_measure: () => event.found ? [`Công cụ đo thấy ${event.found} lỗi về độ dễ đọc, dễ dùng; giao agent giao diện sửa`, false]
      : [event.found === 0 ? "Công cụ đo không thấy lỗi về độ dễ đọc, dễ dùng" : "Công cụ đo độ dễ đọc, dễ dùng của các trang", true],
    qa_run: () => [`Chạy lại toàn bộ test kịch bản: ${ok ? "đạt" : "có test hỏng"}`, ok],
  }[event.check]?.() ?? [event.check, ok];
}

// Nobody but the Harness works: what it does follows from the last thing the journal recorded.
export function harnessDoing(last) {
  const whole = "Harness đang kiểm toàn bộ: dựng database, API, web rồi chạy mọi test";
  const { event, stage } = last ?? {};
  if (event === "PipelineFinished" && last.result === "failed" && last.browser_only && last.attempt === 1)
    return "Harness đang kiểm lại toàn bộ lần 2, vì lần 1 có test giao diện hỏng và cần biết có phải lỗi chập chờn không";
  if (event === "StageStarted") return { S3: "Harness đang chuẩn bị thư mục cho agent viết mã", SQ: "Harness đang chuẩn bị môi trường kiểm thử",
    SU: "Harness đang chạy lại test kịch bản và chụp các trang để xem giao diện" }[stage]
    ?? (stage === "S6" ? "Harness đang viết báo cáo" : "Harness đang chuẩn bị công đoạn này");
  if (event === "StageFinished") return "Harness đang chuyển sang công đoạn tiếp theo";
  if (event === "MergeStarted") return "Harness đang gộp mã và kiểm lại";
  if (stage === "SQ") {
    if (event === "QaReview") return whole;
    if (["QaTurnChecked", "QaBrowserQueue", "QaResources"].includes(event)) return "Harness đang chạy lại toàn bộ test kịch bản để lấy bằng chứng";
    if (event === "QaEvidenceRun") return "Harness đang chuẩn bị bằng chứng cho reviewer";
  }
  if (stage === "SU" && event === "UxCommit") return "Harness đang chạy lại test kịch bản và chụp các trang sau khi sửa giao diện";
  if (stage === "SU" && event === "UxEvidenceRun" && last.tag === "after") return last.result === "passed" ? whole : "Harness đang chuyển lỗi cho agent giao diện sửa";
  if (event === "TurnMeasured") return "Harness đang kiểm kết quả agent vừa làm";
  if (stage === "S5" && event === "MergeFinished") return "Harness đang chạy test của các lỗi reviewer nêu";
  if ((stage === "S4" && event === "MergeFinished") || (stage === "S5" && ["FindingDisposition", "FinalReview"].includes(event))) return whole;
  return "Harness đang kiểm tra và chuẩn bị bước tiếp theo";
}
