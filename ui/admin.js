requireAuth();

const rowsEl = document.getElementById("rows");
const detailEl = document.getElementById("detail");
const errorEl = document.getElementById("error");
let selectedId = "";

document.getElementById("logout").addEventListener("click", logout);

function preview(items, field) {
  const lines = (items || []).slice(0, 3).map((item) => {
    const id = item.standard_id ? `${item.standard_id} ` : "";
    const score = item.score == null ? "" : ` (${item.score})`;
    const text = String(item.content || "").replace(/\s+/g, " ").slice(0, 180);
    return `${id}${text}${score}`.trim();
  });
  return lines.join("\n\n") || "No items";
}

function card(title, meta, body) {
  const element = document.createElement("article");
  element.className = "card";
  const heading = document.createElement("h4");
  heading.textContent = title;
  const count = document.createElement("p");
  count.className = "count";
  count.textContent = meta;
  const pre = document.createElement("pre");
  pre.dir = "auto";
  pre.textContent = body;
  element.append(heading, count, pre);
  return element;
}

function renderTurn(turn) {
  const article = document.createElement("article");
  article.className = "turn";
  const title = document.createElement("h3");
  title.dir = "auto";
  title.textContent = turn.question || "Question";
  const grid = document.createElement("div");
  grid.className = "grid";
  const datasetA = turn.dataset_a || {};
  const datasetB = turn.dataset_b || {};
  const rerank = turn.rerank || {};
  const answer = turn.answer || {};
  grid.append(
    card(
      "Dataset A",
      `${datasetA.count ?? 0} chunks · ${stageTokens(datasetA)} tokens · ids ${(datasetA.standard_ids || []).join(", ") || "—"}`,
      preview(datasetA.chunks),
    ),
    card(
      "Dataset B",
      `${datasetB.count ?? 0} clauses · ${datasetB.retrieval_calls ?? 0} calls · ${stageTokens(datasetB)} tokens`,
      preview(datasetB.clauses),
    ),
    card(
      "Rerank",
      `${rerank.model || "not applied"} · ${stageTokens(rerank)} tokens`,
      preview(rerank.clauses),
    ),
    card(
      "Answer",
      `${answer.agent || "no agent"} · ${stageTokens(answer)} tokens`,
      answer.text || turn.error || "No answer",
    ),
  );
  const total = document.createElement("p");
  total.className = "muted";
  total.textContent = `Turn total ${tokenText(turn.usage)} tokens · state ${turn.state || "—"}`;
  const raw = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = "Raw turn JSON";
  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify(turn, null, 2);
  raw.append(summary, pre);
  article.append(title, grid, total, raw);
  return article;
}

function renderDetail(session) {
  detailEl.replaceChildren();
  const heading = document.createElement("h2");
  heading.textContent = `Session ${session.id}`;
  const meta = document.createElement("p");
  meta.className = "hint";
  meta.textContent = `user ${session.user_id} · chatbot ${session.chatbot_id} · state ${session.state} · session total ${tokenText(session.usage)} tokens`;
  const turns = document.createElement("div");
  turns.className = "turns";
  for (const turn of session.turns || []) turns.append(renderTurn(turn));
  if (!(session.turns || []).length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "This session has no completed turns yet.";
    turns.append(empty);
  }
  detailEl.append(heading, meta, turns);
}

async function openSession(sessionId) {
  selectedId = sessionId;
  for (const row of rowsEl.querySelectorAll("tr")) {
    row.classList.toggle("selected", row.dataset.id === sessionId);
  }
  const detail = await apiJson(`/api/admin/sessions/${sessionId}`);
  renderDetail(detail);
}

function renderRows(sessions) {
  rowsEl.replaceChildren();
  for (const session of sessions) {
    const row = document.createElement("tr");
    row.className = "clickable";
    row.dataset.id = session.id;
    const cells = [
      session.updated_at || "",
      shortId(session.user_id),
      shortId(session.chatbot_id),
      session.state || "",
      tokenText(session.usage),
    ];
    for (const value of cells) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    row.addEventListener("click", () => openSession(session.id).catch(showError));
    rowsEl.append(row);
  }
}

function showError(exc) {
  errorEl.textContent = exc.message;
}

async function boot() {
  const user = await apiJson("/api/auth/me");
  document.getElementById("who").textContent = `${user.full_name} · ${user.role}`;
  if (user.role !== "admin") {
    errorEl.textContent = "This page is for admin users. GET /api/admin/sessions returns 403 otherwise.";
    return;
  }
  const sessions = await apiJson("/api/admin/sessions");
  renderRows(sessions);
  if (sessions.length) await openSession(sessions[0].id);
}

boot().catch(showError);
