"""A turn a reload cut off continues (resilience plan C1).

Since 2 November a turn a reload cuts off ends with an honest notice
(``stopped_for_shutdown``, FA-262), and the owner had to send the request
again. Its checkpoint still holds the turn half way: a next step and no
approval waiting. At start (``resume_cut_turns``, once the chat apps have had
time to connect) Kazma finds those turns (the newest checkpoint of each chat,
written in the last 30 minutes) and:

* continues a **safe** one by itself -- its last step was a model call, or
  tools whose effects are all on record (``agent.effect_journal``: a tool
  started and finished; the receipt answers the repeat) -- a web turn into
  its journal (every open tab sees it), a chat app's turn back to its chat
  with a line saying it continues after a restart;
* leaves an **unsafe** one -- a tool that changes something was started and
  its receipt has no result, so its effect is unknown -- to the owner: it is
  listed as a run (``runs_chat_turn``, native state ``cut``) with **Continue**
  and **Close**, and the run supervisor's card says which tool's effect is
  unknown. Continue resumes it; the effect journal still refuses to repeat the
  unknown call, so the turn says so instead of doing it twice.

Never a turn paused for an approval (its card is the action), never one that
already ended (``turn_failed`` or no next step), never one older than 30
minutes, never one Stop or a chat's going away ended (``task_status``
``abandoned``: LangGraph keeps a paused node as ``next`` once the marker is
written over its interrupt, 2026-11-27), and never one of an archived chat
(nobody is looking at it; ``chat_runs_end``), and never one whose chat or turn
was forgotten since it started (``forget_journal.forgotten_since``): the
forget took the receipts that answer a replay of what the turn sent, so it
is closed as Stop closes it, at the start pass (a runtime task's too) and on
Continue, whichever came first (the review-6 finding L1). A forget that lands
after Continue's check is caught where the replay would send: each call the
continued turn admits asks again under the receipts' write lock, the lock the
forget takes them under (``effect_journal.resumed_cut_turn``; review 7). Its
words are the catalog's, in the language of the cut turn's message. An
archived chat's cut turn is ended instead -- its checkpoint marked abandoned, Running work listing it
"The chat was archived", and the chat saying why in the reader's language
(``chat_runs_end._say_cut_turn_ended``) -- as archiving a chat ends the cut
turn it has: un-archived, the chat says why its turn is not offered (the
review of ec538d779, L3: it was skipped without a word, and the next start
after an un-archive brought it back).
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any

from kazma_core.db.sqlite_session import NotReadableError
from kazma_core.spaces.chat_links import PLATFORMS
from kazma_core.spaces.row_work import install_statements

logger = logging.getLogger(__name__)

__all__ = ["continue_turn", "cut_turns", "forget_cut_turn", "register_chat_app_continuer", "resume_cut_turns"]

#: A turn cut longer ago than this is not continued (its moment has passed).
RESUME_WINDOW_S = 30 * 60.0
#: Wait this long after start before continuing: the chat apps connect first.
START_DELAY_S = 30.0
_MAX_START_PASSES = int(RESUME_WINDOW_S / START_DELAY_S)
_CHAT_APPS = frozenset(PLATFORMS)

#: thread_id -> the cut turn left to the owner (the runs adapter lists them).
_left: dict[str, CutTurn] = {}
_continuer: Any = None


@dataclass
class CutTurn:
    thread_id: str
    at: float
    next: tuple[str, ...]
    platform: str = "web"
    target: str = ""
    user_text: str = ""
    unknown: list[str] = field(default_factory=list)   # tools whose effect is unknown
    turn_uid: str = ""      # the cut turn's id (a forget of it closes it)
    started: float = 0.0    # when the cut turn started (a forget of its chat since closes it)

    @property
    def safe(self) -> bool:
        return not self.unknown


#: Why a cut turn does not go on after a forget (:func:`_closed_if_forgotten`),
#: and the catalog words Continue answers it with (:func:`_forget_words`).
_FORGOTTEN = "forgotten"
_FORGET_UNREAD = "unread"
_FORGET_WORDS = {_FORGOTTEN: "task.cut_turn_forgotten", _FORGET_UNREAD: "task.cut_turn_forget_unread"}


def _forget_words(why: str, turn: CutTurn) -> str:
    """What Continue answers for *turn* not going on because of a forget, in
    the language of the turn's message (both when it says none)."""
    from kazma_core.language_lock import in_their_language
    from kazma_ui.i18n import t

    key = _FORGET_WORDS[why]
    return in_their_language(turn.user_text, t(key, "en"), t(key, "ar"))


