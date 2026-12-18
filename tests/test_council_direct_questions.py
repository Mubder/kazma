"""A direct question is answered once, or marked as waiting, and said.

The person's direct question to one seat is answered in a lane of its own,
outside the round. Every way the lane ends leaves the question answered,
being answered, or marked as waiting with the reason; nothing starts it
again until a driver takes the council anew (Continue, or the next direct
question):

* refused by the cap or by the daily limit (the install's, or the
  person's inside the call), it is marked ``waiting_cap`` /
  ``waiting_daily_limit`` and the driver lets go; it never asks the cap,
  builds the seat's client or looks again in a loop (control: a question
  with room is answered once and the driver lets go);
* the run supervisor shows a paused council whose question is being
  answered as running, and its Cancel stops it;
* during the closing it never takes the closing's share a second time,
  never pauses the closing, and the closing waits for an answer in flight
  instead of cutting it (control: without the question the closing
  finishes);
* a question saved while the driver lets go is answered (control: a
  second question after the driver let go is answered);
* a driver that ends leaves no lane of its own behind;
* with no free place it is kept, marked and said, and answered on
  Continue.

Every model here is a scripted stand-in: no provider is called.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from kazma_core.council import engine, prompts, spend, store
from kazma_core.llm_provider import LLMError

from tests._council_world import (
    answers_to,
    count_calls,
    default_answer,
    make_world,
    paused_after_opening,
    question_to,
    real_client,
    seats_of,
    state_of,
    wait_for,
)

SUBJECT = "Should a small clinic move its booking to a cloud service?"


def _run(coro):
    return asyncio.run(coro)


def _notes(message: dict) -> list[str]:
    return [n for n in str(message.get("note") or "").split(",") if n]


def _no_room_left(cid: str) -> None:
    """Spend the council to the line: what is left is exactly the closing's share."""
    with store._connection() as conn:
        conn.execute("UPDATE councils SET spent_usd = cap_usd - close_reserve_usd, pause_reason = 'cap' "
                     "WHERE id = ?", (cid,))


# ── Refused before it is sent: marked, said, and never asked again in a loop ──


