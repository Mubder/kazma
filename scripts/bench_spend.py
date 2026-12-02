"""A benchmark's spend, held per HTTP request: every request a priced client
sends reserves its worst case first, whoever sends it.

The review of A0/B1 (2 Dec) found the hard stop leaking where a wrapper
reserved one call and the client under it sent more: Kazma's provider
resends a cut-off answer with its output limit doubled, retries a rate
limit three times and a refused parameter once, and Kazma's own turn makes
as many calls as its supervisor asks (the dev run's turns made up to 5,
none of them reserved). A guard at the transport sees every request those
paths send, so none of them can pass the stop, and what each one cost is
read from its own answer:

* before a request: its worst case (the body's characters as prompt tokens,
  every one uncached, and its whole output limit) is reserved; past the stop
  the request is never sent (:class:`SpendRefusedError`, counted);
* an answer read whole: settled to its usage; a 200 with no usage to read
  is charged its reservation (it was billed, unseen);
* a streamed answer: settled when its stream closes, from the last usage
  its events carried, or charged its reservation when none did;
* a 5xx, a dropped connection or a timeout after the request was sent may
  have been billed: charged its reservation. A 4xx (a refusal, a rate
  limit) and a connection never made were not billed: released.

*cap* is a spend with ``request_worst(model, chars, max_tokens)``,
``reserve(amount)`` and ``settle_request(amount, model, usage,
billed_unknown=...)`` (``longmemeval_bench.SpendCap``,
``longmemeval_facts_pilot.Spend``).
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

#: The output limit a request that names none may use (Gemini 2.5's).
DEFAULT_MAX_TOKENS = 65_536


class SpendRefusedError(RuntimeError):
    """A request not sent: its worst case would pass the run's stop."""


def refused_by_cap(exc: BaseException | None) -> bool:
    """Whether *exc*, or an exception it was raised from, is a request the
    cap refused (Kazma's provider wraps it in an ``LLMError``)."""
    seen = 0
    while exc is not None and seen < 10:
        if isinstance(exc, SpendRefusedError):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False


def _request_body(request: httpx.Request) -> tuple[str, int, str]:
    """The model a request names, its output limit, and its body's text."""
    try:
        text = request.content.decode("utf-8", errors="replace")
    except httpx.RequestNotRead:
        text = ""
    try:
        body = json.loads(text) if text else {}
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    limit = body.get("max_tokens") or body.get("max_completion_tokens")
    limit = int(limit) if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0 else DEFAULT_MAX_TOKENS
    return str(body.get("model") or ""), limit, text


def _usage_of(text: str) -> dict[str, Any] | None:
    """The usage an answer's body carries: a JSON answer's, or the last one
    a stream's events carried. None when it carries none."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, dict):
        usage = data.get("usage")
        return usage if isinstance(usage, dict) and usage else None
    found = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[5:].strip())
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get("usage"), dict) and event["usage"]:
            found = event["usage"]
    return found


def _decoded(response: httpx.Response, raw: bytes) -> str:
    """*raw* as text, decoded as the answer's headers say (gzip and the like)."""
    try:
        return httpx.Response(response.status_code, headers=response.headers, content=raw).text
    except (httpx.DecodingError, ValueError):
        return ""


class _Held:
    """One request's reservation, settled once."""

    def __init__(self, cap: Any, model: str, amount: float) -> None:
        self.cap, self.model, self.amount, self.done = cap, model, amount, False

    def settle(self, usage: dict[str, Any] | None, *, billed_unknown: bool) -> None:
        if self.done:
            return
        self.done = True
        self.cap.settle_request(self.amount, self.model, usage, billed_unknown=billed_unknown)

    def answer(self, response: httpx.Response, raw: bytes) -> None:
        status = response.status_code
        if status >= 500:
            self.settle(None, billed_unknown=True)
        elif status >= 400:
            self.settle(None, billed_unknown=False)
        else:
            usage = _usage_of(_decoded(response, raw))
            # A 200 that says nothing of its cost was still billed.
            self.settle(usage, billed_unknown=usage is None)


def _reserve(cap: Any, request: httpx.Request) -> _Held:
    model, limit, text = _request_body(request)
    amount = float(cap.request_worst(model, len(text), limit))
    if not cap.reserve(amount):
        refused = getattr(cap, "refused", None)
        if isinstance(refused, int):
            cap.refused = refused + 1
        raise SpendRefusedError(f"stopped at the spend limit: ${cap.usd:.2f} of ${cap.stop:.2f}")
    return _Held(cap, model, amount)


