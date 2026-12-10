"""A space is counted, exported and erased on a Postgres install too (2026-12).

Until 2026-12 every count, export and erase refused on an install whose
shared state -- or only memory's copy -- is in Postgres (``postgres_not_yet``),
so a member could not take their space with them, and a deleted person's
chats, checkpoints, memories and documents could never be erased. Now the
walk reads every table of ``db.pg_backup.KAZMA_PG_TABLES`` by its rule in
``db.row_security.RULES`` (the rule the second lock enforces), or keeps it
with why (``space_data.PG_KEPT``).

* gate: every ``KAZMA_PG_TABLES`` name has a space rule, a planted table and
  a kept table taken out of the list as the controls;
* behaviour, on a throwaway Postgres (``KAZMA_DATABASE_URL`` +
  ``KAZMA_TEST_ALLOW_REAL_DB=1``, the Postgres job): every row store of
  SQLite and every Postgres table is made by its own code; a word is planted
  for spaces A and B, and for the personal space of a person, in every table
  that holds a space's rows. A's count and export hold A's own rows; the
  person is deleted, their space erased, and no column of any table of either
  database, and no file, holds their word; A and B are whole. One checkpoint
  table is left without its space column (a database the second lock has not
  reached): its rows are found by their thread.
"""

from __future__ import annotations

import os
import re
import sqlite3
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from typing import Any

import pytest
from kazma_core.db import row_security
from kazma_core.db.pg_backup import KAZMA_PG_TABLES
from kazma_core.spaces import space_data
from kazma_core.spaces.space_data import PG_KEPT, _pg_table_rule


def _psycopg() -> Any:
    """psycopg, or the test skips: CI's light job does not install it."""
    return pytest.importorskip("psycopg")


def _unruled(tables: list[str], rules: dict[str, Any], kept: dict[str, str]) -> list[str]:
    """The tables the walk has no rule for: neither kept nor a space's."""
    return sorted(t for t in tables if t not in kept and getattr(rules.get(t), "kind", "") != "space")


def _rule_columns(table: str) -> set[str]:
    """The columns a table's space rule names (and a thread)."""
    rule = row_security.RULES[table]
    return {rule.space.partition("->>")[0].strip(), "thread_id"} if rule.kind == "space" else set()


# ── the gate ────────────────────────────────────────────────────────────


def test_every_kazma_postgres_table_has_a_space_rule() -> None:
    assert _unruled(KAZMA_PG_TABLES, row_security.RULES, PG_KEPT) == []
    assert sorted(set(PG_KEPT) - set(KAZMA_PG_TABLES)) == [], "a kept table that is not Kazma's any more"
    kept_but_a_spaces = sorted(t for t in PG_KEPT if row_security.RULES[t].kind == "space")
    assert kept_but_a_spaces == [], "a kept table the second lock says holds a space's rows"
    for table in KAZMA_PG_TABLES:
        assert _pg_table_rule(table, _rule_columns(table), row_security.RULES) is not None, table
    vectors = "kazma_memory_vectors"
    found = _pg_table_rule(vectors, {"id", "tenant_id", "embedding"}, row_security.rules(vectors))
    assert found is not None and (found.how, found.column) == ("column", "tenant_id")
    json_rule = _pg_table_rule("kazma_swarm_tasks", {"id", "metadata"}, row_security.RULES)
    assert json_rule is not None and (json_rule.how, json_rule.column, json_rule.path) == ("json", "metadata",
                                                                                          "tenant_id")


def test_control_a_planted_table_and_an_unkept_one_have_no_rule(monkeypatch) -> None:
    assert _unruled([*KAZMA_PG_TABLES, "kazma_planted"], row_security.RULES, PG_KEPT) == ["kazma_planted"]
    assert _pg_table_rule("kazma_planted", {"tenant_id"}, row_security.RULES) is None
    kept = {name: why for name, why in PG_KEPT.items() if name != "kazma_settings"}
    assert _unruled(KAZMA_PG_TABLES, row_security.RULES, kept) == ["kazma_settings"]
    monkeypatch.setattr(space_data, "PG_KEPT", kept)
    assert space_data._pg_table_rule("kazma_settings", {"key", "value"}, row_security.RULES) is None


