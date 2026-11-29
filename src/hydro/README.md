# Flood model (src/hydro)

A 2D model of the water from a dam breach: where it goes, when it arrives and how deep it gets. It is the input of the
routing module, which turns arrival times into road closures and departure deadlines.

The model is called `facek`. `hydro.py` holds only the code path behind the results in `web/data/flood/`, and every
JSON there names the model and the sha256 of this file.

## Method

- Local inertial shallow water scheme (Bates, Horritt and Fewtrell 2010; de Almeida et al. 2012) on a 100 m grid,
  adaptive time step under the Courant condition, Froude limit on every face.
- Terrain: Copernicus DEM GLO-30. Roughness: Manning n per ESA WorldCover 2021 class, the table cited by the Copernicus
  EMS EMSN189 report.
- Sub-grid geometry: each 100 m cell has a level to volume table from its 16 pixels of 25 m, and each face is split into
  4 strips of 25 m with their own elevation (the mean of the two pixels across the face line), Manning n and flow. This
  removes most of the front delay that a 100 m grid has in narrow valleys. No parameter was fitted to a reference.
- Sub-grid river channel (Neal, Schumann and Bates 2012), reservoir as a 2D basin or as a level pool, breach faces
  capped by the broad crested weir law with c = 1.70, the head taken in the approach basin and the tailwater below the
  dam, Fread submergence as in NWS DAMBRK. A positivity limiter keeps the mass exact in partly wet cells.
- Breach scenarios per dam type: concrete dams follow the FERC guidelines (total instantaneous collapse, half of the
  crest, a few monoliths), embankments follow Froehlich (2008) with the 95 % bounds of Wahl (2004). An ensemble crosses
  the breach with the reservoir level and Manning n x 0.7 / 1.0 / 1.4, 9 to 18 members per dam. The deadline uses the
  earliest arrival over all members.
- Arrival: first time a dry cell gets 0.15 m of water, or, for a cell already wet before the breach (the river), a rise
  of 0.5 m. Water that is there without a breach is removed with a run without a breach, and a cell cannot get water
  before the flooded area from the dam reaches it (front connectivity).

## Use

```python
from hydro import BreachParams, simulate

bp = BreachParams(b_final_m=width, t_form_h=formation_h, z_breach_m=breach_bottom, h_res0_m=level,
                  area_res_km2=area, q_base_m3s=flow_before)
res, h, qx, qy, qcx, qcy = simulate(z, h0, nman, active, sea_mask, inj_rc, 100.0, 0.0, 24.0, bp, (z_pix, n_pix),
                                    dch=dch, wch=wch, wcx=wcx, wcy=wcy, tub=False, res_mask=res_mask,
                                    breach_faces=faces, closed_faces=closed, qx0=qx0, qy0=qy0)
arrival_h = res.arrival_h            # hours after the breach, NaN where the water never arrives
max_depth_m = res.hmax
```

Positional arguments: `z, h0, nman, active, sea_mask, inj_rc, dx, t_start_h, hours, bp, face_k`. All arrays are on one
regular grid of cell size `dx` (m).

| Name | Shape | Meaning |
|---|---|---|
| `z` | (ny, nx) | ground elevation, m (the bank where the cell has a channel) |
| `h0` | (ny, nx) | depth above the bed `z - dch` before the breach, m: the reservoir and the river at steady flow |
| `nman` | (ny, nx) | Manning n of the floodplain |
| `active`, `sea_mask` | (ny, nx) bool | cells computed; open boundary at the fixed level `sea_level` |
| `inj_rc` | list of (row, col) | where a level pool reservoir (`tub=True`) releases its water |
| `face_k` | `(z_pix, n_pix)`, each (ny, nx, 16) | elevation and Manning n of the 16 pixels of 25 m of every cell, order `r * 4 + c` |
| `dch`, `wch`, `wcx`, `wcy` | (ny, nx), (ny, nx), (ny, nx + 1), (ny + 1, nx) | sub-grid channel depth and width in cells and on faces, m; `n_ch` its Manning n |
| `bp` | `BreachParams` | final breach width, formation time, breach bottom, weir coefficient, start level, level pool area, flow before the breach |
| `breach_faces`, `closed_faces` | lists of (d, i, j) | faces of the dam line that open and that stay closed; d = 0 for an x face, 1 for a y face |
| `res_mask`, `tub` | (ny, nx) bool, bool | the 2D reservoir, or `tub=True` for a level pool |
| `src_rc`, `src_q` | lists | tributary inflows, m3/s |
| `qx0`, `qy0`, `qcx0`, `qcy0` | face arrays | floodplain and channel unit flows of the steady state before the breach |
| `cascade` | dict, optional | dams downstream that fail when the level at their sensor cells passes the crest |
| `wet_thresh`, `rise_thresh` | m | arrival thresholds, 0.15 and 0.5 in all results |
| `weir_cap` | | weir coefficient of the cap on the breach faces, 1.70 in all results |

