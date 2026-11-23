# deadlock-helper

Collects high-level Deadlock matches from the public [deadlock-api.com](https://deadlock-api.com)
and turns them into tidy tables for analysing itemization and movement. Positions come every
second, along with item buy/sell times and soul sources.

## Setup

```sh
uv sync
cp .env.example .env     # then fill in what you want (all optional)
uv run pytest            # 40 tests, offline (fixture = a real match, trimmed)
```

Settings in `.env` (gitignored):

- `DEADLOCK_ACCOUNT_ID`: your account, for "My matches".
- `ANTHROPIC_API_KEY`: written match reviews with Claude. Without it you get the numbers only.
- `DEADLOCK_API_KEY` (optional): higher deadlock-api.com rate limits.
- `DEADLOCK_DATA_DIR` (optional): store data somewhere other than `./data`.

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
  - **Recurring gaps:** measures below leaderboard players in most of your games, one per family.
    Each shows your usual value, players at your level (after `peers`), top players, and
    your usual rank inside your own lobbies.
  - **Habits:** how you die (alone, outnumbered, enemy half) and items you keep skipping.
  - **Training plan:** three habits to practise, written by Claude from those patterns (optional).
  - **Progress:** each measure across your games (souls at 10:00, last hits, hero damage, structures,
    time dead, team fights, and more), with a 5-game running median next to top players and your level.
  - **Games:** the list, each with a review and a replay.
  - Filter by hero. `#/player/<account>` opens anyone else's games.
- **Plan a game:** pick your hero and the enemy team during hero select or the loading screen.
  - Your win rate against each enemy, and how often you win the lane against them.
  - The playstyle and published builds that did best against that lineup.
  - Items players buy more often against those heroes, flagged when you usually skip them.
  - Numbers to aim for (souls at 10:00, when to leave lane, item timings), next to your usual ones.
  - Reminders from your own games on that hero.
- **Review** (open from a game), in tabs:
  - **Summary:** written review, biggest gaps vs top players, your rank in that lobby.
  - **Fights:** every team fight, with what you were doing (fought / died first / dead / not there) and the result.
  - **Deaths:** each with replay links.
  - **Items:** core items skipped or late, counter-items, resists vs damage taken.
  - **All numbers.**
- **Replay:** every player's position each second, with trails. Click a player to follow them
  and see their inventory by category. `?t=900` opens at 15:00, `?slot=` preselects a player.
- **Pro matches:** recent high-level games, filtered by hero or by number of leaderboard players.
- **Heroes**, in tabs per hero:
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
  - a movement curve: share of each minute in own lane, other lanes, jungle, base or dead;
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
