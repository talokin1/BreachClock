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

Attribution wording for slides: "Contains modified Copernicus Sentinel data [year]".
