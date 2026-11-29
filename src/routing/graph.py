"""Road graph for the routing module (M-05).

Time is in seconds from the start of the breach, length in metres (data contract, section 6).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# Speeds during an evacuation, km/h, by OpenStreetMap highway class.
# Values live in configs/params.yaml. This module never invents them.


@dataclass(frozen=True)
class Edge:
    """One directed-capable road segment between two graph nodes."""

    edge_id: str
    u: int
    v: int
    length_m: float
    travel_time_s: float
    highway: str = ""
    bridge: bool = False
    oneway: bool = False
    name: str = ""  # street name, what the card shows after "via"


@dataclass
class RoadGraph:
    """Nodes with coordinates plus the edges that connect them."""

    node_ids: np.ndarray  # original identifiers, shape (n_nodes,)
    lon: np.ndarray
    lat: np.ndarray
    edges: list[Edge]
    x: np.ndarray | None = None  # projected coordinates, metres, local UTM zone
    y: np.ndarray | None = None
    _reverse: list[list[tuple[int, int]]] | None = field(default=None, repr=False)

    @property
    def n_nodes(self) -> int:
        return len(self.node_ids)

    @property
    def n_edges(self) -> int:
        return len(self.edges)

    def reverse_adjacency(self) -> list[list[tuple[int, int]]]:
        """For every node v, the list of (u, edge_index) that can bring you from u into v.

        A two-way edge is usable in both directions. One-way edges are honoured here;
        whether to ignore `oneway` during an evacuation is a configuration decision.
        """
        if self._reverse is None:
            radj: list[list[tuple[int, int]]] = [[] for _ in range(self.n_nodes)]
            for k, e in enumerate(self.edges):
                radj[e.v].append((e.u, k))
                if not e.oneway:
                    radj[e.u].append((e.v, k))
            self._reverse = radj
        return self._reverse

    def travel_time_s(self) -> np.ndarray:
        return np.array([e.travel_time_s for e in self.edges], dtype=float)

    def edge_index(self) -> dict[str, int]:
        return {e.edge_id: k for k, e in enumerate(self.edges)}


def travel_time_from_speed(length_m: float, speed_kmh: float) -> float:
    """Travel time in seconds. Raises on a missing or non-positive speed."""
    if speed_kmh is None or speed_kmh <= 0:
        raise ValueError(f"speed must be positive, got {speed_kmh!r}")
    return float(length_m) / (float(speed_kmh) * 1000.0 / 3600.0)


def build_graph(
    node_ids,
    lon,
    lat,
    edge_rows,
    speeds_kmh: dict[str, float] | None = None,
    x=None,
    y=None,
    ignore_oneway: bool = False,
) -> RoadGraph:
    """Build a graph from rows (edge_id, u, v, length_m, highway, bridge, oneway, travel_time_s?).

    `travel_time_s` may be given directly. Otherwise it is derived from `speeds_kmh`,
    which must contain the highway class of every edge. There is no default speed:
    an unknown class is an error, not a guess.

    `ignore_oneway` drops one-way restrictions, which is the rule during an evacuation and
    also avoids false traps on torn OpenStreetMap fragments. It comes from
    `routing.ignore_oneway` in configs/params.yaml.
    """
    index = {int(n): i for i, n in enumerate(np.asarray(node_ids).tolist())}
    edges: list[Edge] = []
    for row in edge_rows:
        r = dict(row)
        tt = r.get("travel_time_s")
        if tt is None:
            if speeds_kmh is None:
                raise ValueError("either travel_time_s per edge or speeds_kmh is required")
            hw = r.get("highway", "")
            if hw not in speeds_kmh:
                raise KeyError(f"no evacuation speed configured for highway class {hw!r}")
            tt = travel_time_from_speed(r["length_m"], speeds_kmh[hw])
        edges.append(
            Edge(
                edge_id=str(r["edge_id"]),
                u=index[int(r["u"])],
                v=index[int(r["v"])],
                length_m=float(r["length_m"]),
                travel_time_s=float(tt),
                highway=str(r.get("highway", "")),
                bridge=bool(r.get("bridge", False)),
                oneway=False if ignore_oneway else bool(r.get("oneway", False)),
                name=str(r.get("name", "") or ""),
            )
        )
    return RoadGraph(
        node_ids=np.asarray(node_ids),
        lon=np.asarray(lon, dtype=float),
        lat=np.asarray(lat, dtype=float),
        edges=edges,
        x=None if x is None else np.asarray(x, dtype=float),
        y=None if y is None else np.asarray(y, dtype=float),
    )


def nearest_node(graph: RoadGraph, x: float, y: float, projected: bool = True) -> int:
    """Index of the graph node closest to a point (AC-05.5: an address in the flood zone).

    Translating a street name into a point is geocoding and belongs to another module. This
    takes the point and returns the node whose deadline, route and bottleneck apply to it.
    """
    if projected:
        if graph.x is None or graph.y is None:
            raise ValueError("the graph has no projected coordinates")
        dx = graph.x - float(x)
        dy = graph.y - float(y)
    else:
        dx = (graph.lon - float(x)) * np.cos(np.deg2rad(np.asarray(graph.lat, dtype=float)))
        dy = graph.lat - float(y)
    return int(np.argmin(dx * dx + dy * dy))


def node_streets(graph: RoadGraph) -> list[str]:
    """Street name per node, in one pass over the edges.

    A node takes the name of an incident named edge, which is enough for the card and for
    grouping nodes into streets. Junctions of two named streets take the first one seen.
    """
    out = [""] * graph.n_nodes
    for e in graph.edges:
        if not e.name:
            continue
        for node in (e.u, e.v):
            if not out[node]:
                out[node] = e.name
    return out
