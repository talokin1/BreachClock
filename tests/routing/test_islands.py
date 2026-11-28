"""Dry ground the flood surrounds, and the point that marks it on the map."""

from __future__ import annotations

import numpy as np
import pytest

from routing.closure import Grid
from routing.islands import find_islands, island_mask, islands_geojson

GRID = Grid(x0=0.0, y0=0.0, res_m=100.0, n_rows=12, n_cols=12)


def flooded_with(patches):
    """Everything under water except the given rectangles, with dry land along the top edge."""
    envelope = np.ones((12, 12), dtype=bool)
    envelope[0, :] = False  # the mainland, which touches the edge of the domain
    for r0, r1, c0, c1 in patches:
        envelope[r0:r1, c0:c1] = False
    return envelope


def test_a_patch_the_water_surrounds_is_an_island_and_the_shore_is_not():
    envelope = flooded_with([(4, 8, 4, 8)])

    mask = island_mask(envelope)

    assert mask[5, 5] and mask[4, 4]
    assert not mask[0, 0]  # the mainland strip is not an island
    assert not mask[9, 9]  # under water


def test_a_single_dry_cell_is_not_offered_as_high_ground():
    """On a 100 m grid one dry cell is as likely to be the grid as an island."""
    envelope = flooded_with([(5, 6, 5, 6)])

    assert island_mask(envelope)[5, 5]
    assert find_islands(envelope, GRID) == []
    # Asked for every patch, it is there: the filter is a choice, not a limit of the search.
    assert len(find_islands(envelope, GRID, require_interior=False)) == 1


def test_the_marker_sits_on_the_highest_interior_cell():
    envelope = flooded_with([(4, 9, 4, 9)])
    elevation = np.zeros((12, 12))
    elevation[7, 7] = 12.0   # a mound, inside
    elevation[4, 4] = 99.0   # higher, but on the shore of the island

    island = find_islands(envelope, GRID, elevation)[0]

    assert (island.row, island.col) == (7, 7)
    assert island.elevation_m == pytest.approx(12.0)
    assert island.cells == 25
    assert island.area_m2 == pytest.approx(25 * 100 * 100)


def test_without_terrain_the_marker_goes_to_the_middle():
    envelope = flooded_with([(3, 8, 3, 8)])

    island = find_islands(envelope, GRID)[0]

    assert 4 <= island.row <= 6 and 4 <= island.col <= 6


def test_islands_come_back_largest_first_and_as_points():
    envelope = flooded_with([(2, 5, 2, 5), (7, 11, 6, 11)])

    islands = find_islands(envelope, GRID)
    layer = islands_geojson(islands, lambda x, y: (x / 100_000.0 + 32.0, y / 100_000.0 + 46.0))

    assert [i.cells for i in islands] == [20, 9]
    assert [f["properties"]["island_id"] for f in layer["features"]] == ["island_1", "island_2"]
    assert layer["features"][0]["properties"]["area_ha"] == pytest.approx(20.0)
    assert layer["features"][0]["geometry"]["type"] == "Point"
    lon, lat = layer["features"][0]["geometry"]["coordinates"]
    assert 31.0 < lon < 33.0 and 45.0 < lat < 47.0


def test_an_island_that_touches_the_edge_of_the_domain_is_mainland():
    """Beyond the edge the model says nothing, so ground that reaches it is not cut off."""
    envelope = np.ones((12, 12), dtype=bool)
    envelope[0, :] = False
    envelope[0:5, 0:5] = False  # a patch hanging off the mainland

    assert not island_mask(envelope).any()
