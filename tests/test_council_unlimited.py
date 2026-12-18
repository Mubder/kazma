"""Unlimited lifts only a council's two caps. All calls here use scripted seats."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.council import engine, steps, store, view
from kazma_ui import auth
from kazma_ui.council_api import create_council_router

from tests._council_world import make_world, paused_after_opening, seats_of, wait_for


def test_an_old_row_migrates_as_limited(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setattr(store, "_db_path", lambda: str(path))
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.executescript(store._SCHEMA)
        assert "cap_unlimited" not in {r[1] for r in conn.execute("PRAGMA table_info(councils)")}
        conn.execute("INSERT INTO councils (id, asker, cap_usd) VALUES ('old', 'owner', 1)")
    state = store.load_state("default", "owner", "old")
    assert state["council"]["cap_unlimited"] == 0
    assert view.page_state(state)["council"]["cap_unlimited"] is False
    assert view.list_row(store.list_councils("default", "owner")[0])["cap_unlimited"] is False
    assert store.begin_turn("old", "", kind="opening", round_no=1, seat="A", provider="p", model="m",
                            reserve_usd=2, reserve_tokens=1) is None


@pytest.mark.parametrize("rounds", [3, 0])
def test_unlimited_closes_at_the_round_bound(monkeypatch, rounds):
    world = make_world(monkeypatch, 2)
    for seat in seats_of(world):
        model = seat["model"]
        world.prices[model] = (50_000, 50_000)
        for n in range(2, steps.ROUND_CEILING + 1):
            world.scripts[model, "full", n] = f"New argument in round {n}."

    async def run():
        args = {"subject": "Discuss", "seats": seats_of(world), "max_rounds": rounds}
        with pytest.raises(engine.CouncilRefused, match="cap_too_low"):
            await engine.start(**args, cap_usd=20)
        assert not world.calls
        cid = await engine.start(**args, cap_usd="unlimited", allow_unlimited=True)
        return await wait_for(cid, ("done", "paused"))

    state = asyncio.run(run())
    c = state["council"]
    assert c["status"] == "done" and c["round"] == (rounds or steps.ROUND_CEILING)
    assert sum(m["kind"] == "close" for m in state["messages"]) == 2
    assert c["spent_usd"] > 20 and c["spent_tokens"] == 150 * len(world.calls)


def test_daily_limit_still_pauses_unlimited_and_continue_keeps_it(monkeypatch):
    from kazma_core.agent import turn_token_budget

    check = engine._install_over
    world = make_world(monkeypatch, 2)
    monkeypatch.setattr(engine, "_install_over", check)
    over = False
    monkeypatch.setattr(turn_token_budget, "daily_limit_check", lambda: {"over": over})

    async def hit_limit(*_args):
        nonlocal over
        over = True

    async def run():
        nonlocal over
        world.before_answer = hit_limit
        cid = await engine.start(subject="Discuss", seats=seats_of(world), cap_usd="unlimited", allow_unlimited=True)
        state = await wait_for(cid, ("paused", "done"))
        assert state["council"]["pause_reason"] == "daily_limit" and world.calls
        with pytest.raises(engine.CouncilRefused, match="daily_limit"):
            await engine.continue_council(cid)
        over = False
        world.before_answer = None
        await engine.continue_council(cid)
        return await wait_for(cid, ("done", "paused"))

    c = asyncio.run(run())["council"]
    assert c["status"] == "done" and c["cap_unlimited"] and c["round"] < steps.ROUND_CEILING


def test_stop_and_resume_keep_unlimited(monkeypatch):
    world = make_world(monkeypatch, 2)

    async def run():
        cid = await paused_after_opening(world, cap_usd="unlimited", allow_unlimited=True)
        stopped = await engine.read(cid)
        assert stopped["council"]["pause_reason"] == "person"
        await engine.continue_council(cid)
        return await wait_for(cid, ("done", "paused"))

    c = asyncio.run(run())["council"]
    assert c["status"] == "done" and c["cap_unlimited"]


@pytest.fixture
def api(monkeypatch):
    world = make_world(monkeypatch, 2)
    monkeypatch.setattr(auth, "get_kazma_secret", lambda: "test-only")
    monkeypatch.setattr(auth, "is_authenticated", lambda *_: True)
    monkeypatch.setattr(auth, "get_request_principal", lambda req: {"role": req.headers.get("x-test-role", "member")})
    app = FastAPI()
    app.include_router(create_council_router(MagicMock()))
    with TestClient(app) as client:
        yield client, world


_ADMIN = {"x-test-role": "admin"}


def test_only_admin_can_start_unlimited(api):
    client, world = api
    body = {"subject": "Discuss", "seats": seats_of(world), "cap_usd": "unlimited", "allow_unlimited": True}
    before = store.list_councils("default", "owner")
    refused = client.post("/api/council", json=body)
    assert refused.status_code == 403 and refused.json()["code"] == "unlimited_admin"
    assert not world.calls and store.list_councils("default", "owner") == before
    started = client.post("/api/council", json=body, headers=_ADMIN)
    assert started.status_code == 200, started.text
    cid = started.json()["id"]
    client.portal.call(wait_for, cid, ("done",))
    c = client.get(f"/api/council/{cid}").json()["council"]
    assert c["cap_unlimited"] is True and c["cap_usd"] is c["cap_tokens"] is None
    assert c["spent_usd"] > 0 and c["spent_tokens"] > 0
    assert next(row for row in client.portal.call(engine.listing) if row["id"] == cid)["cap_unlimited"]


@pytest.mark.parametrize("reason", ["cap", "overrun"])
def test_only_admin_can_raise_to_unlimited(api, reason, monkeypatch):
    client, world = api
    cid = client.portal.call(paused_after_opening, world)
    with store._connection() as conn:
        conn.execute("UPDATE councils SET pause_reason = ?, spent_usd = 21, spent_tokens = 5000001 WHERE id = ?",
                     (reason, cid))
    url = f"/api/council/{cid}/continue"
    body = {"cap_usd": "unlimited"}
    before = store.load_state("default", "owner", cid)
    with monkeypatch.context() as patch:
        patch.setattr(store, "settle_orphans", lambda *_: pytest.fail("member reached a write"))
        refused = client.post(url, json=body)
    assert refused.status_code == 403 and refused.json()["code"] == "unlimited_admin"
    assert store.load_state("default", "owner", cid) == before
    assert client.post(url, json={"cap_usd": 20}, headers=_ADMIN).json()["code"] == "cap_too_low"
    assert client.post(url, json=body, headers=_ADMIN).status_code == 200
    c = client.portal.call(wait_for, cid, ("done", "paused"))["council"]
    assert c["status"] == "done" and c["cap_unlimited"] and c["spent_usd"] > 21


@pytest.mark.parametrize("bad", [-1, 0, 20.01, "abc", float("inf"), float("nan")])
def test_admin_still_cannot_start_with_a_bad_cap(api, bad):
    client, world = api
    body = {"subject": "Discuss", "seats": seats_of(world), "cap_usd": bad}
    response = client.post("/api/council", content=json.dumps(body), headers=_ADMIN)
    assert response.status_code == 400 and response.json()["code"] == "bad_cap"
    assert not world.calls
