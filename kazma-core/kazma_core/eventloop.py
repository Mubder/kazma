"""Windows asyncio event-loop helpers for psycopg async compatibility.

On Windows, Python 3.8+ defaults to ``ProactorEventLoop``. Uvicorn 0.36+
**also** hardcodes ``ProactorEventLoop`` on Windows in its
``asyncio_loop_factory`` (``uvicorn/loops/asyncio.py``), bypassing the
event-loop policy entirely. However, several async drivers Kazma depends
on are **incompatible** with the Proactor loop and require the older
``SelectorEventLoop``:

  - **psycopg** (async connections, used by LangGraph's
    ``AsyncPostgresSaver`` checkpointer) — raises
    ``Psycopg cannot use the 'ProactorEventLoop' to run in async mode``
    on every connection attempt, so Postgres-backed checkpoints never
    persist on Windows.

This module provides two helpers:

  - :func:`set_windows_selector_policy` — sets the asyncio event-loop
    policy to ``WindowsSelectorEventLoopPolicy``. This alone is NOT
    sufficient under uvicorn 0.36+ (which bypasses the policy), but it
    helps non-uvicorn callers (tests, scripts, the migration importer).

  - :func:`uvicorn_loop_factory` — returns a ``loop_factory`` callable that
    creates a ``SelectorEventLoop``. Pass it to ``uvicorn.run(...,
    loop=uvicorn_loop_factory())`` to override uvicorn's hardcoded
    ProactorEventLoop. This is the fix that actually works under uvicorn
    0.36+.

Both are no-ops on non-Windows platforms.

**Running a coroutine from synchronous code** (2026-12-05). The server starts
through uvicorn's app factory: uvicorn's ``Server._serve`` (a coroutine) calls
``create_app()`` on the event loop's own thread, while that loop runs. Sync
code reached from there -- or from anything else on a loop's thread -- cannot
run a loop of its own: ``asyncio.run`` and ``asyncio.Runner`` raise ("Cannot
run the event loop while another loop is running"). The second lock's arming
met it at every real start: its proof's reference made LangGraph's checkpoint
tables with ``asyncio.Runner`` and failed, and the lock never armed (the
command line's ``prove`` runs with no loop and held). So:

  - :func:`run_where_no_loop` -- call a function where no event loop runs:
    here when none runs on this thread, else on a thread of its own, joined,
    the caller's context copied in, its result returned and what it raised
    raised here. The server's start arms the lock through it. Work it would
    have left running on the caller's loop goes there
    (:func:`calling_loop`): the arming's alerts are delivered by the
    server's loop, as before.

  - :func:`run_coroutine_sync` -- run a coroutine to completion from sync
    code, on a loop of its own, wherever it is called (through
    :func:`run_where_no_loop`). The one way product code runs a coroutine
    from sync code; ``tests/test_loops_from_sync_code.py`` finds every other
    ``asyncio.run``, ``asyncio.Runner``, ``run_until_complete`` and
    ``new_event_loop`` in the packages and holds each to an entry point or a
    loop thread of its own, declared with its reason.

Both block their caller until the work is done, on a loop's thread too: they
make such a call work, they do not take it off the loop. Async code awaits
the coroutine, or ``asyncio.to_thread`` (AGENTS.md section 26 E): the same
test refuses an ``async def`` body that calls either.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
import sys
from collections.abc import Coroutine
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_for_futures
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

__all__ = [
    "calling_loop",
    "is_proactor_loop",
    "log_running_loop",
    "run_coroutine_sync",
    "run_where_no_loop",
    "set_windows_selector_policy",
    "uvicorn_loop_factory",
]

_T = TypeVar("_T")

#: The running loop of the thread that handed the work in this context to
#: :func:`run_where_no_loop` (:func:`calling_loop`).
_CALLED_FROM: contextvars.ContextVar[asyncio.AbstractEventLoop | None] = contextvars.ContextVar(
    "kazma_called_from_loop", default=None)

#: How long the caller's thread waits on the worker between looks: a stop
#: signal (Ctrl+C, the guard's stop) reaches a waiting main thread between
#: them, where one unbounded wait held it on Windows.
_WAIT_STEP_S = 0.5


def _loop_runs_here() -> bool:
    """True when an event loop runs on this thread: the server's loop (and
    ``create_app()``, which uvicorn's factory calls on it), an async route's
    body, a loop thread of Kazma's own."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def run_where_no_loop(fn: Callable[..., _T], *args: Any, name: str = "kazma-no-loop", **kwargs: Any) -> _T:
    """``fn(*args, **kwargs)`` where no event loop runs, blocking until it
    returns: here when none runs on this thread; else on a worker thread of
    its own (named after *name*), with a copy of the caller's context (its
    ContextVars: the space, tenant and approval bindings, as
    ``asyncio.to_thread`` carries them). Its result is returned and what it
    raised is raised here, its traceback kept (the executor's future
    carries it, as ``to_thread``'s does).

    For sync code that a loop's thread may reach and that runs a loop of its
    own, or calls code that does -- the server's start inside uvicorn's
    factory. *fn* must not wait for the calling thread's loop: that loop
    waits for *fn*. What *fn* would have started on that loop and left
    running -- an alert's delivery task -- it hands to it
    (:func:`calling_loop`)."""
    if not _loop_runs_here():
        return fn(*args, **kwargs)
    context = contextvars.copy_context()
    context.run(_CALLED_FROM.set, asyncio.get_running_loop())
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
    try:
        done = worker.submit(context.run, fn, *args, **kwargs)
        while not done.done():
            wait_for_futures((done,), timeout=_WAIT_STEP_S)
        return done.result()
    finally:
        worker.shutdown(wait=False)


