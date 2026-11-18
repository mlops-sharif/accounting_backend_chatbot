requireAuth();

const rowsEl = document.getElementById("rows");
const documentsEl = document.getElementById("documents");
const errorEl = document.getElementById("error");
const statusEl = document.getElementById("uploadStatus");
const standardEl = document.getElementById("standard");
const uploadBtn = document.getElementById("uploadBtn");
const formEl = document.getElementById("uploadForm");

let datasets = [];
let standards = [];
let selectedId = "";
let documents = [];
let timer = 0;
const watchingIds = new Set();

document.getElementById("logout").addEventListener("click", logout);
document.getElementById("refresh").addEventListener("click", () => reload().catch(showError));
formEl.addEventListener("submit", (event) => {
  event.preventDefault();
  upload().catch(showError);
});
standardEl.addEventListener("change", syncUploadEnabled);

function showError(exc) {
  errorEl.textContent = exc.message || String(exc);
}

function parseBadge(item) {
  if (item.parse_status === "done" || item.parsed) {
    return { kind: "ok", label: "پارس شده" };
  }
  if (item.parse_status === "parsing") {
    const percent = typeof item.progress === "number" ? ` ${Math.round(item.progress * 100)}٪` : "";
    return { kind: "run", label: `در حال پارس${percent}` };
  }
  if (item.parse_status === "failed") return { kind: "bad", label: "پارس ناموفق" };
  return { kind: "wait", label: "پارس نشده" };
}

function indexBadge(item) {
  if (item.indexed == null || item.elastic_chunks == null) return { kind: "wait", label: "Elastic نامشخص" };
  if (item.indexed || item.elastic_chunks > 0) return { kind: "ok", label: "ایندکس شده" };
  return { kind: "bad", label: "ایندکس نشده" };
}

function selectedStandard() {
  return standards.find((item) => item.id === standardEl.value) || null;
}

function syncUploadEnabled() {
  const standard = selectedStandard();
  const blocked = !selectedId || !standard || !standard.checker;
  uploadBtn.disabled = blocked;
  if (!selectedId) {
    statusEl.textContent = "ابتدا یک مجموعه را انتخاب کنید.";
    return;
  }
  if (standard && !standard.checker) {
    statusEl.textContent = "این استاندارد هنوز بررسی‌کننده ندارد.";
    return;
  }
  if (statusEl.textContent === "این استاندارد هنوز بررسی‌کننده ندارد." || statusEl.textContent === "ابتدا یک مجموعه را انتخاب کنید.") {
    statusEl.textContent = "";
  }
}

function renderDatasets() {
  rowsEl.replaceChildren();
  if (!datasets.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "مجموعه‌ای در RAGFlow نیست.";
    rowsEl.append(empty);
    return;
  }
  for (const dataset of datasets) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = dataset.id === selectedId ? "row active" : "row";
    const title = document.createElement("strong");
    title.textContent = dataset.name || dataset.id;
    const meta = document.createElement("small");
    meta.textContent = `${dataset.document_count} سند · ${dataset.chunk_count} قطعه`;
    button.append(title, meta);
    button.addEventListener("click", () => {
      selectedId = dataset.id;
      renderDatasets();
      loadDocuments().catch(showError);
    });
    rowsEl.append(button);
  }
}

function cell(text) {
  const td = document.createElement("td");
  td.textContent = text;
  return td;
}

function badgeCell(badge, detail) {
  const td = document.createElement("td");
  const mark = document.createElement("span");
  mark.className = `badge ${badge.kind}`;
  mark.textContent = badge.label;
  td.append(mark);
  if (detail) {
    const note = document.createElement("span");
    note.className = "badge-note";
    note.textContent = detail;
    td.append(note);
  }
  return td;
}

function renderDocuments(payload) {
  documents = payload.documents || [];
  documentsEl.replaceChildren();
  if (payload.elastic_error) {
    const warning = document.createElement("p");
    warning.className = "error";
    warning.textContent = payload.elastic_error;
    documentsEl.append(warning);
  }
  if (!documents.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "این مجموعه هنوز سندی ندارد.";
    documentsEl.append(empty);
    syncWatch();
    return;
  }
  const parsedCount = documents.filter((item) => item.parsed || item.parse_status === "done").length;
  const indexedCount = documents.filter((item) => item.indexed).length;
  const summary = document.createElement("p");
  summary.className = "muted";
  summary.textContent = `${parsedCount} از ${documents.length} پارس شده در RAGFlow · ${indexedCount} از ${documents.length} ایندکس شده در Elastic`;
  documentsEl.append(summary);
  const table = document.createElement("table");
  table.className = "tokens";
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const label of ["نام", "شناسه", "عنوان", "پارس RAGFlow", "ایندکس Elastic", "محلی", "پیام", ""]) {
    const th = document.createElement("th");
    th.textContent = label;
    headRow.append(th);
  }
  head.append(headRow);
  const body = document.createElement("tbody");
  for (const item of documents) {
    const row = document.createElement("tr");
    row.append(
      cell(item.name || "—"),
      cell(item.standard_id || "—"),
      cell(item.standard_title || "—"),
      badgeCell(parseBadge(item), `${item.chunk_count ?? 0} قطعه`),
      badgeCell(indexBadge(item), item.elastic_chunks == null ? "" : `${item.elastic_chunks} قطعه`),
      cell(item.local_file ? "بله" : "خیر"),
      cell(item.note || item.message || ""),
    );
    const actions = document.createElement("td");
    actions.className = "row-actions";
    if (item.parse_status === "done") {
      const indexBtn = document.createElement("button");
      indexBtn.type = "button";
      indexBtn.className = "ghost";
      indexBtn.textContent = item.indexed ? "به‌روزرسانی ایندکس" : "ایندکس در Elastic";
      indexBtn.addEventListener("click", () => indexDocument(item, indexBtn).catch(showError));
      actions.append(indexBtn);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ghost danger";
    remove.textContent = "حذف";
    remove.addEventListener("click", () => removeDocument(item, remove).catch(showError));
    actions.append(remove);
    row.append(actions);
    body.append(row);
  }
  table.append(head, body);
  documentsEl.append(table);
  syncWatch();
}

