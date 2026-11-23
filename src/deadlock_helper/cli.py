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
    from .report import match_report

    print(match_report(paths, args.match_id, out_dir=args.out, plots=not args.no_plots, path_minutes=args.path_minutes))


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


def cmd_serve(args: argparse.Namespace, paths: Paths) -> None:
    from .server import serve

    serve(paths, args.host, args.port, open_browser=not args.no_browser)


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

    p = sub.add_parser("match", help="lane-vs-jungle report for one match")
    p.add_argument("match_id", type=int)
    p.add_argument("--out", type=Path, help="directory for PNGs (default data/reports)")
    p.add_argument("--no-plots", action="store_true")
    p.add_argument("--path-minutes", type=int, default=15, help="minutes shown on the position map (default 15)")
    p.set_defaults(func=cmd_match)

    p = sub.add_parser("serve", help="local web UI: match replays and hero analysis")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("status", help="show what has been collected")
    p.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    paths = Paths(args.data_dir.resolve()) if args.data_dir else Paths.default()
    args.func(args, paths)
