# Deadlock: what matters for analysis

What the analytics measure, and why. Compiled 2026-11-23 for the current major patch,
"City Never Sleeps" (2026-09-29), plus later balance updates (2026-09-16, 2026-10-30).
Sources are at the bottom. The wiki is community-edited and some pages are flagged as
outdated, so numbers are approximate. Where sources conflict, it says so below.

This file is also the game context given to the written review (`review.py`), so keep it
factual and short.

## Map and phases

- **Lanes and jungle:** three lanes: York (yellow, side), Broadway (blue, middle) and
  Greenwich (green, side). Six players a side, normally two per lane. Between the lanes are
  four districts, the jungle, which has neutral camps ("Haunts"), crates and buff containers.
- **Structures per team:** 3 Guardians (tier 1, one per lane), 3 Walkers (tier 2),
  6 Base Guardians, 2 Shrines and the Patron. You win by destroying the enemy Patron.
- **Phases:** laning is roughly the first 8–10 minutes. Then lanes collapse into mid-game
  rotations, and the late game is pushing the base.
- **Timeline:**
  - 2:00 easy camps.
  - ~2:30 soul wells and breakables.
  - 5:00 power-ups, medium camps, bridge buffs.
  - 8:00 hard camps, Sinner's Sacrifice vaults, and catch-up souls for the two poorest
    players on each team.
  - 10:00 Soul Urn spawns, tier-2 buffs. The Unstable Rift comes ~11:00.
  - 12:00 Guardians lose their damage resistance.
  - 18:00 Walkers lose theirs.
  - 20:00 and 35:00 trooper waves speed up.
- **Mid-boss:** under Broadway. 1500 souls (+25/min) split across the team, plus Rejuvenator
  revive tokens. Respawns 7/6/5 minutes after successive kills.

## Souls (the economy)

