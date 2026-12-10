"""A chat turn's permanent identity (2026-12).

A turn was named by its number -- the user messages of whatever list a
writer held, counted -- and its question. The live memory writer counted the
graph's state (trimmed, a continue message added, a chat app's message of a
file alone kept), turn reconcile the stored chat, so one turn had two numbers
and a number repeated inside one chat: a forgotten turn was written back
under the other number, and forgetting one turn emptied the facts of another
that carried the same number.

Now a turn gets an id once, when its user message is accepted, and keeps it
everywhere the turn goes:

- the user message in the graph's state (:data:`KEY` on the message dict),
  and the run's own ``turn_uid`` state field (``SupervisorState``);
- the stored chat's user row (the same key);
- every memory row the turn produces: its episode, facts, changes, notes,
  lessons, and the forget ledger (``memory/forget.py``).

A surface that stores its own user row (the web chat, voice) mints the id
and stamps the row and the message alike; :func:`open_turn` -- called by
``task_driver.drive_turn``, the one function that runs the graph -- stamps
any new turn that reaches the graph without one, so no turn runs unnamed.
The id never reaches a model: the state's message dicts go to a provider as
they are, and a strict endpoint refuses a field it does not know
(:func:`without_uids`, in ``llm_provider``).

A row written before the id existed has none; memory names it by its
question, as before.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "KEY",
    "carry",
    "new_turn_uid",
    "open_turn",
    "running_uid",
    "stamp",
    "uid_of",
    "without_uids",
]

#: The key a turn's id is kept under: on its user message (state and stored
#: chat), as the ``turn_uid`` state field, in a memory row's metadata, and as
#: the forget ledger's column. Not ``turn_id``: that names the web chat's
#: reply row (``kazma_ui.reply_sink``) and a log line's turn.
KEY = "turn_uid"


def new_turn_uid() -> str:
    """A new turn id: a uuid4's 32 hex digits."""
    return uuid.uuid4().hex


def uid_of(message: Any) -> str:
    """The turn id a message or a stored row carries; ``""`` for none."""
    if isinstance(message, dict):
        return str(message.get(KEY) or "")
    extra = getattr(message, "additional_kwargs", None)
    return str(extra.get(KEY) or "") if isinstance(extra, dict) else ""


def stamp(message: dict[str, Any], uid: str) -> dict[str, Any]:
    """*message* named by the turn id *uid* (nothing for an empty one)."""
    if uid:
        message[KEY] = str(uid)
    return message


def carry(source: Any, target: dict[str, Any]) -> dict[str, Any]:
    """*target*, a copy made of *source*, keeps *source*'s turn id."""
    return stamp(target, uid_of(source))


def running_uid(messages: Iterable[Any]) -> str:
    """The id of the turn *messages* (a graph state's) end in: its newest
    user message that carries one -- the turn's own, since every turn the
    graph runs is named when it opens (:func:`open_turn`) and the messages
    Kazma adds within it (a steer, a continue) carry none. ``""`` for a state
    from before ids."""
    for message in reversed(list(messages or [])):
        role = message.get("role") if isinstance(message, dict) else getattr(message, "type", "")
        if role in ("user", "human") and uid_of(message):
            return uid_of(message)
    return ""


def without_uids(messages: Iterable[Any]) -> list[Any]:
    """*messages* as a model is sent them: no turn id. A message that holds
    none is passed as it is."""
    return [
        {k: v for k, v in m.items() if k != KEY} if isinstance(m, dict) and KEY in m else m
        for m in messages
    ]


def open_turn(graph_input: Any) -> str:
    """Name the turn *graph_input* opens, and return its id.

    A new turn reaches the graph as a state whose messages end with the
    user's message: that message keeps the id its surface gave it, or gets
    one, and the state's ``turn_uid`` field is set to it. It also names who
    sent it, the account the turn's entry bound
    (``message_authors.stamp_author``, 2026-12: in a shared chat another
    member's message counted as the asker's own). Anything else -- an
    approval's resume (a ``Command``), a state with no messages, one that does
    not end with a user message -- opens no turn: ``""``, nothing changed.
    """
    if not isinstance(graph_input, dict):
        return ""
    messages = graph_input.get("messages")
    if not isinstance(messages, list) or not messages:
        return ""
    last = messages[-1]
    if not isinstance(last, dict) or last.get("role") != "user":
        return ""
    from kazma_core.agent.message_authors import stamp_author

    uid = uid_of(last) or new_turn_uid()
    stamp(last, uid)
    stamp_author(last)
    graph_input[KEY] = uid
    return uid
