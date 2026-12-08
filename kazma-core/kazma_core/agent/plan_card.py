"""The plan card every mouth shows for a runtime task (spec section 14).

One copy of the decision: a mouth that can edit one message does so at most
once per ``EDIT_INTERVAL_S`` (12 s, inside the 10–15 s window), and only when
a step's status changed or the task started waiting. WhatsApp cannot edit:
it sends a new message at a wait and at the end, when the steps changed.
With ``agent.task_runtime.enabled`` off, nothing is produced.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextvars import ContextVar, Token
from typing import Any

logger = logging.getLogger(__name__)

EDIT_INTERVAL_S = 12.0

#: Status words, the same strings as the chat catalog (``chat.plan_*``).
STATUS_WORD: dict[str, dict[str, str]] = {
    "pending": {"en": "Pending", "ar": "بانتظار"},
    "running": {"en": "Running", "ar": "جارٍ"},
    "done": {"en": "Done", "ar": "تم"},
    "blocked": {"en": "Blocked", "ar": "موقوف"},
    "failed": {"en": "Failed", "ar": "فشل"},
}
WAITING_WORD: dict[str, str] = {"en": "Waiting", "ar": "بانتظارك"}

_LISTENER: ContextVar[Callable[[str], None] | None] = ContextVar(
    "kazma_plan_listener", default=None
)
_LOOP: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar(
    "kazma_plan_loop", default=None
)

__all__ = [
    "EDIT_INTERVAL_S",
    "STATUS_WORD",
    "WAITING_WORD",
    "PlanMouth",
    "apply_plan",
    "cli_event",
    "format_lines",
    "frame_for",
    "notify_plan",
    "reset_plan_listener",
    "set_plan_listener",
    "steps_of",
]


def steps_of(ledger: Any) -> list[dict[str, Any]]:
    """The card's steps: number, id, title, status, kind. Titles stay as written."""
    out: list[dict[str, Any]] = []
    for i, step in enumerate(getattr(ledger, "steps", None) or []):
        title = str(getattr(step, "title", None) or getattr(step, "text", None) or "").strip()
        if not title:
            continue
        status = str(getattr(step, "status", None) or "pending").strip().lower() or "pending"
        if status not in STATUS_WORD:
            status = "pending"
        out.append({
            "n": i + 1,
            "id": str(getattr(step, "id", None) or f"s{i + 1}"),
            "title": title,
            "status": status,
            "kind": str(getattr(step, "kind", None) or "legacy"),
        })
    return out


def _waiting(ledger: Any) -> bool:
    if str(getattr(ledger, "task_state", "") or "") == "waiting":
        return True
    return bool(getattr(ledger, "waiting_on", None))


def frame_for(thread_id: str) -> dict[str, Any] | None:
    """The ``task_plan`` frame, or None when the runtime is off or there is no plan."""
    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    if not thread_id or not task_runtime_enabled():
        return None
    from kazma_core.agent.task_ledger import get_ledger_store

    led = get_ledger_store().active_for(thread_id)
    if led is None or not led.task_id:
        return None
    steps = steps_of(led)
    if not steps:
        return None
    return {"steps": steps, "waiting": _waiting(led)}


def format_lines(steps: list[dict[str, Any]], *, lang: str, waiting: bool = False) -> str:
    """One line per step, in *lang* (``en`` or ``ar``)."""
    code = "ar" if lang == "ar" else "en"
    lines: list[str] = []
    for step in steps:
        status = str(step.get("status") or "pending")
        word = STATUS_WORD.get(status, STATUS_WORD["pending"])[code]
        n = int(step.get("n") or 0)
        lines.append(f"{n}. {step.get('title') or ''} — {word}")
    if waiting:
        lines.append(WAITING_WORD[code])
    return "\n".join(lines)


def cli_event(thread_id: str, lang: str) -> dict[str, str] | None:
    """A CLI ``plan`` event, or None when the runtime is off or there is no plan."""
    frame = frame_for(thread_id)
    if frame is None:
        return None
    text = format_lines(frame["steps"], lang=lang, waiting=bool(frame["waiting"]))
    if not text:
        return None
    return {"event": "plan", "text": text}


