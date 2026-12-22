// Game grades (S, A+ … C-, D, F; grades.py): the letter emblem, the grade card on a review, and the explanation
// on the About page.
import { fmtValue, h, heroIcon, heroName, ordinal, pct } from "../ui.js";

const band = (letter) => (letter ?? "").charAt(0);
// a percentile reads as "better than N% of games", never as a place ("81st" looks like 81st of 100 players)
const pc = (v) => (v == null ? "–" : `${Math.round(v * 100)}%`);
// the benchmark behind every percentile: the high-level matches this app collects (see the About page)
const BENCH = "high-level games";
export const GRADE_HELP = "#/about?section=grades";
// same cut-offs as grades.py: lowest score percentile for each letter
export const CUTOFFS = [["S", 0.95], ["A+", 0.90], ["A", 0.83], ["A-", 0.75], ["B+", 0.63], ["B", 0.42], ["B-", 0.32],
  ["C+", 0.24], ["C", 0.17], ["C-", 0.11], ["D", 0.05], ["F", 0]];
export const LETTERS = CUTOFFS.map(([l]) => l);
export const letterFor = (p) => CUTOFFS.find(([, cut]) => p >= cut)[0];

// The emblem is the in-game HUD's ability-point diamond (hud__ability_point_indicator_active.png): a rounded
// diamond with a soft glow, letter upright. Colours from the game's UI: souls gold for S, the WON stamp's green
// for A, bone for B, the LOST stamp's orange for C, deep red for D. The letter itself carries the grade, so
// colour is never the only cue.
export function gradeBadge(letter, { size = "", award = null, tip = null } = {}) {
  if (!letter) return null;
  const base = letter.charAt(0), mod = letter.slice(1).replace("-", "\u2212");
  return h("span", { class: `gr-badge b-${base}${size ? ` ${size}` : ""}`, role: "img", "aria-label": `grade ${letter}`, "data-tip": tip ?? null },
    h("b", {}, base, mod ? h("sup", {}, mod) : null),
    award ? h("i", { class: "gr-award", "aria-label": award === "mvp" ? "best on the winning team" : "best on the losing team" }, award === "mvp" ? "MVP" : "ACE") : null);
}

const AWARD_TEXT = { mvp: "Best player on the winning team", ace: "Best player on the losing team" };

function fmtMeasure(m) {
  if (m.value == null) return "–";
  if (/share|rate|presence|participation/.test(m.key)) return pct(m.value);
  if (m.key === "unspent_minutes") return `${m.value.toFixed(1)} min of income`;
  if (/per_10|denies|deaths|powerups/.test(m.key)) return Number.isInteger(m.value) ? String(m.value) : m.value.toFixed(1);
  return fmtValue(m.value, Math.abs(m.value) >= 1000 ? "souls" : "number");
}

// the review's grade card: letter, place in this game, award, the five categories against the lobby and the team
export function gradeCard(meta, g, lobby, { you = "You", gameMvp = null, mvpBySlot = null } = {}) {
  if (!g) return null;
  // Every hero in the lobby row is a button: it shows that player's grade and breakdown in the same card
  // (the review keeps every player's categories). Your own is shown first; your icon goes back to it.
  const mine = (lobby ?? []).find((p) => p.you);
  const card = h("section", { class: "gr-card" });
  const render = (slot) => {
    const other = slot != null && mine && slot !== mine.slot ? (lobby ?? []).find((p) => p.slot === slot && p.categories) : null;
    const cur = other ?? g;
    const who = other ? heroName(meta, other.hero_id) : you;
    const gm = other ? (mvpBySlot?.[String(other.slot)] ?? 0) : gameMvp;
    card.replaceChildren(...gradeCardBody(meta, cur, lobby, { you: who, gameMvp: gm, mvpBySlot, other: !!other, selected: other ? other.slot : mine?.slot, onPick: render }));
  };
  render(null);
  return card;
}

