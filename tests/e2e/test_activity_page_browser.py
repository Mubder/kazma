"""The Activity page, in a real browser (Spaces S2-09), English and Arabic.

The admin changes the limits for spaces on People (a real request through
the whole app), then reaches Activity by the sidebar: the change is listed
under the admin's name with its route and answer, in the page's language.
A row of another space is never shown.

The server half (every route enumerated, the control) is
``tests/test_actions_name_the_person.py``.
"""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402


def _soft_nav(pg, href: str) -> None:
    pg.evaluate(
        "(href) => document.querySelector('.sidebar .nav-links a[href=\"' + href + '\"]').click()", href)
    pg.wait_for_function("(p) => location.pathname === p", arg=href, timeout=20000)


def _t(key: str, lang: str, **values: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang, **values)


def _until_recorded(space: str, action: str, timeout: float = 30.0) -> None:
    from kazma_core.spaces import activity

    end = time.monotonic() + timeout
    while not any(row.action == action for row in activity.recent(space)):
        assert time.monotonic() < end, f"never recorded: {action}"
        time.sleep(0.02)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_activity_page_lists_what_was_done_here(lang):
    from kazma_core.spaces import activity, people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from playwright.sync_api import sync_playwright

    refused: list[str] = []
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "activity-test-secret-" + "x" * 24
        scope.set_enforced(True)
        person = people.create_person("dana-activity", "a-long-enough-password", by=OWNER_ACCOUNT_ID)
        activity.record(person["personal_space"], person["id"], "POST /api/elsewhere", [], 200)
        browser = p.chromium.launch()
        try:
            admin = browser.new_context()
            admin.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = admin.new_page()
            pg.on("response", lambda r: refused.append(f"{r.status} {r.url}")
                  if r.status in (401, 403) and "/api/" in r.url else None)
            pg.goto(f"{h.base}/chat?space=default", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            done = pg.evaluate(
                "() => fetch('/api/people/space-limits', {method: 'PUT', headers: "
                "{'Content-Type': 'application/json', 'X-Kazma-Space': 'default'}, "
                "body: JSON.stringify({limits: {swarm: 3}})}).then(r => r.status)")
            assert done == 200
            # Recorded behind the answer (``activity.ActivityRecorder``), and
            # the page reads its list once: opened before, it never shows it.
            _until_recorded("default", "PUT /api/people/space-limits")
            _soft_nav(pg, "/activity")
            pg.locator("#activity-root").wait_for(state="attached", timeout=20000)
            # The row of the change made here, by its route: the page's own
            # requests (a chat the chat page made, POST /api/chat/sessions)
            # may be newer, and the first row was one of them on CI (11 Dec).
            row = pg.locator(f"[data-activity-who='{OWNER_ACCOUNT_ID}']").filter(
                has=pg.locator(".activity-route code", has_text="PUT /api/people/space-limits")).first
            row.wait_for(state="visible", timeout=20000)
            text = row.inner_text()
            # Plain words first, in the page's language; the route kept as a detail.
            words = row.locator(".activity-words").inner_text().strip()
            assert words == _t("activity.action.managed_people", lang), words
            assert row.locator(".activity-route code").inner_text().strip() == "PUT /api/people/space-limits"
            assert "PUT /api/people/space-limits" in text, text
            assert _t("activity.done", lang) in text, text
            assert "/api/elsewhere" not in pg.locator("#activity-list").inner_text()
            assert _t("activity.title", lang) in pg.title()
            # A narrow RTL table previously clipped the result off the left edge.
            fits = """row => {
                const panel = row.closest('.table-container');
                const bounds = panel.getBoundingClientRect();
                return panel.scrollWidth <= panel.clientWidth + 1 &&
                    [...row.querySelectorAll('td')].every(cell => {
                        const box = cell.getBoundingClientRect();
                        return box.width > 0 && box.left >= bounds.left - 1 &&
                            box.right <= bounds.right + 1 && cell.scrollWidth <= cell.clientWidth + 1;
                    });
            }"""
            for width in (1280, 390):
                pg.set_viewport_size({"width": width, "height": 844})
                assert row.evaluate(fits), width
            table = pg.locator("#activity-list table")
            table.evaluate("node => node.style.minWidth = '640px'")
            assert not row.evaluate(fits), "control: an over-wide table must be detected"
            table.evaluate("node => node.style.removeProperty('min-width')")
        finally:
            browser.close()
            scope.set_enforced(False)
    assert refused == [], refused
