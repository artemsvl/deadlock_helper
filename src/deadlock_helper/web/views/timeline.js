// Review tab "Souls & damage": net worth, souls by source, damage dealt and taken over the game,
// next to players at your level and top players on the same hero.
// Data: /api/review/<match>/<account>/timeline (timeline.py). Stat snapshots come every 3 min to
// 15:00, then every 5 min; the damage log every 3 min. So bars are stretches between samples, not minutes.
import { api, clock, cssVar, h, heroName, itemIcon, abilityIcon, loadPlot, plotStyle, souls, swatch } from "../ui.js";

// Categorical colours in fixed order (dataviz reference palette, dark steps; validated on #1a1a1a:
// adjacent CVD ΔE ≥ 10, normal-vision ΔE ≥ 21). Each entity keeps its slot whatever else is shown.
const PALETTE = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef"];
const OTHER = "#8a8578";  // folded "other", deliberately grey
const SOUL_GROUPS = [
  ["troopers", "Lane troopers"], ["jungle", "Jungle camps"], ["crates", "Crates and breakables"],
  ["objectives", "Objectives"], ["heroes", "Kills and assists"], ["other", "Denies and other"],
];
const SOUL_COLOR = Object.fromEntries(SOUL_GROUPS.map(([k], i) => [k, PALETTE[i]]));
const DMG_GROUPS = ["weapon", "a1", "a2", "a3", "a4", "items", "melee", "other"];
const DMG_COLOR = { ...Object.fromEntries(DMG_GROUPS.slice(0, 7).map((k, i) => [k, PALETTE[i]])), other: OTHER };
// benchmark lines: your level and top players (slots 1 and 4: they never sit next to each other in a stack)
const LEVEL = PALETTE[0], TOP = PALETTE[3], OPP = PALETTE[4];
let W = 900;  // set from the container before each render
const CHECKPOINTS = [600, 1200, 1800];

export function soulsPane(r, meta, matchId, accountId) {
  const lane = h("div", {});
  const box = h("div", { class: "sd" }, h("p", { class: "loading" }, "Loading souls and damage…"));
  Promise.all([api(`/api/review/${matchId}/${accountId}/lane`), loadPlot()])
    .then(([d, Plot]) => lane.replaceChildren(...[laneWindow(d, Plot, Math.max(360, Math.round(box.clientWidth - 34)))].filter(Boolean)))
    .catch(() => lane.replaceChildren());
  Promise.all([api(`/api/review/${matchId}/${accountId}/timeline`), loadPlot()])
    .then(([d, Plot]) => {
      W = Math.max(360, Math.round(box.clientWidth - 34));  // window body padding and border
      box.replaceChildren(...render(d, Plot, meta, r, matchId));
    })
    .catch((err) => box.replaceChildren(h("p", { class: "error" }, `Couldn't load the timeline: ${err.message}`)));
  return h("div", {}, lane, box);
}

