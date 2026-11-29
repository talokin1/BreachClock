"""Reading the output of the flood model (M-02) into the routing module.

The model saves one file per scenario, `data/cache/sim_b{B}_n{n}.npz`, written by
`scripts/sim_cache_for_routing.py` (or by `scripts/simulate_kakhovka.py`, same format):

| key | meaning |
|---|---|
| `snaps`, `snap_hours` | depth snapshots, metres, and their times in hours |
| `arrival` | hours after the breach when a cell first got wet, NaN if never |
| `hmax` | maximum depth over the run, metres |
| `water0` | water that was there before the breach: the river and the reservoir |
| `dist_km` | distance along the river from the dam, for the model artefact limits |
| `z`, `active` | terrain and the cells the model computes on |

Only the first four are required. The run of another dam may carry fewer, and each missing
one costs something specific rather than stopping the run:

| missing | what is lost |
|---|---|
| `water0` | permanent water is not marked, so every crossing of the river closes in the first time step |
| `dist_km` | the per dam artefact limits cannot be applied |
| `z` | high ground is chosen on water depth alone, with no terrain to break ties |
| `active` | nothing: it is only reported |

The grid itself is not in the file. For the Kakhovka runs it is the simulation grid of
`simulate_kakhovka.py`, `make_grid(AOI, 20)` aggregated by a factor of 5, which `grid_of`
rebuilds rather than hardcoding. A domain built by another pipeline carries its own origin,
and `grid_of` takes it when the file has one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .closure import Grid, closure_grid_from_depths

HOUR_S = 3600.0


@dataclass
class ModelRun:
    """One scenario as the routing module needs it. All times in seconds from the breach."""

    scenario: str
    closure_s: np.ndarray  # first moment the depth passed the road threshold, NaN if never
    arrival_s: np.ndarray  # first moment the cell got wet at all
    max_depth_m: np.ndarray
    permanent_water: np.ndarray | None
    dist_from_dam_m: np.ndarray | None
    active: np.ndarray | None
    elevation_m: np.ndarray | None


def grid_of(
    npz: dict | np.lib.npyio.NpzFile,
    aoi=None,
    source_res_m: float = 20.0,
    factor: int = 5,
    res_m: float | None = None,
) -> Grid:
    """The simulation grid of a run.

    A file that carries its own origin, as `x0y1`, is believed: that is how a domain built for
    another dam says where it is. Otherwise the grid is rebuilt from the area of interest, the
    way `simulate_kakhovka.py` made it.
    """
    rows, cols = np.asarray(npz["hmax"]).shape
    step = float(res_m) if res_m is not None else source_res_m * factor

    if "x0y1" in getattr(npz, "files", npz):
        x0, y1 = (float(v) for v in np.asarray(npz["x0y1"]).ravel()[:2])
        return Grid(x0=x0 + step / 2.0, y0=y1 - step / 2.0, res_m=step, n_rows=rows, n_cols=cols)

    if aoi is None:
        raise ValueError("the run has no origin of its own, so the area of interest is required")
    from cassini.load import make_grid  # imported here so the module works without the model

    fine = make_grid(list(aoi), source_res_m)
    return Grid(
        x0=float(fine.transform.c) + step / 2.0,
        y0=float(fine.transform.f) - step / 2.0,
        res_m=step,
        n_rows=int(rows),
        n_cols=int(cols),
    )


def load_run(path: Path | str, road_closed_depth_m: float) -> ModelRun:
    """Read one scenario and turn the depth snapshots into a closure time per cell (rule 1)."""
    if road_closed_depth_m is None:
        raise ValueError("the closure depth threshold is a required parameter")
    path = Path(path)
    with np.load(path, allow_pickle=False) as data:
        present = set(data.files)
        missing = {"snaps", "snap_hours", "arrival", "hmax"} - present
        if missing:
            raise KeyError(f"{path.name} has no {sorted(missing)}: it is not a model run")

        def optional_layer(name: str, dtype):
            return np.asarray(data[name], dtype=dtype) if name in present else None

        snaps = np.asarray(data["snaps"], dtype=np.float32)
        times_s = np.asarray(data["snap_hours"], dtype=float) * HOUR_S
        closure_s = closure_grid_from_depths(snaps, times_s, road_closed_depth_m)
        arrival_h = np.asarray(data["arrival"], dtype=float)
        return ModelRun(
            scenario=path.stem,
            closure_s=closure_s,
            arrival_s=np.where(np.isfinite(arrival_h), arrival_h * HOUR_S, np.nan),
            max_depth_m=np.asarray(data["hmax"], dtype=float),
            permanent_water=optional_layer("water0", bool),
            dist_from_dam_m=(
                np.asarray(data["dist_km"], dtype=float) * 1000.0 if "dist_km" in present else None
            ),
            active=optional_layer("active", bool),
            elevation_m=optional_layer("z", float),
        )


def load_ensemble(
    directory: Path | str,
    road_closed_depth_m: float,
    pattern: str = "sim_b*_n*.npz",
) -> dict[str, ModelRun]:
    """Every scenario in a folder, keyed by file name. Sorted, so a plan is reproducible."""
    paths = sorted(Path(directory).glob(pattern))
    if not paths:
        raise FileNotFoundError(f"no scenario files matching {pattern} in {directory}")
    runs = {}
    for path in paths:
        run = load_run(path, road_closed_depth_m)
        if runs:
            first = next(iter(runs.values()))
            if run.closure_s.shape != first.closure_s.shape:
                raise ValueError(
                    f"{path.name} has shape {run.closure_s.shape}, "
                    f"the others have {first.closure_s.shape}: they are not one grid"
                )
        runs[run.scenario] = run
    return runs


def artefact_limits_mask(
    run: ModelRun,
    exclude_within_m: float | None,
    exclude_beyond_m: float | None,
) -> np.ndarray | None:
    """Cells outside the band where the model is trusted, measured along the river.

    The model's own `dist_km` is distance along the river from the dam, which is the right
    measure here and better than a straight line, so this does not use `masks.artefact_mask`.
    """
    if run.dist_from_dam_m is None:
        if exclude_within_m is None and exclude_beyond_m is None:
            return None
        raise ValueError(
            f"{run.scenario} carries no distance from the dam, so the artefact limits "
            "cannot be applied. Drop them or use a run that has dist_km."
        )
    mask = np.zeros(run.dist_from_dam_m.shape, dtype=bool)
    if exclude_within_m is not None:
        mask |= run.dist_from_dam_m < float(exclude_within_m)
    if exclude_beyond_m is not None:
        mask |= run.dist_from_dam_m > float(exclude_beyond_m)
    return mask
