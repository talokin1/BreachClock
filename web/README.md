# Web clients

Home page (`index.html`), operator console (`console/`) and resident app (`citizen/`). Plain HTML and JavaScript,
no build step. MapLibre GL JS and the Overpass font are copied to `vendor/` so the resident app works offline.
Colours and fonts for all pages live in `shared/tokens.css`. The theme is light.

## Run

```
python -m http.server 8000 --directory web
```

- Home page, the one link we share: http://localhost:8000/
- Console: http://localhost:8000/console/
- Console replay, runs by itself: http://localhost:8000/console/?demo=1
- Resident app: http://localhost:8000/citizen/ (open once with a network, then it works in airplane mode)

Address parameters:

| Parameter | Where | What it does |
|---|---|---|
| `t=28800` | both | seconds since the breach. In the resident app it pins the start of the clock, in the console it sets the timeline |
| `case=kherson` | both | opens one of the example places from `shared/cases.js`: the point and the moment |
| `lat=46.63&lon=32.61` | both | opens any point of the plan |
| `event=0` | resident app | shows the screen before an event |
| `tiles=0` | console | leaves out the OpenStreetMap basemap (tests, no network) |
| `profile=walk` | console | opens the walking plan |
| `demo=1` | console | runs the replay by itself |
| `theme=dark` | both | dark theme |

To test the resident app on a phone, serve over HTTPS or from `localhost`, because service workers and GNSS need a secure origin.

## Data

Both clients read the Kakhovka hindcast of 2023 from `data/kakhovka/`. Nothing in it is synthetic.

| File | From | Content |
|---|---|---|
| `car/`, `walk/` | routing module, `site/plan/kakhovka` and `kakhovka_walk` in the `routing` branch | the plan by car and on foot |
| `*/map.json` | | scenarios, breach time, raster bounds |
| `*/index.json` | | road graph as flat arrays: nodes with `deadline`, `range_low`, `range_high`, `zone`, `safe`, `dry`, `water_depth`, edges with `travel_s` and `close_s`, street names |
| `car/water.png` | | minute the water arrives in every cell, `minute = R * 256 + G` |
| `car/safe.png`, `car/standing_water.png` | | safe ground, rivers and lakes |
| `*/streets.json`, `car/islands.geojson` | | deadlines per street, high ground the flood surrounds |
| `alerts.json` | `outputs/team/final/ewss_camf_final.json` | 122-bit CAMF messages for Kherson, Oleshky and Hola Prystan |
| `report.json` | `outputs/team/final/reroute_final.json` | the field report example and the deadline before and after it |
| `osnma.json` | `outputs/team/galileo/osnma_results.json` | OSNMAlib runs: test vectors, forged signal, real-sky recording |
| `stats.json` | `outputs/team/final/stats.json` | numbers per town |

Rasters are the same for both profiles, so the walking folder reuses the ones in `car/`.

The deadline of every street comes from the plan. The page itself only searches the road graph of the plan for the
route that is still open at the moment on the clock (rule 3: an edge can be entered only before it closes), the
same search as `site/js/routes.js` in the `routing` branch. The code is in `shared/plan.js`.

A hindcast has no "now". The resident app replays the event on its own clock, which starts 9 h 35 min after the
breach, 23 minutes before the deadline of the example house in Oleshky.

Known gap: `alerts.json`, `report.json` and `stats.json` come from the earlier 15-scenario run, the plan on the map
has 9 scenarios. Their times do not match the plan exactly. The field report no longer shows the deadlines from
`report.json`: confirming it closes the road as a blocked area and the deadline is searched again on the plan.

## Operator areas

On the console the operator draws circles on the map: evacuation points, blocked areas, safe ground added and
removed. They are kept in `localStorage` under `bc.operator.v1`, so the resident app in the same browser routes
with them, and a second tab follows without a reload. The rules are in `shared/plan.js` (`setOperator`):
a route ends at an evacuation point when one can be reached on ground the water never reaches; a blocked area
can be left but not entered; safe ground is added only on dry ground. When ground is blocked or removed, the
deadline is searched again on the plan's road closures with the plan's margin and the earlier one is shown.
The console draws on an OpenStreetMap tile basemap in the look of the routing module's page; the resident app
has no basemap and works offline.

