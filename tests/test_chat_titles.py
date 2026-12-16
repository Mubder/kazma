"""A chat is named by what was asked in it, never by a slash command.

Pressing Long in a new chat sent "/long on" before the first message, and the
chat was called "/long on" from then on. The name is the first message that is
not a command, whichever command it is. Until there is one, a list calls the
chat "New chat" in the reader's language and says it has no name yet
(``untitled``), so the first message can still name it.

The page names a chat the same way before the server's list arrives:
``tests/js/test_chat_titles.js``, over the same cases.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kazma_ui.session_manager import ChatSession, SessionManager

CASES = json.loads((Path(__file__).parent / "fixtures" / "chat_titles.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["sent"][0].strip()[:24])
def test_the_first_message_that_is_not_a_command_names_the_chat(case) -> None:
    store = SessionManager()
    session = ChatSession(session_id="title-case")
    for said in case["sent"]:
        session.add_message("user", said)
        store.put(session)  # as each turn is saved
    assert store.get("title-case").title == case["title"]


def test_no_command_names_a_chat() -> None:
    from kazma_core.agent.command_catalog import COMMANDS

    assert len(COMMANDS) > 20  # the catalog is read
    for command in COMMANDS:
        for said in (f"/{command.name}", f"/{command.name} on", f"/{command.name.upper()} something to do"):
            session = ChatSession(session_id="c", messages=[{"role": "user", "content": said}])
            assert session.auto_title() == "", said


@pytest.mark.parametrize(("lang", "words"), [("en", "New chat"), ("ar", "محادثة جديدة")])
def test_a_list_calls_an_unnamed_chat_new_in_the_readers_language(monkeypatch, lang, words) -> None:
    from kazma_ui import i18n

    monkeypatch.setattr(i18n, "current_language", lambda: lang)
    session = ChatSession(session_id="c", messages=[{"role": "user", "content": "/long on"}])
    shown = session.to_summary()
    assert (shown["title"], shown["untitled"], shown["platform"]) == (words, True, "web")
    session.title = "Trip"
    assert (session.to_summary()["title"], session.to_summary()["untitled"]) == ("Trip", False)


def test_a_name_the_person_gave_stays() -> None:
    store = SessionManager()
    session = ChatSession(session_id="c", title="Budget")
    session.add_message("user", "/long on")
    session.add_message("user", "Plan a trip")
    store.put(session)
    assert store.get("c").title == "Budget"
