from datetime import date, timedelta

import pytest

from aria import cli


@pytest.fixture(autouse=True)
def _data(tmp_path, monkeypatch):
    monkeypatch.setenv("ARIA_DATA_DIR", str(tmp_path))


def test_run_without_dist_exits_2_with_message(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "web_dist", lambda: tmp_path / "nope")
    assert cli.main(["run"]) == 2
    assert capsys.readouterr().err.strip() == (
        "Interfaccia non compilata: esegui "
        "'npm --prefix web install && npm --prefix web run build'"
    )


def test_subcommands_dispatch(tmp_path, monkeypatch, capsys):
    from aria.model import backtest, train

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("x")
    monkeypatch.setattr(cli, "web_dist", lambda: dist)
    calls = {}

    class FakeServer:
        def __init__(self, config):
            calls["port"] = config.port
            calls["host"] = config.host

        def run(self):
            calls["ran"] = True

    class FakeUpdater:
        def __init__(self, *a, **k):
            calls["updater"] = self

        def start(self):
            calls["started"] = True

        def run_once(self):
            calls["run_once"] = True

        def status(self):
            from aria.update import Status

            return Status("done", "fine", 1.0, None, None)

        def stop(self):
            calls["stopped"] = True

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "Updater", FakeUpdater)
    monkeypatch.setattr(
        cli.webbrowser, "open", lambda url: calls.setdefault("url", url)
    )
    monkeypatch.setattr(cli, "maybe_autotrain", lambda con: False)
    monkeypatch.setattr(cli, "_open_when_ready", lambda port: None)
    with monkeypatch.context() as m:
        _sync_threads(m)
        assert cli.main(["run", "--port", "9000", "--no-browser"]) == 0
    assert calls["port"] == 9000 and calls["host"] == "127.0.0.1"
    assert calls["ran"] and calls["run_once"] and calls["stopped"]

    assert cli.main(["update"]) == 0
    assert calls["run_once"]

    monkeypatch.setattr(train, "train", lambda con, until=None, out_dir=None: "v123")
    assert cli.main(["train"]) == 0
    assert "v123" in capsys.readouterr().out

    seen = {}
    monkeypatch.setattr(
        backtest, "run", lambda con, year: seen.setdefault("year", year) or "df"
    )
    monkeypatch.setattr(
        backtest, "write_report", lambda df, path: seen.setdefault("path", path)
    )
    assert cli.main(["backtest", "--year", "2024"]) == 0
    assert seen["year"] == 2024
    assert seen["path"].name == "backtest-2024.md"
    assert "backtest-2024.md" in capsys.readouterr().out


def _sync_threads(monkeypatch):
    class SyncThread:
        def __init__(self, target=None, args=(), daemon=None):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(cli.threading, "Thread", SyncThread)


def test_run_updates_then_autotrains(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("x")
    monkeypatch.setattr(cli, "web_dist", lambda: dist)
    order = []

    class FakeServer:
        def __init__(self, config):
            pass

        def run(self):
            pass

    class FakeUpdater:
        def __init__(self, *a, **k):
            pass

        def run_once(self):
            order.append("run_once")

        def stop(self):
            pass

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "Updater", FakeUpdater)
    monkeypatch.setattr(cli, "maybe_autotrain", lambda con: order.append("autotrain"))
    _sync_threads(monkeypatch)
    assert cli.main(["run", "--no-browser"]) == 0
    assert order == ["run_once", "autotrain"]


def test_update_ctrl_c_stops_and_exits_0(monkeypatch, capsys):
    stopped = []

    class FakeUpdater:
        def __init__(self, *a, **k):
            pass

        def run_once(self):
            raise KeyboardInterrupt

        def status(self):
            raise AssertionError

        def stop(self):
            stopped.append(1)

    monkeypatch.setattr(cli, "Updater", FakeUpdater)
    assert cli.main(["update"]) == 0
    assert stopped and "Aggiornamento interrotto" in capsys.readouterr().out


def test_run_no_update_skips_updater(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("x")
    monkeypatch.setattr(cli, "web_dist", lambda: dist)
    started = []

    class FakeServer:
        def __init__(self, config):
            pass

        def run(self):
            raise KeyboardInterrupt

    class FakeUpdater:
        def __init__(self, *a, **k):
            pass

        def start(self):
            started.append(1)

        def stop(self):
            started.append("stop")

    monkeypatch.setattr(cli.uvicorn, "Server", FakeServer)
    monkeypatch.setattr(cli, "Updater", FakeUpdater)
    assert cli.main(["run", "--no-update", "--no-browser"]) == 0
    assert 1 not in started


def _seed(db, n_cells, n_ok):
    start = date(2020, 1, 1)
    for i in range(n_cells):
        db.execute(
            "INSERT INTO stations (station_id, cell_id, active) VALUES (?, ?, TRUE)",
            [f"s{i}", f"c{i}"],
        )
        rows = 180 if i < n_ok else 179
        db.executemany(
            "INSERT INTO weather_daily (cell_id, date, is_forecast) VALUES (?, ?, FALSE)",
            [(f"c{i}", start + timedelta(days=d)) for d in range(rows)],
        )


@pytest.mark.parametrize("n_ok,expected", [(79, False), (80, True)])
def test_maybe_autotrain_threshold(db, monkeypatch, n_ok, expected):
    from aria.model import predict, train

    _seed(db, 100, n_ok)
    trained = []
    monkeypatch.setattr(train, "has_model", lambda con: False)
    monkeypatch.setattr(train, "train", lambda con, **k: trained.append(1) or "v1")
    monkeypatch.setattr(predict, "predict_all", lambda con, **k: trained.append(2) or 5)
    assert cli.maybe_autotrain(db) is expected
    assert trained == ([1, 2] if expected else [])


def test_maybe_autotrain_skips_when_model_exists(db, monkeypatch):
    from aria.model import train

    monkeypatch.setattr(train, "has_model", lambda con: True)
    assert cli.maybe_autotrain(db) is False


@pytest.mark.parametrize("command", ["update", "train", "backtest"])
def test_database_in_use_exits_2_with_message(command, monkeypatch, capsys):
    import duckdb

    def locked(path=None):
        raise duckdb.IOException('IO Error: Could not set lock on file "aria.duckdb"')

    monkeypatch.setattr(cli.db, "shared", locked)
    assert cli.main([command]) == 2
    assert capsys.readouterr().err.strip() == (
        "Il database è in uso: chiudi prima l'app (aria run) e riprova"
    )
