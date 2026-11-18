requireAuth();

const rowsEl = document.getElementById("rows");
const detailEl = document.getElementById("detail");
const errorEl = document.getElementById("error");
const analyticsEl = document.getElementById("analytics");
const docFilterEl = document.getElementById("docFilter");
let selectedDoc = "";
let pollTimer = 0;
let activeRunId = "";
let testedFilter = "all";
let analyticsCache = null;

const importForm = document.getElementById("importForm");
const importStatus = document.getElementById("importStatus");
const importBtn = document.getElementById("importBtn");

document.getElementById("logout").addEventListener("click", logout);
document.getElementById("refresh").addEventListener("click", () => refresh().catch(showError));
importForm.addEventListener("submit", (event) => {
  event.preventDefault();
  uploadQa().catch(showError);
});
docFilterEl.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-filter]");
  if (!button) return;
  testedFilter = button.dataset.filter || "all";
  for (const tab of docFilterEl.querySelectorAll("button[data-filter]")) {
    const active = tab === button;
    tab.classList.toggle("active", active);
    tab.setAttribute("aria-selected", active ? "true" : "false");
  }
  refreshDocs().catch(showError);
});

function showError(exc) {
  errorEl.textContent = exc.message || String(exc);
}

async function uploadQa() {
  errorEl.textContent = "";
  importStatus.textContent = "";
  const fileInput = document.getElementById("qaFile");
  const file = fileInput.files && fileInput.files[0];
  if (!file) throw new Error("فایل qa.json را انتخاب کنید");
  const body = new FormData();
  body.append("file", file);
  body.append("merge", document.getElementById("mergeFlag").checked ? "true" : "false");
  importBtn.disabled = true;
  importStatus.textContent = "در حال بارگذاری…";
  try {
    const summary = await apiJson("/api/admin/qa/import", { method: "POST", body });
    importStatus.textContent =
      `اسناد ${summary.documents} · پرسش ${summary.questions} · جدید ${summary.inserted} · به‌روز ${summary.updated} · حذف ${summary.deleted}`;
    fileInput.value = "";
    selectedDoc = "";
    await refresh();
  } finally {
    importBtn.disabled = false;
  }
}

function scoreText(value) {
  if (value == null || Number.isNaN(Number(value))) return "—";
  return Number(value).toFixed(2);
}

function statusLabel(status) {
  return status || "—";
}

function metricCell(label, value) {
  const cell = document.createElement("div");
  cell.className = "qa-metric";
  const span = document.createElement("span");
  span.textContent = label;
  const strong = document.createElement("strong");
  strong.textContent = value;
  cell.append(span, strong);
  return cell;
}

function metricsGrid(pairs) {
  const grid = document.createElement("div");
  grid.className = "qa-metrics";
  for (const [label, value] of pairs) {
    grid.append(metricCell(label, value));
  }
  return grid;
}

function renderAnalytics(payload) {
  analyticsCache = payload;
  analyticsEl.replaceChildren();
  if (!payload || !payload.total) {
    analyticsEl.textContent = "آماری نیست.";
    return;
  }
  const total = payload.total;
  const score = total.match_score || {};
  const grid = metricsGrid([
    ["اسناد تست‌شده", `${total.documents_tested} / ${total.documents_in_bank}`],
    ["پرسش پاسخ‌داده‌شده", String(total.questions_answered)],
    ["میانگین امتیاز", scoreText(score.mean)],
    ["میانه امتیاز", scoreText(score.median)],
    ["انحراف معیار", scoreText(score.std)],
    ["اجراها", String(total.runs)],
  ]);
  const note = document.createElement("p");
  note.className = "muted";
  note.textContent = `تست‌نشده ${total.documents_untested} · مقیاس امتیاز ۰–۲`;
  analyticsEl.append(grid, note);
}

function documentStatsBlock(doc) {
  const wrap = document.createElement("div");
  wrap.className = "qa-doc-stats";
  const score = (doc && doc.match_score) || {};
  wrap.append(
    metricsGrid([
      ["اجراها", String(doc.run_count || 0)],
      ["پاسخ‌داده‌شده", String(doc.questions_answered || 0)],
      ["پرسش بانک", String(doc.question_count || 0)],
      ["میانگین امتیاز", scoreText(score.mean)],
      ["میانه امتیاز", scoreText(score.median)],
      ["انحراف معیار", scoreText(score.std)],
    ]),
  );
  const note = document.createElement("p");
  note.className = "muted";
  note.textContent = doc.tested ? "این سند حداقل یک اجرا دارد · مقیاس ۰–۲" : "هنوز تست نشده · مقیاس ۰–۲";
  wrap.append(note);
  return wrap;
}

async function refresh() {
  errorEl.textContent = "";
  const me = await apiJson("/api/auth/me");
  if (me.role !== "admin") {
    location.href = "bots.html";
    return;
  }
  document.getElementById("who").textContent = me.username || me.full_name || "";
  const [analytics] = await Promise.all([
    apiJson("/api/admin/qa/analytics"),
    refreshDocs(),
  ]);
  renderAnalytics(analytics);
  if (selectedDoc) {
    await openDocument(selectedDoc);
  } else {
    detailEl.replaceChildren();
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "سندی انتخاب نشده است.";
    detailEl.append(empty);
  }
}

