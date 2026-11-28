"""Quality control of a run and of a plan. Plain code, writes qa.json (section 6).

Verdict rule: any failed check gives `fail`, any check that could not run (missing input or a
tolerance that is not set) gives `warn`, otherwise `ok`.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import rasterio

from . import params as P
from .dams import Dam

PASS, FAIL, NA = "pass", "fail", "not_available"
ORDER = {"ok": 0, "warn": 1, "fail": 2}


def read_raster(path: Path) -> tuple[np.ndarray, float]:
    """Array with NaN for missing values, and the cell area in m²."""
    with rasterio.open(path) as ds:
        a = ds.read(1, masked=True).astype(float).filled(np.nan)
        return a, abs(ds.transform.a * ds.transform.e)


def _check(name, result, value=None, limit=None, unit=None, note=""):
    return {"name": name, "result": result, "value": value, "limit": limit, "unit": unit, "note": note}


def check_finite_depths(max_depth: np.ndarray) -> dict:
    bad_inf = int(np.isinf(max_depth).sum())
    bad_neg = int((max_depth < 0).sum())
    if bad_inf or bad_neg:
        return _check("finite_depths", FAIL, bad_inf + bad_neg, 0, "cells",
                      f"{bad_inf} infinite and {bad_neg} negative depth values")
    return _check("finite_depths", PASS, 0, 0, "cells", "no infinite or negative depths")


def check_volume_balance(meta: dict, tol: float | None) -> dict:
    vb = meta.get("volume_budget_m3")
    if not vb or not vb.get("initial"):
        return _check("volume_balance", NA, note="run_meta.json has no volume_budget_m3 from the flood model")
    err = abs(vb["final"] + vb.get("outflow", 0.0) - vb["initial"] - vb.get("inflow", 0.0)) / vb["initial"]
    if tol is None:
        return _check("volume_balance", NA, err, None, "relative",
                      "measured, but qa.volume_balance_rel_max is not set")
    return _check("volume_balance", PASS if err <= tol else FAIL, err, tol, "relative",
                  "volume in the domain plus outflow equals initial volume plus inflow")


def check_level(dem, max_depth, reservoir, arrival, level, tol) -> dict:
    if level is None:
        return _check("no_water_above_source", NA, note="no reservoir level in run_meta.json or the dam description")
    wet = np.isfinite(max_depth) & (max_depth > 0) & ~reservoir
    if arrival is not None:
        wet &= np.isfinite(arrival)  # only cells the breach water reaches
    if not wet.any():
        return _check("no_water_above_source", PASS, 0.0, tol, "m", "no wet cells outside the reservoir")
    excess = float(np.nanmax(dem[wet] + max_depth[wet]) - level)
    if tol is None:
        return _check("no_water_above_source", NA, excess, None, "m",
                      "measured, but qa.level_excess_max_m is not set")
    return _check("no_water_above_source", PASS if excess <= tol else FAIL, excess, tol, "m",
                  "highest water surface outside the reservoir minus the source level")


def check_reservoir_area(reservoir, cell_area, dam: Dam, tol) -> dict:
    area_km2 = float(reservoir.sum()) * cell_area / 1e6
    if dam.reservoir_area_km2 is None:
        return _check("reservoir_area", NA, area_km2, None, "km²", "dam description has no reservoir_area_km2")
    if dam.reservoir_area_km2 <= 0:
        return _check("reservoir_area", FAIL, area_km2, None, "km²", "dam description reservoir area is not positive")
    rel = abs(area_km2 - dam.reservoir_area_km2) / dam.reservoir_area_km2
    note = f"{area_km2:.2f} km² in the domain against {dam.reservoir_area_km2:.2f} km² in the dam description"
    if area_km2 == 0:
        return _check("reservoir_area", FAIL, rel, tol, "relative", note + ", the domain has no reservoir")
    if tol is None:
        return _check("reservoir_area", NA, rel, None, "relative", note + ", qa.reservoir_area_rel_max is not set")
    return _check("reservoir_area", PASS if rel <= tol else FAIL, rel, tol, "relative", note)


def check_reservoir_volume(dem, reservoir, cell_area, level) -> dict:
    if not reservoir.any():
        return _check("reservoir_volume", FAIL, 0.0, 0.0, "m³", "the reservoir mask is empty")
    if level is None:
        return _check("reservoir_volume", NA, note="no reservoir level in run_meta.json or the dam description")
    depth = np.clip(level - dem[reservoir], 0, None)
    vol = float(np.nansum(depth) * cell_area)
    if vol <= 0:
        return _check("reservoir_volume", FAIL, vol, 0.0, "m³",
                      "the reservoir holds no water below the source level")
    return _check("reservoir_volume", PASS, vol, 0.0, "m³", "volume of the reservoir below the source level is positive")


def run_checks(run_dir: Path, domain_dir: Path, dam: Dam, params: dict, scenario_id: str) -> dict:
    run_dir, domain_dir = Path(run_dir), Path(domain_dir)
    meta_path = run_dir / "run_meta.json"
    meta = json.loads(meta_path.read_text()) if meta_path.exists() else {}
    checks: list[dict] = []
    try:
        max_depth, cell_area = read_raster(run_dir / "max_depth.tif")
        dem, _ = read_raster(domain_dir / "dem.tif")
        res, _ = read_raster(domain_dir / "reservoir_mask.tif")
        reservoir = np.nan_to_num(res) > 0
        arrival = read_raster(run_dir / "arrival_time.tif")[0] if (run_dir / "arrival_time.tif").exists() else None
    except (FileNotFoundError, rasterio.errors.RasterioIOError) as e:
        checks.append(_check("inputs_present", FAIL, note=f"missing input: {e}"))
    else:
        level = meta.get("reservoir_level_m", dam.reservoir_level_m)
        checks += [
            check_finite_depths(max_depth),
            check_volume_balance(meta, P.get(params, "qa.volume_balance_rel_max")),
            check_level(dem, max_depth, reservoir, arrival, level, P.get(params, "qa.level_excess_max_m")),
            check_reservoir_area(reservoir, cell_area, dam, P.get(params, "qa.reservoir_area_rel_max")),
            check_reservoir_volume(dem, reservoir, cell_area, level),
        ]
    return summarise(checks, dam_id=dam.dam_id, scenario_id=scenario_id, synthetic=bool(meta.get("synthetic")))


def check_plan(plan_dir: Path) -> dict:
    plan_dir = Path(plan_dir)
    checks = []
    nodes = plan_dir / "nodes.parquet"
    if nodes.exists():
        import pandas as pd
        n = len(pd.read_parquet(nodes))
        checks.append(_check("plan_nodes", PASS if n > 0 else FAIL, n, 1, "nodes", "nodes with deadlines"))
    else:
        checks.append(_check("plan_nodes", FAIL, note="routing wrote no nodes.parquet"))
    zones = plan_dir / "zones.geojson"
    checks.append(_check("plan_zones", PASS if zones.exists() else FAIL,
                         note="zones.geojson present" if zones.exists() else "routing wrote no zones.geojson"))
    return summarise(checks)


def summarise(checks: list[dict], **extra) -> dict:
    failed = [c for c in checks if c["result"] == FAIL]
    unknown = [c for c in checks if c["result"] == NA]
    if failed:
        verdict = "fail"
        reason = ("Failed: " + "; ".join(f"{c['name']} ({c['note']})" for c in failed)
                  + ". This result does not reach the plan or the phones.")
    elif unknown:
        verdict = "warn"
        reason = ("Could not verify: " + "; ".join(f"{c['name']} ({c['note']})" for c in unknown)
                  + ". A human has to review this result.")
    else:
        verdict, reason = "ok", "All checks passed."
    return {"verdict": verdict, "checks": checks, "reason": reason, **extra}


def worst(verdicts) -> str:
    return max(verdicts, key=ORDER.__getitem__, default="fail")
