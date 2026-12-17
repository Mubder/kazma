"""Task Ledger — the durable, structured source of truth for "what we're doing".

Born from the 2026-08-27 "proceed with next → git commit" incident: a
one-word continuation was resolved against CONVERSATION HISTORY, which a
mid-stream Stop had just truncated to a 158-char fragment, so the loudest
signal left in the prompt was the ambient workspace ("uncommitted changes…")
and the model resolved "next" to it. The transcript is a corruptible,
append-only narrative; it must not be the resolution surface for intent.

The Ledger replaces that with an owned, structured object:

* ``goal`` — the mission in one sentence.
* ``steps`` — the declared plan, each with status (pending/running/done/
  failed) and a one-line result.
* ``next_action`` — THE declared next step: the binding target for short
  continuation replies ("proceed", "next", "كمّل"). Extracted deterministically
  from the assistant's own closing lines and plan fences; the model can also
  maintain it with ``task_plan``.
* ``findings`` — accumulated results worth keeping (e.g. the green names).
* ``open_questions`` — unresolved forks the user should be asked about.

Lifecycle: one ACTIVE ledger per thread; a topic shift supersedes it (kept
for history). It survives restarts, refreshes, truncated replies, and new
sessions — because it lives in SQLite (WAL), not the transcript.

Resolution contract (see :func:`resolve_continuation`):
* short continuation reply + active ledger with a next_action → BOUND: the
  turn context states exactly which step "next" means (with an escape clause
  for genuinely-new tasks — mirrors the long-task continue protocol).
* continuation reply but NO declared next step → CLARIFY: the supervisor
  locks the turn to clarification-only (tools filtered out) so a misread
  costs a question, never an action.
* anything else → PASS THROUGH to the model unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kazma_core.config_store import apply_sqlite_pragmas
from kazma_core.db.sqlite_columns import add_missing_columns
from kazma_core.spaces.scope import OWNER_SPACE_ID, require_space_id
from kazma_core.spaces.threads import keys_of_space, require_thread, thread_refusal

logger = logging.getLogger(__name__)

__all__ = [
    "GIT_WRITE_RE",
    "LedgerStep",
    "MAX_EVIDENCE_SUMMARY_CHARS",
    "MAX_GOAL_PROMPT_CHARS",
    "MAX_GOAL_STORAGE_CHARS",
    "MAX_STEPS",
    "TaskLedger",
    "TaskLedgerStore",
    "TaskOfAnotherPerson",
    "another_persons_task",
    "extract_next_action",
    "format_ledger_block",
    "get_ledger_store",
    "is_git_write_command",
    "live_child_runs",
    "record_text",
    "resolve_continuation",
    "reset_ledger_store",
    "scrub_ledger_for_forget",
    "steer_running_task",
    "steered_ack_text",
]

_ACTIVE = "active"
MAX_GOAL_STORAGE_CHARS = 32_000
MAX_GOAL_PROMPT_CHARS = 6_000
MAX_STEPS = 25
MAX_EVIDENCE_SUMMARY_CHARS = 240

_CREATE = """
CREATE TABLE IF NOT EXISTS task_ledgers (
    thread_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    status TEXT NOT NULL DEFAULT 'active',
    goal TEXT NOT NULL DEFAULT '',
    next_action TEXT NOT NULL DEFAULT '',
    steps TEXT NOT NULL DEFAULT '[]',
    findings TEXT NOT NULL DEFAULT '[]',
    open_questions TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL,
    superseded_by TEXT,
    clarify_pending INTEGER NOT NULL DEFAULT 0,
    task_id TEXT NOT NULL DEFAULT '',
    task_state TEXT NOT NULL DEFAULT '',
    waiting_on TEXT NOT NULL DEFAULT '{}',
    stop_reason TEXT NOT NULL DEFAULT '',
    budget TEXT NOT NULL DEFAULT '{}',
    spend TEXT NOT NULL DEFAULT '{}',
    counters TEXT NOT NULL DEFAULT '{}',
    asker TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT '{}',
    child_runs TEXT NOT NULL DEFAULT '[]',
    stop_gen INTEGER NOT NULL DEFAULT 0,
    constraints TEXT NOT NULL DEFAULT '{}',
    steer_inbox TEXT NOT NULL DEFAULT '[]',
    task_created_at REAL NOT NULL DEFAULT 0,
    outside TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_task_ledgers_tenant ON task_ledgers(tenant_id, status);
"""

# Columns added after the table first shipped (CREATE IF NOT EXISTS will not
# add a column to an existing table; AGENTS.md §6).
_ADDED_COLUMNS = (
    ("clarify_pending", "INTEGER NOT NULL DEFAULT 0"),
    ("task_id", "TEXT NOT NULL DEFAULT ''"),
    ("task_state", "TEXT NOT NULL DEFAULT ''"),
    ("waiting_on", "TEXT NOT NULL DEFAULT '{}'"),
    ("stop_reason", "TEXT NOT NULL DEFAULT ''"),
    ("budget", "TEXT NOT NULL DEFAULT '{}'"),
    ("spend", "TEXT NOT NULL DEFAULT '{}'"),
    ("counters", "TEXT NOT NULL DEFAULT '{}'"),
    ("asker", "TEXT NOT NULL DEFAULT ''"),
    ("origin", "TEXT NOT NULL DEFAULT '{}'"),
    ("child_runs", "TEXT NOT NULL DEFAULT '[]'"),
    ("stop_gen", "INTEGER NOT NULL DEFAULT 0"),
    ("constraints", "TEXT NOT NULL DEFAULT '{}'"),
    ("steer_inbox", "TEXT NOT NULL DEFAULT '[]'"),
    ("task_created_at", "REAL NOT NULL DEFAULT 0"),
    ("outside", "TEXT NOT NULL DEFAULT '[]'"),
)


def _default_spend() -> dict[str, Any]:
    return {"steps": 0, "tokens": 0, "cost_usd": 0.0, "unpriced_calls": 0, "active_s": 0.0}


def _default_counters() -> dict[str, Any]:
    return {"no_progress": 0, "no_plan_bounce": 0, "refused": {}, "severed": {}}


def _default_constraints() -> dict[str, Any]:
    return {"read_only": False, "asked": False}


# ── Model ─────────────────────────────────────────────────────────────


#: ``LedgerStep.settled_by`` of a step the person decided against.
SETTLED_BY_PERSON = "person"

#: The reasons a plan saved before ``settled_by`` existed wrote for a step
#: the person decided against: such a plan is read as settled by them.
_PERSON_REASONS = ("Skipped by user after uncertain effect.", "read-only lock kept by user")
_PERSON_DECLINED = "the person declined "


def _settled_before(raw: dict[str, Any]) -> str:
    """``settled_by`` of a step saved before the field, from its reason."""
    reason = str(raw.get("blocked_reason") or "")
    if str(raw.get("status") or "").strip().lower() == "blocked" and (
        reason in _PERSON_REASONS or reason.startswith(_PERSON_DECLINED)
    ):
        return SETTLED_BY_PERSON
    return ""


@dataclass
class LedgerStep:
    text: str
    status: str = "pending"  # pending | running | done | blocked | failed
    result: str = ""
    id: str = ""
    kind: str = "legacy"  # read | write | external | synthesis | legacy
    opened_at_iter: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)
    blocked_reason: str = ""
    pending_claim: dict[str, Any] = field(default_factory=dict)
    #: :data:`SETTLED_BY_PERSON` when the person skipped, declined or kept it
    #: out (:meth:`TaskLedger.settle_step`): settled, never "next" again.
    settled_by: str = ""

    @property
    def title(self) -> str:
        return self.text

    @property
    def settled(self) -> bool:
        """The person decided against this step: it is not work left to do."""
        return self.status == "blocked" and self.settled_by == SETTLED_BY_PERSON

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "title": self.text,
            "text": self.text,
            "kind": self.kind,
            "status": self.status,
            "opened_at_iter": int(self.opened_at_iter or 0),
            "evidence": dict(self.evidence) if isinstance(self.evidence, dict) else {},
            "blocked_reason": str(self.blocked_reason or ""),
            "settled_by": str(self.settled_by or ""),
            "result": self.result,
        }
        if self.pending_claim:
            out["pending_claim"] = dict(self.pending_claim)
        return out

    @classmethod
    def from_dict(cls, raw: dict[str, Any], index: int = 0) -> "LedgerStep | None":
        title = str(raw.get("title") or raw.get("text") or "").strip()
        if not title:
            return None
        sid = str(raw.get("id") or f"s{index + 1}")
        kind = str(raw.get("kind") or "legacy").strip().lower() or "legacy"
        status = str(raw.get("status") or "pending").strip().lower() or "pending"
        ev = raw.get("evidence")
        claim = raw.get("pending_claim")
        return cls(
            text=title,
            status=status,
            result=str(raw.get("result") or ""),
            id=sid,
            kind=kind,
            opened_at_iter=int(raw.get("opened_at_iter") or 0),
            evidence=dict(ev) if isinstance(ev, dict) else {},
            blocked_reason=str(raw.get("blocked_reason") or ""),
            pending_claim=dict(claim) if isinstance(claim, dict) else {},
            settled_by=(str(raw.get("settled_by") or "") if "settled_by" in raw else _settled_before(raw)),
        )


@dataclass
class TaskLedger:
    thread_id: str
    goal: str = ""
    next_action: str = ""
    steps: list[LedgerStep] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    status: str = _ACTIVE
    clarify_pending: bool = False
    #: The space of the chat the plan belongs to. A ledger made before
    #: Spaces has the owner's (decision N19).
    tenant_id: str = OWNER_SPACE_ID
    updated_at: float = field(default_factory=time.time)
    superseded_by: str | None = None
    # Long-task runtime fields (Stage 2, spec section 2).
    task_id: str = ""
    task_state: str = ""
    waiting_on: dict[str, Any] = field(default_factory=dict)
    stop_reason: str = ""
    budget: dict[str, Any] = field(default_factory=dict)
    spend: dict[str, Any] = field(default_factory=_default_spend)
    counters: dict[str, Any] = field(default_factory=_default_counters)
    asker: str = ""
    origin: dict[str, Any] = field(default_factory=dict)
    child_runs: list[dict[str, Any]] = field(default_factory=list)
    stop_gen: int = 0
    constraints: dict[str, Any] = field(default_factory=_default_constraints)
    steer_inbox: list[str] = field(default_factory=list)
    task_created_at: float = 0.0
    #: What the turns that wrote the plan had read from outside
    #: (``memory.outside_source.note_stamp``, 2026-12), kinds kept for the
    #: record's life: shown again, the plan carries its tag
    #: (:func:`format_ledger_block`). ``[]``: none, or a record from before.
    outside: list[str] = field(default_factory=list)
    #: The row as this copy read it (``None`` for a ledger made in code):
    #: :meth:`TaskLedgerStore.save` writes the copy back only while the row
    #: still has this ``stop_gen`` and was not stopped since.
    _read_stop_gen: int | None = field(default=None, repr=False, compare=False)
    _read_task_state: str = field(default="", repr=False, compare=False)

    # ── mutation helpers (the ONLY sanctioned writers) ────────────────

    def set_plan(self, steps: list[str | dict[str, Any]]) -> None:
        """Update the plan.

        For legacy continuation ledgers (no ``task_id``), replaces the plan and
        resets statuses (pre-stage-2 behavior). For active runtime tasks
        (``task_id`` set), preserves status/evidence of kept steps (matched by
        id, then by title) and never drops an unfinished step.
        """
        if not self.task_id:
            new_steps: list[LedgerStep] = []
            for raw in steps:
                title = (
                    str(raw.get("title") or raw.get("text") or "").strip()
                    if isinstance(raw, dict)
                    else str(raw).strip()
                )
                if title:
                    new_steps.append(LedgerStep(text=title))
            self.steps = new_steps
            self.touch()
            return

        by_id = {s.id: s for s in self.steps if s.id}
        by_title = {s.text.strip().lower(): s for s in self.steps if s.text.strip()}
        matched_objs: set[int] = set()
        merged: list[LedgerStep] = []

        for idx, raw in enumerate(steps):
            if isinstance(raw, dict):
                sid = str(raw.get("id") or "").strip()
                title = str(raw.get("title") or raw.get("text") or "").strip()
                kind = str(raw.get("kind") or "legacy").strip().lower() or "legacy"
            else:
                sid = ""
                title = str(raw).strip()
                kind = "legacy"
            if not title:
                continue
            existing = (by_id.get(sid) if sid else None) or by_title.get(title.lower())
            if existing is not None and id(existing) not in matched_objs:
                matched_objs.add(id(existing))
                existing.text = title
                if kind != "legacy" and existing.kind == "legacy":
                    existing.kind = kind
                merged.append(existing)
            else:
                used_ids = {s.id for s in self.steps if s.id} | {s.id for s in merged if s.id}
                n = len(merged) + 1
                while f"s{n}" in used_ids:
                    n += 1
                merged.append(LedgerStep(text=title, id=sid or f"s{n}", kind=kind))

        # Never drop an unfinished step (pending or running).
        for old in self.steps:
            if id(old) not in matched_objs and old.status in ("pending", "running"):
                merged.append(old)

        self.steps = merged[:MAX_STEPS]
        self.touch()

    def declare_next(self, action: str) -> None:
        """Set the declared next action — the binding target."""
        action = str(action or "").strip()
        if action:
            self.next_action = action[:400]
            self.touch()

    def settle_step(self, step: LedgerStep, reason: str) -> None:
        """The person skipped, declined or kept out *step*: blocked and
        settled by them (:attr:`LedgerStep.settled`). A "continue" never
        goes on with it (:meth:`continuation_step`)."""
        step.status = "blocked"
        step.blocked_reason = str(reason or "")[:240]
        step.settled_by = SETTLED_BY_PERSON
        step.pending_claim = {}
        self.touch()

    def continuation_step(self) -> LedgerStep | None:
        """The step a "continue" goes on with, by its status, never by the
        declared next action's words (a model's "Now I'll email Bob" can name
        a step the person declined in other words): the running step, else
        the first pending one, else the first blocked one the person did not
        settle. None when nothing is left."""
        for wanted in ("running", "pending"):
            step = next((s for s in self.steps if s.status == wanted), None)
            if step is not None:
                return step
        return next((s for s in self.steps if s.status == "blocked" and not s.settled), None)

    def next_open_action(self) -> str:
        """What a "continue" binds to: the title of :meth:`continuation_step`
        for a plan with steps ("" when nothing is left); the declared next
        action for a record with none."""
        if self.task_id and self.steps:
            step = self.continuation_step()
            return step.text[:400] if step is not None else ""
        return self.next_action

    def mark_step(self, index: int, status: str, result: str = "") -> None:
        if 0 <= index < len(self.steps):
            self.steps[index].status = status
            if result:
                self.steps[index].result = result[:300]
            self.touch()

    def add_finding(self, finding: str) -> None:
        finding = str(finding or "").strip()
        if finding and finding not in self.findings:
            self.findings.append(finding[:300])
            self.touch()

    def add_open_question(self, question: str) -> None:
        question = str(question or "").strip()
        if question and question not in self.open_questions:
            self.open_questions.append(question[:300])
            self.touch()

    def supersede(self, by: str = "") -> None:
        self.status = "superseded"
        self.superseded_by = by[:120] or None
        self.touch()

    def complete(self) -> None:
        self.status = "done"
        self.next_action = ""
        self.touch()

    def upsert_child_run(
        self,
        kind: str,
        child_id: str,
        state: str,
        *,
        stop_gen: int | None = None,
    ) -> None:
        """Record or update a child run entry on ``self.child_runs``."""
        k = str(kind or "").strip().lower()
        cid = str(child_id or "").strip()
        st = str(state or "").strip().lower()
        if not k or not cid:
            return
        for entry in self.child_runs:
            if isinstance(entry, dict) and entry.get("kind") == k and entry.get("id") == cid:
                entry["state"] = st
                if stop_gen is not None:
                    entry["stop_gen"] = int(stop_gen)
                self.touch()
                return
        item: dict[str, Any] = {"kind": k, "id": cid, "state": st}
        if stop_gen is not None:
            item["stop_gen"] = int(stop_gen)
        self.child_runs.append(item)
        self.touch()

    def stamp(self, kinds: list[str] | tuple[str, ...]) -> None:
        """Keep what the turn writing the plan had read from outside
        (``memory.outside_source.note_stamp``): added to what earlier
        writers had, never taken away while the record lives."""
        self.outside = sorted({*self.outside, *(str(k) for k in kinds or () if str(k))})

    def touch(self) -> None:
        self.updated_at = time.time()

    # ── serialization ─────────────────────────────────────────────────

    def to_row(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "tenant_id": self.tenant_id,
            "status": self.status,
            "goal": str(self.goal or "")[:MAX_GOAL_STORAGE_CHARS],
            "next_action": self.next_action,
            "steps": json.dumps([s.to_dict() for s in self.steps[:MAX_STEPS]], ensure_ascii=False),
            "findings": json.dumps(self.findings, ensure_ascii=False),
            "open_questions": json.dumps(self.open_questions, ensure_ascii=False),
            "updated_at": self.updated_at,
            "superseded_by": self.superseded_by,
            "clarify_pending": 1 if self.clarify_pending else 0,
            "task_id": str(self.task_id or ""),
            "task_state": str(self.task_state or ""),
            "waiting_on": json.dumps(self.waiting_on or {}, ensure_ascii=False),
            "stop_reason": str(self.stop_reason or ""),
            "budget": json.dumps(self.budget or {}, ensure_ascii=False),
            "spend": json.dumps(self.spend or _default_spend(), ensure_ascii=False),
            "counters": json.dumps(self.counters or _default_counters(), ensure_ascii=False),
            "asker": str(self.asker or ""),
            "origin": json.dumps(self.origin or {}, ensure_ascii=False),
            "child_runs": json.dumps(self.child_runs or [], ensure_ascii=False),
            "stop_gen": int(self.stop_gen or 0),
            "constraints": json.dumps(self.constraints or _default_constraints(), ensure_ascii=False),
            "steer_inbox": json.dumps(self.steer_inbox or [], ensure_ascii=False),
            "task_created_at": float(self.task_created_at or 0.0),
            "outside": json.dumps(sorted(set(self.outside or [])), ensure_ascii=False),
        }

    @classmethod
    def from_row(cls, row: sqlite3.Row | dict[str, Any]) -> "TaskLedger":
        # sqlite3.Row has no .get() — normalize to a plain dict first.
        if not isinstance(row, dict):
            try:
                row = {k: row[k] for k in row.keys()}
            except (AttributeError, KeyError, TypeError):
                return cls(thread_id="")

        def _loads_list(v: Any) -> list[Any]:
            if isinstance(v, list):
                return v
            try:
                out = json.loads(v) if v else []
                return out if isinstance(out, list) else []
            except (json.JSONDecodeError, TypeError, ValueError):
                return []

        def _loads_dict(v: Any, default: dict[str, Any] | None = None) -> dict[str, Any]:
            if isinstance(v, dict):
                return dict(v)
            try:
                out = json.loads(v) if v else {}
                return out if isinstance(out, dict) else (dict(default) if default else {})
            except (json.JSONDecodeError, TypeError, ValueError):
                return dict(default) if default else {}

        parsed_steps: list[LedgerStep] = []
        for idx, item in enumerate(_loads_list(row.get("steps", "[]"))):
            if isinstance(item, dict):
                step = LedgerStep.from_dict(item, idx)
                if step is not None:
                    parsed_steps.append(step)

        spend = _default_spend()
        spend.update(_loads_dict(row.get("spend", "{}")))
        counters = _default_counters()
        counters.update(_loads_dict(row.get("counters", "{}")))
        constraints = _default_constraints()
        constraints.update(_loads_dict(row.get("constraints", "{}")))

        return cls(
            thread_id=str(row["thread_id"]),
            tenant_id=str(row.get("tenant_id") or OWNER_SPACE_ID),
            status=str(row.get("status", _ACTIVE) or _ACTIVE),
            goal=str(row.get("goal", "") or ""),
            next_action=str(row.get("next_action", "") or ""),
            steps=parsed_steps,
            findings=[str(x) for x in _loads_list(row.get("findings", "[]"))],
            open_questions=[str(x) for x in _loads_list(row.get("open_questions", "[]"))],
            updated_at=float(row.get("updated_at", 0) or 0),
            superseded_by=row.get("superseded_by"),
            clarify_pending=bool(row.get("clarify_pending", 0)),
            task_id=str(row.get("task_id", "") or ""),
            task_state=str(row.get("task_state", "") or ""),
            waiting_on=_loads_dict(row.get("waiting_on", "{}")),
            stop_reason=str(row.get("stop_reason", "") or ""),
            budget=_loads_dict(row.get("budget", "{}")),
            spend=spend,
            counters=counters,
            asker=str(row.get("asker", "") or ""),
            origin=_loads_dict(row.get("origin", "{}")),
            child_runs=[x for x in _loads_list(row.get("child_runs", "[]")) if isinstance(x, dict)],
            stop_gen=int(row.get("stop_gen", 0) or 0),
            constraints=constraints,
            steer_inbox=[str(x) for x in _loads_list(row.get("steer_inbox", "[]"))],
            task_created_at=float(row.get("task_created_at", 0) or 0),
            outside=[str(x) for x in _loads_list(row.get("outside", "[]")) if str(x)],
            _read_stop_gen=int(row.get("stop_gen", 0) or 0),
            _read_task_state=str(row.get("task_state", "") or ""),
        )


#: The columns of a record that hold its words: the plain ones, then those
#: stored as JSON (read by :func:`record_text`).
_PLAIN_TEXT_COLUMNS = ("goal", "next_action", "superseded_by")
_JSON_TEXT_COLUMNS = ("steps", "findings", "open_questions", "steer_inbox", "waiting_on")
_TEXT_COLUMNS = _PLAIN_TEXT_COLUMNS + _JSON_TEXT_COLUMNS
#: Keys whose values are Kazma's own codes, never anyone's words: a forget
#: of "running" is not a forget of every running step.
_CODE_KEYS = frozenset({"id", "kind", "status", "ref", "call_id", "opened_at_iter"})


def _words_in(value: Any, out: list[str]) -> None:
    """Every string *value* holds, nested lists and dicts walked, codes left out."""
    if isinstance(value, str):
        if value.strip():
            out.append(value)
    elif isinstance(value, dict):
        for key, inner in value.items():
            if str(key) not in _CODE_KEYS:
                _words_in(inner, out)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            _words_in(inner, out)


def record_text(row: Any) -> str:
    """A task record's words as written, one value to a line: its goal, next
    action, the message that superseded it, and every step, finding, open
    question, steer and wait it holds, decoded from their JSON. *row* is a
    ``sqlite3.Row`` or a dict with :data:`_TEXT_COLUMNS`. A column that does
    not read as JSON is read as it is stored."""
    out: list[str] = []
    for column in _PLAIN_TEXT_COLUMNS:
        _words_in(str(row[column] or ""), out)
    for column in _JSON_TEXT_COLUMNS:
        raw = row[column]
        try:
            _words_in(json.loads(raw) if raw else None, out)
        except (TypeError, ValueError):
            _words_in(str(raw or ""), out)
    return "\n".join(out)


#: A child run in one of these states has ended: nothing is left to stop.
_ENDED_CHILD_STATES = frozenset({
    "done", "partial", "error", "cancelled", "interrupted", "completed", "failed", "stopped", "timeout",
})


def live_child_runs(raw: Any) -> list[dict[str, str]]:
    """The child runs a record's ``child_runs`` (*raw*, its JSON or the list)
    names as not ended, each ``{"kind", "id"}``. A state the record never
    learned (it is written when the task waits on the child) counts as
    running: stopping a child that has ended does nothing."""
    try:
        runs = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return []
    live: list[dict[str, str]] = []
    for item in runs if isinstance(runs, list) else []:
        if not isinstance(item, dict):
            continue
        kind, cid = str(item.get("kind") or "").strip().lower(), str(item.get("id") or "").strip()
        if kind and cid and str(item.get("state") or "").strip().lower() not in _ENDED_CHILD_STATES:
            live.append({"kind": kind, "id": cid})
    return live


def _stop_children_of(thread_id: str, children: list[dict[str, str]], *, reason: str) -> None:
    """Hand the stop of a scrubbed record's *children* to where each runs
    (``task_stop.stop_children_soon``). Never raises: the record is already
    scrubbed, and a child that could not be asked to stop is said at WARNING."""
    from kazma_core.agent.task_stop import stop_children_soon

    try:
        stop_children_soon(thread_id, children, reason=reason)
    except (RuntimeError, ValueError, OSError, LookupError, TypeError, AttributeError, sqlite3.Error):
        logger.warning("[task-ledger] the child runs of thread %s were not asked to stop after its record "
                       "was scrubbed (%s)", thread_id[:12], reason, exc_info=True)


def _turn_origin() -> dict[str, str]:
    """The chat of the turn running now, where a task it makes says what
    happens to it: ``{"platform": ..., "chat": "<platform>:<id>"}`` for a
    chat app's turn, ``{"platform": "web"}`` for a web turn (its page shows
    the task; the delivery target bound for a web turn is where a reminder
    rings, not the conversation), ``{}`` outside a turn. Read from what the
    tool worker binds from the turn's routing block (``tools.send_message``).
    No I/O."""
    from kazma_core.tools.send_message import (
        get_current_delivery_target,
        get_current_platform,
        is_valid_delivery_target,
    )

    platform = str(get_current_platform() or "").strip().lower()
    if not platform:
        return {}
    origin = {"platform": platform}
    target = str(get_current_delivery_target() or "").strip()
    if is_valid_delivery_target(target) and target.split(":", 1)[0].strip().lower() == platform:
        origin["chat"] = target
    return origin


def _first_origin(ledger: TaskLedger, stored_task_id: str | None) -> None:
    """Write *ledger*'s origin where a task's is first written: the save that
    starts a task (a task id its row does not hold) takes the chat of the
    turn that made it, and a task with none yet takes it from the next turn
    of its chat that saves it. Kept after that: a later save from a page or a
    watchdog changes nothing. Outside a turn the copy's own is kept.

    2026-12: it was read (the paused notice, the unknown-outcome question
    after a restart, a child run's end note) and never written, so none of
    them reached a chat app."""
    if not ledger.task_id:
        return
    if stored_task_id == ledger.task_id and ledger.origin:
        return
    origin = _turn_origin()
    if origin:
        ledger.origin = origin


#: The task states a task does not leave (a new task replaces it).
ENDED_STATES = ("done", "stopped", "failed")


def _moved_since_read(ledger: TaskLedger, stored: Any) -> bool:
    """True when the row *ledger* was read from is gone, forgotten, has a
    newer ``stop_gen`` (a forget, an abort or a Stop) or ended since
    (``set_stopped`` keeps the generation). A copy read while its task ran,
    written after the turn marked the task done, set it running again with
    no turn behind it (2026-12: a steer's write raced the turn's end)."""
    if stored is None:
        return True
    if int(stored[0] or 0) != int(ledger._read_stop_gen or 0):
        return True
    if str(stored[1] or "") == "forgotten":
        return True
    stored_state = str(stored[2] or "")
    return stored_state in ENDED_STATES and ledger._read_task_state != stored_state


#: The inbox of a thread's task, while it lives and once it ended (``_take_inbox``).
_TAKE_INBOX = (
    "SELECT steer_inbox FROM task_ledgers WHERE thread_id = ? AND status = 'active' AND task_id = ?"
)
_TAKE_ENDED_INBOX = (
    "SELECT steer_inbox FROM task_ledgers WHERE thread_id = ? AND status = 'active' AND task_id = ? "
    "AND task_state IN ('done', 'stopped', 'failed')"
)


def _inbox(text: Any) -> list[str]:
    """A stored ``steer_inbox`` column as its list of messages."""
    try:
        out = json.loads(text) if text else []
    except (json.JSONDecodeError, TypeError, ValueError):
        return []
    return [str(x) for x in out] if isinstance(out, list) else []


# ── Store ─────────────────────────────────────────────────────────────


class TaskLedgerStore:
    """SQLite WAL store — one row per thread, tenant-scoped, never raises
    on read paths (a broken store degrades to 'no ledger')."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            from kazma_core.paths import data_dir

            db_path = data_dir() / "task_ledgers.db"
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path), timeout=5.0)
        apply_sqlite_pragmas(conn)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(_CREATE)
                add_missing_columns(conn, "task_ledgers", _ADDED_COLUMNS)
                conn.commit()
            finally:
                conn.close()

    def save(self, ledger: TaskLedger, *, unless: Callable[[], bool] | None = None) -> bool:
        """Write *ledger*'s whole row; False when nothing was written.

        *unless*: asked inside the write transaction, before the write; when
        it says False nothing is written (the start pass parks a task only
        while no turn has started on it: ``task_liveness.watching``).

        A copy read from the store is written back only while its row is as
        it was read: the same ``stop_gen``, not forgotten, and not stopped
        since. A forget, an abort or a Stop between the read and this write
        wins and the stale copy is dropped: written back, it returned the
        forgotten goal, steps and steers and set the task running again (the
        2026-12-08 review: Stop and the supervisor's step answers did). The
        check and the write are one transaction. ``stop_gen`` never goes down:
        a new ledger on a thread whose old row was scrubbed keeps the old
        generation, so a later forget still strips the checkpoint.

        A ledger of a thread of another space than the work's is not
        written (``threads.keys_of_space``; 2026-12): the row is the
        thread's, and a whole-row write replaced that space's task.

        The task's steer inbox is not the copy's to write: a row of the same
        task keeps the inbox it holds, which only :meth:`append_steer` and
        the takes change. A steer that came between a copy's read and its
        write was erased by the write (2026-12), and the person had been told
        it was added.
        """
        tid = str(ledger.thread_id)
        if not keys_of_space([tid]):
            return False
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                stored = conn.execute(
                    "SELECT stop_gen, status, task_state, task_id, steer_inbox FROM task_ledgers "
                    "WHERE thread_id = ?",
                    (tid,),
                ).fetchone()
                if unless is not None and not unless():
                    conn.rollback()
                    logger.info("[task-ledger] thread %s was not written: a turn started on it meanwhile", tid)
                    return False
                if ledger._read_stop_gen is not None and _moved_since_read(ledger, stored):
                    conn.rollback()
                    logger.info(
                        "[task-ledger] a stale copy of thread %s was not written: "
                        "it was forgotten, stopped or ended after this copy was read",
                        tid,
                    )
                    return False
                _first_origin(ledger, None if stored is None else str(stored[3] or ""))
                row = ledger.to_row()
                if stored is not None:
                    row["stop_gen"] = max(int(row["stop_gen"]), int(stored[0] or 0))
                    if str(stored[3] or "") == str(ledger.task_id or ""):
                        row["steer_inbox"] = json.dumps(_inbox(stored[4]), ensure_ascii=False)
                        ledger.steer_inbox = _inbox(stored[4])
                conn.execute(
                    "INSERT OR REPLACE INTO task_ledgers "
                    "(thread_id, tenant_id, status, goal, next_action, steps, "
                    " findings, open_questions, updated_at, superseded_by, "
                    " clarify_pending, task_id, task_state, waiting_on, stop_reason, "
                    " budget, spend, counters, asker, origin, child_runs, stop_gen, "
                    " constraints, steer_inbox, task_created_at, outside) "
                    "VALUES (:thread_id, :tenant_id, :status, :goal, :next_action, "
                    ":steps, :findings, :open_questions, :updated_at, "
                    ":superseded_by, :clarify_pending, :task_id, :task_state, "
                    ":waiting_on, :stop_reason, :budget, :spend, :counters, :asker, "
                    ":origin, :child_runs, :stop_gen, :constraints, :steer_inbox, "
                    ":task_created_at, :outside)",
                    row,
                )
                conn.commit()
            except (sqlite3.Error, TypeError, ValueError):
                # The write failed: end the transaction, then say so.
                conn.rollback()
                raise
            finally:
                conn.close()
        # The copy now matches its row, so it may be written again.
        ledger.stop_gen = int(row["stop_gen"])
        ledger._read_stop_gen = ledger.stop_gen
        ledger._read_task_state = str(ledger.task_state or "")
        return True

    def scrub_thread(
        self,
        thread_id: str,
        *,
        reason: str = "forgotten",
        runtime_only: bool = False,
        space_id: str | None = None,
    ) -> int:
        """Scrub all content columns of *thread_id*'s ledger row (Forget / abort / delete).

        When *runtime_only* is True, only rows created by the long-task runtime
        (``task_id <> ''``) are touched, leaving legacy continuation ledgers intact.

        Only a thread of the work's space (*space_id*, else the bound one) is
        scrubbed: a thread of another space is left as it is and 0 returned
        (``threads.keys_of_space``; 2026-12, a forget by another space's chat
        id stopped that space's running task and emptied its record).

        ``superseded_by`` goes too: it holds the first words of the message
        that replaced the task (2026-12: a forgotten message stayed there).

        A scrubbed record is a stopped task, and its work stops with it: each
        child run the row still names as running (research, swarm, crawl) is
        cancelled where it runs (``task_stop.stop_children_soon``, after this
        write and never waited for). A forget emptied the record and the
        children went on with a brief made from the forgotten text (2026-12).
        """
        tid = str(thread_id or "").strip()
        if not tid or not keys_of_space([tid], space_id=space_id):
            return 0
        where = "WHERE thread_id = ? AND task_id <> ''" if runtime_only else "WHERE thread_id = ?"
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    held = conn.execute("SELECT child_runs FROM task_ledgers " + where, (tid,)).fetchone()
                    cur = conn.execute(
                        "UPDATE task_ledgers SET "
                        "status = 'forgotten', goal = '', next_action = '', "
                        "steps = '[]', findings = '[]', open_questions = '[]', "
                        "steer_inbox = '[]', waiting_on = '{}', superseded_by = NULL, "
                        "task_state = CASE WHEN task_id <> '' THEN 'stopped' ELSE task_state END, "
                        "stop_reason = CASE WHEN task_id <> '' THEN ? ELSE stop_reason END, "
                        "stop_gen = stop_gen + 1, updated_at = ? "
                        + where,
                        (reason, time.time(), tid),
                    )
                    scrubbed = int(cur.rowcount or 0)
            finally:
                conn.close()
        children = live_child_runs(held[0] if held is not None else None) if scrubbed else []
        if children:
            _stop_children_of(tid, children, reason=reason)
        return scrubbed

    def set_child_run_state(self, thread_id: str, kind: str, child_id: str, state: str, *, stop_gen: int) -> bool:
        """Set one child run's state, reading the row inside the write.

        Only ``child_runs`` is written, and nothing when the row's ``stop_gen``
        is no longer *stop_gen* (a forget or a Stop since the caller read it):
        a whole-row save of a stale copy wrote forgotten text back (the 3a-3f
        review). True when the state was written."""
        tid = str(thread_id or "").strip()
        k, cid = str(kind or "").strip().lower(), str(child_id or "").strip()
        if not tid or not k or not cid or thread_refusal(tid):
            return False
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    row = conn.execute(
                        "SELECT child_runs, stop_gen FROM task_ledgers WHERE thread_id = ? AND status = 'active'",
                        (tid,),
                    ).fetchone()
                    if row is None or int(row[1] or 0) != int(stop_gen):
                        return False
                    loaded = json.loads(row[0] or "[]")
                    runs = [x for x in loaded if isinstance(x, dict)] if isinstance(loaded, list) else []
                    entry = next((x for x in runs if x.get("kind") == k and x.get("id") == cid), None)
                    if entry is None:
                        return False
                    entry["state"] = str(state or "").strip().lower()
                    conn.execute(
                        "UPDATE task_ledgers SET child_runs = ?, updated_at = ? "
                        "WHERE thread_id = ? AND status = 'active' AND stop_gen = ?",
                        (json.dumps(runs, ensure_ascii=False), time.time(), tid, int(stop_gen)),
                    )
                return True
            finally:
                conn.close()

    def set_stopped(self, thread_id: str, reason: str, *, stop_gen: int, task_id: str | None = None,
                    from_state: str | None = None) -> bool:
        """Mark the active row stopped with *reason*, writing only the stop
        fields, and nothing when ``stop_gen`` moved since *stop_gen* (a stale
        whole-row save brought forgotten text back: the 3a-3f review). With
        *task_id* / *from_state*, only while the row still holds that task in
        that state (a task ended for having no turn: ``task_liveness``)."""
        tid = str(thread_id or "").strip()
        if not tid or thread_refusal(tid):
            return False
        where = "WHERE thread_id = ? AND status = 'active' AND stop_gen = ?"
        params: list[Any] = [str(reason or "stopped"), time.time(), tid, int(stop_gen)]
        if task_id is not None:
            where += " AND task_id = ?"
            params.append(str(task_id))
        if from_state is not None:
            where += " AND task_state = ?"
            params.append(str(from_state))
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "UPDATE task_ledgers SET task_state = 'stopped', stop_reason = ?, waiting_on = '{}', "
                        "updated_at = ? " + where,
                        params,
                    )
                return cur.rowcount == 1
            finally:
                conn.close()

    # ── The steer inbox (2026-12) ──────────────────────────────────────
    #
    # A message added to a running task waits in its row's ``steer_inbox``
    # until the turn that drives the task reads it. Only these methods change
    # the inbox, each in one transaction with the check of the task's state
    # (``save`` keeps it): a steer is taken only while its task runs, the
    # turn takes what came, and what is left when the task ends is taken by
    # whoever says it was not read. Gate: tests/test_steer_reaches_a_turn.py.

    def append_steer(self, thread_id: str, task_id: str, text: str) -> bool:
        """Add *text* to the inbox of *thread_id*'s task *task_id* while it is
        still running; False when it is not (ended, waiting, replaced,
        forgotten) and nothing was written. The check and the write are one
        transaction: a steer that raced the task's end was written into a
        finished task, or set it running again (2026-12)."""
        tid = str(thread_id or "").strip()
        msg = str(text or "").strip()[:2000]
        if not tid or not task_id or not msg or thread_refusal(tid):
            return False
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                stored = conn.execute(
                    "SELECT steer_inbox FROM task_ledgers WHERE thread_id = ? AND status = 'active' "
                    "AND task_id = ? AND task_state = 'running'",
                    (tid, str(task_id)),
                ).fetchone()
                if stored is None:
                    conn.rollback()
                    return False
                conn.execute(
                    "UPDATE task_ledgers SET steer_inbox = ?, updated_at = ? WHERE thread_id = ?",
                    (json.dumps([*_inbox(stored[0]), msg], ensure_ascii=False), time.time(), tid),
                )
                conn.commit()
                return True
            except (sqlite3.Error, TypeError, ValueError):
                conn.rollback()
                raise
            finally:
                conn.close()

    def take_steers(self, thread_id: str, task_id: str) -> list[str]:
        """The messages waiting in task *task_id*'s inbox, in order, emptied
        in the same transaction: the turn driving the task reads them."""
        return self._take_inbox(thread_id, str(task_id), ended=False) if task_id else []

    def take_unread_at_end(self, thread_id: str) -> tuple[str, list[str]]:
        """``(task_id, messages)`` still in the inbox of *thread_id*'s task
        once it ended (done, stopped or failed), emptied in the same
        transaction: steers that came as the task ended, which no turn will
        read. Whoever takes them says so to the person. ``("", [])`` when
        none wait."""
        tid = str(thread_id or "").strip()
        if not tid or thread_refusal(tid):
            return "", []
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT task_id FROM task_ledgers WHERE thread_id = ? AND status = 'active' "
                    "AND task_state IN ('done', 'stopped', 'failed') AND steer_inbox NOT IN ('', '[]')",
                    (tid,),
                ).fetchone()
            finally:
                conn.close()
        if row is None or not row[0]:
            return "", []
        ended = self._take_inbox(tid, str(row[0]), ended=True)
        return (str(row[0]), ended) if ended else ("", [])

    def _take_inbox(self, thread_id: str, task_id: str, *, ended: bool) -> list[str]:
        """Read and empty the inbox of the active row's task *task_id*, in
        one transaction: while it lives, or once it ended (*ended*)."""
        tid = str(thread_id or "").strip()
        if not tid or thread_refusal(tid):
            return []
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                stored = conn.execute(
                    _TAKE_ENDED_INBOX if ended else _TAKE_INBOX,
                    (tid, str(task_id)),
                ).fetchone()
                taken = _inbox(stored[0]) if stored is not None else []
                if not taken:
                    conn.rollback()
                    return []
                conn.execute("UPDATE task_ledgers SET steer_inbox = '[]' WHERE thread_id = ?", (tid,))
                conn.commit()
                return taken
            except (sqlite3.Error, TypeError, ValueError):
                conn.rollback()
                raise
            finally:
                conn.close()

    def latest_stop_gen(self, thread_id: str) -> int:
        """Return the highest ``stop_gen`` recorded for *thread_id* (0 if none)."""
        tid = str(thread_id or "").strip()
        if not tid:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT COALESCE(MAX(stop_gen), 0) FROM task_ledgers WHERE thread_id = ?",
                    (tid,),
                ).fetchone()
                return int(row[0] or 0) if row else 0
            finally:
                conn.close()

    def scrub_matching(
        self,
        matcher: Any,
        *,
        tenant_id: str | None = None,
        reason: str = "forgotten",
        runtime_only: bool = False,
    ) -> int:
        """Scrub every ledger row whose text matches *matcher*.

        *matcher* may be a callable ``fn(text) -> truthy`` (e.g. ``pattern.search``)
        or a case-insensitive substring ``str``. With a *tenant_id*, the rows
        read are that tenant's and those with none, and each scrub is held to
        the tenant's space (:meth:`scrub_thread`): a row with no tenant is
        from before Spaces, the owner's (N19), and another space's forget by
        text emptied it.

        The text is the record's as written (:func:`record_text`), never its
        stored JSON: a line break or a tab before a word was stored as
        ``\\n`` or ``\\t`` and read as a letter of the word, so a forget by
        text kept a finding that held it, and a step's status matched a
        forget of "running" (2026-12). ``superseded_by`` is read too.
        """
        if matcher is None:
            return 0
        if isinstance(matcher, str):
            needle_low = matcher.strip().lower()
            if not needle_low:
                return 0
            pred = lambda s: needle_low in s.lower()
        elif callable(matcher):
            pred = lambda s: bool(matcher(s))
        else:
            return 0

        matched_tids: list[str] = []
        rt_filter = " AND task_id <> ''" if runtime_only else ""
        columns = "thread_id, " + ", ".join(_TEXT_COLUMNS)
        with self._lock:
            conn = self._connect()
            try:
                if tenant_id and tenant_id not in ("*", "all"):
                    rows = conn.execute(
                        f"SELECT {columns} FROM task_ledgers "  # nosec B608 - constants only
                        "WHERE (tenant_id = ? OR tenant_id = '')" + rt_filter,
                        (tenant_id,),
                    ).fetchall()
                else:
                    where = " WHERE task_id <> ''" if runtime_only else ""
                    rows = conn.execute(f"SELECT {columns} FROM task_ledgers" + where).fetchall()  # nosec B608 - constants only
                for r in rows:
                    text = record_text(r)
                    if text and pred(text):
                        matched_tids.append(str(r["thread_id"]))
            finally:
                conn.close()

        space = tenant_id if tenant_id and tenant_id not in ("*", "all") else None
        total = 0
        for tid in matched_tids:
            total += self.scrub_thread(tid, reason=reason, runtime_only=runtime_only, space_id=space)
        return total

    def scrub_where(self, thread_test: Any, *, reason: str, space_id: str | None = None,
                    runtime_only: bool = False) -> int:
        """Scrub the record of every thread *thread_test* (thread id -> bool)
        says goes: a clear of every chat at once (the Dashboard's clear-all),
        which ends only the chats that have work running and left every idle
        chat's task record to come back as its next turn's task note
        (2026-12). Each scrub is held to *space_id*, else the bound space
        (:meth:`scrub_thread`). Blocking: *thread_test* may read the thread
        records."""
        with self._lock:
            conn = self._connect()
            try:
                threads = [str(r[0]) for r in conn.execute(
                    "SELECT thread_id FROM task_ledgers WHERE status <> 'forgotten'").fetchall()]
            finally:
                conn.close()
        return sum(self.scrub_thread(tid, reason=reason, runtime_only=runtime_only, space_id=space_id)
                   for tid in threads if thread_test(tid))

    def prune_finished(self, *, days: int, now: float | None = None) -> int:
        """Remove done and superseded ledgers past *days* (2026-11, FA-141).
        An active ledger -- a chat's task in progress -- is never removed."""
        cutoff = (now if now is not None else time.time()) - days * 86400
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        "DELETE FROM task_ledgers WHERE status <> ? AND updated_at < ?", (_ACTIVE, cutoff)
                    )
                    return int(cur.rowcount or 0)
            finally:
                conn.close()

    def active_for(self, thread_id: str, tenant_id: str | None = None, *, strict: bool = False) -> TaskLedger | None:
        """The ACTIVE ledger for a thread, or None. Strict reads surface store errors.

        A plan is kept by thread and follows its chat's space (Spaces S1-08):
        a thread of another space reads as having no plan."""
        try:
            if thread_refusal(str(thread_id)):
                return None
            conn = self._connect()
            try:
                cur = conn.execute(
                    "SELECT * FROM task_ledgers "
                    "WHERE thread_id = ? AND status = 'active'",
                    (str(thread_id),),
                )
                row = cur.fetchone()
                return TaskLedger.from_row(row) if row else None
            finally:
                conn.close()
        except Exception:
            if strict:
                raise
            logger.debug("[task-ledger] read failed", exc_info=True)
            return None

    def get_or_create(self, thread_id: str, tenant_id: str | None = None) -> TaskLedger:
        # A plan is its chat's: one is never made for a thread of another
        # space (``ThreadInAnotherSpace``, only once Spaces is enforced).
        require_thread(str(thread_id))
        led = self.active_for(thread_id, tenant_id)
        if led is not None:
            return led
        led = TaskLedger(thread_id=str(thread_id), tenant_id=tenant_id or require_space_id())
        self.save(led)
        return led

    def list_runtime_tasks(
        self,
        *,
        states: tuple[str, ...] = ("running", "waiting"),
        tenant_id: str | None = None,
        limit: int | None = 200,
    ) -> list[TaskLedger]:
        """List runtime task rows (``task_id != ''``) in the given *states*,
        newest first; every one with *limit* None (a restart drops no task)."""
        if not states:
            return []
        placeholders = ",".join("?" for _ in states)
        params: list[Any] = list(states)
        sql = f"SELECT * FROM task_ledgers WHERE task_id != '' AND task_state IN ({placeholders})"
        if tenant_id is not None:
            sql += " AND tenant_id = ?"
            params.append(tenant_id)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(-1 if limit is None else int(limit))  # SQLite: -1 is no limit
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        return [TaskLedger.from_row(r) for r in rows]

    def find_by_child_run(self, kind: str, child_id: str, *, child_space: str = "") -> list[TaskLedger]:
        """Runtime ledgers whose ``child_runs`` has this exact *(kind, child_id)*.

        With Spaces enforced, only one space's ledger: *child_space*, the
        space the child job itself records (a job that ends after a restart
        runs with nothing bound), else the bound space. The same child id in
        another space is not this task's; with neither, nothing is returned.
        With Spaces off, every matching ledger is returned, as before.
        """
        k = str(kind or "").strip().lower()
        cid = str(child_id or "").strip()
        if not k or not cid:
            return []
        from kazma_core.spaces.scope import current_scope, spaces_enforced

        space_id: str | None = None
        if spaces_enforced():
            bound = current_scope()
            space_id = str(child_space or "").strip() or (bound.space_id if bound is not None else "")
            if not space_id:
                return []
        sql = "SELECT * FROM task_ledgers WHERE task_id != ''"
        params: list[Any] = []
        if space_id is not None:
            sql += " AND tenant_id = ?"
            params.append(space_id)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        matched: list[TaskLedger] = []
        for r in rows:
            led = TaskLedger.from_row(r)
            for item in led.child_runs:
                if isinstance(item, dict) and str(item.get("kind") or "") == k and str(item.get("id") or "") == cid:
                    matched.append(led)
                    break
        return matched

    def history(self, thread_id: str, limit: int = 10) -> list[TaskLedger]:
        try:
            if thread_refusal(str(thread_id)):
                return []
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM task_ledgers WHERE thread_id = ? "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (str(thread_id), int(limit)),
                ).fetchall()
                return [TaskLedger.from_row(r) for r in rows]
            finally:
                conn.close()
        except Exception:
            return []