async function refreshDocs() {
  const docs = await apiJson(`/api/admin/qa/documents?tested=${encodeURIComponent(testedFilter)}`);
  renderDocs(docs);
  if (selectedDoc && !docs.some((doc) => doc.document_name === selectedDoc)) {
    selectedDoc = "";
    activeRunId = "";
    stopPolling();
    detailEl.replaceChildren();
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "سندی انتخاب نشده است.";
    detailEl.append(empty);
  }
}

function renderDocs(docs) {
  rowsEl.replaceChildren();
  if (!docs.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = testedFilter === "tested"
      ? "هنوز سندی تست نشده است."
      : testedFilter === "untested"
        ? "سندی بدون تست نمانده است."
        : "بانک خالی است.";
    rowsEl.append(empty);
    return;
  }
  for (const doc of docs) {
    const row = document.createElement("div");
    row.className = "qa-doc-row";
    row.classList.toggle("active", doc.document_name === selectedDoc);

    const button = document.createElement("button");
    button.type = "button";
    button.className = "row";
    button.dataset.name = doc.document_name;
    const title = document.createElement("span");
    title.textContent = doc.document_name;
    const meta = document.createElement("small");
    const testedLabel = doc.tested ? `تست‌شده ×${doc.run_count}` : "تست‌نشده";
    meta.textContent = `${doc.question_count} پرسش · ${testedLabel}`;
    button.append(title, meta);
    if (doc.tested) {
      const stats = document.createElement("small");
      stats.textContent = `میانگین ${scoreText(doc.match_score && doc.match_score.mean)} · میانه ${scoreText(doc.match_score && doc.match_score.median)}`;
      button.append(stats);
    }
    button.addEventListener("click", () => openDocument(doc.document_name).catch(showError));

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost danger qa-doc-delete";
    remove.title = "حذف سند از بانک";
    remove.setAttribute("aria-label", `حذف ${doc.document_name}`);
    remove.textContent = "×";
    remove.addEventListener("click", (event) => {
      event.stopPropagation();
      deleteDocument(doc.document_name, remove).catch(showError);
    });

    row.append(button, remove);
    rowsEl.append(row);
  }
}

function findDocStats(documentName) {
  if (analyticsCache && Array.isArray(analyticsCache.documents)) {
    return analyticsCache.documents.find((doc) => doc.document_name === documentName) || null;
  }
  return null;
}

async function deleteDocument(documentName, button) {
  const ok = window.confirm(`سند «${documentName}» با همه پرسش‌ها و اجراهایش حذف شود؟`);
  if (!ok) return;
  if (button) button.disabled = true;
  try {
    await apiJson(`/api/admin/qa/documents/${encodeURIComponent(documentName)}`, { method: "DELETE" });
    if (selectedDoc === documentName) {
      selectedDoc = "";
      activeRunId = "";
      stopPolling();
    }
    await refresh();
  } finally {
    if (button) button.disabled = false;
  }
}

async function openDocument(documentName) {
  selectedDoc = documentName;
  for (const row of rowsEl.querySelectorAll(".qa-doc-row")) {
    const name = row.querySelector("button.row")?.dataset.name;
    row.classList.toggle("active", name === documentName);
  }
  const [items, runs] = await Promise.all([
    apiJson(`/api/admin/qa/documents/${encodeURIComponent(documentName)}/items`),
    apiJson(`/api/admin/qa/runs?document_name=${encodeURIComponent(documentName)}&limit=10`),
  ]);
  renderDetail(items, runs, findDocStats(documentName));
}

function renderDetail(items, runs, docStats) {
  detailEl.replaceChildren();
  const heading = document.createElement("h1");
  heading.textContent = items.document_name;
  const meta = document.createElement("p");
  meta.className = "muted";
  meta.textContent = `${items.count} پرسش در بانک`;
  detailEl.append(heading, meta);

  const actions = document.createElement("div");
  actions.className = "qa-actions";
  const runBtn = document.createElement("button");
  runBtn.type = "button";
  runBtn.className = "primary";
  runBtn.textContent = "اجرای همه پرسش‌های این سند";
  runBtn.addEventListener("click", () => startRun(items.document_name, null, runBtn).catch(showError));
  const deleteBtn = document.createElement("button");
  deleteBtn.type = "button";
  deleteBtn.className = "ghost danger";
  deleteBtn.textContent = "حذف سند از بانک";
  deleteBtn.addEventListener("click", () => deleteDocument(items.document_name, deleteBtn).catch(showError));
  actions.append(runBtn, deleteBtn);
  detailEl.append(actions);

  if (docStats) {
    const statsTitle = document.createElement("h2");
    statsTitle.textContent = "آمار این سند";
    detailEl.append(statsTitle, documentStatsBlock(docStats));
  }

  const runBox = document.createElement("div");
  runBox.className = "stack";
  runBox.id = "runBox";
  detailEl.append(runBox);

  if (activeRunId) {
    loadRun(activeRunId).catch(showError);
  } else if (runs.length) {
    renderRunList(runs);
    if (["pending", "running"].includes(runs[0].status)) {
      activeRunId = runs[0].id;
      startPolling(runs[0].id);
    }
  }

  const list = document.createElement("div");
  list.className = "stack";
  const title = document.createElement("h2");
  title.textContent = "پرسش‌های بانک";
  list.append(title);
  for (const item of items.items || []) {
    const card = document.createElement("article");
    card.className = "card qa-item-card";
    const head = document.createElement("div");
    head.className = "qa-item-head";
    const h = document.createElement("h4");
    h.textContent = `سختی ${item.difficulty}`;
    const runOne = document.createElement("button");
    runOne.type = "button";
    runOne.className = "ghost qa-run-one";
    runOne.title = "اجرای این پرسش";
    runOne.textContent = "▶ اجرا";
    runOne.addEventListener("click", () => startRun(items.document_name, item.id, runOne).catch(showError));
    head.append(h, runOne);
    const q = document.createElement("p");
    q.className = "body";
    q.textContent = item.question;
    card.append(head, q);
    list.append(card);
  }
  detailEl.append(list);
}

