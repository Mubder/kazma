"""One bounded retry for the sends that carry Kazma's alerts and lifecycle cards.

Live, 11 Dec 2026: ``[ops_alerts] Telegram did not take the alert:
URLError`` three times in two hours, each a drop of a few seconds; the 15:00
alert was lost, and the start card at 16:28 went "to no route". Every sender
on these paths -- the direct Telegram send (``ops_alerts._send_telegram``:
the alerts bot, Kazma's chat bot, the alerts group) and the chat apps' bus
adapters (Telegram, Discord, Slack: ``*_bus.py``) -- now makes its request
through :func:`send_sync` or :func:`send_async`, one copy of the decision:

* a request that certainly never reached the platform is tried again, at
  most :data:`ATTEMPTS` times in all, :data:`DELAYS` apart (a 429's
  ``retry_after``, capped at :data:`MAX_WAIT_S`): no name lookup, refused,
  no connection, a TLS handshake that failed, HTTP 429, 502, 503, 504;
* anything else is final at once: a refusal for what was sent (400, 401,
  403, 404), and an outcome nobody knows -- a timeout or a reset after the
  request left may have been taken, and is never sent twice (§30 G).

:func:`failure_kind` names a failure for the log in a few fixed words
("timeout", "name lookup", "refused", "TLS", "HTTP 403"...), never the
exception's text: httpx's and urllib's carry the request URL, and a bot's
URL carries its token (§26 F, §67).
"""

from __future__ import annotations

import asyncio
import logging
import socket
import ssl
import time
import urllib.error
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

__all__ = ["ATTEMPTS", "DELAYS", "MAX_WAIT_S", "SendFailed", "failure_kind", "retry_wait", "send_async",
           "send_sync"]

#: Tries in all, the first included.
ATTEMPTS = 3
#: The wait before the second and the third try.
DELAYS = (2.0, 5.0)
#: The longest a 429's ``retry_after`` is waited for; past it the send fails.
MAX_WAIT_S = 30.0
#: Failures where the request never reached the platform: safe to send again.
_NOT_SENT = frozenset({"name lookup", "refused", "no connection", "connect timeout", "TLS",
                       "HTTP 429", "HTTP 502", "HTTP 503", "HTTP 504"})
#: HTTP answers that say the platform did not take the request.
_RETRY_STATUS = frozenset({429, 502, 503, 504})

R = TypeVar("R")


def _send_errors() -> tuple[type[BaseException], ...]:
    """What a send can raise that :func:`failure_kind` names: urllib's
    (``OSError``: ``URLError``, ``HTTPError``, socket and TLS errors), a
    value the request would not take, and httpx's own (``HTTPError``). Any
    other exception is a programming error and goes through."""
    errs: list[type[BaseException]] = [OSError, ValueError]
    try:
        import httpx

        errs.append(httpx.HTTPError)
    except ImportError:
        pass
    return tuple(errs)


@dataclass
class SendFailed(Exception):
    """A send that ended without the platform taking it: its kind (fixed
    words, :func:`failure_kind`) and how many tries were made."""

    kind: str
    attempts: int

    def __str__(self) -> str:
        return f"{self.kind} after {self.attempts} tr{'y' if self.attempts == 1 else 'ies'}"


def _kind_of_reason(reason: Any) -> str:
    if isinstance(reason, socket.gaierror):
        return "name lookup"
    if isinstance(reason, ConnectionRefusedError):
        return "refused"
    if isinstance(reason, (ssl.SSLError, ssl.CertificateError)):
        return "TLS"
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "connect timeout"
    if isinstance(reason, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "connection reset"
    return "no connection"


def failure_kind(exc: BaseException) -> str:
    """A failure in a few fixed words, never its text: ``HTTP <status>``,
    ``name lookup``, ``refused``, ``TLS``, ``connect timeout`` (no
    connection was made), ``no connection``, ``timeout`` (after the request
    left), ``connection reset``, ``network``, else the exception's class."""
    if isinstance(exc, SendFailed):
        return exc.kind
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int) and type(exc).__name__ == "HTTPStatusError":
        return f"HTTP {status}"
    if isinstance(exc, urllib.error.URLError):
        # urllib raises URLError for what failed before an answer: the
        # lookup, the connection, the handshake.
        return _kind_of_reason(exc.reason)
    name = type(exc).__name__
    if name in ("ConnectTimeout", "PoolTimeout"):
        return "connect timeout"
    if name == "ConnectError":  # httpx: the cause says which
        cause = exc.__cause__ or exc.__context__
        while cause is not None and type(cause).__name__ in ("ConnectError", "ConnectTimeout"):
            cause = cause.__cause__ or cause.__context__
        return _kind_of_reason(cause) if cause is not None else "no connection"
    if isinstance(exc, (socket.gaierror,)):
        return "name lookup"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    if isinstance(exc, (ssl.SSLError, ssl.CertificateError)):
        return "TLS"
    if isinstance(exc, (TimeoutError, socket.timeout)) or name in ("ReadTimeout", "WriteTimeout", "TimeoutException"):
        return "timeout"
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)) \
            or name in ("ReadError", "RemoteProtocolError", "WriteError"):
        return "connection reset"
    if isinstance(exc, OSError) or name in ("NetworkError", "TransportError"):
        return "network"
    return name


