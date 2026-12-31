import { html, number, panelBodies, panelTabs, pickPanel, pretty, table, time } from "./format.js";
import { approvalMatches, watch } from "./actions.js";
import { statusLabel } from "./labels.js";

const jobs = { install: "Cài thư viện", generate: "Sinh mã", static_check: "Kiểm kiểu", unit: "Unit test", database: "Database",
  checks: "Bước kiểm khác", app: "Chạy ứng dụng", browser_tests: "Test trình duyệt", components: "Các phần của repo",
  protected_paths: "File cấm sửa", required_paths: "File bắt buộc", profile: "Hồ sơ", questions: "Câu hỏi" };
const jobLabel = job => jobs[job] ?? job;
const steps = { scan: "Chép và quét repo", write: "Agent đang đọc repo và viết hồ sơ", check: "Harness đang chạy thử hồ sơ" };
const kinds = { write: "Viết lần đầu", repair: "Sửa", answers: "Sửa theo câu trả lời" };
const results = { passed: "Đạt", failed: "Sai", skipped: "Chưa thử" };
const states = new Map(); // Drafts and running operations, one per onboarding; "" is the list page.

function stateOf(id) {
  if (!states.has(id)) states.set(id, { draft: new Map(), notice: "", panel: "jobs" });
  return states.get(id);
}
const profileHref = id => "#/profiles" + (id ? "?id=" + encodeURIComponent(id) : "");

