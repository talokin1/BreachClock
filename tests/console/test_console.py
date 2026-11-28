"""Acceptance tests for the operator console (web/console), criteria AC-10.1 to AC-10.6.

They run on the SYNTHETIC demo data from web/tools/make_synthetic.py.
Breach at 02:00 local. Orchard Lane: deadline 03:15 via South Bridge; after the genuine
report R2 (South Bridge blocked at T+0:40) the deadline becomes 02:47 via Mill Bridge.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DATA = json.loads((Path(__file__).resolve().parents[2] / "web" / "synthetic" / "console.json").read_text("utf-8"))


def open_console(browser, web_server, query="", route_data=None):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    if route_data is not None:
        page.route("**/synthetic/console.json",
                   lambda r: r.fulfill(status=200, content_type="application/json", body=json.dumps(route_data)))
    page.goto(f"{web_server}/console/{query}")
    page.wait_for_selector("body[data-ready='1']")
    page.wait_for_selector("body[data-map-ready='1']")
    return ctx, page, errors


def set_time(page, seconds):
    page.evaluate(
        "s => { const el = document.querySelector('#slider'); el.value = s; el.dispatchEvent(new Event('input')); }",
        seconds)


def go_live_and_confirm(page):
    page.click("#mode-live")
    page.click("#btn-confirm")
    page.wait_for_selector("#zones")


def test_data_is_marked_synthetic():
    assert DATA["synthetic"] is True
    assert all(a["status"] == "draft" for a in DATA["alerts"])


def test_ac_10_1_plan_has_map_slider_roads_by_closure_and_ranking(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        assert page.is_visible("#map canvas")
        assert page.is_visible("#slider")
        rows = page.query_selector_all("#ranking tbody tr")
        assert len(rows) == len(DATA["ranking"])
        assert page.text_content("#lt60-total").strip() == "340"

        set_time(page, 0)
        st = page.evaluate("BreachClockConsole.roadStatus()")
        assert st["W1-M1"] == "open" and st["E1-E2"] == "never"

        set_time(page, 1800)  # North Bridge closes at 2000 s
        assert page.evaluate("BreachClockConsole.roadStatus()")["W1-M1"] == "soon"

        set_time(page, 4800)
        st = page.evaluate("BreachClockConsole.roadStatus()")
        assert st["W1-M1"] == "closed" and st["W3-M3"] == "closed" and st["M3-E3"] == "open"
        assert page.text_content("#tlabel").strip() == "T+1:20"  # Plan speaks in time after the breach
        assert page.text_content("#street-deadline").strip() == "T+1:15"
        page.click("#mode-live")
        assert "T+1:20" in page.text_content("#tlabel") and "03:20" in page.text_content("#tlabel")
        assert page.text_content("#street-deadline").strip() == "03:15"
        assert not errors
    finally:
        ctx.close()


def test_ac_10_2_confirm_shows_zones_cap_and_decoded_camf(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        page.click("#mode-live")
        assert page.get_attribute("body", "data-mode") == "live"
        assert page.get_attribute("#mode-live", "aria-selected") == "true"
        assert page.query_selector("#zones") is None
        go_live_and_confirm(page)
        zones = [z.get_attribute("data-zone") for z in page.query_selector_all("#zones .zone")]
        assert zones == ["A", "B", "C"]
        for zid in zones:
            page.click(f"#zones .zone[data-zone='{zid}']")
            a = page.query_selector(f"#alert[data-zone='{zid}']")
            assert a.query_selector(".cap-text").text_content().strip()
            assert "Draft, not sent" in a.query_selector(".draft").text_content()
            assert a.query_selector(".camf-len").text_content() == "122"
            bits = re.sub(r"\s", "", a.query_selector(".camf").text_content())
            assert len(bits) == 122 and set(bits) <= {"0", "1"}
            assert "instruction" in a.query_selector("dl.kv").inner_html()
            assert "SYNTHETIC" in a.text_content()
        # the operator can edit and approve; the demo transmits nothing
        page.click("#btn-edit")
        page.fill("#cap-edit", "Dam failure. Leave now.")
        page.click("#btn-save")
        assert page.text_content("#alert .cap-text").strip() == "Dam failure. Leave now."
        page.click("#btn-approve")
        assert "Approved at" in page.text_content("#alert-approved")
        assert "approved alert for zone C" in page.text_content("#log")
        assert not errors
    finally:
        ctx.close()


def test_ac_10_3_reports_with_trust_and_routes_update_after_confirmation(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        go_live_and_confirm(page)
        set_time(page, 600)
        assert page.query_selector_all(".flag") == []
        set_time(page, 2700)
        assert len(page.query_selector_all(".flag")) == 2
        assert "low" in page.get_attribute(".flag[data-report='R1']", "class").split()

        spoofed = page.query_selector("[data-confirm-report='R1']")
        assert spoofed.is_disabled()
        assert page.text_content("#street-deadline").strip() == "03:15"

        page.click("[data-confirm-report='R2']")
        assert page.text_content("#street-deadline").strip() == "02:47"
        assert "Mill Bridge" in page.text_content("#street-via")
        assert "confirmed" in page.get_attribute(".flag[data-report='R2']", "class")
        assert page.evaluate("BreachClockConsole.roadStatus()")["W3-M3"] == "closed"
        assert not errors
    finally:
        ctx.close()


def test_ac_10_4_action_log_shows_who_and_when(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        go_live_and_confirm(page)
        set_time(page, 2700)
        page.click("[data-confirm-report='R2']")
        lines = [d.text_content() for d in page.query_selector_all("#log div")]
        mine = [x for x in lines if "operator.demo" in x]
        assert len(mine) == 2
        assert mine[0].startswith("02:00 operator.demo confirmed scenario S1")
        assert mine[1].startswith("02:45 operator.demo confirmed report R2")
        assert any("report R1 received, low trust" in x for x in lines)
        assert "Confirmed at 02:00 by operator.demo" in page.text_content("#confirmed-box")
    finally:
        ctx.close()


def test_ac_10_5_demo_runs_end_to_end_without_intervention(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?demo=1&fast=1")
    try:
        page.wait_for_selector("body[data-demo='done']", timeout=30000)
        log = page.text_content("#log")
        assert "confirmed scenario S1" in log and "confirmed report R2" in log
        assert page.text_content("#street-deadline").strip() == "02:47"
        assert not errors
    finally:
        ctx.close()


def test_ac_10_6_attribution_and_synthetic_labels(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        for mode in ("plan", "live", "drill"):
            page.click(f"#mode-{mode}")
            assert page.is_visible("#badge-synthetic")
            assert "synthetic" in page.text_content("#badge-synthetic")
            attr = page.text_content(".attr")
            assert "Copernicus" in attr and "OpenStreetMap" in attr and "SYNTHETIC" in attr
        map_attr = page.text_content(".maplibregl-ctrl-attrib")
        assert "Copernicus" in map_attr and "OpenStreetMap" in map_attr
    finally:
        ctx.close()


def test_hindcast_label_always_visible_for_kakhovka(browser, web_server):
    data = dict(DATA, hindcast=True)
    ctx, page, errors = open_console(browser, web_server, route_data=data)
    try:
        for mode in ("plan", "live", "drill"):
            page.click(f"#mode-{mode}")
            assert page.is_visible("#badge-hindcast")
    finally:
        ctx.close()


def test_drill_shows_exercise_banner_at_all_times(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        assert not page.is_visible("#exercise-banner")
        page.click("#mode-drill")
        assert page.is_visible("#exercise-banner")
        page.click("#btn-confirm")
        set_time(page, 7200)
        assert page.is_visible("#exercise-banner")
        assert "(EXERCISE)" in page.text_content("#log")
    finally:
        ctx.close()
