export const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"]/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c],
  );

export function head(t, s) {
  return `<div><h1>${t}</h1><p class="lead">${s}</p></div>`;
}

export function consoleHtml() {
  return `<div id="console"></div>`;
}

export const leaf = (p) => p.split("/").filter(Boolean).pop();
export const optionList = (items, label = leaf, selected) =>
  items
    .map(
      (v, i) =>
        `<option value="${esc(v)}" ${v === selected ? "selected" : ""}>${esc(label(v, i))}</option>`,
    )
    .join("");
