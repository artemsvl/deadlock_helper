// Match review: your game vs leaderboard players on the same hero and playstyle.
import { economyWindow } from "./economy.js";
import { postGame } from "./postgame.js";
import { threatList } from "./counterplay.js";
import { gradeCard } from "./grades.js";
import { ACTIVITY_LABEL, ACTIVITY_ORDER, activityColor, api, claudeBlock, cssVar, INVEST_BONUS, loadPlot, plotStyle, SLOT_VARS, clock, dateTime, fmtValue, getMeta, h, heroBanner, itemIcon, ordinal, pbar, pct, souls, soulsTag, stamp, swatch, tabs } from "../ui.js";

const ZONE_LABEL = {
  lane_own: "own lane", lane_other: "other lane", jungle_own: "own jungle", jungle_enemy: "enemy jungle",
  base_own: "own base", base_enemy: "enemy base", dead: "–",
};
const VERDICT_TEXT = { improve: "below most top players", strength: "better than most top players", typical: "in their usual range", style: "" };
const TABS = [["summary", "Summary"], ["fights", "Fights"], ["deaths", "Deaths"], ["items", "Items"], ["threats", "Threats"], ["time", "Time"], ["numbers", "All numbers"]];

export async function renderReview(view, matchId, accountId, params) {
  const [meta, r] = await Promise.all([getMeta(), api(`/api/review/${matchId}/${accountId}`)]);
  const p = r.player;
  const tab = TABS.some(([k]) => k === params?.get("tab")) ? params.get("tab") : "summary";
  const base = `#/review/${matchId}/${accountId}`;

  const head = heroBanner(meta, p.hero_id, {
    back: h("a", { class: "back", href: "#/" }, "My games"),
    after: h("div", { class: "sub" },
      stamp(r.match.won ? "Won" : "Lost", { won: r.match.won }),
      h("span", {}, h("b", {}, `${p.kills}/${p.deaths}/${p.assists}`), " K/D/A"),
      h("span", {}, h("b", {}, soulsTag(p.net_worth))),
      h("span", {}, h("b", {}, clock(r.match.duration_s)), " long"),
      p.lane ? h("span", {}, h("b", {}, p.lane), " lane") : null,
      h("span", {}, dateTime(r.match.start_time)),
      h("a", { class: "chip", href: `#/match/${matchId}?slot=${p.slot}` }, "Open replay")),
  });

  const panes = { summary: summaryPane, fights: fightsPane, deaths: deathsPane, items: itemsPane, threats: threatsPane, time: timePane, numbers: numbersPane };
  view.replaceChildren(head, tabs(TABS, tab, (k) => (k === "summary" ? base : `${base}?tab=${k}`)), panes[tab](r, meta, matchId, accountId));
  view.style.setProperty("--hero", meta.heroes[p.hero_id]?.color ?? "");
  return null;
}

function olderNote(r, meta) {
  const older = meta.dataset?.first && new Date(String(r.match.start_time).replace(" ", "T")) < new Date(String(meta.dataset.first).replace(" ", "T"));
  return older ? h("p", { class: "error", style: { padding: "0 0 1rem" } },
    "This match is older than the benchmark games, possibly from an earlier patch. Build comparisons may not apply.") : null;
}

