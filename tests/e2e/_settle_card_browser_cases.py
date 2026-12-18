"""The settle card a move or fork refusal offers, in a browser (review 7,
R7-2), EN/AR.

Something a chat sent outside Kazma has an unknown outcome no card settled:
the chat may not be moved or forked away from its receipts. Reached by the
sidebar, the refusal opens its settle card on the chat page (a move) and on
the Time Travel page (a fork): the action by its tool, in the page's
language, answered "Skip" or "It went out" on exactly that receipt -- then
the move or the fork is asked again and goes through. The negative control
is Cancel: nothing is settled and the chat stays where it was.

The routes, the chat store, the receipts and the thread records are the real
app's, on the harness (never the live install). Run from
``tests/e2e/test_time_travel_page.py`` (the fork's page), which the browser
CI job names; the Time Travel helpers are read when the fork case runs, so
that file can import these cases without a cycle.
"""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Script,
    drive_turn,
    new_session_id,
    unified_turn_server,
)
from tests.e2e.test_chat_moves_browser import _chat, _open_menu, _plain  # noqa: E402
from tests.e2e.test_people_page_browser import _modal_action, _soft_nav, _t  # noqa: E402

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


def _cut_send(thread: str, space: str, person: str) -> str:
    """A send in *thread* whose outcome is unknown (a restart cut it)."""
    from kazma_core import paths
    from kazma_core.agent import effect_journal as journal

    receipt = f"cut-{thread}"
    journal._EffectJournal(paths.tool_effects_db()).begin(
        receipt, "h", thread, "email_send", space=space, outside=True,
        fence=journal.Fence(turn_at="one", process="a-process-gone", person=person))
    return receipt


def _unsettled(thread: str, space: str) -> list[str]:
    from kazma_core.agent.effect_journal import unanswered_unknown

    return unanswered_unknown(thread, space=space)


def _settle_card(pg, lang: str) -> str:
    """The settle card, open: its words."""
    pg.locator("[data-settle-item]").first.wait_for(state="visible", timeout=20000)
    said = _plain(pg.locator(".modal", has=pg.locator("[data-settle-item]")).inner_text())
    assert _plain(_t("chat.settle_title", lang)) in said, said
    assert _plain(_t("chat.settle_body", lang)) in said, said
    assert "email_send" in said, said
    return said


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_move_refused_for_an_unknown_outcome_settles_on_its_card_and_moves(lang, monkeypatch):
    from kazma_core.spaces import people, scope, threads
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID
    from kazma_ui import rate_limit
    from playwright.sync_api import sync_playwright

    # Three moves a language, at the route's six a minute: the browser files
    # of a CI shard share this process and its address, so the windows this
    # test fills are emptied when it ends, and the secret that turns the
    # limits on is put back.
    rate_limit.clear()
    with unified_turn_server(Script(steps=[], final="ok")) as h, sync_playwright() as p:
        monkeypatch.setenv("KAZMA_SECRET", "settle-card-test-secret-" + "x" * 24)
        scope.set_enforced(True)
        family = people.create_shared_space("Family", by=OWNER_ACCOUNT_ID)["id"]
        session_id, thread_id = _chat(OWNER_SPACE_ID, OWNER_ACCOUNT_ID)
        _cut_send(thread_id, OWNER_SPACE_ID, OWNER_ACCOUNT_ID)
        browser = p.chromium.launch()
        try:
            context = browser.new_context()
            context.add_cookies([{"name": "kazma-lang", "value": lang, "url": h.base}])
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"{h.base}/chat?space={OWNER_SPACE_ID}", wait_until="domcontentloaded")
            pg.goto(f"{h.base}/documents?space={OWNER_SPACE_ID}", wait_until="domcontentloaded")
            pg.wait_for_function("() => !!window.kazmaSpace && window.kazmaSpace.spaces.length > 1", timeout=20000)
            _soft_nav(pg, "/chat")

            def share() -> None:
                menu = _open_menu(pg, session_id)
                menu.locator(f'[data-menu-action="move"][data-menu-to="{family}"]').click()
                pg.locator("#modal-title").wait_for(state="visible", timeout=10000)
                with pg.expect_response(lambda r: r.url.endswith("/move") and r.request.method == "POST") as moved:
                    _modal_action(pg, _t("chat.move_share_ok", lang))
                return moved.value

            refused = share()
            assert refused.status == 409 and refused.json()["error"] == "effect_unknown", refused.text()
            _settle_card(pg, lang)
            # Cancel (the negative control): nothing settled, nothing moved.
            _modal_action(pg, _t("common.cancel", lang))
            pg.locator("[data-settle-item]").wait_for(state="detached", timeout=10000)
            assert _unsettled(thread_id, OWNER_SPACE_ID) == ["email_send"]
            assert threads.record_of(thread_id).space_id == OWNER_SPACE_ID

            # Again, and Skip: settled, and the move is asked again.
            assert share().status == 409
            _settle_card(pg, lang)
            with pg.expect_response(lambda r: r.url.endswith("/unknown-outcomes") and r.request.method == "POST") as a:
                _modal_action(pg, _t("chat.hitl_effect_skip", lang))
            assert a.value.status == 200 and a.value.json()["settled"] == 1, a.value.text()
            assert _unsettled(thread_id, OWNER_SPACE_ID) == []
            pg.locator("#modal-title", has_text=_t("chat.move_share_title", lang)).wait_for(state="visible",
                                                                                          timeout=20000)
            with pg.expect_response(lambda r: r.url.endswith("/move") and r.request.method == "POST") as moved:
                _modal_action(pg, _t("chat.move_share_ok", lang))
            assert moved.value.status == 200, moved.value.text()
            assert threads.record_of(thread_id) is None, "the chat it was is a deleted chat"
            assert errors == [], errors
        finally:
            browser.close()
            scope.set_enforced(False)
            rate_limit.clear()


def test_a_fork_refused_for_an_unknown_outcome_settles_on_its_card_and_forks():
    from playwright.sync_api import sync_playwright

    from tests.e2e.test_time_travel_page import _EchoScript, _arrive_at_time_travel, _open_thread

    with unified_turn_server(_EchoScript(steps=[])) as h, sync_playwright() as p:
        run = drive_turn(h, "a question to fork", [], session_id=new_session_id())
        assert run.finished and run.thread_id
        _cut_send(run.thread_id, "", "")
        browser = p.chromium.launch()
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
            pg = context.new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            _arrive_at_time_travel(pg, h.base)
            _open_thread(pg, run.thread_id)
            pg.wait_for_function("() => document.querySelectorAll('.replay-snap-card').length > 0", timeout=30000)
            pg.evaluate("() => document.querySelector('.replay-snap-card').click()")
            pg.wait_for_function(
                "() => document.getElementById('replay-detail-messages').children.length > 0", timeout=20000)
            with pg.expect_response(lambda r: r.url.endswith("/api/replay/fork")) as refused:
                pg.evaluate("() => window.KazmaReplay.forkCurrent()")
            assert refused.value.status == 409 and refused.value.json()["error"] == "effect_unknown"
            _settle_card(pg, "en")
            with pg.expect_response(lambda r: r.url.endswith("/api/replay/fork")) as forked:
                _modal_action(pg, _t("chat.hitl_effect_went_out", "en"))
            assert forked.value.status == 200, forked.value.text()
            assert _unsettled(run.thread_id, "") == []
            pg.locator(".modal-footer button", has_text=_t("replay.fork_open", "en")).wait_for(
                state="visible", timeout=20000)
            assert errors == [], errors
        finally:
            browser.close()
