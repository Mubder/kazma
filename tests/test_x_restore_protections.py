"""An older copy of X's replies is put in place without undoing what was settled since.

Both ways in are the real ones: a migration import and a universal restore's
step. A backup may hold a reply whose outcome was unknown then; it was found
posted and expired since. And the file in place may be damaged: the refusal
then names it, what to do with it and what that loses.
"""

from __future__ import annotations

import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest
from kazma_core.x_api import governance
from kazma_core.x_api.reply_store import XReplyStore

from tests.test_forget_journal_outlives_restores import KEY, _bundle

NAME = "x_replies.db"
SAM, LEE = "a" * 64, "b" * 64


@pytest.fixture
def install(tmp_path, monkeypatch):
    """An install's data folder, ready to import into."""
    from kazma_core.config_store import reset_config_store
    from kazma_core.migration import importer

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr("kazma_core.paths.data_dir", lambda **_: data)
    monkeypatch.chdir(data)
    (data / ".env").write_text(f"KAZMA_VAULT_KEY={KEY}\n", encoding="utf-8")
    monkeypatch.setenv("KAZMA_VAULT_KEY", KEY)
    monkeypatch.setenv("KAZMA_DB_BACKEND", "sqlite")
    monkeypatch.delenv("KAZMA_DATABASE_URL", raising=False)
    reset_config_store()
    monkeypatch.setattr(importer, "_live_server_detected", lambda: (False, ""))
    yield data
    reset_config_store()


def _claim(store, ident: str) -> None:
    assert store.claim(summon_id=ident, parent_id="5", target_handle="sam", summoner="sam",
                       parent_text="Private question", summon_text="Private mention")


def _copy(store_path: Path, dest: Path) -> Path:
    from kazma_core.db.sqlite_snapshot import snapshot_copy

    snapshot_copy(store_path, dest)
    return dest


def _import(tmp_path, data: Path, older: Path):
    from kazma_core.migration import importer

    bundle = _bundle(tmp_path / f"bundle-{time.time_ns()}.zip", {NAME: older})
    return importer.import_bundle(bundle, target_workspace_root=str(data))


def _row(path: Path, ident: str) -> dict:
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT * FROM x_replies WHERE summon_id = ?", (ident,)).fetchone())


def _expire_everything(store) -> None:
    governance.save_policy(governance.Controls(history_days=30), confirm_history_days=30,
                           expected_revision=governance.load_policy().revision)
    assert store.expire_history(now=time.time() + 31 * 86400)


# ── settled and expired since the backup ──────────────────────────────────


@pytest.mark.parametrize("held", ["unknown", "sending", "draft", "absent"])
def test_an_import_takes_the_final_outcome_of_what_expired_since(tmp_path, install, held):
    store = XReplyStore(install / NAME)
    if held == "absent":
        older = _copy(install / NAME, tmp_path / "older.db")
    _claim(store, "7")
    store.mark_awaiting("7", draft="Private answer", subject_id="")
    if held in ("unknown", "sending"):
        row = store.get("7")
        assert store.claim_approval("7", expected_updated_at=row.updated_at, expected_revision=row.revision)
    if held == "unknown":
        store.mark_publish_failure("7", "the answer was lost", outcome="unknown")
    if held != "absent":
        older = _copy(install / NAME, tmp_path / "older.db")
    store.mark_posted("7", tweet_id="900")
    posted_at = _row(install / NAME, "7")["updated_at"]
    store.suppress(SAM)
    _expire_everything(store)

    report = _import(tmp_path, install, older)
    assert report.ok, report.errors
    row = _row(install / NAME, "7")
    assert (row["status"], row["publish_outcome"], row["tweet_id"]) == ("posted", "confirmed", "900")
    assert row["retired_at"] and row["updated_at"] == posted_at
    assert "Private" not in str(row)
    restored = XReplyStore(install / NAME)
    assert restored.is_suppressed(SAM)
    assert restored.get("7") is None and not restored.release("7")
    # A second import of the same bundle changes nothing.
    assert _import(tmp_path, install, older).ok
    assert _row(install / NAME, "7")["tweet_id"] == "900"


def test_a_post_the_backup_confirmed_stays_one(tmp_path, install):
    """An import by an older version left expired rows as plain skips."""
    store = XReplyStore(install / NAME)
    _claim(store, "7")
    store.mark_posted("7", tweet_id="900")
    older = _copy(install / NAME, tmp_path / "older.db")
    _expire_everything(store)
    with closing(store._connect()) as conn, conn:
        conn.execute("UPDATE x_replies SET status = 'skipped', tweet_id = '', publish_outcome = ''")
    assert _import(tmp_path, install, older).ok
    row = _row(install / NAME, "7")
    assert (row["status"], row["tweet_id"]) == ("posted", "900") and row["retired_at"]


