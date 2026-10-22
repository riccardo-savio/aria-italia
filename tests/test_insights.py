from datetime import date, timedelta

from aria.insights import (
    conditions,
    exceedances_ytd,
    history,
    latest_forecasts,
    station_state,
    when_improves,
)

TODAY = date(2026, 10, 21)


def add_station(db, sid="S1", cell="c1"):
    db.execute(
        "INSERT INTO stations (station_id, cell_id, active) VALUES (?, ?, true)",
        [sid, cell],
    )


def add_meas(db, sid, pol, d, value, hours_over=0):
    db.execute(
        "INSERT OR REPLACE INTO measurements_daily VALUES (?,?,?,?,?,true)",
        [sid, pol, d, value, hours_over],
    )


def add_weather(db, cell, d, **kw):
    cols = {
        "temp_mean": 10.0,
        "temp_max": 15.0,
        "precip_sum": 0.0,
        "wind_mean": 1.0,
        "rh_mean": 70.0,
        "blh_max": 300.0,
        "cloud_mean": 30.0,
    }
    cols.update(kw)
    db.execute(
        "INSERT OR REPLACE INTO weather_daily VALUES (?,?,?,?,?,?,?,?,?,false)",
        [cell, d, *cols.values()],
    )


def add_fc(db, sid, pol, issue, offset, q50, p):
    db.execute(
        "INSERT INTO forecasts VALUES (?,?,?,?,?,?,?,?,'v1')",
        [sid, pol, issue, issue + timedelta(days=offset), q50 - 5, q50, q50 + 5, p],
    )


def test_exceedances_ytd_counts_days(db):
    add_station(db)
    for i, v in enumerate([60, 40, 51, 50]):
        add_meas(db, "S1", "PM10", date(2026, 3, 1 + i), v)
    add_meas(db, "S1", "PM10", date(2025, 12, 31), 99)  # previous year
    assert exceedances_ytd(db, "S1", "PM10", TODAY) == {
        "count": 2,
        "allowed": 35,
        "unit": "days",
    }


def test_no2_exceedances_count_hours(db):
    add_station(db)
    add_meas(db, "S1", "NO2", date(2026, 2, 1), 250, hours_over=3)
    add_meas(db, "S1", "NO2", date(2026, 2, 2), 210, hours_over=2)
    add_meas(db, "S1", "NO2", date(2026, 2, 3), 100, hours_over=0)
    assert exceedances_ytd(db, "S1", "NO2", TODAY) == {
        "count": 5,
        "allowed": 18,
        "unit": "hours",
    }


def _fill_years(db, years, base=30.0):
    for y in years:
        for k in range(-20, 21):
            add_meas(
                db, "S1", "PM10", date(y, 10, 21) + timedelta(days=k), base + (y - 2000)
            )


def test_history_percentile_and_means(db):
    add_station(db)
    _fill_years(db, [2022, 2023, 2024, 2025])
    add_meas(db, "S1", "PM10", date(2026, 10, 20), 53.5)
    h = history(db, "S1", "PM10", TODAY)
    assert h["date"] == "2026-10-20"
    assert h["value"] == 53.5
    assert (
        h["percentile"] == 50
    )  # past values 52..55 -> two of four... below 53.5? none
    assert h["since_year"] == 2022
    assert [m["year"] for m in h["yearly_means"]] == [2022, 2023, 2024, 2025]
    assert h["yearly_means"][0]["mean"] == 52.0
    assert h["p25"] <= h["p75"]


def test_history_none_with_two_years(db):
    add_station(db)
    _fill_years(db, [2024, 2025])
    add_meas(db, "S1", "PM10", date(2026, 10, 20), 40)
    assert history(db, "S1", "PM10", TODAY) is None


def test_history_year_with_low_coverage_excluded(db):
    add_station(db)
    _fill_years(db, [2023, 2024, 2025])
    for k in range(-2, 3):  # 2022: only 5 of 31 window days
        add_meas(db, "S1", "PM10", date(2022, 10, 20) + timedelta(days=k), 40)
    add_meas(db, "S1", "PM10", date(2026, 10, 20), 40)
    h = history(db, "S1", "PM10", TODAY)
    assert h["since_year"] == 2023
    assert 2022 not in [m["year"] for m in h["yearly_means"]]


