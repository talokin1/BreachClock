"""Fixtures for the update pipeline tests.

All data here is SYNTHETIC: a 20 x 20 cell domain with a square reservoir, stand-in module tools and a
fake scene reader. The numbers in TEST_PARAMS are test values chosen for these synthetic cases, not
project parameters (those live in configs/params.yaml).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import rasterio
import yaml
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from agents.dams import load_dam  # noqa: E402
from agents.pipeline import Context, Pipeline  # noqa: E402
from agents.scenes import Scene  # noqa: E402
from agents.water import WaterIndex  # noqa: E402

DAM_ID = "testdam"
CELL = 100.0                 # m, synthetic grid step
N = 20                       # cells per side
RES = (slice(0, 5), slice(0, 5))   # reservoir block, 25 cells = 0.25 km²
LEVEL = 520.0                # synthetic reservoir level, m

TEST_PARAMS = {
    "trigger": {"reservoir_area_change_rel": 0.05, "confirm_scenes": 1},
    "water_mask": {"min_valid_fraction": 0.5, "zone_buffer_m": 50, "shore_m": 500,
                   "resolution_m": {"s2": 10, "s1": 10}},
    "qa": {"volume_balance_rel_max": 1e-3, "reservoir_area_rel_max": 0.1, "level_excess_max_m": 0.01},
}


def write_tif(path: Path, array: np.ndarray, nodata=np.nan) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(path, "w", driver="GTiff", height=array.shape[0], width=array.shape[1], count=1,
                       dtype="float32", crs="EPSG:32633", transform=from_origin(300000, 4700000, CELL, CELL),
                       nodata=nodata) as ds:
        ds.write(array.astype("float32"), 1)


def make_domain(data_root: Path, dam_id: str = DAM_ID, broken: bool = False) -> None:
    """Valley sloping away from the reservoir. `broken` puts the reservoir bottom above its level,
    so the reservoir holds zero volume."""
    rows, cols = np.mgrid[0:N, 0:N]
    dem = 515.0 - 1.0 * (rows + cols)           # downstream terrain below the level
    dem[RES] = 530.0 if broken else 500.0
    mask = np.zeros((N, N))
    mask[RES] = 1
    d = data_root / "domains" / dam_id
    write_tif(d / "dem.tif", dem)
    write_tif(d / "reservoir_mask.tif", mask, nodata=None)


# Scene grid of the fake reader: 100 x 100 pixels of 10 m in UTM 33N, near 13.0 E 42.25 N.
GRID_CRS = "EPSG:32633"
GRID_ORIGIN = (330000.0, 4680000.0)       # upper left corner
GRID_PX, GRID_STEP = 100, 10.0
GRID_TRANSFORM = from_origin(*GRID_ORIGIN, GRID_STEP, GRID_STEP)


def utm_polygon(x0, y0, x1, y1) -> dict:
    """A WGS84 GeoJSON polygon from a UTM 33N rectangle."""
    from rasterio.warp import transform_geom
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    return transform_geom(GRID_CRS, "EPSG:4326", {"type": "Polygon", "coordinates": [ring]})


def grid_rect(row0, row1, col0=0, col1=GRID_PX) -> dict:
    """Outline covering grid rows row0..row1-1 and columns col0..col1-1 of the fake reader's grid."""
    x, y = GRID_ORIGIN
    return utm_polygon(x + col0 * GRID_STEP, y - row1 * GRID_STEP, x + col1 * GRID_STEP, y - row0 * GRID_STEP)


def write_dam(configs_dir: Path, dam_id: str = DAM_ID, country: str = "IT", outline: dict | None = None) -> None:
    """The default outline covers the whole fake grid with a margin, so the zone is the whole box."""
    p = configs_dir / "dams" / f"{dam_id}.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    x, y = GRID_ORIGIN
    side = GRID_PX * GRID_STEP
    outline = outline or utm_polygon(x - 200, y - side - 200, x + side + 200, y + 200)
    (p.parent / f"{dam_id}_outline.geojson").write_text(json.dumps(
        {"type": "Feature", "properties": {"synthetic": True}, "geometry": outline}))
    p.write_text(yaml.safe_dump({
        "dam_id": dam_id, "name": "Synthetic test dam", "country": country, "gdw_id": 999,
        "reservoir_bbox": [13.0, 42.2, 13.1, 42.3], "reservoir_area_km2": 0.25, "reservoir_level_m": LEVEL,
        "reservoir_outline": f"{dam_id}_outline.geojson",
    }))


