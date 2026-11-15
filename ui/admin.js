requireAuth();

function scoreText(value) {
  if (value == null || value === "") return "—";
  const number = Number(value);
  if (Number.isNaN(number)) return "—";
  return number.toFixed(3);
}

const TOKEN_ROWS = [
  ["embedding", "امبدینگ"],
  ["reranker", "ریرنکر"],
  ["llm", "مدل پاسخ"],
];

const rowsEl = document.getElementById("rows");
const detailEl = document.getElementById("detail");
const errorEl = document.getElementById("error");
let selectedId = "";

document.getElementById("logout").addEventListener("click", logout);
document.getElementById("refresh").addEventListener("click", () => refreshList().catch(showError));

function fileName(item) {
  return item.document_name || item.standard_title || item.standard_id || "بدون نام";
}

function scoreLine(item) {
  const mix = item.mix_score != null ? item.mix_score : item.score;
  const rerank = item.rerank_score != null ? ` · ریرنک ${scoreText(item.rerank_score)}` : "";
  return `BM25 ${scoreText(item.keyword_score)} · امبدینگ ${scoreText(item.embedding_score)} · ترکیب ${scoreText(mix)}${rerank}`;
}

function scopeList(items) {
  const list = document.createElement("div");
  list.className = "hits";
  if (!items || !items.length) {
    list.textContent = "موردی نیست";
    return list;
  }
  for (const item of items) {
    const row = document.createElement("article");
    row.className = "hit";
    const header = document.createElement("header");
    const file = document.createElement("strong");
    file.className = "file";
    file.textContent = fileName(item);
    const scores = document.createElement("span");
    scores.className = "scores";
    scores.textContent = scoreLine(item);
    header.append(file, scores);
    row.append(header);
    list.append(row);
  }
  return list;
}

function clauseList(items) {
  const list = document.createElement("div");
  list.className = "hits";
  if (!items || !items.length) {
    list.textContent = "موردی نیست";
    return list;
  }
  for (const item of items) {
    const row = document.createElement("article");
    row.className = "hit";
    const header = document.createElement("header");
    const file = document.createElement("strong");
    file.className = "file";
    file.textContent = fileName(item);
    const scores = document.createElement("span");
    scores.className = "scores";
    scores.textContent = scoreLine(item);
    header.append(file, scores);
    const body = document.createElement("p");
    body.className = "body";
    body.textContent = String(item.content || "");
    row.append(header, body);
    list.append(row);
  }
  return list;
}

function section(title, meta, body) {
  const element = document.createElement("article");
  element.className = "card";
  const heading = document.createElement("h4");
  heading.textContent = title;
  const count = document.createElement("p");
  count.className = "count";
  count.textContent = meta;
  element.append(heading, count, body);
  return element;
}

function metric(label, value) {
  const element = document.createElement("article");
  element.className = "metric";
  const name = document.createElement("span");
  name.textContent = label;
  const strong = document.createElement("strong");
  strong.textContent = value;
  element.append(name, strong);
  return element;
}

function timeline(stages) {
  const bar = document.createElement("div");
  bar.className = "bar";
  const stamped = (stages || []).filter((stage) => stage.at);
  if (!stamped.length) {
    const segment = document.createElement("span");
    segment.className = "pending";
    bar.append(segment);
    return bar;
  }
  const times = stamped.map((stage) => Date.parse(stage.at));
  const spans = stamped.map((stage, index) => {
    const next = times[index + 1];
    const ms = next == null || Number.isNaN(next) ? 1 : Math.max(next - times[index], 1);
    return { stage, ms };
  });
  const total = spans.reduce((sum, item) => sum + item.ms, 0) || 1;
  for (const item of spans) {
    const segment = document.createElement("span");
    segment.className = item.stage.status === "failed" ? "failed" : "done";
    segment.style.flexGrow = String(item.ms / total);
    segment.title = item.stage.label;
    bar.append(segment);
  }
  return bar;
}

