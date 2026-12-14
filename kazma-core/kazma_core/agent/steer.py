"""Steering & abort buffers for in-progress supervisor turns.

Three out-of-band signals a user can send to a RUNNING turn, without
cancelling-and-restarting:

* **Soft steer** (``/steer <text>``) — buffered; the supervisor drains it at
  the top of the next iteration and folds it into the LLM call. Zero
  disruption, ~one tool-round-trip latency.
* **Hard steer** (``/steer! <text>``) — pauses the running turn at the next
  supervisor entry via a LangGraph ``interrupt()``; the note is injected as a
  first-class message and the turn resumes. Forceful: the model must see it
  before proceeding.
* **Abort** (``/abort``) — handled in the UI/gateway layers; this module
  provides the marker text + ``clear_all_steers`` so an abort also drops any
  pending steers.

This mirrors the scratchpad buffer pattern (``turn_input.py``): a
process-wide dict keyed by ``thread_id``, drained by the supervisor node.
Producers are external HTTP/gateway requests with no live node
``ContextVar``, so — like the scratchpad *drain* site — everything is keyed
by an explicit ``thread_id`` argument.

Injected steer text is **trusted user direction** (the user typed it), so it
is NOT wrapped in ``format_untrusted_block``. That fence is reserved for
untrusted LLM-generated deltas (the self-improvement Soul contract,
AGENTS.md §11); fencing a steer would tell the model to treat the user's own
guidance as low-trust observation data, defeating the purpose. A
``[KAZMA …]`` prefix is used purely for traceability — the same convention
as the watchdog's ``[KAZMA RECOVERY]`` notes and auto-continue's injected
user message.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)


# ── Buffers (process-wide, keyed by thread_id) ─────────────────────────
# All access is within the single asyncio event loop (HTTP/gateway handlers
# and supervisor nodes), so plain dicts suffice — same model as the
# scratchpad buffer in turn_input.py.

# Soft steer: FIFO list of {"text": str, "ts": str}. Drained (popped) each
# supervisor iteration; the note is appended to messages for that LLM call.
_soft_steer_buffers: dict[str, list[dict[str, str]]] = {}

# Hard steer: FIFO deque of steer texts. The supervisor peeks the head before
# calling interrupt(); on resume it pops the same item. One interrupt cycle
# per item, so stacked hard steers each get their own pause/resume.
@dataclass
class _HardSteer:
    text: str
    taken: bool = False
    settled: asyncio.Event = field(default_factory=asyncio.Event)


_hard_steer_pending: dict[str, deque[_HardSteer]] = {}


# ── Soft steer ─────────────────────────────────────────────────────────


def push_soft_steer(thread_id: str, text: str) -> None:
    """Buffer a soft-steer note for *thread_id* (drained next iteration)."""
    tid = thread_id or "_default"
    val = str(text or "").strip()
    if not val:
        return
    buf = _soft_steer_buffers.setdefault(tid, [])
    buf.append({"text": val[:8000], "ts": _now_iso()})
    logger.info("[steer] soft queued thread=%s queue_len=%d", tid[:12], len(buf))


def drain_soft_steers(thread_id: str) -> list[dict[str, str]]:
    """Pop all queued soft steers for *thread_id* (FIFO)."""
    tid = thread_id or "_default"
    return list(_soft_steer_buffers.pop(tid, []) or [])


# ── Hard steer ─────────────────────────────────────────────────────────


def push_hard_steer(thread_id: str, text: str) -> _HardSteer | None:
    """Queue a hard-steer text for *thread_id* (triggers an interrupt)."""
    tid = thread_id or "_default"
    val = str(text or "").strip()
    if not val:
        return
    dq = _hard_steer_pending.setdefault(tid, deque())
    item = _HardSteer(val[:8000])
    dq.append(item)
    logger.info("[steer] hard queued thread=%s pending=%d", tid[:12], len(dq))
    return item


def peek_hard_steer(thread_id: str) -> str | None:
    """Non-destructive read of the head hard-steer.

    The supervisor peeks before calling ``interrupt()`` so the payload can
    advertise the text to the resume poller.
    """
    tid = thread_id or "_default"
    dq = _hard_steer_pending.get(tid)
    if not dq:
        return None
    return dq[0].text


def pop_hard_steer(thread_id: str) -> str | None:
    """Destructive pop of the head hard-steer.

    Called by the supervisor AFTER ``interrupt()`` returns (i.e. after the
    resume). Peek-then-pop keeps the text pending if the turn is aborted
    before resume — ``clear_all_steers`` then drops it.
    """
    tid = thread_id or "_default"
    dq = _hard_steer_pending.get(tid)
    if not dq:
        return None
    item = dq.popleft()
    item.taken = True
    item.settled.set()
    if not dq:
        _hard_steer_pending.pop(tid, None)
    return item.text


def withdraw_hard_steer(thread_id: str, item: _HardSteer | None) -> bool:
    """Withdraw only this pending request. Never erase another steer."""
    tid = thread_id or "_default"
    dq = _hard_steer_pending.get(tid)
    if not dq or dq[0] is not item:
        return False
    dq.popleft().settled.set()
    if not dq:
        _hard_steer_pending.pop(tid, None)
    return True


def has_hard_steer(thread_id: str) -> bool:
    """Whether a hard steer is pending for *thread_id*."""
    tid = thread_id or "_default"
    return bool(_hard_steer_pending.get(tid))


def hard_steer_payload(text: str) -> dict[str, Any]:
    """Build the ``interrupt()`` payload for a hard steer.

    Shape mirrors the HITL ``hitl_approval`` payloads so the existing
    resume/detection plumbing can consume it; distinguished by ``type``.
    """
    return {
        "type": "hard_steer",
        "text": str(text or ""),
        "message": "The user paused this task to add a requirement.",
    }


def is_hard_steer_interrupt(snapshot: Any) -> str | None:
    """If *snapshot* is paused at a ``hard_steer`` interrupt, return its text.

    Mirrors the HITL ``_check_graph_interrupt`` discriminator (``hitl.py``):
    a non-empty ``snapshot.next`` plus a task carrying our interrupt payload.
    Used by the Web/gateway resume pollers to detect that the supervisor has
    reached the pause point.
    """
    if snapshot is None or not getattr(snapshot, "next", None):
        return None
    for task in getattr(snapshot, "tasks", []) or []:
        for intr in getattr(task, "interrupts", []) or []:
            payload = getattr(intr, "value", None)
            if payload is None and isinstance(intr, dict):
                payload = intr.get("value", intr)
            if isinstance(payload, (list, tuple)) and payload:
                payload = payload[0]
            if isinstance(payload, dict) and payload.get("type") == "hard_steer":
                return str(payload.get("text") or "")
    return None


# ── Shared ─────────────────────────────────────────────────────────────


def clear_all_steers(thread_id: str) -> None:
    """Drop all pending soft + hard steers for *thread_id* (called on abort)."""
    tid = thread_id or "_default"
    _soft_steer_buffers.pop(tid, None)
    for item in _hard_steer_pending.pop(tid, ()):
        item.settled.set()


# ── Framing helpers ────────────────────────────────────────────────────
# NOT fenced — steer is trusted user input (like any user message), not an
# untrusted soul delta. Prefixes are for traceability/debug only.


def soft_steer_note(text: str) -> str:
    """Format a soft-steer note appended to messages for the next LLM call."""
    return (
        "[KAZMA STEER] The user added this context while your task is "
        "running. Incorporate it into your ongoing work — do NOT restart or "
        "discard progress already made:\n\n"
        f"{text}"
    )


def hard_steer_note(text: str) -> str:
    """Format a hard-steer note injected after the turn resumes from interrupt."""
    return (
        "[KAZMA STEER!] The user PAUSED this task to add a requirement you "
        "MUST address before continuing. Do not restart finished steps; fold "
        "this into the remaining work:\n\n"
        f"{text}"
    )


#: What separates a steer note's framing from the user's words.
_PARAGRAPH = chr(10) * 2
#: How a steer note begins (:func:`soft_steer_note`, :func:`hard_steer_note`).
STEER_PREFIXES = ("[KAZMA STEER] ", "[KAZMA STEER!] ")


def is_steer_note(text: object) -> bool:
    """Whether a user message is a steer note added mid-turn, not a new
    question: the turn it steers began at the user message before it."""
    return str(text or "").startswith(STEER_PREFIXES)


def _steer_words(note: str) -> str:
    """The user's own words of a steer note, without its framing."""
    head, sep, rest = str(note or "").partition(_PARAGRAPH)
    return rest.strip() if sep and is_steer_note(head) else str(note or "").strip()


