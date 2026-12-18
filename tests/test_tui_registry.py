"""Ordinary decisions originate in this turn and only on explicit button presses."""
from __future__ import annotations

import json
import logging
import time
from unittest.mock import Mock

import httpx
import pytest

from kazma_tui.app import KazmaTUI
from kazma_tui.chat import ChatPanel
from kazma_tui.i18n import word
from kazma_tui.turn import Turn
from kazma_tui.widgets.hitl_modal import HitlApprovalScreen
from tests.e2e._unified_turn_harness import gate_from_frame, new_session_id

logger = logging.getLogger(__name__)


class Shell(KazmaTUI):
    def compose(self):
        yield ChatPanel()



@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["removed", "expired", "escape", "other", "danger", "deny", "approve", "timeout", "next",
                                  "mismatch", "reason", "noted"])
async def test_live_card_only(case, monkeypatch, tmp_path):
    monkeypatch.setattr("kazma_core.paths.preferences_path", lambda: tmp_path / "prefs.json")
    monkeypatch.setattr(KazmaTUI, "on_mount", lambda self: self.theme_manager.apply_theme(self))
    sid = new_session_id()
    turn = Turn(sid)
    data = {"thread_id": sid, "interrupt_id": "g"}
    turn.apply("approval_required", data)
    item = dict(data, gate_id=gate_from_frame({"data": data}), mechanism="graph",
                tool_name="file_write" if case == "danger" else "file_read", kind="security",
                arguments={"path": "sample.txt"})
    if case == "other":
        item["thread_id"] = "different"
    if case == "mismatch":
        item["gate_id"] = "old"
    # Every card says why it asked (safety.card_notes): the floor's own
    # reason leaves a simple read this terminal's to answer, and says it;
    # any other note (here outside text in memory) is the web page's.
    if case == "reason":
        item.update(card_notes=[{"code": "set_to_ask"}], card_lang="en")
    if case == "noted":
        item.update(card_notes=[{"code": "set_to_ask"}, {"code": "outside_memory"}], card_lang="en")
    pending, calls = [item], []

    def server(req):
        assert req.url.host == "test"
        if req.method == "GET":
            return httpx.Response(200, json={"pending": pending})
        calls.append(json.loads(req.content))
        if case == "timeout":
            raise httpx.ReadTimeout("fixture")
        return httpx.Response(200, json={"ok": True, "approved": case == "approve"})

    app = Shell()
    app.notify = Mock()
    app.terminal_client.http = httpx.AsyncClient(base_url="http://test", transport=httpx.MockTransport(server))
    async with app.run_test(size=(140, 46)) as p:
        chat = app.query_one(ChatPanel)
        chat._turn, chat._session_id = turn, sid
        await app._poll_approvals()
        await p.pause()
        assert isinstance(app.screen, HitlApprovalScreen)
        if case in ("removed", "expired"):
            if case == "removed":
                pending.clear()
            else:
                item["approval_deadline"] = time.time() - 1
            await app._poll_approvals()
            await p.pause()
            assert not isinstance(app.screen, HitlApprovalScreen)
        elif case == "next":
            item.update(interrupt_id="next", gate_id="next")
            turn.apply("approval_required", {"thread_id": sid, "interrupt_id": "next"})
            await app._poll_approvals()
            await p.pause()
            await app._poll_approvals()
            await p.pause()
            assert app.screen.gate_key == "next"
            assert app.screen.actionable
        elif case in ("danger", "other", "mismatch", "noted"):
            assert not app.screen.query("#hitl-btn-approve")
            if case == "noted":  # why it asked, said where the web page answers it
                assert len(app.screen.query(".hitl-reason")) == 2
            await p.press("enter")
        elif case == "escape":
            await p.press("escape")
        else:
            if case == "reason":
                from kazma_core.safety.card_notes import NOTE_TEXT

                assert app.screen.reasons == [NOTE_TEXT["set_to_ask"]["en"]]
            action = "approve" if case in ("approve", "reason") else "deny"
            await p.click("#hitl-btn-" + action)
            await p.pause()
            assert calls == [{"action": action, "gate_id": "g", "interrupt_id": "g"}]
            if case == "deny":
                app.notify.assert_called_with(word("chat.denied"))
            return
        assert not calls
