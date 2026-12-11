"""A recall rule is printed only when the part of the block it explains is
there (2026-12, step 1 of a model consult on how recall shows its memories).

The rules before the fence were about 170 tokens of every block, and two of
them explain parts most blocks do not have: the "not shown: memory_read(...)"
note of a cut line, and the id a conversation line ends with. A block with no
cut line paid 35 tokens for them, one of facts alone 77.

- the "not shown" rule only when a kept line ends with that note;
- the ids rule only when a conversation line is shown;
- the list rule stays as it was: reworded to name both tools and order
  neither, Kazma's own turn lost as many answers against the block as before
  (dev, 27 of 200, against 21 and 26 in two runs of the old rule);
- the lines are chosen against the rules at their largest, so a rule left out
  never makes room for one more line: no block grows.

The gate reads every conditional rule of ``recall._rules`` from its source
and asks each to be absent from a block without its part (negative control:
the rules as they were, printed always).
"""

from __future__ import annotations

import ast
import inspect
import textwrap

import pytest
from kazma_core.memory import recall as recall_mod
from kazma_core.memory.recall import RecallHit, RecallResult, _shown, format_recall_block

NOT_SHOWN_RULE = 'ends with "not shown: memory_read(...)"'
IDS_RULE = "A recalled conversation ends with its id"


def _episode(i: int, answer: str, question: str = "What did we plan for the garden?") -> RecallHit:
    meta = _shown(question, answer, "")
    return RecallHit(id=f"e_{i}", content=question, score=1.0, metadata=meta)


def _fact(i: int, text: str) -> RecallHit:
    return RecallHit(id=f"b_{i}", content=text, score=1.0, kind="belief",
                     metadata={"extraction_method": "user_stated"})


SHORT = {"en": "We planned tomatoes and basil by the fence.", "ar": "خططنا للطماطم والريحان عند السور."}
LONG = {"en": "We planned tomatoes and basil by the fence. " * 80, "ar": "خططنا للطماطم والريحان عند السور. " * 80}
FACT = {"en": "user grows tomatoes", "ar": "المستخدم يزرع الطماطم"}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_block_with_no_cut_line_has_no_not_shown_rule(lang):
    block = format_recall_block(RecallResult(beliefs=[], episodes=[_episode(0, SHORT[lang])], focus_terms=frozenset()))
    assert "not shown" not in block.split("<kazma:data")[0]
    assert IDS_RULE in block  # a conversation line is shown: its id is explained


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_cut_line_brings_its_rule(lang):
    """Control: a line cut short keeps the rule that says how to read it."""
    block = format_recall_block(RecallResult(beliefs=[], episodes=[_episode(0, LONG[lang])], focus_terms=frozenset()))
    assert "memory_read(\"e_0\")" in block
    assert NOT_SHOWN_RULE in block


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_facts_alone_have_neither_rule(lang):
    block = format_recall_block(RecallResult(beliefs=[_fact(0, FACT[lang])], episodes=[], focus_terms=frozenset()))
    rules = block.split("<kazma:data")[0]
    assert block and IDS_RULE not in rules and "not shown" not in rules


def test_no_block_grows_for_a_rule_left_out(monkeypatch):
    """The lines are chosen against the rules at their largest: a tight
    budget keeps the same lines with or without the rules it leaves out."""
    episodes = [_episode(i, SHORT["en"] + f" {i}" * 30) for i in range(12)]
    result = RecallResult(beliefs=[], episodes=episodes, focus_terms=frozenset())
    for budget in (500, 650, 800, 1000):
        block = format_recall_block(result, max_tokens=budget)
        kept = block.count("(memory e_")
        with_rules = format_recall_block(result, max_tokens=budget + 200)
        assert kept <= with_rules.count("(memory e_")
        # The same lines as a block that printed every rule.
        full = _block_with_every_rule(result, budget, monkeypatch)
        assert block.split("<kazma:data")[1] == full.split("<kazma:data")[1]


def _block_with_every_rule(result: RecallResult, budget: int, monkeypatch) -> str:
    original = recall_mod._rules
    with monkeypatch.context() as patched:
        patched.setattr(recall_mod, "_rules", lambda r, c, *, cut=True, ids=True: original(r, c))
        return format_recall_block(result, max_tokens=budget)


# ── The gate: every conditional rule, read from the source ───────────────


def _conditional_rules() -> list[str]:
    """The first words of every rule ``_rules`` adds under an ``if``."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(recall_mod._rules)))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            for sub in ast.walk(node):
                if isinstance(sub, ast.AugAssign) and isinstance(sub.target, ast.Name) and sub.target.id == "rules":
                    pieces = [part.value for part in ast.walk(sub.value)
                              if isinstance(part, ast.Constant) and isinstance(part.value, str)]
                    # The rule as the block prints it: an f-string by its
                    # longest literal piece (its values aside).
                    formatted = any(isinstance(p, ast.JoinedStr) for p in ast.walk(sub.value))
                    found.append((max(pieces, key=len) if formatted else "".join(pieces))[:40])
    return found


def _bare_block() -> str:
    """A block with none of the parts a conditional rule explains: one short
    fact, no cut, no conversation, no list, no waiting change."""
    return format_recall_block(RecallResult(beliefs=[_fact(0, FACT["en"])], episodes=[], focus_terms=frozenset()))


def _unprinted(rules_fn, monkeypatch) -> list[str]:
    with monkeypatch.context() as patched:
        patched.setattr(recall_mod, "_rules", rules_fn)
        head = _bare_block().split("<kazma:data")[0]
    return [rule for rule in _conditional_rules() if rule.strip() and rule in head]


def test_every_conditional_rule_is_left_out_without_its_part(monkeypatch):
    rules = _conditional_rules()
    assert len(rules) >= 4, rules  # not shown, ids, waiting, list
    assert _unprinted(recall_mod._rules, monkeypatch) == []


def test_negative_control_rules_printed_always_are_caught(monkeypatch):
    original = recall_mod._rules
    assert _unprinted(lambda r, c, *, cut=True, ids=True: original(r, c), monkeypatch) != []
