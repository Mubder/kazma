"""A forget card whose receipt went stale stays pending, in a real browser.

The recall fixes' recheck (2026-12-03), Medium. A forget by text is approved
on the web only with the receipt the pending list issued where it delivered
its forms (``kazma_ui.forget_receipt``). A restart makes a new key, so every
receipt a page holds goes stale, and the approve route refuses it (409
``forget_not_shown``). The chat then fell through to its generic 409 path:
it painted the card "error" -- rank 3, which the server's "pending" can never
undo -- and left the turn streaming while it was paused.

The live frame the chat paints a card from also dropped the card's notes, so
a forget card drew no form there and every approval of it was refused
(``card_notes.card_fields`` now carries them on every surface).

Now, in English and in Arabic: the card draws its forms; the refusal is said,
the card comes back pending with its buttons and a new receipt (Approve live
once it holds one),
nothing on the page reads "error", the turn is paused, and the next Approve
goes through and the turn finishes.

The xhigh review of c0e526477 (2026-12-03):

* L2: when the registry's snapshot fails, or its kill-switch is on, the
  refusal's view says "inflight", and the card froze at "Sending decision..."
  with Deny disabled while the turn was paused. The same flow now runs with
  the answer the route gives then (its view "inflight", not interactive):
  the card comes back pending, Approve and Deny live.
* L3: a receipt sent and no longer the card's is refused as
  ``forget_receipt_stale``, said apart.
* Medium: a card that reaches the page without the stream -- a second tab
  watching the chat, the socket, a recovered card -- drew no form and every
  Approve was refused. The chat now keeps a card's notes as references and
  draws them from the pending list: a second tab draws the forms, holds a
  receipt, and its Approve goes through.
"""

from __future__ import annotations

import json
import secrets

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, Step, unified_turn_server  # noqa: E402

ANSWER = "Nothing held that word."
APPROVE = ".hitl-approval-card .hitl-approve:not([disabled]):not([hidden])"


def _refused_inflight(iid: str, lang: str):
    """The approve route's refusal when the gate view cannot be read (the
    registry's snapshot failed, or its kill-switch is on): its view is
    "inflight", not interactive (gate_view.view_for_interrupt)."""
    from kazma_core.safety.card_notes import NOTE_TEXT

    def answer(route):
        route.fulfill(status=409, content_type="application/json", body=json.dumps({
            "ok": False, "status": "refused", "error": NOTE_TEXT["forget_receipt_stale"][lang],
            "reason": "forget_receipt_stale", "running": False, "hitl_state": "pending",
            "interrupt_id": iid,
            "view": {"gate_id": iid, "interrupt_id": iid, "tool": "memory_forget_mentions", "kind": "security",
                     "state": "inflight", "interactive": False, "slot": "settled"}}))

    return answer


def _status_without_views(route):
    """The chat's status as the kill-switch leaves it: no gate view."""
    got = route.fetch()
    body = got.json()
    body["gate_views"] = []
    route.fulfill(response=got, body=json.dumps(body), content_type="application/json")


