"""A question or a turn refused for a passing lack of room is asked again.

* A direct question refused for the cap while other calls hold their
  reservations is marked ``waiting_cap`` and asked again as soon as room
  may have freed: a call settling for less than it reserved, a new round,
  or the person's next question; not only when a driver takes the council
  anew (control: asked once the opening settled, it is answered at once;
  negative control: with the next question's re-ask taken out, the waiting
  question stays waiting). Its words offer what works while a council runs.
* A final view or a round turn whose second attempt finds no room is not
  settled failed and lost: it is kept unsettled (cut, its first attempt
  counted), the council pauses at the cap (not "overrun": nothing reported
  more than it reserved) and the turn is asked again after the raise
  (control: with room for the second attempt it is given at once).
* What the page says of these (the cap panel, a final view waiting for
  the raise) is in ``tests/test_council_page_money.py``.

Every model here is a scripted stand-in: no provider is called.
"""

from __future__ import annotations

import asyncio

from kazma_core.council import engine, prompts, spend, store
from kazma_core.llm_provider import LLMError

from tests._council_world import answers_to, kind_of, make_world, seats_of, state_of, wait_for

SUBJECT = "Should a small clinic move its booking to a cloud service?"


def _run(coro):
    return asyncio.run(coro)


def _calls(world, model: str, kind: str) -> int:
    return sum(1 for c in world.calls if c["model"] == model and kind_of(c["messages"])[0] == kind)


def _words(key: str) -> dict[str, str]:
    from kazma_ui.i18n.catalog.council import TRANSLATIONS

    return TRANSLATIONS[key]


# ── A question refused for a passing crunch is asked again when room frees ──


def _crunch_world(monkeypatch):
    world = make_world(monkeypatch, 2)
    for i in range(2):
        world.prices[f"model-{i}"] = (1.0, 100.0)  # output dominates every reservation
    price = spend.Price(1.0, 100.0)
    keep, _t = spend.close_reserve([price, price], prompts.close_prompt_bound())
    opening = prompts.opening_messages({"language": "en", "subject": SUBJECT}, "A", 2)
    one, _t2 = spend.reservation(price, prompts.prompt_chars(opening), spend.FULL_MAX_TOKENS)
    # Room for both openings in flight and $0.20 more: a direct question's
    # reservation (about $0.31) does not fit while they are in flight, and
    # fits easily once they settle (each answer costs about $0.005).
    return world, keep + 2 * one + 0.2


def test_a_question_refused_while_the_opening_holds_the_cap_is_asked_again_when_room_frees(monkeypatch):
    world, cap = _crunch_world(monkeypatch)

    async def go():
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            if kind == "opening":
                await gate.wait()

        world.before_answer = hold
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=cap)
        for _ in range(500):
            if len(world.calls) == 2:
                break
            await asyncio.sleep(0.01)
        saved = await engine.say(cid, "Which would you pick for a two-doctor clinic?", to="A")
        marked = ""
        for _ in range(500):
            st = await state_of(cid)
            marked = next(m for m in st["messages"] if m["id"] == saved["id"])["note"]
            if marked:
                break
            await asyncio.sleep(0.01)
        gate.set()
        return saved, marked, await wait_for(cid, ("done", "paused"))

    saved, marked, end = _run(go())
    q = next(m for m in end["messages"] if m["id"] == saved["id"])
    answers = answers_to(end, saved["id"])
    assert marked == "waiting_cap"
    # The openings settled for far less than they reserved: the question
    # was asked again while the council ran on, and answered.
    assert [m["state"] for m in answers] == ["done"], [(m["state"], m["note"]) for m in answers]
    assert q["note"] == "" and end["council"]["status"] == "done"


def test_control_the_same_question_asked_after_the_opening_settles_is_answered(monkeypatch):
    world, cap = _crunch_world(monkeypatch)

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=cap)
        for _ in range(500):
            st = await state_of(cid)
            if sum(1 for m in st["messages"] if m["kind"] == "opening" and m["state"] == "done") == 2:
                break
            await asyncio.sleep(0.01)
        saved = await engine.say(cid, "Which would you pick for a two-doctor clinic?", to="A")
        return saved, await wait_for(cid, ("done", "paused"))

    saved, end = _run(go())
    assert [m["state"] for m in answers_to(end, saved["id"])] == ["done"]


def _council(cid: str, *, driver: str) -> str:
    store.create_council(tenant="default", asker="owner", council_id=cid, title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=2.0, cap_tokens=1_000_000, close_reserve_usd=0.2,
                         close_reserve_tokens=1000, sealed_view="", settings={}, driver=driver)
    q = store.add_me_message("default", "owner", cid, text="Why?", to="A", author="owner")
    return q["id"]


