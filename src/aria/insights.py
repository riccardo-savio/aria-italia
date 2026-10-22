"""Station-card insights: exceedances, history, improvement conditions, outlook.

All functions return plain JSON-ready dicts (dates as ``YYYY-MM-DD`` strings, no numpy
types). Text is left to the UI; ``today`` is always passed explicitly.
"""

from __future__ import annotations

import operator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

import numpy as np
import pandas as pd

from aria.config import HISTORY_START, WEATHER_START
from aria.limits import LIMITS
from aria.model.features import is_holiday
from aria.model.predict import RECENT_DAYS

EVENT_DOY_WINDOW = 30
IMPROVE_DAYS = 3
MIN_EVENTS = 10
MIN_PAST_YEARS = 3
FORECAST_DAYS = 4

_OPS = {">=": operator.ge, "<": operator.lt, ">": operator.gt}


@dataclass(frozen=True)
class Condition:
    key: str
    label: str
    column: str
    op: Literal[">=", "<", ">"]
    threshold: float


_WIND = Condition("wind", "wind ≥ 3 m/s", "wind_mean", ">=", 3)
CONDITIONS: dict[str, list[Condition]] = {
    "PM10": [
        Condition("rain", "rain ≥ 5 mm", "precip_sum", ">=", 5),
        _WIND,
        Condition("mixing", "mixing height > 800 m", "blh_max", ">", 800),
    ],
    "PM2.5": [
        Condition("rain", "rain ≥ 5 mm", "precip_sum", ">=", 5),
        _WIND,
        Condition("mixing", "mixing height > 800 m", "blh_max", ">", 800),
    ],
    "NO2": [
        _WIND,
        Condition("mixing", "mixing height > 600 m", "blh_max", ">", 600),
        Condition("holiday", "weekend or holiday", "", ">=", 0),
    ],
    "O3": [
        Condition("cool", "max temperature < 28 °C", "temp_max", "<", 28),
        Condition("cloudy", "cloud cover > 60 %", "cloud_mean", ">", 60),
    ],
}


def _iso(d) -> str:
    return pd.Timestamp(d).date().isoformat()


def _measurements(
    con, station_id: str, pollutant: str, start: date, end: date
) -> pd.DataFrame:
    df = con.execute(
        "SELECT date, value, hours_over FROM measurements_daily "
        "WHERE station_id = ? AND pollutant = ? AND date BETWEEN ? AND ? "
        "AND value IS NOT NULL ORDER BY date",
        [station_id, pollutant, start, end],
    ).df()
    df["date"] = pd.to_datetime(df["date"])
    return df


def _doy_dist(doy: pd.Series | np.ndarray, ref: int) -> np.ndarray:
    d = np.abs(np.asarray(doy) - ref)
    return np.minimum(d, 366 - d)


def exceedances_ytd(con, station_id: str, pollutant: str, today: date) -> dict:
    """Exceedances from Jan 1 of ``today.year`` to ``today`` (NO2: hours over)."""
    lim = LIMITS[pollutant]
    start = date(today.year, 1, 1)
    if lim.allowance_unit == "hours":
        sql = "SELECT COALESCE(SUM(hours_over), 0)"
    else:
        sql = "SELECT COUNT(*) FILTER (WHERE value > ?)"
    params = [] if lim.allowance_unit == "hours" else [lim.value]
    row = con.execute(
        sql + " FROM measurements_daily WHERE station_id = ? AND pollutant = ? "
        "AND date BETWEEN ? AND ?",
        [*params, station_id, pollutant, start, today],
    ).fetchone()
    return {
        "count": int(row[0] or 0),
        "allowed": int(lim.yearly_allowance),
        "unit": lim.allowance_unit,
    }


def history(
    con, station_id: str, pollutant: str, today: date, window_days: int = 15
) -> dict | None:
    """Latest measured day versus the same seasonal window in past years."""
    df = _measurements(con, station_id, pollutant, HISTORY_START, today)
    if df.empty:
        return None
    last = df.iloc[-1]
    last_date = last["date"]
    value = float(last["value"])
    ref = int(last_date.dayofyear)
    df["year"] = df["date"].dt.year
    win = df[_doy_dist(df["date"].dt.dayofyear, ref) <= window_days]
    need = (2 * window_days + 1) / 2
    counts = win.groupby("year")["value"].count()
    ok_years = [int(y) for y, c in counts.items() if c >= need]
    past_years = [y for y in ok_years if y < today.year]
    if len(past_years) < MIN_PAST_YEARS:
        return None
    past = win[win["year"].isin(past_years)]["value"].to_numpy()
    years = sorted(past_years + ([today.year] if today.year in ok_years else []))
    means = win[win["year"].isin(years)].groupby("year")["value"].mean()
    return {
        "date": _iso(last_date),
        "value": round(value, 1),
        "percentile": round(float((past < value).mean() * 100)),
        "p25": round(float(np.percentile(past, 25)), 1),
        "p75": round(float(np.percentile(past, 75)), 1),
        "since_year": int(min(past_years)),
        "yearly_means": [
            {"year": int(y), "mean": round(float(means[y]), 1)} for y in years
        ],
    }


def _is_off_day(d: pd.Timestamp) -> bool:
    return d.weekday() >= 5 or is_holiday(d.date())


def _holds(
    cond: Condition, dates: pd.DatetimeIndex, weather: pd.DataFrame
) -> np.ndarray:
    """Boolean array: does the condition hold on each date (missing weather -> False)."""
    if cond.key == "holiday":
        return np.array([_is_off_day(d) for d in dates], dtype=bool)
    col = weather[cond.column].reindex(dates).to_numpy(dtype=float)
    with np.errstate(invalid="ignore"):
        return np.asarray(_OPS[cond.op](col, cond.threshold)) & ~np.isnan(col)


