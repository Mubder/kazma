"""Every file Kazma writes as a secret is refused to every tool (2026-12).

Kazma writes its secret files owner-only (``file_access.write_private`` and
its kin), but owner-only keeps out other accounts, not the agent: the tools
run as the owner. Two secret files were written that way and never named to
the stores' predicate: the Postgres upgrade's journal beside the compose
file (``.kazma-pg-upgrade.json``: the kept container's definition and its
password, in the install folder the live workspace is) and the container
engine's client key (``~/.docker/kazma-engine/key.pem``, a generic name, which
opens the engine). ``file_read`` (read tier, no card) opened both.

Behaviour: each file every secret writer writes, planted where the real
code puts it, is refused by ``store_registry.is_kazma_store`` and by
``file_read``'s door. Gate: every call to a secret writer in the product is
declared here with the files it writes, or with why the file is not one a
tool must be refused; a planted writer is found (negative control), a
``key.pem`` of the user's own project stays readable, and the old
declarations leave the two files open (the control that this fails on the
old code).
"""

from __future__ import annotations

import ast
import subprocess
import tempfile
from pathlib import Path

import pytest
from kazma_core.ide.workspace_scope import workspace_path_scope

#: The calls that write or restrict a secret file.
_WRITERS = frozenset(
    {"write_private", "copy_private", "create_private", "restrict_to_owner", "_restrict_to_owner",
     "restrict"}
)

_ROOTS = ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-tui", "kazma-cli", "kazma-skills", "scripts")

#: Each writer -> the files it writes (keys of :func:`_targets`).
WRITES: dict[tuple[str, str], tuple[str, ...]] = {
    ("kazma-cli/kazma_cli/setup.py", "_keep_superuser_password"): ("superuser_pass",),
    ("kazma-core/kazma_core/backup/restic_repo.py", "ensure_password"): ("restic_pass",),
    ("kazma-core/kazma_core/backup/restore_drill.py", "_check_vault_opens"): ("vault_drill",),
    ("kazma-core/kazma_core/backup/restore_drill.py", "run_cloud_drill"): ("cloud_drill",),
    ("kazma-core/kazma_core/backup/universal.py", "_copy_root_artifacts"): ("backup_env",),
    ("kazma-core/kazma_core/backup/universal.py", "_create_private_archive"): ("backup_archive",),
    ("kazma-core/kazma_core/container_engine_setup.py", "_action_context"): ("engine_key",),
    ("kazma-core/kazma_core/env_files.py", "write_env_text"): ("install_env",),
    ("kazma-core/kazma_core/migration/pg_bridge.py", "dump_database"): ("pg_dumps",),
    ("kazma-core/kazma_core/migration/exporter.py", "_finish_bundle"): ("bundle_partial",),
    ("kazma-core/kazma_core/observability/outside_watch.py", "_write_pairing"): ("observer_key",),
    ("kazma-core/kazma_core/postgres_compose_upgrade.py", "_write_journal"): ("pg_journal",),
    ("kazma-core/kazma_core/security/low_integrity_marker.py", "write"): ("integrity_marker",),
    ("kazma-core/kazma_core/spaces/preconditions.py", "_back_up_vault"): ("vault_backup",),
    ("kazma-core/kazma_core/spaces/preconditions.py", "_make_owner_token"): ("owner_token",),
    ("scripts/service/kazma_guard.py", "_ensure_token"): ("broker_token",),
    ("scripts/service/kazma_guard.py", "_load_key"): ("observer_key",),
    ("scripts/backup_kazma.py", "_private_zip"): ("backup_script_zip",),
}

#: Writers whose file is not one a tool must be refused, with why.
NOT_KAZMAS: dict[tuple[str, str], str] = {
    ("kazma-cli/kazma_cli/receipt.py", "_write_out"):
        "the operator's own receipt, at the path they name on the command line; a path that "
        "is one of Kazma's stores is refused as its target",
    ("kazma-core/kazma_core/backup/restore.py", "restore_files"):
        "the operator's restore target, laid out as a new install: its .env is that install's own",
    ("kazma-tui/kazma_tui/chat.py", "_export_files"):
        "the operator's own chat export (/export) in the exports folder, which is_kazma_store leaves "
        "to the person; owner-only keeps other accounts out of the conversation, not the owner's tools",
    ("kazma-core/kazma_core/security/file_access.py", "write_private"): "the shared writer itself",
    ("kazma-core/kazma_core/security/file_access.py", "copy_private"): "the shared writer itself",
    ("kazma-core/kazma_core/security/file_access.py", "create_private"): "the shared writer itself",
    ("kazma-core/kazma_core/security/file_access.py", "restrict_to_owner"): "the shared restriction",
    ("kazma-core/kazma_core/security/file_access.py", "restrict_secret_files"):
        "restricts the files holds_a_secret names, each declared by its own writer",
    ("kazma-core/kazma_core/observability/outside_watch.py", "_restrict_to_owner"):
        "a wrapper of the shared restriction; its caller _write_pairing is declared",
    ("scripts/service/kazma_guard.py", "_restrict_to_owner"):
        "the guard's wrapper of the shared restriction; its callers are declared",
}

