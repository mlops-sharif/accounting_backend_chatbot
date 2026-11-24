requireAuth();

const RUNNING = new Set([
  "started",
  "analyzing",
  "retrieving_scope",
  "reranking_scope",
  "routing",
  "retrieving_full",
  "reranking",
  "checking",
  "answering",
]);

const params = new URLSearchParams(location.search);
const state = {
  sessionId: params.get("session") || "",
  session: null,
  sessions: [],
  examples: [],
  busy: false,
  poll: 0,
  clock: 0,
};

const threadEl = document.getElementById("thread");
const sessionsEl = document.getElementById("sessions");
const sendEl = document.getElementById("send");

if (!state.sessionId) location.href = "bots.html";

document.getElementById("logout").addEventListener("click", logout);
document.getElementById("newSession").addEventListener("click", createSession);
document.getElementById("composer").addEventListener("submit", sendMessage);
sessionsEl.addEventListener("change", () => {
  if (sessionsEl.value && sessionsEl.value !== state.sessionId) {
    location.href = `chat.html?session=${encodeURIComponent(sessionsEl.value)}`;
  }
});

function lastUserAt(detail) {
  const history = detail.history || [];
  for (let index = history.length - 1; index >= 0; index -= 1) {
    if (history[index].role === "user" && history[index].created_at) return history[index].created_at;
  }
  return "";
}

function bubble(message) {
  const article = document.createElement("article");
  article.className = `bubble${message.role === "user" ? " user" : ""}`;
  const when = document.createElement("time");
  when.textContent = message.role === "user" ? "شما" : "پاسخ";
  if (message.created_at) when.textContent += ` · ${formatClock(message.created_at)}`;
  article.append(when);
  if (message.role === "assistant") {
    article.classList.add("markdown");
    const body = document.createElement("div");
    body.innerHTML = renderMarkdown(message.content || "");
    article.append(body);
  } else {
    article.append(document.createTextNode(message.content || ""));
  }
  return article;
}

function progressCard(detail) {
  const card = document.createElement("article");
  card.className = "progress";
  const stages = detail.stages || [];
  const current = stages.find((item) => item.status === "current" || item.status === "failed");
  const head = document.createElement("div");
  head.className = "progress-head";
  const title = document.createElement("strong");
  title.textContent = current ? `در حال ${current.label}…` : "در حال پردازش…";
  const time = document.createElement("span");
  time.className = "elapsed";
  time.textContent = elapsedText(lastUserAt(detail));
  head.append(title, time);
  const bar = document.createElement("div");
  bar.className = "bar";
  const list = document.createElement("ol");
  list.className = "steps";
  for (const stage of stages) {
    const segment = document.createElement("span");
    segment.className = stage.status;
    bar.append(segment);
    const item = document.createElement("li");
    item.className = stage.status;
    item.textContent = stage.label;
    list.append(item);
  }
  card.append(head, bar, list);
  return card;
}

function paintThread() {
  const detail = state.session;
  threadEl.replaceChildren();
  if (!detail) return;
  for (const message of detail.history || []) threadEl.append(bubble(message));
  if (RUNNING.has(detail.state)) threadEl.append(progressCard(detail));
  if (detail.state === "failed") {
    const last = (detail.turns || [])[(detail.turns || []).length - 1];
    if (last && last.error) {
      const note = document.createElement("p");
      note.className = "error";
      note.textContent = last.error;
      threadEl.append(note);
    }
  }
  const history = detail.history || [];
  const idle = !RUNNING.has(detail.state);
  if (idle && history.length === 0 && state.examples.length) {
    threadEl.append(suggestionBlock("نمونه پرسش", state.examples));
  }
  const followups = idle && detail.state === "completed" ? detail.followups || [] : [];
  if (followups.length) threadEl.append(suggestionBlock("پرسش بعدی", followups));
  threadEl.scrollTop = threadEl.scrollHeight;
  sendEl.disabled = state.busy || RUNNING.has(detail.state);
}

function paintSessions() {
  const current = sessionsEl.value;
  sessionsEl.replaceChildren();
  const listed = [...state.sessions];
  if (state.session && !listed.some((session) => session.id === state.sessionId)) {
    listed.unshift({ id: state.sessionId, state: state.session.state, title: "" });
  }
  for (const session of listed) {
    const option = document.createElement("option");
    option.value = session.id;
    option.textContent = session.title || `${session.state || "idle"} · ${shortId(session.id)}`;
    sessionsEl.append(option);
  }
  if ([...sessionsEl.options].some((option) => option.value === state.sessionId)) {
    sessionsEl.value = state.sessionId;
  } else if (current) {
    sessionsEl.value = current;
  }
}

