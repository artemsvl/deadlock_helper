// Hero grid and hero detail: movement by minute, item timings, buys against an enemy.
import { ACTIVITY_LABEL, ACTIVITY_ORDER, activityColor, api, clock, investCards, itemTimeline, slotLegend, cssVar, getMeta, h, heroBanner, heroIcon, heroName, heroVars, itemIcon, loadPlot, nameArt, pct, plotStyle, rateRange, segmented, shopCard, SLOT_VARS, souls, sortableTable, swatch, tabs, tilt, ZONE_VARS } from "../ui.js";


const SORTS = [
  ["games", "Most played", (r) => r.games],
  ["win_rate", "Highest win rate", (r) => r.win_rate],
  ["jungle_0_10", "Most jungle time early", (r) => r.jungle_0_10],
  ["name", "Name", null],
];

const HERO_TABS = [["styles", "Playstyles"], ["players", "Top players"], ["builds", "Builds"], ["lanes", "Lanes"], ["items", "Item timings"], ["movement", "Movement"], ["counters", "Against enemies"]];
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

  const chip = (label, active, changes) => h("a", { class: "chip", href: (() => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) { if (v) next.set(k, v); else next.delete(k); }
    return `#/heroes?${next}`;
  })(), "aria-current": active ? "true" : null }, label);
  const head = h("div", { class: "home-head" },
    h("div", {}, h("h1", {}, "Heroes"), h("p", { class: "lede" }, `How ${audience(top)} play each hero: playstyles, builds, movement.`)),
    h("div", { class: "controls" },
      h("div", { class: "chips" }, chip("Everyone", !top, { top: "" }), chip("Leaderboard players", top, { top: "1" })),
      h("div", { class: "chips" }, SORTS.map(([k, label]) => chip(label, k === sort, { sort: k === "games" ? "" : k })))));
  if (!rows.length) {
    view.replaceChildren(head, h("p", { class: "empty" }, "No hero data yet. Build some matches first."));
    return null;
  }
  const grid = h("div", { class: "hero-grid" }, rows.map((r, i) =>
    h("a", { class: "hero-card", href: `#/heroes/${r.hero_id}${topParam(top)}`, "aria-label": heroName(meta, r.hero_id) },
      h("span", { class: "tile", style: { ...heroVars(meta, r.hero_id), "--tilt": tilt(i) } },
        h("span", { class: "art" }, h("img", { src: meta.heroes[r.hero_id].card, alt: "", loading: "lazy" })),
        nameArt(meta, r.hero_id)),
      h("span", { class: "hstats" },
        h("span", { class: "won" }, `${pct(r.win_rate)} won`),
        h("span", {}, `${r.games} games`)))));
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
  const tab = HERO_TABS.some(([k]) => k === params.get("tab")) ? params.get("tab") : "styles";
  const link = (changes) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) { if (v) next.set(k, v); else next.delete(k); }
    const q = next.toString();
    return `#/heroes/${heroId}${q ? `?${q}` : ""}`;
  };
  const back = h("a", { class: "back", href: `#/heroes${topParam(top)}` }, "All heroes");
  const toggle = h("div", { class: "chips" },
    h("a", { class: "chip", href: link({ top: "" }), "aria-current": !top ? "true" : null }, "Everyone"),
    h("a", { class: "chip", href: link({ top: "1" }), "aria-current": top ? "true" : null }, "Leaderboard players"));

  if (!d.games) {
    view.replaceChildren(back, h("h1", {}, name), h("div", { style: { margin: "1rem 0" } }, toggle),
      h("p", { class: "empty" }, `No games with ${name} for ${audience(top)} yet.`));
    return null;
  }

  const lanes = Object.entries(d.lanes);
  const [mainLane, mainLaneN] = lanes[0] ?? ["–", 0];
  const head = heroBanner(meta, heroId, {
    back,
    after: [
      h("div", { class: "filters", style: { marginTop: "1.1rem" } }, toggle, h("a", { class: "back", style: { margin: 0 }, href: `#/pro?hero=${heroId}` }, `Matches with ${name}`)),
      h("dl", { class: "stats" },
        stat("Games", d.games.toLocaleString()),
        stat("Win rate", pct(d.win_rate)),
        stat("Usual lane", `${mainLane} ${pct(mainLaneN / d.games)}`),
        stat("Leaves lane", d.left_lane_min != null ? `~${d.left_lane_min} min` : "–",
          "Median first minute after 2:00 spent mostly in the jungle or another lane"),
        stat("Jungle souls by 10:00", pct(d.jungle_souls_10), "Share of creep souls that came from neutral camps")),
    ],
  });
  const tabBar = tabs(HERO_TABS, tab, (k) => link({ tab: k === "styles" ? "" : k }));

  const stylesSection = playstylesSection(styles, meta, name);

  let Plot = null;
  try { Plot = await loadPlot(); } catch (err) { console.error(err); }
  const chartFallback = h("p", { class: "error" }, "Charts need the Observable Plot library from jsdelivr.net, which didn't load. Check the connection and reload.");

  // movement: where they stand, or what they are doing
  const zones = meta.zones;
  const zoneColors = zones.map((z) => cssVar(ZONE_VARS[z]));
  const acts = ACTIVITY_ORDER;
  const actColors = acts.map(activityColor);
  const actCurve = (d.activity_curve ?? []).map((r) => ({ ...r, zone: ACTIVITY_LABEL[r.activity] }));
  const actLabels = acts.map((a) => ACTIVITY_LABEL[a]);
  const views = {
    what: actCurve.length && Plot ? h("div", {},
      h("div", { class: "legend", style: { marginBottom: "0.4rem" } }, actLabels.map((z, i) => h("span", {}, swatch(actColors[i]), z))),
      h("div", { class: "chart" }, movementChart(Plot, actCurve, actLabels, actColors))) : h("p", { class: "empty" }, "No activity data yet: run `deadlock-helper build`."),
    where: !d.curve.length ? h("p", { class: "empty" }, "Not enough games with position data to draw this yet.")
      : Plot ? h("div", {},
        h("div", { class: "legend", style: { marginBottom: "0.4rem" } }, zones.map((z, i) => h("span", {}, swatch(zoneColors[i]), z))),
        h("div", { class: "chart" }, movementChart(Plot, d.curve, zones, zoneColors))) : chartFallback,
  };
  const holder = h("div", {}, views.what);
  const viewToggle = segmented([["what", "What they were doing"], ["where", "Where they were"]], "what", (v) => {
    holder.replaceChildren(views[v]);
    for (const b of viewToggle.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.textContent === (v === "what" ? "What they were doing" : "Where they were")));
  }, "Chart");
  const movement = h("section", {},
    h("p", { class: "lede" }, `Share of each game minute across ${d.games} games. "What" sorts each second into fighting, farming, `,
      "pushing, moving or idle; \"in lane, no fight\" is time in a lane between fights and last hits."),
    h("div", { style: { margin: "0.4rem 0 0.8rem" } }, viewToggle),
    holder);

  // items
  const timingRows = d.items.filter((i) => i.rate >= 0.12 && meta.items[i.item_id]).sort((a, b) => a.median_min - b.median_min).slice(0, 30);
  const itemsSection = h("section", { class: "section" },
    h("p", { class: "lede" },
      "Dot = median purchase time, sized by how many buy it. Line = middle half of purchase times. Items bought by at least 12% of players."),
    slotLegend(),
    Plot && timingRows.length ? h("div", { class: "chart" }, itemTimeline(Plot, timingRows, meta)) : (Plot ? null : chartFallback),
    d.invest ? h("div", { style: { marginTop: "1.4rem" } },
      h("h3", { class: "sub" }, "Investment: reaching 4,800 in a category"),
      h("p", { class: "small muted", style: { margin: "0 0 0.6rem", maxWidth: "70ch" } },
        "The shop gives a bonus for the souls you have in items of each category, and it jumps at 4,800: weapon damage goes from +18% to +46%, health from +20% to +38%, spirit power from +19 to +38. Selling an item takes its share away."),
      investCards(d.invest)) : null,
    h("details", { style: { marginTop: "1rem" } },
      h("summary", { style: { cursor: "pointer", color: "var(--bone-2)" } }, `All ${d.items.length} items as a table`),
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
  const panes = { players: () => topPlayersSection(heroId, meta, name), styles: () => stylesSection, items: () => itemsSection, movement: () => movement, counters: () => counters,
    builds: () => buildsSection(heroId, meta, name), lanes: () => lanesSection(heroId, meta, name, top) };
  view.style.setProperty("--hero", meta.heroes[heroId]?.color ?? "");
  view.replaceChildren(head, tabBar, panes[tab]());
  if (tab === "counters" && opponents.length) loadCounters(vsSelect.value);
  return null;
}

function stat(label, value, tip = null) {
  return h("div", { "data-tip": tip }, h("dt", {}, label), h("dd", {}, value));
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
      Plot.ruleX(minutes, Plot.pointerX({ x: "minute", stroke: cssVar("--bone"), strokeWidth: 1 })),
      Plot.tip(minutes, Plot.pointerX({
        x: "minute", y: () => 1, frameAnchor: "top",
        title: (r) => [`Minute ${r.minute} (${r.n} games)`, ...zones.slice().reverse().map((z) => `${z}: ${pct(r[z])}`)].join("\n"),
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
  const section = h("section", {});
  if (!data.styles?.length) {
    section.append(h("p", { class: "muted" }, "Not enough games to tell playstyles apart yet."));
    return section;
  }
  section.append(h("p", { class: "lede", style: { marginBottom: "1.6rem" } },
    `${heroNameText} games grouped by what players did: items, ability focus, damage type, movement and where their souls came from. ` +
    "Families are the main split, variants are differences inside a family. Win rates are descriptive: a style's players may simply be better."));
  const abilityName = (n) => data.ability_names?.[Number(n) - 1] ?? `ability ${n}`;
  const minutes = (s) => (s == null ? "–" : clock(s));
  const icons = (list) => h("div", { class: "icons" }, list.map((x) =>
    itemIcon(meta, x.item_id, `${meta.items[x.item_id]?.name ?? x.item_id}\n${pct(x.rate)} buy it${x.median_s != null ? `, median ${clock(x.median_s)}` : ""}`)));
  const byIndex = Object.fromEntries(data.styles.map((s) => [s.index, s]));
  const families = data.families?.length ? data.families : [{ name: "Styles", share: 1, games: data.games, win_rate: null, styles: data.styles.map((s) => s.index) }];
  const card = (s) => {
    const p = s.plan;
    const order = s.ability_order[0];
    return h("article", { class: "style-card" },
      s.variant && s.variant !== "main" ? h("h3", {}, s.variant[0].toUpperCase() + s.variant.slice(1)) : null,
      h("div", { class: "meta" },
        h("span", {}, `${pct(s.share)} of games (${s.games})`),
        h("span", {}, `${pct(s.win_rate)} won `, rateRange(s.win_rate_ci, s.games)),
        h("span", { "data-tip": "Share of spending by 20:00" },
          `${pct(s.spend.weapon)} weapon, ${pct(s.spend.vitality)} vitality, ${pct(s.spend.spirit)} spirit`)),
      s.signature.length ? h("div", { class: "row" }, h("span", {}, "Stands out"), icons(s.signature)) : null,
      h("div", { class: "row" }, h("span", {}, "Early (0–10)"), s.core.early.length ? icons(s.core.early) : h("span", { class: "muted" }, "–")),
      h("div", { class: "row" }, h("span", {}, "Mid (10–20)"), s.core.mid.length ? icons(s.core.mid) : h("span", { class: "muted" }, "–")),
      h("div", { class: "row" }, h("span", {}, "Late (20+)"), s.core.late.length ? icons(s.core.late) : h("span", { class: "muted" }, "–")),
      h("div", { class: "row" }, h("span", {}, "Abilities"),
        h("span", {}, `Most points by 15:00 into ${s.ability_focus.name ?? abilityName(s.ability_focus.slot)}`,
          order ? `. First upgrades: ${[...order.order].map(abilityName).join(" → ")}` : "")),
      h("dl", { class: "plan" },
        h("div", {}, h("dt", {}, "Leaves lane"), h("dd", {}, minutes(p.left_lane_s))),
        h("div", {}, h("dt", {}, "Souls at 10:00"), h("dd", {}, p.nw_10 != null ? souls(p.nw_10) : "–")),
        h("div", {}, h("dt", {}, "First 3.2k item"), h("dd", {}, minutes(p.first_3200_s))),
        h("div", {}, h("dt", {}, "Jungle, 0–10"), h("dd", {}, pct(p.jungle_0_10))),
        h("div", {}, h("dt", {}, "Other lanes, 10–20"), h("dd", {}, pct(p.other_lane_10_20))),
        h("div", {}, h("dt", {}, "At objectives"), h("dd", {}, pct(p.objective_presence)))),
      s.builds.length ? h("div", { class: "row" }, h("span", {}, "In-game builds"),
        h("ul", { class: "style-builds" }, s.builds.map((b) => h("li", {},
          h("a", { href: `#/builds/${b.build_id}`, title: b.name }, b.name),
          h("span", { class: "n" }, `${b.players} players`))))) : null,
      s.examples.length ? h("div", { class: "row" }, h("span", {}, "Replays"),
        h("span", { class: "actions" }, s.examples.map((e, i) =>
          h("a", { class: "chip", href: `#/match/${e.match_id}?t=${Math.max(0, (e.left_lane_s ?? 300) - 20)}&slot=${e.player_slot}` }, `Game ${i + 1}`)))) : null);
  };
  for (const fam of families) {
    section.append(h("div", { class: "family" },
      h("div", { class: "family-head" },
        h("h2", {}, fam.name),
        h("div", { class: "meta" }, h("span", {}, `${pct(fam.share)} of games`), fam.win_rate != null ? h("span", {}, `${pct(fam.win_rate)} won `, rateRange(fam.win_rate_ci, fam.games)) : null,
          h("span", {}, fam.styles.length > 1 ? `${fam.styles.length} variants` : "one main variant"))),
      h("div", { class: "style-grid" }, fam.styles.map((i) => byIndex[i]).filter(Boolean).map(card))));
  }
  return section;
}


// ------------------------------------------------------------------ top players tab
const TRAIT_FMT = { souls: (v) => souls(v), pct: (v) => pct(v), time: (v) => clock(v), count: (v) => (Math.round(v * 10) / 10).toString(), number: (v) => Math.round(v).toLocaleString() };

function topPlayersSection(heroId, meta, heroNameText) {
  const body = h("div", {}, h("p", { class: "loading" }, "Loading players…"));
  let order = "rank";
  let data = null;
  const render = () => {
    const list = [...data.players].sort((a, b) => order === "rank" ? (a.rank - b.rank) : (b.score - a.score)).slice(0, 10);
    body.replaceChildren(h("ol", { class: "top-players" }, list.map((p) => {
      const trait = (t) => h("li", {}, h("b", {}, t.label), ` ${TRAIT_FMT[t.unit](t.value)}`, h("span", { class: "muted" }, ` (typical ${TRAIT_FMT[t.unit](t.typical)})`));
      return h("li", { class: "tp-card" },
        h("div", { class: "tp-head" },
          h("div", {},
            h("h3", {}, p.name ?? `Player ${p.account_id}`),
            h("div", { class: "small muted" }, `#${p.rank} ${p.region ?? ""} leaderboard`)),
          h("div", { class: "tp-stats" },
            h("span", {}, h("b", {}, p.games), " games"),
            h("span", {}, h("b", {}, pct(p.win_rate)), " won ", rateRange(p.win_rate_ci, p.games)))),
        p.style ? h("p", { class: "small" }, "Mostly ", h("b", {}, p.style), ` (${pct(p.style_share)} of games)`,
          p.build ? [", build ", h("a", { href: `#/builds/${p.build.build_id}` }, p.build.name), ` (${p.build.games} games)`] : null) : null,
        p.traits.length ? h("ul", { class: "tp-traits small" }, p.traits.map(trait)) : h("p", { class: "small muted" }, "Plays close to the typical numbers for this hero."),
        p.signature.length ? h("div", { class: "tp-sig" }, h("span", { class: "small muted" }, "Buys more than others"),
          h("div", { class: "icons" }, p.signature.map((x) => itemIcon(meta, x.item_id,
            `${meta.items[x.item_id]?.name}: in ${pct(x.rate)} of their games (${pct(x.hero_rate)} for others), median ${clock(x.median_s)}`)))) : null,
        h("div", { class: "tp-links small" },
          h("a", { href: `#/player/${p.account_id}` }, "Their games"),
          p.recent.map((g, i) => h("a", { class: "chip", href: `#/match/${g.match_id}?slot=${g.player_slot}` }, `Replay ${i + 1}${g.won ? ", won" : ""}`))));
    })));
  };
  const toggle = segmented([["rank", "By ladder rank"], ["score", "By results on this hero"]], order, (v) => {
    order = v;
    for (const b of toggle.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.textContent === (v === "rank" ? "By ladder rank" : "By results on this hero")));
    if (data) render();
  }, "Order");
  api(`/api/heroes/${heroId}/top-players`).then((d) => {
    data = d;
    if (!d.players.length) { body.replaceChildren(h("p", { class: "empty" }, `No leaderboard player has ${d.min_games ?? 6}+ games on ${heroNameText} in our data yet.`)); return; }
    render();
  }).catch((err) => body.replaceChildren(h("p", { class: "error" }, `Couldn't load players: ${err.message}`)));
  return h("section", {},
    h("p", { class: "lede", style: { marginBottom: "0.8rem" } },
      `Leaderboard players with 6+ ${heroNameText} games in our data, and what stands out in how they play it compared with everyone else on ${heroNameText}. ` +
      "Ladder rank is per region and for the player overall, not for this hero; \"results on this hero\" pulls each win rate toward the hero's average so a few lucky games can't top the list."),
    h("div", { style: { margin: "0 0 1rem" } }, toggle),
    body);
}

// ------------------------------------------------------------------ builds tab
function buildsSection(heroId, meta, heroNameText) {
  const section = h("section", {},
    h("p", { class: "lede", style: { marginBottom: "1.2rem" } },
      `Published in-game builds that ${heroNameText} players picked in these matches, with how those games went. Open one to see its item plan, author notes and what its players actually bought.`));
  const body = h("div", {}, h("p", { class: "loading" }, "Loading builds…"));
  section.append(body);
  api(`/api/heroes/${heroId}/builds`).then((rows) => {
    if (!rows.length) {
      body.replaceChildren(h("p", { class: "empty" }, "No published builds used often enough yet. Run deadlock-helper builds after collecting more matches."));
      return;
    }
    body.replaceChildren(h("div", { class: "build-rows" }, rows.map((b) =>
      h("a", { class: "build-row", href: `#/builds/${b.build_id}` },
        h("span", { class: "bname" }, b.name, h("div", { class: "bid" }, `ID ${b.build_id}`)),
        h("span", { class: "icons hide-sm" }, b.items.slice(0, 8).map((i) => itemIcon(meta, i))),
        h("span", {}, h("div", { class: "big" }, b.games), h("div", { class: "small muted" }, "games")),
        h("span", {}, h("div", { class: "big" }, pct(b.win_rate)), h("div", { class: "small muted" }, "won ", rateRange(b.win_rate_ci, b.games))),
        h("span", { class: "small muted hide-sm" }, b.style ? `Mostly ${b.style}` : "")))));
  }).catch((err) => body.replaceChildren(h("p", { class: "error" }, `Couldn't load builds: ${err.message}`)));
  return section;
}

// ------------------------------------------------------------------ lane matchups
const LANE_COMPARE = {
  last_hit_rate_10: ["Last hits / troopers by 10:00", "pct"], deaths_0_10: ["Deaths before 10:00", "count"],
  jungle_0_10: ["Time in jungle, 0–10 min", "pct"], left_lane_s: ["Left lane at", "time"], hero_damage_per_min: ["Hero damage per minute", "num"],
};

function lanesSection(heroId, meta, name, top) {
  const body = h("div", {}, h("p", { class: "loading" }, "Reading lanes…"));
  const detail = h("div", { class: "lane-detail" });
  const signed = (v) => (v == null ? "–" : `${v >= 0 ? "+" : "−"}${souls(Math.abs(v))}`);
  api(`/api/heroes/${heroId}/lanes${topParam(top)}`).then((d) => {
    if (!d.matchups.length) { body.replaceChildren(h("p", { class: "empty" }, "Not enough games to compare lanes yet.")); return; }
    const o = d.overall;
    const open = (r) => loadDetail(r.enemy);
    body.replaceChildren(
      h("p", { class: "lede", style: { marginBottom: "1.2rem" } }, `How the first 10 minutes go for ${name} against each hero it meets in lane. A lane counts as won when ${name} has more souls than its lane opponents at 10:00. Overall ${name} wins ${pct(o.lane_won)} of lanes, median ${signed(o.lane_diff)} souls.`),
      h("div", { class: "lanes-layout" },
        h("section", { class: "window" },
          h("header", { class: "window-title" }, h("h3", {}, "Lane opponents"), h("small", {}, "Hardest first. Click a row for details")),
          h("div", { class: "window-body table-scroll", style: { padding: 0 } }, sortableTable([
            { key: "enemy", label: "Opponent", sort: (r) => heroName(meta, r.enemy),
              render: (r) => h("span", { class: "item-cell" }, heroIcon(meta, r.enemy, { small: true }), heroName(meta, r.enemy)) },
            { key: "games", label: "Games", num: true },
            { key: "lane_won_adj", label: "Lanes won", num: true,
              render: (r) => h("span", { class: `lane-won ${r.lane_won_adj < o.lane_won - 0.05 ? "down" : r.lane_won_adj > o.lane_won + 0.05 ? "up" : ""}`,
                "data-tip": `${pct(r.lane_won)} in ${r.games} games (95% range ${pct(r.lane_won_ci?.[0])}–${pct(r.lane_won_ci?.[1])}); shown pulled toward ${pct(o.lane_won)} (all lanes) because samples are small` }, pct(r.lane_won_adj)) },
            { key: "lane_diff", label: "Souls at 10:00", num: true, render: (r) => h("span", { "data-tip": "Median souls ahead of (or behind) the lane opponents at 10:00" }, signed(r.lane_diff)) },
            { key: "deaths_0_10", label: "Deaths by 10:00", num: true, render: (r) => r.deaths_0_10.toFixed(1) },
            { key: "win_rate", label: "Game won", num: true, render: (r) => pct(r.win_rate) },
          ], d.matchups, { sortKey: "lane_won_adj", desc: false, onRowClick: open }))),
        detail));
    loadDetail(d.matchups[0].enemy);
  }).catch((err) => body.replaceChildren(h("p", { class: "error" }, `Couldn't read lanes: ${err.message}`)));

  async function loadDetail(enemy) {
    detail.replaceChildren(h("p", { class: "loading" }, "Comparing…"));
    const d = await api(`/api/heroes/${heroId}/lanes/${enemy}${topParam(top)}`);
    const vsName = heroName(meta, enemy);
    const items = d.items.filter((i) => i.diff >= 0.04 && i.z >= 1.5 && meta.items[i.item_id]).slice(0, 6);
    const wl = d.won_lanes;
    detail.replaceChildren(h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, `${name} vs ${vsName} in lane`), h("small", {}, `${d.games} games`)),
      h("div", { class: "window-body" },
        h("h4", { class: "mini" }, "Bought before 10:00 more often in this lane"),
        items.length ? h("div", { class: "shop-row" }, items.map((i) => shopCard(meta, {
          item_id: i.item_id, caption: `${pct(i.rate_vs)} vs ${pct(i.rate_other)}`,
          tip: `${pct(i.rate_vs)} of ${name} players buy it before 10:00 against ${vsName}, ${pct(i.rate_other)} in other lanes${i.t != null ? `\nmedian ${clock(i.t)}` : ""}`,
        }))) : h("p", { class: "muted small" }, "Nothing stands out: early items are about the same as in other lanes."),
        wl ? [h("h4", { class: "mini", style: { marginTop: "1.2rem" } }, `Lanes won (${wl.won}) vs lost (${wl.lost}) against ${vsName}`),
          h("table", { class: "targets" },
            h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "Won"), h("th", {}, "Lost"))),
            h("tbody", {}, wl.compare.filter((c) => LANE_COMPARE[c.key]).map((c) => h("tr", {},
              h("td", {}, LANE_COMPARE[c.key][0]),
              h("td", {}, h("b", {}, fmtV(c.won, LANE_COMPARE[c.key][1]))), h("td", {}, fmtV(c.lost, LANE_COMPARE[c.key][1]))))))]
          : h("p", { class: "muted small", style: { marginTop: "1rem" } }, "Too few games to compare won and lost lanes."))));
  }
  return h("section", {}, body);
}

function fmtV(v, unit) {
  if (v == null) return "–";
  if (unit === "pct") return pct(v);
  if (unit === "time") return clock(v);
  if (unit === "count") return v.toFixed(1);
  return Math.round(v).toLocaleString();
}
