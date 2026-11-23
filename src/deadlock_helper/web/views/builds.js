// One published in-game build, laid out like the in-game build editor: item stages as shop
// cards, the ability order as a stage grid, and what the build's players actually did.
import { api, buildIdChip, clock, getMeta, h, heroBanner, heroName, investCards, itemTimeline, loadPlot, pct, rateRange, shopCard, slotLegend, souls } from "../ui.js";

const ROMAN = ["", "I", "II", "III", "IV"];

export async function renderBuild(view, buildId) {
  const [meta, b] = await Promise.all([getMeta(), api(`/api/builds/${buildId}`)]);
  const hero = heroName(meta, b.hero_id);
  const updated = b.updated ? new Date(b.updated * 1000).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : null;
  view.style.setProperty("--hero", meta.heroes[b.hero_id]?.color ?? "");

  const head = heroBanner(meta, b.hero_id, {
    back: h("a", { class: "back", href: `#/heroes/${b.hero_id}?tab=builds` }, `${hero} builds`),
    title: h("h1", { style: { fontSize: "clamp(1.9rem, 3.8vw, 3rem)", overflowWrap: "anywhere" } }, b.name),
    after: h("div", { class: "sub" },
      h("span", {}, b.written_for ? `Written for ${heroName(meta, b.written_for)}, played on ${hero}` : `In-game build for ${hero}`),
      buildIdChip(b.build_id),
      updated ? h("span", {}, `updated ${updated}`) : null,
      h("span", {}, h("b", {}, b.games), " games in our data"),
      h("span", {}, h("b", {}, pct(b.win_rate)), " won")),
  });

  const stages = h("section", { class: "window parchment" },
    h("header", { class: "window-title" }, h("h2", {}, "Item build"),
      h("small", {}, "Bar under each card: share of this build's players who bought it")),
    b.categories.map((c, i) => h("div", { class: "bstage" },
      h("div", { class: "stage-head" },
        h("span", { class: "n" }, String(i + 1).padStart(2, "0")),
        h("h3", {}, c.name || "Untitled stage"),
        c.description ? h("span", { class: "desc" }, c.description) : null),
      c.items.length ? h("div", { class: "shop-row" }, c.items.map((it) => shopCard(meta, it))) :
        h("p", { class: "muted small" }, "No items in this stage."))));

  const abilities = abilityWindow(b);

  // when its players buy things: the build's own items, then what they add on top
  let Plot = null;
  try { Plot = await loadPlot(); } catch (err) { console.error(err); }
  const tl = b.timeline;
  const timeline = h("section", { class: "window" },
    h("header", { class: "window-title" }, h("h2", {}, "When its players buy them"),
      h("small", {}, tl ? `${tl.games} games. Dot = median time, sized by how many buy it; line = middle half.` : "")),
    h("div", { class: "window-body" },
      !tl ? h("p", { class: "muted small" }, `Timelines appear once ${12} or more of this build's games are in the data (now ${b.games}).`)
        : !Plot ? h("p", { class: "error" }, "Charts need the Observable Plot library from jsdelivr.net, which didn't load.")
          : [slotLegend(),
            h("h3", { class: "sub" }, "Items in the build"),
            tl.build.length ? h("div", { class: "chart" }, itemTimeline(Plot, tl.build, meta, { width: 760 })) : h("p", { class: "muted small" }, "Its players rarely buy the listed items."),
            h("h3", { class: "sub" }, "Extra items (not in the build, bought by 15%+)"),
            tl.extra.length ? h("div", { class: "chart" }, itemTimeline(Plot, tl.extra, meta, { width: 760 })) : h("p", { class: "muted small" }, "They mostly stick to the build.")]));
  const invest = b.invest ? h("section", { class: "window" },
    h("header", { class: "window-title" }, h("h2", {}, "Investment"), h("small", {}, "Reaching 4,800 souls of items in a category")),
    h("div", { class: "window-body" }, investCards(b.invest))) : null;

  const side = h("div", { class: "side" },
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, "In our data")),
      h("div", { class: "window-body" },
        h("dl", { class: "kv" },
          kv("Games", b.games), kv("Won", [pct(b.win_rate), " ", rateRange(b.win_rate_ci, b.games)]), kv("By leaderboard players", pct(b.top_share)),
          kv("Souls at 10:00", b.nw_10 != null ? souls(b.nw_10) : "–"),
          kv("First 3.2k item", b.first_3200_s != null ? clock(b.first_3200_s) : "–")))),
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, "What its players add")),
      h("div", { class: "window-body" },
        b.extras.length ? h("div", { class: "shop-row" }, b.extras.map((x) => shopCard(meta, { item_id: x.item_id, bought: x.bought, median_s: x.median_s }))) :
          h("p", { class: "muted small" }, "They mostly stick to the plan."))),
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, "Closest playstyles")),
      h("div", { class: "window-body" },
        b.styles.length ? h("dl", { class: "kv" }, b.styles.map((s) => kv(s.name, `${s.games} games`))) : h("p", { class: "muted small" }, "–"))),
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, "Replays")),
      h("div", { class: "window-body actions", style: { flexWrap: "wrap" } },
        b.examples.length ? b.examples.map((e, i) =>
          h("a", { class: "chip", href: `#/match/${e.match_id}?t=${Math.max(0, (e.left_lane_s ?? 300) - 20)}&slot=${e.player_slot}` },
            `Game ${i + 1}${e.won ? ", won" : ""}`)) : h("span", { class: "muted small" }, "–"))),
    b.description ? h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, "Author's notes")),
      h("p", { class: "window-body small", style: { whiteSpace: "pre-line", color: "var(--bone-2)", maxHeight: "22rem", overflow: "auto" } }, b.description)) : null);

  view.replaceChildren(head, h("div", { class: "build-layout" }, h("div", { class: "build-main" }, stages, timeline, invest, abilities), side));
  return null;
}

