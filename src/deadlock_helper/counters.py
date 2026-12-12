"""Curated counter catalogue, per enemy item: what it does, what answers it, and what doesn't.

Answers come from each item's own game text (data/assets/items.json), deadlock.wiki (Dispel Magic, Debuff,
Healing Reduction, Damage Resistance, Unstoppable, Reactive Barrier, Cursed Relic, Armor Piercer), the
TheBackdash and BoostRoom counter guides (2026), and r/DeadlockTheGame comments from 2026 collected through
the Arctic Shift archive (e.g. "use curse after cheat death activates to cancel it early"; "Metal Skin and
Plated Armor are all you'd need to counter most gun characters"; "Spellbreaker completely counters the
[Paradox carbine] build"; Dispel Magic against Knockdown). Item properties alone are not enough: Tankbuster
"ignores Spirit Resistance", Siphon Bullets ignores healing modifiers, and Warp Stone carries bullet resist
without being an answer to anything.

Names are resolved against the current shop, so renamed or removed items drop out.
"""

from __future__ import annotations

from dataclasses import dataclass

# threat groups: key -> (what the enemy brings, what the answers are, general note)
GROUPS: dict[str, tuple[str, str, str]] = {
    "healing": ("Healing and lifesteal", "Anti-heal",
                "Healbane 35%, Toxic Bullets 40%, Inhibitor 40%, Decay 55%, Spirit Burn 70%. Different anti-heals multiply; "
                "the same one from two teammates doesn't stack (Healbane partly does)."),
    "cc": ("Stuns, silences, disarms", "Status resist, cleanse, parry",
           "Dispel Magic removes non-ultimate debuffs but can't be cast while stunned, slept or item-locked; Unstoppable "
           "has to be up before the CC lands; Counterspell parries the cast."),
    "spirit_in": ("Spirit burst", "Spirit resist and burst reduction",
                  "Spirit Shielding early, Spirit Resilience or Witchmail later; Spellbreaker cuts single big hits."),
    "bullet_in": ("Gun damage", "Bullet resist and gun defences",
                  "Metal Skin blocks bullets while active, Plated Armor deflects bullets and on-hit effects, Juggernaut slows "
                  "the fire rate of whoever shoots you."),
    "melee": ("Melee damage", "Melee resist and parry",
              "Parry (and Rebuttal, which returns parried damage) beats heavy melee; Close Quarters, Point Blank and Juggernaut give melee resist."),
    "spirit_resisted": ("Spirit resist stacking", "Spirit shred, or damage that ignores resist",
                        "Resists multiply, shreds multiply, then shred is subtracted with no floor. Tankbuster's bonus ignores spirit resist."),
    "bullet_resisted": ("Bullet resist and gun defences", "Bullet shred, spirit damage, buff removal",
                        "Armor Piercer ignores bullet resist on proc; Cursed Relic strips Metal Skin and other non-ultimate buffs."),
    "anti_heal_on_you": ("Anti-heal on you", "Cleanse, or healing that ignores it",
                         "Dispel Magic removes anti-heal debuffs; Siphon Bullets' stolen health ignores healing modifiers."),
    "escape": ("Survival and escape tools", "Ways through them", "Most of these are cooldowns: make them use it, then commit."),
}


@dataclass(frozen=True)
class ItemCounter:
    group: str
    answers: tuple[str, ...]
    why: str
    avoid: tuple[str, ...] = ()  # common answers that don't work against this item
    avoid_why: str = ""
    also: tuple[str, ...] = ()  # other groups it belongs to