_store: TaskLedgerStore | None = None
#: True when ``reset_ledger_store`` named the store's file: it is kept
#: wherever the data folder is.
_store_pinned = False
#: ``(KAZMA_DATA_DIR,)`` as it was named when the store was last found in
#: place; None until it is.
_store_named: tuple[str | None] | None = None
_store_lock = threading.Lock()


#: How long a finished task ledger is kept (2026-11, FA-141).
FINISHED_RETENTION_DAYS = 90


def scrub_ledger_for_forget(
    *,
    thread_ids: list[str] | None = None,
    text_matcher: Any = None,
    tenant_id: str | None = None,
    reason: str = "forgotten",
    runtime_only: bool = False,
) -> int:
    """Single forget/abort/rewind scrub entrypoint for ``task_ledgers.db`` (Spec section 8).

    Called from forget-turn, forget-mentions, forget-chat, rewind, and both
    abort paths (web + chat apps). Never raises on empty inputs.

    *tenant_id* is the space the work acts for: a forget names it (its
    journal's replay binds nothing), a request's own abort is bound to it.
    Only threads of that space are scrubbed (:meth:`TaskLedgerStore.scrub_thread`).
    """
    store = get_ledger_store()
    space = tenant_id if tenant_id and tenant_id not in ("*", "all") else None
    count = 0
    for t in keys_of_space(thread_ids, space_id=space):
        count += store.scrub_thread(t, reason=reason, runtime_only=runtime_only, space_id=space)
    if text_matcher is not None:
        count += store.scrub_matching(
            text_matcher,
            tenant_id=tenant_id,
            reason=reason,
            runtime_only=runtime_only,
        )
    return count


