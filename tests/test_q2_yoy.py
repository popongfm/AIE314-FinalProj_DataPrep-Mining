"""Q2 contract. Tests for TODO functions are skipped until member B implements them."""
import numpy as np
import pandas as pd
import pytest

import q2_yoy
from conftest import call_or_skip


def test_window_is_fair(clean_df):
    assert q2_yoy.comparison_window(clean_df) == (3, 11)
    rows = q2_yoy.select_rows(clean_df)
    days = rows.drop_duplicates(["year_be", "date"]).groupby("year_be")["date"]
    assert days.nunique().to_dict() == {2568: 70, 2569: 70}
    assert days.apply(lambda d: (d.dt.dayofweek >= 5).sum()).to_dict() == {2568: 20, 2569: 20}


def test_select_rows_keeps_missing_and_zero_series(clean_df):
    rows = q2_yoy.select_rows(clean_df)
    assert rows["missing_flag"].any()
    assert "รถหมวด 3" in set(rows["service"])
    assert set(rows["unit"]) == {"คน"} and not rows["is_aggregate"].any()


@pytest.mark.parametrize("code", list(q2_yoy.SCENARIOS))
def test_scenarios_leave_no_nan_and_do_not_mutate(clean_df, code):
    rows = q2_yoy.select_rows(clean_df)
    before = rows.copy()
    out = call_or_skip(q2_yoy.apply_scenario, rows, code)
    pd.testing.assert_frame_equal(rows, before)
    assert not out["value"].isna().any()


def test_s2_removes_long_zero_runs(clean_df):
    out = call_or_skip(q2_yoy.apply_scenario, q2_yoy.select_rows(clean_df), "S2")
    assert not out["zero_long_run"].any()


def test_unknown_scenario(clean_df):
    rows = q2_yoy.select_rows(clean_df)
    call_or_skip(q2_yoy.apply_scenario, rows, "S1")
    with pytest.raises(ValueError):
        q2_yoy.apply_scenario(rows, "S9")


def test_yoy_table_formula():
    dates = list(pd.date_range("2025-01-01", periods=3)) + list(pd.date_range("2026-01-01", periods=3))
    rows = pd.DataFrame({"date": dates * 2, "service": ["up"] * 6 + ["down"] * 6,
                         "purpose": "intercity", "mode": "road",
                         "year_be": ([2568] * 3 + [2569] * 3) * 2,
                         "value": [100.0] * 3 + [150.0] * 3 + [200.0] * 3 + [100.0] * 3})
    t = call_or_skip(q2_yoy.yoy_table, rows).set_index("service")
    assert np.isclose(t.loc["up", "yoy_change_pct"], 50) and np.isclose(t.loc["down", "yoy_change_pct"], -50)
    assert np.isclose(t.loc["up", "abs_change"], 50)
    assert t.loc["up", "rank"] == 1 and t.loc["down", "rank"] == 2


def test_run_scenarios_covers_all(clean_df):
    sens = call_or_skip(q2_yoy.run_scenarios, q2_yoy.select_rows(clean_df))
    assert set(sens["scenario"]) == set(q2_yoy.SCENARIOS)
    assert {"scenario", "service", "yoy_change_pct", "rank"} <= set(sens.columns)


def test_rank_stability_reference_matches_itself(clean_df):
    sens = call_or_skip(q2_yoy.run_scenarios, q2_yoy.select_rows(clean_df))
    stab = q2_yoy.rank_stability(sens).set_index("scenario")
    assert set(stab.index) == set(q2_yoy.SCENARIOS)
    assert np.isclose(stab.loc["S1", "spearman_vs_reference"], 1)
    assert stab.loc["S1", "n_services_moved_2plus"] == 0


def test_stopped_reporting_is_not_a_100pct_drop(clean_df):
    # รถหมวด 3 reports zeros for all of 2569: S2 must not call that a -100% change
    table = call_or_skip(q2_yoy.yoy_table, q2_yoy.apply_scenario(q2_yoy.select_rows(clean_df), "S2"))
    row = table.set_index("service").loc["รถหมวด 3"]
    assert np.isnan(row["yoy_change_pct"])


# --- S3 (main scenario): long zero runs removed + paired days ------------------------------

def _toy_rows():
    """Two services, 3 days per year. 'a' misses day 2 in 2569; 'b' has a 7-day-run zero in 2568."""
    dates = list(pd.date_range("2025-01-01", periods=3)) + list(pd.date_range("2026-01-01", periods=3))
    return pd.DataFrame({
        "date": dates * 2,
        "service": ["a"] * 6 + ["b"] * 6,
        "purpose": "intercity", "mode": "road",
        "year_be": ([2568] * 3 + [2569] * 3) * 2,
        "value": [100.0, 400.0, 100.0, 110.0, np.nan, 110.0,
                  0.0, 200.0, 200.0, 220.0, 220.0, 220.0],
        "zero_long_run": [False] * 6 + [True, False, False, False, False, False],
    })


def test_s3_keeps_only_days_valid_in_both_years():
    out = q2_yoy.apply_scenario(_toy_rows(), "S3")
    md = out.assign(md=out["date"].dt.strftime("%m-%d")).groupby(["service", "year_be"])["md"].agg(frozenset)
    assert md[("a", 2568)] == md[("a", 2569)] == frozenset({"01-01", "01-03"})
    assert md[("b", 2568)] == md[("b", 2569)] == frozenset({"01-02", "01-03"})


def test_s3_yoy_uses_paired_days_only():
    t = q2_yoy.yoy_table(q2_yoy.apply_scenario(_toy_rows(), "S3")).set_index("service")
    # a: the 400 on 2 Jan 2568 has no 2569 partner, so it must not inflate the 2568 average
    assert np.isclose(t.loc["a", "avg_daily_68"], 100) and np.isclose(t.loc["a", "yoy_change_pct"], 10)
    # b: the stopped-reporting zero is dropped together with its 2569 partner day
    assert np.isclose(t.loc["b", "avg_daily_68"], 200) and np.isclose(t.loc["b", "yoy_change_pct"], 10)
    # S2 for comparison keeps the unpaired day, so 'a' looks like a drop
    s2 = q2_yoy.yoy_table(q2_yoy.apply_scenario(_toy_rows(), "S2")).set_index("service")
    assert s2.loc["a", "yoy_change_pct"] < 0


def test_s3_on_real_data_pairs_every_service(clean_df):
    out = q2_yoy.apply_scenario(q2_yoy.select_rows(clean_df), "S3")
    assert not out["value"].isna().any() and not out["zero_long_run"].any()
    md = out.assign(md=out["date"].dt.strftime("%m-%d")).groupby(["service", "year_be"])["md"].agg(frozenset).unstack()
    assert (md[2568] == md[2569]).all()


def test_s3_main_table_excludes_stopped_services(clean_df):
    assert q2_yoy.MAIN_SCENARIO == "S3"
    table = q2_yoy.yoy_table(q2_yoy.apply_scenario(q2_yoy.select_rows(clean_df), "S3"))
    assert not {"รถหมวด 3", "รถหมวด 4"} & set(table["service"])
    assert len(table) == 36 and table["yoy_change_pct"].notna().all()
    assert (table["yoy_change_pct"] > -100).all()
    # paired days -> the same coverage in both years
    assert np.allclose(table["coverage_68"], table["coverage_69"])
