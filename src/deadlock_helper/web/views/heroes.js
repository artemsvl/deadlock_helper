// Hero grid and hero detail: movement by minute, item timings, buys against an enemy.
import { heroShootingSection } from "./shooting.js";
import { ranksSection } from "./heroranks.js";
import { abilityBody, abilityIcon, ACTIVITY_LABEL, ACTIVITY_ORDER, activityColor, api, clock, investCards, itemTimeline, slotLegend, cssVar, getMeta, h, heroBanner, heroIcon, heroName, heroVars, itemIcon, loadPlot, nameArt, pct, plotStyle, rateRange, segmented, shopCard, SLOT_VARS, souls, sortableTable, swatch, tabs, tilt, ZONE_VARS } from "../ui.js";

// "1123" -> [["1", 2], ["2", 1], ["3", 1]]: consecutive points into the same ability, merged
const runs = (seq) => seq.reduce((acc, x) => (acc.length && acc.at(-1)[0] === x ? acc.at(-1)[1]++ : acc.push([x, 1]), acc), []);


const SORTS = [
  ["games", "Most played", (r) => r.games],
  ["win_rate", "Highest win rate", (r) => r.win_rate],
  ["name", "Name", null],
];
// measured traits (analysis.hero_traits): top quarter of heroes for each
const TRAITS = {
  hard_cc: ["Hard CC", "Puts the most stun, silence, sleep, root and similar CC on enemies (top quarter of heroes)"],
  sustain: ["Sustain", "Heals the most per minute, itself or allies (top quarter of heroes)"],
  frontline: ["Tanky", "Takes the most damage and builds the most vitality (top quarter of heroes)"],
  early_jungle: ["Early jungler", "Spends the most of the first 10 minutes in the jungle (top quarter of heroes)"],
};
const BUILD = {
  gun: ["Gun", "Players build mostly weapon items"], hybrid: ["Hybrid", "Players split weapon and spirit items"],
  spirit: ["Spirit", "Players build mostly spirit items"],
};
const GROUPS = [["role", "Role"], ["farm", "Farm priority"], ["type", "Valve type"], ["build", "Gun / spirit"], ["none", "No groups"]];
// measured from our matches (analysis.hero_traits)
const FARM = {
  core: ["Core", "Usually one of the team's two richest players: gets farm priority"],
  flex: ["Flex", "Middle farm priority"],
  support: ["Low farm", "Rarely among the team's two richest: plays off little farm"],
};
const ROLE_PLURAL = { "Late carry": "Late carries", "Off carry": "Off carries", Frontliner: "Frontliners", Support: "Supports", Pick: "Picks" };
const LANE = { mid: ["Mid lane", "Lanes in the middle lane (Broadway) more often than a third of the time"],
  side: ["Side lane", "Lanes in a side lane (York or Greenwich) more often than usual"] };
// Valve's hero types, in the order the hero select shows them, with what each means in play
const TYPES = [
  ["assassin", "Assassins", "Mobile damage dealers who pick off isolated targets"],
  ["marksman", "Marksmen", "Ranged damage, mostly from the gun"],
  ["mystic", "Mystics", "Spirit damage, area control and utility"],
  ["brawler", "Brawlers", "Close-range frontliners and initiators"],
  ["healer", "Healers", "Keep teammates alive; heals, barriers and saves"],
];
const TYPE_ONE = { assassin: "Assassin", marksman: "Marksman", mystic: "Mystic", brawler: "Brawler", healer: "Healer" };
const typeLabel = (t) => TYPE_ONE[t] ?? t ?? "";

const HERO_TABS = [["styles", "Playstyles"], ["ranks", "By rank"], ["abilities", "Abilities"], ["players", "Top players"], ["builds", "Builds"], ["lanes", "Lanes"], ["items", "Item timings"], ["movement", "Movement"], ["shooting", "Shooting"], ["counters", "Against enemies"]];
const audience = (top) => (top ? "leaderboard players" : "players in these matches");
const topParam = (top) => (top ? "?top=1" : "");

