"""Checks for the home page (web/index.html), the single link we hand to the jury."""

from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"


def test_home_links_to_both_apps_and_keeps_the_licence_line(browser, web_server):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{web_server}/")
        assert "Copernicus" in page.text_content("footer") and "OpenStreetMap" in page.text_content("footer")
        assert page.get_attribute("#open-console", "href") == "console/?demo=1"
        assert page.get_attribute("#open-citizen", "href") == "citizen/"
        text = page.text_content("body").lower()
        assert "synthetic" not in text and "hackathon" not in text
        assert page.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(255, 255, 255)"

        # the example places, each with a link into both apps
        cards = page.query_selector_all("#case-grid .case")
        assert len(cards) >= 10
        assert page.get_attribute("#case-grid .case[data-case='safe'] a", "href") == "citizen/?case=safe"

        # hindcast label, EU space strip, who it is for, and the entry before the breach
        assert page.text_content("#hindcast-tag").strip() == "HINDCAST 2023"
        space = page.text_content("#space")
        for name in ("Copernicus Sentinel", "Galileo EWSS", "Galileo OSNMA", "Galileo positioning"):
            assert name in space, name
        assert len(page.query_selector_all("#space a[href]")) == 4
        assert page.get_attribute("#space a:first-child", "href") == "#how"
        # each space link says what to do there
        assert len(page.query_selector_all("#space a .do")) == 4
        # the recompute on a new Sentinel scene is a design, not a running service
        assert "meant to trigger a recompute" in space
        who = page.text_content("#who")
        for name in ("Dam operators", "Civil protection", "Residents"):
            assert name in who, name
        # who it is for reads as a comparison, with no price and no contact address
        for buyer in ("operator", "civil", "resident"):
            card = page.text_content(f"#who [data-buyer='{buyer}']")
            assert "Today" in card and "With BreachClock" in card, buyer
        assert "one plan per dam" in page.text_content("#delivery")
        assert not re.search(r"[€$£]|@|\bprice|\bper month|\bsubscription", who, re.I)
        before = page.eval_on_selector_all("#before-breach a", "els => els.map(a => a.getAttribute('href'))")
        assert before == ["citizen/?event=0&case=oleshky", "console/?case=oleshky&t=0"]
        assert "Confirm the breach, get alerts per town" in page.text_content("#try")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

        # every internal link points at a page that exists
        hrefs = page.eval_on_selector_all("a[href]", "els => els.map(a => a.getAttribute('href'))")
        internal = [h for h in hrefs if not h.startswith(("http", "#"))]
        assert len(internal) >= 8
        for h in internal:
            assert (WEB / h.split("?")[0] / "index.html").is_file(), h

        # the live preview shows the resident app with its timer
        frame = page.frame_locator("#preview")
        frame.locator("body[data-ready='1']").wait_for(timeout=60000)
        assert frame.locator("#card-left").text_content().strip() == "23min"
        assert not errors
    finally:
        ctx.close()


def test_home_names_copernicus_and_galileo_above_the_fold(browser, web_server):
    for w, h in ((1440, 900), (1280, 720)):
        ctx = browser.new_context(viewport={"width": w, "height": h})
        page = ctx.new_page()
        try:
            page.goto(f"{web_server}/")
            line = page.text_content("#eu-line")
            assert "Copernicus" in line and "Galileo" in line
            assert page.evaluate("document.querySelector('#eu-line').getBoundingClientRect().bottom <= window.innerHeight"), (w, h)
        finally:
            ctx.close()


def test_home_numbers_are_the_ones_the_console_shows(browser, web_server):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    try:
        page.goto(f"{web_server}/")
        home = " ".join(" ".join(page.text_content(s) for s in ("#lead", "#story")).split())
        page.goto(f"{web_server}/console/")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        towns = {r[0]: r[1:] for r in page.eval_on_selector_all(
            "#towns tbody tr", "rows => rows.map(r => [...r.cells].map(c => c.textContent.trim()))")}
        zone_a = page.text_content("#zones tr[data-zone='A'] td:last-child").strip()
    finally:
        ctx.close()
    # the headline claim: the share of Oleshky streets cut off early, as the Towns table shows it
    assert f"{towns['Oleshky'][2]} of flooded streets in Oleshky" in home
    # the story: the earliest zone A deadline and first water on the roads of each town, copied exactly
    assert f"leave by {zone_a}" in home
    for town in ("Oleshky", "Hola Prystan", "Kherson"):
        assert f"of {town} at {towns[town][0]}" in home, town
    # no other time or share on the home page than those
    shown = set(re.findall(r"\d{2} Jun \d{2}:\d{2}|\d+%", home))
    allowed = {zone_a} | {v for row in towns.values() for v in row}
    assert shown <= allowed, shown - allowed


def test_home_on_a_phone_shows_the_hindcast_and_the_preview_and_opens_the_app(browser, web_server):
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    try:
        page.goto(f"{web_server}/")
        # the hindcast label is the first thing above the headline
        assert page.is_visible("#hindcast-tag")
        assert page.text_content("#hindcast-tag").strip() == "HINDCAST 2023"
        assert page.evaluate("document.querySelector('#hindcast-tag').getBoundingClientRect().bottom < 844")
        assert page.is_visible("#story")
        assert "6 June 2023" in page.text_content("#story")
        # the live preview sits below the buttons, with its caption
        assert page.is_visible(".phone") and page.is_visible(".phone figcaption")
        assert "Hindcast 2023" in page.text_content(".phone figcaption")
        assert page.evaluate("document.querySelector('.phone').getBoundingClientRect().top"
                             " >= document.querySelector('.cta').getBoundingClientRect().bottom")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        # on a phone the resident app is first and filled, the console is the outline button
        bg = "id => getComputedStyle(document.getElementById(id)).backgroundColor"
        assert page.evaluate(bg, "open-citizen") == page.evaluate("getComputedStyle(document.body).color")
        assert page.evaluate(bg, "open-console") in ("rgba(0, 0, 0, 0)", "transparent")
        assert page.evaluate("document.querySelector('#open-citizen').getBoundingClientRect().top"
                             " < document.querySelector('#open-console').getBoundingClientRect().top")
        page.click("#open-citizen")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert page.url.endswith("/citizen/")
        page.click("#demo-home")
        page.wait_for_selector("#open-console")
    finally:
        ctx.close()


def test_console_brand_leads_back_to_the_home_page(browser, web_server):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    try:
        page.goto(f"{web_server}/console/")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        page.click("#demo-home")
        page.wait_for_selector("#open-console")
    finally:
        ctx.close()


def test_site_has_no_absolute_paths_so_it_works_under_a_pages_subfolder():
    for f in ("index.html", "console/index.html", "citizen/index.html", "citizen/manifest.webmanifest"):
        text = (WEB / f).read_text("utf-8")
        for bad in ('href="/', 'src="/', '"start_url": "/'):
            assert bad not in text, f"{f} has an absolute path: {bad}"
