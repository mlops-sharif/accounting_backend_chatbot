requireAuth();

const STAGES = [
  ["started", "Started"],
  ["retrieving_scope", "Dataset A"],
  ["routing", "Routing"],
  ["retrieving_full", "Dataset B"],
  ["reranking", "Rerank"],
  ["answering", "Answer"],
  ["completed", "Done"],
];

const state = {
  user: null,
  bots: [],
  botId: "",
  sessions: [],
  sessionId: "",
  busy: false,
};

const botsEl = document.getElementById("bots");
const sessionsEl = document.getElementById("sessions");
const threadEl = document.getElementById("thread");
const stagesEl = document.getElementById("stages");
const sendEl = document.getElementById("send");
const newSessionEl = document.getElementById("newSession");

document.getElementById("logout").addEventListener("click", logout);
newSessionEl.addEventListener("click", createSession);
document.getElementById("composer").addEventListener("submit", sendMessage);

function paintStages(current) {
  const order = STAGES.map(([id]) => id);
  const at = order.indexOf(current);
  stagesEl.replaceChildren();
  for (const [id, label] of STAGES) {
    const item = document.createElement("li");
    const index = order.indexOf(id);
    item.textContent = current === "failed" && id === "completed" ? "Failed" : label;
    if (current === "failed" && id === "completed") item.className = "bad";
    else if (current === id) item.className = "on";
    else if (at > index && at !== -1) item.className = "done";
    stagesEl.append(item);
  }
}

function paintThread(history) {
  threadEl.replaceChildren();
  if (!history.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = state.sessionId
      ? "No messages yet. The stage rail above updates while a question is running."
      : "Choose a chatbot, then start a session.";
    threadEl.append(empty);
    return;
  }
  for (const message of history) {
    const bubble = document.createElement("article");
    bubble.className = `bubble ${message.role === "user" ? "user" : ""}`;
    bubble.dir = "auto";
    const role = document.createElement("span");
    role.className = "role";
    role.textContent = message.role === "user" ? "User" : "Assistant";
    bubble.append(role, document.createTextNode(message.content || ""));
    threadEl.append(bubble);
  }
  threadEl.scrollTop = threadEl.scrollHeight;
}

function paintBots() {
  botsEl.replaceChildren();
  for (const bot of state.bots) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = `row${bot.id === state.botId ? " active" : ""}`;
    button.innerHTML = `${escapeHtml(bot.display_name)}<small>${escapeHtml(bot.slug)} · ${escapeHtml(shortId(bot.id))}</small>`;
    button.addEventListener("click", () => selectBot(bot.id));
    item.append(button);
    botsEl.append(item);
  }
}

function paintSessions() {
  sessionsEl.replaceChildren();
  for (const session of state.sessions) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = `row${session.id === state.sessionId ? " active" : ""}`;
    button.innerHTML = `${escapeHtml(session.state || "idle")}<small>${escapeHtml(shortId(session.id))} · ${tokenText(session.usage)} tokens</small>`;
    button.addEventListener("click", () => openSession(session.id));
    item.append(button);
    sessionsEl.append(item);
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

async function boot() {
  paintStages("idle");
  state.user = await apiJson("/api/auth/me");
  document.getElementById("who").textContent = `${state.user.full_name} · ${state.user.role}`;
  if (state.user.role === "admin") document.getElementById("adminLink").hidden = false;
  state.bots = await apiJson("/api/chatbots");
  paintBots();
  if (state.bots.length) await selectBot(state.bots[0].id);
}

async function selectBot(botId) {
  state.botId = botId;
  state.sessionId = "";
  paintBots();
  paintThread([]);
  paintStages("idle");
  newSessionEl.disabled = false;
  sendEl.disabled = true;
  state.sessions = await apiJson(`/api/chatbots/${botId}/sessions`);
  paintSessions();
}

async function createSession() {
  const created = await apiJson(`/api/chatbots/${state.botId}/sessions`, { method: "POST" });
  state.sessions = await apiJson(`/api/chatbots/${state.botId}/sessions`);
  await openSession(created.id);
  paintSessions();
}

async function openSession(sessionId) {
  state.sessionId = sessionId;
  sendEl.disabled = state.busy;
  paintSessions();
  const detail = await apiJson(`/api/sessions/${sessionId}`);
  paintStages(detail.state || "idle");
  paintThread(detail.history || []);
}

async function sendMessage(event) {
  event.preventDefault();
  if (!state.sessionId || state.busy) return;
  const question = document.getElementById("question").value.trim();
  if (!question) return;
  state.busy = true;
  sendEl.disabled = true;
  document.getElementById("question").value = "";
  paintThread([...(threadHistory()), { role: "user", content: question }]);
  try {
    const response = await api(`/api/sessions/${state.sessionId}/messages`, {
      method: "POST",
      json: { question },
    });
    if (!response.ok || !response.body) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "The message failed");
    }
    await readStages(response.body);
    await openSession(state.sessionId);
    state.sessions = await apiJson(`/api/chatbots/${state.botId}/sessions`);
    paintSessions();
  } catch (exc) {
    paintStages("failed");
    const note = document.createElement("p");
    note.className = "error";
    note.textContent = exc.message;
    threadEl.append(note);
  } finally {
    state.busy = false;
    sendEl.disabled = !state.sessionId;
  }
}

function threadHistory() {
  return [...threadEl.querySelectorAll(".bubble")].map((bubble) => ({
    role: bubble.classList.contains("user") ? "user" : "assistant",
    content: bubble.lastChild.textContent || "",
  }));
}

async function readStages(body) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const chunk = await reader.read();
    if (chunk.done) break;
    buffer += decoder.decode(chunk.value, { stream: true });
    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";
    for (const frame of frames) {
      const line = frame.split("\n").find((item) => item.startsWith("data:"));
      if (!line) continue;
      const event = JSON.parse(line.slice(5).trim());
      paintStages(event.state || "started");
    }
  }
}

boot().catch((exc) => {
  document.getElementById("who").textContent = exc.message;
});
