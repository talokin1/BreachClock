// Where the plan files live. The page that loads this engine sets window.PLAN_ROOT: the site
// reads its own packed copy, the development page reads data/plans directly.
const QUERY = new URLSearchParams(location.search);
const ROOT = QUERY.get("root") || window.PLAN_ROOT || "../../data/plans";
const DAM = QUERY.get("dam") || window.PLAN_DAM || "demo_synthetic";
// ?profile=walk opens the pedestrian plan (F-12): its own network, its own nodes.
const PROFILE = QUERY.get("profile") === "walk" ? "/walk" : "";
// A full plan keeps its map layers in a map/ folder; the packed copy on the site is flat.
const MAP_DIR = window.PLAN_FLAT ? "" : "/map";
const BASE = `${ROOT}/${DAM}${PROFILE}`;
//: The view the page was opened at, if the link carries one. Switching between the car and
//: the walk plan reloads the page and puts the view in the hash, so this is how the map comes
//: back to the same street instead of to the whole delta.
const OPENED = new URLSearchParams(location.hash.slice(1));
const OPENED_AT = OPENED.has("clat") && OPENED.has("clon")
  ? [Number(OPENED.get("clat")), Number(OPENED.get("clon")), Number(OPENED.get("zoom")) || 14]
  : null;

// Hours of life a road has left at the moment on the slider, and the colour for each band.
// Relative to the clock on purpose: an absolute scale made a 66 hour event look uniformly
// blue and nothing appeared to change as the water came.
const SCALE = [1, 3, 6, 12, 24];
const COLORS = ["#c0392b", "#e67e22", "#f1c40f", "#27ae60", "#1f9d8f", "#1f5fbf"];
const SCALE_TEXT = [
  "closes within the hour", "closes in 1 to 3 h", "closes in 3 to 6 h",
  "closes in 6 to 12 h", "closes in 12 to 24 h", "more than a day left",
];
const CLOSED = "#3a3f46";

let map = null, geographic = false, BREACH = null, TZ = null;
let INDEX = null, META = null, now = 0;
let roadsLayer = null, routeLayer = null, hereMarker = null;
// The walk from where somebody stands to the road the plan can answer for. Drawn dashed and
// kept apart from the route itself, because it is a different kind of thing: nothing in the
// plan knows about it, it is just the gap between a point on a map and the road network.
let approachLayer = null;
// Permanent water, as a grid the page can test a straight line against. Walking to the
// nearest road is only an answer if the walk does not cross a river or a lake, and the
// shortest line very often does.
let wetGrid = null, wetBounds = null, wetWidth = 0, wetHeight = 0;
// The water is one raster: every pixel carries the minute it floods, and the page recolours
// it as the clock moves. Sending a polygon layer per time step would be megabytes.
let waterPixels = null, waterCanvas = null, waterOverlay = null, waterMinute = null;
// The safe zone does not move with the clock, so it is one flat image laid under everything.
let safeOverlay = null;

const status = (text) => { document.getElementById("dam").textContent = text; };

// Where the map is looking right now, written the way the hash reads it back. Switching
// between the car and the walk plan reloads the page, and nobody wants to hunt for their
// own street again, so the view and the chosen place travel with the link.
function viewHash() {
  const hash = new URLSearchParams();
  hash.set("t", (now / 3600).toFixed(4).replace(/\.?0+$/, "") || "0");
  const centre = map.getCenter();
  hash.set("clat", centre.lat.toFixed(5));
  hash.set("clon", centre.lng.toFixed(5));
  hash.set("zoom", String(map.getZoom()));
  if (clickedAt) {
    hash.set("lat", clickedAt.lat.toFixed(5));
    hash.set("lon", clickedAt.lon.toFixed(5));
  }
  return `#${hash}`;
}

// By car or on foot: two plans, because the two have different networks and different
// speeds. Switching reloads the page, which is honest about what it costs: the other plan
// has to be fetched.
function drawModes(meta) {
  const holder = document.getElementById("modes");
  if (!holder) return;
  const alternatives = meta.modes || {};
  const current = meta.profile === "walk" ? "walk" : "car";
  const labels = { car: "by car", walk: "on foot" };
  const buttons = ["car", "walk"].filter((mode) => mode === current || alternatives[mode]);
  if (buttons.length < 2) { holder.parentElement.style.display = "none"; return; }

  holder.innerHTML = buttons.map((mode) =>
    `<button data-mode="${mode}" class="${mode === current ? "on" : ""}">${labels[mode]}</button>`).join("");
  holder.addEventListener("click", (e) => {
    const button = e.target.closest("button");
    if (!button || button.dataset.mode === current) return;
    const query = new URLSearchParams(location.search);
    query.set("dam", alternatives[button.dataset.mode]);
    location.href = `${location.pathname}?${query}${viewHash()}`;
  });
  document.getElementById("mode-note").textContent = current === "walk"
    ? `Footpaths and tracks included, ${meta.walking_speed_kmh} km/h, and water is deeper than a person can pass sooner than a car.`
    : "Roads a car can use, at the speeds in the plan.";
}