// Your lane against the same matchup at your rank (lanecurve.py): your duo's lead every 3 minutes to
// 15:00, the matchup's average with its middle two-thirds of games shaded, and the broader references.
function laneWindow(d, Plot, width) {
  if (!d?.actual?.length) return null;
  const ref = d.refs?.[0];
  const v = d.verdict;
  const pts = d.actual.map(([t, x]) => ({ t: t / 60, x }));
  const refRows = (d.refs ?? []).flatMap((r, i) => r.points.map(([t, m, sd]) => ({ t: t / 60, m, lo: m - sd, hi: m + sd, i, label: r.label })));
  const ext = Math.max(2000, ...pts.map((p) => Math.abs(p.x)), ...refRows.filter((x) => x.i === 0).map((x) => Math.max(Math.abs(x.lo), Math.abs(x.hi))));
  const greys = [cssVar("--bone-2"), cssVar("--bone-3"), cssVar("--rule-strong")];
  const chart = Plot.plot({
    width, height: 230, marginLeft: 52, marginRight: 16, style: plotStyle(),
    x: { label: null, domain: [0, 15], ticks: [0, 3, 6, 9, 12, 15], tickFormat: (m) => `${m}:00` },
    y: { label: null, domain: [-ext * 1.05, ext * 1.05], grid: true, ticks: 5, tickFormat: (y) => (y === 0 ? "even" : signed(y)) },
    marks: [
      Plot.areaY(refRows.filter((x) => x.i === 0), { x: "t", y1: "lo", y2: "hi", fill: cssVar("--bone"), fillOpacity: 0.07, curve: "monotone-x" }),
      Plot.ruleY([0], { stroke: cssVar("--bone-3"), strokeOpacity: 0.6 }),
      ...(d.refs ?? []).map((r, i) => Plot.line(refRows.filter((x) => x.i === i), { x: "t", y: "m", stroke: greys[i], strokeWidth: i ? 1.2 : 2, strokeDasharray: i ? "4 4" : null, curve: "monotone-x" })),
      Plot.line([{ t: 0, x: 0 }, ...pts], { x: "t", y: "x", stroke: cssVar("--stamp"), strokeWidth: 2.6, curve: "monotone-x" }),
      Plot.dot(pts, { x: "t", y: "x", r: 3.5, fill: cssVar("--stamp") }),
      Plot.tip(pts, Plot.pointerX({ x: "t", y: "x", title: (p) => {
        const r0 = refRows.find((x) => x.i === 0 && x.t === p.t);
        return `${clock(p.t * 60)}: your lane ${signed(p.x)}${r0 ? `
this matchup usually ${signed(r0.m)}` : ""}`;
      } })),
    ],
  });
  chart.setAttribute("aria-label", "Your lane's soul lead against the usual for this matchup");
  const rankNote = d.tier != null ? "at ranks around yours" : "at every rank";
  const lede = v
    ? [h("b", {}, `${signed(v.value)} at ${clock(v.t)}. `),
      `${v.label} ${rankNote} usually end ${signed(v.mean)} by then (${v.games} games), so your lane did better than about ${Math.round(v.better_than * 100)}% of them.`,
      v.better_than < 0.25 ? " A lane this matchup usually wins or holds: worth replaying." : v.better_than > 0.75 ? " A strong lane for this matchup." : ""]
    : [`Your duo against ${d.enemies}. Too few games of this matchup ${rankNote} to compare with.`];
  return h("section", { class: "window", style: { marginBottom: "1.6rem" } },
    h("header", { class: "window-title" }, h("h2", {}, "Your lane against this matchup"), h("small", {}, `${d.you} and ${d.partner} against ${d.enemies}`)),
    h("div", { class: "window-body" },
      h("p", { class: "lede", style: { marginBottom: "0.6rem" } }, ...lede),
      h("div", { class: "chart" }, chart),
      h("div", { class: "legend small" },
        h("span", {}, swatch(cssVar("--stamp")), "Your duo"),
        (d.refs ?? []).map((r, i) => h("span", {}, swatch(greys[i]), `${r.label} (${r.games.toLocaleString()} games)`))),
      ref ? h("p", { class: "small muted", style: { marginTop: "0.4rem" } },
        "Souls your two lane heroes had together minus the enemy pair, from the game's snapshots every 3 minutes. Shaded: where two-thirds of the first matchup's lanes land. Data: deadlock-api.com, last 30 days or since the patch.") : null));
}

// ------------------------------------------------------------------ helpers
const M = (s) => s / 60;
const signed = (v) => `${v >= 0 ? "+" : "−"}${souls(Math.abs(v))}`;
const total = (p) => SOUL_GROUPS.reduce((a, [k]) => a + (p[k] ?? 0), 0);

// value of `key` at time T, linear between points (points start at 0 = 0), null past the last one
function at(points, key, T) {
  if (!points?.length || T > points[points.length - 1].t) return null;
  let prev = { t: 0, [key]: 0 };
  for (const p of points) {
    const v = typeof key === "function" ? key(p) : p[key];
    if (p.t >= T) {
      const pv = typeof key === "function" ? (prev.t === 0 ? 0 : key(prev)) : prev[key] ?? 0;
      return pv + (v - pv) * (T - prev.t) / (p.t - prev.t || 1);
    }
    prev = p;
  }
  return null;
}

