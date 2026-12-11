"""An alert or a lifecycle card survives a short network drop, and a lost one is said.

Live, 11 Dec 2026: ``[ops_alerts] Telegram did not take the alert: URLError``
at 15:00, 16:28 and 17:15 UTC, each a drop of a few seconds (a check minutes
later reached Telegram in 0.8 s). The 15:00 alert was lost: its only route,
the alerts group, failed, and ``_deliver`` called that "routed nowhere on
the bus" and reported success. The start card at 16:28 went "to no route".

* Every sender on the alert and lifecycle paths makes its request through
  ``observability.send_retry`` (one copy of the decision): a request that
  never reached the platform is tried again, at most three times; an
  outcome nobody knows (a timeout after the request left) is never sent
  twice (§30 G).
* A final failure is said by its kind ("name lookup", "timeout", "HTTP
  403"), never the exception's text, which carries the bot's URL (§26 F, §67).
* A chosen route that failed is a failed delivery, and an alert no route
  took is posted to the bell (so the Dashboard's open problems), until the
  same alert is delivered.

The gate enumerates the chat apps' bus adapters from source and holds the
request of every sender their ``send`` uses, and the direct Telegram send,
to the shared retry; the old senders are the negative control. No network:
every request is a stand-in (testing-1).
"""

from __future__ import annotations

import ast
import asyncio
import logging
import socket
import ssl
import subprocess
import urllib.error
from pathlib import Path

import httpx
import pytest

from kazma_core.observability import ops_alerts, send_retry
from kazma_core.observability.send_retry import SendFailed, failure_kind, retry_wait, send_async, send_sync

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "demo-bot-token-not-real"
URL = f"https://api.telegram.org/bot{TOKEN}/sendMessage"


# ── the kinds: fixed words, never the exception's text ───────────────────


def _http_error(code: int, body: bytes = b"{}") -> urllib.error.HTTPError:
    import io

    return urllib.error.HTTPError(URL, code, "no", {}, io.BytesIO(body))


def _connect_error(cause: BaseException) -> httpx.ConnectError:
    try:
        raise httpx.ConnectError(f"cannot reach {URL}") from cause
    except httpx.ConnectError as exc:
        return exc


@pytest.mark.parametrize("exc,kind", [
    (urllib.error.URLError(socket.gaierror(11001, f"getaddrinfo failed for {URL}")), "name lookup"),
    (urllib.error.URLError(ConnectionRefusedError(10061, URL)), "refused"),
    (urllib.error.URLError(ssl.SSLError(1, URL)), "TLS"),
    (urllib.error.URLError(TimeoutError(URL)), "connect timeout"),
    (urllib.error.URLError(OSError(URL)), "no connection"),
    (TimeoutError(f"read {URL}"), "timeout"),
    (ConnectionResetError(URL), "connection reset"),
    (_http_error(403), "HTTP 403"),
    (_http_error(503), "HTTP 503"),
    (_connect_error(socket.gaierror(11001, URL)), "name lookup"),
    (httpx.ConnectTimeout(URL), "connect timeout"),
    (httpx.ReadTimeout(URL), "timeout"),
    (httpx.ReadError(URL), "connection reset"),
])
def test_each_failure_is_said_by_its_kind_without_its_text(exc, kind):
    said = failure_kind(exc)
    assert said == kind
    assert TOKEN not in said and "telegram" not in said.lower()


def test_only_a_request_that_never_arrived_is_tried_again():
    for kind in ("name lookup", "refused", "TLS", "connect timeout", "no connection",
                 "HTTP 429", "HTTP 502", "HTTP 503", "HTTP 504"):
        assert retry_wait(kind, 1) == send_retry.DELAYS[0], kind
        assert retry_wait(kind, send_retry.ATTEMPTS) is None, kind  # bounded
    for kind in ("timeout", "connection reset", "HTTP 400", "HTTP 403", "HTTP 500", "network"):
        assert retry_wait(kind, 1) is None, kind  # it may have been taken, or never will be
    assert retry_wait("HTTP 429", 1, retry_after=7) == 7
    assert retry_wait("HTTP 429", 1, retry_after=send_retry.MAX_WAIT_S + 1) is None