def test_the_databases_walked_follow_where_memorys_copies_are(monkeypatch) -> None:
    """Memory's copy at an address of its own is a database of its own;
    pgvector's table in Kazma's database is walked with its tables. Whether
    an address is Kazma's database, when it cannot be told, refuses: the walk
    would read it twice, or not at all."""
    from kazma_core.db import availability, backend
    from kazma_core.memory import backends

    cfg = {"state": {"provider": "postgres", "url": "postgresql://k@db/memory"},
           "vector": {"provider": "pgvector", "url": "postgresql://k@db/kazma", "collection": "kazma_memory"}}
    monkeypatch.setattr(backends, "get_backends_cfg", lambda: cfg)
    monkeypatch.setattr(backend, "is_postgres", lambda: True)
    monkeypatch.setattr(availability, "kazma_database", lambda dsn, **_kw: dsn.endswith("/kazma"))
    parts = space_data._pg_parts()
    assert [(part.name, part.dsn) for part in parts] == [("postgres", ""), ("postgres-memory", "postgresql://k@db/memory")]
    assert parts[0].tables == (*KAZMA_PG_TABLES, backends.pgvector_table(cfg))
    monkeypatch.setattr(availability, "kazma_database", lambda dsn, **_kw: None)
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data._pg_parts()
    assert refused.value.code == "database_unavailable"
    monkeypatch.setattr(backend, "is_postgres", lambda: False)
    monkeypatch.setattr(backends, "get_backends_cfg", lambda: {})
    assert space_data._pg_parts() == []


def test_a_checkpoint_table_without_its_space_column_is_found_by_thread() -> None:
    found = _pg_table_rule("checkpoint_blobs", {"thread_id", "channel", "blob"}, row_security.RULES)
    assert found is not None and found.how == "thread"


# ── on a throwaway Postgres ─────────────────────────────────────────────


#: The checkpoint table left without its space column.
_NO_SPACE_COLUMN = "checkpoint_blobs"


def _with_db(base: str, name: str) -> str:
    return pytest.importorskip("psycopg.conninfo").make_conninfo(base, dbname=name)


@pytest.fixture(scope="module")
def pg_dsn() -> Iterator[str]:
    """A database of this module's own on the throwaway server, every
    Postgres table made by its store's own code."""
    psycopg = _psycopg()
    base = os.environ.get("KAZMA_DATABASE_URL", "")
    if not base or os.environ.get("KAZMA_TEST_ALLOW_REAL_DB") != "1":
        pytest.skip("needs a throwaway Postgres (KAZMA_DATABASE_URL + KAZMA_TEST_ALLOW_REAL_DB=1)")
    name = f"kazma_sd_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    dsn = _with_db(base, name)
    try:
        from kazma_core.db import reference_schema

        reference_schema.make(dsn)
        with psycopg.connect(dsn, autocommit=True) as conn:
            # The space column the second lock's apply adds, on two of the
            # three checkpoint tables (its own default).
            for table in ("checkpoints", "checkpoint_writes"):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS space_id TEXT "
                             f"DEFAULT {row_security._SPACE_DEFAULT_SQL}")
        yield dsn
    finally:
        from kazma_core.db.postgres_pool import reset_postgres_pool

        reset_postgres_pool()
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def pg_world(monkeypatch, tmp_path, pg_dsn):
    """The space world (``tests/_space_world``) on an install whose shared
    state is in the module's database: the settings store there too."""
    from kazma_core.db import availability
    from kazma_core.db.postgres_pool import reset_postgres_pool
    from kazma_core.spaces import preconditions

    from tests._space_world import plant_world

    reset_postgres_pool()
    availability.reset()
    monkeypatch.setenv("KAZMA_DB_BACKEND", "postgres")
    monkeypatch.setenv("KAZMA_DATABASE_URL", pg_dsn)
    # A second person is added here by the test, not by the precondition check.
    monkeypatch.setattr(preconditions, "missing", lambda: [])
    try:
        yield from plant_world(monkeypatch, tmp_path)
    finally:
        reset_postgres_pool()
        availability.reset()


