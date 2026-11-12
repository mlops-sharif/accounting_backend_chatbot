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
  return String(usage.total_tokens);
}

function stageTokens(stage) {
  const tokens = stage && stage.tokens;
  if (!tokens || tokens.total_tokens == null) return "—";
  return String(tokens.total_tokens);
}

function shortId(value) {
  const text = String(value || "");
  return text.length > 8 ? text.slice(0, 8) : text;
}

function logout() {
  setToken("");
  location.href = "index.html";
}
