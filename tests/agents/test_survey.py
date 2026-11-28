"""Reservoir area survey on SYNTHETIC scenes: no state, plans or runs are written."""
import pytest

from agents.scenes import Scene
from agents.survey import measure, summarise, write_csv
from conftest import FakeFetcher


def _scenes():
    return [Scene("A", "s2", "2026-11-01T10:00:00Z"), Scene("C", "s2", "2026-11-11T10:00:00Z"),
            Scene("B", "s2", "2026-11-06T10:00:00Z"), Scene("B2", "s2", "2026-11-06T10:00:20Z"),
            Scene("R", "s1", "2026-11-02T05:00:00Z", "descending")]


def test_measure_lists_one_row_per_pass_oldest_first(tmp_path):
    fetch = FakeFetcher({"A": 0.30, "B": 0.33, "C": 0.30, "R": 0.28}, cloudy={"C"})
    rows = measure([13.0, 42.2, 13.1, 42.3], ["s2", "s1"], "2026-11-01", "2026-11-30", fetch,
                   search=lambda bbox, sensor, start, end: [s for s in _scenes() if s.sensor == sensor])
    assert [r["scene_id"] for r in rows] == ["A", "R", "B", "C"]      # B2 is the same pass as B
    assert rows[0]["area_km2"] == pytest.approx(0.30)
    assert rows[3]["valid_fraction"] == pytest.approx(0.2)
    write_csv(rows, tmp_path / "survey.csv")
    assert (tmp_path / "survey.csv").read_text().splitlines()[0].startswith("acquired_at,scene_id")


def test_summary_gives_scatter_per_sensor_and_skips_clouded_scenes():
    rows = [
        {"baseline_key": "s2", "area_km2": 10.0, "valid_fraction": 1.0},
        {"baseline_key": "s2", "area_km2": 11.0, "valid_fraction": 0.9},
        {"baseline_key": "s2", "area_km2": 4.0, "valid_fraction": 0.1},     # clouded
        {"baseline_key": "s2", "area_km2": 9.9, "valid_fraction": 0.95},
        {"baseline_key": "s1-descending", "area_km2": None, "valid_fraction": None},
    ]
    s = summarise(rows, min_valid_fraction=0.5)
    assert s["s2"]["usable"] == 3 and s["s2"]["scenes"] == 4
    assert s["s2"]["step_rel_max"] == pytest.approx(0.1)
    assert s["s2"]["step_rel_median"] == pytest.approx((0.1 + 1.1 / 11) / 2)
    assert s["s1-descending"]["usable"] == 0 and s["s1-descending"]["step_rel_max"] is None


def test_unreadable_scene_is_recorded_not_fatal():
    def fetch(scene, bbox):
        raise ConnectionError("synthetic outage")
    rows = measure([13.0, 42.2, 13.1, 42.3], ["s2"], "2026-11-01", "2026-11-30", fetch,
                   search=lambda *a: [Scene("A", "s2", "2026-11-01T10:00:00Z")])
    assert rows[0]["area_km2"] is None and "synthetic outage" in rows[0]["error"]


def test_saved_index_can_be_reanalysed_without_reading_again(tmp_path):
    import numpy as np
    fetch = FakeFetcher({"A": 0.30})
    measure([13.0, 42.2, 13.1, 42.3], ["s2"], "2026-11-01", "2026-11-30", fetch,
            search=lambda *a: [Scene("A", "s2", "2026-11-01T10:00:00Z")], save_dir=tmp_path)
    saved = np.load(tmp_path / "A.npz")
    assert saved["values"].shape == saved["valid"].shape and str(saved["baseline_key"]) == "s2"
    assert bool(saved["synthetic"]) is True


def test_survey_with_an_outline_measures_inside_the_reservoir_only():
    from conftest import grid_rect
    fetch = FakeFetcher({"A": 0.30})
    rows = measure([13.0, 42.2, 13.1, 42.3], ["s2"], "2026-11-01", "2026-11-30", fetch,
                   search=lambda *a: [Scene("A", "s2", "2026-11-01T10:00:00Z")],
                   outline=grid_rect(0, 10), buffer_m=0, shore_m=500)
    assert rows[0]["area_km2"] == pytest.approx(0.10, rel=0.06)     # 10 of the 30 water rows
