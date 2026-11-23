// By rank: how each measure looks at every rank tier (deadlock-api, ranked games since the
// patch) and where your games sit, with the typical rank of the players you get matched with.
import { api, cssVar, h, heroName, loadPlot, plotStyle } from "../ui.js";

const YOU = "#d07a12";  // validated against the dark surface (dataviz validator)

export async function renderLadder(slot, meta, account, heroFilter) {
  slot.replaceChildren(h("p", { class: "loading", style: { padding: "1rem 0" } }, "Reading rank data from deadlock-api (the first time takes about 10 seconds)…"));
  const q = new URLSearchParams();
  if (heroFilter) q.set("hero_id", heroFilter);
  if (account != null) q.set("account", account);
  let data, Plot, pool;
  try {
    [data, Plot, pool] = await Promise.all([api(`/api/ladder?${q}`), loadPlot(),
      api(`/api/hero-pool${account != null ? `?account=${account}` : ""}`).catch(() => null)]);
  } catch (err) {
    slot.replaceChildren(h("p", { class: "error" }, `Couldn't load rank data: ${err.message}`));
    return;
  }
  const names = Object.fromEntries((meta.ranks ?? []).map((r) => [r.tier, r.name]));
  const level = data.level;
  const levelTier = level?.tier ?? null;
  const who = heroFilter ? `your ${heroName(meta, heroFilter)} games` : "your games";

  const summary = h("section", { class: "paper lined ladder-summary", style: { "--tilt": "-0.4deg" } },
    h("h2", {}, "Where you stand by rank"),
    h("p", {}, level
      ? [`Players in your games are typically `, h("b", {}, `${names[level.tier] ?? `tier ${level.tier}`} ${level.subrank}`),
        ` (from ${level.players.toLocaleString()} of their ranked player-games). `]
      : "Run `deadlock-helper peers` to estimate the rank of the players you get matched with. ",
      data.games ? `Below, ${who} (${data.games}) next to ranked players of every tier since the patch.` : "None of your games are in the data yet."),
    h("ul", { class: "habit-list", style: { marginTop: "0.6rem" } }, data.measures.filter((m) => m.you != null).map((m) =>
      h("li", {}, h("b", {}, m.label), `: ${placeText(m, names)}`))));

  const W = slot.clientWidth || 1100, GAP = 19, MIN = 360;
  const cols = Math.max(1, Math.floor((W + GAP) / (MIN + GAP)));
  const width = Math.floor((W - (cols - 1) * GAP) / cols) - 34;
  const grid = h("div", { class: "progress-grid" }, data.measures.map((m) => card(Plot, m, names, levelTier, width)));

  slot.replaceChildren(summary, pool?.heroes?.length ? poolWindow(meta, pool, names, heroFilter) : null,
    h("div", { class: "legend progress-legend", style: { marginTop: "1.6rem" } },
      h("span", {}, h("i", { class: "lg-bar" }), "middle half of that tier's games"),
      h("span", {}, h("i", { class: "lg-tick" }), "tier median"),
      h("span", {}, h("i", { class: "lg-line you" }), heroFilter ? `you on ${heroName(meta, heroFilter)}` : "you"),
      levelTier != null ? h("span", {}, h("i", { class: "lg-band" }), "typical rank in your games") : null),
    grid,
    h("p", { class: "small muted", style: { marginTop: "1rem" } },
      "Tier numbers come from deadlock-api's per-rank stat distributions for ranked matches since the latest patch. ",
      "Your values use the same definitions on your own games. Souls per minute barely changes with rank; hero and objective damage rise, and last hits fall as better players farm the jungle."));
}

function fmt(v, unit) {
  if (v == null) return "–";
  return unit === "count" ? v.toFixed(1) : Math.round(v).toLocaleString();
}

function placeText(m, names) {
  const first = m.tiers[0], last = m.tiers[m.tiers.length - 1];
  const better = (a, b) => (m.higher_is_better ? a >= b : a <= b);
  if (!better(m.you, first.p50)) return `${fmt(m.you, m.unit)}, ${m.higher_is_better ? "below" : "more than"} the ${names[first.tier]} median (${fmt(first.p50, m.unit)})`;
  if (better(m.you, last.p50)) return `${fmt(m.you, m.unit)}, at or above the ${names[last.tier]} median`;
  return `${fmt(m.you, m.unit)}, like a typical ${names[m.plays_like] ?? "?"} player`;
}