function applyDetail(detail) {
  state.session = detail;
  paintThread();
  if (RUNNING.has(detail.state)) startPoll();
  else stopPoll();
}

function startPoll() {
  if (!state.poll) state.poll = setInterval(() => refresh().catch(() => {}), 1000);
  if (!state.clock) {
    state.clock = setInterval(() => {
      const elapsed = document.querySelector(".elapsed");
      if (elapsed && state.session) elapsed.textContent = elapsedText(lastUserAt(state.session));
    }, 1000);
  }
}

function stopPoll() {
  clearInterval(state.poll);
  clearInterval(state.clock);
  state.poll = 0;
  state.clock = 0;
}

async function refresh() {
  const detail = await apiJson(`/api/sessions/${state.sessionId}`);
  applyDetail(detail);
}

async function loadSessions() {
  if (!state.session) return;
  state.sessions = await apiJson(`/api/chatbots/${state.session.chatbot_id}/sessions`);
  paintSessions();
}

async function createSession() {
  if (!state.session) return;
  const created = await apiJson(`/api/chatbots/${state.session.chatbot_id}/sessions`, { method: "POST" });
  location.href = `chat.html?session=${encodeURIComponent(created.id)}`;
}

function suggestionBlock(title, questions) {
  const box = document.createElement("div");
  box.className = "suggestions";
  const label = document.createElement("p");
  label.className = "suggestions-label";
  label.textContent = title;
  box.append(label);
  const row = document.createElement("div");
  row.className = "suggestion-list";
  for (const question of questions) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "suggestion";
    button.textContent = question;
    button.addEventListener("click", () => {
      submitQuestion(question);
    });
    row.append(button);
  }
  box.append(row);
  return box;
}

function readyToAsk(question) {
  if (!state.sessionId || state.busy || RUNNING.has(state.session && state.session.state)) return false;
  return Boolean((question || "").trim());
}

async function sendMessage(event) {
  event.preventDefault();
  const input = document.getElementById("question");
  const question = input.value.trim();
  if (!readyToAsk(question)) return;
  input.value = "";
  await submitQuestion(question);
}

async function submitQuestion(question) {
  if (!state.sessionId || state.busy || RUNNING.has(state.session && state.session.state)) return;
  const text = (question || "").trim();
  if (!text) return;
  state.busy = true;
  sendEl.disabled = true;
  const history = [...(state.session.history || []), { role: "user", content: text, created_at: new Date().toISOString() }];
  state.session = { ...state.session, history, state: "started", stages: [], followups: [] };
  paintThread();
  startPoll();
  try {
    const response = await api(`/api/sessions/${state.sessionId}/messages`, {
      method: "POST",
      json: { question: text },
    });
    if (!response.ok || !response.body) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "ارسال پیام ناموفق بود");
    }
    await readStages(response.body);
    await refresh();
    await loadSessions();
  } catch (exc) {
    const note = document.createElement("p");
    note.className = "error";
    note.textContent = exc.message;
    threadEl.append(note);
  } finally {
    state.busy = false;
    if (state.session) sendEl.disabled = RUNNING.has(state.session.state);
  }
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
      const payload = JSON.parse(line.slice(5).trim());
      if (!payload.stages) continue;
      const next = { ...state.session, state: payload.state, stages: payload.stages };
      if (Array.isArray(payload.followups)) next.followups = payload.followups;
      state.session = next;
      paintThread();
    }
  }
}

async function boot() {
  const user = await apiJson("/api/auth/me");
  document.getElementById("who").textContent = user.full_name;
  if (user.role === "admin") {
    document.getElementById("adminLink").hidden = false;
    const libraryLink = document.getElementById("libraryLink");
    if (libraryLink) libraryLink.hidden = false;
  }
  const detail = await apiJson(`/api/sessions/${state.sessionId}`);
  applyDetail(detail);
  document.getElementById("back").href = `sessions.html?bot=${encodeURIComponent(detail.chatbot_id)}`;
  try {
    const examples = await apiJson(`/api/chatbots/${detail.chatbot_id}/example-questions`);
    state.examples = examples.questions || [];
  } catch {
    state.examples = [];
  }
  if ((detail.history || []).length === 0) paintThread();
  await loadSessions();
}

boot().catch((exc) => {
  document.getElementById("who").textContent = exc.message;
});
