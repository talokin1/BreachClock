"""Height above the nearest mapped waterway, a simplified HAND (height above nearest drainage).

True HAND follows the flow path to the drainage cell (Renno et al., 2008). Here the nearest point in
a straight line on an OpenStreetMap waterway is used, which is enough to drop flags on hillsides far
above any river (Twele et al., 2016 exclude HAND of 15 m and more).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.transform import rowcol, xy
from rasterio.warp import reproject
from scipy.ndimage import minimum_filter
from scipy.spatial import cKDTree


def waterway_points(lines, step_m: float) -> np.ndarray:
    """Points every step_m along each line (metric CRS), as an (n, 2) array."""
    pts = []
    for g in lines:
        parts = getattr(g, "geoms", [g])
        for part in parts:
            n = max(2, int(np.ceil(part.length / step_m)) + 1)
            for d in np.linspace(0, part.length, n):
                p = part.interpolate(d)
                pts.append((p.x, p.y))
    return np.asarray(pts, float).reshape(-1, 2)


def height_above_waterway(dem: np.ndarray, transform, lines, step_m: float = 10.0) -> np.ndarray:
    """For each pixel: its height minus the channel height at the nearest waterway point. NaN where
    no waterway point falls on the grid."""
    pts = waterway_points(lines, step_m)
    rows, cols = rowcol(transform, pts[:, 0], pts[:, 1]) if len(pts) else ([], [])
    rows, cols = np.asarray(rows), np.asarray(cols)
    inside = (rows >= 0) & (rows < dem.shape[0]) & (cols >= 0) & (cols < dem.shape[1])
    if not inside.any():
        return np.full(dem.shape, np.nan, np.float32)
    channel = minimum_filter(dem, size=3)[rows[inside], cols[inside]]
    tree = cKDTree(pts[inside])
    rr, cc = np.mgrid[0:dem.shape[0], 0:dem.shape[1]]
    xs, ys = xy(transform, rr.ravel(), cc.ravel())
    _, idx = tree.query(np.column_stack([xs, ys]))
    return (dem - channel[idx].reshape(dem.shape)).astype(np.float32)


DEM_URL = "https://copernicus-dem-30m.s3.amazonaws.com/{name}/{name}.tif"


def dem_tile_names(bounds_wgs84) -> list[str]:
    """Copernicus DEM GLO-30 1 x 1 degree tiles that cover a WGS84 box (northern, eastern hemisphere)."""
    lon0, lat0, lon1, lat1 = bounds_wgs84
    names = []
    for lat in range(int(np.floor(lat0)), int(np.floor(lat1)) + 1):
        for lon in range(int(np.floor(lon0)), int(np.floor(lon1)) + 1):
            names.append(f"Copernicus_DSM_COG_10_N{lat:02d}_00_E{lon:03d}_00_DEM")
    return names


def dem_on_grid(tiles: list[Path], transform, shape, crs) -> np.ndarray:
    """Bilinear resample of the DEM tiles onto the scene grid."""
    out = np.full(shape, np.nan, np.float32)
    for path in tiles:
        with rasterio.open(path) as src:
            part = np.full(shape, np.nan, np.float32)
            reproject(rasterio.band(src, 1), part, dst_transform=transform, dst_crs=crs,
                      dst_nodata=np.nan, resampling=Resampling.bilinear)
        out = np.where(np.isnan(out), part, out)
    return out
