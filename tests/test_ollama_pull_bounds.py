"""A model pull is one at a time, and a few a minute (2026-12).

``POST /api/ollama/pull`` started an ``ollama pull`` process for every
request, with no rate limit and no cap: any signed-in role, a member among
them, repeated it with large model names until the disk was full. Now
``discovery.pull_ollama_model`` starts one only while no other runs (a pull
asked meanwhile is answered ``busy``, the route's 409), and the route takes
a few a minute (``rate_limit("ollama_pull", 3)``). Once Spaces is enforced
the route is the admin's (``tests/test_member_install_routes.py``).

Negative controls: the cap taken out, a second pull starts a second process.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any
from unittest.mock import patch

import kazma_ui.rate_limit as rl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.models import discovery
from kazma_core.models.discovery import PULL_BUSY, pull_ollama_model


class _Pull:
    """An ``ollama pull`` process that runs until :meth:`end` is called."""

    def __init__(self, pid: int) -> None:
        self.pid = pid
        self._ended = threading.Event()

    def poll(self) -> int | None:
        return 0 if self._ended.is_set() else None

    def wait(self) -> int:
        assert self._ended.wait(10), "a test pull was never ended"
        return 0

    def end(self) -> None:
        self._ended.set()


@pytest.fixture
def pulls() -> Any:
    """Every pull a test starts, ended and waited for afterwards."""
    started: list[_Pull] = []

    def popen(*_args: Any, **_kwargs: Any) -> _Pull:
        started.append(_Pull(7000 + len(started)))
        return started[-1]

    with patch("subprocess.Popen", side_effect=popen):
        yield started
    waiters = list(discovery._pull_waiters.values())
    for pull in started:
        pull.end()
    for waiter in waiters:
        waiter.join(5)


def _ended(pull: _Pull) -> None:
    waiter = discovery._pull_waiters.get(pull.pid)
    pull.end()
    if waiter is not None:
        waiter.join(5)


def test_a_pull_asked_while_another_runs_is_told_to_wait(pulls) -> None:
    first = asyncio.run(pull_ollama_model("llama3.2"))
    second = asyncio.run(pull_ollama_model("qwen2.5:72b"))
    assert first["status"] == "pulling"
    assert second == {"status": "busy", "model": "qwen2.5:72b", "error": PULL_BUSY}
    assert len(pulls) == 1, "a second process was started"
    _ended(pulls[0])
    third = asyncio.run(pull_ollama_model("qwen2.5:72b"))
    assert third["status"] == "pulling" and len(pulls) == 2, "the next pull starts once the first ends"


def test_control_without_the_cap_every_pull_starts_a_process(pulls, monkeypatch) -> None:
    class _NoneRunning(dict):
        def values(self):  # type: ignore[override]
            return []

    monkeypatch.setattr(discovery, "_pulls_running", _NoneRunning())
    asyncio.run(pull_ollama_model("llama3.2"))
    asyncio.run(pull_ollama_model("qwen2.5:72b"))
    assert len(pulls) == 2


# ── the route ───────────────────────────────────────────────────────────


@pytest.fixture
def client(monkeypatch) -> TestClient:
    from kazma_ui.models_route import create_models_router

    monkeypatch.setattr(rl, "_enabled", lambda: True)
    rl._windows.clear()
    app = FastAPI()
    app.include_router(create_models_router())
    yield TestClient(app)
    rl._windows.clear()


def test_the_route_answers_busy_with_409(client, monkeypatch) -> None:
    async def busy(model: str) -> dict[str, Any]:
        return {"status": "busy", "model": model, "error": PULL_BUSY}

    monkeypatch.setattr(discovery, "pull_ollama_model", busy)
    answer = client.post("/api/ollama/pull", json={"model": "llama3.2"})
    assert answer.status_code == 409 and answer.json()["status"] == "busy"


def test_the_route_takes_a_few_a_minute(client, monkeypatch) -> None:
    started: list[str] = []

    async def pull(model: str) -> dict[str, Any]:
        started.append(model)
        return {"status": "error", "model": model, "error": "stub"}

    monkeypatch.setattr(discovery, "pull_ollama_model", pull)
    answers = [client.post("/api/ollama/pull", json={"model": f"m{i}"}).status_code for i in range(4)]
    assert answers == [200, 200, 200, 429], answers
    assert len(started) == 3, "the refused request started nothing"