DEMO = "KAZMA_VAULT_KEY=demo-planted-secret-value\n"
STAMP = "1793549979"


@pytest.fixture()
def install(tmp_path, monkeypatch):
    """An install in live's layout (the workspace holds it), its home, the
    engine's client folder and a temporary folder of its own."""
    from kazma_core import paths
    from kazma_core.security import hard_links

    root = tmp_path / "install"
    data = root / "kazma-data"
    (data / "workspace").mkdir(parents=True)
    (root / ".kazma").mkdir()
    (tmp_path / "temp").mkdir()
    monkeypatch.setenv("KAZMA_DATA_DIR", str(data))
    monkeypatch.setenv("KAZMA_USER_HOME", str(root / ".kazma"))
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "dockercfg"))
    monkeypatch.delenv("KAZMA_ENV_FILE", raising=False)
    monkeypatch.delenv("KAZMA_DOCUMENT_BROKER_TOKEN_FILE", raising=False)
    monkeypatch.setattr(paths, "installed_project_root", lambda: root)
    monkeypatch.setattr(paths, "get_project_root", lambda: root)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    hard_links._forget_indexes()
    return tmp_path


def _targets(name: str, base: Path) -> list[Path]:
    """The files of target *name*, where the real code writes them."""
    from kazma_cli.setup import _superuser_pass_file
    from kazma_core import paths
    from kazma_core.container_engine_setup import engine_client_dir
    from kazma_core.observability.outside_watch import _pairing_path
    from kazma_core.postgres_compose_upgrade import JOURNAL_NAME
    from kazma_core.spaces.preconditions import owner_token_path

    root, home, data, temp = base / "install", base / "install" / ".kazma", base / "install" / "kazma-data", base / "temp"
    elsewhere = base / "elsewhere"
    return {
        "superuser_pass": [_superuser_pass_file()],
        "restic_pass": [home / "restic.pass"],
        "vault_drill": [temp / "kazma-vault-drill-x1" / "vault.db", temp / "kazma-vault-drill-x1" / "vault.db-wal"],
        "cloud_drill": [temp / "kazma-cloud-drill-x2" / "universal" / ".env",
                        temp / "kazma-cloud-drill-x2" / "universal" / "settings.db"],
        "backup_env": [data / "backups" / "universal" / STAMP / ".env"],
        "backup_archive": [data / "backups" / "universal" / f"{STAMP}.zip"],
        "engine_key": [engine_client_dir() / name_ for name_ in ("key.pem", "cert.pem", "ca.pem")],
        "install_env": [root / ".env"],
        "pg_dumps": [data / f".migrate-backup-{STAMP}" / "postgres.dump",
                     data / f".migrate-export-{STAMP}" / "data" / "postgres.dump",
                     data / "backups" / "pg" / f"pg_shared_{STAMP}.dump"],
        "bundle_partial": [elsewhere / f".kazma-bundle-{STAMP}.zip.partial"],
        "observer_key": [_pairing_path(), _pairing_path().with_name("observer.key.new")],
        "pg_journal": [root / JOURNAL_NAME, elsewhere / "compose" / JOURNAL_NAME],
        "integrity_marker": [data / "tool_integrity.json"],
        "vault_backup": [Path(paths.vault_db_path()).with_name(f".migrate-vault-backup-spaces-{STAMP}.db")],
        "owner_token": [owner_token_path()],
        "broker_token": [elsewhere / "document_broker.token", home / "broker" / "document_broker.token"],
        "backup_script_zip": [root / "backups" / f"kazma-backup-{STAMP}.zip",
                              root / "backups" / f".kazma-backup-{STAMP}.zip.partial"],
    }[name]


