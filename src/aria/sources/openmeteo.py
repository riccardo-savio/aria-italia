"""Open-Meteo weather (archive + forecast) with a persisted daily quota, and CAMS."""

import logging
import math
import time
from datetime import date, datetime, timedelta, timezone

import duckdb
import httpx
import pandas as pd

from aria.aggregate import daily_stat

log = logging.getLogger(__name__)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
HOURLY_VARS = (
    "temperature_2m",
    "precipitation",
    "wind_speed_10m",
    "relative_humidity_2m",
    "boundary_layer_height",
    "cloud_cover",
)
CAMS_VARS = {"PM10": "pm10", "PM2.5": "pm2_5", "NO2": "nitrogen_dioxide", "O3": "ozone"}
TIMEZONE = "Etc/GMT-1"
RATE_LIMIT_WAIT = 61  # seconds; the free API also caps units per minute (600)
RATE_LIMIT_RETRIES = 3
_sleep = time.sleep
_UTC1 = timezone(timedelta(hours=1))
_COLS = [
    "temp_mean",
    "temp_max",
    "precip_sum",
    "wind_mean",
    "rh_mean",
    "blh_max",
    "cloud_mean",
]

_UPSERT = """
INSERT INTO weather_daily
SELECT cell_id, date, temp_mean, temp_max, precip_sum, wind_mean, rh_mean,
       blh_max, cloud_mean, is_forecast FROM _weather_rows
ON CONFLICT (cell_id, date) DO UPDATE SET
    temp_mean = excluded.temp_mean, temp_max = excluded.temp_max,
    precip_sum = excluded.precip_sum, wind_mean = excluded.wind_mean,
    rh_mean = excluded.rh_mean, blh_max = excluded.blh_max,
    cloud_mean = excluded.cloud_mean, is_forecast = excluded.is_forecast
"""


class QuotaExceeded(Exception):
    """Open-Meteo quota reached (local budget or HTTP 429)."""


def today() -> date:
    """Current date in fixed UTC+01."""
    return datetime.now(_UTC1).date()


def units(days: int, n_vars: int, n_locations: int) -> float:
    """Open-Meteo cost of a request: ceil(days/14) * ceil(vars/10) per location."""
    return math.ceil(days / 14) * math.ceil(n_vars / 10) * n_locations


class Budget:
    """Daily Open-Meteo unit budget persisted in the ``quota`` table."""

    def __init__(self, con: duckdb.DuckDBPyConnection, daily_limit: float = 9000):
        self.con = con
        self.daily_limit = daily_limit

    def _used(self) -> float:
        row = self.con.execute(
            "SELECT units FROM quota WHERE day = ?", [today()]
        ).fetchone()
        return row[0] if row else 0.0

    def remaining(self) -> float:
        return self.daily_limit - self._used()

    def spend(self, units: float) -> None:
        """Record ``units`` for today; raise QuotaExceeded if that passes the limit."""
        used = self._used()
        if used + units > self.daily_limit:
            raise QuotaExceeded(
                f"Open-Meteo budget: {used:g} used + {units:g} > {self.daily_limit:g}"
            )
        self.con.execute(
            "INSERT INTO quota VALUES (?, ?) "
            "ON CONFLICT (day) DO UPDATE SET units = excluded.units",
            [today(), used + units],
        )


def _get(
    client: httpx.Client, url: str, params: dict, rate_retries: int = 0
) -> list[dict]:
    """GET and normalise to a list (one entry per location, in request order).

    A per-minute rate limit (429 "Minutely ...") is waited out up to
    ``rate_retries`` times; any other 429 (hourly/daily quota) raises QuotaExceeded.
    """
    for attempt in range(rate_retries + 1):
        resp = client.get(url, params=params)
        if resp.status_code != 429:
            break
        if attempt == rate_retries or not _minutely(resp):
            raise QuotaExceeded(f"HTTP 429 from {url}: {_reason(resp)}")
        log.info("Open-Meteo per-minute limit, waiting %ss", RATE_LIMIT_WAIT)
        _sleep(RATE_LIMIT_WAIT)
    resp.raise_for_status()
    body = resp.json()
    return body if isinstance(body, list) else [body]


def _reason(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("reason", ""))
    except (ValueError, AttributeError):  # not JSON, or not an object
        return ""


def _minutely(resp: httpx.Response) -> bool:
    return "minutely" in _reason(resp).lower()


