"""Whether a chat's long task still has a turn behind it (2026-12).

A task's record says ``running`` while a turn drives it, and only a running
turn reads the task's steer inbox. When that turn was gone -- Kazma restarted
and the start pass did not continue it, the turn crashed or was cut off --
the record still said ``running``, and every later message of the chat, on
the web, by voice and in the chat apps, was put in the inbox with "Added to
the running task": nothing ran, and the person's messages went nowhere.

One rule, asked by every surface through ``task_ledger.steer_running_task``:
a task is *driven* while, in this process,

* a turn drives its thread (:func:`driving`: held by
  ``task_driver.drive_turn`` -- the one function that runs the graph -- for
  the whole run, and by the start pass while it waits on a task's child runs
  before it continues the turn);
* a turn is registered for the thread and not yet in the driver
  (``kazma_ui.active_turns``);
* or an approval waits on the thread (``hitl_gates.live_gates``): the turn
  stays open until it is answered, and its resume reads the inbox.

A task nothing drives takes no steer: the message gets a turn of its own, and
that turn ends the task as it opens (:func:`end_task_without_a_turn`, from
the driver): ``stopped`` with :data:`TURN_GONE`, its child runs asked to stop,
and the turn's answer says so (``agent/turn_tasks.py``).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

T = TypeVar("T")

logger = logging.getLogger(__name__)

__all__ = [
    "TURN_GONE",
    "driven_threads",
    "driving",
    "end_task_without_a_turn",
    "take_unread_of_ended_task",
    "task_is_driven",
    "unless_driven",
    "watching",
]

#: The stop reason of a task ended because no turn drove it any more.
TURN_GONE = "turn_gone"

#: thread id -> how many drives of it are in progress in this process.
_drives: dict[str, int] = {}
#: thread id -> how many drives of it have started (never goes down): a
#: reader that saw no drive knows whether one started since (:func:`watching`).
_started: dict[str, int] = {}
#: thread id -> 1 while a start-pass reader marks it (:func:`watching`).
_parking: dict[str, int] = {}
#: Guards the three tables. Held for a few dictionary steps only, never
#: across I/O: every turn start of every chat takes it (§26 E).
_lock = threading.Lock()


@contextmanager
def driving(thread_id: str) -> Iterator[None]:
    """Hold *thread_id* as driven for the block: a turn runs its graph, or
    the start pass waits to continue its task. Nestable; no I/O, and never
    waits on a reader of the thread (:func:`watching`)."""
    tid = str(thread_id or "").strip()
    if not tid:
        yield
        return
    with _lock:
        _drives[tid] = _drives.get(tid, 0) + 1
        _started[tid] = _started.get(tid, 0) + 1
    try:
        yield
    finally:
        with _lock:
            left = _drives.get(tid, 0) - 1
            if left > 0:
                _drives[tid] = left
            else:
                _drives.pop(tid, None)


@contextmanager
def watching(thread_id: str) -> Iterator[Callable[[], bool] | None]:
    """Mark *thread_id* as read by the start pass for the block, and yield
    ``still()`` -- whether no turn has driven or registered for it since --
    or None when one drives it now or another reader marks it (the pass
    leaves it: one park per thread).

    The mark and the checks are a few steps under the lock; the reads and
    writes the block does run outside it, so a turn starting in any chat
    never waits on them (the run-4 review: a park that waited on a busy plan
    store froze every chat's turn start). Whatever the block writes on what
    it read, it writes only after ``still()`` said True, inside its own
    write transaction: a turn that started meanwhile is never parked on its
    own call's receipt (the run-3 review). No I/O of its own."""
    tid = str(thread_id or "").strip()
    seen = 0
    with _lock:
        busy = not tid or _drives.get(tid, 0) > 0 or _parking.get(tid, 0) > 0 or _turn_registered(tid)
        if not busy:
            seen = _started.get(tid, 0)
            _parking[tid] = 1
    if busy:
        yield None
        return

    def still() -> bool:
        with _lock:
            quiet = _drives.get(tid, 0) == 0 and _started.get(tid, 0) == seen
        return quiet and not _turn_registered(tid)

    try:
        yield still
    finally:
        with _lock:
            _parking.pop(tid, None)


def unless_driven(thread_id: str, act: Callable[[Callable[[], bool]], T]) -> T | None:
    """Run ``act(still)`` unless a turn drives *thread_id* or is registered
    for it (then None), the thread marked as read meanwhile
    (:func:`watching`): *act* reads, and writes what it read only while
    ``still()`` holds, inside its write. No lock is held while it runs.
    Blocking."""
    with watching(thread_id) as still:
        if still is None:
            return None
        return act(still)


def driven_threads() -> frozenset[str]:
    """Thread ids doing work here, including boot waits before registration."""
    with _lock:
        return frozenset(_drives)


def _driven_here(thread_id: str) -> bool:
    """Whether a drive of *thread_id* is in progress in this process. No I/O."""
    with _lock:
        return _drives.get(str(thread_id or "").strip(), 0) > 0


def _turn_registered(thread_id: str) -> bool:
    """A turn every transport registers before its drive starts. Without the
    UI package (``kazma ask`` alone) the driver holds every turn."""
    try:
        from kazma_ui.active_turns import is_turn_running
    except ImportError:
        return False
    return is_turn_running(thread_id)


def _approval_waits(thread_id: str) -> bool:
    """An approval on the thread not yet answered or settled. Blocking."""
    from kazma_core.safety.hitl_gates import live_gates

    return bool(live_gates(thread_id))


def task_is_driven(thread_id: str) -> bool:
    """Whether something drives *thread_id*'s task now (module doc). An
    approval store that cannot be read counts as nothing waiting, said at
    WARNING: the message then gets a turn of its own, never an inbox nobody
    reads. Blocking (the approval store)."""
    tid = str(thread_id or "").strip()
    if not tid:
        return False
    if _driven_here(tid) or _turn_registered(tid):
        return True
    try:
        return _approval_waits(tid)
    except (sqlite3.Error, OSError):
        logger.warning("[task-liveness] whether an approval waits on thread %s cannot be read; the message "
                       "gets a turn of its own", tid[:12], exc_info=True)
        return False


def end_task_without_a_turn(thread_id: str) -> dict[str, Any] | None:
    """End *thread_id*'s task when its record says ``running`` and nothing
    drives it: no other drive of the thread in this process and no approval
    waiting on it. Asked by the driver as a new turn opens, before this
    turn's own drive is held (the turn being opened is registered already,
    so a registered turn is not asked).

    The task is stopped with :data:`TURN_GONE` -- only that row, still
    running, with the generation it was read at -- and each child run it
    still names as running is asked to stop (never waited for). Returns what
    the turn says of it: ``{"id", "done", "total", "unread"}`` (counts only,
    no words: the turn's state keeps it), or None when nothing was ended. An
    approval store that cannot be read leaves the task as it is (said).
    Blocking."""
    from kazma_core.agent.task_ledger import get_ledger_store, live_child_runs
    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    tid = str(thread_id or "").strip()
    if not tid or not task_runtime_enabled():
        return None
    store = get_ledger_store()
    led = store.active_for(tid)
    if led is None or not led.task_id or led.task_state != "running" or _driven_here(tid):
        return None
    try:
        if _approval_waits(tid):
            return None
    except (sqlite3.Error, OSError):
        logger.warning("[task-liveness] whether an approval waits on thread %s cannot be read; its running "
                       "task is left as it is", tid[:12], exc_info=True)
        return None
    if not store.set_stopped(tid, TURN_GONE, stop_gen=int(led.stop_gen or 0), task_id=led.task_id,
                             from_state="running"):
        return None
    children = live_child_runs(led.child_runs)
    if children:
        from kazma_core.agent.task_stop import stop_children_soon

        try:
            stop_children_soon(tid, children, reason=TURN_GONE)
        except (RuntimeError, ValueError, OSError, LookupError, TypeError, AttributeError, sqlite3.Error):
            logger.warning("[task-liveness] the child runs of thread %s were not asked to stop after its task "
                           "was ended (%s)", tid[:12], TURN_GONE, exc_info=True)
    done = sum(1 for s in led.steps if s.status == "done")
    # What waited in its inbox is taken with the end, so it is said once:
    # here, and not again by a later turn (:func:`take_unread_of_ended_task`).
    _taken, unread = store.take_unread_at_end(tid)
    logger.warning("[task-liveness] the task of thread %s said running while no turn drove it: ended (%s), "
                   "%d of %d step(s) done, %d steer(s) never read, %d child run(s) asked to stop",
                   tid[:12], TURN_GONE, done, len(led.steps), len(unread), len(children))
    return {"id": led.task_id, "done": done, "total": len(led.steps), "unread": len(unread)}


def take_unread_of_ended_task(thread_id: str) -> dict[str, Any] | None:
    """The chat's task ended with messages in its inbox that no turn read --
    the person's Stop, the start pass's budget stop, a turn cut before its
    answer said them -- taken once (``TaskLedgerStore.take_unread_at_end``)
    for the opening turn to say: ``{"id", "unread", "kind": "unread"}``
    (a count, no words), or None. Blocking."""
    from kazma_core.agent.task_ledger import get_ledger_store
    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    tid = str(thread_id or "").strip()
    if not tid or not task_runtime_enabled():
        return None
    task_id, unread = get_ledger_store().take_unread_at_end(tid)
    if not unread:
        return None
    logger.info("[task-liveness] thread %s: %d steer(s) of its ended task %s were never read; the turn says so",
                tid[:12], len(unread), task_id[:8])
    return {"id": task_id, "unread": len(unread), "kind": "unread"}
