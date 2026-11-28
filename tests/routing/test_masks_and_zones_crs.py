"""Tests for the cells that must not close a road, and for the frame zone polygons live in."""

from __future__ import annotations

import numpy as np
import pytest

from routing.closure import Grid, edge_closure_times
from routing.graph import build_graph
from routing.masks import artefact_mask, distance_to_point, ignore_mask, permanent_water_mask
from routing.osm import from_utm, to_utm
from routing.plan import build_plan

GRID = Grid(x0=0.0, y0=0.0, res_m=100.0, n_rows=11, n_cols=11)


def test_distance_and_artefact_rings():
    dist = distance_to_point(GRID, 0.0, 0.0)
    assert dist[0, 0] == 0.0
    assert dist[0, 10] == pytest.approx(1000.0)

    near = artefact_mask(GRID, 0.0, 0.0, exclude_within_m=250.0)
    far = artefact_mask(GRID, 0.0, 0.0, exclude_beyond_m=500.0)

    assert near[0, 0] and not near[0, 5]
    assert far[0, 10] and not far[0, 3]


def test_no_artefact_distances_means_the_model_is_trusted_everywhere():
    """A claim someone has to make, so an empty mask is the honest default."""
    assert not artefact_mask(GRID, 0.0, 0.0).any()


def test_permanent_water_needs_a_source_and_combines_layers():
    first_snapshot = np.array([[0.4, 0.0], [0.0, 0.0]])
    reservoir = np.array([[False, False], [False, True]])

    mask = permanent_water_mask(depth_at_start=first_snapshot, reservoir_mask=reservoir)
    assert mask.tolist() == [[True, False], [False, True]]

    with pytest.raises(ValueError):
        permanent_water_mask()
    with pytest.raises(ValueError):
        permanent_water_mask(depth_at_start=first_snapshot, reservoir_mask=np.zeros((3, 3), bool))


def test_ignore_mask_combines_or_returns_nothing():
    a = np.array([[True, False]])
    b = np.array([[False, True]])
    assert ignore_mask(a, b).tolist() == [[True, True]]
    assert ignore_mask(None, None) is None
    with pytest.raises(ValueError):
        ignore_mask(a, np.zeros((2, 2), bool))


def test_a_bridge_stays_open_over_water_that_closes_the_road_beside_it():
    """On a 100 m grid the deck is invisible, so the bridge flag is what keeps it open."""
    closure = np.full((11, 11), 600.0)
    geometry = np.array([[0.0, 0.0], [300.0, 0.0]])

    without_flag = edge_closure_times(GRID, closure, [geometry], 50.0)
    with_flag = edge_closure_times(GRID, closure, [geometry], 50.0, bridge=np.array([True]))

    assert without_flag[0] == pytest.approx(600.0)
    assert np.isnan(with_flag[0])


def test_permanent_water_under_a_crossing_does_not_close_it():
    closure = np.full((11, 11), np.nan)
    closure[0, 1] = 120.0  # the river bed, wet from the first time step
    geometry = np.array([[0.0, 0.0], [200.0, 0.0]])
    river = np.zeros((11, 11), dtype=bool)
    river[0, 1] = True

    assert edge_closure_times(GRID, closure, [geometry], 50.0)[0] == pytest.approx(120.0)
    assert np.isnan(
        edge_closure_times(GRID, closure, [geometry], 50.0, ignore_mask=ignore_mask(river))[0]
    )


def small_graph_with_zones():
    rows = [{"edge_id": "a", "u": 0, "v": 1, "length_m": 100.0, "travel_time_s": 60.0, "name": "Main"}]
    x = [500_000.0, 500_100.0]
    y = [5_160_000.0, 5_160_000.0]
    graph = build_graph([0, 1], [32.7, 32.701], [46.6, 46.6], rows, x=x, y=y)
    return graph, np.array([600.0]), np.array([False, True])


def test_zone_polygons_use_the_grid_step_and_are_skipped_without_it():
    graph, t_close, safe = small_graph_with_zones()
    flooded = np.array([True, False])
    near = np.array([True, True])

    without = build_plan("d", graph, {"s": t_close}, safe, flooded, near, margin_s=0.0)
    with_cells = build_plan(
        "d", graph, {"s": t_close}, safe, flooded, near, margin_s=0.0, zone_cell_m=100.0
    )
    bigger = build_plan(
        "d", graph, {"s": t_close}, safe, flooded, near, margin_s=0.0, zone_cell_m=200.0
    )

    assert without.zones == []  # a polygon of the wrong cell size is worse than none
    assert [z["zone_class"] for z in with_cells.zones] == ["A", "C"]
    assert bigger.zones[0]["polygon"].area == pytest.approx(4 * with_cells.zones[0]["polygon"].area)


def test_zone_polygons_are_projected_back_to_lon_lat_when_asked():
    graph, t_close, safe = small_graph_with_zones()
    flooded = np.array([True, False])
    near = np.array([True, True])

    metric = build_plan("d", graph, {"s": t_close}, safe, flooded, near, margin_s=0.0, zone_cell_m=100.0)
    degrees = build_plan(
        "d", graph, {"s": t_close}, safe, flooded, near, margin_s=0.0, zone_cell_m=100.0,
        zones_to_lonlat=lambda x, y: from_utm(x, y, 36, True),
    )

    mx, my = metric.zones[0]["polygon"].exterior.coords[0]
    dx, dy = degrees.zones[0]["polygon"].exterior.coords[0]
    assert mx > 100_000 and my > 1_000_000
    assert 32.0 < dx < 33.5 and 46.0 < dy < 47.0
    assert metric.meta["zones_crs"] == "local metric frame of the dam"
    assert degrees.meta["zones_crs"] == "EPSG:4326"


def test_the_projection_round_trip_is_sub_millimetre():
    lon = np.array([32.70, 33.368, 12.0])
    lat = np.array([46.60, 46.778, 42.30])
    for i in range(len(lon)):
        x, y, zone, north = to_utm(lon[i : i + 1], lat[i : i + 1])
        back_lon, back_lat = from_utm(x, y, zone, north)
        assert abs(back_lon[0] - lon[i]) * 111_320 < 0.001
        assert abs(back_lat[0] - lat[i]) * 110_540 < 0.001
