// Shared helpers: DOM builder, API access, formatting, icons, tooltip.

export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs ?? {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") {
      for (const [prop, val] of Object.entries(v)) {
        if (prop.startsWith("--")) el.style.setProperty(prop, val);
        else el.style[prop] = val;
      }
    }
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

// ---------------------------------------------------------------- analysis in progress
// One indicator for the whole page, never one per section: a pill in the corner with a spinning diamond
// (the grade emblem's shape) that lists the sections still being worked out, each dropping off the list
// as it arrives. Pages wrap a slow request in track(promise, "section name"); the router clears the list.
export const spinner = (cls = "") => h("span", { class: `spin${cls ? ` ${cls}` : ""}`, "aria-hidden": "true" });

const tasks = new Map();
let taskSeq = 0, taskPill = null;
// collapsed: only the header stays, small, without the spinner; remembered in this browser
let tasksCollapsed = false;
try { tasksCollapsed = localStorage.getItem("taskPillCollapsed") === "1"; } catch { /* storage blocked */ }
function renderTasks() {
  if (!taskPill) {
    taskPill = h("div", { class: "task-pill", role: "status", "aria-live": "polite", hidden: true });
    document.body.append(taskPill);
  }
  taskPill.hidden = tasks.size === 0;
  if (!tasks.size) return;
  taskPill.classList.toggle("collapsed", tasksCollapsed);
  const toggle = h("button", { class: "task-head", type: "button", "aria-expanded": String(!tasksCollapsed),
    title: tasksCollapsed ? "Show what is still coming" : "Collapse",
    onclick: () => {
      tasksCollapsed = !tasksCollapsed;
      try { localStorage.setItem("taskPillCollapsed", tasksCollapsed ? "1" : "0"); } catch { /* storage blocked */ }
      renderTasks();
    } }, tasksCollapsed ? null : spinner(), h("b", {}, "Analysing your games"), h("span", { class: "chev", "aria-hidden": "true" }, tasksCollapsed ? "▴" : "▾"));
  taskPill.replaceChildren(toggle, ...(tasksCollapsed ? [] : [h("div", { class: "task-body" },
    h("span", {}, "Still coming:"), h("ul", {}, [...tasks.values()].map((label) => h("li", {}, label))))]));
}
export function track(promise, label) {
  const id = ++taskSeq;
  tasks.set(id, label);
  renderTasks();
  const done = () => { tasks.delete(id); renderTasks(); };
  promise.then(done, done);
  return promise;
}
export function clearTasks() { tasks.clear(); renderTasks(); }

export async function post(path, body = {}) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  let data = null;
  try { data = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) throw new Error(data?.detail ?? r.statusText);
  return data;
}

let metaPromise = null;
export const getMeta = () => (metaPromise ??= api("/api/meta"));

// Whose games "My games" shows: the account saved in this browser, else the server's
// DEADLOCK_ACCOUNT_ID. Saved per browser, so friends sharing one server each keep their own.
const ACCOUNT_KEY = "dh.account";
export function storedAccount() {
  try {
    const v = localStorage.getItem(ACCOUNT_KEY);
    return v && /^\d+$/.test(v) ? Number(v) : null;
  } catch { return null; }
}
let mePromise = null;
export function setStoredAccount(id) {
  try {
    if (id == null) localStorage.removeItem(ACCOUNT_KEY);
    else localStorage.setItem(ACCOUNT_KEY, String(id));
  } catch { /* storage blocked: the choice lasts until reload */ }
  mePromise = null;
}
export function forgetMe() { mePromise = null; }
export const getMe = () => (mePromise ??= api("/api/me").then((me) => ({ ...me, server_account_id: me.account_id, account_id: storedAccount() ?? me.account_id })));

// Account id from what people have at hand: the Steam32 id, a SteamID64, or a Steam profile link
// with the SteamID64 in it. Custom profile names (/id/<name>) can't be resolved offline.
const STEAM64_BASE = 76561197960265728n;
export function parseAccount(text) {
  const t = String(text ?? "").trim();
  const m = t.match(/(\d{5,20})/);
  if (!m) return null;
  const n = BigInt(m[1]);
  const id = n > STEAM64_BASE ? n - STEAM64_BASE : n;
  return id > 0n && id < 2n ** 32n ? Number(id) : null;
}