def steered_ack_text(user_text: str) -> str:
    """Short user-facing ack when a mid-task message is appended to ``steer_inbox``."""
    if any("\u0600" <= ch <= "\u06FF" for ch in str(user_text or "")):
        return "أُضيفت رسالتك إلى المهمة الجارية."
    return "Added to the running task."


class SteerNotTaken(Exception):
    """An explicit steer cannot fall back to a queue this task never reads."""


class TaskOfAnotherPerson(Exception):
    """A person's message reached a chat whose task -- running, or waiting on
    its person's answer -- is someone else's (2026-12). It neither steers the
    task nor starts a turn that would answer or continue it: the caller tells
    the sender whose task it is. :attr:`asker` is that person's account
    (``"?"`` when it could not be read)."""

    def __init__(self, asker: str) -> None:
        super().__init__("the chat's task is another person's")
        self.asker = asker


def _task_person(led: TaskLedger) -> str:
    """Whose task *led* is: the account whose turn made it (``asker``); for
    a task made before the asker was recorded (2026-12), the chat's opener,
    as a turn that binds no one runs (``threads.scope_for_turn``); ``""``
    when neither is known. Blocking (the thread record)."""
    if led.asker:
        return led.asker
    from kazma_core.spaces.threads import record_of

    record = record_of(led.thread_id)
    return record.opener if record is not None else ""


