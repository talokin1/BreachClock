"""Routes on a real street network with SYNTHETIC water.

Why this exists: the road half of the module can be checked on real streets today, while the
water half still waits for the depth rasters of M-02. So the streets, their names, the
lengths and the graph are real OpenStreetMap data, and the water is a made-up straight front
at a constant speed, with no terrain and no hydraulics behind it.

Nothing here is a flood forecast and no number from it may be shown or quoted (C-03, C-05).
The real Kakhovka hindcast is the team's earlier work on branch `model-and-demo`.

Run:
    PYTHONPATH=src python -m routing.demo_real_roads data/cache/team_osm/oleshky.json
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from .closure import Grid
from .export import write_map_layers
from .graph import node_streets
from .masks import artefact_mask, ignore_mask
from .osm import WALK_PROFILE, from_utm, graph_from_overpass, load_overpass
from .params import load_params, require
from .plan import build_plan, write_plan
from .refuge import find_refuges, sample_nodes
from .safe_zone import flood_envelope, mainland_dry, node_state, safe_cells
from .water import write_water_overlay
from .streets import street_deadlines

SYNTHETIC_WATER = True
RES_M = 100.0
#: A straight front, fixed before the run and not tuned afterwards (C-04). Water comes from
#: the north west, which is where the Dnipro is, and stops at a fixed distance.
SCENARIOS = {
    "syn_front_fast": {"front_speed_ms": 1.6, "reach_m": 9_000.0},
    "syn_front_median": {"front_speed_ms": 1.1, "reach_m": 7_000.0},
    "syn_front_slow": {"front_speed_ms": 0.7, "reach_m": 5_000.0},
}
SYNTHETIC_MARGIN_S = 0.0
SYNTHETIC_ZONE_C_BUFFER_M = 1000.0


def synthetic_front(grid: Grid, x0: float, y0: float, front_speed_ms: float, reach_m: float):
    """Closure time per cell from a straight front, and the maximum depth it leaves behind.

    Depth is a crude stand-in: deeper near the source, zero past the reach. It exists only so
    the safe zone and the envelope have something to work with.
    """
    cols = grid.x0 + np.arange(grid.n_cols) * grid.res_m
    rows = grid.y0 - np.arange(grid.n_rows) * grid.res_m
    dist = np.hypot(cols[None, :] - float(x0), rows[:, None] - float(y0))
    closure = np.where(dist <= reach_m, dist / float(front_speed_ms), np.nan)
    depth = np.where(dist <= reach_m, 3.0 * (1.0 - dist / reach_m), 0.0)
    return closure, depth


def main(
    osm_path: Path | str,
    out_root: Path | str | None = None,
    scenarios: dict[str, dict] | None = None,
) -> dict:
    """`scenarios` overrides the made-up ensemble, which must not be hardcoded for one town."""
    scenarios = scenarios or SCENARIOS
    params = load_params()
    speeds = require(params, "routing.speeds_kmh")
    ignore_oneway = require(params, "routing.ignore_oneway")
    sample_step = require(params, "routing.edge_sample_step_m")
    safe_buffer_m = require(params, "routing.safe_buffer_m")
    mainland_only = require(params, "routing.safe_mainland_only")
    wet_depth_m = require(params, "routing.envelope_wet_depth_m")
    street_percentile = require(params, "routing.street_percentile")
    ignore_bridges = require(params, "routing.ignore_bridges")
    res_m = float(require(params, "model.grid_step_m"))
    walking_speed_kmh = require(params, "routing.walking_speed_kmh")

    margin_s = params["routing"]["margin_s"]
    margin_substituted = margin_s is None
    if margin_substituted:
        margin_s = SYNTHETIC_MARGIN_S
    zone_c_buffer_m = params["routing"]["zone_c_buffer_m"] or SYNTHETIC_ZONE_C_BUFFER_M

    data = load_overpass(osm_path)
    graph, geometries, osm_summary = graph_from_overpass(
        data, speeds, ignore_oneway=ignore_oneway, source="the OpenStreetMap API"
    )
    if graph.n_edges == 0:
        raise ValueError(f"no usable roads in {osm_path}")
    streets = node_streets(graph)

    # A grid that covers the graph with one cell of slack on every side.
    pad = res_m
    x_min, x_max = float(graph.x.min()) - pad, float(graph.x.max()) + pad
    y_min, y_max = float(graph.y.min()) - pad, float(graph.y.max()) + pad
    grid = Grid(
        x0=x_min,
        y0=y_max,
        res_m=res_m,
        n_rows=int(np.ceil((y_max - y_min) / res_m)) + 1,
        n_cols=int(np.ceil((x_max - x_min) / res_m)) + 1,
    )
    source_x, source_y = x_min, y_max  # north west corner

    # Real bridges from the OpenStreetMap tags, which is the one place this run has real
    # information about them. There is no river layer and no reservoir mask here, so
    # permanent water cannot be marked, and the artefact distances are per dam and empty.
    bridge_flags = np.array([e.bridge for e in graph.edges]) if ignore_bridges else None
    ignore = ignore_mask(
        artefact_mask(
            grid,
            dam_x=source_x,
            dam_y=source_y,
            exclude_within_m=params["routing"]["artefact_exclude_within_m"],
            exclude_beyond_m=params["routing"]["artefact_exclude_beyond_m"],
        )
    )

    closures, peaks, closure_grids = {}, [], {}
    from .closure import edge_closure_times

    for name, cfg in scenarios.items():
        closure_grid, depth = synthetic_front(grid, source_x, source_y, **cfg)
        closure_grids[name] = closure_grid
        closures[name] = edge_closure_times(
            grid, closure_grid, geometries, sample_step, ignore_mask=ignore, bridge=bridge_flags
        )
        peaks.append(depth)

    envelope = flood_envelope(peaks, wet_depth_m)
    safe_grid = safe_cells(envelope, res_m, safe_buffer_m, mainland_only=mainland_only)
    state = node_state(grid, graph.x, graph.y, envelope, safe_grid, zone_c_buffer_m, res_m=res_m)

    worst_depth = np.maximum.reduce(peaks)
    node_depth = sample_nodes(grid, graph.x, graph.y, worst_depth, outside_value=0.0)
    refuges = find_refuges(
        graph,
        np.minimum.reduce(list(closures.values())),
        node_depth,
        state["safe"],
        max_depth_m=params["routing"]["refuge_max_depth_m"],
        dry=sample_nodes(grid, graph.x, graph.y, mainland_dry(envelope).astype(float), outside_value=1.0) > 0.5,
    )

    dam_id = f"{Path(osm_path).stem}_real_roads_synthetic_water"
    plan = build_plan(
        dam_id=dam_id,
        graph=graph,
        t_close_by_scenario=closures,
        safe=state["safe"],
        flooded=state["flooded"],
        near_flood=state["near_flood"],
        margin_s=margin_s,
        dry=sample_nodes(grid, graph.x, graph.y, mainland_dry(envelope).astype(float), outside_value=1.0) > 0.5,
        node_streets=streets,
        street_percentile=street_percentile,
        zone_cell_m=res_m,
        refuges=refuges,
        node_depth_m=node_depth,
        # The plan is computed in the local metric frame, the map and the alert layers speak
        # longitude and latitude, so the zone polygons are projected back.
        zones_to_lonlat=lambda x, y: from_utm(
            x, y, osm_summary["utm_zone"], osm_summary["northern_hemisphere"]
        ),
    )

    out = Path(out_root) if out_root else Path("data/plans") / dam_id
    meta = write_plan(
        plan,
        out,
        synthetic=SYNTHETIC_WATER,
        note=(
            "Real OpenStreetMap streets, SYNTHETIC water: a straight front at constant speed, "
            "no terrain and no hydraulics. Not a flood forecast, not for any slide. "
            + ("margin_s substituted with 0 because no decision is recorded yet." if margin_substituted else "")
        ),
    )

    # The made-up water as a raster the page can play back in time, same as a real run.
    water = write_water_overlay(
        out / "map",
        grid,
        np.fmin.reduce(list(closure_grids.values())),
        osm_summary["utm_zone"],
        osm_summary["northern_hemisphere"],
    )

    at_risk = plan.nodes[plan.nodes["deadline_s"].notna()].sort_values("deadline_s")
    write_map_layers(
        out / "map",
        graph,
        plan.edges,
        plan.nodes,
        synthetic=SYNTHETIC_WATER,
        projected=False,  # lon/lat, so the page can draw it on a real basemap
        route_node_ids=[int(n) for n in at_risk["node_id"].head(8)],
        streets=plan.streets,
        extra={
            "dam_id": dam_id,
            "label": "SYNTHETIC WATER ON REAL STREETS",
            "scenarios": list(scenarios),
            "margin_s": margin_s,
            "examples": [int(n) for n in at_risk["node_id"].head(8)],
            "card_node": int(at_risk["node_id"].iloc[len(at_risk) // 2]) if len(at_risk) else None,
            "osm": osm_summary,
            "water": water,
            "bridges_ignored": int(bridge_flags.sum()) if bridge_flags is not None else 0,
            "zones_crs": plan.meta.get("zones_crs"),
        },
    )

    # F-12, the "no car" profile. The pedestrian network has its own nodes, because it holds
    # footpaths a car cannot use, so it is a plan of its own under walk/ rather than an extra
    # column. A person is stopped by shallower water than a car, but no depth threshold is
    # set for walking yet, and in this run the water is a front with no depth behind it at
    # all, so both profiles read the same closure grids. A real run must use its own
    # threshold here.
    walk_graph, walk_geometries, walk_summary = graph_from_overpass(
        data,
        speeds,
        source="the OpenStreetMap API",
        profile=WALK_PROFILE,
        walking_speed_kmh=walking_speed_kmh,
    )
    walk_closures = {
        name: edge_closure_times(
            grid,
            closure_grids[name],
            walk_geometries,
            sample_step,
            ignore_mask=ignore,
            bridge=np.array([e.bridge for e in walk_graph.edges]) if ignore_bridges else None,
        )
        for name in scenarios
    }
    walk_state = node_state(
        grid, walk_graph.x, walk_graph.y, envelope, safe_grid, zone_c_buffer_m, res_m=res_m
    )
    walk_plan = build_plan(
        dam_id=f"{dam_id}_walk",
        graph=walk_graph,
        t_close_by_scenario=walk_closures,
        safe=walk_state["safe"],
        flooded=walk_state["flooded"],
        near_flood=walk_state["near_flood"],
        margin_s=margin_s,
        dry=sample_nodes(grid, walk_graph.x, walk_graph.y, mainland_dry(envelope).astype(float), outside_value=1.0) > 0.5,
        node_streets=node_streets(walk_graph),
        street_percentile=street_percentile,
        zone_cell_m=res_m,
        zones_to_lonlat=lambda x, y: from_utm(
            x, y, walk_summary["utm_zone"], walk_summary["northern_hemisphere"]
        ),
    )
    write_plan(
        walk_plan,
        out / "walk",
        synthetic=SYNTHETIC_WATER,
        note=(
            "Pedestrian profile (F-12) on real OpenStreetMap paths with SYNTHETIC water. "
            f"Walking speed {walking_speed_kmh} km/h from configs/params.yaml. "
            "walk_closed_depth_m is not set, so the same closure grids as the car profile are "
            "used: on foot water stops you earlier than this says."
        ),
    )
    walk_at_risk = walk_plan.nodes[walk_plan.nodes["deadline_s"].notna()].sort_values("deadline_s")
    write_map_layers(
        out / "walk" / "map",
        walk_graph,
        walk_plan.edges,
        walk_plan.nodes,
        synthetic=SYNTHETIC_WATER,
        projected=False,
        route_node_ids=[int(n) for n in walk_at_risk["node_id"].head(8)],
        streets=walk_plan.streets,
        extra={
            "dam_id": f"{dam_id}_walk",
            "label": "SYNTHETIC WATER, ON FOOT",
            "profile": "walk",
            "walking_speed_kmh": walking_speed_kmh,
            "scenarios": list(scenarios),
            "margin_s": margin_s,
            "examples": [int(n) for n in walk_at_risk["node_id"].head(8)],
            "card_node": int(walk_at_risk["node_id"].iloc[len(walk_at_risk) // 2]) if len(walk_at_risk) else None,
            "osm": walk_summary,
            "zones_crs": walk_plan.meta.get("zones_crs"),
        },
    )

    worst = plan.streets.head(5).to_dict("records") if plan.streets is not None else []
    bridges = int(bridge_flags.sum()) if bridge_flags is not None else 0
    return {
        "dam_id": dam_id,
        "osm": osm_summary,
        "safe_nodes": int(state["safe"].sum()),
        "flooded_nodes": int(state["flooded"].sum()),
        "nodes_with_deadline": int(plan.nodes["deadline_s"].notna().sum()),
        "trapped_nodes": int(plan.nodes["zone_id"].isin(["zone_B", "zone_B1", "zone_B2"]).sum()),
        "streets_with_deadline": 0 if plan.streets is None else int(len(plan.streets)),
        "bridge_edges_kept_open": bridges,
        "refuges": int(refuges.is_refuge.sum()),
        "trapped_with_a_refuge": int(plan.nodes["refuge_node_id"].notna().sum()),
        "zones": [z["zone_class"] for z in plan.zones],
        "walk": {
            "osm": walk_summary,
            "nodes_with_deadline": int(walk_plan.nodes["deadline_s"].notna().sum()),
            "trapped_nodes": int((walk_plan.nodes["zone_id"] == "zone_B").sum()),
            "streets_with_deadline": 0 if walk_plan.streets is None else int(len(walk_plan.streets)),
            "median_deadline_s": float(walk_at_risk["deadline_s"].median()) if len(walk_at_risk) else None,
            "walking_speed_kmh": walking_speed_kmh,
        },
        "car_median_deadline_s": float(at_risk["deadline_s"].median()) if len(at_risk) else None,
        "earliest_streets": worst,
        "out_dir": str(out),
        "meta": meta,
    }


if __name__ == "__main__":
    import sys

    path = sys.argv[1] if len(sys.argv) > 1 else "data/cache/team_osm/oleshky.json"
    print(json.dumps(main(path), indent=1, default=str))
