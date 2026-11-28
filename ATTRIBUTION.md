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
| Copernicus EMS Rapid Mapping, activation EMSR756 (flood in South West Poland, 2024) | dataset | https://rapidmapping.emergency.copernicus.eu/EMSR756 | Copernicus data policy, free use with attribution: "Copernicus Emergency Management Service (© 2024 European Union), EMSR756" | reference damage grading of buildings (areas 13-20) to check `src/damage` | Molfarion |
| Copernicus Sentinel-1 GRD and Sentinel-2 L2A through CDSE Sentinel Hub | service | https://dataspace.copernicus.eu | Copernicus data policy; CDSE terms of use | before and after scenes for `src/damage` | Molfarion |
| Copernicus DEM GLO-30 | dataset | https://copernicus-dem-30m.s3.amazonaws.com (open copy of https://spacedata.copernicus.eu/collections/copernicus-digital-elevation-model) | Copernicus DEM licence, free use with attribution: "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA" | height above the nearest waterway in `src/damage` | Molfarion |
| Overpass API | service | https://overpass-api.de | public service, data under ODbL (OpenStreetMap) | building footprints for the 8 graded towns in `src/damage` | Molfarion |
| NumPy | library | https://numpy.org | BSD-3-Clause | raster arithmetic in `src/damage` | Molfarion |
| pandas | library | https://pandas.pydata.org | BSD-3-Clause | tables in `src/damage` | Molfarion |
| rasterio | library | https://github.com/rasterio/rasterio | BSD-3-Clause | reading scenes, rasterising footprints in `src/damage` | Molfarion |
| GeoPandas | library | https://geopandas.org | BSD-3-Clause | building footprints and reference points in `src/damage` | Molfarion |
| Shapely | library | https://github.com/shapely/shapely | BSD-3-Clause | footprint geometry in `src/damage` | Molfarion |
| pyogrio | library | https://github.com/geopandas/pyogrio | MIT | reading the grading shapefiles in `src/damage` | Molfarion |
| pyproj | library | https://github.com/pyproj4/pyproj | MIT | coordinate transforms in `src/damage` | Molfarion |
| SciPy | library | https://scipy.org | BSD-3-Clause | growing flag masks in `src/damage` | Molfarion |
| Requests | library | https://requests.readthedocs.io | Apache-2.0 | calls to Sentinel Hub, Overpass and Copernicus EMS in `src/damage` | Molfarion |
| PyYAML | library | https://pyyaml.org | MIT | reading `configs/damage_protocol.yaml` | Molfarion |
| Matplotlib | library | https://matplotlib.org | PSF-based Matplotlib licence (BSD-compatible) | figures of the damage results | Molfarion |
| ESA WorldCover 10 m 2021 v200 | dataset | https://esa-worldcover.org (open copy at https://esa-worldcover.s3.eu-central-1.amazonaws.com) | CC BY 4.0, "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium" | built-up area of settlements in the Kakhovka hindcast, `src/damage/kakhovka.py` | Molfarion |
| Microsoft Global ML Building Footprints | dataset | https://github.com/microsoft/GlobalMLBuildingFootprints | ODbL | building footprints where present in the Kakhovka hindcast, `src/damage/kakhovka.py` | Molfarion |
| REACH and UADamage, residential damage in seven settlements after the Kakhovka dam flooding (2023) | document | https://repository.impact-initiatives.org/document/reach/e8444745/UKR2310_Kakhovka_residential_damage_factsheet.pdf | public report, cited | reference counts per settlement for the Kakhovka hindcast in `configs/damage_protocol_kakhovka.yaml` | Molfarion |

Attribution wording for slides: "Contains modified Copernicus Sentinel data [year]".
