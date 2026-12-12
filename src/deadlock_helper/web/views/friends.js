// Friends: the people you play with, a friend's profile next to yours, and how you do as a team.
//   #/friends              your friends, people you queue with, add one
//   #/friends/<account>    together (default), compare, teamwork, badges (?tab=)
import { api, clock, getMe, getMeta, h, heroIcon, heroName, heroVars, parseAccount, pct, post, souls, stamp, tabs } from "../ui.js";
import { badgeCard, medal, TIER_NAMES, tierTally, GROUPS } from "./badges.js";

const FRIEND_TABS = [["together", "Together"], ["compare", "Compare"], ["teamwork", "Teamwork"], ["badges", "Badges"]];
const fmtDate = (unix) => new Date(unix * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "2-digit" });
const record = (r) => `${r.wins}–${r.games - r.wins}`;
const rate = (r) => (r.games ? r.wins / r.games : null);
const nameOf = (p, fallback) => p?.name || fallback || `Player ${p?.account_id}`;

function avatar(p, cls = "") {
  return p?.avatar ? h("img", { class: `avatar ${cls}`, src: p.avatar, alt: "", loading: "lazy", referrerpolicy: "no-referrer" })
    : h("span", { class: `avatar blank ${cls}` }, (p?.name ?? "?").slice(0, 1).toUpperCase());
}

export async function renderFriends(view, friendId, params) {
  const me = await getMe();
  if (me.account_id == null) {
    view.replaceChildren(h("div", { class: "page-head" }, h("h1", {}, "Friends"),
      h("p", { class: "lede" }, "Set your own account first, on ", h("a", { href: "#/" }, "My games"), " or in ", h("a", { href: "#/settings" }, "Settings"), ".")));
    return null;
  }
  if (friendId == null) return renderList(view, me.account_id);
  if (friendId === me.account_id) { location.hash = "#/"; return null; }
  return renderFriend(view, me.account_id, friendId, params);
}

// ------------------------------------------------------------------ the list
async function renderList(view, account) {
  let data = await api(`/api/friends?account=${account}`);
  const root = h("div");
  view.replaceChildren(
    h("div", { class: "page-head" },
      h("h1", {}, "Friends"),
      h("p", { class: "lede" }, "The people you play with: open one to see your games together, compare your numbers, and how you play as a team.")),
    root);

  const draw = () => {
    const line = h("p", { class: "settings-status small", role: "status" });
    const input = h("input", { name: "friend", type: "search", placeholder: "Account id or Steam profile link", "aria-label": "Friend's account id or Steam profile link" });
    const addBtn = h("button", { class: "btn primary", type: "submit" }, "Add friend");
    const form = h("form", { class: "filters", onsubmit: async (e) => {
      e.preventDefault();
      const id = parseAccount(input.value);
      if (id == null) { line.textContent = "That doesn't look like an account id or a Steam profile link with a number in it."; line.className = "settings-status small bad"; return; }
      addBtn.disabled = true;
      try { data = await post("/api/friends", { account, friend: id, add: true }); draw(); }
      catch (err) { line.textContent = err.message; line.className = "settings-status small bad"; }
      finally { addBtn.disabled = false; }
    } }, input, addBtn);

    const add = async (id) => { data = await post("/api/friends", { account, friend: id, add: true }); draw(); };
    root.replaceChildren(
      h("section", { class: "section" },
        h("h2", {}, "Your friends"),
        data.friends.length ? h("div", { class: "friend-grid" }, data.friends.map((f) => friendCard(f, null)))
          : h("p", { class: "muted" }, "No friends saved yet. Add one below, or pick someone you queue with."),
        h("div", { style: { marginTop: "1.2rem" } }, form, line)),
      data.suggestions.length ? h("section", { class: "section" },
        h("h2", {}, "People you queue with"),
        h("p", { class: "lede" }, "Players who were in your party in two or more games (from deadlock-api.com)."),
        h("div", { class: "friend-grid" }, data.suggestions.map((f) => friendCard(f, () => add(f.account_id))))) : "");
  };
  draw();
  return null;
}

