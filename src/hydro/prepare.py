"""Prepare a dam case for `hydro.simulate`: domain, flow path, river network and sub-grid channel, reservoir as a 2D basin
or a level pool, the two spin-up stages, and the inputs of one breach run with the sub-grid pixels.

The order for one dam (see `prepare_dam` and `build_case`):

    configure(cache_dir, gdw_table)              where caches go, the Global Dam Watch v1.0 barrier table
    dam_config(gid, kind=..., crest_m=...)       attributes of the dam and the general rules of the batch
    prepare_dam(gid)                             domain, grid, spin-ups (downloads GLO-90, GLO-30 and WorldCover once)
    case = build_case(gid, "N", bp_keywords)     inputs of one run, cropped to the active cells
    result = run_case(case)                      hydro.simulate, outputs pasted back on the full grid

Data: Copernicus DEM GLO-90 / GLO-30 and ESA WorldCover 2021 from Microsoft Planetary Computer (`sources.py`), the
Global Dam Watch v1.0 table (CC BY 4.0, downloaded once by the user), OpenStreetMap rivers from the Overpass API for the
lowland rule. No credentials are used.

General rules (the same for every dam, nothing fitted to a reference): path of PATH_KM km, domain LAT_KM km to each side
of the path (LAT_KM_LOW on lowland rivers below 0.5 m/km), at most rem_max above the path (gorge rule: raised until the
peak estimate fits the valley), permanent water carved by CARVE_M, open boundary on the last 0.5 km, Manning n per
WorldCover class (the CEMS EMSN189 table for the run), mean river flow from GDW for the spin-up.

Three generic rules added for a lowland river that reaches the sea (switched on per dam with RULES, off by default, so
the EU batch is reproduced as it was run):
  * lowland_osm_path: when the D8 path is flatter than SLOPE_LOWLAND m/km, it is replaced by the OpenStreetMap river
    centreline (DEM water surfaces are flat, D8 is undefined there);
  * dem_sea_level_zero: Copernicus DEM stores sea-level water as 0 m, which the reader maps to no-data; for DEM reads
    no-data becomes 0 m instead of being filled with the window maximum;
  * coast_extension: when the river reaches its mouth within PATH_KM + COAST_EXT_KM, the domain runs to the mouth, and an
    open boundary on sea-level water (minimum water surface <= 0.5 m) is held at 0 m.
"""
from __future__ import annotations

import json
import math
import time
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
if not hasattr(np, "in1d"):          # pysheds.accumulation still calls np.in1d (removed in NumPy 2)
    np.in1d = lambda a, b, **k: np.isin(a, b, **k)

CACHE = Path("flood_cache")
GDW_TXT = Path("GDW_barriers_v1_0.txt")
DAMS = {}
RULES = dict(lowland_osm_path=False, dem_sea_level_zero=False, coast_extension=False)
COAST_EXT_KM = 30.0
INFO = {}
_GRID = {}
_LOWLAND = {}


def configure(cache_dir, gdw_table):
    """Set the cache directory and the path of the GDW v1.0 barrier table (GDW_barriers_v1_0.txt of the GDW shapefile)."""
    global CACHE, GDW_TXT
    CACHE = Path(cache_dir)
    CACHE.mkdir(parents=True, exist_ok=True)
    GDW_TXT = Path(gdw_table)


# ------------------------------------------------------------------------------------------------ Domain: flow path, reservoir, terrain on the 100 m grid
RES = 100.0
SUB = 4
MANNING = {10: 0.10, 20: 0.07, 30: 0.04, 40: 0.045, 50: 0.08, 60: 0.03, 80: 0.03, 90: 0.06, 95: 0.08, 100: 0.04}
DIRMAP = {64: (-1, 0), 128: (-1, 1), 1: (0, 1), 2: (1, 1), 4: (1, 0), 8: (1, -1), 16: (0, -1), 32: (-1, -1)}
CARVE_M = 3.0
INJ_KM = 0.5
DROP_M = 3.0
WET = 0.15
G = 9.81


def gdw_row(gid):
    """Attributes of one dam from the Global Dam Watch v1.0 barrier table (GDW_TXT), by GDW_ID."""
    df = pd.read_csv(GDW_TXT, low_memory=False)
    return df[df.GDW_ID == gid].iloc[0].to_dict()