def _note(cid: str, message_id: str) -> str:
    state = store.load_state("default", "owner", cid)
    return next(m for m in state["messages"] if m["id"] == message_id)["note"]


def test_the_store_asks_a_question_waiting_for_room_again_when_room_may_have_freed():
    token = store.new_driver_token()
    try:
        qid = _council("croom", driver=token)
        turn = dict(kind="full", round_no=1, seat="B", provider="p", model="m", reserve_usd=0.3,
                    reserve_tokens=9000)
        # A call settled for less than it reserved frees room.
        store.mark_waiting("croom", qid, "cap")
        info = store.begin_turn("croom", token, **turn)
        store.finish_turn("croom", info["id"], state="done", text="x", tokens_in=10, tokens_out=10, cost_usd=0.01)
        assert _note("croom", qid) == ""
        # A call settled at its reservation frees nothing.
        store.mark_waiting("croom", qid, "cap")
        info = store.begin_turn("croom", token, **turn)
        store.finish_turn("croom", info["id"], state="done", text="x")  # no usage: counted at its reservation
        assert _note("croom", qid) == "waiting_cap"
        # A new round.
        assert store.set_round("croom", token, 2)
        assert _note("croom", qid) == ""
        # A call cut before it was sent frees what it held.
        store.mark_waiting("croom", qid, "cap")
        info = store.begin_turn("croom", token, **{**turn, "round_no": 2})
        store.cut_message("croom", info["id"], note="daily_limit")
        assert _note("croom", qid) == ""
        # Room is not a free place nor the daily limit: those wait for a
        # driver taking the council or the person's next question.
        store.mark_waiting("croom", qid, "daily_limit")
        assert store.set_round("croom", token, 3)
        assert _note("croom", qid) == "waiting_daily_limit"
        assert store.ask_waiting_again("default", "owner", "croom") is True
        assert _note("croom", qid) == ""
    finally:
        store.forget_token(token)


def test_control_no_live_driver_no_question_is_asked_again_by_the_next_question():
    qid = _council("cnoroom", driver="dead:token")
    store.mark_waiting("cnoroom", qid, "cap")
    # Nobody holds it alive: the caller starts a driver, whose claim asks again.
    assert store.ask_waiting_again("default", "owner", "cnoroom") is False
    assert _note("cnoroom", qid) == "waiting_cap"
    assert store.ask_waiting_again("other", "owner", "cnoroom") is False


def _saved_waiting(cid: str, to: str, reason: str) -> dict:
    """The person's question, saved already marked as waiting: one write,
    so no look of the driver falls between saving and marking it."""
    import time
    import uuid

    with store._connection() as conn, store._immediate(conn):
        rev = store._bump(conn, cid)
        seq = store._next_seq(conn, cid)
        mid = "m" + uuid.uuid4().hex[:16]
        conn.execute("INSERT INTO council_messages (id, council_id, tenant_id, asker, seq, round, kind, author, "
                     "addressed_to, text, state, note, created_at, done_at, rev) "
                     "VALUES (?, ?, 'default', 'owner', ?, 1, 'me', 'owner', ?, 'First?', 'done', ?, ?, ?, ?)",
                     (mid, cid, seq, to, store.WAITING + reason, time.time(), time.time(), rev))
    return {"id": mid}


def _waiting_then_asked(monkeypatch, *, ask_again: bool):
    world = make_world(monkeypatch, 2)
    if not ask_again:
        def held_only(tenant, asker, council_id):
            state = store.load_state(tenant, asker, council_id)
            return bool(state and state["council"]["driver"] and not state["council"].get("orphaned"))

        monkeypatch.setattr(store, "ask_waiting_again", held_only)

    async def go():
        gate = asyncio.Event()

        async def hold(client, kind, round_no):
            if kind == "opening":
                await gate.wait()

        world.before_answer = hold
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        # Both openings in flight: the driver waits for a bell from here on,
        # so the only look after the next question is the one it rings.
        for _ in range(500):
            if len(world.calls) == 2:
                break
            await asyncio.sleep(0.01)
        # A question already waiting, for a reason no settled call ends (no
        # free place when it was saved), written through the store: nothing
        # wakes the driver for it, and the second answer's freed room does
        # not ask it again (that is for questions waiting for the cap).
        first = await asyncio.to_thread(_saved_waiting, cid, "A", "limit")
        second = await engine.say(cid, "And a second?", to="B")
        st = None
        wanted = (first, second) if ask_again else (second,)
        for _ in range(500):
            st = await state_of(cid)
            if all([m for m in answers_to(st, q["id"]) if m["state"] == "done"] for q in wanted) and not [
                    m for m in st["messages"] if m["kind"] == "direct" and m["state"] == "writing"]:
                break
            await asyncio.sleep(0.01)
        gate.set()
        await engine.stop(cid)
        await wait_for(cid, ("paused",))
        return first, second, st

    return _run(go())


