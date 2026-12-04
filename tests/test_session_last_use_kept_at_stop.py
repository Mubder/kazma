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


def _not_an_outage() -> BaseException:
    """A Postgres error that is not an outage (the settings store passes
    those through as they are): a constraint the save broke."""
    psycopg = pytest.importorskip("psycopg")
    return psycopg.errors.UniqueViolation("duplicate key value")


@pytest.mark.parametrize(("step", "error"), [
    ("last_use", "postgres"),
    ("last_use", "key"),
    ("door_report", "postgres"),
    ("door_report", "key"),
])
def test_an_unexpected_error_in_a_save_never_skips_the_later_steps(fresh_seen, monkeypatch, step, error) -> None:
    """The saves at the stop (the sessions' last use, the database doors'
    report) raise an error their old catch did not name: it is said, and the
    steps after them -- the chat apps, the bus, the alert loop's release --
    still run (4 Dec review: an escaped error skipped them)."""
    import logging

    from fastapi.testclient import TestClient
    from kazma_core.db import space_doors
    from kazma_core.observability import ops_alerts
    from kazma_ui.app import create_app

    raised = _not_an_outage() if error == "postgres" else KeyError("web_session_seen")

    def boom(*_args, **_kwargs):
        raise raised

    if step == "last_use":
        monkeypatch.setattr(fresh_seen, "_keep_last_seen", boom)
    else:
        monkeypatch.setattr(space_doors, "flush", boom)
    released: list[object] = []
    real_bind = ops_alerts.bind_server_loop

    def bind(loop):
        if loop is None:
            released.append(loop)
        return real_bind(loop)

    monkeypatch.setattr(ops_alerts, "bind_server_loop", bind)
    warnings: list[logging.LogRecord] = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = warnings.append
    logging.getLogger().addHandler(handler)
    try:
        app = create_app()
        client = TestClient(app)
        client.__enter__()
        client.__exit__(None, None, None)  # an escaped error would raise here
    finally:
        logging.getLogger().removeHandler(handler)
    assert released == [None]
    said = "last used at the stop" if step == "last_use" else "door report could not be kept"
    assert any(said in r.getMessage() for r in warnings), [r.getMessage() for r in warnings]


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


def _stop_uses_wait_for(source: str) -> bool:
    """True when the app's stop bounds anything with asyncio.wait_for, which
    cancels and then awaits its inner awaitable (the file's own rule:
    asyncio.wait on a task)."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_shutdown_services":
            for call in ast.walk(node):
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "wait_for"):
                    return True
    return False


def test_the_stop_bounds_with_asyncio_wait_never_wait_for() -> None:
    assert not _stop_uses_wait_for(APP.read_text(encoding="utf-8"))


def test_negative_control_a_wait_for_in_the_stop_is_found() -> None:
    planted = ("class A:\n    async def _shutdown_services(self):\n"
               "        await asyncio.wait_for(asyncio.to_thread(keep_last_seen_at_stop), timeout=5)\n")
    assert _stop_uses_wait_for(planted)
