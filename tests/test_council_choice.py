"""What the New council form offers, read from the real (test) registry: only
models of providers that have a key, the providers that have none named,
and an estimate whose arithmetic is the council's own. The model a
provider's location does not serve (``served`` False in the list every
picker reads) is marked, cannot be chosen and is never suggested; its seat
is refused (``tests/test_council_engine.py``).
"""

from __future__ import annotations

import re

import pytest
from kazma_core.council import choice, spend

from tests._council_page_js import needs_node, run_page


def test_with_no_key_nothing_is_offered_and_the_providers_are_named():
    offered = choice.options(None)
    assert offered["options"] == []
    assert offered["no_key"], "the seeded providers with no key are named"
    assert offered["suggested"] == []


def test_a_provider_with_a_key_offers_its_models_with_their_prices(monkeypatch):
    import kazma_core.models.options as options
    import kazma_core.council.choice as here

    monkeypatch.setattr(options, "model_options", lambda registry, details=True: {
        "default": "openai:gpt-5", "options": [
            {"ref": "openai:gpt-5", "provider": "openai", "provider_label": "OpenAI", "model": "gpt-5",
             "local": False, "failing": ""},
            {"ref": "anthropic:claude-sonnet-4-5", "provider": "anthropic", "provider_label": "Anthropic",
             "model": "claude-sonnet-4-5", "local": False, "failing": ""},
            {"ref": "deepseek:deepseek-chat", "provider": "deepseek", "provider_label": "DeepSeek",
             "model": "deepseek-chat", "local": False, "failing": "down"},
        ]})
    monkeypatch.setattr(here, "_price", lambda registry, p, m: spend.Price(1.25, 10.0) if p == "openai" else None)
    offered = choice.options(None)
    refs = [o["ref"] for o in offered["options"]]
    assert refs == ["openai:gpt-5", "anthropic:claude-sonnet-4-5"]  # a provider that is down is not offered
    assert offered["options"][0]["price"] == {"input": 1.25, "output": 10.0}
    assert offered["options"][1]["price"] is None
    assert offered["suggested"][0] == "openai:gpt-5"


def test_the_estimate_is_the_spend_modules_own(monkeypatch):
    import kazma_core.council.choice as here
    import kazma_core.council.engine as engine

    monkeypatch.setattr(engine, "split", lambda ref, names=None: tuple(str(ref).split(":", 1)))
    monkeypatch.setattr(here, "_price", lambda registry, p, m: None if m == "free" else spend.Price(2.0, 8.0))
    got = choice.estimate_choice(["p:a", "p:b"], ["p:a", "p:b", "p:c", "p:free"], subject="Should we?")
    three = spend.estimate([spend.Price(2.0, 8.0)] * 2, rounds=3, subject_chars=len("Should we?"))
    assert got["rounds"]["3"] == three
    assert got["adds"]["p:free"] is None and got["adds"]["p:c"] > 0
    assert got["close_reserve"]["usd"] > 0 and got["unpriced"] == []


def _listed(default_served: bool) -> dict:
    """An Agent Platform row in a region whose active model only ``global``
    serves (``served`` False, as ``model_options`` lists it), a model it
    serves, and another provider's."""
    return {"default": "vx:gemini-3.8-flash", "options": [
        {"ref": "vx:gemini-2.5-flash", "provider": "vx", "provider_label": "Agent Platform",
         "model": "gemini-2.5-flash", "local": False, "served": True, "failing": ""},
        {"ref": "vx:gemini-3.8-flash", "provider": "vx", "provider_label": "Agent Platform",
         "model": "gemini-3.8-flash", "local": False, "served": default_served, "failing": ""},
        {"ref": "openai:gpt-5", "provider": "openai", "provider_label": "OpenAI", "model": "gpt-5",
         "local": False, "failing": ""},
    ]}


def test_a_model_its_location_does_not_serve_is_marked_and_never_suggested(monkeypatch):
    """The page marks it and the seat check refuses it (``seat.check_seat``):
    the form never suggests it, though it is the default."""
    import kazma_core.council.choice as here
    import kazma_core.models.options as options

    monkeypatch.setattr(here, "_price", lambda registry, p, m: spend.Price(1.0, 2.0))
    monkeypatch.setattr(options, "model_options", lambda registry, details=True: _listed(False))
    offered = choice.options(None)
    served = {o["ref"]: o["served"] for o in offered["options"]}
    assert served == {"vx:gemini-2.5-flash": True, "vx:gemini-3.8-flash": False, "openai:gpt-5": True}
    assert "vx:gemini-3.8-flash" not in offered["suggested"] and len(offered["suggested"]) == 2
    # Control: served, the same default is the first suggested.
    monkeypatch.setattr(options, "model_options", lambda registry, details=True: _listed(True))
    assert choice.options(None)["suggested"][0] == "vx:gemini-3.8-flash"


