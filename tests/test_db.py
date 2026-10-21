from pathlib import Path

from aria import db as aria_db
from aria.db import connect, shared

TABLES = {
    "stations",
    "sampling_points",
    "measurements_daily",
    "weather_daily",
    "forecasts",
    "fetch_log",
    "quota",
    "meta",
}

ROW = "('S1', 'PM10', DATE '2024-01-01', 12.5, NULL, TRUE)"


def test_schema_is_idempotent(tmp_path: Path):
    path = tmp_path / "a.duckdb"
    connect(path).close()
    con = connect(path)
    names = {
        r[0]
        for r in con.execute(
            "SELECT table_name FROM information_schema.tables"
        ).fetchall()
    }
    assert TABLES <= names
    for _ in range(2):
        con.execute(f"INSERT OR REPLACE INTO measurements_daily VALUES {ROW}")
    assert con.execute("SELECT count(*) FROM measurements_daily").fetchone()[0] == 1
    con.close()


def test_db_fixture(db):
    assert db.execute("SELECT count(*) FROM stations").fetchone()[0] == 0


def test_shared_returns_same_connection_and_cursors_see_writes(tmp_path: Path):
    path = tmp_path / "shared.duckdb"
    try:
        con = shared(path)
        assert shared(path) is con
        con.cursor().execute(f"INSERT OR REPLACE INTO measurements_daily VALUES {ROW}")
        n = (
            con.cursor()
            .execute("SELECT count(*) FROM measurements_daily")
            .fetchone()[0]
        )
        assert n == 1
    finally:
        aria_db._shared.pop(path.resolve(), None)
        con.close()
