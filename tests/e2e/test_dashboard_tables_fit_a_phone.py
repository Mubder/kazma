"""The Dashboard's per-person spend fits a 320 px phone (2026-12-12).

CI's mobile tour found the Dashboard 9 px wider than a 320 px screen in
English and 39 px in Arabic. The "Spent today, per person" table was the only
Dashboard table with no scroll wrapper of its own, and its "Model calls"
heading does not wrap. A person's name or id has no break, so once two people
had spent, the table pushed the whole page sideways. The tour saw it only
after earlier browser files had left spend behind.

Here the card gets two people with long unbroken names, in English and in
Arabic, on a 320 px screen. The page must not scroll sideways; the table
scrolls inside its own wrapper instead.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    Script,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

PEOPLE = {
    "available": True,
    "enforced": True,
    "people": [
        {"owner": True, "cost": 0.0, "calls": 53},
        {"name": "member7f3c9a1e5b2d4c6a8e0f1b3d", "cost": 0.5, "calls": 12345},
        {"name": "عبدالرحمنبنمحمدالمطيريالكويتي", "cost": 1.25, "calls": 67890},
        {"kazma": True, "cost": 0.0, "unpriced": 2, "calls": 2},
    ],
}

FITS = """() => document.documentElement.scrollWidth <= innerWidth &&
    document.querySelector('.page-body').scrollWidth <= document.querySelector('.page-body').clientWidth + 1"""

TABLE = """() => {
  const table = document.querySelector('#spend-people-card table');
  const wrap = table.parentElement;
  return {rows: document.querySelectorAll('#spend-people-rows tr').length,
          wrapScrolls: getComputedStyle(wrap).overflowX === 'auto',
          wrapRight: Math.round(wrap.getBoundingClientRect().right),
          wrapLeft: Math.round(wrap.getBoundingClientRect().left)};
}"""


@pytest.fixture
def harness() -> Iterator[Harness]:
    with unified_turn_server(Script(steps=[], final="ok")) as h:
        yield h


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_per_person_spend_fits_a_phone(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(viewport={"width": 320, "height": 568})
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
            context.route("**/api/dashboard/spend-by-person*",
                          lambda route: route.fulfill(json=PEOPLE))
            page = context.new_page()
            page.goto(f"{harness.base}/dashboard", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function(
                "() => { const c = document.getElementById('spend-people-card');"
                " return c && !c.hidden && document.querySelectorAll('#spend-people-rows tr').length === 4; }",
                timeout=30000)
            assert page.locator("html").get_attribute("lang") == lang
            assert page.evaluate(FITS), page.evaluate(
                "() => [document.documentElement.scrollWidth, document.querySelector('.page-body').scrollWidth]")
            table = page.evaluate(TABLE)
            assert table["rows"] == 4
            assert table["wrapScrolls"], table
            assert 0 <= table["wrapLeft"] and table["wrapRight"] <= 320, table
        finally:
            browser.close()