// ------------------------------------------------------------------ grid
export async function renderHeroes(view, params) {
  const meta = await getMeta();
  const top = params.get("top") === "1";
  const sort = params.get("sort") ?? "games";
  const group = params.get("group") ?? "role";
  const want = new Set((params.get("tags") ?? "").split(",").filter(Boolean));
  const all = (await api(`/api/heroes?top=${top}`)).filter((r) => meta.heroes[r.hero_id]);

  const href = (changes) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) { if (v) next.set(k, v); else next.delete(k); }
    return `#/heroes?${next}`;
  };
  const chip = (label, active, changes, tip = null) => h("a", { class: "chip", href: href(changes), "aria-current": active ? "true" : null, "data-tip": tip }, label);
  const [, , sortFn] = SORTS.find(([k]) => k === sort) ?? SORTS[0];
  const byName = (a, b) => heroName(meta, a.hero_id).localeCompare(heroName(meta, b.hero_id));
  for (const r of all) r.type = meta.heroes[r.hero_id]?.type;
  const rows = all.filter((r) => [...want].every((t) => (r.traits ?? []).includes(t) || r.damage === t || r.type === t
    || (r.roles ?? []).includes(t) || r.farm === t || r.lane === t))
    .sort(sortFn ? (a, b) => (sortFn(b) ?? -1) - (sortFn(a) ?? -1) || byName(a, b) : byName);

  const toggleTag = (t) => { const n = new Set(want); if (n.has(t)) n.delete(t); else n.add(t); return { tags: [...n].join(",") }; };
  const tagChips = (r) => {
    const hm = meta.heroes[r.hero_id] ?? {};
    const pctTip = r.top2_share != null ? ` (top-2 earner in ${pct(r.top2_share)} of games)` : "";
    return h("span", { class: "htags" },
      (r.roles ?? []).map((x, i) => h("span", { class: `htag community${i ? " second" : ""}`, "data-tip": `${meta.roles?.about?.[x] ?? x}. ${meta.roles?.source ?? ""}` }, x)),
      r.farm ? h("span", { class: `htag farm-${r.farm}`, "data-tip": `${FARM[r.farm][1]}${pctTip} (measured)` }, FARM[r.farm][0]) : null,
      r.lane ? h("span", { class: "htag", "data-tip": `${LANE[r.lane][1]}: ${pct(r.mid_share)} of games in the middle lane (measured)` }, LANE[r.lane][0]) : null,
      r.damage ? h("span", { class: `htag dmg-${r.damage}`, "data-tip": `${BUILD[r.damage][1]} (measured)` }, BUILD[r.damage][0]) : null,
      (r.traits ?? []).map((t) => h("span", { class: "htag", "data-tip": `${TRAITS[t]?.[1]} (measured)` }, TRAITS[t]?.[0] ?? t)),
      (hm.tags ?? []).slice(0, 1).map((x) => h("span", { class: "htag role", "data-tip": `Valve's hero-card tags: ${(hm.tags ?? []).join(", ")}` }, x)));
  };
  const complexity = (n) => n ? h("span", { class: "cx", "data-tip": `Valve complexity ${n} of 4: how demanding the kit is, not how strong` }, "●".repeat(n) + "○".repeat(Math.max(0, 4 - n))) : null;
  const card = (r, i) => h("a", { class: "hero-card", href: `#/heroes/${r.hero_id}${topParam(top)}`, "aria-label": heroName(meta, r.hero_id) },
    h("span", { class: "tile", style: { ...heroVars(meta, r.hero_id), "--tilt": tilt(i) } },
      h("span", { class: "art" }, h("img", { src: meta.heroes[r.hero_id].card, alt: "", loading: "lazy" })),
      nameArt(meta, r.hero_id)),
    h("span", { class: "hstats" }, h("span", { class: "won" }, `${pct(r.win_rate)} won`), h("span", {}, `${r.games} games`),
      complexity(meta.heroes[r.hero_id]?.complexity)),
    tagChips(r));

  const roleNames = (meta.roles?.order ?? []).filter((k) => all.some((r) => (r.roles ?? [])[0] === k));
  const go = (changes) => { location.hash = href(changes); };
  const activeGroup = roleNames.length ? group : group === "role" ? "type" : group;
  const select = (label, value, options, onChange) => h("label", { class: "hc-select" }, h("span", {}, label),
    h("select", { onchange: (e) => onChange(e.target.value) }, options.map(([k, text]) => h("option", { value: k, selected: k === value }, text))));
  // one filter pill: styled like the matching tag on the hero cards
  const pill = (key, label, tip) => h("a", { class: "chip sm", href: href(toggleTag(key)), "aria-pressed": String(want.has(key)), "data-tip": tip }, label);
  const fgroup = (label, children) => h("div", { class: "fgroup" }, h("h3", { class: "flabel" }, label), h("div", { class: "fpills" }, children));
  const head = h("div", { class: "heroes-head" },
    h("h1", {}, "Heroes"),
    h("p", { class: "lede" }, `How ${audience(top)} play each hero: roles, abilities, playstyles, builds.`));
  // filter sidebar: view settings first, then filters; folds into a collapsible block on phones
  const sideBody = [
    fgroup("Players", segmented([["all", "Everyone"], ["top", "Leaderboard"]], top ? "top" : "all", (v) => go({ top: v === "top" ? "1" : "" }), "Players")),
    h("div", { class: "fgroup two" },
      h("label", {}, h("span", { class: "flabel" }, "Group by"),
        h("select", { onchange: (e) => go({ group: e.target.value === "role" ? "" : e.target.value }) },
          GROUPS.filter(([k]) => k !== "role" || roleNames.length).map(([k, text]) => h("option", { value: k, selected: k === activeGroup }, text)))),
      h("label", {}, h("span", { class: "flabel" }, "Sort"),
        h("select", { onchange: (e) => go({ sort: e.target.value === "games" ? "" : e.target.value }) },
          SORTS.map(([k, text]) => h("option", { value: k, selected: k === sort }, text))))),
    h("div", { class: "fsep" }, h("span", {}, `${rows.length} of ${all.length} heroes`),
      want.size ? h("a", { class: "fclear", href: href({ tags: "" }) }, "Clear filters") : null),
    roleNames.length ? fgroup("Role", roleNames.map((k) => pill(k, k, meta.roles?.about?.[k]))) : null,
    fgroup("Farm priority", Object.entries(FARM).map(([k, [label, tip]]) => pill(k, label, tip))),
    fgroup("Build", Object.entries(BUILD).map(([k, [label, tip]]) => pill(k, label, tip))),
    fgroup("Lane", Object.entries(LANE).map(([k, [label, tip]]) => pill(k, label, tip))),
    fgroup("Traits", Object.entries(TRAITS).map(([k, [label, tip]]) => pill(k, label, tip))),
  ];
  const sidebar = h("aside", { class: "heroes-side" },
    h("details", { class: "side-fold", open: matchMedia("(min-width: 900px)").matches || want.size > 0 },
      h("summary", {}, "Filters", want.size ? h("span", { class: "muted" }, ` (${want.size})`) : null), sideBody));
  if (!all.length) {
    view.replaceChildren(head, h("p", { class: "empty" }, "No hero data yet. Build some matches first."));
    return null;
  }
  const mode = roleNames.length ? group : group === "role" ? "type" : group;
  let sections;
  if (mode === "none") sections = [[null, rows]];
  else if (mode === "build") sections = ["gun", "hybrid", "spirit"].map((k) => [BUILD[k][0], rows.filter((r) => r.damage === k), BUILD[k][1]]);
  else if (mode === "farm") sections = Object.entries(FARM).map(([k, [label, tip]]) => [label, rows.filter((r) => r.farm === k), tip]);
  else if (mode === "type") sections = TYPES.map(([k, label, tip]) => [label, rows.filter((r) => r.type === k), tip]);
  else sections = roleNames.map((k) => [ROLE_PLURAL[k] ?? k, rows.filter((r) => (r.roles ?? [])[0] === k), meta.roles?.about?.[k]]);
  let i = 0;
  const body = sections.filter(([, list]) => list.length).map(([title, list, about]) => h("section", { class: "hero-group" },
    title ? h("h2", { class: "hero-group-title" }, title, h("span", { class: "muted small" }, ` ${list.length}`),
      about ? h("span", { class: "about" }, about) : null) : null,
    h("div", { class: "hero-grid" }, list.map((r) => card(r, i++)))));
  view.replaceChildren(head, h("div", { class: "heroes-layout" }, sidebar,
    h("div", { class: "heroes-main" }, rows.length ? body : h("p", { class: "empty" }, "No hero has all of these tags. Clear a filter."))));
  return null;
}

