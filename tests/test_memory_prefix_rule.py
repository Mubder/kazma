"""One rule for a one-letter Arabic prefix (the stage 2 third and fourth
reviews of the recall fixes, 2026-12-02; §35: one copy of a decision).

A reader that sets a one-letter prefix aside (و ب ل ك ف) and compares what is
left with another word turns words into other words when too little is left:
"لطيف" (kind) read as "طيف" (a spectre) on the question's side
(``query_terms._asked_forms``), "بكرة" (tomorrow) as "كرة" and "بسام" as "سام"
on the user's side beside outside text (``outside_source._word_forms``),
where a planted value was then filed as the user's own, and a memory's
"بكرة" as the question's "كرة" (``query_terms.proclitic``: "forget كرة"
forgot the turns that said tomorrow). All three ask
``query_terms.without_prefix``: four letters or more left, or a place of
``SHORT_PLACES`` ("بدبي" holds "دبي"), and never off a known name.

The gate reads every git-listed module of every package for
* a function that checks a word's first letter against a prefix alphabet
  (``in``, ``==``, ``startswith``; a literal or a module constant) and
  slices that word after it, or strips the prefix (``removeprefix``,
  ``lstrip``) -- each asks the one rule or is declared below with the closed
  list it compares against, or, for the one open reader left on its own
  rule, why it is not on the shared rule yet;
* a regular expression's character class of prefix letters (``[وف]``,
  ``[بكل]``) or alternation of them (``(?:و|ب)``), escaped letters read as
  letters -- counted per file, each file declared with what follows it;
* a second list of the short places (two of them in one string).
The copies of 4f6886997 and 9de11cfdd are its negative control.
"""

from __future__ import annotations

import ast
import functools
import re

import pytest

from tests._keyword_gate import ROOT, product_sources

PREFIX_LETTERS = frozenset("وبلكف")
PACKAGES = ("kazma-core/", "kazma-gateway/", "kazma-ui/", "kazma-tui/", "kazma-cli/", "kazma-skills/")
_M = "kazma-core/kazma_core/memory/"

#: The readers that compare what is left with any word, and ask the one rule.
SHARED = {
    (_M + "query_terms.py", "_asked_forms"),
    (_M + "query_terms.py", "proclitic"),
    # The closed lists' reader (time, count, follow-up, small-talk words,
    # 2026-12): a bare preposition by the one rule.
    (_M + "query_terms.py", "closed_word"),
    (_M + "outside_source.py", "_word_forms"),
}

