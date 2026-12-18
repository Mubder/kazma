"""A council's cap holds against everything a provider can charge.

One rule: a call's cost is counted the moment it can have been incurred, at
its worst case (its reservation), and corrected only by a real usage report.

* A seat's call is never retried inside the client for a cut-off answer
  (``finish_reason`` "length"): the cut answer is the turn's answer, and
  one attempt is what was reserved (control: the same client called
  outside a council's bound retries at twice the limit and bills both).
* What a call reports beyond its reservation is still counted; when that
  overrun eats the share kept back for the closing, the council pauses and
  says so (``overrun``), never silently at the cap (control: without the
  re-check it goes on into the next round).
* A call cut by Stop, a restart, a fault, a timeout or a network failure,
  and each attempt of a retried call, is counted at its reservation, marked
  an estimate: a Stop/Continue loop cannot send more than the cap pays for
  (control: counting a cut call as $0, the old rule, lets the loop past it).
* A reply with no usage is counted at its reservation, marked an estimate,
  never as an exact $0 (control: a reply with usage is exact).
* A send whose connection never opened (``ConnectError``,
  ``ConnectTimeout``, ``PoolTimeout``) counts nothing, also when the client
  wrapped it (``__cause__``); the next attempt is the only one counted
  (control: a read that timed out after the request left may have been
  sent, and is counted at its reservation).
* The page's total and each seat's cost are the store's, and a priced seat
  with a cut turn never reads "no price".
* Continue refuses a raised cap that leaves no room for the closing; the
  estimate refuses a model the person may not use.

Every model here is a scripted stand-in or a real client over a stand-in
HTTP transport: no provider is called.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from kazma_core.council import engine, spend, store, view
from kazma_core.llm_provider import LLMError

from tests._council_world import default_answer, kind_of, make_world, real_client, seats_of, wait_for

SUBJECT = "Should a small clinic move its booking to a cloud service?"


def _run(coro):
    return asyncio.run(coro)


async def _state(cid: str) -> dict:
    from kazma_core.spaces.scope import require_scope

    s = require_scope()
    return await asyncio.to_thread(store.load_state, s.space_id, s.asker, cid)


def _real_client(provider: str, model: str, http_log: list, *, answer=None, price=(10.0, 40.0)):
    """A real ``LLMProvider`` (the OpenAI-compatible client most providers
    use) over a stand-in HTTP transport. *answer(call_no, cap, kind, round)*
    gives ``(content, finish_reason, usage or None)``."""
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    cfg = LLMConfig(base_url=f"https://{provider}.example.invalid/v1", api_key="demo-key-not-real",
                    model=model, max_tokens=8192, input_cost_per_1m=price[0], output_cost_per_1m=price[1])
    client = LLMProvider(cfg)

    class FakeHTTP:
        async def post(self, url, json):
            mine = [c for c in http_log if c["model"] == model]
            cap = int(json.get("max_tokens") or json.get("max_completion_tokens") or 0)
            http_log.append({"model": model, "max_tokens": cap})
            kind, round_no = kind_of(json["messages"])
            content, finish, usage = answer(len(mine) + 1, cap, kind, round_no)
            r = MagicMock()
            r.raise_for_status = MagicMock()
            r.status_code = 200
            body = {"choices": [{"message": {"content": content}, "finish_reason": finish}]}
            if usage is not None:
                body["usage"] = usage
            r.json = MagicMock(return_value=body)
            return r

    client._get_client = AsyncMock(return_value=FakeHTTP())
    return client


def _cut_first(call_no, cap, kind, round_no):
    """Every first call is cut at max_tokens ("length"), billed in full."""
    if call_no % 2 == 1:
        return "partial answer", "length", {"prompt_tokens": 400, "completion_tokens": cap}
    return default_answer("m", kind, round_no), "stop", {"prompt_tokens": 400, "completion_tokens": cap}


# ── 1. No hidden retry for a cut-off answer; overruns counted ───────────


def test_a_seat_call_is_never_retried_for_length_and_its_cut_answer_is_the_turn(monkeypatch):
    world = make_world(monkeypatch, 2)
    http_log: list = []
    monkeypatch.setattr(world, "get_client_by_provider",
                        lambda provider, model=None: _real_client(provider, str(model), http_log, answer=_cut_first))

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=0.80)
        return await wait_for(cid, ("paused", "done"))

    state = _run(go())
    c = state["council"]
    assert http_log and all(x["max_tokens"] in (spend.FULL_MAX_TOKENS, spend.CLOSE_MAX_TOKENS,
                                                 spend.DIRECT_MAX_TOKENS) for x in http_log), http_log
    openings = [m for m in state["messages"] if m["kind"] == "opening" and m["state"] == "done"]
    assert len(openings) == 2
    assert all(m["tokens_out"] == spend.FULL_MAX_TOKENS for m in openings), [m["tokens_out"] for m in openings]
    assert all("cut_by_length" in m["note"] for m in openings)
    assert all(m["text"] == "partial answer" for m in openings)
    assert c["spent_usd"] + c["reserved_usd"] <= c["cap_usd"] + 1e-9, (c["spent_usd"], c["cap_usd"])


def test_control_outside_a_council_the_client_retries_a_cut_answer_at_twice_the_limit():
    http_log: list = []
    client = _real_client("prov0", "model-0", http_log, answer=_cut_first)
    response = _run(client.chat([{"role": "user", "content": "hello"}], max_tokens=4096))
    assert [x["max_tokens"] for x in http_log] == [4096, 8192]
    assert response.finish_reason == "stop" and response.usage["completion_tokens"] == 4096 + 8192


def _overrun(call_no, cap, kind, round_no):
    """A provider that bills far past the call's limit."""
    return default_answer("m", kind, round_no), "stop", {"prompt_tokens": 60_000, "completion_tokens": 6 * cap}


