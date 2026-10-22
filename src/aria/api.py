"""FastAPI JSON API: status, limits, map, search and station card."""

from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

import duckdb
import httpx
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles

from aria import db, insights
from aria.limits import LIMITS, level
from aria.model.predict import RECENT_DAYS
from aria.sources import openmeteo
from aria.sources.openmeteo import QuotaExceeded
from aria.sources.stations import comune_key
from aria.update import Updater

Pollutant = Literal["PM10", "PM2.5", "NO2", "O3"]
SEARCH_LIMIT = 10
OBSERVED_DAYS = 7
CAMS_ERROR = "Copernicus non raggiungibile"


def _iso(d) -> str | None:
    return d.isoformat() if d is not None else None


def _level(value: float | None, pollutant: str) -> str | None:
    return None if value is None else level(value, LIMITS[pollutant].value)


def _ranking(
    cur: duckdb.DuckDBPyConnection, pollutant: str, today: date
) -> tuple[set[str], dict[str, float]]:
    """Stations measuring ``pollutant`` and their D+1 median (latest issue <= today)."""
    measuring = {
        sid
        for (sid,) in cur.execute(
            "SELECT DISTINCT station_id FROM sampling_points WHERE pollutant = ?",
            [pollutant],
        ).fetchall()
    }
    tomorrow = dict(
        cur.execute(
            """
            WITH latest AS (
                SELECT station_id, MAX(issue_date) AS issue FROM forecasts
                WHERE pollutant = ? AND issue_date <= ? GROUP BY station_id
            )
            SELECT f.station_id, f.q50 FROM forecasts f JOIN latest l
                ON f.station_id = l.station_id AND f.issue_date = l.issue
            WHERE f.pollutant = ? AND f.target_date = ? AND f.q50 IS NOT NULL
            """,
            [pollutant, today, pollutant, today + timedelta(days=1)],
        ).fetchall()
    )
    return measuring, tomorrow


def _search(
    cur: duckdb.DuckDBPyConnection,
    q: str,
    pollutant: str | None = None,
    today: date | None = None,
) -> list[dict]:
    """Comune/province hits; with ``pollutant``, stations measuring it come first."""
    key = comune_key(q) or ""
    if not key:
        return []
    rows = cur.execute(
        "SELECT station_id, name, comune, comune_key, provincia, lat, lon "
        "FROM stations WHERE active ORDER BY name"
    ).fetchall()
    measuring, tomorrow = (
        _ranking(cur, pollutant, today) if pollutant and today else (None, {})
    )

    def rank(m: tuple) -> tuple[bool, float]:
        # not measuring last, then highest D+1 median; sorted() keeps name order on ties
        return m[0] not in measuring, -tomorrow.get(m[0], float("-inf"))

    def group(members: list[tuple], kind: str, label: str) -> dict:
        ordered = members if measuring is None else sorted(members, key=rank)
        return {
            "kind": kind,
            "label": label,
            "lat": sum(m[5] for m in members) / len(members),
            "lon": sum(m[6] for m in members) / len(members),
            "station_ids": [m[0] for m in ordered],
        }

    comuni: dict[tuple[str, str | None], list[tuple]] = {}
    provinces: dict[str, list[tuple]] = {}
    for r in rows:
        if r[3]:
            comuni.setdefault((r[3], r[4]), []).append(r)
        if r[4]:
            provinces.setdefault(r[4], []).append(r)

    def comune_hit(k: tuple[str, str | None], members: list[tuple]) -> dict:
        label = members[0][2] + (f" ({k[1]})" if k[1] else "")
        return group(members, "comune", label)

    prefix = [
        comune_hit(k, m) for k, m in sorted(comuni.items()) if k[0].startswith(key)
    ]
    substr = [
        comune_hit(k, m)
        for k, m in sorted(comuni.items())
        if key in k[0] and not k[0].startswith(key)
    ]
    prov = [
        group(m, "provincia", f"Provincia {code}")
        for code, m in provinces.items()
        if code.lower() == key
    ]
    exact_province = len(key) == 2 and bool(prov)
    hits = prov + prefix + substr if exact_province else prefix + substr + prov
    if measuring is not None:  # groups without a station measuring it go last
        hits.sort(key=lambda h: not any(s in measuring for s in h["station_ids"]))
    return hits[:SEARCH_LIMIT]


