// Progress over time: each review measure across your games, oldest to newest, with a 5-game
// running median and flat benchmarks (top players, your level) for the heroes you played here.
import { api, fmtValue, h, heroName, loadPlot, plotStyle } from "../ui.js";
import { CUTOFFS, GRADE_HELP, gradeBadge, letterFor } from "./grades.js";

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
    gradeChart(Plot, meta, games, account, (W || 1100) - 34),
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


// ------------------------------------------------------------------ grades over time (full width)
// Bands are the letter ranges (grades.py cut-offs); each game is a dot in its grade's colour, filled when
// won and hollow when lost; the line is the 5-game running median. Click a dot for the game's review.
const BAND_COLORS = { S: "#ffed79", A: "#5fe69e", B: "#d6c9b3", C: "#e0612b", D: "#a3302f", F: "#c2552a" };
const BANDS = [["S", 0.95, 1], ["A", 0.75, 0.95], ["B", 0.32, 0.75], ["C", 0.11, 0.32], ["D", 0.05, 0.11], ["F", 0, 0.05]];

function gradeChart(Plot, meta, games, account, width) {
  const rows = games.map((g, i) => ({ i: i + 1, ...g })).filter((g) => g.grade?.pct != null);
  if (rows.length < 3) return null;
  rows.forEach((d, j) => { d.roll = median(rows.slice(Math.max(0, j - WINDOW + 1), j + 1).map((x) => x.grade.pct)); });
  const n = games.length;
  const color = (l) => BAND_COLORS[l.charAt(0)] ?? "#d6c9b3";
  const avg = rows.reduce((a, d) => a + d.grade.pct, 0) / rows.length;
  const last5 = median(rows.slice(-WINDOW).map((d) => d.grade.pct)), prev5 = median(rows.slice(-2 * WINDOW, -WINDOW).map((d) => d.grade.pct));
  const tickEvery = Math.max(1, Math.ceil(n / 8));
  const seen = new Set();  // one tick per calendar day: several games a day repeated the date
  const dayTicks = rows.filter((d) => (d.i - 1) % tickEvery === 0).map((d) => d.i).filter((i) => {
    const day = games[i - 1] ? shortDate(games[i - 1].start_time) : "";
    if (seen.has(day)) return false;
    seen.add(day);
    return true;
  });
  const chart = Plot.plot({
    width, height: 300, marginLeft: 34, marginRight: 16, marginTop: 12, marginBottom: 28,
    style: plotStyle(),
    x: { domain: [0.5, n + 0.5], label: null, ticks: dayTicks, tickFormat: (i) => (games[i - 1] ? shortDate(games[i - 1].start_time) : "") },
    y: { domain: [0, 1], label: null, ticks: BANDS.map(([, lo, hi]) => (lo + hi) / 2), tickFormat: (v) => BANDS.find(([, lo, hi]) => Math.abs((lo + hi) / 2 - v) < 1e-6)?.[0] ?? "", tickSize: 0 },
    marks: [
      Plot.rectY(BANDS, { x1: 0.5, x2: n + 0.5, y1: (b) => b[1], y2: (b) => b[2], fill: (b) => BAND_COLORS[b[0]], fillOpacity: (b) => (b[0] === "B" ? 0.05 : 0.09) }),
      Plot.ruleY(CUTOFFS.slice(0, -1).map(([, c]) => c).filter((c) => BANDS.some(([, lo]) => lo === c)), { stroke: "#ffffff", strokeOpacity: 0.08 }),
      Plot.line(rows, { x: "i", y: "roll", stroke: "#ffefd7", strokeWidth: 2, strokeOpacity: 0.85, curve: "monotone-x" }),
      Plot.dot(rows, { x: "i", y: (d) => d.grade.pct, r: 5.5, stroke: (d) => color(d.grade.letter), strokeWidth: 2, fill: (d) => (d.won ? color(d.grade.letter) : "#1f1e1c") }),
      Plot.tip(rows, Plot.pointerX({
        x: "i", y: (d) => d.grade.pct,
        title: (d) => [`${shortDate(d.start_time)}, ${heroName(meta, d.hero_id)}, ${d.won ? "won" : "lost"}`,
          `Grade ${d.grade.letter}: ${d.grade.place} of ${d.grade.of} in the game${d.grade.award ? ` (${d.grade.award === "mvp" ? "best on the winning team" : "best on the losing team"})` : ""}`,
          `Better than ${Math.round(d.grade.pct * 100)}% of graded games`, "Click for the review"].join("\n"),
      })),
    ],
  });
  chart.style.cursor = "pointer";
  chart.addEventListener("click", () => { const d = chart.value; if (d?.match_id) location.hash = `#/review/${d.match_id}/${account}`; });
  chart.setAttribute("aria-label", `Game grades across your last ${n} games`);
  const trend = last5 != null && prev5 != null ? (Math.abs(last5 - prev5) < 0.05 ? "about the same as the 5 before" : last5 > prev5 ? "better than the 5 before" : "worse than the 5 before") : null;
  return h("section", { class: "window progress-card gr-progress" },
    h("header", { class: "window-title" }, h("h3", {}, "Game grades"), h("a", { class: "gr-help", href: GRADE_HELP, style: { marginTop: 0 } }, "How grades are made")),
    h("div", { class: "window-body" },
      h("div", { class: "gr-progress-head" },
        h("span", { class: "gr-progress-stat" }, gradeBadge(letterFor(avg), { size: "md" }), h("span", {}, h("b", {}, "average"), h("small", {}, `${rows.length} graded games`))),
        last5 != null ? h("span", { class: "gr-progress-stat" }, gradeBadge(letterFor(last5), { size: "md" }), h("span", {}, h("b", {}, "last 5 games"), h("small", {}, trend ?? ""))) : null,
        h("span", { class: "legend progress-legend", style: { margin: 0 } },
          h("span", {}, h("i", { class: "lg-dot won", style: { background: "#d6c9b3", borderColor: "#d6c9b3" } }), "won"),
          h("span", {}, h("i", { class: "lg-dot", style: { borderColor: "#d6c9b3" } }), "lost"),
          h("span", {}, h("i", { class: "lg-line", style: { borderTopColor: "#ffefd7" } }), `${WINDOW}-game running median`),
          h("span", {}, "dot colour = the letter"))),
      h("div", { class: "chart" }, chart)));
}
