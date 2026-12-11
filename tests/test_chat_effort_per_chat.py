"""This chat's thinking level (the owner's UI note 3, 10 Dec).

``agent.chat_reasoning`` was install-wide. The chat page now has an effort
menu for this chat only, shown for the models whose levels Kazma knows
(DeepSeek: Default, Off, Low, High, Max; Qwen on Model Studio: Default and
Off). The page sends the level with the turn (``reasoning``); the SSE route
pins it for the turn (``pin_chat_reasoning``), and it wins over the
install's setting for the turn's own calls, then goes with the turn.

Held: the pin wins and is undone; an unknown value pins nothing; the levels
per provider; every model option says its levels; the route pins the body's
level and undoes it (from the source, with a negative control).
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from kazma_core.agent import chat_reasoning as cr

ROUTE = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui" / "sse_chat" / "__init__.py"


class _Store:
    def __init__(self, level: str) -> None:
        self.level = level

    def get(self, key, default=None):
        return self.level if key == cr.CHAT_REASONING_KEY else default


class _DeepSeek:
    def can_turn_off_reasoning(self) -> bool:
        return True


@pytest.fixture()
def install_high(monkeypatch):
    monkeypatch.setattr("kazma_core.config_store.get_config_store", lambda: _Store("high"))


def test_the_chat_level_wins_for_the_turn_and_goes_with_it(install_high) -> None:
    assert asyncio.run(cr.chat_reasoning_kwargs(_DeepSeek())) == {"reasoning": "high"}
    token = cr.pin_chat_reasoning("off")
    try:
        assert asyncio.run(cr.chat_reasoning_kwargs(_DeepSeek())) == {"reasoning": "off"}
        # The nudge hop turns the chat's level down, never up.
        assert asyncio.run(cr.nudge_reasoning_kwargs(_DeepSeek())) == {"reasoning": "off"}
    finally:
        cr.reset_chat_reasoning(token)
    assert asyncio.run(cr.chat_reasoning_kwargs(_DeepSeek())) == {"reasoning": "high"}


def test_a_chat_default_sends_nothing(install_high) -> None:
    token = cr.pin_chat_reasoning("default")
    try:
        assert asyncio.run(cr.chat_reasoning_kwargs(_DeepSeek())) == {}
    finally:
        cr.reset_chat_reasoning(token)


@pytest.mark.parametrize("raw", [None, "", "turbo", 3, {"x": 1}])
def test_an_unknown_value_pins_nothing(install_high, raw) -> None:
    assert cr.pin_chat_reasoning(raw) is None
    assert asyncio.run(cr.chat_reasoning_kwargs(_DeepSeek())) == {"reasoning": "high"}


def test_the_levels_a_chat_can_choose_per_provider() -> None:
    assert cr.chat_levels("https://api.deepseek.com/v1") == ["default", "off", "low", "high", "max"]
    assert cr.chat_levels("https://dashscope-intl.aliyuncs.com/compatible-mode/v1") == ["default", "off"]
    assert cr.chat_levels("https://api.openai.com/v1") == []


def test_every_model_option_says_its_levels(monkeypatch) -> None:
    from kazma_core.models import options as opts

    src = Path(opts.__file__).read_text(encoding="utf-8")
    assert '"efforts": chat_levels(str(row.get("base_url") or ""))' in src


_PIN = re.compile(r"_reasoning_token = pin_chat_reasoning\(body\.get\(\"reasoning\"\)\)")
_RESET = re.compile(r"reset_chat_reasoning\(_reasoning_token\)")


def route_problems(src: str) -> list[str]:
    out = []
    if len(_PIN.findall(src)) != 1:
        out.append("the route does not pin the body's level once")
    if len(_RESET.findall(src)) != 1:
        out.append("the route does not undo the pin")
    return out


def test_the_route_pins_the_body_level_and_undoes_it() -> None:
    assert route_problems(ROUTE.read_text(encoding="utf-8")) == []


def test_a_route_that_never_undoes_the_pin_is_caught() -> None:
    src = ROUTE.read_text(encoding="utf-8").replace("reset_chat_reasoning(_reasoning_token)", "pass")
    assert route_problems(src) == ["the route does not undo the pin"]