def _allowed(conn: Any, table: str) -> dict[str, str]:
    """A word each ``col IN (...)`` CHECK of *table* takes."""
    out: dict[str, str] = {}
    for (text,) in conn.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = %s::regclass "
                                "AND contype = 'c'", (f'public."{table}"',)).fetchall():
        found = re.search(r"\(?(\w+)\)?(?:::text)? = ANY \(\(?ARRAY\['([^']*)'", text)
        if found:
            out.setdefault(found.group(1), found.group(2))
    return out


def _value(dtype: str, name: str, word: str) -> Any:
    if dtype in ("text", "character varying"):
        return f"{word}-{name}-{uuid.uuid4().hex[:6]}"
    if dtype in ("json", "jsonb"):
        return pytest.importorskip("psycopg.types.json").Jsonb({"w": word})
    if dtype == "bytea":
        return word.encode()
    if dtype in ("integer", "bigint", "smallint"):
        return 1
    if dtype in ("double precision", "real", "numeric"):
        return 1.0
    if dtype == "boolean":
        return False
    if dtype.startswith("timestamp"):
        return datetime.now(UTC)
    return None


def _plant_pg(dsn: str, space: str, word: str, thread: str, ids: dict[str, str]) -> list[str]:
    """*word* in every text column of one row of *space*, in every Postgres
    table that holds a space's rows, the space found by the table's rule.
    *ids*: a table's ``id``, where a SQLite row hangs from it."""
    planted = []
    with _psycopg().connect(dsn, autocommit=True) as conn:
        for table in KAZMA_PG_TABLES:
            if not conn.execute("SELECT to_regclass(%s) IS NOT NULL", (f'public."{table}"',)).fetchone()[0]:
                continue
            columns = conn.execute(
                "SELECT column_name, data_type, column_default FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position", (table,)).fetchall()
            rule = _pg_table_rule(table, {c[0] for c in columns}, row_security.RULES)
            assert rule is not None, table
            if rule.how == "keep":
                continue
            allowed = _allowed(conn, table)
            row: dict[str, Any] = {}
            for name, dtype, default in columns:
                if default and str(default).startswith("nextval("):
                    continue
                value = allowed.get(name) or _value(dtype, name, word)
                if value is not None:
                    row[name] = value
            if rule.how == "column":
                row[rule.column] = space
            elif rule.how == "json":
                row[rule.column] = pytest.importorskip("psycopg.types.json").Jsonb({rule.path: space, "w": word})
            if "thread_id" in row:
                row["thread_id"] = thread
            if table in ids:
                row["id"] = ids[table]
            names = ", ".join(f'"{c}"' for c in row)
            conn.execute(f'INSERT INTO public."{table}" ({names}) VALUES ({", ".join(["%s"] * len(row))})',
                         tuple(row.values()))
            planted.append(table)
    return planted


def _pg_where_word(dsn: str, word: str) -> dict[str, int]:
    """``table:column`` -> rows holding *word*, over every table of the
    database's ``public`` schema."""
    out: dict[str, int] = {}
    with _psycopg().connect(dsn, autocommit=True) as conn:
        for table, column in conn.execute(
                "SELECT c.table_name, c.column_name FROM information_schema.columns c "
                "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
                "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'").fetchall():
            column_text = f'convert_from("{column}", \'UTF8\')' if _is_bytea(conn, table, column) \
                else f'"{column}"::text'
            n = conn.execute(f'SELECT count(*) FROM public."{table}" WHERE {column_text} LIKE %s',
                             (f"%{word}%",)).fetchone()[0]
            if n:
                out[f"{table}:{column}"] = n
    return out


