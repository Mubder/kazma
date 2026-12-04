"""Settings -> My account's session list: this device first, then the most
recently used, each with its browser and system (2026-12-04, the owner).

The list was ordered by when each session began and said only how it was
signed in and when: a session used a minute ago on another phone sat below
one opened last week and never used again, and nothing said which device a
row was. Each session now carries the browser and system it signed in from
(two codes from a fixed list, never the ``User-Agent`` text) and when it was
last used, kept across a restart without ever writing into a session's own
record (a write there racing a sign-out could bring it back).

Gate: every sign-in route that mints a session passes the device, read from
the real source; a planted call without it is the negative control.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

EDGE_WINDOWS = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0")
CHROME_ANDROID = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0.0.0 Mobile Safari/537.36")
SAFARI_IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
                 "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1")
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
CHROME_MAC = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")


@pytest.mark.parametrize(("agent", "browser", "system"), [
    (EDGE_WINDOWS, "edge", "windows"),
    (CHROME_ANDROID, "chrome", "android"),
    (SAFARI_IPHONE, "safari", "ios"),
    (FIREFOX_LINUX, "firefox", "linux"),
    (CHROME_MAC, "chrome", "macos"),
    ("curl/8.4.0", "", ""),
    ("", "", ""),
    (None, "", ""),
])
def test_the_device_is_named_from_the_agent(agent, browser, system) -> None:
    from kazma_core.security.session_device import device_of

    assert device_of(agent) == {"browser": browser, "os": system}


def test_a_long_agent_is_read_only_to_its_bound() -> None:
    from kazma_core.security.session_device import device_of

    assert device_of("x" * 100_000 + " Firefox/133.0") == {"browser": "", "os": ""}


def _mint(device=None, **kw) -> str:
    from kazma_core.security.web_sessions import create_session

    return create_session(role="admin", actor="login", username="noor", user_id="u-noor", device=device, **kw)


def _key(sid: str) -> str:
    from kazma_core.security.web_sessions import SESSION_KEY_PREFIX, _hash

    return SESSION_KEY_PREFIX + _hash(sid)


@pytest.fixture()
def fresh_seen():
    from kazma_core.security import web_sessions

    web_sessions._seen.clear()
    yield web_sessions
    web_sessions._seen.clear()


def test_only_known_codes_are_kept_never_the_text(fresh_seen) -> None:
    from kazma_core.config_store import get_config_store

    known = _mint({"browser": "edge", "os": "windows"})
    planted = _mint({"browser": "<img src=x onerror=1>", "os": "Windows NT 10.0"})
    assert get_config_store().get(_key(known))["browser"] == "edge"
    stored = get_config_store().get(_key(planted))
    assert "browser" not in stored and "os" not in stored


def test_this_device_first_then_the_most_recently_used(fresh_seen) -> None:
    web_sessions = fresh_seen
    old_but_used = _mint({"browser": "safari", "os": "ios"})
    newer_idle = _mint({"browser": "firefox", "os": "linux"})
    here = _mint({"browser": "edge", "os": "windows"})
    started = {sid: web_sessions.get_session_payload(sid)["created_at"] for sid in (old_but_used, newer_idle, here)}
    web_sessions._seen.clear()
    # The phone was used after the others began; the Linux one never again.
    web_sessions._note_seen(_key(old_but_used), started[here] + 300)
    web_sessions._note_seen(_key(newer_idle), started[newer_idle])

    rows = web_sessions.list_sessions(user_id="u-noor", current=here)
    assert [r["current"] for r in rows] == [True, False, False]
    assert [(r["browser"], r["os"]) for r in rows] == [("edge", "windows"), ("safari", "ios"), ("firefox", "linux")]
    assert rows[1]["last_active_at"] == pytest.approx(started[here] + 300)
    # No use known: the session's start.
    assert rows[0]["last_active_at"] == pytest.approx(started[here])


def test_negative_control_by_start_alone_the_used_phone_sits_last(fresh_seen) -> None:
    """The old order (by start, newest first) puts the session used a
    moment ago below one never used again: what the owner saw."""
    web_sessions = fresh_seen
    old_but_used = _mint({"browser": "safari", "os": "ios"})
    _mint({"browser": "firefox", "os": "linux"})
    web_sessions._note_seen(_key(old_but_used), web_sessions.time.time() + 300)
    rows = web_sessions.list_sessions(user_id="u-noor")
    by_start = sorted(rows, key=lambda r: r["started_at"], reverse=True)
    assert by_start[0]["browser"] == "firefox"
    assert rows[0]["browser"] == "safari"


def test_a_use_is_kept_across_a_restart_and_never_brings_a_session_back(fresh_seen) -> None:
    from kazma_core.config_store import get_config_store

    web_sessions = fresh_seen
    kept, ended = _mint({"browser": "chrome", "os": "android"}), _mint()
    when = web_sessions.time.time() + 600
    web_sessions._note_seen(_key(kept), when)
    web_sessions._note_seen(_key(ended), when)
    web_sessions.revoke_session(ended)

    assert web_sessions._keep_last_seen() >= 1
    stored = get_config_store().get(web_sessions.LAST_SEEN_KEY)
    assert stored == {_key(kept): pytest.approx(when)}
    # The ended session's record stays gone.
    assert get_config_store().get(_key(ended)) is None
    assert not web_sessions.validate_session(ended)

    web_sessions._seen.clear()  # a restart: this process noted nothing
    rows = web_sessions.list_sessions(user_id="u-noor")
    assert [r["last_active_at"] for r in rows] == [pytest.approx(when)]
    # Nothing new: no write.
    assert web_sessions._keep_last_seen() == 0


def test_the_route_answers_the_new_fields(fresh_seen, tmp_path) -> None:
    from unittest.mock import MagicMock

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient
    from kazma_core.config_store import get_config_store
    from kazma_core.security import platform_rbac
    from kazma_core.security.web_sessions import SESSION_COOKIE, create_session
    from kazma_ui.settings import create_settings_router

    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "settings.html").write_text("ok")
    app = FastAPI()
    app.include_router(create_settings_router(MagicMock(), get_config_store(),
                                              Jinja2Templates(directory=str(tmp_path / "templates"))))
    user = platform_rbac.create_local_user("samira", "a-long-password-1", role="admin")
    other = create_session(role="admin", actor="login", username=user.username, user_id=user.user_id,
                           device={"browser": "firefox", "os": "linux"})
    here = create_session(role="admin", actor="login", username=user.username, user_id=user.user_id,
                          device={"browser": "edge", "os": "windows"})
    fresh_seen._note_seen(_key(other), fresh_seen.time.time() + 60)
    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, here)
    rows = client.get("/api/settings/account/sessions").json()
    assert [(r["browser"], r["current"]) for r in rows] == [("edge", True), ("firefox", False)]
    assert all({"last_active_at", "started_at", "os", "via", "platform"} <= set(r) for r in rows)


# ── Gate: every sign-in that mints a session names its device ─────────────

_MINTERS = ("kazma-ui/kazma_ui",)


def _create_session_calls(source: str) -> list[tuple[int, bool]]:
    """(line, passes device=) for every call of web_sessions' create_session
    in *source*: a direct call or one handed to ``to_thread``."""
    tree = ast.parse(source)
    imported = False
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("web_sessions"):
            imported = imported or any(a.name == "create_session" for a in node.names)
    if not imported:
        return []
    found: list[tuple[int, bool]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        named = isinstance(node.func, ast.Name) and node.func.id == "create_session"
        handed = any(isinstance(a, ast.Name) and a.id == "create_session" for a in node.args)
        if named or handed:
            found.append((node.lineno, any(k.arg == "device" for k in node.keywords)))
    return sorted(found)


def _ui_sources() -> list[Path]:
    import subprocess

    listed = subprocess.run(["git", "ls-files", "--", *_MINTERS], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    return [ROOT / p for p in listed if p.endswith(".py") and "_tests" not in p]


def test_every_sign_in_that_mints_a_session_names_its_device() -> None:
    calls = {}
    missing = []
    for path in _ui_sources():
        for line, has_device in _create_session_calls(path.read_text(encoding="utf-8")):
            calls[f"{path.relative_to(ROOT).as_posix()}:{line}"] = has_device
            if not has_device:
                missing.append(f"{path.relative_to(ROOT).as_posix()}:{line}")
    # The three sign-ins: the password, single sign-on, the auto-login.
    assert len(calls) >= 3, calls
    assert missing == [], missing


def test_negative_control_a_planted_mint_without_the_device_is_found() -> None:
    planted = ("from kazma_core.security.web_sessions import create_session\n"
               "async def f(request):\n"
               "    return await to_thread(create_session, actor='login', role='admin')\n"
               "def g(request):\n"
               "    return create_session(actor='x', role='admin', device={})\n")
    assert _create_session_calls(planted) == [(3, False), (5, True)]
