"""Water mask and reservoir extent on synthetic scenes."""
import numpy as np
import pytest

from agents.water import WaterIndex, otsu_threshold, reservoir_extent, reservoir_zone
from conftest import GRID_CRS, GRID_PX, GRID_TRANSFORM, grid_rect


def _index(sensor, water_value, land_value, water_rows, n=50, valid=None):
    v = np.full((n, n), land_value, dtype=np.float32)
    v[:water_rows] = water_value
    v += np.random.default_rng(1).normal(0, 0.01 * abs(water_value - land_value), v.shape).astype(np.float32)
    return WaterIndex(sensor, v, np.ones((n, n), bool) if valid is None else valid, pixel_area_m2=100.0,
                      synthetic=True)


def test_otsu_separates_two_modes():
    rng = np.random.default_rng(0)
    sample = np.concatenate([rng.normal(-0.3, 0.05, 5000), rng.normal(0.5, 0.05, 2000)])
    assert -0.15 < otsu_threshold(sample) < 0.35


def test_s2_extent_counts_high_ndwi_as_water():
    ext = reservoir_extent(_index("s2", 0.5, -0.3, water_rows=20), min_valid_fraction=0.5)
    assert ext.usable
    assert abs(ext.area_km2 - 20 * 50 * 100 / 1e6) < 1e-9


def test_s1_extent_counts_low_backscatter_as_water():
    ext = reservoir_extent(_index("s1", -22.0, -8.0, water_rows=10), min_valid_fraction=0.5)
    assert abs(ext.area_km2 - 10 * 50 * 100 / 1e6) < 1e-9


def test_clouded_scene_is_unusable():
    valid = np.zeros((50, 50), bool)
    valid[:10] = True
    ext = reservoir_extent(_index("s2", 0.5, -0.3, 20, valid=valid), min_valid_fraction=0.5)
    assert not ext.usable and ext.area_km2 is None
    assert "20%" in ext.reason


def _georef_index(water_rows, valid=None, sensor="s1"):
    """SYNTHETIC radar scene on the fake reader's grid: water (-22 dB) in the given row ranges."""
    v = np.full((GRID_PX, GRID_PX), -8.0, dtype=np.float32)
    for r0, r1 in water_rows:
        v[r0:r1] = -22.0
    v += np.random.default_rng(2).normal(0, 0.1, v.shape).astype(np.float32)
    ok = np.ones_like(v, bool) if valid is None else valid
    return WaterIndex(sensor, v, ok, pixel_area_m2=100.0, synthetic=True, transform=GRID_TRANSFORM, crs=GRID_CRS)


def test_water_outside_the_reservoir_outline_is_not_counted():
    # lake in rows 0-19, a radar shadow that looks like water in rows 70-79
    index = _georef_index([(0, 20), (70, 80)])
    zone = reservoir_zone(index, grid_rect(0, 30), buffer_m=0, shore_m=100)
    ext = reservoir_extent(index, min_valid_fraction=0.97, zone=zone)
    assert ext.usable and ext.area_km2 == pytest.approx(20 * GRID_PX * 100 / 1e6, rel=0.06)
    whole_box = reservoir_extent(index, min_valid_fraction=0.97)
    assert whole_box.area_km2 == pytest.approx(30 * GRID_PX * 100 / 1e6, rel=0.01)


def test_clouds_count_only_over_the_reservoir():
    away = np.ones((GRID_PX, GRID_PX), bool)
    away[50:] = False                     # clouds over half of the box, none over the lake
    over = np.ones((GRID_PX, GRID_PX), bool)
    over[:10] = False                     # clouds over a third of the lake
    outline = grid_rect(0, 30)
    for valid, usable in ((away, True), (over, False)):
        index = _georef_index([(0, 20)], valid=valid)
        ext = reservoir_extent(index, 0.97, reservoir_zone(index, outline, buffer_m=0, shore_m=100))
        assert ext.usable is usable
    assert "of the reservoir is cloud-free" in ext.reason


def test_zone_margin_is_in_metres():
    index = _georef_index([(0, 20)])
    zone = reservoir_zone(index, grid_rect(0, 30), buffer_m=50, shore_m=200)
    rows = np.flatnonzero(zone.count.any(axis=1))
    assert rows.max() in (34, 35)          # 30 rows plus 5 pixels of 10 m
    assert np.flatnonzero(zone.sample.any(axis=1)).max() in (54, 55)


def test_threshold_is_chosen_near_the_lake_not_on_distant_shadows():
    """Distant slopes in half of the box (-16 dB) pull a box-wide threshold up, so wet shore inside the
    zone (-14 dB) would count as water. The threshold from the lake and its shore does not."""
    v = np.full((GRID_PX, GRID_PX), -8.0, dtype=np.float32)
    v[:20] = -22.0          # lake
    v[20:25] = -14.0        # wet shore inside the zone
    v[50:] = -16.0          # radar shadows far from the lake
    index = WaterIndex("s1", v, np.ones_like(v, bool), pixel_area_m2=100.0, synthetic=True,
                       transform=GRID_TRANSFORM, crs=GRID_CRS)
    zone = reservoir_zone(index, grid_rect(0, 30), buffer_m=0, shore_m=100)
    ext = reservoir_extent(index, 0.97, zone)
    assert ext.area_km2 == pytest.approx(20 * GRID_PX * 100 / 1e6, rel=0.06)
    zone.sample[:] = True   # the same count with a box-wide threshold
    assert reservoir_extent(index, 0.97, zone).area_km2 == pytest.approx(25 * GRID_PX * 100 / 1e6, rel=0.06)