#: How the web chat stores a steer in its transcript (``sse_chat``'s
#: ``/steer`` route): its command and the user's words, the row marked
#: ``steer``.
WEB_STEER_LABELS = ("/steer! ", "/steer ")


def row_role_and_text(message: object) -> tuple[str, str, bool]:
    """``(role, text, marked a steer)`` of a chat row: a dict as the chat
    store keeps it, or a graph message."""
    if isinstance(message, dict):
        role, content, marked = message.get("role"), message.get("content"), bool(message.get("steer"))
    else:
        kind = str(getattr(message, "type", "") or "")
        role = {"human": "user", "ai": "assistant"}.get(kind) or {"HumanMessage": "user", "AIMessage": "assistant"}.get(
            type(message).__name__, getattr(message, "role", None))
        content, marked = getattr(message, "content", ""), False
    if isinstance(content, list):
        content = " ".join(str(p.get("text") or "") for p in content
                           if isinstance(p, dict) and p.get("type") in (None, "text"))
    return str(role or ""), str(content or "").strip(), marked


def is_steer_row(message: object) -> bool:
    """Whether a chat row is a steer added mid-turn: the note the graph adds
    (:func:`is_steer_note`), or the web chat's stored row (``/steer ...``,
    marked ``steer``). It never opens a turn: it belongs to the turn it
    steers (2026-12; turn reconcile wrote a chat app's steer as a turn of its
    own with no turn id, so forgetting the steered turn left it)."""
    role, text, marked = row_role_and_text(message)
    return role == "user" and (marked or is_steer_note(text) or text.startswith(WEB_STEER_LABELS))


