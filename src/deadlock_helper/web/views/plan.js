// Pre-game plan: pick your hero and the enemy team (during hero select or the loading screen)
// and get the playstyle, builds, counter-items and numbers that worked against that lineup,
// plus reminders from your own games.
import { api, clock, fmtValue, getMeta, h, heroBanner, heroName, itemIcon, pct, rateRange, shopCard } from "../ui.js";

const MAX_ENEMIES = 6;

// Game-plan numbers: [key, label, unit, lower is better]
const TARGETS = [
  ["nw_10", "Souls at 10:00", "souls", false],
  ["left_lane_s", "Leave lane at", "time", null],
  ["first_3200_s", "First 3.2k item by", "time", true],
  ["first_6400_s", "First 6.4k item by", "time", true],
  ["jungle_0_10", "Time in jungle, 0–10 min", "pct", null],
  ["objective_presence", "Present when your team takes a structure", "pct", false],
  ["hero_damage_per_min", "Hero damage per minute", "num", false],
  ["deaths", "Deaths", "count", true],
];

export async function renderPlan(view, params) {
  const [meta, me, heroTable] = await Promise.all([getMeta(), api("/api/me"), api("/api/heroes")]);
  // only heroes that are actually played (the asset list also has unreleased ones)
  const playable = heroTable.filter((r) => r.games >= 20).map((r) => r.hero_id);
  let hero = params.get("hero") ? Number(params.get("hero")) : null;
  const enemies = (params.get("vs") ?? "").split(",").filter(Boolean).map(Number).slice(0, MAX_ENEMIES);

  if (hero == null && me.account_id != null) {
    // default to the hero you play most
    try {
      const { matches } = await api(`/api/players/${me.account_id}/matches`);
      const counts = {};
      for (const m of matches) if (m.game_mode === 1) counts[m.hero_id] = (counts[m.hero_id] ?? 0) + 1;
      const top = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
      if (top) hero = Number(top[0]);
    } catch { /* no history: pick by hand */ }
  }

  const go = (h_, vs) => {
    const q = new URLSearchParams();
    if (h_ != null) q.set("hero", h_);
    if (vs.length) q.set("vs", vs.join(","));
    location.hash = `#/plan?${q}`;
  };

  const picker = heroSelect(meta, playable, hero, enemies, go);
  const results = h("div", { class: "plan-results" });
  const head = hero != null
    ? heroBanner(meta, hero, {
      title: h("h1", {}, "Plan a game"),
      after: h("p", { class: "lede", style: { marginTop: "0.6rem" } },
        `${heroName(meta, hero)} against ${enemies.length ? enemies.map((e) => heroName(meta, e)).join(", ") : "… pick the enemy team below"}.`),
    })
    : h("header", { class: "banner" }, h("div", { class: "banner-grid" }, h("span"),
      h("div", {}, h("h1", {}, "Plan a game"), h("p", { class: "lede" }, "Pick your hero and the enemy team during hero select or the loading screen."))));

  view.replaceChildren(head, h("div", { class: "plan-wrap" }, picker, results));
  if (hero == null) return null;

  results.append(h("p", { class: "loading" }, "Looking up games against this lineup…"));
  const q = new URLSearchParams({ hero, vs: enemies.join(",") });
  const [plan, patterns] = await Promise.all([
    api(`/api/plan?${q}`),
    me.account_id != null ? api(`/api/players/${me.account_id}/patterns?hero_id=${hero}&limit=15`).catch(() => null) : null,
  ]);
  results.replaceChildren(...planView(meta, plan, patterns, enemies));
  return null;
}

