"""One recall: a fixed number of statements, each text and word normalised once
(C4 of the recall fixes plan, finding 25, 2026-12-03).

At ten times today's store recall's median was 0.182 s, over its 0.15 s budget
(W8). Of the slowest question's 0.493 s, word normalisation took 0.124 s over
44,090 calls -- the same few thousand words over and over: each lane that read
a candidate normalised it again, and the block's cut did once more -- and
SQLite took 0.206 s. A recall also issued statements per hit: each shown
turn's row was read again for the display (the ranking had read it), each
hit's chat was read on its own for the turns around it, and each access bump
was its own UPDATE.

Now:

* a recall normalises each distinct text and word once
  (``query_terms.normalised_once``, held for the recall alone, dropped when it
  ends: nothing outlives it, a forgotten memory's words included);
* the display reads the rows the ranking read (one statement for any it did
  not), the turns around every hit are one statement, the access bumps one per
  table and count, and the memory config is read once;
* nothing a recall returns moves: every benchmark store -- Kazma's, the
  speakers set, the small store and a scale store -- gives the same results
  with the memo and without it.

Gates: the statements of a recall do not grow with what it shows (English and
Arabic); a recall's normalisation is once per text and word; no statement in
recall runs per candidate or hit inside a loop, read from source, but for the
declared bounded loops (a planted per-hit statement is the control).
"""

from __future__ import annotations

import ast
import contextlib
import dataclasses
import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from tests._memory_plant import open_mem

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def mem(tmp_path, monkeypatch):
    yield from open_mem(tmp_path, monkeypatch)


#: (question, the turn each planted memory holds; {i} is its number).
SHOWN = [
    ("What did the vet say about my dog Rex?", "The vet checked my dog Rex today, visit number {i}."),
    ("شنو قال البيطري عن كلبي ريكس؟", "البيطري فحص كلبي ريكس اليوم، الزيارة رقم {i}."),
]


def _plant(texts: list[str]) -> None:
    from kazma_core.memory.dual_write import mirror_episode

    for i, text in enumerate(texts):
        assert mirror_episode(session_id=f"chat{i}", turn_number=1, user_text=text, assistant_text="Noted.")


def _statements(mem, question: str) -> tuple[list[str], Any]:
    """The statements one recall issues on *mem*'s database (SQLite's own,
    inside the full-text index, left out: their number follows the index's
    segments, not recall), and what it returned."""
    from kazma_core.memory.recall import recall

    seen: list[str] = []
    mem.db.set_trace_callback(seen.append)
    try:
        result = recall(question, conn=mem.db, tenant_id="default", limit=8, local_only=True)
    finally:
        mem.db.set_trace_callback(None)
    return [s for s in seen if not s.lstrip().startswith("--")], result


@pytest.mark.parametrize(("question", "said"), SHOWN)
def test_a_recall_issues_the_same_statements_however_many_it_shows(tmp_path, monkeypatch, question, said):
    counts = {}
    for shown in (2, 6):
        (tmp_path / f"n{shown}").mkdir()
        with pytest.MonkeyPatch.context() as patch:
            world = next(open_mem(tmp_path / f"n{shown}", patch))
            _plant([said.format(i=i) for i in range(shown)])
            statements, result = _statements(world, question)
            assert len(result.episodes) >= shown, (shown, [h.content for h in result.episodes])
            # The trace names each statement with its values: its first words
            # tell which it is.
            counts[shown] = Counter(" ".join(re.sub(r"'(?:[^']|'')*'|\b\d+\b", "?", s).split()[:6])
                                    for s in statements)
            world.db.close()
            world.ops.close()
    assert sum(counts[6].values()) == sum(counts[2].values()), sorted((counts[6] - counts[2]).items())