function describe(meta) {
  const onFoot = meta.profile === "walk";
  status(
    `${meta.dam_id || DAM} · ${onFoot ? "on foot at " + meta.walking_speed_kmh + " km/h" : "by car"}`
    + ` · ${(meta.scenarios || []).length} scenarios · margin ${Math.round((meta.margin_s ?? 0) / 60)} min`
  );
}

// Inside the plan every time is seconds from the breach. A wall clock is only shown when the
// plan says when the breach happened, so the page never invents an hour.
const offset = (s) => {
  if (s === null || s === undefined || Number.isNaN(s)) return "no limit";
  const sign = s < 0 ? "-" : "+", t = Math.abs(Math.round(s));
  return `T${sign}${Math.floor(t / 3600)}:${String(Math.floor((t % 3600) / 60)).padStart(2, "0")}`;
};
const local = (s) => {
  if (s === null || s === undefined || Number.isNaN(s) || !BREACH) return "";
  const opts = { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false };
  if (TZ) opts.timeZone = TZ;
  return new Date(BREACH.getTime() + s * 1000).toLocaleString("en-GB", opts).replace(",", "");
};
const when = (s) => (BREACH ? `${local(s)} (${offset(s)})` : offset(s));
const minutes = (s) => `${Math.floor(Math.abs(s) / 60)} min`;

const colourFor = (t) => {
  if (t === null || t === undefined) return COLORS[COLORS.length - 1];
  if (t <= now) return CLOSED;                       // already taken by the water
  const left = (t - now) / 3600;
  for (let i = 0; i < SCALE.length; i++) if (left <= SCALE[i]) return COLORS[i];
  return COLORS[COLORS.length - 1];
};

async function load(name) {
  status(`loading ${name}…`);
  // Never from the browser cache. A plan is rebuilt as a set, and half a stale set is worse
  // than a slow load: the page then draws one plan's roads against another plan's water.
  const r = await fetch(`${BASE}${MAP_DIR}/${name}`, { cache: "no-store" });
  if (!r.ok) throw new Error(`${name}: ${r.status}`);
  return r.json();
}

// How many nodes the plan holds. Counted from the coordinates, which every copy of a plan
// carries: the packed copy on the site drops the arrays the page never reads.
const nodeCount = () => INDEX.nodes.lat.length;

// Adjacency in compressed form, built once from the flat edge arrays. Both directions: the
// plan ignores one way streets during an evacuation, and the search has to match it.
let ADJ = null;

function buildAdjacency() {
  const e = INDEX.edges, count = nodeCount();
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
  ADJ = { start, to, edge, travel: e.travel_s, close: e.close_s };
}

// The route someone still has at this very moment. It is a fresh search, not the plan's
// tree: once the water has taken a district the way out is a different one, and that is the
// whole point of moving the slider.
function searchFrom(start, departAt) {
  const count = nodeCount();
  const arrive = new Float64Array(count).fill(Infinity);
  const prev = new Int32Array(count).fill(-1);
  const prevEdge = new Int32Array(count).fill(-1);
  arrive[start] = departAt;

  // Binary heap of (time, node). Plain arrays: this runs on every slider move.
  const heapTime = [departAt], heapNode = [start];
  const push = (t, v) => {
    heapTime.push(t); heapNode.push(v);
    let i = heapTime.length - 1;
    while (i > 0) {
      const parent = (i - 1) >> 1;
      if (heapTime[parent] <= heapTime[i]) break;
      [heapTime[parent], heapTime[i]] = [heapTime[i], heapTime[parent]];
      [heapNode[parent], heapNode[i]] = [heapNode[i], heapNode[parent]];
      i = parent;
    }
  };
  const pop = () => {
    const topTime = heapTime[0], topNode = heapNode[0];
    const lastTime = heapTime.pop(), lastNode = heapNode.pop();
    if (heapTime.length) {
      heapTime[0] = lastTime; heapNode[0] = lastNode;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1, r = l + 1;
        let small = i;
        if (l < heapTime.length && heapTime[l] < heapTime[small]) small = l;
        if (r < heapTime.length && heapTime[r] < heapTime[small]) small = r;
        if (small === i) break;
        [heapTime[small], heapTime[i]] = [heapTime[i], heapTime[small]];
        [heapNode[small], heapNode[i]] = [heapNode[i], heapNode[small]];
        i = small;
      }
    }
    return [topTime, topNode];
  };

  while (heapTime.length) {
    const [t, u] = pop();
    if (t > arrive[u]) continue;
    for (let k = ADJ.start[u]; k < ADJ.start[u + 1]; k++) {
      const e = ADJ.edge[k];
      const closes = ADJ.close[e];
      // Rule 3 of the specification: you have to enter the edge before it closes.
      if (closes !== null && t >= closes) continue;
      const next = t + ADJ.travel[e];
      const v = ADJ.to[k];
      if (next < arrive[v]) { arrive[v] = next; prev[v] = u; prevEdge[v] = e; push(next, v); }
    }
  }
  return { arrive, prev, prevEdge };
}