@pytest.mark.parametrize("view", ["pending", "inflight"])
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_stale_receipt_keeps_the_card_pending_and_the_next_approve_goes_through(lang, view, monkeypatch):
    from kazma_ui import forget_receipt
    from playwright.sync_api import sync_playwright

    script = Script(steps=[Step(tool="memory_forget_mentions", args={"text": "Zorblaxquint"},
                                narration="Forgetting it.")], final=ANSWER)
    with unified_turn_server(script) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = ctx.new_page()
            pg.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.KazmaChat", timeout=30000)
            pg.evaluate("() => window.KazmaChat.newSession()")
            pg.wait_for_timeout(600)
            pg.fill("#chat-input", f"forget Zorblaxquint ({lang})")
            pg.evaluate("() => window.KazmaChat.sendMessage()")
            # Approve is live once the card holds its receipt, and the card
            # draws its forms (the live frame dropped them before).
            pg.wait_for_selector(APPROVE, timeout=120000)
            assert pg.locator(".hitl-approval-card .hitl-forget-note").count() == 1

            if view == "pending":
                # A restart's new key: the receipt this page holds is stale.
                monkeypatch.setattr(forget_receipt, "_KEY", secrets.token_bytes(32))
            else:
                iid = pg.locator(".hitl-approval-card").first.get_attribute("data-interrupt-id")
                pg.route("**/api/approve/**", _refused_inflight(str(iid), lang))
                # And the chat's status holds no gate view, as with the
                # kill-switch on: nothing but the answer says the gate waits.
                pg.route("**/api/chat/sessions/*/status", _status_without_views)
            with pg.expect_response(lambda r: "/api/approve/" in r.url) as answered:
                pg.locator(APPROVE).first.click()
            refused = answered.value
            assert refused.status == 409 and refused.json().get("reason") == "forget_receipt_stale", refused.text()

            # The card comes back pending, its forms drawn, with a new
            # receipt: Approve live.
            pg.wait_for_selector(APPROVE, timeout=30000)
            assert pg.locator(".hitl-approval-card .hitl-forget-note").count() == 1
            assert pg.locator(".hitl-approval-card.hitl-error").count() == 0
            assert pg.locator(".hitl-approval-card[data-hitl-shown='error']").count() == 0
            # Paused, not streaming: the send button is not the stop button.
            assert not pg.evaluate("() => document.getElementById('send-btn').classList.contains('stop-mode')")
            # Not frozen at "Sending decision...": Deny answers too.
            assert pg.locator(".hitl-approval-card .hitl-deny:not([disabled])").count() == 1
            if view == "inflight":
                pg.unroute("**/api/approve/**")
                pg.unroute("**/api/chat/sessions/*/status")

            with pg.expect_response(lambda r: "/api/approve/" in r.url) as again:
                pg.locator(APPROVE).first.click()
            assert again.value.status == 200, again.value.text()
            pg.wait_for_function(
                "(a) => [...document.querySelectorAll('.message-assistant')].some("
                "el => el.textContent.includes(a))", arg=ANSWER, timeout=120000)
        finally:
            browser.close()


@pytest.mark.parametrize(("lang", "settled"), [("en", "not kept once it is answered"),
                                               ("ar", "لا تُحفظ ملاحظات هذه البطاقة")])
def test_a_second_tab_draws_the_forms_and_its_approve_goes_through(lang, settled):
    """A card that reaches a page without the stream -- a second tab on the
    chat, from the chat's saved parts and the server's views -- draws its
    forms from the pending list, holds a receipt, and its Approve goes
    through (the xhigh review's Medium). Answered, the card in the history
    asks nothing and says its notes are not kept (the recheck of
    2081c77fa), in the page's language."""
    from playwright.sync_api import sync_playwright

    script = Script(steps=[Step(tool="memory_forget_mentions", args={"text": "Zorblaxquint"},
                                narration="Forgetting it.")], final=ANSWER)
    with unified_turn_server(script) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            first = ctx.new_page()
            first.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            first.wait_for_function("() => !!window.KazmaChat", timeout=30000)
            first.evaluate("() => window.KazmaChat.newSession()")
            first.wait_for_timeout(600)
            first.fill("#chat-input", f"forget Zorblaxquint ({lang})")
            first.evaluate("() => window.KazmaChat.sendMessage()")
            first.wait_for_selector(APPROVE, timeout=120000)

            # The second tab opens the same chat (the tab's saved chat): no
            # stream of its own brought it the card.
            second = ctx.new_page()
            second.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            second.wait_for_function("() => !!window.KazmaChat", timeout=30000)
            second.wait_for_selector(APPROVE, timeout=60000)
            assert second.locator(".hitl-approval-card .hitl-forget-note").count() == 1
            assert second.locator(".hitl-approval-card .hitl-note-ref").count() == 0
            with second.expect_response(lambda r: "/api/approve/" in r.url) as answered:
                second.locator(APPROVE).first.click()
            assert answered.value.status == 200, answered.value.text()
            second.wait_for_function(
                "(a) => [...document.querySelectorAll('.message-assistant')].some("
                "el => el.textContent.includes(a))", arg=ANSWER, timeout=120000)

            # A settled card in the history looks nothing up (the recheck of
            # 6431a0629's nit: every reload asked the pending list).
            # The answered card as the store keeps it -- its notes references
            # (this server's cache still holds them whole, as it serves a chat
            # it has in hand) -- from its messages and its status's views.
            asked = []
            second.on("request", lambda r: asked.append(r.url) if "/api/pending-approvals" in r.url else None)
            second.route(lambda url: "/api/chat/sessions/" in url and "/messages" in url, _replayed_as_git)
            second.route(lambda url: "/api/chat/sessions/" in url and url.split("?")[0].endswith("/status"),
                         _views_as_git)
            second.reload(wait_until="domcontentloaded")
            second.wait_for_function("() => !!window.KazmaChat", timeout=30000)
            second.wait_for_selector(".hitl-approval-card", timeout=30000)
            second.wait_for_timeout(2500)
            assert asked == []
            said = second.locator(".hitl-approval-card .hitl-notes-settled")
            assert said.count() == 1 and settled in said.inner_text(), said.all_inner_texts()
        finally:
            browser.close()