Outputs: `SimResult` with `arrival_h`, `hmax` (depth above `z`), `snaps` (depths at `snap_hours`) and `series` (breach
flow, reservoir level, domain volume, outflow at the open boundary, clipped volume, `arrival_rise_h` for the cells wet
at the breach, `depth_at_breach_m`), plus the final state `h, qx, qy, qcx, qcy`.

Dependencies: NumPy, Numba, SciPy; for the preparation also pandas, pyproj, Rasterio, pysheds, pystac-client and
planetary-computer.

## Prepare a dam case and run

The files: `hydro.py` (the breach model), `spinup.py` (the spin-up kernels), `prepare.py` (domain, grid, channel,
spin-up driver, case builder), `scenarios.py` (breach scenarios and ensemble members), `sources.py` (open data reads).
Put `src/hydro` on `sys.path`.

Inputs: the GDW_ID of the dam in the Global Dam Watch v1.0 barrier table (downloaded once, CC BY 4.0), its type
(concrete or earth) and, when known, register values of height, crest length, volume and area. Copernicus DEM GLO-90 /
GLO-30 and ESA WorldCover 2021 are read from Microsoft Planetary Computer without an account; OpenStreetMap rivers
(only for the lowland and coastal rules) come from the Overpass API.

```python
import prepare as PR
from scenarios import build_members

PR.configure("flood_cache", "GDW_barriers_v1_0.txt")
PR.dam_config(gid, kind="concrete", crest_m=215.0)         # attributes default to the GDW row
PR.prepare_dam(gid)                                       # domain, grid, channel, both spin-up stages (cached)
members = build_members(PR.dam_members_cfg(gid))          # 9 members: breach x level x Manning
m = members[1]                                            # e.g. F_dem_n1.0, the batch scenario N
case = PR.build_case(gid, m["label"], m["bp"], n_mult=m["n_mult"])
out = PR.run_case(case)                                   # calls hydro.simulate
out["arrival_h"], out["hmax_m"], out["arrival_rise_h"]    # full 100 m grid of the dam
```

Steps inside `prepare_dam`:

1. `prepare_domain`: coarse D8 path on GLO-90, then GLO-30 and WorldCover at 25 m in the window, reservoir level from
   the flat DEM water surface, terrain at 100 m (mean, minimum on the path), path of 80 km from the reservoir, carved
   permanent water, domain and open boundary. Lowland rivers (path slope below 0.5 m/km) get a 10 km wide band.
2. `finalize_cfg`: the gorge rule raises the height limit of the domain until the peak estimate fits the valley, and the
   run duration follows from the front speed and the emptying time (12 to 48 h).
3. `prepare_grid`: river network with a burned bed, tributary inflows from the GDW mean flow, and the reservoir as a 2D
   basin with bathymetry, dam wall and breach cells when the DEM holds at least 80 % of its GDW area, otherwise a level
   pool.
4. `spinup_plain_state`, then `channel_geometry` and `spinup_channel_state`: the river and the reservoir run without a
   breach until the domain volume changes by less than 2 % of the inflow (6 to 72 h), first on plain cells, then with the
   sub-grid channel. These stages use the kernels of `spinup.py`.

`build_case` then sets the breach of one member on that state, crops to the active cells, applies the Manning table of
the CEMS EMSN189 report and the member's multiplier, and adds the 25 m pixels for the sub-grid geometry. A no-breach
control for the arrival filter is `build_case(gid, "BASE", dict(bp, b_final_m=0.0, t_form_h=1.0))`.

Three generic rules for a lowland river that reaches the sea are switched on per dam with
`dam_config(..., rivers=sources.fetch_osm_rivers(bbox), rules=("lowland_osm_path", "dem_sea_level_zero",
"coast_extension"))`: the OSM river centreline replaces a flat D8 path, sea-level water in the DEM stays at 0 m instead
of no-data, and the domain runs to the river mouth with the open boundary held at 0 m. They are off by default, as in the
EU batch.

## Validation and results

