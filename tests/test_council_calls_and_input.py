"""A council seat's call is sent once per attempt, and a council's input is
checked before anything is resolved.

* Inside a council's bound the client sends its request once: no second
  send for a cut-off answer (twice the limit) and no direct send after the
  LiteLLM gateway timed out on a request that may have reached the
  provider. The engine's own next attempt, with a reservation of its own,
  is the only second send, so every send is counted (control: outside the
  bound the same client sends again directly, and every other kind of work
  keeps its cut-answer retry; the bound does not reach a concurrent call
  on the same client).
* ``start`` counts the seats it is sent before it resolves any of them.
* A model known to bill its thinking outside its output limit is held for
  that thinking too, in each call and in the closing's share.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from kazma_core.call_bounds import BOUNDS, bound_call
from kazma_core.council import engine, spend

from tests._council_world import default_answer, make_world, real_client, seats_of, state_of

SUBJECT = "Should a small clinic move its booking to a cloud service?"


def _run(coro):
    return asyncio.run(coro)


# ── One send per attempt ──


def _through_the_gateway(monkeypatch):
    import kazma_core.llm_gateway as gateway

    # The install sends the generic client's calls through its LiteLLM proxy,
    # with "go direct when the proxy fails" on (llm_gateway).
    monkeypatch.setattr(gateway, "resolve_generic_egress",
                        lambda base, key: ("http://127.0.0.1:4000/v1", "demo-gateway-key", True))
    monkeypatch.setattr(gateway, "get_litellm_gateway", lambda: SimpleNamespace(fallback_direct=True))


def _exact(call_no, cap, kind, round_no):
    return default_answer("m", kind, round_no), "stop", {"prompt_tokens": 400, "completion_tokens": 300}


def test_a_gateway_timeout_on_a_seat_is_never_resent_inside_the_client_and_every_send_is_counted(monkeypatch):
    world = make_world(monkeypatch, 2)
    http_log: list = []
    _through_the_gateway(monkeypatch)
    monkeypatch.setattr(world, "get_client_by_provider", lambda provider, model=None: real_client(
        provider, str(model), http_log, answer=_exact, first_post=httpx.ReadTimeout("gateway read timed out")))

    async def go():
        cid = await engine.start(subject=SUBJECT, seats=seats_of(world, 2), max_rounds=3, cap_usd=2.0)
        for _ in range(300):
            st = await state_of(cid)
            if len([m for m in st["messages"] if m["kind"] == "opening" and m["state"] == "done"]) == 2:
                break
            await asyncio.sleep(0.01)
        state = await state_of(cid)
        await engine.stop(cid)
        return state

    state = _run(go())
    openings = [m for m in state["messages"] if m["kind"] == "opening" and m["state"] == "done"]
    assert len(openings) == 2
    one_call = (400 * 10.0 + 300 * 40.0) / 1e6
    for m in openings:
        posts = [c for c in http_log if c["model"] == m["model_asked"] and c["kind"] == "opening"]
        # The first send timed out (it may have been billed); the engine's
        # second attempt is the second send. Both are counted: the first at
        # its worst case, so the total reads "up to".
        assert len(posts) == 2, posts
        assert m["cost_usd"] > one_call and m["estimated"], (m["cost_usd"], m["estimated"])


def test_control_outside_a_council_the_client_goes_direct_after_a_gateway_timeout(monkeypatch):
    _through_the_gateway(monkeypatch)
    http_log: list = []
    client = real_client("prov0", "model-0", http_log, answer=_exact,
                         first_post=httpx.ReadTimeout("gateway read timed out"))
    response = _run(client.chat([{"role": "user", "content": "hello"}], max_tokens=1024))
    assert len(http_log) == 2 and response.content


def test_a_seat_bound_sends_once_where_a_connection_never_opened_it_may_still_go_direct(monkeypatch):
    _through_the_gateway(monkeypatch)
    http_log: list = []
    client = real_client("prov0", "model-0", http_log, answer=_exact,
                         first_post=httpx.ConnectError("the proxy is not listening"))

    async def go():
        with bound_call("council_seat"):
            return await client.chat([{"role": "user", "content": "hello"}], max_tokens=1024)

    response = _run(go())
    # Nothing reached the provider through the proxy: the direct send is the first.
    assert len(http_log) == 2 and response.content


def _cut_client(http_log: list):
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    client = LLMProvider(LLMConfig(base_url="https://prov.example.invalid/v1", api_key="demo-key-not-real",
                                   model="m", max_tokens=8192, input_cost_per_1m=1.0, output_cost_per_1m=2.0))

    class FakeHTTP:
        async def post(self, url, json):
            cap = int(json.get("max_tokens") or json.get("max_completion_tokens") or 0)
            http_log.append(cap)
            await asyncio.sleep(0.01)
            r = MagicMock()
            r.raise_for_status = MagicMock()
            r.status_code = 200
            finish = "length" if cap == 4096 else "stop"
            r.json = MagicMock(return_value={"choices": [{"message": {"content": "x"}, "finish_reason": finish}],
                                             "usage": {"prompt_tokens": 1, "completion_tokens": cap}})
            return r

    client._get_client = AsyncMock(return_value=FakeHTTP())
    return client


@pytest.mark.parametrize("work", sorted(w for w in BOUNDS if not w.startswith("council_")))
def test_every_other_work_keeps_its_cut_answer_retry(work):
    log: list = []
    client = _cut_client(log)

    async def go():
        with bound_call(work):
            return await client.chat([{"role": "user", "content": "hi"}], max_tokens=4096)

    asyncio.run(go())
    assert log == [4096, 8192], (work, log)


def test_every_council_work_sends_once():
    assert [w for w in BOUNDS if w.startswith("council_") and not BOUNDS[w].send_once] == []


def test_a_council_bound_does_not_reach_a_concurrent_call_on_the_same_client():
    log_council: list = []
    client = _cut_client(log_council)

    async def go():
        async def council_call():
            with bound_call("council_seat"):
                return await client.chat([{"role": "user", "content": "hi"}], max_tokens=4096)

        async def other_call():
            return await client.chat([{"role": "user", "content": "hi"}], max_tokens=4096)

        return await asyncio.gather(council_call(), other_call())

    a, b = asyncio.run(go())
    # The council's call takes its cut answer; the other call on the same
    # client, at the same moment, still asks again at twice the limit.
    assert a.finish_reason == "length"
    assert b.finish_reason == "stop" and b.usage["completion_tokens"] == 4096 + 8192


# ── Input checked before anything is resolved ──


def test_start_counts_the_seats_before_it_resolves_any(monkeypatch):
    world = make_world(monkeypatch, 2)
    seen = {"n": 0}
    real = engine.split

    def counted(*a, **kw):
        seen["n"] += 1
        return real(*a, **kw)

    monkeypatch.setattr(engine, "split", counted)
    refs = [f"{s['provider']}:{s['model']}" for s in seats_of(world, 2)] * 2500  # ~60 KB of JSON

    async def go():
        with pytest.raises(engine.CouncilRefused) as refused:
            await engine.start(subject="Anything?", seats=refs, max_rounds=3)
        return refused.value.code

    code = asyncio.run(go())
    assert seen["n"] == 0 and code == "seat_count", (seen["n"], code)


def test_control_start_resolves_a_council_of_two(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def go():
        cid = await engine.start(subject="Anything?", seats=seats_of(world, 2), max_rounds=3,
                                 cap_usd=spend.DEFAULT_CAP_USD)
        await engine.stop(cid)
        return cid

    assert _run(go()).startswith("c")


# ── What a reservation assumes ──


def test_a_model_that_bills_thinking_outside_its_limit_is_held_for_it():
    price = spend.Price(1.0, 2.0)
    assert spend.thinking_outside("deepseek-reasoner") == 32_768
    assert spend.thinking_outside("deepseek-chat") == 0 and spend.thinking_outside("gpt-5.1") == 0
    plain, plain_tokens = spend.reservation(price, 1000, spend.FULL_MAX_TOKENS)
    thinker, tokens = spend.reservation(price, 1000, spend.FULL_MAX_TOKENS,
                                        thinks_outside=spend.thinking_outside("deepseek-reasoner"))
    assert tokens == plain_tokens + 32_768
    assert thinker == pytest.approx(plain + 32_768 * 2.0 / 1e6)
    # The closing's share holds it too, seat by seat.
    keep_plain, _t = spend.close_reserve([price, price], 5000, ["deepseek-chat", "gpt-5.1"])
    keep_think, _t = spend.close_reserve([price, price], 5000, ["deepseek-reasoner", "gpt-5.1"])
    assert keep_think == pytest.approx(keep_plain + 32_768 * 2.0 / 1e6)
