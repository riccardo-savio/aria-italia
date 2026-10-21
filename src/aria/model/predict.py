"""Write D+0...D+4 quantile forecasts for every station with recent data."""

import json
from datetime import date, timedelta

import duckdb
import joblib
import numpy as np
import pandas as pd

from aria.config import HORIZONS, POLLUTANTS
from aria.limits import LIMITS
from aria.model import features, train
from aria.model.probability import p_exceed
from aria.sources.openmeteo import today

RECENT_DAYS = 7


def _recent_stations(
    con: duckdb.DuckDBPyConnection, pollutant: str, issue: date
) -> set[str]:
    """Active stations whose latest measurement before ``issue`` is within 7 days."""
    rows = con.execute(
        """
        SELECT m.station_id FROM measurements_daily m
        JOIN stations s ON s.station_id = m.station_id AND s.active
        WHERE m.pollutant = ? AND m.date < ? AND m.value IS NOT NULL
        GROUP BY m.station_id HAVING max(m.date) >= ?
        """,
        [pollutant, issue, issue - timedelta(days=RECENT_DAYS)],
    ).fetchall()
    return {r[0] for r in rows}


def predict_all(con: duckdb.DuckDBPyConnection, issue_date: date | None = None) -> int:
    """Upsert forecasts issued on ``issue_date`` (default: today in UTC+01) into
    ``forecasts``; returns rows written (0 when no model has been trained)."""
    if not train.has_model(con):
        return 0
    model_dir = train.model_dir(con)
    version = con.execute(
        "SELECT value FROM meta WHERE key = 'model_version'"
    ).fetchall()[0][0]
    spec = json.loads((model_dir / "features.json").read_text())
    issue = issue_date or today()
    written = 0
    for pollutant in POLLUTANTS:
        stations = _recent_stations(con, pollutant, issue)
        if not stations:
            continue
        for horizon in HORIZONS:
            paths = [
                train.model_path(model_dir, pollutant, horizon, q)
                for q in train.QUANTILES
            ]
            if not all(p.exists() for p in paths):
                continue
            rows = features.build(
                con, pollutant, horizon, pd.DatetimeIndex([issue]), require_lag1=False
            )
            rows = rows[rows["station_id"].isin(stations)].reset_index(drop=True)
            if rows.empty:
                continue
            X = rows[spec["columns"]].copy()
            for col, cats in spec["categories"].items():
                X[col] = pd.Categorical(X[col].astype(object), categories=cats)
            preds = np.column_stack([joblib.load(p).predict(X) for p in paths])
            preds = np.clip(np.sort(preds, axis=1), 0, None)
            limit = LIMITS[pollutant].value
            out = pd.DataFrame(
                {
                    "station_id": rows["station_id"],
                    "pollutant": pollutant,
                    "issue_date": rows["issue_date"].dt.date,
                    "target_date": rows["target_date"].dt.date,
                    "q10": preds[:, 0],
                    "q50": preds[:, 1],
                    "q90": preds[:, 2],
                    "p_exceed": [p_exceed(*q, limit) for q in preds],
                    "model_version": version,
                }
            )
            con.register("_forecast_rows", out)
            try:
                con.execute(
                    "INSERT OR REPLACE INTO forecasts BY NAME SELECT * FROM _forecast_rows"
                )
            finally:
                con.unregister("_forecast_rows")
            written += len(out)
    return written
