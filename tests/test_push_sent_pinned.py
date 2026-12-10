"""A Web Push message goes out on the pinned path (2026-12).

A push service's address is the browser's choice: any signed-in person can
subscribe one (``/api/push/subscribe``). It was checked public when stored
and again before each send (``push._endpoint_refusal``), and then handed to
pywebpush, whose own ``requests.post`` resolved the name again and followed
redirects. A name that answered public for the check and private a moment
later, or a push service that answered 307 to an internal address, got a
blind POST from the server to the loopback or the LAN.

Now pywebpush only encrypts and signs: it posts through
``push._PinnedPushSession``, which sends on ``security.pinned_request`` --
the name resolved and checked once, the socket pinned to that address, no
redirect followed (a 3xx is the answer, and counts as not delivered).

The fake pywebpush below does what the real one does: it posts through the
``requests_session`` it is given, else through ``requests.post``. The
control is the send of before (no session): it reaches ``requests.post``.
One case runs the real pywebpush, where it is installed (the ``push`` extra).

The class gate: every call in the product of a library function that sends
HTTP itself (:data:`LIBRARY_SENDERS`, resolved through the module's imports)
passes a ``requests_session`` built on the pinned path. The control is the
send of before, scanned the same way.
"""

from __future__ import annotations

import ast
import asyncio
import subprocess
import types
from pathlib import Path
from typing import Any

import httpx
import pytest

from tests._module_stubs import stub_modules

ROOT = Path(__file__).resolve().parents[1]

#: Library functions that send an HTTP request themselves, and the keyword
#: that hands them a session to send through.
LIBRARY_SENDERS: dict[str, str] = {
    "pywebpush.webpush": "requests_session",
    "pywebpush.WebPusher": "requests_session",
}
#: The sessions on the pinned path.
PINNED_SESSIONS = frozenset({"_PinnedPushSession"})

ENDPOINT = "https://push.example/send/abc"


class _Unpinned(Exception):
    """The fake ``requests.post``: reaching it is the finding."""


def _fake_pywebpush(sent: list[dict[str, Any]]) -> types.ModuleType:
    class WebPushException(Exception):
        def __init__(self, message: str, response: Any = None) -> None:
            super().__init__(message)
            self.response = response

    def webpush(subscription_info, data=None, vapid_private_key=None, vapid_claims=None,
                content_encoding="aes128gcm", curl=False, timeout=None, ttl=0, verbose=False,
                headers=None, requests_session=None):
        poster = requests_session
        if poster is None:  # what pywebpush does with no session
            import requests

            poster = requests
        response = poster.post(subscription_info["endpoint"], timeout=timeout,
                               data=b"encrypted:" + str(data).encode("utf-8"),
                               headers={"ttl": str(ttl), "authorization": "vapid t=x, k=y",
                                        "content-encoding": content_encoding})
        sent.append({"endpoint": subscription_info["endpoint"], "status": response.status_code})
        if response.status_code > 202:
            raise WebPushException(f"Push failed: {response.status_code}", response=response)
        return response

    fake = types.ModuleType("pywebpush")
    fake.webpush = webpush
    fake.WebPushException = WebPushException
    return fake


@pytest.fixture
def recorded(monkeypatch):
    """One device, the notifications on, ``requests.post`` refusing (and
    noted), and the pinned request recorded."""
    import requests
    from kazma_core.security import pinned_request as pinned_mod
    from kazma_ui import push

    pinned: list[dict[str, Any]] = []
    unpinned: list[str] = []
    answers = {"status": 201}

    def _no_unpinned(url, *args, **kwargs):
        unpinned.append(str(url))
        raise _Unpinned("requests.post reached: the push left the pinned path")

    async def _pinned(method, url, *, headers=None, data=None, json_body=None, content=None,
                      timeout=20.0, max_bytes=0, require_https=True):
        pinned.append({"method": method, "url": url, "headers": dict(headers or {}),
                       "content": content, "max_bytes": max_bytes})
        return httpx.Response(answers["status"], text="", request=httpx.Request(method, url))

    monkeypatch.setattr(requests, "post", _no_unpinned)
    monkeypatch.setattr(pinned_mod, "pinned_request", _pinned)
    monkeypatch.setattr(push, "turn_complete_notifications_on", lambda: True)
    monkeypatch.setattr(push, "ensure_vapid_keys", lambda: ("pub", "priv"))
    monkeypatch.setattr(push, "_endpoint_refusal", lambda endpoint: None)
    monkeypatch.setattr(push, "list_subscriptions",
                        lambda: [{"endpoint": ENDPOINT, "keys": {"p256dh": "k", "auth": "a"},
                                  "_account": "p0123456789ab"}])
    monkeypatch.setattr(push, "_may_be_asked", lambda card, named: set(named))
    from kazma_core.spaces import scope

    monkeypatch.setattr(scope, "_enforced", False)
    return {"pinned": pinned, "unpinned": unpinned, "answers": answers}


