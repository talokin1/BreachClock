"""The safe zone and the state of every node (M-05, rule 2).

Rule 2: the safe zone consists of nodes that water does not reach in any scenario. Two
additions carried over from the earlier Kakhovka run, both parameters in configs/params.yaml:

- the zone starts `safe_buffer_m` away from the flood envelope, not right at its edge;
- only ground connected to the edge of the model domain counts, so an island that the water
  surrounds is not mistaken for safety.
"""

from __future__ import annotations

import numpy as np

from .closure import Grid


def flood_envelope(max_depths: list[np.ndarray], wet_depth_m: float) -> np.ndarray:
    """Cells that get wet in at least one scenario of the ensemble."""
    if not max_depths:
        raise ValueError("the ensemble must contain at least one scenario")
    if wet_depth_m is None:
        raise ValueError("the envelope depth is a required parameter")
    env = np.zeros_like(np.asarray(max_depths[0], dtype=float), dtype=bool)
    for depth in max_depths:
        env |= np.asarray(depth, dtype=float) > float(wet_depth_m)
    return env


def grow(mask: np.ndarray, steps: int) -> np.ndarray:
    """Grow a mask by `steps` cells. Stands in for a distance buffer on a regular grid."""
    out = np.asarray(mask, dtype=bool).copy()
    for _ in range(int(steps)):
        grown = out.copy()
        grown[1:, :] |= out[:-1, :]
        grown[:-1, :] |= out[1:, :]
        grown[:, 1:] |= out[:, :-1]
        grown[:, :-1] |= out[:, 1:]
        out = grown
    return out


def connected_to_edge(mask: np.ndarray) -> np.ndarray:
    """Cells of `mask` reachable from the edge of the domain through `mask` itself.

    Used for the mainland rule: dry ground that only touches the domain through water is an
    island, and an island is not a safe zone.
    """
    mask = np.asarray(mask, dtype=bool)
    reached = np.zeros_like(mask)
    reached[0, :] |= mask[0, :]
    reached[-1, :] |= mask[-1, :]
    reached[:, 0] |= mask[:, 0]
    reached[:, -1] |= mask[:, -1]
    while True:
        grown = grow(reached, 1) & mask
        if np.array_equal(grown, reached):
            return reached
        reached = grown


def mainland_dry(envelope: np.ndarray) -> np.ndarray:
    """Dry ground that is connected to the outside, which is what getting out means.

    A dry patch surrounded by the flood is not an exit, however dry it is: whoever reaches it
    is still cut off. Those patches are the islands, and they are where high ground is worth
    computing.
    """
    dry = ~np.asarray(envelope, dtype=bool)
    return connected_to_edge(dry)


def safe_cells(
    envelope: np.ndarray,
    res_m: float,
    buffer_m: float,
    mainland_only: bool = True,
) -> np.ndarray:
    """Cells that count as the safe zone."""
    if buffer_m is None:
        raise ValueError("safe_buffer_m is a required parameter")
    dry = ~np.asarray(envelope, dtype=bool)
    far_enough = dry & ~grow(np.asarray(envelope, dtype=bool), int(round(float(buffer_m) / float(res_m))))
    if mainland_only:
        far_enough &= connected_to_edge(dry)
    return far_enough


def node_state(
    grid: Grid,
    x: np.ndarray,
    y: np.ndarray,
    envelope: np.ndarray,
    safe: np.ndarray,
    zone_c_buffer_m: float,
    res_m: float | None = None,
    outside_domain_is_safe: bool = True,
) -> dict[str, np.ndarray]:
    """Flags per node: `safe`, `flooded` and `near_flood` (the neighbourhood for zone C)."""
    if zone_c_buffer_m is None:
        raise ValueError("zone_c_buffer_m is a required parameter")
    res = float(res_m if res_m is not None else grid.res_m)
    near = grow(np.asarray(envelope, dtype=bool), int(round(float(zone_c_buffer_m) / res)))

    row, col = grid.to_rowcol(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    inside = grid.inside(row, col)
    n = len(np.asarray(x))
    out = {
        "safe": np.zeros(n, dtype=bool),
        "flooded": np.zeros(n, dtype=bool),
        "near_flood": np.zeros(n, dtype=bool),
        "inside_domain": inside,
    }
    r, c = row[inside], col[inside]
    out["safe"][inside] = np.asarray(safe, dtype=bool)[r, c]
    out["flooded"][inside] = np.asarray(envelope, dtype=bool)[r, c]
    out["near_flood"][inside] = near[r, c]
    if outside_domain_is_safe:
        # A node outside the modelled domain is beyond the reach of this breach.
        out["safe"][~inside] = True
    return out
