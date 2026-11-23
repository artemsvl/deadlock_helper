// Match review: your game vs leaderboard players on the same hero and playstyle.
import { economyWindow } from "./economy.js";
import { postGame } from "./postgame.js";
import { api, claudeBlock, clock, dateTime, fmtValue, getMeta, h, heroBanner, itemIcon, ordinal, pbar, pct, souls, soulsTag, stamp, tabs } from "../ui.js";

const ZONE_LABEL = {
  lane_own: "own lane", lane_other: "other lane", jungle_own: "own jungle", jungle_enemy: "enemy jungle",
  base_own: "own base", base_enemy: "enemy base", dead: "–",
};
const VERDICT_TEXT = { improve: "below most top players", strength: "better than most top players", typical: "in their usual range", style: "" };
const TABS = [["summary", "Summary"], ["fights", "Fights"], ["deaths", "Deaths"], ["items", "Items"], ["numbers", "All numbers"]];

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

  const panes = { summary: summaryPane, fights: fightsPane, deaths: deathsPane, items: itemsPane, numbers: numbersPane };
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
        h("span", { class: "vals" }, "you ", h("b", {}, fmtValue(c.value, c.unit)),
          c.peer_median != null ? ["   your level ", fmtValue(c.peer_median, c.unit)] : null,
          c.tier_median != null && tierName ? [`   ${tierName} `, fmtValue(c.tier_median, c.unit)] : null,
          "   top ", fmtValue(c.median, c.unit))),
      pbar(c)))) : h("p", { class: "muted" }, "Nothing clearly below the benchmark."),
    h("p", { class: "small muted", style: { marginTop: "0.9rem" } }, "Dot: where your game lands among top players' games. Grey band: their middle half. \"Your level\" is the median of recent games by players you get matched with."));

  const lobby = r.lobby?.metrics?.length ? h("div", { class: "panel", style: { marginTop: "1rem" } },
    h("h3", { style: { marginBottom: "0.7rem" } }, "In this lobby"),
    h("ul", { class: "rank-list" }, r.lobby.metrics.map((m) =>
      h("li", {}, m.label, h("span", {}, h("b", {}, ordinal(m.rank)), ` of ${m.of}`)))),
    r.lobby.lane_opponents?.length ? h("p", { class: "small muted", style: { marginTop: "0.8rem" } },
      `Lane opponents at 10:00: ${r.lobby.lane_opponents.map((o) => `${o.hero} ${souls(o.nw_10)}`).join(", ")}; you ${souls(byKey.nw_10?.value)}.`) : null) : null;

  const econ = economyWindow(r.economy, { tierName, title: "Your souls at 10:00, by source",
    note: "Trooper souls come in two parts: the last hit, then an orb you have to shoot before the enemy denies it." });
  return h("div", {}, olderNote(r, meta), postGame(meta, matchId, r.player.slot), context,
    h("div", { class: "split" }, written, h("div", {}, gapList, lobby)), econ ? h("div", { style: { marginTop: "1.6rem" } }, econ) : null);
}

const FIGHT_STATUS = {
  fought: ["Fought", ""], died: ["Fought, died", "down"], "died first": ["Died first", "down"],
  dead: ["Dead already", "muted"], elsewhere: ["Not there", "down"],
};

function fightsPane(r, _meta, matchId) {
  const fights = r.fights ?? [];
  if (!fights.length) return h("p", { class: "muted" }, "No team fights detected in this match.");
  const there = fights.filter((f) => ["fought", "died", "died first"].includes(f.you)).length;
  const first = fights.filter((f) => f.you === "died first").length;
  const won = fights.filter((f) => f.result === "won").length;
  return h("div", {},
    h("p", { class: "lede", style: { marginBottom: "1rem" } },
      `${fights.length} team fights (6+ heroes in combat, at least 2 per side). You were in ${there}, died first on your team in ${first}, and your team won ${won}. ` +
      "Times open the replay 10 seconds before the fight."),
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "You"), h("th", { class: "num" }, "Heroes"),
        h("th", { class: "num" }, "Kills / losses"), h("th", {}, "Result"), h("th", {}, "First to die"))),
      h("tbody", {}, fights.map((f) => {
        const [label, cls] = FIGHT_STATUS[f.you] ?? [f.you, ""];
        return h("tr", {},
          h("td", {}, h("a", { href: `#/match/${matchId}?t=${Math.max(0, f.start - 10)}` }, clock(f.start)), h("span", { class: "muted small" }, ` ${f.end - f.start + 1} s`)),
          h("td", { class: cls }, label),
          h("td", { class: "num" }, `${f.allies} v ${f.enemies}`),
          h("td", { class: "num" }, `${f.killed} / ${f.lost}`),
          h("td", { class: f.result === "won" ? "up" : f.result === "lost" ? "down" : "muted" }, f.result),
          h("td", {}, f.first_death ?? "–"));
      }))));
}

function deathsPane(r, _meta, matchId) {
  if (!r.deaths.length) return h("p", { class: "muted" }, "No deaths. Nice.");
  return h("div", {},
    h("p", { class: "lede", style: { marginBottom: "1rem" } }, "Near means within about 1,500 units when you died. Each time opens the replay 10 seconds earlier."),
    h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Time"), h("th", {}, "Killed by"), h("th", {}, "Where"),
        h("th", { class: "num" }, "Teammates near"), h("th", { class: "num" }, "Enemies near"), h("th", { class: "num" }, "Respawn"))),
      h("tbody", {}, r.deaths.map((d) => h("tr", {},
        h("td", {}, h("a", { href: `#/match/${matchId}?t=${Math.max(0, d.t - 10)}` }, clock(d.t))),
        h("td", {}, d.killer),
        h("td", {}, `${ZONE_LABEL[d.zone] ?? "–"}${d.enemy_half && !String(d.zone).endsWith("enemy") ? ", enemy half" : ""}`),
        h("td", { class: `num ${d.allies_near === 0 ? "down" : ""}` }, d.allies_near),
        h("td", { class: `num ${d.enemies_near > d.allies_near + 1 ? "down" : ""}` }, d.enemies_near),
        h("td", { class: "num" }, `${d.respawn_s} s`))))));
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
        `Spirit resist: ${dt.spirit_resist_items.join(", ") || "none"}. Bullet resist: ${dt.bullet_resist_items.join(", ") || "none"}.`)));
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
