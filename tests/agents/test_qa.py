"""Quality checks on synthetic runs."""
import json

import numpy as np

from agents import qa as QA
from conftest import DAM_ID, N, TEST_PARAMS, StubTools, dam, make_domain, write_tif


def _run(env, tmp_path, **tool_kw):
    stage = tmp_path / "stage"
    StubTools(**tool_kw).hydro(dam(env), "base", env["data"], stage)
    return stage / "data" / "runs" / DAM_ID / "base"


def _checks(result):
    return {c["name"]: c for c in result["checks"]}


def test_good_run_is_ok(env, tmp_path):
    r = QA.run_checks(_run(env, tmp_path), env["data"] / "domains" / DAM_ID, dam(env), TEST_PARAMS, "base")
    assert r["verdict"] == "ok", r["reason"]


def test_zero_volume_reservoir_fails(env, tmp_path):
    make_domain(env["data"], broken=True)
    r = QA.run_checks(_run(env, tmp_path), env["data"] / "domains" / DAM_ID, dam(env), TEST_PARAMS, "base")
    assert r["verdict"] == "fail"
    assert _checks(r)["reservoir_volume"]["result"] == "fail"


def test_volume_balance_error_fails(env, tmp_path):
    r = QA.run_checks(_run(env, tmp_path, volume_error=0.01), env["data"] / "domains" / DAM_ID, dam(env),
                      TEST_PARAMS, "base")
    vb = _checks(r)["volume_balance"]
    assert r["verdict"] == "fail" and vb["result"] == "fail" and vb["value"] > vb["limit"]


def test_water_above_source_level_fails(env, tmp_path):
    run = _run(env, tmp_path)
    depth = np.full((N, N), np.nan)
    depth[8:, 8:] = 30.0      # far above the reservoir level
    write_tif(run / "max_depth.tif", depth)
    r = QA.run_checks(run, env["data"] / "domains" / DAM_ID, dam(env), TEST_PARAMS, "base")
    c = _checks(r)["no_water_above_source"]
    assert c["result"] == "fail" and c["value"] > 0


def test_infinite_depth_fails(env, tmp_path):
    run = _run(env, tmp_path)
    depth = np.full((N, N), np.nan)
    depth[10, 10] = np.inf
    write_tif(run / "max_depth.tif", depth)
    r = QA.run_checks(run, env["data"] / "domains" / DAM_ID, dam(env), TEST_PARAMS, "base")
    assert _checks(r)["finite_depths"]["result"] == "fail"


def test_missing_budget_gives_warn(env, tmp_path):
    r = QA.run_checks(_run(env, tmp_path, with_budget=False), env["data"] / "domains" / DAM_ID, dam(env),
                      TEST_PARAMS, "base")
    assert r["verdict"] == "warn"
    assert "volume_balance" in r["reason"]


def test_unset_tolerances_give_warn_not_a_default(env, tmp_path):
    params = json.loads(json.dumps(TEST_PARAMS))
    params["qa"] = {"volume_balance_rel_max": None, "reservoir_area_rel_max": None, "level_excess_max_m": None}
    r = QA.run_checks(_run(env, tmp_path), env["data"] / "domains" / DAM_ID, dam(env), params, "base")
    assert r["verdict"] == "warn"
    for name in ("volume_balance", "reservoir_area", "no_water_above_source"):
        c = _checks(r)[name]
        assert c["result"] == "not_available" and c["value"] is not None and c["limit"] is None
