"""Tests of the Kakhovka hindcast helpers on synthetic places and rivers (labelled synthetic)."""
import geopandas as gpd
from shapely.geometry import LineString, Point

from damage.kakhovka import choose_controls, quadkey, right_bank

LINE = [[46.76, 33.37], [46.58, 32.40]]


def test_quadkey_matches_the_microsoft_tiles():
    # Bilozerka and Lvove fall in neighbouring zoom 9 tiles of the footprint dataset.
    assert quadkey(46.6308, 32.4454, 9) == "120321310"
    assert quadkey(46.7911, 33.1492, 9) == "120321311"


def test_right_bank_side_of_the_dnipro_line():
    assert right_bank(46.64, 32.61, LINE)        # Kherson
    assert right_bank(46.63, 32.445, LINE)       # Bilozerka
    assert not right_bank(46.62, 32.71, LINE)    # Oleshky, left bank
    assert not right_bank(46.52, 32.52, LINE)    # Hola Prystan, left bank


def test_controls_are_right_bank_villages_away_from_rivers():
    proto = {"event": {"utm_epsg": 32636},
             "settlements": {"A": [46.70, 32.80], "box_km": 3.0},
             "controls": {"box": [32.35, 46.55, 33.30, 46.95], "min_river_km": 5.0, "count": 2,
                          "right_bank_line": LINE}}
    places = gpd.GeoDataFrame(
        {"place": ["village", "village", "village", "suburb", "village"],
         "name": ["near river", "far right", "farther right", "suburb", "left bank"]},
        geometry=[Point(32.80, 46.69), Point(32.80, 46.80), Point(32.80, 46.88), Point(32.81, 46.80),
                  Point(32.90, 46.56)], crs=4326)
    river = gpd.GeoDataFrame(geometry=[LineString([(32.6, 46.65), (33.0, 46.68)])], crs=4326)
    c = choose_controls(places, river, proto)
    assert list(c) == ["control far right", "control farther right"]
