"""Gates: what is kept by chat is reached only for a chat of the work's own
space (section 70 (2), section 15 I; 2026-12; section 28: each gate with a
negative control).

A chat's Time Travel steps (``snapshots``), its task record
(``task_ledgers``) and its queued memory turn (``memory_task_queue``) are
kept by the chat's id, not by its space. A forget, a delete or a clear hands
them a chat's keys, and they acted on another space's chat like any other
(``tests/test_forget_stores_keep_to_their_space.py`` is the behavioural
half). Read from the git-listed source:

1. every statement that deletes or rewrites steps or a task record by its
   thread is in a function that holds the thread to the work's space itself
   -- through the one helper, ``spaces.threads.keys_of_space`` (or the
   thread guards it is built on) -- so no caller, today's or a new one, can
   skip it;
2. every statement that empties a queued turn's text is in a function that
   keeps to the queued turn's own space (the tenant its payload names);
3. every call of these stores in Kazma's core names the space it acts for:
   a forget's journal replay and the maintenance passes bind nothing, so a
   call that left the space to the bound one would act for every space;
4. every forget that reads a chat's keys reads its own space's copies
   (``chat_keys(..., tenant_id=)``).
"""

from __future__ import annotations

import ast
import re

from tests._keyword_gate import ROOT, product_sources

#: What holds a thread to the work's space: the one helper, and the guards
#: it is built on (a store that takes one thread may ask them directly).
_HOLDS = ("keys_of_space", "thread_refusal", "require_thread")
#: A delete, a rewrite or a whole-row write of steps or a task record ...
_WRITES_BY_CHAT = re.compile(
    r"\b(?:DELETE\s+FROM|UPDATE|INSERT\s+(?:OR\s+\w+\s+)?INTO)\s+(?:snapshots|task_ledgers)\b", re.IGNORECASE)
#: ... keyed by its thread (in the same statement, or in a piece the
#: function joins to it: ``"UPDATE task_ledgers SET ..." + where``).
_KEYED_BY_THREAD = re.compile(r"\bthread_id\s*(?:=|IN\b)", re.IGNORECASE)
#: Functions that write steps by thread and take no thread from a caller,
#: each with why.
EXEMPT = {
    ("kazma-core/kazma_core/time_travel.py", "evict_beyond"):
        "a capture's own bound: the oldest steps of the thread the turn is writing, in its own space",
    ("kazma-core/kazma_core/time_travel.py", "enforce_bounds"):
        "a capture's own bound, in the capture's transaction: the thread the turn is writing",
}

#: Emptying a queued turn's text.
_EMPTIES_QUEUED = re.compile(r"\bUPDATE\s+memory_task_queue\s+SET\s+payload_json\b", re.IGNORECASE)
#: What keeps a queued turn to its own space.
_QUEUE_HOLDS = ("acting_space", "_QUEUED_SPACE_SQL")


def _sources() -> list[tuple[str, str]]:
    out = []
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if "/tests/" in rel or not path.exists() or not rel.endswith(".py"):
            continue
        out.append((rel, path.read_text(encoding="utf-8")))
    return out


