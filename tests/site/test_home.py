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
        assert "Set an evacuation point" in page.text_content("#try")
        assert "mode=" not in page.inner_html("main")
        links = page.eval_on_selector_all("#space a", "els => els.map(a => a.getAttribute('href'))")
        assert "panel=alerts" in links[1] and "panel=reports" in links[2]
        assert page.get_attribute("#try a[href^='damage/']", "href") == "damage/"
        assert page.get_attribute("#try a[href^='dams/']", "href") == "dams/"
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
        zone_a = page.text_content("#ranking tbody tr:first-child td:nth-child(2)").strip()
    finally:
        ctx.close()
    # the headline claim: the share of Oleshky streets cut off early, as the Towns table shows it
    assert f"{towns['Oleshky'][2]} of flooded streets in Oleshky" in home
    # the story: the earliest deadline of the plan and first water on the roads of each town, copied exactly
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


def test_damage_page_shows_the_numbers_of_the_result_files(browser, web_server):
    import json
    poland = json.loads((WEB / "data" / "damage" / "poland_2024.json").read_text("utf-8"))
    kakhovka = json.loads((WEB / "data" / "damage" / "kakhovka_2023.json").read_text("utf-8"))
    b = poland["pooled"]["sentinel2"]["building"]
    ctx = browser.new_context(viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{web_server}/damage/")
        page.wait_for_selector("body[data-ready='1']", timeout=30000)
        assert page.text_content("#kpi-pod").strip() == f"{round(b['POD'] * 100)}%"
        assert page.text_content("#kpi-far").strip() == f"{round(b['FAR'] * 100)}%"
        assert page.text_content("#kpi-destroyed").strip() == "72 of 80"
        assert f"{b['hits']:,} of {b['reference_affected']:,}" in page.text_content("#kpis")
        assert len(page.query_selector_all("#towns tbody tr")) == len(poland["towns"]) == 8
        assert len(page.query_selector_all("#settlements tbody tr")) == len(kakhovka["settlements"]) == 7
        text = page.text_content("main")
        # the case where the method fails is on the page, labelled as a hindcast
        assert "No skill here" in text and "HINDCAST 2023" in text
        c = kakhovka["comparison"]["sentinel2"]
        assert f"{c['flagged_share_controls'] * 100:.1f}%" in page.text_content("#kakhovka")
        assert "Copernicus Emergency Management Service" in text and "OpenStreetMap" in text
        for img in page.query_selector_all(".figs img"):
            assert (WEB / "damage" / img.get_attribute("src")).is_file()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.click("#demo-home")
        page.wait_for_selector("#open-console")
        assert not errors
    finally:
        ctx.close()


def test_dams_page_lists_the_eu_dams_and_opens_one_with_its_layers(browser, web_server):
    import json
    flood = WEB / "data" / "flood"
    eu = json.loads((flood / "eu" / "index.json").read_text("utf-8"))
    salto = json.loads((flood / "cems" / "salto" / "compare.json").read_text("utf-8"))
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{web_server}/dams/?tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert len(page.query_selector_all("#dams tbody tr")) == len(eu["dams"]) == 113
        for k in ("ok", "warn", "fail"):
            assert page.text_content(f"#kpi-{k}").strip() == str(eu["qa_counts"][k])
        text = page.text_content("body")
        assert "not an official emergency plan" in text and "SCREENING, NOT AN EMERGENCY PLAN" in text
        # the first row is the dam with most people reached within the hour
        top = max((d for d in eu["dams"] if d["qa"] != "fail"), key=lambda d: d["pop_first_water_lt1h"] or 0)
        assert page.text_content("#dams tbody tr:first-child td").strip().startswith(top["name"])
        # runs that failed their checks are at the bottom of the list
        marks = page.eval_on_selector_all("#dams tbody tr", "rs => rs.map(r => !!r.querySelector('.qa.fail'))")
        assert marks[-eu["qa_counts"]["fail"]:] == [True] * eu["qa_counts"]["fail"] and not any(marks[:-eu["qa_counts"]["fail"]])
        # no Ukrainian dam in the screening
        assert "Ukraine" not in {d["country"] for d in eu["dams"]}
        page.select_option("#country", "Italy")
        assert len(page.query_selector_all("#dams tbody tr")) == sum(1 for d in eu["dams"] if d["country"] == "Italy")

        # Salto: the model next to Copernicus EMS, layer by layer
        page.click(f"#dams tr[data-gid='{salto['gid']}']")
        page.wait_for_function("document.body.dataset.flood.endsWith('worst.png')", timeout=30000)
        page.click("[data-layer='cems']")
        page.wait_for_function("document.body.dataset.flood.endsWith('cems.png')", timeout=30000)
        assert page.text_content("#dam-name").strip().startswith("Salto")
        assert [b.get_attribute("data-layer") for b in page.query_selector_all("#layers .btn")] == [
            "arrival", "depth", "cems", "matched", "worst"]
        assert len(page.query_selector_all("#towns tbody tr")) == len(salto["towns"])
        assert f"{round(salto['stats']['share_ahead'] * 100)}%" in page.text_content("#cems-stats")
        page.click("[data-layer='worst']")
        page.wait_for_function("document.body.dataset.flood.endsWith('worst.png')", timeout=30000)
        assert "dam=" in page.url
        page.click("#back")
        assert len(page.query_selector_all("#dams tbody tr")) == sum(1 for d in eu["dams"] if d["country"] == "Italy")
        assert not errors
    finally:
        ctx.close()


def test_dams_page_opens_an_ensemble_a_failed_run_and_the_two_checks(browser, web_server):
    import json
    flood = WEB / "data" / "flood"
    eu = json.loads((flood / "eu" / "index.json").read_text("utf-8"))
    malpasset = json.loads((flood / "malpasset" / "malpasset.json").read_text("utf-8"))
    bimont = json.loads((flood / "ppi" / "bimont.json").read_text("utf-8"))
    no_map = next(d for d in eu["dams"] if not (flood / "eu" / str(d["gid"]) / "arrival.png").is_file())
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{web_server}/dams/?dam=3866&tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        page.wait_for_function("document.body.dataset.flood.endsWith('earliest.png')", timeout=30000)
        assert [b.get_attribute("data-layer") for b in page.query_selector_all("#layers .btn")] == [
            "arrival", "depth", "earliest", "median", "latest"]
        assert "Earliest" in page.text_content("#towns thead")

        page.goto(f"{web_server}/dams/?dam={no_map['gid']}&tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert "FAIL" in page.text_content("#dam-name")
        assert page.get_attribute("body", "data-flood") == ""

        page.goto(f"{web_server}/dams/?check=malpasset&tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        rows = page.eval_on_selector_all("#transformers tbody tr", "rs => rs.map(r => r.textContent)")
        assert len(rows) == 3
        for t, row in zip(malpasset["transformers"], rows):
            assert f"{int(t['observed_s']):,} s" in row and f"{int(t['model_s']):,} s" in row

        page.goto(f"{web_server}/dams/?check=bimont&tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert len(page.query_selector_all("#ppi tbody tr")) == len(bimont["points"])
        page.click("#back")
        assert len(page.query_selector_all("#dams tbody tr")) == 113
        page.click("#demo-home")
        page.wait_for_selector("#open-console")
        assert not errors
    finally:
        ctx.close()


def test_dams_page_switches_between_dams_from_the_header_and_back_to_kakhovka(browser, web_server):
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{web_server}/dams/?dam=4012&tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        assert page.is_visible("#switch")
        assert page.evaluate("document.querySelector('#switch').value") == "dam:4012"
        values = page.eval_on_selector_all("#switch option", "os => os.map(o => o.value)")
        assert values[1] == "kakhovka" and values[-1] == "all" and len([v for v in values if v.startswith("dam:")]) == 7
        # on to another dam, without going back to the list
        page.select_option("#switch", "dam:3866")
        page.wait_for_function("document.querySelector('#dam-name').textContent.trim().startsWith('Monteynard')", timeout=30000)
        assert "dam=3866" in page.url
        page.select_option("#switch", "all")
        assert len(page.query_selector_all("#dams tbody tr")) == 113
        page.select_option("#switch", "kakhovka")
        page.wait_for_url(re.compile(r"/console/"), timeout=30000)
        assert not errors
    finally:
        ctx.close()


def test_dams_page_shows_the_way_to_safe_ground_on_another_dam(browser, web_server):
    import json
    plan = json.loads((WEB / "data" / "flood" / "routes" / "4012.json").read_text("utf-8"))
    n, meta = plan["index"]["nodes"], plan["meta"]
    assert meta["margin_s"] == 900 and meta["safe_buffer_m"] == 500 and meta["synthetic"] is False
    # a flooded road point with time to leave, and a safe one
    i = max((k for k in range(len(n["lat"])) if n["deadline"][k]), key=lambda k: n["deadline"][k] if n["deadline"][k] < 7200 else 0)
    safe = n["safe"].index(1)
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{web_server}/dams/?dam=4012&lat={n['lat'][i]}&lon={n['lon'][i]}&tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        page.wait_for_selector("body[data-plan='4012']", timeout=60000)
        assert page.get_attribute("body", "data-route") == "leave"
        d = n["deadline"][i]
        assert page.text_content("#route-deadline").strip() == f"T+{d // 3600}:{d % 3600 // 60:02d}"
        assert "km" in page.text_content("#route-via") and "by car" in page.text_content("#route-via")
        rule = page.text_content("#route-rule")
        assert "Simplified plan" in rule and "has not been run for this dam" in rule and "OpenStreetMap" in rule
        # later than the last moment to leave, the same place has no road out
        page.evaluate("s => { const el = document.querySelector('#route-time'); el.value = s; el.dispatchEvent(new Event('input', {bubbles: true})); }",
                      (d + meta["margin_s"]) // 300 * 300 + 600)
        assert page.get_attribute("body", "data-route") in ("nowhere", "last")
        # a place on safe ground says so
        page.goto(f"{web_server}/dams/?dam=4012&lat={n['lat'][safe]}&lon={n['lon'][safe]}&tiles=0")
        page.wait_for_selector("body[data-plan='4012']", timeout=60000)
        assert page.text_content("#route-deadline").strip() == "Safe ground"
        # a dam without a road plan has no route section
        page.goto(f"{web_server}/dams/?dam=1321&tiles=0")
        page.wait_for_selector("body[data-ready='1']", timeout=60000)
        page.wait_for_timeout(500)
        assert page.query_selector("#route-sec") is None
        assert not errors
    finally:
        ctx.close()


def test_dams_page_shows_the_kakhovka_hindcast_of_the_flood_model(browser, web_server):
    import json
    k = json.loads((WEB / "data" / "flood" / "kakhovka" / "kakhovka.json").read_text("utf-8"))
    assert k["label"] == "hindcast 2023"
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    try:
        page.goto(f"{web_server}/dams/?check=kakhovka&tiles=0")
        page.wait_for_selector("body[data-ready='1'][data-view='kakhovka']", timeout=60000)
        assert "HINDCAST 2023" in page.text_content("#panel")
        last = [s for s in k["narrowing"] if s["step"] == "S3"][0]
        assert page.text_content("#k-runs") == f"{len(last['active'])} of {len(k['members'])}"
        assert len(page.query_selector_all("#k-members tbody tr")) == len(k["members"])
        assert len(page.query_selector_all("#k-points tbody tr")) == len(k["points"])
        page.wait_for_function("document.body.dataset.flood.includes('kakhovka/steps/S3/earliest.png')")
        page.click("[data-kstep='prior']")
        page.click("[data-klayer='flood_duration']")
        page.wait_for_function("document.body.dataset.flood.includes('kakhovka/envelope/duration.png')")
        assert page.text_content("#k-runs") == f"{len(k['members'])} of {len(k['members'])}"
    finally:
        page.close()
