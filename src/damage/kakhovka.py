"""Kakhovka dam breach 2023, HINDCAST: the version 3 method against REACH counts per settlement.

    set -a; . ./.env; set +a
    PYTHONPATH=src .venv/bin/python -m damage.kakhovka fetch --root data/damage/kakhovka
    PYTHONPATH=src .venv/bin/python -m damage.kakhovka run --root data/damage/kakhovka

Right bank only. The results file holds aggregates per settlement, nothing per building
(docs/06_ethics_and_security.md). Protocol: configs/damage_protocol_kakhovka.yaml.
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import requests
from pyproj import Transformer
from rasterio.enums import Resampling
from rasterio.transform import from_origin, xy
from rasterio.warp import reproject
from scipy.spatial import cKDTree
from scipy.stats import spearmanr
from shapely.geometry import shape

from . import osm
from .__main__ import load_protocol, read_s1, read_s2
from .assess import building_flags, grow
from .detect import combine, median_indices, ndvi, ndwi, s1_flags, s2_flags_from_indices
from .sentinel import Client, grid, request_body
from .terrain import DEM_URL, dem_on_grid, dem_tile_names, height_above_waterway

WORLDCOVER_URL = ("/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
                  "ESA_WorldCover_10m_2021_v200_{tile}_Map.tif")
MS_LINKS = "https://minedbuildings.z5.web.core.windows.net/global-buildings/dataset-links.csv"
BUILT_UP = 50


def quadkey(lat: float, lon: float, zoom: int) -> str:
    n = 2 ** zoom
    x = int((lon + 180) / 360 * n)
    s = math.sin(math.radians(lat))
    y = int((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n)
    return "".join(str(((x >> (i - 1)) & 1) + 2 * ((y >> (i - 1)) & 1)) for i in range(zoom, 0, -1))


def right_bank(lat: float, lon: float, line) -> bool:
    """North-west of the line from line[0] to line[1] (both lat, lon)."""
    (la0, lo0), (la1, lo1) = line
    return (lo1 - lo0) * (lat - la0) - (la1 - la0) * (lon - lo0) < 0


def choose_controls(places: gpd.GeoDataFrame, rivers: gpd.GeoDataFrame, proto: dict) -> dict:
    """Control settlements by the rule in the protocol."""
    c, epsg = proto["controls"], int(proto["event"]["utm_epsg"])
    lon0, lat0, lon1, lat1 = c["box"]
    named = proto["settlements"]
    cand = places[places["place"].isin(["village", "town"])].copy()
    cand = cand[cand.geometry.x.between(lon0, lon1) & cand.geometry.y.between(lat0, lat1)]
    cand = cand[[right_bank(p.y, p.x, c["right_bank_line"]) for p in cand.geometry]]
    utm = cand.to_crs(epsg)
    river_line = rivers.to_crs(epsg).union_all()
    cand = cand[utm.distance(river_line).to_numpy() > c["min_river_km"] * 1000]
    targets = gpd.GeoSeries(gpd.points_from_xy([v[1] for k, v in named.items() if isinstance(v, list)],
                                               [v[0] for k, v in named.items() if isinstance(v, list)]),
                            crs=4326).to_crs(epsg)
    d = cand.to_crs(epsg).geometry.apply(lambda p: targets.distance(p).min())
    cand = cand.assign(dist=d.to_numpy()).sort_values("dist").head(int(c["count"]))
    return {f"control {r['name']}": [round(r.geometry.y, 4), round(r.geometry.x, 4)] for _, r in cand.iterrows()}


def box_grid(lat: float, lon: float, half_km: float, proto: dict):
    epsg = int(proto["event"]["utm_epsg"])
    x, y = Transformer.from_crs(4326, epsg, always_xy=True).transform(lon, lat)
    h = half_km * 1000
    bounds, w, hgt = grid((x - h, y - h, x + h, y + h), float(proto["scenes"]["resolution_m"]), pad_m=0)
    transform = from_origin(bounds[0], bounds[3], float(proto["scenes"]["resolution_m"]),
                            float(proto["scenes"]["resolution_m"]))
    lon_lat = Transformer.from_crs(epsg, 4326, always_xy=True)
    lo0, la0 = lon_lat.transform(bounds[0], bounds[1])
    lo1, la1 = lon_lat.transform(bounds[2], bounds[3])
    return epsg, bounds, w, hgt, transform, (lo0, la0, lo1, la1)


def slug(name: str) -> str:
    return name.lower().replace(" ", "_")


def all_sites(root: Path, proto: dict) -> dict:
    sites = {k: v for k, v in proto["settlements"].items() if isinstance(v, list)}
    ctrl = root / "controls.json"
    if ctrl.exists():
        sites.update(json.loads(ctrl.read_text()))
    return sites


def cmd_fetch(args) -> int:
    root, proto = Path(args.root), load_protocol(args.protocol)
    box = proto["controls"]["box"]
    osm.fetch(box, root / "osm" / "places.json", what="places")
    osm.fetch(box, root / "osm" / "rivers.json", what="rivers")
    controls = choose_controls(osm.places(root / "osm" / "places.json"), osm.waterways(root / "osm" / "rivers.json"), proto)
    (root / "controls.json").write_text(json.dumps(controls, indent=1, ensure_ascii=False))
    client = Client()
    s2, s1 = proto["scenes"]["s2"], proto["scenes"]["s1"]
    post_dates: dict = {}
    for name, (lat, lon) in all_sites(root, proto).items():
        epsg, bounds, w, h, _, (lo0, la0, lo1, la1) = box_grid(lat, lon, proto["settlements"]["box_km"], proto)
        sd = root / "sentinel" / slug(name)
        for d in sorted(set(s2["pre_composite"]) | {s2["pre"]}):
            client.fetch(request_body("s2", str(d), bounds, epsg, w, h), sd / f"s2_{d}.tif")
        post_dates[name] = None
        for d in s2["post_candidates"]:                      # first date clear with data over the box
            path = client.fetch(request_body("s2", str(d), bounds, epsg, w, h), sd / f"s2_{d}.tif")
            share = float(read_s2(path)[1].mean())
            if share >= float(s2["post_min_clear"]):
                post_dates[name] = {"date": str(d), "clear_share": round(share, 4)}
                break
        for pair in s1:
            direction = pair["track"].split("-")[0]
            for key in ("pre", "post"):
                client.fetch(request_body("s1", str(pair[key]), bounds, epsg, w, h, direction),
                             sd / f"s1_{pair['track']}_{pair[key]}.tif")
        osm.fetch([lo0 - 0.02, la0 - 0.02, lo1 + 0.02, la1 + 0.02], root / "osm" / f"{slug(name)}_waterways.json",
                  what="waterways")
        for tile in dem_tile_names((lo0, la0, lo1, la1)):
            path = root.parent / "dem" / f"{tile}.tif"
            if not path.exists():
                r = requests.get(DEM_URL.format(name=tile), timeout=600)
                r.raise_for_status()
                path.write_bytes(r.content)
        print(f"{name}: {w} x {h} pixels, after the breach: {post_dates[name]}")
    (root / "post_dates.json").write_text(json.dumps(post_dates, indent=1, ensure_ascii=False))
    # Microsoft footprints: only tiles of real size (the tile over Kherson is nearly empty).
    links = root / "msb" / "dataset-links.csv"
    if not links.exists():
        links.parent.mkdir(parents=True, exist_ok=True)
        links.write_bytes(requests.get(MS_LINKS, timeout=300).content)
    import csv
    rows = {r["QuadKey"]: r for r in csv.DictReader(links.open()) if r["Location"] == "Ukraine"}
    zoom = len(next(iter(rows)))
    for name, (lat, lon) in all_sites(root, proto).items():
        r = rows.get(quadkey(lat, lon, zoom))
        if r:
            out = root / "msb" / f"{r['QuadKey']}.csv.gz"
            if not out.exists():
                out.write_bytes(requests.get(r["Url"], timeout=600).content)
    return 0


def worldcover_on_grid(transform, shape_, crs, lonlat_bounds) -> np.ndarray:
    lo0, la0, lo1, la1 = lonlat_bounds
    out = np.zeros(shape_, np.uint8)
    tiles = sorted({f"N{int(math.floor(la / 3) * 3):02d}E{int(math.floor(lo / 3) * 3):03d}"
                    for la in (la0, la1) for lo in (lo0, lo1)})
    for t in tiles:
        part = np.zeros(shape_, np.uint8)
        with rasterio.open(WORLDCOVER_URL.format(tile=t)) as src:
            reproject(rasterio.band(src, 1), part, dst_transform=transform, dst_crs=crs, dst_nodata=0,
                      resampling=Resampling.nearest)
        out = np.where(out == 0, part, out)
    return out


def footprints(root: Path, lonlat_bounds) -> gpd.GeoDataFrame:
    lo0, la0, lo1, la1 = lonlat_bounds
    geoms = []
    for f in sorted((root / "msb").glob("*.csv.gz")):
        if f.stat().st_size < 100_000:
            continue
        with gzip.open(f, "rt") as fh:
            for line in fh:
                g = shape(json.loads(line)["geometry"])
                x, y = g.centroid.x, g.centroid.y
                if lo0 <= x <= lo1 and la0 <= y <= la1:
                    geoms.append(g)
    return gpd.GeoDataFrame(geometry=geoms, crs=4326)


def assess_site(root: Path, name: str, lat: float, lon: float, proto: dict, place_tree, place_names) -> dict:
    epsg, bounds, w, h, transform, lonlat = box_grid(lat, lon, proto["settlements"]["box_km"], proto)
    sd = root / "sentinel" / slug(name)
    s2, rules = proto["scenes"]["s2"], proto["rules"]
    scenes = []
    for d in s2["pre_composite"]:
        b, v, t, _ = read_s2(sd / f"s2_{d}.tif")
        if t != transform:
            raise ValueError(f"{name}: s2_{d} is not on the expected grid")
        scenes.append((b, v))
    chosen = json.loads((root / "post_dates.json").read_text()).get(name)
    if not chosen:
        raise ValueError(f"{name}: no Sentinel-2 date after the breach is clear enough over the box")
    post, v1, _, _ = read_s2(sd / f"s2_{chosen['date']}.tif")
    ndvi0, ndwi0, v0 = median_indices(scenes)
    flags = s2_flags_from_indices(ndvi0, ndvi(post["B04"], post["B08"]), ndwi0, ndwi(post["B03"], post["B08"]),
                                  v0 & v1, rules)
    for k in ("s1_darkening_db", "s1_brightening_db"):
        flags[k] = np.zeros_like(v1)
    for pair in proto["scenes"]["s1"]:
        a, va, _ = read_s1(sd / f"s1_{pair['track']}_{pair['pre']}.tif")
        b, vb, _ = read_s1(sd / f"s1_{pair['track']}_{pair['post']}.tif")
        f = s1_flags(a, b, va & vb, rules)
        for k in f:
            flags[k] |= f[k]
    dem = dem_on_grid([root.parent / "dem" / f"{n}.tif" for n in dem_tile_names(lonlat)], transform, v1.shape,
                      f"EPSG:{epsg}")
    lines = osm.waterways(root / "osm" / f"{slug(name)}_waterways.json").to_crs(epsg).geometry
    low = np.nan_to_num(height_above_waterway(dem, transform, lines), nan=0.0) <= float(proto["terrain"]["hand_max_m"])
    for k in flags:
        flags[k] &= low

    # Pixels of this settlement: nearest place node is this one, within assign_km.
    rr, cc = np.mgrid[0:h, 0:w]
    xs, ys = xy(transform, rr.ravel(), cc.ravel())
    dist, idx = place_tree.query(np.column_stack([xs, ys]))
    own = place_names == name
    mine = (own[idx] & (dist <= proto["settlements"]["assign_km"] * 1000)).reshape(h, w)
    built = (worldcover_on_grid(transform, (h, w), f"EPSG:{epsg}", lonlat) == BUILT_UP) & mine
    ring = int(round(proto["exposure"]["ring_m"] / proto["scenes"]["resolution_m"]))
    px_m2 = float(proto["scenes"]["resolution_m"]) ** 2
    out = {"built_up_ha": round(built.sum() * px_m2 / 1e4, 2), "valid_share_s2": round(float((v0 & v1)[mine].mean()), 4),
           "s2_after": chosen["date"], "signals": {}}
    fp = footprints(root, lonlat)
    if len(fp):
        fp = fp.to_crs(epsg)
        fp = fp[fp.area >= 20]
        cent = fp.representative_point()
        _, fidx = place_tree.query(np.column_stack([cent.x, cent.y]))
        fd = np.hypot(cent.x.to_numpy() - place_tree.data[fidx, 0], cent.y.to_numpy() - place_tree.data[fidx, 1])
        fp = fp[own[fidx] & (fd <= proto["settlements"]["assign_km"] * 1000)]
    for sig, names in proto["assessment"]["signals"].items():
        hit = grow(combine(flags, names), ring) & built
        rec = {"flagged_built_up_ha": round(hit.sum() * px_m2 / 1e4, 2),
               "flagged_share": round(float(hit.sum() / built.sum()), 4) if built.any() else None}
        if len(fp):
            rec["footprints"] = int(len(fp))
            rec["footprints_flagged"] = int(building_flags(fp, combine(flags, names), transform,
                                                           float(proto["exposure"]["ring_m"])).sum())
        out["signals"][sig] = rec
    return out


def cmd_run(args) -> int:
    root, proto = Path(args.root), load_protocol(args.protocol)
    epsg = int(proto["event"]["utm_epsg"])
    places = osm.places(root / "osm" / "places.json").to_crs(epsg)
    sites = all_sites(root, proto)
    # The seven settlements and the controls replace their own OSM nodes, so assignment uses their names.
    pts = [(p.x, p.y) for p in places.geometry]
    names = list(places["name"])
    to_utm = Transformer.from_crs(4326, epsg, always_xy=True)
    for name, (lat, lon) in sites.items():
        x, y = to_utm.transform(lon, lat)
        d = [math.hypot(x - px, y - py) for px, py in pts]
        if d and min(d) < 300:            # the same node in OSM: rename it
            names[int(np.argmin(d))] = name
        else:
            pts.append((x, y))
            names.append(name)
    tree, names = cKDTree(np.asarray(pts)), np.asarray(names, object)
    result = {"protocol": str(args.protocol), "event": proto["event"]["name"], "reference": proto["reference"]["source"],
              "settlements": {}, "controls": {}}
    for name, (lat, lon) in sites.items():
        r = assess_site(root, name, lat, lon, proto, tree, names)
        (result["controls"] if name.startswith("control ") else result["settlements"])[name] = r
        s = r["signals"]["sentinel2"]
        print(f"{name:28s} built-up {r['built_up_ha']:7.1f} ha  S2 flagged {s['flagged_built_up_ha']:6.1f} ha"
              f" ({s['flagged_share']})  footprints {s.get('footprints_flagged', '-')}/{s.get('footprints', '-')}")
    counts = proto["reference"]["counts"]
    result["comparison"] = {}
    for sig in proto["assessment"]["signals"]:
        ours = [result["settlements"][k]["signals"][sig]["flagged_built_up_ha"] for k in counts]
        ref = [counts[k] for k in counts]
        rho, p = spearmanr(ref, ours)
        per = {k: round(o * 1e4 / c, 1) for k, o, c in zip(counts, ours, ref)}
        ctrl = [v["signals"][sig] for v in result["controls"].values()]
        ctrl_built = sum(v["built_up_ha"] for v in result["controls"].values())
        sett_built = sum(v["built_up_ha"] for v in result["settlements"].values())
        result["comparison"][sig] = {
            "spearman_rho": round(float(rho), 4), "spearman_p": round(float(p), 4),
            "flagged_built_up_ha_total": round(sum(ours), 2), "reference_total": int(sum(ref)),
            "m2_per_reach_building": per,
            "m2_per_reach_building_median": round(float(np.median(list(per.values()))), 1),
            "flagged_share_settlements": round(sum(ours) / sett_built, 4) if sett_built else None,
            "flagged_share_controls": round(sum(c["flagged_built_up_ha"] for c in ctrl) / ctrl_built, 4) if ctrl_built else None,
        }
        c = result["comparison"][sig]
        print(f"{sig:10s} Spearman {c['spearman_rho']} (p {c['spearman_p']})  m2 per REACH building median "
              f"{c['m2_per_reach_building_median']}  flagged share settlements {c['flagged_share_settlements']} "
              f"controls {c['flagged_share_controls']}")
    out = root / "results" / "kakhovka_v3r2"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(result, indent=1, ensure_ascii=False))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="damage.kakhovka")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("fetch", "run"):
        s = sub.add_parser(name)
        s.add_argument("--root", type=Path, required=True)
        s.add_argument("--protocol", type=Path, default=Path("configs/damage_protocol_kakhovka.yaml"))
    args = ap.parse_args(argv)
    try:
        return {"fetch": cmd_fetch, "run": cmd_run}[args.cmd](args)
    except (FileNotFoundError, ValueError, RuntimeError, requests.HTTPError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
