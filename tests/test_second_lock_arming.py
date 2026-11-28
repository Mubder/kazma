"""Arming Spaces' second lock (S4-01 step 6): the rules a process keeps, and their gates.

* Arming needs Spaces enforced by its stored switch: ``row_security.arm``
  refuses otherwise (``as_if_enforced``, the switch-on check, does not
  count), and ``second_lock.arm_at_start`` says why and alerts.
* Spaces switched off at run time disarms the lock with it
  (``identity.prime_enforcement``); switching on never arms (at start only).
  The tests that pin "Spaces off, as before" with the lock not armed rest on
  these two (``tests._as_request.spaces_off``).
* The gates, each from the source with a planted control:
  - nothing in the product arms or disarms but ``row_security`` itself;
  - every Postgres pool the product makes is counted in the armed
    connection budget, with its size by name;
  - every space half's checkout hands a refused right to
    ``second_lock.space_right_refused`` (a restore's lost rights);
  - every refusal of an untold memory address asks first whether a server
    was away (``_store_away``);
  - every space table memory makes is compared by the arming proof
    (``memory.copy_spaces``).

Real Postgres: ``tests/test_pg_second_lock_arming.py``.
"""

from __future__ import annotations

import ast
import importlib.util
import logging
import re
import subprocess
from pathlib import Path

import pytest

from tests._as_request import lock_armed, not_armed

ROOT = Path(__file__).resolve().parents[1]


def _product() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--",
                             "kazma-*/kazma_*/*.py", "scripts/*.py"], cwd=ROOT, capture_output=True, text=True,
                            check=True)
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in sorted(set(listed.stdout.split()))
            if (ROOT / rel).exists()}


def _functions(source: str) -> list[tuple[str, ast.AST]]:
    """(qualified name, node) of every function, methods as Class.method."""
    out: list[tuple[str, ast.AST]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((prefix + child.name, child))
                walk(child, prefix + child.name + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(ast.parse(source), "")
    return out


def _calls(node: ast.AST) -> list[ast.Call]:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call)]


def _name(func: ast.AST) -> str:
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Call):  # _reported_pool_class()(...)
        return _name(func.func) + "()"
    return ""


# ── arming needs Spaces enforced ─────────────────────────────────────────


def test_arming_with_spaces_off_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import row_security
    from kazma_core.spaces import scope

    not_armed(monkeypatch)
    monkeypatch.setattr(scope, "_enforced", False)
    with pytest.raises(row_security.ArmingRefused, match="Spaces is not enforced"):
        row_security.arm()
    with scope.as_if_enforced(), pytest.raises(row_security.ArmingRefused):
        row_security.arm()  # the switch-on check answers as enforced; it never arms
    assert not row_security.armed()
    monkeypatch.setattr(scope, "_enforced", True)
    row_security.arm()
    assert row_security.armed()


