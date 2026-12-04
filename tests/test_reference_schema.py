"""The second lock's reference schema is made by every maker of Kazma's Postgres schema (Spaces S4-01 step 6).

The look compares each rule's table with Kazma's own schema, made in a
scratch database by the same code the stores run
(``db.reference_schema.MAKERS``). A maker it does not run would make every
install's table differ from the reference, or hide what the store adds. So
every call site of ``pg_schema.ensure_schema`` in the product is a maker or
declared as making no rule's table (``OUTSIDE_THE_RULES``), read from the
source, with a planted control.
"""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _module_of(rel: str) -> str:
    parts = rel.removesuffix(".py").split("/")
    return ".".join(parts[1:])  # kazma-core/kazma_core/x/y.py -> kazma_core.x.y


def _schema_makers(sources: dict[str, str]) -> set[str]:
    """The product modules that call ``ensure_schema``."""
    found: set[str] = set()
    for rel, source in sources.items():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name == "ensure_schema":
                    found.add(_module_of(rel))
    return found


def _product() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--",
                             "kazma-*/kazma_*/*.py"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed
            if "/tests/" not in rel and (ROOT / rel).exists() and not rel.endswith(_NOT_A_STORE)}


#: ``ensure_schema`` itself, and the reference, which runs the makers.
_NOT_A_STORE = ("db/pg_schema.py", "db/reference_schema.py")


def test_every_schema_maker_is_in_the_reference_or_outside_the_rules() -> None:
    from kazma_core.db import reference_schema

    makers = _schema_makers(_product())
    declared = set(reference_schema.MAKERS) | set(reference_schema.OUTSIDE_THE_RULES)
    assert makers - declared == set(), f"a maker of Kazma's schema the reference does not run: {makers - declared}"
    assert not set(reference_schema.MAKERS) & set(reference_schema.OUTSIDE_THE_RULES)
    import importlib.util

    for module in declared:
        assert importlib.util.find_spec(module) is not None, module


def test_the_maker_gate_finds_a_planted_maker() -> None:
    planted = {"kazma-core/kazma_core/new_store.py": "def setup(cur):\n    ensure_schema(cur, ['CREATE TABLE t (x int)'])\n",
               "kazma-core/kazma_core/other.py": "def f(cur):\n    pg_schema.ensure_schema(cur, [])\n"}
    assert _schema_makers(planted) == {"kazma_core.new_store", "kazma_core.other"}


def test_the_scratch_database_pins_the_makers_path_and_is_dropped(monkeypatch) -> None:
    """The makers resolve names on ``public,pg_temp`` in the scratch
    database whatever the login's own settings say (the address's own
    options stay, the path after them, so it wins), and the database is
    dropped even when making fails. A scratch database a stopped process
    left is dropped once a day old; a newer one (another process's) and
    every other database are kept. Controls: the address before the pin,
    and the databases kept."""
    import time

    psycopg = pytest.importorskip("psycopg")
    sql = pytest.importorskip("psycopg.sql")
    conninfo_to_dict = pytest.importorskip("psycopg.conninfo").conninfo_to_dict

    from kazma_core.db import reference_schema

    now = time.time()
    old = f"kazma_reference_{int(now - 2 * 86400):010d}_0123456789ab"
    fresh = f"kazma_reference_{int(now - 60):010d}_0123456789ab"
    listed = [(old,), (fresh,), ("kazma",), (f"kazma_reference_{int(now - 2 * 86400):010d}",), ("kazma_restore_x",)]
    said: list[str] = []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, statement, *args):
            said.append(statement.as_string(None) if isinstance(statement, sql.Composable) else str(statement))
            return self

        def fetchall(self):
            return listed

    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Conn())
    url = "postgresql://kazma_app@127.0.0.1:5432/kazma?options=-c%20statement_timeout%3D5000"
    try:
        with reference_schema.scratch_database(url) as scratch:
            options = conninfo_to_dict(scratch)["options"]
            made = conninfo_to_dict(scratch)["dbname"]
            raise RuntimeError("a maker failed")
    except RuntimeError:
        pass
    assert options == "-c statement_timeout=5000 -c search_path=public,pg_temp"
    assert options.endswith(f"-c search_path={reference_schema.MAKERS_PATH}")
    assert "search_path" not in str(conninfo_to_dict(url).get("options")), "the control: the address names no path"
    drops = [line for line in said if line.startswith("DROP DATABASE")]
    assert drops == [f'DROP DATABASE IF EXISTS "{old}" WITH (FORCE)',
                     f'DROP DATABASE IF EXISTS "{made}" WITH (FORCE)'], said
    assert f'CREATE DATABASE "{made}" TEMPLATE template0' in said
    assert said.index(drops[0]) < said.index(f'CREATE DATABASE "{made}" TEMPLATE template0')
    assert reference_schema._SCRATCH_NAME.match(made)


