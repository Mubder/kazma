"""LangGraph event streaming and SSE attach/resume.

Extracted from the former 3,099-line ``kazma_ui/sse_chat.py``
(audit O5). Bodies are unchanged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections.abc import AsyncGenerator
from typing import Any

from fastapi import APIRouter
from kazma_core.exceptions import sanitize_error
from kazma_core.safety.prompt_fence import observation_text
from kazma_core.shutdown import SHUTDOWN_WAKE, is_shutting_down

logger = logging.getLogger(__name__)


async def _task_plan_frame(thread_id: str, since: float | None = None) -> dict[str, Any] | None:
    """The plan card's frame, or None when the runtime is off or there is no plan.

    *since*: the turn's start, so a task that finished in this turn still
    sends its last change. The ledger read stays off the event loop.
    """
    if not thread_id:
        return None
    from kazma_core.agent.plan_card import frame_for

    return await asyncio.to_thread(frame_for, thread_id, since=since)

# ══════════════════════════════════════════════════════════════════════════
# Turn Delivery V2 — SSE cursor attach (replay + live reattach)
# ══════════════════════════════════════════════════════════════════════════

#: Idle tick budget for the attach stream: ~10s per tick, 30 ticks ≈ 5 min
#: of TOTAL silence (no events AND no running turn) before closing.
_ATTACH_IDLE_TIMEOUT_S = 10.0
_ATTACH_MAX_IDLE_TICKS = 30

#: Journal frame types that terminate an attached stream.
#: HITL pause is NOT terminal — the attach stays on the journal until a
#: real ``done``/``turn_complete`` (or a fatal ``error``). An *interrupted*
#: done is the pause marker (``_drive_graph_to_journal`` uses
#: wait_for_resume=False, so HITL still journals done); treating that as
#: terminal closed the tail between sequential gates and the operator saw
#: the placeholder until refresh (2026-09-19).
_SSE_ATTACH_TERMINAL = frozenset({"done", "turn_complete", "stream_end", "error"})


async def _no_events() -> AsyncGenerator[Any, None]:
    """No graph events: a turn refused before it started, for its space's or
    its person's share of turns (Spaces S4-04)."""
    return
    yield


def _attach_frame_is_terminal(frame: dict[str, Any]) -> bool:
    """True when an attach subscriber should close after yielding *frame*."""
    ftype = str((frame or {}).get("type") or "")
    if ftype not in _SSE_ATTACH_TERMINAL:
        return False
    if ftype in ("done", "turn_complete"):
        data = (frame or {}).get("data") or {}
        if data.get("interrupted"):
            return False
    return True


def _shutdown_done_payload(turn_id: str = "") -> dict[str, Any]:
    """The ``done`` a stream ends with when Kazma restarts under its turn
    (FA-262): no content, ``stopped_for_shutdown``, the notice in the page's
    language. One payload for the turn's own stream and for every tab
    attached to it."""
    from kazma_ui.i18n import current_language
    from kazma_ui.i18n import t as _t

    payload: dict[str, Any] = {
        "content": "",
        "stopped_for_shutdown": True,
        "notice": _t("chat.restarting_notice", current_language()),
        "interrupted": False,
    }
    if turn_id:
        payload["turn_id"] = turn_id
    return payload

#: Threads sitting on a graph interrupt. Attach must not close just because
#: the pump task finished — the graph is paused, not over.
_paused_threads: set[str] = set()


def mark_thread_paused(thread_id: str) -> None:
    if thread_id:
        _paused_threads.add(thread_id)


def mark_thread_unpaused(thread_id: str) -> None:
    _paused_threads.discard(thread_id or "")


def is_thread_paused(thread_id: str) -> bool:
    return bool(thread_id) and thread_id in _paused_threads


#: Argument keys that identify nothing to a reader.
_HB_SKIP_ARGS = frozenset({"session_id", "thread_id", "workspace_id", "turn_id", "id"})
#: Preferred order for "what is this tool acting on".
_HB_PREFER_ARGS = (
    "query", "q", "path", "file", "file_path", "url", "name",
    "command", "cmd", "pattern", "text", "prompt", "title", "to",
)


def _tool_end_fields(data: Any) -> tuple[str, str]:
    """A finished call's output text and its row's state, on every path.

    The streaming path and the approval-resume path both turn an
    ``on_tool_end`` into a stored row and a ``tool_result`` frame. The resume
    path sent its frame without ``state``, so a call that failed after an
    Approve painted "Done" live while the stored row said "Failed" (live
    2026-11-05). One function, so the two cannot drift again. The text is
    what the tool said, its data fences opened (``observation_text``).
    """
    data = data if isinstance(data, dict) else {}
    output = data.get("output", "")
    if hasattr(output, "content"):
        output = output.content
    elif isinstance(output, dict):
        output = output.get("content", json.dumps(output, ensure_ascii=False))
    # A call that ended in an error -- refused before it ran, or failing --
    # is a failed row, not a done one (2026-11, FA-253).
    state = "failed" if data.get("error") else "done"
    # The row is for a person: the data fence's preamble is for the model.
    return observation_text(str(output if output is not None else ""))[:5000], state


def hb_arg_summary(inputs: Any, limit: int = 48) -> str:
    """One short quoted value naming what a tool is acting on.

    A heartbeat that says only ``tool: file_search`` for two minutes tells
    the reader far less than one naming the query that is taking two
    minutes. Mirrors ``_tcArgSummary`` in chat.js so the live card reads the
    same whether the frame came from ``tool_call`` or from a heartbeat.
    """
    obj = inputs
    if isinstance(obj, str):
        s = obj.strip()
        if not s:
            return ""
        if s[0] in "{[":
            try:
                obj = json.loads(s)
            except (ValueError, TypeError):
                return _hb_quote(s, limit)
        else:
            return _hb_quote(s, limit)
    if isinstance(obj, (list, tuple)):
        return hb_arg_summary(obj[0], limit) if obj else ""
    if not isinstance(obj, dict):
        return ""
    for key in _HB_PREFER_ARGS:
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return _hb_quote(val, limit)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return _hb_quote(str(val), limit)
    for key, val in obj.items():
        if key in _HB_SKIP_ARGS:
            continue
        if isinstance(val, str) and val.strip():
            return _hb_quote(val, limit)
        if isinstance(val, (int, float, bool)):
            return _hb_quote(str(val), limit)
    return ""


def _hb_quote(text: str, limit: int) -> str:
    s = " ".join(str(text).split())
    if not s:
        return ""
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return "“" + s + "”"


from kazma_ui.sse_chat._helpers import (
    _extract_hitl_payload,
    _this_turn_assistant_text,
    _user_facing_reply,
)
from kazma_ui.sse_chat._persistence import (
    _persist_detached_reply,
)
#: Imported as a MODULE, and every call below is qualified, so the function is
#: resolved at call time.
#:
#: This was `from kazma_ui.turn_runtime import persist_reply`, which binds the
#: function object into this module's namespace at import. That is a private
#: copy nothing can reach afterwards, and it broke a test suite for weeks
#: without anyone knowing (diagnosed 2026-09-21):
#:
#:   1. test_hitl_gate_read_cutover monkeypatches turn_runtime.persist_reply
#:      with a fake that returns True and writes nothing.
#:   2. While that patch is live, something imports THIS module for the first
#:      time, and line 137 captures the fake.
#:   3. monkeypatch restores turn_runtime.persist_reply at teardown. It cannot
#:      reach the copy here, so this module calls the fake for the rest of the
#:      process.
#:
#: Every later test that persists through this module then saw commit() return
#: True while nothing was written — five failures in
#: test_turn_durable_presentation, blamed on the test that merely ran last.
#: Whether it happens at all depends on import ORDER, which depends on how the
#: suite is partitioned into chunks, so adding two unrelated test files
#: anywhere in the tree could turn it on or off.
#:
#: Every other caller of persist_reply in this codebase already imports it
#: inside the function (ws_chat, hitl_gate_bridge, _persistence, sse_chat's
#: __init__). This module was the only module-level binding, and the only one
#: that could go stale.
from kazma_ui import turn_runtime as _turn_runtime

__all__: list[str] = []


def _hitl_persist_parts(
    content: str,
    interrupted: bool,
    hitl_payload: dict[str, Any] | None,
    *,
    state: str | None = None,
    streamed: str = "",
) -> list[dict[str, Any]] | None:
    """SessionStore parts so refresh can rebuild the HITL card.

    *streamed* is the superseded narration (multi-hop text accumulation).
    When it differs from the terminal *content*, it lands in a ``reasoning``
    part — preserved for the CoT accordion instead of replacing the answer.

    **A paused turn has not answered yet.** When *interrupted*, whatever
    the model said is narration by definition: it stopped to ask
    permission. ``parts_from_stream(X, X)`` cannot know that — with
    nothing to compare against it classifies X as ``text`` — so the pause
    is stated here instead.

    Without this, a refresh mid-pause puts the narration back under the
    CoT block as though it were the reply, while the live client (which
    folds it at the gate, ``turn_document.js:foldNarration``) shows it in
    the thoughts region. Live and hydrated must agree; that is what the
    plan's convergence oracle checks.
    """
    from kazma_ui.turn_document import parts_from_stream

    narration = (streamed or content or "").strip()
    if interrupted:
        # The narration stays a text stretch. A refresh draws it where it
        # was written; it is not an answer until the turn ends.
        parts = (
            [{"type": "text", "text": narration, "stretch": 0}] if narration else []
        )
    else:
        parts = parts_from_stream(
            streamed=streamed or content or "", final=content or ""
        )
    if hitl_payload:
        payload = dict(hitl_payload)
        iid = str(payload.get("interrupt_id") or "")
        resolved = str(state or "") or ("pending" if interrupted else "settled")
        parts.append({
            "type": "hitl",
            "tool": str(payload.get("tool") or ""),
            "state": resolved,
            "interrupt_id": iid,
            "payload": payload,
        })
    return parts


#: Minimum wall seconds between two answer-text checkpoints.
#: Text is the high-frequency stream; a write per token would be one SQLite
#: transaction per token. Activity does NOT go through this throttle.
DURABLE_TEXT_INTERVAL_S = float(
    os.environ.get("KAZMA_TURN_DURABLE_INTERVAL_S", "2.0") or 2.0
)

#: ...or this many new characters, whichever comes first. A fast answer
#: checkpoints on volume; a slow one checkpoints on time.
DURABLE_TEXT_CHARS = int(
    os.environ.get("KAZMA_TURN_DURABLE_CHARS", "600") or 600
)


