"""A member's turn in a shared space is shown with the turn beside it
(2026-12, step 7 of the recall build).

Recall joined no neighbour in a shared space (``recall._with_neighbours``):
a member's follow-up ("and the harbour hotel is booked") was found by no
question and shown with no turn, and a turn's follow-up by another member
was left out. Each joined part is made under its own author (``recall._who``),
so the reason for keeping them apart was gone.

Through the real post-turn pipeline and the real ``recall``, with members
named in English and in Arabic:

* a follow-up is joined to the turn it goes on from, by the follow-up rule,
  whoever said either: the turn's follow-up after it, and the turn before a
  follow-up recall found, each part under its own author.

The rules, each tested:

* a joined turn is read in the asker's space, never another space's;
* the outside-text stamp of a joined turn marks the line;
* nothing is copied: a forgotten turn leaves its neighbour's line;
* with Spaces off a space reads as one person's, joined as before.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from types import SimpleNamespace
from typing import Any

import pytest
from kazma_core.spaces import identity, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

TEAM = "team-p4"
OTHER = "other-p4"
NOURA, KHALID = "noura", "khalid"
AT = 1_780_000_000.0

#: The same chat in two languages: Noura's turn, Khalid's follow-up to it,
#: a question about the turn and one about the follow-up alone.
GROUPS = {
    "en": SimpleNamespace(
        names={NOURA: "Noura", KHALID: "Khalid"},
        trip="The Salalah trip leaves on the ninth from the old harbour.",
        follow="and the hotel is booked",
        asked="When does the Salalah trip leave?",
        asked_follow="Is the hotel booked?",
    ),
    "ar": SimpleNamespace(
        names={NOURA: "نورة", KHALID: "خالد"},
        trip="رحلة صلالة تطلع يوم تسعة من الميناء القديم.",
        follow="خلاص احجز الفندق",
        asked="متى تطلع رحلة صلالة؟",
        asked_follow="هل حجزنا الفندق؟",
    ),
}


class _Bag:
    """A stand-in embedder: word stems counted, folded, over a shared base
    every text holds (``tests/test_memory_speakers.py``'s), so recall finds
    by shared words with no model."""

    model = "bag-of-words"
    dim = 96

    def encode(self, text: str) -> list[float]:
        from kazma_core.documents.arabic import fold_for_search

        vec = [0.0] * self.dim
        vec[0] = 2.0
        for word in re.findall(r"[^\W\d_]+", fold_for_search(str(text)).lower()):
            vec[1 + int(hashlib.md5(word.encode(), usedforsecurity=False).hexdigest(), 16) % (self.dim - 1)] += 1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]


@pytest.fixture(params=sorted(GROUPS))
def group(request, tmp_path, monkeypatch):
    """A private memory store; a shared space of Noura and Khalid and a
    second space Khalid is in, named in the parameter's language; Spaces
    enforced."""
    from kazma_core.config_store import get_config_store
    from kazma_core.memory import dual_write
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema

    lang = GROUPS[request.param]
    for var in ("KAZMA_MEMORY_ENFORCE_TENANT", "KAZMA_PRODUCTION", "KAZMA_MULTI_USER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    bag = _Bag()
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedder", lambda: bag)
    monkeypatch.setattr("kazma_core.memory.embedder.get_embedding_model_name", lambda: bag.model)
    monkeypatch.setattr("kazma_core.memory.forget.chat_keys", lambda key, **_: [key] if key else [])
    get_config_store().delete(identity.REGISTRY_KEY)

    def people(reg: dict[str, Any]) -> None:
        for account, name in lang.names.items():
            reg["accounts"][account] = {"id": account, "name": name, "role": "member", "enabled": True}

    identity.update_registry(people)
    identity.create_space("Team", created_by=OWNER_ACCOUNT_ID, space_id=TEAM)
    identity.add_member(TEAM, NOURA)
    identity.add_member(TEAM, KHALID)
    identity.create_space("Other", created_by=OWNER_ACCOUNT_ID, space_id=OTHER)
    identity.add_member(OTHER, KHALID)
    db = sqlite3.connect(str(tmp_path / "memory_state.db"), check_same_thread=False)
    db.row_factory = sqlite3.Row
    ensure_primary_schema(db)
    ops = sqlite3.connect(str(tmp_path / "memory_ops.db"))
    ensure_ops_schema(ops)
    ops.commit()
    dual_write._reset_mirror()
    monkeypatch.setattr(scope, "_enforced", True)
    yield SimpleNamespace(db=db, lang=lang, name=lang.names)
    dual_write._reset_mirror()
    ops.close()
    db.close()
    get_config_store().delete(identity.REGISTRY_KEY)


def _say(account: str | None, session: str, text: str, *, n: int = 1, answer: str = "",
         space: str = TEAM, after: float = 60.0) -> str:
    """One turn through the real post-turn pipeline, said *after* seconds
    a turn (turn *n* at ``AT + n * after``); *answer* "" is a turn Kazma did
    not answer. Its episode's id."""
    from kazma_core.memory.consolidator import _run_turn_memory

    messages = [{"role": "user", "content": text}]
    if answer:
        messages.append({"role": "assistant", "content": answer})
    assert _run_turn_memory(messages, session_id=session, turn=n, tenant_id=space, at=AT + n * after,
                            said_by=account)
    from kazma_core.paths import primary_memory_db

    with sqlite3.connect(primary_memory_db()) as conn:
        row = conn.execute("SELECT id FROM episodes WHERE session_id = ? AND turn_number = ? AND tenant_id = ?",
                           (session, n, space)).fetchone()
    assert row, "the turn was not written"
    return str(row[0])


def _recall(question: str, asker: str | None, space: str = TEAM) -> tuple[list[Any], str]:
    """(the recalled turns, the block the model is given)."""
    from kazma_core.memory.recall import format_recall_block, recall

    res = recall(question, tenant_id=space, asker=asker, local_only=True, limit=5)
    assert not res.failed, res.degraded
    return list(res.episodes), format_recall_block(res)


def _line(hits: list[Any], text: str) -> Any:
    """The recalled turn whose line shows *text*'s first words."""
    head = " ".join(text.split()[:3])
    found = [h for h in hits if head in str(h.metadata.get("display") or "")]
    assert found, f"{head!r} is in no line: {[h.metadata.get('display') for h in hits]}"
    return found[0]


# ── Joined by the follow-up rule ───────────────────────────────────────────


def test_a_follow_up_by_another_member_is_joined_after_the_turn(group):
    """Noura's turn, then Khalid's follow-up: asked by Noura, her line shows
    his follow-up after it, under his name."""
    _say(NOURA, "trip", group.lang.trip)
    follow = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert hit.metadata.get("joined") == [follow], hit.metadata
    shown = str(hit.metadata["display"])
    assert shown.startswith(f"User: {group.lang.trip[:20]}"), shown
    assert f"-> then: {group.name[KHALID]}: {group.lang.follow}" in shown, shown
    assert f"-> then: {group.name[KHALID]}: {group.lang.follow}" in block


def test_the_turn_before_a_follow_up_is_joined_under_its_author(group):
    """Recall found Khalid's follow-up alone (it says what the question
    asks): it is shown after the turn it goes on from, Noura's, under her
    name; asked by Khalid, his own part is "User:"."""
    trip = _say(NOURA, "trip", group.lang.trip)
    _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked_follow, KHALID)
    hit = _line(hits, group.lang.follow)
    assert hit.metadata.get("joined") == [trip], hit.metadata
    shown = str(hit.metadata["display"])
    assert shown.startswith(f"(before that: {group.name[NOURA]}: {group.lang.trip[:20]}"), shown
    assert f") User: {group.lang.follow}" in shown, shown


