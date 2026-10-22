import io
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd
import pytest
import respx

from aria import db
from aria.config import HISTORY_START, WEATHER_START
from aria.sources import eea, openmeteo
from aria.update import Updater

REAL_SYNC = eea.sync


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    """Updater with every source stubbed; ``calls`` records what was requested."""
    con = db.shared(tmp_path / "t.duckdb")
    calls: dict[str, list] = {"sync": [], "history": [], "recent": [], "predict": []}
    monkeypatch.setattr("aria.update.stations.refresh_stations", lambda con, client: 0)
    monkeypatch.setattr(
        "aria.update.eea.sync",
        lambda con, client, pol, ds, start, end, **kw: (
            calls["sync"].append((pol, ds, start.year)) or 0
        ),
    )
    monkeypatch.setattr(
        "aria.update.openmeteo.fetch_recent_and_forecast",
        lambda *a, **kw: calls["recent"].append(a[3]) or 0,
    )
    monkeypatch.setattr(
        "aria.update.openmeteo.fetch_history",
        lambda con, client, budget, cells, s, e, **kw: (
            calls["history"].append((s.year, [c[0] for c in cells])) or 0
        ),
    )
    updater = Updater(
        tmp_path / "t.duckdb",
        lambda: httpx.Client(),
        lambda c: calls["predict"].append(1) or 0,
    )
    return updater, con, calls


def test_second_start_while_running_is_noop(env, monkeypatch):
    updater, _, _ = env
    gate, entered = threading.Event(), threading.Event()

    def slow_refresh(con, client):
        entered.set()
        gate.wait(5)
        return 0

    monkeypatch.setattr("aria.update.stations.refresh_stations", slow_refresh)
    updater.start()
    assert entered.wait(5)
    thread = updater._thread
    updater.start()
    assert updater._thread is thread
    assert updater.status().state == "updating"
    gate.set()
    thread.join(5)
    assert updater.status().state == "done"
    assert updater.status().last_update is not None


def test_offline_sets_error_and_keeps_db_readable(env, monkeypatch):
    updater, con, _ = env
    con.execute(
        "INSERT INTO measurements_daily VALUES ('S1','PM10','2026-01-01',10,NULL,TRUE)"
    )

    def boom(*a, **kw):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr("aria.update.stations.refresh_stations", boom)
    monkeypatch.setattr("aria.update.eea.sync", boom)
    con.execute(
        "INSERT INTO stations VALUES ('S1','n',45,9,'c','c','MI','L','u','t','45.00_9.00',TRUE)"
    )
    monkeypatch.setattr("aria.update.openmeteo.fetch_recent_and_forecast", boom)
    monkeypatch.setattr("aria.update.openmeteo.fetch_history", boom)
    updater.run_once()
    st = updater.status()
    assert st.state == "error"
    assert "non raggiungibil" in st.message
    assert "altri errori" in st.message
    assert con.execute("SELECT count(*) FROM measurements_daily").fetchone()[0] == 1


def test_per_file_errors_make_error_state_and_year_not_logged(env, monkeypatch):
    updater, con, _ = env

    def sync(con, client, pol, ds, start, end, on_error=None, **kw):
        on_error("http://x/f.parquet", RuntimeError("bad"))
        return 0

    monkeypatch.setattr("aria.update.eea.sync", sync)
    updater.run_once()
    assert updater.status().state == "error"
    assert "Alcuni file EEA non scaricati" in updater.status().message
    assert (
        con.execute(
            "SELECT count(*) FROM fetch_log WHERE source='backfill'"
        ).fetchone()[0]
        == 0
    )


def test_backfill_one_full_range_sync_per_pollutant_and_resumes(env, monkeypatch):
    """E1a files hold a sampling point's whole history: one sync per pollutant
    over HISTORY_START..Dec 31 of last year, resumable per pollutant."""
    updater, con, calls = env
    last = openmeteo.today().year - 1
    ranges = []

    def sync(con, client, pol, ds, start, end, **kw):
        calls["sync"].append((pol, ds, start.year))
        if ds == 2:
            ranges.append((start, end))
            if pol == "PM2.5":
                updater.stop()  # simulate Ctrl-C right after the second pollutant
        return 0

    monkeypatch.setattr("aria.update.eea.sync", sync)
    updater.run_once()
    assert updater.status().state == "idle"
    first = [c[0] for c in calls["sync"] if c[1] == 2]
    assert first == ["PM10", "PM2.5"]
    assert set(ranges) == {
        (datetime(HISTORY_START.year, 1, 1), datetime(last, 12, 31, 23, 59, 59))
    }
    assert (
        con.execute(
            "SELECT count(*) FROM fetch_log WHERE source='backfill'"
        ).fetchone()[0]
        == 2
    )

    calls["sync"].clear()
    monkeypatch.setattr(
        "aria.update.eea.sync",
        lambda con, client, pol, ds, start, end, **kw: (
            calls["sync"].append((pol, ds, start.year)) or 0
        ),
    )
    updater.run_once()
    second = [c[0] for c in calls["sync"] if c[1] == 2]
    assert second == ["NO2", "O3"]
    assert con.execute(
        "SELECT value FROM meta WHERE key='eea_backfill_done'"
    ).fetchone() == ("1",)
    assert updater.status().state == "done"


