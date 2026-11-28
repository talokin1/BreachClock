"""GeoJSON layers for the map: roads with closure time, deadlines and escape routes.

The routing module owns the plan files of section 6. These layers are a thin view over
them so a map can be drawn without every client reimplementing the lookups.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from .graph import RoadGraph


#: Five decimal places of longitude are about one metre, which is finer than a 100 m model
#: grid needs and keeps the files small enough for a browser to load.
LONLAT_DECIMALS = 5
METRE_DECIMALS = 1


def _coords(graph: RoadGraph, node_index: int, projected: bool) -> list[float]:
    if projected:
        if graph.x is None or graph.y is None:
            raise ValueError("the graph has no projected coordinates")
        return [
            round(float(graph.x[node_index]), METRE_DECIMALS),
            round(float(graph.y[node_index]), METRE_DECIMALS),
        ]
    return [
        round(float(graph.lon[node_index]), LONLAT_DECIMALS),
        round(float(graph.lat[node_index]), LONLAT_DECIMALS),
    ]


#: How many decimals each kind of number keeps in a layer. Full float precision on tens of
#: thousands of features is megabytes of digits nobody reads: seconds to the second, metres
#: of water to the centimetre.
ROUNDING = {"_s": 0, "_m": 2}


def _clean(properties: dict) -> dict:
    """Drop empty values and round numbers. On a real dam this is most of the file size."""
    out = {}
    for key, value in properties.items():
        if value is None or value == "" or value is False:
            continue
        if isinstance(value, float):
            if math.isnan(value):
                continue  # a missing value from a table, same as None
            for suffix, digits in ROUNDING.items():
                if key.endswith(suffix):
                    value = round(value, digits) if digits else round(value)
                    break
        out[key] = value
    return out


def roads_layer(
    graph: RoadGraph,
    edges: pd.DataFrame,
    projected: bool = False,
    only_closing: bool = False,
) -> dict:
    """One line per road segment with the time it closes.

    With `only_closing` the layer holds just the roads the water takes. On a map with a real
    basemap underneath, the rest of the network is already drawn by the tiles, and leaving it
    out is the difference between a page that opens and one that hangs.
    """
    by_id = {e.edge_id: k for k, e in enumerate(graph.edges)}
    features = []
    for row in edges.itertuples(index=False):
        if only_closing and pd.isna(row.t_close_s):
            continue
        k = by_id[row.edge_id]
        e = graph.edges[k]
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [_coords(graph, e.u, projected), _coords(graph, e.v, projected)],
                },
                "properties": _clean({
                    "edge_id": row.edge_id,
                    "highway": e.highway,
                    "name": e.name,
                    "t_close_s": None if pd.isna(row.t_close_s) else round(float(row.t_close_s)),
                }),
            }
        )
    return {"type": "FeatureCollection", "features": features}


def deadlines_layer(graph: RoadGraph, nodes: pd.DataFrame, projected: bool = False) -> dict:
    """One point per node with its departure deadline and zone."""
    index_of_node = {int(n): i for i, n in enumerate(graph.node_ids.tolist())}
    features = []
    for row in nodes.itertuples(index=False):
        i = index_of_node[int(row.node_id)]
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": _coords(graph, i, projected)},
                "properties": _clean({
                    "node_id": int(row.node_id),
                    "safe": bool(row.safe),
                    "deadline_s": None if row.deadline_s is None or pd.isna(row.deadline_s) else float(row.deadline_s),
                    "zone_id": row.zone_id,
                    "first_closing_edge": row.first_closing_edge,
                    "street": getattr(row, "street", ""),
                    "via": getattr(row, "via", ""),
                    "water_depth_m": getattr(row, "water_depth_m", None),
                    "is_refuge": bool(getattr(row, "is_refuge", False)),
                    "refuge_node_id": getattr(row, "refuge_node_id", None),
                    "refuge_deadline_s": getattr(row, "refuge_deadline_s", None),
                    "refuge_depth_m": getattr(row, "refuge_depth_m", None),
                    "refuge_street": getattr(row, "refuge_street", None),
                }),
            }
        )
    return {"type": "FeatureCollection", "features": features}


def routes_layer(
    graph: RoadGraph,
    nodes: pd.DataFrame,
    node_ids: list[int] | None = None,
    projected: bool = False,
    column: str = "route_edges",
    deadline_column: str = "deadline_s",
) -> dict:
    """The escape route of the given nodes as one line each, with the deadline on it.

    With `column="refuge_route_edges"` it draws the way to the refuge instead, which is the
    answer for everyone who has no route out of the flood any more.
    """
    by_id = {e.edge_id: k for k, e in enumerate(graph.edges)}
    index_of_node = {int(n): i for i, n in enumerate(graph.node_ids.tolist())}
    rows = nodes if node_ids is None else nodes[nodes["node_id"].isin(node_ids)]
    features = []
    for row in rows.itertuples(index=False):
        raw = getattr(row, column, None)
        route = list(raw) if raw is not None else []
        if not route:
            continue
        start = index_of_node[int(row.node_id)]
        coords = [_coords(graph, start, projected)]
        cur = start
        for edge_id in route:
            e = graph.edges[by_id[edge_id]]
            nxt = e.v if e.u == cur else e.u
            coords.append(_coords(graph, nxt, projected))
            cur = nxt
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords},
                "properties": {
                    "node_id": int(row.node_id),
                    "deadline_s": (
                        None
                        if getattr(row, deadline_column, None) is None
                        or pd.isna(getattr(row, deadline_column))
                        else float(getattr(row, deadline_column))
                    ),
                    "to_refuge": column != "route_edges",
                    "first_closing_edge": row.first_closing_edge,
                    "street": getattr(row, "street", ""),
                    "via": getattr(row, "via", ""),
                    "route_km": round(
                        sum(graph.edges[by_id[edge_id]].length_m for edge_id in route) / 1000.0, 2
                    ),
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}


#: Zone as a small number in the index. B is split: B1 can still reach high ground, B2 cannot.
ZONE_CODE = {None: 0, "zone_A": 1, "zone_B1": 2, "zone_B2": 3, "zone_C": 4, "zone_B": 5}


def node_index(graph: RoadGraph, nodes: pd.DataFrame, edges: pd.DataFrame) -> dict:
    """A compact index of the whole plan, so a browser can answer about any point itself.

    The deadline search leaves a tree: every node knows the next node on its way out. Sending
    that tree costs one number per node, and the page can then walk it to draw the route for
    a point nobody exported in advance. The alternative, shipping a route per node, is the
    same data repeated thousands of times.

    Strings are sent once in a dictionary and referred to by position, because a street name
    repeats over every node of that street.
    """
    index_of_node = {int(n): i for i, n in enumerate(graph.node_ids.tolist())}
    ends = {
        row.edge_id: (index_of_node[int(row.u)], index_of_node[int(row.v)])
        for row in edges.itertuples(index=False)
    }

    names: list[str] = [""]
    name_at: dict[str, int] = {"": 0}

    def name_id(value) -> int:
        text = "" if value is None or (isinstance(value, float) and math.isnan(value)) else str(value)
        if text not in name_at:
            name_at[text] = len(names)
            names.append(text)
        return name_at[text]

    def first_step(route, here: int) -> int:
        """The next node on a route, read from its first edge."""
        if route is None or len(route) == 0:
            return -1
        u, v = ends[route[0]]
        return v if u == here else u

    def seconds(value):
        return None if value is None or pd.isna(value) else round(float(value))

    size = len(nodes)
    out = {
        "id": [0] * size, "lon": [0.0] * size, "lat": [0.0] * size,
        "deadline": [None] * size, "range_low": [None] * size, "range_high": [None] * size,
        "next": [-1] * size, "street": [0] * size, "via": [0] * size,
        "first_closing_s": [None] * size, "first_closing_street": [0] * size,
        "safe": [0] * size, "dry": [0] * size, "zone": [0] * size, "water_depth": [None] * size,
        "refuge_next": [-1] * size, "refuge_deadline": [None] * size,
        "refuge_depth": [None] * size, "is_refuge": [0] * size,
    }
    closure = {row.edge_id: row.t_close_s for row in edges.itertuples(index=False)}
    for position, row in enumerate(nodes.itertuples(index=False)):
        here = index_of_node[int(row.node_id)]
        out["id"][position] = int(row.node_id)
        out["lon"][position] = round(float(row.lon), LONLAT_DECIMALS)
        out["lat"][position] = round(float(row.lat), LONLAT_DECIMALS)
        out["deadline"][position] = seconds(row.deadline_s)
        low, high = (row.deadline_range_s if row.deadline_range_s is not None else (None, None))
        out["range_low"][position] = seconds(low)
        out["range_high"][position] = seconds(high)
        out["next"][position] = first_step(row.route_edges, here)
        out["street"][position] = name_id(getattr(row, "street", ""))
        out["via"][position] = name_id(getattr(row, "via", ""))
        out["safe"][position] = int(bool(row.safe))
        # Out of the flood: dry ground connected to the outside. Not the safe zone, which
        # keeps a further buffer, and not a dry patch the water surrounds, which is an island.
        out["dry"][position] = int(bool(getattr(row, "can_exit", row.safe)))
        out["zone"][position] = ZONE_CODE.get(row.zone_id, 0)
        bottleneck = getattr(row, "first_closing_edge", None)
        if bottleneck and bottleneck in closure:
            out["first_closing_s"][position] = seconds(closure[bottleneck])
            name = edges.loc[edges["edge_id"] == bottleneck, "name"]
            out["first_closing_street"][position] = name_id(name.iloc[0] if len(name) else "")
        depth = getattr(row, "water_depth_m", None)
        out["water_depth"][position] = (
            None if depth is None or pd.isna(depth) else round(float(depth), 2)
        )
        if "refuge_route_edges" in nodes.columns:
            # The next step towards high ground is stored per node, so the page can draw the
            # way there for anyone, including someone whose own deadline has just passed.
            step = getattr(row, "refuge_next_node_id", None)
            out["refuge_next"][position] = (
                index_of_node[int(step)] if step is not None and not pd.isna(step) else -1
            )
            out["refuge_deadline"][position] = seconds(getattr(row, "refuge_deadline_s", None))
            rdepth = getattr(row, "refuge_depth_m", None)
            out["refuge_depth"][position] = (
                None if rdepth is None or pd.isna(rdepth) else round(float(rdepth), 2)
            )
            out["is_refuge"][position] = int(bool(getattr(row, "is_refuge", False)))

    # `next` points at graph positions, the arrays are in the order of `nodes`: line them up.
    position_of_graph_node = {index_of_node[int(n)]: i for i, n in enumerate(nodes["node_id"])}
    for key in ("next", "refuge_next"):
        out[key] = [position_of_graph_node.get(v, -1) if v >= 0 else -1 for v in out[key]]

    # The edges themselves, so the page can search the graph again at any moment in time:
    # a route found at the start is not the route that is left once the water has taken a
    # district. Flat arrays, with node positions rather than ids, so the browser can build
    # its adjacency without a lookup per edge.
    position = {int(n): i for i, n in enumerate(nodes["node_id"])}
    eu, ev, ett, eclose, ename, erail = [], [], [], [], [], []
    for row in edges.itertuples(index=False):
        u, v = position.get(int(row.u), -1), position.get(int(row.v), -1)
        if u < 0 or v < 0:
            continue  # an edge to a node the plan does not carry
        eu.append(u)
        ev.append(v)
        ett.append(round(float(row.travel_time_s)))
        eclose.append(seconds(row.t_close_s))
        ename.append(name_id(getattr(row, "name", "")))
        # A railway embankment is a route, not a road: the card has to say so.
        erail.append(int(getattr(row, "highway", "") == "railway"))

    return {
        "streets": names,
        "nodes": out,
        "edges": {
            "u": eu, "v": ev, "travel_s": ett, "close_s": eclose, "street": ename, "rail": erail,
        },
    }


def write_map_layers(
    out_dir: Path | str,
    graph: RoadGraph,
    edges: pd.DataFrame,
    nodes: pd.DataFrame,
    synthetic: bool,
    projected: bool = False,
    route_node_ids: list[int] | None = None,
    extra: dict | None = None,
    streets: pd.DataFrame | None = None,
    streets_limit: int = 20,
) -> Path:
    """Write roads.geojson, deadlines.geojson, routes.geojson and map.json into `out_dir`."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    # Everyone safe gets the same answer, so the points layer carries only those at risk:
    # a deadline, a refuge, a zone, or water over them. On a real dam this is the difference
    # between a page that opens and one that does not.
    at_risk = nodes["deadline_s"].notna() | nodes["zone_id"].notna()
    for column in ("refuge_node_id", "is_refuge"):
        if column in nodes.columns:
            at_risk = at_risk | nodes[column].notna() & nodes[column].astype(bool)
    shown = nodes[at_risk]

    layers = {
        "roads.geojson": roads_layer(graph, edges, projected, only_closing=not projected),
        "deadlines.geojson": deadlines_layer(graph, shown, projected),
        "routes.geojson": routes_layer(graph, nodes, route_node_ids, projected),
    }
    if "refuge_route_edges" in nodes.columns:
        trapped = nodes[nodes["refuge_route_edges"].map(lambda r: r is not None and len(r) > 0)]
        layers["refuge_routes.geojson"] = routes_layer(
            graph, trapped, None, projected,
            column="refuge_route_edges", deadline_column="refuge_deadline_s",
        )
        layers["refuges.geojson"] = deadlines_layer(
            graph, nodes[nodes["is_refuge"].fillna(False)], projected
        )
    for name, layer in layers.items():
        # ensure_ascii=False: a Cyrillic street name costs six bytes escaped and two as UTF-8.
        (out / name).write_text(json.dumps(layer, ensure_ascii=False), encoding="utf-8")

    (out / "index.json").write_text(
        json.dumps(node_index(graph, nodes, edges), ensure_ascii=False), encoding="utf-8"
    )

    if streets is not None and len(streets):
        (out / "streets.json").write_text(
            json.dumps(streets.head(streets_limit).to_dict("records"), ensure_ascii=False),
            encoding="utf-8",
        )

    meta = {
        "synthetic": bool(synthetic),
        "crs": "local_m" if projected else "EPSG:4326",
        "nodes_total": int(len(nodes)),
        "nodes_shown": int(len(shown)),
        "nodes_note": "only nodes at risk are drawn: the rest are safe ground",
        "roads_note": (
            "only roads that close are drawn, the basemap carries the rest"
            if not projected
            else "every road is drawn, there is no basemap in the local frame"
        ),
        "layers": sorted(layers),
        "index": "index.json",
        "attribution": "Contains modified Copernicus Sentinel data. Roads: OpenStreetMap contributors, ODbL.",
    }
    if extra:
        meta.update(extra)
    (out / "map.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return out
