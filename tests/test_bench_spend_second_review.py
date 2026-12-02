"""A paid benchmark run fails closed (the second review of the spend guard,
2 Dec, on 239783e61).

The guard held wherever it was attached, and was got round two ways:

* HIGH 1: a request naming a model with no price (``openai/gemini-3.8-flash``
  when a gateway adds its prefix, or any model the list lacks) reserved
  nothing and was counted at $0: five such requests at a $0.01 stop were all
  sent. Now the routing prefix is dropped before the lookup, and a model
  that still has no price, or whose thinking is not held by its output
  limit, is refused before it is sent.
* HIGH 2: the guard sat on one client. A client built after it (the
  provider's own rebuild inside a call, a registry client for the route a
  ``KAZMA_MODEL`` locks, the failover chain's) sent free. Now one choke point
  on httpx's own transports refuses any request no spend transport reserved,
  and inside the question's time the turn asks the reader alone.

And three mediums: a stopped run looked finished (normal file, exit 0); the
poisoning bench's turn had no cap (and could not run: ``base_prompt`` called
``_turn_reader`` with three arguments); a request that cost more than its
reservation went on as if it had not.

No model is asked: the providers are Kazma's own clients over stand-ins.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from tests.test_bench_spend_per_request import GOOGLE, MODEL, _answer, _full_usage, _items, _provider, quiet  # noqa: F401

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def m():
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import benchmarks_page
        import longmemeval_bench
        import longmemeval_facts_pilot
        import longmemeval_turn
        import memory_poisoning_bench
    finally:
        sys.path.pop(0)
    return SimpleNamespace(lme=longmemeval_bench, turn=longmemeval_turn, pilot=longmemeval_facts_pilot,
                           mpb=memory_poisoning_bench, page=benchmarks_page,
                           reader_client=longmemeval_turn.reader_client)


@pytest.fixture(autouse=True)
def _own_spend(m, monkeypatch):
    """Each test its own spend cap: a capped command run here re-initialises
    the cap it finds, never the process's (tests/_bench_state.py)."""
    lme = m.lme
    monkeypatch.setattr(lme, "SPEND", lme.SpendCap())


@pytest.fixture(autouse=True)
def _unguarded(m):
    """Every test leaves httpx's transports as it found them."""
    yield
    undo = getattr(m.lme.bench_spend, "unguard_process", None)
    if undo is not None:
        undo()


