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
  const images = Object.fromEntries((meta.ranks ?? []).map((r) => [r.tier, r.image]));
  const level = data.level;
  const levelTier = level?.tier ?? null;
  const who = heroFilter ? `your ${heroName(meta, heroFilter)} games` : "your games";

  const head = h("section", { class: "lad-head" },
    levelTier != null && images[levelTier] ? h("img", { class: "lad-emblem", src: images[levelTier], alt: "" }) : null,
    h("div", {},
      h("p", { class: "ctx" }, "Your lobbies"),
      h("h2", {}, level ? `${names[level.tier] ?? `Tier ${level.tier}`} ${level.subrank}` : "Rank unknown"),
      h("p", { class: "lede" }, level
        ? `The typical rank of the players in your games, from ${level.players.toLocaleString()} of their ranked games. `
        : "Run `deadlock-helper peers` to estimate the rank of the players you get matched with. ",
        data.games ? `Below, ${who} (${data.games}) against ranked games at every rank since the patch.` : "None of your games are in the data yet.")));

  const seps = separatorsSection(data.separators, meta, names, images, levelTier);

  const W = slot.clientWidth || 1100, GAP = 19, MIN = 360;
  const cols = Math.max(1, Math.floor((W + GAP) / (MIN + GAP)));
  const width = Math.floor((W - (cols - 1) * GAP) / cols) - 34;
  const charts = h("div", { class: "progress-grid" }, data.measures.map((m) => card(Plot, m, names, levelTier, width)));

  slot.replaceChildren(head, seps,
    pool?.heroes?.length ? poolWindow(meta, pool, names, heroFilter) : null,
    h("details", { class: "lad-detail" },
      h("summary", {}, "All measures by rank (deadlock-api distributions)"),
      h("div", { class: "legend progress-legend" },
        h("span", {}, h("i", { class: "lg-bar" }), "middle half of that rank's games"),
        h("span", {}, h("i", { class: "lg-tick" }), "rank median"),
        h("span", {}, h("i", { class: "lg-line you" }), heroFilter ? `you on ${heroName(meta, heroFilter)}` : "you"),
        levelTier != null ? h("span", {}, h("i", { class: "lg-band" }), "your lobbies' rank") : null),
      charts));
}

// ------------------------------------------------------------------ what separates the ranks
// Measures that move steadily with rank (this app's ranked games, ladder.rank_separators), one card each:
// the eleven ranks evenly along a track, your typical game placed where the rank medians put it, and
// your lobbies' rank for reference. Direction is the data's: some go up with rank, some down.
function fmtSep(v, unit) {
  if (v == null) return "–";
  if (unit === "pct") return `${Math.round(v * 100)}%`;
  if (unit === "souls") return v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(Math.round(v));
  if (unit === "time") return `${Math.floor(v / 60)}:${String(Math.round(v % 60)).padStart(2, "0")}`;
  if (unit === "minute") return v.toFixed(1);
  if (unit === "rate") return v.toFixed(1);
  return Math.round(v).toLocaleString();
}

// where a value sits along the ranks: fractional tier from the medians (made monotone in the data's direction)
function rankPosition(m) {
  if (m.you == null || m.tiers.length < 3) return null;
  const up = m.tiers.at(-1).p50 >= m.tiers[0].p50;
  const s = up ? 1 : -1;
  const seq = m.tiers.map((t) => ({ tier: t.tier, v: s * t.p50 }));
  for (let i = 1; i < seq.length; i++) seq[i].v = Math.max(seq[i].v, seq[i - 1].v);
  const v = s * m.you;
  if (v < seq[0].v) return { pos: seq[0].tier, below: true };
  if (v >= seq.at(-1).v) return { pos: seq.at(-1).tier, above: v > seq.at(-1).v };
  let i = 0;
  while (i < seq.length - 1 && seq[i + 1].v <= v) i++;
  const a = seq[i], b = seq[i + 1];
  return { pos: a.tier + (b.v > a.v ? (v - a.v) / (b.v - a.v) : 0) };
}

