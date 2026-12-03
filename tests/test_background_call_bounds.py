"""Background model calls are bounded by their work, not a person's 60 s.

The recall fixes plan's B1 and B1b (``docs/plans/MEMORY_RECALL_FIXES_PLAN.md``).
Every client the model registry built bounded every call at 60 seconds,
httpx's read bound. Memory's own calls are not streamed, so on a thinking
model that bound covered all of the thinking: W9 lost 250 of
MemoryAgentBench's 1,461 chunks' deep passes, and GroupMemBench crawled on
2,814 timeouts. ``kazma_core.call_bounds`` gives each kind of work its bound
(``ledgered_chat`` opens it from its ``work``) and every client style
applies it to each request it sends.

Through the real code: the deep pass (``_llm_extract``, through the
registry's client and ``ledgered_chat``) against a fake transport that
answers only a request whose read bound allows the call's 90 simulated
seconds, as a provider does. An English and an Arabic turn: with today's
code both come back "model unavailable" (the control: ``ledgered_chat``
without the bound); with the bound both bring their facts back. A turn's
streamed answer through the same transport still carries 60 s.

From the source (the sibling gates):

* every ``ledgered_chat(`` call names a ``work`` the bound table holds
  (the control: a planted call with an unknown work);
* every client style the registry builds (``provider_adapters``'s styles)
  sends a background call's bound on its request (the control: a style that
  builds its client without the hook);
* every ``work`` has a reasoning level, and every style either carries a
  call's level to its endpoint's switch or says it has none (the control: a
  style that says it carries the level and drops it). B1b: with a level in
  the table the deep pass's request carries it, in DeepSeek's field and in
  Google's own; with the table's ``default`` the body is a turn's body.

And the bound is checked against shutdown: a deep pass waiting inside its
300 s bound is cancelled at once.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from kazma_core import call_bounds, provider_adapters
from kazma_core.llm_provider import LLMConfig, LLMProvider
from kazma_core.observability import llm_ledger

ROOT = Path(__file__).resolve().parents[1]

#: How long the simulated provider takes to answer a non-streamed call.
_SLOW_S = 90.0

_TURNS = {
    "en": ("My sister Noura works as a dentist in Muscat.", "Noted: Noura is a dentist in Muscat."),
    "ar": ("أختي نورة تشتغل طبيبة أسنان في مسقط.", "تمام، نورة طبيبة أسنان في مسقط."),
}
_FACTS = {
    "en": [{"subject": "user", "predicate": "sister_name", "object": "Noura", "predicate_type": "set"}],
    "ar": [{"subject": "user", "predicate": "sister_name", "object": "نورة", "predicate_type": "set"}],
}


def _answer(content: str) -> dict[str, Any]:
    return {"id": "x", "model": "m", "choices": [{"index": 0, "finish_reason": "stop",
                                                    "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940}}


class _Provider:
    """A provider that takes ``_SLOW_S`` to answer: it answers only a request
    whose read bound allows that long, else the read times out."""

    def __init__(self, content: str) -> None:
        self.content = content
        self.requests: list[httpx.Request] = []

    def read_bound(self, request: httpx.Request) -> float | None:
        return (request.extensions.get("timeout") or {}).get("read")

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        body = json.loads(request.content or b"{}")
        if body.get("stream"):
            chunk = {"choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": "stop"}]}
            return httpx.Response(200, content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(),
                                  headers={"content-type": "text/event-stream"})
        read = self.read_bound(request)
        if read is None or read < _SLOW_S:
            raise httpx.ReadTimeout(f"no answer within {read} s", request=request)
        return httpx.Response(200, json=_answer(self.content))


@pytest.fixture
def wire(monkeypatch):
    """Every httpx client built from here on talks to *provider*: its own
    arguments (the bound's hook among them) are kept, only the transport is
    the fake."""
    def use(provider: _Provider) -> _Provider:
        real = httpx.AsyncClient

        class _Wired(real):  # type: ignore[misc, valid-type]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                kwargs["transport"] = httpx.MockTransport(provider.handle)
                super().__init__(*args, **kwargs)

        monkeypatch.setattr(httpx, "AsyncClient", _Wired)
        return provider

    return use


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_ledger, "_conn", None)
    conn = llm_ledger._get_conn(str(tmp_path / "llm_calls.db"))
    yield llm_ledger
    conn.close()


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """The real model registry with one active provider (no key of anyone's:
    a demo key on a provider the fake transport stands in for)."""
    from kazma_core.config_store import ConfigStore
    from kazma_core.model_registry import initialize_model_registry, reset_model_registry

    reset_model_registry()
    store = ConfigStore(db_path=str(tmp_path / "registry.db"), yaml_path=str(tmp_path / "none.yaml"))

    def use(provider: str, base_url: str, model: str) -> Any:
        reg = initialize_model_registry(store)
        reg.set_active_provider(provider, base_url=base_url, api_key="demo-provider-key", model=model)
        return reg

    yield use
    reset_model_registry()


def _deep_pass(language: str) -> tuple[Any, bool]:
    from kazma_core.memory.belief_extractor import _llm_extract

    return asyncio.run(_llm_extract(*_TURNS[language]))


def _today(monkeypatch) -> None:
    """Today's ``ledgered_chat``: the client's chat with no bound of its work."""
    async def as_it_was(client: Any, messages: Any, *, work: str, **kwargs: Any) -> Any:
        return await client.chat(messages, **kwargs)

    monkeypatch.setattr(llm_ledger, "ledgered_chat", as_it_was)


# ── The behaviour: a deep pass a thinking model takes 90 s over ─────────────


@pytest.mark.parametrize("language", ["en", "ar"])
def test_a_deep_pass_past_a_persons_bound_brings_its_facts(wire, registry, ledger, language) -> None:
    provider = wire(_Provider(json.dumps({"beliefs": _FACTS[language]}, ensure_ascii=False)))
    registry("deepseek", "https://api.deepseek.com/v1", "deepseek-v4-flash")
    beliefs, unavailable = _deep_pass(language)
    assert unavailable is False
    assert [b["object"] for b in beliefs] == [f["object"] for f in _FACTS[language]]
    assert [provider.read_bound(r) for r in provider.requests] == [call_bounds.BACKGROUND_S]
    [row] = list(reversed(ledger.query_recent(10)))
    assert (row["thread_id"], row["status"]) == ("memory:deep_pass", "ok")


@pytest.mark.parametrize("language", ["en", "ar"])
def test_control_today_the_deep_pass_is_cut_at_60_s(wire, registry, ledger, monkeypatch, language) -> None:
    provider = wire(_Provider(json.dumps({"beliefs": _FACTS[language]}, ensure_ascii=False)))
    registry("deepseek", "https://api.deepseek.com/v1", "deepseek-v4-flash")
    _today(monkeypatch)
    assert _deep_pass(language) == (None, True)
    assert provider.requests and all(provider.read_bound(r) == call_bounds.PERSON_WAITS_S
                                     for r in provider.requests)


def test_a_turns_stream_through_the_same_transport_keeps_60_s(wire, registry) -> None:
    provider = wire(_Provider("{}"))
    reg = registry("deepseek", "https://api.deepseek.com/v1", "deepseek-v4-flash")
    client = reg.get_client()

    async def stream() -> str:
        return "".join([d.content or "" async for d in client.chat_stream([{"role": "user", "content": "hi"}])])

    assert asyncio.run(stream()) == "hi"
    assert [provider.read_bound(r) for r in provider.requests] == [call_bounds.PERSON_WAITS_S]
    assert call_bounds.current_bound() is None  # the deep pass's bound left nothing behind


def test_a_work_with_no_bound_is_refused_before_the_call(ledger) -> None:
    called: list[Any] = []

    class _Client:
        async def chat(self, messages: Any, **kwargs: Any) -> Any:
            called.append(messages)

    with pytest.raises(call_bounds.UnknownWork):
        asyncio.run(llm_ledger.ledgered_chat(_Client(), [{"role": "user", "content": "x"}], work="mystery"))
    assert called == [] and ledger.query_recent(10) == []


def test_a_deep_pass_waiting_in_its_bound_is_cancelled_at_once(monkeypatch, registry) -> None:
    """300 s is safe for shutdown: the stop does not wait out the bound (the
    app's memory step is bounded by ``shutdown.step_bound`` and the call in
    flight is cancelled; it is checked here, not assumed)."""
    from kazma_core.bounded_cancel import cancel_and_wait

    entered: list[asyncio.Event] = []

    async def hang(request: httpx.Request) -> httpx.Response:
        assert (request.extensions.get("timeout") or {}).get("read") == call_bounds.BACKGROUND_S
        entered[0].set()
        await asyncio.sleep(3600)
        raise AssertionError("never answered")

    real = httpx.AsyncClient

    class _Wired(real):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs["transport"] = httpx.MockTransport(hang)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _Wired)
    registry("deepseek", "https://api.deepseek.com/v1", "deepseek-v4-flash")
    from kazma_core.memory.belief_extractor import _llm_extract

    async def run() -> tuple[bool, float]:
        entered.append(asyncio.Event())
        task = asyncio.ensure_future(_llm_extract(*_TURNS["en"]))
        await asyncio.wait_for(entered[0].wait(), 10)
        began = time.monotonic()
        ended = await cancel_and_wait(task, what="a deep pass in its bound", timeout=5.0)
        return ended, time.monotonic() - began

    ended, took = asyncio.run(run())
    assert ended is True and took < 2.0


# ── B1b: the deep pass's reasoning level reaches the endpoint's switch ──────


def _level(monkeypatch, level: str) -> None:
    monkeypatch.setitem(call_bounds.BOUNDS, "deep_pass",
                        call_bounds.CallBound("deep_pass", call_bounds.BACKGROUND_S, level))


_ENDPOINTS = {
    "deepseek": ("deepseek", "https://api.deepseek.com/v1", "deepseek-v4-flash"),
    "agent_platform": ("google", "https://aiplatform.googleapis.com/v1/projects/demo-project/locations/"
                       "global/endpoints/openapi", "google/gemini-3.1-flash-lite"),
}
#: What each endpoint's body carries for a level (measured on Agent Platform
#: 2026-12-02; DeepSeek's own documented fields).
_CARRIED = {
    ("deepseek", "low"): {"reasoning_effort": "low"},
    ("deepseek", "off"): {"thinking": {"type": "disabled"}},
    ("agent_platform", "low"): {"reasoning_effort": "low"},
    ("agent_platform", "off"): {"extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}},
}
_SWITCH_FIELDS = ("thinking", "reasoning_effort", "enable_thinking", "extra_body")


def _openai_client(endpoint: str) -> LLMProvider:
    _name, base_url, model = _ENDPOINTS[endpoint]
    return LLMProvider(LLMConfig(base_url=base_url, api_key="demo-provider-key", model=model))


def _deep_pass_with(client: Any, language: str) -> tuple[Any, bool]:
    import kazma_core.model_registry as model_registry

    class _Registry:
        def get_client(self, *args: Any, **kwargs: Any) -> Any:
            return client

    from unittest import mock

    with mock.patch.object(model_registry, "get_model_registry", lambda *a, **k: _Registry()):
        return _deep_pass(language)


@pytest.mark.parametrize("language", ["en", "ar"])
@pytest.mark.parametrize("endpoint", sorted(_ENDPOINTS))
@pytest.mark.parametrize("level", ["low", "off"])
def test_the_deep_pass_carries_its_works_level(wire, monkeypatch, ledger, language, endpoint, level) -> None:
    provider = wire(_Provider(json.dumps({"beliefs": _FACTS[language]}, ensure_ascii=False)))
    _level(monkeypatch, level)
    beliefs, unavailable = _deep_pass_with(_openai_client(endpoint), language)
    assert unavailable is False and beliefs
    [request] = provider.requests
    body = json.loads(request.content)
    assert {k: body[k] for k in _SWITCH_FIELDS if k in body} == _CARRIED[(endpoint, level)]


@pytest.mark.parametrize("endpoint", sorted(_ENDPOINTS))
def test_control_today_the_deep_pass_carries_no_level(wire, monkeypatch, ledger, endpoint) -> None:
    provider = wire(_Provider(json.dumps({"beliefs": _FACTS["en"]})))
    _level(monkeypatch, "low")
    _today(monkeypatch)
    _deep_pass_with(_openai_client(endpoint), "en")
    assert provider.requests and not any(k in json.loads(r.content) for r in provider.requests
                                         for k in _SWITCH_FIELDS)


@pytest.mark.parametrize("endpoint", sorted(_ENDPOINTS))
def test_the_tables_default_sends_a_turns_body(wire, ledger, endpoint) -> None:
    """Until B1b is adopted the table says ``default``: the deep pass's body
    is the body the same call makes outside any bound."""
    provider = wire(_Provider(json.dumps({"beliefs": _FACTS["en"]})))
    assert call_bounds.BOUNDS["deep_pass"].reasoning == "default"
    client = _openai_client(endpoint)
    _deep_pass_with(client, "en")
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    inside = json.loads(provider.requests[0].content)
    with call_bounds.bound_call("deep_pass"):
        bounded = client._chat_payload(messages, None, None, None, None)
    assert bounded == client._chat_payload(messages, None, None, None, None)
    assert not any(k in inside for k in _SWITCH_FIELDS)


# ── The sibling gates, read from the source ─────────────────────────────────


def _sources() -> list[str]:
    out = subprocess.run(["git", "ls-files", "kazma-*/**/*.py", "kazma-*/*.py"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.split()
    return [f for f in out if "/tests/" not in f]


def unbounded_calls(file: str, source: str) -> list[str]:
    """Each ``ledgered_chat(`` call in *source* whose ``work`` the bound table
    does not hold, or names no literal work."""
    out = []
    for node in ast.walk(ast.parse(source, filename=file)):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else (
            node.func.attr if isinstance(node.func, ast.Attribute) else "")
        if name != "ledgered_chat":
            continue
        work = next((k.value for k in node.keywords if k.arg == "work"), None)
        if not (isinstance(work, ast.Constant) and isinstance(work.value, str)
                and work.value in call_bounds.BOUNDS):
            shown = work.value if isinstance(work, ast.Constant) else ast.unparse(work) if work else "none"
            out.append(f"{file}:{node.lineno} work={shown}")
    return out


def test_every_ledgered_call_names_a_bounded_work() -> None:
    found, problems = 0, []
    for file in _sources():
        source = (ROOT / file).read_text(encoding="utf-8")
        if "ledgered_chat" not in source:
            continue
        found += source.count("ledgered_chat(")
        problems += unbounded_calls(file, source)
    assert found >= 6, "the gate read none of memory's calls"
    assert problems == []


def test_control_a_planted_call_with_an_unknown_work_is_found() -> None:
    planted = "async def f(c, m):\n    return await ledgered_chat(c, m, work='mystery')\n"
    assert unbounded_calls("planted.py", planted) == ["planted.py:2 work=mystery"]
    dynamic = "async def f(c, m, w):\n    return await ledgered_chat(c, m, work=w)\n"
    assert unbounded_calls("planted.py", dynamic) == ["planted.py:2 work=w"]


def test_every_work_has_a_level_and_a_bound_under_the_ceiling() -> None:
    for work, bound in call_bounds.BOUNDS.items():
        assert bound.work == work
        assert bound.reasoning in call_bounds.LEVELS
        # None: something waits on the call, so the client's own bound.
        assert bound.timeout_s is None or call_bounds.PERSON_WAITS_S < bound.timeout_s <= call_bounds.CEILING_S
    assert call_bounds.BOUNDS["swarm_lessons"].timeout_s is None


# ── The review of B1 (2 Dec) ────────────────────────────────────────────────


def test_a_swarm_tasks_lesson_step_keeps_the_clients_own_bound(wire, monkeypatch, ledger) -> None:
    """The swarm runs its lesson step inline, before the task's result
    returns and inside its watchdog's budget: 300 s a worker could reap a
    task whose workers succeeded. It keeps the client's own 60 s; the chat's
    lesson refiner, which nobody waits on, keeps the background bound."""
    from kazma_core.skills import self_improvement

    provider = wire(_Provider("NOTHING"))
    client = _openai_client("deepseek")
    monkeypatch.setattr(self_improvement, "_llm_for_delta", lambda: client)
    si = self_improvement.SelfImprovementSkill(enabled=True)

    class _Stage:
        role = worker_name = "writer"
        status, output, error, duration_ms = "completed", "done", "", 10.0

    try:
        asyncio.run(si.analyze(worker_name="writer", task="t", stages=[_Stage()], status="completed"))
    except Exception:  # noqa: BLE001 - only the request's bound is read here
        pass
    assert provider.requests, "the lesson step made no model call"
    assert {provider.read_bound(r) for r in provider.requests} == {call_bounds.PERSON_WAITS_S}

    # The chat's refiner, through the same client and transport.
    provider.requests.clear()
    try:
        asyncio.run(llm_ledger.ledgered_chat(client, [{"role": "user", "content": "x"}], work="lessons"))
    except Exception:  # noqa: BLE001 - the slow provider answers a 300 s bound only
        pass
    seen = [provider.read_bound(r) for r in provider.requests]
    assert seen == [call_bounds.BACKGROUND_S]


def test_a_configured_bound_longer_than_the_works_is_kept(wire) -> None:
    """The bound only lengthens a wait: a client configured past it keeps its
    own (an install's ``llm.timeout`` of 900 s), one shorter is lengthened."""
    provider = wire(_Provider(json.dumps({"beliefs": []})))
    _name, base_url, model = _ENDPOINTS["deepseek"]
    long_client = LLMProvider(LLMConfig(base_url=base_url, api_key="demo-provider-key", model=model, timeout=900))

    async def call(client: LLMProvider) -> None:
        with call_bounds.bound_call("deep_pass"):
            await client.chat([{"role": "user", "content": "x"}])

    asyncio.run(call(long_client))
    asyncio.run(call(_openai_client("deepseek")))
    assert [provider.read_bound(r) for r in provider.requests] == [900.0, call_bounds.BACKGROUND_S]


# Every style the registry builds, as build_client builds it: the style's
# class with the arguments its row gives (an address the fake stands in for).
_STYLE_ROWS: dict[str, tuple[str, dict[str, Any]]] = {
    "openai": ("https://api.deepseek.com/v1", {}),
    "anthropic": ("https://api.anthropic.com/v1", {}),
    "azure": ("https://demo.openai.azure.com", {}),
    "google": ("", {"project_id": "demo-project", "location": "global", "google_mode": "ai_studio"}),
}


def _style_client(style: str) -> Any:
    cls = provider_adapters._resolve(style)
    base_url, extra = _STYLE_ROWS[style]
    return cls(LLMConfig(base_url=base_url, api_key="demo-provider-key", model="demo-model"), **extra)


def _bound_seen(client: Any) -> list[float | None]:
    """The read bound of each request *client* sends for a deep pass."""
    seen: list[float | None] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.extensions.get("timeout") or {}).get("read"))
        if "/messages" in request.url.path:
            return httpx.Response(200, json={"id": "x", "model": "m", "role": "assistant", "stop_reason": "end_turn",
                                             "content": [{"type": "text", "text": "{}"}],
                                             "usage": {"input_tokens": 1, "output_tokens": 1}})
        return httpx.Response(200, json=_answer("{}"))

    async def call() -> None:
        http = await client._get_client()
        http._transport = httpx.MockTransport(handle)
        with call_bounds.bound_call("deep_pass"):
            await client.chat([{"role": "user", "content": "x"}])

    asyncio.run(call())
    return seen


@pytest.mark.parametrize("style", sorted(provider_adapters.ADAPTER_STYLES - {"bedrock"}))
def test_every_http_style_bounds_a_background_request(style) -> None:
    assert style in _STYLE_ROWS, f"a new client style {style!r}: give the gate its row"
    assert _bound_seen(_style_client(style)) == [call_bounds.BACKGROUND_S]


def test_the_styles_the_gate_reads_are_the_registrys() -> None:
    assert set(_STYLE_ROWS) | {"bedrock"} == set(provider_adapters.ADAPTER_STYLES)


def test_bedrock_builds_its_background_client_with_the_bound(monkeypatch) -> None:
    import sys
    import types

    built: list[Any] = []

    class _Boto:
        def converse(self, **request: Any) -> dict[str, Any]:
            return {"output": {"message": {"content": [{"text": "{}"}]}}, "stopReason": "end_turn",
                    "usage": {"inputTokens": 1, "outputTokens": 1}}

    def client(service: str, **kwargs: Any) -> _Boto:
        built.append(kwargs.get("config"))
        return _Boto()

    class _Config:  # botocore.config.Config, as far as the client reads it
        def __init__(self, **kwargs: Any) -> None:
            self.__dict__.update(kwargs)

    botocore = types.ModuleType("botocore")
    botocore.config = types.SimpleNamespace(Config=_Config)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=client))
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.config", botocore.config)
    provider = provider_adapters._resolve("bedrock")(LLMConfig(model="demo-model"), region="us-east-1")

    async def calls() -> None:
        await provider.chat([{"role": "user", "content": "x"}])
        with call_bounds.bound_call("deep_pass"):
            await provider.chat([{"role": "user", "content": "x"}])

    asyncio.run(calls())
    assert built[0] is None  # a person's call: the client it always had
    assert built[1].read_timeout == call_bounds.BACKGROUND_S
    assert built[1].connect_timeout == call_bounds.CONNECT_S
    # One attempt: botocore retries a read timeout by default, which would
    # make one bounded call five (the review of B1). In a Config,
    # ``max_attempts`` counts the retries AFTER the first request and
    # ``total_max_attempts`` counts every request (botocore's Config
    # reference, checked 2 Dec): {"max_attempts": 1} was two attempts.
    assert built[1].retries == {"total_max_attempts": 1, "mode": "standard"}
    assert "max_attempts" not in built[1].retries