def test_arm_at_start_says_why_it_did_not_arm(monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import row_security, second_lock
    from kazma_core.observability import ops_alerts
    from kazma_core.spaces import scope

    not_armed(monkeypatch)
    alerts: list[str] = []
    monkeypatch.setattr(ops_alerts, "alert", lambda key, *_a, **_k: alerts.append(key))
    monkeypatch.setattr(scope, "_enforced", True)
    second_lock._reset_for_tests()
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    state = second_lock.arm_at_start("postgresql://kazma@127.0.0.1:1/kazma")
    assert not state.armed and not state.wanted and alerts == [], "not asked for: no I/O, nothing said"
    monkeypatch.setenv(second_lock.SWITCH, "1")
    state = second_lock.arm_at_start("sqlite:///kazma.db")
    assert not state.armed and "not Postgres" in state.why and alerts == [second_lock.NOT_ARMED_ALERT]
    monkeypatch.setattr(scope, "_enforced", False)
    state = second_lock.arm_at_start("postgresql://kazma@127.0.0.1:1/kazma")
    assert "Spaces is not enforced" in state.why and not row_security.armed()
    monkeypatch.setattr(scope, "_enforced", True)
    state = second_lock.arm_at_start("postgresql://kazma@127.0.0.1:1/kazma")  # nothing listens there
    if importlib.util.find_spec("psycopg") is None:  # CI's light job: no driver, said as such
        assert not state.armed and "psycopg" in state.why, state.why
    else:
        assert not state.armed and "could not be put in place" in state.why, state.why
    assert "127.0.0.1" not in state.why, "said through described_error, no address"
    second_lock._reset_for_tests()


@pytest.mark.parametrize("value,wanted", [("1", True), ("on", True), ("TRUE", True), ("0", False), ("", False)])
def test_the_switch(value: str, wanted: bool) -> None:
    from kazma_core.db import second_lock

    assert second_lock.wanted({second_lock.SWITCH: value}) is wanted


# ── Spaces switched off at run time ──────────────────────────────────────


def test_switching_spaces_off_disarms_the_lock(monkeypatch: pytest.MonkeyPatch,
                                               caplog: pytest.LogCaptureFixture) -> None:
    """Step 3 review M3: armed at start only, a switch-off left the lock armed
    and every unbound checkout refused until a restart. Controls: a read that
    keeps it on, and switching on, change nothing."""
    from kazma_core.db import row_security, second_lock
    from kazma_core.spaces import identity, scope

    lock_armed(monkeypatch, True)
    monkeypatch.setattr(scope, "_enforced", True)
    second_lock._reset_for_tests()
    switch = [True]
    monkeypatch.setattr(identity, "enforcement_enabled", lambda: switch[0])
    identity.prime_enforcement()
    assert row_security.armed(), "still on: still armed"
    caplog.set_level(logging.WARNING, logger="kazma_core.db.second_lock")
    switch[0] = False
    identity.prime_enforcement()
    assert not scope.spaces_enforced() and not row_security.armed()
    assert "Spaces was switched off: the second lock is disarmed with it" in caplog.text
    assert second_lock._last_arming().disarmed == "Spaces was switched off"
    switch[0] = True
    identity.prime_enforcement()
    assert scope.spaces_enforced() and not row_security.armed(), "switching on never arms: at start only"
    second_lock._reset_for_tests()


def test_spaces_off_tests_rest_on_these() -> None:
    """``tests._as_request.spaces_off`` names this file's tests as what makes
    "Spaces off, the lock not armed" the only Spaces-off state."""
    from tests import _as_request

    named = set(re.findall(r"test_[a-z_]+", _as_request.spaces_off.__doc__ or ""))
    here = (ROOT / "tests" / "test_second_lock_arming.py").read_text(encoding="utf-8")
    there = (ROOT / "tests" / "test_pg_second_lock_arming.py").read_text(encoding="utf-8")
    assert named, "spaces_off names the tests it rests on"
    for name in named:
        assert f"def {name}(" in here + there, f"spaces_off rests on {name}, which is gone"


# ── gate: only row_security arms ─────────────────────────────────────────


def _arms_by_hand(source: str) -> list[int]:
    found: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            name = _name(node.func)
            if name == "_arm":
                found.append(node.lineno)
            elif name == "setattr" and any(isinstance(a, ast.Constant) and a.value == "_armed" for a in node.args):
                found.append(node.lineno)
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Attribute) and t.attr == "_armed" for t in targets):
                found.append(node.lineno)
    return found


def test_nothing_in_the_product_arms_but_row_security() -> None:
    files = _product()
    assert "kazma-core/kazma_core/db/second_lock.py" in files, "the gate must read the git-listed product"
    found = [f"{rel}:{n}" for rel, source in files.items()
             if rel != "kazma-core/kazma_core/db/row_security.py" for n in _arms_by_hand(source)]
    assert not found, f"arm through row_security.arm() (Spaces enforced) or disarm(): {found}"


@pytest.mark.parametrize("planted", ["row_security._arm(True)", "_arm()", 'setattr(rs, "_armed", True)',
                                     "row_security._armed = True"])
def test_the_arming_gate_finds_a_planted_arm(planted: str) -> None:
    assert _arms_by_hand(f"x = 1\n{planted}\n") == [2]


# ── gate: every pool is in the armed budget ───────────────────────────────