To update the data, copy the files again from the `routing` branch. When the API exists, only `DATA` in
`citizen/app.js` and `console/app.js` changes.

## Tests

```
pip install pytest playwright
python -m playwright install chromium
python -m pytest tests/console tests/citizen tests/site
```

## Publishing

`.github/workflows/pages.yml` publishes this folder to GitHub Pages on every push to `main` that touches `web/`.
It runs only in the public repository `talokin1/BreachClock`, where Pages source must be "GitHub Actions".
The site address is https://talokin1.github.io/BreachClock/.

## Damage page

`damage/index.html` shows the damage assessment from Sentinel of the `damage` branch (`src/damage`, by Molfarion):
the flood in South West Poland in 2024 scored against the Copernicus EMS grading, and the Kakhovka 2023 hindcast,
where the method has no skill. Every number is read from `data/damage/poland_2024.json` and
`data/damage/kakhovka_2023.json`, which are cut from `docs/project/results/damage_*/summary_*.json` of that
branch without computing anything. The two figures are copied from the same folder. Kakhovka is shown as totals
per settlement on the right bank only.

## Flood model data

`data/flood/` holds the results of the flood model `src/hydro` (model `facek`). Every JSON names the model and the
sha256 of `src/hydro/hydro.py`. No page reads it yet.

| Folder | Content |
|---|---|
| `eu/index.json` | 113 EU dams: attributes, breach, peak flow, flooded area, people, QA with reasons, first water per town, layer bounds |
| `eu/{gid}/arrival.png`, `depth.png` | arrival and maximum depth of one dam, scenario N. Two QA fail dams flood nothing and have no images |
| `showcase/{dam}/` | 9 member ensembles of 5 dams: `earliest.png` (the deadline layer), `median.png`, `latest.png`, `ensemble.json` with members and towns |
| `cems/{salto,turano}/` | `cems.png` (Copernicus EMS EMSN189), `matched.png` (ours with the CEMS breach), `worst.png` (earliest of 18 members), `compare.json` with towns and scores |
| `malpasset/` | the Malpasset failure of 1959: `depth.png`, `arrival.png` on the local CADAM grid (not georeferenced), `malpasset.json` with transformer times and the high water marks P1 to P17 and S6 to S14 against our model |
| `ppi/bimont.json` | Bimont dam: our arrival at the PPI points against the French PPI times |
| `kakhovka/` | Kakhovka breach of 2023, hindcast with the operator reservoir level of 17.0 m (concrete spillway dam 447 m, domain to the Dnipro mouth): `members/{label}/` for the 9 members to 36 h, `envelope/` earliest, median and latest arrival, maximum depth, flood duration and maximum water surface, `steps/S1/` and `steps/S3/` the envelope after each narrowing step, `long82h/` the two members left after the OLCI step run to 82 h for the Landsat 9 comparison, and `kakhovka.json` with the members, the validation against Sentinel-1, Sentinel-3 OLCI, the operator readings and Landsat 9, the narrowing steps and a comparison with the DEM level run. `duration.png` is in hours, `wse.png` in decimetres above sea level with an offset of 1000 |

Rasters use the encoding of `kakhovka/car/water.png`: `value = R * 256 + G`, alpha 0 where there is no value. Arrival is
in minutes after the breach (Malpasset: seconds), depth in decimetres. Each layer entry in the JSON names its encoding.
Images are in EPSG:3857, about 100 m per pixel, and `bounds` is `[[south, west], [north, east]]`, so a MapLibre image
source with these four corners places them exactly. Decode in the page by drawing the PNG to a canvas and reading the
pixels, the way `water.png` is read.
