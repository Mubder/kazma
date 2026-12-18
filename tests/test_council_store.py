"""The council store: every row is its person's, in its space; delete and a
space's erase take every table; a dead driver reads as interrupted.

* Delete takes every row of the council from every table the schema makes
  (control: a table added to the schema and not to ``TABLES`` is caught).
* A space's erase and export cover every council table (the store is a
  ``row`` store: ``spaces.space_data`` walks its tables by ``tenant_id``),
  and another space's rows stay.
* Another space's council, or another person's in the same space, answers
  exactly as an unknown one, at every read and write of the store and the
  engine (the routes' own cases are in ``tests/_council_space_cases.py``).
* A driver of another boot is read as a pause by the restart, writing
  nothing; the next write settles it.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest
from kazma_core.council import engine, store
from kazma_core.spaces.scope import bind_scope


def _council(tenant="default", asker="owner", *, driver="d") -> str:
    cid = "c" + str(time.monotonic_ns())[-12:]
    store.create_council(tenant=tenant, asker=asker, council_id=cid, title="t", subject="secret subject",
                         language="en", seats=[{"letter": x, "provider": "p", "model": f"m{x}"} for x in "AB"],
                         max_rounds=0, cap_usd=2.0, cap_tokens=1_000_000, close_reserve_usd=0.0,
                         close_reserve_tokens=0, sealed_view="sealed", settings={}, driver=driver)
    info = store.begin_turn(cid, driver, kind="opening", round_no=1, seat="A", provider="p", model="mA",
                            reserve_usd=0.01, reserve_tokens=10)
    store.finish_turn(cid, info["id"], state="done", text="t", cost_usd=0.001,
                      items=[{"new": True, "name": "n", "statement": "s", "stance": "agree", "why": "w"}])
    store.add_me_message(tenant, asker, cid, text="hello", to="all", author=asker)
    return cid


def _tables() -> set[str]:
    with store._connection() as conn:
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                           "AND name NOT LIKE 'sqlite_%'")}


def _rows_of(cid: str) -> dict[str, int]:
    out = {}
    with store._connection() as conn:
        for table in sorted(_tables()):
            column = "id" if table == "councils" else "council_id"
            out[table] = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {column} = ?", (cid,)).fetchone()[0]
    return out


def test_delete_takes_every_row_from_every_table():
    keep = _council()
    cid = _council()
    assert set(store.TABLES) == _tables(), "a table the schema makes is missing from TABLES"
    assert all(n > 0 for n in _rows_of(cid).values())
    assert store.delete_council("default", "owner", cid)
    assert set(_rows_of(cid).values()) == {0}
    assert all(n > 0 for n in _rows_of(keep).values())
    assert store.load_state("default", "owner", cid) is None


def test_control_a_table_left_out_of_tables_is_caught():
    with store._connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS council_extra_probe (council_id TEXT)")
    try:
        assert set(store.TABLES) != _tables()
    finally:
        with store._connection() as conn:
            conn.execute("DROP TABLE council_extra_probe")


def test_another_space_or_person_reads_and_writes_nothing():
    cid = _council("space_a", "amal")
    for tenant, asker in (("space_b", "amal"), ("space_a", "badr")):
        assert store.load_state(tenant, asker, cid) is None
        assert cid not in {c["id"] for c in store.list_councils(tenant, asker)}
        assert store.add_me_message(tenant, asker, cid, text="x", to="all", author=asker) is None
        assert not store.set_seat(tenant, asker, cid, "A", resting=True)
        assert not store.resume(tenant, asker, cid, "t2")
        assert not store.claim_driver(tenant, asker, cid, "t2")
        assert store.cut_writing(tenant, asker, cid) == 0
        assert not store.settle_orphans(tenant, asker, cid)
        assert not store.delete_council(tenant, asker, cid)
        assert not store.finish_council(cid, "cancelled", "x", tenant=tenant, asker=asker)
    assert store.load_state("space_a", "amal", cid) is not None
    # Control: the owner of the council reads it, so the checks above are
    # not passing on a council that is simply not there.
    assert store.list_councils("space_a", "amal")[0]["id"] == cid


@pytest.mark.parametrize("space,person", [("space_b", "amal"), ("space_a", "badr")])
def test_the_engine_answers_another_spaces_council_as_unknown(space, person):
    cid = _council("space_a", "amal")

    async def every_door():
        with bind_scope(space, person):
            assert await engine.read(cid) is None
            assert cid not in {c["id"] for c in await engine.listing()}
            for call in (engine.say(cid, "hi"), engine.stop(cid), engine.continue_council(cid),
                         engine.close(cid), engine.rest(cid, "A", True), engine.delete(cid)):
                with pytest.raises(engine.CouncilRefused) as refused:
                    await call
                assert refused.value.code == "not_found"
        with bind_scope("space_a", "amal"):
            assert await engine.read(cid) is not None

    asyncio.run(every_door())


def test_a_dead_driver_reads_as_interrupted_and_the_next_write_settles_it(monkeypatch):
    cid = _council()
    info = store.begin_turn(cid, "d", kind="full", round_no=2, seat="B", provider="p", model="mB",
                            reserve_usd=0.2, reserve_tokens=50)
    with store._connection() as conn:
        conn.execute("UPDATE councils SET driver = 'deadboot:1' WHERE id = ?", (cid,))
    path = store._db_path()
    before = sqlite3.connect(path).execute("SELECT rev FROM councils WHERE id = ?", (cid,)).fetchone()[0]
    read = store.load_state("default", "owner", cid)
    assert read["council"]["status"] == "paused" and read["council"]["pause_reason"] == "interrupted"
    cut = next(m for m in read["messages"] if m["id"] == info["id"])
    assert cut["state"] == "cut"
    after = sqlite3.connect(path).execute("SELECT rev, status FROM councils WHERE id = ?", (cid,)).fetchone()
    assert after == (before, "running"), "a read wrote"
    assert store.settle_orphans("default", "owner", cid)
    state = store.load_state("default", "owner", cid)
    assert state["council"]["status"] == "paused" and state["council"]["driver"] == ""
    assert state["council"]["reserved_usd"] == pytest.approx(0.0)
    assert next(m for m in state["messages"] if m["id"] == info["id"])["note"] == "cut_restart"


def test_a_space_erase_and_export_find_every_council_table_by_its_space():
    """The erase and the export walk every table of a row store by its space
    column (the generic cases, ``tests/test_space_export_erase.py``, plant
    and erase every row store, this one included); every council table has
    one, so none is refused as unknown and none is left behind."""
    from kazma_core.spaces import space_data

    _council("space_e", "amal")
    assert "council.db" in {name for name, _path in space_data.store_paths()}
    with store._connection() as conn:
        for table in store.TABLES:
            columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            rule = space_data._table_rule("council.db", table, columns)
            assert rule is not None and rule.column == "tenant_id", table
    # Control: a table with no space column has no rule, and would be refused.
    assert space_data._table_rule("council.db", "council_probe", {"council_id", "text"}) is None