def _forgotten_since_cut(turn: CutTurn) -> bool:
    """Whether *turn*'s chat, or the turn itself, was forgotten since it
    started (``forget_journal.forgotten_since``). Raises when the journal
    cannot be read. Blocking."""
    from kazma_core.memory.forget_journal import forgotten_since

    return forgotten_since(turn.thread_id, since=turn.started or turn.at, turn_uid=turn.turn_uid)


async def _closed_if_forgotten(graph: Any, turn: CutTurn) -> str:
    """Close *turn* when its chat or the turn was forgotten since it started
    -- no longer offered, ended in its checkpoint as Stop ends it
    (``turn_abort.mark_turn_abandoned``), its reply row closed -- and say
    why (:data:`_FORGOTTEN`); "" when it was not (it may go on). A journal
    that cannot be read leaves it as it is (:data:`_FORGET_UNREAD`): it does
    not go on on a guess."""
    from kazma_core.db.pg_helpers import store_errors

    try:
        forgotten = await asyncio.to_thread(_forgotten_since_cut, turn)
    except (*store_errors(), LookupError):
        logger.warning("[turn_resume] whether thread=%s's chat was forgotten cannot be read; its cut turn does "
                       "not go on", turn.thread_id[:12], exc_info=True)
        return _FORGET_UNREAD
    if not forgotten:
        return ""
    from kazma_ui.hitl_answerers import as_the_asker
    from kazma_ui.reply_sink import close_reply_turn
    from kazma_ui.turn_abort import mark_turn_abandoned

    whose, _refusal = await _whose_turn_goes_on(turn.thread_id)
    _left.pop(turn.thread_id, None)
    with as_the_asker(whose):
        await mark_turn_abandoned(turn.thread_id, graph)
    await asyncio.to_thread(close_reply_turn, turn.thread_id)
    logger.warning("[turn_resume] thread=%s: its chat or turn was forgotten after a restart cut it off; the "
                   "turn is closed, never continued", turn.thread_id[:12])
    return _FORGOTTEN


def register_chat_app_continuer(continuer: Any) -> None:
    """The gateway's way to continue a chat app's turn and deliver it."""
    global _continuer
    _continuer = continuer


def cut_turns() -> dict[str, CutTurn]:
    """The cut turns left to the owner (a copy)."""
    return dict(_left)


def forget_cut_turn(thread_id: str) -> bool:
    """The owner closed it, or its chat went away: no longer offered. True
    when this call took it."""
    return _left.pop(thread_id, None) is not None


def _created_epoch(value: Any) -> float:
    from datetime import datetime

    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


def _open_effects(thread_id: str, since: float) -> list[str]:
    """The tools of this turn whose receipt has no result (effect unknown)."""
    from kazma_core.agent.effect_journal import _EffectJournal
    from kazma_core.paths import data_dir

    unknown = []
    for row in _EffectJournal(data_dir() / "tool_effects.db").inspect(thread_id):
        if float(row.get("started_at") or 0) < since - 1:
            continue
        if row.get("state") != "completed" or row.get("result_uncertain"):
            unknown.append(str(row.get("tool") or "a tool"))
    return unknown


async def _driven_now(thread_id: str) -> bool:
    """A turn drives *thread_id* now (``task_liveness.task_is_driven``): it
    was not cut by the restart. A receipt of its call still running reads
    ``started``, and was parked as an unknown outcome (the run-2 review)."""
    from kazma_core.agent.task_liveness import task_is_driven

    if await asyncio.to_thread(task_is_driven, thread_id):
        logger.info("[turn_resume] thread=%s has a turn running now: the start pass leaves it", thread_id[:12])
        return True
    return False


def _last_user_text(messages: list[Any]) -> str:
    for msg in reversed(messages or []):
        if getattr(msg, "type", "") == "human":
            content = getattr(msg, "content", "")
            return content if isinstance(content, str) else ""
    return ""


