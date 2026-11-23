"""Item tooltips in the game's shape: sections (innate / passive / active), each with its
description as plain text and its stat lines. The game's own description HTML (highlight
spans, inline SVG icons) is reduced to text here, so the web UI never injects third-party HTML."""

from __future__ import annotations

import html
import re
from typing import Any

_SVG = re.compile(r"<svg\b.*?</svg>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_TOKEN = re.compile(r"\{[^}]*\}")


def plain(text: str | None) -> str:
    if not text:
        return ""
    text = _SVG.sub(" ", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = _TAG.sub("", text)
    text = html.unescape(text)
    text = _TOKEN.sub("", text)
    return "\n".join(_SPACE.sub(" ", line).strip() for line in text.splitlines()).strip()


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _stat(prop: dict[str, Any]) -> list[str] | None:
    """[value, label] for one property, or None when it has nothing to show."""
    label = prop.get("label") or prop.get("postvalue_label")
    n = _number(prop.get("value"))
    if not label or n is None or n == 0 or (prop.get("disable_value") is not None and str(prop.get("value")) == str(prop.get("disable_value"))):
        return None
    shown = f"{n:g}"
    if "{s:sign}" in (prop.get("prefix") or "") and n > 0:
        shown = "+" + shown
    shown += prop.get("postfix") or ""
    return [shown, label]


def item_tooltip(item: dict[str, Any]) -> dict[str, Any]:
    props = item.get("properties") or {}
    sections = []
    for sec in item.get("tooltip_sections") or []:
        text, stats, important = [], [], []
        for attr in sec.get("section_attributes") or []:
            if attr.get("loc_string"):
                text.append(plain(attr["loc_string"]))
            for key in attr.get("important_properties") or []:
                if (st := _stat(props.get(key) or {})) is not None:
                    important.append(st)
            for key in (attr.get("properties") or []) + (attr.get("elevated_properties") or []):
                if (st := _stat(props.get(key) or {})) is not None:
                    stats.append(st)
        if text or stats or important:
            sections.append({"type": sec.get("section_type") or "", "text": " ".join(t for t in text if t),
                             "important": important, "stats": stats})
    if not sections:
        desc = item.get("description")
        desc = desc.get("desc") if isinstance(desc, dict) else desc
        if desc:
            sections.append({"type": item.get("activation") or "", "text": plain(desc), "important": [], "stats": []})
    return {"activation": item.get("activation"), "sections": sections}
