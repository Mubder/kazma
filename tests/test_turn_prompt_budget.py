"""A plain chat turn's fixed prompt stays under a budget.

The owner's live test of 2026-12-06: a plain Arabic reply with no tool cost
42,271 tokens, the fixed prompt about 40,000. ``scripts/turn_prompt_tokens.py``
drives one real turn through the real supervisor graph -- the base prompt
``agent_runner.compose_system_prompt`` builds from the shipped ``kazma.yaml``,
the built-in tool registry, every turn note -- to a recording model, and
measured 42,014 for a plain English turn (30,435 of it tool schemas). With
``agent.tool_offer`` the same turn was about 17,700 on a machine with a full
Agent Skills catalog (4,200 of it) and the whole product map (4,200).

2026-12-12: the product map is a short block plus a guide per tool family
(``product_knowledge.family_guide``), and the skill catalog comes with the
skills family, offered when a message names a skill or asks for one. A plain
turn is about 9,960 tokens here, in English and in Arabic, catalog or none.

The budgets are set from those measurements with room for growth; the gate
runs the same harness, in English and Arabic. The negative controls: offering
every tool again, the whole product map in the base prompt again, and the
catalog on every call again are each far over.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

#: The first call of a plain turn, every part but the memory block (another
#: lane's to trim; empty here). Measured 2026-12-11: 13,987 (English),
#: 13,974 (Arabic); 2026-12-12: 9,970 and 9,957; offering every tool, 35,457.
PLAIN_TURN_BUDGET = 11_500
#: The tool schemas alone. Measured: 6,109; 2026-12-12: 6,195 (the skill
#: tools left the core, the loader's family list grew); every tool, 31,029.
PLAIN_TOOLS_BUDGET = 7_000
#: The base prompt alone: the configured prompt, the product block, no skill
#: catalog. Measured 2026-12-12: 1,683; the whole product map, 5,285.
PLAIN_BASE_BUDGET = 2_500

#: Skills a person might have installed, for the catalog's tests.
_FAKE_SKILLS = [f"fake-skill-{i:02d}" for i in range(30)]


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

    monkeypatch.setattr(tool_offer, "offer_for_turn",
                        lambda defs, **kw: tool_offer.TurnOffer(list(defs), None))
    groups = _measure(monkeypatch, _script().STANDARD_TURNS["plain_ar"])
    assert groups["tool schemas"] > 3 * PLAIN_TOOLS_BUDGET, groups
    assert groups["fixed"] > 2.5 * PLAIN_TURN_BUDGET, groups


@pytest.mark.parametrize("lang", ["plain_en", "plain_ar"])
def test_a_plain_turns_base_prompt_stays_under_its_budget(monkeypatch, lang):
    groups = _measure(monkeypatch, _script().STANDARD_TURNS[lang])
    assert groups["base prompt"] <= PLAIN_BASE_BUDGET, groups


def test_control_the_whole_product_map_in_the_base_prompt_is_far_over(monkeypatch):
    """The base prompt as it was: every guide in the product block."""
    from kazma_core import product_knowledge

    whole = product_knowledge._all_product_knowledge()
    monkeypatch.setattr(product_knowledge, "build_product_knowledge", lambda: whole)
    tokens = _script()
    prompt = tokens.shipped_base_prompt()
    messages, tools = tokens.first_call(tokens.STANDARD_TURNS["plain_en"], patch=monkeypatch, system_prompt=prompt)
    groups = tokens.totals(tokens.breakdown(messages, tools))
    assert groups["base prompt"] > 2 * PLAIN_BASE_BUDGET, groups


def _with_skills(monkeypatch, tmp_path) -> str:
    """The shipped base prompt on an install with :data:`_FAKE_SKILLS`."""
    from kazma_core.agent_skills.catalog import catalog_names
    from kazma_core.agent_skills.discovery import user_skill_folders

    monkeypatch.setenv("KAZMA_SKILLS_HOME", str(tmp_path))
    folder = user_skill_folders()[0]
    for name in _FAKE_SKILLS:
        (folder / name).mkdir(parents=True)
        (folder / name / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: How to do the {name} kind of work well, step by step, "
            "with the checks a careful person would make first.\n---\n\nThe body.\n",
            encoding="utf-8")
    prompt = _script().shipped_base_prompt()
    assert set(_FAKE_SKILLS) <= set(catalog_names(prompt)), "the catalog is in the base prompt"
    return prompt


def _catalog_tokens(monkeypatch, prompt: str, question: str) -> int:
    tokens = _script()
    messages, tools = tokens.first_call(question, patch=monkeypatch, system_prompt=prompt)
    return tokens.breakdown(messages, tools).get("base: skills catalog", 0)


@pytest.mark.parametrize("lang", ["plain_en", "plain_ar"])
def test_a_plain_turn_carries_no_skill_catalog(monkeypatch, tmp_path, lang):
    prompt = _with_skills(monkeypatch, tmp_path)
    assert _catalog_tokens(monkeypatch, prompt, _script().STANDARD_TURNS[lang]) == 0


@pytest.mark.parametrize("question", [
    "Use the fake-skill-07 skill for this",
    "Follow fake skill 12 to tidy the notes",
    "Which skills do you have installed?",
    "شنو المهارات اللي عندك؟",
    "استخدم مهارة fake-skill-03 لهذا",
])
def test_a_turn_that_names_a_skill_carries_the_catalog(monkeypatch, tmp_path, question):
    prompt = _with_skills(monkeypatch, tmp_path)
    assert _catalog_tokens(monkeypatch, prompt, question) > 500


def test_control_the_catalog_on_every_call_is_over(monkeypatch, tmp_path):
    """The offer as it was: a skill tool on every call, so the catalog too."""
    from kazma_core.agent_skills import catalog

    prompt = _with_skills(monkeypatch, tmp_path)
    monkeypatch.setattr(catalog, "offers_skills", lambda definitions: True)
    assert _catalog_tokens(monkeypatch, prompt, _script().STANDARD_TURNS["plain_ar"]) > 500


def test_the_language_rule_is_in_the_composed_prompt_once():
    from kazma_core.agent_runner import KazmaAgent, compose_system_prompt

    shipped = _script().shipped_base_prompt()
    default = compose_system_prompt(KazmaAgent._default_system_prompt(None))
    for prompt in (shipped, default):
        assert prompt.count("CRITICAL LANGUAGE RULE:") == 1
        assert prompt.rstrip().splitlines()[-1].startswith("CRITICAL LANGUAGE RULE:"), "last"