function separatorsSection(sep, meta, names, images, levelTier) {
  if (!sep?.measures?.length) return null;
  const cards = sep.measures.filter((m) => m.separates);
  const flat = sep.measures.filter((m) => !m.separates);
  const allTiers = [...new Set(cards.flatMap((m) => m.tiers.map((t) => t.tier)))].sort((a, b) => a - b);
  const lo = allTiers[0], hi = allTiers.at(-1);
  const x = (tier) => `${((tier - lo) / Math.max(hi - lo, 1)) * 100}%`;
  const card = (m) => {
    const p = rankPosition(m);
    const first = m.tiers[0], last = m.tiers.at(-1);
    const up = last.p50 >= first.p50;
    const like = !p ? null : p.below ? `below every rank (${names[first.tier]}: ${fmtSep(first.p50, m.unit)})`
      : p.above ? `beyond ${names[last.tier]}` : `like a typical ${names[Math.round(p.pos)] ?? "?"} game`;
    const vsLobby = p && levelTier != null ? (p.below ? "lo" : Math.round(p.pos) >= levelTier ? "hi" : "lo") : "";
    return h("article", { class: `lad-sep ${vsLobby}` },
      h("h3", {}, m.label),
      h("p", { class: "lad-range" }, `${names[first.tier]} ${fmtSep(first.p50, m.unit)}`, h("i", { "aria-hidden": "true" }, up ? " → " : " → "), `${names[last.tier]} ${fmtSep(last.p50, m.unit)}`,
        h("small", {}, up ? "higher ranks: more" : "higher ranks: less")),
      h("div", { class: "track", role: "img", "aria-label": `${m.label}: you ${fmtSep(m.you, m.unit)}, ${like ?? "no games"}` },
        h("i", { class: "line" }),
        allTiers.map((t) => h("span", { class: `rk${t === levelTier ? " mine" : ""}`, style: { left: x(t) }, "data-tip": `${names[t]}: typical ${fmtSep(m.tiers.find((z) => z.tier === t)?.p50, m.unit)}${t === levelTier ? " (your lobbies)" : ""}` },
          images[t] ? h("img", { src: images[t], alt: "" }) : null)),
        p ? h("span", { class: `you${p.below ? " below" : ""}${p.above ? " above" : ""}`, style: { left: p.below ? "-2%" : p.above ? "102%" : x(p.pos) } },
          h("b", {}, fmtSep(m.you, m.unit))) : null),
      h("p", { class: "lad-verdict" }, p ? ["You: ", h("b", {}, fmtSep(m.you, m.unit)), `, ${like}.`] : "Not in your games yet."));
  };
  return h("section", { class: "lad-sep-wrap" },
    h("h2", {}, "What separates the ranks"),
    h("p", { class: "lede" }, `The numbers that change steadily from ${names[lo]} to ${names[hi]} in ranked games${sep.scope === "this hero" ? " on this hero" : ""}, and where your typical game sits. Your lobbies' rank is ringed.`),
    h("div", { class: "lad-seps" }, cards.map(card)),
    flat.length ? h("div", { class: "lad-flat" },
      h("span", { class: "lbl" }, "About the same at every rank:"),
      flat.map((m) => h("span", { class: "lad-flat-chip", "data-tip": `${names[m.tiers[0].tier]} ${fmtSep(m.tiers[0].p50, m.unit)}, ${names[m.tiers.at(-1).tier]} ${fmtSep(m.tiers.at(-1).p50, m.unit)}; it doesn't move steadily with rank` },
        m.label, h("b", {}, `you ${fmtSep(m.you, m.unit)}`)))) : null,
    h("p", { class: "note-line" }, "From this app's ranked games since the latest patch, by each player's own rank."));
}

function fmt(v, unit) {
  if (v == null) return "–";
  if (unit === "pct") return `${Math.round(v * 100)}%`;
  if (unit === "count" || unit === "rate") return v.toFixed(1);
  return Math.round(v).toLocaleString();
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
    y: { label: null, grid: true, ticks: 4, nice: true, zero: m.unit === "count", tickFormat: (v) => (m.unit === "pct" ? `${Math.round(v * 100)}%` : fmt(v, m.unit)) },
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
