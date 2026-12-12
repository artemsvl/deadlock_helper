// Badges, drawn like the game's own UI: each one is an item tooltip (painted header in the
// weapon / vitality / spirit colour of its category, the tier as a Roman numeral where an item
// shows its cost) with an ability-point diamond as the emblem and upgrade pips for tiers I–III.
// The rules and their rarity come from the server (badges.py); this only draws them.
import { api, clock, getMeta, h, heroIcon, heroName, heroVars, stamp } from "../ui.js";

export const ROMAN = ["", "I", "II", "III"];
export const TIER_NAMES = ["", "Tier I", "Tier II", "Tier III"];
export const GROUPS = [
  ["lane", "Lane"], ["farm", "Farm"], ["fight", "Fights"], ["macro", "Map and objectives"], ["result", "Results"], ["roast", "Roasts"],
];
// which shop colour a category wears
const SLOT = { lane: "vitality", macro: "vitality", farm: "weapon", fight: "weapon", result: "spirit", career: "spirit", squad: "spirit", roast: "curse" };

// stroke glyphs per group, 24×24
const GLYPHS = {
  lane: "M12 2.5 19.5 5.5v6c0 4.7-3.2 8.4-7.5 10-4.3-1.6-7.5-5.3-7.5-10v-6z",
  farm: "M12 2.5 18.5 12 12 21.5 5.5 12zM12 7.5 15.2 12 12 16.5 8.8 12z",
  fight: "M12 3v5M12 16v5M3 12h5M16 12h5M12 6.5a5.5 5.5 0 1 0 0 11 5.5 5.5 0 1 0 0-11z",
  macro: "M6 21V3.5M6 4h11l-2.5 4L17 12H6",
  result: "M7.5 4h9v4.5a4.5 4.5 0 0 1-9 0zM7.5 6H4.5v1.5a3 3 0 0 0 3 3M16.5 6h3v1.5a3 3 0 0 1-3 3M12 13v4M8.5 20.5h7M9.5 17h5v3.5h-5z",
  roast: "M12 3a7 7 0 0 0-7 7c0 2.6 1.3 4.2 3 5.2V19h8v-3.8c1.7-1 3-2.6 3-5.2a7 7 0 0 0-7-7zM9.3 10.2h.1M14.6 10.2h.1M10.5 19v-2M13.5 19v-2",
  career: "M12 3 14.6 8.6l6 .7-4.5 4.1 1.2 6L12 16.4 6.7 19.4l1.2-6L3.4 9.3l6-.7z",
  squad: "M8.5 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM15.5 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 20c0-3 2.5-5.5 5.5-5.5S14 17 14 20M10 20c0-3 2.5-5.5 5.5-5.5S21 17 21 20",
};

export function glyph(group) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
  p.setAttribute("d", GLYPHS[group] ?? GLYPHS.career);
  svg.append(p);
  return svg;
}

const when = (unix) => new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" });
const rarityText = (r) => (r == null ? null : r < 0.001 ? "under 0.1% of games" : `${(r * 100).toFixed(r < 0.1 ? 1 : 0)}% of games`);
export const tierLabel = (tier, tiered = true) => (!tier ? "Not yet" : tiered ? TIER_NAMES[tier] : "Earned");

// upgrade pips under an emblem: three diamonds, the earned ones lit (one for single-tier badges)
function pips(tier, tiered) {
  const n = tiered ? 3 : 1;
  return h("span", { class: "pips", "aria-hidden": "true" }, Array.from({ length: n }, (_, i) => h("i", { class: i < tier ? "on" : "" })));
}

// The emblem: an ability-point diamond with the category glyph, and its pips. tier 0 = not earned.
// size: "" (cards), "sm" (rows), "xs" (inline, no pips)
export function medal(group, tier, { size = "", tiered = true, label = null } = {}) {
  const cls = `emblem slot-${SLOT[group] ?? "spirit"} ${tier ? `t${tiered ? tier : "x"}` : "locked"} ${size}`;
  return h("span", { class: cls, role: "img", "aria-label": label ?? `${tierLabel(tier, tiered)} badge` },
    h("span", { class: "emblem-core" }, glyph(group)),
    size === "xs" ? null : pips(tier, tiered));
}

