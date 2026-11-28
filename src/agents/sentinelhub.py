"""Reading a water index for one scene through the Sentinel Hub Process API of CDSE.

Needs an OAuth client of the CDSE Sentinel Hub dashboard in the environment variables
SH_CLIENT_ID and SH_CLIENT_SECRET (see .env.example). Only the reservoir box is requested,
so a scene costs a few megabytes, not a full product download.
"""
from __future__ import annotations

import math
import os
import time
from datetime import datetime

import numpy as np
import requests
from rasterio.io import MemoryFile
from rasterio.warp import transform_bounds

from .scenes import SCENE_WINDOW, Scene, parse_time
from .water import WaterIndex

TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"
MAX_PIXELS = 2500          # Process API limit per side

# Sentinel-2 scene classification classes treated as unusable: 3 cloud shadow, 8 cloud medium
# probability, 9 cloud high probability, 10 thin cirrus, 11 snow (ESA L2A SCL definition).
EVALSCRIPT_S2 = """//VERSION=3
function setup() {
  return {input: [{bands: ["B03", "B08", "SCL", "dataMask"]}],
          output: {bands: 2, sampleType: "FLOAT32"}};
}
function evaluatePixel(s) {
  var bad = [3, 8, 9, 10, 11].indexOf(s.SCL) >= 0;
  var ok = s.dataMask === 1 && !bad && (s.B03 + s.B08) > 0;
  return [ok ? (s.B03 - s.B08) / (s.B03 + s.B08) : 0, ok ? 1 : 0];
}
"""

EVALSCRIPT_S1 = """//VERSION=3
function setup() {
  return {input: [{bands: ["VV", "dataMask"]}],
          output: {bands: 2, sampleType: "FLOAT32"}};
}
function evaluatePixel(s) {
  var ok = s.dataMask === 1 && s.VV > 0;
  return [ok ? 10 * Math.log(s.VV) / Math.LN10 : 0, ok ? 1 : 0];
}
"""


class CredentialsMissing(RuntimeError):
    pass


def utm_epsg(lon: float, lat: float) -> int:
    zone = int((lon + 180) // 6) + 1
    return (32600 if lat >= 0 else 32700) + zone


def request_grid(bbox, resolution_m: float):
    """UTM bounds, width, height and pixel area for a WGS84 box."""
    lon_c, lat_c = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    epsg = utm_epsg(lon_c, lat_c)
    minx, miny, maxx, maxy = transform_bounds("EPSG:4326", f"EPSG:{epsg}", *bbox)
    dx, dy = maxx - minx, maxy - miny
    res = max(resolution_m, dx / MAX_PIXELS, dy / MAX_PIXELS)
    width, height = max(1, math.ceil(dx / res)), max(1, math.ceil(dy / res))
    return epsg, (minx, miny, maxx, maxy), width, height, (dx / width) * (dy / height)


def build_request(scene: Scene, bbox, resolution_m: float) -> tuple[dict, float]:
    epsg, bounds, width, height, pixel_area = request_grid(bbox, resolution_m)
    t = parse_time(scene.acquired_at)
    time_range = {"from": _iso(t - SCENE_WINDOW), "to": _iso(t + SCENE_WINDOW)}
    if scene.sensor == "s2":
        data = {"type": "sentinel-2-l2a", "dataFilter": {"timeRange": time_range}}
        evalscript = EVALSCRIPT_S2
    elif scene.sensor == "s1":
        data_filter = {"timeRange": time_range, "acquisitionMode": "IW", "polarization": "DV"}
        if scene.orbit_state:
            data_filter["orbitDirection"] = scene.orbit_state.upper()
        data = {"type": "sentinel-1-grd", "dataFilter": data_filter,
                "processing": {"backCoeff": "GAMMA0_TERRAIN", "orthorectify": True,
                               "demInstance": "COPERNICUS_30"}}
        evalscript = EVALSCRIPT_S1
    else:
        raise ValueError(f"unknown sensor {scene.sensor!r}")
    body = {
        "input": {"bounds": {"bbox": list(bounds),
                             "properties": {"crs": f"http://www.opengis.net/def/crs/EPSG/0/{epsg}"}},
                  "data": [data]},
        "output": {"width": width, "height": height,
                   "responses": [{"identifier": "default", "format": {"type": "image/tiff"}}]},
        "evalscript": evalscript,
    }
    return body, pixel_area


class SentinelHubFetcher:
    """Callable scene -> WaterIndex, used by the pipeline as its scene reader."""

    def __init__(self, client_id: str, client_secret: str, resolution_m: dict,
                 session: requests.Session | None = None, clock=time.time):
        if not client_id or not client_secret:
            raise CredentialsMissing("SH_CLIENT_ID and SH_CLIENT_SECRET are not set (see .env.example)")
        self.client_id, self.client_secret = client_id, client_secret
        self.resolution_m = resolution_m
        self.http = session or requests.Session()
        self.clock = clock
        self._token: str | None = None
        self._expires = 0.0

    @classmethod
    def from_env(cls, resolution_m: dict, **kw) -> "SentinelHubFetcher":
        return cls(os.environ.get("SH_CLIENT_ID", ""), os.environ.get("SH_CLIENT_SECRET", ""),
                   resolution_m, **kw)

    def token(self) -> str:
        if self._token is None or self.clock() > self._expires - 60:
            resp = self.http.post(TOKEN_URL, data={"grant_type": "client_credentials",
                                                   "client_id": self.client_id,
                                                   "client_secret": self.client_secret}, timeout=60)
            resp.raise_for_status()
            payload = resp.json()
            self._token = payload["access_token"]
            self._expires = self.clock() + float(payload.get("expires_in", 300))
        return self._token

    def __call__(self, scene: Scene, bbox) -> WaterIndex:
        body, pixel_area = build_request(scene, bbox, float(self.resolution_m[scene.sensor]))
        resp = self.http.post(PROCESS_URL, json=body, timeout=300,
                              headers={"Authorization": f"Bearer {self.token()}", "Accept": "image/tiff"})
        resp.raise_for_status()
        with MemoryFile(resp.content) as mem, mem.open() as ds:
            values = ds.read(1).astype(np.float32)
            valid = ds.read(2) > 0.5
            transform, crs = ds.transform, ds.crs.to_string() if ds.crs else None
        return WaterIndex(sensor=scene.sensor, values=values, valid=valid, pixel_area_m2=pixel_area,
                          transform=transform, crs=crs)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")
