"""Approval parking, unknown-outcome (EffectUncertain) parking, and active_s clock (Spec §6).

When the long-task runtime is enabled:
- An approval pause parks the task (``task_state="waiting"``,
  ``waiting_on={"kind": "approval", "ref": gate_id, "parked_at": ...}``)
  and stops ``active_s``. ``parked_at`` is the wall time of the first park
  and is kept across later ticks, so a restart does not start the wait again.
- Passing ``safety.hitl.approval_timeout_seconds`` does NOT auto-deny a runtime
  task; the gate stays pending until ``agent.task_runtime.approval_wait_hours``
  (default 24h), and one EN/AR paused message is sent to the origin chat.
- After ``approval_wait_hours``, the gate expires and the task stops with
  ``stop_reason="approval_expired"``.
- An unknown outcome (``started`` receipt in the effect journal after a restart
  or timeout) is NEVER retried (§30 G): the task parks with
  ``waiting_on={"kind": "effect_uncertain", "ref": effect_id}`` and asks the
  person to retry, mark done, or skip.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from kazma_core import language_lock
from kazma_core.agent.task_ledger import TaskLedger, get_ledger_store

logger = logging.getLogger(__name__)

__all__ = [
    "notices_reach_person",
    "notify_approval_parked",
    "notify_origin",
    "park_task_for_approval",
    "record_active_seconds",
    "resume_parked_task",
]

_Notifier = Callable[[str, str, str], Awaitable[bool] | bool]
_parking_notifier: _Notifier | None = None

def _answer_phrase(text: str) -> str:
    """The answer with runs of space collapsed and trailing punctuation removed.

    A phrase set, not a pattern with overlapping space quantifiers: those grew
    faster than the answer (the regex sweep).
    """
    body = " ".join(str(text or "").split())
    while body and body[-1] in ".!?؟":
        body = body[:-1].rstrip()
    return body.casefold()


_RETRY_PHRASES = frozenset({
    "retry", "try again", "rerun", "re-run", "run again",
    "أعد", "اعادة", "إعادة", "كرر", "أعد المحاولة", "حاول مجدداً", "حاول مرة أخرى",
})
_DONE_PHRASES = frozenset({
    "mark done", "done", "already done", "it succeeded", "succeeded",
    "تم", "منجز", "اكتمل", "تمت", "اعتبرها منجزة",
})
_SKIP_PHRASES = frozenset({
    "skip", "ignore", "block", "تخطى", "تجاوز", "تجاهل", "اتركها",
})


def _register_parking_notifier(notifier: _Notifier | None) -> None:
    """Register (or clear) the origin-chat notifier used when a task parks."""
    global _parking_notifier
    _parking_notifier = notifier


def _step_progress(ledger: TaskLedger) -> tuple[int, int]:
    total = len(ledger.steps)
    if total == 0:
        return 0, 0
    for idx, s in enumerate(ledger.steps, start=1):
        if s.status == "running":
            return idx, total
    done_cnt = sum(1 for s in ledger.steps if s.status == "done")
    return min(done_cnt + 1, total), total


def _catalog_pair(key: str, **kwargs: object) -> tuple[str, str]:
    """The catalog sentence in English and Arabic. The goal still picks which one."""
    from kazma_ui.i18n import t

    return t(key, "en", **kwargs), t(key, "ar", **kwargs)


def _format_approval_paused_note(ledger: TaskLedger) -> str:
    """One-line EN/AR notice when a task parks waiting for approval."""
    k, n = _step_progress(ledger)
    if n > 0:
        en, ar = _catalog_pair("task.approval_paused_step", step=k, total=n)
    else:
        en, ar = _catalog_pair("task.approval_paused")
    return language_lock.in_their_language(ledger.goal or "", en, ar)


def _format_effect_uncertain_question(ledger: TaskLedger, *, tool_name: str = "", effect_id: str = "") -> str:
    """EN/AR question when a side-effecting call has an unknown outcome (§30 G):
    the step, that it was not run again, how to check what it did (by its
    effect, ``unknown_outcome.check_line``; it gave none, 2026-12), and
    retry, done or skip. A step with no name reads "a step" in the
    question's own language (it read "the previous action" in Arabic too)."""
    from kazma_ui.i18n import t

    from kazma_core.agent.unknown_outcome import check_line

    def asked(lang: str) -> str:
        label = tool_name or effect_id or t("task.unknown_outcome.a_step", lang)
        if tool_name and effect_id and ledger.waiting_on.get("step_id"):
            label += " (" + ledger.waiting_on["step_id"] + ")"
        return t("task.effect_uncertain", lang, label=label, check=check_line(tool_name, lang))

    return language_lock.in_their_language(ledger.goal or "", asked("en"), asked("ar"))


