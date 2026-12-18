"""Kazma Watch that cannot be read is named on the Dashboard (18 Dec 2026).

Paired with Kazma Watch (``deploy/observer``) and its summary could not be
read -- it did not answer, it refused, or the pairing file is there and
cannot be used -- the Dashboard's open problems showed nothing from it, as if
it had no open incident: ``_observer`` read a failed summary as "none". It is
named unread now, like every other source, on the page (``GET /api/problems``,
``problems_panel.js``, both languages) and in the daily digest; an install
not paired is unchanged.

The Dashboard asks every 30 s, and every read logged a warning for each
unread source: an outage wrote a line a poll (``tests/test_quiet_logs.py``:
no routine line more than 30 times an hour). A source is said when it stops
being readable and when it reads again, each source on its own account.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import types
from pathlib import Path
from typing import Any

import pytest

from kazma_core.observability import daily_digest
from kazma_core.observability import open_problems as op
from kazma_core.observability import outside_watch
from kazma_core.spaces import scope
from tests.test_quiet_logs import PER_HOUR

ROOT = Path(__file__).resolve().parents[1]
PANEL = ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "problems_panel.js"
#: An hour of the Dashboard's polls (one every 30 s).
POLLS_AN_HOUR = 120
HEALTHY = {"condition": "up", "up_7d_pct": 99.9,
           "incidents_7d": [{"id": "i1", "title": "Tunnel down", "started_at": 120, "ended_at": None}]}


class _Watch:
    """Kazma Watch behind a stand-in client (nothing leaves the test): what
    it answers -- an exception, or ``(status, JSON)`` -- and how often it
    was asked."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.answer: Any = TimeoutError("timed out")
        self.asked = 0

    def pair(self) -> None:
        self.path.write_text(json.dumps({"v": 1, "install": "0123456789abcdef", "key": "k" * 43,
                                         "url": "https://observer.invalid"}), encoding="utf-8")

    def __enter__(self) -> _Watch:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def get(self, url: str, headers: dict | None = None) -> Any:
        self.asked += 1
        if isinstance(self.answer, BaseException):
            raise self.answer
        status, body = self.answer
        return types.SimpleNamespace(status_code=status, json=lambda: body)


@pytest.fixture
def watch(tmp_path, monkeypatch) -> _Watch:
    stand_in = _Watch(tmp_path / "observer.key")
    monkeypatch.setattr(scope, "_enforced", False)
    monkeypatch.setattr(op, "_seen", lambda: {})
    monkeypatch.setattr(op, "_unread_said", {})
    monkeypatch.setattr(op, "_untimed_said", {})
    monkeypatch.setattr(outside_watch, "_pairing_path", lambda: stand_in.path)
    monkeypatch.setattr(outside_watch, "_guard_view", lambda: None)
    monkeypatch.setattr(outside_watch, "_cache", {"at": 0.0, "key": None, "value": None})
    monkeypatch.setattr(outside_watch, "httpx",
                        types.SimpleNamespace(Client=lambda **kw: stand_in, HTTPError=OSError))
    return stand_in


def _local(title: str = "Local problem", since: Any = 100.0):
    def _requirements(language: str) -> list[op.Problem]:
        return [op.Problem(op._pid("requirements", title), "requirements", title, "", since)]
    return _requirements


def _incidents(state: dict[str, bool]):
    def _incidents(language: str) -> list[op.Problem]:
        if state["down"]:
            raise OSError("the incident store is away")
        return []
    return _incidents


def _observer_before(language: str) -> list[op.Problem]:
    """``_observer`` before this fix: the negative control (§28)."""
    observer = (outside_watch.outside_status().get("observer") or {})
    if not observer.get("ok"):
        return []
    return op._observer_problems(observer)


_observer_before.__name__ = "_observer"