def test_conditions_keeps_only_discriminating_conditions(db):
    add_station(db)
    n = 0
    for y in (2021, 2022, 2023, 2024, 2025):
        for off in range(0, 40, 6):
            d = date(y, 10, 1) + timedelta(days=off)
            rain = n % 2 == 0
            wind = 5.0 if n % 3 == 0 else 1.0  # unrelated to outcome
            add_meas(db, "S1", "PM10", d, 80)
            if rain:
                add_meas(db, "S1", "PM10", d + timedelta(days=1), 30)
                add_weather(
                    db, "c1", d + timedelta(days=1), precip_sum=10.0, wind_mean=wind
                )
            else:
                for k in (1, 2, 3):
                    add_meas(db, "S1", "PM10", d + timedelta(days=k), 70)
                add_weather(
                    db, "c1", d + timedelta(days=1), precip_sum=0.0, wind_mean=wind
                )
            n += 1
    # forecast weather: rain on D+2
    for k in range(1, 5):
        add_weather(
            db, "c1", TODAY + timedelta(days=k), precip_sum=8.0 if k == 2 else 0.0
        )
    add_fc(db, "S1", "PM10", TODAY, 0, 70, 0.9)
    add_fc(db, "S1", "PM10", TODAY, 1, 70, 0.9)
    res = conditions(db, "S1", "PM10", TODAY)
    assert res["status"] == "ok"
    keys = [i["key"] for i in res["items"]]
    assert keys == ["rain"]
    item = res["items"][0]
    assert item["share"] == 1.0
    assert item["forecast_date"] == (TODAY + timedelta(days=2)).isoformat()


def test_conditions_already_ok(db):
    add_station(db)
    add_fc(db, "S1", "PM10", TODAY, 0, 20, 0.0)
    add_fc(db, "S1", "PM10", TODAY, 1, 30, 0.1)
    assert conditions(db, "S1", "PM10", TODAY) == {"status": "already_ok", "items": []}


def test_conditions_insufficient_data(db):
    add_station(db)
    add_meas(db, "S1", "PM10", date(2025, 10, 1), 80)
    add_meas(db, "S1", "PM10", date(2025, 10, 2), 30)
    add_weather(db, "c1", date(2025, 10, 2), precip_sum=9.0)
    assert conditions(db, "S1", "PM10", TODAY)["status"] == "insufficient_data"


def test_when_improves_already_ok():
    rows = [
        {"target_date": "2026-10-21", "q50": 30, "p_exceed": 0.1},
        {"target_date": "2026-10-22", "q50": 45, "p_exceed": 0.2},
    ]
    assert when_improves(rows, 50, TODAY)["status"] == "already_ok"


def test_when_improves_date_and_not_in_horizon():
    rows = [
        {"target_date": "2026-10-21", "q50": 70, "p_exceed": 0.9},
        {"target_date": "2026-10-22", "q50": 60, "p_exceed": 0.7},
        {"target_date": "2026-10-23", "q50": 48, "p_exceed": 0.6},
        {"target_date": "2026-10-24", "q50": 40, "p_exceed": 0.2},
    ]
    assert when_improves(rows, 50, TODAY) == {
        "status": "date",
        "date": "2026-10-24",
        "probability": 0.8,
    }
    assert when_improves(rows[:3], 50, TODAY) == {
        "status": "not_in_horizon",
        "date": None,
        "probability": None,
    }


def test_station_state_stale_after_7_days(db):
    add_station(db)
    db.execute("INSERT INTO meta VALUES ('model_version', 'v1')")
    add_meas(db, "S1", "PM10", TODAY - timedelta(days=8), 30)
    assert station_state(db, "S1", "PM10", TODAY) == "stale"
    add_meas(db, "S1", "PM10", TODAY - timedelta(days=7), 30)
    assert station_state(db, "S1", "PM10", TODAY) == "ok"
    assert station_state(db, "S1", "O3", TODAY) == "stale"


