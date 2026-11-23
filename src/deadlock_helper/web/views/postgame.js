// Post-game screen at the top of a review, like the game's end screen: result, the soul lead
// over time, and both teams' scoreboards with final items.
import { api, clock, cssVar, h, heroName, itemIcon, loadPlot, plotStyle, souls, soulsTag, TEAM_NAMES, TEAM_PORTRAITS } from "../ui.js";

export function postGame(meta, matchId, slot) {
  const box = h("section", { class: "window postgame" },
    h("header", { class: "window-title" }, h("h2", {}, "Post-game"), h("small", {}, "Soul lead and both teams' final builds")),
    h("div", { class: "window-body" }, h("p", { class: "loading", style: { padding: "1rem 0" } }, "Loading the match…")));
  Promise.all([api(`/api/matches/${matchId}`), loadPlot().catch(() => null)])
    .then(([m, Plot]) => {
      const body = box.querySelector(".window-body");
      body.replaceChildren(...content(meta, m, slot, Plot, Math.max(320, body.clientWidth - 36)));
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
    h("table", { class: "pg-table" },
      h("tbody", {}, m.players.filter((p) => p.team === team).sort((a, b) => (b.net_worth ?? 0) - (a.net_worth ?? 0)).map((p) => {
        const items = finalItems(m.items[p.player_slot] ?? [], meta);
        return h("tr", { class: p.player_slot === slot ? "me" : "" },
          h("td", { class: "pg-hero" },
            h("img", { src: meta.heroes[p.hero_id]?.icon ?? "", alt: "" }),
            h("span", {}, h("b", {}, heroName(meta, p.hero_id)), p.lb_name ? h("small", {}, p.lb_name) : p.player_slot === slot ? h("small", {}, "you") : null)),
          h("td", { class: "pg-kda" }, `${p.kills}/${p.deaths}/${p.assists}`),
          h("td", { class: "pg-souls" }, soulsTag(p.net_worth)),
          h("td", { class: "pg-items" }, items.map((id) => itemIcon(meta, id))));
      }))));

  return [header, chart ? h("div", { class: "chart" }, chart) : null, chart ? legend : null,
    h("div", { class: "pg-teams" }, board(myTeam), board(1 - myTeam))];
}

// What a player ended with: bought and never sold, most expensive first.
function finalItems(rows, meta) {
  return rows.filter(([id, , sold]) => sold == null && meta.items[id])
    .sort((a, b) => (meta.items[b[0]].cost ?? 0) - (meta.items[a[0]].cost ?? 0) || a[1] - b[1])
    .slice(0, 12).map(([id]) => id);
}
