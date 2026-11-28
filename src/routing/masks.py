"""Cells that must not close a road.

Two different reasons, both named in the earlier Kakhovka run and both assumptions that have
to be stated wherever the numbers are shown:

- permanent water. On a 100 m grid a bridge or an embankment is invisible, so the river bed
  itself would otherwise close every road that crosses it, from the first time step.
- known artefacts of the hydraulic model. For Kakhovka the run excluded cells closer than
  5 km to the dam and further than 90 km from it, where the model is not trusted
  (docs/simulation.md). Those distances belong to the dam and the model, not to this module,
  so there is no default for them here.
"""

from __future__ import annotations

import numpy as np

from .closure import Grid


def distance_to_point(grid: Grid, x: float, y: float) -> np.ndarray:
    """Straight line distance in metres from every cell centre to a point."""
    cols = grid.x0 + np.arange(grid.n_cols) * grid.res_m
    rows = grid.y0 - np.arange(grid.n_rows) * grid.res_m
    return np.hypot(cols[None, :] - float(x), rows[:, None] - float(y))


def artefact_mask(
    grid: Grid,
    dam_x: float,
    dam_y: float,
    exclude_within_m: float | None = None,
    exclude_beyond_m: float | None = None,
) -> np.ndarray:
    """Cells where the hydraulic model is known not to be trustworthy.

    Both distances are optional and have no default. Passing neither returns an empty mask,
    which says "the model is trusted everywhere" and is a claim someone has to make.
    """
    mask = np.zeros((grid.n_rows, grid.n_cols), dtype=bool)
    if exclude_within_m is None and exclude_beyond_m is None:
        return mask
    dist = distance_to_point(grid, dam_x, dam_y)
    if exclude_within_m is not None:
        mask |= dist < float(exclude_within_m)
    if exclude_beyond_m is not None:
        mask |= dist > float(exclude_beyond_m)
    return mask


def permanent_water_mask(
    depth_at_start: np.ndarray | None = None,
    reservoir_mask: np.ndarray | None = None,
    wet_depth_m: float = 0.0,
) -> np.ndarray:
    """Water that was there before the breach: the river bed and the reservoir.

    `depth_at_start` is the first depth snapshot of a run, `reservoir_mask` the layer of the
    domain. At least one is required, because guessing where the river is would silently
    change which roads close.
    """
    if depth_at_start is None and reservoir_mask is None:
        raise ValueError("permanent water needs the first depth snapshot or the reservoir mask")
    parts = []
    if depth_at_start is not None:
        parts.append(np.asarray(depth_at_start, dtype=float) > float(wet_depth_m))
    if reservoir_mask is not None:
        parts.append(np.asarray(reservoir_mask, dtype=bool))
    out = parts[0]
    for part in parts[1:]:
        if part.shape != out.shape:
            raise ValueError("the layers of permanent water have different shapes")
        out = out | part
    return out


def ignore_mask(*masks: np.ndarray | None) -> np.ndarray | None:
    """Combine the reasons to ignore a cell. Returns None if there are none."""
    given = [np.asarray(m, dtype=bool) for m in masks if m is not None]
    if not given:
        return None
    out = given[0]
    for m in given[1:]:
        if m.shape != out.shape:
            raise ValueError("ignore masks have different shapes")
        out = out | m
    return out
