// About the data: where the numbers come from and how well our estimates match each match's
// own ground truth (death feed, soul income, structure kills).
import { api, h, pct } from "../ui.js";
import { gradeExplainer } from "./grades.js";

export async function renderAbout(view, params = null) {
  const v = await api("/api/validation");
  const pt = v.path_timing ?? {}, z = v.zones ?? {}, f = v.fights ?? {};
  const ds = v.dataset ?? {};
  const n = (x) => (x == null ? "–" : Math.round(x).toLocaleString());

  const check = (title, verdict, lines, note) => h("section", { class: "window" },
    h("header", { class: "window-title" }, h("h3", {}, title), verdict ? h("small", {}, verdict) : null),
    h("div", { class: "window-body" },
      h("ul", { class: "habit-list", style: { margin: 0 } }, lines.filter(Boolean).map((l) => h("li", {}, l))),
      note ? h("p", { class: "small muted", style: { marginTop: "0.8rem" } }, note) : null));

  view.replaceChildren(
    h("header", { class: "banner" }, h("div", { class: "banner-grid" }, h("span"),
      h("div", {}, h("h1", {}, "About the data"),
        h("p", { class: "lede", style: { marginTop: "0.6rem" } },
          `${n(ds.matches)} high-level matches from deadlock-api.com. Zones, fights and lane results are our own estimates from each hero's path, so we check them against what each match records directly.`)))),
    h("div", { class: "about-grid" },
      check("Path timing", pt.median_distance != null ? `median ${n(pt.median_distance)} units off` : null, [
        pt.deaths ? [h("b", {}, `${n(pt.median_distance)} units`), ` median distance between where our path puts a hero when they die and where the death feed says they died (${pct(pt.within_1000)} within 1,000).`] : "Not enough data yet.",
        pt.median_distance_if_10s_off != null ? `If our clock were 10 seconds off, it would be ${n(pt.median_distance_if_10s_off)} units.` : null,
      ], "A hero covers roughly 300–400 units a second; the map is about 20,000 across. Replays and per-minute positions are lined up on this clock."),
      check("Zones", z.jungle_farmers_seen_in_jungle != null ? `${pct(z.jungle_farmers_seen_in_jungle, 1)} of jungle farmers found` : null, [
        z.players ? [h("b", {}, pct(z.jungle_farmers_seen_in_jungle, 1)), ` of the ${n(z.jungle_farmers)} players who made 800+ souls from neutrals by 10:00 are ones we placed in the jungle.`] : "Not enough data yet.",
        ...(z.neutral_souls_by_jungle_time ?? []).map((b) => `${b.jungle_s} s in the jungle (first 10 min): median ${n(b.median_neutral_souls)} neutral souls, ${n(b.players)} players`),
      ], "Time in a zone and souls from it line up but not perfectly: heroes also pass through the jungle without farming, and lane income depends on how the lane goes."),
      check("Fights", f.killer_among_participants != null ? `killer found in ${pct(f.killer_among_participants, 1)}` : null, [
        f.fights ? [h("b", {}, pct(f.killer_among_participants, 1)), " of deaths in a detected fight were by a hero we counted in that fight."] : "Not enough data yet.",
        f.deaths_in_fights != null ? `${pct(f.deaths_in_fights)} of all deaths happen inside a detected fight; the rest are pickoffs.` : null,
        f.winner_takes_next_structure != null ? `After a team fight, the side we call the winner takes the next structure within 90 s in ${pct(f.winner_takes_next_structure)} of ${n(f.team_fights_followed_by_structure)} cases.` : null,
      ], null),
      h("section", { class: "window" },
        h("header", { class: "window-title" }, h("h3", {}, "Reading the numbers")),
        h("div", { class: "window-body" }, h("ul", { class: "habit-list", style: { margin: 0 } },
          h("li", {}, "Win rates describe these games; they don't show cause. Players who pick a style may simply be better."),
          h("li", {}, "Ranges like ", h("span", { class: "range" }, "52–60%"), " show how far a rate could be from the truth with that many games (95% range)."),
          h("li", {}, "Matchup and lineup numbers are pulled toward the hero's overall rate, so a handful of games can't produce an extreme result."),
          h("li", {}, "\"Top players\" means games with leaderboard players since the latest patch; \"your level\" means recent games of the players you get matched with."))))),
    gradeExplainer(),
  );
  if (params?.get("section") === "grades") requestAnimationFrame(() => document.getElementById("grades")?.scrollIntoView({ block: "start" }));
  return null;
}