_AND = "'and'/'so' before a word of a closed list"
#: (file, function) that set a prefix aside on their own, and why.
DECLARED: dict[tuple[str, str], str] = {
    (_M + "arabic_facts.py", "_Word.__init__"): _AND + " (the fact tables' words)",
    (_M + "arabic_facts.py", "extract_arabic_facts"): "the article 'لل' read as 'ال' ('للفول' is 'الفول')",
    (_M + "arabic_facts.py", "_first_person"): _AND + " (the hamza verbs, 'أ' read as 'I')",
    (_M + "clause_subject.py", "_arabic_verb_person"): _AND + " (a verb's person forms)",
    (_M + "clause_subject.py", "_classify"): _AND + " (the clause tables' words)",
    (_M + "clause_subject.py", "_third_person_pronoun"): _AND + " (the pronouns)",
    (_M + "clause_subject.py", "_negates"): _AND + " (the negations)",
    (_M + "clause_subject.py", "_plain_word"): _AND + " (the tense words, the words of the present again)",
    (_M + "event_text.py", "_says_one_of"): _AND + " (the words asked for)",
    (_M + "event_text.py", "_denies_value"): _AND + " (the denials)",
    (_M + "event_text.py", "_and_then"): _AND + " (a value's own words, 'and' joining two)",
    (_M + "own_words.py", "_speaks_in_first_person"): _AND + " (the first-person words)",
    (_M + "forget_request.py", "_without_and"):
        _AND + " (the word classes of a forget request: the imperative, a request, 'stop', 'not'); "
        "an erasing imperative's shape needs a memory word in the same sentence",
    (_M + "own_words.py", "_ar_verb_forms"): _AND + " (a verb's forms)",
    (_M + "pasted_text.py", "_of_mine"): _AND + " (the words of 'I said')",
    (_M + "speakers.py", "refers_to_asker"): _AND + " (the words for the asker)",
    (_M + "speakers.py", "_forms"):
        "a question's word against the space's member names (a closed list): 'وعمر' names Omar",
    (_M + "held_facts.py", "_Said._before_a_name"):
        "a reply's word against the names and families it holds ('لنورة', 'للعازمي')",
    (_M + "held_facts.py", "_whole_names"): "the kunya 'بو' read as 'ابو' ('بوفهد' is 'ابوفهد'), a name's own form",
    (_M + "pasted_text.py", "_my_person"): "against the closed list of the user's people",
    (_M + "pasted_text.py", "_asked_about"): "a name asked about ('لعمر'), against names",
    (_M + "pasted_text.py", "_arabic_stems"): "against the closed list of headings",
    (_M + "time_words.py", "_weekdays_said"): "against the weekday names",
    ("kazma-core/kazma_core/council/prompts.py", "_attach"):
        "puts the proclitics a hidden name carried (the pattern's own closed set) back before the words that "
        "replace it; compares nothing with a word",
    (_M + "event_text.py", "_forms"):
        "OPEN, not yet on the shared rule: an event value's words in a text (words_said; held facts), two "
        "letters left. Moving it changes fact matching and needs its own measurement on the fact sets -- "
        "reported to the main session as a follow-up (2026-12-02), not changed unmeasured",
}

_PHRASES = "'and'/'so' (or a preposition) before a closed alternation of fixed words, never an open word"
#: file -> (its character classes of prefix letters, what follows each).
REGEX_DECLARED: dict[str, tuple[int, str]] = {
    "kazma-core/kazma_core/agent/answer_receipts.py": (2, _PHRASES + " (a receipt's verbs)"),
    _M + "event_text.py": (4, _PHRASES + " (the user's event words, '(?:ل|ب)?' before 'this')"),
    _M + "pasted_text.py": (1, _PHRASES),
    _M + "question_shape.py": (1, _PHRASES + " ('[وف]?' before 'كم مرة': 'وكم مرة'; the C5 review)"),
    _M + "remember_request.py": (1, _PHRASES + " (the phrases of 'remember')"),
    _M + "time_words.py": (8, _PHRASES + " (time words; '[بفو]?شهر' before the word month, '(?:و|ف)?' before 'ago')"),
    _M + "query_terms.py": (6, "the one rule's own: the article and the one-letter prefix of proclitic() "
                               "('and'/'so' alone too, the fifth review)"),
    "kazma-core/kazma_core/council/prompts.py": (3, "'and'/'so', a preposition and the article before a "
                                                   "seat's own name or its family's (a closed list of names to "
                                                   "hide, council.prompts.FAMILIES)"),
    _M + "mention_match.py": (3, "a forget by text's forms: each prefixed form ('وعمر', 'العمر', 'للعنود') is a "
                                 "form of its own, shown on the approval card and kept unless the person chooses "
                                 "it (the recall fixes' xhigh review: only the exact form by default)"),
}


