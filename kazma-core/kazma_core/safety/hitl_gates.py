"""HITL Gate Registry — one gate, one row, one truth.

The single source of truth for the *lifecycle* of every human-in-the-loop
approval gate across all Kazma surfaces (web SSE chat, dashboard, gateway
platforms, TUI, swarm bus, pipeline checkpoints, commitment semantic cards).
Plan SoT: ``docs/plans/HITL_GATE_REGISTRY_PLAN.md``.

Design laws (binding):

* **Decision truth lives here; execution truth lives in the checkpointer.**
  The reconciler converges them; disagreement is metered, never hidden.
* **Every transition is a single compare-and-set UPDATE.** Zero rows
  affected ⇒ :class:`TransitionConflict` carrying the row's *actual* state —
  that IS the HTTP 409 body. No lock ordering to get wrong.
* **``pending`` is the only state a card renders live buttons for.**
* **Ambiguity resolves toward showing a live card and refusing to assume
  approval** (same posture as the default-deny HITL floor).
* **Surfaces render; they never mint.** Gate transitions publish through
  :class:`GateEvents` into the EXISTING turn story (the turn journal), never
  a parallel event stream.
* This registry unifies gate *lifecycle*, not gate *policy* — the danger
  tool list SoT (``CANONICAL_DANGER_TOOLS``) is untouched.

Storage: ``kazma-data/hitl_gates.db`` (WAL + busy_timeout — house pattern).
Single-process truth, exactly like the live turn journal. Short-lived per-op
connections (same pattern as ``memory/task_queue.py`` / ``commitment/store.py``).

Sync core + thin async wrappers via ``asyncio.to_thread`` (§23 — never block
the SelectorEventLoop).

Kill-switch: ``KAZMA_GATE_REGISTRY=0`` (env, checked live) reverts readers
to legacy derivation. Execution decisions require durable recording and
remain paused while the registry is disabled.

**The record keeps no credential** (2026-11-11). :func:`register_gate` is the
one writer of a row's call: it stores the arguments as an approval card shows
them (``security.approval_args``), the payload with every call's arguments
masked, the message through the same redactor, and ``args_digest`` -- the
hash of the REAL arguments, which the swarm bus card and the Swarm page show
and which twin matching compares (two calls that differ only in a hidden
secret are two calls). Rows an older build wrote are redacted once when the
schema is opened (:func:`_redact_stored_rows`), their digest taken from the
arguments they held. Execution reads the checkpoint, never this row (§30 A).
Gate: ``tests/test_gate_records_keep_no_credentials.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field, asdict
from typing import Any, Callable

logger = logging.getLogger(__name__)

__all__ = [
    "GATE_STATES",
    "LIVE_STATES",
    "GateRow",
    "TransitionConflict",
    "GateEvents",
    "gate_events",
    "gate_registry_enabled",
    "make_gate_id",
    "ensure_gate_schema",
    "register_gate",
    "claim_gate",
    "mark_resuming",
    "settle_gate",
    "fail_gate",
    "supersede_gate",
    "end_gate",
    "CHAT_GONE_FATES",
    "chat_gone_fate",
    "ended_fate",
    "set_db_path_for_tests",
    "gate_for",
    "live_gates",
    "display_gates",
    "pending_gates",
    "recorded_decision_count",
    "gate_outcomes_since",
    "expire_due_gates",
    "timeout_gate",
    "boot_sweep",
    "boot_sweep_async",
    "register_gate_async",
    "claim_gate_async",
    "mark_resuming_async",
    "settle_gate_async",
    "gate_for_async",
    "live_gates_async",
    "display_gates_async",
    "pending_gates_async",
    "expire_due_gates_async",
]

# ── states / transitions ────────────────────────────────────────────────────

GATE_STATES = (
    "pending",     # waiting for a human — the ONLY buttoned state
    "claimed",     # a decision was recorded (CAS winner)
    "resuming",    # the graph/bus resume is in flight
    "settled",     # terminal — outcome in `decision`/`outcome`
    "timeout",     # terminal — TTL expired unanswered (auto-deny posture)
    "superseded",  # terminal — same execution pause re-emitted under a new id
    "error",       # terminal — resume raised; user was told
)

#: States that mean "this gate still matters" (turn must stay open).
LIVE_STATES = ("pending", "claimed", "resuming")

#: Legal CAS transitions: from-state -> allowed to-states.
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("claimed", "timeout", "superseded", "settled"),
    "claimed": ("resuming", "timeout", "settled", "error"),
    "resuming": ("settled", "error"),
}

_DEFAULT_TTL_SECONDS = 30 * 60  # 30 min — matches session grant scale


class TransitionConflict(Exception):
    """A CAS transition affected 0 rows.

    Carries the row's *actual* state (and decision, when claimed) so callers
    can build an honest 409 body without a second read race.
    """

    def __init__(
        self,
        gate_id: str,
        expected: str,
        actual: str | None,
        decision: str = "",
        actor: str = "",
    ) -> None:
        self.gate_id = gate_id
        self.expected = expected
        self.actual = actual  # None = row does not exist
        self.decision = decision
        self.actor = actor
        super().__init__(
            f"gate {gate_id}: expected state={expected!r}, actual={actual!r}"
        )


@dataclass
class GateRow:
    """One approval gate. ``gate_id`` prefers the LangGraph interrupt id."""

    gate_id: str
    thread_id: str
    tool: str
    mechanism: str = "graph"  # graph | swarm_bus | pipeline | semantic
    kind: str = "security"    # security | semantic_clarify | semantic_confirm
    alias_id: str = ""        # pre-pause hash id when it differs (two-id window)
    tenant_id: str = ""
    session_id: str = ""
    turn_id: str = ""
    #: The account whose work asked (Spaces S1-21); stamped by
    #: :func:`register_gate` from the bound scope. Empty: none was bound.
    asker: str = ""
    #: A writer passes the REAL arguments; :func:`register_gate` stores them
    #: as a card shows them and keeps their hash in ``args_digest``.
    args_json: str = "{}"
    args_digest: str = ""
    message: str = ""
    payload_json: str = "{}"
    state: str = "pending"
    decision: str = ""        # approve | deny | yolo | option:<id> | orphaned…
    actor: str = ""
    supersedes: str = ""
    #: Why something other than the gate's own work ended it: its chat went
    #: away (a ``kazma_ui.chat_runs_end.REASONS`` code, :func:`end_gate`).
    #: The decision a person recorded stays in ``decision``; this says it was
    #: not carried out to its end (:func:`chat_gone_fate`).
    ended_reason: str = ""
    created_at: float = field(default_factory=time.time)
    claimed_at: float | None = None
    settled_at: float | None = None
    expires_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def is_live(self) -> bool:
        return self.state in LIVE_STATES

    def args(self) -> dict[str, Any]:
        try:
            v = json.loads(self.args_json or "{}")
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    def payload(self) -> dict[str, Any]:
        try:
            v = json.loads(self.payload_json or "{}")
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}


# ── kill-switch (live-read; mirrors get_hitl_config) ───────────────────────


def gate_registry_enabled() -> bool:
    """Live check of the ``KAZMA_GATE_REGISTRY`` kill-switch (default ON)."""
    raw = (os.environ.get("KAZMA_GATE_REGISTRY") or "").strip().lower()
    if raw in ("0", "false", "off", "no"):
        return False
    return True


# ── db plumbing ─────────────────────────────────────────────────────────────

_db_path_override: str | None = None
_schema_ready: str | None = None
_schema_lock = threading.Lock()
# Serialize register/claim so a native-id row and a hash-id row for the
# SAME pause cannot both insert (SSE scan + ensure_paused_gate race,
# 2026-09-02: two dashboard cards, one Approve 409s "No longer pending").
_write_lock = threading.Lock()


def _db_path() -> str:
    if _db_path_override:
        return _db_path_override
    from kazma_core.paths import hitl_gates_db

    return hitl_gates_db()


def set_db_path_for_tests(path: str | None) -> None:
    """Point the registry at a different file (tests only)."""
    global _db_path_override, _schema_ready
    _db_path_override = path
    _schema_ready = None


def _connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path if path is not None else _db_path(), timeout=10.0)
    conn.row_factory = sqlite3.Row
    try:
        from kazma_core.config_store import apply_sqlite_pragmas

        apply_sqlite_pragmas(conn)
    except Exception:  # pragma: no cover — pragmas are best-effort
        pass
    return conn


_SCHEMA = """
CREATE TABLE IF NOT EXISTS hitl_gates (
  gate_id      TEXT PRIMARY KEY,
  alias_id     TEXT NOT NULL DEFAULT '',
  thread_id    TEXT NOT NULL,
  tenant_id    TEXT NOT NULL DEFAULT '',
  asker        TEXT NOT NULL DEFAULT '',
  session_id   TEXT NOT NULL DEFAULT '',
  turn_id      TEXT NOT NULL DEFAULT '',
  mechanism    TEXT NOT NULL DEFAULT 'graph',
  kind         TEXT NOT NULL DEFAULT 'security',
  tool         TEXT NOT NULL,
  args_json    TEXT NOT NULL DEFAULT '{}',
  args_digest  TEXT NOT NULL DEFAULT '',
  message      TEXT NOT NULL DEFAULT '',
  payload_json TEXT NOT NULL DEFAULT '{}',
  state        TEXT NOT NULL DEFAULT 'pending',
  decision     TEXT NOT NULL DEFAULT '',
  actor        TEXT NOT NULL DEFAULT '',
  supersedes   TEXT NOT NULL DEFAULT '',
  ended_reason TEXT NOT NULL DEFAULT '',
  created_at   REAL NOT NULL,
  claimed_at   REAL,
  settled_at   REAL,
  expires_at   REAL
);
CREATE INDEX IF NOT EXISTS idx_gates_thread ON hitl_gates(thread_id, state);
CREATE INDEX IF NOT EXISTS idx_gates_state  ON hitl_gates(state, expires_at);
CREATE INDEX IF NOT EXISTS idx_gates_alias  ON hitl_gates(alias_id) WHERE alias_id != '';
"""


def ensure_gate_schema() -> None:
    """Initialize the active registry again when the data directory changes."""
    global _schema_ready
    path = _db_path()
    if _schema_ready == path:
        return
    with _schema_lock:
        if _schema_ready == path:
            return
        conn = _connect(path)
        try:
            conn.executescript(_SCHEMA)
            from kazma_core.db.sqlite_columns import add_missing_columns

            add_missing_columns(conn, "hitl_gates", [
                ("args_digest", "TEXT NOT NULL DEFAULT ''"),
                ("asker", "TEXT NOT NULL DEFAULT ''"),
                ("ended_reason", "TEXT NOT NULL DEFAULT ''"),
            ])
            conn.commit()
            _redact_stored_rows(conn)
            _schema_ready = path
        finally:
            conn.close()


#: A row's arguments and payload are bounded AFTER they are masked: cut first,
#: a JSON text no longer parses and its secret-named members are not found.
_ARGS_MAX = 20_000
_PAYLOAD_MAX = 40_000
_MESSAGE_MAX = 2_000
#: Rows redacted per transaction when an older build's rows are converted.
_REDACT_BATCH = 500


def _masked_message(text: str) -> str:
    """A row's free text (a card's message, a resume's error), credentials
    masked -- it can quote the call."""
    from kazma_core.security.approval_args import redact_text

    return redact_text(text)[:_MESSAGE_MAX]


def _record_view(tool: str, args_json: str, payload_json: str, message: str) -> tuple[str, str, str, str]:
    """``(args_json, args_digest, payload_json, message)`` as a row keeps them:
    the arguments as an approval card shows them, the digest of the REAL
    arguments, the payload and message with every credential masked."""
    from kazma_core.security.approval_args import (
        arguments_digest,
        redacted_arguments_json,
        redacted_gate_payload,
    )

    raw = args_json if args_json is not None else ""
    shown = redacted_arguments_json(tool, raw) or ""
    return (
        shown[:_ARGS_MAX],
        arguments_digest(raw),
        redacted_gate_payload(payload_json)[:_PAYLOAD_MAX],
        _masked_message(message),
    )


def _redact_stored_rows(conn: sqlite3.Connection) -> int:
    """Redact the rows an older build stored raw; how many were converted.

    A row with no ``args_digest`` was written before the record kept no
    credential: its digest is taken from the arguments it holds (the real
    ones), then they are masked. Idempotent: a converted row has a digest and
    is never read here again; the update names the values it read, so a
    concurrent write (``fail_gate``'s message) is never overwritten.
    """
    converted = 0
    while True:
        rows = conn.execute(
            "SELECT gate_id, tool, args_json, payload_json, message FROM hitl_gates "
            "WHERE args_digest = '' LIMIT ?",
            (_REDACT_BATCH,),
        ).fetchall()
        if not rows:
            break
        progressed = 0
        with conn:
            for r in rows:
                args_json, digest, payload_json, message = _record_view(
                    r["tool"], r["args_json"], r["payload_json"], r["message"],
                )
                cur = conn.execute(
                    "UPDATE hitl_gates SET args_json = ?, args_digest = ?, payload_json = ?, "
                    "message = ? WHERE gate_id = ? AND args_digest = '' AND args_json = ? "
                    "AND payload_json = ? AND message = ?",
                    (args_json, digest, payload_json, message, r["gate_id"],
                     r["args_json"], r["payload_json"], r["message"]),
                )
                progressed += cur.rowcount or 0
        converted += progressed
        if not progressed:
            break  # every row changed under us; the next open converts them
    if converted:
        logger.info("[HitlGates] redacted the arguments of %d stored gate row(s)", converted)
    return converted


# ── event hook (renders into the EXISTING turn story — never a new stream) ─


class GateEvents:
    """Tiny synchronous fan-out for gate transitions.

    Subscribers are called in-line with ``(event, GateRow)`` where event is
    one of ``gate_pending`` / ``gate_claimed`` / ``gate_resuming`` /
    ``gate_settled`` (settled covers timeout/superseded/error too — the row's
    ``state`` disambiguates). In the web app the subscriber updates the
    ``hitl`` part of the gate's turn in the turn journal — the SAME
    TurnDocument the browser is already tailing. Subscribers must never
    raise into the registry; failures are logged and swallowed.
    """

    def __init__(self) -> None:
        self._subs: list[Callable[[str, GateRow], None]] = []
        self._lock = threading.Lock()

    def subscribe(self, fn: Callable[[str, GateRow], None]) -> None:
        with self._lock:
            if fn not in self._subs:
                self._subs.append(fn)

    def unsubscribe(self, fn: Callable[[str, GateRow], None]) -> None:
        with self._lock:
            try:
                self._subs.remove(fn)
            except ValueError:
                pass

    def publish(self, event: str, row: GateRow) -> None:
        # Every transition of every mechanism publishes here, once: the gate
        # counter is recorded here, not by the web path's bridge, which saw
        # the chat's gates only (2026-11, FA-257).
        try:
            from kazma_core.metrics import record_hitl_gate

            record_hitl_gate(row.state, row.mechanism)
        except (ImportError, ValueError):  # a metric must never fail a transition
            logger.debug("[HitlGates] gate metric not recorded", exc_info=True)
        with self._lock:
            subs = list(self._subs)
        for fn in subs:
            try:
                fn(event, row)
            except Exception:
                logger.exception("[HitlGates] subscriber failed on %s", event)


gate_events = GateEvents()


# ── id helpers ──────────────────────────────────────────────────────────────


def make_gate_id(thread_id: str, tool: str, args: Any = None, *, seq: int = 0) -> str:
    """Deterministic fallback id when no native interrupt id exists yet."""
    try:
        args_repr = json.dumps(args, sort_keys=True, default=str) if args else ""
    except Exception:
        args_repr = str(args)
    h = hashlib.sha256(
        f"{thread_id}|{tool}|{args_repr}|{seq}".encode("utf-8", "replace")
    ).hexdigest()[:16]
    return f"gate-{h}"


def _row_to_gate(r: sqlite3.Row) -> GateRow:
    return GateRow(
        gate_id=r["gate_id"],
        alias_id=r["alias_id"],
        thread_id=r["thread_id"],
        tenant_id=r["tenant_id"],
        asker=r["asker"],
        session_id=r["session_id"],
        turn_id=r["turn_id"],
        mechanism=r["mechanism"],
        kind=r["kind"],
        tool=r["tool"],
        args_json=r["args_json"],
        args_digest=r["args_digest"],
        message=r["message"],
        payload_json=r["payload_json"],
        state=r["state"],
        decision=r["decision"],
        actor=r["actor"],
        supersedes=r["supersedes"],
        ended_reason=r["ended_reason"],
        created_at=r["created_at"],
        claimed_at=r["claimed_at"],
        settled_at=r["settled_at"],
        expires_at=r["expires_at"],
    )


# ── core API (sync) ─────────────────────────────────────────────────────────


def _stamp_whose(gate: GateRow) -> None:
    """Stamp whose work asked on a new gate row (Spaces S1-21): the account
    bound now, always; and once Spaces is enforced the bound space when the
    writer named no tenant. A writer's own tenant is kept (the swarm names its
    task's, a bridge gate the request's). No I/O."""
    from kazma_core.spaces.scope import bound_asker, current_scope, spaces_enforced

    if not gate.asker:
        gate.asker = bound_asker() or ""
    if not gate.tenant_id and spaces_enforced():
        bound = current_scope()
        if bound is not None:
            gate.tenant_id = bound.space_id


def register_gate(gate: GateRow, *, ttl_seconds: float | None = None) -> GateRow:
    """Insert a gate row, idempotent on BOTH ``gate_id`` and ``alias_id``.

    A lookup by either id lands on the same row — this is what closes the
    two-id window (hash id pre-pause, LangGraph id post-pause) so one pause
    can never draw two cards.

    If a row already exists under the ``alias_id`` with a provisional (hash)
    ``gate_id`` and the caller now knows the real id, the row is UPGRADED to
    the real ``gate_id`` in place (the alias keeps pointing at it).

    Returns the canonical row (existing or newly created). Publishes
    ``gate_pending`` only on a genuinely new row.
    """
    ensure_gate_schema()
    now = time.time()
    if gate.expires_at is None:
        if ttl_seconds is not None:
            ttl = ttl_seconds
        else:
            ttl = _DEFAULT_TTL_SECONDS
            try:
                from kazma_core.agent.task_runtime_config import (
                    approval_wait_hours,
                    task_runtime_enabled,
                )

                if gate.thread_id and task_runtime_enabled():
                    from kazma_core.agent.task_ledger import get_ledger_store

                    led = get_ledger_store().active_for(gate.thread_id)
                    if led is not None and led.task_id and led.task_state in ("running", "waiting"):
                        ttl = float(approval_wait_hours()) * 3600.0
            except (RuntimeError, ValueError, OSError, sqlite3.Error, LookupError):
                logger.debug("[hitl_gates] task TTL lookup skipped", exc_info=True)
        gate.expires_at = now + ttl if ttl and ttl > 0 else None
    # The row keeps the call as a card shows it, and the hash of the real
    # arguments -- before any lookup, so twins are matched by that hash. A row
    # this function already converted keeps its digest (masking twice changes
    # nothing; hashing the masked text would).
    shown, digest, gate.payload_json, gate.message = _record_view(
        gate.tool, gate.args_json, gate.payload_json, gate.message,
    )
    _stamp_whose(gate)
    gate.args_json, gate.args_digest = shown, (gate.args_digest or digest)
    created = False
    with _write_lock:
        conn = _connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = _lookup_live_gate(conn, gate)
            if existing is not None:
                if gate.alias_id and existing.gate_id == gate.alias_id:
                    # Row was registered under the provisional (hash) id and
                    # we now know the real id — upgrade in place; the old id
                    # becomes the alias so lookups by either id still land here.
                    conn.execute(
                        "UPDATE hitl_gates SET gate_id = ?, alias_id = ? WHERE gate_id = ?",
                        (gate.gate_id, existing.gate_id, existing.gate_id),
                    )
                    conn.commit()
                    existing.alias_id = existing.gate_id
                    existing.gate_id = gate.gate_id
                else:
                    conn.commit()
                return existing
            # Terminal collision under a HASH id: a NEW pause for the same
            # tool+args (the user asked again after a timeout/deny) must get
            # a fresh row — a settled row must not eat the new question.
            cur = conn.execute(
                "SELECT * FROM hitl_gates WHERE gate_id = ?", (gate.gate_id,)
            )
            r = cur.fetchone()
            if r is not None:
                existing = _row_to_gate(r)
                if existing.is_live and not _askers_differ(existing, gate):
                    conn.commit()
                    return existing
                if existing.is_live:
                    # Another person's live card under this id (a hash id is
                    # the same for both): a row of its own, which no lookup
                    # by the other person's id lands on.
                    gate.alias_id = ""
                    gate.gate_id = f"{gate.gate_id}-r{int(now * 1000) % 1_000_000}"
                elif gate.gate_id.startswith("gate-"):
                    gate.alias_id = gate.gate_id
                    gate.gate_id = f"{gate.gate_id}-r{int(now * 1000) % 1_000_000}"
                else:
                    conn.commit()
                    return existing
            # 3) genuinely new
            gate.created_at = now
            conn.execute(
                """INSERT INTO hitl_gates
                   (gate_id, alias_id, thread_id, tenant_id, asker, session_id, turn_id,
                    mechanism, kind, tool, args_json, args_digest, message, payload_json,
                    state, decision, actor, supersedes,
                    created_at, claimed_at, settled_at, expires_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    gate.gate_id, gate.alias_id, gate.thread_id, gate.tenant_id, gate.asker,
                    gate.session_id, gate.turn_id, gate.mechanism, gate.kind,
                    gate.tool, gate.args_json, gate.args_digest, gate.message, gate.payload_json,
                    gate.state, gate.decision, gate.actor, gate.supersedes,
                    gate.created_at, gate.claimed_at, gate.settled_at,
                    gate.expires_at,
                ),
            )
            conn.commit()
            created = True
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise
        finally:
            conn.close()
    if created:
        gate_events.publish("gate_pending", gate)
    return gate


