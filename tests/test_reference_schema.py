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


class _Server:
    """A Postgres server as ``scratch_database`` meets it: every statement
    recorded (one list for every connection), the leftovers' reading
    answering *leftovers* (what the server says no one holds), the login's
    row answering *login* (superuser, may create)."""

    def __init__(self, leftovers: list[tuple[str]], login: tuple[bool, bool] = (False, True),
                 template: tuple | None = None) -> None:
        self.leftovers, self.login, self.template, self.said, self.closed = leftovers, login, template, [], 0
        self._last = ""
        self.opened: list[str] = []  # the address of each connection

    def connect(self, *args, **kwargs):
        self.opened.append(str(args[0] if args else kwargs.get("conninfo", "")))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed += 1
        return False

    def execute(self, statement, *args):
        sql = pytest.importorskip("psycopg").sql  # the main Tests job has no psycopg

        self._last = statement.as_string(None) if isinstance(statement, sql.Composable) else str(statement)
        self.said.append(self._last)
        return self

    def fetchall(self):
        return self.leftovers if "pg_database" in self._last else []

    def fetchone(self):
        if "datistemplate" in self._last:
            return self.template
        return self.login if "pg_roles" in self._last else None


def test_the_scratch_database_pins_the_makers_path_and_is_dropped(monkeypatch) -> None:
    """The makers resolve names on ``public,pg_temp`` in the scratch
    database whatever the login's own settings say (the address's own
    options stay, the path after them, so it wins), and the database is
    dropped even when making fails, on the connection that made it. That
    connection turns its idle-session timeout off, takes the maker's lock on
    the name and holds it to the end, and first drops what the server says
    a stopped process left -- a scratch database no session holds the lock
    of and no session at all uses (by ``pid``: a login sees every role's),
    made over ten minutes ago (the merge review's Low: a crash's leftover
    lasted a day; its review: an older Kazma takes no lock, and one it has
    just made is not in use yet) -- and nothing else. Controls: the address
    before the pin, a minute-old database no lock holds, and the names that
    are not a scratch database's."""
    import time

    psycopg = pytest.importorskip("psycopg")
    conninfo_to_dict = pytest.importorskip("psycopg.conninfo").conninfo_to_dict

    from kazma_core.db import reference_schema

    now = time.time()
    old = f"kazma_reference_{int(now - 2 * 86400):010d}_0123456789ab"
    crashed = f"kazma_reference_{int(now - 11 * 60):010d}_0123456789ab"  # its process is gone
    just_made = f"kazma_reference_{int(now - 60):010d}_0123456789ab"  # an older Kazma's, not used yet
    server = _Server([(old,), (crashed,), (just_made,), ("kazma",),
                      (f"kazma_reference_{int(now - 2 * 86400):010d}",), ("kazma_restore_x",)])
    monkeypatch.setattr(psycopg, "connect", server.connect)
    url = "postgresql://kazma_app@127.0.0.1:5432/kazma?options=-c%20statement_timeout%3D5000"
    try:
        with reference_schema.scratch_database(url) as scratch:
            options = conninfo_to_dict(scratch)["options"]
            made = conninfo_to_dict(scratch)["dbname"]
            closed_while_making = server.closed
            raise RuntimeError("a maker failed")
    except RuntimeError:
        pass
    said = server.said
    drops = [line for line in said if line.startswith("DROP DATABASE")]
    assert drops == [f'DROP DATABASE IF EXISTS "{old}" WITH (FORCE)',
                     f'DROP DATABASE IF EXISTS "{crashed}" WITH (FORCE)',
                     f'DROP DATABASE IF EXISTS "{made}" WITH (FORCE)'], said
    assert closed_while_making == 0, "the maker's connection, and its lock, are held while the makers run"
    # The reference's own bound first, the address's own timeout after it
    # (it wins), the path last (it wins over both).
    assert options == "-c statement_timeout=120000 -c statement_timeout=5000 -c search_path=public,pg_temp"
    assert options.endswith(f"-c search_path={reference_schema.MAKERS_PATH}")
    assert "search_path" not in str(conninfo_to_dict(url).get("options")), "the control: the address names no path"
    assert said[:2] == [reference_schema._NO_IDLE_TIMEOUT, reference_schema._MAKERS_LOCK], \
        "no idle timeout, then the maker's lock, before anything else"
    assert "pg_locks" in said[2] and "pg_stat_activity" in said[2], "what no one holds, read from the server"
    assert "a.pid IS NOT NULL" in said[2] and "backend_type" not in said[2], "any session, of any role"
    assert f'CREATE DATABASE "{made}" TEMPLATE template0' in said
    assert said.index(drops[1]) < said.index(f'CREATE DATABASE "{made}" TEMPLATE template0')
    assert reference_schema._SCRATCH_NAME.match(made)
    assert server.closed == 1, "one connection made it, held the lock and dropped it"


