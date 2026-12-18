"""Files tab — DirectoryTree browser with Markdown preview."""

from __future__ import annotations

import asyncio
import logging

from kazma_core.errors import redact_secrets
from kazma_tui.i18n import word, handoff
from pathlib import Path

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, DirectoryTree, Markdown, RichLog, Static

logger = logging.getLogger(__name__)

__all__ = ["FilesPanel"]

# Cap how much of a file we read for preview. Reading a huge (or unbounded,
# e.g. a device/pipe) file fully into memory would both block the event loop
# for a long time and risk exhausting memory before the size cap is ever
# reached, since read_text()/read() load everything before returning.
_PREVIEW_MAX_CHARS = 200_000


class FilesPanel(VerticalScroll):
    """File browser: DirectoryTree left, Markdown/RichLog preview right."""

    DEFAULT_CSS = """
    FilesPanel {
        height: 1fr;
        background: $surface;
        padding: 0 1;
    }
    FilesPanel .files-banner {
        height: 1;
        color: $primary;
        text-style: bold;
        padding: 0 1 1 1;
    }
    FilesPanel .section-label {
        height: 1;
        padding: 0 1 1 1;
        color: $text-muted;
    }
    FilesPanel #open-editor {
        margin: 0 1 1 0;
        width: auto;
        min-width: 18;
        height: 3;
        border: tall $primary;
        color: $primary;
        background: $primary 12%;
    }
    FilesPanel Horizontal {
        height: 1fr;
    }
    FilesPanel DirectoryTree {
        width: 35%;
        border: tall $border;
        background: $panel;
        padding: 0 1;
        margin-right: 1;
    }
    FilesPanel .preview {
        width: 1fr;
        border: tall $border;
        background: $panel;
        padding: 1 2;
        color: $text-muted;
    }
    """

    BINDINGS = [
        Binding("e", "open_editor", "Edit", show=True),
    ]

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._selected_path = None

    def compose(self) -> ComposeResult:
        cwd = str(Path.cwd())
        yield Static(word("files.title"), classes="files-banner")
        yield Static(cwd, markup=False, classes="section-label")
        yield Button(word("files.open"), id="open-editor", variant="primary")
        with Horizontal():
            yield DirectoryTree(cwd, id="file-tree")
            yield Static(word("files.select"), id="file-preview", classes="preview")

    def on_directory_tree_file_selected(self, event: DirectoryTree.FileSelected) -> None:
        path = event.path
        self._selected_path = path
        self.run_worker(self._show_preview(path), exclusive=True)

    @staticmethod
    def _editor_target(path: Path) -> tuple[str, Path]:
        from kazma_core.ide.service import get_ide_service

        root = get_ide_service().root.resolve()
        return str(path.resolve().relative_to(root)), root

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "open-editor":
            event.stop()
            await self.action_open_editor()

    async def action_open_editor(self) -> None:
        from kazma_tui.editor import EditorScreen

        path = self._selected_path
        if path is None:
            self.notify(word("files.select"))
            return
        try:
            rel, root = await asyncio.to_thread(self._editor_target, path)
        except Exception as exc:
            logger.warning("Editor path unavailable (%s)", type(exc).__name__)
            self.notify(handoff("files.unavailable"), severity="warning")
            return
        if self._selected_path == path:
            self.app.push_screen(EditorScreen(rel_path=rel, workspace_root=root))

    @staticmethod
    def _read_preview_text(path: Path, limit: int) -> tuple[str, bool]:
        """Read up to `limit` chars of a file. Runs in a worker thread.

        Returns (content, truncated). Kazma's own stores and secret files are
        not previewed (``store_registry.is_kazma_store``, the predicate every
        door asks): the workspace can be the install folder, and its ``.env``
        on screen is the vault key (2026-11-26).
        """
        from kazma_core.store_registry import is_kazma_store, store_refusal

        if is_kazma_store(path, write=False):
            raise PermissionError(store_refusal(path, door="the preview"))
        with path.open("r") as f:
            content = f.read(limit + 1)
        truncated = len(content) > limit
        return content[:limit], truncated

    async def _show_preview(self, path: Path) -> None:
        container = self.query_one("#file-preview", Static)
        # Properly remove all previously mounted child widgets
        for child in list(container.children):
            child.remove()
        try:
            # Reading (and decoding) a file is blocking I/O — run it off the
            # event loop so a large file doesn't freeze the whole TUI while
            # it's loaded.
            content, truncated = await asyncio.to_thread(
                self._read_preview_text, path, _PREVIEW_MAX_CHARS
            )
            content = redact_secrets(content)
            if truncated:
                content += "\n\n" + word("files.cut")
            if path.suffix in (".md", ".markdown", ".MD"):
                container.mount(Markdown(content))
            else:
                log = RichLog(highlight=True, markup=False)
                container.mount(log)
                log.write(path.name + "\n")
                log.write(content)
        except Exception as exc:
            logger.warning("File preview unavailable (%s)", type(exc).__name__)
            container.mount(Static(handoff("files.unavailable"), markup=False))
