// Reference lanes: winning higher-rank games with the same (or closest) 2v2 laneup
// so you can compare 0–9:00 items & farm and jump straight into 2D Replay, full Review, or Deadlock Watch.
import { api, h, heroIcon, itemIcon, souls } from "../ui.js";

const MIN_TIERS = [
  { value: 8, label: "Oracle+" },
  { value: 6, label: "Ritualist+" },
  { value: 0, label: "Any rank" },
];

function fmtTime(s) {
  const m = Math.floor((s ?? 0) / 60);
  const sec = Math.round((s ?? 0) % 60);
  return `${m}:${String(sec).padStart(2, "0")}`;
}

function fmtSigned(v) {
  if (v == null) return "–";
  const r = Math.round(v);
  if (r > 0) return `+${souls(r)}`;
  if (r < 0) return `−${souls(Math.abs(r))}`;
  return "0";
}

function heroChip(meta, hObj) {
  const img = heroIcon(meta, hObj.id, { small: true });
  img.loading = "eager";
  return h("span", { class: `lr-hero ${hObj.matched ? "match" : ""}` }, img, hObj.name);
}

function itemChip(meta, it, highlightNew) {
  const img = itemIcon(meta, it.id);
  img.loading = "eager";
  return h("span", {
    class: `lr-item slot-${it.slot || "weapon"} ${highlightNew ? "diff" : ""}`,
    "data-tip": highlightNew ? `${it.name} at ${fmtTime(it.time_s)} (not in your 0–9:00 build)` : `${it.name} at ${fmtTime(it.time_s)}`,
  },
    img,
    h("span", {}, it.name),
    h("small", { class: "muted" }, fmtTime(it.time_s)));
}

function baselineBanner(d) {
  const yl = d.your_lane;
  const b = d.baseline || {};
  const parts = [];
  if (b.exact4 && b.exact4.matches > 0) {
    const wr = b.exact4.win_rate != null ? `${Math.round(b.exact4.win_rate * 100)}% WR` : "";
    const nwd = b.exact4.nw_diff_15 != null ? `, avg ${fmtSigned(b.exact4.nw_diff_15)} at 15:00` : "";
    parts.push(`Exact 4/4 (${yl.my_hero_name} + ${yl.partner_name} vs ${yl.enemy_names.join(" + ")}): ${b.exact4.matches} ${d.min_tier_name} games (${wr}${nwd})`);
  } else if (yl.partner_name) {
    const allN = b.exact4_all_ranks?.matches ?? 0;
    parts.push(allN > 0
      ? `Exact 4/4 (${yl.my_hero_name} + ${yl.partner_name} vs ${yl.enemy_names.join(" + ")}): 0 ${d.min_tier_name} games in 30d (${allN} across all ranks)`
      : `Exact 4/4 (${yl.my_hero_name} + ${yl.partner_name} vs ${yl.enemy_names.join(" + ")}): 0 ranked games in 30d`);
  }
  if (b.vs_duo && b.vs_duo.matches > 0) {
    const wr = b.vs_duo.win_rate != null ? `${Math.round(b.vs_duo.win_rate * 100)}% WR` : "";
    const nwd = b.vs_duo.nw_diff_15 != null ? `, avg ${fmtSigned(b.vs_duo.nw_diff_15)} at 15:00` : "";
    parts.push(`${yl.my_hero_name} vs ${yl.enemy_names.join(" + ")} (${d.min_tier_name}): ${b.vs_duo.matches} games (${wr}${nwd})`);
  }
  if (!parts.length) return null;
  return h("div", { class: "lr-base" }, parts.join(" · "));
}

