"""Arming Spaces' second lock (S4-01 step 6): the rules a process keeps, and their gates.

* Arming needs Spaces enforced by its stored switch: ``row_security.arm``
  refuses otherwise (``as_if_enforced``, the switch-on check, does not
  count), and ``second_lock.arm_at_start`` says why and alerts.
* Spaces switched off at run time disarms the lock with it
  (``identity.prime_enforcement``); switching on never arms (at start only).
  The tests that pin "Spaces off, as before" with the lock not armed rest on
  these two (``tests._as_request.spaces_off``). The disarm is said: the
  alert ``spaces.second_lock_disarmed`` and an open problem.
* On Postgres a second person waits for the lock (S1-33's row
  ``second_lock``): refused, with why and what closes it, until it is armed
  at the start and its rules are in place now; read by the server from its
  own state, by a command from the record the server keeps (never the
  database's address); "n/a" on SQLite.
* The 15-minute look while armed puts a drifted rule back and says so, or
  raises the alert and an open problem; it never disarms. The Dashboard's
  open problems list the lock's state in English and Arabic.
* The step 6 review: "put back" only when the rules read clean again after
  ``apply`` and the removal of what opens rows (H1); a start without the
  switch over an armed record, or with people in Spaces, is said (H2); an
  outage is the outage's, never lost rights (M1); the record is written
  under the state's lock (L1) and read only while the process that kept it
  runs (L2).
* The gates, each from the source with a planted control:
  - only Spaces switched off disarms: a problem found while running never
    does;
  - every reason not to arm says what closes it;
  - every alert the lock names is in the catalog;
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
    "kazma-core/kazma_core/db/reference_schema.py::_make_shared":
        "the second lock's reference, one maker at a time in its scratch database: within HEADROOM",
    "kazma-core/kazma_core/db/reference_schema.py::_make_checkpoints._setup":
        "the second lock's reference, one maker at a time in its scratch database: within HEADROOM",
}
_MAKERS = {"ConnectionPool", "AsyncConnectionPool", "PostgresPool", "_reported_pool_class()",
           "open_postgres_checkpointer"}
#: The sizes the budget reads, by name: a literal at a site would not be.
#: ``max_size`` / ``_max_size``: a function's parameter, or a space half as
#: large as its own pool.
_SIZES = {"CHAT_APPS_POOL_MAX", "AGENT_POOL_MAX", "MIRROR_POOL_MAX", "REFERENCE_POOL_MAX", "max_size",
          "_max_size"}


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


# ── what a second person waits for (S1-33's row second_lock) ─────────────

_PG = "postgresql://kazma@127.0.0.1:1/kazma"


@pytest.fixture
def record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The server's record in a folder of the test's own, and this process as
    if no server had started in it; the catalog's role read taken away."""
    from kazma_core.db import second_lock

    path = tmp_path / "second_lock.json"  # second_lock.RECORD_FILE
    # raising=False: run on the code before, the tests fail on what they
    # check, not here.
    monkeypatch.setattr(second_lock, "record_path", lambda: path, raising=False)
    monkeypatch.setattr(second_lock, "_role_words", lambda _address: "", raising=False)
    second_lock._reset_for_tests()
    yield path
    second_lock._reset_for_tests()


def _another_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """This process as a command run beside the server: no start of its own."""
    from kazma_core.db import second_lock

    monkeypatch.setattr(second_lock, "_last", second_lock.Arming())


def _catalog(monkeypatch: pytest.MonkeyPatch, *problems: str) -> None:
    from kazma_core.db import row_security

    found = [row_security.Finding(p.split(":")[0], p.split(": ", 1)[-1]) for p in problems]
    monkeypatch.setattr(row_security, "check", lambda _url, **_kw: list(found))


def test_on_sqlite_the_second_lock_does_not_apply(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import second_lock
    from kazma_core.spaces import preconditions

    holds, detail, fix, applies, _why = second_lock.precondition("sqlite:///kazma.db")
    assert holds and not applies and detail.startswith("does not apply") and fix == ""
    monkeypatch.setattr(second_lock, "_database_url", lambda: "")
    (found,) = preconditions.once_on()
    assert found.id == "second_lock" and found.ok and not found.applies, found
    assert not record.exists(), "asked, nothing is written"


def test_on_postgres_a_second_person_waits_for_the_armed_lock(record: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """The precondition, from a command beside the server (the record) and in
    the server (its own state). Each "no" names why and what closes it; the
    one "yes" is armed at the start, the process still armed, and the
    catalog holding its rules now."""
    from kazma_core.db import second_lock
    from kazma_core.spaces import scope

    not_armed(monkeypatch)
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    holds, detail, fix, applies, _why = second_lock.precondition(_PG)
    assert (holds, applies) == (False, True) and "no start of Kazma has said" in detail and fix == \
        second_lock.ARM_STEPS
    # The start with the switch off keeps that, and a command reads it.
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    second_lock.arm_at_start(_PG)
    assert second_lock.read_record(record).reason == second_lock.OFF
    _another_process(monkeypatch)
    holds, detail, fix, _, why = second_lock.precondition(_PG)
    assert not holds and "the switch is off" in detail and "as it kept it" in detail and why == "off"
    assert "kazma setup postgres" in fix and second_lock.SWITCH in fix and "reload" in fix
    # The server's own start, asked for with Spaces off: in this process.
    monkeypatch.setenv(second_lock.SWITCH, "1")
    monkeypatch.setattr(scope, "_enforced", False)
    second_lock.arm_at_start(_PG)
    holds, detail, fix, _, why = second_lock.precondition(_PG)
    assert not holds and "this server's start" in detail and "Spaces is not enforced" in detail
    assert why == "spaces_off"
    assert "--switch-on" in fix
    # Armed at the start, the process armed, the catalog whole: it holds.
    lock_armed(monkeypatch, True)
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)
    _catalog(monkeypatch)
    holds, detail, fix, _, why = second_lock.precondition(_PG)
    assert holds and "armed at this server's start" in detail and fix == ""
    _another_process(monkeypatch)
    assert second_lock.precondition(_PG)[0], "a command reads the same from the record"
    # The catalog changed since: refused, said, and what closes it.
    _catalog(monkeypatch, "kazma_episodes: row security is off")
    holds, detail, fix, _, why = second_lock.precondition(_PG)
    assert not holds and "differ now" in detail and "kazma_episodes" in detail and "row_security.py" in fix
    assert why == "differ_now"


def test_a_state_the_process_lost_is_refused(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Armed at the start and no longer armed in the process, disarmed, or
    with rules not put back: each refuses. Control: the same armed state
    holds."""
    from kazma_core.db import second_lock

    _catalog(monkeypatch)
    lock_armed(monkeypatch, True)
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)
    assert second_lock.precondition(_PG)[0], "the control: armed and whole"
    not_armed(monkeypatch)
    holds, detail, _fix, _, why = second_lock.precondition(_PG)
    assert not holds and "no longer armed in this process" in detail and why == "not_here"
    lock_armed(monkeypatch, True)
    second_lock._changed(rules_missing="a look: kazma_space: does not exist")
    holds, detail, fix, _, why = second_lock.precondition(_PG)
    assert not holds and "not all in place" in detail and "every 15 minutes" in fix and why == "rules_missing"
    second_lock._changed(armed=False, rules_missing="", disarmed="Spaces was switched off")
    holds, detail, fix, _, why = second_lock.precondition(_PG)
    assert not holds and "Spaces was switched off" in detail and "--switch-on" in fix and why == "disarmed"


def test_a_record_that_is_not_one_is_said(record: Path) -> None:
    from kazma_core.db import second_lock

    assert second_lock.read_record(record) is None
    record.write_text('{"armed": "yes"}', encoding="utf-8")
    with pytest.raises(ValueError, match="not the second lock's record"):
        second_lock.read_record(record)
    record.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        second_lock.read_record(record)


def test_the_record_never_holds_the_address(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import second_lock

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    monkeypatch.setenv(second_lock.SWITCH, "1")
    second_lock.arm_at_start("postgresql://kazma:s3cret-pass@db.example:5432/kazma")
    text = record.read_text(encoding="utf-8")
    assert "s3cret-pass" not in text and "db.example" not in text, text
    second_lock._reset_for_tests()
    second_lock.arm_at_start("sqlite:///kazma.db")
    assert not record.exists(), "not Postgres: nothing kept"


# ── at run time: said, and never disarmed for a problem ──────────────────


def test_a_disarm_at_run_time_is_said_and_open(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Decision 3: an install that was armed and is not now raises the alert
    and an open problem. Before step 6's finish it was a log line only."""
    from kazma_core.db import second_lock
    from kazma_core.spaces import identity, scope

    alerts: list[tuple[str, str]] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, _title, detail="", **kw: alerts.append((key, kw.get("severity"))) or True)
    lock_armed(monkeypatch, True)
    monkeypatch.setattr(scope, "_enforced", True)
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)
    assert second_lock.open_problem() is None, "armed and whole: nothing open"
    switch = [False]
    monkeypatch.setattr(identity, "enforcement_enabled", lambda: switch[0])
    identity.prime_enforcement()
    assert alerts == [("spaces.second_lock_disarmed", "warn")], "said, beside the log line of before"
    key, what, since, fix = second_lock.open_problem()[:4]
    assert key == second_lock.DISARMED_ALERT and "switched off" in what and since and "--switch-on" in fix
    kept = second_lock.read_record(record)
    assert not kept.armed and kept.disarmed == "Spaces was switched off"


