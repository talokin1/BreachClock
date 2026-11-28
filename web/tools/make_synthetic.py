"""SYNTHETIC demo data for the web clients (console and resident app).

This is NOT the flood model (src/hydro) and NOT the routing module (src/routing).
It builds a made-up valley so the screens can be built before real results exist.
Water arrival time is a closed-form formula, not a hydraulic computation.
Deadlines use the backward search described in the routing specification, so the
screens show numbers that behave like real ones (bridge closes before the house floods).

Every output file carries "synthetic": true and the screens show a SYNTHETIC label.
The constants below are fixed for the demo and are not tuned to any result.

Run:  python web/tools/make_synthetic.py
Writes web/synthetic/plan.json (resident offline package) and web/synthetic/console.json.
"""

from __future__ import annotations

import hashlib
import heapq
import json
import math
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "synthetic"

# ---- SYNTHETIC constants (made up, not parameters of the real model) ----
# Local metres -> degrees around (0, 0). The valley is fictional, placed at "Null Island".
M_PER_DEG_LON = 111_320.0
M_PER_DEG_LAT = 110_574.0
DAM_Y = 12_000.0            # dam axis, water flows south from here
CELL_M = 250.0              # display grid for the water layer
GRID_X = (-5_000.0, 5_000.0)
GRID_Y = (-7_000.0, DAM_Y)
WEST_HALF_WIDTH_M = 6_000.0  # west bank is low, all of it floods
CAR_SPEED_MS = 40 / 3.6
WALK_SPEED_MS = 1.2
SAMPLE_STEP_M = 50.0
BREACH_AT = "2026-11-29T02:00:00+01:00"  # synthetic event time
UTC_OFFSET_MIN = 60

# Scenario ensemble: wave speed down the valley, lateral spread speed, east extent factor.
SCENARIOS = [
    {"scenario_id": "S1", "label": "fastest", "v": 3.0, "vl": 0.6, "east": 1.00},
    {"scenario_id": "S2", "label": "median", "v": 2.4, "vl": 0.5, "east": 0.95},
    {"scenario_id": "S3", "label": "slowest", "v": 1.8, "vl": 0.4, "east": 0.85},
]

# Nodes: id, name, x, y, population (synthetic).
NODES = [
    ("W0", "Upper Willow", -1200, 9500, 300),
    ("W1", "Riverside", -1000, 6000, 1400),
    ("W2", "Mill End", -1000, 2000, 600),
    ("W3", "Lowmeadow", -1000, -2000, 900),
    ("W4", "South Fields", -1200, -5500, 200),
    ("F1", "Oak Farm", -2800, 4500, 80),
    ("F2", "Orchard Lane", -2200, -2600, 250),
    ("F3", "Marsh End", -3000, -5000, 60),
    ("M1", "Northbank", 1200, 6000, 700),
    ("M2", "Millford", 1200, 2000, 1800),
    ("M3", "Southbank", 1200, -2000, 500),
    ("E1", "High ground north", 3800, 7500, 0),
    ("E2", "High ground centre", 3800, 2500, 0),
    ("E3", "High ground south", 3800, -2500, 0),
    ("E4", "High ground south-east", 3800, -5500, 0),
    ("I1", "Willow Island", -150, 10600, 40),  # no road link, reachable only by boat
]

# Edges: u, v, road name.
EDGES = [
    ("W0", "W1", "West Bank Road"),
    ("W1", "W2", "West Bank Road"),
    ("W2", "W3", "West Bank Road"),
    ("W3", "W4", "West Bank Road"),
    ("W1", "F1", "Oak Lane"),
    ("F2", "W3", "Orchard Lane"),
    ("F2", "F3", "Marsh Track"),
    ("F3", "W4", "Marsh Track"),
    ("W1", "M1", "North Bridge"),
    ("W2", "M2", "Mill Bridge"),
    ("W3", "M3", "South Bridge"),
    ("M1", "M2", "East Bank Road"),
    ("M2", "M3", "East Bank Road"),
    ("M1", "E1", "Ridge Road North"),
    ("M2", "E2", "Ridge Road"),
    ("M3", "E3", "Ridge Road South"),
    ("M3", "E4", "Quarry Road"),
    ("E1", "E2", "Ridge Top Road"),
    ("E2", "E3", "Ridge Top Road"),
    ("E3", "E4", "Ridge Top Road"),
]

