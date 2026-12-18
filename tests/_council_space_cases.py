"""The matrix cases of the Council page (``tests/_space_matrix.py``).

Every case runs with Spaces enforced, as person A in ``matrix-a`` against
person B's ``matrix-b``, through the product's own Council router behind the
real tenant middleware, on a private data folder (its own ``council.db``).
Councils are planted through the council store, each holding the space's
marker in its subject, a message and a point. Models are scripted stand-ins
(``tests/_council_world.py``): no provider is called.

Another space's council answers exactly as an unknown one at every route:
read, stream, say, stop, continue, close, rest a seat and delete.
"""

from __future__ import annotations

import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kazma_core.spaces import scope
from kazma_ui import auth, space_binding

from tests._chat_space_cases import _boundary
from tests._space_matrix import Matrix, case

ITEM = "S1-03"
_UNKNOWN = "c000000000000"


@dataclass
class Planted:
    id: str
    mark: str


class World:
    """The Council router in one app, with two signed-in people."""

    def __init__(self, matrix: Matrix, client: TestClient, models: Any) -> None:
        self.matrix = matrix
        self.client = client
        self.models = models

    def space_of(self, who: str) -> str:
        return {"a": Matrix.SPACE_A, "b": Matrix.SPACE_B}[who]

    def account_of(self, who: str) -> str:
        return {"a": self.matrix.account_a, "b": self.matrix.account_b}[who]

    def call(self, who: str, method: str, path: str, **kwargs: Any) -> Any:
        headers = {"x-matrix-person": who, space_binding.SPACE_HEADER: self.space_of(who)}
        return self.client.request(method, path, headers=headers, **kwargs)

    def council(self, who: str, mark: str, *, status: str = "paused") -> Planted:
        """A council of *who*'s, its subject, a message and a point holding
        *mark*, paused (or ended) so no driver runs."""
        from kazma_core.council import store

        cid = "c" + str(time.monotonic_ns())[-12:]
        space, account = self.space_of(who), self.account_of(who)
        store.create_council(tenant=space, asker=account, council_id=cid, title=f"subject {mark}",
                             subject=f"subject {mark}", language="en",
                             seats=[{"letter": x, "provider": "prov0", "model": f"model-{i}"}
                                    for i, x in enumerate("AB")],
                             max_rounds=0, cap_usd=2.0, cap_tokens=1_000_000, close_reserve_usd=0.0,
                             close_reserve_tokens=0, sealed_view="", settings={}, driver="planted")
        info = store.begin_turn(cid, "planted", kind="opening", round_no=1, seat="A", provider="prov0",
                                model="model-0", reserve_usd=0.0, reserve_tokens=0)
        store.finish_turn(cid, info["id"], state="done", text=f"answer {mark}", gist=f"gist {mark}", cost_usd=0.0,
                          items=[{"new": True, "name": f"point {mark}"[:28], "statement": f"claim {mark}",
                                  "stance": "agree", "why": "w"}])
        store.release_driver(cid, "planted", pause_reason="person")
        if status != "paused":
            store.finish_council(cid, status, "planted")
        return Planted(cid, mark)

    def councils(self, word: str, **kwargs: Any) -> tuple[Planted, Planted]:
        marks = self.matrix.plant(word)
        return self.council("a", marks.a, **kwargs), self.council("b", marks.b, **kwargs)

    def held(self, planted: Planted, who: str = "b") -> dict[str, Any]:
        """The council as the store holds it, for its own person ({} when gone)."""
        from kazma_core.council import store

        state = store.load_state(self.space_of(who), self.account_of(who), planted.id)
        if state is None:
            return {}
        c = state["council"]
        return {"status": c["status"], "pause_reason": c["pause_reason"], "rev": c["rev"],
                "messages": len(state["messages"]), "seats": [s["status"] for s in state["seats"]]}

    def settle(self) -> None:
        """Every driver this world started has ended."""
        from kazma_core.council import engine

        async def wait() -> None:
            import asyncio

            for _ in range(500):
                if not any(engine.running(cid) for cid in list(engine._DRIVERS)):
                    return
                await asyncio.sleep(0.02)

        self.client.portal.call(wait)


@contextmanager
def world(matrix: Matrix) -> Iterator[World]:
    """Spaces enforced; the product's Council router behind the real tenant
    middleware, on a private data folder; scripted stand-in models."""
    from kazma_ui.council_api import create_council_router

    from tests._council_world import make_world

    people = {"a": matrix.principal_a, "b": matrix.principal_b}
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        patch.setattr(scope, "_enforced", True)
        patch.setenv("KAZMA_DATA_DIR", tmp)
        patch.setattr(auth, "get_request_principal",
                      lambda request: people.get(request.headers.get("x-matrix-person", "")))
        models = make_world(patch, 2, providers=1)
        # The picker's list is the registry's (``models.options``): its own
        # tests hold it; here it lists the stand-in models.
        from kazma_core.council import choice

        patch.setattr(choice, "options", lambda account: {
            "options": [{"ref": f"prov0:{m}", "provider": "prov0", "provider_label": "Provider 0", "model": m,
                         "local": False, "price": {"input": 1.0, "output": 2.0}} for m in ("model-0", "model-1")],
            "no_key": [], "suggested": [], "unavailable": False})
        app = FastAPI()
        app.middleware("http")(auth.create_tenant_middleware())
        app.include_router(create_council_router(templates=None))  # type: ignore[arg-type]
        with TestClient(app) as client:
            made = World(matrix, client, models)
            try:
                yield made
            finally:
                made.settle()


