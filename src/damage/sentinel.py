"""Sentinel-1 and Sentinel-2 for one area through the CDSE Sentinel Hub Process API.

Needs SH_CLIENT_ID and SH_CLIENT_SECRET in the environment (see .env.example). Every scene of an
event is read on one fixed UTM grid, so before and after line up pixel by pixel.
"""
from __future__ import annotations

import math
import os
import time
from pathlib import Path

import requests

TOKEN_URL = "https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token"
PROCESS_URL = "https://sh.dataspace.copernicus.eu/api/v1/process"
MAX_PIXELS = 2500

# Unusable Sentinel-2 scene classes: 0 no data, 1 saturated, 3 cloud shadow, 8 and 9 cloud,
# 10 thin cirrus, 11 snow (ESA L2A SCL definition).
EVALSCRIPT_S2 = """//VERSION=3
function setup() {
  return {input: [{bands: ["B02", "B03", "B04", "B08", "B11", "SCL", "dataMask"]}],
          output: {bands: 6, sampleType: "UINT16"}};
}
function evaluatePixel(s) {
  var bad = [0, 1, 3, 8, 9, 10, 11].indexOf(s.SCL) >= 0;
  var ok = s.dataMask === 1 && !bad;
  return [s.B02 * 10000, s.B03 * 10000, s.B04 * 10000, s.B08 * 10000, s.B11 * 10000, ok ? 1 : 0];
}
"""
S2_BANDS = ["B02", "B03", "B04", "B08", "B11"]

EVALSCRIPT_S1 = """//VERSION=3
function setup() {
  return {input: [{bands: ["VV", "VH", "dataMask"]}],
          output: {bands: 3, sampleType: "FLOAT32"}};
}
function evaluatePixel(s) {
  var ok = s.dataMask === 1 && s.VV > 0 && s.VH > 0;
  return [ok ? 10 * Math.log(s.VV) / Math.LN10 : 0, ok ? 10 * Math.log(s.VH) / Math.LN10 : 0, ok ? 1 : 0];
}
"""

EVALSCRIPT_DEM = """//VERSION=3
function setup() {
  return {input: ["DEM"], output: {bands: 1, sampleType: "FLOAT32"}};
}
function evaluatePixel(s) {
  return [s.DEM];
}
"""


def grid(bounds_utm, resolution_m: float, pad_m: float = 100.0):
    """Bounds snapped to the resolution, padded, and the raster size."""
    minx, miny, maxx, maxy = bounds_utm
    r = resolution_m
    minx, miny = math.floor((minx - pad_m) / r) * r, math.floor((miny - pad_m) / r) * r
    maxx, maxy = math.ceil((maxx + pad_m) / r) * r, math.ceil((maxy + pad_m) / r) * r
    w, h = int(round((maxx - minx) / r)), int(round((maxy - miny) / r))
    if max(w, h) > MAX_PIXELS:
        raise ValueError(f"area too large for one request at {r} m: {w} x {h} pixels")
    return (minx, miny, maxx, maxy), w, h


def request_body(sensor: str, date: str, bounds, epsg: int, width: int, height: int,
                 orbit_direction: str | None = None) -> dict:
    time_range = {"from": f"{date}T00:00:00Z", "to": f"{date}T23:59:59Z"}
    if sensor == "s2":
        data = {"type": "sentinel-2-l2a", "dataFilter": {"timeRange": time_range}}
        evalscript = EVALSCRIPT_S2
    elif sensor == "s1":
        flt = {"timeRange": time_range, "acquisitionMode": "IW", "polarization": "DV"}
        if orbit_direction:
            flt["orbitDirection"] = orbit_direction.upper()
        data = {"type": "sentinel-1-grd", "dataFilter": flt,
                "processing": {"backCoeff": "GAMMA0_TERRAIN", "orthorectify": True,
                               "demInstance": "COPERNICUS_30",
                               "speckleFilter": {"type": "LEE", "windowSizeX": 5, "windowSizeY": 5}}}
        evalscript = EVALSCRIPT_S1
    elif sensor == "dem":
        data = {"type": "dem", "dataFilter": {"demInstance": "COPERNICUS_30"},
                "processing": {"upsampling": "BILINEAR", "downsampling": "BILINEAR"}}
        evalscript = EVALSCRIPT_DEM
    else:
        raise ValueError(f"unknown sensor {sensor!r}")
    return {
        "input": {"bounds": {"bbox": list(bounds),
                             "properties": {"crs": f"http://www.opengis.net/def/crs/EPSG/0/{epsg}"}},
                  "data": [data]},
        "output": {"width": width, "height": height,
                   "responses": [{"identifier": "default", "format": {"type": "image/tiff"}}]},
        "evalscript": evalscript,
    }


class Client:
    def __init__(self, client_id: str | None = None, client_secret: str | None = None,
                 session: requests.Session | None = None):
        self.client_id = client_id or os.environ.get("SH_CLIENT_ID", "")
        self.client_secret = client_secret or os.environ.get("SH_CLIENT_SECRET", "")
        if not self.client_id or not self.client_secret:
            raise RuntimeError("SH_CLIENT_ID and SH_CLIENT_SECRET are not set (see .env.example)")
        self.http = session or requests.Session()
        self._token, self._expires = None, 0.0

    def token(self) -> str:
        if self._token is None or time.time() > self._expires - 60:
            r = self.http.post(TOKEN_URL, data={"grant_type": "client_credentials", "client_id": self.client_id,
                                                "client_secret": self.client_secret}, timeout=60)
            r.raise_for_status()
            p = r.json()
            self._token, self._expires = p["access_token"], time.time() + float(p.get("expires_in", 300))
        return self._token

    def fetch(self, body: dict, out: Path) -> Path:
        """Write the GeoTIFF the Process API returns. Existing files are kept."""
        if out.exists():
            return out
        r = self.http.post(PROCESS_URL, json=body, timeout=600,
                           headers={"Authorization": f"Bearer {self.token()}", "Accept": "image/tiff"})
        r.raise_for_status()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".part")
        tmp.write_bytes(r.content)
        tmp.replace(out)
        return out
