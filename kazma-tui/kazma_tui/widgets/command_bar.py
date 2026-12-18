"""Vim/Tmux-style Command Console overlay activated by `:`."""

from __future__ import annotations

from kazma_tui.i18n import word, language
from kazma_tui.nav_rail import NAV_ITEMS, TAB_LABELS

import logging
from typing import Any

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.screen import ModalScreen
from textual.widgets import Input, Static

logger = logging.getLogger(__name__)

__all__ = ["CommandConsole", "from_kazma_tui_toast"]


class CommandConsole(ModalScreen[None]):
    """Vim/Tmux-style command line interface overlay at the bottom of the screen."""

    DEFAULT_CSS = """
    CommandConsole {
        align: center bottom;
        background: transparent;
    }

    CommandConsole > #command-container {
        width: 100%;
        height: 1;
        background: $panel;
        layout: horizontal;
    }

    CommandConsole > #command-container > #command-prefix {
        width: 2;
        background: $primary;
        color: $surface;
        text-align: center;
        text-style: bold;
    }

    CommandConsole > #command-container > #command-input {
        width: 1fr;
        height: 1;
        border: none;
        padding: 0 1;
        background: transparent;
        color: $text;
    }
    """

    def compose(self) -> ComposeResult:
        with Horizontal(id="command-container"):
            yield Static(":", id="command-prefix")
            yield Input(placeholder=word("cmd.console"), id="command-input")

    def on_mount(self) -> None:
        """Auto-focus input when the console overlay is summoned."""
        self.query_one("#command-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Process and execute the submitted command."""
        command_text = event.value.strip()
        self.dismiss()  # Close the command line overlay first

        if not command_text:
            return

        # Split command and optional arguments
        parts = command_text.split(None, 1)
        cmd = parts[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        # Dispatch commands
        try:
            self._execute_command(cmd, args)
        except Exception as exc:
            logger.warning("Console command failed (%s)", type(exc).__name__)
            self.app.push_screen(from_kazma_tui_toast(word("common.error"), "error"))

    def _execute_command(self, cmd: str, args: str) -> None:
        """Map commands to App actions."""
        from kazma_tui.widgets.toast import Toast

        # Helper to push toast notifications safely
        def show_toast(msg: str, status: str = "info") -> None:
            self.app.push_screen(Toast(msg, status, duration=2.5))

        # 1. Quit/Exit
        if cmd in ("q", "quit", "exit"):
            self.app.exit()
            return

        # 2. Themes Live Switching
        if cmd == "theme":
            manager = self.app.theme_manager
            names = manager.list_themes()
            name = args.lower()
            if name not in names:
                show_toast(word("theme.help", names=", ".join(names)), "warning")
                return
            try:
                manager.apply_theme(self.app, name)
                manager.set_theme(name)
            except Exception as exc:
                logger.warning("Theme switch failed (%s)", type(exc).__name__)
                show_toast(word("theme.error"), "error")
            else:
                show_toast(word("theme.changed", name=name), "success")
            return

        if cmd == "tab":
            aliases = {"db": "dashboard", "file": "files", "trace": "traces", "logs": "traces", "set": "settings"}
            for name, _, key in NAV_ITEMS:
                aliases[name] = aliases[key] = name
            target = aliases.get(args.lower())
            if not target:
                show_toast(word("cmd.tabs", tabs=", ".join(name for name, _, _ in NAV_ITEMS)), "warning")
                return
            self.app.action_goto_tab(target)
            show_toast(word("cmd.switch", name=TAB_LABELS[language()][target]))
            return

        if cmd == "clear":
            self.app.action_clear_chat()
            return

        # 5. Help / Information
        if cmd in ("h", "help", "?"):
            show_toast(word("cmd.console_help"))
            return

        if cmd == "toggle":
            if args == "high-contrast" or args == "hc":
                self.app.action_toggle_high_contrast()
            else:
                show_toast(word("cmd.console_help"), "warning")
            return

        show_toast(word("cmd.console_help"), "error")


def from_kazma_tui_toast(message: str, status: str) -> Any:
    """Helper to instantiate a Toast screen lazily."""
    from kazma_tui.widgets.toast import Toast
    return Toast(message, status, duration=2.5)