def council_case(target: str) -> Callable[[Callable[[World], None]], Callable[[Matrix], None]]:
    def register(run: Callable[[World], None]) -> Callable[[Matrix], None]:
        def with_world(matrix: Matrix) -> None:
            with world(matrix) as made:
                run(made)

        with_world.__name__ = run.__name__
        return case(target, ITEM)(with_world)

    return register


def _never_shown(response: Any, theirs: Planted) -> None:
    assert theirs.mark not in response.text and theirs.id not in response.text, response.text


def _same_as_unknown(w: World, method: str, path: str, theirs: Planted, **kwargs: Any) -> Any:
    """A request for B's council answers exactly what one for no such id
    does, and leaves B's council as it was."""
    before = w.held(theirs)
    refused = w.call("a", method, path.format(theirs.id), **kwargs)
    nobodys = w.call("a", method, path.format(_UNKNOWN), **kwargs)
    assert refused.status_code == nobodys.status_code == 404, (refused.text, nobodys.text)
    assert refused.text.replace(theirs.id, _UNKNOWN) == nobodys.text
    assert theirs.mark not in refused.text
    assert w.held(theirs) == before
    return nobodys


# ── the page and the list ───────────────────────────────────────────────

case("GET /council", ITEM)(_boundary("GET", "/council"))


@council_case("GET /api/council")
def council_list(w: World) -> None:
    mine, theirs = w.councils("list")
    listed = w.call("a", "GET", "/api/council")
    assert listed.status_code == 200 and mine.id in listed.text and mine.mark in listed.text, listed.text
    _never_shown(listed, theirs)


@council_case("POST /api/council/estimate")
def council_estimate(w: World) -> None:
    _mine, theirs = w.councils("estimate")
    got = w.call("a", "POST", "/api/council/estimate",
                 json={"seats": ["prov0:model-0", "prov0:model-1"], "options": ["prov0:model-0"]})
    assert got.status_code == 200 and got.json()["ok"], got.text
    _never_shown(got, theirs)


@council_case("POST /api/council")
def council_start(w: World) -> None:
    from kazma_core.council import store

    mark = w.matrix.plant("start").a
    made = w.call("a", "POST", "/api/council",
                  json={"subject": f"subject {mark}", "max_rounds": 3,
                        "seats": [{"provider": "prov0", "model": "model-0"}, {"provider": "prov0", "model": "model-1"}]})
    assert made.status_code == 200, made.text
    cid = made.json()["id"]
    w.settle()
    assert store.load_state(Matrix.SPACE_A, w.account_of("a"), cid) is not None
    assert store.load_state(Matrix.SPACE_B, w.account_of("b"), cid) is None
    assert mark not in w.call("b", "GET", "/api/council").text


# ── one council ─────────────────────────────────────────────────────────


@council_case("GET /api/council/{council_id}")
def council_read(w: World) -> None:
    mine, theirs = w.councils("read")
    _same_as_unknown(w, "GET", "/api/council/{}", theirs)
    own = w.call("a", "GET", f"/api/council/{mine.id}")
    assert own.status_code == 200 and mine.mark in own.text, own.text


@council_case("GET /api/council/{council_id}/stream")
def council_stream(w: World) -> None:
    mine, theirs = w.councils("stream", status="done")
    _same_as_unknown(w, "GET", "/api/council/{}/stream", theirs)
    own = w.call("a", "GET", f"/api/council/{mine.id}/stream")
    assert own.status_code == 200 and mine.mark in own.text and "event: ended" in own.text, own.text


@council_case("POST /api/council/{council_id}/say")
def council_say(w: World) -> None:
    mine, theirs = w.councils("say")
    _same_as_unknown(w, "POST", "/api/council/{}/say", theirs, json={"text": "hello", "to": "all"})
    own = w.call("a", "POST", f"/api/council/{mine.id}/say", json={"text": "hello", "to": "all"})
    assert own.status_code == 200, own.text


@council_case("POST /api/council/{council_id}/stop")
def council_stop(w: World) -> None:
    mine, theirs = w.councils("stop")
    _same_as_unknown(w, "POST", "/api/council/{}/stop", theirs)
    assert w.call("a", "POST", f"/api/council/{mine.id}/stop").status_code == 200


@council_case("POST /api/council/{council_id}/continue")
def council_continue(w: World) -> None:
    mine, theirs = w.councils("continue")
    _same_as_unknown(w, "POST", "/api/council/{}/continue", theirs, json={})
    own = w.call("a", "POST", f"/api/council/{mine.id}/continue", json={})
    assert own.status_code == 200, own.text
    w.settle()


@council_case("POST /api/council/{council_id}/close")
def council_close(w: World) -> None:
    mine, theirs = w.councils("close")
    _same_as_unknown(w, "POST", "/api/council/{}/close", theirs, json={"final_views": False})
    own = w.call("a", "POST", f"/api/council/{mine.id}/close", json={"final_views": False})
    assert own.status_code == 200 and w.held(mine, "a")["status"] == "cancelled", own.text


@council_case("PATCH /api/council/{council_id}/seats/{letter}")
def council_rest(w: World) -> None:
    mine, theirs = w.councils("rest")
    _same_as_unknown(w, "PATCH", "/api/council/{}/seats/A", theirs, json={"resting": True})
    own = w.call("a", "PATCH", f"/api/council/{mine.id}/seats/A", json={"resting": True})
    assert own.status_code == 200 and w.held(mine, "a")["seats"][0] == "resting", own.text


@council_case("DELETE /api/council/{council_id}")
def council_delete(w: World) -> None:
    mine, theirs = w.councils("delete")
    _same_as_unknown(w, "DELETE", "/api/council/{}", theirs)
    assert w.held(theirs)
    assert w.call("a", "DELETE", f"/api/council/{mine.id}").status_code == 200
    assert w.held(mine, "a") == {}
