"""SYNTHETIC end-to-end run of the routing module.

Everything this module produces is synthetic and is labelled as such (constraint C-03).
It exists so the routes, deadlines and the map can be built and reviewed before the real
domain (M-01) and the real depth rasters (M-02) are available. No number from here may
appear in the pitch (C-05).

Run:
    python -m routing.demo
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .clock import format_local, format_offset
from .closure import Grid, closure_grid_from_depths, edge_closure_times
from .deadline import apply_margin, latest_departure, with_blocked_edges
from .export import write_map_layers
from .graph import build_graph, nearest_node, node_streets
from .masks import artefact_mask, ignore_mask, permanent_water_mask
from .params import load_params, require
from .plan import build_plan, write_plan
from .ranking import deadline_grid, labels_from_centres, rank_settlements_full
from .reports import blocked_edges
from .refuge import find_refuges, sample_nodes
from .safe_zone import flood_envelope, mainland_dry, node_state, safe_cells
from .streets import via_street

SYNTHETIC = True
RES_M = 100.0
N_ROWS, N_COLS = 60, 80
HOUR = 3600.0

#: Synthetic scenario ensemble: front speed (m/s) and the level the water reaches (m).
SCENARIOS = {
    "syn_fast": {"front_speed_ms": 2.6, "level_m": 6.0},
    "syn_median": {"front_speed_ms": 1.8, "level_m": 5.0},
    "syn_slow": {"front_speed_ms": 1.1, "level_m": 4.0},
}
#: Fixed before the first run and not tuned afterwards (constraint C-04).
CHANNEL_ROW = 30
BRIDGE_COLS = (18, 52)
NODE_STEP_CELLS = 5  # road lattice every 500 m
#: The synthetic event has a clock so the wall-clock path is exercised. The date is made up.
BREACH_TIME = "2026-01-01T03:00:00+00:00"
TZ = "Europe/Kyiv"
#: Only for this synthetic run: the real values are human decisions (see configs/params.yaml).
SYNTHETIC_MARGIN_S = 0.0
SYNTHETIC_ZONE_C_BUFFER_M = 1000.0


def elevation() -> np.ndarray:
    """A plain that rises to the east, with a river channel across it."""
    rows = np.arange(N_ROWS)[:, None]
    cols = np.arange(N_COLS)[None, :]
    z = 0.20 * cols + 0.01 * np.abs(rows - CHANNEL_ROW)
    channel = np.exp(-((rows - CHANNEL_ROW) ** 2) / 8.0)
    return z - 4.0 * channel


def depth_stack(z: np.ndarray, front_speed_ms: float, level_m: float, times_s: np.ndarray) -> np.ndarray:
    """Water enters from the west. The front moves at a fixed speed and the level rises."""
    cols_x = (np.arange(N_COLS) + 0.5) * RES_M
    out = np.zeros((len(times_s), N_ROWS, N_COLS))
    for i, t in enumerate(times_s):
        front = front_speed_ms * t
        level = level_m * min(1.0, t / (6 * HOUR))
        wet = cols_x[None, :] <= front
        out[i] = np.where(wet, np.maximum(level - z, 0.0), 0.0)
    return out


def dilate(mask: np.ndarray, steps: int) -> np.ndarray:
    """Grow a mask by `steps` cells, which stands in for a distance buffer."""
    out = mask.copy()
    for _ in range(steps):
        grown = out.copy()
        grown[1:, :] |= out[:-1, :]
        grown[:-1, :] |= out[1:, :]
        grown[:, 1:] |= out[:, :-1]
        grown[:, :-1] |= out[:, 1:]
        out = grown
    return out


def road_lattice():
    """A street lattice. The channel can only be crossed on two bridges."""
    rows = list(range(2, N_ROWS - 2, NODE_STEP_CELLS))
    cols = list(range(2, N_COLS - 2, NODE_STEP_CELLS))
    node_id = {}
    node_ids, xs, ys, lons, lats = [], [], [], [], []
    for r in rows:
        for c in cols:
            i = len(node_ids)
            node_id[(r, c)] = i
            node_ids.append(i)
            xs.append((c + 0.5) * RES_M)
            ys.append(-(r + 0.5) * RES_M)
            lons.append(float(c))  # synthetic, not a real place
            lats.append(float(-r))
    edge_rows, geometries = [], []
    for (r, c), i in node_id.items():
        for dr, dc in ((0, NODE_STEP_CELLS), (NODE_STEP_CELLS, 0)):
            j = node_id.get((r + dr, c + dc))
            if j is None:
                continue
            crosses_channel = dr != 0 and min(r, r + dr) < CHANNEL_ROW <= max(r, r + dr)
            if crosses_channel and c not in BRIDGE_COLS:
                continue
            highway = "primary" if r == 2 or c == 2 else "residential"
            if crosses_channel:
                highway = "secondary"
            if dr == 0:
                name = f"SYNTHETIC Row {r} Street"
            else:
                name = f"SYNTHETIC Bridge {c}" if crosses_channel else f"SYNTHETIC Column {c} Avenue"
            edge_rows.append(
                {
                    "edge_id": f"e{i}-{j}",
                    "u": i,
                    "v": j,
                    "length_m": float(NODE_STEP_CELLS * RES_M),
                    "highway": highway,
                    "name": name,
                    "bridge": False,  # the synthetic bridges are at road level on purpose
                }
            )
            geometries.append(np.array([[xs[i], ys[i]], [xs[j], ys[j]]]))
    return node_ids, xs, ys, lons, lats, edge_rows, geometries


def main(out_root: Path | str = "data/plans/demo_synthetic") -> dict:
    params = load_params()
    threshold_m = require(params, "routing.road_closed_depth_m")
    wet_depth_m = require(params, "routing.envelope_wet_depth_m")
    speeds = require(params, "routing.speeds_kmh")
    sample_step = require(params, "routing.edge_sample_step_m")
    safe_buffer_m = require(params, "routing.safe_buffer_m")
    mainland_only = require(params, "routing.safe_mainland_only")
    ignore_oneway = require(params, "routing.ignore_oneway")
    street_percentile = require(params, "routing.street_percentile")
    node_influence_m = require(params, "routing.node_influence_m")
    min_trust = require(params, "routing.report_min_trust")
    ignore_bridges = require(params, "routing.ignore_bridges")
    zone_cell_m = require(params, "model.grid_step_m")
    needs_confirmation = require(params, "routing.report_requires_operator_confirmation")
    rank_threshold_s = require(params, "ranking.time_threshold_s")
    settlement_radius_m = require(params, "ranking.settlement_radius_m")

    # Parameters that are still human decisions. A real run refuses to start without them,
    # this synthetic run states what it substituted (see the note in the metadata).
    margin_s = params["routing"]["margin_s"]
    margin_substituted = margin_s is None
    if margin_substituted:
        margin_s = SYNTHETIC_MARGIN_S
    zone_c_buffer_m = params["routing"]["zone_c_buffer_m"] or SYNTHETIC_ZONE_C_BUFFER_M

    z = elevation()
    times = np.arange(0.0, 24 * HOUR + 1, 0.5 * HOUR)
    grid = Grid(x0=0.5 * RES_M, y0=-0.5 * RES_M, res_m=RES_M, n_rows=N_ROWS, n_cols=N_COLS)

    node_ids, xs, ys, lons, lats, edge_rows, geometries = road_lattice()
    graph = build_graph(
        node_ids, lons, lats, edge_rows, speeds_kmh=speeds, x=xs, y=ys, ignore_oneway=ignore_oneway
    )
    streets = node_streets(graph)

    # The channel is permanent water: on a 100 m grid the bridges over it are invisible, so
    # without this every crossing would close at the first time step. The artefact distances
    # are per dam and stay empty until someone sets them.
    ignore = ignore_mask(
        permanent_water_mask(reservoir_mask=z <= -1.0),
        artefact_mask(
            grid,
            dam_x=0.0,
            dam_y=-CHANNEL_ROW * RES_M,
            exclude_within_m=params["routing"]["artefact_exclude_within_m"],
            exclude_beyond_m=params["routing"]["artefact_exclude_beyond_m"],
        ),
    )
    bridge_flags = np.array([e.bridge for e in graph.edges]) if ignore_bridges else None

    closures, peaks, arrival = {}, [], {}
    for name, cfg in SCENARIOS.items():
        depths = depth_stack(z, cfg["front_speed_ms"], cfg["level_m"], times)
        closure_grid = closure_grid_from_depths(depths, times, threshold_m)
        closures[name] = edge_closure_times(
            grid, closure_grid, geometries, sample_step, ignore_mask=ignore, bridge=bridge_flags
        )
        peaks.append(depths.max(axis=0))
        arrival[name] = closure_grid

    # Rule 2 with the buffer and the mainland rule from configs/params.yaml.
    envelope = flood_envelope(peaks, wet_depth_m)
    safe_grid = safe_cells(envelope, RES_M, safe_buffer_m, mainland_only=mainland_only)
    state = node_state(
        grid, np.array(xs), np.array(ys), envelope, safe_grid, zone_c_buffer_m, res_m=RES_M
    )

    # Synthetic population and two made-up settlements.
    population = np.zeros((N_ROWS, N_COLS))
    population[CHANNEL_ROW - 4 : CHANNEL_ROW + 4, 10:30] = 40.0
    population[CHANNEL_ROW - 3 : CHANNEL_ROW + 3, 45:65] = 25.0
    labels, names = labels_from_centres(
        grid,
        [("SYNTHETIC Westtown", 20 * RES_M, -CHANNEL_ROW * RES_M),
         ("SYNTHETIC Easttown", 55 * RES_M, -CHANNEL_ROW * RES_M)],
        settlement_radius_m,
    )

    # For anyone with no way out: the driest ground the roads still reach.
    worst_depth = np.maximum.reduce(peaks)
    node_depth = sample_nodes(grid, np.array(xs), np.array(ys), worst_depth, outside_value=0.0)
    node_elevation = sample_nodes(grid, np.array(xs), np.array(ys), z)
    refuges = find_refuges(
        graph,
        np.minimum.reduce(list(closures.values())),
        node_depth,
        state["safe"],
        elevation_m=node_elevation,
        max_depth_m=params["routing"]["refuge_max_depth_m"],
        dry=sample_nodes(grid, np.array(xs), np.array(ys), mainland_dry(envelope).astype(float), outside_value=1.0) > 0.5,
    )

    plan = build_plan(
        dam_id="demo_synthetic",
        graph=graph,
        t_close_by_scenario=closures,
        safe=state["safe"],
        flooded=state["flooded"],
        near_flood=state["near_flood"],
        margin_s=margin_s,
        dry=sample_nodes(grid, np.array(xs), np.array(ys), mainland_dry(envelope).astype(float), outside_value=1.0) > 0.5,
        node_streets=streets,
        street_percentile=street_percentile,
        breach_time=BREACH_TIME,
        tz=TZ,
        zone_cell_m=zone_cell_m,
        refuges=refuges,
        node_depth_m=node_depth,
    )

    # F-09 against AC-05.6: people the water reaches before the threshold, next to people
    # whose way out closes before it. The second number is the one the product promises.
    deadlines_on_grid = deadline_grid(
        grid, np.array(xs), np.array(ys), plan.nodes["deadline_s"].to_numpy(dtype=float), node_influence_m
    )
    plan.ranking = pd.DataFrame(
        rank_settlements_full(
            population, arrival["syn_median"], deadlines_on_grid, labels, names, rank_threshold_s
        )
    )

    # Rule 6: a confirmed report closes an edge, a spoofed one changes nothing.
    at_risk = plan.nodes[plan.nodes["deadline_s"].notna()].sort_values("deadline_s")
    card_node = int(at_risk["node_id"].iloc[len(at_risk) // 2])
    index_of_node = {int(n): i for i, n in enumerate(graph.node_ids.tolist())}
    card_index = index_of_node[card_node]
    base = latest_departure(graph, closures["syn_median"], state["safe"])
    route_before = base.route(card_index)
    reports = [
        {
            "report_id": "syn_genuine",
            "edge_id": graph.edges[route_before[0]].edge_id,
            "reported_at_s": 600.0,
            "osnma_status": "authenticated",
            "trust": "high",
            "confirmed_by_operator": True,
        },
        {
            "report_id": "syn_spoofed",
            "edge_id": graph.edges[route_before[-1]].edge_id,
            "reported_at_s": 300.0,
            "osnma_status": "failed",
            "trust": "low",
            "confirmed_by_operator": True,
        },
    ]
    blocked, report_log = blocked_edges(
        reports, graph.edge_index(), require_operator_confirmation=needs_confirmation, min_trust=min_trust
    )
    after = latest_departure(graph, with_blocked_edges(closures["syn_median"], blocked), state["safe"])
    deadline_before = float(apply_margin(base.deadline_s, margin_s)[card_index])
    deadline_after = float(apply_margin(after.deadline_s, margin_s)[card_index])
    plan.report_log = report_log

    card = {
        "node_id": card_node,
        "street": streets[card_index],
        "before_report": {
            "leave_by_local": format_local(BREACH_TIME, deadline_before, TZ),
            "leave_by_offset": format_offset(deadline_before),
            "via": via_street(graph, route_before),
        },
        "after_confirmed_report": {
            "leave_by_local": format_local(BREACH_TIME, deadline_after, TZ),
            "leave_by_offset": format_offset(deadline_after),
            "via": via_street(graph, after.route(card_index)),
        },
        "spoofed_report_applied": any(r["report_id"] == "syn_spoofed" and r["applied"] for r in report_log),
    }

    out = Path(out_root)
    meta = write_plan(
        plan,
        out,
        synthetic=SYNTHETIC,
        note=(
            "SYNTHETIC demo domain, not a real dam. "
            + ("margin_s substituted with 0 because no decision is recorded yet. " if margin_substituted else "")
            + "zone_c_buffer_m substituted locally."
        ),
    )

    examples = [int(n) for n in at_risk["node_id"].head(6)]
    write_map_layers(
        out / "map",
        graph,
        plan.edges,
        plan.nodes,
        synthetic=SYNTHETIC,
        projected=True,
        route_node_ids=sorted(set(examples + [card_node])),
        streets=plan.streets,
        extra={
            "dam_id": "demo_synthetic",
            "label": "SYNTHETIC",
            "scenarios": list(SCENARIOS),
            "margin_s": margin_s,
            "breach_time": BREACH_TIME,
            "tz": TZ,
            "examples": examples,
            "card_node": card_node,
            "ignored_cells": int(ignore.sum()) if ignore is not None else 0,
            "zones_crs": plan.meta.get("zones_crs"),
        },
    )

    return {
        "nodes": int(graph.n_nodes),
        "edges": int(graph.n_edges),
        "safe_nodes": int(state["safe"].sum()),
        "flooded_nodes": int(state["flooded"].sum()),
        "nodes_with_deadline": int(plan.nodes["deadline_s"].notna().sum()),
        "trapped_nodes": int(plan.nodes["zone_id"].isin(["zone_B", "zone_B1", "zone_B2"]).sum()),
        "refuges": int(refuges.is_refuge.sum()),
        "trapped_with_a_refuge": int(plan.nodes["refuge_node_id"].notna().sum()),
        "streets_with_deadline": 0 if plan.streets is None else int(len(plan.streets)),
        "earliest_street": None if plan.streets is None else plan.streets.iloc[0].to_dict(),
        "nearest_node_to_centre": int(nearest_node(graph, 20 * RES_M, -CHANNEL_ROW * RES_M)),
        "card": card,
        "ranking": plan.ranking.to_dict("records"),
        "report_log": report_log,
        "out_dir": str(out),
        "meta": meta,
    }


if __name__ == "__main__":
    import json

    print(json.dumps(main(), indent=1, default=str))
