"""Offline package for phones, data/plans/{dam_id}/plan.json (section 6).

Contains only what a resident needs: zones and the per-node deadline and route. No depth rasters
and no road closure tables (invariant INV-4).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd


def published_version(path: Path) -> int:
    path = Path(path)
    if not path.exists():
        return 0
    return int(json.loads(path.read_text()).get("version", 0))


def build_package(dam_id: str, plan_dir: Path, version: int, created_at: str,
                  based_on: dict, synthetic: bool) -> dict:
    plan_dir = Path(plan_dir)
    nodes = json.loads(pd.read_parquet(plan_dir / "nodes.parquet").to_json(orient="records"))
    zones = json.loads((plan_dir / "zones.geojson").read_text())
    return {
        "version": version,
        "created_at": created_at,
        "dam_id": dam_id,
        "synthetic": synthetic,
        "based_on": based_on,
        "zones": zones,
        "nodes": nodes,
    }


def write_atomic(path: Path, data: dict) -> None:
    """Phones and the API never see a half-written package."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.replace(tmp, path)
