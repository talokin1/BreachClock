"""Acceptance criteria of the update pipeline (02_technical.md, M-08), on SYNTHETIC data."""
import json

import pytest

import yaml

from agents.dams import DamNotAllowed, load_dam
from agents.scenes import Scene
from agents.tools import UnbuiltModules
from conftest import DAM_ID, FakeFetcher, StubTools, dam, make_domain, make_pipeline, scene, write_dam


def _read(path):
    return json.loads(path.read_text())


def _plan(env):
    return env["data"] / "plans" / DAM_ID / "plan.json"


def _published(env, water=(0.30, 0.40), tools=None, params=None):
    """Baseline scene S1, then scene S2 with a changed reservoir. Returns the pipeline and records."""
    tools = tools or StubTools()
    pipe = make_pipeline(env, tools=tools, fetcher=FakeFetcher({"S1": water[0], "S2": water[1]}), params=params)
    r1 = pipe.process_scene(dam(env), scene(1))
    r2 = pipe.process_scene(dam(env), scene(2))
    return pipe, tools, r1, r2


# AC-08.1
def test_ac_08_1_changed_reservoir_triggers_recompute_without_manual_steps(env):
    fetcher = FakeFetcher({"S1": 0.30, "S2": 0.40})
    tools = StubTools()
    pipe = make_pipeline(env, tools=tools, fetcher=fetcher,
                         search=lambda bbox, sensor, start, end: [scene(2), scene(1)] if sensor == "s2" else [])
    with pytest.raises(ValueError, match="--since"):
        pipe.watch(DAM_ID, sensors=("s2",))                   # first watch needs a start date
    records = pipe.watch(DAM_ID, sensors=("s2",), start="2026-11-01")
    assert [r["outcome"] for r in records] == ["baseline", "published"]
    assert fetcher.calls == ["S1", "S2"]                       # oldest first
    assert tools.calls == ["scenarios", "hydro", "routing"]
    assert records[1]["change"]["decision"] == "recompute"
    assert (env["data"] / "runs" / DAM_ID / "base" / "max_depth.tif").exists()
    assert _read(_plan(env))["version"] == 1
    state = pipe.load_state(DAM_ID)
    assert state["baselines"]["s2"]["scene_id"] == "S2"        # the new plan is the new baseline
    assert state["last_seen"] == scene(2).acquired_at
    assert pipe.watch(DAM_ID, sensors=("s2",)) == []           # continues from S2, nothing new


# AC-08.2
def test_ac_08_2_small_change_is_logged_with_reason_and_not_recomputed(env):
    pipe, tools, _, r2 = _published(env, water=(0.30, 0.305))
    assert r2["outcome"] == "no_change"
    assert tools.calls == []
    change = _read(env["data"] / "plans" / DAM_ID / "changes" / "S2.json")
    assert change["decision"] == "no_change" and change["significant"] is False
    assert "below the 5.0% threshold" in change["reason"]
    run = _read(env["data"] / "pipeline" / DAM_ID / r2["run_id"] / "run.json")
    assert run["outcome"] == "no_change" and run["reason"] == change["reason"]
    assert not _plan(env).exists()


# AC-08.3
def test_ac_08_3_qa_json_has_verdict_checks_with_values_and_explanation(env):
    _published(env)
    qa = _read(env["data"] / "runs" / DAM_ID / "base" / "qa.json")
    assert qa["verdict"] == "ok"
    assert qa["reason"]
    for c in qa["checks"]:
        assert set(c) >= {"name", "result", "value", "limit", "note"}
        assert c["value"] is not None


# AC-08.4
def test_ac_08_4_checks_cover_volume_level_and_reservoir_area(env):
    _published(env)
    names = {c["name"] for c in _read(env["data"] / "runs" / DAM_ID / "base" / "qa.json")["checks"]}
    assert {"volume_balance", "no_water_above_source", "reservoir_area"} <= names


