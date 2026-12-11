"""Gate: every writer of a chat turn's memory stamps the turn's id
(section 15 I, 2026-12; section 28: with a negative control).

Before turns had ids, a turn with a file was written twice -- the live
writer's copy with the file's text, turn reconcile's with the stored message
-- and neither copy named its turn: a forget of one left the other, and only
a one-time pass (``memory/file_turn_copies.py``) could tie them back. A copy
written today carries the turn's id (``forget.TURN_UID`` in its metadata),
and a forget by id takes every copy, whatever its number or text. So, read
from the git-listed source:

1. every call that writes an episode of a turn (``write_episode``,
   ``mirror_episode``) hands the episode its turn's id in its metadata, or is
   declared below with why its turns have none;
2. every other statement that inserts an episode is declared, with why it
   writes no chat turn's copy -- ``dual_write`` is the one writer.
"""

from __future__ import annotations

import ast
import re

from tests._keyword_gate import ROOT, product_sources
from tests._source_segment import source_segment

#: What names a turn's id where an episode's metadata is built.
_NAMES_THE_ID = ("TURN_UID", "turn_uid", "_with_turn_uid")
_WRITERS = ("write_episode", "mirror_episode")
#: The one episode writer: it stamps what its callers hand it.
_THE_WRITER = "kazma-core/kazma_core/memory/dual_write.py"
#: (path, function) of a writer call whose turns have no id, each with why.
EXEMPT = {
    ("kazma-core/kazma_core/memory/history_import.py", "import_history"):
        "another app's exported chat: no turn of a chat here, so no id (outside text, section 15 H2)",
    ("scripts/memory_soak.py", "_child"):
        "the soak's synthetic chats: each turn its own, no stored chat",
}
#: Modules that insert an episode with a statement of their own, each with why
#: it is no chat turn's copy.
INSERTS = {
    _THE_WRITER: "the one episode writer",
    "kazma-core/kazma_core/memory/swarm_bridge.py": "a swarm task's result (session swarm:*), no chat turn",
    "kazma-core/kazma_core/memory/legacy_tables.py": "a V1 table's rows restored as they were, before turns",
    "kazma-core/kazma_core/memory/backfill_v2.py": "the V1 store backfilled once, before turns had ids",
    "kazma-core/kazma_core/memory/benchmark.py": "a benchmark's synthetic turns",
    "kazma-core/kazma_core/memory/eval_golden.py": "the golden evaluation's synthetic turns",
    "scripts/cleanup_live_leftovers.py":
        "rows the Postgres mirror kept, restored as they were: their own metadata, turn id and all, the "
        "ledger asked by it first",
    "scripts/longmemeval_bench.py": "a benchmark's synthetic turns",
    "scripts/memory_scale_speed.py": "a speed measure's synthetic turns",
}
_INSERT = re.compile(r"\bINSERT\s+(?:OR\s+\w+\s+)?INTO\s+episodes\b", re.IGNORECASE)


def _sources() -> list[tuple[str, str]]:
    out = []
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if "/tests/" in rel or not path.exists() or not rel.endswith(".py"):
            continue
        out.append((rel, path.read_text(encoding="utf-8")))
    return out


def _call_name(node: ast.Call) -> str:
    func = node.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _names_the_id(text: str) -> bool:
    return any(word in text for word in _NAMES_THE_ID)


def _metadata_names_the_id(source: str, function: ast.AST, call: ast.Call) -> bool:
    """The call's metadata names the turn's id: in its own expression, or --
    a name -- in what the function assigns or adds to that name."""
    meta = next((k.value for k in call.keywords if k.arg == "metadata"), None)
    if meta is None:
        return False
    if _names_the_id(source_segment(source, meta) or ""):
        return True
    named = {n.id for n in ast.walk(meta) if isinstance(n, ast.Name)}
    for node in ast.walk(function):
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id in named for t in targets) \
                    and _names_the_id(source_segment(source, node) or ""):
                return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "update" \
                and isinstance(node.func.value, ast.Name) and node.func.value.id in named \
                and _names_the_id(source_segment(source, node) or ""):
            return True
    return False


def _writes_without_the_id(source: str, path: str) -> list[str]:
    """``path:line function`` of each episode write of a turn that hands no id."""
    out: list[str] = []
    tree = ast.parse(source)
    for call, outer, inner in _writer_calls(tree):
        kws = {k.arg for k in call.keywords}
        if None in kws or "session_id" not in kws:
            continue  # a pass-through of the caller's arguments, or not an episode write
        if path == _THE_WRITER or (path, inner.name) in EXEMPT or (path, outer.name) in EXEMPT:
            continue
        if not _metadata_names_the_id(source, outer, call):
            out.append(f"{path}:{call.lineno} {inner.name}")
    return out