ITEMS: dict[str, ItemCounter] = {
    # ---- healing and lifesteal
    "Bullet Lifesteal": ItemCounter("healing", ("Toxic Bullets", "Healbane", "Inhibitor"), "Heals from the bullet damage it deals."),
    "Spirit Lifesteal": ItemCounter("healing", ("Healbane", "Decay", "Spirit Burn", "Toxic Bullets"), "Heals from the spirit damage it deals."),
    "Leech": ItemCounter("healing", ("Healbane", "Toxic Bullets", "Inhibitor", "Spirit Burn", "Decay"), "30% bullet and spirit lifesteal."),
    "Infuser": ItemCounter("healing", ("Healbane", "Decay", "Spirit Burn", "Cursed Relic"),
                           "Active: +75% spirit lifesteal and +30 spirit power for 7 s; Cursed Relic removes the buff."),
    "Vampiric Burst": ItemCounter("healing", ("Toxic Bullets", "Inhibitor", "Healbane", "Metal Skin", "Plated Armor"),
                                  "Active: 75% bullet lifesteal and fire rate for 5 s; block or deflect bullets while it runs.",
                                  also=("bullet_in",)),
    "Fury Trance": ItemCounter("healing", ("Toxic Bullets", "Inhibitor", "Healbane", "Disarming Hex"),
                               "Lifesteal plus an active with fire rate and +40% spirit resist that also silences its user: answer it with bullets and anti-heal.",
                               avoid=("Mystic Vulnerability", "Spirit Shredder"), avoid_why="its active gives +40% spirit resist; hit it with bullets instead"),
    "Spiritual Overflow": ItemCounter("healing", ("Healbane", "Toxic Bullets", "Inhibitor", "Juggernaut"),
                                      "Builds fire rate, spirit power and spirit lifesteal while shooting heroes.", also=("bullet_in",)),
    "Healing Nova": ItemCounter("healing", ("Healbane", "Toxic Bullets", "Decay", "Spirit Burn"), "Burst heal for itself and nearby allies."),
    "Rescue Beam": ItemCounter("healing", ("Healbane", "Decay", "Spirit Burn"), "Heals an ally (and itself) for 20% max health over a 2.5 s channel: stuns interrupt it."),
    "Healing Rite": ItemCounter("healing", ("Healbane", "Toxic Bullets"), "Regen on a target that ends as soon as an enemy hero damages it: poke it off."),
    "Healing Booster": ItemCounter("healing", ("Healbane", "Toxic Bullets", "Inhibitor"), "+20% to every heal its owner gives."),
    "Melee Lifesteal": ItemCounter("healing", ("Rebuttal", "Healbane", "Toxic Bullets"), "Next melee hit heals 100.", also=("melee",)),
    "Lifestrike": ItemCounter("melee", ("Rebuttal", "Close Quarters", "Healbane", "Toxic Bullets"),
                              "Melee hits heal and slow: parry them, and cut the heal.", also=("healing",)),
    # ---- crowd control
    "Knockdown": ItemCounter("cc", ("Dispel Magic", "Counterspell", "Unstoppable", "Reactive Barrier", "Debuff Reducer"),
                             "Stun lands 2 s after it's applied (also interrupts channels): Dispel it in those 2 s, or parry the cast."),
    "Cursed Relic": ItemCounter("cc", ("Unstoppable", "Counterspell", "Debuff Reducer", "Divine Barrier"),
                                "Silence, disarm and item lock for 3.25 s, and strips buffs. It does nothing against an active Unstoppable.",
                                avoid=("Dispel Magic",), avoid_why="you can't use items while cursed; an ally's Divine Barrier can still save you"),
    "Silence Wave": ItemCounter("cc", ("Dispel Magic", "Debuff Reducer", "Counterspell", "Reactive Barrier"), "Expanding projectile that silences."),
    "Disarming Hex": ItemCounter("cc", ("Dispel Magic", "Unstoppable", "Debuff Reducer", "Counterspell"),
                                 "Disarms for 4.25 s and cuts bullet resist by 13%."),
    "Silencer": ItemCounter("cc", ("Plated Armor", "Dispel Magic", "Debuff Reducer", "Bullet Resilience"),
                            "Its bullets build up a silence and cut your spirit damage: on-hit prevention stops the build-up.", also=("bullet_in",)),
    "Phantom Strike": ItemCounter("cc", ("Dispel Magic", "Unstoppable", "Counterspell", "Debuff Reducer"), "Teleports onto you, pulls you down and disarms."),
    "Slowing Hex": ItemCounter("cc", ("Dispel Magic", "Debuff Reducer", "Enduring Speed"), "Slows and silences movement items and abilities."),
    "Focus Lens": ItemCounter("cc", ("Dispel Magic", "Debuff Reducer", "Counterspell"), "Silence that stores part of the damage you take and releases it at the end."),
    "Vortex Web": ItemCounter("cc", ("Dispel Magic", "Debuff Reducer", "Counterspell"), "Pulls everyone nearby together and slows them: spread out."),
    "Arctic Blast": ItemCounter("cc", ("Debuff Reducer", "Dispel Magic", "Spirit Shielding"), "Spirit damage, a 1 s freeze, then a slow."),
    "Crushing Fists": ItemCounter("melee", ("Rebuttal", "Close Quarters", "Juggernaut", "Debuff Reducer"),
                                  "Melee hits stack a bullet-resist debuff and stun at 6 stacks: parry the heavies.", also=("cc",)),
    "Lightning Scroll": ItemCounter("cc", ("Unstoppable", "Debuff Reducer", "Reactive Barrier"), "Its ultimate applies a stun 3 s later."),
    # ---- spirit burst
    "Surge of Power": ItemCounter("spirit_in", ("Spirit Shielding", "Spirit Resilience", "Spellbreaker"), "Permanent spirit power on one ability."),
    "Boundless Spirit": ItemCounter("spirit_in", ("Spirit Resilience", "Witchmail", "Spellbreaker", "Spirit Shielding"), "Big flat and % spirit power."),
    "Mystic Reverb": ItemCounter("spirit_in", ("Spirit Resilience", "Spirit Shielding", "Healbane"),
                                 "Its imbued ability hits everyone around the target again and lifesteals: spread out."),
    "Echo Shard": ItemCounter("spirit_in", ("Spellbreaker", "Counterspell", "Spirit Resilience"), "Casts the same ability twice in a row."),
    "Escalating Exposure": ItemCounter("spirit_in", ("Dispel Magic", "Spirit Resilience", "Witchmail"),
                                       "Stacks a spirit amp on you and cuts your spirit resist; Dispel Magic removes the stacks."),
    "Mercurial Magnum": ItemCounter("spirit_in", ("Spirit Resilience", "Spirit Shielding", "Plated Armor"), "Bullets that deal bonus spirit damage after an ability."),
    "Torment Pulse": ItemCounter("spirit_in", ("Spirit Resilience", "Spirit Shielding"), "Constant spirit damage to the two closest enemies: don't stand next to it."),
    "Tankbuster": ItemCounter("spirit_in", ("Spirit Shielding", "Counterspell"),
                              "Bonus spirit damage of 7.5% of your current health on big ability hits, every 14 s. Barriers still absorb it.",
                              avoid=("Spirit Resilience", "Witchmail", "Enchanter's Emblem", "Spellbreaker"),
                              avoid_why="the bonus ignores spirit resistance"),
    "Spirit Snatch": ItemCounter("melee", ("Rebuttal", "Close Quarters", "Spirit Resilience"),
                                 "Melee hits steal your spirit resist and spirit power: parry them.", also=("spirit_in",)),
    # ---- gun damage
    "Crippling Headshot": ItemCounter("bullet_in", ("Dispel Magic", "Plated Armor", "Metal Skin"),
                                      "Headshots cut your bullet and spirit resist by 16% and your healing by 40%.", also=("anti_heal_on_you",)),
    "Hollow Point": ItemCounter("bullet_in", ("Metal Skin", "Bullet Resilience", "Plated Armor"),
                                "+35% weapon damage and bullet shred only while its owner is above 65% health: poke them down first."),
    "Ricochet": ItemCounter("bullet_in", ("Metal Skin", "Bullet Resilience", "Plated Armor"), "Bullets bounce to two nearby enemies: don't stack up."),
    "Burst Fire": ItemCounter("bullet_in", ("Juggernaut", "Metal Skin", "Bullet Resilience"), "Fire-rate and speed bursts on hit."),
    "Tesla Bullets": ItemCounter("bullet_in", ("Plated Armor", "Spirit Shielding"), "Bullets proc a shock that jumps between enemies: spread out.",
                                 avoid=("Bullet Resilience", "Metal Skin"), avoid_why="the shock is spirit damage"),
    "Glass Cannon": ItemCounter("bullet_in", ("Metal Skin", "Bullet Resilience", "Disarming Hex"),
                                "+85% weapon damage for -13% health; loses a stack each death: focus it."),
    "Lucky Shot": ItemCounter("bullet_in", ("Bullet Resilience", "Metal Skin", "Plated Armor"), "A quarter of its bullets deal double damage."),
    "Armor Piercer": ItemCounter("bullet_in", ("Disarming Hex", "Juggernaut", "Metal Skin"),
                                 "60% of its bullets ignore bullet resist and can't be evaded.",
                                 avoid=("Bullet Resilience", "Battle Vest", "Plated Armor"), avoid_why="those bullets ignore resist and deflection"),
    "Intensifying Magazine": ItemCounter("bullet_in", ("Juggernaut", "Disarming Hex", "Bullet Resilience"),
                                         "Damage ramps up while it keeps firing: break line of sight."),
    "Frenzy": ItemCounter("bullet_in", ("Toxic Bullets", "Inhibitor", "Disarming Hex"),
                          "Below 50% health it gains fire rate, debuff resist and lifesteal: burst it from high health.", also=("healing",)),
    "Siphon Bullets": ItemCounter("bullet_in", ("Plated Armor", "Metal Skin", "Bullet Resilience"),
                                  "Bullets steal max health for 17 s; on-hit prevention stops the steal.",
                                  avoid=("Healbane", "Toxic Bullets", "Inhibitor", "Decay"), avoid_why="its stolen health ignores healing modifiers"),
    # ---- melee
    "Melee Charge": ItemCounter("melee", ("Rebuttal", "Close Quarters", "Juggernaut"), "Heavy melee hits for big bonus damage: parry it."),
    # ---- spirit resist stacking
    "Spirit Resilience": ItemCounter("spirit_resisted", ("Mystic Vulnerability", "Escalating Exposure", "Spirit Shredder", "Tankbuster", "Crippling Headshot"),
                                     "+30% spirit resist, +15% more below half health."),
    "Witchmail": ItemCounter("spirit_resisted", ("Mystic Vulnerability", "Escalating Exposure", "Spirit Shredder", "Tankbuster"),
                             "+22% spirit resist, and heavy spirit hits refund its cooldowns: use more small hits."),
    "Spellbreaker": ItemCounter("spirit_resisted", ("Escalating Exposure", "Mystic Vulnerability", "Toxic Bullets"),
                                "Cuts the next big spirit hit by 65% every 9 s: open with a small hit, or switch to damage over time and bullets."),
    "Spirit Shielding": ItemCounter("spirit_resisted", ("Mystic Vulnerability", "Spirit Shredder"),
                                    "A 300 barrier when it takes spirit burst, every 45 s: bait it, then commit."),
    "Enchanter's Emblem": ItemCounter("spirit_resisted", ("Mystic Vulnerability", "Spirit Shredder"),
                                      "+18% spirit resist only while above 65% health: chip it below first."),
    # ---- bullet resist and gun defences
    "Battle Vest": ItemCounter("bullet_resisted", ("Bullet Resist Shredder", "Weakening Headshot", "Rusted Barrel", "Hollow Point"), "+18% bullet resist."),
    "Bullet Resilience": ItemCounter("bullet_resisted", ("Armor Piercer", "Crippling Headshot", "Weakening Headshot", "Bullet Resist Shredder", "Hollow Point"),
                                     "+35% bullet resist, +15% more below half health; or switch to spirit damage."),
    "Metal Skin": ItemCounter("bullet_resisted", ("Cursed Relic",), "Immune to bullets for 5 s every 24 s: stop shooting, use spirit damage, or strip it.",
                              avoid=("Bullet Resist Shredder", "Weakening Headshot", "Hollow Point"), avoid_why="nothing gets through while it's active"),
    "Plated Armor": ItemCounter("bullet_resisted", ("Armor Piercer",), "Deflects 30% of bullets and blocks half of on-hit effects; spirit damage goes through.",
                                avoid=("Toxic Bullets", "Tesla Bullets", "Siphon Bullets"), avoid_why="on-hit effects are blocked half the time"),
    "Return Fire": ItemCounter("bullet_resisted", ("Cursed Relic",), "Reflects 65% of bullet and 25% of spirit damage for 6.5 s: stop shooting until it ends."),
    "Weapon Shielding": ItemCounter("bullet_resisted", ("Mystic Vulnerability",), "A 300 barrier when it takes gun burst, every 35 s: bait it, or burst it with spirit damage."),
    # ---- anti-heal on you
    "Healbane": ItemCounter("anti_heal_on_you", ("Dispel Magic", "Debuff Reducer", "Siphon Bullets"), "Spirit damage cuts your healing by 35%."),
    "Toxic Bullets": ItemCounter("anti_heal_on_you", ("Dispel Magic", "Plated Armor", "Siphon Bullets"), "Bullets build a bleed that cuts healing by 40%."),
    "Inhibitor": ItemCounter("anti_heal_on_you", ("Dispel Magic", "Plated Armor", "Debuff Reducer"), "Bullets build a -30% damage and -40% healing debuff."),
    "Decay": ItemCounter("anti_heal_on_you", ("Dispel Magic", "Debuff Reducer"), "Damage over time and -55% healing for 12 s."),
    "Spirit Burn": ItemCounter("anti_heal_on_you", ("Dispel Magic", "Spirit Shielding", "Spirit Resilience"), "Big spirit hits ignite you: damage over time and -70% healing."),
    # ---- survival and escape
    "Cheat Death": ItemCounter("escape", ("Cursed Relic", "Knockdown"),
                               "Survives a lethal hit for 4.5 s and removes non-stun debuffs. Curse it after it triggers to end it early; stuns stay on.",
                               avoid=("Healbane", "Toxic Bullets", "Decay"), avoid_why="it already cuts its owner's healing by 60%"),
    "Magic Carpet": ItemCounter("escape", ("Cursed Relic", "Knockdown"), "Flies its owner away, immune to slows.",
                                avoid=("Slowing Hex",), avoid_why="the carpet is immune to slows"),
}


