"""Paths, endpoints and tunable constants."""

from __future__ import annotations

import json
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


# ---------------------------------------------------------------- settings
# Saved from the app's Settings page into <data dir>/settings.json (kept out of packs and git).
# A saved value wins over the environment / .env, so what the page shows is what's used.
SETTINGS_FILE = "settings.json"
SETTINGS_ENV = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "deadlock_api_key": "DEADLOCK_API_KEY",
    "account_id": "DEADLOCK_ACCOUNT_ID",
    "cache_mb": "DEADLOCK_CACHE_MB",
    "coach_model": "DEADLOCK_COACH_MODEL",
}
_settings_path: Path | None = None
_settings_cache: tuple[float, dict[str, str]] | None = None


def use_settings(root: Path) -> None:
    """Read and write settings in this data dir (the CLI and the server call this)."""
    global _settings_path, _settings_cache
    _settings_path, _settings_cache = Path(root) / SETTINGS_FILE, None


def settings_path() -> Path:
    return _settings_path or Path(os.environ.get("DEADLOCK_DATA_DIR", "data")).resolve() / SETTINGS_FILE


def saved_settings() -> dict[str, str]:
    global _settings_cache
    f = settings_path()
    try:
        mtime = f.stat().st_mtime
    except OSError:
        return {}
    if _settings_cache is None or _settings_cache[0] != mtime:
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            data = {}
        _settings_cache = (mtime, {k: str(v) for k, v in data.items() if k in SETTINGS_ENV and v not in (None, "")})
    return dict(_settings_cache[1])


def setting(name: str) -> str | None:
    """A saved setting, else its environment variable, else None."""
    return saved_settings().get(name) or os.environ.get(SETTINGS_ENV[name], "").strip() or None


def setting_source(name: str) -> str | None:
    if name in saved_settings():
        return "settings"
    return "env" if os.environ.get(SETTINGS_ENV[name], "").strip() else None


def save_settings(changes: dict[str, str | None]) -> None:
    """Merge `changes` into settings.json; None or "" removes a setting. Owner-only file."""
    unknown = set(changes) - set(SETTINGS_ENV)
    if unknown:
        raise KeyError(f"unknown settings: {sorted(unknown)}")
    current = saved_settings()
    for k, v in changes.items():
        if v in (None, ""):
            current.pop(k, None)
        else:
            current[k] = str(v)
    f = settings_path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(current, fh, indent=1)
    os.replace(tmp, f)


def api_key() -> str | None:
    """Optional deadlock-api.com key (higher rate limits). Never required."""
    return setting("deadlock_api_key")


def anthropic_api_key() -> str | None:
    """Claude API key for written reviews. Optional."""
    return setting("anthropic_api_key")


def my_account_id() -> int | None:
    value = setting("account_id") or ""
    return int(value) if value.isdigit() else None


DEFAULT_CACHE_MB = 500


def cache_limit_mb() -> int:
    value = setting("cache_mb") or ""
    return int(value) if value.isdigit() else DEFAULT_CACHE_MB


def cache_limit_bytes() -> int:
    """Lite mode: downloaded matches beyond this size are evicted, oldest-opened first."""
    return cache_limit_mb() * 1_000_000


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

    @property
    def local(self) -> Path:
        """Your own games outside the benchmark, built on demand (see userdata.py)."""
        return self.root / "local"

    def local_table_dir(self, name: str) -> Path:
        return self.local / "tables" / name

    @property
    def pack_manifest(self) -> Path:
        """Written by `deadlock-helper sync`: this data dir holds a benchmark pack (lite mode)."""
        return self.root / "pack.json"

    @property
    def lite(self) -> bool:
        return self.pack_manifest.exists()

    @property
    def heat_grids(self) -> Path:
        return self.root / "heat_grids.parquet"
