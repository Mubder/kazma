"""A question's Arabic word meets the memory's plain word (C3 of the recall
fixes plan, 2026-12-02).

Recall weighs a memory by its meaning and by how many of the question's
content words it holds (``query_terms.coverage``). The words were compared as
they were written, so "ما هي سلالة كلبي؟" ("What breed is my dog?") held half
its words in a memory that says "كلب", where the English question holds them
all: English writes "my" and "to" as words of their own, Arabic onto the
word ("كلبي", "لمتحف"). And a Modern Standard Arabic question counted its
function words (يمكنك, قمت, بما, لدي) as content words, so it had more words
to hold than its English twin.

The fix: the stopwords hold MSA's function words, and ``coverage`` reads the
question as it was written (``asked=``): a question's word without the
one-letter preposition or the "my" ending it was asked with also meets the
memory's word -- "my" read by ``word_search``'s rule, so a name ("سامي") and
a word whose ending is its own keep their last letter. One way only: read
the other way too, a memory's "سيارتي" (its speaker's car) met "شنو سيارة
عمر؟" in a shared space, and precision fell on the locked sets (measured).

The class: every product call of ``coverage`` passes the question as written
(read from the git-listed source), or passes ``asked=""`` in a file declared
below with its measured reason -- the fact lane, whose "my" is read by its
own tables (``fact_names.asked_as_mine``): with the question's forms too, a
fact in another sense was shown more often. The planted calls are its control.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest
from kazma_core.memory.query_terms import _asked_forms, content_terms, coverage

ROOT = Path(__file__).resolve().parents[1]
_MODULE = "kazma_core.memory.query_terms"

#: (question, a memory that holds every word of it in its plain form).
MET = [
    ("What breed is my dog?", "Our dog is a golden retriever breed."),
    ("شنو سلالة كلبي؟", "عندنا كلب من سلالة جولدن."),
    ("ما هي سلالة كلبي؟", "عندنا كلب من سلالة جولدن."),
    ("How many times did I go to a museum?", "I went to a museum two times."),
    ("كم مرة رحت لمتحف؟", "رحت مرة إلى متحف الفن."),
    ("كم مرة ذهبت لمتحف؟", "ذهبت مرة إلى متحف الفن."),
    ("Which university did I present my thesis at?", "I will present the thesis at Kuwait University."),
    ("في أي جامعة قدمت أطروحتي؟", "قدمت الأطروحة في جامعة الكويت."),
]


@pytest.mark.parametrize(("question", "memory"), MET)
def test_an_affixed_question_word_meets_the_memorys_plain_word(question: str, memory: str) -> None:
    assert coverage(content_terms(question), memory, asked=question) == 1.0


@pytest.mark.parametrize(("question", "memory"), [pair for pair in MET if not pair[0].isascii()])
def test_negative_control_without_the_question_as_written_the_word_is_unmet(question: str, memory: str) -> None:
    """Today's terms compared as they are (the old reading): the Arabic
    question holds less of the memory than its English twin."""
    assert coverage(content_terms(question), memory) < 1.0


def test_a_memorys_my_is_its_speakers_not_the_askers() -> None:
    question = "شنو سيارة عمر؟"
    assert coverage(["سياره"], "سيارتي حمراء", asked=question) == 0.0
    assert coverage(["سياره"], "سيارة عمر حمراء", asked=question) == 1.0


@pytest.mark.parametrize(("question", "word", "not_a_form"), [
    ("وين سامي؟", "سامي", "سام"),  # a name keeps its last letter
    ("هذا شي عادي؟", "عادي", "عاد"),  # a word whose ending is its own
    ("كم مرة رحت المستشفى؟", "مستشفي", "مستشف"),  # written with alef maqsura: no "my"
    ("شنو ذكرى زواجنا؟", "ذكري", "ذكر"),
])
def test_a_word_whose_last_letter_is_its_own_keeps_it(question: str, word: str, not_a_form: str) -> None:
    assert word in content_terms(question)
    assert not_a_form not in _asked_forms(question).get(word, frozenset())


def test_a_word_with_both_a_preposition_and_my() -> None:
    assert {"متحف", "متحفي", "لمتحف"} <= _asked_forms("لمتحفي")["لمتحفي"]


@pytest.mark.parametrize(("english", "msa"), [
    ("Can you remind me what you suggested?", "هل يمكنك أن تذكرني بما اقترحته؟"),
    ("How many tanks do I have?", "كم حوض لدي؟"),
    ("Was I at the museum?", "هل كنت في المتحف؟"),
])
def test_msa_function_words_are_not_content_words(english: str, msa: str) -> None:
    assert len(content_terms(msa)) == len(content_terms(english))


# ── the class gate ───────────────────────────────────────────────────────

#: A file whose calls may pass ``asked=""`` (the words as written), and why.
DECLARED: dict[str, str] = {
    "kazma-core/kazma_core/memory/recall.py":
        "a fact's words (_rank_by_evidence for kind 'belief', the mirror's fact top-up): a fact's 'my' is read by "
        "fact_names.asked_as_mine; with the question's forms as well, the fact kinds' told set showed a fact in "
        "another sense more often (Gulf 18 -> 19 of 70, 41 -> 42), measured 2026-12-02",
}


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


def _own_nodes(scope: ast.AST):
    """The nodes of *scope*'s own body: a nested function or class is named
    here, its body is its own scope."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, _SCOPES):
            todo.extend(ast.iter_child_nodes(node))