def test_control_a_style_that_drops_the_hook_is_found() -> None:
    class _Unhooked(LLMProvider):
        async def _get_client(self) -> httpx.AsyncClient:
            if self._http is None:
                self._http = httpx.AsyncClient(base_url=self.config.base_url,
                                               timeout=httpx.Timeout(self.config.timeout, connect=10.0))
            return self._http

    client = _Unhooked(LLMConfig(base_url="https://api.deepseek.com/v1", api_key="demo-provider-key",
                                 model="demo-model"))
    assert _bound_seen(client) == [call_bounds.PERSON_WAITS_S]


def _level_carried(client: Any) -> bool:
    """Whether a deep pass's level ("low") reaches *client*'s request body."""
    bodies: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=_answer("{}"))

    async def call() -> None:
        http = await client._get_client()
        http._transport = httpx.MockTransport(handle)
        with call_bounds.bound_call("deep_pass"):
            await client.chat([{"role": "user", "content": "x"}])

    asyncio.run(call())
    return any(k in body for body in bodies for k in _SWITCH_FIELDS)


def _carries_or_says_none(cls: type, client: Any) -> bool:
    return (cls.reasoning_switch is False) or _level_carried(client)


@pytest.mark.parametrize("style", sorted(provider_adapters.ADAPTER_STYLES))
def test_every_style_carries_the_level_or_says_it_has_no_switch(monkeypatch, style) -> None:
    _level(monkeypatch, "low")
    cls = provider_adapters._resolve(style)
    assert isinstance(getattr(cls, "reasoning_switch", None), bool), f"{style} does not say"
    if cls.reasoning_switch is False:
        return
    # A style that says it carries the level does, at a switch it knows.
    client = (_openai_client("agent_platform") if style == "openai" else
              cls(LLMConfig(base_url="", api_key="demo-provider-key", model="gemini-3.1-flash-lite"),
                  project_id="demo-project", location="global", google_mode="vertex_ai"))
    if style == "google":
        client.config.api_key = "demo-provider-key"
        client._get_client = LLMProvider._get_client.__get__(client)  # no ADC refresh in a test
    assert _carries_or_says_none(cls, client)


def test_control_a_style_that_drops_the_level_unsaid_is_found(monkeypatch) -> None:
    _level(monkeypatch, "low")

    class _Silent(LLMProvider):
        reasoning_switch = True

        def _chat_payload(self, messages, tools, max_tokens, temperature, model, response_format=None,
                          reasoning=None):
            body = super()._chat_payload(messages, tools, max_tokens, temperature, model, response_format, "")
            for field in _SWITCH_FIELDS:
                body.pop(field, None)
            return body

    _name, base_url, model = _ENDPOINTS["deepseek"]
    client = _Silent(LLMConfig(base_url=base_url, api_key="demo-provider-key", model=model))
    assert _carries_or_says_none(_Silent, client) is False