def _location_params(cells: list[tuple[str, float, float]]) -> dict:
    return {
        "latitude": ",".join(str(lat) for _, lat, _ in cells),
        "longitude": ",".join(str(lon) for _, _, lon in cells),
        "hourly": ",".join(HOURLY_VARS),
        "wind_speed_unit": "ms",
        "timezone": TIMEZONE,
    }


def hourly_to_daily(df: pd.DataFrame) -> pd.DataFrame:
    """Daily weather columns per local date from an hourly frame with a ``time`` column."""
    local_date = pd.to_datetime(df["time"]).dt.date
    g = df.groupby(local_date)
    out = pd.DataFrame(
        {
            "temp_mean": g["temperature_2m"].mean(),
            "temp_max": g["temperature_2m"].max(),
            "precip_sum": g["precipitation"].sum(min_count=1),
            "wind_mean": g["wind_speed_10m"].mean(),
            "rh_mean": g["relative_humidity_2m"].mean(),
            "blh_max": g["boundary_layer_height"].max(),
            "cloud_mean": g["cloud_cover"].mean(),
        }
    )
    out.index.name = "date"
    return out[_COLS]


def _write(
    con: duckdb.DuckDBPyConnection,
    cells: list[tuple[str, float, float]],
    payloads: list[dict],
    forecast_from: date | None,
) -> int:
    """Upsert the daily rows of one response batch; return rows written."""
    frames = []
    for (cell, _, _), payload in zip(cells, payloads, strict=True):
        daily = hourly_to_daily(pd.DataFrame(payload["hourly"])).reset_index()
        daily.insert(0, "cell_id", cell)
        daily["is_forecast"] = (
            daily["date"] >= forecast_from if forecast_from is not None else False
        )
        frames.append(daily)
    if not frames:
        return 0
    rows = pd.concat(frames, ignore_index=True)
    con.register("_weather_rows", rows)
    try:
        con.execute(_UPSERT)
    finally:
        con.unregister("_weather_rows")
    return len(rows)


def fetch_history(
    con: duckdb.DuckDBPyConnection,
    client: httpx.Client,
    budget: Budget,
    cells: list[tuple[str, float, float]],
    start: date,
    end: date,
    batch: int = 20,
) -> int:
    """Archive weather per calendar year and batch of cells; return rows written.

    The budget is charged before each request and every response is written at
    once, so a QuotaExceeded keeps the progress made so far.
    """
    total = 0
    for year in range(start.year, end.year + 1):
        first, last = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))
        days = (last - first).days + 1
        for i in range(0, len(cells), batch):
            chunk = cells[i : i + batch]
            budget.spend(units(days, len(HOURLY_VARS), len(chunk)))
            params = _location_params(chunk) | {
                "start_date": first.isoformat(),
                "end_date": last.isoformat(),
            }
            payloads = _get(client, ARCHIVE_URL, params, RATE_LIMIT_RETRIES)
            total += _write(con, chunk, payloads, None)
    return total


def fetch_recent_and_forecast(
    con: duckdb.DuckDBPyConnection,
    client: httpx.Client,
    budget: Budget,
    cells: list[tuple[str, float, float]],
    past_days: int = 14,
    batch: int = 20,
) -> int:
    """Recent days (is_forecast False) plus 5 forecast days (True); return rows written."""
    total, forecast_days = 0, 5
    for i in range(0, len(cells), batch):
        chunk = cells[i : i + batch]
        budget.spend(units(past_days + forecast_days, len(HOURLY_VARS), len(chunk)))
        params = _location_params(chunk) | {
            "past_days": past_days,
            "forecast_days": forecast_days,
        }
        payloads = _get(client, FORECAST_URL, params, RATE_LIMIT_RETRIES)
        total += _write(con, chunk, payloads, today())
    return total


def fetch_cams(
    client: httpx.Client, lat: float, lon: float, pollutant: str, days: int = 5
) -> list[dict]:
    """CAMS Europe daily values (legal statistic) for one point; valid days only."""
    var = CAMS_VARS[pollutant]
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": var,
        "domains": "cams_europe",
        "timezone": TIMEZONE,
        "forecast_days": days,
    }
    hourly = _get(client, AIR_QUALITY_URL, params)[0]["hourly"]
    series = pd.Series(hourly[var], index=pd.to_datetime(hourly["time"]), dtype=float)
    stat = daily_stat(series, pollutant)
    return [
        {"date": d.isoformat(), "value": float(v)} for d, v in stat["value"].items()
    ]
