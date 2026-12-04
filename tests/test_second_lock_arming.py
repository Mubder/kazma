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
    """The reason codes ``_not_armed`` is given in *source*."""
    return {c.args[0].id for c in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call))
            if _name(c.func) == "_not_armed" and c.args and isinstance(c.args[0], ast.Name)}


def test_every_reason_not_to_arm_says_what_closes_it() -> None:
    from kazma_core.db import second_lock

    source = (ROOT / "kazma-core/kazma_core/db/second_lock.py").read_text(encoding="utf-8")
    given = _reasons_given(source)
    assert len(given) >= 9, given
    closes = {getattr(second_lock, name) for name in given}
    assert closes <= set(second_lock._CLOSES), f"a reason with no way to close it: {closes - set(second_lock._CLOSES)}"


def test_the_reason_gate_finds_a_planted_reason() -> None:
    assert _reasons_given("_not_armed(NEW_REASON, 'why')\n") == {"NEW_REASON"}


def test_every_alert_the_lock_names_is_in_the_catalog() -> None:
    from kazma_core.db import second_lock
    from kazma_core.observability.alert_catalog import entry_for

    names = [n for n in dir(second_lock) if n.endswith("_ALERT")]
    assert len(names) == 4, names
    assert all(entry_for(getattr(second_lock, n)) is not None for n in names)
    assert entry_for("spaces.second_lock_planted") is None, "the control: an unknown key is found"
