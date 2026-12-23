// Exact hero & NPC damage dealt vs. taken during laning (0–9:00) and full game.
// Used on Overview -> Habits (medians + per-game breakdown) and Game Review -> Summary.
import { h, heroIcon, heroName, ordinal, pct, stamp } from "../ui.js";

const fmtInt = (v) => (v == null ? "–" : Math.round(v).toLocaleString());
const fmtSigned = (v) => {
  if (v == null) return "–";
  const r = Math.round(v);
  return r > 0 ? `+${r.toLocaleString()}` : r < 0 ? `−${Math.abs(r).toLocaleString()}` : "0";
};
const fmtK = (v) => {
  if (v == null) return "–";
  const a = Math.abs(v);
  const s = a >= 10000 ? `${(a / 1000).toFixed(1)}k` : Math.round(a).toLocaleString();
  return v < 0 ? `−${s}` : s;
};
const fmtRatio = (v) => (v == null ? "–" : `${v.toFixed(2)}×`);
const day = (unix) => new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });

function barRow(label, value, maxVal, color, { muted = false, tip = null } = {}) {
  const w = maxVal > 0 && value != null ? Math.min(100, Math.max((value / maxVal) * 100, value > 0 ? 1.5 : 0)) : 0;
  return h("div", { class: `dm-row${muted ? " muted" : ""}`, "data-tip": tip },
    h("span", { class: "dm-lbl" }, label),
    h("span", { class: "dm-val" }, fmtInt(value)),
    h("div", { class: "dm-track" }, h("span", { class: "dm-fill", style: { width: `${w}%`, background: color } })));
}

function phasePanel(title, sub, blk, { isLane = false, multi = false } = {}) {
  if (!blk) return null;
  const maxVal = Math.max(blk.dealt ?? 0, blk.taken ?? 0, isLane ? (blk.opp_dealt ?? 0) : 0, 1);
  const netCls = (blk.net ?? 0) > 200 ? "ahead" : (blk.net ?? 0) < -200 ? "behind" : "";
  const ratioCls = (blk.ratio ?? 1) >= 1.05 ? "ahead" : (blk.ratio ?? 1) <= 0.8 ? "behind" : "";

  const facts = [
    h("div", { class: "dm-stat" },
      h("span", {}, "Net (dealt − taken)"),
      h("b", { class: netCls }, fmtSigned(blk.net))),
    h("div", { class: "dm-stat" },
      h("span", {}, "Dealt / taken"),
      h("b", { class: ratioCls }, fmtRatio(blk.ratio))),
  ];
  if (isLane && blk.opp_dealt != null) {
    const oppCls = (blk.vs_opp_dealt ?? 0) > 200 ? "ahead" : (blk.vs_opp_dealt ?? 0) < -200 ? "behind" : "";
    facts.push(h("div", { class: "dm-stat", "data-tip": "Your 0–9:00 hero damage minus the average of your lane opponents' 0–9:00 hero damage." },
      h("span", {}, "vs. lane opp dealt"),
      h("b", { class: oppCls }, fmtSigned(blk.vs_opp_dealt))));
  } else if (!isLane && blk.team_dealt_share != null) {
    facts.push(h("div", { class: "dm-stat" },
      h("span", {}, "Team hero dmg share"),
      h("b", {}, pct(blk.team_dealt_share))));
  }
  if (!isLane && !multi && blk.lobby_dealt_rank != null) {
    facts.push(h("div", { class: "dm-stat" },
      h("span", {}, "Lobby rank (dealt · taken)"),
      h("b", {}, `${ordinal(blk.lobby_dealt_rank)} · ${ordinal(blk.lobby_taken_rank)}`)));
  }

  const extras = [
    ["Mitigated", blk.mitigated],
    blk.absorbed ? ["Absorbed", blk.absorbed] : null,
    blk.healing ? ["Healing", blk.healing] : null,
    ["Troopers", blk.troopers],
    !isLane && blk.objectives != null ? ["Objectives", blk.objectives] : null,
  ].filter(Boolean);

  return h("div", { class: "dm-panel" },
    h("div", { class: "dm-head" }, h("h3", {}, title), h("small", { class: "muted" }, sub)),
    h("div", { class: "dm-bars" },
      barRow("Hero damage dealt", blk.dealt, maxVal, "#d07a12", { tip: "Post-resist damage dealt to enemy heroes." }),
      barRow("Hero damage taken", blk.taken, maxVal, "#c9564e", { tip: "Post-resist damage taken from enemy heroes." }),
      isLane && blk.opp_dealt != null
        ? barRow("Lane opp dealt (avg)", blk.opp_dealt, maxVal, "#6f7c78", { muted: true, tip: "Mean 0–9:00 hero damage dealt by your lane opponents." })
        : null),
    h("div", { class: "dm-stats" }, facts),
    h("div", { class: "dm-extras small muted" },
      extras.map(([k, v]) => h("span", {}, `${k} `, h("b", {}, fmtK(v))))));
}

