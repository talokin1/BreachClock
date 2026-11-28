"""Reservoir area on every scene of a period, without triggering anything.

This is the evidence for choosing the trigger threshold and the minimum cloud-free share: over a
period with no real change, the scatter of the measured area is the noise a threshold must sit above.
The pipeline state, plans and runs are not touched.
"""
from __future__ import annotations

import csv
import statistics
from pathlib import Path
from typing import Callable

import numpy as np

from .scenes import Scene, search_scenes, split_passes
from .water import reservoir_extent, reservoir_zone

FIELDS = ["acquired_at", "scene_id", "sensor", "baseline_key", "valid_fraction", "area_km2",
          "water_threshold", "error"]


def measure(bbox, sensors, start: str, end: str, fetch: Callable, search: Callable = search_scenes,
            save_dir: Path | None = None, outline: dict | None = None, buffer_m: float = 0.0,
            shore_m: float = 0.0) -> list[dict]:
    """One row per satellite pass. With an outline, water and clouds are measured inside the reservoir
    zone as the pipeline does, otherwise over the whole box. With save_dir, each scene's water index
    is also kept as {scene_id}.npz, so the survey can be analysed again without reading the imagery twice."""
    scenes: list[Scene] = []
    for sensor in sensors:
        scenes += search(bbox, sensor, start, end)
    kept, _ = split_passes(scenes)
    rows = []
    for s in kept:
        row = {"acquired_at": s.acquired_at, "scene_id": s.scene_id, "sensor": s.sensor,
               "baseline_key": s.baseline_key, "valid_fraction": None, "area_km2": None,
               "water_threshold": None, "error": None}
        try:
            index = fetch(s, bbox)
            if save_dir is not None:
                save_index(index, s, bbox, Path(save_dir))
            zone = reservoir_zone(index, outline, buffer_m, shore_m) if outline is not None else None
            ext = reservoir_extent(index, min_valid_fraction=0.0, zone=zone)
            row.update(valid_fraction=round(ext.valid_fraction, 4),
                       area_km2=None if ext.area_km2 is None else round(ext.area_km2, 4),
                       water_threshold=None if ext.threshold is None else round(ext.threshold, 4))
        except Exception as e:  # one unreadable scene must not stop the survey
            row["error"] = f"{type(e).__name__}: {e}"
        rows.append(row)
    return rows


def save_index(index, scene: Scene, bbox, save_dir: Path) -> Path:
    save_dir.mkdir(parents=True, exist_ok=True)
    path = save_dir / f"{scene.scene_id}.npz"
    np.savez_compressed(path, values=index.values.astype(np.float16), valid=index.valid,
                        pixel_area_m2=index.pixel_area_m2, sensor=scene.sensor,
                        acquired_at=scene.acquired_at, baseline_key=scene.baseline_key,
                        bbox=np.asarray(bbox, dtype=float), synthetic=index.synthetic)
    return path


def summarise(rows: list[dict], min_valid_fraction: float = 0.0) -> dict[str, dict]:
    """Per sensor (and radar orbit direction): spread of the area and of the change between
    consecutive usable scenes, as relative values."""
    out: dict[str, dict] = {}
    for key in sorted({r["baseline_key"] for r in rows}):
        usable = [r for r in rows if r["baseline_key"] == key and r["area_km2"] is not None
                  and r["valid_fraction"] >= min_valid_fraction]
        areas = [r["area_km2"] for r in usable]
        steps = [abs(b - a) / a for a, b in zip(areas, areas[1:]) if a > 0]
        out[key] = {
            "scenes": sum(r["baseline_key"] == key for r in rows),
            "usable": len(usable),
            "area_km2_median": statistics.median(areas) if areas else None,
            "area_km2_min": min(areas) if areas else None,
            "area_km2_max": max(areas) if areas else None,
            "step_rel_median": statistics.median(steps) if steps else None,
            "step_rel_max": max(steps) if steps else None,
        }
    return out


def write_csv(rows: list[dict], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