// ------------------------------------------------------------------ detail
// Valve's type, complexity and hero-card tags, plus its one-line role blurb
function heroIdentity(meta, heroId, measured = null) {
  const hm = meta.heroes[heroId] ?? {};
  if (!hm.type) return null;
  return h("div", { class: "hero-identity" },
    (hm.roles ?? []).map((x, i) => h("span", { class: `htag community${i ? " second" : ""}`, "data-tip": `${meta.roles?.about?.[x] ?? x}. ${meta.roles?.source ?? ""}` }, x)),
    h("span", { class: "htag role", "data-tip": "Valve's hero type" }, typeLabel(hm.type)),
    hm.complexity ? h("span", { class: "cx", "data-tip": `Valve complexity ${hm.complexity} of 4: how demanding the kit is, not how strong` },
      "●".repeat(hm.complexity) + "○".repeat(Math.max(0, 4 - hm.complexity))) : null,
    (hm.tags ?? []).map((t) => h("span", { class: "htag" }, t)),
    hm.gun ? h("span", { class: "htag", "data-tip": "Weapon type" }, hm.gun) : null,
    measured?.farm ? h("span", { class: `htag farm-${measured.farm}`, "data-tip": `${FARM[measured.farm][1]} (top-2 earner in ${pct(measured.top2_share)} of games)` }, FARM[measured.farm][0]) : null,
    measured?.lane ? h("span", { class: "htag", "data-tip": `${pct(measured.mid_share)} of games in the middle lane` }, LANE[measured.lane][0]) : null,
    hm.blurb ? h("span", { class: "blurb" }, hm.blurb) : null);
}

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
      heroIdentity(meta, heroId, d.traits),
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

  const stylesSection = playstylesSection(styles, meta, name, heroId);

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
  const panes = { abilities: () => abilitiesSection(heroId, meta, name, d.ability_usage), players: () => topPlayersSection(heroId, meta, name), styles: () => stylesSection, items: () => itemsSection, movement: () => movement, counters: () => counters,
    builds: () => buildsSection(heroId, meta, name), lanes: () => lanesSection(heroId, meta, name, top),
    ranks: () => ranksSection(heroId, meta, name, params, link), shooting: () => heroShootingSection(heroId, meta, name) };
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
function playstylesSection(data, meta, heroNameText, heroId = null) {
  const section = h("section", {});
  if (!data.styles?.length) {
    section.append(h("p", { class: "muted" }, "Not enough games to tell playstyles apart yet."));
    return section;
  }
  section.append(h("p", { class: "lede", style: { marginBottom: "1.6rem" } },
    `${heroNameText} games grouped by what players did: items, ability focus, damage type, movement and where their souls came from. ` +
    "Families are the main split, variants are differences inside a family. Win rates are descriptive: a style's players may simply be better."));
  const abilityName = (n) => data.ability_names?.[Number(n) - 1] ?? `ability ${n}`;
  // icon + name with the ability tooltip, when the hero's abilities are known
  const abilityRef = (n) => {
    const id = meta.hero_abilities?.[heroId]?.[Number(n) - 1];
    return id && meta.abilities?.[id] ? h("span", { class: "ability-ref", "data-ability": id }, abilityIcon(meta, id, { size: 18 }), " ", meta.abilities[id].name) : null;
  };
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
        h("span", {}, `Most points by 15:00 into `,
          abilityRef(s.ability_focus.slot) ?? (s.ability_focus.name ?? abilityName(s.ability_focus.slot)),
          order ? [h("br"), "First upgrades: ", runs([...order.order]).map(([n, k], i) => [i ? h("span", { class: "seq-sep", "aria-hidden": "true" }, "→") : "",
            abilityRef(n) ?? abilityName(n), k > 1 ? h("span", { class: "seq-x" }, `×${k}`) : ""])] : null)),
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


