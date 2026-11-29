"""Acceptance tests for the resident app (web/citizen), criteria AC-11.1 to AC-11.5.

They run on the Kakhovka hindcast of 2023 from the routing module (web/data/kakhovka).
Breach at 02:50 Kyiv time. The example house in Oleshky has the planned deadline 35918 s,
shown as "Leave by 12:48". A hindcast has no "now", so the app replays the event on its own
clock, which starts at 34500 s (12:25). "?t=" pins the start, "?event=0" shows the screen
before an event.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

DATA = Path(__file__).resolve().parents[2] / "web" / "data" / "kakhovka"
INDEX = json.loads((DATA / "car" / "index.json").read_text("utf-8"))
HOUSE = (46.62956, 32.71511)       # lat, lon
SAFE_PLACE = (46.50387, 32.50301)  # a node on safe ground
LIVE = "?t=34500"


def open_app(browser, web_server, geolocation=None, query=LIVE, **extra):
    kwargs = dict(extra)
    if geolocation:
        kwargs.update(geolocation={"latitude": geolocation[0], "longitude": geolocation[1]},
                      permissions=["geolocation"])
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, **kwargs)
    page = ctx.new_page()
    page.goto(f"{web_server}/citizen/{query}")
    page.wait_for_selector("body[data-ready='1']", timeout=60000)
    page.wait_for_selector("body[data-map-ready='1']", timeout=60000)
    return ctx, page


def text(page, selector):
    """Text of an element as a reader sees it: durations are joined with no-break spaces."""
    return page.text_content(selector).replace("\u00a0", " ").strip()


def go_offline_and_reload(ctx, page):
    page.wait_for_selector("body[data-offline-ready='1']", timeout=60000)
    # make sure the service worker controls the page before cutting the network
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    ctx.set_offline(True)
    page.reload()
    page.wait_for_selector("body[data-ready='1']", timeout=60000)
    page.wait_for_selector("body[data-map-ready='1']", timeout=60000)


def test_plan_is_the_real_hindcast():
    meta = json.loads((DATA / "car" / "map.json").read_text("utf-8"))
    assert meta["synthetic"] is False and meta["breach_time"].startswith("2023-06-05T23:50")
    assert 35918 in INDEX["nodes"]["deadline"]


def test_ac_11_1_works_in_airplane_mode(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        go_offline_and_reload(ctx, page)
        assert page.text_content("#card-headline").strip() == "Leave by 12:48"
        assert page.text_content("#card-left").strip() == "23min"
        assert page.is_visible("#net-status") and page.text_content("#net-status").strip() == "Offline"
        assert page.is_visible("#map canvas")
    finally:
        ctx.close()


def test_ac_11_2_card_shows_deadline_exit_road_and_first_closing_road(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        assert page.text_content("#card-headline").strip() == "Leave by 12:48"
        assert page.text_content("#card-left").strip() == "23min"
        assert page.text_content("#card-dest").strip()
        assert page.text_content("#card-via").strip()
        first = text(page, "#card-first")
        assert "closes at 13:04" in first and "in 39 min" in first
        assert "Earliest of 9 scenarios" in page.text_content("#card-range")
        assert page.is_visible("#badge-hindcast") and "hindcast 2023" in page.text_content("#badge-hindcast")
        assert not page.is_visible("#net-status")
        assert "synthetic" not in page.text_content("body").lower()
    finally:
        ctx.close()


def test_ac_11_3_position_visible_on_route_without_network(browser, web_server):
    near_house = (HOUSE[0], HOUSE[1] + 0.0005)
    ctx, page = open_app(browser, web_server, geolocation=near_house)
    try:
        go_offline_and_reload(ctx, page)
        page.wait_for_selector("#pos-status[data-mode='gnss']")
        assert page.is_visible(".me-dot")
    finally:
        ctx.close()


def test_ac_11_3_far_fix_is_shown_at_home_and_says_so(browser, web_server):
    ctx, page = open_app(browser, web_server, geolocation=(50.45, 30.5))
    try:
        page.wait_for_function("document.querySelector('#pos-status').textContent.includes('outside this plan')")
        assert page.get_attribute("#pos-status", "data-mode") == "home"
    finally:
        ctx.close()


def test_ac_11_4_position_and_profile_are_not_sent(browser, web_server):
    near_house = (HOUSE[0], HOUSE[1] + 0.0005)
    ctx = browser.new_context(geolocation={"latitude": near_house[0], "longitude": near_house[1]},
                              permissions=["geolocation"], viewport={"width": 390, "height": 844})
    requests = []
    ctx.on("request", lambda r: requests.append(r))
    page = ctx.new_page()
    try:
        page.goto(f"{web_server}/citizen/{LIVE}")
        page.wait_for_selector("body[data-map-ready='1']", timeout=60000)
        page.wait_for_selector("#pos-status[data-mode='gnss']")
        page.click("#btn-walk")
        page.wait_for_selector("#btn-walk[aria-pressed='true']", timeout=60000)
        page.click("#btn-car")
        page.click("#btn-home-live")
        page.click("#map", position={"x": 60, "y": 60})  # set a new home on the map
        assert page.evaluate("localStorage.getItem('bc.home')") is not None
        page.wait_for_timeout(500)
        assert requests, "expected the app to load its files"
        for r in requests:
            if r.url.startswith("blob:") or r.url.startswith("data:"):
                continue  # MapLibre worker and rasters created in memory, no network
            assert r.method == "GET", f"unexpected {r.method} {r.url}"
            assert r.url.startswith(web_server), f"request to another host: {r.url}"
            path, _, query = r.url[len(web_server):].partition("?")
            assert query in ("", LIVE[1:]) or query.startswith("v="), f"unexpected query in {r.url}"
            assert path.startswith(("/citizen/", "/shared/", "/vendor/", "/data/kakhovka/")), f"unexpected request {path}"
            assert not r.post_data
    finally:
        ctx.close()


def test_ac_11_5_no_car_switch_gives_walking_route_and_own_deadline(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?t=18000")  # 07:50, both profiles still have time
    try:
        car_left = page.text_content("#card-left").strip()
        page.click("#btn-walk")
        page.wait_for_selector("#btn-walk[aria-pressed='true']", timeout=60000)
        assert page.get_attribute("body", "data-kind") == "leave"
        assert page.text_content("#card-left").strip() != car_left
        assert "on foot" in page.text_content("#card")
        assert page.evaluate("localStorage.getItem('bc.profile')") == "walk"
    finally:
        ctx.close()


def test_safe_ground_says_stay_here(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        page.evaluate("p => localStorage.setItem('bc.home', p.join(','))", list(SAFE_PLACE))
        page.reload()
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert page.get_attribute("body", "data-kind") == "safe"
        assert page.text_content("#card-headline").strip() == "Stay here."
    finally:
        ctx.close()


def test_before_an_event_shows_time_after_breach_and_route_steps(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?event=0")
    try:
        assert page.get_attribute("body", "data-state") == "calm"
        assert not page.is_visible("#band")
        assert page.is_visible("#alert-status")
        assert page.text_content("#card-left").strip() == "9h58min"
        assert "closes first" in page.text_content("#card-first")
        page.click("#btn-steps")
        assert page.query_selector_all("#steps li")
    finally:
        ctx.close()


def test_after_the_roads_close_the_card_says_go_up(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?t=40000")
    try:
        assert page.get_attribute("body", "data-kind") == "nowhere"
        assert page.text_content("#band-text").strip() == "No safe road left"
        assert page.text_content("#card-headline").strip() == "Go up."
        assert page.get_attribute("#btn-112", "href") == "tel:112"
    finally:
        ctx.close()


@pytest.mark.parametrize("scheme,query,colour", [("dark", LIVE, "rgb(255, 255, 255)"),
                                                 ("light", LIVE + "&theme=dark", "rgb(18, 18, 18)")])
def test_theme_is_light_unless_asked(browser, web_server, scheme, query, colour):
    ctx, page = open_app(browser, web_server, query=query, color_scheme=scheme)
    try:
        assert page.evaluate("getComputedStyle(document.body).backgroundColor") == colour
    finally:
        ctx.close()


CASES_JS = (Path(__file__).resolve().parents[2] / "web" / "shared" / "cases.js").read_text("utf-8")
CASES = __import__("re").findall(r'id: "(\w+)".*?kind: "(\w+)"', CASES_JS, flags=16)


def test_there_are_flooded_and_dry_example_places():
    kinds = {k for _, k in CASES}
    assert len(CASES) >= 10
    assert {"leave", "last", "nowhere", "refuge", "dry", "safe"} <= kinds


@pytest.mark.parametrize("case_id,kind", CASES)
def test_every_example_place_gives_the_card_it_promises(browser, web_server, case_id, kind):
    ctx, page = open_app(browser, web_server, query=f"?case={case_id}")
    try:
        assert page.get_attribute("body", "data-kind") == kind
        assert page.text_content("#card-headline").strip()
        # a place from the address is not saved as the home
        assert page.evaluate("localStorage.getItem('bc.home')") is None
    finally:
        ctx.close()


def test_places_sheet_switches_place_time_and_lets_pick_a_point(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        page.click("#btn-places")
        assert len(page.query_selector_all("#case-list .case")) == len(CASES)
        page.click("#case-list .case[data-case='safe']")
        page.wait_for_selector("body[data-kind='safe'][data-ready='1']", timeout=60000)
        page.wait_for_selector("body[data-map-ready='1']", timeout=60000)

        page.click("#btn-places")
        page.click("#btn-pick")
        assert page.is_visible("#map-hint")
        page.click("#map", position={"x": 80, "y": 80})
        assert page.evaluate("localStorage.getItem('bc.home')") is not None
        assert "case=" not in page.url

        page.click("#btn-places")
        page.evaluate("document.querySelector('#time-range').value = 7200")
        page.click("#btn-time")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert "t=7200" in page.url and page.text_content("#band-clock").strip() == "04:50"
    finally:
        ctx.close()


def test_far_point_is_outside_the_plan_not_safe(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?lat=50.45&lon=30.52")
    try:
        assert page.get_attribute("body", "data-kind") == "outside"
        assert "outside the plan" in text(page, "#card")
        assert not page.is_visible("#band")
        assert page.is_visible("#btn-home") and text(page, "#btn-home") == "Pick a point on the map"
        assert page.evaluate("localStorage.getItem('bc.home')") is None
    finally:
        ctx.close()


def test_band_names_the_deadline_while_more_than_an_hour_is_left(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?t=0")
    try:
        assert text(page, "#card-headline") == "Leave by 12:48"
        assert text(page, "#band-text") == "Dam failure. Leave by 12:48"
    finally:
        ctx.close()
    ctx, page = open_app(browser, web_server)  # 23 min left
    try:
        assert text(page, "#band-text") == "Dam failure. Leave now."
    finally:
        ctx.close()


def test_before_the_breach_explains_a_first_road_that_closes_before_the_deadline(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?event=0&case=highground")
    try:
        assert text(page, "#card-left") == "34h37min"
        assert "After 19 h 36 min this road is gone" in text(page, "#card-gone")
        legend = text(page, "#map-legend")
        assert "Will be cut by the flood" in legend and "Does not flood" in legend
        # the first road to close is labelled on the map, on one line, with its street and its
        # closing time after the breach from the plan
        labels = [x.replace("\u00a0", " ") for x in page.locator(".maplbl.road").all_text_contents()]
        assert "\u0411\u043e\u0433\u0434\u0430\u043d\u0430 \u0425\u043c\u0435\u043b\u044c\u043d\u0438\u0446\u044c\u043a\u043e\u0433\u043e \u0432\u0443\u043b\u0438\u0446\u044f \u00b7 19 h 36 min" in labels
        assert not any("closes" in x for x in labels)
    finally:
        ctx.close()
    ctx, page = open_app(browser, web_server, query="?event=0&case=oleshky")
    try:
        assert not page.query_selector("#card-gone")  # its first road closes after the deadline
    finally:
        ctx.close()


def test_places_sheet_before_the_breach_keeps_the_app_before_the_breach(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?event=0")
    try:
        page.click("#btn-places")
        assert page.get_attribute("#btn-before", "aria-pressed") == "true"
        assert not page.is_visible("#time-range") and not page.is_visible("#btn-time")
        page.click("#case-list .case[data-case='kherson']")
        page.wait_for_selector("body[data-ready='1'][data-map-ready='1']", timeout=60000)
        assert "event=0" in page.url and page.get_attribute("body", "data-state") == "calm"

        page.click("#btn-places")
        page.click("#btn-pick")
        assert text(page, "#card-headline") == "Tap your street on the map" and text(page, "#actions") == "Cancel"
        page.click("#map", position={"x": 150, "y": 120})
        assert "event=0" in page.url and page.get_attribute("body", "data-state") == "calm"

        page.click("#btn-places")
        page.click("#btn-after")
        assert page.is_visible("#time-range") and page.is_visible("#btn-time")
        assert page.get_attribute("#btn-after", "aria-pressed") == "true"
    finally:
        ctx.close()


def test_live_map_has_a_legend_and_the_first_road_label_has_a_clock_time(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        legend = text(page, "#map-legend")
        for chip in ("Your route", "Road closed", "Closes soon", "Flooded", "Safe ground"):
            assert chip in legend
        labels = page.locator(".maplbl.road").all_text_contents()
        assert any("closes 13:04" in x for x in labels)
    finally:
        ctx.close()


@pytest.mark.parametrize("case_id", [c for c, k in CASES if k == "leave"])
def test_example_place_title_says_the_minutes_the_app_shows(browser, web_server, case_id):
    """The title of an example place never rounds: its minutes or hours equal the big timer."""
    import re
    words = {"Half an hour": "30 minutes", "Two hours": "2 hours"}
    title = re.search(r'id: "%s".*?title: "([^"]+)"' % case_id, CASES_JS, flags=16).group(1)
    for k, v in words.items():
        title = title.replace(k, v)
    ctx, page = open_app(browser, web_server, query=f"?case={case_id}")
    try:
        shown = text(page, "#card-left")
        m = re.search(r"(\d+) minutes", title)
        h = re.search(r"(\d+) hours", title)
        if m:
            assert shown == f"{m.group(1)}min", (title, shown)
        elif h:
            assert shown == f"{h.group(1)}h", (title, shown)
        km = re.search(r"([\d.]+) km", title)
        if km:
            assert f"{km.group(1)} km" in text(page, "#card")
    finally:
        ctx.close()


def test_high_ground_card_gives_metres_not_a_drive(browser, web_server):
    import re
    # the refuge is the home street itself, a few metres away: go up, no route
    ctx, page = open_app(browser, web_server, query="?case=kherson&t=150000")
    try:
        assert page.get_attribute("body", "data-kind") == "refuge"
        card = text(page, "#card")
        assert text(page, "#card-headline") == "Go up."
        assert "by car" not in card and "0.0 km" not in card and "on foot" not in card
        assert "Way to high ground" not in text(page, "#map-legend")
    finally:
        ctx.close()
    # the refuge is 200 m along the home street: the sign says how far, not how to drive
    ctx, page = open_app(browser, web_server, query="?case=highground")
    try:
        card = text(page, "#card")
        assert text(page, "#card-headline") == "Go to high ground."
        assert "by car" not in card and "0.0 km" not in card
        assert re.fullmatch(r"\d+ m along your street to higher ground", text(page, "#card-dist"))
        legend = text(page, "#map-legend")
        assert "Way to high ground" in legend and "Your route" not in legend and "Safe ground" not in legend
    finally:
        ctx.close()


def test_map_labels_before_the_breach_are_one_line_and_few_on_a_narrow_map(browser, web_server):
    ctx = browser.new_context(viewport={"width": 360, "height": 740})
    page = ctx.new_page()
    try:
        page.goto(f"{web_server}/citizen/?event=0&case=oleshky")
        page.wait_for_selector("body[data-ready='1'][data-map-ready='1']", timeout=60000)
        labels = [x.replace("\u00a0", " ") for x in page.locator(".maplbl.road").all_text_contents()]
        assert 1 <= len(labels) <= 2
        assert "Річна вулиця · 10 h 14 min" in labels  # the card says it closes first at 10 h 14 min
        assert not any("closes" in x.lower() for x in labels)
    finally:
        ctx.close()


def test_steps_mark_only_the_step_with_the_first_road_to_close(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?event=0&case=kherson")
    try:
        page.click("#btn-steps")
        steps = page.locator("#steps li b").all_text_contents()
        assert all(a != b for a, b in zip(steps, steps[1:]))
        assert page.locator("#steps li.first").all_text_contents() == ["Острівське шосе"]
    finally:
        ctx.close()


def test_places_sheet_before_lists_time_to_leave_and_after_names_the_pick_moment(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?event=0")
    try:
        page.click("#btn-places")
        rows = {page.get_attribute(f"#case-list .case >> nth={i}", "data-case"): t.replace("\u00a0", " ")
                for i, t in enumerate(page.locator("#case-list .case span").all_text_contents())}
        assert rows["oleshky"] == "9 h 58 min to leave if the dam fails"  # the same as the card
        assert rows["safe"] == "Does not flood" and rows["dry"] == "Does not flood"
        assert text(page, "#btn-pick") == "Pick a point on the map"
        page.click("#btn-after")
        page.evaluate("() => { const r = document.querySelector('#time-range'); r.value = 7200; r.dispatchEvent(new Event('input')); }")
        assert text(page, "#btn-pick") == "Pick a point at T+2:00"
    finally:
        ctx.close()


def test_band_clock_names_the_day_after_the_day_of_the_breach(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?case=hola")  # 07 Jun 03:18
    try:
        assert text(page, "#band-clock") == "07 Jun 03:18"
        assert text(page, "#card-headline").startswith("Leave by 07 Jun ")
    finally:
        ctx.close()
    ctx, page = open_app(browser, web_server)
    try:
        assert text(page, "#band-clock") == "12:25"
    finally:
        ctx.close()


# ---------- your location: on the map, or automatic ----------

KHERSON = (46.62083, 32.57374)


def test_location_has_two_buttons_and_automatic_uses_the_device_position(browser, web_server):
    ctx, page = open_app(browser, web_server, geolocation=KHERSON)
    try:
        assert page.is_visible("#btn-loc-map") and page.is_visible("#btn-loc-auto")
        assert page.get_attribute("body", "data-loc") == "map"
        before = page.text_content("#card").strip()
        page.click("#btn-loc-auto")
        page.wait_for_function("document.body.dataset.loc === 'auto' && !document.querySelector('#loc-msg').hidden"
                               " && document.querySelector('#loc-msg').textContent.includes('GNSS')", timeout=15000)
        assert page.get_attribute("#btn-loc-auto", "aria-pressed") == "true"
        # the card now answers for the street under the device, in Kherson
        page.wait_for_function("t => document.querySelector('#card').textContent.trim() !== t", arg=before, timeout=15000)
        assert "Дорофєєва" in page.text_content("body")
        # choosing on the map takes over again
        page.click("#btn-loc-map")
        assert page.get_attribute("#btn-loc-map", "aria-pressed") == "true"
        assert page.get_attribute("#btn-loc-auto", "aria-pressed") == "false"
        assert page.get_attribute("body", "data-loc") == "map"
        assert page.has_attribute("body", "data-picking") if hasattr(page, "has_attribute") else page.evaluate("document.body.hasAttribute('data-picking')")
    finally:
        ctx.close()


def test_automatic_location_outside_the_plan_or_refused_says_so_and_keeps_the_place(browser, web_server):
    ctx, page = open_app(browser, web_server, geolocation=(50.45, 30.5))
    try:
        before = page.text_content("#card").strip()
        page.click("#btn-loc-auto")
        page.wait_for_function("document.querySelector('#loc-msg').textContent.includes('outside the area of this plan')", timeout=15000)
        assert page.get_attribute("#btn-loc-auto", "aria-pressed") == "false"
        assert page.text_content("#card-left").strip() == "23min"
    finally:
        ctx.close()
    ctx, page = open_app(browser, web_server)
    try:
        page.click("#btn-loc-auto")
        page.wait_for_function("document.querySelector('#loc-msg').textContent.includes('not available')", timeout=30000)
        assert page.get_attribute("#btn-loc-auto", "aria-pressed") == "false"
        assert page.text_content("#card-left").strip() == "23min"
    finally:
        ctx.close()


def test_resident_chooses_the_dam_and_gets_its_plan(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?event=0")
    try:
        assert page.evaluate("document.body.dataset.dam") == "kakhovka"
        options = page.eval_on_selector_all("#dam-select option", "els => els.map(e => e.textContent)")
        assert options[0].startswith("Kakhovka") and len(options) == 8
        page.select_option("#dam-select", "4012")
        page.wait_for_selector("body[data-dam='4012'][data-map-ready='1']", timeout=60000)
        assert "dam=4012" in page.url
        assert page.input_value("#dam-select") == "4012"
        assert "screening" in text(page, "#badge-hindcast")
        assert "Simplified plan" in text(page, "#plan-note")
        # the first place of another dam is a flooded street with a deadline and a way out
        assert page.evaluate("document.body.dataset.kind") == "leave"
        assert text(page, "#card-left") and text(page, "#card-dest")
        assert page.is_hidden("#btn-places") and page.query_selector("#btn-walk") is None
        # a home set here is kept for this dam only
        page.click("#btn-loc-map")
        page.click("#map", position={"x": 120, "y": 90})
        assert page.evaluate("localStorage.getItem('bc.home')") is None
        page.select_option("#dam-select", "")
        page.wait_for_selector("body[data-dam='kakhovka'][data-map-ready='1']", timeout=60000)
        assert "dam=" not in page.url
        assert page.is_visible("#btn-places")
    finally:
        ctx.close()


def test_position_near_another_dam_names_it(browser, web_server):
    ctx, page = open_app(browser, web_server, geolocation=(42.30, 12.95), query="?event=0")
    try:
        page.click("#btn-loc-auto")
        page.wait_for_function("document.getElementById('loc-msg').textContent.includes('dam')")
        assert "Turano dam" in text(page, "#loc-msg") or "Salto dam" in text(page, "#loc-msg")
    finally:
        ctx.close()
