"""Rivers and lakes as a barrier the walk to the road has to go round."""

from __future__ import annotations

import json

import numpy as np
import pytest

from routing.closure import Grid, refine
from routing.water_bodies import load_osm_water, water_mask

# A metric grid, so the test can speak in metres rather than degrees.
GRID = Grid(x0=0.0, y0=0.0, res_m=20.0, n_rows=20, n_cols=20)
FLAT = lambda lon, lat: (np.asarray(lon) * 1.0, np.asarray(lat) * 1.0, 36, True)  # noqa: E731


def overpass(path, ways):
    nodes, elements = {}, []
    for way in ways:
        for node_id, (x, y) in way["points"].items():
            nodes[node_id] = (x, y)
    elements += [{"type": "node", "id": i, "lon": x, "lat": y} for i, (x, y) in nodes.items()]
    for way in ways:
        elements.append({
            "type": "way", "id": way["id"], "nodes": list(way["points"]), "tags": way["tags"],
        })
    path.write_text(json.dumps({"elements": elements}))
    return path


def test_a_lake_is_read_as_an_area_and_burned_onto_the_grid(tmp_path):
    lake = {
        "id": 1,
        "tags": {"natural": "water", "name": "Lake"},
        "points": {1: (100.0, -100.0), 2: (300.0, -100.0), 3: (300.0, -300.0),
                   4: (100.0, -300.0), 5: (100.0, -100.0)},
    }
    areas, lines = load_osm_water([overpass(tmp_path / "w.json", [lake])])

    # The bank is kept as a line of its own: a river whose pieces do not close into a
    # ring would otherwise leave no barrier at all.
    assert len(areas) == 1 and [kind for _, kind in lines] == ["shore"]
    mask = water_mask(areas, lines, GRID, FLAT)
    assert mask[10, 10]       # inside the lake
    assert not mask[1, 1]     # well outside it


def test_a_river_drawn_as_a_line_is_given_a_width(tmp_path):
    """A line has no width, and a person still cannot step over the river."""
    river = {
        "id": 2,
        "tags": {"waterway": "river", "name": "River"},
        "points": {1: (0.0, -200.0), 2: (400.0, -200.0)},
    }
    areas, lines = load_osm_water([overpass(tmp_path / "w.json", [river])])

    assert areas == [] and len(lines) == 1
    mask = water_mask(areas, lines, GRID, FLAT)
    assert mask[10, 5]        # on the line
    assert not mask[17, 5]    # far from it


def test_a_stream_is_narrower_than_a_river(tmp_path):
    def mask_for(kind):
        way = {"id": 3, "tags": {"waterway": kind},
               "points": {1: (0.0, -200.0), 2: (400.0, -200.0)}}
        areas, lines = load_osm_water([overpass(tmp_path / f"{kind}.json", [way])])
        return water_mask(areas, lines, GRID, FLAT)

    assert mask_for("river").sum() > mask_for("stream").sum()


def test_things_that_are_not_water_are_ignored(tmp_path):
    road = {"id": 4, "tags": {"highway": "residential"},
            "points": {1: (0.0, -100.0), 2: (400.0, -100.0)}}
    areas, lines = load_osm_water([overpass(tmp_path / "w.json", [road])])

    assert areas == [] and lines == []
    assert not water_mask(areas, lines, GRID, FLAT).any()


def test_refining_a_grid_keeps_the_extent():
    coarse = Grid(x0=50.0, y0=-50.0, res_m=100.0, n_rows=4, n_cols=6)
    fine = refine(coarse, 5)

    assert fine.res_m == pytest.approx(20.0)
    assert (fine.n_rows, fine.n_cols) == (20, 30)
    # Same outer edge, left and top.
    assert fine.x0 - fine.res_m / 2 == pytest.approx(coarse.x0 - coarse.res_m / 2)
    assert fine.y0 + fine.res_m / 2 == pytest.approx(coarse.y0 + coarse.res_m / 2)


def test_a_refusal_from_overpass_is_named_for_what_it_is(tmp_path):
    """Overpass answers a refusal in HTML, and that has to be said plainly."""
    broken = tmp_path / "water_tile.json"
    broken.write_text("# 502 Gateway Timeout\nThis Overpass API server is at capacity.")

    with pytest.raises(ValueError, match="not an Overpass answer"):
        load_osm_water([broken])


def test_load_osm_water_reads_out_geom(tmp_path):
    """`out geom;` is lighter on the Overpass servers, so some tiles come back that way."""
    answer = {
        "elements": [
            {
                "type": "way",
                "id": 1,
                "tags": {"natural": "water"},
                "geometry": [
                    {"lon": 32.0, "lat": 46.0},
                    {"lon": 32.1, "lat": 46.0},
                    {"lon": 32.1, "lat": 46.1},
                    {"lon": 32.0, "lat": 46.0},
                ],
            },
            {
                "type": "way",
                "id": 2,
                "tags": {"waterway": "river"},
                "geometry": [{"lon": 32.2, "lat": 46.0}, {"lon": 32.3, "lat": 46.05}],
            },
        ]
    }
    path = tmp_path / "water.json"
    path.write_text(json.dumps(answer))
    areas, lines = load_osm_water([path])
    assert len(areas) == 1
    assert sorted(kind for _, kind in lines) == ["river", "shore"]
