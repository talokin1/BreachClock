"""Two runs of the same configuration must produce the same files.

Nothing in the specification demands this of M-05, it is AC-02.5 for the hydraulic core. It
belongs here anyway: a deadline that moves between two identical runs cannot be defended to
anyone, and the update pipeline (M-08) compares plans between scenes to decide what changed.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from routing.deadline import latest_departure
from routing.demo import main as synthetic_run
from routing.demo_real_roads import main as real_roads_run
from routing.graph import build_graph

PLAN_FILES = ("edges.parquet", "nodes.parquet", "zones.geojson", "ranking.csv", "streets.csv")
MAP_FILES = ("roads.geojson", "deadlines.geojson", "routes.geojson", "streets.json", "map.json")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_synthetic_run_is_byte_identical_twice(tmp_path):
    first = synthetic_run(out_root=tmp_path / "a")
    second = synthetic_run(out_root=tmp_path / "b")

    for name in PLAN_FILES:
        a, b = tmp_path / "a" / name, tmp_path / "b" / name
        if not a.exists():
            continue
        assert digest(a) == digest(b), name
    for name in MAP_FILES:
        a, b = tmp_path / "a" / "map" / name, tmp_path / "b" / "map" / name
        if not a.exists():
            continue
        assert digest(a) == digest(b), name

    # The summary a caller reads must match too, including the card and the report decisions.
    assert first["card"] == second["card"]
    assert first["ranking"] == second["ranking"]
    assert first["report_log"] == second["report_log"]


def test_the_metadata_carries_a_configuration_hash_and_no_timestamp(tmp_path):
    """A timestamp would make every run differ, so the plan metadata deliberately has none."""
    synthetic_run(out_root=tmp_path / "a")
    synthetic_run(out_root=tmp_path / "b")

    a = json.loads((tmp_path / "a" / "plan_meta.json").read_text())
    b = json.loads((tmp_path / "b" / "plan_meta.json").read_text())

    assert a == b
    assert a["config_hash"] and a["code_commit"]
    assert not any("time" in key and key != "breach_time" for key in a)


def tiny_extract(path):
    """A handful of streets in the shape the OpenStreetMap API returns."""
    elements = [
        {"type": "node", "id": i + 1, "lon": 32.70 + 0.002 * i, "lat": 46.60 + 0.001 * i}
        for i in range(8)
    ]
    elements += [
        {"type": "way", "id": 100, "nodes": [1, 2, 3, 4],
         "tags": {"highway": "residential", "name": "Nyzhnia Street"}},
        {"type": "way", "id": 101, "nodes": [4, 5, 6, 7, 8],
         "tags": {"highway": "trunk", "name": "Ostrivske highway"}},
    ]
    path.write_text(json.dumps({"elements": elements}))
    return path


def test_the_real_roads_run_is_byte_identical_twice(tmp_path):
    osm = tiny_extract(tmp_path / "tiny.json")
    scenarios = {"syn": {"front_speed_ms": 1.0, "reach_m": 1000.0}}
    real_roads_run(osm, out_root=tmp_path / "a", scenarios=scenarios)
    real_roads_run(osm, out_root=tmp_path / "b", scenarios=scenarios)

    for name in PLAN_FILES:
        a, b = tmp_path / "a" / name, tmp_path / "b" / name
        if not a.exists():
            continue
        assert digest(a) == digest(b), name


def test_deadlines_do_not_depend_on_the_order_of_the_edges():
    """The same road network given in a different order must give the same deadlines."""
    rng = np.random.default_rng(3)
    n_nodes = 80
    rows = []
    for u in range(n_nodes - 1):
        v = int(rng.integers(u + 1, n_nodes))
        rows.append(
            {
                "edge_id": f"e{u}-{v}",
                "u": u,
                "v": v,
                "length_m": float(rng.uniform(50, 500)),
                "travel_time_s": float(rng.uniform(20, 300)),
            }
        )
    closures = {row["edge_id"]: float(rng.uniform(600, 20_000)) for row in rows}
    safe = rng.random(n_nodes) < 0.1
    safe[-1] = True

    def run(order):
        ordered = [rows[i] for i in order]
        graph = build_graph(list(range(n_nodes)), np.zeros(n_nodes), np.zeros(n_nodes), ordered)
        t_close = np.array([closures[e.edge_id] for e in graph.edges])
        return latest_departure(graph, t_close, safe).deadline_s

    straight = run(np.arange(len(rows)))
    shuffled = run(rng.permutation(len(rows)))

    assert np.allclose(straight, shuffled, equal_nan=True)


def test_the_same_plan_read_back_gives_the_same_tables(tmp_path):
    """Parquet round trip: what we wrote is what another module reads."""
    synthetic_run(out_root=tmp_path / "a")
    nodes = pd.read_parquet(tmp_path / "a" / "nodes.parquet")
    edges = pd.read_parquet(tmp_path / "a" / "edges.parquet")

    assert nodes["node_id"].is_unique
    assert edges["edge_id"].is_unique
    assert nodes["route_edges"].map(lambda r: all(isinstance(x, str) for x in r)).all()
    assert edges["t_close_by_scenario"].map(lambda d: isinstance(d, dict)).all()