def _no_arguments(args_json: str | None) -> bool:
    text = (args_json or "").strip()
    return not text or text in ("{}", "null")


def _row_digest(row: GateRow) -> str:
    """The hash of a row's REAL arguments. A row an older build wrote and the
    schema pass has not converted yet holds them raw: hash what it holds."""
    if row.args_digest:
        return row.args_digest
    from kazma_core.security.approval_args import arguments_digest

    return arguments_digest(row.args_json)


def _same_pause_args(a: GateRow, b: GateRow) -> bool:
    """True when two rows carry the same non-empty tool args (twin pause).

    Compared by the digest of the real arguments, never by the stored text:
    that text is masked, and two calls that differ only in a hidden secret
    are two calls.
    """
    if _no_arguments(a.args_json) or _no_arguments(b.args_json):
        return False
    return _row_digest(a) == _row_digest(b)


def _askers_differ(a: GateRow, b: GateRow) -> bool:
    """True when the two rows name different people (Spaces S2-05): their
    cards are two questions, whatever else they share. The hash id
    (``make_gate_id``: thread, tool, arguments) is the same for two members
    of a shared chat asking for the same call, and matched as one pause the
    second person's card was recorded on the first one's row -- answered by
    the wrong person, and resumed as them. A row that names nobody is the
    same pause registered again from a context with no person bound."""
    return bool(a.asker and b.asker and a.asker != b.asker)