function gradeCardBody(meta, g, lobby, { you, gameMvp, mvpBySlot, other, selected, onPick }) {
  const their = other ? "their" : "your";
  // the game's own end-screen MVP ranking (its top three only), next to ours: they're made differently,
  // so a big disagreement is worth saying out loud
  const mvpLine = gameMvp == null ? null : h("p", { class: "gr-mvp" },
    gameMvp ? h("span", {}, "The game's own MVP ranking: ", h("b", {}, ordinal(gameMvp))) : h("span", {}, "Outside the game's own top three"),
    (gameMvp && g.place > 6) || (!gameMvp && g.place <= 2)
      ? h("span", { class: "muted" }, gameMvp
        ? " — it rated this game higher than the grade does. The grade compares each number with games on the same hero."
        : " — the grade rates this game higher. The grade compares each number with games on the same hero; the game's ranking doesn't say how it's made.")
      : null);
  const cat = (c) => h("details", { class: "gr-cat" },
    h("summary", {},
      h("span", { class: "nm" }, c.label, c.weight != null ? h("small", { class: "gr-w", "data-tip": `${c.label} makes up ${pc(c.weight)} of the grade` }, `counts ${pc(c.weight)}`) : null),
      h("span", { class: "gr-track", "aria-hidden": "true" },
        h("i", { class: "fill", style: { width: `${c.you * 100}%` } }),
        h("i", { class: "mk lobby", style: { left: `${c.lobby * 100}%` }, "data-tip": `Lobby average: better than ${pc(c.lobby)} of ${BENCH} on their heroes` }),
        h("i", { class: "mk team", style: { left: `${c.team * 100}%` }, "data-tip": `${other ? "Their" : "Your"} team's average: better than ${pc(c.team)} of ${BENCH} on their heroes` })),
      h("b", { "data-tip": `Better than ${pc(c.you)} of ${BENCH} on this hero` }, pc(c.you))),
    h("ul", {}, c.measures.map((m) => h("li", {}, h("span", {}, m.label), h("b", {}, fmtMeasure(m)),
      h("span", { class: "muted" }, m.pct == null ? "no data in this game" : `better than ${pc(m.pct)}`)))));
  // what moved the grade most: the gap to the lobby, scaled by how much the category counts
  const pull = (c) => (c.you - c.lobby) * (c.weight ?? 0.2);
  const sorted = [...g.categories].sort((a, b) => pull(b) - pull(a));
  const up = sorted[0], down = sorted.at(-1);
  const why = [
    up.you - up.lobby > 0.04 ? `${up.label} lifted it (better than ${pc(up.you)} of games on ${their} hero; lobby average ${pc(up.lobby)})` : null,
    down.you - down.lobby < -0.04 ? `${down.label.toLowerCase()} held it back (better than ${pc(down.you)}; lobby average ${pc(down.lobby)})` : null,
  ].filter(Boolean).join("; ");
  const teams = [0, 1].map((t) => (lobby ?? []).filter((p) => p.team === t));
  return [
    h("div", { class: "gr-head" },
      gradeBadge(g.letter, { size: "xl" }),
      h("div", {},
        h("h3", {}, other ? `Game grade: ${you}` : "Game grade"),
        h("p", { class: "gr-place" }, h("b", {}, `${ordinal(g.place)} of ${g.of}`), " in this game",
          g.team_place ? h("span", { class: "muted" }, ` · ${ordinal(g.team_place)} of ${g.team_of} on ${their} team`) : null,
          g.award ? h("span", { class: "gr-award-text" }, AWARD_TEXT[g.award]) : null),
        mvpLine,
        h("p", { class: "gr-why" }, `Better than ${pct(g.pct)} of graded games on this hero. `, why ? `${why.charAt(0).toUpperCase()}${why.slice(1)}.` : ""),
        h("a", { class: "gr-help", href: GRADE_HELP }, "How grades are made"))),
    h("div", { class: "gr-cats" },
      h("div", { class: "gr-legend", "aria-hidden": "true" }, h("span", {}, h("i", { class: "sw" }), `${you}: better than this share of ${BENCH} on ${their} hero`), h("span", {}, h("i", { class: "mk lobby" }), "lobby average"), h("span", {}, h("i", { class: "mk team" }), `${their} team`)),
      g.categories.map(cat),
      h("p", { class: "note-line" }, "Open a category for its measures. Click any hero below for their grade.")),
    lobby?.length ? h("div", { class: "gr-lobby" },
      teams.map((ps) => h("div", { class: "gr-team" }, ps.map((p) => {
        const can = !!p.categories || p.you;
        return h(can ? "button" : "span", {
          class: `gr-player${p.you ? " you" : ""}${p.slot === selected ? " sel" : ""}`, ...(can ? { type: "button", "aria-pressed": String(p.slot === selected), onclick: () => onPick(p.you ? null : p.slot) } : {}),
          "data-tip": `${heroName(meta, p.hero_id)}${p.you ? " (you)" : ""}: ${p.letter}, ${ordinal(p.place)} in the game${can ? ". Click for the breakdown" : ""}` },
          heroIcon(meta, p.hero_id, { small: true }), gradeBadge(p.letter, { size: "sm", award: p.award }),
          mvpBySlot?.[String(p.slot)] ? h("small", { class: "gr-gmvp", "data-tip": "The game's own MVP ranking" }, `#${mvpBySlot[String(p.slot)]}`) : null);
      })))) : null,
  ].filter(Boolean);
}

