"""``kazma update`` says when the owner's local edits could not be put back (FA-101).

The 2026-11 functional audit (offline hunt): a checkout with an uncommitted
edit to a line the update also changes. The update stashed the edit, reset
to ``origin/main``, popped the stash -- which conflicted -- and reported
success, with ``<<<<<<< Updated upstream`` in ``kazma.yaml`` for the next
boot to read and the edits in a stash nobody was told about. The pop's
answer was dropped, and the postflight checked HEAD and the CLI import only.

Real git, a real origin; the server hold and the package reinstall stubbed.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from kazma_cli import update


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    """A clone one commit behind its origin, with a conflicting local edit."""
    # A local bundle exercises clone and fetch without a shell or transport.
    origin = tmp_path / "origin.bundle"
    seed = tmp_path / "seed"
    clone = tmp_path / "clone"
    _git(tmp_path, "init", "-b", "main", str(seed))
    for repo in (seed,):
        _git(repo, "config", "user.email", "t@example.test")
        _git(repo, "config", "user.name", "t")
    (seed / "kazma.yaml").write_text("agent:\n  language: en\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "one")
    _git(seed, "bundle", "create", str(origin), "HEAD", "main")
    _git(tmp_path, "clone", str(origin), str(clone))
    _git(clone, "config", "user.email", "t@example.test")
    _git(clone, "config", "user.name", "t")
    (seed / "kazma.yaml").write_text("agent:\n  language: fr\n", encoding="utf-8")
    _git(seed, "commit", "-am", "two")
    _git(seed, "bundle", "create", str(origin), "HEAD", "main")
    (clone / "kazma.yaml").write_text("agent:\n  language: ar\n", encoding="utf-8")  # the owner's edit

    monkeypatch.setattr(update, "_bring_along", lambda: True)
    monkeypatch.setattr(update, "_find_git_root", lambda: clone)
    # This throwaway checkout has no launchers in the host Python environment.
    monkeypatch.setattr(update, "_launchers_in_use", lambda: [])
    monkeypatch.setattr(update, "_origin_is_trusted", lambda cwd: (True, "github.com/kazmaai/kazma"))
    monkeypatch.setattr(update, "_preflight_git", lambda cwd, **kw: (True, "main"))
    for name in ("_write_update_state", "_clear_update_state"):
        monkeypatch.setattr(update, name, lambda *a, **k: None)
    monkeypatch.setattr(update, "_read_update_state", lambda cwd: {})

    class _Hold:
        held = False

        def __init__(self, command):
            pass

        def preview(self):
            return True, ""

        def stop_for_update(self):
            return True

        def resume_after_update(self, ok):
            return True

    monkeypatch.setattr(update, "_ServerHold", _Hold)
    monkeypatch.setattr(update, "_reinstall_after_reset", lambda cwd, from_commit, stash_oid: True)
    return clone


def test_a_conflicting_stash_pop_is_not_reported_as_success(checkout):
    outcome = update.do_git_update()
    assert outcome == update.EDITS_NOT_RESTORED
    text = (checkout / "kazma.yaml").read_text(encoding="utf-8")
    assert "<<<<<<<" not in text and "language: fr" in text  # the updated code, clean
    assert update._STASH_MSG_PREFIX in _git(checkout, "stash", "list")  # the edit is kept


def test_the_cli_ends_with_its_own_status(checkout, monkeypatch, capsys):
    """Not "Update complete!": the edits are in the stash, exit status 3."""
    monkeypatch.setattr(update, "_fresh_version_report", lambda cwd: ("0.0", "abc"))
    monkeypatch.setattr(update, "check_git_behind", lambda: (1, []))
    monkeypatch.setattr(update, "_refuse_or_note", lambda command: "")
    with pytest.raises(SystemExit) as stop:
        update._run_git_check_and_update("0.0", False, False, True)
    assert stop.value.code == 3
    out = capsys.readouterr().out
    assert "NOT reapplied" in out and "Update complete" not in out


def test_the_postflight_refuses_a_tree_in_a_conflict(checkout):
    """The old pop left the tree in a conflict; the postflight now says so."""
    _git(checkout, "stash", "push", "-m", "edit")
    _git(checkout, "fetch", "origin")
    _git(checkout, "reset", "--hard", "origin/main")
    subprocess.run(["git", "stash", "pop"], cwd=checkout, capture_output=True)
    assert "<<<<<<<" in (checkout / "kazma.yaml").read_text(encoding="utf-8")
    assert update._unmerged_paths(str(checkout)) == ["kazma.yaml"]
    assert update._postflight_ok(str(checkout)) is False


def test_the_old_flow_reported_success(checkout, monkeypatch):
    """Negative control: with the pop's answer dropped, as before, the
    update said it worked over the conflict."""
    real = update._restore_stash

    def old_restore(cwd, stash_message=None):
        cmd = ["git", "stash", "pop"]
        subprocess.run(cmd, cwd=cwd, capture_output=True)
        return True  # the answer was never read

    monkeypatch.setattr(update, "_restore_stash", old_restore)
    assert update.do_git_update() is True
    assert "<<<<<<<" in (checkout / "kazma.yaml").read_text(encoding="utf-8")
    assert real is not old_restore


@pytest.fixture
def local_repo(tmp_path, monkeypatch):
    tmp_path = tmp_path / "repo"
    tmp_path.mkdir()
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.test")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "kazma.yaml").write_text("original", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "original")
    monkeypatch.setattr(update, "_write_update_state", lambda *a, **k: None)
    monkeypatch.setattr(update, "_clear_update_state", lambda *a, **k: None)
    return tmp_path


def _local_edits(repo):
    _git(repo, "reset", "--hard", "HEAD")
    (repo / "other").write_text("new", encoding="utf-8")
    _git(repo, "add", "other")
    _git(repo, "commit", "-m", "unrelated update")
    new = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "reset", "--hard", "HEAD~1")
    old = _git(repo, "rev-parse", "HEAD").strip()
    config = repo / "kazma.yaml"
    config.write_text("stale", encoding="utf-8")
    _git(repo, "stash", "push", "-m", "kazma-update-1700000000-deadbeef")
    stale = _git(repo, "rev-parse", "refs/stash").strip()
    config.write_text("mine", encoding="utf-8")
    _git(repo, "add", "kazma.yaml")
    config.write_text("more edits", encoding="utf-8")
    (repo / "notes.txt").write_text("local", encoding="utf-8")
    return old, new, stale


def test_rollback_restores_only_this_updates_edits(local_repo):
    old, new, stale = _local_edits(local_repo)
    cwd = str(local_repo)
    saved = update._stash_local_changes(cwd)
    _git(local_repo, "reset", "--hard", new)
    assert update._restore_stash(cwd, saved)
    update._roll_back_checkout(cwd, old, saved)
    assert _git(local_repo, "rev-parse", "HEAD").strip() == old
    assert (local_repo / "kazma.yaml").read_text() == "more edits"
    assert _git(local_repo, "show", ":kazma.yaml") == "mine"
    assert (local_repo / "notes.txt").read_text() == "local"
    assert stale in _git(local_repo, "stash", "list", "--format=%H")


def test_locked_rollback_reports_actual_head_and_recovery(local_repo, monkeypatch, capsys):
    old, new, _ = _local_edits(local_repo)
    cwd = str(local_repo)
    saved = update._stash_local_changes(cwd)
    oid = _git(local_repo, "rev-parse", "refs/stash").strip()
    _git(local_repo, "reset", "--hard", new)
    assert update._restore_stash(cwd, saved)
    monkeypatch.setattr(update, "_reinstall_via_subprocess", lambda cwd: False)
    (local_repo / ".git" / "index.lock").touch()
    assert not update._reinstall_after_reset(cwd, old, saved)
    assert _git(local_repo, "rev-parse", "HEAD").strip() == new
    out = capsys.readouterr().out
    assert "checkout is back" not in out
    assert new in out and f"git reset --hard {old}" in out and "تعذّر" in out
    assert oid in out and oid in _git(local_repo, "stash", "list", "--format=%H")


def test_refused_hold_and_completed_update_keep_the_right_edits(checkout, monkeypatch):
    config = checkout / "kazma.yaml"
    _git(checkout, "stash", "push", "-m", "kazma-update-older")
    stale = _git(checkout, "rev-parse", "refs/stash").strip()
    note = checkout / "notes.txt"
    note.write_text("mine", encoding="utf-8")
    old = _git(checkout, "rev-parse", "HEAD")
    monkeypatch.setattr(update._ServerHold, "stop_for_update", lambda self: False)
    assert update.do_git_update() is False
    assert _git(checkout, "rev-parse", "HEAD") == old
    assert "language: en" in config.read_text()
    assert note.read_text() == "mine"
    assert stale in _git(checkout, "stash", "list", "--format=%H")

    before = _git(checkout, "stash", "list", "--format=%H")
    monkeypatch.setattr(update._ServerHold, "stop_for_update", lambda self: True)

    def resumed(self, ok):
        assert ok and _git(checkout, "stash", "list", "--format=%H") != before
        return True

    monkeypatch.setattr(update._ServerHold, "resume_after_update", resumed)
    assert update.do_git_update() is True
    assert _git(checkout, "stash", "list", "--format=%H") == before
    assert note.read_text() == "mine"


def test_failed_reinstall_returns_tracked_edits_without_an_older_stash(local_repo, monkeypatch):
    cwd = str(local_repo)
    config = local_repo / "kazma.yaml"
    old = _git(local_repo, "rev-parse", "HEAD").strip()
    (local_repo / "other").write_text("update", encoding="utf-8")
    _git(local_repo, "add", "other")
    _git(local_repo, "commit", "-m", "new")
    new = _git(local_repo, "rev-parse", "HEAD").strip()
    _git(local_repo, "reset", "--hard", old)
    config.write_text("mine", encoding="utf-8")
    oid = update._stash_local_changes(cwd)
    _git(local_repo, "reset", "--hard", new)
    assert update._restore_stash(cwd, oid)
    monkeypatch.setattr(update, "_reinstall_via_subprocess", lambda cwd: False)
    assert not update._reinstall_after_reset(cwd, old, oid)
    assert config.read_text() == "mine"
    assert _git(local_repo, "rev-parse", "HEAD").strip() == old
