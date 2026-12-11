"""A plain chat turn's fixed prompt stays under a budget.

The owner's live test of 2026-12-06: a plain Arabic reply with no tool cost
42,271 tokens, the fixed prompt about 40,000. ``scripts/turn_prompt_tokens.py``
drives one real turn through the real supervisor graph -- the base prompt
``agent_runner.compose_system_prompt`` builds from the shipped ``kazma.yaml``,
the built-in tool registry, every turn note -- to a recording model, and
measured 42,014 for a plain English turn (30,435 of it tool schemas). With
``agent.tool_offer`` the same turn is about 17,700 on a machine with a full
Agent Skills catalog (4,200 of it), about 13,500 here (no skills installed).

The budget is set from that measurement with room for growth; the gate runs
the same harness, in English and Arabic. Offering every tool again (the old
offer) is the negative control: it is far over.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

#: The first call of a plain turn, every part but the memory block (another
#: lane's to trim; empty here), in this test's install (no Agent Skills).
#: Measured 2026-12-11: 13,987 (English), 13,974 (Arabic); offering every
#: tool, 38,826.
PLAIN_TURN_BUDGET = 16_000
#: The tool schemas alone. Measured: 6,109; every tool, 30,961.
PLAIN_TOOLS_BUDGET = 7_500


def _script():
    spec = importlib.util.spec_from_file_location("turn_prompt_tokens", REPO / "scripts" / "turn_prompt_tokens.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _measure(monkeypatch, question: str) -> dict[str, int]:
    tokens = _script()
    messages, tools = tokens.first_call(question, patch=monkeypatch)
    groups = tokens.totals(tokens.breakdown(messages, tools))
    groups["fixed"] = groups["total"] - groups["memory block"]
    return groups


@pytest.fixture(autouse=True)
def _no_models(monkeypatch):
    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")


@pytest.mark.parametrize("lang", ["plain_en", "plain_ar"])
def test_a_plain_turn_stays_under_its_budget(monkeypatch, lang):
    question = _script().STANDARD_TURNS[lang]
    groups = _measure(monkeypatch, question)
    assert groups["tool schemas"] <= PLAIN_TOOLS_BUDGET, groups
    assert groups["fixed"] <= PLAIN_TURN_BUDGET, groups
    assert groups["base prompt"] > 1_000, "the base prompt reached the call"


def test_control_offering_every_tool_is_far_over(monkeypatch):
    from kazma_core.agent import tool_offer

    monkeypatch.setattr(tool_offer, "narrow_for_turn", lambda defs, **kw: list(defs))
    groups = _measure(monkeypatch, _script().STANDARD_TURNS["plain_ar"])
    assert groups["tool schemas"] > 3 * PLAIN_TOOLS_BUDGET, groups
    assert groups["fixed"] > 2 * PLAIN_TURN_BUDGET, groups


def test_the_language_rule_is_in_the_composed_prompt_once():
    from kazma_core.agent_runner import KazmaAgent, compose_system_prompt

    shipped = _script().shipped_base_prompt()
    default = compose_system_prompt(KazmaAgent._default_system_prompt(None))
    for prompt in (shipped, default):
        assert prompt.count("CRITICAL LANGUAGE RULE:") == 1
        assert prompt.rstrip().splitlines()[-1].startswith("CRITICAL LANGUAGE RULE:"), "last"
