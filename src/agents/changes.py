"""Change assessment: does a new scene show a significant change of the reservoir extent?

The baseline is the reservoir area on the scene that the current plan is based on, so slow drift
adds up instead of being compared only with the previous scene.

A change counts only when `confirm_scenes` usable scenes in a row of one sensor (one radar track)
show it in the same direction. Single bad scenes, such as haze that shifts the whole water index,
then do not trigger a recomputation: over a year of Salto scenes this removed every false Sentinel-2
trigger at the cost of one revisit of delay.
"""
from __future__ import annotations

from .scenes import Scene
from .water import Extent

RERUN_ON_RESERVOIR_CHANGE = ["scenarios", "hydro", "routing"]


def assess_change(scene: Scene, extent: Extent, baseline: dict | None,
                  threshold_rel: float | None, min_valid_fraction: float | None,
                  confirm_scenes: int | None = 1, pending: list[dict] | None = None) -> dict:
    """Decision for one scene. Pure function, the pipeline writes the result to
    data/plans/{dam_id}/changes/{scene_id}.json.

    `pending` holds the earlier scenes of this baseline key that were above the threshold and are
    still waiting for confirmation, oldest first."""
    out = {
        "scene_id": scene.scene_id,
        "sensor": scene.sensor,
        "orbit_state": scene.orbit_state,
        "acquired_at": scene.acquired_at,
        "baseline_key": scene.baseline_key,
        "reservoir": {
            "area_km2": extent.area_km2,
            "valid_fraction": extent.valid_fraction,
            "water_threshold": extent.threshold,
            "baseline_area_km2": baseline["area_km2"] if baseline else None,
            "baseline_scene_id": baseline["scene_id"] if baseline else None,
            "change_rel": None,
        },
        "significant": False,
        "rerun": [],
        "confirmation": None,
    }
    missing = [name for name, v in (("water_mask.min_valid_fraction", min_valid_fraction),
                                    ("trigger.reservoir_area_change_rel", threshold_rel),
                                    ("trigger.confirm_scenes", confirm_scenes)) if v is None]

    if extent.area_km2 is None:
        return _decide(out, "unusable", extent.reason)
    if min_valid_fraction is not None and not extent.usable:
        return _decide(out, "unusable", extent.reason)

    if baseline is not None:
        a0, a = float(baseline["area_km2"]), float(extent.area_km2)
        out["reservoir"]["change_rel"] = (a - a0) / a0 if a0 > 0 else (0.0 if a == 0 else float("inf"))

    if missing:
        return _decide(out, "parameter_not_set",
                       f"measured, but no decision is possible: {', '.join(missing)} not set in configs/params.yaml")
    if baseline is None:
        return _decide(out, "baseline",
                       f"first usable {scene.baseline_key} scene since the current plan, its reservoir "
                       f"area {extent.area_km2:.2f} km² becomes the baseline")

    change = out["reservoir"]["change_rel"]
    words = (f"reservoir water area {extent.area_km2:.2f} km² against {baseline['area_km2']:.2f} km² "
             f"on baseline scene {baseline['scene_id']} ({change:+.1%})")
    if abs(change) >= threshold_rel:
        earlier = [p for p in (pending or []) if (p["change_rel"] > 0) == (change > 0)]
        if len(earlier) != len(pending or []):
            earlier = []          # the direction flipped, the sequence starts again
        seen = earlier + [{"scene_id": scene.scene_id, "change_rel": change}]
        out["confirmation"] = {"needed": int(confirm_scenes), "seen": len(seen), "scenes": seen}
        if len(seen) < int(confirm_scenes):
            left = int(confirm_scenes) - len(seen)
            return _decide(out, "unconfirmed",
                           f"{words}, at or above the {threshold_rel:.1%} threshold, waits for {left} more "
                           f"usable {scene.baseline_key} scene(s) to confirm")
        out["significant"] = True
        out["rerun"] = list(RERUN_ON_RESERVOIR_CHANGE)
        confirmed = "" if len(seen) == 1 else f", confirmed by {len(seen)} scenes in a row"
        return _decide(out, "recompute", f"{words}, at or above the {threshold_rel:.1%} threshold{confirmed}")
    return _decide(out, "no_change", f"{words}, below the {threshold_rel:.1%} threshold")


def _decide(out: dict, decision: str, reason: str) -> dict:
    out["decision"] = decision
    out["reason"] = reason
    return out