// ------------------------------------------------------------------ abilities tab
function abilitiesSection(heroId, meta, heroNameText, usage) {
  const ids = meta.hero_abilities?.[heroId] ?? [];
  if (!ids.length) return h("p", { class: "empty" }, "No ability data for this hero.");
  const bySlot = Object.fromEntries((usage?.slots ?? []).map((u) => [u.slot, u]));
  const idOfSlot = (n) => ids[Number(n) - 1];
  const bar = (label, v, tip) => v == null ? null : h("div", { class: "row", "data-tip": tip },
    h("div", {}, label, h("div", { class: "bar" }, h("span", { style: { width: `${Math.round(v * 100)}%` } }))),
    h("b", { class: "num" }, pct(v)));
  const orders = usage?.unlock_orders?.length ? h("div", { class: "unlock-orders" },
    h("span", { class: "small muted" }, "Unlock order"),
    usage.unlock_orders.map((o) => h("span", { class: "unlock-order", "data-tip": `${pct(o.share)} of games unlock abilities in this order` },
      [...o.order].map((n, i) => [i ? h("span", { class: "arrow" }, "›") : null, abilityIcon(meta, idOfSlot(n), { size: 26 })]),
      h("span", { class: "small muted" }, ` ${pct(o.share)}`)))) : null;
  return h("section", {},
    h("p", { class: "lede", style: { marginBottom: "0.8rem" } },
      `What each of ${heroNameText}'s abilities does, and how players level them in ${usage ? usage.games.toLocaleString() : "these"} high-level games. ` +
      "Upgrades cost 1, 2 and 5 ability points (I, II, III). Hover an ability anywhere in the app to see this card."),
    orders,
    h("div", { class: "ability-grid-cards" }, ids.map((id) => {
      const a = meta.abilities?.[id];
      if (!a) return null;
      const u = bySlot[a.slot];
      return h("article", { class: `ability-card${a.slot === 4 ? " ult" : ""}` },
        h("div", { class: "itip-head" }, h("img", { src: a.icon ?? "", alt: "" }),
          h("div", {}, h("div", { class: "slot-n" }, a.slot === 4 ? "Ultimate" : `Ability ${a.slot}`), h("h3", {}, a.name),
            a.tip?.quip ? h("small", { class: "muted" }, a.tip.quip) : null)),
        abilityBody(a),
        u ? h("div", { class: "usage" },
          bar("Upgraded first", u.first_upgrade, "Share of games where this was the first ability upgraded"),
          bar("Maxed first", u.first_maxed, "Share of games where this reached tier III before any other ability"),
          bar("Points by 15:00", u.points_15, "Average share of all ability points spent on it by 15:00")) : null);
    })));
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
