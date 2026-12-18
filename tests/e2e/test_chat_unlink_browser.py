"""Unlinking a chat app from My account, in a real browser (Spaces S3-07),
English and Arabic.

A person whose Telegram is linked signs in, reaches Settings by the sidebar
and opens My account. The link's row has Unlink; it asks first, in the
page's language, then the row is gone and the bot refuses that Telegram
account at once.

The server half is ``tests/test_unlink_stops_everything.py``.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402

PASSWORD = "a-long-enough-password"
TG_USER = 555811


def _soft_nav(pg, href: str) -> None:
    pg.evaluate(
        "(href) => document.querySelector('.sidebar .nav-links a[href=\"' + href + '\"]').click()", href)
    pg.wait_for_function("(p) => location.pathname === p", arg=href, timeout=20000)


def _settings_loaded(pg) -> None:
    pg.locator("#settings-root").wait_for(state="attached", timeout=30000)
    pg.wait_for_function(
        "() => { const el = document.querySelector('#settings-root');"
        " return el && el._x_dataStack && !el._x_dataStack[0].loading; }", timeout=30000)


def _t(key: str, lang: str, **values: str) -> str:
    from kazma_ui.i18n import t

    return t(key, lang, **values)


def said_unlinked(pg, lang: str) -> None:
    """The "unlinked" toast itself. Any toast was not it: the page load's
    ask for a second factor (12 s, account_notices.js) can already be
    showing, and the unlinked one (5 s) can come after it or be gone by
    the time the list is read."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    want = _t("chat_links.unlinked", lang, platform="Telegram")
    try:
        pg.wait_for_function(
            "(want) => Alpine.store('toast').items.some(t => String(t.message || '').includes(want))",
            arg=want, timeout=20000)
    except PlaywrightTimeout:
        said = pg.evaluate("() => Alpine.store('toast').items.map(t => t.message).join(' | ')")
        raise AssertionError(f"no {want!r} toast; showing: {said!r}") from None


def it_was_me(pg, lang: str) -> None:
    """The person linked their own chat app with the code: at the next page
    load they are told so (the stage 3 review, L2) and answer "It was me"."""
    title = pg.locator("#modal-title")
    title.wait_for(state="visible", timeout=20000)
    assert title.inner_text().strip() == _t("chat_links.notice_linked_title", lang)
    pg.locator(".modal-footer button", has_text=_t("chat_links.notice_linked_keep", lang)).first.click()
    title.wait_for(state="hidden", timeout=10000)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_person_unlinks_telegram_from_my_account(lang):
    from kazma_core.spaces import chat_links, people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from playwright.sync_api import sync_playwright

    name = f"dana-unlink-{lang}"
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "chat-unlink-secret-" + "x" * 24
        scope.set_enforced(True)
        chat_links._forget_attempts_for_tests()
        person = people.create_person(name, PASSWORD, by=OWNER_ACCOUNT_ID)
        code = chat_links.issue_code(person["id"], "telegram")
        assert chat_links.redeem("telegram", TG_USER, code["code"], direct=True,
                                 target=f"telegram:{TG_USER}").outcome == "linked"
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            signed = ctx.request.post(f"{h.base}/api/auth/login", data={"username": name, "password": PASSWORD})
            assert signed.ok, signed.text()
            pg = ctx.new_page()
            pg.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            it_was_me(pg, lang)
            _soft_nav(pg, "/settings")
            _settings_loaded(pg)
            pg.locator(".settings-tab", has_text=_t("settings.tab_account", lang)).click()
            row = pg.locator(f"[data-chat-link='telegram:{TG_USER}']")
            row.wait_for(state="visible", timeout=20000)
            unlink = pg.locator(f"[data-chat-unlink='telegram:{TG_USER}']")
            assert unlink.inner_text().strip() == _t("chat_links.unlink", lang)
            unlink.click()
            title = pg.locator("#modal-title")
            title.wait_for(state="visible", timeout=10000)
            assert title.inner_text().strip() == _t("chat_links.unlink_title", lang, platform="Telegram")
            pg.locator(".modal-footer button", has_text=_t("chat_links.unlink", lang)).first.click()
            said_unlinked(pg, lang)
            row.wait_for(state="detached", timeout=20000)
            assert chat_links.link_refusal("telegram", TG_USER) == chat_links.NOT_LINKED
            assert chat_links.address_revoked(f"telegram:{TG_USER}")
        finally:
            browser.close()
            scope.set_enforced(False)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_chat_linked_to_the_account_is_told_with_unlink(lang):
    """The stage 3 review, L2: a code that leaked links someone else's chat
    app to the account. At the person's next page load they are told which
    chat-app account was linked, and Unlink undoes it."""
    from kazma_core.spaces import chat_links, people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from playwright.sync_api import sync_playwright

    name = f"dana-told-{lang}"
    stranger = 555900 + (1 if lang == "ar" else 0)
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = "chat-unlink-secret-" + "x" * 24
        scope.set_enforced(True)
        chat_links._forget_attempts_for_tests()
        person = people.create_person(name, PASSWORD, by=OWNER_ACCOUNT_ID)
        code = chat_links.issue_code(person["id"], "telegram")
        assert chat_links.redeem("telegram", stranger, code["code"], direct=True,
                                 target=f"telegram:{stranger}").outcome == "linked"
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            signed = ctx.request.post(f"{h.base}/api/auth/login", data={"username": name, "password": PASSWORD})
            assert signed.ok, signed.text()
            pg = ctx.new_page()
            pg.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            title = pg.locator("#modal-title")
            title.wait_for(state="visible", timeout=20000)
            assert title.inner_text().strip() == _t("chat_links.notice_linked_title", lang)
            body = pg.locator(".modal-body").first.inner_text()
            assert str(stranger) in body and "Telegram" in body, body
            pg.locator(".modal-footer button", has_text=_t("chat_links.unlink", lang)).first.click()
            said_unlinked(pg, lang)
            assert chat_links.link_refusal("telegram", stranger) == chat_links.NOT_LINKED
            assert not chat_links.links_of(person["id"])
            # Read: marked seen, so the next page load says nothing more.
            import time

            deadline = time.monotonic() + 20
            while ctx.request.get(f"{h.base}/api/account/notices").json().get("notices"):
                assert time.monotonic() < deadline, "the notice was not marked read"
                pg.wait_for_timeout(200)
        finally:
            browser.close()
            scope.set_enforced(False)
