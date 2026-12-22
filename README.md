# deadlock-helper

Collects high-level Deadlock matches from the public [deadlock-api.com](https://deadlock-api.com)
and turns them into tidy tables for analysing itemization and movement. Positions come every
second, along with item buy/sell times and soul sources.

## Setup

```sh
uv sync
cp .env.example .env     # then fill in what you want (all optional)
uv run pytest            # 96 tests, offline (fixture = a real match, trimmed)
```

Settings live on the app's **Settings** page (`#/settings`): your account, the Claude key and
model, the deadlock-api key, the cache size and, in lite mode, pack updates. They're saved in
`<data dir>/settings.json` (owner-only file, never packed) and win over the same values in `.env`
(gitignored), which still works:

- `DEADLOCK_ACCOUNT_ID`: your account, for "My matches". Without it the page asks once (Steam
  profile link or account id) and remembers the answer in that browser.
- `ANTHROPIC_API_KEY`: written match reviews with Claude. Without it you get the numbers only.
- `DEADLOCK_API_KEY` (optional): higher deadlock-api.com rate limits.
- `DEADLOCK_DATA_DIR` (optional): store data somewhere other than `./data`.
- `DEADLOCK_CACHE_MB` (optional, lite mode only): how much downloaded match data to keep (default 500).
- `DEADLOCK_COACH_MODEL` (optional): `claude-opus-5-5` (default), `claude-sonnet-5-5` or `claude-haiku-5-5`.

The page only changes settings from the computer running the app: the server refuses writes from
other sites (Origin check) and, when it listens on 127.0.0.1, requests addressed to any other host
name (DNS rebinding). Keys are never sent back to the page, only their last four characters.

What the analytics measure and why, with sources: [docs/game-knowledge.md](docs/game-knowledge.md).

## Pipeline

```sh
uv run deadlock-helper discover --days 14          # leaderboards -> seed players -> their recent matches
uv run deadlock-helper download --min-seed-players 4 --limit 2000
uv run deadlock-helper build                       # raw JSON -> parquet tables (incremental)
uv run deadlock-helper builds                      # in-game published builds those players used
uv run deadlock-helper status
```

A benchmark at your own level, next to the leaderboard one:

```sh
uv run deadlock-helper peers                       # recent games of the players you get matched with
```

Or all of it in one go, limited to the latest major patch. It also sets the benchmark window,
so older-patch games stop counting as benchmarks:

```sh
uv run deadlock-helper refresh
uv run deadlock-helper schedule install            # daily refresh + peers at 06:00 (macOS launchd)
uv run deadlock-helper schedule status             # or: schedule remove
```

`schedule install` adds a launchd job (`~/Library/LaunchAgents/com.deadlock-helper.refresh.plist`)
that runs `refresh` then `peers` every morning, or when the Mac next wakes if it was asleep.
Output goes to `data/refresh.log`. On other systems it prints a crontab line instead.

### Web UI

```sh
uv run deadlock-helper serve        # http://127.0.0.1:8765, opens a browser tab (--no-browser to skip)
```

- **My games** (home): your recent games and what keeps coming back across them, in tabs.
  - **Overview:** pick the games it covers (last 20, last 50, since the patch, all games), in this order:
    - the record with each game as a mark, souls per minute, deaths, denies, KDA, game length and streak, with the
      change against the same number of games before (match history: every game, no download);
    - the one thing to work on next game;
    - your game against players at your level as seven skills (laning, farming, staying alive, fighting, objectives,
      items, miscellaneous: headshots, missed shots, permanent power-ups and, for heroes that build them, ability
      stacks such as Vindicta's Assassinate or Grey Talon's Guided Owl), each the typical percentile of your games
      among theirs, opening to the measures behind it. Stacks come from the game's per-player `ability_stats`
      (table `hero_stacks`; games built before it are read from the raw matches once, in the background);
    - your winning numbers: per measure, the value that best splits your own wins from losses ("1 death or fewer
      from 10:00 to 20:00: 12 of 16 won"), drawn as a dot per game;
    - where your results change: game in a session, right after a win or losses, game length, time of day, side;
    - your sessions: how long they run, win rate by session length, and what happened when you played on after
      two losses in a row;
    - your heroes (all heroes view) with the skill profile per hero; how you die, with a map of your deaths (your
      base always at the bottom); how steady your games are (every game on a line per measure); the recurring gaps;
      where souls at 10:00 came from; lanes judged against how each matchup usually goes at 10:00, and enemy heroes;
      what changes when you win; items you keep skipping; personal bests; and the training plan.
    The parts from reviewed games read the newest 40 of the window (each is downloaded and compared with top
    players). What to show follows what coaching guides and stat sites agree matters (deaths, souls per minute,
    laning, objectives, hero pool, sessions); KDA and accuracy are left out of the headline on purpose.
  - **Recurring gaps:** measures below leaderboard players in most of your games, one per family.
    Each shows your usual value, players at your level (after `peers`), top players, and
    your usual rank inside your own lobbies.
  - **Habits:** how you die (alone, outnumbered, enemy half) and items you keep skipping.
  - **Training plan:** three habits to practise, written by Claude from those patterns (optional).
  - **Progress:** each measure across your games (souls at 10:00, trooper souls by 10:00, hero damage, structures,
    time dead, team fights, and more), with a 5-game running median next to top players and your level.
  - **Games:** the list, each with a review and a replay.
  - **Badges:** bronze / silver / gold medals for things done in your last 20 games (Lane Bully, Converter,
    Comeback Kid, Untouchable, …: 30, plus 5 roasts you can hide), each with how rare that tier is in the benchmark
    and a link to the game that earned it. "Top x% on your hero" badges use per-hero cut-offs, so a support isn't
    judged on farm. Career badges (mastery, win streak, hero pool) come from the whole match history. Rules and
    cut-offs are in `badges.py`; thresholds and rarity are cached per data version in `data/cache/badges/`.
  - Filter by hero. `#/player/<account>` opens anyone else's games.
- **Friends:** the people you play with. Players who were in your party twice or more are suggested
  (deadlock-api's mate stats); add anyone by account id or Steam link. The list is `data/friends.json`,
  kept per account. A friend's page has four tabs:
  - **Together:** win rate together vs each of you without the other (since your first game together),
    games against each other, hero pairs, who ends richer, the games with both reviews and the replay, squad badges.
  - **Compare:** your last 50 games each side by side (win rate, KDA, souls per minute, denies, …),
    recent form, rank, hero pools with the heroes you share.
  - **Teamwork:** downloads up to 10 games together and reads both players' positions: time within 25 m of each
    other (by phase, in wins vs losses), team fights taken together or alone and their win rate, deaths with the
    other one close, laning together, and both players' numbers in those same games.
  - **Badges:** both trophy cases, badge by badge.
  Any player page (`#/player/<account>`) has "Compare with you" and "Add to friends".
- **Plan a game:** pick your hero and the enemy team during hero select or the loading screen.
  - Your win rate against each enemy, and how often you win the lane against them.
  - The playstyle and published builds that did best against that lineup.
  - Items players buy more often against those heroes, flagged when you usually skip them.
  - What the lineup brings: stuns and silences, healing, spirit vs bullet damage, estimated from what those
    heroes usually do, with the items top players buy against it.
  - Numbers to aim for (souls at 10:00, when to leave lane, item timings), next to your usual ones.
  - Reminders from your own games on that hero.
- **Review** (open from a game), in tabs:
  - **Game grade** at the top: S (top 5%), A+ … C-, D, F (bottom 5%) for how you played next to the other
    eleven players (hero-relative percentiles in five categories, 60% against the lobby and 40% against your
    team, letters by fixed percentile cut-offs, median game = B), the categories that lifted or held it back, every player's grade,
    and the best player of each team. The About page explains the formula and how it was chosen
    (`grades.py`, `docs/game-knowledge.md`). Grades also appear on the Overview's game marks, with your
    typical grade for the window.
  - **Summary:** written review, biggest gaps vs top players, your rank in that lobby.
  - **Fights:** every team fight, with what you were doing (fought / died first / dead / not there) and the result.
  - **Deaths:** each with replay links.
  - **Items:** core items skipped or late, counter-items, resists vs damage taken.
  - **Threats:** what the enemy did to you (CC by type and hero, healing, damage mix, resist stacked
    against your damage), who did it with which items, and whether you bought the answer and when.
  - **Time:** what you were doing in each phase (fighting, farming, objectives, in lane, moving, idle)
    next to top players and players at your level, and how often a teammate was nearby.
  - **All numbers.**
- **Replay:** every player's position each second, with trails. Map layers: camps (from their spawn time;
  ringed while a team farms them, dimmed for 90 s after), the mid-boss while alive, bridge power-ups
  (hidden once a hero steps on them, inferred; respawn assumed every 5 minutes), urn spawns, pads and rifts. Click a player to follow them
  and see their inventory by category. `?t=900` opens at 15:00, `?slot=` preselects a player.
- **Counter-items:**
  - **Threat → answer:** for each threat, how often top players buy the answer when it's high vs otherwise,
    compared within the same hero, with the usual timing.
  - **Buy vs buy:** pick an item (by default only items that call for an answer). It lists the items that
    answer it (curated in `counters.py` from the wiki, guides and r/DeadlockTheGame threads) and whether
    high-level players hold them more often 8 minutes after it appears than in games of the same hero
    without it. Mostly they don't: answers are bought proactively. Real reactions are marked.
- **Pro matches:** recent high-level games, filtered by hero or by number of leaderboard players.
- **Heroes** list, grouped by community role (late carry, off carry, frontliner, support, pick; from
  TPose Gaming's all-hero list, cross-checked with Metabot), by measured farm priority (core / flex / low
  farm), Valve's hero type, or gun / hybrid / spirit. Sort by games, win rate or name; filter by any tag.
  Measured tags: farm priority (how often a top-2 earner on its team), lane lean (mid or side, only when
  clearly off a third), gun/spirit (what players build), Hard CC, Sustain, Frontline, Early jungler.
  Valve's complexity and hero-card tags come from the game data.
- **Heroes**, in tabs per hero:
  - **By rank:** the hero at every rank tier (Initiate to Eternus) from deadlock-api.com's analytics over every ranked
    match since the patch: win rate around 50% with the hero's place among all heroes, pick rate, how souls, damage,
    objective damage, denies, deaths, KDA, accuracy and headshots change with rank, and at one tier the items
    (share of games, win rate against the hero's) and the most common ability orders. Cached for a day
    (`data/cache/heroranks/`); the first view of a hero makes about 22 API calls.
  - **Abilities:** what each ability does (the game's own text and numbers, upgrade tiers I/II/III) and how
    players level them: unlock orders, upgraded first, maxed first, share of points by 15:00. Hovering any
    ability anywhere shows the same card.
  - **Top players:** leaderboard players with 6+ games on the hero, by ladder rank or by (shrunk) win rate
    on it, with their usual style and build, the numbers where they differ most from other players of the
    hero, signature items, and replays.
  - **Playstyles:** 3–6 per hero, in two levels:
    - **families**, the main split (gun / spirit / tanky);
    - **variants** inside a family (jungles early, roams, which ability is maxed, signature item).

    Each style shows its core build by phase, ability order, game plan in numbers, the
    in-game builds its players picked, and example replays.
  - **Builds:** the published in-game builds players actually used, with games and win rate.
  - **Lanes:** for each hero met in lane, how often the lane is won (more souls than the lane
    opponents at 10:00), early items bought more in that matchup, and how won lanes differed.
    Each build page has the author's plan section by section, author notes, how many of
    its players bought each item, what they add, and replays.
  - a movement curve: share of each minute by activity (team fight, trading, objectives, farming, in lane,
    moving, base, idle, dead) or by place (own lane, other lanes, jungle, base);
  - when each item is bought (median and middle half);
  - what changes when the enemy has a given hero or item.
  - Switch between everyone and leaderboard players only.

It runs on the parquet tables. Rerun `build` while it's running and it picks up new matches.
Charts load Observable Plot from jsdelivr, and hero and item art comes from the deadlock-api
asset bucket, so it needs an internet connection.

One match in the terminal, without the pipeline (it downloads the match if needed):

```sh
uv run deadlock-helper match 136836838             # laning and movement table per player
```

Measured costs: discovering Oceania only (67 seed accounts) took 7 s. Each match history is
about 1 MB, so all regions (about 2,000 seeds) means about 2 GB of transfer and a few minutes.
Downloads run at about 8 matches/s and take about 250 KB per match gzipped. Built tables take
about 200 KB per match.

### What counts as "high level"

The API returns rank badges as 0 everywhere, so rank can't be filtered on directly. Instead:

1. Take every regional leaderboard entry (about 2,300 players).
2. Entries list *possible* account ids, because names collide. Entries with at most
   `--max-candidates` ids (default 3) become seeds. That's about 2,000 accounts.
3. Score each match by how many seed accounts played in it (`n_seed_players`).

A wrong seed id rarely shares matches with other top players, so co-occurrence filters it out.
In a test sample, every match with 4 or more seeds turned out to have 5–9 leaderboard players
once all 12 accounts were known. Players get leaderboard labels (`lb_rank`, `lb_region`,
`lb_candidates`) when built, so you can train on top players' decisions only.

## Sharing: benchmark packs (lite mode)

The full data is several GB of matches. A friend needs none of them, only what they add up to:

```sh
deadlock-helper pack ~/dh-pack     # ~60 MB: the benchmark's results, map grids, game assets
```

A pack holds no benchmark match data at all (`summary.py`), only:

- **The finished hero, counter-item and match-list data**, from the same functions the pages use:
  - hero overviews, playstyles, lanes and lane matchups, builds, top players;
  - counter-items per enemy hero and per enemy item;
  - threat answers and item responses.
- **Reference distributions:** per hero, playstyle and rank tier, each review measure stored in a
  few numbers (`sketch.py`). Counts and shares like 1/3 keep their exact distribution, so verdicts
  are identical. Continuous measures keep 53 quantiles, so percentiles are within about a point.
  Also stored: where the souls at 10:00 came from, investment timings, time use and the damage mix.
- **Plan counts:** wins per playstyle, published build and enemy hero (`planner.py`). The plan is
  rebuilt from these sums, so it's exact.
- **Playstyle models** as plain numbers, assigning a game to the same style as the fitted model.
- Badge cut-offs and rarity, and map benchmarks per rank tier and hero (time per zone, deaths,
  plus `heat_grids.parquet`).

Rank tiers come from the tier matches (`deadlock-helper tiers`): add lower tiers there and the pack
covers them for kilobytes.

Your own app uses the same summaries, computed from the rows, so both give the same reviews.
Example games are just match ids: opening one downloads it like any other game.

The pack is a folder with `manifest.json` (size and sha256 of every file). Host it anywhere static.
A friend then runs:

```sh
uv tool install git+<this repo>
DEADLOCK_DATA_DIR=~/dh-data deadlock-helper sync https://…/dh-pack    # again later: fetches only new files
DEADLOCK_DATA_DIR=~/dh-data deadlock-helper serve
```

Everything after that is in the app: My games asks for their account, and Settings takes their own
Claude key (optional), checks the pack for updates and downloads them.

A synced data dir is in **lite mode** (`pack.json`):

- **Their own games and replays** are downloaded from deadlock-api.com when first opened. Raw files
  are a cache capped at `DEADLOCK_CACHE_MB`, least recently opened evicted first.
- **Each game opened** is kept as a small local copy in `data/local/tables/` (positions included),
  so reviews, the map, badges and the level estimate work without downloading it again.
- **"Your level"** is the median current rank (deadlock-api `/v1/players/rank`) of the co-players
  in their last 20 games. "Your level" uses that tier or the one below; "one tier up" uses the
  next tier with games in the pack.

`sync` refuses a data dir that holds full data, so it can't turn your raw matches into an evictable
cache. It also only writes paths inside the data dir: never `raw/`, `local/`, `pack.json`,
`settings.json` or `friends.json`. Packs of the older format (format 1, the tables themselves) are
refused: make a new one.

## Tables

`data/tables/<table>/part-*.parquet`. Read them with `deadlock_helper.build.scan(paths, "items")`,
or directly with polars or DuckDB (`SELECT * FROM 'data/tables/items/*.parquet'`).

| table | one row per | notes |
|---|---|---|
| `matches` | match | duration, winner, `n_leaderboard_players`, bans |
| `players` | player in match | hero, lane, K/D/A, net worth, won, leaderboard label |
| `items` | purchase | `item_type == "upgrade"` = shop item (`"ability"` = ability points); `bought_at_s`, `sold_at_s` |
| `stats` | player snapshot (every 3–5 min) | souls by source (lane/neutral/boss/...), damage, healing |
| `deaths` | death | victim/killer slot, positions, time to kill |
| `positions` | player × game second | world x/y, health, `combat_type` (0 out, 1 player, 2 lane creeps/objectives, 3 neutral camps), `move_type`, `zone`, `lane` |
| `zone_minutes` | player × minute | seconds in each zone and in each combat type, which makes good model features |
| `objectives` | structure | Guardian / Walker / Base Guardian / Shrine / Patron: owner, lane, destroyed time |
| `damage` | dealer → target × stat × source | damage, lethal, healing, crowd control; source kind bullet / ability / melee / item |
| `sources` | dealer → target × stat × named source | damage / healing / heal prevented / CC by type (ms) / damage absorbed by resist or barrier; `first_s` = first 3-min sample with a value |
| `activity_minutes` | player × minute | seconds in each activity (`activity.py`) and with a teammate within 2,500 units |
| `player_extra` | player in match | structures lost while dead, deaths before the enemy mid-boss, won team fights turned into objectives, fights missed while farming / joined late, and the game's own counters (unspent souls over time, power-ups, parries) (`impact.py`) |
| `fights` | fight | skirmish or team fight: time, place, heroes per side, deaths, winner (`fights.py`) |
| `player_features` | player in match | ~70 metrics used for benchmarks, playstyles and reviews (`features.py`) |

Zones (`geometry.ZONES`): `dead, base_own, base_enemy, lane_own, lane_other, jungle_own, jungle_enemy`.

## Things that are not obvious

- **Path time drift:** 69% of player paths in high-level matches have extra or missing
  samples (median +8, up to +171), so path index is not game second. `build` re-aligns
  every path, using deaths as anchors: health hits 0 at `game_time_s + 1`.
  - Death-position error, 99th percentile: 11,494 units raw, 547 aligned.
  - Health is 0 right after 99.2% of deaths after alignment.
  - Paths that end early (abandons) are truncated, not stretched.
- **Zones are a heuristic:**
  - "In lane" means within 1,100 units of the lane's zipline (early laners are inside about 88% of the time).
  - Base means |y| ≥ 7,500.
  - Camps often sit next to lanes, so for "is farming jungle" prefer `combat_type == 3` or
    the `gold_neutral_creep` share in `stats`.
- **Patches:** item and map changes go stale fast. Filter by `start_time` to one patch
  window before training.
- **Counter-buys are descriptive:**
  - "Against Wraith" means Wraith was on the enemy team. "Against an item" means an enemy
    bought it at any point in the match.
  - Rows are sorted by a two-proportion z-score, so a big change on a tiny sample doesn't top the list.
  - "Win rate when bought" is confounded: rich teams buy more.
- **Counter-items** (`counterplay.py`):
  - Items are grouped by their properties (status resist, anti-heal, spirit/bullet shred, resist,
    stun/silence), plus a few by class name (Reactive Barrier, Dispel Magic, Cursed Relic), so renames don't break it.
  - Threats are measured on the enemy side (CC the enemy team put on your team, the enemy's damage mix,
    resist items they had by 20:00), because your own answer lowers your personal numbers (status
    resist shortens your stuns). Reviews show both.
  - Buy vs buy counts only purchases in the 8 minutes after the trigger, uses games still running then,
    and compares within each hero before pooling. Without that, late items look like answers to everything.
- **Soul Urn:** not measured. Matches don't record urn carriers or deliveries, and heroes at the six spawn
  points after each urn spawn barely differ from any other minute (the spawns sit next to lanes).
- **Fight measures checked against wins:** won fights turned into objectives (winners 70%, losers 40%) and
  structures lost while dead (1.0 vs 4.6) separate wins clearly; fights missed while farming and late joins
  don't (winners do slightly more), so reviews show them without a verdict. "Souls held unspent" is the
  game's own counter divided by income, since richer players simply hold more.
- **Activities:** a second spent shooting troopers next to a standing enemy Guardian or Walker, in the enemy
  base or in the mid-boss pit is "objectives". Hero combat outside team fights is "trading / skirmish",
  which in lane early on is trading with the lane opponent. Out of combat in a lane is "in lane, no fight".
- **New tables on old data:** `build` backfills `sources` and `activity_minutes` for parts built before they
  existed (from raw files and the built positions), so no `--rebuild` is needed.
- **Protected players:** players who opted out of tracking (HTTP 403) are skipped and cached as empty.
- **Your level:** matchmaking pairs similar players, so the other 11 players in your games
  are around your level, and so are their other recent games.
  - `peers` collects up to 400 of those games. They become the "your level" benchmark:
    per hero when there are 30+ games, otherwise across all heroes.
  - Your own rows are excluded.
- **Benchmarks use only matches with 4+ leaderboard players.** Your own downloaded matches
  never become the benchmark.
  - Reviews compare against leaderboard players on the same hero, narrowed to your closest
    playstyle when it has 40+ games. Expect most numbers to be below them.
- **Lane swaps:** "own lane" is the lane a player actually laned in (60%+ of in-lane time,
  1:30–7:00), not the assigned one. About 2% of players swap.
- **Team fights:** heroes from both teams in hero-vs-hero combat within 2,200 units,
  linked across seconds. A team fight has 6+ heroes with at least 2 per side.
  - The mid-boss sits at the map centre, learned from where players stand when it dies:
    64% of all living players are within 2,500 units then.
- **Variants:** a playstyle family is only split into variants if the split beats the same
  clustering on column-shuffled data, so random noise doesn't produce fake variants.
- **Playstyle win rates are descriptive.** A style's players may simply be better, so the
  win rate says nothing about whether the style itself wins.
- **Ranges and shrinkage:** win rates show a 95% Wilson range. Lineup and lane numbers are pulled
  toward the hero's overall rate (20 games' weight; a style's overall rate toward the hero's with
  60), so a handful of games can't top a list.
- **Accuracy checks:** `deadlock-helper validate` (also the *About the data* page) compares our
  estimates with what each match records directly. On 300 recent matches:
  - Path timing: our position at each death is a median 268 units from the death feed's
    position (1,407 if our clock were 10 s off).
  - Zones: 99.5% of players with 800+ neutral souls by 10:00 are ones we placed in the jungle;
    median neutral souls rise from 138 (under 30 s in the jungle) to 844 (3+ minutes).
  - Fights: 99.2% of killers in a detected fight are heroes we counted in it; the team-fight
    winner takes the next structure within 90 s 71% of the time.

Data: [deadlock-api.com](https://deadlock-api.com), a community project. Please keep request
rates polite.