function friendCard(f, onAdd) {
  const party = f.party ? `${f.party} games in a party, ${record({ games: f.party, wins: f.party_wins })}` : "No party games found";
  return h("article", { class: "friend-card" },
    h("a", { class: "friend-link", href: `#/friends/${f.account_id}` },
      avatar(f),
      h("span", { class: "friend-name" }, h("b", {}, nameOf(f)), h("span", { class: "small muted" }, party))),
    onAdd ? h("button", { class: "btn small", type: "button", onclick: (e) => { e.currentTarget.disabled = true; onAdd(); } }, "Add") : null);
}

// ------------------------------------------------------------------ one friend
async function renderFriend(view, account, friend, params) {
  const tab = FRIEND_TABS.some(([k]) => k === params?.get("tab")) ? params.get("tab") : "together";
  const [meta, d] = await Promise.all([getMeta(), api(`/api/friends/${friend}?account=${account}`)]);
  const you = d.you, fr = d.friend;
  const friendName = nameOf(fr, `Player ${friend}`);
  let isFriend = d.is_friend;
  const toggle = h("button", { class: "btn small", type: "button" });
  const paintToggle = () => { toggle.textContent = isFriend ? "Remove from friends" : "Add to friends"; toggle.className = `btn small${isFriend ? "" : " primary"}`; };
  toggle.onclick = async () => {
    toggle.disabled = true;
    try { await post("/api/friends", { account, friend, add: !isFriend }); isFriend = !isFriend; paintToggle(); }
    finally { toggle.disabled = false; }
  };
  paintToggle();

  const mainHero = fr.heroes?.[0]?.hero_id;
  const banner = h("header", { class: "banner friend-banner", style: mainHero ? heroVars(meta, mainHero) : null },
    h("div", { style: { maxWidth: "1280px", margin: "0 auto" } },
      h("p", { class: "small" }, h("a", { href: "#/friends" }, "← Friends")),
      h("div", { class: "duo-head" },
        h("span", { class: "duo-avatars" }, avatar(you, "lg"), avatar(fr, "lg")),
        h("div", {},
          h("h1", {}, `You & ${friendName}`),
          h("p", { class: "lede" }, d.together.with.games
            ? `${d.together.with.games} games together, ${record(d.together.with)}${d.together.against.games ? `; ${d.together.against.games} against each other` : ""}.`
            : "No games together in your match histories yet."))),
      h("div", { class: "filters", style: { marginTop: "1rem" } },
        toggle,
        h("a", { class: "btn small", href: `#/player/${friend}` }, `${friendName}'s profile`),
        fr.profile ? h("a", { class: "btn small", href: fr.profile, target: "_blank", rel: "noopener" }, "Steam profile") : null)));

  const tabBar = h("div", { class: "home-tabs" }, tabs(FRIEND_TABS, tab, (k) => `#/friends/${friend}${k === "together" ? "" : `?tab=${k}`}`));
  const body = h("div");
  view.replaceChildren(...[banner, tabBar, d.note ? h("p", { class: "small muted" }, d.note) : null, body].filter(Boolean));
  if (tab === "compare") body.replaceChildren(compareView(meta, you, fr, friendName));
  else if (tab === "teamwork") teamworkView(body, meta, account, friend, friendName, d);
  else if (tab === "badges") badgesView(body, meta, account, friend, friendName, you, fr);
  else body.replaceChildren(togetherView(meta, d, account, friend, friendName));
  return null;
}