def resolve(names: tuple[str, ...] | list[str], by_name: dict[str, int]) -> list[int]:
    return [by_name[n] for n in names if n in by_name]


def group_items(group: str) -> list[str]:
    """Trigger items in a group (primary or `also`)."""
    return [n for n, c in ITEMS.items() if c.group == group or group in c.also]


# The core defences for each threat as a whole (the threat rows). Per-item answers above can be more specific;
# these are only items whose main job is answering that kind of threat.
GROUP_ANSWERS: dict[str, tuple[str, ...]] = {
    "healing": ("Healbane", "Toxic Bullets", "Inhibitor", "Decay", "Spirit Burn", "Crippling Headshot"),
    "cc": ("Debuff Reducer", "Dispel Magic", "Reactive Barrier", "Counterspell", "Unstoppable", "Divine Barrier"),
    "spirit_in": ("Spirit Shielding", "Spirit Resilience", "Witchmail", "Spellbreaker", "Counterspell"),
    "bullet_in": ("Battle Vest", "Bullet Resilience", "Metal Skin", "Plated Armor", "Return Fire", "Weapon Shielding", "Juggernaut"),
    "melee": ("Rebuttal", "Close Quarters", "Juggernaut"),
    "spirit_resisted": ("Mystic Vulnerability", "Escalating Exposure", "Spirit Shredder", "Spirit Snatch", "Spirit Rend", "Tankbuster"),
    "bullet_resisted": ("Bullet Resist Shredder", "Weakening Headshot", "Hollow Point", "Crippling Headshot", "Armor Piercer", "Rusted Barrel"),
    "anti_heal_on_you": ("Dispel Magic", "Debuff Reducer", "Siphon Bullets"),
    "escape": ("Cursed Relic", "Knockdown"),
}


def group_answers(group: str) -> list[str]:
    return list(GROUP_ANSWERS.get(group, ()))