def test_a_name_that_is_not_a_scratch_databases_is_never_touched() -> None:
    """Only a scratch database's name, and never the address's own database,
    is made or dropped. No driver needed: the address's database is given."""
    from kazma_core.db import reference_schema

    own = "kazma_reference_1700000000_0123456789ab"  # an address that names one
    with pytest.raises(reference_schema._ScratchNameError):
        reference_schema._assert_scratch("kazma", own)
    with pytest.raises(reference_schema._ScratchNameError):
        reference_schema._assert_scratch(own, own)
    reference_schema._assert_scratch("kazma_reference_1700000001_0123456789ab", own)  # the control


def test_the_address_names_the_database_the_check_keeps_out() -> None:
    """The address's own database, as the driver reads the address (the one
    part of the name check that needs it)."""
    pytest.importorskip("psycopg")
    from kazma_core.db import reference_schema

    assert reference_schema._named_database(
        "postgresql://kazma_app@127.0.0.1/kazma_reference_1700000000_0123456789ab") == \
        "kazma_reference_1700000000_0123456789ab"
    assert reference_schema._named_database("host=127.0.0.1 dbname=kazma user=kazma_app") == "kazma"


def test_the_reference_fits_in_the_budgets_headroom() -> None:
    """The reference is made once a process, one maker's pool at a time:
    the largest of them fits in the sign-ins the armed budget keeps beside
    its pools (``second_lock.HEADROOM``), with the scratch database's own."""
    from kazma_core.db import reference_schema, second_lock
    from kazma_core.memory.state_backend import MIRROR_POOL_MAX

    assert max(reference_schema.REFERENCE_POOL_MAX, MIRROR_POOL_MAX) + 1 < second_lock.HEADROOM


# ── who may make the reference (S4-01 step 6, the merge review's High) ────
#
# ``row_security.check`` read the catalog only, until the reference made it
# create a scratch database, run every maker and ``apply`` there (making
# the space role, cluster-wide, for a login that may) -- and the unarmed
# paths called it: ``kazma doctor``, ``kazma spaces migrate --check`` and a
# new account's precondition. The reference is asked for by name now.

#: Every function that reads the rules with ``row_security.check``, and
#: whether it asks for the reference (``reference=True``): only a path that
#: runs with the lock armed, or the owner's own command, may.
CHECK_CALLERS: dict[str, bool] = {
    # The arming proof: a start with the switch set, or the owner's prove.
    "kazma-core/kazma_core/db/row_security.py::prove": True,
    # The armed look (_put_back, only in a process that armed).
    "kazma-core/kazma_core/db/second_lock.py::_blocking_findings": True,
    # Its armed branch only: the test below holds the unarmed ones.
    "kazma-core/kazma_core/db/second_lock.py::precondition": True,
    # The owner's ``scripts/row_security.py check``.
    "scripts/row_security.py::main": True,
    # ``kazma doctor`` and ``kazma self-check``: read-only, armed or not.
    "kazma-cli/kazma_cli/doctor.py::_second_lock_found": False,
}

_ROW_SECURITY = "kazma_core.db.row_security"


def _check_calls(rel: str, source: str) -> dict[str, set[object]]:
    """Each function of *source* that calls ``row_security.check`` (by any
    name it is imported under), and the ``reference`` it passes: False when
    it passes none, True or False when a literal, ``"not a literal"``
    otherwise."""
    tree = ast.parse(source)
    modules = {"row_security"} if not rel.endswith("db/row_security.py") else set()
    bare = {"check"} if rel.endswith("db/row_security.py") else set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "kazma_core.db":
            modules |= {a.asname or a.name for a in node.names if a.name == "row_security"}
        elif isinstance(node, ast.ImportFrom) and node.module == _ROW_SECURITY:
            bare |= {a.asname or a.name for a in node.names if a.name == "check"}
        elif isinstance(node, ast.Import):
            modules |= {a.asname for a in node.names if a.name == _ROW_SECURITY and a.asname}
    found: dict[str, set[object]] = {}

    def is_check(func: ast.expr) -> bool:
        if isinstance(func, ast.Attribute) and func.attr == "check":
            return isinstance(func.value, ast.Name) and func.value.id in modules
        return isinstance(func, ast.Name) and func.id in bare

    def visit(node: ast.AST, qual: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, f"{qual}.{child.name}" if qual else child.name)
                continue
            if isinstance(child, ast.Call) and is_check(child.func):
                given = next((k.value for k in child.keywords if k.arg == "reference"), None)
                flag: object = False
                if given is not None:
                    literal = isinstance(given, ast.Constant) and isinstance(given.value, bool)
                    flag = given.value if literal else "not a literal"
                found.setdefault(f"{rel}::{qual or '<module>'}", set()).add(flag)
            visit(child, qual)

    visit(tree, "")
    return found