def _alphabet(node: ast.AST) -> frozenset[str] | None:
    """The letters of a literal prefix alphabet ("وف", ``frozenset("بل")``,
    ``("و", "ف")``, "لل"), or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value.replace(" ", "")
        return frozenset(text) if text and set(text) <= PREFIX_LETTERS else None
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "chr" and node.args
            and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, int)):
        letter = chr(node.args[0].value)  # chr(0x648) is "و"
        return frozenset(letter) if letter in PREFIX_LETTERS else None
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ("frozenset", "set", "tuple") and len(node.args) == 1):
        return _alphabet(node.args[0])
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and node.elts:
        if all(isinstance(e, ast.Constant) and isinstance(e.value, str) and len(e.value) <= 2 for e in node.elts):
            letters = frozenset("".join(e.value for e in node.elts))  # type: ignore[attr-defined]
            return letters if letters and letters <= PREFIX_LETTERS else None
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


def strippers(source: str | ast.Module) -> set[str]:
    """The functions of *source* that check a word's letters against a
    prefix alphabet (a literal, or a module constant holding one; ``in``,
    ``==``, ``startswith``) and slice that word after them (``word[1:]``,
    ``word[at:]``)."""
    tree = ast.parse(source) if isinstance(source, str) else source
    alphabets = {t.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None
                 and _alphabet(node.value)
                 for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Name)}

    def is_alphabet(node: ast.AST) -> bool:
        return bool(_alphabet(node)) or (isinstance(node, ast.Name) and node.id in alphabets)

    found = set()
    for name, function in _functions(tree):
        checked: set[str] = set()
        for node in ast.walk(function):
            if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Subscript)
                    and isinstance(node.left.value, ast.Name)
                    and any(isinstance(op, (ast.In, ast.NotIn, ast.Eq, ast.NotEq)) and is_alphabet(right)
                            for op, right in zip(node.ops, node.comparators, strict=True))):
                checked.add(node.left.value.id)
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "startswith"
                    and isinstance(node.func.value, ast.Name) and node.args and is_alphabet(node.args[0])):
                checked.add(node.func.value.id)
            # A strip that takes the prefix off itself, no slice needed.
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ("removeprefix", "lstrip") and node.args
                    and (is_alphabet(node.args[0]) or (
                        isinstance(node.func.value, ast.Name) and node.func.value.id == "str"
                        and len(node.args) > 1 and is_alphabet(node.args[1])))):
                found.add(name)
        if any(isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in checked
               and isinstance(node.slice, ast.Slice) and node.slice.lower is not None and node.slice.upper is None
               for node in ast.walk(function)):
            found.add(name)
    return found


_CLASS = re.compile(r"\[([^\]\\^]+)\]")
_ALTERNATION = re.compile(r"\((?:\?:)?([^()]+)\)")
_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def regex_prefix_classes(source: str | ast.Module) -> list[str]:
    """Every character class of prefix letters in *source*'s strings
    (``[وف]``, ``[بكل]``) and every alternation of single prefix letters
    (``(?:و|ب)``), a letter written as an escape (``\\u0648``) read as the
    letter: what a regular expression sets before a word."""
    tree = ast.parse(source) if isinstance(source, str) else source
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        text = _ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), node.value)
        out += [m.group(0) for m in _CLASS.finditer(text) if set(m.group(1)) <= PREFIX_LETTERS]
        out += [m.group(0) for m in _ALTERNATION.finditer(text)
                if len(alts := m.group(1).split("|")) > 1 and all(len(a) == 1 and a in PREFIX_LETTERS for a in alts)]
    return out


@functools.cache
def _sources() -> tuple[tuple[str, ast.Module], ...]:
    """Every git-listed module of every package, parsed once for the gates."""
    out = []
    for path in product_sources():
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith(PACKAGES):
            out.append((rel, ast.parse(path.read_text(encoding="utf-8"))))
    return tuple(out)


def test_every_reader_of_a_one_letter_prefix_asks_the_one_rule_or_is_declared():
    found: set[tuple[str, str]] = set()
    packages = set()
    for rel, tree in _sources():
        packages.add(rel.split("/", 1)[0])
        found |= {(rel, function) for function in strippers(tree)}
    assert len(packages) == len(PACKAGES), f"the gate reads {sorted(packages)}: is the source where it looks?"
    assert len(found) >= 10, "the gate reads no reader of a prefix: is the source where it looks?"
    undeclared = sorted(found - set(DECLARED))
    assert not undeclared, f"a one-letter prefix set aside on its own rule (ask query_terms.without_prefix): {undeclared}"
    assert not found & SHARED, "a reader of the shared rule has a copy of its own again"
    stale = sorted(k for k in DECLARED if k not in found)
    assert not stale, f"declared, and no prefix set aside there any more: {stale}"


def test_every_regex_prefix_is_declared():
    """A pattern's ``[بكل]`` before an open word is the rule's copy: only
    ``query_terms.proclitic`` writes one (its count is declared); every other
    class of prefix letters stands before a closed list of fixed words."""
    found = {rel: len(classes) for rel, tree in _sources() if (classes := regex_prefix_classes(tree))}
    assert found == {rel: count for rel, (count, _why) in REGEX_DECLARED.items()}, (
        "a regular expression sets a prefix before a word: declare it with what follows it, or ask "
        f"query_terms.proclitic -- found {found}")


@pytest.mark.parametrize(("rel", "function"), sorted(SHARED))
def test_the_open_readers_ask_the_one_rule(rel, function):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    body = next((f for name, f in _functions(tree) if name == function), None)
    assert body is not None, f"{rel} has no {function}: the open reader of the rule is gone"
    assert any(isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", "")) == "without_prefix"
               for n in ast.walk(body))


def test_the_short_places_are_one_list_of_three_letter_places():
    """The places a prefix still comes off before three letters: one list
    (``query_terms.SHORT_PLACES``), each three letters, folded, and named in
    no other module's strings."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.query_terms import SHORT_PLACES, without_prefix

    assert SHORT_PLACES and all(len(p) == 3 and fold_for_search(p) == p for p in SHORT_PLACES)
    assert all(without_prefix("ب" + p, "ب") == p for p in SHORT_PLACES)
    elsewhere = sorted(rel for rel, tree in _sources() if not rel.endswith("memory/query_terms.py")
                       if second_place_lists(tree))
    assert not elsewhere, f"a second list of the short places: {elsewhere}"


