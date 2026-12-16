"""A stream ends when its reader may no longer read it.

The chat's stream and every socket already ended when their person left the
space or signed out (``test_departed_connections_closed.py``). The Research
and Swarm progress streams asked only when they opened: a person taken out of
a shared space, or signed out, went on receiving that space's reports and
worker output until the work ended. Both, and the telemetry stream, now go
through ``live_connections.ends_with_access``.

The gate at the end holds every streamed answer of the web app to it, or to a
reason why it cannot outlive its reader's access.
"""

from __future__ import annotations

import ast
import asyncio
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.security import web_sessions as sessions
from kazma_core.spaces import departures, identity, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, bind_scope

from kazma_ui import live_connections

UI = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui"


@pytest.fixture
def team(monkeypatch):
    from kazma_core.security.vault import reset_posture_cache

    monkeypatch.setattr(scope, "_enforced", True)
    get_config_store().delete(identity.REGISTRY_KEY)
    reem = people.create_person("Reem", "a-long-enough-password", by=OWNER_ACCOUNT_ID)["id"]
    omar = people.create_person("Omar", "a-long-enough-password", by=OWNER_ACCOUNT_ID)["id"]
    space = people.create_shared_space("Team", by=OWNER_ACCOUNT_ID)["id"]
    for person in (reem, omar):
        people.add_member(space, person, by=OWNER_ACCOUNT_ID)
    try:
        yield {"space": space, "reem": reem, "omar": omar}
    finally:
        get_config_store().delete(identity.REGISTRY_KEY)
        reset_posture_cache()


def _route(router: Any, path: str) -> Any:
    return next(r.endpoint for r in router.routes if r.path == path)


class _Request:
    headers: dict[str, str] = {}
    query_params: dict[str, str] = {}
    cookies: dict[str, str] = {}
    client = SimpleNamespace(host="192.0.2.7")
    scope: dict[str, Any] = {"type": "http", "client": ("192.0.2.7", 1), "headers": []}

    async def is_disconnected(self) -> bool:
        return False


class _Research:
    """The Research progress stream, on a real session of the space."""

    def __init__(self, team: dict[str, str], _monkeypatch: Any) -> None:
        from kazma_core.tools import research_session
        from kazma_ui.research_panel.routes import create_research_router

        self.module = research_session
        with bind_scope(team["space"], team["reem"]):
            self.id = research_session.create_session("Dates in the Gulf").id
        self.open_route = _route(create_research_router(), "/api/research/sessions/{session_id}/stream")

    async def open(self) -> Any:
        return await self.open_route(self.id, _Request())

    def emit(self, text: str) -> None:
        self.module._publish(self.id, {"type": "progress", "message": text})


class _Swarm:
    """The Swarm task stream, on a running task of the space."""

    def __init__(self, team: dict[str, str], monkeypatch: Any) -> None:
        from kazma_core.swarm import single_operator
        from kazma_ui import swarm_sse

        task = SimpleNamespace(id="task-1", status="running", result=None, metadata={})
        engine = SimpleNamespace(task_store=None, get_task=lambda _id: task)
        monkeypatch.setattr(swarm_sse, "get_swarm_engine", lambda: engine)
        monkeypatch.setattr(single_operator, "task_of_this_space", lambda _task: True)
        self.bus = swarm_sse.SSEEventBus()
        self.open_route = _route(swarm_sse.create_sse_router(event_bus=self.bus),
                                 "/api/swarm/tasks/{task_id}/stream")

    async def open(self) -> Any:
        return await self.open_route("task-1", _Request())

    def emit(self, text: str) -> None:
        self.bus.emit("task-1", "worker_completed", {"output_preview": text})


SOURCES = {"research": _Research, "swarm": _Swarm}


async def _read(stream: AsyncGenerator[str, None], into: list[str], ready: asyncio.Event) -> None:
    async for frame in stream:
        into.append(frame)
        ready.set()


async def _two_readers(team: dict[str, str], source: Any, end_access: Any) -> tuple[list[str], list[str], bool]:
    """Reem and Omar each read the stream; *end_access* ends Reem's access;
    then something private is emitted. What each received after that, and
    whether Reem's stream ended."""
    seen: dict[str, list[str]] = {"reem": [], "omar": []}
    tasks = {}
    ready = {name: asyncio.Event() for name in seen}
    for name in seen:
        with bind_scope(team["space"], team[name]), sessions.session_lifetime(f"cookie-of-{name}"):
            answer = await source.open()
            tasks[name] = asyncio.create_task(_read(answer.body_iterator, seen[name], ready[name]))
    try:
        async with asyncio.timeout(10):
            while not all(event.is_set() for event in ready.values()):
                source.emit("a first line")
                await asyncio.sleep(0.02)
        await asyncio.to_thread(end_access)
        before = {name: len(frames) for name, frames in seen.items()}
        source.emit("PRIVATE result")
        for _ in range(60):
            await asyncio.sleep(0.02)
            if any("PRIVATE" in f for f in seen["omar"]) and tasks["reem"].done():
                break
        return seen["reem"][before["reem"]:], seen["omar"][before["omar"]:], tasks["reem"].done()
    finally:
        for task in tasks.values():
            task.cancel()
        await asyncio.gather(*tasks.values(), return_exceptions=True)


def _leaves(team: dict[str, str]) -> Any:
    return lambda: people.remove_member(team["space"], team["reem"], by=OWNER_ACCOUNT_ID)


def _signs_out(team: dict[str, str]) -> Any:
    return lambda: departures.signed_out([team["reem"]])


def _that_session_ends(_team: dict[str, str]) -> Any:
    return lambda: sessions._cache_evict(
        sessions.SESSION_KEY_PREFIX + sessions._hash("cookie-of-reem"), revoked=True)