FEATURED_NODE = "F2"  # the street shown in the demo card

# Field reports (synthetic). Times in seconds from the breach.
REPORTS = [
    {
        "report_id": "R1",
        "edge": ("W2", "M2"),
        "reported_s": 1200,
        "note": "Mill Bridge blocked",
        "osnma_status": "failed",
        "trust": "low",
        "trust_reason": "OSNMA authentication failed, position may be spoofed",
        "spoof_offset_m": (2600, 900),  # claimed position is off the road
    },
    {
        "report_id": "R2",
        "edge": ("W3", "M3"),
        "reported_s": 2400,
        "note": "South Bridge blocked by debris",
        "osnma_status": "authenticated",
        "trust": "high",
        "trust_reason": "Galileo OSNMA authenticated, position on the reported road",
        "spoof_offset_m": (0, 0),
    },
]

# Synthetic placeholder alert texts. The alerts module produces the real ones (human approval G4).
ALERT_TEXT = {
    "A": "Dam failure. Leave now by your planned route to high ground.",
    "B": "Dam failure. No safe road left. Go to upper floors and wait for rescue.",
    "C": "Dam failure nearby. Stay out of the valley. Keep roads clear.",
}
INSTRUCTION = {"A": "EVACUATE", "B": "SHELTER_UP", "C": "PREPARE"}


def to_lonlat(x: float, y: float) -> list[float]:
    return [round(x / M_PER_DEG_LON, 6), round(y / M_PER_DEG_LAT, 6)]


def arrival_s(x: float, y: float, sc: dict) -> float | None:
    """SYNTHETIC water arrival time at a point, or None if water never reaches it."""
    d = DAM_Y - y
    if d < 0:
        return None
    east_half = (1500.0 + 0.05 * d) * sc["east"]
    if x >= 0 and x > east_half:
        return None
    if x < 0 and -x > WEST_HALF_WIDTH_M:
        return None
    return d / sc["v"] + abs(x) / sc["vl"]