@pytest.mark.parametrize(("question", "said"), SHOWN)
def test_a_recall_normalises_each_text_and_word_once(mem, monkeypatch, question, said):
    from kazma_core.memory import query_terms

    _plant([said.format(i=i) for i in range(4)])
    texts: Counter = Counter()
    words: Counter = Counter()
    text_work = getattr(query_terms, "_content_terms", None)
    word_work = getattr(query_terms, "_normalised_word", None)
    if text_work is None:  # before the memo: every call worked it out
        real_text, real_word = query_terms.content_terms, query_terms.normalised_word

        def counted_text(text, *, digits=False):
            texts[(text, digits)] += 1
            return real_text(text, digits=digits)

        def counted_word(token):
            words[token] += 1
            return real_word(token)

        monkeypatch.setattr(query_terms, "content_terms", counted_text)
        monkeypatch.setattr(query_terms, "normalised_word", counted_word)
    else:
        def counted_text(text, digits):
            texts[(text, digits)] += 1
            return text_work(text, digits)

        def counted_word(token):
            words[token] += 1
            return word_work(token)

        monkeypatch.setattr(query_terms, "_content_terms", counted_text)
        monkeypatch.setattr(query_terms, "_normalised_word", counted_word)
    _statements(mem, question)
    assert texts and words
    assert max(texts.values()) == 1, [k for k, n in texts.items() if n > 1][:3]
    assert max(words.values()) == 1, [k for k, n in words.items() if n > 1][:5]


def test_outside_a_recall_nothing_is_kept():
    """The memo is the recall's: outside one, each call works it out, and
    nothing a recall read stays behind."""
    from kazma_core.memory import query_terms

    with query_terms.normalised_once():
        assert query_terms.content_terms("Zorblaxquint alpha") == ["zorblaxquint", "alpha"]
        assert query_terms._NORMALISED.get()["texts"]
    assert query_terms._NORMALISED.get() is None


# -- nothing a recall returns moves -------------------------------------------


_FACT_ID = re.compile(r"b_[0-9a-f]{20}_[0-9a-f]{6}(?:_[0-9a-f]{6})?")


def _plain(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_plain(v) for v in value)
    return repr(value) if isinstance(value, float) else value


@contextlib.contextmanager
def _recorded() -> Any:
    """Every result ``recall`` returns while the block runs, as text, a fact's
    seeded id by its order of first appearance (the seeding draws it)."""
    from kazma_core.memory import recall as recall_mod

    real, out = recall_mod.recall, []

    def recording(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        out.append(json.dumps(_plain(result), ensure_ascii=False, sort_keys=True))
        return result

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recall_mod, "recall", recording)
        yield out
    names: dict[str, str] = {}
    out[:] = [_FACT_ID.sub(lambda m: names.setdefault(m.group(0), f"B{len(names)}"), line) for line in out]


@contextlib.contextmanager
def _as_before() -> Any:
    """Recall as before C4: every text and word worked out again, every row
    read again, the config read each time."""
    from kazma_core.memory import query_terms
    from kazma_core.memory import recall as recall_mod

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(query_terms, "normalised_once", contextlib.nullcontext)
        patch.setattr(recall_mod, "_remember_rows", lambda rows: None)
        patch.setattr(recall_mod, "_memory_cfg", lambda: __import__(
            "kazma_core.memory.config", fromlist=["read_memory_cfg"]).read_memory_cfg() or {})
        yield


def _bench_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("memory_bench_c4", REPO / "scripts" / "memory_bench.py")
    mb = importlib.util.module_from_spec(spec)
    sys.modules["memory_bench_c4"] = mb
    spec.loader.exec_module(mb)
    return mb


def _benchmark_stores() -> None:
    """Kazma's store (some of each set), the speakers set and the small store,
    on their recorded vectors (no model)."""
    from kazma_core.memory import benchmark

    mb = _bench_script()
    data = benchmark.load_dataset()
    data = {**data, "questions": data["questions"][::4], "second": (data.get("second") or [])[::4]}
    replay = benchmark.ReplayEmbedder(mb.VECTORS)
    a, b = mb._patched(replay, replay.model)
    with a, b:
        benchmark.run_benchmark(data)
    fixtures = REPO / "tests" / "fixtures" / "memory_bench"
    with pytest.MonkeyPatch.context() as patch:
        speakers = benchmark.SpeakerReplay(fixtures / "vectors.npz", fixtures / "speakers_vectors.npz")
        patch.setattr("kazma_core.memory.embedder.get_embedder", lambda: speakers)
        patch.setattr("kazma_core.memory.embedder.get_embedding_model_name", lambda: speakers.model)
        benchmark.run_speaker_benchmark()
    with pytest.MonkeyPatch.context() as patch:
        small = benchmark.ReplayEmbedder(fixtures / "vectors.npz")
        patch.setattr("kazma_core.memory.embedder.get_embedder", lambda: small)
        patch.setattr("kazma_core.memory.embedder.get_embedding_model_name", lambda: small.model)
        patch.setattr("kazma_core.memory.recall._recall_deadline_s", lambda: 300.0)
        whole = benchmark.load_dataset()
        benchmark.run_small_store_benchmark(questions=[q["id"] for q in whole["questions"][::6]])


