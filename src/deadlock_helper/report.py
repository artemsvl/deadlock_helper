"""Single-match movement report: lane vs jungle per player, as text + two PNGs."""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import polars as pl

from .api import Client
from .assets import Assets
from .config import Paths
from .discover import leaderboard_lookup
from .download import fetch_one, load_raw
from .extract import extract_match
from .geometry import (
    BASE_ENEMY,
    BASE_OWN,
    DEAD,
    JUNGLE_ENEMY,
    JUNGLE_OWN,
    LANE_OTHER,
    LANE_OWN,
    MapGeometry,
)

PHASES = (("0-10m", 0, 10), ("10-20m", 10, 20), ("20m+", 20, 10_000))
LEFT_LANE_MIN_S = 20  # "left lane" = first time out of own lane (jungle/other lane) this long
LEFT_LANE_AFTER_S = 120

# Display categories for plots: zones collapsed to the question "lane or jungle?".
# Hues validated (dataviz validator, all pairs, light surface); greys are neutral states.
DISPLAY = (
    ("dead", "#52514e"),
    ("base", "#c3c2b7"),
    ("own lane", "#2a78d6"),
    ("other lane", "#eb6834"),
    ("jungle", "#1baf7a"),
)
ZONE_TO_DISPLAY = np.zeros(7, dtype=np.uint8)
ZONE_TO_DISPLAY[[DEAD, BASE_OWN, BASE_ENEMY, LANE_OWN, LANE_OTHER, JUNGLE_OWN, JUNGLE_ENEMY]] = [0, 1, 1, 2, 3, 4, 4]
SURFACE, INK, INK_MUTED, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"


def load_or_fetch(paths: Paths, match_id: int) -> dict:
    if not paths.raw_file(match_id).exists():
        print(f"Downloading match {match_id} ...")

        async def run() -> None:
            async with Client(rate=4) as client:
                await fetch_one(client, paths, match_id)

        asyncio.run(run())
    return load_raw(paths, match_id)


def first_sustained(mask: np.ndarray, start: int, length: int) -> int | None:
    if len(mask) < length:
        return None
    window = np.convolve(mask.astype(np.int32), np.ones(length, dtype=np.int32), "valid")
    hits = np.nonzero(window[start:] == length)[0]
    return int(hits[0] + start) if len(hits) else None


def player_summary(tables: dict[str, pl.DataFrame]) -> pl.DataFrame:
    zm = tables["zone_minutes"]
    pos = tables["positions"]
    stats = tables["stats"]
    rows = []
    for p in tables["players"].sort(["team", "assigned_lane", "player_slot"]).iter_rows(named=True):
        slot = p["player_slot"]
        rec = dict(p)
        z = zm.filter(pl.col("player_slot") == slot)
        for name, lo, hi in PHASES:
            ph = z.filter((pl.col("minute") >= lo) & (pl.col("minute") < hi)).sum()
            if ph.height == 0 or z.height == 0:
                continue
            get = lambda c: int(ph[c][0] or 0)  # noqa: E731
            alive = sum(get(c) for c in ph.columns if c.startswith("s_") and not c.startswith("s_combat") and c != "s_dead")
            rec[f"{name}_alive_s"] = alive
            for key, cols in (
                ("lane", ["s_lane_own"]),
                ("other", ["s_lane_other"]),
                ("jungle", ["s_jungle_own", "s_jungle_enemy"]),
                ("jungle_enemy", ["s_jungle_enemy"]),
                ("base", ["s_base_own", "s_base_enemy"]),
            ):
                rec[f"{name}_{key}"] = sum(get(c) for c in cols) / alive if alive else None
            rec[f"{name}_camp_s"] = get("s_combat_neutral")

        zone = pos.filter(pl.col("player_slot") == slot).sort("t")["zone"].to_numpy()
        away = np.isin(zone, [LANE_OTHER, JUNGLE_OWN, JUNGLE_ENEMY])
        rec["left_lane_at_s"] = first_sustained(away, LEFT_LANE_AFTER_S, LEFT_LANE_MIN_S)

        st = stats.filter(pl.col("player_slot") == slot).sort("time_s")
        for label, target in (("10m", 600), ("end", None)):
            if st.height == 0:
                rec[f"jungle_souls_{label}"] = None
                continue
            row = st[-1] if target is None else st[int(np.argmin(np.abs(st["time_s"].to_numpy() - target)))]
            neutral = row["gold_neutral_creep"][0] + row["gold_neutral_creep_orbs"][0]
            lane = row["gold_lane_creep"][0] + row["gold_lane_creep_orbs"][0]
            rec[f"jungle_souls_{label}"] = neutral / (neutral + lane) if neutral + lane else None
        rows.append(rec)
    return pl.DataFrame(rows, infer_schema_length=None)


