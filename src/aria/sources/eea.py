"""EEA hourly/daily measurement files: URL listing, cached download, upsert."""

import hashlib
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Literal

import duckdb
import httpx
import pandas as pd

from aria.aggregate import from_parquet_frame
from aria.config import EEA_CODES, cache_dir

log = logging.getLogger(__name__)

URLS_ENDPOINT = (
    "https://eeadmz1-downloads-api-appservice.azurewebsites.net/ParquetFile/urls"
)
SOURCE = "eea"
_ROW_COLS = [
    "station_id",
    "pollutant",
    "date",
    "value",
    "hours_over",
    "verified",
    "from_day_rows",
]
_TS = "%Y-%m-%dT%H:%M:%SZ"

_UPSERT = """
INSERT INTO measurements_daily
SELECT station_id, pollutant, date, value, hours_over, verified FROM _eea_rows
ON CONFLICT (station_id, pollutant, date) DO UPDATE SET
    value = excluded.value, hours_over = excluded.hours_over,
    verified = excluded.verified
WHERE measurements_daily.verified IS NOT TRUE OR excluded.verified
"""


def list_urls(
    client: httpx.Client,
    pollutant: str,
    dataset: Literal[1, 2],
    start: datetime,
    end: datetime,
) -> list[str]:
    """Parquet file URLs for Italy, one pollutant and a date range."""
    urls: dict[str, None] = {}  # ordered, de-duplicated union of hour and day files
    for aggregation in ("hour", "day"):
        body = {
            "countries": ["IT"],
            "cities": [],
            "pollutants": [pollutant],
            "dataset": dataset,
            "source": "Api",
            "dateTimeStart": start.strftime(_TS),
            "dateTimeEnd": end.strftime(_TS),
            "aggregationType": aggregation,
        }
        resp = client.post(URLS_ENDPOINT, json=body)
        resp.raise_for_status()
        lines = [ln.strip() for ln in resp.text.lstrip("\ufeff").splitlines()]
        urls.update(dict.fromkeys(ln for ln in lines[1:] if ln))
    return list(urls)


def _fetch_key(url: str, start: datetime, end: datetime) -> str:
    """fetch_log key: an ETag only covers the date range it was ingested for."""
    return f"{url}|{start.date()}|{end.date()}"


def _download(
    client: httpx.Client, url: str, etag: str | None
) -> tuple[Path | None, str | None]:
    """Fetch one file; (None, etag) when the server says it is unchanged."""
    dest_dir = cache_dir() / "eea"
    dest_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(url.encode()).hexdigest()[:10]
    dest = dest_dir / f"{digest}_{url.rsplit('/', 1)[-1]}"
    headers = {"If-None-Match": etag} if etag else {}
    tmp = dest.with_suffix(dest.suffix + ".part")
    with client.stream("GET", url, headers=headers) as resp:
        if resp.status_code == 304:
            return None, etag
        resp.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in resp.iter_bytes():
                fh.write(chunk)
        new_etag = resp.headers.get("ETag")
    tmp.replace(dest)
    return dest, new_etag


def _rows_from_file(
    path: Path, pollutant: str, mapping: dict[str, str], start: datetime, end: datetime
) -> tuple[pd.DataFrame, int]:
    """Daily rows (with station_id) for one file, plus the unknown sampler count."""
    raw = pd.read_parquet(path)
    frames, unknown = [], 0
    for sp, group in raw.groupby("Samplingpoint"):
        station = mapping.get(sp)
        if station is None:
            unknown += 1
            continue
        daily = from_parquet_frame(group, pollutant)
        if daily.empty:
            continue
        daily.insert(0, "station_id", station)
        frames.append(daily)
    if not frames:
        return pd.DataFrame(columns=_ROW_COLS), unknown
    out = pd.concat(frames, ignore_index=True)
    out = out[(out["date"] >= start.date()) & (out["date"] <= end.date())]
    out["pollutant"] = pollutant
    return out[_ROW_COLS], unknown


def resolve(rows: pd.DataFrame) -> pd.DataFrame:
    """One row per (station, pollutant, date), independent of input order.

    Precedence: verified, then day-aggregated samplers (legal reference method
    for PM), then the higher value (conservative, stable tie-break).
    """
    ordered = rows.sort_values(
        ["verified", "from_day_rows", "value"],
        ascending=False,
        kind="stable",
    )
    return ordered.drop_duplicates(["station_id", "pollutant", "date"]).reset_index(
        drop=True
    )


def sync(
    con: duckdb.DuckDBPyConnection,
    client: httpx.Client,
    pollutant: str,
    dataset: Literal[1, 2],
    start: datetime,
    end: datetime,
    workers: int = 8,
    on_progress: Callable[[int, int], None] | None = None,
    on_error: Callable[[str, Exception], None] | None = None,
) -> int:
    """Download new/changed files and upsert daily rows; return rows written."""
    assert pollutant in EEA_CODES
    urls = list_urls(client, pollutant, dataset, start, end)
    cur = con.cursor()
    mapping = dict(
        cur.execute(
            "SELECT sampling_point, station_id FROM sampling_points WHERE pollutant = ?",
            [pollutant],
        ).fetchall()
    )
    etags = dict(
        cur.execute(
            "SELECT key, etag FROM fetch_log WHERE source = ?", [SOURCE]
        ).fetchall()
    )
    unknown_total = failed = done = 0
    collected: list[pd.DataFrame] = []
    pending: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(_download, client, u, etags.get(_fetch_key(u, start, end))): u
            for u in urls
        }
        for fut in as_completed(futures):
            url = futures[fut]
            try:
                path, etag = fut.result()
                if path is not None:
                    rows, unknown = _rows_from_file(
                        path, pollutant, mapping, start, end
                    )
                    unknown_total += unknown
                    if not rows.empty:
                        collected.append(rows)
                    if etag:
                        pending.append((_fetch_key(url, start, end), etag))
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the others
                failed += 1
                log.warning("EEA file failed: %s (%s)", url, exc)
                if on_error:
                    on_error(url, exc)
            done += 1
            if on_progress:
                on_progress(done, len(urls))
    written = 0
    if collected:
        rows = resolve(pd.concat(collected, ignore_index=True))
        cur.register("_eea_rows", rows)
        cur.execute(_UPSERT)
        cur.unregister("_eea_rows")
        written = len(rows)
    for key, etag in pending:
        cur.execute(
            "INSERT OR REPLACE INTO fetch_log VALUES (?, ?, ?, now())",
            [SOURCE, key, etag],
        )
    if unknown_total:
        log.info("EEA %s: skipped %d unknown sampling points", pollutant, unknown_total)
    if failed:
        log.warning("EEA %s: %d of %d files failed", pollutant, failed, len(urls))
    return written
