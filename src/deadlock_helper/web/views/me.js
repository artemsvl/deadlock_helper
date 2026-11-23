// Home: your recent games, what keeps happening across them, and a training plan.
import { api, claudeBlock, clock, fmtValue, getMeta, h, heroName, heroVars, nameArt, ordinal, pct, soulsTag, stamp, tabs } from "../ui.js";
import { economyWindow } from "./economy.js";
import { renderHeatmap } from "./heatmap.js";
import { renderLadder } from "./ladder.js";
import { renderProgress } from "./progress.js";

const HOME_TABS = [["overview", "What keeps happening"], ["rank", "By rank"], ["map", "Map"], ["progress", "Progress"], ["games", "Games"]];

const fmtDate = (unix) =>
  new Date(unix * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export async function renderMe(view, accountId, params) {
  const [meta, me] = await Promise.all([getMeta(), api("/api/me")]);
  const account = accountId ?? me.account_id;
  const own = account != null && account === me.account_id;
  const base = own && accountId == null ? "#/" : `#/player/${account}`;
  const heroFilter = params?.get("hero") ? Number(params.get("hero")) : null;
  const tab = HOME_TABS.some(([k]) => k === params?.get("tab")) ? params.get("tab") : "overview";

  const switcher = h("details", { class: "small muted" },
    h("summary", { style: { cursor: "pointer" } }, "Look at another player"),
    h("form", {
      class: "filters", style: { marginTop: "0.6rem" },
      onsubmit: (e) => {
        e.preventDefault();
        const v = e.target.elements.account.value.trim();
        if (/^\d+$/.test(v)) location.hash = `#/player/${v}`;
      },
    },
      h("input", { name: "account", type: "search", inputmode: "numeric", placeholder: "Account id (Steam32)", "aria-label": "Account id" }),
      h("button", { class: "btn", type: "submit" }, "Open")));

  if (account == null) {
    view.replaceChildren(h("div", { class: "page-head" }, h("h1", {}, "Your games"),
      h("p", { class: "lede" }, "Set DEADLOCK_ACCOUNT_ID in .env to open your games here, or enter an account id."), switcher));
    switcher.open = true;
    return null;
  }

  const { matches, note } = await api(`/api/players/${account}/matches`);
  const normal = matches.filter((m) => m.game_mode === 1);
  const heroCounts = {};
  for (const m of normal) heroCounts[m.hero_id] = (heroCounts[m.hero_id] ?? 0) + 1;
  const mainHero = heroFilter ?? Number(Object.entries(heroCounts).sort((a, b) => b[1] - a[1])[0]?.[0]);
  const shown = heroFilter ? normal.filter((m) => m.hero_id === heroFilter) : normal;

  const chips = h("div", { class: "chips", role: "group", "aria-label": "Hero" },
    h("a", { class: "chip", href: tab === "overview" ? base : `${base}?tab=${tab}`, "aria-current": heroFilter == null ? "true" : null }, "All heroes", h("span", { class: "n" }, normal.length)),
    Object.entries(heroCounts).sort((a, b) => b[1] - a[1]).map(([hid, n]) =>
      h("a", { class: "chip", href: `${base}?hero=${hid}${tab === "overview" ? "" : `&tab=${tab}`}`, "aria-current": Number(hid) === heroFilter ? "true" : null },
        heroName(meta, Number(hid)), h("span", { class: "n" }, n))));

  const banner = h("header", { class: "banner", style: heroVars(meta, mainHero) },
    h("div", { style: { maxWidth: "1280px", margin: "0 auto" } },
      h("h1", {}, own ? (heroFilter ? `Your ${heroName(meta, heroFilter)}` : "Your games") : `Player ${account}`),
      h("p", { class: "lede", style: { marginTop: "0.9rem" } },
        "Your recent games next to leaderboard players on the same hero, and what keeps coming back."),
      h("div", { class: "filters", style: { marginTop: "1.2rem" } }, chips),
      h("div", { style: { marginTop: "0.7rem" } }, switcher)));

  const tabLink = (k) => {
    const q = new URLSearchParams();
    if (heroFilter) q.set("hero", heroFilter);
    if (k !== "overview") q.set("tab", k);
    const qs = q.toString();
    return qs ? `${base}?${qs}` : base;
  };
  const tabBar = h("div", { class: "home-tabs" }, tabs(HOME_TABS, tab, tabLink));

  const gamesSection = h("section", { class: "section", style: { marginTop: 0 } },
    note ? h("p", { class: "muted small" }, note) : null,
    shown.length ? h("div", { class: "tickets" }, shown.slice(0, 25).map((m) => ticket(meta, m, account))) :
      h("p", { class: "empty" }, "No normal-mode games found for this account."));
  if (tab === "games") {
    view.replaceChildren(banner, tabBar, gamesSection);
    return null;
  }
  if (tab === "map") {
    const mapSlot = h("section", { class: "section", style: { marginTop: 0 } });
    view.replaceChildren(banner, tabBar, mapSlot);
    renderHeatmap(mapSlot, meta, account, heroFilter, params);
    return null;
  }
  if (tab === "rank") {
    const ladderSlot = h("section", { class: "section", style: { marginTop: 0 } });
    view.replaceChildren(banner, tabBar, ladderSlot);
    renderLadder(ladderSlot, meta, account, heroFilter);
    return null;
  }
  if (tab === "progress") {
    const progressSlot = h("section", { class: "section", style: { marginTop: 0 } });
    view.replaceChildren(banner, tabBar, progressSlot);
    renderProgress(progressSlot, meta, account, heroFilter);
    return null;
  }
  const patternsSlot = h("div", {}, h("p", { class: "loading", style: { padding: "1rem 0" } }, "Reading your games and comparing them with top players…"));
  view.replaceChildren(banner, tabBar, patternsSlot);

  const q = new URLSearchParams({ limit: "15" });
  if (heroFilter) q.set("hero_id", heroFilter);
  api(`/api/players/${account}/patterns?${q}`)
    .then((p) => patternsSlot.replaceChildren(...patternsView(p, account, q, meta)))
    .catch((err) => patternsSlot.replaceChildren(h("p", { class: "error" }, `Couldn't read your games: ${err.message}`)));
  return null;
}

function ticket(meta, m, account) {
  const hero = meta.heroes[m.hero_id];
  return h("a", { class: "ticket", href: `#/review/${m.match_id}/${account}`, style: heroVars(meta, m.hero_id) },
    h("span", { class: "stub" },
      h("img", { class: "portrait", src: hero?.card ?? "", alt: "", loading: "lazy" }),
      nameArt(meta, m.hero_id)),
    h("span", { class: "info" },
      stamp(m.won ? "Won" : "Lost", { won: m.won }),
      h("span", { class: "big" }, `${m.kills}/${m.deaths}/${m.assists}`),
      h("span", { class: "big hide-sm" }, soulsTag(m.net_worth)),
      h("span", { class: "muted hide-sm" }, m.duration_s ? clock(m.duration_s) : ""),
      h("span", { class: "when hide-sm" }, fmtDate(m.start_time)),
      h("span", { class: "go" },
        h("span", { class: "chip" }, "Review"),
        h("span", { class: "chip", role: "link", tabindex: 0, onclick: (e) => { e.preventDefault(); location.hash = `#/match/${m.match_id}`; } }, "Replay"))));
}

function trendText(t) {
  if (t == null) return null;
  if (t >= 0.08) return "Better in your most recent games.";
  if (t <= -0.08) return "Worse in your most recent games.";
  return "About the same lately.";
}

function patternsView(p, account, q, meta) {
  if (!p.games) return [h("p", { class: "muted" }, "No games to compare yet.")];
  const lobby = Object.fromEntries((p.lobby ?? []).map((l) => [l.key, l]));
  const heading = h("h2", { style: { marginBottom: "1.4rem" } },
    p.enough ? `What keeps happening in your last ${p.games} games` : "Play a few more games for patterns to show");

  const recurring = p.recurring_distinct ?? p.recurring ?? [];
  const tierName = p.next_tier ? (meta.ranks ?? []).find((r) => r.tier === p.next_tier.tier)?.name : null;
  const tilts = ["-1.4deg", "0.9deg", "-0.5deg", "1.2deg"];
  const issues = recurring.slice(0, 3).map((m, i) => {
    const l = lobby[m.key];
    return h("article", { class: "index-card", style: { "--tilt": tilts[i % tilts.length] } },
      h("div", { class: "count" }, `${m.flagged}`, h("small", {}, ` of ${m.games} games`)),
      h("h3", {}, m.label),
      h("div", { class: `vs${tierName ? " four" : ""}` },
        h("span", {}, "You", h("b", {}, fmtValue(m.typical_value, m.unit))),
        h("span", { "data-tip": "Median of players at your level: recent games of the people you get matched with" }, tierName ? "Level" : "Your level",
          h("b", {}, m.peer_benchmark != null ? fmtValue(m.peer_benchmark, m.unit) : "–")),
        tierName ? h("span", { "data-tip": `Median of ${tierName} players on the same hero: one rank tier above the players you're matched with` }, tierName,
          h("b", {}, m.tier_benchmark != null ? fmtValue(m.tier_benchmark, m.unit) : "–")) : null,
        h("span", {}, tierName ? "Top" : "Top players", h("b", {}, fmtValue(m.benchmark, m.unit)))),
      h("p", { class: "why" }, [
        l ? `Usually ${ordinal(Math.round(l.median_rank))} of 12 in your games.` : "",
        m.why ? `Why it matters: ${m.why}.` : "", trendText(m.trend)].filter(Boolean).join(" ")),
      gameDots(m));
  });
  const strengths = (p.strengths ?? []).slice(0, 1).map((m) =>
    h("article", { class: "index-card good", style: { "--tilt": tilts[3] } },
      h("div", { class: "count" }, `${m.strong}`, h("small", {}, ` of ${m.games} games`)),
      h("h3", {}, `Keep it up: ${m.label.toLowerCase()}`),
      h("p", { class: "why" }, `Better than most top players: you ${fmtValue(m.typical_value, m.unit)}, top players ${fmtValue(m.benchmark, m.unit)}.`)));
  const focus = recurring.length ? focusCard(recurring[0], tierName) : null;

  const d = p.deaths ?? {};
  const folders = h("div", { class: "folders" },
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, "How you die")),
      h("ul", { class: "habit-list window-body", style: { margin: 0 } },
        h("li", {}, h("b", {}, `${d.per_game?.toFixed(1) ?? "–"} deaths`), " per game, ", h("b", {}, `${d.before_10_per_game?.toFixed(1) ?? "–"}`), " of them before 10:00"),
        h("li", {}, h("b", {}, pct(d.alone_share)), " with no teammate nearby"),
        h("li", {}, h("b", {}, pct(d.outnumbered_share)), " outnumbered"),
        h("li", {}, h("b", {}, pct(d.enemy_half_share)), " in the enemy half"))),
    h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h3", {}, "Items you keep skipping")),
      h("div", { class: "window-body" },
        (p.skipped_items ?? []).length ? h("ul", { class: "habit-list", style: { marginTop: 0 } }, p.skipped_items.slice(0, 4).map((s) =>
          h("li", {}, h("b", {}, s.name), ` on ${s.hero}: skipped in ${s.games} of ${s.of} games`))) :
          h("p", { class: "muted small" }, "Nothing you skip regularly."),
        p.spirit_damage_no_resist_games ? h("p", { class: "small", style: { marginTop: "0.6rem", color: "var(--bone-2)" } },
          `In ${p.spirit_damage_no_resist_games} games most damage you took was spirit and you bought no spirit resist.`) : null)));

  const plan = h("section", { class: "section", style: { marginTop: "3.4rem" } },
    h("h2", { style: { marginBottom: "1.2rem" } }, "Training plan"),
    claudeBlock({
      text: p.coach_text, available: p.coach_available && p.enough,
      url: `/api/players/${account}/patterns/coach?${q}`,
      intro: "Turns the patterns above into three habits to practise, with the evidence for each.",
      buttonLabel: "Write my training plan", waitText: "Writing your plan, usually 20–40 seconds…",
      footer: "Written by Claude from your numbers.",
    }));
  const econ = economyWindow(p.economy, { tierName });
  return [focus, h("section", { class: "section", style: { marginTop: 0 } }, heading, h("div", { class: "cards" }, issues, strengths),
    econ ? h("div", { style: { marginTop: "2.2rem" } }, econ) : null, folders), plan];
}