def retry_wait(kind: str, attempt: int, retry_after: float | None = None) -> float | None:
    """How long to wait before trying again after try *attempt* (1-based)
    failed with *kind*; None when that was the last try, or the request may
    have been taken (never sent twice), or a 429 asks for longer than
    :data:`MAX_WAIT_S`."""
    if kind not in _NOT_SENT or attempt >= ATTEMPTS:
        return None
    if kind == "HTTP 429" and retry_after is not None:
        return float(retry_after) if 0 <= float(retry_after) <= MAX_WAIT_S else None
    return DELAYS[min(attempt, len(DELAYS)) - 1]


def _status_of(result: Any) -> int | None:
    status = getattr(result, "status_code", None)
    return status if isinstance(status, int) else None


def _retry_after_of(result: Any) -> float | None:
    """A 429's ``retry_after`` (Telegram's body, else the header)."""
    try:
        body = result.json()
        value = (body.get("parameters") or {}).get("retry_after") if isinstance(body, dict) else None
        if value is None and isinstance(body, dict):
            value = body.get("retry_after")
        if value is None:
            value = (getattr(result, "headers", None) or {}).get("Retry-After")
        return float(value) if value is not None else None
    except (ValueError, TypeError, AttributeError):
        return None


def _said(what: str, kind: str, attempts: int) -> None:
    # INFO: the caller says the one WARNING, in its own words.
    logger.info("[send_retry] %s was not taken: %s after %d tr%s", what, kind, attempts,
                   "y" if attempts == 1 else "ies")


def send_sync(once: Callable[[], R], *, what: str, sleep: Callable[[float], Any] = time.sleep) -> R:
    """Make the request *once* makes, and again while :func:`retry_wait`
    allows. Returns its result (a response whose status is not a retryable
    refusal); raises :class:`SendFailed` when none was taken, after one
    INFO line naming *what*, the failure's kind and the tries (the caller
    logs the one WARNING). Blocking."""
    attempt = 0
    while True:
        attempt += 1
        try:
            result = once()
        except _send_errors() as exc:  # classified, never re-raised raw: its text carries the URL
            kind, hint = failure_kind(exc), None
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                hint = _retry_after_of_http_error(exc)
        else:
            status = _status_of(result)
            if status not in _RETRY_STATUS:
                return result
            kind, hint = f"HTTP {status}", _retry_after_of(result)
        wait = retry_wait(kind, attempt, hint)
        if wait is None:
            _said(what, kind, attempt)
            raise SendFailed(kind, attempt)
        sleep(wait)


async def send_async(once: Callable[[], Awaitable[R]], *, what: str,
                     sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> R:
    """:func:`send_sync` for a coroutine-making *once* (an httpx client's
    ``post``). A cancel is never caught: it ends the send."""
    attempt = 0
    while True:
        attempt += 1
        try:
            result = await once()
        except asyncio.CancelledError:
            raise
        except _send_errors() as exc:  # classified, never re-raised raw: its text carries the URL
            kind, hint = failure_kind(exc), None
        else:
            status = _status_of(result)
            if status not in _RETRY_STATUS:
                return result
            kind, hint = f"HTTP {status}", _retry_after_of(result)
        wait = retry_wait(kind, attempt, hint)
        if wait is None:
            _said(what, kind, attempt)
            raise SendFailed(kind, attempt)
        await sleep(wait)


def _retry_after_of_http_error(exc: urllib.error.HTTPError) -> float | None:
    """A 429's ``retry_after`` from urllib's error (its body, else the header)."""
    import json

    try:
        body = json.loads(exc.read() or b"{}")
        value = (body.get("parameters") or {}).get("retry_after") if isinstance(body, dict) else None
        if value is None:
            value = exc.headers.get("Retry-After") if exc.headers else None
        return float(value) if value is not None else None
    except (ValueError, TypeError, OSError):
        return None
