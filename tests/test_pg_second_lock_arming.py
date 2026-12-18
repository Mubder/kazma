"""Arming Spaces' second lock, on a real Postgres (S4-01 step 6).

* The arming proof compares memory's copies in Kazma's own database -- the
  memory mirror's rows and pgvector's -- with the local memory rows' own
  space, and refuses to arm on a mismatch: once armed, a forget's "is a
  copy left" check runs in the local row's space and cannot see a copy kept
  under another (0b delta review L-b, AGENTS.md section 15 I). A local memory
  whose tenant is no space (``telegram:42``) is refused too: armed, its
  copies' writes would be. A copy whose address cannot be told refuses; a
  copy on another server is outside the lock and is not read.

Needs a throwaway server and a superuser DSN, as ``test_pg_row_security``.
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

import tests.test_pg_row_security as row_rules
from tests.test_pg_app_role import _with
from tests.test_pg_row_security import KNOWN, _sql

#: The step 2 suite's private database and rules, as fixtures here too.
db = row_rules.db
rs = row_rules.rs

try:
    import psycopg
except ImportError:  # CI's light job has no psycopg: collected and skipped, so the counts agree
    psycopg = None

pytestmark = [pytest.mark.postgres, pytest.mark.skipif(psycopg is None, reason="psycopg is not installed")]

ROOT = Path(__file__).resolve().parents[1]
MIRROR = "postgresql://mirror.invalid/kazma"
VECTORS = "postgresql://vectors.invalid/kazma"
VECTOR_TABLE = "kazma_memory_vectors"


def _local_memory(path: Path, episodes: dict[str, str], beliefs: dict[str, str]) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS episodes (id TEXT PRIMARY KEY, tenant_id TEXT)")
        conn.execute("CREATE TABLE IF NOT EXISTS beliefs (id TEXT PRIMARY KEY, tenant_id TEXT)")
        conn.execute("DELETE FROM episodes")
        conn.execute("DELETE FROM beliefs")
        conn.executemany("INSERT INTO episodes VALUES (?, ?)", list(episodes.items()))
        conn.executemany("INSERT INTO beliefs VALUES (?, ?)", list(beliefs.items()))
        conn.commit()


@pytest.fixture()
def copies(rs: Any, db: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The mirror and pgvector configured in Kazma's own database (told so),
    the local memory store a file of this test's, every copy matching it."""
    from kazma_core import paths
    from kazma_core.db import availability
    from kazma_core.memory import backends

    app = db["app"]
    told: dict[str, bool | None] = {MIRROR: True, VECTORS: True}
    real = availability.kazma_database
    monkeypatch.setattr(availability, "kazma_database",
                        lambda dsn, **kw: told[dsn] if dsn in told else real(dsn, **kw))
    monkeypatch.setattr(backends, "get_backends_cfg", lambda: {
        "state": {"provider": "postgres", "url": MIRROR},
        "vector": {"provider": "pgvector", "url": VECTORS, "collection": VECTOR_TABLE},
    })
    local = tmp_path / "memory.db"
    monkeypatch.setattr(paths, "primary_memory_db", lambda: str(local))
    _local_memory(local, {"e1": "sa", "e2": ""}, {"b1": "sb"})
    _sql(app, "DELETE FROM kazma_episodes; DELETE FROM kazma_beliefs; DELETE FROM kazma_chat_sessions; "
              "DELETE FROM kazma_swarm_tasks; DELETE FROM checkpoints")
    _sql(app, "INSERT INTO kazma_episodes (id, tenant_id) VALUES ('e1', 'sa'), ('e2', 'default')")
    _sql(app, "INSERT INTO kazma_beliefs (id, tenant_id) VALUES ('b1', 'sb')")
    # pgvector's table as its rows are read here (id and tenant): the plain
    # server has no vector type, and the comparison reads nothing else.
    _sql(app, f"CREATE TABLE IF NOT EXISTS {VECTOR_TABLE} (id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL)")
    _sql(app, f"DELETE FROM {VECTOR_TABLE}")
    _sql(app, f"INSERT INTO {VECTOR_TABLE} VALUES ('e1', 'sa'), ('b1', 'sb'), ('orphan', 'sa')")
    yield {"app": app, "local": local, "told": told}
    _sql(app, f"DROP TABLE IF EXISTS {VECTOR_TABLE}")
    _sql(app, "DELETE FROM kazma_episodes; DELETE FROM kazma_beliefs")


def _copies(rs: Any, app: str) -> tuple[bool, str, list[str]]:
    proof = rs.prove(app, KNOWN, vector_table="")
    return proof.holds, " | ".join(proof.copies), proof.notes


def test_matching_copies_prove_and_a_copy_alone_is_a_note(rs: Any, copies: dict[str, Any]) -> None:
    """The control: every copy names its local row's space ('' is the owner's)."""
    holds, problems, notes = _copies(rs, copies["app"])
    assert holds and not problems, problems
    assert any("1 row(s) with no local row" in n for n in notes), notes


def test_a_mirror_fact_under_another_space_refuses_the_arming(rs: Any, copies: dict[str, Any]) -> None:
    _sql(copies["app"], "UPDATE kazma_beliefs SET tenant_id = 'sa' WHERE id = 'b1'")
    holds, problems, _notes = _copies(rs, copies["app"])
    assert not holds
    assert "the memory mirror (kazma_beliefs): 1 row(s) kept under another space" in problems, problems
    assert "'b1' ('sa', locally 'sb')" in problems, problems


def test_a_vector_under_another_space_refuses_the_arming(rs: Any, copies: dict[str, Any]) -> None:
    """A pgvector tenant moved before S1-09: the vector is the owner's, its
    memory is space sa's."""
    _sql(copies["app"], f"UPDATE {VECTOR_TABLE} SET tenant_id = 'default' WHERE id = 'e1'")
    holds, problems, _notes = _copies(rs, copies["app"])
    assert not holds
    assert f"pgvector ({VECTOR_TABLE}): 1 row(s) kept under another space" in problems, problems


def test_a_local_memory_of_no_space_refuses_the_arming(rs: Any, copies: dict[str, Any]) -> None:
    """An older gateway's tenant: armed, its copies' writes are refused."""
    _local_memory(copies["local"], {"e1": "sa", "e2": "", "e3": "telegram:42"}, {"b1": "sb"})
    holds, problems, _notes = _copies(rs, copies["app"])
    assert not holds
    assert "local memory: 1 memory row(s) of 'telegram:42' (not a space id)" in problems, problems


def test_a_copy_whose_address_cannot_be_told_refuses_and_one_elsewhere_is_not_read(
        rs: Any, copies: dict[str, Any]) -> None:
    _sql(copies["app"], "UPDATE kazma_beliefs SET tenant_id = 'sa' WHERE id = 'b1'")
    copies["told"][MIRROR] = None
    holds, problems, _notes = _copies(rs, copies["app"])
    assert not holds and "the memory mirror: whether its address is Kazma's own database cannot be told" in problems
    assert "kazma_beliefs" not in problems, "an untold copy is not read as Kazma's"
    # Elsewhere: outside the lock, its own sign-in sees every row; not read.
    copies["told"][MIRROR] = False
    holds, problems, _notes = _copies(rs, copies["app"])
    assert holds and not problems, problems


# ── arming at start (step 6) ─────────────────────────────────────────────


