"""Ask the plan what a given point should do. The same answer the app would show.

A way to check the module without a browser: point at a place, get the card.

    PYTHONPATH=src python -m routing.ask --plan data/plans/kakhovka_hindcast_2023 \
        --lonlat 32.7151 46.6296
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .clock import format_local, format_offset
from .osm import to_utm


def card(plan_dir: Path | str, lon: float, lat: float) -> dict:
    """Everything the resident app would show for the nearest road node to a point."""
    plan_dir = Path(plan_dir)
    nodes = pd.read_parquet(plan_dir / "nodes.parquet")
    edges = pd.read_parquet(plan_dir / "edges.parquet").set_index("edge_id")
    meta = json.loads((plan_dir / "plan_meta.json").read_text())

    px, py, _, _ = to_utm(np.array([float(lon)]), np.array([float(lat)]))
    nx, ny, _, _ = to_utm(nodes["lon"].to_numpy(), nodes["lat"].to_numpy())
    distance = np.hypot(nx - px[0], ny - py[0])
    row = nodes.iloc[int(np.argmin(distance))]

    breach, tz = meta.get("breach_time"), meta.get("tz")

    def when(seconds):
        if seconds is None or pd.isna(seconds):
            return "no limit"
        offset = format_offset(seconds)
        return f"{format_local(breach, seconds, tz)} ({offset})" if breach and tz else offset

    def route_km(route):
        return round(sum(float(edges.loc[e, "length_m"]) for e in route) / 1000.0, 2) if len(route) else 0.0

    out = {
        "asked_for": [float(lon), float(lat)],
        "nearest_node_m_away": round(float(distance.min()), 1),
        "node_id": int(row["node_id"]),
        "street": row["street"] or "unnamed",
        "zone": row["zone_id"],
        "safe": bool(row["safe"]),
        "water_depth_m": None if pd.isna(row.get("water_depth_m")) else float(row["water_depth_m"]),
        "synthetic": bool(meta.get("synthetic")),
        "margin_s": meta.get("margin_s"),
        "scenarios": meta.get("scenarios"),
    }

    if row["safe"]:
        out["card"] = "Safe ground: water does not reach here in any scenario."
        return out

    if not pd.isna(row["deadline_s"]):
        low, high = row["deadline_range_s"]
        out.update(
            {
                "card": f"Leave by {when(row['deadline_s'])} via {row['via'] or 'the route on the map'}",
                "route_km": route_km(list(row["route_edges"])),
                "first_closing_edge": row["first_closing_edge"],
                "first_closing_street": (
                    edges.loc[row["first_closing_edge"], "name"] or row["first_closing_edge"]
                    if row["first_closing_edge"] else None
                ),
                "first_closes_at": when(
                    edges.loc[row["first_closing_edge"], "t_close_s"] if row["first_closing_edge"] else None
                ),
                "deadline_range": [when(low), when(high)],
                "binding_scenario": row["binding_scenario"],
            }
        )
        return out

    if row.get("refuge_node_id") is not None and not pd.isna(row.get("refuge_node_id")):
        if bool(row.get("is_refuge")):
            out["card"] = "Stay here: this is the highest ground the roads still reach."
        else:
            out["card"] = (
                f"No way out. Go to {row['refuge_street'] or 'the high ground on the map'} "
                f"by {when(row['refuge_deadline_s'])}"
            )
        out.update(
            {
                "refuge_node_id": int(row["refuge_node_id"]),
                "refuge_depth_m": None if pd.isna(row["refuge_depth_m"]) else float(row["refuge_depth_m"]),
                "refuge_km": route_km(list(row["refuge_route_edges"])),
            }
        )
        return out

    out["card"] = (
        "No way out and no drier ground in reach. The highest floor of the building is the "
        "only answer this plan can give."
    )
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="What the plan says for one point")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--lonlat", nargs=2, type=float, required=True, metavar=("LON", "LAT"))
    args = ap.parse_args(argv)
    print(json.dumps(card(args.plan, *args.lonlat), indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