# ── the shared retry, sync and async ─────────────────────────────────────


def _script(*steps):
    """A request that fails or answers in turn (an exception is raised)."""
    calls = []

    def once():
        step = steps[len(calls)]
        calls.append(step)
        if isinstance(step, BaseException):
            raise step
        return step

    return once, calls


def test_a_short_drop_is_tried_again_and_taken():
    waits: list[float] = []
    once, calls = _script(urllib.error.URLError(socket.gaierror(11001, URL)), True)
    assert send_sync(once, what="an alert", sleep=waits.append) is True
    assert len(calls) == 2 and waits == [send_retry.DELAYS[0]]


def test_a_drop_that_lasts_fails_after_three_tries(caplog):
    waits: list[float] = []
    drop = urllib.error.URLError(socket.gaierror(11001, URL))
    once, calls = _script(drop, drop, drop)
    with caplog.at_level(logging.INFO, logger="kazma_core.observability.send_retry"), \
            pytest.raises(SendFailed) as failed:
        send_sync(once, what="an alert", sleep=waits.append)
    assert failed.value.kind == "name lookup" and failed.value.attempts == 3
    assert waits == list(send_retry.DELAYS)
    assert "name lookup after 3 tries" in caplog.text and TOKEN not in caplog.text


@pytest.mark.parametrize("exc", [TimeoutError(URL), _http_error(403)])
def test_an_unknown_outcome_or_a_refusal_is_never_sent_twice(exc):
    once, calls = _script(exc, True)
    with pytest.raises(SendFailed):
        send_sync(once, what="an alert", sleep=lambda s: None)
    assert len(calls) == 1


class _Resp:
    def __init__(self, status: int, body: dict | None = None) -> None:
        self.status_code = status
        self._body = body or {"ok": status == 200}
        self.headers: dict[str, str] = {}

    def json(self):
        return self._body


def test_the_async_twin_retries_a_429_by_its_retry_after():
    waits: list[float] = []

    async def sleep(s):
        waits.append(s)

    answers = iter([_Resp(429, {"ok": False, "parameters": {"retry_after": 3}}), _Resp(200)])

    async def once():
        return next(answers)

    got = asyncio.run(send_async(once, what="a card", sleep=sleep))
    assert got.status_code == 200 and waits == [3.0]


def test_the_async_twin_never_catches_a_cancel():
    async def once():
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(send_async(once, what="a card"))


# ── the direct Telegram send (the alerts bot, the chat bot, the group) ──


def test_the_direct_send_rides_a_drop(monkeypatch):
    tries: list[str] = []

    class _Ok:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout):
        tries.append(req.full_url)
        if len(tries) == 1:
            raise urllib.error.URLError(socket.gaierror(11001, req.full_url))
        return _Ok()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(send_retry.time, "sleep", lambda s: None)
    assert ops_alerts._send_telegram(TOKEN, "123", "hello") is True
    assert len(tries) == 2


def test_the_direct_send_says_the_kind_and_never_the_token(monkeypatch, caplog):
    def urlopen(req, timeout):
        raise urllib.error.URLError(socket.gaierror(11001, f"lookup of {req.full_url}"))

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(send_retry.time, "sleep", lambda s: None)
    with caplog.at_level(logging.WARNING):
        assert ops_alerts._send_telegram(TOKEN, "123", "hello") is False
    assert "Telegram did not take the alert: name lookup after 3 tries" in caplog.text
    assert TOKEN not in caplog.text


# ── a chosen route that failed is a failed delivery ──────────────────────