- **Sources:** lane troopers (ground orbs + floating orbs, or 100% auto-confirmed on melee / Mina's Rake),
  jungle camps, crates, hero kills and assists, objectives, the urn, the rift, the mid-boss, and
  catch-up ticks.
- **How trooper souls work (and how Valve's protobuf records them):** killing blows are no longer
  required to spawn souls. Each dying trooper splits its bounty roughly 50% into a **ground orb**
  (collected by walking near it before it expires) and 50% into a **floating orb** (auto-popped if
  uncontested, or contested by shooting/denying); a melee kill (or Mina's Rake) auto-confirms 100%
  immediately with no floating orb. In match metadata, `gold_lane_creep` holds ground orbs +
  melee/Rake auto-confirms (shared across nearby lane partners), while `gold_lane_creep_orbs` holds
  all secured floating orbs (both actively shot and auto-popped). Combined `gold_lane_creep +
  gold_lane_creep_orbs` (`lane_souls_10`) is total trooper farm; `creep_kills` only counts killing
  blows and does not reflect souls collected.
- **Lane income stays the main income all game.** Guides agree the most common mistake is
  leaving waves unfarmed (rotating before your wave has crashed, or jungling while your
  lane troopers are alive).
- **Haunted (unsecured) souls:** souls from jungle camps, Sinner's machines and crates are
  unsecured. They bank slowly (~0.375% per second of the current balance, plus a base rate;
  faster when your team is behind) and are lost when you die.
  - Above a threshold (50 + 5/min) they drop as a Soul Bag that anyone can claim.
  - **Dying with jungle souls held throws them away.** The stats record this as `gold_death_loss`.
- **Objective bounties:**
  - Guardian 1375, Walker 3675, Base Guardian 1000, Shrine 2000.
  - Heroes nearby when a Guardian or Walker falls get an extra 25% share, so presence pays.
- **Hero kills:** shared among assisters. **Killing someone richer than your team's average
  pays up to +127%**, so dying while ahead feeds the enemy.
- **Comeback mechanics:** the trailing team gets up to +30% from non-hero sources, and the
  two poorest players on each team get catch-up souls from 8:00.

## Deaths

- **Respawn grows with game time:** about 8 s at 5 min, 38 s at 20 min, 70 s at 30 min,
  85 s at 40 min, capped at 90 s. A late death costs ~10x an early one.
- **Bounty penalty:** after 10:00, killing a player >15% richer than the killer's team
  average adds +6 to +22 s to the victim's respawn.
- **Unsecured souls are lost on death** (see above).
- **Common mistakes in guides:** chasing kills into losing positions, fighting outnumbered,
  and hoarding souls instead of spending them before risky plays.

## Items

- **Inventory:** 9 base slots plus 3 flex slots, 12 in total. The flex slots unlock one at a
  time as your team destroys enemy Walkers (1st, 2nd, 3rd).
- **Item tiers** cost 800 / 1600 / 3200 / 6400 souls. Each item is weapon, vitality or spirit.
- **Defence:** guides warn against all-damage builds. Get at least one sustain or defensive
  item early, and buy bullet or spirit resist to match the damage you're taking.

## What the analytics measure (and why)

| Area | Metric | Why |
|---|---|---|
| Economy | net worth at 5/10/15/20 min, souls per minute | the outcome of farming |
| Economy | souls by source (lane, jungle, heroes, objectives, crates) | where income came from |
| Laning | trooper souls by 10:00 (`gold_lane_creep + gold_lane_creep_orbs`), 0–9:00 lane soul extraction waterfall, denies, net worth vs lane opponents at 10 min | lane won or lost |
| Laning | when you first left lane for 20+ s | early rotations cost farm |
| Deaths | deaths per phase, time spent dead | late deaths cost more |
| Deaths | souls lost on death | dying with unsecured jungle souls |
| Deaths | died isolated / outnumbered / in the enemy half / while richer than the enemy average | bad fights, feeding bounties |
| Objectives | present when your team took a Guardian/Walker/base structure | bounty share and team play |
| Items | time of first 1.6k / 3.2k / 6.4k item, spend split weapon/vitality/spirit, first defensive item | build pacing and balance |
| Items | items top players buy more against these enemies | counter-building |
| Threats | CC on you by type and hero, enemy healing, enemy damage mix, enemy resist items | what to answer |
| Time use | share of each phase fighting / farming / on objectives / in lane / moving / idle / dead, and grouped | what you were doing, not just where |
| Fighting | hero damage/min, damage taken/min, bullets landed on heroes/min, bullets landed on troopers, camps and objectives/min, shots missed/min, headshot rate, kill participation | fight quality; shots are split by target because the game counts hits on heroes but not misses on them, so one overall accuracy mixes aim with how much you farm with your gun |
| Movement | time share in own lane / other lanes / jungle per phase, time in the enemy half | playstyle and map presence |

Benchmarks come from the data: the same hero played by leaderboard players in the same
patch, and where possible the same playstyle. None of the guides give reliable numeric targets.

## Counter-items (what answers what)

Checked against deadlock.wiki in Nov 2026. Reddit couldn't be read directly. Current names:
Debuff Remover is now **Dispel Magic**, Curse is **Cursed Relic**, Armor Piercing Rounds is **Armor Piercer**.

- **Stuns, sleeps, silences:**
  - Debuff Reducer (−25% duration) and Reactive Barrier (a barrier when stunned, slept, silenced or chained).
  - Unstoppable (5.5 s immunity) has to be used *before* the CC lands.
  - Dispel Magic can't be cast while stunned or slept and removes no ultimate effects, so it's for
    lingering debuffs.
  - Divine Barrier is the only shop item that cleanses an ally's ultimate debuff.
  - Knockdown's stun itself can't be dispelled.
- **Healing:**
  - Healbane 35%, Toxic Bullets 40%, Inhibitor 40%, Crippling Headshot 40%, Decay 55%, Spirit Burn 70%.
  - Different sources multiply; the same item from two players doesn't stack, except Healbane, partly.
  - Dispel Magic removes anti-heal from yourself. Siphon Bullets ignores healing modifiers.
- **Gun carries:** bullet resist (Bullet Resilience, Metal Skin, Return Fire), Disarming Hex.
- **Spirit burst:** spirit resist (Spirit Shielding, Spirit Resilience, Witchmail), Spellbreaker, Counterspell.
- **Enemy stacks spirit resist:**
  - Mystic Vulnerability (into Escalating Exposure), Spirit Shredder, Spirit Snatch, Spirit Rend,
    Crippling Headshot, or lean on gun.
  - Resists multiply together, shreds multiply together, then shred is subtracted with no floor.
- **Enemy stacks bullet resist:** Hollow Point, Weakening or Crippling Headshot, Bullet Resist Shredder, or Armor
  Piercer (on proc, ignores resist and barriers).
- **Enemy has Dispel Magic or Unstoppable:** bait the cooldown (45 s / 60 s) before committing your stun.
  Cursed Relic still strips Metal Skin, Ethereal Shift and Divine Barrier, but not Unstoppable.

Item-specific traps (each item's own text, the wiki, and r/DeadlockTheGame comments, 2026):
- Tankbuster's bonus ignores spirit resist: barriers (Spirit Shielding) or a parry, not resist.
- Siphon Bullets' stolen health ignores healing modifiers: anti-heal does nothing; Plated Armor's on-hit prevention does.
- Cheat Death already cuts its owner's healing by 60% and clears non-stun debuffs: "curse it after it triggers" (Cursed Relic) or stun it.
- Cursed Relic locks items, so Dispel Magic can't answer it; Unstoppable makes it do nothing.
- Armor Piercer ignores bullet resist and deflection on proc; Metal Skin makes bullet shred pointless while it's up.
- Metal Skin does little against hybrids like Haze or Infernus, whose gun also deals spirit damage.
- Spellbreaker cuts single big spirit hits (it "completely counters" Paradox's carbine burst).
- The full per-item catalogue is in `src/deadlock_helper/counters.py`.

What top players actually do (this dataset):
- Against whole-team threats they adapt: spirit-heavy teams +12 points spirit resist held, gun-heavy +6 bullet
  defences, CC-heavy +6 status resist or cleanse, healing-heavy +5 anti-heal, melee-heavy +3 parry/melee resist.
- Against a single enemy item they barely change their build (answers are held about as often either way);
  exceptions include Spirit Burn, Crippling Headshot and Inhibitor after an enemy's Bullet Lifesteal.

### Known conflicts in sources

- **Lane souls:** ground orbs and melee/Rake auto-confirms both write to `gold_lane_creep`, while
  actively shot and uncontested auto-popped floating orbs both write to `gold_lane_creep_orbs`.
  That's why there's no "orb secure rate" metric, and why ground-orb expiration vs. melee confirms
  can only be bounded one-sidedly from metadata (`glc − glco = M + D_opp − U`).
- **Soul Urn payout:** floating orbs (Souls page) vs haunted souls (Map page).
- **Exact bullet resistances** of Shrines and Base Guardians differ between wiki sections.

## Sources

- Deadlock Wiki: [Update: September 29, 2026](https://deadlock.wiki/Update%3ASeptember_29%2C_2026), [Souls](https://deadlock.wiki/Souls),
  [Map (Cursed Apple)](https://deadlock.wiki/Map), [Death](https://deadlock.wiki/Death), [Extra Slots](https://deadlock.wiki/Extra_Slots),
  [Shrine](https://deadlock.wiki/Shrine), [Patron](https://deadlock.wiki/Patron), [Base Guardian](https://deadlock.wiki/Base_Guardian)
- Metabot: [Common beginner mistakes](https://metabot.gg/en/deadlock/guides/common-deadlock-beginner-mistakes) (updated 2026-10-15),
  [Souls, last-hitting and denying](https://metabot.gg/en/deadlock/guides/deadlock-souls-last-hitting-denying-guide) (updated 2026-10-15)
- Dignitas: [How to improve your farming](https://dignitas.gg/articles/how-to-improve-your-farming-in-deadlock) (Dec 2024, older patch)
- Counter-items: [Dispel Magic](https://deadlock.wiki/Dispel_Magic), [Debuff](https://deadlock.wiki/Debuff),
  [Healing Reduction](https://deadlock.wiki/Healing_Reduction), [Damage Resistance](https://deadlock.wiki/Damage_Resistance),
  [Unstoppable](https://deadlock.wiki/Unstoppable), [Reactive Barrier](https://deadlock.wiki/Reactive_Barrier),
  [Cursed Relic](https://deadlock.wiki/Cursed_Relic), [Armor Piercer](https://deadlock.wiki/Armor_Piercer);
  [TheBackdash counter item guide](https://thebackdash.com/gaming/deadlock-complete-counter-item-guide/) (Apr 2026)
- Protobuf enums (gold sources, objectives, damage matrix): [SteamDatabase/Protobufs](https://github.com/SteamDatabase/Protobufs)

## Game grades

Per-game letter grades (S, A+ … C-, D, F; `grades.py`; explained to players on the About page).

- **Method.** Every measure is set against benchmark games on the same hero (oriented so higher is better):
  players see its percentile, the score uses a robust z-score ((value − hero median) / spread, spread =
  max(IQR / 1.349, (q90 − q10) / 2.563), capped at ±3; measures with no spread on a hero are dropped for it;
  structure and mid-boss presence z-scores are scaled by n / (n + 3), n = events taken). Fighting uses hero
  damage plus ally healing and barriers per minute as one measure (as the game's MVP score does) and kills
  per 10 minutes. A measure without data in a game (no mid-boss taken; "Unspent Gold Minutes", which Valve's
  match data left out for most games of 2–22 Nov 2026) is dropped from its category, not set to average.
  Measures are averaged into five categories, weighted fighting 39%, farming 23%, objectives 15%, laning
  14%, staying alive 9%. The result is compared with the other players of the same game: 60% against the
  lobby average, 40% against the own team's average; players who left get no grade and are left out of both
  averages. The score's percentile among benchmark games on the same hero (all heroes' below 300 games)
  gives the letter by fixed cut-offs: S the top 5%, A+ 90–95th percentile, A 83–90, A- 75–83, B+ 63–75,
  B 42–63 (the median game), B- 32–42, C+ 24–32, C 17–24, C- 11–17, D 5–11, F the bottom 5%. S and F carry
  no plus or minus: they are the rare ends of the scale. Winning is not an input; the best player of each
  team is marked (MVP on the winners, ACE on the losers) as an award outside the grade.
- **Validation, first version** (held-out games, 2026-12): a formula fitted to winning reached AUC 0.91 for
  the result but only 0.2 consistency between halves of the same player's games (KDA: 0.89 / 0.34);
  comparing only within the team gave AUC 0.51 and half the top grades to losses. Win rate in other games
  could not be used as a skill target: matchmaking keeps it near 50% within a rank. Hence the 60/40 mix.
- **Validation, version 2** (2026-12-13, 25,039 games since the patch, leaver games aside; consistency over
  the 3,326 players with 20+ games). Skill target that doesn't use the result: within one game, the
  Spearman correlation between players' ranks and their scores, over the 2,650 games whose ranks spread at
  least 5 badge steps. With equal weights the categories' real share of the score's spread was farming 26%,
  staying alive 25%, objectives 19%, laning 17%, fighting 12% (fighting averages six measures, so it varies
  least), while their rank correlations were fighting 0.30, farming 0.22, objectives 0.14, laning 0.13,
  staying alive 0.11. A least-squares fit of the rank to the five categories (half the games, tested on the
  other half) gave fighting .58, farming .27, objectives .09, laning .06, staying alive 0; the weights used
  are halfway between that and equal. Old → new: rank correlation 0.27 → 0.31 (KDA 0.13), consistency
  0.78 → 0.80, AUC for the result 0.74 → 0.73, top-10% grades in losses 16% → 18%, our MVP = the game's MVP
  in 71% → 74% of 3,837 games. One score scale for all heroes gave 7–12% top-10% grades per hero (Solomon
  least, Haze most; it follows how much a hero's scores spread, r 0.83); per-hero scales make it 10% on
  every hero in the benchmark. Leavers (3.6% of games) used to get a grade (40% D/F) and lift the others,
  the other team most.
- **Version 3** (same day, after a player's game that read wrong: 6/7/4 with as many kills as the rest of
  the team, graded 11th of 12, while the game's MVP put them 3rd). Three defects: (1) percentiles against the
  high-level benchmark put the whole low-rank lobby at the 0–2nd percentile in farm and laning, so real
  differences vanished and rank-independent measures (denies, power-ups, presence) decided; (2) a hero that
  almost never heals sat at the 99th healing percentile for 44 healing a minute; (3) presence shares on 1–5
  structures swung whole categories. Robust z-scores, damage+healing as one measure, evidence scaling and
  kills per 10 minutes (weights refit the same way: influence halfway between equal and the rank fit) gave,
  version 2 → 3: rank correlation 0.31 → 0.32 (low-rank lobbies 0.29 → 0.31), consistency 0.80 → 0.81, AUC
  0.73 → 0.71, top-10% grades in losses 18% → 19%, our MVP = the game's MVP 74% → 77%, the game's top 3 in
  ours 66% → 68%. That game: 6th of 12, 2nd on the team (the game's MVP rank: 3rd).
- **Sources for the design.** Deadlock's MVP score as reverse-engineered by the community (z-scores per
  hero, no win term; https://github.com/Maxalon/DeadlockAnalytics), Riot's champion-and-role percentile
  grades, HLTV's equal-weight components; the common complaints (supports undervalued, unexplained
  grades, grades that follow the result) led to ally healing and objective damage in the measures, a
  per-category breakdown on every grade and the team component.
