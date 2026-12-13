// Where the souls at 10:00 came from: you next to your level, the next rank tier and top
// players, as stacked bars by source, plus orb securing, missed troopers and souls lost.
import { h, pct, souls } from "../ui.js";

// Categorical colours, in this order (dataviz validator on the dark surface: passes; the
// yellow/red pair is close for deuteranopes, so every segment also carries a text label).
const GROUPS = [
  ["lasthits", "Trooper last hits", "#d07a12"],
  ["orbs", "Orbs secured", "#5486cf"],
  ["jungle", "Jungle", "#4a9e5c"],
  ["heroes", "Kills and assists", "#a874d1"],
  ["objectives", "Objectives and breakables", "#c9564e"],
  ["other", "Denies and other", "#a39327"],
];

export function economyWindow(econ, { tierName = null, title = "Where the souls you earned by 10:00 came from", note = null } = {}) {
  if (!econ?.you) return null;
  const rows = [["You", econ.you, true], ["Your level", econ.level], [tierName ?? "Next tier", tierName ? econ.tier : null], ["Top players", econ.top]]
    .filter(([, v]) => v);
  const total = (v) => GROUPS.reduce((a, [k]) => a + (v[k] ?? 0), 0);
  const max = Math.max(...rows.map(([, v]) => total(v)));
  const target = econ.tier ?? econ.level ?? econ.top;
  const targetName = econ.tier ? tierName : econ.level ? "players at your level" : "top players";
  const gaps = target ? GROUPS.map(([k, label]) => [label, (target[k] ?? 0) - (econ.you[k] ?? 0)]).sort((a, b) => b[1] - a[1]) : [];
  const biggest = gaps.find(([, d]) => d > 150);

  const bar = (v) => h("div", { class: "eco-bar", style: { width: `${(total(v) / max) * 100}%` } },
    GROUPS.map(([k, label, color]) => {
      const w = (v[k] ?? 0) / total(v) * 100;
      return w > 0 ? h("span", { style: { width: `${w}%`, background: color }, "data-tip": `${label}: ${souls(v[k])} souls` },
        w >= 11 ? souls(v[k]) : "") : null;
    }));

  const fact = (label, key, fmt, lowerBetter = false) => {
    const y = econ.you[key];
    if (y == null) return null;
    const ref = target?.[key];
    const worse = ref != null && (lowerBetter ? y > ref * 1.1 : y < ref * 0.9);
    return h("div", { class: "eco-fact" }, h("span", {}, label), h("b", { class: worse ? "behind" : "" }, fmt(y)),
      ref != null ? h("small", {}, `${targetName} ${fmt(ref)}`) : null);
  };

  return h("section", { class: "window economy" },
    h("header", { class: "window-title" }, h("h2", {}, title), h("small", {}, econ.games ? `median of your last ${econ.games} games` : "this game")),
    h("div", { class: "window-body" },
      biggest ? h("p", { class: "eco-lead" }, `Biggest difference from ${targetName}: `, h("b", {}, biggest[0].toLowerCase()),
        `, about ${souls(biggest[1])} fewer souls by 10:00.`) : null,
      h("div", { class: "legend eco-legend" }, GROUPS.map(([, label, color]) => h("span", {}, h("i", { style: { background: color } }), label))),
      h("div", { class: "eco-rows" }, rows.map(([name, v, me]) => h("div", { class: `eco-row${me ? " me" : ""}` },
        h("span", { class: "eco-name" }, name), h("span", { class: "eco-total" }, souls(total(v))), h("div", { class: "eco-track" }, bar(v))))),
      h("div", { class: "eco-facts" },
        fact("Trooper souls from secured orbs", "orb_share", (x) => pct(x)),
        fact("Troopers missed by 10:00", "missed", (x) => Math.round(x).toString(), true),
        fact("Souls lost on death by 10:00", "lost", (x) => souls(x), true)),
      h("p", { class: "small muted", style: { marginTop: "0.8rem" } }, note ? `${note} ` : "",
        "Souls earned only: \"souls at 10:00\" elsewhere is net worth, which also counts the 600 every player starts with and a few small sources.")));
}
