"""Road graphs with closure times for the dams of the site's dams page (web/data/flood/routes).

A simplified plan, built from what the flood model published for the site: one arrival raster per
dam. It is not the routing module (src/routing), which needs the depth snapshots of every member.
The rules are the routing module's, with the parameters of configs/params.yaml, except rule 1:

  1. a road closes when first water reaches any cell under it. The arrival raster marks a cell at
     0.15 m (the envelope depth of the model), below the 0.30 m at which the routing module closes
     a road for a car, so these closures are earlier, never later. Bridges do not close.
  2. safe ground is dry ground at least 500 m beyond the flood of the raster (no mainland rule).
  3. an edge can be entered only before it closes.
  5. the deadline of a road point is the latest departure that still reaches safe ground, minus
     the margin of 15 minutes.

The raster is the earliest arrival over the ensemble where the site has one (the deadline layer),
otherwise the single normative scenario.

Run from the repository root:  python scripts/dam_routes.py [gid ...]
Roads are read from the Overpass API once and cached in data/cache/dam_routes/.
"""

from __future__ import annotations

import heapq
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import requests
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parents[1]
FLOOD = ROOT / "web" / "data" / "flood"
OUT = FLOOD / "routes"
CACHE = ROOT / "data" / "cache" / "dam_routes"

# configs/params.yaml of the routing module
SPEEDS_KMH = {"motorway": 60, "trunk": 50, "primary": 40, "secondary": 35, "tertiary": 30,
              "unclassified": 20, "residential": 15, "living_street": 10, "service": 10}
MARGIN_S = 900
SAFE_BUFFER_M = 500
SAMPLE_STEP_M = 50
KEEP_WITHIN_M = 2000          # roads farther than this from the flood are left out, as in the site plan
CAR_BLOCKED = {"no", "private"}
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]


def merc(lat: float) -> float:
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def metres(lon1, lat1, lon2, lat2) -> float:
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lon2 - lon1) * k, lat2 - lat1) * 111320


class Raster:
    """A site raster in EPSG:3857: value = R * 256 + G, alpha 0 where there is none."""

    def __init__(self, path: Path, bounds):
        rgba = np.asarray(Image.open(path).convert("RGBA")).astype(np.int32)
        self.value = rgba[..., 0] * 256 + rgba[..., 1]
        self.on = rgba[..., 3] > 0
        (self.s, self.w), (self.n, self.e) = bounds
        self.h, self.wd = self.on.shape
        self.my0, self.my1 = merc(self.s), merc(self.n)

    def cell(self, lon, lat):
        col = int((lon - self.w) / (self.e - self.w) * self.wd)
        row = int((self.my1 - merc(lat)) / (self.my1 - self.my0) * self.h)
        return (row, col) if 0 <= row < self.h and 0 <= col < self.wd else None

    def at(self, lon, lat):
        c = self.cell(lon, lat)
        return int(self.value[c]) if c is not None and self.on[c] else None


def fetch_roads(gid: int, bounds) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{gid}.json"
    if path.is_file():
        return json.loads(path.read_text("utf-8"))
    (s, w), (n, e) = bounds
    classes = "|".join(SPEEDS_KMH)
    query = (f'[out:json][timeout:240];way["highway"~"^({classes})(_link)?$"]({s},{w},{n},{e});'
             "out body;>;out skel qt;")
    last = None
    for attempt in range(6):
        url = OVERPASS[attempt % len(OVERPASS)]
        try:
            r = requests.post(url, data={"data": query}, headers={"User-Agent": "BreachClock-routing/0.1"}, timeout=300)
            if r.status_code == 200 and r.text.lstrip().startswith("{"):
                path.write_text(r.text, "utf-8")
                return r.json()
            last = f"{url}: {r.status_code}"
        except requests.RequestException as err:
            last = f"{url}: {err}"
        time.sleep(20)
    raise RuntimeError(f"Overpass gave no roads for {gid}: {last}")


