"""A council world for tests: scripted stand-in models, never a provider.

Every seat's client is a :class:`ScriptedClient`: it answers from a script
keyed by ``(seat model, kind, round)`` and records every input it was sent.
The registry is a stand-in with exact provider rows; the vault's answer is
:attr:`World.no_key`. Nothing here calls the network, a real model or the
embedder (testing-1).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from kazma_core.llm_provider import LLMError, LLMResponse

#: Round of a prompt, read from the council's own words.
_ROUND = re.compile(r"(?:This is round|هذه الجولة) (\d+)")


def kind_of(messages: list[dict[str, str]]) -> tuple[str, int]:
    """What a council prompt asks for: ``(kind, round)``."""
    system = messages[0]["content"]
    user = messages[-1]["content"]
    if "This is the opening" in system or "هذا هو الافتتاح" in system:
        return "opening", 1
    if "The council is closing" in system or "المجلس يُختتم" in system:
        return "close", 0
    if "asks you directly" in system or "يسألك الشخص مباشرة" in system:
        return "direct", 0
    m = _ROUND.search(user)
    return "full", int(m.group(1)) if m else 0


def default_answer(model: str, kind: str, round_no: int) -> str:
    """A scripted answer: a unique marker, and a positions block."""
    marker = f"[{model}:{kind}:{round_no}]"
    if kind == "opening":
        name = f"Cost of {model}"[:28]
        return (f"Opening view {marker}.\nI think the subject turns on cost.\n\nPOSITIONS\n"
                f"NEW: {name} | {model} says cost decides it | agree — {marker}\nEND")
    if kind == "full":
        if round_no >= 3:
            return "NOTHING NEW"
        return f"Round view {marker}.\n\nPOSITIONS\nP1: agree — it holds\nP2: disagree — not shown\nEND"
    return f"Final view {marker}."


@dataclass
class _Config:
    model: str
    max_tokens: int = 8192
    fallback_model: Any = None
    price: tuple[float | None, float | None] = (1.0, 2.0)

    def call_price(self) -> tuple[float | None, float | None, None]:
        return self.price[0], self.price[1], None


@dataclass
class ScriptedClient:
    provider_name: str
    config: _Config
    world: World

    async def chat(self, messages, tools=None, max_tokens=None, temperature=None, model=None,
                   response_format=None, reasoning=None):
        self.world.calls.append({"provider": self.provider_name, "model": self.config.model,
                                 "messages": messages, "tools": tools, "max_tokens": max_tokens})
        kind, round_no = kind_of(messages)
        hook = self.world.before_answer
        if hook is not None:
            await hook(self, kind, round_no)
        fault = self.world.faults.get(self.config.model)
        if fault is not None:
            raise fault
        script = self.world.scripts.get((self.config.model, kind, round_no))
        text = script if script is not None else default_answer(self.config.model, kind, round_no)
        answered = self.world.answered_as.get(self.config.model, self.config.model)
        price = self.config.price
        known = price[0] is not None
        cost = (100 * price[0] + 50 * price[1]) / 1_000_000 if known else 0.0
        return LLMResponse(content=text, finish_reason="stop", model=answered,
                           usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
                           cost_usd=cost, cost_known=known, thinking=f"thinking of {self.config.model}")


@dataclass
class World:
    """Stand-in providers: ``rows`` by name, each with its models."""

    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    no_key: set[str] = field(default_factory=set)
    calls: list[dict[str, Any]] = field(default_factory=list)
    scripts: dict[tuple[str, str, int], str] = field(default_factory=dict)
    faults: dict[str, BaseException] = field(default_factory=dict)
    answered_as: dict[str, str] = field(default_factory=dict)
    prices: dict[str, tuple[float | None, float | None]] = field(default_factory=dict)
    before_answer: Callable[..., Any] | None = None
    built: list[tuple[str, str]] = field(default_factory=list)
    get_client_calls: list[Any] = field(default_factory=list)

    # The registry's face.
    def list_providers(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.rows.values()]

    def get_provider(self, name: str) -> dict[str, Any] | None:
        for r in self.rows.values():
            if r["name"].lower() == str(name).lower():
                return dict(r)
        return None

    def get_client_by_provider(self, provider: str, model: str | None = None) -> ScriptedClient | None:
        row = self.rows.get(provider)
        if row is None or not row.get("enabled", True):
            return None
        self.built.append((provider, str(model)))
        return ScriptedClient(provider, _Config(str(model), price=self.prices.get(str(model), (1.0, 2.0))), self)

    def get_client(self, model: str | None = None) -> ScriptedClient:
        self.get_client_calls.append(model)
        row = next(iter(self.rows.values()))
        return ScriptedClient(row["name"], _Config(str(model or row["models"][0])), self)

    async def release_client(self, client: Any) -> None:
        return None


def make_world(monkeypatch, seats: int = 3, *, providers: int | None = None) -> World:
    """A world of *seats* models over *providers* stand-in providers, and the
    product's model-facing seams pointed at it."""
    import kazma_core.agent.resilient_chat as resilient
    import kazma_core.council.engine as engine
    import kazma_core.model_registry as model_registry
    import kazma_core.provider_check as provider_check

    world = World()
    providers = providers or seats
    for p in range(providers):
        name = f"prov{p}"
        world.rows[name] = {"name": name, "display_name": f"Provider {p}", "enabled": True,
                            "base_url": f"https://prov{p}.example.invalid/v1", "models": []}
    for i in range(seats):
        world.rows[f"prov{i % providers}"]["models"].append(f"model-{i}")
    monkeypatch.setattr(model_registry, "get_model_registry", lambda: world)
    monkeypatch.setattr(provider_check, "credentials_problem",
                        lambda registry, entry, key="": "api_key_required" if entry["name"] in world.no_key else None)

    async def _no_record(**_kw: Any) -> None:
        return None

    async def _no_wait(_s: float) -> None:
        return None

    monkeypatch.setattr(resilient, "_record", _no_record)
    # Only resilient_chat's own backoff waits nothing; asyncio stays as it is.
    monkeypatch.setattr(resilient, "asyncio", SimpleNamespace(
        sleep=_no_wait, to_thread=asyncio.to_thread, TimeoutError=asyncio.TimeoutError))
    monkeypatch.setattr(engine, "_install_over", lambda: False)
    return world


