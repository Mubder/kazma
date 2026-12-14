"""Gates: no memory writer or forget-ledger join keys a turn on its number
alone (section 15 I, 2026-12; section 28: each gate
with a negative control).

A turn has an id from the moment its message is accepted
(``agent/turn_identity.py``), and every memory row it leaves carries it. The
number is a count of the user messages of whatever list a writer holds, and
repeats inside one chat. Three ways back to the number, each read from the
git-listed source:

1. a row written into the ledger, or a fact keep-out of a forget by text,
   without the turn's id: the writer that asks by id then lets the turn (or
   its forgotten fact) back in;
2. a reader or a take of one turn by its number (the ledger's rows, the
   keep-outs, a turn's facts, notes, changes, archived copies) in code that
   never names the id: two turns of one number are one turn there;
3. a writer call that hands memory a turn's number and not its id -- the
   maintenance scripts that read stored chats included.

What still goes by number and question is a row from before ids, and every
such path names the id too (to keep its take to rows without one).
"""

from __future__ import annotations

import ast
import re

from tests._keyword_gate import ROOT, product_sources
from tests._source_segment import source_segment

#: What names a turn's id in source.
_NAMES_THE_ID = ("turn_uid", "TURN_UID", "_OF_TURN", "_NO_UID_SQL", "forgotten_turn_uids")


