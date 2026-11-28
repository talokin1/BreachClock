# Web clients

Operator console (`console/`) and resident app (`citizen/`). Plain HTML and JavaScript, no build step.
MapLibre GL JS and the Overpass font are copied to `vendor/` so the resident app works offline.
Colours and fonts for both clients live in `shared/tokens.css`.

## Run

```
python -m http.server 8000 --directory web
```

- Demo home page, the one link we share: http://localhost:8000/
- Console: http://localhost:8000/console/
- Console demo, runs by itself: http://localhost:8000/console/?demo=1
- Resident app: http://localhost:8000/citizen/ (open once with a network, then it works in airplane mode)

Address parameters, for demos and tests:

| Parameter | Where | What it does |
|---|---|---|
| `theme=dark` or `theme=light` | both | forces a theme. Without it the theme follows the device |
| `t=3120` | both | seconds since the breach. In the resident app it pins the start of the clock, in the console it sets the timeline |
| `event=0` | resident app | shows the screen before an event |
| `mode=live` or `mode=drill` | console | opens in that mode |
| `demo=1` | console | runs the demo script by itself |

The resident app counts time left as the deadline from the plan minus the time since `event.breach_at`. On the
SYNTHETIC plan the clock is simulated and starts 52 min after the breach, because the breach time in that file is fictional.

To test the resident app on a phone, serve over HTTPS or from `localhost`, because service workers and GNSS need a secure origin.

## Data

Until routes and the API exist, both clients read SYNTHETIC files from `synthetic/`:

- `synthetic/plan.json` is the resident's offline package
- `synthetic/console.json` is the operator data

Both are produced by `python web/tools/make_synthetic.py`. The valley is fictional and placed at 0°N 0°E. Water
arrival is a formula, not a model run. Every file has `"synthetic": true` and the screens show a SYNTHETIC label.
These numbers must not go into the pitch.

When real results exist, only `PLAN_URL` in `citizen/app.js` and `DATA_URL` in `console/app.js` change.

## Proposed file contents (to agree with routes)

The technical specification fixes only `version` and `created_at` for `plan.json`. The clients currently expect
the following. Field names follow `nodes.parquet` and `edges.parquet` from section 6.

| Field | In | Content |
|---|---|---|
| `synthetic`, `hindcast` | both | labels shown on screen |
| `dam` | both | `dam_id`, `name`, `lonlat` |
| `event` | both | `breach_at` (ISO time) and `utc_offset_min`, used to turn seconds into clock time. Without it the app shows the screen before an event |
| `nodes[]` | both | fields of `nodes.parquet` plus `name`, `lonlat`, `population`, `flood_s`, and the walking profile `deadline_s_walk`, `deadline_range_s_walk`, `route_edges_walk`, `first_closing_edge_walk` |
| `edges[]` | both | `edge_id`, `u`, `v`, `name`, `bridge`, `length_m`, `travel_time_s`, `travel_time_walk_s`, `t_close_s`, `geometry` (list of lon, lat). The console also uses `t_close_by_scenario`. `bridge` marks the edges that get a label and a tick on the timeline |
| `scenario_count` | plan | number of scenarios, for the line "Earliest of N scenarios" |
| `zones` | both | `zones.geojson` |
| `featured_node` | both | street opened by default, for the demo |
| `scenarios`, `time_max_s` | console | scenario list and slider length |
| `water` | console | cells with arrival time per scenario `a_S1`, `a_S2`, … (vectorised `arrival_time.tif`) |
| `ranking` | console | from `ranking.csv` |
| `alerts` | console | per zone `cap_text`, `status`, `camf_bits`, `camf_decoded` |
| `reports` | console | field reports with `trust`, `osnma_status`, `reported_s`, `position` |
| `after_report` | console | nodes and edges recomputed after each report. Will be replaced by an API call |

## Tests

```
pip install pytest playwright
python -m playwright install chromium
python -m pytest tests/console tests/citizen tests/site
```

## Publishing

`.github/workflows/pages.yml` publishes this folder to GitHub Pages on every push to `main` that touches `web/`.
It runs only in the public repository `talokin1/BreachClock`, where Pages source must be "GitHub Actions".
The site address is https://talokin1.github.io/BreachClock/. All paths in the site are relative, so it
works under the repository subfolder.
