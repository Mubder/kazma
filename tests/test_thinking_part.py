"""The turn's ``thinking`` part: the model's thinking text kept with the
chat's own saved turn (``agent/show_thinking.py``).

- ``_merge_thinking_part`` against the shared fixture
  (``tests/fixtures/unified_turn/merge/thinking_merge.json``; the JavaScript
  side reads the same file in ``tests/js/test_thinking_part.js``, run here
  too), and through ``merge_parts`` the way ``reply_sink`` writes a turn.
- It is never the answer and never an activity row.
- The streamer keeps it on the answer text's cadence
  (``DurablePresentation.note_thinking``), and the terminal write keeps it.
- It lives only inside the chat's saved turn: no store of its own, so
  deleting or forgetting the chat removes it (§15 I, §70).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from kazma_ui.turn_document import _merge_thinking_part as merge_thinking_part
from kazma_ui.turn_document import _thinking_of as thinking_of
from kazma_ui.turn_document import activity_of, merge_parts, text_of

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "unified_turn" / "merge" / "thinking_merge.json"
DATA = json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: c["name"])
def test_thinking_merge(case):
    got = merge_thinking_part(
        {"type": "thinking", "segment": "s1", "text": case["old"]},
        {"type": "thinking", "segment": "s1", "text": case["new"]},
    )
    assert got == {"type": "thinking", "segment": "s1", "text": case["expect"]}


def test_the_javascript_side_reads_the_same_cases():
    node = shutil.which("node")
    if not node:  # pragma: no cover - CI always has node
        pytest.skip("node not available")
    proc = subprocess.run([node, str(ROOT / "tests" / "js" / "test_thinking_part.js")],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_the_persisted_path_keeps_one_part_per_stretch():
    """Through merge_parts, as reply_sink writes a turn: checkpoints of one
    stretch merge into one part; a second stretch is its own."""
    stored = merge_parts([], [{"type": "thinking", "segment": "s1", "text": "The user"}])
    stored = merge_parts(stored, [{"type": "thinking", "segment": "s1", "text": "The user asks when."}])
    stored = merge_parts(stored, [{"type": "text", "text": "Thursday."}])
    stored = merge_parts(stored, [{"type": "thinking", "segment": "s2", "text": "Now the reply."}])
    # The terminal write: text and its own parts only; the thinking stays.
    stored = merge_parts(stored, [{"type": "text", "text": "Thursday. At ten."}])
    assert [p for p in stored if p["type"] == "thinking"] == [
        {"type": "thinking", "segment": "s1", "text": "The user asks when."},
        {"type": "thinking", "segment": "s2", "text": "Now the reply."},
    ]
    assert thinking_of(stored) == "The user asks when.\n\nNow the reply."
    assert text_of(stored) == "Thursday. At ten."
    assert activity_of(stored) == []


def test_a_later_checkpoint_keeps_the_closed_duration() -> None:
    got = merge_thinking_part(
        {"type": "thinking", "segment": "s1", "text": "The user asks when.", "seconds": 4},
        {"type": "thinking", "segment": "s1", "text": "The user asks when. Now."},
    )
    assert got["text"] == "The user asks when. Now."
    assert got["seconds"] == 4


def test_no_thinking_no_text():
    assert thinking_of([{"type": "text", "text": "x"}]) == ""
    assert thinking_of([{"type": "thinking", "segment": "s", "text": "   "}]) == ""
    assert thinking_of(None) == ""


class _Sink:
    def __init__(self) -> None:
        self.writes: list[list[dict]] = []

    def __call__(self, session_id, turn_id, text, **kwargs):
        self.writes.append(list(kwargs.get("parts") or []))


def test_the_streamer_keeps_it_on_the_answer_texts_cadence(monkeypatch):
    from kazma_ui.sse_chat import _streaming

    sink = _Sink()
    monkeypatch.setattr(_streaming._turn_runtime, "persist_reply", sink)
    durable = _streaming.DurablePresentation("sess", "turn", "th")
    now = durable._thinking_at
    assert durable.note_thinking("s1", "a", now) is False  # not due yet
    assert durable.note_thinking("s1", "a" * (_streaming.DURABLE_TEXT_CHARS + 1), now) is True
    assert asyncio.run(durable.commit("")) is True
    assert sink.writes[-1] == [{"type": "thinking", "segment": "s1",
                                "text": "a" * (_streaming.DURABLE_TEXT_CHARS + 1)}]
    # Time is the other trigger.
    later = durable._thinking_at + _streaming.DURABLE_TEXT_INTERVAL_S + 0.1
    assert durable.note_thinking("s1", "a" * (_streaming.DURABLE_TEXT_CHARS + 2), later) is True
    # Whatever is noted goes out with the next commit, the terminal one too.
    durable.note_thinking("s1", "the rest", now)
    assert asyncio.run(durable.commit("", force=True)) is True
    closed = [p for p in sink.writes[-1] if p.get("type") == "thinking"]
    assert closed and closed[0]["text"] == "the rest" and closed[0]["segment"] == "s1"
    assert int(closed[0].get("seconds") or 0) >= 1


def test_a_failed_checkpoint_keeps_the_thinking_for_the_next(monkeypatch):
    from kazma_ui.sse_chat import _streaming

    def _fails(*args, **kwargs):
        raise OSError("disk")

    monkeypatch.setattr(_streaming._turn_runtime, "persist_reply", _fails)
    durable = _streaming.DurablePresentation("sess", "turn", "th")
    durable.note_thinking("s1", "kept", durable._thinking_at)
    assert asyncio.run(durable.commit("")) is False
    sink = _Sink()
    monkeypatch.setattr(_streaming._turn_runtime, "persist_reply", sink)
    assert asyncio.run(durable.commit("")) is True
    assert sink.writes[-1] == [{"type": "thinking", "segment": "s1", "text": "kept"}]


def test_no_session_no_write():
    from kazma_ui.sse_chat import _streaming

    durable = _streaming.DurablePresentation("", "", "th")
    assert durable.note_thinking("s1", "x" * 5000, 0.0) is False


def test_it_has_no_store_of_its_own():
    """It is a part of the chat's saved turn (the chat store), so deleting or
    forgetting the chat takes it: no module writes it anywhere else."""
    writers = []
    for path in (ROOT / "kazma-core" / "kazma_core").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if '"type": "thinking"' in text:
            writers.append(path.name)
    assert writers == [], writers
    ui = [p.name for p in (ROOT / "kazma-ui" / "kazma_ui").rglob("*.py")
          if '"type": "thinking"' in p.read_text(encoding="utf-8", errors="replace")]
    assert sorted(ui) == ["_streaming.py", "turn_document.py"], ui
