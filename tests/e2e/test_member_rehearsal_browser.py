"""A member made the way the admin makes one, through their own pages (2026-12).

On 11 Dec a throwaway member was walked on live with Spaces enforced. Through
the real app, a person made by ``people.create_person`` (their personal space
is named after them) signs in at the login route, in English and in Arabic:

* their header reads "My Space" in the page's language, never their own name
  (``space_scope.js`` ``spaceLabel``); so does Settings -> This space's data;
* the owner's chat opened by its id (``/chat?s=``) is said not to be found,
  in the page's language, and a new chat takes its place -- no empty chat of
  someone else's id, no "Failed to load messages" and its retries;
* Export on This space's data is offered to them (they own their space) and
  hands them the sealed file (POST, with the password they choose);
* no request their pages make is refused.

Negative control: a shared space keeps its own name in the header.
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402
from tests.e2e.test_settings_areas_browser import _sign_in_on, _soft_nav  # noqa: E402

NAME = "Rehearsal Member"
PASSWORD = "a-long-enough-password-1"


def _owners_chat(chat_id: str) -> None:
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID, bind_scope
    from kazma_ui.session_manager import get_session_manager

    with bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        store = get_session_manager()
        session = store.get_or_create(chat_id)
        session.add_message("user", "the owner's own question")
        session.add_message("assistant", "the owner's own answer")
        store.put(session)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_member_s_own_pages(lang: str) -> None:
    from kazma_core.spaces import identity, people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from kazma_ui.i18n import t
    from playwright.sync_api import sync_playwright

    refused: list[str] = []
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        _sign_in_on()
        scope.set_enforced(True)
        browser = p.chromium.launch()
        try:
            person = people.create_person(NAME, PASSWORD, by=OWNER_ACCOUNT_ID)
            own = person["personal_space"]
            _owners_chat("owners-chat-rehearsal")
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = ctx.new_page()
            pg.goto(f"{h.base}/login", wait_until="load")
            signed = pg.evaluate(
                "async (b) => (await fetch('/api/auth/login', {method: 'POST',"
                " headers: {'Content-Type': 'application/json'}, body: JSON.stringify(b)})).status",
                {"username": NAME, "password": PASSWORD})
            assert signed == 200
            pg.on("response", lambda r: refused.append(f"{r.status} {r.request.method} {r.url}")
                  if "/api/" in r.url and r.status in (401, 403) else None)

            # 1. The header calls their own space "My Space".
            pg.goto(f"{h.base}/chat", wait_until="load")
            pg.wait_for_function("() => !!document.getElementById('space-kind').dataset.kind", timeout=20000)
            header = pg.evaluate("() => document.getElementById('space-name').textContent")
            assert header == t("spaces.personal", lang), header
            assert pg.evaluate("() => document.getElementById('space-name').hidden") is False

            # 3. The owner's chat by its id: said not found, a new chat instead.
            pg.goto(f"{h.base}/chat?s=owners-chat-rehearsal", wait_until="load")
            said = t("chat.chat_not_found", lang)
            pg.wait_for_function("(s) => document.body.innerText.includes(s)", arg=said, timeout=20000)
            assert "the owner's own" not in pg.locator("#chat-messages").inner_text()
            assert pg.evaluate("() => new URL(location.href).searchParams.get('s')") is None
            stored = pg.evaluate("() => Object.keys(localStorage).filter(k => k.indexOf('chatSessionId') >= 0)"
                                 ".map(k => localStorage.getItem(k))")
            assert "owners-chat-rehearsal" not in stored, stored
            failed = t("chat.session_messages_failed", lang).split("{")[0].strip()
            assert not failed or failed not in pg.locator("#chat-messages").inner_text()

            # 4. Export of their own space, from This space's data.
            _soft_nav(pg, "/settings")
            pg.wait_for_function(
                "() => { const el = document.querySelector('#settings-root');"
                " return el && el._x_dataStack && !el._x_dataStack[0].loading; }", timeout=30000)
            root = "document.querySelector('#settings-root')._x_dataStack[0]"
            pg.evaluate(f"() => {root}.onTabChange('space_data')")
            pg.locator("#space-data-export").wait_for(state="visible", timeout=20000)
            assert pg.locator("#space-data-export").inner_text().strip() == t("settings.space_data_export", lang)
            named = pg.locator("[x-show='spaceData.personal']").first.inner_text().strip()
            assert named == t("spaces.personal", lang), named
            with pg.expect_download(timeout=60000) as got:
                done = pg.evaluate(
                    f"(s) => {root}._downloadSealed('/api/spaces/' + s + '/export', 'a-long-password-12',"
                    " 'kazma-space-' + s + '.zip')", own)
            assert done is True
            assert got.value.suggested_filename == f"kazma-space-{own}.zip"

            # The control: a shared space keeps its name.
            shared = identity.create_space("Family", created_by=person["id"])
            pg.goto(f"{h.base}/chat?space={shared['id']}", wait_until="load")
            pg.wait_for_function("() => !!window.kazmaSpace && window.kazmaSpace.spaces.length > 1", timeout=20000)
            assert pg.evaluate(
                "(id) => window.kazmaSpace.label(window.kazmaSpace.spaces.find(s => s.id === id))",
                shared["id"]) == "Family"
            assert pg.evaluate(
                "(id) => window.kazmaSpace.label(window.kazmaSpace.spaces.find(s => s.id === id))",
                own) == t("spaces.personal", lang)
        finally:
            browser.close()
            scope.set_enforced(False)
    assert refused == [], refused
