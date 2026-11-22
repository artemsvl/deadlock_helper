// Match review: your game vs leaderboard players on the same hero and playstyle.
import { api, clock, dateTime, getMeta, h, heroIcon, itemIcon, pct, souls } from "../ui.js";

const ZONE_LABEL = {
  lane_own: "own lane", lane_other: "other lane", jungle_own: "own jungle", jungle_enemy: "enemy jungle",
  base_own: "own base", base_enemy: "enemy base", dead: "–",
};

const VERDICT_TEXT = {
  improve: "below most top players",
  strength: "better than most top players",
  typical: "in their usual range",
  style: "",
};

function fmt(value, unit) {
  if (value == null) return "–";
  if (unit === "souls") return value < 0 ? `−${souls(-value)}` : souls(value);
  if (unit === "pct") return pct(value);
  if (unit === "time") return clock(value);
  if (unit === "count") return String(Math.round(value));
  return Math.round(value).toLocaleString();
}

function pbar(c) {
  if (c.percentile == null) return h("span", { class: "muted" }, "not enough data");
  const left = Math.round(c.percentile * 100);
  return h("div", {
    class: `pbar v-${c.verdict}`, role: "img",
    "aria-label": `Your value is above ${left}% of top players' games`,
    "data-tip": `Above ${left}% of top players' games\nMiddle half: ${fmt(c.p25, c.unit)} to ${fmt(c.p75, c.unit)}`,
  },
    h("span", { class: "band", style: { left: "25%", width: "50%" } }),
    h("span", { class: "mid", style: { left: "50%" } }),
    h("span", { class: "mark", style: { left: `${left}%` } }));
}

function metricRow(c) {
  return h("tr", {},
    h("td", {}, h("div", { class: "mlabel" }, c.label), c.why ? h("small", { class: "muted" }, c.why) : null),
    h("td", { class: "num strong" }, fmt(c.value, c.unit)),
    h("td", { class: "num" }, fmt(c.median, c.unit)),
    h("td", { class: "pcell" }, pbar(c)),
    h("td", { class: `verdict v-${c.verdict}` }, VERDICT_TEXT[c.verdict] ?? ""));
}

function metricTable(rows) {
  return h("table", { class: "table metrics" },
    h("thead", {}, h("tr", {}, h("th", {}, "Measure"), h("th", { class: "num" }, "You"),
      h("th", { class: "num" }, "Top players"), h("th", {}, "Where you land"), h("th", {}, ""))),
    h("tbody", {}, rows.map(metricRow)));
}