// A badge as an item tooltip: painted header (emblem, name, tier numeral), then what earns it,
// how often, how rare, and the best game.
export function badgeCard(b, { account = null, meta = null } = {}) {
  const tier = b.best_tier ?? 0;
  const rare = b.tiered ? b.rarity?.[tier - 1] : b.rarity?.[0];
  const counts = b.tiered && b.counts
    ? [3, 2, 1].filter((t) => b.counts[t - 1]).map((t) => `${ROMAN[t]} ×${b.counts[t - 1]}`).join("  ")
    : b.games ? `${b.games} game${b.games === 1 ? "" : "s"}` : null;
  const best = b.best && account != null
    ? h("a", { class: "badge-best", href: `#/review/${b.best.match_id}/${account}` },
      meta && b.best.hero_id ? heroIcon(meta, b.best.hero_id, { small: true }) : null, "Best game")
    : null;
  const career = b.group === "career" || b.group === "squad";
  const slot = SLOT[b.group] ?? "spirit";
  return h("article", { class: `badge-card slot-${slot}${tier ? ` t${b.tiered ? tier : "x"}` : " is-locked"}` },
    h("header", { class: "badge-head" },
      medal(b.group, tier, { tiered: b.tiered }),
      h("h4", {}, b.name),
      h("span", { class: "badge-tier", "aria-label": tierLabel(tier, b.tiered) },
        tier ? (b.tiered ? ROMAN[tier] : "✓") : "–", h("small", {}, b.tiered ? "tier" : tier ? "earned" : ""))),
    h("div", { class: "badge-body" },
      h("p", { class: "badge-text" }, b.text),
      career && b.next != null && typeof b.value === "number"
        ? h("span", { class: "badge-progress", role: "img", "aria-label": `${fmtProgress(b)} of ${fmtLevel(b, b.next)}` },
          h("i", { style: { width: `${Math.min(100, (b.value / b.next) * 100)}%` } })) : null,
      h("p", { class: "badge-meta" },
        counts ? h("span", { class: "badge-counts" }, counts) : null,
        career ? h("span", {}, b.next != null ? `${fmtProgress(b)}, next tier at ${fmtLevel(b, b.next)}` : fmtProgress(b)) : null,
        tier && rare != null ? h("span", { "data-tip": "Share of benchmark games that earn this tier" }, rarityText(rare)) : null,
        best)));
}

function fmtLevel(b, v) {
  if (v == null) return "–";
  if (b.key === "winning_pair" || b.key === "joined_at_the_hip") return `${Math.round(v * 100)}%`;
  return String(v);
}
function fmtProgress(b) {
  if (b.value == null) return "not enough games yet";
  return fmtLevel(b, b.value);
}

// summary: how many badges reached each tier
export function tierTally(tiers) {
  return h("div", { class: "tier-tally" },
    [["gold", 3], ["silver", 2], ["bronze", 1]].map(([k, t]) =>
      h("span", { class: `tally t${t}` }, h("span", { class: "tally-numeral" }, ROMAN[t]), h("b", {}, tiers?.[k] ?? 0))));
}

const ROAST_KEY = "dh.roasts";
const showRoasts = () => { try { return localStorage.getItem(ROAST_KEY) !== "0"; } catch { return true; } };
const setRoasts = (on) => { try { localStorage.setItem(ROAST_KEY, on ? "1" : "0"); } catch { /* blocked */ } };

// The full badge tab for one account.
export async function renderBadges(slot, account, { own = true } = {}) {
  slot.replaceChildren(h("p", { class: "loading" }, "Reading your recent games for badges… the first time downloads up to 20 games."));
  const [meta, data] = await Promise.all([getMeta(), api(`/api/players/${account}/badges?limit=20`)]);
  const draw = () => {
    const roasts = showRoasts();
    const list = data.badges.filter((b) => roasts || b.group !== "roast");
    const earned = (g) => list.filter((b) => b.group === g).sort((a, b) => (b.best_tier - a.best_tier) || (b.games - a.games));
    const toggle = h("label", { class: "small muted roast-toggle" },
      h("input", { type: "checkbox", checked: roasts, onchange: (e) => { setRoasts(e.target.checked); draw(); } }), " Show roasts");
    slot.replaceChildren(h("div", {},
      h("div", { class: "badges-head" },
        h("div", {},
          h("h2", {}, own ? "Your badges" : "Badges"),
          h("p", { class: "lede" }, `From the last ${data.games} normal games. Tiers and rarity come from ${data.reference_games.toLocaleString()} benchmark games; `,
            "\"top x% on your hero\" badges compare you with players of the same hero.")),
        h("div", { class: "badges-tools" }, tierTally(data.tiers), toggle)),
      data.note ? h("p", { class: "small muted" }, data.note) : null,
      h("section", { class: "section" },
        h("h3", { class: "badge-group-title" }, "Career"),
        h("div", { class: "badge-grid" }, data.career.map((b) => badgeCard(withHero(meta, b))))),
      GROUPS.filter(([g]) => roasts || g !== "roast").map(([g, label]) => groupSection(g, label, earned(g), account, meta)),
      byGame(meta, data, account, roasts)));
  };
  draw();
}

