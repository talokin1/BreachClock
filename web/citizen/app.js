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
  // The dams a resident can choose. Kakhovka is the full plan (the 2023 hindcast). The others
  // are simplified plans from the EU screening: a flood model run and the roads around it.
  const KAKHOVKA = { name: "Kakhovka", country: "Ukraine", lat: 46.7776, lon: 33.3714 };
  const DAMS = [
    { gid: 3866, name: "Monteynard", country: "France", lat: 44.96017, lon: 5.69088 },
    { gid: 3798, name: "Fantanele", country: "Romania", lat: 46.66717, lon: 23.05883 },
    { gid: 4043, name: "Susqueda", country: "Spain", lat: 41.97951, lon: 2.52544 },
    { gid: 1350, name: "Slapy", country: "Czechia", lat: 49.82429, lon: 14.43021 },
    { gid: 3737, name: "Brombach", country: "Germany", lat: 49.12702, lon: 10.96286 },
    { gid: 4012, name: "Salto", country: "Italy", lat: 42.27766, lon: 13.02708 },
    { gid: 4018, name: "Turano", country: "Italy", lat: 42.23111, lon: 12.94413 },
  ];
  const DAM = DAMS.find((d) => String(d.gid) === params.get("dam")) || null;
  const HOME_KEY = DAM ? `bc.home.${DAM.gid}` : "bc.home"; // one home per dam
  const NEAR_DAM_M = 80000; // a position this close to another dam gets a hint to choose it
  const CASE = DAM ? null : CASES.find((c) => c.id === params.get("case")) || null;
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
    auto: false,          // the place follows the device position
    locMsg: "",
    outside: false,   // the home is farther than FAR_AWAY_M from every road of the plan
    sheetBefore: false,
    steps: false,
    loading: false,
    map: null,
    layers: null,
    markers: [],
    boxes: [],        // screen boxes of the labels on the map, to keep them apart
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
  function clockFrom(t0) {
    const start = performance.now();
    return () => t0 + (performance.now() - start) / 1000;
  }
  function makeClock(plan) {
    if (params.get("event") === "0" || !plan.breach) return null;
    const forced = params.get("t");
    const recent = Math.abs(Date.now() - plan.breach.getTime()) < RECENT_MS;
    if (forced === null && recent) return () => Math.max(0, (Date.now() - plan.breach.getTime()) / 1000);
    return clockFrom(forced !== null ? Number(forced) || 0 : CASE ? CASE.t : REPLAY_T0_S);
  }
  function timerHTML(s) {
    const p = BC.leftParts(s);
    if (p.h > 0 && p.m === 0) return `<p class="timer long" id="card-left"><b>${p.h}</b><i>h</i></p>`;
    if (p.h > 0) return `<p class="timer long" id="card-left"><b>${p.h}</b><i>h</i><b>${p.m}</b><i>min</i></p>`;
    return `<p class="timer" id="card-left"><b>${p.m}</b><i>min</i></p>`;
  }
  const dur = BC.fmtDuration;
  // Clock time of a moment, with the day once the replay is past the day of the breach.
  function stamp(s) {
    const plan = state.plan;
    return plan.day(s) !== plan.day(0) ? plan.dayClock(s) : plan.clock(s);
  }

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
      `<p class="by" id="card-headline">Leave by ${esc(stamp(c.deadline))}</p>` + rangeHTML(c) + signHTML(c) + warn;
  }

  function leaveCalm(c) {
    const more = c.rangeHigh !== null && c.rangeHigh > c.deadline ? ` Up to ${esc(dur(c.rangeHigh))} in slower scenarios.` : "";
    let note = "";
    if (c.bottleneck) {
      const flood = state.plan.arrivalS(c.lonlat[1], c.lonlat[0]);
      const later = flood !== null && flood > c.bottleneck.t ? " Your street floods later, but by then the road out is gone." : "";
      // the route for leaving right after the breach can use a road that is gone before the
      // deadline; the deadline then holds on another road out, so say so
      const gone = c.deadline !== null && c.bottleneck.t < c.deadline
        ? `<p class="aside" id="card-gone">After ${esc(dur(c.bottleneck.t))} this road is gone; the plan then uses another road out until the deadline.</p>` : "";
      note = `<div class="note" id="card-first">${ICON.clock}<div><b>${esc(c.bottleneck.name || "A road on your way")} closes first</b>, ` +
        `${esc(dur(c.bottleneck.t))} after the breach.${later}${gone}</div></div>`;
    }
    return `<p class="calm-lead">If the dam fails, you will have</p>` + timerHTML(c.deadline) +
      `<p class="calm-after" id="card-headline">to leave home${state.profile === "walk" ? " on foot" : ""}, counted from the breach.${more}</p>` +
      signHTML(c, "Your way out") + note;
  }

  function safeCard(c) {
    const dry = c.kind === "dry";
    const run = DAM ? "in the flood model run for this dam" : "in any scenario";
    return `<h1 class="head" id="card-headline">${dry ? "Stay ready." : "Stay here."}</h1>` +
      `<p class="say">${dry ? `Water does not reach your street ${run}, but the flood is close.`
        : `Water does not reach this place ${run}.`}</p>` +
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

  // Distance along the route from the plan, in whole metres below 1 km.
  function distText(m) {
    return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1)} km`;
  }
  // The refuge is reached on whatever is left of the roads: no "by car" next to "do not drive
  // through water", only how far the higher ground is.
  function refugeSign(c) {
    const title = c.destination || "High ground";
    const names = c.names.filter((n) => n !== title);
    const via = names.slice(0, 3).join(", ") + (names.length > 3 ? " and on" : "");
    // the higher ground can be further along the home street itself
    const along = c.destination && c.destination === c.street ? " along your street" : "";
    return `<div class="sign dark">${ICON.arrow}<div>` +
      `<h2 id="card-dest">${esc(title)}</h2>` +
      (via ? `<p id="card-via">${esc(via)}</p>` : "") +
      `<p id="card-dist">${esc(distText(c.lengthM))}${along} to higher ground</p></div></div>`;
  }
  // The higher ground the roads reach is only a few metres away: going up is the advice, and
  // the map shows no route.
  function refugeHere(c) {
    return c.kind === "refuge" && c.lengthM < 50;
  }
  function refugeCard(c) {
    if (refugeHere(c)) {
      return `<div class="headrow"><div class="pict">${ICON.stairs}</div><h1 class="head" id="card-headline">Go up.</h1></div>` +
        `<p class="say">You are on the highest ground the roads reach: stay on the upper floors and wait for rescue.</p>` +
        waterRow(c) + TODO;
    }
    return `<h1 class="head small" id="card-headline">Go to high ground.</h1>` +
      `<p class="say">Every road out of the flood is closed. This is the driest ground the roads still reach.</p>` +
      refugeSign(c) + waterRow(c) + TODO;
  }
  function goUpCard(c) {
    const stay = c.kind === "stay";
    return `<div class="headrow"><div class="pict">${ICON.stairs}</div><h1 class="head" id="card-headline">${stay ? "Stay here." : "Go up."}</h1></div>` +
      `<p class="say">${stay ? "This is the highest ground the roads still reach. Wait for rescue."
        : "Go to the upper floors and wait for rescue."}</p>` + waterRow(c) + TODO;
  }

  function seg() {
    if (DAM) return ""; // the simplified plan of another dam has a driving plan only
    const on = (p) => (state.profile === p ? " on" : "");
    return `<button type="button" id="btn-car" class="btn${on("car")}" aria-pressed="${state.profile === "car"}">By car</button>` +
      `<button type="button" id="btn-walk" class="btn${on("walk")}" aria-pressed="${state.profile === "walk"}">On foot</button>`;
  }

  // A point farther than FAR_AWAY_M from every road of the plan is outside it: no card for it.
  function outsideCard() {
    return `<h1 class="head small" id="card-headline">Outside the plan</h1>` +
      `<p class="say">This place is outside the plan for the ${esc((DAM || KAKHOVKA).name)} dam. Pick a point closer to the river.</p>`;
  }

  function render(force) {
    if (!state.plan || state.loading) return;
    const c = current();
    if (state.outside) c.kind = "outside";
    const minute = c.t === null ? "" : Math.floor(c.t / 60);
    const key = [c.kind, c.live, minute, state.node, state.profile, state.picking, state.steps].join("|");
    if (!force && key === state.key) return;
    state.key = key;

    const routed = c.kind === "leave" || c.kind === "last";
    const stuck = c.kind === "nowhere" || c.kind === "stay";
    document.body.dataset.kind = c.kind;
    document.body.dataset.state = c.live ? "live" : "calm";
    document.body.toggleAttribute("data-picking", state.picking);
    $("alert-status").hidden = c.live;
    $("btn-home-live").hidden = !c.live || state.picking || c.kind === "outside";

    const band = $("band");
    // "Leave now" only when it is close; with more than an hour left the band names the same
    // clock time as the card
    const leaveBy = c.kind === "leave" && c.live && c.deadline - c.t > 3600;
    const bandText = c.kind === "outside" ? ""
      : c.kind === "safe" ? "You are in a safe zone"
      : c.kind === "dry" ? "Water does not reach your street"
      : stuck || c.kind === "refuge" ? (c.live ? "No safe road left" : "No safe road from here")
      // the band clock beside it carries the day, so the deadline names it only when it differs
      : leaveBy ? `Dam failure. Leave by ${c.at(c.deadline)}`
      : c.live ? "Dam failure. Leave now." : "";
    band.hidden = !bandText;
    band.dataset.tone = c.kind === "safe" ? "safe" : c.kind === "dry" ? "soon" : "act";
    $("band-text").textContent = bandText;
    $("band-clock").textContent = c.live ? stamp(c.t) : "";

    $("card").innerHTML = state.picking
      ? `<h1 class="head small" id="card-headline">Tap your street on the map</h1>` +
        `<p class="say">The app finds its deadline and the road that is still open.</p>`
      : c.kind === "outside" ? outsideCard()
      : c.kind === "safe" || c.kind === "dry" ? safeCard(c)
      : c.kind === "refuge" ? refugeCard(c)
      : stuck ? goUpCard(c)
      : c.live ? leaveLive(c) : leaveCalm(c);

    let actions = "";
    if (state.picking) {
      actions = `<button type="button" class="btn on" id="btn-home" aria-pressed="true">Cancel</button>`;
    } else if (c.kind === "outside") {
      actions = `<button type="button" class="btn primary wide" id="btn-home" aria-pressed="false">Pick a point on the map</button>`;
    } else {
      if (stuck || c.kind === "refuge") {
        actions = `<a class="btn primary" href="tel:112" id="btn-112">${ICON.phone}Call 112</a>` +
          (stuck ? `<button type="button" class="btn" id="btn-map">${document.body.dataset.showMap ? "Hide map" : "Show map"}</button>` : "");
      } else if (routed) {
        actions = seg();
        if (!c.live) actions += `<button type="button" class="btn" id="btn-steps" aria-expanded="${state.steps}">${state.steps ? "Hide the steps" : "Show the steps"}</button>`;
      }
      if (!c.live) actions += `<button type="button" class="btn" id="btn-home" aria-pressed="false">Change home</button>`;
    }
    $("actions").innerHTML = actions;

    const steps = $("steps");
    steps.hidden = !(state.steps && routed && !c.live && !state.picking);
    if (!steps.hidden) {
      steps.innerHTML = `<h3>From ${esc(c.street || "home")} to ${esc(c.destination || "safe ground")}</h3><ol>` +
        routeSteps(c).map((s) => `<li class="${s.first ? "first" : ""}"><b>${esc(s.name || "Unnamed road")}</b></li>`).join("") +
        `</ol>`;
    }

    $("map-hint").hidden = !state.picking;
    legend(c);
    updateMap(c);
  }

  // The streets of the route in order, one step per stretch of the same street. "closes first"
  // goes to the step that holds the bottleneck edge itself, not to every step with its name.
  // A stretch without a name is a step only when it holds the bottleneck.
  function routeSteps(c) {
    const plan = state.plan, raw = [];
    for (const ed of c.edges) {
      const name = plan.streets[plan.e.street[ed]] || "";
      const first = Boolean(c.bottleneck && c.bottleneck.edge === ed);
      const last = raw[raw.length - 1];
      if (last && last.name === name) last.first = last.first || first;
      else raw.push({ name, first });
    }
    const steps = [];
    for (const s of raw) {
      if (!s.name && !s.first) continue;
      const last = steps[steps.length - 1];
      if (last && s.name && last.name === s.name) last.first = last.first || s.first;
      else steps.push({ ...s });
    }
    return steps;
  }

  // One line under the map, only for what the map shows right now. Colours are the map's tokens.
  function legend(c) {
    const box = $("map-legend");
    const chip = (cls, text) => `<span><i class="${cls}"></i>${text}</span>`;
    if (c.kind === "outside") { box.innerHTML = ""; return; }
    const route = c.coords.length > 1 && !state.picking && !refugeHere(c);
    const refuge =Boolean(c.target && !c.target.out);
    // no way out of the flood: no safe ground to point at
    const noWayOut = refuge || c.kind === "refuge" || c.kind === "nowhere" || c.kind === "stay";
    let html = !route ? "" : refuge ? chip("ln refuge", "Way to high ground") : chip("ln route", "Your route");
    if (!c.live) {
      html += chip("ln later", "Will be cut by the flood") + chip("ln never", "Does not flood") +
        (DAM ? chip("sw water pale", "Flood of the model run") : "");
    } else {
      html += chip("ln closed", "Road closed") + chip("ln soon", "Closes soon") + chip("ln later", "Closes later") +
        chip("sw water", "Flooded") + (noWayOut ? "" : chip("sw safe", "Safe ground"));
    }
    box.innerHTML = html;
  }

  // ---------- map ----------
  function initMap() {
    const plan = state.plan;
    const map = new maplibregl.Map({
      container: "map",
      style: BC.blankStyle(BC.cssVar("--map-land")),
      bounds: plan.bounds(),
      maxBounds: DAM ? [[plan.bounds()[0][0] - 0.5, plan.bounds()[0][1] - 0.4], [plan.bounds()[1][0] + 0.5, plan.bounds()[1][1] + 0.4]]
        : [[31.9, 46.2], [34.0, 47.1]],
      attributionControl: false,
      dragRotate: false,
      pitchWithRotate: false,
    });
    state.map = map;
    map.touchZoomRotate.disableRotation();
    map.on("load", () => {
      state.layers = BC.addPlanLayers(map, plan, DAM ? { extent: true } : undefined);
      document.body.dataset.mapReady = "1";
      render(true);
    });
    map.on("click", (ev) => {
      if (!state.picking) return;
      state.picking = false;
      state.auto = false;
      state.locMsg = "";
      updateLoc();
      setHome({ lat: ev.lngLat.lat, lon: ev.lngLat.lng });
    });
  }

  function el(cls, text) {
    const d = document.createElement("div");
    d.className = cls;
    if (text) d.textContent = text;
    return d;
  }

  // A label for a road of the route: its name and when it closes, from the plan. Before the
  // breach one line, "<street> · <time after the breach>" (the legend says what the time is);
  // during the event the name and the clock time it closes. A road with no name gets a label
  // only when it is the first to close. Anchored on the middle of its own edge.
  function roadLabel(c, ed, t, strong) {
    const plan = state.plan, e = plan.e, n = plan.n;
    const name = plan.streets[e.street[ed]] || "";
    if (!name && !strong) return null;
    const d = el("maplbl road" + (strong ? " strong" : ""));
    const when = c.live ? c.at(t) : dur(t);
    if (!name) d.appendChild(el("", `First to close: ${when}`));
    else if (!c.live) d.appendChild(el("", `${name} · ${when}`));
    else { d.appendChild(el("", name)); d.appendChild(el("when", `closes ${when}`)); }
    return { lonlat: [(n.lon[e.u[ed]] + n.lon[e.v[ed]]) / 2, (n.lat[e.u[ed]] + n.lat[e.v[ed]]) / 2], node: d };
  }

  // Screen boxes along the route line, so that labels keep off it. Points every ~14 px of the
  // drawn line, each a 16 x 16 px box.
  function routeBoxes(coords) {
    const map = state.map, box = map.getContainer().getBoundingClientRect(), out = [];
    const pts = coords.map((p) => map.project(p));
    const add = (x, y) => out.push({ left: box.left + x - 8, top: box.top + y - 8, right: box.left + x + 8, bottom: box.top + y + 8 });
    for (let k = 0; k < pts.length; k++) {
      if (k === 0) { add(pts[0].x, pts[0].y); continue; }
      const a = pts[k - 1], b = pts[k];
      const len = Math.hypot(b.x - a.x, b.y - a.y);
      const steps = Math.ceil(len / 14);
      for (let s = 1; s <= steps; s++) add(a.x + ((b.x - a.x) * s) / steps, a.y + ((b.y - a.y) * s) / steps);
    }
    return out;
  }

  // The roads of the route that the flood will cut, earliest first, one per street.
  function closingRoads(c) {
    const plan = state.plan, seen = new Map();
    for (const ed of c.edges) {
      const t = plan.closeOf(ed);
      if (t === null || (c.live && t <= c.t)) continue;
      const street = plan.e.street[ed];
      if (!seen.has(street) || t < seen.get(street).t) seen.set(street, { ed, t });
    }
    return [...seen.values()].sort((x, y) => x.t - y.t);
  }

  function updateMap(c) {
    const map = state.map;
    if (!map || !state.layers) return;
    const outside = state.outside;
    const showRoute = c.coords.length > 1 && !state.picking && !outside && !refugeHere(c);
    state.layers.setTime(c.t);
    state.layers.setRoute(showRoute ? c.coords : [], c.target && c.target.out);

    const fitKey = [state.node, state.profile, c.kind, state.picking, outside, document.body.dataset.showMap || ""].join("|");
    if (fitKey !== state.fitKey) {
      state.fitKey = fitKey;
      map.resize();
      if (outside) {
        map.fitBounds(state.plan.bounds(), { padding: 24, animate: false });
      } else if (state.picking) {
        map.easeTo({ center: c.lonlat, zoom: 12.5, duration: 0 });
      } else if (showRoute) {
        const xs = c.coords.map((p) => p[0]), ys = c.coords.map((p) => p[1]);
        map.fitBounds([[Math.min(...xs), Math.min(...ys)], [Math.max(...xs), Math.max(...ys)]],
          { padding: { top: 56, bottom: 44, left: 80, right: 80 }, maxZoom: 15.5, animate: false });
      } else {
        map.easeTo({ center: c.lonlat, zoom: 13.5, duration: 0 });
      }
    }

    for (const m of state.markers) m.remove();
    state.markers = [];
    state.boxes = [];
    const beside = [["top", [0, 12]], ["bottom", [0, -12]], ["left", [12, 0]], ["right", [-12, 0]]];
    if (outside) {
      // the tapped point, outside the plan; it stays on this device like the home
      if (state.home) placeLabel([state.home.lon, state.home.lat], el("mk tap"), [["center", [0, 0]]], true);
    } else {
      placeLabel(c.lonlat, el("mk sq home-dot"), [["center", [0, 0]]], true);
    }
    const end = showRoute ? c.coords[c.coords.length - 1] : null;
    if (showRoute) {
      placeLabel(end, el("mk dest" + (c.target.out ? "" : " refuge")), [["center", [0, 0]]], true);
      // labels keep off the route line
      state.boxes.push(...routeBoxes(c.coords));
    }
    if (!outside) placeLabel(c.lonlat, el("maplbl strong", c.live ? "You" : "Home"), beside, true);
    if (showRoute) {
      // road labels where there is room: the first road to close always, before the name of the
      // destination (the sign above already names it); the others only where they fit, and at
      // most two on a narrow map
      const around = [["bottom", [0, -8]], ["top", [0, 8]], ["left", [12, 0]], ["right", [-12, 0]],
        ["bottom-left", [6, -6]], ["bottom-right", [-6, -6]], ["top-left", [6, 6]], ["top-right", [-6, 6]]];
      const roads = c.bottleneck && (!c.live || c.bottleneck.t > c.t) ? closingRoads(c) : [];
      const first = roads.findIndex((r) => r.ed === c.bottleneck.edge);
      if (first > 0) roads.unshift(roads.splice(first, 1)[0]);
      const most = c.live ? 1 : map.getContainer().clientWidth < 400 ? 2 : 4;
      const labels = roads.map((r, i) => roadLabel(c, r.ed, r.t, i === 0)).filter(Boolean).slice(0, most);
      labels.forEach((lbl, i) => {
        placeLabel(lbl.lonlat, lbl.node, around, i === 0);
        if (i === 0) placeLabel(end, el("maplbl", c.destination || (c.target.out ? "Safe ground" : "High ground")), beside, false);
      });
      if (!labels.length) placeLabel(end, el("maplbl", c.destination || (c.target.out ? "Safe ground" : "High ground")), beside, true);
    }
    updatePosition();
  }

  // Adds a marker at the first anchor where it fits inside the map without covering another
  // label. `must`: keep it even when nothing fits, where it covers the least.
  function placeLabel(lonlat, node, tries, must) {
    const map = state.map;
    const box = map.getContainer().getBoundingClientRect();
    const overlap = (r, b) => Math.max(0, Math.min(r.right, b.right) - Math.max(r.left, b.left)) *
      Math.max(0, Math.min(r.bottom, b.bottom) - Math.max(r.top, b.top));
    let fallback = null;
    for (const [anchor, offset] of tries) {
      const m = new maplibregl.Marker({ element: node, anchor, offset }).setLngLat(lonlat).addTo(map);
      const r = node.getBoundingClientRect();
      // area outside the map counts as covered
      const cost = r.width * r.height - overlap(r, box) + state.boxes.reduce((sum, b) => sum + overlap(r, b), 0);
      if (cost <= 0) { state.markers.push(m); state.boxes.push(r); return; }
      m.remove();
      if (must && (!fallback || cost < fallback.cost)) fallback = { anchor, offset, cost };
    }
    if (fallback) {
      state.markers.push(new maplibregl.Marker({ element: node, anchor: fallback.anchor, offset: fallback.offset }).setLngLat(lonlat).addTo(map));
      state.boxes.push(node.getBoundingClientRect());
    }
  }

  // ---------- position (device GNSS, never sent) ----------
  function updatePosition() {
    const plan = state.plan;
    const map = state.map;
    if (!plan || !map || state.node < 0) return;
    if (state.outside) {
      // no home inside the plan: the position is shown only from a GNSS fix inside it
      if (state.meMarker) state.meMarker.getElement().classList.add("sim");
      if (!state.fix || plan.nearest(state.fix[1], state.fix[0], 1).metres > FAR_AWAY_M) {
        $("pos-status").textContent = "Your home is outside this plan";
        $("pos-status").dataset.mode = "home";
        return;
      }
    }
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

  // ---------- your location: chosen on the map, or automatic from the device ----------
  function updateLoc() {
    $("btn-loc-map").setAttribute("aria-pressed", String(state.picking));
    $("btn-loc-auto").setAttribute("aria-pressed", String(state.auto));
    $("btn-loc-map").textContent = state.picking ? "Tap the map" : "On the map";
    $("loc-msg").textContent = state.locMsg;
    $("loc-msg").hidden = !state.locMsg;
    document.body.dataset.loc = state.auto ? "auto" : "map";
  }
  // The place becomes the device position, when that is inside the plan.
  function followFix() {
    if (!state.auto || !state.fix || !state.plan) return;
    const [lon, lat] = state.fix;
    if (state.plan.nearest(lat, lon, 1).metres > FAR_AWAY_M) {
      state.auto = false;
      const other = nearestDam(lat, lon);
      state.locMsg = other
        ? `Your position is outside this plan and near the ${other.name} dam. Choose that dam in the list at the top.`
        : "Your position is outside the area of this plan. Choose a point on the map.";
      return updateLoc();
    }
    const moved = !state.home || Math.hypot((state.home.lon - lon) * Math.cos((lat * Math.PI) / 180), state.home.lat - lat) * 111320 > 30;
    state.locMsg = "Location from your device (GNSS, Galileo). It is not sent anywhere.";
    updateLoc();
    if (moved) setHome({ lat, lon });
  }
  // Another dam of the list within NEAR_DAM_M of a position, the nearest one. Worked out on the
  // phone from the list above: the position is not sent anywhere.
  function nearestDam(lat, lon) {
    let best = null;
    for (const d of [KAKHOVKA, ...DAMS]) {
      if (d === (DAM || KAKHOVKA)) continue;
      const m = Math.hypot((d.lon - lon) * Math.cos((lat * Math.PI) / 180), d.lat - lat) * 111320;
      if (m <= NEAR_DAM_M && (!best || m < best.m)) best = { name: d.name, m };
    }
    return best;
  }
  function useDevicePosition() {
    state.picking = false;
    if (!("geolocation" in navigator)) {
      state.locMsg = "This device gives no position. Choose a point on the map.";
      return updateLoc();
    }
    state.auto = true;
    state.locMsg = "Waiting for your position…";
    updateLoc();
    render();
    if (state.fix) followFix();
    navigator.geolocation.getCurrentPosition(
      (p) => { state.fix = [p.coords.longitude, p.coords.latitude]; updatePosition(); followFix(); },
      () => {
        if (!state.auto || state.fix) return;
        state.auto = false;
        state.locMsg = "The position is not available. Allow location for this page, or choose a point on the map.";
        updateLoc();
      },
      { enableHighAccuracy: true, maximumAge: 10000, timeout: 20000 },
    );
  }

  function startGnss() {
    if (!("geolocation" in navigator)) return;
    navigator.geolocation.watchPosition(
      (p) => { state.fix = [p.coords.longitude, p.coords.latitude]; updatePosition(); followFix(); },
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
        if (DAM) {
          state.plans[profile] = await BC.loadDamPlan(`../data/flood/routes/${DAM.gid}.json`, "../data/flood");
        } else {
          state.plans[profile] = await BC.loadPlan(`${DATA}/${profile}`, `${DATA}/car`);
          state.plans[profile].setOperator(BC.operator.load()); // areas the operator set on the console
        }
      } finally { state.loading = false; }
    }
    state.plan = state.plans[profile];
    state.profile = profile;
    if (!state.home) state.home = firstHome(state.plan);
    state.node = state.plan.nearest(state.home.lat, state.home.lon).index;
    if (state.layers) state.layers.setNetwork();
  }
  // Another dam opened for the first time has no home yet: the plan starts on the flooded street
  // nearest to the middle of the flooded streets, until the resident sets the real one.
  function firstHome(plan) {
    const n = plan.n, own = [];
    for (let i = 0; i < plan.count; i++) if (n.deadline[i] !== null && n.deadline[i] > 0) own.push(i);
    if (!own.length) return { lat: n.lat[0], lon: n.lon[0] };
    const lat = own.reduce((s, i) => s + n.lat[i], 0) / own.length, lon = own.reduce((s, i) => s + n.lon[i], 0) / own.length;
    let best = own[0], bestD = Infinity;
    for (const i of own) {
      const d = Math.hypot(n.lat[i] - lat, (n.lon[i] - lon) * 0.7);
      if (d < bestD) { bestD = d; best = i; }
    }
    return { lat: n.lat[best], lon: n.lon[best] };
  }
  // The operator changed the areas on the console (another tab of this browser): route again.
  window.addEventListener("storage", (e) => {
    if (DAM || e.key !== BC.operator.key) return;
    for (const plan of Object.values(state.plans)) plan.setOperator(BC.operator.load());
    if (state.layers) state.layers.setOperator();
    if (state.plan) render(true);
  });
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
  function isOutside(pos) {
    return state.plan.nearest(pos.lat, pos.lon).metres > FAR_AWAY_M;
  }
  function setHome(pos) {
    state.home = pos;
    state.outside = isOutside(pos);
    // a point outside the plan is not kept as the home
    if (!state.outside) store.set(HOME_KEY, `${pos.lat.toFixed(5)},${pos.lon.toFixed(5)}`);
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
  // Before the breach: the plan as it stands, every street with its time to leave if the dam
  // fails. After the breach: the event replayed from a chosen moment.
  function setSheetMoment(before) {
    state.sheetBefore = before;
    $("btn-before").setAttribute("aria-pressed", String(before));
    $("btn-after").setAttribute("aria-pressed", String(!before));
    $("btn-before").classList.toggle("on", before);
    $("btn-after").classList.toggle("on", !before);
    $("time-box").hidden = before;
    $("btn-time").hidden = before;
    pickText();
    const plan = state.plan;
    const shown = CASE && new URLSearchParams(location.search).get("case") === CASE.id ? CASE : null;
    const same = (a, b) => a && b && a.lat === b.lat && a.lon === b.lon;
    // before the breach a place has no moment yet: one row per place, named by its street, with
    // its time to leave from the plan
    const list = before ? CASES.filter((c, i) => CASES.findIndex((d) => same(c, d)) === i) : CASES;
    $("case-list").innerHTML = list.map((c) => `<button type="button" class="case${(before ? same(shown, c) : shown === c) ? " on" : ""}" data-case="${esc(c.id)}">` +
      (before ? `<b>${esc(c.place)}</b><span>${esc(beforeLine(c))}</span>`
        : `<b>${esc(c.title)}</b><span>${esc(c.place)}, ${esc(plan.dayClock(c.t))}</span>`) + `</button>`).join("");
  }
  // The second line of a place before the breach, from the plan at the moment of the breach.
  const beforeLines = {};
  function beforeLine(place) {
    const key = `${state.profile}|${place.lat},${place.lon}`;
    if (beforeLines[key] === undefined) {
      const plan = state.plan;
      const a = plan.answer(plan.nearest(place.lat, place.lon).index, 0);
      beforeLines[key] = a.kind === "safe" || a.kind === "dry" ? "Does not flood"
        : a.deadline !== null && a.deadline > 0 ? `${dur(a.deadline)} to leave if the dam fails`
        : "No road out if the dam fails";
    }
    return beforeLines[key];
  }
  function pickText() {
    $("btn-pick").textContent = state.sheetBefore ? "Pick a point on the map"
      : `Pick a point at ${BC.fmtT(Number($("time-range").value))}`;
  }
  // The app itself switches between before and after without loading again (for a picked point).
  function useMoment(before) {
    if (before === !state.clock) return;
    const q = new URLSearchParams(location.search);
    if (before) {
      state.clock = null;
      q.set("event", "0");
      q.delete("t");
    } else {
      const t = Number($("time-range").value);
      state.clock = clockFrom(t);
      q.delete("event");
      q.set("t", String(t));
    }
    history.replaceState(null, "", `${location.pathname}?${q}`);
  }
  function openPlaces() {
    const plan = state.plan;
    const now = state.clock ? Math.round(state.clock() / 300) * 300 : REPLAY_T0_S;
    const range = $("time-range");
    range.max = String(Math.min(plan.span, 60 * 3600));
    range.value = String(Math.min(now, Number(range.max)));
    const label = () => {
      $("time-label").textContent = `${BC.fmtT(Number(range.value))}, ${plan.dayClock(Number(range.value))}`;
      pickText();
    };
    range.oninput = label;
    label();
    setSheetMoment(!state.clock);
    $("places").hidden = false;
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.id === "btn-places") return openPlaces();
    if (b.id === "places-close") { $("places").hidden = true; return; }
    if (b.id === "btn-before" || b.id === "btn-after") return setSheetMoment(b.id === "btn-before");
    if (b.dataset.case) return go({ case: b.dataset.case, t: null, lat: null, lon: null, event: state.sheetBefore ? 0 : null });
    if (b.id === "btn-time") return go({ t: $("time-range").value, event: null });
    if (b.id === "btn-pick") {
      $("places").hidden = true;
      useMoment(state.sheetBefore);
      state.picking = true;
      state.auto = false;
      state.locMsg = "";
      updateLoc();
      document.body.dataset.showMap = "1";
      render();
      $("mapwrap").scrollIntoView({ block: "nearest" });
      return;
    }
    if (b.id === "btn-loc-auto") return useDevicePosition();
    if (b.id === "btn-loc-map") {
      state.picking = !state.picking;
      if (state.picking) { state.auto = false; state.locMsg = ""; document.body.dataset.showMap = "1"; }
      updateLoc();
      render();
      $("mapwrap").scrollIntoView({ block: "nearest" });
      return;
    }
    if (b.id === "btn-car") setProfile("car");
    else if (b.id === "btn-walk") setProfile("walk");
    else if (b.id === "btn-steps") { state.steps = !state.steps; render(); }
    else if (b.id === "btn-home" || b.id === "btn-home-live") {
      state.picking = !state.picking;
      if (state.picking) { state.auto = false; state.locMsg = ""; document.body.dataset.showMap = "1"; }
      updateLoc();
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
    const savedHome = (store.get(HOME_KEY) || "").split(",").map(Number);
    state.home = savedHome.length === 2 && savedHome.every(Number.isFinite) ? { lat: savedHome[0], lon: savedHome[1] }
      : DAM ? null : HOME; // another dam: the plan gives the first place
    // a place from the address wins over the saved home and is not saved
    if (CASE) state.home = { lat: CASE.lat, lon: CASE.lon };
    else if (Number.isFinite(Number(params.get("lat"))) && params.get("lon")) {
      state.home = { lat: Number(params.get("lat")), lon: Number(params.get("lon")) };
    }
    const wanted = state.profile;
    state.profile = "";
    await usePlan(wanted);
    const plan = state.plan;
    state.outside = isOutside(state.home);
    state.clock = makeClock(plan);
    $("dam-name").hidden = true;
    const pick = $("dam-select");
    pick.innerHTML = `<option value="">Kakhovka dam, Ukraine</option>` +
      DAMS.map((d) => `<option value="${d.gid}">${esc(d.name)} dam, ${esc(d.country)}</option>`).join("");
    pick.value = DAM ? String(DAM.gid) : "";
    pick.hidden = false;
    pick.addEventListener("change", () => go({ dam: pick.value || null, case: null, lat: null, lon: null, t: null, event: null }));
    $("badge-hindcast").textContent = DAM ? "screening, not an emergency plan" : "hindcast 2023";
    $("badge-hindcast").hidden = false;
    if (DAM) {
      $("btn-places").hidden = true; // the example places and moments are of the Kakhovka hindcast
      $("plan-note").textContent = `Simplified plan on the ${plan.meta.raster} of the flood model: a road closes when first water reaches it, ` +
        `safe ground is dry ground ${plan.meta.safe_buffer_m} m beyond the flood, and the deadline keeps ${plan.meta.margin_s / 60} minutes in hand. ` +
        `The full routing model, as for Kakhovka, has not been run for this dam.`;
      $("plan-note").hidden = false;
    }
    document.body.dataset.dam = DAM ? String(DAM.gid) : "kakhovka";
    footText();
    render(true);
    initMap();
    startGnss();
    updateLoc();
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
