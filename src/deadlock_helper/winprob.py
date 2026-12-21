"""Win chance over a game, and the moments that moved it most ("costliest moments" on a review).

A model of P(this team wins | the state of the game at time t), where the state is what a spectator
could count at that second:
  - t, the soul lead (souls, and as a share of all souls in the game),
  - the kill difference so far,
  - Guardians, Walkers, Base Guardians and Shrines each side has taken.
Everything is written from team 0's side and the training rows are mirrored (team 1's side, every
difference negated, the label flipped), and the prediction is averaged with its mirror, so the two
teams' chances always add up to 1.

Training rows are the game's stat snapshots (souls are exact there: every 3 minutes to 15:00, every 5
after); a review evaluates the model every SECOND_STEP seconds with souls interpolated between
snapshots. The model is fitted on the benchmark matches (high-level games) and checked separately on
the reviewed games of this app's users (low ranks): see `train` and the metrics it saves.

The moment list is not causal: it says how much the state changed across a fight, an objective or a
death, not what anyone should have done. Interpretation stays with the review text.
"""

from __future__ import annotations

import bisect
import json
import pickle
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from .config import Paths

VERSION = 1
# Heroes dead right now is left out on purpose: it adds almost nothing (log loss 0.5666 -> 0.5638 on
# held-out benchmark games) and swings back on every respawn, which made respawns read as moments.
FEATURES = ["t", "nw_k", "nw_share", "kills", "guardian", "walker", "base_guardian", "shrine"]
ANTI = [f for f in FEATURES if f != "t"]  # antisymmetric: negated on team 1's side
OBJECTIVES = ["guardian", "walker", "base_guardian", "shrine"]
SECOND_STEP = 10
MIN_SWING = 0.05  # a moment has to move the win chance by 5 points to be listed


def model_path(paths: Paths) -> Path:
    return paths.root / "cache" / "winprob" / f"model-v{VERSION}.pkl"


# ------------------------------------------------------------------ features, bulk (training)
def snapshot_features(stats: pl.LazyFrame, players: pl.LazyFrame, deaths: pl.LazyFrame, objectives: pl.LazyFrame,
                      matches: pl.LazyFrame) -> pl.DataFrame:
    """One row per (match, stat snapshot) with FEATURES from team 0's side and `won` (team 0 won)."""
    team = players.select("match_id", "player_slot", "team")
    nw = (stats.select("match_id", "player_slot", "time_s", "net_worth").join(team, on=["match_id", "player_slot"])
          .group_by("match_id", "time_s").agg(
              nw0=pl.col("net_worth").filter(pl.col("team") == 0).sum(), nw1=pl.col("net_worth").filter(pl.col("team") == 1).sum(),
              n0=(pl.col("team") == 0).sum(), n1=(pl.col("team") == 1).sum())
          .filter((pl.col("n0") >= 5) & (pl.col("n1") >= 5) & (pl.col("time_s") > 0)))
    m = matches.select("match_id", "duration_s", "winning_team")
    grid = (nw.join(m, on="match_id").filter(pl.col("time_s") < pl.col("duration_s"))
            .with_columns(t=pl.col("time_s") / 60, nw_k=(pl.col("nw0") - pl.col("nw1")) / 1000,
                          nw_share=(pl.col("nw0") - pl.col("nw1")) / (pl.col("nw0") + pl.col("nw1")).clip(1),
                          won=(pl.col("winning_team") == 0).cast(pl.Int8))
            .select("match_id", "time_s", "t", "nw_k", "nw_share", "won").sort("match_id", "time_s"))

    d = deaths.select("match_id", "player_slot", pl.col("time_s").alias("dt"), pl.col("death_duration_s").fill_null(0).alias("dur")).join(team, on=["match_id", "player_slot"])
    # Every event joined to every snapshot of its match, then filtered by time: a plain join is easy to
    # check (join_asof with `by` mixed up matches here even with sorted input).
    sign = pl.when(pl.col("team") == 1).then(1).otherwise(-1)  # team 1 losing a hero or a structure is team 0's gain
    snaps = grid.select("match_id", "time_s")
    # kills so far: team 1's deaths minus team 0's
    dk = (snaps.join(d.with_columns(k=sign), on="match_id").filter(pl.col("dt") <= pl.col("time_s"))
          .group_by("match_id", "time_s").agg(kills=pl.col("k").sum()))
    grid = grid.join(dk, on=["match_id", "time_s"], how="left")
    # structures taken so far, by kind; `team` owns the structure
    o = objectives.filter(pl.col("destroyed_s").is_not_null() & (pl.col("destroyed_s") > 0) & pl.col("objective").is_in(OBJECTIVES)).select(
        "match_id", "objective", pl.col("destroyed_s").alias("ot"), k=sign)
    ok = (snaps.join(o, on="match_id").filter(pl.col("ot") <= pl.col("time_s"))
          .group_by("match_id", "time_s").agg(**{n: pl.col("k").filter(pl.col("objective") == n).sum() for n in OBJECTIVES}))
    grid = grid.join(ok, on=["match_id", "time_s"], how="left").with_columns(pl.col("kills", *OBJECTIVES).fill_null(0))
    return grid.select("match_id", "time_s", *FEATURES, "won").sort("match_id", "time_s").collect()


