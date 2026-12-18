from __future__ import annotations

import logging

import pytest
from textual.app import App

from kazma_tui.documents import DocumentsPanel

logger = logging.getLogger(__name__)


@pytest.mark.asyncio
async def test_two_distinct_previews_and_refresh(monkeypatch):
    docs = [{"document_id": name} for name in ("one", "two")]

    async def request(method, path):
        if path == "/api/documents":
            return {"documents": docs}
        return {"content": {"text": "[red]" + path.split("/")[-2]}}

    monkeypatch.setattr("kazma_tui.documents.request", request)

    class Host(App):
        def compose(self):
            yield DocumentsPanel()

    async with Host().run_test() as pilot:
        table = pilot.app.query_one("#docs-table")
        table.focus()
        preview = pilot.app.query_one("#docs-preview")
        for row, name in enumerate(("one", "two")):
            table.move_cursor(row=row)
            await pilot.press("enter")
            await pilot.pause()
            assert str(preview.render()) == "[red]" + name
        docs.clear()
        await pilot.click("#docs-refresh")
        await pilot.pause()
        assert "two" not in str(preview.render()) and "/documents" in str(preview.render())
