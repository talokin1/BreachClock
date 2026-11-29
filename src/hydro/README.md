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

Dependencies: NumPy, Numba, SciPy.

## Validation and results

| Case | What | Reference | Files |
|---|---|---|---|
| 113 EU dams, 16 countries | one worst case breach per dam (scenario N), configured only from open data, no hand tuning | none, screening level | `web/data/flood/eu/` |
| 5 showcase dams (Monteynard, Fantanele, Susqueda, Slapy, Brombach) | 9 member ensembles, earliest / median / latest arrival | none | `web/data/flood/showcase/` |
| Salto and Turano, Italy | the CEMS breach on our automatic configuration, and the earliest of 18 members | Copernicus EMS EMSN189 (HEC-RAS 2D on 0.5 m lidar), a model, not an observation | `web/data/flood/cems/` |
| Malpasset, France, 1959 | the CADAM test: transformer shutdown times and high water marks | observations of the real event | `web/data/flood/malpasset/` |
| Bimont, France | arrival at the PPI points | French PPI / DICRIM, a regulatory model of total failure | `web/data/flood/ppi/` |

- Salto, CEMS breach: zone CSI 0.884, CSI at 1 h 40 min 0.756, median arrival difference +0.06 h. Turano: 0.873,
  0.748, +0.08 h. The earliest of 18 members arrives no later than CEMS on 94 % of the CEMS flood zone on both dams
  and for 88 % (Salto) and 84 % (Turano) of its residents, at the price of a median margin of about 30 minutes.
- Malpasset, 100 m: transformers A / B / C at 75 / 959 / 1106 s against 100 / 1240 / 1420 s observed, so the model is
  22 to 23 % early. Police marks P1 to P17: bias +2.2 m, RMSE 4.3 m; gauges S6 to S14: bias +3.6 m, RMSE 5.8 m.
- 113 EU dams: QA ok 73, warn 33, fail 7. Without the 7 that fail: 11,484 km2 flooded, about 3.55 million people in the
  flood zones and 143 towns and villages with first water in less than 1 hour.
- Bimont: the earliest ensemble member arrives no later than the PPI at 6 of 6 points.

## Limits

- The 100 m grid and a DEM with buildings: 4 to 6 % of the CEMS zone at Salto and Turano, mostly built up areas of
  Rieti and Terni, stays dry in our model.
- No advection term: on Malpasset the front arrives early, which is on the safe side for a deadline.
- The steady state before the breach (`h0`, `qx0`, `qy0`) is an input. It was computed beforehand by running the grid
  without a breach until the volume stopped changing, with plain cells instead of the sub-grid tables; that spin-up code
  is not in this file.
- The batch is a screening. QA fail dams (wrong head in the DEM, unstable runs, run of river weirs) are only flagged.
- Population is GHSL 2020 at 1 km spread over WorldCover built up cells, an estimate.
- No breach scenarios are computed for operating Ukrainian dams. Kakhovka is a hindcast of the 2023 event.
