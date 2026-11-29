"""The "no car" profile (F-12): a pedestrian network and a deadline of its own."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from routing.deadline import latest_departure
from routing.demo_real_roads import main as real_roads_run
from routing.graph import build_graph
from routing.osm import WALK_PROFILE, WALKABLE, graph_from_overpass

CAR_SPEEDS = {"trunk": 50, "residential": 15, "secondary": 35, "motorway": 60}
WALK_KMH = 5


def extract(*ways, n_nodes=8):
    elements = [
        {"type": "node", "id": i + 1, "lon": 32.70 + 0.002 * i, "lat": 46.60 + 0.001 * i}
        for i in range(n_nodes)
    ]
    return {"elements": elements + list(ways)}


def way(way_id, nodes, **tags):
    return {"type": "way", "id": way_id, "nodes": list(nodes), "tags": tags}


def test_the_walking_graph_keeps_paths_a_car_cannot_use():
    data = extract(
        way(10, [1, 2], highway="residential", name="Street"),
        way(11, [2, 3], highway="footway", name="Footpath"),
        way(12, [3, 4], highway="track", name="Field track"),
    )
    car, _, car_summary = graph_from_overpass(data, CAR_SPEEDS)
    walk, _, walk_summary = graph_from_overpass(
        data, CAR_SPEEDS, profile=WALK_PROFILE, walking_speed_kmh=WALK_KMH
    )

    assert {e.name for e in car.edges} == {"Street"}
    assert {e.name for e in walk.edges} == {"Street", "Footpath", "Field track"}
    assert car_summary["profile"] == "car" and walk_summary["profile"] == "walk"
    assert "footway" in WALKABLE and "motorway" not in WALKABLE


def test_a_motorway_is_not_a_pedestrian_route():
    data = extract(way(10, [1, 2], highway="motorway"), way(11, [2, 3], highway="residential"))
    walk, _, summary = graph_from_overpass(
        data, CAR_SPEEDS, profile=WALK_PROFILE, walking_speed_kmh=WALK_KMH
    )
    assert walk.n_edges == 1
    assert summary["ways_dropped_unknown_highway_class"] == 1


def test_foot_no_is_dropped_on_foot_and_kept_for_cars():
    data = extract(way(10, [1, 2], highway="residential", name="No pedestrians", foot="no"))
    car, _, _ = graph_from_overpass(data, CAR_SPEEDS)
    walk, _, summary = graph_from_overpass(
        data, CAR_SPEEDS, profile=WALK_PROFILE, walking_speed_kmh=WALK_KMH
    )

    assert car.n_edges == 1
    assert walk.n_edges == 0 and summary["ways_dropped_closed_to_cars"] == 1


def test_every_walking_edge_has_the_same_speed_and_one_way_does_not_apply():
    data = extract(
        way(10, [1, 2], highway="trunk", oneway="yes"),
        way(11, [2, 3], highway="footway"),
    )
    walk, _, _ = graph_from_overpass(
        data, CAR_SPEEDS, profile=WALK_PROFILE, walking_speed_kmh=WALK_KMH
    )

    for edge in walk.edges:
        assert edge.travel_time_s == pytest.approx(edge.length_m / (WALK_KMH * 1000 / 3600))
        assert edge.oneway is False


def test_the_walking_profile_refuses_to_guess_a_speed():
    data = extract(way(10, [1, 2], highway="residential"))
    with pytest.raises(ValueError):
        graph_from_overpass(data, CAR_SPEEDS, profile=WALK_PROFILE)
    with pytest.raises(ValueError):
        graph_from_overpass(data, CAR_SPEEDS, profile="bicycle")


def test_on_the_same_network_walking_is_never_later_than_driving():
    """Slower travel can only bring the deadline forward, never push it back."""
    rows = [
        {"edge_id": "a", "u": 0, "v": 1, "length_m": 600.0, "highway": "residential"},
        {"edge_id": "b", "u": 1, "v": 2, "length_m": 900.0, "highway": "residential"},
    ]
    safe = np.array([False, False, True])
    t_close = np.array([5400.0, 5400.0])

    by_car = build_graph([0, 1, 2], [0, 1, 2], [0, 0, 0], rows, speeds_kmh={"residential": 30})
    on_foot = build_graph([0, 1, 2], [0, 1, 2], [0, 0, 0], rows, speeds_kmh={"residential": 5})

    car = latest_departure(by_car, t_close, safe).deadline_s
    walk = latest_departure(on_foot, t_close, safe).deadline_s

    assert np.all(walk <= car + 1e-9)
    assert walk[0] < car[0]


def test_a_footpath_can_buy_a_pedestrian_time_a_driver_does_not_have():
    """A path only a pedestrian can use can leave them a later deadline than a driver.

    Home, a junction and high ground. The car has to follow the street through the junction,
    which the water closes early. The pedestrian can take a footpath straight to high ground,
    which closes later. Slower travel, but a route the car does not have.
    """
    street = [
        {"edge_id": "home-junction", "u": 0, "v": 1, "length_m": 300.0, "highway": "residential"},
        {"edge_id": "junction-high", "u": 1, "v": 2, "length_m": 300.0, "highway": "residential"},
    ]
    footpath = {"edge_id": "home-high-path", "u": 0, "v": 2, "length_m": 400.0, "highway": "footway"}
    safe = np.array([False, False, True])

    by_car = build_graph([0, 1, 2], [0, 1, 2], [0, 0, 0], street, speeds_kmh={"residential": 30})
    on_foot = build_graph(
        [0, 1, 2], [0, 1, 2], [0, 0, 0], street + [footpath], speeds_kmh={"residential": WALK_KMH, "footway": WALK_KMH}
    )

    # The street closes after half an hour, the footpath only after two hours.
    car_deadline = latest_departure(by_car, np.array([1800.0, 1800.0]), safe).deadline_s
    foot = latest_departure(on_foot, np.array([1800.0, 1800.0, 7200.0]), safe)

    # The car leaves 36 s before the street closes: that is how long it needs to clear the
    # junction, whose own deadline is the closure time.
    assert car_deadline[0] == pytest.approx(1800.0 - 300.0 / (30 * 1000 / 3600))
    # On foot the footpath is the whole route, so only its own closure binds.
    assert foot.deadline_s[0] == pytest.approx(7200.0)
    assert foot.deadline_s[0] > car_deadline[0]
    assert [on_foot.edges[k].edge_id for k in foot.route(0)] == ["home-high-path"]


@pytest.fixture(scope="module")
def walk_run(tmp_path_factory):
    """A street running west to east, water from the west, a footpath cutting south."""
    tmp = tmp_path_factory.mktemp("walk")
    elements = [
        {"type": "node", "id": i + 1, "lon": 32.700 + 0.003 * i, "lat": 46.600} for i in range(8)
    ]
    elements.append({"type": "node", "id": 20, "lon": 32.7075, "lat": 46.5975})
    elements += [
        way(10, [1, 2, 3, 4], highway="residential", name="Home Street"),
        way(11, [4, 5, 6], highway="residential", name="Long way round"),
        way(12, [6, 7, 8], highway="trunk", name="Ostrivske highway"),
        way(13, [3, 20, 8], highway="footway", name="Footpath"),
    ]
    osm = tmp / "town.json"
    osm.write_text(json.dumps({"elements": elements}))
    summary = real_roads_run(
        osm, out_root=tmp / "plan", scenarios={"syn": {"front_speed_ms": 1.0, "reach_m": 1100.0}}
    )
    return summary, tmp / "plan"


def test_the_pedestrian_plan_is_written_next_to_the_car_plan(walk_run):
    summary, out = walk_run

    for name in ("edges.parquet", "nodes.parquet", "plan_meta.json"):
        assert (out / "walk" / name).exists(), name
    assert (out / "walk" / "map" / "map.json").exists()
    assert summary["walk"]["walking_speed_kmh"] == 5
    assert summary["walk"]["osm"]["profile"] == "walk"
    # The pedestrian network holds the footpath on top of the streets.
    assert summary["walk"]["osm"]["edges"] > summary["osm"]["edges"]


def test_the_pedestrian_plan_says_what_it_had_to_substitute(walk_run):
    """No depth threshold for walking is set yet, so the plan has to admit it."""
    _, out = walk_run
    meta = json.loads((out / "walk" / "plan_meta.json").read_text())
    map_meta = json.loads((out / "walk" / "map" / "map.json").read_text())

    assert "walk_closed_depth_m is not set" in meta["note"]
    assert "5 km/h" in meta["note"]
    assert map_meta["profile"] == "walk"
    assert "ON FOOT" in map_meta["label"]


def test_where_the_walk_deadline_is_later_the_route_is_one_no_car_can_take(walk_run):
    """On the same roads walking is never later. Anything later must use a pedestrian way."""
    _, out = walk_run
    car = pd.read_parquet(out / "nodes.parquet")
    walk = pd.read_parquet(out / "walk" / "nodes.parquet")
    car_edge_ids = set(pd.read_parquet(out / "edges.parquet")["edge_id"])

    def key(frame):
        return list(zip(frame["lon"].round(6), frame["lat"].round(6)))

    car["k"], walk["k"] = key(car), key(walk)
    both = car.merge(walk, on="k", suffixes=("_car", "_walk"))
    both = both[both["deadline_s_car"].notna() & both["deadline_s_walk"].notna()]
    assert len(both) > 0

    for row in both.itertuples(index=False):
        if row.deadline_s_walk <= row.deadline_s_car + 1e-6:
            continue
        only_on_foot = [e for e in row.route_edges_walk if e not in car_edge_ids]
        assert only_on_foot, f"walk deadline is later at {row.k} on a route a car could drive"


def test_a_railway_is_never_part_of_the_network_unless_someone_turns_it_on():
    """Embankments stay above the water, and they are also an active railway."""
    from routing.osm import RAILWAY_CLASS

    nodes = [{"type": "node", "id": i + 1, "lon": 32.70 + 0.002 * i, "lat": 46.60} for i in range(4)]
    data = {"elements": nodes + [
        {"type": "way", "id": 10, "nodes": [1, 2], "tags": {"highway": "residential", "name": "Street"}},
        {"type": "way", "id": 11, "nodes": [2, 3, 4], "tags": {"railway": "rail", "name": "Line"}},
    ]}

    default, _, summary = graph_from_overpass(
        data, CAR_SPEEDS, profile=WALK_PROFILE, walking_speed_kmh=WALK_KMH
    )
    assert {e.name for e in default.edges} == {"Street"}
    assert summary["railway_ways_used"] == 0

    allowed, _, with_rail = graph_from_overpass(
        data, CAR_SPEEDS, profile=WALK_PROFILE, walking_speed_kmh=WALK_KMH, use_railways=True
    )
    assert {e.name for e in allowed.edges} == {"Street", "Line"}
    assert with_rail["railway_ways_used"] == 1
    rail_edge = next(e for e in allowed.edges if e.name == "Line")
    assert rail_edge.highway == RAILWAY_CLASS
    assert rail_edge.travel_time_s == pytest.approx(rail_edge.length_m / (WALK_KMH * 1000 / 3600))


def test_a_car_is_never_routed_along_a_railway():
    data = {"elements": [{"type": "node", "id": 1, "lon": 32.7, "lat": 46.6}]}
    with pytest.raises(ValueError, match="never a driving one"):
        graph_from_overpass(data, CAR_SPEEDS, use_railways=True)
