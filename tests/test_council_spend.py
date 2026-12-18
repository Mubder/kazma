"""A council never spends past its cap, and can always pay for its closing.

COUNCIL_PLAN.md Part 7.1, stage 1:

* nine calls reserving at once cannot pass the cap together: the guarded
  ``UPDATE`` lets exactly as many through as fit (control: with the guard
  taken out, all nine pass and the cap is overspent);
* the closing's share is held back from the start, so a council stopped by
  its cap can still close (control: with no share kept, the closing is
  refused);
* a model with no known price is held by its tokens, and the total says
  "at least";
* at the cap a running council pauses and asks; it does not stop.
"""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from kazma_core.council import engine, prompts, spend, store

from tests._council_world import make_world, seats_of, wait_for


#: A driver token this process holds: its calls in flight read as held,
#: never as a dead driver's cut calls (``store._as_read``).
D = store.new_driver_token()


def _council(*, cap_usd=1.0, cap_tokens=1_000_000, close_usd=0.0, close_tokens=0, unlimited=False) -> str:
    cid = "c" + str(time.monotonic_ns())[-12:]
    store.create_council(tenant="default", asker="owner", council_id=cid, title="t", subject="s", language="en",
                         seats=[{"letter": x, "provider": "p", "model": f"m{x}"} for x in "ABCDEFGHI"],
                         max_rounds=0, cap_usd=cap_usd, cap_tokens=cap_tokens, close_reserve_usd=close_usd,
                         close_reserve_tokens=close_tokens, sealed_view="", settings={}, driver=D, cap_unlimited=unlimited)
    return cid


def _nine_at_once(cid: str, usd: float, tokens: int = 100) -> list[dict | None]:
    barrier = threading.Barrier(9)
    out: list[dict | None] = [None] * 9

    def one(i: int) -> None:
        barrier.wait()
        out[i] = store.begin_turn(cid, D, kind="opening", round_no=1, seat="ABCDEFGHI"[i], provider="p",
                                  model="m", reserve_usd=usd, reserve_tokens=tokens)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(9)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return out


@pytest.mark.parametrize(("usd", "tokens", "fit"), [(3, 100, 6), (1, 600_000, 8), (3, 600_000, 6)])
def test_unlimited_reserves_and_counts_all_nine_calls(usd, tokens, fit):
    limited = _council(cap_usd=20, cap_tokens=5_000_000)
    assert sum(m is not None for m in _nine_at_once(limited, usd, tokens)) == fit
    cid = _council(cap_usd=20, cap_tokens=5_000_000, unlimited=True)
    calls = _nine_at_once(cid, usd, tokens)
    assert all(calls)
    state = store.load_state("default", "owner", cid)
    assert len(state["messages"]) == 9
    assert (state["council"]["reserved_usd"], state["council"]["reserved_tokens"]) == (9 * usd, 9 * tokens)
    assert all((m["reserved_usd"], m["reserved_tokens"]) == (usd, tokens) for m in state["messages"])
    # One retry and one missing usage report still count at the reservation.
    assert store.next_attempt(cid, calls[0]["id"], D, reserve_usd=usd, reserve_tokens=tokens, sent=True) == "ok"
    for i, call in enumerate(calls):
        usage = {"tokens_in": tokens, "tokens_out": 1, "cost_usd": usd + 1} if i else {}
        assert store.finish_turn(cid, call["id"], state="done", **usage)
    state = store.load_state("default", "owner", cid)
    c = state["council"]
    assert (c["spent_usd"], c["spent_tokens"]) == (10 * usd + 8, 10 * tokens + 8)
    assert c["estimated"] and c["reserved_usd"] == c["reserved_tokens"] == 0
    assert c["status"] == "running" and not c["overran"] and not c["pause_reason"]


def test_nine_calls_at_once_cannot_pass_the_cap():
    cid = _council(cap_usd=1.0, close_usd=0.2)
    got = _nine_at_once(cid, 0.25)
    # 1.00 less 0.20 kept for the closing leaves room for three calls of 0.25.
    assert sum(1 for g in got if g is not None) == 3
    council = store.load_state("default", "owner", cid)["council"]
    assert council["reserved_usd"] == pytest.approx(0.75)
    assert council["spent_usd"] + council["reserved_usd"] <= council["cap_usd"] - council["close_reserve_usd"]


def test_control_without_the_guard_nine_calls_overspend(monkeypatch):
    monkeypatch.setattr(store, "_CAP_GUARD", ":usd = :usd AND :tokens = :tokens AND :closing = :closing")
    cid = _council(cap_usd=1.0, close_usd=0.2)
    got = _nine_at_once(cid, 0.25)
    assert all(g is not None for g in got)
    assert store.load_state("default", "owner", cid)["council"]["reserved_usd"] > 1.0


