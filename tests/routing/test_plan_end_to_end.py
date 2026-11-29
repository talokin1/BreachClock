"""End-to-end test of the routing module on the SYNTHETIC demo domain.

It runs the same path as the map: depth snapshots, closure per edge, deadlines per node,
zones, ranking and the files of section 6.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from routing.demo import main


@pytest.fixture(scope="module")
def plan_dir(tmp_path_factory):
    out = tmp_path_factory.mktemp("plan")
    summary = main(out_root=out)
    return out, summary


def test_contract_files_are_written(plan_dir):
    out, _ = plan_dir
    for name in ("edges.parquet", "nodes.parquet", "zones.geojson", "ranking.csv", "plan_meta.json"):
        assert (out / name).exists(), name


def test_metadata_marks_the_run_as_synthetic(plan_dir):
    out, _ = plan_dir
    meta = json.loads((out / "plan_meta.json").read_text())
    assert meta["synthetic"] is True
    assert meta["config_hash"] and meta["code_commit"]


def test_edges_and_nodes_carry_the_contract_fields(plan_dir):
    out, _ = plan_dir
    edges = pd.read_parquet(out / "edges.parquet")
    nodes = pd.read_parquet(out / "nodes.parquet")

    for column in ("edge_id", "u", "v", "length_m", "travel_time_s", "t_close_s", "t_close_by_scenario"):
        assert column in edges.columns, column
    for column in ("node_id", "safe", "deadline_s", "deadline_range_s", "route_edges", "first_closing_edge", "zone_id"):
        assert column in nodes.columns, column

    # A road that never closes and a point water never reaches are missing values, not big numbers.
    assert edges["t_close_s"].max() < 1e7
    assert nodes.loc[nodes["safe"], "deadline_s"].isna().all()


def test_every_flooded_node_gets_a_deadline_a_route_and_a_bottleneck(plan_dir):
    out, _ = plan_dir
    nodes = pd.read_parquet(out / "nodes.parquet")
    at_risk = nodes[nodes["deadline_s"].notna()]

    assert len(at_risk) > 0
    assert at_risk["route_edges"].map(len).min() >= 1
    assert at_risk["first_closing_edge"].notna().all()
    assert at_risk["zone_id"].eq("zone_A").all()


def test_deadline_is_not_later_than_the_bottleneck_closure(plan_dir):
    """AC-05.2 on the full synthetic plan, not only on a toy graph."""
    out, _ = plan_dir
    edges = pd.read_parquet(out / "edges.parquet").set_index("edge_id")
    nodes = pd.read_parquet(out / "nodes.parquet")

    for row in nodes[nodes["deadline_s"].notna()].itertuples(index=False):
        for edge_id in row.route_edges:
            closure = edges.loc[edge_id, "t_close_s"]
            if pd.notna(closure):
                assert row.deadline_s <= closure + 1e-6


def test_deadline_is_inside_the_scenario_range(plan_dir):
    """AC-05.3 on the full plan: the ensemble deadline equals the earliest of the range."""
    out, _ = plan_dir
    nodes = pd.read_parquet(out / "nodes.parquet")
    at_risk = nodes[nodes["deadline_s"].notna()]
    low = at_risk["deadline_range_s"].map(lambda r: r[0])
    high = at_risk["deadline_range_s"].map(lambda r: r[1])

    assert np.allclose(at_risk["deadline_s"].to_numpy(dtype=float), low.to_numpy(dtype=float))
    assert (low <= high.fillna(np.inf)).all()


def test_map_layers_match_the_plan(plan_dir):
    out, summary = plan_dir
    roads = json.loads((out / "map" / "roads.geojson").read_text())
    routes = json.loads((out / "map" / "routes.geojson").read_text())
    meta = json.loads((out / "map" / "map.json").read_text())

    assert len(roads["features"]) == summary["edges"]
    assert meta["synthetic"] is True and meta["crs"] == "local_m"
    exported = {f["properties"]["node_id"] for f in routes["features"]}
    assert set(meta["examples"]) | {meta["card_node"]} == exported
    for feature in routes["features"]:
        assert len(feature["geometry"]["coordinates"]) >= 2


def test_ranking_is_ordered_and_labelled_synthetic(plan_dir):
    """The ranking carries both numbers: AC-05.6 counts by water arrival, F-09 by deadline."""
    out, _ = plan_dir
    ranking = pd.read_csv(out / "ranking.csv")

    assert list(ranking["rank"]) == sorted(ranking["rank"])
    assert ranking["people_deadline_before_threshold"].is_monotonic_decreasing
    assert "people_water_before_threshold" in ranking.columns
    assert (ranking["people_deadline_before_threshold"] <= ranking["population_total"]).all()
    assert ranking["settlement"].str.contains("SYNTHETIC").all()


def test_streets_and_report_log_are_written(plan_dir):
    """A deadline per street, and a log that says why each report did or did not count."""
    out, summary = plan_dir
    streets = pd.read_csv(out / "streets.csv")
    log = json.loads((out / "reports_log.json").read_text())

    assert len(streets) == summary["streets_with_deadline"] > 0
    assert streets["deadline_s"].is_monotonic_increasing
    assert (streets["deadline_earliest_s"] <= streets["deadline_s"]).all()
    assert (streets["deadline_s"] <= streets["deadline_latest_s"]).all()

    applied = [e for e in log if e["applied"]]
    rejected = [e for e in log if not e["applied"]]
    assert len(applied) == 1 and len(rejected) == 1
    assert "signature" in rejected[0]["reason"]
    assert summary["card"]["spoofed_report_applied"] is False


def test_the_card_has_a_street_a_wall_clock_and_moves_after_a_report(plan_dir):
    """What the resident sees: leave by, via which street, and the effect of a report."""
    _, summary = plan_dir
    card = summary["card"]

    assert card["street"]
    assert card["before_report"]["via"]
    assert card["before_report"]["leave_by_offset"].startswith("T+")
    assert ":" in card["before_report"]["leave_by_local"]
    # A confirmed report closes a road on the route, so the deadline can only move earlier.
    assert card["after_confirmed_report"]["leave_by_offset"] <= card["before_report"]["leave_by_offset"]


def test_nodes_carry_the_street_and_the_via_road(plan_dir):
    out, _ = plan_dir
    nodes = pd.read_parquet(out / "nodes.parquet")
    at_risk = nodes[nodes["deadline_s"].notna()]

    assert at_risk["street"].str.len().gt(0).all()
    assert at_risk["via"].str.len().gt(0).all()


def test_plan_metadata_records_the_clock_and_the_parameters_used(plan_dir):
    out, _ = plan_dir
    meta = json.loads((out / "plan_meta.json").read_text())

    assert meta["breach_time"] and meta["tz"]
    assert meta["street_percentile"] == 10
    # The margin now has a value from the literature, so nothing is substituted for it.
    assert meta["margin_s"] == 900
    assert "margin_s substituted" not in meta["note"]


def test_the_margin_comes_off_the_deadline_and_off_the_range(plan_dir):
    """A card shows the deadline next to the range, so both carry the same margin."""
    out, _ = plan_dir
    nodes = pd.read_parquet(out / "nodes.parquet")
    meta = json.loads((out / "plan_meta.json").read_text())
    at_risk = nodes[nodes["deadline_s"].notna()]

    assert meta["margin_s"] > 0
    low = at_risk["deadline_range_s"].map(lambda r: r[0])
    assert np.allclose(at_risk["deadline_s"].to_numpy(dtype=float), low.to_numpy(dtype=float))