def test_the_alerts_group_failing_is_not_routed_nowhere(monkeypatch):
    """Live 15:00: channels ['telegram-group'], the group route failed, and
    _deliver reported success ("match no configured adapter")."""
    from kazma_core.swarm import bus

    class _Bus:
        name = "slack"

    monkeypatch.setattr(ops_alerts, "_ops_channels", lambda: ["telegram-group"])

    async def no_bot(text, channels, outcome):
        return False

    async def group_fails(text):
        return False

    monkeypatch.setattr(ops_alerts, "telegram_route", no_bot)
    monkeypatch.setattr(ops_alerts, "group_route", group_fails)
    monkeypatch.setattr(bus, "get_message_bus", lambda: type("B", (), {"adapter": _Bus()})())
    monkeypatch.setattr(ops_alerts, "bus_send_targets", lambda adapter, channels, skip_telegram=False: [])
    outcome: dict[str, list[str]] = {}
    assert asyncio.run(ops_alerts._deliver("alert", outcome)) is False
    assert outcome["failed"] == ["telegram-group"]
    # Control: the same routing with the group taking it is a delivery.

    async def group_takes(text):
        return True

    monkeypatch.setattr(ops_alerts, "group_route", group_takes)
    assert asyncio.run(ops_alerts._deliver("alert", {})) is True


# ── a lost alert is said in the bell, until it is delivered ─────────────


def test_a_lost_alert_reaches_the_bell_and_open_problems_until_delivered(monkeypatch):
    from kazma_core.observability import open_problems as op
    from kazma_core.observability.alerts import AlertDispatcher

    key = "backup.offsite_failed"
    subsystem = ops_alerts.UNDELIVERED_PREFIX + key
    AlertDispatcher.resolve_alerts_for_subsystem(subsystem)
    receipt = ops_alerts._Receipt(key, card=("Offsite backup failed", "the upload stopped", "error"))
    receipt(False)
    lost = [a for a in AlertDispatcher.get_recent_alerts() if a.subsystem == subsystem]
    assert len(lost) == 1 and "Offsite backup failed" in lost[0].title and lost[0].severity == "ERROR"
    assert any("Offsite backup failed" in p.title for p in op._alerts("en"))
    receipt(True)  # the same alert, delivered later
    assert not [a for a in AlertDispatcher.get_recent_alerts() if a.subsystem == subsystem]
    # Control: an uncertain outcome says nothing either way.
    receipt(None)
    assert not [a for a in AlertDispatcher.get_recent_alerts() if a.subsystem == subsystem]


def test_alert_gives_its_receipt_the_card(monkeypatch):
    seen: list = []
    monkeypatch.setattr(ops_alerts, "ops_alerts_enabled", lambda: True)
    monkeypatch.setattr(ops_alerts, "_held_by", lambda key: "")
    monkeypatch.setattr(ops_alerts, "_record_page", lambda key: None)
    monkeypatch.setattr(ops_alerts, "_should_send", lambda key, cooldown: (True, 0))
    monkeypatch.setattr(ops_alerts, "_dispatch", lambda text, receipt, **kw: seen.append(receipt))
    assert ops_alerts.alert("test.lost_card", "A title", "a detail", severity="warn", cooldown_s=0)
    assert seen and seen[0].card == ("A title", "a detail", "warn")


# ── the gate: every sender on these paths goes through the shared retry ──

_RETRY_CALLS = ("send_sync", "send_async")
_REQUESTS = ("post", "urlopen")


