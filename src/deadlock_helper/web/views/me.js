// Your recent matches (from DEADLOCK_ACCOUNT_ID in .env, or any account id).
import { api, clock, getMeta, h, heroIcon, heroName, souls } from "../ui.js";

const fmtDate = (unix) =>
  new Date(unix * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

export async function renderMe(view, accountId) {
  const [meta, me] = await Promise.all([getMeta(), api("/api/me")]);
  const account = accountId ?? me.account_id;
  const own = account != null && account === me.account_id;

  const picker = h("form", {
    class: "filters",
    onsubmit: (e) => {
      e.preventDefault();
      const v = e.target.elements.account.value.trim();
      if (/^\d+$/.test(v)) location.hash = `#/player/${v}`;
    },
  },
    h("label", { class: "field" }, "Account id (Steam32)",
      h("input", { name: "account", type: "search", inputmode: "numeric", value: account ?? "", placeholder: "e.g. 1009530639" })),
    h("button", { class: "btn", type: "submit" }, "Show matches"));

  if (account == null) {
    view.replaceChildren(
      h("div", { class: "page-head" }, h("h1", {}, "My matches"),
        h("p", { class: "lede" }, "Set DEADLOCK_ACCOUNT_ID in .env to open your matches here by default, or enter an account id.")),
      picker);
    return null;
  }

  const { matches: rows, note } = await api(`/api/players/${account}/matches`);
  const head = h("div", { class: "page-head" },
    h("h1", {}, own ? "My matches" : `Player ${account}`),
    picker,
    h("p", { class: "lede" },
      "Open a review to compare a match with leaderboard players on the same hero: farm, deaths, items, objectives, and the playstyle you were closest to."),
    note ? h("p", { class: "muted small" }, note) : null);

  if (!rows.length) {
    view.replaceChildren(head, h("p", { class: "empty" }, "No matches found for this account. The API only knows matches it has stored."));
    return null;
  }
  const table = h("table", { class: "table" },
    h("thead", {}, h("tr", {},
      h("th", {}, "Played"), h("th", {}, "Hero"), h("th", {}, "Result"), h("th", { class: "num" }, "K/D/A"),
      h("th", { class: "num" }, "Souls"), h("th", { class: "num" }, "Length"), h("th", {}, ""))),
    h("tbody", {}, rows.map((m) => {
      const normal = m.game_mode === 1;
      return h("tr", {},
        h("td", {}, fmtDate(m.start_time)),
        h("td", {}, h("span", { class: "item-cell" }, heroIcon(meta, m.hero_id, { small: true }), heroName(meta, m.hero_id))),
        h("td", { class: m.won ? "up" : "down" }, m.won ? "Won" : "Lost"),
        h("td", { class: "num" }, `${m.kills}/${m.deaths}/${m.assists}`),
        h("td", { class: "num" }, souls(m.net_worth)),
        h("td", { class: "num" }, m.duration_s ? clock(m.duration_s) : "–"),
        h("td", { class: "actions" },
          normal ? h("a", { href: `#/review/${m.match_id}/${account}` }, "Review") : h("span", { class: "muted", "data-tip": "Reviews cover normal 6v6 games" }, "Street Brawl"),
          normal ? h("a", { href: `#/match/${m.match_id}` }, "Replay") : null));
    })));
  view.replaceChildren(head, table);
  return null;
}
