"""Download an OpenStreetMap road network in tiles, because one request does not survive.

Overpass answers a small query quickly and gives up on a large one with a gateway timeout,
especially once footways, paths and service roads are asked for: there are several times as
many of them as there are roads. So the area is split into tiles, each is fetched on its own
with a retry, and the answers are merged by element id.

    PYTHONPATH=src python scripts/osm_fetch.py --bbox 46.52 32.45 46.72 32.95 \
        --out data/cache/team_osm/kherson_left_bank_walk.json --walk --rail
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

CAR = "motorway|trunk|primary|secondary|tertiary|unclassified|residential|living_street|service"
WALK = CAR + "|pedestrian|track|path|footway|steps"
AGENT = "BreachClock-routing/0.1 (CASSINI hackathon prototype)"
MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]


def query(south: float, west: float, north: float, east: float, classes: str, rail: bool) -> str:
    box = f"{south},{west},{north},{east}"
    parts = [f'way["highway"~"^({classes})(_link)?$"]({box});']
    if rail:
        parts.append(f'way["railway"~"^(rail|narrow_gauge)$"]({box});')
    return f"[out:json][timeout:180];({''.join(parts)});out body;>;out skel qt;"


def fetch(data: str, attempts: int = 3) -> dict:
    """One tile, retried across the mirrors. Overpass refuses when it is busy, not forever."""
    last = ""
    for attempt in range(attempts):
        url = MIRRORS[attempt % len(MIRRORS)]
        result = subprocess.run(
            ["curl", "-sS", "--max-time", "240", "-A", AGENT, "-X", "POST", url,
             "--data-urlencode", f"data={data}"],
            capture_output=True, text=True,
        )
        text = result.stdout.strip()
        if text.startswith("{"):
            try:
                return json.loads(text)
            except json.JSONDecodeError as error:
                last = str(error)
        else:
            last = text[:200]
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"tile failed after {attempts} attempts: {last}")


def tiles(south, west, north, east, parts: int):
    """Split the box into `parts` by `parts`, which is what keeps each query answerable."""
    for row in range(parts):
        for col in range(parts):
            yield (
                south + (north - south) * row / parts,
                west + (east - west) * col / parts,
                south + (north - south) * (row + 1) / parts,
                west + (east - west) * (col + 1) / parts,
            )


def main(argv=None):
    ap = argparse.ArgumentParser(description="Fetch an OSM network in tiles")
    ap.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("S", "W", "N", "E"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--parts", type=int, default=3)
    ap.add_argument("--walk", action="store_true", help="include footways, paths and tracks")
    ap.add_argument("--rail", action="store_true", help="include railway lines")
    args = ap.parse_args(argv)

    classes = WALK if args.walk else CAR
    merged: dict[tuple[str, int], dict] = {}
    for number, box in enumerate(tiles(*args.bbox, args.parts), start=1):
        answer = fetch(query(*box, classes, args.rail))
        for element in answer.get("elements", []):
            merged[(element["type"], element["id"])] = element
        print(f"tile {number}/{args.parts ** 2}: {len(answer.get('elements', []))} elements, "
              f"{len(merged)} merged", flush=True)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"elements": list(merged.values())}), encoding="utf-8")
    ways = sum(1 for (kind, _) in merged if kind == "way")
    print(json.dumps({
        "file": str(out), "mb": round(out.stat().st_size / 1e6, 1),
        "elements": len(merged), "ways": ways,
    }, indent=1))


if __name__ == "__main__":
    main()
