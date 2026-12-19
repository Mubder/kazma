"""The X owner override's switch in a browser, in English and Arabic.
Run from ``tests/e2e/test_x_informative_settings_browser.py`` (the same
Settings -> X page), which the browser CI job names.

The real app under uvicorn (``unified_turn_server``), reached by the sidebar,
with a verified X account planted as Settings' Test leaves it:

- the switch beside Mode opens Kazma's own dialog (the shared modal), whose
  words say the account will answer anyone on every subject with no approval,
  what X requires of the account, what still applies, and that anyone who can
  summon the account can try to bait it; nothing is written before it is
  answered;
- Cancel leaves the override off;
- Confirm turns it on. X Agent, reached by the sidebar, says automatic replies
  are on only while a reply can really go out, and nothing before that.

Control: a switch that skips the dialog (``kazmaConfirm`` answering yes
without showing anything) is found by the same check.

Set ``KAZMA_TEST_SHOTS`` to a folder to keep screenshots.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from tests.e2e._shell_navigation import open_pages

pytest.importorskip("playwright")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import unified_turn_server  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

#: The Settings tab's name in each language.
_X_TAB = {"en": "X", "ar": "إكس"}
#: Kazma's own dialog: the shared modal (components/modal.html), not a page's own.
_DIALOG = '.modal-overlay [role=dialog][aria-labelledby="modal-title"]'
_SWITCH = "#xr-owner-override-switch"


def _shot(page, name: str) -> None:
    folder = os.environ.get("KAZMA_TEST_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def _verified_account() -> None:
    """The X account as Settings' Test leaves it: verified, bound to the
    credentials this install holds."""
    from kazma_core.config_store import get_config_store
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.account_binding import credential_revision
    from kazma_core.x_api.config import _load_credentials

    with tenant_scope("default"):
        get_config_store().set("connectors.x.account", {
            "id": "123", "username": "KazmaAI", "protected": False,
            "credential_revision": credential_revision(_load_credentials()), "verified_at": time.time(),
        }, category="connectors")


def _stored() -> object:
    from kazma_core.config_store import get_config_store
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.owner_override import OVERRIDE_KEY

    with tenant_scope("default"):
        return get_config_store().get(OVERRIDE_KEY)


def _replies_go_out(monkeypatch) -> None:
    """Auto saved, and the server's own status says it is live."""
    from kazma_core.config_store import get_config_store
    from kazma_core.tenant_context import tenant_scope
    from kazma_ui import x_reply_api

    with tenant_scope("default"):
        get_config_store().set("connectors.x.reply.mode", "auto", category="connectors")
    monkeypatch.setattr(x_reply_api, "_live_status", lambda *_a, **_k: ("live", {"mode": "auto", "n": 1}))


def _turned_off() -> None:
    from kazma_core.tenant_context import tenant_scope
    from kazma_core.x_api.owner_override import set_override

    with tenant_scope("default"):
        set_override(enabled=False, actor="test")


def _by_sidebar(page, href: str) -> None:
    open_pages(page)
    page.locator(f'.sidebar .nav-links a[href="{href}"]').first.click()
    page.wait_for_function("path => location.pathname === path", arg=href, timeout=20000)
    page.wait_for_function("() => !document.body.classList.contains('kazma-soft-nav')", timeout=20000)


def _open_x_settings(page, language: str) -> None:
    _by_sidebar(page, "/settings")
    page.locator("nav.settings-nav").get_by_role("tab", name=_X_TAB[language], exact=True).click()
    page.wait_for_function(
        "() => { const d = Alpine.$data(document.querySelector('#settings-root'));"
        " return d && d.xReplyLoaded && d.xReply.owner_override && d.xReply.owner_override.account_ready; }",
        timeout=30000)
    page.locator(_SWITCH).scroll_into_view_if_needed()


