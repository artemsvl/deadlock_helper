// Review tab "Shooting": where your bullet damage to heroes came from by distance, your gun's
// damage fall-off, and what the range items (Long Range, Sharpshooter, Close Quarters, Point Blank)
// added. Data: r.range from the review (bullets.py), built from the game's own counters.
import { api, clock, fmtValue, h, heroName, itemIcon, loadPlot, pct as pctTxt, plotStyle, souls, swatch } from "../ui.js";

// same categorical slots as the Souls & damage tab: you, your level, one tier up, top players
const YOU = "#e76624", LEVEL = "#338ced", TIER = "#00a888", TOP = "#d28e05";
const GUN = "#8a8578";

const metres = (v) => `${Math.round(v * 10) / 10} m`;
const bucketLabel = (b) => (b.to == null ? `${b.from}+ m` : `${b.from}–${b.to} m`);

export function shootingPane(r, meta) {
  const g = r.range;
  if (!g) {
    return h("p", { class: "muted" }, "The game didn't record shot distances for this match (older matches lack these counters).");
  }
  const box = h("div", { class: "shoot" }, h("p", { class: "loading" }, "Loading charts…"));
  loadPlot()
    .then((Plot) => {
      const W = Math.max(360, Math.round(box.clientWidth - 34));
      box.replaceChildren(...render(r, g, meta, Plot, W));
    })
    .catch((err) => box.replaceChildren(h("p", { class: "error" }, `Couldn't draw the charts: ${err.message}`)));
  return box;
}

function section(title, sub, ...body) {
  return h("section", { class: "window shoot-section" },
    h("header", { class: "window-title" }, h("h2", {}, title), sub ? h("small", {}, sub) : null),
    h("div", { class: "window-body" }, ...body));
}

function render(r, g, meta, Plot, W) {
  const byKey = Object.fromEntries(r.comparisons.map((c) => [c.key, c]));
  return [
    h("p", { class: "lede", style: { marginBottom: "1.2rem" } },
      "How far you were from the heroes you shot, as the game counts it: bullet damage to enemy heroes by distance, ",
      "and bullets fired at heroes. Distances are the game's metres."),
    gunSection(r, g, Plot, W),
    distanceSection(r, g, byKey, Plot, W),
    itemsSection(g, meta),
  ];
}

// ------------------------------------------------------------------ your gun
function gunFacts(w, rangeBonus = 0) {
  return h("ul", { class: "shoot-facts" },
    h("li", {}, h("b", {}, `Full damage up to ${metres(w.start_m)}`), `, then it drops ${w.bias === 0.5 ? "evenly " : ""}to `,
      h("b", {}, pctTxt(w.end_scale)), ` at ${metres(w.end_m)} and stays there.`),
    w.bias === 0.5 ? h("li", {}, `At ${metres((w.start_m + w.end_m) / 2)} a bullet deals about `,
      h("b", {}, pctTxt((w.start_scale + w.end_scale) / 2)), " of its damage.") : null,
    h("li", {}, `${w.bullet_damage} damage a bullet before items, ${w.clip} in a clip, headshots ×${w.headshot_mult}.`),
    rangeBonus ? h("li", {}, `Your range items push the fall-off out by ${pctTxt(rangeBonus)}: full damage to `,
      h("b", {}, metres(w.start_m * (1 + rangeBonus))), `, the floor from ${metres(w.end_m * (1 + rangeBonus))}.`) : null);
}