def seats_of(world: World, n: int | None = None) -> list[dict[str, str]]:
    out = [{"provider": r["name"], "model": m} for r in world.rows.values() for m in r["models"]]
    out.sort(key=lambda s: int(s["model"].split("-")[1]))
    return out[:n] if n else out


async def wait_for(council_id: str, statuses: tuple[str, ...], *, timeout: float = 20.0) -> dict[str, Any]:
    """Wait until the council is in one of *statuses* and its driver let go.

    Only rows read after the driver was seen gone count: rows read while it
    ran can be from before its last write, however late the read returns
    (a slow runner; ``tests/test_council_slow_reads.py``)."""
    from kazma_core.council import engine, store
    from kazma_core.spaces.scope import require_scope

    s = require_scope()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        let_go = not engine.running(council_id)
        state = await asyncio.to_thread(store.load_state, s.space_id, s.asker, council_id)
        if let_go and state is not None and state["council"]["status"] in statuses:
            return state
        await asyncio.sleep(0.02)
    state = await asyncio.to_thread(store.load_state, s.space_id, s.asker, council_id)
    raise AssertionError(f"council never reached {statuses}: {state and state['council']['status']}")


def settled_turns(state: dict[str, Any]) -> list[tuple[int, str, str]]:
    """``(round, kind, seat)`` of every settled model turn, in order."""
    return [(int(m["round"]), str(m["kind"]), str(m["seat"])) for m in state["messages"]
            if m["seat"] and m["state"] in ("done", "failed", "refused")]


async def state_of(council_id: str) -> dict[str, Any]:
    """The council's rows, read off the loop for the bound person."""
    from kazma_core.council import store
    from kazma_core.spaces.scope import require_scope

    s = require_scope()
    return await asyncio.to_thread(store.load_state, s.space_id, s.asker, council_id)


