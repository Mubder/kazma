"""What the New council form offers: the models a person may seat (from
providers that have a key, as the person's allowed models), each with its
known price, the providers that have no key yet, three suggested seats, and
the estimate before starting. Blocking: async callers use
``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
from typing import Any

from kazma_core.council import prompts, spend

__all__ = ["ChoiceRefused", "estimate_choice", "options"]

logger = logging.getLogger(__name__)

#: The estimates the form shows: the suggested three rounds, then six and ten.
ROUNDS_SHOWN = (3, 6, 10)


class ChoiceRefused(ValueError):
    """Chosen models the person may not use: nothing is priced for them."""

    def __init__(self, refs: list[str]) -> None:
        super().__init__("not allowed: " + ", ".join(refs))
        self.refs = refs


def _price(registry: Any, provider: str, model: str) -> spend.Price | None:
    from kazma_core.provider_check import exact_row, known_price

    row = exact_row(registry, provider)
    if row is None:
        return None
    try:
        known = known_price(row, model)
    except (ValueError, TypeError, KeyError):  # a price that cannot be read is not known
        logger.warning("[council] no price could be read for a model", exc_info=True)
        return None
    if not known or known.get("input") is None or known.get("output") is None:
        return None
    return spend.Price(float(known["input"]), float(known["output"]))


def options(account: str | None) -> dict[str, Any]:
    """The models this person may seat, grouped by provider in the page.

    Each keeps the list's ``served``: the active model a provider's location
    does not serve is listed so the page can say why it cannot sit (marked
    and not choosable); ``seat.check_seat`` refuses it, and it is never
    suggested. A provider that was down at its last check is not offered;
    one whose last check failed to chat keeps the list's ``failing``, so the
    page marks it as the chat's picker does, and it is never suggested."""
    from kazma_core.model_registry import get_model_registry
    from kazma_core.models.options import model_options
    from kazma_core.provider_check import credentials_problem
    from kazma_core.spaces.person_models import offered

    registry = get_model_registry()
    listed = model_options(registry)
    if account:
        listed = offered(listed, person=account)
    rows = []
    for o in listed.get("options") or []:
        if o.get("failing") == "down":
            continue
        price = _price(registry, str(o["provider"]), str(o["model"]))
        rows.append({
            "ref": o["ref"], "provider": o["provider"], "provider_label": o.get("provider_label") or o["provider"],
            "model": o["model"], "local": bool(o.get("local")), "served": o.get("served") is not False,
            "failing": str(o.get("failing") or ""),
            "price": None if price is None else {"input": price.input_per_1m, "output": price.output_per_1m},
        })
    offered_providers = {r["provider"] for r in rows}
    no_key = []
    for p in registry.list_providers():
        name = str(p.get("name") or "")
        if not name or name in offered_providers:
            continue
        if credentials_problem(registry, p) is not None:
            no_key.append(str(p.get("display_name") or name))
    return {"options": rows, "no_key": sorted(set(no_key)), "suggested": _suggest(rows, listed.get("default")),
            "unavailable": bool(listed.get("unavailable"))}


def _suggest(rows: list[dict[str, Any]], default: Any) -> list[str]:
    """Three seats from three providers where it can: the person's default
    model first, then priced models of other providers, then any. Never a
    model its provider's location does not serve: the seat would be refused;
    nor one whose provider's last check failed: the page marks it unavailable."""
    chosen: list[str] = []
    providers: set[str] = set()
    ordered = sorted((r for r in rows if r.get("served", True) and not r.get("failing")),
                     key=lambda r: (r["ref"] != default, r["price"] is None, r["local"]))
    for r in ordered:
        if r["provider"] not in providers:
            chosen.append(r["ref"])
            providers.add(r["provider"])
        if len(chosen) == 3:
            return chosen
    for r in ordered:
        if r["ref"] not in chosen:
            chosen.append(r["ref"])
        if len(chosen) == 3:
            break
    return chosen


def estimate_choice(refs: list[str], all_refs: list[str], *, subject: str = "") -> dict[str, Any]:
    """The estimate for the chosen *refs* (3, 6 and 10 rounds), the part
    kept back for the closing, and what each of *all_refs* would add to or
    take from three rounds."""
    from kazma_core.council.engine import split
    from kazma_core.model_registry import get_model_registry

    from kazma_core.model_refs import format_ref
    from kazma_core.spaces import person_models

    registry = get_model_registry()
    names = [str(p.get("name") or "") for p in registry.list_providers()]
    prices: dict[str, spend.Price | None] = {}
    allowed: dict[str, bool] = {}

    def may_use(ref: str) -> bool:
        if ref not in allowed:
            provider, model = split(ref, names)
            allowed[ref] = bool(provider) and not person_models.refusal(format_ref(provider, model))
        return allowed[ref]

    refused = [r for r in refs if not may_use(r)]
    if refused:
        raise ChoiceRefused(refused)

    def price(ref: str) -> spend.Price | None:
        if ref not in prices:
            provider, model = split(ref, names)
            prices[ref] = _price(registry, provider, model) if provider else None
        return prices[ref]

    language = prompts.language_of(subject)
    chars = len(subject or "") or 600

    def total(chosen: list[str], rounds: int) -> dict[str, Any]:
        return spend.estimate([price(r) for r in chosen], rounds=rounds, subject_chars=chars, language=language)

    base = total(refs, 3) if refs else {"usd": 0.0, "tokens": 0, "at_least": False}
    adds: dict[str, float | None] = {}
    for ref in all_refs:
        if not may_use(ref) or price(ref) is None:
            adds[ref] = None
            continue
        other = [r for r in refs if r != ref] if ref in refs else refs + [ref]
        adds[ref] = round(abs(float(base["usd"]) - float(total(other, 3)["usd"]) if other else base["usd"]), 4)
    reserve_usd, reserve_tokens = spend.close_reserve([price(r) for r in refs], prompts.close_prompt_bound(),
                                                      [split(r, names)[1] for r in refs])
    return {
        "rounds": {str(n): total(refs, n) if refs else base for n in ROUNDS_SHOWN},
        "close_reserve": {"usd": round(reserve_usd, 4), "tokens": reserve_tokens},
        "unpriced": [r for r in refs if price(r) is None],
        "adds": adds,
        "defaults": {"cap_usd": spend.DEFAULT_CAP_USD, "cap_tokens": spend.DEFAULT_CAP_TOKENS},
    }
