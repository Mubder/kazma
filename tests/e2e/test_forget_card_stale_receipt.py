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
"""

from __future__ import annotations

import secrets

import pytest

pytest.importorskip("playwright.sync_api")

from tests.e2e._unified_turn_harness import Script, Step, unified_turn_server  # noqa: E402

ANSWER = "Nothing held that word."
APPROVE = ".hitl-approval-card .hitl-approve:not([disabled]):not([hidden])"


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_stale_receipt_keeps_the_card_pending_and_the_next_approve_goes_through(lang, monkeypatch):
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

            # A restart's new key: the receipt this page holds is stale.
            monkeypatch.setattr(forget_receipt, "_KEY", secrets.token_bytes(32))
            with pg.expect_response(lambda r: "/api/approve/" in r.url) as answered:
                pg.locator(APPROVE).first.click()
            refused = answered.value
            assert refused.status == 409 and refused.json().get("reason") == "forget_not_shown", refused.text()

            # The card comes back pending, its forms drawn, with a new
            # receipt: Approve live.
            pg.wait_for_selector(APPROVE, timeout=30000)
            assert pg.locator(".hitl-approval-card .hitl-forget-note").count() == 1
            assert pg.locator(".hitl-approval-card.hitl-error").count() == 0
            assert pg.locator(".hitl-approval-card[data-hitl-shown='error']").count() == 0
            # Paused, not streaming: the send button is not the stop button.
            assert not pg.evaluate("() => document.getElementById('send-btn').classList.contains('stop-mode')")

            with pg.expect_response(lambda r: "/api/approve/" in r.url) as again:
                pg.locator(APPROVE).first.click()
            assert again.value.status == 200, again.value.text()
            pg.wait_for_function(
                "(a) => [...document.querySelectorAll('.message-assistant')].some("
                "el => el.textContent.includes(a))", arg=ANSWER, timeout=120000)
        finally:
            browser.close()