def _armed_by_start(monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import second_lock

    lock_armed(monkeypatch, True)
    monkeypatch.setattr(second_lock, "_armed_on", _PG)
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)


def _readings(monkeypatch: pytest.MonkeyPatch, *readings: list[str]) -> list[int]:
    """``row_security.check`` answering each reading in turn (the last one
    again after that); the number of reads so far, in a list."""
    from kazma_core.db import row_security

    left, reads = [list(r) for r in readings], [0]

    def check(_url: str, **_kw: object) -> list:
        reads[0] += 1
        found = left.pop(0) if len(left) > 1 else left[0]
        return [row_security.Finding(p.split(":")[0], p.split(": ", 1)[-1]) for p in found]

    monkeypatch.setattr(row_security, "check", check)
    return reads


def _removes(monkeypatch: pytest.MonkeyPatch, removed: list[str] | None = None,
             left: list[str] | None = None) -> list[str]:
    """``row_security.remove_opening`` answering *removed* and *left*; the
    addresses it was asked for. ``raising=False``: on the code before it
    did not exist, and the test fails on what the look says."""
    from kazma_core.db import row_security

    asked: list[str] = []

    def remove(url: str, **_kw: object) -> object:
        asked.append(url)
        made = getattr(row_security, "Removed", None)
        return made(removed=list(removed or []), left=list(left or [])) if made else None

    monkeypatch.setattr(row_security, "remove_opening", remove, raising=False)
    return asked


def test_the_cadence_look_puts_a_drifted_rule_back_and_says_so(record: Path,
                                                                monkeypatch: pytest.MonkeyPatch) -> None:
    """A rule changed by hand while armed (row security off) is found by the
    15-minute look, put back by a whole apply, read again and said; one not
    put back is the alert and an open problem, and the lock stays armed.
    Controls: a whole catalog does nothing, and a process the start did not
    arm reads nothing."""
    from kazma_core.db import row_security, second_lock

    alerts: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, *_a, **_k: alerts.append(key) or True)
    applied: list[str] = []
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: applied.append(url) or row_security.Applied())
    _removes(monkeypatch)
    off = ["kazma_episodes: row security is off"]
    _readings(monkeypatch, off, [])
    lock_armed(monkeypatch, True)
    assert second_lock.check_rules() is None and applied == [], "not armed by a start: nothing read"
    _armed_by_start(monkeypatch)
    assert second_lock.check_rules() == off
    assert applied == [_PG] and alerts == [second_lock.PUT_BACK_ALERT]
    assert second_lock.open_problem() is None and row_security.armed()
    # Not put back: the alert, an open problem, still armed.
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied(refused="no right"))
    _readings(monkeypatch, off)
    second_lock.check_rules()
    assert alerts[-1] == second_lock.NOT_IN_PLACE_ALERT and row_security.armed()
    key, what, _since, _fix = second_lock.open_problem()[:4]
    assert key == second_lock.NOT_IN_PLACE_ALERT and "row security is off" in what
    assert "no right" in second_lock.read_record(record).rules_missing
    # Put back by hand since: the next look finds it whole and the problem leaves.
    _readings(monkeypatch, [])
    assert second_lock.check_rules() == []
    assert second_lock.open_problem() is None and not second_lock.read_record(record).rules_missing


# ── the step 6 review: H1, H2, M1, L1, L2 ─────────────────────────────────


def test_a_look_says_put_back_only_when_the_rules_read_clean_again(record: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """Review H1: ``apply`` mends only Kazma's own pieces, and its
    "complete" said nothing of a foreign permissive policy (``USING
    (true)``): the look said "put back" every 15 minutes and cleared the
    problem while every space read every row. Now what opens rows is
    removed as the owner and the rules are read again: still there is the
    alert and the open problem, naming it. Control: a clean second reading,
    after the removal, is said as put back with what was removed."""
    from kazma_core.db import row_security, second_lock

    alerts: list[tuple[str, str]] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, _title, detail="", **_k: alerts.append((key, detail)) or True)
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied())
    _armed_by_start(monkeypatch)
    foreign = ["kazma_episodes: policies that are not Kazma's: open_all"]
    asked = _removes(monkeypatch, left=["kazma_episodes: InsufficientPrivilege"])
    reads = _readings(monkeypatch, foreign, foreign)
    second_lock.check_rules()
    assert [key for key, _ in alerts] == [second_lock.NOT_IN_PLACE_ALERT], alerts
    assert "open_all" in alerts[0][1] and reads[0] == 2 and asked == [_PG]
    key, what, _since, _fix = second_lock.open_problem()[:4]
    assert key == second_lock.NOT_IN_PLACE_ALERT and "open_all" in what
    assert not second_lock.precondition(_PG)[0], "a second person waits"
    # The control: removed as the owner, read again, clean.
    alerts.clear()
    _removes(monkeypatch, removed=["kazma_episodes: the policy open_all (not Kazma's)"])
    _readings(monkeypatch, foreign, [])
    assert second_lock.check_rules() == foreign
    assert [key for key, _ in alerts] == [second_lock.PUT_BACK_ALERT]
    assert "Removed as the owner: kazma_episodes: the policy open_all" in alerts[0][1]
    assert second_lock.open_problem() is None


