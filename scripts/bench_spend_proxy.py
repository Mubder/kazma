"""A loopback proxy that puts a child process's model calls under the run's
spend cap.

``scripts/memory_real_use.py`` drives a private Kazma in a child process.
The review of c3f3e24ec (2 Dec) found its cap reading the child's ledger
afterwards: a ledger missing or unreadable read as $0, the ledger is
best-effort (a write that fails is swallowed, it can be switched off, an
error row carries no tokens though the call was billed, a resend after a
cut-off answer is billed and not counted), and every call in flight passed
the stop. Now the child's provider calls come here first
(``scripts/bench_spend_child/sitecustomize.py`` sends them) and go on to the
provider through a :class:`bench_spend.SpendTransport`: each request is
reserved against the run's stop before it is sent, and settled to its own
usage, retries and errors included. Past the stop it is never sent: the
child gets a 402.

Only the run's own origins are reached (the parent names them; a request's
origin header is checked against them). A GET or HEAD with no body (a
model list) goes unreserved (:class:`bench_spend.ReadTransport`); any other
request that is no model call is refused here (403) and counted apart.
"""

from __future__ import annotations

import http.server
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

import bench_spend
import httpx

logger = logging.getLogger(__name__)

#: The folder the child's start-up hook is in (first on its PYTHONPATH).
HOOK = Path(__file__).resolve().parent / "bench_spend_child"
#: The header a request's own origin rides in (the hook's ``ORIGIN_HEADER``).
ORIGIN_HEADER = "x-real-use-origin"
#: What the child gets for a request past the run's stop.
REFUSED_STATUS = 402
#: Headers that belong to one connection, never passed on.
_HOP = frozenset({"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
                  "trailers", "transfer-encoding", "upgrade", "host", "content-length", ORIGIN_HEADER,
                  "accept-encoding"})


def origin_of(url: str) -> str:
    """``scheme://host[:port]`` of *url* (no port when it is the scheme's own)."""
    parsed = httpx.URL(url)
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{parsed.host}{port}"


class SpendShare:
    """The child's share of the run's cap: every request reserves and
    settles on *cap* (the run's one stop), and what the child's requests
    cost is counted here too, for the ledger's cross-check. Thread-safe."""

    def __init__(self, cap: Any) -> None:
        self.cap = cap
        self.usd = 0.0
        #: Requests reserved and settled (one call's resends are several).
        self.requests = 0
        #: Requests the child sent that were answered without being sent on
        #: (a refusal: the stop, an origin, no model call): the child's
        #: ledger may hold an error row for each (the review of 6287371b4).
        self.unsent = 0
        self._lock = threading.Lock()

    @property
    def stop(self) -> float | None:
        return self.cap.stop

    @property
    def stopped(self) -> bool:
        return bool(self.cap.stopped)

    @property
    def said(self) -> str:
        return str(self.cap.said)

    @property
    def refused(self) -> int:
        return int(self.cap.refused)

    @refused.setter
    def refused(self, value: int) -> None:
        self.cap.refused = value

    def request_worst(self, model: str, chars: int, max_tokens: int) -> float | None:
        return self.cap.request_worst(model, chars, max_tokens)

    def reserve(self, amount: float) -> bool:
        return bool(self.cap.reserve(amount))

    def settle_request(self, amount: float, model: str, usage: dict[str, Any] | None, *,
                       billed_unknown: bool) -> None:
        if usage:
            cost = self.cap.cost(model, usage)[0]
        else:
            cost = amount if billed_unknown else 0.0
        with self._lock:
            self.usd += cost
            self.requests += 1
        self.cap.settle_request(amount, model, usage, billed_unknown=billed_unknown)