def _git_refs(card: dict) -> dict:
    """A card as a replay keeps it, its note a git_programs reference."""
    return {**card, "card_notes": [{"code": "git_programs", "ref": True}]}


def _replayed_as_git(route):
    """The chat's stored messages, each card's notes a git_programs reference."""
    got = route.fetch()
    body = got.json()
    for message in body if isinstance(body, list) else body.get("messages") or []:
        for part in (message or {}).get("parts") or []:
            if isinstance(part, dict) and part.get("type") == "hitl" and isinstance(part.get("payload"), dict):
                part["payload"] = _git_refs(part["payload"])
    route.fulfill(response=got, body=json.dumps(body), content_type="application/json")


def _views_as_git(route):
    """The chat's status, each gate view's card a git_programs reference."""
    got = route.fetch()
    body = got.json()
    for view in body.get("gate_views") or []:
        if isinstance(view, dict) and isinstance(view.get("payload"), dict):
            view["payload"] = _git_refs(view["payload"])
    route.fulfill(response=got, body=json.dumps(body), content_type="application/json")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_replayed_card_whose_notes_cannot_be_read_is_not_approved(lang):
    """A card that keeps references (a reload, a replay) and cannot draw them
    -- the pending list failing -- keeps Approve disabled and says why,
    whatever its note's kind: here a git command's programs (the recheck of
    6431a0629's Medium: the card showed empty notes and a live Approve)."""
    from kazma_core.safety.card_notes import NOTE_TEXT  # noqa: F401  (the server's words load with the page)
    from playwright.sync_api import sync_playwright

    script = Script(steps=[Step(tool="memory_forget_mentions", args={"text": "Zorblaxquint"},
                                narration="Forgetting it.")], final=ANSWER)
    with unified_turn_server(script) as h, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context()
            ctx.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = ctx.new_page()
            pg.goto(f"{h.base}/chat", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.KazmaChat", timeout=30000)
            pg.evaluate("() => window.KazmaChat.newSession()")
            pg.wait_for_timeout(600)
            pg.fill("#chat-input", f"forget Zorblaxquint ({lang})")
            pg.evaluate("() => window.KazmaChat.sendMessage()")
            pg.wait_for_selector(APPROVE, timeout=120000)

            # The card comes back from what the chat keeps (its stored
            # messages, the status's views), not from a live stream: the
            # stream is cut. Its notes are a git_programs reference, and the
            # pending list fails.
            pg.route(lambda url: "/api/chat/sessions/" in url and "/messages" in url, _replayed_as_git)
            pg.route(lambda url: "/api/chat/sessions/" in url and url.split("?")[0].endswith("/status"),
                     _views_as_git)
            pg.route("**/api/chat/stream**", lambda route: route.abort())
            pg.route("**/api/pending-approvals", lambda route: route.fulfill(status=500, body="{}"))
            pg.reload(wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.KazmaChat", timeout=30000)
            pg.wait_for_selector(".hitl-approval-card .hitl-notes-unread", timeout=60000)
            assert pg.locator(APPROVE).count() == 0
            assert pg.locator(".hitl-approval-card .hitl-deny:not([disabled])").count() == 1
            said = pg.locator(".hitl-approval-card .hitl-notes-unread").first.inner_text()
            assert ("could not be read" in said) if lang == "en" else ("تعذّرت قراءة" in said), said
        finally:
            browser.close()
