"""The water itself on the map.

The model gives, per cell, the moment water first arrives. Sending that to a browser as
polygons for every time step is megabytes; sending the raster once is not. So the arrival
time is written as a PNG where every pixel carries its own arrival minute, and the page
recolours it as the clock moves: pixels whose minute has passed are drawn as water, the rest
stay transparent.

Encoding, which the page has to match exactly:
    R = minute >> 8, G = minute & 255, B = 0, A = 255 where water ever arrives, 0 where never.

The raster is reprojected to longitude and latitude first, because an image on a map has to
line up with the map, and the model works in the local UTM zone of the dam.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .closure import Grid

MAX_MINUTE = 65535


def _source_transform(grid: Grid):
    from rasterio.transform import from_origin

    # Grid coordinates are cell centres, a raster transform starts at the corner.
    return from_origin(grid.x0 - grid.res_m / 2.0, grid.y0 + grid.res_m / 2.0, grid.res_m, grid.res_m)


def arrival_minutes(arrival_s: np.ndarray) -> np.ndarray:
    """Arrival time in whole minutes, with "never" as a missing value."""
    arrival = np.asarray(arrival_s, dtype=float)
    minutes = np.where(np.isfinite(arrival), np.round(arrival / 60.0), np.nan)
    return np.where(np.isfinite(minutes), np.clip(minutes, 0, MAX_MINUTE), np.nan)


def to_lonlat(grid: Grid, values: np.ndarray, utm_zone: int, north: bool = True):
    """Reproject a model raster to longitude and latitude. Returns the array and its bounds."""
    from rasterio.crs import CRS
    from rasterio.warp import Resampling, calculate_default_transform, reproject

    source_crs = CRS.from_epsg((32600 if north else 32700) + int(utm_zone))
    target_crs = CRS.from_epsg(4326)
    transform = _source_transform(grid)
    west, south = transform * (0, grid.n_rows)
    east, north_y = transform * (grid.n_cols, 0)

    # The default output resolution loses rows: on a Kakhovka sized grid it turned 412 rows
    # into 302, and a one cell wide strip of water can disappear with them. Ask for at least
    # as many pixels as the model has cells.
    from rasterio.warp import transform_bounds

    left_deg, bottom_deg, right_deg, top_deg = transform_bounds(
        source_crs, target_crs, west, south, east, north_y
    )
    resolution = (
        (right_deg - left_deg) / grid.n_cols,
        (top_deg - bottom_deg) / grid.n_rows,
    )
    dst_transform, width, height = calculate_default_transform(
        source_crs, target_crs, grid.n_cols, grid.n_rows, west, south, east, north_y,
        resolution=resolution,
    )
    out = np.full((height, width), np.nan, dtype="float32")
    reproject(
        source=np.asarray(values, dtype="float32"),
        destination=out,
        src_transform=transform,
        src_crs=source_crs,
        dst_transform=dst_transform,
        dst_crs=target_crs,
        src_nodata=np.nan,
        dst_nodata=np.nan,
        resampling=Resampling.nearest,
    )
    left, top = dst_transform * (0, 0)
    right, bottom = dst_transform * (width, height)
    return out, [[bottom, left], [top, right]]  # Leaflet wants [[south, west], [north, east]]


def write_mask_overlay(
    out_dir: Path | str,
    grid: Grid,
    mask: np.ndarray,
    colour: tuple[int, int, int, int],
    utm_zone: int,
    north: bool = True,
    name: str = "mask.png",
) -> dict:
    """Write a yes or no raster as a flat coloured PNG the map can lay over itself.

    Used for the safe zone, which does not change with the clock: one image, one colour, and
    the cells that are not in it stay transparent.
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.image as mpimg

    values = np.where(np.asarray(mask, dtype=bool), 1.0, np.nan)
    projected, bounds = to_lonlat(grid, values, utm_zone, north)
    inside = np.isfinite(projected)

    rgba = np.zeros((*projected.shape, 4), dtype=np.uint8)
    for channel in range(4):
        rgba[..., channel] = np.where(inside, colour[channel], 0).astype(np.uint8)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    mpimg.imsave(out / name, rgba)
    return {
        "file": name,
        "bounds": bounds,
        "cells": int(inside.sum()),
        "pixels": [int(projected.shape[0]), int(projected.shape[1])],
    }


def write_water_overlay(
    out_dir: Path | str,
    grid: Grid,
    arrival_s: np.ndarray,
    utm_zone: int,
    north: bool = True,
    name: str = "water.png",
) -> dict:
    """Write the arrival time raster as a PNG the page can recolour. Returns its metadata."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.image as mpimg

    minutes = arrival_minutes(arrival_s)
    projected, bounds = to_lonlat(grid, minutes, utm_zone, north)

    wet = np.isfinite(projected)
    value = np.where(wet, projected, 0).astype(np.uint16)
    rgba = np.zeros((*projected.shape, 4), dtype=np.uint8)
    rgba[..., 0] = (value >> 8).astype(np.uint8)
    rgba[..., 1] = (value & 255).astype(np.uint8)
    rgba[..., 3] = np.where(wet, 255, 0).astype(np.uint8)

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    mpimg.imsave(out / name, rgba)
    return {
        "file": name,
        "bounds": bounds,
        "encoding": "minute = R * 256 + G, alpha 0 where water never arrives",
        "max_minute": int(np.nanmax(minutes)) if wet.any() else 0,
        "pixels": [int(projected.shape[0]), int(projected.shape[1])],
    }