def test_a_look_says_put_back_only_when_apply_was_whole(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The third review (L-1): a clean second reading after an ``apply``
    that left a table not taken, or something it could not mend, was said
    as put back, and what ``apply`` could not do was dropped. Now "put
    back" needs ``apply`` whole as well; else the alert and the open
    problem, naming the table. Control: a whole ``apply`` and a clean
    reading are said as put back."""
    from kazma_core.db import row_security, second_lock

    alerts: list[tuple[str, str]] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, _title, detail="", **_k: alerts.append((key, detail)) or True)
    _armed_by_start(monkeypatch)
    _removes(monkeypatch)
    off = ["kazma_chat_sessions: row security is off"]
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied(
        left=["kazma_chat_sessions"], unresolved=["schema public: the space role may not use the schema"]))
    _readings(monkeypatch, off, [])
    second_lock.check_rules()
    assert [key for key, _ in alerts] == [second_lock.NOT_IN_PLACE_ALERT], alerts
    assert "not taken in time" in alerts[0][1] and "may not use the schema" in alerts[0][1], alerts
    assert not second_lock.precondition(_PG)[0], "a second person waits"
    # The control: whole, and clean.
    alerts.clear()
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied())
    _readings(monkeypatch, off, [])
    assert second_lock.check_rules() == off
    assert [key for key, _ in alerts] == [second_lock.PUT_BACK_ALERT] and second_lock.open_problem() is None


def test_the_dashboard_says_what_the_problem_names(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The third review: the page's own sentence for a reason replaced the
    source's English, and with it which view or role was meant. The open
    problem now carries what it names, as data, and ``/api/problems`` keeps
    it beside the sentence in either language."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.db import row_security, second_lock
    from kazma_core.observability import open_problems as op
    from kazma_ui import i18n
    from kazma_ui.problems_api import create_problems_router

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    _armed_by_start(monkeypatch)
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied())
    _removes(monkeypatch)
    view = ["every_session: a view runs as its owner and shows every space's rows"]
    _readings(monkeypatch, view, view)
    second_lock.check_rules()
    assert second_lock.open_problem().names == ["every_session"]
    monkeypatch.setattr(op, "_SOURCES", (op._second_lock,))
    app = FastAPI()
    app.include_router(create_problems_router())
    client = TestClient(app)
    for lang in ("en", "ar"):
        monkeypatch.setattr(i18n, "current_language", lambda lang=lang: lang)
        (problem,) = client.get("/api/problems").json()["problems"]
        assert problem["detail"] == i18n.t("settings.people_pre_why.rules_missing", lang)
        assert problem["names"] == ["every_session"], problem


def test_a_record_kept_by_an_older_kazma_still_reads(record: Path) -> None:
    """A record with no ``names`` (kept before they were) is a record, not
    "unreadable": a start without the switch would say it as unknown."""
    import json

    from kazma_core.db import second_lock

    second_lock._record(second_lock.Arming(armed=False, wanted=True, reason="off"), keep=True)
    kept = json.loads(record.read_text(encoding="utf-8"))
    kept.pop("names")
    record.write_text(json.dumps(kept), encoding="utf-8")
    assert second_lock.read_record(record).names == []


def _registry(*others: str) -> dict:
    """The identity registry with the owner and *others*' accounts."""
    from kazma_core.spaces import scope

    ids = [scope.OWNER_ACCOUNT_ID, *others]
    return {"accounts": {a: {"id": a, "name": a} for a in ids}, "spaces": {}, "links": []}


def test_a_start_without_the_switch_is_said_when_it_matters(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review H2: a start without the switch wrote "off" over an armed record,
    with no alert and no open problem, while people were in Spaces. Now: said
    when the start before was armed, or Spaces is on with accounts besides
    the owner's -- the switch read from the settings store itself, never
    from this process, which has not read it yet at that moment (the second
    review: ``scope._enforced`` is False until it is primed). Controls: off
    before and Spaces off, or the owner alone, stays quiet."""
    from kazma_core.db import second_lock
    from kazma_core.spaces import identity, scope

    alerts: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, *_a, **_k: alerts.append(key) or True)
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    monkeypatch.setattr(scope, "_enforced", False)  # this process has not read the switch: the store says it
    switch = [False]
    monkeypatch.setattr(identity, "enforcement_enabled", lambda: switch[0])
    monkeypatch.setattr(identity, "read_registry", lambda: _registry())
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)  # the start before
    _another_process(monkeypatch)  # this start: nothing in memory yet
    state = second_lock.arm_at_start(_PG)
    assert alerts == [second_lock.NOT_ARMED_ALERT] and not state.armed
    assert "armed at the start before" in state.why
    found = second_lock.open_problem()
    assert found[0] == second_lock.NOT_ARMED_ALERT and second_lock.SWITCH in found[3]
    assert found.reason == "switch_gone", "the open problem gives its reason as a code"
    holds, _detail, _fix, _, why = second_lock.precondition(_PG)
    assert not holds and why == "switch_gone"
    # The start after that: the record says off and Spaces is off -- quiet.
    alerts.clear()
    _another_process(monkeypatch)
    second_lock.arm_at_start(_PG)
    assert alerts == [] and second_lock.open_problem() is None
    # Spaces on (in the store) with a second account: said at every start.
    switch[0] = True
    monkeypatch.setattr(identity, "read_registry", lambda: _registry("acct-layla"))
    _another_process(monkeypatch)
    state = second_lock.arm_at_start(_PG)
    assert alerts == [second_lock.NOT_ARMED_ALERT] and "1 account(s) besides the owner's" in state.why
    # The owner alone: quiet.
    alerts.clear()
    monkeypatch.setattr(identity, "read_registry", lambda: _registry())
    _another_process(monkeypatch)
    second_lock.arm_at_start(_PG)
    assert alerts == [] and second_lock.open_problem() is None


def test_a_start_that_cannot_read_the_switch_is_said_never_off(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second review of H2: an armed start, then a start without the
    switch (said), then a start whose settings store does not answer
    (Postgres up after Kazma) wrote "off", and no open problem showed for
    that whole process while people were in Spaces. Now unknown is said
    (``switch_unread``): the alert, the open problem, a second person
    waiting. The 15-minute look reads it again once the store answers:
    people in Spaces make it ``switch_gone``; the owner alone settles it as
    off and the problem leaves."""
    from kazma_core.db import second_lock
    from kazma_core.spaces import identity, scope

    alerts: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, *_a, **_k: alerts.append(key) or True)
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    monkeypatch.setattr(scope, "_enforced", False)
    answers: list[object] = [True]

    def _switch() -> bool:
        if isinstance(answers[0], Exception):
            raise answers[0]
        return bool(answers[0])

    monkeypatch.setattr(identity, "enforcement_enabled", _switch)
    monkeypatch.setattr(identity, "read_registry", lambda: _registry("acct-layla"))
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)  # armed
    _another_process(monkeypatch)
    assert second_lock.arm_at_start(_PG).reason == "switch_gone"  # the switch taken away: said
    answers[0] = identity.IdentityUnavailable("the settings store is not answering")
    alerts.clear()
    _another_process(monkeypatch)
    state = second_lock.arm_at_start(_PG)
    assert alerts == [second_lock.NOT_ARMED_ALERT], "unknown is said, never a silent off"
    assert state.reason == "switch_unread" and "could not be read" in state.why
    found = second_lock.open_problem()
    assert found.key == second_lock.NOT_ARMED_ALERT and found.reason == "switch_unread"
    assert not second_lock.precondition(_PG)[0]
    # Still unreadable at the look: still said.
    assert second_lock.check_rules() is None
    assert second_lock.open_problem().reason == "switch_unread"
    # The store answers, with people in Spaces: it is the switch gone.
    answers[0] = True
    second_lock.check_rules()
    assert second_lock.open_problem().reason == "switch_gone"
    assert second_lock.read_record(record).reason == "switch_gone"
    # Read again as unread, then answered with the owner alone: settled, the problem leaves.
    second_lock._changed(reason="switch_unread")
    monkeypatch.setattr(identity, "read_registry", lambda: _registry())
    second_lock.check_rules()
    assert second_lock.open_problem() is None and second_lock._last_arming().reason == "off"