def _chat_archived(thread_id: str) -> bool:
    """Whether the thread's chat is archived, with no other chat showing it.
    Read as the turn's asker in its own space (``whose_turn``, the binding a
    continued turn runs under; the start pass binds none). Blocking; a store
    that cannot answer is said and counts as not archived (as before)."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.spaces.scope import spaces_enforced

    from kazma_ui.hitl_answerers import as_the_asker, whose_turn
    from kazma_ui.session_manager import peek_session_manager

    manager = peek_session_manager()
    if manager is None:
        return False
    try:
        with as_the_asker(whose_turn(thread_id) if spaces_enforced() else None):
            return _archived_in(manager, thread_id)
    except (*store_errors(), LookupError):
        logger.warning("[turn_resume] whether thread=%s's chat is archived cannot be read", thread_id[:12],
                       exc_info=True)
        return False


def _archived_in(manager: Any, thread_id: str) -> bool:
    row = manager.get_by_thread_id(thread_id)
    return bool(row is not None and row.archived
                and not manager.another_chat_on(thread_id, row.session_id, showing=True))


def _runnable(snapshot: Any, values: dict[str, Any], task_id: str = "") -> bool:
    """An unfinished turn, with the expected plan when the checkpoint names one."""
    from kazma_core.agent.turn_tasks import KEY, live_this_turn

    if not values or not getattr(snapshot, "next", None) or values.get("turn_failed"):
        return False
    if values.get("task_status") == "abandoned":
        return False
    if any(getattr(task, "interrupts", None) for task in getattr(snapshot, "tasks", ()) or ()):
        return False
    return not task_id or not values.get(KEY) or task_id in live_this_turn(values)


_READ_ERRORS = (OSError, LookupError, RuntimeError, ValueError, sqlite3.Error, NotReadableError)


async def _read_for_restart(graph: Any, tid: str, deferred: set[str] | None) -> Any:
    try:
        return await graph.aget_state({"configurable": {"thread_id": tid, "checkpoint_ns": ""}})
    except _READ_ERRORS:
        logger.warning("[turn_resume] checkpoint unavailable for thread=%s", tid[:12])
        if deferred is not None:
            deferred.add(tid)
        return None


async def _find_cut_turns(checkpointer: Any, graph: Any, now: float | None = None, *,
                          archived: list[CutTurn] | None = None, deferred: set[str] | None = None,
                          only: set[str] | None = None, handled: set[str] | None = None) -> list[CutTurn]:
    """Every chat whose newest checkpoint, written in the last 30 minutes,
    stops half way through a turn with no approval waiting. Those of an
    archived chat are not among them: they go to *archived*, to be ended."""
    from kazma_core.checkpoint_retention import checkpoint_time

    now = time.time() if now is None else now
    # Every chat's newest checkpoint first, then each one read: a saver may
    # hold its connection while it lists (SQLite's does), so reading a state
    # inside the listing waits on the listing for good.
    recent: list[tuple[str, float]] = []
    seen: set[str] = set()
    with install_statements("every space's newest checkpoints, listed at a start"):
        async for tup in checkpointer.alist(None, limit=None):
            cfg = (getattr(tup, "config", None) or {}).get("configurable") or {}
            thread_id, ns = str(cfg.get("thread_id") or ""), str(cfg.get("checkpoint_ns") or "")
            if not thread_id or ns or thread_id in seen:
                continue
            seen.add(thread_id)
            at = checkpoint_time(cfg.get("checkpoint_id"))
            if at is None:
                continue
            if now - at > RESUME_WINDOW_S:
                break                     # newest first: everything after is older
            recent.append((thread_id, at))
    found: list[CutTurn] = []
    for thread_id, at in recent:
        if (only is not None and thread_id not in only) or (handled and thread_id in handled):
            continue
        if await _driven_now(thread_id):
            continue
        # The same protection as the runtime pass: the thread is marked as
        # read, and what was read is dropped if a turn started on it
        # meanwhile -- its own call's receipt reads "started" (task_liveness).
        from kazma_core.agent.task_liveness import watching

        with watching(thread_id) as still:
            if still is None:
                continue
            snapshot = await _read_for_restart(graph, thread_id, deferred)
            values = getattr(snapshot, "values", None) or {}
            if not _runnable(snapshot, values):
                continue
            archived_chat = await asyncio.to_thread(_chat_archived, thread_id)
            routing = values.get("_gateway") or {}
            platform = str(routing.get("platform") or "web").lower()
            unknown = await asyncio.to_thread(_open_effects, thread_id, _created_epoch(values.get("created_at")))
            if not still():
                logger.info("[turn_resume] thread=%s: a turn started while the start pass read it; it is left",
                            thread_id[:12])
                continue
        turn = CutTurn(thread_id=thread_id, at=at, next=tuple(snapshot.next), platform=platform,
                       target=str(routing.get("delivery_target") or ""),
                       user_text=_last_user_text(values.get("messages") or []), unknown=unknown,
                       turn_uid=str(values.get("turn_uid") or ""), started=_created_epoch(values.get("created_at")))
        if archived_chat:
            # An archived chat's turn is never resumed: it is ended, and said.
            logger.info("[turn_resume] thread=%s was cut off by a restart in an archived chat: it is not "
                        "continued; it ends, and its chat says why", thread_id[:12])
            if archived is not None:
                archived.append(turn)
            continue
        found.append(turn)
    return found


async def _end_archived_cut_turn(graph: Any, turn: CutTurn) -> bool:
    """End a cut turn of an archived chat as archiving it does
    (``chat_runs_end.end_chat_runs``, an archive): the abandonment marker,
    the chat's line saying why, the run recorded "The chat was archived".
    Read and written as the turn's asker in its own space. True when ended."""
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.spaces.identity import IdentityUnavailable
    from kazma_core.spaces.scope import spaces_enforced

    from kazma_ui.chat_runs_end import end_chat_runs
    from kazma_ui.hitl_answerers import as_the_asker, whose_turn
    from kazma_ui.session_manager import peek_session_manager

    def _read() -> tuple[Any, Any]:
        whose = whose_turn(turn.thread_id) if spaces_enforced() else None
        manager = peek_session_manager()
        with as_the_asker(whose):
            return whose, manager.get_by_thread_id(turn.thread_id) if manager is not None else None

    try:
        whose, held = await asyncio.to_thread(_read)
    except (*store_errors(), LookupError, IdentityUnavailable):
        logger.warning("[turn_resume] the archived chat of thread=%s cannot be read; its cut turn is left as "
                       "it is", turn.thread_id[:12], exc_info=True)
        return False
    _left[turn.thread_id] = turn          # the end takes it as the archive takes a cut turn
    with as_the_asker(whose):
        ended = await end_chat_runs(turn.thread_id, reason="chat_archived",
                                    session_id=str(getattr(held, "session_id", "") or ""),
                                    title=str(getattr(held, "title", "") or ""), graph=graph, waiting_only=True)
    return ended.recorded


