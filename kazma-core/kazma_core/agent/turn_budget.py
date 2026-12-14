"""A turn's wall-clock budget: one rule for every surface.

Until 2026-10-15 the chat apps, the CLI and reminders (``agent/turn.py``'s
``run_agent_turn``) honoured ``KAZMA_TURN_TIMEOUT_SECONDS`` while the web chat
(``kazma_ui.sse_chat``) had no wall-clock budget at all, the standalone agent
runner read the same variable with a default of its own (600 s), and the
resume after an approval was unbounded everywhere (full audit 2026-09-30).
Now every graph run goes through :func:`turn_segment_budget`, which asks
:func:`resolve_turn_budget`; nothing else reads the variable or the setting
(``tests/test_turn_budget.py``).

**The rule.** :func:`resolve_turn_budget` answers, for one thread:

* a running or waiting runtime task uses its own budget, including when
  created during this segment. A preset alone leaves the timer in force.
* else ``KAZMA_TURN_TIMEOUT_SECONDS`` when it is set (whole seconds; ``0``
  is no limit; a value that is not a whole number from 0 to 86400 is ignored
  with one warning);
* else the setting ``agent.turn_timeout_seconds`` (Settings -> System; ``0``
  is no limit);
* else no limit. The step budget (``recursion_limit``) and each tool's own
  timeout bound a turn, as they always did.

The non-stop envelope (``agent.nonstop``) adds no budget of its own: its
stall watchdog and recovery attempts run inside the segment's budget, so a
timed-out run is never resumed past it.

**What counts.** The budget bounds one *running segment* of a turn: from the
moment the graph starts -- a new message, or the resume after an approval --
until it answers, pauses for a person, or is stopped. Waiting for an approval
is never counted: the pause ends the segment and the resume starts a fresh
one, so a human who takes ten minutes to decide never times a turn out. A
runaway tool loop never pauses, so it is one segment, which is what the
budget is for.

**What happens.** The run is cancelled -- the task running the graph is
cancelled, as the web's Stop and ``/abort`` cancel it, so no graph keeps
running behind the reply -- and the segment ends honestly: the checkpoint
gets the reply :func:`_timed_out_text` as the turn's last assistant message
(``turn_failed``, ``error_message``, no step pending), so every reader --
``close_turn``, the history, the gateway's reply, the next turn -- sees the
same answer; the owner is paged once (ops alert ``turn.timed_out``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "EXPIRED_KEY",
    "MAX_TURN_TIMEOUT_SECONDS",
    "TURN_TIMEOUT_ENV",
    "TURN_TIMEOUT_KEY",
    "TurnBudget",
    "TurnSegment",
    "parse_turn_timeout",
    "resolve_turn_budget",
    "timed_out_reply",
    "turn_segment_budget",
    "turn_timeout_setting",
]

TURN_TIMEOUT_ENV = "KAZMA_TURN_TIMEOUT_SECONDS"
TURN_TIMEOUT_KEY = "agent.turn_timeout_seconds"
#: The longest limit the setting takes: a day.
MAX_TURN_TIMEOUT_SECONDS = 86_400
#: Carried by the state a cut segment hands back (never written to the
#: checkpoint: the schema does not declare it), so a caller that reads the
#: run's result can tell a timeout from an answer.
EXPIRED_KEY = "_turn_budget_expired"

_warned: set[str] = set()


@dataclass(frozen=True)
class TurnBudget:
    """How long a running segment of this turn may take, and who said so."""

    seconds: int
    #: ``env`` (``KAZMA_TURN_TIMEOUT_SECONDS``) or ``setting``
    #: (``agent.turn_timeout_seconds``).
    source: str


@dataclass
class TurnSegment:
    """What :func:`turn_segment_budget` knows about the segment it bounds."""

    budget: TurnBudget | None = None
    #: True when the budget ran out and the segment was cut.
    expired: bool = False
    #: The honest reply, when it was cut.
    text: str = ""
    #: The state the cut segment ends on (the checkpoint's, with the reply).
    state: dict[str, Any] = field(default_factory=dict)
    #: True when the turn was refused before it started: its space, or its
    #: person, ran its share of turns at once (Spaces S4-04). The caller runs
    #: no graph; ``expired`` is True too, and ``text`` / ``state`` hold the
    #: honest end, as for a cut segment.
    refused: bool = False


def parse_turn_timeout(value: Any) -> int | None:
    """*value* as whole seconds from 0 to a day, or ``None`` when it is not one."""
    if isinstance(value, bool):
        return None
    try:
        seconds = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return seconds if 0 <= seconds <= MAX_TURN_TIMEOUT_SECONDS else None


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key not in _warned:
        _warned.add(key)
        logger.warning(message, *args)


def _env_limit() -> int | None:
    """``KAZMA_TURN_TIMEOUT_SECONDS`` as whole seconds, or ``None`` when it is
    unset or not one (that is said once)."""
    raw = (os.environ.get(TURN_TIMEOUT_ENV) or "").strip()
    if not raw:
        return None
    seconds = parse_turn_timeout(raw)
    if seconds is None:
        _warn_once(
            f"env:{raw}",
            "[turn-budget] %s=%r is not a whole number of seconds from 0 to %d; ignored",
            TURN_TIMEOUT_ENV, raw, MAX_TURN_TIMEOUT_SECONDS,
        )
    return seconds


def turn_timeout_setting(config_store: Any = None) -> dict[str, Any]:
    """The configured limit and where it comes from (no thread: no ``/long``).

    ``seconds`` is 0 for no limit; ``source`` is ``env``, ``setting`` or
    ``default``. Settings -> System shows this; :func:`resolve_turn_budget`
    applies it. Reads the settings store (unless the environment decides):
    never on the event loop.
    """
    env = _env_limit()
    if env is not None:
        return {"seconds": env, "source": "env"}
    if config_store is None:
        from kazma_core.config_store import get_config_store

        config_store = get_config_store()
    raw = config_store.get(TURN_TIMEOUT_KEY)
    if raw is None or str(raw).strip() == "":
        return {"seconds": 0, "source": "default"}
    seconds = parse_turn_timeout(raw)
    if seconds is None:
        _warn_once(
            f"setting:{raw}",
            "[turn-budget] %s=%r is not a whole number of seconds from 0 to %d; ignored",
            TURN_TIMEOUT_KEY, raw, MAX_TURN_TIMEOUT_SECONDS,
        )
        return {"seconds": 0, "source": "default"}
    return {"seconds": seconds, "source": "setting"}


def resolve_turn_budget(thread_id: str | None = None) -> TurnBudget | None:
    """This turn's wall-clock budget, or ``None`` for no limit (module doc).

    The one answer for every surface. Never raises: a settings store it
    cannot read leaves the environment's limit alone in force. Reads the
    store, so async code calls it through ``asyncio.to_thread``.
    """
    try:
        if thread_id:
            from kazma_core.agent.task_ledger import turn_uses_task_budget

            if turn_uses_task_budget(str(thread_id)):
                return None
        current = turn_timeout_setting()
    except Exception:  # noqa: BLE001 -- an unreadable store must not stop a turn
        logger.warning(
            "[turn-budget] the settings store could not be read; only %s applies "
            "to this turn", TURN_TIMEOUT_ENV, exc_info=True,
        )
        current = {"seconds": _env_limit() or 0, "source": "env"}
    seconds = int(current.get("seconds") or 0)
    if seconds <= 0:
        return None
    return TurnBudget(seconds=seconds, source=str(current.get("source") or "setting"))


def _timed_out_text(budget: TurnBudget, asked: str | None = None) -> str:
    """The reply a cut turn gives, on every surface."""
    from kazma_core.language_lock import in_their_language
    from kazma_ui.i18n import t, t_plural

    def words(lang: str) -> str:
        where = (t("task.timeout_env", lang, variable=TURN_TIMEOUT_ENV)
                 if budget.source == "env" else t("task.timeout_settings", lang))
        duration = t_plural("task.turn_seconds", budget.seconds, lang)
        return t("task.turn_timed_out", lang, duration=duration, where=where)

    return words("en") if asked is None else in_their_language(asked, words("en"), words("ar"))


def timed_out_reply(state: Any) -> str:
    """The honest reply when *state* is what a cut segment handed back, else ``""``."""
    if not isinstance(state, dict) or not state.get(EXPIRED_KEY):
        return ""
    return str(state.get("error_message") or "")


def _report_turn_timeout(seconds: float, thread_id: str) -> None:
    """Page the owner: a turn hit its wall-clock budget (usually a runaway
    tool loop). The alert lived in the WebSocket graph client, which ran no
    turns, until 2026-09-30 (AUD-026); it sits beside the budget. ``alert``
    never raises."""
    try:
        from kazma_core.observability.ops_alerts import alert
    except ImportError:
        logger.warning("[turn-budget] ops alerts unavailable; turn.timed_out not sent")
        return
    alert(
        "turn.timed_out",
        f"A turn hit the {int(seconds)}s wall-clock limit and was cut off.",
        f"thread={str(thread_id or '')[:12]}. Usually a runaway tool loop.",
        severity="warn",
    )


def _thread_of(config: dict[str, Any] | None) -> str:
    try:
        return str(((config or {}).get("configurable") or {}).get("thread_id") or "")
    except (AttributeError, TypeError):
        return ""


def _user_turns(messages: list[Any]) -> int:
    return sum(1 for m in messages if isinstance(m, dict) and m.get("role") == "user")


async def _stored_values(graph: Any, config: dict[str, Any]) -> dict[str, Any]:
    snapshot = await graph.aget_state(config)
    values = getattr(snapshot, "values", None)
    return dict(values) if isinstance(values, dict) else {}


def _reply_messages(values: dict[str, Any], input_state: Any, text: str) -> list[Any]:
    """The turn's history, quiescent, with the honest reply at the end.

    The checkpoint is the base. A run cancelled before its first step was
    saved left the checkpoint without the question; the input then is (it
    holds the history the transport read plus the question). A tool call the
    cancelled run never answered is dropped (strict providers reject it).
    """
    from kazma_core.agent.graph_helpers import sanitize_tool_chains

    stored = sanitize_tool_chains(list(values.get("messages") or []))
    asked: list[Any] = []
    if isinstance(input_state, dict):
        asked = sanitize_tool_chains(list(input_state.get("messages") or []))
    base = asked if _user_turns(asked) > _user_turns(stored) else stored
    return [*base, {"role": "assistant", "content": text}]


def _reply_update(values: dict[str, Any], input_state: Any, text: str, *,
                  failed: bool = True) -> dict[str, Any]:
    """The checkpoint's honest end. *failed* False is a refusal, not a
    failure (a turn refused for its share, Spaces S4-04): recorded as the
    daily-limit refusal at iteration 0 is -- ``turn_failed`` False, so
    ``close_turn`` logs ``failed=no`` and the digest and the weekly report
    never count it as a turn that failed."""
    return {
        "messages": _reply_messages(values, input_state, text),
        "turn_failed": failed,
        "error_message": text if failed else "",
        "tool_calls_pending": [],
        "next_node": "end",
    }


async def _write_reply(graph: Any, config: dict[str, Any], thread_id: str,
                       update: dict[str, Any]) -> None:
    """Write the cut turn's end into the checkpoint, as its last step.

    Under the thread's checkpoint-mutation lock (TT-04), written as the
    ``respond`` node so the checkpoint has no next step.
    """
    try:
        from kazma_ui.thread_locks import thread_mutation

        lock = thread_mutation(thread_id)
    except ImportError:  # kazma_core alone: no other checkpoint rewriter runs
        lock = contextlib.nullcontext()
    async with lock:
        nodes = getattr(graph, "nodes", None) or {}
        if "respond" in nodes:
            await graph.aupdate_state(config, update, as_node="respond")
        else:
            await graph.aupdate_state(config, update)


async def write_turn_end(graph: Any, config: dict[str, Any], thread_id: str, text: str) -> dict[str, Any]:
    """End a paused or cut turn with *text* as its reply, in the checkpoint:
    the turn's history with nothing pending, *text* last, ``turn_failed``
    (no synthesis runs over it), written as the ``respond`` node so nothing
    resumes it. Returns the values written. Raises when the checkpoint cannot
    be read or written (the caller decides). Used for a turn that must not
    go on: one whose asker left its space (Spaces S2-05)."""
    values = await _stored_values(graph, config)
    update = _reply_update(values, None, text)
    await _write_reply(graph, config, thread_id, update)
    return {**values, **update}


async def _end_timed_out_segment(
    graph: Any,
    config: dict[str, Any],
    *,
    thread_id: str,
    budget: TurnBudget,
    input_state: Any,
) -> tuple[str, dict[str, Any]]:
    """Log, page once, and write the honest end; returns ``(text, state)``.

    A graph without a checkpointer (a scheduled task's or a sub-agent's
    one-shot graph) keeps nothing to write. A checkpoint that cannot be read
    is not written over: the caller still shows the reply.
    """
    from kazma_core.agent.turn_input import extract_latest_user_text

    def timed_reply(values: dict[str, Any]) -> str:
        source = input_state if isinstance(input_state, dict) and input_state.get("messages") else values
        asked = extract_latest_user_text(list(source.get("messages") or []), image_marker=False)
        return _timed_out_text(budget, asked)

    logger.error(
        "[turn] timed out after %ds (limit from %s, thread=%s); the run was cancelled",
        budget.seconds, budget.source, thread_id[:12],
    )
    _report_turn_timeout(budget.seconds, thread_id)
    state = await _write_honest_end(graph, config, thread_id, input_state, timed_reply, what="timed-out")
    return state["error_message"], {**state, EXPIRED_KEY: budget.seconds}


async def _write_honest_end(graph: Any, config: dict[str, Any], thread_id: str, input_state: Any,
                            text: str | Callable[[dict[str, Any]], str], *, what: str,
                            failed: bool = True) -> dict[str, Any]:
    """Write *text* as the turn's end into the checkpoint and return the
    state it ends on. A graph without a checkpointer keeps nothing; a
    checkpoint that cannot be read or written is not written over: the
    caller still shows the reply."""
    def reply(values: dict[str, Any]) -> dict[str, Any]:
        line = text(values) if callable(text) else text
        return _reply_update(values, input_state, line, failed=failed)

    values: dict[str, Any] = {}
    update: dict[str, Any] = {}
    if getattr(graph, "checkpointer", None) is not None:
        try:
            values = await _stored_values(graph, config)
            update = reply(values)
            await _write_reply(graph, config, thread_id, update)
        except Exception:  # noqa: BLE001 -- the reply still reaches the caller
            logger.warning(
                "[turn-budget] the %s reply was not written to the checkpoint "
                "thread=%s; the caller still shows it", what, thread_id[:12], exc_info=True,
            )
    if not update:
        update = reply(values)
    return {**values, **update}


@contextlib.asynccontextmanager
async def turn_segment_budget(
    graph: Any,
    config: dict[str, Any] | None,
    *,
    thread_id: str = "",
    input_state: Any = None,
    enforce: bool = True,
) -> AsyncIterator[TurnSegment]:
    """Bound one running segment of a turn by its wall-clock budget.

    Wrap the code that runs the graph -- ``graph.ainvoke``, or the loop that
    reads ``graph.astream_events`` -- in the task that runs it. When the
    budget runs out, that task is cancelled where it waits (the graph run
    unwinds), the honest end is written (module doc), the timeout is
    swallowed and ``segment.expired`` is True: the caller reads
    ``segment.text`` / ``segment.state``. A ``TimeoutError`` raised inside the
    turn itself (a tool's, a provider's) is not this budget's and propagates
    as before. A cancellation from outside (Stop, ``/abort``, shutdown) wins
    and propagates.

    ``enforce=False`` is for ``/compact`` only (maintenance the operator ran,
    not a turn; declared in ``tests/test_turn_budget.py``).

    **A turn's slot** (Spaces S4-04, ``spaces.fairness.turn_slots``): once
    Spaces is enforced, a new turn takes a slot of its space and its person,
    waiting up to ``fairness.TURN_WAIT_S`` for one to end; past it the turn
    is refused before it starts -- ``segment.refused`` (and ``expired``),
    with the honest end written -- and the caller runs no graph: every
    caller checks ``segment.refused`` first
    (``tests/test_space_fairness.py``). An approval's resume is a turn
    already admitted: let in, and counted. A turn inside another (a
    sub-agent's) holds no slot of its own.
    """
    cfg = dict(config or {})
    tid = str(thread_id or _thread_of(cfg))
    # The turn's space and asker, from the thread's record (Spaces S1-07):
    # every graph run sits in this block, so every place that runs a turn
    # binds its scope here. A thread of another space is refused before the
    # graph starts.
    from kazma_core.spaces import threads as _threads

    turn_scope = await asyncio.to_thread(_threads.scope_for_turn, tid)
    budget = await asyncio.to_thread(resolve_turn_budget, tid) if enforce else None
    segment = TurnSegment(budget=budget)
    release = await _take_turn_slot(graph, cfg, tid, turn_scope, input_state, segment) if enforce else None
    from kazma_core.spaces import fairness

    try:
        # A turn run inside this one (a sub-agent's) is part of it.
        with fairness.held() if release is not None else contextlib.nullcontext():
            if segment.refused or budget is None:
                with _threads.bound(turn_scope):
                    yield segment
                return
            async with _budget_window(graph, cfg, tid, budget, input_state, segment, turn_scope):
                yield segment
    finally:
        if release is not None:
            release()


@contextlib.asynccontextmanager
async def _budget_window(graph: Any, cfg: dict[str, Any], tid: str, budget: TurnBudget, input_state: Any,
                         segment: TurnSegment, turn_scope: Any) -> AsyncIterator[None]:
    """The segment's wall-clock window: the run is cancelled where it waits
    when it ends, and the honest end written (module doc)."""
    from kazma_core.spaces import threads as _threads

    from kazma_core.agent.task_ledger import turn_uses_task_budget
    from kazma_core.background import spawn_background
    from kazma_core.bounded_cancel import cancel_and_wait
    from kazma_core.db.pg_helpers import store_errors

    # Check before cancelling. Once the graph has unwound it cannot be
    # restarted safely just because a plan appeared during this segment.
    loop = asyncio.get_running_loop()
    window = asyncio.timeout(None)
    check = None

    async def at_deadline() -> None:
        try:
            if await asyncio.to_thread(turn_uses_task_budget, tid):
                segment.budget = None
                return
        except (*store_errors(), LookupError):
            logger.warning("[turn-budget] task check failed, keeping the turn limit", exc_info=True)
        window.reschedule(loop.time())

    def fire() -> None:
        nonlocal check
        check = spawn_background(at_deadline(), name="turn-budget-check")

    try:
        async with window:
            with _threads.bound(turn_scope):
                timer = loop.call_later(budget.seconds, fire)
                try:
                    yield
                finally:
                    timer.cancel()
                    if check is not None and not check.done():
                        await cancel_and_wait(check, what="turn budget check")
    except TimeoutError:
        if not window.expired():
            raise
        segment.expired = True
        segment.text, segment.state = await _end_timed_out_segment(
            graph, cfg, thread_id=tid, budget=budget, input_state=input_state,
        )


def _is_resume(input_state: Any) -> bool:
    """An approval's resume (a ``Command``), or a run that continues the
    checkpoint (no input): a turn already admitted."""
    if input_state is None:
        return True
    try:
        from langgraph.types import Command
    except ImportError:  # pragma: no cover -- langgraph is a dependency
        return False
    return isinstance(input_state, Command)


async def _take_turn_slot(graph: Any, cfg: dict[str, Any], tid: str, turn_scope: Any, input_state: Any,
                          segment: TurnSegment) -> Callable[[], None] | None:
    """Take the turn's slot of its space and person (Spaces S4-04), or
    refuse the turn: ``segment.refused``, the honest end written. Returns the
    release, or None (Spaces not enforced, a turn inside another)."""
    from kazma_core.spaces import fairness
    from kazma_core.spaces.space_limits import SpaceOverLimit

    if fairness.holding():
        return None
    scope_ = getattr(turn_scope, "scope", None)
    space = str(getattr(scope_, "space_id", "") or "")
    person = str(getattr(scope_, "asker", "") or "")
    try:
        release = await fairness.turn_slots.take(space, person, wait_s=fairness.TURN_WAIT_S,
                                                 force=_is_resume(input_state))
    except SpaceOverLimit as refused:
        segment.refused = segment.expired = True
        segment.text, segment.state = await _end_refused_turn(graph, cfg, tid, input_state, str(refused))
        return None
    return release


async def _end_refused_turn(graph: Any, cfg: dict[str, Any], tid: str, input_state: Any,
                            why: str) -> tuple[str, dict[str, Any]]:
    """The honest end of a turn refused before it started: the question and
    the refusal, in the person's language, as the turn's last messages; no
    page, and not recorded as failed (a share is the limit working, not a
    fault)."""
    from kazma_core.language_lock import in_their_language

    asked = ""
    if isinstance(input_state, dict):
        from kazma_core.agent.turn_input import extract_latest_user_text

        asked = extract_latest_user_text(list(input_state.get("messages") or []), image_marker=False)
    arabic = ("هذه المساحة، أو أنت، تستخدم حصتها من الطلبات الجارية في آن واحد؛ "
              "انتظر حتى ينتهي أحدها ثم أعد المحاولة.")
    text = in_their_language(asked, why, arabic)
    logger.info("[turn] refused before it started (thread=%s): %s", tid[:12], why)
    return text, await _write_honest_end(graph, cfg, tid, input_state, text, what="refused turn's",
                                         failed=False)
