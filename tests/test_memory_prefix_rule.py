"""One rule for a one-letter Arabic prefix (the stage 2 third review of the
recall fixes, 2026-12-02; §35: one copy of a decision).

A reader that sets a one-letter prefix aside (و ب ل ك ف) and compares what is
left with another word turns words into other words when too little is left:
"لطيف" (kind) read as "طيف" (a spectre) on the question's side
(``query_terms._asked_forms``), "بكرة" (tomorrow) as "كرة" and "بسام" as "سام"
on the user's side beside outside text (``outside_source._word_forms``),
where a planted value was then filed as the user's own. The two readers had
two copies of the rule (three letters left for ب and ل); both now ask
``query_terms.without_prefix``: four letters or more left, a known name never.

The gate reads every git-listed module of ``kazma_core`` for a function that
checks a word's letter against a prefix alphabet and slices the word after
it. Each such function asks the one rule, or is declared below with the
closed list it compares against (a conjunction before a grammar word, a
name, a weekday) -- or, for the one open-vocabulary reader left on its own
rule, why it is not on the shared rule yet. Both copies of 4f6886997 are its
negative control.
"""

from __future__ import annotations

import ast

import pytest

from tests._keyword_gate import ROOT, product_sources

PREFIX_LETTERS = frozenset("وبلكف")

#: The readers that compare what is left with any word, and ask the one rule.
SHARED = {
    ("kazma-core/kazma_core/memory/query_terms.py", "_asked_forms"),
    ("kazma-core/kazma_core/memory/outside_source.py", "_word_forms"),
}

_AND = "'and'/'so' before a word of a closed list"
#: (file, function) that set a prefix aside on their own, and why.
DECLARED: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/memory/arabic_facts.py", "_Word.__init__"): _AND + " (the fact tables' words)",
    ("kazma-core/kazma_core/memory/clause_subject.py", "_arabic_verb_person"): _AND + " (a verb's person forms)",
    ("kazma-core/kazma_core/memory/clause_subject.py", "_classify"): _AND + " (the clause tables' words)",
    ("kazma-core/kazma_core/memory/clause_subject.py", "_third_person_pronoun"): _AND + " (the pronouns)",
    ("kazma-core/kazma_core/memory/clause_subject.py", "_negates"): _AND + " (the negations)",
    ("kazma-core/kazma_core/memory/event_text.py", "_says_one_of"): _AND + " (the words asked for)",
    ("kazma-core/kazma_core/memory/event_text.py", "_denies_value"): _AND + " (the denials)",
    ("kazma-core/kazma_core/memory/event_text.py", "_and_then"): _AND + " (a value's own words, 'and' joining two)",
    ("kazma-core/kazma_core/memory/own_words.py", "_speaks_in_first_person"): _AND + " (the first-person words)",
    ("kazma-core/kazma_core/memory/own_words.py", "_ar_verb_forms"): _AND + " (a verb's forms)",
    ("kazma-core/kazma_core/memory/pasted_text.py", "_of_mine"): _AND + " (the words of 'I said')",
    ("kazma-core/kazma_core/memory/speakers.py", "refers_to_asker"): _AND + " (the words for the asker)",
    ("kazma-core/kazma_core/memory/speakers.py", "_forms"):
        "a question's word against the space's member names (a closed list): 'وعمر' names Omar",
    ("kazma-core/kazma_core/memory/held_facts.py", "_Said._before_a_name"):
        "a reply's word against the names and families it holds ('لنورة', 'للعازمي')",
    ("kazma-core/kazma_core/memory/pasted_text.py", "_my_person"): "against the closed list of the user's people",
    ("kazma-core/kazma_core/memory/pasted_text.py", "_asked_about"): "a name asked about ('لعمر'), against names",
    ("kazma-core/kazma_core/memory/pasted_text.py", "_arabic_stems"): "against the closed list of headings",
    ("kazma-core/kazma_core/memory/time_words.py", "_weekdays_said"): "against the weekday names",
    ("kazma-core/kazma_core/memory/event_text.py", "_forms"):
        "OPEN, not yet on the shared rule: an event value's words in a text (words_said; held facts), two "
        "letters left. Moving it changes fact matching and needs its own measurement on the fact sets -- "
        "reported to the main session as a follow-up (2026-12-02), not changed unmeasured",
}


