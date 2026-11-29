// Service worker for the resident app. Keeps the app and the plan on the phone (AC-11.1).
// Everything is network first: with a network the phone always gets the current files, and the
// saved copy is used only when there is no network. A cache-first shell once mixed files of two
// releases on a returning phone, which broke the page.
// The driving plan is saved at install. The walking plan is saved the first time it is opened.

const CACHE = "breachclock-citizen-v17";
const DATA = "../data/kakhovka";
const SHELL = [
  "./",
  "./index.html",
  "./app.js",
  "./style.css",
  "./manifest.webmanifest",
  "./icon.svg",
  "../shared/plan.js",
  "../shared/cases.js",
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
  // "reload" skips the browser's own HTTP cache, so the saved copy is never an older release
  event.waitUntil(
    caches.open(CACHE)
      .then((c) => c.addAll(SHELL.map((url) => new Request(url, { cache: "reload" }))))
      .then(() => self.skipWaiting()),
  );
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
  event.respondWith(
    fetch(req, { cache: "no-cache" })
      .then((res) => {
        if (res.ok) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(req, copy));
        }
        return res;
      })
      .catch(() => caches.match(req, { ignoreSearch: true })),
  );
});
