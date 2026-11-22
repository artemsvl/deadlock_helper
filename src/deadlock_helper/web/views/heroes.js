// Hero grid and hero detail: movement by minute, item timings, buys against an enemy.
import { api, clock, cssVar, getMeta, h, heroName, itemIcon, pct, segmented, SLOT_VARS, sortableTable, swatch, ZONE_VARS } from "../ui.js";

const PLOT_URL = "https://cdn.jsdelivr.net/npm/@observablehq/plot@0.6.16/+esm";
let plotModule = null;
const loadPlot = async () => (plotModule ??= await import(PLOT_URL));

const SORTS = [
  ["games", "Most played", (r) => r.games],
  ["win_rate", "Highest win rate", (r) => r.win_rate],
  ["jungle_0_10", "Most jungle time early", (r) => r.jungle_0_10],
  ["name", "Name", null],
];

const audience = (top) => (top ? "leaderboard players" : "players in these matches");
const topParam = (top) => (top ? "?top=1" : "");

// ------------------------------------------------------------------ grid
export async function renderHeroes(view, params) {
  const meta = await getMeta();
  const top = params.get("top") === "1";
  const sort = params.get("sort") ?? "games";
  const rows = (await api(`/api/heroes?top=${top}`)).filter((r) => meta.heroes[r.hero_id]);

  const nav = (changes) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) { if (v) next.set(k, v); else next.delete(k); }
    location.hash = `#/heroes?${next}`;
  };
  const [, , sortFn] = SORTS.find(([k]) => k === sort) ?? SORTS[0];
  rows.sort(sortFn ? (a, b) => (sortFn(b) ?? -1) - (sortFn(a) ?? -1) : (a, b) => heroName(meta, a.hero_id).localeCompare(heroName(meta, b.hero_id)));

  const head = h("div", { class: "page-head" },
    h("h1", {}, "Heroes"),
    h("div", { class: "filters" },
      h("div", { class: "field" }, "Whose games",
        segmented([[false, "Everyone"], [true, "Leaderboard players"]], top, (v) => nav({ top: v ? "1" : "" }), "Whose games")),
      h("label", { class: "field" }, "Sort by",
        h("select", { onchange: (e) => nav({ sort: e.target.value }) },
          SORTS.map(([k, label]) => h("option", { value: k, selected: k === sort }, label))))),
    h("p", { class: "lede" }, `How ${audience(top)} play each hero: where they spend their time and what they buy.`),
  );
  if (!rows.length) {
    view.replaceChildren(head, h("p", { class: "empty" }, "No hero data yet. Build some matches first."));
    return null;
  }
  const grid = h("div", { class: "hero-grid" }, rows.map((r) =>
    h("a", { class: "hero-card", href: `#/heroes/${r.hero_id}${topParam(top)}` },
      h("img", { src: meta.heroes[r.hero_id].card, alt: "", loading: "lazy" }),
      h("span", { class: "hname" }, heroName(meta, r.hero_id)),
      h("span", { class: "hstats" },
        h("span", {}, `${r.games} games`),
        h("span", {}, `${pct(r.win_rate)} won`),
        h("span", { "data-tip": "Share of alive time in the jungle, first 10 minutes" }, `${pct(r.jungle_0_10)} jungle`)))));
  view.replaceChildren(head, grid);
  return null;
}

