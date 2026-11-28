# Third-party libraries, datasets and services

Everything external that we use is recorded here. Open resources are allowed, but must be credited honestly.

| Name | Type | Link | Licence | Purpose | Added by |
|---|---|---|---|---|---|
| Copernicus Sentinel data | dataset | https://dataspace.copernicus.eu | Copernicus data policy (free use with attribution) | | |
| OpenStreetMap | dataset | https://www.openstreetmap.org | ODbL | road graph inside the Kakhovka plan in `web/data/kakhovka/` (built by the routing module), rivers and lakes raster | Yakiv Arkhypov, Mykola Bovan |
| Montserrat | font | https://github.com/google/fonts/tree/main/ofl/montserrat | SIL OFL 1.1 | BreachClock wordmark in `pitch/logo.svg`, converted to outlines | Mykola Bovan |
| MapLibre GL JS 4.7.1 | library | https://github.com/maplibre/maplibre-gl-js | BSD-3-Clause | map in the console and the resident app, copied to `web/vendor/maplibre-gl/` with its licence so the app works offline | Mykola Bovan |
| Overpass and Overpass Mono | font | https://github.com/RedHatOfficial/Overpass | SIL OFL 1.1 | text in the console and the resident app, latin subset copied to `web/vendor/overpass/` with its licence so the app works offline | Mykola Bovan |
| OSNMAlib | library | https://github.com/Algafix/OSNMA | EUPL-1.2 | its run results are shown in the console (`web/data/kakhovka/osnma.json`). The library itself is not in this repository | Mykola Bovan |
| Galileo EWSS Common Alert Message Format, issue 1.2 | specification | https://www.gsc-europa.eu/node/7779 | public document | field layout of the 122-bit messages in `web/data/kakhovka/alerts.json` | Mykola Bovan |
| pytest | library | https://pytest.org | MIT | acceptance tests | Mykola Bovan |
| Playwright for Python | library | https://playwright.dev/python | Apache-2.0 | browser acceptance tests for the console and the resident app (offline mode, network requests) | Mykola Bovan |
| CDSE STAC catalogue | service | https://stac.dataspace.copernicus.eu | CDSE Terms and Conditions | finding new Sentinel scenes over a dam (update pipeline) | Molfarion |
| CDSE Sentinel Hub Process API | service | https://sh.dataspace.copernicus.eu | CDSE Terms and Conditions | NDWI and VV backscatter of the reservoir box for the change assessment (update pipeline) | Molfarion |
| Overpass API | service | https://overpass-api.de | public service, data under ODbL (OpenStreetMap) | reservoir outline of Lago del Salto, OSM relation 15512833, for the update pipeline survey | Molfarion |
| Copernicus DEM GLO-30 | dataset | https://dataspace.copernicus.eu | Copernicus DEM licence (free use with attribution) | terrain correction of Sentinel-1 inside Sentinel Hub (update pipeline) | Molfarion |
| NumPy | library | https://numpy.org | BSD-3-Clause | arrays, water mask, quality checks | Molfarion |
| PyYAML | library | https://pyyaml.org | MIT | reading configuration files | Molfarion |
| Requests | library | https://requests.readthedocs.io | Apache-2.0 | HTTP calls to CDSE | Molfarion |
| rasterio | library | https://rasterio.readthedocs.io | BSD-3-Clause | reading GeoTIFF rasters, UTM bounds, rasterising the reservoir outline | Molfarion |
| pandas | library | https://pandas.pydata.org | BSD-3-Clause | reading nodes.parquet for the offline package | Molfarion |
| PyArrow | library | https://arrow.apache.org | Apache-2.0 | Parquet engine for pandas | Molfarion |

Attribution wording for slides: "Contains modified Copernicus Sentinel data [year]".
