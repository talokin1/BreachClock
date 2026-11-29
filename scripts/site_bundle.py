"""Pack a plan into the static site: only what the live map reads, and only nearby.

The plan in `data/plans/` is written for other modules and carries more than a browser needs:
fields the page never reads, and thousands of safe road nodes far from any flood. This writes
a trimmed copy into `site/plan/<name>/`, small enough to live in the repository and to open
over a slow connection.

    PYTHONPATH=src python scripts/site_bundle.py \
        --plan data/plans/kakhovka_hindcast_2023 --name kakhovka --within-m 2000
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
from pathlib import Path

#: Arrays the live map actually reads. Everything else stays in the full plan.
KEEP = ["lon", "lat", "safe", "dry", "deadline", "range_low", "range_high", "street", "zone",
        "water_depth", "is_refuge"]
COPY = ["water.png", "safe.png", "standing_water.png", "streets.json", "refuges.geojson",
        "islands.geojson"]
#: The road layer is only drawn and coloured, so it keeps one property. The identifiers are
#: long strings repeated thirty thousand times and nothing on the page reads them.
ROAD_KEEP = ["t_close_s"]


def near_mask(nodes: dict, within_m: float) -> list[bool]:
    """At-risk nodes, plus the safe ones close enough to still be a way out.

    Safe ground far from the flood cannot be the end of anybody's route: the search reaches
    the first dry node it meets. Keeping a band of it is enough and costs far less.
    """
    at_risk = [nodes["deadline"][i] is not None or nodes["zone"][i] != 0
               for i in range(len(nodes["lat"]))]
    if within_m is None:
        return [True] * len(at_risk)

    # A coarse grid of the at-risk nodes, so the distance test is a few cell lookups.
    cell = within_m
    degrees_lat = cell / 111_320.0
    buckets: dict[tuple[int, int], bool] = {}
    for i, flag in enumerate(at_risk):
        if not flag:
            continue
        k = math.cos(math.radians(nodes["lat"][i]))
        buckets[(int(nodes["lat"][i] / degrees_lat), int(nodes["lon"][i] * k / degrees_lat))] = True

    keep = []
    for i, flag in enumerate(at_risk):
        if flag:
            keep.append(True)
            continue
        k = math.cos(math.radians(nodes["lat"][i]))
        row, col = int(nodes["lat"][i] / degrees_lat), int(nodes["lon"][i] * k / degrees_lat)
        keep.append(any((row + dr, col + dc) in buckets for dr in (-1, 0, 1) for dc in (-1, 0, 1)))
    return keep


def trim(index: dict, within_m: float | None) -> dict:
    nodes = index["nodes"]
    keep = near_mask(nodes, within_m)
    new_position = {}
    for old, flag in enumerate(keep):
        if flag:
            new_position[old] = len(new_position)

    out_nodes = {key: [nodes[key][i] for i in range(len(keep)) if keep[i]] for key in KEEP}

    e = index["edges"]
    # `rail` only exists in a walking plan, and the card uses it to say out loud that part of
    # the way is a railway embankment. Dropping it silently cost that warning.
    carried = [key for key in ("travel_s", "close_s", "street", "rail") if key in e]
    eu, ev = [], []
    out_edges = {key: [] for key in carried}
    for i in range(len(e["u"])):
        u, v = new_position.get(e["u"][i], -1), new_position.get(e["v"][i], -1)
        if u < 0 or v < 0:
            continue
        eu.append(u); ev.append(v)
        for key in carried:
            out_edges[key].append(e[key][i])

    return {
        "streets": index["streets"],
        "nodes": out_nodes,
        "edges": {"u": eu, "v": ev, **out_edges},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pack a plan for the static site")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--name", required=True, help="folder name under site/data/")
    ap.add_argument("--within-m", type=float, default=2000.0,
                    help="how far from the flood safe nodes are still kept")
    # Not site/data: .gitignore drops every folder called data, and the site has to carry
    # its own copy into the repository or it only works on the machine that built it.
    ap.add_argument("--site", default="site/plan")
    ap.add_argument(
        "--modes", default=None,
        help="the other packed plans for the same place, as car=name,walk=name. The map shows "
             "a switch between them.",
    )
    args = ap.parse_args(argv)

    source = Path(args.plan) / "map"
    out = Path(args.site) / args.name
    out.mkdir(parents=True, exist_ok=True)

    index = json.loads((source / "index.json").read_text())
    before = len(index["nodes"]["lat"]), len(index["edges"]["u"])
    trimmed = trim(index, args.within_m)
    (out / "index.json").write_text(json.dumps(trimmed, ensure_ascii=False), encoding="utf-8")

    meta = json.loads((source / "map.json").read_text())
    if args.modes:
        meta["modes"] = dict(pair.split("=", 1) for pair in args.modes.split(",") if "=" in pair)
    meta["trimmed"] = {
        "within_m": args.within_m,
        "nodes": [before[0], len(trimmed["nodes"]["lat"])],
        "edges": [before[1], len(trimmed["edges"]["u"])],
        "fields": KEEP,
    }
    (out / "map.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    roads = json.loads((source / "roads.geojson").read_text())
    for feature in roads["features"]:
        feature["properties"] = {
            k: v for k, v in feature["properties"].items() if k in ROAD_KEEP
        }
    (out / "roads.geojson").write_text(json.dumps(roads, ensure_ascii=False), encoding="utf-8")

    for name in COPY:
        if (source / name).exists():
            shutil.copy(source / name, out / name)
    zones = Path(args.plan) / "zones.geojson"
    if zones.exists():
        shutil.copy(zones, out / "zones.geojson")

    total = sum(p.stat().st_size for p in out.iterdir())
    print(json.dumps({
        "out": str(out),
        "nodes": meta["trimmed"]["nodes"],
        "edges": meta["trimmed"]["edges"],
        "files": {p.name: round(p.stat().st_size / 1e6, 2) for p in sorted(out.iterdir())},
        "total_mb": round(total / 1e6, 2),
    }, indent=1))


if __name__ == "__main__":
    main()