// per-minute rates between consecutive cumulative samples: [{t0, t1, key, rate}]
function rates(points, keys, value = (p, k) => p[k] ?? 0) {
  const out = [];
  let prev = null;
  for (const p of points) {
    const t0 = prev?.t ?? 0, dt = (p.t - t0) / 60;
    if (dt > 0.2) for (const k of keys) out.push({ t0, t1: p.t, key: k, rate: Math.max(0, (value(p, k) - (prev ? value(prev, k) : 0)) / dt) });
    prev = p;
  }
  return out;
}

// stack rate rows per stretch in `order`: adds y1/y2
function stacked(rows, order) {
  const byStretch = new Map();
  for (const r of rows) (byStretch.get(r.t0) ?? byStretch.set(r.t0, []).get(r.t0)).push(r);
  const out = [];
  for (const group of byStretch.values()) {
    let y = 0;
    for (const k of order) {
      const r = group.find((x) => x.key === k);
      if (!r || r.rate <= 0) continue;
      out.push({ ...r, y1: y, y2: y + r.rate, sum: group.reduce((a, x) => a + x.rate, 0) });
      y += r.rate;
    }
  }
  return out;
}

// light bands for team fights, red rules for your deaths: shared by every chart
function context(Plot, r, d, yMax) {
  return [
    Plot.rectX(r.fights ?? [], { x1: (f) => M(f.start), x2: (f) => M(f.end), y1: 0, y2: yMax, fill: cssVar("--bone"), fillOpacity: 0.06 }),
    Plot.ruleX(d.deaths, { x: (t) => M(t), stroke: cssVar("--stamp"), strokeOpacity: 0.55, strokeDasharray: "3 3" }),
  ];
}

const axes = (end, yLabel, yMax) => ({
  x: { label: null, domain: [0, M(end)], ticks: Math.min(12, Math.round(W / 90)), tickFormat: (v) => `${v}:00`, grid: false },
  y: { label: yLabel, labelArrow: "none", grid: true, domain: [0, yMax], tickFormat: (v) => (v >= 1000 ? `${v / 1000}k` : v) },
});

// labels at the line ends, nudged apart so they never overlap (at least 13 px between them)
const LINE_H = 300, CUM_H = 220, MT = 16, MB = 30;
// all at the game's end (a benchmark line can stop earlier, at its last shared snapshot)
function endLabels(Plot, items, yMax, height, end) {
  const perPx = yMax / (height - MT - MB), gap = 13 * perPx;
  const sorted = items.filter((i) => i.y != null).sort((a, b) => b.y - a.y);
  for (let i = 1; i < sorted.length; i++) if (sorted[i - 1].y - sorted[i].y < gap) sorted[i].y = sorted[i - 1].y - gap;
  return Plot.text(sorted, { x: () => M(end), y: "y", text: "text", dx: 8, textAnchor: "start", fill: "fill", fontWeight: (i) => i.weight ?? 400, fontSize: (i) => i.size ?? 12 });
}
const lastOf = (pts, key) => pts.length ? { t: pts[pts.length - 1].t, y: pts[pts.length - 1][key] } : { y: null };

const legend = (items) => h("div", { class: "legend small sd-legend" }, items.map(([label, color, kind]) =>
  h("span", {}, kind ? h("i", { class: `sd-line ${kind}`, style: { borderColor: color } }) : swatch(color), label)));

const contextNote = (d) => h("p", { class: "small muted sd-note" },
  "Light bands are team fights", d.deaths.length ? "; dashed red lines are your deaths" : "", ".");

