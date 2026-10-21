from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from aria.model import features
from aria.model.features import is_holiday


def _station(con, station_id="S1", cell_id="45.00_9.00", area="urban", type_="traffic"):
    con.execute(
        "INSERT INTO stations VALUES (?, 'n', 45, 9, 'c', 'c', 'MI', 'Lombardia', ?, ?, ?, true)",
        [station_id, area, type_, cell_id],
    )


def _measure(con, values: dict[date, float], station_id="S1", pollutant="PM10"):
    df = pd.DataFrame(
        {
            "station_id": station_id,
            "pollutant": pollutant,
            "date": list(values),
            "value": list(values.values()),
        }
    )
    con.register("_rows", df)
    con.execute(
        "INSERT INTO measurements_daily SELECT station_id, pollutant, date, value, 0, true FROM _rows"
    )
    con.unregister("_rows")


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(n) for n in range((end - start).days + 1)]


def test_lags_use_only_past_days(db):
    _station(db)
    days = _days(date(2022, 1, 1), date(2022, 3, 31))
    _measure(db, {d: float(i) for i, d in enumerate(days)})
    df = features.build(db, "PM10", 0).set_index("issue_date")
    row = df.loc[pd.Timestamp("2022-02-15")]
    idx = days.index(date(2022, 2, 15))
    assert row["lag1"] == idx - 1  # value at D-1, never D
    assert row["lag7"] == idx - 7
    assert row["mean7"] == pytest.approx(np.mean(range(idx - 7, idx)))
    assert row["y"] == idx
    assert row["target_date"] == pd.Timestamp("2022-02-15")
    # every row: lag1 is the value measured the day before the issue date
    values = pd.Series(range(len(days)), index=pd.to_datetime(days), dtype=float)
    expected = values.reindex(df.index - pd.Timedelta(days=1))
    np.testing.assert_array_equal(df["lag1"].to_numpy(), expected.to_numpy())


def test_rows_without_lag1_are_dropped_and_horizon_shifts_target(db):
    _station(db)
    days = _days(date(2022, 1, 1), date(2022, 1, 20))
    _measure(db, {d: 1.0 for d in days if d != date(2022, 1, 10)})
    df = features.build(db, "PM10", 3)
    assert pd.Timestamp("2022-01-11") not in set(df["issue_date"])
    assert ((df["target_date"] - df["issue_date"]) == pd.Timedelta(days=3)).all()
    assert df["lag1"].notna().all()


def test_build_restricted_to_issue_dates(db):
    _station(db)
    _measure(db, {d: 5.0 for d in _days(date(2022, 1, 1), date(2022, 1, 31))})
    issues = pd.DatetimeIndex(["2022-01-10", "2022-01-20"])
    df = features.build(db, "PM10", 2, issue_dates=issues)
    assert list(df["issue_date"]) == list(issues)


def test_climatology_excludes_issue_year(db):
    _station(db)
    days_2021 = _days(date(2021, 1, 1), date(2021, 12, 31))
    days_2022 = _days(date(2022, 1, 1), date(2022, 12, 31))
    values = {d: float(d.timetuple().tm_yday) for d in days_2021}
    values |= {d: 1000.0 for d in days_2022}
    _measure(db, values)
    df = features.build(db, "PM10", 0).set_index("issue_date")
    # 2022-06-15 is doy 166: mean of 2021 doy 151..181 = 166; 2022 (=1000) excluded
    assert df.loc[pd.Timestamp("2022-06-15"), "clim"] == pytest.approx(166.0)
    # circular window (366-day circle) around doy 3 of 2022: 2021 doy 354..365 and 1..18
    window = list(range(354, 366)) + list(range(1, 19))
    assert df.loc[pd.Timestamp("2022-01-03"), "clim"] == pytest.approx(np.mean(window))
    # no year before 2021 -> unknown
    assert np.isnan(df.loc[pd.Timestamp("2021-06-15"), "clim"])


def test_climatology_uses_target_doy_and_issue_year(db):
    _station(db)
    values = {
        d: float(d.timetuple().tm_yday)
        for d in _days(date(2021, 1, 1), date(2021, 12, 31))
    }
    values |= {d: 1000.0 for d in _days(date(2022, 1, 1), date(2022, 1, 10))}
    _measure(db, values)
    df = features.build(db, "PM10", 4).set_index("issue_date")
    # issue 2021-12-30 (year 2021: no prior year) -> NaN even though target is in 2022
    assert np.isnan(df.loc[pd.Timestamp("2021-12-30"), "clim"])
    # issue 2022-01-05, target 2022-01-09 (doy 9): 2021 doy 360..365 and 1..24
    window = list(range(360, 366)) + list(range(1, 25))
    assert df.loc[pd.Timestamp("2022-01-05"), "clim"] == pytest.approx(np.mean(window))