def _sources_reading_the_rules() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--",
                             "kazma-*/kazma_*/*.py", "scripts/*.py"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in listed
            if "/tests/" not in rel and (ROOT / rel).exists()}


def test_only_armed_paths_and_the_owners_command_ask_for_the_reference() -> None:
    found: dict[str, set[object]] = {}
    for rel, source in _sources_reading_the_rules().items():
        if "check" in source:
            found.update(_check_calls(rel, source))
    assert set(found) == set(CHECK_CALLERS), (
        "a caller of row_security.check to declare in CHECK_CALLERS (does it run unarmed?): "
        f"{sorted(set(found) ^ set(CHECK_CALLERS))}")
    wrong = {where: sorted(map(str, flags)) for where, flags in found.items() if flags != {CHECK_CALLERS[where]}}
    assert not wrong, f"a caller passes another reference than declared: {wrong}"


def test_the_reference_gate_finds_a_planted_caller() -> None:
    planted = ("from kazma_core.db import row_security as rs\n"
               "from kazma_core.db.row_security import check as read_rules\n"
               "def doctor_line(url):\n    return rs.check(url, reference=True)\n"
               "def people_page(url, flag):\n    return read_rules(url, reference=flag)\n"
               "def plain(url):\n    return rs.check(url)\n"
               "def other(url):\n    return preconditions.check(for_switch=False)\n")
    assert _check_calls("kazma-ui/kazma_ui/x.py", planted) == {
        "kazma-ui/kazma_ui/x.py::doctor_line": {True},
        "kazma-ui/kazma_ui/x.py::people_page": {"not a literal"},
        "kazma-ui/kazma_ui/x.py::plain": {False},
    }


def _stand_in_driver() -> types.ModuleType:
    """A module named ``psycopg`` with the driver's error classes only: the
    unarmed paths import it to know a driver is there and catch its errors;
    the catalog itself is :class:`_EmptyCatalog`."""
    driver = types.ModuleType("psycopg")
    driver.Error = type("Error", (Exception,), {})  # type: ignore[attr-defined]
    driver.OperationalError = type("OperationalError", (driver.Error,), {})  # type: ignore[attr-defined]
    return driver


class _EmptyCatalog:
    """The owner's connection to a database that holds nothing of Kazma's
    yet (the live install: Spaces off, no space role): every read empty."""

    description = ()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self, *args, **kwargs):
        return self

    def execute(self, sql, params=None):
        return self

    def fetchall(self):
        return []

    def fetchone(self):
        return None