def _lookup_live_gate(conn: sqlite3.Connection, gate: GateRow) -> GateRow | None:
    """Find an already-live row for this pause (id, alias, or same args), of
    the same person (:func:`_askers_differ`)."""
    candidates = [x for x in (gate.alias_id, gate.gate_id) if x]
    for cid in candidates:
        cur = conn.execute(
            "SELECT * FROM hitl_gates WHERE gate_id = ? OR (alias_id != '' AND alias_id = ?) "
            "ORDER BY CASE WHEN state IN ('pending','claimed','resuming') THEN 0 ELSE 1 END, "
            "created_at DESC",
            (cid, cid),
        )
        for r in cur.fetchall():
            existing = _row_to_gate(r)
            if existing.is_live and not _askers_differ(existing, gate):
                return existing
    if not (gate.thread_id and gate.tool):
        return None
    if gate.mechanism != "graph":
        # Only a graph pause is registered twice (hash id, then LangGraph's).
        # Each bus request is minted fresh (``SafetyMiddleware._ask_the_bus``,
        # the registry bridge), never a second registration of one pause: two
        # identical calls asking at once are two requests. Matched as twins,
        # the second request's id became the first row's alias, and its
        # outcome was recorded on the first request's row (2026-10-14).
        return None
    cur = conn.execute(
        "SELECT * FROM hitl_gates WHERE thread_id = ? AND tool = ? "
        "AND state IN ('pending','claimed','resuming') ORDER BY created_at ASC",
        (gate.thread_id, gate.tool),
    )
    for r in cur.fetchall():
        existing = _row_to_gate(r)
        if _askers_differ(existing, gate):
            continue
        if gate.gate_id and existing.gate_id == gate.gate_id:
            return existing
        if gate.alias_id and existing.gate_id == gate.alias_id:
            return existing
        if existing.alias_id and existing.alias_id in (gate.gate_id, gate.alias_id):
            return existing
        if _same_pause_args(existing, gate):
            if not existing.alias_id and gate.gate_id != existing.gate_id:
                conn.execute(
                    "UPDATE hitl_gates SET alias_id = ? WHERE gate_id = ?",
                    (gate.gate_id, existing.gate_id),
                )
                existing.alias_id = gate.gate_id
            return existing
    return None


