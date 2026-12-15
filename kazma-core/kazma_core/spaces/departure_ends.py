"""What a person still runs in a space ends when they may no longer act
there (2026-12).

A member taken out of a shared space kept their long task running in it: one
graph run (``agent.task_driver.drive_turn``) whose every tool call still read
and wrote the space for up to its whole budget, and whose chat-app answer
still reached them. A disabled account kept its work too. The identity store
says each departure (``spaces.departures``: a pair that may no longer act,
``identity._acts_in``). This module listens on the server's loop
(:func:`install`, at the web app's start) and ends, for that person in that
space (:func:`_end_their_work`):

* their open approval cards, first: closed at once as denied by nobody,
  with the reason on the card (``kazma_ui.departed_cards.close_cards_of``,
  2026-12: a card was left for the watchdog's timeout, a long task's parked
  for up to a day, and the admin's Approve resumed it as them);
* their chat turns -- running, open, cut, or waiting on an approval
  (``kazma_ui.chat_runs_end.end_person_runs``: each cancelled and waited for
  with a bound, its task stopped ``asker_left`` with its child runs, its
  approvals ended, the run recorded ended);
* every other long task of theirs there (``agent.task_stop``, stopped
  ``asker_left`` with its research, swarm and crawl children);
* their swarm tasks (``SwarmEngine.cancel_task``, bounded by its grace);
* their research sessions (``research_session.cancel_sessions_of``).

A space closed for erasing is left to its erase, which ends its runs itself
and records them ``space_erased`` (``spaces.space_data.erase_space``).

Two backstops hold whatever this has done yet, in every process: a tool call
for a person who may no longer act is refused (``features.tool_refusal``),
and a chat-app reply of their work is dropped (``kazma_gateway.gateway``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

__all__ = ["REASON", "install"]

logger = logging.getLogger(__name__)

#: Why their work ended: the task's ``stop_reason`` and the run's
#: ``ended_reason`` (worded in the catalog, ``runs.ended.asker_left``).
REASON = "asker_left"


def install(loop: asyncio.AbstractEventLoop) -> Callable[[], None]:
    """End the person's work on *loop* (the server's) at every departure from
    now on. Returns what stops it."""
    from kazma_core.spaces.departures import on_departure

    def heard(account: str, space: str) -> None:
        # In the thread that wrote the change: the work is ended on the loop.
        try:
            loop.call_soon_threadsafe(_start, account, space)
        except RuntimeError:  # the loop is closed: what ran on it went with it
            logger.info("[spaces] %s left %s after the server's loop closed; nothing runs to end",
                        account, space)

    return on_departure(heard)


def _start(account: str, space: str) -> None:
    from kazma_core.background import spawn_background

    spawn_background(_end_their_work(account, space), name=f"spaces:departure:{space[:12]}")


async def _end_their_work(account: str, space: str) -> dict[str, int]:
    """End what *account* runs in *space*: they may no longer act there.
    Nothing when they came back before this ran, or the space is being
    erased. Each part that fails is said at WARNING and the rest goes on.
    Returns how many of each it ended."""
    from kazma_core.spaces import departures
    from kazma_core.spaces.scope import bind_scope

    if not departures.departed(account, space) or await asyncio.to_thread(_erasing, space):
        return {}
    ended: dict[str, int] = {}
    # Bound to the space the work is in: the stores keep each thread to it.
    with bind_scope(space, account):
        for part, end in (("cards", _cards), ("chats", _chats), ("tasks", _tasks), ("swarm", _swarm),
                          ("research", _research), ("crawls", _crawls)):
            ended[part] = await _part(part, account, space, end)
    if any(ended.values()):
        logger.info("[spaces] %s may no longer act in %s: ended %s", account, space,
                    ", ".join(f"{n} {part}" for part, n in ended.items() if n))
    return ended


async def _part(part: str, account: str, space: str,
                end: Callable[[str, str], Awaitable[int]]) -> int:
    from kazma_core.db.pg_helpers import store_errors

    try:
        return await end(account, space)
    except (*store_errors(), RuntimeError, ValueError, OSError, LookupError, TypeError):
        logger.warning("[spaces] ending the %s of %s in %s failed", part, account, space, exc_info=True)
        return 0


def _erasing(space: str) -> bool:
    """Whether *space* is being erased, or is gone. Blocking; an identity
    store that cannot answer says no (the work is ended)."""
    from kazma_core.spaces import identity

    try:
        held = (identity.read_registry().get("spaces") or {}).get(space)
    except identity.IdentityUnavailable:
        return False
    return not isinstance(held, dict) or bool(held.get("erasing_at"))


async def _cards(account: str, space: str) -> int:
    try:
        from kazma_ui.departed_cards import close_cards_of
    except ImportError:  # no web app in this process: no card is answered here
        return 0
    return await close_cards_of(account, space)


async def _chats(account: str, space: str) -> int:
    try:
        from kazma_ui.chat_runs_end import end_person_runs
    except ImportError:  # no web app in this process: no chat turn runs here
        return 0
    return await end_person_runs(account, space)


async def _tasks(account: str, space: str) -> int:
    """Their long tasks in *space* no chat turn held (one waiting on its child
    runs): stopped ``asker_left``, with their children."""
    from kazma_core.agent.task_stop import stop_task_and_children

    stopped = 0
    for thread_id in await asyncio.to_thread(_their_tasks, account, space):
        if (await stop_task_and_children(thread_id, reason=REASON)).get("stopped"):
            stopped += 1
    return stopped


def _their_tasks(account: str, space: str) -> list[str]:
    """The threads of *account*'s running or waiting long tasks in *space*:
    the task's asker, else its chat's opener. Blocking."""
    from kazma_core.agent.task_ledger import get_ledger_store
    from kazma_core.spaces.threads import record_of

    out: list[str] = []
    for led in get_ledger_store().list_runtime_tasks(states=("running", "waiting"), tenant_id=space):
        record = None if led.asker else record_of(led.thread_id)
        if (led.asker or (record.opener if record is not None else "")) == account:
            out.append(led.thread_id)
    return out


async def _swarm(account: str, space: str) -> int:
    from kazma_core.swarm import get_swarm_engine
    from kazma_core.swarm.single_operator import space_of_task

    engine = get_swarm_engine()
    if engine is None:
        return 0
    theirs = [task.id for task in engine.list_active_tasks()
              if space_of_task(task) == space and _asker_of(task) == account]
    return sum([bool(await engine.cancel_task(task_id)) for task_id in theirs])


def _asker_of(task: Any) -> str:
    meta = getattr(task, "metadata", None) or {}
    return str(meta.get("asker") or "") if isinstance(meta, dict) else ""


async def _crawls(account: str, space: str) -> int:
    from kazma_core.web_acquire import crawl_jobs

    stopped = 0
    for job in await asyncio.to_thread(crawl_jobs.running_for, space, account):
        if await crawl_jobs.stop(job):
            stopped += 1
        else:
            logger.warning("[spaces] a departing member's crawl did not stop")
    return stopped


async def _research(account: str, space: str) -> int:
    from kazma_core.tools.research_session import cancel_sessions_of

    return await asyncio.to_thread(cancel_sessions_of, space, account)