function gunSection(r, g, Plot, W) {
  const w = g.weapon;
  if (!w) return null;
  const facts = gunFacts(w, g.range_bonus);

  const curve = g.curve ?? [];
  const hasItems = curve.some((c) => c.items != null);
  const marks = [
    Plot.ruleY([0]),
    Plot.ruleX([w.start_m], { stroke: GUN, strokeDasharray: "3 3", strokeOpacity: 0.7 }),
    Plot.line(curve, { x: "d", y: "base", stroke: GUN, strokeWidth: 2.5 }),
  ];
  if (hasItems) marks.push(Plot.line(curve, { x: "d", y: "items", stroke: YOU, strokeWidth: 2.5 }));
  marks.push(Plot.tip(curve, Plot.pointerX({
    x: "d", y: (c) => c.items ?? c.base,
    title: (c) => `${c.d} m\nGun: ${pctTxt(c.base)} of full damage${c.items != null ? `\nWith your range items: ${pctTxt(c.items)}` : ""}`,
  })));
  const chart = Plot.plot({
    width: W, height: 240, marginLeft: 48, marginRight: 20, marginTop: 16, marginBottom: 34, style: plotStyle(),
    x: { label: "Distance to the target (m)", labelAnchor: "right", labelArrow: "none", domain: [0, 80], grid: false },
    y: { label: "Damage a bullet deals", labelArrow: "none", grid: true, domain: [0, hasItems ? Math.max(1.8, ...curve.map((c) => c.items ?? 0)) : 1.05], tickFormat: (v) => `${Math.round(v * 100)}%` },
    marks,
  });
  chart.setAttribute("aria-label", "Bullet damage by distance for this hero's gun");
  return section(`${r.player.hero}'s gun`, "fall-off from the game files", facts,
    h("div", { class: "legend small" },
      h("span", {}, swatch(GUN), "Gun alone (100% = a bullet's full damage)"),
      hasItems ? h("span", {}, swatch(YOU), `With the range items you ended with: their bonus next to the +${Math.round((g.weapon_power_end ?? 0) * 100)}% weapon damage you had from everything else`) : null),
    h("div", { class: "chart" }, chart));
}

// ------------------------------------------------------------------ distance mix
function distanceSection(r, g, byKey, Plot, W) {
  const groups = [["you", "You", YOU, g.you]];
  const ref = g.refs ?? {};
  const tierName = r.next_tier ? `One tier up` : null;
  if (ref.level) groups.push(["level", "Your level", LEVEL, ref.level.shares]);
  if (ref.tier && tierName) groups.push(["tier", tierName, TIER, ref.tier.shares]);
  if (ref.top) groups.push(["top", "Top players", TOP, ref.top.shares]);
  const rows = [];
  for (const [key, label, color, shares] of groups) {
    if (!shares) continue;
    g.buckets.forEach((b, i) => {
      if (b.from >= 100 && !groups.some(([, , , s]) => (s?.[i] ?? 0) > 0.005)) return;  // empty 100+ bucket
      rows.push({ bucket: bucketLabel(b), group: label, color, share: shares[i] });
    });
  }
  const order = g.buckets.map(bucketLabel);
  const chart = Plot.plot({
    width: W, height: 260, marginLeft: 48, marginRight: 10, marginTop: 16, marginBottom: 34, style: plotStyle(),
    fx: { label: "Distance to the hero you hit", labelAnchor: "right", domain: order.filter((o) => rows.some((x) => x.bucket === o)), padding: 0.15 },
    x: { axis: null, domain: groups.map(([, l]) => l), padding: 0.1 },
    y: { label: "Share of bullet damage", labelArrow: "none", grid: true, tickFormat: (v) => `${Math.round(v * 100)}%` },
    color: { domain: groups.map(([, l]) => l), range: groups.map(([, , c]) => c) },
    marks: [
      Plot.barY(rows, { fx: "bucket", x: "group", y: "share", fill: "group", tip: true,
        title: (d) => `${d.group}, ${d.bucket}: ${pctTxt(d.share)} of bullet damage` }),
      Plot.ruleY([0]),
    ],
  });
  chart.setAttribute("aria-label", "Share of bullet damage by distance, you and benchmark groups");

  const rowsTable = ["bullet_close_share", "bullet_far_share", "hero_accuracy", "headshot_rate"].map((k) => byKey[k]).filter(Boolean);
  const shots = g.shots ?? {};
  const table = h("table", { class: "table" },
    h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", { class: "num" }, "You"), h("th", { class: "num" }, "Your level"),
      r.next_tier ? h("th", { class: "num" }, "One tier up") : null, h("th", { class: "num" }, "Top players"))),
    h("tbody", {}, rowsTable.map((c) => h("tr", {},
      h("td", {}, c.label, c.why ? h("div", { class: "small muted" }, c.why) : null),
      h("td", { class: "num" }, h("b", {}, fmtValue(c.value, c.unit))),
      h("td", { class: "num muted" }, fmtValue(c.peer_median, c.unit)),
      r.next_tier ? h("td", { class: "num muted" }, fmtValue(c.tier_median, c.unit)) : null,
      h("td", { class: "num" }, fmtValue(c.median, c.unit))))));
  return section("Where your bullet damage came from", `${souls(g.total)} bullet damage to heroes`,
    h("div", { class: "legend small" }, groups.filter(([, , , s]) => s).map(([, label, color]) => h("span", {}, swatch(color), label))),
    h("div", { class: "chart" }, chart),
    table,
    shots.shots ? h("p", { class: "small muted shoot-note" },
      `You fired ${Math.round(shots.shots)} bullets at heroes and landed ${Math.round(shots.hits)} (${Math.round(shots.headshots)} in the head). `,
      "Damage shares are medians per group, so they don't add up to exactly 100%.") : null);
}