# Columns _cas may set — the CAS helper interpolates COLUMN NAMES into SQL
# (values are always bound parameters); a whitelist keeps a future caller from
# ever turning a payload key into SQL.
_CAS_COLUMNS = frozenset(
    {"decision", "actor", "claimed_at", "settled_at", "message", "supersedes", "ended_reason"}
)


def _cas(
    conn: sqlite3.Connection,
    gate_id: str,
    from_state: str,
    to_state: str,
    sets: dict[str, Any],
) -> bool:
    bad = set(sets) - _CAS_COLUMNS
    if bad:
        raise ValueError(f"_cas: illegal column(s) {sorted(bad)}")
    cols = "".join(f", {k} = ?" for k in sets)
    sql = f"UPDATE hitl_gates SET state = ?{cols} WHERE gate_id = ? AND state = ?"
    cur = conn.execute(sql, (to_state, *sets.values(), gate_id, from_state))
    conn.commit()
    return cur.rowcount > 0


def _conflict(conn: sqlite3.Connection, gate_id: str, expected: str) -> TransitionConflict:
    cur = conn.execute(
        "SELECT state, decision, actor FROM hitl_gates WHERE gate_id = ?", (gate_id,)
    )
    r = cur.fetchone()
    if r is None:
        return TransitionConflict(gate_id, expected, None)
    return TransitionConflict(gate_id, expected, r["state"], r["decision"], r["actor"])