def _not_sent(exc: BaseException) -> bool:
    """A failure before the request reached the provider: not billed."""
    return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))


def _streamed(response: httpx.Response) -> bool:
    return "text/event-stream" in response.headers.get("content-type", "")


class _CountedAsyncStream(httpx.AsyncByteStream):
    """A streamed answer passed through, settled when it closes."""

    def __init__(self, inner: httpx.AsyncByteStream, response: httpx.Response, held: _Held) -> None:
        self.inner, self.response, self.held, self.raw = inner, response, held, bytearray()

    async def __aiter__(self):  # type: ignore[override]
        async for chunk in self.inner:
            self.raw += chunk
            yield chunk

    async def aclose(self) -> None:
        try:
            await self.inner.aclose()
        finally:
            self.held.answer(self.response, bytes(self.raw))


class _CountedStream(httpx.SyncByteStream):
    """The same, for a client that is not async."""

    def __init__(self, inner: httpx.SyncByteStream, response: httpx.Response, held: _Held) -> None:
        self.inner, self.response, self.held, self.raw = inner, response, held, bytearray()

    def __iter__(self):  # type: ignore[override]
        for chunk in self.inner:
            self.raw += chunk
            yield chunk

    def close(self) -> None:
        try:
            self.inner.close()
        finally:
            self.held.answer(self.response, bytes(self.raw))


class AsyncSpendTransport(httpx.AsyncBaseTransport):
    """*inner* with every request reserved against *cap* (module doc)."""

    def __init__(self, inner: httpx.AsyncBaseTransport, cap: Any) -> None:
        self.inner, self.cap = inner, cap

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        held = _reserve(self.cap, request)
        try:
            response = await self.inner.handle_async_request(request)
        except BaseException as exc:
            held.settle(None, billed_unknown=not _not_sent(exc))
            raise
        if _streamed(response):
            response.stream = _CountedAsyncStream(response.stream, response, held)  # type: ignore[arg-type]
            return response
        try:
            raw = b"".join([chunk async for chunk in response.stream])  # type: ignore[union-attr]
        except BaseException:
            held.settle(None, billed_unknown=True)
            raise
        finally:
            await response.aclose()
        held.answer(response, raw)
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(raw),
                              extensions=response.extensions, request=request)

    async def aclose(self) -> None:
        await self.inner.aclose()


class SpendTransport(httpx.BaseTransport):
    """:class:`AsyncSpendTransport` for a client that is not async."""

    def __init__(self, inner: httpx.BaseTransport, cap: Any) -> None:
        self.inner, self.cap = inner, cap

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        held = _reserve(self.cap, request)
        try:
            response = self.inner.handle_request(request)
        except BaseException as exc:
            held.settle(None, billed_unknown=not _not_sent(exc))
            raise
        if _streamed(response):
            response.stream = _CountedStream(response.stream, response, held)  # type: ignore[arg-type]
            return response
        try:
            raw = b"".join(response.stream)  # type: ignore[arg-type]
        except BaseException:
            held.settle(None, billed_unknown=True)
            raise
        finally:
            response.close()
        held.answer(response, raw)
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(raw),
                              extensions=response.extensions, request=request)

    def close(self) -> None:
        self.inner.close()


def cap_http_client(http: httpx.AsyncClient, cap: Any) -> None:
    """Every transport *http* sends through (its own, and any a proxy
    mounted) reserves against *cap*; a transport already capped is kept."""
    if not isinstance(http._transport, AsyncSpendTransport):  # noqa: SLF001 - httpx keeps no public setter
        http._transport = AsyncSpendTransport(http._transport, cap)  # noqa: SLF001
    for pattern, transport in list(http._mounts.items()):  # noqa: SLF001
        if transport is not None and not isinstance(transport, AsyncSpendTransport):
            http._mounts[pattern] = AsyncSpendTransport(transport, cap)  # noqa: SLF001


async def cap_provider(provider: Any, cap: Any) -> bool:
    """Kazma's provider client *provider* (``LLMProvider`` and the clients
    built like it, ``_get_client`` giving their ``httpx.AsyncClient``) sends
    every request through *cap*; called before each call, since a provider
    rebuilds its client when its key changes. False for a client with no
    HTTP client of Kazma's (a test's double): its caller reserves per call."""
    get = getattr(provider, "_get_client", None)
    if get is None:
        return False
    http = await get()
    if not isinstance(http, httpx.AsyncClient):
        return False
    cap_http_client(http, cap)
    return True
