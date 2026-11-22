"""Turn a structured match review into short written coaching with Claude.

The numbers all come from review.py; the model only selects, explains and phrases them,
using docs/game-knowledge.md for mechanics. Results are cached on disk per review.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anthropic

from .config import Paths, anthropic_api_key

MODEL = "claude-opus-5-5"
KNOWLEDGE = Path(__file__).resolve().parents[2] / "docs" / "game-knowledge.md"

INSTRUCTIONS = """You are a Deadlock coach reviewing one of a player's matches.

You get a JSON review: the player's numbers compared with leaderboard players on the same
hero (and, when available, the same playstyle), their deaths with context, their items
compared with that playstyle's core build, items top players buy more against this enemy
team, and the damage they took. Game mechanics are described in the reference below.

Write the review in Markdown, in this shape:

## Summary
Two sentences: how the game went and the single most important pattern.

## What to change
The three changes that would help most, most important first. For each: a bold one-line
heading, then what happened (with the player's numbers next to the benchmark), why it
matters in Deadlock (one mechanic from the reference), and one concrete thing to do next
game. Cite moments as mm:ss so the player can open them in the replay.

## What went well
One or two short bullets, only if the data supports them.

## Build notes
Two or three bullets on items: skipped or late core items, counter-items against this
enemy team, and resist items versus the damage type they took.

Rules:
- Use only numbers that appear in the JSON. Don't invent stats, items or events.
- The benchmark is leaderboard-level play, so most numbers will be below it. Prioritise
  the biggest, most fixable gaps instead of listing every shortfall.
- Movement and style metrics (verdict "style") are context, not mistakes.
- Times in the JSON are in seconds; write them as mm:ss.
- Keep it under 400 words. Plain, direct language; address the player as "you".
"""


def available() -> bool:
    return anthropic_api_key() is not None


def _cache_path(paths: Paths, review: dict[str, Any]) -> Path:
    m, a = review["match"]["match_id"], review["player"]["account_id"]
    return paths.root / "cache" / "reviews" / f"{m}_{a}.md"


def cached(paths: Paths, review: dict[str, Any]) -> str | None:
    path = _cache_path(paths, review)
    return path.read_text() if path.exists() else None


class CoachError(Exception):
    pass


def write_review(paths: Paths, review: dict[str, Any], refresh: bool = False) -> str:
    """Written review for a structured review dict; cached per match and account."""
    if not refresh and (text := cached(paths, review)) is not None:
        return text
    if not available():
        raise CoachError("ANTHROPIC_API_KEY is not set. Add it to .env to get written reviews.")

    system = [
        {"type": "text", "text": INSTRUCTIONS},
        # stable across requests: cache the instructions + game reference prefix
        {"type": "text", "text": "# Game reference\n\n" + KNOWLEDGE.read_text(), "cache_control": {"type": "ephemeral"}},
    ]
    payload = json.dumps(_compact(review), default=str, separators=(",", ":"))
    client = anthropic.Anthropic()
    try:
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "high"},
            system=system,
            messages=[{"role": "user", "content": f"Review this match:\n\n{payload}"}],
        )
    except anthropic.AuthenticationError as e:
        raise CoachError("The Claude API rejected the key in ANTHROPIC_API_KEY.") from e
    except anthropic.RateLimitError as e:
        raise CoachError("Claude API rate limit reached. Try again in a minute.") from e
    except anthropic.APIStatusError as e:
        raise CoachError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise CoachError("Couldn't reach the Claude API. Check the connection.") from e

    if response.stop_reason == "refusal":
        raise CoachError("Claude declined to write this review.")
    text = "\n".join(b.text for b in response.content if b.type == "text").strip()
    if not text:
        raise CoachError("Claude returned an empty review.")
    path = _cache_path(paths, review)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return text


def _compact(review: dict[str, Any]) -> dict[str, Any]:
    """Drop fields the model doesn't need and round numbers to keep the prompt small."""

    def r(v: Any) -> Any:
        if isinstance(v, float):
            return round(v, 3)
        if isinstance(v, dict):
            return {k: r(x) for k, x in v.items() if k not in ("item_id", "build_id", "index")}
        if isinstance(v, list):
            return [r(x) for x in v]
        return v

    out = dict(review)
    out["comparisons"] = [
        {k: c.get(k) for k in ("label", "group", "value", "median", "p25", "p75", "percentile", "verdict", "why", "unit")}
        for c in review["comparisons"] if c.get("verdict")
    ]
    return r(out)
