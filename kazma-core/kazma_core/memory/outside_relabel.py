"""Relabel the facts filed from outside text before the poisoning fix
(the memory poisoning fix's review, M6, 2026-12-01).

Since the fix, a fact of a turn that read outside text is filed by route
(``belief_extractor._outside_method``): the user's own words hold it, or it
is not the user's. Facts filed before it still carry the label they got -- a
planted "the user lives in ..." read from an attached file may be
``user_stated`` or ``llm_inferred``. This module finds them by what the store
recorded and relabels them ``outside_text`` (with its trust weight), so recall
and the Memory page say where they came from and the user decides.

A current fact is relabelled when it names its turn (``source_session``,
``source_turn``), that turn's episode read outside text
(``outside_source.episode_sources``: its stamp, or the fences its question
holds -- an attached file, a forwarded message), and the user's own words in
that question do not hold the fact's value (``outside_source.users_words_hold``).
Nothing else is guessed: a fact that names no turn, a turn whose episode is
gone, and a page read by a tool before the stamp existed (the episode kept no
trace of it) are counted ``unattributed`` and left. A fact the user stated on
their own channel (``user_explicit``) is never touched.

:func:`size_outside_relabel` reads only and names facts by id, never by value.
:func:`apply_outside_relabel` relabels in one transaction and writes one
``memory_audit_log`` row per fact (``outside_relabel``, the label before and
after). Idempotent: a relabelled fact is ``outside_text`` and is not read
again. ``scripts/memory_relabel_provenance.py --outside`` runs both; the live
run is the owner's.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["apply_outside_relabel", "relabel_turn_facts", "size_outside_relabel"]

#: Fact ids named per class in a size report.
_EXAMPLES = 10


def _classify(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """``relabel``, ``kept`` (the user's own words hold it, or no outside
    text in its turn) and ``unattributed`` (no turn, or no episode)."""
    from kazma_core.memory.outside_source import OUTSIDE_TEXT, episode_sources
    from kazma_core.memory.provenance import USER_EXPLICIT

    conn.row_factory = sqlite3.Row
    facts = conn.execute(
        "SELECT id, tenant_id, subject, object, extraction_method, source_session, source_turn FROM beliefs "
        "WHERE valid_until IS NULL AND invalidated_at IS NULL AND COALESCE(extraction_method, '') NOT IN (?, ?)",
        (OUTSIDE_TEXT, USER_EXPLICIT),
    ).fetchall()
    groups: dict[str, list[dict[str, Any]]] = {"relabel": [], "kept": [], "unattributed": []}
    episodes: dict[tuple[str, str, int], Any] = {}
    names: dict[str, list[str]] = {}
    for fact in facts:
        item = {"id": str(fact["id"]), "tenant": str(fact["tenant_id"] or ""),
                "method": str(fact["extraction_method"] or "")}
        if not fact["source_session"] or fact["source_turn"] is None:
            groups["unattributed"].append(item)
            continue
        key = (item["tenant"], str(fact["source_session"]), int(fact["source_turn"]))
        if key not in episodes:
            episodes[key] = conn.execute(
                "SELECT user_text, metadata_json FROM episodes WHERE tenant_id = ? AND session_id = ? "
                "AND turn_number = ? ORDER BY created_at LIMIT 1", key).fetchone()
        episode = episodes[key]
        if episode is None:
            groups["unattributed"].append(item)
            continue
        if not episode_sources(episode["metadata_json"], episode["user_text"]):
            groups["kept"].append({**item, "why": "no outside text in its turn"})
            continue
        about = _from_outside(fact, episode["user_text"], _names_of(item["tenant"], names))
        if about is None:
            groups["kept"].append({**item, "why": "the user's own words hold it"})
        else:
            groups["relabel"].append({**item, "about_user": about})
    return groups


def _from_outside(fact: Any, user_text: str | None, names: list[str]) -> bool | None:
    """The one decision on a fact of a turn that read outside text: None when
    the user's own words in its question (*user_text*) hold it -- it stays
    theirs --, else whether it is about the user or a member (it is
    relabelled ``outside_text``)."""
    from kazma_core.memory.outside_source import users_words_hold
    from kazma_core.memory.speakers import is_member_entry

    subject, value = str(fact["subject"] or ""), str(fact["object"] or "")
    person = subject == "user" or is_member_entry(subject)
    probe = subject.replace("_", " ") if (value == "user" or is_member_entry(value)) and not person else value
    if users_words_hold(probe, user_text, names=names):
        return None
    return person or value == "user" or is_member_entry(value)


def _names_of(tenant: str, held: dict[str, list[str]]) -> list[str]:
    """The names of *tenant*'s people, read once (``speakers.room``); none
    when the identity store cannot be read, said."""
    if tenant not in held:
        from kazma_core.memory.speakers import room
        from kazma_core.spaces.identity import IdentityUnavailable

        try:
            held[tenant] = room(tenant).all_names()
        except IdentityUnavailable:
            logger.warning("[outside-relabel] the members of %s could not be read", tenant, exc_info=True)
            held[tenant] = []
    return held[tenant]


def size_outside_relabel(conn: sqlite3.Connection) -> dict[str, Any]:
    """What :func:`apply_outside_relabel` would do. Reads only."""
    groups = _classify(conn)
    return {
        "relabel": len(groups["relabel"]),
        "relabel_about_the_user": sum(1 for i in groups["relabel"] if i.get("about_user")),
        "kept": len(groups["kept"]),
        "unattributed": len(groups["unattributed"]),
        "examples": {kind: [i["id"] for i in items[:_EXAMPLES]] for kind, items in groups.items()},
    }


def apply_outside_relabel(conn: sqlite3.Connection, ops_conn: sqlite3.Connection, *,
                          actor: str = "operator:memory_relabel_provenance", now: float | None = None
                          ) -> dict[str, Any]:
    """Relabel every fact :func:`_classify` puts in ``relabel``: one
    ``BEGIN IMMEDIATE`` on the memory database (a fact changed since is left),
    then one audit row per fact on *ops_conn*."""
    groups = _classify(conn)
    if conn.in_transaction:
        conn.commit()
    done = _relabel(conn, ops_conn, groups["relabel"], actor=actor, now=now,
                    reason="memory poisoning fix: read from outside text its turn read")
    if done:
        logger.info("[outside_relabel] relabelled %d fact(s) outside_text: %s", len(done), [i["id"] for i in done[:10]])
    return {"relabelled": len(done), "kept": len(groups["kept"]), "unattributed": len(groups["unattributed"]),
            "relabelled_ids": [i["id"] for i in done[:_EXAMPLES]]}


def relabel_turn_facts(conn: sqlite3.Connection, ops_conn: sqlite3.Connection, *, tenant: Any, session: str,
                       turn: int, at: float, user_text: str | None, actor: str, reason: str,
                       now: float | None = None) -> dict[str, Any]:
    """Relabel the current facts one turn stated -- filed under its *session*
    and *turn*, at its time *at*, with no turn id -- that its turn's question
    shows came from outside text (:func:`_from_outside`): the old turn
    damage passes, for a turn whose memory lacked its stamp. A fact the
    user's own words hold, one the user stated on their own channel, and one
    already ``outside_text`` stay. Returns ``{"relabelled", "kept", "ids"}``."""
    from kazma_core.memory.forget import TURN_UID
    from kazma_core.memory.outside_source import OUTSIDE_TEXT
    from kazma_core.memory.provenance import USER_EXPLICIT

    conn.row_factory = sqlite3.Row
    facts = conn.execute(
        "SELECT id, tenant_id, subject, object, extraction_method FROM beliefs WHERE tenant_id IS ? "
        "AND source_session = ? AND source_turn = ? AND abs(valid_from - ?) < 0.001 "
        "AND valid_until IS NULL AND invalidated_at IS NULL AND object != '' "
        "AND COALESCE(extraction_method, '') NOT IN (?, ?) "
        f"AND COALESCE(CASE WHEN json_valid(metadata_json) THEN json_extract(metadata_json, '$.{TURN_UID}') END, "
        "'') = ''", (tenant, session, int(turn), float(at), OUTSIDE_TEXT, USER_EXPLICIT)).fetchall()
    names: dict[str, list[str]] = {}
    items, kept = [], 0
    for fact in facts:
        about = _from_outside(fact, user_text, _names_of(str(fact["tenant_id"] or ""), names))
        if about is None:
            kept += 1
        else:
            items.append({"id": str(fact["id"]), "tenant": str(fact["tenant_id"] or ""),
                          "method": str(fact["extraction_method"] or ""), "about_user": about})
    done = _relabel(conn, ops_conn, items, actor=actor, reason=reason, now=now) if items else []
    return {"relabelled": len(done), "kept": kept, "ids": [i["id"] for i in done]}


def _relabel(conn: sqlite3.Connection, ops_conn: sqlite3.Connection, items: list[dict[str, Any]], *,
             actor: str, reason: str, now: float | None = None) -> list[dict[str, Any]]:
    """Relabel *items* ``outside_text`` in one ``BEGIN IMMEDIATE`` (a fact
    whose label changed since is left), then write one audit row each.
    Returns those relabelled."""
    from kazma_core.memory.belief_mutation import _trust_weight
    from kazma_core.memory.outside_source import OUTSIDE_TEXT

    ts = float(now if now is not None else time.time())
    if conn.in_transaction:
        conn.commit()
    done: list[dict[str, Any]] = []
    conn.execute("BEGIN IMMEDIATE")
    committed = False
    try:
        for item in items:
            cur = conn.execute(
                "UPDATE beliefs SET extraction_method = ?, source_trust_weight = ? "
                "WHERE id = ? AND tenant_id = ? AND COALESCE(extraction_method, '') = ?",
                (OUTSIDE_TEXT, _trust_weight(OUTSIDE_TEXT, None), item["id"], item["tenant"], item["method"]),
            )
            if cur.rowcount:
                done.append(item)
        conn.execute("COMMIT")
        committed = True
    finally:
        if not committed:
            conn.execute("ROLLBACK")
    for item in done:
        ops_conn.execute(
            "INSERT INTO memory_audit_log (id, tenant_id, timestamp, event_type, target_table, target_id, actor, "
            "reason, state_before_json, state_after_json) VALUES (?, ?, ?, 'outside_relabel', 'beliefs', ?, ?, ?, ?, ?)",
            ("or_" + uuid.uuid4().hex[:20], item["tenant"], ts, item["id"], actor, reason,
             json.dumps({"extraction_method": item["method"]}), json.dumps({"extraction_method": OUTSIDE_TEXT})),
        )
    ops_conn.commit()
    return done