function card(Plot, m, names, levelTier, width) {
  const short = (t) => (names[t] ?? `T${t}`).slice(0, 3);
  const rows = m.tiers.map((t) => ({ ...t, name: short(t.tier) }));
  const domain = rows.map((r) => r.name);
  const marks = [
    levelTier != null && rows.some((r) => r.tier === levelTier)
      ? Plot.barY([rows.find((r) => r.tier === levelTier)], { x: "name", y1: () => Math.min(...rows.map((r) => r.p25)) * 0.9, y2: () => Math.max(...rows.map((r) => r.p75), m.you ?? 0) * 1.05, fill: cssVar("--builds-light"), fillOpacity: 0.1 })
      : null,
    Plot.ruleX(rows, { x: "name", y1: "p25", y2: "p75", stroke: cssVar("--bone-3"), strokeWidth: 8, strokeOpacity: 0.45 }),
    Plot.tickY(rows, { x: "name", y: "p50", stroke: cssVar("--bone"), strokeWidth: 2 }),
    m.you != null ? Plot.ruleY([m.you], { stroke: YOU, strokeWidth: 2 }) : null,
    m.you != null ? Plot.text([m.you], { x: domain[domain.length - 1], y: (d) => d, text: (d) => `you ${fmt(d, m.unit)}`, dy: -8, textAnchor: "end", fill: YOU, fontWeight: 600 }) : null,
    Plot.tip(rows, Plot.pointerX({ x: "name", y: "p50", title: (r) => `${names[r.tier]}\nMedian ${fmt(r.p50, m.unit)}\nMiddle half ${fmt(r.p25, m.unit)}–${fmt(r.p75, m.unit)}` })),
  ].filter(Boolean);
  const chart = Plot.plot({
    width, height: 180, marginLeft: 44, marginRight: 8, marginTop: 16, marginBottom: 26, style: plotStyle(),
    x: { domain, label: null, padding: 0.2 },
    y: { label: null, grid: true, ticks: 4, nice: true, zero: m.unit === "count", tickFormat: (v) => fmt(v, m.unit) },
    marks,
  });
  chart.setAttribute("aria-label", `${m.label} by rank tier`);
  return h("section", { class: "window progress-card" },
    h("header", { class: "window-title" }, h("h3", {}, m.label)),
    h("div", { class: "window-body" },
      h("p", { class: "trend" }, m.you != null ? h("span", {}, placeText(m, names)) : h("span", { class: "muted" }, "Not in your games")),
      h("div", { class: "chart" }, chart)));
}

// ------------------------------------------------------------------ hero pool
const POOL = [["player_damage_per_min", "Hero damage"], ["boss_damage_per_min", "Objective damage"],
  ["net_worth_per_min", "Souls/min"], ["last_hits", "Last hits"], ["deaths", "Deaths"]];

function poolWindow(meta, pool, names, heroFilter) {
  const tier = names[pool.tier] ?? `tier ${pool.tier}`;
  const rows = [...pool.heroes].sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
  const best = rows.find((r) => r.games >= 3 && r.score != null);
  const cell = (p, value, median, label) => {
    if (p == null) return h("td", { class: "muted" }, "–");
    const cls = p >= 50 ? "good" : p >= 25 ? "" : "bad";
    return h("td", { class: `pct-cell ${cls}`, "data-tip": `${label}: you ${Math.round(value)} vs ${tier} median ${Math.round(median)}\nBetter than ${Math.round(p)}% of ${tier} games on this hero` },
      h("span", { class: "pbar-mini" }, h("i", { style: { width: `${Math.max(2, Math.round(p))}%` } })), h("b", {}, `${Math.round(p)}`));
  };
  return h("section", { class: "window", style: { marginTop: "1.6rem" } },
    h("header", { class: "window-title" }, h("h2", {}, `Your heroes against ${tier} players`),
      h("small", {}, "Percentile of your typical game among their games on the same hero")),
    h("div", { class: "window-body table-scroll" },
      best ? h("p", { style: { margin: "0 0 0.8rem", color: "var(--bone-2)" } },
        `Closest to ${tier} level: `, h("b", { style: { color: "var(--bone)" } }, heroName(meta, best.hero_id)),
        ` (better than ${Math.round(best.score)}% of their games on average).`,
        rows.length > 1 ? " Heroes with fewer than 3 games are shown but too thin to judge." : "") : null,
      h("table", { class: "pool-table" },
        h("thead", {}, h("tr", {}, h("th", {}, "Hero"), h("th", {}, "Games"), POOL.map(([, l]) => h("th", {}, l)), h("th", {}, "Average"))),
        h("tbody", {}, rows.map((r) => h("tr", { class: r.hero_id === heroFilter ? "me" : "" },
          h("td", {}, h("span", { class: "item-cell" }, h("img", { class: "hero-icon sm", src: meta.heroes[r.hero_id]?.icon ?? "", alt: "" }), heroName(meta, r.hero_id))),
          h("td", { class: r.games < 3 ? "muted" : "" }, `${r.games} (${r.wins} won)`),
          POOL.map(([k, l]) => cell(r.percentiles[k], r.values[k], r.medians[k], l)),
          h("td", {}, h("b", {}, r.score != null ? `${Math.round(r.score)}` : "–")))))),
      h("p", { class: "small muted", style: { marginTop: "0.7rem" } },
        `50 means a typical ${tier} game. Deaths are flipped, so higher is better everywhere.`)));
}
