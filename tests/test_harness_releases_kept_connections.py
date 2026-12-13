"""A test server's kept connections follow its own data folder (2026-12-12).

CI's mobile tour failed only after the browser files before it in its shard:
the Dashboard listed spend those files had recorded. The LLM ledger kept one
SQLite connection for the whole process, opened on the data folder in force
when the module loaded, so every browser test server in that pytest process
wrote into, and read from, one ``llm_calls.db`` outside its own folder. The
swarm's pipeline log had the same shape.

Both now open their file in the data folder in force when they first connect,
and the browser harness closes both between servers. The gate below finds,
from the source, every module that keeps such a connection for the process,
and asks that the harness's release list closes it.
"""

from __future__ import annotations

import ast
import sqlite3
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "tests" / "e2e" / "_unified_turn_harness.py"
PACKAGES = ("kazma-core/kazma_core", "kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway")


def _release_list() -> list[tuple[str, str]]:
    """The harness's ``_DATA_DIR_STORE_RESETS``, read without importing it."""
    tree = ast.parse(HARNESS.read_text(encoding="utf-8"))
    for node in tree.body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) else None)
        if isinstance(target, ast.Name) and target.id == "_DATA_DIR_STORE_RESETS":
            return [tuple(ast.literal_eval(e)) for e in node.value.elts]  # type: ignore[union-attr]
    raise AssertionError("the harness has no _DATA_DIR_STORE_RESETS")


def _release_all() -> None:
    for mod, fn in _release_list():
        getattr(__import__(mod, fromlist=[fn]), fn)()


def _rows(db: Path) -> int:
    if not db.exists():
        return 0
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0]


def test_each_server_records_spend_in_its_own_folder(tmp_path, monkeypatch) -> None:
    from kazma_core.observability import llm_ledger

    first, second = tmp_path / "first", tmp_path / "second"
    try:
        monkeypatch.setenv("KAZMA_DATA_DIR", str(first))
        _release_all()
        llm_ledger.record_llm_call(model="m", prompt_tokens=10, cost_usd=0.5)
        monkeypatch.setenv("KAZMA_DATA_DIR", str(second))
        _release_all()
        llm_ledger.record_llm_call(model="m", prompt_tokens=10, cost_usd=0.25)
        assert (_rows(first / "llm_calls.db"), _rows(second / "llm_calls.db")) == (1, 1)
    finally:
        llm_ledger.close_llm_ledger()


def test_the_pipeline_log_follows_the_folder_too(tmp_path, monkeypatch) -> None:
    from kazma_core.swarm.memory import pipeline_logger

    try:
        for name in ("first", "second"):
            monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / name))
            _release_all()
            pipeline_logger.get_pipeline_logger().log_step("c", "core", "w", "info", "step", "m")
            assert (tmp_path / name / "pipeline_logs.db").exists(), name
    finally:
        pipeline_logger.close_pipeline_logger()


# ── the class gate ──────────────────────────────────────────────────────────

def _kept_connections(source: str) -> list[str]:
    """Module globals that a function assigns a ``sqlite3.connect`` result to
    under ``global``: a connection kept for the process."""
    tree = ast.parse(source)
    module_none = {
        (n.target.id if isinstance(n, ast.AnnAssign) else n.targets[0].id)
        for n in tree.body
        if isinstance(n, (ast.Assign, ast.AnnAssign))
        and isinstance(n.target if isinstance(n, ast.AnnAssign) else n.targets[0], ast.Name)
        and isinstance(n.value, ast.Constant) and n.value.value is None
    }
    kept = set()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        declared = {name for g in ast.walk(fn) if isinstance(g, ast.Global) for name in g.names}
        for node in ast.walk(fn):
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                    and ast.unparse(node.value.func) == "sqlite3.connect"):
                for t in node.targets:
                    if isinstance(t, ast.Name) and t.id in declared and t.id in module_none:
                        kept.add(t.id)
    return sorted(kept)


def _closes(source: str, fn_name: str, name: str) -> bool:
    for fn in ast.walk(ast.parse(source)):
        if isinstance(fn, ast.FunctionDef) and fn.name == fn_name:
            declared = {n for g in ast.walk(fn) if isinstance(g, ast.Global) for n in g.names}
            sets_none = any(
                isinstance(a, ast.Assign) and isinstance(a.value, ast.Constant) and a.value.value is None
                and any(isinstance(t, ast.Name) and t.id == name for t in a.targets)
                for a in ast.walk(fn))
            return name in declared and sets_none
    return False


def _modules() -> dict[str, str]:
    names = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "--", *PACKAGES],
                           cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    out = {}
    for name in names:
        if name.endswith(".py") and (ROOT / name).is_file():
            mod = name.split("/", 1)[1][:-3].replace("/", ".").removesuffix(".__init__")
            out[mod] = (ROOT / name).read_text(encoding="utf-8", errors="replace")
    return out


def _unreleased(modules: dict[str, str], releases: list[tuple[str, str]]) -> list[str]:
    missing = []
    for mod, source in modules.items():
        for name in _kept_connections(source):
            if not any(m == mod and _closes(source, fn, name) for m, fn in releases):
                missing.append(f"{mod}.{name}")
    return sorted(missing)


def test_every_kept_connection_is_released_between_test_servers() -> None:
    modules = _modules()
    assert "kazma_core.observability.llm_ledger" in modules
    found = {m for m, s in modules.items() if _kept_connections(s)}
    assert {"kazma_core.observability.llm_ledger", "kazma_core.swarm.memory.pipeline_logger"} <= found
    assert _unreleased(modules, _release_list()) == []


def test_control_a_kept_connection_missing_from_the_list_is_caught() -> None:
    planted = (
        "import sqlite3\n_conn = None\n"
        "def _get():\n    global _conn\n    _conn = sqlite3.connect('x.db')\n    return _conn\n"
        "def close_it():\n    global _conn\n    _conn = None\n")
    assert _kept_connections(planted) == ["_conn"]
    assert _unreleased({"planted.mod": planted}, []) == ["planted.mod._conn"]
    # Listed with a function that does not clear it: still caught.
    assert _unreleased({"planted.mod": planted}, [("planted.mod", "_get")]) == ["planted.mod._conn"]
    assert _unreleased({"planted.mod": planted}, [("planted.mod", "close_it")]) == []
    # A connection opened per call is not kept.
    per_call = "import sqlite3\ndef read():\n    conn = sqlite3.connect('x.db')\n    return conn\n"
    assert _kept_connections(per_call) == []


@pytest.mark.parametrize("mod", ["kazma_core.observability.llm_ledger",
                                 "kazma_core.swarm.memory.pipeline_logger"])
def test_control_connecting_on_the_import_time_path_is_caught(mod: str) -> None:
    """The old shape: ``_get_conn(db_path=_DEFAULT_DB)`` binds the folder at
    import, so a later data folder never reaches the connection."""
    source = _modules()[mod]
    fn = next(f for f in ast.walk(ast.parse(source))
              if isinstance(f, ast.FunctionDef) and f.name == "_get_conn")
    defaults = [ast.unparse(d) for d in fn.args.defaults]
    assert "_DEFAULT_DB" not in defaults, f"{mod}._get_conn binds the import-time folder"