def second_place_lists(tree: ast.Module) -> list[str]:
    """The strings of *tree* that name two or more of the short places: a
    second copy of ``query_terms.SHORT_PLACES``."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.query_terms import SHORT_PLACES

    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and len({fold_for_search(w) for w in node.value.split()} & SHORT_PLACES) >= 2]


def test_negative_control_the_gate_sees_a_second_list_of_two_places():
    assert second_place_lists(ast.parse('PLACES = frozenset("دبي مكة".split())\n'))
    assert not second_place_lists(ast.parse('PLACE = "دبي"\n'))


#: The copies of 4f6886997 and 9de11cfdd, as they were.
OLD_COPIES = {
    "_after_prefix": '''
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
    "_asked_forms": '''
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
#: 9de11cfdd's memory-side proclitic: a bare prefix before any word of three.
OLD_PROCLITIC = '_AR_PROCLITIC = "(?:[وف]?[بك]?ال|[وف]?لل|[وف]?[بكل])?"\n'


@pytest.mark.parametrize("name", sorted(OLD_COPIES))
def test_negative_control_the_gate_sees_the_old_copies(name):
    assert strippers(OLD_COPIES[name]) == {name}


def test_negative_control_the_gate_sees_the_old_proclitic():
    assert regex_prefix_classes(OLD_PROCLITIC) == ["[وف]", "[بك]", "[وف]", "[وف]", "[بكل]"]


@pytest.mark.parametrize("planted", [
    "def f(w):\n    return w[1:] if w[0] in 'وب' else w\n",
    "P = ('و', 'ف')\ndef f(w):\n    if w[:1] in P:\n        w = w[1:]\n    return w\n",
    "class C:\n    def m(self, word, at):\n        if word[at - 1] in frozenset('لب'):\n            return word[at:]\n",
    "def f(word):\n    return word[1:] if word[0] == 'و' else word\n",
    "def f(word):\n    return word[1:] if word.startswith('ب') else word\n",
    "def f(word):\n    if word[:1] != 'ل':\n        return word\n    return word[1:]\n",
    "def f(word):\n    return word.removeprefix('ب')\n",
    "def f(word):\n    return word.lstrip('وف')\n",
    "def f(word):\n    return str.removeprefix(word, 'و')\n",
    "def f(word):\n    return word.removeprefix(chr(0x648))\n",
])
def test_negative_control_the_gate_sees_a_planted_reader(planted):
    assert strippers(planted)


@pytest.mark.parametrize(("planted", "found"), [
    ("import re\nP = re.compile('(?<!\\\\w)[بل]?' + word)\n", ["[بل]"]),
    ("import re\nP = re.compile('(?:و|ب)?' + word)\n", ["(?:و|ب)"]),
    ("import re\nP = re.compile('(ل|ك)' + word)\n", ["(ل|ك)"]),
    ("import re\nP = re.compile(r'[\\u0648\\u0628]?' + word)\n", ["[وب]"]),
])
def test_negative_control_the_gate_sees_a_planted_pattern(planted, found):
    assert regex_prefix_classes(planted) == found


def test_a_reader_of_the_shared_rule_passes_the_gate():
    planted = ("from kazma_core.memory.query_terms import without_prefix\n_P = frozenset('بل')\n"
               "def f(word, names):\n    return without_prefix(word, _P, names)\n")
    assert not strippers(planted)
    assert not regex_prefix_classes(planted)


@pytest.mark.parametrize(("text", "word", "held"), [
    ("أبي أسافر بكرة", "كره", False),  # tomorrow holds no ball
    ("لحيته طويلة", "حيه", False),
    ("عندي كرة قدم", "كره", True),
    ("لعبنا بالكرة", "كره", True),  # the article makes a noun of it
    ("رحت لمتحف الفن", "متحف", True),
    ("وبالقهوة", "قهوه", True),
    ("ساكن بدبي", "دبي", True),  # a place of the short list
    ("ساكن بين الكويت ودبي", "دبي", True),  # "and" alone, as "and Dubai" (the fifth review)
    ("زرت المتحف ومتحف الفن", "متحف", True),
    ("وكرة القدم", "كره", False),  # "and" before three letters off the list
    ("I lived between Kuwait and Dubai", "dubai", True),
    ("See you tomorrow", "morrow", False),
    ("I live in Dubai", "dubai", True),
])
def test_a_memorys_word_holds_a_question_word_by_the_one_rule(text, word, held):
    """The memory's side of the rule (the stage 2 fourth review's Low):
    ``mentions``, ``word_term`` and ``word_search`` set a bare prefix before
    a word only where ``without_prefix`` would set it aside."""
    from kazma_core.documents.arabic import fold_for_search
    from kazma_core.memory.query_terms import mentions, word_term
    from kazma_core.memory.word_search import _word_pattern

    assert mentions(text, [word]) is held
    folded = fold_for_search(text).lower()
    assert any(word_term(w, frozenset({word})) == word for w in folded.split()) is held
    assert bool(_word_pattern(word, [word], whole=False).search(folded)) is held


def test_the_rule_leaves_four_letters_keeps_a_name_and_knows_the_short_places():
    from kazma_core.memory.query_terms import PREFIX_LEAVES, proclitic, without_prefix

    assert PREFIX_LEAVES == 4
    assert without_prefix("لمتحف", "ل") == "متحف"
    assert without_prefix("لطيف", "ل") == ""
    assert without_prefix("لطيفه", "ل") == "طيفه"
    assert without_prefix("لطيفه", "ل", {"لطيفه"}) == ""
    assert without_prefix("بالكويت", "بل") == "الكويت"
    assert without_prefix("بكره", "بل") == ""
    assert without_prefix("بدبي", "بل") == "دبي"
    assert without_prefix("متحف", "ل") == ""
    assert without_prefix("", "ل") == ""
    assert "[بكل]" in proclitic("متحف") and "[بكل]" in proclitic("دبي")
    assert "[بكل]" not in proclitic("كره") and "ال" in proclitic("كره")
    assert proclitic("في") == ""
