"""A real run of the routing module: model output plus a road network, out comes a plan.

This is the entry point that was missing. It reads the scenario files of the flood model
(M-02) and a road network, and writes the plan of section 6 for a real dam.

    PYTHONPATH=src python -m routing.run --dam kakhovka_hindcast_2023 \
        --osm data/cache/team_osm/oleshky.json \
        --runs data/cache --aoi 32.40 46.45 33.45 46.82 \
        --breach-time 2023-06-05T23:50:00+00:00 --tz Europe/Kyiv

Every number it produces comes from the deterministic model, never from a guess: a parameter
without a decision in configs/params.yaml stops the run (C-06, and section 5).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .closure import edge_closure_times, refine
from .export import write_map_layers
from .islands import find_islands, islands_geojson
from .graph import node_streets
from .masks import ignore_mask, permanent_water_mask
from .model_io import artefact_limits_mask, grid_of, load_ensemble
from .osm import WALK_PROFILE, from_utm, graph_from_overpass, load_overpass, to_utm
from .params import load_params, optional, require
from .plan import build_plan, write_plan
from .ranking import deadline_grid, labels_from_centres, rank_settlements_full
from .refuge import find_refuges, sample_nodes
from .safe_zone import flood_envelope, mainland_dry, node_state, safe_cells
from .water import write_mask_overlay, write_water_overlay
from .water_bodies import load_osm_water, water_mask


def run(
    dam_id: str,
    osm_path: Path | str,
    runs_dir: Path | str,
    aoi,
    out_root: Path | str | None = None,
    breach_time: str | None = None,
    tz: str | None = None,
    population: np.ndarray | None = None,
    settlements: list[tuple[str, float, float]] | None = None,
    water_osm: list[str] | None = None,
    profile: str = "car",
    params_path: Path | str | None = None,
) -> dict:
    params = load_params(params_path)
    threshold_m = require(params, "routing.road_closed_depth_m")
    wet_depth_m = require(params, "routing.envelope_wet_depth_m")
    speeds = require(params, "routing.speeds_kmh")
    sample_step = require(params, "routing.edge_sample_step_m")
    safe_buffer_m = require(params, "routing.safe_buffer_m")
    mainland_only = require(params, "routing.safe_mainland_only")
    ignore_oneway = require(params, "routing.ignore_oneway")
    ignore_bridges = require(params, "routing.ignore_bridges")
    street_percentile = require(params, "routing.street_percentile")
    node_influence_m = require(params, "routing.node_influence_m")
    rank_threshold_s = require(params, "ranking.time_threshold_s")
    settlement_radius_m = require(params, "ranking.settlement_radius_m")
    # These two have no decision yet, so a real run stops here instead of inventing a number.
    margin_s = require(params, "routing.margin_s")
    zone_c_buffer_m = require(params, "routing.zone_c_buffer_m")
    walk_threshold_m = (
        optional(params, "routing.walk_closed_depth_m") if profile == WALK_PROFILE else None
    )
    closed_depth_m = walk_threshold_m if profile == WALK_PROFILE and walk_threshold_m else threshold_m

    runs = load_ensemble(runs_dir, closed_depth_m)
    first = next(iter(runs.values()))
    with np.load(Path(runs_dir) / f"{first.scenario}.npz") as data:
        grid = grid_of(data, aoi)

    graph_kwargs = {"ignore_oneway": ignore_oneway, "source": "the OpenStreetMap API"}
    if profile == WALK_PROFILE:
        graph_kwargs |= {
            "profile": WALK_PROFILE,
            "walking_speed_kmh": require(params, "routing.walking_speed_kmh"),
            # Railway embankments stay above the water. They are also an active railway, so
            # this is a human decision, recorded in configs/params.yaml.
            "use_railways": require(params, "routing.walk_use_railways"),
        }
    graph, geometries, osm_summary = graph_from_overpass(load_overpass(osm_path), speeds, **graph_kwargs)
    if graph.n_edges == 0:
        raise ValueError(f"no usable roads in {osm_path}")

    # Cells that must not close a road: water that was already there, and the band where the
    # model is not trusted. Both come from the model's own layers.
    ignore = ignore_mask(
        permanent_water_mask(reservoir_mask=first.permanent_water)
        if first.permanent_water is not None
        else None,
        artefact_limits_mask(
            first,
            optional(params, "routing.artefact_exclude_within_m"),
            optional(params, "routing.artefact_exclude_beyond_m"),
        ),
    )
    bridge_flags = np.array([e.bridge for e in graph.edges]) if ignore_bridges else None

    closures = {
        name: edge_closure_times(
            grid, model.closure_s, geometries, sample_step, ignore_mask=ignore, bridge=bridge_flags
        )
        for name, model in runs.items()
    }
    envelope = flood_envelope([model.max_depth_m for model in runs.values()], wet_depth_m)
    safe_grid = safe_cells(envelope, grid.res_m, safe_buffer_m, mainland_only=mainland_only)
    state = node_state(
        grid, graph.x, graph.y, envelope, safe_grid, zone_c_buffer_m, res_m=grid.res_m
    )

    # For anyone left without a route out: the driest ground the roads can still reach.
    # Deepest water over the ensemble per cell, so a refuge is judged on the worst case.
    worst_depth = np.maximum.reduce([model.max_depth_m for model in runs.values()])
    node_depth = sample_nodes(grid, graph.x, graph.y, worst_depth, outside_value=0.0)
    node_elevation = sample_nodes(grid, graph.x, graph.y, first.elevation_m)
    earliest_closure = np.minimum.reduce(list(closures.values()))
    # Getting out means reaching dry ground that is connected to the outside. A dry patch the
    # flood surrounds is not an exit: that is an island, and an island is exactly where high
    # ground is worth computing. The safe zone sits a further 500 m back and is stricter than
    # either, so it cannot be what decides whether somebody is trapped.
    exit_ground = mainland_dry(envelope)
    dry = sample_nodes(grid, graph.x, graph.y, exit_ground.astype(float), outside_value=1.0) > 0.5
    refuges = find_refuges(
        graph,
        earliest_closure,
        node_depth,
        state["safe"],
        elevation_m=node_elevation,
        max_depth_m=optional(params, "routing.refuge_max_depth_m"),
        dry=dry,
    )

    plan = build_plan(
        dam_id=dam_id,
        graph=graph,
        t_close_by_scenario=closures,
        safe=state["safe"],
        flooded=state["flooded"],
        near_flood=state["near_flood"],
        margin_s=margin_s,
        dry=dry,
        node_streets=node_streets(graph),
        street_percentile=street_percentile,
        breach_time=breach_time,
        tz=tz,
        zone_cell_m=grid.res_m,
        zones_to_lonlat=lambda x, y: from_utm(
            x, y, osm_summary["utm_zone"], osm_summary["northern_hemisphere"]
        ),
        refuges=refuges,
        node_depth_m=node_depth,
    )

    if population is not None and settlements:
        labels, names = labels_from_centres(grid, settlements, settlement_radius_m)
        deadlines_on_grid = deadline_grid(
            grid, graph.x, graph.y, plan.nodes["deadline_s"].to_numpy(dtype=float), node_influence_m
        )
        plan.ranking = pd.DataFrame(
            rank_settlements_full(
                population, first.arrival_s, deadlines_on_grid, labels, names, rank_threshold_s
            )
        )

    out = Path(out_root) if out_root else Path("data/plans") / dam_id
    meta = write_plan(
        plan,
        out,
        synthetic=False,
        note=(
            f"Real run. Water from the flood model, scenarios: {', '.join(runs)}. "
            f"Roads from OpenStreetMap. Profile: {profile}."
            + ("" if population is not None else " No population raster, so no ranking.")
            + (
                " refuge_max_depth_m is not set, so a refuge is offered whatever the water "
                "depth there: read refuge_depth_m before showing it to anyone."
                if optional(params, "routing.refuge_max_depth_m") is None
                else ""
            )
        ),
    )

    # The water itself, as the earliest arrival over the ensemble: the same worst case the
    # deadlines are built on, so the map and the card never disagree.
    earliest_arrival = np.fmin.reduce([model.arrival_s for model in runs.values()])
    water = write_water_overlay(
        out / "map",
        grid,
        earliest_arrival,
        osm_summary["utm_zone"],
        osm_summary["northern_hemisphere"],
    )

    # The safe zone as a flat green layer, the same colour the team's earlier map used:
    # ground at least safe_buffer_m outside the envelope of every scenario, mainland only.
    #
    # Painted over the whole grid on purpose, including the cells the hydraulic model never
    # computed. Those are left out of the computation because the water cannot reach them:
    # higher than 30 m, far from the river, or upstream of the dam. Clipping the green to the
    # computed band hid exactly the ground people need, the bluff Kherson stands on among it.
    safe_overlay = write_mask_overlay(
        out / "map",
        grid,
        safe_grid,
        colour=(40, 150, 80, 70),
        utm_zone=osm_summary["utm_zone"],
        north=osm_summary["northern_hemisphere"],
        name="safe.png",
    )

    # The high ground itself, as patches of land rather than road nodes: a point per piece of
    # dry ground the flood surrounds, which is what somebody looking at the map needs to see.
    islands = find_islands(envelope, grid, first.elevation_m)  # terrain only breaks ties
    (out / "map").mkdir(parents=True, exist_ok=True)
    (out / "map" / "islands.geojson").write_text(
        json.dumps(
            islands_geojson(
                islands,
                lambda x, y: from_utm(x, y, osm_summary["utm_zone"], osm_summary["northern_hemisphere"]),
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    # Rivers and lakes, so the walk from a tapped point to the nearest road goes round them
    # instead of straight across. The source is OpenStreetMap, the same data the basemap
    # draws: the model's own channel mask is narrow, and WorldCover calls the Koshova branch
    # at Kherson sand and grass. Burned at a fifth of the model step, because a 100 m cell
    # cannot hold an 80 m river.
    standing_water = None
    barrier_grid = refine(grid, 5)
    barrier = None
    if water_osm:
        areas, lines = load_osm_water(water_osm)
        barrier = water_mask(
            areas, lines, barrier_grid,
            lambda lon, lat: to_utm(lon, lat, osm_summary["utm_zone"], osm_summary["northern_hemisphere"]),
        )
        barrier_source = f"OpenStreetMap: {len(areas)} water areas, {len(lines)} waterways"
    elif first.permanent_water is not None:
        barrier, barrier_grid = first.permanent_water, grid
        barrier_source = "the model's own permanent water, which is narrower than the real river"
    if barrier is not None:
        standing_water = write_mask_overlay(
            out / "map",
            barrier_grid,
            barrier,
            colour=(40, 120, 200, 255),
            utm_zone=osm_summary["utm_zone"],
            north=osm_summary["northern_hemisphere"],
            name="standing_water.png",
        )
        standing_water["source"] = barrier_source

    at_risk = plan.nodes[plan.nodes["deadline_s"].notna()].sort_values("deadline_s")
    write_map_layers(
        out / "map",
        graph,
        plan.edges,
        plan.nodes,
        synthetic=False,
        projected=False,
        route_node_ids=[int(n) for n in at_risk["node_id"].head(8)],
        streets=plan.streets,
        extra={
            "dam_id": dam_id,
            "profile": profile,
            # Needed by the map in both profiles: the walk from where somebody stands to the
            # nearest road is on foot even when the plan routes a car.
            "walking_speed_kmh": require(params, "routing.walking_speed_kmh"),
            "scenarios": list(runs),
            "margin_s": margin_s,
            "breach_time": breach_time,
            "tz": tz,
            "examples": [int(n) for n in at_risk["node_id"].head(8)],
            "card_node": int(at_risk["node_id"].iloc[len(at_risk) // 2]) if len(at_risk) else None,
            "osm": osm_summary,
            "zones_crs": plan.meta.get("zones_crs"),
            "water": water,
            "standing_water": standing_water,
            "islands": {
                "file": "islands.geojson",
                "count": len(islands),
                "largest_ha": round(islands[0].area_m2 / 10_000.0, 1) if islands else 0,
                "rule": (
                    "dry ground the flood surrounds, keeping only patches with a cell dry "
                    "together with all four of its neighbours"
                ),
            },
            # The live search in the browser has to obey the same limit as the plan: nobody is
            # sent to stand in water deeper than this, however much drier it is than home.
            "refuge_max_depth_m": optional(params, "routing.refuge_max_depth_m"),
            "safe_ground": {
                **safe_overlay,
                "rule": (
                    f"dry ground at least {safe_buffer_m:.0f} m outside the flood envelope of "
                    f"all {len(runs)} scenarios"
                    + (", mainland only, so an island the water surrounds does not count"
                       if mainland_only else "")
                    + ". Beyond the band the model computes, the ground is dry because the"
                    + " water cannot reach it: above 30 m, far from the river, or upstream"
                ),
            },
        },
    )
    return {
        "dam_id": dam_id,
        "profile": profile,
        "scenarios": list(runs),
        "grid": [grid.n_rows, grid.n_cols, grid.res_m],
        "osm": osm_summary,
        "ignored_cells": int(ignore.sum()) if ignore is not None else 0,
        "water_overlay": water,
        "safe_overlay": safe_overlay,
        "modelled_cells": int(modelled.sum()),
        "layers_missing_from_the_model": sorted(
            name for name, value in (
                ("water0", first.permanent_water), ("dist_km", first.dist_from_dam_m),
                ("z", first.elevation_m), ("active", first.active),
            ) if value is None
        ),
        "safe_nodes": int(state["safe"].sum()),
        "flooded_nodes": int(state["flooded"].sum()),
        "nodes_with_deadline": int(plan.nodes["deadline_s"].notna().sum()),
        "zone_a_can_still_leave": int((plan.nodes["zone_id"] == "zone_A").sum()),
        "zone_b1_high_ground_in_reach": int((plan.nodes["zone_id"] == "zone_B1").sum()),
        "zone_b2_nowhere_to_go": int((plan.nodes["zone_id"] == "zone_B2").sum()),
        "zone_c_dry_but_next_to_it": int((plan.nodes["zone_id"] == "zone_C").sum()),
        "refuges": int(refuges.is_refuge.sum()),
        "islands": len(islands),
        "deadline_to_dry_ground_only": int((plan.nodes["deadline_target"] == "dry_ground").sum()),
        "streets_with_deadline": 0 if plan.streets is None else int(len(plan.streets)),
        "earliest_streets": plan.streets.head(5).to_dict("records") if plan.streets is not None else [],
        "out_dir": str(out),
        "meta": meta,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Routes and deadlines for a real dam (M-05)")
    ap.add_argument("--dam", required=True)
    ap.add_argument("--osm", required=True, help="OpenStreetMap extract, JSON")
    ap.add_argument("--runs", required=True, help="folder with the model scenario files")
    ap.add_argument("--aoi", nargs=4, type=float, required=True, metavar=("LON0", "LAT0", "LON1", "LAT1"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--breach-time", default=None)
    ap.add_argument("--tz", default=None)
    ap.add_argument("--profile", default="car", choices=["car", WALK_PROFILE])
    ap.add_argument("--water-osm", nargs="*", default=None,
                    help="Overpass answers with water areas and waterways, for the barrier")
    args = ap.parse_args(argv)

    summary = run(
        dam_id=args.dam,
        osm_path=args.osm,
        runs_dir=args.runs,
        aoi=args.aoi,
        out_root=args.out,
        breach_time=args.breach_time,
        tz=args.tz,
        profile=args.profile,
        water_osm=args.water_osm,
    )
    summary.pop("meta", None)
    print(json.dumps(summary, indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
