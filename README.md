# BreachClock

Dam breach plans that tell every street when to leave and which road to take. Works offline.

Built by team NeoNa at the 12th CASSINI Hackathon "EU Space for Peace & Resilience", challenge 2.

## What it does

For a dam, BreachClock runs a set of breach scenarios in advance. For every road it computes the moment the road
becomes impassable, and for every street it works back from safe ground to a departure deadline and a route.
Civil protection gets the area split into zones with an alert text drafted per zone. Residents get a plan that is
stored on the phone and works without a network. A new Sentinel scene over the dam triggers a recomputation, and
fresh routes go to phones.

Terrain, population and validation imagery come from Copernicus. Galileo provides alerts without networks, offline
positioning and verification of field reports.

## Status

Early prototype. The operator console and the resident app run on SYNTHETIC data: a fictional valley at 0°N 0°E,
with water arrival from a formula, not a model run. Every synthetic file and screen is labelled as such. The
breach model and routing are in progress.

## Run

```
python -m http.server 8000 --directory web
```

- Operator console: http://localhost:8000/console/ (self-running demo: `?demo=1`)
- Resident app: http://localhost:8000/citizen/ (open once with a network, then it works in airplane mode)

More options in [web/README.md](web/README.md).

## Tests

```
pip install pytest playwright
playwright install chromium
pytest
```

## Structure

```
web/        operator console, resident app, shared styles, synthetic demo data
tests/      acceptance tests (pytest, Playwright)
src/        breach model, routing, alerts, API (in progress)
configs/    dam and scenario configs
data/       local data, not in the repository
```

## Credits and licence

Third-party libraries, fonts and datasets are listed in [ATTRIBUTION.md](ATTRIBUTION.md).

Code is released under the [MIT License](LICENSE).