// ------------------------------------------------------------------ detail
export async function renderHero(view, heroId, params) {
  const top = params.get("top") === "1";
  const [meta, d, styles] = await Promise.all([
    getMeta(), api(`/api/heroes/${heroId}?top=${top}`), api(`/api/heroes/${heroId}/styles?top=${top}`),
  ]);
  const name = heroName(meta, heroId);
  const back = h("a", { class: "back", href: `#/heroes${topParam(top)}` }, "All heroes");
  const toggle = segmented([[false, "Everyone"], [true, "Leaderboard players"]], top,
    (v) => { location.hash = `#/heroes/${heroId}${topParam(v)}`; }, "Whose games");

  if (!d.games) {
    view.replaceChildren(back, h("h1", {}, name), h("div", { class: "filters", style: { margin: "1rem 0" } }, toggle),
      h("p", { class: "empty" }, `No games with ${name} for ${audience(top)} yet.`));
    return null;
  }

  const lanes = Object.entries(d.lanes);
  const [mainLane, mainLaneN] = lanes[0] ?? ["–", 0];
  const head = h("div", { class: "hero-head" },
    h("img", { src: meta.heroes[heroId]?.card, alt: "" }),
    h("div", {},
      back,
      h("h1", {}, name),
      h("div", { class: "filters", style: { marginTop: "0.6rem" } }, toggle,
        h("a", { class: "back", style: { margin: 0 }, href: `#/?hero=${heroId}` }, `Matches with ${name}`)),
      h("dl", { class: "stats" },
        stat("Games", d.games.toLocaleString()),
        stat("Win rate", pct(d.win_rate)),
        stat("Usual lane", `${mainLane} ${pct(mainLaneN / d.games)}`),
        stat("Leaves lane around", d.left_lane_min != null ? `${d.left_lane_min} min` : "–",
          "Median first minute after 2:00 spent mostly in the jungle or another lane"),
        stat("Jungle souls by 10 min", pct(d.jungle_souls_10), "Share of creep souls that came from neutral camps"),
        stat("Fighting camps, first 10 min", d.camp_s_0_10 != null ? `${Math.round(d.camp_s_0_10)} s` : "–")),
    ));

  const stylesSection = playstylesSection(styles, meta, name);

  let Plot = null;
  try { Plot = await loadPlot(); } catch (err) { console.error(err); }
  const chartFallback = h("p", { class: "error" }, "Charts need the Observable Plot library from jsdelivr.net, which didn't load. Check the connection and reload.");

  // movement
  const zones = meta.zones;
  const zoneColors = zones.map((z) => cssVar(ZONE_VARS[z]));
  const movement = h("section", { class: "section" },
    h("h2", {}, "Where they spend each minute"),
    h("p", { class: "lede" }, `Share of each game minute across ${d.games} games, by where ${name} was standing.`),
    h("div", { class: "legend", style: { marginBottom: "0.4rem" } }, zones.map((z, i) => h("span", {}, swatch(zoneColors[i]), z))),
    !d.curve.length ? h("p", { class: "empty" }, "Not enough games with position data to draw this yet.")
      : Plot ? h("div", { class: "chart" }, movementChart(Plot, d.curve, zones, zoneColors)) : chartFallback);

  // items
  const timingRows = d.items.filter((i) => i.rate >= 0.12 && meta.items[i.item_id]).sort((a, b) => a.median_min - b.median_min).slice(0, 30);
  const slotColors = Object.fromEntries(Object.entries(SLOT_VARS).map(([k, v]) => [k, cssVar(v)]));
  const itemsSection = h("section", { class: "section" },
    h("h2", {}, "When they buy each item"),
    h("p", { class: "lede" },
      "Dot = median purchase time, sized by how many buy it. Line = middle half of purchase times. Items bought by at least 12% of players."),
    h("div", { class: "legend", style: { marginBottom: "0.4rem" } },
      Object.entries(slotColors).map(([slot, c]) => h("span", {}, swatch(c), slot))),
    Plot && timingRows.length ? h("div", { class: "chart" }, timingChart(Plot, timingRows, meta, slotColors)) : (Plot ? null : chartFallback),
    h("details", { style: { marginTop: "1rem" } },
      h("summary", { style: { cursor: "pointer", color: "var(--ink-2)" } }, `All ${d.items.length} items as a table`),
      itemsTable(d.items, meta)));

  // counters
  const counterBody = h("div", {});
  const opponents = d.opponents.filter((o) => meta.heroes[o.enemy_hero] && o.games >= 5);
  const itemOptions = Object.entries(meta.items)
    .filter(([, it]) => it.tier >= 2)
    .sort((a, b) => a[1].name.localeCompare(b[1].name));
  const vsSelect = h("select", { onchange: () => loadCounters(vsSelect.value) },
    h("optgroup", { label: "Enemy hero" },
      opponents.map((o) => h("option", { value: `hero:${o.enemy_hero}` }, `${heroName(meta, o.enemy_hero)} (${o.games} games)`))),
    h("optgroup", { label: "Enemy item (bought at any point)" },
      itemOptions.map(([id, it]) => h("option", { value: `item:${id}` }, it.name))));
  const counters = h("section", { class: "section" },
    h("h2", {}, "What changes against an enemy"),
    h("p", { class: "lede" },
      `Compare what ${name} players buy when the enemy team has a given hero or item with what they buy otherwise. Sorted by how clear the difference is; small samples are noisy.`),
    h("label", { class: "field", style: { marginBottom: "0.9rem", display: "inline-grid" } }, "Against", vsSelect),
    counterBody);

  async function loadCounters(vs) {
    counterBody.replaceChildren(h("p", { class: "loading" }, "Comparing…"));
    try {
      const c = await api(`/api/heroes/${heroId}/counters?vs=${vs}&top=${top}`);
      counterBody.replaceChildren(counterTables(c, meta, vs, name));
    } catch (err) {
      counterBody.replaceChildren(h("p", { class: "error" }, `Couldn't compare: ${err.message}`));
    }
  }
  view.replaceChildren(head, stylesSection, movement, itemsSection, counters);
  if (opponents.length) loadCounters(vsSelect.value);
  return null;
}