def mirror(X: np.ndarray, y: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray | None]:
    """Team 1's side of the same rows: antisymmetric features negated, the label flipped."""
    Xm = X.copy()
    idx = [FEATURES.index(f) for f in ANTI]
    Xm[:, idx] = -Xm[:, idx]
    return Xm, None if y is None else 1 - y


# ------------------------------------------------------------------ the model
def _lin(A: np.ndarray) -> np.ndarray:
    """Logistic features: each difference as is, divided by sqrt(minutes) (a lead means more early),
    and times minutes/30."""
    tt = A[:, [0]]
    return np.hstack([A[:, 1:], A[:, 1:] / np.sqrt(tt + 1), A[:, 1:] * tt / 30])


class Logistic:
    """Logistic regression over _lin(X), no intercept (a symmetric game has none)."""

    def __init__(self, C: float = 1.0):
        from sklearn.linear_model import LogisticRegression
        from sklearn.preprocessing import StandardScaler

        self.sc, self.lr = StandardScaler(with_mean=False), LogisticRegression(C=C, max_iter=2000, fit_intercept=False)

    def fit(self, X: np.ndarray, y: np.ndarray) -> "Logistic":
        Z = _lin(X)
        self.lr.fit(self.sc.fit_transform(Z), y)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        return self.lr.predict_proba(self.sc.transform(_lin(X)))


@dataclass
class WinModel:
    """A fitted classifier, made symmetric, with a temperature: p = sigmoid(scale * logit(p_raw)).
    The scale is fitted on lower-rank games, where leads hold more often than in the benchmark."""
    clf: Any
    scale: float = 1.0
    metrics: dict[str, Any] = field(default_factory=dict)
    version: int = VERSION

    def predict(self, X: np.ndarray, scale: float | None = None) -> np.ndarray:
        """P(team 0 wins), symmetric: predict(mirror(X)) == 1 - predict(X)."""
        Xm, _ = mirror(X)
        p = (self.clf.predict_proba(X)[:, 1] + 1 - self.clf.predict_proba(Xm)[:, 1]) / 2
        p = np.clip(p, 1e-4, 1 - 1e-4)
        z = np.log(p / (1 - p)) * (self.scale if scale is None else scale)
        return 1 / (1 + np.exp(-z))


