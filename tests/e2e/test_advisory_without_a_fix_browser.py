"""An advisory no release fixes yet, in a browser, in English and Arabic.

Live, 12 Dec 2026: four orjson advisories with no fixed version were on the
Dashboard, each saying "Open Settings -> Packages to see the version that
fixes it", and Settings -> Packages listed no advisory at all. Here one such
advisory is stored by the daily check; the Dashboard's open problems and
Settings -> Packages, each reached by the sidebar, say that no fixed version
is released yet, the installed version and what brings the package in, in
the page's language. No page error.
"""

from __future__ import annotations

from importlib import metadata

import pytest

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

VERSION = metadata.version("pytest")
NO_FIX = {"en": "No fixed version released yet", "ar": "لم يصدر إصدار يصلحها بعد"}
TAB = {"en": "Packages", "ar": "الحزم"}


@pytest.mark.parametrize("language", ["en", "ar"])
def test_an_advisory_with_no_fix_says_so_on_both_pages(language: str, monkeypatch) -> None:
    from kazma_core import install_requirements
    from kazma_core.security import advisory_watch
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr(install_requirements, "unmet_requirements", lambda project_root=None: [])
    monkeypatch.setattr(advisory_watch, "_read_state", lambda: {"open": [
        {"package": "pytest", "version": VERSION, "id": "PYSEC-2026-0001", "fixed": None,
         "summary": "memory safety", "fix": "no fixed release yet"}]})
    monkeypatch.setattr(advisory_watch, "_brought_by", lambda package: (False, ("chromadb", "langsmith")))

    with unified_turn_server() as h:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context()
                context.add_cookies([dict(name="kazma-lang", value=language, url=h.base)])
                page = context.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(h.base + "/memory", wait_until="domcontentloaded")
                page.wait_for_function("() => !!window.Alpine")
                page.click('nav a[href="/dashboard"], aside a[href="/dashboard"]', timeout=15000)
                page.wait_for_function("() => location.pathname === '/dashboard'", timeout=20000)
                row = page.locator("#problems-list li", has_text="PYSEC-2026-0001")
                row.wait_for(timeout=20000)
                text = row.inner_text()
                assert NO_FIX[language] in text and VERSION in text and "chromadb, langsmith" in text, text
                assert "version that fixes it" not in text and "الإصدار الذي يصلحها" not in text, text

                page.locator("a.nav-link[href='/settings']").first.click()
                page.wait_for_function("location.pathname === '/settings'", timeout=20000)
                page.locator("nav.settings-nav button.settings-tab", has_text=TAB[language]).click()
                section = page.locator("#pkg-advisories")
                section.wait_for(state="visible", timeout=30000)
                listed = section.inner_text()
                assert "PYSEC-2026-0001" in listed and f"pytest {VERSION}" in listed, listed
                assert NO_FIX[language] in listed and "chromadb, langsmith" in listed, listed
                if language == "ar":
                    assert page.evaluate("document.documentElement.dir") == "rtl"
                assert errors == [], errors
            finally:
                browser.close()