def _functions(source: str):
    """``(name, node, body text)`` of every function, innermost first."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node, source_segment(source, node) or ""


def _strings(node: ast.AST) -> list[str]:
    return [s.value for s in ast.walk(node) if isinstance(s, ast.Constant) and isinstance(s.value, str)]


def _sources() -> list[tuple[str, str]]:
    out = []
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if "/tests/" in rel or not path.exists() or not rel.endswith(".py"):
            continue
        out.append((rel, path.read_text(encoding="utf-8")))
    return out


# ── 1. every row written into the ledger carries the turn's id ────────────

_INTO_LEDGER = re.compile(r"INTO\s+memory_(?:forgotten|fact_keepouts)\b", re.IGNORECASE)
#: The whole-chat row (turn 0, no question) names no turn.
_WHOLE_CHAT = re.compile(r"VALUES\s*\(\?,\s*\?,\s*0,\s*''", re.IGNORECASE)


def _ledger_rows_without_the_id(source: str, path: str) -> list[str]:
    out = []
    # Adjacent string pieces are one constant to the parser: a statement is
    # read whole.
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _INTO_LEDGER.search(node.value):
            text = node.value
            if "turn_uid" not in text and not _WHOLE_CHAT.search(text):
                out.append(f"{path}:{node.lineno}")
    return out


def test_every_ledger_row_is_written_with_its_turns_id():
    found = []
    for rel, source in _sources():
        if "memory_forgotten" in source or "memory_fact_keepouts" in source:
            found += _ledger_rows_without_the_id(source, rel)
    assert found == [], f"a ledger row written without the turn's id (a writer asking by id lets it back): {found}"


def test_the_ledger_row_gate_sees_yesterdays_insert():
    """Negative control: the insert before the id, and the whole-chat row it
    lets through."""
    planted = '''
def keep_turn_out(conn, rows):
    conn.executemany(
        "INSERT OR IGNORE INTO memory_forgotten "
        "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at) "
        "VALUES (?, ?, ?, ?, ?, ?)", rows)

def keep_chat_out(conn, rows):
    conn.executemany(
        "INSERT OR IGNORE INTO memory_forgotten "
        "(tenant_id, session_key, turn_number, question_sha, episode_id, forgotten_at) "
        "VALUES (?, ?, 0, '', NULL, ?)", rows)
'''
    assert _ledger_rows_without_the_id(planted, "planted") == ["planted:4"]


def test_the_ledger_row_gate_sees_a_keep_out_written_without_the_id():
    """Negative control: the fact keep-out as a forget by text wrote it
    before 2026-12, by number and question alone."""
    planted = '''
def _keep_facts_out(conn, rows):
    conn.executemany(
        "INSERT OR REPLACE INTO memory_fact_keepouts (tenant_id, session_key, turn_number, fact_key, "
        "question_sha, forgotten_at) VALUES (?, ?, ?, ?, ?, ?)", rows)
'''
    assert _ledger_rows_without_the_id(planted, "planted") == ["planted:4"]


# ── 2. every reader of the ledger and every take of one turn names the id ─

#: A statement that reads the ledger, or takes one turn's rows by number.
_READS_LEDGER = re.compile(r"\b(?:FROM|JOIN|UPDATE)\s+memory_(?:forgotten|fact_keepouts)\b", re.IGNORECASE)
_BY_NUMBER = re.compile(r"source_turn'?\)? = |chat_turn'\) = |source_turn = f\.turn_number|"
                        r"turn_number = \?|turn_number = f\.turn_number")
#: Functions that read the ledger or a turn by number and take nothing of
#: one turn by it, each with why.
EXEMPT = {
    ("kazma-core/kazma_core/memory/forget.py", "forgotten_turns"):
        "the (number, question) rows for a turn with no id, compared by question at any number",
    ("kazma-core/kazma_core/memory/forget.py", "_ledger_sha"): "a forgotten memory's row, by its episode id",
    ("kazma-core/kazma_core/memory/forget.py", "_said_while_kept_out"): "the whole-chat row's time",
    ("kazma-core/kazma_core/memory/forget.py", "_turn_text"):
        "the question of a fact's turn when its writer gave none (a fact from before ids): no take",
    ("kazma-core/kazma_core/memory/schema_v2.py", "_ledger_keyed_by_turn_uid"): "copies the ledger whole",
}
_READER_MODULES = ("kazma-core/kazma_core/", "kazma-ui/kazma_ui/", "kazma-gateway/kazma_gateway/")
#: Where a forget takes one turn's rows (by number for a row from before ids),
#: and the sweep that repairs what the old takes by number left
#: (``old_turn_damage``: every read of a turn's rows by number keeps to rows
#: from before ids).
_TAKE_MODULES = ("kazma-core/kazma_core/memory/forget.py", "kazma-core/kazma_core/memory/changes.py",
                 "kazma-core/kazma_core/memory/turn_reconcile.py",
                 "kazma-core/kazma_core/memory/old_turn_damage.py")


def _unnamed_takes(source: str, path: str, *, takes: bool = True) -> list[str]:
    """Functions that read the ledger -- or, with *takes*, take one turn's
    rows by number -- and never name the turn's id."""
    out = []
    for name, node, body in _functions(source):
        if (path, name) in EXEMPT:
            continue
        own = [s for s in _strings(node) if _READS_LEDGER.search(s) or (takes and _BY_NUMBER.search(s))]
        if own and not any(word in body for word in _NAMES_THE_ID):
            out.append(f"{path}:{name}")
    return out


def test_every_reader_of_the_ledger_and_take_of_a_turn_names_the_turns_id():
    found = []
    for rel, source in _sources():
        reads = "memory_forgotten" in source or "memory_fact_keepouts" in source
        if rel.startswith(_READER_MODULES) and reads or rel in _TAKE_MODULES:
            found += _unnamed_takes(source, rel, takes=rel in _TAKE_MODULES)
    assert found == [], f"a ledger read or a take of one turn by its number alone: {found}"


