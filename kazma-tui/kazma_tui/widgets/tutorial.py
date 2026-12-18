"""Interactive tutorial for first-time users."""

from __future__ import annotations

import asyncio
from kazma_tui.i18n import word

import logging
from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, ProgressBar, Static

logger = logging.getLogger(__name__)

__all__ = ["TutorialScreen"]


class TutorialScreen(ModalScreen[bool]):
    """Interactive tutorial for first-time Kazma TUI users.

    Email / voice / image tools are available in web Chat, not extra TUI tabs.
    The Swarm step explains this boundary in the selected language.
    """

    STEPS = [
        ("tour.title", "tour.start"),
        ("nav.chat", "tour.chat"),
        ("files.title", "tour.files"),
        ("swarm.title", "tour.swarm"),
        ("nav.settings", "tour.settings"),
        ("tour.keys", "tour.nav"),
        ("tour.finish", "tour.end"),
    ]

    DEFAULT_CSS = """
    TutorialScreen {
        align: center middle;
    }
    TutorialScreen > Container {
        width: 65%;
        max-width: 75;
        max-height: 70%;
        background: $panel;
        border: solid $primary;
        padding: 1 2;
    }
    TutorialScreen .tutorial-header {
        text-align: center;
        text-style: bold;
        color: $primary;
        padding: 1 0;
        margin-bottom: 1;
        border-bottom: solid $border;
    }
    TutorialScreen .step-indicator {
        text-align: center;
        color: $text-muted;
        margin-bottom: 1;
        height: 1;
    }
    TutorialScreen .tutorial-content {
        height: 1fr;
        padding: 1 2;
        background: $surface;
        border: solid $border;
        overflow-y: auto;
    }
    TutorialScreen .tutorial-content Label {
        width: 100%;
    }
    TutorialScreen Horizontal {
        align: center middle;
        margin-top: 1;
        height: 3;
    }
    TutorialScreen Button {
        min-width: 15;
        margin: 0 1;
    }
    TutorialScreen Button.hidden {
        display: none;
    }
    TutorialScreen ProgressBar {
        margin-top: 1;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self.current_step = 0
        self.completed = False

    def compose(self) -> ComposeResult:
        with Container():
            yield Static(word("tour.title"), classes="tutorial-header")
            yield Static(
                word("tour.step", n=self.current_step + 1, total=len(self.STEPS)),
                id="step-indicator",
                classes="step-indicator",
            )
            yield ProgressBar(
                total=len(self.STEPS),
                show_eta=False,
                id="tutorial-progress",
            )
            with Vertical(classes="tutorial-content"):
                yield Label("", id="tutorial-message")
            # Always create all buttons, but hide/show as needed
            with Horizontal(id="button-container"):
                yield Button(word("common.back"), variant="default", id="btn-back")
                yield Button(word("tour.skip"), variant="warning", id="btn-skip")
                yield Button(word("tour.next"), variant="primary", id="btn-next")
                yield Button(word("tour.finish"), variant="success", id="btn-finish")

    def on_mount(self) -> None:
        self._update_step()

    def _update_step(self) -> None:
        from kazma_tui.app import KazmaTUI

        title, message = self.STEPS[self.current_step]
        copy = next(b.key for b in KazmaTUI.BINDINGS if b.action == "copy_clipboard")
        self.query_one("#step-indicator", Static).update(
            word("tour.step", n=self.current_step + 1, total=len(self.STEPS)))
        self.query_one("#tutorial-progress", ProgressBar).update(progress=self.current_step + 1)
        content = word(title) + "\n\n" + word(message, copy=copy.title())
        if message == "tour.swarm":
            content += "\n" + word("tour.tools")
        self.query_one("#tutorial-message", Label).update(content)
        last = self.current_step == len(self.STEPS) - 1
        for key, shown in (("next", not last), ("back", self.current_step > 0),
                           ("skip", not last), ("finish", last)):
            self.query_one("#btn-" + key, Button).set_class(not shown, "hidden")
        self.query_one("#btn-finish" if last else "#btn-next", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle button presses."""
        btn_id = event.button.id

        if btn_id == "btn-back":
            if self.current_step > 0:
                self.current_step -= 1
                self._update_step()

        elif btn_id == "btn-next":
            if self.current_step < len(self.STEPS) - 1:
                self.current_step += 1
                self._update_step()

        elif btn_id == "btn-skip":
            self._complete_tutorial(False)

        elif btn_id == "btn-finish":
            self._complete_tutorial(True)

    def _complete_tutorial(self, completed: bool) -> None:
        self.run_worker(self._save_and_close(completed), exclusive=True)

    async def _save_and_close(self, completed: bool) -> None:
        try:
            await asyncio.to_thread(self._save_preferences)
        except Exception as exc:
            logger.warning("Tutorial save failed (%s)", type(exc).__name__)
            self.notify(word("tour.save"), severity="warning")
        self.call_next(self._do_dismiss, completed)

    @staticmethod
    def _save_preferences() -> None:
        import json
        from kazma_core.paths import preferences_path

        path = preferences_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        prefs = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        prefs["tutorial_completed"] = True
        prefs.setdefault("theme", "kazma-dark")
        path.write_text(json.dumps(prefs, indent=2, ensure_ascii=False), encoding="utf-8")

    def _do_dismiss(self, completed: bool) -> None:
        """Actually dismiss the screen (called via call_next)."""
        try:
            self.dismiss(completed)
        except Exception as exc:
            logger.debug("Tutorial dismiss failed: %s", exc)

    def key_escape(self) -> None:
        """Allow escape to skip."""
        self._complete_tutorial(False)

    def key_enter(self) -> None:
        """Enter advances to next step or completes."""
        if self.current_step < len(self.STEPS) - 1:
            self.current_step += 1
            self._update_step()
        else:
            self._complete_tutorial(True)

    def key_n(self) -> None:
        """'n' for next."""
        if self.current_step < len(self.STEPS) - 1:
            self.current_step += 1
            self._update_step()

    def key_b(self) -> None:
        """'b' for back."""
        if self.current_step > 0:
            self.current_step -= 1
            self._update_step()