def _pct(v: float | None) -> str:
    return "  -" if v is None else f"{round(100 * v):3d}"


def _mmss(s: int | None) -> str:
    return "  -  " if s is None else f"{s // 60:2d}:{s % 60:02d}"


def format_summary(summary: pl.DataFrame, match: dict) -> str:
    dur = match["duration_s"] or 0
    out = [
        f"Match {match['match_id']}  ·  {dur // 60}:{dur % 60:02d}  ·  team {match['winning_team']} won"
        f"  ·  leaderboard players: {match['n_leaderboard_players']}/12",
        "",
        "Columns per phase = % of alive time in  own lane / other lanes / jungle  (rest = base).",
        f"camps = seconds fighting neutral camps in 0-10m.  jgl souls = share of creep souls from camps"
        f" (~10m / end).  left lane = first {LEFT_LANE_MIN_S}s+ away from own lane after {LEFT_LANE_AFTER_S // 60}:00.",
    ]
    header = (
        f"  {'hero':<16}{'lane':<7}{'K/D/A':<10}{'souls':>6}  "
        + "".join(f"{name:^13}" for name, _, _ in PHASES)
        + f"{'camps':>6}  {'jgl souls':>9}  {'left lane':>9}"
    )
    for team in (0, 1):
        t = summary.filter(pl.col("team") == team)
        if t.height == 0:
            continue
        won = t["won"][0]
        out += ["", f"Team {team} ({'won' if won else 'lost'})", header]
        for r in t.iter_rows(named=True):
            name = r["hero_name"] or f"hero#{r['hero_id']}"
            if r.get("lb_rank") is not None:
                name = f"{name}*"
            kda = f"{r['kills']}/{r['deaths']}/{r['assists']}"
            nw = f"{(r['net_worth'] or 0) / 1000:.1f}k"
            phases = "".join(
                f"{_pct(r.get(f'{n}_lane'))} {_pct(r.get(f'{n}_other'))} {_pct(r.get(f'{n}_jungle'))}".center(13)
                for n, _, _ in PHASES
            )
            souls = f"{_pct(r.get('jungle_souls_10m'))}%/{_pct(r.get('jungle_souls_end')).strip():>3}%"
            out.append(
                f"  {name[:16]:<16}{(r['lane_name'] or '?'):<7}{kda:<10}{nw:>6}  {phases}"
                f"{r.get('0-10m_camp_s', 0):>6}  {souls:>9}  {_mmss(r.get('left_lane_at_s')):>9}"
            )
    if summary["lb_rank"].is_not_null().any():
        out += ["", "* = matched to a regional leaderboard entry"]
    return "\n".join(out)


def _style(ax) -> None:
    ax.set_facecolor(SURFACE)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=INK_MUTED, labelsize=8, length=0)


