"""What a council may spend: the estimate before it starts, the worst case
each call reserves, and what a call cost. Pure arithmetic.

* The estimate follows the plan's assumptions (COUNCIL_PLAN.md 2.6): about
  550 tokens of answer, 250 of positions and 1,200 of hidden thinking per
  full turn; older rounds summarised; Arabic about a third more tokens.
  The real cost can be half of it or double.
* A reservation is the worst case of one call: its prompt counted at two
  characters a token (more than any language Kazma speaks needs) and the
  most it may write. It is taken before the call is sent and released when
  the call is settled (``council.store.begin_turn``).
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
           "FULL_MAX_TOKENS", "MAX_CAP_TOKENS", "MAX_CAP_USD", "Price", "close_reserve", "cost_of",
           "estimate", "reservation", "worst_tokens"]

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

#: The plan's per-turn assumptions, in tokens.
_ANSWER_OUT = 550 + 250 + 1200
_RULES_IN = 900
_ANSWER_IN = 800
_GIST_IN = 40
_POINT_IN = 40
_ARABIC = 1.33


@dataclass(frozen=True)
class Price:
    """Dollars per million tokens, in and out."""

    input_per_1m: float
    output_per_1m: float


def worst_tokens(chars: int) -> int:
    """The most tokens *chars* characters can be: two characters a token."""
    return int(math.ceil(max(0, int(chars)) / 2.0)) + 16


def cost_of(price: Price | None, tokens_in: int, tokens_out: int) -> float | None:
    """What a call cost, or None when its price is not known."""
    if price is None:
        return None
    return (max(0, tokens_in) * price.input_per_1m + max(0, tokens_out) * price.output_per_1m) / 1_000_000


def reservation(price: Price | None, prompt_chars: int, max_tokens: int) -> tuple[float, int]:
    """A call's worst case: ``(dollars, tokens)``. Dollars are 0 for a model
    with no known price: it is held by its tokens."""
    tokens_in, tokens_out = worst_tokens(prompt_chars), int(max_tokens)
    usd = cost_of(price, tokens_in, tokens_out)
    return (usd or 0.0), tokens_in + tokens_out


def close_reserve(prices: Sequence[Price | None], close_prompt_chars: int) -> tuple[float, int]:
    """What the closing may cost: every seat's final view at its worst."""
    usd, tokens = 0.0, 0
    for price in prices:
        u, t = reservation(price, close_prompt_chars, CLOSE_MAX_TOKENS)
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
