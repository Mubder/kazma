"""Every plain copy that leaves the machine asks one rule first (decision N10).

Once an install enforces Spaces and holds a second account, its data holds
other people's spaces, and only restic's encrypted copy leaves the machine.
The universal backup's zip or rclone folder and the Postgres WAL archive's
segments and weekly base backups are plain copies: each path asks
``universal._plain_copy_refused`` before anything is sent.

And "is a plain copy configured" -- the Spaces switch-on check's
``encrypted_copy`` -- has one answer, ``universal.plain_copy_configured``,
which counts the WAL archive's copy too: it goes to the native provider
whatever ``backups.offsite.enabled`` says.

Controls: a WAL push with the refusal taken out sends a segment with two
accounts; the rule of before answers "no plain copy" for a provider set with
the universal copy off.

Gate: every function in product code that uploads to a provider or runs
rclone's copy asks ``_plain_copy_refused`` first, or is declared.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from kazma_core.config_store import get_config_store
from kazma_core.spaces import identity, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

ROOT = Path(__file__).resolve().parents[1]
SEGMENT = "000000010000000000000001"
_OFFSITE_KEYS = ("backups.offsite.provider", "backups.offsite.enabled", "backups.offsite.rclone_remote")


class _Provider:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def upload_file(self, local, remote):
        self.sent.append(remote)
        return {"ok": True}


@pytest.fixture
def archive(tmp_path) -> Path:
    folder = tmp_path / "wal"
    folder.mkdir()
    (folder / SEGMENT).write_text("x", encoding="utf-8")
    return folder


@pytest.fixture
def offsite():
    store = get_config_store()
    yield store
    for key in _OFFSITE_KEYS:
        store.delete(key)
    store.delete("backups.pg.wal_offsite_pushed")
    store.delete(identity.REGISTRY_KEY)


def _second_person(monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    people.create_person("copy-person", "a-long-enough-password", by=OWNER_ACCOUNT_ID)


def test_one_account_the_wal_copy_goes_as_before(archive, tmp_path, offsite) -> None:
    from kazma_core.backup import wal_archive

    provider = _Provider()
    result = wal_archive._push_offsite(archive, root=tmp_path / "none", provider=provider, pushed=set())
    assert result["ok"] is True and provider.sent == [f"pgwal-{SEGMENT}"]


def test_with_a_second_person_the_wal_copy_is_refused(archive, tmp_path, offsite, monkeypatch) -> None:
    from kazma_core.backup import wal_archive

    _second_person(monkeypatch)
    provider = _Provider()
    result = wal_archive._push_offsite(archive, root=tmp_path / "none", provider=provider, pushed=set())
    assert result["refused"] == "plain_copy" and result["ok"] is False
    assert provider.sent == []


def test_control_the_wal_push_without_the_refusal_sends_a_segment(
    archive, tmp_path, offsite, monkeypatch
) -> None:
    from kazma_core.backup import universal, wal_archive

    _second_person(monkeypatch)
    monkeypatch.setattr(universal, "_plain_copy_refused", lambda: "")
    provider = _Provider()
    wal_archive._push_offsite(archive, root=tmp_path / "none", provider=provider, pushed=set())
    assert provider.sent == [f"pgwal-{SEGMENT}"]


@pytest.mark.parametrize("provider, enabled, remote, expected", [
    ("", None, "", False),
    ("", True, "", False),           # switched on with nowhere to go: nothing leaves
    ("webdav", None, "", True),
    ("webdav", False, "", True),     # the WAL archive's copy goes whatever `enabled` says
    ("", True, "gdrive:kazma", True),
    ("", False, "gdrive:kazma", False),
])
def test_one_answer_counts_the_wal_archives_copy(offsite, provider, enabled, remote, expected) -> None:
    from kazma_core.backup.universal import plain_copy_configured

    for key, value in zip(_OFFSITE_KEYS, (provider, enabled, remote)):
        if value is None or value == "":
            offsite.delete(key)
        else:
            offsite.set(key, value, category="backups")
    assert plain_copy_configured() is expected


def test_control_the_rule_of_before_missed_the_wal_copy(offsite) -> None:
    offsite.set("backups.offsite.provider", "webdav", category="backups")
    offsite.set("backups.offsite.enabled", False, category="backups")
    enabled = offsite.get("backups.offsite.enabled")
    before = bool(enabled) if enabled is not None else True
    assert before is False  # "no plain copy", while every segment went out


def _shipped_offsite(store) -> None:
    """What ``kazma.yaml`` ships for the offsite copy, stored as a fresh
    install holds it: the switch on, no provider, no remote."""
    import yaml

    shipped = yaml.safe_load((ROOT / "kazma.yaml").read_text(encoding="utf-8"))["backups"]["offsite"]
    assert shipped.get("enabled") is True and not shipped.get("rclone_remote") and not shipped.get("provider")
    for key in _OFFSITE_KEYS:
        store.delete(key)
    store.set("backups.offsite.enabled", shipped["enabled"], category="backups")
    store.set("backups.offsite.rclone_remote", shipped["rclone_remote"], category="backups")


@pytest.mark.real_preconditions
def test_a_fresh_install_sends_no_plain_copy_and_says_so(offsite, tmp_path) -> None:
    """The shipped settings: the universal backup sends nothing, so the
    switch-on check holds and the cloud profile says every copy stays
    (it said "a backup copy leaves this machine (offsite)", 2026-12-02)."""
    from kazma_core.backup import universal
    from kazma_core.security import cloud_profile
    from kazma_core.spaces import preconditions

    _shipped_offsite(offsite)
    assert universal._offsite_sync(tmp_path).get("skipped") == "no offsite provider configured"
    assert universal._offsite_config()["enabled"] is False  # the backup's progress line
    assert universal.plain_copy_configured() is False
    assert {f.id: f.ok for f in preconditions.check()}["encrypted_copy"] is True
    assert "offsite" not in cloud_profile._backups()[1]


def test_control_the_rule_of_before_read_the_switch_alone(offsite) -> None:
    """The rule of before, on the shipped settings: "a plain copy is set to
    leave the machine" -- the switch-on refused on every fresh install."""
    _shipped_offsite(offsite)
    provider = str(offsite.get("backups.offsite.provider") or "").strip()
    remote = str(offsite.get("backups.offsite.rclone_remote") or "").strip()
    enabled = offsite.get("backups.offsite.enabled")
    before = (bool(enabled) if enabled is not None else bool(provider or remote)) or bool(provider)
    assert before is True