def _metrics(p: np.ndarray, y: np.ndarray, t: np.ndarray) -> dict[str, Any]:
    from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

    p = np.clip(p, 1e-4, 1 - 1e-4)
    out = {"n": int(len(y)), "log_loss": round(float(log_loss(y, p)), 4), "brier": round(float(brier_score_loss(y, p)), 4),
           "auc": round(float(roc_auc_score(y, p)), 4) if len(set(y)) > 1 else None}
    # calibration: mean predicted vs observed in deciles of the prediction
    bins = np.clip((p * 10).astype(int), 0, 9)
    out["calibration"] = [[round(float(p[bins == b].mean()), 3), round(float(y[bins == b].mean()), 3), int((bins == b).sum())]
                          for b in range(10) if (bins == b).sum() >= 20]
    out["by_minute"] = {f"{a}-{b}": round(float(roc_auc_score(y[s], p[s])), 3)
                        for a, b in ((0, 10), (10, 20), (20, 30), (30, 99)) if (s := (t >= a) & (t < b)).sum() > 50 and len(set(y[s])) > 1}
    return out


def train(paths: Paths, holdout_ids: set[int] | None = None, seed: int = 0, log=print) -> WinModel:
    """Fit on the benchmark matches (minus `holdout_ids`: this app's users' reviewed games, lower
    ranks), compare a logistic model with gradient boosting on 20% of matches held out, keep the one
    with the lower log loss, then fit the temperature on half of the user games and score it on the
    other half. Saves the model with its metrics."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.metrics import log_loss

    from .userdata import scan_mine

    scans = {t: scan_mine(paths, t) for t in ("stats", "players", "deaths", "objectives", "matches")}
    if any(v is None for v in scans.values()):
        raise RuntimeError("no built tables: run `deadlock-helper build` first")
    df = snapshot_features(scans["stats"], scans["players"], scans["deaths"], scans["objectives"], scans["matches"])
    holdout_ids = holdout_ids or set()
    users = df.filter(pl.col("match_id").is_in(list(holdout_ids)))
    bench = df.filter(~pl.col("match_id").is_in(list(holdout_ids)))
    ids = np.array(bench["match_id"].unique().sort().to_list())
    rng = np.random.default_rng(seed)
    test_ids = set(rng.choice(ids, size=len(ids) // 5, replace=False).tolist())
    is_test = bench["match_id"].is_in(list(test_ids)).to_numpy()
    X, y, t = bench.select(FEATURES).to_numpy().astype(float), bench["won"].to_numpy(), bench["t"].to_numpy()
    Xm, ym = mirror(X[~is_test], y[~is_test])
    Xtr, ytr = np.vstack([X[~is_test], Xm]), np.concatenate([y[~is_test], ym])
    log(f"{len(ids)} matches, {(~is_test).sum()} training snapshots (x2 mirrored), {is_test.sum()} test snapshots, {users.height} user-game snapshots")

    candidates = {
        "logistic": WinModel(Logistic().fit(Xtr, ytr)),
        "boosted": WinModel(HistGradientBoostingClassifier(max_iter=400, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=200,
                                                           l2_regularization=1.0, random_state=seed).fit(Xtr, ytr)),
    }
    metrics: dict[str, Any] = {k: _metrics(m.predict(X[is_test]), y[is_test], t[is_test]) for k, m in candidates.items()}
    pick = min(candidates, key=lambda k: metrics[k]["log_loss"])
    model = candidates[pick]
    metrics.update(model=pick, matches=len(ids), snapshots=int(len(X)))
    if users.height:
        uids = sorted(users["match_id"].unique().to_list())
        fit_ids = set(rng.choice(uids, size=len(uids) // 2, replace=False).tolist())
        is_fit = users["match_id"].is_in(list(fit_ids)).to_numpy()
        Xu, yu, tu = users.select(FEATURES).to_numpy().astype(float), users["won"].to_numpy(), users["t"].to_numpy()
        grid = np.arange(0.6, 2.01, 0.05)
        losses = [log_loss(yu[is_fit], np.clip(model.predict(Xu[is_fit], s), 1e-4, 1 - 1e-4)) for s in grid]
        model.scale = round(float(grid[int(np.argmin(losses))]), 2)
        before = _metrics(model.predict(Xu[~is_fit], 1.0), yu[~is_fit], tu[~is_fit])
        after = _metrics(model.predict(Xu[~is_fit]), yu[~is_fit], tu[~is_fit])
        fitted = model.scale
        if after["log_loss"] >= before["log_loss"]:  # no better on the other half: keep the benchmark's scale
            model.scale = 1.0
        metrics["user_games"] = {"matches": len(uids), "fitted_scale": fitted, "scale": model.scale, "before": before, "after": after}
    model.metrics = metrics
    f = model_path(paths)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_bytes(pickle.dumps(model))
    tmp.replace(f)
    f.with_suffix(".json").write_text(json.dumps(metrics, indent=1))
    return model


_loaded: dict[str, Any] = {}


def load(paths: Paths) -> WinModel | None:
    f = model_path(paths)
    if not f.exists():
        return None
    key = f"{f}:{f.stat().st_mtime}"
    if key not in _loaded:
        _loaded.clear()
        _loaded[key] = pickle.loads(f.read_bytes())
    return _loaded[key]


# ------------------------------------------------------------------ one game (a review)
def objective_kind(o: dict[str, Any]) -> str:
    """The structure's name as the objectives table writes it (features.OBJECTIVES)."""
    from .features import OBJECTIVES as KINDS

    return KINDS.get(o.get("team_objective_id"), ("unknown", None, None))[0]