// ------------------------------------------------------------------ range items
function itemsSection(g, meta) {
  const items = g.items ?? [];
  const intro = h("p", { class: "small muted" },
    "Long Range and Sharpshooter add weapon damage against heroes 15 m or more away and push your fall-off out; ",
    "Close Quarters and Point Blank add weapon damage within 15 m. The estimate uses your damage by distance in each ",
    "stretch between the game's stat snapshots (every 3–5 minutes) while you owned the item, and your weapon damage bonus ",
    "at the time: a +60% bonus on top of +100% from other items adds 60/260 of the damage. ",
    "The 10–20 m bucket is split evenly at 15 m, and fall-off gains use each bucket's middle distance, so treat it as a rough figure.");
  if (!items.length) {
    return section("Range items", "none this game", intro,
      h("p", {}, "You had no item whose damage depends on distance this game."));
  }
  const kind = (i) => (i.far_bonus ? `+${Math.round(i.far_bonus * 100)}% weapon damage from ${i.far_min_m} m` :
    `+${Math.round(i.close_bonus * 100)}% weapon damage within ${i.close_max_m} m`) +
    (i.falloff_range ? `, fall-off range +${Math.round(i.falloff_range * 100)}%` : "") +
    (i.base_damage ? `, +${Math.round(i.base_damage * 100)}% weapon damage` : "");
  const table = h("table", { class: "table" },
    h("thead", {}, h("tr", {}, h("th", {}, "Item"), h("th", {}, "Owned"), h("th", { class: "num" }, "Damage in its range"),
      h("th", { class: "num" }, "Added (estimate)"), h("th", { class: "num" }, "Of your bullet damage"))),
    h("tbody", {}, items.map((i) => h("tr", {},
      h("td", {}, h("span", { class: "item-cell" }, itemIcon(meta, i.item_id), h("span", {}, h("strong", {}, i.name), h("div", { class: "small muted" }, kind(i))))),
      h("td", {}, `${clock(i.bought_s)}–${i.sold_s ? clock(i.sold_s) : "end"}`, i.sold_s ? h("div", { class: "small muted" }, "sold or upgraded") : null),
      h("td", { class: "num" }, souls(i.applies_damage)),
      h("td", { class: "num" }, h("b", {}, souls(i.added)), h("div", { class: "small muted" }, breakdown(i))),
      h("td", { class: "num" }, pctTxt(i.share_of_bullet, 1))))));
  const total = items.reduce((a, i) => a + i.added, 0);
  return section("Range items", `about ${souls(total)} damage added`, intro, table);
}

function breakdown(i) {
  const parts = [];
  if (i.bonus_damage) parts.push(`${souls(i.bonus_damage)} range bonus`);
  if (i.range_damage) parts.push(`${souls(i.range_damage)} less fall-off`);
  if (i.base_damage_added) parts.push(`${souls(i.base_damage_added)} flat bonus`);
  return parts.join(" · ");
}

// ================================================================== hero page tab
// Data: /api/heroes/<id>/shooting (server.get_hero_shooting, bullets.group_summary).
// distance buckets, nearest first: bright to dim steps of one hue (nearer = more of the gun's damage)
const RAMP = ["#7fb6f5", "#4f97ea", "#2f78d0", "#255fa6", "#1d4a80", "#163a63", "#112d4c", "#0c2138"];