@pytest.fixture
def push_world(recorded):
    """:func:`recorded`, with pywebpush faked as it behaves."""
    sent: list[dict[str, Any]] = []
    with stub_modules({"pywebpush": _fake_pywebpush(sent)}):
        yield {**recorded, "sent": sent}


def _finish() -> int:
    from kazma_ui.push import notify_push_turn_complete

    return asyncio.run(notify_push_turn_complete("the answer is ready"))


def _card() -> int:
    from kazma_ui.push import notify_push_approval

    return asyncio.run(notify_push_approval({"tool": "shell_exec", "answered_by": ["p0123456789ab"]}))


def test_a_finished_answer_is_sent_pinned(push_world) -> None:
    assert _finish() == 1
    [one] = push_world["pinned"]
    assert one["method"] == "POST" and one["url"] == ENDPOINT
    assert one["content"].startswith(b"encrypted:")  # the body pywebpush made, as bytes
    assert one["headers"]["authorization"].startswith("vapid")
    assert one["max_bytes"] > 0


def test_a_waiting_card_is_sent_pinned(push_world, monkeypatch) -> None:
    from kazma_core.spaces import scope

    monkeypatch.setattr(scope, "_enforced", True)
    assert _card() == 1
    assert [p["url"] for p in push_world["pinned"]] == [ENDPOINT]


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_a_redirect_is_not_followed_and_not_delivered(push_world, status) -> None:
    push_world["answers"]["status"] = status
    assert _finish() == 0
    assert len(push_world["pinned"]) == 1  # one request: the redirect was the answer


def test_a_gone_device_is_still_pruned(push_world, monkeypatch) -> None:
    from kazma_ui import push

    pruned: list[str] = []
    monkeypatch.setattr(push, "unsubscribe", lambda endpoint: pruned.append(endpoint))
    push_world["answers"]["status"] = 410
    assert _finish() == 0
    assert pruned == [ENDPOINT]


def test_a_refused_address_is_not_delivered(push_world, monkeypatch) -> None:
    from kazma_core.security import pinned_request as pinned_mod
    from kazma_core.security.ssrf import SSRFError

    async def _refused(*args, **kwargs):
        raise SSRFError("Blocked URL: resolves to a private address")

    monkeypatch.setattr(pinned_mod, "pinned_request", _refused)
    assert _finish() == 0
    assert _card() == 0  # the card's push never raises either