def test_the_persons_next_question_asks_a_waiting_question_again(monkeypatch):
    first, second, st = _waiting_then_asked(monkeypatch, ask_again=True)
    assert [m["state"] for m in answers_to(st, second["id"])] == ["done"]
    assert [m["state"] for m in answers_to(st, first["id"])] == ["done"]


def test_control_without_the_re_ask_the_waiting_question_stays_waiting(monkeypatch):
    first, second, st = _waiting_then_asked(monkeypatch, ask_again=False)
    assert [m["state"] for m in answers_to(st, second["id"])] == ["done"]
    assert answers_to(st, first["id"]) == []
    assert next(m for m in st["messages"] if m["id"] == first["id"])["note"] == "waiting_limit"


def test_the_waiting_words_offer_what_works_while_the_council_runs():
    cap = _words("council.direct_waiting.cap")
    assert "asked again" in cap["en"] and "another question" in cap["en"], cap["en"]
    assert "يُطرح مرة أخرى" in cap["ar"] and "سؤالًا آخر" in cap["ar"], cap["ar"]
    for key in ("limit", "daily_limit", "unavailable", "error"):
        words = _words(f"council.direct_waiting.{key}")
        assert "another question" in words["en"] and "سؤالًا آخر" in words["ar"], key


# ── A final view or a round turn whose retry finds no room waits for the raise ──


def _tight_closing_world(monkeypatch):
    world = make_world(monkeypatch, 2)
    for i in range(2):
        world.prices[f"model-{i}"] = (0.01, 100.0)
    price = spend.Price(0.01, 100.0)
    keep, _t = spend.close_reserve([price, price], prompts.close_prompt_bound())
    return world, keep


def _fail_first_close_of_a(gate_b: asyncio.Event):
    seen = {"a": 0}
    b_in = asyncio.Event()

    async def hook(client, kind, round_no):
        if kind != "close":
            return
        if client.config.model == "model-0":
            seen["a"] += 1
            if seen["a"] == 1:
                # Both final views are reserved and sent; then A's read
                # times out: the call may have reached the provider.
                await asyncio.wait_for(b_in.wait(), 5)
                raise LLMError("LLM call failed (network): read timed out", transient=True)
        else:
            b_in.set()
            await gate_b.wait()

    return hook


def test_a_final_view_whose_retry_finds_no_room_waits_and_is_asked_again_after_the_raise(monkeypatch):
    world, keep = _tight_closing_world(monkeypatch)

    async def go():
        gate_b = asyncio.Event()
        # The closing's share and a little: no opening fits, so the council
        # pauses at the cap at once, its share whole.
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=keep + 0.05)
        paused = await wait_for(cid, ("paused",))
        assert paused["council"]["pause_reason"] == "cap"
        world.before_answer = _fail_first_close_of_a(gate_b)
        await engine.close(cid, final_views=True)
        for _ in range(500):
            if (await state_of(cid))["council"]["status"] == "paused":
                break
            await asyncio.sleep(0.01)
        gate_b.set()
        mid = await wait_for(cid, ("paused", "done"))
        page = await engine.read(cid)
        await engine.continue_council(cid, cap_usd=2.0)
        return mid, page, await wait_for(cid, ("paused", "done"))

    mid, page, end = _run(go())
    c = mid["council"]
    reported_over = [m for m in mid["messages"] if m["seat"] and m["state"] == "done" and m["cost_usd"] > 0.2]
    a_mid = [(m["state"], m["note"]) for m in mid["messages"] if m["kind"] == "close" and m["seat"] == "A"]
    a_end = [m for m in end["messages"] if m["kind"] == "close" and m["seat"] == "A"]
    # Nothing reported more than it reserved: the pause says cap, not overrun.
    assert reported_over == []
    assert c["status"] == "paused" and c["pause_reason"] == "cap", c["pause_reason"]
    # The final view is kept unsettled, its first attempt counted.
    assert a_mid == [("cut", "cut_no_room")], a_mid
    assert [m for m in mid["messages"] if m["kind"] == "close" and m["seat"] == "A"][0]["estimated"]
    # What is still kept back no longer pays for it: the page asks for a raise.
    pc = page["council"]
    assert pc["spent_usd"] + pc["reserved_usd"] + pc["share_left_usd"] > pc["cap_usd"]
    # After the raise it is asked again and given; the council ends closed.
    assert [m["state"] for m in a_end] == ["cut", "done"]
    assert _calls(world, "model-0", "close") == 2
    assert end["council"]["status"] == "done" and end["council"]["stop_reason"] == "closed"