class DurablePresentation:
    """Incremental durable presentation state for one streaming turn.

    ``docs/plans/UNIFIED_TURN_BLOCK.md`` §8 and the Phase 0 report §5.2: the
    pump had **no write inside the token loop**. Between the first token and
    the pause or terminal write, the only copy of the turn's presentation
    state was the in-process journal (``delivery.py``: "process-local memory
    only") and the LangGraph checkpoint, which holds messages — not emitted
    reasoning, not tool activity, not partial answer text. A restart mid-turn
    lost all three, and tool activity was never persisted at all: the
    terminal write builds parts from text and the HITL payload only, so a
    finished turn's transcript had gate rows and nothing else.

    Two different guarantees, deliberately named apart:

    **Activity is persist-then-publish.** A tool part is committed BEFORE its
    frame is emitted, so anything the client was told about a tool is
    recoverable. Tool events are a handful per turn, so the cost is one
    SQLite transaction each.

    **Answer text is checkpointed.** Committing before each token would be a
    transaction per token. Text is written when
    :data:`DURABLE_TEXT_CHARS` new characters or
    :data:`DURABLE_TEXT_INTERVAL_S` seconds have passed, whichever first.
    Tokens published since the last checkpoint are **not durable**, and the
    plan is explicit that the strong guarantee must not be claimed where
    persistence is only periodic. It is not claimed. The bound is the
    checkpoint interval, it is configurable, and it is measured by
    ``tests/test_turn_durable_presentation.py``.

    Writes go through the same ``reply_sink`` upsert as every other turn
    write — one durable owner, keyed by the same ``reply_turn_id`` — so a
    checkpoint and the terminal write converge on one row rather than
    racing. Never raises: a persistence failure is reported and the turn
    continues, because dropping the answer to protect a checkpoint would
    trade a recoverable gap for a certain loss.
    """

    def __init__(
        self, session_id: str, reply_turn_id: str, thread_id: str = ""
    ) -> None:
        self.session_id = str(session_id or "")
        self.reply_turn_id = str(reply_turn_id or "")
        self.thread_id = str(thread_id or "")
        # Seeded with "now", not 0.0. Against a monotonic clock, 0.0 means
        # "infinitely long ago", so the very first token of every turn
        # tripped the time trigger and the interval bounded nothing.
        self._last_at = time.monotonic()
        self._last_len = 0
        #: Diagnostics for the write-amplification measurement.
        self.writes = 0
        self.failures = 0
        # The model's thinking text of this stretch, as the turn's
        # ``thinking`` part (``agent/show_thinking.py``): kept on the answer
        # text's cadence, the latest record replacing the last.
        self._thinking: dict[str, Any] | None = None
        self._thinking_at = time.monotonic()
        self._thinking_len = 0
        # Closed text stretches, in order, and the text of the accumulator
        # they cover. The open stretch is what follows it. A tool start closes
        # the stretch so the tool lands after it, not instead of it.
        self._flow: list[dict[str, Any]] = []
        self._pending: list[dict[str, Any]] = []
        self._closed = ""
        self._arm_close = False
        # Whether the model has said something since the last closed stretch.
        self._speaking = False
        # The parts last written. A pause merges the gate into these
        # stretches instead of sending the whole accumulator as stretch 0.
        self._written: list[dict[str, Any]] = []
        # Wall time the thinking text of a segment started, and the closed
        # duration once a tool, the answer, or the end of the turn follows it.
        self._think_wall: dict[str, float] = {}
        self._think_secs: dict[str, int] = {}
        # The number of this run's first text stretch (continue_turn).
        self._first_stretch = 0

    async def continue_turn(self) -> None:
        """Number this run's text after what the turn already holds.

        A turn that waited for an approval goes on in a new run, with a new
        one of these. Counting from 0 again, its first text replaced what the
        model had said before it asked, and the answer was stored twice
        (live 2026-12-16). Called before the run starts, while the stored
        row holds only the runs before it. Never raises.
        """
        if not self.enabled:
            return
        from kazma_ui.reply_sink import stored_stretches

        self._first_stretch = await asyncio.to_thread(stored_stretches, self.session_id, self.reply_turn_id)

    def _next_stretch(self, parts: list[dict[str, Any]]) -> int:
        return self._first_stretch + sum(1 for p in parts if p.get("type") == "text")

    def _open_text(self, text: str) -> str:
        """The part of *text* no closed stretch covers: what is being said now.

        *text* is the run's accumulator. At the end it gives way to the answer
        alone, as the checkpoint holds it, which does not start with the
        closed stretches. When the model has spoken since the last of them,
        the answer is the open stretch, whole (cut by their length, its first
        words were lost: 2026-12-16). When it has not, its last words are
        already a stretch of their own, and the checkpoint only repeats them:
        taken for new, the same narration was stored twice.
        """
        if text.startswith(self._closed):
            rest = text[len(self._closed):]
            self._speaking = bool(rest.strip())
            return rest
        said, before = text.strip(), self._closed.strip()
        last = next((str(p.get("text") or "") for p in reversed(self._flow) if p.get("type") == "text"), "")
        if not self._speaking and (said in (before, last) or before.endswith("\n" + said)):
            return ""
        return text

    @property
    def holds_text(self) -> bool:
        """Whether the row holds this run's text, each stretch in its place."""
        return any(p.get("type") == "text" and p.get("stretch") not in (None, "") for p in self._written)

    @property
    def enabled(self) -> bool:
        return bool(self.session_id and self.reply_turn_id)

    def note(self, part: dict[str, Any]) -> None:
        """Queue one presentation part for the next commit."""
        if isinstance(part, dict) and part.get("type"):
            self._pending.append(part)
            if part.get("type") == "tool" and str(part.get("state") or "") == "running":
                self._arm_close = True

    def _place(self, flow: list[dict[str, Any]], part: dict[str, Any]) -> None:
        """Put *part* in *flow*: a tool call updates its own row."""
        from kazma_ui.turn_document import merge_tool_part, running_plan_step, tool_call_id_of

        if part.get("type") == "tool":
            call_id = tool_call_id_of(part)
            if call_id:
                for i, old in enumerate(flow):
                    if old.get("type") == "tool" and tool_call_id_of(old) == call_id:
                        flow[i] = merge_tool_part(old, part)
                        return
            # A new call records the plan step running now (option B).
            step = part.get("step") or running_plan_step(flow)
            if step:
                flow.append({**part, "step": step})
                return
        if part.get("type") == "thinking":
            segment = str(part.get("segment") or "")
            for i, old in enumerate(flow):
                if old.get("type") == "thinking" and str(old.get("segment") or "") == segment:
                    flow[i] = dict(part)
                    return
        flow.append(dict(part))

    def _freeze_thinking(self, now_wall: float) -> None:
        """Close each thinking segment's clock once. A later note does not
        walk the stored duration forward: the page freezes "Thought for N s"
        when the stretch stops being the live one."""
        for seg, started in self._think_wall.items():
            if seg in self._think_secs:
                continue
            self._think_secs[seg] = max(1, int(round(now_wall - started)))

    def _apply_think_secs(self, flow: list[dict[str, Any]]) -> None:
        for part in flow:
            if part.get("type") != "thinking":
                continue
            secs = self._think_secs.get(str(part.get("segment") or ""))
            if secs:
                part["seconds"] = secs

    def parts_for_pause(
        self,
        content: str,
        hitl_payload: dict[str, Any] | None,
        streamed: str = "",
    ) -> list[dict[str, Any]]:
        """The pause write. The checkpoint already holds the text stretches.

        Sending the whole accumulator as ``stretch: 0`` overwrote the first
        stretch and left the later one in place, so a reload showed that
        narration twice with the tool between the copies. The gate is merged
        into the stretches ``commit`` already wrote.
        """
        parts = _hitl_persist_parts(
            content, True, hitl_payload, streamed=streamed,
        ) or []
        if self.holds_text:
            parts = [
                p for p in parts
                if not (isinstance(p, dict) and p.get("type") == "text")
            ]
        return parts

    def note_thinking(self, segment: str, text: str, now: float) -> bool:
        """Record this stretch's thinking text so far; True when it is due a
        commit (the answer text's rule: :data:`DURABLE_TEXT_CHARS` new
        characters or :data:`DURABLE_TEXT_INTERVAL_S` seconds)."""
        if not self.enabled or not text:
            return False
        seg = str(segment or "")
        if seg not in self._think_wall:
            self._think_wall[seg] = time.time()
        self._thinking = {"type": "thinking", "segment": seg, "text": text}
        return (len(text) - self._thinking_len >= DURABLE_TEXT_CHARS
                or (now - self._thinking_at) >= DURABLE_TEXT_INTERVAL_S)

    def text_is_due(self, text: str, now: float) -> bool:
        if not self.enabled:
            return False
        self._open_text(text)  # notes that the model is speaking
        if len(text) - self._last_len >= DURABLE_TEXT_CHARS:
            return True
        return bool(text) and (now - self._last_at) >= DURABLE_TEXT_INTERVAL_S

    async def commit(self, text: str = "", *, force: bool = False) -> bool:
        """Write queued parts (and optionally *text*) durably.

        Returns True when something was written. Off the event loop: the
        sink is synchronous SQLite and a token stream must not stall on it.
        """
        if not self.enabled:
            return False
        now = time.monotonic()
        wants_text = force or self.text_is_due(text, now)
        thinking = self._thinking
        if not self._pending and not wants_text and thinking is None and not self._arm_close:
            return False
        body = str(text or "")
        flow = [dict(p) for p in self._flow]
        closed, rest = self._closed, self._open_text(body)
        if self._arm_close:
            stretch = rest.strip()
            if stretch:
                flow.append({"type": "text", "text": stretch, "stretch": self._next_stretch(flow)})
            closed, rest = (body or closed), ""
        for part in self._pending:
            self._place(flow, part)
        if thinking is not None:
            self._place(flow, thinking)
        open_text = ""
        if wants_text and body:
            open_text = rest.strip()
        if self._arm_close or force or open_text:
            self._freeze_thinking(time.time())
        self._apply_think_secs(flow)
        parts = [dict(p) for p in flow]
        if open_text:
            parts.append({"type": "text", "text": open_text, "stretch": self._next_stretch(parts)})
        if not parts:
            return False
        try:
            text_out = body if wants_text else ""
            await asyncio.to_thread(
                _turn_runtime.persist_reply,
                self.session_id,
                self.reply_turn_id,
                text_out,
                # The turn is still running. `open_turn` is what marks the
                # row recoverable-but-unfinished, and it is how
                # `_checkpoint_backfill_unanswered` recognises a turn a
                # restart interrupted.
                interrupted=True,
                # `upsert_reply` refuses to CREATE a row with no text and no
                # `pending` — so the very first checkpoint of a turn, which
                # is usually a tool row before any token has arrived, was
                # silently dropped. `pending` says exactly what is true
                # here (a bubble with activity and no answer yet) and is
                # retired by the first text that lands.
                pending=not text_out.strip(),
                thread_id=self.thread_id,
                parts=parts,
            )
            self._flow = flow
            self._written = parts
            self._pending = []
            self._closed = closed
            if self._arm_close:
                self._speaking = False
            self._arm_close = False
            if thinking is not None:
                self._thinking = None
                self._thinking_at = now
                self._thinking_len = len(str(thinking.get("text") or ""))
            self.writes += 1
            if wants_text:
                self._last_at = now
                self._last_len = len(body)
            return True
        except Exception:
            self.failures += 1
            logger.warning(
                "[SSE] durable presentation checkpoint failed thread=%s turn=%s",
                self.thread_id[:12],
                self.reply_turn_id[:12],
                exc_info=True,
            )
            # Pending parts stay queued: the next checkpoint carries them.
            # `_flow` is unchanged, so a failed write is not applied twice.
            return False


#: The most of one stretch's thinking text the turn keeps (§56: nothing a
#: turn stores grows without bound): its first and last halves, an ellipsis
#: between. A model can think for many minutes; the page shows all of it
#: live, a reload shows this much.
THINKING_KEEP_CHARS = 16_000
_THINKING_CUT = "\n\n[…]\n\n"


def _bounded_thinking(text: str, keep: int = THINKING_KEEP_CHARS) -> str:
    """*text* with at most *keep* characters of its own: the first and last
    halves around :data:`_THINKING_CUT`. Stable under appending: bounding
    ``_bounded_thinking(a) + b`` keeps the same head and the newest tail."""
    if len(text) <= keep + len(_THINKING_CUT):
        return text
    half = keep // 2
    return text[:half] + _THINKING_CUT + text[-(keep - half):]


