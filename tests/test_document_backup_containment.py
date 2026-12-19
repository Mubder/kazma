"""All copies and scratch operations must stay within their respective roots."""
from __future__ import annotations

import os

import pytest
from kazma_core.documents import backup
from kazma_core.migration import bundle


def _link(link, target):
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("side", ["source", "destination", "neither"])
def test_copy_checks_both_roots_at_use(tmp_path, side):
    source, dest, other = tmp_path / "source", tmp_path / "destination", tmp_path / "outside"
    other.mkdir()
    (other / "data").write_bytes(b"independent")
    for root in (source, dest):
        root.mkdir()
        if root.name == side:
            _link(root / "part", other)
        else:
            (root / "part").mkdir()
    rel = "part/data"
    if side != "source":
        (source / rel).write_bytes(b"copy")
    if side == "neither":
        backup.copy_object(source / rel, dest / rel, rel, roots=(source, dest))
        assert (dest / rel).read_bytes() == b"copy"
    else:
        with pytest.raises(OSError):
            backup.copy_object(source / rel, dest / rel, rel, roots=(source, dest))
        assert not list(dest.rglob("*.copying"))
    assert (other / "data").read_bytes() == b"independent"


@pytest.mark.parametrize("name", ["../outside", "/absolute", "C:/outside", r"..\outside", "nested/../file"])
def test_copy_rejects_nonportable_inventory_before_creating_directories(tmp_path, name):
    src, dst = tmp_path / "source", tmp_path / "destination"
    with pytest.raises(OSError):
        backup.copy_object(src / name, dst / name, name, roots=(src, dst))
    assert not dst.exists()
    assert backup.check_held_files(src, {name: "0" * 64}, [])["problems"] == ["unsafe_inventory_path"]


def test_cleanup_and_migration_leave_a_redirected_folder_untouched(tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    marker = other / bundle.IN_USE_MARKER
    marker.write_bytes(b"independent")
    linked = tmp_path / ".document-pg-123-abcdefabcdef.partial"
    _link(linked, other)
    with pytest.raises(OSError):
        bundle.mark_working_folder(linked)
    bundle.release_working_folder(linked)
    backup.discard_partial(linked, "test")
    assert marker.read_bytes() == b"independent" and linked.is_dir()
    own = tmp_path / "own"
    backup.begin_partial(own)
    try:
        with pytest.raises(OSError):
            backup.finish_partial(own, other / "final")
    finally:
        backup.discard_partial(own, "test")
    assert not (other / "final").exists()
