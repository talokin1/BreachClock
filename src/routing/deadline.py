"""Departure deadlines by backward search from the safe zone (M-05, rules 2 to 6).

The deadline of a node is the latest moment at which you can still leave it and reach
the safe zone. All times are seconds from the start of the breach. A road that never
closes has a closure time of infinity (written as a missing value in the output files).
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

import numpy as np

from .graph import RoadGraph

#: Rule 3 of M-05: you must enter the edge before it closes and reach the next node
#: before that node's deadline. This is what acceptance criterion AC-05.1 encodes.
ENTER_BEFORE_CLOSE = "enter_before_close"
#: Stricter variant: the whole edge must be driven before it closes. It is physically
#: safer and gives deadlines earlier by one travel time per edge. Not the specification
#: rule, so it is never the default.
CLEAR_BEFORE_CLOSE = "clear_before_close"


@dataclass
class DeadlineResult:
    """Deadlines and the backward route tree for one scenario."""

    deadline_s: np.ndarray  # -inf where there is no route to the safe zone
    next_node: np.ndarray  # next node on the way out, -1 if none
    via_edge: np.ndarray  # edge index taken to the next node, -1 if none
    safe: np.ndarray  # bool per node

    def has_route(self, node: int) -> bool:
        return bool(self.safe[node]) or self.via_edge[node] >= 0

    def route(self, node: int, max_steps: int = 10_000) -> list[int]:
        """Edge indices from `node` to the safe zone. Empty for a safe or trapped node."""
        out: list[int] = []
        cur = int(node)
        for _ in range(max_steps):
            if self.safe[cur]:
                return out
            k = int(self.via_edge[cur])
            if k < 0:
                return []
            out.append(k)
            cur = int(self.next_node[cur])
        raise RuntimeError(f"route from node {node} did not reach the safe zone")


def latest_departure(
    graph: RoadGraph,
    t_close_s: np.ndarray,
    safe: np.ndarray,
    traversal: str = ENTER_BEFORE_CLOSE,
) -> DeadlineResult:
    """Backward Dijkstra from the safe zone, keeping the latest possible departure.

    L(u) = max over outgoing edges (u, v) of:
        min(t_close(u, v), L(v) - travel_time(u, v))      enter before close
        min(t_close(u, v) - travel_time(u, v), L(v) - travel_time(u, v))  clear before close

    Taking the maximum over edges implements rule 4: among several routes we keep the one
    that allows the latest departure.
    """
    if traversal not in (ENTER_BEFORE_CLOSE, CLEAR_BEFORE_CLOSE):
        raise ValueError(f"unknown traversal rule {traversal!r}")
    close = np.asarray(t_close_s, dtype=float)
    close = np.where(np.isnan(close), np.inf, close)
    if close.shape != (graph.n_edges,):
        raise ValueError(f"t_close_s must have one value per edge, got {close.shape}")
    safe = np.asarray(safe, dtype=bool)
    if safe.shape != (graph.n_nodes,):
        raise ValueError(f"safe must have one value per node, got {safe.shape}")

    tt = graph.travel_time_s()
    deadline = np.full(graph.n_nodes, -np.inf)
    next_node = np.full(graph.n_nodes, -1, dtype=int)
    via_edge = np.full(graph.n_nodes, -1, dtype=int)

    radj = graph.reverse_adjacency()
    heap: list[tuple[float, int]] = []
    for s in np.nonzero(safe)[0]:
        deadline[s] = np.inf
        heap.append((-np.inf, int(s)))
    heapq.heapify(heap)

    settled = np.zeros(graph.n_nodes, dtype=bool)
    while heap:
        neg, v = heapq.heappop(heap)
        if settled[v]:
            continue
        settled[v] = True
        lv = -neg
        for u, k in radj[v]:
            limit = close[k] if traversal == ENTER_BEFORE_CLOSE else close[k] - tt[k]
            cand = min(limit, lv - tt[k])
            if cand > deadline[u]:
                deadline[u] = cand
                next_node[u] = v
                via_edge[u] = k
                heapq.heappush(heap, (-cand, u))

    return DeadlineResult(deadline_s=deadline, next_node=next_node, via_edge=via_edge, safe=safe)


def first_closing_edge(route: list[int], t_close_s: np.ndarray) -> int:
    """Index of the edge on the route that closes first. -1 for an empty route."""
    if not route:
        return -1
    close = np.asarray(t_close_s, dtype=float)
    close = np.where(np.isnan(close), np.inf, close)
    return int(min(route, key=lambda k: close[k]))


def combine_scenarios(results: dict[str, DeadlineResult]) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Rule 5: the deadline across the ensemble is the earliest among the scenarios.

    Returns the deadline per node, the range (earliest, latest) per node, and the binding
    scenario per node, which is the one the ensemble deadline and route come from.
    """
    if not results:
        raise ValueError("the ensemble must contain at least one scenario")
    keys = list(results)
    stack = np.vstack([results[k].deadline_s for k in keys])
    earliest = stack.min(axis=0)
    latest = stack.max(axis=0)
    binding = [keys[i] for i in stack.argmin(axis=0)]
    return earliest, np.column_stack([earliest, latest]), binding


def with_blocked_edges(
    t_close_s: np.ndarray,
    blocked: dict[int, float],
) -> np.ndarray:
    """Rule 6: a confirmed report closes the edge from the moment of the report.

    A report can only make a closure earlier, never later, which is what AC-05.4 checks.
    """
    close = np.array(t_close_s, dtype=float, copy=True)
    for k, reported_at_s in blocked.items():
        close[int(k)] = min(close[int(k)], float(reported_at_s))
    return close


def apply_margin(deadline_s: np.ndarray, margin_s: float) -> np.ndarray:
    """Subtract the safety margin (M-05 rule 5). Negative results are clamped to zero,
    which means there was no time to leave even at the moment of the breach."""
    if margin_s is None:
        raise ValueError("the margin is a required parameter, it has no default value")
    if margin_s < 0:
        raise ValueError(f"the margin cannot be negative, got {margin_s}")
    out = np.asarray(deadline_s, dtype=float) - float(margin_s)
    return np.where(np.isfinite(out), np.maximum(out, 0.0), out)
