# M-05. Routes and deadlines

Turns water arrival into road closure times, departure deadlines, escape routes, zones and
the settlement ranking. Written against `docs/project/02_technical.md`, module M-05, and the
data contract in section 6.

## Run

```bash
python3 -m venv .venv
.venv/bin/pip install numpy pandas pyarrow shapely pyyaml pytest
PYTHONPATH=src PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest tests/routing -q
PYTHONPATH=src .venv/bin/python -m routing.demo        # SYNTHETIC end-to-end run
python3 -m http.server          # then open /web/console/routes_preview.html
```

`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` is only needed on a machine with ROS on the path, which
otherwise injects its own pytest plugins.

Real streets with made-up water, which is as far as the module can go before M-02 exists:

```bash
curl -A "BreachClock-routing/0.1" \
  "https://api.openstreetmap.org/api/0.6/map.json?bbox=32.68,46.60,32.76,46.66" \
  -o data/cache/team_osm/oleshky.json
PYTHONPATH=src .venv/bin/python -m routing.demo_real_roads data/cache/team_osm/oleshky.json
# then open /web/console/routes_preview.html?dam=oleshky_real_roads_synthetic_water
# and the pedestrian plan at the same URL with &profile=walk
```

The map answers for any point you click, at any moment on the slider. `index.json` carries
the whole plan as flat arrays and, with it, the road graph: every edge with its travel time
and the moment it closes. The page then searches that graph itself, from the clicked point
at the time the slider shows, over the roads the water has not taken yet. Move the slider and
the route changes, because it is a new search and not a stored answer: out of the flood while
that is still possible, otherwise to the driest ground still in reach, and when nothing is
reachable any more the card says the highest floor is the only answer left. A target has to be
at least ten centimetres drier than where the person stands, so nobody is sent to wade for
nothing.

The search is the specification's own rule 3, forwards instead of backwards: an edge can be
entered only before it closes. The plan's `deadline_s` stays what it was, the latest moment to
set off, and the card shows both: how long is left, and where the road goes right now.

On the Kakhovka hindcast, asked at four moments for the same 120 flooded places: at T+0 and
T+6 every one of them can still drive out; by T+12, 70 % can, 3 % are sent to high ground and
26 % have nowhere left to go; by T+20 only 23 % can get out. The water raster is a separate
PNG with the arrival minute in every pixel, recoloured in the browser as the clock moves.

The same map lives on the project site at `site/live.html`: the site header, then the map over
the whole screen, with the case buttons and the explanation of the zones folded into the panel
so the page never scrolls away from the thing it is about. That page and the development page
under `web/console/` run the same engine, `site/js/routes.js`, so there is one implementation
and not two that drift apart. The site reads its own packed copy of the plan:

```bash
PYTHONPATH=src .venv/bin/python scripts/site_bundle.py \
  --plan data/plans/kakhovka_hindcast_2023 --name kakhovka --within-m 2000
```

That keeps only the arrays the page reads, strips the road identifiers, and drops safe nodes
more than 2 km from any flooded one, which no route ends at anyway: 3.6 MB instead of 9, and
the same answers (checked by routing the same 120 places over both graphs). It writes to
`site/plan/`, not `site/data/`, because `.gitignore` drops every folder called `data` and the
site has to carry its copy into the repository.

Checking one point without a browser, which is the fastest way to see the module work:

```bash
PYTHONPATH=src .venv/bin/python -m routing.ask \
  --plan data/plans/kakhovka_hindcast_2023 --lonlat 32.7151 46.6296
```

It prints what the resident app would show: the deadline in local time and as an offset, the
street to leave by, the road that closes first and when, the range across scenarios, the water
depth at the point, and for someone with no way out the high ground and the water there.

The Overpass API is the better source for a whole region, but it refuses queries whenever it
is at capacity, which it was at the time of writing. The OpenStreetMap API serves one bbox at
a time and is enough for a town.

## Speed at Kakhovka scale

Measured on a lattice of 64 516 nodes and 128 524 edges over a 700 by 700 grid of 100 m
cells, 15 scenarios: closure grid 0.13 s per scenario, closure per edge 0.16 s per scenario,
deadline search 0.38 s per scenario, whole plan 8.9 s, writing the files 0.8 s. So a full
recomputation is about 15 s, and the per-scenario searches are independent if that ever has
to come down. The first version took 6.4 s per scenario just to read closure under the
roads, which is why the lookup is vectorised.