#: Every Postgres pool the product makes, by where it is made, and the line
#: of ``second_lock._armed_pools`` that counts it.
POOLS = {
    "kazma-core/kazma_core/db/postgres_pool.py::PostgresPool.__init__": "the shared pool",
    "kazma-core/kazma_core/db/postgres_pool.py::PostgresPool._space_half": "its space half (shared)",
    "kazma-core/kazma_core/db/postgres_pool.py::get_postgres_pool": "the shared pool (made once)",
    "kazma-core/kazma_core/checkpoints_pg.py::open_postgres_checkpointer": "a checkpointer, by its caller's size",
    "kazma-core/kazma_core/checkpoints_pg.py::_reported_pool_class.ReportedCheckpointPool._space_half":
        "its space half (a checkpointer)",
    "kazma-core/kazma_core/agent_runner.py::KazmaAgent._ensure_graph": "the agent's checkpointer",
    "kazma-gateway/kazma_gateway/stores/checkpoint.py::create_checkpoint_manager": "the chat apps' checkpointer",
    "kazma-core/kazma_core/memory/state_backend.py::PostgresStateBackend._get_pool": "the memory mirror's pool",
}
_MAKERS = {"ConnectionPool", "AsyncConnectionPool", "PostgresPool", "_reported_pool_class()",
           "open_postgres_checkpointer"}
#: The sizes the budget reads, by name: a literal at a site would not be.
#: ``max_size`` / ``_max_size``: a function's parameter, or a space half as
#: large as its own pool.
_SIZES = {"CHAT_APPS_POOL_MAX", "AGENT_POOL_MAX", "MIRROR_POOL_MAX", "max_size", "_max_size"}


def _pools_made(rel: str, source: str) -> tuple[set[str], list[str]]:
    """Where *source* makes a pool (the innermost function), and the sites
    whose size is no named size."""
    innermost: dict[int, str] = {}
    calls: dict[int, ast.Call] = {}
    for qual, fn in _functions(source):  # a function before the ones inside it
        for call in _calls(fn):
            innermost[id(call)] = qual
            calls[id(call)] = call
    made: set[str] = set()
    sized: list[str] = []
    for key, call in calls.items():
        if _name(call.func) not in _MAKERS:
            continue
        where = f"{rel}::{innermost[key]}"
        made.add(where)
        size = next((k.value for k in call.keywords if k.arg == "max_size"), None)
        if size is not None and not (isinstance(size, (ast.Name, ast.Attribute)) and _name(size) in _SIZES):
            sized.append(f"{where}: max_size={ast.unparse(size)}")
    return made, sized


def test_every_pool_the_product_makes_is_in_the_armed_budget() -> None:
    made: set[str] = set()
    sized: list[str] = []
    for rel, source in _product().items():
        if "Pool" not in source and "open_postgres_checkpointer" not in source:
            continue
        found, literal = _pools_made(rel, source)
        made |= found
        sized += literal
    assert made - set(POOLS) == set(), (
        "a Postgres pool the second lock's connection budget does not count: add it to "
        f"db/second_lock._armed_pools and to POOLS here: {sorted(made - set(POOLS))}")
    assert set(POOLS) - made == set(), f"stale entries: {sorted(set(POOLS) - made)}"
    assert not sized, f"a pool's size must be the named constant the budget reads: {sized}"


def test_the_pool_gate_finds_a_planted_pool() -> None:
    planted = ("def open_cache(dsn):\n    return ConnectionPool(dsn, max_size=6)\n"
               "async def saver():\n    return await open_postgres_checkpointer(dsn, max_size=CHAT_APPS_POOL_MAX)\n")
    made, sized = _pools_made("kazma-core/kazma_core/x.py", planted)
    assert made == {"kazma-core/kazma_core/x.py::open_cache", "kazma-core/kazma_core/x.py::saver"}
    assert sized == ["kazma-core/kazma_core/x.py::open_cache: max_size=6"]


def test_the_budget_counts_each_half_as_large_as_its_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import second_lock

    monkeypatch.setattr(second_lock, "_mirror_address", lambda: "")
    monkeypatch.setenv("KAZMA_PG_POOL_MAX", "12")
    pools = second_lock._armed_pools()
    assert [n for _w, n in pools] == [12, 12, 10, 10, 8, 8]
    budget = second_lock.Budget(pools, second_lock.HEADROOM, 100, 3, 0)
    assert budget.need == 70 and budget.room == 97 and budget.fits
    assert not second_lock.Budget(pools, second_lock.HEADROOM, 60, 3, 0).fits


# ── gate: a space half's refused right is looked at ──────────────────────


