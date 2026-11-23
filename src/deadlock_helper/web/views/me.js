// Home: your recent games, what keeps happening across them, and a training plan.
import { api, claudeBlock, clock, fmtValue, getMeta, h, heroName, heroVars, nameArt, ordinal, pct, souls, stamp, tabs } from "../ui.js";
import { renderProgress } from "./progress.js";

const HOME_TABS = [["overview", "What keeps happening"], ["progress", "Progress"], ["games", "Games"]];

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
    .then((p) => patternsSlot.replaceChildren(...patternsView(p, account, q)))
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
      h("span", { class: "big hide-sm" }, `${souls(m.net_worth)}`, h("span", { class: "muted small" }, " souls")),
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

function patternsView(p, account, q) {
  if (!p.games) return [h("p", { class: "muted" }, "No games to compare yet.")];
  const lobby = Object.fromEntries((p.lobby ?? []).map((l) => [l.key, l]));
  const heading = h("h2", { style: { marginBottom: "1.4rem" } },
    p.enough ? `What keeps happening in your last ${p.games} games` : "Play a few more games for patterns to show");

  const issues = (p.recurring_distinct ?? p.recurring ?? []).slice(0, 3).map((m) => {
    const l = lobby[m.key];
    return h("article", { class: "window issue" },
      h("header", { class: "window-title" }, h("h3", {}, m.label)),
      h("div", { class: "window-body" },
        h("div", { class: "count" }, `${m.flagged}`, h("small", {}, ` of ${m.games} games`)),
        h("div", { class: "vs" },
          h("span", {}, "You", h("b", {}, fmtValue(m.typical_value, m.unit))),
          h("span", { "data-tip": "Median of players at your level: recent games of the people you get matched with" }, "Your level",
            h("b", {}, m.peer_benchmark != null ? fmtValue(m.peer_benchmark, m.unit) : "–")),
          h("span", {}, "Top players", h("b", {}, fmtValue(m.benchmark, m.unit)))),
        h("p", { class: "why" }, [
          l ? `Usually ${ordinal(Math.round(l.median_rank))} of 12 in your games.` : "",
          m.why ? `Why it matters: ${m.why}.` : "", trendText(m.trend)].filter(Boolean).join(" "))));
  });
  const strengths = (p.strengths ?? []).slice(0, 1).map((m) =>
    h("article", { class: "window issue good" },
      h("header", { class: "window-title" }, h("h3", {}, `Strength: ${m.label}`)),
      h("div", { class: "window-body" },
        h("div", { class: "count" }, `${m.strong}`, h("small", {}, ` of ${m.games} games`)),
        h("p", { class: "why" }, `Better than most top players: you ${fmtValue(m.typical_value, m.unit)}, top players ${fmtValue(m.benchmark, m.unit)}. Keep it up.`))));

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
  return [h("section", { class: "section", style: { marginTop: 0 } }, heading, h("div", { class: "cards" }, issues, strengths), folders), plan];
}
