// Shared helpers for the console and the resident app. Plain browser JS, no build step.
// Times in plan files are seconds from the start of the breach (technical spec, section 6).
// Clock times are rounded DOWN to the minute, so a shown deadline is never later than the computed one.

(function (global) {
  "use strict";

  function pad(n) {
    return String(n).padStart(2, "0");
  }

  // "1 h 16 min", "48 min"
  function fmtDuration(s) {
    if (s === null || s === undefined) return "";
    const m = Math.floor(s / 60);
    const h = Math.floor(m / 60);
    const mm = m % 60;
    return h > 0 ? `${h} h ${mm} min` : `${mm} min`;
  }

  // "T+1:16"
  function fmtT(s) {
    const m = Math.floor(Math.max(0, s) / 60);
    return `T+${Math.floor(m / 60)}:${pad(m % 60)}`;
  }

  // Wall clock "HH:MM" for a time from the breach, in the dam's local offset.
  // Returns null when the plan has no breach time (planning mode before an event).
  function fmtClock(plan, s) {
    const ev = plan && plan.event;
    if (!ev || !ev.breach_at || s === null || s === undefined) return null;
    const t0 = Date.parse(ev.breach_at);
    if (Number.isNaN(t0)) return null;
    const local = new Date(t0 + s * 1000 + (ev.utc_offset_min || 0) * 60000);
    return `${pad(local.getUTCHours())}:${pad(local.getUTCMinutes())}`;
  }

  function edgeIndex(plan) {
    const idx = {};
    for (const e of plan.edges) idx[e.edge_id] = e;
    return idx;
  }

  function nodeIndex(plan) {
    const idx = {};
    for (const n of plan.nodes) idx[n.node_id] = n;
    return idx;
  }

  // Road names along a route without repeats: "Orchard Lane → South Bridge → Ridge Road South"
  function routeSummary(edgeIds, edges, sep) {
    const names = [];
    for (const id of edgeIds || []) {
      const e = edges[id];
      const name = e ? e.name : id;
      if (names[names.length - 1] !== name) names.push(name);
    }
    return names.join(sep || " → ");
  }

  // Everything the "Leave by" card needs for one node and profile ("car" or "walk").
  function cardFor(plan, node, profile) {
    const edges = edgeIndex(plan);
    const k = profile === "walk" ? "_walk" : "";
    const deadline = node["deadline_s" + k];
    const range = node["deadline_range_s" + k];
    const route = node["route_edges" + k] || [];
    const firstId = node["first_closing_edge" + k];
    const first = firstId ? edges[firstId] : null;
    let kind = "leave";
    if (node.safe) kind = "safe";
    else if (deadline === null || deadline === undefined) kind = "no_route";
    return {
      kind,
      node,
      profile,
      deadline_s: deadline,
      range_s: range,
      route_edges: route,
      via: routeSummary(route, edges),
      first_edge: first,
      first_close_s: first ? first.t_close_s : null,
      flood_s: node.flood_s,
    };
  }

  // Squared distance in a local metric, good enough to pick the nearest node in a valley.
  function nearestNode(plan, lonlat) {
    let best = null;
    let bestD = Infinity;
    const cos = Math.cos((lonlat[1] * Math.PI) / 180);
    for (const n of plan.nodes) {
      const dx = (n.lonlat[0] - lonlat[0]) * cos;
      const dy = n.lonlat[1] - lonlat[1];
      const d = dx * dx + dy * dy;
      if (d < bestD) {
        bestD = d;
        best = n;
      }
    }
    return { node: best, distance_m: Math.sqrt(bestD) * 111000 };
  }

  function bounds(plan) {
    let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
    for (const nd of plan.nodes) {
      w = Math.min(w, nd.lonlat[0]); e = Math.max(e, nd.lonlat[0]);
      s = Math.min(s, nd.lonlat[1]); n = Math.max(n, nd.lonlat[1]);
    }
    return [[w, s], [e, n]];
  }

  function routeGeoJSON(plan, edgeIds) {
    const edges = edgeIndex(plan);
    return {
      type: "FeatureCollection",
      features: (edgeIds || []).filter((id) => edges[id]).map((id) => ({
        type: "Feature",
        properties: { edge_id: id },
        geometry: { type: "LineString", coordinates: edges[id].geometry },
      })),
    };
  }

  // Empty MapLibre style: no tile server, so the map works offline and shows no
  // detailed base layers (INV-4). Layers are added from the plan itself.
  function blankStyle(bg) {
    return { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": bg } }] };
  }

  // Whole minutes left, split for the big timer: {h, m}. Rounded DOWN, never shows more time than there is.
  function leftParts(s) {
    const m = Math.max(0, Math.floor(s / 60));
    return { h: Math.floor(m / 60), m: m % 60 };
  }

  // Length and travel time of a route from the edge fields, null when the package has no lengths.
  function routeTotals(edgeIds, edges, profile) {
    let len = 0, time = 0;
    for (const id of edgeIds || []) {
      const e = edges[id];
      if (!e || e.length_m === undefined) return null;
      len += e.length_m;
      time += profile === "walk" ? e.travel_time_walk_s : e.travel_time_s;
    }
    return { length_m: len, travel_s: time };
  }

  function edgeMid(e) {
    const g = e.geometry;
    const a = g[Math.floor((g.length - 1) / 2)], b = g[Math.ceil((g.length - 1) / 2)];
    return a === b ? a : [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  }

  // Theme: light by default, dark follows the device, "?theme=dark|light" forces one.
  function initTheme() {
    const t = new URLSearchParams(global.location.search).get("theme");
    if (t === "dark" || t === "light") global.document.documentElement.dataset.theme = t;
  }
  function cssVar(name) {
    return global.getComputedStyle(global.document.documentElement).getPropertyValue(name).trim();
  }
  function onThemeChange(fn) {
    if (!global.matchMedia) return;
    global.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", fn);
  }

  global.BC = { fmtDuration, fmtT, fmtClock, cardFor, nearestNode, bounds, routeGeoJSON,
    edgeIndex, nodeIndex, routeSummary, blankStyle, leftParts, routeTotals, edgeMid,
    initTheme, cssVar, onThemeChange };
})(typeof window !== "undefined" ? window : globalThis);
