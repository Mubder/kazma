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
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

import tests.test_pg_row_security as row_rules
from tests.test_pg_row_security import KNOWN, _sql

#: The step 2 suite's private database and rules, as fixtures here too.
db = row_rules.db
rs = row_rules.rs

try:
    import psycopg
except ImportError:  # CI's light job has no psycopg: collected and skipped, so the counts agree
    psycopg = None

pytestmark = [pytest.mark.postgres, pytest.mark.skipif(psycopg is None, reason="psycopg is not installed")]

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
        key, what, _since, _fix = lock.open_problem()
        assert key == lock.NOT_IN_PLACE_ALERT and "every_session" in what
        assert not lock.precondition(app)[0], "a second person waits"
    finally:
        _sql(db["su"], "ALTER ROLE kazma_space NOBYPASSRLS")
        _sql(app, "DROP VIEW IF EXISTS every_session")
    assert lock.check_rules() == []
    assert lock.open_problem() is None and lock.precondition(app)[0]


# ── what the owner is shown (step 6) ─────────────────────────────────────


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
    rows = doctor._second_lock_rows()
    assert [status for status, _line in rows] == [doctor.WARN] and "arms only once Spaces is on" in rows[0][1]
    switch[0] = True
    rows = doctor._second_lock_rows()
    assert [status for status, _line in rows] == [doctor.INFO], rows
    assert "every Kazma table holds its rule" in rows[0][1]
    _sql(db["su"], "ALTER ROLE kazma_space RENAME TO kazma_space_away")
    try:
        rows = doctor._second_lock_rows()
        assert [status for status, _line in rows] == [doctor.WARN] and "does not exist" in rows[0][1], rows
    finally:
        _sql(db["su"], "ALTER ROLE kazma_space_away RENAME TO kazma_space")