// Every command of a job, with where it runs and what it is given: the owner approves exactly these.
export function commandRows(job, value) {
  const names = { run: "", run_all: "chạy tất cả, ghi báo cáo", run_file: "chạy một file", migrate: "tạo bảng", seed: "nạp dữ liệu mẫu", build: "build" };
  const rows = [];
  function visit(item, label) {
    for (const [key, name] of Object.entries(names)) {
      const command = item[key], words = [label, name].filter(Boolean).join(" · ");
      if (Array.isArray(command)) rows.push({ label: words, command, cwd: item.cwd, env: item.env });
      else if (command?.run) visit({ env: item.env, ...command }, words);
    }
    for (const process of item.processes ?? []) visit(process, label + " · " + process.name);
  }
  for (const item of Array.isArray(value) ? value : [value]) visit(item, [jobLabel(job), item.id].filter(Boolean).join(" · "));
  return rows;
}
const shown = command => command.map(part => /^[^\s"']+$/.test(part) ? part : JSON.stringify(part)).join(" ");

function jobPanel(profile) {
  const parts = profile.components.map(c => [c.component_id, html`${c.editable_roots.map(root => html`<code>${root}</code> `)}`]);
  const rows = Object.keys(jobs).filter(job => profile[job] && !["components", "protected_paths", "required_paths"].includes(job)).flatMap(job => {
    const value = profile[job];
    if (value.status) return [[jobLabel(job), value.status === "missing" ? html`<strong class="warn">Còn thiếu</strong>` : "Không cần", value.reason]];
    return commandRows(job, value).map(row => [row.label, html`<code>${shown(row.command)}</code>`, html`${row.cwd ? html`Thư mục <code>${row.cwd}</code> ` : ""}${
      Object.entries(row.env ?? {}).map(([key, text]) => html`<code>${key}=${text}</code> `)}`]);
  });
  return html`<h3>Lệnh Harness sẽ chạy</h3>${table("Lệnh", ["Việc", "Lệnh", "Chạy ở đâu, với biến nào"], rows)}
    <h3>Phần agent được sửa</h3>${table("Thành phần", ["Phần", "Thư mục"], parts)}
    <h3>File cấm sửa</h3><p>${profile.protected_paths.map(path => html`<code>${path}</code> `)}</p>
    <details data-keep="profile-json"><summary>Toàn bộ hồ sơ</summary><pre>${pretty(profile)}</pre></details>`;
}

function proofPanel(rows, notes = []) {
  return html`${notes.map(note => html`<p class="config-banner warn">${note}</p>`)}${rows.length ? table("Bằng chứng", ["Việc", "Điều đã kiểm", "Kết quả"],
    rows.map(row => [jobLabel(row.function), row.check, html`${results[row.status] ?? row.status}${row.detail ? html`<pre>${row.detail}</pre>` : ""}`])) :
    html`<p class="empty">Chưa có kết quả.</p>`}`;
}

function questionPanel(record, draft, disabled) {
  const answered = record.answers.map(row => [row.question, row.answer || "Đồng ý: " + row.assumed, time(row.answered_at)]);
  return html`${!record.questions.length ? html`<p class="empty">Agent không có câu hỏi nào đang mở.</p>` : html`<form id="profile-answers">
    <p>Trả lời khác với điều agent đã giả định thì agent sửa hồ sơ và Harness chạy thử lại từ đầu. Câu để trống được hiểu là đồng ý khi anh duyệt.</p>
    ${record.questions.map((q, i) => html`<fieldset class="question question-open"><legend><span class="question-number">Câu ${i + 1} · ${jobLabel(q.job)}</span> ${q.question}</legend>
      <p class="question-hint">Agent đang giả định: ${q.assumed}</p>
      <textarea id="answer-${q.id}" name="${q.id}" rows="2" aria-label="Trả lời câu ${i + 1}">${draft.get(q.id) ?? ""}</textarea></fieldset>`)}
    <button type="submit" ${disabled || !Object.keys(answersOf(record, draft)).length ? "disabled" : ""}>Gửi câu trả lời</button></form>`}
    ${answered.length ? html`<h3>Đã trả lời</h3>${table("Đã trả lời", ["Câu hỏi", "Trả lời", "Lúc"], answered)}` : ""}`;
}

export function answersOf(record, draft) {
  return Object.fromEntries(record.questions.map(q => [q.id, (draft.get(q.id) ?? "").trim()]).filter(([, text]) => text));
}

function roundPanel(record) {
  return html`${record.rounds.map((round, i) => html`<h3>Lượt ${i + 1}: ${kinds[round.kind] ?? round.kind}</h3>
    <p class="muted">${time(round.started_at)} đến ${time(round.finished_at)} · ${number(round.usage?.total_tokens)} token</p>
    ${round.undone_edits ? html`<p class="config-banner warn">Agent đã sửa file của repo, Harness đã trả lại như cũ: ${round.undone_edits}</p>` : ""}
    ${round.problems.length ? table("Chỗ sai", ["Việc", "Chỗ sai"], round.problems.map(row => [jobLabel(row.job), html`<pre>${row.problem}</pre>`])) :
      html`<p>Hồ sơ của lượt này chạy thử đạt.</p>`}
    <details data-keep="round-${i}"><summary>Agent trả lời</summary><pre>${round.answer}</pre></details>`)}`;
}

function summary(record) {
  const error = record.last_error ? record.last_error.message : "";
  return {
    running: ["live", "Đang nhận diện", steps[record.step] ?? "Đang chạy", `Lượt ${record.rounds.length + 1}. Trang tự cập nhật.`],
    interrupted: ["bad", "Bị ngắt", "Tiến trình đã tắt giữa chừng", "Không có hồ sơ nào được lưu. Nhận diện lại từ đầu ở trang Hồ sơ repo."],
    failed: ["bad", "Thất bại", "Chưa có hồ sơ nào chạy được", error || "Agent đã hết số lần sửa. Xem chỗ sai ở tab Các lượt."],
    approved: ["done", "Đã duyệt", `Đang lưu ở bản v${record.stored_version}`, "Lần chạy mới của repo này dùng hồ sơ này."],
    waiting_approval: ["wait", "Cần quyết định", "Duyệt hồ sơ repo", error ? "Lần sửa gần nhất không dùng được, hồ sơ dưới đây là bản trước đó. " + error :
      "Mọi lệnh trong hồ sơ đã được chạy thử và thử sai. Harness chỉ dùng hồ sơ khi chủ dự án duyệt."],
  }[record.status];
}

export function onboardingView(record, draft, busy = false, notice = "") {
  const [tone, kicker, title, text] = summary(record), report = record.report, profile = record.profile;
  const waiting = record.status === "waiting_approval", confirm = draft.get("confirm") ?? "";
  const warnings = !report ? [] : [
    report.missing_for_run.length && `Repo còn thiếu: ${report.missing_for_run.map(jobLabel).join(", ")}. Lưu hồ sơ được, nhưng chưa tạo được lần chạy.`,
    !report.test_first && "Lần chạy của repo này sẽ bỏ bước viết test trước code."].filter(Boolean);
  const panels = [
    profile && ["jobs", "Lệnh và phạm vi", jobPanel(profile)],
    ["questions", `Câu hỏi (${record.questions.length})`, questionPanel(record, draft, busy || !waiting)],
    ["proof", "Kết quả chạy thử", proofPanel(record.trial ?? report?.rows ?? [], record.trial ? [] : report?.notes)],
    profile?.unit?.adapter_source && ["adapter", "Mã đọc kết quả test", html`<p>Đoạn Python agent viết để đọc báo cáo unit test. Nó chạy không có mạng và không được ghi file.</p><pre>${profile.unit.adapter_source}</pre>`],
    ["rounds", `Các lượt (${record.rounds.length})`, roundPanel(record)],
  ].filter(Boolean);
  return html`<section class="now now-${tone}"><div><p class="now-kicker">${kicker}</p><h2>${title}</h2><p>${text}</p></div></section>
    ${warnings.map(words => html`<p class="config-banner warn">${words}</p>`)}${notice ? html`<p role="status">${notice}</p>` : ""}
    <section class="sheet review" id="profile-review">${panelTabs(panels, "profile-tab")}${panelBodies(panels)}
    ${waiting ? html`<form class="submit-bar" id="profile-approve"><p><strong>Sau khi duyệt:</strong> hồ sơ thành phiên bản mới trong kho và các lệnh trên sẽ chạy trên máy này.${
      record.questions.length ? ` Còn ${record.questions.length} câu chưa trả lời, duyệt nghĩa là đồng ý với điều agent đã giả định.` : ""}</p>
      <label for="profile-confirm">Gõ "duyệt" để xác nhận</label><input id="profile-confirm" name="confirm" autocomplete="off" value="${confirm}">
      <button type="submit" class="primary" ${busy || !approvalMatches(confirm) ? "disabled" : ""}>Duyệt</button></form>` : ""}</section>`;
}

export function catalogView({ repos, onboardings }, draft, busy = false, notice = "") {
  return html`<form id="onboard-form" class="sheet"><h2>Nhận diện repo mới</h2>
    <p>Agent đọc repo và viết hồ sơ: repo cài, kiểm, chạy bằng lệnh nào. Harness chạy thử từng lệnh trên bản chép, repo gốc không bị sửa. Thường mất khoảng 10 phút, lâu hơn khi agent phải sửa.</p>
    <div class="filters"><label>Thư mục repo trên máy này<input name="repo" required value="${draft.get("repo") ?? ""}" placeholder="D:\\du-an\\repo"></label>
    <label>Nhánh gốc<input name="base_branch" required value="${draft.get("base_branch") ?? "main"}"></label>
    <button type="submit" class="primary" ${busy ? "disabled" : ""}>Bắt đầu nhận diện</button></div><p role="status">${notice}</p></form>
    <section class="sheet"><h2>Hồ sơ đã duyệt</h2>${!repos.length ? html`<p class="empty">Chưa có hồ sơ nào trong kho.</p>` :
      table("Hồ sơ đã duyệt", ["Repo", "Bản đang dùng", "Tạo được lần chạy", "Duyệt lúc", "Lần nhận diện"], repos.map(repo => {
        const row = repo.versions.find(v => v.version === repo.active);
        return [repo.address, "v" + row.version, row.can_run ? "Có" : "Chưa, còn thiếu: " + row.missing_for_run.map(jobLabel).join(", "),
          html`${time(row.created_at)}<small>${row.approved_by}</small>`, html`<a href="${profileHref(row.onboarding)}">Xem</a>`];
      }))}</section>
    <section class="sheet"><h2>Các lần nhận diện</h2>${!onboardings.length ? html`<p class="empty">Chưa nhận diện repo nào.</p>` :
      table("Các lần nhận diện", ["Repo", "Trạng thái", "Câu hỏi", "Bắt đầu"], onboardings.map(row =>
        [html`<a href="${profileHref(row.run_id)}">${row.repo_name}</a><small>${row.base_branch} · ${row.commit.slice(0, 7)}</small>`,
          row.status === "running" ? steps[row.step] : row.status === "interrupted" ? "Bị ngắt" : statusLabel(row.status), number(row.questions), time(row.created_at)]))}</section>`;
}

export async function profilesPage(ctx, write, refresh) {
  const id = ctx.params.get("id") ?? "", state = stateOf(id), draft = state.draft;
  const data = await ctx.json("/repo-profiles" + (id ? "/onboardings/" + encodeURIComponent(id) : ""));
  const redraw = () => { if (location.hash === profileHref(id)) refresh(); };
  const running = id ? data.status === "running" : data.onboardings.some(row => row.status === "running");
  if (running) ctx.keepFresh();
  const busy = Boolean(state.sending || state.operation || (id && running));
  ctx.show("heading", id ? html`<h1>${data.repo_name}</h1><p><a href="${profileHref()}">Hồ sơ repo</a> · nhánh ${data.base_branch} · commit <code>${data.commit.slice(0, 7)}</code></p>` :
    html`<h1>Hồ sơ repo</h1><p>Harness làm cùng những việc với mọi repo, chỉ khác lệnh. Hồ sơ ghi các lệnh đó, mỗi repo một hồ sơ.</p>`);
  ctx.show("content", id ? onboardingView(data, draft, busy, state.notice) : catalogView(data, draft, busy, state.notice));

  async function send(path, body) {
    if (state.sending) return null;
    state.sending = true;
    state.notice = "";
    try {
      return await write("POST", path, { ...body, requested_by: "owner" }, { "Idempotency-Key": crypto.randomUUID() });
    } catch (err) {
      state.notice = err.message;
      return null;
    } finally {
      state.sending = false;
    }
  }
  if (!id) {
    const form = document.getElementById("onboard-form");
    form.oninput = ({ target }) => draft.set(target.name, target.value);
    form.onsubmit = async event => {
      event.preventDefault();
      const { repo, base_branch } = Object.fromEntries(new FormData(form));
      form.querySelector("button").disabled = true;
      const receipt = await send("/repo-profiles/onboardings", { repo, base_branch });
      if (receipt) {
        state.notice = "Đang chép và quét repo…";
        void watch(state, receipt, write, redraw);
        // The record appears once the repo and the branch are known to exist; until then an error shows here.
        while (state.operation) {
          const list = await write("GET", "/repo-profiles");
          if (list.onboardings.some(row => row.run_id === receipt.run_id)) {
            state.notice = "";
            if (location.hash === profileHref()) location.hash = profileHref(receipt.run_id);
            return;
          }
          await new Promise(resolve => setTimeout(resolve, 1000));
        }
      }
      redraw();
    };
    return "";
  }
  const review = document.getElementById("profile-review");
  const show = key => pickPanel(review, review.querySelector(`[data-panel="${key}"]`) ? key : review.querySelector("[data-panel]").dataset.panel);
  show(state.panel);
  review.onclick = ({ target }) => { if (target.dataset?.panel) show(state.panel = target.dataset.panel); };
  const answers = document.getElementById("profile-answers"), approve = document.getElementById("profile-approve");
  review.oninput = ({ target }) => {
    draft.set(target.name, target.value);
    if (target.form === answers) answers.querySelector("button").disabled = busy || !Object.keys(answersOf(data, draft)).length;
    else approve.querySelector("button").disabled = busy || !approvalMatches(target.value);
  };
  review.onsubmit = async event => {
    event.preventDefault();
    if (busy || state.sending || state.operation) return;
    const answering = event.target === answers, given = answersOf(data, draft);
    if (answering && !window.confirm(`Gửi ${Object.keys(given).length} câu trả lời? Agent sửa hồ sơ rồi Harness chạy thử lại từ đầu.`)) return;
    if (!answering && !approvalMatches(draft.get("confirm") ?? "")) return;
    if (!answering && Object.keys(given).length && !window.confirm("Có câu trả lời đã viết mà chưa gửi. Vẫn duyệt hồ sơ như hiện tại?")) return;
    review.querySelectorAll("form button").forEach(button => { button.disabled = true; });
    const receipt = await send("/runs/" + encodeURIComponent(id) + "/actions",
      answering ? { action: "answer_repo_profile", arguments: { answers: given } } : { action: "approve_repo_profile", arguments: {} });
    if (receipt) void watch(state, receipt, write, redraw);
    redraw();
  };
  return "";
}
