# deadlock-helper

Collects high-level Deadlock matches from the public [deadlock-api.com](https://deadlock-api.com)
and turns them into tidy tables for analysing itemization and movement. Positions come every
second, along with item buy/sell times and soul sources.

## Setup

```sh
uv sync
cp .env.example .env     # then fill in what you want (all optional)
uv run pytest            # 35 tests, offline (fixture = a real match, trimmed)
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

### Web UI

```sh
uv run deadlock-helper serve        # http://127.0.0.1:8765, opens a browser tab (--no-browser to skip)
```

- **Matches:** recent high-level games. Filter by hero or by how many leaderboard players took part.
- **Match replay:**
  - every player's position each second on the minimap, with trails;
  - live K/D, souls, zone and inventory at the current moment;
  - a zone timeline per player (click or drag it to jump).
  - Space plays or pauses, arrow keys step through time. `#/match/<id>?t=900` opens at 15:00.
- **My matches → Review**: one of your games compared with leaderboard players on the same
  hero and closest playstyle.
  - **Gaps and strengths:** souls at 10/20 min, last-hit rate, lane result, deaths
    (phase, isolated, outnumbered, while rich, time dead), souls lost on death, objective
    presence, item timings, damage, accuracy.
  - **Deaths:** each with replay links.
  - **Items:** core items you skipped or bought late, counter-items against that enemy team,
    and resists vs the damage type you took.
  - **Written review (Claude):** optional. It turns all of this into three concrete changes.
- **Heroes**, per hero:
  - **Playstyles:** games grouped by items, ability focus, damage type, movement and income
    mix. Each style shows its core build by phase, ability order, game plan in numbers, the
    in-game builds its players picked, and example replays.
  - a movement curve: share of each minute in own lane, other lanes, jungle, base or dead;
  - when each item is bought (median and middle half);
  - what changes when the enemy has a given hero or item.
  - Switch between everyone and leaderboard players only.

It runs on the parquet tables. Rerun `build` while it's running and it picks up new matches.
Charts load Observable Plot from jsdelivr, and hero and item art comes from the deadlock-api
asset bucket, so it needs an internet connection.

One match in the terminal, without the pipeline (it downloads the match if needed):

```sh
uv run deadlock-helper match 136836838             # text table + data/reports/<id>_{timeline,paths}.png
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
| `player_features` | player in match | ~60 metrics used for benchmarks, playstyles and reviews (`features.py`) |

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
- **Benchmarks use only matches with 4+ leaderboard players.** Your own downloaded matches
  never become the benchmark.
  - Reviews compare against leaderboard players on the same hero, narrowed to your closest
    playstyle when it has 40+ games. Expect most numbers to be below them.
- **Lane swaps:** "own lane" is the lane a player actually laned in (60%+ of in-lane time,
  1:30–7:00), not the assigned one. About 2% of players swap.
- **Playstyle win rates are descriptive.** A style's players may simply be better, so the
  win rate says nothing about whether the style itself wins.

Data: [deadlock-api.com](https://deadlock-api.com), a community project. Please keep request
rates polite.
