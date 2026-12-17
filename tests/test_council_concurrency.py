"""A council's share of the install, and Continue, under races.

* The install's councils at once are counted by driver token: the losing
  press of two Continues lets go of its own place only, so a third council
  is refused (control: keyed by the council's id, as before, the loser
  freed the winner's place and three ran at once).
* A direct question to a paused council while the install is full is kept,
  marked as waiting, and the answer says so in the person's language; it
  is answered when the council continues (control: the install really was
  full when it was asked).
* Continue answers OK only when a driver of this process holds the
  council: racing a direct answer's driver as it lets go, the press either
  gets a running driver or is told busy, and the next press succeeds
  (control: the old resume, which also took a council no driver held,
  answers OK with nothing running).
* A driver gives its place back as it lets go: a question saved the moment
  the row reads undriven is answered, never refused for the place that
  ending driver still held (control: with the place given back only after
  the driver ended, the question waits for a place that was free a moment
  later).
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from kazma_core.council import engine, store

from tests._council_world import answers_to, make_world, seats_of, state_of, wait_for

SUBJECT = "Should a small clinic move its booking to a cloud service?"


def _run(coro):
    return asyncio.run(coro)


def _hold_full(world, gate):
    async def hold(client, kind, round_no):
        if kind == "full":
            await gate.wait()

    world.before_answer = hold


async def _running_soon(cid, *, timeout=5.0):
    for _ in range(int(timeout / 0.01)):
        if engine.running(cid):
            return True
        await asyncio.sleep(0.01)
    return engine.running(cid)


def _race_two_continues(monkeypatch):
    barrier = threading.Barrier(2, timeout=5)
    real = store.resume

    def together(*a, **kw):
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return real(*a, **kw)

    monkeypatch.setattr(store, "resume", together)
    return real


def _two_presses_then_two_starts(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        gate = asyncio.Event()
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        await asyncio.sleep(0)
        await engine.stop(cid)
        _hold_full(world, gate)
        real = _race_two_continues(monkeypatch)
        results = await asyncio.gather(engine.continue_council(cid), engine.continue_council(cid),
                                       return_exceptions=True)
        monkeypatch.setattr(store, "resume", real)
        assert sorted(type(r).__name__ for r in results) == ["CouncilRefused", "NoneType"], results
        assert await _running_soon(cid)
        held = len(engine._install_held)
        second = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        third = None
        try:
            third = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        except engine.CouncilRefused as refused:
            third = refused
        gate.set()
        world.before_answer = None
        for x in [cid, second] + ([third] if isinstance(third, str) else []):
            await wait_for(x, ("done", "paused"))
        return held, third

    return _run(go())


def test_two_continue_presses_hold_one_place_and_a_third_council_is_refused(monkeypatch):
    held, third = _two_presses_then_two_starts(monkeypatch)
    assert held == 1, "the race left the install counting the wrong number of councils"
    assert isinstance(third, engine.CouncilRefused) and third.code == "limit", third


def test_control_keyed_by_the_councils_id_the_losing_press_frees_the_winners_place(monkeypatch):
    monkeypatch.setattr(engine, "_share_key", lambda council_id, token: council_id)
    held, third = _two_presses_then_two_starts(monkeypatch)
    assert held == 0 and isinstance(third, str), "a third council ran"


def _direct_while_full(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        gate = asyncio.Event()
        x = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        await asyncio.sleep(0)
        await engine.stop(x)
        await wait_for(x, ("paused",))
        _hold_full(world, gate)
        a = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        b = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        full = len(engine._install_held)
        saved = await engine.say(x, "What would change your mind?", to="B")
        page = await engine.read(x)
        gate.set()
        world.before_answer = None
        for y in (a, b):
            await wait_for(y, ("done", "paused"))
        await engine.continue_council(x)
        answered = await wait_for(x, ("done", "paused"))
        return full, saved, page, answered

    return _run(go())


def test_a_direct_question_while_the_install_is_full_waits_and_says_so(monkeypatch):
    full, saved, page, answered = _direct_while_full(monkeypatch)
    assert full == engine.INSTALL_COUNCILS  # control: the install really was full
    assert saved["waiting"] == "limit" and saved["note"], saved
    question = next(m for m in page["messages"] if m["kind"] == "me")
    assert "waiting_limit" in question["notes"], question
    direct = [m for m in answered["messages"] if m["kind"] == "direct" and m["state"] == "done"]
    assert len(direct) == 1 and direct[0]["addressed_to"] == question["id"]


def test_the_waiting_note_reads_in_both_languages():
    from kazma_ui.i18n.catalog.council import TRANSLATIONS

    words = TRANSLATIONS["council.direct_waiting.limit"]
    assert words["en"] and words["ar"] and words["en"] != words["ar"]


def _continue_racing_a_direct_answer(monkeypatch, resume=None):
    world = make_world(monkeypatch, 2)

    async def go():
        loop = asyncio.get_running_loop()
        gate = asyncio.Event()
        x = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        await asyncio.sleep(0)
        await engine.stop(x)
        await wait_for(x, ("paused",))

        async def hold_direct(client, kind, round_no):
            if kind == "direct":
                await gate.wait()

        world.before_answer = hold_direct
        await engine.say(x, "What would change your mind?", to="B")
        assert await _running_soon(x)
        real = resume or store.resume
        raced = {"n": 0}

        def late(*a, **kw):
            if raced["n"] == 0:
                raced["n"] += 1
                loop.call_soon_threadsafe(gate.set)  # the direct answer completes now
                end = time.monotonic() + 5
                while time.monotonic() < end and engine._DRIVERS.get(x) is not None:
                    time.sleep(0.01)
            return real(*a, **kw)

        monkeypatch.setattr(store, "resume", late)
        try:
            result = await engine.continue_council(x)
        except engine.CouncilRefused as refused:
            result = refused
        await asyncio.sleep(0.3)
        running_after = engine.running(x)
        page = await engine.read(x)
        world.before_answer = None
        return result, running_after, page

    return _run(go())


def test_continue_racing_a_direct_answers_release_never_answers_ok_with_nothing_running(monkeypatch):
    result, running, page = _continue_racing_a_direct_answer(monkeypatch)
    if result is None:
        assert running or page["council"]["status"] in ("running", "closing", "done"), page["council"]
        assert not page["council"]["orphaned"]
    else:
        assert result.code == "busy"
        assert page["council"]["status"] == "paused" and not page["council"]["orphaned"]


def test_control_the_old_resume_answers_ok_with_nothing_running(monkeypatch):
    def old_resume(tenant, asker, council_id, token, *, own="", cap_usd=None, cap_tokens=None, closing=False,
                   stops=None):
        with store._connection() as conn, store._immediate(conn):
            cur = conn.execute(
                "UPDATE councils SET status = 'running', pause_reason = '', driver = ? "
                "WHERE id = ? AND status = 'paused' AND (driver = '' OR driver = ?)", (token, council_id, own or "\x00"))
            if cur.rowcount != 1:
                return False
            store._bump(conn, council_id)
            return True

    result, running, page = _continue_racing_a_direct_answer(monkeypatch, resume=old_resume)
    assert result is None and running is False and page["council"]["orphaned"] is True


@pytest.mark.parametrize("presses", [2])
def test_the_next_press_after_busy_succeeds(monkeypatch, presses):
    world = make_world(monkeypatch, 2)

    async def go():
        x = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        await asyncio.sleep(0)
        await engine.stop(x)
        await wait_for(x, ("paused",))
        for _ in range(presses):
            try:
                await engine.continue_council(x)
                break
            except engine.CouncilRefused:
                await asyncio.sleep(0.05)
        return await wait_for(x, ("done",))

    assert _run(go())["council"]["status"] == "done"


def test_lanes_that_end_while_the_driver_reads_are_seen_at_once(monkeypatch):
    """Every lane in flight ends while the driver reads the rows (a slow
    disk): the driver looks again at once. Clearing its bell after that
    read, as it did, lost the lanes' rings and waited out its idle look
    (30 s here), which made a council sit "running" with nothing to do."""
    world = make_world(monkeypatch, 2)
    monkeypatch.setattr(engine, "_IDLE_LOOK_S", 60.0)
    real_load = store.load_state
    ended_during_a_read = {"n": 0}

    def slow_load(tenant, asker, council_id, **kw):
        # A read lasts until the lanes in flight have ended (at most 0.3 s:
        # a lane's own read waits that out, itself still in flight).
        d = engine._DRIVERS.get(council_id)
        flying = [t for t in (d.lanes.values() if d is not None else ()) if not t.done()]
        end = time.monotonic() + 0.3
        while flying and time.monotonic() < end and not all(t.done() for t in flying):
            time.sleep(0.01)
        if flying and all(t.done() for t in flying):
            ended_during_a_read["n"] += 1
        return real_load(tenant, asker, council_id, **kw)

    async def go():
        x = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        await asyncio.sleep(0)
        await engine.stop(x)
        await wait_for(x, ("paused",))
        # A direct question left waiting (no free place), so that Continue
        # runs two lanes at once: the direct answer and the round.
        engine._install_held.update({"held-1", "held-2"})
        saved = await engine.say(x, "What would change your mind?", to="B")
        engine._install_held.difference_update({"held-1", "held-2"})
        assert saved.get("waiting") == "limit", saved
        monkeypatch.setattr(store, "load_state", slow_load)
        begun = time.monotonic()
        await engine.continue_council(x)
        state = await wait_for(x, ("done",), timeout=45)
        return time.monotonic() - begun, state

    took, state = _run(go())
    # Control: the race really happened (every lane in flight ended during a read).
    assert ended_during_a_read["n"] >= 1, ended_during_a_read
    assert state["council"]["status"] == "done"
    assert took < 30, f"the driver waited out its idle look ({took:.1f} s)"


# ── A question saved as the driver lets go finds its place free ──


def _saved_as_the_driver_lets_go(monkeypatch, *, release_early: bool):
    world = make_world(monkeypatch, 4)
    assert engine.INSTALL_COUNCILS == 2

    async def go():
        loop = asyncio.get_running_loop()
        # Council X, paused after its opening.
        x = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=6)
        for _ in range(500):
            st = await state_of(x)
            if sum(1 for m in st["messages"] if m["kind"] == "opening" and m["state"] == "done") == 2:
                break
            await asyncio.sleep(0.01)
        await engine.stop(x)
        await wait_for(x, ("paused",))
        # Council Y runs, held in its opening: one of the install's two places.
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            if client.config.model in ("model-2", "model-3"):
                await gate.wait()

        world.before_answer = hold
        y = await engine.start(subject=SUBJECT, seats=seats_of(world, 4)[2:], max_rounds=6)
        real = store.let_go_if_idle
        second: dict = {}

        def let_go(council_id, token, seen_rev, *, release=None):
            done = real(council_id, token, seen_rev, release=release if release_early else None)
            if done and council_id == x and not second:
                # The person's next question lands the moment the row is let
                # go, while the ending driver has not finished ending.
                second["saved"] = asyncio.run_coroutine_threadsafe(
                    engine.say(x, "And a second question?", to="B"), loop).result(timeout=10)
            return done

        monkeypatch.setattr(store, "let_go_if_idle", let_go)
        await engine.say(x, "First question?", to="A")
        st = None
        for _ in range(500):
            st = await state_of(x)
            q2 = second.get("saved")
            if q2 and not engine.running(x) and (
                    [m for m in answers_to(st, q2["id"]) if m["state"] == "done"]
                    or "waiting_" in next(m for m in st["messages"] if m["id"] == q2["id"])["note"]):
                break
            await asyncio.sleep(0.01)
        gate.set()
        await wait_for(y, ("paused", "done"))
        return second["saved"], st

    return _run(go())


def test_a_question_saved_as_the_driver_lets_go_finds_its_place_free(monkeypatch):
    saved, st = _saved_as_the_driver_lets_go(monkeypatch, release_early=True)
    q2 = next(m for m in st["messages"] if m["id"] == saved["id"])
    assert "waiting" not in saved and q2["note"] == "", (saved, q2["note"])
    assert [m["state"] for m in answers_to(st, saved["id"])] == ["done"]


def test_control_with_the_place_given_back_late_the_question_waits_for_it(monkeypatch):
    saved, st = _saved_as_the_driver_lets_go(monkeypatch, release_early=False)
    q2 = next(m for m in st["messages"] if m["id"] == saved["id"])
    assert saved.get("waiting") == "limit" and q2["note"] == "waiting_limit"
    assert answers_to(st, saved["id"]) == []