def another_persons_task(led: TaskLedger, caller: str | None = None) -> str:
    """The account whose task *led* is, when that is not *caller* (the
    account bound now when None); ``""`` when the caller may steer it or
    answer its question. Once Spaces is enforced (else ``""``, nothing
    read). A task whose person is not known refuses nobody; one whose person
    cannot be read is someone else's (``"?"``). Blocking."""
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    if not spaces_enforced():
        return ""
    person = caller if caller is not None else (bound_asker() or "")
    try:
        whose = _task_person(led)
    except (sqlite3.Error, OSError):
        logger.warning("[task-ledger] whose task %s is could not be read; refused",
                       str(led.thread_id)[:12], exc_info=True)
        return "?"
    return whose if whose and whose != person else ""


def steer_running_task(thread_id: str, text: str, *, caller: str | None = None, explicit: bool = False) -> bool:
    """Append *text* to a running task's durable ``steer_inbox`` instead of
    cancelling the turn (Spec section 7, second bullet). Blocking; call off
    the event loop. Returns True when steered, False otherwise.

    Only the task's own person steers it, whichever channel the message came
    through (2026-12: a member's plain message in a shared group chat, or a
    web message while no turn ran in this process, went into another
    member's task). *caller* is the sender, the account bound now when None.
    Raises :class:`TaskOfAnotherPerson` when the chat's task, running or
    waiting on its person, is someone else's.

    Only a task something drives takes the text (``task_liveness``: a turn
    in this process, or an approval its turn waits on). A record left
    ``running`` by a turn that is gone took every later message into an
    inbox only a running turn reads (2026-12): False, and the message gets a
    turn of its own, which ends the task as it opens.

    The text is written only while the task still runs, in one transaction
    with that check (:meth:`TaskLedgerStore.append_steer`): a steer that
    came as the turn ended the task was kept in a finished task's inbox and
    never read, or its whole-row write set the task running again (2026-12).
    False then, and the message gets a turn of its own."""
    from kazma_core.agent.task_liveness import task_is_driven
    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    if not task_runtime_enabled():
        return False
    tid = str(thread_id or "").strip()
    msg = str(text or "").strip()
    if not tid or not msg:
        return False
    try:
        store = get_ledger_store()
        led = store.active_for(tid, strict=True) if explicit else store.active_for(tid)
    except (sqlite3.Error, OSError, ValueError) as exc:
        if not explicit:
            raise
        logger.warning("[task-ledger] steer destination unavailable", exc_info=True)
        raise SteerNotTaken from exc
    if led is None or not led.task_id or led.task_state not in ("running", "waiting"):
        return False
    other = another_persons_task(led, caller)
    if other:
        raise TaskOfAnotherPerson(other)
    if led.task_state != "running" or not task_is_driven(tid):
        taken = False
    else:
        try:
            taken = store.append_steer(tid, led.task_id, msg)
        except (sqlite3.Error, OSError, ValueError) as exc:
            if not explicit:
                raise
            logger.warning("[task-ledger] steer could not be saved", exc_info=True)
            raise SteerNotTaken from exc
    if explicit and not taken:
        raise SteerNotTaken
    return taken