// Minimal Markdown for the written review: ## headings, bullets, numbered lists, **bold**,
// and mm:ss times turned into replay links.
function renderMarkdown(md, matchId) {
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const inline = (s) => esc(s)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\b(\d{1,2}):([0-5]\d)\b/g, (m, mm, ss) => `<a href="#/match/${matchId}?t=${Math.max(0, Number(mm) * 60 + Number(ss) - 10)}">${m}</a>`);
  const out = [];
  let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const raw of md.split("\n")) {
    const line = raw.trimEnd();
    let m;
    if ((m = line.match(/^#{1,4}\s+(.*)/))) { close(); out.push(`<h3>${inline(m[1])}</h3>`); }
    else if ((m = line.match(/^\s*[-*]\s+(.*)/))) { if (list !== "ul") { close(); out.push("<ul>"); list = "ul"; } out.push(`<li>${inline(m[1])}</li>`); }
    else if ((m = line.match(/^\s*\d+\.\s+(.*)/))) { if (list !== "ol") { close(); out.push("<ol>"); list = "ol"; } out.push(`<li>${inline(m[1])}</li>`); }
    else if (!line.trim()) { close(); }
    else { close(); out.push(`<p>${inline(line)}</p>`); }
  }
  close();
  const div = h("div", { class: "prose" });
  div.innerHTML = out.join("");
  return div;
}

export async function renderReview(view, matchId, accountId) {
  const [meta, r] = await Promise.all([getMeta(), api(`/api/review/${matchId}/${accountId}`)]);
  const p = r.player;
  const comparisons = Object.fromEntries(r.comparisons.map((c) => [c.key, c]));

  const head = h("div", { class: "page-head review-head" },
    h("div", { class: "who" },
      h("a", { class: "back", href: `#/player/${accountId}` }, "My matches"),
      h("div", { class: "item-cell" }, heroIcon(meta, p.hero_id, { team: p.team }),
        h("h1", {}, `${p.hero}, ${r.match.won ? "won" : "lost"}`))),
    h("dl", { class: "stats", style: { flex: "1 1 30rem", marginTop: 0 } },
      h("div", {}, h("dt", {}, "Played"), h("dd", {}, dateTime(r.match.start_time))),
      h("div", {}, h("dt", {}, "Length"), h("dd", {}, clock(r.match.duration_s))),
      h("div", {}, h("dt", {}, "K/D/A"), h("dd", {}, `${p.kills}/${p.deaths}/${p.assists}`)),
      h("div", {}, h("dt", {}, "Souls"), h("dd", {}, souls(p.net_worth))),
      h("div", {}, h("dt", {}, "Lane"), h("dd", {}, p.lane ?? "–"))));

  const style = r.style;
  const older = meta.dataset?.first && new Date(String(r.match.start_time).replace(" ", "T")) < new Date(String(meta.dataset.first).replace(" ", "T"));
  const context = h("section", { class: "section" },
    older ? h("p", { class: "error", style: { padding: "0 0 0.6rem" } },
      "This match is older than the benchmark games, possibly from an earlier patch. Item and build comparisons may not apply.") : null,
    h("p", { class: "lede" },
      style ? [
        `Closest playstyle among top ${p.hero} players: `, h("strong", {}, style.name),
        ` (${pct(style.share)} of their games, ${pct(style.win_rate)} won). `,
        style.others.length ? `Other styles: ${style.others.map((o) => `${o.name} (${pct(o.share)}, ${pct(o.win_rate)} won)`).join("; ")}. ` : "",
      ] : "",
      `Compared with ${r.reference.games} games by ${r.reference.label}. `,
      h("a", { href: `#/heroes/${p.hero_id}` }, `See all ${p.hero} playstyles`), ", ",
      h("a", { href: `#/match/${matchId}` }, "open the replay"), "."));

  // written review
  const coachBody = h("div", {});
  const coach = h("section", { class: "section coach" }, h("h2", {}, "Written review"), coachBody);
  const writeBtn = (label, refresh) => {
    const btn = h("button", { class: `btn${refresh ? "" : " primary"}`, type: "button" }, label);
    btn.addEventListener("click", () => write(btn, refresh));
    return btn;
  };
  const showText = (text) => coachBody.replaceChildren(renderMarkdown(text, matchId),
    h("p", { class: "muted small" }, "Written by Claude from the numbers on this page. Times link to the replay."),
    r.coach_available ? writeBtn("Write it again", true) : null);
  async function write(btn, refresh) {
      btn.disabled = true;
      coachBody.replaceChildren(h("p", { class: "loading", style: { padding: "0.5rem 0" } }, "Writing the review, usually 20–40 seconds…"));
      try {
        const res = await fetch(`/api/review/${matchId}/${accountId}/coach${refresh ? "?refresh=true" : ""}`, { method: "POST" });
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail ?? res.statusText);
        showText(body.text);
      } catch (err) {
        btn.disabled = false;
        coachBody.replaceChildren(h("p", { class: "error", style: { padding: "0.5rem 0" } }, `Couldn't write the review: ${err.message}`), btn);
      }
  }
  if (r.coach_text) showText(r.coach_text);
  else if (r.coach_available) {
    coachBody.replaceChildren(h("p", { class: "muted" }, "Turns the comparison below into three concrete things to change, with replay times."),
      writeBtn("Write review with Claude", false));
  } else {
    coachBody.replaceChildren(h("p", { class: "muted" }, "Add ANTHROPIC_API_KEY to .env and restart the server to get a written review."));
  }

  // gaps + strengths
  const gaps = r.improve.slice(0, 6).map((k) => comparisons[k]);
  const strengths = r.strengths.slice(0, 4).map((k) => comparisons[k]);
  const summary = h("section", { class: "section" },
    h("h2", {}, "Biggest gaps"),
    gaps.length ? metricTable(gaps) : h("p", { class: "muted" }, "Nothing stands out below the benchmark."),
    strengths.length ? [h("h2", { style: { marginTop: "1.5rem" } }, "Strengths"), metricTable(strengths)] : null);

  // deaths
  const deaths = h("section", { class: "section" },
    h("h2", {}, `Deaths (${r.deaths.length})`),
    h("p", { class: "lede" }, "Near = within about 1,500 units when you died. Times open the replay 10 seconds earlier."),
    r.deaths.length ? h("table", { class: "table" },
      h("thead", {}, h("tr", {}, h("th", {}, "Time"), h("th", {}, "Killed by"), h("th", {}, "Where"),
        h("th", { class: "num" }, "Teammates near"), h("th", { class: "num" }, "Enemies near"), h("th", { class: "num" }, "Respawn"))),
      h("tbody", {}, r.deaths.map((d) => h("tr", {},
        h("td", {}, h("a", { href: `#/match/${matchId}?t=${Math.max(0, d.t - 10)}` }, clock(d.t))),
        h("td", {}, d.killer),
        h("td", {}, `${ZONE_LABEL[d.zone] ?? "–"}${d.enemy_half && !String(d.zone).endsWith("enemy") ? ", enemy half" : ""}`),
        h("td", { class: `num ${d.allies_near === 0 ? "down" : ""}` }, d.allies_near),
        h("td", { class: `num ${d.enemies_near > d.allies_near + 1 ? "down" : ""}` }, d.enemies_near),
        h("td", { class: "num" }, `${d.respawn_s} s`))))) : h("p", { class: "muted" }, "No deaths."));

  // items
  const it = r.items;
  const itemLine = (i, text) => h("li", { class: "item-cell" }, itemIcon(meta, i.item_id), h("span", {}, h("strong", {}, i.name), ` ${text}`));
  const dt = r.damage_taken;
  const items = h("section", { class: "section" },
    h("h2", {}, "Items"),
    h("div", { class: "two-col" },
      h("div", {},
        h("h3", { class: "sub" }, "Core items for your style you skipped"),
        it.missing_core.length ? h("ul", { class: "itemlist" }, it.missing_core.map((i) =>
          itemLine(i, `bought by ${pct(i.rate)} of top players, usually by ${clock(i.median_s)}`))) : h("p", { class: "muted" }, "None."),
        h("h3", { class: "sub" }, "Core items you got late"),
        it.late_core.length ? h("ul", { class: "itemlist" }, it.late_core.map((i) =>
          itemLine(i, `at ${clock(i.your_s)}, top players at ${clock(i.median_s)}`))) : h("p", { class: "muted" }, "None.")),
      h("div", {},
        h("h3", { class: "sub" }, "Against this enemy team"),
        r.counters.length ? h("ul", { class: "itemlist" }, r.counters.map((c) =>
          itemLine(c, `vs ${c.enemy}: ${pct(c.rate_with)} of top players buy it (${pct(c.rate_without)} otherwise)${c.you_bought ? ", you did" : ", you didn't"}`))) :
          h("p", { class: "muted" }, "No clear counter-items for this enemy team."),
        h("h3", { class: "sub" }, "Damage you took"),
        h("p", {}, dt.bullet_share == null ? "–" :
          `${pct(dt.spirit_share)} spirit, ${pct(dt.bullet_share)} bullet (top players: ${pct(1 - (dt.ref_bullet_share_median ?? 0))} spirit). ` +
          `Spirit resist items: ${dt.spirit_resist_items.join(", ") || "none"}. Bullet resist items: ${dt.bullet_resist_items.join(", ") || "none"}.`))));

  // all numbers
  const groups = [...new Set(r.comparisons.map((c) => c.group))];
  const all = h("details", { class: "section" },
    h("summary", { style: { cursor: "pointer", color: "var(--ink-2)" } }, `All ${r.comparisons.length} measures`),
    groups.map((g) => [h("h3", { class: "sub" }, g), metricTable(r.comparisons.filter((c) => c.group === g))]));

  view.replaceChildren(head, context, coach, summary, deaths, items, all);
  return null;
}
