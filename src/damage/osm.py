"""Building footprints from OpenStreetMap through the Overpass API (data under ODbL)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import LineString, Polygon

OVERPASS_URL = "https://overpass-api.de/api/interpreter"


def query(bbox, what: str = "buildings") -> str:
    s, w, n, e = bbox[1], bbox[0], bbox[3], bbox[2]
    if what == "waterways":
        return f'[out:json][timeout:180];way["waterway"~"^(river|stream|canal)$"]({s},{w},{n},{e});out geom;'
    if what == "rivers":
        return f'[out:json][timeout:180];way["waterway"="river"]({s},{w},{n},{e});out geom;'
    if what == "places":
        return (f'[out:json][timeout:180];node["place"~"^(city|town|village|hamlet|suburb|neighbourhood)$"]'
                f'({s},{w},{n},{e});out;')
    return f'[out:json][timeout:180];way["building"]({s},{w},{n},{e});out geom;'


def fetch(bbox, out: Path, attempts: int = 6, wait_s: float = 30.0, session: requests.Session | None = None,
          what: str = "buildings") -> Path:
    """Save the Overpass answer for a WGS84 box. Existing files are kept. Retries when busy."""
    if out.exists():
        return out
    http = session or requests.Session()
    last = None
    for _ in range(attempts):
        r = http.post(OVERPASS_URL, data={"data": query(bbox, what)}, timeout=300,
                      headers={"User-Agent": "breachclock-damage/0.1"})
        if r.status_code == 200:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(r.content)
            return out
        last = r.status_code
        time.sleep(wait_s)
    raise RuntimeError(f"Overpass did not answer (last status {last})")


def buildings(path: Path) -> gpd.GeoDataFrame:
    """Closed building ways as polygons in WGS84, with their OSM id."""
    data = json.loads(Path(path).read_text())
    ids, geoms = [], []
    for el in data.get("elements", []):
        g = el.get("geometry") or []
        if el.get("type") != "way" or len(g) < 4:
            continue
        ring = [(p["lon"], p["lat"]) for p in g]
        if ring[0] != ring[-1]:
            continue
        poly = Polygon(ring)
        if poly.is_valid and not poly.is_empty:
            ids.append(el["id"])
            geoms.append(poly)
    return gpd.GeoDataFrame({"osm_id": ids}, geometry=geoms, crs=4326)


def waterways(path: Path) -> gpd.GeoDataFrame:
    """Rivers, streams and canals as lines in WGS84."""
    data = json.loads(Path(path).read_text())
    ids, kinds, geoms = [], [], []
    for el in data.get("elements", []):
        g = el.get("geometry") or []
        if el.get("type") == "way" and len(g) >= 2:
            ids.append(el["id"])
            kinds.append((el.get("tags") or {}).get("waterway", ""))
            geoms.append(LineString([(p["lon"], p["lat"]) for p in g]))
    return gpd.GeoDataFrame({"osm_id": ids, "waterway": kinds}, geometry=geoms, crs=4326)


def places(path: Path) -> gpd.GeoDataFrame:
    """Place nodes (city to neighbourhood) with their kind and Ukrainian or local name."""
    from shapely.geometry import Point
    data = json.loads(Path(path).read_text())
    rows, geoms = [], []
    for el in data.get("elements", []):
        if el.get("type") != "node":
            continue
        tags = el.get("tags") or {}
        rows.append({"osm_id": el["id"], "place": tags.get("place", ""),
                     "name": tags.get("name:uk") or tags.get("name", ""), "population": tags.get("population")})
        geoms.append(Point(el["lon"], el["lat"]))
    return gpd.GeoDataFrame(rows, geometry=geoms, crs=4326)