def test_a_direct_question_refused_by_the_cap_is_marked_waiting_and_the_driver_lets_go(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        _no_room_left(cid)
        begun = count_calls(monkeypatch, store, "begin_turn")
        bound = count_calls(monkeypatch, engine, "bind_seat")
        await engine.say(cid, "Why do you say cost decides it?", to="B")
        state = await wait_for(cid, ("paused",), timeout=5.0)
        await asyncio.sleep(0.3)
        return state, begun["n"], bound["n"], engine.running(cid), await engine.read(cid)

    state, n_begin, n_bind, still, page = _run(go())
    assert still is False
    assert n_begin == 1 and n_bind == 1, (n_begin, n_bind)
    q = question_to(state, "B")
    assert "waiting_cap" in _notes(q), q["note"]
    assert answers_to(state, q["id"]) == []
    assert state["council"]["status"] == "paused" and state["council"]["pause_reason"] == "cap"
    shown = next(m for m in page["messages"] if m["id"] == q["id"])
    assert "waiting_cap" in shown["notes"]


def test_a_direct_question_while_the_install_is_over_its_daily_limit_is_marked_waiting(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        looks = {"n": 0}

        def over():
            looks["n"] += 1
            return True

        monkeypatch.setattr(engine, "_install_over", over)
        await engine.say(cid, "Why do you say cost decides it?", to="B")
        state = await wait_for(cid, ("paused",), timeout=5.0)
        await asyncio.sleep(0.3)
        return state, looks["n"], engine.running(cid)

    state, n, still = _run(go())
    assert still is False and n == 1, n
    q = question_to(state, "B")
    assert "waiting_daily_limit" in _notes(q) and answers_to(state, q["id"]) == []


def test_a_direct_answer_refused_inside_the_call_by_the_daily_limit_counts_nothing_and_waits(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        world.faults["model-1"] = LLMError("Not sent: the daily limit is reached.", transient=False,
                                           kind="daily_limit")
        before = (await state_of(cid))["council"]["spent_usd"]
        await engine.say(cid, "Why do you say cost decides it?", to="B")
        state = await wait_for(cid, ("paused",), timeout=5.0)
        await asyncio.sleep(0.3)
        return before, state, engine.running(cid)

    before, state, still = _run(go())
    assert still is False
    q = question_to(state, "B")
    assert "waiting_daily_limit" in _notes(q)
    cut = answers_to(state, q["id"])
    assert len(cut) == 1 and cut[0]["state"] == "cut" and cut[0]["cost_usd"] == 0 and not cut[0]["estimated"]
    assert state["council"]["spent_usd"] == pytest.approx(before)


def test_control_a_direct_question_with_room_is_answered_once_and_the_driver_lets_go(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        begun = count_calls(monkeypatch, store, "begin_turn")
        await engine.say(cid, "Why do you say cost decides it?", to="B")
        state = await wait_for(cid, ("paused",))
        await asyncio.sleep(0.3)
        return state, begun["n"], engine.running(cid)

    state, n, still = _run(go())
    assert n == 1 and still is False
    assert [m for m in state["messages"] if m["kind"] == "direct" and m["state"] == "done"]


def test_a_question_waiting_for_the_cap_is_answered_when_the_cap_is_raised(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        _no_room_left(cid)
        await engine.say(cid, "Why do you say cost decides it?", to="B")
        await wait_for(cid, ("paused",), timeout=5.0)
        world.before_answer = None
        council = (await state_of(cid))["council"]
        await engine.continue_council(cid, cap_usd=float(council["cap_usd"]) + 1.0)
        for _ in range(500):
            st = await state_of(cid)
            if [m for m in answers_to(st, question_to(st, "B")["id"]) if m["state"] == "done"]:
                break
            await asyncio.sleep(0.01)
        await engine.stop(cid)
        return await state_of(cid)

    state = _run(go())
    q = question_to(state, "B")
    assert "waiting_cap" not in _notes(q)
    assert [m["state"] for m in answers_to(state, q["id"])] == ["done"]


# ── The run supervisor shows the truth and its Cancel works ──


def test_the_supervisor_shows_a_paused_council_answering_a_question_as_running_and_cancels_it(monkeypatch):
    from kazma_core.runs.adapters.council import ADAPTER
    from kazma_core.runs.contract import RunState

    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            if kind == "direct":
                await gate.wait()

        world.before_answer = hold
        await engine.say(cid, "Why do you say cost decides it?", to="A")
        for _ in range(300):
            st = await state_of(cid)
            if [m for m in st["messages"] if m["kind"] == "direct" and m["state"] == "writing"]:
                break
            await asyncio.sleep(0.01)
        runs = await ADAPTER.list_runs(time.time(), window_s=3600)
        run = next(r for r in runs if r.native_id == cid)
        acted = await ADAPTER.act(cid, "cancel", actor="owner")
        gate.set()
        state = await wait_for(cid, ("paused",), timeout=5.0)
        return run, acted, state, engine.running(cid)

    run, acted, state, still = _run(go())
    assert run.state == RunState.RUNNING and "cancel" in run.actions and run.owner_alive is True, run
    assert acted.ok, acted
    assert still is False
    assert not [m for m in state["messages"] if m["state"] == "writing"]


# ── During the closing ──


def _closing_with_a_question(monkeypatch, *, ask: bool):
    world = make_world(monkeypatch, 2)
    price = spend.Price(1.0, 2.0)
    opening = prompts.opening_messages({"language": prompts.language_of(SUBJECT), "subject": SUBJECT}, "A", 2)
    one, _t = spend.reservation(price, prompts.prompt_chars(opening), spend.FULL_MAX_TOKENS)
    keep, _kt = spend.close_reserve([price] * 2, prompts.close_prompt_bound())
    http_log: list = []
    gate = {"e": None}

    async def before(kind):
        if kind == "close" and gate["e"] is not None:
            await gate["e"].wait()

    def answer(call_no, cap, kind, round_no):
        # Billed about what was reserved: the model wrote to its limit.
        return default_answer("m", kind, round_no), "stop", {"prompt_tokens": 400, "completion_tokens": cap}

    monkeypatch.setattr(world, "get_client_by_provider", lambda provider, model=None: real_client(
        provider, str(model), http_log, answer=answer, price=(1.0, 2.0), before=before))

    async def go():
        # A cap that pays for the opening and the closing's share, and no
        # round 2: the council pauses at its cap after the opening.
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=6,
                                 cap_usd=keep + 2 * one + 0.001)
        first = await wait_for(cid, ("paused",))
        assert first["council"]["pause_reason"] == "cap", first["council"]["pause_reason"]
        gate["e"] = asyncio.Event()
        await engine.close(cid, final_views=True)
        for _ in range(300):
            st = await state_of(cid)
            if len([m for m in st["messages"] if m["kind"] == "close" and m["state"] == "writing"]) == 2:
                break
            await asyncio.sleep(0.01)
        if ask:
            await engine.say(cid, "Before you finish: what would change your mind?", to="A")
            await asyncio.sleep(0.3)
        gate["e"].set()
        state = await wait_for(cid, ("done", "paused"), timeout=5.0)
        await asyncio.sleep(0.2)
        return state, engine.running(cid)

    return _run(go())


def test_a_direct_question_during_the_closing_never_pauses_it(monkeypatch):
    state, still = _closing_with_a_question(monkeypatch, ask=True)
    c = state["council"]
    finals = [m for m in state["messages"] if m["kind"] == "close" and m["state"] == "done"]
    assert len(finals) == 2
    assert c["status"] == "done", (c["status"], c["pause_reason"])
    assert still is False
    q = question_to(state, "A")
    # No room for it beside the closing's share: kept, marked, never asked in a loop.
    assert answers_to(state, q["id"]) or "waiting_cap" in _notes(q)


def test_control_without_the_question_the_closing_finishes(monkeypatch):
    state, _still = _closing_with_a_question(monkeypatch, ask=False)
    assert state["council"]["status"] == "done", state["council"]["status"]


def _closing_council(cid: str, *, keep: float) -> None:
    store.create_council(tenant="default", asker="owner", council_id=cid, title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=1.0, cap_tokens=1_000_000, close_reserve_usd=keep,
                         close_reserve_tokens=1000, sealed_view="", settings={}, driver="tok")


def test_the_closings_share_is_held_once_while_the_closing_runs():
    _closing_council("cshare", keep=0.3)
    assert store.ask_to_close("default", "owner", "cshare") == "closing"
    for seat in "AB":
        assert store.begin_turn("cshare", "tok", kind="close", round_no=1, seat=seat, provider="p", model="m",
                                reserve_usd=0.15, reserve_tokens=400, closing=True) is not None
    # 0.3 is in flight as the closing itself; a direct answer of 0.5 fits
    # under the $1 cap beside it, and is not refused for the share again.
    got = store.begin_turn("cshare", "tok", kind="direct", round_no=1, seat="A", provider="p", model="m",
                           reserve_usd=0.5, reserve_tokens=400)
    assert got is not None


def test_control_before_the_closing_its_share_is_kept_back_from_every_other_call():
    _closing_council("cshare0", keep=0.3)
    refused = store.begin_turn("cshare0", "tok", kind="direct", round_no=1, seat="A", provider="p", model="m",
                               reserve_usd=0.75, reserve_tokens=400)
    assert refused is None
    fits = store.begin_turn("cshare0", "tok", kind="direct", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=0.65, reserve_tokens=400)
    assert fits is not None


def test_a_final_view_cut_by_a_stop_keeps_its_share_kept_back():
    _closing_council("cshcut", keep=0.3)
    token = store.new_driver_token()
    try:
        with store._connection() as conn:
            conn.execute("UPDATE councils SET driver = ? WHERE id = 'cshcut'", (token,))
        assert store.ask_to_close("default", "owner", "cshcut") == "closing"
        for seat in "AB":
            assert store.begin_turn("cshcut", token, kind="close", round_no=1, seat=seat, provider="p", model="m",
                                    reserve_usd=0.15, reserve_tokens=400, closing=True) is not None
        held = store.load_state("default", "owner", "cshcut")["council"]
        assert held["share_left_usd"] == pytest.approx(0.0)
        # A Stop cuts both final views: counted at their worst case, and asked
        # again on Continue, so the share for them is kept back again.
        assert store.pause("cshcut", "person", also_closing=True)
        store.cut_writing("default", "owner", "cshcut", note="cut_stop")
        council = store.load_state("default", "owner", "cshcut")["council"]
        assert council["spent_usd"] == pytest.approx(0.3) and council["share_left_usd"] == pytest.approx(0.3)
        assert store.begin_turn("cshcut", token, kind="direct", round_no=1, seat="A", provider="p", model="m",
                                reserve_usd=0.5, reserve_tokens=400) is None
        assert store.begin_turn("cshcut", token, kind="direct", round_no=1, seat="A", provider="p", model="m",
                                reserve_usd=0.35, reserve_tokens=400) is not None
    finally:
        store.forget_token(token)


def test_a_paused_council_is_never_paused_again_from_its_closing_by_the_store():
    _closing_council("cpause", keep=0.1)
    assert store.ask_to_close("default", "owner", "cpause") == "closing"
    assert store.pause("cpause", "cap", token="tok") is False
    with store._connection() as conn:
        status = conn.execute("SELECT status FROM councils WHERE id = 'cpause'").fetchone()["status"]
    assert status == "closing"
    # The person's Stop still pauses a closing.
    assert store.pause("cpause", "person", also_closing=True) is True


def test_a_direct_answer_in_flight_when_the_final_views_are_written_is_kept(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        gate = asyncio.Event()

        async def hold_direct(client, kind, round_no):
            if kind == "direct":
                await gate.wait()

        world.before_answer = hold_direct
        await engine.say(cid, "One last thing: what would change your mind?", to="A")
        for _ in range(300):
            st = await state_of(cid)
            if [m for m in st["messages"] if m["kind"] == "direct" and m["state"] == "writing"]:
                break
            await asyncio.sleep(0.01)
        await engine.close(cid, final_views=True)
        for _ in range(300):
            st = await state_of(cid)
            if len([m for m in st["messages"] if m["kind"] == "close" and m["state"] == "done"]) == 2:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.2)
        waiting = await state_of(cid)
        gate.set()
        done = await wait_for(cid, ("done",), timeout=5.0)
        return waiting, done

    waiting, done = _run(go())
    # Every final view is written, and the council waits for the answer in flight.
    assert waiting["council"]["status"] == "closing"
    direct = [m for m in done["messages"] if m["kind"] == "direct"]
    assert len(direct) == 1 and direct[0]["state"] == "done", [(m["state"], m["note"]) for m in direct]
    assert not direct[0]["estimated"]


def test_a_driver_that_ends_leaves_no_lane_running(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        gate = asyncio.Event()

        async def hold_direct(client, kind, round_no):
            if kind == "direct":
                await gate.wait()

        world.before_answer = hold_direct
        await engine.say(cid, "What would change your mind?", to="A")
        for _ in range(300):
            st = await state_of(cid)
            if [m for m in st["messages"] if m["kind"] == "direct" and m["state"] == "writing"]:
                break
            await asyncio.sleep(0.01)
        d = engine._DRIVERS[cid]
        lane = d.lanes.get("direct")
        # The council is taken from under the driver (as by a second driver).
        with store._connection() as conn:
            conn.execute("UPDATE councils SET driver = 'someone-else' WHERE id = ?", (cid,))
        d.wake.set()
        for _ in range(300):
            if d.task.done():
                break
            await asyncio.sleep(0.01)
        # Read while the lane's model is still held: a lane left running is
        # not done yet (asyncio.run would cancel it only at its own end).
        seen = (d.task.done(), lane is not None and lane.done(), lane is not None and lane.cancelled())
        gate.set()
        return seen

    driver_done, lane_done, lane_cancelled = _run(go())
    assert driver_done and lane_done and lane_cancelled, (driver_done, lane_done, lane_cancelled)


# ── A question saved as the driver lets go ──


def test_a_direct_question_saved_as_the_driver_lets_go_is_answered(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        loop = asyncio.get_running_loop()
        cid = await paused_after_opening(world)
        gate = asyncio.Event()

        async def hold_direct(client, kind, round_no):
            if kind == "direct":
                await gate.wait()

        world.before_answer = hold_direct
        await engine.say(cid, "First question?", to="A")
        for _ in range(300):
            if engine.running(cid) and any("asks you directly" in c["messages"][0]["content"] for c in world.calls):
                break
            await asyncio.sleep(0.01)
        real = store.let_go_if_idle
        second: dict = {}

        def let_go(*a, **kw):
            if not second:
                # The person's second question lands between the driver's
                # last look and its letting go (as a second say() does).
                second["saved"] = asyncio.run_coroutine_threadsafe(
                    engine.say(cid, "And a second question?", to="B"), loop).result(timeout=10)
            return real(*a, **kw)

        monkeypatch.setattr(store, "let_go_if_idle", let_go)
        gate.set()
        state = await wait_for(cid, ("paused",), timeout=5.0)
        await asyncio.sleep(0.3)
        return state, engine.running(cid)

    state, running = _run(go())
    assert running is False
    q2 = question_to(state, "B")
    answered = answers_to(state, q2["id"])
    assert [m["state"] for m in answered] == ["done"], [(m["state"], m["note"]) for m in answered]


def test_control_a_second_question_after_the_driver_let_go_is_answered(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        await engine.say(cid, "First question?", to="A")
        await wait_for(cid, ("paused",))
        await engine.say(cid, "And a second question?", to="B")
        await asyncio.sleep(0.2)
        return await wait_for(cid, ("paused",))

    state = _run(go())
    assert len([m for m in state["messages"] if m["kind"] == "direct" and m["state"] == "done"]) == 2


def test_a_direct_question_with_no_free_place_is_kept_marked_and_said(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        x = await paused_after_opening(world)
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            if kind == "opening":
                await gate.wait()

        world.before_answer = hold
        a = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        b = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        saved = await engine.say(x, "What would change your mind?", to="B")
        page = await engine.read(x)
        gate.set()
        world.before_answer = None
        for y in (a, b):
            await wait_for(y, ("done", "paused"))
        await engine.continue_council(x)
        final = await wait_for(x, ("done", "paused"))
        return saved, page, final

    saved, page, final = _run(go())
    assert saved.get("waiting") == "limit"
    q = next(m for m in page["messages"] if m["kind"] == "me" and m["addressed_to"] == "B")
    assert "waiting_limit" in q["notes"]
    assert [m for m in final["messages"] if m["kind"] == "direct" and m["addressed_to"] == q["id"]
            and m["state"] == "done"], "answered on Continue"


def test_steps_never_offer_a_question_marked_as_waiting():
    from kazma_core.council import steps

    state = {
        "seats": [{"letter": "A", "status": "active"}, {"letter": "B", "status": "active"}],
        "messages": [
            {"id": "q1", "kind": "me", "addressed_to": "A", "state": "done", "note": "waiting_cap"},
            {"id": "q2", "kind": "me", "addressed_to": "B", "state": "done", "note": ""},
        ],
    }
    assert steps.pending_direct(state) == [("q2", "B")]