def record_active_seconds(thread_id: str, elapsed_s: float) -> float:
    """Close the segment on the same clock as TASK_CHECK.

    Only a legacy row with no clock needs the driver's elapsed duration.
    A zero anchor means frozen, even before the first second of work.
    """
    from kazma_core.agent.task_check import _accrue_active_time

    if not thread_id:
        return 0.0
    store = get_ledger_store()
    led = store.active_for(thread_id)
    if led is None or not led.task_id or led.task_state != "running":
        return 0.0
    if "running_since" not in led.spend:
        led.spend["running_since"] = time.time() - max(0.0, elapsed_s)
    _accrue_active_time(led, freeze=True)
    led.touch()
    if not store.save(led):
        logger.warning("[tasks] task changed before the segment clock could be closed")
        return 0.0
    return float(led.spend.get("active_s") or 0.0)


def _finite_stamp(value: object) -> float | None:
    """A positive wall-clock time, or None when *value* is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        stamp = float(value)
    except (TypeError, ValueError):
        return None
    if stamp != stamp or stamp <= 0:
        return None
    return stamp


def park_task_for_approval(thread_id: str, gate_id: str) -> tuple[bool, TaskLedger | None, bool]:
    """Park *thread_id*'s runtime task on *gate_id*.

    Returns ``(is_runtime_task, ledger, newly_parked)``.
    ``newly_parked`` is True only on the first transition into waiting for this
    *gate_id* (so the origin chat gets at most ONE paused message).

    A new park stores ``waiting_on['parked_at']``. The same approval keeps
    that time. A row already waiting without one is left without one, so the
    caller can use the gate's own time instead of starting the wait now.
    """
    if not thread_id:
        return False, None, False
    store = get_ledger_store()
    led = store.active_for(thread_id)
    if led is None or not led.task_id or led.task_state not in ("running", "waiting"):
        return False, None, False
    ref = str(gate_id or "").strip()
    prior = led.waiting_on if isinstance(led.waiting_on, dict) else {}
    same = (
        led.task_state == "waiting"
        and prior.get("kind") == "approval"
        and (not ref or str(prior.get("ref") or "") == ref)
    )
    already = same and bool(prior.get("notified"))
    waiting: dict[str, Any] = {
        "kind": "approval",
        "ref": ref,
        "notified": True if already else False,
    }
    parked_at = _finite_stamp(prior.get("parked_at")) if same else None
    if parked_at is not None:
        waiting["parked_at"] = parked_at
    elif not same:
        waiting["parked_at"] = time.time()
    from kazma_core.agent.task_check import _accrue_active_time

    _accrue_active_time(led, freeze=True)
    led.task_state = "waiting"
    led.waiting_on = waiting
    led.touch()
    if not store.save(led):
        logger.warning("[tasks] task changed before the approval could be parked")
        return False, None, False
    from kazma_core.agent.plan_card import notify_plan

    notify_plan(led.thread_id)
    return True, led, not already


def remember_parked_at(thread_id: str, parked_at: float) -> None:
    """Store *parked_at* on an approval wait that does not have one yet."""
    stamp = _finite_stamp(parked_at)
    if not thread_id or stamp is None:
        return
    store = get_ledger_store()
    led = store.active_for(thread_id)
    if led is None or not isinstance(led.waiting_on, dict) or led.waiting_on.get("kind") != "approval":
        return
    if _finite_stamp(led.waiting_on.get("parked_at")) is not None:
        return
    waiting = dict(led.waiting_on)
    waiting["parked_at"] = stamp
    led.waiting_on = waiting
    led.touch()
    if not store.save(led):
        logger.warning("[tasks] task changed before the approval time could be recorded")


def notices_reach_person(ledger: TaskLedger) -> bool:
    """Whether a notice of *ledger*'s task may go to its chat now: once
    Spaces is enforced, only while the task's person (its asker, else its
    chat's opener) may act in the task's space -- the rule the chat apps'
    reply drop and the tool refusal ask (``identity.left_here``). A person
    taken out, gone, disabled or deleted hears nothing more of the space's
    work (2026-12: a departed person's task was parked and its question
    sent to their chat). A person who cannot be read is not sent to (said).
    Before Spaces, always. Blocking."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return True
    import sqlite3

    from kazma_core.agent.task_ledger import _task_person
    from kazma_core.spaces import identity

    try:
        person = _task_person(ledger)
        return not identity.left_here(identity.read_registry(), ledger.tenant_id, person)
    except (identity.IdentityUnavailable, sqlite3.Error, OSError):
        logger.warning("[task_parking] whose task thread=%s is cannot be read; its notice is not sent",
                       str(ledger.thread_id)[:12], exc_info=True)
        return False