function summaryPane(r, meta, matchId, accountId) {
  const tierName = r.next_tier ? (meta.ranks ?? []).find((x) => x.tier === r.next_tier.tier)?.name : null;
  const byKey = Object.fromEntries(r.comparisons.map((c) => [c.key, c]));
  const gaps = r.improve.slice(0, 4).map((k) => byKey[k]);
  const style = r.style;
  const context = style ? h("p", { class: "lede", style: { marginBottom: "1.25rem" } },
    "Played closest to the ", h("strong", {}, style.name), ` style (${pct(style.share)} of top players' ${r.player.hero} games). `,
    `Compared with ${r.reference.games} games by ${r.reference.label}`,
    r.peers ? ` and ${r.peers.games} games by ${r.peers.label}` : "",
    tierName ? `, plus ${r.next_tier.games} games by ${tierName} players ${r.next_tier.scope} (one tier above the players you're matched with).` : ".") : null;

  const written = claudeBlock({
    text: r.coach_text, available: r.coach_available, url: `/api/review/${matchId}/${accountId}/coach`, matchId,
    intro: "Turns the numbers into three concrete things to change, with replay times.",
    buttonLabel: "Write review with Claude", waitText: "Writing the review, usually 20–40 seconds…",
    footer: "Written by Claude from the numbers in this review. Times open the replay.",
  });

  const gapList = h("div", { class: "panel" },
    h("h3", { style: { marginBottom: "0.9rem" } }, "Biggest gaps"),
    gaps.length ? h("div", { class: "gap-list" }, gaps.map((c) => h("div", { class: "gap" },
      h("div", { class: "top" }, h("span", { class: "label" }, c.label),
        h("span", { class: "vals" }, h("span", {}, "you ", h("b", {}, fmtValue(c.value, c.unit))),
          c.peer_median != null ? h("span", {}, "your level ", fmtValue(c.peer_median, c.unit)) : null,
          c.tier_median != null && tierName ? h("span", {}, `${tierName} `, fmtValue(c.tier_median, c.unit)) : null,
          h("span", {}, "top ", fmtValue(c.median, c.unit)))),
      pbar(c)))) : h("p", { class: "muted" }, "Nothing clearly below the benchmark."),
    h("p", { class: "small muted", style: { marginTop: "0.9rem" } }, "Dot: where your game lands among top players' games. Grey band: their middle half. \"Your level\" is the median of recent games by players you get matched with."));

  const lobby = r.lobby?.metrics?.length ? h("div", { class: "panel", style: { marginTop: "1rem" } },
    h("h3", { style: { marginBottom: "0.7rem" } }, "In this lobby"),
    h("ul", { class: "rank-list" }, r.lobby.metrics.map((m) =>
      h("li", {}, m.label, h("span", {}, h("b", {}, ordinal(m.rank)), ` of ${m.of}`)))),
    h("p", { class: "small muted", style: { marginTop: "0.6rem" } }, "1st is the best in the game: most souls, fewest deaths, least lost."),
    r.lobby.lane_opponents?.length ? h("p", { class: "small muted", style: { marginTop: "0.8rem" } },
      `Lane opponents at 10:00: ${r.lobby.lane_opponents.map((o) => `${o.hero} ${souls(o.nw_10)}`).join(", ")}; you ${souls(byKey.nw_10?.value)}.`) : null) : null;

  const econ = economyWindow(r.economy, { tierName, title: "Souls you earned by 10:00, by source",
    note: "Trooper souls come in two parts: the last hit, then an orb you have to shoot before the enemy denies it." });
  return h("div", {}, olderNote(r, meta), gradeCard(meta, r.grade, r.lobby_grades), postGame(meta, matchId, r.player.slot), context,
    h("div", { class: "split" }, written, h("div", {}, gapList, lobby)), econ ? h("div", { style: { marginTop: "1.6rem" } }, econ) : null);
}

const FIGHT_STATUS = {
  fought: ["Fought", ""], died: ["Fought, died", "down"], "died first": ["Died first", "down"],
  dead: ["Dead already", "muted"], elsewhere: ["Not there", "down"], farming: ["Farming elsewhere", "down"],
};
const OBJ_NAME = { guardian: "Guardian", walker: "Walker", base_guardian: "Base Guardian", shrine: "Shrine", patron: "Patron", core: "Patron", mid_boss: "Mid-boss" };

