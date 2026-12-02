"""A benchmark's hard spend stop holds for every request sent (the review of
the A0/B1 fixes, 2 Dec, on cfd34c3a2).

The stop leaked where a wrapper reserved one call and the client under it
sent more, and where no reservation was made at all:

1. LongMemEval's own turn (``_answer_turns``) was never reserved nor
   counted: the dev run's 433 turn calls ($0.47) were missing from its bill.
2. Kazma's provider resends a cut-off answer with its output limit doubled
   and retries rate limits under the one reservation its wrapper made
   (``CachedModel``, the recorder's ``_Capped``, the turn); a resend that
   failed was not counted at all.
3. A settle released its reservation and charged the cost under two holds
   of the lock: another thread could reserve in the gap.
4. The poisoning bench's ``LockedSpend.add`` took the lock the base's
   ``add`` now takes: a priced run hung on its first reply.
6. ``pick_model_read`` took a second verdict held as None for a "no".

Low: a 200 with no usage cost nothing, a 5xx was never charged, an answer
that failed to parse left its reservation held; ``written`` took
``--prices`` with no ``--stop-usd``; ``token_usage.__all__`` lacked
``output_tokens``.

Every request is now reserved at the transport (``scripts/bench_spend.py``).
No model is asked: the provider is Kazma's own client over a stand-in
transport.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

REPO = Path(__file__).resolve().parents[1]
GOOGLE = "https://aiplatform.googleapis.com/v1/projects/p/locations/global/endpoints/openapi"
MODEL = "gemini-2.5-flash-lite"
#: The output limit a request that names none may use (bench_spend's).
NO_LIMIT_NAMED = 65_536


@pytest.fixture(scope="module")
def m():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import longmemeval_bench
        import longmemeval_facts_pilot
        import longmemeval_turn
        import longmemeval_written
        import memory_extraction_record
        import memory_poisoning_bench
    finally:
        sys.path.pop(0)
    return SimpleNamespace(lme=longmemeval_bench, turn=longmemeval_turn, pilot=longmemeval_facts_pilot,
                           written=longmemeval_written, mpb=memory_poisoning_bench, rec=memory_extraction_record,
                           reader_client=longmemeval_turn.reader_client)


@pytest.fixture(autouse=True)
def _unguarded(m):
    """A capped write guards the whole process (``bench_spend.guard_process``):
    every test leaves httpx's transports as it found them."""
    yield
    m.lme.bench_spend.unguard_process()


@pytest.fixture
def quiet(monkeypatch, tmp_path):
    from tests._no_models import keep_models_out

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    monkeypatch.delenv("KAZMA_MEMORY_STATE_DB", raising=False)


def _limit(body: dict[str, Any]) -> int:
    return int(body.get("max_tokens") or NO_LIMIT_NAMED)


def _full_usage(request: httpx.Request) -> dict[str, int]:
    """A usage as large as the request allows: its body's characters (not
    its bytes: the worst case counts characters) as prompt tokens, and its
    whole output limit."""
    body = json.loads(request.content)
    prompt, out = len(request.content.decode("utf-8")) // 2, _limit(body)
    return {"prompt_tokens": prompt, "completion_tokens": out, "total_tokens": prompt + out}


def _answer(content: str, usage: dict[str, Any], finish: str = "stop") -> httpx.Response:
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "model": MODEL, "usage": usage,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish}]})


class _Chunks(httpx.AsyncByteStream):
    """A stream as the network gives it: read once, as it arrives (a
    response built from ``content=`` is read, and closed, when made)."""

    def __init__(self, data: bytes) -> None:
        self.data = data

    async def __aiter__(self):
        yield self.data

    async def aclose(self) -> None:
        return None


