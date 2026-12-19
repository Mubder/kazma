"""A pause holds, and what the page says about it stays true.

* A pause at the cap stops new calls: a seat waiting for its turn in the
  opening is never sent once a sibling was refused for the cap (the store
  refuses a reservation for a council that is not running).
* The cap panel never says "nothing is running" while calls are still in
  flight.
* An overrun is said on a paused council too, and Continue or Close
  with final views are refused while the share kept for the final views
  is no longer whole (they would only be refused again at the next call).
* Continue cannot lower the cap below what is counted, what is held for
  calls in flight and the closing's share.
* Close with final views needs no free place: a closing is short and
  paid for from the start (control: a new council is still refused while
  the install is full).
* A Stop that lands while a Continue is still being admitted stops it.

Every model here is a scripted stand-in: no provider is called.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from kazma_core.council import engine, prompts, spend, store

from tests._council_world import (
    default_answer,
    make_world,
    paused_after_opening,
    real_client,
    seats_of,
    state_of,
    wait_for,
)

SUBJECT = "Should a small clinic move its booking to a cloud service?"
ROOT = Path(__file__).resolve().parents[1]


def _run(coro):
    return asyncio.run(coro)


def _page_js() -> str:
    return (ROOT / "kazma-ui/kazma_ui/static/js/council.js").read_text(encoding="utf-8")


def _words(key: str) -> dict[str, str]:
    from kazma_ui.i18n.catalog.council import TRANSLATIONS

    return TRANSLATIONS[key]


# ── A pause at the cap stops new calls ──


def test_a_council_paused_at_its_cap_starts_no_new_call(monkeypatch):
    world = make_world(monkeypatch, 5)
    world.prices["model-0"] = (0.01, 2000.0)  # seat A: one opening never fits under this cap
    events: list = []
    real_pause, real_begin = store.pause, store.begin_turn
    # A write and its note are one step, so the notes stand in the order the
    # store committed. Noted after the write, a call sent just before the
    # pause could be noted after it (CI, 2026-12-19).
    in_order = threading.Lock()

    def pause(council_id, reason, **kw):
        with in_order:
            done = real_pause(council_id, reason, **kw)
            if done:
                events.append(("paused", reason))
        return done

    def begin(council_id, token, **kw):
        with in_order:
            got = real_begin(council_id, token, **kw)
            if got is not None:
                events.append(("sent", kw["seat"]))
        return got

    monkeypatch.setattr(store, "pause", pause)
    monkeypatch.setattr(store, "begin_turn", begin)

    async def go():
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            await gate.wait()

        world.before_answer = hold
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 5), max_rounds=3, cap_usd=10.0)
        for _ in range(100):
            if any(e[0] == "paused" for e in events):
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)
        state = await state_of(cid)
        gate.set()
        await wait_for(cid, ("paused", "done"))
        return state

    state = _run(go())
    after = [what for kind, what in events[events.index(("paused", "cap")):] if kind == "sent"]
    assert state["council"]["status"] == "paused" and state["council"]["pause_reason"] == "cap"
    assert after == [], f"calls started after the cap pause: {after}"


def test_the_store_refuses_a_round_call_for_a_council_that_is_not_running():
    store.create_council(tenant="default", asker="owner", council_id="cnotrun", title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=1.0, cap_tokens=1_000_000, close_reserve_usd=0.0,
                         close_reserve_tokens=0, sealed_view="", settings={}, driver="tok")
    assert store.pause("cnotrun", "cap", token="tok")
    with pytest.raises(store.NotNow):
        store.begin_turn("cnotrun", "tok", kind="opening", round_no=1, seat="A", provider="p", model="m",
                         reserve_usd=0.1, reserve_tokens=100)
    # A direct question is answered on a paused council (its own lane).
    assert store.begin_turn("cnotrun", "tok", kind="direct", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=0.1, reserve_tokens=100) is not None


def test_the_cap_panel_never_says_nothing_runs_while_calls_are_in_flight():
    js = _page_js()
    capped = js[js.index("function capped()"):js.index("function asked()")]
    assert "council.cap.lead_busy" in capped and "state === 'writing'" in capped, capped[:400]
    for lang in ("en", "ar"):
        assert "{keep}" in _words("council.cap.lead_busy")[lang]
    assert not _words("council.cap.lead_busy")["en"].startswith("Nothing is running")


# ── An overrun is said on a paused council, and Continue / Close stay true ──


def test_an_overrun_on_a_paused_council_is_said_and_continue_and_close_wait_for_a_raise(monkeypatch):
    world = make_world(monkeypatch, 2)
    http_log: list = []

    def answer(call_no, cap, kind, round_no):
        if kind == "direct":  # a provider billing far past the call's limit
            return "A direct answer.", "stop", {"prompt_tokens": 100_000, "completion_tokens": 30_000}
        return default_answer("m", kind, round_no), "stop", {"prompt_tokens": 400, "completion_tokens": 200}

    monkeypatch.setattr(world, "get_client_by_provider",
                        lambda provider, model=None: real_client(provider, str(model), http_log, answer=answer))

    async def go():
        cid = await paused_after_opening(world, cap_usd=2.0)
        await engine.say(cid, "Why?", to="B")
        after_direct = await wait_for(cid, ("paused",))
        refused = []
        for press in (lambda: engine.continue_council(cid), lambda: engine.close(cid, final_views=True)):
            try:
                await press()
                refused.append(None)
            except engine.CouncilRefused as exc:
                refused.append(exc.code)
        after = await wait_for(cid, ("paused", "done"))
        return after_direct, refused, after

    d, refused, after = _run(go())
    dc = d["council"]
    assert dc["spent_usd"] > dc["cap_usd"] - dc["close_reserve_usd"], "the overrun ate the closing's share"
    assert dc["status"] == "paused" and dc["pause_reason"] == "overrun", dc["pause_reason"]
    assert refused == ["cap_too_low", "cap_too_low"], refused
    assert after["council"]["status"] == "paused" and after["council"]["pause_reason"] == "overrun"
    # The overrun's words ask for a raise; they never promise a closing the share cannot pay.
    for lang in ("en", "ar"):
        assert "{keep}" not in _words("council.overrun.lead")[lang]
    assert "always" not in _words("council.cap.lead")["en"]


def test_a_finished_turn_that_overruns_a_paused_council_says_overrun_whatever_paused_it():
    store.create_council(tenant="default", asker="owner", council_id="cover", title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=1.0, cap_tokens=1_000_000, close_reserve_usd=0.3,
                         close_reserve_tokens=1000, sealed_view="", settings={}, driver="tok")
    info = store.begin_turn("cover", "tok", kind="direct", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=0.2, reserve_tokens=100)
    assert store.pause("cover", "person", also_closing=True)
    store.finish_turn("cover", info["id"], state="done", text="x", tokens_in=10, tokens_out=10, cost_usd=0.9)
    council = store.load_state("default", "owner", "cover")["council"]
    assert council["status"] == "paused" and council["pause_reason"] == "overrun"


# ── Continue never lowers the cap under what is held ──


def test_continue_cannot_lower_the_cap_under_calls_in_flight(monkeypatch):
    from kazma_core.llm_provider import LLMError

    world = make_world(monkeypatch, 3)
    price = spend.Price(0.01, 10.0)
    for i in range(3):
        world.prices[f"model-{i}"] = (price.input_per_1m, price.output_per_1m)
    opening = prompts.opening_messages({"language": prompts.language_of(SUBJECT), "subject": SUBJECT}, "A", 3)
    one, _t = spend.reservation(price, prompts.prompt_chars(opening), spend.FULL_MAX_TOKENS)
    keep, _kt = spend.close_reserve([price] * 3, prompts.close_prompt_bound())
    cap = keep + 2.5 * one  # two openings fit, the third is refused for the cap

    async def go():
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            await gate.wait()

        world.before_answer = hold
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 3), max_rounds=3, cap_usd=cap)
        for _ in range(500):
            st = await state_of(cid)
            if st["council"]["status"] == "paused" and len(world.calls) == 2:
                break
            await asyncio.sleep(0.01)
        held = st["council"]
        assert held["pause_reason"] == "cap" and held["reserved_usd"] == pytest.approx(2 * one)
        lower = keep + 0.5 * one  # above spent + the closing's share, under what is held
        code = None
        try:
            await engine.continue_council(cid, cap_usd=lower)
        except engine.CouncilRefused as exc:
            code = exc.code
        for i in range(3):
            world.faults[f"model-{i}"] = LLMError("the provider failed after it was sent")
        gate.set()
        return code, await wait_for(cid, ("paused", "done"))

    code, state = _run(go())
    c = state["council"]
    assert code == "cap_too_low"
    assert c["spent_usd"] <= c["cap_usd"] + 1e-9, (c["spent_usd"], c["cap_usd"])


# ── Close with final views needs no free place ──


def test_close_with_final_views_proceeds_while_other_councils_hold_the_install(monkeypatch):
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
        code = None
        try:
            await engine.close(x, final_views=True)
        except engine.CouncilRefused as exc:
            code = exc.code
        closed = await wait_for(x, ("done", "paused"), timeout=5.0)
        third = None
        try:
            await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        except engine.CouncilRefused as exc:
            third = exc.code
        gate.set()
        world.before_answer = None
        for y in (a, b):
            await wait_for(y, ("done", "paused"))
        return code, closed, third

    code, closed, third = _run(go())
    assert code is None
    assert closed["council"]["status"] == "done"
    assert len([m for m in closed["messages"] if m["kind"] == "close" and m["state"] == "done"]) == 2
    assert third == "limit", "a new council still waits for a free place"


def test_the_cap_panels_promise_is_kept_in_both_languages():
    for lang in ("en", "ar"):
        assert "{keep}" in _words("council.cap.lead")[lang]
    assert "no free place" in _words("council.cap.lead")["en"]


# ── A Stop during a Continue still being admitted ──


def test_a_stop_during_a_continue_stops_it(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        stopped = asyncio.Event()
        real_admit = engine._admit

        async def slow_admit(space, asker):
            await stopped.wait()  # the identity store is slow for a moment
            return await real_admit(space, asker)

        monkeypatch.setattr(engine, "_admit", slow_admit)
        pressed = asyncio.ensure_future(engine.continue_council(cid))
        await asyncio.sleep(0.05)
        await engine.stop(cid)  # the second tab's Stop
        stopped.set()
        code = None
        try:
            await pressed
        except engine.CouncilRefused as exc:
            code = exc.code
        await asyncio.sleep(0.2)
        return code, await state_of(cid), engine.running(cid)

    code, state, running = _run(go())
    assert code == "stopped"
    assert running is False and state["council"]["status"] == "paused", state["council"]["status"]


def test_control_a_continue_with_no_stop_runs(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await paused_after_opening(world)
        await engine.continue_council(cid)
        running = engine.running(cid)
        await engine.stop(cid)
        return running

    assert _run(go()) is True


def test_a_stopped_continue_is_worded_in_both_languages():
    for lang in ("en", "ar"):
        assert _words("council.err.stopped")[lang]
