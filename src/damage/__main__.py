"""Damage assessment from Sentinel scenes, checked against Copernicus EMS grading.

    set -a; . ./.env; set +a
    PYTHONPATH=src .venv/bin/python -m damage fetch --root data/damage/poland
    PYTHONPATH=src .venv/bin/python -m damage run --root data/damage/poland

`fetch` downloads the reference activation record, Sentinel-1 and Sentinel-2 for every graded area
and OpenStreetMap buildings. The grading products themselves are downloaded once by hand into
ROOT/cems/ (see src/damage/README.md). `run` changes nothing outside ROOT/results.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import requests
import yaml

from . import cems, osm
from .assess import building_flags, label_units
from .detect import combine, median_indices, ndvi, ndwi, s1_flags, s2_flags, s2_flags_from_indices
from .sentinel import S2_BANDS, Client, grid, request_body
from .terrain import DEM_URL, dem_on_grid, dem_tile_names, height_above_waterway
from .validate import blocks, by_grade, scores


def load_protocol(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text())


def scene_paths(root: Path, aoi: int, proto: dict) -> dict:
    sdir = root / "sentinel"
    s2 = proto["scenes"]["s2"]
    out = {"s2_pre": sdir / f"aoi{aoi}_s2_{s2['pre']}.tif", "s2_post": sdir / f"aoi{aoi}_s2_{s2['post']}.tif",
           "s2_pre_composite": [sdir / f"aoi{aoi}_s2_{d}.tif" for d in s2.get("pre_composite", [])],
           "s1": [], "waterways": root / "osm" / f"aoi{aoi}_waterways.json"}
    for pair in proto["scenes"]["s1"]:
        t = pair["track"]
        out["s1"].append({"track": t, "pre": sdir / f"aoi{aoi}_s1_{t}_{pair['pre']}.tif",
                          "post": sdir / f"aoi{aoi}_s1_{t}_{pair['post']}.tif"})
    return out


def area_grid(ref: cems.Reference, proto: dict):
    epsg = int(proto["event"]["utm_epsg"])
    bounds = ref.area.to_crs(epsg).total_bounds
    return epsg, grid(bounds, float(proto["scenes"]["resolution_m"]))


def cmd_fetch(args) -> int:
    root, proto = Path(args.root), load_protocol(args.protocol)
    act_path = root / "cems" / "activation.json"
    if not act_path.exists():
        code = proto["event"]["name"].split("(")[-1].rstrip(")")
        r = requests.get(cems.ACTIVATION_URL.format(code=code), timeout=60)
        r.raise_for_status()
        act_path.parent.mkdir(parents=True, exist_ok=True)
        act_path.write_text(r.text)
    activation = cems.read_activation(act_path)
    client = Client()
    for aoi in proto["reference"]["aois"]:
        ref = cems.load_reference(root / "cems", aoi, activation, proto["reference"]["prefer_monitoring"])
        epsg, (bounds, w, h) = area_grid(ref, proto)
        paths = scene_paths(root, aoi, proto)
        s2 = proto["scenes"]["s2"]
        for key, date in (("s2_pre", s2["pre"]), ("s2_post", s2["post"])):
            client.fetch(request_body("s2", str(date), bounds, epsg, w, h), paths[key])
        for date, path in zip(s2.get("pre_composite", []), paths["s2_pre_composite"]):
            client.fetch(request_body("s2", str(date), bounds, epsg, w, h), path)
        for pair in paths["s1"]:
            direction = pair["track"].split("-")[0]
            for key in ("pre", "post"):
                date = pair[key].stem.rsplit("_", 1)[-1]
                client.fetch(request_body("s1", date, bounds, epsg, w, h, direction), pair[key])
        lon0, lat0, lon1, lat1 = ref.area.total_bounds
        osm.fetch([lon0 - 0.002, lat0 - 0.002, lon1 + 0.002, lat1 + 0.002], root / "osm" / f"aoi{aoi}_buildings.json")
        if "terrain" in proto:
            for name in dem_tile_names(ref.area.total_bounds):
                tile = root.parent / "dem" / f"{name}.tif"
                if not tile.exists():
                    r = requests.get(DEM_URL.format(name=name), timeout=600)
                    r.raise_for_status()
                    tile.parent.mkdir(parents=True, exist_ok=True)
                    tile.write_bytes(r.content)
            osm.fetch([lon0 - 0.02, lat0 - 0.02, lon1 + 0.02, lat1 + 0.02], paths["waterways"], what="waterways")
        print(f"AOI {aoi} {ref.name}: {w} x {h} pixels, product {ref.product}")
    return 0


def read_s2(path: Path):
    with rasterio.open(path) as ds:
        raw = ds.read()
        valid = raw[len(S2_BANDS)] == 1          # mask band, written as 0 or 1
        a = raw[:len(S2_BANDS)].astype(np.float32) / 10000.0
        return {b: a[i] for i, b in enumerate(S2_BANDS)}, valid, ds.transform, ds.crs


def read_s1(path: Path):
    with rasterio.open(path) as ds:
        a = ds.read()
        return a[0].astype(np.float32), a[2] > 0.5, ds.transform


def assess_area(root: Path, aoi: int, proto: dict, activation: dict) -> tuple[dict, gpd.GeoDataFrame]:
    ref = cems.load_reference(root / "cems", aoi, activation, proto["reference"]["prefer_monitoring"])
    epsg = int(proto["event"]["utm_epsg"])
    paths = scene_paths(root, aoi, proto)
    rules, bcfg, acfg = proto["rules"], proto["buildings"], proto["assessment"]

    pre, v0, transform, _ = read_s2(paths["s2_pre"])
    post, v1, t1, _ = read_s2(paths["s2_post"])
    if t1 != transform:
        raise ValueError(f"AOI {aoi}: Sentinel-2 scenes are not on one grid")
    if paths["s2_pre_composite"]:
        scenes = []
        for path in paths["s2_pre_composite"]:
            b, v, t, _ = read_s2(path)
            if t != transform:
                raise ValueError(f"AOI {aoi}: {path.name} is not on the grid of the other scenes")
            scenes.append((b, v))
        ndvi0, ndwi0, v0 = median_indices(scenes)
        flags = s2_flags_from_indices(ndvi0, ndvi(post["B04"], post["B08"]), ndwi0, ndwi(post["B03"], post["B08"]),
                                      v0 & v1, rules)
    else:
        flags = s2_flags(pre, post, v0 & v1, rules)
    s1_any = {"s1_darkening_db": np.zeros_like(v0), "s1_brightening_db": np.zeros_like(v0)}
    per_track = {}
    for pair in paths["s1"]:
        a, va, ta = read_s1(pair["pre"])
        b, vb, tb = read_s1(pair["post"])
        if ta != transform or tb != transform:
            raise ValueError(f"AOI {aoi}: Sentinel-1 {pair['track']} is not on the Sentinel-2 grid")
        f = s1_flags(a, b, va & vb, rules)
        per_track[pair["track"]] = f
        for k in s1_any:
            s1_any[k] |= f[k]
    flags.update(s1_any)
    for track, f in per_track.items():
        for k, v in f.items():
            flags[f"{k}@{track}"] = v
    low_share = None
    if "terrain" in proto:
        tiles = [root.parent / "dem" / f"{n}.tif" for n in dem_tile_names(ref.area.total_bounds)]
        dem = dem_on_grid(tiles, transform, v0.shape, f"EPSG:{epsg}")
        lines = osm.waterways(paths["waterways"]).to_crs(epsg).geometry
        hand = height_above_waterway(dem, transform, lines)
        low = np.nan_to_num(hand, nan=0.0) <= float(proto["terrain"]["hand_max_m"])
        for k in flags:
            flags[k] = flags[k] & low
        flags["terrain_only_baseline"] = low
        low_share = round(float(low.mean()), 4)

    area = ref.area.to_crs(epsg)
    poly = area.union_all()
    b = osm.buildings(root / "osm" / f"aoi{aoi}_buildings.json").to_crs(epsg)
    b = b[b.area >= float(bcfg["min_area_m2"])]
    b = b[b.representative_point().within(poly)]
    pts = ref.points.to_crs(epsg)
    pts = pts[pts.within(poly.buffer(float(bcfg["match_m"])))]
    units = label_units(b, pts, float(bcfg["match_m"]))

    signals = dict(acfg["signals"])
    for k in flags:
        signals.setdefault(k, [k])
    centre = units.representative_point()
    result = {"aoi": aoi, "name": ref.name, "product": ref.product, "image": ref.image,
              "buildings_osm": int((units["source"] == "osm").sum()),
              "reference_points": int(len(pts)),
              "reference_only_units": int((units["source"] == "reference_only").sum()),
              "valid_share_s2": round(float((v0 & v1).mean()), 4), "low_lying_share": low_share,
              "signals": {}}
    for name, names in signals.items():
        pred = building_flags(units, combine(flags, names), transform, float(acfg["ring_m"]))
        units[name] = pred
        result["signals"][name] = {
            "rules": names,
            "building": scores(units["affected"].to_numpy(), pred),
            "severe_POD": scores(units["grade"].isin(proto["reference"]["severe_grades"]).to_numpy(), pred)["POD"],
            "by_grade": by_grade(units["grade"].to_numpy(), pred),
            "block": blocks(centre.x, centre.y, units["affected"].to_numpy(), pred, float(proto["metrics"]["block_m"])),
        }
    units["aoi"] = aoi
    return result, units


def pooled(results: list[dict], units: gpd.GeoDataFrame, proto: dict) -> dict:
    out = {}
    centre = units.representative_point()
    for name in results[0]["signals"]:
        pred = units[name].to_numpy(bool)
        out[name] = {"building": scores(units["affected"].to_numpy(), pred),
                     "severe_POD": scores(units["grade"].isin(proto["reference"]["severe_grades"]).to_numpy(), pred)["POD"],
                     "by_grade": by_grade(units["grade"].to_numpy(), pred),
                     "block": blocks(centre.x, centre.y, units["affected"].to_numpy(), pred,
                                     float(proto["metrics"]["block_m"]))}
    return out


def cmd_run(args) -> int:
    root, proto = Path(args.root), load_protocol(args.protocol)
    activation = cems.read_activation(root / "cems" / "activation.json")
    out = root / "results" / f"v{proto.get('version', 1)}"
    out.mkdir(parents=True, exist_ok=True)
    results, all_units = [], []
    for aoi in proto["reference"]["aois"]:
        r, u = assess_area(root, aoi, proto, activation)
        results.append(r)
        all_units.append(u)
        c = r["signals"]["combined"]["building"]
        print(f"AOI {aoi:2d} {r['name']:22s} buildings {r['buildings_osm']:5d} affected {c['reference_affected']:4d} "
              f"POD {c['POD']} FAR {c['FAR']} CSI {c['CSI']}")
    units = gpd.GeoDataFrame(pd.concat(all_units, ignore_index=True), crs=all_units[0].crs)
    summary = {"protocol": str(args.protocol), "protocol_version": proto.get("version", 1), "areas": results,
               "pooled": pooled(results, units, proto)}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    units.to_file(out / "buildings.gpkg", driver="GPKG")
    p = summary["pooled"]["combined"]["building"]
    print(f"all areas: units {p['n']} affected {p['reference_affected']} POD {p['POD']} FAR {p['FAR']} CSI {p['CSI']}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="damage")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("fetch", "run"):
        s = sub.add_parser(name)
        s.add_argument("--root", type=Path, required=True)
        s.add_argument("--protocol", type=Path, default=Path("configs/damage_protocol.yaml"))
    args = ap.parse_args(argv)
    try:
        return {"fetch": cmd_fetch, "run": cmd_run}[args.cmd](args)
    except (FileNotFoundError, ValueError, RuntimeError, requests.HTTPError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
