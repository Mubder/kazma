"""A tab's remembered space is its account's, in a real browser (2026-12-05).

On live, Spaces enforced: a browser tab had been in the owner's space; a
member made from an invitation signed in in that tab. The server drew /chat
for the member's own space, ``space_scope.js`` sent the tab to the space it
remembered (``/chat?space=default``), and the server refused it, as it must,
with the API's JSON as the page.

Here, through the real app with Spaces enforced, in English and Arabic:

* the owner's tab remembers the owner's team space; a bare link brings it
  back there (the control: what the remembered space is for);
* the member signs in in the same tab; /chat stays in the member's own
  space, the tab remembers it as the member's, and no page is refused;
* the member's chat page does not open the owner's last chat;
* a link into the owner's space is a page in the reader's language, with
  a way to the member's own space, while an API call keeps its JSON 403;
* signing out forgets the tab's space.

On the old script the member's /chat was sent to the owner's space and
refused (a 403 page navigation), which the first assertions catch.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402

TEAM = "team-remembered"
SECRET = "remembered-space-test-secret-" + "x" * 24


def _member(lang: str) -> tuple[str, str, str]:
    """A member with a personal space, as an invitation makes one: their
    account id, their space, a signed-in session."""
    from kazma_core.security import platform_rbac, web_sessions
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    user = platform_rbac.create_local_user(f"layla-{lang}", "a-long-enough-password")
    account = next(a["id"] for a in identity.list_accounts() if a["name"] == f"layla-{lang}")
    own = f"layla-own-{lang}"
    identity.create_space("", created_by=OWNER_ACCOUNT_ID, personal_of=account, space_id=own)
    session = web_sessions.create_session(role="operator", actor="login", username=f"layla-{lang}",
                                          user_id=user.user_id)
    return account, own, session


def _ready(pg) -> None:
    pg.wait_for_function("() => !!window.kazmaSpace", timeout=20000)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_member_signing_in_where_the_owner_was_lands_in_their_own_space(lang):
    from kazma_core.spaces import identity, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID
    from kazma_ui.i18n import t
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = SECRET
        identity.create_space("Team", created_by=OWNER_ACCOUNT_ID, space_id=TEAM)
        scope.set_enforced(True)
        browser = p.chromium.launch()
        try:
            context = browser.new_context()
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            tab = context.new_page()
            pages: list[str] = []
            tab.on("response", lambda r: pages.append(f"{r.status} {r.url}")
                   if r.request.resource_type == "document" else None)

            # The owner's tab, in the team space. The loopback browser's
            # first page mints the owner's sign-in and is drawn for no one.
            tab.goto(f"{h.base}/chat?space={TEAM}", wait_until="domcontentloaded")
            tab.goto(f"{h.base}/chat?space={TEAM}", wait_until="domcontentloaded")
            _ready(tab)
            assert tab.evaluate("() => JSON.parse(sessionStorage.getItem('kazma.space'))") == {
                "account": "owner", "space": TEAM}
            # Control: a bare link brings the owner's tab back to its space.
            tab.goto(f"{h.base}/memory", wait_until="domcontentloaded")
            tab.wait_for_url(f"**/memory?space={TEAM}", timeout=20000)
            _ready(tab)
            assert tab.evaluate("() => window.kazmaSpace.id") == TEAM

            # The member signs in in the same tab (the tab's storage stays).
            account, own, session = _member(lang)
            context.clear_cookies()
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base},
                                 {"name": "kazma-session", "value": session, "url": h.base}])
            pages.clear()
            tab.goto(f"{h.base}/chat", wait_until="load")
            # space_scope.js sets kazmaSpace only when it does not reload the
            # page for another space: ready means the member's page stayed.
            _ready(tab)
            assert "space=" + TEAM not in tab.url, tab.url
            assert tab.evaluate("() => window.kazmaSpace.id") == own
            assert [line for line in pages if line.startswith("403")] == [], pages
            kept = tab.evaluate("() => JSON.parse(sessionStorage.getItem('kazma.space'))")
            assert kept == {"account": account, "space": own}, kept
            assert tab.evaluate("() => document.documentElement.lang") == lang
            # The member's chat page keeps its open chat under its own key.
            keys = tab.evaluate("() => Object.keys(localStorage).filter(k => k.startsWith('kazma.chatSessionId'))")
            assert f"kazma.chatSessionId:{account}:{own}" in keys, keys
            assert f"kazma.chatSessionId:owner:{TEAM}" in keys and "kazma.chatSessionId" not in keys, keys
            assert tab.evaluate("(key) => localStorage.getItem(key)", f"kazma.chatSessionId:{account}:{own}")                 != tab.evaluate("(key) => localStorage.getItem(key)", f"kazma.chatSessionId:owner:{TEAM}")

            # A link into the owner's space: a page in the reader's language
            # with the way to the member's own space; the API keeps its JSON.
            pages.clear()
            answer = tab.goto(f"{h.base}/chat?space={OWNER_SPACE_ID}", wait_until="load")
            assert answer is not None and answer.status == 403
            assert answer.headers.get("content-type", "").startswith("text/html")
            assert tab.locator("#space-refused").is_visible()
            assert t("spaces.refused.not_member_title", lang) in tab.locator("h1").inner_text()
            assert tab.evaluate("() => document.documentElement.dir") == ("rtl" if lang == "ar" else "ltr")
            assert '"code"' not in tab.content()
            tab.click("#space-refused a")
            tab.wait_for_url(f"**/chat?space={own}", timeout=20000)
            _ready(tab)
            assert tab.evaluate("() => window.kazmaSpace.id") == own
            api = tab.evaluate(
                "(space) => fetch('/api/chat/sessions', {headers: {'X-Kazma-Space': space}})"
                ".then(r => r.json().then(b => [r.status, b.code]))", OWNER_SPACE_ID)
            assert api == [403, "not_a_member"], api

            # Signing out from the account menu forgets the tab's space.
            assert tab.evaluate("() => sessionStorage.getItem('kazma.space')") is not None
            tab.locator(".user-menu-btn").click()
            tab.locator("#account-menu .shell-signout").click()
            tab.wait_for_url("**/login**", timeout=20000)
            assert tab.evaluate("() => sessionStorage.getItem('kazma.space')") is None
        finally:
            browser.close()
            scope.set_enforced(False)
