"""Whether the web chat shows the model's thinking text: the owner's choice.

The owner's request of 2026-11-25: "a setting that shows or hides the
model's thinking text, for all models, never mixed into the answer."

``agent.show_thinking`` -- off (the default: the page is as it was) or on.
It changes only what is SHOWN. Whether the model thinks, and how much, is
``agent.chat_reasoning`` (``agent/chat_reasoning.py``).

With it on, the web chat's stream asks for the thinking text
(``llm_stream.register_delta_queue(..., thinking=True)``): every provider's
thinking -- a reasoning field (DeepSeek, Qwen, OpenRouter and the other
OpenAI-compatible ones), reasoning parts (Mistral), Anthropic's thinking
blocks, Bedrock's reasoning content, a think block inside the content
(``reasoning_text``) -- reaches the page as its own ``thinking`` frame and
is kept in the chat's own saved turn as its ``thinking`` part, so deleting
or forgetting the chat takes it too. It is never the answer, never memory,
never a summary, never a chat app's reply, and never sent to a model.
With it off no thinking text is sent, kept or drawn.

Gates: ``tests/test_thinking_text_capture.py`` (each provider's recorded
stream: the thinking captured, the answer byte-identical; the setting off
sends nothing), ``tests/test_thinking_part.py``,
``tests/e2e/test_thinking_block_browser.py`` (EN and AR, by the sidebar).
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

SHOW_THINKING_KEY = "agent.show_thinking"

_warned: set[str] = set()


def parse_show(raw: Any) -> bool | None:
    """True or False for a value the setting can hold, None for any other."""
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return False
    text = str(raw).strip().lower()
    if text in ("true", "1", "on", "yes"):
        return True
    if text in ("false", "0", "off", "no", ""):
        return False
    return None


def show_thinking() -> bool:
    """Whether the owner asked to see the thinking text (a settings read: off
    the loop). A value the page could not have saved is said once and read
    as off: the page as it was."""
    from kazma_core.config_store import get_config_store

    raw = get_config_store().get(SHOW_THINKING_KEY, False)
    shown = parse_show(raw)
    if shown is None:
        key = repr(raw)
        if key not in _warned:
            _warned.add(key)
            logger.warning("[show_thinking] %s = %s is not on or off; the thinking "
                           "text is not shown", SHOW_THINKING_KEY, key)
        return False
    return shown
