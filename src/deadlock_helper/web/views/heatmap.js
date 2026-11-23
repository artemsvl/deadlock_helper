// Map: where you spend each phase of the game and where you die, on the game minimap, next to
// players one rank tier above the players you're matched with.
import { api, cssVar, h, heroName, segmented } from "../ui.js";

const PHASES = [["early", "0–10 min"], ["mid", "10–20 min"], ["late", "20+ min"]];
const HEAT = [255, 158, 61];   // single-hue sequential ramp: transparent -> warm amber
const DEATH = "#ff4fa3";

let minimapImg = null;
const loadMinimap = () => (minimapImg ??= new Promise((resolve) => {
  const img = new Image();
  img.onload = () => resolve(img);
  img.onerror = () => resolve(null);
  img.src = "/assets/minimap.png";
}));

export async function renderHeatmap(slot, meta, account, heroFilter, params) {
  let phase = PHASES.some(([k]) => k === params?.get("phase")) ? params.get("phase") : "early";
  const body = h("div", {});
  const control = segmented(PHASES, phase, (v) => {
    phase = v;
    for (const b of control.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.textContent === PHASES.find(([k]) => k === v)[1]));
    load();
  }, "Game phase");
  slot.replaceChildren(
    h("p", { class: "lede", style: { marginBottom: "1rem" } },
      `Where ${heroFilter ? `you play ${heroName(meta, heroFilter)}` : "you spend your games"}, by phase of the game: brighter means more time there (alive). Pink marks are deaths.`),
    h("div", { class: "filters", style: { marginBottom: "1rem" } }, control), body);

  async function load() {
    body.replaceChildren(h("p", { class: "loading" }, "Reading positions…"));
    const q = new URLSearchParams({ phase });
    if (heroFilter) q.set("hero_id", heroFilter);
    if (account != null) q.set("account", account);
    try {
      const [d, img] = await Promise.all([api(`/api/heatmap?${q}`), loadMinimap()]);
      const names = Object.fromEntries((meta.ranks ?? []).map((r) => [r.tier, r.name]));
      const them = d.them_label?.tier != null ? `${names[d.them_label.tier]} players ${d.them_label.scope}` : d.them_label ? `${d.them_label.scope}` : null;
      body.replaceChildren(h("div", { class: "heat-pair" },
        mapCard("You", d.you, d.radius, img),
        d.them ? mapCard(them ?? "Benchmark", d.them, d.radius, img) : h("p", { class: "muted" }, "No benchmark games for this hero yet.")),
        h("div", { class: "legend progress-legend", style: { marginTop: "0.9rem" } },
          h("span", {}, h("i", { class: "heat-ramp" }), "share of time alive in that phase"),
          h("span", {}, h("i", { class: "lg-dot", style: { borderColor: DEATH, background: DEATH } }), "death")));
    } catch (err) {
      body.replaceChildren(h("p", { class: "error" }, `Couldn't load the map: ${err.message}`));
    }
  }
  load();
}

function mapCard(title, d, radius, img) {
  const canvas = h("canvas", { role: "img", "aria-label": `${title}: heatmap of positions and deaths` });
  const card = h("section", { class: "window heat-card" },
    h("header", { class: "window-title" }, h("h3", {}, title),
      h("small", {}, d.games ? `${d.games} games, ${d.deaths_per_game.toFixed(1)} deaths per game in this phase` : "no games")),
    h("div", { class: "window-body" }, h("div", { class: "heat-stage" }, canvas)));
  requestAnimationFrame(() => draw(canvas, d, radius, img));
  return card;
}

function draw(canvas, d, radius, img) {
  const dpr = window.devicePixelRatio || 1;
  const size = Math.round(canvas.clientWidth * dpr) || 480;
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (img) {
    // the minimap is a black silhouette: tint the streets like the replay does
    const layer = document.createElement("canvas");
    layer.width = layer.height = size;
    const l = layer.getContext("2d");
    l.drawImage(img, 0, 0, size, size);
    l.globalCompositeOperation = "source-in";
    l.fillStyle = cssVar("--street") || "#3a3733";
    l.fillRect(0, 0, size, size);
    ctx.drawImage(layer, 0, 0);
  }
  const bins = d.bins || 56;
  const cell = size / bins;
  const max = Math.max(...d.cells.map((c) => c[2]), 1e-9);
  ctx.globalCompositeOperation = "lighter";
  for (const [ix, iy, share] of d.cells) {
    const a = Math.min(1, Math.sqrt(share / max)) * 0.85;
    ctx.fillStyle = `rgba(${HEAT[0]},${HEAT[1]},${HEAT[2]},${a})`;
    ctx.fillRect(ix * cell, iy * cell, cell + 0.5, cell + 0.5);
  }
  ctx.globalCompositeOperation = "source-over";
  const toPx = (x, y) => [((x + radius) / (2 * radius)) * size, ((radius - y) / (2 * radius)) * size];
  ctx.strokeStyle = DEATH;
  ctx.lineWidth = 2 * dpr;
  const r = 4 * dpr;
  for (const [x, y] of d.deaths) {
    const [px, py] = toPx(x, y);
    ctx.beginPath();
    ctx.moveTo(px - r, py - r); ctx.lineTo(px + r, py + r);
    ctx.moveTo(px + r, py - r); ctx.lineTo(px - r, py + r);
    ctx.stroke();
  }
}
