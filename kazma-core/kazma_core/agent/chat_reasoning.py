"""How much the model reasons before a chat answer: the owner's choice.

The weak-spot roadmap of 2026-11, theme 7 (FA-277). The first token of a
chat answer took 5.3 s at the median and 20.1 s at p95 against a budget of 3
and 8: Kazma's own share is 0.05 s, the rest is the model, and
``deepseek-flash`` thinks at DeepSeek's default effort, "high", before every
answer. The owner chose a setting:

``agent.chat_reasoning`` -- ``default`` (send nothing: the provider's own
choice), ``off``, ``low``, ``high`` or ``max``.

It reaches a model only where it is a switch Kazma knows
(``LLMProvider.can_turn_off_reasoning``: DeepSeek's own API, as
``thinking`` / ``reasoning_effort``; Qwen's on Model Studio for ``off``
alone, as ``enable_thinking``, the memory plan's finding 12 -- an effort
level is sent to Qwen as nothing, the model's default); any other provider
gets nothing, so a failover to a provider with a ``chat`` of its own never
receives an argument it does not take. A model that refuses the field is asked again without it
(``LLMProvider._chat_inner``'s reasoning-switch fallback).

It applies to the chat turn's own model calls: the supervisor's, its
failover, the empty-answer nudge and the respond node's synthesis. X
drafting and research keep their own choice (``reasoning="off"``); the
one-paragraph formatter (``answer_format``) and the swarm's workers keep the
provider's default.
Gate: ``tests/test_chat_reasoning.py``.
"""

from __future__ import annotations

import asyncio
import logging
from contextvars import ContextVar, Token
from typing import Any

logger = logging.getLogger(__name__)

CHAT_REASONING_KEY = "agent.chat_reasoning"
#: The levels, in the Settings page's order. ``default`` sends nothing.
LEVELS = ("default", "off", "low", "high", "max")

_warned: set[str] = set()

#: The level this chat chose for this turn (the chat page's effort menu, the
#: owner's UI note 3, 10 Dec): it wins over the install's setting for the
#: turn's own calls. A ContextVar, like the turn's model pin
#: (``runtime/turn_model.py``): ``asyncio.to_thread`` copies it to the read.
_turn_level: ContextVar[str | None] = ContextVar("kazma_chat_reasoning_turn", default=None)


def pin_chat_reasoning(raw: Any) -> Token[str | None] | None:
    """Pin *raw* for this turn when it names a level; None (nothing pinned)
    otherwise, so a missing or unknown value leaves the install's setting."""
    level = parse_level(raw)
    if level is None:
        return None
    return _turn_level.set(level)


def reset_chat_reasoning(token: Token[str | None] | None) -> None:
    """Undo :func:`pin_chat_reasoning`."""
    if token is None:
        return
    try:
        _turn_level.reset(token)
    except ValueError:
        # A token from another context: the turn's own context ends with it.
        logger.debug("[chat_reasoning] pin reset from another context")


def chat_levels(base_url: str) -> list[str]:
    """The levels a chat can choose for a provider at *base_url*: all of
    them for DeepSeek's own API, Default and Off for Qwen on Model Studio,
    none elsewhere (the effort menu is then not shown)."""
    takes = levels_taken(base_url)
    if takes == "all":
        return list(LEVELS)
    if takes == "off_only":
        return ["default", "off"]
    return []


def parse_level(raw: Any) -> str | None:
    """The level *raw* names, or None when it names none."""
    if not isinstance(raw, str):
        return None
    level = raw.strip().lower()
    return level if level in LEVELS else None


def _chat_reasoning_level() -> str:
    """The level the owner chose for chat turns (a settings read: off the loop).

    A value the page could not have saved is said once and read as
    ``default``: the provider's own choice, never a guess.
    """
    pinned = _turn_level.get()
    if pinned:
        return pinned
    from kazma_core.config_store import get_config_store

    raw = get_config_store().get(CHAT_REASONING_KEY, "default")
    level = parse_level(raw)
    if level is None:
        key = repr(raw)
        if key not in _warned:
            _warned.add(key)
            logger.warning("[chat_reasoning] %s = %s is not one of %s; the provider's "
                           "default is used", CHAT_REASONING_KEY, key, ", ".join(LEVELS))
        return "default"
    return level


def levels_taken(base_url: str) -> str:
    """What a provider at *base_url* takes of the level, for the Settings page
    (the model call itself asks the client, ``can_turn_off_reasoning``):
    ``all`` (DeepSeek's own API), ``off_only`` (Qwen on Model Studio, as
    ``enable_thinking``; the memory plan's finding 12) or ``none``."""
    from kazma_core.llm_provider import _is_qwen_api, is_deepseek_api

    if is_deepseek_api(base_url):
        return "all"
    return "off_only" if _is_qwen_api(base_url) else "none"


def level_applies(level: str, takes: str) -> bool:
    """Whether *level* reaches a provider that takes *takes* of it."""
    return takes == "all" or (takes == "off_only" and level == "off")


def _reasoning_kwargs_for(client: Any, level: str) -> dict[str, Any]:
    """``{"reasoning": level}`` where *client* takes it, else ``{}``."""
    if level == "default":
        return {}
    can_switch = getattr(client, "can_turn_off_reasoning", None)
    if callable(can_switch) and can_switch() is True:
        return {"reasoning": level}
    return {}


def reasoning_off_kwargs(client: Any) -> dict[str, Any]:
    """``{"reasoning": "off"}`` where *client* can turn its reasoning off, else
    ``{}``: for work that wants the answer, not the thinking (a memory review
    reads a JSON object, and a model that reasons first can spend the whole
    answer budget on reasoning and return nothing)."""
    return _reasoning_kwargs_for(client, "off")


async def chat_reasoning_kwargs(client: Any) -> dict[str, Any]:
    """The chat level's keyword for a model call on *client*, read off the loop."""
    level = await asyncio.to_thread(_chat_reasoning_level)
    return _reasoning_kwargs_for(client, level)


def _nudge_level(level: str) -> str:
    """The level for a long task's nudge hop: the chat level turned down,
    never up and never into another mode (spec 4.2).

    ``off`` stays off and ``default`` stays the provider's choice; ``high``
    and ``max`` go to ``low``. A fixed ``low`` turned DeepSeek's thinking ON
    in a turn that ran with it off, and DeepSeek then refused the call: the
    turn's earlier answers carried no reasoning to pass back (live burn-in,
    2026-12-08).
    """
    return "low" if level in ("high", "max") else level


async def nudge_reasoning_kwargs(client: Any) -> dict[str, Any]:
    """The nudge hop's keyword for a model call on *client* (``_nudge_level``)."""
    level = await asyncio.to_thread(_chat_reasoning_level)
    return _reasoning_kwargs_for(client, _nudge_level(level))