#: The words of a turn whose asker may no longer act in its space
#: (:func:`_whose_turn_goes_on`); :func:`_asker_gone` knows them.
_LEFT_WORDS = "The person who started this turn is no longer in its space, so it does not go on."


def _asker_gone(refusal: str) -> bool:
    """Whether :func:`_whose_turn_goes_on`'s *refusal* says the asker may no
    longer act in the turn's space (not that who it is cannot be read)."""
    return "no longer in its space" in str(refusal or "")


async def _whose_turn_goes_on(thread_id: str) -> tuple[Any, str]:
    """``(whose, "")`` for a cut turn that may go on as its asker.

    ``(whose, words)`` when the asker may no longer act in the space --
    taken out, gone, disabled, deleted, or the space being erased
    (``identity.asker_left``, the one rule): the caller stops the task,
    still bound to that space. ``(None, words)`` when who it is cannot be
    read: the caller writes nothing unbound. ``(None, "")`` while the
    install does not enforce Spaces (nothing is read or bound)."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return None, ""
    import sqlite3

    from kazma_core.spaces.identity import IdentityUnavailable, asker_left

    from kazma_ui.hitl_answerers import whose_turn

    def _read() -> tuple[Any, bool]:
        whose = whose_turn(thread_id)
        return whose, asker_left(whose.space_id, whose.asker)

    try:
        whose, left = await asyncio.to_thread(_read)
    except (sqlite3.Error, OSError, IdentityUnavailable):
        logger.warning("[turn_resume] whose turn thread=%s is cannot be read; not continued",
                       thread_id[:12], exc_info=True)
        return None, "Whose turn this is cannot be read right now; try again."
    if left:
        return whose, _LEFT_WORDS
    return whose, ""


async def _stop_task_of_one_who_left(thread_id: str, whose: Any, led: Any) -> None:
    """Stop the long task of an asker who may no longer act in its space, as
    their departure ends it (``spaces.departure_ends``): ``asker_left``, its
    research, swarm and crawl children cancelled, its open approvals
    settled, bound to the task's space as that person. It is never parked,
    asked about, re-attached or continued (2026-12: a started effect was
    parked first, and its question sent to the chat of the person who had
    left; a task waiting on its person waited for good). A tool whose
    effect is unknown is said here, since nobody is asked about it."""
    import sqlite3

    from kazma_core.agent.task_stop import stop_task_and_children
    from kazma_core.spaces.departure_ends import REASON

    from kazma_ui.hitl_answerers import as_the_asker

    with as_the_asker(whose):
        result = await stop_task_and_children(thread_id, reason=REASON)
    if not result.get("stopped"):
        logger.warning("[turn_resume] the task of thread=%s, whose asker may no longer act in its space, "
                       "could not be stopped", thread_id[:12])
        return
    since = float(getattr(led, "task_created_at", 0.0) or 0.0)
    unknown: list[str] = []
    if since:
        try:
            unknown = await asyncio.to_thread(_open_effects, thread_id, since)
        except (sqlite3.Error, OSError):
            logger.warning("[turn_resume] the receipts of thread=%s cannot be read", thread_id[:12], exc_info=True)
    logger.warning("[turn_resume] the task of thread=%s was stopped at start: its asker may no longer act in "
                   "its space (%d child run(s) cancelled)%s", thread_id[:12],
                   len(result.get("children_cancelled") or ()),
                   f"; the effect of {', '.join(unknown)} is unknown and nobody is asked" if unknown else "")


async def continue_turn(graph: Any, turn: CutTurn, *, drive: Any = None) -> tuple[bool, str]:
    """Continue *turn* from its checkpoint. ``(started, words)``. *drive* runs
    a web turn into its journal (``_drive_graph_to_journal`` by default)."""
    from kazma_core.agent.effect_journal import resumed_cut_turn

    from kazma_ui.active_turns import register_turn, running_turns

    if turn.thread_id in running_turns():
        return False, "The turn is already running."
    closed = await _closed_if_forgotten(graph, turn)
    if closed:
        return False, _forget_words(closed, turn)
    config = {"configurable": {"thread_id": turn.thread_id, "checkpoint_ns": ""}}
    # Its calls ask again, under the receipts' write lock, whether the chat
    # was forgotten since: a forget after the check above never lets a replay
    # send again (the review-7 finding L1).
    resumed = resumed_cut_turn(turn.thread_id, since=turn.started or turn.at, turn_uid=turn.turn_uid)
    if turn.platform in _CHAT_APPS:
        if _continuer is None or not turn.target.startswith(f"{turn.platform}:"):
            return False, "The chat app this turn belongs to is not connected."
        # A chat app's turn goes on as its asker too (the S2-05 second
        # review: it ran unbound, as the chat's opener or no one).
        whose, refusal = await _whose_turn_goes_on(turn.thread_id)
        if refusal:
            return False, refusal
        from kazma_ui.hitl_answerers import as_the_asker

        with as_the_asker(whose), resumed:
            task = asyncio.create_task(_continuer(thread_id=turn.thread_id, resume_config=config,
                                                  platform=turn.platform, target_id=turn.target,
                                                  user_text=turn.user_text))
    else:
        from kazma_ui.reply_sink import resolve_reply_turn
        from kazma_ui.session_manager import get_session_manager
        if drive is None:
            from kazma_ui.sse_chat._streaming import _drive_graph_to_journal as drive

        # The turn goes on as its asker (Spaces S2-05 review), whoever pressed
        # Continue or none (the start pass): unbound, it ran as the chat's
        # opener. A turn whose asker left its space does not go on.
        whose, refusal = await _whose_turn_goes_on(turn.thread_id)
        if refusal:
            return False, refusal
        from kazma_ui.hitl_answerers import as_the_asker

        # The chat's own store is read in the asker's scope too: the start
        # pass binds nothing, and the chat store is each space's.
        with as_the_asker(whose):
            session = await asyncio.to_thread(lambda: get_session_manager().get_by_thread_id(turn.thread_id))
            session_id = getattr(session, "session_id", "") or ""
            reply_turn = await asyncio.to_thread(resolve_reply_turn, turn.thread_id, session_id)
            with resumed:
                task = asyncio.create_task(drive(graph, None, config, thread_id=turn.thread_id,
                                                 session_id=session_id, reply_turn_id=reply_turn))
    register_turn(turn.thread_id, task)
    _left.pop(turn.thread_id, None)
    logger.warning("[turn_resume] continuing thread=%s (%s) cut off by a restart", turn.thread_id[:12],
                   turn.platform)
    return True, "The turn continues."


async def _reattach_and_continue(
    graph: Any,
    turn: CutTurn,
    children: list[dict[str, Any]],
    *,
    drive: Any = None,
) -> None:
    """Wait on active child runs via ``wait_for_child_run_impl``, then continue *turn*.

    The waits and the ledger read run as the turn's asker in the asker's
    space (Spaces S2-05, the 3a-3f takeover review): at a start nothing is
    bound, and with Spaces enforced an unbound read sees nothing. A turn
    whose asker left its space is not re-attached.

    The task is held as driven while this waits (``task_liveness.driving``):
    a message that comes meanwhile steers it, and is read when the turn goes
    on, instead of a new turn ending a task about to continue."""
    from kazma_core.agent.child_run_tool import wait_for_child_run_impl
    from kazma_core.agent.task_ledger import get_ledger_store
    from kazma_core.agent.task_liveness import driving
    from kazma_core.safety.hitl import _current_thread_id

    from kazma_ui.hitl_answerers import as_the_asker

    whose, refusal = await _whose_turn_goes_on(turn.thread_id)
    if refusal:
        logger.warning("[turn_resume] not re-attached thread=%s: %s", turn.thread_id[:12], refusal)
        return
    from kazma_core.agent.tool_loop_breaker import STILL_RUNNING_PREFIX

    tok = _current_thread_id.set(turn.thread_id)
    try:
        with driving(turn.thread_id):
            with as_the_asker(whose):
                store = get_ledger_store()
                opened = await asyncio.to_thread(store.active_for, turn.thread_id)
                recorded_sg = None if opened is None else int(opened.stop_gen or 0)
                for child in children:
                    kind = str(child.get("kind") or "").strip().lower()
                    cid = str(child.get("id") or "").strip()
                    if not kind or not cid:
                        continue
                    # Each wait is bounded (600 s). A still-running result is not
                    # the end: keep waiting until the child is terminal or stop_gen
                    # moves. One timeout used to fall through into the graph while
                    # the child kept running (the 3a-3f review).
                    while True:
                        try:
                            result = await wait_for_child_run_impl(kind, cid, timeout_s=600.0)
                        except (RuntimeError, ValueError, OSError, LookupError):
                            logger.warning(
                                "[turn_resume] re-attach wait failed for %s:%s on thread=%s",
                                kind,
                                cid,
                                turn.thread_id[:12],
                                exc_info=True,
                            )
                            return
                        if not (isinstance(result, str) and result.startswith(STILL_RUNNING_PREFIX)):
                            break
                        led = await asyncio.to_thread(store.active_for, turn.thread_id)
                        if led is None or int(led.stop_gen or 0) != recorded_sg:
                            return
                led = await asyncio.to_thread(store.active_for, turn.thread_id)
            if led is None or led.task_state != "running" or int(led.stop_gen or 0) != recorded_sg:
                return
            await continue_turn(graph, turn, drive=drive)
    finally:
        _current_thread_id.reset(tok)


def _awaiting_adapter(turn: CutTurn, deferred: set[str] | None) -> bool:
    """Keep the checkpoint and its original target until the gateway registers."""
    if turn.platform not in _CHAT_APPS or _continuer is not None:
        return False
    if not turn.target.startswith(f"{turn.platform}:"):
        return False
    if deferred is not None:
        deferred.add(turn.thread_id)
    return True


async def _continue_running_task(
    graph: Any,
    store: Any,
    led: Any,
    tid: str,
    whose: Any,
    refusal: str,
    identity_unread: bool,
    values: dict[str, Any],
    snapshot: Any,
    drive: Any,
    deferred: set[str] | None,
) -> int:
    """Park an uncertain effect, or continue the task.

    Returns 1 when the task was continued. An unknown effect is parked and
    not continued. A task whose asker may no longer act never comes here:
    :func:`_resume_runtime_tasks` stops it first.
    """
    from kazma_core.agent.task_parking import _park_task_effect_uncertain
    from kazma_core.background import spawn_background

    from kazma_ui.hitl_answerers import as_the_asker

    # Check effect journal FIRST: any 'started' receipt -> park effect_uncertain, never re-run.
    # The thread is marked as read (task_liveness.unless_driven), never under
    # a lock every turn start takes: the receipts are read, and the park is
    # written only if no turn started on the thread since, inside the plan's
    # write. A turn that starts meanwhile is not parked on its own call's
    # receipt, and one that started before is left.
    since = float(led.task_created_at or 0.0) or _created_epoch(values.get("created_at"))
    # A task whose chat or turn was forgotten since it started is closed --
    # never parked, asked about in its chat, re-attached or continued: the
    # forget took the receipts that answer a replay of what it sent (the
    # review-7 finding L1, as the legacy pass and Continue close a cut turn).
    # One that cannot be read is left as it is, never continued on a guess.
    probe = CutTurn(thread_id=tid, at=float(led.updated_at or time.time()), next=(),
                    turn_uid=str(values.get("turn_uid") or ""), started=since)
    if await _closed_if_forgotten(graph, probe):
        return 0

    asker = whose if not identity_unread else None

    def _read_and_park(still: Any) -> tuple[list[str], Any, str] | None:
        # Read and written as the asker, in its own thread too (the context
        # follows to_thread; said here, where the write is).
        with as_the_asker(asker):
            found = _open_effects(tid, since)
            if not still():
                return None                  # its own turn's receipts, perhaps
            if not found or identity_unread:
                return found, None, ""
            held, asked = _park_task_effect_uncertain(tid, found[0], tool_name=found[0], unless=still)
            if held is None and not still():
                return None
            return found, held, asked

    from kazma_core.agent.task_liveness import unless_driven

    with as_the_asker(whose if not identity_unread else None):
        decided = await asyncio.to_thread(unless_driven, tid, _read_and_park)
    if decided is None:
        logger.info("[turn_resume] thread=%s: a turn started while the start pass read it; it is left",
                    tid[:12])
        return 0
    unknown, parked, question = decided
    origin = led.origin if isinstance(led.origin, dict) else {}
    routing = values.get("_gateway") or {}
    platform = str(origin.get("platform") or routing.get("platform") or "web").lower()
    target = str(routing.get("delivery_target") or "")
    if not target and platform in _CHAT_APPS and origin.get("chat"):
        chat_val = str(origin.get("chat"))
        target = chat_val if chat_val.startswith(f"{platform}:") else f"{platform}:{chat_val}"

    turn = CutTurn(
        thread_id=tid,
        at=float(led.updated_at or time.time()),
        next=tuple(getattr(snapshot, "next", ()) or ()),
        platform=platform,
        target=target,
        user_text=_last_user_text(values.get("messages") or []) or (led.goal or "")[:200],
        unknown=unknown,
        turn_uid=str(values.get("turn_uid") or ""),
        started=since,
    )
    if unknown:
        # The question goes to the origin chat once (the 3a-3f review: it
        # was built and dropped, so nobody was ever asked).
        if parked is not None and question:
            from kazma_core.agent.task_parking import notify_origin

            await notify_origin(parked, question)
        _left[tid] = turn
        logger.warning(
            "[turn_resume] runtime task thread=%s has uncertain effect (%s); parked without retry",
            tid[:12],
            ", ".join(unknown),
        )
        return 0

    # An asker who cannot be read is left untouched (one who may no longer
    # act was stopped before this).
    if refusal or _awaiting_adapter(turn, deferred):
        return 0

    from kazma_core.agent.task_ledger import live_child_runs

    active_children = live_child_runs(led.child_runs)
    if active_children:
        spawn_background(
            _reattach_and_continue(graph, turn, active_children, drive=drive),
            name=f"reattach-{tid[:12]}",
        )
        return 1
    started, _ = await continue_turn(graph, turn, drive=drive)
    return int(bool(started))


async def _resume_runtime_tasks(
    graph: Any,
    *,
    already_seen: set[str],
    drive: Any = None,
    handled: set[str] | None = None,
    deferred: set[str] | None = None,
    only: set[str] | None = None,
) -> int:
    """Resume ``running`` runtime ledger tasks after a restart (Spec §12).

    - An asker who may no longer act in the task's space -- taken out, gone,
      disabled, deleted, the space being erased -- has the task stopped
      ``asker_left`` first, whatever else it is, running or waiting on them,
      with its children (:func:`_stop_task_of_one_who_left`). A departure is
      heard in memory only (``spaces.departures``), so a restart is where
      what it missed is ended; never parked, asked or continued (2026-12).
    - No 30-minute window: the task's own ``budget.max_active_s`` applies.
    - Any ``started`` receipt in ``tool_effects.db`` parks the task with
      ``effect_uncertain`` and NEVER re-runs it (§30 G).
    - Runs as the asker in the asker's space (no fallback to owner).
    - Active ``child_runs`` re-attach through ``wait_for_child_run_impl``.
    - A task waiting on its person (an approval, an unknown outcome) waits.
    - Every thread this pass acts on is added to *handled*, so the legacy
      cut-turn pass never offers Continue for it (the 3a-3f review: a restart
      inside 30 minutes made the legacy pass take the thread first, and a
      ``started`` receipt was never parked).
    """
    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    if not await asyncio.to_thread(task_runtime_enabled):
        return 0

    from kazma_core.agent.task_ledger import get_ledger_store

    from kazma_ui.hitl_answerers import as_the_asker

    store = get_ledger_store()
    with install_statements("every space's long tasks, listed at a start"):
        open_tasks = await asyncio.to_thread(store.list_runtime_tasks, states=("running", "waiting"), limit=None)

    continued = 0
    for led in open_tasks:
        tid = led.thread_id
        if not tid or tid in already_seen or (only is not None and tid not in only):
            continue
        # Every ledger read and write below is the asker's. The boot listing
        # above stays cross-space on purpose. An asker who cannot be read is
        # not written with nothing bound.
        whose, refusal = await _whose_turn_goes_on(tid)
        if _asker_gone(refusal):
            # Still named (``whose``): stopped bound to the task's space.
            if handled is not None:
                handled.add(tid)
            await _stop_task_of_one_who_left(tid, whose, led)
            continue
        if led.task_state != "running":
            if handled is not None:
                handled.add(tid)  # the legacy scan must not bypass a person's decision
            continue                      # waits for its own person's answer
        if await _driven_now(tid):
            if handled is not None:
                handled.add(tid)  # nor does the legacy pass take it
            continue
        identity_unread = bool(refusal)
        # Check active-time budget (no 30-minute window for runtime tasks).
        max_active_s = float((led.budget or {}).get("max_active_s") or 0)
        spent_active_s = float((led.spend or {}).get("active_s") or 0)
        if max_active_s > 0 and spent_active_s >= max_active_s:
            if handled is not None:
                handled.add(tid)
            if not identity_unread:
                with as_the_asker(whose):
                    await asyncio.to_thread(store.set_stopped, tid, "budget", stop_gen=int(led.stop_gen or 0))
            continue

        snapshot = await _read_for_restart(graph, tid, deferred)
        values = getattr(snapshot, "values", None) or {}
        if handled is not None:
            handled.add(tid)
        if not _runnable(snapshot, values, led.task_id):
            continue

        continued += await _continue_running_task(
            graph, store, led, tid, whose, refusal, identity_unread, values, snapshot, drive, deferred,
        )
    return continued


async def resume_cut_turns(graph_getter: Any, checkpointer_getter: Any, *, delay_s: float = START_DELAY_S) -> int:
    """At start: continue the safe cut turns, leave the rest to the owner.
    Returns how many were continued."""
    from kazma_core.shutdown import sleep_or_shutdown

    total = 0
    only: set[str] | None = None
    for _ in range(_MAX_START_PASSES):
        if await sleep_or_shutdown(delay_s):
            break
        delay_s = START_DELAY_S
        try:
            graph, checkpointer = graph_getter(), checkpointer_getter()
        except _READ_ERRORS:
            logger.warning("[turn_resume] checkpoint service is not ready")
            continue
        if graph is None or checkpointer is None:
            continue
        deferred: set[str] = set()
        total += await _resume_pass(graph, checkpointer, only, deferred)
        if not deferred:
            break
        only = deferred
    else:
        logger.warning("[turn_resume] startup retry limit reached after %d passes (%s). "
                       "Automatic recovery has ended. Checkpoints remain available.",
                       _MAX_START_PASSES, f"{len(only)} deferred chats" if only else "service unavailable")
    return total


async def _resume_pass(graph: Any, checkpointer: Any, only: set[str] | None, deferred: set[str]) -> int:
    """Retry just unread threads, checking ownership and receipts on every pass."""
    continued = 0
    archived: list[CutTurn] = []
    # Runtime tasks first: their pass parks a started receipt and never offers
    # Continue; the legacy pass below leaves every thread it took alone.
    runtime_handled: set[str] = set()
    continued += await _resume_runtime_tasks(graph, already_seen=set(), handled=runtime_handled,
                                              only=only, deferred=deferred)
    for turn in await _find_cut_turns(checkpointer, graph, archived=archived, only=only,
                                      handled=runtime_handled, deferred=deferred):
        if turn.thread_id in runtime_handled:
            continue
        if turn.safe:
            if _awaiting_adapter(turn, deferred):
                continue
            started, words = await continue_turn(graph, turn)
            continued += started
            if not started:
                logger.info("[turn_resume] thread=%s, cut off by a restart, is not continued: %s",
                            turn.thread_id[:12], words)
                if words == _forget_words(_FORGET_UNREAD, turn):
                    _left[turn.thread_id] = turn  # the person's Continue asks again
        else:
            if await _closed_if_forgotten(graph, turn) == _FORGOTTEN:
                continue  # forgotten since: closed, never offered
            _left[turn.thread_id] = turn
            logger.warning("[turn_resume] thread=%s was cut off by a restart while %s ran; its effect is "
                           "unknown, so it waits for the owner (Continue or Close)",
                           turn.thread_id[:12], ", ".join(turn.unknown))
    for turn in archived:
        if turn.thread_id in runtime_handled:
            continue
        await _end_archived_cut_turn(graph, turn)
    return continued
