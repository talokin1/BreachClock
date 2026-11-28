"""Per-pixel change flags between a scene before and a scene after the flood.

Each rule compares the same pixel on the same orbit before and after. Thresholds come from
configs/damage_protocol.yaml and are passed in, so nothing here is tuned.
"""
from __future__ import annotations

import warnings

import numpy as np


def ratio(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Normalised difference (a - b) / (a + b), NaN where both are zero."""
    a, b = a.astype(np.float32), b.astype(np.float32)
    s = a + b
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(s != 0, (a - b) / s, np.nan)


def ndvi(red: np.ndarray, nir: np.ndarray) -> np.ndarray:
    return ratio(nir, red)


def ndwi(green: np.ndarray, nir: np.ndarray) -> np.ndarray:
    """McFeeters (1996): water is positive."""
    return ratio(green, nir)


def s2_flags(pre: dict, post: dict, valid: np.ndarray, rules: dict) -> dict[str, np.ndarray]:
    """pre and post hold reflectance bands B03, B04, B08 on one grid."""
    return s2_flags_from_indices(ndvi(pre["B04"], pre["B08"]), ndvi(post["B04"], post["B08"]),
                                 ndwi(pre["B03"], pre["B08"]), ndwi(post["B03"], post["B08"]), valid, rules)


def median_indices(scenes: list[tuple[dict, np.ndarray]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per-pixel median NDVI and NDWI over the clear observations of several scenes, and where at
    least one observation was clear."""
    nd = np.stack([np.where(v, ndvi(b["B04"], b["B08"]), np.nan) for b, v in scenes])
    nw = np.stack([np.where(v, ndwi(b["B03"], b["B08"]), np.nan) for b, v in scenes])
    any_clear = np.any([v for _, v in scenes], axis=0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)       # all-NaN pixels: never clear
        return np.nanmedian(nd, axis=0), np.nanmedian(nw, axis=0), any_clear


def s2_flags_from_indices(ndvi0, ndvi1, ndwi0, ndwi1, valid: np.ndarray, rules: dict) -> dict[str, np.ndarray]:
    with np.errstate(invalid="ignore"):
        veg = (ndvi0 - ndvi1) >= rules["s2_vegetation_loss"]
        water = (ndwi1 > rules["s2_new_water"]) & (ndwi0 <= rules["s2_new_water"])
    return {"s2_vegetation_loss": veg & valid, "s2_new_water": water & valid}


def s1_flags(vv_pre_db: np.ndarray, vv_post_db: np.ndarray, valid: np.ndarray, rules: dict) -> dict[str, np.ndarray]:
    """VV backscatter in dB on the same track before and after. With
    rules["s1_relative_to_area_median"] the change is taken relative to the median change of all valid
    pixels, so a shift of the whole area (wet soil after rain) does not count as flood."""
    d = vv_post_db - vv_pre_db
    if rules.get("s1_relative_to_area_median") and valid.any():
        d = d - float(np.nanmedian(d[valid]))
    with np.errstate(invalid="ignore"):
        dark = (d <= rules["s1_darkening_db"]) & (vv_post_db < rules["s1_water_db"])
        bright = d >= rules["s1_brightening_db"]
    return {"s1_darkening_db": dark & valid, "s1_brightening_db": bright & valid}


def combine(flags: dict[str, np.ndarray], names: list[str]) -> np.ndarray:
    out = None
    for n in names:
        out = flags[n].copy() if out is None else out | flags[n]
    if out is None:
        raise ValueError("no signals to combine")
    return out
