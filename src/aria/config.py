"""Project-wide configuration: paths and constants."""

import os
from datetime import date
from pathlib import Path

POLLUTANTS: tuple[str, ...] = ("PM10", "PM2.5", "NO2", "O3")
HORIZONS = range(5)
EEA_CODES = {"PM10": 5, "PM2.5": 6001, "O3": 7, "NO2": 8}
HISTORY_START = date(2013, 1, 1)
WEATHER_START = date(2021, 1, 1)

_REPO_ROOT = Path(__file__).resolve().parents[2]


def repo_root() -> Path:
    return _REPO_ROOT


def data_dir() -> Path:
    """Data directory (``ARIA_DATA_DIR`` or ``<repo>/var``), created if missing."""
    path = Path(os.environ.get("ARIA_DATA_DIR") or _REPO_ROOT / "var")
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "aria.duckdb"


def cache_dir() -> Path:
    return data_dir() / "cache"