function stat(label, value, tip = null) {
  return h("div", { "data-tip": tip }, h("dt", {}, label), h("dd", {}, value));
}

function plotStyle() {
  return { background: "transparent", color: cssVar("--ink-2"), fontFamily: "Barlow, system-ui, sans-serif", fontSize: "13px" };
}

function movementChart(Plot, curve, zones, zoneColors) {
  const byMinute = new Map();
  for (const r of curve) {
    if (!byMinute.has(r.minute)) byMinute.set(r.minute, { minute: r.minute, n: r.n });
    byMinute.get(r.minute)[r.zone] = r.share;
  }
  const minutes = [...byMinute.values()];
  return Plot.plot({
    width: 900, height: 300, marginLeft: 46, marginBottom: 36,
    style: plotStyle(),
    x: { label: "Game minute", labelAnchor: "center", labelArrow: "none", domain: [0, Math.max(...minutes.map((r) => r.minute)) + 1] },
    y: { label: "Share of the minute", labelArrow: "none", tickFormat: "%", domain: [0, 1] },
    color: { domain: zones, range: zoneColors },
    marks: [
      Plot.areaY(curve, { x: "minute", y: "share", fill: "zone", order: zones, curve: "step-after" }),
      Plot.ruleX(minutes, Plot.pointerX({ x: "minute", stroke: cssVar("--ink"), strokeWidth: 1 })),
      Plot.tip(minutes, Plot.pointerX({
        x: "minute", y: () => 1, frameAnchor: "top",
        title: (r) => [`Minute ${r.minute} (${r.n} games)`, ...zones.slice().reverse().map((z) => `${z}: ${pct(r[z])}`)].join("\n"),
      })),
    ],
  });
}

function timingChart(Plot, rows, meta, slotColors) {
  const label = (r) => meta.items[r.item_id].name;
  const color = (r) => slotColors[meta.items[r.item_id].slot] ?? cssVar("--ink-3");
  return Plot.plot({
    width: 900, height: rows.length * 24 + 50, marginLeft: 180, marginBottom: 36,
    style: plotStyle(),
    x: { label: "Game minute", labelAnchor: "center", labelArrow: "none", grid: true, nice: true },
    y: { domain: rows.map(label), label: null },
    r: { range: [3, 9], domain: [0, 1] },
    marks: [
      Plot.ruleY(rows, { y: label, x1: "q1_min", x2: "q3_min", stroke: color, strokeWidth: 2, strokeOpacity: 0.55 }),
      Plot.dot(rows, { y: label, x: "median_min", r: "rate", fill: color, stroke: cssVar("--bg"), strokeWidth: 2 }),
      Plot.tip(rows, Plot.pointer({
        y: label, x: "median_min",
        title: (r) => [
          label(r),
          `Bought by ${pct(r.rate)} of players`,
          `Median time ${clock(r.median_min * 60)}, middle half ${clock(r.q1_min * 60)} to ${clock(r.q3_min * 60)}`,
          `Win rate when bought ${pct(r.win_rate)}, otherwise ${pct(r.win_rate_without)}`,
        ].join("\n"),
      })),
    ],
  });
}

