"""Which long tasks belong to this turn (2026-12).

A chat's task record outlives the turn that ran it, and the respond step
read the chat's latest record at the end of every turn: a task that had
stopped kept putting its stopped summary in place of the model's real
answer on every later, unrelated turn of the chat ("what is 2 + 2" answered
with "Task stopped before completion"), until a new task replaced the
record.

A turn's ending speaks of a task only when the task is this turn's. The
turn keeps, in its state (:data:`KEY`, keyed by its ``turn_uid``), the tasks
it saw live -- running or waiting, read by the supervisor and the task check
-- and the tasks its opening ended because no turn drove them any more
(``task_liveness.end_task_without_a_turn``). A later turn has another id, so
what an earlier turn kept is never read as its own. Codes and counts only:
no words of a task are kept here (a forget clears the record, not this).
"""

from __future__ import annotations

from typing import Any

from kazma_core.agent.turn_identity import running_uid

__all__ = ["KEY", "ended_notice", "ended_this_turn", "live_this_turn", "unread_notice", "with_ended", "with_live"]

#: The state key (``SupervisorState.turn_tasks``).
KEY = "turn_tasks"


def _turn_of(state: Any) -> str:
    """This turn's id: the state's ``turn_uid``, else the newest user
    message's (a state from before the field). ``""`` with neither."""
    if not isinstance(state, dict):
        return ""
    return str(state.get("turn_uid") or "") or running_uid(state.get("messages") or [])


def _this_turns(state: Any) -> dict[str, Any]:
    """What this turn kept (:data:`KEY`), or ``{}`` when the state holds an
    earlier turn's (or nothing)."""
    held = state.get(KEY) if isinstance(state, dict) else None
    if not isinstance(held, dict) or str(held.get("turn") or "") != _turn_of(state):
        return {}
    return held


def live_this_turn(state: Any) -> set[str]:
    """The tasks this turn saw running or waiting."""
    return {str(t) for t in (_this_turns(state).get("live") or []) if str(t)}


def ended_this_turn(state: Any) -> list[dict[str, Any]]:
    """The tasks this turn's opening ended because no turn drove them."""
    return [dict(e) for e in (_this_turns(state).get("ended") or []) if isinstance(e, dict) and e.get("id")]


def with_live(state: Any, task_id: str) -> dict[str, Any]:
    """The :data:`KEY` value once this turn has seen *task_id* live."""
    held = _this_turns(state)
    live = [str(t) for t in (held.get("live") or []) if str(t)]
    if task_id and str(task_id) not in live:
        live.append(str(task_id))
    return {"turn": _turn_of(state), "live": live, "ended": list(held.get("ended") or [])}


def with_ended(turn_uid: str, ended: dict[str, Any]) -> dict[str, Any]:
    """The :data:`KEY` value a new turn opens with when its opening ended a
    task no turn drove (*ended*: ``end_task_without_a_turn``'s answer)."""
    return {"turn": str(turn_uid or ""), "live": [], "ended": [dict(ended)]}


def ended_notice(ended: dict[str, Any], user_text: str) -> str:
    """The plain line a turn's answer starts with when its opening ended the
    chat's earlier task, in the language of the person's message (catalog
    ``task.ended_*``). The counts are said in their plural forms
    (``t_plural``): "1 step", "خطوتين", "11 رسالةً"."""
    from kazma_core.language_lock import in_their_language

    from kazma_ui.i18n import t, t_plural

    def _both(key: str) -> str:
        return in_their_language(user_text, t(key, "en"), t(key, "ar"))

    def _counted(key: str, n: int, **kw: Any) -> str:
        return in_their_language(user_text, t_plural(key, n, "en", **kw), t_plural(key, n, "ar", **kw))

    if ended.get("kind") == "unread":
        # The task had ended already; what it never read is all there is to say.
        return " ".join([unread_notice(int(ended.get("unread") or 0), user_text), _both("task.ended_answer_below")])
    parts = [_both("task.ended_no_turn")]
    total = int(ended.get("total") or 0)
    if total > 0:
        parts.append(_counted("task.ended_steps", total, done=int(ended.get("done") or 0)))
    unread = int(ended.get("unread") or 0)
    if unread > 0:
        parts.append(_counted("task.ended_unread", unread))
    parts.append(_both("task.ended_answer_below"))
    return " ".join(parts)


def unread_notice(unread: int, user_text: str) -> str:
    """The line that says how many messages the person added as their task
    ended were never read, in their language and plural form (catalog
    ``task.unread_steers``). Counts only: their messages are above it in the
    chat."""
    from kazma_core.language_lock import in_their_language

    from kazma_ui.i18n import t_plural

    n = int(unread or 0)
    return in_their_language(user_text, t_plural("task.unread_steers", n, "en"), t_plural("task.unread_steers", n, "ar"))
