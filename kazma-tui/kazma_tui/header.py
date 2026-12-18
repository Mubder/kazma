"""Kazma TUI header — brand + provider/model strip (v2 shell)."""

from __future__ import annotations

import asyncio
import logging
from rich.markup import escape
from kazma_tui.i18n import word
from textual.reactive import reactive
from textual.widgets import Static

__all__ = ["KazmaHeader"]

logger = logging.getLogger(__name__)
_FALLBACK_TEXT = word("server.nomodel", lang="en")

class KazmaHeader(Static):
    """Top chrome: brand · connection · provider/model.

    Compact single-line header (height 3 with padding) for a denser pro shell.
    """

    DEFAULT_CSS = """
    KazmaHeader {
        dock: top;
        height: 3;
        background: $panel;
        border-bottom: tall $border;
        color: $text;
        content-align: left middle;
        padding: 0 2;
        text-style: none;
    }
    /* Applied by app.py when the UI language is Arabic — right-align the
       brand/model strip so it reads RTL. Without this rule the class added
       by add_class("header-title") had no visual effect. */
    KazmaHeader.header-title {
        content-align: right middle;
        text-align: right;
    }
    """

    provider: reactive[str] = reactive("?")
    model: reactive[str] = reactive("?")

    def _build_header_text(self) -> str:
        """Build header markup from ModelRegistry."""
        try:
            registry = _get_model_registry()
            profile = registry.get_active_profile()
            model = str(profile.get("model", "?") or "?")
            provider = str(profile.get("provider", "?") or "?")
            # Truncate long model ids for terminal width
            if len(model) > 36:
                model = model[:33] + "…"
            return (
                f"[bold $primary]◆ KAZMA[/]  "
                f"[dim]│[/]  "
                f"[dim]{escape(provider)}[/][dim]/[/][$text]{escape(model)}[/]"
            )
        except Exception as exc:
            logger.debug("Model information unavailable (%s)", type(exc).__name__)
            return (
                f"[bold $primary]◆ KAZMA[/]  "
                f"[dim]│[/]  "
                f"[$warning]○[/] [dim]{word('server.nomodel')}[/]"
            )

    def on_mount(self) -> None:
        self.refresh_model()

    def refresh_model(self) -> None:
        self.run_worker(self._update_profile(), group="profile", exclusive=True)

    async def _update_profile(self) -> None:
        self.update(await asyncio.to_thread(self._build_header_text))


def _get_model_registry():
    """Get the ModelRegistry singleton (module-level for testability)."""
    from kazma_core.model_registry import get_model_registry as _get_reg

    return _get_reg()