def _plant(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DEMO, encoding="utf-8")
    return path


# ── behaviour ──────────────────────────────────────────────────────────────


async def test_every_secret_writers_file_is_refused(install):
    from kazma_core.store_registry import is_kazma_store
    from kazma_core.workspace.path_policy import check_path_access

    open_files: list[str] = []
    async with workspace_path_scope(install):
        for writer, names in WRITES.items():
            for name in names:
                for path in _targets(name, install):
                    _plant(path)
                    read = check_path_access(path, "read")
                    if not is_kazma_store(path) or read.allowed:
                        open_files.append(f"{writer[1]} -> {path.relative_to(install)}")
                    assert "demo-planted-secret-value" not in str(read.reason)
    assert not open_files, f"a secret file opens to a tool: {open_files}"


async def test_the_users_own_files_of_the_same_names_stay_readable(install):
    """Negative control: a project's key.pem and an ordinary JSON file."""
    from kazma_core.store_registry import is_kazma_store
    from kazma_core.workspace.path_policy import check_path_access

    async with workspace_path_scope(install):
        for rel in ("project/key.pem", "project/cert.pem", "project/pg-upgrade.json",
                    "project/kazma-vault-drill-notes.txt"):
            path = _plant(install / rel)
            assert not is_kazma_store(path), rel
            assert check_path_access(path, "read").allowed, rel


async def test_control_the_old_declarations_left_both_files_open(install, monkeypatch):
    """The old name list, and no secret folders: the journal and the engine's
    key open to file_read -- what the test above fails on."""
    from kazma_core import store_registry
    from kazma_core.container_engine_setup import engine_client_dir
    from kazma_core.postgres_compose_upgrade import JOURNAL_NAME
    from kazma_core.workspace.path_policy import check_path_access

    old = frozenset({"restic.pass", "document_broker.token", "meta.env", "observer.key",
                     "postgres_superuser.pass", "owner_api.token"})
    monkeypatch.setattr(store_registry, "SECRET_FILE_NAMES", old)
    monkeypatch.setattr(store_registry, "_in_a_secret_folder", lambda _p: False)
    journal = _plant(install / "elsewhere" / JOURNAL_NAME)
    key = _plant(engine_client_dir() / "key.pem")
    async with workspace_path_scope(install):
        assert check_path_access(journal, "read").allowed
        assert check_path_access(key, "read").allowed


# ── the gate: every secret writer is declared ─────────────────────────────


def _repo() -> Path:
    return Path(__file__).resolve().parents[1]


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--", *(f"{root}/*.py" for root in _ROOTS)],
        cwd=_repo(), capture_output=True, text=True, check=True,
    ).stdout.split()
    return [p for p in out if "/tests/" not in p and not p.startswith("tests/")]


def writers_in(source: str) -> set[str]:
    """The functions in *source* whose own body calls a secret writer."""
    found: set[str] = set()
    for func in ast.walk(ast.parse(source)):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        stack = list(ast.iter_child_nodes(func))
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            stack.extend(ast.iter_child_nodes(node))
            if isinstance(node, ast.Call):
                f = node.func
                if (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")) in _WRITERS:
                    found.add(func.name)
    return found


def test_every_secret_writer_is_declared():
    root = _repo()
    found: set[tuple[str, str]] = set()
    for rel in _tracked():
        text = (root / rel).read_text(encoding="utf-8")
        if not any(f"{name}(" in text for name in _WRITERS):
            continue
        found |= {(rel, name) for name in writers_in(text)}
    declared = set(WRITES) | set(NOT_KAZMAS)
    assert not set(WRITES) & set(NOT_KAZMAS)
    assert found - declared == set(), (
        "a function writes a secret file: declare in WRITES the files it writes (each must be "
        "refused by store_registry.is_kazma_store), or in NOT_KAZMAS why a tool may read it: "
        f"{sorted(found - declared)}"
    )
    assert declared - found == set(), f"declared but gone: {sorted(declared - found)}"


def test_control_a_planted_writer_is_found():
    planted = (
        "def keep_the_token(path, token):\n"
        "    write_private(path, token)\n"
        "def nested():\n"
        "    def inner():\n"
        "        restrict_to_owner(p)\n"
        "def harmless():\n"
        "    write_text(p, 'x')\n"
    )
    assert writers_in(planted) == {"keep_the_token", "inner"}
