"""A benchmark at your own level: recent games of the players you get matched with.

Matchmaking puts players of similar skill together, so the other 11 players in your games
are around your level, and so are their other recent games. Those games become the "your
level" benchmark next to the leaderboard one: a realistic next step instead of top 0.1%.
"""

from __future__ import annotations

import json
import time
from typing import Any

import polars as pl

from .build import scan
from .config import MATCH_MODES, Paths


def peers_file(paths: Paths):
    return paths.root / "peers.json"


def load_peers(paths: Paths) -> dict[str, Any] | None:
    f = peers_file(paths)
    return json.loads(f.read_text()) if f.exists() else None


async def discover_peers(paths: Paths, account_id: int, *, days: float = 21, max_matches: int = 400) -> dict[str, Any]:
    from .build import build
    from .discover import fetch_histories
    from .download import download_matches

    players = scan(paths, "players").select("match_id", "account_id").collect()
    own = players.filter(pl.col("account_id") == account_id)["match_id"].unique().to_list()
    if not own:
        raise LookupError(f"no built matches for account {account_id}: download and build your matches first")
    co = sorted(set(players.filter(pl.col("match_id").is_in(own) & (pl.col("account_id") != account_id))["account_id"].to_list()))
    print(f"{len(own)} of your matches, {len(co)} players you were matched with")

    history = await fetch_histories(paths, co, ttl_hours=24, concurrency=12, rate=20)
    since = int(time.time() - days * 86400)
    have = set(players["match_id"].unique().to_list())
    candidates = (
        history.filter((pl.col("start_time") >= since) & pl.col("match_mode").is_in([MATCH_MODES["unranked"], MATCH_MODES["ranked"]]))
        .group_by("match_id").agg(pl.col("start_time").first(), n=pl.col("account_id").n_unique())
        .filter(~pl.col("match_id").is_in(list(have)))
        # prefer games that several of your co-players played (closest to your pool), then the newest
        .sort(["n", "start_time"], descending=[True, True])
        .head(max_matches)
    )
    ids = candidates["match_id"].to_list()
    print(f"{history.height} recent games in their histories, taking {len(ids)}")
    dl = await download_matches(paths, ids)
    build(paths)
    built = set(scan(paths, "matches").select("match_id").collect()["match_id"].to_list())
    previous = load_peers(paths) or {}
    peer_ids = sorted((set(previous.get("matches", [])) | set(ids) | set(own)) & built)
    info = {"account_id": account_id, "co_players": len(co), "matches": peer_ids, "own_matches": own,
            "updated": int(time.time()), "downloaded": dl["ok"]}
    peers_file(paths).write_text(json.dumps(info))
    print(f"Peer benchmark: {len(peer_ids)} matches")
    return info