async def paused_after_opening(world: World, n: int = 2, *, subject: str = "", **kw: Any) -> str:
    """A council of *n* seats whose opening is answered, stopped by its
    person and let go by its driver."""
    from kazma_core.council import engine

    # Every turn after the opening waits until the stop is asked for: on a
    # slow runner the instant stand-ins otherwise finished the whole council
    # ("done") before this read the openings (CI, PR 279).
    stop_asked = asyncio.Event()
    prior = world.before_answer

    async def hold_after_opening(client: Any, kind: str, round_no: int) -> None:
        if prior is not None:
            await prior(client, kind, round_no)
        if kind != "opening":
            await stop_asked.wait()

    world.before_answer = hold_after_opening
    try:
        cid = await engine.start(subject=subject or "Should a small clinic move its booking to a cloud service?",
                                 seats=seats_of(world, n), max_rounds=6, **kw)
        for _ in range(500):
            st = await state_of(cid)
            done = [m for m in st["messages"] if m["kind"] == "opening" and m["state"] == "done"]
            if len(done) == n and all(m["state"] != "writing" for m in st["messages"]):
                break
            await asyncio.sleep(0.01)
        await engine.stop(cid)
    finally:
        stop_asked.set()
        world.before_answer = prior
    await wait_for(cid, ("paused",))
    return cid


def count_calls(monkeypatch, module: Any, name: str) -> dict[str, int]:
    """Count the calls to ``module.name`` from here on: ``{"n": calls}``."""
    real = getattr(module, name)
    seen = {"n": 0}

    def counted(*a: Any, **kw: Any) -> Any:
        seen["n"] += 1
        return real(*a, **kw)

    monkeypatch.setattr(module, name, counted)
    return seen


def question_to(state: dict[str, Any], letter: str) -> dict[str, Any]:
    """The person's last direct question to *letter*."""
    return [m for m in state["messages"] if m["kind"] == "me" and m["addressed_to"] == letter][-1]


def answers_to(state: dict[str, Any], question_id: str) -> list[dict[str, Any]]:
    """The direct answers to one question."""
    return [m for m in state["messages"] if m["kind"] == "direct" and m["addressed_to"] == question_id]


def real_client(provider: str, model: str, http_log: list[dict[str, Any]], *, answer: Callable[..., Any],
                price: tuple[float, float] = (10.0, 40.0), first_post: BaseException | None = None,
                before: Callable[..., Any] | None = None) -> Any:
    """A real ``LLMProvider`` over a stand-in HTTP transport, never a
    provider. *answer(call_no, cap, kind, round)* gives ``(content,
    finish_reason, usage or None)``; *first_post* is raised by the model's
    first post (after it is logged: it may have reached the provider);
    *before(kind)* is awaited before each answer."""
    from unittest.mock import AsyncMock, MagicMock

    from kazma_core.llm_provider import LLMConfig, LLMProvider

    cfg = LLMConfig(base_url=f"https://{provider}.example.invalid/v1", api_key="demo-key-not-real",
                    model=model, max_tokens=8192, input_cost_per_1m=price[0], output_cost_per_1m=price[1])
    client = LLMProvider(cfg)

    class FakeHTTP:
        async def post(self, url: str, json: dict[str, Any]) -> Any:
            mine = [c for c in http_log if c["model"] == model]
            cap = int(json.get("max_tokens") or json.get("max_completion_tokens") or 0)
            kind, round_no = kind_of(json["messages"])
            http_log.append({"model": model, "max_tokens": cap, "kind": kind})
            if first_post is not None and not mine:
                raise first_post
            if before is not None:
                await before(kind)
            content, finish, usage = answer(len(mine) + 1, cap, kind, round_no)
            r = MagicMock()
            r.raise_for_status = MagicMock()
            r.status_code = 200
            body: dict[str, Any] = {"choices": [{"message": {"content": content}, "finish_reason": finish}]}
            if usage is not None:
                body["usage"] = usage
            r.json = MagicMock(return_value=body)
            return r

    client._get_client = AsyncMock(return_value=FakeHTTP())
    return client


__all__ = ["LLMError", "ScriptedClient", "World", "answers_to", "count_calls", "default_answer", "kind_of",
           "make_world", "paused_after_opening", "question_to", "real_client", "seats_of", "settled_turns",
           "state_of", "wait_for"]