# AC-08.5
def test_ac_08_5_broken_domain_fails_and_phones_keep_previous_package(env):
    fetcher = FakeFetcher({"S1": 0.30, "S2": 0.40, "S3": 0.20})
    pipe = make_pipeline(env, fetcher=fetcher)
    pipe.process_scene(dam(env), scene(1))
    assert pipe.process_scene(dam(env), scene(2))["outcome"] == "published"
    before = _plan(env).read_bytes()

    make_domain(env["data"], broken=True)                      # reservoir with zero volume
    r3 = pipe.process_scene(dam(env), scene(3))
    assert r3["outcome"] == "rejected"
    assert r3["qa"]["verdict"] == "fail"
    assert _plan(env).read_bytes() == before                   # same package, version 1
    staged_qa = _read(env["data"] / "pipeline" / DAM_ID / r3["run_id"] / "stage" / "data" / "runs" / DAM_ID
                      / "base" / "qa.json")
    assert staged_qa["verdict"] == "fail"
    assert pipe.load_state(DAM_ID)["baselines"]["s2"]["scene_id"] == "S2"   # baseline not moved


def test_crashing_module_is_rejected_and_keeps_previous_package(env):
    pipe, _, _, _ = _published(env)
    before = _plan(env).read_bytes()
    pipe.ctx.tools = StubTools(crash=True)
    pipe.ctx.fetch.water["S3"] = 0.2
    r3 = pipe.process_scene(dam(env), scene(3))
    assert r3["outcome"] == "rejected" and "synthetic crash" in r3["reason"]
    assert _plan(env).read_bytes() == before


# AC-08.6 (pipeline side; the PWA side belongs to the resident app)
def test_ac_08_6_package_carries_version_and_date_and_increments(env):
    pipe, _, _, _ = _published(env)
    p1 = _read(_plan(env))
    assert p1["version"] == 1 and p1["created_at"].startswith("2026-11-28T")
    assert p1["synthetic"] is True and p1["dam_id"] == DAM_ID
    assert {n["node_id"] for n in p1["nodes"]} == {1, 2, 3}
    assert "edges" not in p1                                   # no closure tables on phones (INV-4)
    pipe.ctx.fetch.water["S3"] = 0.25
    assert pipe.process_scene(dam(env), scene(3))["outcome"] == "published"
    p2 = _read(_plan(env))
    assert p2["version"] == 2 and p2["created_at"] > p1["created_at"]
    assert p2["based_on"]["scene_id"] == "S3"


def test_warn_waits_for_a_human_then_publishes(env):
    tools = StubTools(with_budget=False)                       # volume balance cannot be checked
    pipe, _, _, r2 = _published(env, tools=tools)
    assert r2["outcome"] == "pending_review"
    assert not _plan(env).exists()
    assert not (env["data"] / "runs" / DAM_ID / "base").exists()
    approved = pipe.approve(DAM_ID, r2["run_id"], reviewer="tester")
    assert approved["outcome"] == "published"
    assert _read(_plan(env))["version"] == 1
    with pytest.raises(ValueError):
        pipe.approve(DAM_ID, r2["run_id"], reviewer="tester")


def test_approving_an_older_run_after_a_newer_publish_is_refused(env):
    fetcher = FakeFetcher({"S1": 0.30, "S2": 0.40, "S3": 0.20})
    pipe = make_pipeline(env, tools=StubTools(with_budget=False), fetcher=fetcher)
    pipe.process_scene(dam(env), scene(1))
    old = pipe.process_scene(dam(env), scene(2))
    pipe.ctx.tools = StubTools()
    assert pipe.process_scene(dam(env), scene(3))["outcome"] == "published"
    with pytest.raises(ValueError, match="newer scene"):
        pipe.approve(DAM_ID, old["run_id"], reviewer="tester")


# AC-08.7
def test_ac_08_7_no_raster_or_deadline_writes_outside_module_tools(env):
    pipe, _, _, r2 = _published(env)
    log = [json.loads(line) for line in
           (env["data"] / "pipeline" / DAM_ID / r2["run_id"] / "log.jsonl").read_text().splitlines()]
    numeric = (".tif", ".parquet")
    own_writes = [e["path"] for e in log if e["actor"] == "pipeline" and e["action"] == "write"]
    assert own_writes and not any(p.endswith(numeric) for p in own_writes)
    tool_hashes = {f["sha256"] for e in log if e["actor"] == "tool" for f in e["files_written"]}
    moved = [h for e in log if e.get("action") == "move" for name, h in e["sha256"].items()
             if name.endswith(numeric)]
    assert moved and set(moved) <= tool_hashes                 # moved byte for byte, never rewritten
    assert {"scenarios", "hydro", "routing"} <= {e["tool"] for e in log if e["actor"] == "tool"}