## Modules

| File | What it does |
|---|---|
| `graph.py` | road graph, travel time from the speed table in `configs/params.yaml` |
| `closure.py` | rule 1: first time the depth in a cell under the road exceeds the threshold |
| `safe_zone.py` | rule 2: flood envelope, buffer, mainland rule, node flags |
| `refuge.py` | where to go when there is no way out: the driest ground the roads still reach |
| `model_io.py` | reading the flood model output (M-02) and turning depths into closure times |
| `run.py` | the entry point for a real dam: model output plus roads, out comes a plan |
| `deadline.py` | rules 3 to 6: backward search from the safe zone, ensemble, blocked edges, margin |
| `reports.py` | rule 6: which field report may change the plan, and why a rejected one did not |
| `streets.py` | deadline per street and the road to name after "via" |
| `clock.py` | seconds from the breach to a wall clock, only when the plan knows the breach time |
| `zones.py` | rule 7: classes A, B, C and the polygons for `zones.geojson` |
| `ranking.py` | AC-05.6: GHS-POP summed over cells water reaches before the threshold |
| `plan.py` | assembles the plan and writes the files of section 6 |
| `export.py` | GeoJSON layers for the map: roads, deadlines, routes |
| `masks.py` | cells that must not close a road: permanent water and model artefacts |
| `osm.py` | road graph from an OpenStreetMap extract, projection to and from the local UTM zone |
| `demo.py` | SYNTHETIC domain so the chain and the map can be reviewed before M-01 and M-02 |
| `demo_real_roads.py` | real OpenStreetMap streets with SYNTHETIC water, to check the road half |
| `ask.py` | the card for one point, for checking a plan from the command line |
| `water.py` | the arrival raster as a PNG the page plays back in time |

Point lookup for AC-05.5 is `graph.nearest_node`, which snaps a position to the node whose
deadline, route and bottleneck apply to it. Turning a street name into a position is
geocoding and belongs to another module.

## Where the numbers come from

Every threshold in `configs/params.yaml` carries its source next to it. The full citations:

| Number | Value | Source |
|---|---|---|
| Car cannot pass | 0.30 m | Smith, Modra, Tucker, Cox (2017), *Vehicle Stability Testing for Flood Flows*, UNSW Water Research Laboratory TR2017/07. Small passenger vehicles, under 4.3 m and 1250 kg: limiting still water depth 0.30 m, limiting velocity 3.0 m/s, stability limit D x V = 0.3, limiting depth in fast flow 0.15 m. [PDF](https://www.unsw.edu.au/content/dam/pdfs/engineering/civil-environmental/water-research-laboratory/publications/WRL-TR2017-07-Vehicle-Stability-Testing-for-Flood-Flows.pdf). Reviewed in Shand, Cox, Blacka, Smith (2011), *ARR Project 10 Stage 2* [PDF](https://arr.ga.gov.au/__data/assets/pdf_file/0018/40572/ARR_Project_10_Stage2_Report_Final.pdf). Public safety version: [NWS Turn Around Don't Drown](https://www.weather.gov/safety/flood-turn-around-dont-drown), 12 inches of moving water floats most cars |
| Cannot pass on foot, and the limit for a refuge | 0.25 m | Defra and Environment Agency, *Flood Risks to People*, FD2320/TR2 Table 13.1 (2008): still water over 0.25 m is "danger for some (i.e. children)"; at 0.25 m the hazard stays low only below 0.30 m/s. Hazard rating HR = d x (v + 0.5) + DF, bands under 0.75 low, 0.75 to 1.25 dangerous for some, 1.25 to 2.0 dangerous for most, over 2.0 dangerous for all. [Defra note](https://assets.publishing.service.gov.uk/government/uploads/system/uploads/attachment_data/file/181441/risktopeople.pdf), [band table](https://n-somerset.gov.uk/sites/default/files/2024-08/CD%20K10%20Supplementary%20Note%20on%20Flood%20Hazard%20Ratings.pdf) |
| Ground counts as wet | 0.15 m | Russo, Gomez, Macchione (2013), *Natural Hazards*: for subjects of 50 to 60 kg, depths of 0.09 to 0.16 m with velocities of 1.5 to 2 m/s already cause loss of stability. [DOI](https://doi.org/10.1007/s11069-013-0702-2) |
| Margin before the deadline | 15 min | HEC-LifeSim models warning issuance delay plus mobilisation curves rather than one number ([USACE](https://usace-rmc.github.io/RMC-Software-Documentation/docs/desktop-applications/lifesim/users-guide/v1.0/emergency-planning-data)). The warning bands of [DSO-99-06](https://damfailures.org/sites/default/files/wp-pdf/DSO-99-06.pdf), inherited by [RCEM 2015](https://www.usbr.gov/damsafety/documents/RCEM-Methodology2015.pdf), start at 15 minutes, the shortest warning either method treats as adequate |
| Walking speed | 5 km/h | 1.39 m/s, the usual unimpeded pace. Li, Song, Zhang, Bode (2026), *Acta Polytechnica CTU Proceedings* 57, 226-238, 188 participants at 0, 0.35, 0.60 and 0.90 m: speed fell 38.6 % for men and 44.8 % for women between dry ground and 0.35 m. [DOI](https://doi.org/10.14311/APP.2026.57.0226). So walking through water is nearer 3 km/h and this value is optimistic by about 1.7 |
| Less than an hour | 60 min | The warning bands of DSO-99-06 and RCEM 2015 above: under 15 minutes, 15 to 60, over 60, with fatality rates falling across them |

What has no measurement behind it, and is labelled as such in the file: the car speeds by road
class, the 500 m safety buffer, the street percentile and the settlement radius, all carried
over from the earlier Kakhovka run; the bridge assumption; and the artefact distances, which
belong to the dam and the model rather than to this module.

Two honest limitations in using these sources:

1. All the vehicle and pedestrian criteria are depth together with velocity. We close a road
   on depth alone, so where the model gives velocities above about 3 m/s for cars, or above
   0.3 m/s for people, the real limit is shallower and our closure time is too late. The
   model produces velocities, so this can be fixed, and it is the next thing worth doing.
2. The Defra bands are written for planning permission in England, not for an evacuation in
   progress. They are the most defensible published boundary we found for standing water,
   not a law of nature.

## Readings of the specification that need confirmation

1. Rule 3 says you must enter an edge before it closes. The deadline is therefore
   `min(t_close(edge), deadline(next node) - travel time)`. This is what AC-05.1 encodes and
   it is the default. Branch `model-and-demo` used the stricter rule, the whole edge driven
   before closure, which gives deadlines earlier by one travel time and would fail AC-05.1.
   The stricter rule is available as `traversal=CLEAR_BEFORE_CLOSE`.
2. Rule 7 does not say what a flooded node that still has a route is. Here it is class A,
   because its instruction is "leave by HH:MM".
3. The ensemble deadline is the earliest across scenarios (rule 5). The exported route is the
   one from the scenario that produced that earliest deadline, recorded in `binding_scenario`.
4. `nodes.parquet` carries `lon`, `lat` and `binding_scenario` in addition to the contract
   fields, because nothing can draw a node without coordinates.

## Three different things that all look like safety

| | What it is | What it is for |
|---|---|---|
| Safe zone | dry ground at least `safe_buffer_m` outside the flood envelope of every scenario, on the mainland | where the plan sends people, and what `deadline_s` is measured to |
| Dry ground | ground the water never covers, connected to the outside | reaching it is getting out of the flood. Someone who can reach it is not trapped, even if the safe zone itself is out of reach, and then `deadline_target` says `dry_ground` |
| Island | a dry patch the flood surrounds | not an exit at all. This is where high ground is worth computing, and the only place a refuge is offered |

Keeping these apart matters. Using the safe zone to decide who is trapped called 241 people
cut off who had dry land across the street. Using any dry cell instead let people "escape"
onto a sand bar in the middle of the flood. On the Kakhovka hindcast the map holds 1 529 dry
cells that the water surrounds, with 334 road nodes on them.

## When there is no way out any more

A node in zone B has water around it and no road to the safe zone. Telling that person
nothing is the one answer the product must never give, so the plan routes them to the driest
ground the roads can still reach, with a deadline for getting there and the depth of the
water at that spot.

How the refuge is chosen: per connected part of the road network, the node with the least
water over the whole scenario ensemble, the higher one among equals. The criterion is the
water and not the height of the land, because two places at the same elevation can differ by
metres of water; elevation only breaks ties. Someone already standing on the refuge is told
exactly that, with an empty route.

`refuge_max_depth_m` is the water a person may be sent to stand in. Ground wetter than that
is not offered at all: walking kilometres into water over your head is worse than going
upstairs where you are. Whoever has nothing drier in reach keeps an empty refuge, and the
card says the honest thing instead of inventing a destination. The parameter has no value
yet, and until it does a run offers a refuge at any depth and records that in the plan note.

On the Kakhovka hindcast with a trial limit of 0.5 m: 8 refuges, 278 nodes routed to one,
142 with nowhere to go. A house with 11 m of water at the door is routed 3.25 km onto the
embankment of the M-14 road, which stays dry.

New columns in `nodes.parquet`: `water_depth_m`, `is_refuge`, `refuge_node_id`,
`refuge_deadline_s`, `refuge_route_edges`, `refuge_depth_m`, `refuge_street`. Zones carry
`n_with_refuge`. New map layers: `refuges.geojson` and `refuge_routes.geojson`.

## The "no car" profile (F-12)

The pedestrian plan is a plan of its own under `walk/`, not an extra column, because the
pedestrian network has its own nodes: it carries footways, paths and tracks that no car can
use, and drops the motorway and anything tagged `foot=no`. Walking speed is 5 km/h for every
class, a human decision recorded in `configs/params.yaml`, and it is not derated for wet
ground, crowds or carrying someone.

On the same roads a pedestrian can only get an earlier deadline than a driver. A later one is
possible and legitimate, and it means the route uses a way a car cannot take. On the Oleshky
extract that happens at 23 of 1883 shared nodes, every time over a field track. A test checks
that nothing else can produce a later deadline on foot.

What is still missing: `walk_closed_depth_m`. A car is stopped by 0.3 m of water, a person by
less, so the pedestrian profile must not reuse the car threshold. Until a value is set the
runs reuse the car closure grids and say so in `plan_meta.json`.

## Two numbers that must not be confused

`ranking.csv` carries both. `people_water_before_threshold` counts people the water reaches
within the threshold, which is what AC-05.6 asks for. `people_deadline_before_threshold`
counts people whose way out closes within it, which is what F-09 promises and what the
product is about. The second is computed by spreading node deadlines onto the population
raster over `node_influence_m`, so it only covers cells within that distance of a road.

## Still missing

- No entry point for a real dam yet. The graph side is done (`osm.py`), the water side is
  not: a real run needs the depth rasters of `data/runs/` from M-02, or the cached depth
  stacks of branch `model-and-demo`. Until then `demo_real_roads.py` puts a made-up front
  over real streets.
- No loader for `roads.parquet`, which is what M-01 will deliver once it exists.
- No population raster, so the ranking only runs on the synthetic domain. A real run needs
  GHS-POP through M-01.


- Zone polygons are not reprojected, so the map draws them only in the local metric frame.

## Same configuration, same files

Two runs of the same configuration produce byte identical files, which `tests/routing/
test_determinism.py` checks on both runs, and the deadlines do not depend on the order the
edges come in. The plan metadata deliberately carries no timestamp, only the configuration
hash and the code commit, so two plans can be compared directly. The update pipeline (M-08)
needs that to tell what a new scene actually changed.

## Limitations to state wherever the numbers are shown

- Bridges and embankments are invisible on a 100 m grid, so `ignore_mask` and the `bridge`
  flag decide which cells may close a road. Both are assumptions, not observations. A road
  tagged `bridge` in OpenStreetMap never closes, and cells of permanent water never close a
  road that crosses them.
- The distances at which the hydraulic model stops being trusted belong to the dam, not to
  this module, so `artefact_exclude_within_m` and `artefact_exclude_beyond_m` have no value
  until someone sets them. Empty means the model is trusted everywhere, which is a claim.
- Zone polygons are squares of the model grid and are projected back to longitude and
  latitude when the run knows its UTM zone. `plan_meta.json` says which frame they are in.
- No congestion and no road capacity: speeds are fixed per road class.
- Everything `demo.py` produces is synthetic and must not appear in the pitch (C-03, C-05).