def build(dam: dict, raster_path: Path, raster_bounds, raster_label: str, depth_path: Path | None) -> dict:
    arrival = Raster(raster_path, raster_bounds)
    depth = Raster(depth_path, dam["bounds"]) if depth_path and depth_path.is_file() else None
    px_m = float(dam.get("pixel_ground_m") or 100)
    dist_px = ndimage.distance_transform_edt(~arrival.on)   # pixels to the nearest flooded cell
    safe_px, keep_px = SAFE_BUFFER_M / px_m, KEEP_WITHIN_M / px_m

    osm = fetch_roads(dam["gid"], raster_bounds)
    coord = {el["id"]: (el["lon"], el["lat"]) for el in osm["elements"] if el["type"] == "node"}
    ways = []
    for el in osm["elements"]:
        if el["type"] != "way":
            continue
        tags = el.get("tags", {})
        highway = tags.get("highway", "")
        base = highway[:-5] if highway.endswith("_link") else highway
        if base not in SPEEDS_KMH or tags.get("access") in CAR_BLOCKED or tags.get("motor_vehicle") in CAR_BLOCKED:
            continue
        nodes = [i for i in el["nodes"] if i in coord]
        if len(nodes) > 1:
            ways.append((nodes, base, tags.get("name") or tags.get("ref") or "", tags.get("bridge") not in (None, "no")))

    uses: dict[int, int] = {}
    for nodes, *_ in ways:
        for k, i in enumerate(nodes):
            uses[i] = uses.get(i, 0) + (2 if k in (0, len(nodes) - 1) else 1)

    def far(i):   # farther from the flood than the band the plan keeps
        c = arrival.cell(*coord[i])
        return c is None or dist_px[c] > keep_px

    index: dict[int, int] = {}
    lon, lat = [], []
    names: list[str] = [""]
    name_id = {"": 0}
    eu, ev, travel, close, street = [], [], [], [], []

    def node(i):
        if i not in index:
            index[i] = len(lon)
            lon.append(round(coord[i][0], 5))
            lat.append(round(coord[i][1], 5))
        return index[i]

    for nodes, base, name, bridge in ways:
        start = 0
        for k in range(1, len(nodes)):
            if uses[nodes[k]] < 2 and k < len(nodes) - 1:
                continue
            piece = nodes[start:k + 1]
            start = k
            if far(piece[0]) and far(piece[-1]):
                continue
            length, first = 0.0, None
            for a, b in zip(piece, piece[1:]):
                (x1, y1), (x2, y2) = coord[a], coord[b]
                seg = metres(x1, y1, x2, y2)
                length += seg
                if bridge:
                    continue
                steps = max(1, int(math.ceil(seg / SAMPLE_STEP_M)))
                for q in range(steps + 1):
                    t = q / steps
                    v = arrival.at(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
                    if v is not None and (first is None or v < first):
                        first = v
            if length <= 0:
                continue
            if name not in name_id:
                name_id[name] = len(names)
                names.append(name)
            eu.append(node(piece[0]))
            ev.append(node(piece[-1]))
            travel.append(round(length / (SPEEDS_KMH[base] / 3.6), 1))
            close.append(None if first is None else first * 60)
            street.append(name_id[name])

    count = len(lon)
    arrive, safe, dry, water_depth = [], [], [], []
    for i in range(count):
        c = arrival.cell(lon[i], lat[i])
        wet = c is not None and bool(arrival.on[c])
        arrive.append(int(arrival.value[c]) * 60 if wet else None)
        safe.append(1 if not wet and c is not None and dist_px[c] >= safe_px else 0)
        dry.append(0 if wet else 1)
        d = depth.at(lon[i], lat[i]) if depth and wet else None
        water_depth.append(round(d / 10, 1) if d is not None else 0)

    # Latest departure that still reaches safe ground, for every node: one search backwards from
    # the safe ground. Through an edge that closes at C and takes T: leave before C, arrive by the
    # latest departure of the far end.
    adj: list[list[int]] = [[] for _ in range(count)]
    for e in range(len(eu)):
        adj[eu[e]].append(e)
        adj[ev[e]].append(e)
    latest = [-math.inf] * count
    heap = []
    for i in range(count):
        if safe[i]:
            latest[i] = math.inf
            heap.append((-math.inf, i))
    heapq.heapify(heap)
    while heap:
        neg, u = heapq.heappop(heap)
        if -neg < latest[u]:
            continue
        for e in adj[u]:
            v = ev[e] if eu[e] == u else eu[e]
            cand = latest[u] - travel[e]
            if close[e] is not None:
                cand = min(cand, close[e] - 1)
            if cand > latest[v]:
                latest[v] = cand
                heapq.heappush(heap, (-cand, v))
    node_street = [0] * count
    for e in range(len(eu)):
        for i in (eu[e], ev[e]):
            if not node_street[i] and street[e]:
                node_street[i] = street[e]
    deadline = []
    for i in range(count):
        if arrive[i] is None and latest[i] == math.inf:
            deadline.append(None)                          # dry and joined to safe ground by roads that never close
        else:
            limit = latest[i] if latest[i] != math.inf else arrive[i]
            deadline.append(None if limit is None else max(0, int(math.floor(limit - MARGIN_S))) if limit > -math.inf else 0)
    last_close = max([c for c in close if c is not None], default=0)
    return {
        "meta": {
            "gid": dam["gid"], "dam": dam["name"], "synthetic": False, "profile": "car",
            "raster": raster_label, "margin_s": MARGIN_S, "safe_buffer_m": SAFE_BUFFER_M,
            "refuge_max_depth_m": None,
            "rule": "simplified plan: a road closes at first water (0.15 m) in the arrival raster, bridges stay open; "
                    "safe ground is dry ground 500 m beyond that flood; deadline = latest departure that reaches it minus 15 min. "
                    "The routing module has not been run for this dam",
            "speeds_kmh": SPEEDS_KMH,
            "roads": "OpenStreetMap contributors, ODbL, through the Overpass API",
            "counts": {"nodes": count, "edges": len(eu), "nodes_flooded": sum(1 for a in arrive if a is not None),
                       "nodes_safe": int(sum(safe)), "edges_closing": sum(1 for c in close if c is not None)},
            "last_close_s": last_close,
            "country": dam.get("country"), "dam_lonlat": [dam["lon"], dam["lat"]],
            # the raster the plan was built on, for the resident app; path from web/data/flood
            "water": {"file": raster_path.relative_to(FLOOD).as_posix(), "bounds": raster_bounds, "projection": "EPSG:3857",
                      "encoding": "minute = R * 256 + G, alpha 0 where water never arrives"},
        },
        "index": {
            "nodes": {"lon": lon, "lat": lat, "safe": safe, "dry": dry, "deadline": deadline,
                      "range_low": [None] * count, "range_high": [None] * count, "street": node_street,
                      "zone": [0] * count, "water_depth": water_depth, "is_refuge": [0] * count},
            "edges": {"u": eu, "v": ev, "travel_s": travel, "close_s": close, "street": street},
            "streets": names,
        },
    }


def main(argv: list[str]) -> None:
    eu = json.loads((FLOOD / "eu" / "index.json").read_text("utf-8"))
    by_gid = {d["gid"]: d for d in eu["dams"]}
    showcase = {d["gid"]: d for d in json.loads((FLOOD / "showcase" / "index.json").read_text("utf-8"))["dams"]}
    cems = {json.loads((FLOOD / "cems" / s / "compare.json").read_text("utf-8"))["gid"]: s for s in ("salto", "turano")}
    wanted = [int(a) for a in argv] or sorted(set(showcase) | set(cems))
    OUT.mkdir(parents=True, exist_ok=True)
    listing = {}
    for gid in wanted:
        dam = by_gid[gid]
        if gid in cems:
            cmp = json.loads((FLOOD / "cems" / cems[gid] / "compare.json").read_text("utf-8"))
            raster, bounds, label = FLOOD / "cems" / cems[gid] / "worst.png", cmp["bounds"], f"earliest arrival of {cmp['stats']['members']} ensemble members"
        elif gid in showcase:
            ens = json.loads((FLOOD / showcase[gid]["path"] / "ensemble.json").read_text("utf-8"))
            raster, bounds, label = FLOOD / showcase[gid]["path"] / "earliest.png", ens["bounds"], f"earliest arrival of {ens['n_members']} ensemble members"
        else:
            raster, bounds, label = FLOOD / dam["path"] / "arrival.png", dam["bounds"], "the single normative scenario"
        plan = build(dam, raster, bounds, label, FLOOD / dam["path"] / "depth.png" if dam.get("path") else None)
        (OUT / f"{gid}.json").write_text(json.dumps(plan, ensure_ascii=False, separators=(",", ":")), "utf-8")
        listing[str(gid)] = plan["meta"]["counts"] | {"raster": label}
        print(gid, dam["name"], plan["meta"]["counts"], round((OUT / f"{gid}.json").stat().st_size / 1e6, 2), "MB")
    index_path = OUT / "index.json"
    have = json.loads(index_path.read_text("utf-8")) if index_path.is_file() else {}
    have.update(listing)
    index_path.write_text(json.dumps(dict(sorted(have.items(), key=lambda kv: int(kv[0]))), indent=1), "utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