def _dashboard(monkeypatch, sources) -> dict:
    """``GET /api/problems`` with *sources*: the page's own read and JSON."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kazma_ui.problems_api import create_problems_router

    monkeypatch.setattr(op, "_SOURCES", sources)
    app = FastAPI()
    app.include_router(create_problems_router())
    answer = TestClient(app).get("/api/problems")
    assert answer.status_code == 200, answer.text
    return answer.json()


def _lines(caplog) -> list[tuple[str, str]]:
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == op.__name__]


def _titles(found: dict) -> list[str]:
    return [p["title"] for p in found["problems"]]


# -- named unread ----------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["unreachable", "refused", "pairing_unusable"])
def test_a_paired_watch_that_cannot_be_read_is_named_unread(watch, monkeypatch, failure) -> None:
    if failure == "pairing_unusable":
        watch.path.write_text('{"install": "0123', encoding="utf-8")  # cut short: the guard refuses it too
    else:
        watch.pair()
        watch.answer = TimeoutError("timed out") if failure == "unreachable" else (503, {})
    sources = (_local(), op._observer)
    found = op.open_problems(sources=sources)
    assert _titles(found) == ["Local problem"] and found["unreadable"] == ["observer"], found
    page = _dashboard(monkeypatch, sources)
    assert _titles(page) == ["Local problem"] and page["unreadable"] == ["observer"], page
    assert daily_digest._open_problems_line() == "Open problems: 1 (Local problem) -- could not read: observer"
    # Help's passive read says the same of it (unchanged).
    assert op.open_problems(sources=sources, passive=True)["unreadable"] == ["observer"]
    # Control: the read before this fix showed nothing from Kazma Watch,
    # as if it had no open incident.
    before = op.open_problems(sources=(_local(), _observer_before))
    assert _titles(before) == ["Local problem"] and before["unreadable"] == []


def test_a_readable_watch_lists_its_incidents_and_nothing_is_unread(watch, monkeypatch) -> None:
    """Control: a summary read lists its open incident beside the local one."""
    watch.pair()
    watch.answer = (200, HEALTHY)
    found = op.open_problems(sources=(_local(), op._observer))
    assert _titles(found) == ["Tunnel down", "Local problem"] and found["unreadable"] == []


def test_not_paired_is_unchanged(watch, caplog) -> None:
    caplog.set_level(logging.INFO, logger=op.__name__)
    for passive in (False, True, False):
        found = op.open_problems(sources=(_local(), op._observer), passive=passive)
        assert _titles(found) == ["Local problem"] and found["unreadable"] == []
    assert watch.asked == 0 and _lines(caplog) == []


def test_the_first_read_after_a_start_asks_watch_and_flags_nothing(watch) -> None:
    """``not_read`` (nothing held yet) is the passive read's alone: the
    Dashboard's read on a cold cache asks Kazma Watch, so a normal first
    minute is never named unread. Help, which never asks, still says it
    could not tell (strict by design, the Guide review H5)."""
    watch.pair()
    watch.answer = (200, HEALTHY)
    sources = (_local(), op._observer)
    assert op.open_problems(sources=sources, passive=True)["unreadable"] == ["observer"]
    assert watch.asked == 0
    found = op.open_problems(sources=sources)
    assert _titles(found) == ["Tunnel down", "Local problem"] and found["unreadable"] == []
    assert watch.asked == 1
    # Now held, Help reads it without a request.
    assert op.open_problems(sources=sources, passive=True)["unreadable"] == [] and watch.asked == 1


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_page_has_its_words_for_an_unread_watch(lang) -> None:
    from kazma_ui.i18n import TRANSLATIONS

    assert "observer: ['problems.source.observer'" in PANEL.read_text(encoding="utf-8")
    for key in ("problems.unreadable", "problems.source.observer"):
        assert TRANSLATIONS[key][lang] and TRANSLATIONS[key]["ar"] != TRANSLATIONS[key]["en"]


_STAGE = """
function node(tag) {
  return { tag: tag, children: [], hidden: false, textContent: '', className: '', attrs: {},
    appendChild: function (c) { this.children.push(c); return c; },
    setAttribute: function (k, v) { this.attrs[k] = v; },
    addEventListener: function () {} };
}
const els = {};
['problems-list', 'problems-loading', 'problems-empty', 'problems-error', 'problems-unreadable',
 'problems-show-hidden'].forEach(function (id) { els[id] = node('div'); });
const document = { readyState: 'complete', visibilityState: 'visible', createElement: node,
  getElementById: function (id) { return els[id] || null; }, addEventListener: function () {} };
const window = { kazmaT: function (key, fallback) { return words[key] || fallback; },
  kazmaGetJson: async function () { return answer; } };
