// Shared engine for the console and the resident app. Plain browser JS, no build step.
//
// It reads a plan produced by the routing module (src/routing): flat arrays of road nodes and
// edges with the moment each edge closes, the planned departure deadline of every node, and a
// raster with the minute the water arrives in every cell. Times are seconds from the breach.
//
// Nothing here computes water or deadlines. The deadline comes from the plan. What the page
// does itself is the search for the route that is still open at the moment on the clock, by
// rule 3 of the specification (an edge can be entered only before it closes), the same search
// as site/js/routes.js in the routing branch.

(function (global) {
  "use strict";

  const pad = (n) => String(n).padStart(2, "0");
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  // "1 h 16 min", "23 h", "48 min", joined with no-break spaces so a duration never wraps.
  // Rounded DOWN, never shows more time than there is.
  const NBSP = " ";
  function fmtDuration(s) {
    if (s === null || s === undefined) return "";
    const m = Math.floor(Math.max(0, s) / 60);
    const h = Math.floor(m / 60);
    if (h === 0) return `${m}${NBSP}min`;
    return m % 60 === 0 ? `${h}${NBSP}h` : `${h}${NBSP}h${NBSP}${m % 60}${NBSP}min`;
  }
  // "T+1:16"
  function fmtT(s) {
    const m = Math.floor(Math.max(0, s) / 60);
    return `T+${Math.floor(m / 60)}:${pad(m % 60)}`;
  }
  function leftParts(s) {
    const m = Math.max(0, Math.floor(s / 60));
    return { h: Math.floor(m / 60), m: m % 60 };
  }

  // Light theme always. "?theme=dark" switches to the dark one.
  function initTheme() {
    const t = new URLSearchParams(global.location.search).get("theme");
    if (t === "dark") global.document.documentElement.dataset.theme = "dark";
  }
  function cssVar(name) {
    return global.getComputedStyle(global.document.documentElement).getPropertyValue(name).trim();
  }
  function rgb(hex) {
    const h = hex.replace("#", "");
    return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
  }
  // Empty MapLibre style: no tile server, so the map works offline. Layers come from the plan.
  function blankStyle(bg) {
    return { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": bg } }] };
  }
  // [[south, west], [north, east]] -> the four corners MapLibre wants for an image
  function corners(b) {
    const [[s, w], [n, e]] = b;
    return [[w, n], [e, n], [e, s], [w, s]];
  }

  async function getJSON(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`${url}: ${r.status}`);
    return r.json();
  }
  function getImageData(url) {
    return new Promise((resolve, reject) => {
      const image = new Image();
      image.onload = () => {
        const c = document.createElement("canvas");
        c.width = image.width;
        c.height = image.height;
        const ctx = c.getContext("2d", { willReadFrequently: true });
        ctx.drawImage(image, 0, 0);
        resolve(ctx.getImageData(0, 0, image.width, image.height));
      };
      image.onerror = () => reject(new Error(url));
      image.src = url;
    });
  }

  const DRIER_BY_M = 0.1; // a refuge has to be at least this much drier than where the person stands

  class Plan {
    constructor(meta, index) {
      this.meta = meta;
      this.n = index.nodes;
      this.e = index.edges;
      this.streets = index.streets;
      this.count = this.n.lat.length;
      this.breach = meta.breach_time ? new Date(meta.breach_time) : null;
      this.tz = meta.tz || undefined;
      this.blocked = new Map(); // edge index -> second from which a confirmed report closes it
      this.wet = null;
      this.water = null;
      this._adjacency();
      let last = 0;
      for (const c of this.e.close_s) if (c !== null && c > last) last = c;
      this.lastClose = last;
      this.span = Math.ceil(Math.max(last, ((meta.water && meta.water.max_minute) || 0) * 60) / 3600) * 3600;
    }

    // ---------- time ----------
    _fmt(s, opts) {
      if (!this.breach || s === null || s === undefined) return null;
      // rounded DOWN to the minute, so a shown deadline is never later than the planned one
      const at = new Date(this.breach.getTime() + Math.floor(s / 60) * 60000);
      return at.toLocaleString("en-GB", { ...opts, hour12: false, timeZone: this.tz }).replace(",", "");
    }
    clock(s) { return this._fmt(s, { hour: "2-digit", minute: "2-digit" }); }
    day(s) { return this._fmt(s, { day: "2-digit", month: "short" }); }
    dayClock(s) { return this._fmt(s, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }); }
    // clock time, with the day only when it differs from the day of "now"
    at(s, now) {
      if (s === null || s === undefined) return "";
      if (!this.breach) return fmtT(s);
      return now !== undefined && now !== null && this.day(s) === this.day(now) ? this.clock(s) : this.dayClock(s);
    }

    // ---------- graph ----------
    _adjacency() {
      const e = this.e, count = this.count;
      const degree = new Int32Array(count);
      for (let i = 0; i < e.u.length; i++) { degree[e.u[i]]++; degree[e.v[i]]++; }
      const start = new Int32Array(count + 1);
      for (let i = 0; i < count; i++) start[i + 1] = start[i] + degree[i];
      const to = new Int32Array(start[count]);
      const edge = new Int32Array(start[count]);
      const fill = start.slice(0, count);
      for (let i = 0; i < e.u.length; i++) {
        to[fill[e.u[i]]] = e.v[i]; edge[fill[e.u[i]]++] = i;
        to[fill[e.v[i]]] = e.u[i]; edge[fill[e.v[i]]++] = i;
      }
      this.adj = { start, to, edge };
    }
    closeOf(edge) {
      const c = this.e.close_s[edge];
      const b = this.blocked.get(edge);
      if (b === undefined) return c;
      return c === null ? b : Math.min(c, b);
    }
    streetOf(node) { return this.streets[this.n.street[node]] || ""; }

    // The route somebody still has at this moment: a fresh search over the roads not yet closed.
    search(start, departAt) {
      const count = this.count, adj = this.adj, travel = this.e.travel_s;
      const arrive = new Float64Array(count).fill(Infinity);
      const prev = new Int32Array(count).fill(-1);
      const prevEdge = new Int32Array(count).fill(-1);
      arrive[start] = departAt;
      const ht = [departAt], hn = [start];
      const push = (t, v) => {
        ht.push(t); hn.push(v);
        let i = ht.length - 1;
        while (i > 0) {
          const p = (i - 1) >> 1;
          if (ht[p] <= ht[i]) break;
          [ht[p], ht[i]] = [ht[i], ht[p]];
          [hn[p], hn[i]] = [hn[i], hn[p]];
          i = p;
        }
      };
      const pop = () => {
        const tt = ht[0], tn = hn[0];
        const lt = ht.pop(), ln = hn.pop();
        if (ht.length) {
          ht[0] = lt; hn[0] = ln;
          let i = 0;
          for (;;) {
            const l = 2 * i + 1, r = l + 1;
            let s = i;
            if (l < ht.length && ht[l] < ht[s]) s = l;
            if (r < ht.length && ht[r] < ht[s]) s = r;
            if (s === i) break;
            [ht[s], ht[i]] = [ht[i], ht[s]];
            [hn[s], hn[i]] = [hn[i], hn[s]];
            i = s;
          }
        }
        return [tt, tn];
      };
      while (ht.length) {
        const [t, u] = pop();
        if (t > arrive[u]) continue;
        for (let k = adj.start[u]; k < adj.start[u + 1]; k++) {
          const ed = adj.edge[k];
          const closes = this.closeOf(ed);
          if (closes !== null && t >= closes) continue; // rule 3: enter the edge before it closes
          const next = t + travel[ed];
          const v = adj.to[k];
          if (next < arrive[v]) { arrive[v] = next; prev[v] = u; prevEdge[v] = ed; push(next, v); }
        }
      }
      return { arrive, prev, prevEdge };
    }

    // Out of the flood if that is still possible, otherwise the driest ground still in reach.
    _target(search, from) {
      const n = this.n;
      const nearest = (flags) => {
        if (!flags) return null;
        let best = -1, bestTime = Infinity;
        for (let i = 0; i < flags.length; i++) {
          if (flags[i] && search.arrive[i] < bestTime) { bestTime = search.arrive[i]; best = i; }
        }
        return best < 0 ? null : { node: best, arrive: bestTime };
      };
      const toSafe = nearest(n.safe);
      if (toSafe) return { ...toSafe, out: true, where: "safe" };
      const toDry = nearest(n.dry);
      if (toDry) return { ...toDry, out: true, where: "dry" };

      const standable = this.meta.refuge_max_depth_m;
      if (standable === null || standable === undefined) return null;
      const here = n.water_depth[from] === null ? 0 : n.water_depth[from];
      let best = -1, bestDepth = Infinity, bestTime = Infinity;
      for (let i = 0; i < this.count; i++) {
        if (i === from || !Number.isFinite(search.arrive[i])) continue;
        const depth = n.water_depth[i] === null ? 0 : n.water_depth[i];
        if (depth > standable || depth > here - DRIER_BY_M) continue;
        if (depth < bestDepth || (depth === bestDepth && search.arrive[i] < bestTime)) {
          bestDepth = depth; bestTime = search.arrive[i]; best = i;
        }
      }
      return best < 0 ? null : { node: best, arrive: bestTime, out: false, where: "refuge", depth: bestDepth };
    }

    // Everything a card needs for one road node at one moment (seconds from the breach).
    answer(i, now) {
      const n = this.n;
      const base = {
        node: i, now,
        street: this.streetOf(i),
        lonlat: [n.lon[i], n.lat[i]],
        deadline: n.deadline[i],
        rangeLow: n.range_low[i],
        rangeHigh: n.range_high[i],
        depth: n.water_depth[i],
        zone: n.zone[i],
        path: [], edges: [], coords: [], target: null, bottleneck: null, via: "", names: [], lengthM: 0, travelS: 0,
      };
      if (n.safe[i]) return { ...base, kind: "safe" };
      // No deadline and dry ground: the street itself is not in danger.
      if (base.deadline === null && n.dry && n.dry[i]) return { ...base, kind: "dry" };

      const search = this.search(i, now);
      const target = this._target(search, i);
      if (!target) return { ...base, kind: n.is_refuge[i] ? "stay" : "nowhere" };

      const path = [];
      for (let cur = target.node; cur >= 0; cur = search.prev[cur]) path.push(cur);
      path.reverse();
      let bottleneck = null, lengthM = 0;
      const names = [], edges = [];
      for (let k = 1; k < path.length; k++) {
        const ed = search.prevEdge[path[k]];
        edges.push(ed);
        const closes = this.closeOf(ed);
        const name = this.streets[this.e.street[ed]] || "";
        if (closes !== null && (bottleneck === null || closes < bottleneck.t)) bottleneck = { t: closes, name, edge: ed };
        if (name && names[names.length - 1] !== name) names.push(name);
        lengthM += this._metres(path[k - 1], path[k]);
      }
      let kind;
      if (!target.out) kind = "refuge";
      else kind = base.deadline !== null && base.deadline > now ? "leave" : "last";
      return {
        ...base, kind, target, path, edges, bottleneck, names, lengthM,
        via: names[names.length - 1] || "",
        travelS: target.arrive - now,
        destination: this.streetOf(target.node),
        coords: path.map((p) => [n.lon[p], n.lat[p]]),
      };
    }
    _metres(a, b) {
      const n = this.n;
      const k = Math.cos((n.lat[a] * Math.PI) / 180);
      return Math.hypot((n.lon[b] - n.lon[a]) * k, n.lat[b] - n.lat[a]) * 111320;
    }

    // ---------- snapping a point to the road network ----------
    isWet(lat, lon) {
      const w = this.wet;
      if (!w) return false;
      const [[south, west], [north, east]] = w.bounds;
      const col = Math.floor(((lon - west) / (east - west)) * w.width);
      const row = Math.floor(((north - lat) / (north - south)) * w.height);
      if (row < 0 || col < 0 || row >= w.height || col >= w.width) return false;
      return w.grid[row * w.width + col] === 1;
    }
    _crossesWater(fromLat, fromLon, toLat, toLon) {
      if (!this.wet) return false;
      const metres = Math.hypot((toLon - fromLon) * Math.cos((fromLat * Math.PI) / 180), toLat - fromLat) * 111320;
      const steps = Math.max(2, Math.ceil(metres / 10));
      const wetAt = (t) => this.isWet(fromLat + (toLat - fromLat) * t, fromLon + (toLon - fromLon) * t);
      let start = 0;
      while (start <= steps && wetAt(start / steps)) start++;
      for (let i = start; i <= steps; i++) if (wetAt(i / steps)) return true;
      return false;
    }
    // The nearest road somebody can walk to without crossing a river or a lake.
    nearest(lat, lon, candidates = 60) {
      const n = this.n;
      const k = Math.cos((lat * Math.PI) / 180);
      const best = []; // the closest few, kept sorted
      for (let i = 0; i < this.count; i++) {
        const dx = (n.lon[i] - lon) * k, dy = n.lat[i] - lat;
        const d = dx * dx + dy * dy;
        if (best.length < candidates || d < best[best.length - 1][0]) {
          let j = best.length;
          while (j > 0 && best[j - 1][0] > d) j--;
          best.splice(j, 0, [d, i]);
          if (best.length > candidates) best.pop();
        }
      }
      const metres = (d) => Math.round(Math.sqrt(d) * 111320);
      for (const [d, index] of best) {
        if (!this._crossesWater(lat, lon, n.lat[index], n.lon[index])) return { index, metres: metres(d), acrossWater: false };
      }
      return { index: best[0][1], metres: metres(best[0][0]), acrossWater: true };
    }
    // Second the water arrives at a point, read from the raster. null when it never does.
    arrivalS(lat, lon) {
      const w = this.water;
      if (!w) return null;
      const [[south, west], [north, east]] = w.bounds;
      const col = Math.floor(((lon - west) / (east - west)) * w.canvas.width);
      const row = Math.floor(((north - lat) / (north - south)) * w.canvas.height);
      if (row < 0 || col < 0 || row >= w.canvas.height || col >= w.canvas.width) return null;
      const minute = w.minute[row * w.canvas.width + col];
      return minute < 0 ? null : minute * 60;
    }
    // edges whose midpoint lies within a few metres of a reported segment
    edgesNear(a, b, tolM = 25) {
      const n = this.n, e = this.e, out = [];
      const k = Math.cos((a[1] * Math.PI) / 180);
      const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      const half = Math.hypot((a[0] - b[0]) * k, a[1] - b[1]) * 111320 / 2 + tolM;
      for (let i = 0; i < e.u.length; i++) {
        const mx = (n.lon[e.u[i]] + n.lon[e.v[i]]) / 2, my = (n.lat[e.u[i]] + n.lat[e.v[i]]) / 2;
        if (Math.hypot((mx - mid[0]) * k, my - mid[1]) * 111320 <= half) out.push(i);
      }
      return out;
    }

    // ---------- layers ----------
    // The whole road network with the moment each piece closes (-1 when it never does).
    networkGeoJSON() {
      const n = this.n, e = this.e, features = new Array(e.u.length);
      for (let i = 0; i < e.u.length; i++) {
        const c = this.closeOf(i);
        features[i] = { type: "Feature", properties: { c: c === null ? -1 : c },
          geometry: { type: "LineString", coordinates: [[n.lon[e.u[i]], n.lat[e.u[i]]], [n.lon[e.v[i]], n.lat[e.v[i]]]] } };
      }
      return { type: "FeatureCollection", features };
    }
    bounds() {
      const b = this.meta.water.bounds;
      return [[b[0][1], b[0][0]], [b[1][1], b[1][0]]];
    }
    // A raster of one flat colour as a data URL (rivers and lakes, safe ground).
    static tint(data, hex, alpha) {
      const [r, g, b] = rgb(hex);
      const c = document.createElement("canvas");
      c.width = data.width;
      c.height = data.height;
      const out = c.getContext("2d").createImageData(data.width, data.height);
      for (let p = 0; p < data.data.length; p += 4) {
        if (data.data[p + 3] === 0) continue;
        out.data[p] = r; out.data[p + 1] = g; out.data[p + 2] = b; out.data[p + 3] = alpha;
      }
      c.getContext("2d").putImageData(out, 0, 0);
      return c.toDataURL();
    }
    // The flood at one moment: every pixel knows the minute its water arrives.
    paintWater(now, hexOld, hexFresh) {
      const w = this.water;
      if (!w) return null;
      const [r1, g1, b1] = rgb(hexOld), [r2, g2, b2] = rgb(hexFresh);
      const nowMinute = now === null ? Infinity : now / 60;
      const px = w.pixels.data;
      for (let i = 0, p = 0; i < w.minute.length; i++, p += 4) {
        const minute = w.minute[i];
        if (minute < 0 || minute > nowMinute) { px[p + 3] = 0; continue; }
        const fresh = nowMinute - minute < 30; // the leading edge
        px[p] = fresh ? r2 : r1; px[p + 1] = fresh ? g2 : g1; px[p + 2] = fresh ? b2 : b1; px[p + 3] = 235;
      }
      w.canvas.getContext("2d").putImageData(w.pixels, 0, 0);
      return w.canvas;
    }
  }

  // base: folder of one plan ("../data/kakhovka/car"). Rasters are shared by the car and the
  // walk plan, so they are read from `rasters` when the folder itself does not carry them.
  async function loadPlan(base, rasters) {
    const [meta, index] = await Promise.all([getJSON(`${base}/map.json`), getJSON(`${base}/index.json`)]);
    const plan = new Plan(meta, index);
    plan.base = base;
    const r = rasters || base;
    plan.files = { water: `${r}/${meta.water.file}`, safe: `${r}/${meta.safe_ground.file}`, standing: `${r}/${meta.standing_water.file}` };
    const [water, standing, safe] = await Promise.all([
      getImageData(plan.files.water), getImageData(plan.files.standing), getImageData(plan.files.safe)]);
    const minute = new Int32Array(water.width * water.height);
    for (let i = 0, p = 0; i < minute.length; i++, p += 4) {
      minute[i] = water.data[p + 3] === 0 ? -1 : water.data[p] * 256 + water.data[p + 1];
    }
    const canvas = document.createElement("canvas");
    canvas.width = water.width;
    canvas.height = water.height;
    plan.water = { minute, canvas, pixels: canvas.getContext("2d").createImageData(water.width, water.height), bounds: meta.water.bounds };
    const grid = new Uint8Array(standing.width * standing.height);
    for (let i = 0, p = 3; i < grid.length; i++, p += 4) grid[i] = standing.data[p] > 0 ? 1 : 0;
    plan.wet = { grid, width: standing.width, height: standing.height, bounds: meta.standing_water.bounds, data: standing };
    plan.safe = { data: safe, bounds: meta.safe_ground.bounds };
    return plan;
  }

  // A CAMF ellipse as a polygon ring.
  function ellipse(el, steps = 72) {
    const k = Math.cos((el.centre_lat * Math.PI) / 180);
    const az = (el.azimuth_deg_from_east * Math.PI) / 180;
    const ring = [];
    for (let i = 0; i <= steps; i++) {
      const a = (i / steps) * 2 * Math.PI;
      const x = el.semi_major_km * Math.cos(a), y = el.semi_minor_km * Math.sin(a);
      const ex = x * Math.cos(az) - y * Math.sin(az), ny = x * Math.sin(az) + y * Math.cos(az);
      ring.push([el.centre_lon + ex / (111.32 * k), el.centre_lat + ny / 111.32]);
    }
    return ring;
  }

  // Layers both clients draw the same way: land, safe ground, rivers, flood, roads, route.
  // Returns {setTime, setRoute, repaint}.
  function addPlanLayers(map, plan) {
    const v = cssVar;
    const img = (id, url, bounds) => {
      map.addSource(id, { type: "image", url, coordinates: corners(bounds) });
      map.addLayer({ id, type: "raster", source: id, paint: { "raster-fade-duration": 0, "raster-resampling": "nearest" } });
    };
    img("safe", Plan.tint(plan.safe.data, v("--way-ink"), 22), plan.safe.bounds);
    img("standing", Plan.tint(plan.wet.data, v("--river"), 255), plan.wet.bounds);
    plan.paintWater(0, v("--water-all"), v("--river"));
    map.addSource("water", { type: "canvas", canvas: plan.water.canvas, coordinates: corners(plan.water.bounds), animate: false });
    map.addLayer({ id: "water", type: "raster", source: "water", paint: { "raster-fade-duration": 0, "raster-resampling": "nearest" } });
    map.addSource("roads", { type: "geojson", data: plan.networkGeoJSON() });
    const line = { "line-cap": "butt", "line-join": "miter" };
    const width = ["interpolate", ["linear"], ["zoom"], 9, 0.4, 12, 1.2, 15, 3];
    map.addLayer({ id: "roads", type: "line", source: "roads", layout: line, paint: { "line-color": v("--road"), "line-width": width } });
    map.addLayer({ id: "roads-closed", type: "line", source: "roads", layout: line,
      paint: { "line-color": v("--act-ink"), "line-width": width, "line-dasharray": [2, 1.4] } });
    map.addSource("route", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    map.addLayer({ id: "route-casing", type: "line", source: "route", layout: { "line-cap": "square", "line-join": "round" },
      paint: { "line-color": v("--route-casing"), "line-width": 10 } });
    map.addLayer({ id: "route", type: "line", source: "route", layout: { "line-cap": "square", "line-join": "round" },
      paint: { "line-color": ["case", ["==", ["get", "out"], 1], v("--way-ink"), v("--ink")], "line-width": 6 } });

    // Roads. Before an event (t === null) nothing is closed: a road the flood will cut is
    // --road-later, a road that never floods is --road-never. During an event a closed road is a
    // red dash, a road that closes within soonS is --soon-ink, one that closes later --road-later.
    // Restyling the whole network sends it to the GeoJSON worker again, so it happens at most once
    // per 5-minute step, and never while the previous restyle is still being built: the latest
    // request waits for it (coalesced, not queued).
    function applyRoads(t, soonS) {
      const c = ["get", "c"];
      const now = t === null ? -1 : t;
      const closed = ["all", [">=", c, 0], ["<=", c, now]];
      map.setFilter("roads-closed", closed);
      map.setFilter("roads", ["!", closed]);
      map.setPaintProperty("roads", "line-color", t === null
        ? ["case", ["<", c, 0], v("--road-never"), v("--road-later")]
        : ["case", ["<", c, 0], v("--road-never"), ["<=", c, now + (soonS || 1800)], v("--soon-ink"), v("--road-later")]);
    }
    let roadKey = null, busy = 0, pending = null, guard = 0;
    function settle(run) {
      if (busy !== run) return;
      busy = 0;
      clearTimeout(guard);
      if (pending) { const p = pending; pending = null; roads(p.t, p.soonS, p.force); }
    }
    function roads(t, soonS, force) {
      const key = `${t === null ? -1 : Math.floor(t / 300)}|${soonS || 1800}`;
      if (!force && key === roadKey) return;
      if (busy) { pending = { t, soonS, force: force || (pending && pending.force) }; return; }
      roadKey = key;
      applyRoads(t, soonS);
      const run = busy = performance.now();
      // done when the map is idle, or (while the flood canvas keeps it busy) when the roads
      // tiles are built again after the next frame
      map.once("idle", () => settle(run));
      map.once("render", function poll() {
        if (busy !== run) return;
        if (map.isSourceLoaded("roads")) settle(run); else setTimeout(poll, 50);
      });
      guard = setTimeout(() => settle(run), 4000); // a map that does not draw (hidden tab)
    }

    let last = null;
    // force: restyle the roads now for exactly this t (e.g. when a replay pauses)
    function setTime(t, soonS, force) {
      roads(t, soonS, force);
      const minute = t === null ? -1 : Math.floor(t / 60);
      if (minute !== last) {
        last = minute;
        map.setLayoutProperty("water", "visibility", t === null ? "none" : "visible");
        if (t !== null) {
          // repaint the canvas, then let the map upload it once
          plan.paintWater(t, v("--water-all"), v("--river"));
          const src = map.getSource("water");
          src.play();
          map.once("render", () => src.pause());
          map.triggerRepaint();
        }
      }
    }
    let routeKey = "";
    function setRoute(coords, out) {
      // only when the route really changed: every setData sends the layer to the worker again
      const key = coords && coords.length > 1 ? `${out ? 1 : 0}|${coords.length}|${coords[0]}|${coords[coords.length - 1]}|${coords[coords.length >> 1]}` : "";
      if (key === routeKey) return;
      routeKey = key;
      map.getSource("route").setData({ type: "FeatureCollection", features: coords && coords.length > 1
        ? [{ type: "Feature", properties: { out: out ? 1 : 0 }, geometry: { type: "LineString", coordinates: coords } }] : [] });
    }
    function setNetwork() { map.getSource("roads").setData(plan.networkGeoJSON()); }
    return { setTime, setRoute, setNetwork };
  }

  global.BC = { esc, fmtDuration, fmtT, leftParts, initTheme, cssVar, blankStyle, corners, getJSON, getImageData,
    loadPlan, Plan, ellipse, addPlanLayers };
})(typeof window !== "undefined" ? window : globalThis);