function itemsTable(items, meta) {
  const rows = items.filter((i) => meta.items[i.item_id]);
  return sortableTable([
    { key: "name", label: "Item", sort: (r) => meta.items[r.item_id].name,
      render: (r) => h("span", { class: "item-cell" }, itemIcon(meta, r.item_id), meta.items[r.item_id].name) },
    { key: "rate", label: "Bought by", num: true, render: (r) => pct(r.rate) },
    { key: "median_min", label: "Median time", num: true, render: (r) => clock(r.median_min * 60) },
    { key: "win_rate", label: "Win rate when bought", num: true, render: (r) => pct(r.win_rate) },
    { key: "win_rate_without", label: "Win rate otherwise", num: true, render: (r) => pct(r.win_rate_without) },
  ], rows, { sortKey: "rate" });
}

function counterTables(c, meta, vs, heroNameText) {
  const [kind, id] = vs.split(":");
  const vsName = kind === "hero" ? heroName(meta, Number(id)) : meta.items[id]?.name ?? `item ${id}`;
  if (!c.items.length) {
    return h("p", { class: "empty" },
      `Not enough games to compare yet: ${c.n_with} games against ${vsName}, ${c.n_without} without.`);
  }
  const rows = c.items.filter((r) => meta.items[r.item_id]);
  const more = rows.filter((r) => r.diff > 0).slice(0, 12);
  const less = rows.filter((r) => r.diff < 0).sort((a, b) => a.z - b.z).slice(0, 6);
  const columns = [
    { key: "name", label: "Item", sortable: false,
      render: (r) => h("span", { class: "item-cell" }, itemIcon(meta, r.item_id), meta.items[r.item_id].name) },
    { key: "rate_with", label: `Against ${vsName}`, num: true, render: (r) => pct(r.rate_with) },
    { key: "rate_without", label: "Otherwise", num: true, render: (r) => pct(r.rate_without) },
    { key: "diff", label: "Change", num: true,
      render: (r) => h("span", { class: r.diff > 0 ? "up" : "down", "data-tip": `z = ${r.z.toFixed(1)}` },
        `${r.diff > 0 ? "+" : ""}${Math.round(r.diff * 100)} pts`) },
  ];
  const sorted = (list) => sortableTable(columns, list, { sortKey: "diff", desc: list === more });
  return h("div", {},
    h("p", { class: "muted", style: { marginBottom: "0.75rem" } },
      `${heroNameText} players: ${c.n_with} games against ${vsName}, ${c.n_without} without.`),
    h("div", { class: "two-col" },
      h("div", {}, h("h3", { style: { fontSize: "var(--fs-l)", marginBottom: "0.4rem" } }, "Bought more"),
        more.length ? sorted(more) : h("p", { class: "muted" }, "Nothing stands out.")),
      h("div", {}, h("h3", { style: { fontSize: "var(--fs-l)", marginBottom: "0.4rem" } }, "Bought less"),
        less.length ? sorted(less) : h("p", { class: "muted" }, "Nothing stands out."))));
}

