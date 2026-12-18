"""Documents tab — read/inspect the shared DocumentIngestionService.

The TUI is a *view* onto the same durable document platform used by the Web
UI, native tools, and chat: it lists documents, shows their processing state,
and previews paged content by opaque ID (the document's own words: the
data fence is for what reaches a model). Ingestion (upload) happens
from the Web UI / chat / tools; the TUI never parses bytes itself.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

from rich.text import Text
from kazma_core.errors import redact_secrets
from kazma_tui.client import request
from kazma_tui.i18n import handoff, word
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, DataTable, Static

logger = logging.getLogger(__name__)

__all__ = ["DocumentsPanel"]

_PREVIEW_MAX_CHARS = 8_000


class DocumentsPanel(VerticalScroll):
    """List documents and preview processed content from the shared platform."""

    DEFAULT_CSS = """
    DocumentsPanel {
        height: 1fr;
        background: $surface;
        padding: 0 1;
    }
    DocumentsPanel .docs-banner {
        height: 1;
        color: $primary;
        text-style: bold;
        padding: 0 1 1 1;
    }
    DocumentsPanel #docs-refresh {
        margin: 0 1 1 0;
        width: auto;
        min-width: 18;
        height: 3;
        border: tall $primary;
        color: $primary;
        background: $primary 12%;
    }
    DocumentsPanel Horizontal {
        height: 1fr;
    }
    DocumentsPanel DataTable {
        width: 45%;
        border: tall $border;
        background: $panel;
        margin-right: 1;
    }
    DocumentsPanel .preview {
        width: 1fr;
        border: tall $border;
        background: $panel;
        padding: 1 2;
        color: $text-muted;
    }
    """

    BINDINGS = []

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._selected: str | None = None

    def compose(self) -> ComposeResult:
        yield Static(word("nav.documents"), classes="docs-banner")
        yield Button(word("common.refresh"), id="docs-refresh", variant="primary")
        with Horizontal():
            table = DataTable(id="docs-table", cursor_type="row")
            table.add_columns(word("docs.title"), word("docs.state"), "ID")
            yield table
            yield Static(word("docs.choose"), markup=False, id="docs-preview", classes="preview")

    def on_mount(self) -> None:
        self.run_worker(self._load(), exclusive=True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if (event.button.id or "") == "docs-refresh":
            self.run_worker(self._load(), exclusive=True)
            event.stop()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        doc_id = event.row_key.value
        if doc_id and doc_id in event.data_table.rows:
            self._selected = doc_id
            self.run_worker(self._preview(doc_id), exclusive=True)

    async def _load(self) -> None:
        table = self.query_one("#docs-table", DataTable)
        table.clear()
        self._selected = None
        preview = self.query_one("#docs-preview", Static)
        preview.update(word("docs.choose"))
        try:
            payload = await request("GET", "/api/documents")
            for row in payload["documents"]:
                key = row.get("document_id")
                if isinstance(key, str) and key:
                    table.add_row(Text(redact_secrets(row.get("title") or "—")),
                                  Text(row.get("state") or "—"), Text(key[:8]), key=key)
            if not table.row_count:
                preview.update(word("docs.none") + " " + handoff("docs.web"))
        except Exception as exc:
            table.clear()
            logger.warning("Document list failed (%s)", type(exc).__name__)
            preview.update(handoff("docs.web"))

    async def _preview(self, document_id: str) -> None:
        preview = self.query_one("#docs-preview", Static)
        preview.update("…")
        try:
            payload = await request("GET", f"/api/documents/{quote(document_id, safe='')}/content"
                                    f"?max_chars={_PREVIEW_MAX_CHARS}")
            data = payload.get("content", payload)
            text = data.get("text") if isinstance(data, dict) else data
            shown = redact_secrets(str(text)) if text else word("docs.empty")
        except Exception as exc:
            logger.warning("Document preview failed (%s)", type(exc).__name__)
            shown = handoff("docs.web")
        if self._selected == document_id:
            preview.update(shown)
