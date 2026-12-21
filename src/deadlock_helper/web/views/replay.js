// Match replay: minimap with every player's position per second, inventories, zone timeline.
import { api, clock, cssVar, dateTime, getMeta, h, heroIcon, heroName, itemIcon, souls, swatch, TEAM_NAMES, TEAM_PORTRAITS, ZONE_VARS } from "../ui.js";

const SPEEDS = [1, 4, 16, 32];
const TRAIL_S = 14;
const TELEPORT = 2500; // world units in one second: don't draw a trail line across it
const SLOT_ORDER = { weapon: 0, vitality: 1, spirit: 2 };
const ROW_H = 18;
const ROW_GAP = 6;
const TEAM_GAP = 10;

const PLAY_ICON = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.5v11l9-5.5z"/></svg>';
const PAUSE_ICON = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 2.5h3v11h-3zM9.5 2.5h3v11h-3z"/></svg>';

const loadImage = (src) => new Promise((resolve) => {
  const img = new Image(); // no crossOrigin: remote hero art may lack CORS; we never read pixels back
  img.onload = () => resolve(img);
  img.onerror = () => resolve(null);
  img.src = src;
});

export async function renderReplay(view, matchId, params = new URLSearchParams()) {
  const [meta, data] = await Promise.all([getMeta(), api(`/api/matches/${matchId}`)]);
  const R = meta.map.radius;
  const dur = data.match.duration_s;
  const players = data.players;
  // open at ?t=<seconds>, or 1:30 (everyone has reached their lane) by default
  const startT = Math.min(dur, Math.max(0, Number(params.get("t") ?? 90) || 0));
  const colors = {
    team: [cssVar("--amber"), cssVar("--sapphire")],
    zones: data.zones.map((z) => cssVar(ZONE_VARS[z])),
    street: cssVar("--street"),
    brass: cssVar("--stamp"),
    bg: cssVar("--soot"),
    ink: cssVar("--bone"),
  };
  const initialSlot = params.get("slot") ? Number(params.get("slot")) : null;
  const state = { t: startT, playing: false, speed: 16, selected: null, lastSecond: -1 };

  // ---------------------------------------------------------------- per-player lookups
  const kills = {}, deaths = {};
  for (const [t, victim, killer] of data.deaths) {
    (deaths[victim] ??= []).push(t);
    (kills[killer] ??= []).push(t);
  }
  const countUpTo = (arr, t) => (arr ? arr.filter((x) => x <= t).length : 0);
  const soulsAt = (slot, t) => {
    const pts = [[0, 0], ...(data.souls[slot] ?? [])];
    for (let i = 1; i < pts.length; i++) {
      if (t <= pts[i][0]) {
        const [t0, v0] = pts[i - 1], [t1, v1] = pts[i];
        return v0 + ((v1 - v0) * (t - t0)) / Math.max(t1 - t0, 1);
      }
    }
    return pts[pts.length - 1][1];
  };
  const ownedAt = (slot, t) => (data.items[slot] ?? [])
    .filter(([, bought, sold]) => bought <= t && (sold == null || sold > t))
    .sort((a, b) => (SLOT_ORDER[meta.items[a[0]]?.slot] ?? 3) - (SLOT_ORDER[meta.items[b[0]]?.slot] ?? 3) || a[1] - b[1]);
  const zoneAt = (slot, sec) => {
    const P = data.positions[slot];
    return P ? P.zone[Math.min(sec, P.zone.length - 1)] : 0;
  };

  // ---------------------------------------------------------------- layout
  const m = data.match;
  const head = h("div", { class: "page-head" },
    h("div", {},
      h("a", { class: "back", href: "javascript:history.back()" }, "Back"),
      h("h1", {}, `Match ${m.match_id}`)),
    h("dl", { class: "stats", style: { flex: "1 1 32rem", marginTop: 0 } },
      h("div", {}, h("dt", {}, "Played"), h("dd", {}, dateTime(m.start_time))),
      h("div", {}, h("dt", {}, "Length"), h("dd", {}, clock(dur))),
      h("div", {}, h("dt", {}, "Winner"), h("dd", { style: { color: colors.team[m.winning_team] } }, TEAM_NAMES[m.winning_team])),
      h("div", {}, h("dt", {}, "Leaderboard players"), h("dd", {}, `${m.n_leaderboard_players} of 12`))),
  );

  const canvas = h("canvas", { role: "img", "aria-label": "Minimap with player positions" });
  const stage = h("div", { class: "stage" }, canvas);
  const playBtn = h("button", { class: "play", type: "button", "aria-label": "Play" });
  playBtn.innerHTML = PLAY_ICON;
  const clockEl = h("div", { class: "clock", "aria-live": "off" });
  const scrub = h("input", { class: "scrub", type: "range", min: 0, max: dur, step: 1, value: 0, "aria-label": "Game time" });
  const speedGroup = h("div", { class: "segmented", role: "group", "aria-label": "Playback speed" });
  const speedBtns = SPEEDS.map((s) => {
    const b = h("button", { type: "button", "aria-pressed": String(s === state.speed), onclick: () => setSpeed(s) }, `${s}×`);
    speedGroup.append(b);
    return b;
  });
  const transport = h("div", { class: "transport" }, playBtn, clockEl, scrub, speedGroup);
  // map layers: camps (dimmed after someone farms them), mid-boss, power-ups, urn and rifts
  const LAYERS = [["structures", "Lanes & structures"], ["camps", "Camps"], ["midboss", "Mid-boss"], ["powerups", "Power-ups"], ["urn", "Urn & rifts"]];
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("replay-layers") ?? "{}"); } catch { /* private mode */ }
  state.layers = { structures: true, camps: true, midboss: true, powerups: true, urn: false, ...saved };
  const layerBar = h("div", { class: "layer-bar", role: "group", "aria-label": "Map layers" },
    h("span", { class: "small muted" }, "Show"),
    LAYERS.map(([key, label]) => {
      const b = h("button", { type: "button", class: "chip", "aria-pressed": String(state.layers[key]), onclick: () => {
        state.layers[key] = !state.layers[key];
        b.setAttribute("aria-pressed", String(state.layers[key]));
        try { localStorage.setItem("replay-layers", JSON.stringify(state.layers)); } catch { /* ignore */ }
        draw();
      } }, label);
      return b;
    }),
    h("span", { class: "small muted", "data-tip": "Camps appear at their first spawn (2:00 weak, 5:00 medium, 8:00 strong and Sinner's vaults). A ring in a team's colour: that team is fighting the camp. Dimmed: farmed in the last 90 s. Power-ups: shown from 5:00 and hidden once a hero steps on them (inferred from positions; respawn assumed at the next 5-minute mark). Urn carriers aren't recorded, so urn spawns, pads and rifts are locations only. Lanes: the yellow, blue and green lanes, drawn along their ziplines. Structures: Guardians, Walkers, Base Guardians, Shrines and the two Patrons (Hidden King for Amber, Archmother for Sapphire), ringed in their team's colour and crossed out once destroyed. Their positions were measured from 400 games, so they can be a little off." }, "ⓘ"));
  const keys = h("p", { class: "keys" }, "Space plays or pauses. Arrow keys step 5 seconds, with Shift 30. Click a player to follow them.");

  // players panel: compact rows; the selected player gets a detail card with their inventory
  const rows = {};
  const teamBlocks = [0, 1].map((team) => {
    const block = h("section", { class: `team-block team-${team}` },
      h("h2", {}, h("img", { class: "patron", src: TEAM_PORTRAITS[team], alt: "" }), TEAM_NAMES[team], h("span", { class: "result" }, m.winning_team === team ? "won" : "lost")));
    for (const p of players.filter((pp) => pp.team === team)) {
      const r = {
        zdot: h("span", { class: "zdot" }),
        souls: h("span", { class: "stat", "data-tip": "Souls (net worth) at this moment" }),
        inv: h("div", { class: "inv" }),
        invKey: "",
      };
      r.el = h("div", {
        class: "prow", role: "button", tabindex: 0, "aria-pressed": "false",
        onclick: () => select(p.player_slot),
        onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); select(p.player_slot); } },
      },
        heroIcon(meta, p.hero_id, { team }),
        h("div", { class: "name" }, r.zdot, heroName(meta, p.hero_id), (p.name ?? p.lb_name) ? h("small", { class: "pname" }, p.name ?? p.lb_name) : null),
        r.souls, r.inv);
      rows[p.player_slot] = r;
      block.append(r.el);
    }
    return block;
  });
  const detail = h("div", { class: "detail" });
  const panel = h("div", { class: "panel-col" }, detail, teamBlocks);

  // timeline
  const order = [...players].sort((a, b) => a.team - b.team);
  const tlHeight = order.length * (ROW_H + ROW_GAP) + TEAM_GAP;
  const tlCanvas = h("canvas", { height: tlHeight, "aria-hidden": "true" });
  const tlCursor = h("div", { class: "tl-cursor" });
  const tlWrap = h("div", { class: "tl-canvas-wrap", style: { height: `${tlHeight}px` } }, tlCanvas, tlCursor);
  const labels = h("div", { class: "tl-labels", style: { height: `${tlHeight}px`, gridTemplateRows: rowTemplate() } },
    order.map((p, i) => [
      i > 0 && p.team !== order[i - 1].team ? h("span") : null,
      h("div", {}, heroIcon(meta, p.hero_id, { team: p.team, small: true }), heroName(meta, p.hero_id)),
    ]));
  const fightBar = h("div", { class: "tl-fights", "aria-label": "Team fights" },
    (data.fights ?? []).map(([a, b, winner]) => h("span", {
      class: `tl-fight team-${winner ?? "x"}`,
      style: { left: `${(a / dur) * 100}%`, width: `${Math.max(0.4, ((b - a + 1) / dur) * 100)}%` },
      "data-tip": `Team fight ${clock(a)}–${clock(b)}${winner != null ? `, won by ${TEAM_NAMES[winner]}` : ", even"}`,
      onclick: () => setTime(Math.max(0, a - 5)),
    })));
  // events: kills (tick in the killer's team colour) and objectives (game portraits, ringed in
  // the colour of the team that took them)
  const killer = (k, victim) => players.find((pp) => pp.player_slot === k)?.team ?? (1 - (players.find((pp) => pp.player_slot === victim)?.team ?? 0));
  const killBar = h("div", { class: "tl-events", "aria-label": "Kills" },
    (data.deaths ?? []).map(([t, victim, k]) => {
      const vp = players.find((pp) => pp.player_slot === victim);
      return h("span", { class: `tl-kill team-${killer(k, victim)}`, style: { left: `${(t / dur) * 100}%` },
        "data-tip": `${clock(t)} ${vp ? heroName(meta, vp.hero_id) : "A hero"} died`, onclick: () => setTime(Math.max(0, t - 8)) });
    }));
  const OBJ = { guardian: ["tier_1_boss", "Guardian"], base_guardian: ["tier_1_boss", "Base Guardian"], walker: ["tier_2_boss", "Walker"],
    shrine: ["patron", "Shrine"], patron: ["patron", "Patron"], core: ["patron", "Patron"] };
  const objBar = h("div", { class: "tl-events objs", "aria-label": "Objectives" },
    (data.objectives ?? []).filter(([, , kind]) => OBJ[kind]).map(([t, owner, kind, lane]) => h("span", {
      class: `tl-obj team-${1 - owner}`, style: { left: `${(t / dur) * 100}%`,
        backgroundImage: `url("${kind === "patron" || kind === "core" ? TEAM_PORTRAITS[owner] : `/assets/ui/npcs__${OBJ[kind][0]}.png`}")` },
      "data-tip": `${clock(t)} ${TEAM_NAMES[1 - owner]} destroyed ${TEAM_NAMES[owner]}'s ${OBJ[kind][1]}${lane ? ` (${lane} lane)` : ""}`,
      onclick: () => setTime(Math.max(0, t - 20)) })),
    (data.midboss ?? []).map(([t, , claimed]) => h("span", {
      class: `tl-obj boss team-${claimed ?? "x"}`, style: { left: `${(t / dur) * 100}%`, backgroundImage: 'url("/assets/ui/npcs__tier_3_boss.png")' },
      "data-tip": `${clock(t)} Mid-boss${claimed != null ? `, Rejuvenator to ${TEAM_NAMES[claimed]}` : ""}`,
      onclick: () => setTime(Math.max(0, t - 20)) })));
  const axis = h("div", { class: "tl-axis" });
  for (let min = 0; min * 60 <= dur; min += 5) {
    axis.append(h("span", { style: { left: `${((min * 60) / dur) * 100}%` } }, `${min}`));
  }
  const timeline = h("section", { class: "timeline" },
    h("div", { class: "timeline-head" },
      h("h2", {}, "Where each player was"),
      h("div", { class: "legend" }, data.zones.map((z, i) => h("span", {}, swatch(colors.zones[i]), z)))),
    h("div", { class: "tl-grid" },
      h("span", { class: "tl-fight-label" }, "Objectives"), objBar,
      h("span", { class: "tl-fight-label" }, "Kills"), killBar,
      h("span", { class: "tl-fight-label" }, "Team fights"), fightBar, labels, h("div", {}, tlWrap, axis)),
    h("p", { class: "keys", style: { marginTop: "0.3rem" } }, "Game minute. Click or drag to jump to a moment."));

  const layout = h("div", { class: "replay" },
    h("div", { class: "stage-wrap" }, stage, transport, layerBar, keys), panel, timeline);
  view.replaceChildren(head, layout);

  function rowTemplate() {
    return order.map((p, i) => (i > 0 && p.team !== order[i - 1].team ? `${TEAM_GAP}px ${ROW_H + ROW_GAP}px` : `${ROW_H + ROW_GAP}px`)).join(" ");
  }

  // ---------------------------------------------------------------- assets
  const [mapImg, ...heroImgs] = await Promise.all([
    loadImage("/assets/minimap.png"),
    ...players.map((p) => loadImage(meta.heroes[p.hero_id]?.minimap ?? "")),
  ]);
  const heroImg = Object.fromEntries(players.map((p, i) => [p.player_slot, heroImgs[i]]));
  const mo = data.map_objects ?? { camps: [], powerups: [], urn_spawns: [], urn_pads: [], rifts: [], midboss: [0, 0] };
  const campIcons = Object.fromEntries(await Promise.all([...new Set(mo.camps.map((c) => c.icon).filter(Boolean))]
    .map(async (u) => [u, await loadImage(u)])));
  const bossImg = await loadImage("/assets/ui/npcs__tier_3_boss.png");
  const [guardImg, walkerImg, shrineImg, ...patronImgs] = await Promise.all(
    ["/assets/ui/npcs__tier_1_boss.png", "/assets/ui/npcs__tier_2_boss.png", "/assets/ui/npcs__patron.png", ...TEAM_PORTRAITS].map(loadImage));
  const structImg = { guardian: () => guardImg, base_guardian: () => guardImg, walker: () => walkerImg, shrine: () => shrineImg, patron: (team) => patronImgs[team] };
  const STRUCT_SIZE = { guardian: 18, base_guardian: 18, walker: 22, shrine: 16, patron: 30 };
  // when each structure fell: data.objectives rows are [t, owner team, kind, lane, objective id]
  const structures = (mo.structures ?? []).map((st) => ({ ...st,
    destroyed: (data.objectives ?? []).find(([, owner, , , id]) => owner === st.team && id === st.id)?.[0] ?? null }));
  // per camp: farming stretches [start, end, team]
  const farmed = mo.camps.map(() => []);
  for (const [ci, a, b, team] of data.camp_farming ?? []) farmed[ci]?.push([a, b, team]);
  const pickups = mo.powerups.map(() => []);
  for (const [i, spawn, at, team] of data.powerup_pickups ?? []) pickups[i]?.push([spawn, at, team]);
  const BOSS_RESPAWN = [420, 360, 300]; // after the 1st, 2nd, 3rd+ kill
  const bossKills = (data.midboss ?? []).map((m) => m[0]).sort((a, b) => a - b);
  const bossAlive = (t) => {
    let from = 0;
    for (let i = 0; i < bossKills.length; i++) {
      if (t < bossKills[i]) return t >= from;
      from = bossKills[i] + BOSS_RESPAWN[Math.min(i, BOSS_RESPAWN.length - 1)];
    }
    return t >= from;
  };

  // ---------------------------------------------------------------- drawing
  const ctx = canvas.getContext("2d");
  let size = 0;
  let mapLayer = null;
  let laneLayer = null;
  const toPx = (x, y) => [((x + R) / (2 * R)) * size, ((R - y) / (2 * R)) * size];

  function resize() {
    const dpr = window.devicePixelRatio || 1;
    size = Math.round(canvas.clientWidth * dpr);
    if (!size) return;
    canvas.width = canvas.height = size;
    mapLayer = document.createElement("canvas");
    mapLayer.width = mapLayer.height = size;
    const mctx = mapLayer.getContext("2d");
    if (mapImg) {
      mctx.drawImage(mapImg, 0, 0, size, size);
      mctx.globalCompositeOperation = "source-in"; // the minimap is a black silhouette: tint the streets
      mctx.fillStyle = colors.street;
      mctx.fillRect(0, 0, size, size);
    }
    // lanes: a thin line along each lane's zipline in the lane's colour, as the game's own minimap does
    laneLayer = null;
    if (mo.lanes?.length) {
      laneLayer = document.createElement("canvas");
      laneLayer.width = laneLayer.height = size;
      const x = laneLayer.getContext("2d");
      x.lineJoin = x.lineCap = "round";
      x.lineWidth = 2 * dpr;
      x.globalAlpha = 0.75;
      for (const lane of mo.lanes) {
        x.beginPath();
        lane.points.forEach(([px, py], i) => { const [a, b] = toPx(px, py); if (i) x.lineTo(a, b); else x.moveTo(a, b); });
        x.strokeStyle = lane.color;
        x.stroke();
      }
    }
    drawTimeline();
    draw();
  }

  function posAt(slot, t) {
    const P = data.positions[slot];
    if (!P) return null;
    const n = P.x.length;
    const i = Math.min(Math.floor(t), n - 1);
    const j = Math.min(i + 1, n - 1);
    if (P.zone[i] === 0) return null; // dead
    const f = t - i;
    const jump = Math.hypot(P.x[j] - P.x[i], P.y[j] - P.y[i]) > TELEPORT || P.zone[j] === 0;
    return jump ? [P.x[i], P.y[i]] : [P.x[i] + (P.x[j] - P.x[i]) * f, P.y[i] + (P.y[j] - P.y[i]) * f];
  }

  function drawObjects(t, dpr) {
    const L = state.layers;
    const mark = (x, y, r, stroke, fill = null, square = false) => {
      const [px, py] = toPx(x, y);
      ctx.beginPath();
      if (square) ctx.rect(px - r, py - r, 2 * r, 2 * r); else ctx.arc(px, py, r, 0, 2 * Math.PI);
      if (fill) { ctx.fillStyle = fill; ctx.fill(); }
      ctx.strokeStyle = stroke; ctx.lineWidth = 1.5 * dpr; ctx.stroke();
    };
    if (L.structures) {
      if (laneLayer) ctx.drawImage(laneLayer, 0, 0);
      for (const st of structures) {
        const [px, py] = toPx(st.xy[0], st.xy[1]);
        const s = STRUCT_SIZE[st.kind] * dpr;
        const down = st.destroyed != null && t >= st.destroyed;
        ctx.save();
        ctx.globalAlpha = down ? 0.35 : 1;
        ctx.beginPath(); ctx.arc(px, py, s / 2, 0, 2 * Math.PI); ctx.fillStyle = "#000000c0"; ctx.fill();
        ctx.clip();
        const img = structImg[st.kind](st.team);
        if (img) ctx.drawImage(img, px - s / 2, py - s / 2, s, s);
        ctx.restore();
        ctx.globalAlpha = down ? 0.5 : 1;
        mark(st.xy[0], st.xy[1], s / 2, colors.team[st.team]);
        if (down) {  // crossed out in the colour of the team that took it
          const r = s * 0.36;
          ctx.beginPath(); ctx.moveTo(px - r, py - r); ctx.lineTo(px + r, py + r); ctx.moveTo(px + r, py - r); ctx.lineTo(px - r, py + r);
          ctx.strokeStyle = colors.team[1 - st.team]; ctx.lineWidth = 2 * dpr; ctx.stroke();
        }
        ctx.globalAlpha = 1;
      }
    }
    if (L.camps) {
      const s = 17 * dpr;
      mo.camps.forEach((c, i) => {
        if (t < c.spawn_s) return;
        const active = farmed[i].find(([a, b]) => t >= a && t <= b + 2);
        const recent = !active && farmed[i].some(([, b]) => t > b && t - b <= 90);
        const [px, py] = toPx(c.xy[0], c.xy[1]);
        ctx.globalAlpha = recent ? 0.3 : 1;
        ctx.beginPath(); ctx.arc(px, py, s * 0.62, 0, 2 * Math.PI); ctx.fillStyle = "#000000b0"; ctx.fill();
        const img = campIcons[c.icon];
        if (img) ctx.drawImage(img, px - s / 2, py - s / 2, s, s);
        else { ctx.fillStyle = colors.street; ctx.fillRect(px - 3 * dpr, py - 3 * dpr, 6 * dpr, 6 * dpr); }
        ctx.globalAlpha = 1;
        if (active) mark(c.xy[0], c.xy[1], s * 0.65, colors.team[active[2]]);
      });
    }
    if (L.powerups) mo.powerups.forEach(([x, y], i) => {
      // spawns at 5:00, then at the next 5-minute mark after each pickup (pickups inferred from positions)
      const picks = pickups[i] ?? [];
      const last = picks.filter(([spawn]) => spawn <= t).at(-1);
      const nextSpawn = last ? 300 + (Math.floor((last[1] - 300) / 300) + 1) * 300 : 300;
      const available = t >= 300 && (!last || t < last[1] || t >= nextSpawn);
      const [px, py] = toPx(x, y);
      if (available) {
        const r = 6 * dpr;
        ctx.beginPath(); ctx.moveTo(px, py - r); ctx.lineTo(px + r, py); ctx.lineTo(px, py + r); ctx.lineTo(px - r, py); ctx.closePath();
        ctx.fillStyle = cssVar("--gold"); ctx.fill();
        ctx.strokeStyle = "#000000a0"; ctx.lineWidth = 1 * dpr; ctx.stroke();
      } else if (last && t - last[1] <= 3) {
        mark(x, y, (6 + (t - last[1]) * 4) * dpr, colors.team[last[2]]); // just taken: a ring in the taker's colour
      }
    });
    if (L.urn) {
      if (t >= 600) for (const [x, y] of mo.urn_spawns) mark(x, y, 5 * dpr, cssVar("--gold"));
      for (const [x, y] of mo.urn_pads) mark(x, y, 5 * dpr, cssVar("--gold"), null, true);
      if (t >= 660) for (const [x, y] of mo.rifts) mark(x, y, 6 * dpr, cssVar("--slot-spirit"));
    }
    if (L.midboss && bossAlive(t)) {
      const [px, py] = toPx(mo.midboss[0], mo.midboss[1]); const s = 30 * dpr;
      ctx.save();
      ctx.beginPath(); ctx.arc(px, py, s / 2, 0, 2 * Math.PI); ctx.fillStyle = "#000000c0"; ctx.fill();
      ctx.clip();
      if (bossImg) ctx.drawImage(bossImg, px - s / 2, py - s / 2, s, s);
      ctx.restore();
      ctx.shadowColor = cssVar("--neon"); ctx.shadowBlur = 10 * dpr;
      mark(mo.midboss[0], mo.midboss[1], s / 2, "#ffd6ec");
      ctx.shadowBlur = 0;
    }
  }

  function draw() {
    if (!size) return;
    const t = state.t;
    ctx.clearRect(0, 0, size, size);
    if (mapLayer) ctx.drawImage(mapLayer, 0, 0);
    const dpr = window.devicePixelRatio || 1;
    drawObjects(t, dpr);

    // recent deaths
    for (const [dt, victim, , x, y] of data.deaths) {
      const age = t - dt;
      if (age < 0 || age > 8) continue;
      const p = players.find((pp) => pp.player_slot === victim);
      const [px, py] = toPx(x, y);
      const s = 5 * dpr;
      ctx.globalAlpha = 1 - age / 8;
      ctx.strokeStyle = colors.team[p?.team ?? 0];
      ctx.lineWidth = 2 * dpr;
      ctx.beginPath();
      ctx.moveTo(px - s, py - s); ctx.lineTo(px + s, py + s);
      ctx.moveTo(px + s, py - s); ctx.lineTo(px - s, py + s);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    // trails
    for (const p of players) {
      const P = data.positions[p.player_slot];
      if (!P) continue;
      const selected = state.selected === p.player_slot;
      const end = Math.min(Math.floor(t), P.x.length - 1);
      const span = selected ? TRAIL_S * 3 : TRAIL_S;
      ctx.strokeStyle = colors.team[p.team];
      ctx.lineWidth = (selected ? 2.5 : 1.5) * dpr;
      ctx.globalAlpha = state.selected == null || selected ? 0.75 : 0.25;
      ctx.beginPath();
      let pen = false;
      for (let i = Math.max(0, end - span); i <= end; i++) {
        if (P.zone[i] === 0) { pen = false; continue; }
        const [px, py] = toPx(P.x[i], P.y[i]);
        const far = i > 0 && Math.hypot(P.x[i] - P.x[i - 1], P.y[i] - P.y[i - 1]) > TELEPORT;
        if (!pen || far) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        pen = true;
      }
      const cur = posAt(p.player_slot, t);
      if (cur && pen) ctx.lineTo(...toPx(...cur));
      ctx.stroke();
    }
    ctx.globalAlpha = 1;

    // tokens (selected one last, on top)
    const drawOrder = [...players].sort((a, b) => (a.player_slot === state.selected) - (b.player_slot === state.selected));
    for (const p of drawOrder) {
      const cur = posAt(p.player_slot, t);
      if (!cur) continue;
      const [px, py] = toPx(...cur);
      const selected = state.selected === p.player_slot;
      const r = size * (selected ? 0.024 : 0.019);
      ctx.save();
      ctx.beginPath();
      ctx.arc(px, py, r, 0, Math.PI * 2);
      ctx.fillStyle = colors.bg;
      ctx.fill();
      ctx.clip();
      const img = heroImg[p.player_slot];
      if (img) ctx.drawImage(img, px - r, py - r, r * 2, r * 2);
      ctx.restore();
      ctx.beginPath();
      ctx.arc(px, py, r, 0, Math.PI * 2);
      ctx.lineWidth = 2.5 * dpr;
      ctx.strokeStyle = colors.team[p.team];
      ctx.stroke();
      if (selected) {
        ctx.beginPath();
        ctx.arc(px, py, r + 3.5 * dpr, 0, Math.PI * 2);
        ctx.lineWidth = 1.5 * dpr;
        ctx.strokeStyle = colors.brass;
        ctx.stroke();
      }
    }
  }

  function drawTimeline() {
    const dpr = window.devicePixelRatio || 1;
    const w = Math.round(tlWrap.clientWidth * dpr);
    if (!w) return;
    tlCanvas.width = w;
    tlCanvas.height = Math.round(tlHeight * dpr);
    tlCanvas.style.height = `${tlHeight}px`;
    const tctx = tlCanvas.getContext("2d");
    tctx.scale(dpr, dpr);
    const cssW = w / dpr;
    let y = 0;
    order.forEach((p, idx) => {
      if (idx > 0 && p.team !== order[idx - 1].team) y += TEAM_GAP;
      const P = data.positions[p.player_slot];
      if (P) {
        // run-length encode zones per pixel column
        let runStart = 0, runZone = null;
        for (let x = 0; x <= cssW; x++) {
          const z = x < cssW ? P.zone[Math.min(Math.floor((x / cssW) * dur), P.zone.length - 1)] : -1;
          if (z !== runZone) {
            if (runZone != null) { tctx.fillStyle = colors.zones[runZone]; tctx.fillRect(runStart, y, x - runStart, ROW_H); }
            runStart = x; runZone = z;
          }
        }
      }
      if (state.selected === p.player_slot) {
        tctx.strokeStyle = colors.brass; tctx.lineWidth = 1.5;
        tctx.strokeRect(0.75, y + 0.75, cssW - 1.5, ROW_H - 1.5);
      }
      y += ROW_H + ROW_GAP;
    });
  }

  // ---------------------------------------------------------------- panel updates
  function updatePanel(sec) {
    for (const p of players) {
      const r = rows[p.player_slot];
      r.souls.textContent = souls(soulsAt(p.player_slot, sec));
      const z = zoneAt(p.player_slot, sec);
      r.zdot.style.background = colors.zones[z];
      r.zdot.setAttribute("data-tip", data.zones[z]);
      const owned = ownedAt(p.player_slot, sec);
      const key = owned.map((o) => o[0]).join(",");
      if (key !== r.invKey) {
        r.invKey = key;
        r.inv.replaceChildren(...owned.map(([id, bought]) =>
          itemIcon(meta, id, `${meta.items[id]?.name ?? id}\nbought at ${clock(bought)}`)));
      }
    }
    updateDetail(sec);
  }

  // The detail card is built once per selected player; each second only its numbers change, and the
  // item icons are rebuilt only when the inventory does (rebuilding <img>s every second makes them flicker).
  let card = null;
  function updateDetail(sec) {
    const p = players.find((pp) => pp.player_slot === state.selected);
    if (!p) {
      if (card !== "empty") {
        card = "empty";
        detail.replaceChildren(h("p", { class: "muted small" }, "Click a player to follow them on the map and see their inventory."));
      }
      return;
    }
    if (card?.slot !== p.player_slot) {
      const lb = p.lb_rank != null ? `leaderboard #${p.lb_rank} ${p.lb_region}` : null;
      card = { slot: p.player_slot, kd: h("b", {}), souls: h("b", {}), zdot: swatch(""), zname: h("span", {}), inv: h("div", { class: "inv-groups" }), invKey: null };
      detail.replaceChildren(
        h("div", { class: "detail-head" }, heroIcon(meta, p.hero_id, { team: p.team }),
          h("div", {}, h("h3", {}, heroName(meta, p.hero_id)),
            h("div", { class: "small muted" }, [p.lane_name ? `${p.lane_name} lane` : null, lb].filter(Boolean).join(", ")))),
        h("div", { class: "facts" },
          h("span", {}, card.kd, " K/D so far"),
          h("span", {}, card.souls, " souls"),
          h("span", {}, card.zdot, card.zname)),
        card.inv);
    }
    const z = zoneAt(p.player_slot, sec);
    card.kd.textContent = `${countUpTo(kills[p.player_slot], sec)}/${countUpTo(deaths[p.player_slot], sec)}`;
    card.souls.textContent = souls(soulsAt(p.player_slot, sec));
    card.zdot.style.background = colors.zones[z];
    card.zname.textContent = data.zones[z];
    const owned = ownedAt(p.player_slot, sec);
    const key = owned.map((o) => o[0]).join(",");
    if (key === card.invKey) return;
    card.invKey = key;
    const groups = { weapon: [], vitality: [], spirit: [] };
    for (const o of owned) (groups[meta.items[o[0]]?.slot] ?? groups.weapon).push(o);
    card.inv.replaceChildren(...Object.entries(groups).map(([cat, list]) =>
      h("div", { class: "inv-group" }, cat,
        h("div", { class: "icons" }, list.length ? list.map(([id, bought]) => {
          const icon = itemIcon(meta, id, `${meta.items[id]?.name ?? id}\nbought at ${clock(bought)}`);
          icon.classList.add(`cat-${cat}`);
          return icon;
        }) : h("span", { class: "muted" }, "–")))));
  }

  function syncUi(force = false) {
    const sec = Math.floor(state.t);
    clockEl.replaceChildren(clock(state.t), " ", h("small", {}, `/ ${clock(dur)}`));
    tlCursor.style.left = `${(state.t / dur) * 100}%`;
    if (sec !== state.lastSecond || force) {
      state.lastSecond = sec;
      scrub.value = String(sec);
      updatePanel(sec);
    }
  }

  // ---------------------------------------------------------------- controls
  function setTime(t) {
    state.t = Math.max(0, Math.min(dur, t));
    syncUi();
    draw();
  }
  function setPlaying(on) {
    if (on && state.t >= dur) state.t = 0;
    state.playing = on;
    playBtn.innerHTML = on ? PAUSE_ICON : PLAY_ICON;
    playBtn.setAttribute("aria-label", on ? "Pause" : "Play");
    last = null;
  }
  function setSpeed(s) {
    state.speed = s;
    speedBtns.forEach((b, i) => b.setAttribute("aria-pressed", String(SPEEDS[i] === s)));
  }
  function select(slot, toggle = true) {
    state.selected = toggle && state.selected === slot ? null : slot;
    for (const [s, r] of Object.entries(rows)) r.el.setAttribute("aria-pressed", String(Number(s) === state.selected));
    updateDetail(Math.floor(state.t));
    drawTimeline();
    draw();
  }

  playBtn.addEventListener("click", () => setPlaying(!state.playing));
  scrub.addEventListener("input", () => setTime(Number(scrub.value)));
  const seekFromPointer = (e) => {
    const rect = tlWrap.getBoundingClientRect();
    setTime(((e.clientX - rect.left) / rect.width) * dur);
  };
  tlWrap.addEventListener("pointerdown", (e) => { tlWrap.setPointerCapture(e.pointerId); seekFromPointer(e); });
  tlWrap.addEventListener("pointermove", (e) => { if (tlWrap.hasPointerCapture(e.pointerId)) seekFromPointer(e); });

  const onKey = (e) => {
    if (e.target.closest("input, select, textarea, .prow")) return;
    if (e.key === " ") { e.preventDefault(); setPlaying(!state.playing); }
    else if (e.key === "ArrowRight") { e.preventDefault(); setTime(state.t + (e.shiftKey ? 30 : 5)); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); setTime(state.t - (e.shiftKey ? 30 : 5)); }
  };
  window.addEventListener("keydown", onKey);

  let last = null;
  let raf = 0;
  const tick = (now) => {
    if (state.playing) {
      if (last != null) {
        state.t = Math.min(dur, state.t + ((now - last) / 1000) * state.speed);
        if (state.t >= dur) setPlaying(false);
        syncUi();
        draw();
      }
      last = now;
    }
    raf = requestAnimationFrame(tick);
  };
  raf = requestAnimationFrame(tick);

  const observer = new ResizeObserver(() => resize());
  observer.observe(canvas);
  observer.observe(tlWrap);
  await document.fonts?.ready;
  if (initialSlot != null && rows[initialSlot]) select(initialSlot, false);
  resize();
  syncUi(true);

  return () => {
    cancelAnimationFrame(raf);
    observer.disconnect();
    window.removeEventListener("keydown", onKey);
  };
}