def test_an_unreadable_record_is_said_never_off(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second review of H2: a record that could not be read fell through
    as "none", and a start without the switch said nothing. Now whether the
    lock was armed before is unknown, and said. Control: no record at all
    (a new install), Spaces off: quiet."""
    from kazma_core.db import second_lock
    from kazma_core.spaces import identity

    alerts: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, *_a, **_k: alerts.append(key) or True)
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    monkeypatch.setattr(identity, "enforcement_enabled", lambda: False)
    second_lock.arm_at_start(_PG)
    assert alerts == [], "the control: nothing kept, Spaces off"
    record.write_text("{not a record", encoding="utf-8")
    _another_process(monkeypatch)
    state = second_lock.arm_at_start(_PG)
    assert alerts == [second_lock.NOT_ARMED_ALERT] and state.reason == "switch_gone"
    assert "could not be read" in state.why and second_lock.open_problem() is not None


def test_an_outage_is_said_as_the_outage_never_as_lost_rights(record: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    """Review M1: the look caught a driver's outage itself, so every pass
    sent "lost its rights" at ERROR with a misleading open problem, and the
    sweeps' runner never recorded the sweep as waiting for the database.
    Now: away, no look; an outage met while reading is raised for the runner.
    Control: an error that is not an outage is still the alert."""
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.db import availability, row_security, second_lock

    alerts: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, *_a, **_k: alerts.append(key) or True)
    _armed_by_start(monkeypatch)
    reads = _readings(monkeypatch, [])
    monkeypatch.setattr(availability, "is_away", lambda: True)
    assert second_lock.check_rules() is None and reads[0] == 0 and alerts == []
    assert second_lock.look_after_restore("a refused right") is False

    def down(_url: str, **_kw: object) -> list:
        raise psycopg.OperationalError("connection to server failed: Connection refused")

    monkeypatch.setattr(availability, "is_away", lambda: False)
    monkeypatch.setattr(row_security, "check", down)
    with pytest.raises(psycopg.OperationalError):
        second_lock.check_rules()
    assert alerts == [] and second_lock.open_problem() is None

    def odd(_url: str, **_kw: object) -> list:
        raise ValueError("a catalog row of a shape it did not expect")

    monkeypatch.setattr(row_security, "check", odd)
    second_lock.check_rules()
    assert alerts == [second_lock.NOT_IN_PLACE_ALERT], "the control: not an outage, said"


def test_the_record_is_written_under_the_states_lock(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review L1: the state was copied under the lock and written outside
    it, so a look racing a switch-off could leave the older, armed state on
    disk. Every write is made holding the lock."""
    from kazma_core.db import second_lock

    held: list[bool] = []
    real = second_lock._keep
    monkeypatch.setattr(second_lock, "_keep", lambda state: held.append(second_lock._last_lock.locked()) or real(state))
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)
    second_lock._changed(rules_missing="a look: x")
    second_lock._changed(armed=False, disarmed="Spaces was switched off")
    assert held == [True, True, True]
    assert second_lock.read_record(record).disarmed == "Spaces was switched off"


