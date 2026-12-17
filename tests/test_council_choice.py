"""What the New council form offers, read from the real (test) registry: only
models of providers that have a key, the providers that have none named,
and an estimate whose arithmetic is the council's own.
"""

from __future__ import annotations

from kazma_core.council import choice, spend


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