@pytest.mark.real_preconditions
def test_the_switch_on_check_names_a_provider_set_with_the_copy_off(offsite) -> None:
    from kazma_core.spaces import preconditions

    offsite.set("backups.offsite.provider", "webdav", category="backups")
    offsite.set("backups.offsite.enabled", False, category="backups")
    found = {f.id: f for f in preconditions.check()}
    assert found["encrypted_copy"].ok is False


def _copy_leaves() -> bool:
    """The reader the review planted (2026-12-02): the universal backup's
    config asked whether its copy leaves. Before, ``backups.offsite.enabled``
    there was the switch alone; the backup's own progress line read it so."""
    from kazma_core.backup import universal

    return universal._offsite_config()["enabled"]


def test_a_reader_of_the_offsite_config_gets_the_one_answer(offsite) -> None:
    """Every reader of ``_offsite_config()["enabled"]`` gets "the copy goes":
    shipped (on, nowhere to go) no; a remote set yes; switched off no."""
    from kazma_core.backup import universal

    _shipped_offsite(offsite)
    assert _copy_leaves() is False
    assert universal._offsite_sync(Path("unused")) == {"skipped": "no offsite provider configured"}
    offsite.set("backups.offsite.rclone_remote", "remote:kazma", category="backups")
    assert _copy_leaves() is True
    offsite.set("backups.offsite.enabled", False, category="backups")
    assert _copy_leaves() is False
    assert universal._offsite_sync(Path("unused")) == {"skipped": "offsite sync disabled"}