export const cssVar = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

export const clock = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
export const pct = (v, digits = 0) => (v == null ? "–" : `${(v * 100).toFixed(digits)}%`);
export const souls = (v) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(Math.round(v)));
export const parseTime = (s) => new Date(String(s).replace(" ", "T"));
export const dateTime = (s) =>
  parseTime(s).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
export const day = (s) => parseTime(s).toLocaleDateString(undefined, { month: "short", day: "numeric" });

export const TEAM_NAMES = ["Hidden King", "Archmother"];
// the two patrons' portraits from the game files, by team
export const TEAM_PORTRAITS = ["/assets/ui/npcs__patron_hiddenking.png", "/assets/ui/npcs__patron_archmother.png"];
export const ZONE_VARS = {
  dead: "--z-dead",
  base: "--z-base",
  "own lane": "--z-own",
  "other lane": "--z-other",
  jungle: "--z-jungle",
};
export const ACTIVITY_ORDER = ["teamfight", "skirmish", "objective", "lane_farm", "jungle", "holding_lane", "moving", "base", "idle", "dead"];
export const ACTIVITY_LABEL = {
  teamfight: "team fight", skirmish: "trading / skirmish", objective: "objectives", lane_farm: "lane farm", jungle: "jungle farm",
  holding_lane: "in lane, no fight", moving: "moving", base: "base", idle: "idle", dead: "dead",
};
export const activityColor = (a) => cssVar(a === "dead" ? "--z-dead" : `--act-${a}`);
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
  return h("img", { class: "item-icon", src: item?.icon ?? "", alt: name, "data-item": id, "data-tip": tip ?? name,
    "data-tip-extra": tip && tip !== name ? tip.replace(`${name}: `, "") : null, loading: "lazy" });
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
let metaCache = null;
getMeta().then((m) => { metaCache = m; }).catch(() => {});
const SECTION_NAMES = { innate: "", passive: "Passive", active: "Active", activation: "Active" };

// Game-style item tooltip: brush-stroke header in the item's category colour, then each
// section's description and stat lines.
function itemTip(id, extra) {
  const item = metaCache?.items?.[id];
  if (!item) return null;
  const cat = item.slot ?? "weapon";
  const node = h("div", { class: `itip cat-${cat}` },
    h("div", { class: "itip-head" },
      h("img", { src: item.icon ?? "", alt: "" }),
      h("div", {}, h("b", {}, item.name ?? ""), h("small", {}, `Tier ${item.tier ?? "?"} ${cat}`)),
      item.cost ? h("span", { class: "souls" }, item.cost.toLocaleString()) : null),
    (item.tip?.sections ?? []).map((sec) => h("div", { class: `itip-sec ${sec.type}` },
      SECTION_NAMES[sec.type] ? h("div", { class: "itip-type" }, SECTION_NAMES[sec.type]) : null,
      sec.important.length ? h("div", { class: "itip-imp" }, sec.important.map(([v, l]) => h("span", {}, h("b", {}, v), l))) : null,
      sec.text ? h("p", {}, sec.text) : null,
      sec.stats.length ? h("ul", {}, sec.stats.map(([v, l]) => h("li", {}, h("b", {}, v), " ", l))) : null)),
    extra ? h("div", { class: "itip-extra" }, extra) : null);
  return node;
}

// Hero ability: summary, base stats, description sections with their key values, the three upgrade tiers.
export function abilityBody(a) {
  const tip = a?.tip;
  if (!tip) return [];
  return [
    tip.header.length ? h("div", { class: "itip-imp" }, tip.header.map(([v, l]) => h("span", {}, h("b", {}, v), l))) : null,
    tip.sections.map((sec) => h("div", { class: "itip-sec" },
      sec.text ? h("p", {}, sec.text) : null,
      sec.stats.length ? h("ul", {}, sec.stats.map(([v, l]) => h("li", {}, h("b", {}, v), " ", l))) : null)),
    h("div", { class: "itip-sec ability-tiers" }, tip.upgrades.map((u) =>
      h("div", { class: "tier" }, h("span", { class: "tier-n", "data-tip": `${u.cost} ability point${u.cost > 1 ? "s" : ""}` }, ["I", "II", "III"][u.tier - 1]),
        h("span", {}, u.text || "–")))),
  ].filter(Boolean);
}

