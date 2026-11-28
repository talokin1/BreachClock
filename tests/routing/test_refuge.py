"""Where to send someone when every road out is already closed.

Zone B is the person the product must not leave without an answer: water around them and no
route to the safe zone. The plan then routes them to the driest ground the roads still reach.
"""

from __future__ import annotations

import numpy as np
import pytest

from routing.closure import Grid
from routing.graph import build_graph
from routing.plan import build_plan
from routing.refuge import components, find_refuges, pick_refuges, refuge_of, sample_nodes

MIN = 60.0


def chain(n_nodes: int, travel_time_s: float = 60.0, extra=()):
    rows = [
        {"edge_id": f"e{i}", "u": i, "v": i + 1, "length_m": 300.0, "travel_time_s": travel_time_s}
        for i in range(n_nodes - 1)
    ]
    rows += list(extra)
    return build_graph(
        list(range(n_nodes)), np.arange(n_nodes), np.zeros(n_nodes), rows,
        x=np.arange(n_nodes) * 300.0, y=np.zeros(n_nodes),
    )


def test_the_refuge_is_the_driest_ground_in_reach():
    graph = chain(4)
    depth = np.array([3.0, 2.5, 1.0, 0.2])

    refuges = find_refuges(graph, np.full(3, 3600.0), depth, safe=np.zeros(4, dtype=bool))

    assert refuges.is_refuge.tolist() == [False, False, False, True]
    assert refuge_of(refuges, 0) == 3
    assert [graph.edges[k].edge_id for k in refuges.result.route(0)] == ["e0", "e1", "e2"]


def test_height_only_breaks_a_tie_between_equally_wet_ground():
    graph = chain(3)
    depth = np.array([1.0, 0.2, 0.2])
    elevation = np.array([0.0, 4.0, 9.0])

    without_height = pick_refuges(graph, depth, np.zeros(3, dtype=bool))
    with_height = pick_refuges(graph, depth, np.zeros(3, dtype=bool), elevation_m=elevation)

    assert np.nonzero(without_height)[0].tolist() == [1]  # first of the equals
    assert np.nonzero(with_height)[0].tolist() == [2]  # the higher of the equals


def test_water_deeper_than_the_limit_is_not_offered_as_a_refuge():
    """Walking kilometres into water over your head is worse than staying and going upstairs."""
    graph = chain(3)
    depth = np.array([4.0, 3.0, 2.2])

    offered = pick_refuges(graph, depth, np.zeros(3, dtype=bool), max_depth_m=0.5)
    assert not offered.any()

    anything = pick_refuges(graph, depth, np.zeros(3, dtype=bool))
    assert anything.any()


def test_every_part_of_the_network_gets_its_own_refuge():
    """An island cut off from the rest cannot be sent to a refuge on the mainland."""
    rows = [
        {"edge_id": "m0", "u": 0, "v": 1, "length_m": 300.0, "travel_time_s": 60.0},
        {"edge_id": "m1", "u": 1, "v": 2, "length_m": 300.0, "travel_time_s": 60.0},
        {"edge_id": "m2", "u": 2, "v": 3, "length_m": 300.0, "travel_time_s": 60.0},
        {"edge_id": "i0", "u": 4, "v": 5, "length_m": 300.0, "travel_time_s": 60.0},
    ]
    graph = build_graph(
        list(range(6)), np.arange(6), np.zeros(6), rows,
        x=np.arange(6) * 300.0, y=np.zeros(6),
    )
    depth = np.array([3.0, 2.0, 0.4, 0.1, 2.9, 1.5])

    refuges = find_refuges(graph, np.full(4, 3600.0), depth, safe=np.zeros(6, dtype=bool))

    assert components(graph).tolist() == [0, 0, 0, 0, 1, 1]
    assert np.nonzero(refuges.is_refuge)[0].tolist() == [3, 5]
    assert refuge_of(refuges, 4) == 5  # the island keeps to its own ground


def test_a_refuge_cannot_be_reached_after_the_road_to_it_closes():
    graph = chain(3, travel_time_s=600.0)
    depth = np.array([2.0, 1.0, 0.1])
    # The second road closes ten minutes after the breach, the walk takes ten minutes.
    refuges = find_refuges(graph, np.array([3600.0, 600.0]), depth, safe=np.zeros(3, dtype=bool))

    assert refuges.is_refuge[2]
    assert refuges.result.deadline_s[0] <= 0.0


