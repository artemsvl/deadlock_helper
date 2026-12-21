// "Overview" (home tab): the record over a chosen window of games (match history, every game),
// your game against players at your level, where your results change, and from the reviewed
// games how you die, lanes and enemies, what changes when you win and items you skip.
//
// Colour: wins and losses use a validated pair (dataviz validator, dark surface #1f1e1c: all
// checks pass, deutan ΔE 10.2) - teal for won, terracotta for lost, grey for "about the same".
// Numbers and labels stay in text colours; only marks (bars, squares, dots) carry the colour.
import { TEAM_NAMES, clock, cssVar, fmtValue, h, heroIcon, heroName, heroVars, loadPlot, pct, plotStyle } from "../ui.js";
import { GRADE_HELP, gradeBadge, letterFor } from "./grades.js";

export const WINDOWS = ["20", "50", "patch", "all"];
export const DEFAULT_WINDOW = "20";

const shortDate = (unix) => new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
const longDate = (unix) => new Date(unix * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
// a percentile reads as "better than N% of games", never as a place ("43rd" looks like 43rd of 100 players)
const pc = (v) => `${Math.round(v * 100)}%`;

export function windowLabel(w, patchSince) {
  if (w === "patch") return patchSince ? `Since the ${new Date(patchSince).toLocaleDateString(undefined, { month: "short", day: "numeric" })} patch` : "Since the patch";
  if (w === "all") return "All games";
  return `Last ${w}`;
}

// links, so the choice lives in the URL and the back button works
export function windowBar(current, href, patchSince, count) {
  return h("div", { class: "ov-bar" },
    h("nav", { class: "segmented", "aria-label": "Which games" },
      WINDOWS.filter((w) => w !== "patch" || patchSince).map((w) =>
        h("a", { href: href(w), class: "ov-seg", "aria-current": w === current ? "true" : null }, windowLabel(w, patchSince)))),
    count != null ? h("span", { class: "muted small" }, `${count} ${count === 1 ? "game" : "games"}`) : null);
}

// one game as a mark: a square on one hero, the hero's icon across heroes
function resultMark(meta, r, account, withHero, grade = null) {
  const g = grade?.letter;
  return h("a", {
    class: `ov-mark${r.won ? " won" : ""}${withHero ? " hero" : ""}${g ? " graded" : ""}`, href: `#/review/${r.match_id}/${account}`,
    "aria-label": `${longDate(r.start_time)}, ${heroName(meta, r.hero_id)}, ${r.won ? "won" : "lost"}${g ? `, grade ${g}` : ""}`,
    "data-tip": `${longDate(r.start_time)}: ${heroName(meta, r.hero_id)}, ${r.won ? "won" : "lost"}${g ? `, grade ${g}${grade.award ? ` (${grade.award === "mvp" ? "best on the winning team" : "best on the losing team"})` : ""}` : ""}\n${r.kills}/${r.deaths}/${r.assists}, ${Math.round(r.souls_per_min)} souls per minute, ${clock(r.duration_s ?? 0)}`,
  }, withHero ? h("img", { src: meta.heroes[r.hero_id]?.icon ?? "", alt: "", loading: "lazy" }) : null,
  g ? h("span", { class: `ov-g b-${g.charAt(0)}` }, g) : null);
}

// ------------------------------------------------------------------ the record
// average and most common grade over the window's graded games
function gradeSummary(rows, grades) {
  const gs = rows.map((r) => grades?.[String(r.match_id)]).filter((g) => g?.letter);
  if (!gs.length) return null;
  const withPct = gs.filter((g) => g.pct != null);
  const avg = withPct.length ? withPct.reduce((a, g) => a + g.pct, 0) / withPct.length : null;
  const counts = new Map();
  for (const g of gs) counts.set(g.letter, (counts.get(g.letter) ?? 0) + 1);
  const [mode, modeN] = [...counts.entries()].sort((a, b) => b[1] - a[1] || letterRank(a[0]) - letterRank(b[0]))[0];
  return { avg: avg != null ? letterFor(avg) : null, avgPct: avg, mode, modeN, n: gs.length, awards: gs.filter((g) => g.award).length };
}
const letterRank = (l) => ["S", "A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D", "F"].indexOf(l);

export function recordCard(meta, o, { account, heroFilter, title, grades = null }) {
  const t = o.totals;
  if (!t) return h("p", { class: "empty" }, "No normal-mode games in this window. Pick a longer one above.");
  const rows = [...o.games].reverse();  // oldest to newest
  const s = o.streaks;
  const prev = o.previous;
  const change = (key, better = 1, fmt = (v) => v.toFixed(1)) => {
    if (!prev || prev[key] == null) return null;
    const d = t[key] - prev[key];
    if (prev[key] && Math.abs(d / prev[key]) < 0.03) return h("small", { class: "ov-chg" }, `same as the ${prev.games} before`);
    const good = d * better > 0;
    return h("small", { class: `ov-chg ${good ? "up" : "down"}` }, h("i", { "aria-hidden": "true" }), `${d > 0 ? "+" : "−"}${fmt(Math.abs(d))} vs the ${prev.games} before`);
  };
  const kpi = (value, label, extra) => h("div", { class: "ov-kpi" }, h("b", {}, value), h("span", {}, label), extra ?? null);
  const streak = s.current > 0 ? `${s.current} won` : `${-s.current} lost`;
  // portraits: the hero's card, or a small fan of the three you played most here
  const top = heroFilter ? [heroFilter] : (o.hero_pool ?? []).slice(0, 3).map((p) => p.hero_id);
  const cards = h("div", { class: `ov-cards n${top.length}`, "aria-hidden": "true" },
    top.map((hid) => h("img", { src: meta.heroes[hid]?.card ?? "", alt: "", loading: "lazy" })));

  return h("section", { class: "ov-record", style: heroVars(meta, heroFilter ?? top[0]) },
    h("div", { class: "ov-rec-main" },
      h("p", { class: "ctx" }, title, h("span", {}, `${shortDate(rows[0].start_time)} to ${shortDate(rows.at(-1).start_time)}`)),
      h("div", { class: "ov-scoreline" },
        h("div", { class: "wl", "aria-label": `${t.wins} wins, ${t.games - t.wins} losses` },
          h("span", { class: "side" }, h("b", {}, t.wins), h("small", {}, h("i", { class: "key won" }), "won")),
          h("span", { class: "dash", "aria-hidden": "true" }, "–"),
          h("span", { class: "side" }, h("b", {}, t.games - t.wins), h("small", {}, h("i", { class: "key" }), "lost"))),
        h("div", { class: "rate" },
          h("b", {}, pct(t.win_rate)), h("span", {}, " won"),
          t.win_rate_ci ? h("span", { class: "range", "data-tip": `With ${t.games} games, the real rate is likely between ${Math.round(t.win_rate_ci[0] * 100)}% and ${Math.round(t.win_rate_ci[1] * 100)}%.` },
            `likely ${Math.round(t.win_rate_ci[0] * 100)}–${Math.round(t.win_rate_ci[1] * 100)}%`) : null,
          change("win_rate", 1, (v) => `${Math.round(v * 100)} pts`)),
        (() => {
          const gsum = gradeSummary(rows, grades);
          if (!gsum) return null;
          return h("a", { class: "ov-grade", href: GRADE_HELP, "data-tip": `Over the ${gsum.n} graded games here. Average: the letter for your average score percentile (${Math.round((gsum.avgPct ?? 0) * 100)}th). Most common: the letter you got most often. ${gsum.awards} games earned the best-player mark of their team. Click for how grades are made.` },
            gsum.avg ? h("span", { class: "ov-gstat" }, gradeBadge(gsum.avg, { size: "lg" }), h("span", {}, h("b", {}, "average grade"), h("small", {}, `${gsum.n} graded games`))) : null,
            h("span", { class: "ov-gstat" }, gradeBadge(gsum.mode, { size: "md" }), h("span", {}, h("b", {}, "most common"), h("small", {}, `${gsum.modeN} of ${gsum.n} games`))));
        })()),
      h("div", { class: "ov-results" },
        h("div", { class: "ov-marks", role: "list", "aria-label": "Each game, oldest first" }, rows.map((r) => resultMark(meta, r, account, !heroFilter, grades?.[String(r.match_id)]))),
        h("p", {}, grades && Object.keys(grades).length ? "Each game, oldest first, with its grade where reviewed. Open one for its review." : "Each game, oldest first. Open one for its review.")),
      h("div", { class: "ov-kpis" },
        kpi(Math.round(t.souls_per_min).toLocaleString(), "souls per min", change("souls_per_min", 1, (v) => Math.round(v))),
        kpi(t.deaths.toFixed(1), "deaths per game", change("deaths", -1)),
        kpi(t.last_hits_per_min.toFixed(1), "last hits per min", change("last_hits_per_min")),
        kpi(t.kda.toFixed(2), "KDA", h("small", { class: "ov-chg", "data-tip": "Kills / deaths / assists per game. KDA = (kills + assists) / deaths." },
          `${t.kills.toFixed(1)} / ${t.deaths.toFixed(1)} / ${t.assists.toFixed(1)}`)),
        kpi(clock(t.duration_s), "typical game"),
        kpi(streak, "in a row now", h("small", { class: "ov-chg" }, `best ${s.longest_win}, worst ${s.longest_loss}`)))),
    cards);
}

// ------------------------------------------------------------------ where your results change
function wilson(k, n, z = 1.96) {
  if (!n) return null;
  const p = k / n, d = 1 + (z * z) / n, c = (p + (z * z) / (2 * n)) / d;
  const half = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d;
  return [Math.max(0, c - half), Math.min(1, c + half)];
}

const LENGTHS = [[0, 25, "under 25 min"], [25, 35, "25–35 min"], [35, 45, "35–45 min"], [45, 1e9, "45 min +"]];
const HOURS = [[0, 6, "night", "0–6 h"], [6, 12, "morning", "6–12 h"], [12, 18, "afternoon", "12–18 h"], [18, 24, "evening", "18–24 h"]];
const SESSION = ["", "1st game of a session", "2nd game of a session", "3rd game of a session", "4th game or later in a session"];

function situations(games) {
  const split = (title, note, defs) => ({
    title, note, rows: defs.map(([label, say, test]) => {
      const g = games.filter(test);
      const wins = g.filter((r) => r.won).length;
      return { label, say, games: g, n: g.length, wins, rate: g.length ? wins / g.length : null, ci: wilson(wins, g.length) };
    }).filter((r) => r.n),
  });
  const hour = (r) => new Date(r.start_time * 1000).getHours();
  const day = (r) => new Date(r.start_time * 1000).getDay();
  return [
    split("Game in a session", "Games less than an hour apart, on any hero.",
      [1, 2, 3, 4].map((k) => [["", "1st", "2nd", "3rd", "4th or later"][k], SESSION[k], (r) => r.session_pos === k])),
    split("Right after", "The game before, in the same session.", [
      ["a win", "Games right after a win", (r) => r.session_pos > 1 && r.losses_before === 0],
      ["a loss", "Games right after a loss", (r) => r.session_pos > 1 && r.losses_before === 1],
      ["2+ losses", "Games after two losses in a row", (r) => r.session_pos > 1 && r.losses_before >= 2]]),
    split("Game length", null, LENGTHS.map(([a, b, l]) => [l, `Games of ${l}`, (r) => (r.duration_s ?? 0) / 60 >= a && (r.duration_s ?? 0) / 60 < b])),
    split("Time of day", "This computer's clock.", HOURS.map(([a, b, l, hrs]) => [`${l[0].toUpperCase()}${l.slice(1)}`, `Games in the ${l} (${hrs})`, (r) => hour(r) >= a && hour(r) < b])),
    split("Day of the week", null, [
      ["Weekdays", "Games on weekdays", (r) => day(r) >= 1 && day(r) <= 5],
      ["Weekends", "Games on weekends", (r) => day(r) === 0 || day(r) === 6]]),
    split("Side", null, [0, 1].map((tm) => [TEAM_NAMES[tm], `Games on the ${TEAM_NAMES[tm]} side`, (r) => r.team === tm])),
  ];
}

export function worthKnowing(o) {
  const t = o.totals;
  if (!t || t.games < 8) return null;
  const groups = situations(o.games);
  const swing = (r) => r.rate - t.win_rate;
  const stands = (r) => r.n >= 5 && Math.abs(swing(r)) >= 0.15;
  const score = (r) => Math.abs(swing(r)) * Math.sqrt(r.n);
  const picks = groups.flatMap((g) => g.rows.filter(stands)).sort((a, b) => score(b) - score(a));
  const sentence = (r) => `${r.say}: ${r.wins} of ${r.n} won (${pct(r.rate)})`;
  const headline = picks.length
    ? [h("b", {}, `${sentence(picks[0])}, against ${pct(t.win_rate)} across these games.`), picks[1] ? ` Also: ${sentence(picks[1]).replace(/^./, (c) => c.toLowerCase())}.` : ""]
    : [`Your win rate stays close to ${pct(t.win_rate)} in every situation below. Rows need 5 games before they count as a real difference.`];

  const row = (r) => {
    const d = swing(r);
    const cls = Math.abs(d) < 0.05 ? "even" : d > 0 ? "high" : "low";
    return h("div", { class: `ov-split ${cls}${stands(r) ? " stands" : ""}${r.n < 3 ? " few" : ""}`, tabindex: 0,
      "data-tip": `${r.say}: ${r.wins} of ${r.n} won (${pct(r.rate)}).${r.ci ? ` With ${r.n} games the real rate is likely ${Math.round(r.ci[0] * 100)}–${Math.round(r.ci[1] * 100)}%.` : ""}` },
      h("span", { class: "lbl" }, r.label),
      h("span", { class: "track", "aria-hidden": "true" },
        r.ci ? h("i", { class: "ci", style: { left: `${r.ci[0] * 100}%`, width: `${(r.ci[1] - r.ci[0]) * 100}%` } }) : null,
        h("i", { class: "fill", style: { width: `${Math.max(r.rate * 100, 1)}%` } }),
        h("i", { class: "avg", style: { left: `${t.win_rate * 100}%` } })),
      h("span", { class: "n" }, h("b", {}, pct(r.rate)), ` ${r.wins}/${r.n}`));
  };

  return h("section", { class: "section ov-section" },
    h("h2", {}, "Where your results change"),
    h("p", { class: "lede" }, ...headline),
    h("div", { class: "ov-legend", "aria-hidden": "true" },
      h("span", {}, h("i", { class: "sw high" }), "above your usual win rate"),
      h("span", {}, h("i", { class: "sw low" }), "below it"),
      h("span", {}, h("i", { class: "tick" }), `your usual ${pct(t.win_rate)}`),
      h("span", {}, h("i", { class: "band" }), "where the real rate could be"),
      h("span", {}, "faded: under 3 games")),
    h("div", { class: "ov-groups" }, groups.filter((g) => g.rows.length).map((g) =>
      h("div", { class: "ov-group" },
        h("h3", {}, g.title),
        g.rows.map(row),
        g.note ? h("p", { class: "note-line" }, g.note) : null))));
}

// ------------------------------------------------------------------ heroes (all heroes view)
export function heroPoolNote(o) {
  const pool = o.hero_pool ?? [];
  const total = pool.reduce((a, p) => a + p.games, 0);
  if (pool.length < 2 || !total) return null;
  const top3 = pool.slice(0, 3).reduce((a, p) => a + p.games, 0) / total;
  return `${pool.length} heroes in ${total} games; your three most played make up ${pct(top3)}. Coaching guides suggest two or three heroes, and 15–20 games on one before judging it by win rate.`;
}

const skillClass = (v) => (v < 0.4 ? "low2" : v < 0.47 ? "low" : v <= 0.53 ? "even" : v <= 0.6 ? "high" : "high2");

function profileStrip(prof) {
  if (!prof) return h("span", { class: "muted small", "data-tip": "Needs 3 reviewed games on this hero in the window" }, "–");
  const avg = prof.skills.reduce((a, s) => a + s.score, 0) / prof.skills.length;
  return h("span", { class: "ov-strip", "data-tip": prof.skills.map((s) => `${s.label}: better than ${pc(s.score)} of games at your level`).join("\n") },
    h("span", { class: "cells" }, prof.skills.map((s) => h("i", { class: skillClass(s.score) }))),
    h("b", {}, pc(avg)));
}

export function heroPool(meta, o, heroHref, profiles = null) {
  const pool = o.hero_pool ?? [];
  if (pool.length < 2) return null;
  const max = Math.max(...pool.map((p) => p.games));
  const withProf = profiles && Object.keys(profiles).length;
  return h("section", { class: "section ov-section" },
    h("h2", {}, "Your heroes"),
    h("p", { class: "lede" }, heroPoolNote(o)),
    h("div", { class: "table-scroll ov-panel" },
      h("table", { class: "ov-table" },
        h("thead", {}, h("tr", {}, ["Hero", "Games", "Won", withProf ? "Against your level" : null, "K / D / A", "Souls per min", "Last played"].filter(Boolean)
          .map((c, i) => h("th", { class: i ? "num" : null, "data-tip": c === "Against your level" ? "The seven skills from above, on this hero; the number: on average better than this share of games at your level" : null }, c)))),
        h("tbody", {}, pool.map((p) => h("tr", {},
          h("td", {}, h("a", { class: "ov-hero", href: heroHref(p.hero_id) }, heroIcon(meta, p.hero_id, { small: true }), heroName(meta, p.hero_id))),
          h("td", { class: "num" }, h("span", { class: "ov-games" }, h("i", { style: { width: `${(p.games / max) * 100}%` } }), p.games)),
          h("td", { class: "num" }, p.games >= 3 ? pct(p.win_rate) : h("span", { class: "muted", "data-tip": "Fewer than 3 games" }, pct(p.win_rate))),
          withProf ? h("td", { class: "num" }, profileStrip(profiles[String(p.hero_id)])) : null,
          h("td", { class: "num" }, `${p.kills.toFixed(1)} / ${p.deaths.toFixed(1)} / ${p.assists.toFixed(1)}`),
          h("td", { class: "num" }, Math.round(p.souls_per_min).toLocaleString()),
          h("td", { class: "num muted" }, shortDate(p.last_played))))))));
}

// ------------------------------------------------------------------ skill profile vs your level
export function skillProfile(p) {
  const pr = p.profile;
  if (!pr || !pr.skills.length) return null;
  const vs = pr.basis === "level" ? "players at your level" : "top players";
  const sorted = [...pr.skills].sort((a, b) => a.score - b.score);
  const weak = sorted[0], strong = sorted.at(-1);
  const trendText = (t) => (t == null ? null : t >= 0.06 ? "better lately" : t <= -0.06 ? "worse lately" : null);
  const row = (sk) => {
    const left = Math.min(sk.score, 0.5) * 100, width = Math.abs(sk.score - 0.5) * 100;
    const tr = trendText(sk.trend);
    return h("details", { class: `ov-skill ${sk.score < 0.45 ? "low" : sk.score > 0.55 ? "high" : "even"}` },
      h("summary", {},
        h("span", { class: "name" }, sk.label),
        h("span", { class: "axis", "aria-hidden": "true" }, h("i", { class: "bar", style: { left: `${left}%`, width: `${Math.max(width, 0.6)}%` } }), h("i", { class: "mid" })),
        h("span", { class: "score", "data-tip": `Your typical game here is better than ${pc(sk.score)} of games by ${vs}` }, h("small", {}, "better than"), h("b", {}, pc(sk.score))),
        h("span", { class: `trend${tr ? (tr.startsWith("better") ? " up" : " down") : ""}` }, tr ? h("i", { "aria-hidden": "true" }) : null, tr ?? "")),
      h("ul", {}, sk.measures.map((m) => h("li", {},
        h("span", {}, m.label),
        h("b", {}, fmtValue(m.you, m.unit)),
        h("span", { class: "muted" }, m.level != null ? `your level ${fmtValue(m.level, m.unit)}` : `top ${fmtValue(m.top, m.unit)}`),
        h("span", { class: "pct" }, `better than ${pc(m.score)}`)))));
  };
  return h("section", { class: "section ov-section" },
    h("h2", {}, `Your game against ${vs}`),
    h("p", { class: "lede" }, `How your typical game compares with games of ${vs} on the same heroes: 50% means exactly like them, higher is better. `,
      weak.score < 0.45 ? h("b", {}, `Weakest: ${weak.label.toLowerCase()} (better than ${pc(weak.score)} of their games).`) : null, " ",
      strong.score > 0.55 ? `Strongest: ${strong.label.toLowerCase()} (better than ${pc(strong.score)}).` : ""),
    h("div", { class: "ov-skills ov-panel" },
      h("div", { class: "ov-skill-head", "aria-hidden": "true" }, h("span", {}), h("span", { class: "axis-labels" }, h("span", {}, "worse"), h("span", {}, vs), h("span", {}, "better")), h("span", {}), h("span", {})),
      pr.skills.map(row),
      h("p", { class: "note-line" }, "Open a skill to see the measures behind it.")));
}

// ------------------------------------------------------------------ deaths
const PHASE_COLORS = [["before 10:00", "#e8c547"], ["10:00–20:00", "#e58a00"], ["after 20:00", "#d0674c"]];  // sequential, light to dark
let minimap = null;
const loadMinimap = () => (minimap ??= new Promise((resolve) => {
  const img = new Image();
  img.onload = () => resolve(img);
  img.onerror = () => resolve(null);
  img.src = "/assets/minimap.png";
}));

function deathMap(meta, points) {
  const radius = meta.map?.radius;
  if (!radius || !points?.length) return null;
  const canvas = h("canvas", { role: "img", "aria-label": `${points.length} deaths on the map, your base at the bottom` });
  requestAnimationFrame(async () => {
    const img = await loadMinimap();
    const dpr = window.devicePixelRatio || 1;
    const size = Math.round((canvas.clientWidth || 360) * dpr);
    canvas.width = canvas.height = size;
    const ctx = canvas.getContext("2d");
    if (img) {  // the minimap is a black silhouette: tint the streets like the replay does
      const layer = document.createElement("canvas");
      layer.width = layer.height = size;
      const l = layer.getContext("2d");
      l.drawImage(img, 0, 0, size, size);
      l.globalCompositeOperation = "source-in";
      l.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--street").trim() || "#3a3733";
      l.fillRect(0, 0, size, size);
      ctx.drawImage(layer, 0, 0);
    }
    const r = 3.6 * dpr;
    for (const d of points) {
      const px = ((d.x + radius) / (2 * radius)) * size, py = ((radius - d.y) / (2 * radius)) * size;
      ctx.beginPath();
      ctx.arc(px, py, r, 0, Math.PI * 2);
      ctx.fillStyle = PHASE_COLORS[d.t < 600 ? 0 : d.t < 1200 ? 1 : 2][1];
      ctx.globalAlpha = 0.85;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.lineWidth = 1.5 * dpr;
      ctx.strokeStyle = "#1a1a1a";
      ctx.stroke();
    }
  });
  return h("figure", { class: "ov-map" },
    canvas,
    h("figcaption", {},
      h("span", { class: "ov-legend" }, PHASE_COLORS.map(([l, c]) => h("span", {}, h("i", { class: "dot", style: { background: c } }), l))),
      h("span", { class: "note-line" }, `${points.length} deaths in the reviewed games, turned so your base is always at the bottom.`)));
}

export function deathsBlock(p, meta = null) {
  const by = Object.fromEntries((p.metrics ?? []).map((m) => [m.key, m]));
  const d = p.deaths ?? {};
  const plates = [
    ["deaths_0_10", "deaths before 10:00", "per game, while the lane decides your early souls"],
    ["deaths_10_20", "deaths 10:00–20:00", "per game, the stretch guides call the easiest to clean up"],
    ["time_dead_share", "of the game spent dead", "respawns grow from about 8 s to 85 s"],
    ["unspent_at_death", "souls unspent when you die", "souls you could have turned into items first"],
  ].filter(([k]) => by[k]);
  if (!plates.length) return null;
  const plate = ([k, label, why]) => {
    const m = by[k];
    const lvl = m.peer_benchmark ?? m.benchmark;
    const cls = lvl == null ? "even" : m.typical_value > lvl * 1.05 ? "low" : m.typical_value < lvl * 0.95 ? "high" : "even";
    const verdict = { low: "more than", high: "fewer than", even: "like" }[cls];
    return h("div", { class: `ov-plate ${cls}` },
      h("b", {}, fmtValue(m.typical_value, m.unit)),
      h("span", { class: "lbl" }, label),
      h("span", { class: "ov-cmp" }, h("i", { "aria-hidden": "true" }), `${verdict} ${m.peer_benchmark != null ? "your level" : "top players"} (${fmtValue(lvl, m.unit)})`),
      h("span", { class: "why" }, why));
  };
  return h("section", { class: "section ov-section" },
    h("h2", {}, "How you die"),
    h("p", { class: "lede" }, h("b", {}, `${d.per_game?.toFixed(1) ?? "–"} deaths per game. `),
      `${pct(d.alone_share)} with no teammate nearby, ${pct(d.outnumbered_share)} outnumbered, ${pct(d.enemy_half_share)} in the enemy half. Coaching guides put deaths first: they're the quickest thing to cut.`),
    h("div", { class: "ov-death-grid" },
      h("div", { class: `ov-plates n${plates.length} two` }, plates.map(plate)),
      meta ? deathMap(meta, p.death_map) : null));
}

// ------------------------------------------------------------------ from the reviewed games
export function winLoss(p) {
  const wl = p.wins_vs_losses;
  if (!wl || !wl.wins || !wl.losses || !wl.rows.length) return null;
  const val = (r, side) => (r.key.endsWith("per_min") && r.unit === "souls" ? Math.round(r[side]).toLocaleString() : fmtValue(r[side], r.unit));
  const tile = (r) => {
    const max = Math.max(Math.abs(r.wins), Math.abs(r.losses)) || 1;
    return h("article", { class: "ov-find" },
      h("h3", {}, r.label),
      h("div", { class: "ov-vs" },
        ["wins", "losses"].map((side) => h("div", { class: side },
          h("b", {}, val(r, side)), h("span", {}, `in ${side}`),
          h("i", { "aria-hidden": "true", style: { width: `${(Math.abs(r[side]) / max) * 100}%` } })))));
  };
  return h("section", { class: "section ov-section" },
    h("h2", {}, "What changes when you win"),
    h("p", { class: "lede" }, `Typical values in your ${wl.wins} wins and ${wl.losses} losses, for the measures that differ the most. With this few games it's a hint, and some of it is the result talking: you earn more when you're ahead.`),
    h("div", { class: `ov-finds n${Math.min(wl.rows.length, 3)}` }, wl.rows.slice(0, 3).map(tile)));
}

export function matchups(meta, p) {
  const m = p.matchups;
  if (!m) return null;
  const l = m.lanes;
  const row = (hid, note, value, cls = "") => h("li", {},
    heroIcon(meta, hid, { small: true }), h("span", { class: "nm" }, heroName(meta, hid)), h("span", { class: "ov-note" }, note),
    h("b", { class: cls }, cls ? h("i", { "aria-hidden": "true" }) : null, value));
  const signed = (v) => `${v >= 0 ? "+" : "−"}${fmtValue(Math.abs(v), "souls")}`;
  const lanes = l ? h("div", { class: "ov-col" },
    h("h3", {}, "Your lanes"),
    h("p", { class: "ov-lead" }, h("b", {}, `${l.won} of ${l.games}`), ` won, typical ${signed(l.median_diff)} souls at 10:00`),
    l.judged ? h("p", { class: "ov-lead ov-exp" }, h("b", {}, `${l.beat_expected} of ${l.judged}`),
      " better than the matchup usually goes in high-level games",
      l.median_vs_expected != null ? `, typically ${signed(l.median_vs_expected)} against it` : "") : null,
    h("ul", { class: "ov-rows" }, l.opponents.filter((o) => o.games >= 2).slice(0, 5).map((o) => {
      const vsExp = o.expected != null ? o.median_diff - o.expected : null;
      return h("li", { "data-tip": o.expected != null ? `Against ${heroName(meta, o.hero_id)} your hero usually ends lane at ${signed(o.expected)}; you were ${signed(o.median_diff)}.` : null },
        heroIcon(meta, o.hero_id, { small: true }), h("span", { class: "nm" }, heroName(meta, o.hero_id)),
        h("span", { class: "ov-note" }, o.expected != null ? `usually ${signed(o.expected)}` : `won ${o.won} of ${o.games}`),
        h("b", { class: vsExp == null ? "" : vsExp >= 0 ? "high" : "low" }, vsExp != null ? h("i", { "aria-hidden": "true" }) : null, signed(o.median_diff)));
    })),
    l.judged ? h("p", { class: "note-line" }, "Your result, and in grey how that matchup usually ends at 10:00. The dot: better or worse than usual.") : null) : null;
  const killers = [...(m.killers ?? [])].sort((a, b) => b.deaths_to - a.deaths_to).slice(0, 5);
  const kill = killers.length ? h("div", { class: "ov-col" },
    h("h3", {}, "Who kills you most"),
    h("p", { class: "ov-lead" }, `Deaths across ${m.games} reviewed games`),
    h("ul", { class: "ov-rows" }, killers.map((e) => row(e.hero_id, `${e.games} ${e.games === 1 ? "game" : "games"}`, `${e.deaths_to}`)))) : null;
  const tough = (m.enemies ?? []).filter((e) => e.games >= 3).sort((a, b) => a.win_rate - b.win_rate).slice(0, 5);
  const hard = tough.length ? h("div", { class: "ov-col" },
    h("h3", {}, "Hardest to beat"),
    h("p", { class: "ov-lead" }, "Enemy heroes met 3 times or more"),
    h("ul", { class: "ov-rows" }, tough.map((e) => row(e.hero_id, `${e.wins} of ${e.games} won`, pct(e.win_rate), e.win_rate < 0.5 ? "low" : "high")))) : null;
  const cols = [lanes, kill, hard].filter(Boolean);
  if (!cols.length) return null;
  return h("section", { class: "section ov-section" }, h("h2", {}, "Lanes and enemies"), h("div", { class: `ov-matchups n${cols.length}` }, cols));
}

// ------------------------------------------------------------------ items you keep skipping
export function skippedItems(meta, p) {
  const items = (p.skipped_items ?? []).slice(0, 6);
  if (!items.length && !p.spirit_damage_no_resist_games) return null;
  return h("section", { class: "section ov-section" },
    h("h2", {}, "Items you keep skipping"),
    h("p", { class: "lede" }, "Core items that most top players on the same hero and playstyle buy, missing from most of your games. Hover one for what it does."),
    items.length ? h("ul", { class: "ov-items" }, items.map((s) => {
      const it = meta.items?.[s.item_id];
      return h("li", { tabindex: 0, "data-item": s.item_id, "data-tip": s.name },
        h("span", { class: `ic slot-${it?.slot ?? "weapon"}` }, it?.icon ? h("img", { src: it.icon, alt: "" }) : null),
        h("span", { class: "txt" }, h("b", {}, s.name), h("small", {}, `${s.hero}${it?.cost ? `, ${it.cost.toLocaleString()} souls` : ""}`)),
        h("span", { class: "of" }, h("b", {}, s.games), ` of ${s.of} games`),
        h("span", { class: "meter", "aria-hidden": "true" }, h("i", { style: { width: `${(s.games / s.of) * 100}%` } })));
    })) : null,
    p.spirit_damage_no_resist_games ? h("p", { class: "ov-callout" },
      `In ${p.spirit_damage_no_resist_games} games most of the damage you took was spirit damage and you bought no spirit resist.`) : null);
}


// ------------------------------------------------------------------ your winning numbers
function stripPlot(points, { threshold = null, goodLow = false, unit, marks = [], width = 340 }) {
  const vals = points.map((d) => d.value).concat(threshold != null ? [threshold] : [], marks.map((m) => m.value).filter((v) => v != null));
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.06 || Math.abs(hi) * 0.1 || 1;
  lo -= pad; hi += pad;
  const f = (v) => (v - lo) / (hi - lo);
  const x = (v) => `${f(v) * 100}%`;
  // beeswarm: a dot that would overlap one already placed moves to the next free row, alternating above and below
  const DOT = 13, gap = DOT / width, order = [0, -1, 1, -2, 2, -3, 3, -4, 4];
  const last = new Map();
  const placed = [...points].sort((a, b) => a.value - b.value).map((d) => {
    const fx = f(d.value);
    const row = order.find((r) => !last.has(r) || fx - last.get(r) >= gap) ?? order[order.length - 1];
    last.set(row, fx);
    return { ...d, row };
  });
  const rows = Math.max(0, ...placed.map((d) => Math.abs(d.row)));
  const mid = 20 + rows * DOT, height = mid * 2 + 4;
  // labels under the axis: a second label close to the first drops a line
  const ms = marks.filter((m) => m.value != null).sort((a, b) => a.value - b.value);
  ms.forEach((m, i) => { m.line = i && Math.abs(f(m.value) - f(ms[i - 1].value)) < 90 / width && !ms[i - 1].line ? 1 : 0; });
  return h("div", { class: "ov-plot", "aria-hidden": "true", style: { height: `${height + 18 * (ms.some((m) => m.line) ? 2 : ms.length ? 1 : 0)}px` } },
    threshold != null ? h("i", { class: "zone", style: { top: `${mid - 14 - rows * DOT}px`, height: `${28 + 2 * rows * DOT}px`, ...(goodLow ? { left: 0, width: x(threshold) } : { left: x(threshold), right: 0 }) } }) : null,
    h("i", { class: "axis", style: { top: `${mid - 1}px` } }),
    placed.map((d) => h("i", { class: `pt${d.won ? " won" : ""}`, style: { left: x(d.value), top: `${mid - 6 + d.row * DOT}px` }, "data-tip": `${fmtValue(d.value, unit)}, ${d.won ? "won" : "lost"}` })),
    threshold != null ? h("i", { class: "cut", style: { left: x(threshold), top: `${mid - 18 - rows * DOT}px`, height: `${36 + 2 * rows * DOT}px` } }) : null,
    ms.map((m) => h("span", { class: `mk ${m.cls ?? ""}`, style: { left: x(m.value), top: `${height - 2 + m.line * 16}px`, "--stem": `${height - mid + m.line * 16 - 4}px` } }, m.label)));
}

export function winningNumbers(p) {
  const ts = p.thresholds ?? [];
  if (!ts.length) return null;
  const rule = (t) => `${t.label}: ${t.unit === "time" ? (t.lower_is_better ? `by ${fmtValue(t.threshold, t.unit)}` : `${fmtValue(t.threshold, t.unit)} or later`)
    : t.unit === "count" ? `${fmtValue(t.threshold, t.unit)} or ${t.lower_is_better ? "fewer" : "more"}` : `${fmtValue(t.threshold, t.unit)} or ${t.lower_is_better ? "less" : "more"}`}`;
  const tile = (t) => h("article", { class: "ov-find ov-rule" },
    h("h3", {}, rule(t)),
    h("div", { class: "ov-rule-nums" },
      h("div", {}, h("b", {}, `${t.good_wins} of ${t.good_games}`), h("span", {}, "won when you hit it")),
      h("div", { class: "off" }, h("b", {}, `${t.bad_wins} of ${t.bad_games}`), h("span", {}, "when you didn't"))),
    stripPlot(t.points, { threshold: t.threshold, goodLow: t.lower_is_better, unit: t.unit,
      marks: t.level != null ? [{ value: t.level, label: "your level", cls: "lvl" }] : [] }),
    h("p", { class: "note-line" }, "Each dot is a game: filled won, hollow lost. The shaded side is the target."));
  return h("section", { class: "section ov-section" },
    h("h2", {}, "Your winning numbers"),
    h("p", { class: "lede" }, "The value that best splits your own wins from your losses, per measure. Early, controllable numbers make the best targets; souls and time dead also follow from being ahead."),
    h("div", { class: `ov-finds n${Math.min(ts.length, 3)}` }, ts.map(tile)));
}

// ------------------------------------------------------------------ sessions
export function sessionsBlock(o) {
  const s = o.sessions;
  if (!s) return null;
  const tl = s.two_losses;
  const bar = (r) => h("div", { class: `ov-split ${Math.abs(r.win_rate - s.overall_win_rate) < 0.05 ? "even" : r.win_rate > s.overall_win_rate ? "high" : "low"}${r.games < 3 ? " few" : ""}`, tabindex: 0,
    "data-tip": `Games in sessions of ${r.label}: ${r.wins} of ${r.games} won` },
    h("span", { class: "lbl" }, r.label),
    h("span", { class: "track", "aria-hidden": "true" },
      r.win_rate_ci ? h("i", { class: "ci", style: { left: `${r.win_rate_ci[0] * 100}%`, width: `${(r.win_rate_ci[1] - r.win_rate_ci[0]) * 100}%` } }) : null,
      h("i", { class: "fill", style: { width: `${Math.max(r.win_rate * 100, 1)}%` } }),
      h("i", { class: "avg", style: { left: `${s.overall_win_rate * 100}%` } })),
    h("span", { class: "n" }, h("b", {}, pct(r.win_rate)), ` ${r.wins}/${r.games}`));
  const after = tl.games_after ? tl.wins_after / tl.games_after : null;
  return h("section", { class: "section ov-section" },
    h("h2", {}, "Your sessions"),
    h("p", { class: "lede" }, `Games less than an hour apart, on any hero, over the same stretch of time. Coaching guides suggest stopping after two losses in a row; here is what happened when you didn't.`),
    h("div", { class: "ov-session-grid" },
      h("div", { class: "ov-plate even" }, h("b", {}, s.sessions), h("span", { class: "lbl" }, `sessions, ${s.games} games`),
        h("span", { class: "ov-cmp" }, `usually ${s.median_size} games in a row, longest ${s.max_size}`)),
      h("div", { class: `ov-plate ${after == null ? "even" : after < s.overall_win_rate - 0.05 ? "low" : after > s.overall_win_rate + 0.05 ? "high" : "even"}` },
        h("b", {}, after != null ? pct(after) : "–"), h("span", { class: "lbl" }, "won after two losses in a row"),
        h("span", { class: "ov-cmp" }, h("i", { "aria-hidden": "true" }),
          tl.sessions ? `kept playing in ${tl.played_on} of ${tl.sessions} sessions: ${tl.wins_after} of ${tl.games_after} games won, against ${pct(s.overall_win_rate)} overall` : "never lost two in a row in a session")),
      h("div", { class: "ov-group" }, h("h3", {}, "Win rate by session length"), s.by_size.map(bar))));
}

// ------------------------------------------------------------------ how steady your games are
const STEADY = [["souls_per_min", "Souls per minute"], ["nw_10", "Souls at 10:00"], ["hero_damage_per_min", "Hero damage per minute"], ["last_hit_rate_10", "Last hits by 10:00"]];

export function steadiness(p) {
  const by = Object.fromEntries((p.metrics ?? []).map((m) => [m.key, m]));
  const won = Object.fromEntries((p.recent ?? []).map((r) => [r.match_id, r.won]));
  const rows = STEADY.filter(([k]) => by[k] && by[k].per_game.length >= 6).map(([k, label]) => {
    const m = by[k];
    const pts = m.per_game.filter((g) => g.value != null).map((g) => ({ value: g.value, won: !!won[g.match_id] }));
    const vals = pts.map((d) => d.value).sort((a, b) => a - b);
    const q = (f) => vals[Math.min(vals.length - 1, Math.max(0, Math.round(f * (vals.length - 1))))];
    const med = q(0.5), near = vals.filter((v) => Math.abs(v - med) <= Math.abs(med) * 0.15).length / vals.length;
    return h("div", { class: "ov-steady" },
      h("div", { class: "head" }, h("h3", {}, label),
        h("span", {}, `middle half ${fmtValue(q(0.25), m.unit)} to ${fmtValue(q(0.75), m.unit)}; `, h("b", {}, pct(near)), " of games within 15% of your usual")),
      stripPlot(pts, { unit: m.unit, width: 1100, marks: [{ value: med, label: "you usually", cls: "you" }, { value: m.peer_benchmark, label: "your level", cls: "lvl" }] }));
  });
  if (!rows.length) return null;
  return h("section", { class: "section ov-section" },
    h("h2", {}, "How steady your games are"),
    h("p", { class: "lede" }, "Every reviewed game on one line per measure. A tight cluster is a steady player; a wide spread means some games go very differently, which is worth a look in the replays."),
    h("div", { class: "ov-panel ov-steadies" }, rows));
}

// ------------------------------------------------------------------ personal bests
export function personalBests(meta, o, account) {
  const bs = o.bests ?? [];
  if (!bs.length) return null;
  const val = (b) => (b.unit === "souls" ? Math.round(b.value).toLocaleString() : b.unit === "ratio" ? b.value.toFixed(1) : b.unit === "rate" ? b.value.toFixed(1) : String(Math.round(b.value)));
  return h("section", { class: "section ov-section" },
    h("h2", {}, "Personal bests"),
    h("p", { class: "lede" }, "Your best single games in this window. Open one to see what went right."),
    h("div", { class: "ov-bests" }, bs.map((b) => h("a", { class: "ov-best", href: `#/review/${b.match_id}/${account}` },
      h("img", { src: meta.heroes[b.hero_id]?.icon ?? "", alt: "", loading: "lazy" }),
      h("span", { class: "lbl" }, b.label),
      h("b", {}, val(b)),
      h("span", { class: "meta" }, h("i", { class: `key${b.won ? " won" : ""}`, "aria-hidden": "true" }),
        `${heroName(meta, b.hero_id)}, ${b.kda}, ${shortDate(b.start_time)}`)))));
}

// Which losses to open first (story.py study_queue): the ones where your own play mattered most, and the
// ones that weren't on you (1st or 2nd on your team by grade), which a replay won't teach you much from.
export function studyBlock(meta, s, account) {
  if (!s?.study?.length) return null;
  const skip = s.not_on_you ?? [];
  const date = (t) => new Date(String(t).replace(" ", "T")).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  return h("section", { class: "section ov-section st-study" },
    h("h2", {}, "Losses worth a replay"),
    h("p", { class: "lede" }, `Of your ${s.losses} reviewed losses here, these are the ones where your own play mattered most: low on your team, a lost lane, a clear mistake. `,
      skip.length ? h("b", {}, `${skip.length} you can skip: you were 1st or 2nd on your team.`) : null),
    h("ol", { class: "st-list" }, s.study.map((x) => h("li", {},
      h("a", { class: "st-row", href: `#/review/${x.match_id}/${account}`, style: heroVars(meta, x.hero_id) },
        heroIcon(meta, x.hero_id),
        x.letter ? gradeBadge(x.letter, { size: "md" }) : h("span"),
        h("span", { class: "st-what" },
          h("b", {}, x.verdict ?? `${heroName(meta, x.hero_id)}, ${x.why}`),
          h("small", {}, `${heroName(meta, x.hero_id)} · ${date(x.start_time)} · ${x.why}`),
          x.finding ? h("small", { class: "st-look" }, `Look for: ${x.finding.title.charAt(0).toLowerCase()}${x.finding.title.slice(1)} (${x.finding.area.toLowerCase()})`) : null),
        h("span", { class: "chip" }, "Review"))))),
    skip.length ? h("p", { class: "small muted", style: { marginTop: "0.8rem" } }, "Not on you: ",
      skip.map((x, i) => [i ? ", " : "", h("a", { href: `#/review/${x.match_id}/${account}` }, `${heroName(meta, x.hero_id)} ${date(x.start_time)} (${x.letter}, ${["", "1st", "2nd"][x.team_place]} on your team)`)])) : null,
    s.more ? h("p", { class: "small muted" }, `${s.more} more losses rank lower; every game is in the Games tab.`) : null);
}

// Rank journey (overview.py rank_journey): only for accounts with ranked games in the window. A header
// with the rank you're at now (its emblem) and where the window started, the net change in points with
// the record and the average per win and per loss, then one bar per ranked game with its points written
// on it, the hero under it, and a marker wherever the rank shown changed.
export function rankJourney(meta, r, account) {
  if (!r?.games?.length) return null;
  const rankOf = (badge) => {
    if (!badge) return null;
    const tier = Math.floor(badge / 10), sub = badge % 10;
    const t = (meta.ranks ?? []).find((x) => x.tier === tier);
    return { name: `${t?.name ?? `Tier ${tier}`} ${sub}`, image: t?.subranks?.[sub - 1] ?? t?.image, value: tier * 6 + sub };
  };
  const signed = (v) => `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(Math.round(v)).toLocaleString()}`;
  const date = (t) => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const now = rankOf(r.badge_end), start = rankOf(r.badge_start);
  const moved = now && start ? Math.sign(now.value - start.value) : 0;
  const tile = (label, value, cls = "") => h("div", { class: `rj-tile ${cls}` }, h("small", {}, label), h("b", {}, value));
  const notes = [
    r.calibration ? `${r.calibration} calibration game${r.calibration === 1 ? "" : "s"}` : null,
    r.shield ? `demotion shield used ${r.shield} time${r.shield === 1 ? "" : "s"}` : null,
    r.left ? `${r.left} game${r.left === 1 ? "" : "s"} you left` : null,
  ].filter(Boolean);
  const head = h("div", { class: "rj-head" },
    now ? h("div", { class: "rj-now" },
      now.image ? h("img", { src: now.image, alt: "" }) : null,
      h("div", {}, h("small", {}, "Rank now"), h("b", {}, now.name),
        h("span", { class: `rj-from${moved > 0 ? " up" : moved < 0 ? " down" : ""}` },
          !start || moved === 0 ? `Same as ${r.games.length} ranked games ago` : `${moved > 0 ? "Up" : "Down"} from ${start.name} (${date(r.games[0].start_time)})`))) : null,
    h("div", { class: "rj-tiles" },
      tile("Rank points", signed(r.net), r.net > 0 ? "up" : r.net < 0 ? "down" : ""),
      tile("Record", `${r.wins}–${r.losses}`),
      r.per_win != null ? tile("Per win", signed(r.per_win), "up") : null,
      r.per_loss != null ? tile("Per loss", signed(r.per_loss), "down") : null));
  const chart = h("div", { class: "rj-chart" });
  loadPlot().then((Plot) => {
    const rows = r.games.map((g, i) => ({ ...g, i, rank: rankOf(g.badge), prev: rankOf(r.games[i - 1]?.badge) }));
    const max = Math.max(...rows.map((g) => Math.abs(g.delta)), 100);
    const lim = Math.ceil((max * 1.3) / 100) * 100;
    const changes = rows.filter((g) => g.i > 0 && g.rank && g.prev && g.rank.value !== g.prev.value);
    const win = cssVar("--good"), loss = cssVar("--stamp");
    const width = Math.max(320, chart.clientWidth || 700);
    const n = rows.length, half = 0.36;  // bars are 0.72 of a slot wide
    const plot = Plot.plot({
      width, height: 260, marginLeft: 56, marginRight: 12, marginBottom: 40, marginTop: changes.length ? 28 : 14, style: plotStyle(),
      x: { domain: [-0.6, n - 0.4], axis: null },
      y: { domain: [-lim, lim], label: "Rank points", tickFormat: (v) => signed(v), ticks: 5, grid: true },
      marks: [
        Plot.ruleY([0], { stroke: cssVar("--bone-3") }),
        Plot.rectY(rows, { x1: (g) => g.i - half, x2: (g) => g.i + half, y1: 0, y2: "delta", fill: (g) => (g.won ? win : loss), rx: 2 }),
        // dy has to be a constant in Plot: labels above the gains, below the losses
        ...[[(g) => g.delta >= 0, -9], [(g) => g.delta < 0, 10]].map(([keep, dy]) =>
          Plot.text(rows.filter(keep), { x: "i", y: "delta", text: (g) => signed(g.delta), dy, fill: cssVar("--bone"), fontSize: 12, fontWeight: 600 })),
        ...[[(g) => g.delta >= 0, 10], [(g) => g.delta < 0, -10]].map(([keep, dy]) =>
          Plot.text(rows.filter((g) => keep(g) && (g.calibration || g.shield || g.left)), { x: "i", y: 0, dy, fill: cssVar("--bone-2"), fontSize: 10,
            text: (g) => [g.calibration ? "C" : "", g.shield ? "D" : "", g.left ? "Y" : ""].join("") })),
        Plot.image(rows.filter((g) => meta.heroes[g.hero_id]?.icon), { x: "i", y: -lim, dy: 22, width: Math.max(14, Math.min(26, (width - 68) / n - 8)),
          src: (g) => meta.heroes[g.hero_id].icon }),
        Plot.ruleX(changes, { x: (g) => g.i - 0.5, stroke: cssVar("--gold"), strokeDasharray: "3 3" }),
        Plot.text(changes, { x: (g) => g.i - 0.5, y: lim, dy: -16, fill: (g) => (g.rank.value > g.prev.value ? win : loss), fontSize: 11, fontWeight: 600,
          text: (g) => `${g.rank.value > g.prev.value ? "▲" : "▼"} ${g.rank.name}` }),
        Plot.tip(rows, Plot.pointerX({ x: "i", y: "delta", title: (g) => `${date(g.start_time)}, ${heroName(meta, g.hero_id)}: ${g.won ? "won" : "lost"}, ${signed(g.delta)} points` +
          `\nRunning total ${signed(g.points)}${g.rank ? `\nRank shown: ${g.rank.name}` : ""}` }))],
    });
    plot.setAttribute("aria-label", "Rank points won or lost in each ranked game, oldest first");
    // a click on a bar opens that game's review
    plot.querySelectorAll("[aria-label='rect'] rect").forEach((rect, k) => {
      rect.style.cursor = "pointer";
      rect.addEventListener("click", () => { location.hash = `#/review/${rows[k].match_id}/${account}`; });
    });
    chart.replaceChildren(plot);
  });
  return h("section", { class: "section ov-section rj" },
    h("h2", {}, "Rank journey"),
    head, chart,
    h("p", { class: "small muted" }, `Your last ${r.games.length} ranked games, oldest on the left: rank points won (green) or lost (red) in each, and the hero you played. `,
      "A dashed line marks where the rank shown in your games changed. ",
      notes.length ? `${notes.join(", ").replace(/^./, (c) => c.toUpperCase())}: C calibration, D demotion shield, Y you left. ` : "",
      "Click a bar for that game's review."));
}
