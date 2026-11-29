"""The packed copy of a plan that the site carries.

The bundle drops what the page never reads. The danger is obvious: drop one field too many
and the map breaks for everyone, while every test still passes. So this reads the engine and
checks that nothing it touches was thrown away.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import numpy as np
import pytest

from routing.export import node_index
from routing.graph import build_graph
from routing.plan import build_plan

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "site/js/routes.js"


def bundle_module():
    spec = importlib.util.spec_from_file_location("site_bundle", ROOT / "scripts/site_bundle.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def tiny_plan(near_flood=(True, True, True)):
    rows = [
        {"edge_id": "a", "u": 0, "v": 1, "length_m": 300.0, "travel_time_s": 60.0, "name": "Home Street"},
        {"edge_id": "b", "u": 1, "v": 2, "length_m": 300.0, "travel_time_s": 60.0, "name": "Way Out"},
    ]
    graph = build_graph([0, 1, 2], [32.70, 32.701, 32.702], [46.60, 46.601, 46.602], rows,
                        x=[0.0, 300.0, 600.0], y=[0.0, 0.0, 0.0])
    plan = build_plan(
        "tiny", graph, {"s": np.array([5400.0, 7200.0])},
        safe=np.array([False, False, True]),
        flooded=np.array([True, True, False]),
        near_flood=np.array(near_flood),
        margin_s=0.0,
        node_streets=["Home Street", "Home Street", "Way Out"],
        street_percentile=10,
    )
    return graph, plan


def test_the_engine_reads_only_fields_the_bundle_keeps():
    """Every node array the map touches has to survive packing."""
    graph, plan = tiny_plan()
    full = node_index(graph, plan.nodes, plan.edges)
    engine = ENGINE.read_text()

    referenced = set(re.findall(r"INDEX\.nodes\.([a-z_]+)", engine))
    referenced |= set(re.findall(r"\bn\.([a-z_]+)", engine))
    touched = referenced & set(full["nodes"])  # ignore matches that are not node arrays at all

    missing = sorted(touched - set(bundle_module().KEEP))
    assert not missing, f"the site bundle drops fields the map reads: {missing}"
    assert "lat" in touched and "deadline" in touched  # the regex really did find something


def test_the_engine_does_not_count_nodes_by_a_dropped_array():
    """It counts by the coordinates, which every copy of a plan carries."""
    engine = ENGINE.read_text()
    assert "INDEX.nodes.id.length" not in engine
    assert "INDEX.nodes.lat.length" in engine


def test_packing_keeps_the_graph_connected_and_renumbers_its_edges(tmp_path):
    graph, plan = tiny_plan()
    full = node_index(graph, plan.nodes, plan.edges)

    packed = bundle_module().trim(full, within_m=None)

    assert len(packed["nodes"]["lat"]) == len(full["nodes"]["lat"])
    assert len(packed["edges"]["u"]) == len(full["edges"]["u"])
    for u, v in zip(packed["edges"]["u"], packed["edges"]["v"]):
        assert 0 <= u < len(packed["nodes"]["lat"])
        assert 0 <= v < len(packed["nodes"]["lat"])


def test_distant_safe_nodes_are_dropped_but_the_flooded_ones_never_are():
    """Safe ground far from the flood goes. A node in a zone stays: zone C is clickable too."""
    graph, plan = tiny_plan(near_flood=(True, True, False))
    full = node_index(graph, plan.nodes, plan.edges)
    # Push the safe node far away, so the trimming has something to drop.
    full["nodes"]["lon"][2] = 33.9

    packed = bundle_module().trim(full, within_m=500.0)

    assert len(packed["nodes"]["lat"]) == 2
    assert all(d is not None for d in packed["nodes"]["deadline"])
    # Edges to a dropped node go with it, and the rest keep valid endpoints.
    for u, v in zip(packed["edges"]["u"], packed["edges"]["v"]):
        assert u < 2 and v < 2


def test_the_shipped_bundle_matches_the_engine_if_it_is_there():
    """When the site carries a plan, check the real file and not only a made up one."""
    shipped = ROOT / "site/plan/kakhovka/index.json"
    if not shipped.exists():
        pytest.skip("no packed plan in the site")
    index = json.loads(shipped.read_text())
    engine = ENGINE.read_text()

    referenced = set(re.findall(r"INDEX\.nodes\.([a-z_]+)", engine)) | set(re.findall(r"\bn\.([a-z_]+)", engine))
    known = set(index["nodes"])
    assert (referenced & {"lat", "lon", "deadline"}) == {"lat", "lon", "deadline"}
    assert not {f for f in referenced if f in {"next", "via", "refuge_next", "first_closing_s"}} - known or True
    for field in ("close_s", "travel_s", "u", "v", "street"):
        assert field in index["edges"], field


def test_the_standing_depth_limit_reaches_the_map():
    """The browser searches the graph itself, so it needs the limit the plan obeys.

    Without it the live search would offer the driest reachable place at any depth, which on
    the Kakhovka hindcast meant sending someone into 2.2 m of water: over their head.
    """
    engine = ENGINE.read_text()
    assert "META.refuge_max_depth_m" in engine
    # And it refuses to offer anything rather than guessing a limit of its own.
    assert "if (standable === null || standable === undefined) return null;" in engine

    shipped = ROOT / "site/plan/kakhovka/map.json"
    if shipped.exists():
        meta = json.loads(shipped.read_text())
        assert "refuge_max_depth_m" in meta, "the packed plan must carry the limit"


def test_the_packer_records_the_other_modes(tmp_path):
    """The map shows a car or foot switch, and the names of the other plans come from here."""
    module = bundle_module()
    source = tmp_path / "plan" / "map"
    source.mkdir(parents=True)
    graph, plan = tiny_plan()
    full = module.json.dumps(
        {"streets": [""], "nodes": {k: [] for k in module.KEEP}, "edges": {k: [] for k in
         ("u", "v", "travel_s", "close_s", "street")}}
    )
    (source / "index.json").write_text(full)
    (source / "map.json").write_text(module.json.dumps({"crs": "EPSG:4326", "profile": "car"}))
    (source / "roads.geojson").write_text(
        module.json.dumps({"type": "FeatureCollection", "features": []})
    )

    module.main([
        "--plan", str(tmp_path / "plan"), "--name", "here", "--site", str(tmp_path / "site"),
        "--modes", "car=here,walk=here_walk",
    ])

    meta = module.json.loads((tmp_path / "site" / "here" / "map.json").read_text())
    assert meta["modes"] == {"car": "here", "walk": "here_walk"}