function abilityTip(id, extra) {
  const a = metaCache?.abilities?.[id];
  if (!a) return null;
  return h("div", { class: "itip ability-tip" },
    h("div", { class: "itip-head" },
      h("img", { src: a.icon ?? "", alt: "" }),
      h("div", {}, h("b", {}, a.name ?? ""), h("small", {}, a.slot === 4 ? "Ultimate" : `Ability ${a.slot}`, a.tip?.quip ? ` · ${a.tip.quip}` : ""))),
    abilityBody(a),
    extra ? h("div", { class: "itip-extra" }, extra) : null);
}

// An ability icon with the game-style tooltip on hover.
export function abilityIcon(meta, id, { size = 32 } = {}) {
  const a = meta.abilities?.[id];
  return h("img", { class: "ability-icon", src: a?.icon ?? "", alt: a?.name ?? "", "data-ability": id, "data-tip": a?.name ?? "",
    style: { width: `${size}px`, height: `${size}px` }, loading: "lazy" });
}

// What the tooltip currently shows. Pointer moves within the same element (or onto another with the
// same content) only reposition it; rebuilding on every move made its item image flicker.
let tipKey = null;

function showTip(target, x, y) {
  const tip = tooltip();
  const item = target.getAttribute("data-item");
  const ability = target.getAttribute("data-ability");
  const extraTxt = target.getAttribute("data-tip-extra");
  const key = item ? `i:${item}|${extraTxt ?? ""}` : ability ? `a:${ability}|${extraTxt ?? ""}` : `t:${target.getAttribute("data-tip")}`;
  if (key !== tipKey) {
    const rich = item ? itemTip(item, extraTxt) : ability ? abilityTip(ability, extraTxt) : null;
    if (rich) { tip.classList.add("rich"); tip.replaceChildren(rich); }
    else { tip.classList.remove("rich"); tip.textContent = target.getAttribute("data-tip"); }
    // item art loads async on first view: keep the key unset until it can be built
    tipKey = (item || ability) && !rich ? null : key;
  }
  tip.hidden = false;
  const pad = 12;
  const { width, height } = tip.getBoundingClientRect();
  tip.style.left = `${Math.min(x + pad, window.innerWidth - width - 4)}px`;
  tip.style.top = `${y + pad + height > window.innerHeight ? y - height - pad : y + pad}px`;
}
export function hideTip() { tooltip().hidden = true; }
document.addEventListener("pointermove", (e) => {
  const t = e.target.closest?.("[data-tip], [data-item], [data-ability]");
  if (t) showTip(t, e.clientX, e.clientY);
  else hideTip();
});
document.addEventListener("focusin", (e) => {
  const t = e.target.closest?.("[data-tip], [data-item], [data-ability]");
  if (t) { const r = t.getBoundingClientRect(); showTip(t, r.left, r.bottom); }
});
document.addEventListener("focusout", hideTip);

// ------------------------------------------------------------------ redesign helpers
const TILTS = [-2, 1.4, -0.8, 2, -1.6, 0.9, -2.3, 1.1];
export const tilt = (i) => `${TILTS[i % TILTS.length]}deg`;

export function paperCard(src, { tiltDeg = null, alt = "" } = {}) {
  return h("span", { class: "paper-card", style: tiltDeg != null ? { "--tilt": tiltDeg } : null },
    h("img", { src: src ?? "", alt, loading: "lazy" }));
}

export function stamp(text, { won = false } = {}) {
  return h("span", { class: `stamp${won ? " won" : ""}` }, text);
}

// tabs = [[key, label]], current key, href(key) -> url
export function tabs(items, current, href) {
  return h("nav", { class: "tabs", "aria-label": "Sections" },
    items.map(([key, label]) => h("a", { href: href(key), "aria-current": key === current ? "page" : null }, label)));
}

export function fmtValue(value, unit) {
  if (value == null) return "–";
  if (unit === "souls") return value < 0 ? `−${souls(-value)}` : souls(value);
  if (unit === "pct") return pct(value);
  if (unit === "time") return clock(value);
  if (unit === "count") return Number.isInteger(value) ? String(value) : value.toFixed(1);
  return Math.round(value).toLocaleString();
}

