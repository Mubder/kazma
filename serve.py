#!/usr/bin/env python3
"""Kazma serve script - starts the WebUI server."""

from __future__ import annotations

import faulthandler
import os
import secrets
import sys
import traceback

# A native crash (an access violation in a C extension) ends the process
# with no Python traceback. faulthandler writes every thread's stack to
# stderr first -- and the guard keeps this server's stderr
# (.kazma/server.stderr.log), so an exit is never silent again.
faulthandler.enable()

# Can override the app factory via environment variable
app_factory = "kazma_ui.app:create_app"

_KNOWN_BAD_SECRET = "kazma-local-dev-secret"
_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})


def _is_loopback(host: str) -> bool:
    return host.strip().lower() in _LOOPBACK


def _port() -> int:
    """The listen port: ``KAZMA_PORT`` (after .env), else 9090.

    The docs and .env.example named KAZMA_PORT as the port, and this launcher
    -- the one the guard runs -- bound 9090 whatever it said (roadmap theme 2,
    2026-11: the reload drill could not run a second server beside a live one).
    """
    from kazma_core.server_port import DEFAULT_PORT

    raw = (os.environ.get("KAZMA_PORT") or "").strip() or str(DEFAULT_PORT)
    try:
        port = int(raw)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        print(f"\n  KAZMA_PORT={raw!r} is not a port (1-65535).\n", file=sys.stderr)
        sys.exit(2)
    return port


def _bootstrap_bind_and_secret() -> str:
    """Resolve host + secret. Never invent a well-known default secret."""
    # .env first, so it decides the bind host, the secret, the exposure check
    # and trusted proxies — the same as `kazma serve` and `kazma-web`. This
    # launcher (the one kazma_guard runs) used to read KAZMA_HOST before any
    # .env was loaded, so a KAZMA_HOST line there was silently ignored while
    # docs/docs/ops/wsl-fixed-access.md told operators to put it there; the
    # rest only saw .env because importing kazma_core ran a package-relative
    # load_dotenv() (audit 2026-09-22).
    from kazma_core.env_files import load_env_files

    load_env_files()
    from kazma_ui.database_reach import stop_without_the_database

    stop_without_the_database("serve")
    host = os.environ.get("KAZMA_HOST", "127.0.0.1").strip() or "127.0.0.1"
    existing = (os.environ.get("KAZMA_SECRET") or "").strip()

    if existing == _KNOWN_BAD_SECRET:
        print(
            "\n  [SECURITY] KAZMA_SECRET is the old hardcoded default — "
            "refusing to start. Unset it or set a strong random secret.\n",
            file=sys.stderr,
        )
        sys.exit(1)

    if not existing:
        if not _is_loopback(host):
            print(
                "\n  [SECURITY] Non-loopback bind requires KAZMA_SECRET.\n"
                "  Set a strong secret, or bind loopback: KAZMA_HOST=127.0.0.1\n",
                file=sys.stderr,
            )
            sys.exit(1)
        generated = secrets.token_urlsafe(32)
        os.environ["KAZMA_SECRET"] = generated
        print("\n  [SECURITY] Generated KAZMA_SECRET for this process (not persisted):")
        print(f"    {generated}")
        print("  Pin it with:  export KAZMA_SECRET='…'  (or put it in .env)\n")

    # The secret check above asks "is there a secret?"; kazma_ui.auth asks
    # "is this labelled production?". Neither asks "are you exposed?", so an
    # auth kill switch plus a non-loopback bind used to start cleanly with a
    # perfectly good secret and serve every /api endpoint to the network.
    from kazma_core.security.boot_guard import check_exposure_posture, note_launcher_checked

    _ok, _msg = check_exposure_posture(host)
    if _msg:
        print(_msg, file=sys.stdout if _ok else sys.stderr)
    if not _ok:
        sys.exit(1)
    # create_app() (built by uvicorn's factory call below) asks whether a
    # launcher checked the bind; this one did.
    note_launcher_checked(host)

    return host


