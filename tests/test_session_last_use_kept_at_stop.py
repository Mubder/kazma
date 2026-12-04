"""A session's last use is kept at the server's stop (4 Dec review, Low).

The session sweep keeps when each session was last used only every six
hours, so after a reload Settings -> My account's list was dated and ordered
by uses up to six hours old: the device used a moment before the reload sat
below one idle all afternoon. The app's stop now keeps every noted use, off
the event loop and inside the stop's budget (section 56, shutdown budget).

The sweep's own step (a use moved by under a minute is not written again)
is the negative control: by it alone, the use is lost at a restart.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "kazma-ui" / "kazma_ui" / "app.py"


@pytest.fixture()
def fresh_seen():
    from kazma_core.security import web_sessions

    web_sessions._seen.clear()
    yield web_sessions
    web_sessions._seen.clear()


def _mint(web_sessions) -> tuple[str, str]:
    sid = web_sessions.create_session(role="admin", actor="login", username="noor", user_id="u-noor")
    return sid, web_sessions.SESSION_KEY_PREFIX + web_sessions._hash(sid)


def _kept_last_use(web_sessions, key: str) -> float | None:
    from kazma_core.config_store import get_config_store

    stored = get_config_store().get(web_sessions.LAST_SEEN_KEY) or {}
    return stored.get(key)


def test_the_stop_keeps_a_use_the_sweep_would_not(fresh_seen) -> None:
    web_sessions = fresh_seen
    _sid, key = _mint(web_sessions)
    first = web_sessions.time.time() + 100
    web_sessions._note_seen(key, first)
    assert web_sessions._keep_last_seen() >= 1
    # Used again 30 s later: under the sweep's step.
    web_sessions._note_seen(key, first + 30)
    assert web_sessions._keep_last_seen() == 0  # negative control: the sweep skips it
    assert _kept_last_use(web_sessions, key) == pytest.approx(first)

    assert web_sessions.keep_last_seen_at_stop() == 1
    assert _kept_last_use(web_sessions, key) == pytest.approx(first + 30)
    web_sessions._seen.clear()  # a restart
    rows = web_sessions.list_sessions(user_id="u-noor")
    assert [r["last_active_at"] for r in rows] == [pytest.approx(first + 30)]


def test_a_failing_store_never_stops_the_stop(fresh_seen, monkeypatch, caplog) -> None:
    import logging

    web_sessions = fresh_seen

    def broken(step_s: float = 60.0) -> int:
        raise OSError("disk gone")

    monkeypatch.setattr(web_sessions, "_keep_last_seen", broken)
    with caplog.at_level(logging.WARNING, logger=web_sessions.logger.name):
        assert web_sessions.keep_last_seen_at_stop() == 0
    assert "last used at the stop" in caplog.text


def test_the_real_app_stop_keeps_the_last_use(fresh_seen) -> None:
    from fastapi.testclient import TestClient
    from kazma_ui.app import create_app

    web_sessions = fresh_seen
    app = create_app()
    client = TestClient(app)
    client.__enter__()
    try:
        _sid, key = _mint(web_sessions)
        when = web_sessions.time.time() + 900
        web_sessions._note_seen(key, when)
    finally:
        client.__exit__(None, None, None)
    assert _kept_last_use(web_sessions, key) == pytest.approx(when)


def _stop_calls_it_off_the_loop(source: str) -> bool:
    """True when the app's stop runs keep_last_seen_at_stop through
    asyncio.to_thread (never on the loop)."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_shutdown_services":
            for call in ast.walk(node):
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "to_thread" and call.args
                        and isinstance(call.args[0], ast.Name)
                        and call.args[0].id == "keep_last_seen_at_stop"):
                    return True
    return False


def test_the_stop_runs_it_off_the_loop() -> None:
    assert _stop_calls_it_off_the_loop(APP.read_text(encoding="utf-8"))


def test_negative_control_a_call_on_the_loop_is_found() -> None:
    planted = ("class A:\n    async def _shutdown_services(self):\n"
               "        keep_last_seen_at_stop()\n")
    assert not _stop_calls_it_off_the_loop(planted)