class _ThinkingText:
    """One running stretch's thinking text, as the page gets it and the turn
    keeps it (``agent/show_thinking.py``). A new model call's thinking (after
    a tool) starts its own paragraph -- as :func:`_paragraph_break` does for
    the answer -- or two calls' thinking ran together ("...search the
    web.The results show...")."""

    def __init__(self, segment: str) -> None:
        self.segment = segment
        self.text = ""
        self._new_call = False

    def new_call(self) -> None:
        """A model call starts after a tool: its thinking is a new paragraph."""
        self._new_call = True

    def add(self, piece: str) -> str:
        """Take *piece*; answer it as the page is sent it ("" for nothing)."""
        if not piece:
            return ""
        if self._new_call and self.text.strip():
            piece = "\n\n" + piece.lstrip()
        self._new_call = False
        self.text = _bounded_thinking(self.text + piece)
        return piece


async def _note_memory(durable: DurablePresentation, payload: Any, text: str) -> None:
    """Record the memory the turn was shown as its ``memory`` part and commit
    it before the ``memory_explain`` frame goes out (persist, then publish --
    the tool rows' rule). The chat's memory panel drew nothing from the
    unified turn block's Phase 5 (2026-09-20) until 2026-09-27: its markup was
    gone and the frame was never stored, so a reload lost it too."""
    from kazma_ui.turn_document import memory_part

    part = memory_part(payload if isinstance(payload, dict) else None)
    if part is not None:
        durable.note(part)
        await durable.commit(text)


def stamp_hitl_part_state(
    session_id: str,
    reply_turn_id: str,
    *,
    state: str,
    thread_id: str = "",
    tool: str = "",
    payload: dict[str, Any] | None = None,
    interrupt_id: str = "",
) -> None:
    """Merge a HITL state transition into the open turn row. Never raises.

    Empty content is intentional: ``upsert_reply`` keeps the longer stored
    text. Payload from a previous pending part is kept by ``merge_hitl_part``.
    """
    if not session_id or not reply_turn_id or not state:
        return
    try:
        body = dict(payload) if isinstance(payload, dict) else {}
        iid = str(
            interrupt_id
            or body.get("interrupt_id")
            or ""
        )
        if iid:
            body["interrupt_id"] = iid
        if thread_id and not body.get("thread_id"):
            body["thread_id"] = thread_id
        if tool and not body.get("tool"):
            body["tool"] = tool
        open_turn = str(state).lower() in (
            "pending",
            "approved",
            "denied",
            "inflight",
        )
        _turn_runtime.persist_reply(
            session_id,
            reply_turn_id,
            "",
            interrupted=open_turn,
            thread_id=thread_id,
            parts=[{
                "type": "hitl",
                "tool": str(tool or body.get("tool") or ""),
                "state": str(state),
                "interrupt_id": iid,
                "payload": body,
            }],
        )
    except Exception:
        logger.debug("[SSE] hitl part stamp skipped", exc_info=True)

router = APIRouter(tags=["chat-sse"])


# ══════════════════════════════════════════════════════════════════════════
# Detached turn registry — keeps graph tasks alive across client disconnects
# ══════════════════════════════════════════════════════════════════════════
# Strong-reference map: thread_id → running graph pump task. Prevents CPython
# from garbage-collecting the task when the SSE generator is cancelled by a
# client disconnect (refresh / tab switch). The task runs to completion;
# the checkpointer + done_callback persist the result so the client finds
# it on reload.
#
# The registry is SHARED with the WebSocket transport (kazma_ui.active_turns)
# so a WS turn is visible to the SSE duplicate-turn guard and to the session
# status endpoint — otherwise a refresh could start a second concurrent
# graph run on the same thread/checkpointer.  ``_active_turns`` stays as a
# back-compat alias to the shared dict.
from kazma_ui.active_turns import (
    DETACHED_TTL_S,
    active_turns,
    get_active_turn,
    is_turn_running,
    mark_turn_orphaned,
    pump_is_stalled,
    register_turn,
    unregister_turn,
)
from kazma_ui.delivery import get_turn_broker, is_replayable

_active_turns = active_turns  # type: ignore[name-defined]

# T1: strong references to detached-pump watchdog tasks so CPython never
# GCs one while its pump is still running.
_watchdog_tasks: set[asyncio.Task] = set()


# ══════════════════════════════════════════════════════════════════════════
# SSE frame helper (imported from shared utility)
# ══════════════════════════════════════════════════════════════════════════

from kazma_ui.sse_utils import sse_frame as _sse_frame


def _paragraph_break(acc: str) -> str:
    """What separates *acc* from the next model call's narration: a blank
    line, so two narrations stay two paragraphs (resilience plan I).

    The live path added it only when *acc* ended in no whitespace, so a
    narration ending in one newline ran into the next one (Markdown joins
    single newlines), and the resume leg after an approval added nothing.
    """
    if not acc or acc.endswith("\n\n"):
        return ""
    return "\n" if acc.endswith("\n") else "\n\n"


async def _drive_graph_to_journal(
    graph: Any,
    input_state: dict[str, Any] | Any,
    config: dict[str, Any],
    *,
    thread_id: str = "",
    session_id: str = "",
    reply_turn_id: str = "",
) -> None:
    """Run the graph and journal every frame. No HTTP body.

    Approve/watchdog resume use this so the browser is only a journal
    subscriber. HITL pause journals ``approval_required`` and returns
    without a terminal ``done``.
    """
    async for _frame in _stream_langgraph_events(
        graph,
        input_state,
        config,
        thread_id=thread_id,
        session_id=session_id,
        reply_turn_id=reply_turn_id,
        wait_for_resume=False,
    ):
        pass


