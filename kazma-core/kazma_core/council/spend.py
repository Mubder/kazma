"""What a council may spend: the estimate before it starts, the worst case
each call reserves, and what a call cost. Pure arithmetic.

* The estimate follows the plan's assumptions (COUNCIL_PLAN.md 2.6): about
  550 tokens of answer, 250 of positions and 1,200 of hidden thinking per
  full turn; older rounds summarised; Arabic about a third more tokens.
  The real cost can be half of it or double.
* A reservation is the worst case of one call: its prompt counted at two
  characters a token and the most it may write. It is taken before the
  call is sent and released when the call is settled
  (``council.store.begin_turn``). What it assumes, and what happens where
  an assumption fails:

  - two characters a token. Current tokenizers need fewer tokens than that
    for English and Arabic alike; one that falls back to bytes for Arabic
    letters (two bytes each) can bill up to four times the prompt's share;
  - thinking inside the output limit (``max_tokens``), as most providers
    count it. A model known to bill its thinking outside the limit is held
    for that too (:data:`THINKING_OUTSIDE`).

  Where a provider still bills more than the reservation, the store counts
  what it reports, and when that eats the closing's share the council
  pauses and says so (``overrun``).
* The closing's share is held back from the start: every seat's final view,
  its prompt bounded by ``council.prompts`` (:func:`close_reserve`).
* A model with no known price is held by tokens only; any total that
  includes one reads "at least".
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = ["CLOSE_MAX_TOKENS", "DEFAULT_CAP_TOKENS", "DEFAULT_CAP_USD", "DIRECT_MAX_TOKENS",
           "FULL_MAX_TOKENS", "MAX_CAP_TOKENS", "MAX_CAP_USD", "THINKING_OUTSIDE", "Price", "close_reserve",
           "cost_of", "estimate", "reservation", "thinking_outside"]

logger = logging.getLogger(__name__)

#: The cap a council gets unless the person sets another, and the most it
#: may be raised to.
DEFAULT_CAP_USD = 2.0
DEFAULT_CAP_TOKENS = 1_000_000
MAX_CAP_USD = 20.0
MAX_CAP_TOKENS = 5_000_000

#: The most one turn may write, thinking included: a full turn, a direct
#: answer and a final view.
FULL_MAX_TOKENS = 4096
DIRECT_MAX_TOKENS = 3072
CLOSE_MAX_TOKENS = 1536

#: Models known to bill their thinking outside the output limit they are
#: sent, by a mark in the model id, and the most thinking each may bill:
#: DeepSeek's reasoner documented its chain of thought outside
#: ``max_tokens``, up to 32K tokens. A seat of such a model reserves that
#: much more output on every call, and the closing's share holds it too.
THINKING_OUTSIDE: tuple[tuple[str, int], ...] = (("deepseek-reasoner", 32_768),)

#: The plan's per-turn assumptions, in tokens.
_ANSWER_OUT = 550 + 250 + 1200
_RULES_IN = 900
_ANSWER_IN = 800
_GIST_IN = 40
_POINT_IN = 40
_ARABIC = 1.33


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens, in and out, and for input read from the
    provider's cache where it is known (None: the cost rule's share of the
    input price)."""

    input_per_1m: float
    output_per_1m: float
    cached_input_per_1m: float | None = None


def _worst_tokens(chars: int) -> int:
    """The most tokens *chars* characters can be: two characters a token."""
    return int(math.ceil(max(0, int(chars)) / 2.0)) + 16


def cost_of(price: Price | None, tokens_in: int, tokens_out: int) -> float | None:
    """What a call cost, or None when its price is not known: the one cost
    rule (``llm_provider.cost_from_usage``) over the tokens counted. A
    council counts no cached tokens, so every prompt token is at the input
    price: its worst case."""
    if price is None:
        return None
    from kazma_core.llm_provider import cost_from_usage

    usage = {"prompt_tokens": max(0, int(tokens_in)), "completion_tokens": max(0, int(tokens_out))}
    return cost_from_usage(usage, input_cost_per_1m=price.input_per_1m, output_cost_per_1m=price.output_per_1m,
                           cached_input_cost_per_1m=price.cached_input_per_1m)


def thinking_outside(model: str) -> int:
    """The most thinking *model* may bill beyond its output limit, in
    tokens: 0 unless it is one :data:`THINKING_OUTSIDE` names."""
    model = str(model or "").lower()
    return max((tokens for mark, tokens in THINKING_OUTSIDE if mark in model), default=0)


def reservation(price: Price | None, prompt_chars: int, max_tokens: int, *,
                thinks_outside: int = 0) -> tuple[float, int]:
    """A call's worst case: ``(dollars, tokens)``. Dollars are 0 for a model
    with no known price: it is held by its tokens. *thinks_outside*: the
    thinking the model may bill beyond *max_tokens* (:func:`thinking_outside`)."""
    tokens_in, tokens_out = _worst_tokens(prompt_chars), int(max_tokens) + max(0, int(thinks_outside))
    usd = cost_of(price, tokens_in, tokens_out)
    return (usd or 0.0), tokens_in + tokens_out


def close_reserve(prices: Sequence[Price | None], close_prompt_chars: int,
                  models: Sequence[str] | None = None) -> tuple[float, int]:
    """What the closing may cost: every seat's final view at its worst
    (*models*, beside *prices*, for the thinking a model bills outside its
    limit)."""
    usd, tokens = 0.0, 0
    for i, price in enumerate(prices):
        model = models[i] if models is not None and i < len(models) else ""
        u, t = reservation(price, close_prompt_chars, CLOSE_MAX_TOKENS, thinks_outside=thinking_outside(model))
        usd += u
        tokens += t
    return usd, tokens


def _turn_in(n: int, round_no: int, points: int, subject_tokens: int) -> int:
    if round_no <= 1:
        return _RULES_IN + subject_tokens
    return (_RULES_IN + subject_tokens + (n - 1) * _ANSWER_IN + min(40, points) * _POINT_IN
            + max(0, round_no - 2) * n * _GIST_IN)


def estimate(prices: Sequence[Price | None], *, rounds: int, subject_chars: int,
             language: str = "en") -> dict[str, float | int | bool]:
    """About what *rounds* rounds (the opening counts as round 1) and the
    closing cost for seats at *prices*: ``{"usd", "tokens", "at_least"}``.
    Seats with no known price add tokens and make it "at least"."""
    n = len(prices)
    scale = _ARABIC if language == "ar" else 1.0
    subject_tokens = int(subject_chars / 4)
    usd, tokens = 0.0, 0
    for price in prices:
        tin = tout = 0
        for r in range(1, max(1, rounds) + 1):
            tin += _turn_in(n, r, points=2 * n * min(r, 3), subject_tokens=subject_tokens)
            tout += _ANSWER_OUT
        tin += _turn_in(n, rounds + 1, points=6 * n, subject_tokens=subject_tokens)
        tout += 600
        tin, tout = int(tin * scale), int(tout * scale)
        tokens += tin + tout
        usd += cost_of(price, tin, tout) or 0.0
    return {"usd": round(usd, 4), "tokens": int(tokens), "at_least": any(p is None for p in prices)}