def _default_path() -> Path:
    """The ledger store's file in the data folder, as the folder is now."""
    from kazma_core.paths import data_dir

    return data_dir() / "task_ledgers.db"


def get_ledger_store() -> TaskLedgerStore:
    """The process's ledger store.

    The store follows the data folder: one made for another folder
    (``KAZMA_DATA_DIR`` changed) kept every later plan there, where the
    space walks, a chat's move and the retention sweep never read. A
    benchmark turn in a test's own folder left it so, and a later test's
    plan was saved in that folder (2026-12-02,
    tests/test_data_folder_stores.py). While the folder's name is unchanged
    the store is answered with no disk work; the folder is found (and made)
    only when it changed.
    """
    global _store, _store_pinned, _store_named
    named = (os.environ.get("KAZMA_DATA_DIR"),)
    store = _store
    if store is not None and (_store_pinned or named == _store_named):
        return store
    with _store_lock:
        if _store is None:
            _store_pinned = False
        if _store is None or not _store_pinned:
            path = _default_path()
            if _store is None or _store._path != path:
                _store = TaskLedgerStore(path)
            _store_named = named
        return _store


def turn_uses_task_budget(thread_id: str | None) -> bool:
    """A running or waiting runtime task owns this turn's time and tokens.

    A ``/long`` preset does not. The Settings turn limits apply to every
    other turn.
    """
    if not thread_id:
        return False
    from kazma_core.agent.task_runtime_config import task_runtime_enabled

    if not task_runtime_enabled():
        return False
    led = get_ledger_store().active_for(thread_id)
    return bool(
        led is not None
        and led.task_id
        and led.task_state in ("running", "waiting")
    )


