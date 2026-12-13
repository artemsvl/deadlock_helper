// Hero page, "By rank": the hero at every rank tier from deadlock-api's ranked analytics (every ranked
// match since the patch, not only the ones built here). Win rate as diverging columns around 50%,
// pick rate, how the main measures change with rank, then items and ability orders at one tier.
// Colours: the dataviz-validated won/lost pair (teal above 50%, terracotta below); text stays in text colours.
import { abilityIcon, api, clock, h, pct } from "../ui.js";

const fmt = (v, unit) => {
  if (v == null) return "–";
  if (unit === "pct") return pct(v);
  if (unit === "ratio") return v.toFixed(2);
  if (unit === "count") return Number.isInteger(v) ? String(v) : v.toFixed(1);
  return Math.round(v).toLocaleString();
};

export function ranksSection(heroId, meta, name, params, link) {
  const body = h("div", {}, h("p", { class: "loading" },
    "Reading ranked stats for every rank. The first time for a hero this takes about a minute, then it's kept for a day…"));
  const section = h("section", { class: "section hr-page" }, body);
  api(`/api/heroes/${heroId}/ranks`).then((v) => {
    if (!v.tiers.length) {
      body.replaceChildren(h("p", { class: "empty" }, `No ranked stats for ${name} came back from deadlock-api.com. Try again later.`));
      return;
    }
    const wanted = Number(params.get("rank"));
    const tiers = v.tiers.map((t) => t.tier);
    const selected = tiers.includes(wanted) ? wanted : tiers.includes(v.your_tier) ? v.your_tier : tiers[Math.floor(tiers.length / 2)];
    body.replaceChildren(...view(v, meta, name, selected, heroId, link));
  }).catch((err) => body.replaceChildren(h("p", { class: "error" }, `Couldn't read the ranked stats: ${err.message}`)));
  return section;
}

const rankInfo = (meta, tier) => (meta.ranks ?? []).find((r) => r.tier === tier) ?? { name: `Tier ${tier}` };

function view(v, meta, name, selected, heroId, link) {
  const ts = v.tiers;
  const first = ts[0], last = ts.at(-1);
  const since = v.since ? new Date(v.since).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : null;
  const trend = first.place && last.place && Math.abs(first.place - last.place) >= 5
    ? `${name} ${last.place < first.place ? "gets stronger" : "gets weaker"} with rank: ${ordinal(first.place)} of ${first.of} heroes by win rate at ${rankInfo(meta, first.tier).name}, ${ordinal(last.place)} at ${rankInfo(meta, last.tier).name}.`
    : `${name}'s win rate stays about level across ranks, from ${pct(first.win_rate, 1)} at ${rankInfo(meta, first.tier).name} to ${pct(last.win_rate, 1)} at ${rankInfo(meta, last.tier).name}.`;

  // win rate by rank: columns around 50%, ±8 points fills the half height
  const SCALE = 0.08;
  const cols = h("div", { class: "hr-cols", role: "list", "aria-label": "Win rate at each rank" }, ts.map((t) => {
    const d = t.win_rate - 0.5, frac = Math.min(Math.abs(d) / SCALE, 1) * 50;
    const r = rankInfo(meta, t.tier);
    return h("a", {
      class: `hr-col${t.tier === selected ? " on" : ""}${d >= 0 ? " high" : " low"}`, role: "listitem", href: link({ tab: "ranks", rank: String(t.tier) }),
      "aria-current": t.tier === selected ? "true" : null,
      "data-tip": `${r.name}: ${pct(t.win_rate, 1)} won in ${t.games.toLocaleString()} games (likely ${pct(t.win_rate_ci[0], 1)}–${pct(t.win_rate_ci[1], 1)}), ${ordinal(t.place)} of ${t.of} heroes; picked in ${pct(t.pick_rate)} of matches`,
    },
      h("span", { class: "val" }, pct(t.win_rate, 1)),
      h("span", { class: "bar", "aria-hidden": "true" }, h("i", { style: d >= 0 ? { bottom: "50%", height: `${frac}%` } : { top: "50%", height: `${frac}%` } })),
      r.image ? h("img", { src: r.image, alt: "", loading: "lazy" }) : null,
      h("span", { class: "nm" }, r.name),
      h("span", { class: "hr-pick" }, `picked ${pct(t.pick_rate)}`),
      t.tier === v.your_tier ? h("span", { class: "you" }, "your rank") : null);
  }));

  const sel = ts.find((t) => t.tier === selected);
  const detail = h("div", { class: "hr-detail" }, h("p", { class: "loading" }, "Reading items and ability orders…"));
  api(`/api/heroes/${heroId}/ranks/${selected}`).then((d) => detail.replaceChildren(...detailView(d, sel, meta, name)))
    .catch((err) => detail.replaceChildren(h("p", { class: "error" }, `Couldn't read this rank: ${err.message}`)));

  return [
    h("p", { class: "lede" }, `Every ranked match with ${name}${since ? ` since the ${since} patch` : ""}, from deadlock-api.com, by the match's average rank. `, h("b", {}, trend)),
    h("div", { class: "hr-panel" },
      h("h3", {}, "Win rate by rank"),
      h("p", { class: "hr-sub" }, "The middle line is 50%. Pick a rank for its items and ability orders."),
      cols),
    h("h2", { class: "hr-h2" }, "How the numbers change with rank"),
    h("p", { class: "lede" }, `The typical ${name} game at each rank; the highlighted point is ${rankInfo(meta, selected).name}. Useful for knowing what a normal game looks like one rank above yours.`),
    h("div", { class: "hr-multiples" }, v.measures.map((m) => mini(m, ts, selected, meta))),
    h("h2", { class: "hr-h2" }, `At ${rankInfo(meta, selected).name}`),
    detail,
  ];
}