function pathTo(search, target) {
  const path = [];
  let cur = target;
  while (cur >= 0) { path.push(cur); cur = search.prev[cur]; }
  return path.reverse();
}

// Where this search says to go: out of the flood if that is still possible, otherwise the
// driest ground it can still reach. Two limits on that second answer. It has to be drier than
// where the person already stands, by at least ten centimetres, or the walk buys nothing. And
// it has to be shallow enough to stand in: the plan carries that number, and without it no
// fallback is offered at all, because guessing it would send people into water over their
// heads.
const DRIER_BY_M = 0.1;

function chooseTarget(search, from) {
  const n = INDEX.nodes;
  // Three answers in order, the same order the plan uses. The safe zone first: it sits a
  // buffer beyond the water and is where somebody should end up. Then dry ground connected to
  // the outside, which is still getting out, just not as far. Only then high ground, which is
  // an island and not an escape at all.
  const nearest = (fits) => {
    let best = -1, bestTime = Infinity;
    for (let i = 0; i < n.safe.length; i++) {
      if (fits(i) && search.arrive[i] < bestTime) { bestTime = search.arrive[i]; best = i; }
    }
    return best < 0 ? null : { node: best, arrive: bestTime };
  };

  const toSafe = nearest((i) => n.safe[i]);
  if (toSafe) return { ...toSafe, out: true, kind: "safe" };
  const toDry = nearest((i) => (n.dry ? n.dry[i] : 0));
  if (toDry) return { ...toDry, out: true, kind: "dry" };

  const here = n.water_depth[from] === null ? 0 : n.water_depth[from];
  const standable = META.refuge_max_depth_m;
  if (standable === null || standable === undefined) return null;
  let best = -1, bestDepth = Infinity, bestTime = Infinity;
  for (let i = 0; i < n.safe.length; i++) {
    if (i === from || !Number.isFinite(search.arrive[i])) continue;
    const depth = n.water_depth[i] === null ? 0 : n.water_depth[i];
    if (depth > standable) continue;          // over the head: not a refuge at any distance
    if (depth > here - DRIER_BY_M) continue;  // no drier than here: not worth the walk
    if (depth < bestDepth || (depth === bestDepth && search.arrive[i] < bestTime)) {
      bestDepth = depth; bestTime = search.arrive[i]; best = i;
    }
  }
  return best < 0 ? null : { node: best, out: false, arrive: bestTime, depth: bestDepth };
}

// The nearest road somebody can actually walk to: the closest one whose straight line does
// not cross a river or a lake. The shortest line is often across the water, and on a map
// that reads as a route.
function nearest(lat, lon, candidates = 60) {
  const n = INDEX.nodes;
  const k = Math.cos((lat * Math.PI) / 180);
  const closest = [];
  for (let i = 0; i < n.lat.length; i++) {
    const dx = (n.lon[i] - lon) * k, dy = n.lat[i] - lat;
    closest.push([dx * dx + dy * dy, i]);
  }
  closest.sort((a, b) => a[0] - b[0]);

  const metresOf = (d) => Math.round(Math.sqrt(d) * 111320);
  for (let rank = 0; rank < Math.min(candidates, closest.length); rank++) {
    const [distance, index] = closest[rank];
    if (!crossesWater(lat, lon, n.lat[index], n.lon[index])) {
      return { index, metres: metresOf(distance), acrossWater: false, skipped: rank };
    }
  }
  // Everything nearby is across water: say so rather than drawing a line over a river.
  const [distance, index] = closest[0];
  return { index, metres: metresOf(distance), acrossWater: true, skipped: 0 };
}

function drawRoute(path, colour) {
  const n = INDEX.nodes;
  if (routeLayer) map.removeLayer(routeLayer);
  routeLayer = L.polyline(path.map((i) => [n.lat[i], n.lon[i]]),
    { color: colour, weight: 5, opacity: 0.9 }).addTo(map);
}