def test_the_tokens_cap_holds_a_model_with_no_price():
    cid = _council(cap_usd=1.0, cap_tokens=1000)
    first = store.begin_turn(cid, D, kind="opening", round_no=1, seat="A", provider="p", model="m",
                             reserve_usd=0.0, reserve_tokens=900, priced=False)
    second = store.begin_turn(cid, D, kind="opening", round_no=1, seat="B", provider="p", model="m",
                              reserve_usd=0.0, reserve_tokens=200, priced=False)
    assert first is not None and second is None
    store.finish_turn(cid, first["id"], state="done", text="x", tokens_in=300, tokens_out=100, cost_usd=None)
    council = store.load_state("default", "owner", cid)["council"]
    assert council["spent_tokens"] == 400 and council["unpriced"] == 1 and council["reserved_tokens"] == 0


def test_the_closing_is_paid_for_from_the_start():
    cid = _council(cap_usd=1.0, close_usd=0.3)
    while store.begin_turn(cid, D, kind="full", round_no=2, seat="A", provider="p", model="m",
                           reserve_usd=0.1, reserve_tokens=10) is not None:
        pass
    council = store.load_state("default", "owner", cid)["council"]
    assert council["reserved_usd"] == pytest.approx(0.7)
    # Rounds can take no more, and the closing still can.
    assert store.ask_to_close("default", "owner", cid) == "closing"
    closing = store.begin_turn(cid, D, kind="close", round_no=2, seat="A", provider="p", model="m",
                               reserve_usd=0.3, reserve_tokens=10, closing=True)
    assert closing is not None
    # Control: with nothing kept back, the rounds take it all and the closing
    # is refused.
    bare = _council(cap_usd=1.0, close_usd=0.0)
    while store.begin_turn(bare, D, kind="full", round_no=2, seat="A", provider="p", model="m",
                           reserve_usd=0.1, reserve_tokens=10) is not None:
        pass
    assert store.ask_to_close("default", "owner", bare) == "closing"
    assert store.begin_turn(bare, D, kind="close", round_no=2, seat="A", provider="p", model="m",
                            reserve_usd=0.3, reserve_tokens=10, closing=True) is None


def test_the_closing_prompt_stays_within_the_bound_it_reserves():
    seats = [{"letter": x, "provider": "p", "model": f"m{x}", "label": f"m{x}", "status": "active"}
             for x in "ABCDEFGHI"]
    huge = "و" * 50_000
    state = {
        "council": {"language": "ar", "subject": huge},
        "seats": seats,
        "messages": [{"seq": 1, "kind": "full", "state": "done", "seat": "A", "round": 2, "text": huge,
                      "gist": huge, "addressed_to": ""}],
    }
    summaries = [{"number": n, "name": "ن" * 40, "statement": huge, "stances": {x: {"stance": "agree"}
                                                                                for x in "ABCDEFGHI"}}
                 for n in range(1, store.MAX_POINTS + 1)]
    messages = prompts.close_messages(state, summaries, "A")
    assert prompts.prompt_chars(messages) <= prompts.close_prompt_bound()


def test_at_the_cap_a_running_council_pauses_and_asks(monkeypatch):
    world = make_world(monkeypatch, 3)
    price = spend.Price(1.0, 2.0)  # the stand-in clients' price
    close_usd, _t = spend.close_reserve([price] * 3, prompts.close_prompt_bound())
    opening = prompts.opening_messages({"language": "en", "subject": "Should we?"}, "A", 3)
    one, _t = spend.reservation(price, prompts.prompt_chars(opening), spend.FULL_MAX_TOKENS)

    async def slow_opening(client, kind, round_no):
        if kind == "opening":
            await asyncio.sleep(0.3)  # each opening holds its reservation while the others ask

    world.before_answer = slow_opening

    async def go():
        # Room for the closing and one opening's worst case, not two.
        cid = await engine.start(subject="Should we?", seats=seats_of(world, 3), max_rounds=6,
                                 cap_usd=close_usd + 1.5 * one)
        return await wait_for(cid, ("paused", "done"))

    state = asyncio.run(go())
    council = state["council"]
    assert council["status"] == "paused" and council["pause_reason"] == "cap"
    assert council["spent_usd"] + council["reserved_usd"] <= council["cap_usd"] + 1e-9
    # Close now: the final views are paid from the part kept back.

    async def close():
        await engine.close(council["id"], final_views=True)
        return await wait_for(council["id"], ("done",))

    done = asyncio.run(close())
    finals = [m for m in done["messages"] if m["kind"] == "close" and m["state"] == "done"]
    assert len(finals) == 3
    assert done["council"]["spent_usd"] <= done["council"]["cap_usd"] + 1e-9


def test_the_estimate_says_at_least_for_a_model_with_no_price():
    priced = spend.Price(3.0, 15.0)
    known = spend.estimate([priced, priced, priced], rounds=3, subject_chars=400)
    some = spend.estimate([priced, None, priced], rounds=3, subject_chars=400)
    assert not known["at_least"] and some["at_least"] and some["usd"] < known["usd"]
    more = spend.estimate([priced] * 3, rounds=6, subject_chars=400)
    arabic = spend.estimate([priced] * 3, rounds=3, subject_chars=400, language="ar")
    assert more["usd"] > known["usd"] and arabic["usd"] > known["usd"]
    nine = spend.estimate([priced] * 9, rounds=3, subject_chars=400)
    assert nine["usd"] > 3 * known["usd"]
