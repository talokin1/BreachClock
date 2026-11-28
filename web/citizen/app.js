// BreachClock resident app (web/citizen). Offline PWA.
// Privacy (INV-3, AC-11.4): the home, the profile and the position stay on this device.
// The app only downloads files. It never sends the position or the profile anywhere.
// The deadline comes from the plan. The app subtracts the current time from it and searches
// the road graph of the plan for the route that is still open right now.

(function () {
  "use strict";

  // Offline package. Later this becomes the API route /dams/{dam_id}/plan.json.
  const DATA = "../data/kakhovka";
  const HOME = { lat: 46.62956, lon: 32.71511 }; // example house of the routing module, Oleshky
  const REPLAY_T0_S = 34500;  // a hindcast has no "now": the replay clock starts 9 h 35 min after the breach
  const FAR_AWAY_M = 3000;    // a GNSS fix farther than this from every road of the plan is outside it
  const RECENT_MS = 7 * 86400e3;

  BC.initTheme();
  const params = new URLSearchParams(location.search);
  const CASES = window.BC_CASES || [];
  const CASE = CASES.find((c) => c.id === params.get("case")) || null;
  const $ = (id) => document.getElementById(id);
  const esc = BC.esc;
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
    plans: {},        // profile -> Plan
    plan: null,
    profile: store.get("bc.profile") === "walk" ? "walk" : "car",
    home: null,       // {lat, lon}
    node: -1,
    fix: null,        // [lon, lat] from the device GNSS
    clock: null,      // () => seconds since the breach, or null before an event
    picking: false,
    steps: false,
    loading: false,
    map: null,
    layers: null,
    markers: [],
    meMarker: null,
    key: "",
    fitKey: "",
  };

  // ---------- network ----------
  function updateNet() { $("net-status").hidden = navigator.onLine; }
  window.addEventListener("online", updateNet);
  window.addEventListener("offline", updateNet);

  // ---------- service worker ----------
  let saved = false;
  function footText() {
    $("offline-status").textContent = saved ? "Plan saved on this phone" : "Saving the plan on this phone…";
  }
  if ("serviceWorker" in navigator) {
    // A new release takes over a page that an older worker served: load it again, once.
    const hadWorker = Boolean(navigator.serviceWorker.controller);
    let reloaded = false;
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (!hadWorker || reloaded) return;
      reloaded = true;
      location.reload();
    });
    navigator.serviceWorker.register("sw.js", { updateViaCache: "none" }).then(() => navigator.serviceWorker.ready).then(() => {
      saved = true;
      footText();
      document.body.dataset.offlineReady = "1";
    }).catch(() => { $("offline-status").textContent = "Offline copy not available in this browser"; });
  }

  // ---------- time ----------
  function makeClock(plan) {
    if (params.get("event") === "0" || !plan.breach) return null;
    const forced = params.get("t");
    const recent = Math.abs(Date.now() - plan.breach.getTime()) < RECENT_MS;
    if (forced === null && recent) return () => Math.max(0, (Date.now() - plan.breach.getTime()) / 1000);
    const t0 = forced !== null ? Number(forced) || 0 : CASE ? CASE.t : REPLAY_T0_S;
    const start = performance.now();
    return () => t0 + (performance.now() - start) / 1000;
  }
  function timerHTML(s) {
    const p = BC.leftParts(s);
    if (p.h > 0) return `<p class="timer long" id="card-left"><b>${p.h}</b><i>h</i><b>${p.m}</b><i>min</i></p>`;
    return `<p class="timer" id="card-left"><b>${p.m}</b><i>min</i></p>`;
  }
  const dur = BC.fmtDuration;

  // ---------- model for the current moment ----------
  function current() {
    const plan = state.plan;
    const t = state.clock ? state.clock() : null;
    const a = plan.answer(state.node, t === null ? 0 : t);
    return { ...a, t, live: t !== null, at: (s) => plan.at(s, t === null ? 0 : t) };
  }

  // ---------- card ----------
  function signHTML(c, over, dark) {
    const how = state.profile === "walk" ? "on foot" : "by car";
    const names = c.names.slice(0, 3).join(", ") + (c.names.length > 3 ? " and on" : "");
    const title = c.destination || (c.target.where === "refuge" ? "High ground" : c.target.where === "dry" ? "Dry ground" : "Safe ground");
    const sum = `<p>${(c.lengthM / 1000).toFixed(1)} km ${how}, about ${Math.max(1, Math.ceil(c.travelS / 60))} min</p>`;
    return `<div class="sign${dark ? " dark" : ""}">${ICON.arrow}<div>${over ? `<div class="over">${esc(over)}</div>` : ""}` +
      `<h2 id="card-dest">${esc(title)}</h2>` +
      (names ? `<p id="card-via">${esc(names)}</p>` : "") + sum + `</div></div>`;
  }
  function rangeHTML(c) {
    const count = (state.plan.meta.scenarios || []).length;
    const lead = count ? `Earliest of ${count} scenarios` : "Earliest scenario";
    if (c.rangeHigh === null || c.rangeHigh === undefined) return `<p class="range" id="card-range">${lead}.</p>`;
    if (c.rangeHigh <= c.deadline) return "";
    return `<p class="range" id="card-range">${lead}. Latest ${esc(c.live ? c.at(c.rangeHigh) : dur(c.rangeHigh))}.</p>`;
  }

  function leaveLive(c) {
    let warn = "";
    if (c.bottleneck && c.bottleneck.t > c.t) {
      warn = `<div class="warn" id="card-first">${ICON.clock}<div><b>${esc(c.bottleneck.name || "A road on your way")} closes at ${esc(c.at(c.bottleneck.t))}</b>, ` +
        `in ${esc(dur(c.bottleneck.t - c.t))}. Pass it first.</div></div>`;
    }
    if (c.kind === "last") {
      return `<p class="label">Past the planned deadline</p><p class="timer now" id="card-left"><b>Now</b></p>` +
        `<p class="by" id="card-headline">Leave now, it is the last chance</p>` + signHTML(c) + warn;
    }
    return `<p class="label">Time left to leave${state.profile === "walk" ? " on foot" : ""}</p>` + timerHTML(c.deadline - c.t) +
      `<p class="by" id="card-headline">Leave by ${esc(c.at(c.deadline))}</p>` + rangeHTML(c) + signHTML(c) + warn;
  }

  function leaveCalm(c) {
    const more = c.rangeHigh !== null && c.rangeHigh > c.deadline ? ` Up to ${esc(dur(c.rangeHigh))} in slower scenarios.` : "";
    let note = "";
    if (c.bottleneck) {
      const flood = state.plan.arrivalS(c.lonlat[1], c.lonlat[0]);
      const later = flood !== null && flood > c.bottleneck.t ? " Your street floods later, but by then the road out is gone." : "";
      note = `<div class="note" id="card-first">${ICON.clock}<div><b>${esc(c.bottleneck.name || "A road on your way")} closes first</b>, ` +
        `${esc(dur(c.bottleneck.t))} after the breach.${later}</div></div>`;
    }
    return `<p class="calm-lead">If the dam fails, you will have</p>` + timerHTML(c.deadline) +
      `<p class="calm-after" id="card-headline">to leave home${state.profile === "walk" ? " on foot" : ""}, counted from the breach.${more}</p>` +
      signHTML(c, "Your way out") + note;
  }

  function safeCard(c) {
    const dry = c.kind === "dry";
    return `<h1 class="head" id="card-headline">${dry ? "Stay ready." : "Stay here."}</h1>` +
      `<p class="say">${dry ? "Water does not reach your street in any scenario, but the flood is close."
        : "Water does not reach this place in any scenario."}</p>` +
      `<ol class="todo"><li>Keep the roads free. People from the flooded streets are driving up here.</li>` +
      `<li>Do not go down to the river to look or to help.</li>` +
      `<li>Follow official alerts on your phone and radio.</li></ol>`;
  }

  function waterRow(c) {
    const flood = state.plan.arrivalS(c.lonlat[1], c.lonlat[0]);
    if (flood === null) return "";
    if (!c.live) return `<div class="kv"><span>Water can reach you</span><span><b>${esc(dur(flood))}</b> <em>after the breach</em></span></div>`;
    if (flood > c.t) return `<div class="kv"><span>Water can reach you in</span><span><b id="card-water">${esc(dur(flood - c.t))}</b> <em>at ${esc(c.at(flood))}</em></span></div>`;
    return `<div class="kv"><span>Water may already be at your street</span><span><em>since ${esc(c.at(flood))}</em></span></div>`;
  }
  const TODO = `<ol class="todo"><li>Take your phone, water and warm clothes.</li>` +
    `<li>Do not try to drive or walk through water.</li><li>If you are trapped, call 112.</li></ol>`;

  function refugeCard(c) {
    return `<h1 class="head small" id="card-headline">Go to high ground.</h1>` +
      `<p class="say">Every road out of the flood is closed. This is the driest ground the roads still reach.</p>` +
      signHTML(c, null, true) + waterRow(c) + TODO;
  }
  function goUpCard(c) {
    const stay = c.kind === "stay";
    return `<div class="headrow"><div class="pict">${ICON.stairs}</div><h1 class="head" id="card-headline">${stay ? "Stay here." : "Go up."}</h1></div>` +
      `<p class="say">${stay ? "This is the highest ground the roads still reach. Wait for rescue."
        : "Go to the upper floors and wait for rescue."}</p>` + waterRow(c) + TODO;
  }

  function seg() {
    const on = (p) => (state.profile === p ? " on" : "");
    return `<button type="button" id="btn-car" class="btn${on("car")}" aria-pressed="${state.profile === "car"}">By car</button>` +
      `<button type="button" id="btn-walk" class="btn${on("walk")}" aria-pressed="${state.profile === "walk"}">On foot</button>`;
  }

  function render(force) {
    if (!state.plan || state.loading) return;
    const c = current();
    const minute = c.t === null ? "" : Math.floor(c.t / 60);
    const key = [c.kind, c.live, minute, state.node, state.profile, state.picking, state.steps].join("|");
    if (!force && key === state.key) return;
    state.key = key;

    const routed = c.kind === "leave" || c.kind === "last";
    const stuck = c.kind === "nowhere" || c.kind === "stay";
    document.body.dataset.kind = c.kind;
    document.body.dataset.state = c.live ? "live" : "calm";
    $("alert-status").hidden = c.live;
    $("btn-home-live").hidden = !c.live;

    const band = $("band");
    const bandText = c.kind === "safe" ? "You are in a safe zone"
      : c.kind === "dry" ? "Water does not reach your street"
      : stuck || c.kind === "refuge" ? (c.live ? "No safe road left" : "No safe road from here")
      : c.live ? "Dam failure. Leave now." : "";
    band.hidden = !bandText;
    band.dataset.tone = c.kind === "safe" ? "safe" : c.kind === "dry" ? "soon" : "act";
    $("band-text").textContent = bandText;
    $("band-clock").textContent = c.live ? state.plan.clock(c.t) : "";

    $("card").innerHTML = c.kind === "safe" || c.kind === "dry" ? safeCard(c)
      : c.kind === "refuge" ? refugeCard(c)
      : stuck ? goUpCard(c)
      : c.live ? leaveLive(c) : leaveCalm(c);

    let actions = "";
    if (stuck || c.kind === "refuge") {
      actions = `<a class="btn primary" href="tel:112" id="btn-112">${ICON.phone}Call 112</a>` +
        (stuck ? `<button type="button" class="btn" id="btn-map">${document.body.dataset.showMap ? "Hide map" : "Show map"}</button>` : "");
    } else if (routed && c.live) {
      actions = seg();
    } else if (routed) {
      actions = `<button type="button" class="btn primary" id="btn-steps" aria-expanded="${state.steps}">${state.steps ? "Hide the steps" : "Walk the route"}</button>`;
    }
    if (!c.live) actions += `<button type="button" class="btn${state.picking ? " on" : ""}" id="btn-home" aria-pressed="${state.picking}">${state.picking ? "Cancel" : "Change home"}</button>`;
    $("actions").innerHTML = actions;

    const steps = $("steps");
    steps.hidden = !(state.steps && routed && !c.live);
    if (!steps.hidden) {
      steps.innerHTML = `<h3>From ${esc(c.street || "home")} to ${esc(c.destination || "safe ground")}</h3><ol>` +
        c.names.map((name) => `<li class="${c.bottleneck && c.bottleneck.name === name ? "first" : ""}"><b>${esc(name)}</b></li>`).join("") +
        `</ol><div class="seg">${seg()}</div>`;
    }

    $("map-hint").hidden = !state.picking;
    updateMap(c);
  }

  // ---------- map ----------
  function initMap() {
    const plan = state.plan;
    const map = new maplibregl.Map({
      container: "map",
      style: BC.blankStyle(BC.cssVar("--map-land")),
      bounds: plan.bounds(),
      maxBounds: [[31.9, 46.2], [34.0, 47.1]],
      attributionControl: false,
      dragRotate: false,
      pitchWithRotate: false,
    });
    state.map = map;
    map.touchZoomRotate.disableRotation();
    map.on("load", () => {
      state.layers = BC.addPlanLayers(map, plan);
      document.body.dataset.mapReady = "1";
      render(true);
    });
    map.on("click", (ev) => {
      if (!state.picking) return;
      state.picking = false;
      setHome({ lat: ev.lngLat.lat, lon: ev.lngLat.lng });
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

  function updateMap(c) {
    const map = state.map;
    if (!map || !state.layers) return;
    const plan = state.plan;
    const showRoute = c.coords.length > 1 && !state.picking;
    state.layers.setTime(c.t);
    state.layers.setRoute(showRoute ? c.coords : [], c.target && c.target.out);

    for (const m of state.markers) m.remove();
    state.markers = [];
    addMarker(c.lonlat, el("mk sq home-dot"));
    addMarker(c.lonlat, el("maplbl strong", c.live ? "You" : "Home"), "top", [0, 12]);
    if (showRoute) {
      const end = c.coords[c.coords.length - 1];
      addMarker(end, el("mk dest" + (c.target.out ? "" : " refuge")));
      addMarker(end, el("maplbl", c.destination || (c.target.out ? "Safe ground" : "High ground")), "top", [0, 12]);
      if (c.bottleneck && (!c.live || c.bottleneck.t > c.t)) {
        const e = plan.e, n = plan.n, ed = c.bottleneck.edge;
        const mid = [(n.lon[e.u[ed]] + n.lon[e.v[ed]]) / 2, (n.lat[e.u[ed]] + n.lat[e.v[ed]]) / 2];
        const name = c.bottleneck.name || "Closes first";
        addMarker(mid, el("maplbl strong", c.live ? `${name} ${c.at(c.bottleneck.t)}` : name), "bottom", [0, -8]);
      }
    }

    const fitKey = [state.node, state.profile, c.kind, state.picking, document.body.dataset.showMap || ""].join("|");
    if (fitKey !== state.fitKey) {
      state.fitKey = fitKey;
      map.resize();
      if (state.picking) {
        map.easeTo({ center: c.lonlat, zoom: 12.5, duration: 0 });
      } else if (showRoute) {
        const xs = c.coords.map((p) => p[0]), ys = c.coords.map((p) => p[1]);
        map.fitBounds([[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]],
          { padding: { top: 44, bottom: 44, left: 44, right: 44 }, maxZoom: 15.5, animate: false });
      } else {
        map.easeTo({ center: c.lonlat, zoom: 13.5, duration: 0 });
      }
    }
    updatePosition();
  }

  // ---------- position (device GNSS, never sent) ----------
  function updatePosition() {
    const plan = state.plan;
    const map = state.map;
    if (!plan || !map || state.node < 0) return;
    let pos = null;
    if (state.fix) {
      const near = plan.nearest(state.fix[1], state.fix[0], 1);
      if (near.metres <= FAR_AWAY_M) pos = state.fix;
    }
    const atHome = !pos;
    if (atHome) pos = [plan.n.lon[state.node], plan.n.lat[state.node]];
    if (!state.meMarker) state.meMarker = new maplibregl.Marker({ element: el("me-dot") }).setLngLat(pos).addTo(map);
    else state.meMarker.setLngLat(pos);
    state.meMarker.getElement().classList.toggle("sim", atHome);
    const st = $("pos-status");
    st.textContent = atHome
      ? (state.fix ? "Position shown at home: your GNSS fix is outside this plan" : "Position shown at home: no GNSS fix yet")
      : "Your position from GNSS (Galileo), works offline";
    st.dataset.mode = atHome ? "home" : "gnss";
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
  async function usePlan(profile) {
    if (!state.plans[profile]) {
      state.loading = true;
      $("actions").innerHTML = `<p class="muted loading" id="plan-loading">Loading the ${profile === "walk" ? "walking" : "driving"} plan…</p>`;
      try {
        state.plans[profile] = await BC.loadPlan(`${DATA}/${profile}`, `${DATA}/car`);
      } finally { state.loading = false; }
    }
    state.plan = state.plans[profile];
    state.profile = profile;
    state.node = state.plan.nearest(state.home.lat, state.home.lon).index;
    if (state.layers) state.layers.setNetwork();
  }
  async function setProfile(p) {
    if (p === state.profile) return;
    try {
      await usePlan(p);
      store.set("bc.profile", p);
    } catch (e) {
      state.key = "";
    }
    render(true);
  }
  function setHome(pos) {
    state.home = pos;
    store.set("bc.home", `${pos.lat.toFixed(5)},${pos.lon.toFixed(5)}`);
    // the address no longer names the place on screen
    const q = new URLSearchParams(location.search);
    if (q.has("case") || q.has("lat")) {
      const t = state.clock ? Math.round(state.clock()) : null;
      q.delete("case"); q.delete("lat"); q.delete("lon");
      if (t !== null) q.set("t", String(t));
      history.replaceState(null, "", `${location.pathname}?${q}`);
    }
    state.node = state.plan.nearest(pos.lat, pos.lon).index;
    render(true);
  }

  // ---------- places for the demo ----------
  function go(changes) {
    const q = new URLSearchParams(location.search);
    for (const [k, v] of Object.entries(changes)) { if (v === null) q.delete(k); else q.set(k, String(v)); }
    location.search = q.toString();
  }
  function openPlaces() {
    const plan = state.plan;
    const now = state.clock ? Math.round(state.clock() / 300) * 300 : REPLAY_T0_S;
    const range = $("time-range");
    range.max = String(Math.min(plan.span, 60 * 3600));
    range.value = String(Math.min(now, Number(range.max)));
    const label = () => { $("time-label").textContent = `${BC.fmtT(Number(range.value))}, ${plan.dayClock(Number(range.value))}`; };
    range.oninput = label;
    label();
    $("case-list").innerHTML = CASES.map((c) => `<button type="button" class="case${CASE && CASE.id === c.id ? " on" : ""}" data-case="${esc(c.id)}">` +
      `<b>${esc(c.title)}</b><span>${esc(c.place)}, ${esc(plan.dayClock(c.t))}</span></button>`).join("");
    $("places").hidden = false;
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.id === "btn-places") return openPlaces();
    if (b.id === "places-close") { $("places").hidden = true; return; }
    if (b.dataset.case) return go({ case: b.dataset.case, t: null, lat: null, lon: null, event: null });
    if (b.id === "btn-time") return go({ t: $("time-range").value, event: null });
    if (b.id === "btn-pick") {
      $("places").hidden = true;
      state.picking = true;
      document.body.dataset.showMap = "1";
      render();
      $("mapwrap").scrollIntoView({ block: "nearest" });
      return;
    }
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
  async function start() {
    const savedHome = (store.get("bc.home") || "").split(",").map(Number);
    state.home = savedHome.length === 2 && savedHome.every(Number.isFinite) ? { lat: savedHome[0], lon: savedHome[1] } : HOME;
    // a place from the address wins over the saved home and is not saved
    if (CASE) state.home = { lat: CASE.lat, lon: CASE.lon };
    else if (Number.isFinite(Number(params.get("lat"))) && params.get("lon")) {
      state.home = { lat: Number(params.get("lat")), lon: Number(params.get("lon")) };
    }
    const wanted = state.profile;
    state.profile = "";
    await usePlan(wanted);
    const plan = state.plan;
    state.clock = makeClock(plan);
    $("dam-name").textContent = "Kakhovka dam";
    $("badge-hindcast").hidden = false;
    footText();
    render(true);
    initMap();
    startGnss();
    setInterval(render, 1000);
    document.body.dataset.ready = "1";
  }

  updateNet();
  // The plan did not load. With a network that means stale saved files, so drop them and
  // load again, once. Without a network there is nothing to show yet.
  async function recover() {
    let again = false;
    try { again = navigator.onLine && !sessionStorage.getItem("bc.recovered"); } catch (e) { /* private mode */ }
    if (again) {
      try {
        sessionStorage.setItem("bc.recovered", "1");
        if (window.caches) for (const k of await caches.keys()) await caches.delete(k);
        if (navigator.serviceWorker) for (const r of await navigator.serviceWorker.getRegistrations()) await r.unregister();
      } catch (e) { /* reload anyway */ }
      location.reload();
      return;
    }
    $("dam-name").textContent = "BreachClock";
    $("actions").innerHTML = "";
    $("card").innerHTML = navigator.onLine
      ? '<h1 class="head small">The plan did not load</h1><p class="say">Reload the page. If it keeps happening, clear the site data for this page.</p>'
      : '<h1 class="head small">No plan on this phone yet</h1><p class="say">Open the app once with a network to download your plan.</p>';
    $("mapwrap").hidden = true;
  }
  start().catch(recover);
})();
