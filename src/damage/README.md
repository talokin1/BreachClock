# Damage assessment (`src/damage`)

Which buildings a flood reached or damaged, from free Sentinel-1 and Sentinel-2 scenes before and
after the event, checked building by building against the Copernicus EMS grading made by
photo-interpretation of very high resolution images. Physical damage only, no money estimates
(`docs/project/02_technical.md`, section 3).

First case: the flood in South West Poland in September 2024 (Copernicus EMS activation EMSR756),
8 graded towns including Stronie Slaskie, whose dam failed on 15.09.2024.

## Method

Three protocol versions, each in its own file and results folder. Version 1
(`configs/damage_protocol.yaml`) was fixed before the first comparison with the reference. Versions 2
and 3 each fix one problem seen in the previous run and say so at the top of their file. Results and
what changed: `docs/project/results/damage_poland_2024.md`. Version 3 is the current one.

1. Sentinel-2 after the flood (21.09) against the median of clear observations on six dates before it
   (version 3; version 1 used 06.09 alone), and two Sentinel-1 pairs of one track each (03.09 to 15.09
   descending, 06.09 to 18.09 ascending), all on one 10 m UTM grid.
2. Four change flags per pixel: vegetation loss (NDVI drop of at least 0.2, mud and scoured ground),
   new open water (NDWI), radar darkening to a water-like backscatter, and radar brightening of at
   least 3 dB (water against walls).
   From version 2 the radar change is taken relative to the median change of the area, and flags
   more than 15 m above the nearest OpenStreetMap waterway (Copernicus DEM GLO-30) are dropped.
3. A building is flagged when a flagged pixel lies under its OpenStreetMap footprint or within 10 m.
4. Reference: a Copernicus EMS point within 10 m marks a footprint affected. Footprints inside the
   graded area without a point are unaffected. Points with no footprint near them count as their own
   buildings, so a building missing from OpenStreetMap still counts as a miss.
5. Scores: probability of detection (POD), false alarm ratio (FAR) and critical success index (CSI)
   per building and per 100 m block, per town and pooled, and the detection rate per damage grade.

## Run

```bash
uv pip install --python .venv/bin/python -r src/damage/requirements.txt
.venv/bin/python -m pytest tests/damage
```

The grading products are downloaded once into `data/damage/poland/cems/`, one folder per product,
unpacked into `x/`. The download path of each product is in the activation record
(`https://rapidmapping.emergency.copernicus.eu/backend/dashboard-api/public-activations/?code=EMSR756`,
field `downloadPath`).

```bash
set -a; . ./.env; set +a          # SH_CLIENT_ID and SH_CLIENT_SECRET of a CDSE Sentinel Hub client
P=configs/damage_protocol_v3.yaml
PYTHONPATH=src .venv/bin/python -m damage fetch --root data/damage/poland --protocol $P
PYTHONPATH=src .venv/bin/python -m damage run --root data/damage/poland --protocol $P
PYTHONPATH=src .venv/bin/python -m damage.figures --root data/damage/poland --protocol $P --signal sentinel2
```

`fetch` reads small Sentinel windows, OpenStreetMap buildings and waterways and two Copernicus DEM
tiles, and keeps what it already has. `run` writes `results/v{version}/summary.json` (all scores) and
`results/v{version}/buildings.gpkg` (every building with its reference grade and each flag) under the
root. `damage.figures` draws each town with every building coloured found, missed or false alarm.

## Kakhovka 2023, HINDCAST

`src/damage/kakhovka.py` applies the version 3 method to the Kakhovka breach against the REACH counts
per settlement (right bank, aggregates only), protocol `configs/damage_protocol_kakhovka.yaml`. Result:
no skill, see `docs/project/results/damage_kakhovka_2023.md` in the team repository.

```bash
PYTHONPATH=src .venv/bin/python -m damage.kakhovka fetch --root data/damage/kakhovka
PYTHONPATH=src .venv/bin/python -m damage.kakhovka run --root data/damage/kakhovka
```

## Limits

- A Sentinel pixel is 10 m. A single house is at the limit of what it resolves, so block scores
  are given next to building scores.
- The radar pass on the flood day was at 05:01 UTC, before the Stronie Slaskie dam failed.
- Cleanup had started by 21.09. Mud removed from streets and gardens is no longer visible.
- OpenStreetMap coverage decides which unaffected buildings are counted.