def test_control_the_config_of_before_told_the_planted_reader_a_copy_left(offsite, monkeypatch) -> None:
    """The config of before (``enabled`` the switch alone) on the shipped
    settings: the planted reader says a copy leaves, nothing can."""
    from kazma_core.backup import universal

    def config_before() -> dict:
        provider = str(offsite.get("backups.offsite.provider") or "").strip()
        remote = str(offsite.get("backups.offsite.rclone_remote") or "").strip()
        enabled = offsite.get("backups.offsite.enabled")
        return {"enabled": bool(enabled) if enabled is not None else bool(provider or remote),
                "provider": provider, "rclone_remote": remote, "keep": 7}

    _shipped_offsite(offsite)
    monkeypatch.setattr(universal, "_offsite_config", config_before)
    assert _copy_leaves() is True


def test_offsite_settings_that_cannot_be_read_send_nothing_and_say_so(monkeypatch, caplog) -> None:
    """A failed settings read was "off" after a DEBUG line, and the skip said
    "no offsite provider configured"."""
    import logging

    from kazma_core.backup import universal

    def unreadable():
        raise RuntimeError("database away")

    monkeypatch.setattr("kazma_core.config_store.get_config_store", unreadable)
    with caplog.at_level(logging.WARNING, logger="kazma_core.backup.universal"):
        assert universal._offsite_sync(Path("unused")) == {"skipped": "the offsite settings could not be read"}
    assert any(r.levelno == logging.WARNING and "could not be read" in r.getMessage() for r in caplog.records)


