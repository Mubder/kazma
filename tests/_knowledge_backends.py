"""The Documents metadata backend a Knowledge test runs against (not a test module).

A test file declares its own ``backend`` fixture with the ``postgres`` mark
on the Postgres case -- ``scripts/postgres_suite.py`` hands the CI Postgres
job only the files that carry the mark themselves -- and fills it from
:func:`documents_backend`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from types import SimpleNamespace

import pytest


def documents_backend(name: str, monkeypatch: pytest.MonkeyPatch, prefix: str = "kn") -> Iterator[SimpleNamespace]:
    """``SimpleNamespace(name, tenant)`` for one test: a fresh tenant, and on
    Postgres the Documents metadata and jobs there (skipped with no pool)."""
    tenant = f"{prefix}-{uuid.uuid4().hex[:12]}"
    if name != "postgres":
        yield SimpleNamespace(name="sqlite", tenant=tenant)
        return
    try:
        from kazma_core.db.postgres_pool import get_postgres_pool

        pool = get_postgres_pool()  # never reset: the settings store holds it
    except Exception:  # noqa: BLE001 - no configured pool means skip
        pool = None
    if pool is None:
        pytest.skip("Postgres pool not configured")
    monkeypatch.setenv("KAZMA_DOCUMENTS_METADATA_BACKEND", "postgres")
    monkeypatch.setenv("KAZMA_DOCUMENTS_JOBS_BACKEND", "postgres")
    from kazma_core.config_store import get_config_store

    store = get_config_store()
    previous = store.get("documents.enabled")
    store.set("documents.enabled", True, category="documents")
    try:
        yield SimpleNamespace(name="postgres", tenant=tenant)
    finally:
        if previous is None:
            store.delete("documents.enabled")
        else:
            store.set("documents.enabled", previous, category="documents")


def document_locks(conn, tenant, documents):
    """Only bigint advisory locks on these documents in the observer's database."""
    keys = conn.execute(
        """SELECT oid AS db, (key >> 32) & 4294967295 AS hi, key & 4294967295 AS lo
           FROM pg_database CROSS JOIN
           (SELECT hashtextextended(name, 0) AS key FROM unnest(%s::text[]) AS names(name)) AS keys
           WHERE datname = current_database()""",
        ([f"kazma-document-index:{tenant}:{doc}" for doc in documents],),
    ).fetchall()
    expected = {(key["db"], key["hi"], key["lo"]) for key in keys}
    assert expected
    rows = conn.execute(
        """SELECT database, classid, objid, objsubid, mode, pid, granted, pg_blocking_pids(pid) AS blockers
           FROM pg_locks WHERE locktype = 'advisory'"""
    ).fetchall()
    return [row for row in rows if row["objsubid"] == 1 and row["mode"] == "ExclusiveLock"
            and (row["database"], row["classid"], row["objid"]) in expected]