def test_control_an_outcome_nobody_settled_stays_unknown(tmp_path, install):
    store = XReplyStore(install / NAME)
    _claim(store, "7")
    store.mark_publish_failure("7", "the answer was lost", outcome="unknown")
    older = _copy(install / NAME, tmp_path / "older.db")
    _claim(store, "8")
    store.mark_skipped("8", "not for us")
    _expire_everything(store)
    assert _import(tmp_path, install, older).ok
    kept = _row(install / NAME, "7")
    assert kept["status"] == "outcome_unknown" and kept["parent_text"] == "Private question"
    assert _row(install / NAME, "8")["retired_at"]


def test_an_opt_out_still_in_the_log_beside_the_file_survives(tmp_path, install, monkeypatch):
    """A process that died leaves its last writes in the -wal file."""
    from kazma_core.memory import backup

    older = _copy(XReplyStore(tmp_path / "other.db")._path, tmp_path / "older.db")
    with closing(XReplyStore(tmp_path / "died.db")._connect()) as conn:
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        conn.execute("INSERT INTO x_reply_opt_outs VALUES ('default', ?, 1)", (SAM,))
        conn.commit()
        for suffix in ("", "-wal"):
            shutil.copy2(tmp_path / f"died.db{suffix}", install / (NAME + suffix))
    assert (install / f"{NAME}-wal").stat().st_size
    # The safety copy reads the file without folding the log into it, as it
    # does while another process holds the file open.
    copy = backup._backup_one
    monkeypatch.setattr(backup, "_backup_one", lambda src, dest: (
        bool(shutil.copy2(src, dest)) if Path(src) == install / NAME else copy(src, dest)))
    assert _import(tmp_path, install, older).ok
    assert XReplyStore(install / NAME).is_suppressed(SAM)


# ── an opt-out lifted or asked since, both ways ───────────────────────────


def _lift(store, why="misread") -> None:
    assert store.lift_opt_out(SAM, seen_at=store.opt_outs({SAM})[SAM]["at"], actor="ops", why=why)


def test_a_lifted_opt_out_does_not_come_back_with_an_older_copy(tmp_path, install):
    store = XReplyStore(install / NAME)
    store.suppress(SAM, mention_id="7")
    store.suppress(LEE, mention_id="8")
    older = _copy(install / NAME, tmp_path / "older.db")
    _lift(store)
    assert _import(tmp_path, install, older).ok
    restored = XReplyStore(install / NAME)
    assert not restored.is_suppressed(SAM) and restored.is_suppressed(LEE)
    found = restored.opt_outs({SAM})[SAM]
    assert (found["state"], found["actor"], found["why"]) == ("lifted", "ops", "misread")
    # The mention that was judged is read again after a restore: still judged.
    assert not restored.suppress(SAM, mention_id="7") and not restored.is_suppressed(SAM)
    assert restored.suppress(SAM, mention_id="9") and restored.is_suppressed(SAM)


def test_an_opt_out_asked_again_since_the_copy_is_not_lost(tmp_path, install):
    store = XReplyStore(install / NAME)
    store.suppress(SAM, mention_id="7")
    _lift(store)
    older = _copy(install / NAME, tmp_path / "older.db")  # it says: lifted
    store.suppress(SAM, mention_id="9")
    assert _import(tmp_path, install, older).ok
    assert XReplyStore(install / NAME).is_suppressed(SAM)


def test_a_copy_where_it_was_lifted_later_keeps_that(tmp_path, install):
    """The bundle can be the newer side: another install went on with the work."""
    store = XReplyStore(install / NAME)
    store.suppress(SAM, mention_id="7")
    other = _copy(install / NAME, tmp_path / "other.db")
    _lift(XReplyStore(other), why="asked_again")
    assert _import(tmp_path, install, other).ok
    restored = XReplyStore(install / NAME)
    assert not restored.is_suppressed(SAM) and restored.opt_outs({SAM})[SAM]["why"] == "asked_again"


def test_a_universal_restore_decides_the_same(tmp_path, install):
    from kazma_core.backup.restore import _keep_newer_copies

    store = XReplyStore(install / NAME)
    store.suppress(SAM, mention_id="7")
    staged = tmp_path / "staged"
    staged.mkdir()
    _copy(install / NAME, staged / NAME)
    _lift(store)
    store.suppress(LEE, mention_id="8")
    assert _keep_newer_copies(staged)[1]
    restored = XReplyStore(staged / NAME)
    assert not restored.is_suppressed(SAM) and restored.is_suppressed(LEE)
    assert _keep_newer_copies(staged)[2] == "this install holds nothing newer than the backup"


