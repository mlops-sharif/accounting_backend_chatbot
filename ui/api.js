/* Shared calls for the reference UI. The API base is this page's origin. */

const TOKEN_KEY = "chatbot.token";

function token() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

function setToken(value) {
  if (value) localStorage.setItem(TOKEN_KEY, value);
  else localStorage.removeItem(TOKEN_KEY);
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (options.json !== undefined) {
    headers.set("content-type", "application/json");
  }
  if (token()) headers.set("authorization", `Bearer ${token()}`);
  const response = await fetch(path, {
    ...options,
    headers,
    body: options.json !== undefined ? JSON.stringify(options.json) : options.body,
  });
  if (response.status === 401 && !path.endsWith("/login")) {
    setToken("");
    location.href = "index.html";
    throw new Error("Not authenticated");
  }
  return response;
}

async function apiJson(path, options) {
  const response = await api(path, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = body.detail || response.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return body;
}

function requireAuth() {
  if (!token()) location.href = "index.html";
}

function tokenText(usage) {
  if (!usage || usage.total_tokens == null) return "—";
  return `${usage.total_tokens}${usage.estimated ? " ~" : ""}`;
}

function stageTokens(stage) {
  const tokens = stage && stage.tokens;
  if (!tokens || tokens.total_tokens == null) return "—";
  return `${tokens.total_tokens}${tokens.estimated ? " ~" : ""}`;
}

function tokenCell(tokens, field) {
  if (!tokens || tokens[field] == null) return "—";
  return `${tokens[field]}${tokens.estimated ? " ~" : ""}`;
}

function scoreText(value) {
  if (value == null || value === "") return "—";
  const number = Number(value);
  if (Number.isNaN(number)) return "—";
  return number.toFixed(3);
}

function formatClock(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit" });
}

function formatWhen(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("fa-IR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function formatTtl(seconds) {
  if (seconds == null || seconds < 0) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  if (days) return `${days} روز و ${hours} ساعت`;
  if (hours) return `${hours} ساعت و ${minutes} دقیقه`;
  return `${minutes} دقیقه`;
}

function elapsedText(value) {
  const start = Date.parse(value || "");
  if (Number.isNaN(start)) return "0:00";
  const seconds = Math.max(0, Math.floor((Date.now() - start) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function shortId(value) {
  const text = String(value || "");
  return text.length > 8 ? text.slice(0, 8) : text;
}

function logout() {
  setToken("");
  location.href = "index.html";
}