def _sql_of(node: ast.AST) -> str:
    """A statement's text: a constant, or an f-string's constant parts."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str))
    return ""


def _statements(source: str) -> dict[str, tuple[list[str], str]]:
    """``name -> (statements, body)`` of each function (innermost): the
    string constants of its own body, and its source."""
    found: dict[str, tuple[list[str], str]] = {}
    lines = source.splitlines()

    def walk(node: ast.AST, owner: ast.AST | None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.setdefault(child.name, ([], "\n".join(lines[child.lineno - 1: child.end_lineno])))
                walk(child, child)
                continue
            text = _sql_of(child)
            if text and owner is not None:
                found[owner.name][0].append(text)
            walk(child, owner)

    walk(ast.parse(source), None)
    return found


def _functions_writing(source: str, pattern: re.Pattern[str],
                       keyed: re.Pattern[str] | None = None) -> dict[str, str]:
    """``name -> body`` of each function holding a statement *pattern*
    matches -- and, with *keyed*, a statement *keyed* matches."""
    return {name: body for name, (sql, body) in _statements(source).items()
            if any(pattern.search(s) for s in sql) and (keyed is None or any(keyed.search(s) for s in sql))}


def _by_thread(source: str) -> dict[str, str]:
    return _functions_writing(source, _WRITES_BY_CHAT, _KEYED_BY_THREAD)


def _unheld(source: str, path: str) -> list[str]:
    return [f"{path}:{name}" for name, body in _by_thread(source).items()
            if (path, name) not in EXEMPT and not any(word in body for word in _HOLDS)]


def _unheld_queue(source: str, path: str) -> list[str]:
    return [f"{path}:{name}" for name, body in _functions_writing(source, _EMPTIES_QUEUED).items()
            if not any(word in body for word in _QUEUE_HOLDS)]


# ── 1. a store kept by thread holds the thread to the space itself ───────


def test_every_write_of_steps_or_a_task_record_by_thread_holds_it_to_the_space():
    found, seen = [], []
    for rel, source in _sources():
        if "snapshots" in source or "task_ledgers" in source:
            seen += [f"{rel}:{n}" for n in _by_thread(source)]
            found += _unheld(source, rel)
    assert found == [], f"a store kept by thread acts on a thread it never held to the space: {found}"
    # The gate reads live code: the stores a forget empties are among them.
    for name in ("time_travel.py:clear_threads", "time_travel.py:delete_turns_from", "time_travel.py:delete_after",
                 "task_ledger.py:scrub_thread", "task_ledger.py:save"):
        assert any(s.endswith(name) for s in seen), name


def test_the_store_gate_sees_yesterdays_steps_and_task_record():
    """Negative control: the stores as they were -- every thread they were
    handed, no space asked -- are caught; the exempt capture bound is not
    the planted module's."""
    planted = '''
class SnapshotStore:
    def clear_threads(self, thread_ids):
        ids = [t for t in dict.fromkeys(thread_ids) if t]
        marks = ",".join("?" for _ in ids)
        return self._conn.execute(f"DELETE FROM snapshots WHERE thread_id IN ({marks})", ids).rowcount

    def delete_after(self, thread_id, seq):
        if not keys_of_space([thread_id]):
            return 0
        return self._conn.execute("DELETE FROM snapshots WHERE thread_id = ? AND seq > ?", (thread_id, seq))

class TaskLedgerStore:
    def save(self, ledger):
        self._conn.execute("SELECT stop_gen FROM task_ledgers WHERE thread_id = ?", (ledger.thread_id,))
        self._conn.execute("INSERT OR REPLACE INTO task_ledgers (thread_id, goal) VALUES (?, ?)",
                           (ledger.thread_id, ledger.goal))

    def scrub_thread(self, thread_id, reason, runtime_only):
        where = "WHERE thread_id = ? AND task_id <> ''" if runtime_only else "WHERE thread_id = ?"
        return self._conn.execute("UPDATE task_ledgers SET goal = '', status = 'forgotten' " + where,
                                  (thread_id,)).rowcount

    def prune_finished(self, cutoff):
        return self._conn.execute("DELETE FROM task_ledgers WHERE updated_at < ?", (cutoff,)).rowcount
'''
    assert _unheld(planted, "planted") == ["planted:clear_threads", "planted:save", "planted:scrub_thread"]


# ── 2. a queued turn is emptied only in its own space ─────────────────────


def test_every_scrub_of_a_queued_turn_keeps_to_its_space():
    found, seen = [], []
    for rel, source in _sources():
        if "memory_task_queue" in source:
            seen += list(_functions_writing(source, _EMPTIES_QUEUED))
            found += _unheld_queue(source, rel)
    assert found == [], f"a queued turn emptied with no space asked: {found}"
    assert {"_scrub_queue", "_scrub_ops_ids"} <= set(seen)


