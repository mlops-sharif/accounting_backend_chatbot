/* Render assistant Markdown after escaping HTML. The model must not inject markup. */

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderMarkdown(source) {
  const text = escapeHtml(String(source || "")).replace(/\r\n/g, "\n");
  const blocks = text.split(/\n{2,}/);
  return blocks.map(renderBlock).join("");
}

function renderBlock(block) {
  const lines = block.split("\n").filter((line) => line.length);
  if (!lines.length) return "";
  if (lines.every((line) => /^[-*] /.test(line))) {
    return `<ul>${lines.map((line) => `<li>${inline(line.slice(2))}</li>`).join("")}</ul>`;
  }
  if (lines.every((line) => /^\d+\. /.test(line))) {
    return `<ol>${lines.map((line) => `<li>${inline(line.replace(/^\d+\. /, ""))}</li>`).join("")}</ol>`;
  }
  const heading = /^(#{1,3}) (.*)$/.exec(lines[0]);
  if (heading && lines.length === 1) {
    const level = heading[1].length;
    return `<h${level}>${inline(heading[2])}</h${level}>`;
  }
  return `<p>${lines.map(inline).join("<br>")}</p>`;
}

function inline(line) {
  return line.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`([^`]+)`/g, "<code>$1</code>");
}