export function heroShootingSection(heroId, meta, heroNameText) {
  const box = h("section", { class: "shoot" }, h("p", { class: "loading" }, "Loading…"));
  Promise.all([loadPlot(), api(`/api/heroes/${heroId}/shooting`)])
    .then(([Plot, d]) => {
      const W = Math.max(360, Math.round(box.clientWidth - 34));
      box.replaceChildren(...heroRender(d, meta, heroNameText, Plot, W));
    })
    .catch((err) => box.replaceChildren(h("p", { class: "error" }, `Couldn't load shooting data: ${err.message}`)));
  return box;
}

function groupLabel(g, meta) {
  if (g.tier != null) return (meta.ranks ?? []).find((x) => x.tier === g.tier)?.name ?? `Tier ${g.tier}`;
  return g.label;
}

function heroRender(d, meta, name, Plot, W) {
  const groups = [...(d.groups ?? []).filter((g) => g.games >= 20), ...(d.you ? [d.you] : [])];
  return [
    h("p", { class: "lede", style: { marginBottom: "1.2rem" } },
      `How far ${name} players are from the heroes they shoot, as the game counts it: bullet damage to enemy heroes by distance, `,
      "bullets fired at heroes and how many land. Ranks are each player's own rank in ranked games."),
    d.weapon ? heroGunSection(d, name, Plot, W) : null,
    groups.length ? mixSection(groups, meta, Plot, W) : h("p", { class: "empty" }, "No games with shot distances yet."),
    groups.length ? measuresSection(groups, meta) : null,
    groups.length ? heroItemsSection(groups, d, meta) : null,
  ];
}

function heroGunSection(d, name, Plot, W) {
  const w = d.weapon, c = d.curves;
  const colors = [YOU, TIER, LEVEL];
  const marks = [
    Plot.ruleY([0]),
    Plot.ruleX([15], { stroke: GUN, strokeDasharray: "2 4", strokeOpacity: 0.6 }),
    Plot.text([15], { x: (v) => v, y: 1.04, text: () => "15 m: range items switch", textAnchor: "start", dx: 4, fill: GUN, fontSize: 11 }),
    Plot.line(c.points, { x: "d", y: "base", stroke: GUN, strokeWidth: 2.5 }),
    ...c.series.map((s, i) => Plot.line(c.points, { x: "d", y: s.key, stroke: colors[i % colors.length], strokeWidth: 2 })),
    Plot.tip(c.points, Plot.pointerX({ x: "d", y: "base",
      title: (p) => [`${p.d} m`, `Gun: ${pctTxt(p.base)}`, ...c.series.map((s) => `With ${s.name}: ${pctTxt(p[s.key])}`)].join("\n") })),
  ];
  const chart = Plot.plot({
    width: W, height: 240, marginLeft: 48, marginRight: 20, marginTop: 18, marginBottom: 34, style: plotStyle(),
    x: { label: "Distance to the target (m)", labelAnchor: "right", labelArrow: "none", domain: [0, 80], grid: false },
    y: { label: "Damage a bullet deals", labelArrow: "none", grid: true, domain: [0, 1.08], tickFormat: (v) => `${Math.round(v * 100)}%` },
    marks,
  });
  chart.setAttribute("aria-label", `${name}'s bullet damage by distance`);
  const items = (d.range_items ?? []).filter((r) => r.far_bonus || r.close_bonus);
  return section(`${name}'s gun`, "fall-off from the game files", gunFacts(w),
    h("div", { class: "legend small" }, h("span", {}, swatch(GUN), "Gun alone"),
      c.series.map((s, i) => h("span", {}, swatch(colors[i % colors.length]), `${s.name}: fall-off range +${Math.round(s.falloff_range * 100)}%`))),
    h("div", { class: "chart" }, chart),
    h("p", { class: "small muted shoot-note" }, "The lines show fall-off only. On top of it: ",
      items.map((r, i) => [i ? "; " : "", h("b", {}, r.name), " ", r.far_bonus ? `+${Math.round(r.far_bonus * 100)}% weapon damage from ${r.far_min_m} m`
        : `+${Math.round(r.close_bonus * 100)}% weapon damage within ${r.close_max_m} m`, r.base_damage ? ` and +${Math.round(r.base_damage * 100)}% always` : ""]),
      ". Weapon damage bonuses add up, so +60% next to +100% from other items is 60/200 = +30% more damage."));
}