async def _stream_langgraph_events(
    graph: Any,
    input_state: dict[str, Any] | Any,
    config: dict[str, Any],
    *,
    thread_id: str = "",
    session_id: str = "",
    reply_turn_id: str = "",
    wait_for_resume: bool = False,
) -> AsyncGenerator[str, None]:
    """Consume LangGraph astream_events and yield SSE frames.

    This is the core generator that maps LangGraph v2 event types to the
    SSE contract expected by the Alpine.js frontend.

    LangGraph v2 event names we care about:
      on_chat_model_stream  → token
      on_tool_start         → tool_call
      on_tool_end           → tool_result
      on_chain_end          → done (only from the respond node)

    When *input_state* is a ``langgraph.types.Command`` (HITL resume path),
    ``graph.ainvoke()`` is used instead of ``astream_events`` because the
    custom LLMProvider does not emit ``on_chat_model_stream`` events, causing
    ``astream_events`` to hang without producing any frames.  The post-stream
    backfill logic still runs and surfaces assistant text from the checkpoint.

    **Terminal persistence lives here, not in the callers.** Every endpoint
    that streams a graph turn (``/api/chat/stream``, ``/api/approve``,
    hard-steer resume, and anything added later) reaches the same terminal
    block, so the durable write cannot be forgotten by a new caller — which
    is exactly how ``/api/approve`` shipped delivering answers it never
    saved (live incident 2026-08-28). The write goes through
    :mod:`kazma_ui.reply_sink` keyed on *reply_turn_id*, and happens BEFORE
    the ``done`` frame so a refresh the instant the answer appears cannot
    beat the store.

    Args:
        graph: Compiled LangGraph app (must support astream_events/ainvoke).
        input_state: The SupervisorState dict, or a Command for HITL resume.
        config: LangGraph config dict (thread_id, checkpoint_ns, etc.).
        thread_id: Delivery/journal thread (defaults to the config value).
        session_id: Session store id; without it no durable write happens.
        reply_turn_id: Identity of the reply row this turn owns. A HITL
            resume passes the id of the turn it is continuing so the pause
            narration and the final answer share one bubble.

    Yields:
        SSE-formatted strings.
    """
    from kazma_core.observability.correlation import (
        bind_turn_id,
        current_turn_id,
        new_turn_id,
        reset_turn_id,
    )
    from kazma_core.safety.hitl import reset_current_thread_id, set_current_thread_id
    from kazma_core.spaces.threads import ThreadEnded

    # Turn correlation id — binds once per streamed turn so every log line,
    # the terminal done payload, and the stored reply row carry the same
    # identifier. The reply turn id wins when the caller supplied one (HITL
    # resume continuing an earlier turn), so logs follow the turn across the
    # approval pause instead of splitting into two unrelated ids.
    _turn_token = bind_turn_id(reply_turn_id or current_turn_id() or new_turn_id())

    tid = config.get("configurable", {}).get("thread_id") if config else None
    token = set_current_thread_id(tid) if tid else None

    total_tokens = 0
    total_cost = 0.0
    turn_start = time.monotonic()
    # One turn can be several segments (it pauses for approval). The clock
    # and the totals are the TURN's: its LLM calls from the ledger, and its
    # time from the question -- not this segment's (kazma_ui/turn_usage.py).
    from datetime import UTC as _UTC
    from datetime import datetime as _datetime

    from kazma_ui.turn_usage import turn_rate, turn_started_epoch, turn_totals

    _segment_started_iso = _datetime.now(_UTC).isoformat()
    _asked_at = await asyncio.to_thread(
        turn_started_epoch, session_id, reply_turn_id or current_turn_id()
    )
    # Seconds the turn had already run when this segment began.
    _turn_offset_s = max(0.0, time.time() - _asked_at) if _asked_at else 0.0
    # The plan card also shows a task that finished in this turn.
    _plan_since = float(_asked_at) if _asked_at else time.time()
    content_acc = ""  # accumulated assistant text for the done event
    # Streamed narration superseded by the terminal synthesis — persisted as
    # a reasoning part instead of being silently discarded (2026-09-09).
    _narration_acc = ""
    # True between an on_chat_model_start and its first streamed token — used
    # to insert a paragraph break BETWEEN LLM invocations of one turn.
    _first_token_of_model_call = False
    interrupted = False
    # The server began shutting down while this stream ran (FA-262).
    _stopped_for_shutdown = False
    # Somebody ended this run on purpose: Stop, an abort, its chat going away.
    # It has nothing to apologise for, and no card that could not be built.
    _run_cut = False
    thread_id = tid or ""
    _snapshot_info: dict[str, Any] | None = None  # last snapshot_id/iteration from graph state
    # The model that answered, from the turn's checkpoint (``last_model``,
    # the supervisor's: the failover model when one answered). FA-210.
    _answered_by = ""
    # Incremental durable presentation state (plan §8). Before this the pump
    # had no write inside the token loop, so a restart mid-turn lost the
    # partial answer, every tool row and every reasoning note — and tool
    # rows were never persisted at all, at any point in the turn.
    _durable = DurablePresentation(session_id, reply_turn_id, thread_id)
    await _durable.continue_turn()
    # The model's thinking text: sent to the page and kept with the turn only
    # when the owner asked to see it (agent/show_thinking.py). Each running
    # stretch of the turn is its own segment (a turn that pauses for
    # approval thinks again after it).
    from kazma_core.agent.show_thinking import show_thinking
    from kazma_core.db.pg_helpers import store_errors

    try:
        _show_thinking = await asyncio.to_thread(show_thinking)
    except store_errors() as exc:  # the turn runs on; only the display is off
        logger.warning("[SSE] the thinking-text setting could not be read (%s); "
                       "it is not shown this turn", type(exc).__name__)
        _show_thinking = False
    _thinking = _ThinkingText(_segment_started_iso)

    # ── Turn Delivery V2: journaled emit ──────────────────────────────
    # Every client-visible frame of this turn is appended to the per-thread
    # journal (monotonic seq) BEFORE it is yielded, so a reconnecting client
    # presenting its cursor replays exactly what it missed — including the
    # full window while it was disconnected (the pump survives; see the
    # detached-pump block below). The frame carries both an SSE ``id:`` line
    # and a ``seq`` key in the JSON payload.
    _broker = get_turn_broker()

    async def emit_j(event: str, data: dict[str, Any]) -> str:
        if not thread_id:
            return _sse_frame(event, data)
        stamped = await _broker.emit(thread_id, {"type": event, "data": data})
        seq = int(stamped.get("seq") or 0)
        payload = dict(stamped.get("data") or {})
        payload["seq"] = seq
        return _sse_frame(event, payload, id=seq)

    try:
        try:
            # ── Detect Command input (HITL resume path) ─────────────────
            # When resuming from a HITL interrupt, input_state is a
            # langgraph.types.Command object (not a state dict).  In that
            # case astream_events(version="v2") hangs without producing any
            # frames because Kazma's custom LLMProvider does not emit
            # on_chat_model_stream events (see comment below).  The async-for
            # loop never exhausts, so the post-stream backfill logic that
            # reads graph.aget_state() is never reached — the SSE stream stays
            # open with a fake "Thinking…" spinner.
            #
            # Fix: for Command inputs, use graph.ainvoke() which completes
            # synchronously (stopping at any new interrupt), then fall through
            # to the existing post-stream logic that backfills assistant text
            # and detects chained HITL interrupts from the checkpoint.
            from kazma_core.agent.turn_budget import TurnSegment, timed_out_reply
            from langgraph.types import Command as _Command

            # Initialize BEFORE the if/else so the HITL resume path doesn't hit
            # UnboundLocalError at the post-stream `if stream_error:` checks
            # (the resume branch previously never bound this name).
            stream_error: str | None = None
            # The honest reply when the turn's time limit cut this segment
            # (either branch); it is then the turn's answer.
            _timed_out_reply = ""

            _is_resume = isinstance(input_state, _Command)

            if _is_resume:
                # Guard against double-resume race (e.g. user double-clicks
                # YOLO / Approve ~2s apart): if a *different* turn is already
                # running on this thread, catch up on its journal. The drive
                # task that *is* this coroutine must not count as a duplicate
                # — that deadlocked JSON approve (turn c21fd638cdaf, 2026-09-01):
                # register_turn(drive) then Command saw itself running and
                # attached instead of ainvoke, so the graph never left HITL.
                _running = get_active_turn(thread_id)
                _me = asyncio.current_task()
                if (
                    _running is not None
                    and not _running.done()
                    and _running is not _me
                ):
                    logger.warning(
                        "[SSE] Duplicate resume — attaching to in-flight "
                        "turn thread=%s", thread_id,
                    )
                    yield await emit_j("status", {
                        "content": "This turn is already running — catching up.",
                        "status": "thinking",
                    })
                    async for frame in _sse_attach_stream(
                        thread_id, session_id or "", 0,
                        replay_is_history=True, own_turn=reply_turn_id,
                    ):
                        yield frame
                    return
                logger.debug(
                    "[SSE] HITL resume path — using ainvoke() for thread=%s",
                    thread_id,
                )
                # Detach the resume the same way the streaming path detaches
                # its pump. Previously ``ainvoke`` was awaited inline on the
                # request task, so closing the tab after clicking Approve
                # cancelled the graph mid-tool — an approved action could be
                # half-executed and its answer lost. Now the graph owns its
                # own task: a disconnect cancels only the delivery, and the
                # closer persists the result for the next page load.
                from kazma_ui.turn_runtime import invoke_turn

                _resume_task = asyncio.create_task(
                    invoke_turn(
                        graph,
                        input_state,
                        config,
                        session_id=session_id,
                        thread_id=thread_id,
                        turn_id=reply_turn_id,
                        streamed_text=content_acc,
                    )
                )
                register_turn(thread_id, _resume_task)

                def _on_resume_done(t: asyncio.Task) -> None:
                    unregister_turn(thread_id, t)

                _resume_task.add_done_callback(_on_resume_done)
                # shield: cancelling this generator (client left) must not
                # cancel the graph run it detached.
                #
                # Heartbeat while the resumed graph runs: ainvoke journals
                # NOTHING until close_turn, so the Live Task Card would show
                # dead air for the whole resumed execution — the exact
                # "is it hung?" blind spot after an approve (2026-09-03).
                # Journaled heartbeats prove liveness to every attached
                # surface (broker fan-out), not just this HTTP body.
                #
                # ── Live content on the resume leg ─────────────────────
                # ainvoke produces no astream_events, so this branch never
                # registered a delta queue — and EVERYTHING the approved
                # work does happens here. Measured on the four-gate
                # scenario: all four tools ran on resume legs, all eight
                # activity events were emitted, and every one was dropped
                # because no queue was bound to the thread. The operator
                # saw one token frame per leg, backfilled at the end, and
                # no tool rows at all.
                #
                # Binding the same queue the streaming branch uses makes
                # the injected events (llm_stream.emit_token_delta /
                # emit_tool_activity) reach the journal. Only the three
                # kinds that can appear here are mapped; this is not a
                # second copy of the astream event loop and must not grow
                # into one.
                from kazma_core.llm_stream import (
                    register_delta_queue as _reg_q,
                )
                from kazma_core.llm_stream import (
                    unregister_delta_queue as _unreg_q,
                )

                _resume_q: asyncio.Queue = asyncio.Queue(maxsize=2048)
                _after_tool = False  # the next narration is a new model call's
                _reg_q(thread_id, _resume_q, thinking=_show_thinking)
                _last_hb = time.monotonic()
                try:
                    while True:
                        drained: list[Any] = []
                        while True:
                            try:
                                drained.append(_resume_q.get_nowait())
                            except asyncio.QueueEmpty:
                                break
                        for _ev in drained:
                            if not isinstance(_ev, dict):
                                continue
                            _k = str(_ev.get("event") or "")
                            _d = _ev.get("data") or {}
                            if _k == "on_chat_model_stream":
                                _chunk = _d.get("chunk") or {}
                                _txt = (
                                    _chunk.get("content")
                                    if isinstance(_chunk, dict)
                                    else getattr(_chunk, "content", "")
                                )
                                if _txt:
                                    if _after_tool:
                                        # A model call after a tool: its own paragraph.
                                        _after_tool = False
                                        sep = _paragraph_break(content_acc)
                                        if sep:
                                            content_acc += sep
                                            yield await emit_j("token", {"content": sep})
                                    content_acc += str(_txt)
                                    if _durable.text_is_due(
                                        content_acc, time.monotonic()
                                    ):
                                        await _durable.commit(content_acc)
                                    yield await emit_j(
                                        "token", {"content": str(_txt)}
                                    )
                            elif _k == "on_chat_model_retract":
                                # Thinking that had no opening tag: not the
                                # turn's words (llm_stream.emit_retraction).
                                content_acc = content_acc.removesuffix(str(_d.get("text") or ""))
                                await _durable.commit(content_acc)
                            elif _k == "on_chat_model_thinking" and _show_thinking:
                                # The model's thinking text: its own frame,
                                # never the answer (agent/show_thinking.py).
                                _piece = _thinking.add(str(_d.get("text") or ""))
                                if _piece:
                                    if _durable.note_thinking(
                                        _thinking.segment, _thinking.text, time.monotonic()
                                    ):
                                        await _durable.commit(content_acc)
                                    yield await emit_j("thinking", {
                                        "content": _piece, "segment": _thinking.segment,
                                    })
                            elif _k == "on_tool_start":
                                _after_tool = True
                                _thinking.new_call()
                                _durable.note({
                                    "type": "tool",
                                    "name": str(_ev.get("name") or "tool"),
                                    "call_id": str(_ev.get("run_id") or ""),
                                    "summary": hb_arg_summary(_d.get("input")) or "",
                                    "result": hb_arg_summary(_d.get("input")) or "",
                                    "state": "running",
                                })
                                await _durable.commit(content_acc)
                                yield await emit_j("tool_call", {
                                    "tool_name": str(_ev.get("name") or "tool"),
                                    "tool_call_id": str(_ev.get("run_id") or ""),
                                    "inputs": json.dumps(
                                        _d.get("input") or {}, ensure_ascii=False
                                    )[:2000],
                                })
                            elif _k == "on_tool_end":
                                _out, _end_state = _tool_end_fields(_d)
                                _durable.note({
                                    "type": "tool",
                                    "name": str(_ev.get("name") or "tool"),
                                    "call_id": str(_ev.get("run_id") or ""),
                                    "result": _out,
                                    "state": _end_state,
                                })
                                await _durable.commit(content_acc)
                                yield await emit_j("tool_result", {
                                    "tool_name": str(_ev.get("name") or "tool"),
                                    "tool_call_id": str(_ev.get("run_id") or ""),
                                    "result": _out,
                                    "state": _end_state,
                                })
                                if str(_ev.get("name") or "") == "task_plan":
                                    _pp = await _task_plan_frame(thread_id, _plan_since)
                                    if _pp:
                                        _durable.note({
                                            "type": "plan",
                                            "steps": list(_pp["steps"]),
                                            "waiting": bool(_pp["waiting"]),
                                        })
                                        await _durable.commit(content_acc)
                                        yield await emit_j("task_plan", {
                                            "steps": _pp["steps"],
                                            "waiting": _pp["waiting"],
                                        })
                        if _resume_task.done():
                            break
                        # Never raises the run's own end: a run that failed or
                        # was stopped has its last words in the queue still,
                        # and the next round reads them before it leaves.
                        await asyncio.wait({_resume_task}, timeout=0.25)
                        _now = time.monotonic()
                        if _now - _last_hb >= 8.0:
                            _last_hb = _now
                            yield ": keepalive\n\n"
                            yield await emit_j("turn_heartbeat", {
                                "phase": "resuming",
                                "current": "",
                                "detail": "",
                                "step": 0,
                                "elapsed_s": round(_turn_offset_s + (_now - turn_start), 1),
                            })
                finally:
                    _unreg_q(thread_id)
                # invoke_turn bounds the resume by the turn's time limit; cut,
                # it hands back the state ending with the honest reply.
                _timed_out_reply = timed_out_reply(await asyncio.shield(_resume_task))
            else:
                # Wrap astream_events with a keepalive generator so long LLM
                # processing (e.g. DeepSeek 30-40s on 150K-token contexts)
                # doesn't cause the SSE connection to time out silently.
                # Yields a ":keepalive" SSE comment every 10s when no events
                # arrive, keeping the HTTP connection alive.
                _event_queue: asyncio.Queue = asyncio.Queue(maxsize=2048)
                # Token deltas from invoke_llm_chat land here as synthetic
                # on_chat_model_stream events (custom LLM is not a BaseChatModel).
                from kazma_core.llm_stream import register_delta_queue, unregister_delta_queue

                register_delta_queue(thread_id, _event_queue, thinking=_show_thinking)
                _stream_done = False
                # T1 watchdog: last-progress clock written by the pump on every
                # queue put; read by _pump_watchdog to detect a stalled pump.
                _progress: dict[str, Any] = {"last": time.monotonic(), "reaped": False}
                # T5: capture the live loop at registration time — the pump
                # done_callback may fire from any thread, and
                # asyncio.get_event_loop() is not safe there.
                _turn_loop = asyncio.get_running_loop()

                async def _pump_events():
                    nonlocal _stream_done
                    try:
                        from kazma_core.agent.turn_budget import turn_segment_budget

                        from kazma_ui.turn_runtime import astream_events as _astream_turn

                        # The turn's wall-clock budget, the rule the chat
                        # apps apply too (kazma_core.agent.turn_budget): it
                        # bounds this segment, in the one task that reads
                        # the graph, and cancels the run when it runs out.
                        # The web had none until 2026-10-15.
                        async with turn_segment_budget(
                            graph, config, thread_id=thread_id, input_state=input_state,
                        ) as _segment:
                            # Refused for its space's or person's share of
                            # turns (Spaces S4-04): no graph runs, and the
                            # segment's honest end is the turn's answer.
                            events = (_astream_turn(graph, input_state, config)
                                      if not _segment.refused else _no_events())
                            async for ev in events:
                                # Bounded queue: drop advisory stream events when
                                # the consumer is gone/slow rather than grow the
                                # queue unbounded for up to DETACHED_TTL_S. The
                                # final state is backfilled from the checkpoint
                                # anyway (audit finding).
                                try:
                                    _event_queue.put_nowait(ev)
                                except asyncio.QueueFull:
                                    pass
                                _progress["last"] = time.monotonic()
                        if _segment.expired:
                            # Never dropped: the consumer ends the turn on it.
                            await _event_queue.put(_segment)
                    except Exception as exc:
                        await _event_queue.put(exc)
                    finally:
                        _stream_done = True
                        await _event_queue.put(None)  # sentinel

                pump_task = asyncio.create_task(_pump_events())

                # ── T1: detached-pump watchdog ────────────────────────────
                # If the client is gone AND the stream has produced no events
                # for DETACHED_TTL_S (measured from the later of the disconnect
                # stamp and the last event), the pump is stuck (the documented
                # astream_events hang) — cancel it so the done_callback
                # persists whatever the checkpointer already wrote and the
                # thread frees up for a new turn. Progress-based: a background
                # turn still emitting events is left alone (refresh-safe).
                async def _pump_watchdog() -> None:
                    while not pump_task.done():
                        await asyncio.sleep(5.0)
                        if not pump_is_stalled(thread_id, _progress["last"]):
                            continue
                        logger.warning(
                            "[SSE] Reaping stalled detached pump for thread=%s "
                            "(no events for %.0fs)",
                            thread_id[:12], DETACHED_TTL_S,
                        )
                        _progress["reaped"] = True
                        pump_task.cancel()
                        return

                _watchdog_task = asyncio.create_task(_pump_watchdog())
                _watchdog_tasks.add(_watchdog_task)
                _watchdog_task.add_done_callback(_watchdog_tasks.discard)

                # ── Detach: register the pump task so it survives client
                # disconnects. The done_callback persists the final response
                # to the session store so loadSession finds it on reload.
                # This is the strong-reference pattern from self_improvement.py.
                register_turn(thread_id, pump_task)

                def _on_pump_done(t: asyncio.Task) -> None:
                    unregister_turn(thread_id, t)
                    # Persist the final response to the session store.
                    if not session_id:
                        return

                    # T5: schedule on the captured turn loop from whichever
                    # thread fired the callback (get_event_loop() would raise
                    # RuntimeError off-loop and drop the persist silently).
                    def _schedule_persist() -> None:
                        from kazma_core.background import spawn_background

                        spawn_background(
                            _persist_detached_reply(
                                graph, config, session_id, thread_id,
                                streamed_text=content_acc,
                                interrupted=interrupted,
                                reply_turn_id=reply_turn_id,
                                cut=t.cancelled() and not _progress["reaped"],
                            ),
                            name=f"sse-persist:{thread_id[:12]}",
                        )

                    _turn_loop.call_soon_threadsafe(_schedule_persist)

                pump_task.add_done_callback(_on_pump_done)

                stream_error: str | None = None
                _stream_completed = False
                # ── Live Task Card heartbeat: phase tracking ──────────────
                # The merged indicator surface needs WHAT the turn is doing
                # and THAT it is alive during long tool/LLM calls, which
                # produce no other journaled frames. Phase is derived from
                # the events already consumed here; the 10s queue-silence
                # branch below journals a turn_heartbeat carrying it.
                # `detail` is a compact "…to WHAT": a heartbeat that says only
                # "tool: file_search" for two minutes tells you far less than
                # one that says which query is taking two minutes.
                _hb: dict[str, Any] = {
                    "phase": "llm", "current": "", "detail": "", "step": 0,
                }

                try:
                    while True:
                        if is_shutting_down():
                            # Server is stopping — close the stream now so
                            # uvicorn's graceful shutdown completes inside its
                            # timeout instead of hard-cancelling us (which logs
                            # a noisy CancelledError traceback).
                            _stopped_for_shutdown = True
                            break
                        try:
                            event = await asyncio.wait_for(_event_queue.get(), timeout=10.0)
                            if event is SHUTDOWN_WAKE:
                                continue  # the check above closes the stream
                        except TimeoutError:
                            # No event in 10s — hold the HTTP body AND journal
                            # a heartbeat so every surface (live card, journal
                            # attach, refresh replay) can prove the turn is
                            # alive and what phase it is in.
                            yield ": keepalive\n\n"
                            yield await emit_j("turn_heartbeat", {
                                "phase": _hb["phase"],
                                "current": _hb["current"],
                                "detail": _hb["detail"],
                                "step": _hb["step"],
                                "elapsed_s": round(
                                    _turn_offset_s + (time.monotonic() - turn_start), 1
                                ),
                            })
                            continue
                        if event is None:
                            _stream_completed = True
                            _run_cut = bool(pump_task.cancelling()) and not (
                                _timed_out_reply or _progress["reaped"])
                            break  # stream finished
                        if isinstance(event, TurnSegment):
                            # The budget cut the run; its reply ends the turn.
                            _timed_out_reply = event.text
                            continue
                        if isinstance(event, Exception):
                            # Sanitize before it reaches the client — raw
                            # exceptions can leak stack traces / API bodies.
                            stream_error = sanitize_error(event)
                            logger.warning("[SSE] astream_events error: %s", event)
                            break

                        # ── Process the event inline (can't yield from in async) ──
                        kind = event.get("event", "")
                        data = event.get("data", {})
                        name = event.get("name", "")
                        # LangGraph stamps langgraph_step on node events —
                        # the Live Task Card's "step N" counter.
                        _md = event.get("metadata")
                        if isinstance(_md, dict) and _md.get("langgraph_step") is not None:
                            try:
                                _hb["step"] = int(_md["langgraph_step"])
                            except (TypeError, ValueError):
                                pass

                        # ── on_chat_model_stream: LLM token delta ──────────────
                        if kind == "on_chat_model_stream":
                            chunk = data.get("chunk")
                            if chunk is not None:
                                token_text = ""
                                if hasattr(chunk, "content"):
                                    token_text = chunk.content or ""
                                elif isinstance(chunk, dict):
                                    token_text = chunk.get("content", "")

                                if token_text:
                                    if _first_token_of_model_call:
                                        _first_token_of_model_call = False
                                        if _paragraph_break(content_acc):
                                            # Multi-iteration turns stream one
                                            # narration per LLM invocation; the
                                            # model frequently drops the
                                            # trailing newline before a tool
                                            # call, gluing "…(both TLDs):"
                                            # straight into "Batch 1/4: …" in
                                            # the live bubble (2026-08-27).
                                            # Emit a paragraph break BETWEEN
                                            # invocations only — mid-word
                                            # chunks belong to ONE invocation
                                            # and never hit this branch.
                                            sep = _paragraph_break(content_acc)
                                            content_acc += sep
                                            yield await emit_j("token", {"content": sep})
                                    content_acc += token_text
                                    # Checkpointed, not persist-then-publish:
                                    # a commit per token would be a
                                    # transaction per token. Tokens published
                                    # since the last checkpoint are NOT
                                    # durable, and the plan forbids claiming
                                    # otherwise where persistence is periodic.
                                    if _durable.text_is_due(
                                        content_acc, time.monotonic()
                                    ):
                                        await _durable.commit(content_acc)
                                    yield await emit_j("token", {"content": token_text})

                        # ── thinking that had no opening tag: what it streamed
                        # is not the turn's words (llm_stream.emit_retraction) ──
                        elif kind == "on_chat_model_retract":
                            content_acc = content_acc.removesuffix(str(data.get("text") or ""))
                            await _durable.commit(content_acc)

                        # ── the model's thinking text: its own frame, never
                        # the answer (agent/show_thinking.py) ──
                        elif kind == "on_chat_model_thinking" and _show_thinking:
                            _piece = _thinking.add(str((data or {}).get("text") or ""))
                            if _piece:
                                if _durable.note_thinking(
                                    _thinking.segment, _thinking.text, time.monotonic()
                                ):
                                    await _durable.commit(content_acc)
                                yield await emit_j("thinking", {
                                    "content": _piece, "segment": _thinking.segment,
                                })

                        # ── on_chat_model_start: a new LLM invocation ────────
                        elif kind == "on_chat_model_start":
                            _first_token_of_model_call = True
                            _thinking.new_call()
                            _hb["phase"] = "llm"
                            _hb["current"] = ""
                            _hb["detail"] = ""

                        # ── on_chat_model_end: LLM finished — extract usage ────
                        elif kind == "on_chat_model_end":
                            _hb["phase"] = "supervisor"
                            _hb["current"] = ""
                            _hb["detail"] = ""
                            output = data.get("output", {})
                            if hasattr(output, "usage_metadata"):
                                usage = output.usage_metadata or {}
                                total_tokens = usage.get("total_tokens", total_tokens)
                            elif isinstance(output, dict):
                                usage = output.get("usage", {})
                                total_tokens = usage.get("total_tokens", total_tokens)
                                meta = output.get("response_metadata", {})
                                if "cost" in meta:
                                    total_cost += meta["cost"]

                        # ── on_tool_start: tool execution beginning ────────────
                        elif kind == "on_tool_start":
                            _thinking.new_call()
                            _hb["phase"] = "tool"
                            _hb["current"] = str(name)
                            inputs = data.get("input", {})
                            if isinstance(inputs, dict) and "input" in inputs:
                                inputs = inputs["input"]
                            _hb["detail"] = hb_arg_summary(inputs)
                            # Persist BEFORE publishing. A tool row the
                            # client was told about must be recoverable;
                            # tool events are a handful per turn, so the
                            # cost is one transaction each (plan §8).
                            _durable.note({
                                "type": "tool",
                                "name": str(name),
                                "call_id": str(event.get("run_id") or ""),
                                "summary": hb_arg_summary(inputs) or "",
                                "result": hb_arg_summary(inputs) or "",
                                "state": "running",
                            })
                            await _durable.commit(content_acc)
                            yield await emit_j(
                                "tool_call",
                                {
                                    "tool_name": name,
                                    # LangGraph's run id for THIS call. It is
                                    # the same on the matching on_tool_end, so
                                    # it is the stable identity the projector
                                    # keys the activity row by. Without it the
                                    # key was name + state + result[:80]: the
                                    # row changed identity when the call
                                    # finished, and two concurrent calls to
                                    # one tool shared a row
                                    # (UNIFIED_TURN_BLOCK.md §6).
                                    "tool_call_id": str(event.get("run_id") or ""),
                                    "inputs": json.dumps(inputs, ensure_ascii=False)[:2000]
                                    if isinstance(inputs, dict)
                                    else str(inputs)[:2000],
                                },
                            )

                        # ── on_tool_end: tool execution finished ───────────────
                        elif kind == "on_tool_end":
                            _hb["phase"] = "supervisor"
                            _hb["current"] = ""
                            _hb["detail"] = ""
                            output, _tool_state = _tool_end_fields(data)
                            _durable.note({
                                "type": "tool",
                                "name": str(name),
                                "call_id": str(event.get("run_id") or ""),
                                "result": output,
                                "state": _tool_state,
                            })
                            await _durable.commit(content_acc)
                            yield await emit_j(
                                "tool_result",
                                {
                                    "tool_name": name,
                                    # Same run id as the on_tool_start above —
                                    # this is what makes start and end ONE row.
                                    "tool_call_id": str(event.get("run_id") or ""),
                                    "result": output,
                                    "state": _tool_state,
                                },
                            )
                            if str(name or "") == "task_plan":
                                _pp = await _task_plan_frame(thread_id, _plan_since)
                                if _pp:
                                    _durable.note({
                                        "type": "plan",
                                        "steps": list(_pp["steps"]),
                                        "waiting": bool(_pp["waiting"]),
                                    })
                                    await _durable.commit(content_acc)
                                    yield await emit_j("task_plan", {
                                        "steps": _pp["steps"],
                                        "waiting": _pp["waiting"],
                                    })

                        # ── supervisor node end: memory explain panel ──────────
                        elif kind == "on_chain_end" and (
                            name in ("supervisor", "Supervisor", "_supervisor")
                            or "supervisor" in str(name).lower()
                        ):
                            output = data.get("output", {})
                            if isinstance(output, dict) and output.get("memory_explain"):
                                # Persist, then publish: the turn keeps what
                                # memory it was shown, and a reload redraws it.
                                await _note_memory(_durable, output["memory_explain"], content_acc)
                                yield await emit_j(
                                    "memory_explain", output["memory_explain"]
                                )

                        # ── on_chain_end at graph terminal: graph finished ─────
                        elif kind == "on_chain_end" and name in ("__end__", "LangGraph"):
                            # Emit synthesizing status so the client keeps the
                            # thinking indicator alive until the backfilled text
                            # arrives — prevents the "Done 0s" silence gap.
                            yield await emit_j("status_update", {
                                "status": "synthesizing",
                                "active_node": "Respond",
                            })
                            # Extract final state if available
                            output = data.get("output", {})
                            if isinstance(output, dict):
                                # Pull cost/tokens from the final state
                                final_cost = output.get("last_cost_usd", total_cost)
                                final_tokens = output.get("last_tokens", total_tokens)
                                if final_cost:
                                    total_cost = final_cost
                                if final_tokens:
                                    total_tokens = final_tokens

                                # Time Travel: capture snapshot id/iteration
                                _sid = output.get("snapshot_id")
                                if _sid:
                                    _snapshot_info = {
                                        "snapshot_id": _sid,
                                        "iteration": output.get("snapshot_iteration", 0),
                                        "model": output.get("last_model", ""),
                                    }
                                # Context-integrity S3-1: tell the user the
                                # context was compacted instead of letting
                                # them wonder why the agent forgot.
                                _cc = output.get("context_compacted")
                                if isinstance(_cc, dict) and _cc.get("detail"):
                                    yield await emit_j("context_compacted", _cc)
                                # Late explain if only present on terminal state
                                if output.get("memory_explain"):
                                    await _note_memory(_durable, output["memory_explain"], content_acc)
                                    yield await emit_j(
                                        "memory_explain", output["memory_explain"]
                                    )

                                # CRITICAL: LLMProvider uses custom httpx (not
                                # BaseChatModel), so on_chat_model_stream never fires.
                                # Surface final assistant text from graph state.
                                # This turn's text only: until it has said
                                # something, the chat's last answer is the
                                # turn before's (live 2026-12-16).
                                if not content_acc:
                                    msg_content = _this_turn_assistant_text(
                                        output.get("messages") or []
                                    )
                                    if msg_content:
                                        content_acc = msg_content
                                        yield await emit_j(
                                            "token",
                                            {"content": msg_content},
                                        )
                                        await asyncio.sleep(0.1)
                finally:
                    unregister_delta_queue(thread_id)
                    # DETACHED: do NOT cancel pump_task. The graph keeps running
                    # in the background after the client disconnects. The
                    # done_callback (_on_pump_done) persists the result when
                    # the turn completes. The SSE generator just stops reading
                    # from the queue — the pump fills it and events are dropped
                    # harmlessly if nobody is consuming.
                    if not _stream_completed:
                        # The client went away (Starlette closes/cancels this
                        # generator) — stamp the disconnect time so the WS
                        # duplicate-turn guard can reap the pump task once the
                        # turn has been abandoned past DETACHED_TTL_S.
                        mark_turn_orphaned(thread_id)
                    pass

            if _stopped_for_shutdown:
                # The turn did not end: Kazma is restarting under it (FA-262).
                # The post-stream reading below took the checkpoint's next
                # step for a pause ("paused mid-turn (no approval card could
                # be built)") or sent the partial text as the finished answer.
                # Say what is true, mark the frame, and leave the turn to its
                # own ending: no reply is saved from here, nothing is judged.
                logger.info("[SSE] thread=%s stream closed for shutdown (%d chars streamed); the turn "
                            "ends on its own", thread_id[:12], len(content_acc or ""))
                await _durable.commit(content_acc, force=True)  # what was said so far; the turn stays open
                yield await emit_j("done", _shutdown_done_payload())
                return

            # Stream crashed mid-turn (or failed immediately) — surface a
            # sanitized error frame BEFORE any fallback text so the client
            # shows the failure instead of a silent blank turn. The raw
            # exception never reaches the client.
            if stream_error:
                yield await emit_j("error", {"content": stream_error})

            # ── Post-stream: HITL + backfill assistant text ────────────
            # Tokens now stream via synthetic on_chat_model_stream (llm_stream).
            # Backfill still runs when no deltas arrived (HITL resume ainvoke,
            # kill-switch, or a provider that fell back to blocking chat).
            # On HITL interrupt, astream_events ends WITHOUT terminal
            # on_chain_end — so we still (1) detect interrupt, (2) pull any
            # assistant prose from checkpoint state, (3) never leave the UI
            # with only "Thinking…".
            thread_id = (config.get("configurable") or {}).get("thread_id", "")
            interrupted = False
            _hitl_payload_saved: dict[str, Any] | None = None
            waiting_plan: dict[str, Any] | None = None
            snapshot = None
            if _timed_out_reply:
                # Cut by the turn's time limit (kazma_core.agent.turn_budget):
                # the run is cancelled, nothing is paused, and the honest reply
                # is the answer -- the checkpoint already ends with it, so the
                # closer agrees. Streamed narration stays, as reasoning.
                if content_acc.strip() and content_acc.strip() != _timed_out_reply:
                    _narration_acc = content_acc
                if not content_acc:
                    yield await emit_j("token", {"content": _timed_out_reply})
                content_acc = _timed_out_reply
            else:
                try:
                    snapshot = await graph.aget_state(config)
                except Exception as exc:
                    logger.warning("[SSE] aget_state failed after stream: %s", exc)

            if snapshot is not None:
                # Checkpoint last-hop vs streamed concat: the token stream
                # glues hop-0 ```plan onto the final answer (````Saved.``).
                # done.content is SoT — pick the best user-facing payload.
                # Terminal authority (2026-09-09 duplication incident): when
                # the graph is NOT paused, the checkpoint synthesis IS the
                # final answer and wins even when the streamed narration is
                # longer; a paused turn keeps the narration (this turn's row
                # while the checkpoint holds the previous answer).
                _snap_next = getattr(snapshot, "next", None) or ()
                try:
                    vals = getattr(snapshot, "values", None) or {}
                    _lm = vals.get("last_model") if isinstance(vals, dict) else None
                    if isinstance(_lm, str) and _lm.strip():
                        _answered_by = _lm.strip()
                    msgs = vals.get("messages") if isinstance(vals, dict) else None
                    ckpt_text = _this_turn_assistant_text(msgs or [])
                    if ckpt_text and not _snap_next:
                        chosen = _user_facing_reply(ckpt_text)
                    else:
                        chosen = _user_facing_reply(ckpt_text, content_acc)
                    if chosen and chosen != content_acc:
                        # Superseded narration → reasoning part on the final
                        # persist (audit trail, CoT accordion — not lost).
                        _narration_acc = content_acc
                        # Do NOT re-yield as tokens when we already streamed —
                        # the client applies done.content as a replace paint.
                        if not content_acc:
                            yield await emit_j("token", {"content": chosen})
                            await asyncio.sleep(0.1)
                        content_acc = chosen
                    elif not content_acc and ckpt_text:
                        content_acc = ckpt_text
                        yield await emit_j("token", {"content": ckpt_text})
                        await asyncio.sleep(0.1)
                except Exception:
                    logger.debug("[SSE] post-stream text backfill failed", exc_info=True)

                # HITL interrupt detection (strict type OR tool/args fallback)
                try:
                    next_nodes = getattr(snapshot, "next", None) or ()
                    if next_nodes:
                        for task in getattr(snapshot, "tasks", []) or []:
                            for intr in getattr(task, "interrupts", []) or []:
                                payload = _extract_hitl_payload(intr)
                                if not payload:
                                    continue
                                interrupted = True
                                _hitl_payload_saved = {
                                    "thread_id": thread_id,
                                    "kind": payload.get("kind", "security"),
                                    "tool": payload.get("tool", ""),
                                    "args": payload.get("args", {}),
                                    "tools": payload.get("tools") or [],
                                    "items": payload.get("items") or [],
                                    "message": payload.get("message", ""),
                                    "yolo_allowed": payload.get(
                                        "yolo_allowed", True
                                    ),
                                    # One-time approval only (X writes): the
                                    # card offers no "Allow tool".
                                    "always_ask": bool(
                                        payload.get("always_ask", False)
                                    ),
                                }
                                # Whose card it is and who answers it
                                # (Spaces S2-05), when the graph named them.
                                from kazma_ui.hitl_answerers import card_who

                                _hitl_payload_saved.update(card_who(payload))
                                # Its notes, their language and the jail
                                # note: a forget card drew no form here, and
                                # its approval could only be refused.
                                from kazma_core.safety.card_notes import card_fields

                                _hitl_payload_saved.update(card_fields(payload))
                                try:
                                    from kazma_core.safety.hitl import (
                                        approval_deadline_from,
                                    )

                                    # The HITL settings read (AUD-111).
                                    _deadline = await asyncio.to_thread(
                                        approval_deadline_from
                                    )
                                    if _deadline:
                                        _hitl_payload_saved[
                                            "approval_deadline"
                                        ] = _deadline
                                except Exception:
                                    logger.debug(
                                        "[SSE] approval deadline stamp skipped",
                                        exc_info=True,
                                    )
                                try:
                                    from kazma_ui.turn_document import (
                                        assign_interrupt_id,
                                    )

                                    assign_interrupt_id(
                                        _hitl_payload_saved,
                                        thread_id=thread_id,
                                        interrupt=intr,
                                    )
                                except Exception:
                                    logger.debug(
                                        "[SSE] interrupt_id stamp skipped",
                                        exc_info=True,
                                    )
                                # Gate registry dual-write (P1): the pause is
                                # observed and the real id is in hand — the
                                # primary register site. Best-effort.
                                try:
                                    from kazma_ui.hitl_gate_bridge import (
                                        gate_pending_from_payload,
                                    )

                                    await gate_pending_from_payload(
                                        _hitl_payload_saved,
                                        session_id=session_id or "",
                                        turn_id=reply_turn_id or "",
                                    )
                                except Exception:
                                    logger.debug(
                                        "[SSE] gate register skipped",
                                        exc_info=True,
                                    )
                                waiting_plan = await _task_plan_frame(thread_id, _plan_since)
                                if waiting_plan:
                                    waiting_plan = {"steps": list(waiting_plan["steps"]), "waiting": True}
                                    _durable.note({"type": "plan", **waiting_plan})
                                logger.info(
                                    "[SSE] HITL interrupt: thread=%s tool=%s — awaiting approval",
                                    thread_id,
                                    payload.get("tool"),
                                )
                                break
                            if interrupted:
                                break
                        if not interrupted:
                            try:
                                from kazma_core.agent.steer import (
                                    is_hard_steer_interrupt,
                                )

                                if is_hard_steer_interrupt(snapshot):
                                    interrupted = True
                                    mark_thread_paused(thread_id)
                                    logger.info(
                                        "[SSE] hard-steer pause thread=%s — "
                                        "no terminal done",
                                        thread_id,
                                    )
                            except Exception:
                                logger.debug(
                                    "[SSE] hard-steer probe skipped",
                                    exc_info=True,
                                )
                        # Paused mid-graph but no parseable HITL payload
                        if not interrupted and not content_acc and not _run_cut:
                            logger.warning(
                                "[SSE] Graph paused (next=%s) without HITL payload "
                                "thread=%s — emitting recovery notice",
                                list(next_nodes),
                                thread_id,
                            )
                            notice = (
                                "⚠️ The agent paused mid-turn (no approval card could be "
                                "built). Try again, or open **Dashboard → Pending Approvals**. "
                                f"Thread: `{thread_id}`"
                            )
                            content_acc = notice
                            yield await emit_j("token", {"content": notice})
                except Exception as exc:
                    logger.warning("[SSE] interrupt scan failed: %s", exc, exc_info=True)

            # Never leave the chat blank after "Thinking…"
            # (skipped when the stream itself crashed — the error frame above
            # already told the client the turn failed; don't stack a second
            # generic notice on top of it)
            if not content_acc and not interrupted and not stream_error and not _run_cut:
                notice = (
                    "⚠️ No assistant text was returned for this turn "
                    "(model may have failed silently or only planned tools). "
                    "Please try again or check server logs."
                )
                content_acc = notice
                yield await emit_j("token", {"content": notice})
                logger.warning(
                    "[SSE] Empty turn with no HITL — thread=%s tokens=%s",
                    thread_id,
                    total_tokens,
                )
                try:
                    from kazma_core.observability.ops_alerts import alert

                    alert(
                        "turn.empty",
                        "A turn finished without producing any reply.",
                        f"thread={thread_id[:12]} tokens={total_tokens}. The "
                        f"user saw a recovery notice instead of an answer.",
                        severity="warn",
                    )
                except Exception:
                    pass

            # ── Turn complete ──────────────────────────────────────────
            # Whole milliseconds, once: the frame and the stored row carry the
            # same number (a reload read 343ms where the live line said 344).
            duration_ms = round((_turn_offset_s + (time.monotonic() - turn_start)) * 1000)
            # The turn's usage, every segment and every LLM call (the
            # respond synthesis too), from the per-call ledger. This
            # segment's share goes to the session totals, so a turn that
            # paused is not counted once per segment.
            _segment_tokens, _segment_cost = int(total_tokens or 0), float(total_cost or 0.0)
            _usage_turn = current_turn_id()
            # False when a call of the turn had no known price: its dollars
            # are not in the total, and the reply says so instead of a cost
            # that reads as everything (kazma_core.model_prices).
            _cost_known = True
            if _usage_turn:
                # Zero calls = no ledger rows (ledger off): keep the old values.
                _t_tok, _t_cost, _t_calls, _t_unpriced = await asyncio.to_thread(
                    turn_totals, _usage_turn
                )
                if _t_calls:
                    total_tokens, total_cost = _t_tok, _t_cost
                    _cost_known = _t_unpriced == 0
                    _s_tok, _s_cost, _s_calls, _s_unpriced = await asyncio.to_thread(
                        turn_totals, _usage_turn, since=_segment_started_iso
                    )
                    _segment_tokens, _segment_cost = _s_tok, _s_cost
            # Tokens per second, the turn's: its calls' output tokens over
            # their generation time (kazma_ui.turn_usage.turn_rate). None when
            # no call reported output tokens: the footer shows no rate.
            _rate = await asyncio.to_thread(turn_rate, _usage_turn) if _usage_turn else None
            logger.info(
                "SSE turn complete: tokens=%d cost=$%.4f duration=%.0fms content_len=%d interrupted=%s",
                total_tokens,
                total_cost,
                duration_ms,
                len(content_acc),
                interrupted,
            )
            # Self-improvement learns from the finished turn in close_turn,
            # which reads the terminal state and the forget ledger (FA-212).

            # The model that answered, not the active one (FA-210: a turn a
            # failover or a pinned model answered showed the active model live,
            # and another on reload). The active profile only when the
            # checkpoint names none (a turn with no model call).
            _done_model = _answered_by
            if not _done_model:
                try:
                    from kazma_core.model_registry import get_model_registry

                    # The registry reads settings: off the loop (AUD-111).
                    _profile = await asyncio.to_thread(
                        lambda: get_model_registry().get_active_profile()
                    )
                    _done_model = str(_profile.get("model") or "")
                except Exception:
                    logger.debug("[SSE] active model unknown for the done frame", exc_info=True)
            # Enriched done + turn_complete (content+model) for reliable delivery
            # Cumulative session totals mirror the WS turn_complete keys so both
            # transports render identical badge values (AC#3) and a page refresh
            # restores correct totals instead of the last turn's numbers.
            sess_tokens, sess_cost = int(total_tokens or 0), round(float(total_cost or 0.0), 6)
            if session_id:
                try:
                    from kazma_ui.session_manager import get_session_manager as _gsm

                    sess_tokens, sess_cost = _gsm().add_usage(
                        session_id, int(_segment_tokens or 0), float(_segment_cost or 0.0)
                    )
                except Exception:
                    logger.debug("[SSE] add_usage skipped for %s", session_id, exc_info=True)
            _done_payload = {
                "tokens": total_tokens,
                "cost": round(total_cost, 6),
                "cost_known": _cost_known,
                "duration_ms": duration_ms,
                "tokens_per_second": _rate,
                "interrupted": interrupted,
                "empty": (not content_acc and not interrupted and not _run_cut),
                "content": content_acc or "",
                "model": _done_model,
                "turn_id": current_turn_id(),
                "session_tokens": sess_tokens,
                "session_cost": round(float(sess_cost or 0.0), 6),
            }
            # Anything still queued from the last activity boundary goes
            # first. The terminal write below builds parts from text and
            # the HITL payload only, so a tool row that never made it to a
            # checkpoint would be dropped on the last step of the turn it
            # survived all of.
            await _durable.commit(content_acc, force=True)
            if interrupted:
                # The checkpoint holds the stretches. Merge the gate into
                # them; a stretch-0 copy of the whole accumulator duplicates
                # the later narration on reload.
                pause_parts = _durable.parts_for_pause(
                    content_acc, _hitl_payload_saved, streamed=_narration_acc,
                )
            else:
                pause_parts = _hitl_persist_parts(
                    content_acc,
                    interrupted,
                    _hitl_payload_saved,
                    streamed=_narration_acc,
                )
            # ── Durable write, BEFORE the client is told the turn is over ──
            # Ordering matters: a user who refreshes the instant the answer
            # paints must find it in the store. Emitting `done` first left a
            # window where the browser reloaded into a transcript that did
            # not yet contain the reply it had just rendered. Awaited in a
            # thread: the order holds, and the loop serving every other
            # stream does not wait on the store's lock or Postgres.
            # A run cut before its first word has nothing to save: whoever cut
            # it says on the row what became of the turn.
            if _run_cut and not content_acc.strip():
                from kazma_ui.reply_sink import close_reply_turn

                await asyncio.to_thread(close_reply_turn, thread_id, session_id, reply_turn_id)
            else:
                await asyncio.to_thread(
                    _turn_runtime.persist_reply,
                    session_id,
                    reply_turn_id,
                    content_acc,
                    interrupted=interrupted,
                    thread_id=thread_id,
                    model=_done_model,
                    tokens=total_tokens,
                    cost=total_cost,
                    cost_known=_cost_known,
                    duration_ms=duration_ms,
                    tokens_per_second=_rate,
                    parts=pause_parts,
                )
            if interrupted:
                # Pause is not a finished turn. Journal the card; do not
                # emit terminal done. Attached clients wait; approve JSON
                # resumes into the same journal.
                mark_thread_paused(thread_id)
                # A reader can disconnect or approve at the first frame. Finish
                # the pause write before either can race the pending row.
                if _hitl_payload_saved:
                    yield await emit_j("approval_required", _hitl_payload_saved)
                    if waiting_plan:
                        yield await emit_j("task_plan", waiting_plan)
                if wait_for_resume:
                    head = 0
                    try:
                        head = int(get_turn_broker().resume(thread_id, 0)[2] or 0)
                    except Exception:
                        head = 0
                    # From head - 1: the approval this stream just journaled,
                    # which its own client has not seen -- live.
                    async for frame in _sse_attach_stream(
                        thread_id, session_id or "", max(0, head - 1),
                        replay_is_history=False, own_turn=reply_turn_id,
                    ):
                        yield frame
                return
            mark_thread_unpaused(thread_id)
            # Gate registry dual-write (P1): terminal turn — settle any
            # claimed/resuming gates on this thread. Pending rows are left
            # alone (a second live question must keep the turn open).
            try:
                from kazma_ui.hitl_gate_bridge import settle_thread_gates

                await settle_thread_gates(thread_id)
            except Exception:
                logger.debug("[SSE] gate settle skipped", exc_info=True)
            _pp = await _task_plan_frame(thread_id, _plan_since)
            if _pp:
                _durable.note({
                    "type": "plan",
                    "steps": list(_pp["steps"]),
                    "waiting": bool(_pp["waiting"]),
                })
                await _durable.commit(content_acc)
                yield await emit_j("task_plan", {
                    "steps": _pp["steps"],
                    "waiting": _pp["waiting"],
                })
            yield await emit_j("done", _done_payload)
            yield await emit_j("turn_complete", _done_payload)
            logger.info(
                "SSE turn_complete: model=%s tokens=%d content_len=%d interrupted=%s",
                _done_model or "?",
                total_tokens,
                len(content_acc or ""),
                interrupted,
            )

            # Time Travel: notify the UI a snapshot was captured (live
            # timeline growth). No-op if the replay panel isn't open.
            if _snapshot_info:
                yield await emit_j("snapshot", _snapshot_info)

        except asyncio.CancelledError:
            # A resumed run that was stopped leaves here. What it said since
            # the last checkpoint is saved first: nothing else has it.
            logger.info("SSE stream cancelled (thread=%s)", thread_id)
            await _durable.commit(content_acc, force=True)
            raise

        except ThreadEnded:
            # Deleted, or moved, as this turn was about to run (an approval
            # answered late, a resume): nothing ran, and nothing is kept.
            from kazma_ui.sse_chat import chat_gone_text

            logger.info("[SSE] the chat of thread %s was deleted; its turn did not run", thread_id)
            yield _sse_frame("error", {"content": chat_gone_text(), "code": "chat_deleted"})

        except Exception as exc:
            logger.error("SSE stream error: %s", exc, exc_info=True)
            # Layer 2 of the "agent stopped talking" defense: if the stream
            # errored WITHOUT producing any assistant text (the classic
            # "_No response received_" symptom), emit a recoverable notice
            # BEFORE the raw error. The bare error frame used to leave the
            # chat showing only a blank "K" bubble — the user thought the
            # agent died. Now they get an explanation + the error inline.
            if not content_acc and not interrupted:
                recovery = (
                    "⚠️ The agent hit an error before producing a reply. "
                    "This is usually transient — please try again, or rephrase.\n\n"
                    f"Detail: {sanitize_error(exc)}\n"
                    f"Thread: `{thread_id}`"
                )
                content_acc = recovery
                yield await emit_j("token", {"content": recovery})
                logger.warning(
                    "[SSE] Empty turn recovered on exception — thread=%s tokens=%s",
                    thread_id, total_tokens,
                )
            # A crashed turn still owes the user a durable record of whatever
            # it managed to say; without this the transcript reloads blank.
            # What is still queued (the thinking text since its last
            # checkpoint, a tool row) goes first, as on the normal end.
            await _durable.commit(content_acc, force=True)
            await asyncio.to_thread(
                _turn_runtime.persist_reply,
                session_id,
                reply_turn_id,
                content_acc,
                interrupted=interrupted,
                thread_id=thread_id,
                allow_shrink=False,
                # The stretches are in their places already. The whole run as
                # one text does not start with the turn's earlier ones, and
                # was kept beside them.
                parts=[] if _durable.holds_text else None,
            )
            yield await emit_j("error", {"content": sanitize_error(exc)})
    finally:
        if token is not None:
            reset_current_thread_id(token)
        reset_turn_id(_turn_token)

