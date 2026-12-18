"""A swarm and a memory with no model behind them, for tests that run them
end to end (2026-10-15).

``tests/_egress_guard.py`` refuses the real embedder and the network. A test
that runs a swarm task or a memory write through the real engine reaches the
model paths beside the one it is about:

* the embedder -- a fact's vector (``vector_write``), recall, the swarm's
  result bridge (``swarm_bridge.store_swarm_result``), the Knowledge
  Library's meaning search (``vector_store_global``, which imports
  ``get_embedder`` at module level), and the swarm's semantic router, a
  process-wide singleton that keeps the embedder it first saw;
* the model -- the swarm Refiner asks the registry for a client, and
  self-improvement analyses every finished task.

:func:`keep_models_out` closes them the way the rest of the suite does: no
embedder (``get_embedder`` -> None, so meaning search and routing fall back
to keywords), the model package absent (``sys.modules`` holds None for it,
as on CI where it is not installed: memory health's package check and a
local embedder built directly both see it missing instead of importing
torch), self-improvement off (its kill switch), and a registry client that
fails like a provider with no usable key -- the answer every caller already
handles (the Refiner then writes its raw report) -- without building a real
one.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from time import monotonic as _real_monotonic
from time import sleep as _real_sleep
from typing import Any

# The drain below runs in the root conftest's teardown, BEFORE monkeypatch
# undoes the test's stand-ins (that is its point), so it sees whatever clock
# the test left: many tests freeze ``time.monotonic`` or make ``time.sleep``
# a no-op. It keeps the real clock, bound here; the conftest imports this
# module before any test runs (12 Dec: a frozen clock held the settle loop
# forever, and every such test ran out its 120 s in teardown).


class NoModelClient:
    """An LLM client that refuses every call, as an unconfigured provider does."""

    async def chat(self, *args: Any, **kwargs: Any) -> Any:
        from kazma_core.llm_provider import LLMError

        raise LLMError("no model in tests (tests/_no_models.py)", transient=False, kind="auth")


def keep_models_out(monkeypatch: Any, *, embedder: Any = None, llm: bool = True) -> None:
    """No real embedder or model for this test (see the module docstring).

    ``embedder`` is what ``get_embedder`` answers (None: no meaning search);
    ``llm=False`` leaves the registry's clients alone, for a test that
    configures its own.
    """
    import sys

    from kazma_core.swarm import semantic_router

    monkeypatch.setenv("KAZMA_SELF_IMPROVEMENT", "0")
    if "sentence_transformers" not in sys.modules:
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: embedder)
    monkeypatch.setattr("kazma_core.memory.vector_store_global.get_embedder", lambda: embedder)
    # A fresh router for this test, built from the embedder above; the
    # process's own comes back after it.
    monkeypatch.setattr(semantic_router, "_semantic_router", None)
    if llm:
        from kazma_core.model_registry import ModelRegistry

        monkeypatch.setattr(ModelRegistry, "get_client", lambda self, *a, **k: NoModelClient())


#: The threads a turn's background memory work runs on: the post-turn write
#: (``consolidator._schedule_post_turn_memory``: the turn's episode, its
#: facts, their vectors) and recall's bounded embed (``recall.py``).
BACKGROUND_MEMORY_THREADS = ("kazma-v2-extract", "kazma-recall-embed")

#: How long no background memory thread must be seen before the drain is
#: done: a turn the server is still closing starts its write a moment after
#: the answer reached the page.
_SETTLE_S = 0.5


def _memory_threads() -> list[Any]:
    import threading

    me = threading.current_thread()
    return [t for t in threading.enumerate()
            if t.name in BACKGROUND_MEMORY_THREADS and t is not me and t.is_alive()]


def finish_turn_memory(timeout: float = 15.0, *, settle: float = _SETTLE_S) -> list[str]:
    """Wait for the background memory work the test's turns started.

    A finished turn hands its memory write to a daemon thread
    (``consolidator._schedule_post_turn_memory``, ``kazma-v2-extract``),
    which outlived the test that ran the turn: it embedded the turn after
    the test's stand-ins were undone, with the real embedder. A fixture
    that runs turns calls this before its own teardown ends.

    It waits until no such thread has been seen for a short settle, not
    only for the threads alive when it was called: a turn still closing
    starts its write after the first look (12 Dec, CI: a module server's
    turn wrote with bge-m3 during the next test). Answers the names of the
    threads still running at ``timeout`` (none when drained).

    ``settle=0`` waits only for the threads it sees, with no quiet wait
    after: the root conftest's per-test drain, which runs after EVERY test
    (a 0.5 s settle there added half a second to each of them, 12 Dec, and
    the suite ran out its time). A test server's late write is held by
    :func:`background_memory_contained` instead, which keeps the settle.
    """
    deadline = _real_monotonic() + timeout
    quiet_since = _real_monotonic()
    while True:
        busy = _memory_threads()
        now = _real_monotonic()
        if busy:
            quiet_since = now
            for thread in busy:
                thread.join(max(0.0, min(0.2, deadline - _real_monotonic())))
        elif now - quiet_since >= settle:
            return []
        if _real_monotonic() >= deadline:
            return [t.name for t in _memory_threads()]
        if not busy:
            _real_sleep(0.05)


def drain_background_memory(timeout: float = 30.0) -> None:
    """:func:`finish_turn_memory`, failing when the work does not end.

    A write still running when the stand-ins come down reaches the real
    embedder in whatever test runs next, where the egress guard blames that
    test. Failing here names the test whose turn left it.
    """
    left = finish_turn_memory(timeout)
    if left:
        raise AssertionError(
            f"background memory work still running after {timeout:.0f}s: {left}; "
            "it would reach the real embedder after this test's stand-ins are gone"
        )


@contextlib.contextmanager
def background_memory_contained(*, embedder: Any = None) -> Iterator[None]:
    """No real model for as long as a test server lives, and its memory
    work drained before that ends.

    Every e2e fixture that serves the app enters this before the server
    starts and leaves it after the server stopped
    (``tests/test_server_memory_drain_gate.py`` holds them to it). The
    per-test stand-ins (``tests/e2e/conftest.py``) come down after each
    test, but a module-scoped server outlives them: a turn of one test
    wrote its memory during the next one, with the real embedder (12 Dec).
    These stand-ins stay for the server's whole life, under the per-test
    ones, and come down only once its background work is done.
    """
    import pytest

    from unittest.mock import AsyncMock

    from kazma_core.mcp.manager import AsyncMCPManager

    # Every browser server enters here, including module-scoped smoke tests.
    # Intercept before a child can bypass the Python socket guard. Check on
    # exit because startup and the reconnect loop both handle transport errors.
    connect = AsyncMock(return_value=0)
    mp = pytest.MonkeyPatch()
    keep_models_out(mp, embedder=embedder, llm=False)
    mp.setattr(AsyncMCPManager, "connect_from_config", connect)
    try:
        yield
    finally:
        try:
            drain_background_memory()
            assert not connect.await_count, "Browser fixture attempted to start an MCP transport"
        finally:
            mp.undo()