def reset_ledger_store(db_path: str | Path | None = None) -> TaskLedgerStore:
    """(Re)create the singleton — test isolation helper. A *db_path* pins
    the store to that file; with none it follows the data folder."""
    global _store, _store_pinned, _store_named
    with _store_lock:
        _store = TaskLedgerStore(db_path)
        _store_pinned = db_path is not None
        _store_named = None
    return _store


# ── Deterministic extraction ──────────────────────────────────────────

# Declared-next-step patterns. The model habitually closes a narration with
# what it is about to do — that sentence IS the binding target. EN + AR.
_NEXT_PATTERNS = [
    r"(?:^|\n)\s*(?:now|next|then)(?:[,:]\s+|\s+)(.{12,400}?)(?:\.\s|\.$|\n|$)",
    r"(?:^|\n)\s*(?:i(?:'m| am)(?: now)? (?:going to|about to)|i'll|i will)\s+(.{12,400}?)(?:\.\s|\.$|\n|$)",
    r"(?:^|\n)\s*(?:proceeding with|moving on to|continuing with|sweeping|checking)\s+(.{12,400}?)(?:\.\s|\.$|\n|$)",
    r"(?:^|\n)\s*(?:الآن|التالي|ثم)(?:[,:،]\s*|\s+)(.{12,400}?)(?:\n|$)",
    r"(?:^|\n)\s*(?:سأقوم ب|سوف أ|أكمل|نكمل)\s+(.{12,400}?)(?:\n|$)",
]
_NEXT_RE = [re.compile(p, re.IGNORECASE) for p in _NEXT_PATTERNS]