def _frame_from_journaled(frame: dict[str, Any], *, replay: bool) -> str:
    """Render a journal entry as an id:-lined SSE frame.

    Replay provenance (2026-09-03): re-delivered frames carry
    ``replay: true`` — history, not a live ask. The client refuses to
    paint PENDING approval state from them (a settled approval's retained
    ``approval_required`` frame flashed a ghost card on every refresh);
    the gate registry stays the only authority for live questions.

    ``replay`` is required and has no default: every caller says which
    one it is sending. The stamp used to be unconditional here, so the LIVE
    tail of the attach stream -- which since Turn Delivery V2 is also how a
    freshly sent turn reaches its own tab -- labelled a brand-new approval
    as history. The client refused it, and the card waited for the
    reconciler's pending-approvals poll: up to a reconcile tick with no
    card and a header reading "Resuming" (2026-09-26). The WebSocket
    resume already stamped only its replay loop.
    """
    data = dict(frame.get("data") or {})
    seq = frame.get("seq")
    data["seq"] = seq
    if replay:
        data["replay"] = True
    else:
        data.pop("replay", None)
    return _sse_frame(str(frame.get("type") or "message"), data, id=seq)

async def _journal_fast_path(thread_id: str, event: str, data: dict[str, Any]) -> str:
    """Journal a slash-command confirmation and return its SSE frame.

    Closes the multi-tab parity gap: /research, /long, /yolo, /reset,
    /compact confirmations were direct-to-response only, so a second bound
    tab never saw them live. Replay of these frames is filtered at attach
    time (_REPLAY_SKIP_TYPES / capacity flag) — they are transcript-
    persisted already; re-painting them into a reconnecting open turn was
    the 2026-08-16 duplicated-MISSION-ON incident class.
    """
    if thread_id:
        try:
            stamped = await get_turn_broker().emit(
                thread_id, {"type": event, "data": data}
            )
            # This request's own answer, sent now: live.
            return _frame_from_journaled(stamped, replay=False)
        except Exception:
            logger.debug("[SSE] fast-path journal failed event=%s", event, exc_info=True)
    return _sse_frame(event, data)

