"""Open data access for the flood model: STAC search and reads on a common grid, OpenStreetMap rivers.

Copernicus DEM GLO-30 / GLO-90 and ESA WorldCover 2021 are read from Microsoft Planetary Computer (anonymous; URLs are
signed by the `planetary_computer` package). Rivers come from the public Overpass API of OpenStreetMap. No credentials
are needed; nothing here reads keys from the code.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import numpy as np
import planetary_computer
import rasterio
from pyproj import CRS, Transformer
from pystac_client import Client
from rasterio.enums import Resampling
from rasterio.transform import from_origin
from rasterio.vrt import WarpedVRT

# GDAL settings for fast windowed reads of cloud optimised GeoTIFFs over HTTP
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("GDAL_HTTP_MULTIPLEX", "YES")
os.environ.setdefault("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "YES")
os.environ.setdefault("VSI_CACHE", "TRUE")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.TIF,.tiff,.jp2")

COLLECTIONS = {
    "dem": {"pc": "cop-dem-glo-30", "cdse": "cop-dem-glo-30-dged-cog"},
    "worldcover": {"pc": "esa-worldcover"},
}
OVERPASS = "https://overpass-api.de/api/interpreter"


ENDPOINTS = {
    "pc": "https://planetarycomputer.microsoft.com/api/stac/v1",
    "cdse": "https://stac.dataspace.copernicus.eu/v1",
}


def open_catalog(source: str = "pc") -> Client:
    """Open a STAC catalog: Microsoft Planetary Computer (anonymous, signed URLs) or the Copernicus Data Space."""
    modifier = planetary_computer.sign_inplace if source == "pc" else None
    return Client.open(ENDPOINTS[source], modifier=modifier)


def search(sensor: str, bbox, start: str, end: str, source: str = "pc",
           max_cloud: float | None = None, orbit: str | None = None, limit: int = 500):
    """STAC items of a collection over bbox [lon_min, lat_min, lon_max, lat_max] (WGS84), sorted by date."""
    collection = COLLECTIONS.get(sensor, {}).get(source, sensor)
    query = {}
    if max_cloud is not None:
        query["eo:cloud_cover"] = {"lt": max_cloud}
    if orbit:
        query["sat:orbit_state"] = {"eq": orbit}
    cat = open_catalog(source)
    items = list(cat.search(collections=[collection], bbox=bbox, datetime=f"{start}/{end}",
                            query=query or None, max_items=limit).items())
    return dedupe(sorted(items, key=item_dt))


def item_dt(it):
    """Date of an item; composites (WorldCover, DEM) use start_datetime."""
    if it.datetime is not None:
        return it.datetime
    from datetime import datetime, timezone
    raw = it.properties.get("start_datetime")
    return datetime.fromisoformat(raw.replace("Z", "+00:00")) if raw else datetime(1970, 1, 1, tzinfo=timezone.utc)


def dedupe(items):
    """Keep the latest processing of every scene (Sentinel-2 can carry two versions of one tile)."""
    best = {}
    for it in items:
        parts = it.id.split("_")
        key = "_".join(parts[:-1]) if it.id.startswith("S2") else it.id
        if key not in best or it.id > best[key].id:
            best[key] = it
    return sorted(best.values(), key=item_dt)


@dataclass
class Grid:
    """A regular metric grid: CRS, affine transform, size and pixel size (m)."""
    crs: CRS
    transform: rasterio.Affine
    width: int
    height: int
    res: float

    @property
    def pixel_area_km2(self) -> float:
        return (self.res / 1000) ** 2

    @property
    def extent(self):
        x0, y0 = self.transform.c, self.transform.f
        return (x0, x0 + self.width * self.res, y0 - self.height * self.res, y0)


def utm_crs(lon: float, lat: float) -> CRS:
    """UTM zone of a point."""
    zone = int((lon + 180) // 6) + 1
    return CRS.from_epsg((32600 if lat >= 0 else 32700) + zone)


def make_grid(bbox, res: float = 10.0, crs: CRS | None = None) -> Grid:
    """WGS84 bbox -> regular metric grid (UTM by default), aligned to res."""
    lon0, lat0, lon1, lat1 = bbox
    crs = crs or utm_crs((lon0 + lon1) / 2, (lat0 + lat1) / 2)
    tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    xs, ys = tr.transform([lon0, lon1, lon0, lon1], [lat0, lat0, lat1, lat1])
    x0, x1 = np.floor(min(xs) / res) * res, np.ceil(max(xs) / res) * res
    y0, y1 = np.floor(min(ys) / res) * res, np.ceil(max(ys) / res) * res
    return Grid(crs, from_origin(x0, y1, res, res), int((x1 - x0) / res), int((y1 - y0) / res), res)


def read_asset(items, asset: str, grid: Grid, resampling=Resampling.average) -> np.ndarray:
    """Read one asset of all items (tiles of one date) and mosaic it onto grid. float32, NaN where there is no data.
    The source no-data is the file's own value, or 0 when the file declares none.
    """
    out = np.full((grid.height, grid.width), np.nan, dtype="float32")
    for it in items:
        href = it.assets[asset].href
        with rasterio.open(href) as src:
            res_m = src.res[0]
            if src.crs is not None and src.crs.is_geographic:
                lat = (src.bounds.top + src.bounds.bottom) / 2
                res_m = src.res[0] * 111_320 * max(np.cos(np.radians(lat)), 0.2)
            ovr = [i for i, f in enumerate(src.overviews(1)) if res_m * f <= grid.res * 1.01]
        with rasterio.open(href, overview_level=ovr[-1] if ovr else None) as src:
            nodata = src.nodata if src.nodata is not None else 0
            with WarpedVRT(src, crs=grid.crs, transform=grid.transform, width=grid.width,
                           height=grid.height, resampling=resampling,
                           src_nodata=nodata, nodata=np.nan, dtype="float32") as vrt:
                arr = vrt.read(1)
        fill = np.isnan(out) & ~np.isnan(arr)
        out[fill] = arr[fill]
    return out


def fetch_osm_rivers(bbox, timeout_s=180, retries=4):
    """OpenStreetMap `waterway=river` ways in bbox (south, west, north, east) from the Overpass API, as used by the
    lowland flow path rule: {"bbox": [...], "ways": [{"id", "tags", "geom": [[lat, lon], ...]}]}. OSM ways point
    downstream by convention."""
    import urllib.parse
    import urllib.request
    s, w, n, e = bbox
    q = f'[out:json][timeout:{int(timeout_s)}];way["waterway"="river"]({s:.4f},{w:.4f},{n:.4f},{e:.4f});out tags geom;'
    for attempt in range(retries):
        try:
            req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": q}).encode(),
                                         headers={"User-Agent": "breachclock-flood-model/1.0"})
            with urllib.request.urlopen(req, timeout=timeout_s + 30) as resp:
                data = json.loads(resp.read().decode())
            break
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(15 * (attempt + 1))
    ways = [dict(id=el["id"], tags=el.get("tags", {}), geom=[[p["lat"], p["lon"]] for p in el.get("geometry", [])])
            for el in data.get("elements", []) if el.get("type") == "way"]
    return dict(bbox=[s, w, n, e], ways=ways, fetched=time.strftime("%Y-%m-%d %H:%M"))