function mixSection(groups, meta, Plot, W) {
  const buckets = [["0–10 m", 0], ["10–20 m", 1], ["20–30 m", 2], ["30–40 m", 3], ["40–50 m", 4], ["50–75 m", 5], ["75+ m", 6]];
  const rows = [];
  for (const g of groups) {
    const label = groupLabel(g, meta);
    let x = 0;
    buckets.forEach(([b, i]) => {
      const v = i === 6 ? (g.shares[6] ?? 0) + (g.shares[7] ?? 0) : g.shares[i];
      rows.push({ group: label, bucket: b, x1: x, x2: x + v, v, you: g.key === "you" });
      x += v;
    });
  }
  const order = groups.map((g) => groupLabel(g, meta));
  const chart = Plot.plot({
    width: W, height: 34 + 26 * groups.length + 30, marginLeft: 150, marginRight: 20, marginTop: 10, marginBottom: 30, style: plotStyle(),
    x: { label: "Share of bullet damage to heroes", labelAnchor: "right", labelArrow: "none", domain: [0, 1], tickFormat: (v) => `${Math.round(v * 100)}%` },
    y: { label: null, domain: order, padding: 0.2 },
    color: { domain: buckets.map(([b]) => b), range: RAMP.slice(0, buckets.length) },
    marks: [
      Plot.rectX(rows, { y: "group", x1: "x1", x2: "x2", fill: "bucket", stroke: (r) => (r.you ? "#e76624" : "transparent"), strokeWidth: 1.5,
        tip: true, title: (r) => `${r.group}, ${r.bucket}: ${pctTxt(r.v)} of bullet damage` }),
      Plot.text(rows.filter((r) => r.v >= 0.07), { y: "group", x: (r) => (r.x1 + r.x2) / 2, text: (r) => pctTxt(r.v), fill: "#f3efe6", fontSize: 11 }),
    ],
  });
  chart.setAttribute("aria-label", "Bullet damage by distance for each group");
  return section("Where the bullet damage comes from", "median share by distance",
    h("div", { class: "legend small" }, buckets.map(([b], i) => h("span", {}, swatch(RAMP[i]), b))),
    h("div", { class: "chart" }, chart),
    h("p", { class: "small muted shoot-note" }, "Each bar is the median share of each distance in a group's games, scaled to 100%. Groups with fewer than 20 games are left out."));
}

function measuresSection(groups, meta) {
  const cols = [["hero_accuracy", "Accuracy on heroes", "pct"], ["bullet_close_share", "Within 20 m", "pct"],
    ["bullet_far_share", "From 40 m", "pct"], ["headshot_rate", "Headshots", "pct"], ["hero_damage_per_min", "Hero damage / min", "number"]];
  return section("Shooting by group", "medians",
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", { class: "num" }, "Games"), cols.map(([, l]) => h("th", { class: "num" }, l)))),
      h("tbody", {}, groups.map((g) => h("tr", { class: g.key === "you" ? "shoot-you" : null },
        h("td", {}, g.key === "you" ? h("b", {}, groupLabel(g, meta)) : groupLabel(g, meta)),
        h("td", { class: "num muted" }, g.games.toLocaleString()),
        cols.map(([k, , unit]) => h("td", { class: "num" }, fmtValue(g.measures?.[k], unit))))))),
    h("p", { class: "small muted shoot-note" }, "Accuracy on heroes is the game's own count of bullets fired at enemy heroes and how many landed."));
}

function heroItemsSection(groups, d, meta) {
  const ids = [...new Set(groups.flatMap((g) => (g.items ?? []).map((i) => i.item_id)))];
  if (!ids.length) return null;
  const kindOf = Object.fromEntries((d.range_items ?? []).map((r) => [r.item_id, r.far_bonus ? "far" : "close"]));
  const kinds = [...new Set(ids.map((i) => kindOf[i]))];
  return section("Range items", "who buys them, when, and what they add",
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, ""),
        ids.map((i) => h("th", { class: "num" }, h("span", { class: "item-cell" }, itemIcon(meta, i), meta.items[i]?.name ?? i))),
        kinds.map((k) => h("th", { class: "num", "data-tip": "Median, among players who bought them, of the bullet damage these items added (estimate, see the Shooting tab of a game review)" },
          k === "far" ? "Long-range items add" : "Close-range items add")))),
      h("tbody", {}, groups.map((g) => h("tr", { class: g.key === "you" ? "shoot-you" : null },
        h("td", {}, groupLabel(g, meta)),
        ids.map((i) => {
          const it = (g.items ?? []).find((x) => x.item_id === i);
          return h("td", { class: "num" }, it ? [pctTxt(it.rate), h("div", { class: "small muted" }, `at ${clock(it.median_s)}`)] : "–");
        }),
        kinds.map((k) => h("td", { class: "num" }, g.added?.[k] && (g.items ?? []).some((x) => kindOf[x.item_id] === k) ? pctTxt(g.added[k].share, 1) : "–")))))),
    h("p", { class: "small muted shoot-note" }, "Share of games where the item was bought, and the median time. Long Range is the component of Sharpshooter, so most buyers of one also bought the other."));
}

