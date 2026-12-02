"""Loaded at start-up by a benchmark's private Kazma and by every Python
process it starts (``scripts/memory_real_use.py`` puts this folder first on
the child's ``PYTHONPATH``).

Every request the child's httpx clients send to the run's provider goes to
the parent's spend proxy instead (``scripts/bench_spend_proxy.py``), which
reserves it against the run's stop before sending it on to the provider.
The address Kazma holds stays the provider's own, so the shipped path (what
Kazma sends to that host) is unchanged; the request's origin rides in a
header the proxy checks against the run's own list.

And the child reaches nothing but this machine (the review of 6287371b4,
2 Dec): a request for another origin, or from a client that is not httpx
(Bedrock's boto3, Google's sign-in fallback, urllib, aiohttp, websockets),
would go out unreserved. An audit hook refuses every ``socket.connect`` to
an address that is not loopback and every ``socket.getaddrinfo`` of a name
that is not, and on Windows the event loop's own connect (IOCP's
``ConnectEx``, which raises no audit event) is checked the same way. A
refused connect is a ``ConnectionRefusedError``; a refused lookup a
``socket.gaierror``: to the caller, a network that is not there.

Inert unless ``REAL_USE_SPEND_PROXY`` and ``REAL_USE_SPEND_ORIGINS`` are
set: the parent sets them in its child's environment alone.
"""

from __future__ import annotations

import ipaddress
import os
import sys
from typing import Any

PROXY = os.environ.get("REAL_USE_SPEND_PROXY", "")
ORIGINS = frozenset(o for o in os.environ.get("REAL_USE_SPEND_ORIGINS", "").split(",") if o)
#: The header the request's own origin rides in (``bench_spend_proxy``).
ORIGIN_HEADER = "x-real-use-origin"
#: What a refusal says.
REFUSED = "a benchmark's private Kazma reaches nothing but this machine (bench_spend_child)"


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


def loopback_host(host: Any) -> bool:
    """Whether *host* (a name or an address) is this machine: a loopback
    address, or ``localhost``. Anything else, a name that would resolve to
    loopback included, is not."""
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    name = str(host or "").strip().strip("[]").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or bool(mapped is not None and mapped.is_loopback)


def local_address(address: Any) -> bool:
    """Whether a socket *address* stays on this machine: an AF_UNIX path, or
    a loopback host."""
    if isinstance(address, (str, bytes)):
        return True
    if isinstance(address, tuple) and address:
        return loopback_host(address[0])
    return False


def _audit(event: str, args: tuple) -> None:
    if event == "socket.connect":
        if len(args) >= 2 and not local_address(args[1]):
            raise ConnectionRefusedError(REFUSED)
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"):
        host = args[0] if args else None
        if host is not None and not loopback_host(host):
            import socket

            raise socket.gaierror(socket.EAI_NONAME, REFUSED)


def _fence_iocp() -> None:
    """Windows' event loop connects with ``ConnectEx``, which raises no
    audit event: its connect is checked here."""
    if os.name != "nt":
        return
    try:
        from asyncio import windows_events
    except ImportError:
        return
    connect = windows_events.IocpProactor.connect

    def checked(self: Any, conn: Any, address: Any) -> Any:
        if not local_address(address):
            raise ConnectionRefusedError(REFUSED)
        return connect(self, conn, address)

    windows_events.IocpProactor.connect = checked  # type: ignore[method-assign]


def _install() -> None:
    if not PROXY or not ORIGINS:
        return
    sys.addaudithook(_audit)
    _fence_iocp()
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
