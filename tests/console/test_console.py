"""Acceptance tests for the operator console (web/console), criteria AC-10.1 to AC-10.6.

They run on the Kakhovka hindcast of 2023 from the routing module (web/data/kakhovka).
Breach at 02:50 Kyiv time on 6 June. The example house on Richna Street in Oleshky has the
planned deadline 35918 s, shown as 06 Jun 12:48.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "web" / "data" / "kakhovka"
INDEX = json.loads((DATA / "car" / "index.json").read_text("utf-8"))
REPORT = json.loads((DATA / "report.json").read_text("utf-8"))
HOUSE = (46.62956, 32.71511)
HOUSE_DEADLINE_S = 35918
REPORT_T = int(REPORT["time_of_report_h"] * 3600)


def open_console(browser, web_server, query=""):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{web_server}/console/{query}")
    page.wait_for_selector("body[data-ready='1']", timeout=60000)
    page.wait_for_selector("body[data-map-ready='1']", timeout=60000)
    return ctx, page, errors


def set_time(page, seconds):
    page.evaluate(
        "s => { const el = document.querySelector('#slider'); el.value = s; el.dispatchEvent(new Event('input')); }",
        seconds)


def select_house(page):
    page.evaluate("p => BreachClockConsole.select(p[0], p[1])", list(HOUSE))


def go_live_and_confirm(page):
    page.click("#mode-live")
    page.click("#btn-confirm")
    page.wait_for_selector("#zones")


def test_data_is_the_real_plan():
    meta = json.loads((DATA / "car" / "map.json").read_text("utf-8"))
    assert meta["synthetic"] is False
    assert meta["dam_id"] == "kakhovka_hindcast_2023"
    assert HOUSE_DEADLINE_S in INDEX["nodes"]["deadline"]


def test_ac_10_1_plan_has_map_timeline_roads_by_closure_and_ranking(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        assert page.is_visible("#map canvas")
        assert page.is_visible("#slider")
        assert len(page.query_selector_all("#ranking tbody tr")) == 10
        assert len(page.query_selector_all("#towns tbody tr")) == 3
        assert [z.get_attribute("data-zone") for z in page.query_selector_all("#zones .zone")] == ["A", "B1", "B2", "C"]

        set_time(page, 0)
        assert page.evaluate("BreachClockConsole.closedRoads()") == 0
        set_time(page, 12 * 3600)
        half_day = page.evaluate("BreachClockConsole.closedRoads()")
        set_time(page, 48 * 3600)
        assert 0 < half_day < page.evaluate("BreachClockConsole.closedRoads()")
        expected = sum(1 for c in INDEX["edges"]["close_s"] if c is not None and c <= 12 * 3600)
        assert half_day == expected

        set_time(page, 8 * 3600)
        assert page.text_content("#t-rel").strip() == "T+8:00"
        assert page.text_content("#t-clock").strip() == "06 Jun 10:50"
        select_house(page)
        card = page.evaluate("BreachClockConsole.card()")
        assert card["kind"] == "leave" and card["deadline"] == HOUSE_DEADLINE_S
        assert page.text_content("#street-deadline").strip() == "06 Jun 12:48"
        assert "km" in page.text_content("#street-via")

        # later the same street has no way out: the route is searched again for that moment
        set_time(page, 12 * 3600)
        assert page.evaluate("BreachClockConsole.card()")["kind"] != "leave"
        assert not errors
    finally:
        ctx.close()


def test_ac_10_2_confirm_shows_zones_alert_text_and_decoded_camf(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        page.click("#mode-live")
        assert page.get_attribute("body", "data-mode") == "live"
        assert page.get_attribute("#mode-live", "aria-selected") == "true"
        assert page.query_selector("#zones") is None
        set_time(page, 900)
        go_live_and_confirm(page)
        assert [z.get_attribute("data-zone") for z in page.query_selector_all("#zones .zone")] == ["A", "B1", "B2", "C"]
        towns = [t.get_attribute("data-town") for t in page.query_selector_all("#alerts .town")]
        assert towns == ["Kherson", "Oleshky", "Hola Prystan"]
        for town in towns:
            page.click(f"#alerts .town[data-town='{town}']")
            a = page.query_selector(f"#alert[data-town='{town}']")
            assert a.get_attribute("data-type") == "Alert"
            assert a.query_selector(".cap-text").text_content().strip()
            assert "Draft, not sent" in a.query_selector(".draft").text_content()
            assert a.query_selector(".camf-len").text_content() == "122"
            bits = re.sub(r"\s", "", a.query_selector(".camf").text_content())
            assert len(bits) == 122 and set(bits) <= {"0", "1"}
            assert "hazard" in a.query_selector("dl.kv").inner_html()
        page.click("#btn-approve")
        assert "Approved at" in page.text_content("#alert-approved")
        assert "approved the alert for Hola Prystan" in page.text_content("#log")
        # six hours in, the update built from the operator readings replaces the alert
        set_time(page, 6 * 3600)
        assert page.get_attribute("#alert", "data-type") == "Update"
        assert not errors
    finally:
        ctx.close()


def test_ac_10_3_report_with_trust_and_routes_update_after_confirmation(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        go_live_and_confirm(page)
        set_time(page, 600)
        assert page.query_selector_all(".flag") == []
        set_time(page, REPORT_T)
        assert len(page.query_selector_all(".flag[data-report='R1']")) == 1
        text = page.text_content(".report")
        assert "High trust" in text and "OSNMA" in text
        assert page.evaluate("BreachClockConsole.blocked()") == 0

        page.click("[data-confirm-report='R1']")
        assert page.evaluate("BreachClockConsole.blocked()") > 0
        result = page.text_content("#report-result")
        assert REPORT["before_report"]["leave_by_local"][-5:] in result
        assert REPORT["after_report"]["leave_by_local"][-5:] in result
        assert REPORT["after_report"]["via"] in result
        assert "confirmed" in page.get_attribute(".flag[data-report='R1']", "class").split()
        assert "forged signal" in page.text_content("#osnma")
        assert not errors
    finally:
        ctx.close()


def test_ac_10_4_action_log_shows_who_and_when(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        go_live_and_confirm(page)
        set_time(page, REPORT_T)
        page.click("[data-confirm-report='R1']")
        lines = [d.text_content() for d in page.query_selector_all("#log div")]
        mine = [x for x in lines if "duty.officer" in x]
        assert len(mine) == 2
        assert mine[0].startswith("06 Jun 02:50 duty.officer confirmed the breach")
        assert mine[1].startswith("06 Jun 08:50 duty.officer confirmed report R1")
        assert any("report R1 received" in x for x in lines)
        assert "Confirmed at 06 Jun 02:50 by duty.officer" in page.text_content("#confirmed-box")
    finally:
        ctx.close()


def test_ac_10_5_demo_runs_end_to_end_without_intervention(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?demo=1&fast=1")
    try:
        page.wait_for_selector("body[data-demo='done']", timeout=90000)
        log = page.text_content("#log")
        assert "confirmed the breach" in log and "confirmed report R1" in log
        assert page.is_visible("#report-result")
        assert not errors
    finally:
        ctx.close()


def test_ac_10_6_attribution_and_hindcast_label_in_every_mode(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        for mode in ("plan", "live", "drill"):
            page.click(f"#mode-{mode}")
            assert page.is_visible("#badge-hindcast")
            assert page.text_content("#badge-hindcast").strip() == "HINDCAST 2023"
            attr = page.text_content(".attr")
            assert "Copernicus" in attr and "OpenStreetMap" in attr
        map_attr = page.text_content(".maplibregl-ctrl-attrib")
        assert "Copernicus" in map_attr and "OpenStreetMap" in map_attr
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


def test_walking_plan_opens_from_the_header(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?t=28800")
    try:
        page.click("#pf-walk")
        page.wait_for_url(re.compile(r"profile=walk"), timeout=60000)
        page.wait_for_selector("body[data-map-ready='1']", timeout=90000)
        assert page.get_attribute("#pf-walk", "aria-pressed") == "true"
        assert page.evaluate("BreachClockConsole.time()") == 28800
        assert not errors
    finally:
        ctx.close()


def test_light_theme_even_on_a_dark_device(browser, web_server):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
    page = ctx.new_page()
    try:
        page.goto(f"{web_server}/console/")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)"
    finally:
        ctx.close()


def test_ranking_is_sorted_by_the_deadline_it_shows(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?t=0")
    try:
        streets = json.loads((DATA / "car" / "streets.json").read_text("utf-8"))
        key = lambda r: r["deadline_earliest_s"] if r["deadline_earliest_s"] is not None else float("inf")
        expected = sorted(streets, key=key)[:10]
        rows = page.query_selector_all("#ranking tbody tr")
        shown = [r.query_selector("td").text_content().strip() for r in rows]
        # road references are shown as "Road M-14", the name itself unchanged
        assert [s.removeprefix("Road ") for s in shown] == [r["street"] for r in expected]
        assert any(s.startswith("Road ") for s in shown)
        # clicking a row selects a point of that street
        rows[0].click()
        card = page.evaluate("BreachClockConsole.card()")
        assert card["street"] == expected[0]["street"]
        assert not errors
    finally:
        ctx.close()


def test_legend_names_roads_by_closing_time(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?t=0")
    try:
        legend = page.text_content(".legend")
        for entry in ("Closed", "Closes within 3 h", "Will close later", "Never floods", "High ground", "Rivers and lakes"):
            assert entry in legend
        assert not page.is_visible(".legend .lg-alert")
        go_live_and_confirm(page)
        set_time(page, 900)
        assert page.is_visible(".legend .lg-alert")
        assert not errors
    finally:
        ctx.close()


def test_street_card_names_the_zone_only(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=highground")
    try:
        text = page.text_content("#street-card")
        assert "Planned zone" in text
        assert "a road out is open" not in text and "cut off" not in text
        assert "Water arrives" not in text
        assert not errors
    finally:
        ctx.close()


def test_confirmed_report_is_shown_on_the_map_and_in_view(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        go_live_and_confirm(page)
        set_time(page, REPORT_T)
        page.click("[data-confirm-report='R1']")
        page.wait_for_timeout(1000)
        result = page.text_content("#report-result")
        assert REPORT["before_report"]["leave_by_local"] in result
        assert REPORT["after_report"]["leave_by_local"] in result
        box = page.query_selector("#report-result").bounding_box()
        assert 0 <= box["y"] and box["y"] + box["height"] <= 900
        assert page.evaluate("BreachClockConsole.card()") is not None
        assert not errors
    finally:
        ctx.close()


def test_example_place_opens_from_the_address_and_from_the_list(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=kherson")
    try:
        card = page.evaluate("BreachClockConsole.card()")
        assert card["kind"] == "leave" and card["deadline"] == 45566
        assert page.text_content("#street-deadline").strip() == "06 Jun 15:29"
        assert page.evaluate("document.querySelector('#cases').value") == "kherson"
        page.select_option("#cases", "safe")
        assert page.evaluate("BreachClockConsole.card()")["kind"] == "safe"
        assert page.text_content("#street-deadline").strip() == "Safe ground"
        assert not errors
    finally:
        ctx.close()


def test_first_frame_has_the_route_and_the_roads_of_the_moment(browser, web_server):
    # map-ready comes only after the roads of this moment are drawn, and the route marks wait for the line
    for query in ("?case=kherson", "?case=oleshky&t=0"):
        ctx, page, errors = open_console(browser, web_server, query)
        try:
            assert page.evaluate("BreachClockConsole.card()")["kind"] == "leave"
            assert page.evaluate("BreachClockConsole.mapShows()") == {"route": True, "roadsForNow": True}
            assert not errors
        finally:
            ctx.close()


def test_card_after_a_field_report_does_not_contradict_itself(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        go_live_and_confirm(page)
        set_time(page, REPORT_T)
        page.click("[data-confirm-report='R1']")
        card = page.evaluate("BreachClockConsole.card()")
        assert card["deadline"] == HOUSE_DEADLINE_S and card["bottleneck"] < HOUSE_DEADLINE_S
        text = page.text_content("#street-card")
        # the planned deadline is unchanged, and named as planned
        assert page.text_content("#street-deadline").strip() == "06 Jun 12:48"
        assert "Planned deadline" in text and "Leave by" not in text
        assert "A field report closed a road on this route" in page.text_content("#street-cut")
        assert "act" in page.get_attribute("#street-first", "class").split()
        assert not errors
    finally:
        ctx.close()
    # without a report the same street keeps "Leave by" and no note
    ctx, page, errors = open_console(browser, web_server, f"?mode=live&t={REPORT_T}")
    try:
        select_house(page)
        assert "Leave by" in page.text_content("#street-card")
        assert page.query_selector("#street-cut") is None
        assert not errors
    finally:
        ctx.close()


def test_latest_scenario_columns_are_named_apart(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?t=0")
    try:
        assert "Earliest deadlines by street" in page.text_content(".panel")
        assert "Latest, any point on the street" in page.text_content("#ranking thead")
        select_house(page)
        assert "At this point, latest scenario" in page.text_content("#street-card")
        assert "Road points in zone" in page.text_content("#zones thead")
        assert "no deadline" in page.text_content("#zones tbody")
        assert "first tenth" in page.text_content(".panel")
        assert not errors
    finally:
        ctx.close()


def test_example_places_list_shows_the_place_not_cut(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        opts = page.evaluate("[...document.querySelectorAll('#cases option')].filter(o => o.value).map(o => [o.value, o.text, o.title])")
        cases = {c["id"]: c for c in page.evaluate("window.BC_CASES")}
        texts = [t for _, t, _ in opts]
        assert len(set(texts)) == len(texts)  # the same street at several moments is told apart
        for value, text, title in opts:
            assert text.startswith(cases[value]["place"])
            assert title == f'{cases[value]["place"]}: {cases[value]["title"]}'
        sel = page.query_selector("#cases")
        assert page.evaluate("el => el.scrollWidth <= el.clientWidth + 1", sel)
        page.select_option("#cases", "kherson")
        assert "Example place:" in page.text_content("#case-title")
        page.select_option("#cases", "upriver")
        assert page.evaluate("el => el.scrollWidth <= el.clientWidth + 1", sel)
        assert not errors
    finally:
        ctx.close()


def test_log_lists_the_received_report_before_the_operator_action(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        go_live_and_confirm(page)
        set_time(page, REPORT_T)
        page.click("[data-confirm-report='R1']")
        lines = [d.text_content() for d in page.query_selector_all("#log div")]
        received = next(i for i, x in enumerate(lines) if "report R1 received" in x)
        confirmed = next(i for i, x in enumerate(lines) if "confirmed report R1" in x)
        assert received < confirmed
        assert not errors
    finally:
        ctx.close()


def test_switching_profile_keeps_the_street_and_the_operator_state(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=kherson")
    try:
        page.click("#pf-walk")
        page.wait_for_url(re.compile(r"profile=walk"), timeout=60000)
        page.wait_for_selector("body[data-map-ready='1']", timeout=90000)
        assert page.evaluate("document.querySelector('#cases').value") == "kherson"
        assert page.evaluate("BreachClockConsole.card()")["street"] == "Дорофєєва вулиця"
        assert not errors
    finally:
        ctx.close()
    ctx, page, errors = open_console(browser, web_server)
    try:
        page.click("#mode-live")
        set_time(page, 900)
        page.click("#btn-confirm")
        page.click("#alerts .town[data-town='Kherson']")
        page.click("#btn-approve")
        set_time(page, REPORT_T)
        page.click("[data-confirm-report='R1']")
        before = [d.text_content() for d in page.query_selector_all("#log div")]
        page.click("#pf-walk")
        page.wait_for_url(re.compile(r"profile=walk"), timeout=60000)
        page.wait_for_selector("body[data-map-ready='1']", timeout=90000)
        assert page.get_attribute("body", "data-mode") == "live"
        assert [d.text_content() for d in page.query_selector_all("#log div")] == before
        assert page.evaluate("BreachClockConsole.blocked()") > 0
        assert "Confirmed at 06 Jun 03:05 by duty.officer" in page.text_content("#confirmed-box")
        set_time(page, 900)
        page.click("#alerts .town[data-town='Kherson']")
        assert "Approved at 06 Jun 03:05" in page.text_content("#alert-approved")
        assert not errors
    finally:
        ctx.close()


def test_demo_approves_the_oleshky_alert(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?demo=1&fast=1")
    try:
        page.wait_for_selector("body[data-demo='done']", timeout=90000)
        log = page.text_content("#log")
        assert "approved the alert for Oleshky" in log
        assert log.index("confirmed the breach") < log.index("approved the alert for Oleshky")
        assert not errors
    finally:
        ctx.close()


def test_zones_show_on_the_overview_with_a_legend(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?mode=live&t=900")
    try:
        assert not page.is_visible(".legend .lg-zone")
        page.click("#btn-confirm")
        assert page.is_visible(".legend .lg-zone")
        assert "Zone A: leave" in page.text_content(".legend")
        assert "Zone C: stay informed" in page.text_content(".legend")
        assert not errors
    finally:
        ctx.close()
    # at street zoom the coarse zone cells are not drawn, so the legend leaves them out too
    ctx, page, errors = open_console(browser, web_server, "?mode=live&t=900&case=oleshky")
    try:
        page.click("#btn-confirm")
        assert not page.is_visible(".legend .lg-zone")
        assert not errors
    finally:
        ctx.close()