// ------------------------------------------------------------------ render
function render(d, Plot, meta, r, matchId) {
  const end = d.duration_s;
  const level = d.level?.points ?? null, top = d.top?.points ?? null;
  const out = [h("p", { class: "lede", style: { marginBottom: "1.2rem" } },
    "Where your souls and damage came from, stretch by stretch. ",
    d.level ? `"Your level" is ${d.level.games} games by ${d.level.label}; ` : "",
    d.top ? `"Top" is ${d.top.games} games by ${d.top.label} on this hero.` : "")];
  out.push(netWorthSection(d, Plot, meta, r, level, top, end));
  out.push(soulsSection(d, Plot, r, level, top, end));
  if (d.damage) {
    out.push(damageSection(d, Plot, meta, r, level, top, end));
    out.push(takenSection(d, Plot, meta, r, level, top, end));
  }
  return out;
}

function section(title, sub, ...body) {
  return h("section", { class: "window sd-section" },
    h("header", { class: "window-title" }, h("h2", {}, title), sub ? h("small", {}, sub) : null),
    h("div", { class: "window-body" }, ...body));
}

function finish(chart, label) {
  chart.setAttribute("aria-label", label);
  return h("div", { class: "chart" }, chart);
}

// net worth: you, lane opponents, your level (median and middle half), top players
function netWorthSection(d, Plot, meta, r, level, top, end) {
  const you = d.souls.map((s) => ({ t: s.t, v: s.nw }));
  const opps = d.opponents.map((o) => ({ name: heroName(meta, o.hero_id), pts: o.nw.map(([t, v]) => ({ t, v })) }));
  const yMax = Math.max(...you.map((p) => p.v), ...opps.flatMap((o) => o.pts.map((p) => p.v)),
    ...(level ?? []).filter((p) => p.t <= end).map((p) => p.nw_hi), ...(top ?? []).filter((p) => p.t <= end).map((p) => p.nw)) * 1.05;
  const lv = (level ?? []).filter((p) => p.t <= end), tp = (top ?? []).filter((p) => p.t <= end);

  const facts = CHECKPOINTS.filter((T) => T <= end).map((T) => {
    const y = at(you, "v", T), l = at(level, "nw", T), t = at(top, "nw", T);
    if (y == null) return null;
    return h("li", {}, h("b", {}, `${clock(T)}`), ` you ${souls(y)}`,
      l != null ? h("span", { class: y - l < 0 ? "down" : "up" }, ` (${signed(y - l)} vs your level)`) : null,
      t != null ? h("span", { class: "muted" }, `, top ${souls(t)}`) : null);
  }).filter(Boolean);

  const chart = Plot.plot({
    width: W, height: LINE_H, marginLeft: 52, marginRight: 110, marginTop: MT, marginBottom: MB, style: plotStyle(), ...axes(end, "Souls", yMax),
    marks: [
      ...context(Plot, r, d, yMax),
      level ? Plot.areaY(lv, { x: (p) => M(p.t), y1: "nw_lo", y2: "nw_hi", fill: LEVEL, fillOpacity: 0.12, curve: "monotone-x" }) : null,
      level ? Plot.line(lv, { x: (p) => M(p.t), y: "nw", stroke: LEVEL, strokeWidth: 2, strokeDasharray: "6 4", curve: "monotone-x" }) : null,
      top ? Plot.line(tp, { x: (p) => M(p.t), y: "nw", stroke: TOP, strokeWidth: 2, strokeDasharray: "2 3", curve: "monotone-x" }) : null,
      ...opps.map((o) => Plot.line(o.pts, { x: (p) => M(p.t), y: "v", stroke: OPP, strokeWidth: 1.5, strokeOpacity: 0.85, curve: "monotone-x" })),
      Plot.line(you, { x: (p) => M(p.t), y: "v", stroke: cssVar("--bone"), strokeWidth: 2.5, curve: "monotone-x" }),
      Plot.dot(you, { x: (p) => M(p.t), y: "v", r: 3, fill: cssVar("--bone"), stroke: cssVar("--soot"), strokeWidth: 1.5 }),
      endLabels(Plot, [
        { ...lastOf(you, "v"), text: "You", fill: cssVar("--bone"), weight: 600 },
        { ...lastOf(lv, "nw"), text: "Your level", fill: cssVar("--bone-2") },
        { ...lastOf(tp, "nw"), text: "Top", fill: cssVar("--bone-2") },
        ...opps.map((o) => ({ ...lastOf(o.pts, "v"), text: o.name, fill: cssVar("--bone-3"), size: 11 })),
      ], yMax, LINE_H, end),
      Plot.tip(you, Plot.pointerX({ x: (p) => M(p.t), y: "v", title: (p) => [
        `${clock(p.t)}  you ${souls(p.v)}`,
        level && at(level, "nw", p.t) != null ? `your level ${souls(at(level, "nw", p.t))} (${signed(p.v - at(level, "nw", p.t))})` : null,
        top && at(top, "nw", p.t) != null ? `top ${souls(at(top, "nw", p.t))}` : null,
        ...opps.map((o) => at(o.pts, "v", p.t) != null ? `${o.name} ${souls(at(o.pts, "v", p.t))}` : null),
      ].filter(Boolean).join("\n") })),
    ].filter(Boolean),
  });
  return section("Net worth", "souls over the game",
    facts.length ? h("ul", { class: "sd-facts" }, facts) : null,
    legend([["You", cssVar("--bone"), "solid"], level ? ["Your level (median; band: middle half)", LEVEL, "dashed"] : null,
      top ? ["Top players (median)", TOP, "dotted"] : null, opps.length ? [`Lane opponents: ${opps.map((o) => o.name).join(", ")}`, OPP, "solid"] : null].filter(Boolean)),
    finish(chart, "Your net worth over the game next to your level, top players and your lane opponents"), contextNote(d));
}

