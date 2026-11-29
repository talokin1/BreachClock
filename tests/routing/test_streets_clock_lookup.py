"""Tests for street level deadlines, the wall clock, point lookup and the F-09 metric."""

from __future__ import annotations

import numpy as np
import pytest

from routing.clock import format_local, format_offset, local_time
from routing.closure import Grid
from routing.graph import build_graph, nearest_node, node_streets
from routing.ranking import (
    deadline_grid,
    labels_from_centres,
    people_before_deadline,
    people_before_threshold,
)
from routing.streets import street_deadlines, via_street

GRID = Grid(x0=50.0, y0=-50.0, res_m=100.0, n_rows=10, n_cols=10)


def small_graph():
    rows = [
        {"edge_id": "a", "u": 0, "v": 1, "length_m": 100.0, "travel_time_s": 60.0, "name": "Short Lane"},
        {"edge_id": "b", "u": 1, "v": 2, "length_m": 900.0, "travel_time_s": 90.0, "name": "Long Highway"},
        {"edge_id": "c", "u": 2, "v": 3, "length_m": 50.0, "travel_time_s": 30.0, "name": ""},
    ]
    return build_graph([0, 1, 2, 3], [0, 1, 2, 3], [0, 0, 0, 0], rows, x=[0, 100, 1000, 1050], y=[0, 0, 0, 0])


def test_street_deadline_is_a_conservative_percentile():
    streets = ["Main St"] * 10 + ["Side St"]
    deadlines = np.array(list(np.arange(10) * 600.0) + [100.0])

    rows = street_deadlines(streets, deadlines, percentile=10)
    main = next(r for r in rows if r["street"] == "Main St")

    assert main["n_nodes"] == 10
    assert main["deadline_earliest_s"] == 0.0
    assert main["deadline_latest_s"] == 5400.0
    assert main["deadline_s"] == pytest.approx(np.percentile(np.arange(10) * 600.0, 10))
    # Side St has a single node at 100 s, so it is the street that closes first.
    assert [r["street"] for r in rows] == ["Side St", "Main St"]


def test_street_table_skips_unnamed_nodes_and_nodes_without_a_deadline():
    rows = street_deadlines(["", "Main St", "Main St"], np.array([10.0, np.inf, 600.0]), percentile=50)
    assert len(rows) == 1 and rows[0]["n_nodes"] == 1
    with pytest.raises(ValueError):
        street_deadlines(["Main St"], np.array([1.0]), percentile=None)


def test_via_names_the_road_that_carries_most_of_the_route():
    graph = small_graph()
    assert via_street(graph, [0, 1, 2]) == "Long Highway"
    assert via_street(graph, [2]) == ""


def test_node_streets_assigns_a_name_to_every_connected_node():
    graph = small_graph()
    assert node_streets(graph) == ["Short Lane", "Short Lane", "Long Highway", ""]


def test_nearest_node_snaps_a_point_to_the_graph():
    """AC-05.5: a point in the flood zone, not a node id, is what a person has."""
    graph = small_graph()
    assert nearest_node(graph, 90.0, 10.0) == 1
    assert nearest_node(graph, 1040.0, 0.0) == 3
    assert nearest_node(graph, 0.5, 0.0, projected=False) == 0


def test_offset_and_wall_clock_formats():
    assert format_offset(6540) == "T+1:49"
    assert format_offset(None) == "no limit"
    assert format_offset(0) == "T+0:00"
    # Kakhovka: the breach was 06.06.2023 02:50 Kyiv, which is 05.06 23:50 UTC.
    assert format_local("2023-06-05T23:50:00", 0, "Europe/Kyiv") == "06.06 02:50"
    assert format_local("2023-06-05T23:50:00", 3600, "Europe/Kyiv") == "06.06 03:50"
    assert format_local("2023-06-05T23:50:00", None, "Europe/Kyiv") == "no limit"
    # A missing time read out of a table arrives as NaN, which means the same thing.
    assert format_offset(float("nan")) == "no limit"
    assert format_local("2023-06-05T23:50:00", float("nan"), "Europe/Kyiv") == "no limit"
    assert local_time("2023-06-05T23:50:00", 0, "Europe/Kyiv").utcoffset().total_seconds() == 3 * 3600


def test_labels_from_centres_and_the_nearer_centre_wins():
    labels, names = labels_from_centres(
        GRID, [("West", 150.0, -150.0), ("East", 850.0, -850.0)], radius_m=250.0
    )
    assert names == {1: "West", 2: "East"}
    assert labels[1, 1] == 1 and labels[8, 8] == 2 and labels[5, 5] == 0
    with pytest.raises(ValueError):
        labels_from_centres(GRID, [("West", 0.0, 0.0)], radius_m=None)


def test_deadline_grid_spreads_node_deadlines_and_keeps_the_earliest():
    x = np.array([250.0, 450.0])
    y = np.array([-250.0, -250.0])
    deadline = np.array([1800.0, 600.0])

    grid = deadline_grid(GRID, x, y, deadline, max_distance_m=100.0)

    assert grid[2, 2] == 1800.0
    assert grid[2, 4] == 600.0
    assert grid[2, 3] == 600.0  # between two nodes the earlier deadline wins
    assert np.isnan(grid[8, 8])  # no road node in reach


def test_infinite_deadlines_do_not_reach_the_grid():
    grid = deadline_grid(GRID, np.array([250.0]), np.array([-250.0]), np.array([np.inf]), 200.0)
    assert np.isnan(grid).all()


def test_f09_counts_people_by_deadline_not_by_water():
    """The product claim: the road out closes before the water reaches the door."""
    population = np.zeros((10, 10))
    population[2, 2] = 100.0
    arrival = np.full((10, 10), 20_000.0)  # water arrives late everywhere
    deadlines = deadline_grid(GRID, np.array([250.0]), np.array([-250.0]), np.array([1200.0]), 0.0)

    assert people_before_threshold(population, arrival, threshold_s=3600.0) == 0.0
    assert people_before_deadline(population, deadlines, threshold_s=3600.0) == 100.0
    with pytest.raises(ValueError):
        people_before_deadline(population, deadlines, threshold_s=None)
    with pytest.raises(ValueError):
        people_before_deadline(population, np.zeros((2, 2)), threshold_s=1.0)