def test_quota_exceeded_is_not_error(env, monkeypatch):
    updater, con, calls = env
    con.execute(
        "INSERT INTO stations VALUES ('S1','n',45,9,'c','c','MI','L','u','t','45.50_9.25',TRUE)"
    )

    def quota(*a, **kw):
        raise openmeteo.QuotaExceeded("limit")

    monkeypatch.setattr("aria.update.openmeteo.fetch_history", quota)
    updater.run_once()
    st = updater.status()
    assert st.state == "done"
    assert st.message == "Quota meteo giornaliera esaurita, riprendo al prossimo avvio"
    assert calls["recent"][0] == [("45.50_9.25", 45.5, 9.25)]


def test_weather_history_fetches_only_incomplete_cells(env):
    updater, con, calls = env
    con.execute(
        "INSERT INTO stations VALUES ('S1','n',45,9,'c','c','MI','L','u','t','45.50_9.25',TRUE),"
        "('S2','n',44,9,'c','c','GE','L','u','t','44.00_9.00',TRUE)"
    )
    # cell S1 fully covered for 2021, S2 empty
    con.execute(
        "INSERT INTO weather_daily SELECT '45.50_9.25', d::DATE, 0,0,0,0,0,0,0, FALSE "
        "FROM range(DATE '2021-01-01', DATE '2022-01-01', INTERVAL 1 DAY) t(d)"
    )
    updater.run_once()
    by_year = dict(calls["history"])
    assert by_year[2021] == ["44.00_9.00"]
    assert by_year[openmeteo.today().year] == ["44.00_9.00", "45.50_9.25"]
    assert [y for y, _ in calls["history"]] == sorted(
        by_year, reverse=True
    )  # newest first


def test_predict_called_only_when_model_exists(env):
    updater, con, calls = env
    updater.run_once()
    assert calls["predict"] == []
    con.execute("INSERT INTO meta VALUES ('model_version', 'v1')")
    updater.run_once()
    assert calls["predict"] == [1]


def test_last_update_loaded_from_meta(tmp_path):
    con = db.shared(tmp_path / "m.duckdb")
    con.execute("INSERT INTO meta VALUES ('last_update', '2026-10-20T08:00:00')")
    up = Updater(tmp_path / "m.duckdb", httpx.Client, lambda c: 0)
    assert up.status().last_update == datetime(2026, 10, 20, 8, 0)


def test_partial_file_errors_still_refresh_last_update(env, monkeypatch):
    updater, con, _ = env

    def sync(con, client, pol, ds, start, end, on_error=None, **kw):
        on_error("http://x/f.parquet", RuntimeError("bad"))
        return 0

    monkeypatch.setattr("aria.update.eea.sync", sync)
    updater.run_once()
    st = updater.status()
    assert st.state == "error"
    assert st.last_update is not None
    row = con.execute("SELECT value FROM meta WHERE key='last_update'").fetchone()
    assert row is not None


def test_stopped_run_keeps_last_update(env, monkeypatch):
    updater, con, _ = env
    con.execute("INSERT INTO meta VALUES ('last_update', '2026-10-20T08:00:00')")
    updater._status.last_update = datetime(2026, 10, 20, 8, 0)

    def sync(con, client, pol, ds, start, end, **kw):
        updater.stop()
        return 0

    monkeypatch.setattr("aria.update.eea.sync", sync)
    updater.run_once()
    assert updater.status().last_update == datetime(2026, 10, 20, 8, 0)
    row = con.execute("SELECT value FROM meta WHERE key='last_update'").fetchone()
    assert row == ("2026-10-20T08:00:00",)