// ------------------------------------------------------------------ next-game focus
// One concrete thing to do differently, per measure (shown when that measure is the top gap).
const TIPS = {
  nw_10: "Last-hit every trooper and shoot the orb as it rises, before the enemy can deny it. Stay on your wave until about 6:00 unless it's pushed into their Guardian.",
  nw_20: "After lane, keep a wave and a camp on your path: clear your wave, take the nearest jungle camp, then meet the next wave instead of walking empty.",
  souls_per_min: "Never walk across the map empty-handed: every rotation should pass through a wave or a jungle camp.",
  last_hit_rate_10: "Shoot a trooper only when your shot kills it, then shoot the orb. Don't take a trade that costs you a wave.",
  lane_nw_diff_10: "Win the wave before the trade: secure your orbs, deny theirs, and buy sustain early if you're losing trades.",
  deaths_0_10: "Before 10:00, back off as soon as your lane partner leaves or an enemy laner disappears from the map.",
  deaths_10_20: "In mid game, push only the lane closest to your team, and leave when two enemies go missing.",
  time_dead_share: "Respawn timers grow every minute. After 20:00, take fights only with a teammate next to you.",
  deaths_isolated: "Before pushing past the middle of the map, look at the minimap: if two or more enemies are missing, play next to a teammate.",
  deaths_outnumbered: "Count heroes before you commit. If they show more than you have nearby, fall back to your Guardian.",
  souls_lost_on_death: "Spend your souls before you take a fight, so less of them is lost when you die.",
  objective_presence: "When your team pushes a Guardian or Walker, be there. Check the minimap after every wave and join the push nearest to you.",
  teamfight_presence: "Arrive at mid-boss and Walker fights before they start, together with your team.",
  teamfight_first_deaths: "Let your frontline go first. Start fights from behind a teammate and keep your escape for when you're focused.",
  midboss_presence: "When the mid-boss is being hit, rotate to it: the Rejuvenator decides the next fight.",
  first_3200_s: "Pick your first 3.2k item before the game and don't buy small items on the way to it.",
  first_6400_s: "Once your core is done, save for one big item instead of several small ones.",
  hero_damage_per_min: "Shoot heroes more: poke the enemy laner whenever they walk up to last-hit, and join fights near your lane.",
  kill_participation: "Fights happen near objectives. Rotate to them so you share the kill souls.",
};
const LOWER_IS_BETTER = /death|dead|lost|first_3200|first_6400|unspent/;