def _start_overrun(monkeypatch, *, recheck: bool = True):
    world = make_world(monkeypatch, 2)
    http_log: list = []
    monkeypatch.setattr(world, "get_client_by_provider",
                        lambda provider, model=None: _real_client(provider, str(model), http_log, answer=_overrun))
    if not recheck:
        monkeypatch.setattr(store, "_closing_share_whole", lambda conn, council_id: True)

    async def go():
        # Two openings billed about $1.58 each leave less than the closing's
        # share of a $3.30 cap.
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=6, cap_usd=3.3)
        return await wait_for(cid, ("paused", "done"))

    return _run(go()), http_log


def test_an_overrun_is_counted_and_a_council_whose_closing_share_it_ate_says_so(monkeypatch):
    state, _log = _start_overrun(monkeypatch)
    c = state["council"]
    done = [m for m in state["messages"] if m["seat"] and m["state"] == "done"]
    # Every reported token is counted, beyond what the call reserved.
    assert done and all(m["cost_usd"] > 0 and not m["estimated"] for m in done)
    assert c["spent_usd"] == pytest.approx(sum(m["cost_usd"] for m in done), rel=1e-6)
    # It paused as soon as the closing's share was no longer whole, and says why.
    assert c["status"] == "paused" and c["pause_reason"] == "overrun", (c["status"], c["pause_reason"])
    assert c["spent_usd"] > c["cap_usd"] - c["close_reserve_usd"]


def test_control_without_the_closing_share_recheck_it_pauses_silently_at_the_cap(monkeypatch):
    state, _log = _start_overrun(monkeypatch, recheck=False)
    assert state["council"]["pause_reason"] == "cap"


def test_close_after_an_overrun_says_so_instead_of_pausing_silently_at_the_cap(monkeypatch):
    state, _log = _start_overrun(monkeypatch)
    cid = state["council"]["id"]

    async def close():
        refused = None
        try:
            await engine.close(cid, final_views=True)
        except engine.CouncilRefused as exc:
            refused = exc.code
        return refused, await wait_for(cid, ("paused", "done"))

    refused, after = _run(close())
    c = after["council"]
    # The share kept for the final views is no longer whole: closing with
    # them is refused until the cap is raised, and the pause still says why.
    assert refused == "cap_too_low"
    assert c["status"] == "paused" and c["pause_reason"] == "overrun", c["pause_reason"]


# ── 2. Every call sent is counted ───────────────────────────────────────


def _stop_continue_loop(monkeypatch):
    world = make_world(monkeypatch, 3)

    async def go():
        gate = asyncio.Event()

        async def slow(client, kind, round_no):
            await gate.wait()  # the request reached the provider; the model is still writing

        world.before_answer = slow
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 3), max_rounds=3, cap_usd=0.06)
        for _loop in range(5):
            for _ in range(100):
                await asyncio.sleep(0.01)
                if len(world.calls) >= 3 * (_loop + 1):
                    break
            await engine.stop(cid)
            try:
                await engine.continue_council(cid)
            except engine.CouncilRefused:
                pass
        await asyncio.sleep(0.2)
        await engine.stop(cid)
        return await _state(cid)

    return world, _run(go())


