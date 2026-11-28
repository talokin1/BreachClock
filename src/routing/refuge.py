"""Where to go when there is no way out any more.

A node in zone B is surrounded: no road reaches the safe zone in time. Telling that person
nothing is the one answer the product must never give. So for every such node we find the
driest ground they can still reach and route them to it.

The criterion is the water itself, not the height of the land: the ground that stays driest
in the whole scenario ensemble. Two cells can sit at the same elevation and one of them
drowns. Elevation is only the tie breaker, because standing higher is better when the model
says the water is the same.

What a refuge is not: a shelter with a roof, food or capacity. It is the least bad patch of
ground the roads can still reach, and the plan says how deep the water gets there, so nobody
is sent to a place where it will be over their head.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .closure import Grid
from .deadline import DeadlineResult, latest_departure
from .graph import RoadGraph


def components(graph: RoadGraph, subset: np.ndarray | None = None) -> np.ndarray:
    """Connected component label per node, ignoring direction of travel.

    With `subset` only those nodes are walked, and only the edges with both ends inside it, so
    the labels are the islands that set forms. Nodes outside get -1.
    """
    inside = None if subset is None else np.asarray(subset, dtype=bool)
    neighbours: list[list[int]] = [[] for _ in range(graph.n_nodes)]
    for edge in graph.edges:
        if inside is not None and not (inside[edge.u] and inside[edge.v]):
            continue
        neighbours[edge.u].append(edge.v)
        neighbours[edge.v].append(edge.u)

    label = np.full(graph.n_nodes, -1, dtype=int)
    current = 0
    for start in range(graph.n_nodes):
        if label[start] >= 0 or (inside is not None and not inside[start]):
            continue
        stack = [start]
        label[start] = current
        while stack:
            node = stack.pop()
            for other in neighbours[node]:
                if label[other] < 0:
                    label[other] = current
                    stack.append(other)
        current += 1
    return label


def sample_nodes(grid: Grid, x, y, raster: np.ndarray, outside_value: float = np.nan) -> np.ndarray:
    """Read a raster at the node positions. Nodes outside the grid get `outside_value`."""
    row, col = grid.to_rowcol(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    inside = grid.inside(row, col)
    out = np.full(len(np.asarray(x)), float(outside_value))
    out[inside] = np.asarray(raster, dtype=float)[row[inside], col[inside]]
    return out


@dataclass
class Refuges:
    """The chosen refuges and the search that leads to them."""

    is_refuge: np.ndarray  # bool per node
    result: DeadlineResult  # deadlines and routes with the refuges as the destination
    depth_m: np.ndarray  # deepest water at every node over the ensemble
    component: np.ndarray


def pick_refuges(
    graph: RoadGraph,
    depth_m: np.ndarray,
    safe: np.ndarray,
    elevation_m: np.ndarray | None = None,
    per_component: int = 1,
    max_depth_m: float | None = None,
    needs_refuge: np.ndarray | None = None,
) -> np.ndarray:
    """The driest ground inside each pocket the water cuts off.

    High ground is only an answer for someone who cannot get out. On the bank next to the safe
    zone it is of no use to anybody: whoever stands there drives out instead. So the search is
    limited to the islands the flood creates, the groups of nodes with no route to safety, and
    the refuge of a group is chosen from inside that group.

    `needs_refuge` marks those nodes. Without it every connected part of the network gets one,
    which is only meaningful when nothing is safe at all.

    `max_depth_m` is the water a person can stand in at the refuge. Ground wetter than that is
    not offered at all: walking kilometres into water over your head is worse than staying and
    going upstairs. Where an island has no such ground, it gets no refuge, and the plan says so
    instead of inventing one.
    """
    depth = np.asarray(depth_m, dtype=float)
    safe = np.asarray(safe, dtype=bool)
    pocket = None if needs_refuge is None else np.asarray(needs_refuge, dtype=bool) & ~safe
    label = components(graph, pocket)
    is_refuge = np.zeros(graph.n_nodes, dtype=bool)

    for component in np.unique(label[label >= 0]):
        usable = (label == component) & ~safe
        if max_depth_m is not None:
            usable &= np.where(np.isnan(depth), np.inf, depth) <= float(max_depth_m)
        candidates = np.nonzero(usable)[0]
        if len(candidates) == 0:
            continue
        values = depth[candidates]
        values = np.where(np.isnan(values), np.inf, values)
        if elevation_m is None:
            order = np.lexsort((candidates, values))
        else:
            height = np.asarray(elevation_m, dtype=float)[candidates]
            height = np.where(np.isnan(height), -np.inf, height)
            order = np.lexsort((candidates, -height, values))
        is_refuge[candidates[order[: max(1, per_component)]]] = True
    return is_refuge


def find_refuges(
    graph: RoadGraph,
    t_close_s: np.ndarray,
    depth_m: np.ndarray,
    safe: np.ndarray,
    elevation_m: np.ndarray | None = None,
    per_component: int = 1,
    traversal: str | None = None,
    max_depth_m: float | None = None,
    needs_refuge: np.ndarray | None = None,
    dry: np.ndarray | None = None,
) -> Refuges:
    """Pick the refuges and run the same backward search towards them.

    The search is the one that computes the ordinary deadline, only the destination changes,
    so the rules are the same: enter an edge before it closes, arrive before the next node's
    own deadline, take the route that allows the latest departure.

    `needs_refuge` says who is cut off. Left out, it is worked out here with one run of the
    ordinary search, because high ground is only wanted where the water makes an island.
    """
    if needs_refuge is None:
        kwargs = {} if traversal is None else {"traversal": traversal}
        # Out of the flood is enough to not be trapped: ground the water never covers counts,
        # even when it is inside the buffer that keeps the safe zone further back.
        target = np.asarray(safe, dtype=bool)
        if dry is not None:
            target = target | np.asarray(dry, dtype=bool)
        reachable = latest_departure(graph, t_close_s, target, **kwargs)
        # Cut off means no route, and also a deadline at or before the breach itself: a route
        # you would have had to take before the dam failed is not a route.
        needs_refuge = np.array(
            [
                not target[i] and (not reachable.has_route(i) or reachable.deadline_s[i] <= 0.0)
                for i in range(graph.n_nodes)
            ]
        )
    is_refuge = pick_refuges(
        graph, depth_m, safe, elevation_m, per_component, max_depth_m, needs_refuge
    )
    kwargs = {} if traversal is None else {"traversal": traversal}
    result = latest_departure(graph, t_close_s, is_refuge, **kwargs)
    return Refuges(
        is_refuge=is_refuge,
        result=result,
        depth_m=np.asarray(depth_m, dtype=float),
        component=components(graph, np.asarray(needs_refuge, dtype=bool)),
    )


def refuge_of(refuges: Refuges, node: int) -> int:
    """The refuge a node is routed to, or -1 if it cannot reach any in time."""
    if refuges.is_refuge[node]:
        return int(node)
    route = refuges.result.route(node)
    if not route:
        return -1
    current = int(node)
    for edge_index in route:
        current = int(refuges.result.next_node[current])
    return current