def claim_gate(gate_id: str, decision: str, actor: str, *, allow_reclaim: bool = True) -> GateRow:
    """CAS ``pending → claimed``. Exactly one winner.

    Idempotent: re-claiming an already-claimed gate with the SAME decision
    returns the row (HTTP 200 semantics). A DIFFERENT decision — or any
    other state — raises :class:`TransitionConflict` (the 409 body).
    """
    ensure_gate_schema()
    conn = _connect()
    try:
        ok = _cas(
            conn, gate_id, "pending", "claimed",
            {"decision": decision, "actor": actor, "claimed_at": time.time()},
        )
        if not ok:
            conflict = _conflict(conn, gate_id, "pending")
            if (
                allow_reclaim and conflict.actual in ("claimed", "resuming")
                and conflict.decision == decision
            ):
                row = _get(conn, gate_id)
                if row is not None:
                    return row
            raise conflict
        row = _get(conn, gate_id)
    finally:
        conn.close()
    assert row is not None
    _supersede_pending_twins(row)
    gate_events.publish("gate_claimed", row)
    return row


def _supersede_pending_twins(claimed: GateRow) -> None:
    """Drop the hash-id ghost of a pause we just claimed under the native id."""
    if not claimed.thread_id or not claimed.tool:
        return
    if claimed.mechanism != "graph":
        return  # each bus request is its own, never a ghost (_lookup_live_gate)
    conn = _connect()
    try:
        cur = conn.execute(
            "SELECT * FROM hitl_gates WHERE thread_id = ? AND tool = ? "
            "AND state = 'pending' AND gate_id != ?",
            (claimed.thread_id, claimed.tool, claimed.gate_id),
        )
        twins = [_row_to_gate(r) for r in cur.fetchall()]
    finally:
        conn.close()
    for other in twins:
        if _askers_differ(other, claimed):
            # Another person's identical card in the same chat is their own
            # question (the S2-05 second review: claiming one member's card
            # superseded the other's, unanswered).
            continue
        same_id = bool(
            (claimed.alias_id and other.gate_id == claimed.alias_id)
            or (other.alias_id and other.alias_id in (claimed.gate_id, claimed.alias_id))
        )
        same_args = _same_pause_args(other, claimed)
        if same_id or same_args:
            supersede_gate(other.gate_id, claimed.gate_id)


def mark_resuming(gate_id: str) -> GateRow:
    """CAS ``claimed → resuming`` (the graph drive started)."""
    ensure_gate_schema()
    conn = _connect()
    try:
        ok = _cas(conn, gate_id, "claimed", "resuming", {})
        if not ok:
            conflict = _conflict(conn, gate_id, "claimed")
            if conflict.actual == "resuming":  # idempotent repeat
                row = _get(conn, gate_id)
                if row is not None:
                    return row
            raise conflict
        row = _get(conn, gate_id)
    finally:
        conn.close()
    assert row is not None
    gate_events.publish("gate_resuming", row)
    return row


def settle_gate(gate_id: str, outcome: str = "") -> GateRow:
    """Terminal ``→ settled`` from any live state (idempotent on settled)."""
    ensure_gate_schema()
    conn = _connect()
    try:
        now = time.time()
        for from_state in ("resuming", "claimed", "pending"):
            sets: dict[str, Any] = {"settled_at": now}
            if outcome:
                sets["decision"] = outcome
            if _cas(conn, gate_id, from_state, "settled", sets):
                row = _get(conn, gate_id)
                break
        else:
            conflict = _conflict(conn, gate_id, "live")
            if conflict.actual in ("settled", "timeout", "superseded", "error"):
                row = _get(conn, gate_id)
                if row is not None:
                    return row  # already terminal — idempotent, no re-emit
            raise conflict
    finally:
        conn.close()
    assert row is not None
    gate_events.publish("gate_settled", row)
    return row


def fail_gate(gate_id: str, error: str = "") -> GateRow:
    """Terminal ``→ error`` from claimed/resuming (resume raised)."""
    ensure_gate_schema()
    conn = _connect()
    try:
        now = time.time()
        for from_state in ("resuming", "claimed"):
            if _cas(
                conn, gate_id, from_state, "error",
                # A resume's error can quote the call: masked like the row.
                {"settled_at": now, "message": _masked_message(error) if error else ""},
            ):
                row = _get(conn, gate_id)
                break
        else:
            conflict = _conflict(conn, gate_id, "claimed|resuming")
            if conflict.actual == "error":
                row = _get(conn, gate_id)
                if row is not None:
                    return row
            raise conflict
    finally:
        conn.close()
    assert row is not None
    gate_events.publish("gate_settled", row)
    return row


def supersede_gate(gate_id: str, new_gate_id: str) -> GateRow | None:
    """Terminal ``pending → superseded`` (same pause re-emitted, new id)."""
    ensure_gate_schema()
    conn = _connect()
    try:
        ok = _cas(
            conn, gate_id, "pending", "superseded",
            {"settled_at": time.time(), "supersedes": new_gate_id},
        )
        row = _get(conn, gate_id) if ok else None
    finally:
        conn.close()
    if row is not None:
        gate_events.publish("gate_settled", row)
    return row


