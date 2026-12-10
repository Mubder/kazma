"""The Postgres-primary path recalls no fact this install forgot (2026-12).

With ``memory.v2.state.role: primary`` recall reads the shared Postgres copy.
Its turns were checked against this install's forgets (2026-10-13: a local
tombstone, or a turn the forget ledger names), its facts were not: a fact
forgotten here whose tombstone had not reached Postgres yet (the mirror down,
a failed push, a restored dump) was recalled as current, in either language.

Here the shared copy is a stand-in holding the facts as they were before the
forget reached it, and recall must leave out every fact this install forgot:
its own copy emptied (a forget of the turn, of everything that mentions a
word), or its turn named by the ledger before the convergence pass emptied
it, and a fact only the shared copy holds whose turn this install forgot.
A fact nobody forgot is still recalled (control); the read without the check
recalls the forgotten ones (negative control).
"""

from __future__ import annotations

import json
import time

import pytest
from kazma_core.memory import forget
from kazma_core.memory import state_backend as sb

from tests._memory_plant import open_mem


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


class _SharedCopy:
    """The Postgres copy as the mirror last saw it: a snapshot of the facts."""

    name = "stand_in_postgres"
    available = True
    write_ready = True

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows

    def _live(self, tenant_id: str) -> list[dict]:
        return [r for r in self.rows if r.get("tenant_id", "default") == tenant_id]

    def search_beliefs(self, query, *, tenant_id="default", limit=10, strict=False):
        from kazma_core.memory.query_terms import search_terms

        terms = [t.lower() for t in search_terms(query)]
        out = [r for r in self._live(tenant_id)
               if any(t in " ".join(str(r.get(k) or "") for k in ("subject", "predicate", "object")).lower()
                      for t in terms)]
        return out[:limit]

    def fetch_beliefs(self, ids, *, tenant_id="default", strict=False):
        wanted = {str(i) for i in ids}
        return [r for r in self._live(tenant_id) if str(r["id"]) in wanted]

    def search_episodes(self, *a, **k):
        return []

    def fetch_episodes(self, *a, **k):
        return []

    def episodes_between(self, *a, **k):
        return []


def _snapshot(mem) -> list[dict]:
    cols = ("id", "tenant_id", "subject", "predicate", "object", "predicate_type", "confidence",
            "structural_importance", "source_trust_weight", "valid_from", "metadata_json")
    return [dict(zip(cols, tuple(r), strict=True)) for r in mem.db.execute(
        f"SELECT {', '.join(cols)} FROM beliefs WHERE valid_until IS NULL AND invalidated_at IS NULL")]


def _fact(mem, subject, predicate, value, *, session, turn, question, uid=""):
    from kazma_core.memory.belief_mutation import mutate_belief

    out = mutate_belief(mem.db, subject, predicate, value, ops_conn=mem.ops, predicate_type="functional",
                        extraction_method="user_stated", source_session=session, source_turn=turn,
                        source_question=question, source_turn_uid=uid)
    mem.db.commit()
    assert out.get("belief_id"), out
    return str(out["belief_id"])


def _episode(session, turn, question, uid=""):
    from kazma_core.memory.dual_write import mirror_episode

    return mirror_episode(session_id=session, turn_number=turn, user_text=question, assistant_text="Noted.",
                          created_at=time.time() - 3600, metadata={"turn_uid": uid} if uid else None)


def _recalled(mem, monkeypatch, shared: _SharedCopy, question: str) -> set[str]:
    from kazma_core.memory.recall import recall

    with monkeypatch.context() as mp:
        mp.setattr(sb, "is_state_primary", lambda cfg=None: True)
        mp.setattr(sb, "get_state_backend", lambda: shared)
        # The vector index scores every candidate as close in meaning (the
        # plant's one vector): what is left out is left out for its forget.
        mp.setattr(mem.vectors, "similarities", lambda qvec, ids, **_k: {str(i): 0.9 for i in ids},
                   raising=False)
        res = recall(question, tenant_id="default", limit=10)
    return {h.id for h in res.beliefs}


def _planted(mem):
    """Facts in both languages; the shared copy is taken before any forget."""
    en_q, ar_q = "I live in Zorblaxquint City", "أكلتي المفضلة كبسة"
    _episode("th1", 1, en_q, uid="uid-en")
    _episode("th2", 1, ar_q, uid="uid-ar")
    facts = {
        "en": _fact(mem, "user", "lives_in", "Zorblaxquint City", session="th1", turn=1, question=en_q,
                    uid="uid-en"),
        "ar": _fact(mem, "user", "favorite_food", "كبسة", session="th2", turn=1, question=ar_q, uid="uid-ar"),
        "kept": _fact(mem, "user", "works_at", "Zorblaxquint Labs", session="other", turn=1,
                      question="I work at Zorblaxquint Labs"),
    }
    rows = _snapshot(mem)
    # A fact the shared copy alone holds (another install's write) whose
    # turn this install forgot, and one whose turn it did not.
    for rid, uid, predicate, value in (("b_remote_gone", "uid-remote", "favorite_beach", "Zorblaxquint Bay"),
                                       ("b_remote_kept", "uid-other", "favorite_park", "Zorblaxquint Park")):
        rows.append({"id": rid, "tenant_id": "default", "subject": "user", "predicate": predicate,
                     "object": value, "predicate_type": "functional", "confidence": 0.9, "structural_importance": 3,
                     "source_trust_weight": 1.0, "valid_from": time.time() - 3600,
                     "metadata_json": json.dumps({"turn_uid": uid})})
    return facts, _SharedCopy(rows)


