requireAuth();

const cardsEl = document.getElementById("cards");
const errorEl = document.getElementById("error");

document.getElementById("logout").addEventListener("click", logout);

function card(bot) {
  const article = document.createElement("article");
  article.className = "bot";
  const title = document.createElement("h2");
  title.textContent = bot.display_name;
  const slug = document.createElement("div");
  slug.className = "slug";
  slug.textContent = bot.slug;
  const description = document.createElement("p");
  description.textContent = bot.description || "";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "primary";
  button.textContent = "گفتگوها";
  button.addEventListener("click", () => {
    location.href = `sessions.html?bot=${encodeURIComponent(bot.id)}`;
  });
  article.append(title, slug, description, button);
  return article;
}

async function boot() {
  const user = await apiJson("/api/auth/me");
  document.getElementById("who").textContent = `${user.full_name} · ${user.role === "admin" ? "مدیر" : "کاربر"}`;
  if (user.role === "admin") {
    document.getElementById("adminLink").hidden = false;
    const libraryLink = document.getElementById("libraryLink");
    if (libraryLink) libraryLink.hidden = false;
    const qaLink = document.getElementById("qaLink");
    if (qaLink) qaLink.hidden = false;
  }
  const bots = await apiJson("/api/chatbots");
  cardsEl.replaceChildren();
  if (!bots.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "چت‌باتی ثبت نشده است.";
    cardsEl.append(empty);
    return;
  }
  for (const bot of bots) cardsEl.append(card(bot));
}

boot().catch((exc) => {
  errorEl.textContent = exc.message;
});
