"""Launch-time update orchestrator: incremental fetch, resumable backfill, status."""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

import duckdb
import httpx

from aria import db
from aria.config import HISTORY_START, POLLUTANTS, WEATHER_START
from aria.sources import eea, openmeteo, stations

log = logging.getLogger(__name__)

N_STEPS = 6
STATIONS_MAX_AGE = timedelta(days=30)
E2A_WINDOW = timedelta(days=30)  # re-read window for late E2a publications
WEATHER_LAG_DAYS = 7  # archive data lag: newer days would come back all-NULL
WEATHER_COVERAGE = 0.9
QUOTA_MESSAGE = "Quota meteo giornaliera esaurita, riprendo al prossimo avvio"


@dataclass
class Status:
    state: Literal["idle", "updating", "done", "error"]
    step: str
    progress: float | None
    message: str | None
    last_update: datetime | None


def _cell_coords(cell_id: str) -> tuple[str, float, float]:
    lat, lon = cell_id.split("_")
    return cell_id, float(lat), float(lon)


class Updater:
    """Runs the six update steps; ``start`` does it in a daemon thread."""

    def __init__(
        self,
        db_path: Path,
        client_factory: Callable[[], httpx.Client],
        predict: Callable[[duckdb.DuckDBPyConnection], int],
    ):
        self.db_path = db_path
        self.client_factory = client_factory
        self.predict = predict
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._errors: list[str] = []
        self._quota_hit = False
        self._idx = 0
        self._ran = 0
        row = (
            db.shared(db_path)
            .cursor()
            .execute("SELECT value FROM meta WHERE key = 'last_update'")
            .fetchone()
        )
        last = datetime.fromisoformat(row[0]) if row else None
        self._status = Status("idle", "", None, None, last)

    # -- public API -------------------------------------------------------

    def status(self) -> Status:
        with self._lock:
            return replace(self._status)

    def stop(self) -> None:
        """Ask a running update to stop at the next year/pollutant boundary."""
        self._stop.set()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self.run_once, daemon=True)
            self._thread.start()

    def run_once(self) -> None:
        self._stop.clear()
        self._errors = []
        self._quota_hit = False
        self._ran = 0  # steps that actually ran to completion
        self._set(state="updating", step="Avvio", progress=0.0, message=None)
        con = None
        client = None
        try:
            con = db.shared(self.db_path).cursor()
            client = self.client_factory()
            steps = [
                ("Aggiorno anagrafica stazioni", self._stations),
                ("Scarico misure EEA", self._eea),
                ("Scarico meteo", self._weather_recent),
                ("Scarico storico meteo", self._weather_history),
                ("Calcolo previsioni", self._predict),
            ]
            for idx, (label, fn) in enumerate(steps):
                if self._stop.is_set():
                    break
                self._set(step=label, progress=idx / N_STEPS)
                self._idx = idx
                try:
                    if fn(con, client) is not False:
                        self._ran += 1
                except httpx.HTTPError as exc:
                    self._errors.append(self._network_message(label, exc))
                except Exception as exc:  # later steps are independent: keep going
                    log.exception("Update step failed: %s", label)
                    self._errors.append(f"Errore in {label}: {exc}")
        except KeyboardInterrupt:  # Ctrl-C in ``aria update``: an interrupted run
            self._stop.set()
            raise
        except Exception as exc:  # noqa: BLE001 - never leave the status stuck on "updating"
            self._errors.append(f"Aggiornamento non riuscito: {exc}")
        finally:
            try:
                self._finish(con)
            finally:
                if client is not None:
                    client.close()
                if con is not None:
                    con.close()

    # -- status helpers ---------------------------------------------------

    def _set(self, **fields) -> None:
        with self._lock:
            self._status = replace(self._status, **fields)

    @staticmethod
    def _network_message(label: str, exc: Exception) -> str:
        source = {
            "Aggiorno anagrafica stazioni": "Metadati stazioni non raggiungibili",
            "Scarico misure EEA": "EEA non raggiungibile",
        }.get(label, "Open-Meteo non raggiungibile")
        return f"{source} ({exc.__class__.__name__})"

    def _finish(self, con: duckdb.DuckDBPyConnection | None) -> None:
        errors = self._errors
        stopped = self._stop.is_set()
        fields: dict = {}
        if not stopped and con is not None and self._ran > 0:
            now = datetime.now()
            try:
                con.execute(
                    "INSERT OR REPLACE INTO meta VALUES ('last_update', ?)",
                    [now.isoformat()],
                )
                fields["last_update"] = now
            except Exception as exc:  # noqa: BLE001
                errors.append(f"Aggiornamento non riuscito: {exc}")
        if errors:
            message = errors[0]
            if len(errors) > 1:
                message += f" (+{len(errors) - 1} altri errori)"
            self._set(
                state="error",
                step="Terminato con errori",
                progress=1.0,
                message=message,
                **fields,
            )
        elif stopped:
            self._set(
                state="idle", step="", progress=None, message="Aggiornamento interrotto"
            )
        else:
            self._set(
                state="done",
                step="Aggiornato",
                progress=1.0,
                message=QUOTA_MESSAGE if self._quota_hit else None,
                **fields,
            )

    # -- steps ------------------------------------------------------------

    def _meta(self, con: duckdb.DuckDBPyConnection, key: str) -> str | None:
        row = con.execute("SELECT value FROM meta WHERE key = ?", [key]).fetchone()
        return row[0] if row else None

    def _set_meta(self, con: duckdb.DuckDBPyConnection, key: str, value: str) -> None:
        con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", [key, value])

    def _stations(self, con: duckdb.DuckDBPyConnection, client: httpx.Client) -> None:
        stamp = self._meta(con, "stations_refreshed_at")
        empty = con.execute("SELECT count(*) FROM stations").fetchone()[0] == 0
        stale = (
            stamp is None
            or datetime.now() - datetime.fromisoformat(stamp) > STATIONS_MAX_AGE
        )
        if not (empty or stale):
            return False
        stations.refresh_stations(con, client)
        self._set_meta(con, "stations_refreshed_at", datetime.now().isoformat())
        return True

    def _sync(
        self,
        con: duckdb.DuckDBPyConnection,
        client: httpx.Client,
        pollutant: str,
        dataset: int,
        start: datetime,
        end: datetime,
        errors: list[str],
    ) -> None:
        def on_progress(done: int, total: int) -> None:
            if total:
                self._set(progress=(self._idx + done / total) / N_STEPS)

        def on_error(url: str, exc: Exception) -> None:
            errors.append(url)

        eea.sync(
            con, client, pollutant, dataset, start, end,
            on_progress=on_progress, on_error=on_error,
        )  # fmt: skip

    def _eea(self, con: duckdb.DuckDBPyConnection, client: httpx.Client) -> None:
        now = datetime.now()
        file_errors: list[str] = []
        try:
            for pollutant in POLLUTANTS:
                if self._stop.is_set():
                    return
                last = con.execute(
                    "SELECT max(date) FROM measurements_daily WHERE pollutant = ?",
                    [pollutant],
                ).fetchone()[0]
                if last is None:  # E1a ends on Dec 31 of last year: no gap
                    start = min(
                        datetime(now.year, 1, 1),
                        datetime.combine(
                            now.date() - timedelta(days=120), datetime.min.time()
                        ),
                    )
                else:  # fixed window: late-publishing stations keep their backlog
                    first = min(now.date() - E2A_WINDOW, last - timedelta(days=3))
                    start = datetime.combine(first, datetime.min.time())
                self._sync(con, client, pollutant, 1, start, now, file_errors)
            if self._meta(con, "eea_backfill_done") != "1":
                self._eea_backfill(con, client, file_errors)
        finally:
            if file_errors:
                self._errors.append(
                    f"Alcuni file EEA non scaricati ({len(file_errors)}): "
                    "riprovo al prossimo avvio"
                )

    def _eea_backfill(
        self,
        con: duckdb.DuckDBPyConnection,
        client: httpx.Client,
        file_errors: list[str],
    ) -> None:
        """Verified E1a history, one sync per pollutant over the full range.

        An E1a file holds a sampling point's whole history and the URL listing
        is the same for every year, so per-year syncs would download each file
        once per year. Resumable per pollutant.
        """
        done = {
            k
            for (k,) in con.execute(
                "SELECT key FROM fetch_log WHERE source = 'backfill'"
            ).fetchall()
        }
        last = openmeteo.today().year - 1
        start = datetime(HISTORY_START.year, 1, 1)
        end = datetime(last, 12, 31, 23, 59, 59)
        for pollutant in POLLUTANTS:
            key = f"e1a:{pollutant}"
            if key in done:
                continue
            if self._stop.is_set():
                return
            before = len(file_errors)
            self._sync(con, client, pollutant, 2, start, end, file_errors)
            if len(file_errors) == before:  # failed files are retried next launch
                con.execute(
                    "INSERT OR REPLACE INTO fetch_log VALUES ('backfill', ?, NULL, ?)",
                    [key, datetime.now()],
                )
                done.add(key)
        if all(f"e1a:{p}" in done for p in POLLUTANTS):
            self._set_meta(con, "eea_backfill_done", "1")

    def _cells(self, con: duckdb.DuckDBPyConnection) -> list[tuple[str, float, float]]:
        rows = con.execute(
            "SELECT DISTINCT cell_id FROM stations "
            "WHERE active AND cell_id IS NOT NULL ORDER BY cell_id"
        ).fetchall()
        return [_cell_coords(c) for (c,) in rows]

    def _weather_recent(
        self, con: duckdb.DuckDBPyConnection, client: httpx.Client
    ) -> None:
        cells = self._cells(con)
        if not cells:
            return False
        try:
            openmeteo.fetch_recent_and_forecast(
                con, client, openmeteo.Budget(con), cells
            )
        except openmeteo.QuotaExceeded:
            self._quota_hit = True

    def _weather_history(
        self, con: duckdb.DuckDBPyConnection, client: httpx.Client
    ) -> bool:
        """Backfill missing years, newest first; False when nothing was fetched."""
        cells = self._cells(con)
        if not cells or self._quota_hit:
            return False
        budget = openmeteo.Budget(con)
        limit = openmeteo.today() - timedelta(days=WEATHER_LAG_DAYS)
        fetched = False
        for year in range(openmeteo.today().year, WEATHER_START.year - 1, -1):
            if self._stop.is_set():
                break
            first = date(year, 1, 1)
            end = min(date(year, 12, 31), limit)
            if end < first:
                continue
            span = (end - first).days + 1
            have = dict(
                con.execute(
                    "SELECT cell_id, count(*) FROM weather_daily "
                    "WHERE NOT is_forecast AND date BETWEEN ? AND ? GROUP BY cell_id",
                    [first, end],
                ).fetchall()
            )
            missing = [c for c in cells if have.get(c[0], 0) < WEATHER_COVERAGE * span]
            if not missing:
                continue
            try:
                openmeteo.fetch_history(con, client, budget, missing, first, end)
            except openmeteo.QuotaExceeded:
                self._quota_hit = True
                break
            fetched = True
        return fetched

    def _predict(self, con: duckdb.DuckDBPyConnection, client: httpx.Client) -> None:
        if self._meta(con, "model_version") is None:
            return False
        self.predict(con)
        return False  # local computation: does not make last_update fresh