function gameDots(m) {
  const games = (m.per_game ?? []).slice(0, 10).reverse();  // oldest to newest
  if (!games.length) return null;
  const lower = LOWER_IS_BETTER.test(m.key);
  const ok = (g) => g.peer_median == null ? g.verdict !== "improve" : (lower ? g.value <= g.peer_median : g.value >= g.peer_median);
  return h("div", { class: "trend-line" },
    h("div", { class: "dots", "aria-label": `Last ${games.length} games, oldest first: green means at or better than players at your level` },
      games.map((g) => h("i", { class: ok(g) ? "ok" : "bad", "data-tip": `${fmtValue(g.value, m.unit)} (your level ${fmtValue(g.peer_median, m.unit)})` }))),
    h("span", {}, "last games, oldest first"));
}

function focusCard(m, tierName) {
  const lower = LOWER_IS_BETTER.test(m.key);
  const points = [["You", m.typical_value, "you"], ["Your level", m.peer_benchmark, ""],
    [tierName ?? "Next tier", tierName ? m.tier_benchmark : null, ""], ["Top players", m.benchmark, ""]].filter((x) => x[1] != null);
  const vals = points.map((x) => x[1]);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.12 || Math.abs(hi) * 0.1 || 1;
  lo -= pad; hi += pad;
  const pos = (v) => { const t = (v - lo) / (hi - lo); return `${Math.round((lower ? 1 - t : t) * 1000) / 10}%`; };
  return h("section", { class: "paper two-tapes focus" },
    h("div", {},
      stamp("Next game"),
      h("h2", {}, m.label),
      h("p", { class: "tip" }, TIPS[m.key] ?? (m.why ? `Why it matters: ${m.why}.` : "Bring this closer to players at your level.")),
      h("div", { class: "games" }, gameDots(m) ?? null)),
    h("div", {},
      h("div", { class: "ladder", role: "img", "aria-label": points.map((x) => `${x[0]} ${fmtValue(x[1], m.unit)}`).join(", ") },
        h("span", { class: "track" }),
        (() => {
          // marks closer than ~14% apart alternate above the track so labels don't collide
          let lastLeft = -100, up = false;
          return points.map(([label, v, cls]) => [label, v, cls, parseFloat(pos(v))]).sort((a, b) => a[3] - b[3]).map(([label, v, cls, left]) => {
            up = left - lastLeft < 14 ? !up : false;
            lastLeft = left;
            return h("span", { class: `mark ${cls}${up ? " up" : ""}`, style: { left: `${left}%` } }, h("b", {}, fmtValue(v, m.unit)), label);
          });
        })()),
      h("p", { class: "small", style: { marginTop: "1.6rem", color: "var(--paper-mute)" } },
        `Below top players in ${m.flagged} of your last ${m.games} games. ${tierName ? `Aim for ${tierName} first: one tier above the players you're matched with.` : "Aim for your level first."}`)));
}
