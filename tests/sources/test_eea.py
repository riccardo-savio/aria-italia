import io
import tempfile
from datetime import datetime
from pathlib import Path

import httpx
import pandas as pd
import respx

from aria.sources import eea

URLS = "https://eeadmz1-downloads-api-appservice.azurewebsites.net/ParquetFile/urls"
F1 = "https://files.example/IT/a.parquet"
F2 = "https://files.example/IT/b.parquet"
SP = "IT/SPO.IT0001A_5_BETA_2000-01-01_00:00:00"
START, END = datetime(2026, 1, 1), datetime(2026, 1, 2)


def parquet(
    verification: int, value: str = "30.0", sp: str = SP, day: str = "2026-01-01"
):
    starts = pd.date_range(f"{day} 00:00", periods=24, freq="h")
    df = pd.DataFrame(
        {
            "Samplingpoint": sp,
            "Pollutant": 5,
            "Start": starts,
            "End": starts + pd.Timedelta(hours=1),
            "Value": pd.Series([value] * 24, dtype=object),
            "Unit": "ug.m-3",
            "AggType": "hour",
            "Validity": 1,
            "Verification": verification,
        }
    )
    buf = io.BytesIO()
    df.to_parquet(buf)
    return buf.getvalue()


def listing(*urls: str) -> httpx.Response:
    return httpx.Response(
        200, content=("﻿ParquetFileUrl\n" + "\n".join(urls) + "\n").encode()
    )


def setup(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ARIA_DATA_DIR", str(tmp_path / "data"))
    db.execute("INSERT INTO sampling_points VALUES (?, 'IT0001A', 'PM10')", [SP])


def test_list_urls_strips_bom_and_header():
    with respx.mock:
        route = respx.post(URLS).mock(return_value=listing(F1, F2))
        urls = eea.list_urls(httpx.Client(), "PM10", 1, START, END)
    assert urls == [F1, F2]
    body = route.calls[0].request.content.decode()
    assert '"pollutants":["PM10"]' in body.replace(" ", "")


def test_list_urls_unions_hour_and_day_without_duplicates():
    F3 = "https://files.example/IT/c.parquet"

    def handler(request: httpx.Request) -> httpx.Response:
        if b'"aggregationType":"day"' in request.content.replace(b" ", b""):
            return listing(F2, F3)
        return listing(F1, F2)

    with respx.mock:
        respx.post(URLS).mock(side_effect=handler)
        urls = eea.list_urls(httpx.Client(), "PM10", 1, START, END)
    assert urls == [F1, F2, F3]


def test_sync_same_etag_downloads_once(db, tmp_path, monkeypatch):
    setup(db, tmp_path, monkeypatch)
    data = parquet(3)
    hits = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("If-None-Match") == '"v1"':
            return httpx.Response(304)
        hits.append(1)
        return httpx.Response(200, content=data, headers={"ETag": '"v1"'})

    with respx.mock:
        respx.post(URLS).mock(return_value=listing(F1))
        respx.get(F1).mock(side_effect=handler)
        with httpx.Client() as c:
            assert eea.sync(db, c, "PM10", 1, START, END) == 1
            assert eea.sync(db, c, "PM10", 1, START, END) == 0
            assert len(hits) == 1
            # a different (wider) range must download again
            eea.sync(db, c, "PM10", 1, datetime(2025, 12, 1), END)
    assert len(hits) == 2
    assert db.execute("SELECT count(*) FROM measurements_daily").fetchone()[0] == 1


def test_unverified_never_overwrites_verified(db, tmp_path, monkeypatch):
    setup(db, tmp_path, monkeypatch)
    with respx.mock:
        respx.post(URLS).mock(return_value=listing(F1))
        route = respx.get(F1).mock(
            return_value=httpx.Response(200, content=parquet(1, "20.0"))
        )
        with httpx.Client() as c:
            eea.sync(db, c, "PM10", 2, START, END)
            route.mock(return_value=httpx.Response(200, content=parquet(3, "99.0")))
            eea.sync(db, c, "PM10", 1, START, END)
    value, verified = db.execute(
        "SELECT value, verified FROM measurements_daily"
    ).fetchone()
    assert (value, verified) == (20.0, True)


def test_verified_replaces_unverified(db, tmp_path, monkeypatch):
    setup(db, tmp_path, monkeypatch)
    with respx.mock:
        respx.post(URLS).mock(return_value=listing(F1))
        route = respx.get(F1).mock(
            return_value=httpx.Response(200, content=parquet(3, "99.0"))
        )
        with httpx.Client() as c:
            eea.sync(db, c, "PM10", 1, START, END)
            route.mock(return_value=httpx.Response(200, content=parquet(1, "20.0")))
            eea.sync(db, c, "PM10", 2, START, END)
    assert db.execute("SELECT value, verified FROM measurements_daily").fetchone() == (
        20.0,
        True,
    )


def test_http_500_is_reported_and_others_continue(db, tmp_path, monkeypatch):
    setup(db, tmp_path, monkeypatch)
    errors = []
    with respx.mock:
        respx.post(URLS).mock(return_value=listing(F1, F2))
        respx.get(F1).mock(return_value=httpx.Response(500))
        respx.get(F2).mock(return_value=httpx.Response(200, content=parquet(3)))
        with httpx.Client() as c:
            n = eea.sync(
                db, c, "PM10", 1, START, END, on_error=lambda u, e: errors.append(u)
            )
    assert n == 1
    assert errors == [F1]


def test_rows_outside_range_and_unknown_points_are_skipped(db, tmp_path, monkeypatch):
    setup(db, tmp_path, monkeypatch)
    with respx.mock:
        respx.post(URLS).mock(return_value=listing(F1, F2))
        respx.get(F1).mock(
            return_value=httpx.Response(200, content=parquet(3, day="2025-12-01"))
        )
        respx.get(F2).mock(
            return_value=httpx.Response(200, content=parquet(3, sp="IT/SPO.UNKNOWN"))
        )
        with httpx.Client() as c:
            assert eea.sync(db, c, "PM10", 1, START, END) == 0


def test_day_sampler_wins_over_hourly_regardless_of_file_order():
    day_sp, hour_sp = "IT/SPO.IT0001A_5_BETA_x", "IT/SPO.IT0001A_5_AUTO_x"
    d = pd.Timestamp("2026-01-01")
    day_rows = pd.DataFrame(
        {
            "Samplingpoint": day_sp,
            "Start": [d],
            "Value": pd.Series(["10.0"], dtype=object),
            "AggType": "day",
            "Validity": 1,
            "Verification": 3,
        }
    )
    hour_rows = pd.read_parquet(io.BytesIO(parquet(3, "90.0", sp=hour_sp)))
    mapping = {day_sp: "IT0001A", hour_sp: "IT0001A"}
    frames = []
    for name, df in (("d", day_rows), ("h", hour_rows)):
        path = Path(tempfile.mkdtemp()) / f"{name}.parquet"
        df.to_parquet(path)
        frames.append(eea._rows_from_file(path, "PM10", mapping, START, END)[0])
    for order in (frames, frames[::-1]):
        out = eea.resolve(pd.concat(order, ignore_index=True))
        assert len(out) == 1
        assert out.loc[0, "value"] == 10.0
