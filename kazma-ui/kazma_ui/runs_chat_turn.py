"""Chat turns as runs (web, Telegram, Discord, Slack, voice).

Sources of truth: the turn registry (``active_turns``: what is running, on
every transport), the open reply turns (``reply_sink``) and the turn's
checkpoint. Progress is the graph's own heartbeat: every supervisor and tool
step stamps it (``supervisor_watchdog.record_heartbeat``), so a turn whose
model call or tool hangs stops stamping.

A turn that is open with nothing running it and no approval waiting is the
turn-liveness invariant's case (``turn_liveness``): its owner is gone. This
adapter reports it so the run supervisor pages it, with a Close button --
the healing the liveness watchdog keeps switched off by default, here decided
by a person. A turn waiting for an approval is waiting on a human: its card
is the action, and it is never "stalled".

Cancel is the web chat's Abort (``turn_abort.abort_turn``); Close is the
watchdog's heal (``reply_sink.close_reply_turn``). The chat's address comes
from the checkpoint's routing block, only when an incident needs it
(:meth:`origin_for`): never from the session store, whose rows expire.

A turn its chat's going away ended (deleted, archived, cleared, moved, its
space erased: ``chat_runs_end``) is recorded here (:func:`record_ended`) and
listed cancelled for the registry's window, with why (``ended_reason``, the
catalog's words): never "nothing is running it" (live 2026-11-27, a chat
deleted while its turn waited on an approval paged that as an incident).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kazma_core.runs.contract import ActionResult, Run, RunState
from kazma_core.spaces.scope import OWNER_SPACE_ID

__all__ = ["ADAPTER", "record_ended", "set_graph_getter"]

logger = logging.getLogger(__name__)

_graph_getter: Callable[[], Any] | None = None

#: thread_id -> when this adapter first saw the turn open with nothing running it.
_abandoned_since: dict[str, float] = {}


@dataclass(frozen=True)
class _EndedTurn:
    """A chat turn its chat's going away ended (``chat_runs_end``)."""

    at: float
    reason: str
    title: str = ""
    space: str = ""
    asker: str = ""
    #: What became of the approval it waited on (``hitl_gates.CHAT_GONE_FATES``).
    approval: str = ""
    #: That approval's call and what it acted on (``unknown_outcome.step_target``).
    tool: str = ""
    target: str = ""


#: thread_id -> the turn its chat's going away ended, newest last. Memory,
#: like the turn registry and the open reply turns it stands in for; bounded.
_ended: OrderedDict[str, _EndedTurn] = OrderedDict()
_ENDED_KEPT = 1000
_ended_lock = threading.Lock()


def record_ended(thread_id: str, *, reason: str, title: str = "", space: str = "", asker: str = "",
                 at: float | None = None, approval: str = "", tool: str = "", target: str = "") -> None:
    """The turn of *thread_id* ended because its chat went away (*reason*, a
    ``chat_runs_end.REASONS`` code): listed cancelled, with why and what
    became of the approval it waited on (*approval*, a
    ``hitl_gates.CHAT_GONE_FATES`` code; its call *tool* on *target*), from
    now on for the registry's window. From any thread."""
    if not thread_id:
        return
    with _ended_lock:
        _ended[thread_id] = _EndedTurn(at=time.time() if at is None else at, reason=reason,
                                      title=" ".join(str(title or "").split())[:90], space=space, asker=asker,
                                      approval=approval, tool=tool, target=target)
        _ended.move_to_end(thread_id)
        while len(_ended) > _ENDED_KEPT:
            _ended.popitem(last=False)
    _abandoned_since.pop(thread_id, None)


def _ended_turns() -> dict[str, _EndedTurn]:
    """The ended turns on record (a copy)."""
    with _ended_lock:
        return dict(_ended)


def set_graph_getter(getter: Callable[[], Any]) -> None:
    """The live compiled graph (app startup), for Cancel and the chat address."""
    global _graph_getter
    _graph_getter = getter


def _graph() -> Any:
    return _graph_getter() if _graph_getter is not None else None


