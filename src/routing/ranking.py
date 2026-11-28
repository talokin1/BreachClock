"""Ranking of settlements by the number of people with little time (M-05, AC-05.6, F-09)."""

from __future__ import annotations

import numpy as np


def people_before_threshold(
    population: np.ndarray,
    arrival_time_s: np.ndarray,
    threshold_s: float,
) -> float:
    """Sum of GHS-POP over cells where water arrives before the threshold.

    Cells where water never arrives carry a missing arrival time and are not counted.
    """
    if threshold_s is None:
        raise ValueError("the ranking time threshold is a required parameter")
    pop = np.asarray(population, dtype=float)
    arrival = np.asarray(arrival_time_s, dtype=float)
    if pop.shape != arrival.shape:
        raise ValueError("population and arrival_time_s must have the same shape")
    sel = np.isfinite(arrival) & (arrival < float(threshold_s))
    return float(np.nansum(np.where(sel, pop, 0.0)))


def rank_settlements(
    population: np.ndarray,
    arrival_time_s: np.ndarray,
    settlement_labels: np.ndarray,
    names: dict[int, str],
    threshold_s: float,
) -> list[dict]:
    """People below the time threshold per settlement, largest first."""
    labels = np.asarray(settlement_labels)
    rows = []
    for label, name in names.items():
        mask = labels == label
        if not mask.any():
            continue
        rows.append(
            {
                "settlement": name,
                "people_before_threshold": people_before_threshold(
                    np.where(mask, population, 0.0), arrival_time_s, threshold_s
                ),
                "population_total": float(np.nansum(np.where(mask, population, 0.0))),
            }
        )
    rows.sort(key=lambda r: r["people_before_threshold"], reverse=True)
    for i, r in enumerate(rows, start=1):
        r["rank"] = i
    return rows


def labels_from_centres(
    grid,
    centres: list[tuple[str, float, float]],
    radius_m: float,
) -> tuple[np.ndarray, dict[int, str]]:
    """Label cells by settlement: everything within `radius_m` of a centre point.

    This is the same rule as the earlier Kakhovka run, which took road nodes within 2 km of
    a town centre. Where two settlements overlap, the nearer centre wins.
    """
    if radius_m is None:
        raise ValueError("the settlement radius is a required parameter")
    rows = (np.arange(grid.n_rows)[:, None] * grid.res_m) * -1.0 + grid.y0
    cols = np.arange(grid.n_cols)[None, :] * grid.res_m + grid.x0
    labels = np.zeros((grid.n_rows, grid.n_cols), dtype=int)
    best = np.full((grid.n_rows, grid.n_cols), np.inf)
    names: dict[int, str] = {}
    for i, (name, cx, cy) in enumerate(centres, start=1):
        names[i] = name
        dist = np.hypot(cols - float(cx), rows - float(cy))
        take = (dist <= float(radius_m)) & (dist < best)
        labels[take] = i
        best[take] = dist[take]
    return labels, names


def deadline_grid(
    grid,
    x: np.ndarray,
    y: np.ndarray,
    deadline_s: np.ndarray,
    max_distance_m: float,
) -> np.ndarray:
    """Spread node deadlines onto the grid: every cell takes the deadline of the nearest
    road node within `max_distance_m`.

    People live next to roads, so this is how a population raster gets a departure deadline.
    The spreading is done by growing the assigned cells one ring at a time, so the distance
    is measured on the grid and not as a straight line. Cells with no node in reach stay
    missing, and so do nodes whose deadline is infinite.
    """
    out = np.full((grid.n_rows, grid.n_cols), np.nan)
    row, col = grid.to_rowcol(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    inside = grid.inside(row, col)
    deadline = np.asarray(deadline_s, dtype=float)
    for r, c, value in zip(row[inside], col[inside], deadline[inside]):
        if not np.isfinite(value):
            continue
        current = out[r, c]
        out[r, c] = value if np.isnan(current) else min(current, value)

    steps = int(round(float(max_distance_m) / float(grid.res_m)))
    for _ in range(steps):
        filled = ~np.isnan(out)
        if filled.all():
            break
        candidate = np.full_like(out, np.nan)
        for shift in (1, -1):
            rolled = np.roll(out, shift, axis=0)
            rolled[0 if shift == 1 else -1, :] = np.nan
            candidate = np.fmin(candidate, rolled)
            rolled = np.roll(out, shift, axis=1)
            rolled[:, 0 if shift == 1 else -1] = np.nan
            candidate = np.fmin(candidate, rolled)
        out = np.where(filled, out, candidate)
    return out


def people_before_deadline(
    population: np.ndarray,
    deadline_grid_s: np.ndarray,
    threshold_s: float,
) -> float:
    """People whose departure deadline is earlier than the threshold.

    This is the number the product promises: how many people have less than an hour to
    leave. It is not the same as the number of people the water reaches within an hour,
    which `people_before_threshold` computes, and the difference is the whole point of the
    product: the road out closes before the water arrives at the door.
    """
    if threshold_s is None:
        raise ValueError("the ranking time threshold is a required parameter")
    pop = np.asarray(population, dtype=float)
    deadline = np.asarray(deadline_grid_s, dtype=float)
    if pop.shape != deadline.shape:
        raise ValueError("population and deadline_grid_s must have the same shape")
    sel = np.isfinite(deadline) & (deadline < float(threshold_s))
    return float(np.nansum(np.where(sel, pop, 0.0)))


def rank_settlements_full(
    population: np.ndarray,
    arrival_time_s: np.ndarray,
    deadline_grid_s: np.ndarray,
    settlement_labels: np.ndarray,
    names: dict[int, str],
    threshold_s: float,
) -> list[dict]:
    """Ranking with both numbers side by side: people the water reaches before the
    threshold (AC-05.6) and people whose way out closes before it (F-09)."""
    labels = np.asarray(settlement_labels)
    rows = []
    for label, name in names.items():
        mask = labels == label
        if not mask.any():
            continue
        pop_here = np.where(mask, population, 0.0)
        rows.append(
            {
                "settlement": name,
                "population_total": float(np.nansum(pop_here)),
                "people_water_before_threshold": people_before_threshold(
                    pop_here, arrival_time_s, threshold_s
                ),
                "people_deadline_before_threshold": people_before_deadline(
                    pop_here, deadline_grid_s, threshold_s
                ),
            }
        )
    rows.sort(key=lambda r: r["people_deadline_before_threshold"], reverse=True)
    for i, r in enumerate(rows, start=1):
        r["rank"] = i
    return rows