def test_control_with_room_for_the_retry_the_final_view_is_given(monkeypatch):
    world, keep = _tight_closing_world(monkeypatch)

    async def go():
        gate_b = asyncio.Event()
        gate_b.set()
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=keep + 0.05)
        await wait_for(cid, ("paused",))
        world.before_answer = _fail_first_close_of_a(gate_b)
        await engine.continue_council(cid, cap_usd=2.0, closing=True)
        return await wait_for(cid, ("paused", "done"))

    end = _run(go())
    a_close = [m for m in end["messages"] if m["kind"] == "close" and m["seat"] == "A"]
    assert end["council"]["status"] == "done" and [m["state"] for m in a_close] == ["done"]
    assert _calls(world, "model-0", "close") == 2


def test_a_round_turn_whose_retry_finds_no_room_waits_for_the_raise_and_is_no_miss(monkeypatch):
    world = make_world(monkeypatch, 2)
    for i in range(2):
        world.prices[f"model-{i}"] = (1.0, 100.0)
    price = spend.Price(1.0, 100.0)
    keep, _t = spend.close_reserve([price, price], prompts.close_prompt_bound())
    opening = prompts.opening_messages({"language": "en", "subject": SUBJECT}, "A", 2)
    one, _t2 = spend.reservation(price, prompts.prompt_chars(opening), spend.FULL_MAX_TOKENS)
    tries = {"a": 0}
    b_in, gate_b = asyncio.Event(), asyncio.Event()

    async def first_times_out(client, kind, round_no):
        if kind != "opening":
            return
        if client.config.model == "model-1":
            b_in.set()
            await gate_b.wait()
            return
        tries["a"] += 1
        if tries["a"] == 1:
            await asyncio.wait_for(b_in.wait(), 5)  # B's opening holds its reservation
            raise LLMError("LLM call failed (network): read timed out", transient=True)

    world.before_answer = first_times_out

    async def go():
        # Both openings fit, a second attempt of one does not while B's is in flight.
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3,
                                 cap_usd=keep + 2 * one + 0.1)
        for _ in range(500):
            if (await state_of(cid))["council"]["status"] == "paused":
                break
            await asyncio.sleep(0.01)
        gate_b.set()
        mid = await wait_for(cid, ("paused",))
        await engine.continue_council(cid, cap_usd=10.0)
        for _ in range(500):
            st = await state_of(cid)
            if [m for m in st["messages"] if m["kind"] == "opening" and m["seat"] == "A" and m["state"] == "done"]:
                break
            await asyncio.sleep(0.01)
        await engine.stop(cid)
        return mid, await wait_for(cid, ("paused",))

    mid, end = _run(go())
    assert mid["council"]["pause_reason"] == "cap"
    assert [(m["state"], m["note"]) for m in mid["messages"] if m["kind"] == "opening" and m["seat"] == "A"] \
        == [("cut", "cut_no_room")]
    assert next(s for s in mid["seats"] if s["letter"] == "A")["misses"] == 0
    assert [m["state"] for m in end["messages"] if m["kind"] == "opening" and m["seat"] == "A"] == ["cut", "done"]


def test_an_overrun_that_ate_the_share_is_still_said_as_one():
    token = store.new_driver_token()
    try:
        store.create_council(tenant="default", asker="owner", council_id="cate", title="t", subject="s",
                             language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                             max_rounds=0, cap_usd=1.0, cap_tokens=1_000_000, close_reserve_usd=0.3,
                             close_reserve_tokens=1000, sealed_view="", settings={}, driver=token)
        assert store.cap_reason("cate") == "cap"
        info = store.begin_turn("cate", token, kind="full", round_no=1, seat="A", provider="p", model="m",
                                reserve_usd=0.2, reserve_tokens=100)
        store.finish_turn("cate", info["id"], state="done", text="x", tokens_in=10, tokens_out=10, cost_usd=0.9)
        c = store.load_state("default", "owner", "cate")["council"]
        assert c["pause_reason"] == "overrun" and store.cap_reason("cate") == "overrun"
        # A raise that makes the share whole again ends it.
        assert store.resume("default", "owner", "cate", token, own=token, cap_usd=3.0)
        assert store.cap_reason("cate") == "cap"
    finally:
        store.forget_token(token)
