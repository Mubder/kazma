"""One memory of a conversation, read whole or shown bounded (2026-11-19).

A memory keeps all of a turn's text since the owner's "keep all text"
(``memory/limits.py``); a list of memories shows each one bounded. These are
the two reads of one memory by its id, in the caller's tenant
(``tenant_view.narrowed_to``: another space's memory reads as not there) and
in the tiers recall searches (a forgotten memory is not there either):

* :func:`preview_episode` -- what ``memory_search`` and the Memory page's
  probe show of one memory: at most ``limits.MEMORY_SHOW_MAX`` characters,
  and how many it leaves out;
* :func:`read_episode` -- the agent's ``memory_read`` and the Memory page's
  "the whole memory": the memory's text, one page of
  ``limits.MEMORY_READ_PAGE`` characters at a time, from an offset.

The text is labelled as recall labels it (``episode_text.labelled``,
finding 23): "User: <question>" and "Assistant: <answer>" when both are
there; one side of a chat turn under its label; a swarm result, a lesson or
the model's note as it is. In a shared space another member's turn is under
their name for the reader (*asker*), never "User:".
"""

from __future__ import annotations

import logging
import sqlite3
from typing import Any

from kazma_core.memory.limits import MEMORY_READ_PAGE, MEMORY_SHOW_ANSWER, MEMORY_SHOW_MAX, MEMORY_SHOW_QUESTION

logger = logging.getLogger(__name__)

__all__ = ["episode_full_text", "preview_episode", "read_episode"]


def _row(conn: sqlite3.Connection, episode_id: str, tenant_id: str | None) -> Any:
    from kazma_core.memory.tenant_view import narrowed_to
    from kazma_core.memory.vector_engine import RECALLABLE_TIERS

    only = narrowed_to(tenant_id)
    tiers = ",".join("?" for _ in RECALLABLE_TIERS)
    return conn.execute(
        "SELECT id, tenant_id, session_id, turn_number, user_text, assistant_text, summary_text, "
        f"tier, created_at, metadata_json FROM episodes WHERE id = ? AND (? IS NULL OR tenant_id = ?) "
        f"AND tier IN ({tiers})",
        (episode_id, only, only, *RECALLABLE_TIERS),
    ).fetchone()


def episode_full_text(user_text: str | None, assistant_text: str | None, summary_text: str | None = "", *,
                      who: tuple[str, str] | None = None) -> str:
    """A memory's whole text, labelled as recall labels it (*who*:
    ``episode_text.speakers``; None is how it read before finding 23)."""
    from kazma_core.memory.episode_text import labelled

    question, answer = (user_text or "").strip(), (assistant_text or "").strip()
    if question or answer:
        return labelled(question, answer, who, between="\n\n")
    return (summary_text or "").strip()


def _who(row: Any, asker: str | None) -> tuple[str, str] | None:
    """Who the memory's sides are shown as for *asker*: by its source, and
    in a shared space by ``speakers.Room.line_author`` (another member's
    turn under their name, one with no author under a neutral label). The
    space's people cannot be read: ``speakers.unread_author`` -- a turn with
    an author under its account, one with none under the neutral label,
    never as the reader's."""
    from kazma_core.memory.episode_text import read_metadata, speakers
    from kazma_core.memory.speakers import room, unread_author
    from kazma_core.spaces.identity import IdentityUnavailable

    meta = read_metadata(row["metadata_json"])
    said_by = str(meta.get("said_by") or "") or None
    sample = str(row["user_text"] or row["assistant_text"] or "")
    try:
        name = room(row["tenant_id"]).line_author(said_by, asker, sample)
    except IdentityUnavailable:
        logger.warning("[episode_read] the space's members could not be read: a turn is shown under its "
                       "account, or as an unknown member", exc_info=True)
        name = unread_author(said_by, asker, sample)
    return speakers(meta, name)


def _open() -> sqlite3.Connection:
    from kazma_core.paths import primary_memory_db

    conn = sqlite3.connect(primary_memory_db(), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def preview_episode(episode_id: str, *, tenant_id: str | None, conn: sqlite3.Connection | None = None,
                    asker: str | None = None) -> tuple[str, int] | None:
    """``(what a list shows of the memory, characters it leaves out)``, or
    None when the caller has no such memory. *asker*: who reads it (the
    bound asker for ``memory_search``; None, the operator, names every
    member's turn)."""
    from kazma_core.memory.episode_text import display_parts

    own = conn is None
    conn = conn or _open()
    try:
        row = _row(conn, episode_id, tenant_id)
    finally:
        if own:
            conn.close()
    if row is None:
        return None
    return display_parts(row["user_text"], row["assistant_text"], row["summary_text"],
                         question_max=MEMORY_SHOW_QUESTION, answer_max=MEMORY_SHOW_ANSWER,
                         one_max=MEMORY_SHOW_MAX, who=_who(row, asker))


def read_episode(episode_id: str, *, tenant_id: str | None, offset: int = 0,
                 length: int = MEMORY_READ_PAGE, conn: sqlite3.Connection | None = None,
                 asker: str | None = None) -> dict[str, Any] | None:
    """One page of a memory's whole text, or None when the caller has no such
    memory: ``{"id", "tier", "created_at", "session_id", "total", "offset",
    "end", "next_offset" (None at the end), "text"}``. An offset past the end
    gives an empty page with ``next_offset`` None."""
    from kazma_core.memory.outside_source import episode_sources

    own = conn is None
    conn = conn or _open()
    try:
        row = _row(conn, episode_id, tenant_id)
    finally:
        if own:
            conn.close()
    if row is None:
        return None
    whole = episode_full_text(row["user_text"], row["assistant_text"], row["summary_text"], who=_who(row, asker))
    total = len(whole)
    start = max(0, min(int(offset or 0), total))
    size = max(1, min(int(length or MEMORY_READ_PAGE), MEMORY_READ_PAGE))
    end = min(total, start + size)
    # A page never ends in whitespace: the model reads it inside a data fence,
    # which drops a block's trailing whitespace, so a page cut after a space
    # lost that space and the pages joined back were not the memory. The
    # whitespace opens the next page instead (the whole text ends in none).
    while start + 1 < end < total and whole[end - 1].isspace():
        end -= 1
    return {
        "id": str(row["id"]),
        "tier": str(row["tier"] or ""),
        "created_at": float(row["created_at"] or 0.0),
        "session_id": str(row["session_id"] or ""),
        "total": total,
        "offset": start,
        "end": end,
        "next_offset": end if end < total else None,
        "text": whole[start:end],
        # The turn read outside text (memory.outside_source): every page of
        # it says so before its text (memory_read's header).
        "outside": episode_sources(row["metadata_json"], row["user_text"]),
    }
