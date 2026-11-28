"""From pixel flags to buildings, and from reference points to building labels."""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
from rasterio.features import rasterize
from rasterio.transform import rowcol
from scipy.ndimage import binary_dilation

SEVERITY = {"": 0, "Possibly damaged": 1, "Damaged": 2, "Destroyed": 3}


def grow(mask: np.ndarray, pixels: int) -> np.ndarray:
    """Grow a mask by `pixels` in every direction, diagonals included."""
    if pixels <= 0:
        return mask.copy()
    return binary_dilation(mask, structure=np.ones((2 * pixels + 1, 2 * pixels + 1), bool))


def building_flags(units: gpd.GeoDataFrame, flag: np.ndarray, transform, ring_m: float) -> np.ndarray:
    """True for each unit (footprint, in the raster CRS) with a flagged pixel under it or within ring_m."""
    n = len(units)
    if n == 0:
        return np.zeros(0, bool)
    res = abs(transform.a)
    grown = grow(flag, int(round(ring_m / res)))
    ids = rasterize(((g, i + 1) for i, g in enumerate(units.geometry)), out_shape=flag.shape,
                    transform=transform, fill=0, all_touched=True, dtype="int32")
    hit = np.bincount(ids[grown], minlength=n + 1)[1:] > 0
    seen = np.bincount(ids.ravel(), minlength=n + 1)[1:] > 0
    # Units that lost every pixel to a neighbour in rasterising are tested at their centre.
    for i in np.flatnonzero(~seen):
        p = units.geometry.iloc[i].representative_point()
        r, c = rowcol(transform, p.x, p.y)
        if 0 <= r < flag.shape[0] and 0 <= c < flag.shape[1]:
            hit[i] = bool(grown[r, c])
    return hit


def label_units(buildings: gpd.GeoDataFrame, points: gpd.GeoDataFrame, match_m: float) -> gpd.GeoDataFrame:
    """Evaluation units: every footprint with the worst reference grade within match_m, plus each
    reference point with no footprint near it (a building missing from the map) as its own unit.
    Both inputs in one metric CRS."""
    b = buildings[["geometry"]].reset_index(drop=True).copy()
    b["source"] = "osm"
    b["grade"] = ""
    p = points[["grade", "geometry"]].reset_index(drop=True)
    if len(p):
        j = gpd.sjoin_nearest(p, b[["geometry"]], how="left", max_distance=match_m, distance_col="dist")
        j = j[~j.index.duplicated(keep="first")]
        matched = j.dropna(subset=["index_right"])
        for idx, grade in zip(matched["index_right"].astype(int), matched["grade"]):
            if SEVERITY.get(grade, 0) > SEVERITY.get(b.at[idx, "grade"], 0):
                b.at[idx, "grade"] = grade
        lone = p.loc[j["index_right"].isna().to_numpy()].copy()
        lone["geometry"] = lone.geometry.buffer(3.0)
        lone["source"] = "reference_only"
        b = pd.concat([b, lone[["geometry", "source", "grade"]]], ignore_index=True)
    b["affected"] = b["grade"] != ""
    return gpd.GeoDataFrame(b, geometry="geometry", crs=buildings.crs)