def min_arrival_on_segment(a: tuple, b: tuple, sc: dict) -> float | None:
    length = math.dist(a, b)
    n = max(1, int(length // SAMPLE_STEP_M))
    best = None
    for i in range(n + 1):
        t = i / n
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        # include the river channel crossing exactly
        val = arrival_s(*p, sc)
        if val is not None and (best is None or val < best):
            best = val
    if (a[0] < 0 < b[0]) or (b[0] < 0 < a[0]):
        t = -a[0] / (b[0] - a[0])
        val = arrival_s(0.0, a[1] + (b[1] - a[1]) * t, sc)
        if val is not None and (best is None or val < best):
            best = val
    return best


def latest_departure(node_ids, adj, t_close, node_flood, safe, speed):
    """Backward search from the safe zone (routing spec, rules 3 and 4).

    deadline[u] = max over edges (u, v) of min(t_close[e], deadline[v] - travel_time),
    also capped by the time the node itself floods. Safe nodes have no deadline (inf).
    Returns deadline and the next hop for every node.
    """
    inf = float("inf")
    dl = {n: (inf if n in safe else -inf) for n in node_ids}
    nxt: dict[str, tuple[str, str] | None] = {n: None for n in node_ids}
    heap = [(-inf, n) for n in safe]
    heapq.heapify(heap)
    done = set()
    while heap:
        neg, v = heapq.heappop(heap)
        if v in done:
            continue
        done.add(v)
        for u, eid, length in adj[v]:
            if u in safe or u in done:
                continue
            tc = t_close[eid]
            cand = min(tc if tc is not None else inf, dl[v] - length / speed)
            nf = node_flood[u]
            if nf is not None:
                cand = min(cand, nf)
            if cand > dl[u]:
                dl[u] = cand
                nxt[u] = (v, eid)
                heapq.heappush(heap, (-cand, u))
    return dl, nxt


def route_of(n, nxt, safe):
    edges, seen = [], set()
    while n not in safe and nxt[n] is not None and n not in seen:
        seen.add(n)
        v, eid = nxt[n]
        edges.append(eid)
        n = v
    return edges


def convex_hull(points):
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def zone_polygon(xy_list, pad=500.0):
    pts = []
    for x, y in xy_list:
        for k in range(12):
            a = 2 * math.pi * k / 12
            pts.append((round(x + pad * math.cos(a), 1), round(y + pad * math.sin(a), 1)))
    hull = convex_hull(pts)
    ring = [to_lonlat(*p) for p in hull]
    ring.append(ring[0])
    return {"type": "Polygon", "coordinates": [ring]}


def placeholder_camf_bits(zone_id: str) -> str:
    """SYNTHETIC placeholder, 122 bits derived from a hash. Not an encoded CAMF message."""
    h = hashlib.sha256(f"synthetic-camf-{zone_id}".encode()).digest()
    bits = "".join(f"{b:08b}" for b in h)
    return bits[:122]


def r(v):
    if v is None or v == float("inf") or v == -float("inf"):
        return None
    return round(v)


def build():
    xy = {n[0]: (float(n[2]), float(n[3])) for n in NODES}
    node_ids = [n[0] for n in NODES]
    edge_ids = [f"{u}-{v}" for u, v, _ in EDGES]
    lengths = {f"{u}-{v}": math.dist(xy[u], xy[v]) for u, v, _ in EDGES}
    adj = {n: [] for n in node_ids}
    for u, v, _ in EDGES:
        eid = f"{u}-{v}"
        adj[u].append((v, eid, lengths[eid]))
        adj[v].append((u, eid, lengths[eid]))

    # Per scenario: edge closure and node flood time.
    tclose_sc = {}
    nflood_sc = {}
    for sc in SCENARIOS:
        sid = sc["scenario_id"]
        tclose_sc[sid] = {f"{u}-{v}": min_arrival_on_segment(xy[u], xy[v], sc) for u, v, _ in EDGES}
        nflood_sc[sid] = {n: arrival_s(*xy[n], sc) for n in node_ids}

    safe = {n for n in node_ids if all(nflood_sc[s][n] is None for s in nflood_sc)}

    def ensemble(extra_close=None):
        """Deadlines for both profiles; extra_close = {edge_id: time} from confirmed reports."""
        extra_close = extra_close or {}
        out = {}
        for profile, speed in (("car", CAR_SPEED_MS), ("walk", WALK_SPEED_MS)):
            per = {}
            for sid in tclose_sc:
                tc = dict(tclose_sc[sid])
                for eid, t in extra_close.items():
                    tc[eid] = t if tc[eid] is None else min(tc[eid], t)
                per[sid] = (latest_departure(node_ids, adj, tc, nflood_sc[sid], safe, speed), tc)
            out[profile] = per
        return out

    def node_records(ens):
        recs = []
        tclose_min = {}
        for eid in edge_ids:
            vals = [ens["car"][s][1][eid] for s in ens["car"] if ens["car"][s][1][eid] is not None]
            tclose_min[eid] = min(vals) if vals else None
        for n in node_ids:
            rec = {}
            for profile in ("car", "walk"):
                per = ens[profile]
                dls = [per[s][0][0][n] for s in per]
                earliest_sid = min(per, key=lambda s: per[s][0][0][n])
                route = route_of(n, per[earliest_sid][0][1], safe)
                if n in safe:
                    deadline, rng, route, first = None, None, [], None
                elif min(dls) <= 0 or per[earliest_sid][0][1][n] is None:
                    deadline, rng, route, first = None, None, [], None  # no route left
                else:
                    deadline = min(dls)  # margin: 0 in synthetic data
                    rng = [r(min(dls)), r(max(dls))]
                    closes = [(tclose_min[e], e) for e in route if tclose_min[e] is not None]
                    first = min(closes)[1] if closes else None
                key = "" if profile == "car" else "_walk"
                rec[f"deadline_s{key}"] = r(deadline)
                rec[f"deadline_range_s{key}"] = rng
                rec[f"route_edges{key}"] = route
                rec[f"first_closing_edge{key}"] = first
            floods = [nflood_sc[s][n] for s in nflood_sc if nflood_sc[s][n] is not None]
            rec["flood_s"] = r(min(floods)) if floods else None
            recs.append((n, rec))
        return recs, tclose_min

    def classify(n, rec):
        if n in safe:
            neighbours_flood = any(nb not in safe for nb, _, _ in adj[n])
            return "C" if neighbours_flood else None
        return "A" if rec["deadline_s"] is not None else "B"

    base_ens = ensemble()
    base_nodes, base_tclose = node_records(base_ens)
    names = {n[0]: n[1] for n in NODES}
    pops = {n[0]: n[4] for n in NODES}
    edge_name = {f"{u}-{v}": name for u, v, name in EDGES}

    def nodes_json(recs):
        out = []
        for n, rec in recs:
            out.append({
                "node_id": n,
                "name": names[n],
                "lonlat": to_lonlat(*xy[n]),
                "safe": n in safe,
                "zone_id": classify(n, rec),
                "population": pops[n],
                **rec,
            })
        return out

    def edges_json(tclose_min, ens):
        out = []
        for u, v, name in EDGES:
            eid = f"{u}-{v}"
            out.append({
                "edge_id": eid,
                "u": u,
                "v": v,
                "name": name,
                "bridge": name.endswith("Bridge"),
                "length_m": round(lengths[eid]),
                "travel_time_s": round(lengths[eid] / CAR_SPEED_MS),
                "travel_time_walk_s": round(lengths[eid] / WALK_SPEED_MS),
                "t_close_s": r(tclose_min[eid]),
                "t_close_by_scenario": {s: r(ens["car"][s][1][eid]) for s in ens["car"]},
                "geometry": [to_lonlat(*xy[u]), to_lonlat(*xy[v])],
            })
        return out

    nodes = nodes_json(base_nodes)
    edges = edges_json(base_tclose, base_ens)

    # Zones as polygons around their nodes.
    zone_feats = []
    for zid in ("A", "B", "C"):
        members = [n for n in nodes if n["zone_id"] == zid]
        if not members:
            continue
        dls = [m["deadline_s"] for m in members if m["deadline_s"] is not None]
        zone_feats.append({
            "type": "Feature",
            "properties": {
                "zone_id": zid,
                "zone_class": zid,
                "instruction_code": INSTRUCTION[zid],
                "deadline_min_s": min(dls) if dls else None,
                "population": sum(m["population"] for m in members),
                "nodes": [m["node_id"] for m in members],
            },
            "geometry": zone_polygon([xy[m["node_id"]] for m in members]),
        })
    zones = {"type": "FeatureCollection", "features": zone_feats}

    meta = {
        "synthetic": True,
        "synthetic_note": "SYNTHETIC demo data from web/tools/make_synthetic.py. Fictional valley, not a model result.",
        "hindcast": False,
        "dam": {"dam_id": "synthetic_valley", "name": "Synthetic Valley Dam", "lonlat": to_lonlat(0, DAM_Y)},
        "event": {"breach_at": BREACH_AT, "utc_offset_min": UTC_OFFSET_MIN},
        "margin_s": 0,
    }

    meta["river"] = {"type": "Feature", "properties": {"name": "river (synthetic)"},
                     "geometry": {"type": "LineString",
                                  "coordinates": [to_lonlat(0, DAM_Y), to_lonlat(0, GRID_Y[0])]}}

    plan = {
        "version": 1,
        "created_at": "2026-11-28T12:00:00+01:00",
        **meta,
        "featured_node": FEATURED_NODE,
        "nodes": nodes,
        "scenario_count": len(SCENARIOS),
        "edges": [{k: e[k] for k in ("edge_id", "u", "v", "name", "bridge", "length_m", "travel_time_s",
                                     "travel_time_walk_s", "t_close_s", "geometry")} for e in edges],
        "zones": zones,
    }

    # Water layer for the console: cells with arrival per scenario.
    cells = []
    ny = int((GRID_Y[1] - GRID_Y[0]) // CELL_M)
    nx = int((GRID_X[1] - GRID_X[0]) // CELL_M)
    for j in range(ny):
        for i in range(nx):
            x0 = GRID_X[0] + i * CELL_M
            y0 = GRID_Y[0] + j * CELL_M
            cx, cy = x0 + CELL_M / 2, y0 + CELL_M / 2
            arr = {sc["scenario_id"]: arrival_s(cx, cy, sc) for sc in SCENARIOS}
            if all(a is None for a in arr.values()):
                continue
            ring = [to_lonlat(x0, y0), to_lonlat(x0 + CELL_M, y0), to_lonlat(x0 + CELL_M, y0 + CELL_M),
                    to_lonlat(x0, y0 + CELL_M), to_lonlat(x0, y0)]
            props = {f"a_{s}": (round(a) if a is not None else 10**9) for s, a in arr.items()}
            cells.append({"type": "Feature", "properties": props,
                          "geometry": {"type": "Polygon", "coordinates": [ring]}})
    water = {"type": "FeatureCollection", "features": cells}
    reservoir = {"type": "Feature", "properties": {},
                 "geometry": {"type": "Polygon", "coordinates": [[
                     to_lonlat(-2500, DAM_Y), to_lonlat(2500, DAM_Y), to_lonlat(3500, DAM_Y + 4000),
                     to_lonlat(-3000, DAM_Y + 4500), to_lonlat(-2500, DAM_Y)]]}}

    # Reports and the plan after each confirmed report.
    reports = []
    after = {}
    for rep in REPORTS:
        eid = f"{rep['edge'][0]}-{rep['edge'][1]}"
        ax, ay = xy[rep["edge"][0]]
        bx, by = xy[rep["edge"][1]]
        px = (ax + bx) / 2 + rep["spoof_offset_m"][0]
        py = (ay + by) / 2 + rep["spoof_offset_m"][1]
        reports.append({
            "report_id": rep["report_id"],
            "edge_id": eid,
            "edge_name": edge_name[eid],
            "reported_s": rep["reported_s"],
            "position": to_lonlat(px, py),
            "note": rep["note"],
            "osnma_status": rep["osnma_status"],
            "trust": rep["trust"],
            "trust_reason": rep["trust_reason"],
            "confirmed_by_operator": False,
            "synthetic": True,
        })
        ens = ensemble({eid: rep["reported_s"]})
        recs, tcl = node_records(ens)
        after[rep["report_id"]] = {"nodes": nodes_json(recs), "edges": edges_json(tcl, ens)}

    # Ranking: people at nodes where water arrives in under 60 min (synthetic stand-in for GHS-POP cells).
    ranking = []
    for n in nodes:
        if n["population"] <= 0:
            continue
        lt60 = n["flood_s"] is not None and n["flood_s"] < 3600
        ranking.append({"settlement": n["name"], "node_id": n["node_id"], "population": n["population"],
                        "people_lt60": n["population"] if lt60 else 0, "flood_s": n["flood_s"]})
    ranking.sort(key=lambda x: (-x["people_lt60"], x["flood_s"] if x["flood_s"] is not None else 10**9))

    alerts = []
    for z in zone_feats:
        zid = z["properties"]["zone_id"]
        alerts.append({
            "zone_id": zid,
            "status": "draft",
            "synthetic": True,
            "cap_text": ALERT_TEXT[zid],
            "camf_bits": placeholder_camf_bits(zid),
            "camf_decoded": {
                "message_type": "Alert",
                "hazard": "Dam failure / flood",
                "severity": "Extreme" if zid != "C" else "Severe",
                "instruction": INSTRUCTION[zid],
                "area": f"ellipse around zone {zid}",
                "note": "SYNTHETIC placeholder until the alerts module encodes real CAMF",
            },
        })

    console = {
        "version": 1,
        "created_at": plan["created_at"],
        **meta,
        "featured_node": FEATURED_NODE,
        "scenarios": [{"scenario_id": s["scenario_id"], "label": s["label"]} for s in SCENARIOS],
        "time_max_s": 4 * 3600,
        "nodes": nodes,
        "edges": edges,
        "zones": zones,
        "water": water,
        "reservoir": reservoir,
        "ranking": ranking,
        "alerts": alerts,
        "reports": reports,
        "after_report": after,
    }
    return plan, console


def main():
    plan, console = build()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "plan.json").write_text(json.dumps(plan, separators=(",", ":")), encoding="utf-8")
    (OUT_DIR / "console.json").write_text(json.dumps(console, separators=(",", ":")), encoding="utf-8")
    f = next(n for n in plan["nodes"] if n["node_id"] == FEATURED_NODE)
    print("featured", f["name"], "deadline_s", f["deadline_s"], "range", f["deadline_range_s"],
          "first", f["first_closing_edge"], "flood_s", f["flood_s"])
    print("zones", [(z["properties"]["zone_id"], len(z["properties"]["nodes"])) for z in plan["zones"]["features"]])
    after = console["after_report"]["R2"]["nodes"]
    fa = next(n for n in after if n["node_id"] == FEATURED_NODE)
    print("after R2", fa["deadline_s"], fa["route_edges"])
    print("cells", len(console["water"]["features"]))


if __name__ == "__main__":
    main()