def _form_options(listed: dict) -> list[dict]:
    return [dict(o, served=o.get("served") is not False, price={"input": 1.0, "output": 2.0})
            for o in listed["options"]]


def _new_form(options: list[dict], picks: list[str]) -> str:
    page_list = {"loaded": True, "failed": False, "councils": [], "options": options, "no_key": [],
                 "suggested": [], "limits": {}, "unavailable": False}
    form = {"subject": "", "picks": picks, "rounds": 0, "cap": 2, "seal": False, "view": "", "sealed": False,
            "limits": False, "error": "", "busy": False}
    return run_page({}, ("optionOf", "estUsd", "newView"), "newView()", list=page_list, form=form, est=None,
                    estFailed=False)


def _option_line(html: str, model: str) -> str:
    return next(line for line in re.findall(r'<label class="opt[^"]*">.*?</label>', html) if f">{model}<" in line)


@needs_node
@pytest.mark.parametrize("served", [False, True])
def test_the_form_marks_the_unserved_model_and_it_cannot_be_chosen(served):
    """As the chat's and the Swarm page's pickers mark it (``served``
    False): the line says "not served at this provider's location" and its
    box is off. Control: served, the same line is plain and choosable."""
    html = _new_form(_form_options(_listed(served)), [])
    kept, other = _option_line(html, "gemini-3.8-flash"), _option_line(html, "gemini-2.5-flash")
    assert ("common.ui.model_not_served_here" in kept) is not served, kept
    assert (" disabled" in kept) is not served, kept
    assert "common.ui.model_not_served_here" not in other and " disabled" not in other


def _listed_failing(failing: str) -> dict:
    """Two providers: one whose last check gave *failing* ("" when it
    passed), and one that passed."""
    return {"default": "openai:gpt-5", "options": [
        {"ref": "openai:gpt-5", "provider": "openai", "provider_label": "OpenAI", "model": "gpt-5",
         "local": False, "failing": ""},
        {"ref": "qwen:qwen-max", "provider": "qwen", "provider_label": "Qwen", "model": "qwen-max",
         "local": False, "failing": failing},
    ]}


@pytest.mark.parametrize("failing", ["chat_failing", ""])
def test_a_model_whose_provider_fails_to_chat_is_carried_and_never_suggested(monkeypatch, failing):
    """The list's ``failing`` reaches the page (the chat's picker marks it
    from the same list); such a model is never suggested. Control: its
    provider's check passed, so it is carried as "" and suggested."""
    import kazma_core.council.choice as here
    import kazma_core.models.options as options

    monkeypatch.setattr(here, "_price", lambda registry, p, m: spend.Price(1.0, 2.0))
    monkeypatch.setattr(options, "model_options", lambda registry, details=True: _listed_failing(failing))
    offered = choice.options(None)
    assert {o["ref"]: o["failing"] for o in offered["options"]} == {"openai:gpt-5": "", "qwen:qwen-max": failing}
    assert ("qwen:qwen-max" in offered["suggested"]) is not bool(failing), offered["suggested"]


@needs_node
@pytest.mark.parametrize("failing", ["chat_failing", "down", ""])
def test_the_form_marks_a_failing_model_unavailable_and_it_cannot_be_chosen(failing):
    """As the chat's picker marks it (``failing``): the line says why it is
    unavailable and its box is off, unless it already sits. Control: a
    provider whose check passed gives a plain, choosable line."""
    words = {"chat_failing": "common.ui.model_provider_chat_failing", "down": "common.ui.model_provider_down"}
    options = _form_options(_listed_failing(failing))
    line = _option_line(_new_form(options, []), "qwen-max")
    other = _option_line(_new_form(options, []), "gpt-5")
    if failing:
        assert words[failing] in line and " disabled" in line, line
    else:
        assert not any(w in line for w in words.values()) and " disabled" not in line, line
    assert not any(w in other for w in words.values()) and " disabled" not in other, other
    # Already sitting, it stays choosable (it can be taken off), still marked.
    sitting = _option_line(_new_form(options, ["qwen:qwen-max", "openai:gpt-5"]), "qwen-max")
    assert " disabled" not in sitting and (words.get(failing, "\0") in sitting) is bool(failing), sitting
