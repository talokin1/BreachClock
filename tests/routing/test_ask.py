"""Asking the plan about one point: the same answer the resident app would show."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import json

from routing.ask import card
from routing.demo_real_roads import main as real_roads_run


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    """A tiny town with real coordinates: asking about a point needs a real projection."""
    tmp = tmp_path_factory.mktemp("ask")
    elements = [
        {"type": "node", "id": i + 1, "lon": 32.700 + 0.003 * i, "lat": 46.600} for i in range(8)
    ]
    elements += [
        {"type": "way", "id": 10, "nodes": [1, 2, 3, 4],
         "tags": {"highway": "residential", "name": "Home Street"}},
        {"type": "way", "id": 11, "nodes": [4, 5, 6],
         "tags": {"highway": "residential", "name": "Long way round"}},
        {"type": "way", "id": 12, "nodes": [6, 7, 8],
         "tags": {"highway": "trunk", "name": "Ostrivske highway"}},
    ]
    osm = tmp / "town.json"
    osm.write_text(json.dumps({"elements": elements}))
    out = tmp / "plan"
    real_roads_run(osm, out_root=out, scenarios={"syn": {"front_speed_ms": 1.0, "reach_m": 1000.0}})
    return out, pd.read_parquet(out / "nodes.parquet")


def test_it_snaps_to_the_nearest_node_and_says_how_far_that_was(plan):
    out, nodes = plan
    row = nodes[nodes["deadline_s"].notna()].iloc[0]

    answer = card(out, row["lon"], row["lat"])

    assert answer["node_id"] == row["node_id"]
    assert answer["nearest_node_m_away"] < 1.0
    assert answer["street"] == row["street"]


def test_someone_with_a_route_is_told_when_to_leave_and_which_way(plan):
    out, nodes = plan
    row = nodes[nodes["deadline_s"].notna()].iloc[0]

    answer = card(out, row["lon"], row["lat"])

    assert answer["card"].startswith("Leave by")
    assert row["via"] in answer["card"]
    assert answer["route_km"] > 0
    assert answer["first_closing_street"]
    assert len(answer["deadline_range"]) == 2
    assert answer["binding_scenario"] in answer["scenarios"]


def test_a_safe_point_is_told_it_is_safe(plan):
    out, nodes = plan
    row = nodes[nodes["safe"]].iloc[0]

    answer = card(out, row["lon"], row["lat"])

    assert answer["safe"] is True
    assert "Safe ground" in answer["card"]


def test_the_answer_carries_the_run_metadata_so_nothing_is_quoted_blind(plan):
    out, nodes = plan
    row = nodes.iloc[0]

    answer = card(out, row["lon"], row["lat"])

    # The water in this run is made up, and the answer says so rather than hiding it.
    assert answer["synthetic"] is True
    assert answer["margin_s"] == 900
    assert answer["scenarios"]


def test_a_trapped_point_is_sent_to_high_ground_or_told_the_truth():
    """Built by hand, because the synthetic demo leaves nobody trapped."""
    from routing.graph import build_graph
    from routing.plan import build_plan, write_plan
    from routing.refuge import find_refuges
    import tempfile
    from pathlib import Path

    rows = [
        {"edge_id": "a", "u": 0, "v": 1, "length_m": 300.0, "travel_time_s": 60.0, "name": "Home Street"},
        {"edge_id": "b", "u": 1, "v": 2, "length_m": 300.0, "travel_time_s": 60.0, "name": "Mound Lane"},
    ]
    graph = build_graph([0, 1, 2], [32.70, 32.701, 32.702], [46.60, 46.60, 46.60], rows,
                        x=[0.0, 300.0, 600.0], y=[0.0, 0.0, 0.0])
    depth = np.array([3.0, 1.0, 0.1])
    t_close = np.array([7200.0, 7200.0])
    safe = np.zeros(3, dtype=bool)
    refuges = find_refuges(graph, t_close, depth, safe, max_depth_m=0.25)
    plan_obj = build_plan(
        "trapped", graph, {"s": t_close}, safe,
        flooded=np.array([True, True, True]), near_flood=np.ones(3, dtype=bool),
        margin_s=0.0, node_streets=["Home Street", "Home Street", "Mound Lane"],
        refuges=refuges, node_depth_m=depth,
    )
    out = Path(tempfile.mkdtemp())
    write_plan(plan_obj, out, synthetic=True, note="test")

    trapped = card(out, 32.70, 46.60)
    assert "No way out" in trapped["card"]
    assert "Mound Lane" in trapped["card"]
    assert trapped["refuge_depth_m"] == pytest.approx(0.1)
    assert trapped["refuge_km"] == pytest.approx(0.6)

    on_the_mound = card(out, 32.702, 46.60)
    assert "Stay here" in on_the_mound["card"]
