"""Turn a structured match review into short written coaching with Claude.

The numbers all come from review.py; the model only selects, explains and phrases them,
using docs/game-knowledge.md for mechanics. Results are cached on disk per review.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import anthropic

from .config import Paths, anthropic_api_key, setting

MODEL = "claude-opus-5-5"
# model id -> (name, note) for the Settings page; prices per million input/output tokens
MODELS = {
    "claude-opus-5-5": ("Claude Opus 5.5", "Best reviews. $4 / $20 per million tokens."),
    "claude-sonnet-5-5": ("Claude Sonnet 5.5", "Close to Opus at half the price. $2 / $10 per million tokens."),
    "claude-haiku-5-5": ("Claude Haiku 5.5", "Cheapest and fastest, shallower reviews. $0.10 / $0.50 per million tokens."),
}
NO_KEY = "No Claude API key yet. Add one under Settings to get written reviews."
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
- "median" is leaderboard-level play, so most numbers will be below it. "peer_median" is
  the median of players at the player's own level (people they get matched with). Prioritise
  gaps where they are also behind their own level: those are the most fixable. Use the peer
  value as the realistic next target and the top value as the long-term one.
- Movement and style metrics (verdict "style") are context, not mistakes.
- Times in the JSON are in seconds; write them as mm:ss.
- Keep it under 400 words. Plain, direct language; address the player as "you".
"""


def available() -> bool:
    return anthropic_api_key() is not None


def model() -> str:
    m = setting("coach_model")
    return m if m in MODELS else MODEL


def _request(model_id: str) -> dict[str, Any]:
    """Model-specific request options. Server-side refusal fallbacks exist for Opus and Sonnet,
    not Haiku."""
    if model_id.startswith("claude-haiku"):
        return {}
    return {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}


def check_key(key: str | None = None, model_id: str | None = None) -> str:
    """Validate a key (default: the saved one) with a free token count. Returns a short message;
    raises CoachError when it doesn't work."""
    key = key or anthropic_api_key()
    if not key:
        raise CoachError(NO_KEY)
    model_id = model_id or model()
    try:
        anthropic.Anthropic(api_key=key, max_retries=1, timeout=20).messages.count_tokens(
            model=model_id, messages=[{"role": "user", "content": "ping"}])
    except anthropic.AuthenticationError as e:
        raise CoachError("The Claude API rejected this key.") from e
    except anthropic.PermissionDeniedError as e:
        raise CoachError(f"This key can't use {MODELS.get(model_id, (model_id,))[0]}.") from e
    except anthropic.NotFoundError as e:
        raise CoachError(f"{model_id} isn't available to this key.") from e
    except anthropic.APIStatusError as e:
        raise CoachError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise CoachError("Couldn't reach the Claude API. Check the connection.") from e
    return f"The key works with {MODELS.get(model_id, (model_id,))[0]}."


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
        raise CoachError(NO_KEY)

    payload = json.dumps(_compact(review), default=str, separators=(",", ":"))
    text = _ask(INSTRUCTIONS, f"Review this match:\n\n{payload}")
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
        {k: c.get(k) for k in ("label", "group", "value", "median", "p25", "p75", "percentile", "verdict", "why", "unit",
                               "peer_median", "peer_verdict")}
        for c in review["comparisons"] if c.get("verdict")
    ]
    return r(out)


PATTERN_INSTRUCTIONS = """You are a Deadlock coach looking at a player's recent games as a whole.

You get a JSON summary across their games: measures where they were below leaderboard
players on the same hero in most games ("recurring"), measures where they were strong,
death habits, core items they keep skipping, and how they usually rank inside their own
lobby. Game mechanics are described in the reference below.

Write a short training plan in Markdown:

## The pattern
Two or three sentences: what keeps happening across these games.

## Focus for the next games
Exactly three focus points, most important first. For each: a bold one-line heading, the
evidence across games (e.g. "in 7 of 9 games"), why it matters in Deadlock (one mechanic),
and one concrete habit or drill to practise. Prefer habits that fix several measures at once.

## Keep doing
One or two bullets, only if the data shows real strengths.

Rules:
- Use only numbers in the JSON. Don't invent stats.
- "benchmark" is leaderboard-level play. "peer_benchmark" is the median of players at their
  own level (people they get matched with) and "peer_flagged" counts games below that level;
  lobby ranks show where they finish among the 12 players. Focus on what is behind their own
  level first: that is realistic now. Use the top benchmark as the long-term target.
- Times are seconds in the JSON; write them as mm:ss.
- Under 350 words. Plain, direct, address the player as "you".
"""


def _patterns_cache(paths: Paths, account_id: int, summary: dict[str, Any], hero: str | None) -> Path:
    ids = ",".join(str(g["match_id"]) for g in summary.get("recent", []))
    digest = hashlib.sha256(ids.encode()).hexdigest()[:12]
    return paths.root / "cache" / "reviews" / f"patterns_{account_id}_{hero or 'all'}_{digest}.md"


def cached_patterns(paths: Paths, account_id: int, summary: dict[str, Any], hero: str | None) -> str | None:
    p = _patterns_cache(paths, account_id, summary, hero)
    return p.read_text() if p.exists() else None


def write_patterns(paths: Paths, account_id: int, summary: dict[str, Any], hero: str | None, refresh: bool = False) -> str:
    """Written training plan for a patterns summary; cached per account, hero and set of games."""
    if not refresh and (text := cached_patterns(paths, account_id, summary, hero)) is not None:
        return text
    if not available():
        raise CoachError(NO_KEY)
    compact = {k: v for k, v in summary.items() if k not in ("metrics",)}
    for key in ("recurring", "strengths"):
        compact[key] = [{k: v for k, v in m.items() if k != "per_game"} for m in summary.get(key, [])]
    text = _ask(PATTERN_INSTRUCTIONS, f"Summary of my recent games:\n\n{json.dumps(_compact_any(compact), default=str, separators=(',', ':'))}")
    path = _patterns_cache(paths, account_id, summary, hero)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return text


def _compact_any(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 3)
    if isinstance(v, dict):
        return {k: _compact_any(x) for k, x in v.items() if k not in ("item_id", "build_id", "index", "hero_id")}
    if isinstance(v, list):
        return [_compact_any(x) for x in v]
    return v


def _ask(instructions: str, content: str) -> str:
    system = [
        {"type": "text", "text": instructions},
        {"type": "text", "text": "# Game reference\n\n" + KNOWLEDGE.read_text(), "cache_control": {"type": "ephemeral"}},
    ]
    client = anthropic.Anthropic(api_key=anthropic_api_key())
    model_id = model()
    try:
        response = client.beta.messages.create(
            model=model_id,
            max_tokens=16000,
            **_request(model_id),
            output_config={"effort": "high"},
            system=system,
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.AuthenticationError as e:
        raise CoachError("The Claude API rejected the saved key. Check it under Settings.") from e
    except anthropic.RateLimitError as e:
        raise CoachError("Claude API rate limit reached. Try again in a minute.") from e
    except anthropic.APIStatusError as e:
        raise CoachError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise CoachError("Couldn't reach the Claude API. Check the connection.") from e
    if response.stop_reason == "refusal":
        raise CoachError("Claude declined to write this.")
    text = "\n".join(b.text for b in response.content if b.type == "text").strip()
    if not text:
        raise CoachError("Claude returned an empty response.")
    return text