# ── The rules ──────────────────────────────────────────────────────────────


def test_a_joined_turn_is_read_in_the_askers_space(group):
    """The same chat's next turn in another space is never joined: the
    neighbours are read in the space recall reads. Control: the same turn in
    the asker's own space is joined."""
    _say(NOURA, "trip", group.lang.trip)
    _say(KHALID, "trip", group.lang.follow, n=2, space=OTHER)
    hits, block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert not hit.metadata.get("joined") and "-> then:" not in str(hit.metadata["display"]), hit.metadata
    assert group.lang.follow not in block
    own = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked, NOURA)
    assert _line(hits, group.lang.trip).metadata.get("joined") == [own]


def test_a_joined_turns_outside_stamp_marks_the_line(group):
    """A follow-up whose turn read outside text marks the line it is joined
    to as outside (``_mark_outside`` reads the joined ids). Control: the same
    follow-up unstamped leaves the line unmarked."""
    _say(NOURA, "trip", group.lang.trip)
    follow = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked, NOURA)
    assert not _line(hits, group.lang.trip).metadata.get("outside")
    meta = json.loads(group.db.execute("SELECT metadata_json FROM episodes WHERE id = ?",
                                       (follow,)).fetchone()[0] or "{}")
    with group.db:
        group.db.execute("UPDATE episodes SET metadata_json = ? WHERE id = ?",
                         (json.dumps({**meta, "outside": ["web"]}), follow))
    hits, _block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert hit.metadata.get("joined") == [follow] and hit.metadata.get("outside") is True, hit.metadata


def test_a_forgotten_neighbour_leaves_the_line(group):
    """Nothing is copied: once Khalid's follow-up is forgotten, Noura's line
    is shown without it, and nothing of it is in the block. Control: before
    the forget it was joined."""
    from kazma_core.memory.forget import forget_episode

    _say(NOURA, "trip", group.lang.trip)
    follow = _say(KHALID, "trip", group.lang.follow, n=2)
    hits, _block = _recall(group.lang.asked, NOURA)
    assert _line(hits, group.lang.trip).metadata.get("joined") == [follow]
    assert forget_episode(follow, tenant_id=TEAM)["ok"]
    hits, block = _recall(group.lang.asked, NOURA)
    hit = _line(hits, group.lang.trip)
    assert not hit.metadata.get("joined"), hit.metadata
    assert group.lang.follow not in block and "-> then:" not in block, block


def test_with_spaces_off_the_space_is_one_persons_joined_as_before(group, monkeypatch):
    """Spaces not enforced: every space keeps the one ``user`` entry, so the
    follow-up is joined as a personal space's always was, "User:" and no
    member's name."""
    _say(NOURA, "trip", group.lang.trip)
    _say(KHALID, "trip", group.lang.follow, n=2)
    monkeypatch.setattr(scope, "_enforced", False)
    hits, block = _recall(group.lang.asked, NOURA)
    shown = str(_line(hits, group.lang.trip).metadata["display"])
    assert f"-> then: User: {group.lang.follow}" in shown, shown
    assert not any(name in block for name in group.name.values()), block
