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

// answers players actually reach for: only those held clearly more often when the threat is high (same hero)
function answerItems(meta, b) {  // b = threat benchmark (rate_high, scope, items)
  const all = b?.items ?? [];
  const up = all.filter((i) => i.rises).slice(0, 5);
  if (!all.length) return null;
  const who = b?.scope === "this hero" ? "Players of this hero" : "High-level players";
  if (!up.length) return h("p", { class: "small muted" }, `${who} don't buy any of the answers clearly more often when it's high.`);
  return h("div", { class: "answer-row" }, up.map((i) =>
    h("span", { class: "item-cell" }, itemIcon(meta, i.item_id,
      `${i.name}: held ${pts(i.diff)} points more often when it's high (same hero); ${pct(i.rate_high)} vs ${pct(i.rate_low)}`),
      h("span", { class: "small up" }, `${pts(i.diff)}`))));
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

// "more than X% of games" counts only games strictly below, so a value of 0 never claims to beat anything
const rankText = (below) => below == null ? "" : below < 0.01 ? " · as low as it gets" : ` · more than ${pct(below)} of games`;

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
      h("span", { class: "small muted" }, rankText(t.share_below ?? t.percentile)),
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

// what a hero brings for each threat, as measured from its games
function heroMeasure(key, v) {
  if (v == null) return "–";
  if (key === "cc") return `${v.toFixed(1)} s of stuns, silences and similar per 10 min`;
  if (key === "healing") return `${souls(v)} healing per min`;
  if (key === "spirit_in") return `${pct(v)} of its damage is spirit`;
  if (key === "bullet_in") return `${pct(v)} of its damage is bullets`;
  if (key === "melee") return `${pct(v)} of its damage is melee`;
  if (key.endsWith("resisted")) return `owns a ${key.startsWith("spirit") ? "spirit" : "bullet"} resist item by 20:00 in ${pct(v)} of games`;
  return String(v);
}

function threatRow(meta, t, openItem, max) {
  const sig = t.signals ?? { items: [], heroes: [] };
  const strong = t.diff != null && t.diff > 0.02 && t.z > 2;
  const items = (t.items ?? []).filter((i) => i.rises).slice(0, 4);
  const flat = (t.items ?? []).filter((i) => !i.rises);
  return h("article", { class: "threat-vs" },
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
          small: true, tip: `${heroName(meta, x.hero_id)}: ${heroMeasure(t.key, x.value)} (average hero ${heroMeasure(t.key, x.avg)})`,
        })))) : null),
    h("div", { class: `vs-mid${strong ? " strong" : ""}` },
      h("span", { class: "vs-pts" }, t.diff == null ? "–" : pts(t.diff)),
      h("span", { class: "small" }, t.diff == null ? "not enough games" : strong ? "pts more often held when it's high (same hero)" : "no clear reaction")),
    h("div", { class: "vs-answer" },
      h("h3", {}, t.answer_label),
      h("p", { class: "small muted" }, t.rate_high == null ? "Not enough games." :
        `${pct(t.rate_high)} of players buy one when it's high (${pct(t.rate_low)} otherwise)` +
        (t.median_answer_s != null ? `, usually by ${clock(t.median_answer_s)}.` : ".")),
      items.length ? h("ul", { class: "answer-list" }, items.map((i) => h("li", {},
        tile(meta, i.item_id, { size: "sm", onClick: () => openItem(i.item_id, "self"),
          tip: `${i.name}: held by ${pct(i.rate_high)} when it's high, ${pct(i.rate_low)} otherwise` }),
        h("span", { class: "nm" }, i.name),
        h("div", { class: "rise-bar", role: "img", "aria-label": `${pts(i.diff)} points` },
          h("span", { style: { width: `${Math.max(4, (i.diff / max) * 100)}%` } })),
        h("span", { class: "num small up", "data-tip": "Points more often held when it's high, compared within each hero" }, pts(i.diff)))))
        : h("p", { class: "small muted" }, "None of the answers is bought clearly more often when it's high."),
      flat.length ? h("p", { class: "small muted flat-answers" }, "Not bought more often: ",
        flat.map((i, k) => [k ? ", " : "", i.name])) : null));
}