// souls per minute in each stretch by source, with your level's and top players' totals; then the gap table
const mergeTroopers = (pts) => pts?.map((p) => ({ ...p, troopers: p.troopers ?? ((p.lasthits ?? 0) + (p.orbs ?? 0)) }));

function soulsSection(d, Plot, r, level, top, end) {
  const keys = SOUL_GROUPS.map(([k]) => k);
  const label = Object.fromEntries(SOUL_GROUPS);
  const yours = mergeTroopers(d.souls), lvlPts = mergeTroopers(level), topPts = mergeTroopers(top);
  const bars = stacked(rates(yours, keys), keys);
  const benchLine = (pts) => pts ? rates(pts.filter((p) => p.t <= end), ["all"], (p) => total(p)) : [];
  const lvl = benchLine(lvlPts), tp = benchLine(topPts);
  const yMax = Math.max(...bars.map((b) => b.y2), ...lvl.map((x) => x.rate), ...tp.map((x) => x.rate)) * 1.08;

  const chart = Plot.plot({
    width: W, height: 280, marginLeft: 52, marginRight: 20, marginTop: MT, marginBottom: MB, style: plotStyle(), ...axes(end, "Souls per minute", yMax),
    marks: [
      ...context(Plot, r, d, yMax),
      Plot.rect(bars, { x1: (b) => M(b.t0), x2: (b) => M(b.t1), y1: "y1", y2: "y2", fill: (b) => SOUL_COLOR[b.key], insetLeft: 1.5, insetRight: 1.5, insetTop: 1 }),
      Plot.link(lvl, { x1: (b) => M(b.t0), x2: (b) => M(b.t1), y1: "rate", y2: "rate", stroke: LEVEL, strokeWidth: 2.5, strokeDasharray: "6 4" }),
      Plot.link(tp, { x1: (b) => M(b.t0), x2: (b) => M(b.t1), y1: "rate", y2: "rate", stroke: TOP, strokeWidth: 2.5, strokeDasharray: "2 3" }),
      Plot.tip(bars, Plot.pointer({ x: (b) => M((b.t0 + b.t1) / 2), y: (b) => (b.y1 + b.y2) / 2, title: (b) =>
        `${clock(b.t0)}–${clock(b.t1)}\n${label[b.key]}: ${Math.round(b.rate)} per min\nall sources: ${Math.round(b.sum)} per min` +
        (at(lvlPts, total, b.t1) != null && at(lvlPts, total, b.t0) != null && b.t1 > b.t0
          ? `\nyour level: ${Math.round((at(lvlPts, total, b.t1) - at(lvlPts, total, b.t0)) / ((b.t1 - b.t0) / 60))} per min` : "") })),
    ],
  });
  return section("Souls by source", "souls per minute in each stretch between samples",
    legend([...SOUL_GROUPS.map(([k, l]) => [l, SOUL_COLOR[k]]), lvlPts ? ["Your level, all sources", LEVEL, "dashed"] : null,
      topPts ? ["Top players, all sources", TOP, "dotted"] : null].filter(Boolean)),
    finish(chart, "Souls per minute by source in each stretch of the game"), contextNote(d),
    gapTable({ ...d, souls: yours }, lvlPts, topPts, end));
}

