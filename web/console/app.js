// BreachClock operator console (web/console). Plan, Live, Drill.
// Reads one data file. Later the same data comes from the API (src/api).
// The console computes no depths, arrival times or deadlines. It only shows them.

(function () {
  "use strict";

  const DATA_URL = "../synthetic/console.json";
  const OPERATOR = "operator.demo"; // synthetic user (C-10)
  const SOON_S = 1800;       // "closes within 30 min" colour on the map, display only
  const RECENT_S = 1200;     // a closed bridge keeps its label for 20 min, display only
  const CAP_MAX = 93;        // maximum CAP text length, technical spec section 5 ("to confirm")
  const ZONE_WORD = { A: "Evacuate", B: "Go up, no road", C: "Prepare" };

  BC.initTheme();
  const params = new URLSearchParams(location.search);
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const n0 = (x) => Number(x).toLocaleString("en");

  const state = {
    data: null,
    nodes: [], // current nodes (replaced after a confirmed report)
    edges: [],
    mode: "plan",
    t: 0,
    scenario: "ENS",
    liveScenario: null,
    selected: null,
    confirmed: null, // {scenario, t}
    confirmedReports: new Set(),
    zone: "A",       // zone whose alert is shown
    alertText: {},   // edited CAP text per zone
    approved: {},    // zone -> t of approval
    editing: false,
    log: [],
    playing: null,
    map: null,
    markers: [],
    flags: {},
  };

  // ---------- helpers ----------
  function view() {
    // plan-like object for the shared helpers, using the current nodes and edges
    return { ...state.data, nodes: state.nodes, edges: state.edges };
  }
  function isEvent() { return state.mode === "live" || state.mode === "drill"; }
  function clock(s) { return BC.fmtClock(state.data, s); }
  // Plan speaks in time after the breach, an event speaks in clock time.
  function at(s) {
    if (s === null || s === undefined) return "none";
    return (isEvent() && clock(s)) || BC.fmtT(s);
  }
  function tClose(e) {
    if (state.scenario === "ENS" || isEvent()) return e.t_close_s;
    const v = e.t_close_by_scenario ? e.t_close_by_scenario[state.scenario] : e.t_close_s;
    return v === undefined ? e.t_close_s : v;
  }
  function status(e) {
    const tc = tClose(e);
    if (tc === null || tc === undefined) return "never";
    return tc <= state.t ? "closed" : tc <= state.t + SOON_S ? "soon" : "open";
  }
  function addLog(text) {
    state.log.push({ t: state.t, who: OPERATOR, text });
    renderPanel();
  }

  // ---------- map ----------
  function roadsGeoJSON() {
    return {
      type: "FeatureCollection",
      features: state.edges.map((e) => ({ type: "Feature", properties: { edge_id: e.edge_id, status: status(e), name: e.name },
        geometry: { type: "LineString", coordinates: e.geometry } })),
    };
  }

  function paintMap() {
    const map = state.map;
    if (!map || !map.getLayer("roads")) return;
    const v = BC.cssVar;
    map.setPaintProperty("bg", "background-color", v("--map-land"));
    map.setPaintProperty("reservoir", "fill-color", v("--water-all"));
    if (map.getLayer("river")) map.setPaintProperty("river", "line-color", v("--river"));
    map.setPaintProperty("water-fast", "fill-color", v("--water-fast"));
    map.setPaintProperty("water-all", "fill-color", v("--water-all"));
    map.setPaintProperty("zones", "line-color", ["match", ["get", "zone_id"], "A", v("--act-ink"), "C", v("--soon-ink"), v("--ink")]);
    map.setPaintProperty("roads", "line-color", ["match", ["get", "status"], "soon", v("--soon-ink"), "never", v("--road-never"), v("--road")]);
    map.setPaintProperty("roads-closed", "line-color", v("--act-ink"));
    map.setPaintProperty("route-casing", "line-color", v("--route-casing"));
    map.setPaintProperty("route", "line-color", v("--way-ink"));
  }

  function initMap() {
    const d = state.data;
    const map = new maplibregl.Map({
      container: "map",
      style: BC.blankStyle(BC.cssVar("--map-land")),
      bounds: BC.bounds(d),
      fitBoundsOptions: { padding: { top: 70, bottom: 70, left: 90, right: 130 } },
      attributionControl: false,
    });
    map.addControl(new maplibregl.AttributionControl({
      compact: false,
      customAttribution: "© Copernicus · © OpenStreetMap contributors" + (d.synthetic ? " · SYNTHETIC" : ""),
    }), "top-right");
    state.map = map;
    map.on("load", () => {
      const line = { "line-cap": "butt", "line-join": "miter" };
      map.addSource("reservoir", { type: "geojson", data: d.reservoir });
      map.addLayer({ id: "reservoir", type: "fill", source: "reservoir", paint: { "fill-color": "#9fc0dd" } });
      map.addSource("water", { type: "geojson", data: d.water });
      map.addLayer({ id: "water-fast", type: "fill", source: "water",
        paint: { "fill-color": "#cfe0ee", "fill-antialias": false }, filter: ["<=", ["get", "a_S1"], 0] });
      map.addLayer({ id: "water-all", type: "fill", source: "water",
        paint: { "fill-color": "#9fc0dd", "fill-antialias": false }, filter: ["<=", ["get", "a_S3"], 0] });
      if (d.river) {
        map.addSource("river", { type: "geojson", data: d.river });
        map.addLayer({ id: "river", type: "line", source: "river", paint: { "line-color": "#4f7cac", "line-width": 5 } });
      }
      map.addSource("zones", { type: "geojson", data: d.zones });
      map.addLayer({ id: "zones", type: "line", source: "zones", layout: { visibility: "none" },
        paint: { "line-color": "#c8102e", "line-width": 1.5, "line-dasharray": [1, 2.5] } });
      map.addSource("roads", { type: "geojson", data: roadsGeoJSON() });
      map.addLayer({ id: "roads", type: "line", source: "roads", layout: line, filter: ["!=", ["get", "status"], "closed"],
        paint: { "line-color": "#8f9193", "line-width": 3.5 } });
      map.addLayer({ id: "roads-closed", type: "line", source: "roads", layout: line, filter: ["==", ["get", "status"], "closed"],
        paint: { "line-color": "#c8102e", "line-width": 3.5, "line-dasharray": [2, 1.4] } });
      map.addSource("route", { type: "geojson", data: BC.routeGeoJSON(view(), []) });
      map.addLayer({ id: "route-casing", type: "line", source: "route", layout: line, paint: { "line-color": "#ffffff", "line-width": 10 } });
      map.addLayer({ id: "route", type: "line", source: "route", layout: line, paint: { "line-color": "#00704a", "line-width": 6 } });
      paintMap();
      document.body.dataset.mapReady = "1";
      updateMap();
    });
    BC.onThemeChange(paintMap);
  }

  function el(cls, text) {
    const d = document.createElement("div");
    d.className = cls;
    if (text) d.textContent = text;
    return d;
  }
  function addMarker(lonlat, node, anchor, offset) {
    const m = new maplibregl.Marker({ element: node, anchor: anchor || "center", offset: offset || [0, 0] })
      .setLngLat(lonlat).addTo(state.map);
    state.markers.push(m);
  }

  function waterFilters() {
    const one = !isEvent() && state.scenario !== "ENS";
    const list = state.data.scenarios;
    const all = "a_" + (one ? state.scenario : list[list.length - 1].scenario_id); // the last scenario is the slowest
    return {
      fast: one ? ["==", 1, 0] : ["<=", ["get", "a_" + state.data.scenarios[0].scenario_id], state.t],
      all: ["<=", ["get", all], state.t],
    };
  }

  function updateMap() {
    const map = state.map;
    if (!map || !map.getSource("roads")) return;
    const d = state.data;
    const f = waterFilters();
    map.setFilter("water-fast", f.fast);
    map.setFilter("water-all", f.all);
    map.getSource("roads").setData(roadsGeoJSON());
    const sel = state.nodes.find((x) => x.node_id === state.selected);
    map.getSource("route").setData(BC.routeGeoJSON(view(), sel ? sel.route_edges : []));
    const showZones = isEvent() && state.confirmed;
    map.setLayoutProperty("zones", "visibility", showZones ? "visible" : "none");

    for (const m of state.markers) m.remove();
    state.markers = [];
    for (const n of state.nodes) {
      const isSel = n.node_id === state.selected;
      const dot = el("nd" + (isSel ? " sel" : n.safe ? " safe" : ""));
      dot.title = n.name;
      dot.addEventListener("click", (ev) => { ev.stopPropagation(); select(n.node_id); });
      addMarker(n.lonlat, dot);
      if (isSel) addMarker(n.lonlat, el("maplbl strong", n.name), "top", [10, 14]);
      else addMarker(n.lonlat, el("maplbl", n.name), "bottom-left", [9, -3]);
    }
    const first = sel && sel.first_closing_edge;
    for (const e of state.edges) {
      if (!e.bridge) continue;
      const st = status(e);
      const tc = tClose(e);
      const show = e.edge_id === first || st === "soon" || (st === "closed" && state.t - tc <= RECENT_S);
      if (!show || st === "never") continue;
      addMarker(BC.edgeMid(e), el("maplbl strong", `${e.name}, ${st === "closed" ? "closed" : "closes"} ${at(tc)}`), "top-left", [-34, 8]);
    }
    if (showZones) {
      for (const z of d.zones.features) {
        const ring = z.geometry.coordinates[0];
        const id = z.properties.zone_id;
        const top = ring.reduce((a, p) => (p[1] > a[1] ? p : a), ring[0]);
        const midLat = ring.reduce((a, p) => a + p[1], 0) / ring.length;
        const west = ring.filter((p) => p[1] >= midLat).reduce((a, p) => (p[0] < a[0] ? p : a), top);
        if (id === "A") addMarker(west, el("maplbl zone", `Zone A, ${ZONE_WORD.A.toLowerCase()}`), "bottom-right", [-8, -6]);
        else if (id === "B") addMarker(west, el("maplbl zone", "Zone B"), "right", [-8, 0]);
        else addMarker(top, el("maplbl zone", `Zone ${id}, ${(ZONE_WORD[id] || "").toLowerCase()}`), "bottom", [0, -6]);
      }
    }
    updateFlags();
    updateTicks();
  }

  function visibleReports() {
    if (!isEvent()) return [];
    return state.data.reports.filter((r) => r.reported_s <= state.t);
  }

  function updateFlags() {
    const map = state.map;
    const vis = new Set(visibleReports().map((r) => r.report_id));
    for (const r of state.data.reports) {
      let m = state.flags[r.report_id];
      if (vis.has(r.report_id)) {
        if (!m) {
          const pin = el(`flag ${r.trust}`);
          pin.title = `${r.note} (trust ${r.trust})`;
          pin.dataset.report = r.report_id;
          pin.innerHTML = `<b></b><i>${r.trust === "low" ? "?" : esc(r.report_id)}</i>`;
          m = [new maplibregl.Marker({ element: pin, anchor: "bottom" }).setLngLat(r.position).addTo(map)];
          if (r.trust === "low") {
            m.push(new maplibregl.Marker({ element: el("maplbl", `${r.report_id}, low trust`), anchor: "left", offset: [18, -20] })
              .setLngLat(r.position).addTo(map));
          }
          state.flags[r.report_id] = m;
        }
        m[0].getElement().classList.toggle("confirmed", state.confirmedReports.has(r.report_id));
      } else if (m) {
        m.forEach((x) => x.remove());
        delete state.flags[r.report_id];
      }
    }
  }

  // ---------- timeline ----------
  function updateTicks() {
    const max = state.data.time_max_s;
    $("ticks").innerHTML = state.edges.filter((e) => e.bridge && tClose(e) !== null && tClose(e) <= max).map((e) =>
      `<i class="tick ${status(e) === "closed" ? "closed" : ""}" style="left:${(tClose(e) / max) * 100}%"><span>${esc(e.name.replace(/ Bridge$/, ""))}</span></i>`).join("");
    let axis = "";
    for (let s = 0; s <= max; s += 3600) {
      const label = isEvent() && clock(s) ? clock(s) : s === 0 ? "T+0" : BC.fmtT(s);
      axis += `<span style="left:${(s / max) * 100}%">${esc(label)}</span>`;
    }
    $("axis").innerHTML = axis;
  }

  function updateHeader() {
    const ev = isEvent();
    $("tcaption").textContent = ev ? "since breach" : "after breach";
    $("t-rel").textContent = BC.fmtT(state.t);
    $("t-clock").textContent = ev ? clock(state.t) || "" : "";
    $("operator").hidden = !ev;
    $("operator").textContent = OPERATOR;
    $("scenario-wrap").hidden = ev;
    $("slider").style.setProperty("--p", `${(state.t / state.data.time_max_s) * 100}%`);
  }

  // ---------- panel ----------
  function streetCard() {
    const n = state.nodes.find((x) => x.node_id === state.selected);
    if (!n) return `<section class="sec muted">Click a street on the map or in the list to see its card.</section>`;
    const c = BC.cardFor(view(), n, "car");
    const people = n.population ? `${n0(n.population)} people. ` : "";
    let body;
    if (c.kind === "safe") {
      body = `<p class="muted small">${people}Safe zone</p><p class="leave"><b id="street-deadline">Stay</b></p>` +
        `<p class="muted small">Water does not reach this place in any scenario.</p>`;
    } else if (c.kind === "no_route") {
      body = `<p class="muted small">${people}No safe road left</p><p class="leave"><b id="street-deadline">Go up</b></p>` +
        `<p class="muted small">Rescue needed.</p>` +
        `<div class="two"><div><span>Street floods</span><b class="act">${esc(at(c.flood_s))}</b></div></div>`;
    } else {
      const range = c.range_s && c.range_s[1] > c.range_s[0]
        ? `<p class="muted small">From ${esc(at(c.range_s[0]))} to ${esc(at(c.range_s[1]))} depending on scenario</p>` : "";
      const closed = c.first_edge && c.first_close_s <= state.t;
      body = `<p class="muted small">${people}Via <span id="street-via">${esc(BC.routeSummary(c.route_edges, BC.edgeIndex(view()), ", "))}</span></p>` +
        `<p class="leave"><span>Leave by</span><b id="street-deadline">${esc(at(c.deadline_s))}</b></p>` + range +
        `<div class="two">` +
        (c.first_edge ? `<div><span>Closes first</span><b class="${closed ? "act" : ""}">${esc(c.first_edge.name)} ${esc(at(c.first_close_s))}</b></div>` : "") +
        `<div><span>Street floods</span><b>${esc(at(c.flood_s))}</b></div></div>`;
    }
    return `<section class="sec" id="street-card"><h2 class="big">${esc(n.name)}</h2>${body}</section>`;
  }

  function rankingTable() {
    const rows = state.data.ranking.map((r) => `
      <tr class="click ${r.people_lt60 > 0 ? "hot" : ""} ${r.node_id === state.selected ? "sel" : ""}" data-node="${esc(r.node_id)}">
        <td>${esc(r.settlement)}</td>
        <td class="num lt">${n0(r.people_lt60)}</td>
        <td class="num">${n0(r.population)}</td>
        <td class="num">${r.flood_s === null ? "none" : esc(at(r.flood_s))}</td>
      </tr>`).join("");
    const total = state.data.ranking.reduce((a, r) => a + r.people_lt60, 0);
    return `<section class="sec"><p class="total"><b id="lt60-total">${n0(total)}</b><span>people have less than 60 min</span></p>
      <table id="ranking"><thead><tr><th>Settlement</th><th class="num">Under 60 min</th><th class="num">People</th><th class="num">Water</th></tr></thead>
      <tbody>${rows}</tbody></table>
      ${state.data.synthetic ? `<p class="muted small" style="margin-top:12px">${esc(state.data.synthetic_note)}</p>` : ""}</section>`;
  }

  function scenarioWords(id) {
    const list = state.data.scenarios;
    const s = list.find((x) => x.scenario_id === id);
    if (!s) return id;
    return `${s.label.charAt(0).toUpperCase()}${s.label.slice(1)} of ${list.length}`;
  }

  function alertSection() {
    const d = state.data;
    const a = d.alerts.find((x) => x.zone_id === state.zone);
    if (!a) return "";
    const text = state.alertText[a.zone_id] ?? a.cap_text;
    const done = state.approved[a.zone_id];
    const bits = a.camf_bits.replace(/(.{4})/g, "$1 ").trim();
    const dec = Object.entries(a.camf_decoded).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
    const head = done !== undefined ? "Approved" : `${a.status.charAt(0).toUpperCase()}${a.status.slice(1)}, not sent`;
    let actions;
    if (done !== undefined) {
      actions = `<span class="small" id="alert-approved">Approved at ${esc(at(done))} by ${esc(OPERATOR)}. This demo transmits nothing.</span>`;
    } else if (state.editing) {
      actions = `<button type="button" class="btn primary" id="btn-save">Save text</button><button type="button" class="btn" id="btn-cancel">Cancel</button>`;
    } else {
      actions = `<button type="button" class="btn primary" id="btn-approve">Approve and send</button><button type="button" class="btn" id="btn-edit">Edit</button>`;
    }
    return `<section class="sec" id="alert" data-zone="${esc(a.zone_id)}">
      <h2>Alert for zone ${esc(a.zone_id)} <span class="draft">${esc(head)}</span></h2>
      <div class="cap">${state.editing
        ? `<textarea class="cap-text" id="cap-edit" maxlength="${CAP_MAX}" aria-label="Alert text">${esc(text)}</textarea>`
        : `<div class="cap-text">${esc(text)}</div>`}
        <div class="muted small">EU-Alert, <span id="cap-len">${text.length}</span> of ${CAP_MAX} characters</div></div>
      <div class="camf">${esc(bits)}</div>
      <details ${state.decodeOpen ? "open" : ""}><summary class="small"><span class="muted">Galileo EWSS, <span class="camf-len">${a.camf_bits.length}</span> bits${a.synthetic ? ", SYNTHETIC placeholder" : ""}. </span><u>Decode</u></summary>
        <dl class="kv">${dec}</dl></details>
      <div class="row">${actions}</div>
    </section>`;
  }

  function logLines() {
    const lines = state.log.map((l) => ({ t: l.t, text: `${l.who} ${l.text}` }));
    for (const r of visibleReports()) lines.push({ t: r.reported_s, text: `report ${r.report_id} received, ${r.trust} trust` });
    lines.sort((a, b) => a.t - b.t);
    return lines;
  }

  function livePanel() {
    const d = state.data;
    let html = "";
    if (!state.confirmed) {
      const sc = state.liveScenario || d.scenarios[0].scenario_id;
      html += `<section class="sec"><h2>Confirm the scenario</h2>
        <p class="muted small">Breach signal from the operator of ${esc(d.dam.name)}${clock(0) ? " at " + esc(clock(0)) : ""}. Zones and alert texts are built after you confirm.</p>
        <div class="row"><select id="live-scenario" aria-label="Scenario">${d.scenarios.map((s) =>
          `<option value="${esc(s.scenario_id)}" ${s.scenario_id === sc ? "selected" : ""}>${esc(s.scenario_id)}, ${esc(s.label)}</option>`).join("")}</select>
        <button type="button" class="btn primary" id="btn-confirm" data-scenario="${esc(sc)}">Confirm scenario ${esc(sc)}</button></div></section>`;
    } else {
      html += `<section class="sec" id="confirmed-box"><h2>Scenario ${esc(state.confirmed.scenario)} confirmed</h2>
        <p class="muted small">${esc(scenarioWords(state.confirmed.scenario))}. Confirmed at ${esc(at(state.confirmed.t))} by ${esc(OPERATOR)}</p></section>`;
      html += `<section class="sec"><table class="zones" id="zones"><thead><tr><th>Zones</th><th class="num">People</th><th class="num">Earliest deadline</th></tr></thead><tbody>`;
      for (const z of d.zones.features) {
        const p = z.properties;
        html += `<tr class="zone click ${p.zone_id === state.zone ? "sel" : ""}" data-zone="${esc(p.zone_id)}">
          <td><i class="zsq"></i><b>${esc(p.zone_id)}</b>&ensp;${esc(ZONE_WORD[p.zone_class] || p.instruction_code)}</td>
          <td class="num">${n0(p.population)}</td>
          <td class="num">${p.deadline_min_s === null ? "none" : `<b>${esc(at(p.deadline_min_s))}</b>`}</td></tr>`;
      }
      html += `</tbody></table></section>` + alertSection();
    }

    const reps = visibleReports().slice().sort((a, b) => b.reported_s - a.reported_s);
    html += `<section class="sec"><h2>Field reports</h2>`;
    if (!reps.length) html += `<p class="muted small">No reports yet.</p>`;
    for (const r of reps) {
      const done = state.confirmedReports.has(r.report_id);
      const low = r.trust === "low";
      const why = low ? "Low trust, position may be spoofed"
        : `${r.trust.charAt(0).toUpperCase()}${r.trust.slice(1)} trust, position checked by OSNMA`;
      html += `<div class="report" data-report="${esc(r.report_id)}">
        <div><b>${esc(r.note)}</b><span class="small ${low ? "act" : "muted"}" title="${esc(r.trust_reason)}">${esc(r.report_id)} at ${esc(at(r.reported_s))}. ${esc(why)}</span></div>
        ${done ? `<span class="done">Confirmed, routes recomputed</span>`
          : `<button type="button" class="btn" data-confirm-report="${esc(r.report_id)}" ${low ? "disabled" : ""}>${low ? "Can't confirm" : "Confirm"}</button>`}
      </div>`;
    }
    html += `</section>` + streetCard();

    const lines = logLines();
    html += `<section class="sec"><h2>Log</h2><div class="log" id="log">${lines.length
      ? lines.map((l) => `<div>${esc(at(l.t))} ${esc(l.text)}</div>`).join("")
      : `<span class="muted">No actions yet.</span>`}</div></section>`;
    return html;
  }

  function planPanel() {
    return streetCard() + rankingTable();
  }

  function renderPanel() {
    const p = $("panel");
    if (state.editing && document.activeElement && document.activeElement.id === "cap-edit") return; // do not drop the text being typed
    const scroll = p.scrollTop;
    p.innerHTML = isEvent() ? livePanel() : planPanel();
    p.scrollTop = scroll;
  }

  // ---------- actions ----------
  function setT(t) {
    state.t = Math.max(0, Math.min(t, state.data.time_max_s));
    $("slider").value = String(state.t);
    updateHeader();
    updateMap();
    renderPanel();
  }

  function select(id) {
    state.selected = id;
    updateMap();
    renderPanel();
  }

  function setMode(m) {
    if (!["plan", "live", "drill"].includes(m)) m = "plan";
    state.mode = m;
    document.body.dataset.mode = m;
    for (const b of document.querySelectorAll(".mode")) {
      b.classList.toggle("active", b.dataset.mode === m);
      b.setAttribute("aria-selected", String(b.dataset.mode === m));
    }
    $("exercise-banner").hidden = m !== "drill";
    updateHeader();
    updateMap();
    renderPanel();
    if (state.map) state.map.resize();
  }

  function confirmScenario(sc) {
    state.confirmed = { scenario: sc, t: state.t };
    addLog(`confirmed scenario ${sc}${state.mode === "drill" ? " (EXERCISE)" : ""}`);
    updateMap();
  }

  function confirmReport(id) {
    const r = state.data.reports.find((x) => x.report_id === id);
    if (!r || r.trust === "low") return; // low trust reports do not change routes
    state.confirmedReports.add(id);
    const after = state.data.after_report && state.data.after_report[id];
    if (after) {
      state.nodes = after.nodes;
      state.edges = after.edges;
    }
    addLog(`confirmed report ${id} "${r.note}", routes recomputed`);
    updateMap();
  }

  function play(to, ms) {
    stop();
    const from = state.t;
    const target = to ?? state.data.time_max_s;
    const dur = ms ?? 12000;
    const t0 = performance.now();
    $("play").classList.add("on");
    $("play").setAttribute("aria-label", "Pause");
    return new Promise((resolve) => {
      function step(now) {
        const k = Math.min(1, (now - t0) / dur);
        setT(Math.round((from + (target - from) * k) / 60) * 60);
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
    if (state.t >= state.data.time_max_s) setT(0);
    play(state.data.time_max_s, 12000 * (1 - state.t / state.data.time_max_s) || 12000);
  });
  $("slider").addEventListener("input", (e) => { stop(); setT(Number(e.target.value)); });
  for (const b of document.querySelectorAll(".mode")) b.addEventListener("click", () => setMode(b.dataset.mode));
  $("scenario").addEventListener("change", (e) => { state.scenario = e.target.value; updateMap(); renderPanel(); });
  $("panel").addEventListener("change", (e) => {
    if (e.target.id === "live-scenario") { state.liveScenario = e.target.value; renderPanel(); }
  });
  $("panel").addEventListener("input", (e) => {
    if (e.target.id === "cap-edit") $("cap-len").textContent = e.target.value.length;
  });
  $("panel").addEventListener("toggle", (e) => { if (e.target.tagName === "DETAILS") state.decodeOpen = e.target.open; }, true);
  $("panel").addEventListener("click", (e) => {
    const id = e.target.id;
    if (id === "btn-confirm") return confirmScenario(e.target.dataset.scenario);
    if (id === "btn-edit") { state.editing = true; renderPanel(); return $("cap-edit").focus(); }
    if (id === "btn-cancel") { state.editing = false; return renderPanel(); }
    if (id === "btn-save") {
      const text = $("cap-edit").value.trim().slice(0, CAP_MAX);
      state.editing = false;
      if (text) { state.alertText[state.zone] = text; return addLog(`edited alert text for zone ${state.zone}`); }
      return renderPanel();
    }
    if (id === "btn-approve") {
      state.approved[state.zone] = state.t;
      return addLog(`approved alert for zone ${state.zone}${state.mode === "drill" ? " (EXERCISE)" : ""}, nothing transmitted in this demo`);
    }
    const rep = e.target.closest("[data-confirm-report]");
    if (rep && !rep.disabled) return confirmReport(rep.dataset.confirmReport);
    const zone = e.target.closest("tr[data-zone]");
    if (zone) { state.zone = zone.dataset.zone; state.editing = false; return renderPanel(); }
    const row = e.target.closest("tr[data-node]");
    if (row) return select(row.dataset.node);
  });

  // ---------- demo script (technical spec, section 11, console steps) ----------
  async function runDemo(fast) {
    const wait = (ms) => new Promise((r) => setTimeout(r, fast ? 50 : ms));
    const d = state.data;
    document.body.dataset.demo = "running";
    // 1. Plan: water moves down the valley, roads close one after another
    setMode("plan");
    setT(0);
    await wait(1500);
    await play(5400, fast ? 300 : 12000);
    // 2. One street: the bridge closes before the water reaches the house
    select(d.featured_node);
    await wait(4000);
    // 3. Live: the operator confirms the scenario, zones and alert texts appear
    setMode("live");
    setT(600);
    await wait(2500);
    confirmScenario(d.scenarios[0].scenario_id);
    await wait(4000);
    // 5. Field reports: the spoofed one gets low trust, the genuine one changes routes
    await play(2700, fast ? 200 : 4000);
    await wait(3000);
    const genuine = d.reports.find((r) => r.trust !== "low");
    if (genuine) confirmReport(genuine.report_id);
    await wait(1000);
    document.body.dataset.demo = "done";
  }

  // Read-only view for acceptance tests.
  window.BreachClockConsole = {
    roadStatus: () => Object.fromEntries(roadsGeoJSON().features.map((f) => [f.properties.edge_id, f.properties.status])),
    time: () => state.t,
  };

  // ---------- start ----------
  fetch(DATA_URL)
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then((d) => {
      state.data = d;
      state.nodes = d.nodes;
      state.edges = d.edges;
      $("dam-name").textContent = d.dam.name;
      $("badge-synthetic").hidden = !d.synthetic;
      $("synthetic-attr").hidden = !d.synthetic;
      $("badge-hindcast").hidden = !d.hindcast;
      $("slider").max = String(d.time_max_s);
      $("scenario").innerHTML = `<option value="ENS">All, earliest</option>` +
        d.scenarios.map((s) => `<option value="${esc(s.scenario_id)}">${esc(s.scenario_id)}, ${esc(s.label)}</option>`).join("");
      state.selected = d.featured_node;
      initMap();
      setMode(params.get("mode") || "plan");
      setT(Number(params.get("t")) || 0);
      document.body.dataset.ready = "1";
      if (params.get("demo") === "1") {
        const go = () => runDemo(params.get("fast") === "1");
        if (document.body.dataset.mapReady) go(); else state.map.once("load", () => setTimeout(go, 0));
      }
    })
    .catch((err) => {
      $("panel").innerHTML = `<section class="sec">Could not load data: ${esc(err.message)}</section>`;
    });
})();
