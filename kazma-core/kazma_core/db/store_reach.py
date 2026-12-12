"""Whether a process can reach this install's database before it reads any.

``kazma setup postgres`` records the database service it set up
(``setup_record.json`` in the data folder) and writes ``KAZMA_DATABASE_URL``
into the install's ``.env``. A process started where that address does not
reach it (another shell, a ``.env`` that lost the line, ``--no-env``) opened
the local SQLite stores instead: empty, so the Spaces switch read as off and
the process ran as one operator with nothing kept apart -- a fail-open on
every command. Every entry point now asks :func:`database_unreached` first
and stops (``kazma_ui.database_reach``).

The commands that read no install data, or that are how the address is
given back or the install diagnosed or removed, still run.
``KAZMA_DB_BACKEND=sqlite`` says on purpose that this install went back to
SQLite.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

__all__ = ["RUN_WITHOUT_THE_DATABASE", "WORDS_KEY", "database_unreached"]

#: Commands that run without the install's database: they read none of its
#: data, or they are the repair (``setup``, ``update``), the diagnosis
#: (``doctor``, ``self-check``) or the removal (``uninstall``).
RUN_WITHOUT_THE_DATABASE = frozenset({
    "", "version", "--version", "-V", "help", "--help", "-h",
    "setup", "update", "doctor", "self-check", "uninstall", "completion", "docs",
})

#: The catalog words a refused process says (English and Arabic).
WORDS_KEY = "setup.cli_no_database"


def _postgres_recorded() -> bool:
    """Whether ``kazma setup postgres`` set up a database service for this
    install. A record that cannot be read says nothing either way."""
    from kazma_core import postgres_service

    server = postgres_service.read_record().get("postgres")
    return isinstance(server, dict) and bool(server.get("service") or server.get("port"))


def database_unreached(command: str = "") -> bool:
    """True when *command* would open the local SQLite stores of an install
    that keeps its data in PostgreSQL: it must not run."""
    from kazma_core.db.backend import DatabaseBackend, get_backend

    if command in RUN_WITHOUT_THE_DATABASE or get_backend() == DatabaseBackend.POSTGRES:
        return False
    if (os.environ.get("KAZMA_DB_BACKEND") or "").strip().lower() in ("sqlite", "sqlite3"):
        return False  # said on purpose: this install went back to SQLite
    if not _postgres_recorded():
        return False
    logger.warning("[db] '%s' refused: the install's database address is not set for it", command or "kazma")
    return True
