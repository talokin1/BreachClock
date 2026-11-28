// Example places for the demo, all from the Kakhovka plan. Each one is a point and a moment
// (seconds from the breach). Nothing here is computed: the card for a place always comes
// from the plan. `kind` is what the plan answers there and is checked by the tests.
// Open one with "?case=<id>" in the resident app or in the console.

window.BC_CASES = [
  { id: "oleshky", place: "Oleshky, Richna St", title: "23 minutes left",
    note: "The road out closes 16 minutes after the deadline. The water is already at the street.",
    lat: 46.62956, lon: 32.71511, t: 34500, kind: "leave" },
  { id: "kherson", place: "Kherson, Dorofieieva St", title: "45 minutes, 3.9 km to drive",
    note: "A long way out over the Ostrivske highway, which closes 21 minutes after the deadline.",
    lat: 46.62083, lon: 32.57374, t: 42836, kind: "leave" },
  { id: "upriver", place: "Left bank upriver, Naberezhna St", title: "First to go, 15 minutes left",
    note: "Under seven hours after the breach. Later the water here is more than 5 m deep.",
    lat: 46.70508, lon: 32.82383, t: 24322, kind: "leave" },
  { id: "port", place: "Kherson, Mykhailivska St", title: "Half an hour, 20 hours in",
    note: "Near the port the water comes late. The plan still gives a deadline to the minute.",
    lat: 46.62705, lon: 32.60857, t: 72349, kind: "leave" },
  { id: "hola", place: "Hola Prystan, Hoholia St", title: "Two hours left, a day later",
    note: "Downstream the deadline comes more than a day after the breach.",
    lat: 46.52384, lon: 32.52109, t: 88100, kind: "leave" },
  { id: "last", place: "Oleshky, Richna St", title: "Past the deadline, last chance",
    note: "The same street 7 minutes after its deadline. One road is still open, for a few minutes.",
    lat: 46.62956, lon: 32.71511, t: 36300, kind: "last" },
  { id: "cutoff", place: "Oleshky, Richna St", title: "Cut off: go up",
    note: "The same street an hour later. Every road out is under water.",
    lat: 46.62956, lon: 32.71511, t: 40000, kind: "nowhere" },
  { id: "highground", place: "Oleshky, B. Khmelnytskoho St", title: "No way out: go to high ground",
    note: "35 hours in. No road leads out, but drier ground is 200 m away.",
    lat: 46.61598, lon: 32.70297, t: 126457, kind: "refuge" },
  { id: "dry", place: "Oleshky, Pershotravneva St", title: "Dry street next to the flood",
    note: "One block from the water. It does not flood in any scenario: stay ready.",
    lat: 46.62871, lon: 32.71605, t: 34500, kind: "dry" },
  { id: "safe", place: "Kherson, Svobody Square", title: "Safe ground",
    note: "The upper town was not flooded. The app says to stay and keep the roads free.",
    lat: 46.63969, lon: 32.6149, t: 34500, kind: "safe" },
];