function renderRunList(runs) {
  const box = document.getElementById("runBox");
  if (!box) return;
  box.replaceChildren();
  const title = document.createElement("h2");
  title.textContent = "اجراهای اخیر";
  box.append(title);
  for (const run of runs) {
    const card = document.createElement("article");
    card.className = "card";
    const h = document.createElement("h4");
    h.textContent = `${statusLabel(run.status)} · ${run.completed_count}/${run.item_count}`;
    const p = document.createElement("p");
    p.className = "count";
    p.textContent = `میانگین امتیاز ${scoreText(run.avg_match_score)} · ${run.created_at || ""}`;
    const open = document.createElement("button");
    open.type = "button";
    open.className = "ghost";
    open.textContent = "جزئیات";
    open.addEventListener("click", () => {
      activeRunId = run.id;
      loadRun(run.id).catch(showError);
    });
    card.append(h, p, open);
    box.append(card);
  }
}

async function startRun(documentName, qaItemId, button) {
  if (button) button.disabled = true;
  try {
    const body = { document_name: documentName };
    if (qaItemId) body.qa_item_id = qaItemId;
    const run = await apiJson("/api/admin/qa/runs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    activeRunId = run.id;
    await loadRun(run.id);
    startPolling(run.id);
    apiJson("/api/admin/qa/analytics").then(renderAnalytics).catch(() => {});
    refreshDocs().catch(() => {});
  } finally {
    if (button) button.disabled = false;
  }
}

function runSummaryMetrics(run) {
  const done = (run.completed_count || 0) + (run.failed_count || 0);
  return metricsGrid([
    ["پیشرفت", `${done} / ${run.item_count || 0}`],
    ["موفق", String(run.completed_count || 0)],
    ["ناموفق", String(run.failed_count || 0)],
    ["میانگین امتیاز", scoreText(run.avg_match_score)],
  ]);
}

async function loadRun(runId) {
  const run = await apiJson(`/api/admin/qa/runs/${runId}`);
  const box = document.getElementById("runBox");
  if (!box) return;
  box.replaceChildren();
  const heading = document.createElement("h2");
  heading.textContent = `اجرا ${run.id.slice(0, 8)} · ${statusLabel(run.status)}`;
  const meta = document.createElement("p");
  meta.className = "muted";
  meta.textContent = run.item_count === 1
    ? "اجرای تک‌پرسش · مقیاس امتیاز ۰–۲"
    : `${run.item_count} پرسش · مقیاس امتیاز ۰–۲`;
  box.append(heading, meta, runSummaryMetrics(run));
  if (run.error) {
    const err = document.createElement("p");
    err.className = "error";
    err.textContent = run.error;
    box.append(err);
  }
  for (const item of run.results || []) {
    const card = document.createElement("article");
    card.className = "card";
    const h = document.createElement("h4");
    h.textContent = `${statusLabel(item.status)} · امتیاز ${scoreText(item.match_score)} · اطمینان ${scoreText(item.match_confidence)}`;
    const q = document.createElement("p");
    q.className = "body";
    q.textContent = item.question;
    const ref = document.createElement("p");
    ref.className = "count";
    ref.textContent = `مرجع: ${item.reference_answer}`;
    const ans = document.createElement("p");
    ans.className = "body";
    ans.textContent = item.bot_answer || item.error || "پاسخی نیست";
    card.append(h, q, ref, ans);
    box.append(card);
  }
  if (!["pending", "running"].includes(run.status)) {
    stopPolling();
    apiJson("/api/admin/qa/analytics").then(renderAnalytics).catch(() => {});
    refreshDocs().catch(() => {});
  }
}

function startPolling(runId) {
  stopPolling();
  pollTimer = window.setInterval(() => {
    loadRun(runId).catch(showError);
  }, 2500);
}

function stopPolling() {
  if (pollTimer) {
    window.clearInterval(pollTimer);
    pollTimer = 0;
  }
}

refresh().catch(showError);
