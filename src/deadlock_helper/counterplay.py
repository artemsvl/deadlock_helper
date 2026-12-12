"""Counter-itemization ("buy vs buy"): what the enemy does to you, and which items answer it.

Two kinds of signal, both from the match's own damage matrix (`sources` table) and purchases:

- **Threats** measured per player-game: time spent stunned/silenced/slept, how much the enemy
  team heals, the spirit/bullet split of damage taken, and how much of *your* damage the
  enemy's spirit or bullet resist absorbed. Each threat has an answer: an item group tagged
  from item properties (so it survives renames), e.g. status resist / Unstoppable / Counterspell
  against crowd control, anti-heal against healing, spirit shred against stacked spirit resist.
- **Item -> item responses**: after an enemy buys item X, which items players buy more often
  than players of the same hero in games without X (pooled across heroes, time-aware: only
  purchases after X count, and games without X are cut at the typical time X appears).

All of it is descriptive. Buying the answer also lowers the measured threat (status resist
shortens stuns), so threat-level splits understate how often answers are bought, and
"win rate with the answer" is confounded by being ahead.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import polars as pl

from .assets import other_mode_item
from .stats import wilson

HARD_CC = ("Stun", "Silence", "Sleep", "Root", "Tether", "Disarm")
CC_PREFIX = "Citadel_Graph_CrowdControl_"
MIT_PREFIX = "Citadel_Graph_Mitigation_"
HIGH_Q = 0.75  # "high" threat = top quarter of all player-games
MIN_RESIST_BASE = 3000  # damage (dealt + absorbed) needed before a resisted share means anything
OTHER_MIN_DIFF, OTHER_MIN_Z = 0.03, 3.0  # other counter items shown when they rise by 3+ points, clearly
ANSWER_MIN_DIFF, ANSWER_MIN_Z = 0.01, 2.5  # an answer "rises" when held 1+ point more often, clearly (same hero)
RESPONSE_WINDOW_S = 480  # item -> item: purchases within 8 minutes of the trigger
MIN_SHARE_DEALT = 0.35  # spirit (bullet) shred only matters if that is a real part of your damage


# ---------------------------------------------------------------------- item tags
TAG_LABELS = {
    "anti_cc": "Status resist / cleanse",
    "anti_heal": "Anti-heal",
    "spirit_resist": "Spirit resist",
    "bullet_resist": "Bullet resist",
    "spirit_shred": "Spirit resist reduction",
    "bullet_shred": "Bullet resist reduction",
    "slow_resist": "Slow resist",
    "hard_cc": "Stun / silence / freeze",
    "lifesteal": "Lifesteal",
    "barrier": "Barrier",
    "healing": "Healing",
    "melee": "Melee resist / parry",
}
# Effects with no telling numeric property, by class name (checked against deadlock.wiki, Nov 2026).
# Reactive Barrier triggers on stun/sleep/silence/chain; Dispel Magic (was Debuff Remover) cleanses
# non-ultimate debuffs; Divine Barrier is the only shop item that also cleanses ultimate debuffs.
ANTI_CC_CLASSES = {"upgrade_unstoppable", "upgrade_debuff_reducer", "upgrade_reduce_debuff_duration",
                   "upgrade_auto_cleanse", "upgrade_divine_barrier", "upgrade_vex_barrier"}
HEAL_PROPS = ("HealAmount", "Regeneration", "TotalHealthRegen", "HealPercentAmount", "HealingPerCast", "LifestrikeHeal",
              "LifestrikeHealPercent", "HealOnActivate", "HealPerStack", "HealthStealPctHero", "ParrySuccessHealPercentage")
# Cursed Relic (was Curse): silence + disarm; Silence Wave; Disarming Hex.
HARD_CC_CLASSES = {"upgrade_glitch", "upgrade_targeted_silence", "upgrade_greater_withering_whip"}


def _num(item: dict[str, Any], key: str) -> float:
    prop = (item.get("properties") or {}).get(key)
    value = prop.get("value") if isinstance(prop, dict) else prop
    try:
        return float(str(value).rstrip("ms%"))
    except (TypeError, ValueError):
        return 0.0


def tag_item(item: dict[str, Any]) -> set[str]:
    n = lambda k: _num(item, k)  # noqa: E731
    tags: set[str] = set()
    if n("StatusResistancePercent") > 0 or n("SpellParryDuration") > 0 or n("StatusImmuneDuration") > 0 \
            or item.get("class_name") in ANTI_CC_CLASSES:
        tags.add("anti_cc")
    # Cheat Death's heal penalty applies to its owner, not to enemies
    if (n("HealAmpReceivePenaltyPercent") < 0 or n("HealAmpRegenPenaltyPercent") < 0) and n("DeathImmunityDuration") <= 0:
        tags.add("anti_heal")
    if n("TechArmorDamageReduction") < 0 or n("MagicResistReduction") < 0:
        tags.add("spirit_shred")
    if n("BulletArmorReduction") < 0 or n("BulletResistReduction") < 0:
        tags.add("bullet_shred")
    if n("TechResist") > 0 and "spirit_shred" not in tags:
        tags.add("spirit_resist")
    if (n("BulletResist") > 0 or n("BulletResistPerStack") > 0) and "bullet_shred" not in tags:
        tags.add("bullet_resist")
    if n("SlowResistancePercent") > 0:
        tags.add("slow_resist")
    if any(n(k) > 0 for k in ("StunDuration", "SilenceDuration", "FreezeDuration", "DazeDuration", "TetherDuration")) \
            or item.get("class_name") in HARD_CC_CLASSES:
        tags.add("hard_cc")
    if n("BulletLifestealPercent") > 0 or n("AbilityLifestealPercentHero") > 0:
        tags.add("lifesteal")
    if n("CombatBarrier") > 0:
        tags.add("barrier")
    if "lifesteal" in tags or any(n(k) > 0 for k in HEAL_PROPS):
        tags.add("healing")
    return tags


def item_tags(raw_items: list[dict[str, Any]]) -> dict[int, set[str]]:
    return {i["id"]: t for i in raw_items
            if i.get("type") == "upgrade" and i.get("shopable") and not i.get("disabled") and not other_mode_item(i) and (t := tag_item(i))}


# ---------------------------------------------------------------------- threats
@dataclass(frozen=True)
class Threat:
    key: str
    label: str  # what the enemy does
    measure: str  # exposure column
    unit: str  # "s/10min", "per_min", "pct"
    answer: str  # item tag that answers it
    advice: str
    eligible: str | None = None  # only players where this column is true (e.g. spirit damage dealers)


THREATS = [
    Threat("cc", "Stuns, silences and sleeps", "enemy_cc_per10", "s/10min", "anti_cc",
           "Debuff Reducer / status resist shortens them; Reactive Barrier pays off when you get stunned. "
           "Dispel Magic can't be cast while stunned or slept and doesn't remove ultimates, so against "
           "big stun ults (Seven, Lash, Dynamo, Bebop) pre-empt with Unstoppable; Divine Barrier is the "
           "only item that cleanses an ally's ultimate debuff."),
    Threat("healing", "Enemy healing", "enemy_heal_per_min", "per_min", "anti_heal",
           "Anti-heal (Healbane 35%, Toxic Bullets 40%, Inhibitor 40%, Decay 55%, Spirit Burn 70%). The same item "
           "from two teammates doesn't stack (Healbane partly does), different ones multiply, so spread them. "
           "Buy it before the healing snowballs, not after the second fight they heal through."),
    Threat("spirit_in", "Enemy damage is mostly spirit", "enemy_spirit_share", "pct", "spirit_resist",
           "Spirit resist (Spirit Shielding, Spirit Resilience, Witchmail, Spellbreaker) is worth more than bullet "
           "resist against this team."),
    Threat("bullet_in", "Enemy damage is mostly bullets", "enemy_bullet_share", "pct", "bullet_resist",
           "Bullet resist first (Bullet Resilience, Metal Skin, Return Fire); Disarming Hex shuts a carry down."),
    Threat("melee", "Enemy damage has a lot of melee", "enemy_melee_share", "pct", "melee",
           "Parry their heavy melee (Rebuttal returns the damage); melee resist from Close Quarters, Point Blank or Juggernaut."),
    Threat("spirit_resisted", "Enemies stack spirit resist", "enemy_spirit_resist_items", "items", "spirit_shred",
           "Spirit resist reduction (Mystic Vulnerability → Escalating Exposure, Spirit Shredder, Spirit Snatch, "
           "Crippling Headshot) or lean on gun. Resist and shred subtract with no floor.",
           "spirit_dealer"),
    Threat("bullet_resisted", "Enemies stack bullet resist", "enemy_bullet_resist_items", "items", "bullet_shred",
           "Bullet resist reduction (Hollow Point, Weakening/Crippling Headshot, Bullet Resist Shredder) or "
           "Armor Piercer, which ignores resist and barriers on proc; or lean on spirit.", "bullet_dealer"),
]
# What the same threat looked like for you personally (shown in reviews next to the team-level measure).
PERSONAL = {"cc": "hard_cc_per10", "spirit_in": "spirit_taken_share", "bullet_in": "bullet_taken_share", "melee": "melee_taken_share",
            "spirit_resisted": "spirit_resisted", "bullet_resisted": "bullet_resisted"}
RESIST_BY_S = 1200  # resist items counted if bought by 20:00
THREAT_BY_KEY = {t.key: t for t in THREATS}


def exposure(players: pl.DataFrame, sources: pl.DataFrame, damage: pl.DataFrame, durations: pl.DataFrame,
             purchases: pl.DataFrame, tags: dict[int, set[str]],
             resist_ids: tuple[list[int], list[int]] | None = None) -> pl.DataFrame:
    """One row per (match, player) with every threat measure.

    Threat columns (enemy_*) describe the enemy team, so the player's own answer items barely move them;
    the personal columns (hard_cc_per10, *_taken_share, *_resisted) are what happened to this player.
    players: match_id, player_slot, team. durations: match_id, duration_s. purchases: match_id, player_slot,
    item_id, bought_at_s. Works for the whole dataset or a single match."""
    pt = players.select("match_id", "player_slot", "team")
    d_side = pt.rename({"player_slot": "dealer_slot", "team": "dealer_team"})
    t_side = pt.rename({"player_slot": "target_slot", "team": "target_team"})
    src = sources.join(d_side, on=["match_id", "dealer_slot"]).join(t_side, on=["match_id", "target_slot"])
    enemy_src = src.filter(pl.col("dealer_team") != pl.col("target_team"))
    me = ["match_id", "player_slot"]

    cc = (enemy_src.filter((pl.col("stat") == "crowd_control") & pl.col("source").is_in([CC_PREFIX + c for c in HARD_CC]))
          .group_by(pl.col("match_id"), pl.col("target_slot").alias("player_slot"))
          .agg(hard_cc_s=pl.col("value").sum() / 1000))
    heal = (src.filter((pl.col("stat") == "healing") & (pl.col("dealer_team") == pl.col("target_team")))
            .group_by("match_id", pl.col("dealer_team").alias("heal_team")).agg(team_heal=pl.col("value").sum()))
    mit = (enemy_src.filter(pl.col("stat") == "mitigation")
           .group_by(pl.col("match_id"), pl.col("dealer_slot").alias("player_slot"))
           .agg(spirit_absorbed=pl.col("value").filter(pl.col("source") == MIT_PREFIX + "SpiritResist").sum(),
                bullet_absorbed=pl.col("value").filter(pl.col("source") == MIT_PREFIX + "BulletResist").sum()))
    dmg = (damage.filter(pl.col("stat") == "damage")
           .join(d_side, on=["match_id", "dealer_slot"]).join(t_side, on=["match_id", "target_slot"])
           .filter(pl.col("dealer_team") != pl.col("target_team")))
    spirit = pl.col("source_kind").is_in(["ability", "item"])
    bullet = pl.col("source_kind") == "bullet"
    melee = pl.col("source_kind") == "melee"
    dealt = dmg.group_by(pl.col("match_id"), pl.col("dealer_slot").alias("player_slot")).agg(
        spirit_dealt=pl.col("value").filter(spirit).sum(), bullet_dealt=pl.col("value").filter(bullet).sum(),
        melee_dealt=pl.col("value").filter(melee).sum(), all_dealt=pl.col("value").sum())
    taken = dmg.group_by(pl.col("match_id"), pl.col("target_slot").alias("player_slot")).agg(
        spirit_taken=pl.col("value").filter(spirit).sum(), bullet_taken=pl.col("value").filter(bullet).sum(),
        melee_taken=pl.col("value").filter(melee).sum())

    team_n = pt.group_by("match_id", "team").agg(team_n=pl.len())
    team_cc = (enemy_src.filter((pl.col("stat") == "crowd_control") & pl.col("source").is_in([CC_PREFIX + c for c in HARD_CC]))
               .group_by("match_id", pl.col("target_team").alias("team")).agg(team_cc_s=pl.col("value").sum() / 1000))
    by_dealer_team = dmg.group_by("match_id", pl.col("dealer_team").alias("team")).agg(
        t_spirit=pl.col("value").filter(spirit).sum(), t_bullet=pl.col("value").filter(bullet).sum(),
        t_melee=pl.col("value").filter(melee).sum())
    if resist_ids is not None:
        sr_ids, br_ids = resist_ids
    else:
        sr_ids = [i for i, t in tags.items() if "spirit_resist" in t]
        br_ids = [i for i, t in tags.items() if "bullet_resist" in t]
    resist = (purchases.filter(pl.col("bought_at_s") <= RESIST_BY_S).join(pt, on=me)
              .group_by("match_id", "team").agg(t_sr_items=pl.col("item_id").is_in(sr_ids).sum(),
                                                t_br_items=pl.col("item_id").is_in(br_ids).sum()))
    enemy_of = lambda f: f.with_columns((pl.lit(1, pl.UInt8) - pl.col("team")).alias("team"))  # noqa: E731
    out = (pt.join(durations.select("match_id", "duration_s"), on="match_id")
           .join(cc, on=me, how="left").join(mit, on=me, how="left").join(dealt, on=me, how="left").join(taken, on=me, how="left")
           .join(heal, left_on=["match_id", pl.lit(1, pl.UInt8) - pl.col("team")], right_on=["match_id", "heal_team"], how="left")
           .join(team_cc, on=["match_id", "team"], how="left").join(team_n, on=["match_id", "team"], how="left")
           .join(enemy_of(by_dealer_team), on=["match_id", "team"], how="left")
           .join(enemy_of(resist), on=["match_id", "team"], how="left")
           .with_columns(pl.col(c).fill_null(0) for c in ("hard_cc_s", "spirit_absorbed", "bullet_absorbed", "spirit_dealt",
                                                          "bullet_dealt", "melee_dealt", "all_dealt", "spirit_taken", "bullet_taken",
                                                          "melee_taken", "team_heal", "team_cc_s", "t_spirit", "t_bullet", "t_melee",
                                                          "t_sr_items", "t_br_items")))
    minutes = pl.col("duration_s").cast(pl.Float64) / 60
    taken_all = pl.col("spirit_taken") + pl.col("bullet_taken") + pl.col("melee_taken")
    sp_base = pl.col("spirit_absorbed") + pl.col("spirit_dealt")
    bu_base = pl.col("bullet_absorbed") + pl.col("bullet_dealt")
    enemy_all = pl.col("t_spirit") + pl.col("t_bullet") + pl.col("t_melee")
    return out.with_columns(
        enemy_cc_per10=pl.col("team_cc_s") / pl.col("team_n") / minutes * 10,
        enemy_spirit_share=pl.when(enemy_all > 0).then(pl.col("t_spirit") / enemy_all),
        enemy_bullet_share=pl.when(enemy_all > 0).then(pl.col("t_bullet") / enemy_all),
        enemy_melee_share=pl.when(enemy_all > 0).then(pl.col("t_melee") / enemy_all),
        enemy_spirit_resist_items=pl.col("t_sr_items").cast(pl.Float64),
        enemy_bullet_resist_items=pl.col("t_br_items").cast(pl.Float64),
        hard_cc_per10=pl.col("hard_cc_s") / minutes * 10,
        enemy_heal_per_min=pl.col("team_heal") / minutes,
        spirit_taken_share=pl.when(taken_all > 0).then(pl.col("spirit_taken") / taken_all),
        bullet_taken_share=pl.when(taken_all > 0).then(pl.col("bullet_taken") / taken_all),
        melee_taken_share=pl.when(taken_all > 0).then(pl.col("melee_taken") / taken_all),
        spirit_resisted=pl.when(sp_base >= MIN_RESIST_BASE).then(pl.col("spirit_absorbed") / sp_base),
        bullet_resisted=pl.when(bu_base >= MIN_RESIST_BASE).then(pl.col("bullet_absorbed") / bu_base),
        spirit_dealer=(pl.col("spirit_dealt") >= MIN_SHARE_DEALT * pl.col("all_dealt")) & (pl.col("all_dealt") > 0),
        bullet_dealer=(pl.col("bullet_dealt") >= MIN_SHARE_DEALT * pl.col("all_dealt")) & (pl.col("all_dealt") > 0),
    ).drop("team_heal", "team_cc_s", "team_n", "t_spirit", "t_bullet", "t_melee", "t_sr_items", "t_br_items")


def _z(a: int, na: int, b: int, nb: int) -> tuple[float, float]:
    ra, rb = a / na, b / nb
    pooled = (a + b) / (na + nb)
    se = math.sqrt(max(pooled * (1 - pooled), 1e-9) * (1 / na + 1 / nb))
    return ra - rb, (ra - rb) / se


def _pooled_diff(groups: list[tuple[int, int, int, int]]) -> tuple[float, float]:
    """Hero-stratified difference in rates (Mantel-Haenszel weights) and its z-score.

    groups: (hits_with, n_with, hits_without, n_without) per hero."""
    num = den = var = 0.0
    for a, na, b, nb in groups:
        if na == 0 or nb == 0:
            continue
        w = na * nb / (na + nb)
        ra, rb = a / na, b / nb
        num += w * (ra - rb)
        den += w
        p = (a + b) / (na + nb)
        var += w * w * max(p * (1 - p), 1e-9) * (1 / na + 1 / nb)
    if den == 0:
        return 0.0, 0.0
    return num / den, (num / den) / (math.sqrt(var) / den)


class Counterplay:
    """Benchmark-wide counter-itemization stats, built once per dataset version."""

    min_games = 25  # per-hero threat tables need this many high-exposure games, else all heroes are pooled

    def __init__(self, players: pl.DataFrame, purchases: pl.DataFrame, sources: pl.DataFrame, damage: pl.DataFrame,
                 matches: pl.DataFrame, tags: dict[int, set[str]], item_names: dict[int, str] | None = None,
                 item_slots: dict[int, str] | None = None):
        self.players = players  # match_id, player_slot, team, hero_id, won, top
        self.purchases = purchases  # match_id, player_slot, item_id, bought_at_s (first purchase)
        self.tags = tags
        self.item_names = item_names or {}
        self.id_by_name = {n: i for i, n in self.item_names.items() if n and i in (item_slots or {})}
        self.item_slots = item_slots or {}
        self._signals: dict[str, Any] | None = None
        self.durations = matches.select("match_id", "duration_s")
        from .counters import group_items, resolve

        self.resist_ids = (resolve(group_items("spirit_resisted"), self.id_by_name), resolve(group_items("bullet_resisted"), self.id_by_name))
        self.exp = exposure(players, sources, damage, matches, purchases, tags, self.resist_ids).join(
            players.select("match_id", "player_slot", "hero_id", "won", "top"), on=["match_id", "player_slot"])
        self.thresholds: dict[str, float] = {}
        for t in THREATS:
            col = self.exp
            if t.eligible:
                col = col.filter(pl.col(t.eligible))
            vals = col[t.measure].drop_nulls()
            self.thresholds[t.key] = float(vals.quantile(HIGH_Q)) if vals.len() else math.inf
        self._answer_first: dict[str, pl.DataFrame] = {}
        self._response_cache: dict[tuple, dict[str, Any]] = {}

    # ------------------------------------------------------------ helpers
    def tag_items(self, tag: str) -> list[int]:
        return [i for i, t in self.tags.items() if tag in t]

    def answer_ids(self, threat_key: str) -> list[int]:
        """The curated answer items for a threat (counters.py); item tags only when no rule exists."""
        from .counters import GROUPS, group_answers, resolve

        if threat_key in GROUPS:
            return resolve(group_answers(threat_key)[:7], self.id_by_name)
        return self.tag_items(THREAT_BY_KEY[threat_key].answer)

    @staticmethod
    def answer_label(threat_key: str) -> str:
        from .counters import GROUPS

        return GROUPS[threat_key][1] if threat_key in GROUPS else TAG_LABELS[THREAT_BY_KEY[threat_key].answer]

    def answer_first(self, threat_key: str) -> pl.DataFrame:
        """First purchase time of any answer item for this threat, per player-game."""
        if threat_key not in self._answer_first:
            ids = self.answer_ids(threat_key)
            self._answer_first[threat_key] = (self.purchases.filter(pl.col("item_id").is_in(ids))
                                       .group_by("match_id", "player_slot").agg(answer_s=pl.col("bought_at_s").min()))
        return self._answer_first[threat_key]

    def percentile(self, key: str, value: float | None) -> float | None:
        t = THREAT_BY_KEY[key]
        frame = self.exp.filter(pl.col(t.eligible)) if t.eligible else self.exp
        vals = frame[t.measure].drop_nulls().to_numpy()
        if value is None or not len(vals):
            return None
        return float((np.sum(vals < value) + 0.5 * np.sum(vals == value)) / len(vals))

    def share_below(self, key: str, value: float | None) -> float | None:
        """Share of games strictly below this value (what "more than X% of games" means; ties don't count)."""
        t = THREAT_BY_KEY[key]
        frame = self.exp.filter(pl.col(t.eligible)) if t.eligible else self.exp
        vals = frame[t.measure].drop_nulls().to_numpy()
        return None if value is None or not len(vals) else float(np.sum(vals < value) / len(vals))

    # ------------------------------------------------------------ threat -> answer
    def threat_answers(self, hero_id: int | None = None, top_only: bool = False) -> list[dict[str, Any]]:
        """Per threat: how often players buy the answer when the threat is high vs. otherwise,
        which answer items, how early, and the (confounded) win rate with and without it."""
        base = self.exp.filter(pl.col("top")) if top_only else self.exp
        out = []
        for t in THREATS:
            f = base.filter(pl.col(t.eligible)) if t.eligible else base
            f = f.filter(pl.col(t.measure).is_not_null()).with_columns(high=pl.col(t.measure) >= self.thresholds[t.key])
            scope = "all heroes"
            if hero_id is not None:
                fh = f.filter(pl.col("hero_id") == hero_id)
                if fh.filter(pl.col("high")).height >= self.min_games and fh.filter(~pl.col("high")).height >= self.min_games:
                    f, scope = fh, "this hero"
            f = f.join(self.answer_first(t.key), on=["match_id", "player_slot"], how="left").with_columns(
                answered=pl.col("answer_s").is_not_null())
            hi, lo = f.filter(pl.col("high")), f.filter(~pl.col("high"))
            row: dict[str, Any] = {"key": t.key, "label": t.label, "unit": t.unit, "answer": t.answer, "signals": self.signals().get(t.key),
                                   "answer_label": self.answer_label(t.key), "advice": t.advice, "scope": scope,
                                   "threshold": self.thresholds[t.key], "games_high": hi.height, "games_low": lo.height}
            if hi.height < 10 or lo.height < 10:
                out.append(row)
                continue
            groups = [(int(g.filter(pl.col("high"))["answered"].sum()), g.filter(pl.col("high")).height,
                       int(g.filter(~pl.col("high"))["answered"].sum()), g.filter(~pl.col("high")).height)
                      for _, g in f.group_by("hero_id")]
            diff, z = _pooled_diff(groups)
            hw, hn = int(hi.filter(pl.col("answered"))["won"].sum()), int(hi["answered"].sum())
            nw, nn = int(hi.filter(~pl.col("answered"))["won"].sum()), hi.height - hn
            row.update(
                rate_high=hn / hi.height, rate_low=float(lo["answered"].mean()), diff=diff, z=z,
                median_answer_s=float(hi["answer_s"].drop_nulls().median()) if hn else None,
                win_answered=hw / hn if hn else None, win_answered_ci=wilson(hw, hn) if hn else None, n_answered=hn,
                win_unanswered=nw / nn if nn else None, win_unanswered_ci=wilson(nw, nn) if nn else None, n_unanswered=nn,
                items=self._answer_items(t, hi, lo),
            )
            out.append(row)
        return out

    def _answer_items(self, t: Threat, hi: pl.DataFrame, lo: pl.DataFrame, limit: int = 8) -> list[dict[str, Any]]:
        """Each answer item: held when the threat is high vs otherwise, compared within each hero (a gun hero buys
        gun items anyway). Items that clearly rise come first, by how much; the rest are flagged `rises: False`."""
        ids = self.answer_ids(t.key)
        keys = ["match_id", "player_slot"]
        p = self.purchases.filter(pl.col("item_id").is_in(ids)).join(
            pl.concat([hi.select(*keys, "hero_id", "high"), lo.select(*keys, "hero_id", "high")]), on=keys)
        n_hero = pl.concat([hi.select("hero_id", "high"), lo.select("hero_id", "high")]).group_by("hero_id").agg(
            n_hi=pl.col("high").sum(), n_lo=(~pl.col("high")).sum())
        rows = []
        for i in ids:
            g = p.filter(pl.col("item_id") == i)
            per = (g.group_by("hero_id").agg(a=pl.col("high").sum(), b=(~pl.col("high")).sum())
                   .join(n_hero, on="hero_id", how="right").fill_null(0))
            groups = list(zip(per["a"].to_list(), per["n_hi"].to_list(), per["b"].to_list(), per["n_lo"].to_list()))
            diff, z = _pooled_diff(groups)
            hi_g = g.filter(pl.col("high"))
            rows.append({"item_id": i, "name": self.item_names.get(i), "rate_high": hi_g.height / max(hi.height, 1),
                         "rate_low": g.filter(~pl.col("high")).height / max(lo.height, 1), "diff": diff, "z": z,
                         "rises": diff >= ANSWER_MIN_DIFF and z >= ANSWER_MIN_Z,
                         "median_s": float(hi_g["bought_at_s"].median()) if hi_g.height else None})
        rows.sort(key=lambda r: (not r["rises"], -r["diff"]))
        return rows[:limit]

    # ------------------------------------------------------------ what brings each threat
    def signals(self, limit: int = 6) -> dict[str, Any]:
        """Per threat, the enemy items (bought by 20:00) and heroes most over-represented on enemy teams when
        the threat is high. Counted once per (match, receiving team)."""
        if self._signals is not None:
            return self._signals
        keys = ["match_id", "player_slot"]
        teams = self.players.select(*keys, "team", "hero_id")
        early = self.purchases.filter(pl.col("bought_at_s") <= RESIST_BY_S).join(teams, on=keys)
        team_items = early.select("match_id", pl.col("team").alias("buyer"), "item_id").unique()
        team_heroes = teams.select("match_id", pl.col("team").alias("buyer"), "hero_id").unique()
        out: dict[str, Any] = {}
        for t in THREATS:
            base = self.exp.filter(pl.col(t.eligible)) if t.eligible else self.exp
            sides = (base.filter(pl.col(t.measure).is_not_null())
                     .group_by("match_id", "team").agg(pl.col(t.measure).first())
                     .with_columns(high=pl.col(t.measure) >= self.thresholds[t.key],
                                   buyer=pl.lit(1, pl.UInt8) - pl.col("team")))
            n_hi, n_lo = int(sides["high"].sum()), int((~sides["high"]).sum())
            if n_hi < 10 or n_lo < 10:
                out[t.key] = {"items": [], "heroes": []}
                continue
            from .counters import group_items, resolve

            cand = resolve(group_items(t.key), self.id_by_name)

            def ranked(frame: pl.DataFrame, col: str) -> list[dict[str, Any]]:
                j = sides.select("match_id", "buyer", "high").join(frame, on=["match_id", "buyer"])
                agg = j.group_by(col).agg(hi=pl.col("high").sum(), lo=(~pl.col("high")).sum())
                rows = []
                for r in agg.iter_rows(named=True):
                    diff, z = _z(r["hi"], n_hi, r["lo"], n_lo)
                    if diff > 0.01 and z > 2:
                        rows.append({col: r[col], "rate_high": r["hi"] / n_hi, "rate_low": r["lo"] / n_lo, "diff": diff, "z": z})
                rows.sort(key=lambda r: -r["rate_high"])  # the ones you'll actually meet, among those that matter
                return rows[:limit]

            items = ranked(team_items.filter(pl.col("item_id").is_in(cand)), "item_id")
            for r in items:
                r["name"] = self.item_names.get(r["item_id"])
            out[t.key] = {"items": items, "heroes": self.hero_drivers(t.key)}
        self._signals = out
        return out

    # ------------------------------------------------------------ item -> item
    def responses(self, item_id: int, side: str = "enemy", hero_id: int | None = None, top_only: bool = False,
                  min_with: int = 30, limit: int = 15, window_s: int = RESPONSE_WINDOW_S) -> dict[str, Any]:
        """Items bought more often after `item_id` appears.

        side="enemy": an enemy bought `item_id`; responses are the player's own purchases (what to buy against it).
        side="self": the player bought `item_id`; responses are the enemy team's purchases (how they answer you).
        A response is a purchase within `window_s` after the trigger. Games without the trigger use the trigger's
        median time instead. Only games still running at the end of the window count, so long games (where
        everyone buys more) don't inflate one side. Rates are compared within each hero, then pooled."""
        key = (item_id, side, hero_id, top_only)
        if key in self._response_cache:
            return self._response_cache[key]
        pl_ = self.players.filter(pl.col("top")) if top_only else self.players
        if hero_id is not None:
            pl_ = pl_.filter(pl.col("hero_id") == hero_id)
        keys = ["match_id", "player_slot"]
        teams = self.players.select("match_id", "player_slot", "team")
        trig = self.purchases.filter(pl.col("item_id") == item_id).join(teams, on=keys)
        if side == "enemy":
            # earliest time any enemy of the player bought it
            t_first = trig.group_by("match_id", "team").agg(trigger_s=pl.col("bought_at_s").min())
            games = pl_.join(t_first, left_on=["match_id", pl.lit(1, pl.UInt8) - pl.col("team")], right_on=["match_id", "team"], how="left")
            resp = self.purchases.join(pl_.select(keys), on=keys)  # the player's own purchases
            resp = resp.select(*keys, "item_id", "bought_at_s")
        elif side == "self":
            t_first = trig.select(*keys, trigger_s="bought_at_s")
            games = pl_.join(t_first, on=keys, how="left")
            # enemies' purchases, attributed to the player (any enemy buying it counts once)
            enemy_buys = self.purchases.join(teams, on=keys).group_by("match_id", "team", "item_id").agg(bought_at_s=pl.col("bought_at_s").min())
            resp = pl_.select(*keys, "team").join(enemy_buys.rename({"team": "buyer_team"}), on="match_id").filter(
                pl.col("buyer_team") != pl.col("team")).select(*keys, "item_id", "bought_at_s")
        else:
            raise ValueError(f"unknown side {side!r}")
        dur = self.durations
        with_t0 = games.filter(pl.col("trigger_s").is_not_null())
        cut = float(with_t0["trigger_s"].median()) if with_t0.height else 0.0
        games = (games.join(dur, on="match_id")
                 .with_columns(with_vs=pl.col("trigger_s").is_not_null(), after_s=pl.col("trigger_s").fill_null(cut))
                 .filter(pl.col("duration_s") >= pl.col("after_s") + window_s))
        with_t = games.filter(pl.col("with_vs"))
        result: dict[str, Any] = {"item_id": item_id, "side": side, "hero_id": hero_id, "n_with": with_t.height,
                                  "n_without": games.height - with_t.height, "items": []}
        if with_t.height < min_with or result["n_without"] < min_with:
            self._response_cache[key] = result
            return result
        result["median_trigger_s"] = cut
        result["window_s"] = window_s
        hits = (resp.join(games.select(*keys, "hero_id", "with_vs", "after_s"), on=keys)
                .filter((pl.col("bought_at_s") > pl.col("after_s")) & (pl.col("bought_at_s") <= pl.col("after_s") + window_s)
                        & (pl.col("item_id") != item_id))
                .with_columns(delay_s=pl.col("bought_at_s") - pl.col("after_s")))
        n_by_hero = games.group_by("hero_id").agg(n_with=pl.col("with_vs").sum(), n_without=(~pl.col("with_vs")).sum())
        per_hero = (hits.group_by("item_id", "hero_id")
                    .agg(a=pl.col("with_vs").sum(), b=(~pl.col("with_vs")).sum(),
                         delays=pl.col("delay_s").filter(pl.col("with_vs")))
                    .join(n_by_hero, on="hero_id"))
        rows = []
        for (iid,), g in per_hero.group_by("item_id"):
            groups = list(zip(g["a"].to_list(), g["n_with"].to_list(), g["b"].to_list(), g["n_without"].to_list()))
            a, b = sum(x[0] for x in groups), sum(x[2] for x in groups)
            rate_with, rate_without = a / with_t.height, b / result["n_without"]
            if max(rate_with, rate_without) < 0.05:
                continue
            diff, z = _pooled_diff(groups)
            delays = [d for ds in g["delays"].to_list() for d in ds]
            rows.append({"item_id": iid, "name": self.item_names.get(iid), "rate_with": rate_with, "rate_without": rate_without,
                         "diff": diff, "z": z, "median_delay_s": float(np.median(delays)) if delays else None,
                         "tags": sorted(self.tags.get(iid, ()))})
        rows.sort(key=lambda r: -r["z"])
        # Which curated answers this item calls for: does the player (side="enemy") or the enemy team (side="self")
        # HOLD the answer by the end of the window, compared within each hero with games where the trigger didn't
        # appear (cut at the trigger's usual time). Holding, not just buying after: Healbane is usually bought early,
        # long before a 28-minute Leech, and still answers it.
        from .counters import GROUPS, ITEMS, resolve

        def held(ids: list[int]) -> dict[int, dict[str, Any]]:
            own = (resp.filter(pl.col("item_id").is_in(ids)).join(games.select(*keys, "hero_id", "with_vs", "after_s"), on=keys)
                   .filter(pl.col("bought_at_s") <= pl.col("after_s") + window_s)
                   .with_columns(after=pl.col("bought_at_s") > pl.col("after_s")))
            out: dict[int, dict[str, Any]] = {}
            for i in ids:
                g = own.filter(pl.col("item_id") == i)
                ph = (g.group_by("hero_id").agg(a=pl.col("with_vs").sum(), b=(~pl.col("with_vs")).sum())
                      .join(n_by_hero, on="hero_id", how="right").fill_null(0))
                groups = list(zip(ph["a"].to_list(), ph["n_with"].to_list(), ph["b"].to_list(), ph["n_without"].to_list()))
                a, b = sum(x[0] for x in groups), sum(x[2] for x in groups)
                diff, z = _pooled_diff(groups)
                bought_after = int(g.filter(pl.col("with_vs") & pl.col("after")).height)
                out[i] = {"item_id": i, "name": self.item_names.get(i), "rate_with": a / with_t.height,
                          "rate_without": b / max(result["n_without"], 1), "diff": diff, "z": z,
                          "bought_after": bought_after / with_t.height}
            return out

        entry = ITEMS.get(self.item_names.get(item_id) or "")
        result["rules"] = []
        answered: set[int] = set()
        if entry is not None:
            ids = resolve(entry.answers, self.id_by_name)
            answered = set(ids)
            rates = held(ids)
            label, answer_label, group_note = GROUPS[entry.group]
            avoid = resolve(entry.avoid, self.id_by_name)
            result["rules"].append({"key": entry.group, "threat": label, "answer_label": answer_label, "note": entry.why,
                                    "group_note": group_note, "answers": [rates[i] for i in ids],  # catalogue order: best first
                                    "avoid": [{"item_id": i, "name": self.item_names.get(i)} for i in avoid],
                                    "avoid_why": entry.avoid_why})
        # other known answers that clearly rise (e.g. bullet resist after an enemy's Bullet Lifesteal)
        others = [i for c in ITEMS.values() for i in resolve(c.answers, self.id_by_name) if i not in answered and i != item_id]
        other_rates = held(list(dict.fromkeys(others)))
        result["items"] = sorted((r for r in other_rates.values() if r["diff"] >= OTHER_MIN_DIFF and r["z"] >= OTHER_MIN_Z),
                                 key=lambda r: -r["diff"])[:limit]
        self._response_cache[key] = result
        return result

    # ------------------------------------------------------------ enemy hero profiles (pre-game)
    def hero_profiles(self) -> pl.DataFrame:
        """Per hero, what it does to its enemies: hard CC dealt, healing, spirit share of damage."""
        if not hasattr(self, "_profiles"):
            self._profiles = self._hero_profiles()
        return self._profiles

    PROFILE_COL = {"cc": "cc_dealt_per10", "healing": "heal_per_min", "spirit_in": "spirit_share", "bullet_in": "bullet_share",
                   "melee": "melee_share", "spirit_resisted": "sr_items", "bullet_resisted": "br_items"}

    def hero_drivers(self, key: str, n: int = 4) -> list[dict[str, Any]]:
        """Heroes that bring this threat the most, by what they actually do (not by co-occurrence)."""
        col = self.PROFILE_COL.get(key)
        prof = self.hero_profiles().filter(pl.col("games") >= 100)
        if col is None or col not in prof.columns or prof.is_empty():
            return []
        avg = float(prof[col].mean())
        top = prof.sort(col, descending=True).head(n)
        return [{"hero_id": int(r["hero_id"]), "value": float(r[col]), "avg": avg} for r in top.iter_rows(named=True)]

    def lineup_threats(self, hero_id: int, enemies: list[int]) -> list[dict[str, Any]]:
        """Pre-game: the threats this enemy lineup usually brings, from each hero's typical output.

        Team-level values are estimated from the heroes picked (missing picks count as an average hero), so they
        are on the same scale as the in-game threat measures and their thresholds."""
        prof = {r["hero_id"]: r for r in self.hero_profiles().iter_rows(named=True)}
        known = [prof[e] for e in enemies if e in prof]
        if not known:
            return []
        cols = ("cc_dealt_per10", "heal_per_min", "spirit_share", "bullet_share", "melee_share")
        avg = {k: float(self.hero_profiles()[k].mean()) for k in cols}
        fill = 6 - len(known)
        mean6 = lambda c: (sum(p[c] for p in known) + fill * avg[c]) / 6  # noqa: E731
        est = {
            "cc": mean6("cc_dealt_per10"),  # the enemy team's total per player of your team (6)
            "healing": mean6("heal_per_min") * 6,
            "spirit_in": mean6("spirit_share"), "bullet_in": mean6("bullet_share"), "melee": mean6("melee_share"),
        }
        col = {"cc": "cc_dealt_per10", "healing": "heal_per_min", "spirit_in": "spirit_share", "bullet_in": "bullet_share", "melee": "melee_share"}
        answers = {r["key"]: r for r in self.threat_answers(hero_id)}
        out = []
        for key, value in est.items():
            t = THREAT_BY_KEY[key]
            pct = self.percentile(key, value)
            c = col[key]
            drivers = sorted(((e, prof[e][c]) for e in enemies if e in prof), key=lambda x: -x[1])
            drivers = [{"hero_id": e, "value": v, "vs_avg": v - avg[c]} for e, v in drivers if v > avg[c]][:3]
            a = answers.get(key, {})
            out.append({"key": key, "label": t.label, "unit": t.unit, "value": value, "percentile": pct,
                        "share_below": self.share_below(key, value),
                        "high": value >= self.thresholds[key], "threshold": self.thresholds[key], "advice": t.advice,
                        "answer_label": self.answer_label(key), "drivers": drivers, "signals": self.signals().get(key),
                        "benchmark": {k: a.get(k) for k in ("rate_high", "rate_low", "median_answer_s", "scope", "items")}})
        out.sort(key=lambda r: -(r["percentile"] or 0))
        return out

    def _hero_profiles(self) -> pl.DataFrame:
        e = self.exp
        minutes = pl.col("duration_s").cast(pl.Float64) / 60
        prof = e.group_by("hero_id").agg(
            games=pl.len(),
            spirit_share=(pl.col("spirit_dealt").sum() / pl.col("all_dealt").sum()),
            bullet_share=(pl.col("bullet_dealt").sum() / pl.col("all_dealt").sum()),
            melee_share=(pl.col("melee_dealt").sum() / pl.col("all_dealt").sum()),
        )
        # how often each hero owns resist items by 20:00 (who stacks resist)
        keys = ["match_id", "player_slot"]
        early = self.purchases.filter(pl.col("bought_at_s") <= RESIST_BY_S)
        sr = early.filter(pl.col("item_id").is_in(self.resist_ids[0])).select(keys).unique().with_columns(sr=pl.lit(1))
        br = early.filter(pl.col("item_id").is_in(self.resist_ids[1])).select(keys).unique().with_columns(br=pl.lit(1))
        own = (self.players.select(*keys, "hero_id").join(sr, on=keys, how="left").join(br, on=keys, how="left").fill_null(0)
               .group_by("hero_id").agg(sr_items=pl.col("sr").mean(), br_items=pl.col("br").mean()))
        prof = prof.join(own, on="hero_id", how="left")
        cc = self._dealt_cc.join(self.players.select("match_id", "player_slot", "hero_id"), on=["match_id", "player_slot"]) \
            .join(e.select("match_id", "player_slot", "duration_s"), on=["match_id", "player_slot"]) \
            .group_by("hero_id").agg(cc_dealt_per10=(pl.col("cc_dealt_s") / minutes * 10).mean(),
                                     heal_per_min=(pl.col("healing") / minutes).mean())
        return prof.join(cc, on="hero_id", how="left").fill_null(0)


def build_counterplay(dataset: Any) -> Counterplay | None:
    """Counterplay stats over the dataset's benchmark matches (None if the `sources` table is missing)."""
    from .build import scan

    paths = dataset.paths
    d = paths.table_dir("sources")
    items_file = paths.assets / "items.json"
    if dataset.players.is_empty() or not d.exists() or not any(d.glob("*.parquet")) or not items_file.exists():
        return None
    ref = dataset.players.select("match_id").unique()
    sources = scan(paths, "sources").collect().join(ref, on="match_id")
    damage = scan(paths, "damage").filter(pl.col("stat") == "damage").collect().join(ref, on="match_id")
    raw_items = json.loads(items_file.read_text())
    names = {i["id"]: i.get("name") for i in raw_items}
    slots = {i["id"]: i.get("item_slot_type") for i in raw_items if i.get("type") == "upgrade" and not other_mode_item(i)}
    players = dataset.players.select("match_id", "player_slot", "team", "hero_id", "won", "top")
    cp = Counterplay(players, dataset.purchases, sources, damage, dataset.matches, item_tags(raw_items), names, slots)
    pt = players.select("match_id", "player_slot", "team")
    s = sources.join(pt.rename({"player_slot": "dealer_slot", "team": "dt"}), on=["match_id", "dealer_slot"]) \
        .join(pt.rename({"player_slot": "target_slot", "team": "tt"}), on=["match_id", "target_slot"])
    cp._dealt_cc = (s.group_by(pl.col("match_id"), pl.col("dealer_slot").alias("player_slot"))
                    .agg(cc_dealt_s=pl.col("value").filter((pl.col("stat") == "crowd_control") & (pl.col("dt") != pl.col("tt"))
                                                           & pl.col("source").is_in([CC_PREFIX + c for c in HARD_CC])).sum() / 1000,
                         healing=pl.col("value").filter((pl.col("stat") == "healing") & (pl.col("dt") == pl.col("tt"))).sum()))
    return cp


# ---------------------------------------------------------------------- one match (review)
def match_threats(cp: Counterplay, tables: dict[str, pl.DataFrame], slot: int, hero_id: int, item_names: dict[int, str]) -> dict[str, Any]:
    """What the enemy did to this player in this match, who did it, and whether they bought the answer."""
    if "sources" not in tables or tables["sources"].is_empty():
        return {"threats": [], "available": False}
    players = tables["players"].select("match_id", "player_slot", "team", "hero_id")
    up_all = (tables["items"].filter(pl.col("item_type") == "upgrade").group_by("match_id", "player_slot", "item_id")
              .agg(bought_at_s=pl.col("bought_at_s").min()))
    exp = exposure(players, tables["sources"], tables["damage"], tables["matches"], up_all, cp.tags, cp.resist_ids)
    mine = exp.filter(pl.col("player_slot") == slot).row(0, named=True)
    team = mine["team"]
    hero_of = dict(players.select("player_slot", "hero_id").iter_rows())
    team_of = dict(players.select("player_slot", "team").iter_rows())
    up = tables["items"].filter(pl.col("item_type") == "upgrade").sort("bought_at_s")
    first_buy: dict[tuple[int, int], int] = {}
    for r in up.iter_rows(named=True):
        first_buy.setdefault((r["player_slot"], r["item_id"]), r["bought_at_s"])
    mine_items = {i: t for (s, i), t in first_buy.items() if s == slot}
    src = tables["sources"]
    bench = {r["key"]: r for r in cp.threat_answers(hero_id)}
    out = []
    for t in THREATS:
        value = mine.get(t.measure)
        if value is None or (t.eligible and not mine.get(t.eligible)):
            continue
        answer_ids = set(cp.answer_ids(t.key))  # the same answers the benchmark counts
        answers = [{"item_id": i, "name": item_names.get(i), "bought_s": s} for i, s in sorted(mine_items.items(), key=lambda kv: kv[1])
                   if i in answer_ids]
        row = {"key": t.key, "label": t.label, "unit": t.unit, "value": value, "percentile": cp.percentile(t.key, value),
               "share_below": cp.share_below(t.key, value),
               "personal": mine.get(PERSONAL[t.key]) if t.key in PERSONAL else None,
               "high": value >= cp.thresholds[t.key], "threshold": cp.thresholds[t.key], "advice": t.advice,
               "answer_label": cp.answer_label(t.key), "your_answers": answers, "by": _culprits(t, src, slot, team, hero_of, team_of, first_buy, cp, item_names)}
        b = bench.get(t.key, {})
        row["benchmark"] = {k: b.get(k) for k in ("rate_high", "rate_low", "median_answer_s", "scope", "items")}
        out.append(row)
    out.sort(key=lambda r: -(r["percentile"] or 0))
    return {"threats": out, "available": True}


def _culprits(t: Threat, src: pl.DataFrame, slot: int, team: int, hero_of, team_of, first_buy, cp: Counterplay, names) -> list[dict[str, Any]]:
    """The enemy heroes behind a threat, with the relevant items they bought."""
    from .counters import group_items, resolve

    def items_of(s: int, group: str) -> list[dict[str, Any]]:
        """The enemy's items from the counter catalogue for this threat (not every item with a matching stat)."""
        ids = set(resolve(group_items(group), cp.id_by_name))
        return [{"item_id": i, "name": names.get(i), "bought_s": tb} for (ps, i), tb in sorted(first_buy.items(), key=lambda kv: kv[1])
                if ps == s and i in ids]

    enemy = lambda s: team_of.get(s) is not None and team_of[s] != team  # noqa: E731
    rows: list[dict[str, Any]] = []
    if t.key == "cc":
        f = src.filter((pl.col("stat") == "crowd_control") & (pl.col("target_slot") == slot)
                       & pl.col("source").is_in([CC_PREFIX + c for c in HARD_CC]))
        for (d,), g in f.group_by("dealer_slot"):
            if enemy(d):
                kinds = {r["source"].removeprefix(CC_PREFIX).lower(): r["value"] / 1000 for r in g.iter_rows(named=True)}
                rows.append({"hero_id": hero_of[d], "value": sum(kinds.values()), "detail": kinds, "items": items_of(d, "cc")})
    elif t.key == "healing":
        f = src.filter(pl.col("stat") == "healing")
        for (d,), g in f.group_by("dealer_slot"):
            if enemy(d):
                rows.append({"hero_id": hero_of[d], "value": float(g["value"].sum()), "items": items_of(d, "healing")})
    elif t.key in ("spirit_resisted", "bullet_resisted"):
        name = MIT_PREFIX + ("SpiritResist" if t.key == "spirit_resisted" else "BulletResist")
        f = src.filter((pl.col("stat") == "mitigation") & (pl.col("dealer_slot") == slot) & (pl.col("source") == name))
        for r in f.iter_rows(named=True):
            if enemy(r["target_slot"]):
                rows.append({"hero_id": hero_of[r["target_slot"]], "value": float(r["value"]), "items": items_of(r["target_slot"], t.key)})
    else:
        kind = {"spirit_in": ("ability", "item"), "bullet_in": ("bullet",), "melee": ("melee",)}[t.key]  # same split as exposure()
        f = src.filter((pl.col("stat") == "damage") & (pl.col("target_slot") == slot))
        from .features import damage_source_kind
        for (d,), g in f.group_by("dealer_slot"):
            if enemy(d):
                v = sum(r["value"] for r in g.iter_rows(named=True) if damage_source_kind(r["source"]) in kind)
                rows.append({"hero_id": hero_of[d], "value": float(v), "items": items_of(d, t.key)})
    rows.sort(key=lambda r: -r["value"])
    return [r for r in rows if r["value"] > 0][:3]
