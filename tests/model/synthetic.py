"""Synthetic DuckDB shared by the model tests."""

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from aria import db as aria_db

ISSUE = date(2023, 1, 1)
STATIONS = {  # station_id: (cell_id, area, type, last measured day)
    "S1": ("45.00_9.00", "urban", "traffic", ISSUE - timedelta(1)),
    "S2": ("45.25_9.25", "suburban", "background", ISSUE - timedelta(3)),
    "S3": ("44.50_11.25", "rural", "background", ISSUE - timedelta(10)),
}
SCALE = {"PM10": 1.0, "PM2.5": 0.6, "NO2": 1.4, "O3": -1.0}


def synthetic_db(path: Path) -> None:
    """3 stations x 2 years with seasonality + weather correlation (fixed seed)."""
    rng = np.random.default_rng(0)
    con = aria_db.connect(path)
    days = pd.date_range("2021-01-01", ISSUE + timedelta(10))
    doy = days.dayofyear.to_numpy()
    season = np.cos(2 * np.pi * doy / 365.25)
    for i, (sid, (cell, area, type_, last)) in enumerate(STATIONS.items()):
        con.execute(
            "INSERT INTO stations VALUES (?, ?, 45, 9, 'c', 'c', 'MI', 'Lombardia', ?, ?, ?, true)",
            [sid, sid, area, type_, cell],
        )
        wind = rng.gamma(2.0, 1.5, len(days))
        temp = 12 - 10 * season + rng.normal(0, 2, len(days))
        weather = pd.DataFrame(
            {
                "cell_id": cell,
                "date": days.date,
                "temp_mean": temp,
                "temp_max": temp + 5,
                "precip_sum": rng.exponential(2.0, len(days)),
                "wind_mean": wind,
                "rh_mean": rng.uniform(40, 95, len(days)),
                "blh_max": 600 + 400 * -season + rng.normal(0, 50, len(days)),
                "cloud_mean": rng.uniform(0, 100, len(days)),
                "is_forecast": days.date >= ISSUE,
            }
        )
        con.register("_weather", weather)
        con.execute("INSERT INTO weather_daily SELECT * FROM _weather")
        measured = days.date <= last
        for pollutant, scale in SCALE.items():
            value = (
                40
                + scale * 15 * season
                - 3 * wind
                + 5 * i
                + rng.normal(0, 4, len(days))
            )
            df = pd.DataFrame(
                {
                    "station_id": sid,
                    "pollutant": pollutant,
                    "date": days.date[measured],
                    "value": np.clip(value[measured], 1, None),
                }
            )
            con.register("_rows", df)
            con.execute(
                "INSERT INTO measurements_daily "
                "SELECT station_id, pollutant, date, value, 0, true FROM _rows"
            )
    con.close()
