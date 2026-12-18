from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import Mock

from kazma_tui.nav_rail import NAV_ITEMS
from kazma_tui.widgets.command_bar import CommandConsole

logger = logging.getLogger(__name__)


def test_console_matches_rail():
    shell = SimpleNamespace(app=Mock())
    for name, _, key in NAV_ITEMS:
        for token in (key, name):
            CommandConsole._execute_command(shell, "tab", token)
            shell.app.action_goto_tab.assert_called_once_with(name)
            shell.app.action_goto_tab.reset_mock()
    CommandConsole._execute_command(shell, "tab", "99")
    shell.app.action_goto_tab.assert_not_called()
