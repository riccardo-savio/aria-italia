"""Feature table: one row per (station, issue date D) with target date D+h.

Only information available at issue time is used: measurements up to D-1,
climatology from years before the issue year, weather (forecast at inference).
"""

from datetime import date, timedelta
from functools import cache

import duckdb
import numpy as np
import pandas as pd

LAGS = range(1, 8)
WEATHER = (
    "temp_mean",
    "temp_max",
    "precip_sum",
    "wind_mean",
    "rh_mean",
    "blh_max",
    "cloud_mean",
)
CATEGORICAL = ("area", "type")
FEATURES: list[str] = [
    *(f"lag{k}" for k in LAGS),
    "mean7",
    "clim",
    "doy_sin",
    "doy_cos",
    "weekday_target",
    "is_holiday_target",
    *CATEGORICAL,
    *WEATHER,
    *(f"{w}_prev" for w in WEATHER),
]
CLIM_HALF_WINDOW = 15

_FIXED_HOLIDAYS = (
    (1, 1),
    (1, 6),
    (4, 25),
    (5, 1),
    (6, 2),
    (8, 15),
    (11, 1),
    (12, 8),
    (12, 25),
    (12, 26),
)


def _easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month, day = divmod(h + l_ - 7 * m + 114, 31)
    return date(year, month, day + 1)


@cache
def _holidays(year: int) -> frozenset[date]:
    days = {date(year, m, d) for m, d in _FIXED_HOLIDAYS}
    days.add(_easter(year) + timedelta(days=1))  # Easter Monday
    return frozenset(days)


def is_holiday(d: date) -> bool:
    """Italian national holiday (fixed list + Easter Monday); weekends not included."""
    return d in _holidays(d.year)


def _sql(horizon: int, require_lag1: bool) -> str:
    lag_cols = ", ".join(f"l{k}.value AS lag{k}" for k in LAGS)
    lag_joins = "\n".join(
        f"LEFT JOIN mr l{k} ON l{k}.station_id = c.station_id AND l{k}.date = c.issue_date - {k}"
        for k in LAGS
    )
    weather_cols = ", ".join(
        [f"w.{w} AS {w}" for w in WEATHER] + [f"wp.{w} AS {w}_prev" for w in WEATHER]
    )
    if require_lag1:
        cand = """SELECT m.station_id, m.date + 1 AS issue_date
            FROM mr m JOIN issues i ON m.date + 1 = i.issue_date"""
    else:
        cand = """SELECT s.station_id, i.issue_date
            FROM (SELECT DISTINCT station_id FROM m) s CROSS JOIN issues i"""
    w = CLIM_HALF_WINDOW
    return f"""
    WITH m AS (
        SELECT station_id, date, value FROM measurements_daily
        WHERE pollutant = $pollutant AND value IS NOT NULL
    ),
    d AS (SELECT station_id, year(date) AS yr, dayofyear(date) AS doy, value FROM m),
    issues AS (SELECT DISTINCT CAST(issue_date AS DATE) AS issue_date FROM _aria_issues),
    mr AS (  -- measurements in the span of lags and targets
        SELECT * FROM m WHERE date BETWEEN (SELECT min(issue_date) - 7 FROM issues)
            AND (SELECT max(issue_date) + {horizon} FROM issues)
    ),
    cand AS ({cand}),
    -- climatology: per (station, issue year Y, doy) sum/count of values at that doy in
    -- years < Y, then a circular +-{w} day window over doy (366-day circle)
    cum AS (
        SELECT d.station_id, y.yr, d.doy, SUM(d.value) AS s, COUNT(*) AS n
        FROM d JOIN (SELECT DISTINCT year(issue_date) AS yr FROM issues) y ON d.yr < y.yr
        GROUP BY ALL
    ),
    dense AS (  -- every doy 1..366 per (station, year): gaps count as 0 values
        SELECT k.station_id, k.yr, g.range AS doy,
            coalesce(c.s, 0) AS s, coalesce(c.n, 0) AS n
        FROM (SELECT DISTINCT station_id, yr FROM cum) k
        CROSS JOIN range(1, 367) g
        LEFT JOIN cum c ON c.station_id = k.station_id AND c.yr = k.yr AND c.doy = g.range
    ),
    padded AS (
        SELECT * FROM dense
        UNION ALL SELECT station_id, yr, doy + 366, s, n FROM dense WHERE doy <= {w}
        UNION ALL SELECT station_id, yr, doy - 366, s, n FROM dense WHERE doy > 366 - {w}
    ),
    clim AS (
        SELECT * FROM (
            SELECT station_id, yr, doy,
                SUM(s) OVER win / NULLIF(SUM(n) OVER win, 0) AS clim
            FROM padded
            WINDOW win AS (PARTITION BY station_id, yr ORDER BY doy
                           RANGE BETWEEN {w} PRECEDING AND {w} FOLLOWING)
        ) WHERE doy BETWEEN 1 AND 366
    )
    SELECT c.station_id, c.issue_date, c.issue_date + {horizon} AS target_date, yv.value AS y,
        {lag_cols}, cl.clim, st.area, st.type, {weather_cols}
    FROM cand c
    {lag_joins}
    LEFT JOIN mr yv ON yv.station_id = c.station_id AND yv.date = c.issue_date + {horizon}
    LEFT JOIN clim cl ON cl.station_id = c.station_id AND cl.yr = year(c.issue_date)
        AND cl.doy = dayofyear(c.issue_date + {horizon})
    LEFT JOIN stations st ON st.station_id = c.station_id
    LEFT JOIN weather_daily w ON w.cell_id = st.cell_id AND w.date = c.issue_date + {horizon}
    LEFT JOIN weather_daily wp ON wp.cell_id = st.cell_id AND wp.date = c.issue_date - 1
    ORDER BY c.station_id, c.issue_date
    """


