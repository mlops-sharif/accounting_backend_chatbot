requireAuth();

const rowsEl = document.getElementById("rows");
const detailEl = document.getElementById("detail");
const errorEl = document.getElementById("error");
let selectedDoc = "";
let pollTimer = 0;
let activeRunId = "";

const importForm = document.getElementById("importForm");
const importStatus = document.getElementById("importStatus");
const importBtn = document.getElementById("importBtn");

document.getElementById("logout").addEventListener("click", logout);
document.getElementById("refresh").addEventListener("click", () => refresh().catch(showError));
importForm.addEventListener("submit", (event) => {
  event.preventDefault();
  uploadQa().catch(showError);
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

async function refresh() {
  errorEl.textContent = "";
  const me = await apiJson("/api/auth/me");
  if (me.role !== "admin") {
    location.href = "bots.html";
    return;
  }
  document.getElementById("who").textContent = me.username || me.full_name || "";
  const docs = await apiJson("/api/admin/qa/documents");
  renderDocs(docs);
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

function renderDocs(docs) {
  rowsEl.replaceChildren();
  for (const doc of docs) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "row";
    button.dataset.name = doc.document_name;
    button.classList.toggle("active", doc.document_name === selectedDoc);
    const title = document.createElement("span");
    title.textContent = doc.document_name;
    const meta = document.createElement("small");
    meta.textContent = `${doc.question_count} پرسش`;
    button.append(title, meta);
    button.addEventListener("click", () => openDocument(doc.document_name).catch(showError));
    rowsEl.append(button);
  }
}

async function openDocument(documentName) {
  selectedDoc = documentName;
  for (const button of rowsEl.querySelectorAll("button")) {
    button.classList.toggle("active", button.dataset.name === documentName);
  }
  const [items, runs] = await Promise.all([
    apiJson(`/api/admin/qa/documents/${encodeURIComponent(documentName)}/items`),
    apiJson(`/api/admin/qa/runs?document_name=${encodeURIComponent(documentName)}&limit=10`),
  ]);
  renderDetail(items, runs);
}

function renderDetail(items, runs) {
  detailEl.replaceChildren();
  const heading = document.createElement("h1");
  heading.textContent = items.document_name;
  const meta = document.createElement("p");
  meta.className = "muted";
  meta.textContent = `${items.count} پرسش در بانک`;
  const runBtn = document.createElement("button");
  runBtn.type = "button";
  runBtn.textContent = "اجرای همه پرسش‌های این سند";
  runBtn.addEventListener("click", () => startRun(items.document_name, runBtn).catch(showError));
  detailEl.append(heading, meta, runBtn);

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
    card.className = "card";
    const h = document.createElement("h4");
    h.textContent = `سختی ${item.difficulty}`;
    const q = document.createElement("p");
    q.className = "body";
    q.textContent = item.question;
    card.append(h, q);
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

async function startRun(documentName, button) {
  button.disabled = true;
  try {
    const run = await apiJson("/api/admin/qa/runs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ document_name: documentName }),
    });
    activeRunId = run.id;
    await loadRun(run.id);
    startPolling(run.id);
  } finally {
    button.disabled = false;
  }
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
  meta.textContent = `${run.completed_count}/${run.item_count} انجام · ${run.failed_count} خطا · میانگین ${scoreText(run.avg_match_score)}`;
  box.append(heading, meta);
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