function fightsPane(r, _meta, matchId) {
  const fights = r.fights ?? [];
  if (!fights.length) return h("p", { class: "muted" }, "No team fights detected in this match.");
  const there = fights.filter((f) => ["fought", "died", "died first"].includes(f.you)).length;
  const first = fights.filter((f) => f.you === "died first").length;
  const won = fights.filter((f) => f.result === "won").length;
  const converted = fights.filter((f) => f.result === "won" && f.converted).length;
  const farming = fights.filter((f) => f.you === "farming").length;
  return h("div", {},
    h("p", { class: "lede", style: { marginBottom: "1rem" } },
      `${fights.length} team fights (6+ heroes in combat, at least 2 per side). You were in ${there}, died first on your team in ${first}, and your team won ${won}` +
      (won ? `, ${converted} of them followed by a structure or the mid-boss within 90 s` : "") + ". " +
      (farming ? `You were farming elsewhere when ${farming} started. ` : "") +
      "Times open the replay 10 seconds before the fight."),
    h("div", { class: "table-scroll" }, h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "You"), h("th", { class: "num" }, "Heroes"),
        h("th", { class: "num" }, "Kills / losses"), h("th", {}, "Result"), h("th", {}, "Then"), h("th", {}, "First to die"))),
      h("tbody", {}, fights.map((f) => {
        const [label, cls] = FIGHT_STATUS[f.you] ?? [f.you, ""];
        return h("tr", {},
          h("td", {}, h("a", { href: `#/match/${matchId}?t=${Math.max(0, f.start - 10)}` }, clock(f.start)), h("span", { class: "muted small" }, ` ${f.end - f.start + 1} s`)),
          h("td", { class: cls }, label),
          h("td", { class: "num" }, `${f.allies} v ${f.enemies}`),
          h("td", { class: "num" }, `${f.killed} / ${f.lost}`),
          h("td", { class: f.result === "won" ? "up" : f.result === "lost" ? "down" : "muted" }, f.result),
          h("td", { class: f.converted ? (f.result === "won" ? "up" : "down") : "muted", "data-tip": "Did the winners take a structure or the mid-boss within 90 s?" },
            f.converted == null ? "–" : f.converted ? (f.result === "won" ? "took an objective" : "they took an objective") : (f.result === "won" ? "nothing taken" : "nothing lost")),
          h("td", {}, f.first_death ?? "–",
            f.first_death_ally === false ? h("span", { class: "muted small" }, " (enemy)") : null));
      })))));
}

function deathsPane(r, _meta, matchId) {
  if (!r.deaths.length) return h("p", { class: "muted" }, "No deaths. Nice.");
  return h("div", {},
    h("p", { class: "lede", style: { marginBottom: "1rem" } }, "Near means within about 1,500 units when you died. Each time opens the replay 10 seconds earlier."),
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Time"), h("th", {}, "Killed by"), h("th", {}, "Where"),
        h("th", { class: "num" }, "Teammates near"), h("th", { class: "num" }, "Enemies near"), h("th", { class: "num" }, "Respawn"),
        h("th", {}, "Lost while you were dead"))),
      h("tbody", {}, r.deaths.map((d) => h("tr", {},
        h("td", {}, h("a", { href: `#/match/${matchId}?t=${Math.max(0, d.t - 10)}` }, clock(d.t))),
        h("td", {}, d.killer),
        h("td", {}, `${ZONE_LABEL[d.zone] ?? "–"}${d.enemy_half && !String(d.zone).endsWith("enemy") ? ", enemy half" : ""}`),
        h("td", { class: `num ${d.allies_near === 0 ? "down" : ""}` }, d.allies_near),
        h("td", { class: `num ${d.enemies_near > d.allies_near + 1 ? "down" : ""}` }, d.enemies_near),
        h("td", { class: "num" }, `${d.respawn_s} s`),
        h("td", { class: d.lost_while_dead?.length ? "down" : "muted" }, d.lost_while_dead?.length
          ? d.lost_while_dead.map((o) => `${OBJ_NAME[o.objective] ?? o.objective}${o.lane ? ` (${o.lane})` : ""} at ${clock(o.t)}`).join(", ") : "–"))))));
}

const CAT_NAME = { weapon: "Weapon", vitality: "Vitality", spirit: "Spirit" };

