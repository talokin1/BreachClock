"""The real-roads path: an OpenStreetMap extract in, a plan and map layers out."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from routing.demo_real_roads import main


def tiny_extract(path):
    """A few streets in the shape the OpenStreetMap API returns."""
    nodes, elements = {}, []
    for i in range(12):
        nodes[i + 1] = (32.70 + 0.002 * i, 46.60 + 0.001 * i)
    for i, (lon, lat) in nodes.items():
        elements.append({"type": "node", "id": i, "lon": lon, "lat": lat})
    elements += [
        {"type": "way", "id": 100, "nodes": [1, 2, 3, 4, 5],
         "tags": {"highway": "residential", "name": "Nyzhnia Street"}},
        {"type": "way", "id": 101, "nodes": [5, 6, 7, 8],
         "tags": {"highway": "tertiary", "name": "Parkova Street"}},
        {"type": "way", "id": 102, "nodes": [8, 9, 10, 11, 12],
         "tags": {"highway": "trunk", "name": "Ostrivske highway"}},
        {"type": "way", "id": 103, "nodes": [3, 9], "tags": {"highway": "service"}},
    ]
    path.write_text(json.dumps({"elements": elements}))
    return path


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("real_roads")
    osm = tiny_extract(tmp / "tiny.json")
    out = tmp / "plan"
    # A small front, so part of the town stays dry and there is somewhere to evacuate to.
    scenarios = {
        "syn_near": {"front_speed_ms": 1.0, "reach_m": 1000.0},
        "syn_far": {"front_speed_ms": 0.6, "reach_m": 1100.0},
    }
    return main(osm, out_root=out, scenarios=scenarios), out


def test_the_graph_comes_from_the_extract(run):
    summary, _ = run
    assert summary["osm"]["edges"] == 12  # the yard road counts for a car too, split per segment
    assert summary["osm"]["utm_zone"] == 36
    assert "OpenStreetMap contributors" in summary["osm"]["attribution"]


def test_the_plan_and_the_map_are_written(run):
    summary, out = run
    for name in ("edges.parquet", "nodes.parquet", "streets.csv", "plan_meta.json"):
        assert (out / name).exists(), name
    for name in ("roads.geojson", "deadlines.geojson", "routes.geojson", "map.json"):
        assert (out / "map" / name).exists(), name


def test_the_map_is_geographic_so_it_can_sit_on_a_basemap(run):
    _, out = run
    meta = json.loads((out / "map" / "map.json").read_text())
    roads = json.loads((out / "map" / "roads.geojson").read_text())

    assert meta["crs"] == "EPSG:4326"
    lon, lat = roads["features"][0]["geometry"]["coordinates"][0]
    assert 32.0 < lon < 33.0 and 46.0 < lat < 47.0


def test_the_water_is_labelled_synthetic_everywhere(run):
    summary, out = run
    meta = json.loads((out / "plan_meta.json").read_text())
    map_meta = json.loads((out / "map" / "map.json").read_text())

    assert meta["synthetic"] is True and map_meta["synthetic"] is True
    assert "SYNTHETIC water" in meta["note"]
    assert "not a flood forecast" in meta["note"].lower()
    assert "SYNTHETIC" in map_meta["label"]
    assert summary["dam_id"].endswith("_real_roads_synthetic_water")


def test_streets_keep_their_real_names(run):
    _, out = run
    streets = pd.read_csv(out / "streets.csv")
    assert len(streets) > 0
    assert set(streets["street"]) <= {"Nyzhnia Street", "Parkova Street", "Ostrivske highway"}
    assert streets["deadline_s"].is_monotonic_increasing


def test_nodes_nearest_the_water_lose_their_road_first(run):
    _, out = run
    nodes = pd.read_parquet(out / "nodes.parquet")
    at_risk = nodes[nodes["deadline_s"].notna()]

    assert len(at_risk) > 0
    assert at_risk["via"].str.len().gt(0).any()
    assert (at_risk["deadline_s"] >= 0).all()


def test_bridges_from_osm_tags_are_kept_open(tmp_path):
    """A road tagged as a bridge is assumed to keep its deck above the water."""
    nodes = {i + 1: (32.70 + 0.002 * i, 46.60 + 0.001 * i) for i in range(6)}
    elements = [{"type": "node", "id": i, "lon": lon, "lat": lat} for i, (lon, lat) in nodes.items()]
    elements += [
        {"type": "way", "id": 200, "nodes": [1, 2, 3],
         "tags": {"highway": "secondary", "name": "Crossing", "bridge": "yes"}},
        {"type": "way", "id": 201, "nodes": [3, 4, 5, 6],
         "tags": {"highway": "residential", "name": "Beside the water"}},
    ]
    osm = tmp_path / "bridge.json"
    osm.write_text(json.dumps({"elements": elements}))

    summary = main(
        osm,
        out_root=tmp_path / "plan",
        scenarios={"s": {"front_speed_ms": 1.0, "reach_m": 1000.0}},
    )
    edges = pd.read_parquet(tmp_path / "plan" / "edges.parquet")
    bridges = edges[edges["bridge"]]

    assert summary["bridge_edges_kept_open"] == len(bridges) == 2
    assert bridges["t_close_s"].isna().all()


def test_zone_polygons_come_out_in_lon_lat(run):
    """The plan computes zones in metres and projects them back, so a map can draw them."""
    _, out = run
    zones = json.loads((out / "zones.geojson").read_text())
    meta = json.loads((out / "plan_meta.json").read_text())
    map_meta = json.loads((out / "map" / "map.json").read_text())

    assert meta["zones_crs"] == "EPSG:4326" == map_meta["zones_crs"]
    assert meta["zone_cell_m"] == 100.0
    def first_point(coords):
        # A zone is a polygon or a multipolygon, so dig down to the first pair of numbers.
        while not isinstance(coords[0], (int, float)):
            coords = coords[0]
        return coords

    assert zones["features"]
    for feature in zones["features"]:
        lon, lat = first_point(feature["geometry"]["coordinates"])
        assert 32.0 < lon < 33.0 and 46.0 < lat < 47.0
        assert feature["properties"]["crs"] == "EPSG:4326"
