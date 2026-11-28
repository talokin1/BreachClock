"""Tests for the safe zone (rule 2) and for field reports (rule 6)."""

from __future__ import annotations

import json

import numpy as np
import pytest

from routing.closure import Grid
from routing.reports import blocked_edges, is_actionable, load_reports
from routing.safe_zone import connected_to_edge, flood_envelope, grow, node_state, safe_cells

GRID = Grid(x0=50.0, y0=-50.0, res_m=100.0, n_rows=9, n_cols=9)


def test_envelope_is_the_union_over_scenarios():
    a = np.zeros((2, 2))
    a[0, 0] = 1.0
    b = np.zeros((2, 2))
    b[1, 1] = 0.2

    env = flood_envelope([a, b], wet_depth_m=0.15)
    assert env.tolist() == [[True, False], [False, True]]
    with pytest.raises(ValueError):
        flood_envelope([], 0.15)
    with pytest.raises(ValueError):
        flood_envelope([a], None)


def test_buffer_pushes_the_safe_zone_away_from_the_water():
    env = np.zeros((9, 9), dtype=bool)
    env[4, 4] = True

    touching = safe_cells(env, res_m=100.0, buffer_m=0.0, mainland_only=False)
    buffered = safe_cells(env, res_m=100.0, buffer_m=200.0, mainland_only=False)

    assert touching[4, 5] and not buffered[4, 5]
    assert buffered[0, 0]
    with pytest.raises(ValueError):
        safe_cells(env, 100.0, None)


def test_an_island_inside_the_flood_is_not_safe_ground():
    """The mainland rule: dry ground that water surrounds is not a safe zone."""
    env = np.zeros((9, 9), dtype=bool)
    env[2:7, 2:7] = True
    env[4, 4] = False  # a dry island in the middle

    assert safe_cells(env, 100.0, 0.0, mainland_only=False)[4, 4]
    assert not safe_cells(env, 100.0, 0.0, mainland_only=True)[4, 4]


def test_connected_to_edge_and_grow():
    mask = np.zeros((5, 5), dtype=bool)
    mask[0, 0] = True
    mask[2, 2] = True

    reached = connected_to_edge(mask)
    assert reached[0, 0] and not reached[2, 2]
    assert grow(mask, 1)[0, 1] and grow(mask, 1)[1, 2]


def test_node_state_flags_and_nodes_outside_the_domain():
    env = np.zeros((9, 9), dtype=bool)
    env[4, 0:5] = True
    safe = safe_cells(env, 100.0, 100.0, mainland_only=True)
    x = np.array([50.0, 850.0, 450.0, 100_000.0])
    y = np.array([-450.0, -450.0, -250.0, -450.0])

    state = node_state(GRID, x, y, env, safe, zone_c_buffer_m=200.0, res_m=100.0)

    assert state["flooded"][0] and not state["safe"][0]
    assert state["safe"][1]
    assert state["near_flood"][2] and not state["flooded"][2]
    assert state["safe"][3] and not state["inside_domain"][3]
    with pytest.raises(ValueError):
        node_state(GRID, x, y, env, safe, zone_c_buffer_m=None)


GENUINE = {
    "report_id": "r_ok",
    "edge_id": "a",
    "reported_at_s": 600.0,
    "osnma_status": "authenticated",
    "trust": "high",
    "confirmed_by_operator": True,
}


def test_a_confirmed_authenticated_report_is_applied():
    blocked, log = blocked_edges([GENUINE], {"a": 0})
    assert blocked == {0: 600.0}
    assert log[0]["applied"] is True


@pytest.mark.parametrize(
    "change, expected_reason",
    [
        ({"osnma_status": "failed"}, "signature"),
        ({"confirmed_by_operator": False}, "operator"),
        ({"trust": "low"}, "trust"),
        ({"trust": None}, "trust level"),
        ({"edge_id": None}, "which edge"),
        ({"edge_id": "missing"}, "not in the road graph"),
        ({"reported_at_s": None}, "reported_at_s"),
    ],
)
def test_a_report_that_must_not_change_the_plan(change, expected_reason):
    report = dict(GENUINE)
    report.update(change)
    if "reported_at_s" in change:
        report.pop("reported_at", None)

    blocked, log = blocked_edges([report], {"a": 0})
    assert blocked == {}
    assert expected_reason in log[0]["reason"]


def test_a_report_without_osnma_data_still_needs_trust():
    """`no_data` is not a rejection by itself: trust and the operator decide."""
    ok, _ = is_actionable({**GENUINE, "osnma_status": "no_data"})
    assert ok is True


def test_the_earliest_report_wins_for_the_same_edge():
    early = {**GENUINE, "report_id": "early", "reported_at_s": 100.0}
    blocked, _ = blocked_edges([GENUINE, early], {"a": 0})
    assert blocked == {0: 100.0}


def test_reports_are_read_from_the_contract_folder(tmp_path):
    (tmp_path / "r1.json").write_text(json.dumps(GENUINE))
    reports = load_reports(tmp_path)
    assert reports[0]["edge_id"] == "a"
