"""Paths, endpoints and tunable constants."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()  # .env in the working directory (see .env.example); real env vars win

API_BASE = "https://api.deadlock-api.com"
USER_AGENT = "deadlock-helper/0.1"
REGIONS = ("Europe", "Asia", "NAmerica", "SAmerica", "Oceania")

# Match-history `match_mode` codes (see /v1/players/{id}/match-history).
MATCH_MODES = {"unranked": 1, "private_lobby": 2, "coop_bot": 3, "ranked": 4}
GAME_MODE_NORMAL = 1


def api_key() -> str | None:
    """Optional deadlock-api.com key (higher rate limits). Never required."""
    return os.environ.get("DEADLOCK_API_KEY") or None


def anthropic_api_key() -> str | None:
    """Claude API key for written reviews. Optional."""
    return os.environ.get("ANTHROPIC_API_KEY") or None


def my_account_id() -> int | None:
    value = os.environ.get("DEADLOCK_ACCOUNT_ID", "").strip()
    return int(value) if value.isdigit() else None


@dataclass(frozen=True)
class Paths:
    root: Path

    @classmethod
    def default(cls) -> Paths:
        return cls(Path(os.environ.get("DEADLOCK_DATA_DIR", "data")).resolve())

    @property
    def assets(self) -> Path:
        return self.root / "assets"

    @property
    def history_cache(self) -> Path:
        return self.root / "cache" / "history"

    @property
    def raw(self) -> Path:
        return self.root / "raw"

    @property
    def tables(self) -> Path:
        return self.root / "tables"

    @property
    def reports(self) -> Path:
        return self.root / "reports"

    @property
    def leaderboard(self) -> Path:
        return self.root / "leaderboard.parquet"

    @property
    def discovered(self) -> Path:
        return self.root / "discovered_matches.parquet"

    @property
    def failed_downloads(self) -> Path:
        return self.root / "failed_downloads.json"

    def raw_file(self, match_id: int) -> Path:
        return self.raw / str(match_id // 1_000_000) / f"{match_id}.json.gz"

    def table_dir(self, name: str) -> Path:
        return self.tables / name
