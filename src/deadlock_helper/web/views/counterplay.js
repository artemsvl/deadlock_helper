// Counter-itemization: threats the enemy brings and the items that answer them ("buy vs buy").
//   threatList(meta, threats, mode)  review ("review") or pre-game ("plan") threat cards
//   renderCounters(view, params)     #/counters?hero=&item=&side=  threat table + item -> item explorer
import { api, backer, clock, getMeta, h, heroIcon, heroName, itemIcon, pct, segmented, souls } from "../ui.js";

export function threatValue(value, unit) {
  if (value == null) return "–";
  if (unit === "pct") return pct(value);
  if (unit === "s/10min") return `${value.toFixed(1)} s per 10 min`;
  if (unit === "per_min") return `${souls(value)} per min`;
  if (unit === "items") return `${Math.round(value)} items by 20:00`;
  return String(Math.round(value));
}

const LEVEL = (p) => (p == null ? ["", "–"] : p >= 0.9 ? ["down", "very high"] : p >= 0.75 ? ["down", "high"] : p >= 0.4 ? ["muted", "typical"] : ["up", "low"]);

function benchLine(b) {
  if (!b || b.rate_high == null) return null;
  return h("p", { class: "small muted" },
    `When it's this high, ${pct(b.rate_high)} of high-level players buy one (${pct(b.rate_low)} otherwise)`,
    b.median_answer_s != null ? `, usually by ${clock(b.median_answer_s)}` : "",
    b.scope === "all heroes" ? " (all heroes)." : ".");
}

function answerItems(meta, b) {
  const items = (b?.items ?? []).slice(0, 5);
  if (!items.length) return null;
  return h("div", { class: "answer-row" }, items.map((i) =>
    h("span", { class: "item-cell" }, itemIcon(meta, i.item_id,
      `${i.name}: ${pct(i.rate_high)} of players buy it when the threat is high (${pct(i.rate_low)} otherwise), median ${clock(i.median_s)}`),
      h("span", { class: "small" }, pct(i.rate_high)))));
}

function culprit(meta, c, t) {
  const detail = t.key === "cc" && c.detail
    ? Object.entries(c.detail).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${v.toFixed(1)} s`).join(", ")
    : t.key === "healing" ? `${souls(c.value)} healed`
      : t.key.endsWith("resisted") ? `absorbed ${souls(c.value)} of your damage`
        : `${souls(c.value)} damage to you`;
  return h("li", { class: "item-cell" }, heroIcon(meta, c.hero_id, { small: true }),
    h("span", {}, h("strong", {}, heroName(meta, c.hero_id)), ` ${detail}`),
    (c.items ?? []).map((i) => itemIcon(meta, i.item_id, `${i.name}: bought at ${clock(i.bought_s)}`)));
}

function threatCard(meta, t, mode) {
  const [cls, level] = LEVEL(t.percentile);
  const answered = t.your_answers ?? [];
  const verdict = mode === "review" && t.high
    ? (answered.length
      ? h("p", { class: "small up" }, "You answered it: ", answered.map((a) => `${a.name} at ${clock(a.bought_s)}`).join(", "), ".")
      : h("p", { class: "small down" }, `No ${t.answer_label.toLowerCase()} item bought.`))
    : mode === "review" && answered.length
      ? h("p", { class: "small muted" }, `${t.answer_label}: `, answered.map((a) => `${a.name} at ${clock(a.bought_s)}`).join(", "))
      : null;
  const who = mode === "review" ? (t.by ?? []) : [];
  const drivers = mode === "plan" ? (t.drivers ?? []) : [];
  return h("article", { class: `threat${t.high ? " is-high" : ""}` },
    h("header", {},
      h("h3", {}, t.label),
      h("span", { class: `threat-level ${cls}` }, level)),
    h("p", { class: "threat-value" }, threatValue(t.value, t.unit),
      h("span", { class: "small muted" }, t.percentile != null ? ` · more than ${pct(t.percentile)} of games` : ""),
      mode === "review" && t.personal != null && t.key === "cc"
        ? h("span", { class: "small muted" }, ` · you: ${t.personal.toFixed(1)} s per 10 min`) : null,
      mode === "review" && t.personal != null && t.key.endsWith("resisted")
        ? h("span", { class: "small muted" }, ` · ${pct(t.personal)} of your ${t.key.startsWith("spirit") ? "spirit" : "bullet"} damage absorbed`) : null),
    who.length ? h("ul", { class: "itemlist" }, who.map((c) => culprit(meta, c, t))) : null,
    drivers.length ? h("div", { class: "small threat-drivers" }, h("span", { class: "muted" }, "Mostly from"),
      drivers.map((d) => h("span", { class: "item-cell" }, heroIcon(meta, d.hero_id, { small: true }), heroName(meta, d.hero_id)))) : null,
    mode === "plan" && t.signals?.items?.length ? h("div", { class: "small threat-drivers" }, h("span", { class: "muted" }, "Watch for"),
      t.signals.items.slice(0, 5).map((i) => h("a", { href: `#/counters?item=${i.item_id}` }, tile(meta, i.item_id, { size: "sm",
        tip: `${i.name}: on the enemy team by 20:00 in ${pct(i.rate_high)} of games where this is high. Click for what to buy against it.` })))) : null,
    verdict,
    t.high || mode === "plan" ? [h("p", { class: "small" }, t.advice), benchLine(t.benchmark), answerItems(meta, t.benchmark)] : null);
}

