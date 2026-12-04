"""A test that resolves the project root from a bare folder does not leave
that folder as the root for the tests after it.

``kazma_core.paths.get_project_root`` caches its first answer for the
process. ``test_git_tree_writes.py``'s fixture moves into a temporary
repository with no ``pyproject.toml``; the cached root then pointed there and
two later tests in the same batch read ``pyproject.toml`` from it (the
pre-push of 2026-12-04). ``tests/conftest.py``'s ``_project_root_cache_undone``
puts the cached root back after every test.

The two tests are a pair and run in this order (pytest keeps a file's order):
the first leaves the cache as the leak did, without restoring it itself; the
second fails unless the conftest fixture undid it (the negative control: with
the fixture removed, the second test fails).
"""

from __future__ import annotations

from kazma_core import paths


def test_a_test_in_a_bare_folder_caches_that_folder(tmp_path, monkeypatch):
    bare = tmp_path / "kazma"
    bare.mkdir()
    paths._project_root = None  # not monkeypatched: the leak is left as it was
    monkeypatch.chdir(bare)
    assert paths.get_project_root() == bare


def test_the_next_test_reads_the_repository_root():
    assert (paths.get_project_root() / "pyproject.toml").is_file()