_STRIP_MD = re.compile(r"[*_`>#\[\]()]")


def extract_next_action(text: str) -> str:
    """The LAST declared next step in an assistant reply, or ''.

    Deterministic — no LLM call. Markdown decoration is stripped; the last
    match wins (the model re-declares as it goes, latest = current intent).
    """
    s = str(text or "").strip()
    if not s:
        return ""
    best = ""
    for rx in _NEXT_RE:
        for m in rx.finditer(s):
            cand = _STRIP_MD.sub("", m.group(1)).strip().rstrip(".")
            if len(cand) >= 10:
                best = cand
    return best[:400]


# ── Prompt block ──────────────────────────────────────────────────────

_LEDGER_MARKER = "[KAZMA:TASK-LEDGER"


def format_ledger_block(ledger: TaskLedger, *, binding: str = "") -> str:
    """Compact system block injected every turn. Empty when nothing to say.

    ``binding`` carries the resolved continuation ('proceed' → step X) with
    the standard escape clause: a genuinely-new user task overrides it.
    """
    if ledger.status != _ACTIVE:
        return ""
    lines: list[str] = [_LEDGER_MARKER + "]"]
    if ledger.outside:
        # A plan written by a turn that had read outside text says so, in
        # the plan's language (memory.outside_source.note_tag, 2026-12): the
        # turn reading it again has read that text too.
        from kazma_core.memory.outside_source import note_tag

        tag = note_tag(ledger.outside, " ".join([ledger.goal, *(s.text for s in ledger.steps)]))
        if tag:
            lines.append(tag)
    if ledger.task_id:
        if ledger.goal:
            shown_goal = ledger.goal[:MAX_GOAL_PROMPT_CHARS]
            lines.append(f"Task ({ledger.task_state or 'running'}): {shown_goal}")
            if len(ledger.goal) > MAX_GOAL_PROMPT_CHARS:
                lines.append(
                    f"  (goal truncated at {MAX_GOAL_PROMPT_CHARS}/{len(ledger.goal)} chars; "
                    f"call task_plan(action='read_goal', offset={MAX_GOAL_PROMPT_CHARS}) for the rest)"
                )
        if ledger.steps:
            done = sum(1 for s in ledger.steps if s.status == "done")
            lines.append(f"Plan: {done}/{len(ledger.steps)} steps done")
            for s in ledger.steps[:MAX_STEPS]:
                mark = {"done": "x", "running": ">", "blocked": "-", "failed": "!"}.get(s.status, " ")
                suffix = f" [blocked: {s.blocked_reason}]" if s.status == "blocked" and s.blocked_reason else ""
                if s.settled:
                    suffix = f" [settled by the person: {s.blocked_reason or 'skipped'}; do not redo it]"
                lines.append(f"  [{mark}] {s.id} ({s.kind}): {s.text[:140]}{suffix}")
    else:
        if ledger.goal:
            lines.append(f"Task: {ledger.goal[:240]}")
        if ledger.steps:
            done = sum(1 for s in ledger.steps if s.status == "done")
            lines.append(f"Plan: {done}/{len(ledger.steps)} steps done")
            for i, s in enumerate(ledger.steps[-6:], start=max(0, len(ledger.steps) - 6)):
                mark = {"done": "x", "running": ">", "failed": "!"}.get(s.status, " ")
                lines.append(f"  [{mark}] {s.text[:140]}")
    next_action = ledger.next_open_action()
    if next_action:
        lines.append(f"NEXT STEP (declared): {next_action}")
    for f in ledger.findings[-5:]:
        lines.append(f"  finding: {f[:160]}")
    if binding:
        lines.append("")
        lines.append(
            f"CONTINUATION BINDING: the user's short reply means: {binding} "
            "(the task's declared next step above). If the user's latest "
            "message is clearly a NEW task instead, ignore this binding "
            "and follow the new task."
        )
    return "\n".join(lines)


