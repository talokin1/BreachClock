"""Checks for the home page (web/index.html), the single link we hand to the jury."""

from __future__ import annotations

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
        who = page.text_content("#who")
        for name in ("Dam operators", "Civil protection", "Residents"):
            assert name in who, name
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
        assert "Hindcast of 2023" in page.text_content(".phone figcaption")
        assert page.evaluate("document.querySelector('.phone').getBoundingClientRect().top"
                             " >= document.querySelector('.cta').getBoundingClientRect().bottom")
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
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