def test_every_benchmark_store_gives_the_same_results_with_the_memo_and_without():
    with _recorded() as now:
        _benchmark_stores()
    with _recorded() as before, _as_before():
        _benchmark_stores()
    assert len(now) == len(before) > 60
    moved = [i for i, (x, y) in enumerate(zip(now, before, strict=True)) if x != y]
    assert not moved, (len(moved), now[moved[0]][:300], before[moved[0]][:300])


def _scale_results(tmp_path) -> dict[str, list[str]]:
    """The scale bench's store (its own insert and question set, a stub
    embedder): every result, with the memo ("now") and without ("before"),
    each way on its own copy (a recall's access bumps are writes)."""
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import memory_scale_speed as scale
    finally:
        sys.path.pop(0)
    path = tmp_path / "scale.db"
    embedder = scale.StubEmbedder()
    scale.build_store(path, embedder, factor=1, episodes=120, fact_every=10)
    results = {}
    for way in ("now", "before"):
        copy = tmp_path / f"{way}.db"
        scale._copy_store(path, copy)
        conn = sqlite3.connect(copy)
        conn.row_factory = sqlite3.Row
        try:
            with scale._patched(embedder), _recorded() as got, (_as_before() if way == "before"
                                                               else contextlib.nullcontext()):
                for q in scale.QUESTIONS:
                    scale._product_recall(q["text"], conn)
            results[way] = got
        finally:
            conn.close()
    assert len(results["now"]) == len(scale.QUESTIONS)
    return results


def test_a_scale_store_gives_the_same_results_with_the_memo_and_without(tmp_path):
    results = _scale_results(tmp_path)
    assert results["now"] == results["before"]


def test_control_a_wrong_memo_is_caught_by_the_comparison(tmp_path, monkeypatch):
    """The comparison above holds only if ``_as_before`` turns the memo off,
    and recall works only through it: a memo planted wrong (each word's normal
    form loses its last letter, while the memo is on) moves the results the
    comparison reads."""
    from kazma_core.memory import query_terms

    real = query_terms._normalised_word
    monkeypatch.setattr(query_terms, "_normalised_word",
                        lambda token: real(token)[:-1] if query_terms._NORMALISED.get() is not None else real(token))
    results = _scale_results(tmp_path)
    assert results["now"] != results["before"]


def test_inside_a_recall_the_memo_is_on_and_as_before_it_is_off(mem, monkeypatch):
    from kazma_core.memory import query_terms
    from kazma_core.memory import recall as recall_mod

    _plant(["The vet checked my dog Rex today."])
    seen: list[object] = []
    real = recall_mod._rank_by_evidence

    def looking(*args: Any, **kwargs: Any) -> Any:
        seen.append(query_terms._NORMALISED.get())
        return real(*args, **kwargs)

    monkeypatch.setattr(recall_mod, "_rank_by_evidence", looking)
    recall_mod.recall("What did the vet say?", conn=mem.db, tenant_id="default", local_only=True)
    assert seen and all(memo is not None for memo in seen)
    seen.clear()
    with _as_before():
        recall_mod.recall("What did the vet say?", conn=mem.db, tenant_id="default", local_only=True)
    assert seen and all(memo is None for memo in seen)


# -- no statement per candidate or hit, read from source ----------------------


#: A loop in recall that may issue a statement each time round, and why it is
#: bounded. Any other loop that does fails the gate. An IN list's chunks
#: (``range(0, len(x), n)``) and an OR list's (``_or_chunks(x)``, a statement
#: a ``_OR_TERMS`` items: ``tests/test_or_terms_bounded.py``) are allowed
#: everywhere.
DECLARED_LOOPS = {
    ("_list_siblings", "ranked[:_LIST_SIBLINGS_OF]"): "the first few ranked facts only (_LIST_SIBLINGS_OF)",
    ("_by_event", "ranked"): "one per event among the ranked facts: each event's latest occasions, by a "
                             "per-event order and LIMIT one statement does not keep; a question names few events",
    ("_belief_neighbourhood", "range(max(1, rounds))"): "the fact graph's hops (memory.v2 rounds), each one read",
    ("flush_access_bumps", "('beliefs', 'episodes')"): "the two tables",
    ("flush_access_bumps", "groups.items()"): "one per count and time; a recall's bumps share both",
}
_CHUNKS = re.compile(r"^(?:range\(0, len\(\w+\), \w+\)|_or_chunks\(\w+\))$")
_STATEMENT = ("execute", "executemany", "executescript")