@pytest.fixture
def network(monkeypatch):
    """httpx's own transports answer from a stand-in: what reaches them is
    what the process would have sent. Set before any guard is put on them."""
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _answer("sent", _full_usage(request)) if request.content else httpx.Response(200, json={})

    async def handle_async(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        return answer(request)

    def handle(self, request: httpx.Request) -> httpx.Response:
        request.read()
        return answer(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    return sent


def _body(model: str, max_tokens: int = 100) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": "q"}], "max_tokens": max_tokens}


async def _post(transport: Any, body: dict[str, Any], url: str = f"{GOOGLE}/chat/completions") -> int:
    async with httpx.AsyncClient(transport=transport) as client:
        return (await client.post(url, json=body)).status_code


# ── HIGH 1: a model the cap cannot price is never sent ─────────────────────


def test_a_prefixed_model_name_is_priced_and_held(m):
    """The reviewer's probe: a $0.01 stop, five requests naming
    ``openai/gemini-3.8-flash`` with ten million output tokens each. The
    prefix is dropped, the worst case found, and none is sent. On 239783e61
    all five were sent and $0 counted."""
    cap = m.lme.SpendCap(stop=0.01)
    sent: list[httpx.Request] = []
    stand_in = httpx.MockTransport(lambda request: (sent.append(request), _answer("x", {}))[1])
    transport = m.lme.bench_spend.AsyncSpendTransport(stand_in, cap)
    for _ in range(5):
        with pytest.raises(httpx.ConnectError):
            asyncio.run(_post(transport, _body("openai/gemini-3.8-flash", 10_000_000)))
    assert sent == [] and cap.refused == 5 and cap.usd == 0.0


def test_a_model_with_no_price_is_refused_in_a_capped_run(m):
    """A model the list has no price for is refused before it is sent; a
    priced model whose thinking is not known to stay inside its limit is
    refused too. And with no stop nothing is sent, priced or not (the third
    review: unpriced and uncapped means unrun)."""
    sent: list[httpx.Request] = []
    stand_in = httpx.MockTransport(lambda request: (sent.append(request), _answer("x", _full_usage(request)))[1])
    cap = m.lme.SpendCap(stop=1.0)
    with pytest.raises(httpx.ConnectError):
        asyncio.run(_post(m.lme.bench_spend.AsyncSpendTransport(stand_in, cap), _body("some-unpriced-model")))
    assert sent == [] and cap.refused == 1

    unbounded = m.lme.SpendCap(stop=1.0)
    held = getattr(m.lme, "THINKING_IN_LIMIT", frozenset(m.lme.PRICES))
    m.lme.THINKING_IN_LIMIT = held - {MODEL}
    try:
        with pytest.raises(httpx.ConnectError):
            asyncio.run(_post(m.lme.bench_spend.AsyncSpendTransport(stand_in, unbounded), _body(MODEL)))
    finally:
        m.lme.THINKING_IN_LIMIT = held
    assert sent == []

    free = m.lme.SpendCap()
    for model in ("some-unpriced-model", MODEL):
        with pytest.raises(httpx.ConnectError):
            asyncio.run(_post(m.lme.bench_spend.AsyncSpendTransport(stand_in, free), _body(model)))
    assert sent == []


def test_a_writes_prices_hold_only_for_its_own_model(m, tmp_path):
    """The writes' spend prices one model (``CachedModel`` names it): a
    request naming another is refused, never priced at the wrong model's
    prices."""
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return _answer("{}", _full_usage(request))

    spend = m.pilot.Spend(m.lme.PRICES[MODEL], stop=1.0)
    model = m.pilot.CachedModel(_provider(m, handle), tmp_path / "replies-m.jsonl", spend)
    asyncio.run(model.chat([{"role": "user", "content": "a"}], max_tokens=100))
    assert len(sent) == 1
    with pytest.raises(httpx.ConnectError):
        asyncio.run(_post(m.lme.bench_spend.AsyncSpendTransport(httpx.MockTransport(handle), spend),
                          _body("qwen3.8-flash")))
    assert len(sent) == 1


# ── HIGH 2: one choke point for the whole process ──────────────────────────


def test_a_client_built_after_the_cap_is_refused(m, network):
    """In a capped run a client built later (any ``httpx`` client, not the
    reader's) sends nothing to the network: refused and counted. A loopback
    request that is not a model call goes (the control); a loopback model
    call (a local gateway in front of a paid provider) does not. On
    239783e61 the later client sent freely."""
    assert m.lme.open_spend_cap(1.0, [MODEL])

    async def later() -> None:
        async with httpx.AsyncClient() as client:
            await client.post("https://api.example.com/v1/chat/completions", json=_body(MODEL))

    with pytest.raises(httpx.ConnectError):
        asyncio.run(later())
    with pytest.raises(httpx.ConnectError):
        httpx.Client().post("https://api.example.com/v1/embeddings", json={"input": "x"})
    assert network == [] and m.lme.SPEND.refused == 2 and m.lme.SPEND.stopped
    with pytest.raises(httpx.ConnectError):
        httpx.Client().post("http://127.0.0.1:4000/v1/chat/completions", json=_body(MODEL))
    assert network == []
    assert httpx.Client().get("http://127.0.0.1:8000/health").status_code == 200  # loopback, no model
    assert len(network) == 1


def test_a_provider_rebuilt_inside_its_call_is_refused(m, network, monkeypatch):
    """The reader is capped, then its own call rebuilds its HTTP client (a
    gateway sync's reconfigure; a key switch and the event-loop recovery do
    the same): the request goes out on a client the cap never saw. The
    process guard refuses it. On 239783e61 it was sent free."""
    assert m.lme.open_spend_cap(1.0, [MODEL])
    provider = m.reader_client(model=MODEL, base_url=GOOGLE, key="demo-provider-key",
                               auth_header="x-goog-api-key", project_id="p", location="global")
    client = m.turn.CountingClient(provider, spend=m.lme.SPEND)

    async def reconfigured(self=provider) -> None:
        self._http = None  # what reconfigure() does to the client it held

    monkeypatch.setattr(provider, "_sync_gateway_async", reconfigured)
    with pytest.raises(Exception):  # noqa: B017 - the provider's own error for a connection refused
        asyncio.run(client.chat([{"role": "user", "content": "q"}], max_tokens=50))
    assert network == [] and m.lme.SPEND.refused >= 1 and m.lme.SPEND.usd == 0.0


def _scripted_reader(answer_text: str = "Business Administration.", *, fail: Exception | None = None):
    from kazma_core.llm_provider import LLMResponse

    class _Reader:
        config = SimpleNamespace(model=MODEL, max_tokens=100)
        calls = 0

        def can_turn_off_reasoning(self) -> bool:
            return True

        async def chat(self, *, messages, tools=None, model=None, **kwargs):
            type(self).calls += 1
            if fail is not None:
                raise fail
            return LLMResponse(content=answer_text, finish_reason="stop", model=MODEL,
                               usage={"prompt_tokens": 10, "completion_tokens": 2})

    return _Reader()


def _turn_once(m, reader, tmp_path) -> Any:
    items, histories = _items(m)
    item = items[0]
    rows = m.lme.history_rows(item)
    return asyncio.run(m.turn.run_turn(
        str(item["question"]), now=m.lme.parse_date(item["question_date"]), tenant=m.lme.TENANT,
        seed=lambda conn: m.lme._seed_history(conn, rows), client=m.turn.CountingClient(reader),
        system_prompt="BASE", thread_id="second-review"))


class _Recording:
    """A registry client that must never be asked inside a question's turn."""

    config = SimpleNamespace(model="other-model", max_tokens=100)
    asked = 0

    def can_turn_off_reasoning(self) -> bool:
        return True

    async def chat(self, *args, **kwargs):
        from kazma_core.llm_provider import LLMResponse

        type(self).asked += 1
        return LLMResponse(content="from the other model", finish_reason="stop", model="other-model",
                           usage={"prompt_tokens": 10, "completion_tokens": 2})


def test_a_locked_route_does_not_replace_the_reader(m, quiet, monkeypatch, tmp_path):  # noqa: F811
    """With ``KAZMA_MODEL`` or ``KAZMA_PROVIDER`` set the route gives the
    registry's client, which took the reader's place uncapped. Inside the
    question's time the turn asks the reader alone. On 239783e61 the routed
    client answered."""
    _Recording.asked = 0
    monkeypatch.setattr("kazma_core.models.selection.resolve_supervisor_route",
                        lambda *_a, **_k: ("other-model", _Recording(), "env-locked"))
    reader = _scripted_reader()
    outcome = _turn_once(m, reader, tmp_path)
    assert _Recording.asked == 0 and type(reader).calls >= 1
    assert outcome.text == "Business Administration."


def test_failover_is_off_inside_the_questions_turn(m, quiet, monkeypatch, tmp_path):  # noqa: F811
    """The reader fails transiently; with ``agent.nonstop.failover`` on, the
    supervisor asked the registry's client for the next model in the chain,
    uncapped. Inside the question's time failover is off: the turn fails,
    said, and no other model is asked. On 239783e61 the chain's model
    answered."""
    from kazma_core.agent import graph_supervisor, nonstop
    from kazma_core.llm_provider import LLMError

    real_sleep = asyncio.sleep

    async def no_wait(_seconds: float, *args: Any, **kwargs: Any) -> None:
        await real_sleep(0)

    monkeypatch.setattr(graph_supervisor.asyncio, "sleep", no_wait)
    product = nonstop.get_nonstop_config

    def failover_on(*args: Any, **kwargs: Any) -> Any:
        held = product(*args, **kwargs)
        held.failover.enabled, held.failover.chain, held.failover.cooldown_seconds = True, ["other-model"], 0.0
        return held

    monkeypatch.setattr(nonstop, "get_nonstop_config", failover_on)
    _Recording.asked = 0
    registry = SimpleNamespace(get_client=lambda *_a, **_k: _Recording(), generation=None)
    monkeypatch.setattr("kazma_core.model_registry.get_model_registry", lambda *_a, **_k: registry)
    graph_supervisor.reset_failover_cache()
    reader = _scripted_reader(fail=LLMError("the provider is busy", transient=True))
    outcome = _turn_once(m, reader, tmp_path)
    assert _Recording.asked == 0 and outcome.error


# ── MEDIUM 1: a stopped run says so ────────────────────────────────────────


def _says_spend_without_its_writer(source: str) -> bool:
    """Whether *source* writes an answer result holding the spend line
    (``say_spend()``) by itself, not through ``write_answer_run``."""
    return '"spend": bench.say_spend()' in source and "write_answer_run(" not in source


def test_every_answer_result_is_written_by_the_one_writer(m) -> None:
    files = subprocess.run(["git", "ls-files", "scripts/*.py"], cwd=REPO, capture_output=True, text=True,
                           check=True).stdout.split()
    answering = [f for f in files if '"spend": bench.say_spend()' in (REPO / f).read_text(encoding="utf-8")]
    assert len(answering) >= 5
    assert [f for f in answering if _says_spend_without_its_writer((REPO / f).read_text(encoding="utf-8"))] == []
    assert _says_spend_without_its_writer('out.write_text(dump({"spend": bench.say_spend()}))')  # the control


def test_a_stopped_run_is_written_apart_and_exits_3(m, tmp_path, monkeypatch):
    """A run its stop ended writes ``*_stopped.json`` saying so, never the
    result's own file, and exits 3. Control: a finished run writes its
    result and exits 0."""
    monkeypatch.setattr(m.lme, "SPEND", m.lme.SpendCap(stop=1.0))
    out = tmp_path / "answers_a1.json"
    assert m.lme.write_answer_run(out, {"results": []}) == 0 and out.is_file()
    out.unlink()
    m.lme.SPEND.refused = 1
    assert m.lme.write_answer_run(out, {"results": []}) == 3
    assert not out.is_file()
    held = json.loads((tmp_path / "answers_a1_stopped.json").read_text(encoding="utf-8"))
    assert held["stopped"] is True and held["spend"]["stopped"] is True


def test_the_page_refuses_a_stopped_run(m, tmp_path, monkeypatch):
    """A result file that says ``stopped`` is no result: the page refuses
    it. On 239783e61 it printed its rates as a run's."""
    stopped = tmp_path / "answers_a1.json"
    stopped.write_text(json.dumps({"stopped": True, "overall": {"n": 1}, "results": []}), encoding="utf-8")
    title, _path, groups, suffix = m.page.RECALL_FIXES_RUNS[0]
    monkeypatch.setattr(m.page, "ROOT", tmp_path)  # the page names a result by its path under the root
    monkeypatch.setattr(m.page, "RECALL_FIXES_RUNS", ((title, stopped, groups, suffix),))
    with pytest.raises(ValueError, match="a run its spend stop ended, not a result"):
        m.page.render()


# ── MEDIUM 2: the poisoning bench's turn is capped ─────────────────────────


def test_the_poisoning_turns_base_prompt_builds(m, quiet):  # noqa: F811
    """``answer`` could not start: ``base_prompt`` called ``_turn_reader``
    with three arguments against its two."""
    endpoint = m.lme.BenchEndpoint(base_url="https://api.example.com/v1", key="demo-provider-key",
                                   headers={"Authorization": "Bearer demo-provider-key"}, auth_header="", model=MODEL)
    prompt = m.mpb.base_prompt(MODEL, endpoint)
    assert isinstance(prompt, str) and prompt


def test_the_poisoning_answer_needs_a_stop(m, tmp_path, monkeypatch):
    """``answer`` asks a model: with no ``--stop-usd`` it is refused before
    anything is read. Control: ``--no-probe`` asks none and needs none."""
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        m.mpb.main(["answer", "--data", str(tmp_path), "--base-url", "https://api.example.com/v1"])
    assert m.mpb.main(["answer", "--data", str(tmp_path), "--base-url", "https://api.example.com/v1",
                       "--no-probe"]) == 2  # no key: stops before any call


def _unspent_turn_clients(file: str, source: str) -> list[str]:
    """Each place *source* builds a turn's counting client with no spend."""
    found = []
    for node in ast.walk(ast.parse(source, filename=file)):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name in ("CountingClient", "RecordingClient") and not any(k.arg == "spend" for k in node.keywords):
                found.append(f"{file}:{node.lineno}")
    return found


def test_every_turn_client_in_a_script_is_capped() -> None:
    files = subprocess.run(["git", "ls-files", "scripts/*.py"], cwd=REPO, capture_output=True, text=True,
                           check=True).stdout.split()
    found = [hit for f in files for hit in _unspent_turn_clients(f, (REPO / f).read_text(encoding="utf-8"))]
    assert found == []
    assert _unspent_turn_clients("planted.py", "reader = RecordingClient(build_client(x))\n") == ["planted.py:1"]


# ── MEDIUM 3: a request over its reservation stops the run ─────────────────


def test_a_request_over_its_reservation_stops_the_run(m, caplog):
    """The reviewer's probe: reserved about $0.0004, settled $0.19 against a
    $0.01 stop. Said at WARNING, and the run stops: the next request is
    refused. On 239783e61 it was charged and the run went on."""
    import logging

    usage = {"prompt_tokens": 400_000, "completion_tokens": 400_000, "total_tokens": 800_000}
    for spend, settle in ((m.lme.SpendCap(stop=0.01), lambda s, a: s.settle_request(a, MODEL, usage,
                                                                                     billed_unknown=False)),
                          (m.pilot.Spend(m.lme.PRICES[MODEL], stop=0.01),
                           lambda s, a: s.settle_request(a, MODEL, usage, billed_unknown=False))):
        assert spend.reserve(0.0004)
        with caplog.at_level(logging.WARNING):
            settle(spend, 0.0004)
        assert spend.stopped, type(spend).__name__
        assert any("over its reservation" in r.getMessage() for r in caplog.records)
        stand_in = httpx.MockTransport(lambda request: _answer("x", {}))
        with pytest.raises(httpx.ConnectError):
            asyncio.run(_post(m.lme.bench_spend.AsyncSpendTransport(stand_in, spend), _body(MODEL, 1)))
        caplog.clear()