def test_the_take_gate_sees_the_takes_by_number_and_question():
    """Negative control: the interim fix's takes -- the number and the
    question, no id -- are each caught; the same take naming the id is not."""
    planted = '''
def refuses_write(conn, names, turn, shas):
    rows = conn.execute("SELECT turn_number, question_sha FROM memory_forgotten WHERE session_key IN (?)", names)
    return any(int(r[0]) == turn and r[1] in shas for r in rows)

def _forget_turn_facts(conn, keys, turn):
    sql = "SELECT id FROM beliefs WHERE tenant_id = ? AND source_turn = ? AND source_session IN (?)"
    clause, more = _of_question_sql("x")
    return conn.execute(sql + clause, more).fetchall()

def enforce_ledger(conn):
    return conn.execute("SELECT e.id FROM memory_forgotten f JOIN episodes e ON e.session_id = f.session_key "
                        "AND e.turn_number = f.turn_number").fetchall()

def _named(conn, keys, turn):
    uid = _OF_TURN.get()
    return conn.execute("SELECT id FROM beliefs WHERE source_turn = ?", (turn,)).fetchall()
'''
    assert _unnamed_takes(planted, "planted") == [
        "planted:refuses_write", "planted:_forget_turn_facts", "planted:enforce_ledger"]


def test_the_take_gate_reads_the_old_damage_sweep():
    """Negative control: the sweep joining the ledger to memories and facts
    on the number alone -- the old AND on the number, which named another
    turn of the same number -- is caught; the sweep as it is passes."""
    rel = "kazma-core/kazma_core/memory/old_turn_damage.py"
    assert rel in _TAKE_MODULES
    planted = '''
def _written_back(conn):
    return conn.execute("SELECT e.id FROM memory_forgotten f JOIN episodes e ON e.session_id = f.session_key "
                        "AND e.turn_number = f.turn_number AND e.tier != 'forgotten'").fetchall()

def _emptied(conn, session, turn):
    return conn.execute("SELECT id FROM beliefs WHERE source_session = ? AND source_turn = ? AND object = ''",
                        (session, turn)).fetchall()
'''
    assert _unnamed_takes(planted, rel) == [f"{rel}:_written_back", f"{rel}:_emptied"]
    source = (ROOT / rel).read_text(encoding="utf-8")
    assert _READS_LEDGER.search(source) and _BY_NUMBER.search(source)
    assert _unnamed_takes(source, rel) == []


def test_the_take_gate_still_reads_takes():
    """The gate reads live code: forget still takes rows from before ids by
    number, and reads the ledger."""
    source = (ROOT / "kazma-core/kazma_core/memory/forget.py").read_text(encoding="utf-8")
    assert _BY_NUMBER.search(source) and _READS_LEDGER.search(source)


# ── 3. a writer that hands memory a turn's number hands its id ────────────

#: callee -> (the argument that names a turn by number, or None when any call
#: names one turn, the argument that names its id).
_WRITERS = {
    "mutate_belief": ("source_turn", "source_turn_uid"),
    "end_belief": ("source_turn", "source_turn_uid"),
    "refuses_write": ("turn_number", "turn_uid"),
    "turn_kept_out": (None, "turn_uid"),
    "keep_turn_out": (None, "turn_uid"),
    "record_update": ("turn", "turn_uid"),
    "record_pending": ("turn", "turn_uid"),
    "record_pending_end": ("turn", "turn_uid"),
    "record_first_reading": ("turn", "turn_uid"),
    "extract_and_apply_beliefs": ("turn", "turn_uid"),
    "extract_and_apply_beliefs_sync": ("turn", "turn_uid"),
    "_apply_beliefs_to_v2": ("turn", "turn_uid"),
    "_v2_extract_sync": ("turn", "turn_uid"),
    "forget_lessons_from": (None, "turn_uid"),
    "fact_kept_out": ("turn", "turn_uid"),
}
#: Modules whose turns no stored chat holds: the benchmarks seed synthetic
#: turns, each its own (no id to name). The maintenance scripts that read
#: stored chats (the scan of old chats, the live cleanup) name each stored
#: turn's id like every other writer (2026-12).
_NO_CHAT_TURNS = (
    "kazma-core/kazma_core/memory/benchmark",
    "scripts/groupmembench_bench.py", "scripts/locomo_bench.py", "scripts/longmemeval_facts_pilot.py",
    "scripts/memory_scale_speed.py", "scripts/memory_soak.py",
)