def _note_proxies() -> None:
    """Say which peers may speak for a client via forwarded headers.

    ``KAZMA_TRUSTED_PROXIES`` is the single source of truth (audit F-01), and
    the APP applies it (``kazma_ui.proxy_headers``), not uvicorn: uvicorn
    replaced the client address before the app could see the TCP peer, and
    the undeclared-proxy check then flagged Cloudflare Tunnel's own visitors
    on every boot. So uvicorn is always started with ``proxy_headers=False``.
    """
    proxies = [
        h.strip()
        for h in (os.environ.get("KAZMA_TRUSTED_PROXIES") or "").split(",")
        if h.strip()
    ]
    if proxies:
        print(f"  [proxy] trusting forwarded headers from: {', '.join(proxies)}")


host = _bootstrap_bind_and_secret()
port = _port()

try:
    # The stop ends in Python and within its budget (roadmap theme 2): the
    # stop signals come back as KeyboardInterrupt, and a deadline is armed
    # when the stop begins. See kazma_core.process_exit.
    from kazma_core.process_exit import prepare_server_exit

    prepare_server_exit()

    # A Windows shutdown reaches the server in time through the
    # KazmaEngineShutdown service's pipe (kazma_core.shutdown_notice): the
    # guard is ended with the other scheduled tasks when it begins.
    from kazma_core.shutdown_notice import start as listen_for_windows_shutdown

    listen_for_windows_shutdown()

    # In-process uvicorn so Windows gets SelectorEventLoop via
    # uvicorn_loop_factory. `python -m uvicorn` (the old subprocess path)
    # hardcodes ProactorEventLoop on Windows in 0.36+, which makes
    # AsyncPostgresSaver fail and silently fall back to SQLite.
    from kazma_core.eventloop import set_windows_selector_policy, uvicorn_loop_factory
    from kazma_core.shutdown import uvicorn_graceful_s

    set_windows_selector_policy()

    import uvicorn

    _note_proxies()

    loop_factory = uvicorn_loop_factory()
    config_kwargs: dict = {
        "app": app_factory,
        "factory": True,
        "host": host,
        "port": port,
        # The app applies forwarded headers itself (see _note_proxies).
        "proxy_headers": False,
        "server_header": False,
        "ws_ping_interval": 20.0,
        "ws_ping_timeout": 20.0,
        # Part of the one stop budget the guard hands down (FA-261): streams
        # close on the shutdown flag at once now, so this is a cap, not a wait.
        "timeout_graceful_shutdown": uvicorn_graceful_s(),
    }
    if loop_factory is not None:
        config_kwargs["loop"] = loop_factory

    print(f"Open http://127.0.0.1:{port} in your browser (bound host={host})")
    print("Press Ctrl+C to stop\n")
    uvicorn.run(**config_kwargs)

except KeyboardInterrupt:
    print("\nShutting down server...")
except ImportError:
    print("❌ Error: uvicorn not found", file=sys.stderr)
    print("Install with: pip install uvicorn[standard]", file=sys.stderr)
    sys.exit(1)
except Exception:
    # The whole traceback, on stderr. It printed only the message, to
    # stdout, which nothing kept: the guard logged "process exited (code 1)"
    # on 2026-09-25 and there was no way to tell why.
    print("❌ Kazma stopped on an error:", file=sys.stderr)
    traceback.print_exc()
    # Now, without joining threads: sys.exit waited on aiosqlite and anyio
    # threads that never finish once the loop is gone, and the server stayed
    # up and silent until the guard killed it (FA-138).
    from kazma_core.process_exit import exit_after_fatal_error

    exit_after_fatal_error(1)

# The app's shutdown has run (uvicorn returned, or the stop came back as
# KeyboardInterrupt): leave without joining threads -- interpreter exit
# waited on an executor thread holding a worker process, and the guard
# killed a graceful reload (roadmap theme 2).
from kazma_core.process_exit import exit_after_shutdown  # noqa: E402

exit_after_shutdown(0)