def block(a, f=SUB, how="mean"):
    """Aggregate a 25 m raster to 100 m (f x f pixels): mean, min, share of WorldCover water (80) or built-up (50), mode."""
    H, W = (a.shape[0] // f) * f, (a.shape[1] // f) * f
    b = a[:H, :W].reshape(H // f, f, W // f, f)
    if how == "mean":
        return np.nanmean(b, axis=(1, 3))
    if how == "min":
        return np.nanmin(b, axis=(1, 3))
    if how == "frac80":
        return (b == 80).mean(axis=(1, 3))
    if how == "frac50":
        return (b == 50).mean(axis=(1, 3))
    if how == "mode":
        flat = b.transpose(0, 2, 1, 3).reshape(H // f, W // f, f * f).astype(int)
        out = np.zeros(flat.shape[:2], int)
        best = np.zeros(flat.shape[:2], int)
        for v in np.unique(flat):
            cnt = (flat == v).sum(-1)
            better = cnt > best
            out[better] = v
            best[better] = cnt[better]
        return out
    raise ValueError(how)


def _pysheds_fdir_d8(dem, transform, crs):
    """D8 flow directions with pysheds after filling pits, depressions and flats."""
    from pyproj import Proj
    from pysheds.grid import Grid as PGrid
    from pysheds.sview import Raster, ViewFinder
    vf = ViewFinder(affine=transform, shape=dem.shape, crs=Proj(crs.to_proj4()), nodata=np.float64(-9999))
    r = Raster(dem.astype(np.float64), viewfinder=vf)
    pg = PGrid.from_raster(r)
    filled = pg.resolve_flats(pg.fill_depressions(pg.fill_pits(r)))
    return np.asarray(pg.flowdir(filled))


def _trace_d8(fdir, i, j, max_m, res, dem=None):
    """Trace a D8 path from (i, j) for max_m metres. Where the direction is undefined (a flat left by pysheds, for
    example a wide river in the DEM), step to the lowest unvisited neighbour (when dem is given).
    """
    path, seen, L = [], set(), 0.0
    while 0 <= i < fdir.shape[0] and 0 <= j < fdir.shape[1] and (i, j) not in seen and L < max_m:
        seen.add((i, j))
        path.append((i, j))
        d = DIRMAP.get(int(fdir[i, j]))
        if dem is not None and (d is None or (i + d[0], j + d[1]) in seen):
            i0, j0 = path[0]
            best, key = None, None
            for dd in DIRMAP.values():
                ii, jj = i + dd[0], j + dd[1]
                if 0 <= ii < dem.shape[0] and 0 <= jj < dem.shape[1] and (ii, jj) not in seen:
                    k = (round(float(dem[ii, jj]), 1), -((ii - i0) ** 2 + (jj - j0) ** 2))
                    if key is None or k < key:
                        best, key = dd, k
            d = best
        if d is None:
            break
        L += res * (np.sqrt(2) if d[0] and d[1] else 1.0)
        i, j = i + d[0], j + d[1]
    return path


def _read_pc(collection, asset, grid, bbox, resampling):
    """Read a Planetary Computer collection onto grid (WorldCover: the 2021 map)."""
    from sources import search
    from sources import read_asset
    items = search(collection, bbox, "2000-01-01", "2030-01-01")
    if collection == "esa-worldcover":
        items = [it for it in items if "2021" in str(it.properties.get("start_datetime", it.id))] or items
    return read_asset(items, asset, grid, resampling=resampling)


def prepare_domain(gid, force=False):
    """First preparation of a dam: flow path, reservoir, terrain and domain on the 100 m UTM grid.
    Stage 1: coarse D8 path on GLO-90 at 100 m to find the window. Stage 2: GLO-30 and WorldCover at 25 m in the
    window, reservoir level (the most frequent elevation of flat pixels within 3 km of the dam), aggregation to 100 m
    (mean terrain, minimum on the flow path), D8 path from the reservoir for path_km, carved permanent water, the domain
    (cells within lat_km of the path, at most rem_max above it and below the reservoir level, connected to the path),
    open boundary on the last 0.5 km of the path, inflow cells below the dam. Cached as CACHE/prep_<gid>.npz.
    """
    from pyproj import Transformer
    from rasterio.enums import Resampling
    from scipy import ndimage as ndi

    from sources import make_grid, utm_crs
    cfg, row = DAMS[gid], gdw_row(gid)
    path_npz = CACHE / f"prep_{gid}.npz"
    if path_npz.exists() and not force:
        return dict(np.load(path_npz, allow_pickle=True))
    lon, lat = float(row["LONG_RIV"]), float(row["LAT_RIV"])
    crs = utm_crs(lon, lat)
    tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    cx, cy = tr.transform(lon, lat)

    def bbox_xy(x0, x1, y0, y1):
        lons, lats = inv.transform([x0, x1, x0, x1], [y0, y0, y1, y1])
        return [min(lons), min(lats), max(lons), max(lats)]

    half = cfg["path_km"] * 0.9e3
    b1 = bbox_xy(cx - half, cx + half, cy - half, cy + half)
    g1 = make_grid(b1, RES, crs)
    c1 = CACHE / f"glo90_{gid}.npz"
    if c1.exists():
        dem1 = np.load(c1)["dem"]
    else:
        dem1 = _read("cop-dem-glo-90", "data", g1, b1, Resampling.bilinear)
        np.savez_compressed(c1, dem=dem1)
    d1 = np.where(np.isfinite(dem1) & (dem1 > -50), dem1, 0.0)
    fd1 = _pysheds_fdir(d1, g1.transform, crs)
    col, rw = ~g1.transform * (cx, cy)
    p1 = _trace(fd1, int(rw), int(col), cfg["path_km"] * 1.3e3 + 10e3, RES, d1)
    xs = [g1.transform.c + (j + 0.5) * RES for _, j in p1]
    ys = [g1.transform.f - (i + 0.5) * RES for i, _ in p1]
    buf = cfg["lat_km"] * 1e3 + 4e3
    x0, x1, y0, y1 = min(xs) - buf, max(xs) + buf, min(ys) - buf, max(ys) + buf
    bbox = bbox_xy(x0, x1, y0, y1)

    from rasterio.transform import from_origin

    from sources import Grid
    X0, Y1 = np.floor(x0 / RES) * RES, np.ceil(y1 / RES) * RES
    W, H = int(np.ceil((x1 - X0) / RES)), int(np.ceil((Y1 - y0) / RES))
    r25 = RES / SUB
    g25 = Grid(crs, from_origin(X0, Y1, r25, r25), W * SUB, H * SUB, r25)
    g100 = Grid(crs, from_origin(X0, Y1, RES, RES), W, H, RES)
    c2 = CACHE / f"glo30_wc_{gid}.npz"
    c = np.load(c2) if c2.exists() else None
    if c is not None and c["dem"].shape == (g25.height, g25.width) and np.allclose(c["x0y1"], [X0, Y1]) if (
            c is not None and "x0y1" in c) else False:
        dem25, wc25 = c["dem"], c["wc"]
    else:
        t0 = time.time()
        dem25 = _read("cop-dem-glo-30", "data", g25, bbox, Resampling.bilinear)
        wc25 = _read("esa-worldcover", "map", g25, bbox, Resampling.nearest)
        np.savez_compressed(c2, dem=dem25.astype(np.float32), wc=np.nan_to_num(wc25, nan=0).astype(np.uint8),
                            x0y1=np.array([X0, Y1]))
        print(f"  GLO-30 + WorldCover {dem25.shape}: {time.time() - t0:.0f} s")
        wc25 = np.nan_to_num(wc25, nan=0).astype(np.uint8)
    dem25 = np.where(np.isfinite(dem25) & (dem25 > -50), dem25, np.nan)

    col25, rw25 = ~g25.transform * (cx, cy)
    yy, xx = np.ogrid[:dem25.shape[0], :dem25.shape[1]]
    near = (np.hypot(yy - rw25, xx - col25) * r25 <= 3000)
    mx = ndi.maximum_filter(np.nan_to_num(dem25, nan=-999), 3)
    mn = ndi.minimum_filter(np.nan_to_num(dem25, nan=9999), 3)
    flat = near & ((mx - mn) < 0.3) & np.isfinite(dem25)
    vals = dem25[flat]
    hist, edges = np.histogram(vals, bins=np.arange(np.floor(vals.min()), np.ceil(vals.max()) + 0.5, 0.25))
    k = int(np.argmax(hist))
    z_res = float(np.median(vals[(vals >= edges[k]) & (vals < edges[k + 1])]))

    zmean = block(dem25, how="mean")
    zmin = block(dem25, how="min")
    wc = block(wc25, how="mode")
    wfrac = block(wc25, how="frac80")
    built = block(wc25, how="frac50")
    nod = ~np.isfinite(zmean)
    zmean = np.where(nod, np.nanmax(zmean), zmean)
    zmin = np.where(nod, np.nanmax(zmean), zmin)
    col, rw = ~g100.transform * (cx, cy)
    yy, xx = np.ogrid[:H, :W]
    near100 = np.hypot(yy - rw, xx - col) * RES <= 3000
    cand = np.abs(zmin - z_res) <= 1.0
    lab, _ = ndi.label(cand, structure=np.ones((3, 3)))
    ids, cnt = np.unique(lab[near100 & cand], return_counts=True)
    reservoir = np.zeros((H, W), bool)
    if len(ids):
        sizes = ndi.sum(np.ones_like(lab), lab, ids)
        reservoir = lab == ids[int(np.argmax(sizes))]
    res_km2_dem = float(reservoir.sum() * (RES / 1e3) ** 2)

    fd = _pysheds_fdir(zmin, g100.transform, crs)
    full = _trace(fd, int(rw), int(col), cfg["path_km"] * 1e3 + 30e3, RES, zmin)
    start = None
    for n, (i, j) in enumerate(full):
        if not reservoir[i, j] and zmin[i, j] < z_res - DROP_M:
            start = n
            break
    if start is None:
        raise RuntimeError("the flow path does not leave the reservoir")
    path, L, dist_path = [], 0.0, []
    for n in range(start, len(full)):
        i, j = full[n]
        if n > start:
            pi, pj = full[n - 1]
            L += RES * (np.sqrt(2) if (pi != i and pj != j) else 1.0)
        if L > cfg["path_km"] * 1e3:
            break
        path.append((i, j))
        dist_path.append(L)
    path = np.array(path)
    dist_path = np.array(dist_path)
    pr, pc = path.T

    z = zmean.copy()
    z[pr, pc] = zmin[pr, pc]
    water = (wfrac >= 0.5) & ~reservoir
    z = np.where(water, np.minimum(z, zmin) - CARVE_M, z)
    first_km = dist_path <= 1000
    z_toe = float(np.min(z[pr[first_km], pc[first_km]] + np.where(water[pr[first_km], pc[first_km]], CARVE_M, 0)))

    pm = np.zeros((H, W), bool)
    pm[pr, pc] = True
    for (i0, j0), (i1, j1) in zip(path[:-1], path[1:]):
        if i0 != i1 and j0 != j1:
            a_, b_ = (i0, j1), (i1, j0)
            pm[a_ if zmin[a_] <= zmin[b_] else b_] = True
    z[pm] = np.minimum(z[pm], zmin[pm] - np.where(water[pm], CARVE_M, 0.0))
    pm_only = np.zeros((H, W), bool)
    pm_only[pr, pc] = True
    dist, (ni, nj) = ndi.distance_transform_edt(~pm_only, return_indices=True)
    rem = z - z[ni, nj]
    z_gdw = float(row["ELEV_MASL"])
    h_full = max(z_res, z_gdw) if z_toe < z_gdw < z_toe + float(row["DAM_HGT_M"]) else z_res
    D = h_full - z_toe
    rem_max = float(cfg.get("rem_max", np.clip(0.6 * D, 15.0, 60.0)))
    res_dil = ndi.binary_dilation(reservoir, iterations=2)
    cand = (dist * RES <= cfg["lat_km"] * 1e3) & (rem <= rem_max) & (z < h_full) & ~res_dil & ~nod
    cand[0, :] = cand[-1, :] = cand[:, 0] = cand[:, -1] = False
    lab, _ = ndi.label(cand | pm)
    keep = np.unique(lab[pm])
    keep = keep[keep > 0]
    active = np.isin(lab, keep) & (cand | pm)
    idx_map = -np.ones((H, W), int)
    idx_map[pr, pc] = np.arange(len(pr))
    along_km = dist_path[idx_map[ni, nj]] / 1e3
    sea = active & (along_km >= dist_path[-1] / 1e3 - 0.5) & (dist * RES <= 1500)
    h0 = np.where(water & active, CARVE_M, 0.0)
    sea_level = float(np.min((z + h0)[sea]) + 0.5)
    inj_sel = (dist_path <= max(INJ_KM * 1e3, 2 * RES)) & (z[pr, pc] < h_full - 0.5 * D)
    if inj_sel.sum() < 2:
        inj_sel = np.zeros_like(inj_sel)
        inj_sel[np.nonzero(z[pr, pc] < h_full - 0.5 * D)[0][:4]] = True
    inj = np.stack([pr[inj_sel], pc[inj_sel]], 1)
    nman = np.vectorize(lambda c: MANNING.get(int(c), 0.05))(wc).astype(float)
    P = dict(z=z, h0=h0, nman=nman, active=active, sea=sea, inj=inj, path=path, dist_path=dist_path,
             along_km=along_km, wc=wc, built=built, reservoir=reservoir, water0=water & active,
             transform=np.array(g100.transform)[:6], crs=str(crs), shape=np.array([H, W]),
             z_res=z_res, z_gdw=z_gdw, h_full=h_full, z_toe=z_toe, D=D, rem_max=rem_max, sea_level=sea_level, res_km2_dem=res_km2_dem,
             dam_rc=np.array([rw, col]), dam_lonlat=np.array([lon, lat]))
    np.savez_compressed(path_npz, **P)
    return dict(np.load(path_npz, allow_pickle=True))


def reservoir_curve(A0_km2, D, V_mcm):
    """Exponent m of the level pool area curve A(h) = A0 ((h - z_bed) / D)^m that matches the volume V."""
    m = A0_km2 * 1e6 * D / (V_mcm * 1e6) - 1.0
    return max(m, 0.1)


# ------------------------------------------------------------------------------------------------ Model grid: river network, tributaries, 2D reservoir, first spin-up stage
A_CHAN_KM2 = 10.0
RES2D_MIN_FRAC = 0.8
WALL_R_M = 1000.0
SS_TOL, SS_MIN_H, SS_MAX_H, SS_CHUNK_H = 0.02, 6.0, 72.0, 2.0


def d8_acc(dem, transform, crs):
    """pysheds: fill, D8 directions and flow accumulation (number of cells, including the cell itself)."""
    from pyproj import Proj
    from pysheds.grid import Grid as PGrid
    from pysheds.sview import Raster, ViewFinder
    vf = ViewFinder(affine=transform, shape=dem.shape, crs=Proj(crs.to_proj4()), nodata=np.float64(-9999))
    r = Raster(dem.astype(np.float64), viewfinder=vf)
    pg = PGrid.from_raster(r)
    filled = pg.resolve_flats(pg.fill_depressions(pg.fill_pits(r)))
    fd = pg.flowdir(filled)
    acc = pg.accumulation(fd)
    return np.asarray(fd), np.asarray(acc, float)


def downstream(fd, i, j):
    """The D8 downstream neighbour of (i, j), or None."""
    d = DIRMAP.get(int(fd[i, j]))
    if d is None:
        return None
    ii, jj = i + d[0], j + d[1]
    if 0 <= ii < fd.shape[0] and 0 <= jj < fd.shape[1]:
        return ii, jj
    return None


def network_and_burn(zmin, zmean, fd, acc, area_in, area_ext, exclude, extra_seeds=()):
    """River network (catchment >= A_CHAN_KM2, traced downstream) and monotonic burning of its bed. Seeds: cells
    with enough catchment in the window, and a 2 cell band along the window edge where the GLO-90 catchment is large
    enough (rivers entering from outside). Returns (z, network, bridges).
    """
    H, W = zmin.shape
    border = np.zeros((H, W), bool)
    border[:2, :] = border[-2:, :] = border[:, :2] = border[:, -2:] = True
    seeds = ((area_in >= A_CHAN_KM2) | (border & (area_ext >= A_CHAN_KM2))) & ~exclude
    for i, j in extra_seeds:
        seeds[i, j] = True
    net = np.zeros((H, W), bool)
    for i, j in zip(*np.nonzero(seeds)):
        while not net[i, j] and not exclude[i, j]:
            net[i, j] = True
            nx_ = downstream(fd, i, j)
            if nx_ is None:
                break
            i, j = nx_
    z = zmean.copy()
    z[net] = zmin[net]
    bridges = np.zeros((H, W), bool)
    order = np.argsort(acc[net], kind="stable")
    ri, ci = np.nonzero(net)
    for k in order:
        i, j = ri[k], ci[k]
        d = downstream(fd, i, j)
        if d is None or exclude[d]:
            continue
        zc = z[i, j]
        if d[0] != i and d[1] != j:
            a_, b_ = (i, d[1]), (d[0], j)
            br = a_ if zmin[a_] <= zmin[b_] else b_
            if not exclude[br]:
                z[br] = min(z[br], zmin[br], zc)
                bridges[br] = True
                zc = z[br]
        z[d] = min(z[d], zc)
    return z, net, bridges


def ext_area_on_grid(gid, crs, X0, Y1, H, W):
    """Catchment area (km2) from GLO-90 in the large stage 1 window, max over 3 x 3, on the 100 m grid."""
    from pyproj import Transformer
    from scipy import ndimage as ndi

    from sources import make_grid
    row = gdw_row(gid)
    lon, lat = float(row["LONG_RIV"]), float(row["LAT_RIV"])
    tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    inv = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    cx, cy = tr.transform(lon, lat)
    half = DAMS[gid]["path_km"] * 0.9e3
    lons, lats = inv.transform([cx - half, cx + half, cx - half, cx + half], [cy - half, cy - half, cy + half, cy + half])
    b1 = [min(lons), min(lats), max(lons), max(lats)]
    g1 = make_grid(b1, RES, crs)
    dem1 = np.load(CACHE / f"glo90_{gid}.npz")["dem"]
    d1 = np.where(np.isfinite(dem1) & (dem1 > -50), dem1, 0.0)
    _, acc1 = d8_acc(d1, g1.transform, crs)
    acc1 = ndi.maximum_filter(acc1, 3) * (RES / 1e3) ** 2
    xs = X0 + (np.arange(W) + 0.5) * RES
    ys = Y1 - (np.arange(H) + 0.5) * RES
    cols = ((xs - g1.transform.c) / RES).astype(int)
    rows = ((g1.transform.f - ys) / RES).astype(int)
    out = np.zeros((H, W))
    okr = (rows >= 0) & (rows < acc1.shape[0])
    okc = (cols >= 0) & (cols < acc1.shape[1])
    out[np.ix_(okr, okc)] = acc1[np.ix_(rows[okr], cols[okc])]
    return out


def tributary_sources(fd, net, area_km2, active, exclude, sea, q_s, dam_rc, near_dam_m=3000.0):
    """Tributary inflows: a network cell in the domain that D8 feeds from an inactive network cell. Q = q_s A (A is
    the catchment of the upstream cell). The dam outlet itself (within 3 km of the dam) and inflows into the open
    boundary zone are skipped.
    """
    src = {}
    for i, j in zip(*np.nonzero(net & ~active & ~exclude)):
        d = downstream(fd, i, j)
        if d is None or not active[d] or sea[d]:
            continue
        if np.hypot(i - dam_rc[0], j - dam_rc[1]) * RES <= near_dam_m:
            continue
        A = float(area_km2[i, j])
        if A < A_CHAN_KM2:
            continue
        src[d] = src.get(d, 0.0) + q_s * A
    return [(int(r), int(c)) for r, c in src], [float(q) for q in src.values()]


def prepare_grid_base(gid, force=False):
    """Model grid of a dam on top of prepare_domain: burned river network, tributary inflows and, when the DEM
    holds at least RES2D_MIN_FRAC of the GDW reservoir area, the reservoir as a 2D basin with bathymetry, dam wall and
    breach cells (otherwise a level pool). Cached as CACHE/v2_prep_<gid>.npz.
    """
    from rasterio.crs import CRS
    from scipy import ndimage as ndi
    f = CACHE / f"grid_{gid}.npz"
    if f.exists() and not force:
        return dict(np.load(f, allow_pickle=True))
    cfg, row = DAMS[gid], gdw_row(gid)
    P1 = prepare_domain(gid)
    c = np.load(CACHE / f"glo30_wc_{gid}.npz")
    dem25 = np.where(np.isfinite(c["dem"]) & (c["dem"] > -50), c["dem"], np.nan)
    wc25 = c["wc"]
    X0, Y1 = [float(v) for v in c["x0y1"]]
    H, W = [int(x) for x in P1["shape"]]
    crs = CRS.from_string(str(P1["crs"]))
    zmean = block(dem25, how="mean")[:H, :W]
    zmin = block(dem25, how="min")[:H, :W]
    wfrac = block(wc25, how="frac80")[:H, :W]
    nod = ~np.isfinite(zmean)
    zmean = np.where(nod, np.nanmax(zmean), zmean)
    zmin = np.where(nod, np.nanmax(zmean), zmin)
    reservoir = P1["reservoir"].astype(bool)
    from rasterio.transform import from_origin
    tr100 = from_origin(X0, Y1, RES, RES)
    t0 = time.time()
    fd, acc = d8_acc(zmin, tr100, crs)
    area_in = acc * (RES / 1e3) ** 2
    area_ext = ext_area_on_grid(gid, crs, X0, Y1, H, W)
    area = np.maximum(area_in, area_ext)
    path, dist_path = P1["path"], P1["dist_path"]
    pr, pc = path.T
    z, net, bridges = network_and_burn(zmin, zmean, fd, acc, area_in, area_ext, reservoir, extra_seeds=list(zip(pr, pc)))
    pm = np.zeros((H, W), bool)
    pm[pr, pc] = True
    for (i0, j0), (i1, j1) in zip(path[:-1], path[1:]):
        if i0 != i1 and j0 != j1:
            a_, b_ = (i0, j1), (i1, j0)
            br = a_ if zmin[a_] <= zmin[b_] else b_
            pm[br] = True
            z[br] = min(z[br], zmin[br], max(z[i0, j0], z[i1, j1]))
    water = (wfrac >= 0.5) & ~reservoir
    z = np.where(water, np.minimum(z, zmin) - CARVE_M, z)
    h_full, z_toe, D = float(P1["h_full"]), float(P1["z_toe"]), float(P1["D"])
    pm_only = np.zeros((H, W), bool)
    pm_only[pr, pc] = True
    dist, (ni, nj) = ndi.distance_transform_edt(~pm_only, return_indices=True)
    rem = z - z[ni, nj]
    rem_max = float(P1["rem_max"])
    res_dil = ndi.binary_dilation(reservoir, iterations=2)
    cand = (dist * RES <= cfg["lat_km"] * 1e3) & (rem <= rem_max) & (z < h_full) & ~res_dil & ~nod
    cand[0, :] = cand[-1, :] = cand[:, 0] = cand[:, -1] = False
    lab, _ = ndi.label(cand | pm)
    keep = np.unique(lab[pm])
    keep = keep[keep > 0]
    active = np.isin(lab, keep) & (cand | pm)
    idx_map = -np.ones((H, W), int)
    idx_map[pr, pc] = np.arange(len(pr))
    along_km = dist_path[idx_map[ni, nj]] / 1e3
    sea = active & (along_km >= dist_path[-1] / 1e3 - 0.5) & (dist * RES <= 1500)
    h0 = np.where(water & active, CARVE_M, 0.0)
    sea_level = float(np.min((z + h0)[sea]) + 0.5)
    inj_sel = (dist_path <= max(INJ_KM * 1e3, 2 * RES)) & (z[pr, pc] < h_full - 0.5 * D)
    if inj_sel.sum() < 2:
        inj_sel = np.zeros_like(inj_sel)
        inj_sel[np.nonzero(z[pr, pc] < h_full - 0.5 * D)[0][:4]] = True
    inj = np.stack([pr[inj_sel], pc[inj_sel]], 1)
    q_s = float(row["DIS_AVG_LS"]) / 1000.0 / float(row["CATCH_SKM"])
    src_rc, src_q = tributary_sources(fd, net, area, active, res_dil, sea, q_s, P1["dam_rc"])
    A0 = float(row["AREA_SKM"])
    A_d = float(reservoir.sum() * (RES / 1e3) ** 2)
    mode2d = A_d >= RES2D_MIN_FRAC * A0
    extra = {}
    if mode2d:
        extra = reservoir_2d(P1, z, active, reservoir, res_dil, float(row["CAP_MCM"]), h_full, z_toe, D, A_d)
    nman = np.vectorize(lambda v: MANNING.get(int(v), 0.05))(P1["wc"]).astype(float)
    out = dict(z=z, h0=h0, nman=nman, active=active, sea=sea, inj=inj, path=path, dist_path=dist_path,
               along_km=along_km, wc=P1["wc"], built=P1["built"], reservoir=reservoir, water0=water & active,
               transform=P1["transform"], crs=str(P1["crs"]), shape=P1["shape"], z_res=P1["z_res"], z_gdw=P1["z_gdw"],
               h_full=h_full, z_toe=z_toe, D=D, rem_max=rem_max, sea_level=sea_level, res_km2_dem=A_d,
               dam_rc=P1["dam_rc"], dam_lonlat=P1["dam_lonlat"], network=net, bridges=bridges, area_km2=area,
               src_rc=np.array(src_rc, int).reshape(-1, 2), src_q=np.array(src_q), q_s=q_s, mode2d=mode2d,
               z_domain=P1["z"], active_domain=P1["active"], **extra)
    np.savez_compressed(f, **out)
    print(f"  {cfg['key']}: grid prepared in {time.time() - t0:.0f} s; network {int(net.sum())} cells, tributaries {len(src_q)} "
          f"(total {sum(src_q):.1f} m3/s, q_s {q_s * 1000:.1f} l/s/km2), 2D reservoir: {mode2d} (DEM {A_d:.1f} / GDW {A0:.1f} km2)")
    return dict(np.load(f, allow_pickle=True))


def reservoir_2d(P1, z, active, R, res_dil, V_mcm, h_full, z_toe, D, A_d):
    """2D reservoir: bathymetry (priority flood rank from the opening, Barnes et al. 2014, with a power law curve
    that matches the GDW volume), dam wall, breach cell chain, the opening face, closed faces and expanding faces.
    """
    from scipy import ndimage as ndi
    H, W = R.shape
    m = max(A_d * 1e6 * D / (V_mcm * 1e6) - 1.0, 0.1)
    dr, dc = P1["dam_rc"]
    yy, xx = np.ogrid[:H, :W]
    near = np.hypot(yy - dr, xx - dc) * RES <= WALL_R_M
    ring = res_dil & ~R & near
    dshore = ndi.distance_transform_edt(R | ring)
    ri, ci = np.nonzero(R)
    dv = dshore[ri, ci]
    ddam = np.hypot(ri - dr, ci - dc)
    z_bathy = np.full((H, W), np.nan)
    vol = 0.0
    p0 = tuple(int(v) for v in P1["path"][0])
    _, (ii, jj) = ndi.distance_transform_edt(~R, return_indices=True)
    i, j = int(ii[p0]), int(jj[p0])
    last_r, chain = (i, j), []
    while (i, j) != p0:
        di, dj = int(np.sign(p0[0] - i)), int(np.sign(p0[1] - j))
        if di != 0 and abs(p0[0] - i) >= abs(p0[1] - j):
            i += di
        else:
            j += dj
        if R[i, j]:
            last_r, chain = (i, j), []
        else:
            chain.append((i, j))
    chain_m = np.zeros((H, W), bool)
    for c in chain:
        chain_m[c] = True
    c0 = chain[0]
    if last_r[0] == c0[0]:
        jf = max(last_r[1], c0[1])
        opening = (0, c0[0], jf, 1.0 if last_r[1] < c0[1] else -1.0)
    else:
        i_f = max(last_r[0], c0[0])
        opening = (1, i_f, c0[1], 1.0 if last_r[0] < c0[0] else -1.0)
    wall = ring & ~chain_m & ~active
    import heapq
    rank = -np.ones((H, W), int)
    key = lambda i_, j_: (-float(dshore[i_, j_]), float(np.hypot(i_ - dr, j_ - dc)))
    heap = [key(*last_r) + last_r]
    seen = np.zeros((H, W), bool)
    seen[last_r] = True
    k = 0
    while heap:
        _, _, i_, j_ = heapq.heappop(heap)
        rank[i_, j_] = k
        k += 1
        for di_, dj_ in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            a_, b_ = i_ + di_, j_ + dj_
            if 0 <= a_ < H and 0 <= b_ < W and R[a_, b_] and not seen[a_, b_]:
                seen[a_, b_] = True
                heapq.heappush(heap, key(a_, b_) + (a_, b_))
    n_r = int(R.sum())
    unreached = R & (rank < 0)
    rank[unreached] = n_r - 1
    f = (rank[ri, ci] + 0.5) / n_r
    zb = z_toe + D * f ** (1.0 / m)
    z_bathy[ri, ci] = zb
    vol = float(np.sum(np.clip(h_full - zb, 0, None)) * RES * RES / 1e6)
    act2 = active | wall | chain_m | R
    closed = []
    for (di, dj, d) in ((0, 1, 0), (1, 0, 1)):
        a = R[:H - di, :W - dj]
        b = R[di:, dj:]
        aa = act2[:H - di, :W - dj]
        bb = act2[di:, dj:]
        m_ = (a != b) & aa & bb
        for i0, j0 in zip(*np.nonzero(m_)):
            fi, fj = (i0, j0 + 1) if d == 0 else (i0 + 1, j0)
            if (d, fi, fj) != opening[:3]:
                closed.append((d, int(fi), int(fj)))
    expand = []
    for (ci_, cj_) in chain:
        for d, fi, fj, ni_, nj_ in ((0, ci_, cj_, ci_, cj_ - 1), (0, ci_, cj_ + 1, ci_, cj_ + 1),
                                    (1, ci_, cj_, ci_ - 1, cj_), (1, ci_ + 1, cj_, ci_ + 1, cj_)):
            if act2[ni_, nj_] and not R[ni_, nj_] and not wall[ni_, nj_]:
                expand.append((d, fi, fj, 1.0, 1))
    kf = int(np.argmax(ddam))
    return dict(z_bathy=z_bathy, res_m=m, res_vol_mcm=vol, chain=np.array(chain, int), wall=wall,
                expand=np.array(expand, float).reshape(-1, 5),
                opening=np.array(opening, float), closed=np.array(closed, int).reshape(-1, 3),
                res_inflow_rc=np.array([ri[kf], ci[kf]]), z_bathy_open=float(z_bathy[last_r]),
                res_unreached=int(unreached.sum()), bathy_method="priority flood")


def spinup_plain_state(gid, force=False):
    """First spin-up stage: run the grid without a breach (level pool, no sub-grid channel) in SS_CHUNK_H chunks until
    |dV/dt| <= SS_TOL of the inflow (at least SS_MIN_H, at most SS_MAX_H). Cached as CACHE/v2_ss_<gid>.npz.
    """
    from hydro import BreachParams
    from spinup_plain_state import spinup_run_plain
    f = CACHE / f"spinup_plain_{gid}.npz"
    if f.exists() and not force:
        return dict(np.load(f))
    P = prepare_grid(gid)
    row = gdw_row(gid)
    q_base = max(float(row["DIS_AVG_LS"]) / 1000.0, 5.0)
    bp = BreachParams(b_final_m=0.0, z_breach_m=float(P["z_toe"]), t_form_h=1.0, h_res0_m=float(P["h_full"]),
                      area_res_km2=float(row["AREA_SKM"]), q_base_m3s=q_base)
    h = P["h0"].copy()
    qx = qy = None
    src_rc = [tuple(x) for x in P["src_rc"]]
    q_in = q_base + float(np.sum(P["src_q"]))
    hist, t = [], 0.0
    t0 = time.time()
    while True:
        r, h, qx, qy = spinup_run_plain(P["z"], h, P["nman"], P["active"], P["sea"], [tuple(x) for x in P["inj"]], RES,
                                   -SS_CHUNK_H, -1e-6, bp, src_rc=src_rc, src_q=P["src_q"], qx0=qx, qy0=qy, tub=True,
                                   snap_hours=np.array([]), wet_thresh=WET, sea_level=float(P["sea_level"]), alpha=0.5,
                                   series_dt_s=600.0)
        t += SS_CHUNK_H
        vd = r.series["vol_domain_m3"]
        tt = r.series["t_h"]
        dvdt = (vd[-1] - vd[0]) / ((tt[-1] - tt[0]) * 3600.0)
        hist.append((t, float(vd[-1]), float(dvdt), float(dvdt / q_in)))
        print(f"  {DAMS[gid]['key']} spin-up {t:.0f} h: V={vd[-1] / 1e6:.1f} million m3, dV/dt={dvdt:.1f} m3/s "
              f"({dvdt / q_in:+.3f} of the inflow)", flush=True)
        if (t >= SS_MIN_H and abs(dvdt) <= SS_TOL * q_in) or t >= SS_MAX_H:
            break
    np.savez_compressed(f, h=h, qx=qx, qy=qy, hist=np.array(hist), q_in=q_in, sec=time.time() - t0,
                        converged=bool(abs(hist[-1][2]) <= SS_TOL * q_in))
    return dict(np.load(f))


# ------------------------------------------------------------------------------------------------ Sub-grid river channel
HG = dict(a_w=7.2, b_w=0.5, a_d=0.27, b_d=0.30)
N_CH = 0.035
RISE_M = 0.5
FR_BREACH = 1.0


def agg(gid, res):
    """GLO-30 / WorldCover 25 m aggregated to res (a multiple of 25), aligned with the 100 m grid."""
    c = np.load(CACHE / f"glo30_wc_{gid}.npz")
    dem25 = np.where(np.isfinite(c["dem"]) & (c["dem"] > -50), c["dem"], np.nan)
    wc25 = c["wc"]
    P1 = prepare_domain(gid)
    f = int(round(100 / res))
    H, W = [int(x) * f for x in P1["shape"]]
    sub = int(round(res / 25))
    zmean = block(dem25, sub, "mean")[:H, :W]
    zmin = block(dem25, sub, "min")[:H, :W]
    nod = ~np.isfinite(zmean)
    zmean = np.where(nod, np.nanmax(zmean), zmean)
    zmin = np.where(nod, np.nanmax(zmean), zmin)
    return dict(zmean=zmean, zmin=zmin, nod=nod, wc=block(wc25, sub, "mode")[:H, :W],
                wfrac=block(wc25, sub, "frac80")[:H, :W], built=block(wc25, sub, "frac50")[:H, :W],
                X0=float(c["x0y1"][0]), Y1=float(c["x0y1"][1]), H=H, W=W, f=f)


def fdir(zmin, X0, Y1, res, crs):
    """D8 directions and accumulation on the grid of res metres."""
    from rasterio.crs import CRS
    from rasterio.transform import from_origin
    return d8_acc(zmin, from_origin(X0, Y1, res, res), CRS.from_string(str(crs)))


def channel_geometry(gid, res, P=None, force=False):
    """Sub-grid channel: depth dch and width wch in cells, width wcx / wcy on faces. Channel cells: the network
    (plus bridges of diagonal steps), not the reservoir, not permanent water (its bed is already carved), and w(Q) < dx.
    A channel face joins a network cell and its D8 downstream cell when either of them is a channel cell; width = min(w).
    Cached as CACHE/v3_chan_<gid>_r100.npz.
    """
    f = CACHE / f"channel_{gid}_r{res:g}.npz"
    if f.exists() and not force:
        return dict(np.load(f))
    P = P or _prepare_at(gid, res)
    a = agg(gid, res)
    H, W = a["H"], a["W"]
    fd, _ = fdir(a["zmin"], a["X0"], a["Y1"], res, P["crs"])
    net = P["network"].astype(bool)
    R = P["reservoir"].astype(bool)
    water = (a["wfrac"] >= 0.5) & ~R
    Q = float(P["q_s"]) * P["area_km2"]
    dch, wch, wcx, wcy, ch, n_br = build_channel(fd, net, R, water, Q, a["zmin"], res)
    out = dict(dch=dch, wch=wch, wcx=wcx, wcy=wcy, chan=ch, Q=np.where(ch, Q, 0.0))
    np.savez_compressed(f, **out)
    print(f"  {DAMS[gid]['key']} @{res:g}: channel {int(ch.sum())} cells (bridges {n_br}), faces {int((wcx > 0).sum() + (wcy > 0).sum())}, "
          f"median w {np.median(wch[ch]):.0f} m, median d {np.median(dch[ch]):.2f} m", flush=True)
    return dict(np.load(f))


def build_channel(fd, net, excl, water, Q, zmin, res):
    """Hydraulic geometry of the channel from the mean flow Q: w = a_w Q^b_w, d = a_d Q^b_d (HG, Andreadis et al. 2013).
    excl: reservoir and similar; water: permanent water (carved bed).
    """
    H, W = net.shape
    w = HG["a_w"] * np.clip(Q, 0, None) ** HG["b_w"]
    d = HG["a_d"] * np.clip(Q, 0, None) ** HG["b_d"]
    ch = net & ~excl & ~water & (w < res)
    wch = np.where(ch, w, 0.0)
    dch = np.where(ch, d, 0.0)
    wcx = np.zeros((H, W + 1))
    wcy = np.zeros((H + 1, W))

    def face(c1, c2, wf):
        (i1, j1), (i2, j2) = c1, c2
        if i1 == i2:
            jf = max(j1, j2)
            wcx[i1, jf] = max(wcx[i1, jf], wf)
        else:
            i_f = max(i1, i2)
            wcy[i_f, j1] = max(wcy[i_f, j1], wf)

    n_br = 0
    for i, j in zip(*np.nonzero(net & ~excl)):
        dn = downstream(fd, i, j)
        if dn is None or excl[dn] or not net[dn]:
            continue
        wu = wch[i, j] if ch[i, j] else np.inf
        wd = wch[dn] if ch[dn] else np.inf
        wf = min(wu, wd)
        if not np.isfinite(wf):
            continue
        if dn[0] != i and dn[1] != j:
            a_, b_ = (i, dn[1]), (dn[0], j)
            br = a_ if zmin[a_] <= zmin[b_] else b_
            if excl[br] or water[br]:
                continue
            if not ch[br]:
                ch[br] = True
                n_br += 1
            src = (i, j) if ch[i, j] and wch[i, j] > 0 else dn
            if wch[br] < wch[src]:
                wch[br], dch[br] = wch[src], dch[src]
            face((i, j), br, wf)
            face(br, dn, wf)
        else:
            face((i, j), dn, wf)
    return dch, wch, wcx, wcy, ch, n_br


def crop_box(mask, margin=2):
    """Bounding box (r0, r1, c0, c1) of a mask with a margin."""
    r, c = np.nonzero(mask)
    return max(r.min() - margin, 0), r.max() + margin + 1, max(c.min() - margin, 0), c.max() + margin + 1


# ------------------------------------------------------------------------------------------------ General rules of the batch: gorge, peak estimate
PATH_KM = 80.0
LAT_KM = 8.0
LAT_KM_LOW = 10.0
V_FRONT_KMH = 7.2
GORGE_KM = 20.0
REM_CAP = 150.0
N_GORGE = 0.05
C_WEIR = 1.70


def gorge_rem(P1, lat_km, q_est, rem0):
    """Gorge rule: every 0.5 km on the first GORGE_KM of the path, the stage s at which Manning flow (n = N_GORGE,
    path slope over +-1 km) carries the peak estimate q_est across the candidate cross section. If a confined section
    (narrower than half the band) needs s > rem0, rem_max = min(1.25 max s, REM_CAP).
    """
    from scipy import ndimage as ndi
    z = P1["z"]
    pr, pc = P1["path"].T
    dpath = P1["dist_path"]
    H, W = z.shape
    pm = np.zeros((H, W), bool)
    pm[pr, pc] = True
    dist, (ni, nj) = ndi.distance_transform_edt(~pm, return_indices=True)
    idx = -np.ones((H, W), int)
    idx[pr, pc] = np.arange(len(pr))
    near = idx[ni, nj]
    rem = z - z[ni, nj]
    excl = ndi.binary_dilation(P1["reservoir"].astype(bool), iterations=2)
    ok = (dist * RES <= lat_km * 1e3) & ~excl & np.isfinite(z)
    order = np.argsort(near[ok])
    nr, rm = near[ok][order], rem[ok][order]
    starts = np.searchsorted(nr, np.arange(len(pr) + 1))
    out = []
    zp = z[pr, pc]
    for k in range(3, len(pr) - 3, 5):
        if dpath[k] > GORGE_KM * 1e3:
            break
        a, b = starts[max(k - 3, 0)], starts[min(k + 4, len(pr))]
        rr = rm[a:b]
        if len(rr) < 5:
            continue
        Lb = max(dpath[min(k + 3, len(pr) - 1)] - dpath[max(k - 3, 0)], RES)
        k1, k2 = int(np.searchsorted(dpath, dpath[k] - 1000)), int(np.searchsorted(dpath, dpath[k] + 1000)) - 1
        S = max((zp[max(k1, 0)] - zp[min(k2, len(zp) - 1)]) / max(dpath[min(k2, len(zp) - 1)] - dpath[max(k1, 0)], 1.0), 1e-3)
        wcell = RES * RES / Lb

        def Q(s):
            d = np.clip(s - rr, 0, None)
            return math.sqrt(S) / N_GORGE * float(np.sum(wcell * d ** (5 / 3)))
        lo, hi = 0.0, 400.0
        for _ in range(40):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if Q(mid) < q_est else (lo, mid)
        s = hi
        width = float((rr < s).sum() * wcell)
        out.append((float(dpath[k] / 1e3), s, width))
    conf_ = [x for x in out if x[2] < 0.5 * 2 * lat_km * 1e3]
    smax = max((x[1] for x in conf_), default=0.0)
    gorge = smax > rem0
    rem_new = float(min(max(1.25 * smax, rem0), REM_CAP)) if gorge else rem0
    return dict(gorge=bool(gorge), stage_max_m=round(smax, 1), rem0=round(rem0, 1), rem_max=round(rem_new, 1),
                q_est=round(q_est), sections=len(out), confined=len(conf_))


def froehlich95(V_m3, H):
    """Froehlich (1995) peak outflow estimate, m3/s."""
    return 0.607 * V_m3 ** 0.295 * H ** 1.24


# ------------------------------------------------------------------------------------------------ Manning table of the CEMS EMSN189 report and 25 m pixels
MAN_CEMS = {**MANNING, 20: 0.10, 40: 0.04, 90: 0.035}


def ncems(nman):
    """Manning n of 100 m cells: prototype table -> the table of the CEMS EMSN189 report."""
    n = np.round(nman, 4)
    return np.select([n == 0.045, n == 0.07, n == 0.06], [0.04, 0.10, 0.035], nman)


def pix16(x, H, W):
    """(4H, 4W) raster of 25 m pixels -> (H, W, 16) pixels per 100 m cell, order r * 4 + c."""
    return x[:H * 4, :W * 4].reshape(H, 4, W, 4).transpose(0, 2, 1, 3).reshape(H, W, 16)


# ------------------------------------------------------------------------------------------------ Lowland rule: OSM river centreline
SLOPE_LOWLAND = 0.5


def osm_chain(rivers, lon, lat, max_km):
    """OSM river centreline from the way nearest the dam (<= 2 km), chained downstream through ways that start at the
    previous way's end node, preferring the same name, up to max_km.
    """
    from pyproj import Geod
    G = Geod(ellps="WGS84")
    ways = [w for w in rivers["ways"] if len(w["geom"]) >= 2]
    best = None
    for w in ways:
        g = np.array(w["geom"])
        d = np.hypot((g[:, 1] - lon) * math.cos(math.radians(lat)), g[:, 0] - lat) * 111.2
        k = int(np.argmin(d))
        if d[k] <= 2.0 and (best is None or d[k] < best[0]):
            best = (float(d[k]), w, k)
    if best is None:
        return None
    _, w, k = best
    name = w["tags"].get("name")
    pts = [tuple(p) for p in w["geom"][k:]]
    used = {w["id"]}
    L = 0.0
    start = {}
    for x in ways:
        start.setdefault((round(x["geom"][0][0], 7), round(x["geom"][0][1], 7)), []).append(x)
    while True:
        end = (round(pts[-1][0], 7), round(pts[-1][1], 7))
        nxt = [x for x in start.get(end, []) if x["id"] not in used]
        if not nxt:
            break
        same = [x for x in nxt if x["tags"].get("name") == name]
        x = (same or nxt)[0]
        used.add(x["id"])
        pts += [tuple(p) for p in x["geom"][1:]]
        a = np.array(pts)
        L = float(np.sum(G.inv(a[:-1, 1], a[:-1, 0], a[1:, 1], a[1:, 0])[2])) / 1e3
        if L > max_km:
            break
    return dict(points=pts, name=name, ways=len(used), length_km=L)


def raster_path(pts, transform, crs, shape, step_m=25.0):
    """Rasterise a (lat, lon) line on the model grid every step_m metres, keeping 8-connectivity."""
    from pyproj import Transformer
    tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    a = np.array(pts)
    x, y = tr.transform(a[:, 1], a[:, 0])
    xs, ys = [x[0]], [y[0]]
    for i in range(1, len(x)):
        n = max(int(math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]) / step_m), 1)
        t = np.arange(1, n + 1) / n
        xs += list(x[i - 1] + t * (x[i] - x[i - 1]))
        ys += list(y[i - 1] + t * (y[i] - y[i - 1]))
    T = transform
    cols = np.floor((np.array(xs) - T.c) / T.a).astype(int)
    rows = np.floor((np.array(ys) - T.f) / T.e).astype(int)
    path, seen = [], set()
    for i, j in zip(rows, cols):
        if not (0 <= i < shape[0] and 0 <= j < shape[1]):
            break
        if path and (i, j) == path[-1]:
            continue
        if (i, j) in seen:
            continue
        if path:
            pi, pj = path[-1]
            while max(abs(i - pi), abs(j - pj)) > 1:
                pi += int(np.sign(i - pi))
                pj += int(np.sign(j - pj))
                if (pi, pj) not in seen:
                    path.append((pi, pj))
                    seen.add((pi, pj))
        path.append((i, j))
        seen.add((i, j))
    return path


# ------------------------------------------------------------------------------------------------ generic rules
def _read(collection, asset, grid, bbox, resampling):
    """Planetary Computer read with the sea-level rule: for Copernicus DEM, no-data becomes 0 m (sea-level water)."""
    a = _read_pc(collection, asset, grid, bbox, resampling)
    if RULES["dem_sea_level_zero"] and str(collection).startswith("cop-dem"):
        a = np.where(np.isnan(a), 0.0, a).astype(np.float32)
    return a


def _pysheds_fdir(dem, transform, crs):
    """D8 directions; remembers the grid for the lowland rule."""
    _GRID.update(transform=transform, crs=crs, shape=dem.shape)
    return _pysheds_fdir_d8(dem, transform, crs)


def _trace(fd, i, j, max_m, res, dem=None):
    """D8 path with the lowland rule: when the path is flatter than SLOPE_LOWLAND m/km, the OSM river centreline from
    the dam is rasterised on the same grid instead. Decisions are recorded in INFO["calls"]."""
    p = _trace_d8(fd, i, j, max_m, res, dem)
    if not RULES["lowland_osm_path"] or not _LOWLAND or dem is None or len(p) < 10:
        return p
    pr = np.array(p)
    zp = dem[pr[:, 0], pr[:, 1]]
    n = len(p)
    Lkm = max(n * res / 1e3, 1.0)
    slope = float((zp[:5].mean() - zp[-5:].mean()) / Lkm)
    rec = dict(d8_cells=n, d8_slope_m_km=round(slope, 3), d8_end_rc=[int(p[-1][0]), int(p[-1][1])])
    if slope < SLOPE_LOWLAND:
        ch = osm_chain(_LOWLAND["rivers"], _LOWLAND["lon"], _LOWLAND["lat"], max_m / 1e3 + 5)
        if ch:
            q = raster_path(ch["points"], _GRID["transform"], _GRID["crs"], _GRID["shape"])
            rec.update(rule="lowland -> OSM river centreline", osm_name=ch["name"], osm_ways=ch["ways"],
                       osm_len_km=round(ch["length_km"], 1), osm_cells=len(q), osm_end_rc=[int(q[-1][0]), int(q[-1][1])])
            p = q
    INFO.setdefault("calls", []).append(rec)
    return p


def prepare_grid(gid, force=False):
    """prepare_grid_base with the coastal rule: an open boundary on sea-level water is held at 0 m."""
    P = prepare_grid_base(gid, force=force)
    if not RULES["coast_extension"]:
        return P
    sea = P["sea"].astype(bool)
    if sea.any():
        wmin = float(np.min((P["z"] + P["h0"])[sea]))
        if wmin <= 0.5 and abs(float(P["sea_level"])) > 1e-9:
            P["sea_level"] = 0.0
            np.savez_compressed(CACHE / f"grid_{gid}.npz", **P)
            INFO["sea_level_rule"] = dict(min_water_at_boundary_m=round(wmin, 2), sea_level_m=0.0)
    return P


def _prepare_at(gid, res):
    """The model grid at res metres; only the 100 m grid is used."""
    if res != 100:
        raise ValueError("only the 100 m grid is supported")
    return prepare_grid(gid)


# ------------------------------------------------------------------------------------------------ dam configuration
def dam_config(gid, kind, crest_m=None, height_m=None, volume_mcm=None, area_km2=None, q_avg_m3s=None, rivers=None,
               rules=()):
    """Register a dam for the preparation. kind: "concrete" (gravity, arch, buttress) or "earth" (embankment).
    Attributes default to the GDW row; the batch took them from national registers first (Spain MITECO, Germany DIG,
    Italy Large Dams), then GDW, OpenStreetMap and Wikidata. rivers: OSM rivers of the area (sources.fetch_osm_rivers),
    needed by the lowland and coastal rules. rules: names of RULES to switch on for this dam."""
    row = gdw_row(gid)
    num = lambda v: None if v is None or not np.isfinite(float(v)) or float(v) <= 0 else float(v)
    H = height_m or num(row.get("DAM_HGT_M"))
    L = crest_m or num(row.get("DAM_LEN_M"))
    a = dict(H=H, L=L, V_mcm=volume_mcm or num(row.get("CAP_MCM")), A_km2=area_km2 or num(row.get("AREA_SKM")),
             q_avg=q_avg_m3s if q_avg_m3s is not None else max(float(row["DIS_AVG_LS"]) / 1000.0, 0.0))
    for k in RULES:
        RULES[k] = k in rules
    cfg = dict(key=f"g{gid}", path_km=PATH_KM, lat_km=LAT_KM, hours=24, kind=kind, attrs=a)
    _LOWLAND.clear()
    if rivers is not None:
        _LOWLAND.update(rivers=rivers, lon=float(row["LONG_RIV"]), lat=float(row["LAT_RIV"]))
    if RULES["coast_extension"] and rivers is not None:
        ch = osm_chain(rivers, float(row["LONG_RIV"]), float(row["LAT_RIV"]), 400.0)
        if ch and ch["length_km"] < 400.0 and PATH_KM < ch["length_km"] <= PATH_KM + COAST_EXT_KM:
            cfg["path_km"] = round(1.15 * (ch["length_km"] + 2.0), 1)
            cfg["coast_rule"] = dict(mouth_km=round(ch["length_km"], 1), path_km=cfg["path_km"], river=ch["name"])
    DAMS[gid] = cfg
    return cfg


def finalize_cfg(gid, P1):
    """Rules that need the DEM: gorge (rem_max) and run duration."""
    cfg, a = DAMS[gid], DAMS[gid]["attrs"]
    D = float(P1["D"])
    kind = cfg["kind"]
    H = a["H"] or D
    L = a["L"] or 4.0 * H
    Vm3 = a["V_mcm"] * 1e6
    if kind == "concrete":
        q_est = 0.5 * 1.7 * L * D ** 1.5
    else:
        q_est = froehlich95(Vm3, D)
    q_emp = froehlich95(Vm3, D)
    rem0 = float(np.clip(0.6 * D, 15.0, 60.0))
    g = gorge_rem(P1, cfg["lat_km"], q_est, rem0)
    pr, pc = P1["path"].T
    zp = P1["z"][pr, pc]
    slope = float((zp[:5].mean() - zp[-5:].mean()) / max(P1["dist_path"][-1] / 1e3, 1.0))
    t_empty = 2.0 * Vm3 / max(q_est if kind == "concrete" else q_emp, 1.0) / 3600.0
    hours = float(np.clip(6 * math.ceil((2 * PATH_KM / V_FRONT_KMH + t_empty) / 6), 12, 48))
    cfg.update(H_used=H, L_used=L, gorge=g, slope_m_km=round(slope, 2), hours=hours, t_empty_h=round(t_empty, 1),
               q_est=round(q_est), q_froehlich95=round(q_emp))
    return cfg


def prepare_dam(gid, rem_max=None, force=False):
    """Domain, grid, sub-grid channel and both spin-up stages of a registered dam (dam_config first).
    rem_max: a larger height limit of the domain, as set by the batch QA when water overflowed the side walls.
    force: recompute everything except the downloaded rasters. Returns the dam configuration."""
    cfg = DAMS[gid]
    if force:
        for f in CACHE.glob(f"*_{gid}*.npz"):
            if not f.name.startswith("glo"):
                f.unlink()
    P1 = prepare_domain(gid)
    pr, pc = P1["path"].T
    zp = P1["z"][pr, pc]
    slope = float((zp[:5].mean() - zp[-5:].mean()) / max(P1["dist_path"][-1] / 1e3, 1.0))
    if slope < 0.5:
        cfg["lat_km"] = LAT_KM_LOW
        P1 = prepare_domain(gid, force=True)
    finalize_cfg(gid, P1)
    g = cfg["gorge"]
    if g["gorge"] and abs(g["rem_max"] - float(P1["rem_max"])) > 0.5:
        cfg["rem_max"] = g["rem_max"]
        P1 = prepare_domain(gid, force=True)
        finalize_cfg(gid, P1)
        cfg["rem_max"] = g["rem_max"]
    if rem_max and rem_max > float(P1["rem_max"]) + 0.5:
        cfg["rem_max"] = float(rem_max)
        P1 = prepare_domain(gid, force=True)
        finalize_cfg(gid, P1)
        cfg["rem_max"] = float(rem_max)
    P2 = prepare_grid(gid)
    spinup_plain_state(gid)
    channel_geometry(gid, 100, P2)
    spinup_channel_state(gid)
    cfg.update(D=float(P1["D"]), h_full=float(P1["h_full"]), z_toe=float(P1["z_toe"]), mode2d=bool(P2["mode2d"]),
               A_km2_used=DAMS[gid]["attrs"]["A_km2"] or float(P1["res_km2_dem"]) or 1.0)
    return cfg


def dam_members_cfg(gid):
    """The dam_cfg of scenarios.build_members for a prepared dam (start level, toe, head, curve exponent)."""
    cfg, a = DAMS[gid], DAMS[gid]["attrs"]
    A0 = cfg["A_km2_used"]
    D = cfg["D"]
    return dict(kind=cfg["kind"], L_crest_m=cfg["L_used"], D_m=D, V_mcm=a["V_mcm"], h_full_m=cfg["h_full"],
                z_toe_m=cfg["z_toe"], A_km2=A0, q_base_m3s=max(a["q_avg"], 5.0),
                area_exp_m=reservoir_curve(A0, D, a["V_mcm"]), c_weir=1.7)


# ------------------------------------------------------------------------------------------------ spin-up, second stage
def spinup_channel_state(gid, force=False):
    """Second spin-up stage: start from the first stage (same water surface, channel filled to the bank) and run with
    the sub-grid channel until |dV/dt| <= SS_TOL of the inflow. Cached as CACHE/spinup_channel_<gid>.npz."""
    from hydro import BreachParams
    from spinup import spinup_run_channel
    res = 100
    f = CACHE / f"spinup_channel_{gid}.npz"
    if f.exists() and not force:
        return dict(np.load(f))
    P = _prepare_at(gid, res)
    row = gdw_row(gid)
    q_base = max(float(row["DIS_AVG_LS"]) / 1000.0, 5.0)
    bp = BreachParams(b_final_m=0.0, z_breach_m=float(P["z_toe"]), t_form_h=1.0, h_res0_m=float(P["h_full"]),
                      area_res_km2=float(row["AREA_SKM"]), q_base_m3s=q_base)
    src_rc = [tuple(x) for x in P["src_rc"]]
    q_in = q_base + float(np.sum(P["src_q"]))
    qx = qy = qcx = qcy = None
    C = channel_geometry(gid, res, P)
    S2 = np.load(CACHE / f"spinup_plain_{gid}.npz")
    h = S2["h"] + C["dch"]
    qx, qy = S2["qx"].copy(), S2["qy"].copy()
    hist, t, t0 = [], 0.0, time.time()
    while True:
        r, h, qx, qy, qcx, qcy = spinup_run_channel(P["z"], h, P["nman"], P["active"], P["sea"], [tuple(x) for x in P["inj"]],
                                                    res, -SS_CHUNK_H, -1e-6, bp, dch=C["dch"], wch=C["wch"], wcx=C["wcx"],
                                                    wcy=C["wcy"], n_ch=N_CH, src_rc=src_rc, src_q=P["src_q"], qx0=qx, qy0=qy,
                                                    qcx0=qcx, qcy0=qcy, tub=True, snap_hours=np.array([]), wet_thresh=WET,
                                                    sea_level=float(P["sea_level"]), alpha=0.5, series_dt_s=600.0)
        t += SS_CHUNK_H
        vd, tt = r.series["vol_domain_m3"], r.series["t_h"]
        dvdt = (vd[-1] - vd[0]) / ((tt[-1] - tt[0]) * 3600.0)
        hist.append((t, float(vd[-1]), float(dvdt), float(dvdt / q_in)))
        print(f"  {DAMS[gid]['key']} channel spin-up {t:.0f} h: V={vd[-1] / 1e6:.1f} million m3, "
              f"dV/dt={dvdt:.1f} m3/s ({dvdt / q_in:+.3f})", flush=True)
        if (t >= SS_MIN_H and abs(dvdt) <= SS_TOL * q_in) or t >= SS_MAX_H:
            break
    np.savez_compressed(f, h=h, qx=qx, qy=qy, hist=np.array(hist), q_in=q_in, sec=time.time() - t0,
                        converged=bool(abs(hist[-1][2]) <= SS_TOL * q_in), qcx=qcx, qcy=qcy)
    return dict(np.load(f))


# ------------------------------------------------------------------------------------------------ one breach run
def subgrid_pixels(gid, box, n_mult=1.0):
    """z_pix, n_pix (ny, nx, 16) of the 25 m pixels on the cropped run grid; n from the CEMS table by WorldCover class
    (0.05 outside the table), times the member's Manning multiplier."""
    lut = np.full(256, 0.05)
    for c_, v in MAN_CEMS.items():
        lut[c_] = v
    lut = lut * n_mult
    c = np.load(CACHE / f"glo30_wc_{gid}.npz")
    r0, r1, c0, c1 = box
    H_, W_ = c["dem"].shape[0] // 4, c["dem"].shape[1] // 4
    zp = pix16(np.where(c["dem"] > -50, c["dem"], np.nan).astype(float), H_, W_)[r0:r1, c0:c1]
    npx = pix16(lut[c["wc"]], H_, W_)[r0:r1, c0:c1]
    return zp, npx


def build_case(gid, label, prm, n_mult=1.0, hours=None, alpha=None):
    """Inputs of one run of hydro.simulate for a prepared dam: the terrain with the bathymetry and dam wall of a 2D
    reservoir, breach and closed faces, inflows, the spin-up state, all cropped to the active cells, plus the sub-grid
    pixels. prm: BreachParams keywords (a member's bp from scenarios.build_members). label "BASE" runs the no-breach
    control as a level pool (prm with b_final_m = 0 and t_form_h = 1). n_mult multiplies all roughness (floodplain,
    channel, pixels). alpha: Courant number, 0.5 (0.25 for the dams the batch stabilised)."""
    from hydro import BreachParams
    res = 100
    cfg = DAMS[gid]
    P = _prepare_at(gid, res)
    S = spinup_channel_state(gid)
    mode2d = bool(P["mode2d"]) and label != "BASE"
    bp = BreachParams(**prm)
    z, act, h = P["z"].copy(), P["active"].astype(bool).copy(), S["h"].copy()
    nman = P["nman"].copy()
    src_rc = [tuple(x) for x in P["src_rc"]]
    src_q = list(P["src_q"])
    C = channel_geometry(gid, res, P)
    dch = C["dch"].copy()
    wch = C["wch"].copy()
    res_mask, bfaces, cfaces = None, (), ()
    if mode2d:
        R = P["reservoir"].astype(bool)
        z[R] = P["z_bathy"][R]
        wall = P["wall"].astype(bool)
        h_top = max(bp.h_res0_m, float(P["h_full"])) + 5.0
        z[wall] = np.maximum(z[wall], h_top)
        chain = [tuple(x) for x in P["chain"]]
        bfaces = [tuple(P["opening"]) + (0,)] + ([tuple(x) for x in P["expand"]] if "expand" in P else [])
        cfaces = [tuple(x) for x in P["closed"]]
        for c in chain:
            z[c] = bp.z_breach_m
            h[c] = 0.0
        act |= R | wall
        for c in chain:
            act[c] = True
        h[R] = np.clip(bp.h_res0_m - z[R], 0, None)
        h[wall] = 0.0
        res_mask = R
        src_rc.append(tuple(P["res_inflow_rc"]))
        src_q.append(bp.q_base_m3s)
        nch = R | wall
        for c in chain:
            nch[c] = True
        dch[nch] = 0.0
        wch[nch] = 0.0
    hours = float(hours or cfg["hours"])
    r0, r1, c0, c1 = crop_box(act)
    sl = (slice(r0, r1), slice(c0, c1))
    sh = lambda lst: [(int(i) - r0, int(j) - c0) for i, j in lst]

    def shf(fc):
        d_, i_, j_ = int(fc[0]), int(fc[1]) - r0, int(fc[2]) - c0
        return (d_, i_, j_) + tuple(fc[3:])
    snap_hours = np.arange(0, hours + 0.01, 1.0)
    qx0, qy0 = S["qx"][r0:r1, c0:c1 + 1], S["qy"][r0:r1 + 1, c0:c1]
    qcx0 = S["qcx"][r0:r1, c0:c1 + 1] if "qcx" in S and S["qcx"].ndim == 2 else None
    qcy0 = S["qcy"][r0:r1 + 1, c0:c1] if "qcy" in S and S["qcy"].ndim == 2 else None
    k = float(n_mult)
    zp, npx = subgrid_pixels(gid, (r0, r1, c0, c1), k)
    args = (z[sl], h[sl], ncems(nman[sl]) * k, act[sl], P["sea"][sl], sh(P["inj"]), res, -0.1, hours, bp, (zp, npx))
    kw = dict(dch=dch[sl], wch=wch[sl], wcx=C["wcx"][r0:r1, c0:c1 + 1], wcy=C["wcy"][r0:r1 + 1, c0:c1], n_ch=N_CH * k,
              qcx0=qcx0, qcy0=qcy0, fr_max=1.0, fr_breach=FR_BREACH, rise_thresh=RISE_M,
              src_rc=sh(src_rc), src_q=src_q, qx0=qx0, qy0=qy0, tub=not mode2d, breach_faces=[shf(x) for x in bfaces],
              closed_faces=[shf(x) for x in cfaces], res_mask=None if res_mask is None else res_mask[sl], cascade=None,
              snap_hours=snap_hours, wet_thresh=WET, sea_level=float(P["sea_level"]),
              alpha=float(alpha if alpha is not None else cfg.get("alpha", 0.5)), series_dt_s=60.0, weir_cap=C_WEIR)
    return dict(gid=gid, label=label, args=args, kw=kw, crop=(r0, r1, c0, c1), shape=z.shape, active=act, mode2d=mode2d)


def run_case(case):
    """Run hydro.simulate on a case and paste arrival (h), maximum depth (m), the rise time of cells wet at the breach
    and the depth at the breach back on the full grid."""
    from hydro import simulate
    r, *_ = simulate(*case["args"], **case["kw"])
    r0, r1, c0, c1 = case["crop"]
    sl = (slice(r0, r1), slice(c0, c1))
    Hf, Wf = case["shape"]
    out = dict(arrival_h=np.full((Hf, Wf), np.nan, np.float32), hmax_m=np.zeros((Hf, Wf), np.float32),
               arrival_rise_h=np.full((Hf, Wf), np.nan, np.float32), depth_at_breach_m=np.zeros((Hf, Wf), np.float32))
    out["arrival_h"][sl] = r.arrival_h
    out["hmax_m"][sl] = r.hmax
    out["arrival_rise_h"][sl] = r.series["arrival_rise_h"]
    out["depth_at_breach_m"][sl] = r.series["depth_at_breach_m"]
    out["series"] = {k: v for k, v in r.series.items() if k not in ("arrival_rise_h", "depth_at_breach_m")}
    out["active"] = case["active"]
    return out
