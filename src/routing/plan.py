"""Assemble the plan of one dam and write it in the format of section 6.

Output files: edges.parquet, nodes.parquet, zones.geojson, ranking.csv, plan_meta.json.
Missing values mean "the road does not close" and "water does not reach here", never a
large number.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from shapely import transform as shapely_transform

from .deadline import DeadlineResult, apply_margin, combine_scenarios, first_closing_edge, latest_departure
from .graph import RoadGraph
from .refuge import Refuges, refuge_of
from .streets import street_deadlines, via_street
from .zones import INSTRUCTION_CODE, assign_zones, zone_polygons


def _nullable(value: float) -> float | None:
    """inf and NaN become a missing value in the output files."""
    return None if value is None or not np.isfinite(value) else float(value)


@dataclass
class Plan:
    dam_id: str
    edges: pd.DataFrame
    nodes: pd.DataFrame
    zones: list[dict]
    ranking: pd.DataFrame | None = None
    streets: pd.DataFrame | None = None
    report_log: list[dict] | None = None
    meta: dict = field(default_factory=dict)


def build_plan(
    dam_id: str,
    graph: RoadGraph,
    t_close_by_scenario: dict[str, np.ndarray],
    safe: np.ndarray,
    flooded: np.ndarray,
    near_flood: np.ndarray,
    margin_s: float,
    dry: np.ndarray | None = None,
    traversal: str | None = None,
    ranking: list[dict] | None = None,
    node_streets: list[str] | None = None,
    street_percentile: float | None = None,
    breach_time: str | None = None,
    tz: str | None = None,
    report_log: list[dict] | None = None,
    zone_cell_m: float | None = None,
    zones_to_lonlat=None,
    refuges: Refuges | None = None,
    node_depth_m: np.ndarray | None = None,
) -> Plan:
    """Run every scenario, take the earliest deadline per node and lay out the tables."""
    if not t_close_by_scenario:
        raise ValueError("at least one scenario is required")
    kwargs = {} if traversal is None else {"traversal": traversal}
    results: dict[str, DeadlineResult] = {
        name: latest_departure(graph, close, safe, **kwargs)
        for name, close in t_close_by_scenario.items()
    }
    earliest, span, binding = combine_scenarios(results)

    # Being out of the flood and being in the safe zone are not the same thing. The safe zone
    # keeps a buffer beyond the water, which is where we want people to end up. Ground the
    # water never covers is where they stop being in danger. Someone who can reach the second
    # but not the first is not trapped, and telling them to go upstairs would be wrong, so the
    # search is run for both and the better answer of the two is the one that is published.
    dry_results: dict[str, DeadlineResult] | None = None
    dry_earliest = dry_span = None
    dry_binding: list[str] | None = None
    if dry is not None:
        target = np.asarray(dry, dtype=bool) | np.asarray(safe, dtype=bool)
        dry_results = {
            name: latest_departure(graph, close, target, **kwargs)
            for name, close in t_close_by_scenario.items()
        }
        dry_earliest, dry_span, dry_binding = combine_scenarios(dry_results)

    def usable(result_set, binding_list, combined, i) -> bool:
        """A route whose deadline is at or before the breach is not a route anybody could take."""
        return bool(result_set[binding_list[i]].has_route(i) and combined[i] > 0.0)

    to_safe = np.array([usable(results, binding, earliest, i) for i in range(graph.n_nodes)])
    to_dry = (
        np.array([usable(dry_results, dry_binding, dry_earliest, i) for i in range(graph.n_nodes)])
        if dry_results is not None
        else to_safe
    )
    # Published per node: the safe zone while it is still reachable, otherwise dry ground.
    use_dry = ~to_safe & to_dry
    if dry_results is not None and use_dry.any():
        earliest = np.where(use_dry, dry_earliest, earliest)
        span = np.where(use_dry[:, None], dry_span, span)
        binding = [dry_binding[i] if use_dry[i] else binding[i] for i in range(graph.n_nodes)]
    has_route = to_safe | to_dry

    deadline = apply_margin(earliest, margin_s)
    # The range is shown next to the deadline, so the margin has to come off both. Otherwise
    # a card reads "leave by 13:03" with a range starting at 13:18, which is nonsense.
    span = np.column_stack([apply_margin(span[:, 0], margin_s), apply_margin(span[:, 1], margin_s)])

    scenario_names = list(t_close_by_scenario)
    # Cleaned once per scenario: a road that never closes carries infinity inside the
    # computation and a missing value in the files.
    close_clean = {
        name: np.where(np.isnan(t_close_by_scenario[name]), np.inf, t_close_by_scenario[name])
        for name in scenario_names
    }
    close_stack = np.vstack([close_clean[name] for name in scenario_names])
    t_close_ensemble = close_stack.min(axis=0)

    finite = np.isfinite(close_stack)
    per_scenario = [
        {name: (value if ok else None) for name, value, ok in zip(scenario_names, values, flags)}
        for values, flags in zip(close_stack.T.tolist(), finite.T.tolist())
    ]
    edge_frame = pd.DataFrame(
        {
            "edge_id": [e.edge_id for e in graph.edges],
            "u": graph.node_ids[[e.u for e in graph.edges]],
            "v": graph.node_ids[[e.v for e in graph.edges]],
            "length_m": [e.length_m for e in graph.edges],
            "travel_time_s": [e.travel_time_s for e in graph.edges],
            "highway": [e.highway for e in graph.edges],
            "bridge": [e.bridge for e in graph.edges],
            "name": [e.name for e in graph.edges],
            "t_close_s": np.where(np.isfinite(t_close_ensemble), t_close_ensemble, np.nan),
            "t_close_by_scenario": per_scenario,
        }
    )

    # Whether high ground is in reach decides which half of class B a node belongs to, so it
    # has to be known before the zones are assigned, not after.
    has_refuge = (
        np.array([refuge_of(refuges, i) >= 0 for i in range(graph.n_nodes)])
        if refuges is not None
        else None
    )
    zone_class = assign_zones(flooded, has_route, near_flood, has_refuge)

    streets = list(node_streets) if node_streets is not None else [""] * graph.n_nodes
    if len(streets) != graph.n_nodes:
        raise ValueError("node_streets must have one name per node")

    columns: dict[str, list] = {
        key: []
        for key in (
            "node_id", "street", "via", "lon", "lat", "safe", "can_exit", "deadline_s",
            "deadline_target",
            "deadline_range_s", "route_edges", "first_closing_edge", "binding_scenario", "zone_id",
            # Where there is no way out any more: the driest ground still in reach.
            "water_depth_m", "is_refuge", "refuge_node_id", "refuge_deadline_s",
            "refuge_route_edges", "refuge_depth_m", "refuge_street", "refuge_next_node_id",
        )
    }
    node_ids = graph.node_ids.tolist()
    edge_ids = [e.edge_id for e in graph.edges]
    for i in range(graph.n_nodes):
        result = (dry_results if use_dry[i] and dry_results is not None else results)[binding[i]]
        route = result.route(i) if result.has_route(i) else []
        closure_here = close_clean[binding[i]]
        bottleneck = min(route, key=lambda k: closure_here[k]) if route else -1
        columns["node_id"].append(int(node_ids[i]))
        columns["street"].append(streets[i])
        columns["via"].append(via_street(graph, route))
        columns["lon"].append(float(graph.lon[i]))
        columns["lat"].append(float(graph.lat[i]))
        columns["safe"].append(bool(safe[i]))
        columns["can_exit"].append(bool(dry[i]) if dry is not None else bool(safe[i]))
        columns["deadline_target"].append("dry_ground" if use_dry[i] else "safe_zone")
        columns["deadline_s"].append(_nullable(deadline[i]))
        columns["deadline_range_s"].append([_nullable(span[i, 0]), _nullable(span[i, 1])])
        columns["route_edges"].append([edge_ids[k] for k in route])
        columns["first_closing_edge"].append(edge_ids[bottleneck] if bottleneck >= 0 else None)
        columns["binding_scenario"].append(binding[i])
        columns["zone_id"].append(f"zone_{zone_class[i]}" if zone_class[i] else None)

        # The way to high ground is worked out for everyone who is not already safe, not only
        # for those with no route out. Someone whose deadline has passed needs exactly this
        # answer, and by then it is too late to compute it.
        refuge_index, refuge_route = -1, []
        if refuges is not None and not safe[i]:
            refuge_index = refuge_of(refuges, i)
            if refuge_index >= 0 and not result.has_route(i):
                # The full route is only stored for those who have nothing else, because a
                # route per node for a whole region is megabytes of repetition. The next step
                # is enough to rebuild any of them.
                refuge_route = refuges.result.route(i)
        columns["water_depth_m"].append(
            float(node_depth_m[i])
            if node_depth_m is not None and np.isfinite(node_depth_m[i])
            else None
        )
        columns["is_refuge"].append(bool(refuges.is_refuge[i]) if refuges is not None else False)
        columns["refuge_node_id"].append(int(node_ids[refuge_index]) if refuge_index >= 0 else None)
        columns["refuge_deadline_s"].append(
            _nullable(float(refuges.result.deadline_s[i])) if refuge_index >= 0 else None
        )
        columns["refuge_route_edges"].append([edge_ids[k] for k in refuge_route])
        columns["refuge_depth_m"].append(
            float(refuges.depth_m[refuge_index])
            if refuge_index >= 0 and np.isfinite(refuges.depth_m[refuge_index])
            else None
        )
        columns["refuge_street"].append(streets[refuge_index] if refuge_index >= 0 else None)
        step = int(refuges.result.next_node[i]) if refuges is not None and refuge_index >= 0 else -1
        columns["refuge_next_node_id"].append(int(node_ids[step]) if step >= 0 else None)

    # Zone polygons are squares of the model grid, so their size is the grid step and never
    # a number chosen here. Without it the classes are still on the nodes, but no polygon is
    # built, because a polygon of the wrong cell size is worse than none.
    zones = []
    if graph.x is not None and graph.y is not None and zone_cell_m is not None:
        for zone_id, cls, polygon in zone_polygons(zone_class, graph.x, graph.y, cell_m=zone_cell_m):
            in_zone = zone_class == cls
            finite = deadline[in_zone]
            finite = finite[np.isfinite(finite)]
            if zones_to_lonlat is not None:
                polygon = shapely_transform(
                    polygon,
                    lambda coords: np.column_stack(zones_to_lonlat(coords[:, 0], coords[:, 1])),
                )
            with_refuge = (
                int(sum(1 for i in np.nonzero(in_zone)[0] if columns["refuge_node_id"][i] is not None))
                if refuges is not None
                else 0
            )
            zones.append(
                {
                    "zone_id": zone_id,
                    "zone_class": cls,
                    "instruction_code": INSTRUCTION_CODE[cls],
                    "deadline_min_s": float(finite.min()) if len(finite) else None,
                    "n_nodes": int(in_zone.sum()),
                    "n_with_high_ground": with_refuge,
                    "polygon": polygon,
                }
            )

    street_rows = (
        street_deadlines(streets, deadline, street_percentile)
        if street_percentile is not None
        else None
    )

    return Plan(
        dam_id=dam_id,
        edges=edge_frame,
        nodes=pd.DataFrame(columns),
        zones=zones,
        ranking=pd.DataFrame(ranking) if ranking else None,
        streets=pd.DataFrame(street_rows) if street_rows else None,
        report_log=report_log,
        meta={
            "dam_id": dam_id,
            "scenarios": scenario_names,
            "margin_s": float(margin_s),
            "traversal": traversal or "enter_before_close",
            "street_percentile": street_percentile,
            "zone_cell_m": zone_cell_m,
            "zones_crs": "EPSG:4326" if zones_to_lonlat is not None else "local metric frame of the dam",
            "refuges": None if refuges is None else int(refuges.is_refuge.sum()),
            "breach_time": breach_time,
            "tz": tz,
        },
    )


def code_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except Exception:
        return "unknown"


def config_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def write_plan(plan: Plan, out_dir: Path | str, synthetic: bool, note: str = "") -> dict:
    """Write the plan files. `synthetic` is recorded in the metadata as required by C-03."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    plan.edges.to_parquet(out / "edges.parquet", index=False)
    plan.nodes.to_parquet(out / "nodes.parquet", index=False)

    features = []
    for z in plan.zones:
        from shapely.geometry import mapping

        features.append(
            {
                "type": "Feature",
                "geometry": mapping(z["polygon"]),
                "properties": {
                    "zone_id": z["zone_id"],
                    "zone_class": z["zone_class"],
                    "instruction_code": z["instruction_code"],
                    "deadline_min_s": z["deadline_min_s"],
                    "n_nodes": z["n_nodes"],
                    "n_with_high_ground": z.get("n_with_high_ground", 0),
                    "crs": plan.meta.get("zones_crs"),
                    "synthetic": bool(synthetic),
                },
            }
        )
    (out / "zones.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8"
    )

    if plan.ranking is not None:
        plan.ranking.to_csv(out / "ranking.csv", index=False)
    if plan.streets is not None:
        plan.streets.to_csv(out / "streets.csv", index=False)
    if plan.report_log is not None:
        (out / "reports_log.json").write_text(
            json.dumps(plan.report_log, indent=1), encoding="utf-8"
        )

    meta = dict(plan.meta)
    meta.update(
        {
            "synthetic": bool(synthetic),
            "code_commit": code_commit(),
            "config_hash": config_hash(plan.meta),
            "note": note,
            "files": sorted(p.name for p in out.iterdir()),
        }
    )
    (out / "plan_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return meta
