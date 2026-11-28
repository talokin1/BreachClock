"""Tests of the damage assessment on synthetic rasters and footprints (labelled synthetic)."""
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
from rasterio.transform import from_origin
from shapely.geometry import Point, box

from damage.assess import building_flags, grow, label_units
from damage.cems import pick_product
from damage.detect import combine, s1_flags, s2_flags
from damage.sentinel import grid, request_body
from damage.validate import blocks, by_grade, scores

RULES = {"s2_vegetation_loss": 0.2, "s2_new_water": 0.0, "s1_darkening_db": -3.0, "s1_water_db": -15.0,
         "s1_brightening_db": 3.0}
CRS = "EPSG:32633"
T = from_origin(500000, 5600000, 10, 10)      # synthetic 10 m grid, top left corner


def bands(red, nir, green):
    shape = (2, 2)
    return {"B04": np.full(shape, red, np.float32), "B08": np.full(shape, nir, np.float32),
            "B03": np.full(shape, green, np.float32)}


def test_vegetation_loss_needs_the_full_drop():
    valid = np.ones((2, 2), bool)
    grass = bands(0.04, 0.40, 0.08)               # NDVI 0.82
    mud = bands(0.10, 0.20, 0.10)                 # NDVI 0.33
    slight = bands(0.05, 0.35, 0.08)              # NDVI 0.75
    assert s2_flags(grass, mud, valid, RULES)["s2_vegetation_loss"].all()
    assert not s2_flags(grass, slight, valid, RULES)["s2_vegetation_loss"].any()


def test_new_water_only_where_it_was_dry_before():
    valid = np.ones((2, 2), bool)
    land, water = bands(0.05, 0.30, 0.08), bands(0.03, 0.02, 0.06)
    f = s2_flags(land, water, valid, RULES)
    assert f["s2_new_water"].all()
    assert not s2_flags(water, water, valid, RULES)["s2_new_water"].any()


def test_invalid_pixels_are_never_flagged():
    valid = np.zeros((2, 2), bool)
    f = s2_flags(bands(0.04, 0.4, 0.08), bands(0.1, 0.2, 0.1), valid, RULES)
    assert not f["s2_vegetation_loss"].any()


def test_radar_darkening_needs_a_water_level_backscatter():
    valid = np.ones(3, bool)
    pre = np.array([-8.0, -8.0, -12.0])
    post = np.array([-20.0, -11.5, -15.5])        # water, darker field, darker but not water-like
    f = s1_flags(pre, post, valid, RULES)
    assert f["s1_darkening_db"].tolist() == [True, False, True]
    assert s1_flags(np.array([-10.0]), np.array([-6.0]), np.ones(1, bool), RULES)["s1_brightening_db"].all()


def test_combine_is_a_union():
    a, b = np.array([True, False, False]), np.array([False, False, True])
    assert combine({"a": a, "b": b}, ["a", "b"]).tolist() == [True, False, True]
    with pytest.raises(ValueError):
        combine({}, [])


def test_grow_includes_diagonals():
    m = np.zeros((5, 5), bool)
    m[2, 2] = True
    assert grow(m, 1).sum() == 9


def test_building_is_flagged_by_a_pixel_within_the_ring_only():
    flag = np.zeros((20, 20), bool)
    flag[5, 5] = True                             # pixel x 500050-500060, y 5599940-5599950
    near = box(500062, 5599940, 500072, 5599950)  # 2 m east of the flagged pixel
    far = box(500100, 5599940, 500110, 5599950)   # 40 m east
    units = gpd.GeoDataFrame(geometry=[near, far], crs=CRS)
    assert building_flags(units, flag, T, ring_m=10).tolist() == [True, False]
    assert building_flags(units, flag, T, ring_m=0).tolist() == [False, False]


def test_tiny_building_overwritten_in_rasterising_is_tested_at_its_centre():
    flag = np.zeros((20, 20), bool)
    flag[5, 5] = True
    big = box(500040, 5599930, 500070, 5599960)
    tiny = box(500052, 5599942, 500054, 5599944)  # inside a pixel the big one also covers
    units = gpd.GeoDataFrame(geometry=[tiny, big], crs=CRS)
    assert building_flags(units, flag, T, ring_m=0).tolist() == [True, True]


def test_reference_point_marks_the_nearest_footprint_with_the_worst_grade():
    b = gpd.GeoDataFrame(geometry=[box(0, 0, 10, 10), box(100, 0, 110, 10)], crs=CRS)
    p = gpd.GeoDataFrame({"grade": ["Possibly damaged", "Destroyed", "Damaged"]},
                         geometry=[Point(5, 5), Point(12, 5), Point(300, 300)], crs=CRS)
    u = label_units(b, p, match_m=10)
    assert u["grade"].tolist()[:2] == ["Destroyed", ""]
    assert u["affected"].tolist() == [True, False, True]
    assert u["source"].tolist()[2] == "reference_only"      # no footprint within 10 m


