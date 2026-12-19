"""A full report store points to the cleanup that really frees it.

Settled research reports past their share refuse new research. The refusal
told the owner to "remove settled reports on the Research page", but the
page's Delete removes a session's history row and keeps its report folder,
which is what the allowance measures: following the instruction freed
nothing. The refusal now names the reports folder that holds the space and
says that deleting its report folders frees it; the next admission measures
again and lets research start. A report store too large to measure says so,
with the same folder, instead of a storage fault.
"""
from __future__ import annotations

import shutil

import pytest

from kazma_core import config_store
from kazma_core.tools import research_session as sessions
from kazma_core.web_acquire import artifact_storage
from kazma_core.web_acquire.result import AcquisitionError


@pytest.fixture
def store(tmp_path, monkeypatch):
    settings = config_store.ConfigStore(str(tmp_path / "settings.db"))
    monkeypatch.setattr(config_store, "get_config_store", lambda: settings)
    monkeypatch.setattr(sessions, "_db_path", lambda: tmp_path / "sessions.db")
    yield settings
    settings.close()


def _report(root, name, size=64):
    folder = root / "research" / "reports" / name
    folder.mkdir(parents=True)
    (folder / "report.md").write_text("x" * size, encoding="utf-8")
    return folder


@pytest.mark.asyncio
async def test_the_refusal_names_the_folder_whose_cleanup_frees_the_space(store, tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    old = _report(root, "old-run")
    monkeypatch.setattr(artifact_storage, "_LIMIT",
                        artifact_storage._ACTIVE_RUNS * artifact_storage._RESERVATION + 16)
    with pytest.raises(AcquisitionError) as refused:
        await artifact_storage.admit(root)
    message = str(refused.value)
    assert "Research page" not in message.replace("deleting a session on the Research page keeps its report files", "")
    assert str(root / "research" / "reports") in message and "Delete the report folders" in message
    # The action named frees the space: the next admission measures again.
    shutil.rmtree(old)
    await artifact_storage.admit(root)


@pytest.mark.asyncio
async def test_negative_control_deleting_the_session_row_frees_nothing(store, tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    _report(root, "old-run")
    monkeypatch.setattr(artifact_storage, "_LIMIT",
                        artifact_storage._ACTIVE_RUNS * artifact_storage._RESERVATION + 16)
    session = sessions.create_session("old run")
    sessions.update_session(session.id, status="done", report_path="research/reports/old-run/report.md")
    assert sessions.delete_session(session.id)
    with pytest.raises(AcquisitionError):
        await artifact_storage.admit(root)


@pytest.mark.asyncio
async def test_a_store_too_large_to_measure_says_where_to_clean(store, tmp_path):
    root = tmp_path / "workspace"
    for n in range(257):
        (root / "research" / "reports" / f"run-{n:03d}").mkdir(parents=True)
    with pytest.raises(AcquisitionError) as refused:
        await artifact_storage.admit(root)
    message = str(refused.value)
    assert "more than 256 report folders" in message and str(root / "research" / "reports") in message
