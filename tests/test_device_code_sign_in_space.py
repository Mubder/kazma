"""A Microsoft sign-in by code finishes in the space it started in (2026-12).

The browser sign-ins (Google, Microsoft, GitHub, X) record the space and the
person they start in (``oauth_attempts.begin``) and their callback binds
them back (``oauth_sign_in.attempt_scope``): the account lands in the space
that connected it, only while its person may still act there, recorded as
theirs (``connected_accounts.connecting``). The sign-in by code -- for an
Azure app Microsoft refuses a redirect for, mail, an extra account or the
calendar -- kept none of that: its poll stored the account in whatever
space the poll's own request was in. A person in two spaces who started it
in one and switched to the other filed their mailbox in the second. Its
flows were kept in memory with no bound: one never polled again stayed for
good.

Now the start records its space and person (``oauth_ms.device_attempt``),
the poll route enters the sign-in's own scope (``email_api.ms_device_poll``)
-- refused, in the reader's language, for another person or a space its
person left -- and at most ``oauth_ms.MAX_PENDING`` flows are kept, an
expired one dropped at the next start.

The class gate: every route that finishes a sign-in (a call of
:data:`FINISHERS`) binds the attempt's scope (``attempt_scope``), itself or
through a function of its own module. The control is the poll of before.
"""

from __future__ import annotations

import ast
import asyncio
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from kazma_core.spaces import identity, scope
from kazma_core.spaces.scope import bind_scope, current_scope

ROOT = Path(__file__).resolve().parents[1]

#: The functions that keep a sign-in's tokens once the provider answers.
FINISHERS = frozenset({
    "finish_gmail_oauth", "finish_google_calendar_oauth", "finish_ms_browser_oauth",
    "poll_device_code_flow", "_finish_x_sign_in", "exchange_code_for_token",
})
#: What binds the attempt's own space and person.
SCOPE_BINDERS = frozenset({"attempt_scope"})

SPACE_A, SPACE_B, PERSON, OTHER = "sp-device-a", "sp-device-b", "p0123456789ab", "pba9876543210"


class _Answer:
    def __init__(self, status: int, payload: dict[str, Any]) -> None:
        self.status_code = status
        self._payload = payload
        self.content = b"{}"
        self.text = "{}"

    def json(self) -> dict[str, Any]:
        return dict(self._payload)


