"""Gemini's thinking tokens are counted and billed as output.

Measured on Google Agent Platform's OpenAI-compatible endpoint (2026-12-02,
the recall fixes plan's G0): a thinking model's usage says
``completion_tokens`` 13, ``completion_tokens_details.reasoning_tokens`` 129
and ``total_tokens`` 173 for a prompt of 31: the thinking is beside the
completion, not in it, as DeepSeek, Qwen and OpenAI count it. Google bills
it as output ("text output, responses and reasoning"). ``token_counts``
read ``completion_tokens`` alone, so every Gemini call's cost, ledger row and
benchmark bill left the thinking out: gemini-3.8-flash thinks on every call.

The one reading (``token_usage.token_counts``) now adds the reasoning when
the total says it is beside the completion. Through the real code: the
ledger's row, ``cost_from_usage`` and the benchmark's spend. The controls:
DeepSeek's and OpenAI's shapes (reasoning inside the completion) are counted
as before, and the old reading undercounts Gemini's.
"""

from __future__ import annotations

import pytest

from kazma_core.llm_provider import cost_from_usage
from kazma_core.token_usage import token_counts

#: Agent Platform, gemini-3.8-flash, measured 2026-12-02.
GEMINI = {"prompt_tokens": 31, "completion_tokens": 13, "total_tokens": 173,
          "completion_tokens_details": {"reasoning_tokens": 129},
          "extra_properties": {"google": {"traffic_type": "ON_DEMAND"}}}
#: DeepSeek's and OpenAI's shapes: the reasoning is inside the completion.
INSIDE = {
    "deepseek": {"prompt_tokens": 31, "completion_tokens": 142, "total_tokens": 173,
                 "completion_tokens_details": {"reasoning_tokens": 129}, "prompt_cache_hit_tokens": 0},
    "openai": {"prompt_tokens": 31, "completion_tokens": 142, "total_tokens": 173,
               "completion_tokens_details": {"reasoning_tokens": 129},
               "prompt_tokens_details": {"cached_tokens": 0}},
}


def test_geminis_thinking_is_output() -> None:
    counts = token_counts(GEMINI)
    assert (counts.prompt, counts.completion) == (31, 142)


@pytest.mark.parametrize("shape", sorted(INSIDE))
def test_control_reasoning_inside_the_completion_is_counted_once(shape) -> None:
    assert token_counts(INSIDE[shape]).completion == 142


def test_geminis_call_costs_its_thinking() -> None:
    # gemini-3.8-flash's list price, $0.75 in and $3.75 out a million.
    cost = cost_from_usage(GEMINI, input_cost_per_1m=0.75, output_cost_per_1m=3.75)
    assert cost == pytest.approx((31 * 0.75 + 142 * 3.75) / 1e6)


def test_control_the_old_reading_left_the_thinking_out() -> None:
    old = GEMINI["completion_tokens"]
    assert old == 13 and token_counts(GEMINI).completion - old == 129


def test_a_total_that_says_nothing_more_changes_nothing() -> None:
    no_total = {k: v for k, v in GEMINI.items() if k != "total_tokens"}
    assert token_counts(no_total).completion == 13
    odd = {**GEMINI, "total_tokens": 100}  # a total that does not add up: not read
    assert token_counts(odd).completion == 13


# ── The sibling gate: one reading of a call's output tokens ────────────────

import ast  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
#: The one reading of a provider's usage.
_THE_READING = "kazma-core/kazma_core/token_usage.py"
#: Places that show the provider's own raw counts, said as such: (file, count).
_RAW_SHOWN = {
    # LLMResponse.output_detail: a truncation warning prints the provider's
    # completion and reasoning counts side by side, as the provider gave them.
    "kazma-core/kazma_core/llm_provider.py": 1,
}


def raw_output_reads(file: str, source: str) -> list[str]:
    """Each place *source* reads a usage's ``completion_tokens`` itself
    (``x.get("completion_tokens")``, ``x["completion_tokens"]``) instead of
    asking ``token_counts``, which counts Gemini's thinking with it."""
    found = []
    for node in ast.walk(ast.parse(source, filename=file)):
        key = None
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
                and node.args and isinstance(node.args[0], ast.Constant)):
            key = node.args[0].value
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and isinstance(node.slice, ast.Constant):
            key = node.slice.value
        if key == "completion_tokens":
            found.append(f"{file}:{node.lineno}")
    return found


def test_no_product_code_reads_completion_tokens_itself() -> None:
    files = subprocess.run(["git", "ls-files", "kazma-*/**/*.py"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    files = [f for f in files if "/tests/" not in f and f != _THE_READING]
    assert len(files) > 100
    found: dict[str, int] = {}
    for f in files:
        hits = raw_output_reads(f, (ROOT / f).read_text(encoding="utf-8"))
        if hits:
            found[f] = len(hits)
    assert found == _RAW_SHOWN


def test_control_a_planted_raw_read_is_found() -> None:
    planted = "def f(usage):\n    return usage.get('completion_tokens', 0) + usage['completion_tokens']\n"
    assert raw_output_reads("planted.py", planted) == ["planted.py:2", "planted.py:2"]
