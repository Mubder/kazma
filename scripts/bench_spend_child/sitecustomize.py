"""Loaded at start-up by a benchmark's private Kazma and by every Python
process it starts (``scripts/memory_real_use.py`` puts this folder first on
the child's ``PYTHONPATH``).

Every request the child's httpx clients send to the run's provider goes to
the parent's spend proxy instead (``scripts/bench_spend_proxy.py``), which
reserves it against the run's stop before sending it on to the provider.
The address Kazma holds stays the provider's own, so the shipped path (what
Kazma sends to that host) is unchanged; the request's origin rides in a
header the proxy checks against the run's own list.

Inert unless ``REAL_USE_SPEND_PROXY`` and ``REAL_USE_SPEND_ORIGINS`` are
set: the parent sets them in its child's environment alone.
"""

from __future__ import annotations

import os
from typing import Any

PROXY = os.environ.get("REAL_USE_SPEND_PROXY", "")
ORIGINS = frozenset(o for o in os.environ.get("REAL_USE_SPEND_ORIGINS", "").split(",") if o)
#: The header the request's own origin rides in (``bench_spend_proxy``).
ORIGIN_HEADER = "x-real-use-origin"


def origin_of(url: Any) -> str:
    """``scheme://host[:port]`` of an ``httpx.URL`` (no port when it is the
    scheme's own)."""
    port = f":{url.port}" if url.port else ""
    return f"{url.scheme}://{url.host}{port}"


def rewrite(request: Any) -> Any:
    """*request* sent to the spend proxy when it is for one of the run's
    origins; any other request as it was built."""
    if not PROXY or not ORIGINS:
        return request
    origin = origin_of(request.url)
    if origin not in ORIGINS:
        return request
    import httpx

    proxy = httpx.URL(PROXY)
    url = request.url.copy_with(scheme=proxy.scheme, host=proxy.host, port=proxy.port)
    headers = request.headers.copy()
    headers[ORIGIN_HEADER] = origin
    headers["host"] = f"{proxy.host}:{proxy.port}"
    return httpx.Request(request.method, url, headers=headers, stream=request.stream,
                         extensions=request.extensions)


def _install() -> None:
    if not PROXY or not ORIGINS:
        return
    try:
        import httpx
    except ImportError:
        return
    sync_send = httpx.HTTPTransport.handle_request
    async_send = httpx.AsyncHTTPTransport.handle_async_request

    def handle_request(self: Any, request: Any) -> Any:
        return sync_send(self, rewrite(request))

    async def handle_async_request(self: Any, request: Any) -> Any:
        return await async_send(self, rewrite(request))

    httpx.HTTPTransport.handle_request = handle_request  # type: ignore[method-assign]
    httpx.AsyncHTTPTransport.handle_async_request = handle_async_request  # type: ignore[method-assign]


_install()
