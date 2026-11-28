// BreachClock operator console (web/console). Plan, Live, Drill.
// Reads the plan of the routing module and the outputs of the alert and Galileo work.
// Later the same data comes from the API (src/api).
// The console computes no water and no deadlines. It shows them, and searches the road graph
// of the plan for the route that is still open at the moment on the timeline.

(function () {
  "use strict";

  const DATA = "../data/kakhovka";
  const OPERATOR = "duty.officer";
  const SOON_S = 3 * 3600;   // "closes within 3 h" colour on the map, display only
  const HOUSE = { lat: 46.62956, lon: 32.71511 }; // example house of the routing module, Oleshky
  const PLACES = [           // labels only, the plan carries no place names
    { name: "Kakhovka dam", lonlat: [33.3715, 46.7765], strong: true },
    { name: "Nova Kakhovka", lonlat: [33.375, 46.752] },
  ];
  const ZONES = {
    A: "Leave by the deadline",
    B1: "Go to high ground",
    B2: "Shelter upstairs",
    B: "Cut off",
    C: "Stay informed",
  };
  // zone of a road node in the plan (index = zone code). Zone name only: the card says the rest.
  const ZONE_OF_NODE = ["Outside the zones", "Planned zone A", "Planned zone B1", "Planned zone B2", "Planned zone C", "Planned zone B"];
  // Road width on the map: wider than the shared default at low zoom, so the roads that close
  // later still read on the fitted overview.
  const ROAD_WIDTH = ["interpolate", ["linear"], ["zoom"], 9, 1.0, 11, 1.4, 12, 1.6, 15, 3];
  const LABEL_CLEAR_PX = 60;  // town labels hide this close to the selected point
  const LABEL_MAX_ZOOM = 12.5; // and above this zoom
  const BNECK_CLEAR_PX = 40;  // the "closes" label hides this close to the selected point or the report pin
  const BNECK_MERGE_PX = 60;  // on the same street this close, one label says both
  const SEL_LABEL_BELOW = [0, 14], SEL_LABEL_ABOVE = [0, -32]; // offsets of the street name (anchor top)
  const PIN_CLEAR_PX = 19;    // the report pin (33 px tall) clears a name above the point from this far below
  const ZONES_MAX_ZOOM = 12;  // zone fills only on the overview (they are coarse cells)
  const EVAC_LABEL_MIN_ZOOM = 11;
  const TIME_COALESCE_MS = 150; // a burst of time jumps restyles the road network once

  BC.initTheme();
  const params = new URLSearchParams(location.search);
  const PROFILE = params.get("profile") === "walk" ? "walk" : "car";
  const CASES = window.BC_CASES || [];
  const $ = (id) => document.getElementById(id);
  const esc = BC.esc;
  const n0 = (x) => Number(x).toLocaleString("en");
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);

  const state = {
    plan: null, zones: null, islands: null, streets: [], alerts: null, report: null, osnma: null, stats: null,
    mode: "plan",
    t: 0,
    selected: -1,
    confirmed: null,      // second of the confirmation
    town: null,           // town whose alert is shown
    approved: {},         // "town|type" -> second of approval
    reportDone: false,
    reportT: null,        // second the operator confirmed the report
    caseId: null,         // example place on show, until another point is picked
    log: [],
    playing: null,
    map: null, layers: null, markers: [], pin: null,
    routeSentKey: "", routeDrawnKey: "", routeMarks: null,
  };

  // ---------- helpers ----------
  const isEvent = () => state.mode === "live" || state.mode === "drill";
  const exercise = () => (state.mode === "drill" ? " (EXERCISE)" : "");
  const at = (s) => (s === null || s === undefined ? "none" : state.plan.dayClock(s) || BC.fmtT(s));
  const hours = (h) => (h === null || h === undefined ? null : h * 3600);
  const caseT = (c) => Math.round(c.t / 300) * 300;
  // operator actions; kind 1 sorts after "received" lines (kind 0) of the same second
  function logAt(t, text) { state.log.push({ t, text: `${OPERATOR} ${text}`, kind: 1 }); }
  function addLog(text) {
    logAt(state.t, text);
    renderPanel();
  }
  const approvalText = (m) => `approved the ${m.message_type.toLowerCase()} for ${m.town}${exercise()}`;
  function approve(m) {
    if (!m) return;
    state.approved[`${m.town}|${m.message_type}`] = state.t;
    addLog(approvalText(m));
  }
  function secondsOf(utc) {
    return (Date.parse(utc.replace(" ", "T") + (utc.endsWith("Z") ? "" : "Z")) - state.plan.breach.getTime()) / 1000;
  }
  function towns() {
    const seen = [];
    for (const m of state.alerts.messages) if (!seen.includes(m.town)) seen.push(m.town);
    return seen;
  }
  // the newest message for a town that exists at the moment on the timeline
  function messageFor(town) {
    const list = state.alerts.messages.filter((m) => m.town === town && secondsOf(m.generated_utc) <= state.t);
    return list.length ? list[list.length - 1] : null;
  }
  const reportAt = () => hours(state.report.time_of_report_h);
  const reportVisible = () => isEvent() && state.t >= reportAt();
  // OpenStreetMap gives some roads only their reference (M-14, O221701). Shown as "Road M-14".
  const isRoadRef = (s) => /^[A-ZАВЕКМНОРСТХ]-?\d/.test(s || "");
  const streetLabel = (s) => (isRoadRef(s) ? `Road ${s}` : s);
  const reportMid = () => {
    const e = state.report.field_report.edge_lonlat;
    return [(e[0][0] + e[1][0]) / 2, (e[0][1] + e[1][1]) / 2];
  };
  // The pin stands at the end of the reported road farther from the street it serves, so the
  // closed piece stays visible next to it.
  const reportPinAt = () => {
    const e = state.report.field_report.edge_lonlat, s = state.report.start_lonlat || reportMid();
    const d = (p) => Math.hypot(p[0] - s[0], p[1] - s[1]);
    return d(e[0]) >= d(e[1]) ? e[0] : e[1];
  };

  // ---------- map timing ----------
  // The roads restyle (the whole network goes to the GeoJSON worker again) waits a moment, so a
  // burst of time jumps (Play, demo steps, an example place) restyles once, after the small
  // route update has gone out.
  let timeTimer = 0;
  function flushTime() {
    clearTimeout(timeTimer);
    timeTimer = 0;
    if (state.layers) state.layers.setTime(state.t, SOON_S);
  }
  function scheduleTime() {
    if (!timeTimer) timeTimer = setTimeout(flushTime, TIME_COALESCE_MS);
  }
  // the closed-roads filter on the map is the one for the moment on the clock (plan.js restyles
  // per 5-minute step: ["all", [">=", c, 0], ["<=", c, t]])
  function roadsAreForNow() {
    const f = state.map.getFilter("roads-closed");
    const t = f && f[2] && f[2][2];
    return typeof t === "number" && Math.floor(t / 300) === Math.floor(state.t / 300);
  }
  // Resolves when the map has drawn what the state says (or after maxMs on a map that does not draw).
  function mapSettled(maxMs = 8000) {
    const map = state.map;
    if (!map || !state.layers) return Promise.resolve();
    flushTime();
    const t0 = performance.now();
    let calm = 0;
    return new Promise((resolve) => {
      (function check() {
        // two calm checks in a row: a restyle waiting for "idle" in plan.js has had its turn
        calm = map.loaded() && !timeTimer && roadsAreForNow() ? calm + 1 : 0;
        if (calm >= 2 || performance.now() - t0 > maxMs) return resolve();
        setTimeout(check, 100);
      })();
    });
  }
  // A big jump back in time: the red "Closed" roads of the later moment fade out (a paint change,
  // no new tiles) until the roads of the new moment are drawn, so they never show at the wrong time.
  const BACK_JUMP_S = 3600;
  function muteStaleClosures(from, to) {
    if (!state.layers || to > from - BACK_JUMP_S || state.closedMuted) return;
    state.closedMuted = true;
    state.map.setPaintProperty("roads-closed", "line-opacity", 0);
    // after the caller has drawn (the route goes out before the roads)
    Promise.resolve().then(() => mapSettled()).then(() => {
      state.closedMuted = false;
      state.map.setPaintProperty("roads-closed", "line-opacity", 1);
    });
  }
  let mapReadyResolve;
  const mapReady = new Promise((r) => { mapReadyResolve = r; });
  const routeKeyOf = (coords, out) => (coords && coords.length > 1
    ? `${out ? 1 : 0}|${coords.length}|${coords[0]}|${coords[coords.length - 1]}|${coords[coords.length >> 1]}` : "");
  // the route end and the "closes" label appear only once the route line is on the map
  function routeDrawn() {
    if (state.routeDrawnKey === state.routeSentKey) return;
    state.routeDrawnKey = state.routeSentKey;
    declutterLabels();
  }
  function blockedGeoJSON() {
    const n = state.plan.n, e = state.plan.e, features = [];
    for (const ed of state.plan.blocked.keys()) {
      features.push({ type: "Feature", properties: {},
        geometry: { type: "LineString", coordinates: [[n.lon[e.u[ed]], n.lat[e.u[ed]]], [n.lon[e.v[ed]], n.lat[e.v[ed]]]] } });
    }
    return { type: "FeatureCollection", features };
  }

  // ---------- map ----------
  function initMap() {
    const plan = state.plan;
    const map = new maplibregl.Map({
      container: "map",
      style: BC.blankStyle(BC.cssVar("--map-land")),
      bounds: plan.bounds(),
      fitBoundsOptions: { padding: { top: 30, bottom: 60, left: 30, right: 30 } },
      maxBounds: [[31.6, 46.0], [34.3, 47.3]],
      attributionControl: false,
      dragRotate: false,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
    map.addControl(new maplibregl.AttributionControl({
      compact: false,
      customAttribution: "Contains modified Copernicus Sentinel data · © OpenStreetMap contributors",
    }), "top-right");
    state.map = map;
    map.on("load", () => {
      const v = BC.cssVar;
      // The leading edge of the flood (last 30 min) in its own blue, so it does not read as a river.
      const paintWater = plan.paintWater.bind(plan);
      plan.paintWater = (now, hexOld) => paintWater(now, hexOld, v("--water-ink"));
      state.layers = BC.addPlanLayers(map, plan);
      for (const id of ["roads", "roads-closed"]) map.setPaintProperty(id, "line-width", ROAD_WIDTH);
      map.addSource("zones", { type: "geojson", data: state.zones });
      // Zones A and C as light fills, only on the overview: the zones are coarse cells, which at
      // street zoom read as blocks. The cut-off zones B are in the table, not on the map.
      for (const [id, colour, filter] of [
        ["zones-a", v("--act-ink"), ["==", ["get", "zone_class"], "A"]],
        ["zones-c", v("--soon"), ["==", ["get", "zone_class"], "C"]]]) {
        map.addLayer({ id, type: "fill", source: "zones", filter, maxzoom: ZONES_MAX_ZOOM, layout: { visibility: "none" },
          paint: { "fill-color": colour, "fill-opacity": 0.1, "fill-antialias": false } }, "roads");
      }
      map.addSource("ellipses", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      // alert area: a faint wash and a thin ink dash, unlike any road (red dashes mean a closed road)
      map.addLayer({ id: "ellipse-main-fill", type: "fill", source: "ellipses", filter: ["==", ["get", "kind"], "main"],
        paint: { "fill-color": v("--ink"), "fill-opacity": 0.06 } }, "roads");
      map.addLayer({ id: "ellipse-main", type: "line", source: "ellipses", filter: ["==", ["get", "kind"], "main"],
        paint: { "line-color": v("--ink"), "line-width": 1.5, "line-dasharray": [4, 3] } });
      // evacuation point area: the CAMF text says "the area plotted in yellow"
      map.addLayer({ id: "ellipse-evac", type: "line", source: "ellipses", filter: ["==", ["get", "kind"], "evac"],
        paint: { "line-color": v("--soon"), "line-width": 2.5 } });
      // the road a confirmed field report closed: thick red under the route
      map.addSource("blocked", { type: "geojson", data: blockedGeoJSON() });
      map.addLayer({ id: "blocked", type: "line", source: "blocked", layout: { "line-cap": "butt" },
        paint: { "line-color": v("--act-ink"), "line-width": ["interpolate", ["linear"], ["zoom"], 11, 3, 14, 6, 16, 9] } }, "route-casing");
      // on the overview a click also flies in, so the card and the route are readable
      map.on("click", (ev) => selectPoint(ev.lngLat.lat, ev.lngLat.lng, map.getZoom() < 12));
      map.on("move", declutterLabels);
      map.on("sourcedata", (e) => { if (e.sourceId === "route" && e.isSourceLoaded) routeDrawn(); });
      map.on("idle", routeDrawn);
      map.getCanvas().style.cursor = "crosshair";
      updateMap();
      flushTime(); // the first roads now, not after the coalescing delay
      // ready once the roads have been drawn for this moment, so a first look shows real roads
      mapSettled().then(() => {
        document.body.dataset.mapReady = "1";
        mapReadyResolve();
      });
    });
  }

  function el(cls, text) {
    const d = document.createElement("div");
    d.className = cls;
    if (text) d.textContent = text;
    return d;
  }
  function addMarker(lonlat, node, anchor, offset) {
    state.markers.push(new maplibregl.Marker({ element: node, anchor: anchor || "center", offset: offset || [0, 0] })
      .setLngLat(lonlat).addTo(state.map));
  }

  function card() {
    return state.selected < 0 ? null : state.plan.answer(state.selected, state.t);
  }

  function updateMap() {
    const map = state.map;
    if (!map || !state.layers) return;
    const plan = state.plan;
    // The route first: it is small and reaches the GeoJSON worker before the network restyle.
    const c = card();
    const coords = c ? c.coords : [], out = c && c.target && c.target.out;
    const rk = routeKeyOf(coords, out);
    if (rk !== state.routeSentKey) state.routeSentKey = rk; // its marks wait until the line is drawn
    state.layers.setRoute(coords, out);
    // roads by closing time (closed, closes soon, closes later, never floods): shared layer, plan.js
    scheduleTime();
    const showZones = isEvent() && state.confirmed !== null;
    state.showZones = showZones;
    for (const id of ["zones-a", "zones-c"]) map.setLayoutProperty(id, "visibility", showZones ? "visible" : "none");

    // alert area of the chosen town
    const feats = [];
    const msg = showZones && state.town ? messageFor(state.town) : null;
    if (msg) {
      feats.push({ type: "Feature", properties: { kind: "main" }, geometry: { type: "Polygon", coordinates: [BC.ellipse(msg.decoded.main_ellipse)] } });
      if (msg.decoded.secondary_ellipse_evacuation) {
        feats.push({ type: "Feature", properties: { kind: "evac" }, geometry: { type: "LineString", coordinates: BC.ellipse(msg.decoded.secondary_ellipse_evacuation) } });
      }
    }
    const ellipseKey = msg ? `${msg.town}|${msg.message_type}` : "";
    if (ellipseKey !== state.ellipseKey) {
      state.ellipseKey = ellipseKey;
      map.getSource("ellipses").setData({ type: "FeatureCollection", features: feats });
    }
    document.body.dataset.alertArea = msg ? (msg.decoded.secondary_ellipse_evacuation ? "evac" : "main") : "";

    for (const m of state.markers) m.remove();
    state.markers = [];
    state.labels = [];
    const town = (lonlat, node) => { addMarker(lonlat, node, "bottom", [0, -4]); state.labels.push({ lonlat, node }); };
    for (const p of PLACES) town(p.lonlat, el("maplbl place" + (p.strong ? " strong" : ""), p.name));
    for (const name of towns()) {
      const m = state.alerts.messages.find((x) => x.town === name);
      town([m.decoded.main_ellipse.centre_lon, m.decoded.main_ellipse.centre_lat], el("maplbl place", name));
    }
    for (const f of state.islands.features) addMarker(f.geometry.coordinates, diamond(`High ground, ${f.properties.area_ha} ha`));
    state.evacLabel = null;
    if (msg && msg.decoded.secondary_ellipse_evacuation) {
      const e2 = msg.decoded.secondary_ellipse_evacuation;
      state.evacLabel = el("maplbl zone", "Evacuation point area");
      addMarker([e2.centre_lon, e2.centre_lat], state.evacLabel, "center");
    }
    state.routeMarks = null;
    if (c) {
      const name = streetLabel(c.street) || "Selected point";
      const marks = state.routeMarks = { sel: { node: el("maplbl strong", name), text: name, merged: null }, end: null, bneck: null };
      addMarker(c.lonlat, el("nd sel"));
      addMarker(c.lonlat, marks.sel.node, "top", SEL_LABEL_BELOW);
      marks.sel.marker = state.markers[state.markers.length - 1];
      marks.sel.above = false;
      if (c.coords.length > 1) {
        const end = c.coords[c.coords.length - 1];
        marks.end = c.target.out ? el("nd safe") : diamond("Highest ground in reach", true);
        addMarker(end, marks.end);
        if (c.bottleneck && c.bottleneck.t > state.t) {
          const e = plan.e, n = plan.n, ed = c.bottleneck.edge;
          const lonlat = [(n.lon[e.u[ed]] + n.lon[e.v[ed]]) / 2, (n.lat[e.u[ed]] + n.lat[e.v[ed]]) / 2];
          const node = el("maplbl strong", `${streetLabel(c.bottleneck.name) || "Closes first"}, closes ${at(c.bottleneck.t)}`);
          marks.bneck = { lonlat, node, same: !!c.bottleneck.name && c.bottleneck.name === c.street };
          if (marks.bneck.same) marks.sel.merged = `${name}, road out closes ${at(c.bottleneck.t)}`;
          addMarker(lonlat, node, "bottom", [0, -8]);
        }
      }
    }
    updateReportPin();
    declutterLabels();
  }

  // High ground: a diamond. MapLibre owns the transform of the marker element, so the rotation
  // sits on an inner element.
  function diamond(title, big) {
    const outer = el("hgw");
    outer.title = title;
    outer.appendChild(el("hg" + (big ? " big" : "")));
    return outer;
  }

  // Town names step aside when zoomed in or next to the selected point. The marks of the route
  // wait for the route line, and the "closes" label gives way to the point and the report pin.
  function declutterLabels() {
    const map = state.map;
    if (!map || !state.labels) return;
    const zoom = map.getZoom();
    const c = state.selected >= 0 ? [state.plan.n.lon[state.selected], state.plan.n.lat[state.selected]] : null;
    const far = zoom > LABEL_MAX_ZOOM;
    const sel = c && map.project(c);
    const dist = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
    for (const l of state.labels) {
      let hide = far;
      if (!hide && sel) hide = dist(map.project(l.lonlat), sel) < LABEL_CLEAR_PX;
      l.node.style.visibility = hide ? "hidden" : "";
    }
    if (state.evacLabel) state.evacLabel.style.visibility = zoom >= EVAC_LABEL_MIN_ZOOM ? "" : "hidden";
    const rm = state.routeMarks;
    if (rm) {
      const drawn = state.routeDrawnKey === state.routeSentKey;
      if (rm.end) rm.end.style.visibility = drawn ? "" : "hidden";
      let showB = drawn && !!rm.bneck, merged = false;
      if (rm.bneck && sel) {
        const p = map.project(rm.bneck.lonlat), d = dist(p, sel);
        if (rm.bneck.same && d < BNECK_MERGE_PX) { merged = drawn; showB = false; }
        else if (d < BNECK_CLEAR_PX) showB = false;
        if (showB && state.pin && dist(p, map.project(state.pin.getLngLat())) < BNECK_CLEAR_PX) showB = false;
      }
      if (rm.bneck) rm.bneck.node.style.visibility = showB ? "" : "hidden";
      const text = merged ? rm.sel.merged : rm.sel.text;
      if (rm.sel.node.textContent !== text) rm.sel.node.textContent = text;
      // the street name goes above the point when the report pin and its closed road sit below it
      let above = false;
      if (state.pin && sel) {
        const q = map.project(state.pin.getLngLat());
        above = q.y - sel.y > PIN_CLEAR_PX && Math.abs(q.x - sel.x) < 160;
      }
      if (above !== rm.sel.above) {
        rm.sel.above = above;
        rm.sel.marker.setOffset(above ? SEL_LABEL_ABOVE : SEL_LABEL_BELOW);
      }
    }
    const zones = state.showZones && zoom < ZONES_MAX_ZOOM ? "1" : "";
    if (document.body.dataset.zones !== zones) document.body.dataset.zones = zones;
  }

  function updateReportPin() {
    const show = reportVisible();
    if (show && !state.pin) {
      const pin = el("flag high");
      pin.dataset.report = "R1";
      pin.innerHTML = "<b></b><i>R1</i>";
      state.pin = new maplibregl.Marker({ element: pin, anchor: "bottom" }).setLngLat(reportPinAt()).addTo(state.map);
    } else if (!show && state.pin) {
      state.pin.remove();
      state.pin = null;
    }
    if (state.pin) state.pin.getElement().classList.toggle("confirmed", state.reportDone);
  }

  // ---------- timeline ----------
  function updateTicks() {
    const plan = state.plan, max = plan.span;
    let ticks = "";
    for (const town of towns()) {
      const m = state.alerts.messages.find((x) => x.town === town);
      const s = secondsOf(m.decoded.onset_utc);
      ticks += `<i class="tick ${s <= state.t ? "closed" : ""}" style="left:${(s / max) * 100}%" title="First water on the roads of ${esc(town)}, ${esc(at(s))}"></i>`;
    }
    $("ticks").innerHTML = `<span class="tickcap">First water on the roads of ${towns().map(esc).join(", ")}</span>` + ticks;
    let axis = "";
    for (let s = 0; s <= max; s += 12 * 3600) {
      axis += `<span style="left:${(s / max) * 100}%">${esc(isEvent() ? plan.dayClock(s) : s === 0 ? "T+0" : `T+${s / 3600} h`)}</span>`;
    }
    const key = `${axis}|${$("axis").clientWidth}`;
    if (key === state.axisKey) return; // same labels, same width: nothing to lay out again
    state.axisKey = key;
    $("axis").innerHTML = axis;
    // a narrow timeline drops the labels that would run into the one before
    let right = -Infinity;
    for (const span of $("axis").children) {
      const r = span.getBoundingClientRect();
      if (r.left < right + 14) span.hidden = true;
      else right = r.right;
    }
  }

  function updateHeader() {
    const ev = isEvent();
    $("tcaption").textContent = ev ? "since breach" : "after breach";
    $("t-rel").textContent = BC.fmtT(state.t);
    $("t-clock").textContent = state.plan.dayClock(state.t) || "";
    $("operator").hidden = !ev;
    $("operator").textContent = OPERATOR;
    $("slider").style.setProperty("--p", `${(state.t / state.plan.span) * 100}%`);
  }

  // ---------- panel ----------
  function streetCard() {
    const c = card();
    if (!c) return `<section class="sec muted" id="street-card">Click any street on the map to see its deadline and the road that is still open.</section>`;
    const plan = state.plan;
    const flood = plan.arrivalS(c.lonlat[1], c.lonlat[0]);
    const depth = c.depth ? ` Water here up to ${c.depth.toFixed(1)} m.` : "";
    const sub = `<p class="muted small">${esc(ZONE_OF_NODE[c.zone] || "")}.${depth}</p>`;
    const two = (a, b) => (a || b ? `<div class="two">${a || ""}${b || ""}</div>` : "");
    // The raster is read at the clicked pixel. When it has no water there but the road does
    // (a depth or a deadline), "never" would contradict the card, so the cell is left out.
    const noReading = flood === null && ((c.depth !== null && c.depth > 0) || c.deadline !== null);
    const floodCell = noReading ? ""
      : `<div><span>${flood !== null && flood <= state.t ? "Water arrived" : "First water at this spot"}</span>` +
        `<b class="nw">${flood === null ? "never" : esc(at(flood))}</b></div>`;
    const floodNote = flood !== null && c.deadline !== null && flood < c.deadline
      ? `<p class="muted small" id="street-flood-note">The street floods before its road out closes.</p>` : "";
    let body;
    if (c.kind === "safe" || c.kind === "dry") {
      body = sub + `<p class="leave"><b id="street-deadline">${c.kind === "safe" ? "Safe ground" : "Stay ready"}</b></p>` +
        `<p class="muted small">Water does not reach this place in any scenario.</p>`;
    } else if (c.kind === "nowhere" || c.kind === "stay") {
      body = sub + `<p class="leave"><b id="street-deadline" class="act">${c.kind === "stay" ? "Stay here" : "Go up"}</b></p>` +
        `<p class="muted small">${c.kind === "stay" ? "This is the highest ground the roads still reach." : "Every road out is under water at this moment. Rescue needed."}` +
        `${c.deadline !== null ? " The way out closed at " + esc(at(c.deadline)) + "." : ""}</p>` + two(floodCell) + floodNote;
    } else {
      const travel = c.travelS < 60 ? "<1 min" : BC.fmtDuration(c.travelS);
      const route = `<p class="small" id="street-via">${c.target.out ? "Via" : "To high ground via"} ${esc(c.names.slice(0, 4).join(", ") || "the route on the map")}` +
        `${c.names.length > 4 ? " and on" : ""}. <span class="nw">${(c.lengthM / 1000).toFixed(1)} km, ${esc(travel)}</span> on the road.</p>`;
      const range = c.deadline !== null && c.rangeHigh !== null && c.rangeHigh > c.deadline
        ? `${esc(BC.fmtT(c.deadline))}. At this point, latest scenario ${esc(at(c.rangeHigh))}` : c.deadline !== null ? esc(BC.fmtT(c.deadline)) : "";
      // A confirmed field report can cut the route before the planned deadline. The plan's
      // deadline stays as it is; the card says it no longer holds.
      const cut = c.kind === "leave" && c.bottleneck && c.deadline !== null && c.bottleneck.t < c.deadline && state.plan.blocked.size > 0;
      const cutNote = cut ? `<p class="muted small" id="street-cut">A field report closed a road on this route. ` +
        `The new route is cut at ${esc(at(c.bottleneck.t))}. The planned deadline no longer holds.</p>` : "";
      const head = c.kind === "refuge"
        ? `<p class="leave"><b id="street-deadline" class="act">No way out</b></p><p class="muted small">The way out closed at ${esc(at(c.deadline))}.</p>`
        : c.kind === "last"
          ? `<p class="leave"><span>Leave by</span><b id="street-deadline" class="act">${esc(at(c.deadline))}</b></p><p class="muted small">Past the planned deadline. The route below still works, but barely.</p>`
          : `<p class="leave"><span>${cut ? "Planned deadline" : "Leave by"}</span><b id="street-deadline">${esc(at(c.deadline))}</b></p><p class="muted small">${range}</p>${cutNote}`;
      const first = c.bottleneck
        ? `<div><span>Closes first</span><b class="${c.bottleneck.t <= state.t || cut ? "act" : ""}" id="street-first">${esc(streetLabel(c.bottleneck.name) || "Unnamed road")} <span class="nw">${esc(at(c.bottleneck.t))}</span></b></div>` : "";
      body = sub + head + route + two(first, floodCell) + floodNote;
    }
    const ex = state.caseId && CASES.find((x) => x.id === state.caseId);
    // the titles describe the place by car at its own moment
    const caseLine = ex && PROFILE === "car" && state.t === caseT(ex) ?`<p class="muted small" id="case-title">Example place: ${esc(ex.title)}</p>` : "";
    return `<section class="sec" id="street-card" data-kind="${c.kind}">${caseLine}<h2 class="big">${esc(streetLabel(c.street) || "Unnamed road")}</h2>${body}</section>`;
  }

  function zonesTable() {
    let rows = "";
    for (const z of state.zones.features) {
      const p = z.properties;
      rows += `<tr class="zone" data-zone="${esc(p.zone_class)}">
        <td><i class="zsq"></i><b>${esc(p.zone_class)}</b>&ensp;${esc(ZONES[p.zone_class] || cap(p.instruction_code.replace(/_/g, " ")))}</td>
        <td class="num">${n0(p.n_nodes)}</td>
        <td class="num">${p.zone_class === "A" && p.deadline_min_s !== null ? `<b>${esc(at(p.deadline_min_s))}</b>` : `<span class="muted">no deadline</span>`}</td></tr>`;
    }
    return `<section class="sec"><table class="zones" id="zones"><thead><tr><th>Zones</th><th class="num wrap">Road points in zone</th><th class="num">Earliest deadline</th></tr></thead><tbody>${rows}</tbody></table></section>`;
  }

  function streetsTable() {
    // the file is ordered by the planned deadline; the table shows the earliest one, so it sorts by that
    const key = (r) => (r.deadline_earliest_s === null || r.deadline_earliest_s === undefined ? Infinity : r.deadline_earliest_s);
    const ranked = state.streets.map((r, i) => ({ r, i })).sort((a, b) => key(a.r) - key(b.r)).slice(0, 10);
    const rows = ranked.map(({ r, i }) => `
      <tr class="click" data-street="${i}">
        <td>${esc(streetLabel(r.street))}</td>
        <td class="num"><b>${esc(at(r.deadline_earliest_s))}</b></td>
        <td class="num">${esc(at(r.deadline_latest_s))}</td>
      </tr>`).join("");
    return `<section class="sec"><h2>Earliest deadlines by street</h2>
      <table id="ranking"><thead><tr><th>Street</th><th class="num">Leave by</th><th class="num wrap">Latest, any point on the street</th></tr></thead>
      <tbody>${rows}</tbody></table></section>`;
  }

  function townsTable() {
    const rows = Object.entries(state.stats.towns).map(([name, t]) => {
      const p = t.no_operator;
      return `<tr class="click" data-fly="${esc(name)}">
        <td>${esc(name)}</td>
        <td class="num">${esc(at(hours(p.plan_earliest_first_water_on_roads_h)))}</td>
        <td class="num"><b>${esc(at(hours(p.plan_earliest_leave_by_p10_h)))}</b></td>
        <td class="num">${Math.round(p.plan_cut_before_water_gt1h_pct)}%</td>
      </tr>`;
    }).join("");
    return `<section class="sec"><h2>Towns</h2>
      <table id="towns"><thead><tr><th>Town</th><th class="num">First water</th><th class="num">10% leave by</th><th class="num">Cut off early</th></tr></thead>
      <tbody>${rows}</tbody></table>
      <p class="muted small" style="margin-top:10px">10% leave by: the time by which the first tenth of the town's streets must be on the move.</p>
      <p class="muted small" style="margin-top:6px">Cut off early: flooded streets whose way out closes more than an hour before the water reaches the door.</p></section>`;
  }

  function alertSection() {
    const rows = towns().map((town) => {
      const m = messageFor(town);
      const done = m && state.approved[`${town}|${m.message_type}`] !== undefined;
      return `<tr class="town click ${town === state.town ? "sel" : ""}" data-town="${esc(town)}">
        <td>${esc(town)}</td>
        <td class="num">${m ? esc(at(secondsOf(m.decoded.onset_utc))) : ""}</td>
        <td class="num">${m ? esc(m.message_type) + (done ? ", approved" : ", draft") : "not ready"}</td></tr>`;
    }).join("");
    let html = `<section class="sec"><table class="zones" id="alerts"><thead><tr><th>Alerts</th><th class="num">First water</th><th class="num">Message</th></tr></thead><tbody>${rows}</tbody></table></section>`;

    const m = state.town ? messageFor(state.town) : null;
    if (!m) {
      return html + `<section class="sec muted small" id="alert">The first alert drafts are ready 10 minutes after the breach.</section>`;
    }
    const key = `${m.town}|${m.message_type}`;
    const done = state.approved[key];
    const text = m.decoded.instructions.map((s) => cap(s.replace(/^IC-[A-Z]-\d+:\s*/, "")).replace(/\.?$/, ".")).join(" ");
    const codes = m.decoded.instructions.map((s) => s.split(":")[0]).join(", ");
    const bits = m.bits.replace(/(.{4})/g, "$1 ").trim();
    const el1 = m.decoded.main_ellipse;
    const kv = [["message", m.message_type], ["hazard", m.decoded.hazard], ["severity", m.decoded.severity],
      ["onset", at(secondsOf(m.decoded.onset_utc))], ["instruction codes", codes],
      ["area", `ellipse ${el1.semi_major_km} × ${el1.semi_minor_km} km around ${el1.centre_lat}, ${el1.centre_lon}`],
      ["built from", m.ensemble], ["hex", m.hex_122bit_left_aligned],
      ["fields", Object.entries(m.fields).map(([k, v]) => `${k}=${v}`).join(" ")]]
      .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
    html += `<section class="sec" id="alert" data-town="${esc(m.town)}" data-type="${esc(m.message_type)}">
      <h2>${esc(m.message_type)} for ${esc(m.town)} <span class="draft">${done !== undefined ? "Approved" : "Draft, not sent"}</span></h2>
      <div class="cap"><div class="cap-text">${esc(text)}</div>
        <div class="muted small">${esc(m.decoded.severity)}. First water on the roads ${esc(at(secondsOf(m.decoded.onset_utc)))}.</div></div>
      <div class="camf">${esc(bits)}</div>
      <details ${state.decodeOpen ? "open" : ""}><summary class="small"><span class="muted">Galileo EWSS, <span class="camf-len">${m.bits.length}</span> bits, CAMF 1.2. </span><u>Decode</u></summary>
        <dl class="kv">${kv}</dl></details>
      <div class="row">${done !== undefined
        ? `<span class="small" id="alert-approved">Approved at ${esc(at(done))} by ${esc(OPERATOR)}. Sending goes through the authority's own channel.</span>`
        : `<button type="button" class="btn primary" id="btn-approve">Approve</button>`}</div>
    </section>`;
    return html;
  }

  function reportSection() {
    const r = state.report, o = state.osnma;
    let html = `<section class="sec"><h2>Field reports</h2>`;
    if (!reportVisible()) {
      html += `<p class="muted small">No reports yet.</p>`;
    } else {
      html += `<div class="report" data-report="R1">
        <div><b>${esc(cap(r.field_report.type))}, ${esc(r.field_report.road)}</b>
          <span class="small muted">Test report R1 at ${esc(at(reportAt()))}, Oleshky. High trust, position authenticated by Galileo OSNMA</span></div>
        ${state.reportDone ? `<span class="done">Confirmed, routes recomputed</span>`
          : `<button type="button" class="btn" data-confirm-report="R1">Confirm</button>`}
      </div>`;
      if (state.reportDone) {
        html += `<div class="two" id="report-result"><div><span>Before the report</span><b><span class="nw">${esc(r.before_report.leave_by_local)}</span> via ${esc(r.before_report.via)}</b></div>` +
          `<div><span>After the report</span><b class="act"><span class="nw">${esc(r.after_report.leave_by_local)}</span> via ${esc(r.after_report.via)}</b></div></div>` +
          `<p class="muted small" style="margin-top:8px">Street next to the blocked road. ${r.blocked_edges} road pieces closed. The phone now says: "${esc(r.phone_card_after)}".</p>`;
      }
    }
    html += `<p class="muted small" style="margin-top:10px" id="osnma">Position check with OSNMAlib: ${n0(o.real_sky_recording.tags_auth)} tags authenticated on a real-sky recording, ` +
      `${o.real_sky_recording.tags_failed} failed. A forged signal failed ${n0(o.spoofing_test.tags_failed)} tags, such a report waits for the operator.</p></section>`;
    return html;
  }

  function livePanel() {
    const plan = state.plan;
    let html = "";
    if (state.confirmed === null) {
      html += `<section class="sec"><h2>Breach signal</h2>
        <p class="muted small">Kakhovka dam, ${esc(at(0))}. Zones and alert drafts are built after you confirm.</p>
        <div class="row"><button type="button" class="btn primary" id="btn-confirm">Confirm the breach</button></div></section>`;
    } else {
      html += `<section class="sec" id="confirmed-box"><h2>Breach confirmed</h2>
        <p class="muted small">Plan of ${(plan.meta.scenarios || []).length} scenarios, earliest road closure. Confirmed at ${esc(at(state.confirmed))} by ${esc(OPERATOR)}</p></section>` +
        zonesTable() + alertSection();
    }
    html += reportSection() + streetCard();
    const lines = state.log.slice();
    if (reportVisible()) lines.push({ t: reportAt(), text: "report R1 received, high trust", kind: 0 });
    // by time; at the same second a received report comes before what the operator did with it
    lines.sort((a, b) => a.t - b.t || (a.kind || 0) - (b.kind || 0));
    html += `<section class="sec"><h2>Log</h2><div class="log" id="log">${lines.length
      ? lines.map((l) => `<div>${esc(at(l.t))} ${esc(l.text)}</div>`).join("")
      : `<span class="muted">No actions yet.</span>`}</div></section>`;
    return html;
  }

  function planPanel() {
    return streetCard() + zonesTable() + streetsTable() + townsTable();
  }

  function renderPanel() {
    const p = $("panel");
    const scroll = p.scrollTop;
    p.innerHTML = isEvent() ? livePanel() : planPanel();
    p.scrollTop = scroll;
  }

  // ---------- actions ----------
  function setT(t) {
    const from = state.t;
    state.t = Math.max(0, Math.min(t, state.plan.span));
    muteStaleClosures(from, state.t);
    $("slider").value = String(state.t);
    updateHeader();
    updateTicks();
    updateMap();
    renderPanel();
  }

  // Picks the road point without drawing; the caller draws once (setT or selectPoint).
  function choose(lat, lon, fly) {
    state.selected = state.plan.nearest(lat, lon).index;
    state.caseId = null;
    $("cases").value = "";
    $("map-hint").hidden = true;
    if (fly && state.map) state.map.easeTo({ center: [lon, lat], zoom: Math.max(state.map.getZoom(), 13.2), duration: 600 });
  }
  function selectPoint(lat, lon, fly) {
    choose(lat, lon, fly);
    updateMap();
    renderPanel();
  }

  function setMode(m, quiet) {
    if (!["plan", "live", "drill"].includes(m)) m = "plan";
    state.mode = m;
    document.body.dataset.mode = m;
    for (const b of document.querySelectorAll(".mode")) {
      b.classList.toggle("active", b.dataset.mode === m);
      b.setAttribute("aria-selected", String(b.dataset.mode === m));
    }
    $("exercise-banner").hidden = m !== "drill";
    if (state.map) state.map.resize();
    if (quiet) return; // the caller sets the time next, which draws everything once
    updateHeader();
    updateTicks();
    updateMap();
    renderPanel();
  }

  function confirmBreach() {
    state.confirmed = state.t;
    state.town = state.town || towns()[0];
    addLog(`confirmed the breach${exercise()}`);
    updateMap();
  }

  // The reported road closes for everybody from the moment of the report.
  function blockReportedRoad() {
    const r = state.report.field_report;
    for (const e of state.plan.edgesNear(r.edge_lonlat[0], r.edge_lonlat[1])) state.plan.blocked.set(e, reportAt());
  }
  // The closed road shows at once in its own small layer. The whole network (the closed pieces
  // by the timeline rule too) goes to the worker only after the new route is on the map, or the
  // route would wait behind it for seconds.
  function drawBlocked() {
    if (!state.layers) return;
    state.map.getSource("blocked").setData(blockedGeoJSON());
    mapSettled(6000).then(() => state.layers.setNetwork());
  }

  function confirmReport() {
    if (state.reportDone) return;
    const r = state.report.field_report;
    state.reportDone = true;
    state.reportT = state.t;
    blockReportedRoad();
    logAt(state.t, `confirmed report R1 "${r.type}, ${r.road}", routes recomputed`);
    showReportResult(); // the new route goes to the map first
    drawBlocked();      // then the whole network with the closed road
  }

  // The blocked road in the middle of the map, the street next to it selected, the result in view.
  function showReportResult() {
    const r = state.report;
    const mid = reportMid();
    const start = r.start_lonlat || mid;
    choose(start[1], start[0], false);
    if (state.map) state.map.easeTo({ center: mid, zoom: 15, duration: 700 });
    updateMap();
    renderPanel();
    const box = $("report-result");
    if (box) box.scrollIntoView({ block: "center" });
  }

  function play(to, ms) {
    stop();
    const from = state.t;
    const target = to ?? state.plan.span;
    const dur = ms ?? 30000;
    const t0 = performance.now();
    $("play").classList.add("on");
    $("play").setAttribute("aria-label", "Pause");
    return new Promise((resolve) => {
      function step(now) {
        const k = Math.min(1, (now - t0) / dur);
        setT(Math.round((from + (target - from) * k) / 300) * 300);
        if (k < 1 && state.playing !== null) state.playing = requestAnimationFrame(step);
        else { stop(); resolve(); }
      }
      state.playing = requestAnimationFrame(step);
    });
  }
  function stop() {
    if (state.playing) cancelAnimationFrame(state.playing);
    state.playing = null;
    $("play").classList.remove("on");
    $("play").setAttribute("aria-label", "Play");
  }

  $("play").addEventListener("click", () => {
    if (state.playing) return stop();
    if (state.t >= state.plan.span) setT(0);
    play(state.plan.span, 40000 * (1 - state.t / state.plan.span) || 40000);
  });
  $("slider").addEventListener("input", (e) => { stop(); setT(Number(e.target.value)); });
  window.addEventListener("resize", () => { if (state.plan) updateTicks(); });
  for (const b of document.querySelectorAll(".mode")) b.addEventListener("click", () => setMode(b.dataset.mode));
  for (const b of document.querySelectorAll(".pf")) {
    b.addEventListener("click", () => {
      if (b.dataset.profile === PROFILE) return;
      location.search = profileQuery(b.dataset.profile).toString();
    });
  }
  // The other plan opens on the same street, moment and operator state. The point is the
  // operator's selection on the console, not a resident position.
  function profileQuery(profile) {
    const q = new URLSearchParams(location.search);
    for (const k of ["case", "lat", "lon", "confirmed", "town", "approved", "report", "demo", "fast"]) q.delete(k);
    q.set("profile", profile);
    q.set("mode", state.mode);
    q.set("t", String(state.t));
    if (state.caseId) q.set("case", state.caseId);
    else if (state.selected >= 0) {
      q.set("lat", state.plan.n.lat[state.selected].toFixed(5));
      q.set("lon", state.plan.n.lon[state.selected].toFixed(5));
    }
    if (isEvent() && state.confirmed !== null) {
      q.set("confirmed", String(state.confirmed));
      if (state.town) q.set("town", state.town);
      const keys = Object.entries(state.approved).map(([k, t]) => `${k}|${t}`);
      if (keys.length) q.set("approved", keys.join(","));
      if (state.reportDone) q.set("report", String(state.reportT));
    }
    return q;
  }
  // Brings back what profileQuery carried: the confirmation, approvals, the confirmed report
  // and their log lines at the moments they happened.
  function restoreOperator() {
    if (!isEvent()) return;
    const num = (k) => (params.get(k) !== null && params.get(k) !== "" && Number.isFinite(Number(params.get(k))) ? Number(params.get(k)) : null);
    const confirmed = num("confirmed");
    if (confirmed === null) return;
    state.confirmed = confirmed;
    state.town = towns().includes(params.get("town")) ? params.get("town") : towns()[0];
    logAt(confirmed, `confirmed the breach${exercise()}`);
    for (const item of (params.get("approved") || "").split(",")) {
      const [town, type, t] = item.split("|");
      const m = state.alerts.messages.find((x) => x.town === town && x.message_type === type);
      if (!m || t === undefined || !Number.isFinite(Number(t))) continue;
      state.approved[`${town}|${type}`] = Number(t);
      logAt(Number(t), approvalText(m));
    }
    const rt = num("report");
    if (rt !== null) {
      const r = state.report.field_report;
      state.reportDone = true;
      state.reportT = rt;
      blockReportedRoad();
      logAt(rt, `confirmed report R1 "${r.type}, ${r.road}", routes recomputed`);
    }
  }
  function openCase(c) {
    stop();
    // the point first, then one draw at the case's moment: the route goes out before the roads
    choose(c.lat, c.lon, true);
    state.caseId = c.id;
    $("cases").value = c.id;
    setT(caseT(c));
  }
  $("cases").addEventListener("change", (e) => {
    const c = CASES.find((x) => x.id === e.target.value);
    if (c) openCase(c);
  });
  $("panel").addEventListener("toggle", (e) => { if (e.target.tagName === "DETAILS") state.decodeOpen = e.target.open; }, true);
  $("panel").addEventListener("click", (e) => {
    const id = e.target.id;
    if (id === "btn-confirm") return confirmBreach();
    if (id === "btn-approve") return approve(messageFor(state.town));
    if (e.target.closest("[data-confirm-report]")) return confirmReport();
    const town = e.target.closest("tr[data-town]");
    if (town) {
      state.town = town.dataset.town;
      const m = state.alerts.messages.find((x) => x.town === state.town);
      state.map.easeTo({ center: [m.decoded.main_ellipse.centre_lon, m.decoded.main_ellipse.centre_lat], zoom: 11.6, duration: 600 });
      updateMap();
      return renderPanel();
    }
    const fly = e.target.closest("tr[data-fly]");
    if (fly) {
      const m = state.alerts.messages.find((x) => x.town === fly.dataset.fly);
      if (m) state.map.easeTo({ center: [m.decoded.main_ellipse.centre_lon, m.decoded.main_ellipse.centre_lat], zoom: 12, duration: 600 });
      return;
    }
    const street = e.target.closest("tr[data-street]");
    if (street) {
      // the point of that street with the earliest deadline
      const plan = state.plan, name = state.streets[Number(street.dataset.street)].street;
      const id = plan.streets.indexOf(name);
      let best = -1;
      for (let i = 0; i < plan.count; i++) {
        if (plan.n.street[i] === id && plan.n.deadline[i] !== null && (best < 0 || plan.n.deadline[i] < plan.n.deadline[best])) best = i;
      }
      if (best >= 0) selectPoint(plan.n.lat[best], plan.n.lon[best], true);
    }
  });

  // ---------- demo script (technical spec, section 11, console steps) ----------
  async function runDemo(fast) {
    const wait = (ms) => new Promise((r) => setTimeout(r, fast ? 50 : ms));
    // after every jump the map shows the new moment before the next step starts
    const shown = () => mapSettled(fast ? 3000 : 8000);
    document.body.dataset.demo = "running";
    // 1. Plan: water moves down the Dnipro, roads close one after another
    setMode("plan", true);
    setT(0);
    await shown();
    await wait(1500);
    await play(30 * 3600, fast ? 300 : 12000);
    await shown();
    await wait(1500);
    // 2. One street: the road out closes before the water reaches the house
    choose(HOUSE.lat, HOUSE.lon, true);
    setT(8 * 3600);
    await shown();
    await wait(5000);
    // 3. Live: the operator confirms the breach, zones and alert drafts appear
    setMode("live", true);
    setT(600);
    await shown();
    await wait(2500);
    state.town = "Oleshky"; // the town of the street on show
    confirmBreach();
    await shown();
    await wait(2000);
    approve(messageFor(state.town));
    await wait(2000);
    // 5. A field report with an authenticated position changes the routes
    await play(state.report.time_of_report_h * 3600, fast ? 200 : 5000);
    await shown();
    await wait(3000);
    confirmReport(); // ends on the blocked road and the before/after result in view
    await shown();
    await wait(1000);
    document.body.dataset.demo = "done";
  }

  // Read-only view for acceptance tests.
  window.BreachClockConsole = {
    time: () => state.t,
    span: () => state.plan.span,
    card: () => { const c = card(); return c && { kind: c.kind, deadline: c.deadline, street: c.street, names: c.names, bottleneck: c.bottleneck && c.bottleneck.t }; },
    closedRoads: () => { let k = 0; const p = state.plan; for (let i = 0; i < p.e.u.length; i++) { const c = p.closeOf(i); if (c !== null && c <= state.t) k++; } return k; },
    blocked: () => state.plan.blocked.size,
    // what the map shows: the route line of the card is drawn, the roads are those of the moment
    mapShows: () => ({ route: state.routeSentKey !== "" && state.routeDrawnKey === state.routeSentKey, roadsForNow: !!state.map && roadsAreForNow() }),
    select: (lat, lon) => selectPoint(lat, lon, false),
  };

  // ---------- start ----------
  async function start() {
    const base = `${DATA}/${PROFILE}`;
    const [plan, zones, islands, streets, alerts, report, osnma, stats] = await Promise.all([
      BC.loadPlan(base, `${DATA}/car`),
      BC.getJSON(`${base}/zones.geojson`),
      BC.getJSON(`${DATA}/car/islands.geojson`),
      BC.getJSON(`${base}/streets.json`),
      BC.getJSON(`${DATA}/alerts.json`),
      BC.getJSON(`${DATA}/report.json`),
      BC.getJSON(`${DATA}/osnma.json`),
      BC.getJSON(`${DATA}/stats.json`),
    ]);
    Object.assign(state, { plan, zones, islands, streets, alerts, report, osnma, stats });
    $("dam-name").textContent = "Kakhovka dam";
    $("badge-hindcast").hidden = false;
    $("slider").max = String(plan.span);
    for (const b of document.querySelectorAll(".pf")) {
      b.classList.toggle("on", b.dataset.profile === PROFILE);
      b.setAttribute("aria-pressed", String(b.dataset.profile === PROFILE));
    }
    // the place only, so the list is not cut; the same street at several moments gets its time
    const repeats = (c) => CASES.filter((x) => x.place === c.place).length > 1;
    $("cases").innerHTML = `<option value="">Example places</option>` +
      CASES.map((c) => `<option value="${esc(c.id)}" title="${esc(c.place)}: ${esc(c.title)}">` +
        `${esc(c.place)}${repeats(c) ? `, ${esc(BC.fmtT(caseT(c)))}` : ""}</option>`).join("");
    initMap();
    // state first, then one draw (the map draws on load with the same state)
    const first = CASES.find((c) => c.id === params.get("case"));
    const lat = Number(params.get("lat")), lon = Number(params.get("lon"));
    const place = first || (params.get("lat") && Number.isFinite(lat) && Number.isFinite(lon) ? { lat, lon } : null);
    setMode(params.get("mode") || "plan", true);
    if (place) {
      choose(place.lat, place.lon, false);
      if (first) { state.caseId = first.id; $("cases").value = first.id; }
      state.map.jumpTo({ center: [place.lon, place.lat], zoom: 13.2 });
    }
    restoreOperator();
    setT(params.get("t") !== null ? Number(params.get("t")) || 0 : first ? caseT(first) : 0);
    document.body.dataset.ready = "1";
    if (params.get("demo") === "1") mapReady.then(() => runDemo(params.get("fast") === "1"));
  }
  start().catch((err) => {
    $("panel").innerHTML = `<section class="sec">Could not load the plan: ${esc(err.message)}</section>`;
  });
})();