def _cum_at(events: list[tuple[float, int]], t: float) -> int:
    """Sum of the values of (time, value) events (sorted by time) at or before t."""
    i = bisect.bisect_right([e[0] for e in events], t)
    return sum(v for _, v in events[:i])


def game_features(info: dict[str, Any], times: list[int]) -> np.ndarray:
    """FEATURES (team 0's side) at each time, from the raw match: souls interpolated between snapshots."""
    players = [p for p in info.get("players") or [] if p.get("team") in (0, 1)]
    team = {p["player_slot"]: p["team"] for p in players}
    snaps: dict[int, list[int]] = {}
    for p in players:
        for s in p.get("stats") or []:
            row = snaps.setdefault(int(s["time_stamp_s"]), [0, 0])
            row[p["team"]] += int(s.get("net_worth") or 0)
    pts = sorted(snaps.items())
    ts = [0] + [t for t, _ in pts]
    vals = [[0, 0]] + [v for _, v in pts]
    deaths = []
    for p in players:
        for d in p.get("death_details") or []:
            t0 = d.get("game_time_s")
            if t0 is not None:
                deaths.append((float(t0), 1 if p["team"] == 1 else -1, float(d.get("death_duration_s") or 0)))
    deaths.sort()
    kills = [(t0, k) for t0, k, _ in deaths]
    objs: dict[str, list[tuple[float, int]]] = {n: [] for n in OBJECTIVES}
    for o in info.get("objectives") or []:
        kind, t0 = objective_kind(o), o.get("destroyed_time_s")
        if kind in objs and t0:
            objs[kind].append((float(t0), 1 if o.get("team") == 1 else -1))
    for v in objs.values():
        v.sort()
    rows = []
    for t in times:
        i = max(0, bisect.bisect_right(ts, t) - 1)
        if i + 1 < len(ts):
            w = (t - ts[i]) / max(1, ts[i + 1] - ts[i])
            a = [vals[i][k] + (vals[i + 1][k] - vals[i][k]) * w for k in (0, 1)]
        else:
            a = vals[i]
        rows.append([t / 60, (a[0] - a[1]) / 1000, (a[0] - a[1]) / max(1, a[0] + a[1]), _cum_at(kills, t),
                     *[_cum_at(objs[n], t) for n in OBJECTIVES]])
    del team
    return np.array(rows, dtype=float)


def curve(model: WinModel, info: dict[str, Any], team: int) -> list[list[float]]:
    """[[t, P(your team wins)]] every SECOND_STEP seconds."""
    end = int(info.get("duration_s") or 0)
    # from the first stat snapshot (3:00): the model was fitted from there, and before it the soul
    # share is a ratio of two tiny numbers
    first = 180
    times = list(range(first, end, SECOND_STEP)) + [end]
    p = model.predict(game_features(info, times))
    if team == 1:
        p = 1 - p
    return [[0, 0.5]] + [[t, round(float(x), 4)] for t, x in zip(times, p)]


