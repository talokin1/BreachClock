// BreachClock operator console (web/console).
// Reads the plan of the routing module. Later the same data comes from the API (src/api).
// The console computes no water. It shows the plan, searches the road graph of the plan for the
// route that is still open at the moment on the timeline, and lets the operator draw areas:
// evacuation points, blocked areas, and changes to the safe ground. Routes follow them.
// It also shows the Galileo work: the alert drafts per town (EWSS, 122-bit CAMF messages) and a
// field report whose position is authenticated with OSNMA. A confirmed report closes its road.

(function () {
  "use strict";

  const DATA = "../data/kakhovka";
  const HOUSE = { lat: 46.62956, lon: 32.71511 }; // example house of the routing module, Oleshky
  const TOWNS = {            // where the Towns table flies to
    Kherson: [32.6008, 46.62806],
    Oleshky: [32.71616, 46.62257],
    "Hola Prystan": [32.52115, 46.52369],
  };
  // Other dams of the list in the header. They have a flood model and no road plan yet, so they
  // open on the dams page. Names only: everything else is read there.
  const OTHER_DAMS = [[3866, "Monteynard, France"], [3798, "Fantanele, Romania"], [4043, "Susqueda, Spain"], [1350, "Slapy, Czechia"], [3737, "Brombach, Germany"], [4012, "Salto, Italy"], [4018, "Turano, Italy"]];
  // Operator areas: what each kind is called and what its row in the panel says.
  const KINDS = {
    evac: { label: "Evacuation point", add: "Evacuation point" },
    blocked: { label: "Blocked area", add: "Blocked area" },
    safe: { label: "Safe ground added", add: "Add safe ground" },
    unsafe: { label: "Safe ground removed", add: "Remove safe ground" },
  };
  const CLOSE_PX = 12;        // a click this close to the first corner closes the polygon
  // Road width on the map: wider than the shared default at low zoom, so the roads still read
  // on the fitted overview.
  const ROAD_WIDTH = ["interpolate", ["linear"], ["zoom"], 9, 1.2, 11, 1.8, 12, 2.2, 15, 3.5];
  const BNECK_CLEAR_PX = 40;  // the "closes" label hides this close to the selected point
  const BNECK_MERGE_PX = 60;  // on the same street this close, one label says both
  const TIME_COALESCE_MS = 150; // a burst of time jumps restyles the road network once

  BC.initTheme();
  const params = new URLSearchParams(location.search);
  const PROFILE = params.get("profile") === "walk" ? "walk" : "car";
  const CASES = window.BC_CASES || [];
  const $ = (id) => document.getElementById(id);
  const esc = BC.esc;
  const n0 = (x) => Number(x).toLocaleString("en");

  const state = {
    plan: null, islands: null, streets: [], stats: null, alerts: null, report: null, osnma: null,
    town: null,           // town whose alert draft is open
    approved: {},         // "town|type" -> second of approval
    decodeOpen: false,
    pin: null,            // map pin of the field report
    t: 0,
    selected: -1,
    caseId: null,         // example place on show, until another point is picked
    areas: [],            // operator areas, as saved
    tool: null,           // kind of area being drawn
    draft: [],            // its corners so far, [lon, lat]
    reportRejected: false,
    playing: null,
    map: null, layers: null, markers: [],
    routeSentKey: "", routeDrawnKey: "", routeMarks: null,
  };

  // ---------- helpers ----------
  const at = (s) => (s === null || s === undefined ? "none" : state.plan.dayClock(s) || BC.fmtT(s));
  const hours = (h) => (h === null || h === undefined ? null : h * 3600);
  const caseT = (c) => Math.round(c.t / 300) * 300;
  // OpenStreetMap gives some roads only their reference (M-14, O221701). Shown as "Road M-14".
  const isRoadRef = (s) => /^[A-ZАВЕКМНОРСТХ]-?\d/.test(s || "");
  const streetLabel = (s) => (isRoadRef(s) ? `Road ${s}` : s);

  // ---------- Galileo: alert drafts (EWSS) and the field report (OSNMA) ----------
  const OPERATOR = "duty.officer";
  const REPORT_ID = "report-R1";
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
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
  const reportVisible = () => state.t >= reportAt();
  const reportDone = () => state.areas.some((a) => a.id === REPORT_ID);
  const reportMid = () => {
    const e = state.report.field_report.edge_lonlat;
    return [(e[0][0] + e[1][0]) / 2, (e[0][1] + e[1][1]) / 2];
  };
  // A confirmed report closes its road the way the operator closes ground: a blocked area over
  // the reported piece. Routes and deadlines then come from the same search as for any area.
  function confirmReport() {
    if (reportDone()) return;
    const r = state.report.field_report, e = r.edge_lonlat, mid = reportMid();
    const half = metres(e[0][1], e[0][0], e[1][1], e[1][0]) / 2;
    const start = state.report.start_lonlat || mid;
    choose(start[1], start[0], false);
    state.reportRejected = false;
    addArea("blocked", BC.circleRing({ lat: mid[1], lon: mid[0], r: half + 25 }, 16).slice(0, -1), `Report R1: ${r.road}`, REPORT_ID);
    if (state.map) state.map.easeTo({ center: mid, zoom: 15, duration: 700 });
    const box = $("report-result");
    if (box) box.scrollIntoView({ block: "center" });
  }
  function updateReportPin() {
    const show = reportVisible();
    if (show && !state.pin) {
      const pin = el("flag high");
      pin.dataset.report = "R1";
      pin.innerHTML = "<b></b><i>R1</i>";
      state.pin = new maplibregl.Marker({ element: pin, anchor: "bottom" }).setLngLat(reportMid()).addTo(state.map);
    } else if (!show && state.pin) {
      state.pin.remove();
      state.pin = null;
    }
    if (state.pin) {
      state.pin.getElement().classList.toggle("confirmed", reportDone());
      state.pin.getElement().classList.toggle("rejected", state.reportRejected && !reportDone());
    }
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
    let html = `<section class="sec" id="alerts-sec"><h2>Alerts, Galileo EWSS</h2>
      <table class="zones" id="alerts"><thead><tr><th>Town</th><th class="num">First water</th><th class="num">Message</th></tr></thead><tbody>${rows}</tbody></table>`;
    const m = state.town ? messageFor(state.town) : null;
    if (!m) {
      return html + `<p class="muted small" id="alert" style="margin-top:10px">${state.t < 600
        ? "The first alert drafts are ready 10 minutes after the breach."
        : "Click a town to open its 122-bit alert draft."}</p></section>`;
    }
    const done = state.approved[`${m.town}|${m.message_type}`];
    const text = m.decoded.instructions.map((x) => cap(x.replace(/^IC-[A-Z]-\d+:\s*/, "")).replace(/\.?$/, ".")).join(" ");
    const codes = m.decoded.instructions.map((x) => x.split(":")[0]).join(", ");
    const bits = m.bits.replace(/(.{4})/g, "$1 ").trim();
    const el1 = m.decoded.main_ellipse;
    const kv = [["message", m.message_type], ["hazard", m.decoded.hazard], ["severity", m.decoded.severity],
      ["onset", at(secondsOf(m.decoded.onset_utc))], ["instruction codes", codes],
      ["area in the message", `ellipse ${el1.semi_major_km} × ${el1.semi_minor_km} km around ${el1.centre_lat}, ${el1.centre_lon}`],
      ["built from", m.ensemble], ["hex", m.hex_122bit_left_aligned],
      ["fields", Object.entries(m.fields).map(([k, v]) => `${k}=${v}`).join(" ")]]
      .map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
    html += `<div id="alert" data-town="${esc(m.town)}" data-type="${esc(m.message_type)}" style="margin-top:14px">
      <h2>${esc(m.message_type)} for ${esc(m.town)} <span class="draft">${done !== undefined ? "Approved" : "Draft, not sent"}</span></h2>
      <div class="cap"><div class="cap-text">${esc(text)}</div>
        <div class="muted small">${esc(m.decoded.severity)}. First water on the roads ${esc(at(secondsOf(m.decoded.onset_utc)))}.</div></div>
      <div class="camf">${esc(bits)}</div>
      <details ${state.decodeOpen ? "open" : ""}><summary class="small"><span class="muted">Galileo EWSS, <span class="camf-len">${m.bits.length}</span> bits, CAMF 1.2. </span><u>Decode</u></summary>
        <dl class="kv">${kv}</dl></details>
      <div class="row">${done !== undefined
        ? `<span class="small" id="alert-approved">Approved at ${esc(at(done))} by ${esc(OPERATOR)}. Sending goes through the authority's own channel.</span>`
        : `<button type="button" class="btn primary" id="btn-approve">Approve</button>`}</div>
    </div></section>`;
    return html;
  }

  function reportSection() {
    const r = state.report, o = state.osnma, plan = state.plan;
    let html = `<section class="sec" id="reports-sec"><h2>Field reports, Galileo OSNMA</h2>`;
    if (!reportVisible()) {
      html += `<p class="muted small">No reports yet. The test report arrives at ${esc(at(reportAt()))}.</p>`;
    } else {
      const done = reportDone();
      html += `<div class="report" data-report="R1">
        <div><b>${esc(cap(r.field_report.type))}, ${esc(r.field_report.road)}</b>
          <span class="small muted">Test report R1 at ${esc(at(reportAt()))}, Oleshky. High trust, position authenticated by Galileo OSNMA</span></div>
        <div class="rbtns">${done ? `<span class="done">Confirmed, routes recomputed</span><button type="button" class="btn x" data-undo-report="R1">Take back</button>`
          : state.reportRejected ? `<span class="done">Rejected, routes unchanged</span><button type="button" class="btn x" data-undo-report="R1">Take back</button>`
          : `<button type="button" class="btn" data-confirm-report="R1">Confirm</button><button type="button" class="btn" data-reject-report="R1">Reject</button>`}</div>
      </div>`;
      if (done) {
        // the street next to the reported road, before and after, from the plan and the same search
        const start = r.start_lonlat || reportMid();
        const i = plan.nearest(start[1], start[0]).index;
        const now = plan.answer(i, Math.min(state.t, reportAt()));
        html += `<div class="two" id="report-result"><div><span>Planned, before the report</span><b class="nw">${esc(at(now.planned))}</b></div>` +
          `<div><span>After the report</span><b class="nw${now.deadline < now.planned ? " act" : ""}">${esc(at(now.deadline))}</b></div></div>` +
          `<p class="muted small" style="margin-top:8px">${esc(streetLabel(now.street))}, the street next to the blocked road. ` +
          `${now.names.length ? `The way out now goes via ${esc(now.names.slice(0, 3).join(", "))}. ` : ""}` +
          `The road is closed as a blocked area, listed under Operator areas.</p>`;
      }
    }
    html += `<p class="muted small" style="margin-top:10px">The operator decides: a confirmed report closes its road for every route, a rejected one changes nothing, and either can be taken back. A road with no report is closed by drawing a blocked area.</p>`;
    html += `<p class="muted small" style="margin-top:10px" id="osnma">Position check with OSNMAlib: ${n0(o.real_sky_recording.tags_auth)} tags authenticated on a real-sky recording, ` +
      `${o.real_sky_recording.tags_failed} failed. A forged signal failed ${n0(o.spoofing_test.tags_failed)} tags, such a report waits for the operator.</p></section>`;
    return html;
  }

  // ---------- map timing ----------
  // The roads restyle (the whole network goes to the GeoJSON worker again) waits a moment, so a
  // burst of time jumps (Play, demo steps, an example place) restyles once, after the small
  // route update has gone out.
  let timeTimer = 0;
  function flushTime() {
    clearTimeout(timeTimer);
    timeTimer = 0;
    if (state.layers) state.layers.setTime(state.t);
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
        // two calm checks in a row: a restyle waiting for "idle" in plan.js has had its turn.
        // The plan's own sources count, not the basemap: its tiles may still be on their way.
        const drawn = map.isStyleLoaded() && map.isSourceLoaded("roads") && map.isSourceLoaded("route");
        calm = drawn && !timeTimer && roadsAreForNow() ? calm + 1 : 0;
        if (calm >= 2 || performance.now() - t0 > maxMs) return resolve();
        setTimeout(check, 100);
      })();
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

  // ---------- map ----------
  function initMap() {
    const plan = state.plan;
    const map = new maplibregl.Map({
      container: "map",
      style: BC.osmStyle(BC.cssVar("--map-land")),
      bounds: plan.bounds(),
      fitBoundsOptions: { padding: { top: 30, bottom: 60, left: 30, right: 30 } },
      maxBounds: [[31.6, 46.0], [34.3, 47.3]],
      attributionControl: false,
      dragRotate: false,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
    map.addControl(new maplibregl.AttributionControl({
      compact: false,
      customAttribution: "Contains modified Copernicus Sentinel data",
    }), "top-right");
    state.map = map;
    // as soon as the style is in: the plan does not wait for the basemap tiles
    map.once("style.load", () => {
      // the look of the routing module's page: OpenStreetMap under the plan, blue water, roads
      // coloured by the hours they have left
      state.layers = BC.addPlanLayers(map, plan, { routing: true });
      for (const id of ["roads", "roads-closed"]) map.setPaintProperty(id, "line-width", ROAD_WIDTH);
      // high ground the flood surrounds: one purple dot per patch
      map.addSource("islands", { type: "geojson", data: state.islands });
      map.addLayer({ id: "islands", type: "circle", source: "islands", paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 9, 3, 13, 7],
        "circle-color": BC.ROUTING.refuge, "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 } }, "route-casing");
      // a click picks a street, or places the area the operator is drawing
      map.on("click", (ev) => {
        if (state.tool) return addCorner(ev.lngLat, ev.point);
        selectPoint(ev.lngLat.lat, ev.lngLat.lng, map.getZoom() < 12);
      });
      map.on("dblclick", (ev) => { if (state.tool) { ev.preventDefault(); finishArea(); } });
      map.addSource("op-draft", { type: "geojson", data: draftGeoJSON() });
      map.addLayer({ id: "op-draft-line", type: "line", source: "op-draft", paint: { "line-color": "#111111", "line-width": 2, "line-dasharray": [2, 1.5] } });
      map.addLayer({ id: "op-draft-points", type: "circle", source: "op-draft", filter: ["==", ["geometry-type"], "Point"],
        paint: { "circle-radius": 5, "circle-color": "#ffffff", "circle-stroke-color": "#111111", "circle-stroke-width": 2 } });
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
    scheduleTime(); // roads by the hours they have left: shared layer, plan.js

    for (const m of state.markers) m.remove();
    state.markers = [];
    // the operator's areas, named
    for (const a of plan.areas) addMarker([a.lon, a.lat], el(`maplbl area ${a.kind}`, a.name));
    state.routeMarks = null;
    if (c) {
      const name = streetLabel(c.street) || "Selected point";
      const marks = state.routeMarks = { sel: { node: el("maplbl strong", name), text: name, merged: null }, end: null, bneck: null };
      addMarker(c.lonlat, el("nd sel"));
      addMarker(c.lonlat, marks.sel.node, "top", [0, 14]);
      if (c.coords.length > 1) {
        const end = c.coords[c.coords.length - 1];
        marks.end = el(c.target.out ? "nd safe" : "nd refuge");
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

  // The marks of the route wait for the route line, and the "closes" label gives way to the point.
  function declutterLabels() {
    const map = state.map, rm = state.routeMarks;
    if (!map || !rm) return;
    const sel = state.selected >= 0 ? map.project([state.plan.n.lon[state.selected], state.plan.n.lat[state.selected]]) : null;
    const drawn = state.routeDrawnKey === state.routeSentKey;
    if (rm.end) rm.end.style.visibility = drawn ? "" : "hidden";
    let showB = drawn && !!rm.bneck, merged = false;
    if (rm.bneck && sel) {
      const p = map.project(rm.bneck.lonlat), d = Math.hypot(p.x - sel.x, p.y - sel.y);
      if (rm.bneck.same && d < BNECK_MERGE_PX) { merged = drawn; showB = false; }
      else if (d < BNECK_CLEAR_PX) showB = false;
    }
    if (rm.bneck) rm.bneck.node.style.visibility = showB ? "" : "hidden";
    const text = merged ? rm.sel.merged : rm.sel.text;
    if (rm.sel.node.textContent !== text) rm.sel.node.textContent = text;
  }

  // ---------- timeline ----------
  function updateTicks() {
    const plan = state.plan, max = plan.span;
    let ticks = "";
    const names = Object.keys(state.stats.towns);
    for (const town of names) {
      const s = hours(state.stats.towns[town].no_operator.plan_earliest_first_water_on_roads_h);
      ticks += `<i class="tick ${s <= state.t ? "closed" : ""}" style="left:${(s / max) * 100}%" title="First water on the roads of ${esc(town)}, ${esc(at(s))}"></i>`;
    }
    $("ticks").innerHTML = `<span class="tickcap">First water on the roads of ${names.map(esc).join(", ")}</span>` + ticks;
    let axis = "";
    for (let s = 0; s <= max; s += 12 * 3600) {
      axis += `<span style="left:${(s / max) * 100}%">${s === 0 ? "T+0" : `T+${s / 3600} h`}</span>`;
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
    $("t-rel").textContent = BC.fmtT(state.t);
    $("t-clock").textContent = state.plan.dayClock(state.t) || "";
    $("slider").style.setProperty("--p", `${(state.t / state.plan.span) * 100}%`);
  }

  // ---------- panel ----------
  function streetCard() {
    const c = card();
    if (!c) return `<section class="sec muted" id="street-card">Click any street on the map to see its deadline and the road that is still open.</section>`;
    const plan = state.plan;
    const flood = plan.arrivalS(c.lonlat[1], c.lonlat[0]);
    const depth = c.depth ? `<p class="muted small">Water here up to ${c.depth.toFixed(1)} m.</p>` : "";
    const inside = c.inBlocked ? `<p class="muted small" id="street-blocked">Inside an area the operator blocked: it can be left, not entered.</p>` : "";
    const sub = depth + inside;
    const two = (a, b) => (a || b ? `<div class="two">${a || ""}${b || ""}</div>` : "");
    // The raster is read at the clicked pixel. When it has no water there but the road does
    // (a depth or a deadline), "never" would contradict the card, so the cell is left out.
    const noReading = flood === null && ((c.depth !== null && c.depth > 0) || c.deadline !== null);
    const floodCell = noReading ? ""
      : `<div><span>${flood !== null && flood <= state.t ? "Water arrived" : "First water at this spot"}</span>` +
        `<b class="nw">${flood === null ? "never" : esc(at(flood))}</b></div>`;
    const floodNote = flood !== null && c.deadline !== null && flood < c.deadline
      ? `<p class="muted small" id="street-flood-note">The street floods before its road out closes.</p>` : "";
    // The operator's areas can bring the deadline forward. The planned one stays in view.
    const moved = c.deadline !== null && c.planned !== null && Math.floor(c.deadline / 60) < Math.floor(c.planned / 60);
    const movedNote = moved ? `<p class="muted small" id="street-cut">Earlier than the planned ${esc(at(c.planned))}: ` +
      `an area the operator set closes the planned way out.</p>` : "";
    let body;
    if (c.kind === "safe" || c.kind === "dry") {
      body = sub + `<p class="leave"><b id="street-deadline">${c.kind === "safe" ? "Safe ground" : "Stay ready"}</b></p>` +
        `<p class="muted small">Water does not reach this place in any scenario.</p>`;
    } else if (c.kind === "nowhere" || c.kind === "stay") {
      body = sub + `<p class="leave"><b id="street-deadline" class="act">${c.kind === "stay" ? "Stay here" : "Go up"}</b></p>` +
        `<p class="muted small">${c.kind === "stay" ? "This is the highest ground the roads still reach." : "No road out is open at this moment. Rescue needed."}` +
        `${c.deadline !== null ? " The way out closed at " + esc(at(c.deadline)) + "." : ""}</p>` + two(floodCell) + floodNote;
    } else {
      const travel = c.travelS < 60 ? "<1 min" : BC.fmtDuration(c.travelS);
      const to = c.target.where === "evac" ? `To ${esc(c.destination)} via` : c.target.out ? "Via" : "To high ground via";
      const route = `<p class="small" id="street-via">${to} ${esc(c.names.slice(0, 4).join(", ") || "the route on the map")}` +
        `${c.names.length > 4 ? " and on" : ""}. <span class="nw">${(c.lengthM / 1000).toFixed(1)} km, ${esc(travel)}</span> on the road.</p>`;
      const range = moved ? "" : c.deadline !== null && c.rangeHigh !== null && c.rangeHigh > c.deadline
        ? `${esc(BC.fmtT(c.deadline))}. At this point, latest scenario ${esc(at(c.rangeHigh))}` : c.deadline !== null ? esc(BC.fmtT(c.deadline)) : "";
      const head = c.kind === "refuge"
        ? `<p class="leave"><b id="street-deadline" class="act">No way out</b></p><p class="muted small">The way out closed at ${esc(at(c.deadline))}.</p>`
        : c.kind === "last"
          ? `<p class="leave"><span>Leave by</span><b id="street-deadline" class="act">${esc(at(c.deadline))}</b></p><p class="muted small">Past the deadline. The route below still works, but barely.</p>${movedNote}`
          : `<p class="leave"><span>Leave by</span><b id="street-deadline">${esc(at(c.deadline))}</b></p><p class="muted small">${range}</p>${movedNote}`;
      const first = c.bottleneck
        ? `<div><span>Closes first</span><b class="${c.bottleneck.t <= state.t ? "act" : ""}" id="street-first">${esc(streetLabel(c.bottleneck.name) || "Unnamed road")} <span class="nw">${esc(at(c.bottleneck.t))}</span></b></div>` : "";
      body = sub + head + route + two(first, floodCell) + floodNote;
    }
    const ex = state.caseId && CASES.find((x) => x.id === state.caseId);
    // the titles describe the place by car at its own moment, with no operator areas
    const caseLine = ex && PROFILE === "car" && state.t === caseT(ex) && !state.areas.length ? `<p class="muted small" id="case-title">Example place: ${esc(ex.title)}</p>` : "";
    return `<section class="sec" id="street-card" data-kind="${c.kind}" data-where="${c.target ? c.target.where : ""}">${caseLine}<h2 class="big">${esc(streetLabel(c.street) || "Unnamed road")}</h2>${body}</section>`;
  }

  // What an area does to the plan, in one line.
  function areaNote(a) {
    if (a.kind === "evac") {
      return a.usable ? `Routes end here while a road to it is open. ${n0(a.usable)} dry road points.`
        : a.nodes ? "Every road here floods or is blocked, so no route ends here." : "No road inside, so no route ends here.";
    }
    if (a.kind === "blocked") return a.nodes ? `${n0(a.nodes)} road points closed to entry. People inside can leave.` : "No road inside.";
    if (a.kind === "safe") {
      return a.usable ? `${n0(a.usable)} dry road points now count as safe ground.${a.nodes > a.usable ? " Ground the flood reaches stays out." : ""}`
        : a.nodes ? "The flood reaches every road here, so nothing is added." : "No road inside.";
    }
    return a.usable ? `${n0(a.usable)} road points no longer count as a way out.` : "No safe or dry road inside.";
  }

  function areasSection() {
    const tools = Object.entries(KINDS).map(([kind, k]) =>
      `<button type="button" class="btn tool ${kind}${state.tool === kind ? " on" : ""}" data-tool="${kind}" aria-pressed="${state.tool === kind}">${esc(k.add)}</button>`).join("");
    const rows = state.plan.areas.map((a) => `
      <div class="area ${a.kind}" data-area="${esc(a.id)}">
        <i class="asw"></i>
        <div class="abody">
          <div class="aline"><input type="text" class="aname" value="${esc(a.name)}" maxlength="40" aria-label="Name">
            <button type="button" class="btn x" data-remove="${esc(a.id)}" aria-label="Remove ${esc(a.name)}">Remove</button></div>
          <p class="muted small">${esc(KINDS[a.kind].label)}. ${esc(areaNote(a))}</p>
        </div>
      </div>`).join("");
    return `<section class="sec" id="areas"><h2>Operator areas</h2>
      <p class="muted small">Choose what to draw, then click its corners on the map. Routes and deadlines follow at once, here and in the resident app in this browser.</p>
      <div class="tools">${tools}</div>
      ${state.tool ? `<p class="small armed" id="armed">Drawing: ${esc(KINDS[state.tool].label.toLowerCase())}, ${state.draft.length} ${state.draft.length === 1 ? "corner" : "corners"}. ` +
        `Click to add a corner. Double-click, Enter or a click on the first corner finishes. Backspace removes the last corner, Esc cancels.</p>` +
        `<div class="row"><button type="button" class="btn primary" id="draft-finish" ${state.draft.length < 3 ? "disabled" : ""}>Finish the area</button>` +
        `<button type="button" class="btn" id="draft-cancel">Cancel</button></div>` : ""}
      <div id="area-list">${rows || `<p class="muted small">No areas yet.</p>`}</div>
      ${state.areas.length ? `<div class="row"><button type="button" class="btn" id="areas-clear">Remove all areas</button></div>` : ""}
    </section>`;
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
    return `<section class="sec"><h2>Earliest planned deadlines by street</h2>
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

  function renderPanel() {
    const p = $("panel");
    // typing a name or a radius is not interrupted by the clock
    const active = document.activeElement;
    if (active && p.contains(active) && active.tagName === "INPUT" && state.playing !== null) return;
    const scroll = p.scrollTop;
    p.innerHTML = streetCard() + areasSection() + alertSection() + reportSection() + streetsTable() + townsTable();
    p.scrollTop = scroll;
  }

  // ---------- operator areas ----------
  // Applies the areas to the plan and draws: areas, their roads, safe ground, the route, the card.
  function applyAreas(save) {
    if (save) BC.operator.save(state.areas);
    state.plan.setOperator(state.areas);
    if (state.layers) state.layers.setOperator();
    document.body.dataset.areas = String(state.areas.length);
    updateMap();
    renderPanel();
  }
  function draftGeoJSON() {
    const d = state.draft, features = d.map((p) => ({ type: "Feature", properties: {}, geometry: { type: "Point", coordinates: p } }));
    if (d.length > 1) features.push({ type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: d.length > 2 ? d.concat([d[0]]) : d } });
    return { type: "FeatureCollection", features };
  }
  function drawDraft() {
    if (state.map && state.map.getSource("op-draft")) state.map.getSource("op-draft").setData(draftGeoJSON());
  }
  function setTool(kind) {
    state.tool = state.tool === kind ? null : kind;
    state.draft = [];
    drawDraft();
    document.body.dataset.arming = state.tool || "";
    if (state.map) state.map.doubleClickZoom[state.tool ? "disable" : "enable"]();
    $("map-hint").hidden = !state.tool && state.selected >= 0;
    $("map-hint").textContent = state.tool ? `Click the corners of the area: ${KINDS[state.tool].label.toLowerCase()}`
      : "Click any street to see its deadline and the road that is still open";
    renderPanel();
  }
  // One more corner of the polygon. A click on the first corner closes it.
  function addCorner(lngLat, point) {
    const d = state.draft;
    if (d.length >= 3 && point) {
      const first = state.map.project(d[0]);
      if (Math.hypot(first.x - point.x, first.y - point.y) <= CLOSE_PX) return finishArea();
    }
    // the second click of a double-click lands on the corner just placed
    const last = d.length && point ? state.map.project(d[d.length - 1]) : null;
    if (last && Math.hypot(last.x - point.x, last.y - point.y) < 3) return;
    d.push([Number(lngLat.lng.toFixed(6)), Number(lngLat.lat.toFixed(6))]);
    drawDraft();
    renderPanel();
  }
  function finishArea() {
    if (!state.tool || state.draft.length < 3) return;
    const kind = state.tool, ring = state.draft;
    setTool(kind); // off
    $("map-hint").hidden = true;
    addArea(kind, ring);
  }
  // ring: the corners [lon, lat] of the polygon
  function addArea(kind, ring, name, fixedId) {
    if (!KINDS[kind] || !Array.isArray(ring) || ring.length < 3) return null;
    const used = state.areas.filter((a) => a.kind === kind && a.id !== REPORT_ID).length;
    const id = fixedId || `${kind}-${state.areas.reduce((m, a) => Math.max(m, Number(String(a.id).split("-").pop()) || 0), 0) + 1}`;
    state.areas.push({ id, kind, name: name || `${KINDS[kind].label} ${used + 1}`, ring: ring.map((p) => [p[0], p[1]]) });
    applyAreas(true);
    return id;
  }
  function removeArea(id) {
    state.areas = state.areas.filter((a) => a.id !== id);
    applyAreas(true);
  }
  function clearAreas() {
    state.areas = [];
    applyAreas(true);
  }

  // ---------- actions ----------
  function setT(t) {
    state.t = Math.max(0, Math.min(t, state.plan.span));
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
  window.addEventListener("keydown", (e) => {
    if (!state.tool || (e.target && e.target.tagName === "INPUT")) return;
    if (e.key === "Escape") setTool(state.tool);
    else if (e.key === "Enter") finishArea();
    else if (e.key === "Backspace" && state.draft.length) { state.draft.pop(); drawDraft(); renderPanel(); }
  });
  // another tab of the console changed the areas
  window.addEventListener("storage", (e) => {
    if (e.key !== BC.operator.key || !state.plan) return;
    state.areas = BC.operator.load();
    applyAreas(false);
  });
  for (const b of document.querySelectorAll(".pf")) {
    b.addEventListener("click", () => {
      if (b.dataset.profile === PROFILE) return;
      location.search = profileQuery(b.dataset.profile).toString();
    });
  }
  // The other plan opens on the same street and moment. The areas travel in the browser.
  function profileQuery(profile) {
    const q = new URLSearchParams(location.search);
    for (const k of ["case", "lat", "lon", "demo", "fast", "mode", "panel"]) q.delete(k);
    q.set("profile", profile);
    q.set("t", String(state.t));
    if (state.caseId) q.set("case", state.caseId);
    else if (state.selected >= 0) {
      q.set("lat", state.plan.n.lat[state.selected].toFixed(5));
      q.set("lon", state.plan.n.lon[state.selected].toFixed(5));
    }
    return q;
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
    if (e.target.value.startsWith("dam:")) {
      const gid = e.target.value.slice(4);
      location.href = `../dams/${gid ? `?dam=${gid}` : ""}`;
      return;
    }
    const c = CASES.find((x) => x.id === e.target.value);
    if (c) openCase(c);
  });
  $("panel").addEventListener("change", (e) => {
    const row = e.target.closest("[data-area]");
    const area = row && state.areas.find((a) => a.id === row.dataset.area);
    if (!area) return;
    if (e.target.classList.contains("aname")) area.name = e.target.value.trim() || KINDS[area.kind].label;
    applyAreas(true);
  });
  $("panel").addEventListener("toggle", (e) => { if (e.target.tagName === "DETAILS") state.decodeOpen = e.target.open; }, true);
  $("panel").addEventListener("click", (e) => {
    if (e.target.id === "btn-approve") {
      const m = messageFor(state.town);
      if (m) state.approved[`${m.town}|${m.message_type}`] = state.t;
      return renderPanel();
    }
    if (e.target.closest("[data-confirm-report]")) return confirmReport();
    if (e.target.closest("[data-reject-report]")) { state.reportRejected = true; updateReportPin(); return renderPanel(); }
    if (e.target.closest("[data-undo-report]")) {
      state.reportRejected = false;
      if (reportDone()) return removeArea(REPORT_ID);
      updateReportPin();
      return renderPanel();
    }
    if (e.target.id === "draft-finish") return finishArea();
    if (e.target.id === "draft-cancel") return setTool(state.tool);
    const town = e.target.closest("tr[data-town]");
    if (town) {
      state.town = town.dataset.town;
      return renderPanel();
    }
    const tool = e.target.closest("[data-tool]");
    if (tool) return setTool(tool.dataset.tool);
    const remove = e.target.closest("[data-remove]");
    if (remove) return removeArea(remove.dataset.remove);
    if (e.target.id === "areas-clear") return clearAreas();
    if (e.target.closest("input")) return;
    const row = e.target.closest("[data-area]");
    if (row) {
      const a = state.areas.find((x) => x.id === row.dataset.area);
      const shown = a && state.plan.areas.find((x) => x.id === a.id);
      if (shown) state.map.easeTo({ center: [shown.lon, shown.lat], zoom: Math.max(state.map.getZoom(), 12.5), duration: 600 });
      return;
    }
    const fly = e.target.closest("tr[data-fly]");
    if (fly) {
      const c = TOWNS[fly.dataset.fly];
      if (c) state.map.easeTo({ center: c, zoom: 12, duration: 600 });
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

  // ---------- demo script: the plan plays by itself ----------
  async function runDemo(fast) {
    const wait = (ms) => new Promise((r) => setTimeout(r, fast ? 50 : ms));
    // after every jump the map shows the new moment before the next step starts
    const shown = () => mapSettled(fast ? 3000 : 8000);
    document.body.dataset.demo = "running";
    // 1. Water moves down the Dnipro, roads close one after another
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
    await wait(1000);
    document.body.dataset.demo = "done";
  }

  // View for acceptance tests, and the operator's actions without the mouse.
  window.BreachClockConsole = {
    time: () => state.t,
    span: () => state.plan.span,
    card: () => { const c = card(); return c && { kind: c.kind, deadline: c.deadline, planned: c.planned, street: c.street, names: c.names,
      bottleneck: c.bottleneck && c.bottleneck.t, where: c.target ? c.target.where : null, destination: c.destination || null,
      end: c.coords.length ? c.coords[c.coords.length - 1] : null, coords: c.coords.length }; },
    closedRoads: () => { let k = 0; const p = state.plan; for (let i = 0; i < p.e.u.length; i++) { const c = p.closeOf(i); if (c !== null && c <= state.t) k++; } return k; },
    // what the map shows: the route line of the card is drawn, the roads are those of the moment
    mapShows: () => ({ route: state.routeSentKey !== "" && state.routeDrawnKey === state.routeSentKey, roadsForNow: !!state.map && roadsAreForNow() }),
    select: (lat, lon) => selectPoint(lat, lon, false),
    areas: () => state.plan.areas.map((a) => ({ id: a.id, kind: a.kind, name: a.name, corners: a.ring.length, nodes: a.nodes, usable: a.usable })),
    // a polygon by its corners [lon, lat]; addArea draws a round one of 32 corners, r metres around a point
    addPolygon: (kind, ring, name) => addArea(kind, ring, name),
    addArea: (kind, lat, lon, r, name) => addArea(kind, BC.circleRing({ lat, lon, r }, 32).slice(0, -1), name),
    draft: () => state.draft.length,
    saturation: () => state.map.getPaintProperty("osm", "raster-saturation"),
    waterOpacity: () => state.map.getPaintProperty("water", "raster-opacity"),
    removeArea,
    clearAreas,
    // puts the point in the middle of the map and says where that is on it
    project: (lat, lon) => { state.map.jumpTo({ center: [lon, lat] }); const p = state.map.project([lon, lat]); return { x: p.x, y: p.y }; },
    layers: () => state.map.getStyle().layers.map((l) => l.id),
    look: () => ({ roads: state.map.getPaintProperty("roads", "line-color"), closed: state.map.getPaintProperty("roads-closed", "line-color"),
      route: state.map.getPaintProperty("route", "line-color") }),
    metres,
    // does the route on show pass within r metres of a point?
    routeEnters: (lat, lon, r) => { const c = card(); return !!c && c.coords.some((p) => metres(p[1], p[0], lat, lon) <= r); },
    // a road point on dry ground outside the safe zone, [lat, lon]
    dryNotSafe: () => { const n = state.plan.n; for (let i = 0; i < state.plan.count; i++) { if (n.dry[i] && !n.safe[i] && !state.plan.floods(i)) return [n.lat[i], n.lon[i]]; } return null; },
  };
  function metres(lat1, lon1, lat2, lon2) {
    return Math.hypot((lon2 - lon1) * Math.cos((lat1 * Math.PI) / 180), lat2 - lat1) * 111320;
  }

  // ---------- start ----------
  async function start() {
    const base = `${DATA}/${PROFILE}`;
    const [plan, islands, streets, stats, alerts, report, osnma] = await Promise.all([
      BC.loadPlan(base, `${DATA}/car`),
      BC.getJSON(`${DATA}/car/islands.geojson`),
      BC.getJSON(`${base}/streets.json`),
      BC.getJSON(`${DATA}/stats.json`),
      BC.getJSON(`${DATA}/alerts.json`),
      BC.getJSON(`${DATA}/report.json`),
      BC.getJSON(`${DATA}/osnma.json`),
    ]);
    Object.assign(state, { plan, islands, streets, stats, alerts, report, osnma });
    if (towns().includes(params.get("town"))) state.town = params.get("town");
    state.areas = BC.operator.load();
    plan.setOperator(state.areas);
    document.body.dataset.areas = String(state.areas.length);
    $("dam-name").textContent = "Kakhovka dam";
    $("badge-hindcast").hidden = false;
    $("slider").max = String(plan.span);
    for (const b of document.querySelectorAll(".pf")) {
      b.classList.toggle("on", b.dataset.profile === PROFILE);
      b.setAttribute("aria-pressed", String(b.dataset.profile === PROFILE));
    }
    // legend of the road colours, from the same scale the map uses
    const R = BC.ROUTING, text = ["Closes within 1 h", "1 to 3 h", "3 to 6 h", "6 to 12 h", "12 to 24 h", "More than a day left"];
    $("legend-roads").innerHTML = R.colours.map((c, i) => `<span><i class="ln" style="border-color:${c}"></i>${text[i]}</span>`).join("");
    // the place only, so the list is not cut; the same street at several moments gets its time
    const repeats = (c) => CASES.filter((x) => x.place === c.place).length > 1;
    $("cases").innerHTML = `<option value="">Places and dams</option><optgroup label="Kakhovka dam, example places">` +
      CASES.map((c) => `<option value="${esc(c.id)}" title="${esc(c.place)}: ${esc(c.title)}">` +
        `${esc(c.place)}${repeats(c) ? `, ${esc(BC.fmtT(caseT(c)))}` : ""}</option>`).join("") +
      `</optgroup><optgroup label="Other dams, flood model only" id="other-dams">` +
      OTHER_DAMS.map(([gid, name]) => `<option value="dam:${gid}">${esc(name)}</option>`).join("") +
      `<option value="dam:">All 113 dams in the EU</option></optgroup>`;
    initMap();
    // state first, then one draw (the map draws on load with the same state)
    const first = CASES.find((c) => c.id === params.get("case"));
    const lat = Number(params.get("lat")), lon = Number(params.get("lon"));
    const place = first || (params.get("lat") && Number.isFinite(lat) && Number.isFinite(lon) ? { lat, lon } : null);
    if (place) {
      choose(place.lat, place.lon, false);
      if (first) { state.caseId = first.id; $("cases").value = first.id; }
      state.map.jumpTo({ center: [place.lon, place.lat], zoom: 13.2 });
    }
    setT(params.get("t") !== null ? Number(params.get("t")) || 0 : first ? caseT(first) : 0);
    // "panel=alerts" or "panel=reports" opens with that part of the panel in view
    const part = { alerts: "alerts-sec", reports: "reports-sec", areas: "areas" }[params.get("panel")];
    if (part && $(part)) $(part).scrollIntoView({ block: "start" });
    document.body.dataset.ready = "1";
    if (params.get("demo") === "1") mapReady.then(() => runDemo(params.get("fast") === "1"));
  }
  start().catch((err) => {
    $("panel").innerHTML = `<section class="sec">Could not load the plan: ${esc(err.message)}</section>`;
  });
})();
