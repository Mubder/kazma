"""The rate limits before sign-in key by address, and no flood reaches a
person's window (2026-12).

* ``POST /api/invitations/lookup`` and ``/accept`` are open to anyone and
  were limited per *principal*: the hash of whatever ``kazma-session``
  cookie the caller sent, so a new cookie value bought a new window each
  time. They are per address now, like every open route (the gate below
  reads the built app).
* The limiter keyed an address whole, so one IPv6 /64 (2**64 addresses)
  had no limit; it groups by /64 now, with the login throttle's own rule.
* One map of 10,000 windows held every caller, person and space: 10,000
  anonymous requests evicted a full ``("chat_stream", "person:<id>")``
  window and the person was admitted again inside its minute -- a member
  could lift their own fairness limit on paid calls that way. People and
  spaces are in a map of their own now.
* ``invitations.accept`` made one settings write for any token, real or not.

Through the real app (``create_app``) and the real ``rate_limit``
dependency; the old code is the negative control of each test.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from tests._secured_app import secured_app


@pytest.fixture
def limiter(monkeypatch):
    from kazma_ui import rate_limit

    monkeypatch.setattr(rate_limit, "_enabled", lambda: True)
    rate_limit.clear()
    yield rate_limit
    rate_limit.clear()


@pytest.fixture
def app(monkeypatch, limiter):
    return secured_app(monkeypatch)


def _from(app: Any, address: str) -> TestClient:
    return TestClient(app, base_url="http://kazma.example", client=(address, 40000))


def test_a_new_cookie_each_time_buys_no_new_lookup_window(app) -> None:
    client = _from(app, "203.0.113.40")
    codes = []
    for n in range(11):
        client.cookies.clear()
        client.cookies.set("kazma-session", f"made-up-{n}")
        codes.append(client.post("/api/invitations/lookup", json={"token": "nothing"}).status_code)
    assert 429 not in codes[:10], codes
    assert codes[10] == 429, f"eleven cookies, eleven windows: {codes}"


def test_the_accept_route_is_per_address_too(app) -> None:
    client = _from(app, "203.0.113.41")
    codes = []
    for n in range(11):
        client.cookies.clear()
        client.cookies.set("kazma-session", f"made-up-{n}")
        codes.append(client.post("/api/invitations/accept",
                                 json={"token": "nothing", "name": "x", "password": "y" * 12}).status_code)
    assert codes[10] == 429, codes


def test_one_ipv6_64_is_one_address_for_the_oidc_start(app) -> None:
    codes = [_from(app, f"2001:db8:7:7::{n:x}").get("/api/auth/oidc/start", follow_redirects=False).status_code
             for n in range(1, 12)]
    assert 429 not in codes[:10], codes
    assert codes[10] == 429, f"every address of one /64 had a window of its own: {codes}"
    other = _from(app, "2001:db8:7:8::1").get("/api/auth/oidc/start", follow_redirects=False)
    assert other.status_code != 429, "another /64 is counted on its own"


def test_the_address_key_groups_ipv6_by_64() -> None:
    from kazma_ui.rate_limit import address_key

    assert address_key("2001:db8:1:2::1") == address_key("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert address_key("::ffff:203.0.113.7") == "203.0.113.7"
    assert address_key("not an address") == "not an address"


# -- a person's window is out of reach of a flood --------------------------------


def _flood_app(limiter: Any) -> FastAPI:
    app = FastAPI()

    @app.middleware("http")
    async def bind(request: Request, call_next: Any) -> Any:
        request.scope["kazma_asker"] = request.headers.get("x-person", "")
        request.scope["kazma_space"] = request.headers.get("x-space", "")
        return await call_next(request)

    @app.get("/paid", dependencies=[Depends(limiter.rate_limit("chat_stream", 2))])
    def paid() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/open", dependencies=[Depends(limiter.rate_limit("anything", 1000))])
    def open_route() -> dict[str, bool]:
        return {"ok": True}

    return app


def test_a_full_persons_window_survives_a_flood_of_anonymous_keys(limiter, monkeypatch) -> None:
    from kazma_core.spaces import scope

    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(limiter, "_per_minute", lambda bucket, default: default)
    monkeypatch.setattr(limiter, "_MAX_TRACKED_KEYS", 300)
    client = TestClient(_flood_app(limiter))
    person = {"x-person": "victim", "x-space": "space-v"}
    assert [client.get("/paid", headers=person).status_code for _ in range(3)] == [200, 200, 429]
    for n in range(301):  # one more than the map holds, each a caller of its own
        client.cookies.clear()
        client.cookies.set("kazma-session", f"flood-{n}")
        assert client.get("/open").status_code == 200
    assert client.get("/paid", headers=person).status_code == 429, \
        "the person's full window was evicted by anonymous callers"


def test_people_windows_drop_only_idle_ones(limiter, monkeypatch) -> None:
    monkeypatch.setattr(limiter, "_MAX_TRACKED_KEYS", 2)
    for name in ("a", "b", "c"):
        assert limiter._allow(("bucket", f"person:{name}"), 5)[0]
    assert len(limiter._people_windows) == 3, "a live person's window is never dropped"
    now = limiter.time.monotonic()
    limiter._people_windows[("bucket", "person:a")][0] = now - 120  # nothing in the last minute
    assert limiter._allow(("bucket", "person:d"), 5)[0]
    assert ("bucket", "person:a") not in limiter._people_windows
    assert len(limiter._people_windows) == 3


# -- an invitation that is not one writes nothing ----------------------------------


def test_a_bogus_invitation_token_makes_no_settings_write(monkeypatch) -> None:
    from kazma_core.config_store import get_config_store
    from kazma_core.spaces import invitations
    from kazma_core.spaces.people import PeopleRefused

    store = get_config_store()
    writes: list[str] = []

    class Counting:
        def get(self, key: str, default: Any = None) -> Any:
            return store.get(key, default)

        def atomic_update(self, key: str, change: Any, **kwargs: Any) -> Any:
            writes.append(key)
            return store.atomic_update(key, change, **kwargs)

    monkeypatch.setattr(invitations, "_store", lambda: Counting())
    with pytest.raises(PeopleRefused) as refused:
        invitations.accept("no-such-token", "someone", "a-long-enough-password")
    assert refused.value.code == "invitation_closed"
    assert writes == [], f"a bogus token wrote settings: {writes}"