def _frame_turn(frame: dict[str, Any]) -> str:
    """The turn a journaled frame names (``data.turn_id``), or ''."""
    data = frame.get("data") if isinstance(frame, dict) else None
    return str((data or {}).get("turn_id") or "") if isinstance(data, dict) else ""


def _ends_another_turn(frame: dict[str, Any], own_turn: str) -> bool:
    """Whether *frame* is the end of a turn that is not *own_turn*. False for
    a stream that follows the chat, and for an end that names no turn."""
    named = _frame_turn(frame)
    return bool(own_turn and named and named != own_turn) and _attach_frame_is_terminal(frame)


#: How long an attached tab waits, once Kazma begins to stop, for the turn's
#: own ``done`` to come through the journal: the producer sends it at its next
#: event or wake (milliseconds), well inside uvicorn's graceful window (3 s
#: at least, ``shutdown.uvicorn_graceful_s``).
_SHUTDOWN_DRAIN_S = 1.5


async def _end_attach_for_shutdown(
    queue: Any, thread_id: str, last_yielded: int, turn_id: str = "",
) -> AsyncGenerator[str, None]:
    """The end of an attached stream when Kazma begins to stop.

    A running turn's frames already journaled are passed on, and the turn's
    own ``done(stopped_for_shutdown)`` with them when it arrives in time; if
    it does not, the same frame is sent from here. A paused turn (an
    approval waiting) or no live turn ends quietly, as before: the page
    re-attaches when Kazma is back, and the approval comes back with it.
    """
    if not is_turn_running(thread_id) or is_thread_paused(thread_id):
        return
    deadline = time.monotonic() + _SHUTDOWN_DRAIN_S
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        try:
            frame = await asyncio.wait_for(queue.get(), timeout=left)
        except TimeoutError:
            break
        if frame is SHUTDOWN_WAKE:
            continue
        seq = int(frame.get("seq") or 0)
        if seq <= last_yielded:
            continue
        last_yielded = seq
        turn_id = _frame_turn(frame) or turn_id
        yield _frame_from_journaled(frame, replay=False)
        if _attach_frame_is_terminal(frame):
            return
    yield _sse_frame("done", _shutdown_done_payload(turn_id))