// ------------------------------------------------------------------ together
function togetherView(meta, d, account, friend, friendName) {
  const t = d.together;
  const since = t.since ? ` since your first game together (${fmtDate(t.since)})` : "";
  const stats = winTrack(t, friendName, since);

  const squad = h("section", { class: "section" },
    h("h2", {}, "Squad badges"),
    h("div", { class: "badge-grid" }, d.squad.map((b) => badgeCard(b))));

  const who = t.with.games ? h("section", { class: "section" },
    h("h2", {}, "Who does what"),
    h("ul", { class: "habit-list" },
      h("li", {}, "Richer at the end: ", h("b", {}, `you in ${t.richer.you}`), `, ${friendName} in ${t.richer.friend} of ${t.with.games} games`),
      h("li", {}, "More kills and assists: ", h("b", {}, `you in ${t.more_involved.you}`), `, ${friendName} in ${t.more_involved.friend}`),
      h("li", { class: "small muted" }, "The Teamwork tab looks inside the games: time near each other, fights taken together, deaths alone."))) : null;

  const pairs = t.pairs.length ? h("section", { class: "section" },
    h("h2", {}, "Hero pairs"),
    h("p", { class: "lede" }, "Your hero and theirs in the games you played together."),
    h("div", { class: "pair-list" }, t.pairs.slice(0, 12).map((p) => h("div", { class: "pair-row" },
      h("span", { class: "pair-heroes" }, heroIcon(meta, p.you, { tip: `You: ${heroName(meta, p.you)}` }), h("span", { class: "muted" }, "+"),
        heroIcon(meta, p.friend, { tip: `${friendName}: ${heroName(meta, p.friend)}` })),
      h("span", {}, `${heroName(meta, p.you)} + ${heroName(meta, p.friend)}`),
      h("span", { class: "small muted" }, `${p.games} game${p.games === 1 ? "" : "s"}`),
      h("b", { class: p.wins / p.games >= 0.5 ? "up" : "" }, record(p)))))) : null;

  const games = t.games.length ? h("section", { class: "section" },
    h("h2", {}, "Games together"),
    h("div", { class: "duo-games" }, t.games.map((g) => duoGame(meta, g, account, friend, friendName)))) : null;
  const against = t.against_games.length ? h("section", { class: "section" },
    h("h2", {}, "Against each other"),
    h("div", { class: "duo-games" }, t.against_games.map((g) => duoGame(meta, g, account, friend, friendName)))) : null;
  return h("div", {}, stats, squad, who, pairs, games, against);
}

// One 0–100% line with three marks: you without them, together, them without you.
function winTrack(t, friendName, since) {
  const marks = [["you", "You without them", t.you_without], ["together", "Together", t.with], ["friend", `${friendName} without you`, t.friend_without]]
    .filter(([, , r]) => r.games);
  if (!t.with.games) return h("p", { class: "muted" }, "No games on the same team yet: queue up and they'll show here.");
  const at = (r) => Math.min(96, Math.max(4, rate(r) * 100));
  // the two "without" marks sit under the line; stagger the second when they'd collide
  const below = marks.filter(([k]) => k !== "together").sort((x, y) => at(x[2]) - at(y[2]));
  const low = new Set(below.length === 2 && at(below[1][2]) - at(below[0][2]) < 22 ? [below[1][0]] : []);
  const cmp = (r) => (rate(t.with) > rate(r) ? "more" : rate(t.with) < rate(r) ? "less" : "the same");
  const sentence = [`Together you win ${pct(rate(t.with))}`,
    t.you_without.games ? `, ${cmp(t.you_without)} than you without them (${pct(rate(t.you_without))})` : "",
    t.friend_without.games ? ` and ${cmp(t.friend_without)} than ${friendName} without you (${pct(rate(t.friend_without))})` : "", "."].join("");
  return h("section", { class: "wr" },
    h("p", { class: "wr-sentence" }, sentence),
    h("div", { class: "wr-track", role: "img", "aria-label": marks.map(([, label, r]) => `${label} ${pct(rate(r))}`).join(", ") },
      h("span", { class: "wr-line" }),
      h("span", { class: "wr-fifty", "aria-hidden": "true" }),
      h("span", { class: "wr-axis", "aria-hidden": "true" }, h("span", {}, "0%"), h("span", {}, "50%"), h("span", {}, "100%")),
      marks.map(([k, label, r]) => h("span", { class: `wr-mark ${k}${low.has(k) ? " low" : ""}`, style: { left: `${at(r)}%` } },
        h("b", {}, pct(rate(r))), h("span", { class: "wr-label" }, label), h("span", { class: "wr-rec" }, `${record(r)}`)))),
    h("p", { class: "small muted wr-notes" },
      `${t.with.games} games together${t.with.party ? `, ${t.with.party === t.with.games ? "all" : t.with.party} in a party` : ""}. `,
      since ? `"Without" counts games${since}. ` : "",
      t.against.games ? `Against each other: you won ${t.against.wins} of ${t.against.games}.` : "Never on opposite teams so far."));
}