def moments(win: list[list[float]], review: dict[str, Any], info: dict[str, Any], limit: int = 3) -> dict[str, list[dict[str, Any]]]:
    """The stretches of the game that moved your team's win chance most, as {"cost": [...], "won": [...]}.
    Team fights, structures falling and your deaths each get a window; overlapping windows merge into
    one moment (a fight and the Guardian taken right after it are one swing, not two), scored as the
    change in win chance from its start to its end."""
    from .features import OBJECTIVE_LANE, OBJECTIVES as KINDS

    ts = [t for t, _ in win]

    def p_at(t: float) -> float:
        return win[min(len(ts) - 1, max(0, bisect.bisect_left(ts, t)))][1]

    team = review["player"]["team"]
    events = []
    for f in review.get("fights") or []:
        events.append({"kind": "fight", "start": f["start"] - 5, "end": f["end"] + 15, "t": f["start"], "you": f.get("you"),
                       "result": f.get("result"), "killed": f.get("killed"), "lost": f.get("lost")})
    for o in info.get("objectives") or []:
        t0, kind = o.get("destroyed_time_s"), objective_kind(o)
        if t0 and kind in OBJECTIVES:
            lane = KINDS.get(o.get("team_objective_id"), (None, None, None))[2]
            events.append({"kind": "objective", "start": t0 - 20, "end": t0 + 5, "t": t0, "objective": kind,
                           "lane": OBJECTIVE_LANE.get(lane) if lane else None, "lost_it": o.get("team") == team})
    for d in review.get("deaths") or []:
        events.append({"kind": "death", "start": d["t"] - 5, "end": d["t"] + 10, "t": d["t"], "killer": d.get("killer")})
    events.sort(key=lambda e: e["start"])
    clusters: list[dict[str, Any]] = []
    for e in events:
        if clusters and e["start"] <= clusters[-1]["end"]:
            c = clusters[-1]
            c["end"] = max(c["end"], e["end"])
            c["events"].append(e)
        else:
            clusters.append({"start": e["start"], "end": e["end"], "events": [e]})
    out = []
    for c in clusters:
        ev = c["events"]
        fights = [e for e in ev if e["kind"] == "fight"]
        before, after = p_at(c["start"]), p_at(c["end"])
        out.append({
            "start": max(0, c["start"]), "end": c["end"], "t": min(e["t"] for e in ev),
            "before": before, "after": after, "delta": round(after - before, 4),
            "fights": [{k: e[k] for k in ("t", "you", "result", "killed", "lost")} for e in fights],
            "taken": [{"t": e["t"], "objective": e["objective"], "lane": e["lane"]} for e in ev if e["kind"] == "objective" and not e["lost_it"]],
            "lost": [{"t": e["t"], "objective": e["objective"], "lane": e["lane"]} for e in ev if e["kind"] == "objective" and e["lost_it"]],
            "your_deaths": [{"t": e["t"], "killer": e["killer"]} for e in ev if e["kind"] == "death"],
        })
    cost = sorted((m for m in out if m["delta"] <= -MIN_SWING), key=lambda m: m["delta"])[:limit]
    best = sorted((m for m in out if m["delta"] >= MIN_SWING), key=lambda m: -m["delta"])[:limit]
    # how much of the change happened in no moment at all: souls piling up between fights
    lo, hi = min(p for _, p in win), max(p for _, p in win)
    moved = sum(abs(m["delta"]) for m in out)
    path = sum(abs(b[1] - a[1]) for a, b in zip(win, win[1:]))
    return {"cost": cost, "won": best, "between_share": round(max(0.0, 1 - moved / path), 3) if path else None,
            "range": [lo, hi]}


def ensure_model(paths: Paths, holdout_ids: set[int], log=print) -> WinModel | None:
    """The saved model, trained now when there is none for this VERSION (about 10 seconds)."""
    m = load(paths)
    if m is not None and getattr(m, "version", None) == VERSION:
        return m
    try:
        return train(paths, holdout_ids, log=log)
    except RuntimeError:
        return None
