"""Alert zones (M-05, rule 7).

Class A: nodes that still have a route to the safe zone.
Class B: nodes that water floods and that no longer have a route out. Split in two, because
    the two halves need opposite instructions:
    B1 can still reach high ground, so the instruction is where to go and by when;
    B2 cannot, so the only honest instruction is to go up inside the building.
Class C: nodes next to the flooding that stay dry themselves.

A node that is both flooded and has a route is class A, because the instruction for it is
"leave by HH:MM". The reading of the draft rule is written down here so the alert texts in
M-06 can rely on it. Plain "B" is still produced when a plan is built without refuges, that
is when nobody worked out whether high ground is in reach.
"""

from __future__ import annotations

import numpy as np

CLASS_A = "A"
CLASS_B = "B"  # only when the plan carries no refuge information
CLASS_B_HIGH = "B1"
CLASS_B_TRAPPED = "B2"
CLASS_C = "C"
NO_ZONE = ""
ORDER = (CLASS_A, CLASS_B, CLASS_B_HIGH, CLASS_B_TRAPPED, CLASS_C)

#: Instruction code per class. The texts themselves belong to M-06 and need approval (G4).
INSTRUCTION_CODE = {
    CLASS_A: "leave_by",
    CLASS_B: "shelter_high_ground",
    CLASS_B_HIGH: "go_to_high_ground",
    CLASS_B_TRAPPED: "shelter_upstairs",
    CLASS_C: "stay_informed",
}


def assign_zones(
    flooded: np.ndarray,
    has_route: np.ndarray,
    near_flood: np.ndarray,
    has_refuge: np.ndarray | None = None,
) -> np.ndarray:
    """Zone class per node. Dry nodes away from the flooding get no zone.

    `has_refuge` splits class B. Without it the class stays plain B, which says only that the
    way out is gone and nothing about what to do instead.
    """
    flooded = np.asarray(flooded, dtype=bool)
    has_route = np.asarray(has_route, dtype=bool)
    near_flood = np.asarray(near_flood, dtype=bool)
    if not (flooded.shape == has_route.shape == near_flood.shape):
        raise ValueError("flooded, has_route and near_flood must have the same shape")

    out = np.full(flooded.shape, NO_ZONE, dtype=object)
    out[near_flood & ~flooded] = CLASS_C
    out[flooded & has_route] = CLASS_A
    cut_off = flooded & ~has_route
    if has_refuge is None:
        out[cut_off] = CLASS_B
    else:
        refuge = np.asarray(has_refuge, dtype=bool)
        if refuge.shape != flooded.shape:
            raise ValueError("has_refuge must have one value per node")
        out[cut_off & refuge] = CLASS_B_HIGH
        out[cut_off & ~refuge] = CLASS_B_TRAPPED
    return out


def zone_polygons(
    zone_class: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
    cell_m: float,
):
    """One polygon per zone class: the union of model grid cells that contain its nodes.

    Returns a list of (zone_id, zone_class, polygon). Needs shapely.
    """
    from shapely.geometry import box
    from shapely.ops import unary_union

    zone_class = np.asarray(zone_class, dtype=object)
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    half = float(cell_m) / 2.0
    out = []
    for cls in ORDER:
        sel = zone_class == cls
        if not sel.any():
            continue
        cx = np.rint(x[sel] / cell_m) * cell_m
        cy = np.rint(y[sel] / cell_m) * cell_m
        cells = {(float(a), float(b)) for a, b in zip(cx, cy)}
        poly = unary_union([box(a - half, b - half, a + half, b + half) for a, b in cells])
        out.append((f"zone_{cls}", cls, poly))
    return out
