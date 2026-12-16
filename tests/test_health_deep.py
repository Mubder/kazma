"""Tests for the deep health canary (GET /health/deep).

The canary exists to catch SILENT failures (the recall NameError that was
swallowed for a day, dangling-import breakage, read-only settings) — each
check exercises one real roundtrip. These tests run the canary against a
minimal FastAPI app under the suite's isolated config/memory fixtures.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kazma_ui import health as health_mod
from kazma_ui.health import router as health_router


@pytest.fixture()
def client():
    app = FastAPI()
    app.include_router(health_router)
    # Reset the TTL cache so each test computes fresh results.
    health_mod._deep_cache.update(ts=0.0, payload=None)
    return TestClient(app)


def test_deep_canary_healthy(client):
    resp = client.get("/health/deep")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["status"] == "healthy"
    assert not data.get("cached")  # fresh (not TTL-cached) response
    for name in (
        "config_roundtrip",
        "memory_recall",
        "workspace_binding",
        "research_stack",
        "brain_imports",
        "database",
    ):
        assert name in data["checks"], f"missing check: {name}"
        assert data["checks"][name]["status"] in ("ok", "degraded"), (
            f"{name}: {data['checks'][name]}"
        )
    # The canary's own checks report latency (check_database is reused from
    # the structural health module and does not).
    for name in (
        "config_roundtrip",
        "memory_recall",
        "workspace_binding",
        "research_stack",
        "brain_imports",
    ):
        assert "latency_ms" in data["checks"][name]


def test_deep_canary_ttl_cache(client):
    first = client.get("/health/deep").json()
    second = client.get("/health/deep")
    assert second.status_code == 200
    data = second.json()
    assert data["cached"] is True
    assert 0 <= data["age_seconds"] < _TTL_WINDOW
    # Cached payload carries the same checks as a fresh one.
    assert set(data["checks"]) == set(first["checks"])


_TTL_WINDOW = 35  # slightly above the 30s cache window


def test_deep_canary_unhealthy_on_failed_check(client, monkeypatch):
    """One failed check → 503 + status unhealthy (alerting-friendly)."""
    monkeypatch.setattr(
        health_mod,
        "_check_workspace_binding",
        lambda: {"status": "failed", "component": "workspace_binding", "error": "boom"},
    )
    resp = client.get("/health/deep")
    assert resp.status_code == 503
    data = resp.json()
    assert data["ok"] is False
    assert data["status"] == "unhealthy"
    assert data["failed"] == ["workspace_binding"]


def test_config_roundtrip_cleans_up_after_itself(client):
    """The canary must not leave its probe key behind in the store."""
    client.get("/health/deep")
    from kazma_core.config_store import get_config_store

    assert get_config_store().get("system.canary.config_roundtrip") is None


# ── One run at a time (the endpoint is open before sign-in) ────────────


def _counted_checks(monkeypatch, *, status="ok"):
    """Every deep check replaced by a slow one that counts its starts."""
    import asyncio
    import threading
    import time

    started: dict[str, int] = {}
    lock = threading.Lock()

    def sync(name):
        def check():
            with lock:
                started[name] = started.get(name, 0) + 1
            time.sleep(0.2)
            return {"status": status, "component": name}
        return check

    async def recall():
        with lock:
            started["memory_recall"] = started.get("memory_recall", 0) + 1
        await asyncio.sleep(0.2)
        return {"status": status, "component": "memory_recall"}

    monkeypatch.setattr(health_mod, "_check_memory_recall", recall)
    for attr in ("_check_config_roundtrip", "_check_workspace_binding",
                 "_check_research_stack", "_check_brain_imports", "check_database"):
        monkeypatch.setattr(health_mod, attr, sync(attr))
    health_mod._deep_cache.update(ts=0.0, payload=None)
    return started


def test_a_burst_runs_the_checks_once(monkeypatch):
    import asyncio

    started = _counted_checks(monkeypatch)

    async def burst():
        return await asyncio.gather(*(health_mod.deep_canary() for _ in range(40)))

    answers = asyncio.run(burst())
    assert {a.status_code for a in answers} == {200}
    assert len(started) == 6 and set(started.values()) == {1}, started


def test_a_caller_that_goes_away_does_not_end_the_run(monkeypatch):
    import asyncio

    started = _counted_checks(monkeypatch)

    async def scenario():
        first = asyncio.create_task(health_mod.deep_canary())
        second = asyncio.create_task(health_mod.deep_canary())
        await asyncio.sleep(0.05)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        return await second

    assert asyncio.run(scenario()).status_code == 200
    assert set(started.values()) == {1}, started


def test_a_check_that_hangs_is_answered_and_not_started_again(monkeypatch):
    import asyncio
    import threading

    started = _counted_checks(monkeypatch)
    let_go, hung = threading.Event(), []

    def hangs():
        hung.append(1)
        let_go.wait(10)
        return {"status": "ok", "component": "database"}

    monkeypatch.setattr(health_mod, "check_database", hangs)
    monkeypatch.setattr(health_mod, "_DEEP_CHECK_CAP_S", 0.4)

    async def scenario():
        answers = [await health_mod.deep_canary()]
        health_mod._deep_cache.update(ts=0.0, payload=None)
        answers.append(await health_mod.deep_canary())
        let_go.set()
        return answers

    try:
        answers = asyncio.run(scenario())
    finally:
        let_go.set()
    assert [a.status_code for a in answers] == [503, 503]
    assert hung == [1], "a second run started the hung check again"
    assert started["_check_brain_imports"] == 2, "the other checks run again"


def test_a_replayed_failure_is_still_a_failure(client, monkeypatch):
    """The cached answer of a failed run was sent as 200: a monitor polling
    within 30 seconds of it read Kazma as healthy."""
    _counted_checks(monkeypatch, status="failed")
    assert client.get("/health/deep").status_code == 503
    again = client.get("/health/deep")
    assert again.json()["cached"] is True
    assert again.status_code == 503