function picker(meta, selected, onPick, triggers) {
  const items = Object.entries(meta.items).filter(([, x]) => x.shop && x.tier && x.slot && x.icon).map(([id, x]) => ({ id: Number(id), ...x }));
  const search = h("input", { type: "search", placeholder: "Find an item", "aria-label": "Find an item" });
  let onlyTriggers = true;
  const grid = h("div", { class: "picker-grid" }, SLOTS.map(([slot, label]) => h("div", { class: `picker-col cat-${slot}` },
    h("h3", {}, label),
    [1, 2, 3, 4].map((tier) => {
      const row = items.filter((x) => x.slot === slot && x.tier === tier).sort((a, b) => a.name.localeCompare(b.name));
      return row.length ? h("div", { class: "picker-tier" }, h("span", { class: "tier-mark" }, `${[800, 1600, 3200, 6400][tier - 1].toLocaleString()}`),
        h("div", { class: "tile-row" }, row.map((x) => {
          const t = tile(meta, x.id, { onClick: () => onPick(x.id), selected: x.id === selected });
          if (triggers[x.id]) t.dataset.trigger = "1";
          return t;
        }))) : null;
    }))));
  const apply = () => {
    const q = search.value.trim().toLowerCase();
    for (const el of grid.querySelectorAll(".item-tile")) {
      const hide = onlyTriggers && !el.dataset.trigger;
      el.hidden = hide;
      el.classList.toggle("dim", Boolean(q) && !el.dataset.name.includes(q));
    }
    for (const row of grid.querySelectorAll(".picker-tier")) row.hidden = ![...row.querySelectorAll(".item-tile")].some((e) => !e.hidden);
  };
  search.addEventListener("input", apply);
  const scope = segmented([["answer", "Items that need an answer"], ["all", "All items"]], "answer", (v) => {
    onlyTriggers = v === "answer";
    for (const b of scope.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.textContent.startsWith(v === "answer" ? "Items" : "All")));
    apply();
  }, "Which items");
  apply();
  return { search, grid, scope };
}

const REACTS = (r) => r.diff >= 0.02 && r.z >= 3;

function responseView(meta, resp, item, side) {
  const it = meta.items[item] ?? {};
  if (!resp) return h("p", { class: "muted" }, "Pick an item to see what answers it, and whether high-level players actually buy the answers.");
  const enemy = side === "enemy";
  const head = h("div", { class: "resp-head" }, tile(meta, item, { size: "lg" }),
    h("div", {},
      h("h3", {}, enemy ? `An enemy has ${it.name}` : `You have ${it.name}`),
      h("p", { class: "small muted" }, resp.n_with < 30
        ? `Only ${resp.n_with} games with it so far, too few to compare.`
        : `${resp.n_with.toLocaleString()} high-level games where ${enemy ? "an enemy" : "the player"} bought it, usually by ${clock(resp.median_trigger_s)}. ` +
          `"Holding" = ${enemy ? "the player owns" : "an enemy owns"} the item ${Math.round((resp.window_s ?? 480) / 60)} minutes later, compared with games of the same hero without it.`)));
  if (resp.n_with < 30) return h("div", {}, head);
  const rules = resp.rules ?? [];
  if (!rules.length) {
    return h("div", {}, head,
      h("p", {}, `${it.name} isn't something you need to answer with a specific item.`),
      otherList(meta, resp, enemy));
  }
  const all = rules.flatMap((r) => r.answers);
  const reacting = all.filter(REACTS);
  const summary = reacting.length
    ? `High-level ${enemy ? "players" : "enemies"} react: ${reacting.map((a) => a.name).join(", ")} ${reacting.length > 1 ? "are" : "is"} held clearly more often.`
    : `High-level ${enemy ? "players" : "enemies"} barely change their build for it: the answers are held about as often with or without it. They buy them proactively, or answer the hero rather than the item.`;
  return h("div", {}, head,
    h("p", { class: `resp-summary ${reacting.length ? "up" : ""}` }, summary),
    rules.map((rule) => h("section", { class: "rule-block" },
      h("p", { class: "rule-why" }, rule.note),
      h("h4", {}, rule.threat, h("span", { class: "muted" }, " → "), rule.answer_label),
      rule.group_note ? h("p", { class: "small muted" }, rule.group_note) : null,
      h("table", { class: "table answer-table" },
        h("thead", {}, h("tr", {}, h("th", {}, "Answer"), h("th", { class: "num" }, "Held with it"), h("th", { class: "num" }, "Usually"),
          h("th", { class: "num" }, "Difference"), h("th", {}, ""))),
        h("tbody", {}, rule.answers.map((a) => h("tr", {},
          h("td", {}, h("span", { class: "item-cell" }, tile(meta, a.item_id, { size: "sm" }), a.name)),
          h("td", { class: "num" }, pct(a.rate_with)),
          h("td", { class: "num muted" }, pct(a.rate_without)),
          h("td", { class: `num ${REACTS(a) ? "up" : "muted"}`, "data-tip": "Percentage points, compared within each hero" }, pts(a.diff)),
          h("td", { class: `small ${REACTS(a) ? "up" : "muted"}` }, REACTS(a) ? "they react" : "no change"))))),
      rule.avoid?.length ? h("p", { class: "avoid" }, h("b", {}, "Doesn't help: "),
        rule.avoid.map((a, i) => [i ? ", " : "", h("span", { class: "item-cell inline" }, tile(meta, a.item_id, { size: "xs" }), a.name)]),
        rule.avoid_why ? ` (${rule.avoid_why})` : "") : null)),
    otherList(meta, resp, enemy));
}

