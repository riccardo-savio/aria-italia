"""Build web/public/italy.json: Italy's outline (one simplified GeoJSON geometry).

Run with: uv run python tools/make_italy_outline.py
Source: openpolis/geojson-italy, regions layer.
"""

import json
from pathlib import Path

import httpx
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

URL = (
    "https://raw.githubusercontent.com/openpolis/geojson-italy/master/"
    "geojson/limits_IT_regions.geojson"
)
OUT = Path(__file__).resolve().parent.parent / "web" / "public" / "italy.json"
TOLERANCE = 0.01  # degrees (~1 km)


def main() -> None:
    resp = httpx.get(URL, timeout=60, follow_redirects=True)
    resp.raise_for_status()
    regions = [shape(f["geometry"]) for f in resp.json()["features"]]
    outline = unary_union(regions).simplify(TOLERANCE)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(mapping(outline), separators=(",", ":")))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