ENDINGS = {"leaves the space": _leaves, "signs out everywhere": _signs_out,
           "loses that session": _that_session_ends}


@pytest.mark.parametrize("ending", ENDINGS)
@pytest.mark.parametrize("kind", SOURCES)
async def test_nothing_more_is_sent_to_a_reader_whose_access_ended(team, monkeypatch, kind, ending):
    source = SOURCES[kind](team, monkeypatch)
    reem, omar, ended = await _two_readers(team, source, ENDINGS[ending](team))
    assert not any("PRIVATE" in f for f in reem), reem
    assert ended, "the stream stayed open"
    assert any("PRIVATE" in f for f in omar), "another member's stream must go on"


@pytest.mark.parametrize("kind", SOURCES)
async def test_control_a_stream_that_is_not_held_to_it_goes_on_sending(team, monkeypatch, kind):
    def as_it_was(frames: Any, *, what: str) -> Any:
        return frames

    monkeypatch.setattr(live_connections, "ends_with_access", as_it_was)
    source = SOURCES[kind](team, monkeypatch)
    reem, _omar, ended = await _two_readers(team, source, _leaves(team))
    assert any("PRIVATE" in f for f in reem) and not ended


# ── The wrapper itself ───────────────────────────────────────────────


async def test_every_frame_passes_in_order_and_the_source_is_closed():
    closed = []

    async def frames() -> AsyncGenerator[str, None]:
        try:
            for n in range(50):
                yield str(n)
        finally:
            closed.append(True)

    got = [f async for f in live_connections.ends_with_access(frames(), what="test")]
    assert got == [str(n) for n in range(50)] and closed == [True]


async def test_a_reader_that_goes_away_closes_the_source():
    closed = asyncio.Event()

    async def frames() -> AsyncGenerator[str, None]:
        try:
            while True:
                yield "x"
                await asyncio.sleep(0.01)
        finally:
            closed.set()

    stream = live_connections.ends_with_access(frames(), what="test")
    assert await anext(stream) == "x"
    await stream.aclose()
    async with asyncio.timeout(2):
        await closed.wait()


async def test_a_slow_reader_holds_the_source_back():
    made = []

    async def frames() -> AsyncGenerator[str, None]:
        for n in range(100):
            made.append(n)
            yield str(n)

    stream = live_connections.ends_with_access(frames(), what="test")
    await anext(stream)
    for _ in range(200):  # every chance to run on: the loop turns, no clock
        await asyncio.sleep(0)
    assert len(made) <= 4, "the whole stream was read into memory for one frame"
    await stream.aclose()


async def test_the_sources_own_failure_is_raised():
    async def frames() -> AsyncGenerator[str, None]:
        yield "one"
        raise RuntimeError("the source broke")

    got = []
    with pytest.raises(RuntimeError, match="the source broke"):
        async for frame in live_connections.ends_with_access(frames(), what="test"):
            got.append(frame)
    assert got == ["one"]


async def test_a_session_already_ended_is_sent_nothing():
    async def frames() -> AsyncGenerator[str, None]:
        yield "private"

    with sessions.session_lifetime("gone-already"):
        sessions._cache_evict(sessions.SESSION_KEY_PREFIX + sessions._hash("gone-already"), revoked=True)
        assert [f async for f in live_connections.ends_with_access(frames(), what="test")] == []


# ── Every streamed answer ────────────────────────────────────────────

#: A module whose streamed answers do not go through ``ends_with_access``,
#: and why none of them outlives its reader's access.
ENDS_ANOTHER_WAY = {
    "sse_chat/__init__.py": "a turn's frames are read through _sse_attach_stream, which watches the reader "
                            "itself (test_departed_connections_closed.py); the others are finished one-off replies",
    "sse_chat/_capacity.py": "a command's finished reply, a few frames with no wait between them",
    "memory_api.py": "a file download of rows read in one go, not a stream that waits for news",
}


def _unheld(source: str) -> list[int]:
    """The lines of *source* that answer with a stream ``ends_with_access`` does not hold."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", ""))
                in ("StreamingResponse", "EventSourceResponse")):
            continue
        body = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "content"), None)
        held = isinstance(body, ast.Call) and getattr(body.func, "id", getattr(body.func, "attr", "")) == "ends_with_access"
        if not held:
            lines.append(node.lineno)
    return lines


def test_every_stream_ends_with_access_or_says_why_not():
    found = {}
    for path in sorted(UI.rglob("*.py")):
        lines = _unheld(path.read_text(encoding="utf-8"))
        if lines:
            found[path.relative_to(UI).as_posix()] = lines
    missing = {name: lines for name, lines in found.items() if name not in ENDS_ANOTHER_WAY}
    assert not missing, ("These answers stream without ending when their reader's access does. Wrap the generator in "
                         f"live_connections.ends_with_access, or declare why in ENDS_ANOTHER_WAY: {missing}")
    stale = sorted(set(ENDS_ANOTHER_WAY) - set(found))
    assert not stale, f"declared but no longer streaming: {stale}"


def test_every_socket_is_watched():
    """A module that accepts a socket registers it, so it closes with its
    person's access. (``app.py`` only mounts the voice module's.)"""
    for path in sorted(UI.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "await websocket.accept(" in source or "await ws.accept(" in source:
            assert "socket_watched(" in source, f"{path.name} opens a socket nothing closes when its person leaves"


def test_control_the_gate_sees_a_bare_stream():
    assert _unheld("return StreamingResponse(event_gen(), media_type='text/event-stream')") == [1]
    assert _unheld("return StreamingResponse(content=gen())") == [1]
    assert _unheld("return StreamingResponse(ends_with_access(event_gen(), what='x'))") == []