async def _sse_attach_stream(
    thread_id: str,
    session_id: str,
    after_seq: int,
    *,
    replay_is_history: bool,
    own_turn: str = "",
) -> AsyncGenerator[str, None]:
    """Reattach a reconnecting SSE client to a live (or finished) turn.

    ``own_turn`` is the turn this stream was opened to read, when it was
    opened for one. The journal is the chat's, and a turn that a newer message
    replaced is still saving itself when the new one starts: its ``done``
    ended the new message's stream, and closed the new reply while it ran
    (2026-12-16). Another turn's end is not passed on and ends nothing here.

    ``replay_is_history`` says what the frames after ``after_seq`` that are
    already in the journal are to THIS client. For a reconnect they are
    history (True): a pending approval among them is the gate registry's to
    confirm, not the frame's. For the tab that just started the turn, or a
    stream serving the approval it just emitted, they are its own turn's
    first frames and are live (False). Frames that arrive after the attach
    are always live. Required, so a new caller has to decide.

    The swarm-bus ordering discipline: subscribe FIRST so nothing emitted
    between replay and live streaming can be lost, then replay the journal
    strictly after the client's cursor, then drain the queue. Frames that
    land in the queue during the replay window are deduplicated by seq.

    ``gap=True`` means the cursor predates journal retention — we signal
    ``resync`` and close rather than serve a silent partial history; the
    client rebuilds from SessionStore (durable truth) instead.
    """
    broker = get_turn_broker()
    queue = broker.subscribe(thread_id)
    last_yielded = int(after_seq or 0)
    turn_id = ""  # the turn the frames passed on name (theme 2)
    # Whose stream this is: it ends when that person leaves the space (the
    # S2-12 review, finding 7; the request's scope, bound by the tenant
    # middleware for the life of the response).
    from kazma_core.spaces import departures
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    from kazma_ui.live_connections import is_gone, stream_watched

    whose = current_scope() if spaces_enforced() else None
    asker, space = (whose.asker, whose.space_id) if whose is not None else (None, None)
    from contextlib import ExitStack

    attached_at = time.monotonic()
    watches = ExitStack()
    try:
        watches.callback(broker.unsubscribe, thread_id, queue)
        ended = watches.enter_context(stream_watched(asker, space, queue, SHUTDOWN_WAKE, chat=thread_id))
        if ended and ended.is_set():
            return
        frames, gap, head = broker.resume(thread_id, after_seq)
        running = is_turn_running(thread_id)
        yield _sse_frame(
            "resumed",
            {
                "from": last_yielded,
                "to": head,
                "count": len(frames),
                "gap": bool(gap),
                "running": bool(running),
                "session_id": session_id,
                "thread_id": thread_id,
            },
        )
        if ended and ended.is_set():
            return
        if gap:
            # Said in the log: a page re-attaching with a cursor the journal
            # does not hold (a server restart or an idle thread starts a
            # fresh sequence) is how "the turn looks dead after I came back" began
            # (2026-10-16), and nothing on the server showed it.
            logger.info(
                "[delivery] attach cursor not in the journal: thread=%s after=%s "
                "head=%s -- client told to resync from the head",
                str(thread_id)[:12], int(after_seq or 0), head,
            )
            yield _sse_frame("status_update", {"status": "resync", "seq": head})
            return
        for frame in frames:
            if ended and ended.is_set():
                return
            if is_replayable(frame) and not _ends_another_turn(frame, own_turn):
                # Already journaled when this client attached: history for a
                # reconnect, this turn's own opening frames for a sender.
                yield _frame_from_journaled(frame, replay=replay_is_history)
                last_yielded = max(last_yielded, int(frame.get("seq") or 0))
                turn_id = _frame_turn(frame) or turn_id
        if not running and not is_thread_paused(thread_id):
            # Nothing live to attach to — replay covered everything missed.
            # A HITL pause is not "nothing": the graph is parked and approve
            # will journal into this same tail.
            return

        idle_ticks = 0
        while True:
            if ((ended and ended.is_set()) or departures.departed(asker, space) or departures.signed_out_since(asker, attached_at)
                    or is_gone(thread_id)):
                # Their person left the space, their sessions were ended
                # (2026-12), or the chat moved to another (Spaces S2-12):
                # nothing more is sent.
                return
            if broker.overflowed(queue):
                yield _sse_frame("status_update", {"status": "resync", "seq": broker.head_seq(thread_id)})
                return
            if is_shutting_down():
                # Kazma is restarting: the page re-attaches when it is back
                # (FA-261: this stream, open for a pending approval, held
                # uvicorn's whole graceful window). A RUNNING turn's tab is
                # told so, as the turn's own stream tells it (FA-262): the
                # sender reads its turn through this tail, and returning
                # here dropped the producer's ``done`` -- the page was left
                # with a cut answer and no word of the restart (roadmap
                # theme 2, found by the reload drill). Frames already queued
                # go first; a terminal one among them ends it.
                async for chunk in _end_attach_for_shutdown(queue, thread_id, last_yielded, turn_id):
                    yield chunk
                return
            try:
                frame = await asyncio.wait_for(
                    queue.get(), timeout=_ATTACH_IDLE_TIMEOUT_S
                )
                if ended and ended.is_set():
                    return
                if frame is SHUTDOWN_WAKE:
                    continue
            except TimeoutError:
                idle_ticks += 1
                yield ": keepalive\n\n"
                still_running = is_turn_running(thread_id)
                paused = is_thread_paused(thread_id)
                if not still_running and not paused and queue.empty():
                    return
                if (
                    idle_ticks >= _ATTACH_MAX_IDLE_TICKS
                    and not still_running
                    and not paused
                ):
                    return
                continue
            idle_ticks = 0
            seq = int(frame.get("seq") or 0)
            if seq <= last_yielded:
                continue  # emitted during the replay window — already served
            last_yielded = seq
            if _ends_another_turn(frame, own_turn):
                continue
            turn_id = _frame_turn(frame) or turn_id
            # Emitted while this client was attached: live, and a pending
            # approval in it must paint as one.
            yield _frame_from_journaled(frame, replay=False)
            if _attach_frame_is_terminal(frame):
                return
    finally:
        watches.close()