# ── Resolution ────────────────────────────────────────────────────────


def resolve_continuation(
    user_text: str,
    ledger: TaskLedger | None,
    *,
    is_continuation: bool,
) -> dict[str, Any]:
    """Decide how a turn starts when the ledger is in play.

    Returns one of:
      {"mode": "pass"}                       — nothing to do
      {"mode": "bound", "binding": str}      — inject the binding block
      {"mode": "clarify", "question": str}   — lock the turn to a question
    """
    if not is_continuation:
        return {"mode": "pass"}
    if ledger is None or ledger.status != _ACTIVE:
        return {"mode": "pass"}
    if ledger.clarify_pending:
        # The previous turn ASKED a clarifying question and the user just
        # answered with a short continuation — proceeding to ask again would
        # loop forever (2026-08-27 live report). Unlock: the model proceeds
        # with its recommended option, tools available.
        return {
            "mode": "post_clarify",
            "directive": (
                "The user answered your clarifying question with a short "
                "'go ahead'. Proceed NOW with your recommended/most-likely "
                "option from the options you presented — do not ask again. "
                "Tools are available; CALL them as real tool calls (never "
                "narrate invocations as JSON or code blocks) and execute "
                "the next pipeline steps."
            ),
        }
    # Never a step the person skipped or declined: "continue" goes on with
    # what is left, and never reopens their decision.
    next_action = ledger.next_open_action()
    if next_action:
        return {
            "mode": "bound",
            "binding": f'"{next_action}"',
            "next_action": next_action,
        }
    # Continuation with no declared target: structural clarify. The goal,
    # if present, shapes the question; the supervisor locks tools off so
    # the ONLY sensible reply is a one-line question back to the user.
    goal = ledger.goal or "the current task"
    return {
        "mode": "clarify",
        "mark_pending": True,
        "question": (
            f'You asked to continue, but the last turn did not record a next '
            f'step. Ask the user ONE short clarifying question about what to '
            f'do next for: {goal}. Do not run any tools this turn, and reply '
            f'with PLAIN PROSE ONLY — no code blocks, no JSON, no tool-call '
            f'markup of any kind.'
        ),
    }


# ── Blast radius: git-write commands ──────────────────────────────────

# Git mutations that must NEVER run under YOLO auto-approval — a misread
# intent must cost a confirmation dialog, not a repo mutation (the
# 2026-08-27 incident: "proceed with next" → git commit).
GIT_WRITE_RE = re.compile(
    r"\bgit\s+(?:commit|push|merge|rebase|revert|reset|checkout\s+(?:--|\.)|"
    r"restore|clean|rm|branch\s+(?:-d|-D)|tag\s+-d|cherry-pick|stash\s+(?:drop|pop)|"
    r"apply|am|swap|subtree|filter-branch|update-ref| symbolic-ref)\b",
    re.IGNORECASE,
)


def is_git_write_command(command: str) -> bool:
    """True for git mutations (commit/push/reset/…) — even under YOLO these
    require an explicit approval card. Read-only git (status/log/diff) is
    exempt."""
    return bool(GIT_WRITE_RE.search(str(command or "")))
