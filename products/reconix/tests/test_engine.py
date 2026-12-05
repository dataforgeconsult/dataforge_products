"""Engine tests on local Spark: matching semantics, chained legs, sinks, checkpoint + resume."""
import pytest

from reconix.config.loader import load_config
from reconix.config.models import LegConfig
from reconix.engine.legs import compute_leg_metrics, run_leg


def _leg(**kw):
    base = dict(name="t", left="a", right="b", keys=[{"left": "id", "right": "id"}],
                compare=[{"left": "amt", "right": "amt", "type": "numeric", "tolerance": 0.01}])
    base.update(kw)
    return LegConfig.model_validate(base)


@pytest.fixture
def frames(spark):
    a = spark.createDataFrame([(1, 10.0), (2, 20.0), (3, 30.0), (4, 40.0), (5, 50.0)], "id INT, amt DOUBLE")
    b = spark.createDataFrame([(1, 10.0), (2, 20.005), (3, 31.0), (6, 60.0), (7, 70.0), (7, 70.0)], "id INT, amt DOUBLE")
    return a, b


@pytest.mark.parametrize("direction,fwd,bwd", [("both", 2, 1), ("forward", 2, 0), ("backward", 0, 1)])
def test_directions(spark, frames, direction, fwd, bwd):
    a, b = frames
    leg = _leg(direction=direction)
    res = run_leg(spark, leg, a, b)
    m = compute_leg_metrics(leg, res, left_count_fn=a.count, right_count_fn=b.count)
    assert m["matched"] == 2 and m["mismatched"] == 1
    assert m["forward_unmatched"] == fwd and m["backward_unmatched"] == bwd
    assert m["duplicates_right"] == 2
    assert m["left_count"] == 5 and m["right_count"] == 6
    assert m["top_mismatch_fields"] == {"amt": 1}


def test_duplicates_first_and_allow(spark, frames):
    a, b = frames
    m = compute_leg_metrics(_leg(duplicates="first"), run_leg(spark, _leg(duplicates="first"), a, b))
    assert m["backward_unmatched"] == 2 and m["duplicates_right"] == 1
    m = compute_leg_metrics(_leg(duplicates="allow"), run_leg(spark, _leg(duplicates="allow"), a, b))
    assert m["backward_unmatched"] == 3 and m["duplicates_right"] == 0


def test_key_normalisation_and_percent_tolerance(spark):
    a = spark.createDataFrame([(" ab ", 100.0), ("CD", 200.0)], "k STRING, v DOUBLE")
    b = spark.createDataFrame([("AB", 100.9), ("cd", 210.0)], "k2 STRING, v2 DOUBLE")
    leg = LegConfig.model_validate(dict(name="n", left="a", right="b",
                                        keys=[{"left": "k", "right": "k2", "case_insensitive": True}],
                                        compare=[{"left": "v", "right": "v2", "type": "numeric", "tolerance_pct": 0.01}]))
    m = compute_leg_metrics(leg, run_leg(spark, leg, a, b))
    assert m["matched"] == 1 and m["mismatched"] == 1 and m["forward_unmatched"] == 0


def test_end_to_end_with_failure_and_resume(spark, workdir, example_config, monkeypatch):
    from reconix.engine.runner import ReconRunner
    from reconix.settings import get_settings, reset_settings_cache
    from reconix.store import repository as repo

    cfg = load_config(example_config)
    repo.save_recon(cfg)
    run = repo.create_run(cfg.recon_id, {"run_date": "2026-11-05"})

    monkeypatch.setenv("RECONIX_DEBUG_FAIL_STAGE", "leg:unposted_vs_scheme")
    reset_settings_cache()
    s1 = ReconRunner(run["run_id"], settings=get_settings(), spark=spark).execute()
    assert s1["status"] == "FAILED" and s1["failed_stage"] == "leg:unposted_vs_scheme"
    st = {x["name"]: x["status"] for x in repo.get_stages(run["run_id"])}
    assert st["leg:switch_vs_cbs"] == "COMPLETED" and st["sink:switch_vs_cbs"] == "COMPLETED"

    monkeypatch.delenv("RECONIX_DEBUG_FAIL_STAGE")
    reset_settings_cache()
    for v in [t.name for t in spark.catalog.listTables()]:
        spark.catalog.dropTempView(v)  # simulate a fresh driver
    repo.request_resume(run["run_id"])
    s2 = ReconRunner(run["run_id"], settings=get_settings(), spark=spark).execute()
    assert s2["status"] == "COMPLETED" and s2["attempt"] == 2

    leg1, leg2 = s2["legs"]["switch_vs_cbs"], s2["legs"]["unposted_vs_scheme"]
    assert (leg1["matched"], leg1["mismatched"], leg1["forward_unmatched"], leg1["backward_unmatched"],
            leg1["duplicates_right"]) == (904, 8, 52, 20, 4)
    assert (leg2["left_count"], leg2["matched"], leg2["forward_unmatched"]) == (52, 30, 22)

    events = [e["event_type"] for e in repo.list_events(run["run_id"])]
    assert "RUN_FAILED" in events and "RUN_RESUMED" in events and events[-1] == "RUN_COMPLETED"
    restored = [e["stage"] for e in repo.list_events(run["run_id"]) if e["event_type"] == "STAGE_SKIPPED"]
    assert "leg:switch_vs_cbs" in restored and "sink:switch_vs_cbs" in restored

    exc = spark.read.parquet(str(workdir / "out/exceptions/card_settlement_daily/switch_vs_cbs"))
    counts = {r["exception_type"]: r["count"] for r in exc.groupBy("exception_type").count().collect()}
    assert counts == {"MISMATCHED": 8, "FORWARD_UNMATCHED": 52, "BACKWARD_UNMATCHED": 20, "DUPLICATE_RIGHT": 4}
    metrics = spark.read.parquet(str(workdir / "out/metrics/card_settlement_daily"))
    assert metrics.count() == 2
    assert any(a["rule"] == "min_match_rate" for a in repo.list_alerts(run_id=run["run_id"]))


