import { api, clock, dateTime, getMeta, h, heroIcon, TEAM_NAMES } from "../ui.js";

const MIN_LB_OPTIONS = [["0", "Any"], ["4", "4 or more"], ["6", "6 or more"], ["8", "8 or more"]];

export async function renderMatches(view, params) {
  const meta = await getMeta();
  const hero = params.get("hero") ?? "";
  const minLb = params.get("min_lb") ?? "0";
  const q = new URLSearchParams({ min_lb: minLb, limit: "500" });
  if (hero) q.set("hero_id", hero);
  const matches = await api(`/api/matches?${q}`);

  const setFilter = (key, value) => {
    const next = new URLSearchParams(params);
    if (value && value !== "0") next.set(key, value); else next.delete(key);
    location.hash = `#/?${next}`;
  };

  const heroOptions = Object.entries(meta.heroes).sort((a, b) => a[1].name.localeCompare(b[1].name));
  const filters = h("div", { class: "filters" },
    h("label", { class: "field" }, "Hero",
      h("select", { onchange: (e) => setFilter("hero", e.target.value) },
        h("option", { value: "" }, "Any hero"),
        heroOptions.map(([id, hr]) => h("option", { value: id, selected: id === hero }, hr.name)))),
    h("label", { class: "field" }, "Leaderboard players in the match",
      h("select", { onchange: (e) => setFilter("min_lb", e.target.value) },
        MIN_LB_OPTIONS.map(([v, t]) => h("option", { value: v, selected: v === minLb }, t)))),
  );

  const head = h("div", { class: "page-head" },
    h("h1", {}, "Matches"),
    filters,
    h("p", { class: "lede" },
      "Recent games where several regional-leaderboard players played together. Open one to replay where everyone was and what they had bought."),
  );

  if (!matches.length) {
    const msg = meta.dataset.matches
      ? "No matches fit these filters. Try another hero or fewer leaderboard players."
      : h("span", {}, "No matches built yet. Run ", h("code", {}, "deadlock-helper discover"), ", ",
          h("code", {}, "download"), " and ", h("code", {}, "build"), ", then reload this page.");
    view.replaceChildren(head, h("p", { class: "empty" }, msg));
    return null;
  }

  const teamCell = (m, team) => h("div", { class: "icons" },
    (m[`team${team}_heroes`] ?? []).map((id) => heroIcon(meta, id, { team, small: true })),
    m.winning_team === team ? h("span", { class: "won-tag" }, "Won") : null);

  const table = h("table", { class: "table" },
    h("thead", {}, h("tr", {},
      h("th", {}, "Played"), h("th", { class: "num" }, "Length"), h("th", { class: "num" }, "Leaderboard players"),
      h("th", {}, TEAM_NAMES[0]), h("th", {}, TEAM_NAMES[1]))),
    h("tbody", {}, matches.map((m) =>
      h("tr", { class: "rowlink", onclick: (e) => { if (!e.target.closest("a")) location.hash = `#/match/${m.match_id}`; } },
        h("td", {}, h("a", { href: `#/match/${m.match_id}` }, dateTime(m.start_time))),
        h("td", { class: "num" }, clock(m.duration_s)),
        h("td", { class: "num" }, `${m.n_leaderboard_players} of 12`),
        h("td", {}, teamCell(m, 0)),
        h("td", {}, teamCell(m, 1)),
      ))),
  );
  view.replaceChildren(head, table);
  return null;
}