def _worst_case_of_one_opening() -> float:
    from kazma_core.council import prompts

    opening = prompts.opening_messages({"language": "en", "subject": SUBJECT}, "A", 3)
    return spend.reservation(spend.Price(1.0, 2.0), prompts.prompt_chars(opening), spend.FULL_MAX_TOKENS)[0]


def test_a_stop_continue_loop_counts_every_call_sent_and_cannot_pass_the_cap(monkeypatch):
    world, state = _stop_continue_loop(monkeypatch)
    c = state["council"]
    cut = [m for m in state["messages"] if m["state"] == "cut"]
    assert cut and all(m["cost_usd"] > 0 and m["estimated"] for m in cut), cut
    assert c["spent_usd"] == pytest.approx(sum(m["cost_usd"] for m in state["messages"]), rel=1e-6)
    assert c["spent_usd"] + c["reserved_usd"] <= c["cap_usd"] + 1e-9
    # What was sent is at most what the cap pays for, at the worst case.
    assert len(world.calls) * _worst_case_of_one_opening() <= c["cap_usd"] + 1e-9, len(world.calls)
    page = view.page_state(state)
    assert page["council"]["estimated"] is True and page["council"]["at_least"] is False
    assert all(s["cost_known"] for s in page["seats"]), "a priced seat reads 'no price'"
    assert sum(s["cost_usd"] for s in page["seats"]) == pytest.approx(c["spent_usd"], rel=1e-6)


def test_control_counting_a_cut_call_as_nothing_lets_the_loop_send_past_the_cap(monkeypatch):
    monkeypatch.setattr(store, "_count_cut", lambda conn, council_id, m: (0.0, 0))
    world, state = _stop_continue_loop(monkeypatch)
    assert state["council"]["spent_usd"] == 0
    assert len(world.calls) * _worst_case_of_one_opening() > state["council"]["cap_usd"]


@pytest.mark.parametrize("fault,sent", [
    (LLMError("upstream timed out", transient=True), True),
    (LLMError("the model refused this", kind="content_refused"), True),
    (TimeoutError("read timed out"), True),
    (LLMError("Not sent: the daily limit is reached.", kind="daily_limit"), False),
])
def test_a_failed_call_is_counted_at_its_reservation_when_it_can_have_been_sent(monkeypatch, fault, sent):
    world = make_world(monkeypatch, 2)
    world.faults["model-0"] = fault

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        return await wait_for(cid, ("paused", "done"))

    state = _run(go())
    a = [m for m in state["messages"] if m["seat"] == "A"]
    assert a
    if sent:
        assert all(m["cost_usd"] > 0 and m["estimated"] for m in a), [(m["state"], m["cost_usd"]) for m in a]
    else:
        assert all(m["cost_usd"] == 0 and not m["estimated"] for m in a)


def test_a_retried_attempt_is_counted_and_the_second_reserves_anew(monkeypatch):
    world = make_world(monkeypatch, 2)
    tries = {"n": 0}

    async def first_times_out(client, kind, round_no):
        if client.config.model == "model-0" and kind == "opening":
            tries["n"] += 1
            if tries["n"] == 1:
                raise TimeoutError("read timed out")

    world.before_answer = first_times_out

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        return await wait_for(cid, ("done",))

    state = _run(go())
    opening = next(m for m in state["messages"] if m["seat"] == "A" and m["kind"] == "opening")
    assert tries["n"] == 2 and opening["state"] == "done"
    assert opening["estimated"], "the first attempt is counted at its worst case"
    assert opening["cost_usd"] > (100 * 1.0 + 50 * 2.0) / 1_000_000


# ── 3. A reply with no usage ────────────────────────────────────────────


