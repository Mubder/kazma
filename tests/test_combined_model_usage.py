from __future__ import annotations

from kazma_core.llm_provider import LLMProvider
from kazma_core.token_usage import token_counts


def test_merge_usage():
    def attempt(cache):
        return {
            "prompt_tokens": 100,
            "completion_tokens": 10,
            "total_tokens": 110,
            "prompt_tokens_details": {"cached_tokens": cache},
        }

    usage = LLMProvider._merge_usage(attempt(60), attempt(40))
    assert token_counts(usage) == (200, 20, 100)
    left = {"cost": 0.25, "completion_tokens_details": {"reasoning_tokens": 3}}
    right = {"cost": 0.125, "completion_tokens_details": {"reasoning_tokens": 2, "other": 1}}
    assert LLMProvider._merge_usage(left, right) == {
        "cost": 0.375, "completion_tokens_details": {"reasoning_tokens": 5, "other": 1}
    }
    assert right["completion_tokens_details"]["reasoning_tokens"] == 2