// What to say for one place at the moment the slider shows.
function answer(i) {
  const n = INDEX.nodes, s = INDEX.streets;
  const street = s[n.street[i]] || "unnamed road";
  const holder = document.getElementById("card-holder");
  document.getElementById("hint").style.display = "none";

  if (routeLayer) { map.removeLayer(routeLayer); routeLayer = null; }

  if (n.safe[i]) {
    holder.innerHTML = `<div class="card safe"><div class="big">safe ground</div>
      <div class="via">Water does not reach ${street} in any scenario.</div></div>`;
    details(i, null, null);
    return;
  }

  // The route that is still left at this moment, searched again over the roads the water has
  // not taken yet. Move the slider and it changes, which is the point.
  const search = searchFrom(i, now);
  const target = chooseTarget(search, i);
  const deadline = n.deadline[i];
  const path = target ? pathTo(search, target.node) : [];

  // The road on this route that the water takes first, by name.
  let bottleneck = null, bottleneckName = "";
  for (let k = 1; k < path.length; k++) {
    const e = search.prevEdge[path[k]];
    const closes = INDEX.edges.close_s[e];
    if (closes !== null && (bottleneck === null || closes < bottleneck)) {
      bottleneck = closes;
      bottleneckName = s[INDEX.edges.street[e]] || "an unnamed road";
    }
  }
  // A railway embankment in the route is worth saying out loud: it stays dry, and it is a
  // railway, with no footing between the sleepers and no deck on the bridges.
  const onRails = path.slice(1).some((node) => (INDEX.edges.rail || [])[search.prevEdge[node]]);
  const viaName = (() => {
    for (let k = path.length - 1; k >= 1; k--) {
      const name = s[INDEX.edges.street[search.prevEdge[path[k]]]];
      if (name) return name;
    }
    return "";
  })();

  let cls = "", html = "";
  if (target && target.out) {
    const drive = minutes(target.arrive - now);
    const left = deadline !== null && deadline > now ? minutes(deadline - now) : null;
    cls = left ? "" : "late";
    const where = target.kind === "safe"
      ? "out at " + when(target.arrive)
      : "on dry ground at " + when(target.arrive) + ", short of the safe zone";
    html = `<div class="big">${left ? "leave by " + when(deadline) : "leave now, it is the last chance"}</div>
      <div class="via">via ${viaName || "the route drawn on the map"} ·
        ${drive} on the road · ${where}</div>
      <div class="why">${left ? "You have " + left + " left. " : "Past the planned deadline, this route still works, but barely. "}
        ${bottleneck === null ? "Nothing on this route closes."
          : "First to close on it: " + bottleneckName + " at " + when(bottleneck) + "."}
        ${onRails ? " Part of this route is a railway embankment: it stays above the water, and"
          + " it is a live railway, with no footing between the sleepers and no deck on the bridges." : ""}</div>`;
  } else if (target) {
    cls = "refuge";
    const depth = target.depth === null || target.depth === undefined
      ? "" : `, water there up to ${target.depth.toFixed(1)} m`;
    html = `<div class="big">no way out any more</div>
      <div class="via">Go to ${s[n.street[target.node]] || "the high ground drawn on the map"}${depth} ·
        ${minutes(target.arrive - now)} away · there by ${when(target.arrive)}</div>
      <div class="why">Every road out of the flood is closed at this moment${
        deadline === null ? "" : ". The way out of " + street + " closed at " + when(deadline)}.
        ${bottleneck === null ? "" : "On this route " + bottleneckName + " closes at " + when(bottleneck) + "."}
        ${onRails ? " Part of the way there is a railway embankment: above the water, but a live"
          + " railway, with no footing between the sleepers." : ""}</div>`;
  } else if (n.is_refuge[i]) {
    cls = "refuge";
    html = `<div class="big">stay here</div>
      <div class="via">This is the highest ground the roads still reach${
        n.water_depth[i] === null ? "" : `, water up to ${n.water_depth[i].toFixed(1)} m`}.</div>
      <div class="why">No road from here leads anywhere drier.</div>`;
  } else {
    cls = "late";
    html = `<div class="big">nowhere to go</div>
      <div class="via">Every road out of ${street} is already under water at this moment.</div>
      <div class="why">The highest floor of the building is the only answer this plan can give${
        n.water_depth[i] === null ? "" : `. Water here reaches ${n.water_depth[i].toFixed(1)} m`}.</div>`;
  }

  holder.innerHTML = `<div class="card ${cls}">${html}</div>`;
  if (path.length > 1) drawRoute(path, target.out ? "#111" : "#8e44ad");
  details(i, target, path);
}

