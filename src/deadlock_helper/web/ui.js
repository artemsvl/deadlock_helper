// Shared helpers: DOM builder, API access, formatting, icons, tooltip.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs ?? {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : String(c));
  }
  return el;
}

export async function api(path) {
  const r = await fetch(path);
  if (!r.ok) {
    let detail = r.statusText;
    try { detail = (await r.json()).detail ?? detail; } catch { /* not JSON */ }
    throw new Error(detail);
  }
  return r.json();
}

let metaPromise = null;
export const getMeta = () => (metaPromise ??= api("/api/meta"));

export const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
export const pct = (v, digits = 0) => (v == null ? "–" : `${(v * 100).toFixed(digits)}%`);
export const souls = (v) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(Math.round(v)));
export const parseTime = (s) => new Date(String(s).replace(" ", "T"));
export const dateTime = (s) =>
  parseTime(s).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
export const day = (s) => parseTime(s).toLocaleDateString(undefined, { month: "short", day: "numeric" });

export const TEAM_NAMES = ["Amber", "Sapphire"];
export const ZONE_VARS = {
  dead: "--z-dead",
  base: "--z-base",
  "own lane": "--z-own",
  "other lane": "--z-other",
  jungle: "--z-jungle",
};
export const SLOT_VARS = { weapon: "--slot-weapon", vitality: "--slot-vitality", spirit: "--slot-spirit" };

export function heroName(meta, id) {
  return meta.heroes[id]?.name ?? `Hero ${id}`;
}

export function heroIcon(meta, id, { team = null, small = false, tip = null } = {}) {
  const hero = meta.heroes[id];
  return h("img", {
    class: `hero-icon${small ? " sm" : ""}${team != null ? ` team-${team}` : ""}`,
    src: hero?.icon ?? "",
    alt: hero?.name ?? `Hero ${id}`,
    "data-tip": tip ?? hero?.name ?? `Hero ${id}`,
    loading: "lazy",
  });
}

export function itemIcon(meta, id, tip = null) {
  const item = meta.items[id];
  const name = item?.name ?? `Item ${id}`;
  return h("img", { class: "item-icon", src: item?.icon ?? "", alt: name, "data-tip": tip ?? name, loading: "lazy" });
}

export function swatch(color) {
  return h("span", { class: "swatch", style: { background: color }, "aria-hidden": "true" });
}

export function segmented(options, value, onChange, label) {
  const group = h("div", { class: "segmented", role: "group", "aria-label": label });
  for (const [v, text] of options) {
    group.append(
      h("button", { type: "button", "aria-pressed": String(v === value), onclick: () => onChange(v) }, text),
    );
  }
  return group;
}

// Sortable table: columns = [{key, label, num, render(row), sort(row)}]
export function sortableTable(columns, rows, { sortKey, desc = true, onRowClick = null } = {}) {
  let key = sortKey ?? columns[0].key;
  let descending = desc;
  const table = h("table", { class: "table" });
  const thead = h("thead");
  const tbody = h("tbody");
  table.append(thead, tbody);

  function render() {
    const col = columns.find((c) => c.key === key);
    const val = col.sort ?? ((r) => r[col.key]);
    const sorted = [...rows].sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null) return 1;
      if (y == null) return -1;
      return (x < y ? -1 : x > y ? 1 : 0) * (descending ? -1 : 1);
    });
    thead.replaceChildren(
      h("tr", {}, columns.map((c) =>
        h("th", { class: c.num ? "num" : null, "aria-sort": c.key === key ? (descending ? "descending" : "ascending") : null },
          c.sortable === false ? c.label : h("button", {
            type: "button",
            onclick: () => { if (key === c.key) descending = !descending; else { key = c.key; descending = true; } render(); },
          }, c.label)),
      )),
    );
    tbody.replaceChildren(...sorted.map((r) =>
      h("tr", { class: onRowClick ? "rowlink" : null, onclick: onRowClick ? () => onRowClick(r) : null },
        columns.map((c) => h("td", { class: c.num ? "num" : null }, c.render ? c.render(r) : r[c.key]))),
    ));
  }
  render();
  return table;
}

// One tooltip for every element with data-tip.
const tooltip = () => document.getElementById("tooltip");
function showTip(target, x, y) {
  const tip = tooltip();
  tip.textContent = target.getAttribute("data-tip");
  tip.hidden = false;
  const pad = 12;
  const { width, height } = tip.getBoundingClientRect();
  tip.style.left = `${Math.min(x + pad, window.innerWidth - width - 4)}px`;
  tip.style.top = `${y + pad + height > window.innerHeight ? y - height - pad : y + pad}px`;
}
export function hideTip() { tooltip().hidden = true; }
document.addEventListener("pointermove", (e) => {
  const t = e.target.closest?.("[data-tip]");
  if (t) showTip(t, e.clientX, e.clientY);
  else hideTip();
});
document.addEventListener("focusin", (e) => {
  const t = e.target.closest?.("[data-tip]");
  if (t) { const r = t.getBoundingClientRect(); showTip(t, r.left, r.bottom); }
});
document.addEventListener("focusout", hideTip);
