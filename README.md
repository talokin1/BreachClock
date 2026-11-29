# BreachClock

Dam breach plans that tell every street when to leave and which road to take. Works offline.

Live site, a replay of the Kakhovka dam breach of 2023: https://talokin1.github.io/BreachClock/

## What it does

For a dam, BreachClock runs a set of breach scenarios in advance. For every road it computes the moment the road
becomes impassable, and for every street it works back from safe ground to a departure deadline and a route.
Civil protection gets the area split into zones with an alert text drafted per zone. Residents get a plan that is
stored on the phone and works without a network. A new Sentinel scene over the dam triggers a recomputation, and
fresh routes go to phones.

Terrain, population and validation imagery come from Copernicus. Galileo provides alerts without networks, offline
positioning and verification of field reports.

## Run

```
python -m http.server 8000 --directory web
```

- Home page: http://localhost:8000/
- Operator console: http://localhost:8000/console/ (self-running replay: `?demo=1`)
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
web/        operator console, resident app, shared styles, the Kakhovka plan
tests/      acceptance tests (pytest, Playwright)
src/hydro/  flood model of a dam breach: arrival time and depth
scripts/    builds the simplified road plans of the dams in web/data/flood/routes/
data/       local data, not in the repository
```

## Credits and licence

Third-party libraries, fonts and datasets are listed in [ATTRIBUTION.md](ATTRIBUTION.md).

Code is released under the [MIT License](LICENSE).
