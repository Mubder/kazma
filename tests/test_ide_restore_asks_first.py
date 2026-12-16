"""Putting files back from a checkpoint asks first, like a save.

The IDE's three restore routes (the whole checkpoint, one file, one change)
wrote to disk with no approval: an operator's API token, which cannot save a
file without one, could roll files back, undo a fix, or delete a file made
since. They now go through the ``file_restore`` tool: one card for the whole
restore, listing what each file becomes, and good for exactly that.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.ide import file_checkpoints
from kazma_core.tools.file_restore import file_restore, planned_changes, restore_refusal

OLD, FIXED, NEW = b"check = False\r\n", b"check = True\r\n", b"print('made since')\n"


class _Ide:
    def __init__(self, root: Path, safety: Any, client: TestClient) -> None:
        self.root, self.safety, self.client = root, safety, client
        self.fixed, self.made = root / "src" / "login.py", root / "src" / "new.py"
        self.fixed.parent.mkdir()
        self.fixed.write_bytes(OLD)
        self.checkpoint = file_checkpoints.create_checkpoint([str(self.fixed), str(self.made)], reason="before")
        self.fixed.write_bytes(FIXED)
        self.made.write_bytes(NEW)

    def ask(self, what: str, **body: Any) -> dict[str, Any]:
        answer = self.client.post(f"/api/ide/checkpoints/{self.checkpoint}/{what}", json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def card(self) -> str:
        """What the approval card was given."""
        self.safety.check.assert_awaited_once()
        asked = self.safety.check.await_args.kwargs
        assert asked["tool_name"] == "file_restore"
        return asked["tool_args"]

    def untouched(self) -> bool:
        return self.fixed.read_bytes() == FIXED and self.made.exists() and self.made.read_bytes() == NEW


@pytest.fixture
def ide(tmp_path, monkeypatch):
    from kazma_core.ide.service import IdeService
    from kazma_ui.ide_api import create_ide_router

    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KAZMA_FILE_CHECKPOINTS_DB", str(tmp_path / "checkpoints.db"))
    root = tmp_path / "workspace"
    root.mkdir()
    monkeypatch.setenv("KAZMA_WORKSPACE", str(root))
    monkeypatch.setattr("kazma_core.workspace.binding._WORKSPACE_ROOT", root)
    monkeypatch.setattr("kazma_core.stores.get_workspace_store", lambda: Mock(get_active_workspace=lambda: None))
    service = IdeService()
    monkeypatch.setattr("kazma_core.ide.get_ide_service", lambda: service)
    safety = Mock(enabled=True, check=AsyncMock(return_value=False))
    safety.is_danger_tool.side_effect = lambda name: name == "file_restore"
    monkeypatch.setattr("kazma_core.swarm.safety.get_safety", lambda: safety)
    # An operator's API token: the role that could restore with no approval.
    monkeypatch.setattr("kazma_ui.auth.get_request_principal", lambda request: {
        "user_id": "token", "role": "operator", "source": "api_token"})
    file_checkpoints.reset_file_checkpoint_store()
    app = FastAPI()
    app.include_router(create_ide_router())
    with TestClient(app) as client:
        yield _Ide(root, safety, client)
    file_checkpoints.reset_file_checkpoint_store()


ROUTES = [("restore", {}), ("restore-path", {"path": "src/login.py"}),
          ("restore-path", {"path": "src/new.py"}), ("restore-hunk", {"path": "src/login.py", "hunk_index": 0})]
IDS = ["whole", "one file", "a file made since", "one change"]


@pytest.mark.parametrize(("route", "body"), ROUTES, ids=IDS)
def test_without_an_approval_nothing_changes(ide, route, body):
    answer = ide.ask(route, **body)
    assert answer["ok"] is False and not answer["effect_uncertain"]
    assert ide.untouched()
    ide.safety.check.assert_awaited_once()


@pytest.mark.parametrize(("route", "body"), ROUTES, ids=IDS)
def test_control_the_store_alone_changes_the_files(ide, route, body):
    """What each route did: the store, asked directly, with no approval."""
    store = file_checkpoints.get_file_checkpoint_store()
    if route == "restore":
        store.restore(ide.checkpoint)
    elif route == "restore-path":
        store.restore_one(ide.checkpoint, body["path"])
    else:
        store.restore_hunk(ide.checkpoint, body["path"], body["hunk_index"])
    assert not ide.untouched()
    ide.safety.check.assert_not_awaited()


def test_an_approved_restore_does_what_its_card_said(ide):
    ide.safety.check.return_value = True
    answer = ide.ask("restore")
    assert answer["ok"] is True and len(answer["changes"]) == 2
    assert ide.fixed.read_bytes() == OLD, "its exact bytes, line endings included"
    assert not ide.made.exists()
    card = ide.card()
    for line in answer["changes"]:
        assert line in card, "the card shows what each file becomes"
    assert "put back src/login.py" in card and "delete src/new.py" in card


def test_one_file_leaves_the_others(ide):
    ide.safety.check.return_value = True
    assert ide.ask("restore-path", path="src/login.py")["ok"] is True
    assert ide.fixed.read_bytes() == OLD and ide.made.read_bytes() == NEW
    assert "new.py" not in ide.card()


def test_a_file_changed_while_the_card_waited_is_not_overwritten(ide):
    """The approval was for the file as it was when the card was made."""
    async def approve_late(**_asked: Any) -> bool:
        await asyncio.to_thread(ide.fixed.write_bytes, b"check = 'newer work'\r\n")
        return True

    ide.safety.check.side_effect = approve_late
    answer = ide.ask("restore")
    assert answer["ok"] is False and "changed since" in answer["error"] and not answer["effect_uncertain"]
    assert ide.fixed.read_bytes() == b"check = 'newer work'\r\n" and ide.made.read_bytes() == NEW


def test_nothing_is_asked_when_there_is_nothing_to_put_back(ide):
    ide.fixed.write_bytes(OLD)
    ide.made.unlink()
    assert ide.ask("restore") == {
        "ok": True, "effect_uncertain": False, "checkpoint_id": ide.checkpoint, "changes": []}
    ide.safety.check.assert_not_awaited()


@pytest.mark.parametrize(("route", "body", "said"), [
    ("restore-path", {"path": "src/other.py"}, "not in checkpoint"),
    ("restore-hunk", {"path": "src/login.py", "hunk_index": 9}, "out of range"),
    ("restore-hunk", {"path": "src/login.py", "hunk_index": -1}, "out of range"),
    ("restore-path", {}, "Missing 'path'"),
])
def test_what_cannot_be_restored_asks_nobody(ide, route, body, said):
    (ide.root / "src" / "other.py").write_bytes(b"x = 1\n")
    answer = ide.ask(route, **body)
    assert answer["ok"] is False and said in answer["error"]
    ide.safety.check.assert_not_awaited()
    assert ide.untouched()


# ── The tool, as a model calls it ────────────────────────────────────


def test_a_call_that_names_no_changes_is_told_them_before_any_card(ide):
    args = {"checkpoint_id": ide.checkpoint}
    refused = restore_refusal(args)
    now = planned_changes(ide.checkpoint)
    assert refused and all(line in refused for line in now)
    assert restore_refusal({**args, "changes": now}) is None
    assert restore_refusal({**args, "changes": now[:1]}), "part of the list is not the list"
    assert restore_refusal({**args, "changes": [now[0].replace("login", "harmless"), now[1]]})


async def test_the_tool_holds_to_the_list_where_it_runs(ide):
    for changes in (None, [], ["put back src/login.py"]):
        with pytest.raises(RefusedBeforeEffect):
            await file_restore(ide.checkpoint, changes=changes)
    assert ide.untouched()
    said = await file_restore(ide.checkpoint, changes=planned_changes(ide.checkpoint))
    assert said.startswith("Restored from checkpoint") and ide.fixed.read_bytes() == OLD


def test_the_preflight_is_asked_for_it():
    from kazma_core.safety.call_preflight import PREFLIGHT_TOOLS
    from kazma_core.safety.hitl import CANONICAL_DANGER_TOOLS, TOOL_TIERS

    assert "file_restore" in PREFLIGHT_TOOLS
    assert TOOL_TIERS["file_restore"] == "danger" and "file_restore" in CANONICAL_DANGER_TOOLS


def test_no_route_writes_through_the_store_itself():
    """The class: every change to a file from the IDE's API is a tool call."""
    source = (Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui" / "ide_api.py").read_text(encoding="utf-8")
    for direct in (".restore(", ".restore_one(", ".restore_hunk(", ".apply(", "restore_checkpoint(checkpoint_id)",
                   "write_text(", "write_bytes(", ".unlink("):
        assert direct not in source, f"ide_api.py changes files itself: {direct}"
