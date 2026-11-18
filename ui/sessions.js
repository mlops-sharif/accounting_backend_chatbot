requireAuth();

const params = new URLSearchParams(location.search);
const botId = params.get("bot") || "";
const listEl = document.getElementById("list");
const errorEl = document.getElementById("error");

if (!botId) location.href = "bots.html";

document.getElementById("logout").addEventListener("click", logout);
document.getElementById("fresh").addEventListener("click", createSession);

function row(session) {
  const article = document.createElement("article");
  article.className = "session-row";
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "icon-button";
  remove.textContent = "حذف";
  remove.addEventListener("click", () => removeSession(session.id, remove));
  const open = document.createElement("button");
  open.type = "button";
  open.className = "open";
  const title = document.createElement("strong");
  title.textContent = session.title || "گفتگو";
  const when = document.createElement("time");
  when.textContent = formatWhen(session.updated_at || session.created_at);
  open.append(title, when);
  open.addEventListener("click", () => {
    location.href = `chat.html?session=${encodeURIComponent(session.id)}`;
  });
  article.append(remove, open);
  return article;
}

async function removeSession(sessionId, button) {
  if (!window.confirm("این گفتگو حذف شود؟")) return;
  errorEl.textContent = "";
  button.disabled = true;
  try {
    const response = await api(`/api/sessions/${sessionId}`, { method: "DELETE" });
    if (!response.ok && response.status !== 204) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "حذف ناموفق بود");
    }
    await load();
  } catch (exc) {
    errorEl.textContent = exc.message;
    button.disabled = false;
  }
}

async function createSession() {
  errorEl.textContent = "";
  const button = document.getElementById("fresh");
  button.disabled = true;
  try {
    const created = await apiJson(`/api/chatbots/${botId}/sessions`, { method: "POST" });
    location.href = `chat.html?session=${encodeURIComponent(created.id)}`;
  } catch (exc) {
    errorEl.textContent = exc.message;
    button.disabled = false;
  }
}

async function load() {
  const sessions = await apiJson(`/api/chatbots/${botId}/sessions`);
  listEl.replaceChildren();
  if (!sessions.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "هنوز گفتگویی ثبت نشده است.";
    listEl.append(empty);
    return;
  }
  for (const session of sessions) listEl.append(row(session));
}

async function boot() {
  const user = await apiJson("/api/auth/me");
  document.getElementById("who").textContent = `${user.full_name} · ${user.role === "admin" ? "مدیر" : "کاربر"}`;
  if (user.role === "admin") {
    document.getElementById("adminLink").hidden = false;
    const libraryLink = document.getElementById("libraryLink");
    if (libraryLink) libraryLink.hidden = false;
  }
  const bots = await apiJson("/api/chatbots");
  const bot = bots.find((item) => item.id === botId);
  if (!bot) {
    errorEl.textContent = "چت‌بات پیدا نشد.";
    return;
  }
  document.getElementById("title").textContent = bot.display_name;
  document.getElementById("crumb").textContent = "چت‌بات‌ها";
  await load();
}

boot().catch((exc) => {
  errorEl.textContent = exc.message;
});
