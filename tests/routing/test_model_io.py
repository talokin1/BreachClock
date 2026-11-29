"""Reading the flood model output, and the real entry point that uses it."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from routing.closure import Grid
from routing.model_io import HOUR_S, artefact_limits_mask, grid_of, load_ensemble, load_run

ROWS, COLS = 6, 8


def fake_run(path, b=500, n=1.0, wet_from_hour=1.0, dist_km_scale=1.0):
    """A scenario file in the shape `scripts/sim_cache_for_routing.py` writes."""
    hours = np.array([0.0, 1.0, 2.0, 3.0])
    snaps = np.zeros((len(hours), ROWS, COLS), dtype=np.float32)
    # One row floods, deeper with time, so the closure time is inside the first hour.
    snaps[1:, 2, :] = np.array([0.5, 0.9, 1.2])[:, None]
    arrival = np.full((ROWS, COLS), np.nan)
    arrival[2, :] = wet_from_hour
    out = path / f"sim_b{b}_n{n:.1f}.npz"
    np.savez_compressed(
        out,
        snaps=snaps,
        snap_hours=hours,
        arrival=arrival,
        hmax=snaps.max(axis=0).astype(float),
        water0=np.zeros((ROWS, COLS), dtype=bool),
        z=np.tile(np.arange(COLS, dtype=float), (ROWS, 1)),  # terrain rising to the east
        dist_km=np.tile(np.arange(COLS, dtype=float) * dist_km_scale, (ROWS, 1)),
        active=np.ones((ROWS, COLS), dtype=bool),
        t=hours,
        q=np.array([0.0, 100.0, 50.0, 10.0]),
        hres=np.array([16.5, 14.0, 12.0, 11.0]),
        b=b,
        nf=n,
    )
    return out


def test_depth_snapshots_become_a_closure_time_in_seconds(tmp_path):
    path = fake_run(tmp_path)
    run = load_run(path, road_closed_depth_m=0.3)

    assert run.scenario == "sim_b500_n1.0"
    # Depth crosses 0.3 m six tenths of the way through the first hour.
    assert run.closure_s[2, 0] == pytest.approx(0.6 * HOUR_S)
    assert np.isnan(run.closure_s[0, 0])
    assert run.arrival_s[2, 0] == pytest.approx(HOUR_S)
    assert np.isnan(run.arrival_s[0, 0])
    assert run.max_depth_m[2, 0] == pytest.approx(1.2, abs=1e-6)


def test_a_higher_threshold_closes_a_road_later(tmp_path):
    path = fake_run(tmp_path)
    low = load_run(path, road_closed_depth_m=0.15)
    high = load_run(path, road_closed_depth_m=0.9)

    assert low.closure_s[2, 0] < high.closure_s[2, 0]
    with pytest.raises(ValueError):
        load_run(path, road_closed_depth_m=None)


def test_the_terrain_comes_through_for_choosing_a_refuge(tmp_path):
    run = load_run(fake_run(tmp_path), 0.3)
    assert run.elevation_m.shape == run.max_depth_m.shape
    assert run.elevation_m[0, 7] > run.elevation_m[0, 0]


def test_the_ensemble_is_read_in_a_fixed_order_and_checked_for_one_grid(tmp_path):
    fake_run(tmp_path, b=300)
    fake_run(tmp_path, b=800)
    runs = load_ensemble(tmp_path, 0.3)

    assert list(runs) == ["sim_b300_n1.0", "sim_b800_n1.0"]
    with pytest.raises(FileNotFoundError):
        load_ensemble(tmp_path, 0.3, pattern="nothing_*.npz")


def test_scenarios_on_different_grids_are_refused(tmp_path):
    fake_run(tmp_path, b=300)
    odd = tmp_path / "sim_b900_n1.0.npz"
    np.savez_compressed(
        odd,
        snaps=np.zeros((2, 3, 3), dtype=np.float32),
        snap_hours=np.array([0.0, 1.0]),
        arrival=np.full((3, 3), np.nan),
        hmax=np.zeros((3, 3)),
        water0=np.zeros((3, 3), dtype=bool),
        z=np.zeros((3, 3)),
        dist_km=np.zeros((3, 3)),
        active=np.ones((3, 3), dtype=bool),
    )
    with pytest.raises(ValueError, match="not one grid"):
        load_ensemble(tmp_path, 0.3)


def test_artefact_limits_use_the_distance_along_the_river(tmp_path):
    """The model carries its own distance from the dam, measured along the river."""
    run = load_run(fake_run(tmp_path), 0.3)

    near_only = artefact_limits_mask(run, exclude_within_m=2500.0, exclude_beyond_m=None)
    far_only = artefact_limits_mask(run, exclude_within_m=None, exclude_beyond_m=5000.0)
    nothing = artefact_limits_mask(run, None, None)

    assert near_only[0, 0] and near_only[0, 2] and not near_only[0, 3]
    assert far_only[0, 7] and not far_only[0, 5]
    assert not nothing.any()


def test_a_parameter_without_a_value_stops_a_real_run(tmp_path):
    """A plan is never produced on an invented number: an empty parameter is an error."""
    from routing.params import MissingParameter
    from routing.run import run

    fake_run(tmp_path)
    osm = tmp_path / "roads.json"
    osm.write_text(json.dumps({"elements": []}))
    blanked = tmp_path / "params.yaml"
    blanked.write_text(
        (Path("configs/params.yaml").read_text()).replace("margin_s: 900", "margin_s: null")
    )

    with pytest.raises(MissingParameter) as excinfo:
        run(
            dam_id="test",
            osm_path=osm,
            runs_dir=tmp_path,
            aoi=[32.4, 46.45, 33.45, 46.82],
            out_root=tmp_path / "plan",
            params_path=blanked,
        )
    assert "margin_s" in str(excinfo.value)
    assert "human decision" in str(excinfo.value)


def test_a_parameter_missing_from_the_file_is_not_the_same_as_undecided(tmp_path):
    """A configuration that simply forgets a safety limit must not pass silently."""
    from routing.params import MissingParameter, optional

    assert optional({"routing": {"refuge_max_depth_m": None}}, "routing.refuge_max_depth_m") is None
    with pytest.raises(MissingParameter):
        optional({"routing": {}}, "routing.refuge_max_depth_m")


def test_a_run_from_another_pipeline_works_without_the_extra_layers(tmp_path):
    """Another dam's pipeline saves fewer layers. Each missing one costs something named,
    and none of them stops the run."""
    hours = np.array([0.0, 1.0])
    snaps = np.zeros((2, 4, 4), dtype=np.float32)
    snaps[1, 1, :] = 1.0
    path = tmp_path / "sim_other.npz"
    np.savez_compressed(
        path, snaps=snaps, snap_hours=hours, arrival=np.full((4, 4), np.nan),
        hmax=snaps.max(axis=0).astype(float),
    )

    run = load_run(path, road_closed_depth_m=0.3)

    assert run.closure_s.shape == (4, 4)
    assert run.permanent_water is None and run.elevation_m is None
    assert run.dist_from_dam_m is None and run.active is None
    # No distances, so no artefact limits can be asked for, and asking says why.
    assert artefact_limits_mask(run, None, None) is None
    with pytest.raises(ValueError, match="no distance from the dam"):
        artefact_limits_mask(run, exclude_within_m=5000.0, exclude_beyond_m=None)


def test_a_file_that_is_not_a_run_is_refused(tmp_path):
    path = tmp_path / "sim_wrong.npz"
    np.savez_compressed(path, hmax=np.zeros((2, 2)), snaps=np.zeros((1, 2, 2)))
    with pytest.raises(KeyError, match="not a model run"):
        load_run(path, 0.3)


def test_a_domain_that_carries_its_own_origin_is_believed(tmp_path):
    """A domain built for another dam says where it is, and that beats guessing from an AOI."""
    path = tmp_path / "sim_elsewhere.npz"
    np.savez_compressed(
        path, snaps=np.zeros((1, 3, 5), dtype=np.float32), snap_hours=np.array([0.0]),
        arrival=np.full((3, 5), np.nan), hmax=np.zeros((3, 5)),
        x0y1=np.array([300_000.0, 5_000_000.0]),
    )
    with np.load(path) as data:
        grid = grid_of(data, res_m=100.0)

    assert grid.x0 == pytest.approx(300_050.0)
    assert grid.y0 == pytest.approx(4_999_950.0)
    assert (grid.n_rows, grid.n_cols) == (3, 5)