function otherList(meta, resp, enemy) {
  if (!resp.items?.length) return null;
  return h("section", { class: "rule-block" },
    h("h4", {}, `Other counter items ${enemy ? "players" : "enemies"} add`),
    h("ul", { class: "itemlist" }, resp.items.map((r) => h("li", { class: "item-cell" }, tile(meta, r.item_id, { size: "sm" }),
      h("span", {}, h("b", {}, r.name), ` held in ${pct(r.rate_with)} of games, usually ${pct(r.rate_without)} (${pts(r.diff)} pts)`)))));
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
  const pick = picker(meta, item, (id) => openItem(id), cp.triggers ?? {});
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

  // one scale for every card's bars, so +3 is the same length everywhere (per-card scales made +3.5 and +10.3 look equal)
  const barMax = Math.max(0.005, ...cp.threats.flatMap((t) => (t.items ?? []).filter((i) => i.rises).map((i) => i.diff)));
  const heroSel = h("select", { "aria-label": "Hero", onchange: (e) => {
    const p = new URLSearchParams(params); e.target.value ? p.set("hero", e.target.value) : p.delete("hero");
    if (item != null) p.set("item", item); location.hash = `#/counters?${p}`;
  } },
    h("option", { value: "" }, "All heroes"),
    Object.entries(meta.heroes).sort((a, b) => a[1].name.localeCompare(b[1].name)).map(([id, x]) =>
      h("option", { value: id, selected: Number(id) === hero }, x.name)));

  const buyVsBuy = h("section", { class: "window", id: "buy-vs-buy" },
    h("header", { class: "window-title" }, h("h2", {}, "Buy vs buy"), h("small", {}, "What answers an item, and whether players hold the answer")),
    h("div", { class: "window-body" },
      h("div", { class: "toolbar" }, pick.scope, pick.search, sideCtl),
      h("div", { class: "bvb" }, pick.grid, results)));

  view.replaceChildren(
    h("header", { class: "page-head counters-head" },
      h("div", {}, h("h1", {}, "Counter-items"),
        h("p", { class: "lede" }, "What the enemy team brings, measured from each game's damage log, and which items players in high-level games (4+ leaderboard players) buy against it.")),
      h("label", { class: "hero-filter" }, hero != null ? heroIcon(meta, hero, { small: true }) : null, heroSel)),
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h2", {}, "Enemy brings, you answer"),
        h("small", {}, hero != null ? `${heroName(meta, hero)} players where there are enough games` : "Players in high-level games, all heroes")),
      h("div", { class: "window-body vs-list" }, cp.threats.map((t) => threatRow(meta, t, openItem, barMax)),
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