def _checkouts_without_the_look(source: str) -> list[str]:
    """Functions that check out from a space half and handle the driver's
    errors, without handing them to ``space_right_refused``."""
    out = []
    for qual, fn in _functions(source):
        names = {_name(c.func) for c in _calls(fn)}
        if "_space_half" not in names or qual.endswith("._space_half"):
            continue
        if not any(isinstance(n, ast.ExceptHandler) for n in ast.walk(fn)):
            out.append(f"{qual}: no handler")
        elif "space_right_refused" not in names:
            out.append(qual)
    return out


def test_every_space_half_checkout_looks_at_a_refused_right() -> None:
    files = _product()
    checked = 0
    for rel in ("kazma-core/kazma_core/db/postgres_pool.py", "kazma-core/kazma_core/checkpoints_pg.py"):
        assert not _checkouts_without_the_look(files[rel]), (rel, _checkouts_without_the_look(files[rel]))
        checked += sum(1 for q, fn in _functions(files[rel]) if "_space_half" in {_name(c.func) for c in _calls(fn)}
                       and not q.endswith("._space_half"))
    assert checked >= 2, "the shared pool's and the checkpointer's checkouts"
    others = [rel for rel, s in files.items() if "_space_half(" in s and rel not in (
        "kazma-core/kazma_core/db/postgres_pool.py", "kazma-core/kazma_core/checkpoints_pg.py")]
    assert not others, f"a space half used elsewhere: gate it here too: {others}"


def test_the_look_gate_finds_a_checkout_that_drops_the_right() -> None:
    planted = ("class P:\n    def checkout(self):\n        try:\n            self._space_half()\n"
               "        except Exception as exc:\n            raise\n")
    assert _checkouts_without_the_look(planted) == ["P.checkout"]


# ── gate: an untold memory address asks whether a server was away ────────


def _refuses_untold_without_asking(source: str) -> list[str]:
    out = []
    for qual, fn in _functions(source):
        raised = [n for n in ast.walk(fn) if isinstance(n, ast.Raise) and n.exc is not None
                  and _name(getattr(n.exc, "func", n.exc)) == "_UntoldDatabase"]
        if raised and "_store_away" not in {_name(c.func) for c in _calls(fn)}:
            out.append(qual)
    return out


def test_an_untold_memory_address_is_refused_only_after_asking_for_an_outage() -> None:
    files = _product()
    raising = [rel for rel, s in files.items() if "raise _UntoldDatabase" in s]
    assert raising == ["kazma-core/kazma_core/memory/state_backend.py"], raising
    assert not _refuses_untold_without_asking(files[raising[0]])
    away = dict(_functions(files[raising[0]]))["_store_away"]
    assert "identity_away" in {_name(c.func) for c in _calls(away)}


def test_the_untold_gate_finds_a_planted_refusal() -> None:
    planted = "def door(x):\n    if x is None:\n        raise _UntoldDatabase('no')\n"
    assert _refuses_untold_without_asking(planted) == ["door"]


# ── gate: memory's space tables are compared by the proof ─────────────────


def _memory_space_tables(files: dict[str, str]) -> set[str]:
    """The tables of RULES that memory's own code makes."""
    from kazma_core.db import row_security

    made: set[str] = set()
    for rel, source in files.items():
        if rel.startswith("kazma-core/kazma_core/memory/"):
            made |= set(re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", source))
    return {t for t in made if t in row_security.RULES and row_security.RULES[t].kind == "space"}


def test_every_space_table_memory_makes_is_compared_by_the_proof() -> None:
    from kazma_core.memory import copy_spaces

    tables = _memory_space_tables(_product())
    assert tables >= {"kazma_episodes", "kazma_beliefs"}, tables
    assert tables <= set(copy_spaces._MIRROR_TABLES), (
        f"memory makes a space's table the arming proof does not compare: {tables - set(copy_spaces._MIRROR_TABLES)}")


def test_the_copy_gate_finds_a_planted_table(monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import row_security

    monkeypatch.setitem(row_security.RULES, "kazma_memory_notes", row_security._space())
    planted = {"kazma-core/kazma_core/memory/notes.py": "CREATE TABLE IF NOT EXISTS kazma_memory_notes (id TEXT)"}
    assert _memory_space_tables(planted) == {"kazma_memory_notes"}
