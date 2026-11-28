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
        first = page.text_content("#card-first")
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
