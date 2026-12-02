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
import subprocess
from pathlib import Path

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

    import pytest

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
    import pytest
    from kazma_core.db import reference_schema

    url = "postgresql://kazma_app@127.0.0.1/kazma_reference_1700000000_0123456789ab"
    with pytest.raises(reference_schema._ScratchNameError):
        reference_schema._assert_scratch("kazma", url)
    with pytest.raises(reference_schema._ScratchNameError):
        reference_schema._assert_scratch("kazma_reference_1700000000_0123456789ab", url)
    reference_schema._assert_scratch("kazma_reference_1700000001_0123456789ab", url)  # the control


def test_the_reference_fits_in_the_budgets_headroom() -> None:
    """The reference is made once a process, one maker's pool at a time:
    the largest of them fits in the sign-ins the armed budget keeps beside
    its pools (``second_lock.HEADROOM``), with the scratch database's own."""
    from kazma_core.db import reference_schema, second_lock
    from kazma_core.memory.state_backend import MIRROR_POOL_MAX

    assert max(reference_schema.REFERENCE_POOL_MAX, MIRROR_POOL_MAX) + 1 < second_lock.HEADROOM