def test_nodes_in_the_safe_zone_are_never_refuges():
    graph = chain(3)
    depth = np.array([2.0, 0.0, 0.0])
    safe = np.array([False, True, False])

    offered = pick_refuges(graph, depth, safe)
    assert not offered[1]
    assert offered[2]


def test_sample_nodes_reads_a_raster_at_the_nodes():
    grid = Grid(x0=0.0, y0=0.0, res_m=100.0, n_rows=3, n_cols=3)
    raster = np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 9.0]])

    values = sample_nodes(grid, [0.0, 200.0, 10_000.0], [0.0, 0.0, 0.0], raster, outside_value=-1.0)
    assert values.tolist() == [1.0, 3.0, -1.0]


def test_high_ground_is_only_worked_out_where_the_water_makes_an_island():
    """On the bank next to the safe zone high ground is of no use: people drive out instead.

    So a node that still has a route out gets no refuge at all. If its deadline later passes,
    the map searches the roads that are left at that moment and finds the driest ground then,
    which is a different question from where the islands are.
    """
    graph = chain(4)
    depth = np.array([3.0, 2.5, 1.0, 0.2])
    t_close = np.full(3, 3600.0)

    cut_off = build_plan(
        "d", graph, {"s": t_close}, safe=np.zeros(4, dtype=bool),
        flooded=np.array([True, True, True, False]),
        near_flood=np.ones(4, dtype=bool),
        margin_s=0.0,
        refuges=find_refuges(graph, t_close, depth, safe=np.zeros(4, dtype=bool)),
        node_depth_m=depth,
    ).nodes.set_index("node_id")

    assert cut_off.loc[0, "zone_id"] == "zone_B1"
    assert cut_off.loc[0, "refuge_node_id"] == 3
    assert cut_off.loc[0, "refuge_depth_m"] == pytest.approx(0.2)
    assert list(cut_off.loc[0, "refuge_route_edges"]) == ["e0", "e1", "e2"]
    assert cut_off.loc[3, "is_refuge"]

    safe = np.array([False, False, False, True])
    with_exit = build_plan(
        "d", graph, {"s": t_close}, safe,
        flooded=np.array([True, True, True, False]),
        near_flood=np.ones(4, dtype=bool),
        margin_s=0.0,
        refuges=find_refuges(graph, t_close, depth, safe=safe),
        node_depth_m=depth,
    ).nodes.set_index("node_id")

    assert with_exit.loc[0, "zone_id"] == "zone_A"
    assert with_exit.loc[0, "deadline_s"] is not None
    assert with_exit.loc[0, "refuge_node_id"] is None  # nobody here is cut off
    assert not with_exit["is_refuge"].any()


def test_the_zone_says_how_many_of_its_people_have_somewhere_to_go():
    """Everyone here can reach the mound, so the whole of class B falls into B1."""
    graph = chain(3)
    depth = np.array([3.0, 2.0, 0.1])
    t_close = np.full(2, 3600.0)
    safe = np.zeros(3, dtype=bool)
    plan = build_plan(
        "d", graph, {"s": t_close}, safe,
        flooded=np.array([True, True, True]),
        near_flood=np.ones(3, dtype=bool),
        margin_s=0.0,
        refuges=find_refuges(graph, t_close, depth, safe=safe),
        node_depth_m=depth,
        zone_cell_m=100.0,
    )
    zone_b = next(z for z in plan.zones if z["zone_class"] == "B1")
    rows = plan.nodes.set_index("node_id")

    assert zone_b["n_nodes"] == 3
    assert zone_b["n_with_high_ground"] == 3
    # Whoever is already standing on the refuge is told exactly that: it points at itself
    # and the route is empty, so the card reads "you are on the highest ground in reach".
    assert rows.loc[2, "refuge_node_id"] == 2
    assert list(rows.loc[2, "refuge_route_edges"]) == []