#: What became of a gate's call when its chat went away (:func:`end_gate`),
#: by the decision on record; each is worded in the UI's catalog
#: (``runs.gate_fate.<fate>``) and counted by the daily digest:
#:
#: * ``not_needed`` -- nobody had answered it; its call did not run;
#: * ``not_run`` -- approved, and taken before its call started: it did not run;
#: * ``cut`` -- approved, and its call's drive had started: it may have run;
#: * ``denied`` -- denied: its call did not run (whatever carried the denial
#:   on was cut, which is no failure of the denial);
#: * ``expired`` -- nobody answered in time (the watchdog's deny): it did not run.
CHAT_GONE_FATES = ("not_needed", "not_run", "cut", "denied", "expired")


def chat_gone_fate(state: str, decision: str, actor: str, *, drove: bool) -> str:
    """What became of a gate in *state* (a live one) when its chat went away
    (:data:`CHAT_GONE_FATES`): by the decision on record, and *drove* --
    whether the drive that carries the decision out had started
    (``kazma_ui.chat_runs_end.begin_drive``). No I/O."""
    if state == "pending":
        return "not_needed"
    if expired_unanswered(actor):
        return "expired"
    if str(decision or "").lower().startswith("deny"):
        return "denied"
    return "cut" if drove else "not_run"


def end_gate(gate_id: str, from_state: str, *, outcome: str = "", reason: str = "", drove: bool = False,
             words: dict[str, str] | None = None) -> GateRow | None:
    """End a live gate whose chat went away (``kazma_ui.chat_runs_end``), in
    ONE compare-and-set from exactly *from_state*, so a decision a person
    records meanwhile is never overwritten (D2). What its call became
    (:func:`chat_gone_fate`) decides the row:

    * ``pending`` -> ``settled`` with *outcome* as its decision (nobody
      decided it);
    * a recorded decision is KEPT in ``decision`` (and ``actor``), and the
      row is ``settled`` -- unless the approved call's drive had started
      (*drove*): then ``error``, as its call may have run (``cut``).

    *reason* (why the chat went away) is kept in ``ended_reason``, so no
    reader takes an approval whose call never ran for one that did; the row's
    message is ``words[fate]`` (the fate in words). None when the row was not
    in *from_state* -- another writer moved it first, and what it wrote
    stands (the caller reads it again)."""
    if from_state not in ("pending", "claimed", "resuming"):
        raise ValueError(f"end_gate: not a live state {from_state!r}")
    ensure_gate_schema()
    conn = _connect()
    try:
        held = _get(conn, gate_id)
        if held is None or held.state != from_state:
            return None
        fate = chat_gone_fate(from_state, held.decision, held.actor, drove=drove)
        to_state = "error" if fate == "cut" else "settled"
        sets: dict[str, Any] = {"settled_at": time.time(), "ended_reason": reason}
        if from_state == "pending" and outcome:
            sets["decision"] = outcome
        said = (words or {}).get(fate, "")
        if said:
            sets["message"] = _masked_message(said)
        row = _get(conn, gate_id) if _cas(conn, gate_id, from_state, to_state, sets) else None
    finally:
        conn.close()
    if row is not None:
        gate_events.publish("gate_settled", row)
    return row


def _get(conn: sqlite3.Connection, gate_id: str) -> GateRow | None:
    cur = conn.execute("SELECT * FROM hitl_gates WHERE gate_id = ?", (gate_id,))
    r = cur.fetchone()
    return _row_to_gate(r) if r is not None else None


def gate_for(gate_id: str) -> GateRow | None:
    """Fetch by gate_id OR alias_id (either id lands on the same row)."""
    ensure_gate_schema()
    conn = _connect()
    try:
        row = _get(conn, gate_id)
        if row is not None:
            return row
        cur = conn.execute(
            "SELECT * FROM hitl_gates WHERE alias_id != '' AND alias_id = ? "
            "ORDER BY CASE WHEN state IN ('pending','claimed','resuming') THEN 0 ELSE 1 END, "
            "created_at DESC",
            (gate_id,),
        )
        r = cur.fetchone()
        return _row_to_gate(r) if r is not None else None
    finally:
        conn.close()


def live_gates(thread_id: str) -> list[GateRow]:
    """All non-terminal gates on a thread, oldest first.

    Any row here ⇒ the turn stays OPEN (no "done" while a question is
    outstanding — the silence rule).
    """
    ensure_gate_schema()
    conn = _connect()
    try:
        cur = conn.execute(
            f"SELECT * FROM hitl_gates WHERE thread_id = ? AND state IN "
            f"({','.join('?' * len(LIVE_STATES))}) ORDER BY created_at ASC",
            (thread_id, *LIVE_STATES),
        )
        return [_row_to_gate(r) for r in cur.fetchall()]
    finally:
        conn.close()


def display_gates(thread_id: str) -> list[GateRow]:
    """Live questions plus failed resumes overriding stale transcript stamps.

    ``live_gates`` remains the lifecycle reader. Error rows are terminal,
    but readers must not label their old part Approved after a crash.
    """
    ensure_gate_schema()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM hitl_gates WHERE thread_id = ? "
            "AND state IN ('pending','claimed','resuming','error') ORDER BY created_at ASC",
            (thread_id,),
        ).fetchall()
        return [_row_to_gate(row) for row in rows]
    finally:
        conn.close()