// ------------------------------------------------------------------ playstyles
function playstylesSection(data, meta, heroNameText) {
  const section = h("section", { class: "section" }, h("h2", {}, "Playstyles"));
  if (!data.styles?.length) {
    section.append(h("p", { class: "muted" }, "Not enough games to tell playstyles apart yet."));
    return section;
  }
  const distinct = data.silhouette == null ? "" : data.silhouette >= 0.3 ? "clearly different" : data.silhouette >= 0.15 ? "fairly distinct" : "overlapping";
  section.append(h("p", { class: "lede" },
    `${heroNameText} games grouped by what players did: items, ability focus, damage type, movement and where their souls came from. ` +
    (data.styles.length > 1 ? `${data.styles.length} styles, ${distinct}. ` : "") +
    "Win rates are descriptive: a style's players may simply be better."));
  const abilityName = (n) => data.ability_names?.[Number(n) - 1] ?? `ability ${n}`;
  const minutes = (s) => (s == null ? "–" : clock(s));
  const icons = (list) => h("div", { class: "icons" }, list.map((x) =>
    itemIcon(meta, x.item_id, `${meta.items[x.item_id]?.name ?? x.item_id}\n${pct(x.rate)} buy it${x.median_s != null ? `, median ${clock(x.median_s)}` : ""}`)));
  const grid = h("div", { class: "style-grid" }, data.styles.map((s) => {
    const p = s.plan;
    const order = s.ability_order[0];
    return h("article", { class: "style-card" },
      h("h3", {}, s.name),
      h("div", { class: "meta" },
        h("span", {}, `${pct(s.share)} of games (${s.games})`),
        h("span", {}, `${pct(s.win_rate)} won`),
        h("span", { "data-tip": "Share of spending by 20:00" },
          `spend: ${pct(s.spend.weapon)} weapon, ${pct(s.spend.vitality)} vitality, ${pct(s.spend.spirit)} spirit`)),
      s.signature.length ? h("div", { class: "row" }, h("span", {}, "Stands out"), icons(s.signature)) : null,
      h("div", { class: "row" }, h("span", {}, "Early (0–10)"), s.core.early.length ? icons(s.core.early) : h("span", { class: "muted" }, "–")),
      h("div", { class: "row" }, h("span", {}, "Mid (10–20)"), s.core.mid.length ? icons(s.core.mid) : h("span", { class: "muted" }, "–")),
      h("div", { class: "row" }, h("span", {}, "Late (20+)"), s.core.late.length ? icons(s.core.late) : h("span", { class: "muted" }, "–")),
      h("div", { class: "row" }, h("span", {}, "Abilities"),
        h("span", {}, `Most points by 15:00 into ${s.ability_focus.name ?? abilityName(s.ability_focus.slot)}`,
          order ? `. Common first upgrades: ${[...order.order].map(abilityName).join(" → ")} (${pct(order.share)})` : "")),
      h("dl", { class: "plan" },
        h("div", {}, h("dt", {}, "Leaves lane"), h("dd", {}, minutes(p.left_lane_s))),
        h("div", {}, h("dt", {}, "Souls at 10:00"), h("dd", {}, p.nw_10 != null ? `${(p.nw_10 / 1000).toFixed(1)}k` : "–")),
        h("div", {}, h("dt", {}, "First 3.2k item"), h("dd", {}, minutes(p.first_3200_s))),
        h("div", {}, h("dt", {}, "Jungle, 0–10"), h("dd", {}, pct(p.jungle_0_10))),
        h("div", {}, h("dt", {}, "Other lanes, 10–20"), h("dd", {}, pct(p.other_lane_10_20))),
        h("div", {}, h("dt", {}, "At objectives"), h("dd", {}, pct(p.objective_presence)))),
      s.builds.length ? h("div", { class: "row" }, h("span", {}, "In-game builds"),
        h("span", {}, s.builds.map((b, i) => [i ? "; " : "", h("strong", {}, b.name), ` (${b.players} players)`]))) : null,
      s.examples.length ? h("div", { class: "row" }, h("span", {}, "Replays"),
        h("span", { class: "actions" }, s.examples.map((e, i) =>
          h("a", { href: `#/match/${e.match_id}?t=${Math.max(0, (e.left_lane_s ?? 300) - 20)}` }, `Game ${i + 1}`)))) : null);
  }));
  section.append(grid);
  return section;
}