def test_a_record_kept_by_a_kazma_that_is_gone_is_stale(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Review L2: a write that failed, or a start still arming, left the
    previous start's record, and --check said "holds" while the server
    refused. The record names the process that kept it; another process
    reads it only while that one runs. Control: kept by a running Kazma
    (here, this process), it holds."""
    import json

    from kazma_core.db import second_lock

    _catalog(monkeypatch)
    lock_armed(monkeypatch, True)
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)
    _another_process(monkeypatch)
    assert second_lock.precondition(_PG)[0], "the control: kept by a running Kazma"
    kept = json.loads(record.read_text(encoding="utf-8"))
    kept["started"], kept["stamp"] = 1.0, "linux:not-this-boot:1"  # this pid, another start: a reused pid
    record.write_text(json.dumps(kept), encoding="utf-8")
    found = second_lock.precondition(_PG)
    assert not found[0], "kept by a process that is gone: never read as holding"
    assert found[4] == "stale" and "no longer running" in found[1] and "reload" in found[2]


def test_not_armed_at_the_start_is_an_open_problem(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from kazma_core.db import second_lock
    from kazma_core.spaces import scope

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    second_lock.arm_at_start(_PG)
    assert second_lock.open_problem() is None, "not asked for: nothing open"
    monkeypatch.setenv(second_lock.SWITCH, "1")
    monkeypatch.setattr(scope, "_enforced", False)
    second_lock.arm_at_start(_PG)
    key, what, _since, fix = second_lock.open_problem()[:4]
    assert key == second_lock.NOT_ARMED_ALERT and "Spaces is not enforced" in what and "--switch-on" in fix
    _another_process(monkeypatch)
    assert second_lock.open_problem() is None, "a command never ran a start: it has none"


def test_the_dashboard_lists_it_in_both_languages(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The open problems list carries the second lock (an install's own
    problem). Control: the bell alone never showed it -- an error ops alert
    goes to the chats, not the bell."""
    from kazma_core.db import second_lock
    from kazma_core.observability import open_problems as op
    from kazma_core.observability.alert_catalog import entry_for
    from kazma_core.spaces import scope

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    monkeypatch.setenv(second_lock.SWITCH, "1")
    monkeypatch.setattr(scope, "_enforced", False)
    second_lock.arm_at_start(_PG)
    assert op._alerts("en") == [] or all("second lock" not in p.title for p in op._alerts("en"))
    entry = entry_for(second_lock.NOT_ARMED_ALERT)
    (en,) = op._second_lock("en")
    (ar,) = op._second_lock("ar")
    assert (en.title, ar.title) == (entry.title, entry.title_ar) and en.id == ar.id
    assert en.source == "alert" and en.severity == "critical" and "--switch-on" in en.fix
    assert op._second_lock in op._SOURCES and op._second_lock in op._INSTALL_SOURCES
    second_lock._reset_for_tests()
    assert op._second_lock("en") == [], "a start that arms (or none) leaves it"


def test_the_dashboard_says_why_in_the_pages_language(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second review: under an Arabic title the open problem said why
    and what closes it in the server's English. The page's route words it
    from its reason code, in the page's language; the log and the digest
    keep the English. Read through ``/api/problems``, as the page reads it."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.db import second_lock
    from kazma_core.observability import open_problems as op
    from kazma_core.spaces import identity
    from kazma_ui import i18n
    from kazma_ui.problems_api import create_problems_router

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    monkeypatch.setattr(identity, "enforcement_enabled", lambda: False)
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)  # the start before
    _another_process(monkeypatch)
    assert second_lock.arm_at_start(_PG).reason == "switch_gone"
    monkeypatch.setattr(op, "_SOURCES", (op._second_lock,))
    app = FastAPI()
    app.include_router(create_problems_router())
    client = TestClient(app)
    for lang in ("en", "ar"):
        monkeypatch.setattr(i18n, "current_language", lambda lang=lang: lang)
        (problem,) = client.get("/api/problems").json()["problems"]
        assert problem["detail"] == i18n.t("settings.people_pre_why.switch_gone", lang), problem
        assert problem["fix"] == "", "the sentence says what closes it"
    assert "KAZMA_PG_ROW_SECURITY" in op._second_lock("ar")[0].detail, "the source keeps the log's English"


# ── the merge review's Lows (2026-12-04) ─────────────────────────────────


def _reference_not_made(code: str) -> object:
    """The finding ``row_security`` gives when Kazma's own schema cannot be
    made beside the real one, with its code."""
    from kazma_core.db import row_security

    return row_security.Finding(row_security.REFERENCE_SUBJECT, "Kazma's own schema cannot be made beside this "
                                "database to compare its tables with", "the fix", reason=code)


def _problems_said(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict]:
    """The second lock's open problem as ``/api/problems`` gives it, in each
    language."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_core.observability import open_problems as op
    from kazma_ui import i18n
    from kazma_ui.problems_api import create_problems_router

    monkeypatch.setattr(op, "_SOURCES", (op._second_lock,))
    app = FastAPI()
    app.include_router(create_problems_router())
    client = TestClient(app)
    said: dict[str, dict] = {}
    for lang in ("en", "ar"):
        monkeypatch.setattr(i18n, "current_language", lambda lang=lang: lang)
        (said[lang],) = client.get("/api/problems").json()["problems"]
    return said


def test_a_reference_not_made_at_the_start_is_said_as_its_cause(record: Path, monkeypatch: pytest.MonkeyPatch,
                                                                caplog: pytest.LogCaptureFixture) -> None:
    """The merge review's Low: a login without CREATEDB made the arming
    proof fail, and the People page and the Dashboard said only "its proof
    did not hold"; the cause was English, and only in
    ``scripts/row_security.py``. Now the arming's reason is the reference's
    own code, kept in the record, read by a command beside the server, and
    worded from the catalog in English and Arabic. A start drops what a
    crash left first (the Low "a scratch database for a day"), and a
    failure to drop never stops it. Control: a proof that fails on a row
    is still "proof"."""
    from kazma_core.db import reference_schema, row_security, second_lock
    from kazma_ui import i18n

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    done: list[str] = []
    monkeypatch.setattr(reference_schema, "drop_leftovers", lambda url: done.append("leftovers") or [])
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: done.append("apply") or row_security.Applied())
    monkeypatch.setattr(second_lock, "_known_spaces", lambda: {"default"})
    proofs = {"proof": row_security.Proof(findings=[_reference_not_made("reference_no_createdb")])}
    monkeypatch.setattr(row_security, "prove", lambda url, known, **_kw: proofs["proof"])
    state = second_lock._arm_now(_PG)
    assert not state.armed and state.reason == "reference_no_createdb", state
    assert done == ["leftovers", "apply"], "a crash's leftover is dropped at the start, before anything else"
    problem = second_lock.open_problem()
    assert problem.reason == "reference_no_createdb" and "kazma setup postgres" in problem.closes, problem
    said = _problems_said(monkeypatch)
    for lang in ("en", "ar"):
        assert said[lang]["detail"] == i18n.t("settings.people_pre_why.reference_no_createdb", lang), said
        assert "CREATEDB" in said[lang]["detail"]
    assert said["en"]["detail"] != i18n.t("settings.people_pre_why.proof", "en")
    _another_process(monkeypatch)
    holds, detail, fix, _, why = second_lock.precondition(_PG)
    assert not holds and why == "reference_no_createdb" and "CREATEDB" in fix, (detail, fix, why)
    # The control: the proof fails on a row; and dropping the leftovers fails.
    second_lock._reset_for_tests()

    def unreachable(url: str) -> list[str]:
        raise OSError("the server went away")

    monkeypatch.setattr(reference_schema, "drop_leftovers", unreachable)
    proofs["proof"] = row_security.Proof(strays=[row_security.StrayRows("kazma_episodes", "telegram:42", 1, "x")])
    caplog.set_level(logging.WARNING, logger="kazma_core.db.second_lock")
    state = second_lock._arm_now(_PG)
    assert state.reason == "proof" and done[-1] == "apply", "a leftover that cannot be dropped never stops a start"
    assert "leftover scratch databases could not be dropped" in caplog.text


def test_a_reference_not_made_at_a_look_is_said_as_its_cause(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Armed, a look whose reference cannot be made (pgvector's table made
    after the start, and the server has no vector template) kept "rules
    missing" and the page said only that. Now the cause is kept beside it
    (``Arming.cause``) and the Dashboard and the precondition say it; a
    clean look takes it away; the armed precondition's own reading says it
    too. Controls: a rule missing otherwise stays "rules_missing", and one
    that differs now "differ_now"."""
    from kazma_core.db import row_security, second_lock
    from kazma_ui import i18n

    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    _armed_by_start(monkeypatch)
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied())
    _removes(monkeypatch)
    monkeypatch.setattr(row_security, "check", lambda _url, **_kw: [_reference_not_made("reference_no_template")])
    second_lock.check_rules()
    problem = second_lock.open_problem()
    assert problem.key == second_lock.NOT_IN_PLACE_ALERT and problem.reason == "reference_no_template", problem
    assert "kazma_vector_template.sql" in problem.closes
    assert second_lock.read_record(record).cause == "reference_no_template"
    said = _problems_said(monkeypatch)
    assert said["ar"]["detail"] == i18n.t("settings.people_pre_why.reference_no_template", "ar"), said
    holds, _detail, _fix, _, why = second_lock.precondition(_PG)
    assert not holds and why == "reference_no_template"
    # A clean look takes the cause away with the problem.
    monkeypatch.setattr(row_security, "check", lambda _url, **_kw: [])
    assert second_lock.check_rules() == []
    assert second_lock.open_problem() is None and second_lock.read_record(record).cause == ""
    # The armed precondition's own reading.
    monkeypatch.setattr(row_security, "check", lambda _url, **_kw: [_reference_not_made("reference_template")])
    holds, _detail, fix, _, why = second_lock.precondition(_PG)
    assert not holds and why == "reference_template" and "DROP DATABASE kazma_vector_template" in fix
    # The controls.
    _catalog(monkeypatch, "kazma_episodes: row security is off")
    assert second_lock.precondition(_PG)[4] == "differ_now"
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied(refused="no right"))
    second_lock.check_rules()
    assert second_lock.open_problem().reason == "rules_missing"


