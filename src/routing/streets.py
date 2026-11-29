"""Deadlines per street, which is what the workstream asks for and what a card shows.

The data contract holds nodes and edges. A street is a group of nodes that share a name, so
the street level is an aggregation, not a new computation. The published deadline of a
street is deliberately conservative: a low percentile over its nodes, so that most of the
street still has time after that moment, rather than the average.
"""

from __future__ import annotations

import numpy as np

from .graph import RoadGraph


def street_deadlines(
    streets: list[str],
    deadline_s: np.ndarray,
    percentile: float,
    min_nodes: int = 1,
) -> list[dict]:
    """One row per named street, earliest deadline first."""
    if percentile is None:
        raise ValueError("the street percentile is a required parameter")
    deadline = np.asarray(deadline_s, dtype=float)
    by_street: dict[str, list[float]] = {}
    for name, value in zip(streets, deadline):
        if not name or not np.isfinite(value):
            continue
        by_street.setdefault(name, []).append(float(value))

    rows = []
    for name, values in by_street.items():
        if len(values) < min_nodes:
            continue
        arr = np.array(values)
        rows.append(
            {
                "street": name,
                "n_nodes": int(len(arr)),
                "deadline_s": float(np.percentile(arr, percentile)),
                "deadline_earliest_s": float(arr.min()),
                "deadline_latest_s": float(arr.max()),
            }
        )
    rows.sort(key=lambda r: r["deadline_s"])
    return rows


def via_street(graph: RoadGraph, route: list[int]) -> str:
    """The road to name after "via": the named street that carries most of the route."""
    length: dict[str, float] = {}
    for k in route:
        e = graph.edges[k]
        if e.name:
            length[e.name] = length.get(e.name, 0.0) + e.length_m
    if not length:
        return ""
    return max(length.items(), key=lambda kv: kv[1])[0]