def _is_bytea(conn: Any, table: str, column: str) -> bool:
    return conn.execute("SELECT data_type = 'bytea' FROM information_schema.columns WHERE table_schema = 'public' "
                        "AND table_name = %s AND column_name = %s", (table, column)).fetchone()[0]


@pytest.mark.postgres
def test_a_deleted_persons_space_is_erased_from_postgres_and_sqlite(pg_world, pg_dsn, tmp_path) -> None:
    from kazma_core.spaces import identity, people, threads
    from kazma_core.spaces.scope import OWNER_ACCOUNT_ID

    from tests._space_world import A, B, _plant, _where_word

    assert [part.name for part in space_data._pg_parts()] == ["postgres"]
    person = people.create_person("Mona", "a-long-enough-password", by=OWNER_ACCOUNT_ID)
    mine = person["personal_space"]
    words = dict(pg_world["words"])
    words[mine] = f"plant{mine}{uuid.uuid4().hex[:6]}"
    _plant(mine, words[mine])
    planted: dict[str, list[str]] = {}
    for space, word in words.items():
        thread = f"thread-{space}-pg-{uuid.uuid4().hex[:6]}"
        threads.record_thread(thread, space, OWNER_ACCOUNT_ID)
        # A swarm task is in Postgres here: its pipeline log (SQLite) hangs
        # from its id.
        with closing(sqlite3.connect(str(pg_world["data"] / "pipeline_logs.db"))) as conn:
            task = conn.execute("SELECT correlation_id FROM pipeline_logs WHERE message LIKE ?",
                                (f"%{word}%",)).fetchone()[0]
        planted[space] = _plant_pg(pg_dsn, space, word, thread, {"kazma_swarm_tasks": task})
    space_tables = sorted(t for t in KAZMA_PG_TABLES if t not in PG_KEPT)
    assert planted[A] == [t for t in KAZMA_PG_TABLES if t in planted[A]]
    assert set(planted[A]) == set(space_tables), sorted(set(space_tables) - set(planted[A]))
    # Every Postgres table of the space's holds its word, settings included.
    held = {key.split(":")[0] for key in _pg_where_word(pg_dsn, words[mine])}
    assert set(space_tables) | {"kazma_settings"} <= held, sorted(set(space_tables) - held)

    # A's count and export: its own rows, of both databases.
    counts = space_data.count_space(A)
    assert counts["stores"]["postgres"] == len(planted[A]), counts
    target = tmp_path / "a.zip"
    space_data.export_space(A, target)
    with zipfile.ZipFile(target) as zipped:
        names = zipped.namelist()
        text = "\n".join(zipped.read(name).decode("utf-8", "replace") for name in names)
    assert {f"stores/postgres/{t}.jsonl" for t in planted[A]} <= set(names)
    assert words[A] in text and words[B] not in text and words[mine] not in text

    before = {space: (_where_word(words[space]), _pg_where_word(pg_dsn, words[space])) for space in (A, B)}
    people.delete_person(person["id"], by=OWNER_ACCOUNT_ID)
    erased = space_data.erase_space(mine, by=OWNER_ACCOUNT_ID)
    assert erased["rows"] >= len(planted[mine]), erased
    assert _pg_where_word(pg_dsn, words[mine]) == {}
    assert _where_word(words[mine]) == {}
    assert mine not in identity.read_registry()["spaces"]
    for space in (A, B):
        assert (_where_word(words[space]), _pg_where_word(pg_dsn, words[space])) == before[space], space


@pytest.mark.postgres
def test_control_a_table_with_no_rule_refuses_the_count(pg_world, pg_dsn, monkeypatch) -> None:
    from tests._space_world import A

    monkeypatch.setattr(space_data, "PG_KEPT", {k: v for k, v in PG_KEPT.items() if k != "kazma_settings"})
    with pytest.raises(space_data.SpaceDataRefused) as refused:
        space_data.count_space(A)
    assert refused.value.code == "unknown_table" and "kazma_settings" in str(refused.value)