// ================================================================== My games overview card
// Data: /api/players/<id>/falloff (server.get_falloff, bullets.zone_hits). Hits on heroes split by
// how much damage the bullet still dealt: full, half or more, under half. Labels are in the bars, so
// the colours never carry the meaning alone.
const ZONE_INFO = [
  ["full", "Full damage", "fo-full"],
  ["partial", "Half or more", "fo-partial"],
  ["heavy", "Under half", "fo-heavy"],
];

function zoneBar(shares, label, you = false) {
  return h("div", { class: `fo-row${you ? " you" : ""}` },
    h("span", { class: "fo-lbl" }, label),
    h("span", { class: "fo-bar", role: "img",
      "aria-label": `${label}: ${ZONE_INFO.map(([k, l]) => `${l} ${pctTxt(shares[k])}`).join(", ")}` },
      ZONE_INFO.map(([k, l, cls]) => h("i", { class: cls, style: { width: `${(shares[k] ?? 0) * 100}%` }, "data-tip": `${l}: ${pctTxt(shares[k])}` },
        (shares[k] ?? 0) >= 0.08 ? pctTxt(shares[k]) : ""))));
}

export function falloffCard(d, meta, heroFilter) {
  if (!d?.you) return null;
  const you = d.you.shares, level = d.level?.shares, top = d.top?.shares;
  const z = d.zones;
  const pair = (x) => `${pctTxt(x.full)} and ${pctTxt(x.heavy)}`;
  const others = [level ? `players at your level ${pair(level)}` : null, top ? `top players ${pair(top)}` : null].filter(Boolean);
  const headline = [
    h("b", {}, `${pctTxt(you.full)} of your hits on heroes landed at full damage, ${pctTxt(you.heavy)} at under half.`),
    others.length ? ` For comparison: ${others.join("; ")}.` : "",
  ];
  const zonesText = z ? h("p", { class: "small muted fo-note" },
    `${heroName(meta, heroFilter)}'s gun: full damage up to ${metres(z.full_m)}`,
    z.half_m ? `, half or more up to ${metres(z.half_m)}, then down to ${pctTxt(z.end_scale)} at ${metres(z.end_m)}` : "",
    z.with_items?.bonus ? `. Sharpshooter moves these out to ${metres(z.with_items.full_m)}${z.with_items.half_m ? ` and ${metres(z.with_items.half_m)}` : ""}, and that's counted for the time you owned it.` : ".")
    : h("p", { class: "small muted fo-note" }, "Zones follow each hero's own gun: most guns deal full damage to about 20 m.");
  return h("section", { class: "section ov-section fo" },
    h("h2", {}, "How far you shoot from"),
    h("p", { class: "lede" }, ...headline),
    h("div", { class: "ov-legend", "aria-hidden": "true" },
      ZONE_INFO.map(([, l, cls]) => h("span", {}, h("i", { class: `sw ${cls}` }), l))),
    h("div", { class: "fo-rows" },
      zoneBar(you, `You, ${d.games} game${d.games === 1 ? "" : "s"}`, true),
      level ? zoneBar(level, "Your level") : null,
      top ? zoneBar(top, "Top players") : null),
    zonesText,
    h("p", { class: "small muted fo-note" },
      `Share of your ${d.you.hits.toLocaleString()} hits on heroes. The game counts damage by distance and hits, not hits by distance, `,
      "so hits are spread over distances by damage and the gun's fall-off: an estimate. More detail in a game review's Shooting tab."));
}