// the About page section: how a grade is made, in plain words, with the numbers behind the choices
export function gradeExplainer() {
  const cut = [["S", "the top 5%"], ["A+", "top 10%"], ["A", "top 17%"], ["A-", "top 25%"], ["B+", "top 37%"],
    ["B", "top 58% (the middle game)"], ["B-", "top 68%"], ["C+", "top 76%"], ["C", "top 83%"], ["C-", "top 89%"], ["D", "top 95%"], ["F", "the bottom 5%"]];
  const cats = [
    ["Fighting", "39%", "hero damage plus healing and barriers on allies per minute, kills per 10 minutes, kill participation, team fights you were in, bullets landed on heroes per minute, headshot rate"],
    ["Farming", "23%", "souls per minute, souls at 20:00, permanent power-ups"],
    ["Objectives", "15%", "objective damage per minute, being there when your team took a structure, being at the mid-boss when your team took it"],
    ["Laning", "14%", "souls at 10:00, souls against your lane opponents at 10:00, trooper souls and denies by 10:00, deaths before 10:00"],
    ["Staying alive", "9%", "deaths per 10 minutes, share of the game spent dead (late deaths count more: respawns grow from about 8 s to 85 s), souls held unspent"],
  ];
  return h("section", { class: "gr-explain", id: "grades" },
    h("h2", {}, "How game grades are made"),
    h("p", { class: "lede" }, "A grade says how well you played one game next to the other eleven players in it, from S at the top to F at the bottom. It is built in four steps, and none of them looks at who won."),
    h("ol", { class: "gr-steps" },
      h("li", {}, h("b", {}, "Each measure is compared with the same hero. "),
        "Every number becomes a percentile among all games on that hero in the benchmark (the high-level matches this app collects, since the latest patch). A support's farm is judged against supports, a carry's against carries. Lower-is-better numbers such as deaths are turned around, so higher always means better. You see percentiles; the score itself counts how far above or below that hero's typical game you were, in typical spreads, capped so one freak number can't carry a game. That keeps differences visible at every rank: in a low-rank game everyone's farm is in the bottom few percent of high-level games, yet one player can still farm much more than another. A number that never varies on a hero (healing on a hero that never heals) is left out for that hero, and a share built on few events (at 1 of 2 structures) counts for less."),
      h("li", {}, h("b", {}, "Measures are averaged into five categories, and the categories are weighted. "),
        "A measure the game has no data for (no mid-boss was taken, or a stat the game didn't record) is left out of its category rather than counted as average.",
        h("ul", {}, cats.map(([n, w, d]) => h("li", {}, h("b", {}, `${n} (${w}): `), d)))),
      h("li", {}, h("b", {}, "The game is compared with the other players in it. "),
        "Your average is set against the whole lobby (60%) and against your own five teammates (40%). The lobby part means a good game for the winning side shows; the team part means a strong game in a loss still counts, and a quiet game carried by your team doesn't get a free S. Players who left the game get no grade and don't count in either average."),
      h("li", {}, h("b", {}, "The result becomes a letter by fixed cut-offs. "),
        "Your score is placed among the graded games on your hero, and the letter follows from where it lands, so every hero gets S games equally often. S and F are the rare ends, the best and the worst 5% of games, with no plus or minus. The middle game is a B, so an ordinary game doesn't read as a failing one.")),
    h("div", { class: "gr-cuts" }, cut.map(([l, d]) => h("span", {}, gradeBadge(l, { size: "sm" }), d))),
    h("h3", {}, "Why this formula"),
    h("p", {}, "We tried several and checked each one on games it hadn't seen:"),
    h("ul", { class: "gr-why-list" },
      h("li", {}, h("b", {}, "A formula fitted to winning "), "predicted the result of the game very well, but the same player's grade jumped around from game to game (consistency 0.2 between halves of their games). KDA behaves the same way. That's a grade for being on the winning team, not for playing well."),
      h("li", {}, h("b", {}, "Comparing only within your team "), "ignored the result completely: half of the top grades went to losses."),
      h("li", {}, h("b", {}, "The 60/40 mix "), "keeps grades consistent for the same player (0.81 between halves of their games), still follows the game (it tells wins from losses about 71% of the time) and gives 18% of the top 10% grades to players who lost."),
      h("li", {}, h("b", {}, "Equal weights "), "didn't count equally in practice. Fighting averages six measures, so it varied least and moved the grade least (12% of the spread), while staying alive, with three death measures, moved it most (25%). Yet fighting is what best picks out the stronger player in a game (the one with a higher rank than the others in the same lobby), and staying alive picks them out least. The weights are halfway between equal and the best fit to that, a sign of skill that doesn't look at who won: grades now pick out the stronger player better (0.32 against 0.27) and agree more often with the game's own MVP (77% against 71%)."),
      h("li", {}, h("b", {}, "One scale for all heroes "), "gave heroes whose games swing more, such as Haze, nearly twice as many top grades as steady ones such as Solomon. Each hero now has its own scale.")),
    h("p", { class: "muted small" }, "Best player on the winning team (MVP) and on the losing team (ACE) are marked separately; they are awards, not part of the grade. Grades need the game's position data and stats, so they appear on reviewed games."));
}
