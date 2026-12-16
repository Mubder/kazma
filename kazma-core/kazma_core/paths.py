"""Centralized path resolution for Kazma.

All file paths in Kazma are resolved through this module to ensure
**portability** — the project is self-contained in its directory.

Two data categories (both **project-local**, travel with the repo):

1. **Project data** (``kazma-data/`` at the project root):
   - Vector memory, FTS5 memory, backups
   - ConfigStore, checkpoints, audit logs
   - Self-improvement evolution history

2. **Kazma home** (``.kazma/`` at the project root):
   - Hub skill registry, installed skills
   - TUI themes, tutorial state
   - The application log (``kazma.log``) — see ``logging_config.py``
   - Previously this lived at ``~/.kazma`` (user-global); it is now
     project-local so the whole Kazma state moves with the repo.
     :func:`migrate_legacy_user_home` performs a one-time move of any
     pre-existing ``~/.kazma`` on first boot. Override with
     ``KAZMA_USER_HOME``.

The project root is resolved as the directory containing ``pyproject.toml``
(walking up from CWD).  This ensures paths work regardless of where the
process is launched from.
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = [
    "agent_skills_dir",
    "audit_db",
    "backups_dir",
    "checkpoints_db",
    "data_dir",
    "exports_dir",
    "fts5_memory_path",
    "get_project_root",
    "installed_project_root",
    "pin_project_root",
    "hub_registry_db",
    "installed_extras_path",
    "installed_skills_dir",
    "knowledge_graph_db",
    "legacy_user_home",
    "log_file",
    "hitl_gates_db",
    "llm_calls_db",
    "memory_ops_db",
    "tool_effects_db",
    "merge_legacy_hub_if_empty",
    "migrate_legacy_user_home",
    "preferences_path",
    "primary_memory_db",
    "rbac_db",
    "settings_db",
    "snapshots_db",
    "swarm_tasks_db",
    "tui_state_dir",
    "tui_themes_dir",
    "user_home",
    "vault_db_path",
    "vector_db",
    "vector_memory_path",
]

# ── Project root resolution ────────────────────────────────────────────────

_project_root: Path | None = None


def get_project_root() -> Path:
    """Return the project root (the directory containing pyproject.toml).

    Walks up from CWD until pyproject.toml is found. Falls back to CWD.
    Cached after first resolution.
    """
    global _project_root
    if _project_root is not None:
        return _project_root

    cwd = Path.cwd()
    for parent in [cwd, *cwd.parents]:
        if (parent / "pyproject.toml").exists():
            _project_root = parent
            return _project_root

    # Fallback: check if KAZMA_PROJECT_ROOT is set
    env_root = os.environ.get("KAZMA_PROJECT_ROOT")
    if env_root:
        _project_root = Path(env_root).resolve()
        return _project_root

    # Last resort: use CWD
    _project_root = cwd
    return _project_root


# ── Project data paths (portable — inside the project) ────────────────────


def installed_project_root() -> Path | None:
    """The project root that *contains this package*, ignoring the CWD.

    :func:`get_project_root` walks up from the working directory, which is
    right for a CLI the operator runs inside their project and wrong for a
    server someone else spawns. An MCP client starts ``kazma mcp`` with the
    CWD of whatever folder the editor has open, so Kazma went looking for
    ``kazma-data`` next to an unrelated project, found none, created an empty
    one, and reported that no Kazma instance was running (2026-09-12). The
    danger tools were withheld and the banner blamed the wrong thing.

    Returns ``None`` for a non-editable install, where the package sits in
    ``site-packages`` and there is no project above it — the caller keeps the
    CWD-based answer in that case.
    """
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists():
            # Guard against a stray pyproject inside site-packages.
            if parent.name in ("site-packages", "dist-packages"):
                return None
            return parent
    return None


def pin_project_root(root: Path | str) -> Path:
    """Fix the project root for this process, overriding the CWD walk.

    For entry points whose working directory belongs to somebody else. Must be
    called before anything resolves a path, because the answer is cached.
    """
    global _project_root
    _project_root = Path(root).expanduser().resolve()
    return _project_root


def data_dir(*, create: bool = True) -> Path:
    """The project data directory (``kazma-data/``). Created if missing.

    Override with ``KAZMA_DATA_DIR`` for relocatable production layouts.
    ``create=False`` only answers where it is: a command that reads an
    install (``kazma migrate export``) must not make an empty one where it
    looked and then read that (FA-252).
    """
    env = (os.environ.get("KAZMA_DATA_DIR") or "").strip()
    if env:
        d = Path(env).expanduser().resolve()
    else:
        d = get_project_root() / "kazma-data"
    if create and not _self_check_reading():
        d.mkdir(parents=True, exist_ok=True)
    return d


def data_dir_is_relocated() -> bool:
    """True when ``KAZMA_DATA_DIR`` points somewhere other than this install's ``kazma-data``.

    The one answer for the boot warning and the known gap: a data folder that
    was not moved does not meet that gap. An empty variable is the default
    folder, so it is not relocated.
    """
    raw = (os.environ.get("KAZMA_DATA_DIR") or "").strip()
    if not raw:
        return False
    relocated = Path(raw).expanduser().resolve()
    default = (get_project_root() / "kazma-data").resolve()
    return relocated != default


def _self_check_reading() -> bool:
    """Local import: paths is loaded before the diagnostic scope."""
    from kazma_core.diagnostic_scope import self_check_reading

    return self_check_reading()


def _data_folder(*, create: bool) -> Path:
    """The data folder a store path is built from.

    The common path calls :func:`data_dir` with no arguments, so a test that
    stubs it as a zero-argument function still answers. ``create=False`` is
    only a reader that must not make the folder.
    """
    if create:
        return data_dir()
    return data_dir(create=False)


def vector_memory_path() -> str:
    """ChromaDB vector memory path."""
    env = os.environ.get("KAZMA_VECTOR_PATH")
    if env:
        return str(Path(env).expanduser().resolve())
    return str(data_dir() / "vector_memory")


def fts5_memory_path() -> str:
    """FTS5 SQLite memory database path."""
    env = os.environ.get("KAZMA_FTS5_PATH")
    if env:
        return str(Path(env).expanduser().resolve())
    return str(data_dir() / "memory.db")


def primary_memory_db() -> str:
    """Memory V2 primary cognitive-state database path.

    Holds the bi-temporal ``beliefs`` graph, tiered ``episodes``,
    ``entities``/``entity_merges``, ``procedural_dags``, and the cold
    ``beliefs_archive``. Isolated from :func:`memory_ops_db` so background
    consolidation writes never WAL-contend with chat reads.
    """
    env = os.environ.get("KAZMA_MEMORY_STATE_DB")
    if env:
        return str(Path(env).expanduser().resolve())
    return str(data_dir() / "memory_state.db")


def memory_ops_db(*, create: bool = True) -> str:
    """Memory V2 operational database path.

    Holds the durable ``memory_task_queue`` and the immutable
    ``memory_audit_log``. Split from :func:`primary_memory_db` to keep
    queue/audit writes off the hot read path. ``create=False`` does not
    make the data folder: a read must not create the file it then reads.
    """
    env = os.environ.get("KAZMA_MEMORY_OPS_DB")
    if env:
        return str(Path(env).expanduser().resolve())
    return str(_data_folder(create=create) / "memory_ops.db")


def tool_effects_db(*, create: bool = True) -> str:
    """The effect-receipt journal (``tool_effects.db``)."""
    return str(_data_folder(create=create) / "tool_effects.db")


def llm_calls_db(*, create: bool = True) -> str:
    """The model-call ledger (``llm_calls.db``)."""
    return str(_data_folder(create=create) / "llm_calls.db")


def hitl_gates_db(*, create: bool = True) -> str:
    """The approval registry (``hitl_gates.db``)."""
    return str(_data_folder(create=create) / "hitl_gates.db")


def memory_forget_journal_db() -> str:
    """The forget journal: every forget, keep-out and summary forget, in
    order, append-only (``memory/forget_journal.py``, Memory audits M08/M10).

    Outside :func:`primary_memory_db` on purpose: restoring an older copy of
    the memory database must not undo the forgets made since, so the journal
    is replayed over whatever copy is in place.
    """
    return str(data_dir() / "memory_forget_journal.db")


def knowledge_graph_db() -> str:
    """L2 property-graph database path.

    Previously a hard-coded ``kazma-data/knowledge_graph.db`` string in
    ``swarm/memory/graph.py``; centralized here for portability.
    """
    env = os.environ.get("KAZMA_KNOWLEDGE_GRAPH_DB")
    if env:
        return str(Path(env).expanduser().resolve())
    return str(data_dir() / "knowledge_graph.db")


def vector_db() -> str:
    """L4 sqlite-vec database path.

    Previously a hard-coded ``kazma-data/vector.db`` string in
    ``swarm/memory/sqlite_vec.py``; centralized here for portability.
    """
    env = os.environ.get("KAZMA_VECTOR_DB")
    if env:
        return str(Path(env).expanduser().resolve())
    return str(data_dir() / "vector.db")


def backups_dir() -> Path:
    """Backups directory.

    ``kazma self-check`` returns the path and does not create it.
    """
    env = os.environ.get("KAZMA_BACKUPS_DIR")
    if env:
        # Made like the default one: a folder named here and not there yet
        # failed every native memory backup ("unable to open database file").
        d = Path(env).expanduser().resolve()
    else:
        d = data_dir() / "backups"
    if not _self_check_reading():
        d.mkdir(parents=True, exist_ok=True)
    return d


def exports_dir() -> Path:
    """Plain-text exports directory (JSON-L, GraphML).

    Long-term-survival dumps of the cognitive state live here so the
    knowledge base survives even if the binary SQLite format changes.
    """
    env = os.environ.get("KAZMA_EXPORTS_DIR")
    if env:
        return Path(env).expanduser().resolve()
    d = data_dir() / "exports"
    if not _self_check_reading():
        d.mkdir(parents=True, exist_ok=True)
    return d


def vault_db_path() -> str:
    """Secret vault database path."""
    return str(data_dir() / "vault.db")


def checkpoints_db() -> str:
    """LangGraph checkpointer database."""
    return str(data_dir() / "checkpoints.db")


def space_checkpoints_db(space_id: str) -> Path:
    """A space's own checkpoint file (``checkpoints_<space>.db``): the chats
    of every space but the owner's are kept there on SQLite (the gateway's
    checkpoint store), and a moved space's arrive there (Spaces S4-06).

    One file per space: a space id is a safe file name as it is, so it is the
    name (one past 48 characters, its start and a digest of all of it). The
    ends of the id were cut of underscores, and a space ``v_`` shared ``v``'s
    file: a refused import of one deleted the other's chats. An id that is no
    space's -- a tenant of before Spaces (``telegram:12345`` holds a ``:``,
    illegal on Windows; audit M-G3) -- keeps the name it always had."""
    import hashlib
    import re

    from kazma_core.spaces.scope import valid_space_id

    safe = space_id if valid_space_id(space_id) else re.sub(r"[^A-Za-z0-9_-]+", "_", space_id).strip("_") or "x"
    if len(safe) > 48:
        digest = hashlib.sha256(space_id.encode("utf-8")).hexdigest()[:16]
        safe = f"{safe[:32]}_{digest}"
    return data_dir() / f"checkpoints_{safe}.db"


def chat_spool_db(sessions_db: str | Path) -> Path:
    """The spool beside a chat transcript store, where a save the store
    refused waits (``chat_sessions.db`` -> ``chat_sessions_spool.db``). The
    web UI writes it (``kazma_ui.session_spool``) and memory reads it
    (``kazma_core.memory.chat_history``): one rule for both."""
    p = Path(sessions_db)
    return p.with_name(f"{p.stem}_spool.db")


def settings_db() -> str:
    """ConfigStore database."""
    return str(data_dir() / "settings.db")


def knowledge_db() -> str:
    """The Knowledge Library's database: libraries, chunks and their keyword
    index (Knowledge audit KB-E10; it shared ``settings.db`` until
    2026-10-14)."""
    return str(data_dir() / "knowledge.db")


def snapshots_db() -> str:
    """Time-travel snapshots database."""
    return str(data_dir() / "snapshots.db")


def swarm_tasks_db() -> str:
    """Swarm TaskStore database."""
    return str(data_dir() / "swarm_tasks.db")


def audit_db() -> str:
    """Audit log database."""
    return str(data_dir() / "audit.db")


def rbac_db() -> str:
    """RBAC engine database (roles / division permissions)."""
    return str(data_dir() / "rbac.db")


def log_file() -> Path:
    """Application log file — lives under ``.kazma/`` (the single-folder rule).

    Override with ``KAZMA_LOG_FILE`` for ad-hoc redirection (e.g. tests).
    """
    env = (os.environ.get("KAZMA_LOG_FILE") or "").strip()
    if env:
        return Path(env).expanduser()
    return user_home() / "kazma.log"


# ── User data paths (project-local — travels with the repo) ───────────────
#
# Historically these lived at ``~/.kazma`` (user-global, mirroring
# ``~/.gitconfig``). That breaks portability: moving/cloning the repo to
# another machine leaves skill installs, TUI themes, etc. behind. The
# default is now **project-local** (``<repo>/.kazma``) so the whole Kazma
# state travels together. Power users can override with ``KAZMA_USER_HOME``.
# A one-time migration moves any legacy ``~/.kazma`` into the new location.


def user_home() -> Path:
    """The Kazma home directory — **project-local** by default.

    Resolution precedence:
      1. ``KAZMA_USER_HOME`` env (absolute path; power-user override)
      2. ``<repo>/.kazma`` (default — travels with the repo)

    The directory is created if missing.  Callers should also invoke
    :func:`migrate_legacy_user_home` once at boot to move any pre-existing
    ``~/.kazma`` into the new location. ``kazma self-check`` does not create it.
    """
    env = (os.environ.get("KAZMA_USER_HOME") or "").strip()
    if env:
        h = Path(env).expanduser()
    else:
        # Project-local: sibling of kazma-data/, at the repo root.
        h = get_project_root() / ".kazma"
    if not _self_check_reading():
        h.mkdir(parents=True, exist_ok=True)
    return h


def _is_throwaway(path: Path) -> bool:
    """True when *path* lives under a system temp directory.

    Checked by resolved path rather than by name so a symlinked or
    8.3-shortened temp dir cannot slip past.
    """
    import tempfile

    try:
        target = path.resolve()
    except Exception:  # noqa: BLE001
        return False
    roots = [tempfile.gettempdir()]
    for var in ("TEMP", "TMP", "TMPDIR"):
        val = os.environ.get(var)
        if val:
            roots.append(val)
    for root in roots:
        try:
            if target.is_relative_to(Path(root).resolve()):
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def migrate_legacy_user_home() -> bool:
    """One-time migration: move ``~/.kazma`` → ``<repo>/.kazma`` if needed.

    Idempotent and safe:
      - No-op if no legacy ``~/.kazma`` exists.
      - No-op if legacy exists but target already exists (target wins;
        we don't overwrite the user's current state). Logs a **warning**
        once so dual homes are visible.
      - Only moves when legacy exists AND target doesn't — the clean
        first-boot case.

    Returns ``True`` if a migration was performed. ``kazma self-check`` does
    not move or create a home.
    """
    if _self_check_reading():
        return False
    import logging

    _log = logging.getLogger(__name__)
    legacy = Path.home() / ".kazma"
    if not legacy.exists() or not legacy.is_dir():
        return False
    # Resolve target without creating it (we want to detect existence).
    env = (os.environ.get("KAZMA_USER_HOME") or "").strip()
    target = Path(env).expanduser() if env else (get_project_root() / ".kazma")

    # Never migrate INTO a throwaway directory.
    #
    # get_project_root() walks up for a pyproject.toml, so running Kazma
    # from any copy -- a test clone, a CI checkout, an agent scratchpad --
    # makes that copy the "project root". This function then MOVES the
    # user's global ~/.kazma into it and deletes the original. When the
    # copy is cleaned up, the state is gone.
    #
    # That is not hypothetical: on 2026-08-29 a session running from
    # %TEMP%\claude\...\scratchpadase took ~/.kazma with it, including
    # the restic passphrase that decrypts every backup. The marker file it
    # left behind is what identified the cause.
    #
    # A migration is a one-way move of the only copy; refusing to aim it at
    # temp costs nothing and is the difference between an inconvenience and
    # unrecoverable data.
    if not env and _is_throwaway(target):
        _log.warning(
            "[paths] Refusing to migrate %s into a temporary location (%s). "
            "Kazma appears to be running from a copy; the legacy home is "
            "left untouched. Set KAZMA_USER_HOME to override.",
            legacy, target,
        )
        return False

    if target.exists():
        # Both exist — user has state in both places. Don't clobber the
        # target; leave legacy in place for manual reconciliation.
        _log.warning(
            "[paths] Dual Kazma homes detected: legacy=%s and project=%s. "
            "Runtime uses the project home only. Safe to archive/delete "
            "legacy after confirming hub/skills live under the project path. "
            "The projects folder (workspace.home, default ~/kazma-workspace) is "
            "separate: clones land there.",
            legacy,
            target,
        )
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        legacy.rename(target)
        return True
    except OSError:
        # Cross-device rename can fail; fall back to copy. We avoid shutil
        # at module top to keep paths.py dependency-light.
        import shutil

        try:
            shutil.copytree(legacy, target)
            shutil.rmtree(legacy)
            return True
        except Exception:
            return False


def hub_registry_db() -> str:
    """Hub skill registry database (user-level)."""
    env = os.environ.get("KAZMA_HUB_DB")
    if env:
        return str(Path(env).expanduser().resolve())
    return str(user_home() / "hub" / "registry.db")


def installed_skills_dir() -> Path:
    """Directory for user-installed skills (user-level).

    ``kazma self-check`` returns the path and does not create it.
    """
    d = user_home() / "skills"
    if not _self_check_reading():
        d.mkdir(parents=True, exist_ok=True)
    return d


def tui_themes_dir() -> Path:
    """TUI theme configuration directory (user-level).

    ``kazma self-check`` returns the path and does not create it.
    """
    d = user_home() / "themes"
    if not _self_check_reading():
        d.mkdir(parents=True, exist_ok=True)
    return d


def tui_state_dir() -> Path:
    """TUI state directory (tutorial progress, etc.).

    ``kazma self-check`` returns the path and does not create it.
    """
    d = user_home() / "tui"
    if not _self_check_reading():
        d.mkdir(parents=True, exist_ok=True)
    return d


def agent_skills_dir() -> Path:
    """Kazma-owned Agent Skills install directory under project home.

    ``kazma self-check`` returns the path and does not create it.
    """
    d = user_home() / "agent-skills"
    if not _self_check_reading():
        d.mkdir(parents=True, exist_ok=True)
    return d


def installed_extras_path() -> Path:
    """JSON file listing optional extras installed by the system installer."""
    return user_home() / "installed_extras.json"


def preferences_path() -> Path:
    """TUI/UI preferences JSON under project home."""
    return user_home() / "preferences.json"


def legacy_user_home() -> Path:
    """Historical ``~/.kazma`` path (migration / read fallback only).

    New code must **not** write here — use :func:`user_home`.
    """
    return Path.home() / ".kazma"


def merge_legacy_hub_if_empty() -> bool:
    """If dual homes exist and project hub is empty, copy legacy hub registry.

    Non-destructive: never overwrites a non-empty project hub DB.
    Returns True if a copy was performed. ``kazma self-check`` does not copy
    or create a home.
    """
    if _self_check_reading():
        return False
    import logging
    import shutil

    _log = logging.getLogger(__name__)
    legacy = legacy_user_home()
    if not legacy.is_dir():
        return False
    target = user_home()
    legacy_hub = legacy / "hub" / "registry.db"
    target_hub = target / "hub" / "registry.db"
    if not legacy_hub.is_file():
        return False
    if target_hub.is_file() and target_hub.stat().st_size > 0:
        return False
    try:
        target_hub.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(legacy_hub, target_hub)
        _log.info(
            "[paths] Copied legacy hub registry %s → %s (project hub was empty)",
            legacy_hub,
            target_hub,
        )
        return True
    except Exception as exc:
        _log.warning("[paths] Legacy hub merge failed: %s", exc)
        return False