function syncWatch() {
  for (const item of documents) {
    if (!watchingIds.has(item.id)) continue;
    if (item.parse_status === "failed") watchingIds.delete(item.id);
    if (item.parse_status === "done" && (item.elastic_chunks > 0 || item.note)) {
      watchingIds.delete(item.id);
    }
  }
  const parsing = documents.some((item) => item.parse_status === "parsing" || watchingIds.has(item.id));
  if (parsing && !timer) {
    timer = window.setInterval(() => loadDocuments().catch(showError), 4000);
  }
  if (!parsing && timer) {
    window.clearInterval(timer);
    timer = 0;
  }
}

async function loadDocuments() {
  if (!selectedId) {
    documentsEl.replaceChildren();
    return;
  }
  const payload = await apiJson(`/api/admin/library/datasets/${encodeURIComponent(selectedId)}/documents`);
  renderDocuments(payload);
  syncUploadEnabled();
}

async function reload() {
  errorEl.textContent = "";
  datasets = await apiJson("/api/admin/library/datasets");
  if (selectedId && !datasets.some((dataset) => dataset.id === selectedId)) selectedId = "";
  if (!selectedId && datasets.length) selectedId = datasets[0].id;
  renderDatasets();
  await loadDocuments();
}

async function upload() {
  errorEl.textContent = "";
  if (!selectedId) throw new Error("ابتدا یک مجموعه را انتخاب کنید.");
  const standard = selectedStandard();
  if (!standard || !standard.checker) throw new Error("این استاندارد هنوز بررسی‌کننده ندارد.");
  const file = document.getElementById("markdown").files[0];
  if (!file) throw new Error("یک فایل مارک‌داون انتخاب کنید.");
  const body = new FormData();
  body.set("standard_id", standard.id);
  body.set("file", file);
  uploadBtn.disabled = true;
  statusEl.textContent = "در حال بارگذاری…";
  try {
    const response = await api(`/api/admin/library/datasets/${encodeURIComponent(selectedId)}/documents`, {
      method: "POST",
      body,
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = payload.detail || "بارگذاری ناموفق بود";
      throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
    }
    if (payload.document_id) watchingIds.add(payload.document_id);
    formEl.reset();
    standardEl.value = standard.id;
    statusEl.textContent = "فایل به RAGFlow فرستاده شد و پردازش آن در جریان است.";
    await reload();
  } catch (exc) {
    statusEl.textContent = "";
    throw exc;
  } finally {
    syncUploadEnabled();
  }
}

async function indexDocument(item, button) {
  errorEl.textContent = "";
  button.disabled = true;
  try {
    await apiJson(
      `/api/admin/library/datasets/${encodeURIComponent(selectedId)}/documents/${encodeURIComponent(item.id)}/index`,
      { method: "POST" },
    );
    statusEl.textContent = "قطعه‌ها در جستجوی کلیدواژه ذخیره شدند.";
    await loadDocuments();
  } finally {
    button.disabled = false;
  }
}

async function removeDocument(item, button) {
  const label = item.standard_id || item.name || "این سند";
  if (!window.confirm(`${label} از RAGFlow، جستجوی کلیدواژه و دیسک حذف شود؟`)) return;
  errorEl.textContent = "";
  button.disabled = true;
  const response = await api(
    `/api/admin/library/datasets/${encodeURIComponent(selectedId)}/documents/${encodeURIComponent(item.id)}`,
    { method: "DELETE" },
  );
  if (!response.ok && response.status !== 204) {
    const body = await response.json().catch(() => ({}));
    button.disabled = false;
    const detail = body.detail || "حذف ناموفق بود";
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  watchingIds.delete(item.id);
  statusEl.textContent = "سند حذف شد.";
  await reload();
}

async function boot() {
  const user = await apiJson("/api/auth/me");
  document.getElementById("who").textContent = `${user.full_name} · ${user.role === "admin" ? "مدیر" : user.role}`;
  if (user.role !== "admin") {
    errorEl.textContent = "این صفحه فقط برای مدیر است.";
    uploadBtn.disabled = true;
    return;
  }
  standards = await apiJson("/api/admin/library/standards");
  standardEl.replaceChildren();
  for (const standard of standards) {
    const option = document.createElement("option");
    option.value = standard.id;
    option.textContent = standard.checker ? standard.display_name : `${standard.display_name} (بدون بررسی)`;
    standardEl.append(option);
  }
  await reload();
}

boot().catch(showError);
