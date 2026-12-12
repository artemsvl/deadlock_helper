// Map: where you spend each phase of the game and where you die, on the game minimap, next to
// players one rank tier above the players you're matched with (on the heroes you play). Your base
// is always at the bottom. Plain-language takeaways come first, then the maps.
import { api, cssVar, h, heroName, segmented } from "../ui.js";

const PHASES = [["early", "0–10 min"], ["mid", "10–20 min"], ["late", "20+ min"]];
const HEAT = [255, 158, 61];   // single-hue sequential ramp: transparent -> warm amber
const DEATH = "#ff4fa3";
const LESS = [96, 156, 255];   // diverging map: where they spend more time than you
const VIEWS = [["pair", "You and them"], ["diff", "Where you differ"]];

let minimapImg = null;
const loadMinimap = () => (minimapImg ??= new Promise((resolve) => {
  const img = new Image();
  img.onload = () => resolve(img);
  img.onerror = () => resolve(null);
  img.src = "/assets/minimap.png";
}));

export async function renderHeatmap(slot, meta, account, heroFilter, params) {
  let phase = PHASES.some(([k]) => k === params?.get("phase")) ? params.get("phase") : "early";
  let view = "pair";
  let last = null;
  const body = h("div", {});
  const control = segmented(PHASES, phase, (v) => {
    phase = v;
    for (const b of control.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.textContent === PHASES.find(([k]) => k === v)[1]));
    load();
  }, "Game phase");
  const viewControl = segmented(VIEWS, view, (v) => {
    view = v;
    for (const b of viewControl.querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.textContent === VIEWS.find(([k]) => k === v)[1]));
    if (last) show(...last);
  }, "Map view");
  slot.replaceChildren(
    h("p", { class: "lede", style: { marginBottom: "1rem" } },
      `Where ${heroFilter ? `you play ${heroName(meta, heroFilter)}` : "you spend your games"}, by phase of the game, with your base at the bottom.`),
    h("div", { class: "filters", style: { marginBottom: "1rem" } }, control, viewControl), body);

  async function load() {
    body.replaceChildren(h("p", { class: "loading" }, "Reading positions…"));
    const q = new URLSearchParams({ phase });
    if (heroFilter) q.set("hero_id", heroFilter);
    if (account != null) q.set("account", account);
    try {
      const [d, img] = await Promise.all([api(`/api/heatmap?${q}`), loadMinimap()]);
      last = [d, img];
      show(d, img);
    } catch (err) {
      body.replaceChildren(h("p", { class: "error" }, `Couldn't load the map: ${err.message}`));
    }
  }

  function show(d, img) {
    const names = Object.fromEntries((meta.ranks ?? []).map((r) => [r.tier, r.name]));
    const them = d.them_label?.tier != null ? `${names[d.them_label.tier]} players ${d.them_label.scope}` : d.them_label ? `${d.them_label.scope}` : null;
    const phaseLabel = PHASES.find(([k]) => k === phase)[1];
    const maps = !d.them ? [mapCard("You", d.you, d.radius, img), h("p", { class: "muted" }, "No benchmark games for this hero yet.")]
      : view === "diff" ? [diffCard(d, them ?? "them", img)]
      : [mapCard("You", d.you, d.radius, img), mapCard(them ?? "Benchmark", d.them, d.radius, img)];
    const legend = view === "diff" && d.them
      ? [h("span", {}, h("i", { class: "lg-swatch", style: { background: `rgb(${HEAT})` } }), "you spend more time there"),
         h("span", {}, h("i", { class: "lg-swatch", style: { background: `rgb(${LESS})` } }), "they spend more time there")]
      : [h("span", {}, h("i", { class: "heat-ramp" }), "share of time alive in that phase"),
         h("span", {}, h("i", { class: "lg-dot", style: { borderColor: DEATH, background: DEATH } }), "death")];
    body.replaceChildren(
      d.them ? takeaways(d, them ?? "them", phaseLabel) : null,
      h("div", { class: view === "diff" && d.them ? "heat-single" : "heat-pair" }, maps),
      h("div", { class: "legend progress-legend", style: { marginTop: "0.9rem" } }, legend));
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

function base(canvas, img) {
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
  return { ctx, size, dpr };
}

function draw(canvas, d, radius, img) {
  const { ctx, size, dpr } = base(canvas, img);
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

// The few differences worth reading: time in a zone (3+ points apart) and deaths in a zone (0.2+ per game apart).
function takeaways(d, them, phaseLabel) {
  const labels = d.zone_labels ?? {};
  const pts = (x) => `${Math.round(x * 100)}%`;
  const per = (x) => x.toFixed(1);
  const items = [];
  for (const z of Object.keys(labels)) {
    const a = d.you.zones?.[z] ?? 0, b = d.them.zones?.[z] ?? 0;
    if (Math.abs(a - b) >= 0.03) {
      const where = z === "dead" ? "dead" : `in ${labels[z]}`;
      items.push({ size: Math.abs(a - b) / 0.03, worse: z === "dead" ? a > b : null,
        text: [h("b", {}, `${pts(a)} of the phase ${where}`), ` — ${them}: ${pts(b)}.`] });
    }
  }
  for (const z of Object.keys(labels)) {
    if (z === "dead") continue;
    const a = d.you.death_zones?.[z] ?? 0, b = d.them.death_zones?.[z] ?? 0;
    if (a - b >= 0.2) {
      items.push({ size: (a - b) / 0.2, worse: true,
        text: [h("b", {}, `${per(a)} deaths per game in ${labels[z]}`), ` — ${them}: ${per(b)}.`] });
    }
  }
  items.sort((x, y) => y.size - x.size);
  const few = d.you.games < 10;
  return h("section", { class: "window", style: { marginBottom: "1rem" } },
    h("header", { class: "window-title" }, h("h2", {}, `What stands out, ${phaseLabel}`),
      h("small", {}, `Your ${d.you.games} games next to ${d.them.games} games of ${them}`)),
    h("div", { class: "window-body" },
      items.length
        ? h("ul", { class: "habit-list takeaways", style: { margin: 0 } }, items.slice(0, 4).map((it) =>
            h("li", { class: it.worse ? "bad" : "" }, "You: ", ...it.text)))
        : h("p", { class: "muted", style: { margin: 0 } }, "Your time and deaths split over the map about like theirs in this phase."),
      few ? h("p", { class: "small muted", style: { marginTop: "0.5rem", marginBottom: 0 } }, "Fewer than 10 of your games: treat these as hints.") : null));
}

function diffCard(d, them, img) {
  const canvas = h("canvas", { role: "img", "aria-label": `Where you spend more or less time than ${them}` });
  const card = h("section", { class: "window heat-card" },
    h("header", { class: "window-title" }, h("h3", {}, "Where you differ"),
      h("small", {}, `You (${d.you.games} games) against ${them} (${d.them.games} games)`)),
    h("div", { class: "window-body" }, h("div", { class: "heat-stage" }, canvas)));
  requestAnimationFrame(() => drawDiff(canvas, d, img));
  return card;
}

function drawDiff(canvas, d, img) {
  const { ctx, size } = base(canvas, img);
  const bins = d.you.bins || d.them.bins || 56;
  const cell = size / bins;
  const diff = new Map();
  for (const [ix, iy, s] of d.you.cells) diff.set(`${ix},${iy}`, s);
  for (const [ix, iy, s] of d.them.cells) diff.set(`${ix},${iy}`, (diff.get(`${ix},${iy}`) ?? 0) - s);
  const max = Math.max(...[...diff.values()].map(Math.abs), 1e-9);
  for (const [k, v] of diff) {
    const [ix, iy] = k.split(",").map(Number);
    const a = Math.min(1, Math.sqrt(Math.abs(v) / max)) * 0.9;
    if (a < 0.12) continue;
    const c = v > 0 ? HEAT : LESS;
    ctx.fillStyle = `rgba(${c[0]},${c[1]},${c[2]},${a})`;
    ctx.fillRect(ix * cell, iy * cell, cell + 0.5, cell + 0.5);
  }
}
