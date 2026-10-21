"""Legal daily statistics from hourly EEA values (fixed UTC+01 day boundaries)."""

import pandas as pd

MIN_HOURS = 18
NO2_HOURLY_LIMIT = 200.0
O3_WINDOW = 8
O3_MIN_WINDOW_HOURS = 6
_EMPTY = ["value", "hours_over"]
# Upper bound for a single raw EEA value (hourly or daily, ug/m3). Real files carry
# -9999 sentinels and spikes up to 1e14 with Validity > 0; verified data has its
# 99.999th percentile well below these (PM10 ~820, PM2.5 ~700, NO2 ~210, O3 ~250).
PLAUSIBLE_MAX = {"PM10": 2000.0, "PM2.5": 1500.0, "NO2": 1000.0, "O3": 800.0}


def _empty() -> pd.DataFrame:
    return pd.DataFrame(
        {"value": pd.Series(dtype=float), "hours_over": pd.Series(dtype="Int64")},
        index=pd.Index([], name="date"),
    )


def daily_stat(hourly: pd.Series, pollutant: str) -> pd.DataFrame:
    """Daily value per date from valid hourly values indexed by hour start."""
    hourly = hourly.dropna()
    if hourly.empty:
        return _empty()
    hourly = hourly.sort_index()
    if pollutant == "O3":
        return _o3(hourly)
    grouped = hourly.groupby(hourly.index.date)
    count = grouped.count()
    if pollutant == "NO2":
        out = pd.DataFrame(
            {
                "value": grouped.max(),
                "hours_over": grouped.agg(lambda s: int((s > NO2_HOURLY_LIMIT).sum())),
            }
        )
    else:
        out = pd.DataFrame({"value": grouped.mean(), "hours_over": 0})
    out = out[count >= MIN_HOURS]
    out["hours_over"] = out["hours_over"].astype(int)
    out.index.name = "date"
    return out[_EMPTY]


def _o3(hourly: pd.Series) -> pd.DataFrame:
    full = hourly.reindex(
        pd.date_range(
            hourly.index.min().floor("D"), hourly.index.max().ceil("h"), freq="h"
        )
    )
    means = full.rolling(O3_WINDOW, min_periods=O3_MIN_WINDOW_HOURS).mean().dropna()
    grouped = means.groupby(means.index.date)
    out = pd.DataFrame({"value": grouped.max(), "hours_over": 0})
    out = out[grouped.count() >= MIN_HOURS]
    out.index.name = "date"
    return out[_EMPTY]


def from_parquet_frame(df: pd.DataFrame, pollutant: str) -> pd.DataFrame:
    """Daily rows (date, value, hours_over, verified) from one sampling point's frame.

    Raw values that are invalid or outside ``[0, PLAUSIBLE_MAX]`` are dropped.
    """
    cols = ["date", "value", "hours_over", "verified", "from_day_rows"]
    value = df["Value"].astype(float)
    df = df.assign(Value=value)[
        (df["Validity"] > 0) & value.between(0, PLAUSIBLE_MAX[pollutant])
    ]
    if df.empty:
        return pd.DataFrame(columns=cols)
    df = df.assign(
        Start=pd.to_datetime(df["Start"]),
        ok=df["Verification"] == 1,
    )
    parts = []
    hourly = df[df["AggType"] == "hour"]
    if pollutant in ("PM10", "PM2.5"):
        day = df[df["AggType"] == "day"]
        if not day.empty:
            parts.append(
                pd.DataFrame(
                    {
                        "date": day["Start"].dt.date,
                        "value": day["Value"],
                        "hours_over": 0,
                        "verified": day["ok"],
                        "from_day_rows": True,
                    }
                )
            )
            covered = set(day["Start"].dt.date)
            hourly = hourly[~hourly["Start"].dt.date.isin(covered)]
    if not hourly.empty:
        stat = daily_stat(hourly.set_index("Start")["Value"], pollutant)
        verified = hourly.groupby(hourly["Start"].dt.date)["ok"].all()
        stat = stat.reset_index()
        stat["verified"] = stat["date"].map(verified).astype(bool)
        stat["from_day_rows"] = False
        parts.append(stat)
    if not parts:
        return pd.DataFrame(columns=cols)
    out = pd.concat(parts, ignore_index=True)
    out["hours_over"] = out["hours_over"].astype(int)
    return out[cols].sort_values("date").reset_index(drop=True)