// ------------------------------------------------------------------ hero select (draft board)
// Laid out like the game's hero select: your card, then the enemy team as tall hero cards,
// and the roster underneath to pick from.
function heroSelect(meta, playable, hero, enemies, go) {
  let mode = hero == null ? "you" : "enemy";
  let filter = "";
  const ids = [...playable].sort((a, b) => heroName(meta, a).localeCompare(heroName(meta, b)));
  const row = h("div", { class: "draft-row" });
  const roster = h("div", { class: "roster" });
  const hint = h("p", { class: "small muted draft-hint" });
  const modes = h("div", { class: "segmented", role: "group", "aria-label": "What you're picking" });
  const search = h("input", { type: "search", placeholder: "Find a hero", "aria-label": "Find a hero", oninput: (e) => { filter = e.target.value.trim().toLowerCase(); drawRoster(); } });

  const card = (id, { size = "", onClick = null, label, empty = "Pick" } = {}) => {
    if (id == null) {
      return h("button", { class: `hcard empty ${size}`, type: "button", "aria-label": label, onclick: onClick }, h("span", {}, empty));
    }
    const hero_ = meta.heroes[id] ?? {};
    return h("button", { class: `hcard ${size}`, type: "button", style: { "--hero": hero_.color ?? "#888" }, onclick: onClick,
      "aria-label": label, "data-tip": label },
      h("img", { class: "art", src: hero_.card ?? "", alt: "" }),
      hero_.name_svg ? h("img", { class: "nm", src: hero_.name_svg, alt: hero_.name ?? "" }) : h("span", { class: "nm-text" }, hero_.name ?? ""));
  };

  const drawRow = () => {
    row.replaceChildren(
      h("div", { class: "draft-side you" },
        h("span", { class: "draft-label" }, "You"),
        card(hero, { size: "big", label: hero != null ? `${heroName(meta, hero)}: click to change` : "Pick your hero", empty: "Pick your hero",
          onClick: () => { mode = "you"; drawAll(); } })),
      h("div", { class: "draft-vs", "aria-hidden": "true" }, h("span", {}, "vs")),
      h("div", { class: "draft-side enemy" },
        h("span", { class: "draft-label" }, "Enemy team", enemies.length ? h("button", { class: "linklike", type: "button", onclick: () => go(hero, []) }, "clear") : null),
        h("div", { class: "draft-enemies" }, Array.from({ length: MAX_ENEMIES }, (_, i) => {
          const id = enemies[i] ?? null;
          return card(id, { label: id != null ? `${heroName(meta, id)}: click to remove` : "Pick an enemy",
            onClick: id != null ? () => go(hero, enemies.filter((_, j) => j !== i)) : () => { mode = "enemy"; drawAll(); } });
        }))));
  };
  const drawRoster = () => {
    roster.replaceChildren(...ids.filter((id) => !filter || heroName(meta, id).toLowerCase().includes(filter)).map((id) => {
      const taken = id === hero || enemies.includes(id);
      const hero_ = meta.heroes[id] ?? {};
      return h("button", {
        class: `pick${taken ? " taken" : ""}`, type: "button", disabled: taken || (mode === "enemy" && enemies.length >= MAX_ENEMIES),
        "data-tip": heroName(meta, id), "aria-label": heroName(meta, id), style: { "--hero": hero_.color ?? "#888" },
        onclick: () => (mode === "you" ? go(id, enemies) : go(hero, [...enemies, id])),
      }, h("img", { src: hero_.icon ?? "", alt: "", loading: "lazy" }));
    }));
  };
  const drawAll = () => {
    modes.replaceChildren(
      h("button", { type: "button", "aria-pressed": String(mode === "you"), onclick: () => { mode = "you"; drawAll(); } }, "Your hero"),
      h("button", { type: "button", "aria-pressed": String(mode === "enemy"), onclick: () => { mode = "enemy"; drawAll(); } }, "Enemy team"));
    hint.textContent = mode === "you" ? "Click your hero in the roster." :
      enemies.length >= MAX_ENEMIES ? "The enemy team is full. Click an enemy card to remove it." : "Click the enemy heroes. You can plan with only some of them.";
    drawRow();
    drawRoster();
  };
  drawAll();
  return h("section", { class: "window draft" },
    h("header", { class: "window-title" }, h("h2", {}, "Hero select")),
    h("div", { class: "window-body" }, row,
      h("div", { class: "roster-bar" }, modes, search, hint), roster));
}

