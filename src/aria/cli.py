"""Command line: ``aria run | update | train | backtest``."""

import argparse
import socket
import sys
import threading
import time
import webbrowser
from datetime import date
from pathlib import Path

import duckdb
import httpx
import uvicorn

from aria import config, db
from aria.api import create_app
from aria.model import backtest, predict, train
from aria.update import Updater

DEFAULT_PORT = 8765
MIN_DAYS = 180
MIN_CELL_SHARE = 0.8
NO_DIST_MESSAGE = (
    "Interfaccia non compilata: esegui "
    "'npm --prefix web install && npm --prefix web run build'"
)
DB_BUSY_MESSAGE = "Il database è in uso: chiudi prima l'app (aria run) e riprova"


class DatabaseBusy(Exception):
    """The DuckDB file is locked by another process (usually ``aria run``)."""


def _open_db(path: Path) -> duckdb.DuckDBPyConnection:
    try:
        return db.shared(path)
    except duckdb.IOException as exc:
        raise DatabaseBusy(str(exc)) from exc


def web_dist() -> Path:
    return config.repo_root() / "web" / "dist"


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=120, follow_redirects=True, headers={"User-Agent": "aria-italia/0.1"}
    )


def maybe_autotrain(con) -> bool:
    """Train and predict once if no model exists and weather history is sufficient."""
    if train.has_model(con):
        return False
    total, ready = con.execute(
        """
        WITH cells AS (
            SELECT DISTINCT cell_id FROM stations WHERE active AND cell_id IS NOT NULL
        ), counts AS (
            SELECT c.cell_id, count(w.date) AS n FROM cells c
            LEFT JOIN weather_daily w ON w.cell_id = c.cell_id AND NOT w.is_forecast
            GROUP BY c.cell_id
        )
        SELECT count(*), count(*) FILTER (WHERE n >= ?) FROM counts
        """,
        [MIN_DAYS],
    ).fetchone()
    if not total or ready < MIN_CELL_SHARE * total:
        return False
    print("Addestramento automatico del primo modello in corso...", flush=True)
    version = train.train(con)
    predict.predict_all(con)
    print(f"Addestramento completato: {version}", flush=True)
    return True


def _open_when_ready(port: int) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            time.sleep(0.2)
    else:
        return
    webbrowser.open(f"http://127.0.0.1:{port}/")


def _update_then_train(updater: Updater, path: Path) -> None:
    """Background job for ``aria run``: update first, then auto-train if due."""
    try:
        updater.run_once()
        maybe_autotrain(db.shared(path).cursor())
    except Exception as exc:  # noqa: BLE001 - keep the app alive; train can be run manually
        print(
            f"Aggiornamento o addestramento automatico fallito: {exc}",
            file=sys.stderr,
            flush=True,
        )


def _run(args: argparse.Namespace) -> int:
    dist = web_dist()
    if not (dist / "index.html").exists():
        print(NO_DIST_MESSAGE, file=sys.stderr)
        return 2
    path = config.db_path()
    db.shared(path)
    updater = Updater(path, _client, predict.predict_all)
    app = create_app(path, updater, dist, client_factory=_client)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning")
    )
    if not args.no_update:
        threading.Thread(
            target=_update_then_train, args=(updater, path), daemon=True
        ).start()
    if not args.no_browser:
        threading.Thread(
            target=_open_when_ready, args=(args.port,), daemon=True
        ).start()
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        updater.stop()
    return 0


def _update(args: argparse.Namespace) -> int:
    path = config.db_path()
    con = _open_db(path)
    updater = Updater(path, _client, predict.predict_all)
    done = threading.Event()

    def poll() -> None:
        while not done.wait(1):
            s = updater.status()
            pct = f" {s.progress * 100:.0f}%" if s.progress is not None else ""
            print(f"[{s.step}]{pct}", flush=True)

    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    try:
        updater.run_once()
    except KeyboardInterrupt:
        updater.stop()
        print("Aggiornamento interrotto")
        return 0
    finally:
        done.set()
        thread.join()
    s = updater.status()
    print(f"Stato: {s.state}" + (f" - {s.message}" if s.message else ""))
    maybe_autotrain(con.cursor())
    return 0


def _train(args: argparse.Namespace) -> int:
    print(train.train(_open_db(config.db_path()).cursor()))
    return 0


def _backtest(args: argparse.Namespace) -> int:
    year = args.year if args.year is not None else date.today().year - 1
    df = backtest.run(_open_db(config.db_path()).cursor(), year)
    out = config.data_dir() / "reports" / f"backtest-{year}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    backtest.write_report(df, out)
    print(out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aria", description="Aria Italia")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="avvia l'app locale")
    run.add_argument("--port", type=int, default=DEFAULT_PORT)
    run.add_argument("--no-browser", action="store_true")
    run.add_argument("--no-update", action="store_true")
    run.set_defaults(func=_run)
    sub.add_parser("update", help="aggiorna i dati in primo piano").set_defaults(
        func=_update
    )
    sub.add_parser("train", help="addestra i modelli").set_defaults(func=_train)
    bt = sub.add_parser("backtest", help="backtest su un anno")
    bt.add_argument("--year", type=int, default=None)
    bt.set_defaults(func=_backtest)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except DatabaseBusy:
        print(DB_BUSY_MESSAGE, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
