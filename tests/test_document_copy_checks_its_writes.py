"""A copy checks what it wrote, inside its real loop (recheck 9, copy limit).

``backup.copy_object`` hashed the bytes it read and ignored what each write
answered. A stream that took half a block and answered the short count
without raising published a truncated original as intact: the digest was
the input's. The failure matrix's control of a copy cut short replaced the
copier with one of its own and never reached this loop.

Now a short write raises, and the finished copy must hold exactly the bytes
read before it is renamed into place; nothing stands at the file's name or
under a temporary name after a failure. Each case wraps the real stream the
real ``copy_object`` writes to (Astra's ``test_copy_fault``) over a copy of
several blocks, cut at the second; the short-count and lying-count cases
fail on e5aa39188.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from kazma_core.documents import backup

_BLOCK = backup._COPY_CHUNK


class _Wrapped:
    """The real file a copy writes, with its second write broken by *mode*."""

    def __init__(self, real, mode: str) -> None:
        self.real = real
        self.mode = mode
        self.writes = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.real.close()
        return False

    def __getattr__(self, name):
        return getattr(self.real, name)

    def write(self, block: bytes) -> int:
        self.writes += 1
        if self.writes != 2 or self.mode == "whole":
            return self.real.write(block)
        half = self.real.write(block[: len(block) // 2])
        if self.mode == "raise_part_way":
            raise OSError("injected: the device went away part way")
        if self.mode == "short_count":
            return half
        return len(block)  # lying_count: says it took the whole block


@pytest.fixture
def copy_case(tmp_path):
    data = bytes(range(256)) * (3 * _BLOCK // 256)  # three blocks
    sha = hashlib.sha256(data).hexdigest()
    rel = f"originals/sha256/{sha[:2]}/{sha[2:4]}/{sha}"
    src = tmp_path / "src"
    src.write_bytes(data)
    return data, sha, rel, src, tmp_path / "copy" / rel


def _wrap(monkeypatch, mode: str) -> list[_Wrapped]:
    opened: list[_Wrapped] = []
    real_open = Path.open

    def opening(path, *args, **kwargs):
        handle = real_open(path, *args, **kwargs)
        if path.name.endswith(".copying"):
            opened.append(_Wrapped(handle, mode))
            return opened[-1]
        return handle

    monkeypatch.setattr(Path, "open", opening)
    return opened


@pytest.mark.parametrize("mode", ["raise_part_way", "short_count", "lying_count"])
def test_a_copy_cut_short_in_its_loop_is_never_published(copy_case, monkeypatch, mode):
    _data, _sha, rel, src, dst = copy_case
    opened = _wrap(monkeypatch, mode)
    with pytest.raises(OSError):
        backup.copy_object(src, dst, rel, keep_damaged=False)
    assert opened and opened[0].writes >= 2, "the fault never reached the real copy loop"
    assert not dst.exists(), "a copy cut short stands at the file's name"
    assert not list(dst.parent.iterdir()), "a copy cut short was left under a temporary name"


def test_control_an_unbroken_stream_copies_whole(copy_case, monkeypatch):
    data, sha, rel, src, dst = copy_case
    opened = _wrap(monkeypatch, "whole")
    assert backup.copy_object(src, dst, rel, keep_damaged=False) == (sha, True)
    assert opened and opened[0].writes == 3
    assert dst.read_bytes() == data
