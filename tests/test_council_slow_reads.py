"""A council read across its driver's end, as a slow runner makes it.

On a slow runner a read takes its rows while the driver runs and is judged,
or returns to its caller, after the driver has ended (CI, 18 Dec: "paused"
for a council that ended "done", "interrupted" for one paused at the cap).
The instrument here makes that order certain: the driver waits until the
read has taken its rows, and the read waits until the driver has ended.

* The store judges a driver dead only when no live driver held its token
  when the read began, nor holds it now: a driver that ended during the read
  is read as it left its rows, never as a restart (control: judged only
  after the read, the same read says "interrupted").
* ``wait_for`` counts only rows read after the driver let go (control: rows
  read while it ran, returned once it has gone, are the CI failures: a
  council paused at the cap says "interrupted", one closed says "paused").

Every model is a scripted stand-in: no provider is called.
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from kazma_core.council import engine, prompts, spend, store

from tests._council_world import make_world, seats_of, wait_for

SUBJECT = "Should a small clinic move its booking to a cloud service?"

#: The council whose reads, made in this context, are judged late.
_LATE: contextvars.ContextVar[str] = contextvars.ContextVar("council_late_reads", default="")


@contextmanager
def _late_reads(council_id: str) -> Iterator[None]:
    """Reads made here (``asyncio.to_thread`` takes this context with it) are
    judged once the driver has ended; the driver's own reads, in its own
    context, are not."""
    token = _LATE.set(council_id)
    try:
        yield
    finally:
        _LATE.reset(token)


def _instrument(monkeypatch) -> threading.Event:
    """Each late read takes its rows while the driver runs and is judged
    after the driver has ended. Returns the event set once such a read has
    its rows: the caller holds its driver until then."""
    rows_read = threading.Event()
    real = store._as_read

    def judged_late(state: dict[str, Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        council_id = _LATE.get()
        if council_id and engine.running(council_id):
            rows_read.set()
            end = time.monotonic() + 10
            while engine.running(council_id) and time.monotonic() < end:
                time.sleep(0.005)
        return real(state, *args, **kwargs)

    monkeypatch.setattr(store, "_as_read", judged_late)
    return rows_read


def _old_verdict(monkeypatch) -> None:
    """The rule before: a token is judged only once the rows are read."""
    monkeypatch.setattr(store, "_alive_now", frozenset)


async def _read_then_ask(council_id: str, statuses: tuple[str, ...]) -> dict[str, Any]:
    """``wait_for`` as it was: rows read first, the driver asked after."""
    from kazma_core.spaces.scope import require_scope

    s = require_scope()
    for _ in range(1000):
        state = await asyncio.to_thread(store.load_state, s.space_id, s.asker, council_id)
        if state is not None and state["council"]["status"] in statuses and not engine.running(council_id):
            return state
        await asyncio.sleep(0.02)
    raise AssertionError(f"council never reached {statuses}")


def _run(coro):
    return asyncio.run(coro)


# ── The store: a driver that ended during the read is no dead one ──────────


def _read_across_the_end(monkeypatch) -> tuple[dict[str, Any], dict[str, Any]]:
    world = make_world(monkeypatch, 2)
    rows_read = _instrument(monkeypatch)

    async def go():
        from kazma_core.spaces.scope import require_scope

        s = require_scope()
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            if kind == "opening":
                await gate.wait()

        world.before_answer = hold
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        for _ in range(1000):
            if len(world.calls) == 2:
                break
            await asyncio.sleep(0.01)

        async def let_it_end() -> None:
            await asyncio.to_thread(rows_read.wait, 10)
            gate.set()

        with _late_reads(cid):
            read, _ = await asyncio.gather(asyncio.to_thread(store.load_state, s.space_id, s.asker, cid),
                                           let_it_end())
        return read, await wait_for(cid, ("paused", "done"))

    return _run(go())


def test_a_read_across_the_drivers_end_reads_its_rows_not_a_restart(monkeypatch):
    read, end = _read_across_the_end(monkeypatch)
    c = read["council"]
    assert c["status"] == "running" and not c.get("orphaned"), (c["status"], c["pause_reason"])
    assert not [m for m in read["messages"] if m["note"] == "cut_restart"]
    assert end["council"]["status"] == "done"


def test_control_judged_only_after_the_read_it_says_interrupted(monkeypatch):
    _old_verdict(monkeypatch)
    read, end = _read_across_the_end(monkeypatch)
    c = read["council"]
    assert c["orphaned"] and (c["status"], c["pause_reason"]) == ("paused", "interrupted")
    assert end["council"]["status"] == "done", "only the read was wrong"


# ── wait_for: only rows read after the driver let go ──────────────────────


def _paused_at_the_cap(monkeypatch, wait: Any) -> dict[str, Any]:
    """A council whose opening finds no room: it pauses at the cap at once."""
    world = make_world(monkeypatch, 2)
    for i in range(2):
        world.prices[f"model-{i}"] = (0.01, 100.0)
    price = spend.Price(0.01, 100.0)
    keep, _t = spend.close_reserve([price, price], prompts.close_prompt_bound())
    rows_read = _instrument(monkeypatch)
    real_begin = store.begin_turn

    def begin_once_read(*args: Any, **kwargs: Any) -> Any:
        rows_read.wait(10)  # the driver reaches the cap only after the rows were read
        return real_begin(*args, **kwargs)

    monkeypatch.setattr(store, "begin_turn", begin_once_read)

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=keep + 0.05)
        with _late_reads(cid):
            return await wait(cid, ("paused",))

    return _run(go())


def _closed(monkeypatch, wait: Any) -> dict[str, Any]:
    """A council that runs to its end."""
    world = make_world(monkeypatch, 2)
    rows_read = _instrument(monkeypatch)

    async def hold(client, kind, round_no):
        if kind == "opening":
            await asyncio.to_thread(rows_read.wait, 10)

    world.before_answer = hold

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        with _late_reads(cid):
            return await wait(cid, ("paused", "done"))

    return _run(go())


# The store's old verdict in each: only the order of wait_for's reads protects it.


def test_wait_for_a_council_paused_at_the_cap_says_the_cap(monkeypatch):
    _old_verdict(monkeypatch)
    paused = _paused_at_the_cap(monkeypatch, wait_for)["council"]
    assert (paused["status"], paused["pause_reason"]) == ("paused", "cap")


def test_control_rows_read_while_the_driver_ran_say_interrupted(monkeypatch):
    """test_council_money's control, run 50231238311."""
    _old_verdict(monkeypatch)
    paused = _paused_at_the_cap(monkeypatch, _read_then_ask)["council"]
    assert (paused["status"], paused["pause_reason"]) == ("paused", "interrupted")


def test_wait_for_a_council_that_closed_says_done(monkeypatch):
    _old_verdict(monkeypatch)
    assert _closed(monkeypatch, wait_for)["council"]["status"] == "done"


def test_control_rows_read_while_the_driver_ran_say_paused(monkeypatch):
    """test_council_room's control, runs 50231238311 and 50261353125."""
    _old_verdict(monkeypatch)
    assert _closed(monkeypatch, _read_then_ask)["council"]["status"] == "paused"


def test_with_both_fixed_slow_reads_read_true(monkeypatch):
    paused = _paused_at_the_cap(monkeypatch, wait_for)["council"]
    assert (paused["status"], paused["pause_reason"]) == ("paused", "cap")


def test_with_both_fixed_a_closed_council_reads_done(monkeypatch):
    assert _closed(monkeypatch, wait_for)["council"]["status"] == "done"