def test_a_send_that_cannot_connect_is_not_delivered(push_world, monkeypatch) -> None:
    from kazma_core.security import pinned_request as pinned_mod

    async def _down(*args, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(pinned_mod, "pinned_request", _down)
    assert _finish() == 0
    assert _card() == 0


def test_control_the_send_of_before_left_the_pinned_path(push_world, monkeypatch) -> None:
    """No session handed to pywebpush: its own ``requests.post`` is reached."""
    import pywebpush  # the fake

    real = pywebpush.webpush

    def _as_before(**kwargs):
        kwargs.pop("requests_session", None)
        return real(**kwargs)

    monkeypatch.setattr(pywebpush, "webpush", _as_before)
    assert _finish() == 0
    assert push_world["pinned"] == []
    assert push_world["unpinned"] == [ENDPOINT]


def test_the_real_pywebpush_sends_through_the_pinned_session(recorded, monkeypatch) -> None:
    """End to end with the real library: a real key pair, a real browser
    key, the message encrypted and signed by pywebpush, sent pinned."""
    pytest.importorskip("pywebpush", reason="the push extra is not installed")
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from kazma_ui import push
    from py_vapid import Vapid

    vapid = Vapid()
    vapid.generate_keys()
    browser = ec.generate_private_key(ec.SECP256R1())
    p256dh = base64.urlsafe_b64encode(browser.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)).rstrip(b"=").decode()
    auth = base64.urlsafe_b64encode(b"0123456789abcdef").rstrip(b"=").decode()
    sub = {"endpoint": ENDPOINT, "keys": {"p256dh": p256dh, "auth": auth}, "_account": "p0123456789ab"}
    der = vapid.private_key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption())
    signing_key = base64.urlsafe_b64encode(der).rstrip(b"=").decode()  # a form pywebpush reads
    monkeypatch.setattr(push, "ensure_vapid_keys", lambda: ("pub", signing_key))
    monkeypatch.setattr(push, "list_subscriptions", lambda: [sub])
    assert _finish() == 1
    assert recorded["unpinned"] == []
    [one] = recorded["pinned"]
    assert one["url"] == ENDPOINT and isinstance(one["content"], bytes) and len(one["content"]) > 16
    assert one["headers"].get("authorization", "").lower().startswith("vapid")


# ── the class gate ─────────────────────────────────────────────────────────


def _product_sources() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/**/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed
            if "/tests/" not in rel and (ROOT / rel).exists()}


def _imported_names(tree: ast.AST) -> dict[str, str]:
    """Local name -> qualified name, for every import in the module (inside
    functions too)."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                names[alias.asname or alias.name.split(".")[0]] = alias.name
    return names


def _qualified(func: ast.expr, names: dict[str, str]) -> str:
    if isinstance(func, ast.Name):
        return names.get(func.id, func.id)
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{names.get(func.value.id, func.value.id)}.{func.attr}"
    return ""


def _session_names(tree: ast.AST) -> dict[str, str]:
    """Local name -> the class it was built from (``x = Cls(...)``)."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)):
            out[node.targets[0].id] = node.value.func.id
    return out


def unpinned_library_sends(sources: dict[str, str]) -> list[str]:
    """Every call of a :data:`LIBRARY_SENDERS` function that is not handed a
    session on the pinned path."""
    found: list[str] = []
    for rel, text in sources.items():
        if not any(q.split(".")[0] in text for q in LIBRARY_SENDERS):
            continue
        tree = ast.parse(text)
        names, sessions = _imported_names(tree), _session_names(tree)
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call):
                continue
            keyword = LIBRARY_SENDERS.get(_qualified(call.func, names))
            if keyword is None:
                continue
            given = next((k.value for k in call.keywords if k.arg == keyword), None)
            built = (given.func.id if isinstance(given, ast.Call) and isinstance(given.func, ast.Name)
                     else sessions.get(given.id, "") if isinstance(given, ast.Name) else "")
            if built not in PINNED_SESSIONS:
                found.append(f"{rel}:{call.lineno} sends with {_qualified(call.func, names)} off the pinned path")
    return found


def test_every_library_send_goes_through_a_pinned_session() -> None:
    sources = _product_sources()
    assert unpinned_library_sends(sources) == []
    calls = [rel for rel, text in sources.items() if "webpush(" in text]
    assert calls == ["kazma-ui/kazma_ui/push.py"], "the gate reads no send"
    assert sources["kazma-ui/kazma_ui/push.py"].count("requests_session=session") == 2


_OLD_SEND = '''
async def notify_push_turn_complete(summary, *, thread_id=None):
    from pywebpush import webpush, WebPushException

    def _send_one(sub):
        webpush(subscription_info={"endpoint": sub.get("endpoint")}, data=summary,
                vapid_private_key="k", vapid_claims={"sub": "mailto:a@b"}, ttl=60)
        return True
'''

_UNPINNED_SESSION = '''
import requests
from pywebpush import webpush

def send(sub):
    session = requests.Session()
    webpush(subscription_info=sub, data="x", requests_session=session)
'''


@pytest.mark.parametrize("source", [_OLD_SEND, _UNPINNED_SESSION])
def test_control_the_gate_finds_a_send_off_the_pinned_path(source) -> None:
    assert len(unpinned_library_sends({"planted.py": source})) == 1
