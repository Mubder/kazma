"""A person's profile photo in the real page (the owner's UI note 7).

My account -> Your photo: upload a picture, and it shows in the header's
avatar and beside the person's own messages; remove it, and the initial
comes back. English and Arabic, the Settings page and then the chat reached
by the sidebar. The routes, who may see a photo, the re-encode and the
account's delete: ``tests/test_person_photo.py``.
"""

from __future__ import annotations

import io
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")
pytest.importorskip("PIL")

from tests.e2e._unified_turn_harness import Harness, unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

_SHOTS = Path(__file__).resolve().parents[2] / ".pytest-tmp" / "person-photo"


@pytest.fixture(scope="module")
def harness() -> Iterator[Harness]:
    with unified_turn_server() as h:
        yield h


def _picture(path: Path) -> Path:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (300, 200), (40, 140, 200)).save(out, format="PNG")
    path.write_bytes(out.getvalue())
    return path


def _plant() -> str:
    from kazma_ui.reply_sink import record_instant_turn
    from kazma_ui.session_manager import get_session_manager

    sid = "e2e-photo-" + uuid.uuid4().hex[:12]
    sm = get_session_manager()
    sess = sm.get_or_create(sid)
    sess.thread_id = sid
    sess.title = "Photo"
    sm.put(sess)
    assert record_instant_turn(sid, sid, "Hello there.", "Hi.")
    return sid


def _t(key: str, lang: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang)


def _open_account_tab(page, lang: str) -> None:
    """Click My account until the page has taken the click (the tabs answer
    once the page's script has started)."""
    tab = page.locator(".settings-tab", has_text=_t("settings.tab_account", lang)).first
    for _ in range(20):
        tab.click()
        if "active" in (tab.get_attribute("class") or ""):
            return
        page.wait_for_timeout(250)
    raise AssertionError("My account never opened")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_upload_shows_in_the_header_and_beside_own_messages(harness: Harness, lang: str, tmp_path) -> None:
    from playwright.sync_api import sync_playwright

    sid = _plant()
    picture = _picture(tmp_path / "me.png")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        context.add_cookies([{"name": "kazma-lang", "value": lang, "url": harness.base}])
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        try:
            page.goto(f"{harness.base}/", wait_until="domcontentloaded", timeout=30000)
            page.evaluate("(sid) => localStorage.setItem('kazma.chatSessionId', sid)", sid)
            page.evaluate("() => { const w = document.getElementById('setup-wall'); if (w) w.remove(); }")
            open_pages(page)
            page.locator("a.nav-link[href='/settings']").first.click()
            page.wait_for_function("() => !!document.querySelector('#settings-root')", timeout=20000)
            panel = page.locator("#person-photo")
            _open_account_tab(page, lang)
            panel.wait_for(state="visible", timeout=20000)
            title = panel.locator("h3").inner_text().strip()
            page.set_input_files("[data-person-photo-input]", str(picture))
            page.locator("[data-person-photo]").wait_for(state="visible", timeout=15000)
            page.locator("[data-header-photo]").wait_for(state="visible", timeout=15000)
            _SHOTS.mkdir(parents=True, exist_ok=True)
            panel.screenshot(path=str(_SHOTS / f"settings-{lang}.png"))
            header = page.evaluate(
                "() => { const i = document.querySelector('[data-header-photo]');"
                " return {w: i.naturalWidth, h: i.naturalHeight, src: i.getAttribute('src')}; }")

            open_pages(page)
            page.locator("a.nav-link[href='/chat']").first.click()
            page.wait_for_function("location.pathname === '/chat'", timeout=15000)
            page.locator(".message-user .message-avatar img.avatar-photo").first.wait_for(
                state="visible", timeout=20000)
            page.wait_for_timeout(700)  # the soft navigation's fade
            page.locator(".message.message-user").first.screenshot(path=str(_SHOTS / f"chat-{lang}.png"))

            open_pages(page)
            page.locator("a.nav-link[href='/settings']").first.click()
            page.wait_for_function("() => !!document.querySelector('#settings-root')", timeout=20000)
            _open_account_tab(page, lang)
            page.locator("#person-photo-remove").click()
            page.wait_for_function("() => !document.querySelector('[data-header-photo]').offsetParent",
                                   timeout=15000)
            removed = page.evaluate("() => document.querySelector('.user-avatar').textContent.trim()")
        finally:
            browser.close()
    assert errors == []
    assert title == _t("photo.title", lang)
    assert header["w"] == 256 and header["h"] == 256, header
    assert header["src"].startswith("/api/account/photos/"), header
    assert len(removed) == 1, removed  # the initial is back