@pytest.fixture
def microsoft(monkeypatch):
    """Microsoft's two endpoints faked, the stores recorded."""
    from kazma_skills.native.email_manager import oauth_ms

    counter = {"n": 0}
    kept: list[dict[str, Any]] = []

    class _Client:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, data=None):
            if url.endswith("/devicecode"):
                counter["n"] += 1
                return _Answer(200, {"device_code": f"dc-{counter['n']}", "user_code": "ABCD",
                                     "verification_uri": "https://microsoft.com/devicelogin",
                                     "expires_in": 900, "interval": 5})
            return _Answer(200, {"access_token": "at", "refresh_token": "rt", "scope": "Mail.Read"})

    def _record(*args, **kwargs) -> str:
        from kazma_core.spaces.connected_accounts import is_connecting

        bound = current_scope()
        kept.append({"space": bound.space_id if bound else None,
                     "asker": bound.asker if bound else None, "connecting": is_connecting()})
        return "someone@example.com"

    monkeypatch.setattr(oauth_ms.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(oauth_ms, "_client_id", lambda: "client-id")
    monkeypatch.setattr(oauth_ms, "store_microsoft_tokens", _record)
    monkeypatch.setattr(oauth_ms, "store_microsoft_calendar_tokens", _record)
    monkeypatch.setattr(oauth_ms, "_pending", {})
    return {"kept": kept, "module": oauth_ms}


@pytest.fixture
def enforced(monkeypatch):
    monkeypatch.setattr(scope, "_enforced", True)
    members = {(PERSON, SPACE_A), (PERSON, SPACE_B), (OTHER, SPACE_A)}
    monkeypatch.setattr(identity, "may_act_here", lambda account, space: (account, space) in members)
    return members


def _start(space: str, asker: str, **kw: Any) -> str:
    from kazma_skills.native.email_manager.oauth_ms import start_device_code_flow

    async def _go() -> str:
        with bind_scope(space, asker):
            return (await start_device_code_flow(**kw))["device_code"]

    return asyncio.run(_go())


def _poll(code: str, space: str, asker: str, lang: str = "en") -> tuple[int, dict[str, Any]]:
    import json

    from kazma_ui.email_api import DevicePollBody, ms_device_poll
    from kazma_ui.i18n import set_request_language

    async def _go():
        token = set_request_language(lang)
        try:
            with bind_scope(space, asker):
                return await ms_device_poll(DevicePollBody(device_code=code))
        finally:
            from kazma_ui.i18n import _REQUEST_LANG

            _REQUEST_LANG.reset(token)

    answer = asyncio.run(_go())
    return answer.status_code, json.loads(answer.body)


def test_the_sign_in_lands_in_the_space_it_started_in(microsoft, enforced) -> None:
    code = _start(SPACE_A, PERSON)
    status, body = _poll(code, SPACE_B, PERSON)  # the person switched spaces
    assert status == 200 and body["status"] == "authorized", body
    assert microsoft["kept"] == [{"space": SPACE_A, "asker": PERSON, "connecting": True}]


def test_control_the_poll_of_before_kept_it_in_the_polls_space(microsoft, enforced) -> None:
    from kazma_skills.native.email_manager.oauth_ms import poll_device_code_flow

    code = _start(SPACE_A, PERSON)

    async def _old_route():
        with bind_scope(SPACE_B, PERSON):
            return await poll_device_code_flow(code)

    assert asyncio.run(_old_route())["status"] == "authorized"
    assert microsoft["kept"] == [{"space": SPACE_B, "asker": PERSON, "connecting": False}]


def test_the_calendars_sign_in_by_code_records_its_space(microsoft, enforced) -> None:
    from kazma_skills.native.email_manager.oauth_ms import device_attempt
    from kazma_ui.calendar_api import outlook_calendar_device_start

    async def _go():
        with bind_scope(SPACE_A, PERSON):
            return await outlook_calendar_device_start()

    import json

    code = json.loads(asyncio.run(_go()).body)["device_code"]
    assert device_attempt(code) == {"space": SPACE_A, "asker": PERSON, "purpose": "calendar", "account": ""}
    status, _body = _poll(code, SPACE_B, PERSON)
    assert status == 200 and microsoft["kept"][0]["space"] == SPACE_A


@pytest.mark.parametrize(("lang", "word"), [("en", "another browser"), ("ar", "متصفح آخر")])
def test_another_person_cannot_finish_it(microsoft, enforced, lang, word) -> None:
    code = _start(SPACE_A, PERSON)
    status, body = _poll(code, SPACE_A, OTHER, lang)
    assert status == 403 and body["code"] == "other_browser" and body["status"] == "failed"
    assert word in body["error"]
    assert microsoft["kept"] == []
    assert microsoft["module"].device_attempt(code) is not None  # still the starter's to finish


@pytest.mark.parametrize(("lang", "word"), [("en", "no space you are in"), ("ar", "لا ينتمي إلى مساحة")])
def test_a_space_its_person_left_keeps_nothing(microsoft, enforced, lang, word) -> None:
    code = _start(SPACE_A, PERSON)
    enforced.discard((PERSON, SPACE_A))
    status, body = _poll(code, SPACE_B, PERSON, lang)
    assert status == 403 and body["code"] == "no_space" and word in body["error"]
    assert microsoft["kept"] == []
    assert microsoft["module"].device_attempt(code) is None  # dropped: started again


def test_a_sign_in_started_in_no_space_keeps_nothing_once_enforced(microsoft, enforced) -> None:
    from kazma_skills.native.email_manager.oauth_ms import start_device_code_flow

    code = asyncio.run(start_device_code_flow())["device_code"]
    status, body = _poll(code, SPACE_A, PERSON)
    assert status == 403 and body["code"] in ("other_browser", "no_space")
    assert microsoft["kept"] == []


def test_not_enforced_it_finishes_as_before(microsoft, monkeypatch) -> None:
    from kazma_skills.native.email_manager.oauth_ms import poll_device_code_flow, start_device_code_flow

    monkeypatch.setattr(scope, "_enforced", False)
    code = asyncio.run(start_device_code_flow())["device_code"]
    from kazma_ui.email_api import DevicePollBody, ms_device_poll

    answer = asyncio.run(ms_device_poll(DevicePollBody(device_code=code)))
    assert answer.status_code == 200
    assert microsoft["kept"] == [{"space": None, "asker": None, "connecting": False}]
    assert asyncio.run(poll_device_code_flow("dc-unknown"))["status"] == "expired"


def test_the_flows_kept_are_bounded(microsoft) -> None:
    oauth_ms = microsoft["module"]
    for _ in range(oauth_ms.MAX_PENDING + 10):
        _start(SPACE_A, PERSON)
    assert len(oauth_ms._pending) == oauth_ms.MAX_PENDING
    assert "dc-1" not in oauth_ms._pending  # the oldest went first


def test_an_expired_flow_is_dropped_at_the_next_start(microsoft) -> None:
    oauth_ms = microsoft["module"]
    first = _start(SPACE_A, PERSON)
    oauth_ms._pending[first]["expires_at"] = time.time() - 1
    _start(SPACE_A, PERSON)
    assert first not in oauth_ms._pending


def test_control_the_store_of_before_grew_without_bound(microsoft, monkeypatch) -> None:
    oauth_ms = microsoft["module"]
    monkeypatch.setattr(oauth_ms, "_keep_pending", lambda code, meta: oauth_ms._pending.__setitem__(code, meta))
    for _ in range(oauth_ms.MAX_PENDING + 10):
        _start(SPACE_A, PERSON)
    assert len(oauth_ms._pending) == oauth_ms.MAX_PENDING + 10


# ── the class gate ─────────────────────────────────────────────────────────


def _functions(tree: ast.Module) -> dict[str, ast.AST]:
    out: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[node.name] = node
    return out


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | \
        {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def unbound_finishes(sources: dict[str, str]) -> list[str]:
    """Every top-level function of *sources* that calls a finisher and binds
    no attempt scope, itself or through a function of its module that does.
    A finisher calling another is the finish itself, not a route."""
    found: list[str] = []
    for rel, text in sources.items():
        if not any(name in text for name in FINISHERS):
            continue
        funcs = _functions(ast.parse(text))
        refs = {name: _names(node) for name, node in funcs.items()}
        binds = {name for name, names in refs.items() if names & SCOPE_BINDERS}
        while True:
            more = {name for name, names in refs.items() if name not in binds and names & binds}
            if not more:
                break
            binds |= more
        for name, names in refs.items():
            if name in FINISHERS or not (names & FINISHERS) or name in binds:
                continue
            found.append(f"{rel}: {name} finishes a sign-in outside its attempt's space")
    return found


def _route_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-ui/*.py", "kazma-gateway/*.py"], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed
            if "/tests/" not in rel and (ROOT / rel).exists()}


def test_every_route_that_finishes_a_sign_in_binds_its_space() -> None:
    sources = _route_sources()
    assert unbound_finishes(sources) == []
    called = {name for text in sources.values() for name in FINISHERS if f"{name}(" in text}
    assert called == FINISHERS, f"a declared finisher is no longer called: {sorted(FINISHERS - called)}"


_OLD_POLL = '''
async def ms_device_poll(body):
    from kazma_skills.native.email_manager.oauth_ms import poll_device_code_flow

    result = await poll_device_code_flow(body.device_code)
    return JSONResponse(result)
'''


def test_control_the_gate_finds_the_poll_of_before() -> None:
    assert unbound_finishes({"planted.py": _OLD_POLL}) == [
        "planted.py: ms_device_poll finishes a sign-in outside its attempt's space"]