// cumulative souls by source at 10/20/30 min: you, and the difference from your level and from top players
function gapTable(d, level, top, end) {
  const cps = CHECKPOINTS.filter((T) => T <= end && at(d.souls, "troopers", T) != null);
  if (!cps.length) return null;
  const rows = [...SOUL_GROUPS, ["__total", "All sources"]];
  const val = (pts, k, T) => pts ? at(pts, k === "__total" ? total : k, T) : null;
  const lastT = cps[cps.length - 1];
  const gaps = level ? SOUL_GROUPS.map(([k, l]) => [l, val(d.souls, k, lastT) - val(level, k, lastT)]).filter(([, g]) => g != null && g < -150).sort((a, b) => a[1] - b[1]) : [];
  const cell = (y, ref, cls = "") => ref == null ? h("td", { class: "num muted" }, "–")
    : h("td", { class: `num ${cls} ${y - ref < -100 ? "down" : y - ref > 100 ? "up" : "muted"}` }, signed(y - ref));
  return h("div", { style: { marginTop: "1.2rem" } },
    gaps.length ? h("p", { class: "eco-lead" }, `By ${clock(lastT)}, the biggest gaps to players at your level: `,
      gaps.slice(0, 3).map(([l, g], i) => [i ? ", " : "", h("b", {}, l.toLowerCase()), ` ${signed(g)}`]), ".") : null,
    h("div", { class: "table-scroll" }, h("table", { class: "table sd-gaps" },
      h("thead", {},
        h("tr", {}, h("th", {}, ""), cps.map((T) => h("th", { class: "num", colspan: 3 }, `by ${clock(T)}`))),
        h("tr", {}, h("th", {}, "Source"), cps.map(() => [h("th", { class: "num" }, "you"), h("th", { class: "num" }, "vs your level"), h("th", { class: "num" }, "vs top")]))),
      h("tbody", {}, rows.map(([k, l]) => h("tr", { class: k === "__total" ? "sd-total" : "" },
        h("td", {}, k === "__total" ? null : swatch(SOUL_COLOR[k]), ` ${l}`),
        cps.map((T) => {
          const y = val(d.souls, k, T);
          return [h("td", { class: "num" }, souls(y)), cell(y, val(level, k, T)), cell(y, val(top, k, T), "sd-top")];
        })))))),
    h("p", { class: "small muted", style: { marginTop: "0.6rem" } },
      "Souls earned from each source, so the starting souls aren't counted. Benchmarks are averages of games still running at that time, so the sources add up."));
}

