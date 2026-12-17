"""A web PDF's private copy is removed whatever happens while it is staged.

The copy's folder was made, and the bytes written, in a thread before the
reader took ownership of it: a full disk or a cancellation during the write
(the read's deadline) left the folder behind, and a later removal that
failed said nothing.
"""
from __future__ import annotations

import asyncio
import errno
import logging
import tempfile
import threading
from pathlib import Path

import pytest
from kazma_core.web_acquire import pdf_source
from kazma_core.web_acquire.result import AcquisitionError

_BODY = b"%PDF-1.7\n" + b"0" * 4096


@pytest.fixture
def temp_root(tmp_path, monkeypatch):
    root = tmp_path / "tmp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def _left(root: Path) -> list[Path]:
    return sorted(root.glob("kazma-web-pdf-*"))


@pytest.mark.asyncio
async def test_a_write_that_fails_leaves_no_copy(temp_root, monkeypatch):
    def full_disk(self, data):
        with open(self, "wb") as handle:
            handle.write(data[:100])
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full_disk)
    with pytest.raises(AcquisitionError) as refused:
        await pdf_source.read_pdf_text(_BODY, max_chars=1000)
    assert refused.value.code == "storage_error"
    assert _left(temp_root) == []


@pytest.mark.asyncio
async def test_a_read_cancelled_during_the_write_leaves_no_copy(temp_root, monkeypatch):
    writing, release = threading.Event(), threading.Event()
    real = Path.write_bytes

    def slow(self, data):
        writing.set()
        release.wait(5)
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", slow)
    read = asyncio.create_task(pdf_source.read_pdf_text(_BODY, max_chars=1000))
    assert await asyncio.to_thread(writing.wait, 5)
    read.cancel()
    await asyncio.sleep(0.05)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await read
    for _ in range(50):  # a writer left running would finish after the cancel
        await asyncio.sleep(0.02)
    assert _left(temp_root) == []


@pytest.mark.asyncio
async def test_a_read_cancelled_while_its_folder_is_made_leaves_no_folder(temp_root, monkeypatch):
    """The folder is made in a thread: a cancellation that arrives first is
    acknowledged once the thread ends, and the folder it made goes too."""
    making, release = threading.Event(), threading.Event()
    real, made = tempfile.mkdtemp, []

    def slow(*a, **k):
        making.set()
        release.wait(5)
        made.append(Path(real(*a, **k)))
        return str(made[-1])

    monkeypatch.setattr(tempfile, "mkdtemp", slow)
    read = asyncio.create_task(pdf_source.read_pdf_text(_BODY, max_chars=1000))
    assert await asyncio.to_thread(making.wait, 5)
    read.cancel()  # the read waits on the thread now: the cancel is taken at once
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await read
    assert made and made[0].parent == temp_root  # the control: the folder was made, after the cancel
    assert _left(temp_root) == []


@pytest.mark.asyncio
async def test_a_copy_that_cannot_be_removed_is_said(temp_root, monkeypatch, caplog):
    import shutil

    from kazma_core.documents import service as documents_service

    class _Service:
        async def parse_transient(self, *a, **k):
            raise OSError("worker gone")

    monkeypatch.setattr(documents_service, "DocumentService", _Service)

    def stuck(path, *a, **k):
        raise PermissionError(errno.EACCES, "in use", str(path))

    monkeypatch.setattr(shutil, "rmtree", stuck)
    with caplog.at_level(logging.WARNING, logger="kazma_core.web_acquire.pdf_source"):
        with pytest.raises(AcquisitionError):
            await pdf_source.read_pdf_text(_BODY, max_chars=1000)
    assert any("not removed" in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
async def test_a_copy_left_by_an_earlier_process_is_swept(temp_root, monkeypatch):
    import os
    import time

    old = temp_root / "kazma-web-pdf-left"
    old.mkdir()
    (old / "source.pdf").write_bytes(b"%PDF-")
    past = time.time() - 2 * pdf_source._STALE_COPY_S
    os.utime(old, (past, past))
    fresh = temp_root / "kazma-web-pdf-fresh"
    fresh.mkdir()  # another read in flight: never touched

    def full_disk(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", full_disk)
    with pytest.raises(AcquisitionError):
        await pdf_source.read_pdf_text(_BODY, max_chars=1000)
    assert not old.exists() and fresh.exists()