# ── a damaged file in place ───────────────────────────────────────────────


def _damage(path: Path, how: str) -> None:
    if how == "not a database":
        path.write_bytes(b"x" * 8192)
        return
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size = conn.execute("PRAGMA page_size").fetchone()[0]
        page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'x_reply_opt_outs'").fetchone()[0]
    with path.open("r+b") as file:
        file.seek((page - 1) * size)
        file.write(b"\xff" * size)


def _says_the_way_on(text: str, path: Path) -> None:
    assert str(path) in text
    for words in ("damaged", "Move that file aside and run this again", "who asked for X replies to stop",
                  "تالف", "انقل الملف إلى مكان آخر", "من طلبوا إيقاف ردود إكس"):
        assert words in text, text


@pytest.mark.parametrize("how", ["not a database", "one page"])
def test_a_damaged_file_is_named_with_what_to_do_and_what_that_loses(tmp_path, install, how):
    other = XReplyStore(tmp_path / "other.db")
    other.suppress(LEE)
    older = _copy(other._path, tmp_path / "older.db")
    XReplyStore(install / NAME).suppress(SAM)
    _damage(install / NAME, how)
    before = (install / NAME).read_bytes()

    report = _import(tmp_path, install, older)
    assert not report.ok and (install / NAME).read_bytes() == before
    _says_the_way_on("\n".join(report.errors), install / NAME)
    assert "Free disk space" not in "\n".join(report.errors)

    # Doing what it says lets the import through.
    (install / NAME).rename(tmp_path / "aside.db")
    report = _import(tmp_path, install, older)
    assert report.ok, report.errors
    restored = XReplyStore(install / NAME)
    assert restored.is_suppressed(LEE) and not restored.is_suppressed(SAM)


@pytest.mark.parametrize("how", ["not a database", "one page"])
def test_a_restore_says_the_same_and_goes_on_without_the_file(tmp_path, install, how):
    from kazma_core.backup.restore import _keep_newer_copies

    XReplyStore(install / NAME).suppress(SAM)
    _damage(install / NAME, how)
    staged = tmp_path / "staged"
    staged.mkdir()
    step, ok, detail = _keep_newer_copies(staged)
    assert not ok
    _says_the_way_on(detail, install / NAME)
    (install / NAME).rename(tmp_path / "aside.db")
    assert _keep_newer_copies(staged)[1]


def test_a_row_kazma_never_writes_is_no_dead_end_either(tmp_path, install):
    from kazma_core.backup.restore import _keep_newer_copies

    with closing(XReplyStore(install / NAME)._connect()) as conn, conn:
        conn.execute("INSERT INTO x_reply_opt_outs VALUES ('default', 'not a key', 1)")
    staged = tmp_path / "staged"
    staged.mkdir()
    _, ok, detail = _keep_newer_copies(staged)
    assert not ok
    _says_the_way_on(detail, install / NAME)


def test_a_damaged_forget_journal_says_what_moving_it_loses(tmp_path, install):
    from kazma_core.backup.restore import _keep_newer_copies

    staged = tmp_path / "staged"
    staged.mkdir()
    journal = "memory_forget_journal.db"
    (install / journal).write_bytes(b"x" * 8192)
    (staged / journal).write_bytes(b"")
    _, ok, detail = _keep_newer_copies(staged)
    assert not ok and str(install / journal) in detail
    assert "the forgets made here since that copy" in detail and "ما طلبت نسيانه" in detail


def test_control_a_full_disk_is_not_called_damage(tmp_path, install, monkeypatch):
    from kazma_core.memory import backup

    older = _copy(XReplyStore(tmp_path / "other.db")._path, tmp_path / "older.db")
    XReplyStore(install / NAME).suppress(SAM)
    monkeypatch.setattr(backup, "_backup_one", lambda *_a: False)
    report = _import(tmp_path, install, older)
    text = "\n".join(report.errors)
    assert not report.ok and "Free disk space" in text and "damaged" not in text
    assert XReplyStore(install / NAME).is_suppressed(SAM)


def test_control_a_damaged_bundle_does_not_blame_the_file_in_place(tmp_path, install):
    from kazma_core.backup.newer_kept import keep_newer

    XReplyStore(install / NAME).suppress(SAM)
    staged = tmp_path / "staged.db"
    staged.write_bytes(b"x" * 8192)
    with pytest.raises(sqlite3.DatabaseError):  # its own error, not the advice
        keep_newer(NAME, staged, install / NAME)