| Case | What | Reference | Files |
|---|---|---|---|
| 113 EU dams, 16 countries | one worst case breach per dam (scenario N), configured only from open data, no hand tuning | none, screening level | `web/data/flood/eu/` |
| 5 showcase dams (Monteynard, Fantanele, Susqueda, Slapy, Brombach) | 9 member ensembles, earliest / median / latest arrival | none | `web/data/flood/showcase/` |
| Salto and Turano, Italy | the CEMS breach on our automatic configuration, and the earliest of 18 members | Copernicus EMS EMSN189 (HEC-RAS 2D on 0.5 m lidar), a model, not an observation | `web/data/flood/cems/` |
| Malpasset, France, 1959 | the CADAM test: transformer shutdown times and high water marks | observations of the real event | `web/data/flood/malpasset/` |
| Bimont, France | arrival at the PPI points | French PPI / DICRIM, a regulatory model of total failure | `web/data/flood/ppi/` |
| Kakhovka, Ukraine, 2023 (hindcast) | 9 concrete members with the operator reservoir level of 17.0 m, 36 h (two members to 82 h), domain to the Dnipro mouth | Sentinel-1, Sentinel-3 OLCI, operator reservoir readings, Landsat 9 | `web/data/flood/kakhovka/` |

- Salto, CEMS breach: zone CSI 0.884, CSI at 1 h 40 min 0.756, median arrival difference +0.06 h. Turano: 0.873,
  0.748, +0.08 h. The earliest of 18 members arrives no later than CEMS on 94 % of the CEMS flood zone on both dams
  and for 88 % (Salto) and 84 % (Turano) of its residents, at the price of a median margin of about 30 minutes.
- Malpasset, 100 m: transformers A / B / C at 75 / 959 / 1106 s against 100 / 1240 / 1420 s observed, so the model is
  22 to 23 % early. Police marks P1 to P17: bias +2.2 m, RMSE 4.3 m; gauges S6 to S14: bias +3.6 m, RMSE 5.8 m.
- 113 EU dams: QA ok 73, warn 33, fail 7. Without the 7 that fail: 11,484 km2 flooded, about 3.55 million people in the
  flood zones and 143 towns and villages with first water in less than 1 hour.
- Bimont: the earliest ensemble member arrives no later than the PPI at 6 of 6 points.
- Kakhovka, no calibration, the operator reservoir level of 17.0 m as the only input beyond open data (more than 17 m
  at the end of May 2023 by USDA G-REALM / Sentinel-6 altimetry and Ukrhydroenergo readings; 17.0 m is the lower bound).
  The order of flooding is right (Oleshky at T+4.4 h before Ostriv in Kherson at T+5.3 h, Hola Prystan at T+6.8 h;
  Kherson and Oleshky dry at the Sentinel-1 pass, as observed), the front reaches 39 to 43 km against 45 km observed at
  T+4.3 h, and the narrowing goes 9 -> 5 (Sentinel-1) -> 2 (OLCI). On the reservoir drawdown reality lies outside the
  ensemble: the two members left drop 1.71 and 1.56 m at T+31 h against at least 2.6 m reported, and reach about 70 % of
  the reported drop at T+77 h. The likely reason is the breach, limited to the 447 m concrete section, while the HPP
  building also failed and its length is not in open sources. The Landsat 9 CSI at T+81 h is 0.43 to 0.47 (0.31 to 0.47
  with the DEM level of 14.5 m).

## Limits

- The 100 m grid and a DEM with buildings: 4 to 6 % of the CEMS zone at Salto and Turano, mostly built up areas of
  Rieti and Terni, stays dry in our model.
- No advection term: on Malpasset the front arrives early, which is on the safe side for a deadline.
- The steady state before the breach (`h0`, `qx0`, `qy0`) comes from the two spin-up stages, which run on plain cells
  without the sub-grid tables (`spinup.py`); the breach run then starts the sub-grid geometry from that state.
- The batch is a screening. QA fail dams (wrong head in the DEM, unstable runs, run of river weirs) are only flagged.
- Population is GHSL 2020 at 1 km spread over WorldCover built up cells, an estimate.
- No breach scenarios are computed for operating Ukrainian dams. Kakhovka is a hindcast of the 2023 event.
- Flow velocity is not exported: the kernel computes face discharges but returns only depth, maximum depth and arrival
  time. Planned: record the maximum of |q| / h and of D V as outputs (recording only, no change to the computation),
  which enables the AIDR 7-3 / HCOM hazard classes by depth and velocity; for now hazard can be bounded by depth only.
  The maximum water surface elevation (z + hmax) and the flood duration can be derived from the existing outputs.
