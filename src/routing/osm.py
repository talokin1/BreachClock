"""Road graph from an OpenStreetMap extract (Overpass JSON).

Preparing the domain is M-01's job. This loader exists so the routing module can be run on
a real road network before that module is written, and so the rules the earlier Kakhovka run
applied to the graph are written down in code rather than in a script:

- roads closed to cars are dropped (`access=no`, `motor_vehicle=no|private`), which is how
  the destroyed Antonivskyi and Darivskyi bridges leave the graph;
- a way is split into one edge per consecutive pair of nodes, so an edge is a straight
  segment and closure can be read cell by cell under it;
- one-way restrictions can be ignored, which is the rule during an evacuation.

OpenStreetMap data is ODbL. Every screen that shows it must carry the attribution.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from .graph import RoadGraph, build_graph

CAR_BLOCKED = {"no", "private"}
FOOT_BLOCKED = {"no", "private"}
TRUTHY_ONEWAY = {"yes", "true", "1", "-1"}

#: Where a person can walk when they have no car (F-12). Everything a car can use, plus the
#: paths that only exist for people, minus the motorway, which is neither legal nor safe on
#: foot. Walking speed does not depend on the class, so these are not in the speed table.
WALKABLE = {
    "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
    "living_street", "pedestrian", "footway", "path", "track", "steps", "service",
}
CAR_PROFILE = "car"
WALK_PROFILE = "walk"

#: A railway embankment stays above the water and in 2023 people did walk out along one. It
#: is also an active railway: trespassing, no footing between sleepers, bridges with no deck
#: for walking. So it is never part of the network unless a human switches it on, and the
#: parameter sits in configs/params.yaml with that warning next to it.
RAILWAY_CLASS = "railway"


def load_overpass(path: Path | str) -> dict:
    """Read an Overpass JSON answer. The file is data, never code: only json.load touches it."""
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _utm_zone(lon: float) -> int:
    return int((lon + 180.0) // 6.0) + 1


def to_utm(lon: np.ndarray, lat: np.ndarray, zone: int | None = None, north: bool | None = None):
    """Project longitude and latitude to a local UTM zone, metres.

    A plain transverse Mercator on the WGS84 ellipsoid, which is what UTM is. It is written
    out here so the module does not need a projection library for one formula, and it is
    checked against pyproj in the tests when pyproj is available.
    """
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    if zone is None:
        zone = _utm_zone(float(np.median(lon)))
    if north is None:
        north = bool(np.median(lat) >= 0)

    a = 6378137.0
    f = 1 / 298.257223563
    e2 = f * (2 - f)
    k0 = 0.9996
    lon0 = math.radians(zone * 6 - 183)

    phi = np.radians(lat)
    lam = np.radians(lon) - lon0
    n = a / np.sqrt(1 - e2 * np.sin(phi) ** 2)
    t = np.tan(phi) ** 2
    c = e2 / (1 - e2) * np.cos(phi) ** 2
    A = np.cos(phi) * lam

    e4, e6 = e2 * e2, e2 * e2 * e2
    m = a * (
        (1 - e2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * phi
        - (3 * e2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024) * np.sin(2 * phi)
        + (15 * e4 / 256 + 45 * e6 / 1024) * np.sin(4 * phi)
        - (35 * e6 / 3072) * np.sin(6 * phi)
    )

    x = k0 * n * (A + (1 - t + c) * A**3 / 6 + (5 - 18 * t + t**2 + 72 * c - 58 * e2 / (1 - e2)) * A**5 / 120) + 500_000.0
    y = k0 * (
        m
        + n * np.tan(phi) * (
            A**2 / 2
            + (5 - t + 9 * c + 4 * c**2) * A**4 / 24
            + (61 - 58 * t + t**2 + 600 * c - 330 * e2 / (1 - e2)) * A**6 / 720
        )
    )
    if not north:
        y = y + 10_000_000.0
    return x, y, zone, north


def graph_from_overpass(
    data: dict,
    speeds_kmh: dict[str, float],
    ignore_oneway: bool = True,
    drop_car_blocked: bool = True,
    source: str = "the Overpass API",
    profile: str = CAR_PROFILE,
    walking_speed_kmh: float | None = None,
    use_railways: bool = False,
) -> tuple[RoadGraph, list[np.ndarray], dict]:
    """Build the graph, the geometry of every edge and a summary of what was dropped.

    `profile` is "car" or "walk". The walking graph keeps the paths that only exist for
    people, drops the motorway and whatever carries `foot=no`, and gives every edge the same
    speed, because a pedestrian does not walk faster on a trunk road.
    """
    if profile not in (CAR_PROFILE, WALK_PROFILE):
        raise ValueError(f"unknown profile {profile!r}")
    if profile == WALK_PROFILE:
        if not walking_speed_kmh:
            raise ValueError("the walking profile needs walking_speed_kmh, it has no default")
        speeds_kmh = {cls: float(walking_speed_kmh) for cls in WALKABLE}
        if use_railways:
            speeds_kmh[RAILWAY_CLASS] = float(walking_speed_kmh)
        ignore_oneway = True  # one-way streets do not apply to someone on foot
    elif use_railways:
        raise ValueError("railways are only ever a walking route, never a driving one")
    elements = data.get("elements", [])
    coords = {
        int(e["id"]): (float(e["lon"]), float(e["lat"]))
        for e in elements
        if e.get("type") == "node" and "lon" in e and "lat" in e
    }
    ways = [e for e in elements if e.get("type") == "way" and e.get("nodes")]

    dropped_access, dropped_missing_speed, dropped_geometry = 0, 0, 0
    used_nodes: dict[int, int] = {}
    node_lon: list[float] = []
    node_lat: list[float] = []
    edge_rows = []

    def node_index(osm_id: int) -> int:
        if osm_id not in used_nodes:
            lon, lat = coords[osm_id]
            used_nodes[osm_id] = len(node_lon)
            node_lon.append(lon)
            node_lat.append(lat)
        return used_nodes[osm_id]

    railways = 0
    for way in ways:
        tags = way.get("tags", {})
        highway = tags.get("highway", "")
        base = highway[:-5] if highway.endswith("_link") else highway
        if not highway and tags.get("railway") in ("rail", "narrow_gauge"):
            if not use_railways:
                continue
            base = RAILWAY_CLASS
            railways += 1
        blocked = tags.get("access") in CAR_BLOCKED or (
            tags.get("foot") in FOOT_BLOCKED
            if profile == WALK_PROFILE
            else tags.get("motor_vehicle") in CAR_BLOCKED
        )
        if drop_car_blocked and blocked:
            dropped_access += 1
            continue
        if base not in speeds_kmh:
            dropped_missing_speed += 1
            continue
        oneway = False if ignore_oneway else tags.get("oneway", "no") in TRUTHY_ONEWAY
        bridge = tags.get("bridge", "no") not in ("no", "")
        name = tags.get("name") or tags.get("ref") or ""

        nodes = [n for n in way["nodes"] if int(n) in coords]
        if len(nodes) < 2:
            dropped_geometry += 1
            continue
        for a, b in zip(nodes, nodes[1:]):
            u, v = node_index(int(a)), node_index(int(b))
            if u == v:
                continue
            edge_rows.append(
                {
                    "edge_id": f"w{way['id']}-{u}-{v}",
                    "u": u,
                    "v": v,
                    "highway": base,
                    "name": name,
                    "bridge": bridge,
                    "oneway": oneway,
                    "length_m": 0.0,  # filled in below from the projected coordinates
                }
            )

    lon = np.array(node_lon)
    lat = np.array(node_lat)
    if len(lon):
        x, y, zone, north = to_utm(lon, lat)
    else:
        # Nothing usable was left. The zone still comes from the extract, so an empty result
        # carries the same projection as a full one.
        all_lon = np.array([c[0] for c in coords.values()]) if coords else np.array([0.0])
        all_lat = np.array([c[1] for c in coords.values()]) if coords else np.array([0.0])
        _, _, zone, north = to_utm(all_lon, all_lat)
        x, y = lon, lat
    for row in edge_rows:
        dx = x[row["u"]] - x[row["v"]]
        dy = y[row["u"]] - y[row["v"]]
        row["length_m"] = float(math.hypot(dx, dy))

    graph = build_graph(
        list(range(len(lon))), lon, lat, edge_rows, speeds_kmh=speeds_kmh, x=x, y=y,
        ignore_oneway=ignore_oneway,
    )
    geometries = [
        np.array([[x[e.u], y[e.u]], [x[e.v], y[e.v]]]) for e in graph.edges
    ]
    summary = {
        "profile": profile,
        "ways_read": len(ways),
        "ways_dropped_closed_to_cars": dropped_access,
        "ways_dropped_unknown_highway_class": dropped_missing_speed,
        "ways_dropped_without_geometry": dropped_geometry,
        "railway_ways_used": railways,
        "nodes": graph.n_nodes,
        "edges": graph.n_edges,
        "total_length_km": round(sum(e.length_m for e in graph.edges) / 1000.0, 1),
        "utm_zone": zone,
        "northern_hemisphere": north,
        "attribution": f"Roads: OpenStreetMap contributors, ODbL, via {source}",
    }
    return graph, geometries, summary


def from_utm(x: np.ndarray, y: np.ndarray, zone: int, north: bool = True):
    """Inverse of `to_utm`: metres back to longitude and latitude.

    Needed because the plan is computed in the local metric frame while a map and the alert
    layers speak longitude and latitude.
    """
    x = np.asarray(x, dtype=float) - 500_000.0
    y = np.asarray(y, dtype=float)
    if not north:
        y = y - 10_000_000.0

    a = 6378137.0
    f = 1 / 298.257223563
    e2 = f * (2 - f)
    k0 = 0.9996
    lon0 = math.radians(zone * 6 - 183)

    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    m = y / k0
    mu = m / (a * (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256))
    phi1 = (
        mu
        + (3 * e1 / 2 - 27 * e1**3 / 32) * np.sin(2 * mu)
        + (21 * e1**2 / 16 - 55 * e1**4 / 32) * np.sin(4 * mu)
        + (151 * e1**3 / 96) * np.sin(6 * mu)
        + (1097 * e1**4 / 512) * np.sin(8 * mu)
    )
    c1 = e2 / (1 - e2) * np.cos(phi1) ** 2
    t1 = np.tan(phi1) ** 2
    n1 = a / np.sqrt(1 - e2 * np.sin(phi1) ** 2)
    r1 = a * (1 - e2) / (1 - e2 * np.sin(phi1) ** 2) ** 1.5
    d = x / (n1 * k0)

    lat = phi1 - (n1 * np.tan(phi1) / r1) * (
        d**2 / 2
        - (5 + 3 * t1 + 10 * c1 - 4 * c1**2 - 9 * e2 / (1 - e2)) * d**4 / 24
        + (61 + 90 * t1 + 298 * c1 + 45 * t1**2 - 252 * e2 / (1 - e2) - 3 * c1**2) * d**6 / 720
    )
    lon = lon0 + (
        d
        - (1 + 2 * t1 + c1) * d**3 / 6
        + (5 - 2 * c1 + 28 * t1 - 3 * c1**2 + 8 * e2 / (1 - e2) + 24 * t1**2) * d**5 / 120
    ) / np.cos(phi1)
    return np.degrees(lon), np.degrees(lat)
