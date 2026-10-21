"""EEA station metadata and comune (municipality) assignment."""

import json
import math
import time
import unicodedata
import zipfile
from pathlib import Path

import duckdb
import httpx
import pandas as pd
from shapely.geometry import Point, shape
from shapely.ops import nearest_points
from shapely.strtree import STRtree

from aria.config import POLLUTANTS, cache_dir

EEA_METADATA_URL = (
    "https://discomap.eea.europa.eu/App/AQViewer/download"
    "?fqn=Airquality_Dissem.b2g.measurements&f=csv"
)
COMUNI_URL = (
    "https://raw.githubusercontent.com/openpolis/geojson-italy/master/"
    "geojson/limits_IT_municipalities.geojson"
)
NEAREST_MAX_KM = 5.0

_COLUMNS = {
    "Country": "country",
    "Air Quality Station EoI Code": "station_id",
    "Air Quality Station Name": "name",
    "Sampling Point Id": "sp_id",
    "Air Pollutant": "pollutant",
    "Longitude": "lon",
    "Latitude": "lat",
    "Air Quality Station Area": "area",
    "Air Quality Station Type": "type",
    "Operational Activity End": "end",
}


def cell_id(lat: float, lon: float) -> str:
    """0.25 degree weather cell shared by nearby stations."""
    return f"{round(lat * 4) / 4:.2f}_{round(lon * 4) / 4:.2f}"


def comune_key(name: str | None) -> str | None:
    """Lowercase, accent-stripped, trimmed search key (apostrophes kept)."""
    if name is None:
        return None
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.lower().strip()


def parse_metadata(csv_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (stations, sampling_points) for Italy and the four pollutants.

    A station is active while at least one of its rows has no end date.
    """
    raw = pd.read_csv(
        csv_path, usecols=list(_COLUMNS), dtype=str, keep_default_na=False
    ).rename(columns=_COLUMNS)
    raw = raw[(raw["country"] == "Italy") & raw["pollutant"].isin(POLLUTANTS)].copy()
    raw["name"] = raw["name"].str.strip().str.strip("\"' ")
    raw["lat"] = pd.to_numeric(raw["lat"], errors="coerce")
    raw["lon"] = pd.to_numeric(raw["lon"], errors="coerce")
    raw = raw.dropna(subset=["lat", "lon"])
    raw["ended"] = raw["end"].str.strip() != ""

    points = pd.DataFrame(
        {
            "sampling_point": "IT/" + raw["sp_id"],
            "station_id": raw["station_id"],
            "pollutant": raw["pollutant"],
        }
    ).drop_duplicates("sampling_point")

    grouped = raw.groupby("station_id", sort=True)
    stations = grouped[["name", "lat", "lon", "area", "type"]].first()
    stations["active"] = ~grouped["ended"].all()
    return stations.reset_index(), points.reset_index(drop=True)


def _km(a: Point, b: Point) -> float:
    """Distance in km, equirectangular approximation (fine below ~10 km)."""
    mean_lat = math.radians((a.y + b.y) / 2)
    dx = math.radians(b.x - a.x) * math.cos(mean_lat)
    dy = math.radians(b.y - a.y)
    return 6371.0 * math.hypot(dx, dy)


def assign_comuni(stations: pd.DataFrame, geojson_path: Path) -> pd.DataFrame:
    """Add comune, comune_key, provincia, regione.

    Point-in-polygon via STRtree; otherwise the nearest polygon within 5 km
    (distance from the point to the polygon's nearest point, equirectangular).
    """
    features = json.loads(Path(geojson_path).read_text(encoding="utf-8"))["features"]
    geoms = [shape(f["geometry"]) for f in features]
    props = [f["properties"] for f in features]
    tree = STRtree(geoms)

    found: list[dict | None] = []
    for lat, lon in zip(stations["lat"], stations["lon"], strict=True):
        pt = Point(lon, lat)
        hits = tree.query(pt, predicate="intersects")
        if len(hits):
            found.append(props[int(hits[0])])
            continue
        idx = int(tree.nearest(pt))
        near = nearest_points(geoms[idx], pt)[0]
        found.append(props[idx] if _km(pt, near) <= NEAREST_MAX_KM else None)

    out = stations.copy()
    out["comune"] = pd.Series([p["name"] if p else None for p in found], dtype=object)
    out["comune_key"] = pd.Series(
        [comune_key(p["name"]) if p else None for p in found], dtype=object
    )
    out["provincia"] = pd.Series(
        [p.get("prov_acr") if p else None for p in found], dtype=object
    )
    out["regione"] = pd.Series(
        [p.get("reg_name") if p else None for p in found], dtype=object
    )
    return out


def _fresh(path: Path, max_age_days: int) -> bool:
    return path.exists() and time.time() - path.stat().st_mtime < max_age_days * 86400


def _download(client: httpx.Client, url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    with client.stream("GET", url) as resp:
        resp.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in resp.iter_bytes():
                fh.write(chunk)
    tmp.replace(dest)


def refresh_stations(
    con: duckdb.DuckDBPyConnection, client: httpx.Client, max_age_days: int = 30
) -> int:
    """Download metadata/boundaries when stale, upsert both tables, return station count."""
    cache = cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    meta_zip = cache / "eea_metadata.zip"
    geo = cache / "comuni.geojson"
    if not _fresh(meta_zip, max_age_days):
        _download(client, EEA_METADATA_URL, meta_zip)
    if not _fresh(geo, max_age_days):
        _download(client, COMUNI_URL, geo)

    csv_path = cache / "DataExtract.csv"
    with zipfile.ZipFile(meta_zip) as zf:
        csv_path.write_bytes(zf.read("DataExtract.csv"))
    try:
        stations, points = parse_metadata(csv_path)
    finally:
        csv_path.unlink(missing_ok=True)

    stations = assign_comuni(stations, geo)
    stations["cell_id"] = [
        cell_id(a, b) for a, b in zip(stations["lat"], stations["lon"], strict=True)
    ]
    cols = [
        "station_id",
        "name",
        "lat",
        "lon",
        "comune",
        "comune_key",
        "provincia",
        "regione",
        "area",
        "type",
        "cell_id",
        "active",
    ]
    stations = stations[cols]
    cur = con.cursor()  # independent of any half-read result on ``con``
    cur.register("stations_df", stations)
    cur.register("points_df", points)
    try:
        cur.execute("INSERT OR REPLACE INTO stations SELECT * FROM stations_df")
        cur.execute("INSERT OR REPLACE INTO sampling_points SELECT * FROM points_df")
    finally:
        cur.unregister("stations_df")
        cur.unregister("points_df")
        cur.close()
    return len(stations)