def test_station_state_no_model(db):
    add_station(db)
    add_meas(db, "S1", "PM10", TODAY - timedelta(days=1), 30)
    assert station_state(db, "S1", "PM10", TODAY) == "no_model"


def test_no2_holiday_condition(db):
    add_station(db)
    # exceedances on Mondays-ish, improvement always on a Sunday/holiday-like day
    for y in (2021, 2022, 2023, 2024, 2025):
        d = date(y, 10, 1)
        while d.weekday() != 4:  # Friday
            d += timedelta(days=1)
        for w in range(5):
            f = d + timedelta(days=7 * w)
            add_meas(db, "S1", "NO2", f, 250)
            add_meas(db, "S1", "NO2", f + timedelta(days=1), 100)  # Saturday
            add_weather(db, "c1", f + timedelta(days=1))
    res = conditions(db, "S1", "NO2", TODAY)
    assert res["status"] == "ok"
    hol = next(i for i in res["items"] if i["key"] == "holiday")
    assert hol["share"] == 1.0
    assert hol["forecast_date"] == "2026-10-24"  # Saturday


def test_station_state_ignores_null_values(db):
    add_station(db)
    db.execute("INSERT INTO meta VALUES ('model_version', 'v1')")
    add_meas(db, "S1", "PM10", TODAY - timedelta(days=30), 30)
    add_meas(db, "S1", "PM10", TODAY - timedelta(days=1), None)
    assert station_state(db, "S1", "PM10", TODAY) == "stale"


def test_conditions_ignores_measurement_gaps(db):
    """Events whose next 3 days are unmeasured must not count as non-improved."""
    add_station(db)
    n = 0
    for y in (2021, 2022, 2023, 2024, 2025):
        for off in range(0, 40, 6):
            d = date(y, 10, 1) + timedelta(days=off)
            add_meas(db, "S1", "PM10", d, 80)
            if n % 2 == 0:  # improved with rain
                add_meas(db, "S1", "PM10", d + timedelta(days=1), 30)
                add_weather(db, "c1", d + timedelta(days=1), precip_sum=10.0)
            # odd events: gap, no measurements; rainy weather present on event+1
            else:
                add_weather(db, "c1", d + timedelta(days=1), precip_sum=10.0)
            n += 1
    res = conditions(db, "S1", "PM10", TODAY)
    # old logic: gap events non-improved with rain frequency 1.0 -> rain share 1.0 not > 1.0
    assert res["status"] == "ok"
    assert [i["key"] for i in res["items"]] == ["rain"]


def test_latest_forecasts_start_today_from_latest_issue_not_after_today(db):
    issue = TODAY - timedelta(days=3)
    for off in range(5):
        add_fc(db, "S1", "PM10", issue, off, 10 + off, 0.1)
    add_fc(db, "S1", "PM10", TODAY + timedelta(days=1), 0, 99, 0.9)  # future issue
    rows = latest_forecasts(db, "S1", "PM10", TODAY)
    assert [r["target_date"] for r in rows] == [
        TODAY.isoformat(),
        (TODAY + timedelta(days=1)).isoformat(),
    ]
    assert [r["q50"] for r in rows] == [13, 14]


def test_when_improves_already_ok_needs_today_and_tomorrow():
    rows = [
        {"target_date": "2026-10-22", "q50": 30, "p_exceed": 0.1},
        {"target_date": "2026-10-23", "q50": 45, "p_exceed": 0.2},
    ]  # no row for today (2026-10-21): never "already under the limit"
    assert when_improves(rows, 50, TODAY) == {
        "status": "date",
        "date": "2026-10-22",
        "probability": 0.9,
    }


def test_conditions_stale_issue_uses_todays_rows(db):
    add_station(db)
    issue = TODAY - timedelta(days=3)
    for off, q50 in enumerate([20, 30, 40, 70, 80]):  # old days ok, today over
        add_fc(db, "S1", "PM10", issue, off, q50, 0.5)
    assert conditions(db, "S1", "PM10", TODAY)["status"] != "already_ok"
