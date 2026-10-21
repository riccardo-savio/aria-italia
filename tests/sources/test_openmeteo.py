from datetime import date, datetime, timedelta, timezone

import httpx
import pandas as pd
import pytest
import respx

from aria.sources import openmeteo as om

ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FORECAST = "https://api.open-meteo.com/v1/forecast"
AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"


def _hourly(day: str, n: int = 24, **overrides) -> dict:
    times = [f"{day}T{h:02d}:00" for h in range(n)]
    data = {
        "time": times,
        "temperature_2m": [10.0] * n,
        "precipitation": [0.5] * n,
        "wind_speed_10m": [2.0] * n,
        "relative_humidity_2m": [60.0] * n,
        "boundary_layer_height": [100.0] * n,
        "cloud_cover": [50.0] * n,
    }
    data.update(overrides)
    return data


def test_units_formula():
    assert om.units(14, 6, 1) == 1
    assert om.units(365, 6, 20) == 27 * 20


def test_budget_raises_when_exhausted(db):
    budget = om.Budget(db)
    budget.spend(8999)
    assert budget.remaining() == 1
    with pytest.raises(om.QuotaExceeded):
        budget.spend(2)
    assert om.Budget(db).remaining() == 1  # persisted, failed spend not counted
    budget.spend(1)
    with pytest.raises(om.QuotaExceeded):
        om.Budget(db).spend(1)


def test_budget_persists_in_quota_table(db):
    om.Budget(db).spend(5)
    assert db.execute("SELECT units FROM quota").fetchall() == [(5.0,)]


@respx.mock
def test_http_429_raises_quota_exceeded(db):
    respx.get(FORECAST).mock(return_value=httpx.Response(429, json={"reason": "limit"}))
    with httpx.Client() as client, pytest.raises(om.QuotaExceeded):
        om.fetch_recent_and_forecast(db, client, om.Budget(db), [("a", 45.0, 9.0)])


@respx.mock
def test_other_http_errors_propagate(db):
    respx.get(FORECAST).mock(return_value=httpx.Response(500))
    with httpx.Client() as client, pytest.raises(httpx.HTTPStatusError):
        om.fetch_recent_and_forecast(db, client, om.Budget(db), [("a", 45.0, 9.0)])


def test_hourly_to_daily_values():
    df = pd.DataFrame(
        _hourly("2026-01-01", temperature_2m=[float(h) for h in range(24)])
    )
    df["boundary_layer_height"] = [100.0 + h for h in range(24)]
    df["wind_speed_10m"] = [1.0] * 12 + [3.0] * 12
    out = om.hourly_to_daily(df)
    row = out.loc[date(2026, 1, 1)]
    assert row["precip_sum"] == pytest.approx(12.0)
    assert row["blh_max"] == 123.0
    assert row["wind_mean"] == pytest.approx(2.0)
    assert row["temp_mean"] == pytest.approx(11.5)
    assert row["temp_max"] == 23.0
    assert row["rh_mean"] == 60.0
    assert row["cloud_mean"] == 50.0


def _today() -> date:
    return datetime.now(timezone(timedelta(hours=1))).date()


def _forecast_payload(temp: float) -> dict:
    today = _today()
    days = [today - timedelta(days=1), today, today + timedelta(days=1)]
    hourly = {k: [] for k in _hourly("2026-01-01")}
    for d in days:
        for k, v in _hourly(d.isoformat(), temperature_2m=[temp] * 24).items():
            hourly[k].extend(v)
    return {"hourly": hourly}


@respx.mock
def test_forecast_overwrites_previous_forecast_rows(db):
    route = respx.get(FORECAST)
    route.mock(return_value=httpx.Response(200, json=_forecast_payload(10.0)))
    budget = om.Budget(db)
    with httpx.Client() as client:
        n = om.fetch_recent_and_forecast(db, client, budget, [("a", 45.0, 9.0)])
        assert n == 3
        route.mock(return_value=httpx.Response(200, json=_forecast_payload(20.0)))
        om.fetch_recent_and_forecast(db, client, budget, [("a", 45.0, 9.0)])
    rows = db.execute(
        "SELECT date, temp_mean, is_forecast FROM weather_daily ORDER BY date"
    ).fetchall()
    assert [r[1] for r in rows] == [20.0, 20.0, 20.0]
    assert [r[2] for r in rows] == [False, True, True]
    params = route.calls[0].request.url.params
    assert params["past_days"] == "14" and params["forecast_days"] == "5"
    assert params["wind_speed_unit"] == "ms" and params["timezone"] == "Etc/GMT-1"


@respx.mock
def test_multi_cell_list_response_mapped_by_position(db):
    p1, p2 = _forecast_payload(1.0), _forecast_payload(2.0)
    respx.get(FORECAST).mock(return_value=httpx.Response(200, json=[p1, p2]))
    with httpx.Client() as client:
        om.fetch_recent_and_forecast(
            db, client, om.Budget(db), [("a", 45.0, 9.0), ("b", 46.0, 10.0)]
        )
    got = dict(
        db.execute(
            "SELECT cell_id, max(temp_mean) FROM weather_daily GROUP BY 1"
        ).fetchall()
    )
    assert got == {"a": 1.0, "b": 2.0}


