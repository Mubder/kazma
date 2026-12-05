"""A member's pages ask for nothing the member is refused (2026-12-05).

On live, Spaces enforced, the owner's test member opened Memory, Documents
and Agents: the pages called admin-only routes (``/api/system/status`` every
five seconds, the memory queue, the history import, the documents audit,
the agent's personality) and each was refused with a WARNING.

Through the real app with Spaces enforced, a member (an operator in their
own space, given every space feature) opens every page a member can reach
and every Settings tab they are shown; no API call is refused, and no page
is a refusal except /mcp, the admin's page, which is a page in the reader's
language (English and Arabic), not JSON.

Control: the owner's tour of the same pages makes the admin's calls the
member's pages leave out, answered 200: the member's zero is not a tour that
never reached the panels.
"""

from __future__ import annotations

import contextlib
import os

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, unified_turn_server  # noqa: E402

SECRET = "member-pages-test-secret-" + "x" * 24

#: The pages a member's sidebar can offer (nav_menu.ITEMS), MCP aside.
PAGES = ("/chat", "/memory", "/memory/you", "/documents", "/knowledge", "/research", "/agents",
         "/skills", "/dashboard", "/swarm", "/replay", "/activity", "/scheduled", "/x", "/settings")

#: Calls the owner's pages make that a member's leave out.
ADMIN_CALLS = ("/api/system/status", "/api/documents/ops/audit", "/api/dashboard/usage",
               "/api/settings/agent/personalities")


def _settled(pg) -> None:
    """The page's first calls answered (a page that streams never idles)."""
    with contextlib.suppress(Exception):
        pg.wait_for_load_state("networkidle", timeout=8000)


def _tour(pg, base: str, seen: list[tuple[int, str]]) -> None:
    for path in PAGES:
        pg.goto(base + path, wait_until="load")
        _settled(pg)
        if path == "/settings":
            tabs = pg.locator(".settings-tab:visible")
            for i in range(tabs.count()):
                tabs.nth(i).click()
                _settled(pg)


def _person(pg) -> dict:
    made = pg.evaluate(
        "() => fetch('/api/people', {method: 'POST', credentials: 'same-origin',"
        " headers: {'Content-Type': 'application/json'},"
        " body: JSON.stringify({name: 'member-tour', password: 'a-long-enough-password'})}).then(r => r.json())")
    assert made.get("ok"), made
    return made["person"]


def test_a_members_pages_ask_for_nothing_they_are_refused():
    from kazma_core.security import web_sessions
    from kazma_core.spaces import people, scope
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
    from kazma_ui.i18n import t
    from playwright.sync_api import sync_playwright

    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        os.environ["KAZMA_SECRET"] = SECRET
        scope.set_enforced(True)
        browser = p.chromium.launch()
        try:
            owner_ctx = browser.new_context()
            owner = owner_ctx.new_page()
            owner.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            owner.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            owner.wait_for_function("() => !!window.kazmaSpace", timeout=20000)
            person = _person(owner)
            people.set_features(person["id"], {"swarm": True, "scheduled": True, "x_studio": True},
                                by=OWNER_ACCOUNT_ID)

            # Control: the owner's tour reaches the admin's panels.
            owner_seen: list[tuple[int, str]] = []
            owner.on("response", lambda r: owner_seen.append((r.status, r.url)) if "/api/" in r.url else None)
            _tour(owner, h.base, owner_seen)
            reached = {call for call in ADMIN_CALLS
                       if any(status == 200 and call in url for status, url in owner_seen)}
            assert reached == set(ADMIN_CALLS), sorted(set(ADMIN_CALLS) - reached)
            # Control for the member's checks below: the owner is offered the
            # problem report and the admin's pages.
            owner.goto(f"{h.base}/chat", wait_until="load")
            owner.wait_for_function("() => !!window.kazmaPageOffered", timeout=20000)
            assert owner.locator("#report-problem").count() == 1
            assert owner.evaluate("() => [window.kazmaPageOffered('/mcp'), window.kazmaPageOffered('/setup')]") == [
                True, True]

            # The member's tour.
            session = web_sessions.create_session(role="operator", actor="login", username=person["name"],
                                                  user_id=person["id"])
            member_ctx = browser.new_context()
            member_ctx.add_cookies([{"name": "kazma-session", "value": session, "url": h.base}])
            member = member_ctx.new_page()
            refused: list[str] = []
            documents: list[str] = []
            member.on("response", lambda r: refused.append(f"{r.status} {r.url}")
                      if r.status in (401, 403) and "/api/" in r.url else None)
            member.on("response", lambda r: documents.append(f"{r.status} {r.url}")
                      if r.request.resource_type == "document" and r.status >= 400 else None)
            _tour(member, h.base, [])
            assert refused == [], refused
            assert documents == [], documents
            # The menu offers no MCP page to a member, nor do the shortcuts
            # and the command palette (L5), nor the setup guide.
            member.goto(f"{h.base}/chat", wait_until="load")
            assert member.locator('.sidebar .nav-links a[href="/mcp"]').count() == 0
            member.wait_for_function("() => !!window.kazmaPageOffered", timeout=20000)
            assert member.evaluate("() => [window.kazmaPageOffered('/mcp'), window.kazmaPageOffered('/setup')]") == [
                False, False]
            # No problem report offered (L1): /api/support is the admin's; /report says why.
            assert member.locator("#report-problem").count() == 0
            assert member.locator("#notifications-report").count() == 0
            member.wait_for_function("() => !!window.KazmaChat", timeout=20000)
            member.fill("#chat-input", "/report it broke")
            member.evaluate("() => window.KazmaChat.sendMessage()")
            member.wait_for_function("(said) => document.body.innerText.includes(said)",
                                     arg=t("support.report_admin_only", "en"), timeout=10000)

            # The admin's page is a page in the reader's language.
            for lang in ("en", "ar"):
                member_ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
                answer = member.goto(f"{h.base}/mcp", wait_until="load")
                assert answer is not None and answer.status == 403
                assert answer.headers.get("content-type", "").startswith("text/html")
                assert member.locator("#role-refused").get_attribute("data-code") == "forbidden_role"
                assert t("refused.role_title", lang) in member.locator("h1").inner_text()
                assert member.evaluate("() => document.documentElement.dir") == ("rtl" if lang == "ar" else "ltr")
        finally:
            browser.close()
            scope.set_enforced(False)