function refCard(meta, r, yourItemIds) {
  const copyBtn = h("button", {
    class: "btn-ghost lr-btn",
    type: "button",
    "data-tip": "Paste in Deadlock → Watch → Search by Match ID for the full 3D in-game replay",
    onclick: () => {
      navigator.clipboard?.writeText(String(r.match_id)).catch(() => {});
      copyBtn.textContent = `Copied ${r.match_id}`;
      setTimeout(() => { copyBtn.textContent = `Copy ID ${r.match_id}`; }, 2000);
    },
  }, `Copy ID ${r.match_id}`);

  const demoBtn = h("button", {
    class: "btn-ghost lr-btn",
    type: "button",
    "data-tip": "Fetch direct Valve .dem.bz2 replay download (unzip to Deadlock/game/citadel/replays/ and run playdemo)",
    onclick: () => {
      demoBtn.disabled = true;
      demoBtn.textContent = "Fetching .dem…";
      api(`/api/matches/${r.match_id}/demo`)
        .then((d) => {
          demoBtn.disabled = false;
          if (d?.demo_url) {
            demoBtn.textContent = "Download .dem";
            window.open(d.demo_url, "_blank", "noopener");
          } else {
            demoBtn.textContent = "Demo expired";
          }
        })
        .catch(() => {
          demoBtn.disabled = false;
          demoBtn.textContent = "Demo unavailable";
        });
    },
  }, "Download .dem");

  const leadCls = r.lead9 >= 200 ? "ahead" : r.lead9 <= -200 ? "behind" : "";
  const ageTxt = r.age_days != null ? (r.age_days < 1 ? "today" : `${Math.round(r.age_days)}d ago`) : "";

  return h("div", { class: "lr-card" },
    h("div", { class: "lr-card-head" },
      h("div", { class: "lr-tags" },
        h("span", { class: `lr-qual q${r.quality}` }, r.quality_label),
        h("span", { class: "lr-rank" }, r.badge_name),
        r.won_lane ? h("span", { class: "lr-pill good" }, `Won lane (${fmtSigned(r.lead9)})`) : h("span", { class: "lr-pill" }, "Won game"),
        ageTxt ? h("span", { class: "muted small" }, ageTxt) : null),
      h("div", { class: "lr-actions" },
        h("a", { class: "btn-ghost lr-btn primary", href: `#/match/${r.match_id}?slot=${r.slot}&t=45` }, "Watch 2D replay (0:45)"),
        h("a", { class: "btn-ghost lr-btn", href: `#/review/${r.match_id}/${r.account_id}` }, "Inspect review"),
        copyBtn,
        demoBtn)),
    h("div", { class: "lr-matchup" },
      h("div", { class: "lr-side" }, r.allies.map((a) => heroChip(meta, a))),
      h("span", { class: "muted small" }, "vs"),
      h("div", { class: "lr-side" }, r.enemies.map((e) => heroChip(meta, e))),
      h("div", { class: "lr-stats" },
        h("span", {}, h("b", {}, souls(r.nw9)), " NW @9:00"),
        h("span", { class: leadCls }, h("b", {}, fmtSigned(r.lead9)), " vs lane"),
        h("span", {}, h("b", {}, r.dmg9.toLocaleString()), " dmg"),
        h("span", {}, h("b", {}, String(r.deaths9)), r.deaths9 === 1 ? " death" : " deaths"))),
    r.items_9?.length
      ? h("div", { class: "lr-items" },
          h("span", { class: "lr-items-lbl muted small" }, "0–9:00 items:"),
          ...r.items_9.map((it) => itemChip(meta, it, !yourItemIds.has(it.id))))
      : null);
}