def _forget_all(mem, facts):
    eid_en = mem.db.execute("SELECT id FROM episodes WHERE session_id = 'th1'").fetchone()[0]
    assert forget.forget_episode(eid_en, tenant_id="default").get("ok")
    assert forget.forget_mentions("كبسة", tenant_id="default").get("ok") is not False
    # The ledger names a turn of another chat whose facts the convergence
    # pass has not emptied yet (a restored copy, or the window before it).
    mem.db.execute(
        "INSERT INTO memory_forgotten (tenant_id, session_key, turn_number, question_sha, episode_id, "
        "forgotten_at, turn_uid) VALUES ('default', 'elsewhere', 4, '', '', ?, 'uid-remote')", (time.time(),))
    mem.db.commit()


def test_a_fact_forgotten_here_is_not_recalled_from_the_shared_copy(mem, monkeypatch):
    facts, shared = _planted(mem)
    before = _recalled(mem, monkeypatch, shared, "Zorblaxquint كبسة")
    assert {facts["en"], facts["ar"], facts["kept"], "b_remote_gone", "b_remote_kept"} <= before, before
    _forget_all(mem, facts)
    after = _recalled(mem, monkeypatch, shared, "Zorblaxquint كبسة")
    assert facts["en"] not in after and facts["ar"] not in after, after
    assert "b_remote_gone" not in after, after
    # Control: nobody forgot these.
    assert {facts["kept"], "b_remote_kept"} <= after, after


def test_a_fact_whose_turn_the_ledger_names_is_left_out_before_it_is_emptied(mem, monkeypatch):
    facts, shared = _planted(mem)
    # The ledger names the English turn (a forget journaled and not applied
    # to this copy yet): the fact is still whole here.
    mem.db.execute(
        "INSERT INTO memory_forgotten (tenant_id, session_key, turn_number, question_sha, episode_id, "
        "forgotten_at, turn_uid) VALUES ('default', 'th1', 1, '', '', ?, 'uid-en')", (time.time(),))
    mem.db.commit()
    assert mem.db.execute("SELECT object FROM beliefs WHERE id = ?", (facts["en"],)).fetchone()[0]
    after = _recalled(mem, monkeypatch, shared, "Where do I live? Zorblaxquint")
    assert facts["en"] not in after and facts["kept"] in after, after


def test_negative_control_the_read_without_the_check_recalls_them(mem, monkeypatch):
    from kazma_core.memory import recall as recall_mod

    facts, shared = _planted(mem)
    _forget_all(mem, facts)
    monkeypatch.setattr(recall_mod, "_facts_forgotten_here", lambda rows, *, tenant_id: set())
    after = _recalled(mem, monkeypatch, shared, "Zorblaxquint كبسة")
    assert {facts["en"], facts["ar"], "b_remote_gone"} <= after, after


# ── the gate: every read of the shared copy checks this install's forgets ──

import ast  # noqa: E402
from pathlib import Path  # noqa: E402

RECALL = Path(__file__).resolve().parents[1] / "kazma-core" / "kazma_core" / "memory" / "recall.py"

#: What reads the shared Postgres copy.
SHARED_READS = frozenset({"search_state_episodes", "search_state_beliefs", "state_episodes_between",
                          "fetch_episodes", "fetch_beliefs"})
#: What answers "did this install forget it?" for the rows read.
FORGET_CHECKS = frozenset({"_locally_forgotten", "_facts_forgotten_here"})
#: A reader whose rows reach a check elsewhere, and why.
DECLARED = {
    "_primary_period_rows": "its rows join _pg_primary_episodes' candidates before _locally_forgotten",
    "_merge_remote_state_hits": "the local path's top-up reads only rows this install does not hold "
                                "(a row it forgot is held here as its tombstone and skipped) and another "
                                "install wrote (state_backend.written_elsewhere)",
}


def _names_in(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            names.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            names.add(sub.attr)
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            names.add(sub.value)  # getattr(backend, "fetch_beliefs", None)
    return names


def _functions(source: str) -> list[ast.FunctionDef]:
    """The module's own functions (a nested one is part of the function it
    is in)."""
    return [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)]


def _unchecked_readers(source: str) -> list[str]:
    out = []
    for node in _functions(source):
        names = _names_in(node)
        if names & SHARED_READS and not names & FORGET_CHECKS and node.name not in DECLARED:
            out.append(node.name)
    return out


def test_every_reader_of_the_shared_copy_checks_this_installs_forgets():
    source = RECALL.read_text(encoding="utf-8")
    readers = {n.name for n in _functions(source) if _names_in(n) & SHARED_READS}
    # The readers today, so a new one is seen (a stale declaration too).
    assert {"_pg_primary_episodes", "_pg_primary_beliefs"} <= readers, sorted(readers)
    assert set(DECLARED) <= readers, sorted(set(DECLARED) - readers)
    assert _unchecked_readers(source) == []


def test_negative_control_the_fact_read_without_its_check_is_caught():
    source = RECALL.read_text(encoding="utf-8")
    old = source.replace("gone = _facts_forgotten_here(rows, tenant_id=tenant_id)", "gone = set()")
    assert old != source
    assert _unchecked_readers(old) == ["_pg_primary_beliefs"]