def test_client_factory_failure_ends_in_error(env):
    updater, _, _ = env

    def bad():
        raise RuntimeError("no client")

    updater.client_factory = bad
    updater.run_once()
    st = updater.status()
    assert st.state == "error"
    assert "no client" in st.message


def test_fully_offline_run_does_not_refresh_last_update(env, monkeypatch):
    updater, con, _ = env
    con.execute("INSERT INTO meta VALUES ('last_update', '2026-10-20T08:00:00')")
    con.execute(
        "INSERT INTO stations VALUES ('S1','n',45,9,'c','c','MI','L','u','t','45.00_9.00',TRUE)"
    )
    updater._status.last_update = datetime(2026, 10, 20, 8, 0)

    def boom(*a, **kw):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr("aria.update.stations.refresh_stations", boom)
    monkeypatch.setattr("aria.update.eea.sync", boom)
    monkeypatch.setattr("aria.update.openmeteo.fetch_recent_and_forecast", boom)
    monkeypatch.setattr("aria.update.openmeteo.fetch_history", boom)
    updater.run_once()
    st = updater.status()
    assert st.state == "error"
    assert st.last_update == datetime(2026, 10, 20, 8, 0)
    row = con.execute("SELECT value FROM meta WHERE key='last_update'").fetchone()
    assert row == ("2026-10-20T08:00:00",)


def test_offline_with_model_does_not_refresh_last_update(env, monkeypatch):
    updater, con, calls = env
    con.execute("INSERT INTO meta VALUES ('last_update', '2026-10-20T08:00:00')")
    con.execute("INSERT INTO meta VALUES ('model_version', 'v1')")
    con.execute(
        "INSERT INTO stations VALUES ('S1','n',45,9,'c','c','MI','L','u','t','45.00_9.00',TRUE)"
    )

    def boom(*a, **kw):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr("aria.update.stations.refresh_stations", boom)
    monkeypatch.setattr("aria.update.eea.sync", boom)
    monkeypatch.setattr("aria.update.openmeteo.fetch_recent_and_forecast", boom)
    monkeypatch.setattr("aria.update.openmeteo.fetch_history", boom)
    updater.run_once()
    st = updater.status()
    assert calls["predict"] == [1]
    assert st.state == "error"
    row = con.execute("SELECT value FROM meta WHERE key='last_update'").fetchone()
    assert row == ("2026-10-20T08:00:00",)