async def notify_origin(ledger: TaskLedger, text: str) -> bool:
    """Send *text* once to *ledger*'s origin chat; True when it was delivered.

    A web origin has no chat to send to: its page shows the parked task.
    Nothing goes to the chat of a person who may no longer act in the task's
    space (:func:`notices_reach_person`). A send that does not arrive is
    said at WARNING."""
    origin = ledger.origin if isinstance(ledger.origin, dict) else {}
    platform = str(origin.get("platform") or "").strip().lower()
    chat = str(origin.get("chat") or "").strip()
    sent = False
    if not platform or not chat:
        return False
    if not await asyncio.to_thread(notices_reach_person, ledger):
        logger.info("[task_parking] the task of thread=%s is of a person who may no longer act in its space; "
                    "its notice is not sent", str(ledger.thread_id)[:12])
        return False
    if _parking_notifier is not None:
        res = _parking_notifier(platform, chat, text)
        if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
            sent = bool(await res)
        else:
            sent = bool(res)
    elif platform in ("telegram", "discord", "slack", "whatsapp"):
        try:
            from kazma_core.tools.send_message import send_failed, send_message

            target = chat if ":" in chat else f"{platform}:{chat}"
            ans = await send_message(target, text, backend=platform)
            sent = not send_failed(ans)
            if not sent:
                logger.warning("[task_parking] the notice of thread=%s did not reach its %s chat: %s",
                               str(ledger.thread_id)[:12], platform, str(ans)[:200])
        except (RuntimeError, ValueError, OSError, LookupError, TypeError, AttributeError):
            logger.warning("[task_parking] failed to notify %s:%s", platform, chat, exc_info=True)
    return sent


async def notify_approval_parked(ledger: TaskLedger) -> bool:
    """Send ONE paused notice to *ledger*'s origin chat and mark it notified."""
    if not ledger.task_id:
        return False
    sent = await notify_origin(ledger, _format_approval_paused_note(ledger))
    if sent:
        def _mark() -> None:
            store = get_ledger_store()
            cur = store.active_for(ledger.thread_id)
            if cur is not None and isinstance(cur.waiting_on, dict) and cur.waiting_on.get("kind") == "approval":
                cur.waiting_on["notified"] = True
                cur.touch()
                if not store.save(cur):
                    logger.warning("[tasks] task changed before its approval notice could be recorded")

        await asyncio.to_thread(_mark)
    return sent


def resume_parked_task(thread_id: str, *, approval: bool = True) -> bool:
    """Open a fresh active interval on checkpoint or approval resume.

    A checkpoint continuation never answers a question. Only an approval
    can release an approval wait, and an uncertain effect needs its own answer.
    """
    if not thread_id:
        return False
    store = get_ledger_store()
    led = store.active_for(thread_id)
    if led is None or not led.task_id:
        return False
    if led.task_state == "waiting" and approval and led.waiting_on.get("kind") == "approval":
        led.task_state = "running"
        led.waiting_on = {}
    elif led.task_state != "running":
        return False
    led.spend["running_since"] = time.time()
    led.touch()
    if not store.save(led):
        logger.warning("[tasks] task changed before its clock could be resumed")
        return False
    return True


def wait_for_receipts(led: TaskLedger, rows: list[dict[str, Any]]) -> None:
    """Make the first receipt the only question the next answer can settle."""
    first, *remaining = rows
    effect_id, tool_name, step_id = first["effect_id"], first["tool"], first.get("step_id", "")
    # At boot the previous anchor predates downtime. Keep only work
    # already recorded by the last task check or segment close.
    led.spend["running_since"] = 0.0
    led.task_state = "waiting"
    led.waiting_on = {
        "kind": "effect_uncertain",
        "ref": str(effect_id or ""),
        "tool": str(tool_name or ""),
        "step_id": str(step_id or ""),
        "remaining": [{"ref": row["effect_id"], "tool": row["tool"], "step_id": row.get("step_id", "")}
                      for row in remaining or []],
    }
    led.touch()