export function pbar(c, whose = "top players'") {
  if (c.percentile == null) return h("span", { class: "muted small" }, "not enough data");
  const left = Math.round(c.percentile * 100);
  return h("div", {
    class: `pbar v-${c.verdict}`, role: "img",
    "aria-label": `Above ${left}% of ${whose} games`,
    "data-tip": `Above ${left}% of ${whose} games` + (c.p25 != null ? `\nMiddle half: ${fmtValue(c.p25, c.unit)} to ${fmtValue(c.p75, c.unit)}` : ""),
  },
    h("span", { class: "band", style: { left: "25%", width: "50%" } }),
    h("span", { class: "mid", style: { left: "50%" } }),
    h("span", { class: "mark", style: { left: `${left}%` } }));
}

export function ordinal(n) {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return n + (s[(v - 20) % 10] || s[v] || s[0]);
}

// Minimal Markdown for written reviews: headings, bullets, numbered lists, **bold**, and
// mm:ss times turned into replay links when a match id is given.
export function renderMarkdown(md, matchId = null) {
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const inline = (s) => {
    let out = esc(s).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    if (matchId) {
      out = out.replace(/\b(\d{1,2}):([0-5]\d)\b/g, (m, mm, ss) =>
        `<a href="#/match/${matchId}?t=${Math.max(0, Number(mm) * 60 + Number(ss) - 10)}">${m}</a>`);
    }
    return out;
  };
  const out = [];
  const stack = []; // open lists: [{tag, indent}]
  const closeTo = (indent) => { while (stack.length && stack[stack.length - 1].indent >= indent) out.push(`</li></${stack.pop().tag}>`); };
  const closeAll = () => closeTo(-1);
  for (const raw of md.split("\n")) {
    const line = raw.trimEnd();
    let m;
    if ((m = line.match(/^(\s*)([-*]|\d+\.)\s+(.*)/))) {
      const indent = m[1].length, tag = /\d/.test(m[2]) ? "ol" : "ul";
      const top = stack[stack.length - 1];
      if (top && indent > top.indent) { out.push(`<${tag}>`); stack.push({ tag, indent }); }
      else {
        closeTo(indent + 1);
        const cur = stack[stack.length - 1];
        if (cur && cur.indent === indent && cur.tag === tag) out.push("</li>");
        else { if (cur && cur.indent === indent) out.push(`</li></${stack.pop().tag}>`); out.push(`<${tag}>`); stack.push({ tag, indent }); }
      }
      out.push(`<li>${inline(m[3])}`);
    }
    else if ((m = line.match(/^#{1,4}\s+(.*)/))) { closeAll(); out.push(`<h3>${inline(m[1])}</h3>`); }
    else if (!line.trim()) { closeAll(); }
    else { closeAll(); out.push(`<p>${inline(line)}</p>`); }
  }
  closeAll();
  const div = h("div", { class: "prose" });
  div.innerHTML = out.join("");
  return div;
}

// A "write with Claude" block: shows cached text or a button that POSTs to `url`.
export function claudeBlock({ text, available, url, matchId = null, intro, buttonLabel, waitText, footer }) {
  const body = h("div", {});
  const note = h("div", { class: "note" }, body);
  const button = (label, refresh) => {
    const b = h("button", { class: `btn${refresh ? "" : " primary"}`, type: "button" }, label);
    b.addEventListener("click", () => write(b, refresh));
    return b;
  };
  const show = (t) => body.replaceChildren(renderMarkdown(t, matchId),
    h("p", { class: "muted small", style: { marginTop: "0.8rem" } }, footer, " ", available ? button("Write it again", true) : null));
  async function write(b, refresh) {
    b.disabled = true;
    body.replaceChildren(h("p", { class: "muted" }, waitText));
    try {
      const res = await fetch(`${url}${refresh ? (url.includes("?") ? "&" : "?") + "refresh=true" : ""}`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail ?? res.statusText);
      show(data.text);
    } catch (err) {
      body.replaceChildren(h("p", {}, `Couldn't write it: ${err.message}`), button(buttonLabel, false));
    }
  }
  if (text) show(text);
  else if (available) body.replaceChildren(h("p", { style: { marginBottom: "0.8rem" } }, intro), button(buttonLabel, false));
  else body.replaceChildren(h("p", {}, "Add a Claude API key under ", h("a", { href: "#/settings" }, "Settings"), " to get this written by Claude."));
  return h("div", { class: "note-wrap" }, note);
}

// Souls with the game's price glyph, in gold.
export function soulsTag(v, suffix = "") {
  return h("span", { class: "souls" }, `${souls(v)}${suffix}`);
}

// ------------------------------------------------------------------ hero theming
export function heroVars(meta, heroId) {
  const hero = meta.heroes[heroId] ?? {};
  const vars = {};
  if (hero.color) vars["--hero"] = hero.color;
  if (hero.bg) vars["--hero-bg"] = `url("${hero.bg}")`;
  return vars;
}

export function nameArt(meta, heroId, cls = "name-art") {
  const hero = meta.heroes[heroId];
  return hero?.name_svg
    ? h("img", { class: cls, src: hero.name_svg, alt: hero.name })
    : h("span", { class: cls, style: { fontFamily: "var(--font-display)", fontWeight: 900, fontSize: "3rem" } }, hero?.name ?? "");
}

// Full-width banner: hero poster art, name lettering (or a title), torn portrait, extra rows.
export function heroBanner(meta, heroId, { back = null, title = null, after = [], portrait = true } = {}) {
  const hero = meta.heroes[heroId] ?? {};
  return h("header", { class: "banner", style: heroVars(meta, heroId) },
    h("div", { class: "banner-grid" },
      portrait ? paperCard(hero.card, { alt: "" }) : h("span"),
      h("div", {},
        back,
        title ?? h("h1", { class: "sr-only" }, hero.name ?? ""),
        title ? null : nameArt(meta, heroId),
        after)));
}

// ------------------------------------------------------------------ shop cards
export const backer = (slot, tier) => `/assets/ui/shop__catalog__cards__card_backer_${slot ?? "weapon"}_t${tier}.png`;

// An item as an in-game shop card: category/tier card backer, cost, name, optional usage bar
// (`bought`, a 0-1 share) and a caption line under it.
export function shopCard(meta, it) {
  const item = meta.items[it.item_id] ?? {};
  const tip = [item.name ?? `Item ${it.item_id}`,
    it.bought != null ? `${pct(it.bought)} of this build's players bought it${it.median_s != null ? `, median ${clock(it.median_s)}` : ""}` : null,
    it.note ? `Author: ${it.note}` : null, it.tip ?? null].filter(Boolean).join("\n");
  const tier = Math.min(Math.max(item.tier ?? 1, 1), 4);
  const extra = tip.split("\n").slice(1).join("\n");
  return h("div", { class: `shop-card cat-${item.slot ?? "weapon"} tier-${tier}${it.note ? " noted" : ""}`, style: { "--backer": `url("${backer(item.slot, tier)}")` },
    "data-item": it.item_id, "data-tip": tip, "data-tip-extra": extra || null, tabindex: 0 },
    item.cost ? h("span", { class: "cost" }, item.cost.toLocaleString()) : null,
    h("img", { src: item.icon ?? "", alt: "", loading: "lazy" }),
    h("span", { class: "nm" }, item.name ?? ""),
    it.bought != null ? h("span", { class: "use", "aria-label": `${pct(it.bought)} bought it` }, h("span", { style: { width: `${Math.round(it.bought * 100)}%` } })) : null,
    it.caption ? h("span", { class: "cap" }, it.caption) : null);
}


// ------------------------------------------------------------------ charts (Observable Plot, loaded on demand)
const PLOT_URL = "https://cdn.jsdelivr.net/npm/@observablehq/plot@0.6.16/+esm";
let plotModule = null;
export const loadPlot = async () => (plotModule ??= await import(PLOT_URL));
export function plotStyle() {
  return { background: "transparent", color: cssVar("--bone-2"), fontFamily: cssVar("--font-ui") || "system-ui, sans-serif", fontSize: "12px" };
}

// A win rate with its 95% range, e.g. "56% won" + "52–60%". The range says how far the true
// rate could plausibly be from what this many games show.
export function rateRange(ci, games = null) {
  if (!ci) return null;
  const [lo, hi] = ci.map((v) => Math.round(v * 100));
  return h("span", { class: "range", "data-tip": `With ${games != null ? `${games} games` : "this many games"}, the real rate is likely between ${lo}% and ${hi}% (95% range).` }, `${lo}–${hi}%`);
}

// ------------------------------------------------------------------ item purchase timelines
// rows: {item_id, rate (0-1), median_min, q1_min, q3_min, win_rate?, win_rate_without?}. Dot = median
// purchase time sized by how many buy it, line = middle half of purchase times, colour = shop category.
export function itemTimeline(Plot, rows, meta, { width = 900 } = {}) {
  const slotColors = Object.fromEntries(Object.entries(SLOT_VARS).map(([k, v]) => [k, cssVar(v)]));
  const label = (r) => meta.items[r.item_id]?.name ?? `Item ${r.item_id}`;
  const color = (r) => slotColors[meta.items[r.item_id]?.slot] ?? cssVar("--bone-3");
  return Plot.plot({
    width, height: rows.length * 24 + 50, marginLeft: 180, marginBottom: 36,
    style: plotStyle(),
    x: { label: "Game minute", labelAnchor: "center", labelArrow: "none", grid: true, nice: true },
    y: { domain: rows.map(label), label: null },
    r: { range: [3, 9], domain: [0, 1] },
    marks: [
      Plot.ruleY(rows, { y: label, x1: "q1_min", x2: "q3_min", stroke: color, strokeWidth: 2, strokeOpacity: 0.55 }),
      Plot.dot(rows, { y: label, x: "median_min", r: "rate", fill: color, stroke: cssVar("--soot"), strokeWidth: 2 }),
      Plot.tip(rows, Plot.pointer({
        y: label, x: "median_min",
        title: (r) => [
          label(r),
          `Bought by ${pct(r.rate)} of players`,
          `Median time ${clock(r.median_min * 60)}, middle half ${clock(r.q1_min * 60)} to ${clock(r.q3_min * 60)}`,
          r.win_rate != null ? `Win rate when bought ${pct(r.win_rate)}, otherwise ${pct(r.win_rate_without)}` : null,
        ].filter(Boolean).join("\n"),
      })),
    ],
  });
}

export function slotLegend() {
  return h("div", { class: "legend", style: { marginBottom: "0.4rem" } },
    Object.entries(SLOT_VARS).map(([slot, v]) => h("span", {}, swatch(cssVar(v)), slot)));
}

// ------------------------------------------------------------------ published build id
// In-game builds can be found by id in the build browser; clicking copies it.
export function buildIdChip(id) {
  const label = `Build ID ${id}`;
  const chip = h("button", { type: "button", class: "chip build-id", "data-tip": "Copy, then search it in the in-game build browser",
    onclick: async (e) => {
      e.preventDefault(); e.stopPropagation();
      try { await navigator.clipboard.writeText(String(id)); chip.textContent = "Copied"; }
      catch { chip.textContent = String(id); }
      setTimeout(() => { chip.textContent = label; }, 1400);
    } }, label);
  return chip;
}

// ------------------------------------------------------------------ shop investment
// Souls owned per category give a bonus that jumps at 4,800 (investment.py).
export const INVEST_BONUS = { weapon: "+46% weapon damage", vitality: "+38% health", spirit: "+38 spirit power" };
export function investCards(inv, { you = null } = {}) {
  if (!inv) return null;
  return h("div", { class: "invest-cards" }, ["weapon", "vitality", "spirit"].map((c) => {
    const x = inv[c];
    return h("div", { class: `invest-card cat-${c}` },
      h("h4", {}, c),
      h("p", { class: "invest-big" }, x.median_s != null ? clock(x.median_s) : "–"),
      h("p", { class: "small muted" }, `median time to 4,800 (${INVEST_BONUS[c]}); ${pct(x.reach)} of games get there`),
      you?.[c] !== undefined ? h("p", { class: "small" }, "You: ", h("b", {}, you[c] != null ? clock(you[c]) : "never")) : null);
  }));
}