@pytest.mark.parametrize("with_usage", [False, True])
def test_a_reply_with_no_usage_is_counted_at_its_reservation_as_an_estimate(monkeypatch, with_usage):
    world = make_world(monkeypatch, 2)
    http_log: list = []

    def answer(call_no, cap, kind, round_no):
        usage = {"prompt_tokens": 300, "completion_tokens": 200} if with_usage else None
        return default_answer("m", kind, round_no), "stop", usage

    monkeypatch.setattr(world, "get_client_by_provider", lambda provider, model=None: _real_client(
        provider, str(model), http_log, answer=answer, price=(15.0, 75.0)))

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=4.0)
        return await wait_for(cid, ("paused", "done"))

    state = _run(go())
    done = [m for m in state["messages"] if m["seat"] and m["state"] == "done"]
    assert done
    if with_usage:  # control: a real report is exact
        assert all(not m["estimated"] and m["cost_usd"] == pytest.approx((300 * 15 + 200 * 75) / 1e6)
                   for m in done)
        assert not state["council"]["estimated"]
    else:
        assert all(m["estimated"] and m["cost_usd"] > 0.05 and m["cost_known"] for m in done)
        assert state["council"]["estimated"] and state["council"]["spent_usd"] > 0


# ── Small: the cap on Continue, the estimate's models ───────────────────


def test_continue_refuses_a_raised_cap_that_leaves_no_room_for_the_closing(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3)
        await engine.stop(cid)
        council = (await _state(cid))["council"]
        with pytest.raises(engine.CouncilRefused) as refused:
            await engine.continue_council(cid, cap_usd=council["close_reserve_usd"] / 2)
        await engine.continue_council(cid, cap_usd=3.0)  # control: room enough
        return refused.value.code, await wait_for(cid, ("done", "paused"))

    code, state = _run(go())
    assert code == "cap_too_low"
    assert state["council"]["cap_usd"] == 3.0


def test_the_estimate_refuses_a_model_the_person_may_not_use(monkeypatch):
    from kazma_core.council import choice
    from kazma_core.spaces import person_models

    make_world(monkeypatch, 2)
    monkeypatch.setattr(choice, "_price", lambda registry, provider, model: spend.Price(1.0, 2.0))
    monkeypatch.setattr(person_models, "refusal", lambda ref, person=None: "not yours" if ref.endswith("model-1") else None)
    with pytest.raises(choice.ChoiceRefused) as refused:
        choice.estimate_choice(["prov0:model-0", "prov1:model-1"], ["prov0:model-0"])
    assert refused.value.refs == ["prov1:model-1"]
    got = choice.estimate_choice(["prov0:model-0"], ["prov0:model-0", "prov1:model-1"])  # control
    assert got["adds"]["prov1:model-1"] is None and got["rounds"]["3"]["usd"] > 0


# ── 4. A send that never connected counts nothing ───────────────────────


_NEVER_CONNECTED = [httpx.ConnectError("[WinError 10061] connection refused"),
                    httpx.ConnectTimeout("connect timed out"), httpx.PoolTimeout("no free connection")]


def _after_the_opening_waits() -> tuple[asyncio.Event, Callable[[str], Awaitable[None]]]:
    """A ``before`` for ``real_client``: every call after the opening waits
    for the event, so the instant stand-ins never run the council past its
    opening before the test has read it (``paused_after_opening``)."""
    stopped = asyncio.Event()

    async def before(kind: str) -> None:
        if kind != "opening":
            await stopped.wait()

    return stopped, before


def _first_post_fails(monkeypatch, first: BaseException) -> tuple[dict, list]:
    world = make_world(monkeypatch, 2)
    http_log: list = []

    def answer(call_no, cap, kind, round_no):
        return default_answer("m", kind, round_no), "stop", {"prompt_tokens": 400, "completion_tokens": 300}

    stopped, before = _after_the_opening_waits()
    # A direct client (no gateway): each model's first post fails.
    monkeypatch.setattr(world, "get_client_by_provider",
                        lambda provider, model=None: real_client(provider, str(model), http_log, answer=answer,
                                                                 first_post=first, before=before))

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=2.0)
        for _ in range(500):
            st = await _state(cid)
            if sum(1 for m in st["messages"] if m["kind"] == "opening" and m["state"] == "done") == 2:
                break
            await asyncio.sleep(0.01)
        await engine.stop(cid)
        stopped.set()
        return await wait_for(cid, ("paused",))

    return _run(go()), http_log