function details(i, target, path) {
  const n = INDEX.nodes, s = INDEX.streets;
  const onFootMinutes = Math.max(1, Math.round(snappedMetres / ((META.walking_speed_kmh || 5) * 1000 / 60)));
  const where = clickedAt
    ? `${clickedAt.lat.toFixed(5)}, ${clickedAt.lon.toFixed(5)}`
      + (acrossWater
          ? ` · the nearest road is ${snappedMetres} m away across water, so there is no walk to it`
          : snappedMetres > 5
            ? ` · ${snappedMetres} m to the road, about ${onFootMinutes} min on foot`
            : " · on the road")
    : "-";
  const zoneName = [
    "outside the zones",
    "A · water comes, a road out is open",
    "B1 · cut off, high ground in reach",
    "B2 · cut off, nothing in reach",
    "C · dry, but the flood is next door",
    "B · cut off",
  ];
  document.getElementById("details").innerHTML = `
    <tr><td class="k">you clicked</td><td>${where}</td></tr>
    <tr><td class="k">street</td><td>${s[n.street[i]] || "unnamed"}</td></tr>
    <tr><td class="k">zone</td><td>${zoneName[n.zone[i]]}</td></tr>
    <tr><td class="k">planned deadline</td><td>${n.deadline[i] === null ? "no limit" : when(n.deadline[i])}</td></tr>
    <tr><td class="k">across scenarios</td><td>${
      n.range_low[i] === null ? "-"
        : `${offset(n.range_low[i])} … ${n.range_high[i] === null ? "never" : offset(n.range_high[i])}`}</td></tr>
    <tr><td class="k">water here</td><td>${n.water_depth[i] === null ? "-" : n.water_depth[i].toFixed(1) + " m"}</td></tr>
    <tr><td class="k">route now</td><td>${
      !path || path.length < 2 ? "none" : `${path.length - 1} segments, ${target.out ? "out of the flood" : "to high ground"}`}</td></tr>`;
}

let selected = -1;
// Where the person actually clicked, as opposed to the road node the plan answers for. Worth
// showing: the two are rarely the same point, and the distance between them is the honest
// margin of the answer.
let clickedAt = null, snappedMetres = 0, acrossWater = false;

function onMapClick(e) {
  const hit = nearest(e.latlng.lat, e.latlng.lng);
  if (hit.index < 0) return;
  selected = hit.index;
  clickedAt = { lat: e.latlng.lat, lon: e.latlng.lng };
  snappedMetres = hit.metres;
  acrossWater = Boolean(hit.acrossWater);

  if (approachLayer) { map.removeLayer(approachLayer); approachLayer = null; }
  const n = INDEX.nodes;
  if (hit.metres > 5 && !hit.acrossWater) {
    const speed = (META.walking_speed_kmh || 5) * 1000 / 60;   // metres per minute
    approachLayer = L.polyline(
      [[e.latlng.lat, e.latlng.lng], [n.lat[hit.index], n.lon[hit.index]]],
      { color: "#5d6677", weight: 3, dashArray: "2 6", opacity: 0.9 },
    ).addTo(map).bindTooltip(
      `${hit.metres} m to the road, about ${Math.max(1, Math.round(hit.metres / speed))} min on foot`
      + (hit.skipped ? ", going round the water" : "")
    );
  }
  if (hereMarker) map.removeLayer(hereMarker);
  // The coordinates stay hidden until somebody points at the pin. Opened by default they
  // cover the very streets the person is trying to look at.
  hereMarker = L.marker([n.lat[selected], n.lon[selected]]).addTo(map)
    .bindTooltip(
      `${e.latlng.lat.toFixed(5)}, ${e.latlng.lng.toFixed(5)}`
      + ` · nearest road ${hit.metres} m away`
    );
  answer(selected);
}

function setTime(seconds) {
  now = seconds;
  document.getElementById("clock-offset").textContent = offset(now);
  document.getElementById("clock-local").textContent = BREACH ? local(now) : "";
  if (roadsLayer) roadsLayer.setStyle((f) => styleRoad(f));
  paintWater();
  if (selected >= 0) answer(selected);
}

async function prepareWater(meta) {
  if (!meta.water) return;
  const image = new Image();
  image.crossOrigin = "anonymous";
  await new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = () => reject(new Error("water.png"));
    image.src = `${BASE}${MAP_DIR}/${meta.water.file}`;
  });
  const source = document.createElement("canvas");
  source.width = image.width;
  source.height = image.height;
  source.getContext("2d").drawImage(image, 0, 0);
  const data = source.getContext("2d").getImageData(0, 0, image.width, image.height);

  // Decode once: minute = R * 256 + G, alpha 0 where the water never arrives.
  waterMinute = new Int32Array(image.width * image.height);
  for (let i = 0, p = 0; i < waterMinute.length; i++, p += 4) {
    waterMinute[i] = data.data[p + 3] === 0 ? -1 : data.data[p] * 256 + data.data[p + 1];
  }
  waterCanvas = document.createElement("canvas");
  waterCanvas.width = image.width;
  waterCanvas.height = image.height;
  waterPixels = waterCanvas.getContext("2d").createImageData(image.width, image.height);
  waterOverlay = L.imageOverlay(source.toDataURL(), meta.water.bounds,
    { opacity: 0.55, interactive: false, pane: "waterPane" });
}