def _offsite_config_readers(source: str) -> list[str]:
    """The functions of *source* that call ``_offsite_config()``, once per call."""
    return [fn.name for fn in ast.walk(ast.parse(source)) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
            for node in ast.walk(fn) if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_offsite_config"]


def test_a_backup_reads_its_offsite_settings_once() -> None:
    """The backup's progress line read them too, so an unreadable store
    logged its WARNING twice a run: ``_offsite_sync`` is the one reader."""
    source = (ROOT / "kazma-core" / "kazma_core" / "backup" / "universal.py").read_text(encoding="utf-8")
    assert _offsite_config_readers(source) == ["_offsite_sync"]


def test_control_the_progress_line_of_before_read_them_a_second_time() -> None:
    before = ("def run_backup():\n"
              "    _set_progress('offsite', detail='up' if _offsite_config()['enabled'] else 'skip')\n"
              "    _offsite_sync(dest)\n"
              "def _offsite_sync(dest):\n    cfg = _offsite_config()\n")
    assert sorted(_offsite_config_readers(before)) == ["_offsite_sync", "run_backup"]


# ── Gate: every plain upload asks the rule first ──────────────────────────

#: Functions (file, outermost function) that send files and need not ask.
DECLARED = {
    ("kazma-core/kazma_core/backup/cloud_sync.py", "*"):
        "the providers themselves: each upload is a caller's, and the callers ask",
}


def _plain_uploads(source: str) -> list[tuple[str, int, bool]]:
    """``(outermost function, line, asks)`` for every upload to a provider
    or rclone copy in *source*; *asks* when that function calls
    ``_plain_copy_refused``."""
    out: list[tuple[str, int, bool]] = []
    tree = ast.parse(source)
    for top in tree.body:
        if not isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        functions = [top] if not isinstance(top, ast.ClassDef) else [
            n for n in top.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for function in functions:
            asks = any(isinstance(n, ast.Call) and getattr(n.func, "id", getattr(n.func, "attr", ""))
                       == "_plain_copy_refused" for n in ast.walk(function))
            for node in ast.walk(function):
                if not isinstance(node, ast.Call):
                    continue
                upload = isinstance(node.func, ast.Attribute) and node.func.attr == "upload_file"
                rclone = any(isinstance(arg, ast.List) and len(arg.elts) > 1
                             and all(isinstance(e, ast.Constant) for e in arg.elts[:2])
                             and [e.value for e in arg.elts[:2]] in (["rclone", "copy"], ["rclone", "sync"])
                             for arg in node.args)
                if upload or rclone:
                    out.append((function.name, node.lineno, asks))
    return out


def _problems(files: dict[str, str]) -> list[str]:
    problems = []
    for rel, source in files.items():
        if (rel, "*") in DECLARED:
            continue
        for function, line, asks in _plain_uploads(source):
            if not asks and (rel, function) not in DECLARED:
                problems.append(f"{rel}:{line} {function} sends a plain copy without asking the rule")
    return problems


def _product_files() -> dict[str, str]:
    files = {}
    for folder in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "upload_file(" in text or '"rclone"' in text:
                files[path.relative_to(ROOT).as_posix()] = text
    return files


#: Every function that reads the offsite switch, with why its reading is
#: true: the switch alone is not a copy (shipped on with nowhere to go).
SWITCH_READERS = {
    ("kazma-core/kazma_core/backup/universal.py", "_universal_copy_settings"):
        "the one rule: the switch AND a provider or remote; _offsite_config's ``enabled`` and "
        "plain_copy_configured (which adds a provider alone: the WAL copy) both ask it",
    ("kazma-ui/kazma_ui/settings.py", "api_get_offsite_config"):
        "Settings -> Backup shows the switch as stored; it says nothing about a copy",
}


def _switch_readers(files: dict[str, str]) -> set[tuple[str, str]]:
    """``(file, innermost function)`` of every ``.get("backups.offsite.enabled")``."""
    found: set[tuple[str, str]] = set()

    def walk(rel: str, node: ast.AST, inside: str) -> None:
        for child in ast.iter_child_nodes(node):
            here = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside
            if (isinstance(child, ast.Call) and getattr(child.func, "attr", "") == "get" and child.args
                    and isinstance(child.args[0], ast.Constant)
                    and child.args[0].value == "backups.offsite.enabled"):
                found.add((rel, inside))
            walk(rel, child, here)

    for rel, source in files.items():
        walk(rel, ast.parse(source), "<module>")
    return found


def _switch_files() -> dict[str, str]:
    files = {}
    for folder in ("kazma-core", "kazma-ui", "kazma-gateway", "kazma-cli", "kazma-skills", "kazma-tui"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if "backups.offsite.enabled" in text:
                files[path.relative_to(ROOT).as_posix()] = text
    return files


def test_every_reader_of_the_offsite_switch_is_declared() -> None:
    assert _switch_readers(_switch_files()) == set(SWITCH_READERS)


def test_control_a_planted_reader_of_the_switch_alone_is_found() -> None:
    planted = {"kazma-core/kazma_core/backup/planted.py": (
        "def copy_leaves(store):\n    return bool(store.get('backups.offsite.enabled'))\n")}
    assert _switch_readers({**_switch_files(), **planted}) - set(SWITCH_READERS) == {
        ("kazma-core/kazma_core/backup/planted.py", "copy_leaves")}


def test_every_plain_upload_asks_the_rule_first() -> None:
    files = _product_files()
    assert _problems(files) == []
    # The two paths this rule is for are found by the gate.
    found = {(rel, fn) for rel, text in files.items() for fn, _, _ in _plain_uploads(text)}
    assert ("kazma-core/kazma_core/backup/wal_archive.py", "_push_offsite") in found
    assert ("kazma-core/kazma_core/backup/universal.py", "_offsite_sync") in found


def test_gate_control_a_planted_upload_without_the_rule_fails() -> None:
    planted = {"kazma-core/kazma_core/backup/planted.py": (
        "import asyncio\n"
        "def push(provider, path):\n"
        "    return asyncio.run(provider.upload_file(path, path.name))\n"
        "def mirror(remote):\n"
        "    import subprocess\n"
        "    subprocess.run(['rclone', 'copy', 'x', remote])\n"
    )}
    problems = _problems(planted)
    assert len(problems) == 2, problems