def _writer_calls_without_the_id(source: str, path: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if name not in _WRITERS:
            continue
        number, uid = _WRITERS[name]
        kws = {k.arg for k in node.keywords}
        if None in kws:
            continue  # **kw: passed through from a caller the gate reads
        if name == "forget_lessons_from" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) \
                and node.args[1].value is None:
            continue  # the whole chat
        if (number is None or number in kws) and uid not in kws:
            out.append(f"{path}:{node.lineno} {name}")
    return out


def test_every_memory_writer_call_names_the_turns_id():
    found = []
    for rel, source in _sources():
        if rel.startswith(_NO_CHAT_TURNS) or not any(name in source for name in _WRITERS):
            continue
        found += _writer_calls_without_the_id(source, rel)
    assert found == [], f"a writer handed a turn's number and not its id: {found}"


def test_the_writer_gate_sees_a_call_with_the_number_alone():
    """Negative control: today's calls without the id, and the forms it lets
    through (the whole chat, a pass-through)."""
    planted = '''
def a(conn):
    mutate_belief(conn, "user", "lives_in", "Porto", source_session="c", source_turn=9)
    refuses_write(conn, tenant_id="t", session_id="c", turn_number=9, user_text="q")
    keep_turn_out("c", 9, "q", tenant_id="t")
    forget_lessons_from(["c"], None, tenant_id="t")
    mutate_belief(conn, "user", "x", "y", source_turn=9, source_turn_uid="u")
    end_belief(conn, "b", **kw)
'''
    assert _writer_calls_without_the_id(planted, "planted") == [
        "planted:3 mutate_belief", "planted:4 refuses_write", "planted:5 keep_turn_out"]


def test_the_writer_gate_reads_the_scripts_that_read_stored_chats():
    """Negative control: the old-session scan as it asked before 2026-12
    (number and question alone) is caught; it is no longer exempt."""
    planted = '''
def scan_session(conn, session, turn_idx, user_text, keys):
    if refuses_write(conn, tenant_id="default", session_id=session, turn_number=turn_idx,
                     user_text=user_text, keys=keys):
        return 0
    return extract_and_apply_beliefs_sync(conn, None, user_text, "", session_id=session, turn=turn_idx,
                                          tenant_id="default")
'''
    assert not "scripts/scan_old_sessions.py".startswith(_NO_CHAT_TURNS)
    assert not "scripts/cleanup_live_leftovers.py".startswith(_NO_CHAT_TURNS)
    assert _writer_calls_without_the_id(planted, "scripts/scan_old_sessions.py") == [
        "scripts/scan_old_sessions.py:3 refuses_write", "scripts/scan_old_sessions.py:6 extract_and_apply_beliefs_sync"]


def test_the_take_gate_reads_the_keep_outs():
    """Negative control: the keep-out reader before 2026-12 -- by number and
    question, no id -- is caught now that its exemption is gone."""
    planted = '''
def fact_kept_out(conn, tenant, session, turn):
    return conn.execute("SELECT fact_key, question_sha FROM memory_fact_keepouts WHERE tenant_id = ? "
                        "AND session_key = ? AND turn_number = ?", (tenant, session, turn)).fetchall()
'''
    assert ("kazma-core/kazma_core/memory/forget.py", "fact_kept_out") not in EXEMPT
    assert _unnamed_takes(planted, "kazma-core/kazma_core/memory/forget.py") == [
        "kazma-core/kazma_core/memory/forget.py:fact_kept_out"]


# An id in the INSERT alone does not show the writer asked before writing.
_EPISODE_WRITE = re.compile(r"\b(?:INSERT(?:\s+OR\s+\w+)?|REPLACE)\s+INTO\s+episodes\b", re.I)


