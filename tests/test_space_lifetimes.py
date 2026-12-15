"""Scope and cleanup checks across settings and background work."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from kazma_core.spaces import scope


def test_unbound_workspace():
    from kazma_core.stores.workspaces import WorkspaceStore

    with scope.as_if_enforced(), pytest.raises(scope.NoSpaceBound):
        WorkspaceStore._space()


def test_chat_forget_refreshes_snapshot():
    from kazma_core import settings_snapshot
    from kazma_core.config_store import get_config_store
    from kazma_core.spaces.space_data import forget_chat_state

    key = "plan_mode.audit-chat"
    get_config_store().set(key, "distinct chat value")
    settings_snapshot.write_snapshot()
    assert forget_chat_state("audit-chat") == 1
    assert "distinct chat value" not in settings_snapshot._snapshot_path().read_text(encoding="utf-8")


def test_install_names_in_space_settings():
    from kazma_core.config_store import _pointer_belongs_to, _pointer_made_here

    name = "cfg:voice.livekit.api_secret"
    path = "tenant.somewhere.voice.livekit.api_secret"
    assert not _pointer_made_here(name, path)
    assert not _pointer_belongs_to(name, path)
    assert not _pointer_belongs_to(name, "tenant.somewhere.voice")
    assert not _pointer_belongs_to("cfg:llm.api_key", "llm")
    assert _pointer_belongs_to(name, "voice.livekit.api_secret")


def test_children_only_see_jobs_here(monkeypatch):
    from kazma_core.agent.child_run_tool import _query_crawl
    from kazma_core.web_acquire import crawl_jobs

    monkeypatch.setattr(crawl_jobs, "failure_reason", lambda row: "")
    monkeypatch.setattr(crawl_jobs, "jobs_here", lambda: {"mine"})
    monkeypatch.setattr(crawl_jobs, "inspect_jobs",
                        lambda key, within=None: {} if within is None or key in within else None)
    with scope.as_if_enforced(), scope.bind_scope("team", "member"):
        assert not _query_crawl("legacy")[0]
        assert _query_crawl("mine")[0]


def test_removed_crawler_cannot_fetch(monkeypatch):
    from kazma_core.spaces import identity
    from kazma_core.stores.knowledge_ingest import _knowledge_off_now

    monkeypatch.setattr(identity, "read_registry", lambda: {"accounts": {"person": {}}})
    monkeypatch.setattr(identity, "left_here", lambda reg, space, person: space == "former")
    with scope.as_if_enforced(), scope.bind_scope("former", "person"):
        assert _knowledge_off_now("person")


def test_member_dashboard_hides_global_breaker(monkeypatch):
    from kazma_ui import dashboard

    monkeypatch.setattr(dashboard, "require_admin", lambda request: object())
    monkeypatch.setattr(dashboard, "_cost_breaker", SimpleNamespace(
        status=lambda: {"current_cost": 91, "seconds_since_user": 45}))
    monkeypatch.setattr(dashboard, "_get_metrics", lambda: {"total_cost": 3})
    monkeypatch.setattr(dashboard, "_get_trace_data", lambda: [])
    with scope.as_if_enforced(), scope.bind_scope("team", "member"):
        body = json.loads(dashboard.dashboard_status(SimpleNamespace()).body)
    assert body["cost"]["current"] == 3
    assert "seconds_since_user" not in body["circuit_breaker"]


def test_photo_decode_bounds():
    from kazma_core.spaces import photos
    from kazma_ui.person_photo_api import create_person_photo_router

    assert photos.MAX_PIXELS <= 12_000_000
    with photos._DECODER, pytest.raises(photos.PhotoRefused, match="photo_busy"):
        photos._square(b"image")
    upload = next(r for r in create_person_photo_router().routes if "POST" in r.methods)
    assert upload.dependencies


def test_replica_default_is_opaque(monkeypatch):
    import socket

    from kazma_ui.replica_affinity import replica_id

    monkeypatch.delenv("KAZMA_REPLICA_ID", raising=False)
    monkeypatch.setattr(socket, "gethostname", lambda: "private-node")
    assert replica_id() == replica_id() != "private-node"


async def test_readiness_public_answer(monkeypatch):
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    from kazma_ui import health

    async def report(**kwargs):
        return JSONResponse({"status": "unhealthy", "checks": {"provider": "details"}}, status_code=503)

    monkeypatch.setattr(health, "_readiness", report)
    request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace()),
                       "headers": [], "client": ("192.0.2.1", 4312)})
    answer = await health.readiness(request)
    assert answer.status_code == 503 and json.loads(answer.body) == {"status": "unhealthy"}


async def test_ending_one_session_wakes_streams():
    import asyncio

    from kazma_core.security import web_sessions as sessions
    from kazma_ui import live_connections as live

    queue = asyncio.Queue()
    wake = object()
    with sessions.session_lifetime("lost"), live.stream_watched("person", "space", queue, wake):
        sessions._cache_evict(sessions.SESSION_KEY_PREFIX + sessions._hash("lost"), revoked=True)
        live._on_signed_out("person", kept=True)
        signal = asyncio.get_running_loop().create_future()
        asyncio.get_running_loop().call_soon(signal.set_result, True)
        await signal
        assert queue.get_nowait() is wake


def test_session_end_only_marks_its_own_stream():
    from kazma_core.security import web_sessions as sessions

    with sessions.session_lifetime("one"), sessions.watch_session() as first:
        with sessions.session_lifetime("two"), sessions.watch_session() as second:
            sessions._cache_evict(sessions.SESSION_KEY_PREFIX + sessions._hash("one"), revoked=True)
            assert first.is_set()
            assert not second.is_set()


async def test_departure_only_stops_the_members_own_crawls(monkeypatch):
    from kazma_core.spaces import departure_ends
    from kazma_core.web_acquire import crawl_jobs

    own = {"space": "team", "asker": "a", "status": "running"}
    rows = {"mine": own, "other": dict(own, asker="b"), "away": dict(own, space="away"),
            "research": dict(own, kind="research_pipeline")}
    stopped = []

    async def stop(key):
        stopped.append(key)
        return True

    monkeypatch.setattr(crawl_jobs, "_read", lambda: (None, rows))
    monkeypatch.setattr(crawl_jobs, "stop", stop)
    assert await departure_ends._crawls("a", "team") == 1
    assert stopped == ["mine"]


async def test_revoked_stream_cannot_replay_the_next_frame(monkeypatch):
    from kazma_core.security import web_sessions as sessions
    from kazma_ui.delivery import TurnBroker
    from kazma_ui.sse_chat import _streaming as streaming

    broker = TurnBroker()
    monkeypatch.setattr(streaming, "get_turn_broker", lambda: broker)
    monkeypatch.setattr(streaming, "is_turn_running", lambda thread_id: False)
    monkeypatch.setattr(broker, "resume", lambda *args: ([{"type": "turn_complete", "seq": 1}], False, 1))
    with sessions.session_lifetime("revoked-device"):
        stream = streaming._sse_attach_stream("chat", "window", 0, replay_is_history=True)
        assert "resumed" in await anext(stream)
        sessions._cache_evict(sessions.SESSION_KEY_PREFIX + sessions._hash("revoked-device"), revoked=True)
        assert await anext(stream, None) is None
