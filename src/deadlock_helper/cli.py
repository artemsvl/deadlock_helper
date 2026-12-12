"""Command-line entry point: `uv run deadlock-helper <command> --help`."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import polars as pl

from .config import MATCH_MODES, REGIONS, Paths


def _modes(value: str) -> list[int]:
    try:
        return [MATCH_MODES[m.strip()] for m in value.split(",") if m.strip()]
    except KeyError as e:
        raise argparse.ArgumentTypeError(f"unknown match mode {e}; choose from {', '.join(MATCH_MODES)}") from e


def cmd_discover(args: argparse.Namespace, paths: Paths) -> None:
    from .discover import discover

    matches = asyncio.run(
        discover(
            paths,
            regions=args.regions,
            days=args.days,
            max_candidates=args.max_candidates,
            match_modes=args.modes,
            ttl_hours=args.history_ttl_hours,
            concurrency=args.concurrency,
            rate=args.rate,
        )
    )
    print(f"\n{matches.height} matches in the last {args.days:g} days involving seed players")
    dist = matches.group_by("n_seed_players").len().sort("n_seed_players", descending=True)
    cumulative = 0
    for n, count in dist.iter_rows():
        cumulative += count
        print(f"  >= {n:2d} leaderboard players: {cumulative:7d} matches")
    print(f"Saved {paths.discovered}")


def cmd_download(args: argparse.Namespace, paths: Paths) -> None:
    from .download import download_matches

    if args.match_ids:
        ids = args.match_ids
    else:
        if not paths.discovered.exists():
            raise SystemExit("No discovered matches yet - run `deadlock-helper discover` first, or pass --match-ids.")
        df = pl.read_parquet(paths.discovered).filter(pl.col("n_seed_players") >= args.min_seed_players)
        ids = df.head(args.limit)["match_id"].to_list()
        print(f"{df.height} discovered matches with >= {args.min_seed_players} leaderboard players; taking {len(ids)}")
    stats = asyncio.run(
        download_matches(paths, ids, concurrency=args.concurrency, rate=args.rate, retry_failed=args.retry_failed)
    )
    print(f"Done: {stats['ok']} downloaded, {stats['failed']} failed (see {paths.failed_downloads})")


def cmd_build(args: argparse.Namespace, paths: Paths) -> None:
    from .build import build

    n = build(paths, rebuild=args.rebuild, batch_size=args.batch_size)
    print(f"Built {n} matches into {paths.tables}")


def cmd_match(args: argparse.Namespace, paths: Paths) -> None:
    import polars as pl

    from .assets import Assets
    from .discover import leaderboard_lookup
    from .extract import extract_match
    from .geometry import MapGeometry
    from .matchdata import format_match, load_or_fetch

    assets = Assets.load(paths, with_minimap=False)
    lb = leaderboard_lookup(pl.read_parquet(paths.leaderboard)) if paths.leaderboard.exists() else {}
    tables = extract_match(load_or_fetch(paths, args.match_id), MapGeometry.from_asset(assets.map), assets, lb)
    print(format_match(tables))


def cmd_builds(args: argparse.Namespace, paths: Paths) -> None:
    from .builds import fetch_builds, load_builds, used_build_ids

    ids = used_build_ids(paths, args.min_uses)
    asyncio.run(fetch_builds(paths, ids))
    print(f"{len(load_builds(paths))} builds cached in {paths.root / 'cache' / 'builds'}")


def cmd_peers(args: argparse.Namespace, paths: Paths) -> None:
    from .config import my_account_id
    from .peers import discover_peers

    account = args.account or my_account_id()
    if account is None:
        raise SystemExit("Pass --account or set DEADLOCK_ACCOUNT_ID in .env")
    asyncio.run(discover_peers(paths, account, days=args.days, max_matches=args.max_matches))


def cmd_refresh(args: argparse.Namespace, paths: Paths) -> None:
    from .refresh import refresh

    asyncio.run(refresh(paths, max_days=args.max_days, limit=args.limit, min_seed_players=args.min_seed_players))


def cmd_validate(args: argparse.Namespace, paths: Paths) -> None:
    from .validate import run_checks

    r = run_checks(paths, args.matches)
    pt, z, f = r["path_timing"], r["zones"], r["fights"]
    print(f"Checked {r['matches']} recent matches against their death feed, soul income and structure kills.\n")
    if pt.get("deaths"):
        print("Path timing")
        print(f"  our position at death vs. the death feed: median {pt['median_distance']:.0f} units, "
              f"{pt['within_1000']:.0%} within 1,000 (if our clock were 10 s off: median {pt['median_distance_if_10s_off']:.0f})")
    if z.get("players"):
        print("Zones, first 10 minutes")
        print(f"  jungle time vs. neutral souls: rank correlation {z['jungle_time_vs_neutral_souls']:.2f}")
        for b in z["neutral_souls_by_jungle_time"]:
            print(f"    {b['jungle_s']:>8} s in jungle: median {b['median_neutral_souls']:.0f} neutral souls ({b['players']} players)")
        print(f"  players with 800+ neutral souls that we saw in the jungle: {z['jungle_farmers_seen_in_jungle']:.1%} of {z['jungle_farmers']}")
        print(f"  lane time vs. trooper souls: rank correlation {z['lane_time_vs_trooper_souls']:.2f}")
    if f.get("fights"):
        print("Fights")
        print(f"  deaths inside a detected fight: {f['deaths_in_fights']:.0%} (the rest are pickoffs)")
        print(f"  killer was one of the fight's heroes: {f['killer_among_participants']:.1%}")
        print(f"  team-fight winner takes the next structure (within 90 s): {f['winner_takes_next_structure']:.0%} "
              f"of {f['team_fights_followed_by_structure']} cases")
    print(f"\nSaved to {paths.root / 'validation.json'}")


def cmd_tiers(args: argparse.Namespace, paths: Paths) -> None:
    from .analysis import benchmark_since
    from .config import my_account_id
    from .ladder import estimate_level
    from .tiers import discover_tiers

    if args.tiers:
        lo, _, hi = args.tiers.partition("-")
        tiers = list(range(int(lo), int(hi or lo) + 1))
    else:
        acc = my_account_id()
        level = estimate_level(paths, acc) if acc is not None else None
        if level is None:
            raise SystemExit("Pass --tiers (e.g. 7-8), or run `deadlock-helper peers` first so your level can be estimated.")
        tiers = [t for t in (level["tier"] + 1, level["tier"] + 2) if t <= 11]
        print(f"Players in your games are typically tier {level['tier']}; collecting tiers {tiers}")
    r = asyncio.run(discover_tiers(paths, tiers, args.per_tier, benchmark_since(paths)))
    print(f"Done: {r['downloaded']} downloaded, {r['failed']} failed; per tier {r['tiers']}")


def cmd_schedule(args: argparse.Namespace, paths: Paths) -> None:
    from . import schedule

    project = Path(__file__).resolve().parents[2]
    if args.action == "install":
        print(schedule.install(paths, project, args.hour, args.minute))
    elif args.action == "remove":
        print(schedule.remove())
    else:
        print(schedule.status(paths))


def cmd_serve(args: argparse.Namespace, paths: Paths) -> None:
    from .server import serve

    serve(paths, args.host, args.port, open_browser=not args.no_browser)


def cmd_pack(args: argparse.Namespace, paths: Paths) -> None:
    from .pack import build_pack

    try:
        m = build_pack(paths, Path(args.out))
    except ValueError as e:
        raise SystemExit(f"error: {e}") from None
    print(f"Pack written to {args.out}: {len(m['files'])} files, {m['total_bytes'] / 1e6:.0f} MB. "
          "Host the folder anywhere static; others run `deadlock-helper sync <its URL>`.")


def cmd_sync(args: argparse.Namespace, paths: Paths) -> None:
    from .pack import sync

    try:
        sync(paths, args.source)
    except (ValueError, OSError) as e:
        raise SystemExit(f"error: {e}") from None


def cmd_status(args: argparse.Namespace, paths: Paths) -> None:
    from .build import built_match_ids
    from .download import load_failed

    print(f"data dir: {paths.root}")
    if paths.leaderboard.exists():
        print(f"  leaderboard entries: {pl.read_parquet(paths.leaderboard).height}")
    if paths.discovered.exists():
        d = pl.read_parquet(paths.discovered)
        print(f"  discovered matches:  {d.height}  (>=4 leaderboard players: {d.filter(pl.col('n_seed_players') >= 4).height})")
    raw = list(paths.raw.glob("*/*.json.gz")) if paths.raw.exists() else []
    print(f"  downloaded matches:  {len(raw)}  ({sum(f.stat().st_size for f in raw) / 1e6:.0f} MB)")
    print(f"  failed downloads:    {len(load_failed(paths))}")
    print(f"  built matches:       {len(built_match_ids(paths))}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="deadlock-helper", description="Collect and analyse high-level Deadlock matches.")
    parser.add_argument("--data-dir", type=Path, help="data directory (default ./data or $DEADLOCK_DATA_DIR)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="find high-level matches via leaderboard players' match histories")
    p.add_argument("--days", type=float, default=14, help="only matches from the last N days (default 14)")
    p.add_argument("--regions", nargs="+", default=list(REGIONS), choices=REGIONS)
    p.add_argument("--max-candidates", type=int, default=3,
                   help="use leaderboard entries with at most this many possible account ids as seeds (default 3)")
    p.add_argument("--modes", type=_modes, default=[MATCH_MODES["ranked"], MATCH_MODES["unranked"]],
                   help="comma-separated match modes (default ranked,unranked)")
    p.add_argument("--history-ttl-hours", type=float, default=12, help="reuse cached match histories this fresh")
    p.add_argument("--concurrency", type=int, default=12)
    p.add_argument("--rate", type=float, default=20, help="max requests/second (API allows 100)")
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("download", help="download per-match metadata for discovered matches")
    p.add_argument("--min-seed-players", type=int, default=4, help="min leaderboard players in the match (default 4)")
    p.add_argument("--limit", type=int, default=1000, help="max matches to take, most leaderboard players first")
    p.add_argument("--match-ids", type=int, nargs="+", help="download these matches instead")
    p.add_argument("--concurrency", type=int, default=8)
    p.add_argument("--rate", type=float, default=8, help="max requests/second (API allows 10 for cached matches)")
    p.add_argument("--retry-failed", action="store_true")
    p.set_defaults(func=cmd_download)

    p = sub.add_parser("build", help="compile downloaded matches into parquet tables")
    p.add_argument("--rebuild", action="store_true", help="drop and rebuild all tables")
    p.add_argument("--batch-size", type=int, default=200)
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("builds", help="fetch the in-game published builds that players in built matches used")
    p.add_argument("--min-uses", type=int, default=2, help="only builds used by at least this many players (default 2)")
    p.set_defaults(func=cmd_builds)

    p = sub.add_parser("peers", help="benchmark at your level: recent games of the players you get matched with")
    p.add_argument("--account", type=int, help="account id (default DEADLOCK_ACCOUNT_ID)")
    p.add_argument("--days", type=float, default=21)
    p.add_argument("--max-matches", type=int, default=400)
    p.set_defaults(func=cmd_peers)

    p = sub.add_parser("refresh", help="newest patch -> discover, download, build, builds; sets the benchmark window")
    p.add_argument("--max-days", type=float, default=14, help="look back at most this many days (default 14)")
    p.add_argument("--limit", type=int, default=2500, help="max high-level matches to keep locally (default 2500)")
    p.add_argument("--min-seed-players", type=int, default=4)
    p.set_defaults(func=cmd_refresh)

    p = sub.add_parser("match", help="laning and movement summary for one match (downloads it if needed)")
    p.add_argument("match_id", type=int)
    p.set_defaults(func=cmd_match)

    p = sub.add_parser("serve", help="local web UI: match replays and hero analysis")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("validate", help="check zones, fights and path timing against each match's own ground truth")
    p.add_argument("--matches", type=int, default=300, help="most recent N built matches to check")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("tiers", help="download recent ranked matches at given rank tiers (default: one and two tiers above your level)")
    p.add_argument("--tiers", help="tier or range, e.g. 7 or 7-8 (1 Initiate ... 11 Eternus)")
    p.add_argument("--per-tier", type=int, default=300)
    p.set_defaults(func=cmd_tiers)

    p = sub.add_parser("schedule", help="daily refresh + peers as a background job (macOS launchd)")
    p.add_argument("action", choices=["install", "remove", "status"], nargs="?", default="status")
    p.add_argument("--hour", type=int, default=6)
    p.add_argument("--minute", type=int, default=0)
    p.set_defaults(func=cmd_schedule)

    p = sub.add_parser("pack", help="write a benchmark pack (the benchmark's results, no match data, ~60 MB) for others to sync")
    p.add_argument("out", help="output directory (outside the data dir)")
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("sync", help="download or update a benchmark pack into the data dir (lite mode)")
    p.add_argument("source", help="the pack's URL or directory")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("status", help="show what has been collected")
    p.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    paths = Paths(args.data_dir.resolve()) if args.data_dir else Paths.default()
    from .config import use_settings

    use_settings(paths.root)
    args.func(args, paths)
