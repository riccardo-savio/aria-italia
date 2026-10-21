import pandas as pd

from aria.aggregate import daily_stat, from_parquet_frame


def hours(day: str, n: int, value: float = 10.0, first: int = 0) -> pd.Series:
    idx = pd.date_range(f"{day} {first:02d}:00", periods=n, freq="h")
    return pd.Series(value, index=idx)


def test_pm_daily_mean_needs_18_hours():
    ok = daily_stat(hours("2026-01-01", 18, 30.0), "PM10")
    assert ok.loc[pd.Timestamp("2026-01-01").date(), "value"] == 30.0
    assert daily_stat(hours("2026-01-01", 17, 30.0), "PM10").empty


def test_no2_daily_max_and_hours_over():
    s = hours("2026-01-01", 24, 50.0)
    s.iloc[[3, 4, 5]] = [210.0, 250.0, 201.0]
    row = daily_stat(s, "NO2").iloc[0]
    assert row["value"] == 250.0
    assert row["hours_over"] == 3


def test_o3_max_8h_running_mean_crosses_midnight():
    s = hours("2026-01-01", 72, 100.0)
    s.loc["2026-01-01 20:00":"2026-01-02 03:00"] = 150.0
    out = daily_stat(s, "O3")
    d2 = pd.Timestamp("2026-01-02").date()
    # window ending at 03:00 of the 2nd covers 20:00..03:00 -> all 150
    assert out.loc[d2, "value"] == 150.0
    # the window whose last row is 00:00 uses 17:00..00:00 of the previous day
    only = daily_stat(s.loc["2026-01-01 17:00":"2026-01-02 00:00"], "O3")
    assert only.empty  # too few windows on its own: validity rule needs 18 of 24
    d1 = pd.Timestamp("2026-01-01").date()
    assert out.loc[d1, "value"] < 150.0


def frame(rows):
    return pd.DataFrame(
        rows, columns=["Start", "Value", "AggType", "Validity", "Verification"]
    )


def test_pm_day_rows_win_over_hourly_rows():
    rows = [("2026-01-01 00:00", "77.0", "day", 1, 1)]
    rows += [(f"2026-01-01 {h:02d}:00", "10.0", "hour", 1, 1) for h in range(24)]
    out = from_parquet_frame(frame(rows), "PM10")
    assert len(out) == 1
    assert out.loc[0, "value"] == 77.0
    assert bool(out.loc[0, "verified"])


def test_invalid_validity_is_dropped():
    rows = [(f"2026-01-01 {h:02d}:00", "10.0", "hour", 1 if h < 17 else -1, 3)
            for h in range(24)]
    assert from_parquet_frame(frame(rows), "PM10").empty
    rows = [(f"2026-01-01 {h:02d}:00", "10.0", "hour", 1, 3) for h in range(24)]
    out = from_parquet_frame(frame(rows), "PM10")
    assert out.loc[0, "value"] == 10.0
    assert not bool(out.loc[0, "verified"])