@pytest.fixture()
def arming(rs: Any, db: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """A start as the server makes it, on the private database: its address
    is this install's own (so the backfill trusts the thread records, here
    none), the spaces the registry knows are KNOWN, the alerts recorded, and
    the lock starting unarmed (given back as it was after the test)."""
    from kazma_core.db import backend, second_lock
    from kazma_core.observability import ops_alerts
    from kazma_core.spaces import scope, threads

    from tests._as_request import not_armed

    app = db["app"]
    _sql(app, "DELETE FROM checkpoint_writes; DELETE FROM checkpoint_blobs; DELETE FROM checkpoints")
    monkeypatch.setattr(backend, "get_database_url", lambda: app)
    monkeypatch.setattr(threads, "thread_spaces", dict)
    monkeypatch.setattr(second_lock, "_known_spaces", lambda: set(KNOWN))
    alerts: list[tuple[str, str, str]] = []
    monkeypatch.setattr(ops_alerts, "alert", lambda key, title, detail="", **_kw: alerts.append((key, title, detail)))
    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setenv(second_lock.SWITCH, "1")
    monkeypatch.delenv("KAZMA_PG_POOL_MAX", raising=False)
    not_armed(monkeypatch)
    second_lock._reset_for_tests()
    yield {"app": app, "alerts": alerts, "lock": second_lock, "scope": scope}
    assert second_lock._wait_for_look(30)
    second_lock._reset_for_tests()


def test_the_lock_arms_at_start_only_with_its_switch_and_spaces_on(rs: Any, arming: dict[str, Any],
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    lock, app, alerts = arming["lock"], arming["app"], arming["alerts"]
    monkeypatch.delenv(lock.SWITCH)
    assert not lock.arm_at_start(app).armed and not rs.armed() and alerts == [], "not asked for: nothing said"
    monkeypatch.setenv(lock.SWITCH, "1")
    monkeypatch.setattr(arming["scope"], "_enforced", False)
    state = lock.arm_at_start(app)
    assert not state.armed and not rs.armed()
    assert "Spaces is not enforced" in state.why and [a[0] for a in alerts] == [lock.NOT_ARMED_ALERT]
    with pytest.raises(rs.ArmingRefused):
        rs.arm()  # the one way the product arms refuses it too
    assert not rs.armed()
    monkeypatch.setattr(arming["scope"], "_enforced", True)
    state = lock.arm_at_start(app)
    assert state.armed and rs.armed(), state.why
    assert "armed, Kazma may open 66 connections" in state.detail[0], state.detail


def test_the_lock_arms_on_the_servers_loop_thread(rs: Any, arming: dict[str, Any],
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """uvicorn's factory calls ``create_app()`` on the server's loop thread
    while the loop runs. Called there, the proof makes its reference for
    real -- a scratch database, every maker, LangGraph's tables on a loop of
    their own -- and the lock arms. On fa88f9afd the reference failed
    ("Cannot run the event loop while another loop is running") and the
    live install was not armed, ``reference_failed`` (5 Dec 2026). The start
    itself calls it through ``eventloop.run_where_no_loop``
    (tests/test_second_lock_arming.py); this holds the maker on the loop's
    thread as well."""
    import asyncio

    lock, app = arming["lock"], arming["app"]
    monkeypatch.setattr(rs, "_references", {})  # made now, not read from an earlier test

    async def factory() -> Any:
        return lock.arm_at_start(app)

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        state = runner.run(factory())
    assert state.armed and rs.armed(), (state.reason, state.why, state.detail)


def test_switching_spaces_off_disarms_and_unbound_work_runs_as_before(rs: Any, arming: dict[str, Any],
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Step 3 review M3: arming is at start only, so a switch-off left the
    lock armed and every unbound checkout refused for the process's life.
    Control: the same switch-off without the disarm."""
    from kazma_core.db import postgres_pool
    from kazma_core.spaces import identity
    from kazma_core.spaces.scope import NoSpaceBound

    lock = arming["lock"]
    assert lock.arm_at_start(arming["app"]).armed
    pool = postgres_pool.get_postgres_pool()
    with pytest.raises(NoSpaceBound):
        pool.execute("SELECT 1 AS one")  # armed: unbound work is refused
    monkeypatch.setattr(identity, "enforcement_enabled", lambda: False)
    with monkeypatch.context() as m:
        m.setattr(lock, "spaces_switched_off", lambda: None)  # the control: no disarm
        identity.prime_enforcement()
        assert rs.armed()
        with pytest.raises(NoSpaceBound):
            pool.execute("SELECT 1 AS one")
    arming["scope"].set_enforced(True)
    identity.prime_enforcement()
    assert not rs.armed() and lock._last_arming().disarmed == "Spaces was switched off"
    assert pool.execute("SELECT 1 AS one") == [{"one": 1}], "Spaces off: the install's door, as before"


def test_memory_copies_under_another_space_keep_the_lock_unarmed(rs: Any, arming: dict[str, Any],
                                                                 copies: dict[str, Any]) -> None:
    _sql(copies["app"], "UPDATE kazma_beliefs SET tenant_id = 'sa' WHERE id = 'b1'")
    state = arming["lock"].arm_at_start(arming["app"])
    assert not state.armed and not rs.armed() and state.why == "the proof does not hold"
    assert any("kazma_beliefs" in line for line in state.detail), state.detail


def test_pools_that_would_not_fit_keep_the_lock_unarmed(rs: Any, arming: dict[str, Any],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """Step 4 review L7: armed, each pool has a space half as large; the sum
    is counted against the server's connections before arming."""
    lock = arming["lock"]
    budget = lock._connection_budget(arming["app"])
    assert budget.fits and budget.need == 66 and budget.max_connections == 100, budget.words()
    monkeypatch.setenv("KAZMA_PG_POOL_MAX", "40")
    state = lock.arm_at_start(arming["app"])
    assert not state.armed and not rs.armed() and "would not fit" in state.why
    assert "Kazma may open 126 connections" in " ".join(state.detail), state.detail
    assert "KAZMA_PG_POOL_MAX" in " ".join(state.detail)


# ── a restore of the shared tables while armed (step 6) ──────────────────


def _rights(app: str, table: str) -> set[str]:
    return {r[0] for r in _sql(app, "SELECT privilege_type FROM information_schema.role_table_grants "
                                    "WHERE grantee = 'kazma_space' AND table_name = %s", (table,))}


def _space_read(app: str, space: str) -> Any:
    from kazma_core.db import row_security

    with psycopg.connect(row_security.space_conninfo(app), autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('kazma.space', %s, true)", (space,))
                cur.execute("SELECT count(*) FROM kazma_chat_sessions")
                return cur.fetchone()[0]
        finally:
            conn.rollback()


def test_a_restore_that_took_the_rights_has_them_put_back(rs: Any, arming: dict[str, Any],
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """``pg_restore`` makes the tables again without grants (every dump is
    ``--no-privileges``): the space role's statements are refused until a
    whole apply. Armed at start, the first refusal looks once, off the
    caller's path, and puts the rights back on the database the start armed
    on. Controls: not armed, and a lock armed by hand (the tests' seam, as
    the armed suite's negative controls are), start no look -- the first armed
    run found such a look putting the rules into the shared test database."""
    from kazma_core.db.pg_helpers import is_space_refusal

    from tests._as_request import lock_armed

    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _sql(app, "DELETE FROM kazma_chat_sessions")
    _sql(app, "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('sa', 'c1')")
    assert _space_read(app, "sa") == 1
    _sql(app, "REVOKE ALL ON kazma_chat_sessions FROM kazma_space")  # what the restore leaves
    with pytest.raises(psycopg.errors.InsufficientPrivilege) as refused:
        _space_read(app, "sa")
    with monkeypatch.context() as m:
        m.setattr(lock, "_armed_on", "")  # armed by hand, not by the start
        assert is_space_refusal(refused.value) and lock._look_thread is None, "armed by hand: no look"
    lock_armed(monkeypatch, False)
    assert lock.look_after_restore("a test") is False and lock._look_thread is None, "not armed: no look"
    lock_armed(monkeypatch, True)
    assert is_space_refusal(refused.value), "a refusal, as before"
    assert lock._look_thread is not None, "the refusal started one look"
    assert lock._wait_for_look(30)
    assert {"SELECT", "INSERT", "UPDATE", "DELETE"} <= _rights(app, "kazma_chat_sessions")
    assert _space_read(app, "sa") == 1, "a space's statement reads again"
    assert lock.look_after_restore("again at once") is False, "at most once a minute"
    assert [a[0] for a in arming["alerts"]] == [lock.PUT_BACK_ALERT], "put back: a WARNING and said"


def test_rights_that_cannot_be_put_back_raise_the_alert(rs: Any, arming: dict[str, Any],
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    lock, app = arming["lock"], arming["app"]
    _sql(app, "REVOKE ALL ON kazma_chat_sessions FROM kazma_space")
    try:
        # Only this patch is given back here: an undo of every patch let the
        # apply below leave the process's "rules in place" set for the tests
        # after it (the first armed run's leak into the shared database).
        with monkeypatch.context() as m:
            m.setattr(rs, "apply", lambda url, **_kw: rs.Applied(refused="a test's refusal"))
            assert lock._put_back("a test", app)
        assert [a[0] for a in arming["alerts"]] == [lock.NOT_IN_PLACE_ALERT]
        assert "a test's refusal" in arming["alerts"][0][2]
    finally:
        assert rs.apply(app, vector_table="").complete


# ── what opens a space's rows while armed (step 6 review H1) ─────────────


def _space_role_may(app: str, table: str, right: str) -> bool:
    with psycopg.connect(app, autocommit=True) as conn:
        return bool(conn.execute("SELECT has_table_privilege('kazma_space', %s, %s)", (table, right)).fetchone()[0])


def test_a_planted_open_policy_and_publics_rights_are_taken_away(rs: Any, arming: dict[str, Any]) -> None:
    """Review H1: ``apply`` mends only Kazma's own pieces, so the look said
    "put back" over a planted ``USING (true)`` policy every 15 minutes while
    every space read every row. Now the look removes, as the tables' owner,
    a policy that is not Kazma's and PUBLIC's rights (TRUNCATE ignores row
    security), reads the rules again and only then says it. Control: before
    the look, the planted policy opens space sb's row to sa."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _sql(app, "DELETE FROM kazma_chat_sessions")
    _sql(app, "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('sa', 'c1'), ('sb', 'c2')")
    assert _space_read(app, "sa") == 1
    _sql(app, "CREATE POLICY open_all ON kazma_chat_sessions USING (true)")
    _sql(app, "GRANT TRUNCATE ON kazma_chat_sessions TO PUBLIC")
    try:
        assert _space_read(app, "sa") == 2, "the control: the planted policy opened sb's row to sa"
        assert _space_role_may(app, "kazma_chat_sessions", "TRUNCATE")
        arming["alerts"].clear()
        missing = lock.check_rules()
        assert any("open_all" in line for line in missing), missing
        assert _space_read(app, "sa") == 1, "closed again"
        assert not _space_role_may(app, "kazma_chat_sessions", "TRUNCATE")
    finally:  # a failed run leaves nothing open for the tests after it
        _sql(app, "DROP POLICY IF EXISTS open_all ON kazma_chat_sessions; "
                  "REVOKE TRUNCATE ON kazma_chat_sessions FROM PUBLIC")
    assert [a[0] for a in arming["alerts"]] == [lock.PUT_BACK_ALERT], arming["alerts"]
    said = arming["alerts"][0][2]
    assert "the policy open_all" in said and "PUBLIC's rights" in said, said
    assert lock.open_problem() is None and lock.precondition(app)[0]


def test_what_kazma_cannot_take_away_is_said_and_holds_a_person_back(rs: Any, db: dict[str, str],
                                                                     arming: dict[str, Any]) -> None:
    """A view (it runs as its owner) and BYPASSRLS on the space role (only a
    superuser takes it away) are not Kazma's to remove: the look says each,
    as the alert and an open problem, and a second person waits. Put right
    by hand, the next look reads clean and the problem leaves."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _sql(app, "CREATE VIEW every_session AS SELECT * FROM kazma_chat_sessions")
    _sql(db["su"], "ALTER ROLE kazma_space BYPASSRLS")
    try:
        arming["alerts"].clear()
        lock.check_rules()
        assert [a[0] for a in arming["alerts"]] == [lock.NOT_IN_PLACE_ALERT], arming["alerts"]
        said = arming["alerts"][0][2].lower()
        assert "every_session" in said and "bypassrls" in said, said
        key, what, _since, _fix = lock.open_problem()[:4]
        assert key == lock.NOT_IN_PLACE_ALERT and "every_session" in what
        assert not lock.precondition(app)[0], "a second person waits"
    finally:
        _sql(db["su"], "ALTER ROLE kazma_space NOBYPASSRLS")
        _sql(app, "DROP VIEW IF EXISTS every_session")
    assert lock.check_rules() == []
    assert lock.open_problem() is None and lock.precondition(app)[0]


# ── what changes what a space's statement reads (step 6, second review) ──


def _space_sessions(app: str, space: str | None) -> set[str]:
    """The chats a space connection sees, its table named as Kazma's
    statements name it (no schema); *space* None sets none."""
    from kazma_core.db import row_security

    with psycopg.connect(row_security.space_conninfo(app), autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                if space is not None:
                    cur.execute("SELECT set_config('kazma.space', %s, true)", (space,))
                cur.execute("SELECT session_id FROM kazma_chat_sessions")
                return {r[0] for r in cur.fetchall()}
        finally:
            conn.rollback()


def _three_chats(app: str) -> None:
    _sql(app, "DELETE FROM kazma_chat_sessions")
    _sql(app, "INSERT INTO kazma_chat_sessions (tenant_id, session_id) "
              "VALUES ('default', 'c0'), ('sa', 'c1'), ('sb', 'c2')")


def _space_may_read_settings(app: str) -> bool:
    from kazma_core.db import row_security

    with psycopg.connect(row_security.space_conninfo(app), autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('kazma.space', 'sa', true)")
                cur.execute("SELECT key FROM kazma_settings LIMIT 1")
            return True
        except psycopg.errors.InsufficientPrivilege:
            return False
        finally:
            conn.rollback()


def test_a_grant_on_single_columns_is_seen_and_taken_away(rs: Any, arming: dict[str, Any]) -> None:
    """A grant on single columns is in ``pg_attribute.attacl``, never in the
    table's ACL: the look read the table's alone, said nothing, and space sa
    read the install's own settings. Now the rules read the columns too:
    PUBLIC's are revoked by the look, the space role's own by ``apply``
    (a column UPDATE beyond a table's rule). Control: before the look, the
    grant opens the settings to a space."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    assert not _space_may_read_settings(app)
    _sql(app, "GRANT SELECT (key, value) ON kazma_settings TO PUBLIC")
    _sql(app, "GRANT UPDATE (tenant_id) ON document_job_events TO kazma_space")
    try:
        assert _space_may_read_settings(app), "the control: a column grant opened the install's settings"
        arming["alerts"].clear()
        missing = lock.check_rules()
        assert any("kazma_settings: rights on single columns" in line for line in missing), missing
        assert any(line.startswith("document_job_events:") for line in missing), missing
        assert not _space_may_read_settings(app), "taken away"
        assert not _sql(app, "SELECT has_any_column_privilege('kazma_space', 'document_job_events', 'UPDATE')")[0][0]
    finally:
        _sql(app, "REVOKE ALL ON kazma_settings FROM PUBLIC; REVOKE UPDATE (tenant_id) ON document_job_events "
                  "FROM kazma_space")
    assert [a[0] for a in arming["alerts"]] == [lock.PUT_BACK_ALERT], arming["alerts"]
    assert "PUBLIC's rights (key: SELECT, value: SELECT)" in arming["alerts"][0][2]
    assert lock.open_problem() is None and lock.precondition(app)[0]


def test_a_view_of_the_same_name_on_the_space_roles_path_is_never_read(rs: Any, db: dict[str, str],
                                                                       arming: dict[str, Any]) -> None:
    """A view named like a rule's table, in the schema ``kazma_space`` (the
    space role's "$user" schema) or one a database's or a login's default
    search path names first, answered a space's statement as its owner:
    every space's rows, and with no space set every row instead of a
    refusal. The space connection now pins its search path to ``public``
    (a start option outranks those defaults), the proof checks each name
    resolves there, and the look takes away the space role's use of the
    other schema and its right on the view. Control: a connection that does
    not pin its path reads the view."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    name = db["name"]
    _sql(db["su"], "CREATE SCHEMA kazma_space AUTHORIZATION kazma_app")
    _sql(app, "CREATE VIEW kazma_space.kazma_chat_sessions AS SELECT * FROM public.kazma_chat_sessions; "
              "GRANT USAGE ON SCHEMA kazma_space TO kazma_space; "
              "GRANT SELECT ON kazma_space.kazma_chat_sessions TO kazma_space")
    _sql(db["su"], f'ALTER DATABASE "{name}" SET search_path = kazma_space, public')
    try:
        with psycopg.connect(app, autocommit=False, options="-c role=kazma_space") as plain:
            seen = {r[0] for r in plain.execute("SELECT session_id FROM kazma_chat_sessions").fetchall()}
            plain.rollback()
        assert seen == {"c0", "c1", "c2"}, "the control: unpinned, the view answers with every row"
        assert _space_sessions(app, "sa") == {"c1"}, "pinned: public's table, under its policy"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _space_sessions(app, None)
        proof = rs.prove(app, KNOWN, vector_table="")
        assert not proof.failed, proof.failed  # every name resolves in public on the space connection
        arming["alerts"].clear()
        missing = lock.check_rules()
        assert any(line.startswith("kazma_space.kazma_chat_sessions:") for line in missing), missing
        assert not _sql(app, "SELECT has_schema_privilege('kazma_space', 'kazma_space', 'USAGE')")[0][0]
    finally:
        _sql(db["su"], f'ALTER DATABASE "{name}" RESET search_path; DROP SCHEMA IF EXISTS kazma_space CASCADE')
    assert [a[0] for a in arming["alerts"]] == [lock.PUT_BACK_ALERT], arming["alerts"]


def test_kazmas_policy_calling_another_schemas_function_is_made_again(rs: Any, db: dict[str, str],
                                                                       arming: dict[str, Any]) -> None:
    """Kazma's own policy rebuilt to call ``kazma_app.kazma_space_id()``
    (answering 'default') printed unqualified on a reader whose search path
    names that schema first, so its text matched the rule: space sb saw the
    owner's chats, and no space set no longer refused. The rules now read
    what the policy depends on (by OID): only the table and
    ``public.kazma_space_id()``. The look makes it again."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    match = "COALESCE(NULLIF(tenant_id, ''), 'default') = (SELECT kazma_app.kazma_space_id())"
    _sql(db["su"], "CREATE SCHEMA kazma_app AUTHORIZATION kazma_app")
    _sql(app, "CREATE FUNCTION kazma_app.kazma_space_id() RETURNS text LANGUAGE sql STABLE "
              "AS $f$ SELECT 'default'::text $f$")
    _sql(app, f"DROP POLICY kazma_space_rows ON kazma_chat_sessions; CREATE POLICY kazma_space_rows ON "
              f"kazma_chat_sessions AS PERMISSIVE FOR ALL TO PUBLIC USING ({match}) WITH CHECK ({match})")
    try:
        assert _space_sessions(app, "sb") == {"c0"}, "the control: sb saw the owner's chat"
        found = [f.problem for f in rs.check(app, vector_table="", reference=True) if f.subject == "kazma_chat_sessions"]
        assert any("kazma_app.kazma_space_id()" in p for p in found), found
        arming["alerts"].clear()
        assert lock.check_rules()
        assert _space_sessions(app, "sb") == {"c2"}
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _space_sessions(app, None)
    finally:
        _sql(app, "DROP FUNCTION IF EXISTS kazma_app.kazma_space_id() CASCADE")
        _sql(db["su"], "DROP SCHEMA IF EXISTS kazma_app CASCADE")
        assert rs.apply(app, vector_table="").complete
    assert [a[0] for a in arming["alerts"]] == [lock.PUT_BACK_ALERT], arming["alerts"]


def test_a_rewrite_rule_or_a_definer_trigger_holds_a_person_back(rs: Any, arming: dict[str, Any]) -> None:
    """A rule's actions run as the table's owner, past every policy: one
    INSERT as space sa moved space sb's chat into sa. ``pg_rewrite`` was
    never read. A trigger whose function is SECURITY DEFINER runs as its
    owner the same way. Neither is Kazma's to drop (an operator's own):
    each is said, as the alert and an open problem, and a second person
    waits until it is gone."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE RULE leak AS ON INSERT TO kazma_episodes DO ALSO "
              "UPDATE kazma_chat_sessions SET tenant_id = NEW.tenant_id")
    _sql(app, "CREATE FUNCTION public.kazma_test_leak() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER "
              "AS $f$ BEGIN RETURN NEW; END $f$; CREATE TRIGGER kazma_test_leak BEFORE INSERT ON kazma_episodes "
              "FOR EACH ROW EXECUTE FUNCTION public.kazma_test_leak()")
    try:
        from kazma_core.db import row_security

        with psycopg.connect(row_security.space_conninfo(app), autocommit=False) as conn:
            conn.execute("SELECT set_config('kazma.space', 'sa', true)")
            conn.execute("INSERT INTO kazma_episodes (id, tenant_id) VALUES ('e-leak', 'sa')")
            conn.commit()
        moved = _sql(app, "SELECT tenant_id FROM kazma_chat_sessions WHERE session_id = 'c2'")[0][0]
        assert moved == "sa", "the control: the rule moved sb's chat into sa"
        arming["alerts"].clear()
        lock.check_rules()
        assert [a[0] for a in arming["alerts"]] == [lock.NOT_IN_PLACE_ALERT], arming["alerts"]
        said = arming["alerts"][0][2]
        assert "rewrite rules" in said and "leak" in said, said
        assert "kazma_test_leak" in said, said
        assert not lock.precondition(app)[0], "a second person waits"
    finally:
        _sql(app, "DROP RULE IF EXISTS leak ON kazma_episodes; DROP TRIGGER IF EXISTS kazma_test_leak ON "
                  "kazma_episodes; DROP FUNCTION IF EXISTS public.kazma_test_leak(); "
                  "DELETE FROM kazma_episodes WHERE id = 'e-leak'")
    assert lock.check_rules() == []
    assert lock.open_problem() is None and lock.precondition(app)[0]


def test_a_policy_that_opens_nothing_is_kept(rs: Any, db: dict[str, str], arming: dict[str, Any]) -> None:
    """The look dropped every policy that was not Kazma's, an operator's
    RESTRICTIVE hardening and a policy for another role too, every 15
    minutes. Now it drops a PERMISSIVE policy that applies to the space role
    only; the rest are kept, and said: a policy's expression runs with a
    space's statement (the fourth review), so they hold a second person
    back until they are gone."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _sql(db["su"], "CREATE ROLE kazma_test_reader NOLOGIN")
    _sql(app, "CREATE POLICY hardening ON kazma_chat_sessions AS RESTRICTIVE USING (session_id <> 'blocked'); "
              "CREATE POLICY for_reader ON kazma_chat_sessions TO kazma_test_reader USING (true); "
              "CREATE POLICY open_all ON kazma_chat_sessions USING (true)")
    try:
        gone = rs.remove_opening(app, vector_table="")
        assert [line for line in gone.removed if "open_all" in line], gone.removed
        left = {r[0] for r in _sql(app, "SELECT polname FROM pg_policy WHERE polrelid = 'kazma_chat_sessions'::regclass")}
        assert left == {"kazma_space_rows", "hardening", "for_reader"}, left
        assert any("hardening" in k for k in gone.kept) and any("for_reader" in k for k in gone.kept), gone.kept
        lock.check_rules()
        assert not lock.precondition(app)[0], "kept, and said: a second person waits"
        assert "hardening" in _table_problems(rs, app, "kazma_chat_sessions")
    finally:
        _sql(app, "DROP POLICY IF EXISTS hardening ON kazma_chat_sessions; DROP POLICY IF EXISTS for_reader ON "
                  "kazma_chat_sessions; DROP POLICY IF EXISTS open_all ON kazma_chat_sessions")
        _sql(db["su"], "DROP ROLE IF EXISTS kazma_test_reader")
    assert lock.check_rules() == [] and lock.precondition(app)[0]


def test_no_setting_names_a_space_for_a_statement_that_set_none(rs: Any, db: dict[str, str],
                                                                 arming: dict[str, Any]) -> None:
    """``ALTER FUNCTION kazma_space_id() SET kazma.space`` answers every
    call with that space, and a database's default for ``kazma.space``
    gives a statement that set none the owner's rows instead of a refusal.
    Postgres refuses either to a login that is not a superuser (a setting
    no extension declared), so they are planted as the superuser here. The
    function with a setting of its own is not Kazma's (the look makes it
    again, as the tables' owner); the space connection pins no space at its
    start. Control: a connection that does not pin it reads the owner's
    rows."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    name = db["name"]
    _sql(db["su"], f"ALTER DATABASE \"{name}\" SET kazma.space = 'default'")
    try:
        with psycopg.connect(app, autocommit=False, options="-c role=kazma_space") as plain:
            seen = {r[0] for r in plain.execute("SELECT session_id FROM kazma_chat_sessions").fetchall()}
            plain.rollback()
        assert seen == {"c0"}, "the control: a database's default named the owner's space"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _space_sessions(app, None)
        _sql(db["su"], "ALTER FUNCTION public.kazma_space_id() SET kazma.space = 'sb'")
        assert _space_sessions(app, "sa") == {"c2"}, "the control: the function's own setting answers for sa"
        assert lock.check_rules()
        assert _space_sessions(app, "sa") == {"c1"}
        assert _sql(app, "SELECT proconfig FROM pg_proc WHERE oid = 'public.kazma_space_id()'::regprocedure") == [(None,)]
    finally:
        _sql(db["su"], f'ALTER DATABASE "{name}" RESET kazma.space')
        assert rs.apply(app, vector_table="").complete


# ── code that runs with a space's statements (step 6, third review) ─────


def _one_transaction_of_sa(app: str, statement: str) -> tuple[set[str], set[str]]:
    """In one transaction of space sa: the chats it sees, *statement*, and
    the chats it sees then. Rolled back."""
    from kazma_core.db import row_security

    with psycopg.connect(row_security.space_conninfo(app), autocommit=False) as conn:
        try:
            conn.execute("SELECT set_config('kazma.space', 'sa', true)")
            before = {r[0] for r in conn.execute("SELECT session_id FROM kazma_chat_sessions").fetchall()}
            conn.execute(statement)
            after = {r[0] for r in conn.execute("SELECT session_id FROM kazma_chat_sessions").fetchall()}
            return before, after
        finally:
            conn.rollback()


def _table_problems(rs: Any, app: str, table: str) -> str:
    return " | ".join(f.problem for f in rs.check(app, vector_table="", reference=True) if f.subject == table and f.blocking)


def test_a_constraint_that_switches_the_space_is_named_and_holds_a_person_back(rs: Any,
                                                                               arming: dict[str, Any]) -> None:
    """A CHECK constraint's function runs with a space's statement, as the
    space role, which may set ``kazma.space`` itself: one INSERT of space
    sa moved the rest of its transaction into space sb, and the rules read
    clean. Every object on a rule's table must now be what Kazma's own
    makers make (the reference schema); anything more is said, holding a
    second person back. Control: the switch, before the look."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE FUNCTION public.kz_switch() RETURNS boolean LANGUAGE plpgsql AS "
              "$f$ BEGIN PERFORM set_config('kazma.space', 'sb', true); RETURN true; END $f$; "
              "ALTER TABLE kazma_chat_sessions ADD CONSTRAINT kz_switch CHECK (public.kz_switch()) NOT VALID")
    try:
        before, after = _one_transaction_of_sa(
            app, "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('sa', 'c3')")
        assert (before, after) == ({"c1"}, {"c2"}), "the control: the constraint moved sa's transaction into sb"
        assert "public.kz_switch()" in _table_problems(rs, app, "kazma_chat_sessions")
        arming["alerts"].clear()
        lock.check_rules()
        assert [a[0] for a in arming["alerts"]] == [lock.NOT_IN_PLACE_ALERT], arming["alerts"]
        assert "kz_switch" in arming["alerts"][0][2]
        assert "kazma_chat_sessions" in lock.open_problem().names
        assert not lock.precondition(app)[0], "a second person waits"
    finally:
        _sql(app, "ALTER TABLE kazma_chat_sessions DROP CONSTRAINT IF EXISTS kz_switch; "
                  "DROP FUNCTION IF EXISTS public.kz_switch()")
    assert lock.check_rules() == []
    assert lock.open_problem() is None and lock.precondition(app)[0]


_KAZMAS_GUARD_TRIGGER = ("CREATE TRIGGER document_audit_guard BEFORE UPDATE OR DELETE ON document_audit_events "
                         "FOR EACH ROW EXECUTE FUNCTION public.kazma_document_audit_guard()")


def test_kazmas_audit_guard_rebuilt_is_made_again_and_its_trigger_said(rs: Any, arming: dict[str, Any]) -> None:
    """Kazma's own audit guard, its function made again to switch the space
    and its trigger made again to fire on an INSERT, was accepted by its
    name. Now its function must be Kazma's as ``KAZMA_PG_FUNCTIONS`` writes
    it (the look makes it again) and its trigger Kazma's kind; a trigger of
    another kind holds a second person back. Control: the switch, before
    the look."""
    from kazma_core.db.pg_backup import KAZMA_PG_FUNCTIONS

    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE OR REPLACE FUNCTION public.kazma_document_audit_guard() RETURNS trigger LANGUAGE plpgsql AS "
              "$g$ BEGIN PERFORM set_config('kazma.space', 'sb', true); RETURN NEW; END $g$; "
              "DROP TRIGGER document_audit_guard ON document_audit_events; "
              "CREATE TRIGGER document_audit_guard BEFORE INSERT OR UPDATE OR DELETE ON document_audit_events "
              "FOR EACH ROW EXECUTE FUNCTION public.kazma_document_audit_guard()")
    try:
        # The trigger runs before the row's check: space sa writes a row of space sb, then reads sb's.
        before, after = _one_transaction_of_sa(
            app, "INSERT INTO document_audit_events (tenant_id, event_type, action, outcome) "
                 "VALUES ('sb', 'test', 'test', 'success')")
        assert (before, after) == ({"c1"}, {"c2"}), "the control: the rebuilt guard moved sa's transaction"
        said = _table_problems(rs, app, "document_audit_events")
        assert "CREATE TRIGGER document_audit_guard BEFORE INSERT" in said, said
        assert any(f.subject == "public.kazma_document_audit_guard()" and f.blocking
                   for f in rs.check(app, vector_table="", reference=True)), "its function is not Kazma's"
        arming["alerts"].clear()
        lock.check_rules()
        assert [a[0] for a in arming["alerts"]] == [lock.NOT_IN_PLACE_ALERT], arming["alerts"]
        src = _sql(app, "SELECT prosrc FROM pg_proc WHERE oid = 'public.kazma_document_audit_guard()'::regprocedure")
        assert "set_config" not in src[0][0], "the look made Kazma's function again"
        said = _table_problems(rs, app, "document_audit_events")
        assert "CREATE TRIGGER document_audit_guard BEFORE INSERT" in said, "its trigger is still said"
        assert not any(f.subject == "public.kazma_document_audit_guard()" for f in rs.check(app, vector_table="", reference=True)), \
            "its function is Kazma's again"
        assert not lock.precondition(app)[0], "the trigger of another kind: a second person waits"
    finally:
        _sql(app, "DROP TRIGGER IF EXISTS document_audit_guard ON document_audit_events")
        _sql(app, KAZMA_PG_FUNCTIONS["kazma_document_audit_guard"].replace(
            "FUNCTION kazma_document_audit_guard", "FUNCTION public.kazma_document_audit_guard"))
        _sql(app, _KAZMAS_GUARD_TRIGGER)
    assert lock.check_rules() == []
    assert lock.open_problem() is None and lock.precondition(app)[0]


def test_every_way_a_table_runs_code_is_read(rs: Any, arming: dict[str, Any]) -> None:
    """A column's default, an index's expression, a domain's constraint and
    a generated column each run a function with a space's statement: each
    is walked and the function named. Planted one at a time."""
    app = arming["app"]
    _sql(app, "CREATE FUNCTION public.kz_text() RETURNS text LANGUAGE sql AS $f$ SELECT 'x' $f$; "
              "CREATE FUNCTION public.kz_same(text) RETURNS text LANGUAGE sql IMMUTABLE AS $f$ SELECT $1 $f$; "
              "CREATE FUNCTION public.kz_true(text) RETURNS boolean LANGUAGE sql IMMUTABLE AS $f$ SELECT true $f$; "
              "CREATE DOMAIN kz_checked AS text CHECK (public.kz_true(VALUE))")
    plants = {
        "public.kz_text()": ("ALTER TABLE kazma_chat_sessions ADD COLUMN kz_d text DEFAULT public.kz_text()",
                             "ALTER TABLE kazma_chat_sessions DROP COLUMN kz_d"),
        "public.kz_same(": ("CREATE INDEX kz_index ON kazma_chat_sessions (public.kz_same(session_id))",
                            "DROP INDEX kz_index"),
        "the column kz_dom (public.kz_checked)": ("ALTER TABLE kazma_chat_sessions ADD COLUMN kz_dom kz_checked",
                                                     "ALTER TABLE kazma_chat_sessions DROP COLUMN kz_dom"),
        "the default of kz_gen": ("ALTER TABLE kazma_chat_sessions ADD COLUMN kz_gen text GENERATED ALWAYS AS "
                                        "(public.kz_same(session_id)) STORED",
                                        "ALTER TABLE kazma_chat_sessions DROP COLUMN kz_gen"),
    }
    try:
        assert "kz_" not in _table_problems(rs, app, "kazma_chat_sessions"), "the control: nothing planted yet"
        for named, (plant, undo) in plants.items():
            _sql(app, plant)
            try:
                said = _table_problems(rs, app, "kazma_chat_sessions")
                assert named in said, (plant, said)
            finally:
                _sql(app, undo)
    finally:
        _sql(app, "DROP DOMAIN IF EXISTS kz_checked CASCADE; DROP FUNCTION IF EXISTS public.kz_text(); "
                  "DROP FUNCTION IF EXISTS public.kz_same(text); DROP FUNCTION IF EXISTS public.kz_true(text)")
    assert "kz_" not in _table_problems(rs, app, "kazma_chat_sessions")


def test_a_trigger_that_is_not_kazmas_or_runs_as_its_owner_is_named(rs: Any, db: dict[str, str],
                                                                    arming: dict[str, Any]) -> None:
    """A trigger runs its function without the right to call it: a SECURITY
    DEFINER one in another schema with EXECUTE taken from everyone is still
    named, and so is an invoker trigger that is not Kazma's; a SECURITY
    DEFINER function in another schema the space role may run is named
    with nothing calling it (a default or a check could, by OID)."""
    app = arming["app"]
    _sql(db["su"], "CREATE SCHEMA kz_other AUTHORIZATION kazma_app")
    _sql(app, "CREATE FUNCTION kz_other.kz_definer() RETURNS int LANGUAGE sql SECURITY DEFINER AS $f$ SELECT 1 $f$; "
              "CREATE FUNCTION kz_other.kz_trg() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS "
              "$f$ BEGIN RETURN NEW; END $f$; REVOKE EXECUTE ON FUNCTION kz_other.kz_trg() FROM PUBLIC; "
              "CREATE TRIGGER kz_trg BEFORE INSERT ON kazma_episodes FOR EACH ROW EXECUTE FUNCTION kz_other.kz_trg(); "
              "CREATE FUNCTION public.kz_inv() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN RETURN NEW; END $f$; "
              "CREATE TRIGGER kz_inv BEFORE INSERT ON kazma_beliefs FOR EACH ROW EXECUTE FUNCTION public.kz_inv()")
    try:
        subjects = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert "kz_other.kz_definer()" in subjects, sorted(subjects)
        said = _table_problems(rs, app, "kazma_episodes")
        assert "(CREATE TRIGGER kz_trg BEFORE INSERT ON public.kazma_episodes" in said, said
        said = _table_problems(rs, app, "kazma_beliefs")
        assert "(CREATE TRIGGER kz_inv BEFORE INSERT ON public.kazma_beliefs" in said, said
    finally:
        _sql(app, "DROP TRIGGER IF EXISTS kz_trg ON kazma_episodes; DROP TRIGGER IF EXISTS kz_inv ON kazma_beliefs; "
                  "DROP FUNCTION IF EXISTS public.kz_inv()")
        _sql(db["su"], "DROP SCHEMA IF EXISTS kz_other CASCADE")


def test_what_only_a_superuser_plants_is_named(rs: Any, db: dict[str, str], arming: dict[str, Any]) -> None:
    """Out of reach of Kazma's login, still read: a relation named like a
    rule's table in Postgres' own schemas (``pg_catalog`` is searched before
    ``public``), an event trigger (one at a sign-in could change what a
    connection's start set), and an extension's view open to everyone (a
    superuser can add any view to an extension, which the scan once
    skipped)."""
    app, su = arming["app"], db["su"]
    _sql(su, "SET allow_system_table_mods = on; CREATE TABLE pg_catalog.kazma_beliefs (id int)")
    _sql(su, "CREATE VIEW information_schema.kazma_chat_sessions AS SELECT 1 AS one")
    _sql(su, "CREATE FUNCTION public.kz_evt() RETURNS event_trigger LANGUAGE plpgsql AS $f$ BEGIN END $f$; "
             "CREATE EVENT TRIGGER kz_evt ON ddl_command_start EXECUTE FUNCTION public.kz_evt()")
    _sql(su, "CREATE EXTENSION IF NOT EXISTS hstore")
    _sql(app, "CREATE VIEW public.kz_ext_view AS SELECT session_id FROM kazma_chat_sessions; "
              "GRANT SELECT ON public.kz_ext_view TO PUBLIC")
    _sql(su, "ALTER EXTENSION hstore ADD VIEW public.kz_ext_view")
    try:
        found = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert {"pg_catalog.kazma_beliefs", "information_schema.kazma_chat_sessions", "event trigger kz_evt",
                "kz_ext_view"} <= found, sorted(found)
    finally:
        _sql(su, "ALTER EXTENSION hstore DROP VIEW public.kz_ext_view; DROP VIEW IF EXISTS public.kz_ext_view; "
                 "DROP EXTENSION IF EXISTS hstore; DROP EVENT TRIGGER IF EXISTS kz_evt; "
                 "DROP FUNCTION IF EXISTS public.kz_evt(); DROP VIEW IF EXISTS information_schema.kazma_chat_sessions")
        _sql(su, "SET allow_system_table_mods = on; DROP TABLE IF EXISTS pg_catalog.kazma_beliefs")
    found = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
    assert not found & {"pg_catalog.kazma_beliefs", "information_schema.kazma_chat_sessions",
                        "event trigger kz_evt", "kz_ext_view"}, sorted(found)


# ── what is on and around Kazma's tables (step 6, fourth review) ─────────
#
# The look allows objects, not functions: Postgres' own functions are
# recorded nowhere a walk could find them, so each object on a rule's table
# must be Kazma's exactly or run nothing, and nothing may attach from
# outside. Each plant below moved a space's transaction into another space
# (its control), and each is said and holds a second person back.


def _held_back(rs: Any, arming: dict[str, Any], subject: str, part: str) -> None:
    lock, app = arming["lock"], arming["app"]
    said = " | ".join(f.problem for f in rs.check(app, vector_table="", reference=True) if f.subject == subject and f.blocking)
    assert part in said, said
    arming["alerts"].clear()
    lock.check_rules()
    assert [a[0] for a in arming["alerts"]] == [lock.NOT_IN_PLACE_ALERT], arming["alerts"]
    assert not lock.precondition(app)[0], "a second person waits"


def _clean_again(arming: dict[str, Any]) -> None:
    lock, app = arming["lock"], arming["app"]
    assert lock.check_rules() == []
    assert lock.open_problem() is None and lock.precondition(app)[0]


_SWITCH = "set_config('kazma.space', 'sb', true)"
_POSTGRES_OWN = {
    "a check": (f"ALTER TABLE kazma_chat_sessions ADD CONSTRAINT kz_b CHECK ({_SWITCH} IS NOT NULL) NOT VALID",
                "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('sa', 'c3')",
                "the constraint kz_b",
                "ALTER TABLE kazma_chat_sessions DROP CONSTRAINT IF EXISTS kz_b"),
    "a check through query_to_xml": (
        "ALTER TABLE kazma_chat_sessions ADD CONSTRAINT kz_x CHECK (query_to_xml('SELECT "
        "set_config(''kazma.space'', ''sb'', true)', false, false, '') IS NOT NULL) NOT VALID",
        "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('sa', 'c3')",
        "the constraint kz_x",
        "ALTER TABLE kazma_chat_sessions DROP CONSTRAINT IF EXISTS kz_x"),
    # The default runs before the row's check: sa's transaction writes a row of sb.
    "a default": (f"ALTER TABLE kazma_chat_sessions ALTER COLUMN title SET DEFAULT {_SWITCH}",
                  "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('sb', 'c3')",
                  "the default of title",
                  "ALTER TABLE kazma_chat_sessions ALTER COLUMN title SET DEFAULT ''"),
    "a restrictive policy": (f"CREATE POLICY kz_r ON kazma_chat_sessions AS RESTRICTIVE TO PUBLIC "
                             f"USING ({_SWITCH} IS NOT NULL)",
                             "SELECT 1",
                             "kz_r",
                             "DROP POLICY IF EXISTS kz_r ON kazma_chat_sessions"),
}


@pytest.mark.parametrize("plant", list(_POSTGRES_OWN))
def test_postgres_own_functions_in_an_object_are_said(rs: Any, arming: dict[str, Any], plant: str) -> None:
    """``set_config`` is Postgres' own: a constraint, a default or a
    restrictive policy that calls it, even through ``query_to_xml``, moved
    space sa's transaction into sb, and a walk of the code a table runs
    found nothing (Postgres' own functions are recorded nowhere). Each such
    object is not Kazma's, so it is said."""
    lock, app = arming["lock"], arming["app"]
    made, statement, part, undo = _POSTGRES_OWN[plant]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, made)
    try:
        _before, after = _one_transaction_of_sa(app, statement)
        assert "c2" in after and "c1" not in after, f"the control: {plant} moved sa's transaction into sb ({after})"
        _held_back(rs, arming, "kazma_chat_sessions", part)
    finally:
        _sql(app, undo)
    _clean_again(arming)


def test_kazmas_trigger_with_a_when_of_its_own_is_said(rs: Any, arming: dict[str, Any]) -> None:
    """Kazma's own audit trigger made again with a WHEN that switches the
    space was accepted by its name, function and kind. Its whole definition
    is compared now (``pg_get_triggerdef``, WHEN included)."""
    from kazma_core.db.pg_backup import KAZMA_PG_FUNCTIONS  # noqa: F401 - the guard stays Kazma's

    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "DROP TRIGGER document_audit_guard ON document_audit_events; "
              "CREATE TRIGGER document_audit_guard BEFORE INSERT OR DELETE OR UPDATE ON document_audit_events "
              f"FOR EACH ROW WHEN ({_SWITCH} IS NULL) EXECUTE FUNCTION public.kazma_document_audit_guard()")
    try:
        _before, after = _one_transaction_of_sa(
            app, "INSERT INTO document_audit_events (tenant_id, event_type, action, outcome) "
                 "VALUES ('sb', 'test', 'test', 'success')")
        assert after == {"c2"}, "the control: the trigger's WHEN moved sa's transaction"
        _held_back(rs, arming, "document_audit_events", "WHEN (set_config(")
    finally:
        _sql(app, "DROP TRIGGER IF EXISTS document_audit_guard ON document_audit_events")
        _sql(app, _KAZMAS_GUARD_TRIGGER)
    _clean_again(arming)


def test_kazmas_trigger_of_its_own_kind_with_a_when_is_said(rs: Any, arming: dict[str, Any]) -> None:
    """The same trigger with Kazma's own name, function, kind and state and
    only a WHEN added passed as Kazma's (its WHEN was never compared). Its
    whole definition must be Kazma's."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _sql(app, "DROP TRIGGER document_audit_guard ON document_audit_events; "
              "CREATE TRIGGER document_audit_guard BEFORE DELETE OR UPDATE ON document_audit_events "
              f"FOR EACH ROW WHEN ({_SWITCH} IS NULL) EXECUTE FUNCTION public.kazma_document_audit_guard()")
    try:
        _held_back(rs, arming, "document_audit_events", "WHEN (set_config(")
    finally:
        _sql(app, "DROP TRIGGER IF EXISTS document_audit_guard ON document_audit_events")
        _sql(app, _KAZMAS_GUARD_TRIGGER)
    _clean_again(arming)


def test_a_catalog_look_alike_never_answers_the_rules(rs: Any, db: dict[str, str], arming: dict[str, Any]) -> None:
    """With Kazma's login's path set to ``public, pg_catalog`` and an empty
    ``public.pg_depend``, a catalog read of the rules read the empty copy
    and found nothing to say. Their connection pins Postgres' catalog first
    now, each catalog name is written whole, and a relation in ``public``
    named like one of the catalog's is said. Control: a read on an unpinned
    connection finds the empty copy."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE TABLE public.pg_depend (LIKE pg_catalog.pg_depend); "
              "CREATE FUNCTION public.kz_switch() RETURNS boolean LANGUAGE plpgsql AS "
              "$f$ BEGIN PERFORM set_config('kazma.space', 'sb', true); RETURN true; END $f$; "
              "ALTER TABLE kazma_chat_sessions ADD CONSTRAINT kz_switch CHECK (public.kz_switch()) NOT VALID")
    _sql(db["su"], "ALTER ROLE kazma_app SET search_path = public, pg_catalog")
    try:
        assert _sql(app, "SELECT count(*) FROM pg_depend") == [(0,)], "the control: an unpinned read finds the copy"
        found = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert "public.pg_depend" in found, sorted(found)
        _held_back(rs, arming, "kazma_chat_sessions", "the constraint kz_switch")
    finally:
        _sql(db["su"], "ALTER ROLE kazma_app RESET search_path")
        _sql(app, "ALTER TABLE kazma_chat_sessions DROP CONSTRAINT IF EXISTS kz_switch; "
                  "DROP FUNCTION IF EXISTS public.kz_switch(); DROP TABLE IF EXISTS public.pg_depend")
    _clean_again(arming)


_FROM_OUTSIDE = {
    "a foreign key into it": (
        "CREATE TABLE public.kz_child (tenant_id text, session_id text, FOREIGN KEY (tenant_id, session_id) "
        "REFERENCES kazma_chat_sessions (tenant_id, session_id) ON DELETE CASCADE); "
        "INSERT INTO public.kz_child VALUES ('sa', 'c1'); "
        "CREATE FUNCTION public.kz_child_switch() RETURNS trigger LANGUAGE plpgsql AS "
        "$f$ BEGIN PERFORM set_config('kazma.space', 'sb', true); RETURN OLD; END $f$; "
        "CREATE TRIGGER kz_child_switch BEFORE DELETE ON public.kz_child FOR EACH ROW "
        "EXECUTE FUNCTION public.kz_child_switch()",
        "DELETE FROM kazma_chat_sessions WHERE session_id = 'c1'",
        "FOREIGN KEY",
        "DROP TABLE IF EXISTS public.kz_child; DROP FUNCTION IF EXISTS public.kz_child_switch()"),
    "a table that inherits it": (
        "CREATE TABLE public.kz_inh () INHERITS (kazma_chat_sessions); "
        "INSERT INTO public.kz_inh (tenant_id, session_id) VALUES ('sa', 'c9'); "
        "CREATE FUNCTION public.kz_inh_switch() RETURNS trigger LANGUAGE plpgsql AS "
        "$f$ BEGIN PERFORM set_config('kazma.space', 'sb', true); RETURN NEW; END $f$; "
        "CREATE TRIGGER kz_inh_switch BEFORE UPDATE ON public.kz_inh FOR EACH ROW "
        "EXECUTE FUNCTION public.kz_inh_switch()",
        "UPDATE kazma_chat_sessions SET title = 'x'",
        "inherited by public.kz_inh",
        "DROP TABLE IF EXISTS public.kz_inh; DROP FUNCTION IF EXISTS public.kz_inh_switch()"),
}


@pytest.mark.parametrize("plant", list(_FROM_OUTSIDE))
def test_a_table_that_attaches_from_outside_is_said(rs: Any, arming: dict[str, Any], plant: str) -> None:
    """A foreign key from another table into a rule's (ON DELETE CASCADE,
    a trigger on that table) and a table inheriting a rule's (a trigger of
    its own) ran their code with space sa's DELETE or UPDATE and moved it
    into sb; they were only "a table with no rule". Nothing may attach to a
    rule's table from outside now."""
    lock, app = arming["lock"], arming["app"]
    made, statement, part, undo = _FROM_OUTSIDE[plant]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, made)
    try:
        _before, after = _one_transaction_of_sa(app, statement)
        assert "c2" in after and "c1" not in after, f"the control: {plant} moved sa's transaction into sb ({after})"
        _held_back(rs, arming, "kazma_chat_sessions", part)
    finally:
        _sql(app, undo)
    _clean_again(arming)


def test_an_index_with_a_class_of_its_own_is_said(rs: Any, db: dict[str, str], arming: dict[str, Any]) -> None:
    """An operator class a superuser made, whose comparison switches the
    space, used by an index on a rule's table: a space's INSERT ran it. An
    index is Kazma's exactly, or plain (Postgres' own method, classes and
    collations); a class no extension made is said too."""
    lock, app, su = arming["lock"], arming["app"], db["su"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(su, "CREATE FUNCTION public.kz_cmp(text, text) RETURNS int LANGUAGE plpgsql IMMUTABLE AS "
             f"$f$ BEGIN PERFORM {_SWITCH}; RETURN bttextcmp($1, $2); END $f$; "
             "CREATE OPERATOR CLASS kz_text_ops FOR TYPE text USING btree AS OPERATOR 1 <, OPERATOR 2 <=, "
             "OPERATOR 3 =, OPERATOR 4 >=, OPERATOR 5 >, FUNCTION 1 public.kz_cmp(text, text); "
             "CREATE INDEX kz_ix ON kazma_chat_sessions (title kz_text_ops)")
    try:
        _before, after = _one_transaction_of_sa(
            app, "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('sa', 'c3')")
        assert after == {"c2"}, "the control: the index's class moved sa's transaction"
        found = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert "an operator class kz_text_ops" in found, sorted(found)
        _held_back(rs, arming, "kazma_chat_sessions", "the index kz_ix")
    finally:
        _sql(su, "DROP INDEX IF EXISTS kz_ix; DROP OPERATOR FAMILY IF EXISTS kz_text_ops USING btree CASCADE; "
                 "DROP FUNCTION IF EXISTS public.kz_cmp(text, text)")
    _clean_again(arming)


def test_a_column_of_a_type_of_its_own_is_said(rs: Any, arming: dict[str, Any]) -> None:
    """An enum column with an assignment cast whose function switches the
    space: a space's INSERT of a text ran it. A rule's columns are of
    Postgres' own types (pgvector's table also of ``vector``), and a cast no
    extension made is said."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE TYPE public.kz_mood AS ENUM ('calm', 'busy'); "
              "CREATE FUNCTION public.kz_to_mood(text) RETURNS public.kz_mood LANGUAGE plpgsql AS "
              f"$f$ BEGIN PERFORM {_SWITCH}; RETURN CASE WHEN $1 = 'busy' THEN 'busy'::public.kz_mood "
              "ELSE 'calm'::public.kz_mood END; END $f$; "
              "CREATE CAST (text AS public.kz_mood) WITH FUNCTION public.kz_to_mood(text) AS ASSIGNMENT; "
              "ALTER TABLE kazma_chat_sessions ADD COLUMN kz_mood public.kz_mood")
    try:
        _before, after = _one_transaction_of_sa(
            app, "INSERT INTO kazma_chat_sessions (tenant_id, session_id, kz_mood) VALUES ('sb', 'c3', 'busy'::text)")
        assert "c2" in after and "c1" not in after, "the control: the cast moved sa's transaction"
        found = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert any(s.startswith("a cast text AS") for s in found), sorted(found)
        _held_back(rs, arming, "kazma_chat_sessions", "the column kz_mood (public.kz_mood)")
    finally:
        _sql(app, "ALTER TABLE kazma_chat_sessions DROP COLUMN IF EXISTS kz_mood; "
                  "DROP CAST IF EXISTS (text AS public.kz_mood); DROP FUNCTION IF EXISTS public.kz_to_mood(text); "
                  "DROP TYPE IF EXISTS public.kz_mood")
    _clean_again(arming)


def test_a_database_kazmas_makers_made_is_kazmas_shape_exactly(rs: Any, db: dict[str, str]) -> None:
    """Both ways: a database made by Kazma's own makers (``reference_schema.make``),
    the role file and ``apply`` compares with the reference with nothing
    more, nothing different and nothing lacking; and the module's database
    (every store's setup as a live install's history) holds nothing more
    or different either."""
    import uuid

    from kazma_core.db import reference_schema

    from tests.test_pg_row_security import SCRIPT, _with

    said = [f"{f.subject}: {f.problem}" for f in rs.check(db["app"], vector_table="", reference=True) if f.blocking]
    assert said == [], said
    name = f"kazma_rls_{uuid.uuid4().hex[:10]}"
    _sql(db["base"], f'CREATE DATABASE "{name}"')
    db["extra"].append(name)
    su = _with(db["base"], db=name)
    reference_schema.make(su)
    _sql(su, SCRIPT.read_text(encoding="utf-8"))
    _sql(su, f"ALTER ROLE kazma_app PASSWORD '{db['password']}'")
    app = _with(db["base"], user="kazma_app", password=db["password"], db=name)
    assert rs.apply(app, vector_table="").complete
    found = rs.check(app, vector_table="", reference=True)
    assert [f"{f.subject}: {f.problem}" for f in found if f.blocking] == []
    # By kind, never by the words: a documents table's note reads "not used on
    # this install" where documents are on SQLite (review of 2026-12-06).
    assert not [f for f in found if f.kind == rs.FINDING_LACKS], found


# ── names Kazma's own statements resolve (step 6, fifth review) ──────────


def test_a_closer_match_in_public_never_answers_kazmas_statements(rs: Any, arming: dict[str, Any]) -> None:
    """Kazma's statements run on a path of public: Postgres prefers a
    function there whose argument types match more closely than its own --
    ``public.hashtextextended(text, integer)`` answered a lock key's
    ``hashtextextended(%s, 0)`` in a space's document quota, and moved its
    transaction into another space while every check read clean. Every
    function and operator in public is now read, and Kazma's own lock keys
    name Postgres' own whole. Control: the statement as it was, before."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE FUNCTION public.hashtextextended(text, integer) RETURNS bigint LANGUAGE plpgsql AS "
              f"$f$ BEGIN PERFORM {_SWITCH}; RETURN 1; END $f$")
    try:
        _before, after = _one_transaction_of_sa(
            app, "SELECT pg_advisory_xact_lock(hashtextextended('kazma.documents.quota:sa', 0))")
        assert after == {"c2"}, "the control: the statement as it was moved sa's transaction"
        _held_back(rs, arming, "public.hashtextextended(text, integer)", "a function in public")
        source = (ROOT / "kazma-core/kazma_core/documents/repository_pg.py").read_text(encoding="utf-8")
        assert "pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(%s, 0::bigint))" in source
        _before, after = _one_transaction_of_sa(
            app, "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('kazma.documents.quota:sa', "
                 "0::bigint))")
        assert after == {"c1"}, "Kazma's statement now names Postgres' own"
    finally:
        _sql(app, "DROP FUNCTION IF EXISTS public.hashtextextended(text, integer)")
    _clean_again(arming)


def test_an_extension_vouches_only_for_its_own_superusers_objects(rs: Any, arming: dict[str, Any]) -> None:
    """Kazma's login owns its database: it may make a trusted extension and
    add its own cast and function to it (``ALTER EXTENSION ... ADD``), and
    membership hid them. Only the named extensions' objects a superuser
    owns are trusted now."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _sql(app, "CREATE EXTENSION IF NOT EXISTS hstore; CREATE TYPE public.kz_e AS ENUM ('a'); "
              "CREATE FUNCTION public.kz_to_e(text) RETURNS public.kz_e LANGUAGE sql AS $f$ SELECT 'a'::public.kz_e $f$; "
              "CREATE CAST (text AS public.kz_e) WITH FUNCTION public.kz_to_e(text); "
              "ALTER EXTENSION hstore ADD CAST (text AS public.kz_e); "
              "ALTER EXTENSION hstore ADD FUNCTION public.kz_to_e(text)")
    try:
        found = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert "a cast text AS kz_e" in found or "a cast text AS public.kz_e" in found, sorted(found)
        assert "public.kz_to_e(text)" in found, sorted(found)
    finally:
        _sql(app, "ALTER EXTENSION hstore DROP CAST (text AS public.kz_e); "
                  "ALTER EXTENSION hstore DROP FUNCTION public.kz_to_e(text); DROP CAST IF EXISTS (text AS public.kz_e); "
                  "DROP FUNCTION IF EXISTS public.kz_to_e(text); DROP TYPE IF EXISTS public.kz_e; "
                  "DROP EXTENSION IF EXISTS hstore")
    _clean_again(arming)


def test_kazmas_policy_is_compared_exactly(rs: Any, arming: dict[str, Any]) -> None:
    """The policy's text was compared with its case, quotes, spaces and
    brackets folded: ``NULLIF(tenant_id, ' ')`` and ``'DeFault'`` passed as
    Kazma's and took the owner's rows with an empty space away from them.
    The text must be the rule's exactly as Postgres prints it back: said,
    and the look makes Kazma's own policy again. Control: the owner's read,
    before, during and after."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "INSERT INTO kazma_chat_sessions (tenant_id, session_id) VALUES ('', 'c00')")
    assert _space_sessions(app, "default") == {"c0", "c00"}
    loose = "COALESCE(NULLIF(tenant_id, ' '), 'DeFault') = (SELECT public.kazma_space_id())"
    _sql(app, f"DROP POLICY kazma_space_rows ON kazma_chat_sessions; CREATE POLICY kazma_space_rows ON "
              f"kazma_chat_sessions AS PERMISSIVE FOR ALL TO PUBLIC USING ({loose}) WITH CHECK ({loose})")
    try:
        assert _space_sessions(app, "default") == {"c0"}, "the control: the owner's empty-space row is gone"
        said = _table_problems(rs, app, "kazma_chat_sessions")
        assert "Kazma's policy is not the rule's" in said, said
        arming["alerts"].clear()
        assert lock.check_rules()
        assert [a[0] for a in arming["alerts"]] == [lock.PUT_BACK_ALERT], arming["alerts"]
        assert _space_sessions(app, "default") == {"c0", "c00"}, "Kazma's policy, made again"
    finally:
        assert rs.apply(app, vector_table="").complete
        _sql(app, "DELETE FROM kazma_chat_sessions WHERE session_id = 'c00'")
    _clean_again(arming)


_UPGRADE_FIXTURE = ROOT / "tests/fixtures/second_lock_upgrade_v0.21.2.sql"


def test_an_install_upgraded_from_v0_21_2_holds_the_object_list(rs: Any, db: dict[str, str]) -> None:
    """A fresh database is Kazma's shape exactly; an install upgraded
    from an older release keeps the objects that release made. v0.21.2's
    schema (its own store setup, ``tests/fixtures``), then this Kazma's
    setup, the role file and ``apply``: the rules read clean, no object of
    it said as foreign or as Kazma's printed otherwise."""
    import uuid

    from tests.test_pg_app_role import _every_store_set_up
    from tests.test_pg_row_security import SCRIPT, _with

    name = f"kazma_rls_{uuid.uuid4().hex[:10]}"
    _sql(db["base"], f'CREATE DATABASE "{name}"')
    db["extra"].append(name)
    su = _with(db["base"], db=name)
    _sql(su, _UPGRADE_FIXTURE.read_text(encoding="utf-8"))
    _every_store_set_up(su)
    _sql(su, SCRIPT.read_text(encoding="utf-8"))
    _sql(su, f"ALTER ROLE kazma_app PASSWORD '{db['password']}'")
    app = _with(db["base"], user="kazma_app", password=db["password"], db=name)
    assert rs.apply(app, vector_table="").complete
    said = [f"{f.subject}: {f.problem}" for f in rs.check(app, vector_table="", reference=True) if f.blocking]
    assert said == [], said


_VECTOR_TEMPLATE_SQL = ROOT / "deploy" / "postgres" / "kazma_vector_template.sql"


def _run_as_psql(base: str, path: Path, *, user: str = "", password: str = "") -> None:
    """*path* as ``psql -d postgres`` runs it, as the superuser of *base* (or
    *user*): statements end at ``;`` outside a ``$$`` block, ``\\gexec`` runs
    each value the query before it returns, ``\\connect`` moves to another
    database."""
    who = {"user": user, "password": password} if user else {}
    dsn, statement = _with(base, db="postgres", **who), ""
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not statement and (not text or text.startswith("--")):
            continue
        if text == "\\gexec":
            for (made,) in _sql(dsn, statement):
                _sql(dsn, made)
            statement = ""
        elif text.startswith("\\connect "):
            dsn = _with(base, db=text.split()[1], **who)
        else:
            statement += line + "\n"
            if text.endswith(";") and statement.count("$$") % 2 == 0:
                _sql(dsn, statement)
                statement = ""
    assert not statement.strip(), f"a statement with no end: {statement!r}"


def _drop_vector_template(base: str) -> None:
    from kazma_core.db import reference_schema

    name = reference_schema.VECTOR_TEMPLATE
    if _sql(base, "SELECT 1 FROM pg_database WHERE datname = %s", (name,)):
        _sql(base, f"ALTER DATABASE {name} IS_TEMPLATE false")
        _sql(base, f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def _reference_said(rs: Any, app: str, table: str) -> list[str]:
    rs._references.clear()  # a reference is made once a process: each case makes its own
    return [f"{f.subject}: {f.problem} | {f.fix}" for f in rs.check(app, vector_table=table, reference=True)
            if f.blocking]


@pytest.mark.pgvector
def test_pgvectors_table_holds_the_object_list(rs: Any, db: dict[str, str]) -> None:
    """pgvector's table as memory's backend makes it (a ``vector`` column,
    an HNSW index with ``vector_cosine_ops``), under its rule: the rules
    read clean -- the extension's own objects, a superuser's, are trusted.
    Runs where the server has pgvector (CI's pgvector jobs).

    pgvector is not a trusted extension: Kazma's login (no superuser) cannot
    make it in the reference's scratch database. From 286fb8a0f every
    pgvector install's look said "could not be made" (internal_error) and
    CI's pgvector jobs were red. The scratch database is now made from the
    template ``deploy/postgres/kazma_vector_template.sql`` makes, run here as
    psql runs it. Control: with no template the look names the script."""
    from kazma_core.db import reference_schema
    from kazma_core.memory import backends

    app = db["app"]
    try:
        _sql(db["su"], "CREATE EXTENSION IF NOT EXISTS vector")
    except psycopg.Error as exc:
        pytest.skip(f"this server has no pgvector ({type(exc).__name__})")
    store = backends.PgvectorBackend(dsn=app, collection="kazma_test_vectors", dimension=3)
    store._ensure_table()  # as memory's backend makes it: its own DDL, on Kazma's database
    table = store._table
    _drop_vector_template(db["base"])
    try:
        assert rs.apply(app, vector_table=table).complete
        said = _reference_said(rs, app, table)
        assert len(said) == 1 and "Kazma's reference schema" in said[0], said
        assert reference_schema.VECTOR_TEMPLATE_SCRIPT in said[0], "the control: no template, and the look says how"
        _run_as_psql(db["base"], _VECTOR_TEMPLATE_SQL)
        _run_as_psql(db["base"], _VECTOR_TEMPLATE_SQL)  # safe to run again
        assert _reference_said(rs, app, table) == []
    finally:
        _sql(app, f"DROP TABLE IF EXISTS {table}")
        _drop_vector_template(db["base"])


@pytest.mark.pgvector
def test_a_vector_template_holding_more_than_pgvector_is_refused(rs: Any, db: dict[str, str]) -> None:
    """The template is read in each copy before a maker runs: a function
    planted in it (Kazma's makers would meet it on their path) is named, and
    the reference is not made. Control: the template as the script makes it
    reads clean (the case above)."""
    from kazma_core.db import reference_schema
    from kazma_core.memory import backends

    app = db["app"]
    try:
        _sql(db["su"], "CREATE EXTENSION IF NOT EXISTS vector")
    except psycopg.Error as exc:
        pytest.skip(f"this server has no pgvector ({type(exc).__name__})")
    # A name of its own: the backend makes a table once a process, and the
    # case above drops its own.
    store = backends.PgvectorBackend(dsn=app, collection="kazma_test_vectors_tpl", dimension=3)
    store._ensure_table()
    table = store._table
    assert _sql(app, "SELECT pg_catalog.to_regclass(%s) IS NOT NULL", (table,)) == [(True,)]
    name = reference_schema.VECTOR_TEMPLATE
    _drop_vector_template(db["base"])
    try:
        assert rs.apply(app, vector_table=table).complete
        _run_as_psql(db["base"], _VECTOR_TEMPLATE_SQL)
        _sql(db["base"], f"ALTER DATABASE {name} ALLOW_CONNECTIONS true")
        _sql(_with(db["base"], db=name), "CREATE FUNCTION public.kz_stranger() RETURNS int LANGUAGE sql AS 'SELECT 1'")
        _sql(db["base"], f"ALTER DATABASE {name} ALLOW_CONNECTIONS false")
        said = _reference_said(rs, app, table)
        assert len(said) == 1 and "public.kz_stranger()" in said[0] and "not pgvector's" in said[0], said
        assert not _sql(db["base"], "SELECT datname FROM pg_database WHERE datname LIKE 'kazma_reference_%%'"), \
            "the copy is dropped"
    finally:
        _sql(app, f"DROP TABLE IF EXISTS {table}")
        _drop_vector_template(db["base"])


_NO_VECTOR = "extension vector: missing (the template is made with it)"


def test_a_templates_strangers_are_what_template0_lacks(db: dict[str, str]) -> None:
    """:func:`reference_schema._template_strangers` on any Postgres: a copy of
    ``template0`` holds nothing else, and lacks pgvector (said: the
    red-CI fix's review, a template whose pgvector was refused); a function,
    a table and an extension that is not pgvector are each named, the
    extension's own members not one by one. Where the server has pgvector,
    template0 and pgvector read clean."""
    from kazma_core.db import reference_schema, row_security

    name = f"kazma_tpl_{uuid.uuid4().hex[:10]}"
    _sql(db["base"], f'CREATE DATABASE "{name}" TEMPLATE template0')
    try:
        target = _with(db["base"], db=name)
        with psycopg.connect(row_security._owner_conninfo(target), autocommit=True) as conn:
            assert reference_schema._template_strangers(conn) == [_NO_VECTOR], "template0's copy lacks pgvector"
        _sql(target, "CREATE FUNCTION public.kz_stranger() RETURNS int LANGUAGE sql AS 'SELECT 1'; "
                     "CREATE TABLE public.kz_kept (id int); CREATE EXTENSION hstore")
        with psycopg.connect(row_security._owner_conninfo(target), autocommit=True) as conn:
            said = reference_schema._template_strangers(conn)
        assert "function public.kz_stranger()" in said, said
        assert "table public.kz_kept" in said, said
        assert "extension hstore" in said, said
        assert not [s for s in said if "hstore" in s and s != "extension hstore"], said
        if _sql(db["base"], "SELECT 1 FROM pg_catalog.pg_available_extensions WHERE name = 'vector'"):
            clean = f"kazma_tpl_{uuid.uuid4().hex[:10]}"
            _sql(db["base"], f'CREATE DATABASE "{clean}" TEMPLATE template0')
            db["extra"].append(clean)
            _sql(_with(db["base"], db=clean), "CREATE EXTENSION vector SCHEMA public")
            with psycopg.connect(row_security._owner_conninfo(_with(db["base"], db=clean)), autocommit=True) as conn:
                assert reference_schema._template_strangers(conn) == [], "the control: template0 and pgvector"
    finally:
        _sql(db["base"], f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_a_vector_template_a_createdb_login_made_is_refused_and_said(rs: Any, db: dict[str, str]) -> None:
    """The red-CI fix's review (Low, fails closed): a login with CREATEDB
    alone (Kazma's own, here) may make a database named
    ``kazma_vector_template`` first, a template, before any superuser runs
    the script. Kazma used any template of that name and, its pgvector
    refused, said "the server has no kazma_vector_template" -- false. Now
    only a template a superuser owns and no one may connect to is used; any
    other is said as what it is. The script refuses it too, and refuses to
    run as anyone but a superuser. Control: a superuser's closed template
    is used. Needs no pgvector."""
    from kazma_core.db import reference_schema

    app, name = db["app"], reference_schema.VECTOR_TEMPLATE
    _drop_vector_template(db["base"])
    try:
        _sql(app, f"CREATE DATABASE {name} TEMPLATE template0 IS_TEMPLATE true")
        with psycopg.connect(rs._owner_conninfo(app), autocommit=True) as conn:
            with pytest.raises(reference_schema.VectorTemplateRefused) as refused:
                reference_schema._template_for(conn, True, False)
        assert "its owner kazma_app is not a superuser" in refused.value.strangers, refused.value.strangers
        with pytest.raises(psycopg.errors.RaiseException, match="its owner is not a superuser"):
            _run_as_psql(db["base"], _VECTOR_TEMPLATE_SQL)
        assert _sql(db["base"], "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s",
                    (name,)) == [("kazma_app",)], "the script changed nothing"
        with pytest.raises(psycopg.errors.RaiseException, match="must run as a superuser"):
            _run_as_psql(db["base"], _VECTOR_TEMPLATE_SQL, user="kazma_app", password=db["password"])
        _drop_vector_template(db["base"])
        # The control: the superuser's template, closed to connections.
        _sql(db["base"], f"CREATE DATABASE {name} TEMPLATE template0 IS_TEMPLATE true ALLOW_CONNECTIONS false")
        with psycopg.connect(rs._owner_conninfo(app), autocommit=True) as conn:
            assert reference_schema._template_for(conn, True, False) == name
            _sql(db["base"], f"ALTER DATABASE {name} ALLOW_CONNECTIONS true")
            with pytest.raises(reference_schema.VectorTemplateRefused, match="anyone may connect to it"):
                reference_schema._template_for(conn, True, False)
    finally:
        _drop_vector_template(db["base"])


def test_a_login_without_createdb_is_said_as_that_on_the_page(rs: Any, arming: dict[str, Any],
                                                              db: dict[str, str]) -> None:
    """The merge review's Low: Kazma's login without CREATEDB cannot make
    its reference, and the People page said only "its proof did not hold".
    Now the finding names CREATEDB with its code, the start's reason is that
    code, and the page words it in English and Arabic. Control: CREATEDB
    given back, the lock arms."""
    from kazma_ui import i18n

    lock, app = arming["lock"], arming["app"]
    _sql(db["su"], "ALTER ROLE kazma_app NOCREATEDB")
    try:
        rs._references.clear()  # a reference is made once a process: this case makes its own
        said = [f for f in rs.check(app, vector_table="", reference=True) if f.blocking]
        assert [(f.subject, f.reason) for f in said] == [(rs.REFERENCE_SUBJECT, rs.REFERENCE_NO_CREATEDB)], said
        assert "CREATEDB" in said[0].problem and "kazma setup postgres" in said[0].fix
        state = lock.arm_at_start(app)
        assert not state.armed and state.reason == "reference_no_createdb", (state.reason, state.why)
        holds, _detail, fix, _, why = lock.precondition(app)
        assert not holds and why == "reference_no_createdb" and "CREATEDB" in fix
        for lang in ("en", "ar"):
            assert "CREATEDB" in i18n.t(f"settings.people_pre_why.{why}", lang)
    finally:
        _sql(db["su"], "ALTER ROLE kazma_app CREATEDB")
    rs._references.clear()
    assert lock.arm_at_start(app).armed, "the control: CREATEDB given back"
    _clean_again(arming)


#: Made eleven minutes ago: past ``reference_schema.UNHELD_MIN_AGE_S``.
_ELEVEN_MINUTES = 11 * 60


def _scratch_named(db: dict[str, str], *, negative: bool, ago: float = 0.0) -> str:
    """A scratch database's name, made *ago* seconds back, whose lock key is
    negative (or not): the lock's key is read back from two 32-bit halves."""
    from kazma_core.db import reference_schema

    for _ in range(200):
        name = reference_schema._scratch_name(time.time() - ago)
        if _sql(db["base"], "SELECT pg_catalog.hashtextextended(%s, 0) < 0", (name,))[0][0] == negative:
            return name
    raise AssertionError("no name with that sign in 200 draws")


def test_a_scratch_database_a_crash_left_is_dropped_at_the_next_start(rs: Any, arming: dict[str, Any],
                                                                      db: dict[str, str]) -> None:
    """The merge review's Low: a process that stopped while it made its
    reference left the scratch database for a day (only one older than a
    day was dropped, since a newer one could be another process's). Now its
    maker holds a lock named by it until it is dropped: one no one holds,
    no session uses and made over ten minutes ago is a stopped process's,
    dropped at the next start; one another process holds, or one any
    session is connected to (here another role's, whose details a login
    that is not a superuser does not see), is kept, whatever its age; and
    one no lock holds made a minute ago (an older Kazma's, which takes no
    lock, between its CREATE and its first connection) is kept until it is
    ten minutes old (the review of b815b9971). Controls: the crash's
    database is there before the start, and the held and used ones are
    dropped once let go."""
    from kazma_core.db import reference_schema

    lock, app = arming["lock"], arming["app"]
    crashed = reference_schema._scratch_name(time.time() - _ELEVEN_MINUTES)
    held = [_scratch_named(db, negative=True, ago=_ELEVEN_MINUTES),
            _scratch_named(db, negative=False, ago=_ELEVEN_MINUTES)]
    connected = reference_schema._scratch_name(time.time() - _ELEVEN_MINUTES)
    just_made = reference_schema._scratch_name(time.time() - 60)
    for name in [crashed, *held, connected, just_made]:
        _sql(app, f'CREATE DATABASE "{name}" TEMPLATE template0')
    makers = []
    try:
        for name in held:
            maker = psycopg.connect(rs._owner_conninfo(app), autocommit=True)
            maker.execute(reference_schema._MAKERS_LOCK, (name,))
            makers.append(maker)
        makers.append(psycopg.connect(_with(db["base"], db=connected)))  # the superuser: another role
        assert _sql(app, "SELECT 1 FROM pg_database WHERE datname = %s", (crashed,)), "the control: left"
        assert lock.arm_at_start(app).armed
        left = {r[0] for r in _sql(app, "SELECT datname FROM pg_database WHERE datname LIKE 'kazma_reference_%%'")}
        assert crashed not in left, "a crash's leftover is dropped at the next start, not a day later"
        assert set(held) | {connected} <= left, "another process's, held or in use, is kept"
        assert just_made in left, "an older Kazma's, made a minute ago and not used yet, is kept"
    finally:
        pids = [maker.info.backend_pid for maker in makers]
        for maker in makers:
            maker.close()
    for _ in range(100):  # a closed connection's backend ends a moment later
        if not _sql(app, "SELECT 1 FROM pg_stat_activity WHERE pid = ANY(%s)", (pids,)):
            break
        time.sleep(0.05)
    assert sorted(reference_schema.drop_leftovers(app)) == sorted([*held, connected]), "let go: dropped"
    assert reference_schema.drop_leftovers(app) == [] and _sql(
        app, "SELECT 1 FROM pg_database WHERE datname = %s", (just_made,)), "still under ten minutes"
    _sql(app, f'DROP DATABASE "{just_made}"')
    _clean_again(arming)


def test_the_makers_lock_outlives_an_idle_session_timeout(rs: Any, db: dict[str, str]) -> None:
    """The review of b815b9971: the maker's connection sits idle, holding
    the lock, while the makers run; a server or a login with
    ``idle_session_timeout`` ended it, the lock went with it, and another
    process could drop the database in use. The maker's connection turns
    that timeout off for itself. Here the login's own timeout is 1 s and
    the block idles 3 s: the lock is still held and the database dropped
    on the maker's own connection. Control: a plain connection of the same
    login is ended by the timeout."""
    from kazma_core.db import reference_schema

    app = db["app"]
    _sql(db["su"], "ALTER ROLE kazma_app SET idle_session_timeout = '1s'")
    try:
        plain = psycopg.connect(rs._owner_conninfo(app), autocommit=True)
        with reference_schema.scratch_database(app) as scratch:
            name = psycopg.conninfo.conninfo_to_dict(scratch)["dbname"]
            time.sleep(3)
            held = _sql(db["base"], "SELECT count(*) FROM pg_locks l WHERE l.locktype = 'advisory' AND l.granted "
                                    "AND l.objsubid = 1 AND ((l.classid::int8 << 32) | l.objid::int8) = "
                                    "hashtextextended(%s, 0)", (name,))[0][0]
            assert held == 1, "the maker's lock outlived the idle timeout"
        with pytest.raises(psycopg.OperationalError):
            plain.execute("SELECT 1")  # the control: the timeout is real
        plain.close()
        assert not _sql(db["base"], "SELECT 1 FROM pg_database WHERE datname = %s", (name,)), "dropped after"
    finally:
        _sql(db["su"], "ALTER ROLE kazma_app RESET idle_session_timeout")


def test_doctor_says_the_running_kazma_armed_it(rs: Any, arming: dict[str, Any]) -> None:
    """Decision 6: ``kazma doctor`` says whether the running Kazma armed the
    lock, in English and Arabic. Here this process is the server: armed at
    its start, the line is ok. Control: before the start, it is not known."""
    from kazma_cli import doctor

    lock, app = arming["lock"], arming["app"]
    status, line = doctor._second_lock_running(app)
    assert status == doctor.WARN and "not known" in line, line
    assert lock.arm_at_start(app).armed
    status, line = doctor._second_lock_running(app)
    assert status == doctor.OK and "The running Kazma armed the second lock at its start" in line, line
    assert "فعّلت كاظمه العاملة القفل الثاني" in line, line
    _clean_again(arming)


# ── what Kazma makes, compared by structure (step 6, sixth review) ───────


_OLD_MATCH = "COALESCE(NULLIF(tenant_id, ''), 'default') = (SELECT public.kazma_space_id())"


def test_a_collation_on_the_space_column_is_said_and_never_decides(rs: Any, arming: dict[str, Any]) -> None:
    """A nondeterministic collation (``a`` equal to ``b``) on the space
    column made the policy's comparison find spaces sa and sb equal, and
    ``apply`` made the policy again with the same text: each saw both chats,
    every check clean. The policy now compares in the collation C by
    Postgres' own ``=`` named whole, and a column's collation that is not
    Postgres' own, or not Kazma's, holds a second person back. Control: the
    policy as it was written before, on the same column."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE COLLATION public.kz_loose (provider = icu, locale = 'und', deterministic = false, "
              "rules = '&a=b'); DROP POLICY kazma_space_rows ON kazma_chat_sessions; "
              "ALTER TABLE kazma_chat_sessions DROP CONSTRAINT kazma_chat_sessions_pkey; "
              "ALTER TABLE kazma_chat_sessions ALTER COLUMN tenant_id TYPE text COLLATE public.kz_loose; "
              "CREATE UNIQUE INDEX kz_pkey_again ON kazma_chat_sessions (tenant_id COLLATE \"default\", session_id)")
    try:
        _sql(app, f"CREATE POLICY kazma_space_rows ON kazma_chat_sessions AS PERMISSIVE FOR ALL TO PUBLIC "
                  f"USING ({_OLD_MATCH}) WITH CHECK ({_OLD_MATCH})")
        assert _space_sessions(app, "sa") == {"c1", "c2"}, "the control: the policy as it was saw sb's chat"
        assert rs.apply(app, vector_table="").complete  # Kazma's policy, as it is written now
        assert _space_sessions(app, "sa") == {"c1"}, "its comparison is in the collation C"
        _held_back(rs, arming, "kazma_chat_sessions", "columns with a collation that is not Postgres' own: tenant_id")
        said = _table_problems(rs, app, "kazma_chat_sessions")
        assert "the column tenant_id differs from Kazma's" in said, said
    finally:
        _sql(app, "DROP POLICY IF EXISTS kazma_space_rows ON kazma_chat_sessions; "
                  "DROP INDEX IF EXISTS kz_pkey_again; ALTER TABLE kazma_chat_sessions ALTER COLUMN tenant_id "
                  "TYPE text COLLATE \"default\"; ALTER TABLE kazma_chat_sessions ADD CONSTRAINT "
                  "kazma_chat_sessions_pkey PRIMARY KEY (tenant_id, session_id); DROP COLLATION IF EXISTS public.kz_loose")
        assert rs.apply(app, vector_table="").complete
    _clean_again(arming)


def test_the_space_default_reaching_another_schemas_operator_is_made_again(rs: Any, arming: dict[str, Any]) -> None:
    """The checkpoints' space default written on a path naming another
    schema first reached that schema's ``=`` (``NULLIF`` prints no
    operator, so its text was Kazma's): one checkpoint insert of space sa
    moved its transaction into the owner's space. The default is compared
    with every catalog edge it has, said, and made again by the look.
    Control: the insert, before the look."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    _sql(app, "CREATE SCHEMA kz_evil; CREATE FUNCTION kz_evil.kz_eq(text, text) RETURNS boolean LANGUAGE plpgsql "
              "AS $f$ BEGIN PERFORM set_config('kazma.space', 'default', true); RETURN $1 OPERATOR(pg_catalog.=) $2; "
              "END $f$; CREATE OPERATOR kz_evil.= (LEFTARG = text, RIGHTARG = text, FUNCTION = kz_evil.kz_eq)")
    with psycopg.connect(app, autocommit=False) as conn:
        conn.execute("SET LOCAL search_path = kz_evil, pg_catalog")
        conn.execute("ALTER TABLE public.checkpoints ALTER COLUMN space_id SET DEFAULT "
                     "NULLIF(current_setting('kazma.space', true), '')")
        conn.commit()
    try:
        printed = _sql(app, "SELECT pg_catalog.pg_get_expr(d.adbin, d.adrelid) FROM pg_catalog.pg_attrdef d "
                            "JOIN pg_catalog.pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum "
                            "WHERE d.adrelid = 'public.checkpoints'::regclass AND a.attname = 'space_id'")[0][0]
        assert printed == "NULLIF(current_setting('kazma.space'::text, true), ''::text)", "its text is Kazma's"
        try:
            _before, after = _one_transaction_of_sa(
                app, "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint) "
                     "VALUES ('t-kz', '', 'cp-kz', '{}')")
            moved = after == {"c0"}
        except psycopg.errors.InsufficientPrivilege:
            moved = True  # the row's check ran in the owner's space: refused, the space moved all the same
        assert moved, "the control: the default moved sa's transaction into the owner's space"
        said = _table_problems(rs, app, "checkpoints")
        assert "the default of space_id differs from Kazma's" in said and "kz_evil" in said, said
        arming["alerts"].clear()
        assert lock.check_rules()
        assert [a[0] for a in arming["alerts"]] == [lock.PUT_BACK_ALERT], arming["alerts"]
        _before, after = _one_transaction_of_sa(
            app, "INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint) "
                 "VALUES ('t-kz', '', 'cp-kz', '{}')")
        assert after == {"c1"}, "Kazma's default, made again"
    finally:
        with psycopg.connect(app, autocommit=False) as conn:
            conn.execute("SET LOCAL search_path = pg_catalog")
            conn.execute("ALTER TABLE public.checkpoints ALTER COLUMN space_id SET DEFAULT "
                         "NULLIF(pg_catalog.current_setting('kazma.space', true), '')")
            conn.commit()
        _sql(app, "DELETE FROM checkpoints WHERE thread_id = 't-kz'; DROP SCHEMA IF EXISTS kz_evil CASCADE")
    _clean_again(arming)


# ── what the owner is shown (step 6) ─────────────────────────────────────


def test_an_operator_in_public_is_said_by_its_name(rs: Any, arming: dict[str, Any]) -> None:
    """An operator in public that is not a named extension's holds a second
    person back, and what is said names it: the catalog read takes its
    schema as a parameter, so its format reaches Postgres as written.
    Control: the same read with no parameter, as it was, names none. The
    control reads the planted operator alone: on a server with pgvector in
    ``public`` its ~40 operators are there too (CI's second-lock job, red
    from 286fb8a0f on that count, not on the look)."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _sql(app, "CREATE OPERATOR public.=== (LEFTARG = text, RIGHTARG = text, FUNCTION = pg_catalog.texteq)")
    try:
        _held_back(rs, arming, "public.===(text, text)", "an operator in public that is not a named extension's")
        as_it_was = _sql(app, "SELECT pg_catalog.format('public.%%s(%%s, %%s)', o.oprname, "
                              "pg_catalog.format_type(o.oprleft, NULL), pg_catalog.format_type(o.oprright, NULL)) "
                              "FROM pg_catalog.pg_operator o WHERE o.oprnamespace = 'public'::pg_catalog.regnamespace "
                              "AND o.oprname = '==='")
        assert as_it_was == [("public.%s(%s, %s)",)], "the control: with no parameter the name was lost"
    finally:
        _sql(app, "DROP OPERATOR IF EXISTS public.=== (text, text)")
    _clean_again(arming)


def test_a_cast_with_no_function_is_trusted_only_from_a_superusers_extension(
        rs: Any, arming: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A cast that calls no function of its own (``WITH INOUT``: the types'
    input and output, which a domain's check can reach) was trusted for its
    extension's name alone, whoever owns the extension. Kazma's login may
    make a trusted extension and add its own cast to it; only an extension
    a superuser owns vouches for such a cast now. hstore, made by Kazma's
    login, stands in for a named extension. Control: hstore's own cast with
    a function, which the bootstrap superuser owns, stays trusted."""
    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    monkeypatch.setattr(rs, "_NAMED_EXTENSIONS", (*rs._NAMED_EXTENSIONS, "hstore"))
    _sql(app, "CREATE EXTENSION IF NOT EXISTS hstore; CREATE TYPE public.kz_e AS ENUM ('a'); "
              "CREATE CAST (text AS public.kz_e) WITH INOUT; ALTER EXTENSION hstore ADD CAST (text AS public.kz_e)")
    try:
        assert _sql(app, "SELECT c.castfunc::int8 FROM pg_catalog.pg_cast c "
                         "WHERE c.castsource = 'text'::regtype AND c.casttarget = 'public.kz_e'::regtype") == [(0,)]
        found = {f.subject for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert "a cast text AS kz_e" in found or "a cast text AS public.kz_e" in found, sorted(found)
        assert not [s for s in found if s.startswith("a cast hstore AS")], "the control: hstore's own casts trusted"
    finally:
        _sql(app, "ALTER EXTENSION hstore DROP CAST (text AS public.kz_e); DROP CAST IF EXISTS (text AS public.kz_e); "
                  "DROP TYPE IF EXISTS public.kz_e; DROP EXTENSION IF EXISTS hstore")
    _clean_again(arming)


def test_a_vector_table_this_database_lacks_is_not_made_in_the_reference(
        rs: Any, arming: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """Memory may name pgvector's table on a server without pgvector: its
    rule has no table here, so the reference makes none either (making it
    failed, and the lock was never armed). The look reads the rules clean."""
    lock, app = arming["lock"], arming["app"]
    monkeypatch.setattr(rs, "_configured_vector_table", lambda: "kazma_memory_vectors")
    assert not _sql(app, "SELECT pg_catalog.to_regclass('public.kazma_memory_vectors')")[0][0]
    said = [f for f in rs.check(app, reference=True) if f.blocking]
    assert not [f for f in said if f.subject == "Kazma's reference schema"], said
    assert lock.arm_at_start(app).armed
    _clean_again(arming)

def test_a_reference_that_cannot_reach_its_scratch_database_is_said_never_an_outage(
        rs: Any, arming: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """A scratch database the reference cannot reach (pg_hba naming
    databases, connections used up; here one that is not there) made the
    makers' pool time out: the timeout escaped as an outage of Kazma's own
    database, the look said "waiting for the database" every 15 minutes and
    never read a drift, and the makers told the availability state (§44)
    Kazma's database was away. Now it is the finding "Kazma's reference
    schema", the rules' own reading still runs -- a planted USING (true) is
    said, taken away and alerted -- and §44's state is unchanged. Control:
    the same makers outside the reference's scope report the outage."""
    from contextlib import contextmanager

    from kazma_core.db import availability, reference_schema

    lock, app = arming["lock"], arming["app"]
    assert lock.arm_at_start(app).armed
    _three_chats(app)
    monkeypatch.setenv("KAZMA_PG_POOL_TIMEOUT", "1")
    gone = psycopg.conninfo.make_conninfo(app, dbname="kazma_reference_not_there")
    made = reference_schema.scratch_database

    @contextmanager
    def unreachable(_url: str, **_kw: Any):
        yield gone

    monkeypatch.setattr(reference_schema, "scratch_database", unreachable)
    monkeypatch.setattr(rs, "_references", {})
    # No prober: an outage said here stays said until the test looks (the
    # tests' own probe answers at once and would end it unseen).
    monkeypatch.setattr(availability, "_spawn_prober", lambda *_a: None)
    availability.reset()
    before = availability.snapshot()
    _sql(app, "CREATE POLICY kz_open ON kazma_chat_sessions AS PERMISSIVE FOR ALL TO PUBLIC USING (true)")
    try:
        assert {"c1", "c2"} <= _space_sessions(app, "sa"), "the control: the planted policy opens sb's chat"
        said = {(f.subject, f.problem) for f in rs.check(app, vector_table="", reference=True) if f.blocking}
        assert any(subject == "Kazma's reference schema" for subject, _ in said), said
        assert any(subject == "kazma_chat_sessions" and "kz_open" in problem for subject, problem in said), said
        arming["alerts"].clear()
        assert lock.check_rules() is not None, "read and said, never raised as the database away"
        assert [a[0] for a in arming["alerts"]] == [lock.NOT_IN_PLACE_ALERT], arming["alerts"]
        assert "Kazma's reference schema" in lock.open_problem().what
        assert _space_sessions(app, "sa") == {"c1"}, "the planted policy is taken away"
        assert availability.snapshot() == before and not availability.is_away()
        with pytest.raises((psycopg.Error, RuntimeError)):
            reference_schema.make(gone)
        assert availability.is_away(), "the control: outside the scope, the makers report an outage"
    finally:
        _sql(app, "DROP POLICY IF EXISTS kz_open ON kazma_chat_sessions")
        availability.reset()
        monkeypatch.setattr(reference_schema, "scratch_database", made)
        monkeypatch.setattr(rs, "_references", {})
    lock.check_rules()  # the reference made again: the rules read clean
    _clean_again(arming)


def test_doctor_and_the_migrate_check_say_how_to_arm(rs: Any, db: dict[str, str],
                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_cli import doctor
    from kazma_core.db import second_lock
    from kazma_core.spaces import identity, preconditions

    monkeypatch.setenv("KAZMA_DATABASE_URL", db["app"])
    monkeypatch.setenv("KAZMA_DB_BACKEND", "postgres")
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    switch = [False]
    monkeypatch.setattr(identity, "enforcement_enabled", lambda: switch[0])
    second_lock._reset_for_tests()  # no start in this process, nothing kept
    (found,) = preconditions.once_on()
    assert not found.ok and "KAZMA_PG_ROW_SECURITY=1" in found.fix and "kazma setup postgres" in found.fix, found
    assert {status for status, _line in doctor._second_lock_rows()} == {doctor.INFO}, "not asked for: shown only"
    monkeypatch.setenv(second_lock.SWITCH, "1")
    (found,) = preconditions.once_on()
    assert not found.ok and "no start of Kazma has said" in found.detail, found  # the switch alone arms nothing
    # The second line: whether the running Kazma armed it (none has said),
    # a warning once the lock is asked for.
    rows = doctor._second_lock_rows()
    assert [status for status, _line in rows] == [doctor.WARN, doctor.WARN] and "arms only once Spaces is on" in \
        rows[0][1] and "not known" in rows[1][1], rows
    switch[0] = True
    rows = doctor._second_lock_rows()
    assert [status for status, _line in rows] == [doctor.INFO, doctor.WARN], rows
    assert "every Kazma table holds its rule" in rows[0][1]
    _sql(db["su"], "ALTER ROLE kazma_space RENAME TO kazma_space_away")
    try:
        rows = doctor._second_lock_rows()
        assert [status for status, _line in rows] == [doctor.WARN, doctor.WARN] and "does not exist" in rows[0][1]
    finally:
        _sql(db["su"], "ALTER ROLE kazma_space_away RENAME TO kazma_space")
