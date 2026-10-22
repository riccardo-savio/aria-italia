import numpy as np
import pandas as pd
import pytest
from synthetic import synthetic_db
from threadpoolctl import threadpool_limits

from aria import db as aria_db
from aria.config import HORIZONS, POLLUTANTS
from aria.model import backtest, train

YEAR = 2022


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    path = tmp_path_factory.mktemp("bt") / "bt.duckdb"
    synthetic_db(path)
    con = aria_db.connect(path)
    seen = []
    real = train._training_rows

    def spy(*args, **kwargs):
        rows = real(*args, **kwargs)
        seen.append(rows)
        return rows

    with pytest.MonkeyPatch.context() as mp, threadpool_limits(1):
        mp.setattr(train, "MAX_ITER", 10)
        mp.setattr(backtest, "RF_PARAMS", {**backtest.RF_PARAMS, "n_estimators": 8})
        mp.setattr(train, "_training_rows", spy)
        df = backtest.run(con, YEAR)
    con.close()
    return df, seen


def test_training_rows_strictly_before_test_year(result):
    _, seen = result
    assert len(seen) == len(POLLUTANTS) * len(HORIZONS)
    assert all(
        (rows.target_date < pd.Timestamp(YEAR, 1, 1)).all()
        for rows in seen
        if len(rows)
    )


def test_run_shape_and_models(result):
    df, _ = result
    assert list(df.columns) == [
        "pollutant",
        "horizon",
        "model",
        "mae",
        "coverage_80",
        "n",
    ]
    assert len(df) == len(POLLUTANTS) * len(HORIZONS) * 3
    assert set(df.model) == {"aria", "persistence", "thesis_rf"}
    aria = df[df.model == "aria"]
    assert aria.coverage_80.between(0, 1).all()
    assert df[df.model != "aria"].coverage_80.isna().all()
    assert (df.n > 0).all() and df.mae.notna().all()
    # same test rows for every model
    assert (df.groupby(["pollutant", "horizon"]).n.nunique() == 1).all()


def test_persistence_mae_matches_manual_computation():
    frame = pd.DataFrame(
        {
            "lag1": [10.0, np.nan, np.nan],
            "lag2": [5.0, 20.0, np.nan],
            "lag3": [np.nan, 1.0, 7.0],
            **{f"lag{k}": np.nan for k in range(4, 8)},
            "y": [12.0, 25.0, 4.0],
        }
    )
    pred = backtest.persistence(frame)
    assert pred.tolist() == [10.0, 20.0, 7.0]
    assert np.abs(frame.y - pred).mean() == pytest.approx((2 + 5 + 3) / 3)


def test_run_skips_pairs_without_training_rows(tmp_path):
    path = tmp_path / "bt.duckdb"
    synthetic_db(path)
    con = aria_db.connect(path)
    df = backtest.run(con, 2021)  # nothing before 2021 -> nothing to train on
    con.close()
    assert df.empty
    assert len(df.attrs["skipped"]) == len(POLLUTANTS) * len(HORIZONS)


def test_report_contains_all_pollutants(result, tmp_path):
    df, _ = result
    path = tmp_path / "sub" / "report.md"
    backtest.write_report(df, path)
    text = path.read_text()
    assert str(YEAR) in text.splitlines()[0]
    for pollutant in POLLUTANTS:
        assert f"## {pollutant}" in text
    assert "persistence" in text and "most recent available measurement" in text
    assert "%" in text


def test_report_notes_skipped_pairs(tmp_path):
    df = pd.DataFrame(
        {
            "pollutant": ["PM10"],
            "horizon": [1],
            "model": ["aria"],
            "mae": [3.14],
            "coverage_80": [0.8],
            "n": [10],
        }
    )
    df.attrs["skipped"] = [("O3", 2)]
    path = tmp_path / "r.md"
    backtest.write_report(df, path)
    text = path.read_text()
    assert "Skipped" in text and "O3 D+2" in text
    assert "3.1" in text and "80%" in text


def test_report_warns_about_observed_weather(tmp_path):
    df = pd.DataFrame(
        {
            "pollutant": ["PM10"],
            "horizon": [1],
            "model": ["aria"],
            "mae": [3.0],
            "coverage_80": [0.8],
            "n": [10],
        }
    )
    path = tmp_path / "r.md"
    backtest.write_report(df, path)
    assert (
        "Nota: il backtest usa il meteo osservato del giorno previsto, quindi è un "
        "limite superiore rispetto alle previsioni reali." in path.read_text()
    )
