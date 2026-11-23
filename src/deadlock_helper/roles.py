"""Community roles per hero.

Source: TPose Gaming, "Deadlock Character Roles Explained: All 44 Heroes" (updated 2026-10-26), the only
guide found that covers the whole roster; Metabot's "Roles and positions explained" (2026-10-15) agrees on
the heroes it names (Abrams frontliner; Dynamo, Kelvin support; Haze, Vindicta carry; Bebop pick/assassin).
Reddit could not be read directly. Roles are loose: items can flex a hero, so treat these as the usual job.

Carries: "late" = weak early, scales hardest; "off" = stronger early (duelists, jungle invaders).
Pick = catches and kills isolated targets (assassin / ganker).
"""

ROLE_ORDER = ["Late carry", "Off carry", "Frontliner", "Support", "Pick"]
ROLE_ABOUT = {
    "Late carry": "The team's main damage later on: weaker early, scales the hardest; gets farm priority",
    "Off carry": "Damage that comes online earlier: duelists and jungle invaders",
    "Frontliner": "Starts fights and survives them; holds space for the team",
    "Support": "Keeps the team alive or sets up kills: heals, barriers, saves, utility",
    "Pick": "Catches and kills isolated targets (assassin, ganker)",
}
SOURCE = "TPose Gaming hero roles (Oct 2026), cross-checked with Metabot"

# hero name -> roles, primary first
HERO_ROLES: dict[str, list[str]] = {
    "Abrams": ["Frontliner"], "Apollo": ["Off carry", "Pick"], "Baba": ["Support"], "Bebop": ["Pick"],
    "Billy": ["Frontliner"], "Calico": ["Off carry", "Pick"], "Celeste": ["Off carry"], "Deadman Danny": ["Off carry"],
    "The Doorman": ["Support"], "Drifter": ["Off carry", "Pick"], "Dynamo": ["Support"], "Graves": ["Late carry"],
    "Grey Talon": ["Off carry"], "Haze": ["Late carry", "Pick"], "Holliday": ["Off carry", "Pick"], "Infernus": ["Off carry"],
    "Ivy": ["Support"], "Kelvin": ["Support", "Frontliner"], "Lady Geist": ["Late carry"], "Lash": ["Pick"],
    "McGinnis": ["Late carry", "Support"], "Mina": ["Off carry"], "Mirage": ["Late carry"], "Mo & Krill": ["Frontliner"],
    "Nurse Harrow": ["Support"], "Paige": ["Support"], "Paradox": ["Pick"], "Pocket": ["Off carry", "Pick"],
    "Rat King": ["Frontliner"], "Rem": ["Support"], "Seven": ["Late carry"], "Shiv": ["Off carry", "Pick"],
    "Silver": ["Pick"], "Sinclair": ["Support"], "Solomon": ["Support"], "Venator": ["Late carry"],
    "Victor": ["Frontliner", "Off carry"], "Vindicta": ["Off carry", "Pick"], "Violet": ["Off carry"], "Viscous": ["Support"],
    "Vyper": ["Late carry"], "Warden": ["Frontliner"], "Wraith": ["Late carry", "Pick"], "Yamato": ["Off carry", "Pick"],
}
