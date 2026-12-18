"""The council page's live stream never misses a change.

* It subscribes to the council's bell before it reads, so a change made
  between its first read and its subscribing is still sent: a council that
  ends as the stream opens is sent as ended (control: one that ends after
  the stream opened is sent as ended).
* On every heartbeat it reads again, so a change whose bell never rang
  (another process wrote it) is sent within one heartbeat.
"""

from __future__ import annotations

import asyncio

from kazma_core.council import engine, store

from tests._council_world import state_of


def _run(coro):
    return asyncio.run(coro)


class _Request:
    async def is_disconnected(self) -> bool:
        return False


def _stream_route():
    from unittest.mock import MagicMock

    from kazma_ui.council_api import create_council_router

    router = create_council_router(MagicMock())
    return next(r for r in router.routes if getattr(r, "path", "") == "/api/council/{council_id}/stream")


def _event(frame: str) -> str:
    return next((line for line in frame.splitlines() if line.startswith("event:")), "")


async def _frames(response, seconds: float) -> list[str]:
    it = response.body_iterator
    out: list[str] = []
    end = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < end:
        try:
            frame = await asyncio.wait_for(it.__anext__(), timeout=0.5)
        except (asyncio.TimeoutError, StopAsyncIteration):
            if out and _event(out[-1]) == "event: ended":
                break
            continue
        out.append(frame if isinstance(frame, str) else frame.decode())
        if _event(out[-1]) == "event: ended":
            break
    await it.aclose()
    return out


def _council(cid: str, token: str) -> None:
    store.create_council(tenant="default", asker="owner", council_id=cid, title="t", subject="s",
                         language="en", seats=[{"letter": x, "provider": "p", "model": "m"} for x in "AB"],
                         max_rounds=0, cap_usd=1.0, cap_tokens=1_000_000, close_reserve_usd=0.0,
                         close_reserve_tokens=0, sealed_view="", settings={}, driver=token)


def _stream_case(monkeypatch, *, write_between: bool) -> tuple[list[str], str]:
    import kazma_ui.council_api as api

    monkeypatch.setattr(api, "_HEARTBEAT_S", 0.2)
    token = store.new_driver_token()
    cid = "cstream" + ("a" if write_between else "b")
    _council(cid, token)
    real_read = engine.read
    calls = {"n": 0}

    async def read(council_id, *, after=0):
        calls["n"] += 1
        state = await real_read(council_id, after=after)
        if calls["n"] == 1 and write_between:
            # The council ends between the stream's first read and what follows.
            await asyncio.to_thread(store.finish_council, council_id, "done", "closed", token=token)
        return state

    monkeypatch.setattr(engine, "read", read)

    async def go():
        response = await _stream_route().endpoint(council_id=cid, request=_Request(), after=0)
        if not write_between:
            async def later():
                await asyncio.sleep(0.3)
                await asyncio.to_thread(store.finish_council, cid, "done", "closed", token=token)
            asyncio.ensure_future(later())
        frames = await _frames(response, 2.0)
        status = (await state_of(cid))["council"]["status"]
        return frames, status

    try:
        return _run(go())
    finally:
        store.forget_token(token)


def test_a_council_that_ends_as_the_stream_opens_is_sent_as_ended(monkeypatch):
    frames, status = _stream_case(monkeypatch, write_between=True)
    kinds = [_event(f) for f in frames]
    assert status == "done"
    assert "event: ended" in kinds, kinds


def test_control_a_council_that_ends_after_the_stream_opened_is_sent_as_ended(monkeypatch):
    frames, status = _stream_case(monkeypatch, write_between=False)
    kinds = [_event(f) for f in frames]
    assert status == "done" and "event: ended" in kinds, kinds


def test_a_change_whose_bell_never_rang_is_sent_at_the_next_heartbeat(monkeypatch):
    import kazma_ui.council_api as api
    from kazma_core.council import live

    monkeypatch.setattr(api, "_HEARTBEAT_S", 0.2)
    token = store.new_driver_token()
    _council("cstreamquiet", token)

    async def go():
        response = await _stream_route().endpoint(council_id="cstreamquiet", request=_Request(), after=0)

        async def later():
            await asyncio.sleep(0.3)
            # Written as another process would: no bell rings here.
            monkeypatch.setattr(live, "changed", lambda council_id: None)
            await asyncio.to_thread(store.finish_council, "cstreamquiet", "done", "closed", token=token)
        asyncio.ensure_future(later())
        return await _frames(response, 2.5)

    try:
        frames = _run(go())
    finally:
        store.forget_token(token)
    kinds = [_event(f) for f in frames]
    assert "event: ended" in kinds, kinds