def test_doctor_says_whether_the_running_kazma_armed_it(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Decision 6, left open at the merge: ``kazma doctor`` showed the switch,
    the role and the rules, and whether the running Kazma armed the lock was
    its log's line. Now one line says it, in English and Arabic (the
    catalog's words), from the record the server keeps -- the file and
    nothing else, never the database. Controls: nothing kept, a record kept
    by a Kazma that is gone, and one that is not a record are never said as
    armed."""
    import json
    from datetime import UTC, datetime

    from kazma_cli import doctor
    from kazma_core.db import row_security, second_lock
    from kazma_ui.i18n import t

    def no_database(*_a, **_k):
        raise AssertionError("doctor's running line read the database")

    monkeypatch.setattr(row_security, "_owner_connect", no_database)
    monkeypatch.setattr(row_security, "check", no_database)
    monkeypatch.setattr(second_lock, "_role_words", no_database)
    monkeypatch.delenv(second_lock.SWITCH, raising=False)

    def said(key: str, **fill: str) -> tuple[str, str]:
        return t(key, "en", **fill), t(key, "ar", **fill)

    status, line = doctor._second_lock_running(_PG)
    assert status == doctor.INFO and all(s in line for s in said("settings.second_lock_now.unknown")), line
    assert all(s in line for s in said("settings.people_pre_why.nothing_kept")), line
    second_lock._record(second_lock.Arming(armed=True, wanted=True), keep=True)
    _another_process(monkeypatch)
    status, line = doctor._second_lock_running(_PG)
    when = f"{datetime.fromtimestamp(second_lock.read_record(record).at, UTC):%Y-%m-%d %H:%M} UTC"
    assert status == doctor.OK and all(s in line for s in said("settings.second_lock_now.armed", when=when)), line
    second_lock._record(second_lock.Arming(armed=True, wanted=True, rules_missing="a look: x", cause=""), keep=True)
    _another_process(monkeypatch)
    status, line = doctor._second_lock_running(_PG)
    assert status == doctor.WARN and all(s in line for s in said("settings.people_pre_why.rules_missing")), line
    assert t("settings.second_lock_now.armed_missing", "en", when=when) in line
    second_lock._record(second_lock.Arming(armed=False, wanted=True, why="Spaces is not enforced",
                                           reason="spaces_off"), keep=True)
    _another_process(monkeypatch)
    status, line = doctor._second_lock_running(_PG)
    assert status == doctor.WARN and all(s in line for s in said("settings.second_lock_now.not_armed")), line
    assert all(s in line for s in said("settings.people_pre_why.spaces_off")), line
    second_lock._record(second_lock.Arming(why="KAZMA_PG_ROW_SECURITY is not set", reason="off"), keep=True)
    _another_process(monkeypatch)
    assert doctor._second_lock_running(_PG)[0] == doctor.INFO, "not asked for, not armed: shown only"
    monkeypatch.setenv(second_lock.SWITCH, "1")
    assert doctor._second_lock_running(_PG)[0] == doctor.WARN, "asked for since its start: it arms at a reload"
    # The controls: kept by a Kazma that is gone, and not a record.
    kept = json.loads(record.read_text(encoding="utf-8"))
    kept.update(armed=True, started=1.0, stamp="linux:not-this-boot:1")
    record.write_text(json.dumps(kept), encoding="utf-8")
    status, line = doctor._second_lock_running(_PG)
    assert status == doctor.WARN and all(s in line for s in said("settings.second_lock_now.unknown")), line
    assert all(s in line for s in said("settings.people_pre_why.stale")), line
    record.write_text("[]", encoding="utf-8")
    status, line = doctor._second_lock_running(_PG)
    assert status == doctor.WARN and all(s in line for s in said("settings.second_lock_now.unreadable")), line


#: A sentence of the second lock's that says Kazma (or its check) puts
#: something back: read later, it must say what stays.
_PUTS_BACK = re.compile(r"\b(?:Kazma|[Ii]ts check|look)\b[^.;]*\bputs?\b[^.;]*\bback\b")


def _promises_too_much(texts: dict[str, str]) -> list[str]:
    """The names of *texts* that say Kazma puts its rules back without
    saying what stays until fixed by hand, or say it does so by itself."""
    return sorted(name for name, text in texts.items()
                  if "by itself" in text or (_PUTS_BACK.search(text) and "by hand" not in text))


def test_what_closes_a_rule_not_in_place_stays_true_when_read_later() -> None:
    """The merge review's Low: "Kazma puts it back by itself at its next
    look" closed a problem the look had already failed to mend, and the
    page's "puts them back at its next check" read as all of it. The look
    puts back only Kazma's own pieces and takes away what opens rows: every
    sentence of the second lock that says Kazma puts something back says
    what stays until fixed by hand, in English, and its Arabic says it too.
    Control: the two old sentences are found."""
    from kazma_core.db import second_lock
    from kazma_ui.i18n.catalog.settings import TRANSLATIONS

    texts = {f"_CLOSES[{k}]": v for k, v in second_lock._CLOSES.items()}
    # getattr with a default: on the code before (no _DIFFER_CLOSES) the
    # gate fails on what the sentences say.
    texts.update({name: getattr(second_lock, name, "") for name in ("_MISSING_CLOSES", "_DIFFER_CLOSES",
                                                                    "_DISARMED_CLOSES", "ARM_STEPS")})
    worded = {k: v for k, v in TRANSLATIONS.items() if k.startswith("settings.people_pre_why.")}
    texts.update({k: v["en"] for k, v in worded.items()})
    assert _promises_too_much(texts) == []
    unpaired = [k for k, v in worded.items() if ("by hand" in v["en"]) != ("يدويًا" in v["ar"])]
    assert unpaired == [], "the Arabic says what stays as the English does"
    old = {"_MISSING_CLOSES": "python scripts/row_security.py check lists what is missing; Kazma puts it back by "
                              "itself at its next look (every 15 minutes) when it can, else apply as the owner.",
           "differ_now": "It is armed, but its rules in the database differ now. Kazma puts them back at its next "
                         "check (every 15 minutes); python scripts/row_security.py check lists them.",
           "switch_gone": "Put KAZMA_PG_ROW_SECURITY=1 back in the install's .env, then reload Kazma."}
    assert _promises_too_much(old) == ["_MISSING_CLOSES", "differ_now"]


# ── gates ────────────────────────────────────────────────────────────────


def _disarms(source: str) -> list[str]:
    """Functions of *source* that call ``disarm()``."""
    return sorted(name for name, node in _functions(source)
                  if any(_name(c.func) == "disarm" for c in _calls(node)))


def test_only_spaces_switched_off_disarms() -> None:
    """A problem the armed lock finds while running never disarms it: what
    its rules no longer allow is refused, the safe side. Only Spaces switched
    off disarms (the install's door, as before Spaces)."""
    found = {rel: _disarms(source) for rel, source in _product().items()
             if rel != "kazma-core/kazma_core/db/row_security.py"}
    assert {rel: names for rel, names in found.items() if names} == {
        "kazma-core/kazma_core/db/second_lock.py": ["spaces_switched_off"]}


def test_the_disarm_gate_finds_a_planted_disarm() -> None:
    planted = "def _put_back(reason, url):\n    row_security.disarm()\n"
    assert _disarms(planted) == ["_put_back"]


def _reasons_given(source: str) -> set[str]:
    """The reason codes ``_not_armed`` is given in *source*: a name, or each
    name of ``X or NAME`` (``row_security.reference_reason(...) or PROOF``,
    the reference's codes held apart)."""
    given: set[str] = set()
    for call in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)):
        if _name(call.func) != "_not_armed" or not call.args:
            continue
        first = call.args[0]
        given |= {part.id for part in (first.values if isinstance(first, ast.BoolOp) else [first])
                  if isinstance(part, ast.Name)}
    return given


