import polars as pl

from deadlock_helper.activity import ACTIVITIES
from deadlock_helper.analysis import activity_shares


def test_activity_minutes_cover_every_second(tables):
    am = tables["activity_minutes"]
    pos = tables["positions"]
    assert am["player_slot"].n_unique() == pos["player_slot"].n_unique()
    cols = [f"a_{a}" for a in ACTIVITIES]
    per_minute = am.with_columns(total=pl.sum_horizontal([pl.col(c).cast(pl.Int32) for c in cols]))
    seconds = pos.group_by("player_slot", (pl.col("t") // 60).alias("minute")).agg(n=pl.len())
    joined = per_minute.join(seconds, on=["player_slot", "minute"])
    assert (joined["total"] == joined["n"]).all()
    # dead seconds are exactly the seconds at 0 health
    dead = pos.filter(pl.col("health") <= 0).group_by("player_slot").agg(n=pl.len())
    am_dead = am.group_by("player_slot").agg(n=pl.col("a_dead").cast(pl.Int32).sum())
    assert dict(dead.iter_rows()) == {k: v for k, v in am_dead.iter_rows() if v}
    # grouped only counts alive seconds
    assert (per_minute["grouped"].cast(pl.Int32) <= per_minute["total"] - per_minute["a_dead"].cast(pl.Int32)).all()


def test_activity_shares_sum_to_one(tables):
    sh = activity_shares(tables["activity_minutes"])
    assert set(sh["phase"].unique()) <= {"0_10", "10_20", "20_plus"}
    total = sh.select(pl.sum_horizontal(list(ACTIVITIES)))
    assert ((total.to_series() - 1).abs() < 1e-9).all()
    assert sh["grouped_share"].drop_nulls().is_between(0, 1).all()
