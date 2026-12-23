// Ranked hero North Star: compares your laning (0–9:00) and full-game numbers
// against Ranked players on your hero(es) at a selectable target tier (default: rank + 1 or Ritualist).
import { api, h, ordinal, souls } from "../ui.js";

const TIER_KEY = "dh_northstar_tier";

export function savedNorthStarTier() {
  try {
    const v = localStorage.getItem(TIER_KEY);
    const n = v ? Number(v) : null;
    return n && n >= 1 && n <= 11 ? n : null;
  } catch {
    return null;
  }
}

function saveNorthStarTier(tier) {
  try {
    if (tier == null) localStorage.removeItem(TIER_KEY);
    else localStorage.setItem(TIER_KEY, String(tier));
  } catch { /* ignore storage errors */ }
}

function fmt(v, unit) {
  if (v == null) return "–";
  if (unit === "souls") return souls(v);
  if (unit === "rate") return Math.abs(v) >= 10 ? String(Math.round(v)) : v.toFixed(1);
  return Math.round(v).toLocaleString();
}

function fmtDelta(item) {
  if (item.target == null || item.you == null) return "–";
  if (item.unit === "rate") {
    const d = item.diff;
    return d > 0.05 ? `+${d.toFixed(1)}` : d < -0.05 ? `−${Math.abs(d).toFixed(1)}` : "0";
  }
  const p = Math.round(item.rel * 100);
  return p > 0 ? `+${p}%` : p < 0 ? `−${Math.abs(p)}%` : "0%";
}

function metricRow(m, showPct) {
  const maxVal = Math.max(m.you ?? 0, m.target ?? 0, m.p75 ?? 0, 1) * 1.1;
  const youPos = Math.min(100, Math.max(0, ((m.you ?? 0) / maxVal) * 100));
  const tgtPos = Math.min(100, Math.max(0, ((m.target ?? 0) / maxVal) * 100));
  const loPos = m.p25 != null ? Math.min(100, Math.max(0, (m.p25 / maxVal) * 100)) : null;
  const hiPos = m.p75 != null ? Math.min(100, Math.max(0, (m.p75 / maxVal) * 100)) : null;
  const cls = m.status === "below" ? "behind" : m.status === "above" ? "ahead" : "";
  const tip = m.p25 != null
    ? `You: ${fmt(m.you, m.unit)} · Ranked middle half (p25–p75): ${fmt(m.p25, m.unit)}–${fmt(m.p75, m.unit)} · Median: ${fmt(m.target, m.unit)}${m.pct != null ? ` (${ordinal(Math.round(m.pct))} percentile)` : ""}`
    : `You: ${fmt(m.you, m.unit)} · Ranked avg: ${fmt(m.target, m.unit)}${m.std ? ` (±${fmt(m.std, m.unit)})` : ""}`;

  return h("div", { class: "ns-row", "data-tip": tip },
    h("span", { class: "ns-lbl" }, m.label),
    h("span", { class: `ns-you ${cls}` }, fmt(m.you, m.unit)),
    h("span", { class: "ns-tgt muted" }, fmt(m.target, m.unit)),
    h("div", { class: "ns-track" },
      loPos != null && hiPos != null
        ? h("span", { class: "ns-band", style: { left: `${loPos}%`, width: `${Math.max(hiPos - loPos, 1)}%` } })
        : null,
      h("span", { class: "ns-mark", style: { left: `${tgtPos}%` } }),
      h("span", { class: `ns-dot ${cls}`, style: { left: `${youPos}%` } })),
    h("span", { class: `ns-delta ${cls}` },
      showPct && m.pct != null ? ordinal(Math.round(m.pct)) : fmtDelta(m)));
}

