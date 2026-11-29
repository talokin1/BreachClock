# Web clients

Home page (`index.html`), operator console (`console/`) and resident app (`citizen/`). Plain HTML and JavaScript,
no build step. MapLibre GL JS and the Overpass font are copied to `vendor/` so the resident app works offline.
Colours and fonts for all pages live in `shared/tokens.css`. The theme is light.

## Run

```
python -m http.server 8000 --directory web
```

- Home page: http://localhost:8000/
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
| `dam=4012` | resident app | opens the simplified plan of another dam (the list in the header) |
| `tiles=0` | console | leaves out the OpenStreetMap basemap (tests, no network) |
| `profile=walk` | console | opens the walking plan |
| `demo=1` | console | runs the replay by itself |
| `theme=dark` | both | dark theme |

To test the resident app on a phone, serve over HTTPS or from `localhost`, because service workers and GNSS need a secure origin.

## Data

Both clients read the Kakhovka hindcast of 2023 from `data/kakhovka/`.

| File | From | Content |
|---|---|---|
| `car/`, `walk/` | routing | the plan by car and on foot |
| `*/map.json` | | scenarios, breach time, raster bounds |
| `*/index.json` | | road graph as flat arrays: nodes with `deadline`, `range_low`, `range_high`, `zone`, `safe`, `dry`, `water_depth`, edges with `travel_s` and `close_s`, street names |
| `car/water.png` | | minute the water arrives in every cell, `minute = R * 256 + G` |
| `car/safe.png`, `car/standing_water.png` | | safe ground, rivers and lakes |
| `*/streets.json`, `car/islands.geojson` | | deadlines per street, high ground the flood surrounds |
| `alerts.json` | alerts | 122-bit CAMF messages for Kherson, Oleshky and Hola Prystan |
| `report.json` | routing | the field report example and the deadline before and after it |
| `osnma.json` | Galileo | OSNMAlib runs: test vectors, forged signal, real-sky recording |
| `stats.json` | routing | numbers per town |

Rasters are the same for both profiles, so the walking folder reuses the ones in `car/`.

The deadline of every street comes from the plan. The page itself only searches the road graph of the plan for the
route that is still open at the moment on the clock (an edge can be entered only before it closes). The code is in `shared/plan.js`.

A hindcast has no "now". The resident app replays the event on its own clock, which starts 9 h 35 min after the
breach, 23 minutes before the deadline of the example house in Oleshky.

`alerts.json`, `report.json` and `stats.json` come from a 15-scenario run, the plan on the map has 9 scenarios, so
their times can differ slightly from the plan. A confirmed field report closes the road as a blocked area and the
deadline is searched again on the plan.

## Operator areas

On the console the operator draws circles on the map: evacuation points, blocked areas, safe ground added and
removed. They are kept in `localStorage` under `bc.operator.v1`, so the resident app in the same browser routes
with them, and a second tab follows without a reload. The rules are in `shared/plan.js` (`setOperator`):
a route ends at an evacuation point when one can be reached on ground the water never reaches; a blocked area
can be left but not entered; safe ground is added only on dry ground. When ground is blocked or removed, the
deadline is searched again on the plan's road closures with the plan's margin and the earlier one is shown.
The console draws on an OpenStreetMap tile basemap; the resident app
has no basemap and works offline.

The data location is `DATA` in `citizen/app.js` and `console/app.js`.

## Tests

```
pip install pytest playwright
python -m playwright install chromium
python -m pytest tests/console tests/citizen tests/site
```

## Publishing

`.github/workflows/pages.yml` publishes this folder to GitHub Pages on every push to `main` that touches `web/`.
Pages source must be "GitHub Actions".
The site address is https://talokin1.github.io/BreachClock/.

## Dams page

`dams/` shows the results of the flood model in `data/flood/`: the screening of
113 EU dams (`eu/index.json`, one arrival and one depth raster per dam), the 9 member ensembles of 5 dams
(`showcase/`), the comparison with Copernicus EMS EMSN189 for Salto and Turano (`cems/`), the Malpasset failure of
1959 (`malpasset/`) and the French PPI of Bimont (`ppi/`). Rasters hold `value = R * 256 + G` (minutes, seconds for
Malpasset, decimetres for depth); the page paints them in bands and computes nothing. For the seven dams of the header list, `routes/{gid}.json` holds a simplified road plan in the format of the
Kakhovka `index.json`, built by `scripts/dam_routes.py` from the earliest arrival raster and OpenStreetMap roads:
a road closes at first water (0.15 m), safe ground is dry ground 500 m beyond the flood, the deadline is the
latest departure that reaches it minus 15 minutes. It is not the routing module, which needs the depth snapshots
of every member. A click on the map shows the way to safe ground with the same search as the console
(`shared/plan.js`); `?dam=4012&lat=42.40&lon=12.86` opens a dam with a place. `?dam=4012` opens one dam,
`?check=malpasset` and `?check=bimont` the two checks without a map layer. `data/flood/kakhovka/` is not shown on a page.

## Damage page

`damage/index.html` shows the damage assessment from Sentinel:
the flood in South West Poland in 2024 scored against the Copernicus EMS grading, and the Kakhovka 2023 hindcast,
where the method has no skill. Every number is read from `data/damage/poland_2024.json` and
`data/damage/kakhovka_2023.json`, which are cut from the result summaries of the runs
without computing anything. The two figures are copied from the same folder. Kakhovka is shown as totals
per settlement on the right bank only.

## Location in the resident app

Two buttons under the map: "On the map" (tap a point) and "Automatic" (the device position, through the
browser's geolocation; the place then follows the device). A position outside the plan, or a refused permission,
is said in words and the place on screen stays.

## The dam in the resident app

The list in the header chooses the dam the resident lives near: Kakhovka (the full plan, the 2023 hindcast) or
one of the seven EU dams that have a simplified road plan in `data/flood/routes/` (built by
`scripts/dam_routes.py`). Another dam opens the screen before an event only: the time to leave counted from the
breach, the way to safe ground, the first road to close and the flood of the model run, pale, on the map. It has a
driving plan only, no example places and no operator areas, and is labelled "screening, not an emergency plan".
The home is kept per dam (`bc.home.<gid>`); a dam opened for the first time starts on a flooded street in the
middle of the flood. "Automatic" names another dam of the list when the device is within 80 km of it and outside
the open plan.

## Kakhovka 2023 on the dams page

`dams/?check=kakhovka` shows the flood model's hindcast of the 2023 breach from `data/flood/kakhovka/`
(reservoir level 17.0 m, nine runs): the envelope of all runs, of the runs left after Sentinel-1 and after
Sentinel-3 (`step=prior|S1|S3`), as earliest, median or latest arrival, deepest water or hours under water
(`layer=`), first water at four places, the runs with what rejected them, and the summary of the check. Every
number is read from `kakhovka.json`. The console's deadlines and routes still come from the routing module's own
flood run in `data/kakhovka/`.
