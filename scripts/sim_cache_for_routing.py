"""Run the flood model and save exactly what the routing module (M-05) needs.

Why this exists: `scripts/simulate_kakhovka.py` both runs the model and scores it against
Sentinel and Landsat, which needs satellite caches that take a long time to build. The
routing module does not need the scoring, only the model output, so this runs the model and
saves the same `data/cache/sim_b{B}_n{n}.npz` files, which already carry everything:

    arrival   hours after the breach when water first reached the cell
    hmax      maximum depth over the run, metres
    snaps     depth snapshots, with snap_hours
    water0    water that was there before the breach, the river and the reservoir
    dist_km   distance along the river from the dam, for the model artefact limits
    z, active terrain and the cells the model computes on

Kakhovka 2023 only, as a hindcast of a real event (constraint C-09).

    PYTHONPATH=src python scripts/sim_cache_for_routing.py --layers      # download DEM and WorldCover
    PYTHONPATH=src python scripts/sim_cache_for_routing.py --quick       # one scenario, short
    PYTHONPATH=src python scripts/sim_cache_for_routing.py               # the 9 base scenarios
"""
from __future__ import annotations

import argparse
import importlib.util
import itertools
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from rasterio.enums import Resampling

from cassini.catalog import search
from cassini.load import make_grid, read_asset

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data/cache"
SCRIPTS = ROOT / "scripts"
AOI = [32.40, 46.45, 33.45, 46.82]
BASE_B = [300.0, 500.0, 800.0]
BASE_N = [0.7, 1.0, 1.4]


def simk():
    """Import simulate_kakhovka.py, which is a script and not a module."""
    spec = importlib.util.spec_from_file_location("simk", SCRIPTS / "simulate_kakhovka.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def layers() -> dict:
    """Download the two layers the model needs: Copernicus DEM and ESA WorldCover."""
    CACHE.mkdir(parents=True, exist_ok=True)
    grid = make_grid(AOI, 20)
    out = {}
    dem_path = CACHE / "dem_flood.npz"
    if not dem_path.exists():
        items = search("dem", AOI, "2000-01-01", "2030-01-01")
        dem = read_asset(items, "data", grid)
        np.savez_compressed(dem_path, dem=dem)
        out["dem"] = {"shape": list(dem.shape), "scenes": len(items)}
    wc_path = CACHE / "worldcover_flood.npz"
    if not wc_path.exists():
        items = list(search("worldcover", AOI, "2021-01-01", "2021-12-31"))
        wc = read_asset(items, "map", grid, Resampling.mode)
        np.savez_compressed(wc_path, wc=wc)
        out["worldcover"] = {"shape": list(wc.shape), "scenes": len(items)}
    out["ready"] = [p.name for p in (dem_path, wc_path) if p.exists()]
    return out


def run_one(b: float, nf: float, hours: float) -> dict:
    """One scenario: breach width b metres, roughness multiplied by nf."""
    module = simk()
    prepared = module.prepare()
    snap_hours = np.arange(0.0, hours + 0.1, 1.0)
    started = time.time()
    result = module.simulate(
        prepared["z"], prepared["h0"], prepared["nman"] * nf, prepared["active"],
        prepared["sea"], prepared["inj"], module.RES, hours,
        module.BreachParams(b_final_m=b), snap_hours=snap_hours,
    )
    path = CACHE / f"sim_b{int(b)}_n{nf:.1f}.npz"
    np.savez_compressed(
        path,
        arrival=result.arrival_h, hmax=result.hmax, snaps=result.snaps, snap_hours=result.snap_hours,
        z=prepared["z"], active=prepared["active"], water0=prepared["water0"], dist_km=prepared["dist_km"],
        t=result.series["t_h"], q=result.series["q_m3s"], hres=result.series["h_res_m"], b=b, nf=nf,
    )
    return {
        "scenario": path.stem,
        "b_final_m": b,
        "n_factor": nf,
        "q_peak_m3s": round(float(np.nanmax(result.series["q_m3s"]))),
        "wet_cells": int(np.isfinite(result.arrival_h).sum()),
        "runtime_s": round(time.time() - started, 1),
        "file_mb": round(path.stat().st_size / 1e6, 1),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--layers", action="store_true", help="only download DEM and WorldCover")
    ap.add_argument("--quick", action="store_true", help="one scenario, 12 hours, to time it")
    ap.add_argument("--hours", type=float, default=96.0)
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    print(json.dumps({"layers": layers()}, indent=1), flush=True)
    if args.layers:
        return

    if args.quick:
        print(json.dumps(run_one(500.0, 1.0, min(args.hours, 12.0)), indent=1))
        return

    jobs = list(itertools.product(BASE_B, BASE_N))
    done = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [pool.submit(run_one, b, nf, args.hours) for b, nf in jobs]
        for future in futures:
            row = future.result()
            done.append(row)
            print(json.dumps(row), flush=True)
    (ROOT / "outputs/sim").mkdir(parents=True, exist_ok=True)
    (ROOT / "outputs/sim/routing_cache_runs.json").write_text(json.dumps(done, indent=1))
    print(f"{len(done)} scenarios in {CACHE}")


if __name__ == "__main__":
    main()