function renderCard(slot, d, onTierChange) {
  if (!d || !d.games) {
    slot.replaceChildren();
    return;
  }
  const select = h("select", {
    class: "ns-select",
    "aria-label": "Target rank tier",
    onchange: (e) => {
      const t = Number(e.target.value);
      saveNorthStarTier(t);
      onTierChange(t);
    },
  }, (d.tiers ?? []).map((t) =>
    h("option", { value: String(t.tier), selected: t.tier === d.tier },
      t.tier === d.default_tier
        ? `${t.name} (${d.player_tier ? "your rank +1" : "default"})`
        : t.name)));

  const body = [];
  if (!d.available) {
    body.push(h("p", { class: "muted", style: { margin: 0 } },
      "Ranked hero benchmarks from deadlock-api.com aren't reachable right now. Try switching tier or reloading in a moment."));
  } else {
    const targetTag = (d.heroes?.length ?? 0) === 1 ? `${d.tier_name} ${d.scope}` : `${d.tier_name} (${d.heroes?.length ?? 0} heroes, weighted)`;
    if (d.weakest?.length) {
      body.push(h("div", { class: "ns-weak" },
        h("span", { class: "ns-weak-lbl" }, `Weakest vs. ${targetTag}:`),
        ...d.weakest.map((w) => h("span", { class: "ns-chip" },
          h("b", {}, w.label),
          ` ${fmt(w.you, w.unit)} vs ${fmt(w.target, w.unit)}`,
          w.pct != null ? h("small", {}, ` (${ordinal(Math.round(w.pct))} pct)`) : h("small", {}, ` (${fmtDelta(w)})`)))));
    } else {
      body.push(h("div", { class: "ns-weak good" },
        h("span", { class: "ns-weak-lbl" }, `On or ahead of ${targetTag} across every tracked measure.`)));
    }

    const headRow = (tgtLabel, colLabel) => h("div", { class: "ns-row ns-head" },
      h("span", {}, "Measure"),
      h("span", { class: "num" }, "You"),
      h("span", { class: "num" }, tgtLabel),
      h("span", {}, ""),
      h("span", { class: "num" }, colLabel));

    body.push(h("div", { class: "ns-grid" },
      d.laning?.length ? h("div", { class: "ns-panel" },
        h("div", { class: "dm-head" },
          h("h3", {}, "Laning (0–9:00)"),
          h("small", { class: "muted" }, `${d.tier_name} ranked avg`)),
        headRow("Target", "Δ"),
        h("div", { class: "ns-list" }, d.laning.map((m) => metricRow(m, false)))) : null,
      d.full_game?.length ? h("div", { class: "ns-panel" },
        h("div", { class: "dm-head" },
          h("h3", {}, "Full game"),
          h("small", { class: "muted" }, `${d.tier_name} ranked median (p25–p75)`)),
        headRow("Median", "Pct"),
        h("div", { class: "ns-list" }, d.full_game.map((m) => metricRow(m, true)))) : null));

    const sampleNote = d.samples ? `${d.samples.toLocaleString()} Ranked ${d.tier_name} games` : `Ranked ${d.tier_name} games`;
    body.push(h("p", { class: "small muted", style: { marginTop: "0.85rem" } },
      `Target: ${d.scope} at ${d.tier_name} (${sampleNote} on deadlock-api.com, cached 24 h). `,
      "Dot = you; vertical tick = ranked target; grey band = middle half (p25–p75). ",
      "Note: 0–9:00 damage taken isn't published by the ranked curve endpoint — full-game damage taken/min is shown on the right."));
  }

  slot.replaceChildren(h("section", { class: "window northstar" },
    h("header", { class: "window-title" },
      h("h2", {}, "North star: vs. Ranked players on your hero"),
      h("div", { class: "ns-controls" },
        h("small", {}, d.games === 1 ? "this game · target tier" : `${d.games} games · target tier`),
        select)),
    h("div", { class: "window-body" }, ...body)));
}

export function mountNorthStar(slot, urlForTier) {
  let reqId = 0;
  const load = (tier) => {
    const id = ++reqId;
    const url = urlForTier(tier);
    slot.classList.add("ns-loading");
    return api(url)
      .then((d) => {
        if (id !== reqId) return;
        slot.classList.remove("ns-loading");
        renderCard(slot, d, (nextTier) => load(nextTier));
      })
      .catch(() => {
        if (id !== reqId) return;
        slot.classList.remove("ns-loading");
      });
  };
  return load(savedNorthStarTier());
}