def _signature(steps: list[dict[str, Any]]) -> tuple[tuple[str, str], ...]:
    return tuple((str(s.get("id") or ""), str(s.get("status") or "")) for s in steps)


class PlanMouth:
    """When one chat-app message may be sent or edited.

    ``edits`` is false for WhatsApp. The first publish is a send. Later
    publishes are edits, and only after ``interval_s`` since the last one,
    and only because a step changed or the task started or stopped waiting.
    """

    def __init__(self, *, edits: bool, interval_s: float = EDIT_INTERVAL_S) -> None:
        self.edits = bool(edits)
        self.interval_s = float(interval_s)
        self.message_id = ""
        self._sig: tuple[tuple[str, str], ...] | None = None
        self._waiting = False
        self._sent = False
        self._at = 0.0

    def consider(
        self,
        steps: list[dict[str, Any]],
        *,
        waiting: bool,
        now: float,
        finished: bool = False,
    ) -> str:
        """``send``, ``edit``, or ``skip``."""
        sig = _signature(steps)
        changed = sig != self._sig
        wait_changed = bool(waiting) != self._waiting
        if not self.edits:
            if finished and (not self._sent or changed):
                return "send"
            if wait_changed and waiting and steps:
                return "send"
            return "skip"
        if finished and changed:
            # The turn is over: the card shows the steps it ended on, even
            # when the last change was inside the interval.
            return "edit" if self._sent else "send"
        if not steps and not waiting:
            return "skip"
        if not changed and not wait_changed:
            return "skip"
        if not self._sent:
            return "send"
        if (now - self._at) < self.interval_s:
            return "skip"
        return "edit"

    def note(
        self,
        message_id: str,
        now: float,
        *,
        waiting: bool,
        steps: list[dict[str, Any]],
        finished: bool = False,
    ) -> None:
        if message_id:
            self.message_id = str(message_id)
        self._sent = True
        self._at = float(now)
        self._sig = _signature(steps)
        self._waiting = bool(waiting)
        if finished:
            self._sent = True


async def apply_plan(
    mouth: PlanMouth,
    transport: Any,
    steps: list[dict[str, Any]],
    *,
    waiting: bool,
    now: float,
    lang: str,
    finished: bool = False,
) -> str:
    """Send or edit the one plan message. Returns ``send``, ``edit``, or ``skip``."""
    action = mouth.consider(steps, waiting=waiting, now=now, finished=finished)
    if action == "skip":
        return "skip"
    text = format_lines(steps, lang=lang, waiting=waiting)
    if not text:
        return "skip"
    if action == "edit" and mouth.message_id:
        ok = await transport.edit(mouth.message_id, text)
        if not ok:
            return "skip"
        mouth.note(mouth.message_id, now, waiting=waiting, steps=steps, finished=finished)
        return "edit"
    message_id = str(await transport.send(text) or "")
    mouth.note(message_id, now, waiting=waiting, steps=steps, finished=finished)
    return "send"


def set_plan_listener(fn: Callable[[str], None] | None) -> tuple[Token, Token]:
    """Install *fn*. Called after a plan write, including from a worker thread."""
    loop: asyncio.AbstractEventLoop | None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    return _LISTENER.set(fn), _LOOP.set(loop)


def reset_plan_listener(tokens: tuple[Token, Token] | None) -> None:
    if not tokens:
        return
    _LISTENER.reset(tokens[0])
    _LOOP.reset(tokens[1])


def notify_plan(thread_id: str) -> None:
    """Tell the mouth installed for this turn. Never raises."""
    fn = _LISTENER.get()
    if fn is None or not thread_id:
        return

    def _run() -> None:
        try:
            fn(thread_id)
        except Exception:
            logger.warning("[plan] the plan listener failed", exc_info=True)

    loop = _LOOP.get()
    if loop is not None and loop.is_running():
        try:
            loop.call_soon_threadsafe(_run)
            return
        except RuntimeError:
            pass
    _run()