def _streamed(content: str, usage: dict[str, Any] | None) -> httpx.Response:
    events = [{"choices": [{"index": 0, "delta": {"role": "assistant", "content": content},
                            "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], **({"usage": usage} if usage else {})}]
    text = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Chunks(text.encode()))


def _provider(m, handler) -> Any:
    """Kazma's client for Agent Platform, as a run builds it, sending to
    *handler* instead of the network."""
    from kazma_core.providers import GOOGLE_API_KEY_HEADER

    provider = m.reader_client(model=MODEL, base_url=GOOGLE, key="demo-provider-key",
                                    auth_header=GOOGLE_API_KEY_HEADER, project_id="p", location="global")
    provider._http = httpx.AsyncClient(base_url=GOOGLE, transport=httpx.MockTransport(handler))
    return provider


def _worst(cap, request_or_body: Any) -> float:
    """The worst case the cap holds for one request as sent."""
    content = request_or_body.content if isinstance(request_or_body, httpx.Request) else request_or_body
    return cap.worst(MODEL, len(content.decode("utf-8")), _limit(json.loads(content)))


# ── 1. LongMemEval's own turn is capped and counted ─────────────────────────


def _items(m) -> tuple[list[dict], dict[str, dict]]:
    others = ["How do I boil an egg?", "Recommend a film about space."]
    items = []
    for qid in ("q1", "q2"):
        sessions = [[{"role": "user", "content": "I graduated with a degree in Business Administration.",
                      "has_answer": True}, {"role": "assistant", "content": "Noted."}],
                    *[[{"role": "user", "content": o}, {"role": "assistant", "content": "Sure."}] for o in others]]
        items.append({"question_id": qid, "question_type": "single-session-user",
                      "question": "Which degree did I graduate with?", "answer": "Business Administration",
                      "question_date": "2023/06/01 (Thu) 10:00", "haystack_sessions": sessions,
                      "haystack_session_ids": ["s0", "s1", "s2"],
                      "haystack_dates": ["2023/05/10 (Wed) 09:00", "2023/04/11 (Tue) 09:00",
                                         "2023/04/12 (Wed) 09:00"],
                      "answer_session_ids": ["s0"]})
    histories = {}
    for item in items:
        block, _whole, info = m.lme.kazma_history(item, m.lme.history_rows(item))
        histories[item["question_id"]] = {"kazma": block, **info}
    return items, histories


def test_longmemevals_own_turn_is_capped_and_counted(m, quiet, monkeypatch, tmp_path):
    """``answer --stop-usd`` with ``kazma_turn``: every request the turn
    sends is counted at its usage, and past the stop none is sent (the
    question is left for the next run). On cfd34c3a2 the turns spent with no
    limit and the bill counted none of them."""
    cap = m.lme.SpendCap(stop=1000.0)
    monkeypatch.setattr(m.lme, "SPEND", cap)
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if len(sent) == 1:
            # Room for this request's worst case and half another: the next
            # request (a whole worst case again) does not fit.
            cap.stop = 1.5 * _worst(cap, request)
        usage = _full_usage(request)
        body = json.loads(request.content)
        return _streamed("Business Administration.", usage) if body.get("stream") else \
            _answer("Business Administration.", usage)

    monkeypatch.setattr(m.turn, "reader_client", lambda **_kw: _provider(m, handle))
    items, histories = _items(m)
    endpoint = m.lme.BenchEndpoint(base_url=GOOGLE, key="demo-provider-key", headers={}, auth_header="",
                                   model=MODEL)
    cache: dict = {}
    m.lme._answer_turns(items, histories, cache, tmp_path / "cache.json", model=MODEL, endpoint=endpoint,
                        reasoning="low")
    assert len(sent) == 1, "a request past the stop was sent"
    assert cache["q1"][m.lme.TURN]["hypothesis"] == "Business Administration."
    assert "hypothesis" not in cache["q2"].get(m.lme.TURN, {})  # asked again next run
    billed = sum(cap.cost(MODEL, _full_usage(r))[0] for r in sent)
    assert billed > 0 and abs(cap.usd - billed) < 1e-12 and cap.reserved == 0.0
    assert cap.usd <= cap.stop


def test_control_with_room_both_turns_send(m, quiet, monkeypatch, tmp_path):
    """Control: with room under the stop the same two questions both send,
    and both are counted."""
    cap = m.lme.SpendCap(stop=1000.0)
    monkeypatch.setattr(m.lme, "SPEND", cap)
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        body = json.loads(request.content)
        usage = _full_usage(request)
        return _streamed("Business Administration.", usage) if body.get("stream") else \
            _answer("Business Administration.", usage)

    monkeypatch.setattr(m.turn, "reader_client", lambda **_kw: _provider(m, handle))
    items, histories = _items(m)
    endpoint = m.lme.BenchEndpoint(base_url=GOOGLE, key="demo-provider-key", headers={}, auth_header="",
                                   model=MODEL)
    cache: dict = {}
    m.lme._answer_turns(items, histories, cache, tmp_path / "cache.json", model=MODEL, endpoint=endpoint,
                        reasoning="low")
    assert len(sent) == 2 and cap.calls == 2
    assert all(cache[q][m.lme.TURN]["hypothesis"] for q in ("q1", "q2"))


# ── 2. The provider's own resends are reserved ─────────────────────────────


def _cut_then(second):
    """A first answer cut at its limit (the provider resends it with the
    limit doubled), then *second* for the resend."""
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if len(sent) == 1:
            return _answer("cut", _full_usage(request), finish="length")
        return second(request)

    return sent, handle


def test_a_failed_resend_is_charged(m, tmp_path):
    """The writes' cap (``CachedModel``): the provider resent a cut-off
    answer and the resend failed with a 5xx (maybe billed). It is charged
    its reservation. On cfd34c3a2 only the first answer was counted."""
    prices = m.lme.PRICES[MODEL]
    spend = m.pilot.Spend(prices, stop=1000.0)
    sent, handle = _cut_then(lambda request: httpx.Response(503, json={"error": {"message": "busy"}}))
    model = m.pilot.CachedModel(_provider(m, handle), tmp_path / "replies-m.jsonl", spend)
    reply = asyncio.run(model.chat([{"role": "user", "content": "x" * 400}], max_tokens=1000))
    assert reply.content == "cut" and len(sent) == 2
    assert json.loads(sent[1].content)["max_tokens"] == 2000  # the resend, its limit doubled
    hit, miss, out = prices
    usage = _full_usage(sent[0])
    first = (usage["prompt_tokens"] * miss + usage["completion_tokens"] * out) / 1e6
    resend = (len(sent[1].content) / 2 * miss + 2000 * out) / 1e6
    assert abs(spend.usd - (first + resend)) < 1e-12 and spend.reserved == 0.0


@pytest.mark.parametrize("wrapper", ["CachedModel", "_Capped"])
def test_a_resend_past_the_stop_is_never_sent(m, tmp_path, monkeypatch, wrapper):
    """The first request fits the stop and the resend (its limit doubled)
    does not: it is never sent, and the cut answer is kept. On cfd34c3a2
    the wrapper reserved one call and the provider sent two."""
    _hit, miss, out = m.lme.PRICES[MODEL]
    holder: dict[str, Any] = {}

    def first_fits(request: httpx.Request) -> None:
        # Room for this request's worst case and a fifth more: the resend
        # (a worst case with twice the limit) does not fit after it.
        worst = (len(request.content) / 2 * miss + _limit(json.loads(request.content)) * out) / 1e6
        holder["spend"].stop = 1.2 * worst

    sent, cut_then = _cut_then(lambda request: _answer("whole", _full_usage(request)))

    def handle(request: httpx.Request) -> httpx.Response:
        if not sent:
            first_fits(request)
        return cut_then(request)

    provider = _provider(m, handle)
    messages = [{"role": "user", "content": "x" * 400}]
    if wrapper == "CachedModel":
        spend = m.pilot.Spend(m.lme.PRICES[MODEL], stop=1000.0)
        client = m.pilot.CachedModel(provider, tmp_path / "replies-m.jsonl", spend)
    else:
        spend = m.lme.SpendCap(stop=1000.0)
        monkeypatch.setattr(m.lme, "SPEND", spend)
        client = m.rec._Capped(provider)
    holder["spend"] = spend
    reply = asyncio.run(client.chat(messages, max_tokens=1000))
    assert len(sent) == 1, "the resend past the stop was sent"
    assert reply.content == "cut"
    assert spend.usd <= spend.stop and spend.reserved == 0.0


# ── 3. A settle is one step under the lock ─────────────────────────────────


class _Gap:
    """A lock that runs *between* once, just after its first release: what
    another thread could do in a gap between two holds."""

    def __init__(self, between) -> None:
        self.lock, self.between, self.fired = threading.Lock(), between, False

    def __enter__(self):
        self.lock.acquire()
        return self

    def __exit__(self, *_exc) -> None:
        self.lock.release()
        if not self.fired:
            self.fired = True
            self.between()


USAGE = {"prompt_tokens": 10_000, "completion_tokens": 10_000, "total_tokens": 20_000}  # $0.005 on flash-lite


def test_no_reservation_slips_between_a_release_and_its_charge(m):
    """A call reserved $0.006 and cost $0.005; another asks $0.004 against
    a stop of $0.008. Once the first settles there is room for none: on
    cfd34c3a2 the release and the charge were two holds of the lock, and a
    reservation made between them passed the stop."""
    cap = m.lme.SpendCap(stop=0.008)
    assert cap.reserve(0.006)
    got: list[bool] = []
    cap._lock = _Gap(lambda: got.append(cap.reserve(0.004)))
    cap.settle(0.006, MODEL, USAGE)
    assert got == [False] and abs(cap.usd - 0.005) < 1e-12

    spend = m.pilot.Spend(m.lme.PRICES[MODEL], stop=0.008)
    assert spend.reserve(0.006)
    got.clear()
    spend._lock = _Gap(lambda: got.append(spend.reserve(0.004)))
    spend.settle(0.006, USAGE)
    assert got == [False] and abs(spend.usd - 0.005) < 1e-12


def test_control_the_gap_lock_lets_a_reservation_in_when_there_is_room(m):
    """Control: with room for it, the same reservation in the same place is
    made (the probe runs, and a refusal above is the stop's)."""
    cap = m.lme.SpendCap(stop=1.0)
    assert cap.reserve(0.006)
    got: list[bool] = []
    cap._lock = _Gap(lambda: got.append(cap.reserve(0.004)))
    cap.settle(0.006, MODEL, USAGE)
    assert got == [True]


# ── 4. The poisoning bench's shared spend does not hang ────────────────────


def test_a_priced_locked_spend_counts_and_returns(m):
    """``LockedSpend`` (the deep pass and the planting reply on one spend):
    a priced add, and a reserve then settle, return. On cfd34c3a2 its own
    ``add`` held the lock the base's ``add`` takes again: they never did."""
    spend = m.mpb.LockedSpend((0.01, 0.1, 0.4), stop=5.0)
    done: list[str] = []

    def run() -> None:
        spend.add({"prompt_tokens": 1000, "completion_tokens": 100})
        done.append("add")
        assert spend.reserve(0.01)
        spend.settle(0.01, {"prompt_tokens": 1000, "completion_tokens": 100})
        done.append("settle")

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(5)
    assert done == ["add", "settle"], "a priced LockedSpend hung"
    assert abs(spend.usd - 2 * (1000 * 0.1 + 100 * 0.4) / 1e6) < 1e-12 and spend.reserved == 0.0


# ── 6. A second verdict never given is no disagreement ─────────────────────


def test_a_missing_second_verdict_is_not_read_as_a_disagreement(m):
    """A run stopped at its cap holds a second verdict of None: it is not
    picked as a disagreement. Control: a given "no" against a "yes" is."""
    c = m.lme.CONDITIONS[0]
    results = [{"id": "never", c: True, f"{c}_judge2": None},
               {"id": "differs", c: True, f"{c}_judge2": False},
               {"id": "same", c: True, f"{c}_judge2": True}]
    picked = m.lme.pick_model_read(results, size=3)
    assert [p["id"] for p in picked] == ["differs", "same"]


# ── Low: what a request answered is what is counted ────────────────────────


def _chat(m, handle, monkeypatch) -> Any:
    """``Chat`` as a run builds it, its requests answered by *handle*: the
    network under whatever transport the client is built with (the spend
    guard over it stays)."""
    real = httpx.Client

    def client(*args: Any, transport: Any = None, **kwargs: Any) -> httpx.Client:
        stand_in = httpx.MockTransport(handle)
        if transport is not None and hasattr(transport, "inner"):
            transport.inner = stand_in
        else:
            transport = stand_in
        return real(*args, transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    try:
        return m.lme.Chat(model=MODEL, base_url=GOOGLE, key="demo-provider-key",
                          headers={"x-goog-api-key": "demo-provider-key"})
    finally:
        monkeypatch.setattr(httpx, "Client", real)


def test_an_answer_with_no_usage_or_a_5xx_is_charged(m, monkeypatch):
    """A 200 that says nothing of its cost was billed: charged its
    reservation, as is each 5xx (maybe billed). A body that is not JSON
    raises with nothing left reserved. On cfd34c3a2 these counted $0 and
    the unread answer kept its reservation held."""
    monkeypatch.setattr(m.lme, "SPEND", m.lme.SpendCap(stop=1.0))
    monkeypatch.setattr(m.lme.time, "sleep", lambda _s: None)
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if len(sent) == 1:
            return httpx.Response(503, json={"error": {"message": "busy"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "yes"}, "finish_reason": "stop"}]})

    text, _usage = _chat(m, handle, monkeypatch).ask("q" * 200, max_tokens=50)
    assert text == "yes" and len(sent) == 2
    charged = sum(_worst(m.lme.SPEND, r) for r in sent)
    assert abs(m.lme.SPEND.usd - charged) < 1e-12 and m.lme.SPEND.reserved == 0.0

    monkeypatch.setattr(m.lme, "SPEND", m.lme.SpendCap(stop=1.0))
    sent.clear()
    with pytest.raises(ValueError):
        _chat(m, lambda request: (sent.append(request), httpx.Response(200, text="not json"))[1],
              monkeypatch).ask("q" * 200, max_tokens=50)
    assert m.lme.SPEND.reserved == 0.0 and abs(m.lme.SPEND.usd - _worst(m.lme.SPEND, sent[0])) < 1e-12


def test_a_streamed_answer_is_settled_from_its_last_usage(m):
    """The transport under a stream: settled when the stream closes, from
    the usage its last event carried; with none, charged its reservation.
    A connection never made is released; a refused request never sent."""
    bench_spend = m.lme.bench_spend
    cap = m.lme.SpendCap(stop=1.0)
    usage = {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}
    answers = iter([_streamed("a", usage), _streamed("b", None)])

    def handle(request: httpx.Request) -> httpx.Response:
        return next(answers)

    body = {"model": MODEL, "messages": [{"role": "user", "content": "q"}], "max_tokens": 50, "stream": True}

    async def stream_once(transport) -> str:
        async with httpx.AsyncClient(transport=transport) as client, \
                client.stream("POST", "https://x/chat/completions", json=body) as resp:
            return "".join([line async for line in resp.aiter_lines()])

    transport = bench_spend.AsyncSpendTransport(httpx.MockTransport(handle), cap)
    asyncio.run(stream_once(transport))
    assert abs(cap.usd - cap.cost(MODEL, usage)[0]) < 1e-12 and cap.reserved == 0.0
    before = cap.usd
    asyncio.run(stream_once(bench_spend.AsyncSpendTransport(httpx.MockTransport(handle), cap)))
    worst = cap.worst(MODEL, len(json.dumps(body, separators=(",", ":"), ensure_ascii=False)), 50)
    assert cap.usd - before == pytest.approx(worst, rel=0.05) and cap.reserved == 0.0

    def refuse_to_connect(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    before = cap.usd
    with pytest.raises(httpx.ConnectError):
        asyncio.run(stream_once(bench_spend.AsyncSpendTransport(httpx.MockTransport(refuse_to_connect), cap)))
    assert cap.usd == before and cap.reserved == 0.0

    cap.stop = cap.usd  # no room left
    reached: list[int] = []
    with pytest.raises(bench_spend.SpendRefusedError):
        asyncio.run(stream_once(bench_spend.AsyncSpendTransport(
            httpx.MockTransport(lambda request: (reached.append(1), _streamed("c", usage))[1]), cap)))
    assert reached == [] and cap.refused == 1


# ── Low: a paid write names its stop ───────────────────────────────────────


def test_written_refuses_prices_without_a_stop(m, monkeypatch, tmp_path):
    """``written --prices`` with no ``--stop-usd`` is refused before any
    call. On cfd34c3a2 it went on toward the model."""
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    argv = ["--data", str(tmp_path), "--facts", "f", "--label", "l", "--base-url", "https://x.invalid/v1",
            "--prices", "0.01", "0.1", "0.4"]
    with pytest.raises(SystemExit) as stopped:
        m.written.main(argv)
    assert stopped.value.code == 2


def _spend_args_unchecked(source: str) -> bool:
    """Whether a script that takes ``--prices`` never asks
    ``check_spend_args`` (each script's own parser)."""
    defines = '"--prices"' in source
    return defines and "check_spend_args(" not in source


def test_every_script_taking_prices_checks_its_stop() -> None:
    """The sibling gate: every script that takes ``--prices`` asks the one
    check, so none takes prices without a stop."""
    files = subprocess.run(["git", "ls-files", "scripts/*.py"], cwd=REPO, capture_output=True, text=True,
                           check=True).stdout.split()
    taking = [f for f in files if '"--prices"' in (REPO / f).read_text(encoding="utf-8")]
    assert len(taking) >= 6
    assert [f for f in taking if _spend_args_unchecked((REPO / f).read_text(encoding="utf-8"))] == []


def test_control_a_script_taking_prices_alone_is_found() -> None:
    planted = 'p.add_argument("--prices", type=float, nargs=3)\nif args.stop_usd and not args.prices: ...\n'
    assert _spend_args_unchecked(planted) is True
    assert _spend_args_unchecked(planted + "pilot.check_spend_args(p.error, args.prices, args.stop_usd)\n") is False


def test_token_usage_exports_every_reading() -> None:
    """``token_usage.__all__`` names every public function it defines
    (``output_tokens`` was missing)."""
    from kazma_core import token_usage

    tree = ast.parse(Path(token_usage.__file__).read_text(encoding="utf-8"))
    public = sorted(n.name for n in tree.body if isinstance(n, ast.FunctionDef) and not n.name.startswith("_"))
    assert "output_tokens" in public and sorted(token_usage.__all__) == public
