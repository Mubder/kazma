"""The memory tidy-up's own records: its runs, its proposals, its rejections.

A tidy-up run (:mod:`kazma_core.memory.tidy_propose`) reads one space's
memory graph, asks the install's model what to clean up, and writes what it
proposes here. Nothing changes the memory until the person accepts a
proposal on the Memory page and applies it (:mod:`kazma_core.memory.tidy_apply`).

Three tables:

- ``memory_tidy_proposals`` (``memory_state.db``): one row per proposal --
  its kind (:data:`KINDS`), the entity it is about, its target (a type, the
  other entity of a link or a merge), the ids of the facts it touches and the
  model's one-line reason. Never a fact's text: the page reads the facts by
  id when it shows them, so a fact forgotten since simply is not there.
- ``memory_tidy_rejections`` (``memory_state.db``): what the person said no
  to, as a salted hash of the proposal (:func:`fingerprint`) -- never its
  text -- so a later run does not propose it again, forgotten things or not.
- ``memory_tidy_runs`` (``memory_ops.db``, with the memory task queue: work,
  not memory): each run's state, progress, spend and caps. Ids, counts and
  codes only.

**Forgetting is final** (AGENTS.md §15 I). The proposals live in the memory
database on purpose: every forget is journaled first and marks the memory
database it changed (``forget_journal.mark_applied``), on its own path and
again when it is replayed over a restored older copy. That mark drops the
forgetting space's open and accepted proposals (:func:`drop_after_forget`):
a proposal's reason was written from what the model read, and the model read
the memory as it was. A run writes its proposals only if no forget was
journaled since it read (:func:`write_proposals`, inside one ``BEGIN
IMMEDIATE``): a forget made while the model was thinking ends the run
"outdated", with nothing stored.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "KINDS",
    "LINK_PREDICATES",
    "OPEN_STATES",
    "PROPOSAL_STATES",
    "RUN_STATES",
    "TYPES",
    "Proposal",
    "decide",
    "drop_after_forget",
    "drop_run",
    "fingerprint",
    "forget_space",
    "list_proposals",
    "open_ops",
    "open_state",
    "prune",
    "rejected_fingerprints",
    "write_proposals",
]

#: What a proposal does, in the order the page shows them.
#: ``type``: give an entity its kind; ``major``: mark it one the person's life
#: is organised around; ``link``: connect it to the thing it belongs to (from
#: facts already stored); ``merge``: join a duplicate into another;
#: ``retire``: end its facts (kept as history); ``forget``: forget its facts
#: (final) -- the sensitive ones always.
KINDS: tuple[str, ...] = ("type", "major", "link", "merge", "retire", "forget")

#: The entity types a proposal may give: the ones the memory map draws
#: (``memory_console.js``, ``_V2G_TYPE_TOKENS``) and the catalog names
#: (``memory.console.etype_*``). A place is ``location``, the type extraction
#: already gives one.
TYPES: tuple[str, ...] = ("person", "location", "project", "tool", "organization", "event", "concept")

#: The only predicates a proposed link may carry: structure, never a
#: statement about the person (§15 H). A link is filed as a model reading
#: (``llm_inferred``), between two things that are not the person.
LINK_PREDICATES: tuple[str, ...] = ("part_of", "member_of", "works_at", "located_in", "uses", "about")

#: ``open``: waiting for the person; ``accepted``: the person said yes and it
#: waits to be applied; ``rejected``; ``applied``; ``failed``: the operation
#: refused or failed; ``stale``: what it was about changed before it applied.
PROPOSAL_STATES: tuple[str, ...] = ("open", "accepted", "rejected", "applied", "failed", "stale")
OPEN_STATES: tuple[str, ...] = ("open", "accepted")

#: ``running``; ``done``; ``capped`` (a spend cap stopped it, what it found is
#: kept); ``cancelled``; ``failed``; ``outdated`` (a forget was made while it
#: ran: nothing stored); ``interrupted`` (the process ended under it).
RUN_STATES: tuple[str, ...] = ("running", "done", "capped", "cancelled", "failed", "outdated", "interrupted")
_RUN_ENDED = ("done", "capped", "cancelled", "failed", "outdated", "interrupted")

#: A proposal's reason, at most (one line, the model's words or a rule's code).
REASON_MAX = 300
#: Open proposals one space keeps, at most; a run stops proposing past it.
OPEN_MAX = 2000
#: Decided proposals are kept this long, for the page's "done" counts.
DECIDED_KEEP_S = 30 * 86400.0
#: Ended runs kept per space (the newest).
RUNS_KEPT = 20

_schema_ready: set[str] = set()
_schema_lock = threading.Lock()


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone() is not None


def open_state() -> sqlite3.Connection:
    """The memory database. Its schema is made only when the tidy-up's table
    is missing (a database from before it): a read on a ready database
    writes nothing (a memory GET is write-free, AGENTS.md §35)."""
    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.memory.schema_v2 import ensure_primary_schema
    from kazma_core.paths import primary_memory_db

    path = str(primary_memory_db())
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    with _schema_lock:
        if path not in _schema_ready:
            if not _has_table(conn, "memory_tidy_proposals"):
                ensure_primary_schema(conn)
                _schema_ready.add(path)
                return conn
            _schema_ready.add(path)
    apply_sqlite_pragmas(conn)
    return conn


def open_ops() -> sqlite3.Connection:
    """The memory operations database, as :func:`open_state` (its schema
    made only when the run table is missing). Autocommit: each statement is
    its own transaction (AGENTS.md §35)."""
    from kazma_core.config_store import apply_sqlite_pragmas
    from kazma_core.memory.schema_v2 import ensure_ops_schema
    from kazma_core.paths import memory_ops_db

    path = str(memory_ops_db())
    conn = sqlite3.connect(path, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    with _schema_lock:
        if path not in _schema_ready:
            if not _has_table(conn, "memory_tidy_runs"):
                ensure_ops_schema(conn)
            _schema_ready.add(path)
    apply_sqlite_pragmas(conn)
    conn.isolation_level = None
    return conn


def fingerprint(tenant: str, kind: str, entity_id: str, target: str = "", predicate: str = "") -> str:
    """A proposal as a salted hash (the space is the salt, as
    ``forget._entity_sha`` salts an entity's id): what a rejection keeps.
    A merge is one whichever way round it was put; a link likewise."""
    a, b = str(entity_id or ""), str(target or "")
    if kind in ("merge", "link") and b < a:
        a, b = b, a
    raw = "\x1f".join((str(tenant or ""), kind, a, b, str(predicate or "") if kind == "link" else ""))
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class Proposal:
    """One proposal a run makes (before it is stored)."""

    kind: str
    entity_id: str
    target: str = ""
    predicate: str = ""
    fact_ids: tuple[str, ...] = ()
    reason: str = ""
    source: str = "model"
    #: A fact shaped like a credential or describing one: the page shows its
    #: facts masked (``tidy_graph.masked``).
    sensitive: bool = False

    def key(self, tenant: str) -> str:
        return fingerprint(tenant, self.kind, self.entity_id, self.target, self.predicate)


# ── runs (memory_ops.db) ───────────────────────────────────────────────────


def start_run(tenant: str, asker: str, *, model: str, max_tokens: int, max_cost_usd: float) -> str | None:
    """A new run's id, or None when the space has one running already (one
    at a time per space). The check and the insert are one transaction.
    Blocking."""
    import os

    run_id = "tr_" + uuid.uuid4().hex[:16]
    now = time.time()
    conn = open_ops()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            busy = conn.execute(
                "SELECT 1 FROM memory_tidy_runs WHERE tenant_id = ? AND status = 'running' LIMIT 1", (tenant,)
            ).fetchone()
            if busy:
                conn.execute("ROLLBACK")
                return None
            conn.execute(
                "INSERT INTO memory_tidy_runs (id, tenant_id, asker, status, model, started_at, progress_at, "
                "max_tokens, max_cost_usd, owner_pid) VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?, ?)",
                (run_id, tenant, asker or "", model[:200], now, now, int(max_tokens), float(max_cost_usd),
                 os.getpid()),
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return run_id


def update_run(run_id: str, **fields: Any) -> None:
    """Set *fields* of run *run_id* (``progress_at`` stamped now). Blocking."""
    allowed = {"status", "model", "batches_done", "batches_total", "calls", "tokens", "cost_usd", "cost_known",
               "proposed", "stop_reason", "ended_at"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    sets["progress_at"] = time.time()
    cols = ", ".join(f"{k} = ?" for k in sets)
    conn = open_ops()
    try:
        conn.execute(f"UPDATE memory_tidy_runs SET {cols} WHERE id = ?", (*sets.values(), run_id))  # nosec B608 - column names from the allowed set
    finally:
        conn.close()


def end_run(run_id: str, status: str, *, reason: str = "", **fields: Any) -> None:
    """End run *run_id* with *status* (one of :data:`RUN_STATES`) -- only a
    run still running: an ended run keeps the state it ended with."""
    if status not in _RUN_ENDED:
        raise ValueError(f"not an end state: {status!r}")
    now = time.time()
    allowed = {"batches_done", "batches_total", "calls", "tokens", "cost_usd", "cost_known", "proposed"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    sets.update(status=status, stop_reason=reason[:80], ended_at=now, progress_at=now)
    cols = ", ".join(f"{k} = ?" for k in sets)
    conn = open_ops()
    try:
        conn.execute(f"UPDATE memory_tidy_runs SET {cols} WHERE id = ? AND status = 'running'",  # nosec B608 - fixed column names
                     (*sets.values(), run_id))
    finally:
        conn.close()


def ask_cancel(run_id: str, tenant: str) -> bool:
    """Ask run *run_id* of *tenant* to stop at its next step; whether it is
    running. Blocking."""
    conn = open_ops()
    try:
        cur = conn.execute("UPDATE memory_tidy_runs SET cancel_asked = 1 WHERE id = ? AND tenant_id = ? "
                           "AND status = 'running'", (run_id, tenant))
        return bool(cur.rowcount)
    finally:
        conn.close()


def cancel_asked(run_id: str) -> bool:
    """Whether someone asked run *run_id* to stop. Blocking."""
    conn = open_ops()
    try:
        row = conn.execute("SELECT cancel_asked FROM memory_tidy_runs WHERE id = ?", (run_id,)).fetchone()
        return bool(row and row[0])
    finally:
        conn.close()


_RUN_COLUMNS = ("id", "tenant_id", "asker", "status", "model", "started_at", "progress_at", "ended_at",
                "batches_done", "batches_total", "calls", "tokens", "cost_usd", "cost_known", "max_tokens",
                "max_cost_usd", "proposed", "cancel_asked", "stop_reason", "owner_pid")


def get_run(run_id: str, tenant: str | None = None) -> dict[str, Any] | None:
    """Run *run_id* (of *tenant* when given), or None. Blocking."""
    conn = open_ops()
    try:
        row = conn.execute(
            f"SELECT {', '.join(_RUN_COLUMNS)} FROM memory_tidy_runs WHERE id = ? AND (? IS NULL OR tenant_id = ?)",  # nosec B608 - fixed columns
            (run_id, tenant, tenant),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def latest_run(tenant: str) -> dict[str, Any] | None:
    """*tenant*'s newest run, or None. Blocking."""
    conn = open_ops()
    try:
        row = conn.execute(
            f"SELECT {', '.join(_RUN_COLUMNS)} FROM memory_tidy_runs WHERE tenant_id = ? "  # nosec B608 - fixed columns
            "ORDER BY started_at DESC LIMIT 1", (tenant,),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def runs_for_supervision(now: float, window_s: float) -> list[dict[str, Any]]:
    """The runs the run supervisor lists: running ones, and those that ended
    within *window_s*. Read only (``connect_read_only``): a supervisor pass
    never writes. Blocking."""
    import os

    from kazma_core.db.sqlite_session import connect_read_only
    from kazma_core.paths import memory_ops_db

    path = memory_ops_db(create=False)
    if not os.path.exists(path):
        return []
    conn = connect_read_only(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            f"SELECT {', '.join(_RUN_COLUMNS)} FROM memory_tidy_runs WHERE status = 'running' "  # nosec B608 - fixed columns
            "OR (ended_at IS NOT NULL AND ended_at >= ?) ORDER BY started_at DESC LIMIT 100",
            (now - window_s,),
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        raise
    finally:
        conn.close()
    return [dict(r) for r in rows]


def interrupt_left_runs() -> int:
    """At start: a run this process does not drive was cut by the process
    that drove it ending -- say so (``interrupted``) instead of "running"
    forever. Only runs of another process (a run started in this one before
    the call is its own). Blocking."""
    import os

    now = time.time()
    conn = open_ops()
    try:
        cur = conn.execute(
            "UPDATE memory_tidy_runs SET status = 'interrupted', stop_reason = 'process_ended', ended_at = ?, "
            "progress_at = ? WHERE status = 'running' AND owner_pid != ?", (now, now, os.getpid()))
        return int(cur.rowcount or 0)
    finally:
        conn.close()


# ── proposals (memory_state.db) ────────────────────────────────────────────


def _journal_seq_since(tenant: str, since_seq: int) -> bool:
    """Whether a forget of *tenant* (or one naming no space) was journaled
    after *since_seq*. Raises when the journal cannot be read: the caller
    then stores nothing (forgetting is final; a guess is not)."""
    from kazma_core.memory import forget_journal

    conn = forget_journal._connect()
    try:
        row = conn.execute(
            "SELECT 1 FROM forget_journal WHERE seq > ? AND (tenant_id = ? OR tenant_id = '') LIMIT 1",
            (int(since_seq), tenant),
        ).fetchone()
    finally:
        conn.close()
    return row is not None


def journal_seq_now() -> int:
    """The forget journal's newest sequence number (0 with none). A run
    reads it BEFORE it reads the memory. Raises when unreadable."""
    from kazma_core.memory import forget_journal

    conn = forget_journal._connect()
    try:
        row = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM forget_journal").fetchone()
    finally:
        conn.close()
    return int(row[0] or 0)


def rejected_fingerprints(tenant: str) -> set[str]:
    """What *tenant*'s person said no to (hashes). Blocking."""
    conn = open_state()
    try:
        return {str(r[0]) for r in conn.execute(
            "SELECT fingerprint FROM memory_tidy_rejections WHERE tenant_id = ?", (tenant,))}
    finally:
        conn.close()


def write_proposals(tenant: str, run_id: str, proposals: Sequence[Proposal], *, journal_seq: int) -> int | None:
    """Store *proposals* of run *run_id* for *tenant*; how many were new, or
    None when a forget was journaled since the run read the memory
    (*journal_seq*): then nothing is stored.

    One ``BEGIN IMMEDIATE``: the journal is asked inside it, so a forget
    journaled before the check is seen, and one journaled after it applies
    after this commits and drops these rows (:func:`drop_after_forget`).
    A proposal already open, or one the person rejected, is not stored again;
    an open space holds :data:`OPEN_MAX` at most. Blocking."""
    if not proposals:
        return 0
    conn = open_state()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if _journal_seq_since(tenant, journal_seq):
                conn.execute("ROLLBACK")
                return None
            rejected = {str(r[0]) for r in conn.execute(
                "SELECT fingerprint FROM memory_tidy_rejections WHERE tenant_id = ?", (tenant,))}
            held = {str(r[0]) for r in conn.execute(
                "SELECT fingerprint FROM memory_tidy_proposals WHERE tenant_id = ? AND state IN ('open', 'accepted')",
                (tenant,))}
            room = OPEN_MAX - len(held)
            now = time.time()
            added = 0
            for p in proposals:
                key = p.key(tenant)
                if key in rejected or key in held or room <= 0:
                    continue
                held.add(key)
                room -= 1
                conn.execute(
                    "INSERT INTO memory_tidy_proposals (id, tenant_id, run_id, kind, state, fingerprint, entity_id, "
                    "target, predicate, fact_ids, reason, source, sensitive, created_at) "
                    "VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("tp_" + uuid.uuid4().hex[:16], tenant, run_id, p.kind, key, p.entity_id[:200], p.target[:200],
                     p.predicate[:60], json.dumps(list(p.fact_ids)[:50]), _one_line(p.reason), p.source,
                     1 if p.sensitive else 0, now),
                )
                added += 1
            conn.execute("COMMIT")
            return added
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def _one_line(text: str) -> str:
    """A reason as stored: one line, :data:`REASON_MAX` characters."""
    flat = " ".join(str(text or "").split())
    return flat[:REASON_MAX]


_PROPOSAL_COLUMNS = ("id", "run_id", "kind", "state", "entity_id", "target", "predicate", "fact_ids", "reason",
                     "source", "sensitive", "created_at", "decided_at", "applied_at", "outcome")


def list_proposals(tenant: str, *, states: Iterable[str] = OPEN_STATES, limit: int = OPEN_MAX) -> list[dict[str, Any]]:
    """*tenant*'s proposals in *states*, oldest first. Blocking."""
    marks = [s for s in states if s in PROPOSAL_STATES]
    if not marks:
        return []
    conn = open_state()
    try:
        rows = conn.execute(
            f"SELECT {', '.join(_PROPOSAL_COLUMNS)} FROM memory_tidy_proposals WHERE tenant_id = ? "  # nosec B608 - fixed columns, placeholders only
            f"AND state IN ({','.join('?' * len(marks))}) ORDER BY created_at, id LIMIT ?",
            (tenant, *marks, int(limit)),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        item = dict(r)
        try:
            item["fact_ids"] = [str(x) for x in json.loads(item["fact_ids"] or "[]")]
        except ValueError:
            item["fact_ids"] = []
        out.append(item)
    return out


def state_counts(tenant: str) -> dict[str, int]:
    """How many of *tenant*'s proposals are in each state. Blocking."""
    conn = open_state()
    try:
        return {str(s): int(n) for s, n in conn.execute(
            "SELECT state, COUNT(*) FROM memory_tidy_proposals WHERE tenant_id = ? GROUP BY state", (tenant,))}
    finally:
        conn.close()


def decide(tenant: str, ids: Sequence[str], accept: bool, *, by: str) -> int:
    """Accept or reject *tenant*'s open proposals *ids*. An accepted one may
    still be rejected before it applies; a rejection is final, and its hash
    is kept so no later run proposes it again. How many changed. Blocking."""
    if not ids:
        return 0
    now = time.time()
    conn = open_state()
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            marks = ",".join("?" * len(ids))
            rows = conn.execute(
                f"SELECT id, fingerprint FROM memory_tidy_proposals WHERE tenant_id = ? AND id IN ({marks}) "  # nosec B608 - placeholders only
                "AND state IN ('open', 'accepted')", (tenant, *ids),
            ).fetchall()
            for r in rows:
                conn.execute(
                    "UPDATE memory_tidy_proposals SET state = ?, decided_at = ?, decided_by = ? "
                    "WHERE id = ? AND tenant_id = ?",
                    ("accepted" if accept else "rejected", now, str(by or "")[:120], r["id"], tenant),
                )
                if not accept:
                    conn.execute(
                        "INSERT OR REPLACE INTO memory_tidy_rejections (tenant_id, fingerprint, rejected_at) "
                        "VALUES (?, ?, ?)", (tenant, r["fingerprint"], now))
            conn.execute("COMMIT")
            return len(rows)
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()


def accepted(tenant: str, ids: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """*tenant*'s accepted proposals (only *ids* when given). Blocking."""
    rows = list_proposals(tenant, states=("accepted",))
    if ids is not None:
        wanted = set(ids)
        rows = [r for r in rows if r["id"] in wanted]
    return rows


def settle(tenant: str, proposal_id: str, state: str, outcome: str) -> bool:
    """Record what applying accepted proposal *proposal_id* did: ``applied``,
    ``failed`` or ``stale``, with an outcome code. Only an accepted one
    (a proposal a forget dropped meanwhile stays gone). Blocking."""
    if state not in ("applied", "failed", "stale"):
        raise ValueError(f"not a settled state: {state!r}")
    now = time.time()
    conn = open_state()
    try:
        cur = conn.execute(
            "UPDATE memory_tidy_proposals SET state = ?, outcome = ?, applied_at = ? "
            "WHERE id = ? AND tenant_id = ? AND state = 'accepted'",
            (state, str(outcome or "")[:120], now, proposal_id, tenant),
        )
        conn.commit()
        return bool(cur.rowcount)
    finally:
        conn.close()


def still_accepted(tenant: str, proposal_id: str) -> bool:
    """Whether *proposal_id* is still accepted (a forget drops it). Blocking."""
    conn = open_state()
    try:
        return conn.execute(
            "SELECT 1 FROM memory_tidy_proposals WHERE id = ? AND tenant_id = ? AND state = 'accepted'",
            (proposal_id, tenant),
        ).fetchone() is not None
    finally:
        conn.close()


def drop_run(tenant: str, run_id: str) -> int:
    """An outdated run's open proposals go (a forget's own mark took them
    too; this covers one whose effect is still pending). Blocking."""
    conn = open_state()
    try:
        cur = conn.execute("DELETE FROM memory_tidy_proposals WHERE tenant_id = ? AND run_id = ? "
                           "AND state IN ('open', 'accepted')", (tenant, run_id))
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def supersede_open(tenant: str) -> int:
    """A new run replaces the open proposals of the last one (an accepted
    one waiting to apply stays). How many went. Blocking."""
    conn = open_state()
    try:
        cur = conn.execute("DELETE FROM memory_tidy_proposals WHERE tenant_id = ? AND state = 'open'", (tenant,))
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


# ── forgetting ─────────────────────────────────────────────────────────────


def drop_after_forget(conn: sqlite3.Connection, seq: int | None) -> int:
    """Inside the transaction of a forget's effect on *conn* (the memory
    database; ``forget_journal.mark_applied`` calls it): drop the forgetting
    space's open and accepted proposals, their reasons with them. The space
    is read from the journal entry *seq*; when it cannot be, every space's
    go (a forget is never let through on a guess). How many went.

    One narrower case: a forget of facts by id (``forget.forget_fact``) whose
    every fact a rule proposal names (``source = 'rule'``: a credential-shaped
    fact, which no model was ever shown -- ``tidy_propose.rule_proposals``
    keeps it out of every batch). No reason anywhere was written from it, so
    only the open proposals naming those facts go."""
    tenant: str | None = None
    entry: tuple[str, str] | None = None
    if seq is not None:
        try:
            from kazma_core.memory import forget_journal

            jconn = forget_journal._connect()
            try:
                row = jconn.execute("SELECT tenant_id, kind, detail FROM forget_journal WHERE seq = ?",
                                    (int(seq),)).fetchone()
            finally:
                jconn.close()
            tenant = str(row[0]) if row is not None and row[0] else None
            entry = (str(row[1] or ""), str(row[2] or "")) if row is not None else None
        except sqlite3.Error:
            logger.warning("[memory_tidy] the forget journal could not be read: every space's open "
                           "tidy-up proposals are dropped", exc_info=True)
            tenant = None
    try:
        unseen = _facts_no_model_saw(conn, tenant, entry) if tenant is not None and entry else None
        if unseen:
            n = 0
            for fid in unseen:
                n += int(conn.execute(
                    "DELETE FROM memory_tidy_proposals WHERE tenant_id = ? AND state = 'open' AND EXISTS "
                    "(SELECT 1 FROM json_each(fact_ids) WHERE value = ?)", (tenant, fid)).rowcount or 0)
            return n
        if tenant is None:
            cur = conn.execute("DELETE FROM memory_tidy_proposals WHERE state IN ('open', 'accepted')")
        else:
            cur = conn.execute(
                "DELETE FROM memory_tidy_proposals WHERE tenant_id = ? AND state IN ('open', 'accepted')", (tenant,))
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0  # a copy from before the tidy-up: nothing of it to drop
        raise
    n = int(cur.rowcount or 0)
    if n:
        logger.info("[memory_tidy] a forget dropped %d open tidy-up proposal(s)", n)
    return n


def _facts_no_model_saw(conn: sqlite3.Connection, tenant: str, entry: tuple[str, str]) -> list[str]:
    """The fact ids a forget by id took, when it took nothing else and a
    rule proposal names every one of them (:func:`drop_after_forget`);
    else []."""
    kind, detail = entry
    if kind != "mentions":
        return []
    try:
        data = json.loads(detail or "{}")
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    facts = [str(f) for f in data.get("facts") or [] if f]
    others = {k: v for k, v in data.items() if k not in ("facts", "archived")}
    if not facts or any(v for v in others.values()):
        return []
    for fid in facts:
        if conn.execute(
                "SELECT 1 FROM memory_tidy_proposals WHERE tenant_id = ? AND source = 'rule' AND EXISTS "
                "(SELECT 1 FROM json_each(fact_ids) WHERE value = ?) LIMIT 1", (tenant, fid)).fetchone() is None:
            return []
    return facts


def forget_space(conn: sqlite3.Connection, tenant: str) -> int:
    """Erase every proposal and rejection of *tenant* (a space erased).
    The caller commits."""
    n = int(conn.execute("DELETE FROM memory_tidy_proposals WHERE tenant_id = ?", (tenant,)).rowcount or 0)
    conn.execute("DELETE FROM memory_tidy_rejections WHERE tenant_id = ?", (tenant,))
    return n


# ── retention ──────────────────────────────────────────────────────────────


def prune(now: float | None = None) -> dict[str, int]:
    """Decided proposals older than :data:`DECIDED_KEEP_S` go (their reason
    with them); ended runs past the newest :data:`RUNS_KEPT` per space go.
    A rejection's hash stays (it is what keeps a "no" a no). Blocking."""
    at = float(now if now is not None else time.time())
    conn = open_state()
    try:
        cur = conn.execute(
            "DELETE FROM memory_tidy_proposals WHERE state NOT IN ('open', 'accepted') "
            "AND COALESCE(applied_at, decided_at, created_at) < ?", (at - DECIDED_KEEP_S,))
        conn.commit()
        proposals = int(cur.rowcount or 0)
    finally:
        conn.close()
    ops = open_ops()
    try:
        cur = ops.execute(
            "DELETE FROM memory_tidy_runs WHERE status != 'running' AND id NOT IN ("
            "SELECT id FROM memory_tidy_runs r WHERE r.tenant_id = memory_tidy_runs.tenant_id "
            "ORDER BY started_at DESC LIMIT ?)", (RUNS_KEPT,))
        runs = int(cur.rowcount or 0)
    finally:
        ops.close()
    return {"proposals": proposals, "runs": runs}
