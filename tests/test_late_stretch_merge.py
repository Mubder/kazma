"""A turn's text stretches keep their places whatever order they are saved in.

tests/js/test_late_stretch_merge.js reads the same fixture, so the server's
merge and the page's cannot drift apart. The rest is the writers: a resumed
run goes on numbering, the final save is not cut, and Stop is said on the row.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from kazma_ui.turn_document import merge_parts, next_stretch

DATA = json.loads((Path(__file__).resolve().parent / "fixtures" / "unified_turn" / "merge"
                   / "late_stretch_merge.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["name"])
def test_late_stretches(case):
    parts: list[dict[str, Any]] = []
    for write in case["writes"]:
        parts = merge_parts(parts, write)
    assert [p["text"].strip() for p in parts if p["type"] == "text"] == case["texts"]
    assert [p["type"] for p in parts] == case["order"]


def test_the_next_number():
    assert next_stretch(None) == next_stretch([]) == 0
    assert next_stretch([{"type": "text", "text": "legacy"}]) == 0
    assert next_stretch([{"type": "text", "text": "a", "stretch": 0}, {"type": "tool"},
                         {"type": "text", "text": "b", "stretch": 3}]) == 4


@pytest.fixture()
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    from kazma_ui.reply_sink import open_reply_turn
    from kazma_ui.session_manager import get_session_manager, reset_session_manager

    reset_session_manager()
    store = get_session_manager()
    chat = store.get_or_create("late")
    chat.thread_id = "late"
    chat.messages = [{"role": "user", "content": "go"}]
    store.put(chat)
    yield "late", open_reply_turn("late")
    reset_session_manager()


def _row(session) -> dict[str, Any]:
    from kazma_ui.session_manager import get_session_manager

    sid, turn = session
    return next((m for m in get_session_manager().get(sid).messages if m.get("turn_id") == turn), {})


def _texts(session) -> list[str]:
    return [p["text"] for p in _row(session)["parts"] if p["type"] == "text"]


async def _two_runs(session, *, goes_on: bool) -> None:
    """The run that asked, then the run that went on after the approval."""
    from kazma_ui.sse_chat._streaming import DurablePresentation

    sid, turn = session
    await DurablePresentation(sid, turn, sid).commit("I will write it.", force=True)
    after = DurablePresentation(sid, turn, sid)
    if goes_on:
        await after.continue_turn()
    await after.commit("The note is written, and nothing else was changed.", force=True)


def test_a_resumed_run_keeps_what_was_said_before_the_question(session):
    asyncio.run(_two_runs(session, goes_on=True))
    assert _texts(session) == ["I will write it.", "The note is written, and nothing else was changed."]


def test_control_counting_from_zero_again_replaced_it(session):
    asyncio.run(_two_runs(session, goes_on=False))
    assert _texts(session) == ["The note is written, and nothing else was changed."]


def test_the_final_save_keeps_the_answers_first_words(session):
    """At the end the running text gives way to the answer alone: cut by the
    length of the steps before it, the answer was stored from its middle."""
    from kazma_ui.sse_chat._streaming import DurablePresentation

    sid, turn = session
    answer = "The note is written and checked. It holds one line."
    said = "Now I will look at the folder."

    async def run() -> None:
        saved = DurablePresentation(sid, turn, sid)
        saved.note({"type": "tool", "name": "file_list", "call_id": "c1", "state": "running"})
        await saved.commit(said)
        await saved.commit(answer, force=True)

    asyncio.run(run())
    assert _texts(session) == [said, answer]


# ── Stop, on the row ─────────────────────────────────────────────────


def _stop(session) -> bool:
    from kazma_ui.reply_sink import mark_reply_stopped

    sid, turn = session
    return mark_reply_stopped(sid, sid, turn)


def test_a_stopped_turn_says_so_and_is_closed(session):
    from kazma_ui.reply_sink import current_reply_turn, upsert_reply

    sid, turn = session
    assert upsert_reply(sid, turn, "Half an ans", open_turn=True)
    before = _row(session)["rev"]
    assert _stop(session) is True
    row = _row(session)
    assert row["stopped"] is True and not row.get("open") and row["closed_at"]
    assert row["content"] == "Half an ans" and row["rev"] > before
    assert current_reply_turn(sid) == ""


def test_a_late_save_of_the_cut_run_does_not_unsay_it(session):
    from kazma_ui.reply_sink import upsert_reply

    sid, turn = session
    assert _stop(session) is True  # before its first word: it gets a row
    assert upsert_reply(sid, turn, "Half an ans", open_turn=True)
    row = _row(session)
    assert row["stopped"] is True and not row.get("open") and row["content"] == "Half an ans"


def test_only_the_stopped_turn_is_marked(session):
    from kazma_ui.reply_sink import mark_reply_stopped

    sid, _turn = session
    assert mark_reply_stopped(sid, sid, "") is False
    assert _stop(session) is True
    from kazma_ui.session_manager import get_session_manager

    assert [bool(m.get("stopped")) for m in get_session_manager().get(sid).messages] == [False, True]