def calling_loop() -> asyncio.AbstractEventLoop | None:
    """The event loop whose thread handed this work to
    :func:`run_where_no_loop` -- the server's, when ``create_app()`` arms the
    second lock -- while it is open; None anywhere else. Work the caller
    would have started on its loop and left running goes there with
    ``loop.call_soon_threadsafe``, and runs once that loop has control again:
    an alert's delivery task (``ops_alerts._dispatch``) is delivered by the
    server's chat apps, as an alert raised on the loop is, never by a
    delivery thread on a loop of its own before they are connected (the
    review of 1146b4148). Never waited for from here: that loop is waiting
    for this work."""
    loop = _CALLED_FROM.get()
    return loop if loop is not None and not loop.is_closed() else None


def run_coroutine_sync(coroutine: Coroutine[Any, Any, _T], *, selector: bool = False,
                       name: str = "kazma-sync-loop") -> _T:
    """Run *coroutine* to completion from synchronous code, on an event loop
    of its own, wherever it is called: on this thread when no loop runs
    here, else on a thread of its own (:func:`run_where_no_loop`, *name*).
    What ``asyncio.run`` does -- its tasks cancelled at the end, async
    generators and the default executor shut down, the loop closed, a
    coroutine and nothing else taken -- also where ``asyncio.run`` raises.

    *selector*: a ``SelectorEventLoop`` (psycopg's async connections refuse
    Windows' Proactor loop); otherwise the loop the event-loop policy makes,
    as ``asyncio.run`` does. A coroutine that never started (no worker
    thread, no loop could be made) is closed, so no "never awaited" warning
    hides the cause."""
    factory = asyncio.SelectorEventLoop if selector else None

    def _run() -> _T:
        with asyncio.Runner(loop_factory=factory) as runner:
            return runner.run(coroutine)

    try:
        return run_where_no_loop(_run, name=name)
    finally:
        if _never_started(coroutine):
            coroutine.close()


def _never_started(coroutine: Any) -> bool:
    """True for a coroutine no loop has begun (a native one; anything else
    is left as it is)."""
    try:
        return inspect.getcoroutinestate(coroutine) == inspect.CORO_CREATED
    except AttributeError:
        return False


def set_windows_selector_policy() -> None:
    """On Windows, switch asyncio to ``WindowsSelectorEventLoopPolicy``.

    No-op on macOS/Linux. Safe to call multiple times. Call this early in
    the boot path for non-uvicorn callers (tests, scripts). Under uvicorn
    0.36+ you ALSO need ``uvicorn_loop_factory`` (see below) because
    uvicorn bypasses the policy.
    """
    if sys.platform != "win32":
        return
    try:
        import asyncio

        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined]
        logger.debug("[eventloop] Windows: set WindowsSelectorEventLoopPolicy (psycopg/async compat)")
    except Exception as exc:  # noqa: BLE001 — never block boot over the loop policy
        logger.warning("[eventloop] could not set WindowsSelectorEventLoopPolicy: %s", exc)


def uvicorn_loop_factory() -> Callable[..., Any] | None:
    """Return a uvicorn ``loop_factory`` that creates a SelectorEventLoop on Windows.

    Usage::

        from kazma_core.eventloop import uvicorn_loop_factory
        uvicorn.run(app, ..., loop=uvicorn_loop_factory())

    On non-Windows, returns ``None`` (uvicorn keeps its default behavior).
    On Windows, returns a callable that creates a ``SelectorEventLoop``
    instead of the default ``ProactorEventLoop`` — which psycopg's async
    connections require. This bypasses uvicorn 0.36+'s hardcoded
    ``asyncio.ProactorEventLoop`` in its ``asyncio_loop_factory``.
    """
    if sys.platform != "win32":
        return None

    import asyncio

    def _factory(**_kwargs: Any) -> asyncio.AbstractEventLoop:
        return asyncio.SelectorEventLoop()

    logger.debug("[eventloop] Windows: uvicorn loop_factory → SelectorEventLoop")
    return _factory


def is_proactor_loop(loop: Any | None = None) -> bool:
    """True when the given (or running) loop is Windows ProactorEventLoop."""
    import asyncio

    try:
        current = loop if loop is not None else asyncio.get_running_loop()
    except RuntimeError:
        try:
            current = asyncio.get_event_loop()
        except Exception:
            return False
    name = type(current).__name__
    return "Proactor" in name


def log_running_loop(*, postgres_intended: bool = False) -> str:
    """Log which asyncio loop is running. CRITICAL on Windows Proactor.

    Returns the loop class name for health probes. Never raises.
    """
    import asyncio

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.info("[eventloop] no running loop yet")
        return "no-running-loop"
    name = type(loop).__name__
    logger.info("[eventloop] running loop=%s", name)
    if sys.platform == "win32" and "Proactor" in name:
        logger.critical(
            "[eventloop] Windows ProactorEventLoop is active. "
            "psycopg async (AsyncPostgresSaver) cannot connect on this loop, "
            "so LangGraph checkpoints fall back to SQLite. "
            "Start via `kazma serve` or `python -m kazma_ui` — not "
            "`python -m uvicorn` (uvicorn 0.36+ hardcodes Proactor on Windows)."
        )
        if postgres_intended:
            logger.critical(
                "[eventloop] KAZMA_DATABASE_URL is set; checkpoint durability "
                "is NOT the Postgres backend your config claims until the "
                "process is started with uvicorn_loop_factory."
            )
    return name