def _alphabet(node: ast.AST) -> frozenset[str] | None:
    """The letters of a literal one-letter-prefix alphabet ("وف",
    ``frozenset("بل")``, ``("و", "ف")``), or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value.replace(" ", "")
        return frozenset(text) if text and set(text) <= PREFIX_LETTERS else None
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ("frozenset", "set", "tuple") and len(node.args) == 1):
        return _alphabet(node.args[0])
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and node.elts:
        if all(isinstance(e, ast.Constant) and isinstance(e.value, str) and len(e.value) == 1 for e in node.elts):
            letters = frozenset(e.value for e in node.elts)  # type: ignore[attr-defined]
            return letters if letters <= PREFIX_LETTERS else None
    return None


def _functions(tree: ast.Module):
    """Every function of *tree*, with its qualified name ("Class.method")."""
    stack: list[tuple[str, ast.AST]] = [("", tree)]
    while stack:
        where, node = stack.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{where}.{child.name}" if where else child.name
                if not isinstance(child, ast.ClassDef):
                    yield name, child
                stack.append((name, child))
            else:
                stack.append((where, child))


def strippers(source: str) -> set[str]:
    """The functions of *source* that check a word's letter against a prefix
    alphabet (a literal, or a module constant holding one) and slice that
    word after it (``word[1:]``, ``word[at:]``)."""
    tree = ast.parse(source)
    alphabets = {t.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
                 and _alphabet(node.value)
                 for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Name)}
    found = set()
    for name, function in _functions(tree):
        checked = {node.left.value.id for node in ast.walk(function)
                   if isinstance(node, ast.Compare) and isinstance(node.left, ast.Subscript)
                   and isinstance(node.left.value, ast.Name)
                   and any(isinstance(op, (ast.In, ast.NotIn))
                           and (_alphabet(right) or (isinstance(right, ast.Name) and right.id in alphabets))
                           for op, right in zip(node.ops, node.comparators, strict=True))}
        if any(isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in checked
               and isinstance(node.slice, ast.Slice) and node.slice.lower is not None and node.slice.upper is None
               for node in ast.walk(function)):
            found.add(name)
    return found


def _asks_the_rule(source: str, function: str) -> bool:
    tree = ast.parse(source)
    body = next(f for name, f in _functions(tree) if name == function)
    return any(isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "without_prefix"
               for n in ast.walk(body))


def test_every_reader_of_a_one_letter_prefix_asks_the_one_rule_or_is_declared():
    found: dict[tuple[str, str], None] = {}
    seen = 0
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith("kazma-core/kazma_core/"):
            continue
        source = path.read_text(encoding="utf-8")
        for function in strippers(source):
            seen += 1
            found[(rel, function)] = None
    assert seen >= 10, "the gate reads no reader of a prefix: is the source where it looks?"
    undeclared = sorted(set(found) - set(DECLARED))
    assert not undeclared, f"a one-letter prefix set aside on its own rule (ask query_terms.without_prefix): {undeclared}"
    assert not set(found) & SHARED, "a reader of the shared rule has a copy of its own again"
    stale = sorted(k for k in DECLARED if k not in found)
    assert not stale, f"declared, and no prefix set aside there any more: {stale}"


@pytest.mark.parametrize(("rel", "function"), sorted(SHARED))
def test_the_open_readers_ask_the_one_rule(rel, function):
    assert _asks_the_rule((ROOT / rel).read_text(encoding="utf-8"), function)


#: The two copies of 4f6886997, as they were.
OLD_COPIES = {
    "outside_source": '''
_SHORT_PREFIXES = frozenset("بل")
_LONG_PREFIXES = frozenset("وكف")


def _after_prefix(word):
    rest = word[1:]
    if word[:1] in _SHORT_PREFIXES and len(rest) >= 3:
        return rest
    if word[:1] in _LONG_PREFIXES and len(rest) >= 4:
        return rest
    return ""
''',
    "query_terms": '''
_ASKED_PREPOSITIONS = frozenset("ل")


def _asked_forms(question):
    out = {}
    for written in question.split():
        for term in content_terms(written):
            forms = set(without_my(written, term))
            if term[0] in _ASKED_PREPOSITIONS and len(term) >= 4 and content_terms(term[1:]):
                forms.update(without_my(written[1:], term[1:]))
            out[term] = forms
    return out
''',
}


@pytest.mark.parametrize("name", sorted(OLD_COPIES))
def test_negative_control_the_gate_sees_the_old_copies(name):
    assert strippers(OLD_COPIES[name]) == {"_after_prefix" if name == "outside_source" else "_asked_forms"}


@pytest.mark.parametrize("planted", [
    "def f(w):\n    return w[1:] if w[0] in 'وب' else w\n",
    "P = ('و', 'ف')\ndef f(w):\n    if w[:1] in P:\n        w = w[1:]\n    return w\n",
    "class C:\n    def m(self, word, at):\n        if word[at - 1] in frozenset('لب'):\n            return word[at:]\n",
])
def test_negative_control_the_gate_sees_a_planted_reader(planted):
    assert strippers(planted)


def test_a_reader_of_the_shared_rule_passes_the_gate():
    planted = ("from kazma_core.memory.query_terms import without_prefix\n_P = frozenset('بل')\n"
               "def f(word, names):\n    return without_prefix(word, _P, names)\n"
               "def g(word):\n    return word[1:] if word[0] == 'و' else word\n")
    assert not strippers(planted)
    assert _asks_the_rule(planted, "f")


def test_the_rule_leaves_four_letters_and_keeps_a_name():
    from kazma_core.memory.query_terms import PREFIX_LEAVES, without_prefix

    assert PREFIX_LEAVES == 4
    assert without_prefix("لمتحف", "ل") == "متحف"
    assert without_prefix("لطيف", "ل") == ""
    assert without_prefix("لطيفه", "ل") == "طيفه"
    assert without_prefix("لطيفه", "ل", {"لطيفه"}) == ""
    assert without_prefix("بالكويت", "بل") == "الكويت"
    assert without_prefix("بكره", "بل") == ""
    assert without_prefix("متحف", "ل") == ""
    assert without_prefix("", "ل") == ""
