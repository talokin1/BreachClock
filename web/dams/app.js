// BreachClock dams page (web/dams). Reads the results of the flood model in ../data/flood:
// the screening of 113 EU dams, the 9 member ensembles of 5 dams, and the checks of the model
// against Copernicus EMS (Salto, Turano), the Malpasset failure of 1959 and the French PPI of
// Bimont. The page computes nothing: it colours the rasters and shows the numbers of the files.

(function () {
  "use strict";

  const DATA = "../data/flood";
  const $ = (id) => document.getElementById(id);
  const esc = BC.esc;
  const n0 = (x) => (x === null || x === undefined ? "none" : Math.round(Number(x)).toLocaleString("en"));
  const f1 = (x) => (x === null || x === undefined ? "none" : Number(x).toFixed(1));
  // hours as "25 min" or "1 h 40 min"
  const hm = (h) => {
    if (h === null || h === undefined) return "dry";
    const m = Math.round(h * 60);
    return m < 60 ? `${m} min` : m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m / 60} h`;
  };
  const params = new URLSearchParams(location.search);

  // First water after the breach, and the deepest water: the bands and their colours.
  const ARRIVAL = { unit: "min", stops: [30, 60, 120, 240, 480, 960],
    colours: ["#7f0000", "#c0392b", "#e67e22", "#f1c40f", "#27ae60", "#1f9d8f", "#1f5fbf"],
    text: ["under 30 min", "30 to 60 min", "1 to 2 h", "2 to 4 h", "4 to 8 h", "8 to 16 h", "later"] };
  const ARRIVAL_SHORT = { unit: "s", stops: [300, 600, 1200, 1800, 2700, 3600],
    colours: ARRIVAL.colours, text: ["under 5 min", "5 to 10 min", "10 to 20 min", "20 to 30 min", "30 to 45 min", "45 to 60 min", "later"] };
  const DEPTH = { unit: "dm", stops: [5, 10, 20, 50, 100],
    colours: ["#c6dbef", "#9ecae1", "#6baed6", "#3182bd", "#08519c", "#08306b"],
    text: ["under 0.5 m", "0.5 to 1 m", "1 to 2 m", "2 to 5 m", "5 to 10 m", "over 10 m"] };
  const DURATION = { unit: "h", stops: [3, 6, 12, 24, 30],
    colours: ["#fde0c5", "#f8b58b", "#f2855d", "#d9544d", "#a3305a", "#5c1a4a"],
    text: ["under 3 h", "3 to 6 h", "6 to 12 h", "12 to 24 h", "24 to 30 h", "longer"] };
  const QA = { ok: "#111111", warn: "#b86e00", fail: "#9a9c9e" };
  const LAYER_NAMES = {
    arrival: "First water", depth: "Deepest water",
    earliest: "Earliest of 9 members", median: "Median", latest: "Latest",
    cems: "Copernicus EMS", matched: "Ours, same breach", worst: "Ours, earliest of 18",
  };

  // The dams of the header list: the ones with an ensemble or a check, which also have roads.
  const FEATURED = [3866, 3798, 4043, 1350, 3737, 4012, 4018];
  const state = { routes: {}, plan: null, planGid: null, node: -1, t: 0, eu: null, byGid: {}, showcase: {}, cems: {}, malpasset: null, bimont: null,
    map: null, view: "list", dam: null, layer: "arrival", country: "", extra: null };

  const hex = (h) => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
  // A raster of values (R * 256 + G) painted in bands, as a canvas.
  async function paint(url, ramp) {
    const img = await BC.getImageData(url);
    const rgb = ramp.colours.map(hex);
    const c = document.createElement("canvas");
    c.width = img.width;
    c.height = img.height;
    const out = c.getContext("2d").createImageData(img.width, img.height);
    for (let p = 0; p < img.data.length; p += 4) {
      if (img.data[p + 3] === 0) continue;
      const v = img.data[p] * 256 + img.data[p + 1];
      let k = 0;
      while (k < ramp.stops.length && v >= ramp.stops[k]) k++;
      out.data[p] = rgb[k][0]; out.data[p + 1] = rgb[k][1]; out.data[p + 2] = rgb[k][2]; out.data[p + 3] = 215;
    }
    c.getContext("2d").putImageData(out, 0, 0);
    return c;
  }
  function legend(ramp, title) {
    $("legend").innerHTML = (title ? `<span><b>${esc(title)}</b></span>` : "") +
      (ramp ? ramp.colours.map((c, i) => `<span><i style="background:${c}"></i>${ramp.text[i]}</span>`).join("") : "") +
      (!ramp ? Object.entries({ ok: "Dam, checks passed", warn: "Checks passed with warnings", fail: "Run failed the checks" })
        .map(([k, t]) => `<span><i class="dot" style="background:${QA[k]}"></i>${t}</span>`).join("") : "");
  }

  // ---------- map ----------
  let floodToken = 0;
  async function showFlood(url, bounds, ramp, title) {
    const map = state.map, token = ++floodToken;
    const canvas = url ? await paint(url, ramp) : null;
    if (token !== floodToken) return; // a newer layer was asked for meanwhile
    if (map.getLayer("flood")) map.removeLayer("flood");
    if (map.getSource("flood")) map.removeSource("flood");
    if (canvas) {
      map.addSource("flood", { type: "image", url: canvas.toDataURL(), coordinates: BC.corners(bounds) });
      map.addLayer({ id: "flood", type: "raster", source: "flood",
        paint: { "raster-fade-duration": 0, "raster-resampling": "nearest", "raster-opacity": 0.8 } }, "towns");
    }
    legend(canvas ? ramp : null, canvas ? title : "");
    document.body.dataset.flood = canvas ? url : "";
  }
  function setTowns(list) {
    state.map.getSource("towns").setData({ type: "FeatureCollection", features: (list || []).filter((t) => t.lat && t.lon).map((t) => ({
      type: "Feature", properties: { name: t.name }, geometry: { type: "Point", coordinates: [t.lon, t.lat] } })) });
  }
  function initMap() {
    const map = new maplibregl.Map({
      container: "map", style: BC.osmStyle(BC.cssVar("--map-land")),
      bounds: [[-10.5, 35.5], [28.5, 58.5]], fitBoundsOptions: { padding: 30 },
      attributionControl: false, dragRotate: false,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
    map.addControl(new maplibregl.AttributionControl({ compact: false }), "top-right");
    state.map = map;
    // as soon as the style is in: the dams do not wait for the basemap tiles
    return new Promise((resolve) => map.once("style.load", () => {
      map.addSource("towns", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      map.addLayer({ id: "towns", type: "circle", source: "towns",
        paint: { "circle-radius": 4, "circle-color": "#ffffff", "circle-stroke-color": "#111111", "circle-stroke-width": 1.5 } });
      map.addSource("dams", { type: "geojson", data: { type: "FeatureCollection", features: state.eu.dams.map((d) => ({
        type: "Feature", properties: { gid: d.gid, qa: d.qa, name: d.name, pop: d.pop_first_water_lt1h || 0 },
        geometry: { type: "Point", coordinates: [d.lon, d.lat] } })) } });
      map.addLayer({ id: "dams", type: "circle", source: "dams", paint: {
        "circle-radius": ["interpolate", ["linear"], ["sqrt", ["get", "pop"]], 0, 5, 360, 13],
        "circle-color": ["match", ["get", "qa"], "ok", QA.ok, "warn", QA.warn, QA.fail],
        "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 } });
      map.on("click", "dams", (e) => openDam(e.features[0].properties.gid));
      // the way to safe ground from the clicked place, where the dam has a road plan
      map.addSource("route", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      map.addLayer({ id: "route-casing", type: "line", source: "route", filter: ["==", ["geometry-type"], "LineString"],
        layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#ffffff", "line-width": 9 } });
      map.addLayer({ id: "route", type: "line", source: "route", filter: ["==", ["geometry-type"], "LineString"],
        layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": "#111111", "line-width": 5 } });
      map.addLayer({ id: "route-ends", type: "circle", source: "route", filter: ["==", ["geometry-type"], "Point"], paint: {
        "circle-radius": ["case", ["==", ["get", "end"], 1], 6, 8],
        "circle-color": ["case", ["==", ["get", "end"], 1], "#111111", "#ffffff"],
        "circle-stroke-color": ["case", ["==", ["get", "end"], 1], "#ffffff", "#111111"],
        "circle-stroke-width": ["case", ["==", ["get", "end"], 1], 2, 4] } });
      map.on("click", (e) => {
        if (state.view !== "dam" || !state.plan) return;
        if (map.queryRenderedFeatures(e.point, { layers: ["dams"] }).length) return;
        selectPoint(e.lngLat.lat, e.lngLat.lng);
      });
      map.on("mouseenter", "dams", () => { map.getCanvas().style.cursor = "pointer"; });
      map.on("mouseleave", "dams", () => { map.getCanvas().style.cursor = ""; });
      resolve();
    }));
  }
  const fit = (b) => state.map.fitBounds([[b[0][1], b[0][0]], [b[1][1], b[1][0]]], { padding: 40, duration: 600 });

  // ---------- views ----------
  function url(q) {
    history.replaceState(null, "", q ? `?${q}${params.get("tiles") === "0" ? "&tiles=0" : ""}` : location.pathname + (params.get("tiles") === "0" ? "?tiles=0" : ""));
  }

  function listView() {
    state.view = "list";
    state.kFit = false;
    state.dam = null;
    state.plan = null;
    state.node = -1;
    if (state.map.getSource("route")) drawRoute(null);
    $("switch").value = "";
    document.body.dataset.plan = "";
    document.body.dataset.view = "list";
    url("");
    const eu = state.eu, qa = eu.qa_counts;
    const countries = [...new Set(eu.dams.map((d) => d.country))].sort();
    const rows = eu.dams.filter((d) => !state.country || d.country === state.country)
      // runs that failed their checks go last: their numbers are not to be trusted
      .sort((a, b) => (a.qa === "fail") - (b.qa === "fail") || (b.pop_first_water_lt1h || 0) - (a.pop_first_water_lt1h || 0))
      .map((d) => `<tr class="click" data-gid="${d.gid}"><td>${esc(d.name)}${d.qa !== "ok" ? ` <span class="qa ${d.qa}">${d.qa.toUpperCase()}</span>` : ""}</td>
        <td>${esc(d.country)}</td><td class="num">${n0(d.pop_first_water_lt1h)}</td><td class="num">${f1(d.flooded_km2)}</td></tr>`).join("");
    const show = Object.values(state.showcase).map((s) => `<a data-gid="${s.gid}"><b>${esc(s.name)}, ${esc(s.country)}</b>
      <span>First water within an hour for ${n0(s.pop_first_water_lt1h.min)} to ${n0(s.pop_first_water_lt1h.max)} people, depending on the member.</span></a>`).join("");
    const cems = Object.values(state.cems).map((c) => `<a data-gid="${c.gid}"><b>${esc(c.dam)} against Copernicus EMS</b>
      <span>Our earliest member is ahead of or level with the reference on ${Math.round(c.stats.share_ahead * 100)}% of its flooded area; ${Math.round(c.stats.share_missed * 100)}% of it we miss.</span></a>`).join("");
    const m = state.malpasset, b = state.bimont;
    $("panel").innerHTML = `
      <section class="sec"><h1>${eu.dams.length} dams, one breach each</h1>
        <p class="muted">${esc(eu.scenario)}. The same model and the same rules for every dam. It is a first look at where a failure would reach people fastest, not an official emergency plan.</p>
        <div class="kpis"><div><b id="kpi-ok">${qa.ok}</b><span>runs passed every check</span></div>
          <div><b id="kpi-warn">${qa.warn}</b><span>passed with warnings</span></div>
          <div><b id="kpi-fail">${qa.fail}</b><span>failed and are marked so</span></div></div></section>
      <section class="sec"><h2>Dams by people reached within the first hour</h2>
        <div class="row" style="margin:0 0 10px"><select id="country" aria-label="Country"><option value="">All countries</option>
          ${countries.map((c) => `<option ${c === state.country ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
        <table id="dams"><thead><tr><th>Dam</th><th>Country</th><th class="num">People, first water under 1 h</th><th class="num">Flooded, km²</th></tr></thead><tbody>${rows}</tbody></table>
        <p class="muted small" style="margin-top:10px">People: ${esc(eu.population)}.</p></section>
      <section class="sec"><h2>The deadline comes from an ensemble</h2>
        <p class="muted small">For five dams, nine runs each with different breach sizes and roughness. The earliest arrival over all of them sets the deadline.</p>
        <div class="checks" id="showcase" style="margin-top:12px">${show}</div></section>
      <section class="sec"><h2>How the model was checked</h2>
        <div class="checks" id="checks">${cems}
          ${state.kakhovka ? `<a data-check="kakhovka"><b>Kakhovka, Ukraine, 2023: a real failure seen from space</b>
            <span>Hindcast 2023. ${state.kakhovka.members.length} runs with the reservoir level of ${state.kakhovka.dam.reservoir_start_level_m} m, narrowed by Sentinel-1 and Sentinel-3, then compared with Landsat 9.</span></a>` : ""}
          <a data-check="malpasset"><b>Malpasset, France, 1959: a real failure</b>
            <span>Observed times at three transformers and high water marks. Our wave is about ${Math.abs(m.summary.dB_pct).toFixed(0)}% early at the far transformers; high water marks within ${m.summary.P_rmse_m} m (RMSE).</span></a>
          <a data-check="bimont"><b>${esc(b.dam)}, France: against the official plan (PPI)</b>
            <span>First water at ${b.points.length} points of the French emergency plan, ours next to theirs.</span></a></div></section>`;
    showFlood(null);
    setTowns([]);
    state.map.setLayoutProperty("dams", "visibility", "visible");
    state.map.fitBounds([[-10.5, 35.5], [28.5, 58.5]], { padding: 30, duration: 600 });
  }

  function layersOf(d) {
    const out = [];
    if (d.layers && d.layers.arrival) for (const k of ["arrival", "depth"]) out.push({ key: k, file: `${DATA}/${d.path}${d.layers[k].file}`, bounds: d.bounds, ramp: k === "depth" ? DEPTH : ARRIVAL });
    const s = state.showcase[d.gid];
    if (s) for (const k of ["earliest", "median", "latest"]) out.push({ key: k, file: `${DATA}/showcase/${s.slug}/${s.layers[k].file}`, bounds: s.bounds, ramp: ARRIVAL });
    const c = state.cems[d.gid];
    if (c) for (const k of ["cems", "matched", "worst"]) out.push({ key: k, file: `${DATA}/cems/${c.slug}/${c.layers[k].file}`, bounds: c.bounds, ramp: ARRIVAL });
    return out;
  }

  // ---------- the way to safe ground ----------
  const NEAR_M = 1500; // a click farther than this from every road of the plan gets no answer
  function drawRoute(c) {
    const features = [];
    if (c) {
      features.push({ type: "Feature", properties: { end: 0 }, geometry: { type: "Point", coordinates: c.lonlat } });
      if (c.coords.length > 1) {
        features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: c.coords } });
        features.push({ type: "Feature", properties: { end: 1 }, geometry: { type: "Point", coordinates: c.coords[c.coords.length - 1] } });
      }
    }
    if (state.map.getSource("route")) state.map.getSource("route").setData({ type: "FeatureCollection", features });
  }
  function answer() {
    return state.plan && state.node >= 0 ? state.plan.answer(state.node, state.t) : null;
  }
  function routeCard() {
    const plan = state.plan, c = answer();
    if (!c) return state.node === -2
      ? `<p class="muted small" id="route-none">No road of this plan is near that point. Click closer to the flood.</p>`
      : `<p class="muted small" id="route-hint">Click any place on the map to see the way to safe ground and when to leave.</p>`;
    const T = BC.fmtT, name = c.street || "Unnamed road";
    const first = plan.n.deadline[c.node] === null ? null : c.deadline;
    let body;
    if (c.kind === "safe") body = `<p class="leave"><b id="route-deadline">Safe ground</b></p><p class="muted small">At least ${plan.meta.safe_buffer_m} m beyond the flood of this run.</p>`;
    else if (c.kind === "dry") body = `<p class="leave"><b id="route-deadline">Stay ready</b></p><p class="muted small">The water of this run does not reach this road.</p>`;
    else if (c.kind === "nowhere" || c.kind === "stay") body = `<p class="leave"><b id="route-deadline" class="act">No road out</b></p>` +
      `<p class="muted small">At ${T(state.t)} every road from here to safe ground is under water.${first !== null ? ` The way out closed at ${T(first + plan.meta.margin_s)}.` : ""} Go up and wait for rescue.</p>`;
    else {
      const travel = c.travelS < 60 ? "under 1 min" : BC.fmtDuration(c.travelS);
      body = `<p class="leave"><span>Leave by</span><b id="route-deadline" class="${c.kind === "last" ? "act" : ""}">${T(c.deadline)}</b></p>` +
        (c.kind === "last" ? `<p class="muted small">Past the deadline. The route still works at ${T(state.t)}, but barely.</p>` : "") +
        `<p class="small" id="route-via">Via ${esc(c.names.slice(0, 4).join(", ") || "the route on the map")}${c.names.length > 4 ? " and on" : ""}. ` +
        `${(c.lengthM / 1000).toFixed(1)} km, ${esc(travel)} by car.</p>` +
        (c.bottleneck ? `<p class="small">Closes first: <b>${esc(c.bottleneck.name || "unnamed road")}</b> at ${T(c.bottleneck.t)}.</p>` : "");
    }
    return `<h2 id="route-street" data-kind="${c.kind}">${esc(name)}</h2>${body}`;
  }
  function routeSection() {
    const plan = state.plan;
    if (!plan) return "";
    const max = Math.ceil((plan.meta.last_close_s || 3600) / 300) * 300;
    return `<section class="sec" id="route-sec"><h2>The way to safe ground</h2>
      <div class="timerow"><label class="small muted" for="route-time">Moment after the breach</label>
        <input type="range" id="route-time" min="0" max="${max}" step="300" value="${Math.min(state.t, max)}"><b id="route-t">${BC.fmtT(state.t)}</b></div>
      <div id="route-card">${routeCard()}</div>
      <p class="muted small" style="margin-top:12px" id="route-rule">Simplified plan on ${esc(plan.meta.raster)}: a road closes when first water (0.15 m) reaches it,
        safe ground is dry ground ${plan.meta.safe_buffer_m} m beyond the flood, and the deadline keeps ${plan.meta.margin_s / 60} minutes in hand.
        The full routing model, as for Kakhovka, has not been run for this dam. Roads © OpenStreetMap contributors.</p></section>`;
  }
  function updateRoute() {
    const c = answer();
    drawRoute(c);
    const card = $("route-card");
    if (card) card.innerHTML = routeCard();
    if ($("route-t")) $("route-t").textContent = BC.fmtT(state.t);
    document.body.dataset.route = c ? c.kind : "";
  }
  // the whole route in view, close enough to read the streets
  function showRoute() {
    const c = answer();
    if (!c) return;
    const pts = c.coords.length > 1 ? c.coords : [c.lonlat];
    let w = Infinity, e = -Infinity, s = Infinity, n = -Infinity;
    for (const [x, y] of pts) { w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y); }
    state.map.fitBounds([[w, s], [e, n]], { padding: 90, maxZoom: 15, duration: 600 });
  }
  function selectPoint(lat, lon) {
    const near = state.plan.nearest(lat, lon, 1);
    state.node = near.metres > NEAR_M ? -2 : near.index;
    updateRoute();
    if (state.map.getZoom() < 12) showRoute();
    const sec = $("route-sec");
    if (sec) sec.scrollIntoView({ block: "nearest" });
  }
  async function loadPlan(gid) {
    state.plan = null;
    state.planGid = null;
    state.node = -1;
    state.t = 0;
    if (!state.routes[gid]) return;
    const file = await BC.getJSON(`${DATA}/routes/${gid}.json`);
    if (!state.dam || state.dam.gid !== gid) return; // another dam was opened meanwhile
    state.plan = new BC.Plan(file.meta, file.index);
    state.planGid = gid;
  }

  function openDam(gid, layer, point) {
    const d = state.byGid[gid];
    if (!d) return listView();
    state.view = "dam";
    state.dam = d;
    document.body.dataset.view = "dam";
    const layers = layersOf(d);
    const s = state.showcase[d.gid], c = state.cems[d.gid];
    // by default the layer the road plan is built on: the earliest arrival of the ensemble
    state.layer = layers.find((l) => l.key === layer) ? layer : c ? "worst" : s ? "earliest" : "arrival";
    url(`dam=${d.gid}`);
    $("switch").value = FEATURED.includes(d.gid) ? `dam:${d.gid}` : "";
    state.plan = null;
    state.node = -1;
    drawRoute(null);
    renderDam();
    document.body.dataset.plan = "";
    loadPlan(d.gid).then(() => {
      if (!state.plan || state.planGid !== d.gid) return;
      if (point) state.node = state.plan.nearest(point[0], point[1], 1).index;
      renderDam();
      updateRoute();
      if (point) showRoute();
      document.body.dataset.plan = String(d.gid);
    }).catch(() => { /* the dam keeps its flood layers without routes */ });
    if (d.bounds) fit(d.bounds); else state.map.easeTo({ center: [d.lon, d.lat], zoom: 10 });
  }

  function renderDam() {
    const d = state.dam, layers = layersOf(d), s = state.showcase[d.gid], c = state.cems[d.gid];
    const active = layers.find((l) => l.key === state.layer);
    const buttons = layers.map((l) => `<button type="button" class="btn${l.key === state.layer ? " on" : ""}" data-layer="${l.key}" aria-pressed="${l.key === state.layer}">${esc(LAYER_NAMES[l.key])}</button>`).join("");
    const reasons = d.qa_reasons.length ? `<ul class="reasons">${d.qa_reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : "";
    let towns;
    if (c) {
      towns = `<h2>Towns: first water, ours against Copernicus EMS</h2>
        <table id="towns"><thead><tr><th>Town</th><th class="num">Copernicus EMS</th><th class="num">Ours, same breach</th><th class="num">Ours, earliest of ${c.stats.members}</th></tr></thead><tbody>
        ${c.towns.map((t) => `<tr><td>${esc(t.name)}</td><td class="num">${hm(t.cems_h)}</td><td class="num">${hm(t.matched_h)}</td><td class="num"><b>${hm(t.worst_h)}</b></td></tr>`).join("")}</tbody></table>
        <p class="muted small" style="margin-top:10px">Reference: ${esc(c.reference)}. A plan is safe when our earliest time is not later than the reference.</p>`;
    } else if (s) {
      towns = `<h2>Towns: first water over the ${s.n_members} members</h2>
        <table id="towns"><thead><tr><th>Town</th><th class="num">Earliest</th><th class="num">Median</th><th class="num">Latest</th></tr></thead><tbody>
        ${s.towns.map((t) => `<tr><td>${esc(t.name)}</td><td class="num"><b>${hm(t.earliest_h)}</b></td><td class="num">${hm(t.median_h)}</td><td class="num">${hm(t.latest_h)}</td></tr>`).join("")}</tbody></table>
        <p class="muted small" style="margin-top:10px">${esc(s.deadline_rule)}.</p>`;
    } else {
      towns = `<h2>Towns: first water after the breach</h2>` + (!layers.length
        ? `<p class="muted small">The run failed its checks and gives no times.</p>` : d.towns && d.towns.length
        ? `<table id="towns"><thead><tr><th>Town</th><th class="num">People</th><th class="num">First water</th><th class="num">Deepest, m</th></tr></thead><tbody>
          ${d.towns.map((t) => `<tr><td>${esc(t.name)}</td><td class="num">${n0(t.pop)}</td><td class="num"><b>${hm(t.first_water_h)}</b></td><td class="num">${f1(t.max_depth_m)}</td></tr>`).join("")}</tbody></table>`
        : `<p class="muted small">No town in the flooded area.</p>`);
    }
    const stats = c ? `<section class="sec" id="cems-stats"><h2>Against Copernicus EMS</h2>
        <div class="kpis"><div><b>${Math.round(c.stats.share_ahead * 100)}%</b><span>of the reference area where our earliest member is not late</span></div>
          <div><b>${Math.round(c.stats.share_missed * 100)}%</b><span>of the reference area we do not flood</span></div>
          <div><b>${c.stats.zone_csi.toFixed(2)}</b><span>overlap of the flooded areas (CSI), same breach</span></div></div></section>` : "";
    $("panel").innerHTML = `
      <section class="sec"><button type="button" class="btn back" id="back">All dams</button>
        <h1 id="dam-name">${esc(d.name)} <span class="qa ${d.qa}">${d.qa === "ok" ? "CHECKS PASSED" : d.qa.toUpperCase()}</span></h1>
        <p class="muted">${esc(d.country)}${d.river ? `, river ${esc(d.river)}` : ""}</p>${reasons}
        <dl class="facts">
          <dt>Dam</dt><dd>${esc(d.kind)}, ${n0(d.height_m)} m high, reservoir ${n0(d.volume_mcm)} million m³</dd>
          <dt>Breach in the model</dt><dd>${esc(d.breach.rule)}</dd>
          <dt>Peak flow</dt><dd>${n0(d.q_peak_m3s)} m³/s</dd>
          <dt>Flooded</dt><dd>${f1(d.flooded_km2)} km², of it built-up ${f1(d.built_flooded_km2)} km²</dd>
          <dt>People in the flooded area</dt><dd id="dam-pop">${n0(d.pop_exposed)} (estimate)</dd>
          <dt>First water under 1 h</dt><dd>${n0(d.pop_first_water_lt1h)} people (estimate)</dd>
        </dl>
        ${layers.length ? `<div class="row" id="layers">${buttons}</div>` : `<p class="muted small" style="margin-top:10px">This run flooded nothing, so there is no map.</p>`}</section>
      ${routeSection()}
      ${stats}
      <section class="sec">${towns}</section>`;
    if (active) showFlood(active.file, active.bounds, active.ramp, LAYER_NAMES[active.key]); else showFlood(null);
    setTowns(c ? c.towns : layers.length ? d.towns : []);
    document.body.dataset.layer = active ? active.key : "";
  }

  function malpassetView() {
    state.view = "malpasset";
    document.body.dataset.view = "malpasset";
    url("check=malpasset");
    const m = state.malpasset;
    const tr = m.transformers.map((t) => `<tr><td>Transformer ${esc(t.id)}</td><td class="num">${n0(t.observed_s)} s</td><td class="num"><b>${n0(t.model_s)} s</b></td></tr>`).join("");
    const others = Object.entries(m.other_codes).filter(([, v]) => v.B).map(([name, v]) =>
      `<tr><td>${esc(name)}</td><td class="num">${v.A} s</td><td class="num">${v.B} s</td><td class="num">${v.C} s</td></tr>`).join("");
    $("panel").innerHTML = `
      <section class="sec"><button type="button" class="btn back" id="back">All dams</button>
        <h1>Malpasset, 1959</h1><p class="muted">${esc(m.event)}. ${esc(m.run)}.</p>
        <canvas id="malpasset-img" style="width:100%;height:auto;margin-top:12px;border:1px solid var(--rule);image-rendering:pixelated"></canvas>
        <p class="muted small">Deepest water in our run, on the local grid of the test case (not on the map).</p></section>
      <section class="sec"><h2>When the wave cut the three transformers</h2>
        <table id="transformers"><thead><tr><th></th><th class="num">Observed</th><th class="num">Our model</th></tr></thead><tbody>${tr}</tbody></table>
        <p class="muted small" style="margin-top:10px">Our wave is early, by ${Math.abs(m.summary.dB_pct)}% at B and ${Math.abs(m.summary.dC_pct)}% at C. For a deadline, early is the safe side.</p></section>
      <section class="sec"><h2>High water marks</h2>
        <dl class="facts"><dt>Police marks P1 to P17</dt><dd>bias ${m.summary.P_bias_m} m, RMSE ${m.summary.P_rmse_m} m</dd>
          <dt>Physical model gauges S6 to S14</dt><dd>bias ${m.summary.S_bias_m} m, RMSE ${m.summary.S_rmse_m} m</dd>
          <dt>Marks our model leaves dry</dt><dd>${esc(m.summary.P_dry.join(", "))}</dd></dl>
        <h2 style="margin-top:18px">Other codes at the transformers</h2>
        <table><thead><tr><th>Code</th><th class="num">A</th><th class="num">B</th><th class="num">C</th></tr></thead><tbody>${others}</tbody></table>
        <p class="muted small" style="margin-top:10px">${esc(m.observed_source)}.</p></section>`;
    paint(`${DATA}/malpasset/${m.layers.depth.file}`, DEPTH).then((c) => {
      const el = $("malpasset-img");
      if (!el) return;
      el.width = c.width; el.height = c.height;
      el.getContext("2d").drawImage(c, 0, 0);
    });
    showFlood(null);
    setTowns([]);
    legend(DEPTH, "Deepest water");
  }

  // ---------- Kakhovka 2023: the flood model against what the satellites saw ----------
  const K_LAYERS = [["earliest", "Earliest arrival", ARRIVAL], ["median", "Median arrival", ARRIVAL], ["latest", "Latest arrival", ARRIVAL],
    ["depth", "Deepest water", DEPTH], ["flood_duration", "Hours under water", DURATION]];
  const K_STEPS = { prior: "All runs", S1: "After Sentinel-1", S3: "After Sentinel-3" };
  const hAfter = (h) => (h === null || h === undefined ? "dry" : `T+${f1(h)} h`);
  function kakhovkaView(step, layer) {
    const k = state.kakhovka;
    if (!k) return listView();
    state.view = "kakhovka";
    document.body.dataset.view = "kakhovka";
    const steps = k.narrowing.filter((s) => K_STEPS[s.step]);
    const cur = steps.find((s) => s.step === step) || steps[steps.length - 1];
    const lay = K_LAYERS.find((l) => l[0] === layer) || K_LAYERS[0];
    state.kStep = cur.step;
    state.kLayer = lay[0];
    url(`check=kakhovka&step=${cur.step}&layer=${lay[0]}`);
    $("switch").value = "check:kakhovka";
    const layers = cur.layers || k.envelope.layers;
    const btn = (attr, key, text, on) => `<button type="button" class="btn${on ? " on" : ""}" data-${attr}="${key}" aria-pressed="${on}">${esc(text)}</button>`;
    const last = steps[steps.length - 1];
    const points = k.points.map((p) => {
      const a = cur.points[p.id];
      return `<tr><td>${esc(p.name)}</td><td class="num"><b>${hAfter(a.earliest_h)}</b></td><td class="num">${hAfter(a.latest_h)}</td></tr>`;
    }).join("");
    const out = {};
    for (const s of k.narrowing) for (const m of s.rejected) out[m] = K_STEPS[s.step] ? K_STEPS[s.step].replace("After ", "") : s.step;
    const members = k.members.map((m) => `<tr><td>${esc(m.label)}</td><td class="num">${n0(m.q_peak_m3s)}</td>` +
      `<td class="num">${m.s1_front_km === null ? "none" : n0(m.s1_front_km)}</td><td class="num">${f1(m.reservoir_drop_m["31"])}</td>` +
      `<td>${out[m.label] ? `<span class="muted">out: ${esc(out[m.label])}</span>` : "<b>kept</b>"}</td></tr>`).join("");
    const o = k.observations, c = k.comparison_operator_level;
    const rules = k.narrowing.filter((s) => s.step !== "prior").map((s) => `<li>${esc(s.rule)}.</li>`).join("");
    $("panel").innerHTML = `
      <section class="sec"><button type="button" class="btn back" id="back">All dams</button>
        <h1>Kakhovka, 2023</h1><p class="muted">${esc(k.event)}. <span class="qa">HINDCAST 2023</span></p>
        <p class="small" style="margin-top:8px">${esc(k.note)}</p>
        <div class="kpis"><div><b id="k-runs">${cur.active.length} of ${k.members.length}</b><span>runs left at this step</span></div>
          <div><b>${f1(c.q_peak_thousand_m3s[0])} to ${f1(c.q_peak_thousand_m3s[1])}</b><span>peak flow, thousand m³/s</span></div>
          <div><b>${f1(c.landsat_csi[0] * 100)} to ${f1(c.landsat_csi[1] * 100)}%</b><span>match with Landsat 9 at T+${f1(o.landsat9.t_h)} h (CSI)</span></div></div>
        <div class="row" id="k-steps">${steps.map((s) => btn("kstep", s.step, K_STEPS[s.step], s === cur)).join("")}</div>
        <div class="row" id="k-layers">${K_LAYERS.filter((l) => layers[l[0]]).map((l) => btn("klayer", l[0], l[1], l === lay)).join("")}</div>
        <p class="muted small" style="margin-top:10px">${esc(cur.rule)}.</p></section>
      <section class="sec"><h2>First water at four places</h2>
        <table id="k-points"><thead><tr><th>Place</th><th class="num">Earliest run</th><th class="num">Latest run</th></tr></thead><tbody>${points}</tbody></table>
        <p class="muted small" style="margin-top:10px">${esc(k.first_water_rule)}, over the ${cur.active.length} runs of this step.</p></section>
      <section class="sec"><h2>The runs and what the satellites left of them</h2>
        <table id="k-members"><thead><tr><th>Run</th><th class="num">Peak, m³/s</th><th class="num">Front at T+${f1(o.sentinel1.t_h)} h, km</th><th class="num">Reservoir drop at T+31 h, m</th><th></th></tr></thead><tbody>${members}</tbody></table>
        <p class="muted small" style="margin-top:10px">Sentinel-1 saw the front ${n0(o.sentinel1.front_km)} km from the dam. The operator reported a drop of at least ${o.operator_reservoir_drop_m_at_least["31"]} m at T+31 h.</p>
        <ul class="reasons">${rules}</ul></section>
      <section class="sec"><h2>What the check says</h2><p class="small" id="k-summary">${esc(k.summary)}</p>
        <p class="muted small">${esc(k.setup)}.</p>
        <p class="muted small">The deadlines and routes of the <a href="../console/">operator console</a> come from the routing module's own flood run of this event, not from this one.</p></section>`;
    showFlood(`${DATA}/kakhovka/${cur.layers_path}${layers[lay[0]].file}`, k.bounds, lay[2], `${lay[1]}: ${K_STEPS[cur.step]}`);
    setTowns(k.points);
    state.map.setLayoutProperty("dams", "visibility", "none");
    if (state.kFit !== true) { fit(k.bounds); state.kFit = true; }
  }

  function bimontView() {
    state.view = "bimont";
    document.body.dataset.view = "bimont";
    url("check=bimont");
    const b = state.bimont;
    const rows = b.points.map((p) => {
      const auto = p.N.auto, exc = p.N.exc_kind5925, ens = p.ensemble.exc_kind5925;
      return `<tr><td>${esc(p.place)}<br><span class="muted small">${esc(p.commune)}</span></td><td class="num">${p.ppi_min === null ? "none" : f1(p.ppi_min)}</td>
        <td class="num">${auto && auto.front_min !== null && auto.front_min !== undefined ? f1(auto.front_min) : "dry"}</td>
        <td class="num"><b>${exc && exc.front_min !== null && exc.front_min !== undefined ? f1(exc.front_min) : "dry"}</b></td>
        <td class="num">${ens && ens.min !== null && ens.min !== undefined ? `${f1(ens.min)} to ${f1(ens.max)}` : "dry"}</td></tr>`;
    }).join("");
    $("panel").innerHTML = `
      <section class="sec"><button type="button" class="btn back" id="back">All dams</button>
        <h1>${esc(b.dam)}, ${esc(b.country)}</h1>
        <p class="muted">${esc(b.reference)}.</p></section>
      <section class="sec"><h2>First water, minutes after the failure</h2>
        <table id="ppi"><thead><tr><th>Point</th><th class="num">PPI</th><th class="num">Ours, automatic</th><th class="num">Ours, arch dam</th><th class="num">Ensemble, arch dam</th></tr></thead><tbody>${rows}</tbody></table>
        <p class="muted small" style="margin-top:10px">Automatic: ${esc(b.variants.auto)}. Arch dam: ${esc(b.variants.exc_kind5925)}.</p></section>`;
    showFlood(null);
    setTowns([]);
  }

  $("panel").addEventListener("click", (e) => {
    if (e.target.id === "back") return listView();
    const layer = e.target.closest("[data-layer]");
    if (layer) { state.layer = layer.dataset.layer; return renderDam(); }
    const check = e.target.closest("[data-check]");
    if (check) return check.dataset.check === "malpasset" ? malpassetView() : check.dataset.check === "kakhovka" ? kakhovkaView() : bimontView();
    const ks = e.target.closest("[data-kstep]");
    if (ks) return kakhovkaView(ks.dataset.kstep, state.kLayer);
    const kl = e.target.closest("[data-klayer]");
    if (kl) return kakhovkaView(state.kStep, kl.dataset.klayer);
    const dam = e.target.closest("[data-gid]");
    if (dam) return openDam(Number(dam.dataset.gid));
  });
  $("panel").addEventListener("input", (e) => {
    if (e.target.id === "route-time") { state.t = Number(e.target.value); updateRoute(); }
  });
  $("switch").addEventListener("change", (e) => {
    const v = e.target.value;
    if (v === "kakhovka") location.href = "../console/";
    else if (v === "check:kakhovka") kakhovkaView();
    else if (v === "all") listView();
    else if (v.startsWith("dam:")) openDam(Number(v.slice(4)));
  });
  $("panel").addEventListener("change", (e) => {
    if (e.target.id === "country") { state.country = e.target.value; listView(); }
  });

  async function start() {
    const J = BC.getJSON;
    const [eu, index, malpasset, bimont, salto, turano, routes] = await Promise.all([
      J(`${DATA}/eu/index.json`), J(`${DATA}/showcase/index.json`), J(`${DATA}/malpasset/malpasset.json`),
      J(`${DATA}/ppi/bimont.json`), J(`${DATA}/cems/salto/compare.json`), J(`${DATA}/cems/turano/compare.json`),
      J(`${DATA}/routes/index.json`).catch(() => ({}))]);
    state.routes = routes;
    state.kakhovka = await J(`${DATA}/kakhovka/kakhovka.json`).catch(() => null);
    const ensembles = await Promise.all(index.dams.map((d) => J(`${DATA}/${d.path}ensemble.json`)));
    Object.assign(state, { eu, malpasset, bimont });
    for (const d of eu.dams) state.byGid[d.gid] = d;
    for (const s of ensembles) state.showcase[s.gid] = s;
    state.cems[salto.gid] = { ...salto, slug: "salto" };
    state.cems[turano.gid] = { ...turano, slug: "turano" };
    $("switch").innerHTML = `<option value="">Places and dams</option><option value="kakhovka">Kakhovka dam, operator console</option>` +
      (state.kakhovka ? `<option value="check:kakhovka">Kakhovka 2023, flood model check</option>` : "") +
      `<optgroup label="Other dams">` + FEATURED.filter((g) => state.byGid[g]).map((g) =>
        `<option value="dam:${g}">${esc(state.byGid[g].name)}, ${esc(state.byGid[g].country)}</option>`).join("") +
      `<option value="all">All ${eu.dams.length} dams in the EU</option></optgroup>`;
    await initMap();
    if (params.get("check") === "malpasset") malpassetView();
    else if (params.get("check") === "kakhovka") kakhovkaView(params.get("step"), params.get("layer"));
    else if (params.get("check") === "bimont") bimontView();
    else if (params.get("dam")) {
      const lat = Number(params.get("lat")), lon = Number(params.get("lon"));
      openDam(Number(params.get("dam")), params.get("layer"), params.get("lat") && Number.isFinite(lat) && Number.isFinite(lon) ? [lat, lon] : null);
    }
    else listView();
    document.body.dataset.ready = "1";
  }
  start().catch((err) => {
    $("panel").innerHTML = `<section class="sec">Could not load the dams: ${esc(err.message)}</section>`;
  });
})();
