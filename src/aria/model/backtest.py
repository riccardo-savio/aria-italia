"""Time-ordered backtest: aria vs persistence vs the thesis random forest."""

import logging
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

from aria.config import HORIZONS, POLLUTANTS
from aria.model import features, train

log = logging.getLogger(__name__)

COLUMNS = ["pollutant", "horizon", "model", "mae", "coverage_80", "n"]
RF_PARAMS = {
    "n_estimators": 512,
    "max_depth": 8,
    "min_samples_leaf": 2,
    "random_state": 0,
    "n_jobs": -1,
}
RF_MAX_ROWS = 100_000
OBSERVED_WEATHER_NOTE = (
    "Nota: il backtest usa il meteo osservato del giorno previsto, quindi è un "
    "limite superiore rispetto alle previsioni reali."
)
_LAGS = [f"lag{k}" for k in features.LAGS]


def persistence(df: pd.DataFrame) -> pd.Series:
    """Most recent available measurement: lag1, else lag2, ... lag7."""
    return df[_LAGS].bfill(axis=1).iloc[:, 0]


def _test_rows(
    con: duckdb.DuckDBPyConnection, pollutant: str, horizon: int, test_year: int
) -> pd.DataFrame:
    """Inference-like rows (lags not masked) whose target falls in ``test_year``."""
    rows = features.build(con, pollutant, horizon, require_lag1=False)
    keep = (
        rows["y"].notna()
        & rows[_LAGS].notna().any(axis=1)
        & (rows["target_date"].dt.year == test_year)
    )
    return rows[keep].reset_index(drop=True)


def _thesis_rf(train_rows: pd.DataFrame, test_rows: pd.DataFrame) -> np.ndarray:
    if len(train_rows) > RF_MAX_ROWS:
        train_rows = train_rows.sample(n=RF_MAX_ROWS, random_state=train.SEED)
    X = pd.get_dummies(
        train_rows[features.FEATURES], columns=list(features.CATEGORICAL)
    )
    X_test = pd.get_dummies(
        test_rows[features.FEATURES], columns=list(features.CATEGORICAL)
    ).reindex(columns=X.columns, fill_value=0)
    return RandomForestRegressor(**RF_PARAMS).fit(X, train_rows["y"]).predict(X_test)


def _aria(train_rows: pd.DataFrame, test_rows: pd.DataFrame) -> np.ndarray:
    models = train.fit_models(train_rows[features.FEATURES], train_rows["y"])
    X = test_rows[features.FEATURES]
    preds = np.column_stack([models[q].predict(X) for q in train.QUANTILES])
    return np.clip(np.sort(preds, axis=1), 0, None)


def run(con: duckdb.DuckDBPyConnection, test_year: int) -> pd.DataFrame:
    """MAE (and 80% interval coverage for ``aria``) per pollutant, horizon and model.

    Training uses the production rows with target before ``test_year``; test rows
    are all measured targets inside ``test_year``. Pairs lacking either are skipped
    and listed in ``result.attrs["skipped"]``.
    """
    out: list[dict] = []
    skipped: list[tuple[str, int]] = []
    for pollutant in POLLUTANTS:
        for horizon in HORIZONS:
            train_rows = train._training_rows(
                con, pollutant, horizon, until=date(test_year, 1, 1)
            )
            test_rows = (
                _test_rows(con, pollutant, horizon, test_year)
                if len(train_rows)
                else train_rows
            )
            if train_rows.empty or test_rows.empty:
                log.warning("backtest: skipping %s D+%d (no data)", pollutant, horizon)
                skipped.append((pollutant, horizon))
                continue
            y = test_rows["y"].to_numpy()
            q = _aria(train_rows, test_rows)
            predictions = {
                "aria": q[:, 1],
                "persistence": persistence(test_rows).to_numpy(),
                "thesis_rf": _thesis_rf(train_rows, test_rows),
            }
            for model, pred in predictions.items():
                out.append(
                    {
                        "pollutant": pollutant,
                        "horizon": horizon,
                        "model": model,
                        "mae": float(np.abs(y - pred).mean()),
                        "coverage_80": float(((y >= q[:, 0]) & (y <= q[:, 2])).mean())
                        if model == "aria"
                        else np.nan,
                        "n": len(y),
                    }
                )
    df = pd.DataFrame(out, columns=COLUMNS)
    df.attrs.update(skipped=skipped, year=test_year)
    return df


def write_report(df: pd.DataFrame, path: Path) -> None:
    """Write the Markdown report (one table per pollutant) to ``path``."""
    year = df.attrs.get("year")
    lines = [f"# Backtest {year}" if year else "# Backtest", ""]
    lines += [
        "persistence = most recent available measurement (lag1, else lag2, ...).",
        "",
        OBSERVED_WEATHER_NOTE,
        "",
    ]
    for pollutant in POLLUTANTS:
        part = df[df["pollutant"] == pollutant]
        if part.empty:
            continue
        lines += [
            f"## {pollutant}",
            "",
            "| horizon | model | mae | coverage_80 | n |",
            "|---|---|---|---|---|",
        ]
        for r in part.sort_values(["horizon", "model"]).itertuples():
            cov = "" if pd.isna(r.coverage_80) else f"{r.coverage_80 * 100:.0f}%"
            lines.append(f"| D+{r.horizon} | {r.model} | {r.mae:.1f} | {cov} | {r.n} |")
        lines.append("")
    skipped = df.attrs.get("skipped") or []
    if skipped:
        pairs = ", ".join(f"{p} D+{h}" for p, h in skipped)
        lines += [f"Skipped (no training or test rows): {pairs}", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines))