// ------------------------------------------------------------------ results
const edgeText = (e) => `${e >= 0 ? "+" : "−"}${Math.abs(Math.round(e * 100))} pts`;
const edgeClass = (e) => (e >= 0.02 ? "up" : e <= -0.02 ? "down" : "flat");

function planView(meta, plan, patterns, enemies) {
  if (!plan.games) return [h("p", { class: "empty" }, "No games for this hero in the data yet.")];
  const out = [];
  const best = plan.styles[0];

  // Against this team: hero win rate vs each enemy
  if (enemies.length) {
    out.push(h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h2", {}, "Against this team"),
        h("small", {}, `${heroName(meta, plan.hero_id)} wins ${pct(plan.win_rate)} of all its games here`)),
      h("div", { class: "window-body vs-row" }, enemies.map((e) => {
        const v = plan.vs_enemy.find((x) => x.enemy === e);
        const d = v ? v.win_rate - plan.win_rate : 0;
        return h("div", { class: "vs-hero", "data-tip": v ? `${v.games} games against ${heroName(meta, e)}` : "No games against this hero" },
          h("img", { src: meta.heroes[e]?.icon ?? "", alt: "" }),
          h("span", { class: "nm" }, heroName(meta, e)),
          h("b", {}, v ? pct(v.win_rate) : "–"),
          v && v.games >= 30 ? h("span", { class: `edge ${edgeClass(d)}` }, edgeText(d)) : h("span", { class: "edge flat" }, v ? "few games" : ""),
          v?.lane_games >= 5 ? h("span", { class: "lane small", "data-tip": `${heroName(meta, plan.hero_id)} had more souls than its lane opponents at 10:00 in ${pct(v.lane_won)} of ${v.lane_games} lanes against ${heroName(meta, e)} (${pct(plan.lane_overall?.lane_won)} in all lanes)` },
            `lane won ${pct(v.lane_won_adj)}`) : null);
      }))));
  }

  // Playstyle
  if (best) {
    const core = best.core ?? {};
    const phase = (label, items) => items?.length ? h("div", { class: "phase" }, h("span", { class: "k" }, label),
      h("span", { class: "icons" }, items.slice(0, 6).map((it) => itemIcon(meta, it.item_id, `${meta.items[it.item_id]?.name ?? ""}: ${pct(it.rate)} of this style's games${it.median_s != null ? `, median ${clock(it.median_s)}` : ""}`)))) : null;
    out.push(h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h2", {}, "Play this style"),
        h("small", {}, enemies.length ? "Ranked by how it did against these heroes" : "Pick enemies to rank styles against them")),
      h("div", { class: "window-body" },
        h("div", { class: "style-pick" },
          h("div", {},
            h("h3", { class: "style-name" }, h("a", { href: `#/heroes/${plan.hero_id}?tab=styles` }, best.style)),
            h("p", { class: "small", style: { color: "var(--bone-2)", margin: "0.3rem 0 0.8rem" } },
              `${pct(best.games / plan.games)} of games, ${pct(best.win_rate)} won overall `, rateRange(best.win_rate_ci, best.games),
              enemies.length ? `, ${edgeText(best.edge)} against this team` : "",
              best.ability_focus?.name ? `. Most ability points into ${best.ability_focus.name}.` : ".")),
          plan.styles.length > 1 ? h("ul", { class: "alt-styles" }, plan.styles.slice(1).map((s) =>
            h("li", {}, h("span", {}, s.style), h("span", { class: `edge ${edgeClass(s.edge)}` }, enemies.length ? edgeText(s.edge) : pct(s.win_rate))))) : null),
        phase("Early", core.early), phase("Mid", core.mid), phase("Late", core.late))));
  }

  // Builds
  if (plan.builds.length) {
    out.push(h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h2", {}, "In-game builds"), h("small", {}, "Published builds players of this hero picked")),
      h("ul", { class: "window-body build-list" }, plan.builds.map((b) =>
        h("li", {}, h("a", { href: `#/builds/${b.hero_build_id}` }, b.name),
          h("span", { class: "muted small" }, `${b.games} games, ${pct(b.win_rate)} won `, rateRange(b.win_rate_ci, b.games)),
          enemies.length ? h("span", { class: `edge ${edgeClass(b.edge)}` }, edgeText(b.edge)) : null)))));
  }

  // Counter-items
  const skipped = new Map((patterns?.skipped_items ?? []).map((s) => [s.item_id, s]));
  if (enemies.length) {
    out.push(h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h2", {}, "Buy against them"),
        h("small", {}, "Bought more often when these heroes are on the other team")),
      h("div", { class: "window-body" },
        plan.counters.length ? h("div", { class: "shop-row" }, plan.counters.map((c) => {
          const vs = c.against.map((a) => `${heroName(meta, a.enemy)}: ${pct(a.rate_with)} buy it vs ${pct(a.rate_without)} without`).join("\n");
          const s = skipped.get(c.item_id);
          return shopCard(meta, {
            item_id: c.item_id,
            caption: `vs ${c.against.map((a) => heroName(meta, a.enemy)).join(", ")}`,
            tip: vs + (s ? `\nYou skipped it in ${s.games} of your last ${s.of} games on this hero` : ""),
            note: s ? "you skip it" : null,
          });
        })) : h("p", { class: "muted small" }, "No item stands out against these heroes."))));
  }

  // Game-plan numbers
  if (best?.plan) {
    const you = plan.you ?? { games: 0 };
    out.push(h("section", { class: "window" },
      h("header", { class: "window-title" }, h("h2", {}, "Numbers to aim for"),
        h("small", {}, `Median of ${best.style} games${you.games ? `, next to your ${you.games} games on this hero` : ""}`)),
      h("div", { class: "window-body" }, h("table", { class: "targets" },
        h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, best.style), you.games ? h("th", {}, "You usually") : null)),
        h("tbody", {}, TARGETS.filter(([k]) => best.plan[k] != null).map(([k, label, unit, lowerBetter]) => {
          const t = best.plan[k], y = you[k];
          let cls = "";
          if (y != null && lowerBetter != null) {
            const worse = lowerBetter ? y > t * 1.1 : y < t * 0.9;
            cls = worse ? "behind" : "";
          }
          return h("tr", {}, h("td", {}, label), h("td", {}, h("b", {}, fmtValue(t, unit))),
            you.games ? h("td", { class: cls }, y != null ? fmtValue(y, unit) : "–") : null);
        }))))));
  }

  // Reminders from your games
  const reminders = [];
  for (const c of plan.counters) {
    const s = skipped.get(c.item_id);
    if (s) reminders.push(`You skipped ${s.name} in ${s.games} of ${s.of} games on this hero, and players buy it more against ${c.against.map((a) => heroName(meta, a.enemy)).join(" and ")}.`);
  }
  const issue = (patterns?.recurring_distinct ?? patterns?.recurring ?? [])[0];
  if (issue) reminders.push(`${issue.label}: below top players in ${issue.flagged} of your last ${issue.games} games on this hero (you ${fmtValue(issue.typical_value, issue.unit)}, top players ${fmtValue(issue.benchmark, issue.unit)}).`);
  const d = patterns?.deaths;
  if (d?.alone_share >= 0.35) reminders.push(`${pct(d.alone_share)} of your deaths on this hero happen with no teammate nearby. Group up before going into the enemy half.`);
  if (patterns?.spirit_damage_no_resist_games) reminders.push(`In ${patterns.spirit_damage_no_resist_games} of your games on this hero most damage you took was spirit and you bought no spirit resist.`);
  if (reminders.length) {
    out.push(h("section", { class: "paper lined", style: { "--tilt": "-0.4deg", marginTop: "0.8rem" } },
      h("h2", { style: { fontSize: "1.15rem", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: "0.6rem" } }, "From your games"),
      h("ul", { class: "habit-list", style: { margin: 0 } }, reminders.map((r) => h("li", {}, r)))));
  }

  out.push(h("p", { class: "small muted", style: { marginTop: "0.4rem" } },
    "Win rates describe these games; they don't prove cause. Results against a single hero are pulled toward the style's overall rate, so small samples move little."));
  return out;
}