function duoGame(meta, g, account, friend, friendName) {
  const side = (s, who) => h("span", { class: "duo-side" },
    heroIcon(meta, s.hero_id, { tip: `${who}: ${heroName(meta, s.hero_id)}` }),
    h("span", {}, h("b", {}, `${s.kills}/${s.deaths}/${s.assists}`), h("span", { class: "small muted" }, ` ${souls(s.net_worth)}`)));
  return h("div", { class: "duo-game" },
    stamp(g.won ? "Won" : "Lost", { won: g.won }),
    side(g.you, "You"), side(g.friend, friendName),
    h("span", { class: "small muted hide-sm" }, `${fmtDate(g.start_time)} · ${g.duration_s ? clock(g.duration_s) : ""}${g.party ? " · party" : ""}`),
    h("span", { class: "go" },
      h("a", { class: "chip", href: `#/review/${g.match_id}/${account}` }, "Your review"),
      h("a", { class: "chip", href: `#/review/${g.match_id}/${friend}` }, "Theirs"),
      h("a", { class: "chip", href: `#/match/${g.match_id}` }, "Replay")));
}

// ------------------------------------------------------------------ compare
const COMPARE = [
  ["Win rate", (s) => (s.games ? s.wins / s.games : null), (v) => pct(v), true],
  ["Kills + assists per death", (s) => s.kda, (v) => v?.toFixed(2), true],
  ["Kills / deaths / assists", (s) => s.kills, (_, s) => `${s.kills?.toFixed(1)} / ${s.deaths?.toFixed(1)} / ${s.assists?.toFixed(1)}`, null],
  ["Souls per minute", (s) => s.souls_per_min, (v) => (v == null ? "–" : Math.round(v).toLocaleString()), true],
  ["Last hits per minute", (s) => s.last_hits_per_min, (v) => v?.toFixed(1), true],
  ["Denies per game", (s) => s.denies, (v) => v?.toFixed(1), true],
  ["Game length", (s) => s.duration_s, (v) => (v == null ? "–" : clock(v)), null],
  ["Games in the last 30 days", (s) => s.games_30d, (v) => String(v ?? "–"), null],
];

function compareView(meta, you, fr, friendName) {
  if (!you.games || !fr.games) return h("p", { class: "muted" }, "One of you has no normal games in the match history yet.");
  const rows = COMPARE.map(([label, get, fmt, higher]) => {
    const a = get(you), b = get(fr);
    const lead = higher == null || a == null || b == null || a === b ? null : (a > b) === higher ? "you" : "friend";
    const max = Math.max(Math.abs(a ?? 0), Math.abs(b ?? 0)) || 1;
    return h("div", { class: "cmp-row" },
      h("span", { class: `cmp-val left${lead === "you" ? " lead" : ""}` }, fmt(a, you) ?? "–"),
      h("span", { class: "cmp-bar left" }, h("i", { style: { width: `${(Math.abs(a ?? 0) / max) * 100}%` } })),
      h("span", { class: "cmp-label" }, label),
      h("span", { class: "cmp-bar right" }, h("i", { style: { width: `${(Math.abs(b ?? 0) / max) * 100}%` } })),
      h("span", { class: `cmp-val right${lead === "friend" ? " lead" : ""}` }, fmt(b, fr) ?? "–"));
  });
  const rank = (s) => {
    if (!s.badge) return h("span", { class: "small muted" }, "No rank shown");
    const r = (meta.ranks ?? []).find((x) => x.tier === Math.floor(s.badge / 10));
    return h("span", { class: "rank-chip" }, r?.image ? h("img", { src: r.image, alt: "" }) : null, `${r?.name ?? "Rank"} ${s.badge % 10}`);
  };
  const form = (s) => h("div", { class: "dots", "aria-label": "Last games, newest first: green won, red lost" },
    s.form.map((w) => h("i", { class: w ? "ok" : "bad" })));
  const shared = new Set(you.heroes.map((x) => x.hero_id).filter((id) => fr.heroes.some((y) => y.hero_id === id)));
  const pool = (s) => h("div", { class: "pool" }, s.heroes.slice(0, 6).map((x) => h("div", { class: `pool-row${shared.has(x.hero_id) ? " shared" : ""}` },
    heroIcon(meta, x.hero_id, { small: true }), h("span", {}, heroName(meta, x.hero_id)),
    h("span", { class: "small muted" }, `${x.games} · ${pct(x.wins / x.games)}`))));
  return h("div", {},
    h("p", { class: "lede" }, `Each of your last ${Math.min(you.games, fr.games) === you.games ? you.games : `${you.games} and ${fr.games}`} normal games, from the match histories. The lighter bar is ahead.`),
    h("div", { class: "cmp-head" }, h("span", {}, avatar(you), h("b", {}, "You")), h("span", {}), h("span", {}, h("b", {}, friendName), avatar(fr))),
    h("div", { class: "cmp" }, rows),
    h("div", { class: "cmp-cols" },
      h("section", { class: "window" }, h("header", { class: "window-title" }, h("h3", {}, "You")),
        h("div", { class: "window-body" }, rank(you), h("p", { class: "small muted", style: { margin: "0.8rem 0 0.3rem" } }, "Last 20 games"), form(you),
          h("p", { class: "small muted", style: { margin: "0.8rem 0 0.3rem" } }, "Heroes"), pool(you))),
      h("section", { class: "window" }, h("header", { class: "window-title" }, h("h3", {}, friendName)),
        h("div", { class: "window-body" }, rank(fr), h("p", { class: "small muted", style: { margin: "0.8rem 0 0.3rem" } }, "Last 20 games"), form(fr),
          h("p", { class: "small muted", style: { margin: "0.8rem 0 0.3rem" } }, "Heroes"), pool(fr)))),
    shared.size ? h("p", { class: "small muted" }, "Highlighted heroes are ones you both play.") : null);
}