@pytest.mark.parametrize("first", _NEVER_CONNECTED, ids=lambda e: type(e).__name__)
def test_a_send_that_never_connected_counts_nothing(monkeypatch, first):
    state, http_log = _first_post_fails(monkeypatch, first)
    one_call = (400 * 10.0 + 300 * 40.0) / 1e6
    openings = [m for m in state["messages"] if m["kind"] == "opening" and m["state"] == "done"]
    assert len(openings) == 2
    for m in openings:
        # Two posts: the first never left this machine; the second is the
        # only one that can be billed, and the only one counted.
        assert len([c for c in http_log if c["model"] == m["model_asked"] and c["kind"] == "opening"]) == 2
        assert m["cost_usd"] == pytest.approx(one_call) and not m["estimated"], (m["cost_usd"], m["estimated"])


def test_control_a_read_that_timed_out_after_sending_is_counted_at_its_reservation(monkeypatch):
    state, _log = _first_post_fails(monkeypatch, httpx.ReadTimeout("read timed out"))
    one_call = (400 * 10.0 + 300 * 40.0) / 1e6
    openings = [m for m in state["messages"] if m["kind"] == "opening" and m["state"] == "done"]
    assert len(openings) == 2
    assert all(m["cost_usd"] > one_call * 3 and m["estimated"] for m in openings)


@pytest.mark.parametrize("first", _NEVER_CONNECTED, ids=lambda e: type(e).__name__)
def test_a_gateway_send_that_never_connected_goes_direct_once_and_is_counted_once(monkeypatch, first):
    import kazma_core.llm_gateway as gateway

    world = make_world(monkeypatch, 2)
    http_log: list = []

    def answer(call_no, cap, kind, round_no):
        return default_answer("m", kind, round_no), "stop", {"prompt_tokens": 400, "completion_tokens": 300}

    monkeypatch.setattr(gateway, "resolve_generic_egress",
                        lambda base, key: ("http://127.0.0.1:4000/v1", "demo-gateway-key", True))
    monkeypatch.setattr(gateway, "get_litellm_gateway", lambda: SimpleNamespace(fallback_direct=True))
    stopped, before = _after_the_opening_waits()
    monkeypatch.setattr(world, "get_client_by_provider",
                        lambda provider, model=None: real_client(provider, str(model), http_log, answer=answer,
                                                                 first_post=first, before=before))

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=2.0)
        for _ in range(500):
            st = await _state(cid)
            if sum(1 for m in st["messages"] if m["kind"] == "opening" and m["state"] == "done") == 2:
                break
            await asyncio.sleep(0.01)
        await engine.stop(cid)
        stopped.set()
        return await wait_for(cid, ("paused",))

    state = _run(go())
    openings = [m for m in state["messages"] if m["kind"] == "opening" and m["state"] == "done"]
    one_call = (400 * 10.0 + 300 * 40.0) / 1e6
    assert len(openings) == 2
    for m in openings:
        assert len([c for c in http_log if c["model"] == m["model_asked"] and c["kind"] == "opening"]) == 2
        assert m["cost_usd"] == pytest.approx(one_call) and not m["estimated"]


def test_never_connected_reads_the_error_a_failure_was_raised_from():
    from kazma_core.council.engine import _not_sent
    from kazma_core.llm_provider import _may_send_again, never_connected

    def wrapped(cause: BaseException) -> LLMError:
        try:
            raise LLMError(f"LLM call failed (network): {cause}", transient=True) from cause
        except LLMError as exc:
            return exc

    for cause in _NEVER_CONNECTED + [ConnectionRefusedError("refused")]:
        assert never_connected(cause) and _not_sent(wrapped(cause)), cause
    # Control: a read that timed out, a reset and a plain error may have been sent.
    for cause in (httpx.ReadTimeout("x"), httpx.ReadError("x"), TimeoutError("x"), ValueError("x")):
        assert not never_connected(cause) and not _not_sent(wrapped(cause)), cause
    # The first transport error decides: a read timeout raised while handling a
    # refused connection (a gateway, then the direct send) may have been sent.
    try:
        try:
            raise httpx.ConnectError("gateway refused")
        except httpx.ConnectError:
            raise httpx.ReadTimeout("the direct send timed out")  # noqa: B904 - its context, not its cause
    except httpx.ReadTimeout as read:
        assert not _not_sent(wrapped(read))
    # Outside a council's bound the client may always send again.
    assert _may_send_again(httpx.ReadTimeout("x")) and _may_send_again()
