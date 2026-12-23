// Match review: your game vs leaderboard players on the same hero and playstyle.
import { economyWindow } from "./economy.js";
import { mountNorthStar } from "./northstar.js";
import { postGame } from "./postgame.js";
import { soulsPane } from "./timeline.js";
import { shootingPane } from "./shooting.js";
import { threatList } from "./counterplay.js";
import { gradeCard } from "./grades.js";
import { ACTIVITY_LABEL, ACTIVITY_ORDER, activityColor, api, claudeBlock, cssVar, INVEST_BONUS, loadPlot, plotStyle, SLOT_VARS, clock, dateTime, fmtValue, getMeta, h, heroBanner, itemIcon, ordinal, pbar, pct, souls, soulsTag, stamp, swatch, tabs } from "../ui.js";

const ZONE_LABEL = {
  lane_own: "own lane", lane_other: "other lane", jungle_own: "own jungle", jungle_enemy: "enemy jungle",
  base_own: "own base", base_enemy: "enemy base", dead: "–",
};
const TABS = [["summary", "Summary"], ["souls", "Souls & damage"], ["shooting", "Shooting"], ["fights", "Fights"], ["deaths", "Deaths"], ["items", "Items"], ["threats", "Threats"], ["time", "Time"], ["numbers", "All numbers"]];