def test_scores():
    s = scores([True, True, False, False], [True, False, True, False])
    assert (s["hits"], s["misses"], s["false_alarms"], s["correct_negatives"]) == (1, 1, 1, 1)
    assert s["POD"] == 0.5 and s["FAR"] == 0.5 and s["CSI"] == round(1 / 3, 4)
    assert scores([False], [False])["POD"] is None


def test_by_grade_and_blocks():
    g = by_grade(["Destroyed", "Damaged", "", ""], [True, False, True, False])
    assert g["Destroyed"]["rate"] == 1.0 and g["not affected"] == {"n": 2, "flagged": 1, "rate": 0.5}
    # two units in one 100 m cell, one in another
    s = blocks([10, 20, 150], [10, 20, 10], [True, False, False], [False, True, False], 100)
    assert s["n"] == 2 and s["hits"] == 1 and s["correct_negatives"] == 1


def test_monitoring_product_replaces_the_first_grading():
    dirs = [Path("EMSR756_AOI19_GRA_PRODUCT_v1"), Path("EMSR756_AOI19_GRA_MONIT01_v1")]
    assert pick_product(dirs, True).name.endswith("MONIT01_v1")
    assert pick_product(dirs, False).name.endswith("PRODUCT_v1")


def test_grid_is_snapped_and_padded():
    (x0, y0, x1, y1), w, h = grid((500003, 5600007, 500995, 5600492), 10, pad_m=100)
    assert (x0, y0, x1, y1) == (499900, 5599900, 501100, 5600600)
    assert (w, h) == (120, 70)


def test_radar_request_keeps_one_track_and_terrain_correction():
    body = request_body("s1", "2024-09-15", (0, 0, 10, 10), 32633, 1, 1, "descending")
    d = body["input"]["data"][0]
    assert d["dataFilter"]["orbitDirection"] == "DESCENDING"
    assert d["processing"]["backCoeff"] == "GAMMA0_TERRAIN"
    assert d["dataFilter"]["timeRange"] == {"from": "2024-09-15T00:00:00Z", "to": "2024-09-15T23:59:59Z"}


def test_sentinel2_mask_band_is_read_before_scaling(tmp_path):
    """A clear pixel (mask 1) must stay valid after reflectance is divided by 10000."""
    import rasterio
    from damage.__main__ import read_s2
    path = tmp_path / "s2.tif"
    data = np.zeros((6, 2, 2), np.uint16)
    data[:5] = 1000
    data[5] = [[1, 0], [1, 1]]
    with rasterio.open(path, "w", driver="GTiff", width=2, height=2, count=6, dtype="uint16",
                       crs=CRS, transform=T) as ds:
        ds.write(data)
    bands_, valid, _, _ = read_s2(path)
    assert valid.tolist() == [[True, False], [True, True]]
    assert bands_["B04"][0, 0] == pytest.approx(0.1)


def test_radar_change_relative_to_the_area_removes_a_uniform_wetting():
    valid = np.ones(5, bool)
    pre = np.full(5, -10.0)
    post = np.array([-7.5, -7.5, -7.5, -7.5, -4.0])      # whole area +2.5 dB, one pixel +6 dB
    fixed = s1_flags(pre, post, valid, RULES)["s1_brightening_db"]
    relative = s1_flags(pre, post, valid, {**RULES, "s1_relative_to_area_median": True})["s1_brightening_db"]
    assert fixed.sum() == 1 and relative.tolist() == [False, False, False, False, True]
    wet = np.full(5, -7.0)                                 # +3 dB everywhere: no single pixel stands out
    assert s1_flags(pre, wet, valid, RULES)["s1_brightening_db"].all()
    assert not s1_flags(pre, wet, valid, {**RULES, "s1_relative_to_area_median": True})["s1_brightening_db"].any()


def test_height_above_the_nearest_waterway():
    from shapely.geometry import LineString
    from damage.terrain import height_above_waterway
    dem = np.tile(np.arange(10, dtype=np.float32) * 5.0, (10, 1))   # rises 5 m per 10 m pixel eastwards
    river = LineString([(500005, 5599995), (500005, 5599905)])     # along the westernmost column
    h = height_above_waterway(dem, T, [river])
    assert h[:, 0].tolist() == [0.0] * 10
    assert h[5, 3] == 15.0 and h[5, 4] == 20.0


def test_pre_event_median_uses_only_clear_observations():
    from damage.detect import median_indices
    grass, cloud = bands(0.04, 0.40, 0.08), bands(0.30, 0.32, 0.30)    # cloud: bright, NDVI near 0
    clear, masked = np.ones((2, 2), bool), np.zeros((2, 2), bool)
    nd, nw, any_clear = median_indices([(cloud, masked), (grass, clear), (grass, clear)])
    assert np.allclose(nd, (0.40 - 0.04) / 0.44) and any_clear.all()
    nd, _, any_clear = median_indices([(cloud, masked)])
    assert np.isnan(nd).all() and not any_clear.any()