@respx.mock
def test_fetch_history_chunks_by_year_and_keeps_progress(db):
    def handler(request: httpx.Request) -> httpx.Response:
        start = request.url.params["start_date"]
        return httpx.Response(200, json={"hourly": _hourly(start)})

    route = respx.get(ARCHIVE).mock(side_effect=handler)
    with httpx.Client() as client:
        n = om.fetch_history(
            db,
            client,
            om.Budget(db),
            [("a", 45.0, 9.0)],
            date(2024, 12, 31),
            date(2025, 1, 1),
        )
    assert route.call_count == 2 and n == 2
    assert db.execute(
        "SELECT count(*) FROM weather_daily WHERE NOT is_forecast"
    ).fetchone() == (2,)

    # budget exhaustion stops before the call but keeps written rows
    db.execute("DELETE FROM weather_daily")
    budget = om.Budget(
        db, daily_limit=3
    )  # 2 units already used today: one more request fits
    route.reset()
    with httpx.Client() as client, pytest.raises(om.QuotaExceeded):
        om.fetch_history(
            db, client, budget, [("a", 45.0, 9.0)], date(2024, 12, 31), date(2025, 1, 1)
        )
    assert route.call_count == 1
    assert db.execute("SELECT count(*) FROM weather_daily").fetchone() == (1,)


@respx.mock
def test_fetch_cams_daily_mean_for_pm10():
    hourly = {
        "time": [f"2026-10-21T{h:02d}:00" for h in range(24)]
        + [f"2026-10-22T{h:02d}:00" for h in range(5)],
        "pm10": [10.0, 30.0] * 12 + [99.0] * 5,
    }
    route = respx.get(AIR).mock(
        return_value=httpx.Response(200, json={"hourly": hourly})
    )
    with httpx.Client() as client:
        out = om.fetch_cams(client, 45.46, 9.19, "PM10")
    assert out == [{"date": "2026-10-21", "value": 20.0}]  # 22nd has only 5 hours
    params = route.calls[0].request.url.params
    assert params["domains"] == "cams_europe" and params["hourly"] == "pm10"
    assert params["timezone"] == "Etc/GMT-1" and params["forecast_days"] == "5"


MINUTELY = {
    "reason": "Minutely API request limit exceeded. Please try again in one minute.",
    "error": True,
}
HOURLY = {
    "reason": "Hourly API request limit exceeded. Please try again in the next hour.",
    "error": True,
}


@respx.mock
def test_minutely_429_waits_and_retries_without_double_charge(db, monkeypatch):
    waits = []
    monkeypatch.setattr(om, "_sleep", waits.append)
    route = respx.get(ARCHIVE).mock(
        side_effect=[
            httpx.Response(429, json=MINUTELY),
            httpx.Response(200, json={"hourly": _hourly("2025-01-01")}),
        ]
    )
    budget = om.Budget(db)
    with httpx.Client() as client:
        n = om.fetch_history(
            db, client, budget, [("a", 45.0, 9.0)], date(2025, 1, 1), date(2025, 1, 1)
        )
    assert n == 1 and route.call_count == 2
    assert waits == [om.RATE_LIMIT_WAIT]
    assert budget.remaining() == 9000 - 1


@respx.mock
def test_minutely_429_gives_up_after_retries(db, monkeypatch):
    waits = []
    monkeypatch.setattr(om, "_sleep", waits.append)
    respx.get(FORECAST).mock(return_value=httpx.Response(429, json=MINUTELY))
    with httpx.Client() as client, pytest.raises(om.QuotaExceeded):
        om.fetch_recent_and_forecast(db, client, om.Budget(db), [("a", 45.0, 9.0)])
    assert len(waits) == om.RATE_LIMIT_RETRIES


@respx.mock
def test_hourly_429_stops_without_waiting(db, monkeypatch):
    waits = []
    monkeypatch.setattr(om, "_sleep", waits.append)
    respx.get(ARCHIVE).mock(return_value=httpx.Response(429, json=HOURLY))
    with httpx.Client() as client, pytest.raises(om.QuotaExceeded):
        om.fetch_history(
            db, client, om.Budget(db), [("a", 45.0, 9.0)],
            date(2025, 1, 1), date(2025, 1, 1),
        )  # fmt: skip
    assert waits == []


@respx.mock
def test_cams_does_not_wait_on_minutely_429(monkeypatch):
    waits = []
    monkeypatch.setattr(om, "_sleep", waits.append)
    respx.get(AIR).mock(return_value=httpx.Response(429, json=MINUTELY))
    with httpx.Client() as client, pytest.raises(om.QuotaExceeded):
        om.fetch_cams(client, 45.0, 9.0, "PM10")
    assert waits == []