// ------------------------------------------------------------------ teamwork
async function teamworkView(body, meta, account, friend, friendName, d) {
  if (!d.together.with.games) {
    body.replaceChildren(h("p", { class: "muted" }, "No games on the same team yet."));
    return;
  }
  const n = Math.min(10, d.together.with.games);
  body.replaceChildren(h("p", { class: "loading" }, `Reading your last ${n} games together… the first time downloads them (about 30 seconds).`));
  let tw;
  try { tw = await api(`/api/friends/${friend}/teamwork?account=${account}&limit=10`); }
  catch (err) { body.replaceChildren(h("p", { class: "error" }, `Couldn't read your games together: ${err.message}`)); return; }
  const t = tw.totals;
  if (!t.games) { body.replaceChildren(h("p", { class: "muted" }, "None of your games together could be downloaded.")); return; }
  const share = (x) => (x[1] ? x[0] / x[1] : null);
  const fights = t.fights;
  const fightRow = (label, x) => h("div", { class: "tw-row" }, h("span", {}, label), h("b", {}, `${x[0]} fights`),
    h("span", { class: x[0] && x[1] / x[0] >= 0.5 ? "up" : "" }, x[0] ? `won ${pct(x[1] / x[0])}` : "–"));
  const phaseBars = h("div", { class: "tw-phases" }, [["0_10", "0–10 min"], ["10_20", "10–20 min"], ["20_plus", "20+ min"]].map(([k, label]) =>
    h("div", { class: "tw-phase" }, h("span", { class: "small muted" }, label),
      h("span", { class: "tw-bar" }, h("i", { style: { width: `${(t.near_phases[k] ?? 0) * 100}%` } })), h("b", {}, pct(t.near_phases[k])))));
  const closeness = t.near_won != null && t.near_lost != null
    ? `In wins you were close ${pct(t.near_won)} of the time, in losses ${pct(t.near_lost)}.` : "";

  const measures = h("div", { class: "cmp" }, tw.measures.map((m) => {
    const v = t.medians[m.key] ?? {};
    const fmt = (x) => (x == null ? "–" : m.unit === "pct" ? pct(x) : m.unit === "souls" ? souls(x) : m.unit === "count" ? x.toFixed(1) : Math.round(x).toLocaleString());
    const lead = v.you == null || v.friend == null || v.you === v.friend ? null : (v.you > v.friend) === m.higher_better ? "you" : "friend";
    const max = Math.max(Math.abs(v.you ?? 0), Math.abs(v.friend ?? 0)) || 1;
    return h("div", { class: "cmp-row" },
      h("span", { class: `cmp-val left${lead === "you" ? " lead" : ""}` }, fmt(v.you)),
      h("span", { class: "cmp-bar left" }, h("i", { style: { width: `${(Math.abs(v.you ?? 0) / max) * 100}%` } })),
      h("span", { class: "cmp-label" }, m.label),
      h("span", { class: "cmp-bar right" }, h("i", { style: { width: `${(Math.abs(v.friend ?? 0) / max) * 100}%` } })),
      h("span", { class: `cmp-val right${lead === "friend" ? " lead" : ""}` }, fmt(v.friend)));
  }));

  const hip = tw.squad.find((b) => b.key === "joined_at_the_hip");
  body.replaceChildren(
    h("p", { class: "lede" }, `From ${t.games} of your games together (${record(t)}), read from both players' positions, fights and deaths.`,
      tw.skipped ? ` ${tw.skipped} couldn't be downloaded.` : ""),
    h("div", { class: "folders" },
      h("section", { class: "window" },
        h("header", { class: "window-title" }, h("h3", {}, "Near each other")),
        h("div", { class: "window-body" },
          h("p", { class: "tw-big" }, h("b", {}, pct(t.near_share)), " of the time you were both alive, within 25 m of each other"),
          phaseBars,
          h("p", { class: "small muted" }, closeness, ` Laned together in ${t.laned.games} of ${t.games} games (${record(t.laned)}).`),
          hip ? h("div", { style: { marginTop: "0.8rem" } }, badgeCard(hip)) : null)),
      h("section", { class: "window" },
        h("header", { class: "window-title" }, h("h3", {}, "Team fights")),
        h("div", { class: "window-body" },
          fightRow("Both of you in", fights.both), fightRow("Only you", fights.you), fightRow(`Only ${friendName}`, fights.friend),
          h("p", { class: "small muted", style: { marginTop: "0.8rem" } }, "Deaths with the other one within 30 m:"),
          h("div", { class: "tw-row" }, h("span", {}, "Yours"), h("b", {}, pct(share(t.you_deaths))), h("span", { class: "small muted" }, `${t.you_deaths[0]} of ${t.you_deaths[1]}`)),
          h("div", { class: "tw-row" }, h("span", {}, `${friendName}'s`), h("b", {}, pct(share(t.friend_deaths))), h("span", { class: "small muted" }, `${t.friend_deaths[0]} of ${t.friend_deaths[1]}`))))),
    h("section", { class: "section" },
      h("h2", {}, "Side by side in those games"),
      h("p", { class: "lede" }, "Medians over your games together: same games, same enemies."),
      h("div", { class: "cmp-head" }, h("span", {}, h("b", {}, "You")), h("span", {}), h("span", {}, h("b", {}, friendName))),
      measures),
    h("section", { class: "section" },
      h("h2", {}, "Game by game"),
      h("div", { class: "duo-games" }, tw.games.map((g) => h("div", { class: "duo-game tw-game" },
        stamp(g.won ? "Won" : "Lost", { won: g.won }),
        h("span", { class: "pair-heroes" }, heroIcon(meta, g.you_hero, { tip: "You" }), heroIcon(meta, g.friend_hero, { tip: friendName })),
        h("span", { class: "small" }, `Close ${pct(share(g.near))}`),
        h("span", { class: "small" }, `${g.fights.both[0]} fights together`),
        h("span", { class: "small muted hide-sm" }, g.laned_together ? "laned together" : `lanes: ${g.lanes.filter(Boolean).join(" / ") || "–"}`),
        h("span", { class: "go" }, h("a", { class: "chip", href: `#/match/${g.match_id}` }, "Replay")))))));
}