def create_app(
    db_path: Path,
    updater: Updater | None = None,
    static_dir: Path | None = None,
    *,
    today: Callable[[], date] | None = None,
    client_factory: Callable[[], httpx.Client] | None = None,
) -> FastAPI:
    app = FastAPI(title="Aria Italia")
    today_fn = today or openmeteo.today
    make_client = client_factory or (lambda: httpx.Client(timeout=30))

    def cursor() -> Iterator[duckdb.DuckDBPyConnection]:
        cur = db.shared(db_path).cursor()
        try:
            yield cur
        finally:
            cur.close()

    Cur = Annotated[duckdb.DuckDBPyConnection, Depends(cursor)]

    def station_row(cur, station_id: str) -> tuple:
        row = cur.execute(
            "SELECT station_id, name, comune, provincia, lat, lon, area, type "
            "FROM stations WHERE station_id = ?",
            [station_id],
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Stazione sconosciuta")
        return row

    @app.get("/api/status")
    def status(cur: Cur) -> dict:
        today = today_fn().isoformat()  # the UI labels days with the server's date
        if updater is not None:
            return {**asdict(updater.status()), "today": today}
        row = cur.execute("SELECT value FROM meta WHERE key = 'last_update'").fetchone()
        return {
            "state": "idle",
            "step": "",
            "progress": None,
            "message": None,
            "last_update": row[0] if row else None,
            "today": today,
        }

    @app.get("/api/limits")
    def limits() -> dict:
        return {
            p: {
                "value": lim.value,
                "unit": lim.unit,
                "label": lim.label,
                "statistic": lim.statistic,
                "yearly_allowance": lim.yearly_allowance,
                "allowance_unit": lim.allowance_unit,
            }
            for p, lim in LIMITS.items()
        }

    @app.get("/api/map")
    def station_map(
        cur: Cur, pollutant: Pollutant, day: Annotated[int, Query(ge=-1, le=4)] = 0
    ) -> list[dict]:
        t = today_fn()
        rows = cur.execute(
            """
            WITH last_meas AS (
                SELECT station_id, MAX(date) AS last FROM measurements_daily
                WHERE pollutant = ? AND value IS NOT NULL GROUP BY station_id
            ), latest AS (
                SELECT station_id, MAX(issue_date) AS issue FROM forecasts
                WHERE pollutant = ? AND issue_date <= ? GROUP BY station_id
            )
            SELECT s.station_id, s.name, s.comune, s.provincia, s.lat, s.lon,
                CASE WHEN lm.last IS NULL OR lm.last < ? THEN 'stale'
                     WHEN NOT EXISTS (SELECT 1 FROM meta WHERE key = 'model_version')
                          THEN 'no_model'
                     ELSE 'ok' END AS state,
                f.q50, y.value
            FROM stations s
            LEFT JOIN last_meas lm USING (station_id)
            LEFT JOIN latest l USING (station_id)
            LEFT JOIN measurements_daily y ON y.station_id = s.station_id
                AND y.pollutant = ? AND y.date = ?
            LEFT JOIN forecasts f ON f.station_id = s.station_id
                AND f.pollutant = ? AND f.issue_date = l.issue
                AND f.target_date = ?
            WHERE s.active AND EXISTS (
                SELECT 1 FROM sampling_points sp
                WHERE sp.station_id = s.station_id AND sp.pollutant = ?
            ) ORDER BY s.station_id
            """,
            [
                pollutant,
                pollutant,
                t,
                t - timedelta(days=RECENT_DAYS),
                pollutant,
                t - timedelta(days=1),
                pollutant,
                t + timedelta(days=day),
                pollutant,
            ],
        ).fetchall()
        out = []
        for sid, name, comune, prov, lat, lon, state, q50, measured in rows:
            if day == -1:  # yesterday: what the station actually measured
                value = measured
                state = "ok" if value is not None else state
            else:
                value = q50 if state == "ok" else None
            out.append(
                {
                    "station_id": sid,
                    "name": name,
                    "comune": comune,
                    "provincia": prov,
                    "lat": lat,
                    "lon": lon,
                    "value": value,
                    "level": _level(value, pollutant),
                    "state": state,
                }
            )
        return out

    @app.get("/api/search")
    def search(cur: Cur, q: str = "", pollutant: Pollutant | None = None) -> list[dict]:
        return _search(cur, q, pollutant, today_fn())

    @app.get("/api/station/{station_id}")
    def station_card(cur: Cur, station_id: str, pollutant: Pollutant) -> dict:
        sid, name, comune, prov, lat, lon, area, typ = station_row(cur, station_id)
        t = today_fn()
        siblings = cur.execute(
            "SELECT station_id, name FROM stations s WHERE active AND station_id <> ? "
            "AND comune IS NOT NULL AND comune = ? AND EXISTS (SELECT 1 FROM "
            "sampling_points sp WHERE sp.station_id = s.station_id AND sp.pollutant = ?) "
            "ORDER BY name",
            [sid, comune, pollutant],
        ).fetchall()
        state = insights.station_state(cur, sid, pollutant, t)
        lim = LIMITS[pollutant]
        fc = insights.latest_forecasts(cur, sid, pollutant, t) if state == "ok" else []
        days = [
            {
                "date": r["target_date"],
                "q10": r["q10"],
                "q50": r["q50"],
                "q90": r["q90"],
                "p_exceed": r["p_exceed"],
                "level": _level(r["q50"], pollutant),
            }
            for r in fc[:5]
        ]
        observed = cur.execute(
            "SELECT date, value FROM (SELECT date, value FROM measurements_daily "
            "WHERE station_id = ? AND pollutant = ? AND date <= ? "
            "AND value IS NOT NULL ORDER BY date DESC LIMIT ?) ORDER BY date",
            [sid, pollutant, t, OBSERVED_DAYS],
        ).fetchall()
        usable = [r for r in fc if r["q50"] is not None and r["p_exceed"] is not None]
        return {
            "today": t.isoformat(),
            "station": {
                "station_id": sid,
                "name": name,
                "comune": comune,
                "provincia": prov,
                "lat": lat,
                "lon": lon,
                "area": area,
                "type": typ,
                "siblings": [{"station_id": s[0], "name": s[1]} for s in siblings],
            },
            "state": state,
            "limit": {"pollutant": pollutant, **asdict(lim)},
            "days": days,
            "observed": [{"date": _iso(d), "value": v} for d, v in observed],
            "exceedances": insights.exceedances_ytd(cur, sid, pollutant, t),
            "history": insights.history(cur, sid, pollutant, t),
            "conditions": insights.conditions(cur, sid, pollutant, t),
            "when_improves": (
                insights.when_improves(usable, lim.value, t) if state == "ok" else None
            ),
        }

    @app.get("/api/cams")
    def cams(cur: Cur, station_id: str, pollutant: Pollutant) -> list[dict]:
        row = station_row(cur, station_id)
        lat, lon = row[4], row[5]
        try:
            with make_client() as client:
                return openmeteo.fetch_cams(client, lat, lon, pollutant)
        except (httpx.HTTPError, QuotaExceeded, KeyError, ValueError) as exc:
            raise HTTPException(502, CAMS_ERROR) from exc

    if static_dir is not None and Path(static_dir).exists():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    return app