# AC-08.8 (pipeline side, with a stand-in for the geodata module)
def test_ac_08_8_new_dam_from_global_dam_watch_id(env):
    tools = StubTools()
    pipe = make_pipeline(env, tools=tools, fetcher=FakeFetcher({}))
    r = pipe.onboard(4321)
    assert r["outcome"] == "published", r["reason"]
    assert tools.calls == ["geodata", "scenarios", "hydro", "routing"]
    assert load_dam("gdw4321", env["configs"]).gdw_id == 999
    assert _read(env["data"] / "plans" / "gdw4321" / "plan.json")["version"] == 1
    log = (env["data"] / "pipeline" / "gdw4321" / r["run_id"] / "log.jsonl").read_text()
    assert '"tool": "geodata"' in log


# AC-08.9
def test_ac_08_9_compute_time_and_llm_cost_are_recorded(env):
    _, _, r1, r2 = _published(env)
    for r in (r1, r2):
        run = _read(env["data"] / "pipeline" / DAM_ID / r["run_id"] / "run.json")
        assert run["compute_time_s"] >= 0
        assert run["llm"]["cost_usd"] == 0.0 and run["llm"]["model"] is None
    assert {"scenarios", "hydro", "routing", "read_scene"} <= set(run["tool_runtime_s"])


# rules around the criteria
def test_ukrainian_dams_are_refused(env):
    write_dam(env["configs"], "uadam", country="UA")
    with pytest.raises(DamNotAllowed):
        load_dam("uadam", env["configs"])
    with pytest.raises(DamNotAllowed):
        load_dam("not_listed", env["configs"])


def test_unset_threshold_measures_but_does_not_decide(env):
    params = {"trigger": {"reservoir_area_change_rel": None, "confirm_scenes": 2},
              "water_mask": {"min_valid_fraction": 0.5, "zone_buffer_m": 50, "shore_m": 500}, "qa": {}}
    pipe = make_pipeline(env, fetcher=FakeFetcher({"S1": 0.30}), params=params)
    r = pipe.process_scene(dam(env), scene(1))
    assert r["outcome"] == "parameter_not_set"
    assert "trigger.reservoir_area_change_rel" in r["reason"]
    change = _read(env["data"] / "plans" / DAM_ID / "changes" / "S1.json")
    assert change["reservoir"]["area_km2"] == pytest.approx(0.30 * 100 * 100 * 100 / 1e6)
    assert "S1" not in pipe.load_state(DAM_ID)["processed"]   # assessed again once the value is set


def test_unbuilt_modules_block_without_touching_the_plan(env):
    pipe = make_pipeline(env, tools=UnbuiltModules(), fetcher=FakeFetcher({"S1": 0.30, "S2": 0.40}))
    pipe.process_scene(dam(env), scene(1))
    r = pipe.process_scene(dam(env), scene(2))
    assert r["outcome"] == "blocked" and "src/scenarios is not built yet" in r["reason"]
    assert "S2" not in pipe.load_state(DAM_ID)["processed"]
    assert not _plan(env).exists()


def test_unreadable_scene_is_retried_later(env):
    def broken_fetch(scene, bbox):
        raise ConnectionError("synthetic outage")
    pipe = make_pipeline(env, fetcher=broken_fetch)
    r = pipe.process_scene(dam(env), scene(1))
    assert r["outcome"] == "read_failed" and "synthetic outage" in r["reason"]
    assert "S1" not in pipe.load_state(DAM_ID)["processed"]


def test_no_scenarios_is_rejected(env):
    class NoScenarios(StubTools):
        def scenarios(self, *a):
            return []
    pipe, _, _, r2 = _published(env, tools=NoScenarios())
    assert r2["outcome"] == "rejected" and not _plan(env).exists()


def test_slices_of_one_radar_pass_are_assessed_once(env):
    from agents.scenes import Scene
    a = Scene("P1a", "s1", "2026-11-22T17:05:01Z", "ascending")
    b = Scene("P1b", "s1", "2026-11-22T17:05:26Z", "ascending")
    c = Scene("P2", "s1", "2026-11-23T16:56:54Z", "ascending")
    fetcher = FakeFetcher({"P1a": 0.3, "P1b": 0.3, "P2": 0.3})
    pipe = make_pipeline(env, fetcher=fetcher, search=lambda *a_: [b, c, a])
    pipe.watch(DAM_ID, sensors=("s1",), start="2026-11-01")
    assert fetcher.calls == ["P1a", "P2"]
    assert {"P1a", "P1b", "P2"} <= set(pipe.load_state(DAM_ID)["processed"])