export function threatList(meta, threats, mode = "review") {
  if (!threats?.length) return h("p", { class: "muted small" }, "No threat data for this game yet (run `deadlock-helper build`).");
  const shown = mode === "plan" ? threats.filter((t) => t.percentile == null || t.percentile >= 0.4) : threats;
  return h("div", { class: "threat-grid" }, (shown.length ? shown : threats.slice(0, 1)).map((t) => threatCard(meta, t, mode)));
}

// ---------------------------------------------------------------- #/counters
const SLOTS = [["weapon", "Weapon"], ["vitality", "Vitality"], ["spirit", "Spirit"]];
const pts = (d) => `${d >= 0 ? "+" : "−"}${Math.abs(d * 100).toFixed(1)}`;

// two thin bars on one scale: `a` (after / when high) over `b` (otherwise)
function pairBar(a, b, max, labels) {
  const w = (v) => `${Math.max(1.5, (v / max) * 100)}%`;
  return h("div", { class: "pair-bar", role: "img", "aria-label": `${labels[0]} ${pct(a)}, ${labels[1]} ${pct(b)}` },
    h("span", { class: "a", style: { width: w(a) }, "data-tip": `${labels[0]}: ${pct(a)}` }),
    h("span", { class: "b", style: { width: w(b) }, "data-tip": `${labels[1]}: ${pct(b)}` }));
}

function tile(meta, id, { size = "", onClick = null, tip = null, selected = false } = {}) {
  const it = meta.items[id] ?? {};
  const tier = Math.min(Math.max(it.tier ?? 1, 1), 4);
  return h(onClick ? "button" : "span", {
    class: `item-tile cat-${it.slot ?? "weapon"} ${size}`, type: onClick ? "button" : null,
    style: { "--backer": `url("${backer(it.slot, tier)}")` }, "aria-pressed": onClick ? String(selected) : null,
    // data-item gives the game's own item tooltip; our note goes under it
    "aria-label": it.name, "data-item": id, "data-tip": it.name,
    "data-tip-extra": tip && tip !== it.name ? tip.replace(`${it.name}: `, "") : null,
    "data-name": (it.name ?? "").toLowerCase(), onclick: onClick,
  }, h("img", { src: it.icon ?? "", alt: "", loading: "lazy" }));
}

function threatRow(meta, t, openItem) {
  const sig = t.signals ?? { items: [], heroes: [] };
  const strong = t.diff != null && t.diff > 0.02 && t.z > 2;
  const items = (t.items ?? []).slice(0, 4);
  const max = Math.max(0.01, ...items.flatMap((i) => [i.rate_high, i.rate_low]));
  return h("article", { class: "vs-row" },
    h("div", { class: "vs-threat" },
      h("h3", {}, t.label),
      h("p", { class: "small muted" }, `High means ${threatValue(t.threshold, t.unit)} or more`),
      sig.items.length ? h("div", { class: "vs-signals" }, h("span", { class: "small muted" }, "Items"),
        h("div", { class: "tile-row" }, sig.items.slice(0, 5).map((i) => tile(meta, i.item_id, {
          size: "sm", onClick: () => openItem(i.item_id),
          tip: `${i.name}: on the enemy team by 20:00 in ${pct(i.rate_high)} of high games (${pct(i.rate_low)} otherwise). Click for what gets bought against it.`,
        })))) : null,
      sig.heroes.length ? h("div", { class: "vs-signals" }, h("span", { class: "small muted" }, "Heroes"),
        h("div", { class: "tile-row" }, sig.heroes.map((x) => heroIcon(meta, x.hero_id, {
          small: true, tip: `${heroName(meta, x.hero_id)}: on the enemy team in ${pct(x.rate_high)} of high games (${pct(x.rate_low)} otherwise)`,
        })))) : null),
    h("div", { class: `vs-mid${strong ? " strong" : ""}` },
      h("span", { class: "vs-pts" }, t.diff == null ? "–" : pts(t.diff)),
      h("span", { class: "small" }, t.diff == null ? "not enough games" : "pts more often bought when high, same hero")),
    h("div", { class: "vs-answer" },
      h("h3", {}, t.answer_label),
      h("p", { class: "small muted" }, t.rate_high == null ? "Not enough games." :
        `${pct(t.rate_high)} of players buy one when it's high (${pct(t.rate_low)} otherwise)` +
        (t.median_answer_s != null ? `, usually by ${clock(t.median_answer_s)}.` : ".")),
      h("ul", { class: "answer-list" }, items.map((i) => h("li", {},
        tile(meta, i.item_id, { size: "sm", onClick: () => openItem(i.item_id, "self"),
          tip: `${i.name}: click to see how enemies answer it` }),
        h("span", { class: "nm" }, i.name),
        pairBar(i.rate_high, i.rate_low, max, ["when high", "otherwise"]),
        h("span", { class: "num small" }, pct(i.rate_high)))))));
}

