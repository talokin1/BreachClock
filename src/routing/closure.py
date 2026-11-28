"""Road closure times from the depth output of the hydraulic core (M-05, rule 1).

Rule 1: a road closes at the first moment when the depth in any of its cells exceeds the
threshold in configs/params.yaml. Depth snapshots come from M-02 as depth_t{minutes}.tif.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Grid:
    """A regular grid in the local UTM zone of the dam.

    `x0`, `y0` are the centre of cell (row 0, column 0), `res_m` the cell size.
    """

    x0: float
    y0: float
    res_m: float
    n_rows: int
    n_cols: int

    def to_rowcol(self, x, y) -> tuple[np.ndarray, np.ndarray]:
        col = np.rint((np.asarray(x, dtype=float) - self.x0) / self.res_m).astype(int)
        row = np.rint((self.y0 - np.asarray(y, dtype=float)) / self.res_m).astype(int)
        return row, col

    def inside(self, row, col) -> np.ndarray:
        row = np.asarray(row)
        col = np.asarray(col)
        return (row >= 0) & (row < self.n_rows) & (col >= 0) & (col < self.n_cols)


def refine(grid: Grid, factor: int) -> Grid:
    """The same extent at a finer step. A 100 m grid cannot hold an 80 m wide river."""
    step = grid.res_m / float(factor)
    return Grid(
        x0=grid.x0 - grid.res_m / 2.0 + step / 2.0,
        y0=grid.y0 + grid.res_m / 2.0 - step / 2.0,
        res_m=step,
        n_rows=grid.n_rows * factor,
        n_cols=grid.n_cols * factor,
    )


def closure_grid_from_depths(
    depth_stack: np.ndarray,
    times_s: np.ndarray,
    threshold_m: float,
    interpolate: bool = True,
) -> np.ndarray:
    """First time per cell at which depth exceeds `threshold_m`. NaN where it never does.

    `depth_stack` has shape (n_times, n_rows, n_cols) and `times_s` must be increasing.
    With `interpolate` the crossing is placed linearly between the two snapshots that
    bracket it, because snapshots are far apart compared with how fast a road closes.
    """
    depth = np.asarray(depth_stack, dtype=float)
    times = np.asarray(times_s, dtype=float)
    if depth.ndim != 3:
        raise ValueError(f"depth_stack must be (n_times, n_rows, n_cols), got {depth.shape}")
    if times.shape != (depth.shape[0],):
        raise ValueError("times_s must have one value per depth snapshot")
    if np.any(np.diff(times) <= 0):
        raise ValueError("times_s must be strictly increasing")
    if threshold_m is None:
        raise ValueError("the closure depth threshold is a required parameter")

    over = depth > float(threshold_m)
    ever = over.any(axis=0)
    first = np.argmax(over, axis=0)
    out = np.where(ever, times[first], np.nan)

    if interpolate:
        has_previous = ever & (first > 0)
        idx = np.nonzero(has_previous)
        k = first[idx]
        d_now = depth[k, idx[0], idx[1]]
        d_prev = depth[k - 1, idx[0], idx[1]]
        t_now = times[k]
        t_prev = times[k - 1]
        span = d_now - d_prev
        frac = np.where(span > 0, (float(threshold_m) - d_prev) / np.where(span > 0, span, 1.0), 0.0)
        out[idx] = t_prev + np.clip(frac, 0.0, 1.0) * (t_now - t_prev)
    return out


def sample_points(geometry: np.ndarray, step_m: float) -> np.ndarray:
    """Points along a polyline every `step_m`, including both end points."""
    xy = np.asarray(geometry, dtype=float)
    if xy.ndim != 2 or xy.shape[1] != 2 or len(xy) < 2:
        raise ValueError("geometry must be a polyline of at least two (x, y) points")
    seg = np.linalg.norm(np.diff(xy, axis=0), axis=1)
    total = float(seg.sum())
    if total == 0.0:
        return xy[:1]
    n = max(int(np.ceil(total / float(step_m))), 1)
    along = np.linspace(0.0, total, n + 1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    x = np.interp(along, cum, xy[:, 0])
    y = np.interp(along, cum, xy[:, 1])
    return np.column_stack([x, y])


def _straight_segments(geometries: list[np.ndarray]) -> np.ndarray | None:
    """Stack geometries as (E, 2, 2) if every edge is a single straight segment, else None."""
    out = np.empty((len(geometries), 2, 2))
    for k, geom in enumerate(geometries):
        xy = np.asarray(geom, dtype=float)
        if xy.shape != (2, 2):
            return None
        out[k] = xy
    return out


def _sample_all_segments(segments: np.ndarray, step_m: float):
    """Sample every straight segment at once. Returns the edge index and (x, y) per sample."""
    p0 = segments[:, 0, :]
    p1 = segments[:, 1, :]
    length = np.linalg.norm(p1 - p0, axis=1)
    n = np.maximum(np.ceil(length / float(step_m)).astype(int), 1)
    counts = n + 1  # both end points included
    total = int(counts.sum())

    edge = np.repeat(np.arange(len(segments)), counts)
    starts = np.repeat(np.cumsum(counts) - counts, counts)
    position = np.arange(total) - starts
    frac = np.where(length[edge] > 0, position / np.repeat(n, counts), 0.0)

    x = p0[edge, 0] + frac * (p1[edge, 0] - p0[edge, 0])
    y = p0[edge, 1] + frac * (p1[edge, 1] - p0[edge, 1])
    return edge, x, y


def edge_closure_times(
    grid: Grid,
    closure_grid: np.ndarray,
    geometries: list[np.ndarray],
    sample_step_m: float,
    ignore_mask: np.ndarray | None = None,
    bridge: np.ndarray | None = None,
) -> np.ndarray:
    """Closure time per edge: the earliest closure of the cells the edge runs over.

    `ignore_mask` marks cells that must not close a road: permanent water and known model
    artefacts, because bridges and embankments are invisible on a 100 m grid.
    `bridge` marks edges tagged as a bridge, assumed to stay above the water. Both
    assumptions have to be stated wherever the numbers are shown.

    Edges that are single straight segments, which is what a road graph normally holds, are
    sampled and looked up in one vectorised pass. Polylines fall back to a loop.
    """
    closure = np.asarray(closure_grid, dtype=float)
    if closure.shape != (grid.n_rows, grid.n_cols):
        raise ValueError("closure_grid does not match the grid shape")

    segments = _straight_segments(geometries)
    if segments is None:
        return _edge_closure_times_loop(
            grid, closure, geometries, sample_step_m, ignore_mask, bridge
        )

    edge, x, y = _sample_all_segments(segments, sample_step_m)
    row, col = grid.to_rowcol(x, y)
    keep = grid.inside(row, col)
    if ignore_mask is not None:
        ignore = np.asarray(ignore_mask, dtype=bool)
        usable = np.zeros(len(row), dtype=bool)
        usable[keep] = ~ignore[row[keep], col[keep]]
        keep = keep & usable

    out = np.full(len(geometries), np.nan)
    if keep.any():
        np.fmin.at(out, edge[keep], closure[row[keep], col[keep]])
    if bridge is not None:
        out[np.asarray(bridge, dtype=bool)] = np.nan
    return out


def _edge_closure_times_loop(
    grid: Grid,
    closure: np.ndarray,
    geometries: list[np.ndarray],
    sample_step_m: float,
    ignore_mask: np.ndarray | None,
    bridge: np.ndarray | None,
) -> np.ndarray:
    out = np.full(len(geometries), np.nan)
    for k, geom in enumerate(geometries):
        if bridge is not None and bool(bridge[k]):
            continue
        pts = sample_points(geom, sample_step_m)
        row, col = grid.to_rowcol(pts[:, 0], pts[:, 1])
        keep = grid.inside(row, col)
        if not keep.any():
            continue
        row, col = row[keep], col[keep]
        if ignore_mask is not None:
            usable = ~np.asarray(ignore_mask, dtype=bool)[row, col]
            row, col = row[usable], col[usable]
            if len(row) == 0:
                continue
        values = closure[row, col]
        if np.all(np.isnan(values)):
            continue
        out[k] = float(np.nanmin(values))
    return out