def test_clouded_scene_is_logged_as_unusable(env):
    pipe = make_pipeline(env, fetcher=FakeFetcher({"S1": 0.30, "S2": 0.9}, cloudy={"S2"}))
    pipe.process_scene(dam(env), scene(1))
    r = pipe.process_scene(dam(env), scene(2))
    assert r["outcome"] == "unusable" and "cloud-free" in r["reason"]


def _confirming(env, water, tools=None):
    """Scenes S1.. with the given water shares, a change must show on two scenes in a row."""
    from conftest import TEST_PARAMS
    params = json.loads(json.dumps(TEST_PARAMS))
    params["trigger"]["confirm_scenes"] = 2
    tools = tools or StubTools()
    pipe = make_pipeline(env, tools=tools, params=params,
                         fetcher=FakeFetcher({f"S{i + 1}": w for i, w in enumerate(water)}))
    return [pipe.process_scene(dam(env), scene(i + 1)) for i in range(len(water))], tools, pipe


def test_change_must_be_confirmed_by_two_scenes_in_a_row(env):
    records, tools, pipe = _confirming(env, [0.30, 0.40, 0.40])
    assert [r["outcome"] for r in records] == ["baseline", "awaiting_confirmation", "published"]
    change = _read(env["data"] / "plans" / DAM_ID / "changes" / "S3.json")
    assert change["confirmation"]["seen"] == 2
    assert [p["scene_id"] for p in change["confirmation"]["scenes"]] == ["S2", "S3"]
    assert "confirmed by 2 scenes in a row" in change["reason"]
    assert tools.calls.count("scenarios") == 1
    assert pipe.load_state(DAM_ID)["pending"] == {}


def test_single_outlier_scene_does_not_trigger(env):
    records, tools, _ = _confirming(env, [0.30, 0.40, 0.30, 0.40])
    assert [r["outcome"] for r in records] == ["baseline", "awaiting_confirmation", "no_change",
                                               "awaiting_confirmation"]
    assert tools.calls == []


def test_change_of_direction_starts_the_confirmation_again(env):
    records, _, _ = _confirming(env, [0.30, 0.40, 0.20, 0.20])
    assert [r["outcome"] for r in records] == ["baseline", "awaiting_confirmation", "awaiting_confirmation",
                                               "published"]


def test_clouded_scene_does_not_break_the_confirmation(env):
    from conftest import TEST_PARAMS
    params = json.loads(json.dumps(TEST_PARAMS))
    params["trigger"]["confirm_scenes"] = 2
    pipe = make_pipeline(env, params=params, fetcher=FakeFetcher({"S1": 0.30, "S2": 0.40, "S3": 0.10, "S4": 0.40},
                                                                  cloudy={"S3"}))
    outcomes = [pipe.process_scene(dam(env), scene(i))["outcome"] for i in (1, 2, 3, 4)]
    assert outcomes == ["baseline", "awaiting_confirmation", "unusable", "published"]


def test_new_plan_resets_the_baseline_of_other_tracks(env):
    """One change seen by several tracks triggers one recomputation: after a new plan, the next
    usable scene of every other track becomes its baseline."""
    radar = lambda i, d: Scene(f"R{i}", "s1", f"2026-11-{d:02d}T05:00:00Z", "descending", 22)
    pipe = make_pipeline(env, fetcher=FakeFetcher({"S1": 0.30, "S3": 0.40, "R1": 0.30, "R2": 0.40}))
    assert pipe.process_scene(dam(env), scene(1))["outcome"] == "baseline"
    assert pipe.process_scene(dam(env), radar(1, 2))["outcome"] == "baseline"
    assert pipe.process_scene(dam(env), scene(3))["outcome"] == "published"
    r = pipe.process_scene(dam(env), radar(2, 4))
    assert r["outcome"] == "baseline" and "since the current plan" in r["reason"]
    assert set(pipe.load_state(DAM_ID)["baselines"]) == {"s2", "s1-descending-22"}


def test_dam_without_reservoir_outline_is_refused(env):
    p = env["configs"] / "dams" / f"{DAM_ID}.yaml"
    d = yaml.safe_load(p.read_text())
    del d["reservoir_outline"]
    p.write_text(yaml.safe_dump(d))
    pipe = make_pipeline(env, fetcher=FakeFetcher({"S1": 0.30}))
    with pytest.raises(ValueError, match="reservoir_outline"):
        pipe.process_scene(load_dam(DAM_ID, env["configs"]), scene(1))
