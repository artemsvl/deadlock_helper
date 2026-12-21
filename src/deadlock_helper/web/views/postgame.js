// Post-game screen at the top of a review, like the game's end screen: result, the soul lead
// over time, and both teams' scoreboards with final items.
import { api, clock, cssVar, h, heroName, itemIcon, loadPlot, plotStyle, souls, soulsTag, TEAM_NAMES, TEAM_PORTRAITS } from "../ui.js";

// one download per match for the two halves of the screen (the chart at the top of a review, the boards lower down)
const matchCache = new Map();
const loadMatch = (matchId) => {
  if (!matchCache.has(matchId)) {
    matchCache.clear();
    matchCache.set(matchId, api(`/api/matches/${matchId}`).catch((e) => { matchCache.delete(matchId); throw e; }));
  }
  return matchCache.get(matchId);
};

// parts: "head" (result line), "chart" (soul lead), "boards" (both teams).
export function postGame(meta, matchId, slot, { parts = ["head", "chart", "boards"], title = "Post-game", note = "Soul lead and both teams' final builds" } = {}) {
  const box = h("section", { class: "window postgame" },
    h("header", { class: "window-title" }, h("h2", {}, title), h("small", {}, note)),
    h("div", { class: "window-body" }, h("p", { class: "loading", style: { padding: "1rem 0" } }, "Loading the match…")));
  Promise.all([loadMatch(matchId), parts.includes("chart") ? loadPlot().catch(() => null) : null])
    .then(([m, Plot]) => {
      const body = box.querySelector(".window-body");
      const [header, chart, legend, boards] = content(meta, m, slot, Plot, Math.max(320, body.clientWidth - 36));
      body.replaceChildren(...[parts.includes("head") ? header : null, ...(parts.includes("chart") ? [chart, legend] : []), parts.includes("boards") ? boards : null].filter(Boolean));
    })
    .catch((err) => box.querySelector(".window-body").replaceChildren(h("p", { class: "error" }, `Couldn't load the match: ${err.message}`)));
  return box;
}