def latest_forecasts(con, station_id: str, pollutant: str, today: date) -> list[dict]:
    """Rows from ``today`` onwards of the latest issue not after ``today``."""
    rows = con.execute(
        "SELECT target_date, q50, p_exceed, q10, q90 FROM forecasts WHERE station_id = ? "
        "AND pollutant = ? AND target_date >= ? AND issue_date = (SELECT MAX(issue_date) "
        "FROM forecasts WHERE station_id = ? AND pollutant = ? AND issue_date <= ?) "
        "ORDER BY target_date",
        [station_id, pollutant, today, station_id, pollutant, today],
    ).fetchall()
    return [
        {
            "target_date": _iso(r[0]),
            "q50": r[1],
            "p_exceed": r[2],
            "q10": r[3],
            "q90": r[4],
        }
        for r in rows
    ]


def _already_ok(rows: list[dict], limit: float, today: date) -> bool:
    """Today's and tomorrow's rows both exist and are under the limit."""
    by_date = {r["target_date"]: r["q50"] for r in rows}
    days = [(today + timedelta(days=k)).isoformat() for k in (0, 1)]
    return all(by_date.get(d) is not None and by_date[d] <= limit for d in days)


def conditions(con, station_id: str, pollutant: str, today: date) -> dict:
    """Weather conditions that tend to accompany improvement after an exceedance."""
    limit = LIMITS[pollutant].value
    if _already_ok(latest_forecasts(con, station_id, pollutant, today), limit, today):
        return {"status": "already_ok", "items": []}

    row = con.execute(
        "SELECT cell_id FROM stations WHERE station_id = ?", [station_id]
    ).fetchone()
    cell = row[0] if row else None
    insufficient = {"status": "insufficient_data", "items": []}
    if cell is None:
        return insufficient

    df = _measurements(con, station_id, pollutant, WEATHER_START, today)
    if df.empty:
        return insufficient
    series = df.set_index("date")["value"]
    ref = today.timetuple().tm_yday
    ev = df[
        (df["value"] > limit)
        & (df["date"] <= pd.Timestamp(today - timedelta(days=4)))
        & (_doy_dist(df["date"].dt.dayofyear, ref) <= EVENT_DOY_WINDOW)
    ]["date"]
    ev_dates = pd.DatetimeIndex(ev)
    if len(ev_dates) == 0:
        return insufficient

    nxt = np.column_stack(
        [
            series.reindex(ev_dates + pd.Timedelta(days=k)).to_numpy(dtype=float)
            for k in range(1, IMPROVE_DAYS + 1)
        ]
    )
    with np.errstate(invalid="ignore"):
        better = nxt <= limit  # NaN -> False
    measured = ~np.isnan(nxt).all(
        axis=1
    )  # events with all next days missing are dropped
    ev_dates, nxt, better = ev_dates[measured], nxt[measured], better[measured]
    if len(ev_dates) == 0:
        return insufficient
    improved = better.any(axis=1)
    first_k = better.argmax(axis=1) + 1
    comp = ev_dates + pd.to_timedelta(np.where(improved, first_k, 1), unit="D")

    w = con.execute(
        "SELECT date, temp_mean, temp_max, precip_sum, wind_mean, rh_mean, blh_max, cloud_mean "
        "FROM weather_daily WHERE cell_id = ? ORDER BY date",
        [cell],
    ).df()
    w["date"] = pd.to_datetime(w["date"])
    w = w.set_index("date")
    has_w = np.asarray(comp.isin(w.index))
    comp, improved = comp[has_w], improved[has_w]
    if len(comp) < MIN_EVENTS:
        return insufficient

    horizon = pd.DatetimeIndex(
        [pd.Timestamp(today + timedelta(days=k)) for k in range(1, FORECAST_DAYS + 1)]
    )
    items = []
    for cond in CONDITIONS[pollutant]:
        held = _holds(cond, comp, w)
        share = float(held[improved].mean()) if improved.any() else 0.0
        freq_non = float(held[~improved].mean()) if (~improved).any() else 0.0
        if share <= freq_non:
            continue
        fut = _holds(cond, horizon, w)
        fdate = _iso(horizon[int(fut.argmax())]) if fut.any() else None
        items.append(
            {
                "key": cond.key,
                "label": cond.label,
                "share": round(share, 2),
                "forecast_date": fdate,
            }
        )
    items.sort(key=lambda i: i["share"], reverse=True)
    return {"status": "ok", "items": items}


def when_improves(forecast_rows: list[dict], limit: float, today: date) -> dict:
    """First forecast day expected to be back under the limit."""
    if _already_ok(forecast_rows, limit, today):
        return {"status": "already_ok", "date": None, "probability": None}
    for r in forecast_rows:
        if r["q50"] <= limit and r["p_exceed"] < 0.5:
            return {
                "status": "date",
                "date": r["target_date"],
                "probability": round(1 - float(r["p_exceed"]), 2),
            }
    return {"status": "not_in_horizon", "date": None, "probability": None}


def station_state(
    con, station_id: str, pollutant: str, today: date
) -> Literal["ok", "stale", "no_model"]:
    """Why a station card may have no forecast: stale data or no trained model."""
    last = con.execute(
        "SELECT MAX(date) FROM measurements_daily WHERE station_id = ? AND pollutant = ? "
        "AND value IS NOT NULL",
        [station_id, pollutant],
    ).fetchone()[0]
    if last is None or last < today - timedelta(days=RECENT_DAYS):
        return "stale"
    has_model = con.execute("SELECT 1 FROM meta WHERE key = 'model_version'").fetchone()
    return "ok" if has_model else "no_model"