function tokenTable(turn) {
  const table = document.createElement("table");
  table.className = "tokens";
  const head = document.createElement("tr");
  for (const label of ["مرحله", "ورودی", "خروجی", "جمع"]) {
    const cell = document.createElement("th");
    cell.textContent = label;
    head.append(cell);
  }
  const body = document.createElement("tbody");
  body.append(head);
  const models = (turn.usage && turn.usage.models) || {};
  for (const [key, label] of TOKEN_ROWS) {
    const bucket = models[key] || {};
    const tokens = bucket.tokens;
    const name = bucket.model ? `${label} · ${bucket.model}` : label;
    const row = document.createElement("tr");
    for (const value of [name, tokenCell(tokens, "prompt_tokens"), tokenCell(tokens, "completion_tokens"), tokenCell(tokens, "total_tokens")]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    body.append(row);
  }
  table.append(body);
  return table;
}

function rerankHeader(rerank) {
  const parts = [rerank.model || "اعمال نشد"];
  if (rerank.model) parts.push(`${rerank.count ?? 0} بند`);
  const cap = Number(rerank.final_chunks);
  if (cap > 0) parts.push(`سقف ${cap}`);
  if (rerank.score_floor != null && Number(rerank.score_floor) > 0) parts.push(`کف ${scoreText(rerank.score_floor)}`);
  return parts.join(" · ");
}

function renderTurn(turn) {
  const article = document.createElement("article");
  article.className = "turn";
  const title = document.createElement("h3");
  title.textContent = turn.question || "سؤال";
  const grid = document.createElement("div");
  grid.className = "stack";
  const datasetA = turn.dataset_a || {};
  const datasetB = turn.dataset_b || {};
  const rerank = turn.rerank || {};
  const answer = turn.answer || {};
  const answerBody = document.createElement("p");
  answerBody.className = "body";
  answerBody.textContent = answer.text || turn.error || "پاسخی نیست";
  grid.append(
    section("مجموعه الف", `${datasetA.count ?? 0} سند · شناسه‌ها ${(datasetA.standard_ids || []).join("، ") || "—"}`, scopeList(datasetA.chunks)),
    section("مجموعه ب", `${datasetB.count ?? 0} بند · ${datasetB.retrieval_calls ?? 0} فراخوانی`, clauseList(datasetB.clauses)),
    section("بازرتبه‌بندی ب", rerankHeader(rerank), clauseList(rerank.clauses)),
    section("پاسخ", answer.agent || "بدون عامل", answerBody),
  );
  const started = (turn.progress || [])[0];
  const log = document.createElement("p");
  log.className = "log";
  log.textContent = `${turn.state || "—"} · ${turn.question || ""} · ${formatClock(started && started.at)}`;
  article.append(title, timeline(turn.stages || []), tokenTable(turn), grid, log);
  return article;
}

function renderDetail(session) {
  detailEl.replaceChildren();
  const turns = session.turns || [];
  const failed = turns.filter((turn) => turn.state === "failed" || turn.error).length;
  const calls = turns.reduce((sum, turn) => sum + Number((turn.dataset_b && turn.dataset_b.retrieval_calls) || 0), 0);
  const events = turns.reduce((sum, turn) => sum + ((turn.progress && turn.progress.length) || 0), 0);
  const heading = document.createElement("h1");
  heading.textContent = "جزئیات ردیابی";
  const meta = document.createElement("p");
  meta.className = "muted";
  meta.textContent = `${shortId(session.chatbot_id)} · ${shortId(session.user_id)} · ${session.state || "—"} · ماندگاری ${formatTtl(session.ttl_seconds)}`;
  const metrics = document.createElement("div");
  metrics.className = "metrics";
  const usage = session.usage || {};
  metrics.append(
    metric("امبدینگ", tokenText(usage.embedding)),
    metric("ریرنکر", tokenText(usage.reranker)),
    metric("مدل پاسخ", tokenText(usage.llm)),
    metric("نوبت‌ها", String(turns.length)),
    metric("خطاها", String(failed)),
    metric("فراخوانی مجموعه ب", String(calls)),
    metric("رویداد مرحله", String(events)),
  );
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "ghost";
  remove.textContent = "حذف ردیابی";
  remove.addEventListener("click", () => deleteTrace(session.id, remove));
  detailEl.append(heading, meta, metrics, remove);
  if (!turns.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "این جلسه هنوز نوبت تکمیل‌شده‌ای ندارد.";
    detailEl.append(empty);
    return;
  }
  for (const turn of turns) detailEl.append(renderTurn(turn));
}

async function openSession(sessionId) {
  selectedId = sessionId;
  for (const button of rowsEl.querySelectorAll("button")) {
    button.classList.toggle("active", button.dataset.id === sessionId);
  }
  const detail = await apiJson(`/api/admin/sessions/${sessionId}`);
  renderDetail(detail);
}

function renderRows(sessions) {
  rowsEl.replaceChildren();
  for (const session of sessions) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "row";
    button.dataset.id = session.id;
    const title = document.createElement("span");
    title.textContent = session.title || session.state || "گفتگو";
    const meta = document.createElement("small");
    meta.textContent = `${formatTtl(session.ttl_seconds)} · ${tokenText(session.usage)} توکن`;
    button.append(title, meta);
    button.addEventListener("click", () => openSession(session.id).catch(showError));
    rowsEl.append(button);
  }
}

function showError(exc) {
  errorEl.textContent = exc.message;
}

async function deleteTrace(sessionId, button) {
  if (!window.confirm("این ردیابی حذف شود؟")) return;
  button.disabled = true;
  const response = await api(`/api/admin/sessions/${sessionId}`, { method: "DELETE" });
  if (!response.ok && response.status !== 204) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || "حذف ناموفق بود");
  }
  if (selectedId === sessionId) {
    selectedId = "";
    detailEl.replaceChildren();
  }
  await refreshList();
}

async function refreshList() {
  const sessions = await apiJson("/api/admin/sessions");
  renderRows(sessions);
  if (selectedId && sessions.some((session) => session.id === selectedId)) {
    await openSession(selectedId);
    return;
  }
  selectedId = "";
  if (!sessions.length) detailEl.replaceChildren();
}

async function boot() {
  const user = await apiJson("/api/auth/me");
  document.getElementById("who").textContent = `${user.full_name} · ${user.role === "admin" ? "مدیر" : user.role}`;
  if (user.role !== "admin") {
    errorEl.textContent = "این صفحه فقط برای مدیر است.";
    return;
  }
  await refreshList();
  const sessions = await apiJson("/api/admin/sessions");
  if (!selectedId && sessions.length) await openSession(sessions[0].id);
  setInterval(() => refreshList().catch(showError), 10000);
}

boot().catch(showError);