def _writer_calls(tree: ast.AST):
    """``(call, outermost function, innermost function)`` of each writer call
    inside a function: what a nested function hands is often built around it."""
    def visit(node: ast.AST, outer: ast.AST | None, inner: ast.AST | None):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield from visit(child, outer or child, child)
                continue
            if isinstance(child, ast.Call) and _call_name(child) in _WRITERS and inner is not None:
                yield child, outer, inner
            yield from visit(child, outer, inner)

    yield from visit(tree, None, None)


def _undeclared_inserts(source: str, path: str) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _INSERT.search(node.value) \
                and path not in INSERTS:
            out.append(f"{path}:{node.lineno}")
    return out


def test_every_writer_of_a_turns_memory_stamps_the_turns_id():
    found = []
    for rel, source in _sources():
        if any(name in source for name in _WRITERS):
            found += _writes_without_the_id(source, rel)
    assert found == [], f"a turn's memory written without its turn's id (a forget by id misses it): {found}"


def test_every_other_insert_of_an_episode_is_declared():
    found = []
    for rel, source in _sources():
        if "episodes" in source:
            found += _undeclared_inserts(source, rel)
    assert found == [], f"an episode inserted outside the one writer, undeclared: {found}"


def test_the_declared_writers_and_inserts_exist():
    """Each entry names code that is there: a stale one hides nothing."""
    sources = dict(_sources())
    for path, function in EXEMPT:
        assert re.search(rf"def {function}\(", sources[path]), (path, function)
    for path in INSERTS:
        assert _INSERT.search(sources[path]), path


def test_the_gate_reads_the_live_writers():
    """The live writer and turn reconcile are each read, and pass."""
    for path, function in (("kazma-core/kazma_core/memory/consolidator.py", "_mirror_turn_to_v2"),
                           ("kazma-core/kazma_core/memory/turn_reconcile.py", "_reconcile_session"),
                           ("kazma-core/kazma_core/agent/tool_builtins/memory.py", "_memory_store_sync")):
        source = (ROOT / path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        fn = next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and n.name == function), None)
        assert fn is not None, (path, function)
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _call_name(n) in _WRITERS]
        assert calls and all(_metadata_names_the_id(source, fn, c) for c in calls), (path, function)


def test_the_gate_sees_the_writers_as_they_were_before_ids():
    """Negative control: turn reconcile's and the live writer's calls before
    2026-12 -- the turn's author and outside stamp, no id -- and a note whose
    metadata never gets one, are each caught; the same calls naming the id
    are not."""
    planted = '''
def _reconcile_session(conn, row, thread, index, question, answer, at, author, outside):
    from kazma_core.memory.dual_write import mirror_episode
    return mirror_episode(session_id=thread, turn_number=index, user_text=question, assistant_text=answer,
                          tenant_id=row["tenant_id"], source="turn_reconcile", created_at=at,
                          metadata=_stamped(episode_metadata(row["tenant_id"], author), outside))

def _mirror_turn_to_v2(session_id, turn, user_text, assistant_text, tenant_id, said_by, outside):
    return write_episode(session_id=session_id or "unknown", turn_number=turn, user_text=user_text,
                         assistant_text=assistant_text, tenant_id=tenant_id,
                         metadata=_stamped(episode_metadata(tenant_id, said_by), outside))

def _note(text, thread, turn):
    note_meta = {"chat": thread, "chat_turn": turn}
    return mirror_episode(session_id="memory_store", turn_number=turn, user_text=text, metadata=note_meta)

def _named(thread, index, question, uid):
    meta = {"source": "x"}
    meta[TURN_UID] = uid
    return mirror_episode(session_id=thread, turn_number=index, user_text=question, metadata={TURN_UID: uid})

def _forwarded(**kwargs):
    return mirror_episode(**kwargs)
'''
    assert _writes_without_the_id(planted, "planted") == [
        "planted:4 _reconcile_session", "planted:9 _mirror_turn_to_v2", "planted:15 _note"]


def test_the_insert_gate_sees_a_new_writer():
    """Negative control: an episode inserted by a module of its own."""
    planted = 'SQL = "INSERT OR IGNORE INTO episodes (id, session_id, user_text) VALUES (?, ?, ?)"\n'
    assert _undeclared_inserts(planted, "kazma-core/kazma_core/memory/new_writer.py") == [
        "kazma-core/kazma_core/memory/new_writer.py:1"]
    assert _undeclared_inserts(planted, _THE_WRITER) == []