def _statement_functions(tree: ast.Module) -> set[str]:
    """The module's functions that issue a statement, directly or through
    another of its functions."""
    defs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    calls: dict[str, set[str]] = {}
    found: set[str] = set()
    for name, fn in defs.items():
        called = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                attr = getattr(node.func, "attr", "")
                if attr in _STATEMENT:
                    found.add(name)
                called.add(getattr(node.func, "id", "") or attr)
        calls[name] = called & set(defs)
    while more := {n for n, c in calls.items() if c & found} - found:
        found |= more
    return found


def _per_item(source: str) -> list[tuple[str, str]]:
    """(function, the loop's iteration) of each loop in *source* whose body
    issues a statement, directly or through a function that does."""
    tree = ast.parse(source)
    issuing = _statement_functions(tree)
    out: set[tuple[str, str]] = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for loop in ast.walk(fn):
            if isinstance(loop, (ast.For, ast.AsyncFor)):
                bodies, over = loop.body + loop.orelse, ast.unparse(loop.iter)
            elif isinstance(loop, ast.While):
                bodies, over = loop.body + loop.orelse, ast.unparse(loop.test)
            elif isinstance(loop, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
                bodies = [loop.elt, *(c for g in loop.generators for c in g.ifs)]
                over = ast.unparse(loop.generators[0].iter)
            elif isinstance(loop, ast.DictComp):
                bodies = [loop.key, loop.value, *(c for g in loop.generators for c in g.ifs)]
                over = ast.unparse(loop.generators[0].iter)
            else:
                continue
            for body in bodies:
                for node in ast.walk(body):
                    if isinstance(node, ast.Call):
                        attr = getattr(node.func, "attr", "")
                        if attr in _STATEMENT or (getattr(node.func, "id", "") or attr) in issuing:
                            out.add((fn.name, over))
    return sorted(out)


def _undeclared(source: str) -> list[tuple[str, str]]:
    return [(fn, over) for fn, over in _per_item(source)
            if not _CHUNKS.match(over) and (fn, over) not in DECLARED_LOOPS]


def test_no_statement_runs_per_candidate_or_hit_in_recall():
    source = (REPO / "kazma-core/kazma_core/memory/recall.py").read_text(encoding="utf-8")
    found = _per_item(source)
    assert len(found) >= 5, "the gate reads no loop that issues a statement: is the source where it looks?"
    assert _undeclared(source) == []
    assert set(DECLARED_LOOPS) <= set(found), "declared, and no such loop any more"


def test_negative_control_a_planted_statement_per_hit_is_found():
    planted = ("def _read(conn, eid):\n    return conn.execute('SELECT 1 WHERE id = ?', (eid,)).fetchone()\n"
               "def _show(conn, hits):\n    return [_read(conn, h.id) for h in hits]\n"
               "def _bump(conn, hits):\n    for h in hits:\n        conn.execute('UPDATE t SET n = n + 1 WHERE id = ?', (h,))\n"
               "def _chunked(conn, ids):\n    for start in range(0, len(ids), 500):\n"
               "        conn.execute('SELECT 1')\n"
               "def _or_chunked(conn, hits):\n    for chunk in _or_chunks(hits):\n"
               "        conn.execute('SELECT 1')\n"
               "def _sliced(conn, hits):\n    for chunk in _or_chunks(hits[1:]):\n"
               "        conn.execute('SELECT 1')\n")
    assert _undeclared(planted) == [("_bump", "hits"), ("_show", "hits"), ("_sliced", "_or_chunks(hits[1:])")]


# -- a read of rows by their ids picks them by the key ---------------------------
#
# With no statistics (Kazma runs no ANALYZE on the memory stores), SQLite read
# "WHERE tenant_id = ? AND id IN (...)" through a tenant index from about ten
# ids on: every row of the tenant, on a one-person install every row. Recall's
# own tenant check of its candidates took 20 ms a call at ten times the store
# (0.05 ms by the key), twice a recall. ``+tenant_id`` keeps the same rows and
# lets the key pick them.

#: The memory tables keyed by ``id`` alone (an entity's key holds its tenant).
_ID_KEYED = re.compile(
    r"\b(?:FROM|JOIN|UPDATE)\s+(?:episodes|beliefs|beliefs_archive|memory_summaries|procedural_dags)\b", re.I)
_BY_IDS = re.compile(r"(?<![\w.])(?:\w+\.)?id\s+IN\s*\(", re.I)
#: A tenant test the planner may seek by: bare, ANDed (``? IS NULL OR
#: tenant_id = ?`` it cannot seek by, and ``+tenant_id`` it does not).
_TENANT_SEEK = re.compile(r"(?<![+\w.])(?<!OR )(?:\w+\.)?tenant_id\s*=\s*\?", re.I)
_SEGMENT = re.compile(r"\b(?:SELECT|UNION)\b", re.I)


def _scans_the_tenant(source: str) -> list[int]:
    """Lines of *source* whose statement reads rows of an id-keyed memory
    table by an id list beside a bare tenant equality."""
    tree = ast.parse(source)
    inner = {id(v) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for v in n.values}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(v.value if isinstance(v, ast.Constant) else "{x}" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inner:
            text = node.value
        else:
            continue
        if any(_ID_KEYED.search(part) and _BY_IDS.search(part) and _TENANT_SEEK.search(part)
               for part in _SEGMENT.split(text)) or (
                _ID_KEYED.search(text) and _BY_IDS.search(text) and _TENANT_SEEK.search(text)
                and not _SEGMENT.search(text)):
            out.append(node.lineno)
    return out


def test_no_read_by_ids_scans_the_tenant():
    import subprocess

    listed = subprocess.run(["git", "ls-files", "kazma-*/**/*.py"], cwd=REPO, capture_output=True, text=True,
                            check=True).stdout.split()
    # An empty listing would pass: the gate reads the product (the C4 review).
    assert "kazma-core/kazma_core/memory/recall.py" in listed and len(listed) > 1000
    found = {rel: lines for rel in listed
             if "tenant_id" in (src := (REPO / rel).read_text(encoding="utf-8")) and (lines := _scans_the_tenant(src))}
    assert found == {}, found


def test_negative_control_a_read_by_ids_beside_a_bare_tenant_is_found():
    planted = ('a = conn.execute(f"SELECT id FROM episodes WHERE tenant_id = ? AND id IN ({m})", x)\n'
               'b = conn.execute(f"SELECT id FROM beliefs b WHERE b.id IN ({m}) AND b.tenant_id = ?", x)\n'
               'c = conn.execute(f"SELECT id FROM episodes WHERE +tenant_id = ? AND id IN ({m})", x)\n'
               'd = conn.execute(f"SELECT id FROM episodes WHERE id IN ({m}) AND (? IS NULL OR tenant_id = ?)", x)\n'
               'e = conn.execute(f"SELECT id FROM entities WHERE tenant_id = ? AND id IN ({m})", x)\n')
    assert _scans_the_tenant(planted) == [1, 2]


def test_recalls_tenant_check_reads_its_candidates_by_the_key(mem):
    """The statement recall checks its candidates' tenant with
    (``_own_episodes``), as SQLite plans it for 40 ids."""
    from kazma_core.memory import recall as recall_mod
    from kazma_core.memory.recall import RecallHit

    seen: list[str] = []
    mem.db.set_trace_callback(seen.append)
    try:
        # A space other than the owner's: the owner's alone is not narrowed
        # on an install that does not enforce Spaces (tenant_view.narrowed_to).
        recall_mod._own_episodes(mem.db, "another-space", [RecallHit(id=f"e_{i:024x}", content="", score=0.0)
                                                          for i in range(40)])
    finally:
        mem.db.set_trace_callback(None)
    [statement] = [s for s in seen if "FROM episodes" in s]
    plan = " ".join(str(r[3]) for r in mem.db.execute("EXPLAIN QUERY PLAN " + statement))
    assert "(id=?)" in plan and "tenant_id=?" not in plan, plan