def _home(thread_id: str) -> tuple[str, str]:
    """(space, opener) of a thread from its record; ("", "") for a thread
    from before Spaces. Blocking."""
    from kazma_core.spaces.threads import record_of

    record = record_of(thread_id)
    return (record.space_id, record.opener) if record is not None else ("", "")


def _acting(space: str) -> str:
    from kazma_core.spaces.identity import acting_account

    return acting_account(space or OWNER_SPACE_ID)


def _mono_now() -> float:
    return time.monotonic()


class _ChatTurnAdapter:
    STATE_MAP: dict[str, str] = {
        "running": RunState.RUNNING,
        "awaiting_approval": RunState.WAITING_HUMAN,
        "abandoned": RunState.RUNNING,
        # Cut off by a restart while a tool whose effect is unknown ran
        # (turn_resume, resilience plan C1): it waits for the owner.
        "cut": RunState.RUNNING,
        # Ended because its chat went away (record_ended, chat_runs_end).
        "ended": RunState.CANCELLED,
    }

    async def list_runs(self, now: float, *, window_s: float) -> list[Run]:
        from kazma_core.agent.supervisor_watchdog import get_heartbeat, get_heartbeat_phase

        from kazma_ui.active_turns import running_turns
        from kazma_ui.reply_sink import open_turns_snapshot
        from kazma_ui.turn_resume import cut_turns

        running = running_turns()
        open_turns = open_turns_snapshot()
        mono_now = _mono_now()
        beats = {tid: get_heartbeat(tid) for tid in set(running) | set(open_turns)}
        phases = {tid: get_heartbeat_phase(tid) for tid in set(running) | set(open_turns)}
        idle = [tid for tid in open_turns if tid not in running]
        cut = cut_turns()
        waiting, titles, homes = await asyncio.to_thread(
            self._read, idle, list(set(running) | set(open_turns) | set(cut)))
        for gone in set(_abandoned_since) - set(idle):
            _abandoned_since.pop(gone, None)

        runs: list[Run] = []
        for tid in sorted(set(running) | set(open_turns)):
            beat = beats.get(tid)
            beat_at = now - (mono_now - beat) if beat is not None else None
            if tid in running:
                native = "running"
                started = running[tid]
                progress_at = max(started, beat_at or 0.0)
                owner: bool | None = True
            elif tid in waiting:
                native = "awaiting_approval"
                started = beat_at or now
                progress_at = beat_at
                owner = None
                _abandoned_since.pop(tid, None)
            else:
                native = "abandoned"
                started = _abandoned_since.setdefault(tid, now)
                progress_at = started
                owner = False
            runs.append(Run(
                run_id=f"chat_turn:{tid}", kind="chat_turn", native_id=tid,
                title=titles.get(tid) or tid[:12], state=RunState(self.STATE_MAP[native]),
                native_state=native, started_at=started, progress_at=progress_at,
                progress_note=phases.get(tid, "") if native == "running" else "", owner_alive=owner,
                version=str(open_turns.get(tid, "")),
                actions=("cancel",) if native == "running" else (("close",) if native == "abandoned" else ()),
                link="/chat", space=homes.get(tid, ("", ""))[0], asker=homes.get(tid, ("", ""))[1],
            ))
        listed = {run.native_id for run in runs}
        for tid, turn in cut.items():
            if tid in listed:
                continue
            runs.append(Run(
                run_id=f"chat_turn:{tid}", kind="chat_turn", native_id=tid,
                title=titles.get(tid) or tid[:12], state=RunState(self.STATE_MAP["cut"]),
                native_state="cut", started_at=turn.at, progress_at=turn.at,
                progress_note=f"cut off by a restart while {', '.join(turn.unknown)} ran; its effect is unknown",
                owner_alive=False, version=str(int(turn.at)),
                actions=("continue", "close"), link="/chat",
                space=homes.get(tid, ("", ""))[0], asker=homes.get(tid, ("", ""))[1],
            ))
            listed.add(tid)
        for tid, end in _ended_turns().items():
            if tid in listed:
                # The thread runs again (a chat app's chat after /reset): what
                # runs now is its run, and the ended one is history.
                with _ended_lock:
                    if _ended.get(tid) is end:
                        del _ended[tid]
                continue
            if now - end.at > window_s:
                continue
            runs.append(Run(
                run_id=f"chat_turn:{tid}", kind="chat_turn", native_id=tid,
                title=end.title or tid[:12], state=RunState(self.STATE_MAP["ended"]),
                native_state="ended", started_at=end.at, progress_at=end.at, ended_at=end.at,
                version=f"ended:{int(end.at)}", link="/chat", ended_reason=end.reason, ended_gate=end.approval,
                ended_tool=end.tool, ended_target=end.target,
                space=end.space, asker=end.asker,
            ))
        return runs

    @staticmethod
    def _read(idle: list[str], threads: list[str]) -> tuple[set[str], dict[str, str], dict[str, tuple[str, str]]]:
        """(threads waiting on an approval, chat titles, each thread's space
        and opener): store reads, in a thread.

        A thread's space and opener are its record's (Spaces S1-21); a thread
        with none is from before Spaces, the owner's (N19). Its title is read
        inside its own space: once Spaces is enforced the chat store answers
        only for the space bound (S1-08), and this read runs for every space."""
        from kazma_core.spaces.scope import bind_scope, spaces_enforced

        from kazma_ui.turn_liveness import _is_awaiting_human

        waiting = {tid for tid in idle if _is_awaiting_human(tid)}
        homes = {tid: _home(tid) for tid in threads}
        titles: dict[str, str] = {}
        try:
            from kazma_ui.session_manager import peek_session_manager

            manager = peek_session_manager()
        except ImportError:
            manager = None
        if manager is not None:
            for tid in threads:
                if spaces_enforced():
                    space, opener = homes[tid]
                    with bind_scope(space or OWNER_SPACE_ID, opener or _acting(space)):
                        session = manager.get_by_thread_id(tid)
                else:
                    session = manager.get_by_thread_id(tid)
                title = getattr(session, "title", "") if session is not None else ""
                if title:
                    titles[tid] = " ".join(str(title).split())[:90]
        return waiting, titles, homes

    async def origin_for(self, native_id: str) -> dict[str, str]:
        """The chat's address from its checkpoint (``_gateway``), or ``{}``."""
        graph = _graph()
        if graph is None:
            return {}
        from kazma_core.runs.adapters._common import origin_from

        snapshot = await graph.aget_state({"configurable": {"thread_id": native_id, "checkpoint_ns": ""}})
        routing = (getattr(snapshot, "values", None) or {}).get("_gateway") or {}
        return origin_from(routing.get("delivery_target"), native_id)

    async def act(self, native_id: str, action: str, *, actor: str) -> ActionResult:
        if action == "continue":
            from kazma_ui.turn_resume import continue_turn, cut_turns

            cut = cut_turns().get(native_id)
            graph = _graph()
            if cut is None or graph is None:
                return ActionResult(False, "not_cut", "This turn is no longer waiting to continue.")
            started, words = await continue_turn(graph, cut)
            return ActionResult(started, "continued" if started else "not_continued", words)
        if action == "cancel":
            graph = _graph()
            if graph is None:
                return ActionResult(False, "graph_unavailable", "The agent is not ready.")
            from kazma_ui.turn_abort import abort_turn

            outcome = await abort_turn(native_id, graph)
            return ActionResult(bool(outcome.get("ok")), "aborted" if outcome.get("ok") else "abort_failed",
                                "The turn was stopped." if outcome.get("ok") else str(outcome.get("warning") or ""))
        if action == "close":
            from kazma_ui.reply_sink import close_reply_turn
            from kazma_ui.turn_resume import forget_cut_turn

            forget_cut_turn(native_id)
            await asyncio.to_thread(close_reply_turn, native_id)
            _abandoned_since.pop(native_id, None)
            logger.warning("[runs] closed an abandoned chat turn thread=%s", native_id[:12])
            return ActionResult(True, "closed", "The turn was closed; the chat can go on.")
        return ActionResult(False, "not_offered", f"Chat turns do not take {action}.")


ADAPTER = _ChatTurnAdapter()