async function prepareStandingWater(meta) {
  if (!meta.standing_water) return;
  const image = new Image();
  image.crossOrigin = "anonymous";
  await new Promise((resolve, reject) => {
    image.onload = resolve;
    image.onerror = () => reject(new Error(meta.standing_water.file));
    image.src = `${BASE}${MAP_DIR}/${meta.standing_water.file}`;
  });
  const canvas = document.createElement("canvas");
  canvas.width = image.width;
  canvas.height = image.height;
  canvas.getContext("2d").drawImage(image, 0, 0);
  const data = canvas.getContext("2d").getImageData(0, 0, image.width, image.height).data;
  wetGrid = new Uint8Array(image.width * image.height);
  for (let i = 0, p = 3; i < wetGrid.length; i++, p += 4) wetGrid[i] = data[p] > 0 ? 1 : 0;
  wetWidth = image.width;
  wetHeight = image.height;
  wetBounds = meta.standing_water.bounds;   // [[south, west], [north, east]]
}

function isWet(lat, lon) {
  if (!wetGrid) return false;
  const [[south, west], [north, east]] = wetBounds;
  const col = Math.floor(((lon - west) / (east - west)) * wetWidth);
  const row = Math.floor(((north - lat) / (north - south)) * wetHeight);
  if (row < 0 || col < 0 || row >= wetHeight || col >= wetWidth) return false;
  return wetGrid[row * wetWidth + col] === 1;
}

// Does the straight walk from one point to another cross standing water? Sampled every few
// tens of metres, which is finer than the grid the water is drawn on.
function crossesWater(fromLat, fromLon, toLat, toLon) {
  if (!wetGrid) return false;
  const metres = Math.hypot((toLon - fromLon) * Math.cos((fromLat * Math.PI) / 180), toLat - fromLat) * 111320;
  // Every 10 m: the water grid is drawn at 20 m, and a bank burned onto it is one cell wide,
  // so a coarser step could step straight over a river and call it dry land.
  const steps = Math.max(2, Math.ceil(metres / 10));
  const wetAt = (t) => isWet(fromLat + (toLat - fromLat) * t, fromLon + (toLon - fromLon) * t);
  // Somebody can tap a quay, a bridge or the shoreline itself, and the water grid is coarse
  // enough to call that cell water. Their own cell must not rule out every road, so the
  // leading wet samples are skipped and the test starts where they first stand on dry land.
  let start = 0;
  while (start <= steps && wetAt(start / steps)) start++;
  for (let i = start; i <= steps; i++) {
    if (wetAt(i / steps)) return true;
  }
  return false;
}

function paintWater() {
  if (!waterMinute || !waterOverlay) return;
  const nowMinute = now / 60;
  const px = waterPixels.data;
  for (let i = 0, p = 0; i < waterMinute.length; i++, p += 4) {
    const minute = waterMinute[i];
    if (minute < 0 || minute > nowMinute) { px[p + 3] = 0; continue; }
    // The leading edge is brighter: water that arrived within the last half hour.
    const fresh = nowMinute - minute < 30;
    px[p] = fresh ? 120 : 30;
    px[p + 1] = fresh ? 190 : 110;
    px[p + 2] = 255;
    px[p + 3] = fresh ? 230 : 170;
  }
  const ctx = waterCanvas.getContext("2d");
  ctx.putImageData(waterPixels, 0, 0);
  waterOverlay.setUrl(waterCanvas.toDataURL());
}

const styleRoad = (feature) => {
  const t = feature.properties.t_close_s ?? null;
  const closed = t !== null && t <= now;
  return { color: colourFor(t), weight: closed ? 2 : 3, opacity: closed ? 0.55 : 0.9 };
};