def fence_refusals(folder: Path) -> dict[str, int]:
    """What the child's fence refused (``bench_spend_child``), counted by
    kind, place and port (``connect:loopback:8088``, ``lookup``): none when
    the folder holds no count."""
    counts: dict[str, int] = {}
    if not folder.is_dir():
        return counts
    for path in sorted(folder.glob("refusals-*.txt")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            key = line.strip()
            if key:
                counts[key] = counts.get(key, 0) + 1
    return counts


def _read_body(handler: http.server.BaseHTTPRequestHandler) -> bytes:
    if "chunked" in (handler.headers.get("transfer-encoding") or "").lower():
        parts = []
        while True:
            size = int(handler.rfile.readline().split(b";", 1)[0].strip() or b"0", 16)
            if size == 0:
                handler.rfile.readline()
                return b"".join(parts)
            parts.append(handler.rfile.read(size))
            handler.rfile.readline()
    length = int(handler.headers.get("content-length") or 0)
    return handler.rfile.read(length) if length > 0 else b""


class SpendProxy:
    """The proxy (module doc), on a free loopback port while open."""

    def __init__(self, origins: list[str], share: SpendShare, *, timeout_s: float = 600.0) -> None:
        self.origins = frozenset(origin_of(o) for o in origins if o)
        self.share = share
        #: Requests this proxy refused itself (an origin not the run's, a
        #: request that is no model call): never sent.
        self.refused = 0
        #: Model calls sent on to the provider.
        self.forwarded = 0
        self._lock = threading.Lock()
        self.client = httpx.Client(transport=bench_spend.SpendTransport(httpx.HTTPTransport(), share),
                                   timeout=httpx.Timeout(timeout_s, connect=10.0), follow_redirects=False,
                                   trust_env=False)
        self.reader = httpx.Client(transport=bench_spend.ReadTransport(httpx.HTTPTransport()),
                                   timeout=httpx.Timeout(60.0, connect=10.0), follow_redirects=False,
                                   trust_env=False)
        proxy = self

        class Handler(http.server.BaseHTTPRequestHandler):
            # One answer a connection, its end the body's end: a streamed
            # answer is passed on as it comes.
            protocol_version = "HTTP/1.0"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the base's name
                return

            def _any(self) -> None:
                proxy.forward(self)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _any  # noqa: N815

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread: threading.Thread | None = None

    def __enter__(self) -> SpendProxy:
        self._thread = threading.Thread(target=self.server.serve_forever, name="bench-spend-proxy", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if self._thread is not None:
            self.server.shutdown()
            self._thread.join(timeout=10)
            self._thread = None
        self.server.server_close()
        self.client.close()
        self.reader.close()

    def child_env(self, env: dict[str, str]) -> dict[str, str]:
        """*env* with the start-up hook first on its path and this proxy
        named: what the child is started with."""
        # A proxy of this machine's (HTTP_PROXY and its kin) would be picked
        # by the child's client from the provider's address before the hook
        # sends it here, the key with it (the review of 6287371b4): none.
        # And none read from elsewhere: with no proxy variable, urllib (and
        # requests, urllib3, boto3) reads Windows' registry proxy, a relay on
        # this machine (the review of c8d3dfc4f). NO_PROXY=* reads as set.
        out = {k: v for k, v in env.items() if not k.upper().endswith("_PROXY")}
        out["NO_PROXY"] = out["no_proxy"] = "*"
        held = out.get("PYTHONPATH", "")
        out["PYTHONPATH"] = str(HOOK) + (os.pathsep + held if held else "")
        out["REAL_USE_SPEND_ADDRESS"] = self.url
        out["REAL_USE_SPEND_ORIGINS"] = ",".join(sorted(self.origins))
        return out

    def _refuse(self, handler: http.server.BaseHTTPRequestHandler, status: int, why: str, *,
                counted: bool = True, sent_on: bool = False) -> None:
        if counted:
            with self._lock:
                self.refused += 1
        if not sent_on:
            with self.share._lock:  # noqa: SLF001 - the share's own count, under its lock
                self.share.unsent += 1
        logger.warning("bench spend proxy: %d for %s %s: %s", status, handler.command,
                       handler.path.split("?", 1)[0], why)
        body = json.dumps({"error": {"message": why, "type": "bench_spend_refused"}}).encode("utf-8")
        try:
            handler.send_response_only(status)
            handler.send_header("Content-Type", "application/json")
            handler.send_header("Content-Length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)
        except OSError:
            pass

    def forward(self, handler: http.server.BaseHTTPRequestHandler) -> None:
        """Send one request of the child's on, under the cap."""
        origin = handler.headers.get(ORIGIN_HEADER, "")
        if origin not in self.origins:
            self._refuse(handler, 403, "an origin this run does not send to")
            return
        # The path is a path: ``@host/...`` after the origin would name
        # another host (the review of 6287371b4).
        if not handler.path.startswith("/") or handler.path.startswith("//"):
            self._refuse(handler, 403, "a request path that is not a path")
            return
        body = _read_body(handler)
        method = handler.command.upper()
        headers = [(k, v) for k, v in handler.headers.items() if k.lower() not in _HOP]
        headers.append(("accept-encoding", "identity"))
        reading = method in ("GET", "HEAD") and not body
        client = self.reader if reading else self.client
        request = client.build_request(method, origin + handler.path, headers=headers, content=body)
        if origin_of(str(request.url)) != origin:
            self._refuse(handler, 403, "a request that would leave the run's origin")
            return
        if not reading and not bench_spend.is_model_call(request):
            self._refuse(handler, 403, "a request with a body that is no model call")
            return
        try:
            response = client.send(request, stream=True)
        except bench_spend.SpendRefusedError:
            self._refuse(handler, REFUSED_STATUS, "the benchmark run's spend stop", counted=False)
            return
        except httpx.HTTPError as exc:
            # Settled by the spend transport (charged when it may have been
            # billed): counted on the share as a request already.
            self._refuse(handler, 502, f"the provider could not be reached ({type(exc).__name__})", counted=False,
                         sent_on=True)
            return
        if not reading:
            with self._lock:
                self.forwarded += 1
        try:
            handler.send_response_only(response.status_code)
            for name, value in response.headers.multi_items():
                if name.lower() not in _HOP:
                    handler.send_header(name, value)
            handler.end_headers()
            if method != "HEAD":
                for chunk in response.iter_raw():
                    handler.wfile.write(chunk)
                    handler.wfile.flush()
        except OSError:
            # The child went away mid-answer (the cap killed it): the
            # request settles as it closes.
            logger.warning("bench spend proxy: the child left before its answer was passed on")
        finally:
            response.close()