def test_every_reason_not_to_arm_says_what_closes_it() -> None:
    from kazma_core.db import row_security, second_lock

    source = (ROOT / "kazma-core/kazma_core/db/second_lock.py").read_text(encoding="utf-8")
    given = _reasons_given(source)
    assert len(given) >= 9 and "PROOF" in given, given
    closes = {getattr(second_lock, name) for name in given} | set(row_security.REFERENCE_REASONS)
    assert closes <= set(second_lock._CLOSES), f"a reason with no way to close it: {closes - set(second_lock._CLOSES)}"
    assert set(second_lock._REFERENCE_CLOSES) == set(row_security.REFERENCE_REASONS)


def test_the_reason_gate_finds_a_planted_reason() -> None:
    assert _reasons_given("_not_armed(NEW_REASON, 'why')\n") == {"NEW_REASON"}
    assert _reasons_given("_not_armed(rs.reference_reason(p) or OTHER, 'why')\n") == {"OTHER"}


def test_every_alert_the_lock_names_is_in_the_catalog() -> None:
    from kazma_core.db import second_lock
    from kazma_core.observability.alert_catalog import entry_for

    names = [n for n in dir(second_lock) if n.endswith("_ALERT")]
    assert len(names) == 4, names
    assert all(entry_for(getattr(second_lock, n)) is not None for n in names)
    assert entry_for("spaces.second_lock_planted") is None, "the control: an unknown key is found"


# ── armed at a real start: create_app() runs on uvicorn's loop (2026-12-05) ──
#
# serve.py starts the server through uvicorn's app factory: uvicorn's
# ``Server._serve`` (async) calls ``config.load()``, which calls
# ``create_app()`` on the event loop's own thread while that loop runs. The
# arming ran there inline, and its proof's reference made LangGraph's
# checkpoint tables with ``asyncio.Runner`` -- "Cannot run the event loop
# while another loop is running": on the live install (5 Dec 2026) the proof
# said ``reference_failed`` (internal_error) and the lock never armed. The
# command line's ``prove`` runs with no loop, and every test built the app
# with none, so nothing caught it.

_SCRATCH = "postgresql://kazma@127.0.0.1:1/kazma_reference_1765000000_0123456789ab"


class _OwnersCatalog:
    """The owner's connection to a database, as the reference reads it: a
    cursor whose every read the test's ``_shape`` stand-in answers."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self, *args, **kwargs):
        return self


def _reference_on_stand_ins(monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    """The second lock's reference with Postgres stood in for, below the
    makers: a scratch database that is an address, the shared tables' and
    the memory mirror's makers recorded, LangGraph's checkpointer opened and
    closed by async stand-ins that note the loop and thread they ran on,
    ``apply`` whole, every table's shape the same. ``_make_checkpoints`` and
    ``make`` are the real ones."""
    import contextlib
    import threading

    from kazma_core import checkpoints_pg
    from kazma_core.db import reference_schema, row_security

    seen: dict[str, list] = {"made": [], "loops": [], "threads": []}

    @contextlib.contextmanager
    def scratch(url: str, **_kw):
        seen["made"].append("scratch database")
        yield _SCRATCH

    async def open_saver(dsn: str, **_kw):
        import asyncio

        seen["loops"].append(asyncio.get_running_loop())
        seen["threads"].append(threading.current_thread().name)
        seen["made"].append("checkpoints")
        return object()

    async def close_saver(saver) -> bool:
        return True

    monkeypatch.setattr(reference_schema, "scratch_database", scratch)
    monkeypatch.setattr(reference_schema, "_make_shared", lambda dsn: seen["made"].append("shared tables"))
    monkeypatch.setattr(reference_schema, "_make_mirror", lambda dsn: seen["made"].append("memory mirror"))
    monkeypatch.setattr(checkpoints_pg, "open_postgres_checkpointer", open_saver)
    monkeypatch.setattr(checkpoints_pg, "close_postgres_checkpointer", close_saver)
    monkeypatch.setattr(row_security, "apply", lambda url, **_kw: row_security.Applied())
    monkeypatch.setattr(row_security, "_owner_connect", lambda url, **_kw: _OwnersCatalog())
    monkeypatch.setattr(row_security, "_shape", lambda cur, table: {"table": table})
    monkeypatch.setattr(row_security, "_references", {})
    return seen


def _on_a_running_loop(call):
    """*call*() on a thread whose event loop runs, as uvicorn's factory
    calls ``create_app()``: inside a coroutine, on a selector loop (the
    loop serve.py gives uvicorn on Windows)."""
    import asyncio

    async def factory():
        return call(), asyncio.get_running_loop()

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        return runner.run(factory())


def test_the_reference_is_made_from_the_servers_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    """Called on a thread whose loop runs, the reference's makers run --
    LangGraph's checkpoint tables on a loop of their own, never the
    server's -- and the reference is compared, not "could not be made". On
    fa88f9afd: one finding, ``reference_failed`` with internal_error and
    "Cannot run the event loop while another loop is running", as on the
    live install. Control: with no loop running, the same call makes it on
    this thread."""
    import threading

    from kazma_core.db import row_security

    seen = _reference_on_stand_ins(monkeypatch)
    rules = row_security.rules("")
    found, server_loop = _on_a_running_loop(
        lambda: row_security._reference_findings(_OwnersCatalog(), _PG, rules, [], None))
    assert found == [], [(f.reason, f.problem) for f in found]
    assert seen["made"] == ["scratch database", "shared tables", "memory mirror", "checkpoints"], seen["made"]
    assert seen["loops"][0] is not server_loop, "LangGraph's tables were made on a loop of their own"
    assert seen["threads"][0] != threading.current_thread().name, "on a thread where no loop runs"
    # The control: no loop runs here, so the maker runs on this thread.
    monkeypatch.setattr(row_security, "_references", {})
    assert row_security._reference_findings(_OwnersCatalog(), _PG, rules, [], None) == []
    assert seen["threads"][1] == threading.current_thread().name


def test_a_start_on_the_servers_loop_arms_the_lock(record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``arm_at_start`` called on a thread whose loop runs, the proof
    making its reference for real (Postgres stood in for below the makers):
    the lock arms. On fa88f9afd it was not armed, ``reference_failed``.
    Control: the same arming with no loop running."""
    from kazma_core.db import reference_schema, row_security, second_lock
    from kazma_core.spaces import scope

    not_armed(monkeypatch)
    _reference_on_stand_ins(monkeypatch)
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert", lambda *_a, **_k: True)
    monkeypatch.setenv(second_lock.SWITCH, "1")
    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(reference_schema, "drop_leftovers", lambda url: [])
    monkeypatch.setattr(second_lock, "_known_spaces", lambda: {"default"})
    monkeypatch.setattr(second_lock, "_connection_budget",
                        lambda url: second_lock.Budget(pools=[("agent", 4)], headroom=10, max_connections=100,
                                                       reserved=3, others=0))
    rules = row_security.rules("")

    def prove(url: str, known, **_kw) -> object:
        """The proof's reference, made as ``check(reference=True)`` makes it;
        the rest of the catalog's reading is the other tests' (it holds)."""
        return row_security.Proof(findings=row_security._reference_findings(_OwnersCatalog(), url, rules, [], None))

    monkeypatch.setattr(row_security, "prove", prove)
    pytest.importorskip("psycopg")  # arm_at_start asks for the driver first
    state, _loop = _on_a_running_loop(lambda: second_lock.arm_at_start(_PG))
    assert state.armed and state.reason == "", (state.reason, state.why, state.detail)
    assert row_security.armed()
    # The control: a start with no loop running arms the same way.
    second_lock._reset_for_tests()
    not_armed(monkeypatch)
    monkeypatch.setattr(row_security, "_references", {})
    assert second_lock.arm_at_start(_PG).armed and row_security.armed()