def _bindings(scope: ast.AST) -> dict[str, bool]:
    """The names *scope* binds, each True when it is ``query_terms.coverage``
    (imported, under any name) and False when it is anything else (a
    parameter, an assignment, another import): Python's rule, a name bound
    anywhere in a function is that function's own."""
    out: dict[str, bool] = {}
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = scope.args
        out |= {arg.arg: False for arg in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg) if arg}
    for node in _own_nodes(scope):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = alias.asname or alias.name
                out[name] = out.get(name, False) or (node.module == _MODULE and alias.name == "coverage")
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.setdefault(node.id, False)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.setdefault(node.name, False)
    return out


def _unasked(source: str) -> list[tuple[int, str]]:
    """Where *source* calls ``query_terms.coverage`` with no ``asked=``, or
    hands it on as a value (``partial``, a table, a default): ``(line,
    "missing")``; where it passes ``asked=""``: ``(line, "blank")``. However
    it was imported; a name is read in its own scope (another function's
    ``coverage = report.get(...)`` is not it)."""
    tree = ast.parse(source)
    modules = {_MODULE}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "kazma_core.memory":
            modules |= {a.asname or a.name for a in node.names if a.name == "query_terms"}
        elif isinstance(node, ast.Import):
            modules |= {a.asname for a in node.names if a.name == _MODULE and a.asname}

    def is_coverage(node: ast.AST, stack: list[dict[str, bool]]) -> bool:
        if isinstance(node, ast.Name):
            return next((scope[node.id] for scope in reversed(stack) if node.id in scope), False)
        return isinstance(node, ast.Attribute) and node.attr == "coverage" and _dotted(node.value) in modules

    out: list[tuple[int, str]] = []

    def visit(node: ast.AST, stack: list[dict[str, bool]]) -> None:
        if isinstance(node, _SCOPES):
            stack = [*stack, _bindings(node)]
        if isinstance(node, ast.Call) and is_coverage(node.func, stack):
            asked = next((k.value for k in node.keywords if k.arg == "asked"), None)
            if asked is None:
                out.append((node.lineno, "missing"))
            elif isinstance(asked, ast.Constant) and asked.value == "":
                out.append((node.lineno, "blank"))
            for child in (*node.args, *node.keywords):
                visit(child, stack)
            return
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load) and is_coverage(node, stack):
            out.append((node.lineno, "missing"))
            return
        for child in ast.iter_child_nodes(node):
            visit(child, stack)

    visit(tree, [_bindings(tree)])
    return sorted(out)


def _calls(source: str) -> int:
    return source.count("coverage(")


def _product_sources() -> list[Path]:
    listed = subprocess.run(["git", "ls-files", "kazma-*/**/*.py", "scripts/*.py"], cwd=ROOT, capture_output=True,
                            text=True, check=True).stdout.split()
    return [ROOT / p for p in listed]


def test_every_coverage_call_passes_the_question_as_written() -> None:
    found: dict[str, list[tuple[int, str]]] = {}
    blank: set[str] = set()
    seen = 0
    for path in _product_sources():
        source = path.read_text(encoding="utf-8")
        if "coverage" not in source or path.name == "query_terms.py":
            continue
        rel = path.relative_to(ROOT).as_posix()
        seen += _calls(source)
        lines = _unasked(source)
        blank |= {rel for _line, why in lines if why == "blank"}
        wrong = [(line, why) for line, why in lines if why == "missing" or rel not in DECLARED]
        if wrong:
            found[rel] = wrong
    assert seen >= 5, "the gate reads no call of coverage: is the source where it looks?"
    assert not found, f"coverage called without the question as written (asked=), or asked='' undeclared: {found}"
    assert set(DECLARED) == blank, "declared, and no asked='' there any more"


@pytest.mark.parametrize("planted", [
    "from kazma_core.memory.query_terms import coverage\ncov = coverage(terms, cand.text, digits=True)\n",
    "from kazma_core.memory.query_terms import content_terms, coverage as share\nok = share(terms, body) >= 0.5\n",
    "from kazma_core.memory import query_terms\nx = query_terms.coverage(terms, text)\n",
    "from kazma_core.memory import query_terms as qt\nx = qt.coverage(terms, text)\n",
    "import kazma_core.memory.query_terms as qt\nx = qt.coverage(terms, text)\n",
    "import kazma_core.memory.query_terms\nx = kazma_core.memory.query_terms.coverage(terms, text)\n",
    "from kazma_core.memory.query_terms import coverage\nfrom functools import partial\nf = partial(coverage, terms)\n",
    "from kazma_core.memory.query_terms import coverage\nSCORERS = {'words': coverage}\n",
    "def f(terms, text):\n    from kazma_core.memory.query_terms import coverage\n"
    "    return coverage(terms, text, digits=True, **{})\n",
])
def test_negative_control_the_gate_sees_a_call_without_the_question(planted: str) -> None:
    assert "missing" in {why for _line, why in _unasked(planted)}


def test_negative_control_the_gate_sees_a_call_that_passes_no_question() -> None:
    planted = "from kazma_core.memory.query_terms import coverage\ncov = coverage(terms, text, asked='')\n"
    assert _unasked(planted) == [(2, "blank")]


@pytest.mark.parametrize("planted", [
    "from kazma_core.memory.query_terms import coverage\ncov = coverage(terms, cand.text, digits=True, asked=query)\n",
    "from kazma_core.memory import query_terms\nx = query_terms.coverage(terms, text, asked=topic)\n",
    "def coverage(a, b):\n    return 0.0\nx = coverage(1, 2)\n",  # another module's own coverage
    # knowledge_index's shape: imported in one function, a local value of
    # the same name in another.
    "def judge(terms, text, query):\n    from kazma_core.memory.query_terms import coverage\n"
    "    return coverage(terms, text, asked=query)\n"
    "def metrics(report):\n    coverage = report.get('coverage') or {}\n    return sorted(coverage.items())\n",
])
def test_a_call_with_the_question_passes_the_gate(planted: str) -> None:
    assert not _unasked(planted)