function picker(meta, selected, onPick) {
  const items = Object.entries(meta.items).filter(([, x]) => x.shop && x.tier && x.slot && x.icon).map(([id, x]) => ({ id: Number(id), ...x }));
  const search = h("input", { type: "search", placeholder: "Find an item", "aria-label": "Find an item" });
  const grid = h("div", { class: "picker-grid" }, SLOTS.map(([slot, label]) => h("div", { class: `picker-col cat-${slot}` },
    h("h3", {}, label),
    [1, 2, 3, 4].map((tier) => {
      const row = items.filter((x) => x.slot === slot && x.tier === tier).sort((a, b) => a.name.localeCompare(b.name));
      return row.length ? h("div", { class: "picker-tier" }, h("span", { class: "tier-mark" }, `${[800, 1600, 3200, 6400][tier - 1].toLocaleString()}`),
        h("div", { class: "tile-row" }, row.map((x) => tile(meta, x.id, { onClick: () => onPick(x.id), selected: x.id === selected })))) : null;
    }))));
  search.addEventListener("input", () => {
    const q = search.value.trim().toLowerCase();
    for (const el of grid.querySelectorAll(".item-tile")) el.classList.toggle("dim", Boolean(q) && !el.dataset.name.includes(q));
  });
  return { search, grid };
}

function responseView(meta, resp, item, side) {
  const it = meta.items[item] ?? {};
  if (!resp) return h("p", { class: "muted" }, "Pick an item above to see what gets bought in answer to it.");
  const head = h("div", { class: "resp-head" }, tile(meta, item, { size: "lg" }),
    h("div", {},
      h("h3", {}, side === "enemy" ? `An enemy bought ${it.name}` : `You bought ${it.name}`),
      h("p", { class: "small muted" }, resp.n_with < 30
        ? `Only ${resp.n_with} games with it so far, too few to compare.`
        : `${resp.n_with.toLocaleString()} games with it, usually bought by ${clock(resp.median_trigger_s)}, against ${resp.n_without.toLocaleString()} without. ` +
          (side === "enemy" ? "What players bought in the next" : "What the enemy team bought in the next") +
          ` ${Math.round((resp.window_s ?? 480) / 60)} minutes, compared within each hero.`)));
  if (resp.n_with < 30 || !resp.items.length) return h("div", {}, head, resp.n_with >= 30 ? h("p", { class: "muted" }, "Nothing is bought clearly more often after it.") : null);
  const max = Math.max(0.01, ...resp.items.flatMap((r) => [r.rate_with, r.rate_without]));
  return h("div", {}, head,
    h("div", { class: "resp-legend small muted" }, h("span", { class: "key a" }), "after it", h("span", { class: "key b" }), "otherwise"),
    h("ol", { class: "resp-list" }, resp.items.map((r) => h("li", { class: r.tags?.length ? "tagged" : "" },
      tile(meta, r.item_id, { size: "sm" }),
      h("div", { class: "resp-name" }, h("span", {}, r.name), r.tags?.length ? h("span", { class: "tags" }, r.tags.map((t) => TAG_SHORT[t]).filter(Boolean).join(" · ")) : null),
      pairBar(r.rate_with, r.rate_without, max, ["after it", "otherwise"]),
      h("span", { class: `num ${r.z >= 3 ? "up" : "muted"}`, "data-tip": "Percentage points, same hero" }, pts(r.diff)),
      h("span", { class: "num small muted", "data-tip": "Typical time after it" }, r.median_delay_s != null ? `${Math.max(1, Math.round(r.median_delay_s / 60))} min` : "–")))));
}

