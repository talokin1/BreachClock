"""Dry ground the flood surrounds: the islands, and the point to mark each one with.

The map has to show people where high ground is, and high ground is not a road node: it is a
patch of land that stays out of the water while everything around it goes under. This finds
those patches and picks one point for each.

A patch only counts when it has an interior cell, that is a cell dry together with all four
of its neighbours. On a 100 m grid a single dry cell is as likely to be an artefact of the
grid as a real island, and sending people to it is not something to do on that evidence. The
rule needs no threshold anybody has to invent.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .closure import Grid
from .safe_zone import mainland_dry


@dataclass
class Island:
    """One patch of dry ground surrounded by the flood."""

    cells: int
    area_m2: float
    row: int
    col: int
    x: float
    y: float
    elevation_m: float | None
    interior_cells: int


def _interior(mask: np.ndarray) -> np.ndarray:
    """Cells of the mask whose four neighbours are in it as well."""
    out = mask.copy()
    out[1:, :] &= mask[:-1, :]
    out[:-1, :] &= mask[1:, :]
    out[:, 1:] &= mask[:, :-1]
    out[:, :-1] &= mask[:, 1:]
    return out


def island_mask(envelope: np.ndarray) -> np.ndarray:
    """Dry cells that the flood cuts off from the outside."""
    dry = ~np.asarray(envelope, dtype=bool)
    return dry & ~mainland_dry(envelope)


def find_islands(
    envelope: np.ndarray,
    grid: Grid,
    elevation_m: np.ndarray | None = None,
    require_interior: bool = True,
) -> list[Island]:
    """Every patch of dry ground the water surrounds, with the point to mark it.

    The point is the highest interior cell of the patch, or its most central cell when there
    is no terrain to compare. Ordered by area, largest first, so a map can draw the ones that
    matter even if it draws only a few.
    """
    island = island_mask(envelope)
    interior = _interior(island)
    rows, cols = island.shape
    seen = np.zeros(island.shape, dtype=bool)
    elevation = None if elevation_m is None else np.asarray(elevation_m, dtype=float)

    out: list[Island] = []
    for start_row in range(rows):
        for start_col in range(cols):
            if not island[start_row, start_col] or seen[start_row, start_col]:
                continue
            stack = [(start_row, start_col)]
            seen[start_row, start_col] = True
            cells: list[tuple[int, int]] = []
            while stack:
                r, c = stack.pop()
                cells.append((r, c))
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    rr, cc = r + dr, c + dc
                    if 0 <= rr < rows and 0 <= cc < cols and island[rr, cc] and not seen[rr, cc]:
                        seen[rr, cc] = True
                        stack.append((rr, cc))

            inside = [(r, c) for r, c in cells if interior[r, c]]
            if require_interior and not inside:
                continue
            candidates = inside or cells
            if elevation is not None:
                best = max(candidates, key=lambda rc: (elevation[rc], -rc[0], -rc[1]))
            else:
                mean_row = sum(r for r, _ in candidates) / len(candidates)
                mean_col = sum(c for _, c in candidates) / len(candidates)
                best = min(candidates, key=lambda rc: (rc[0] - mean_row) ** 2 + (rc[1] - mean_col) ** 2)

            out.append(
                Island(
                    cells=len(cells),
                    area_m2=len(cells) * grid.res_m * grid.res_m,
                    row=best[0],
                    col=best[1],
                    x=grid.x0 + best[1] * grid.res_m,
                    y=grid.y0 - best[0] * grid.res_m,
                    elevation_m=None if elevation is None else float(elevation[best]),
                    interior_cells=len(inside),
                )
            )
    out.sort(key=lambda i: i.area_m2, reverse=True)
    return out


def islands_geojson(islands: list[Island], to_lonlat, synthetic: bool = False) -> dict:
    """The islands as points, ready for a map. `to_lonlat` takes x and y arrays."""
    features = []
    for number, island in enumerate(islands, start=1):
        lon, lat = to_lonlat(np.array([island.x]), np.array([island.y]))
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [round(float(lon[0]), 5), round(float(lat[0]), 5)]},
                "properties": {
                    "island_id": f"island_{number}",
                    "area_ha": round(island.area_m2 / 10_000.0, 1),
                    "cells": island.cells,
                    "elevation_m": None if island.elevation_m is None else round(island.elevation_m, 1),
                    "synthetic": bool(synthetic),
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}
