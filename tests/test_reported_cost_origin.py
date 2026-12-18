from __future__ import annotations

from kazma_core.model_prices import reported_cost


def test_cost_source():
    usage = {"cost": 0.5}
    assert reported_cost(usage, "https://openrouter.ai/api/v1") == 0.5
    assert reported_cost(usage, "https://api.openrouter.ai/v1") == 0.5
    for url in ("https://example.invalid/models/openrouter.ai/v1", "https://notopenrouter.ai",
                "https://openrouter.ai.example.invalid", "https://["):
        assert reported_cost(usage, url) is None
