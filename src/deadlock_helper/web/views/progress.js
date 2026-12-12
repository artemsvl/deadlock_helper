// Progress over time: each review measure across your games, oldest to newest, with a 5-game
// running median and flat benchmarks (top players, your level) for the heroes you played here.
import { api, fmtValue, h, heroName, loadPlot, plotStyle } from "../ui.js";

// Shown first; the rest sit behind "More measures".
const KEY_MEASURES = ["nw_10", "last_hit_rate_10", "hero_damage_per_min", "objective_presence", "time_dead_share", "teamfight_presence"];
// Validated pair for the dark surface (dataviz validator: all checks pass); "your level" is a neutral reference line.
const COLORS = { you: "#d07a12", top: "#5486cf", peer: "#9b9284" };
const WINDOW = 5;

const shortDate = (unix) => new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });

export async function renderProgress(slot, meta, account, heroFilter) {
  slot.replaceChildren(h("p", { class: "loading", style: { padding: "1rem 0" } }, "Reading your games…"));
  const q = new URLSearchParams({ limit: "40" });
  if (heroFilter) q.set("hero_id", heroFilter);
  let data, Plot;
  try {
    [data, Plot] = await Promise.all([api(`/api/players/${account}/progress?${q}`), loadPlot()]);
  } catch (err) {
    slot.replaceChildren(h("p", { class: "error" }, `Couldn't load your progress: ${err.message}. Charts also need jsdelivr.net to be reachable.`));
    return;
  }
  const games = data.games;
  if (games.length < 4) {
    slot.replaceChildren(h("p", { class: "empty" }, "Play a few more games to see a trend. Progress needs at least 4."));
    return;
  }
  const byKey = Object.fromEntries(data.measures.map((m) => [m.key, m]));
  const first = KEY_MEASURES.filter((k) => byKey[k]).map((k) => byKey[k]);
  const rest = data.measures.filter((m) => !KEY_MEASURES.includes(m.key) && m.direction !== 0);

  const legend = h("div", { class: "legend progress-legend", role: "list" },
    h("span", { role: "listitem" }, h("i", { class: "lg-dot won" }), "Your game (won)"),
    h("span", { role: "listitem" }, h("i", { class: "lg-dot" }), "Your game (lost)"),
    h("span", { role: "listitem" }, h("i", { class: "lg-line you" }), `You, median of the last ${WINDOW} games`),
    h("span", { role: "listitem" }, h("i", { class: "lg-line top" }), heroFilter ? "Top players on this hero" : "Top players on your heroes"),
    h("span", { role: "listitem" }, h("i", { class: "lg-line peer" }), "Your level"));

  // draw at the card's real width so text isn't scaled down
  const W = slot.clientWidth || 1100, GAP = 19, MIN = 380;
  const cols = Math.max(1, Math.floor((W + GAP) / (MIN + GAP)));
  const width = Math.floor((W - (cols - 1) * GAP) / cols) - 34;
  const grid = h("div", { class: "progress-grid" }, first.map((m) => chartCard(Plot, meta, games, m, width, data.benchmarks?.[m.key])));
  const more = h("details", { class: "more-measures" },
    h("summary", {}, `More measures (${rest.length})`));
  more.addEventListener("toggle", () => {
    if (more.open && more.children.length === 1) more.append(h("div", { class: "progress-grid" }, rest.map((m) => chartCard(Plot, meta, games, m, width, data.benchmarks?.[m.key]))));
  }, { once: false });

  slot.replaceChildren(...[
    h("p", { class: "lede", style: { marginBottom: "1rem" } },
      `Your last ${games.length} ${heroFilter ? `${heroName(meta, heroFilter)} ` : ""}games, oldest on the left. `,
      heroFilter ? "Dashed lines are the typical game of top players and of players at your level on this hero, from the current data."
        : "Dashed lines are the typical game of top players and of players at your level on the heroes you played here, weighted by how often you played each."),
    legend, grid, more,
    data.skipped ? h("p", { class: "small muted" }, `${data.skipped} games couldn't be read and are left out.`) : null].filter(Boolean));
}