(async () => {
  META = await load("map.json");
  geographic = META.crs !== "local_m";
  if (META.breach_time) { BREACH = new Date(META.breach_time); TZ = META.tz || null; }

  // Tens of thousands of features: canvas, not one SVG element each.
  map = geographic
    ? L.map("map", { zoomControl: true, preferCanvas: true })
    : L.map("map", { crs: L.CRS.Simple, minZoom: -6, zoomControl: true, preferCanvas: true });
  if (geographic) {
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
  }
  // Before any layer, because a Leaflet map with no centre and zoom throws on the first one
  // added to it. Without this the page died the moment it was opened at a remembered view,
  // which is every time somebody switches between the car and the walk plan.
  if (OPENED_AT && geographic) map.setView([OPENED_AT[0], OPENED_AT[1]], OPENED_AT[2]);
  // Tiles sit at 200 and the roads at 400, so the two rasters go in between: safe ground
  // under the water, both under every line the plan draws.
  map.createPane("safePane").style.zIndex = 350;
  map.createPane("waterPane").style.zIndex = 360;
  if (META.synthetic) {
    document.getElementById("synthetic").innerHTML =
      `<div class="tag">${META.label || "SYNTHETIC DATA"}</div>`
      + `<div class="sub">${META.osm
        ? "The streets are real OpenStreetMap data. The water is made up, so no time here is a forecast."
        : "Generated domain for development. No number here describes a real place."}</div>`;
  }
  document.getElementById("attrib").textContent = META.attribution || "";
  document.getElementById("legend").innerHTML =
    COLORS.map((colour, i) => `<div class="sw" style="background:${colour}"></div>`
      + `<div>${SCALE_TEXT[i]}</div>`).join("")
    + `<div class="sw" style="background:${CLOSED}"></div><div>already closed at this moment</div>`
    + '<div class="sw" style="background:#1ebeff"></div><div>water arriving now</div>'
    + '<div class="sw" style="background:#1e6ebe"></div><div>water already there</div>'
    + '<div class="sw" style="background:#8e44ad"></div><div>high ground, and the way to it</div>'
    + '<div class="sw" style="background:rgba(40,150,80,.35)"></div>'
    + `<div>safe ground${META.safe_ground ? " (" + META.safe_ground.rule + ")" : ""}</div>`
    + '<div class="sw" style="background:#27ae60"></div><div>zone C · the water does not reach here, stay ready</div>'
    + '<div class="sw" style="background:#f1c40f"></div><div>zone A · water comes, a road out is open: leave by the deadline</div>'
    + '<div class="sw" style="background:#e67e22"></div><div>zone B1 · no way out, high ground still in reach</div>'
    + '<div class="sw" style="background:#c0392b"></div><div>zone B2 · no way out and nothing in reach</div>';

  if (META.safe_ground) {
    safeOverlay = L.imageOverlay(`${BASE}${MAP_DIR}/${META.safe_ground.file}`,
      META.safe_ground.bounds, { opacity: 1, interactive: false, pane: "safePane" });
  }

  try {
    await prepareStandingWater(META);
  } catch (error) {
    console.warn("no standing water layer:", error.message);
  }

  const roads = await load("roads.geojson");
  INDEX = await load("index.json");
  buildAdjacency();
  status("drawing…");

  roadsLayer = L.geoJSON(roads, { style: styleRoad });
  try {
    await prepareWater(META);
  } catch (e) {
    console.warn("no water layer:", e.message);
  }
  // High ground is a patch of land, not a road node: one marker per piece of dry ground the
  // flood surrounds, placed on its highest interior cell.
  const islands = await load("islands.geojson").catch(() => ({ type: "FeatureCollection", features: [] }));
  const refugeLayer = L.geoJSON(islands, {
    pointToLayer: (f, latlng) => L.circleMarker(latlng, {
      radius: 7, color: "#fff", weight: 2, fillColor: "#8e44ad", fillOpacity: 1,
    }).bindTooltip(
      `high ground · ${f.properties.area_ha} ha`
      + (f.properties.elevation_m === null || f.properties.elevation_m === undefined
          ? "" : ` · ${f.properties.elevation_m} m above sea level`)
    ),
  });

  let zones = { type: "FeatureCollection", features: [] };
  if (((META.zones_crs || "") === "EPSG:4326") === geographic) {
    const r = await fetch(`${BASE}/zones.geojson`).catch(() => null);
    if (r && r.ok) zones = await r.json();
  }
  // Colour follows the danger, not the instruction. Green is where the water does not come,
  // then yellow, orange and red as the way out disappears. Zone A used to be green, which read
  // as "safe" on a place the water reaches.
  const zoneColours = {
    C: "#27ae60", A: "#f1c40f", B1: "#e67e22", B2: "#c0392b", B: "#c0392b",
  };
  const zoneLayer = L.geoJSON(zones, {
    style: (f) => ({ color: zoneColours[f.properties.zone_class] || "#888", weight: 1, fillOpacity: 0.1 }),
  });

  const counts = document.getElementById("zone-counts");
  if (counts && zones.features.length) {
    const byClass = {};
    zones.features.forEach((f) => { byClass[f.properties.zone_class] = f.properties.n_nodes; });
    counts.textContent = "In this plan: "
      + ["A", "B1", "B2", "C", "B"].filter((k) => byClass[k])
        .map((k) => `${byClass[k]} road nodes in ${k}`).join(", ") + ".";
  }

  const toggles = { "l-roads": roadsLayer, "l-refuges": refugeLayer, "l-zones": zoneLayer };
  if (safeOverlay) toggles["l-safe"] = safeOverlay; else document.getElementById("l-safe").disabled = true;
  if (waterOverlay) toggles["l-water"] = waterOverlay; else document.getElementById("l-water").disabled = true;
  Object.entries(toggles).forEach(([id, layer]) => {
    const box = document.getElementById(id);
    if (box.checked) layer.addTo(map);
    box.addEventListener("change", () => (box.checked ? layer.addTo(map) : map.removeLayer(layer)));
  });

  // A link that already says where to look keeps that view; the map was put there as soon as
  // it was created, because a Leaflet map with no view refuses every layer added to it.
  if (!(OPENED_AT && geographic)) {
    const bounds = roadsLayer.getBounds();
    map.fitBounds(bounds.isValid() ? bounds : L.geoJSON(islands).getBounds(), { padding: [20, 20] });
  }
  map.on("click", onMapClick);

  // The slider runs to the last road closure, rounded up to the hour.
  const lastClosure = Math.max(
    roads.features.reduce((m, f) => Math.max(m, f.properties.t_close_s || 0), 3600),
    (META.water?.max_minute || 0) * 60);
  const slider = document.getElementById("time");
  const span = Math.ceil(lastClosure / 3600) * 3600;
  slider.max = span;
  slider.addEventListener("input", () => setTime(Number(slider.value)));

  // The interesting hours are the first ones, but the water runs for days, so the slider is
  // long. Jumps make it usable without turning the scale into something non linear.
  const jumps = [0, 2, 6, 12, 24, 48].filter((h) => h * 3600 <= span).concat([span / 3600]);
  document.getElementById("jumps").innerHTML = [...new Set(jumps)]
    .map((h) => `<button data-h="${h}">T+${Math.round(h)}h</button>`).join("");
  document.getElementById("jumps").addEventListener("click", (e) => {
    const h = e.target.dataset.h;
    if (h === undefined) return;
    slider.value = Math.round(Number(h) * 3600);
    setTime(Number(slider.value));
  });

  try {
    const r = await fetch(`${BASE}${MAP_DIR}/streets.json`);
    if (r.ok) {
      const rows = await r.json();
      document.getElementById("streets").innerHTML = rows.slice(0, 8).map((row) =>
        `<tr><td>${row.street}</td><td style="text-align:right">${offset(row.deadline_s)}</td></tr>`).join("");
    }
  } catch (e) { /* the streets table is optional */ }

  // The page can be opened at a moment and a place: #t=10&lon=32.7151&lat=46.6296 . That is
  // how the step buttons walk a visitor through the cases, and they can do it again without
  // reloading, so the map keeps what it has already loaded.
  window.applyHash = () => {
    const hash = new URLSearchParams(location.hash.slice(1));
    const atHour = Number(hash.get("t"));
    setTime(hash.has("t") && Number.isFinite(atHour)
      ? Math.min(atHour * 3600, Number(slider.max)) : 0);
    slider.value = now;
    const zoom = Number(hash.get("zoom")) || 14;
    const centre = hash.has("clat") && hash.has("clon")
      ? [Number(hash.get("clat")), Number(hash.get("clon"))] : null;
    if (hash.has("lon") && hash.has("lat")) {
      const point = { lat: Number(hash.get("lat")), lng: Number(hash.get("lon")) };
      onMapClick({ latlng: point });
      map.setView(centre || [point.lat, point.lng], zoom);
    } else if (centre) {
      map.setView(centre, zoom);
      selected = -1;
      clickedAt = null;
      if (hereMarker) { map.removeLayer(hereMarker); hereMarker = null; }
      if (approachLayer) { map.removeLayer(approachLayer); approachLayer = null; }
      if (routeLayer) { map.removeLayer(routeLayer); routeLayer = null; }
    } else {
      // Back to the start: no place chosen, so no card and no line left on the map.
      selected = -1;
      clickedAt = null;
      if (hereMarker) { map.removeLayer(hereMarker); hereMarker = null; }
      if (approachLayer) { map.removeLayer(approachLayer); approachLayer = null; }
      if (routeLayer) { map.removeLayer(routeLayer); routeLayer = null; }
      document.getElementById("card-holder").innerHTML = "";
      document.getElementById("details").innerHTML = "";
      document.getElementById("hint").style.display = "";
    }
  };
  window.applyHash();
  drawModes(META);
  describe(META);
})().catch((e) => {
  status(`cannot load ${BASE}: ${e.message}`);
  // The message names what actually broke. The old text always blamed the file being opened
  // directly, which sent people looking in the wrong place when a layer was simply missing.
  console.error(e);
  document.getElementById("synthetic").innerHTML =
    `<div class="sub">The plan did not load: ${e.message}. If the plan was rebuilt while this `
    + 'page was open, reload it. If the page was opened as a file rather than over http, serve '
    + 'the repository root, for example "python -m http.server 8000", and open it from there.</div>';
});
