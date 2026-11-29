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
  // The console draws on an OpenStreetMap raster basemap, as the routing module's own page does.
  // "?tiles=0" leaves it out (tests, a venue without a network).
  function osmStyle(bg) {
    const style = blankStyle(bg);
    if (new URLSearchParams(global.location.search).get("tiles") === "0") return style;
    style.sources.osm = { type: "raster", tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], tileSize: 256, maxzoom: 19,
      attribution: "© OpenStreetMap contributors" };
    style.layers.push({ id: "osm", type: "raster", source: "osm" });
    return style;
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

  // Areas the operator draws on the console: polygons of four kinds.
  //   evac     evacuation point: routes end there when it can be reached
  //   blocked  nobody may enter (occupied ground, road works); people inside may still leave
  //   safe     dry ground the operator adds to the safe zone
  //   unsafe   ground the operator takes out of the safe zone
  // Kept in this browser, so the resident app on the same device routes with them.
  const OP_KEY = "bc.operator.v1";
  const OP_KINDS = ["evac", "blocked", "safe", "unsafe"];
  const operator = {
    load() {
      try {
        const list = JSON.parse(global.localStorage.getItem(OP_KEY) || "[]");
        return Array.isArray(list) ? list.map(normArea).filter(Boolean).map(stored) : [];
      } catch (e) { return []; }
    },
    save(list) { try { global.localStorage.setItem(OP_KEY, JSON.stringify(list.map(stored))); } catch (e) { /* private mode */ } },
    key: OP_KEY,
  };
  function circleRing(a, steps = 64) {
    const k = Math.cos((a.lat * Math.PI) / 180), ring = [];
    for (let i = 0; i <= steps; i++) {
      const t = (i / steps) * 2 * Math.PI;
      ring.push([a.lon + (a.r * Math.cos(t)) / (111320 * k), a.lat + (a.r * Math.sin(t)) / 111320]);
    }
    return ring;
  }
  const stored = (a) => ({ id: a.id, kind: a.kind, name: a.name, ring: a.ring });
  // An area as the engine uses it: its corners [lon, lat], their box, and a middle for the label.
  // An area saved by an earlier version as a circle becomes a polygon of 32 corners.
  function normArea(a) {
    if (!a || !OP_KINDS.includes(a.kind)) return null;
    const ok = (p) => Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]);
    let ring = Array.isArray(a.ring) ? a.ring.filter(ok).map((p) => [p[0], p[1]]) : [];
    if (ring.length < 3 && Number.isFinite(a.lat) && Number.isFinite(a.lon) && a.r > 0) ring = circleRing(a, 32).slice(0, -1);
    if (ring.length > 3 && ring[0][0] === ring[ring.length - 1][0] && ring[0][1] === ring[ring.length - 1][1]) ring.pop();
    if (ring.length < 3) return null;
    let w = Infinity, e = -Infinity, s = Infinity, n = -Infinity, cx = 0, cy = 0;
    for (const [x, y] of ring) { w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y); cx += x; cy += y; }
    return { id: a.id, kind: a.kind, name: a.name, ring, box: [w, s, e, n], lon: cx / ring.length, lat: cy / ring.length };
  }
  // point in polygon, by counting the edges a ray to the east crosses
  function inArea(a, lat, lon) {
    const b = a.box;
    if (lon < b[0] || lon > b[2] || lat < b[1] || lat > b[3]) return false;
    let inside = false;
    const r = a.ring;
    for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
      const xi = r[i][0], yi = r[i][1], xj = r[j][0], yj = r[j][1];
      if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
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
      this.wet = null;
      this.water = null;
      this.areas = [];          // operator areas
      this.noEntry = null;      // node -> 1 inside a blocked area
      this.evacOf = null;       // node -> index of its evacuation area + 1
      this.safeEff = this.n.safe; // safe and dry ground as routing targets, after the operator's changes
      this.dryEff = this.n.dry;
      this._worse = false;      // the operator closed or removed something: deadlines are checked again
      this._deadlines = new Map();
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
    closeOf(edge) { return this.e.close_s[edge]; }
    streetOf(node) { return this.streets[this.n.street[node]] || ""; }

    // ---------- operator areas ----------
    // Water reaches this road point in some scenario.
    floods(i) { return this.n.deadline[i] !== null || (this.n.water_depth[i] || 0) > 0; }
    setOperator(areas) {
      const n = this.n, count = this.count;
      this.areas = (areas || []).map(normArea).filter(Boolean).map((a) => ({ ...a, nodes: 0, usable: 0 }));
      this._deadlines.clear();
      const by = (kind) => this.areas.filter((a) => a.kind === kind);
      const blocked = by("blocked"), evac = by("evac"), add = by("safe"), cut = by("unsafe");
      this._worse = blocked.length > 0 || cut.length > 0;
      if (!this.areas.length) {
        this.noEntry = this.evacOf = null;
        this.safeEff = n.safe;
        this.dryEff = n.dry;
        return;
      }
      this.noEntry = blocked.length ? new Uint8Array(count) : null;
      this.evacOf = evac.length ? new Int32Array(count) : null;
      this.safeEff = new Uint8Array(count);
      this.dryEff = new Uint8Array(count);
      for (let i = 0; i < count; i++) {
        const lat = n.lat[i], lon = n.lon[i];
        let safe = n.safe[i] ? 1 : 0, dry = n.dry && n.dry[i] ? 1 : 0;
        // only ground the water never reaches can be safe or an evacuation point
        const usable = dry === 1 && !this.floods(i);
        for (const a of add) if (inArea(a, lat, lon)) { a.nodes++; if (usable) { a.usable++; safe = 1; } }
        for (const a of cut) if (inArea(a, lat, lon)) { a.nodes++; if (safe || dry) a.usable++; safe = 0; dry = 0; }
        let shut = false;
        for (const a of blocked) if (inArea(a, lat, lon)) { a.nodes++; a.usable++; shut = true; }
        if (shut) { this.noEntry[i] = 1; safe = 0; dry = 0; }
        for (let k = 0; k < evac.length; k++) {
          if (!inArea(evac[k], lat, lon)) continue;
          evac[k].nodes++;
          if (usable && !shut) { evac[k].usable++; if (!this.evacOf[i]) this.evacOf[i] = this.areas.indexOf(evac[k]) + 1; }
        }
        this.safeEff[i] = safe;
        this.dryEff[i] = dry;
      }
    }
    // Is any way out of the flood still open for a departure at this second?
    _outAt(i, t) {
      const target = this._target(this.search(i, t), i);
      return !!target && target.out;
    }
    // The departure deadline. It is the plan's, unless the operator closed ground or took safe
    // ground away: then the latest departure that still gets out is searched again on the plan's
    // road closures, the plan's margin is taken off, and the earlier of the two is shown.
    deadlineOf(i) {
      const planned = this.n.deadline[i];
      if (planned === null || !this._worse) return planned;
      if (this._deadlines.has(i)) return this._deadlines.get(i);
      const margin = this.meta.margin_s || 0;
      let out = planned;
      if (!this._outAt(i, planned + margin - 1)) {
        if (!this._outAt(i, 0)) out = 0;
        else {
          let lo = 0, hi = planned + margin;
          while (hi - lo > 1) { const mid = (lo + hi) / 2; if (this._outAt(i, mid)) lo = mid; else hi = mid; }
          out = Math.max(0, Math.min(planned, Math.floor(lo - margin)));
        }
      }
      this._deadlines.set(i, out);
      return out;
    }
    areasGeoJSON() {
      return { type: "FeatureCollection", features: this.areas.map((a) => ({ type: "Feature",
        properties: { kind: a.kind, id: a.id }, geometry: { type: "Polygon", coordinates: [a.ring.concat([a.ring[0]])] } })) };
    }
    // road pieces nobody may enter
    blockedGeoJSON() {
      const n = this.n, e = this.e, features = [];
      if (this.noEntry) {
        for (let i = 0; i < e.u.length; i++) {
          if (!this.noEntry[e.u[i]] && !this.noEntry[e.v[i]]) continue;
          features.push({ type: "Feature", properties: {},
            geometry: { type: "LineString", coordinates: [[n.lon[e.u[i]], n.lat[e.u[i]]], [n.lon[e.v[i]], n.lat[e.v[i]]]] } });
        }
      }
      return { type: "FeatureCollection", features };
    }

    // The route somebody still has at this moment: a fresh search over the roads not yet closed.
    search(start, departAt) {
      const count = this.count, adj = this.adj, travel = this.e.travel_s, shut = this.noEntry;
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
          if (shut && shut[v] && !shut[u]) continue; // a blocked area can be left, not entered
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
      // an evacuation point the operator set comes first, when it can still be reached
      const toEvac = nearest(this.evacOf);
      if (toEvac) return { ...toEvac, out: true, where: "evac", area: this.areas[this.evacOf[toEvac.node] - 1] };
      const toSafe = nearest(this.safeEff);
      if (toSafe) return { ...toSafe, out: true, where: "safe" };
      const toDry = nearest(this.dryEff);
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
        deadline: this.deadlineOf(i),
        planned: n.deadline[i],
        inBlocked: !!(this.noEntry && this.noEntry[i]),
        rangeLow: n.range_low[i],
        rangeHigh: n.range_high[i],
        depth: n.water_depth[i],
        zone: n.zone[i],
        path: [], edges: [], coords: [], target: null, bottleneck: null, via: "", names: [], lengthM: 0, travelS: 0,
      };
      if (this.safeEff[i]) return { ...base, kind: "safe" };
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
        destination: target.area ? target.area.name : this.streetOf(target.node),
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
      // a raster in Web Mercator has rows that are even in the projected y, not in latitude
      const y = w.mercator ? (v) => Math.log(Math.tan(Math.PI / 4 + (v * Math.PI) / 360)) : (v) => v;
      const row = Math.floor(((y(north) - y(lat)) / (y(north) - y(south))) * w.canvas.height);
      if (row < 0 || col < 0 || row >= w.canvas.height || col >= w.canvas.width) return null;
      const minute = w.minute[row * w.canvas.width + col];
      return minute < 0 ? null : minute * 60;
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
    // Safe ground as the plan has it, with the operator's changes: ground taken out is cleared,
    // ground added is painted where neither the flood nor a river ever is.
    paintSafe(hex, alpha) {
      const s = this.safe, d = s.data, w = d.width, h = d.height;
      const [r, g, b] = rgb(hex);
      if (!s.canvas) { s.canvas = document.createElement("canvas"); s.canvas.width = w; s.canvas.height = h; }
      const out = s.canvas.getContext("2d").createImageData(w, h);
      const [[south, west], [north, east]] = s.bounds;
      const add = this.areas.filter((a) => a.kind === "safe"), cut = this.areas.filter((a) => a.kind === "unsafe" || a.kind === "blocked");
      for (let row = 0, p = 0; row < h; row++) {
        const lat = north - ((row + 0.5) / h) * (north - south);
        for (let col = 0; col < w; col++, p += 4) {
          let on = d.data[p + 3] > 0;
          if (add.length || cut.length) {
            const lon = west + ((col + 0.5) / w) * (east - west);
            if (!on) for (const a of add) if (inArea(a, lat, lon) && this.arrivalS(lat, lon) === null && !this.isWet(lat, lon)) { on = true; break; }
            if (on) for (const a of cut) if (inArea(a, lat, lon)) { on = false; break; }
          }
          if (on) { out.data[p] = r; out.data[p + 1] = g; out.data[p + 2] = b; out.data[p + 3] = alpha; }
        }
      }
      s.canvas.getContext("2d").putImageData(out, 0, 0);
      return s.canvas;
    }
    // The flood at one moment: every pixel knows the minute its water arrives.
    paintWater(now, hexOld, hexFresh, alphaOld = 235, alphaFresh = 235) {
      const w = this.water;
      if (!w) return null;
      const [r1, g1, b1] = rgb(hexOld), [r2, g2, b2] = rgb(hexFresh);
      const nowMinute = now === null ? Infinity : now / 60;
      const px = w.pixels.data;
      for (let i = 0, p = 0; i < w.minute.length; i++, p += 4) {
        const minute = w.minute[i];
        if (minute < 0 || minute > nowMinute) { px[p + 3] = 0; continue; }
        const fresh = nowMinute - minute < 30; // the leading edge
        px[p] = fresh ? r2 : r1; px[p + 1] = fresh ? g2 : g1; px[p + 2] = fresh ? b2 : b1; px[p + 3] = fresh ? alphaFresh : alphaOld;
      }
      w.canvas.getContext("2d").putImageData(w.pixels, 0, 0);
      return w.canvas;
    }
  }

  // The arrival raster of a plan: every pixel holds the minute its water arrives.
  function setWater(plan, water, bounds, mercator) {
    const minute = new Int32Array(water.width * water.height);
    for (let i = 0, p = 0; i < minute.length; i++, p += 4) {
      minute[i] = water.data[p + 3] === 0 ? -1 : water.data[p] * 256 + water.data[p + 1];
    }
    const canvas = document.createElement("canvas");
    canvas.width = water.width;
    canvas.height = water.height;
    plan.water = { minute, canvas, pixels: canvas.getContext("2d").createImageData(water.width, water.height), bounds, mercator };
  }
  // The simplified plan of another dam: one file with the roads, and the arrival raster it was
  // built on. No raster of safe ground and none of rivers: the roads carry both.
  async function loadDamPlan(url, floodBase) {
    const file = await getJSON(url);
    const plan = new Plan(file.meta, file.index);
    plan.base = url;
    setWater(plan, await getImageData(`${floodBase}/${file.meta.water.file}`), file.meta.water.bounds, true);
    return plan;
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
    setWater(plan, water, meta.water.bounds, false);
    const grid = new Uint8Array(standing.width * standing.height);
    for (let i = 0, p = 3; i < grid.length; i++, p += 4) grid[i] = standing.data[p] > 0 ? 1 : 0;
    plan.wet = { grid, width: standing.width, height: standing.height, bounds: meta.standing_water.bounds, data: standing };
    plan.safe = { data: safe, bounds: meta.safe_ground.bounds };
    return plan;
  }

  // Layers both clients draw: safe ground, rivers, flood, roads, the operator's areas, route.
  // opts.routing: the look of the routing module's own page, for the console: an OpenStreetMap
  // basemap under the plan, blue water, roads coloured by the hours they have left.
  const ROUTING = {
    hours: [1, 3, 6, 12, 24],
    colours: ["#c0392b", "#e67e22", "#f1c40f", "#27ae60", "#1f9d8f", "#1f5fbf"],
    closed: "#3a3f46", water: "#1e6eff", fresh: "#78beff", safe: "#289650", route: "#111111", refuge: "#8e44ad",
    blocked: "#c0392b", evac: "#0b7a3b",
  };
  function addPlanLayers(map, plan, opts) {
    const v = cssVar;
    const routing = !!(opts && opts.routing);
    const img = (id, url, bounds) => {
      map.addSource(id, { type: "image", url, coordinates: corners(bounds) });
      map.addLayer({ id, type: "raster", source: id, paint: { "raster-fade-duration": 0, "raster-resampling": "nearest" } });
    };
    const canvas = (id, cv, bounds, opacity) => {
      map.addSource(id, { type: "canvas", canvas: cv, coordinates: corners(bounds), animate: false });
      map.addLayer({ id, type: "raster", source: id,
        paint: { "raster-fade-duration": 0, "raster-resampling": "nearest", "raster-opacity": opacity } });
    };
    // a canvas source uploads its picture only while it plays: one frame, then pause
    const refresh = (id) => {
      const src = map.getSource(id);
      src.play();
      map.once("render", () => src.pause());
      map.triggerRepaint();
    };
    const paintSafe = () => (routing ? plan.paintSafe(ROUTING.safe, 70) : plan.paintSafe(v("--way-ink"), 22));
    const paintWater = (t) => (routing
      ? plan.paintWater(t, ROUTING.water, ROUTING.fresh, 170, 230)
      : plan.paintWater(t, v("--water-all"), v("--river")));
    // opts.extent: before an event the whole flood of the plan stays on the map, pale
    const extent = !!(opts && opts.extent);
    if (plan.safe) canvas("safe", paintSafe(), plan.safe.bounds, 1);
    // Rivers and lakes: drawn by the page without a basemap. With opts.routing the basemap has
    // them, in its own blue, and the flood lies over it half transparent, as on the routing page.
    if (!routing && plan.wet) img("standing", Plan.tint(plan.wet.data, v("--river"), 255), plan.wet.bounds);
    paintWater(0);
    canvas("water", plan.water.canvas, plan.water.bounds, routing ? 0.55 : 1);
    map.addSource("roads", { type: "geojson", data: plan.networkGeoJSON() });
    const line = { "line-cap": "butt", "line-join": "miter" };
    const width = ["interpolate", ["linear"], ["zoom"], 9, 0.4, 12, 1.2, 15, 3];
    map.addLayer({ id: "roads", type: "line", source: "roads", layout: line, paint: { "line-color": v("--road"), "line-width": width } });
    map.addLayer({ id: "roads-closed", type: "line", source: "roads", layout: line, paint: routing
      ? { "line-color": ROUTING.closed, "line-width": width, "line-opacity": 0.6 }
      : { "line-color": v("--act-ink"), "line-width": width, "line-dasharray": [2, 1.4] } });

    // The operator's areas. Blocked: red wash, red dashes, its roads red. Evacuation point: a
    // green ring. Safe ground added or removed shows in the safe layer itself, with a thin edge.
    const red = routing ? ROUTING.blocked : v("--act-ink"), green = routing ? ROUTING.evac : v("--way-ink");
    const kind = (k) => ["==", ["get", "kind"], k];
    map.addSource("op-areas", { type: "geojson", data: plan.areasGeoJSON() });
    map.addSource("op-roads", { type: "geojson", data: plan.blockedGeoJSON() });
    map.addLayer({ id: "op-blocked-fill", type: "fill", source: "op-areas", filter: kind("blocked"), paint: { "fill-color": red, "fill-opacity": 0.16 } });
    map.addLayer({ id: "op-roads", type: "line", source: "op-roads", layout: line,
      paint: { "line-color": red, "line-width": ["interpolate", ["linear"], ["zoom"], 9, 1, 12, 2, 15, 4] } });
    map.addLayer({ id: "op-blocked", type: "line", source: "op-areas", filter: kind("blocked"),
      paint: { "line-color": red, "line-width": 2, "line-dasharray": [3, 2] } });
    map.addLayer({ id: "op-evac-fill", type: "fill", source: "op-areas", filter: kind("evac"), paint: { "fill-color": green, "fill-opacity": 0.1 } });
    map.addLayer({ id: "op-evac", type: "line", source: "op-areas", filter: kind("evac"), paint: { "line-color": green, "line-width": 3 } });
    map.addLayer({ id: "op-safe", type: "line", source: "op-areas", filter: kind("safe"), paint: { "line-color": green, "line-width": 1.5 } });
    map.addLayer({ id: "op-unsafe", type: "line", source: "op-areas", filter: kind("unsafe"),
      paint: { "line-color": routing ? ROUTING.closed : v("--ink-2"), "line-width": 1.5, "line-dasharray": [2, 2] } });

    map.addSource("route", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
    map.addLayer({ id: "route-casing", type: "line", source: "route", layout: { "line-cap": routing ? "round" : "square", "line-join": "round" },
      paint: { "line-color": v("--route-casing"), "line-width": routing ? 9 : 10 } });
    map.addLayer({ id: "route", type: "line", source: "route", layout: { "line-cap": routing ? "round" : "square", "line-join": "round" },
      paint: { "line-color": routing ? ["case", ["==", ["get", "out"], 1], ROUTING.route, ROUTING.refuge]
        : ["case", ["==", ["get", "out"], 1], v("--way-ink"), v("--ink")], "line-width": routing ? 5 : 6 } });

    // Roads. Before an event (t === null) nothing is closed: a road the flood will cut is
    // --road-later, a road that never floods is --road-never. During an event a closed road is a
    // red dash, a road that closes within soonS is --soon-ink, one that closes later --road-later.
    // With opts.routing only the roads that close are drawn (the basemap carries the rest), in
    // the colour of the hours they have left at the moment on the clock; a closed road is dark.
    // Restyling the whole network sends it to the GeoJSON worker again, so it happens at most once
    // per 5-minute step, and never while the previous restyle is still being built: the latest
    // request waits for it (coalesced, not queued).
    function applyRoads(t, soonS) {
      const c = ["get", "c"];
      const now = t === null ? -1 : t;
      const closed = ["all", [">=", c, 0], ["<=", c, now]];
      map.setFilter("roads-closed", closed);
      if (routing) {
        map.setFilter("roads", ["all", [">=", c, 0], [">", c, now]]);
        const step = ["step", ["-", c, now], ROUTING.colours[0]];
        ROUTING.hours.forEach((h, i) => step.push(h * 3600, ROUTING.colours[i + 1]));
        map.setPaintProperty("roads", "line-color", step);
        return;
      }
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
        map.setLayoutProperty("water", "visibility", t === null && !extent ? "none" : "visible");
        if (extent) map.setPaintProperty("water", "raster-opacity", t === null ? 0.3 : 1);
        if (t !== null || extent) {
          paintWater(t);
          refresh("water");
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
    // after plan.setOperator: the areas, their closed roads and the safe ground
    function setOperator() {
      map.getSource("op-areas").setData(plan.areasGeoJSON());
      map.getSource("op-roads").setData(plan.blockedGeoJSON());
      if (plan.safe) { paintSafe(); refresh("safe"); }
    }
    function setNetwork() { map.getSource("roads").setData(plan.networkGeoJSON()); }
    return { setTime, setRoute, setOperator, setNetwork };
  }

  global.BC = { esc, fmtDuration, fmtT, leftParts, initTheme, cssVar, blankStyle, osmStyle, corners, getJSON, getImageData,
    loadPlan, loadDamPlan, Plan, addPlanLayers, operator, circleRing, ROUTING };
})(typeof window !== "undefined" ? window : globalThis);