globalThis.setInterval = function () { return 0; };
"""

_READ_BACK = """
setTimeout(function () {
  const note = els['problems-unreadable'];
  console.log(JSON.stringify({ unreadable: note.hidden ? null : note.textContent,
    listed: els['problems-list'].children.length }));
}, 0);
"""


def _panel(answer: dict, lang: str) -> dict:
    """The Dashboard's card for *answer* (``GET /api/problems``) in *lang*:
    the real ``problems_panel.js``, run in node over a stand-in page."""
    from kazma_ui.i18n import TRANSLATIONS

    words = {k: v[lang] for k, v in TRANSLATIONS.items() if k.startswith("problems.") and lang in v}
    script = (f"const words = {json.dumps(words)};\nconst answer = {json.dumps(answer)};\n"
              + _STAGE + PANEL.read_text(encoding="utf-8") + _READ_BACK)
    run = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8",
                         check=False)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_the_dashboard_card_names_kazma_watch_unread_in_both_languages(watch, monkeypatch, lang) -> None:
    from kazma_ui.i18n import TRANSLATIONS

    watch.pair()
    page = _dashboard(monkeypatch, (_local(), op._observer))
    said = f"{TRANSLATIONS['problems.unreadable'][lang]} {TRANSLATIONS['problems.source.observer'][lang]}"
    assert _panel(page, lang) == {"unreadable": said, "listed": 1}
    if lang == "en":
        assert said == "Could not be read: Outside watch"
    # Control: the page's read before this fix, nothing said of Kazma Watch.
    before = _dashboard(monkeypatch, (_local(), _observer_before))
    assert _panel(before, lang) == {"unreadable": None, "listed": 1}


# -- said once, not every poll -----------------------------------------------------------


def _an_hour_of_outage(watch: _Watch, sources: tuple) -> None:
    """An hour of the Dashboard's polls while Kazma Watch does not answer,
    each asking afresh and failing a little differently."""
    for n in range(POLLS_AN_HOUR):
        watch.answer = TimeoutError("timed out") if n % 2 else ConnectionRefusedError("refused")
        assert op.open_problems(sources=sources)["unreadable"] == ["observer"]


def test_a_watch_outage_is_said_once_and_its_recovery_once(watch, monkeypatch, caplog) -> None:
    monkeypatch.setattr(outside_watch, "_SUMMARY_TTL_S", 0.0)  # every poll asks afresh
    caplog.set_level(logging.INFO, logger=op.__name__)
    watch.pair()
    sources = (_local(), op._observer)
    _an_hour_of_outage(watch, sources)
    assert watch.asked == POLLS_AN_HOUR
    assert _lines(caplog) == [("WARNING", "[problems] observer could not be read: "
                                          "Kazma Watch gave no summary (unreachable)")]
    caplog.clear()
    watch.answer = (200, HEALTHY)
    for _ in range(5):
        assert op.open_problems(sources=sources)["unreadable"] == []
    assert _lines(caplog) == [("INFO", "[problems] observer can be read again")]
    caplog.clear()
    watch.answer = (503, {})
    for _ in range(5):
        op.open_problems(sources=sources)
    assert _lines(caplog) == [("WARNING", "[problems] observer could not be read: "
                                          "Kazma Watch gave no summary (refused, HTTP 503)")]


def test_control_a_line_every_poll_is_caught(watch, monkeypatch, caplog) -> None:
    """§28: the same hour with the logging before this fix -- a warning on
    every read -- writes a line a poll, more than the quiet-logs bound."""
    def every_read(kind: str, read: list[str], why: dict[str, str]) -> None:
        for name, reason in why.items():
            op.logger.warning("[problems] %s could not be read: %s", name, reason)

    monkeypatch.setattr(op, "_say_unread", every_read)
    monkeypatch.setattr(outside_watch, "_SUMMARY_TTL_S", 0.0)
    caplog.set_level(logging.INFO, logger=op.__name__)
    watch.pair()
    _an_hour_of_outage(watch, (_local(), op._observer))
    assert len(_lines(caplog)) == POLLS_AN_HOUR > PER_HOUR


def test_a_watch_outage_never_hides_another_sources_warning(watch, caplog) -> None:
    caplog.set_level(logging.INFO, logger=op.__name__)
    watch.pair()
    store = {"down": False}
    sources = (_incidents(store), op._observer)
    op.open_problems(sources=sources)
    store["down"] = True
    for _ in range(10):
        assert op.open_problems(sources=sources)["unreadable"] == ["incidents", "observer"]
    assert [m for _, m in _lines(caplog)] == [
        "[problems] observer could not be read: Kazma Watch gave no summary (unreachable)",
        "[problems] incidents could not be read: the incident store is away"]
    caplog.clear()
    # A read of Kazma Watch alone (Help on its topic) says nothing of the store.
    watch.answer = (200, HEALTHY)
    outside_watch._forget_cached_summary()
    op.open_problems(sources=(op._observer,))
    assert _lines(caplog) == [("INFO", "[problems] observer can be read again")]
    caplog.clear()
    for _ in range(3):
        op.open_problems(sources=sources)
    assert _lines(caplog) == [], "the store's outage was said, and is still its own"
    store["down"] = False
    op.open_problems(sources=sources)
    assert _lines(caplog) == [("INFO", "[problems] incidents can be read again")]


def test_helps_passive_read_keeps_its_own_account(watch, caplog) -> None:
    """Help holds no request of its own: its "nothing held" never says the
    Dashboard's Kazma Watch was lost, nor its next answer that it came back."""
    caplog.set_level(logging.INFO, logger=op.__name__)
    watch.pair()
    watch.answer = (200, HEALTHY)
    sources = (_local(), op._observer)
    op.open_problems(sources=sources, passive=True)  # nothing held yet
    op.open_problems(sources=sources, passive=True)
    op.open_problems(sources=sources)
    assert _lines(caplog) == [("WARNING", "[problems] observer could not be read (passive read): "
                                          "the observer's last summary is not_read")]
    caplog.clear()
    op.open_problems(sources=sources, passive=True)  # held now
    assert _lines(caplog) == [("INFO", "[problems] observer can be read again (passive read)")]


def test_a_time_that_cannot_be_read_is_said_once(watch, monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger=op.__name__)
    sources = (_local("Untimed", "unknown"), _local())
    for _ in range(POLLS_AN_HOUR):
        assert [p["since"] for p in op.open_problems(sources=sources)["problems"]] == [100.0, None]
    assert _lines(caplog) == [("WARNING", "[problems] a requirements problem's time cannot be read: "
                                          "shown without one")]
    # Control (§28): before this fix the line was written on every read.
    caplog.clear()
    monkeypatch.setattr(op, "_first_untimed", lambda problem_id: True)
    for _ in range(POLLS_AN_HOUR):
        op.open_problems(sources=sources)
    assert len(_lines(caplog)) == POLLS_AN_HOUR > PER_HOUR
