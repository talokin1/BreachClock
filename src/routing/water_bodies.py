"""Rivers and lakes as a barrier nobody walks across.

The walk from a point somebody taps on the map to the nearest road has to go round water, and
"water" has to mean what the person sees on the map. Two earlier attempts were worse:

- the model's own permanent water is the channel it needs for the hydraulics, narrow and
  missing side branches;
- ESA WorldCover marks the Koshova branch at Kherson as sand and grass, not water.

So the barrier is built from OpenStreetMap, the same data the basemap draws: `natural=water`
areas and the lines of rivers, streams and canals, which are given a width because a line on
a map is still a river on the ground.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .closure import Grid

AREA_TAGS = {("natural", "water"), ("waterway", "riverbank"), ("landuse", "reservoir")}
LINE_WATERWAYS = {"river", "stream", "canal"}
#: Half widths for waterways mapped as a line. A line has no width of its own and the person
#: still cannot step over the river, so it is given one. Rivers are drawn at their banks in
#: this area, so the line is usually the centre of something already mapped as an area.
LINE_HALF_WIDTH_M = {"river": 15.0, "canal": 5.0, "stream": 2.0, "shore": 3.0}

#: The shoreline itself, burned as a thin line. A large river is a relation of a dozen open
#: ways, and those pieces do not always close into a ring, so the fill can be lost; the bank
#: never is. Crossing a river means crossing both of its banks, so a bank that cannot be
#: stepped over is enough to stop a straight line being drawn over the water, whatever the
#: fill does. Somebody standing on the bank is not trapped by it: the walk test skips the
#: water under their own feet.
SHORE = "shore"


def _is_water_area(tags) -> bool:
    return any((key, tags.get(key)) in AREA_TAGS for key in ("natural", "waterway", "landuse"))


def _relation_rings(element) -> list[tuple[list, list]]:
    """Rings of a multipolygon relation, as (outer, holes) in longitude and latitude.

    The Dnipro, like most large rivers, is not a closed way at all: it is a relation whose
    member ways are open pieces, with the islands as inner rings. Stitching the pieces is
    what `polygonize` does, and the holes have to survive, or Korabel island would be burned
    as water and nobody on it could reach a road.
    """
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union

    def rings(role):
        parts = [
            LineString([(float(p["lon"]), float(p["lat"])) for p in member["geometry"]])
            for member in element.get("members", [])
            if member.get("type") == "way"
            and len(member.get("geometry") or ()) >= 2
            and (member.get("role") or "outer") == role
        ]
        if not parts:
            return []
        return list(polygonize(unary_union(parts)))

    outers, inners = rings("outer"), rings("inner")
    out = []
    for outer in outers:
        holes = [
            list(hole.exterior.coords)
            for hole in inners
            if outer.contains(hole.representative_point())
        ]
        out.append((list(outer.exterior.coords), holes))
    # A relation with no usable outer ring gives nothing: better than burning a hole as water.
    return out


def load_osm_water(paths) -> tuple[list, list[tuple[list, str]]]:
    """Read water areas and waterway lines out of Overpass answers, in longitude and latitude.

    Each area is `(outer_ring, holes)`; a simple closed way has no holes.
    """
    areas: list[tuple[list, list]] = []
    lines: list[tuple[list, str]] = []
    for path in paths:
        text = Path(path).read_text()
        if not text.lstrip().startswith("{"):
            # Overpass answers a refusal in HTML. Saying which file and what it holds beats a
            # decoder error twenty frames down.
            first_line = text.strip().splitlines()[0] if text.strip() else "empty"
            raise ValueError(f"{Path(path).name} is not an Overpass answer: {first_line[:80]}")
        data = json.loads(text)
        nodes = {
            int(e["id"]): (float(e["lon"]), float(e["lat"]))
            for e in data.get("elements", [])
            if e.get("type") == "node" and "lon" in e
        }
        for element in data.get("elements", []):
            if element.get("type") == "relation" and _is_water_area(element.get("tags", {})):
                areas.extend(_relation_rings(element))
                # Every member way is also kept as a bank, so a river whose pieces do not
                # close into a ring still cannot be walked across.
                for member in element.get("members", []):
                    geometry = member.get("geometry") or ()
                    if member.get("type") == "way" and len(geometry) >= 2:
                        lines.append(
                            ([(float(q["lon"]), float(q["lat"])) for q in geometry], SHORE)
                        )
                continue
            if element.get("type") != "way":
                continue
            tags = element.get("tags", {})
            if element.get("geometry"):
                # `out geom;` carries the coordinates on the way itself. It is far lighter on
                # the Overpass servers than resolving every node, which is why some tiles are
                # fetched that way.
                points = [(float(p["lon"]), float(p["lat"])) for p in element["geometry"]]
            elif element.get("nodes"):
                points = [nodes[int(n)] for n in element["nodes"] if int(n) in nodes]
            else:
                continue
            if len(points) < 2:
                continue
            if _is_water_area(tags):
                if len(points) >= 4 and points[0] == points[-1]:
                    areas.append((points, []))
                lines.append((points, SHORE))
                continue
            if tags.get("waterway") in LINE_WATERWAYS:
                lines.append((points, tags["waterway"]))
    return areas, lines


def water_mask(
    areas,
    lines,
    grid: Grid,
    to_metres,
) -> np.ndarray:
    """Burn the water onto a grid. `to_metres` projects longitude and latitude arrays."""
    from rasterio.features import rasterize
    from rasterio.transform import from_origin
    from shapely.geometry import LineString, Polygon, mapping

    transform = from_origin(
        grid.x0 - grid.res_m / 2.0, grid.y0 + grid.res_m / 2.0, grid.res_m, grid.res_m
    )

    def projected(points):
        lon = np.array([p[0] for p in points])
        lat = np.array([p[1] for p in points])
        x, y, _, _ = to_metres(lon, lat)
        return list(zip(np.asarray(x).tolist(), np.asarray(y).tolist()))

    shapes = []
    for area in areas:
        ring, holes = area if isinstance(area, tuple) else (area, [])
        try:
            polygon = Polygon(projected(ring), [projected(hole) for hole in holes])
        except ValueError:
            continue
        if polygon.is_valid and not polygon.is_empty:
            shapes.append(mapping(polygon))
    for points, kind in lines:
        line = LineString(projected(points))
        if line.is_empty:
            continue
        shapes.append(mapping(line.buffer(LINE_HALF_WIDTH_M.get(kind, 5.0))))

    if not shapes:
        return np.zeros((grid.n_rows, grid.n_cols), dtype=bool)
    burned = rasterize(
        ((shape, 1) for shape in shapes),
        out_shape=(grid.n_rows, grid.n_cols),
        transform=transform,
        fill=0,
        all_touched=True,
        dtype="uint8",
    )
    return burned.astype(bool)