function median(xs) {
  const s = xs.filter((x) => x != null).sort((a, b) => a - b);
  if (!s.length) return null;
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function chartCard(Plot, meta, games, m, width, bench = {}) {
  const rows = games.map((g, i) => {
    const v = g.values[m.key] ?? {};
    return { i: i + 1, start: g.start_time, hero: heroName(meta, g.hero_id), won: g.won, v: v.value, top: v.hero_top, peer: v.hero_peer };
  }).filter((d) => d.v != null);
  rows.forEach((d, j) => { d.roll = median(rows.slice(Math.max(0, j - WINDOW + 1), j + 1).map((x) => x.v)); });

  // headline: last 5 vs the 5 before, in plain words
  const recent = median(rows.slice(-WINDOW).map((d) => d.v));
  const before = median(rows.slice(-2 * WINDOW, -WINDOW).map((d) => d.v));
  const topNow = bench?.top ?? null;
  const flat = (y) => (y == null ? [] : [{ i: 0.5, y }, { i: n + 0.5, y }]);
  let trend = null;
  if (recent != null && before != null && before !== 0) {
    const change = (recent - before) / Math.abs(before);
    const better = m.direction * change;
    trend = Math.abs(change) < 0.05 ? ["flat", "about the same"] : better > 0 ? ["up", "better"] : ["down", "worse"];
  }
  const fmt = (v) => fmtValue(v, m.unit);
  const n = games.length;
  // about five ticks, one per calendar day at most
  const tickEvery = Math.max(1, Math.ceil(n / 5));
  const seenDays = new Set();
  const ticks = rows.filter((d) => (d.i - 1) % tickEvery === 0).map((d) => d.i).filter((i) => {
    const day = shortDate(games[i - 1].start_time);
    if (seenDays.has(day)) return false;
    seenDays.add(day);
    return true;
  });

  const chart = Plot.plot({
    width, height: 180, marginLeft: 46, marginRight: 12, marginTop: 10, marginBottom: 26,
    style: plotStyle(),
    x: { domain: [0.5, n + 0.5], label: null, ticks, tickFormat: (i) => (games[i - 1] ? shortDate(games[i - 1].start_time) : "") },
    y: { label: null, grid: true, nice: true, ticks: 4, tickFormat: fmt, zero: m.unit === "pct" || m.unit === "count" },
    marks: [
      Plot.line(flat(bench?.top), { x: "i", y: "y", stroke: COLORS.top, strokeWidth: 2, strokeDasharray: "6,4" }),
      Plot.line(flat(bench?.peer), { x: "i", y: "y", stroke: COLORS.peer, strokeWidth: 2, strokeDasharray: "1,4", strokeLinecap: "round" }),
      Plot.line(rows, { x: "i", y: "roll", stroke: COLORS.you, strokeWidth: 2 }),
      Plot.dot(rows, { x: "i", y: "v", r: 4, fill: (d) => (d.won ? COLORS.you : "#1f1e1c"), stroke: COLORS.you, strokeWidth: 1.5 }),
      Plot.tip(rows, Plot.pointerX({
        x: "i", y: "v",
        title: (d) => [`${shortDate(d.start)}, ${d.hero}, ${d.won ? "won" : "lost"}`, `You: ${fmt(d.v)}`,
          d.top != null ? `Top players on ${d.hero}: ${fmt(d.top)}` : null, d.peer != null ? `Your level on ${d.hero}: ${fmt(d.peer)}` : null].filter(Boolean).join("\n"),
      })),
    ],
  });
  chart.setAttribute("aria-label", `${m.label} across your last ${n} games`);

  return h("section", { class: "window progress-card" },
    h("header", { class: "window-title" }, h("h3", {}, m.label)),
    h("div", { class: "window-body" },
      h("p", { class: "trend" },
        h("span", {}, `Last ${WINDOW} games `, h("b", {}, fmt(recent))),
        before != null ? h("span", {}, `the ${WINDOW} before `, h("b", {}, fmt(before))) : null,
        trend ? h("span", { class: `edge ${trend[0]}` }, trend[1]) : null,
        topNow != null ? h("span", { class: "muted" }, `top players ${fmt(topNow)}`) : null),
      h("div", { class: "chart" }, chart)));
}
