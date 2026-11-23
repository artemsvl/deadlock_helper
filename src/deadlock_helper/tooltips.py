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


# ---------------------------------------------------------------------- hero abilities
_LEAD_NUM = re.compile(r"^\s*(-?\d+(?:\.\d+)?)")
ABILITY_HEADER_PROPS = ("AbilityCooldown", "AbilityCharges", "AbilityDuration", "AbilityCastRange", "Radius", "AbilityChannelTime")
UPGRADE_COSTS = (1, 2, 5)  # ability points per upgrade tier


def _ability_stat(prop: dict[str, Any]) -> list[str] | None:
    """Like _stat, but values may carry units ("13m") and negative/disabled values are skipped."""
    label = prop.get("label")
    m = _LEAD_NUM.match(str(prop.get("value") or ""))
    if not label or not m:
        return None
    n = float(m.group(1))
    if n == 0 or (prop.get("disable_value") is not None and str(prop.get("value")) == str(prop.get("disable_value"))) or n < 0 and "Cooldown" in label:
        return None
    return [f"{n:g}{prop.get('postfix') or ''}", label]


def ability_tooltip(ability: dict[str, Any]) -> dict[str, Any]:
    """Name-independent tooltip for a hero ability: summary, description sections with their key values,
    base stats (cooldown, charges, range...) and the three upgrade tiers."""
    props = ability.get("properties") or {}
    desc = ability.get("description") or {}
    sections = []
    for sec in (ability.get("tooltip_details") or {}).get("info_sections") or []:
        stats = []
        for block in sec.get("properties_block") or []:
            prefix = plain(block.get("loc_string")).rstrip(":").strip()
            for p in block.get("properties") or []:
                key = p.get("important_property")
                if key and (st := _ability_stat(props.get(key) or {})) is not None:
                    stats.append([st[0], f"{prefix}: {st[1]}" if prefix else st[1]])
                elif p.get("status_effect_name") and (st := _ability_stat(props.get(p.get("status_effect_value")) or {})) is not None:
                    stats.append([st[0], p["status_effect_name"]])
        text = plain(sec.get("loc_string"))
        if text or stats:
            sections.append({"text": text, "stats": stats})
    if not sections and desc.get("desc"):
        sections.append({"text": plain(desc["desc"]), "stats": []})
    header = [st for k in ABILITY_HEADER_PROPS if (st := _ability_stat(props.get(k) or {})) is not None]
    upgrades = []
    for i, up in enumerate((ability.get("upgrades") or [])[:3]):
        text = plain(desc.get(f"t{i + 1}_desc"))
        if not text:
            parts = []
            for pu in up.get("property_upgrades") or []:
                prop = props.get(pu.get("name")) or {}
                label = prop.get("label") or pu.get("name")
                bonus = str(pu.get("bonus"))
                if pu.get("upgrade_type") == "EAddToScale":
                    parts.append(f"+{bonus} spirit scaling on {label}")
                else:
                    sign = "" if bonus.startswith("-") else "+"
                    unit = "" if bonus[-1:].isalpha() else (prop.get("postfix") or "")  # "15m" already has its unit
                    parts.append(f"{sign}{bonus}{unit} {label}")
            text = ", ".join(parts)
        upgrades.append({"tier": i + 1, "cost": UPGRADE_COSTS[i], "text": text})
    return {"quip": plain(desc.get("quip")), "header": header, "sections": sections, "upgrades": upgrades}