// ------------------------------------------------------------------ badges, tale of the tape
// Mirrored around a centre spine: your medals on the left facing theirs on the right, the badge
// name between them. The side with the better tier is tinted from the spine outwards.
const points = (list) => list.filter((x) => x.group !== "roast").reduce((n, x) => n + (x.best_tier ?? 0), 0);

async function badgesView(body, meta, account, friend, friendName, you, fr) {
  body.replaceChildren(h("p", { class: "loading" }, "Reading both of your recent games for badges… the first time downloads up to 20 games each."));
  let a, b;
  try { [a, b] = await Promise.all([api(`/api/players/${account}/badges?limit=20`), api(`/api/players/${friend}/badges?limit=20`)]); }
  catch (err) { body.replaceChildren(h("p", { class: "error" }, `Couldn't read the badges: ${err.message}`)); return; }
  const theirs = Object.fromEntries([...b.badges, ...b.career].map((x) => [x.key, x]));
  const [pa, pb] = [points(a.badges), points(b.badges)];

  const corner = (p, label, pts, tally, games, side) => h("div", { class: `tape-corner ${side}${(side === "left" ? pa > pb : pb > pa) ? " ahead" : ""}` },
    avatar(p, "lg"),
    h("div", { class: "tape-corner-text" },
      h("span", { class: "tape-who" }, label),
      h("span", { class: "tape-points" }, h("b", {}, pts), " points"),
      tierTally(tally),
      h("span", { class: "small muted" }, `from the last ${games} games`)));

  const meta_ = (x, acc) => {
    const tier = x.best_tier ?? 0;
    if (x.group === "career") return [h("b", {}, x.value ?? "–"), tier ? ` · ${TIER_NAMES[tier]}` : ""];
    if (!tier) return [h("span", { class: "muted" }, "not yet")];
    return [h("b", {}, x.tiered ? TIER_NAMES[tier] : "Earned"), x.games ? ` in ${x.games} game${x.games === 1 ? "" : "s"}` : "",
      x.best && acc != null ? h("a", { href: `#/review/${x.best.match_id}/${acc}`, "data-tip": "Open the best game" }, "best game") : null];
  };
  const cell = (x, acc, side) => {
    const m = x ? medal(x.group, x.best_tier, { tiered: x.tiered, size: "sm" }) : medal("career", 0, { size: "sm" });
    const text = h("span", { class: "tape-meta" }, x ? meta_(x, acc) : "–");
    return h("span", { class: `tape-cell ${side}` }, side === "left" ? [text, m] : [m, text]);
  };
  const row = (x, y, accA, accB) => {
    const ta = x?.best_tier ?? 0, tb = y?.best_tier ?? 0;
    const lead = ta === tb ? "" : ta > tb ? " lead-left" : " lead-right";
    return h("div", { class: `tape-row${lead}${!ta && !tb ? " is-empty" : ""}` },
      cell(x, accA, "left"), h("span", { class: "tape-name", "data-tip": x.text }, x.name), cell(y, accB, "right"));
  };
  const group = (label, mine, accA, accB, scored = true) => {
    const sa = mine.reduce((n, x) => n + (x.best_tier ?? 0), 0);
    const sb = mine.reduce((n, x) => n + (theirs[x.key]?.best_tier ?? 0), 0);
    return h("section", { class: "tape-group" },
      h("header", { class: "tape-group-head" },
        scored ? h("span", { class: `tape-score left${sa > sb ? " ahead" : ""}` }, sa) : h("span"),
        h("h3", {}, label),
        scored ? h("span", { class: `tape-score right${sb > sa ? " ahead" : ""}` }, sb) : h("span")),
      mine.map((x) => row(x, theirs[x.key], accA, accB)));
  };

  body.replaceChildren(h("div", { class: "tape" },
    h("div", { class: "tape-head" },
      corner(you, "You", pa, a.tiers, a.games, "left"),
      h("span", { class: "tape-vs", "aria-hidden": "true" }, "vs"),
      corner(fr, friendName, pb, b.tiers, b.games, "right")),
    h("p", { class: "small muted tape-note" }, "Best tier per badge: tier I is 1 point, II is 2, III is 3. Each of you from your own recent games; roasts don't score."),
    group("Career", a.career, null, null),
    GROUPS.map(([g, label]) => group(label, a.badges.filter((x) => x.group === g), account, friend, g !== "roast"))));
}
