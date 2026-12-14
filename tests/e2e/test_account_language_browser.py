"""The person's language follows them, in a real browser (the owner, 5 Dec 2026).

Spaces off. A second person's local sign-in (so nobody is signed in by this
machine's auto-login), whose account keeps a language:

* a fresh browser whose own language is the other one opens the sign-in
  page in its own language (Accept-Language, before sign-in), signs in, and
  lands in the account's saved language, right to left for Arabic -- the
  first page after sign-in, with no change after it is drawn;
* the switch on the sign-in page reloads it in the other language and
  direction, keeps the name typed and says the password was not kept; on
  the invitation page it keeps the link's token;
* the header's switch saves the choice on the account.
"""

from __future__ import annotations

import os
import re

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402

NAME, PASSWORD = "lang-e2e", "a-long-enough-password-1"
OTHER = {"en": "ar", "ar": "en"}
LOCALE = {"en": "en-US", "ar": "ar"}


def _t(key: str, lang: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang)


def _person() -> str:
    from kazma_core.security import platform_rbac
    from kazma_core.spaces import account_language
    from kazma_ui import space_binding

    os.environ["KAZMA_SECRET"] = "account-language-test-secret-" + "x" * 24
    user = platform_rbac.create_local_user(NAME, PASSWORD)
    account = space_binding.account_of({"source": "session", "actor": "login", "user_id": user.user_id,
                                        "username": NAME, "role": "operator"})
    assert account
    account_language._forget_cached()
    return account


def _page_lang(pg) -> tuple[str, str]:
    return tuple(pg.evaluate("() => [document.documentElement.lang, document.documentElement.dir]"))


@pytest.mark.parametrize("saved", ["en", "ar"])
def test_a_fresh_browser_signs_in_and_lands_in_the_saved_language(saved):
    from kazma_core.spaces import account_language
    from playwright.sync_api import sync_playwright

    browser_lang = OTHER[saved]
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        account = _person()
        account_language.set_language(account, saved)
        browser = p.chromium.launch()
        try:
            context = browser.new_context(locale=LOCALE[browser_lang])
            pg = context.new_page()
            # Every document this tab loads records the language it was drawn
            # in, before any page script could change it.
            context.add_init_script(
                "document.addEventListener('DOMContentLoaded', () => {"
                " const kept = JSON.parse(sessionStorage.getItem('drawn-in') || '[]');"
                " kept.push(document.documentElement.lang);"
                " sessionStorage.setItem('drawn-in', JSON.stringify(kept)); });")
            pg.goto(f"{h.base}/login", wait_until="domcontentloaded")
            assert _page_lang(pg) == (browser_lang, "rtl" if browser_lang == "ar" else "ltr")
            assert pg.locator("h1").inner_text().strip() == _t("login.sign_in", browser_lang)
            pg.fill("#username", NAME)
            pg.fill("#password", PASSWORD)
            with pg.expect_navigation():
                pg.click("#btnUser")
            pg.wait_for_function("() => location.pathname !== '/login'", timeout=20000)
            pg.wait_for_load_state("domcontentloaded")
            assert _page_lang(pg) == (saved, "rtl" if saved == "ar" else "ltr")
            assert context.cookies(h.base) and {c["name"]: c["value"] for c in context.cookies(h.base)}[
                "kazma-lang"] == saved
            # Drawn in it on the server: the sign-in page, then one page in the
            # saved language -- no reload, and no change after it is drawn.
            pg.wait_for_function("() => document.readyState === 'complete' && !!window.Alpine", timeout=20000)
            assert _page_lang(pg)[0] == saved
            drawn = pg.evaluate("() => JSON.parse(sessionStorage.getItem('drawn-in') || '[]')")
            assert drawn == [browser_lang, saved], drawn
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_sign_in_page_switch_keeps_the_name_and_says_the_password(lang):
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        _person()
        browser = p.chromium.launch()
        try:
            context = browser.new_context(locale=LOCALE[lang])
            pg = context.new_page()
            pg.goto(f"{h.base}/login", wait_until="domcontentloaded")
            switch = pg.get_by_role("button", name=_t("language.switch_other", lang))
            assert switch.inner_text().strip() == _t("language.other_name", lang)
            assert switch.get_attribute("data-lang") == OTHER[lang]
            pg.fill("#username", NAME)
            pg.fill("#password", "typed but not kept")
            with pg.expect_navigation():
                switch.click()
            other = OTHER[lang]
            assert _page_lang(pg) == (other, "rtl" if other == "ar" else "ltr")
            assert pg.input_value("#username") == NAME
            assert pg.input_value("#password") == ""
            assert pg.locator("#err").inner_text().strip() == _t("language.password_not_kept", other)
            # Back again: the switch now names the first language.
            back = pg.get_by_role("button", name=_t("language.switch_other", other))
            with pg.expect_navigation():
                back.click()
            assert _page_lang(pg)[0] == lang and pg.input_value("#username") == NAME
            assert not pg.locator("#err").is_visible(), "nothing was lost this time"  # never shown
        finally:
            browser.close()


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_invitation_page_switch_keeps_the_link(lang):
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        _person()
        browser = p.chromium.launch()
        try:
            context = browser.new_context(locale=LOCALE[lang])
            pg = context.new_page()
            asked: list[str] = []
            pg.on("request", lambda r: asked.append(r.post_data or "")
                  if r.url.endswith("/api/invitations/lookup") else None)
            pg.goto(f"{h.base}/invite#not-a-real-token-123", wait_until="domcontentloaded")
            pg.locator("#invite-closed-block").wait_for(state="visible", timeout=20000)
            assert _page_lang(pg)[0] == lang
            with pg.expect_navigation():
                pg.get_by_role("button", name=_t("language.switch_other", lang)).click()
            pg.locator("#invite-closed-block").wait_for(state="visible", timeout=20000)
            assert _page_lang(pg)[0] == OTHER[lang]
            assert pg.locator("h1").inner_text().strip() == _t("invite.title", OTHER[lang])
            assert len(asked) == 2 and all("not-a-real-token-123" in a for a in asked), asked
            assert pg.evaluate("() => location.hash") == "", "the token is not left in the address bar"
        finally:
            browser.close()


def test_the_header_switch_saves_the_choice_on_the_account():
    from kazma_core.spaces import account_language
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        account = _person()
        browser = p.chromium.launch()
        try:
            context = browser.new_context(locale="en-US")
            pg = context.new_page()
            pg.goto(f"{h.base}/login", wait_until="domcontentloaded")
            pg.fill("#username", NAME)
            pg.fill("#password", PASSWORD)
            with pg.expect_navigation():
                pg.click("#btnUser")
            pg.wait_for_function("() => location.pathname !== '/login' && !!window.Alpine", timeout=20000)
            assert _page_lang(pg)[0] == "en"
            with pg.expect_response(lambda r: r.url.endswith("/api/account/language")) as saved:
                pg.locator(".user-menu-btn").click()
                pg.locator('[data-language="ar"]').click()
            assert saved.value.status == 200
            pg.wait_for_function("() => document.documentElement.lang === 'ar'", timeout=20000)
            assert account_language.language_of(account) == "ar"
            assert re.match(r"^/", pg.evaluate("() => location.pathname"))
        finally:
            browser.close()
