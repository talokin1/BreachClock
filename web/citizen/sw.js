// Service worker for the resident app. Keeps the app and the plan on the phone (AC-11.1).
// App files: cache first. Plan data: network first, so a fresh plan replaces the old one,
// and the saved copy is used when there is no network.
// The driving plan is saved at install. The walking plan is saved the first time it is opened.

const CACHE = "breachclock-citizen-v3";
const DATA = "../data/kakhovka";
const SHELL = [
  "./",
  "./index.html",
  "./app.js",
  "./style.css",
  "./manifest.webmanifest",
  "./icon.svg",
  "../shared/plan.js",
  "../shared/tokens.css",
  "../vendor/overpass/overpass-latin-wght-normal.woff2",
  "../vendor/maplibre-gl/maplibre-gl.js",
  "../vendor/maplibre-gl/maplibre-gl.css",
  `${DATA}/car/map.json`,
  `${DATA}/car/index.json`,
  `${DATA}/car/water.png`,
  `${DATA}/car/safe.png`,
  `${DATA}/car/standing_water.png`,
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.includes("/data/")) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
          return res;
        })
        .catch(() => caches.match(req)),
    );
    return;
  }

  event.respondWith(
    caches.match(req, { ignoreSearch: true }).then((hit) => hit || fetch(req).then((res) => {
      const copy = res.clone();
      caches.open(CACHE).then((c) => c.put(req, copy));
      return res;
    })),
  );
});