// earned badges as cards; the rest as one quiet row of what's still to earn
function groupSection(g, label, list, account, meta) {
  const got = list.filter((b) => b.best_tier > 0);
  const todo = list.filter((b) => !b.best_tier);
  return h("section", { class: "section badge-group" },
    h("h3", { class: "badge-group-title" }, label,
      h("span", { class: "badge-count" }, g === "roast" ? `${got.length} you'd rather not have` : `${got.length} of ${list.length}`)),
    got.length ? h("div", { class: "badge-grid" }, got.map((b) => badgeCard(b, { account, meta })))
      : h("p", { class: "small muted" }, g === "roast" ? "Clean record." : "None in these games yet."),
    todo.length ? h("div", { class: "badge-todo" },
      h("span", { class: "small muted" }, g === "roast" ? "Avoided:" : "Still to earn:"),
      todo.map((b) => h("span", { class: "todo-chip", tabindex: 0, "data-tip": b.text }, medal(b.group, 0, { size: "xs" }), b.name))) : null);
}

function withHero(meta, b) {
  return b.key === "mastery" && b.hero_id ? { ...b, text: `${b.text} Most played: ${heroName(meta, b.hero_id)}.` } : b;
}

// latest games as scoreboard lines: hero, result, when, and the badges the game earned as tokens
// (highest tier first, roasts last)
function byGame(meta, data, account, roasts) {
  const names = Object.fromEntries(data.badges.map((b) => [b.key, b]));
  const games = Object.entries(data.per_game).sort((a, b) => Number(b[0]) - Number(a[0])).slice(0, 12);
  if (!games.length) return null;
  const order = ([k, t]) => (names[k]?.group === "roast" ? -10 : 0) + (names[k]?.tiered ? t : 1.5);
  return h("section", { class: "section badge-group" },
    h("h3", { class: "badge-group-title" }, "Game by game"),
    h("div", { class: "badge-games" }, games.map(([mid, keys]) => {
      const shown = keys.filter(([k]) => roasts || names[k]?.group !== "roast").sort((a, b) => order(b) - order(a));
      const g = data.game_info?.[mid] ?? {};
      return h("a", { class: "badge-game", href: `#/review/${mid}/${account}`, style: heroVars(meta, g.hero_id) },
        h("span", { class: "bg-hero" },
          g.hero_id ? heroIcon(meta, g.hero_id) : null,
          h("span", { class: "bg-who" },
            h("span", { class: "bg-line" }, g.won != null ? stamp(g.won ? "Won" : "Lost", { won: g.won }) : null, h("b", {}, g.hero_id ? heroName(meta, g.hero_id) : `Match ${mid}`)),
            h("span", { class: "bg-when" }, [g.start_time ? when(g.start_time) : null, g.duration_s ? clock(g.duration_s) : null].filter(Boolean).join(", ")))),
        h("span", { class: "badge-chips" }, shown.length ? shown.map(([k, t]) => token(names[k], k, t))
          : h("span", { class: "small muted" }, "No badges this game")));
    })));
}

// one badge earned in one game: emblem, name, tier pips, all inside one token
function token(b, key, tier) {
  const slot = SLOT[b?.group] ?? "spirit";
  return h("span", { class: `badge-token slot-${slot}${b?.tiered && tier === 3 ? " t3" : ""}`, "data-tip": b?.text,
    "aria-label": `${b?.name ?? key}, ${tierLabel(tier, b?.tiered)}` },
    medal(b?.group, tier, { size: "xs", tiered: b?.tiered }),
    h("span", { class: "token-name" }, b?.name ?? key),
    b?.tiered ? pips(tier, true) : null);
}
