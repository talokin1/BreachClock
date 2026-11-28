"""Update pipeline orchestrator (module M-08).

New scene -> change assessment -> (if significant) recompute through module tools in a staging
area -> quality control -> ok: move into place and publish a new offline package,
warn: wait for a human, fail: keep everything as it was.

There is no LLM here (decision of 28.11.2026). The orchestrator is plain code and calls the same
tools an LLM agent would, so a model can be added later without changing the modules.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import params as P
from . import qa as QA
from .changes import assess_change
from .dams import Dam, check_allowed, load_dam
from .package import build_package, published_version
from .scenes import Scene, search_scenes, split_passes
from .tools import CallLog, ModuleTools, ToolUnavailable
from .water import WaterIndex, reservoir_extent, reservoir_zone

LLM_RECORD = {"model": None, "calls": 0, "cost_usd": 0.0,
              "note": "no LLM, the orchestrator is plain code (decision of 28.11.2026)"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Context:
    configs_dir: Path
    data_root: Path
    params: dict
    tools: ModuleTools
    fetch: Callable[[Scene, tuple], WaterIndex]
    now: Callable[[], datetime] = utcnow
    code_commit: str | None = None
    search: Callable = field(default=search_scenes)


class Pipeline:
    def __init__(self, ctx: Context):
        self.ctx = ctx

    # paths, following section 6 of the technical specification
    def plans_dir(self, dam_id: str) -> Path:
        return self.ctx.data_root / "plans" / dam_id

    def runs_dir(self, dam_id: str) -> Path:
        return self.ctx.data_root / "runs" / dam_id

    def domain_dir(self, dam_id: str) -> Path:
        return self.ctx.data_root / "domains" / dam_id

    def pipeline_dir(self, dam_id: str) -> Path:
        return self.ctx.data_root / "pipeline" / dam_id

    # state: processed scenes, the baseline reservoir area per sensor or radar track, and scenes above
    # the threshold that wait for confirmation
    def load_state(self, dam_id: str) -> dict:
        p = self.pipeline_dir(dam_id) / "state.json"
        state = json.loads(p.read_text()) if p.exists() else {}
        state.setdefault("processed", [])
        state.setdefault("baselines", {})
        state.setdefault("pending", {})
        state.setdefault("published", None)
        return state

    def save_state(self, dam_id: str, state: dict) -> None:
        from .package import write_atomic
        write_atomic(self.pipeline_dir(dam_id) / "state.json", state)

    def _meta(self, synthetic: bool) -> dict:
        return {"config_hash": P.config_hash(self.ctx.params), "code_commit": self.ctx.code_commit,
                "synthetic": synthetic}

    def _new_run(self, dam_id: str, label: str) -> tuple[str, Path]:
        base = f"{self.ctx.now().strftime('%Y%m%dT%H%M%SZ')}_{label}"
        run_id, n = base, 1
        while (self.pipeline_dir(dam_id) / run_id).exists():
            n += 1
            run_id = f"{base}_{n}"
        run_dir = self.pipeline_dir(dam_id) / run_id
        run_dir.mkdir(parents=True)
        return run_id, run_dir

    # entry points
    def watch(self, dam_id: str, sensors=("s2", "s1"), start: str | None = None, end: str | None = None) -> list[dict]:
        """Process every scene over the dam that has not been processed yet, oldest first."""
        dam = load_dam(dam_id, self.ctx.configs_dir)
        _require_outline(dam)
        state = self.load_state(dam_id)
        start = start or state.get("last_seen")
        if start is None:
            raise ValueError(f"first watch of {dam_id}: give a start date (--since), later runs continue "
                             "from the last processed scene")
        end = end or self.ctx.now().strftime("%Y-%m-%dT%H:%M:%SZ")
        scenes: list[Scene] = []
        for sensor in sensors:
            scenes += self.ctx.search(dam.reservoir_bbox, sensor, start, end)
        kept, extra = split_passes([s for s in scenes if s.scene_id not in state["processed"]])
        state["processed"] += [s.scene_id for s in extra]  # same pass as a kept slice
        self.save_state(dam_id, state)
        return [self.process_scene(dam, s) for s in kept]

    def process_scene(self, dam: Dam, scene: Scene) -> dict:
        check_allowed(dam)
        _require_outline(dam)
        state = self.load_state(dam.dam_id)
        if scene.scene_id in state["processed"]:
            return {"outcome": "already_processed", "scene_id": scene.scene_id}

        t0 = time.perf_counter()
        run_id, run_dir = self._new_run(dam.dam_id, scene.baseline_key)
        log = CallLog(run_dir / "log.jsonl")
        record = {"run_id": run_id, "dam_id": dam.dam_id, "trigger": "new_scene", "scene": asdict(scene),
                  "started_at": self.ctx.now().isoformat(timespec="seconds")}

        try:
            index = log.tool("read_scene", "src/agents", self.ctx.fetch, scene, dam.reservoir_bbox)
        except Exception as e:
            # not marked as processed, the next watch tries the scene again
            self._finish(record, "read_failed", f"could not read the scene: {type(e).__name__}: {e}",
                         log, t0, run_dir)
            return record
        params = self.ctx.params
        min_valid = P.get(params, "water_mask.min_valid_fraction")
        unset = [n for n in ("water_mask.zone_buffer_m", "water_mask.shore_m") if P.get(params, n) is None]
        if unset:
            # not marked as processed, the scene is measured once the parameters are set
            self._finish(record, "parameter_not_set", f"cannot measure the reservoir: {', '.join(unset)} "
                         "not set in configs/params.yaml", log, t0, run_dir)
            return record
        zone = log.tool("reservoir_zone", "src/agents", reservoir_zone, index, dam.reservoir_outline,
                        P.get(params, "water_mask.zone_buffer_m"), P.get(params, "water_mask.shore_m"))
        extent = log.tool("reservoir_extent", "src/agents", reservoir_extent, index,
                          min_valid if min_valid is not None else 0.0, zone)
        key = scene.baseline_key
        assessment = assess_change(scene, extent, state["baselines"].get(key),
                                   P.get(params, "trigger.reservoir_area_change_rel"), min_valid,
                                   P.get(params, "trigger.confirm_scenes"), state["pending"].get(key, []))
        assessment["assessed_at"] = self.ctx.now().isoformat(timespec="seconds")
        assessment["run_id"] = run_id
        assessment["meta"] = self._meta(index.synthetic)
        log.write_json(self.plans_dir(dam.dam_id) / "changes" / f"{scene.scene_id}.json", assessment)
        record["change"] = {k: assessment[k] for k in ("decision", "reason", "significant", "rerun")}
        record["synthetic"] = index.synthetic

        observation = {"scene_id": scene.scene_id, "sensor": scene.sensor, "acquired_at": scene.acquired_at,
                       "baseline_key": scene.baseline_key, "reservoir_area_km2": extent.area_km2,
                       "baseline_area_km2": assessment["reservoir"]["baseline_area_km2"],
                       "change_rel": assessment["reservoir"]["change_rel"]}
        record["observation"] = observation
        decision = assessment["decision"]

        processed = True
        if decision == "baseline":
            state["baselines"][key] = _baseline(observation)
            state["pending"].pop(key, None)
            outcome, reason = "baseline", assessment["reason"]
        elif decision == "unconfirmed":
            state["pending"][key] = list(assessment["confirmation"]["scenes"])
            outcome, reason = "awaiting_confirmation", assessment["reason"]
        elif decision == "no_change":
            state["pending"].pop(key, None)
            outcome, reason = decision, assessment["reason"]
        elif decision == "unusable":
            outcome, reason = decision, assessment["reason"]
        elif decision == "parameter_not_set":
            # not marked as processed, so the scene is assessed again once the parameter is set
            outcome, reason, processed = decision, assessment["reason"], False
        else:
            outcome, reason = self._recompute(dam, observation, run_id, run_dir, log, record, state)
            processed = outcome != "blocked"
            if processed:
                state["pending"].pop(key, None)
        if processed:
            state["processed"].append(scene.scene_id)
            state["last_seen"] = max(state.get("last_seen") or "", scene.acquired_at)
        self._finish(record, outcome, reason, log, t0, run_dir)
        self.save_state(dam.dam_id, state)
        return record

    def onboard(self, gdw_id: int) -> dict:
        """A new dam from its Global Dam Watch id: geodata, scenarios, runs, plan, package."""
        t0 = time.perf_counter()
        # The dam id is known only after geodata ran, so its call is logged in a holding folder
        # first and the log moves into the run folder afterwards.
        holding = self.ctx.data_root / "pipeline" / "_onboarding" / f"gdw_{gdw_id}"
        log = CallLog(holding / "log.jsonl")
        dam_id = log.tool("geodata", "src/geo", self.ctx.tools.geodata, gdw_id, self.ctx.configs_dir,
                          self.ctx.data_root,
                          roots=[self.ctx.configs_dir / "dams", self.ctx.data_root / "domains"])
        dam = load_dam(dam_id, self.ctx.configs_dir)
        state = self.load_state(dam.dam_id)
        run_id, run_dir = self._new_run(dam.dam_id, "onboard")
        log.path.rename(run_dir / "log.jsonl")
        log.path = run_dir / "log.jsonl"
        holding.rmdir()
        record = {"run_id": run_id, "dam_id": dam.dam_id, "trigger": "onboard", "gdw_id": gdw_id,
                  "started_at": self.ctx.now().isoformat(timespec="seconds"), "observation": None,
                  "synthetic": False}
        outcome, reason = self._recompute(dam, None, run_id, run_dir, log, record, state)
        self._finish(record, outcome, reason, log, t0, run_dir)
        self.save_state(dam.dam_id, state)
        return record

    def approve(self, dam_id: str, run_id: str, reviewer: str) -> dict:
        """A human reviewed a `warn` run and accepts it."""
        run_dir = self.pipeline_dir(dam_id) / run_id
        record = json.loads((run_dir / "run.json").read_text())
        if record["outcome"] != "pending_review":
            raise ValueError(f"run {run_id} is {record['outcome']}, only pending_review runs can be approved")
        state = self.load_state(dam_id)
        obs = record.get("observation")
        published = state.get("published") or {}
        if obs and published.get("acquired_at") and published["acquired_at"] > obs["acquired_at"]:
            raise ValueError(f"a plan from a newer scene ({published['scene_id']}) is already published")
        dam = load_dam(dam_id, self.ctx.configs_dir)
        log = CallLog(run_dir / "log.jsonl")
        version = self._promote(dam, run_id, run_dir, log, record, state)
        record["outcome"] = "published"
        record["reason"] = f"approved by {reviewer}, offline package version {version}"
        record["review"] = {"reviewer": reviewer, "approved_at": self.ctx.now().isoformat(timespec="seconds")}
        log.write_json(run_dir / "run.json", record)
        self.save_state(dam_id, state)
        return record

    # internals
    def _recompute(self, dam: Dam, observation: dict | None, run_id: str, run_dir: Path,
                   log: CallLog, record: dict, state: dict) -> tuple[str, str]:
        stage = run_dir / "stage"
        tools, root = self.ctx.tools, self.ctx.data_root
        try:
            scenario_ids = log.tool("scenarios", "src/scenarios", tools.scenarios, dam, observation, root, stage,
                                    roots=[stage])
            for sid in scenario_ids:
                log.tool("hydro", "src/hydro", tools.hydro, dam, sid, root, stage, roots=[stage])
            log.tool("routing", "src/routing", tools.routing, dam, scenario_ids, root, stage, roots=[stage])
        except ToolUnavailable as e:
            return "blocked", f"cannot recompute: {e}"
        except Exception as e:
            record["qa"] = {"verdict": "fail"}
            return "rejected", f"a module tool failed ({type(e).__name__}: {e}), the previous plan stays"

        record["scenarios"] = scenario_ids
        if not scenario_ids:
            record["qa"] = {"verdict": "fail"}
            return "rejected", "the scenarios module returned no scenarios, the previous plan stays"
        verdicts = {}
        synthetic = bool(record.get("synthetic"))
        for sid in scenario_ids:
            run_path = stage / "data" / "runs" / dam.dam_id / sid
            result = QA.run_checks(run_path, self.domain_dir(dam.dam_id), dam, self.ctx.params, scenario_id=sid)
            result["checked_at"] = self.ctx.now().isoformat(timespec="seconds")
            result["meta"] = self._meta(result.pop("synthetic"))
            synthetic |= result["meta"]["synthetic"]
            log.write_json(run_path / "qa.json", result)
            verdicts[sid] = result["verdict"]
        plan_qa = QA.check_plan(stage / "data" / "plans" / dam.dam_id)
        verdict = QA.worst(list(verdicts.values()) + [plan_qa["verdict"]])
        record["synthetic"] = synthetic
        record["qa"] = {"verdict": verdict, "runs": verdicts, "plan": plan_qa}

        if verdict == "ok":
            version = self._promote(dam, run_id, run_dir, log, record, state)
            return "published", f"all quality checks passed, offline package version {version}"
        if verdict == "warn":
            return "pending_review", "some checks could not run, a human has to review before publishing"
        return "rejected", "quality control failed, the previous plan and offline package stay"

    def _promote(self, dam: Dam, run_id: str, run_dir: Path, log: CallLog, record: dict, state: dict) -> int:
        stage = run_dir / "stage"
        replaced = run_dir / "replaced"
        staged_runs = stage / "data" / "runs" / dam.dam_id
        for src in sorted(p for p in staged_runs.iterdir() if p.is_dir()):
            dst = self.runs_dir(dam.dam_id) / src.name
            if dst.exists():
                log.move(dst, replaced / "runs" / src.name)
            log.move(src, dst)
        plans = self.plans_dir(dam.dam_id)
        for src in sorted(p for p in (stage / "data" / "plans" / dam.dam_id).iterdir() if p.is_file()):
            dst = plans / src.name
            if dst.exists():
                log.move(dst, replaced / "plans" / src.name)
            log.move(src, dst)

        plan_json = plans / "plan.json"
        version = published_version(plan_json) + 1
        if plan_json.exists():
            log.move(plan_json, replaced / "plans" / "plan.json")
        obs = record.get("observation")
        package = build_package(
            dam.dam_id, plans, version, self.ctx.now().isoformat(timespec="seconds"),
            based_on={"run_id": run_id, "scene_id": obs["scene_id"] if obs else None,
                      "scenarios": record.get("scenarios", []), "qa_verdict": record["qa"]["verdict"]},
            synthetic=bool(record.get("synthetic")),
        )
        log.write_json(plan_json, package)
        # The new plan is the reference for every sensor and radar track: the scene behind it becomes
        # its key's baseline, the next usable scene of every other key becomes theirs. So one change of
        # the reservoir, seen by several tracks, triggers one recomputation, not one per track.
        state["baselines"] = {obs["baseline_key"]: _baseline(obs)} if obs else {}
        state["pending"] = {}
        state["published"] = {"run_id": run_id, "version": version,
                              "scene_id": obs["scene_id"] if obs else None,
                              "acquired_at": obs["acquired_at"] if obs else None}
        record["package_version"] = version
        return version

    def _finish(self, record: dict, outcome: str, reason: str, log: CallLog, t0: float, run_dir: Path) -> None:
        record["outcome"] = outcome
        record["reason"] = reason
        record["compute_time_s"] = round(time.perf_counter() - t0, 4)
        record["tool_runtime_s"] = log.tool_runtime()
        record["llm"] = dict(LLM_RECORD)
        record["finished_at"] = self.ctx.now().isoformat(timespec="seconds")
        record["meta"] = self._meta(bool(record.get("synthetic")))
        log.write_json(run_dir / "run.json", record)


def _require_outline(dam: Dam) -> None:
    if dam.reservoir_outline is None:
        raise ValueError(f"{dam.dam_id}: the dam description has no reservoir_outline, so water cannot be "
                         f"measured inside the reservoir (configs/dams/{dam.dam_id}.yaml)")


def _baseline(obs: dict) -> dict:
    return {"area_km2": obs["reservoir_area_km2"], "scene_id": obs["scene_id"], "acquired_at": obs["acquired_at"]}