function abilityWindow(b) {
  const order = b.ability_order_ids ?? [];
  const win = h("section", { class: "window" }, h("header", { class: "window-title" }, h("h2", {}, "Ability order"),
    h("small", {}, order.length ? `${order.length} steps, left to right` : "")));
  if (!order.length || !b.abilities?.length) {
    win.append(h("p", { class: "window-body muted small" }, "The author didn't set an ability order."));
    return win;
  }
  const steps = order.length;
  const grid = h("div", { class: "ability-grid", style: { "--steps": steps } },
    h("div", { class: "arow head" }, h("span"), order.map((_, i) => h("span", { class: "step" }, i + 1))));
  const tiers = b.ability_order_tiers ?? [];
  const COST = { 1: 1, 2: 2, 3: 5 };
  for (const a of b.abilities) {
    grid.append(h("div", { class: "arow" },
      h("span", { class: "aname", "data-ability": a.id, "data-tip": a.name ?? "" }, a.icon ? h("img", { src: a.icon, alt: "" }) : null, a.name ?? "Ability"),
      order.map((id, i) => {
        if (id !== a.id) return h("span", { class: "step" });
        const tier = tiers[i] ?? 0;
        return tier === 0
          ? h("span", { class: "step unlock", "data-tip": `Step ${i + 1}: unlock ${a.name}` }, a.icon ? h("img", { src: a.icon, alt: "unlock" }) : "•")
          : h("span", { class: "step on", "data-tip": `Step ${i + 1}: ${a.name} upgrade ${ROMAN[tier]} (${COST[tier]} ability point${COST[tier] > 1 ? "s" : ""})` }, ROMAN[tier]);
      })));
  }
  win.append(h("div", { class: "window-body" }, grid,
    h("div", { class: "ability-legend" },
      h("span", {}, h("i", { style: { background: "#3c3a33", boxShadow: "inset 0 0 0 1px #8d877a" } }), "unlock"),
      h("span", {}, h("i", { style: { background: "#22344f", boxShadow: "inset 0 0 0 1px var(--builds)" } }), "upgrade I / II / III (1 / 2 / 5 ability points)"))));
  return win;
}

function kv(label, value) {
  return [h("dt", {}, label), h("dd", { style: { margin: 0 } }, h("b", {}, value ?? "–"))];
}
