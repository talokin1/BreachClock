// BreachClock resident app (web/citizen). Offline PWA.
// Privacy (INV-3, AC-11.4): the home, the profile and the position stay on this device.
// The app only downloads files. It never sends the position or the profile anywhere.
// The app computes no deadlines. It subtracts the current time from the deadline in the plan.

(function () {
  "use strict";

  // Offline package. Later this becomes the API route /dams/{dam_id}/plan.json.
  const PLAN_URL = "../synthetic/plan.json";
  const FAR_AWAY_M = 15000; // a GNSS fix farther than this from every plan node is "outside the plan"
  const SOON_S = 1800;      // "closes soon" colour on the map, display only
  const DEMO_T0_S = 3120;   // SYNTHETIC plan only: the demo clock starts 52 min after the breach

  BC.initTheme();
  const params = new URLSearchParams(location.search);
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } },
  };

  const ICON = {
    arrow: '<svg width="40" height="40" viewBox="0 0 40 40" fill="none" stroke="currentColor" stroke-width="4" stroke-linecap="square" aria-hidden="true"><path d="M5 20h28"/><path d="M22 9l11 11-11 11"/></svg>',
    clock: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="13.5" r="7.5"/><path d="M12 9.5v4.5"/><path d="M9.5 2.8h5"/></svg>',
    stairs: '<svg width="46" height="46" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M3 20h5v-4h4v-4h4V8h4"/><path d="M15 3.5h4.5V8"/></svg>',
    phone: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true"><path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/></svg>',
  };

  const state = {
    plan: null,
    edges: {},
    homeId: null,
    profile: store.get("bc.profile") === "walk" ? "walk" : "car",
    fix: null,        // [lon, lat] from the device GNSS
    clock: null,      // () => seconds since the breach, or null before an event
    picking: false,   // choosing a home on the map
    steps: false,     // route steps open (before an event)
    map: null,
    markers: [],
    meMarker: null,
    key: "",
    fitKey: "",
  };

  // ---------- network ----------
  function updateNet() {
    $("net-status").hidden = navigator.onLine;
  }
  window.addEventListener("online", updateNet);
  window.addEventListener("offline", updateNet);

  // ---------- service worker ----------
  let saved = false;
  function footText() {
    const p = state.plan;
    if (!p) return;
    const d = p.created_at ? new Date(p.created_at).toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
    $("offline-status").textContent = saved
      ? `Plan v${p.version}${d ? ", " + d : ""}. Saved on this phone`
      : `Plan v${p.version}${d ? ", " + d : ""}`;
  }
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("sw.js").then(() => navigator.serviceWorker.ready).then(() => {
      saved = true;
      footText();
      document.body.dataset.offlineReady = "1";
    }).catch(() => {});
  }

  // ---------- time ----------
  function makeClock(plan) {
    if (params.get("event") === "0" || !plan.event || !plan.event.breach_at) return null;
    const forced = params.get("t");
    if (forced !== null || plan.synthetic) {
      const t0 = forced !== null ? Number(forced) || 0 : DEMO_T0_S;
      const start = performance.now();
      return () => t0 + (performance.now() - start) / 1000;
    }
    const breach = Date.parse(plan.event.breach_at);
    return () => Math.max(0, (Date.now() - breach) / 1000);
  }
  const at = (s) => BC.fmtClock(state.plan, s) || BC.fmtT(s);
  function timerHTML(s) {
    const p = BC.leftParts(s);
    if (p.h > 0) return `<p class="timer long" id="card-left"><b>${p.h}</b><i>h</i><b>${p.m}</b><i>min</i></p>`;
    return `<p class="timer" id="card-left"><b>${p.m}</b><i>min</i></p>`;
  }
  const dur = (s) => BC.fmtDuration(Math.max(0, s));

  // ---------- model for the current moment ----------
  function current() {
    const plan = state.plan;
    const node = plan.nodes.find((n) => n.node_id === state.homeId);
    const c = BC.cardFor(plan, node, state.profile);
    const t = state.clock ? state.clock() : null;
    let kind = c.kind;
    // After the deadline the plan has no road that is guaranteed to stay open.
    if (kind === "leave" && t !== null && t >= c.deadline_s) kind = "no_route";
    const dest = c.route_edges.length ? destNode(c.route_edges) : null;
    return { ...c, kind, t, dest, live: t !== null };
  }
  function destNode(route) {
    const nodes = BC.nodeIndex(state.plan);
    let cur = state.homeId;
    for (const id of route) {
      const e = state.edges[id];
      if (!e) return null;
      cur = e.u === cur ? e.v : e.u;
    }
    return nodes[cur] || null;
  }

  // ---------- card ----------
  function signHTML(c, over) {
    const names = BC.routeSummary(c.route_edges, state.edges, ", ");
    const tot = BC.routeTotals(c.route_edges, state.edges, c.profile);
    const how = c.profile === "walk" ? "on foot" : "by car";
    const sum = tot && c.live
      ? `<p>${(tot.length_m / 1000).toFixed(1)} km ${how}, about ${Math.max(1, Math.ceil(tot.travel_s / 60))} min</p>` : "";
    return `<div class="sign">${ICON.arrow}<div>${over ? `<div class="over">${esc(over)}</div>` : ""}` +
      `<h2 id="card-dest">${esc(c.dest ? c.dest.name : "High ground")}</h2>` +
      `<p id="card-via">${esc(names)}</p>${sum}</div></div>`;
  }

  function leaveLive(c) {
    const left = c.deadline_s - c.t;
    const range = c.range_s && c.range_s[1] > c.range_s[0]
      ? `<p class="range" id="card-range">${state.plan.scenario_count ? `Earliest of ${state.plan.scenario_count} scenarios` : "Earliest scenario"}. Latest ${esc(at(c.range_s[1]))}.</p>` : "";
    let warn = "";
    if (c.first_edge && c.first_close_s > c.t) {
      warn = `<div class="warn" id="card-first">${ICON.clock}<div><b>${esc(c.first_edge.name)} closes at ${esc(at(c.first_close_s))}</b>, ` +
        `in ${esc(dur(c.first_close_s - c.t))}. Cross it first.</div></div>`;
    }
    return `<p class="label">Time left to leave${c.profile === "walk" ? " on foot" : ""}</p>` + timerHTML(left) +
      `<p class="by" id="card-headline">Leave by ${esc(at(c.deadline_s))}</p>` + range + signHTML(c) + warn;
  }

  function leaveCalm(c) {
    const more = c.range_s && c.range_s[1] > c.range_s[0] ? ` Up to ${esc(dur(c.range_s[1]))} in slower scenarios.` : "";
    let note = "";
    if (c.first_edge) {
      const later = c.flood_s !== null && c.flood_s > c.first_close_s
        ? " Your street floods later, but by then the road out is gone." : "";
      note = `<div class="note" id="card-first">${ICON.clock}<div><b>${esc(c.first_edge.name)} closes first</b>, ` +
        `${esc(dur(c.first_close_s))} after the breach.${later}</div></div>`;
    }
    return `<p class="calm-lead">If the dam fails, you will have</p>` + timerHTML(c.deadline_s) +
      `<p class="calm-after" id="card-headline">to leave home${c.profile === "walk" ? " on foot" : ""}, counted from the breach.${more}</p>` +
      signHTML(c, "Your way out") + note;
  }

  function safeCard() {
    return `<h1 class="head" id="card-headline">Stay here.</h1>` +
      `<p class="say">Water does not reach this place in any scenario.</p>` +
      `<ol class="todo"><li>Keep the roads free. People from the valley are driving up here.</li>` +
      `<li>Do not go down to the river to look or to help.</li>` +
      `<li>Follow official alerts on your phone and radio.</li></ol>`;
  }

  function goUpCard(c) {
    let water = "";
    if (c.flood_s !== null && c.flood_s !== undefined) {
      if (!c.live) water = `<span>Water can reach you</span><span><b>${esc(dur(c.flood_s))}</b> <em>after the breach</em></span>`;
      else if (c.flood_s > c.t) water = `<span>Water can reach you in</span><span><b id="card-water">${esc(dur(c.flood_s - c.t))}</b> <em>at ${esc(at(c.flood_s))}</em></span>`;
      else water = `<span>Water may already be at your street</span><span><em>since ${esc(at(c.flood_s))}</em></span>`;
    }
    return `<div class="headrow"><div class="pict">${ICON.stairs}</div><h1 class="head" id="card-headline">Go up.</h1></div>` +
      `<p class="say">Go to the upper floors and wait for rescue.</p>` +
      (water ? `<div class="kv">${water}</div>` : "") +
      `<ol class="todo"><li>Take your phone, water and warm clothes.</li>` +
      `<li>Do not try to drive or walk through water.</li>` +
      `<li>If you are trapped, call 112.</li></ol>`;
  }

  function seg() {
    const on = (p) => (state.profile === p ? " on" : "");
    return `<button type="button" id="btn-car" class="btn${on("car")}" aria-pressed="${state.profile === "car"}">By car</button>` +
      `<button type="button" id="btn-walk" class="btn${on("walk")}" aria-pressed="${state.profile === "walk"}">On foot</button>`;
  }

  function render(force) {
    if (!state.plan) return;
    const c = current();
    const minute = c.t === null ? "" : Math.floor(c.t / 60);
    const key = [c.kind, c.live, minute, state.homeId, state.profile, state.picking, state.steps].join("|");
    if (!force && key === state.key) return;
    state.key = key;

    document.body.dataset.kind = c.kind;
    document.body.dataset.state = c.live ? "live" : "calm";
    $("alert-status").hidden = c.live;
    $("btn-home-live").hidden = !c.live;

    const band = $("band");
    const bandText = c.kind === "safe" ? "You are in a safe zone"
      : c.kind === "no_route" ? (c.live ? "No safe road left" : "No safe road from here")
      : c.live ? "Dam failure. Leave now." : "";
    band.hidden = !bandText;
    band.dataset.tone = c.kind === "safe" ? "safe" : "act";
    $("band-text").textContent = bandText;
    $("band-clock").textContent = c.live ? at(c.t) : "";

    $("card").innerHTML = c.kind === "safe" ? safeCard()
      : c.kind === "no_route" ? goUpCard(c)
      : c.live ? leaveLive(c) : leaveCalm(c);

    let actions = "";
    if (c.kind === "no_route") {
      actions = `<a class="btn primary" href="tel:112" id="btn-112">${ICON.phone}Call 112</a>` +
        `<button type="button" class="btn" id="btn-map">${document.body.dataset.showMap ? "Hide map" : "Show map"}</button>`;
    } else if (c.kind === "leave" && c.live) {
      actions = seg();
    } else if (c.kind === "leave") {
      actions = `<button type="button" class="btn primary" id="btn-steps" aria-expanded="${state.steps}">${state.steps ? "Hide the steps" : "Walk the route"}</button>`;
    }
    if (!c.live) actions += `<button type="button" class="btn${state.picking ? " on" : ""}" id="btn-home" aria-pressed="${state.picking}">${state.picking ? "Cancel" : "Change home"}</button>`;
    $("actions").innerHTML = actions;

    const steps = $("steps");
    steps.hidden = !(state.steps && c.kind === "leave" && !c.live);
    if (!steps.hidden) {
      const rows = [];
      for (const id of c.route_edges) {
        const e = state.edges[id];
        const last = rows[rows.length - 1];
        const first = c.first_edge && c.first_edge.edge_id === id;
        if (last && last.name === e.name) { last.len += e.length_m || 0; last.first = last.first || first; }
        else rows.push({ name: e.name, len: e.length_m || 0, first });
      }
      steps.innerHTML = `<h3>From ${esc(c.node.name)} to ${esc(c.dest ? c.dest.name : "high ground")}</h3><ol>` +
        rows.map((r) => `<li class="${r.first ? "first" : ""}"><b>${esc(r.name)}</b><span>${r.len ? (r.len / 1000).toFixed(1) + " km" : ""}</span></li>`).join("") +
        `</ol><div class="seg">${seg()}</div>`;
    }

    $("map-hint").hidden = !state.picking;
    updateMap(c);
  }

  // ---------- map ----------
  function roadStatus(e, t) {
    if (t === null || e.t_close_s === null || e.t_close_s === undefined) return "open";
    return e.t_close_s <= t ? "closed" : e.t_close_s <= t + SOON_S ? "soon" : "open";
  }
  function roadsGeoJSON(t) {
    return {
      type: "FeatureCollection",
      features: state.plan.edges.map((e) => ({ type: "Feature", properties: { edge_id: e.edge_id, status: roadStatus(e, t) },
        geometry: { type: "LineString", coordinates: e.geometry } })),
    };
  }
  function paintMap() {
    const map = state.map;
    if (!map || !map.getLayer("roads")) return;
    const v = BC.cssVar;
    map.setPaintProperty("bg", "background-color", v("--map-land"));
    map.setPaintProperty("flood", "fill-color", v("--water-all"));
    if (map.getLayer("river")) map.setPaintProperty("river", "line-color", v("--river"));
    map.setPaintProperty("roads", "line-color", ["match", ["get", "status"], "soon", v("--soon-ink"), v("--road")]);
    map.setPaintProperty("roads-closed", "line-color", v("--act-ink"));
    map.setPaintProperty("route-casing", "line-color", v("--route-casing"));
    map.setPaintProperty("route", "line-color", v("--way-ink"));
  }

  function initMap() {
    const plan = state.plan;
    const map = new maplibregl.Map({
      container: "map",
      style: BC.blankStyle(BC.cssVar("--map-land")),
      bounds: BC.bounds(plan),
      fitBoundsOptions: { padding: 30 },
      attributionControl: false,
    });
    state.map = map;
    map.on("load", () => {
      const flood = { type: "FeatureCollection", features: plan.zones.features.filter((f) => f.properties.zone_id !== "C") };
      map.addSource("flood", { type: "geojson", data: flood });
      map.addLayer({ id: "flood", type: "fill", source: "flood", paint: { "fill-color": "#9fc0dd" } });
      if (plan.river) {
        map.addSource("river", { type: "geojson", data: plan.river });
        map.addLayer({ id: "river", type: "line", source: "river", paint: { "line-color": "#4f7cac", "line-width": 5 } });
      }
      map.addSource("roads", { type: "geojson", data: roadsGeoJSON(null) });
      map.addLayer({ id: "roads", type: "line", source: "roads", filter: ["!=", ["get", "status"], "closed"],
        paint: { "line-color": "#8f9193", "line-width": 3 } });
      map.addLayer({ id: "roads-closed", type: "line", source: "roads", filter: ["==", ["get", "status"], "closed"],
        paint: { "line-color": "#c8102e", "line-width": 3, "line-dasharray": [2, 1.5] } });
      map.addSource("route", { type: "geojson", data: BC.routeGeoJSON(plan, []) });
      map.addLayer({ id: "route-casing", type: "line", source: "route",
        paint: { "line-color": "#ffffff", "line-width": 10 }, layout: { "line-cap": "square", "line-join": "miter" } });
      map.addLayer({ id: "route", type: "line", source: "route",
        paint: { "line-color": "#00704a", "line-width": 6 }, layout: { "line-cap": "square", "line-join": "miter" } });
      paintMap();
      document.body.dataset.mapReady = "1";
      render(true);
    });
    map.on("click", (ev) => {
      if (!state.picking) return;
      const near = BC.nearestNode(plan, [ev.lngLat.lng, ev.lngLat.lat]);
      state.picking = false;
      setHome(near.node.node_id);
    });
    BC.onThemeChange(paintMap);
  }

  function addMarker(lonlat, el, anchor, offset) {
    const m = new maplibregl.Marker({ element: el, anchor: anchor || "center", offset: offset || [0, 0] })
      .setLngLat(lonlat).addTo(state.map);
    state.markers.push(m);
    return m;
  }
  function el(cls, text) {
    const d = document.createElement("div");
    d.className = cls;
    if (text) d.textContent = text;
    return d;
  }

  function updateMap(c) {
    const map = state.map;
    if (!map || !map.getSource("route")) return;
    const plan = state.plan;
    const showRoute = c.kind === "leave" && !state.picking;
    map.getSource("roads").setData(roadsGeoJSON(c.t));
    map.getSource("route").setData(BC.routeGeoJSON(plan, showRoute ? c.route_edges : []));

    for (const m of state.markers) m.remove();
    state.markers = [];
    const home = c.node.lonlat;
    addMarker(home, el("mk sq home-dot"));
    addMarker(home, el("maplbl strong", c.live ? "You" : "Home"), "top", [0, 12]);
    if (showRoute && c.dest) {
      addMarker(c.dest.lonlat, el("mk dest"));
      addMarker(c.dest.lonlat, el("maplbl", c.dest.name), "top-right", [10, 12]);
    }
    if (showRoute && c.first_edge) {
      const txt = c.live ? `${c.first_edge.name} ${at(c.first_close_s)}` : c.first_edge.name;
      addMarker(BC.edgeMid(c.first_edge), el("maplbl strong", txt), "bottom", [0, -8]);
    }
    if (showRoute && c.live) {
      // one more label: the bridge off the route that closes next
      const onRoute = new Set(c.route_edges);
      const next = plan.edges.filter((e) => e.bridge && !onRoute.has(e.edge_id) && roadStatus(e, c.t) === "soon")
        .sort((a, b) => a.t_close_s - b.t_close_s)[0];
      if (next) addMarker(BC.edgeMid(next), el("maplbl", `${next.name}, closes ${at(next.t_close_s)}`), "bottom", [0, -6]);
    }
    if (c.kind === "safe") {
      const a = plan.zones.features.find((f) => f.properties.zone_id === "A");
      if (a) {
        const ring = a.geometry.coordinates[0];
        const cx = ring.reduce((s, p) => s + p[0], 0) / ring.length;
        addMarker([cx, home[1]], el("maplbl water", "flood area"), "bottom", [0, -4]);
      }
    }

    const fitKey = [state.homeId, state.profile, c.kind, state.picking, document.body.dataset.showMap || ""].join("|");
    if (fitKey !== state.fitKey) {
      state.fitKey = fitKey;
      map.resize();
      let b = BC.bounds(plan);
      if (showRoute && c.route_edges.length) {
        const pts = [home];
        for (const id of c.route_edges) pts.push(...state.edges[id].geometry);
        b = [[Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1]))],
          [Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))]];
      }
      map.fitBounds(b, { padding: { top: 44, bottom: 44, left: 44, right: 44 }, animate: false });
    }
    updatePosition();
  }

  // ---------- position (device GNSS, never sent) ----------
  function updatePosition() {
    const plan = state.plan;
    const map = state.map;
    if (!plan || !map) return;
    let pos = null;
    let simulated = false;
    if (state.fix) {
      const near = BC.nearestNode(plan, state.fix);
      if (near.distance_m <= FAR_AWAY_M) pos = state.fix;
    }
    if (!pos) {
      // Real fix is missing or outside the plan area (true for the synthetic valley):
      // the position is assumed at home and labelled as simulated.
      pos = plan.nodes.find((n) => n.node_id === state.homeId).lonlat;
      simulated = true;
    }
    if (!state.meMarker) {
      state.meMarker = new maplibregl.Marker({ element: el("me-dot") }).setLngLat(pos).addTo(map);
    } else {
      state.meMarker.setLngLat(pos);
    }
    state.meMarker.getElement().classList.toggle("sim", simulated);
    const st = $("pos-status");
    if (simulated) {
      st.textContent = state.fix
        ? "SIMULATED position at home: your GNSS fix is outside this plan"
        : "SIMULATED position at home: no GNSS fix yet";
    } else {
      st.textContent = "Your position from GNSS (Galileo), works offline";
    }
    st.dataset.mode = simulated ? "simulated" : "gnss";
  }

  function startGnss() {
    if (!("geolocation" in navigator)) return;
    navigator.geolocation.watchPosition(
      (p) => { state.fix = [p.coords.longitude, p.coords.latitude]; updatePosition(); },
      () => { updatePosition(); },
      { enableHighAccuracy: true, maximumAge: 10000, timeout: 30000 },
    );
  }

  // ---------- controls ----------
  function setProfile(p) {
    state.profile = p;
    store.set("bc.profile", p);
    render();
  }
  function setHome(id) {
    state.homeId = id;
    store.set("bc.home", id);
    render();
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.id === "btn-car") setProfile("car");
    else if (b.id === "btn-walk") setProfile("walk");
    else if (b.id === "btn-steps") { state.steps = !state.steps; render(); }
    else if (b.id === "btn-home" || b.id === "btn-home-live") {
      state.picking = !state.picking;
      if (state.picking) document.body.dataset.showMap = "1";
      render();
      $("mapwrap").scrollIntoView({ block: "nearest" });
    } else if (b.id === "btn-map") {
      if (document.body.dataset.showMap) delete document.body.dataset.showMap;
      else document.body.dataset.showMap = "1";
      render(true);
    }
  });

  // ---------- start ----------
  function start(plan) {
    state.plan = plan;
    state.edges = BC.edgeIndex(plan);
    state.clock = makeClock(plan);
    $("dam-name").textContent = plan.dam.name;
    $("badge-synthetic").hidden = !plan.synthetic;
    $("badge-hindcast").hidden = !plan.hindcast;
    footText();
    const savedHome = store.get("bc.home");
    state.homeId = plan.nodes.some((n) => n.node_id === savedHome) ? savedHome : plan.featured_node || plan.nodes[0].node_id;
    render(true);
    initMap();
    startGnss();
    setInterval(render, 1000);
    document.body.dataset.ready = "1";
  }

  updateNet();
  fetch(PLAN_URL)
    .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
    .then(start)
    .catch(() => {
      $("card").innerHTML = '<h1 class="head">No plan on this phone yet</h1><p class="say">Open the app once with a network to download your plan.</p>';
      $("mapwrap").hidden = true;
    });
})();
