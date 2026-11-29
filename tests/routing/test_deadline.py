"""Acceptance tests for M-05, the deadline core.

The reference example is the four-node graph from docs/project/img/t2_deadline_calc.svg:
house, junction, bridge, high ground, with the closure times printed on the picture.
"""

from __future__ import annotations

import numpy as np
import pytest

from routing import (
    CLEAR_BEFORE_CLOSE,
    apply_margin,
    build_graph,
    combine_scenarios,
    first_closing_edge,
    latest_departure,
    with_blocked_edges,
)

MIN = 60.0
HOUSE, JUNCTION, BRIDGE, HIGH_GROUND = 0, 1, 2, 3

#: Water closes these nodes at these times (seconds from the breach). The picture gives
#: the house 2 h 20 min, the junction 1 h 20 min, the bridge 1 h 40 min, high ground never.
NODE_CLOSURE = {HOUSE: 140 * MIN, JUNCTION: 80 * MIN, BRIDGE: 100 * MIN, HIGH_GROUND: np.inf}


def reference_graph():
    """House to junction 4 min, junction to bridge 6 min, bridge to high ground 5 min."""
    rows = [
        {"edge_id": "house-junction", "u": HOUSE, "v": JUNCTION, "length_m": 1.0, "travel_time_s": 4 * MIN},
        {"edge_id": "junction-bridge", "u": JUNCTION, "v": BRIDGE, "length_m": 1.0, "travel_time_s": 6 * MIN},
        {"edge_id": "bridge-high", "u": BRIDGE, "v": HIGH_GROUND, "length_m": 1.0, "travel_time_s": 5 * MIN},
    ]
    graph = build_graph([HOUSE, JUNCTION, BRIDGE, HIGH_GROUND], [0, 1, 2, 3], [0, 0, 0, 0], rows)
    # Rule 1: an edge closes when water reaches any of its cells, so the closure time of an
    # edge is the earliest closure of the ground it runs over, here its two end points.
    t_close = np.array([min(NODE_CLOSURE[e.u], NODE_CLOSURE[e.v]) for e in graph.edges])
    safe = np.array([False, False, False, True])
    return graph, t_close, safe


def test_ac_05_1_reference_example():
    """AC-05.1. With a zero margin the house gets 1 h 16 min, the junction 1 h 20 min,
    the bridge 1 h 40 min."""
    graph, t_close, safe = reference_graph()
    result = latest_departure(graph, t_close, safe)
    deadline = apply_margin(result.deadline_s, margin_s=0.0)

    assert deadline[HOUSE] == pytest.approx(76 * MIN)
    assert deadline[JUNCTION] == pytest.approx(80 * MIN)
    assert deadline[BRIDGE] == pytest.approx(100 * MIN)
    assert np.isinf(deadline[HIGH_GROUND])


def test_reference_example_route_and_bottleneck():
    """AC-05.5. For a point in the flood zone we return the deadline, the route and the
    edge on it that closes first."""
    graph, t_close, safe = reference_graph()
    result = latest_departure(graph, t_close, safe)

    route = result.route(HOUSE)
    assert [graph.edges[k].edge_id for k in route] == ["house-junction", "junction-bridge", "bridge-high"]
    bottleneck = first_closing_edge(route, t_close)
    assert graph.edges[bottleneck].edge_id == "house-junction"
    assert np.isfinite(result.deadline_s[HOUSE])


def test_clear_before_close_is_earlier():
    """The stricter rule, driving the whole edge before it closes, is never later than the
    specification rule. It differs by one travel time on the binding edge."""
    graph, t_close, safe = reference_graph()
    spec = latest_departure(graph, t_close, safe).deadline_s
    strict = latest_departure(graph, t_close, safe, traversal=CLEAR_BEFORE_CLOSE).deadline_s

    assert np.all(strict[:3] <= spec[:3])
    assert strict[BRIDGE] == pytest.approx(95 * MIN)