def plot_timeline(tables: dict[str, pl.DataFrame], summary: pl.DataFrame, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch
    from matplotlib.ticker import MultipleLocator

    cmap = ListedColormap([c for _, c in DISPLAY])
    pos = tables["positions"]
    order = summary.select("team", "player_slot", "hero_name", "lane_name").rows()
    fig, ax = plt.subplots(figsize=(13, 0.42 * len(order) + 1.6), facecolor=SURFACE)
    _style(ax)
    labels, ticks, y = [], [], 0.0
    prev_team = None
    for team, slot, hero, lane in order:
        if prev_team is not None and team != prev_team:
            y += 0.6
        prev_team = team
        zone = pos.filter(pl.col("player_slot") == slot).sort("t")["zone"].to_numpy()
        disp = ZONE_TO_DISPLAY[zone][None, :]
        ax.imshow(disp, cmap=cmap, vmin=0, vmax=len(DISPLAY) - 1, aspect="auto", interpolation="nearest",
                  extent=(0, len(zone) / 60, y + 0.9, y + 0.1))
        labels.append(f"T{team}  {hero} ({lane})")
        ticks.append(y + 0.5)
        y += 1
    ax.set_ylim(y, 0)
    ax.set_xlim(0, pos["t"].max() / 60 + 0.5)
    ax.set_yticks(ticks, labels, color=INK, fontsize=9)
    ax.set_xlabel("game minute", color=INK_MUTED, fontsize=9)
    ax.xaxis.set_major_locator(MultipleLocator(5))
    ax.grid(axis="x", color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    ax.legend(handles=[Patch(color=c, label=n) for n, c in DISPLAY], loc="lower left", bbox_to_anchor=(0, 1.01),
              ncol=len(DISPLAY), frameon=False, fontsize=9, labelcolor=INK, handlelength=1.2)
    fig.tight_layout()
    fig.savefig(out, dpi=110, facecolor=SURFACE)
    plt.close(fig)


def plot_paths(tables: dict[str, pl.DataFrame], summary: pl.DataFrame, assets: Assets, out: Path, minutes: int) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    r = assets.map["radius"]
    img = plt.imread(assets.minimap) if assets.minimap else None
    pos = tables["positions"].filter((pl.col("t") < minutes * 60) & (pl.col("health") > 0))
    teams = [summary.filter(pl.col("team") == t) for t in (0, 1)]
    ncol = max(t.height for t in teams)
    fig, axes = plt.subplots(2, ncol, figsize=(2.6 * ncol, 6.6), facecolor=SURFACE, squeeze=False)
    colors = np.array([c for _, c in DISPLAY])
    for row, team_df in enumerate(teams):
        for col in range(ncol):
            ax = axes[row][col]
            ax.set_axis_off()
            if col >= team_df.height:
                continue
            p = team_df.row(col, named=True)
            if img is not None:
                ax.imshow(img, extent=(-r, r, -r, r), alpha=0.45)
            d = pos.filter(pl.col("player_slot") == p["player_slot"])
            disp = ZONE_TO_DISPLAY[d["zone"].to_numpy()]
            ax.scatter(d["x"].to_numpy(), d["y"].to_numpy(), c=colors[disp], s=2.5, linewidths=0, alpha=0.8)
            ax.set_xlim(-r, r)
            ax.set_ylim(-r, r)
            ax.set_title(f"{p['hero_name']} ({p['lane_name']})", fontsize=9, color=INK)
        axes[row][0].text(-0.06, 0.5, f"Team {row}", transform=axes[row][0].transAxes, rotation=90,
                          va="center", ha="center", fontsize=10, color=INK)
    shown = [(n, c) for n, c in DISPLAY if n != "dead"]
    fig.legend(handles=[Patch(color=c, label=n) for n, c in shown], loc="upper center", ncol=len(shown),
               frameon=False, fontsize=9, labelcolor=INK)
    fig.suptitle(f"Where each player was alive, minutes 0-{minutes}", y=0.995, fontsize=11, color=INK, x=0.02, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    fig.savefig(out, dpi=100, facecolor=SURFACE)
    plt.close(fig)


def match_report(paths: Paths, match_id: int, *, out_dir: Path | None = None, plots: bool = True, path_minutes: int = 15) -> str:
    doc = load_or_fetch(paths, match_id)
    assets = Assets.load(paths, with_minimap=plots)
    geom = MapGeometry.from_asset(assets.map)
    lb = leaderboard_lookup(pl.read_parquet(paths.leaderboard)) if paths.leaderboard.exists() else {}
    tables = extract_match(doc, geom, assets, lb)
    summary = player_summary(tables)
    text = format_summary(summary, tables["matches"].row(0, named=True))
    if plots and tables["positions"].height:
        out_dir = out_dir or paths.reports
        out_dir.mkdir(parents=True, exist_ok=True)
        timeline = out_dir / f"{match_id}_timeline.png"
        paths_png = out_dir / f"{match_id}_paths.png"
        plot_timeline(tables, summary, timeline)
        plot_paths(tables, summary, assets, paths_png, path_minutes)
        text += f"\n\nWrote {timeline}\n      {paths_png}"
    return text