function sourceName(meta, s, abilities) {
  if (s.group === "weapon") return "Weapon";
  if (s.group === "melee") return "Melee";
  if (s.group.startsWith("a")) return meta.abilities?.[s.id]?.name ?? `Ability ${s.group.slice(1)}`;
  if (s.id != null && meta.items[s.id]) return meta.items[s.id].name;
  return s.name.replace(/^(citadel_ability_|citadel_|ability_|upgrade_)/, "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

// damage to enemy heroes: cumulative vs benchmarks, per stretch by source, and the top sources
function damageSection(d, Plot, meta, r, level, top, end) {
  const dm = d.damage;
  const label = { weapon: "Weapon", items: "Items", melee: "Melee", other: "Other" };
  dm.abilities.forEach((id, i) => { label[`a${i + 1}`] = meta.abilities?.[id]?.name ?? `Ability ${i + 1}`; });
  const present = DMG_GROUPS.filter((g) => dm.groups[g]?.some((v) => v > 0));
  const pts = dm.times.map((t, i) => ({ t, ...Object.fromEntries(present.map((g) => [g, dm.groups[g][i]])) }));
  const bars = stacked(rates(pts, present), present);
  const yMax = Math.max(...bars.map((b) => b.y2)) * 1.08;

  const stretches = Plot.plot({
    width: W, height: 260, marginLeft: 52, marginRight: 20, marginTop: MT, marginBottom: MB, style: plotStyle(), ...axes(end, "Damage per minute", yMax),
    marks: [
      ...context(Plot, r, d, yMax),
      Plot.rect(bars, { x1: (b) => M(b.t0), x2: (b) => M(b.t1), y1: "y1", y2: "y2", fill: (b) => DMG_COLOR[b.key], insetLeft: 1.5, insetRight: 1.5, insetTop: 1 }),
      Plot.tip(bars, Plot.pointer({ x: (b) => M((b.t0 + b.t1) / 2), y: (b) => (b.y1 + b.y2) / 2, title: (b) =>
        `${clock(b.t0)}–${clock(b.t1)}\n${label[b.key]}: ${Math.round(b.rate)} per min\nall: ${Math.round(b.sum)} per min` })),
    ],
  });

  const sources = dm.sources.slice(0, 10);
  const sum = dm.sources.reduce((a, s) => a + s.total, 0) || 1;
  const icon = (s) => s.group.startsWith("a") && s.id ? abilityIcon(meta, s.id, { size: 26 })
    : s.group === "items" && s.id ? itemIcon(meta, s.id) : h("span", { class: "sd-noicon", style: { background: DMG_COLOR[s.group] } });
  const list = h("ul", { class: "sd-sources" }, sources.map((s) => h("li", {},
    icon(s), h("span", { class: "sd-src-name" }, sourceName(meta, s, dm.abilities)),
    h("span", { class: "sd-src-bar" }, h("i", { style: { width: `${(s.total / sources[0].total) * 100}%`, background: DMG_COLOR[s.group] } })),
    h("span", { class: "num" }, souls(s.total)), h("span", { class: "num muted" }, `${Math.round((s.total / sum) * 100)}%`))));

  return section("Damage to heroes", "what your damage came from, and when",
    cumulative(d, Plot, r, level, top, end, "dmg", "Hero damage"),
    h("h3", { class: "sub" }, "Per stretch, by source"),
    legend(present.map((g) => [label[g], DMG_COLOR[g]])),
    finish(stretches, "Your damage to heroes per minute in each stretch, by source"), contextNote(d),
    h("h3", { class: "sub" }, "Top sources"), list,
    h("p", { class: "small muted" }, "From the game's damage log: damage after resists, to enemy heroes only. Item procs count under the item; bullets under Weapon."));
}

// damage taken: cumulative vs benchmarks, per stretch by enemy hero
function takenSection(d, Plot, meta, r, level, top, end) {
  const dm = d.damage;
  // colour follows the enemy (by slot), not their rank in damage
  const enemies = [...dm.taken].sort((a, b) => a.slot - b.slot);
  const color = Object.fromEntries(enemies.map((e, i) => [e.slot, PALETTE[i] ?? OTHER]));
  const name = Object.fromEntries(enemies.map((e) => [e.slot, heroName(meta, e.hero_id)]));
  const keys = enemies.map((e) => e.slot);
  const pts = dm.times.map((t, i) => ({ t, ...Object.fromEntries(enemies.map((e) => [e.slot, e.series[i]])) }));
  const bars = stacked(rates(pts, keys), keys);
  if (!bars.length) return null;
  const yMax = Math.max(...bars.map((b) => b.y2)) * 1.08;
  const chart = Plot.plot({
    width: W, height: 240, marginLeft: 52, marginRight: 20, marginTop: MT, marginBottom: MB, style: plotStyle(), ...axes(end, "Damage taken per minute", yMax),
    marks: [
      ...context(Plot, r, d, yMax),
      Plot.rect(bars, { x1: (b) => M(b.t0), x2: (b) => M(b.t1), y1: "y1", y2: "y2", fill: (b) => color[b.key], insetLeft: 1.5, insetRight: 1.5, insetTop: 1 }),
      Plot.tip(bars, Plot.pointer({ x: (b) => M((b.t0 + b.t1) / 2), y: (b) => (b.y1 + b.y2) / 2, title: (b) =>
        `${clock(b.t0)}–${clock(b.t1)}\nfrom ${name[b.key]}: ${Math.round(b.rate)} per min\nall: ${Math.round(b.sum)} per min` })),
    ],
  });
  return section("Damage taken", "who hurt you, and when",
    cumulative(d, Plot, r, level, top, end, "taken", "Damage taken"),
    h("h3", { class: "sub" }, "Per stretch, by enemy"),
    legend(enemies.map((e) => [`${name[e.slot]} ${souls(e.series[e.series.length - 1])}`, color[e.slot]])),
    finish(chart, "Damage you took per minute in each stretch, by enemy hero"), contextNote(d));
}

// one cumulative measure from the stat snapshots (hero damage dealt or taken) vs the benchmark medians
function cumulative(d, Plot, r, level, top, end, key, yLabel) {
  const you = d.souls.map((s) => ({ t: s.t, v: s[key] }));
  const lv = (level ?? []).filter((p) => p.t <= end), tp = (top ?? []).filter((p) => p.t <= end);
  const yMax = Math.max(...you.map((p) => p.v), ...lv.map((p) => p[key]), ...tp.map((p) => p[key])) * 1.05;
  const chart = Plot.plot({
    width: W, height: CUM_H, marginLeft: 52, marginRight: 110, marginTop: MT, marginBottom: MB, style: plotStyle(), ...axes(end, `${yLabel}, total`, yMax),
    marks: [
      ...context(Plot, r, d, yMax),
      level ? Plot.line(lv, { x: (p) => M(p.t), y: key, stroke: LEVEL, strokeWidth: 2, strokeDasharray: "6 4", curve: "monotone-x" }) : null,
      top ? Plot.line(tp, { x: (p) => M(p.t), y: key, stroke: TOP, strokeWidth: 2, strokeDasharray: "2 3", curve: "monotone-x" }) : null,
      Plot.line(you, { x: (p) => M(p.t), y: "v", stroke: cssVar("--bone"), strokeWidth: 2.5, curve: "monotone-x" }),
      Plot.dot(you, { x: (p) => M(p.t), y: "v", r: 3, fill: cssVar("--bone"), stroke: cssVar("--soot"), strokeWidth: 1.5 }),
      endLabels(Plot, [
        { ...lastOf(you, "v"), text: "You", fill: cssVar("--bone"), weight: 600 },
        { ...lastOf(lv, key), text: "Your level", fill: cssVar("--bone-2") },
        { ...lastOf(tp, key), text: "Top", fill: cssVar("--bone-2") },
      ], yMax, CUM_H, end),
      Plot.tip(you, Plot.pointerX({ x: (p) => M(p.t), y: "v", title: (p) => [
        `${clock(p.t)}  you ${souls(p.v)}`,
        level && at(level, key, p.t) != null ? `your level ${souls(at(level, key, p.t))}` : null,
        top && at(top, key, p.t) != null ? `top ${souls(at(top, key, p.t))}` : null,
      ].filter(Boolean).join("\n") })),
    ].filter(Boolean),
  });
  return h("div", {},
    legend([["You", cssVar("--bone"), "solid"], level ? ["Your level (median)", LEVEL, "dashed"] : null, top ? ["Top players (median)", TOP, "dotted"] : null].filter(Boolean)),
    finish(chart, `${yLabel} over the game next to your level and top players`));
}
