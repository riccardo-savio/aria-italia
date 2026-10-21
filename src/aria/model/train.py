"""Train one quantile HGB model per (pollutant, horizon, quantile)."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from aria.config import HORIZONS, POLLUTANTS, WEATHER_START, data_dir
from aria.model import features

QUANTILES = (0.1, 0.5, 0.9)
MAX_ITER = 300
MAX_ROWS = 400_000
SEED = 0
# share of training rows with lag1 (resp. lag1 and lag2) hidden, as at inference
MASK_LAG1 = 0.3
MASK_LAG2 = 0.1


def model_path(model_dir: Path, pollutant: str, horizon: int, q: float) -> Path:
    return model_dir / f"{pollutant}_h{horizon}_q{q}.joblib"


def fit_models(
    X: pd.DataFrame, y: pd.Series
) -> dict[float, HistGradientBoostingRegressor]:
    """One fitted quantile regressor per quantile in ``QUANTILES``.

    All-NaN numeric columns (e.g. no weather downloaded yet) are fitted as a
    constant 0: HGB cannot bin them, and a constant column never produces a split.
    """
    empty = [c for c in X.columns if X[c].dtype.kind == "f" and X[c].isna().all()]
    X = X.assign(**{c: 0.0 for c in empty})
    return {
        q: HistGradientBoostingRegressor(
            loss="quantile",
            quantile=q,
            max_iter=MAX_ITER,
            categorical_features="from_dtype",
            random_state=SEED,
        ).fit(X, y)
        for q in QUANTILES
    }


def _training_rows(
    con: duckdb.DuckDBPyConnection, pollutant: str, horizon: int, until: date | None
) -> pd.DataFrame:
    """Rows with a known target and at least one known lag (same freshness rule as
    inference), issue date >= WEATHER_START, target < ``until``; lags are masked as
    by the E2a reporting delay (see ``MASK_LAG1`` / ``MASK_LAG2``)."""
    last = con.execute(
        "SELECT max(date) FROM measurements_daily WHERE pollutant = ?", [pollutant]
    ).fetchall()[0][0]
    if last is None:
        return pd.DataFrame()
    end = (
        last + timedelta(days=1)
        if until is None
        else min(until, last + timedelta(days=1))
    )
    if end < WEATHER_START:
        return pd.DataFrame()
    rows = features.build(
        con, pollutant, horizon, pd.date_range(WEATHER_START, end), require_lag1=False
    )
    lags = [f"lag{k}" for k in features.LAGS]
    keep = rows["y"].notna() & rows[lags].notna().any(axis=1)
    if until is not None:
        keep &= rows["target_date"] < pd.Timestamp(until)
    rows = rows[keep]
    if len(rows) > MAX_ROWS:
        rows = rows.sample(n=MAX_ROWS, random_state=SEED).sort_index()
    u = np.random.default_rng(SEED).random(len(rows))
    only1 = u < MASK_LAG1
    both = (u >= MASK_LAG1) & (u < MASK_LAG1 + MASK_LAG2)
    return pd.concat(
        [
            rows[~(only1 | both)],
            features.mask_lags(rows[only1], 1),
            features.mask_lags(rows[both], 2),
        ]
    ).sort_index()


def train(
    con: duckdb.DuckDBPyConnection,
    until: date | None = None,
    out_dir: Path | None = None,
) -> str:
    """Fit all models, save them under ``<out_dir or data_dir()/models>/<version>/`` and
    record ``meta.model_version`` / ``meta.model_dir``. Returns the version."""
    version = datetime.now().strftime("%Y%m%d-%H%M")
    model_dir = ((out_dir or data_dir() / "models") / version).resolve()
    model_dir.mkdir(parents=True, exist_ok=True)
    fitted = 0
    for pollutant in POLLUTANTS:
        for horizon in HORIZONS:
            rows = _training_rows(con, pollutant, horizon, until)
            if rows.empty:
                continue
            models = fit_models(rows[features.FEATURES], rows["y"])
            for q, model in models.items():
                joblib.dump(model, model_path(model_dir, pollutant, horizon, q))
            fitted += 1
    if not fitted:
        raise ValueError("no training data: download measurements and weather first")
    spec = {"columns": features.FEATURES, "categories": features.categories(con)}
    (model_dir / "features.json").write_text(json.dumps(spec, indent=2))
    con.executemany(
        "INSERT OR REPLACE INTO meta VALUES (?, ?)",
        [["model_version", version], ["model_dir", str(model_dir)]],
    )
    return version


def model_dir(con: duckdb.DuckDBPyConnection) -> Path | None:
    """Directory of the current model (``meta.model_dir``), or None if never trained."""
    meta = dict(
        con.execute(
            "SELECT key, value FROM meta WHERE key IN ('model_version', 'model_dir')"
        ).fetchall()
    )
    version = meta.get("model_version")
    if version is None:
        return None
    return Path(meta.get("model_dir") or data_dir() / "models" / version)


def has_model(con: duckdb.DuckDBPyConnection) -> bool:
    """True when a trained model is recorded and its files are on disk."""
    path = model_dir(con)
    return path is not None and (path / "features.json").exists()
