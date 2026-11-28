"""Reservoir water extent on one scene. Deterministic, no tuned constants.

Sentinel-2 uses NDWI = (B03 - B08) / (B03 + B08) (McFeeters, 1996), water is high.
Sentinel-1 uses VV backscatter in dB, water is low (smooth surface).
The water threshold is found per scene with Otsu's method (Otsu, 1979), so no fixed threshold is set.

Water and clouds are counted only inside the reservoir zone: the outline from the dam description
plus a margin. The threshold is chosen on the zone plus a band of shore, so the histogram holds lake
and nearby land, not radar shadows on distant slopes. Over the whole box around Salto, radar scenes
of one track differed by 35-98 % and partly clouded scenes undercounted the lake by up to 20 %
(research/notes/salto_reservoir_survey.md).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

OTSU_BINS = 256  # histogram resolution for Otsu's method
MIN_SAMPLE = 100  # fewer clear pixels than this give no usable threshold


@dataclass
class WaterIndex:
    """A water index raster for the reservoir box of one scene."""
    sensor: str
    values: np.ndarray        # float, NDWI (s2) or VV dB (s1)
    valid: np.ndarray         # bool, cloud-free pixels with data
    pixel_area_m2: float
    synthetic: bool = False
    transform: object = None  # affine transform of the raster, needed to place the reservoir outline
    crs: str | None = None

    @property
    def water_is_high(self) -> bool:
        return self.sensor == "s2"


@dataclass(frozen=True)
class Extent:
    area_km2: float | None
    valid_fraction: float     # cloud-free share of the reservoir zone (of the box without a zone)
    threshold: float | None
    usable: bool
    reason: str


@dataclass
class Zone:
    """Where water is counted (`count`) and which pixels choose the threshold (`sample`)."""
    count: np.ndarray
    sample: np.ndarray


def otsu_threshold(values: np.ndarray) -> float:
    """Threshold that maximises the between-class variance of a 1-D sample."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        raise ValueError("no finite values")
    lo, hi = float(v.min()), float(v.max())
    if lo == hi:
        return lo
    hist, edges = np.histogram(v, bins=OTSU_BINS, range=(lo, hi))
    centers = (edges[:-1] + edges[1:]) / 2
    w0 = np.cumsum(hist)
    w1 = w0[-1] - w0
    s0 = np.cumsum(hist * centers)
    m0 = s0 / np.where(w0 > 0, w0, 1)
    m1 = (s0[-1] - s0) / np.where(w1 > 0, w1, 1)
    between = w0 * w1 * (m0 - m1) ** 2
    return float(edges[1:][int(np.argmax(between))])


def dilate(mask: np.ndarray, pixels: int) -> np.ndarray:
    """Grow a mask by `pixels` steps along rows and columns (city-block distance)."""
    out = mask.copy()
    for _ in range(pixels):
        g = out.copy()
        g[1:, :] |= out[:-1, :]
        g[:-1, :] |= out[1:, :]
        g[:, 1:] |= out[:, :-1]
        g[:, :-1] |= out[:, 1:]
        out = g
    return out


def reservoir_zone(index: WaterIndex, outline: dict, buffer_m: float, shore_m: float) -> Zone:
    """Rasterise the reservoir outline (GeoJSON geometry, WGS84) on the scene grid."""
    from rasterio.features import rasterize
    from rasterio.warp import transform_geom

    if index.transform is None or index.crs is None:
        raise ValueError("the scene raster has no georeference, the reservoir outline cannot be placed")
    geom = transform_geom("EPSG:4326", index.crs, outline)
    lake = rasterize([(geom, 1)], out_shape=index.values.shape, transform=index.transform,
                     dtype="uint8").astype(bool)
    if not lake.any():
        raise ValueError("the reservoir outline does not overlap the scene raster")
    step = abs(index.transform.a)
    count = dilate(lake, int(round(buffer_m / step)))
    sample = dilate(count, int(round(shore_m / step)))
    return Zone(count=count, sample=sample)


def water_mask(index: WaterIndex, sample: np.ndarray | None = None) -> tuple[np.ndarray, float]:
    pick = index.valid if sample is None else index.valid & sample
    t = otsu_threshold(index.values[pick])
    water = index.values > t if index.water_is_high else index.values <= t
    return water & index.valid, t


def reservoir_extent(index: WaterIndex, min_valid_fraction: float, zone: Zone | None = None) -> Extent:
    """Water area inside the zone. Without a zone the whole box counts (survey over a bare box)."""
    where = "reservoir" if zone is not None else "reservoir box"
    area_mask = zone.count if zone is not None else np.ones_like(index.valid)
    total = int(area_mask.sum())
    n_valid = int((index.valid & area_mask).sum())
    frac = n_valid / total if total else 0.0
    sample = zone.sample if zone is not None else None
    n_sample = int((index.valid & (sample if sample is not None else True)).sum())
    if n_valid == 0 or frac < min_valid_fraction:
        return Extent(None, frac, None, False,
                      f"only {frac:.0%} of the {where} is cloud-free with data, "
                      f"below the required {min_valid_fraction:.0%}")
    if n_sample < MIN_SAMPLE:
        return Extent(None, frac, None, False,
                      f"only {n_sample} clear pixels around the {where}, too few to find the water threshold")
    water, t = water_mask(index, sample)
    area = float((water & area_mask).sum()) * index.pixel_area_m2 / 1e6
    return Extent(area, frac, t, True, "ok")
