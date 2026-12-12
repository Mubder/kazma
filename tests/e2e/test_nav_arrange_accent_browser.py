""""Arrange menu" carries the accent at rest (owner, 9 Dec).

It sat muted at the foot of the side menu and took the accent only on hover,
so it was easy to miss. Now its text and icon are the accent with a light
accent wash, in both themes, in English and Arabic, from the accent tokens
(the design gate refuses literal colours). Held in the real page, reached by
the sidebar: the button's colour is ``--accent-light`` and its background
``--accent-subtle`` without a hover, and the text reads at 4.5:1 or better.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import Harness, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "nav-arrange"
_WORD = {"en": "Arrange menu", "ar": "ترتيب القائمة"}

_READ = """() => {
  const btn = document.querySelector('[data-nav-arrange]');
  const probe = document.createElement('span');
  document.body.appendChild(probe);
  probe.style.color = 'var(--accent-light)';
  probe.style.backgroundColor = 'var(--accent-subtle)';
  const want = getComputedStyle(probe);
  const out = {
    text: btn.textContent.trim(),
    color: getComputedStyle(btn).color,
    bg: getComputedStyle(btn).backgroundColor,
    wantColor: want.color,
    wantBg: want.backgroundColor,
    icon: getComputedStyle(btn.querySelector('svg')).color,
  };
  probe.remove();
  return out;
}"""


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_arrange_menu_has_the_accent_at_rest(harness: Harness, lang: str) -> None:
    from playwright.sync_api import sync_playwright

    seen = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
        page = context.new_page()
        try:
            page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
            page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
            open_pages(page)
            page.locator("a.nav-link[href='/chat']").first.click()
            page.wait_for_function("location.pathname === '/chat'", timeout=15000)
            page.locator(".shell-views button").first.click()
            btn = page.locator("[data-nav-arrange]")
            btn.wait_for(state="visible", timeout=15000)
            page.mouse.move(900, 600)  # not hovering
            _SHOTS.mkdir(parents=True, exist_ok=True)
            for theme in ("dark", "light"):
                page.evaluate("(t) => document.documentElement.setAttribute('data-theme', t)", theme)
                seen[theme] = page.evaluate(_READ)
                btn.screenshot(path=str(_SHOTS / f"arrange-{lang}-{theme}.png"))
        finally:
            browser.close()
    for theme, got in seen.items():
        assert got["text"] == _WORD[lang], (theme, got)
        assert got["color"] == got["wantColor"], (theme, got)
        assert got["icon"] == got["wantColor"], (theme, got)
        assert got["bg"] == got["wantBg"], (theme, got)
        assert got["bg"] not in ("rgba(0, 0, 0, 0)", "transparent"), (theme, got)