def test_match_rules_or_waterfall_and_conditions(spark):
    a = spark.createDataFrame([("R1", "T1", "001", 10.0), ("R2", "T1", "002", 20.0), ("R9", "T2", "003", 30.0),
                               ("R8", "T3", "004", 40.0), ("R7", "T4", "005", 50.0), ("R6", "T4", "005", 50.0)],
                              "rrn STRING, tid STRING, stan STRING, amt DOUBLE")
    b = spark.createDataFrame([("R1", "x", 10.0), ("ZZ", "T1/002", 20.0), ("YY", "T2/003", 35.0),
                               ("XX", "T3/004", 40.0), ("WW", "T4/005", 50.0)],
                              "ref STRING, narr STRING, amt DOUBLE")
    leg = LegConfig.model_validate(dict(
        name="w", left="a", right="b", keys=[{"left": "rrn", "right": "ref"}],
        match_rules=[
            {"name": "tid_stan", "keys": [{"left": "tid", "right": "narr", "right_expr": "try_element_at(split(narr, '/'), 1)"},
                                          {"left": "stan", "right": "narr", "right_expr": "try_element_at(split(narr, '/'), 2)"}],
             "condition": "abs(l.amt - r.amt) <= 1 OR l.tid = 'T3'"}],
        compare=[{"name": "amount", "left": "amt", "right": "amt", "type": "numeric"}]))
    res = run_leg(spark, leg, a, b)
    m = compute_leg_metrics(leg, res)
    # R1 primary; R2 & R8 via fallback (R8 through the OR branch); R9 fails condition (35 vs 30);
    # R7/R6 both hit WW -> ambiguous -> unmatched
    assert m["matched_by_rule"] == {"primary": {"MATCHED": 1}, "tid_stan": {"MATCHED": 2}}
    assert m["matched"] == 3 and m["forward_unmatched"] == 3 and m["backward_unmatched"] == 2


def test_join_condition_compare_logic_and_columns(spark):
    from reconix.engine.legs import build_outputs

    a = spark.createDataFrame([(1, 10.0, "2026-11-05", "x"), (2, 20.0, "2026-11-05", "y"), (3, 30.0, "2026-11-05", "z")],
                              "id INT, amt DOUBLE, d STRING, note STRING")
    b = spark.createDataFrame([(1, 10.0, "2026-11-06", "x"), (2, 25.0, "2026-11-05", "y"), (3, 30.0, "2026-11-09", "q")],
                              "id INT, amt DOUBLE, d STRING, note STRING")
    leg = LegConfig.model_validate(dict(
        name="c", left="a", right="b", keys=[{"left": "id", "right": "id"}],
        join_condition="abs(datediff(to_date(l.d), to_date(r.d))) <= 3",
        compare=[{"name": "amount", "left": "amt", "right": "amt", "type": "numeric"},
                 {"name": "day", "left": "d", "right": "d", "type": "date"},
                 {"name": "note", "left": "note", "right": "note"}],
        compare_logic="amount AND (day OR note)",
        output={"columns": ["key_id", "mismatch_fields", "left_amt", "right_amt - left_amt AS diff"]}))
    res = run_leg(spark, leg, a, b)
    m = compute_leg_metrics(leg, res)
    # id1: amount ok, day differs but note equal -> MATCHED; id2: amount differs -> MISMATCHED;
    # id3: dates 4 days apart -> join_condition fails -> unmatched both sides
    assert (m["matched"], m["mismatched"], m["forward_unmatched"], m["backward_unmatched"]) == (1, 1, 1, 1)
    ctx = {"recon_id": "r", "run_id": "x", "business_date": "2026-11-05"}
    out = build_outputs(leg, res, ctx, columns=leg.output.columns)
    assert out["exceptions"].columns == ["recon_id", "run_id", "leg", "business_date", "exception_type",
                                         "key_id", "mismatch_fields", "left_amt", "diff", "recon_ts"]
    row = out["mismatched"].collect()[0]
    assert row["diff"] == 5.0 and row["mismatch_fields"] == ["amount"]
    assert out["matched"].collect()[0]["mismatch_fields"] == ["day"]  # listed for audit, but logic passed
    bare = build_outputs(leg, res, ctx, columns=["key_id", "left_note"], include_meta=False)
    assert bare["exceptions"].columns == ["key_id", "left_note"]


def test_compare_logic_validation():
    with pytest.raises(Exception, match="unknown fields"):
        _leg(compare_logic="amt AND nope")
