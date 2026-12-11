"""Every route the Activity page can list reads as plain words, EN and AR.

Live, 6 Dec 2026: the Activity page listed raw routes ("POST
/api/chat/stream", "PUT /api/memory/v2/chats/{chat_id}/memory"). A row now
reads its words from the catalog (``kazma_ui.activity_words``,
``activity.action.<slug>``) with the route kept as a detail.

The gate enumerates every route the app serves that changes something
(``POST``/``PUT``/``PATCH``/``DELETE``: what ``ActivityRecorder`` writes)
and holds each to a rule with words in both languages. Negative control:
a route no rule names is caught.
"""

from __future__ import annotations

import re

import pytest
from kazma_ui import activity_words
from kazma_ui.activity_words import OTHER, RULES, words_for
from kazma_ui.activity_words import _slug_for as slug_for

from tests.test_api_route_callers import _all_routes

_MUTATING = ("POST", "PUT", "PATCH", "DELETE")
_ARABIC = re.compile(r"[\u0600-\u06FF]")


@pytest.fixture(scope="module")
def logged_routes() -> list[str]:
    from kazma_ui.app import create_app

    found = set()
    for route in _all_routes(create_app().routes):
        for method in getattr(route, "methods", None) or ():
            if method in _MUTATING:
                found.add(f"{method} {route.path}")
    return sorted(found)


def test_the_gate_sees_the_app_s_routes(logged_routes):
    assert len(logged_routes) > 200, len(logged_routes)
    assert "POST /api/chat/stream" in logged_routes


def test_every_route_that_changes_something_has_words(logged_routes):
    unnamed = [action for action in logged_routes if slug_for(action) == OTHER]
    assert unnamed == [], f"routes with no words in activity_words.RULES: {unnamed}"


def test_every_rule_has_words_in_both_languages():
    from kazma_ui.i18n import TRANSLATIONS

    for slug in {slug for _m, _p, slug in RULES} | {OTHER}:
        entry = TRANSLATIONS.get(f"activity.action.{slug}") or {}
        assert entry.get("en") and entry.get("ar"), slug
        assert _ARABIC.search(entry["ar"]), (slug, entry["ar"])
        assert not _ARABIC.search(entry["en"]), (slug, entry["en"])


def test_every_rule_names_a_real_route(logged_routes):
    dead = [(m, p) for m, p, _s in RULES
            if not any(m in ("*", a.split(" ", 1)[0]) and activity_words._matches(p, a.split(" ", 1)[1])
                       for a in logged_routes)]
    assert dead == [], f"rules that match no route: {dead}"


@pytest.mark.parametrize("action,en,ar", [
    ("POST /api/chat/stream", "Sent a message", "إرسال رسالة"),
    ("PUT /api/memory/v2/chats/{chat_id}/memory", "Turned memory on or off for a chat",
     "تشغيل الذاكرة أو إيقافها لمحادثة"),
    ("POST /api/documents", "Uploaded a document", "رفع مستند"),
    ("POST /api/approve/{thread_id}", "Answered an approval card", "الرد على بطاقة موافقة"),
    ("POST /api/documents/{document_id}/convert", "Worked on documents", "عمل على المستندات"),
])
def test_the_live_rows_read_as_words(action, en, ar):
    assert words_for(action, "en") == en
    assert words_for(action, "ar") == ar


def test_a_prefix_ends_at_a_segment():
    assert slug_for("POST /api/xyz") == OTHER
    assert slug_for("POST /api/x/post") == "posted_on_x"


def test_control_a_route_no_rule_names_is_caught():
    assert slug_for("POST /api/zz-never-served/{id}") == OTHER
    assert words_for("POST /api/zz-never-served/{id}", "en") == "Changed something"


def test_the_page_answers_words_and_keeps_the_route(monkeypatch):
    from types import SimpleNamespace

    from kazma_core.spaces import activity, identity
    from kazma_ui.activity import _rows_here

    row = SimpleNamespace(id=1, at=1.0, account="acc-1", action="POST /api/chat/stream", ids=[], status=200)
    monkeypatch.setattr(activity, "recent", lambda space, limit, before: [row])
    monkeypatch.setattr(identity, "read_registry", lambda: {"accounts": {"acc-1": {"name": "Dana"}}})
    for lang, words in (("en", "Sent a message"), ("ar", "إرسال رسالة")):
        (got,) = _rows_here("space-1", None, lang)["actions"]
        assert got["words"] == words and got["action"] == "POST /api/chat/stream"