def test_every_statement_of_the_reference_is_bounded(monkeypatch) -> None:
    """The review of 1146b4148 (Low): the start that arms waits for the
    reference, whose connections, checkouts and locks were bounded but whose
    statements were not; a connected server that stopped answering held the
    start. Now every connection it opens -- the maker's, the leftovers', the
    template's, a second one to drop it, and the scratch database's address
    every maker and ``apply`` use -- carries ``statement_timeout``. Control:
    the address of the real database itself carries none."""
    import contextlib

    psycopg = pytest.importorskip("psycopg")
    conninfo_to_dict = pytest.importorskip("psycopg.conninfo").conninfo_to_dict
    from kazma_core.db import reference_schema, row_security

    bound = f"-c statement_timeout={getattr(reference_schema, 'STATEMENT_TIMEOUT_MS', '')}"
    assert bound != "-c statement_timeout=" and int(bound.rpartition("=")[2]) > 0, bound
    url = "postgresql://kazma_app@127.0.0.1:5432/kazma"
    server = _Server([])
    monkeypatch.setattr(psycopg, "connect", server.connect)

    def no_drop(*_a, **_k):
        raise psycopg.OperationalError("the maker's connection broke")

    with contextlib.ExitStack() as stack:
        scratch = stack.enter_context(reference_schema.scratch_database(url))
        monkeypatch.setattr(server, "execute", no_drop)  # the drop goes to a second connection
    opened = [str(conninfo_to_dict(address).get("options") or "") for address in server.opened]
    assert len(opened) == 2, "the maker's, and the second one that drops it"
    assert all(options.startswith(bound) for options in opened), opened
    assert conninfo_to_dict(scratch)["options"].startswith(bound)
    # The template's reading, on a copy of it.
    template = _Server([])
    monkeypatch.setattr(psycopg, "connect", template.connect)
    monkeypatch.setattr(reference_schema, "_template_strangers", lambda _conn: [])
    reference_schema._check_template(url, "kazma_reference_1765000000_0123456789ab")
    [copy] = [conninfo_to_dict(address) for address in template.opened]
    assert copy["dbname"] == "kazma_reference_1765000000_0123456789ab" and copy["options"].startswith(bound)
    leftovers: list[str] = []
    monkeypatch.setattr(row_security, "_owner_connect",
                        lambda address, **_kw: leftovers.append(address) or _Server([]))
    reference_schema.drop_leftovers(url)
    assert str(conninfo_to_dict(leftovers[0]).get("options") or "").startswith(bound)
    assert "options" not in conninfo_to_dict(url), "the control: the database's own address is not changed"


def test_a_login_that_may_not_create_a_database_is_said_as_that(monkeypatch) -> None:
    """The merge review's Low: a login without CREATEDB made the reference
    fail, and the People page said only "the proof did not hold"; the cause
    was in English, in ``scripts/row_security.py``. Now the catalog's row
    is read first: no CREATE is sent, and the finding carries its code
    (``reference_no_createdb``), worded in English and Arabic. Control: a
    login that may, makes it."""
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.db import reference_schema, row_security

    server = _Server([], login=(False, False))
    monkeypatch.setattr(psycopg, "connect", server.connect)
    url = "postgresql://kazma_app@127.0.0.1:5432/kazma"
    # getattr: on the code before, it fails on what it checks (nothing raised).
    with pytest.raises(getattr(reference_schema, "CreateDatabaseRefused", RuntimeError)):
        with reference_schema.scratch_database(url):
            pass
    assert not [line for line in server.said if line.startswith("CREATE DATABASE")], server.said
    assert any("pg_locks" in line for line in server.said), "the leftovers are still dropped: no CREATEDB needed"

    def refused(*_a, **_k):
        raise reference_schema.CreateDatabaseRefused("no CREATEDB")

    monkeypatch.setattr(row_security, "_reference_shapes", refused)
    (found,) = row_security._reference_findings(None, url, {}, [], None)
    assert found.blocking and found.reason == row_security.REFERENCE_NO_CREATEDB, found
    assert "CREATEDB" in found.problem and "kazma setup postgres" in found.fix, found
    assert row_security.reference_reason([found]) == "reference_no_createdb"
    from kazma_ui.i18n import TRANSLATIONS

    worded = TRANSLATIONS["settings.people_pre_why.reference_no_createdb"]
    assert "CREATEDB" in worded["en"] and "CREATEDB" in worded["ar"] and "kazma setup postgres" in worded["ar"]
    server = _Server([], login=(False, True))
    monkeypatch.setattr(psycopg, "connect", server.connect)
    with reference_schema.scratch_database(url):
        pass
    assert [line for line in server.said if line.startswith("CREATE DATABASE")], "the control: a login that may"


