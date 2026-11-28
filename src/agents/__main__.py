"""Command line for the update pipeline. Run from the repository root:

    PYTHONPATH=src python -m agents scenes --bbox 13.019 42.223 13.130 42.294 --sensor s2 --since 2026-11-01
    PYTHONPATH=src python -m agents measure --dam salto --since 2026-09-01 --csv data/survey.csv
    PYTHONPATH=src python -m agents watch --dam salto --since 2026-11-01
    PYTHONPATH=src python -m agents approve --dam salto --run 20261128T120000Z_s2 --reviewer NAME
    PYTHONPATH=src python -m agents onboard --gdw-id 1234

`measure` and `watch` need SH_CLIENT_ID and SH_CLIENT_SECRET in the environment, for example
`set -a; . ./.env; set +a` before the command. Run it on a schedule (cron) to follow new scenes.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .dams import DamNotAllowed, load_dam, read_outline
from .params import ParameterNotSet, load_params, require
from .pipeline import Context, Pipeline
from .scenes import search_scenes
from .sentinelhub import CredentialsMissing, SentinelHubFetcher
from .survey import measure, summarise, write_csv
from .tools import ToolUnavailable, UnbuiltModules

REPO = Path(__file__).resolve().parents[2]


def _commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _pipeline(fetch=None) -> Pipeline:
    params = load_params(REPO / "configs" / "params.yaml")
    ctx = Context(configs_dir=REPO / "configs", data_root=REPO / "data", params=params,
                  tools=UnbuiltModules(), fetch=fetch, code_commit=_commit())
    return Pipeline(ctx)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agents", description="BreachClock update pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scenes", help="list Sentinel scenes over a dam or a box (no account needed)")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--dam")
    g.add_argument("--bbox", nargs=4, type=float, metavar=("LON_MIN", "LAT_MIN", "LON_MAX", "LAT_MAX"))
    s.add_argument("--sensor", choices=["s2", "s1"], default="s2")
    s.add_argument("--since", required=True)
    s.add_argument("--until")

    m = sub.add_parser("measure", help="reservoir area on every scene of a period, changes nothing")
    g = m.add_mutually_exclusive_group(required=True)
    g.add_argument("--dam")
    g.add_argument("--bbox", nargs=4, type=float, metavar=("LON_MIN", "LAT_MIN", "LON_MAX", "LAT_MAX"))
    m.add_argument("--sensor", nargs="+", choices=["s2", "s1"], default=["s2", "s1"])
    m.add_argument("--since", required=True)
    m.add_argument("--until")
    m.add_argument("--csv", type=Path, help="also write the rows to this CSV file")
    m.add_argument("--save-dir", type=Path, help="keep each scene's water index here (under data/)")
    m.add_argument("--outline", type=Path, help="reservoir outline (GeoJSON) for a --bbox survey")

    w = sub.add_parser("watch", help="process all new scenes over a dam")
    w.add_argument("--dam", required=True)
    w.add_argument("--sensor", nargs="+", choices=["s2", "s1"], default=["s2", "s1"])
    w.add_argument("--since")

    a = sub.add_parser("approve", help="publish a run that waits for review")
    a.add_argument("--dam", required=True)
    a.add_argument("--run", required=True)
    a.add_argument("--reviewer", required=True)

    o = sub.add_parser("onboard", help="add a new dam from its Global Dam Watch id")
    o.add_argument("--gdw-id", type=int, required=True)

    args = ap.parse_args(argv)
    try:
        return _run(args)
    except (CredentialsMissing, ParameterNotSet, DamNotAllowed, ToolUnavailable, ValueError,
            FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _run(args) -> int:
    if args.cmd == "scenes":
        bbox = args.bbox or load_dam(args.dam, REPO / "configs").reservoir_bbox
        for sc in search_scenes(bbox, args.sensor, args.since, args.until or "2100-01-01"):
            print(sc.acquired_at, sc.scene_id, sc.orbit_state or "")
        return 0
    if args.cmd == "measure":
        params = load_params(REPO / "configs" / "params.yaml")
        if args.dam:
            d = load_dam(args.dam, REPO / "configs")
            bbox, outline = d.reservoir_bbox, d.reservoir_outline
        else:
            bbox, outline = args.bbox, read_outline(str(args.outline.resolve()), None) if args.outline else None
        zone_kw = {}
        if outline is not None:
            zone_kw = {"outline": outline, "buffer_m": require(params, "water_mask.zone_buffer_m"),
                       "shore_m": require(params, "water_mask.shore_m")}
        fetch = SentinelHubFetcher.from_env(params["water_mask"]["resolution_m"])
        rows = measure(bbox, args.sensor, args.since, args.until or "2100-01-01", fetch,
                       save_dir=args.save_dir, **zone_kw)
        for r in rows:
            print(r["acquired_at"], r["baseline_key"], f"valid={r['valid_fraction']}",
                  f"area_km2={r['area_km2']}", r["error"] or "", flush=True)
        print(json.dumps(summarise(rows), indent=1))
        if args.csv:
            write_csv(rows, args.csv)
        return 0
    if args.cmd == "watch":
        load_dam(args.dam, REPO / "configs")  # report a missing or refused dam before credentials
        pipe = _pipeline()
        pipe.ctx.fetch = SentinelHubFetcher.from_env(pipe.ctx.params["water_mask"]["resolution_m"])
        records = pipe.watch(args.dam, sensors=args.sensor, start=args.since)
    elif args.cmd == "approve":
        records = [_pipeline().approve(args.dam, args.run, args.reviewer)]
    else:
        records = [_pipeline().onboard(args.gdw_id)]
    for r in records:
        print(json.dumps({k: r.get(k) for k in ("run_id", "outcome", "reason")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
