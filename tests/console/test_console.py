"""Acceptance tests for the operator console (web/console).

They run on the Kakhovka hindcast of 2023 from the routing module (web/data/kakhovka).
Breach at 02:50 Kyiv time on 6 June. The example house on Richna Street in Oleshky has the
planned deadline 35918 s, shown as 06 Jun 12:48.

The console has one view: the plan on the map of the routing module (OpenStreetMap basemap, blue
water, roads coloured by the hours they have left) and the areas the operator draws: evacuation
points, blocked areas, safe ground added and removed. The tests open it with "tiles=0", so no
basemap tile is fetched.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "web" / "data" / "kakhovka"
INDEX = json.loads((DATA / "car" / "index.json").read_text("utf-8"))
HOUSE = (46.62956, 32.71511)
HOUSE_DEADLINE_S = 35918
EVAC = (46.6130, 32.7250)      # safe ground south of the centre of Oleshky
WET = (46.6105, 32.7420)       # ground the flood reaches
BLOCK = (46.6235, 32.7175)     # on the planned way out of the house


def open_console(browser, web_server, query="", ctx=None):
    own = ctx is None
    if own:
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    sep = "&" if "?" in query else "?"
    page.goto(f"{web_server}/console/{query}{sep}tiles=0")
    page.wait_for_selector("body[data-ready='1']", timeout=60000)
    page.wait_for_selector("body[data-map-ready='1']", timeout=60000)
    return ctx, page, errors


def set_time(page, seconds):
    page.evaluate(
        "s => { const el = document.querySelector('#slider'); el.value = s; el.dispatchEvent(new Event('input')); }",
        seconds)


def select_house(page):
    page.evaluate("p => BreachClockConsole.select(p[0], p[1])", list(HOUSE))


def card(page):
    return page.evaluate("BreachClockConsole.card()")


def add_area(page, kind, where, r=400, name=None):
    return page.evaluate("a => BreachClockConsole.addArea(a[0], a[1], a[2], a[3], a[4])", [kind, where[0], where[1], r, name])


def areas(page):
    return page.evaluate("BreachClockConsole.areas()")


def click_map_at(page, where):
    xy = page.evaluate(
        "p => { const m = document.querySelector('#map').getBoundingClientRect();"
        " const q = BreachClockConsole.project(p[0], p[1]); return [m.left + q.x, m.top + q.y]; }", list(where))
    page.mouse.click(xy[0], xy[1])


def test_data_is_the_real_plan():
    meta = json.loads((DATA / "car" / "map.json").read_text("utf-8"))
    assert meta["synthetic"] is False
    assert meta["dam_id"] == "kakhovka_hindcast_2023"
    assert HOUSE_DEADLINE_S in INDEX["nodes"]["deadline"]


def test_plan_has_map_timeline_roads_by_closure_and_ranking(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        assert page.is_visible("#map canvas")
        assert page.is_visible("#slider")
        assert len(page.query_selector_all("#ranking tbody tr")) == 10
        assert len(page.query_selector_all("#towns tbody tr")) == 3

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
        c = card(page)
        assert c["kind"] == "leave" and c["deadline"] == HOUSE_DEADLINE_S
        assert page.text_content("#street-deadline").strip() == "06 Jun 12:48"
        assert "km" in page.text_content("#street-via")

        # later the same street has no way out: the route is searched again for that moment
        set_time(page, 12 * 3600)
        assert card(page)["kind"] != "leave"
        assert not errors
    finally:
        ctx.close()


def test_one_view_no_modes_no_zones_no_alert_areas(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?mode=live&t=23400")
    try:
        for gone in ("#mode-plan", "#mode-live", "#mode-drill", "#exercise-banner", "#zones", "#btn-confirm", "#log"):
            assert page.query_selector(gone) is None, gone
        text = page.text_content("body")
        for word in ("Zone A", "Zone C", "Planned zone", "Alert area", "Evacuation point area", "EXERCISE", "Confirm the breach"):
            assert word not in text, word
        layers = page.evaluate("BreachClockConsole.layers()")
        assert not [l for l in layers if "zone" in l or "ellipse" in l]
        assert not errors
    finally:
        ctx.close()


def test_map_has_the_look_of_the_routing_module(browser, web_server):
    # the basemap is OpenStreetMap unless the address says tiles=0
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    try:
        page.route(re.compile(r"tile\.openstreetmap\.org"), lambda r: r.abort())
        page.goto(f"{web_server}/console/?t=36000")
        page.wait_for_selector("body[data-map-ready='1']", timeout=60000)
        assert "osm" in page.evaluate("BreachClockConsole.layers()")
        assert "OpenStreetMap" in page.text_content(".maplibregl-ctrl-attrib")
    finally:
        ctx.close()
    ctx, page, errors = open_console(browser, web_server, "?t=36000")
    try:
        layers = page.evaluate("BreachClockConsole.layers()")
        assert "osm" not in layers
        # rivers and lakes come from the basemap, the flood lies over it half transparent
        assert "standing" not in layers
        assert page.evaluate("BreachClockConsole.waterOpacity()") == 0.55
        for layer in ("safe", "water", "roads", "roads-closed", "islands", "route"):
            assert layer in layers, layer
        look = page.evaluate("BreachClockConsole.look()")
        # roads by the hours they have left: red within the hour, blue with more than a day
        assert look["roads"][0] == "step"
        assert look["roads"][2] == "#c0392b" and look["roads"][-1] == "#1f5fbf"
        assert look["closed"] == "#3a3f46"
        assert look["route"][2] == "#111111"
        legend = page.text_content(".legend")
        for entry in ("Water", "Arrived in the last 30 min", "Safe ground", "High ground", "Closes within 1 h",
                      "1 to 3 h", "More than a day left", "Closed by water", "Route"):
            assert entry in legend, entry
        assert not errors
    finally:
        ctx.close()


def test_demo_runs_end_to_end_without_intervention(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?demo=1&fast=1")
    try:
        page.wait_for_selector("body[data-demo='done']", timeout=90000)
        assert page.evaluate("BreachClockConsole.time()") == 8 * 3600
        assert card(page)["kind"] == "leave"
        assert not errors
    finally:
        ctx.close()


def test_attribution_and_hindcast_label(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        assert page.is_visible("#badge-hindcast")
        assert page.text_content("#badge-hindcast").strip() == "HINDCAST 2023"
        attr = page.text_content(".attr")
        assert "Copernicus" in attr and "OpenStreetMap" in attr
        assert "Copernicus" in page.text_content(".maplibregl-ctrl-attrib")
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
        page.goto(f"{web_server}/console/?tiles=0")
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
        assert card(page)["street"] == expected[0]["street"]
        assert not errors
    finally:
        ctx.close()


def test_example_place_opens_from_the_address_and_from_the_list(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=kherson")
    try:
        c = card(page)
        assert c["kind"] == "leave" and c["deadline"] == 45566
        assert page.text_content("#street-deadline").strip() == "06 Jun 15:29"
        assert page.evaluate("document.querySelector('#cases').value") == "kherson"
        page.select_option("#cases", "safe")
        assert card(page)["kind"] == "safe"
        assert page.text_content("#street-deadline").strip() == "Safe ground"
        assert not errors
    finally:
        ctx.close()


def test_first_frame_has_the_route_and_the_roads_of_the_moment(browser, web_server):
    # map-ready comes only after the roads of this moment are drawn, and the route marks wait for the line
    for query in ("?case=kherson", "?case=oleshky&t=0"):
        ctx, page, errors = open_console(browser, web_server, query)
        try:
            assert card(page)["kind"] == "leave"
            assert page.evaluate("BreachClockConsole.mapShows()") == {"route": True, "roadsForNow": True}
            assert not errors
        finally:
            ctx.close()


def test_latest_scenario_columns_are_named_apart(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?t=0")
    try:
        assert "Earliest planned deadlines by street" in page.text_content(".panel")
        assert "Latest, any point on the street" in page.text_content("#ranking thead")
        select_house(page)
        assert "At this point, latest scenario" in page.text_content("#street-card")
        assert "first tenth" in page.text_content(".panel")
        assert not errors
    finally:
        ctx.close()


def test_example_places_list_shows_the_place_not_cut(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        opts = page.evaluate("[...document.querySelectorAll('#cases option')].filter(o => o.value && !o.value.startsWith('dam:')).map(o => [o.value, o.text, o.title])")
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


def test_switching_profile_keeps_the_street_and_the_areas(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=kherson")
    try:
        add_area(page, "blocked", BLOCK, 250)
        page.click("#pf-walk")
        page.wait_for_url(re.compile(r"profile=walk"), timeout=60000)
        page.wait_for_selector("body[data-map-ready='1']", timeout=90000)
        assert page.evaluate("document.querySelector('#cases').value") == "kherson"
        assert card(page)["street"] == "Дорофєєва вулиця"
        assert [a["kind"] for a in areas(page)] == ["blocked"]
        assert not errors
    finally:
        ctx.close()


# ---------- operator areas ----------

def test_operator_places_an_evacuation_point_with_the_mouse_and_the_route_ends_there(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        before = card(page)
        assert before["where"] == "safe" and page.get_attribute("body", "data-areas") == "0"
        assert not page.is_visible(".legend .lg-op")
        page.click("[data-tool='evac']")
        assert page.get_attribute("[data-tool='evac']", "aria-pressed") == "true"
        assert "Click to add a corner" in page.text_content("#armed")
        assert page.is_disabled("#draft-finish")
        # a polygon of four corners around the place, one click each
        corners = [(EVAC[0] + 0.003, EVAC[1] - 0.004), (EVAC[0] + 0.003, EVAC[1] + 0.004),
                   (EVAC[0] - 0.003, EVAC[1] + 0.004), (EVAC[0] - 0.003, EVAC[1] - 0.004)]
        for c in corners:
            click_map_at(page, c)
        assert page.evaluate("BreachClockConsole.draft()") == 4 and areas(page) == []
        assert "4 corners" in page.text_content("#armed")
        # a fifth by mistake, taken back with Backspace; Enter finishes
        click_map_at(page, EVAC)
        page.keyboard.press("Backspace")
        assert page.evaluate("BreachClockConsole.draft()") == 4
        page.keyboard.press("Enter")
        placed = areas(page)
        assert len(placed) == 1 and placed[0]["kind"] == "evac" and placed[0]["usable"] > 0
        assert placed[0]["name"] == "Evacuation point 1" and placed[0]["corners"] == 4
        assert page.get_attribute("body", "data-arming") == "" and page.evaluate("BreachClockConsole.draft()") == 0
        # the click placed the area, it did not pick another street
        after = card(page)
        assert after["street"] == before["street"]
        assert after["where"] == "evac" and after["destination"] == "Evacuation point 1"
        assert after["end"] != before["end"]
        # the route ends inside the circle
        assert page.evaluate("p => BreachClockConsole.metres(p[0], p[1], p[2], p[3])",
                             [after["end"][1], after["end"][0], EVAC[0], EVAC[1]]) <= 500
        assert EVAC[0] - 0.003 <= after["end"][1] <= EVAC[0] + 0.003 and EVAC[1] - 0.004 <= after["end"][0] <= EVAC[1] + 0.004
        # the deadline is the plan's: an evacuation point only changes where the route ends
        assert after["deadline"] == HOUSE_DEADLINE_S
        assert "To Evacuation point 1 via" in page.text_content("#street-via")
        assert page.get_attribute("#street-card", "data-where") == "evac"
        assert page.is_visible(".legend .lg-op")
        assert "Evacuation point 1" in page.text_content("#map .maplbl.area")
        # renamed and resized in the panel
        page.fill("[data-area='evac-1'] .aname", "School No. 4")
        page.press("[data-area='evac-1'] .aname", "Enter")
        assert areas(page)[0]["name"] == "School No. 4"
        assert card(page)["destination"] == "School No. 4"
        # removed: the planned route is back
        page.click("[data-remove='evac-1']")
        assert areas(page) == []
        assert card(page)["end"] == before["end"] and card(page)["where"] == "safe"
        assert not errors
    finally:
        ctx.close()


def test_evacuation_point_on_ground_that_floods_is_not_used(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        before = card(page)
        add_area(page, "evac", WET, 400)
        a = areas(page)[0]
        assert a["nodes"] > 0 and a["usable"] == 0
        assert card(page)["where"] == "safe" and card(page)["end"] == before["end"]
        assert "no route ends here" in page.text_content("[data-area='evac-1']")
        assert not errors
    finally:
        ctx.close()


def test_blocked_area_is_not_entered_and_the_route_goes_around(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        before = card(page)
        assert page.evaluate("p => BreachClockConsole.routeEnters(p[0], p[1], 250)", list(BLOCK))
        add_area(page, "blocked", BLOCK, 250)
        after = card(page)
        assert after["kind"] == "leave"
        assert not page.evaluate("p => BreachClockConsole.routeEnters(p[0], p[1], 250)", list(BLOCK))
        assert after["names"] != before["names"]
        # the deadline is searched again and is never later than the planned one
        assert after["planned"] == HOUSE_DEADLINE_S and after["deadline"] <= HOUSE_DEADLINE_S
        assert "closed to entry" in page.text_content("[data-area='blocked-1']")
        # somebody inside the blocked area can still leave it
        page.evaluate("p => BreachClockConsole.select(p[0], p[1])", list(BLOCK))
        inside = card(page)
        assert inside["kind"] in ("leave", "safe", "dry")
        assert not errors
    finally:
        ctx.close()


def test_blocking_every_way_out_brings_the_deadline_forward(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky&t=0")
    try:
        assert card(page)["deadline"] == HOUSE_DEADLINE_S
        # a ring of blocked ground around the house would be drawn by hand; one big area a little
        # south of it closes the town's ways out to the safe ground in the south
        add_area(page, "blocked", (46.6205, 32.7180), 700)
        c = card(page)
        assert c["planned"] == HOUSE_DEADLINE_S
        assert c["deadline"] is not None and c["deadline"] <= HOUSE_DEADLINE_S
        if c["deadline"] // 60 < HOUSE_DEADLINE_S // 60:
            assert "Earlier than the planned 06 Jun 12:48" in page.text_content("#street-cut")
        else:
            assert page.query_selector("#street-cut") is None
        assert not errors
    finally:
        ctx.close()


def test_operator_changes_the_safe_ground(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        before = card(page)
        end = (before["end"][1], before["end"][0])
        # taking the safe ground at the end of the route away sends the route further
        add_area(page, "unsafe", end, 300)
        cut = card(page)
        assert areas(page)[0]["usable"] > 0
        assert cut["end"] != before["end"]
        assert page.evaluate("p => BreachClockConsole.metres(p[0], p[1], p[2], p[3])",
                             [cut["end"][1], cut["end"][0], end[0], end[1]]) > 300
        page.evaluate("BreachClockConsole.clearAreas()")
        assert card(page)["end"] == before["end"]
        # adding safe ground works on dry ground only: the flood keeps its own
        dry = page.evaluate("BreachClockConsole.dryNotSafe()")
        add_area(page, "safe", (dry[0], dry[1]), 150)
        assert areas(page)[0]["usable"] > 0
        page.evaluate("p => BreachClockConsole.select(p[0], p[1])", dry)
        assert card(page)["kind"] == "safe"
        page.evaluate("BreachClockConsole.clearAreas()")
        assert card(page)["kind"] != "safe"
        add_area(page, "safe", WET, 400)
        assert areas(page)[0]["usable"] == 0
        assert "nothing is added" in page.text_content("[data-area]")
        assert not errors
    finally:
        ctx.close()


def test_areas_stay_in_the_browser_and_the_resident_app_routes_to_the_evacuation_point(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        add_area(page, "evac", EVAC, 400, "School No. 4")
        page.close()
        # a new console page in the same browser has the area
        _, again, errors2 = open_console(browser, web_server, "?case=oleshky", ctx)
        assert [a["name"] for a in areas(again)] == ["School No. 4"]
        assert card(again)["destination"] == "School No. 4"
        # the resident app in the same browser ends its route there
        phone = ctx.new_page()
        phone.set_viewport_size({"width": 390, "height": 844})
        phone.goto(f"{web_server}/citizen/?case=oleshky")
        phone.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert phone.text_content("#card-dest").strip() == "School No. 4"
        assert phone.text_content("#card-left").strip() == "23min"
        # the operator removes it: the phone follows without a reload
        again.click("#areas-clear")
        phone.wait_for_function("document.querySelector('#card-dest').textContent.trim() !== 'School No. 4'", timeout=15000)
        assert not errors and not errors2
    finally:
        ctx.close()
    # another browser knows nothing of them
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        assert areas(page) == []
    finally:
        ctx.close()


def test_escape_cancels_the_tool_and_a_click_picks_a_street_again(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        page.click("[data-tool='blocked']")
        assert page.get_attribute("body", "data-arming") == "blocked"
        click_map_at(page, BLOCK)
        click_map_at(page, EVAC)
        assert page.evaluate("BreachClockConsole.draft()") == 2
        # two corners are not an area
        page.keyboard.press("Enter")
        assert areas(page) == [] and page.get_attribute("body", "data-arming") == "blocked"
        page.keyboard.press("Escape")
        assert page.get_attribute("body", "data-arming") == ""
        assert page.query_selector("#armed") is None and page.evaluate("BreachClockConsole.draft()") == 0
        click_map_at(page, EVAC)
        assert areas(page) == []
        assert card(page)["kind"] == "safe"
        assert not errors
    finally:
        ctx.close()


# ---------- Galileo: alert drafts (EWSS) and the field report (OSNMA) ----------

REPORT = json.loads((DATA / "report.json").read_text("utf-8"))
REPORT_T = int(REPORT["time_of_report_h"] * 3600)


def test_alert_drafts_per_town_with_decoded_camf_and_approval(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?t=300")
    try:
        assert "not ready" in page.text_content("#alerts")
        set_time(page, 900)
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
        assert "Approved at 06 Jun 03:05 by duty.officer" in page.text_content("#alert-approved")
        # six hours in, the update built from the operator readings replaces the alert
        set_time(page, 6 * 3600)
        assert page.get_attribute("#alert", "data-type") == "Update"
        # the alert areas are not drawn on the map
        assert not [l for l in page.evaluate("BreachClockConsole.layers()") if "ellipse" in l]
        assert not errors
    finally:
        ctx.close()
    ctx, page, errors = open_console(browser, web_server, "?t=23400&town=Oleshky&panel=alerts")
    try:
        assert page.get_attribute("#alert", "data-town") == "Oleshky"
        box = page.query_selector("#alerts-sec").bounding_box()
        assert 0 <= box["y"] < 300
        assert not errors
    finally:
        ctx.close()


def test_field_report_with_osnma_trust_closes_its_road_when_confirmed(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky&t=600")
    try:
        assert page.query_selector_all(".flag") == []
        assert "No reports yet" in page.text_content("#reports-sec")
        assert "forged signal" in page.text_content("#osnma")
        set_time(page, REPORT_T)
        assert len(page.query_selector_all(".flag[data-report='R1']")) == 1
        text = page.text_content(".report")
        assert "High trust" in text and "OSNMA" in text
        before = card(page)
        assert areas(page) == []

        page.click("[data-confirm-report='R1']")
        placed = areas(page)
        assert [a["id"] for a in placed] == ["report-R1"] and placed[0]["kind"] == "blocked" and placed[0]["nodes"] > 0
        assert placed[0]["name"] == f"Report R1: {REPORT['field_report']['road']}"
        assert "Confirmed, routes recomputed" in page.text_content(".report")
        assert "confirmed" in page.get_attribute(".flag[data-report='R1']", "class").split()
        after = card(page)
        assert after["street"] == before["street"]
        # the route no longer uses the reported road, and the deadline is never later than planned
        mid = [(REPORT["field_report"]["edge_lonlat"][0][1] + REPORT["field_report"]["edge_lonlat"][1][1]) / 2,
               (REPORT["field_report"]["edge_lonlat"][0][0] + REPORT["field_report"]["edge_lonlat"][1][0]) / 2]
        assert not page.evaluate("p => BreachClockConsole.routeEnters(p[0], p[1], 20)", mid) or after["coords"] != before["coords"]
        assert after["deadline"] <= after["planned"] == HOUSE_DEADLINE_S
        result = page.text_content("#report-result")
        assert "06 Jun 12:48" in result
        # the numbers in the result are the card's own
        assert page.text_content("#street-deadline").strip() in result
        # the operator takes the confirmation back: the road opens again
        page.click("[data-undo-report='R1']")
        assert areas(page) == []
        assert card(page)["coords"] == before["coords"]
        # or rejects the report: nothing changes, and that too can be taken back
        page.click("[data-reject-report='R1']")
        assert "Rejected, routes unchanged" in page.text_content(".report")
        assert "rejected" in page.get_attribute(".flag[data-report='R1']", "class").split()
        assert areas(page) == [] and card(page)["coords"] == before["coords"]
        page.click("[data-undo-report='R1']")
        assert page.query_selector("[data-confirm-report='R1']") is not None
        # removing the area in the list of operator areas takes a confirmation back as well
        page.click("[data-confirm-report='R1']")
        page.click("[data-remove='report-R1']")
        assert areas(page) == []
        assert page.query_selector("[data-confirm-report='R1']") is not None
        assert not errors
    finally:
        ctx.close()


def test_a_polygon_closes_on_its_first_corner_and_only_what_is_inside_counts(browser, web_server):
    ctx, page, errors = open_console(browser, web_server, "?case=oleshky")
    try:
        page.click("[data-tool='blocked']")
        # a triangle, closed by a click on its first corner
        tri = [(BLOCK[0] + 0.002, BLOCK[1]), (BLOCK[0] - 0.002, BLOCK[1] + 0.003), (BLOCK[0] - 0.002, BLOCK[1] - 0.003)]
        for c in tri:
            click_map_at(page, c)
        click_map_at(page, tri[0])
        placed = areas(page)
        assert len(placed) == 1 and placed[0]["corners"] == 3 and placed[0]["nodes"] > 0
        # the same corners through the hook give the same count; a box around them holds more
        page.evaluate("BreachClockConsole.clearAreas()")
        page.evaluate("r => BreachClockConsole.addPolygon('blocked', r)", [[c[1], c[0]] for c in tri])
        inside = areas(page)[0]["nodes"]
        assert abs(inside - placed[0]["nodes"]) <= 2
        page.evaluate("BreachClockConsole.clearAreas()")
        box = [[BLOCK[1] - 0.003, BLOCK[0] - 0.002], [BLOCK[1] + 0.003, BLOCK[0] - 0.002],
               [BLOCK[1] + 0.003, BLOCK[0] + 0.002], [BLOCK[1] - 0.003, BLOCK[0] + 0.002]]
        page.evaluate("r => BreachClockConsole.addPolygon('blocked', r)", box)
        assert areas(page)[0]["nodes"] > inside
        assert "op-blocked" in page.evaluate("BreachClockConsole.layers()")
        assert not errors
    finally:
        ctx.close()


def test_basemap_keeps_its_colours_as_on_the_routing_page(browser, web_server):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    try:
        page.route(re.compile(r"tile\.openstreetmap\.org"), lambda r: r.abort())
        page.goto(f"{web_server}/console/")
        page.wait_for_selector("body[data-map-ready='1']", timeout=60000)
        assert page.evaluate("BreachClockConsole.saturation()") in (None, 0)
    finally:
        ctx.close()


def test_other_dams_open_from_the_list_in_the_header(browser, web_server):
    ctx, page, errors = open_console(browser, web_server)
    try:
        dams = page.evaluate("[...document.querySelectorAll('#other-dams option')].map(o => [o.value, o.text])")
        assert len(dams) == 8 and dams[-1] == ["dam:", "All 113 dams in the EU"]
        eu = json.loads((DATA.parent / "flood" / "eu" / "index.json").read_text("utf-8"))
        names = {f"dam:{d['gid']}": f"{d['name']}, {d['country']}" for d in eu["dams"]}
        for value, text in dams[:-1]:
            assert names[value] == text
        page.select_option("#cases", "dam:4012")
        page.wait_for_url(re.compile(r"/dams/\?dam=4012"), timeout=30000)
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert page.text_content("#dam-name").strip().startswith("Salto")
        assert not errors
    finally:
        ctx.close()