export function laneRefsWindow(meta, matchId, accountId) {
  let minTier = 6;
  const body = h("div", { class: "window-body" });
  const select = h("select", {
    class: "lr-select",
    "aria-label": "Minimum reference rank",
    onchange: (e) => {
      minTier = Number(e.target.value);
      if (loaded) load();
    },
  }, MIN_TIERS.map((o) => h("option", { value: String(o.value), selected: o.value === minTier }, o.label)));

  let loaded = false;
  let reqId = 0;

  const renderIdle = () => {
    body.replaceChildren(
      h("div", { class: "lr-idle" },
        h("p", { class: "muted", style: { margin: 0 } },
          "Search recent Ranked wins on deadlock-api.com for this exact 2v2 laneup (falling back to your hero vs. both enemy laners) to compare 0–9:00 items, farm, and watch their replay."),
        h("button", { class: "btn-ghost lr-btn primary", type: "button", onclick: load }, "Find winning reference lanes")));
  };

  const load = () => {
    loaded = true;
    const id = ++reqId;
    body.replaceChildren(h("p", { class: "muted", style: { margin: 0 } },
      "Searching recent Ranked games for this lane matchup (takes ~3–5 s the first time, cached 24 h)…"));
    api(`/api/review/${matchId}/${accountId}/lanerefs?min_tier=${minTier}`)
      .then((d) => {
        if (id !== reqId) return;
        if (!d.available) {
          body.replaceChildren(
            h("p", { class: "muted", style: { margin: 0 } }, d.error || "Could not load reference lanes right now."),
            h("button", { class: "btn-ghost lr-btn", style: { marginTop: "0.6rem" }, type: "button", onclick: load }, "Retry"));
          return;
        }
        const yl = d.your_lane;
        const yourItemIds = new Set((yl.items_9 || []).map((it) => it.id));
        const nodes = [];
        const base = baselineBanner(d);
        if (base) nodes.push(base);

        // Your own 0–9:00 strip for side-by-side itemization & farm comparison
        nodes.push(h("div", { class: "lr-yours" },
          h("div", { class: "lr-yours-head" },
            h("strong", {}, `Your lane (${yl.my_hero_name}${yl.partner_name ? ` + ${yl.partner_name}` : ""} vs ${yl.enemy_names.join(" + ")})`),
            h("div", { class: "lr-stats" },
              h("span", {}, h("b", {}, souls(yl.nw9)), " NW @9:00"),
              h("span", { class: yl.lead9 >= 200 ? "ahead" : yl.lead9 <= -200 ? "behind" : "" }, h("b", {}, fmtSigned(yl.lead9)), " vs lane"),
              h("span", {}, h("b", {}, yl.dmg9.toLocaleString()), " dmg"),
              h("span", {}, h("b", {}, String(yl.deaths9)), yl.deaths9 === 1 ? " death" : " deaths"))),
          yl.items_9?.length
            ? h("div", { class: "lr-items" },
                h("span", { class: "lr-items-lbl muted small" }, "Your 0–9:00 items:"),
                ...yl.items_9.map((it) => itemChip(meta, it, false)))
            : null));

        if (!d.refs?.length) {
          nodes.push(h("p", { class: "muted", style: { margin: "0.8rem 0 0" } },
            `No winning ${d.min_tier_name} reference lanes found in the last 21 days. Try lowering the minimum rank filter above.`));
        } else {
          nodes.push(h("div", { class: "lr-list" }, d.refs.map((r) => refCard(meta, r, yourItemIds))));
          nodes.push(h("p", { class: "small muted", style: { marginTop: "0.75rem" } },
            "Highlighted items weren't in your 0–9:00 build. 2D Replay & full Review open directly inside deadlock-helper; Copy ID pastes into Deadlock → Watch for the 3D replay (games <14 days old)."));
        }
        body.replaceChildren(...nodes);
      })
      .catch(() => {
        if (id !== reqId) return;
        body.replaceChildren(
          h("p", { class: "muted", style: { margin: 0 } }, "Reference lane search failed (deadlock-api.com may be busy)."),
          h("button", { class: "btn-ghost lr-btn", style: { marginTop: "0.6rem" }, type: "button", onclick: load }, "Retry"));
      });
  };

  renderIdle();
  return h("section", { class: "window lanerefs", style: { marginTop: "1.6rem" } },
    h("header", { class: "window-title" },
      h("h2", {}, "Reference lanes: winning replays for this matchup"),
      h("div", { class: "lr-controls" },
        h("small", {}, "min rank"),
        select)),
    body);
}