def _git_files(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", check=True).stdout
    return [p for p in out.splitlines() if p]


def _bus_adapter_senders(tree: ast.AST) -> list[ast.AST]:
    """The methods a BusAdapter subclass's ``send`` calls on ``self``."""
    out = []
    for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
        if not any(getattr(b, "id", getattr(b, "attr", "")) == "BusAdapter" for b in cls.bases):
            continue
        methods = {f.name: f for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
        send = methods.get("send")
        if send is None:
            continue
        called = {c.func.attr for c in ast.walk(send) if isinstance(c, ast.Call)
                  and isinstance(c.func, ast.Attribute) and isinstance(c.func.value, ast.Name)
                  and c.func.value.id == "self"}
        out.extend(methods[name] for name in sorted(called) if name in methods)
    return out


def unretried_requests(fn: ast.AST) -> list[int]:
    """Lines of *fn*'s network requests not made inside a ``lambda`` or a
    nested function handed to the shared retry (or none of which is)."""
    handed: set[int] = set()
    nested_names = {n.name for n in ast.walk(fn) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and n is not fn}
    for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
        name = getattr(call.func, "id", getattr(call.func, "attr", ""))
        if name not in _RETRY_CALLS:
            continue
        for arg in call.args:
            if isinstance(arg, ast.Lambda):
                handed.update(id(n) for n in ast.walk(arg))
            elif isinstance(arg, ast.Name) and arg.id in nested_names:
                inner = next(n for n in ast.walk(fn) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                             and n.name == arg.id)
                handed.update(id(n) for n in ast.walk(inner))
    return [call.lineno for call in ast.walk(fn) if isinstance(call, ast.Call)
            and getattr(call.func, "attr", getattr(call.func, "id", "")) in _REQUESTS
            and id(call) not in handed]


def _senders() -> dict[str, ast.AST]:
    found: dict[str, ast.AST] = {}
    for path in _git_files("kazma-gateway/kazma_gateway/adapters/*.py", "kazma-core/kazma_core/swarm/*.py"):
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        for fn in _bus_adapter_senders(tree):
            if any(getattr(c.func, "attr", "") in _REQUESTS for c in ast.walk(fn) if isinstance(c, ast.Call)):
                found[f"{path}::{fn.name}"] = fn
    ops = ast.parse((ROOT / "kazma-core/kazma_core/observability/ops_alerts.py").read_text(encoding="utf-8"))
    found["ops_alerts.py::_send_telegram"] = next(
        n for n in ast.walk(ops) if isinstance(n, ast.FunctionDef) and n.name == "_send_telegram")
    return found


def test_every_alert_and_lifecycle_sender_goes_through_the_shared_retry():
    senders = _senders()
    for name in ("telegram_bus.py::_post", "discord_bus.py::_post_message", "slack_bus.py::_post_message",
                 "ops_alerts.py::_send_telegram"):
        assert any(key.endswith(name) for key in senders), f"the gate no longer sees {name}"
    bare = {key: lines for key, fn in senders.items() if (lines := unretried_requests(fn))}
    assert bare == {}, f"requests outside send_retry: {bare}"


def test_control_the_old_senders_are_caught():
    old_direct = ast.parse(
        "def _send_telegram(token, chat, text):\n"
        "    try:\n"
        "        with urllib.request.urlopen(req, timeout=10):\n"
        "            pass\n"
        "        return True\n"
        "    except OSError:\n"
        "        return False\n").body[0]
    old_bus = ast.parse(
        "class TelegramBusAdapter(BusAdapter):\n"
        "    async def send(self, message):\n"
        "        return await self._post({})\n"
        "    async def _post(self, payload):\n"
        "        http = await self._ensure_http()\n"
        "        resp = await http.post(url, json=payload)\n"
        "        return resp.json()\n")
    assert unretried_requests(old_direct) == [3]
    (old_post,) = _bus_adapter_senders(old_bus)
    assert unretried_requests(old_post) == [6]


def test_a_programming_error_is_not_taken_for_a_drop():
    """Only what a send raises is classified; a bug goes through at once,
    never tried again or logged as a network failure."""
    once, calls = _script(KeyError("chat_id"))
    with pytest.raises(KeyError):
        send_sync(once, what="an alert", sleep=lambda _s: None)
    assert len(calls) == 1

    async def broken():
        raise AttributeError("post")

    with pytest.raises(AttributeError):
        asyncio.run(send_async(broken, what="a message", sleep=lambda _s: asyncio.sleep(0)))
