"""One original POST, cursor-only recovery, and a single authoritative answer."""
from __future__ import annotations

import json
import logging

import httpx
import pytest

from kazma_tui.client import TerminalClient
from kazma_tui.turn import Turn
from kazma_ui.sse_chat._streaming import _frame_from_journaled
from tests.e2e._unified_turn_harness import Script, new_session_id, sse_frames

logger = logging.getLogger(__name__)


def frame(kind, seq, content="", **kw):
    return _frame_from_journaled(dict(type=kind, seq=seq, data=dict(turn_id="mine", content=content, **kw)),
                                 replay=False)


def stream(text):
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["complete", "dropped", "timeout", "pause", "gap", "incomplete", "shutdown"])
async def test_delivery(end):
    turn = Turn(new_session_id())
    final = Script([], final="authoritative").respond([]).content
    bodies, paints = [], []

    def server(req):
        if req.url.path.endswith("/status"):
            return httpx.Response(200, json={"generating": end != "incomplete", "paused": end == "pause"})
        if req.url.path.endswith("/messages"):
            return httpx.Response(200, json=[
                dict(role="assistant", turn_id="previous", content="wrong", lifecycle="closed"),
                dict(role="assistant", turn_id="mine", content=final, lifecycle="closed" if end == "gap" else "open"),
            ])
        bodies.append(json.loads(req.content))
        if len(bodies) == 1:
            if end == "timeout":
                raise httpx.ReadTimeout("fixture")
            data = frame("token", 1, "draft")
            if end == "complete":
                data += frame("done", 2, "interim") + frame("turn_complete", 3, final)
            if end == "pause":
                data += frame("approval_required", 2, interrupt_id="gate")
            if end == "shutdown":
                data += frame("done", 2, stopped_for_shutdown=True)
            return stream(data)
        if end == "gap":
            return stream(frame("resumed", 5, gap=True))
        return stream(frame("token", 1, "draft") + frame("done", 2, final))

    client = TerminalClient()
    async with httpx.AsyncClient(transport=httpx.MockTransport(server), base_url="http://test") as http:
        client.http = http
        await turn.run(client, text="hi", model="p:m", workspace_id="w",
                       paint=lambda: paints.append((turn.state, turn.draft)))
    assert sum("message" in b for b in bodies) == 1
    assert bodies[0]["model"] == "p:m" and bodies[0]["workspace_id"] == "w"
    if end in ("dropped", "gap"):
        assert bodies[1:] == [{"session_id": turn.session, "last_event_id": 1}]
    if end in ("timeout", "incomplete", "shutdown"):
        assert turn.state == "recover" and not turn.answer
    elif end == "pause":
        assert turn.state == "wait" and ("wait", "draft") in paints
    else:
        assert turn.answer == final and turn.state == "closed"
        assert paints[0] == ("open", "draft") and turn.draft == "draft"


def test_turn_identity_and_replay():
    turn = Turn("s", turn_id="mine")
    raw = frame("token", 1, "a")
    for record in sse_frames(stream(raw)):
        turn.apply(record["event"], record["data"])
    turn.apply("token", {"turn_id": "other", "content": "wrong"})
    turn.apply("approval_required", {"replay": True, "interrupt_id": "expired"})
    assert turn.state == "open" and turn.draft == "a"