def test_create_app_on_a_running_loop_arms_where_no_loop_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real ``create_app()`` built the way uvicorn's factory builds it,
    on a thread whose loop runs: the arming runs where no loop runs, and the
    start waits for its verdict before it goes on. On fa88f9afd it ran on
    the server's loop. Control: built with no loop running, the arming runs
    on this thread, as before."""
    import asyncio
    import threading

    from kazma_core.db import second_lock
    from tests._secured_app import secured_app

    calls: list[tuple[bool, str]] = []

    def arm(url: str | None = None) -> object:
        try:
            asyncio.get_running_loop()
            loop_here = True
        except RuntimeError:
            loop_here = False
        calls.append((loop_here, threading.current_thread().name))
        return second_lock.Arming()

    monkeypatch.setattr(second_lock, "arm_at_start", arm)
    _on_a_running_loop(lambda: secured_app(monkeypatch))
    assert len(calls) == 1, calls
    assert calls[0][0] is False, "the arming ran on the server's loop"
    assert calls[0][1] != threading.current_thread().name
    secured_app(monkeypatch)  # the control: no loop runs here
    assert calls[1] == (False, threading.current_thread().name), calls


def test_a_start_on_the_servers_loop_says_not_armed_from_that_loop(record: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    """The review of 1146b4148 (Medium): inline on the server's loop, the
    arming's alert became a delivery task on that loop, run once
    ``create_app()`` returned, with the chat apps connected. On a thread of
    its own it went to a delivery thread on a loop of its own at once,
    before the bus was connected: alerts sent only to Slack or Discord lost
    "the second lock is not armed", and a bus client made there would break
    the server's later sends. Now the task is handed to the server's loop
    (``eventloop.calling_loop``). The real ``create_app()``, the arming
    failing for real (the switch set, Kazma's database not Postgres).
    Control: built with no loop running, the delivery thread, as before."""
    import asyncio
    import threading
    from collections import OrderedDict

    from kazma_core.db import second_lock
    from kazma_core.observability import ops_alerts
    from tests._secured_app import secured_app

    delivered: list[tuple[str, object, str]] = []

    def said(how: str, text: str) -> None:
        if "second lock is not armed" in text:
            delivered.append((how, asyncio.get_running_loop(), threading.current_thread().name))

    async def from_the_loop(text: str, notice: object = None) -> bool:
        said("task", text)
        return True

    async def by_thread(text: str, outcome: object = None) -> bool:
        said("thread", text)
        return True

    monkeypatch.setenv("KAZMA_OPS_ALERTS", "1")
    monkeypatch.setattr(ops_alerts, "_state", OrderedDict())  # no cooldown carried in
    monkeypatch.setattr(ops_alerts, "_held_by", lambda key: "")
    monkeypatch.setattr(ops_alerts, "_record_page", lambda key: None)
    monkeypatch.setattr(ops_alerts, "_has_any_sink", lambda: True)
    monkeypatch.setattr(ops_alerts, "_server_loop", None)  # bound later, at the lifespan's start
    monkeypatch.setattr(ops_alerts, "_deliver_from_the_loop", from_the_loop)
    monkeypatch.setattr(ops_alerts, "_deliver", by_thread)
    monkeypatch.setenv(second_lock.SWITCH, "1")
    monkeypatch.setattr(second_lock, "_database_url", lambda: "sqlite:///kazma.db")

    async def factory() -> asyncio.AbstractEventLoop:
        secured_app(monkeypatch)
        assert delivered == [], "nothing delivered while create_app() runs: the loop is busy building it"
        for _ in range(50):  # the handed task runs once the loop has control
            await asyncio.sleep(0)
            if delivered:
                break
        return asyncio.get_running_loop()

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        server = runner.run(factory())
    ops_alerts.drain_alerts(10)
    assert [how for how, _loop, _thread in delivered] == ["task"], delivered
    assert delivered[0][1] is server and delivered[0][2] == threading.current_thread().name
    assert second_lock._last_arming().reason == second_lock.NOT_POSTGRES
    # The control: no loop runs here, so the delivery thread, as before.
    delivered.clear()
    monkeypatch.setattr(ops_alerts, "_state", OrderedDict())
    second_lock._reset_for_tests()
    secured_app(monkeypatch)
    assert ops_alerts.drain_alerts(10) == 0
    assert [how for how, _loop, _thread in delivered] == ["thread"], delivered
    assert delivered[0][2] != threading.current_thread().name