def _park_task_effect_uncertain(
    thread_id: str,
    effect_id: str,
    *,
    tool_name: str = "",
    step_id: str = "",
    remaining: list[dict[str, Any]] | None = None,
) -> tuple[TaskLedger | None, str]:
    """Park *thread_id*'s runtime task with ``waiting_on.kind == 'effect_uncertain'`` (§30 G).

    Never retries the uncertain effect. Returns ``(ledger, question_text)``.
    """
    if not thread_id:
        return None, ""
    store = get_ledger_store()
    led = store.active_for(thread_id)
    if led is None or not led.task_id or led.task_state != "running":
        return None, ""
    wait_for_receipts(led, [{"effect_id": effect_id, "tool": tool_name, "step_id": step_id}, *(remaining or [])])
    if not store.save(led):
        logger.warning("[tasks] task changed before the uncertain operation could be parked")
        return None, ""
    from kazma_core.agent.plan_card import notify_plan

    notify_plan(led.thread_id)
    return led, _format_effect_uncertain_question(led, tool_name=tool_name, effect_id=effect_id)


def _apply_effect_uncertain_answer(ledger: TaskLedger, user_text: str, *,
                                   caller: str | None = None) -> str | None:
    """Interpret the human's answer to an ``effect_uncertain`` park.

    Returns ``"retry"``, ``"done"``, or ``"skip"`` when *user_text* answers the
    question (mutating *ledger* in place), or ``None`` when *user_text* is
    unrelated steering (leaving the wait in place).

    Only the task's own person answers it (2026-12: another member's "done"
    in a shared chat answered it): *caller*, the account bound now when
    None, is asked about first, and anyone else's words leave the task as it
    is (``None``). Blocking (the thread record, for a task made before its
    person was recorded).
    """
    if not isinstance(ledger.waiting_on, dict) or ledger.waiting_on.get("kind") != "effect_uncertain":
        return None
    from kazma_core.agent.task_ledger import another_persons_task

    if another_persons_task(ledger, caller):
        return None
    text = str(user_text or "").strip()
    if not text:
        return None
    decision: str | None = None
    phrase = _answer_phrase(text)
    if phrase in _RETRY_PHRASES:
        decision = "retry"
    elif phrase in _DONE_PHRASES:
        decision = "done"
    elif phrase in _SKIP_PHRASES:
        decision = "skip"
    if decision is None:
        return None

    target_step_id = str(ledger.waiting_on.get("step_id") or "").strip()
    target_step = None
    if target_step_id:
        for s in ledger.steps:
            if s.id == target_step_id:
                target_step = s
                break
    if not target_step_id:
        running = [s for s in ledger.steps if s.status == "running"]
        if len(running) == 1:
            target_step = running[0]

    effect_ref = str(ledger.waiting_on.get("ref") or "")
    tool_name = str(ledger.waiting_on.get("tool") or "")
    if effect_ref:
        ledger.counters.setdefault("effect_answers", {})[effect_ref] = decision
    if target_step is not None and target_step.status in ("running", "pending"):
        if decision == "done":
            target_step.status = "done"
            target_step.evidence = {
                "call_id": effect_ref or "human_confirmed",
                "effect_id": effect_ref,
                "tool": tool_name or "human_confirmed",
                "summary": "Marked done by user after uncertain effect.",
            }
            for nxt in ledger.steps:
                if nxt.status == "pending":
                    nxt.status = "running"
                    break
        elif decision == "skip":
            target_step.status = "blocked"
            target_step.settled_by_user = True
            target_step.pending_claim = {}
            target_step.blocked_reason = "Skipped by user after uncertain effect."
            for nxt in ledger.steps:
                if nxt.status == "pending":
                    nxt.status = "running"
                    break
        elif decision == "retry":
            target_step.status = "running"

    queued = ledger.waiting_on.get("remaining") or []
    if queued:
        ledger.waiting_on = {"kind": "effect_uncertain", **queued[0], "remaining": queued[1:]}
    else:
        ledger.task_state = "running"
        ledger.spend["running_since"] = time.time()
        ledger.waiting_on = {}
    ledger.touch()
    return decision
