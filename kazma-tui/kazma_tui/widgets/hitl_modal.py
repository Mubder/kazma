"""Interactive Human-in-the-Loop (HITL) approval gate dialog modal."""

from __future__ import annotations

import logging
from typing import Any

from kazma_core.security.approval_args import redact_arguments, redact_text
from kazma_tui.i18n import word, handoff

from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

logger = logging.getLogger(__name__)

__all__ = ["HitlApprovalScreen", "card_notes_for", "card_reasons_for"]


def card_reasons_for(item: dict[str, Any]) -> list[str]:
    """Why a pending card asked, worded in its language: its reasons
    (``safety.card_notes.REASON_CODES``), which the modal shows first."""
    from kazma_core.safety.card_notes import note_lines

    return note_lines(item.get("card_notes"), str(item.get("card_lang") or ""), reasons=True)


def card_notes_for(item: dict[str, Any]) -> tuple[list[str], str]:
    """A pending card's other notes worded in its language
    (``safety.card_notes``; its reasons are :func:`card_reasons_for`'s),
    and, when the modal shows a forget by text's every chosen form, the
    receipt the pending list issued where it delivered them
    (``kazma_ui.forget_receipt``): "" otherwise -- the server refuses an
    approval of a forget with no receipt (``card_notes.forget_not_shown``)."""
    from kazma_core.safety.card_notes import forget_card_fits, note_lines

    lang = str(item.get("card_lang") or "")
    notes = item.get("card_notes")
    receipt = str(item.get("forget_receipt") or "") if forget_card_fits(notes, lang) else ""
    return note_lines(notes, lang, reasons=False), receipt


class HitlApprovalScreen(ModalScreen[bool | None]):
    """A close, expiry or escape never sends a human decision."""

    DEFAULT_CSS = """
    HitlApprovalScreen {
        align: center middle;
        background: rgba(10, 15, 20, 0.75);
    }

    HitlApprovalScreen > Container {
        width: 70%;
        max-width: 80;
        height: auto;
        max-height: 28;
        background: $boost;
        border: solid $warning;
        padding: 1 3;
        border-title-color: $error;
        border-title-align: center;
    }

    .hitl-title {
        text-align: center;
        text-style: bold;
        color: $error;
        margin-bottom: 1;
    }

    .hitl-subtitle {
        text-align: center;
        color: $text-muted;
        margin-bottom: 1;
    }

    .hitl-meta-grid {
        height: auto;
        background: $panel;
        border: solid $border;
        padding: 1 2;
        margin-bottom: 1;
    }

    .hitl-meta-row {
        height: auto;
        layout: horizontal;
    }

    .hitl-meta-label {
        width: 15;
        text-style: bold;
        color: $text-muted;
    }

    .hitl-meta-value {
        width: 1fr;
        color: $text;
    }

    .hitl-args-title {
        text-style: bold;
        color: $primary;
        margin-top: 1;
        margin-bottom: 0;
    }

    .hitl-args-scroll {
        height: 6;
        background: $surface;
        border: solid $border;
        padding: 0 1;
        margin-bottom: 1;
        scrollbar-size: 1 0;
    }

    .hitl-args-text {
        color: $text-muted;
    }

    .hitl-reason {
        color: $warning;
        margin-bottom: 1;
    }

    .hitl-actions {
        align: center middle;
        height: auto;
        margin-top: 1;
    }

    .hitl-actions Button {
        min-width: 18;
        margin: 0 2;
    }
    """

    def __init__(
        self,
        thread_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        message: str = "",
        notes: list[str] | None = None,
        reasons: list[str] | None = None,
        *,
        gate_key: str = "",
        actionable: bool = False,
    ) -> None:
        super().__init__()
        self.thread_id = thread_id
        self.tool_name = tool_name
        self.arguments = redact_arguments(tool_name, arguments)
        self.message = redact_text(message)
        self.notes = list(notes or [])
        #: Why the card asked, worded (:func:`card_reasons_for`): shown
        #: above the arguments, each line in its own language, whether this
        #: terminal answers the card or hands it to the web page.
        self.reasons = list(reasons or [])
        self.gate_key = gate_key
        self.actionable = actionable

    def compose(self) -> ComposeResult:
        import json

        with Container():
            yield Static(word("chat.waiting_approval"), classes="hitl-title")
            yield Static(self.message if self.actionable else handoff("gate.web"),
                         classes="hitl-subtitle", markup=False)
            for key, value in (("gate.thread", self.thread_id), ("gate.tool", self.tool_name)):
                with Horizontal(classes="hitl-meta-row"):
                    yield Static(word(key), classes="hitl-meta-label")
                    yield Static(value, classes="hitl-meta-value", markup=False)
            for reason in self.reasons:
                yield Static(redact_text(reason), classes="hitl-reason", markup=False)
            if self.actionable:
                yield Static(word("gate.args"), classes="hitl-args-title")
                with Vertical(classes="hitl-args-scroll"):
                    yield Static(json.dumps(self.arguments, indent=2, ensure_ascii=False),
                                 classes="hitl-args-text", markup=False)
                    for note in self.notes:
                        yield Static(redact_text(note), classes="hitl-args-text", markup=False)
            with Horizontal(classes="hitl-actions"):
                yield Button(word("common.close"), id="hitl-close")
                if self.actionable:
                    yield Button(word("common.deny"), variant="error", id="hitl-btn-deny")
                    yield Button(word("common.approve"), variant="success", id="hitl-btn-approve")

    def on_mount(self) -> None:
        self.query_one("#hitl-close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        choice = {"hitl-btn-approve": True, "hitl-btn-deny": False}.get(event.button.id)
        self.dismiss(choice if self.actionable else None)

    def key_escape(self) -> None:
        self.dismiss(None)

    def expire(self) -> None:
        self.actionable = False
        for button in self.query(Button):
            button.disabled = button.id != "hitl-close"
        self.query_one(".hitl-subtitle", Static).update(word("gate.expired"))
        if self.app.screen is self:
            self.dismiss(None)
