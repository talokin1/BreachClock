"""The water raster the page plays back in time."""

from __future__ import annotations

import numpy as np
import pytest

from routing.closure import Grid
from routing.water import MAX_MINUTE, arrival_minutes, write_water_overlay

# A small patch of the Kherson left bank, in the local UTM zone.
GRID = Grid(x0=453_950.0, y0=5_185_290.0, res_m=100.0, n_rows=20, n_cols=30)


def test_arrival_is_rounded_to_minutes_and_never_is_kept_missing():
    arrival = np.array([[0.0, 59.0, 3600.0], [np.nan, np.inf, 7200.0]])

    minutes = arrival_minutes(arrival)

    assert minutes[0].tolist() == [0.0, 1.0, 60.0]
    assert np.isnan(minutes[1, 0]) and np.isnan(minutes[1, 1])
    assert minutes[1, 2] == 120.0


def test_very_late_water_is_clipped_to_what_the_encoding_holds():
    minutes = arrival_minutes(np.array([[MAX_MINUTE * 61.0]]))
    assert minutes[0, 0] == MAX_MINUTE


def test_the_png_carries_the_minute_of_every_pixel(tmp_path):
    """The page decodes minute = R * 256 + G, so the encoding has to survive the file."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.image as mpimg

    arrival = np.full((GRID.n_rows, GRID.n_cols), np.nan)
    arrival[5, :10] = 600.0  # ten minutes
    arrival[6, :10] = 100 * 60.0  # over the one byte boundary on purpose

    meta = write_water_overlay(tmp_path, GRID, arrival, utm_zone=36, north=True)
    image = np.round(mpimg.imread(tmp_path / meta["file"]) * 255).astype(int)
    minute = image[..., 0] * 256 + image[..., 1]
    wet = image[..., 3] > 0

    assert (tmp_path / "water.png").exists()
    assert wet.sum() > 0
    assert set(minute[wet].tolist()) == {10, 100}
    assert meta["max_minute"] == 100


def test_the_bounds_are_longitude_and_latitude_the_right_way_round(tmp_path):
    arrival = np.full((GRID.n_rows, GRID.n_cols), 600.0)

    meta = write_water_overlay(tmp_path, GRID, arrival, utm_zone=36, north=True)
    (south, west), (north, east) = meta["bounds"]

    assert south < north and west < east
    assert 46.0 < south < 47.5 and 32.0 < west < 34.0
    assert meta["pixels"][0] > 0 and meta["pixels"][1] > 0


def test_water_that_never_arrives_is_transparent(tmp_path):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.image as mpimg

    arrival = np.full((GRID.n_rows, GRID.n_cols), np.nan)
    arrival[0, 0] = 60.0

    meta = write_water_overlay(tmp_path, GRID, arrival, utm_zone=36, north=True)
    image = np.round(mpimg.imread(tmp_path / meta["file"]) * 255).astype(int)

    assert (image[..., 3] > 0).sum() >= 1
    assert (image[..., 3] == 0).sum() > 0