def thread_decisions(
    thread_id: str, *, turn_ids: list[str] | None = None, space: str | None = None,
) -> list[dict[str, Any]] | None:
    """Every approval row for one thread, oldest first, including settled ones.

    ``live_gates`` and ``display_gates`` leave settled decisions out. The
    decision and the actor are who decided (§30). ``None`` when the registry
    file is not there: a missing file is not an empty history. Does not
    create the database and does not migrate it. A file
    that cannot be read as it stands raises ``NotReadableError``. *turn_ids* and
    *space* (the row's ``tenant_id``) narrow the read. Arguments, payloads
    and who asked are not returned; the message is the row's own text,
    already redacted when it was stored.
    """
    if not str(thread_id or "").strip():
        return None
    from pathlib import Path

    from kazma_core.db.sqlite_session import NotReadableError, connect_read_only
    from kazma_core.diagnostic_scope import DiagnosticWriteRefused
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    if _db_path_override:
        path = Path(_db_path_override)
    else:
        from kazma_core.paths import hitl_gates_db

        path = Path(hitl_gates_db(create=False))
    if not path.is_file():
        return None
    try:
        conn = connect_read_only(path)
        try:
            conn.row_factory = sqlite3.Row
            columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(hitl_gates)")}
            if "gate_id" not in columns:
                raise NotReadableError("hitl_gates")
            where = "thread_id = ?"
            args: list[Any] = [thread_id]
            if turn_ids is not None:
                if "turn_id" not in columns:
                    raise NotReadableError("hitl_gates")
                if not turn_ids:
                    return []
                where += " AND turn_id IN (" + ", ".join("?" for _ in turn_ids) + ")"
                args.extend(turn_ids)
            if space is not None:
                if "tenant_id" not in columns:
                    raise NotReadableError("hitl_gates")
                if space == OWNER_SPACE_ID:
                    where += " AND (tenant_id = ? OR tenant_id = '' OR tenant_id IS NULL)"
                else:
                    where += " AND tenant_id = ?"
                args.append(space)
            rows = conn.execute(
                "SELECT * FROM hitl_gates WHERE " + where + " ORDER BY created_at ASC",
                args,
            ).fetchall()
            gates = [_row_to_gate(row) for row in rows]
        finally:
            conn.close()
    except DiagnosticWriteRefused:
        raise
    except NotReadableError:
        raise
    except (sqlite3.Error, OSError, ValueError, TypeError, LookupError, UnicodeError) as exc:
        logger.warning("[HitlGates] a thread's decisions could not be read (%s)", type(exc).__name__)
        raise NotReadableError("hitl_gates") from exc
    return [
        {
            "gate_id": gate.gate_id,
            "tool": gate.tool,
            "state": gate.state,
            "decision": gate.decision,
            "actor": gate.actor,
            "created_at": gate.created_at,
            "claimed_at": gate.claimed_at,
            "settled_at": gate.settled_at,
            "message": gate.message,
        }
        for gate in gates
    ]


def recorded_decision_count() -> int:
    """How many approval questions the registry holds a decision for.

    The security report reads it: the registry is where an approval is
    recorded (who decided, what, when). ``kazma self-check`` counts on a
    read-only live connection (``sqlite_session.connect_read_only``) and
    does not create the file.
    """
    from kazma_core.diagnostic_scope import self_check_reading

    if self_check_reading():
        from pathlib import Path

        path = Path(_db_path())
        if not path.is_file():
            raise FileNotFoundError(path.name)
        from kazma_core.db.sqlite_session import connect_read_only

        conn = connect_read_only(path)  # the live registry: never immutable, never created
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute("SELECT COUNT(*) FROM hitl_gates WHERE decision != ''").fetchone()
            return int(row[0] if row is not None else 0)
        finally:
            conn.close()
    ensure_gate_schema()
    conn = _connect()
    try:
        return int(conn.execute("SELECT COUNT(*) FROM hitl_gates WHERE decision != ''").fetchone()[0])
    finally:
        conn.close()


def gate_outcomes_since(since: float) -> dict[str, int]:
    """How the approval questions asked since *since* ended, counted.

    One row is one question (§30), so this is what the daily digest shows.
    It counted "HITL interrupt" log lines instead, and the WebSocket wrote
    one more each time a page connected while a question waited. A
    ``superseded`` row is the same pause under its second id and is not
    counted. Keys: ``error`` (the answer's resume failed), ``timeout`` (the
    row's state, or a question nobody answered that the watchdog settled as
    ``deny``: :func:`expired_unanswered`), the recorded decision
    (``approve``, ``deny``, ``orphaned`` ...), else ``waiting``. An approved
    question whose chat went away (``ended_reason``, :func:`end_gate`) is
    ``not_run`` (taken before its call started) or ``cut`` (its call may
    have run) -- never ``approve`` for a call that did not run, and never a
    failed resume; a denied or expired one is counted as denied or expired.
    """
    ensure_gate_schema()
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT state, decision, actor, ended_reason FROM hitl_gates "
            "WHERE created_at >= ? AND state != 'superseded'",
            (since,),
        ).fetchall()
    finally:
        conn.close()
    counts: dict[str, int] = {}
    for state, decision, actor, ended_reason in rows:
        fate = ended_fate(state, decision, actor, ended_reason)
        if fate:
            outcome = _DIGEST_KEY.get(fate) or decision or fate
        elif state in ("error", "timeout") or expired_unanswered(actor):
            outcome = "timeout" if state != "error" else "error"
        else:
            outcome = decision or "waiting"
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


#: The digest's key for each fate (``not_needed`` keeps its decision:
#: ``not_needed`` or ``cleared``).
_DIGEST_KEY = {"expired": "timeout", "denied": "deny", "cut": "cut", "not_run": "not_run"}


def ended_fate(state: str, decision: str, actor: str, ended_reason: str) -> str:
    """What became of the call of a gate its chat's going away ended
    (:data:`CHAT_GONE_FATES`), read from the row :func:`end_gate` left; ""
    for a gate that is live or ended another way. No I/O."""
    if not ended_reason or state in LIVE_STATES:
        return ""
    low = str(decision or "").lower()
    if not low or low in ("not_needed", "cleared"):
        return "not_needed"
    if expired_unanswered(actor):
        return "expired"
    if low.startswith("deny"):
        return "denied"
    return "cut" if state == "error" else "not_run"


#: Who settles a question nobody answered in time (kazma_ui.hitl_timeout).
#: The registry records it as ``deny`` so the tool does not run; the actor is
#: what says nobody decided.
TIMEOUT_ACTOR = "watchdog:timeout"


def expired_unanswered(actor: str | None) -> bool:
    """True when a gate was settled by a watchdog, not by a person.

    The daily digest counted these as denials: "approved 51, denied 3" on
    2026-11-01, two of the three being questions nobody saw in time.
    """
    return str(actor or "").startswith("watchdog:")


def pending_gates(tenant_id: str | None = None, *, limit: int = 200) -> list[GateRow]:
    """All ``pending`` gates (the dashboard/pending-approvals query)."""
    ensure_gate_schema()
    conn = _connect()
    try:
        if tenant_id is None:
            cur = conn.execute(
                "SELECT * FROM hitl_gates WHERE state = 'pending' "
                "ORDER BY created_at ASC LIMIT ?",
                (limit,),
            )
        else:
            cur = conn.execute(
                "SELECT * FROM hitl_gates WHERE state = 'pending' AND tenant_id = ? "
                "ORDER BY created_at ASC LIMIT ?",
                (tenant_id, limit),
            )
        return [_row_to_gate(r) for r in cur.fetchall()]
    finally:
        conn.close()