def test_the_queue_gate_sees_yesterdays_scrub():
    planted = '''
def _scrub_queue(ops, keys, turn):
    rows = ops.execute("SELECT id, payload_json FROM memory_task_queue WHERE json_extract(payload_json, "
                       "'$.session_id') IN (?)", keys).fetchall()
    for r in rows:
        ops.execute("UPDATE memory_task_queue SET payload_json = ? WHERE id = ?", ("{}", r[0]))
'''
    assert _unheld_queue(planted, "planted") == ["planted:_scrub_queue"]


# ── 3. Kazma's core names the space it acts for ──────────────────────────

#: callee -> the keyword that names the space.
_NAMES_THE_SPACE = {
    "scrub_ledger_for_forget": "tenant_id",
    "scrub_thread": "space_id",
    "forget_thread_snapshots": "space_id",
    "forget_turn_snapshots": "space_id",
    "_forget_snapshots": "space",
    "_scrub_ops": "space",
    "_scrub_queue": "space",
    "_scrub_ops_ids": "space",
}
#: Where work runs that may bind nothing (a journal's replay, a maintenance
#: pass): the request routes and chat apps run bound to their space.
_CORE = "kazma-core/kazma_core/"


def _calls_without_the_space(source: str, path: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if name not in _NAMES_THE_SPACE:
            continue
        kws = {k.arg for k in node.keywords}
        if None in kws:
            continue  # **kw: passed through from a caller the gate reads
        if _NAMES_THE_SPACE[name] not in kws:
            out.append(f"{path}:{node.lineno} {name}")
    return out


def test_every_call_of_a_store_kept_by_chat_in_the_core_names_its_space():
    found = []
    for rel, source in _sources():
        if rel.startswith(_CORE) and any(name in source for name in _NAMES_THE_SPACE):
            found += _calls_without_the_space(source, rel)
    assert found == [], f"a store kept by chat called with no space named: {found}"


def test_the_call_gate_sees_a_forget_that_names_no_space():
    """Negative control: the forget's calls as they were."""
    planted = '''
def forget_chat(keys, caller):
    scrub_ledger_for_forget(thread_ids=keys, reason="forgotten", runtime_only=True)
    _forget_snapshots(keys, turn=None)
    scrub_ledger_for_forget(thread_ids=keys, tenant_id=caller, reason="forgotten")
    _scrub_queue(ops, keys=keys, turn=None, **more)
'''
    assert _calls_without_the_space(planted, "planted") == [
        "planted:3 scrub_ledger_for_forget", "planted:4 _forget_snapshots"]


# ── 4. a forget reads its own space's keys of a chat ─────────────────────

#: The functions of the forget module that read a chat's keys for every
#: copy, each with why: they keep a turn or a chat out for the caller's own
#: ledger rows (tenant-held), and touch no store kept by chat.
EVERY_COPY = {
    "refuses_write": "the writer's own question, against its tenant's ledger rows",
    "chat_remembered": "reads the caller's tenant's ledger",
    "inherit_ledger": "a fork: both chats are the caller's, and the rows keep their tenants",
}
_FORGET = "kazma-core/kazma_core/memory/forget.py"


def _keys_without_the_tenant(source: str) -> list[str]:
    out = []
    for fn in ast.walk(ast.parse(source)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name in EVERY_COPY:
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "chat_keys" \
                    and "tenant_id" not in {k.arg for k in node.keywords}:
                out.append(f"{fn.name}:{node.lineno}")
    return out


def test_every_forget_reads_its_own_spaces_keys_of_a_chat():
    source = (ROOT / _FORGET).read_text(encoding="utf-8")
    assert _keys_without_the_tenant(source) == [], "a forget read every space's keys of a chat"
    assert "chat_keys(" in source


def test_the_keys_gate_sees_a_forget_reading_every_copy():
    planted = '''
def forget_chat(key, tenant_id):
    keys = chat_keys(key)
    return keys

def refuses_write(session_id):
    return chat_keys(session_id)

def keep_turn_out(key, owner):
    return chat_keys(key, tenant_id=owner)
'''
    assert _keys_without_the_tenant(planted) == ["forget_chat:3"]
