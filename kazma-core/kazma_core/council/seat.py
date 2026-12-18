"""One seat's call: bound to its exact provider and model, never answered by
another (COUNCIL_PLAN.md 5.2).

1. The provider row is found by its exact name (``provider_check.exact_row``);
   ``get_provider`` matches loosely, so its answer must be that same row.
2. The row is enabled, its credentials are there (``credentials_problem``),
   its location serves the model (``providers.row_serves``, the rule the
   pickers' ``served`` mark reads), and the person may use the model
   (``person_models.refusal``).
3. The client is built for that provider and model
   (``get_client_by_provider``), never by ``get_client``, which puts
   another provider in when a key is missing; and it carries no fallback
   model.
4. The call goes through ``resilient_chat`` with an empty frozen failover,
   one attempt (the engine asks again itself, reserving each attempt's
   worst case before it is sent) and never another model. It runs under
   ``bound_call("council_seat")``, whose bound has the client send once
   (``CallBound.send_once``): no second send of its own for a cut-off
   answer or after the LiteLLM gateway timed out, with the message id
   bound as the turn id and ``council:<id>`` as the thread, so the ledger
   has every call.
5. The model that answered is recorded beside the one asked.

No tools: a seat is given none, and the call sends none.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

from kazma_core.council.spend import Price

__all__ = ["Answer", "SeatRefused", "bind_seat", "call_seat", "check_seat", "price_of"]

logger = logging.getLogger(__name__)


class SeatRefused(Exception):
    """The seat cannot be used as it was chosen; it is never replaced.
    ``code``: ``provider_missing``, ``provider_off``, ``no_key``,
    ``not_served``, ``not_allowed`` or ``provider_ambiguous``."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


@dataclass(frozen=True)
class Answer:
    """What one call gave back."""

    text: str
    thinking: str
    model_answered: str
    #: The tokens the provider reported, None when it reported no usage.
    tokens_in: int | None
    tokens_out: int | None
    #: What it cost by the provider's report, None when not known.
    cost_usd: float | None
    finish_reason: str


def check_seat(provider: str, model: str) -> None:
    """Raise :class:`SeatRefused` unless *provider*'s *model* can answer for
    the bound person exactly as chosen. Blocking (the registry and the
    vault)."""
    from kazma_core.model_refs import format_ref
    from kazma_core.model_registry import get_model_registry
    from kazma_core.provider_check import credentials_problem, exact_row
    from kazma_core.providers import row_serves
    from kazma_core.spaces import person_models

    registry = get_model_registry()
    row = exact_row(registry, provider)
    if row is None:
        raise SeatRefused("provider_missing")
    if not row.get("enabled", True):
        raise SeatRefused("provider_off")
    if credentials_problem(registry, row) is not None:
        raise SeatRefused("no_key")
    # The model a picker marks "not served at this provider's location"
    # (models/options.py ``served``): a call to it is answered 404, so the
    # seat is refused before anything is reserved or sent.
    if not row_serves(row, model):
        raise SeatRefused("not_served")
    if person_models.refusal(format_ref(provider, model)):
        raise SeatRefused("not_allowed")
    loose = registry.get_provider(provider) or {}
    if loose.get("name") != provider:
        raise SeatRefused("provider_ambiguous")


def bind_seat(provider: str, model: str) -> tuple[Any, Any]:
    """``(registry, client)`` for exactly *provider*'s *model*, or
    :class:`SeatRefused`. The caller releases the client
    (``registry.release_client``). Blocking."""
    from kazma_core.model_registry import get_model_registry

    check_seat(provider, model)
    registry = get_model_registry()
    client = registry.get_client_by_provider(provider, model)
    if client is None:
        raise SeatRefused("provider_off")
    config = getattr(client, "config", None)
    if getattr(config, "fallback_model", None):
        raise SeatRefused("provider_ambiguous", "the client would fall back to another model")
    if str(getattr(client, "provider_name", provider) or provider) != provider:
        raise SeatRefused("provider_ambiguous")
    return registry, client


def price_of(client: Any) -> Price | None:
    """What a call to *client* costs per million tokens, or None when not
    known (held by tokens only)."""
    config = getattr(client, "config", None)
    call_price = getattr(config, "call_price", None)
    if call_price is None:
        return None
    try:
        price_in, price_out, cached = call_price()
    except (ValueError, TypeError, KeyError):  # a price that cannot be read is not known
        logger.warning("[council] a seat's price could not be read", exc_info=True)
        return None
    if price_in is None or price_out is None:
        return None
    return Price(float(price_in), float(price_out), None if cached is None else float(cached))


def _known_cost(response: Any) -> float | None:
    value = getattr(response, "cost_usd", None)
    if getattr(response, "cost_known", None) is not True or type(value) not in (float, int):
        return None
    if value < 0 or not math.isfinite(value):
        return None
    return float(value)


async def call_seat(client: Any, messages: list[dict[str, str]], *, council_id: str, message_id: str,
                    max_tokens: int, work: str = "council_seat") -> Answer:
    """Ask the seat's own client, and no other. Raises what the call raises
    (``LLMError`` and its kinds)."""
    from kazma_core.agent.resilient_chat import resilient_chat
    from kazma_core.call_bounds import bound_call
    from kazma_core.observability.correlation import bind_turn_id, reset_turn_id
    from kazma_core.token_usage import output_tokens, token_counts
    from kazma_core.web_acquire.research_llm import FrozenFailover

    token = bind_turn_id(message_id)
    try:
        with bound_call(work):
            response = await resilient_chat(
                client, messages=messages, max_tokens=int(max_tokens), max_attempts=1,
                thread_id=f"council:{council_id}", label=work,
                frozen_failover=FrozenFailover((), 0.0))
    finally:
        reset_turn_id(token)
    usage = getattr(response, "usage", {}) or {}
    reported = output_tokens(usage) is not None
    counts = token_counts(usage)
    asked = str(getattr(getattr(client, "config", None), "model", "") or "")
    return Answer(
        text=str(getattr(response, "content", "") or ""),
        thinking=str(getattr(response, "thinking", "") or ""),
        model_answered=str(getattr(response, "model", "") or asked),
        tokens_in=int(getattr(counts, "prompt", 0) or 0) if reported else None,
        tokens_out=int(getattr(counts, "completion", 0) or 0) if reported else None,
        # A client prices a reply with no usage at $0 "known": that is no report.
        cost_usd=_known_cost(response) if reported else None,
        finish_reason=str(getattr(response, "finish_reason", "") or ""),
    )
