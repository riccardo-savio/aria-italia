"""DuckDB schema and connection helpers."""

import threading
from pathlib import Path

import duckdb

from aria.config import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS stations (
    station_id TEXT PRIMARY KEY, name TEXT, lat DOUBLE, lon DOUBLE,
    comune TEXT, comune_key TEXT, provincia TEXT, regione TEXT, area TEXT,
    type TEXT, cell_id TEXT, active BOOLEAN
);
CREATE TABLE IF NOT EXISTS sampling_points (
    sampling_point TEXT PRIMARY KEY, station_id TEXT, pollutant TEXT
);
CREATE TABLE IF NOT EXISTS measurements_daily (
    station_id TEXT, pollutant TEXT, date DATE, value DOUBLE,
    hours_over INTEGER, verified BOOLEAN,
    PRIMARY KEY (station_id, pollutant, date)
);
CREATE TABLE IF NOT EXISTS weather_daily (
    cell_id TEXT, date DATE, temp_mean DOUBLE, temp_max DOUBLE,
    precip_sum DOUBLE, wind_mean DOUBLE, rh_mean DOUBLE, blh_max DOUBLE,
    cloud_mean DOUBLE, is_forecast BOOLEAN,
    PRIMARY KEY (cell_id, date)
);
CREATE TABLE IF NOT EXISTS forecasts (
    station_id TEXT, pollutant TEXT, issue_date DATE, target_date DATE,
    q10 DOUBLE, q50 DOUBLE, q90 DOUBLE, p_exceed DOUBLE, model_version TEXT,
    PRIMARY KEY (station_id, pollutant, issue_date, target_date)
);
CREATE TABLE IF NOT EXISTS fetch_log (
    source TEXT, key TEXT, etag TEXT, fetched_at TIMESTAMP,
    PRIMARY KEY (source, key)
);
CREATE TABLE IF NOT EXISTS quota (day DATE PRIMARY KEY, units DOUBLE);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

_shared: dict[Path, duckdb.DuckDBPyConnection] = {}
_lock = threading.Lock()


def connect(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """Open a new connection (default: ``config.db_path()``) and ensure the schema."""
    con = duckdb.connect(str(path or db_path()))
    con.execute(SCHEMA)
    return con


def shared(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """One cached connection per resolved path; use ``.cursor()`` per thread."""
    resolved = Path(path or db_path()).resolve()
    with _lock:
        con = _shared.get(resolved)
        if con is None:
            con = connect(resolved)
            _shared[resolved] = con
        return con