def test_target_weather_aligned_to_target_date(db):
    _station(db)
    days = _days(date(2022, 1, 1), date(2022, 2, 28))
    _measure(db, {d: 1.0 for d in days})
    weather = pd.DataFrame(
        {
            "cell_id": "45.00_9.00",
            "date": days,
            "temp_mean": [float(i) for i in range(len(days))],
            "blh_max": [100.0 * i for i in range(len(days))],
        }
    )
    db.register("_weather", weather)
    db.execute(
        "INSERT INTO weather_daily (cell_id, date, temp_mean, blh_max, is_forecast) "
        "SELECT cell_id, date, temp_mean, blh_max, false FROM _weather"
    )
    df = features.build(db, "PM10", 3).set_index("issue_date")
    row = df.loc[pd.Timestamp("2022-02-10")]
    target = days.index(date(2022, 2, 13))
    prev = days.index(date(2022, 2, 9))
    assert row["temp_mean"] == target
    assert row["blh_max"] == 100.0 * target
    assert row["temp_mean_prev"] == prev
    assert np.isnan(row["precip_sum"])
    # target beyond available weather -> NaN, row kept
    assert np.isnan(df.loc[pd.Timestamp("2022-02-27"), "temp_mean"])


def test_calendar_and_categorical_features(db):
    _station(db, "S1", area="urban", type_="traffic")
    _station(db, "S2", area="rural", type_="background")
    for sid in ("S1", "S2"):
        _measure(db, {d: 1.0 for d in _days(date(2022, 4, 20), date(2022, 4, 30))}, sid)
    df = features.build(db, "PM10", 1)
    row = df[
        (df.station_id == "S1") & (df.issue_date == pd.Timestamp("2022-04-24"))
    ].iloc[0]
    assert row["is_holiday_target"] == 1  # target 2022-04-25 (Liberazione)
    assert row["weekday_target"] == 0  # Monday
    doy = date(2022, 4, 25).timetuple().tm_yday
    assert row["doy_sin"] == pytest.approx(np.sin(2 * np.pi * doy / 365.25))
    assert row["doy_cos"] == pytest.approx(np.cos(2 * np.pi * doy / 365.25))
    assert isinstance(df["area"].dtype, pd.CategoricalDtype)
    assert list(df["area"].cat.categories) == ["rural", "urban"]
    assert list(df["type"].cat.categories) == ["background", "traffic"]
    assert list(df.columns[:4]) == ["station_id", "issue_date", "target_date", "y"]
    assert set(features.FEATURES) <= set(df.columns)


def test_is_holiday():
    assert is_holiday(date(2024, 1, 1))
    assert is_holiday(date(2024, 1, 6))
    assert is_holiday(date(2024, 4, 1))  # Easter Monday 2024
    assert is_holiday(date(2025, 4, 21))  # Easter Monday 2025
    assert is_holiday(date(2024, 4, 25))
    assert is_holiday(date(2024, 6, 2))
    assert is_holiday(date(2024, 8, 15))
    assert is_holiday(date(2024, 12, 26))
    assert not is_holiday(
        date(2024, 3, 31)
    )  # Easter Sunday is a weekend day, not listed
    assert not is_holiday(date(2024, 1, 13))  # plain Saturday
    assert not is_holiday(date(2024, 3, 12))


def test_climatology_window_covers_missing_target_doy(db):
    _station(db)
    values = {d: 10.0 for d in _days(date(2021, 1, 1), date(2021, 12, 31))}
    del values[date(2021, 6, 10)]
    values |= {d: 1.0 for d in _days(date(2022, 1, 1), date(2022, 12, 31))}
    _measure(db, values)
    df = features.build(db, "PM10", 0).set_index("issue_date")
    # 2022-06-10 has no observation on the same doy in 2021, but its +-15 window does
    assert df.loc[pd.Timestamp("2022-06-10"), "clim"] == pytest.approx(10.0)
    assert df.loc[pd.Timestamp("2022-06-11"), "clim"] == pytest.approx(10.0)
    # doy 366 (2024-12-31) never observed in a non-leap previous year
    _measure(db, {date(2024, 12, 30): 5.0, date(2024, 12, 31): 5.0})
    row = features.build(db, "PM10", 0, pd.DatetimeIndex(["2024-12-31"])).iloc[0]
    assert row["clim"] == pytest.approx(
        (10 * 30 + 1 * 30) / 60
    )  # doy 351..365 and 1..15


def test_mask_lags_recomputes_mean7(db):
    _station(db)
    days = _days(date(2022, 1, 1), date(2022, 1, 31))
    _measure(db, {d: float(i) for i, d in enumerate(days)})
    df = features.build(db, "PM10", 0)
    masked = features.mask_lags(df, 2)
    assert masked[["lag1", "lag2"]].isna().all().all()
    expected = masked[[f"lag{k}" for k in range(3, 8)]].mean(axis=1)
    np.testing.assert_allclose(masked["mean7"], expected)
    assert df["lag1"].notna().all()  # input untouched