def steer_row_words(message: object) -> str:
    """The user's own words of a steer row, without its framing or command."""
    _role, text, _marked = row_role_and_text(message)
    for label in WEB_STEER_LABELS:
        if text.startswith(label):
            return text[len(label):].strip()
    return _steer_words(text)


def turn_forms(question: str, steers: list[object]) -> tuple[str, ...]:
    """Every question a memory of a steered turn may hold: the question
    alone (turn reconcile's), the question with each steer's words after it
    (the live writer's since 2026-12-01, ``consolidator.extract_turn_texts``),
    and each steer's note itself (the live writer's question before that: the
    turn's last user message). A turn with no steer has its question alone."""
    words = [steer_row_words(row) for row in steers]
    forms = [question]
    if words:
        forms.append(_PARAGRAPH.join(part for part in (question, *words) if part))
    for row, said in zip(steers, words, strict=True):
        _role, text, _marked = row_role_and_text(row)
        forms += [text] if is_steer_note(text) else [soft_steer_note(said), hard_steer_note(said)]
    return tuple(dict.fromkeys(f for f in forms if f))


def opens_turn(message: object) -> bool:
    """Whether a chat row opens a turn: a user row that is no steer row
    (:func:`is_steer_row`). Every reader that splits a chat into turns asks
    this (``tests/test_steer_rows_join_their_turn.py``)."""
    role, _text, _marked = row_role_and_text(message)
    return role == "user" and not is_steer_row(message)


def _abort_marker(ts: str | None = None) -> str:
    """System marker written to the checkpoint on /abort (suppresses resume)."""
    return (
        "[KAZMA ABORT] System note: the user cancelled this task "
        f"at {ts or _now_iso()}. Do NOT resume or continue it — treat it as "
        "abandoned. Only revisit the work if the user explicitly asks you to "
        "redo it."
    )


#: The answer an aborted request is left with: it was cancelled, not pending.
ABORTED_ANSWER = "⛔ Cancelled with /abort before an answer -- not continued."


def _role(message: object) -> str:
    if isinstance(message, dict):
        return str(message.get("role") or message.get("type") or "").lower()
    return str(getattr(message, "type", None) or getattr(message, "role", None) or "").lower()


def abort_messages(messages: list) -> list:
    """*messages* as /abort leaves them: the marker, and an answer for a
    request the cancelled turn never answered.

    The marker is a system note, and the OpenAI-compatible path moves every
    system note to the head (``hoist_system_messages``), away from the turn
    it was about: the next turn found the aborted request with no answer and
    answered it (live 2026-10-20: /abort on "Write a 2,000-word history of
    Kuwait", and the next request -- open a page -- came back with the
    history). An assistant message keeps its place."""
    out = list(messages)
    last = next((m for m in reversed(out) if _role(m) not in ("system", "developer")), None)
    if last is not None and _role(last) in ("user", "human"):
        out.append({"role": "assistant", "content": ABORTED_ANSWER})
    out.append({"role": "system", "content": _abort_marker()})
    return out


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%SZ")