function content(meta, m, slot, Plot, width = 640) {
  const me = m.players.find((p) => p.player_slot === slot) ?? m.players[0];
  const myTeam = me.team;
  const won = m.match.winning_team === myTeam;
  const kills = [0, 1].map((t) => m.players.filter((p) => p.team === t).reduce((a, p) => a + (p.kills ?? 0), 0));

  // team souls at each snapshot, plus the final totals at the end of the game
  const byTime = new Map();
  for (const p of m.players) {
    for (const [t, nw] of m.souls[p.player_slot] ?? []) {
      const row = byTime.get(t) ?? [0, 0];
      row[p.team] += nw;
      byTime.set(t, row);
    }
  }
  const end = m.match.duration_s;
  byTime.set(end, [0, 1].map((t) => m.players.filter((p) => p.team === t).reduce((a, p) => a + (p.net_worth ?? 0), 0)));
  const lead = [[0, 0], ...[...byTime.entries()].sort((a, b) => a[0] - b[0]).map(([t, v]) => [t, v[myTeam] - v[1 - myTeam]])]
    .map(([t, d]) => ({ t: t / 60, d, up: Math.max(0, d), down: Math.min(0, d) }));
  const maxAbs = Math.max(2000, ...lead.map((x) => Math.abs(x.d)));

  const header = h("div", { class: "pg-head" },
    h("span", { class: `pg-result ${won ? "won" : "lost"}` }, won ? "Victory" : "Defeat"),
    h("span", { class: "pg-score" },
      h("b", { class: `t${myTeam}` }, kills[myTeam]), h("span", {}, "kills"), h("b", { class: `t${1 - myTeam}` }, kills[1 - myTeam])),
    h("span", { class: "muted" }, `${clock(end)} long`),
    h("span", { class: "muted" }, (() => {
      const best = Math.max(0, ...lead.map((x) => x.d)), worst = Math.max(0, ...lead.map((x) => -x.d));
      return [best > 0 ? `Biggest lead ${souls(best)}` : "Never ahead", worst > 0 ? `biggest deficit ${souls(worst)}` : "never behind"].join(", ");
    })()));

  let chart = null;
  if (Plot && lead.length > 2) {
    const good = "#5fe69e", bad = "#ff7a52";
    chart = Plot.plot({
      width, height: 200, marginLeft: 52, marginRight: 14, marginTop: 12, marginBottom: 28, style: plotStyle(),
      x: { label: null, tickFormat: (v) => `${v}:00`, ticks: 8, domain: [0, end / 60] },
      y: { label: null, domain: [-maxAbs * 1.08, maxAbs * 1.08], tickFormat: (v) => (v === 0 ? "even" : `${v > 0 ? "+" : "−"}${souls(Math.abs(v))}`), ticks: 5, grid: true },
      marks: [
        Plot.rectX(m.fights ?? [], { x1: (f) => f[0] / 60, x2: (f) => f[1] / 60, y1: -maxAbs * 1.08, y2: maxAbs * 1.08, fill: cssVar("--bone"), fillOpacity: 0.06 }),
        Plot.areaY(lead, { x: "t", y: "up", fill: good, fillOpacity: 0.28, curve: "monotone-x" }),
        Plot.areaY(lead, { x: "t", y: "down", fill: bad, fillOpacity: 0.28, curve: "monotone-x" }),
        Plot.ruleY([0], { stroke: cssVar("--bone-3"), strokeOpacity: 0.6 }),
        Plot.line(lead, { x: "t", y: "d", stroke: cssVar("--bone"), strokeWidth: 2, curve: "monotone-x" }),
        Plot.dot(lead.slice(1), { x: "t", y: "d", r: 2.5, fill: cssVar("--bone") }),
        Plot.tip(lead.slice(1), Plot.pointerX({ x: "t", y: "d", title: (x) => `${clock(x.t * 60)}\n${x.d >= 0 ? "Your team ahead by" : "Your team behind by"} ${souls(Math.abs(x.d))} souls` })),
      ],
    });
    chart.setAttribute("aria-label", "Your team's soul lead over the game");
  }
  const legend = h("p", { class: "small muted", style: { margin: "0.2rem 0 1rem" } },
    "Above the line your team had more souls; below, the enemy did. Light bands are team fights.");

  const board = (team) => h("div", { class: `pg-team t${team}` },
    h("h3", {}, h("img", { class: "patron", src: TEAM_PORTRAITS[team], alt: "" }), `${TEAM_NAMES[team] ?? `Team ${team}`}${team === myTeam ? " (your team)" : ""}`, m.match.winning_team === team ? h("span", { class: "pg-win" }, "won") : null),
    // one grid row per player: every row the same height (items always take a 2 × 6 block)
    h("div", { class: "pg-rows", role: "list" },
      m.players.filter((p) => p.team === team).sort((a, b) => (b.net_worth ?? 0) - (a.net_worth ?? 0)).map((p) => {
        const items = finalItems(m.items[p.player_slot] ?? [], meta);
        return h("div", { class: `pg-row${p.player_slot === slot ? " me" : ""}`, role: "listitem" },
          // hero, then the player's name; another player's name opens their profile
          h(p.player_slot !== slot && p.account_id ? "a" : "span", { class: "pg-hero", href: p.player_slot !== slot && p.account_id ? `#/player/${p.account_id}` : null,
            "data-tip": p.player_slot !== slot && p.account_id ? `Open ${p.name ?? p.lb_name ?? "this player"}'s games` : null },
            h("img", { src: meta.heroes[p.hero_id]?.icon ?? "", alt: "" }),
            h("span", { class: "pg-name" }, h("b", {}, heroName(meta, p.hero_id)),
              p.player_slot === slot ? h("small", {}, "you") : (p.name ?? p.lb_name) ? h("small", {}, p.name ?? p.lb_name) : null)),
          h("span", { class: "pg-kda", "aria-label": "Kills / deaths / assists" }, `${p.kills}/${p.deaths}/${p.assists}`),
          h("span", { class: "pg-souls" }, soulsTag(p.net_worth)),
          h("span", { class: "pg-items" }, items.map((id) => h("span", { class: `pg-item slot-${meta.items[id]?.slot ?? "weapon"}` }, itemIcon(meta, id))),
            Array.from({ length: Math.max(0, 12 - items.length) }, () => h("span", { class: "pg-item vacant", "aria-hidden": "true" }))));
      })));

  return [header, chart ? h("div", { class: "chart" }, chart) : null, chart ? legend : null,
    h("div", { class: "pg-teams" }, board(myTeam), board(1 - myTeam))];
}

// What a player ended with: bought and never sold, grouped like the game's inventory
// (weapon, vitality, spirit), most expensive first inside each.
const SLOT_ORDER = { weapon: 0, vitality: 1, spirit: 2 };
function finalItems(rows, meta) {
  const kept = rows.filter(([id, , sold]) => sold == null && meta.items[id])
    .sort((a, b) => (meta.items[b[0]].cost ?? 0) - (meta.items[a[0]].cost ?? 0) || a[1] - b[1])
    .slice(0, 12);
  return kept.sort((a, b) => (SLOT_ORDER[meta.items[a[0]].slot] ?? 3) - (SLOT_ORDER[meta.items[b[0]].slot] ?? 3)
    || (meta.items[b[0]].cost ?? 0) - (meta.items[a[0]].cost ?? 0)).map(([id]) => id);
}
