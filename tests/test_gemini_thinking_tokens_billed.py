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
    instead of asking ``token_counts``, which counts Gemini's thinking with
    it: ``x.get("completion_tokens")``, ``x["completion_tokens"]``, or the
    name in a list of keys read one by one (``for k in (..., "completion_tokens"):
    x.get(k)``, the review of the fix). A membership test or a dict key that
    writes the name is no read."""
    found = []
    for node in ast.walk(ast.parse(source, filename=file)):
        hit = False
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
                and node.args and isinstance(node.args[0], ast.Constant)):
            hit = node.args[0].value == "completion_tokens"
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and isinstance(node.slice, ast.Constant):
            hit = node.slice.value == "completion_tokens"
        elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            hit = any(isinstance(e, ast.Constant) and e.value == "completion_tokens" for e in node.elts)
        if hit:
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
    by_name = "KEYS = ('prompt_tokens', 'completion_tokens')\ndef f(u):\n    return sum(u.get(k) for k in KEYS)\n"
    assert raw_output_reads("planted.py", by_name) == ["planted.py:1"]
    written = "def f(u):\n    return 'completion_tokens' in u and {'completion_tokens': 1}\n"
    assert raw_output_reads("planted.py", written) == []


def test_a_recording_counts_geminis_thinking_as_its_output() -> None:
    """The extraction recorder's usage (``memory/benchmark._CapturingClient``)
    sums the output as billed. Control: the raw completion alone."""
    import asyncio

    from kazma_core.llm_provider import LLMResponse
    from kazma_core.memory import benchmark

    class _Gemini:
        async def chat(self, messages, **_kw):
            return LLMResponse(content="{}", model="m", usage=dict(GEMINI))

    usage = benchmark._empty_usage()
    capture = benchmark._CapturingClient(_Gemini(), usage)
    asyncio.run(capture.chat([{"role": "user", "content": "x"}]))
    assert (usage["completion_tokens"], usage["reasoning_tokens"]) == (142, 129)
    assert GEMINI["completion_tokens"] == 13  # what the old sum kept


@pytest.mark.parametrize("bad", [None, "40", -5, True])
def test_an_unreadable_output_count_is_missing_not_zero(bad, monkeypatch) -> None:
    """X's model selection counts what it cannot read as a usage missing
    (``missing_usage``), never as no output: ``usage_complete`` would say
    true. Gemini's valid count is read with its thinking. Control: the
    fix's first form counted these as 0."""
    import asyncio
    from types import SimpleNamespace

    from kazma_core.token_usage import output_tokens
    from kazma_core.x_api.model_selection import current_x_usage, x_chat, x_model_scope

    assert output_tokens({"completion_tokens": bad, "prompt_tokens": 1}) is None
    assert output_tokens(GEMINI) == 142 and output_tokens({}) is None

    def registry(usage):
        class Client:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content="draft", usage=usage)

        return type("Registry", (), {"get_client": lambda self: Client()})()

    async def run(usage):
        monkeypatch.setattr("kazma_core.model_registry.get_model_registry", lambda: registry(usage))
        async with x_model_scope():
            await x_chat("drafting", [{"role": "user", "content": "brief"}], max_tokens=100)
            return current_x_usage()

    held = asyncio.run(run({"prompt_tokens": 1, "completion_tokens": bad}))
    assert (held["missing_usage"], held["output_tokens"]) == (1, 0)
    held = asyncio.run(run(dict(GEMINI)))
    assert (held["missing_usage"], held["output_tokens"]) == (0, 142)
