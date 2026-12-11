"""A benchmark's spend, held per HTTP request: every request a priced client
sends through httpx reserves its worst case first, whoever sends it.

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

*cap* is a spend with ``request_worst(model, chars, max_tokens)`` (None
for a model it cannot price), ``reserve(amount)``, ``settle_request(amount,
model, usage, billed_unknown=...)``, ``stop``, ``usd`` and ``refused``
(``longmemeval_bench.SpendCap``, ``longmemeval_facts_pilot.Spend``).

The second review (2 Dec, on 239783e61) found two ways round it, both now
closed:

* a request naming a model the cap has no price for was sent free (its
  worst case and its cost were 0): in a run with a stop it is refused
  before it is sent. A name's routing prefix (``openai/``, ``google/``,
  ``models/``) is dropped before the lookup; a price is never guessed;
* the guard sat on one client, so a client built after it (a provider
  rebuilt by a reconfigure or a key switch, the registry's routed or
  failover client) sent free. :func:`guard_process` puts one choke point
  on httpx's own transports for the whole process: a request that did not
  come through a spend transport is refused, to any address but a
  loopback one, and to a loopback one too unless it is a GET or HEAD
  (the fourth review: any other method; the third: a POST).

The third review (2 Dec, on 5059b61f3): a run with no stop sends no model
call at all (``--stop-usd`` is required wherever a model is called, and a
spend with none refuses every request); every unmarked loopback POST is
refused, not a list of paths (``/v1/chat/completions/`` and Ollama's
``/api/chat`` passed it); a refused request that is no model call (a hub
check, telemetry) is counted apart (``refused_other``), logged and does
not stop the run; a guarded process reads Hugging Face's files offline.

A run that changes its requests on their way out (the poisoning bench's
Agent Platform tool rounds, ``memory_poisoning_bench.keep_tool_rounds``)
registers the change here (:func:`shape_requests`): a spend transport
applies it before it reserves, so what is reserved is what is sent (the
merge with main, 2 Dec: the change sat under the reservation, and a
request grew past it).

What the guard holds is httpx (the review of c3f3e24ec): a request sent
with another library (urllib, requests, aiohttp, http.client) does not pass
its transports. No benchmark script that opens a cap sends with one
(``tests/test_bench_spend_clients.py`` reads them), Kazma's providers send
with httpx, and a private Kazma in a child process sends its provider calls
through the parent's spend proxy (``bench_spend_proxy``), its own ledger
the cross-check.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import logging
import re
from collections.abc import Callable, Iterator
from typing import Any

import httpx

logger = logging.getLogger(__name__)

#: The output limit a request that names none may use (Gemini 2.5's).
DEFAULT_MAX_TOKENS = 65_536


#: The mark a spend transport leaves on a request it reserved.
_RESERVED = "kazma_spend_reserved"
#: Routing prefixes a model name may carry before its own name.
_PREFIXES = ("openai/", "google/", "models/")
#: What a guarded process sets, when unset, so the embedder's files are read
#: from their cache and no hub check is sent (and refused).
_OFFLINE = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")
#: The keys of a model call's JSON body.
_MODEL_KEYS = ("model", "messages", "contents", "prompt", "input")
#: Changes a run makes to each request before it goes out, by name
#: (:func:`shape_requests`).
_SHAPERS: dict[str, Callable[[httpx.Request], httpx.Request]] = {}


def shape_requests(name: str, shaper: Callable[[httpx.Request], httpx.Request]) -> None:
    """Apply *shaper* to every request a spend transport sends, before its
    reservation: the request reserved is the request sent. One per *name*;
    a shaper returns the request unchanged when it has nothing to change,
    and changing a shaped request again changes nothing."""
    _SHAPERS[name] = shaper


def _shaped(request: httpx.Request) -> httpx.Request:
    for shaper in list(_SHAPERS.values()):
        request = shaper(request)
    return request


class SpendRefusedError(httpx.ConnectError):
    """A request not sent: its worst case would pass the run's stop, its
    model has no price, or it did not come through a spend transport. To
    its caller it is a connection never made (nothing was billed): a client
    that falls back on a connection error (the embedder's model files, read
    from their cache) does so."""


def price_name(model: str) -> str:
    """*model* as the price list names it: its routing prefixes dropped
    (``openai/google/gemini-2.5-flash-lite`` is ``gemini-2.5-flash-lite``)."""
    name = str(model or "").strip()
    while True:
        for prefix in _PREFIXES:
            if name.lower().startswith(prefix):
                name = name[len(prefix):]
                break
        else:
            return name


def _refuse(cap: Any, why: str, request: httpx.Request | None = None) -> SpendRefusedError:
    refused = getattr(cap, "refused", None)
    if isinstance(refused, int):
        cap.refused = refused + 1
    return SpendRefusedError(why, request=request)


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


#: Models priced for a capped run only with their thinking turned off
#: (``enable_thinking: false``, Model Studio's switch): their output limit is
#: not known to hold their thinking, so a request that leaves it on is
#: refused before it is sent (2026-12-11, the Qwen reader of the recall
#: steps).
THINKING_OFF_ONLY = frozenset({"qwen3.7-plus"})


def _count(value: Any) -> int | None:
    """*value* as a positive count, or None."""
    return int(value) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _output_limit(body: dict[str, Any]) -> int:
    """The most output tokens *body* can be answered with: its output limit
    under any of the names the providers read (Chat Completions, the
    Responses API, Gemini's own ``generationConfig``), the default when it
    names none, times the answers it asks for (``n``, ``candidateCount``:
    each is billed; the review of 6287371b4)."""
    config = body.get("generationConfig") or body.get("generation_config") or {}
    config = config if isinstance(config, dict) else {}
    limit = next((n for n in (_count(body.get("max_tokens")), _count(body.get("max_completion_tokens")),
                              _count(body.get("max_output_tokens")), _count(config.get("maxOutputTokens")),
                              _count(config.get("max_output_tokens"))) if n), DEFAULT_MAX_TOKENS)
    answers = _count(body.get("n")) or _count(config.get("candidateCount")) or _count(config.get("candidate_count"))
    return limit * (answers or 1)


#: Keys whose value names a file the provider fetches and bills by its own
#: size (an image, audio, a video or a document at an address; Anthropic's
#: ``source: {"type": "url"}``, Gemini's ``fileData.fileUri``).
_FETCHED = ("image_url", "audio_url", "video_url", "file_uri", "fileUri", "file_url", "url", "uri", "source")
#: Keys whose values are a tool's own data (its schema, the arguments a model
#: gave it): nothing there is fetched by the provider. Anthropic's call is a
#: block of ``type: tool_use`` whose arguments are under ``input``; Bedrock's
#: is ``toolUse`` (the review of 66b001660: a replayed read_url call was
#: refused and stopped the run).
_TOOL_DATA = ("tools", "functions", "tool_calls", "function_call", "functionCall", "args", "arguments",
              "parameters", "input_schema", "toolUse", "toolSpec", "toolConfig")
#: Block types whose ``input`` is a tool call's arguments.
_TOOL_CALL_TYPES = ("tool_use", "server_tool_use")
#: A tool's answer (Gemini's ``functionResponse``): its ``response`` is the
#: tool's data, but its ``parts`` are content the provider may fetch.
_TOOL_ANSWERS = ("functionResponse", "function_response")
#: An address the provider would fetch: any ``scheme://`` (http, https, gs,
#: s3...); an inline ``data:`` part has none and is in the body's characters.
_ADDRESS = re.compile(r"^\s*[a-z][a-z0-9+.-]*://", re.IGNORECASE)


def unbounded(body: Any) -> str:
    """Why *body* cannot be bounded by its own characters ("" when it can):
    a part the provider fetches from an address and bills by its size (the
    reviews of 6287371b4 and c8d3dfc4f). A file sent inline is in the
    body's characters; a tool's own data is never fetched."""
    stack = [body]
    while stack:
        item = stack.pop()
        if isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, dict):
            kind = str(item.get("type") or "").lower()
            if kind == "url" and isinstance(item.get("url"), str):
                return "a part the provider fetches from an address (source url): its size cannot be bounded"
            for key, value in item.items():
                if key in _TOOL_DATA or (key == "input" and kind in _TOOL_CALL_TYPES):
                    continue
                if key in _TOOL_ANSWERS:
                    if isinstance(value, dict):
                        stack.append(value.get("parts"))
                    continue
                if key in _FETCHED:
                    address = value.get("url") if isinstance(value, dict) else value
                    if isinstance(address, str) and _ADDRESS.match(address):
                        return f"a part the provider fetches from an address ({key}): its size cannot be bounded"
                stack.append(value)
    return ""


def _request_body(request: httpx.Request) -> tuple[str, int, str, dict[str, Any]]:
    """The model a request names, its most output, its body's text, and the
    body."""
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
    return str(body.get("model") or ""), _output_limit(body), text, body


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
    model, limit, text, body = _request_body(request)
    if getattr(cap, "stop", None) is None:
        raise _refuse(cap, "a run with no spend stop sends no model call (--stop-usd is required)", request)
    why = unbounded(body)
    if why:
        raise _refuse(cap, f"{why}: a capped run sends nothing it cannot bound", request)
    if price_name(model) in THINKING_OFF_ONLY and not (isinstance(body, dict) and body.get("enable_thinking") is False):
        raise _refuse(cap, f"{price_name(model)} is priced with its thinking off only: a request that does not "
                           "send enable_thinking=false is never sent", request)
    worst = cap.request_worst(model, len(text), limit)
    if worst is None:
        raise _refuse(cap, f"no price for the model this request names ({price_name(model) or 'none'}): "
                           "a capped run sends nothing it cannot price", request)
    amount = float(worst)
    if getattr(cap, "stopped", False) or not cap.reserve(amount):
        raise _refuse(cap, f"stopped at the spend limit: {cap.said}", request)
    request.extensions[_RESERVED] = True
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
        request = _shaped(request)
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
        request = _shaped(request)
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


class ReadTransport(httpx.BaseTransport):
    """*inner* for a GET or HEAD with no body (a provider's model list):
    it carries no model call and is billed nothing, so it is sent marked,
    unreserved. Anything else is refused: a model call goes through a
    spend transport (``bench_spend_proxy``)."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self.inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method.upper() not in ("GET", "HEAD") or request.content:
            raise SpendRefusedError("only a GET or HEAD with no body goes unreserved", request=request)
        request.extensions[_RESERVED] = True
        return self.inner.handle_request(request)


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


# ── The process's one choke point ───────────────────────────────────────────

_GUARD: dict[str, Any] = {"cap": None, "installed": None, "env": None}


def _loopback(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_model_call(request: httpx.Request) -> bool:
    """Whether *request* is a model call: a POST whose JSON body names a
    model, messages or a prompt."""
    if request.method.upper() != "POST":
        return False
    try:
        body = json.loads(request.content.decode("utf-8", errors="replace") or "null")
    except (ValueError, httpx.RequestNotRead):
        return False
    return isinstance(body, dict) and any(key in body for key in _MODEL_KEYS)


def unreserved_refusal(request: httpx.Request) -> str:
    """Why the process guard refuses *request* ("" to let it go): one that
    no spend transport reserved, to any address but a loopback one, and any
    but a GET or HEAD to a loopback one (a local gateway in front of a paid
    provider takes any path and, the fourth review, any method)."""
    if request.extensions.get(_RESERVED):
        return ""
    if not _loopback(request.url.host):
        return f"a request to {request.url.host} came through no spend transport"
    if request.method.upper() not in ("GET", "HEAD"):
        return f"a {request.method.upper()} to a loopback address came through no spend transport"
    return ""


def _guard_refusal(request: httpx.Request) -> SpendRefusedError | None:
    """The guard's refusal of *request*, counted on the run's cap: a model
    call is a refusal that stops the run; any other (a hub check, telemetry)
    is counted apart in ``refused_other`` and logged, and the run goes on."""
    cap = _GUARD["cap"]
    why = unreserved_refusal(request)
    if not why or cap is None:
        return None
    if is_model_call(request):
        logger.warning("bench spend guard: refused a model call: %s", why)
        return _refuse(cap, why, request)
    logger.warning("bench spend guard: refused a request that is no model call: %s", why)
    if isinstance(getattr(cap, "refused_other", None), int):
        cap.refused_other += 1
    return SpendRefusedError(why, request=request)


def guard_process(cap: Any) -> None:
    """In a capped run: every request the process sends through httpx is
    checked at httpx's own transports (:func:`unreserved_refusal`), whatever
    httpx client sends it and whenever that client was built (another
    library's request is not seen: module doc), and Hugging Face's
    files are read offline (:data:`_OFFLINE`, set when unset). Installed
    once; a later call names the run's cap."""
    import os

    _GUARD["cap"] = cap
    if _GUARD["installed"] is not None:
        return
    sync_send, async_send = httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request

    def handle_request(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        refusal = _guard_refusal(request)
        if refusal is not None:
            raise refusal
        return sync_send(self, request)

    async def handle_async_request(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        refusal = _guard_refusal(request)
        if refusal is not None:
            raise refusal
        return await async_send(self, request)

    httpx.HTTPTransport.handle_request = handle_request  # type: ignore[method-assign]
    httpx.AsyncHTTPTransport.handle_async_request = handle_async_request  # type: ignore[method-assign]
    _GUARD["env"] = {name: os.environ.get(name) for name in _OFFLINE}
    for name in _OFFLINE:
        os.environ.setdefault(name, "1")
    _GUARD["installed"] = (sync_send, async_send)


def unguard_process() -> None:
    """httpx's transports and the offline variables as they were (a test's
    undo)."""
    import os

    held = _GUARD["installed"]
    if held is not None:
        httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request = held  # type: ignore[method-assign]
        for name, value in (_GUARD.get("env") or {}).items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    _GUARD.update(cap=None, installed=None, env=None)


@contextlib.contextmanager
def process_guarded(cap: Any) -> Iterator[None]:
    """:func:`guard_process` for the block, then undone."""
    guard_process(cap)
    try:
        yield
    finally:
        unguard_process()
