from __future__ import annotations

import logging

import pytest
from textual.app import App

from kazma_tui.chat import ChatPanel, commands

logger = logging.getLogger(__name__)


def test_completion_is_only_command_tokens():
    names = dict(commands("en"))
    assert {"/switch", "/season", "/seasons", "/ide", "/skill", "/research", "/abort", "/stop"} <= names.keys()
    assert names.keys() == dict(commands("ar")).keys()
    assert all(name.startswith("/") and len(name.split()) == 1 for name in names)
    assert "/yolo" not in names and "/model [set <name>]" not in names


@pytest.mark.asyncio
async def test_model_completion():
    class Shell(App):
        def compose(self):
            yield ChatPanel()

    async with Shell().run_test() as pilot:
        panel = pilot.app.query_one(ChatPanel)
        inp = panel.query_one("#chat-input")
        inp.value = "/mod"
        await pilot.pause()
        panel._apply_ac_match(0)
        assert inp.value == "/model "