export function damageSummaryWindow(ds, { meta = null, account = null, title = "Damage dealt & taken (laning vs. total)" } = {}) {
  if (!ds || !ds.total) return null;
  const multi = Array.isArray(ds.per_game) && ds.per_game.length > 0;

  const table = multi ? h("details", { class: "le-games", open: true },
    h("summary", {}, `Per-game damage breakdown (${ds.per_game.length} games)`),
    h("div", { class: "table-scroll ov-panel", style: { marginTop: "0.6rem" } },
      h("table", { class: "ov-table le-table" },
        h("thead", {}, h("tr", {},
          ["Game", "W/L", "Lane dealt", "Lane taken", "Lane net", "Opp dealt", "Total dealt", "Total taken", "Total net", "Mitigated", "Obj dmg"].map((c, i) =>
            h("th", { class: i >= 2 ? "num" : null }, c)))),
        h("tbody", {}, ds.per_game.map((g) => {
          const href = account != null ? `#/review/${g.match_id}/${account}` : null;
          const heroCell = h("span", { class: "ov-hero" },
            meta ? heroIcon(meta, g.hero_id, { small: true }) : null,
            meta ? heroName(meta, g.hero_id) : `#${g.hero_id}`,
            g.start_time ? h("small", { class: "muted" }, ` ${day(g.start_time)}`) : null);
          const l = g.lane || {}, t = g.total || {};
          const lNetCls = (l.net ?? 0) > 200 ? " le-pos" : (l.net ?? 0) < -400 ? " le-neg" : "";
          const tNetCls = (t.net ?? 0) > 1000 ? " le-pos" : (t.net ?? 0) < -2000 ? " le-neg" : "";
          return h("tr", {},
            h("td", {}, href ? h("a", { href }, heroCell) : heroCell),
            h("td", {}, stamp(g.won ? "W" : "L", { won: g.won })),
            h("td", { class: "num" }, fmtInt(l.dealt)),
            h("td", { class: "num muted" }, fmtInt(l.taken)),
            h("td", { class: `num${lNetCls}` }, fmtSigned(l.net)),
            h("td", { class: "num muted" }, fmtInt(l.opp_dealt)),
            h("td", { class: "num" }, fmtInt(t.dealt)),
            h("td", { class: "num muted" }, fmtInt(t.taken)),
            h("td", { class: `num${tNetCls}` }, fmtSigned(t.net)),
            h("td", { class: "num muted" }, fmtInt(t.mitigated)),
            h("td", { class: "num muted" }, fmtInt(t.objectives)));
        }))))) : null;

  return h("section", { class: "window damage-summary" },
    h("header", { class: "window-title" },
      h("h2", {}, title),
      h("small", {}, multi ? `median of ${ds.games} games · exact snapshots` : "exact 9:00 & final snapshots")),
    h("div", { class: "window-body" },
      h("div", { class: "dm-grid" },
        phasePanel("Laning (0–9:00)", "exact 9:00 snapshot", ds.lane, { isLane: true, multi }),
        phasePanel("Full game", "final match snapshot", ds.total, { isLane: false, multi })),
      table,
      h("p", { class: "small muted", style: { marginTop: "0.85rem" } },
        "Post-resist hero damage from Valve's exact 9:00 and end-of-match stat snapshots. ",
        "For per-ability sources and damage taken per enemy hero over time, open any game's Souls & damage tab.")));
}