export async function renderReview(view, matchId, accountId, params) {
  const [meta, r] = await Promise.all([getMeta(), api(`/api/review/${matchId}/${accountId}`)]);
  const p = r.player;
  const tab = TABS.some(([k]) => k === params?.get("tab")) ? params.get("tab") : "summary";
  const base = `#/review/${matchId}/${accountId}`;

  const head = heroBanner(meta, p.hero_id, {
    back: h("a", { class: "back", href: "#/" }, "My games"),
    after: [r.story?.verdict ? h("p", { class: "st-verdict" }, r.story.verdict) : null, h("div", { class: "sub" },
      stamp(r.match.won ? "Won" : "Lost", { won: r.match.won }),
      h("span", {}, h("b", {}, `${p.kills}/${p.deaths}/${p.assists}`), " K/D/A"),
      h("span", {}, h("b", {}, soulsTag(p.net_worth))),
      h("span", {}, h("b", {}, clock(r.match.duration_s)), " long"),
      p.lane ? h("span", {}, h("b", {}, p.lane), " lane") : null,
      h("span", {}, dateTime(r.match.start_time)),
      h("a", { class: "chip", href: `#/match/${matchId}?slot=${p.slot}` }, "Open replay"))],
  });

  const panes = { summary: summaryPane, souls: soulsPane, shooting: shootingPane, fights: fightsPane, deaths: deathsPane, items: itemsPane, threats: threatsPane, time: timePane, numbers: numbersPane };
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
  const context = style ? h("p", { class: "lede", style: { marginBottom: "1.25rem", maxWidth: "none" } },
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

  const lobby = r.lobby?.metrics?.length ? h("div", { class: "panel" },
    h("h3", { style: { marginBottom: "0.7rem" } }, "In this lobby"),
    h("ul", { class: "rank-list" }, r.lobby.metrics.map((m) =>
      h("li", {}, m.label, h("span", {}, h("b", {}, ordinal(m.rank)), ` of ${m.of}`)))),
    h("p", { class: "small muted", style: { marginTop: "0.6rem" } }, "1st is the best in the game: most souls, fewest deaths, least lost."),
    r.lobby.lane_opponents?.length ? h("p", { class: "small muted", style: { marginTop: "0.8rem" } },
      `Lane opponents at 10:00: ${r.lobby.lane_opponents.map((o) => `${o.hero} ${souls(o.nw_10)}`).join(", ")}; you ${souls(byKey.nw_10?.value)}.`) : null) : null;

  const econ = economyWindow(r.economy, { tierName, title: "Souls you earned by 10:00, by source",
    note: "Trooper souls come in two parts: the last hit, then an orb you have to shoot before the enemy denies it." });
  const nsSlot = h("div", { style: { marginTop: "1.6rem" } });
  mountNorthStar(nsSlot, (t) => `/api/review/${matchId}/${accountId}/northstar${t ? `?tier=${t}` : ""}`);
  const mvp = r.story?.mvp ?? null;
  const cards = findingCards(r.story, matchId, r.player.slot, r.player.account_id);
  const grade = gradeCard(meta, r.grade, r.lobby_grades, { gameMvp: mvp ? (mvp[String(r.player.slot)] ?? 0) : null, mvpBySlot: mvp });
  // the grade and both teams' boards first (what you look at first after a game), then how the game
  // went, the win chance, the cards, and the rest
  return h("div", {}, olderNote(r, meta),
    grade ? h("div", { class: "st-grade" }, grade) : null,
    postGame(meta, matchId, r.player.slot, { parts: ["boards"], title: "Both teams", note: "Final builds" }),
    postGame(meta, matchId, r.player.slot, { parts: ["head", "chart"], title: "How the game went", note: "Your team's soul lead and team fights" }),
    winChance(matchId, accountId, r.player.slot),
    cards, context,
    h("div", { class: "rv-pair" }, gapList, lobby),
    econ ? h("div", { style: { marginTop: "1.6rem" } }, econ) : null,
    nsSlot,
    written ? h("div", { style: { marginTop: "1.6rem" } }, written) : null);  // the optional Claude rewrite, last
}

// Win chance over the game and the moments that moved it most (winprob.py). Each moment is labelled with
// its own change in points ("−32", "+18"), on the chart and in the lists, so the two read together
// without letters or numbers that could be confused with the finding cards.
const REPLAY_LEAD_S = 15;  // replay links open this long before the moment
const OBJ_SHORT = { guardian: "Guardian", walker: "Walker", base_guardian: "Base Guardian", shrine: "Shrine" };
const YOU_IN_FIGHT = { "died first": "you died first", died: "you died", dead: "you were dead already", elsewhere: "you weren't there", farming: "you were farming elsewhere" };

function describeMoment(m) {
  let parts;
  if (m.fights.length > 2) {  // a long stretch of fighting: totals, not a list
    const n = (r) => m.fights.filter((f) => f.result === r).length;
    const k = m.fights.reduce((a, f) => a + f.killed, 0), l = m.fights.reduce((a, f) => a + f.lost, 0);
    const away = m.fights.filter((f) => ["elsewhere", "farming"].includes(f.you)).length;
    const died = m.fights.filter((f) => ["died", "died first"].includes(f.you)).length;
    parts = [`${m.fights.length} team fights in a row: won ${n("won")}, lost ${n("lost")}, kills ${k}–${l}` +
      (died || away ? ` (${[died ? `you died in ${died}` : "", away ? `weren't in ${away}` : ""].filter(Boolean).join(", ")})` : "")];
  } else {
    parts = m.fights.map((f) => {
      const what = f.result === "won" ? `won a fight ${f.killed}–${f.lost}` : f.result === "lost" ? `lost a fight ${f.killed}–${f.lost}` : `traded ${f.killed}–${f.lost} in a fight`;
      return YOU_IN_FIGHT[f.you] ? `${what} (${YOU_IN_FIGHT[f.you]})` : what;
    });
  }
  const obj = (os) => os.map((o) => `${OBJ_SHORT[o.objective] ?? o.objective}${o.lane ? ` (${o.lane})` : ""}`).join(", ");
  if (m.taken.length) parts.push(`took ${obj(m.taken)}`);
  if (m.lost.length) parts.push(`lost ${obj(m.lost)}`);
  const lone = m.your_deaths.filter((d) => !m.fights.length);
  if (lone.length) parts.push(`you died${lone[0].killer ? ` to ${lone[0].killer}` : ""}`);
  const s = parts.join("; ") || "souls changed hands";
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function winChance(matchId, accountId, slot) {
  const box = h("section", { class: "window wp" },
    h("header", { class: "window-title" }, h("h2", {}, "Win chance"), h("small", {}, "Your team's, from souls, kills and structures at each moment")),
    h("div", { class: "window-body" }, h("p", { class: "loading" }, "Working out the win chance…")));
  Promise.all([api(`/api/review/${matchId}/${accountId}/moments`), loadPlot()]).then(([d, Plot]) => {
    const body = box.querySelector(".window-body");
    if (!d.available) { box.remove(); return; }
    const pts = d.curve.map(([t, p]) => ({ t: t / 60, p }));
    const pts100 = (m) => Math.round((m.after - m.before) * 100);
    const tagOf = (m) => `${pts100(m) > 0 ? "+" : "−"}${Math.abs(pts100(m))}`;
    const cost = d.cost.map((m) => ({ ...m, tag: tagOf(m) })), won = d.won.map((m) => ({ ...m, tag: tagOf(m) }));
    // labels of moments close together go on two rows so they don't overlap
    const byTime = [...cost, ...won].sort((a, b) => a.start - b.start);
    byTime.forEach((m, i) => { const prev = byTime[i - 1]; m.row = prev && (m.start + m.end) / 2 - (prev.start + prev.end) / 2 < 150 && !prev.row ? 1 : 0; });
    const band = (ms, color) => [
      Plot.rectX(ms, { x1: (m) => m.start / 60, x2: (m) => m.end / 60, y1: 0, y2: 1, fill: color, fillOpacity: 0.18 }),
      Plot.text(ms, { x: (m) => (m.start + m.end) / 120, y: (m) => (m.row ? 0.86 : 0.97), text: "tag", fill: color, fontWeight: 700, fontSize: 12,
        stroke: cssVar("--soot"), strokeWidth: 3, paintOrder: "stroke" }),
    ];
    const chart = Plot.plot({
      width: Math.max(320, body.clientWidth - 36), height: 170, marginLeft: 52, marginRight: 14, style: plotStyle(),
      x: { label: null, tickFormat: (v) => `${v}:00`, ticks: 8 },
      y: { label: null, domain: [0, 1], ticks: [0, 0.25, 0.5, 0.75, 1], tickFormat: (v) => `${Math.round(v * 100)}%`, grid: true },
      marks: [...band(cost, cssVar("--stamp")), ...band(won, cssVar("--good")),
        Plot.ruleY([0.5], { stroke: cssVar("--bone-3"), strokeOpacity: 0.6 }),
        Plot.line(pts, { x: "t", y: "p", stroke: cssVar("--bone"), strokeWidth: 2 }),
        Plot.tip(pts, Plot.pointerX({ x: "t", y: "p", title: (x) => `${clock(x.t * 60)}: ${Math.round(x.p * 100)}% to win` }))],
    });
    chart.setAttribute("aria-label", "Your team's win chance over the game");
    const at = (t) => `#/match/${matchId}?slot=${slot}&t=${Math.max(0, Math.round(t) - REPLAY_LEAD_S)}`;
    const row = (m) => h("li", {},
      h("b", { class: "wp-tag" }, m.tag),
      h("a", { href: at(Math.min(m.t, m.start + 5)), "data-tip": `Opens the replay ${REPLAY_LEAD_S} seconds before` }, `${clock(m.t)}`),
      h("span", { class: "wp-delta" }, `${Math.round(m.before * 100)}% → ${Math.round(m.after * 100)}%`),
      h("span", {}, describeMoment(m)));
    const list = (title, ms, cls) => h("div", { class: `wp-col ${cls}` }, h("h3", {}, title, h("small", {}, " points of win chance")),
      ms.length ? h("ul", {}, ms.map(row)) : h("p", { class: "small muted" }, "Nothing that moved it by 5 points or more."));
    const quiet = !cost.length && !won.length;
    body.replaceChildren(...[
      h("div", { class: "chart" }, chart),
      quiet ? h("p", { class: "lede" }, "No single fight or structure moved it by 5 points or more: the game was decided by souls gathered between fights.") : null,
      quiet ? null : h("div", { class: "wp-lists" }, list("Cost your team most", cost, "wp-down"), list("Won your team most", won, "wp-up")),
      d.between_share != null && !quiet ? h("p", { class: "small muted" }, `${Math.round(d.between_share * 100)}% of the change happened between these moments, mostly souls gathered between fights. Times open the replay ${REPLAY_LEAD_S} seconds before.`) : null,
      h("p", { class: "small muted" }, `From a model fitted on ${d.model.matches?.toLocaleString() ?? "the benchmark"} high-level games and checked on lower-rank games. It sees souls, kills and structures, not positions or items: read it as a guide to which moments mattered, not a verdict on who was right.`)].filter(Boolean));
  }).catch(() => box.remove());
  return box;
}

// The finding cards (story.py): what went wrong, the evidence with replay times, what it cost, one thing
// to do next game, and whether the same thing happened in your previous reviewed games.
function findingCards(st, matchId, slot, account) {
  if (!st?.findings?.length) return null;
  const at = (t) => `#/match/${matchId}?slot=${slot}&t=${Math.max(0, t - REPLAY_LEAD_S)}`;
  return h("section", { class: "st-findings", "aria-label": "What cost you most" },
    h("h2", { class: "st-title" }, "What cost you most"),
    h("div", { class: "st-grid" }, st.findings.map((f, i) => {
      const hits = f.history.filter((x) => x.hit).length;
      return h("article", { class: "st-card" },
        h("span", { class: "st-area" }, h("i", { class: "st-n", "aria-hidden": "true" }, i + 1), f.area),
        h("h3", {}, f.title),
        h("p", { class: "st-ev" }, f.evidence),
        f.times.length ? h("p", { class: "st-times" }, "Watch ", f.times.map((t, i) => [i ? ", " : "", h("a", { href: at(t.t) }, t.label)])) : null,
        f.cost ? h("p", { class: "st-cost" }, h("b", {}, "Cost "), f.cost) : null,
        f.key === "lane" ? h("p", { class: "st-times" }, h("a", { href: `#/review/${matchId}/${account}?tab=souls` }, "How this lane matchup usually goes at your rank")) : null,
        h("p", { class: "st-fix" }, h("b", {}, "Next game "), f.fix),
        f.history.length ? h("p", { class: "st-hist" },
          h("span", { class: "st-dots", role: "img", "aria-label": `${hits} of ${f.history.length} previous games` },
            f.history.map((x) => h("a", { class: x.hit ? "hit" : "", href: `#/review/${x.match_id}/${account}`,
              "data-tip": x.hit ? "Same problem in this game" : "Not in this game" }))),
          hits ? `also in ${hits} of your previous ${f.history.length} reviewed games` : `first time in your last ${f.history.length} reviewed games`) : null);
    })),
    h("p", { class: "small muted" }, `Picked from this game's numbers against players at your level, worst first. Times open the replay ${REPLAY_LEAD_S} seconds earlier. Dots: your previous reviewed games, oldest on the left.`));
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

// All numbers: every measure against one reference at a time, picked with a switch (top players, players
// at your level, or one rank up when there's data for it). The bar and the verdict follow the switch; all
// the medians stay in the table, the picked one highlighted. The choice is remembered.
const NUMBER_REFS = {
  top: { label: "Top players", whose: "top players'", prefix: "" },
  level: { label: "Your level", whose: "your level's", prefix: "peer_" },
  tier: { label: "One rank up", whose: "one rank up", prefix: "tier_" },
};
const REF_VERDICT = {
  improve: (who) => `below most ${who}`, strength: (who) => `better than most ${who}`, typical: () => "in their usual range", style: () => "",
};

function numbersPane(r, meta) {
  const tierName = r.next_tier ? (meta.ranks ?? []).find((x) => x.tier === r.next_tier.tier)?.name : null;
  const has = (p) => r.comparisons.some((c) => c[`${p}percentile`] != null);
  const refs = Object.entries(NUMBER_REFS).filter(([, v]) => has(v.prefix))
    .map(([k, v]) => [k, k === "tier" && tierName ? { ...v, label: tierName, whose: `${tierName} players'` } : v]);
  let saved = null;
  try { saved = localStorage.getItem("numbers-ref"); } catch { /* private mode */ }
  let cur = refs.some(([k]) => k === saved) ? saved : "top";
  const body = h("div", {});
  const who = (k) => ({ top: "top players", level: "players at your level", tier: tierName ? `${tierName} players` : "players one rank up" })[k];
  const sw = h("div", { class: "segmented", role: "group", "aria-label": "Compare with" });
  const render = () => {
    const ref = Object.fromEntries(refs)[cur];
    sw.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.ref === cur)));
    const view = (c) => ({ ...c, percentile: c[`${ref.prefix}percentile`], verdict: c[`${ref.prefix}verdict`],
      p25: c[`${ref.prefix}p25`], p75: c[`${ref.prefix}p75`] });
    const cols = refs.map(([k, v]) => [k, v.label, (c) => c[`${v.prefix}median`]]);
    const groups = [...new Set(r.comparisons.map((c) => c.group))];
    body.replaceChildren(...groups.flatMap((g) => [
      h("h3", { class: "sub" }, g),
      h("table", { class: "table nums" },
        h("thead", {}, h("tr", {}, h("th", {}, "Measure"), h("th", { class: "num" }, "You"),
          cols.map(([k, label]) => h("th", { class: `num${k === cur ? " ref" : " muted"}` }, label)),
          h("th", { style: { width: "24%" } }, ""), h("th", {}, ""))),
        h("tbody", {}, r.comparisons.filter((c) => c.group === g).map((c) => {
          const v = view(c);
          return h("tr", {},
            h("td", {}, c.label, c.why ? h("div", { class: "small muted" }, c.why) : null),
            h("td", { class: "num" }, fmtValue(c.value, c.unit)),
            cols.map(([k, , med]) => h("td", { class: `num${k === cur ? " ref" : " muted"}` }, fmtValue(med(c), c.unit))),
            h("td", {}, pbar(v, ref.whose)),
            h("td", { class: `verdict v-${v.verdict}` }, v.verdict ? REF_VERDICT[v.verdict](who(cur)) : ""));
        }))),
    ]));
  };
  refs.forEach(([k, v]) => sw.append(h("button", { type: "button", "data-ref": k, onclick: () => {
    cur = k;
    try { localStorage.setItem("numbers-ref", k); } catch { /* ignore */ }
    render();
  } }, v.label)));
  render();
  return h("div", {},
    h("div", { class: "nums-head" }, h("span", { class: "small muted" }, "Compare with"), sw,
      h("span", { class: "small muted" }, "The bar shows where your game lands among the picked players' games; the grey band is their middle half.")),
    body);
}