def categories(con: duckdb.DuckDBPyConnection) -> dict[str, list[str]]:
    """Sorted category lists of the station categoricals, from ``stations``."""
    return {
        col: [
            r[0]
            for r in con.execute(
                f"SELECT DISTINCT {col} FROM stations WHERE {col} IS NOT NULL ORDER BY 1"
            ).fetchall()
        ]
        for col in CATEGORICAL
    }


def build(
    con: duckdb.DuckDBPyConnection,
    pollutant: str,
    horizon: int,
    issue_dates: pd.DatetimeIndex | None = None,
    *,
    require_lag1: bool = True,
) -> pd.DataFrame:
    """Feature rows for ``pollutant`` at ``horizon`` days ahead.

    ``issue_dates=None`` means every day following a measurement. Rows without
    ``lag1`` are dropped unless ``require_lag1=False`` (inference, where the most
    recent day may not be published yet; HGB handles the NaN).
    """
    if issue_dates is None:
        issues = con.execute(
            "SELECT DISTINCT date + 1 AS issue_date FROM measurements_daily WHERE pollutant = ?",
            [pollutant],
        ).df()
    else:
        issues = pd.DataFrame({"issue_date": pd.DatetimeIndex(issue_dates).normalize()})
    con.register("_aria_issues", issues)
    try:
        df = con.execute(_sql(horizon, require_lag1), {"pollutant": pollutant}).df()
    finally:
        con.unregister("_aria_issues")
    return _finish(df, categories(con))


def _mean7(df: pd.DataFrame) -> pd.Series:
    return df[[f"lag{k}" for k in LAGS]].mean(axis=1)


def mask_lags(df: pd.DataFrame, k: int) -> pd.DataFrame:
    """Copy of ``df`` with ``lag1..lagk`` unknown (not yet published) and ``mean7``
    recomputed from the remaining lags."""
    out = df.copy()
    out[[f"lag{i}" for i in range(1, k + 1)]] = np.nan
    out["mean7"] = _mean7(out)
    return out


def _finish(df: pd.DataFrame, cats: dict[str, list[str]]) -> pd.DataFrame:
    for col in ("issue_date", "target_date"):
        df[col] = pd.to_datetime(df[col])
    lags = [f"lag{k}" for k in LAGS]
    numeric = [*lags, "y", "clim", *WEATHER, *(f"{w}_prev" for w in WEATHER)]
    df[numeric] = df[numeric].astype("float64")
    df["mean7"] = _mean7(df)
    target = df["target_date"].dt
    angle = 2 * np.pi * target.dayofyear.to_numpy() / 365.25
    df["doy_sin"] = np.sin(angle)
    df["doy_cos"] = np.cos(angle)
    df["weekday_target"] = target.weekday.astype("int64")
    years = target.year.unique() if len(df) else []
    holidays = pd.to_datetime(sorted(d for y in years for d in _holidays(int(y))))
    df["is_holiday_target"] = df["target_date"].isin(holidays).astype("int64")
    for col in CATEGORICAL:
        df[col] = pd.Categorical(df[col].astype(object), categories=cats[col])
    return df[["station_id", "issue_date", "target_date", "y", *FEATURES]].reset_index(
        drop=True
    )