function investBlock(inv) {
  if (!inv) return null;
  const chart = h("div", { class: "chart" });
  loadPlot().then((Plot) => {
    const rows = inv.categories.flatMap((c) => c.points.map(([t, owned]) => ({ cat: c.category, min: t / 60, owned })));
    chart.replaceChildren(Plot.plot({
      width: 900, height: 230, marginLeft: 50, marginBottom: 34, style: plotStyle(),
      x: { label: "Game minute", labelAnchor: "center", labelArrow: "none", grid: true },
      y: { label: "Souls in items", labelArrow: "none", grid: true, tickFormat: (v) => (v >= 1000 ? `${v / 1000}k` : v) },
      color: { domain: ["weapon", "vitality", "spirit"], range: ["weapon", "vitality", "spirit"].map((c) => cssVar(SLOT_VARS[c])) },
      marks: [
        Plot.ruleY([inv.key], { stroke: cssVar("--gold"), strokeDasharray: "4 4" }),
        Plot.text([inv.key], { y: (d) => d, x: 0, text: () => "4,800", dy: -7, textAnchor: "start", fill: cssVar("--gold") }),
        Plot.line(rows, { x: "min", y: "owned", stroke: "cat", curve: "step-after", strokeWidth: 2 }),
        Plot.tip(rows, Plot.pointerX({ x: "min", y: "owned", stroke: "cat", title: (d) => `${CAT_NAME[d.cat]}: ${d.owned.toLocaleString()} souls at ${clock(d.min * 60)}` })),
      ],
    }));
  }).catch(() => chart.replaceChildren());
  const lines = inv.categories.map((c) => {
    const at = c.reached[String(inv.key)] ?? c.reached[inv.key];
    const misses = c.near_misses.map((m) => h("div", { class: "small near-miss" },
      `${clock(m.start)}–${clock(m.end)}: ${m.short.toLocaleString()} souls short of 4,800`,
      m.after_sale ? " after selling an item" : "", ` (${INVEST_BONUS[c.category]} at 4,800)`));
    return h("li", {},
      h("strong", {}, CAT_NAME[c.category]), " ",
      at != null ? `reached 4,800 at ${clock(at)}` : "never reached 4,800",
      c.top_median_s != null ? h("span", { class: "muted" }, ` (top players ${clock(c.top_median_s)}, ${pct(c.top_reach)} get there)`) : null,
      misses);
  });
  return h("div", { style: { gridColumn: "1 / -1", marginTop: "0.6rem" } },
    h("h3", { class: "sub" }, "Investment"),
    h("p", { class: "small muted", style: { maxWidth: "72ch", margin: "0 0 0.5rem" } },
      "Souls you had in items of each category. The shop bonus jumps at 4,800: weapon damage +18% → +46%, health +20% → +38%, spirit power +19 → +38. Selling takes an item's share away; upgrading keeps it."),
    chart,
    h("ul", { class: "itemlist", style: { display: "grid", gap: "0.35rem" } }, lines));
}

function itemsPane(r, meta) {
  const it = r.items;
  const line = (i, text) => h("li", { class: "item-cell" }, itemIcon(meta, i.item_id), h("span", {}, h("strong", {}, i.name), ` ${text}`));
  const dt = r.damage_taken;
  return h("div", { class: "two-col" },
    h("div", {},
      h("h3", { class: "sub", style: { marginTop: 0 } }, "Core items for your style you skipped"),
      it.missing_core.length ? h("ul", { class: "itemlist" }, it.missing_core.map((i) =>
        line(i, `bought by ${pct(i.rate)} of top players, usually by ${clock(i.median_s)}`))) : h("p", { class: "muted small" }, "None."),
      h("h3", { class: "sub" }, "Core items you got late"),
      it.late_core.length ? h("ul", { class: "itemlist" }, it.late_core.map((i) =>
        line(i, `at ${clock(i.your_s)}, top players at ${clock(i.median_s)}`))) : h("p", { class: "muted small" }, "None.")),
    h("div", {},
      h("h3", { class: "sub", style: { marginTop: 0 } }, "Against this enemy team"),
      r.counters.length ? h("ul", { class: "itemlist" }, r.counters.map((c) =>
        line(c, `vs ${c.enemy}: ${pct(c.rate_with)} of top players buy it (${pct(c.rate_without)} otherwise)${c.you_bought ? ", you did" : ", you didn't"}`))) :
        h("p", { class: "muted small" }, "No clear counter-items for this enemy team."),
      h("h3", { class: "sub" }, "Damage you took"),
      h("p", { class: "small", style: { color: "var(--bone-2)" } }, dt.bullet_share == null ? "–" :
        `${pct(dt.spirit_share)} spirit, ${pct(dt.bullet_share)} bullet (top players take about ${pct(1 - (dt.ref_bullet_share_median ?? 0))} spirit). ` +
        `Spirit resist: ${dt.spirit_resist_items.join(", ") || "none"}. Bullet resist: ${dt.bullet_resist_items.join(", ") || "none"}.`)),
    investBlock(r.investment));
}