class FakeFetcher:
    """Scene -> synthetic water index. `water[scene_id]` is the water share of the box,
    `cloudy` holds scenes that are mostly clouded."""

    def __init__(self, water: dict[str, float], cloudy: set[str] = frozenset()):
        self.water, self.cloudy = water, cloudy
        self.calls: list[str] = []

    def __call__(self, scene: Scene, bbox) -> WaterIndex:
        self.calls.append(scene.scene_id)
        n = GRID_PX
        land, water = (-8.0, -22.0) if scene.sensor == "s1" else (-0.3, 0.5)   # VV dB or NDWI
        values = np.full((n, n), land, dtype=np.float32)
        k = int(round(self.water[scene.scene_id] * n))
        values[:k, :] = water
        values += np.random.default_rng(0).normal(0, 0.02, values.shape).astype(np.float32)
        valid = np.ones((n, n), bool)
        if scene.scene_id in self.cloudy:
            valid[:80, :] = False
        return WaterIndex(sensor=scene.sensor, values=values, valid=valid, pixel_area_m2=GRID_STEP ** 2,
                          synthetic=True, transform=GRID_TRANSFORM, crs=GRID_CRS)


class StubTools:
    """SYNTHETIC stand-ins for src/scenarios, src/hydro, src/routing and src/geo."""

    def __init__(self, volume_error: float = 0.0, with_budget: bool = True, crash: bool = False):
        self.volume_error, self.with_budget, self.crash = volume_error, with_budget, crash
        self.calls: list[str] = []

    def scenarios(self, dam, observation, data_root, stage):
        self.calls.append("scenarios")
        p = stage / "configs" / "scenarios" / dam.dam_id / "base.yaml"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(yaml.safe_dump({"scenario_id": "base", "synthetic": True, "observation": observation}))
        return ["base"]

    def hydro(self, dam, scenario_id, data_root, stage):
        self.calls.append("hydro")
        if self.crash:
            raise RuntimeError("synthetic crash")
        run = stage / "data" / "runs" / dam.dam_id / scenario_id
        depth = np.full((N, N), np.nan)
        depth[8:, 8:] = 1.5
        arrival = np.where(np.isfinite(depth), 600.0, np.nan)
        write_tif(run / "max_depth.tif", depth)
        write_tif(run / "arrival_time.tif", arrival)
        meta = {"config_hash": "synthetic", "code_commit": None, "synthetic": True,
                "started_at": "2026-11-28T00:00:00Z", "runtime_s": 0.1, "reservoir_level_m": LEVEL}
        if self.with_budget:
            meta["volume_budget_m3"] = {"initial": 5.0e6, "final": 2.0e6 * (1 + self.volume_error),
                                        "inflow": 0.0, "outflow": 3.0e6}
        (run / "run_meta.json").write_text(json.dumps(meta))

    def routing(self, dam, scenario_ids, data_root, stage):
        self.calls.append("routing")
        plan = stage / "data" / "plans" / dam.dam_id
        plan.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"node_id": [1, 2, 3], "safe": [False, False, True],
                      "deadline_s": [4560.0, 3000.0, None], "zone_id": ["A", "A", None]}
                     ).to_parquet(plan / "nodes.parquet")
        pd.DataFrame({"edge_id": ["1-2", "2-3"], "u": [1, 2], "v": [2, 3], "t_close_s": [5000.0, None]}
                     ).to_parquet(plan / "edges.parquet")
        (plan / "zones.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None,
             "properties": {"zone_id": "A", "zone_class": "A", "instruction_code": "LEAVE", "deadline_min_s": 3000.0}}]}))

    def geodata(self, gdw_id, configs_dir, data_root):
        self.calls.append("geodata")
        dam_id = f"gdw{gdw_id}"
        write_dam(configs_dir, dam_id)
        make_domain(data_root, dam_id)
        return dam_id


class Clock:
    """Deterministic clock, one second per call."""

    def __init__(self):
        from datetime import datetime, timezone
        self.t = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        from datetime import timedelta
        self.t += timedelta(seconds=1)
        return self.t


@pytest.fixture
def env(tmp_path):
    """A ready synthetic world: allowed dam, valid domain, empty plans."""
    configs, data = tmp_path / "configs", tmp_path / "data"
    write_dam(configs)
    make_domain(data)
    return {"configs": configs, "data": data}


def make_pipeline(env, tools=None, fetcher=None, params=None, search=None) -> Pipeline:
    ctx = Context(configs_dir=env["configs"], data_root=env["data"],
                  params=params if params is not None else json.loads(json.dumps(TEST_PARAMS)),
                  tools=tools or StubTools(), fetch=fetcher, now=Clock(), code_commit="test")
    if search is not None:
        ctx.search = search
    return Pipeline(ctx)


def scene(i: int, sensor: str = "s2") -> Scene:
    return Scene(scene_id=f"S{i}", sensor=sensor, acquired_at=f"2026-11-{i:02d}T10:00:00Z")


def dam(env):
    return load_dam(DAM_ID, env["configs"])