def asks_first(page) -> list[str]:
    """Click the switch: what is wrong with how it asks. A dialog must open,
    and the override must not be written before it is answered."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    writes: list[str] = []

    def seen(request) -> None:
        if request.method == "PUT" and request.url.endswith("/api/x/reply/owner-override"):
            writes.append(request.url)

    page.on("request", seen)
    try:
        page.locator("#xr-owner-override label.toggle-row").click()
        try:
            page.locator(_DIALOG).wait_for(state="visible", timeout=5000)
        except PlaywrightTimeout:
            return ["the switch opened no dialog" + (" and wrote the override" if writes else "")]
        return ["the switch wrote the override before its dialog was answered"] if writes else []
    finally:
        page.remove_listener("request", seen)


@pytest.mark.parametrize("language", ["en", "ar"])
def test_the_owner_override_switch_asks_first_and_x_agent_says_it_is_on(language, monkeypatch):
    from kazma_ui.i18n import t
    from playwright.sync_api import sync_playwright

    with unified_turn_server() as harness, sync_playwright() as playwright:
        _verified_account()
        browser = playwright.chromium.launch(headless=True)
        host = harness.base.split("//", 1)[1].split(":", 1)[0]
        try:
            context = browser.new_context(viewport={"width": 1366, "height": 900})
            context.add_cookies([{"name": "kazma-lang", "value": language, "domain": host, "path": "/"}])
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            # Every write of the override this page sends.
            puts: list[str] = []
            page.on("request", lambda request: puts.append(request.url) if (
                request.method == "PUT" and request.url.endswith("/api/x/reply/owner-override")) else None)
            page.goto(harness.base + "/dashboard", wait_until="domcontentloaded")
            _open_x_settings(page, language)
            switch = page.locator(_SWITCH)
            label = page.locator("#xr-owner-override label.toggle-row").inner_text()
            assert t("settings.xt.override.label", language) in label
            assert not switch.is_checked()

            # The switch opens Kazma's own dialog, saying plainly what changes.
            assert asks_first(page) == []
            dialog = page.locator(_DIALOG)
            assert dialog.locator("#modal-title").inner_text() == t("settings.xt.override.confirm_title", language)
            said = dialog.inner_text()
            for key in ("confirm_review", "confirm_rules", "confirm_checks", "confirm_bait", "confirm_off"):
                assert t(f"settings.xt.override.{key}", language) in said, key
            _shot(page, f"x-override-dialog-{language}")

            # Cancel leaves it off.
            dialog.locator("button", has_text=t("common.cancel", language)).click()
            dialog.wait_for(state="hidden", timeout=10000)
            page.wait_for_function(f"() => !document.querySelector('{_SWITCH}').checked", timeout=10000)
            assert puts == [] and _stored() is None

            # Confirm turns it on.
            assert asks_first(page) == []
            with page.expect_response("**/api/x/reply/owner-override") as answered:
                page.locator(_DIALOG).locator("button", has_text=t("settings.xt.override.confirm_yes", language)).click()
            assert answered.value.status == 200, answered.value.text()
            assert len(puts) == 1, puts
            page.wait_for_function(f"() => document.querySelector('{_SWITCH}').checked", timeout=10000)
            stored = _stored()
            assert isinstance(stored, dict) and stored["enabled"] and stored["account_id"] == "123"
            # And it reads as on: the knob has moved to the end, in either direction.
            page.wait_for_function("""() => {
                const knob = getComputedStyle(document.querySelector('#xr-owner-override .toggle-slider'), '::before');
                return knob.transform !== 'none' && Math.abs(new DOMMatrix(knob.transform).m41) === 18;
            }""", timeout=10000)
            page.locator("#xr-owner-override").scroll_into_view_if_needed()
            _shot(page, f"x-override-switch-{language}")

            # X Agent says nothing is automatic while replies are off (the
            # live page said "on" on 2026-12-19 with every reply held) ...
            _by_sidebar(page, "/x")
            banner = page.locator("#xs-owner-override")
            page.wait_for_function("() => Alpine.$data(document.querySelector('#xs-owner-override')).qualification"
                                   "?.owner_override?.active === true", timeout=30000)
            assert not banner.is_visible()  # never shown: every reply is still held
            # ... and says it once one can go out, with the way to turn it off.
            _replies_go_out(monkeypatch)
            _by_sidebar(page, "/dashboard")
            _by_sidebar(page, "/x")
            banner.wait_for(state="visible", timeout=30000)
            assert t("settings.xt.override.banner", language) in banner.inner_text()
            assert banner.locator("a").get_attribute("href") == "/settings?tab=x#xr-owner-override"
            _shot(page, f"x-override-banner-{language}")

            # Control: a switch that skips its dialog is found by the same check.
            _turned_off()
            page.goto(harness.base + "/dashboard", wait_until="domcontentloaded")
            _open_x_settings(page, language)
            page.evaluate("() => { window.kazmaConfirm = () => Promise.resolve(true); }")
            found = asks_first(page)
            assert found and "no dialog" in found[0], found
            page.wait_for_function(f"() => document.querySelector('{_SWITCH}').checked", timeout=10000)
            assert _stored()["enabled"], "the planted switch should have written the override"
            assert errors == [], errors
        finally:
            _turned_off()
            browser.close()