def test_a_server_with_no_space_role_is_said_as_that(monkeypatch) -> None:
    """``scripts/row_security.py check`` before the role was made (the
    owner's first run, 5 Dec 2026): a scratch database was made, the rules'
    ``apply`` there was refused -- the role is the server's -- and the
    finding said "could not be made" (internal_error, ``reference_failed``)
    under a ref the command showed nowhere. Now nothing is made and the
    finding names the cause, ``reference_no_role``, worded in English and
    Arabic, with what closes it. Control: with the role, the reference is
    made."""
    import contextlib

    from kazma_core.db import reference_schema, row_security, second_lock

    if importlib.util.find_spec("psycopg") is None:
        monkeypatch.setitem(sys.modules, "psycopg", _stand_in_driver())
    made: list[str] = []

    @contextlib.contextmanager
    def scratch(url, **_kw):
        made.append("scratch database")
        yield "postgresql://kazma_app@127.0.0.1:5432/kazma_reference_1765000000_0123456789ab"

    def apply_without_the_role(url, **_kw):
        return row_security.Applied(refused="the role kazma_space does not exist and kazma_app may not make it")

    monkeypatch.setattr(reference_schema, "scratch_database", scratch)
    monkeypatch.setattr(reference_schema, "make", lambda dsn, **_kw: made.append("makers"))
    monkeypatch.setattr(row_security, "apply", apply_without_the_role)
    monkeypatch.setattr(row_security, "_owner_connect", lambda _url, **_kw: _EmptyCatalog())
    monkeypatch.setattr(row_security, "_references", {})
    url = "postgresql://kazma_app@127.0.0.1:5432/kazma"
    said = row_security.check(url, vector_table="", reference=True)
    [found] = [f for f in said if f.subject == row_security.REFERENCE_SUBJECT]
    assert found.reason == "reference_no_role" and found.blocking, (found.reason, found.problem)
    assert "kazma_space" in found.problem and "kazma_app_role.sql" in found.fix, found
    assert "internal_error" not in found.problem and made == [], made
    assert row_security.reference_reason(said) == "reference_no_role"
    assert "kazma_app_role.sql" in second_lock._CLOSES["reference_no_role"]
    from kazma_ui.i18n import TRANSLATIONS

    worded = TRANSLATIONS["settings.people_pre_why.reference_no_role"]
    assert all("kazma_space" in worded[lang] and "kazma_app_role.sql" in worded[lang] for lang in ("en", "ar"))
    # The control: the role is there, so the reference is made.
    monkeypatch.setattr(row_security, "_role_row", lambda _cur: (16384,) + (False,) * 7)
    monkeypatch.setattr(row_security, "_role_findings", lambda _cur: [])
    row_security.check(url, vector_table="", reference=True)
    assert made == ["scratch database", "makers"], made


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
    its pools (``second_lock.HEADROOM``), with the maker's own connection
    (it holds the scratch database's lock while the makers run) and the
    rules' reading that asked for it."""
    from kazma_core.db import reference_schema, second_lock
    from kazma_core.memory.state_backend import MIRROR_POOL_MAX

    assert max(reference_schema.REFERENCE_POOL_MAX, MIRROR_POOL_MAX) + 2 < second_lock.HEADROOM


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

    # Asked for by name on a server with no space role: nothing is made
    # either, and the cause is named (2026-12-05; it was "could not be
    # made", internal_error, a scratch database made for nothing).
    said = row_security.check(url, vector_table="", reference=True)
    assert made == [], f"no role: the reference was made anyway: {made}"
    assert [f.reason for f in said if f.subject == "Kazma's reference schema"] == [row_security.REFERENCE_NO_ROLE]
    # The control: asked for by name on a server that has the role, it is
    # made (the role's own reading is the role tests').
    monkeypatch.setattr(row_security, "_role_row", lambda _cur: (16384, False, False, False, False, False, False,
                                                                  False))
    monkeypatch.setattr(row_security, "_role_findings", lambda _cur: [])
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


class _Template:
    """The catalog's row of ``kazma_vector_template`` (None: there is none):
    (is a template, allows connections, its owner a superuser, its owner)."""

    def __init__(self, row: tuple[bool, bool, bool, str] | None) -> None:
        self.row, self.asked = row, []

    def execute(self, statement, *args):
        self.asked.append(str(statement))
        return self

    def fetchone(self):
        return self.row


def test_the_vector_template_is_used_only_for_pgvector_and_a_login_that_cannot_make_it() -> None:
    """pgvector is not a trusted extension: Kazma's login, no superuser,
    cannot make it in the scratch database (CI's pgvector jobs, red from
    286fb8a0f). With pgvector's table to compare, the scratch database is
    made from the superuser's template when the server has it; a superuser
    login makes the extension itself; nothing else changes. Control: no
    pgvector asks nothing of the server and stays on template0."""
    from kazma_core.db import reference_schema

    whole = (True, False, True, "postgres")
    quiet = _Template(whole)
    assert reference_schema._template_for(quiet, False, False) == "template0" and quiet.asked == []
    assert reference_schema._template_for(_Template(whole), True, False) == reference_schema.VECTOR_TEMPLATE
    superuser = _Template(whole)
    assert reference_schema._template_for(superuser, True, True) == "template0" and superuser.asked == []
    assert reference_schema._template_for(_Template(None), True, False) == "template0", \
        "no template: pgvector's refusal says the script"


def test_a_template_a_createdb_login_made_is_never_copied(monkeypatch) -> None:
    """The red-CI fix's review, through the scratch database itself: a
    ``kazma_vector_template`` that is a template, owned by a login with
    CREATEDB alone and open to connections, was copied for the reference.
    Now it is refused before anything is made from it. Control: the
    superuser's closed template is copied."""
    psycopg = pytest.importorskip("psycopg")
    from kazma_core.db import reference_schema

    url = "postgresql://kazma_app@127.0.0.1:5432/kazma"
    server = _Server([], login=(False, True), template=(True, True, False, "kazma_app"))
    monkeypatch.setattr(psycopg, "connect", server.connect)
    with pytest.raises(reference_schema.VectorTemplateRefused):
        with reference_schema.scratch_database(url, vectors=True):
            pass
    assert not [line for line in server.said if line.startswith("CREATE DATABASE")], server.said
    server = _Server([], login=(False, True), template=(True, False, True, "postgres"))
    monkeypatch.setattr(psycopg, "connect", server.connect)
    monkeypatch.setattr(reference_schema, "_check_template", lambda url, name: None)
    with reference_schema.scratch_database(url, vectors=True):
        pass
    assert [line for line in server.said if "TEMPLATE \"kazma_vector_template\"" in line], "the control"


@pytest.mark.parametrize("row,said", [
    ((True, False, False, "kazma_app"), "its owner kazma_app is not a superuser"),
    ((True, True, True, "postgres"), "anyone may connect to it"),
    ((False, False, True, "postgres"), "it is not a template"),
])
def test_a_vector_template_no_superuser_made_is_refused_and_said(row, said) -> None:
    """The red-CI fix's review (Low, fails closed): any database named
    ``kazma_vector_template`` that was a template was used, whoever owned it.
    A login with CREATEDB alone could make one first (its pgvector refused):
    Kazma then said "the server has no kazma_vector_template" -- false -- and
    held a second person back. Now only a template a superuser owns and no
    one may connect to is used, and any other is said as what it is, with
    the code the page words (``reference_template``). Control: the
    superuser's closed template is used (the case above)."""
    from kazma_core.db import reference_schema, row_security

    with pytest.raises(reference_schema.VectorTemplateRefused) as refused:
        reference_schema._template_for(_Template(row), True, False)
    assert refused.value.strangers == [said] and refused.value.what == refused.value.NOT_A_SUPERUSERS

    def raised(*_a, **_k):
        raise refused.value

    import unittest.mock

    with unittest.mock.patch.object(row_security, "_reference_shapes", raised):
        (found,) = row_security._reference_findings(None, "postgresql://kazma_app@127.0.0.1/kazma", {}, [], None)
    assert found.reason == row_security.REFERENCE_TEMPLATE and said in found.problem, found
    assert "no kazma_vector_template" not in found.problem and "drop it" in found.fix, found
