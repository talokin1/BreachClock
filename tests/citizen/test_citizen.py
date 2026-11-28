"""Acceptance tests for the resident app (web/citizen), criteria AC-11.1 to AC-11.5.

They run on the SYNTHETIC demo plan from web/tools/make_synthetic.py.
Expected values: breach at 02:00 local, Orchard Lane deadline 4546 s (T+1:15:46) -> "Leave by 03:15",
range up to 7657 s -> 04:07, South Bridge closes at 4667 s -> 03:17.
The synthetic plan runs on a demo clock. "?t=3120" pins it to 02:52, so 23 min are left.
"?event=0" shows the screen before an event.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

PLAN = json.loads((Path(__file__).resolve().parents[2] / "web" / "synthetic" / "plan.json").read_text("utf-8"))
NODES = {n["node_id"]: n for n in PLAN["nodes"]}
HOUSE = NODES["F2"]  # Orchard Lane, the featured street
HOUSE_LONLAT = HOUSE["lonlat"]


LIVE = "?t=3120"


def open_app(browser, web_server, geolocation=None, query=LIVE):
    kwargs = {}
    if geolocation:
        kwargs = {"geolocation": {"longitude": geolocation[0], "latitude": geolocation[1]},
                  "permissions": ["geolocation"]}
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, **kwargs)
    page = ctx.new_page()
    page.goto(f"{web_server}/citizen/{query}")
    page.wait_for_selector("body[data-ready='1']")
    page.wait_for_selector("body[data-map-ready='1']")
    return ctx, page


def go_offline_and_reload(ctx, page):
    page.wait_for_selector("body[data-offline-ready='1']")
    # make sure the service worker controls the page before cutting the network
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    ctx.set_offline(True)
    page.reload()
    page.wait_for_selector("body[data-ready='1']")
    page.wait_for_selector("body[data-map-ready='1']")


def test_plan_is_marked_synthetic():
    assert PLAN["synthetic"] is True
    assert HOUSE["deadline_s"] == 4546


def test_ac_11_1_works_in_airplane_mode(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        go_offline_and_reload(ctx, page)
        assert page.text_content("#card-headline").strip() == "Leave by 03:15"
        assert page.text_content("#card-left").strip() == "23min"
        assert page.is_visible("#net-status") and page.text_content("#net-status").strip() == "Offline"
        assert page.is_visible("#map canvas")
    finally:
        ctx.close()


def test_ac_11_2_card_shows_deadline_exit_road_and_first_closing_road(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        assert page.text_content("#card-headline").strip() == "Leave by 03:15"
        assert page.text_content("#card-left").strip() == "23min"
        assert page.text_content("#card-dest").strip() == "High ground south"
        via = page.text_content("#card-via")
        assert "Orchard Lane" in via and "South Bridge" in via and "Ridge Road South" in via
        first = page.text_content("#card-first")
        assert "South Bridge closes at 03:17" in first and "in 25 min" in first
        assert "Latest 04:07" in page.text_content("#card-range")
        assert page.is_visible("#badge-synthetic") and "synthetic" in page.text_content("#badge-synthetic")
        assert not page.is_visible("#net-status")
    finally:
        ctx.close()


def test_ac_11_3_position_visible_on_route_without_network(browser, web_server):
    near_house = [HOUSE_LONLAT[0] + 0.0005, HOUSE_LONLAT[1]]
    ctx, page = open_app(browser, web_server, geolocation=near_house)
    try:
        go_offline_and_reload(ctx, page)
        page.wait_for_selector("#pos-status[data-mode='gnss']")
        assert page.is_visible(".me-dot")
        assert not page.eval_on_selector(".me-dot", "el => el.classList.contains('sim')")
    finally:
        ctx.close()


def test_ac_11_3_far_fix_is_labelled_simulated(browser, web_server):
    ctx, page = open_app(browser, web_server, geolocation=[30.5, 50.45])
    try:
        page.wait_for_selector("#pos-status[data-mode='simulated']")
        assert "SIMULATED" in page.text_content("#pos-status")
    finally:
        ctx.close()


def test_ac_11_4_position_and_profile_are_not_sent(browser, web_server):
    near_house = [HOUSE_LONLAT[0] + 0.0005, HOUSE_LONLAT[1]]
    ctx = browser.new_context(geolocation={"longitude": near_house[0], "latitude": near_house[1]},
                              permissions=["geolocation"])
    requests = []
    ctx.on("request", lambda r: requests.append(r))
    page = ctx.new_page()
    try:
        page.goto(f"{web_server}/citizen/{LIVE}")
        page.wait_for_selector("body[data-map-ready='1']")
        page.wait_for_selector("#pos-status[data-mode='gnss']")
        page.click("#btn-walk")
        page.click("#btn-car")
        page.click("#btn-home-live")
        page.click("#map", position={"x": 60, "y": 60})  # set a new home on the map
        assert page.evaluate("localStorage.getItem('bc.home')") not in (None, "F2")
        page.wait_for_timeout(500)
        assert requests, "expected the app to load its files"
        allowed = {"/citizen/", "/citizen/index.html", "/citizen/app.js", "/citizen/style.css",
                   "/citizen/manifest.webmanifest", "/citizen/icon.svg", "/citizen/sw.js",
                   "/shared/plan.js", "/shared/tokens.css",
                   "/vendor/overpass/overpass-latin-wght-normal.woff2",
                   "/vendor/overpass/overpass-mono-latin-wght-normal.woff2",
                   "/vendor/maplibre-gl/maplibre-gl.js",
                   "/vendor/maplibre-gl/maplibre-gl.css", "/synthetic/plan.json"}
        for r in requests:
            if r.url.startswith("blob:") or r.url.startswith("data:"):
                continue  # MapLibre worker created in memory, no network
            assert r.method == "GET", f"unexpected {r.method} {r.url}"
            assert r.url.startswith(web_server), f"request to another host: {r.url}"
            path, _, query = r.url[len(web_server):].partition("?")
            assert query in ("", LIVE[1:]), f"unexpected query in {r.url}"
            assert path in allowed, f"unexpected request {path}"
            assert not r.post_data
    finally:
        ctx.close()


def test_ac_11_5_no_car_switch_gives_walking_route_and_own_deadline(browser, web_server):
    ctx, page = open_app(browser, web_server)
    try:
        walk = HOUSE["deadline_s_walk"]
        assert walk is not None and walk != HOUSE["deadline_s"]
        ctx.close()
        # 02:05, both profiles still have time, each with its own deadline
        ctx, page = open_app(browser, web_server, query="?t=300")
        car_headline = page.text_content("#card-headline").strip()
        car_left = page.text_content("#card-left").strip()
        page.click("#btn-walk")
        assert page.text_content("#card-headline").strip() != car_headline
        assert page.text_content("#card-left").strip() != car_left
        assert "on foot" in page.text_content("#card")
        assert page.get_attribute("#btn-walk", "aria-pressed") == "true"
    finally:
        ctx.close()


@pytest.mark.parametrize("node_id,kind", [("E3", "safe"), ("I1", "no_route")])
def test_safe_and_no_route_cards(browser, web_server, node_id, kind):
    ctx, page = open_app(browser, web_server)
    try:
        page.evaluate(f"localStorage.setItem('bc.home', '{node_id}')")
        page.reload()
        page.wait_for_selector("body[data-ready='1']")
        assert page.get_attribute("body", "data-kind") == kind
        assert page.text_content("#card-headline").strip() == {"safe": "Stay here.", "no_route": "Go up."}[kind]
    finally:
        ctx.close()


def test_before_an_event_shows_time_after_breach_and_route_steps(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?event=0")
    try:
        assert page.get_attribute("body", "data-state") == "calm"
        assert not page.is_visible("#band")
        assert page.is_visible("#alert-status")
        assert page.text_content("#card-left").strip() == "1h15min"
        assert "South Bridge closes first" in page.text_content("#card-first")
        page.click("#btn-steps")
        assert "South Bridge" in page.text_content("#steps")
    finally:
        ctx.close()


def test_after_the_deadline_the_card_says_go_up(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?t=4600")  # deadline 4546 s has passed
    try:
        assert page.get_attribute("body", "data-kind") == "no_route"
        assert page.text_content("#band-text").strip() == "No safe road left"
    finally:
        ctx.close()


def test_dark_theme_uses_dark_ground(browser, web_server):
    ctx, page = open_app(browser, web_server, query="?t=3120&theme=dark")
    try:
        assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(18, 18, 18)"
    finally:
        ctx.close()