def random_case(seed: int, n_nodes: int = 60):
    rng = np.random.default_rng(seed)
    rows = []
    for u in range(n_nodes - 1):
        v = int(rng.integers(u + 1, n_nodes))
        rows.append(
            {
                "edge_id": f"e{u}-{v}",
                "u": u,
                "v": v,
                "length_m": float(rng.uniform(50, 800)),
                "travel_time_s": float(rng.uniform(10, 400)),
            }
        )
    graph = build_graph(list(range(n_nodes)), np.zeros(n_nodes), np.zeros(n_nodes), rows)
    t_close = np.where(
        rng.random(graph.n_edges) < 0.15,
        np.inf,
        rng.uniform(600, 20000, graph.n_edges),
    )
    safe = rng.random(n_nodes) < 0.1
    safe[n_nodes - 1] = True
    return graph, t_close, safe


@pytest.mark.parametrize("seed", range(12))
def test_ac_05_2_deadline_not_later_than_any_edge_on_the_route(seed):
    """AC-05.2. The deadline of a node is not later than the closure of any edge on its
    route, and the route is actually drivable: you reach every node before its deadline."""
    graph, t_close, safe = random_case(seed)
    result = latest_departure(graph, t_close, safe)
    tt = graph.travel_time_s()

    for node in range(graph.n_nodes):
        if safe[node] or not result.has_route(node):
            continue
        deadline = result.deadline_s[node]
        cur = node
        for k in result.route(node):
            assert deadline <= t_close[k] + 1e-9, f"node {node} leaves after edge {k} closes"
            nxt = result.next_node[cur]
            assert result.deadline_s[cur] + tt[k] <= result.deadline_s[nxt] + 1e-9, (
                f"leaving {cur} at its deadline arrives at {nxt} after its deadline"
            )
            cur = int(nxt)
        # An infinite deadline is a valid answer: the way out never closes in this scenario.
        assert deadline > -np.inf
        assert bool(safe[cur])


@pytest.mark.parametrize("seed", range(12))
def test_ac_05_3_ensemble_deadline_is_the_earliest(seed):
    """AC-05.3. A node's deadline across the ensemble is not later than its deadline in
    any single scenario."""
    graph, t_close, safe = random_case(seed)
    rng = np.random.default_rng(1000 + seed)
    scenarios = {}
    for name in ("b300", "b500", "b800"):
        shifted = t_close * rng.uniform(0.6, 1.4, graph.n_edges)
        scenarios[name] = latest_departure(graph, shifted, safe)

    earliest, span, binding = combine_scenarios(scenarios)
    for name, result in scenarios.items():
        assert np.all(earliest <= result.deadline_s + 1e-9), f"ensemble later than {name}"
    assert np.all(span[:, 0] <= span[:, 1] + 1e-9)
    assert len(binding) == graph.n_nodes


@pytest.mark.parametrize("seed", range(12))
def test_ac_05_4_a_report_never_pushes_a_deadline_later(seed):
    """AC-05.4. After an edge is closed by a confirmed report, no node's deadline becomes
    later."""
    graph, t_close, safe = random_case(seed)
    rng = np.random.default_rng(2000 + seed)
    before = latest_departure(graph, t_close, safe).deadline_s

    blocked = {int(k): float(rng.uniform(0, 5000)) for k in rng.choice(graph.n_edges, 3, replace=False)}
    after = latest_departure(graph, with_blocked_edges(t_close, blocked), safe).deadline_s

    assert np.all(after <= before + 1e-9)


def test_margin_is_required_and_clamped():
    graph, t_close, safe = reference_graph()
    deadline = latest_departure(graph, t_close, safe).deadline_s

    with pytest.raises(ValueError):
        apply_margin(deadline, margin_s=None)
    with pytest.raises(ValueError):
        apply_margin(deadline, margin_s=-60.0)

    with_margin = apply_margin(deadline, margin_s=15 * MIN)
    assert with_margin[HOUSE] == pytest.approx(61 * MIN)
    assert apply_margin(deadline, margin_s=10 * 3600)[HOUSE] == 0.0


def test_unknown_speed_class_is_an_error():
    rows = [{"edge_id": "a", "u": 0, "v": 1, "length_m": 100.0, "highway": "service"}]
    with pytest.raises(KeyError):
        build_graph([0, 1], [0, 0], [0, 0], rows, speeds_kmh={"residential": 15})