// one measure across ranks: a small line with a dot per rank
function mini(m, ts, selected, meta) {
  const W = 260, H = 96, PX = 10, PT = 14, PB = 14;
  const vals = ts.map((t) => t.measures[m.key]).filter((x) => x != null);
  if (!vals.length) return null;
  let lo = Math.min(...vals), hi = Math.max(...vals);
  // the scale spans at least ±15% around the middle: a flat measure (deaths 5 or 6) shouldn't look like a cliff
  const mid = (lo + hi) / 2, half = Math.max((hi - lo) / 2, Math.abs(mid) * 0.15 || 1);
  lo = mid - half; hi = mid + half;
  const x = (i) => PX + (i / Math.max(ts.length - 1, 1)) * (W - 2 * PX);
  const y = (val) => PT + (1 - (val - lo) / (hi - lo)) * (H - PT - PB);
  const pts = ts.map((t, i) => ({ t, i, val: t.measures[m.key] })).filter((p) => p.val != null);
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${m.label} by rank: ${pts.map((p) => `${rankInfo(meta, p.t.tier).name} ${fmt(p.val, m.unit)}`).join(", ")}`);
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", pts.map((p, k) => `${k ? "L" : "M"}${x(p.i).toFixed(1)},${y(p.val).toFixed(1)}`).join(" "));
  path.setAttribute("class", "ln");
  svg.append(path);
  for (const p of pts) {
    const c = document.createElementNS(ns, "circle");
    c.setAttribute("cx", x(p.i)); c.setAttribute("cy", y(p.val)); c.setAttribute("r", p.t.tier === selected ? 5 : 3);
    c.setAttribute("class", p.t.tier === selected ? "pt on" : "pt");
    c.setAttribute("data-tip", `${rankInfo(meta, p.t.tier).name}: ${fmt(p.val, m.unit)}`);
    svg.append(c);
  }
  const s = pts.find((p) => p.t.tier === selected);
  const firstV = pts[0].val, lastV = pts.at(-1).val;
  const change = firstV ? (lastV - firstV) / Math.abs(firstV) : 0;
  return h("div", { class: "hr-mini" },
    h("div", { class: "top" }, h("h4", {}, m.label), h("b", {}, s ? fmt(s.val, m.unit) : "–")),
    svg,
    h("p", {}, Math.abs(change) < 0.03 ? "about the same at every rank"
      : `${change > 0 ? "rises" : "falls"} ${Math.round(Math.abs(change) * 100)}% from the lowest rank to the highest`));
}

function detailView(d, t, meta, name) {
  const kpi = (value, label, tip) => h("div", { class: "hr-kpi", "data-tip": tip ?? null }, h("b", {}, value), h("span", {}, label));
  const items = d.items.filter((i) => meta.items[i.item_id]);
  const itemRows = items.map((i) => h("li", { tabindex: 0, "data-item": i.item_id, "data-tip": meta.items[i.item_id].name },
    h("span", { class: `ic slot-${meta.items[i.item_id].slot ?? "weapon"}` }, h("img", { src: meta.items[i.item_id].icon ?? "", alt: "" })),
    h("span", { class: "txt" }, h("b", {}, meta.items[i.item_id].name), h("small", {}, i.buy_s ? `bought around ${clock(i.buy_s)}` : "")),
    h("span", { class: "num" }, h("b", {}, pct(i.share)), h("small", {}, "of games")),
    h("span", { class: "num" }, h("b", {}, pct(i.win_rate, 1)), h("small", { class: i.vs_hero == null ? "" : i.vs_hero >= 0.005 ? "hr-pos" : i.vs_hero <= -0.005 ? "hr-neg" : "" },
      h("i", { "aria-hidden": "true" }), i.vs_hero == null ? "" : `${i.vs_hero >= 0 ? "+" : "−"}${Math.abs(i.vs_hero * 100).toFixed(1)} pts`))));
  const orders = d.orders.map((o, k) => h("div", { class: "hr-order" },
    h("div", { class: "head" }, h("b", {}, k === 0 ? "Most common" : `${ordinal(k + 1)} most common`),
      h("span", {}, `${pct(o.share)} of games, ${pct(o.win_rate, 1)} won`)),
    h("div", { class: "seq" }, o.abilities.slice(0, 15).map((a, i) => h("span", { class: "step" }, abilityIcon(meta, a, { size: 28 }), h("small", {}, i + 1))))));
  return [
    h("div", { class: "hr-kpis" },
      kpi(t.games.toLocaleString(), "ranked games"),
      kpi(pct(t.win_rate, 1), "won", `Likely ${pct(t.win_rate_ci[0], 1)}–${pct(t.win_rate_ci[1], 1)} with this many games`),
      kpi(`${ordinal(t.place)} of ${t.of}`, "heroes by win rate", "Among heroes with at least 200 games at this rank"),
      kpi(pct(t.pick_rate), "of matches have this hero"),
      kpi(t.measures.kda != null ? t.measures.kda.toFixed(2) : "–", "typical KDA")),
    h("div", { class: "hr-cols2" },
      h("div", { class: "hr-panel" },
        h("h3", {}, "Items at this rank"),
        h("p", { class: "hr-sub" }, `Bought in at least 4% of ${name}'s games, most common first. The points compare the win rate with the item to ${name}'s ${pct(d.win_rate, 1)}; late items lean positive because games that reach them are going well. Hover an item for what it does.`),
        itemRows.length ? h("ul", { class: "hr-items" }, itemRows) : h("p", { class: "muted small" }, "No item stats for this rank.")),
      h("div", { class: "hr-panel" },
        h("h3", {}, "Ability orders"),
        h("p", { class: "hr-sub" }, "The full order of ability points, from the first to the fifteenth."),
        orders.length ? orders : h("p", { class: "muted small" }, "No ability orders for this rank."))),
  ];
}

function ordinal(n) {
  if (n == null) return "–";
  const s = n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] ?? "th";
  return `${n}${s}`;
}