export async function renderCounters(view, params) {
  const meta = await getMeta();
  const hero = params.get("hero") ? Number(params.get("hero")) : null;
  let item = params.get("item") ? Number(params.get("item")) : null;
  let side = params.get("side") === "self" ? "self" : "enemy";
  const q = hero != null ? `&hero_id=${hero}` : "";
  const cp = await api(`/api/counterplay?${q.slice(1)}`);

  const setUrl = () => {
    const p = new URLSearchParams();
    if (hero != null) p.set("hero", hero);
    if (item != null) p.set("item", item);
    if (side === "self") p.set("side", "self");
    history.replaceState(null, "", `#/counters${p.toString() ? `?${p}` : ""}`);
  };
  const results = h("div", { class: "resp", "aria-live": "polite" });
  const sideCtl = h("div", {});
  const pick = picker(meta, item, (id) => openItem(id));
  async function load() {
    for (const el of pick.grid.querySelectorAll(".item-tile")) el.setAttribute("aria-pressed", "false");
    if (item != null) pick.grid.querySelector(`.item-tile[aria-label="${CSS.escape(meta.items[item]?.name ?? "")}"]`)?.setAttribute("aria-pressed", "true");
    sideCtl.replaceChildren(segmented([["enemy", "An enemy bought it"], ["self", "I bought it"]], side, (v) => { side = v; setUrl(); load(); }, "Who bought it"));
    if (item == null) { results.replaceChildren(responseView(meta, null)); return; }
    results.replaceChildren(h("p", { class: "loading" }, "Loading…"));
    const resp = await api(`/api/counterplay/responses?item=${item}&side=${side}${q}`);
    results.replaceChildren(responseView(meta, resp, item, side));
  }
  function openItem(id, s = null) {
    item = id;
    if (s) side = s;
    setUrl();
    load();
    if (!buyVsBuy.contains(document.activeElement)) buyVsBuy.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  }

  const heroSel = h("select", { "aria-label": "Hero", onchange: (e) => {
    const p = new URLSearchParams(params); e.target.value ? p.set("hero", e.target.value) : p.delete("hero");
    if (item != null) p.set("item", item); location.hash = `#/counters?${p}`;
  } },
    h("option", { value: "" }, "All heroes"),
    Object.entries(meta.heroes).sort((a, b) => a[1].name.localeCompare(b[1].name)).map(([id, x]) =>
      h("option", { value: id, selected: Number(id) === hero }, x.name)));

  const buyVsBuy = h("section", { class: "window", id: "buy-vs-buy" },
    h("header", { class: "window-title" }, h("h2", {}, "Buy vs buy"), h("small", {}, "After an item shows up, what gets bought more often")),
    h("div", { class: "window-body" },
      h("div", { class: "toolbar" }, pick.search, sideCtl),
      h("div", { class: "bvb" }, pick.grid, results)));

  view.replaceChildren(
    h("header", { class: "page-head counters-head" },
      h("div", {}, h("h1", {}, "Counter-items"),
        h("p", { class: "lede" }, "What the enemy team brings, measured from each game's damage log, and which items players in high-level games (4+ leaderboard players) buy against it.")),
      h("label", { class: "hero-filter" }, hero != null ? heroIcon(meta, hero, { small: true }) : null, heroSel)),
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h2", {}, "Enemy brings, you answer"),
        h("small", {}, hero != null ? `${heroName(meta, hero)} players where there are enough games` : "Players in high-level games, all heroes")),
      h("div", { class: "window-body vs-list" }, cp.threats.map((t) => threatRow(meta, t, openItem)),
        h("p", { class: "small muted" }, "High = the top quarter of games for that threat. The items and heroes listed with a threat show up on the enemy team more often when it’s high. Click an item to see what gets bought against it. ",
          "Buying the answer also lowers the measured threat, so these gaps understate how much players react."))),
    buyVsBuy);
  await load();
  return null;
}

const TAG_SHORT = {
  anti_cc: "status resist / cleanse", anti_heal: "anti-heal", spirit_resist: "spirit resist", bullet_resist: "bullet resist",
  spirit_shred: "spirit shred", bullet_shred: "bullet shred", slow_resist: "slow resist", hard_cc: "stun / silence",
  lifesteal: "lifesteal", barrier: "barrier",
};
