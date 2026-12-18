"""The memory map is a radial hierarchy (2026-11-20, the owner's request).

The hub (you) sits at the centre; the major things -- marked major, or, when
none is marked, the hub's most connected neighbours -- sit evenly on an inner
ring; everything else sits beyond them, on the side of the major it belongs
to. The hub is the largest dot, a major smaller, the rest smaller still. The
owner: the major nodes "hide within the many nodes available".

Reached by the sidebar, in English and Arabic; positions read from the page's
own map (``window._v2gGetNodePos``, ``window._v2gGetRings``) once it settles.
"""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Iterator

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    Script,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

MAJORS = {
    "kazma": ["langgraph", "telegram", "arabic", "swarm"],
    "shipx": ["shipping", "kuwait", "drivers", "invoices"],
    "kca": ["members", "events", "venue", "budget"],
}
HUB_ONLY = ["coffee", "running", "chess"]


@pytest.fixture
def harness() -> Iterator[Harness]:
    with unified_turn_server(Script(steps=[], final="ok")) as h:
        yield h


def _seed(*, marked: bool) -> None:
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.schema_v2 import ensure_primary_schema
    from kazma_core.paths import primary_memory_db

    c = sqlite3.connect(primary_memory_db())
    try:
        ensure_primary_schema(c)
        now = time.time()
        names = list(MAJORS) + [o for objs in MAJORS.values() for o in objs] + HUB_ONLY
        for name in names:
            major = 1 if marked and name in MAJORS else 0
            c.execute("INSERT OR IGNORE INTO entities (id, tenant_id, type, name, aliases_json, is_high_stakes, "
                      "is_major, metadata_json) VALUES (?, 'default', 'concept', ?, '[]', 0, ?, '{}')",
                      (name, name.title(), major))
        c.commit()
        turn = 0
        for major, objects in MAJORS.items():
            turn += 1
            mutate_belief(c, "user", "works_on", major, predicate_type="set", extraction_method="user_stated",
                          source_session="chat-a", source_turn=turn, now=now - 900 + turn, private=True)
            for obj in objects:
                turn += 1
                mutate_belief(c, major, "involves", obj, predicate_type="set", extraction_method="user_stated",
                              source_session="chat-a", source_turn=turn, now=now - 900 + turn, private=True)
        for obj in HUB_ONLY:
            turn += 1
            mutate_belief(c, "user", "likes", obj, predicate_type="set", extraction_method="user_stated",
                          source_session="chat-a", source_turn=turn, now=now - 900 + turn, private=True)
    finally:
        c.close()


def _open_memory(browser, harness: Harness, lang: str, *, width: int = 1400, theme: str = ""):
    host = harness.base.split("//", 1)[1].split(":", 1)[0]
    height = 844 if width < 600 else 1000
    context = browser.new_context(viewport={"width": width, "height": height}, locale="en-US")
    context.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
    pg = context.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
    open_pages(pg)
    pg.locator("a.nav-link[href='/memory']").first.click()
    pg.wait_for_function("location.pathname === '/memory'", timeout=15000)
    if theme:
        pg.evaluate("t => document.documentElement.setAttribute('data-theme', t)", theme)
    pg.wait_for_function("() => window._v2gGetView && window._v2gGetView() && window._v2gGetView().dots >= 10", timeout=30000)
    pg.wait_for_function("() => window._v2gGetView().settled", timeout=60000)
    return context, pg, errors


def _layout(pg) -> dict:
    return pg.evaluate("""() => {
        const rings = window._v2gGetRings();
        const ids = ['user', 'kazma', 'shipx', 'kca', 'langgraph', 'telegram', 'arabic', 'swarm',
                     'shipping', 'kuwait', 'drivers', 'invoices', 'members', 'events', 'venue', 'budget',
                     'coffee', 'running', 'chess'];
        const pos = {};
        ids.forEach(id => { pos[id] = window._v2gGetNodePos(id); });
        return { rings, pos };
    }""")


