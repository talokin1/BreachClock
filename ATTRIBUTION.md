# Third-party libraries, datasets and services

Everything external that we use is recorded here. Open resources are allowed, but must be credited honestly.

| Name | Type | Link | Licence | Purpose | Added by |
|---|---|---|---|---|---|
| Copernicus Sentinel data | dataset | https://dataspace.copernicus.eu | Copernicus data policy (free use with attribution) | | |
| OpenStreetMap | dataset | https://www.openstreetmap.org | ODbL | road graph inside the Kakhovka plan in `web/data/kakhovka/` (built by the routing module), rivers and lakes raster | Yakiv Arkhypov, Mykola Bovan |
| Montserrat | font | https://github.com/google/fonts/tree/main/ofl/montserrat | SIL OFL 1.1 | BreachClock wordmark in `pitch/logo.svg`, converted to outlines | Mykola Bovan |
| OpenStreetMap standard tile layer | service | https://operations.osmfoundation.org/policies/tiles/ | map data ODbL, tiles under the OSMF tile usage policy | basemap under the plan in the operator console, as on the routing module's own page. Loaded from tile.openstreetmap.org at view time, not stored | Mykola Bovan |
| MapLibre GL JS 4.7.1 | library | https://github.com/maplibre/maplibre-gl-js | BSD-3-Clause | map in the console and the resident app, copied to `web/vendor/maplibre-gl/` with its licence so the app works offline | Mykola Bovan |
| Overpass and Overpass Mono | font | https://github.com/RedHatOfficial/Overpass | SIL OFL 1.1 | text in the console and the resident app, latin subset copied to `web/vendor/overpass/` with its licence so the app works offline | Mykola Bovan |
| OSNMAlib | library | https://github.com/Algafix/OSNMA | EUPL-1.2 | its run results are shown in the console (`web/data/kakhovka/osnma.json`). The library itself is not in this repository | Mykola Bovan |
| Galileo EWSS Common Alert Message Format, issue 1.2 | specification | https://www.gsc-europa.eu/node/7779 | public document | field layout of the 122-bit messages in `web/data/kakhovka/alerts.json` | Mykola Bovan |
| pytest | library | https://pytest.org | MIT | acceptance tests | Mykola Bovan |
| Playwright for Python | library | https://playwright.dev/python | Apache-2.0 | browser acceptance tests for the console and the resident app (offline mode, network requests) | Mykola Bovan |
| Copernicus EMS Rapid Mapping, activation EMSR756 (flood in South West Poland, 2024) | dataset | https://rapidmapping.emergency.copernicus.eu/EMSR756 | Copernicus data policy, free use with attribution: "Copernicus Emergency Management Service (© 2024 European Union), EMSR756" | reference grading behind the scores on the damage page `web/damage/`, computed by `src/damage` on the `damage` branch | Molfarion, Mykola Bovan |
| REACH and UADamage, residential damage in seven settlements after the Kakhovka dam flooding (2023) | document | https://repository.impact-initiatives.org/document/reach/e8444745/UKR2310_Kakhovka_residential_damage_factsheet.pdf | public report, cited | reference of the Kakhovka hindcast on the damage page, totals per settlement only | Molfarion, Mykola Bovan |
| ESA WorldCover 10 m 2021 v200 | dataset | https://esa-worldcover.org | CC BY 4.0, "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium" | built-up area in the Kakhovka hindcast on the damage page | Molfarion, Mykola Bovan |
| Copernicus DEM GLO-30 | dataset | https://spacedata.copernicus.eu/collections/copernicus-digital-elevation-model | Copernicus DEM licence, free use with attribution: "© DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved" | terrain filter in the damage results shown on `web/damage/` | Molfarion, Mykola Bovan |

Attribution wording for slides: "Contains modified Copernicus Sentinel data [year]".
