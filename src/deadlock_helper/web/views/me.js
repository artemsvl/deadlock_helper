// Home: your recent games, what keeps happening across them, and a training plan.
import { api, claudeBlock, clock, fmtValue, getMe, getMeta, h, heroName, heroVars, nameArt, ordinal, parseAccount, post, setStoredAccount, soulsTag, stamp, storedAccount, tabs, track } from "../ui.js";
import { renderBadges } from "./badges.js";
import { economyWindow } from "./economy.js";
import { mountNorthStar } from "./northstar.js";
import { renderHeatmap } from "./heatmap.js";
import { renderLadder } from "./ladder.js";
import { gradeBadge } from "./grades.js";
import { DEFAULT_WINDOW, WINDOWS, deathsBlock, heroPool, matchups, personalBests, recordCard, sessionsBlock, skillProfile, rankJourney, skippedItems, steadiness, studyBlock, winLoss, windowBar, windowLabel, winningNumbers, worthKnowing } from "./overview.js";
import { renderProgress } from "./progress.js";
import { falloffCard } from "./shooting.js";

const HOME_TABS = [["overview", "Overview"], ["rank", "By rank"], ["map", "Map"], ["progress", "Progress"], ["badges", "Badges"], ["games", "Games"]];

const fmtDate = (unix) =>
  new Date(unix * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export async function renderMe(view, accountId, params) {
  const [meta, me] = await Promise.all([getMeta(), getMe()]);
  const account = accountId ?? me.account_id;
  const own = account != null && account === me.account_id;
  const base = own && accountId == null ? "#/" : `#/player/${account}`;
  if (account == null) {
    view.replaceChildren(welcome(me));
    return null;
  }
  const heroFilter = params?.get("hero") ? Number(params.get("hero")) : null;
  const tab = HOME_TABS.some(([k]) => k === params?.get("tab")) ? params.get("tab") : "overview";
  const win = WINDOWS.includes(params?.get("w")) ? params.get("w") : DEFAULT_WINDOW;
  // overview links keep the chosen window of games
  const overviewHref = (hero, w = win) => {
    const q = new URLSearchParams();
    if (hero) q.set("hero", hero);
    if (w !== DEFAULT_WINDOW) q.set("w", w);
    return q.toString() ? `${base}?${q}` : base;
  };

  const switcher = h("details", { class: "small muted" },
    h("summary", { style: { cursor: "pointer" } }, "Look at another player"),
    h("form", {
      class: "filters", style: { marginTop: "0.6rem" },
      onsubmit: (e) => {
        e.preventDefault();
        const id = parseAccount(e.target.elements.account.value);
        if (id != null) location.hash = `#/player/${id}`;
      },
    },
      h("input", { name: "account", type: "search", placeholder: "Account id or Steam profile link", "aria-label": "Account id or Steam profile link" }),
      h("button", { class: "btn", type: "submit" }, "Open")),
    // make another account "my games" in this browser, or go back to the server's default
    !own ? h("button", { class: "btn small", type: "button", style: { marginTop: "0.6rem" },
      onclick: () => { setStoredAccount(account); location.hash = "#/"; } }, "These are my games") : null,
    own && storedAccount() != null && storedAccount() !== me.server_account_id
      ? h("button", { class: "btn small", type: "button", style: { marginTop: "0.6rem" },
        onclick: () => { setStoredAccount(null); if (location.hash === "#/" || location.hash === "") location.reload(); else location.hash = "#/"; } }, "Forget my account in this browser") : null);

  const { matches, note } = await api(`/api/players/${account}/matches`);
  const normal = matches.filter((m) => m.game_mode === 1);
  const heroCounts = {};
  for (const m of normal) heroCounts[m.hero_id] = (heroCounts[m.hero_id] ?? 0) + 1;
  const mainHero = heroFilter ?? Number(Object.entries(heroCounts).sort((a, b) => b[1] - a[1])[0]?.[0]);
  const shown = heroFilter ? normal.filter((m) => m.hero_id === heroFilter) : normal;

  const chips = h("div", { class: "chips", role: "group", "aria-label": "Hero" },
    h("a", { class: "chip", href: tab === "overview" ? overviewHref(null) : `${base}?tab=${tab}`, "aria-current": heroFilter == null ? "true" : null }, "All heroes", h("span", { class: "n" }, normal.length)),
    Object.entries(heroCounts).sort((a, b) => b[1] - a[1]).map(([hid, n]) =>
      h("a", { class: "chip", href: tab === "overview" ? overviewHref(hid) : `${base}?hero=${hid}&tab=${tab}`, "aria-current": Number(hid) === heroFilter ? "true" : null },
        heroName(meta, Number(hid)), h("span", { class: "n" }, n))));

  // someone else's page: their Steam name once it arrives ("Player <id>" until then, or if it can't be found)
  const title = h("h1", {}, own ? (heroFilter ? `Your ${heroName(meta, heroFilter)}` : "Your games") : `Player ${account}`);
  if (!own) api(`/api/players/${account}/profile`).then((p) => { if (p.name) title.textContent = heroFilter ? `${p.name}: ${heroName(meta, heroFilter)}` : p.name; }).catch(() => {});
  const banner = h("header", { class: "banner", style: heroVars(meta, mainHero) },
    h("div", { style: { maxWidth: "1280px", margin: "0 auto" } },
      title,
      h("p", { class: "lede", style: { marginTop: "0.9rem" } },
        own ? "Your recent games next to leaderboard players on the same hero, and what keeps coming back."
          : "Their recent games next to leaderboard players on the same hero, and what keeps coming back."),
      h("div", { class: "filters", style: { marginTop: "1.2rem" } }, chips),
      !own && me.account_id != null ? friendActions(account, me.account_id) : null,
      h("div", { style: { marginTop: "0.7rem" } }, switcher)));

  const tabLink = (k) => {
    const q = new URLSearchParams();
    if (heroFilter) q.set("hero", heroFilter);
    if (k !== "overview") q.set("tab", k);
    else if (win !== DEFAULT_WINDOW) q.set("w", win);
    const qs = q.toString();
    return qs ? `${base}?${qs}` : base;
  };
  const tabBar = h("div", { class: "home-tabs" }, tabs(HOME_TABS, tab, tabLink));

  const gamesSection = h("section", { class: "section", style: { marginTop: 0 } },
    note ? h("p", { class: "muted small" }, note) : null,
    shown.length ? h("div", { class: "tickets with-grades" }, shown.slice(0, 25).map((m) => ticket(meta, m, account))) :
      h("p", { class: "empty" }, "No normal-mode games found for this account."));
  if (tab === "games") {
    view.replaceChildren(banner, tabBar, gamesSection);
    // grade the games on screen that haven't been reviewed yet (any account), then fill the letters in
    const missing = shown.slice(0, 25).filter((m) => !m.grade && m.game_mode === 1);
    if (missing.length) {
      for (const el of gamesSection.querySelectorAll(".tk-nograde")) { el.textContent = "…"; el.dataset.tip = "Grading this game…"; }
      const gq = new URLSearchParams({ limit: "25" });
      if (heroFilter) gq.set("hero_id", heroFilter);
      track(api(`/api/players/${account}/grades?${gq}`), `grades for ${missing.length} game${missing.length === 1 ? "" : "s"}`).then(({ grades }) => {
        for (const m of shown.slice(0, 25)) if (!m.grade && grades[String(m.match_id)]) m.grade = grades[String(m.match_id)];
        gamesSection.querySelector(".tickets")?.replaceChildren(...shown.slice(0, 25).map((m) => ticket(meta, m, account)));
      }).catch(() => {
        for (const el of gamesSection.querySelectorAll(".tk-nograde")) { el.textContent = "–"; el.dataset.tip = "Couldn't grade this game: open its review"; }
      });
    }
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
  if (tab === "badges") {
    const badgeSlot = h("section", { class: "section", style: { marginTop: 0 } });
    view.replaceChildren(banner, tabBar, badgeSlot);
    renderBadges(badgeSlot, account, { own }).catch((err) => badgeSlot.replaceChildren(h("p", { class: "error" }, `Couldn't read the badges: ${err.message}`)));
    return null;
  }
  if (tab === "progress") {
    const progressSlot = h("section", { class: "section", style: { marginTop: 0 } });
    view.replaceChildren(banner, tabBar, progressSlot);
    renderProgress(progressSlot, meta, account, heroFilter);
    return null;
  }
  // overview: the record over the chosen window first (match history, fast), then the patterns
  // from the reviewed games (each one downloaded and compared with top players, slower)
  const barSlot = h("div", {}, windowBar(win, (w) => overviewHref(heroFilter, w), null, null));
  // sections arrive in any order; the single analysis pill (ui.js track) lists the ones still coming
  const recordSlot = h("div", {});
  const focusSlot = h("div", {});
  const studySlot = h("div", {});
  const rankSlot = h("div", {});
  const profileSlot = h("div", {});
  const falloffSlot = h("div", {});
  const sessionStatsSlot = h("div", {});
  const poolSlot = h("div", {});
  const northstarSlot = h("div", {});
  const habitsSlot = h("div", {});
  const heroesSlot = h("div", {});
  const sessionsSlot = h("div", {});
  const patternsError = h("div", {});
  const bestsSlot = h("div", {});
  const planSlot = h("div", {});
  // The first screen answers three questions: how am I doing (record), what do I work on (focus),
  // what do I study (losses worth a replay). The rest follows in four parts, all shown, with a sticky
  // row of links to jump between them.
  const groups = [
    ["habits", "Habits", "What keeps coming back in your games, how you die, how steady you are, your bests", [profileSlot, northstarSlot, habitsSlot, bestsSlot]],
    ["heroes", "Heroes and lanes", "Your heroes, lane matchups and the items you skip", [poolSlot, heroesSlot, planSlot]],
    ["shooting", "Shooting", "Where your bullets land against your gun's fall-off", [falloffSlot]],
    ["sessions", "Sessions", "When you win and lose: situations, sessions and streaks", [sessionStatsSlot, sessionsSlot]],
  ];
  const groupEls = groups.map(([key, title, hint, slots]) => h("section", { class: "ov-part", id: `ov-${key}` },
    h("header", { class: "ov-part-head" }, h("h2", {}, title), h("p", {}, hint)),
    h("div", { class: "ov-part-body" }, ...slots)));
  const jump = h("nav", { class: "ov-jump", "aria-label": "Overview sections" }, groups.map(([key, title], i) =>
    h("a", { href: `#ov-${key}`, onclick: (e) => { e.preventDefault(); groupEls[i].scrollIntoView({ behavior: "smooth", block: "start" }); } }, title)));
  view.replaceChildren(banner, tabBar, h("div", { class: "ov-page" }, barSlot, recordSlot, rankSlot, focusSlot, studySlot, patternsError, jump, ...groupEls));
  // the match-history parts render first; the hero table gains the per-hero profile once the reviews are in
  let ov = null, heroProfiles = null, gradeInfo = null, recordTitle = "";
  // letters on the game marks: every game's last known grade, the fresh ones from the reviews on top
  const renderRecord = () => ov && recordSlot.replaceChildren(recordCard(meta, ov, { account, heroFilter, title: recordTitle,
    grades: { ...(ov.grades ?? {}), ...(gradeInfo?.grades ?? {}) } }));
  const renderStats = () => {
    if (!ov) return;
    sessionStatsSlot.replaceChildren(...[worthKnowing(ov), sessionsBlock(ov)].filter(Boolean));
    poolSlot.replaceChildren(...[heroPool(meta, ov, (hid) => overviewHref(hid), heroProfiles)].filter(Boolean));
  };

  const oq = new URLSearchParams({ window: win });
  if (heroFilter) oq.set("hero_id", heroFilter);
  track(api(`/api/players/${account}/overview?${oq}`), "your record and averages")
    .then((o) => {
      const title = `${windowLabel(win, o.patch_since)}${heroFilter ? ` on ${heroName(meta, heroFilter)}` : ""}`;
      barSlot.replaceChildren(windowBar(win, (w) => overviewHref(heroFilter, w), o.patch_since, o.totals?.games ?? 0));
      ov = o;
      recordTitle = title;
      renderRecord();
      rankSlot.replaceChildren(...[rankJourney(meta, o.rank, account)].filter(Boolean));
      // games in the window that were never graded (older than the reviewed ones): grade them in the background
      const ungraded = o.games.filter((g) => !(o.grades ?? {})[String(g.match_id)]).length;
      if (ungraded && o.games.length <= 100) {
        const gq = new URLSearchParams({ limit: String(o.games.length) });
        if (heroFilter) gq.set("hero_id", heroFilter);
        track(api(`/api/players/${account}/grades?${gq}`), `grades for ${ungraded} game${ungraded === 1 ? "" : "s"}`).then(({ grades }) => { ov.grades = { ...(ov.grades ?? {}), ...grades }; renderRecord(); }).catch(() => {});
      }
      renderStats();
      bestsSlot.replaceChildren(...[personalBests(meta, o, account)].filter(Boolean));
    })
    .catch((err) => recordSlot.replaceChildren(h("p", { class: "error" }, `Couldn't read your match history: ${err.message}`)));

  const q = new URLSearchParams({ limit: "40", window: win });
  if (heroFilter) q.set("hero_id", heroFilter);
  // hits by fall-off zone: from games already built, so after the patterns (which download them)
  const loadFalloff = () => api(`/api/players/${account}/falloff?${oq}`)
    .then((f) => falloffSlot.replaceChildren(...[falloffCard(f, meta, heroFilter)].filter(Boolean)))
    .catch((err) => console.error("fall-off section:", err));
  const loadNorthStar = () => mountNorthStar(northstarSlot, (t) => {
    const nq = new URLSearchParams(oq);
    if (t != null) nq.set("tier", String(t));
    return `/api/players/${account}/northstar?${nq}`;
  });
  loadFalloff();
  loadNorthStar();
  track(api(`/api/players/${account}/patterns?${q}`), "patterns, deaths, souls and lanes: your recent games are downloaded and reviewed first")
    .then((p) => {
      const { focus, profile, habits, heroes, sessions, plan } = patternsView(p, account, q, meta);
      focusSlot.replaceChildren(...(focus ? [focus] : []));
      studySlot.replaceChildren(...[studyBlock(meta, p.study, account)].filter(Boolean));
      profileSlot.replaceChildren(...[profile, winningNumbers(p)].filter(Boolean));
      habitsSlot.replaceChildren(...habits);
      heroesSlot.replaceChildren(...heroes);
      sessionsSlot.replaceChildren(...sessions);
      planSlot.replaceChildren(...(plan ? [plan] : []));
      if (p.hero_profiles) { heroProfiles = p.hero_profiles; renderStats(); }
      if (p.grades && Object.keys(p.grades).length) { gradeInfo = { grades: p.grades, typical: p.grade_typical }; renderRecord(); }
      loadFalloff();
      loadNorthStar();
    })
    .catch((err) => patternsError.replaceChildren(h("p", { class: "error" }, `Couldn't read your games: ${err.message}`)));
  return null;
}

// on someone else's page: compare with you, and keep them in your friends
function friendActions(account, mine) {
  const add = h("button", { class: "btn small primary", type: "button", hidden: true }, "Add to friends");
  api(`/api/friends?account=${mine}`).then((f) => { add.hidden = f.friends.some((x) => x.account_id === account); }).catch(() => {});
  add.onclick = async () => {
    add.disabled = true;
    try { await post("/api/friends", { account: mine, friend: account, add: true }); add.textContent = "Added to friends"; }
    catch { add.disabled = false; }
  };
  return h("div", { class: "filters", style: { marginTop: "0.9rem" } },
    h("a", { class: "btn small", href: `#/friends/${account}` }, "Compare with you"), add);
}

function ticket(meta, m, account) {
  const hero = meta.heroes[m.hero_id];
  return h("a", { class: "ticket", href: `#/review/${m.match_id}/${account}`, style: heroVars(meta, m.hero_id) },
    h("span", { class: "stub" },
      h("img", { class: "portrait", src: hero?.card ?? "", alt: "", loading: "lazy" }),
      nameArt(meta, m.hero_id)),
    h("span", { class: "info" },
      stamp(m.won ? "Won" : "Lost", { won: m.won }),
      h("span", { class: "tk-grade" }, m.grade
        ? gradeBadge(m.grade.letter, { size: "md", award: m.grade.award, tip: `Grade ${m.grade.letter}: ${ordinal(m.grade.place)} of ${m.grade.of} in this game${m.grade.award ? `, best on the ${m.grade.award === "mvp" ? "winning" : "losing"} team` : ""}` })
        : h("span", { class: "tk-nograde", "data-tip": "Graded once the game is reviewed: open its review" }, "–")),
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
  if (!p.games) return { focus: null, profile: null, plan: null, habits: [h("p", { class: "muted" }, "No games to compare yet.")], heroes: [], sessions: [] };
  const lobby = Object.fromEntries((p.lobby ?? []).map((l) => [l.key, l]));
  const heading = h("h2", {},
    p.enough ? `What keeps happening in your last ${p.games} games` : "Play a few more games for patterns to show");
  const partial = p.window && p.window.reviewed < p.window.games
    ? h("p", { class: "lede" },
      `Read from your newest ${p.window.reviewed} of the ${p.window.games} games in this window: each game is downloaded and compared with top players, so the patterns stop at 40.`)
    : null;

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

  const plan = h("section", { class: "section ov-section" },
    h("h2", { style: { marginBottom: "1.2rem" } }, "Training plan"),
    claudeBlock({
      text: p.coach_text, available: p.coach_available && p.enough,
      url: `/api/players/${account}/patterns/coach?${q}`,
      intro: "Turns the patterns above into three habits to practise, with the evidence for each.",
      buttonLabel: "Write my training plan", waitText: "Writing your plan, usually 20–40 seconds…",
      footer: "Written by Claude from your numbers.",
    }));
  const econ = economyWindow(p.economy, { tierName });
  return {
    focus,
    profile: skillProfile(p),
    plan,
    // the folded groups below the first screen (see the overview layout in renderMe)
    habits: [h("section", { class: "section ov-section" }, heading, partial, h("div", { class: "cards" }, issues, strengths),
      econ ? h("div", { style: { marginTop: "2.2rem" } }, econ) : null), deathsBlock(p, meta), steadiness(p)].filter(Boolean),
    heroes: [matchups(meta, p), skippedItems(meta, p)].filter(Boolean),
    sessions: [winLoss(p)].filter(Boolean),
  };
}

// ------------------------------------------------------------------ next-game focus
// One concrete thing to do differently, per measure (shown when that measure is the top gap).
const TIPS = {
  nw_10: "Last-hit every trooper and shoot the orb as it rises, before the enemy can deny it. Stay on your wave until about 6:00 unless it's pushed into their Guardian.",
  nw_20: "After lane, keep a wave and a camp on your path: clear your wave, take the nearest jungle camp, then meet the next wave instead of walking empty.",
  souls_per_min: "Never walk across the map empty-handed: every rotation should pass through a wave or a jungle camp.",
  last_hits_10: "Shoot a trooper only when your shot kills it, then shoot the orb. Don't take a trade that costs you a wave.",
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
  hero_hits_per_min: "Keep your gun on heroes: poke whenever an enemy steps up to last-hit, and shoot in fights instead of only using abilities.",
  other_hits_per_min: "Use your gun to farm: last-hit troopers, clear a camp between waves and shoot Guardians when your wave is on them.",
  hero_accuracy: "Shoot when the shot can land: get into your gun's full-damage range before firing, and stop at heroes behind cover.",
  bullet_close_share: "Close in before you shoot: past your gun's fall-off start (20 m for most heroes) every bullet loses damage. The Shooting tab of a game review shows your gun's curve.",
  misses_per_min: "Shoot when the shot can land: get into your gun's range before firing and stop shooting at heroes behind cover.",
};
const LOWER_IS_BETTER = /death|dead|lost|first_3200|first_6400|unspent|misses/;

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

// First visit without an account: ask once, remember it in this browser.
function welcome(me) {
  const error = h("p", { class: "error small", role: "alert", hidden: true }, "");
  const form = h("form", {
    class: "filters", style: { marginTop: "1.2rem" },
    onsubmit: (e) => {
      e.preventDefault();
      const id = parseAccount(e.target.elements.account.value);
      if (id == null) {
        error.hidden = false;
        error.textContent = "That doesn't look like an account id or a Steam profile link with a number in it.";
        return;
      }
      setStoredAccount(id);
      if (location.hash === "#/" || location.hash === "") window.dispatchEvent(new HashChangeEvent("hashchange"));
      else location.hash = "#/";
    },
  },
    h("input", { name: "account", type: "search", required: true, autofocus: true, style: { minWidth: "min(100%, 22rem)" },
      placeholder: "Account id or Steam profile link", "aria-label": "Your account id or Steam profile link" }),
    h("button", { class: "btn", type: "submit" }, "Show my games"));
  return h("div", { class: "page-head" },
    h("h1", {}, "Your games"),
    h("p", { class: "lede" }, "Whose games should this show? Paste your Steam profile link (the one with the long number, ",
      h("code", {}, "steamcommunity.com/profiles/7656…"), ") or your Deadlock account id."),
    h("p", { class: "small muted" }, "It stays in this browser. Your games are downloaded from deadlock-api.com the first time you open them",
      me.lite ? " and kept in a small cache." : "."),
    form, error);
}
