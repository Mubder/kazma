"""A source gate reads a node's text in time linear in the module.

Found 2026-12-04: main's Tests shard 4 timed out in
tests/test_memory_rollups.py::test_every_stored_stretch_is_dated_by_its_key_or_at_midday
(38bc9d102 and aa4c9fb93; a timeout, not a hang). The gate asked
``ast.get_source_segment`` for every call in memory/, and that function
splits the whole module into lines on each call -- on Python 3.11 one
character at a time in Python. recall.py's 1,548 calls over its 243 KB were
377 million characters, memory/ 1.2 billion: 49 s on 3.11 on the owner's
PC (9 s on 3.12), past the 120 s per-test timeout on a CI runner.
tests/_source_segment.py answers the same text with each source split once.

Held here: the helper answers exactly what ``ast`` answers, on real modules
and on line ends ``ast`` counts its own way; a scan over a module splits it
once where ``ast`` split it per node (the negative control); and no other
file in the repository calls ``ast.get_source_segment`` (the gate, with its
own negative control).
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest

from tests import _source_segment
from tests._source_segment import source_segment

ROOT = Path(__file__).resolve().parents[1]

#: The only files that may call ``ast.get_source_segment``: the helper's
#: module names it, and this file compares the helper with it.
_ALLOWED = frozenset({"tests/_source_segment.py", "tests/test_source_segment.py"})
_DIRECT = re.compile(r"\bget_source_segment\b")

#: Real modules: the largest one the rollups gate reads (Arabic text in its
#: strings, so UTF-8 columns differ from characters) and a UI one.
_REAL = ("kazma-core/kazma_core/memory/recall.py", "kazma-ui/kazma_ui/nav_menu.py")

#: Line ends ``ast`` counts as the tokenizer does (``\r\n``, ``\r``,
#: ``\n``) next to a form feed and a line separator it does not.
_PLANTED = (
    "x = 1\r\n"
    "def f(a,\r"
    "      b):\n"
    "    return {'k': a,\x0c 'v': 'ملاحظة ' + b}\r\n"
    "y = f(1,\n"
    "      'كاظمة')  # tail"
)


def _positioned(tree: ast.AST) -> list[ast.AST]:
    return [n for n in ast.walk(tree) if getattr(n, "end_col_offset", None) is not None]


@pytest.mark.parametrize("rel", _REAL)
def test_the_helper_answers_what_ast_answers_on_a_real_module(rel: str) -> None:
    source = (ROOT / rel).read_text(encoding="utf-8")
    nodes = _positioned(ast.parse(source))
    assert len(nodes) > 1000, len(nodes)
    # About 400 nodes spread over the module, the first and the last among
    # them: ast's own answer costs a split each, the cost this file is about.
    sample = [*nodes[:: max(1, len(nodes) // 400)], nodes[-1]]
    assert [source_segment(source, n) for n in sample] == [ast.get_source_segment(source, n) for n in sample]


def test_the_helper_answers_what_ast_answers_on_every_line_end() -> None:
    nodes = _positioned(ast.parse(_PLANTED))
    assert any(n.lineno != n.end_lineno for n in nodes)
    assert [source_segment(_PLANTED, n) for n in nodes] == [ast.get_source_segment(_PLANTED, n) for n in nodes]
    # A node with no position answers None, as ast does.
    bare = ast.Name(id="x")
    assert source_segment(_PLANTED, bare) is None and ast.get_source_segment(_PLANTED, bare) is None


def _counting_ast_splits(monkeypatch) -> list[int]:
    count = [0]
    real = ast._splitlines_no_ff

    def counted(*args, **kwargs):
        count[0] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(ast, "_splitlines_no_ff", counted)
    return count


def test_the_rollups_gate_splits_each_module_once(monkeypatch) -> None:
    from tests.test_memory_rollups import _undated_by_key

    rel = _REAL[0]
    source = (ROOT / rel).read_text(encoding="utf-8")
    ast_splits = _counting_ast_splits(monkeypatch)
    _source_segment._lines.cache_clear()
    _undated_by_key(source, rel, bare=True)
    assert ast_splits[0] == 0
    assert _source_segment._lines.cache_info().misses == 1


def test_control_ast_splits_the_module_once_per_node(monkeypatch) -> None:
    """The negative control: the same scan through ``ast.get_source_segment``
    splits recall.py once for every call it reads."""
    source = (ROOT / _REAL[0]).read_text(encoding="utf-8")
    calls = [n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call) and n.args][:200]
    ast_splits = _counting_ast_splits(monkeypatch)
    for node in calls:
        ast.get_source_segment(source, node.args[0])
    assert ast_splits[0] == len(calls) == 200


def _direct_readers(files: dict[str, str]) -> list[str]:
    """Each ``path:line`` outside :data:`_ALLOWED` that names
    ``get_source_segment`` (a call through ``ast`` or an import of it)."""
    found = []
    for rel, source in files.items():
        if rel in _ALLOWED:
            continue
        for lineno, line in enumerate(source.splitlines(), 1):
            if _DIRECT.search(line):
                found.append(f"{rel}:{lineno}")
    return found


def test_no_other_file_reads_a_segment_through_ast() -> None:
    # git grep reads every git-listed Python file as it is in the checkout;
    # the files it names are read again and judged by _direct_readers.
    named = subprocess.run(["git", "grep", "-l", "-w", "get_source_segment", "--", "*.py"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.split()
    assert "tests/_source_segment.py" in named, named
    files = {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in named}
    assert _direct_readers(files) == []


def test_control_the_gate_finds_a_direct_reader() -> None:
    planted = {
        "tests/test_planted.py": "import ast\nseg = ast.get_source_segment(src, node)\n",
        "scripts/planted.py": "from ast import get_source_segment\n",
        "tests/test_fine.py": "from tests._source_segment import source_segment\nseg = source_segment(src, node)\n",
    }
    assert _direct_readers(planted) == ["tests/test_planted.py:2", "scripts/planted.py:1"]