def timeout_gate(gate_id: str) -> GateRow | None:
    """``pending → timeout`` for one gate whose owner's deadline passed with
    no answer (a swarm-bus request, SW-S04): a timeout is its own outcome,
    never a "deny". None when the gate was not pending."""
    ensure_gate_schema()
    conn = _connect()
    try:
        if not _cas(conn, gate_id, "pending", "timeout", {"settled_at": time.time()}):
            return None
        row = _get(conn, gate_id)
    finally:
        conn.close()
    if row is not None:
        gate_events.publish("gate_settled", row)
    return row


def expire_due_gates(now: float | None = None) -> list[GateRow]:
    """TTL sweep: live gates past ``expires_at`` → ``timeout`` (auto-deny).

    Each expiry is emitted so the card visibly times out everywhere at once.
    """
    ensure_gate_schema()
    now = now if now is not None else time.time()
    expired: list[GateRow] = []
    conn = _connect()
    try:
        cur = conn.execute(
            f"SELECT gate_id, state FROM hitl_gates WHERE state IN "
            f"({','.join('?' * len(LIVE_STATES))}) "
            "AND expires_at IS NOT NULL AND expires_at <= ?",
            (*LIVE_STATES, now),
        )
        targets = [(r["gate_id"], r["state"]) for r in cur.fetchall()]
        for gid, st in targets:
            if _cas(conn, gid, st, "timeout", {"settled_at": now}):
                row = _get(conn, gid)
                if row is not None:
                    expired.append(row)
    finally:
        conn.close()
    for row in expired:
        gate_events.publish("gate_settled", row)
    if expired:
        logger.info("[HitlGates] expired %d gate(s) to timeout", len(expired))
    return expired


#: How long a decided gate is kept (2026-11, FA-141): the registry kept every
#: question ever asked. A live gate (pending, claimed, resuming) is never
#: removed; the daily digest and the weekly report read the last week.
DECIDED_RETENTION_DAYS = 90
#: Rows removed in one pass, so one pass never holds the file for long.
_PRUNE_BATCH = 5000


def prune_decided_gates(now: float | None = None, *, days: int = DECIDED_RETENTION_DAYS) -> int:
    """Remove decided gates past *days*; how many were removed."""
    ensure_gate_schema()
    cutoff = (now if now is not None else time.time()) - days * 86400
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM hitl_gates WHERE gate_id IN (SELECT gate_id FROM hitl_gates "
                f"WHERE state NOT IN ({','.join('?' * len(LIVE_STATES))}) "
                "AND COALESCE(settled_at, claimed_at, created_at) < ? LIMIT ?)",
                (*LIVE_STATES, cutoff, _PRUNE_BATCH),
            )
            return int(cur.rowcount or 0)
    finally:
        conn.close()


# ── async wrappers (§23 — the server loop must never block) ────────────────


async def register_gate_async(gate: GateRow, *, ttl_seconds: float | None = None) -> GateRow:
    return await asyncio.to_thread(register_gate, gate, ttl_seconds=ttl_seconds)


async def claim_gate_async(gate_id: str, decision: str, actor: str, *, allow_reclaim: bool = True) -> GateRow:
    return await asyncio.to_thread(claim_gate, gate_id, decision, actor, allow_reclaim=allow_reclaim)


async def mark_resuming_async(gate_id: str) -> GateRow:
    return await asyncio.to_thread(mark_resuming, gate_id)


async def settle_gate_async(gate_id: str, outcome: str = "") -> GateRow:
    return await asyncio.to_thread(settle_gate, gate_id, outcome)


async def gate_for_async(gate_id: str) -> GateRow | None:
    return await asyncio.to_thread(gate_for, gate_id)


async def live_gates_async(thread_id: str) -> list[GateRow]:
    return await asyncio.to_thread(live_gates, thread_id)


async def display_gates_async(thread_id: str) -> list[GateRow]:
    return await asyncio.to_thread(display_gates, thread_id)


async def pending_gates_async(tenant_id: str | None = None) -> list[GateRow]:
    return await asyncio.to_thread(pending_gates, tenant_id)


async def expire_due_gates_async(now: float | None = None) -> list[GateRow]:
    return await asyncio.to_thread(expire_due_gates, now)


# ── boot sweep (reconciler rule b — crash recovery) ─────────────────────────


def boot_sweep(grace_seconds: float = 300.0) -> dict[str, int]:
    """Converge rows a dead process left behind. Run once at startup.

    * ``claimed``/``resuming`` rows older than *grace_seconds*: preserve the
      human's decision and actor, but mark execution ``error`` with an
      uncertainty notice. A recorded approval does not prove execution.
      The exclusive server owner calls with zero grace at startup: even a
      freshly claimed row belongs to the previous process.
    * ``pending`` rows are LEFT ALONE — the checkpoint pause survives a
      restart and the card must keep showing (fail toward a live card).
    * TTL expiry runs as part of the sweep.
    """
    ensure_gate_schema()
    out = {"orphaned": 0, "expired": 0}
    recovered: list[GateRow] = []
    cutoff = time.time() - max(0.0, grace_seconds)
    conn = _connect()
    try:
        cur = conn.execute(
            "SELECT gate_id, state FROM hitl_gates WHERE state IN "
            "('claimed','resuming') AND COALESCE(claimed_at, created_at) <= ?",
            (cutoff,),
        )
        targets = [(r["gate_id"], r["state"]) for r in cur.fetchall()]
        now = time.time()
        for gid, st in targets:
            if _cas(conn, gid, st, "error", {
                "settled_at": now,
                "message": (
                    "The process stopped during approval resume. The recorded decision "
                    "is preserved, but execution is unconfirmed. Verify the tool target "
                    "before starting new work; this approval will not be replayed."
                ),
            }):
                out["orphaned"] += 1
                row = _get(conn, gid)
                if row is not None:
                    recovered.append(row)
    finally:
        conn.close()
    for row in recovered:
        gate_events.publish("gate_settled", row)
    try:
        out["expired"] = len(expire_due_gates())
    except Exception:
        logger.debug("[HitlGates] boot-sweep TTL pass failed", exc_info=True)
    if out["orphaned"] or out["expired"]:
        logger.info("[HitlGates] boot sweep: %s", out)
        try:
            from kazma_core.metrics import record_hitl_gate_reconciled

            for _ in range(out["orphaned"]):
                record_hitl_gate_reconciled("orphaned")
        except Exception:
            pass
    return out


async def boot_sweep_async(grace_seconds: float = 300.0) -> dict[str, int]:
    return await asyncio.to_thread(boot_sweep, grace_seconds)
