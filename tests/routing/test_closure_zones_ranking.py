"""Tests for road closure from depth snapshots, zone classes and the settlement ranking."""

from __future__ import annotations

import numpy as np
import pytest

from routing.closure import Grid, closure_grid_from_depths, edge_closure_times, sample_points
from routing.ranking import people_before_threshold, rank_settlements
from routing.zones import CLASS_A, CLASS_B, CLASS_C, NO_ZONE, assign_zones

GRID = Grid(x0=0.0, y0=0.0, res_m=100.0, n_rows=3, n_cols=3)


def test_closure_grid_takes_the_first_crossing_and_interpolates():
    times = np.array([0.0, 3600.0, 7200.0])
    depth = np.zeros((3, 1, 3))
    depth[:, 0, 0] = [0.0, 0.0, 0.0]  # never wet
    depth[:, 0, 1] = [0.0, 0.5, 0.9]  # crosses 0.3 inside the first hour
    depth[:, 0, 2] = [0.4, 0.6, 0.8]  # already over the threshold at t = 0

    closure = closure_grid_from_depths(depth, times, threshold_m=0.3)

    assert np.isnan(closure[0, 0])
    assert closure[0, 1] == pytest.approx(3600.0 * 0.6)  # (0.3 - 0.0) / (0.5 - 0.0)
    assert closure[0, 2] == pytest.approx(0.0)


def test_closure_grid_rejects_bad_input():
    with pytest.raises(ValueError):
        closure_grid_from_depths(np.zeros((2, 2)), np.array([0.0, 1.0]), 0.3)
    with pytest.raises(ValueError):
        closure_grid_from_depths(np.zeros((2, 1, 1)), np.array([1.0, 0.0]), 0.3)
    with pytest.raises(ValueError):
        closure_grid_from_depths(np.zeros((2, 1, 1)), np.array([0.0, 1.0]), None)


def test_sample_points_covers_the_whole_line():
    pts = sample_points(np.array([[0.0, 0.0], [300.0, 0.0]]), step_m=50.0)
    assert len(pts) == 7
    assert pts[0].tolist() == [0.0, 0.0]
    assert pts[-1].tolist() == [300.0, 0.0]


def test_edge_closes_at_the_earliest_cell_it_runs_over():
    closure = np.full((3, 3), np.nan)
    closure[0, 0] = 9000.0
    closure[0, 1] = 1200.0  # the low point one cell away
    closure[0, 2] = 5000.0
    geometry = np.array([[0.0, 0.0], [200.0, 0.0]])

    t_close = edge_closure_times(GRID, closure, [geometry], sample_step_m=50.0)
    assert t_close[0] == pytest.approx(1200.0)


def test_ignored_cells_and_bridges_do_not_close_a_road():
    closure = np.full((3, 3), np.nan)
    closure[0, 1] = 1200.0
    geometry = np.array([[0.0, 0.0], [200.0, 0.0]])

    ignore = np.zeros((3, 3), dtype=bool)
    ignore[0, 1] = True  # permanent water under a bridge, invisible on a 100 m grid
    assert np.isnan(edge_closure_times(GRID, closure, [geometry], 50.0, ignore_mask=ignore)[0])

    bridge = np.array([True])
    assert np.isnan(edge_closure_times(GRID, closure, [geometry], 50.0, bridge=bridge)[0])


def test_a_road_outside_the_model_domain_never_closes():
    closure = np.full((3, 3), 600.0)
    far = np.array([[10_000.0, 10_000.0], [10_200.0, 10_000.0]])
    assert np.isnan(edge_closure_times(GRID, closure, [far], 50.0)[0])


def test_zone_classes_follow_rule_7():
    flooded = np.array([True, True, False, False])
    has_route = np.array([True, False, True, True])
    near_flood = np.array([True, True, True, False])

    zones = assign_zones(flooded, has_route, near_flood)
    assert zones.tolist() == [CLASS_A, CLASS_B, CLASS_C, NO_ZONE]


def test_ac_05_6_ranking_sums_population_below_the_threshold():
    population = np.array([[100.0, 200.0], [300.0, 400.0]])
    arrival = np.array([[600.0, 7200.0], [1800.0, np.nan]])

    assert people_before_threshold(population, arrival, threshold_s=3600.0) == pytest.approx(400.0)
    assert people_before_threshold(population, arrival, threshold_s=10_000.0) == pytest.approx(600.0)
    with pytest.raises(ValueError):
        people_before_threshold(population, arrival, threshold_s=None)


def test_ranking_orders_settlements_by_people_at_risk():
    population = np.array([[10.0, 500.0], [90.0, 5.0]])
    arrival = np.array([[100.0, 100.0], [100.0, 100.0]])
    labels = np.array([[1, 2], [1, 2]])

    rows = rank_settlements(population, arrival, labels, {1: "Oleshky", 2: "Hola Prystan"}, 3600.0)
    assert [r["settlement"] for r in rows] == ["Hola Prystan", "Oleshky"]
    assert rows[0]["people_before_threshold"] == pytest.approx(505.0)
    assert rows[0]["rank"] == 1


def test_vectorised_and_loop_closure_agree():
    """The fast path for straight segments must give exactly what the loop gives."""
    from routing.closure import _edge_closure_times_loop

    rng = np.random.default_rng(7)
    grid = Grid(x0=0.0, y0=0.0, res_m=100.0, n_rows=40, n_cols=40)
    closure = np.where(rng.random((40, 40)) < 0.3, np.nan, rng.uniform(0, 20_000, (40, 40)))
    geometries = [
        np.array([[rng.uniform(-500, 4500), rng.uniform(-4500, 500)],
                  [rng.uniform(-500, 4500), rng.uniform(-4500, 500)]])
        for _ in range(300)
    ]
    ignore = rng.random((40, 40)) < 0.1
    bridge = rng.random(len(geometries)) < 0.1

    fast = edge_closure_times(grid, closure, geometries, 50.0, ignore_mask=ignore, bridge=bridge)
    slow = _edge_closure_times_loop(grid, closure, geometries, 50.0, ignore, bridge)

    assert np.array_equal(np.isnan(fast), np.isnan(slow))
    assert np.allclose(fast[~np.isnan(fast)], slow[~np.isnan(slow)])


def test_polylines_still_work():
    """A road given as a polyline takes the loop and is sampled along every part of it."""
    closure = np.full((3, 3), np.nan)
    closure[1, 1] = 900.0
    polyline = np.array([[0.0, 0.0], [100.0, 0.0], [100.0, -100.0]])

    assert edge_closure_times(GRID, closure, [polyline], 25.0)[0] == pytest.approx(900.0)