def _polar(origin: dict, p: dict) -> tuple[float, float]:
    dx, dy = p["x"] - origin["x"], p["y"] - origin["y"]
    return math.hypot(dx, dy), math.atan2(dy, dx)


def _angle_gap(a: float, b: float) -> float:
    d = abs(a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_you_at_the_centre_the_majors_on_their_ring_the_rest_beyond(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _seed(marked=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, pg, errors = _open_memory(browser, harness, lang)
            got = _layout(pg)
            rings, pos = got["rings"], got["pos"]
            assert rings["hub"] == "user", rings
            assert sorted(rings["majors"]) == ["kazma", "kca", "shipx"], rings
            hub = pos["user"]
            assert hub["rank"] == 1 and all(pos[m]["rank"] == 2 for m in MAJORS)
            # The hub is the largest dot, a major smaller, the rest smaller still.
            minor_sizes = [pos[o]["r"] for objs in MAJORS.values() for o in objs if pos[o]]
            assert hub["r"] > max(pos[m]["r"] for m in MAJORS) > max(minor_sizes), (hub, minor_sizes)
            # The majors sit on the inner ring, evenly spaced around the hub.
            polar = {m: _polar(hub, pos[m]) for m in MAJORS}
            for m, (dist, _ang) in polar.items():
                assert 0.6 * rings["r2"] < dist < 1.4 * rings["r2"], (m, dist, rings["r2"])
            angles = sorted(a for _d, a in polar.values())
            gaps = [_angle_gap(angles[i], angles[(i + 1) % 3]) for i in range(3)]
            assert min(gaps) > math.radians(70), [math.degrees(g) for g in gaps]
            # Everything else is beyond the majors...
            farthest_major = max(d for d, _a in polar.values())
            minors = {o: _polar(hub, pos[o]) for objs in MAJORS.values() for o in objs if pos[o]}
            beyond = sum(1 for d, _a in minors.values() if d > farthest_major)
            assert beyond >= 0.8 * len(minors), (beyond, len(minors))
            # ...on the side of the major it belongs to.
            right_side = 0
            for major, objects in MAJORS.items():
                for obj in objects:
                    _d, ang = minors[obj]
                    nearest = min(MAJORS, key=lambda m: _angle_gap(ang, polar[m][1]))
                    right_side += nearest == major
            assert right_side >= 0.75 * len(minors), (right_side, len(minors))
            assert errors == [], errors
            context.close()
        finally:
            browser.close()


def test_with_nothing_marked_the_most_connected_stand_in(harness: Harness) -> None:
    from playwright.sync_api import sync_playwright

    _seed(marked=False)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, pg, errors = _open_memory(browser, harness, "en")
            rings = _layout(pg)["rings"]
            # The three projects hold five lines each; the hub's likes one.
            assert sorted(rings["majors"]) == ["kazma", "kca", "shipx"], rings
            assert errors == [], errors
            context.close()
        finally:
            browser.close()


# ── The Cytoscape map (2026-12-14, queue item 27) ───────────────────────
#
# The owner chose the prototype's design: Rings by default and Organic as
# the second layout, hover focus, the details panel (a bottom sheet on a
# phone), folded search in both languages, and eight effects, each with a
# switch in the Effects menu. Each check below reads the map through
# ``window._v2gGetMap()`` / ``_v2gGetView()``: the old canvas map had
# neither the layouts, the Effects menu nor the map object, so every check
# here fails on it (the negative control is the old code itself).

RICH_MAJORS = {
    "kazma": ("كاظمه", "project", ["langgraph", "telegram", "arabic_ui"]),
    "sara": ("سارة العلي", "person", ["salmiya", "noura", "reading"]),
    "shipx": ("ShipX", "project", ["drivers", "invoices", "kuwait_city"]),
}
RICH_NAMES = {
    "langgraph": "LangGraph", "telegram": "Telegram", "arabic_ui": "الواجهة العربية", "salmiya": "السالمية",
    "noura": "نورة", "reading": "القراءة", "drivers": "Drivers", "invoices": "الفواتير", "kuwait_city": "مدينة الكويت",
    "coffee": "قهوة", "chess": "Chess",
}
#: Facts whose value is text or a literal: notes on their subject, never dots.
TEXT_FACTS = [
    ("sara", "email_is", "sara@example.com"),
    ("kazma", "noted", "The memory map draws Arabic labels in their own direction and keeps every fact reachable"),
    ("user", "age", "42"),
    ("user", "prefers_tea", "true"),
]
#: Learned within the last days: the new-facts pulse marks them.
RECENT = {"invoices", "noura"}
DAY = 86400


def _seed_rich() -> None:
    from kazma_core.memory.belief_mutation import mutate_belief
    from kazma_core.memory.schema_v2 import ensure_primary_schema
    from kazma_core.paths import primary_memory_db

    c = sqlite3.connect(primary_memory_db())
    try:
        ensure_primary_schema(c)
        now = time.time()
        for eid, (name, etype, _objs) in RICH_MAJORS.items():
            c.execute("INSERT OR IGNORE INTO entities (id, tenant_id, type, name, aliases_json, is_high_stakes, "
                      "is_major, metadata_json) VALUES (?, 'default', ?, ?, '[]', 0, 1, '{}')", (eid, etype, name))
        for eid, name in RICH_NAMES.items():
            etype = "person" if eid == "noura" else ("location" if eid in ("salmiya", "kuwait_city") else "concept")
            c.execute("INSERT OR IGNORE INTO entities (id, tenant_id, type, name, aliases_json, is_high_stakes, "
                      "is_major, metadata_json) VALUES (?, 'default', ?, ?, '[]', 0, 0, '{}')", (eid, etype, name))
        c.commit()
        turn = 0
        for n, (major, (_name, _t, objects)) in enumerate(RICH_MAJORS.items()):
            turn += 1
            mutate_belief(c, "user", "works_on", major, predicate_type="set", extraction_method="user_stated",
                          source_session="chat-a", source_turn=turn, now=now - (90 - n) * DAY, private=True)
            for k, obj in enumerate(objects):
                turn += 1
                when = now - (1 + k) * DAY if obj in RECENT else now - (60 - 10 * k - n) * DAY
                mutate_belief(c, major, "involves", obj, predicate_type="set", extraction_method="user_stated",
                              source_session="chat-a", source_turn=turn, now=when, private=True)
        for k, obj in enumerate(("coffee", "chess")):
            turn += 1
            mutate_belief(c, "user", "likes", obj, predicate_type="set", extraction_method="user_stated",
                          source_session="chat-a", source_turn=turn, now=now - (40 + k) * DAY, private=True)
        for subject, pred, text in TEXT_FACTS:
            turn += 1
            mutate_belief(c, subject, pred, text, predicate_type="set", extraction_method="user_stated",
                          source_session="chat-a", source_turn=turn, now=now - 20 * DAY, private=True)
        turn += 1
        mutate_belief(c, "sara", "knows", "drivers", predicate_type="set", extraction_method="user_stated",
                      source_session="chat-a", source_turn=turn, now=now - 30 * DAY, private=True)
    finally:
        c.close()


def _click_node(pg, node_id: str, *, button: str = "left", clicks: int = 1, shift: bool = False,
                upper: bool = False) -> None:
    """A real click on a dot, where the map draws it (brought into view first,
    as a person scrolls and pans to it)."""
    pg.locator("#v2g-map").scroll_into_view_if_needed()
    pg.evaluate("""(id) => {
        const cy = window._v2gGetMap().cy(), n = cy.getElementById(id), r = cy.container().getBoundingClientRect();
        const p = n.renderedPosition();
        if (p.x < 30 || p.y < 30 || p.x > r.width - 30 || p.y > r.height - 30) cy.center(n);
    }""", node_id)
    if upper:  # above where a phone's details sheet opens
        pg.evaluate("""(id) => { const cy = window._v2gGetMap().cy(), r = cy.container().getBoundingClientRect();
            const p = cy.getElementById(id).renderedPosition();
            cy.panBy({ x: r.width / 2 - p.x, y: 28 - p.y }); }""", node_id)
    at = pg.evaluate("""(id) => {
        const r = document.getElementById('v2g-map').getBoundingClientRect();
        const p = window._v2gGetNodePos(id).rendered;
        return { x: r.left + p.x, y: r.top + p.y };
    }""", node_id)
    if shift:
        pg.keyboard.down("Shift")
    pg.mouse.click(at["x"], at["y"], button=button, click_count=clicks)
    if shift:
        pg.keyboard.up("Shift")


def _settle(pg) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    try:
        pg.wait_for_function("() => window._v2gGetView().settled", timeout=30000)
    except PlaywrightTimeout:
        state = pg.evaluate("""() => { const cy = window._v2gGetMap().cy();
            return { view: window._v2gGetView(), animated: cy.elements().filter(e => e.animated()).map(e => e.id()) }; }""")
        raise AssertionError(f"the map never settled: {state}") from None


def _cy(pg, expr: str, arg=None):
    """Evaluate *expr* with ``cy`` (the Cytoscape instance) in scope."""
    return pg.evaluate("(arg) => { const cy = window._v2gGetMap().cy(); return (" + expr + "); }", arg)


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_map_draws_rings_then_organic_with_arabic_labels(harness: Harness, lang: str, width: int) -> None:
    from playwright.sync_api import sync_playwright

    _seed_rich()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, pg, errors = _open_memory(browser, harness, lang, width=width)
            view = pg.evaluate("() => window._v2gGetView()")
            assert view["layout"] == "rings", view
            assert pg.locator("[data-v2g-layout='rings']").get_attribute("aria-pressed") == "true"
            # Cytoscape draws the map (its canvases sit in #v2g-map).
            assert pg.locator("#v2g-map canvas").count() >= 1
            # The Arabic names are the labels drawn, and they take room on the map.
            labels = _cy(pg, """['kazma', 'sara', 'user'].map(id => {
                const n = cy.getElementById(id);
                const withL = n.renderedBoundingBox({ includeLabels: true });
                const noL = n.renderedBoundingBox({ includeLabels: false });
                return { label: n.style('label').split('\\n')[0], extra: withL.h - noL.h, visible: n.visible() };
            })""")
            assert labels[0]["label"] == "كاظمه" and labels[1]["label"] == "سارة العلي", labels
            assert all(x["visible"] and x["extra"] > 4 for x in labels), labels
            if width < 600:
                # A phone opens on you and the major things, their names readable.
                inview = _cy(pg, """cy.nodes('[?hub], [?major]').every(n => {
                    const p = n.renderedPosition(), r = cy.container().getBoundingClientRect();
                    return p.x >= 0 && p.y >= 0 && p.x <= r.width && p.y <= r.height; })""")
                assert inview
            # Rings: you in the centre.
            hub = pg.evaluate("() => window._v2gGetNodePos('user')")
            assert abs(hub["x"]) < 1 and abs(hub["y"]) < 1, hub
            before = pg.evaluate("() => window._v2gGetNodePos('langgraph')")
            pg.locator("[data-v2g-layout='organic']").click()
            pg.wait_for_function("() => window._v2gGetView().layout === 'organic'")
            _settle(pg)
            after = pg.evaluate("() => window._v2gGetNodePos('langgraph')")
            assert (before["x"], before["y"]) != (after["x"], after["y"])
            assert pg.locator("[data-v2g-layout='organic']").get_attribute("aria-pressed") == "true"
            pg.locator("[data-v2g-layout='rings']").click()
            pg.wait_for_function("() => window._v2gGetView().layout === 'rings'")
            _settle(pg)
            hub = pg.evaluate("() => window._v2gGetNodePos('user')")
            assert abs(hub["x"]) < 1 and abs(hub["y"]) < 1, hub
            # Show all brings every dot into view.
            pg.click("#v2g-fit")
            view = pg.evaluate("() => window._v2gGetView()")
            assert view["inView"] == view["dots"], view
            assert errors == [], errors
            context.close()
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_each_effect_has_its_switch_and_does_what_it_says(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    _seed_rich()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, pg, errors = _open_memory(browser, harness, lang, width=1280)
            pg.locator("#console").scroll_into_view_if_needed()
            pg.click("#v2g-fx-menu > summary")
            boxes = pg.locator("#v2g-fx-menu input[data-fx]")
            assert sorted(boxes.evaluate_all("els => els.map(e => e.dataset.fx)")) == sorted(
                ["bloom", "lift", "turn", "pulse", "path", "guides", "photo"])
            assert pg.locator("#v2g-fx-grow").is_visible()
            # Each switch's words are the catalog's, in the page's language.
            names = pg.locator("#v2g-fx-menu .mem-fx-item span").all_inner_texts()
            assert ("تدوير الحلقة" in names) == (lang == "ar") and ("Turn the ring" in names) == (lang == "en"), names

            def fx(): return pg.evaluate("() => window._v2gGetView().effects")

            def toggle(key):
                pg.locator(f"#v2g-fx-menu input[data-fx='{key}']").click()

            # 8. Photo and icons: the hub shows a picture (the initial without a photo).
            assert _cy(pg, "cy.getElementById('user').style('background-image')") != "none"
            toggle("photo")
            assert fx()["photo"] is False
            assert _cy(pg, "cy.getElementById('user').style('background-image')") == "none"
            toggle("photo")
            # 7. Ring guides: drawn under the map, gone when switched off.
            pg.wait_for_function("() => getComputedStyle(document.getElementById('v2g-guides')).opacity === '1'")
            toggle("guides")
            pg.wait_for_function("() => getComputedStyle(document.getElementById('v2g-guides')).opacity === '0'")
            toggle("guides")
            # 4. New facts pulse: the things learned this week breathe.
            assert sorted(_cy(pg, "cy.nodes('[?recent]').map(n => n.id())")) == sorted(RECENT)
            toggle("pulse"); toggle("pulse")
            pg.wait_for_function("() => window._v2gGetMap().cy().nodes('[?recent]').some(n => n.numericStyle('underlay-opacity') > 0)",
                                 timeout=5000)
            toggle("pulse")
            pg.wait_for_function("() => window._v2gGetMap().cy().nodes('[?recent]').every(n => n.numericStyle('underlay-opacity') === 0)")
            # 1. Bloom on open: switched on again, the map opens from you.
            toggle("bloom"); toggle("bloom")
            pg.wait_for_function("() => window._v2gGetMap().cy().nodes('[!hub]').some(n => n.numericStyle('opacity') < 1)",
                                 timeout=3000)
            _settle(pg)
            pg.click("#v2g-fx-menu > summary")  # close the menu
            # 2. Hover lift: the thing under the pointer grows; off, it does not.
            at = pg.evaluate("""() => { const r = document.getElementById('v2g-map').getBoundingClientRect();
                const p = window._v2gGetNodePos('telegram').rendered; return { x: r.left + p.x, y: r.top + p.y }; }""")
            pg.mouse.move(at["x"], at["y"])
            pg.wait_for_function("() => window._v2gGetMap().cy().getElementById('telegram').hasClass('lift')")
            # ...and the rest fades (hover focus).
            assert _cy(pg, "cy.getElementById('chess').hasClass('faded') && !cy.getElementById('kazma').hasClass('faded')")
            pg.mouse.move(2, 2)
            pg.click("#v2g-fx-menu > summary")
            toggle("lift")
            pg.click("#v2g-fx-menu > summary")
            pg.mouse.move(at["x"], at["y"])
            # Hovered again (it fades the rest), and no lift.
            pg.wait_for_function("() => window._v2gGetMap().cy().getElementById('chess').hasClass('faded')")
            assert not _cy(pg, "cy.getElementById('telegram').hasClass('lift')")
            pg.mouse.move(2, 2)
            # 3. Turn the ring: a major clicked comes to the top.
            _click_node(pg, "shipx")
            pg.wait_for_function("() => window._v2gGetView().ringFocus === 'shipx'")
            _settle(pg)
            hub, top = pg.evaluate("() => [window._v2gGetNodePos('user'), window._v2gGetNodePos('shipx')]")
            assert top["y"] < hub["y"] and abs(top["x"] - hub["x"]) < 5, (hub, top)
            assert pg.locator("#v2g-inspect").is_visible()  # its details opened too
            _click_node(pg, "user")
            pg.wait_for_function("() => window._v2gGetView().ringFocus === null")
            _settle(pg)
            # 6. How are these connected: two picks light the shortest path.
            pg.click("#v2g-fx-menu > summary")
            toggle("path")
            pg.click("#v2g-fx-menu > summary")
            assert pg.locator("#v2g-path-hint").is_visible()
            _click_node(pg, "langgraph")
            _click_node(pg, "salmiya")
            pg.wait_for_function("() => window._v2gGetMap().cy().edges('.path').length > 0")
            hops = _cy(pg, "cy.nodes('.path').map(n => n.id())")
            assert "user" in hops and "kazma" in hops and "sara" in hops, hops
            steps = pg.locator("#v2g-inspect .v2g-path-steps li")
            assert steps.count() == 4
            offset = _cy(pg, "cy.edges('.path')[0].numericStyle('line-dash-offset')")
            pg.wait_for_function("(o) => window._v2gGetMap().cy().edges('.path')[0].numericStyle('line-dash-offset') !== o",
                                 arg=offset)  # the dashes flow
            pg.click("#v2g-fx-menu > summary")
            toggle("path")
            pg.click("#v2g-fx-menu > summary")
            assert _cy(pg, "cy.edges('.path').length") == 0
            # 5. Watch it grow: the map rebuilt in the order it was learned, dated.
            pg.click("#v2g-fx-menu > summary")
            pg.click("#v2g-fx-grow")
            pg.locator("#v2g-grow-badge").wait_for(state="visible", timeout=3000)
            pg.wait_for_function("() => document.getElementById('v2g-grow-badge').textContent.trim().length > 0")
            pg.locator("#v2g-grow-badge").wait_for(state="hidden", timeout=15000)
            _settle(pg)
            assert errors == [], errors
            context.close()
        finally:
            browser.close()


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_search_panel_and_the_kept_features(harness: Harness, lang: str, width: int) -> None:
    from playwright.sync_api import TimeoutError as PlaywrightTimeout
    from playwright.sync_api import sync_playwright

    _seed_rich()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, pg, errors = _open_memory(browser, harness, lang, width=width)
            pg.locator("#console").scroll_into_view_if_needed()
            # Search folds Arabic spellings: كاظمة finds كاظمه, and Enter shows it.
            pg.fill("#v2g-search", "كاظمة")
            pg.press("#v2g-search", "Enter")
            pg.wait_for_function("() => window._v2gGetMap().cy().getElementById('kazma').hasClass('match')")
            pg.fill("#v2g-search", "SHIPX")
            pg.press("#v2g-search", "Enter")
            pg.wait_for_function("() => window._v2gGetMap().cy().getElementById('shipx').hasClass('match')")
            pg.fill("#v2g-search", "")
            pg.press("#v2g-search", "Enter")
            pg.wait_for_function("() => window._v2gGetView().dots >= 10")
            _settle(pg)
            # The details panel: a dot's facts, newest first, dated.
            _click_node(pg, "invoices")
            panel = pg.locator("#v2g-inspect")
            panel.wait_for(state="visible")
            assert "الفواتير" in panel.inner_text()
            assert panel.locator(".v2g-fact-new").count() >= 1
            box, wrap = pg.evaluate("""() => [document.getElementById('v2g-inspect').getBoundingClientRect().toJSON(),
                document.getElementById('v2g-canvas-wrap').getBoundingClientRect().toJSON()]""")
            if width < 600:  # a bottom sheet on a phone
                assert box["bottom"] > wrap["bottom"] - 20 and box["width"] > wrap["width"] * 0.85, (box, wrap)
            else:
                assert box["width"] < wrap["width"] * 0.5, (box, wrap)
            pg.locator(".v2g-inspect-close").click()
            _settle(pg)
            # A line clicked opens its fact.
            mid = _cy(pg, """(() => { const e = cy.edges().filter(e => e.source().id() === 'shipx' && e.target().id() === 'drivers')[0];
                cy.stop(true, true); cy.center(e);  // the view stops easing, the line in its middle
                const r = cy.container().getBoundingClientRect(); const m = e.renderedMidpoint();
                return { x: r.left + m.x, y: r.top + m.y }; })()""")
            pg.mouse.click(mid["x"], mid["y"])
            panel.wait_for(state="visible")
            assert panel.locator(".v2g-edge-act[data-act='unlink']").count() == 1
            pg.locator(".v2g-inspect-close").click()
            # Double-click: the list is told, and scrolls to its row. The map
            # comes to rest first: the line's panel closing left it moving,
            # and the dot had left the place the double-click was aimed at
            # (CI, [en-1280]: the wait for the list's event ran out).
            panel.wait_for(state="hidden")
            _settle(pg)
            pg.evaluate("""() => { window.__sel = null; window.__dbl = null;
                window.addEventListener('kazma:memory-graph-select', e => { window.__sel = e.detail; });
                window._v2gGetMap().cy().container().addEventListener('dblclick',
                    e => { window.__dbl = { x: e.clientX, y: e.clientY }; }, { capture: true }); }""")
            _click_node(pg, "chess", clicks=2, upper=True)
            # The browser's own double-click reached the map, then the list
            # was told: each wait names what did not happen.
            pg.wait_for_function("() => window.__dbl !== null", timeout=10000)
            try:
                pg.wait_for_function(
                    "() => window.__sel && window.__sel.scrollOps === true && window.__sel.id === 'chess'",
                    timeout=10000)
            except PlaywrightTimeout:
                state = pg.evaluate("""() => ({ sel: window.__sel, dbl: window.__dbl,
                    dot: window._v2gGetNodePos('chess').rendered, view: window._v2gGetView() })""")
                raise AssertionError(f"the double-click told the list nothing: {state}") from None
            pg.locator("#console").scroll_into_view_if_needed()
            # Drag a dot: it stays there, through a reload of the data.
            if width >= 600:
                # The double-click opened a panel and started a smooth scroll
                # to the list. Return to the canvas before measuring the drag.
                pg.locator(".v2g-inspect-close").click()
                panel.wait_for(state="hidden")
                _settle(pg)
                at = _cy(pg, """(() => {
                    const map = cy.container(), node = cy.getElementById('coffee');
                    map.scrollIntoView({behavior: 'instant', block: 'center'});
                    cy.center(node);
                    const r = map.getBoundingClientRect(), pos = node.renderedPosition();
                    const x = r.left + pos.x, y = r.top + pos.y;
                    return { x, y, visible: map.contains(document.elementFromPoint(x, y)) };
                })()""")
                assert at["visible"], at
                pg.mouse.move(at["x"], at["y"])
                pg.mouse.down()
                assert _cy(pg, "cy.getElementById('coffee').grabbed()"), at
                pg.mouse.move(at["x"] + 60, at["y"] + 40, steps=8)
                pg.mouse.up()
                moved = pg.evaluate("() => window._v2gGetNodePos('coffee')")
                assert moved["pinned"], moved
                pg.evaluate("() => window._v2gForceReload()")
                _settle(pg)
                again = pg.evaluate("() => window._v2gGetNodePos('coffee')")
                assert abs(again["x"] - moved["x"]) < 1 and abs(again["y"] - moved["y"]) < 1, (moved, again)
            # Keyboard: + zooms, Home shows everything.
            pg.focus("#v2g-map")
            z0 = pg.evaluate("() => window._v2gGetView().scale")
            pg.keyboard.press("+")
            assert pg.evaluate("() => window._v2gGetView().scale") > z0
            # Interrupt a camera move, as when the list just focused a dot.
            # Make the overlap deterministic even on a busy browser runner.
            assert _cy(pg, """(() => {
                cy.animate({zoom: 2.5, pan: {x: 0, y: 0}}, {duration: 10000});
                return cy.animated();
            })()""")
            pg.keyboard.press("Home")
            assert not _cy(pg, "cy.animated()"), "Home left the old camera move running"
            _settle(pg)
            view = pg.evaluate("() => window._v2gGetView()")
            assert view["inView"] == view["dots"] > 0, view
            # From/To picks are marked on the map.
            pg.evaluate("() => window._v2gSetOpsSlots('kazma', 'shipx')")
            assert _cy(pg, "cy.getElementById('kazma').hasClass('ops-src') && cy.getElementById('shipx').hasClass('ops-tgt')")
            pg.evaluate("() => window._v2gSetOpsSlots(null, null)")
            # The picture export is the map as drawn.
            assert pg.evaluate("() => window._v2gGetMap().png('#000000').startsWith('data:image/png')")
            assert errors == [], errors
            context.close()
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_fact_whose_value_is_text_is_a_note_not_a_dot(harness: Harness, lang: str) -> None:
    """The owner (2026-12-14): the map shows the things, not text. A fact
    whose value is plain text or a literal is listed on its subject (a count
    on its dot, the fact in its details), and its words still find it."""
    from playwright.sync_api import sync_playwright

    _seed_rich()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context, pg, errors = _open_memory(browser, harness, lang, width=1280)
            served = pg.evaluate("""async () => { const d = await (await fetch('/api/memory/v2/graph')).json();
                return { nodes: d.nodes.length, text: d.nodes.filter(n => (n.isVirtual || n.isValue) && !n.isEpisode).length }; }""")
            dots = pg.evaluate("() => window._v2gGetView().dots")
            print(f"memory map dots, {lang}: the API serves {served['nodes']} nodes, {served['text']} of them text; "
                  f"the map draws {dots}")
            assert served["text"] == len(TEXT_FACTS)
            assert dots == served["nodes"] - served["text"]
            # Only things are dots; each text fact is a note on its subject.
            notes = _cy(pg, "cy.nodes().map(n => [n.id(), n.data('notes')]).filter(x => x[1] > 0)")
            assert sorted(notes) == [["kazma", 1], ["sara", 1], ["user", 2]], notes
            assert "\n" in _cy(pg, "cy.getElementById('user').data('label')")
            # The details list them, with the text as said.
            pg.locator("#console").scroll_into_view_if_needed()
            _click_node(pg, "sara")
            panel = pg.locator("#v2g-inspect")
            panel.wait_for(state="visible")
            assert panel.locator(".v2g-note-text").all_inner_texts() == ["sara@example.com"]
            assert panel.locator(".v2g-note-act[data-act='cut']").count() == 1
            pg.locator(".v2g-inspect-close").click()
            # A note's words find its subject.
            pg.fill("#v2g-search", "Arabic labels")
            pg.press("#v2g-search", "Enter")
            pg.wait_for_function("() => window._v2gGetMap().cy().getElementById('kazma').hasClass('match')")
            # The line under the map counts the notes.
            stats = pg.locator("#v2g-stats-line").inner_text()
            assert ("note" in stats) if lang == "en" else ("ملاحظ" in stats), stats
            assert errors == [], errors
            context.close()
        finally:
            browser.close()
