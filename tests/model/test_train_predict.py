import json
import shutil
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_limits

from aria import db as aria_db
from aria.config import POLLUTANTS
from aria.model import predict, train

ISSUE = date(2023, 1, 1)
STATIONS = {  # station_id: (cell_id, area, type, last measured day)
    "S1": ("45.00_9.00", "urban", "traffic", ISSUE - timedelta(1)),
    "S2": ("45.25_9.25", "suburban", "background", ISSUE - timedelta(3)),
    "S3": ("44.50_11.25", "rural", "background", ISSUE - timedelta(10)),
}
SCALE = {"PM10": 1.0, "PM2.5": 0.6, "NO2": 1.4, "O3": -1.0}


def _synthetic_db(path: Path) -> None:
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


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    root = tmp_path_factory.mktemp("trained")
    path = root / "base.duckdb"
    _synthetic_db(path)
    con = aria_db.connect(path)
    with (
        pytest.MonkeyPatch.context() as mp,
        threadpool_limits(1),
    ):  # tiny data: avoid oversubscription
        mp.setattr(train, "MAX_ITER", 15)
        version = train.train(con, out_dir=root / "models")
    con.close()
    return path, root / "models", version


@pytest.fixture
def con(trained, tmp_path):
    path, _, _ = trained
    copy = tmp_path / "copy.duckdb"
    shutil.copy(path, copy)
    con = aria_db.connect(copy)
    yield con
    con.close()


def test_train_writes_models_and_meta(trained, con):
    _, models_root, version = trained
    assert len(version) == len("YYYYMMDD-HHMM") and version[8] == "-"
    meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
    assert meta["model_version"] == version
    model_dir = models_root / version
    assert Path(meta["model_dir"]) == model_dir.resolve()
    files = sorted(p.name for p in model_dir.glob("*.joblib"))
    assert len(files) == 60
    assert "PM2.5_h4_q0.9.joblib" in files and "NO2_h0_q0.1.joblib" in files
    spec = json.loads((model_dir / "features.json").read_text())
    assert spec["categories"]["area"] == ["rural", "suburban", "urban"]
    assert train.has_model(con)


def test_has_model_false_and_predict_noop_without_model(db):
    assert not train.has_model(db)
    assert predict.predict_all(db, ISSUE) == 0
    assert db.execute("SELECT count(*) FROM forecasts").fetchone()[0] == 0


def test_train_then_predict_writes_five_horizons(trained, con):
    _, _, version = trained
    written = predict.predict_all(con, ISSUE)
    out = con.execute("SELECT * FROM forecasts").df()
    assert written == len(out)
    fresh = out[out.station_id.isin(["S1", "S2"])]
    counts = fresh.groupby(["station_id", "pollutant"]).size()
    assert len(counts) == 2 * len(POLLUTANTS)
    assert (counts == 5).all()
    for _, group in fresh.groupby(["station_id", "pollutant"]):
        expected = [pd.Timestamp(ISSUE + timedelta(h)) for h in range(5)]
        assert sorted(group.target_date) == expected
    assert (out.issue_date == pd.Timestamp(ISSUE)).all()
    assert (out.q10 <= out.q50).all() and (out.q50 <= out.q90).all()
    assert (out.q10 >= 0).all()
    assert out.p_exceed.between(0.01, 0.99).all()
    assert (out.model_version == version).all()
    # learned something: PM10 median in a plausible range of the synthetic signal
    assert fresh[fresh.pollutant == "PM10"].q50.between(5, 120).all()


def test_predict_skips_stale_station(trained, con):
    predict.predict_all(con, ISSUE)
    stations = {
        r[0]
        for r in con.execute("SELECT DISTINCT station_id FROM forecasts").fetchall()
    }
    assert "S3" not in stations  # last measurement 10 days before the issue date
    assert "S2" in stations  # last measurement 3 days before: still forecast


def test_predict_skips_inactive_station_and_upserts(trained, con):
    con.execute("UPDATE stations SET active = false WHERE station_id = 'S2'")
    first = predict.predict_all(con, ISSUE)
    second = predict.predict_all(con, ISSUE)
    assert first == second == 1 * len(POLLUTANTS) * 5
    assert con.execute("SELECT count(*) FROM forecasts").fetchone()[0] == first


def test_train_until_limits_training_rows(con, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(train, "MAX_ITER", 5)
    monkeypatch.setattr(train, "MAX_ROWS", 200)
    real_fit = train.fit_models

    def spy(X, y):
        seen.append(len(X))
        return real_fit(X, y)

    monkeypatch.setattr(train, "fit_models", spy)
    full = []
    monkeypatch.setattr(train, "_training_rows", _wrap_rows(full))
    train.train(con, until=date(2022, 1, 1), out_dir=tmp_path / "m")
    assert full and all(
        (rows.target_date < pd.Timestamp("2022-01-01")).all() for rows in full
    )
    assert all((rows.issue_date >= pd.Timestamp("2021-01-01")).all() for rows in full)
    assert len(seen) == 20
    assert all(n == 200 for n in seen)  # sampled down to MAX_ROWS


def _wrap_rows(store):
    real = train._training_rows

    def wrapper(*args, **kwargs):
        rows = real(*args, **kwargs)
        store.append(rows)
        return rows

    return wrapper


def test_fit_models_tolerates_all_nan_feature(monkeypatch):
    monkeypatch.setattr(train, "MAX_ITER", 10)
    rng = np.random.default_rng(0)
    X = pd.DataFrame({"a": rng.normal(size=300), "b": np.nan})
    y = pd.Series(3 * X["a"] + rng.normal(size=300))
    models = train.fit_models(X, y)
    assert sorted(models) == [0.1, 0.5, 0.9]
    preds = [models[q].predict(X.iloc[:5]) for q in (0.1, 0.9)]
    assert (preds[0] <= preds[1]).all()


def test_training_rows_simulate_reporting_delay(con):
    rows = train._training_rows(con, "PM10", 1, None)
    assert rows["y"].notna().all()
    lags = [f"lag{k}" for k in range(1, 8)]
    missing1 = rows["lag1"].isna()
    assert 0.35 <= missing1.mean() <= 0.45
    assert 0.05 <= rows["lag2"].isna().mean() <= 0.15
    masked = rows[missing1]
    np.testing.assert_allclose(masked["mean7"], masked[lags].mean(axis=1))
    # deterministic (fixed seed)
    again = train._training_rows(con, "PM10", 1, None)
    assert again["lag1"].isna().equals(missing1)
