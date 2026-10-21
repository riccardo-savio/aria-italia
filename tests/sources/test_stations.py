import io
import os
import time
import zipfile
from pathlib import Path

import httpx
import respx

from aria.sources import stations as st
from aria.sources.stations import (
    assign_comuni,
    cell_id,
    comune_key,
    parse_metadata,
    refresh_stations,
)

FIX = Path(__file__).parent.parent / "fixtures"
CSV = FIX / "DataExtract_sample.csv"
GEO = FIX / "comuni_sample.geojson"


def test_parse_metadata_keeps_italy_and_four_pollutants():
    stations, points = parse_metadata(CSV)
    assert set(stations["station_id"]) == {"IT0001A", "IT1016A", "IT0003A"}
    assert set(points["pollutant"]) == {"PM10", "NO2", "O3", "PM2.5"}
    assert len(points) == 5
    by_id = stations.set_index("station_id")
    assert by_id.loc["IT0001A", "active"]
    assert by_id.loc["IT1016A", "active"]  # one closed + one open sampler
    assert not by_id.loc["IT0003A", "active"]  # all samplers closed
    assert by_id.loc["IT1016A", "name"] == 'Forlì - Parco "Resistenza'
    assert by_id.loc["IT0001A", "lat"] == 45.5


def test_sampling_point_id_matches_parquet_format():
    _, points = parse_metadata(CSV)
    assert "IT/SPO.IT1016A_8_chemi_2005-03-01_00:00:00" in set(points["sampling_point"])
    row = points[points["sampling_point"].str.contains("IT1016A_8")].iloc[0]
    assert row["station_id"] == "IT1016A"


def test_assign_comuni_contains_nearest_and_none():
    stations, _ = parse_metadata(CSV)
    out = assign_comuni(stations, GEO).set_index("station_id")
    assert out.loc["IT0001A", "comune"] == "Milano"
    assert out.loc["IT0001A", "provincia"] == "MI"
    assert out.loc["IT0001A", "regione"] == "Lombardia"
    assert out.loc["IT1016A", "comune"] == "Forlì"  # ~1 km outside: nearest
    assert out.loc["IT1016A", "comune_key"] == "forli"
    assert out.loc["IT0003A", "comune"] is None
    assert out.loc["IT0003A", "comune_key"] is None


def test_comune_key_strips_accents():
    assert comune_key("Forlì") == "forli"
    assert comune_key("  Reggio nell'Emilia ") == "reggio nell'emilia"


def test_cell_id_rounds_to_quarter_degree():
    assert cell_id(45.464, 9.19) == "45.50_9.25"


def _zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.write(CSV, "DataExtract.csv")
    return buf.getvalue()


@respx.mock
def test_refresh_stations_downloads_upserts_and_uses_cache(db, tmp_path, monkeypatch):
    monkeypatch.setenv("ARIA_DATA_DIR", str(tmp_path / "data"))
    meta = respx.get(st.EEA_METADATA_URL).mock(
        return_value=httpx.Response(200, content=_zip_bytes())
    )
    geo = respx.get(st.COMUNI_URL).mock(
        return_value=httpx.Response(200, content=GEO.read_bytes())
    )
    with httpx.Client() as client:
        assert refresh_stations(db, client) == 3
        assert refresh_stations(db, client) == 3  # cached, upsert is idempotent
    assert meta.call_count == 1 and geo.call_count == 1
    assert db.execute("SELECT count(*) FROM stations").fetchone()[0] == 3
    assert db.execute("SELECT count(*) FROM sampling_points").fetchone()[0] == 5
    row = db.execute(
        "SELECT comune, comune_key, cell_id FROM stations WHERE station_id='IT0001A'"
    ).fetchone()
    assert row == ("Milano", "milano", "45.50_9.25")

    # stale cache -> re-download
    cache = Path(os.environ["ARIA_DATA_DIR"]) / "cache"
    old = time.time() - 40 * 86400
    for f in ("eea_metadata.zip", "comuni.geojson"):
        os.utime(cache / f, (old, old))
    with httpx.Client() as client:
        refresh_stations(db, client)
    assert meta.call_count == 2 and geo.call_count == 2