def test_keyboard_interrupt_is_a_stop_not_a_fresh_update(env, monkeypatch):
    updater, con, _ = env

    def interrupted(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr("aria.update.eea.sync", interrupted)
    with pytest.raises(KeyboardInterrupt):
        updater.run_once()
    st = updater.status()
    assert st.state == "idle"
    assert st.message == "Aggiornamento interrotto"
    assert st.last_update is None
    assert (
        con.execute("SELECT count(*) FROM meta WHERE key='last_update'").fetchone()[0]
        == 0
    )


def test_first_e2a_sync_covers_the_current_year(env, monkeypatch):
    """E1a history ends on Dec 31 of last year; E2a files hold the current year,
    so the first E2a sync must start on Jan 1 (or 120 days back, if earlier)."""
    updater, con, _ = env
    starts = {}

    def sync(con, client, pol, ds, start, end, **kw):
        if ds == 1:
            starts[pol] = start
        return 0

    monkeypatch.setattr("aria.update.eea.sync", sync)
    con.execute(
        "INSERT INTO measurements_daily VALUES ('S1','O3','2026-10-10',10,0,FALSE)"
    )
    updater.run_once()
    now = datetime.now()
    expected = min(
        datetime(now.year, 1, 1),
        datetime.combine(now.date() - timedelta(days=120), datetime.min.time()),
    )
    assert starts["PM10"] == starts["NO2"] == expected
    window = datetime.combine(now.date() - timedelta(days=30), datetime.min.time())
    assert starts["O3"] == min(window, datetime(2026, 10, 7))


def test_unexpected_step_error_does_not_skip_later_steps(env, monkeypatch, caplog):
    updater, con, calls = env
    con.execute(
        "INSERT INTO stations VALUES ('S1','n',45,9,'c','c','MI','L','u','t','45.00_9.00',TRUE)"
    )

    def broken(*a, **kw):
        raise ValueError("bad column")

    monkeypatch.setattr("aria.update.eea.sync", broken)
    with caplog.at_level("ERROR", logger="aria.update"):
        updater.run_once()
    st = updater.status()
    assert st.state == "error"
    assert st.message == "Errore in Scarico misure EEA: bad column"
    assert calls["recent"] and calls["history"]  # later weather steps still ran
    assert any(r.exc_info for r in caplog.records)


def test_offline_with_complete_weather_history_does_not_refresh_last_update(
    env, monkeypatch
):
    """A skipped weather-history step (nothing missing) must not count as fresh."""
    updater, con, calls = env
    con.execute("INSERT INTO meta VALUES ('last_update', '2026-10-20T08:00:00')")
    con.execute(
        "INSERT INTO stations VALUES ('S1','n',45,9,'c','c','MI','L','u','t','45.00_9.00',TRUE)"
    )
    con.execute(
        "INSERT INTO weather_daily SELECT '45.00_9.00', d::DATE, 0,0,0,0,0,0,0, FALSE "
        "FROM range(?::DATE, ?::DATE, INTERVAL 1 DAY) t(d)",
        [WEATHER_START, openmeteo.today() + timedelta(days=1)],
    )
    updater._status.last_update = datetime(2026, 10, 20, 8, 0)

    def boom(*a, **kw):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr("aria.update.stations.refresh_stations", boom)
    monkeypatch.setattr("aria.update.eea.sync", boom)
    monkeypatch.setattr("aria.update.openmeteo.fetch_recent_and_forecast", boom)
    updater.run_once()
    st = updater.status()
    assert calls["history"] == []  # nothing missing: the step was skipped
    assert st.state == "error"
    assert st.last_update == datetime(2026, 10, 20, 8, 0)
    row = con.execute("SELECT value FROM meta WHERE key='last_update'").fetchone()
    assert row == ("2026-10-20T08:00:00",)


def _hourly_parquet(sp: str, first: date, days: int) -> bytes:
    starts = pd.date_range(pd.Timestamp(first), periods=24 * days, freq="h")
    df = pd.DataFrame(
        {
            "Samplingpoint": sp,
            "Pollutant": 5,
            "Start": starts,
            "End": starts + pd.Timedelta(hours=1),
            "Value": pd.Series(["30.0"] * len(starts), dtype=object),
            "Unit": "ug.m-3",
            "AggType": "hour",
            "Validity": 1,
            "Verification": 3,
        }
    )
    buf = io.BytesIO()
    df.to_parquet(buf)
    return buf.getvalue()


def test_late_station_gets_rows_older_than_the_newest_station(
    env, monkeypatch, tmp_path
):
    """The E2a window is the last 30 days for everyone, not max(date) - 3 over all
    stations: a station publishing 10 days late must not lose its backlog."""
    updater, con, _ = env
    monkeypatch.setenv("ARIA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("aria.update.eea.sync", REAL_SYNC)
    sp = "IT/SPO.IT0002A_5_BETA_2000-01-01_00:00:00"
    today = datetime.now().date()
    con.execute("INSERT INTO sampling_points VALUES (?, 'LATE', 'PM10')", [sp])
    con.execute("INSERT INTO meta VALUES ('eea_backfill_done', '1')")
    con.execute(
        "INSERT INTO meta VALUES ('stations_refreshed_at', ?)",
        [datetime.now().isoformat()],
    )
    con.execute(
        "INSERT INTO stations VALUES ('LATE','n',45,9,'c','c','MI','L','u','t',NULL,TRUE)"
    )
    con.execute(
        "INSERT INTO measurements_daily VALUES ('FAST','PM10',?,10,0,FALSE),"
        "('LATE','PM10',?,10,0,FALSE)",
        [today - timedelta(days=1), today - timedelta(days=10)],
    )
    url = "https://files.example/IT/late.parquet"
    data = _hourly_parquet(sp, today - timedelta(days=9), 9)

    def listing(request: httpx.Request) -> httpx.Response:
        body = request.content.replace(b" ", b"")
        urls = [url] if b'"pollutants":["PM10"]' in body else []
        return httpx.Response(200, text="\n".join(["ParquetFileUrl", *urls]))

    with respx.mock:
        respx.post(eea.URLS_ENDPOINT).mock(side_effect=listing)
        respx.get(url).mock(return_value=httpx.Response(200, content=data))
        updater.run_once()
    got = [
        d
        for (d,) in con.execute(
            "SELECT date FROM measurements_daily WHERE station_id = 'LATE' "
            "AND date > ? ORDER BY date",
            [today - timedelta(days=10)],
        ).fetchall()
    ]
    assert got == [today - timedelta(days=k) for k in range(9, 0, -1)]
