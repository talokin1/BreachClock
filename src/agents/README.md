# Update pipeline (`src/agents`)

Keeps every dam's plan current. When a new Sentinel scene shows that the reservoir changed, the
pipeline recomputes the affected scenarios, runs and routes, checks the result and publishes a new
offline package for phones. Specification: `docs/project/02_technical.md`, module M-08.

There is no LLM for now (decision of 28.11.2026). The orchestrator is plain code that calls the other
modules through the same tools an LLM agent would use.

## Setup

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r src/agents/requirements.txt
.venv/bin/python -m pytest tests/agents
```

Reading imagery needs a Sentinel Hub OAuth client of your CDSE account. Log in at
https://shapps.dataspace.copernicus.eu/dashboard/, open User settings, create an OAuth client and put
its id and secret into `.env` as `SH_CLIENT_ID` and `SH_CLIENT_SECRET`. Searching for scenes needs no
account.

## Commands

Run from the repository root. Load `.env` first with `set -a; . ./.env; set +a`.

| Command | What it does | Needs |
|---|---|---|
| `PYTHONPATH=src .venv/bin/python -m agents scenes --bbox LON_MIN LAT_MIN LON_MAX LAT_MAX --since 2026-11-01` | lists scenes over a box | nothing |
| `... -m agents measure --dam salto --since 2026-09-01 --csv data/survey.csv` | reservoir area on every scene of a period, changes nothing. With `--bbox` add `--outline FILE` to measure inside the reservoir, `--save-dir` keeps the rasters | OAuth client |
| `... -m agents watch --dam salto --since 2026-11-01` | processes all new scenes, later runs continue from the last one | OAuth client, `configs/dams/salto.yaml`, parameters |
| `... -m agents approve --dam salto --run RUN_ID --reviewer NAME` | publishes a run that waits for review | |
| `... -m agents onboard --gdw-id ID` | adds a dam from its Global Dam Watch id | geodata module |

`watch` is meant to run on a schedule, for example from cron every few hours. New scenes over a dam
arrive every few days.

## What happens to a scene

| Outcome | Meaning | Scene done |
|---|---|---|
| `baseline` | first usable scene of this sensor, its reservoir area becomes the reference | yes |
| `no_change` | area change below the threshold, logged with the reason | yes |
| `unusable` | less than 97 % of the reservoir cloud-free | yes |
| `awaiting_confirmation` | change above the threshold, waits for the next usable scene of the same sensor or track to show it too | yes |
| `parameter_not_set` | area measured, but a threshold is not set, so no decision | no, assessed again later |
| `read_failed` | the imagery could not be read | no, tried again |
| `blocked` | the change is significant but a module it needs is not built | no, tried again |
| `published` | recomputed, all checks passed, new offline package | yes |
| `pending_review` | recomputed, some checks could not run, waits for `approve` | yes |
| `rejected` | recomputed, a check failed or a module crashed, the previous plan stays | yes |

Water and clouds are measured only inside the reservoir: the outline from the dam description plus
50 m. The water threshold is chosen on that zone plus 500 m of shore. Radar scenes are compared only
with scenes of the same track. Slices of one satellite pass count as one scene. A change counts only
when two usable scenes in a row of one sensor or track show it in the same direction. After a new plan
is published, the next usable scene of every sensor and track becomes its baseline, so one change of
the lake seen by several tracks triggers one recomputation.

## Files

| File | Content |
|---|---|
| `data/plans/{dam}/changes/{scene}.json` | change assessment: measured area, baseline, decision, reason |
| `data/runs/{dam}/{scenario}/qa.json` | quality verdict, checks with measured values, explanation |
| `data/plans/{dam}/plan.json` | offline package: `version`, `created_at`, zones, nodes |
| `data/pipeline/{dam}/{run}/run.json` | one run: outcome, reason, compute time, tool times, LLM cost |
| `data/pipeline/{dam}/{run}/log.jsonl` | every tool call with the files it wrote and their hashes |
| `data/pipeline/{dam}/{run}/stage/` | where modules write during a recomputation; failed runs stay here |
| `data/pipeline/{dam}/state.json` | processed scenes, baselines, last published package |

## For the owners of other modules

The dam description needs `reservoir_outline`: a GeoJSON file next to it with the reservoir
polygon at full level (WGS84), for example from OpenStreetMap or the Global Dam Watch reservoir
polygons. Without it `watch` refuses the dam.

The pipeline calls four tools (`tools.py`, class `ModuleTools`). Each tool writes its outputs under
the `stage` folder it is given, in the same layout as the data root, and reads shared inputs such as
the domain from `data_root`. That way a failed recomputation never overwrites a good plan.

| Tool | Module | Writes |
|---|---|---|
| `scenarios(dam, observation, data_root, stage) -> [scenario_id]` | `src/scenarios` | `stage/configs/scenarios/{dam}/{id}.yaml` |
| `hydro(dam, scenario_id, data_root, stage)` | `src/hydro` | `stage/data/runs/{dam}/{id}/` with the files from section 6 |
| `routing(dam, scenario_ids, data_root, stage)` | `src/routing` | `stage/data/plans/{dam}/` with edges, nodes, zones |
| `geodata(gdw_id, configs_dir, data_root) -> dam_id` | `src/geo` | `configs/dams/{dam}.yaml`, `data/domains/{dam}/` |

`observation` is the measured reservoir state from the new scene (area, scene, date), or `None` when
a dam is onboarded. The quality checks need two fields in `run_meta.json` that section 6 does not have
yet: `volume_budget_m3` (initial, final, inflow, outflow) and `reservoir_level_m`. Without them the
volume and level checks report "not available" and the run waits for a human. The proposals are in
`research/notes/update_pipeline_contracts.md`.

## Parameters

In `configs/params.yaml` under `pipeline`. Set on 28.11.2026 from a year of Salto scenes
(`research/notes/salto_reservoir_survey.md`, reproduced by `notebooks/salto_reservoir_survey.py`):
change threshold 7.5 %, confirmed by 2 scenes in a row, 97 % of the reservoir cloud-free, 50 m margin
around the outline, 500 m of shore for the water threshold. For a new dam, run `measure` over a year
first and check the scatter.

Still `null`: `qa.reservoir_area_rel_max`, `qa.level_excess_max_m` and `qa.volume_balance_rel_max`.
They need runs of the flood model; the last one belongs to its owner.
