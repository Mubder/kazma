"""Loaded at start-up by a benchmark's private Kazma and by the Python
processes it starts that read ``PYTHONPATH`` (``scripts/memory_real_use.py``
puts this folder first on the child's ``PYTHONPATH``). A Python started
with ``-I`` (Kazma's code runner, its document sandbox and worker, its web
fetchers) and a native program (Chromium, git, node) do not load it; none
of them is given the provider's key.

Every request the child's httpx clients send to the run's provider goes to
the parent's spend proxy instead (``scripts/bench_spend_proxy.py``), which
reserves it against the run's stop before sending it on to the provider.
The address Kazma holds stays the provider's own, so the shipped path (what
Kazma sends to that host) is unchanged; the request's origin rides in a
header the proxy checks against the run's own list.

And the process reaches nothing it is not meant to (the reviews of
6287371b4 and c8d3dfc4f, 2 Dec), whatever client it uses (httpx, boto3's
urllib3, aiohttp, urllib, websockets): an audit hook refuses

* every ``socket.connect`` and UDP send (``sendto``, ``sendmsg``) to an
  address that is not loopback;
* a loopback one too, unless its port is the spend proxy's, the private
  install's own (``KAZMA_PORT``) or one a socket of this process is bound
  to (Windows' ``socketpair``, the event loop's own pipe): a relay on this
  machine (a debugging proxy, a LiteLLM gateway) holding a key of its own
  would carry calls the run never counts;
* every name lookup but ``localhost``'s.

On Windows the event loop's own connect and send (IOCP's ``ConnectEx`` and
``WSASendTo``, which raise no audit event) are checked the same way. A
refused connect or send is a ``ConnectionRefusedError``; a refused lookup a
``socket.gaierror``: to the caller, a network that is not there.

Inert unless ``REAL_USE_SPEND_ADDRESS`` and ``REAL_USE_SPEND_ORIGINS`` are
set: the parent sets them in its child's environment alone.
"""

from __future__ import annotations

import ipaddress
import os
import sys
import weakref
from typing import Any

PROXY = os.environ.get("REAL_USE_SPEND_ADDRESS", "")
ORIGINS = frozenset(o for o in os.environ.get("REAL_USE_SPEND_ORIGINS", "").split(",") if o)
#: The header the request's own origin rides in (``bench_spend_proxy``).
ORIGIN_HEADER = "x-real-use-origin"
#: What a refusal says.
REFUSED = "a benchmark's private Kazma reaches nothing but this machine's own ports (bench_spend_child)"


def _port(text: str) -> int | None:
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def _allowed_ports() -> frozenset[int]:
    """The spend proxy's port and the private install's own."""
    from urllib.parse import urlsplit

    ports = set()
    try:
        proxy_port = urlsplit(PROXY).port if PROXY else None
    except ValueError:
        proxy_port = None
    for port in (proxy_port, _port(os.environ.get("KAZMA_PORT", ""))):
        if port:
            ports.add(port)
    return frozenset(ports)


ALLOWED_PORTS = _allowed_ports()
#: Sockets of this process that were bound: a connect to one's port is to
#: this process itself.
_BOUND: weakref.WeakSet = weakref.WeakSet()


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
    """Whether *host* is this machine: a loopback address, or exactly
    ``localhost``. Any other name (``x.localhost`` included, which a raw
    connect would resolve after this check) is not."""
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    name = str(host or "").strip().strip("[]").lower()
    if name == "localhost":
        return True
    try:
        address = ipaddress.ip_address(name.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or bool(mapped is not None and mapped.is_loopback)


def _own_port(port: Any) -> bool:
    """Whether a socket of this process is bound to *port*."""
    for sock in list(_BOUND):
        try:
            if sock.getsockname()[1] == port:
                return True
        except (OSError, IndexError, TypeError, ValueError):
            continue
    return False


def allowed_address(address: Any) -> bool:
    """Whether a socket may reach *address*: an AF_UNIX path, or a loopback
    host at an allowed port (module doc)."""
    if isinstance(address, (str, bytes)):
        return True
    if isinstance(address, tuple) and len(address) >= 2 and loopback_host(address[0]):
        return address[1] in ALLOWED_PORTS or _own_port(address[1])
    return False


def _audit(event: str, args: tuple) -> None:
    if event == "socket.bind":
        if args:
            try:
                _BOUND.add(args[0])
            except TypeError:
                pass
    elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        if len(args) >= 2 and args[1] is not None and not allowed_address(args[1]):
            raise ConnectionRefusedError(REFUSED)
    elif event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"):
        host = args[0] if args else None
        if host is not None and not loopback_host(host):
            import socket

            raise socket.gaierror(socket.EAI_NONAME, REFUSED)


def _fence_iocp() -> None:
    """Windows' event loop connects with ``ConnectEx`` and sends with
    ``WSASendTo``, which raise no audit event: checked here."""
    if os.name != "nt":
        return
    try:
        from asyncio import windows_events
    except ImportError:
        return
    proactor = windows_events.IocpProactor
    connect, sendto = proactor.connect, proactor.sendto

    def checked_connect(self: Any, conn: Any, address: Any) -> Any:
        if not allowed_address(address):
            raise ConnectionRefusedError(REFUSED)
        return connect(self, conn, address)

    def checked_sendto(self: Any, conn: Any, buf: Any, flags: int = 0, addr: Any = None) -> Any:
        if addr is not None and not allowed_address(addr):
            raise ConnectionRefusedError(REFUSED)
        return sendto(self, conn, buf, flags, addr)

    proactor.connect = checked_connect  # type: ignore[method-assign]
    proactor.sendto = checked_sendto  # type: ignore[method-assign]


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