@pytest.mark.real_preconditions
def test_the_unarmed_paths_never_make_the_reference(monkeypatch) -> None:
    """With the switch unset and the lock not armed, ``kazma doctor`` (and
    ``self-check``), ``kazma spaces migrate --check`` (``once_on``) and a new
    account (``create_person``) read the catalog only: no scratch database,
    no ``apply``, no role made. On e58f2c367 each made the reference.
    Control: the reference asked for by name is made."""
    import contextlib

    from kazma_core.db import reference_schema, row_security, second_lock
    from kazma_core.spaces import people, preconditions

    made: list[str] = []

    @contextlib.contextmanager
    def scratch(url, **_kw):
        made.append("scratch_database")
        raise RuntimeError("the reference was made")
        yield url  # never reached

    def refused(what):
        def _call(*args, **kwargs):
            made.append(what)
            raise RuntimeError(f"{what} was called")
        return _call

    url = "postgresql://kazma_app@127.0.0.1:5432/kazma"
    if importlib.util.find_spec("psycopg") is None:
        # CI's Tests job installs no driver: doctor would stop at "no
        # Postgres driver" and read nothing. A stand-in with the driver's
        # error lets every path reach the (stubbed) catalog, as on a server.
        monkeypatch.setitem(sys.modules, "psycopg", _stand_in_driver())
    monkeypatch.delenv(second_lock.SWITCH, raising=False)
    monkeypatch.setattr(reference_schema, "scratch_database", scratch)
    monkeypatch.setattr(row_security, "apply", refused("apply"))
    monkeypatch.setattr(row_security, "_make_role", refused("_make_role"))
    monkeypatch.setattr(row_security, "_owner_connect", lambda _url, **_kw: _EmptyCatalog())
    monkeypatch.setattr(row_security, "_references", {})
    monkeypatch.setattr(row_security, "_configured_vector_table", lambda: "")
    monkeypatch.setattr("kazma_core.db.backend.get_database_url", lambda: url)
    monkeypatch.setattr("kazma_core.db.backend.is_postgres", lambda: True)
    monkeypatch.setattr(second_lock, "_database_url", lambda: url)
    monkeypatch.setattr(second_lock, "read_record", lambda *a, **k: None)
    monkeypatch.setattr(second_lock, "_last", second_lock.Arming())
    assert not row_security.armed()

    from kazma_cli import doctor

    lines = doctor._second_lock_rows()
    assert lines and "the role kazma_space: the role does not exist" in lines[0][1], lines
    [found] = preconditions.once_on()
    assert not found.ok and "kazma_space" in found.fix, found
    monkeypatch.setattr(people, "_require_enforced", lambda: None)  # Spaces on, the switch unset
    monkeypatch.setattr(preconditions, "PRECONDITIONS",
                        {"second_lock": preconditions.PRECONDITIONS["second_lock"]})
    with pytest.raises(people.PeopleRefused):
        people.create_person("Sam", "a-long-enough-pass-phrase-1", by="owner")
    assert made == [], f"an unarmed path made the reference: {made}"

    said = row_security.check(url, vector_table="", reference=True)
    assert made == ["scratch_database"], "the control: asked for by name, it is made"
    assert any(f.subject == "Kazma's reference schema" and f.blocking for f in said)


def test_a_failure_on_a_database_that_is_not_kazmas_is_no_outage(monkeypatch) -> None:
    """The reference's makers run on a scratch database: a failure there
    (a pool's timeout, a refused sign-in) reported by Kazma's own stores
    is not an outage of Kazma's database, and a success there does not end
    one (``availability.elsewhere``). Control: the same report outside it
    makes Kazma's database away."""
    psycopg_pool = pytest.importorskip("psycopg_pool")
    from kazma_core.db import availability

    timeout = psycopg_pool.PoolTimeout("couldn't get a connection after 1.00 sec")
    # No prober: the tests' own probe answers at once and would end an
    # outage before it is looked at.
    monkeypatch.setattr(availability, "_spawn_prober", lambda *_a: None)
    availability.reset()
    try:
        before = availability.snapshot()
        with availability.elsewhere("the second lock's reference schema"):
            assert availability.note_failure("pool", timeout) is False
            availability.note_success("pool")
        assert availability.snapshot() == before and not availability.is_away()
        assert availability.note_failure("pool", timeout) is True, "the control: Kazma's own pool's timeout"
        assert availability.is_away()
        with availability.elsewhere("the second lock's reference schema"):
            availability.note_success("pool")
        assert availability.is_away(), "a success elsewhere does not end Kazma's outage"
    finally:
        availability.reset()


def test_the_vector_template_is_used_only_for_pgvector_and_a_login_that_cannot_make_it() -> None:
    """pgvector is not a trusted extension: Kazma's login, no superuser,
    cannot make it in the scratch database (CI's pgvector jobs, red from
    286fb8a0f). With pgvector's table to compare, the scratch database is
    made from the superuser's template when the server has it; a superuser
    login makes the extension itself; nothing else changes. Control: no
    pgvector asks nothing of the server and stays on template0."""
    from kazma_core.db import reference_schema

    class _Conn:
        def __init__(self, superuser: bool, template: bool | None) -> None:
            self.answers = {"rolsuper": (superuser,), "datistemplate": None if template is None else (template,)}
            self.asked: list[str] = []

        def execute(self, statement, *args):
            self.asked.append(str(statement))
            self.row = next(v for k, v in self.answers.items() if k in str(statement))
            return self

        def fetchone(self):
            return self.row

    quiet = _Conn(False, True)
    assert reference_schema._template_for(quiet, False) == "template0" and quiet.asked == []
    assert reference_schema._template_for(_Conn(False, True), True) == reference_schema.VECTOR_TEMPLATE
    assert reference_schema._template_for(_Conn(True, True), True) == "template0"
    assert reference_schema._template_for(_Conn(False, None), True) == "template0", "no template: the look says so"
    assert reference_schema._template_for(_Conn(False, False), True) == "template0", "not a template: never copied"