function threatsPane(r, meta) {
  const t = r.threats;
  if (!t?.available) return h("p", { class: "muted small" }, "This review was built before threat data existed. Rebuild the tables (`deadlock-helper build`) and reopen it.");
  return h("div", {},
    h("p", { class: "lede", style: { marginBottom: "1rem" } },
      "What the enemy team did, from this game's damage log, compared with all benchmark games. A red border means it was in the top quarter: ",
      "then the card shows who did it and whether you bought the answer. ", h("a", { href: `#/counters?hero=${r.player.hero_id}` }, "All counter-items for this hero")),
    threatList(meta, t.threats, "review"));
}

const PHASE_LABEL = { "0_10": "0–10 min", "10_20": "10–20 min", "20_plus": "20 min +" };

function timeBar(shares) {
  return h("div", { class: "timebar", role: "img", "aria-label": ACTIVITY_ORDER.map((a) => `${ACTIVITY_LABEL[a]} ${pct(shares[a])}`).join(", ") },
    ACTIVITY_ORDER.filter((a) => shares[a] > 0.004).map((a) => h("span", {
      style: { width: `${shares[a] * 100}%`, background: activityColor(a) },
      "data-tip": `${ACTIVITY_LABEL[a]}: ${pct(shares[a])}`,
    })));
}

function timePane(r) {
  const tu = r.time_use;
  if (!tu?.phases?.length) return h("p", { class: "muted small" }, "No activity data for this game. Rebuild the tables (`deadlock-helper build`) and reopen it.");
  const row = (label, s, extra) => s ? h("div", { class: "timebar-row" }, h("span", { class: "small" }, label), timeBar(s),
    h("span", { class: "small num", "data-tip": "Fighting, farming and objectives" }, pct(s.productive))) : null;
  const diffText = (b) => `${ACTIVITY_LABEL[b.activity]} ${b.diff > 0 ? "+" : "−"}${Math.abs(Math.round(b.diff * 100))} pts`;
  return h("div", { class: "timeuse" },
    h("p", { class: "lede" }, "What you were doing in each phase, second by second, next to the average game of top players on this hero",
      r.peers ? " and of players at your level" : "", ". The number on the right is time spent fighting, farming or on objectives."),
    h("div", { class: "legend small" }, ACTIVITY_ORDER.map((a) => h("span", {}, swatch(activityColor(a)), ACTIVITY_LABEL[a]))),
    tu.phases.map((ph) => h("section", { class: "timeuse-phase" },
      h("h3", {}, PHASE_LABEL[ph.phase]),
      row("You", ph.you),
      row("Top players", ph.top),
      row("Your level", ph.level),
      h("p", { class: "small muted" },
        ph.biggest?.length ? ["Biggest differences from top players: ", ph.biggest.map(diffText).join(", "), ". "] : "",
        ph.top ? `With a teammate nearby ${pct(ph.you.grouped_share)} of the time alive (top players ${pct(ph.top.grouped_share)}).` : ""))));
}

function numbersPane(r) {
  const groups = [...new Set(r.comparisons.map((c) => c.group))];
  return h("div", {}, groups.map((g) => [
    h("h3", { class: "sub" }, g),
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Measure"), h("th", { class: "num" }, "You"), h("th", { class: "num" }, "Your level"),
        h("th", { class: "num" }, "Top players"), h("th", { style: { width: "26%" } }, ""), h("th", {}, ""))),
      h("tbody", {}, r.comparisons.filter((c) => c.group === g).map((c) => h("tr", {},
        h("td", {}, c.label, c.why ? h("div", { class: "small muted" }, c.why) : null),
        h("td", { class: "num" }, fmtValue(c.value, c.unit)),
        h("td", { class: "num muted" }, fmtValue(c.peer_median, c.unit)),
        h("td", { class: "num" }, fmtValue(c.median, c.unit)),
        h("td", {}, pbar(c)),
        h("td", { class: `verdict v-${c.verdict}` }, VERDICT_TEXT[c.verdict] ?? ""))))),
  ]));
}