def test_ac_05_7_b1_has_high_ground_and_b2_has_none():
    """The split is only worth anything if it holds: B1 always has a target, B2 never does."""
    rows = [
        {"edge_id": "a", "u": 0, "v": 1, "length_m": 300.0, "travel_time_s": 60.0},
        {"edge_id": "b", "u": 1, "v": 2, "length_m": 300.0, "travel_time_s": 60.0},
    ]
    # Node 3 is an island of its own: flooded, no road anywhere, nothing drier in reach.
    rows.append({"edge_id": "c", "u": 3, "v": 4, "length_m": 300.0, "travel_time_s": 60.0})
    graph = build_graph(list(range(5)), np.arange(5), np.zeros(5), rows,
                        x=np.arange(5) * 300.0, y=np.zeros(5))
    depth = np.array([3.0, 2.0, 0.1, 2.5, 2.4])  # the island has nothing under the limit
    t_close = np.array([7200.0, 7200.0, 7200.0])
    safe = np.zeros(5, dtype=bool)
    refuges = find_refuges(graph, t_close, depth, safe, max_depth_m=0.25)

    plan = build_plan(
        "d", graph, {"s": t_close}, safe,
        flooded=np.ones(5, dtype=bool), near_flood=np.ones(5, dtype=bool),
        margin_s=0.0, refuges=refuges, node_depth_m=depth,
    )
    rows_by_id = plan.nodes.set_index("node_id")

    b1 = rows_by_id[rows_by_id["zone_id"] == "zone_B1"]
    b2 = rows_by_id[rows_by_id["zone_id"] == "zone_B2"]

    assert len(b1) > 0 and len(b2) > 0
    assert b1["refuge_node_id"].notna().all()
    assert b2["refuge_node_id"].isna().all()


def test_high_ground_next_to_the_safe_zone_is_not_offered():
    """A dry mound beside an open road is not a refuge: whoever stands there can drive out."""
    graph = chain(5)
    # Node 3 is the driest of all, but node 4 is safe and the road to it stays open.
    depth = np.array([3.0, 2.0, 1.0, 0.05, 0.0])
    safe = np.array([False, False, False, False, True])
    t_close = np.full(4, 7200.0)

    offered = find_refuges(graph, t_close, depth, safe).is_refuge
    assert not offered.any()

    # Close the last road and the pocket appears, with its own high ground inside it.
    cut = np.array([7200.0, 7200.0, 7200.0, 0.0])
    islanded = find_refuges(graph, cut, depth, safe).is_refuge
    assert np.nonzero(islanded)[0].tolist() == [3]


def test_dry_ground_inside_the_buffer_still_counts_as_getting_out():
    """The safe zone keeps a 500 m buffer beyond the water. Dry land inside that buffer is not
    the safe zone, but reaching it is still getting out of the flood, so the plan publishes a
    deadline to it rather than calling the person trapped."""
    graph = chain(3)
    depth = np.array([2.0, 1.0, 0.0])
    t_close = np.array([7200.0, 7200.0])
    safe = np.zeros(3, dtype=bool)          # nothing is far enough out to be "safe"
    dry = np.array([False, False, True])    # but node 2 is ground the water never covers

    without = build_plan(
        "d", graph, {"s": t_close}, safe,
        flooded=np.array([True, True, False]), near_flood=np.ones(3, dtype=bool), margin_s=0.0,
    ).nodes.set_index("node_id")
    with_dry = build_plan(
        "d", graph, {"s": t_close}, safe, dry=dry,
        flooded=np.array([True, True, False]), near_flood=np.ones(3, dtype=bool), margin_s=0.0,
    ).nodes.set_index("node_id")

    assert without.loc[0, "deadline_s"] is None     # nothing to aim at, so no deadline
    assert with_dry.loc[0, "deadline_s"] is not None
    assert with_dry.loc[0, "deadline_target"] == "dry_ground"
    assert with_dry.loc[0, "zone_id"] == "zone_A"


def test_the_safe_zone_is_preferred_while_it_is_reachable():
    graph = chain(3)
    depth = np.array([2.0, 1.0, 0.0])
    t_close = np.array([7200.0, 7200.0])
    safe = np.array([False, False, True])

    rows = build_plan(
        "d", graph, {"s": t_close}, safe, dry=np.array([False, True, True]),
        flooded=np.array([True, False, False]), near_flood=np.ones(3, dtype=bool), margin_s=0.0,
    ).nodes.set_index("node_id")

    assert rows.loc[0, "deadline_target"] == "safe_zone"
