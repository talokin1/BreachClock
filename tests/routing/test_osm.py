"""Tests for the OpenStreetMap loader: which roads enter the graph and how they are split."""

from __future__ import annotations

import json

import numpy as np
import pytest

from routing.osm import graph_from_overpass, load_overpass, to_utm

SPEEDS = {"trunk": 50, "residential": 15, "secondary": 35}


def payload(*ways, nodes=None):
    nodes = nodes or {
        1: (32.700, 46.600),
        2: (32.701, 46.600),
        3: (32.702, 46.600),
        4: (32.703, 46.600),
    }
    elements = [{"type": "node", "id": i, "lon": lon, "lat": lat} for i, (lon, lat) in nodes.items()]
    return {"elements": elements + list(ways)}


def way(way_id, node_ids, **tags):
    return {"type": "way", "id": way_id, "nodes": list(node_ids), "tags": tags}


def test_a_way_becomes_one_edge_per_segment():
    data = payload(way(10, [1, 2, 3], highway="residential", name="Richna Street"))
    graph, geometries, summary = graph_from_overpass(data, SPEEDS)

    assert graph.n_nodes == 3
    assert graph.n_edges == 2
    assert len(geometries) == 2
    assert all(g.shape == (2, 2) for g in geometries)
    assert {e.name for e in graph.edges} == {"Richna Street"}
    assert summary["ways_read"] == 1


def test_roads_closed_to_cars_are_dropped():
    """This is how the destroyed Antonivskyi and Darivskyi bridges leave the graph."""
    data = payload(
        way(10, [1, 2], highway="trunk", name="open"),
        way(11, [2, 3], highway="trunk", name="blocked", access="no"),
        way(12, [3, 4], highway="trunk", name="private", motor_vehicle="private"),
    )
    graph, _, summary = graph_from_overpass(data, SPEEDS)

    assert {e.name for e in graph.edges} == {"open"}
    assert summary["ways_dropped_closed_to_cars"] == 2

    kept, _, _ = graph_from_overpass(data, SPEEDS, drop_car_blocked=False)
    assert kept.n_edges == 3


def test_a_class_without_a_configured_speed_is_dropped_not_guessed():
    data = payload(way(10, [1, 2], highway="service"), way(11, [2, 3], highway="trunk"))
    graph, _, summary = graph_from_overpass(data, SPEEDS)

    assert graph.n_edges == 1
    assert summary["ways_dropped_unknown_highway_class"] == 1


def test_link_roads_take_the_speed_of_their_class():
    data = payload(way(10, [1, 2], highway="trunk_link"))
    graph, _, _ = graph_from_overpass(data, SPEEDS)
    assert graph.edges[0].highway == "trunk"


def test_oneway_is_ignored_by_default_and_honoured_on_request():
    data = payload(way(10, [1, 2], highway="residential", oneway="yes"))

    ignored, _, _ = graph_from_overpass(data, SPEEDS, ignore_oneway=True)
    honoured, _, _ = graph_from_overpass(data, SPEEDS, ignore_oneway=False)

    assert ignored.edges[0].oneway is False
    assert honoured.edges[0].oneway is True
    # With one-way honoured the reverse direction disappears from the search.
    assert len(ignored.reverse_adjacency()[0]) == 1
    assert len(honoured.reverse_adjacency()[0]) == 0


def test_bridges_and_missing_names_are_recorded():
    data = payload(way(10, [1, 2], highway="secondary", bridge="yes", ref="M-14"))
    graph, _, _ = graph_from_overpass(data, SPEEDS)

    assert graph.edges[0].bridge is True
    assert graph.edges[0].name == "M-14"  # the reference number stands in for a name


def test_ways_without_usable_geometry_are_counted_and_skipped():
    data = payload(way(10, [1, 999], highway="trunk"))
    graph, _, summary = graph_from_overpass(data, SPEEDS)

    assert graph.n_edges == 0
    assert summary["ways_dropped_without_geometry"] == 1


def test_lengths_and_travel_times_are_metric_and_positive():
    data = payload(way(10, [1, 2], highway="trunk"))
    graph, _, summary = graph_from_overpass(data, SPEEDS)
    edge = graph.edges[0]

    # 0.001 degrees of longitude at this latitude is about 77 m.
    assert 60.0 < edge.length_m < 100.0
    assert edge.travel_time_s == pytest.approx(edge.length_m / (50 * 1000 / 3600))
    assert summary["total_length_km"] > 0
    assert summary["utm_zone"] == 36 and summary["northern_hemisphere"] is True


def test_projection_is_metric_and_locally_consistent():
    """One hundredth of a degree of latitude is about 1.11 km anywhere."""
    x, y, zone, north = to_utm(np.array([32.70, 32.70]), np.array([46.60, 46.61]))
    assert zone == 36 and north is True
    assert 1100.0 < abs(y[1] - y[0]) < 1120.0
    assert abs(x[1] - x[0]) < 20.0


def test_the_file_on_disk_is_read_as_data(tmp_path):
    path = tmp_path / "roads.json"
    path.write_text(json.dumps(payload(way(10, [1, 2], highway="trunk"))))
    assert len(load_overpass(path)["elements"]) == 5