def _unsafe_turn_paths(source: str, path: str) -> list[str]:
    from tests.test_memory_forget import EPISODE_INSERTS, _LIVE_WRITERS

    def name(call):
        return getattr(call.func, "id", getattr(call.func, "attr", ""))

    def reads(node, variable):
        return any(isinstance(n, ast.Name) and n.id == variable for n in ast.walk(node))

    bad = []
    for fn, node, _ in _functions(source):
        calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
        key = (path, fn)
        # Synthetic seeders declared by test_file_turn_copy_writers. Keep
        # these per function so a new writer in either script still fails.
        synthetic = {("scripts/longmemeval_bench.py", "_seed_history"),
                     ("scripts/memory_scale_speed.py", "build_store")}
        if key not in synthetic and (key not in EPISODE_INSERTS or key in _LIVE_WRITERS):
            checks = [c.lineno for c in calls if name(c) == "refuses_write"
                      and any(k.arg == "turn_uid" for k in c.keywords)]
            if key == ("kazma-core/kazma_core/memory/legacy_tables.py", "restore_legacy_episode_archive"):
                checks.extend(c.lineno for c in calls if name(c) == "_forgotten")
            for call in calls:
                if name(call) in ("execute", "executemany", "executescript") and call.args and any(
                        _EPISODE_WRITE.search(s) for s in _strings(call.args[0])):
                    if not any(line < call.lineno for line in checks):
                        bad.append(f"{fn}: unchecked insert")

        for call in calls:
            if name(call) == "update" and any(k.arg == "forgotten" for k in call.keywords):
                # A turn forget already wrote the ledger. A phrase scrub
                # must do that itself before discarding the queued text.
                if key != ("kazma-core/kazma_core/memory/forget.py", "_scrub_queue") and not any(
                        name(c) == "keep_turn_out" and c.lineno < call.lineno
                        and any(k.arg == "turn_uid" for k in c.keywords) for c in calls):
                    bad.append(f"{fn}: unchecked queue scrub")

        for loop in ast.walk(node):
            if not isinstance(loop, ast.For) or not isinstance(loop.iter, ast.Call) or name(loop.iter) != "stored_turns":
                continue
            if not isinstance(loop.target, ast.Tuple) or len(loop.target.elts) != 4:
                bad.append(f"{fn}: no turn id")
                continue
            _, _, when, uid = loop.target.elts
            # A test on the statement clock is allowed only on the no-id branch.
            protected = set()
            for branch in ast.walk(loop):
                if isinstance(branch, ast.If) and isinstance(branch.test, ast.Name) and branch.test.id == uid.id:
                    protected.update(n for item in branch.orelse for n in ast.walk(item))
            if any(isinstance(n, (ast.If, ast.IfExp)) and n not in protected and reads(n.test, when.id)
                   for n in ast.walk(loop)):
                bad.append(f"{fn}: time decides an identified turn")
    return bad


def test_ledger_before_insert_and_no_clock_for_identified_turns():
    bad = []
    for rel, source in _sources():
        if "stored_turns" in source or "memory_task_queue" in source or _EPISODE_WRITE.search(source):
            bad.extend((rel, reason) for reason in _unsafe_turn_paths(source, rel))
    assert not bad


def test_ledger_and_clock_gate_catches_an_unchecked_writer_and_a_timed_decision():
    planted = """
def write(conn, uid):
    conn.execute("INSERT INTO episodes (metadata_json) VALUES (?)", (uid,))
    refuses_write(conn, turn_uid=uid)

def remember(messages):
    for turn, text, stamp, ident in stored_turns(messages):
        if stamp is not None and since <= stamp <= until:
            keep_turn_out(chat, turn, text, turn_uid=ident)

def scrub(payload):
    payload.update(user_text="", assistant_text="", forgotten=True)
"""
    assert _unsafe_turn_paths(planted, "new_writer.py") == [
        "write: unchecked insert", "remember: time decides an identified turn", "scrub: unchecked queue scrub"]
