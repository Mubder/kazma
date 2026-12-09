"""Kazma's own stores: declared once, read back by a tool, refused raw, carried whole.

Born 2026-09-25. The model could save drafts but had no tool to read them;
asked for "the remaining posts" it spent 67 tool calls and an approved
``python_exec`` byte-dumping ``agent_artifacts.db``. Behind that sat one
decision — "is this file one of Kazma's stores?" — answered by five
hand-kept lists that had drifted apart, and a migration bundle that
silently left eight stores behind.

Every gate here enumerates from the real source (product code, the tool
registry, the migration modules), and each has a negative control proving it
fails on a planted violation. When one fails, fix the code or the
declaration in ``kazma_core/store_registry.py``; do not loosen the gate.

1. every database file named in product code is declared in ``STORES``
2. every tool that can change anything declares where it writes and how
   the model reads it back (``TOOL_WRITES``)
3. a write to a Kazma store names a reader the model can call without an
   approval — per WRITER, because a per-store rule passes when any other
   writer of the same store has one (the scratchpad did; the drafts didn't)
4. context feeders named as readers exist and are wired into the prompt
5. every store says how it crosses machines; "bundle" stores travel both
   ways, and the bundle list is derived, not kept by hand
6. every door the model can try refuses every store and names its reader;
   the user's own sandbox database passes every door
7. no store path is built from the process working directory
8. no except-branch re-derives the data dir from the CWD
9. no path joins the process working directory with "kazma-data"
10. everything else product code puts in the data dir is declared with how
    it crosses machines, and a bundle carries the data dir by that one rule:
    the registry's workers, the default workspace and the operator's own
    files travel; the install id, backups and logs never do
11. every file under the data dir and Kazma's home is Kazma's but a
    person's own folders; an archive of the stores (the universal backup's,
    a migration bundle) is refused at every door and never extracted; no
    folder grant, and no card for one, reaches Kazma's folders
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PRODUCT_ROOTS = (
    "kazma-core/kazma_core",
    "kazma-ui/kazma_ui",
    "kazma-gateway/kazma_gateway",
    "kazma-skills/kazma_skills",
    "kazma-cli/kazma_cli",
    "kazma-tui/kazma_tui",
)
DB_NAME = re.compile(r"^[\w.\-]+\.(?:db|sqlite|sqlite3)$", re.IGNORECASE)
DB_TAIL = re.compile(r"\.(?:db|sqlite|sqlite3)$", re.IGNORECASE)


def _product_sources() -> dict[str, str]:
    out: dict[str, str] = {}
    for root in PRODUCT_ROOTS:
        for p in (ROOT / root).rglob("*.py"):
            if "tests" in p.parts or "__pycache__" in p.parts:
                continue
            out[p.relative_to(ROOT).as_posix()] = p.read_text(encoding="utf-8", errors="replace")
    return out


def _registered_tools() -> set[str]:
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    return set(registry._tools)


# ── 1. every database named in the code is declared ──────────────────────


def _undeclared_store_names(sources: dict[str, str]) -> list[str]:
    from kazma_core.store_registry import DYNAMIC_NAME_SITES, store_name_for

    problems: list[str] = []
    for rel, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        # The literal pieces of an f-string are Constants too; they belong to
        # the runtime-built name, judged once as a JoinedStr below.
        fstring_parts = {
            id(part)
            for node in ast.walk(tree)
            if isinstance(node, ast.JoinedStr)
            for part in node.values
        }
        for node in ast.walk(tree):
            if id(node) in fstring_parts:
                continue
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value.strip()
                if not s or any(ch.isspace() for ch in s):
                    continue  # prose and docstrings, not a filename
                name = s.replace("\\", "/").rsplit("/", 1)[-1]
                if DB_NAME.match(name) and store_name_for(name) is None:
                    problems.append(f"{rel}:{node.lineno} names {name!r}")
            elif isinstance(node, ast.JoinedStr) and node.values:
                tail = node.values[-1]
                if (
                    isinstance(tail, ast.Constant)
                    and isinstance(tail.value, str)
                    and DB_TAIL.search(tail.value)
                    and rel not in DYNAMIC_NAME_SITES
                ):
                    problems.append(f"{rel}:{node.lineno} builds a database name at runtime")
    return problems


def test_every_database_named_in_the_code_is_declared():
    problems = _undeclared_store_names(_product_sources())
    assert not problems, (
        "A database file Kazma does not know it keeps: the doors cannot say what\n"
        "it holds or which tool reads it, and a migration bundle leaves it behind.\n"
        "Declare it in kazma_core/store_registry.py (STORES, or STORE_FAMILIES +\n"
        "DYNAMIC_NAME_SITES for a name built at runtime):\n  " + "\n  ".join(problems)
    )


def test_undeclared_database_names_are_caught():
    """Negative control: a new literal store and a new runtime-built one."""
    planted = {
        "kazma-core/kazma_core/planted.py": textwrap.dedent(
            """
            from pathlib import Path
            A = Path("somewhere") / "brand_new_store.db"
            def b(x):
                return f"{x}_cache.sqlite3"
            C = "kazma-data/agent_artifacts.db"   # declared: must NOT be reported
            """
        )
    }
    problems = _undeclared_store_names(planted)
    assert len(problems) == 2, problems
    assert any("brand_new_store.db" in p for p in problems)
    assert any("runtime" in p for p in problems)


# ── 2 + 3. every writer declares where it writes and how it is read back ──


def _undeclared_writers(tool_names, tiers, writes) -> list[str]:
    return sorted(n for n in tool_names if tiers.get(n) in ("write", "danger") and n not in writes)


def _readback_problems(writes, tiers, feeders, registered) -> list[str]:
    from kazma_core.store_registry import store_name_for

    problems: list[str] = []
    for tool, write in writes.items():
        for group in write.groups():
            stores = [t for t in group.targets if store_name_for(t)]
            for t in group.targets:
                if store_name_for(t):
                    continue
                if t in ("workspace", "host", "none") or t.startswith(("external:", "user:")):
                    continue
                problems.append(f"{tool}: target {t!r} is neither a declared store nor a known kind")
            if not group.readers:
                if stores:
                    problems.append(
                        f"{tool}: writes {', '.join(stores)} and names no reader — the "
                        "model could save it and never read it back"
                    )
                elif not group.note:
                    problems.append(f"{tool}: no reader and no note saying why none is needed")
            for reader in group.readers:
                if reader.startswith("context:"):
                    if reader.split(":", 1)[1] not in feeders:
                        problems.append(f"{tool}: unknown context feeder {reader!r}")
                    continue
                tier = tiers.get(reader)
                if tier not in ("read", "safe"):
                    problems.append(
                        f"{tool}: reader {reader!r} is tier {tier!r} — reading back what "
                        "Kazma saved must not need an approval"
                    )
                if tool in registered and reader not in registered:
                    problems.append(f"{tool}: reader {reader!r} is not registered in this build")
    return problems


def test_every_state_changing_tool_declares_its_readback():
    from kazma_core.safety.hitl import TOOL_TIERS
    from kazma_core.store_registry import TOOL_WRITES

    missing = _undeclared_writers(_registered_tools(), TOOL_TIERS, TOOL_WRITES)
    assert not missing, (
        "Tools that can change something but do not say where it lands or how the\n"
        "model reads it back. Add each to TOOL_WRITES in kazma_core/store_registry.py\n"
        "(a Kazma store needs a read-tier reader; nothing else is accepted):\n  "
        + ", ".join(missing)
    )
    stale = sorted(n for n in TOOL_WRITES if n not in TOOL_TIERS)
    assert not stale, f"TOOL_WRITES names tools Kazma does not have: {stale}"


def test_every_write_to_a_kazma_store_has_a_no_approval_reader():
    from kazma_core.safety.hitl import TOOL_TIERS
    from kazma_core.store_registry import CONTEXT_FEEDERS, TOOL_WRITES

    problems = _readback_problems(TOOL_WRITES, TOOL_TIERS, CONTEXT_FEEDERS, _registered_tools())
    assert not problems, "\n".join(problems)


def test_readback_gates_catch_a_write_only_store():
    """Negative controls: the 2026-09-25 shape, and its near misses."""
    from kazma_core.store_registry import CONTEXT_FEEDERS, Write

    tiers = {"save_widget": "write", "list_widgets": "read", "python_exec": "danger"}
    assert _undeclared_writers({"save_widget", "list_widgets"}, tiers, {}) == ["save_widget"]

    cases = {
        # save_proposal before list_proposals existed
        "write_only": Write(("agent_artifacts.db",)),
        # a "reader" that needs an approval is how the dump got approved
        "approved_reader": Write(("agent_artifacts.db",), ("python_exec",)),
        "no_note": Write(("workspace",)),
        "undeclared_target": Write(("brand_new_store.db",), ("list_widgets",)),
        "unknown_feeder": Write(("task_ledgers.db",), ("context:nope",)),
    }
    problems = _readback_problems(cases, tiers, CONTEXT_FEEDERS, set())
    for name in cases:
        assert any(p.startswith(name + ":") for p in problems), (name, problems)

    fine = {"ok": Write(("agent_artifacts.db",), ("list_widgets",))}
    assert _readback_problems(fine, tiers, CONTEXT_FEEDERS, set()) == []


def test_context_feeders_are_wired_into_the_prompt():
    import importlib

    from kazma_core.store_registry import CONTEXT_FEEDERS

    assembler = (ROOT / "kazma-core/kazma_core/agent/graph_supervisor.py").read_text(encoding="utf-8")
    for name, (module, attr, _what) in CONTEXT_FEEDERS.items():
        obj = importlib.import_module(module)
        for part in attr.split("."):
            obj = getattr(obj, part)
        assert callable(obj), name
        assert attr.rsplit(".", 1)[-1] in assembler, (
            f"context feeder {name!r} ({attr}) is not used by graph_supervisor.py — "
            "declared as the reader, it would feed nothing"
        )


# ── 5. every store says how it crosses machines ──────────────────────────


def test_every_store_has_a_migration_disposition():
    from kazma_core.store_registry import MIGRATION_DISPOSITIONS, STORE_FAMILIES, STORES

    for name, store in {**STORES, **STORE_FAMILIES}.items():
        assert store.holds, name
        assert store.migration in MIGRATION_DISPOSITIONS, (name, store.migration)
        if store.migration != "bundle":
            assert store.reason, f"{name}: say why it does not travel in a bundle"


def test_every_bundle_store_is_exported_and_restored():
    from kazma_core.migration import exporter, importer
    from kazma_core.store_registry import bundle_store_names

    exported = set(exporter._DATA_DIR_DBS) | {arc for _, arc in exporter._DATA_DBS}
    restored = set(importer._BUNDLE_DB_TO_DEST_RESOLVER)
    for name in bundle_store_names():
        assert name in exported, f"{name} is marked 'bundle' but the exporter leaves it behind"
        assert name in restored, f"{name} is exported but the importer never restores it"


def test_the_bundle_list_is_derived_not_kept_by_hand(monkeypatch):
    """Negative control: a newly declared store joins the bundle by itself."""
    from kazma_core import store_registry
    from kazma_core.migration import exporter

    monkeypatch.setitem(
        store_registry.STORES, "brand_new_store.db", store_registry.Store("x", "bundle")
    )
    assert "brand_new_store.db" in exporter._data_dir_dbs()


def _run(script: str, env: dict[str, str], cwd: Path) -> str:
    proc = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        env=env, cwd=str(cwd), capture_output=True, text=True, timeout=240,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    return proc.stdout


def test_a_migration_carries_the_stores_it_used_to_drop(tmp_path):
    """Export from one data dir, import into another, read the drafts back.

    Subprocesses: data_dir() comes from the environment, and a vault key is
    pinned to a dummy so neither side reads or writes a real one.
    """
    src, dst = tmp_path / "src" / "kazma-data", tmp_path / "dst" / "kazma-data"
    src.mkdir(parents=True)
    dst.mkdir(parents=True)
    bundle = tmp_path / "bundle.zip"
    base = {k: v for k, v in os.environ.items() if not k.startswith("KAZMA_")}
    base.update({"KAZMA_DB_BACKEND": "sqlite", "KAZMA_VAULT_KEY": "test-only-not-a-secret"})

    out = _run(
        f"""
        import sqlite3, time, zipfile
        from kazma_core.agent.artifacts import ArtifactStore
        from kazma_core.x_api.schedule import XScheduledStore
        from kazma_core.paths import data_dir
        d = data_dir()
        ArtifactStore(d / "agent_artifacts.db").save_proposal("default", "t", "tweets", ["carried draft"])
        XScheduledStore(d / "x_scheduled.db").add(text="booked", fire_at=time.time() + 3600)
        for name in ("hitl_gates.db", "checkpoints_tenantA.db"):
            c = sqlite3.connect(str(d / name)); c.execute("CREATE TABLE t (v)"); c.commit(); c.close()
        from kazma_core.migration.exporter import export_bundle
        out = export_bundle({str(bundle)!r}, include_assets=False)
        print("\\n".join(sorted(zipfile.ZipFile(out).namelist())))
        """,
        {**base, "KAZMA_DATA_DIR": str(src)},
        tmp_path,
    )
    for name in ("agent_artifacts.db", "x_scheduled.db", "hitl_gates.db", "checkpoints_tenantA.db"):
        assert f"data/{name}" in out, f"the bundle left {name} behind:\n{out}"

    out = _run(
        f"""
        import json
        from kazma_core.migration.importer import import_bundle
        r = import_bundle({str(bundle)!r}, target_workspace_root={str(tmp_path / "ws")!r})
        from kazma_core.agent.artifacts import ArtifactStore
        from kazma_core.paths import data_dir
        texts = [i["text"] for i in ArtifactStore(data_dir() / "agent_artifacts.db").list_proposals()]
        print(json.dumps({{"ok": r.ok, "errors": r.errors, "restored": r.files_restored, "texts": texts}}))
        """,
        {**base, "KAZMA_DATA_DIR": str(dst)},
        tmp_path,
    )
    report = json.loads(out.strip().splitlines()[-1])
    assert report["ok"], report["errors"]
    for name in ("agent_artifacts.db", "x_scheduled.db", "hitl_gates.db", "checkpoints_tenantA.db"):
        assert name in report["restored"], (name, report["restored"])
    assert report["texts"] == ["carried draft"]


# ── 6. every door refuses every store, and names the reader ──────────────


@pytest.fixture()
def data(tmp_path, monkeypatch):
    from kazma_core.workspace import path_policy

    d = tmp_path / "kazma-data"
    (d / "workspace").mkdir(parents=True)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(d))
    # Pin the workspace so the verdicts depend on rule 0 alone, not on this
    # machine's active WorkspaceStore row.
    monkeypatch.setattr(path_policy, "resolve_active_root", lambda: tmp_path)
    # The research readers ask file_write's binding (read_url._workspace_root
    # is imported by name elsewhere: patched there, the patch would miss it).
    monkeypatch.setattr("kazma_core.tools.file_write.resolve_active_root", lambda: tmp_path)
    monkeypatch.chdir(tmp_path)
    return d


def _doors(path: Path) -> dict[str, object]:
    from kazma_core.safety.commitment.authorize import _exec_names_kazma_store
    from kazma_core.workspace.path_policy import (
        check_path_access,
        code_mentions_control_plane,
        control_plane_store_targeted,
        denied_message,
    )
    from kazma_core.tools.read_url import _load_research_body
    from kazma_core.tools.research_eval import score_report_file
    from kazma_core.tools.research_synthesize import _resolve_under_workspace
    from kazma_skills.native.database_client.tools import _checked_sqlite_file

    read = check_path_access(path, "read")
    return {
        # The whole check the SQL tools run: the store check alone passed
        # while the workspace check before it answered in the file tools'
        # words (live 2026-10-02).
        "sql": _checked_sqlite_file(str(path))[1],
        "file_read": None if read.allowed else denied_message(str(path), "read", result=read),
        "file_write": None if check_path_access(path, "write").allowed else "refused",
        "python_exec": code_mentions_control_plane(f"open({str(path)!r}, 'rb')"),
        "shell_exec": control_plane_store_targeted(str(path)),
        "before_the_card_code": _exec_names_kazma_store({"code": f"open({str(path)!r})"}, ""),
        "before_the_card_shell": _exec_names_kazma_store({}, f'sqlite3 "{path}" .dump'),
        # The research readers (read_research_chunk, digest/summarize, the
        # synthesizer, the report scorer): read tier, and on an install whose
        # workspace holds kazma-data/ they returned raw store bytes (audit
        # 2026-10-26 AUD-086).
        "research_reader": _refused_text(_load_research_body(str(path))),
        "research_synthesize": _refused_text(_resolve_under_workspace(str(path))),
        "research_score": None if score_report_file(path).checks.get("file_readable", True)
        else "refused",
    }


def _refused_text(verdict: object) -> str | None:
    """A reader's refusal (its error text), or None when it opened the file."""
    return verdict if isinstance(verdict, str) else None


def test_every_door_refuses_every_store_and_names_its_reader(data):
    from kazma_core.store_registry import STORES, readers_for_store

    for name in STORES:
        path = data / name
        path.write_bytes(b"")
        doors = _doors(path)
        open_doors = [d for d, verdict in doors.items() if not verdict]
        assert not open_doors, f"{name}: open through {open_doors}"
        tools = [r for r in readers_for_store(name) if not r.startswith("context:")]
        for door in ("sql", "file_read"):
            text = str(doors[door])
            for tool in tools:
                assert tool in text, f"{name}: the {door} refusal does not name {tool}: {text}"
        assert "request_path_access" not in str(doors["file_read"]), (
            f"{name}: offered a path grant, which cannot open a store"
        )
        # Each refusal names the door the model tried.
        assert "the SQL tools may not open it" in str(doors["sql"]), f"{name}: {doors['sql']}"
        assert "file tools may not open it" in str(doors["file_read"]), f"{name}: {doors['file_read']}"


def test_the_workspace_check_alone_names_the_file_tools(data):
    """Negative control: the check the SQL tools ran first until 2026-10-02
    refuses a store in the file tools' words, the door the model had not
    tried."""
    from kazma_core.agent.tool_scope import _workspace_scope_error

    path = data / "cron.db"
    path.write_bytes(b"")
    text = str(_workspace_scope_error(path, str(path), "reads"))
    assert "file tools may not open it" in text and "the SQL tools" not in text


def test_the_users_own_sandbox_database_passes_every_door(data):
    """Negative control: the doors must not swallow the user's files."""
    own = data / "workspace" / "project.db"
    own.write_bytes(b"")
    doors = _doors(own)
    assert not any(doors.values()), doors


def test_the_2026_09_25_dump_is_refused(data):
    """The exact code the approved python_exec ran: a relative path, a store
    whose name the old refusal list had never heard of."""
    from kazma_core.safety.commitment.authorize import _exec_names_kazma_store
    from kazma_core.workspace.path_policy import code_mentions_control_plane

    (data / "agent_artifacts.db").write_bytes(b"")
    code = "path = 'kazma-data/agent_artifacts.db'\ndata = open(path, 'rb').read()"
    assert code_mentions_control_plane(code) == "agent_artifacts.db"
    assert _exec_names_kazma_store({"code": code}, "") == "agent_artifacts.db"


# ── 7. no store path is built from the process working directory ─────────


def _cwd_relative_store_paths(sources: dict[str, str]) -> list[str]:
    """``Path("kazma-data") / "x.db"`` and friends, outside an except-fallback.

    The same bug was fixed one file at a time (knowledge, bookmarks,
    checkpoints, documents) and survived in the per-tenant checkpoints: a
    process started elsewhere wrote the store where backup and migration never
    look. Paths inside an ``except`` are gate 8's
    (:func:`_data_dir_rederived_in_except`), which is stricter.
    """
    problems: list[str] = []

    def mentions_data_dir_literal(node: ast.AST) -> bool:
        return any(
            isinstance(n, ast.Constant) and isinstance(n.value, str)
            and n.value.replace("\\", "/").split("/", 1)[0] == "kazma-data"
            for n in ast.walk(node)
        )

    def names_a_database(node: ast.AST) -> bool:
        for n in ast.walk(node):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and DB_TAIL.search(n.value.strip()):
                return True
            if isinstance(n, ast.JoinedStr) and n.values:
                tail = n.values[-1]
                if isinstance(tail, ast.Constant) and isinstance(tail.value, str) and DB_TAIL.search(tail.value):
                    return True
        return False

    for rel, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        fallback: set[int] = set()
        for handler in ast.walk(tree):
            if isinstance(handler, ast.ExceptHandler):
                for n in ast.walk(handler):
                    fallback.add(id(n))
        for node in ast.walk(tree):
            if id(node) in fallback:
                continue
            if isinstance(node, (ast.BinOp, ast.Call)) and not isinstance(getattr(node, "op", None), ast.Mod):
                # the outermost path expression only
                if mentions_data_dir_literal(node) and names_a_database(node):
                    problems.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                s = node.value.strip().replace("\\", "/")
                if s.startswith("kazma-data/") and DB_TAIL.search(s) and not any(c.isspace() for c in s):
                    problems.append(f"{rel}:{node.lineno}")
    return sorted(set(problems))


def test_no_store_path_is_built_from_the_working_directory():
    problems = _cwd_relative_store_paths(_product_sources())
    assert not problems, (
        "A database path built from the literal 'kazma-data' (relative to wherever\n"
        "the process started) instead of kazma_core.paths.data_dir(). Started from\n"
        "another directory, the store lands where backup and migration never look:\n  "
        + "\n  ".join(problems)
    )


def _unclosed_sqlite_with_blocks(sources: dict[str, str]) -> list[str]:
    """``with sqlite3.connect(...) as c:`` — commits on exit, never closes.

    A Connection sits in a reference cycle with its statement cache, so the
    file stays open until a GC pass. On Windows an open file cannot be
    renamed or deleted: every ``kazma migrate import`` died at its first
    swap (WinError 32, 3 of 3 runs) until the copier used closing().
    """
    problems: list[str] = []
    for rel, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.With, ast.AsyncWith)):
                continue
            if any(
                isinstance(call := item.context_expr, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "connect"
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "sqlite3"
                for item in node.items
            ):
                problems.append(f"{rel}:{node.lineno}")
    return problems


def test_no_sqlite_connection_is_left_open_by_a_with_block():
    problems = _unclosed_sqlite_with_blocks(_product_sources())
    assert not problems, (
        "`with sqlite3.connect(...)` does not close the connection; wrap it in\n"
        "contextlib.closing(...) or close it in a finally:\n  " + "\n  ".join(problems)
    )


def test_unclosed_sqlite_with_blocks_are_caught():
    """Negative control: the old copier line is flagged, closing() is not."""
    planted = {
        "x.py": textwrap.dedent(
            """
            import sqlite3
            from contextlib import closing
            def bad(a, b):
                with sqlite3.connect(a) as s, sqlite3.connect(b) as d:
                    s.backup(d)
            def good(a):
                with closing(sqlite3.connect(a)) as c:
                    c.execute("select 1")
            """
        )
    }
    assert _unclosed_sqlite_with_blocks(planted) == ["x.py:5"]


def _returns_raw_connection(fn: ast.AST) -> bool:
    """True when *fn* returns ``sqlite3.connect(...)``'s result unwrapped."""
    raw_names: set[str] = set()
    for node in ast.walk(fn):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr == "connect"
            and isinstance(node.value.func.value, ast.Name)
            and node.value.func.value.id == "sqlite3"
        ):
            raw_names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    for node in ast.walk(fn):
        if isinstance(node, ast.Return) and node.value is not None:
            v = node.value
            if isinstance(v, ast.Name) and v.id in raw_names:
                return True
            if (
                isinstance(v, ast.Call) and isinstance(v.func, ast.Attribute)
                and v.func.attr == "connect" and isinstance(v.func.value, ast.Name)
                and v.func.value.id == "sqlite3"
            ):
                return True
    return False


def _raw_connections_used_as_context(sources: dict[str, str]) -> list[str]:
    """``with self._connect() as conn:`` where ``_connect`` returns a raw
    connection — the same commit-but-never-close as ``with sqlite3.connect()``,
    one call away. Checked per module (openers are private to their store)."""
    problems: list[str] = []
    for rel, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        openers = {
            node.name for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and _returns_raw_connection(node)
        }
        if not openers:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.With, ast.AsyncWith)):
                continue
            for item in node.items:
                call = item.context_expr
                if not isinstance(call, ast.Call):
                    continue
                name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
                if name in openers:
                    problems.append(f"{rel}:{node.lineno} with {name}()")
                    break
    return problems


def test_no_raw_connection_opener_is_used_as_a_context():
    problems = _raw_connections_used_as_context(_product_sources())
    assert not problems, (
        "A function returning a raw sqlite3 connection is used in a `with`\n"
        "block, which commits and never closes. Return\n"
        "kazma_core.db.sqlite_session.committed_and_closed(conn) instead:\n  "
        + "\n  ".join(problems)
    )


def test_a_raw_connection_opener_used_as_a_context_is_caught():
    """Negative control: the pre-2026-09-25 store shape, and its fix."""
    planted = {
        "bad.py": textwrap.dedent(
            """
            import sqlite3
            class Store:
                def _connect(self):
                    conn = sqlite3.connect(self.path)
                    return conn
                def read(self):
                    with self._connect() as conn:
                        return conn.execute("select 1").fetchone()
            """
        ),
        "good.py": textwrap.dedent(
            """
            import sqlite3
            from kazma_core.db.sqlite_session import committed_and_closed
            class Store:
                def _connect(self):
                    conn = sqlite3.connect(self.path)
                    return committed_and_closed(conn)
                def read(self):
                    with self._connect() as conn:
                        return conn.execute("select 1").fetchone()
            """
        ),
    }
    assert _raw_connections_used_as_context(planted) == ["bad.py:8 with _connect()"]


def test_cwd_relative_store_paths_are_caught():
    """Negative control: the per-tenant checkpoint line, and its fallback form."""
    planted = {
        "x.py": textwrap.dedent(
            """
            from pathlib import Path
            def saver(t):
                return Path("kazma-data") / f"checkpoints_{t}.db"
            def fallback():
                try:
                    from kazma_core.paths import data_dir
                    return data_dir() / "cron.db"
                except Exception:
                    return Path("kazma-data") / "cron.db"
            DEFAULT = "kazma-data/sessions.db"
            """
        )
    }
    problems = _cwd_relative_store_paths(planted)
    assert "x.py:4" in problems, problems
    assert "x.py:11" in problems, problems
    assert not any(p.endswith(":10") for p in problems), "an except-fallback was flagged"
    # ...which is the next gate's job, not this one's.
    assert _data_dir_rederived_in_except(planted) == ["x.py:9"]


# ── 8. no except-branch re-derives the data dir from the CWD ─────────────

#: Files allowed to keep one, and why. Keep it this short.
_EXCEPT_FALLBACK_ALLOWED = {
    # The updater replaces the package it runs from; mid-update kazma_core may
    # not import. Its `cwd` argument is the checkout being updated, so the
    # fallback names that install's own kazma-data, not wherever it started.
    "kazma-cli/kazma_cli/update.py",
}


def _data_dir_rederived_in_except(sources: dict[str, str]) -> list[str]:
    """``except: return Path.cwd() / "kazma-data" / ...`` — any path, any store.

    Gate 7 exempted these as "the data dir itself failed". Swept 2026-09-25:
    there were sixteen, and not one was a real fallback. ``data_dir()`` fails
    only when it cannot create the directory. The literal then resolved
    against the process CWD, so it named a DIFFERENT place: a second
    ``settings.db`` (ConfigStore and WorkspaceStore), a document store the
    backup never copies, a research-session DB, a workspace sandbox the IDE
    used while the chat tools used another, a sandbox mailbox, and in the
    database client a CWD-relative root added to a path ALLOWLIST on the
    error path. The honest behaviour is to raise, deny, or fall back to
    something that is not a store (a restart log goes to the temp dir).
    """
    problems: list[str] = []
    for rel, text in sources.items():
        if rel.replace("\\", "/") in _EXCEPT_FALLBACK_ALLOWED:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for handler in ast.walk(tree):
            if not isinstance(handler, ast.ExceptHandler):
                continue
            if any(
                isinstance(n, ast.Constant) and isinstance(n.value, str)
                and n.value.replace("\\", "/").split("/", 1)[0] == "kazma-data"
                for n in ast.walk(handler)
            ):
                problems.append(f"{rel}:{handler.lineno}")
    return sorted(set(problems))


def test_no_except_branch_rederives_the_data_dir():
    problems = _data_dir_rederived_in_except(_product_sources())
    assert not problems, (
        "An except-branch builds a path from the literal 'kazma-data', relative to\n"
        "wherever the process started. When data_dir() fails that is a different\n"
        "directory, not a fallback: raise, deny, or use a non-store location.\n  "
        + "\n  ".join(problems)
    )


def test_except_rederivation_is_caught_and_the_allowlist_is_honoured():
    """Negative control, plus: the one allowed file is really exempt."""
    planted = {
        "a.py": textwrap.dedent(
            """
            from pathlib import Path
            def root():
                try:
                    from kazma_core.paths import data_dir
                    return data_dir() / "workspace"
                except OSError:
                    return Path.cwd() / "kazma-data" / "workspace"
            """
        ),
        "kazma-cli/kazma_cli/update.py": textwrap.dedent(
            """
            from pathlib import Path
            def state(cwd):
                try:
                    from kazma_core.paths import data_dir
                    return data_dir()
                except ImportError:
                    return Path(cwd) / "kazma-data"
            """
        ),
    }
    assert _data_dir_rederived_in_except(planted) == ["a.py:7"]


# ── 9. no path joins the process working directory with "kazma-data" ─────


def _cwd_joined_with_data_dir(sources: dict[str, str]) -> list[str]:
    """``Path.cwd() / "kazma-data" / ...`` anywhere -- not only in an except.

    Gate 7 catches such a path when it names a database, gate 8 when it sits
    in an ``except``. The workspace router's "no workspaces left" branch did
    neither -- ``Path.cwd() / "kazma-data" / "workspace"`` in plain code --
    and pinned the agent's tools to a sandbox that depended on where the
    process started (2026-09-30), the exact bug ``default_sandbox_root()``
    documents as removed. Any path that joins the CWD with the data dir's
    name is that bug: use ``kazma_core.paths.data_dir()`` or the binding.
    """

    def is_cwd_call(n: ast.AST) -> bool:
        return isinstance(n, ast.Call) and (
            (isinstance(n.func, ast.Attribute) and n.func.attr in ("cwd", "getcwd"))
            or (isinstance(n.func, ast.Name) and n.func.id == "getcwd")
        )

    def is_data_dir_literal(n: ast.AST) -> bool:
        return (
            isinstance(n, ast.Constant) and isinstance(n.value, str)
            and n.value.replace("\\", "/").split("/", 1)[0] == "kazma-data"
        )

    problems: set[str] = set()
    for rel, text in sources.items():
        if rel.replace("\\", "/") in _EXCEPT_FALLBACK_ALLOWED:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.BinOp, ast.Call)):
                continue
            inner = list(ast.walk(node))
            if any(is_cwd_call(n) for n in inner) and any(is_data_dir_literal(n) for n in inner):
                problems.add(f"{rel}:{node.lineno}")
    return sorted(problems)


def test_no_path_joins_the_working_directory_with_the_data_dir():
    problems = _cwd_joined_with_data_dir(_product_sources())
    assert not problems, (
        "A path joins the process working directory with 'kazma-data'. Started\n"
        "from another directory, it names a different place than the data dir:\n  "
        + "\n  ".join(problems)
    )


def test_cwd_joined_with_data_dir_is_caught():
    """Negative control: the router's old line and its os.path spelling."""
    planted = {
        "a.py": textwrap.dedent(
            """
            from pathlib import Path
            def fallback():
                return Path.cwd() / "kazma-data" / "workspace"
            """
        ),
        "b.py": textwrap.dedent(
            """
            import os
            ROOT = os.path.join(os.getcwd(), "kazma-data")
            """
        ),
        "c.py": textwrap.dedent(
            """
            from pathlib import Path
            from kazma_core.paths import data_dir
            HERE = Path.cwd()
            SANDBOX = data_dir() / "workspace"
            """
        ),
    }
    assert _cwd_joined_with_data_dir(planted) == ["a.py:4", "b.py:3"]


# ── 10. the data dir's other entries: declared, and carried by one rule ──


def _data_dir_call_names(tree: ast.Module) -> set[str]:
    """Names that call up the data dir in a module: data_dir, its aliases, wrappers."""
    names = {"data_dir"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "kazma_core.paths":
            names.update(a.asname or a.name for a in node.names if a.name == "data_dir")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.endswith(
            "data_dir"
        ):
            names.add(node.name)
    return names


def _is_data_dir_expr(node: ast.AST, calls: set[str], bound: set[str]) -> bool:
    if isinstance(node, ast.Name):
        return node.id in bound
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name) and func.id in calls:
        return True
    if isinstance(func, ast.Attribute) and func.attr == "data_dir":
        return True
    if isinstance(func, ast.Name) and func.id in ("Path", "str") and node.args:
        return _is_data_dir_expr(node.args[0], calls, bound)
    if isinstance(func, ast.Attribute) and func.attr in ("resolve", "absolute", "expanduser"):
        return _is_data_dir_expr(func.value, calls, bound)
    return False


def _names_bound_to_the_data_dir(
    nodes: list[ast.AST], calls: set[str], start: set[str]
) -> set[str]:
    """Names assigned the data dir in a scope (``root = data_dir()``), to a fixpoint."""
    bound = set(start)
    assigns = [
        n for n in nodes if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None
    ]
    changed = True
    while changed:
        changed = False
        for node in assigns:
            if not _is_data_dir_expr(node.value, calls, bound):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id not in bound:
                    bound.add(target.id)
                    changed = True
    return bound


def _entry_named(node: ast.AST, consts: dict[str, str]) -> str | None:
    """The data-dir entry a joined path names: its first component, ``*`` for a hole."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        text = node.value
    elif isinstance(node, ast.Name) and node.id in consts:
        text = consts[node.id]
    elif isinstance(node, ast.JoinedStr):
        text = "".join(v.value if isinstance(v, ast.Constant) else "*" for v in node.values)
    else:
        return None  # a variable: the name is decided elsewhere
    return text.replace(chr(92), "/").lstrip("/").split("/", 1)[0] or None


def _data_dir_joins(nodes, calls, bound, consts):
    for node in nodes:
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, ast.Div)
            and _is_data_dir_expr(node.left, calls, bound)
        ):
            yield node.lineno, _entry_named(node.right, consts)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            func = node.func
            if (
                func.attr == "joinpath"
                and node.args
                and _is_data_dir_expr(func.value, calls, bound)
            ):
                yield node.lineno, _entry_named(node.args[0], consts)
            elif (
                func.attr == "join"
                and len(node.args) >= 2
                and _is_data_dir_expr(node.args[0], calls, bound)
            ):
                yield node.lineno, _entry_named(node.args[1], consts)


def _data_dir_entries_named(sources: dict[str, str]) -> list[tuple[str, str]]:
    """``(file:line, entry)`` for each place product code puts something in the data dir.

    Read from the source: ``<data dir> / "name"``, ``.joinpath("name")`` and
    ``os.path.join(<data dir>, "name")``, where the data dir is a call to
    ``data_dir`` (by any alias or wrapper), ``Path()`` of one, or a name
    assigned one in the same scope or at module level. A name given as a
    module constant is resolved; an f-string's holes become ``*``.
    """
    found: set[tuple[str, int, str]] = set()
    for rel, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        calls = _data_dir_call_names(tree)
        consts = {
            target.id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        top = [
            n
            for stmt in tree.body
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            for n in ast.walk(stmt)
        ]
        module_bound = _names_bound_to_the_data_dir(top, calls, set())
        scopes = [(top, module_bound)]
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nodes = list(ast.walk(fn))
                scopes.append((nodes, _names_bound_to_the_data_dir(nodes, calls, module_bound)))
        for nodes, bound in scopes:
            for lineno, entry in _data_dir_joins(nodes, calls, bound, consts):
                if entry:
                    found.add((rel, lineno, entry))
    return [(f"{rel}:{line}", entry) for rel, line, entry in sorted(found)]


def _undeclared_data_dir_entries(sources: dict[str, str]) -> list[str]:
    from kazma_core.store_registry import _data_dir_entry

    problems = []
    for where, entry in _data_dir_entries_named(sources):
        if DB_TAIL.search(re.sub(r"-(wal|shm|journal)$", "", entry)):
            continue  # a database: gate 1 judges it against STORES
        if _data_dir_entry(entry) is None:
            problems.append(f"{where} puts {entry!r} in the data dir")
    return problems


def test_every_entry_put_in_the_data_dir_is_declared():
    problems = _undeclared_data_dir_entries(_product_sources())
    assert not problems, (
        "Something Kazma keeps in the data dir that is not declared: a migration\n"
        "bundle would carry it as the operator's own file, or leave it behind,\n"
        "with nobody having decided. Declare it in DATA_DIR_ENTRIES\n"
        "(kazma_core/store_registry.py) with how it crosses machines:\n  "
        + "\n  ".join(problems)
    )


def test_undeclared_data_dir_entries_are_caught():
    """Negative control: each way of putting a new entry in the data dir."""
    planted = {
        "a.py": textwrap.dedent(
            """
            import os
            from pathlib import Path
            from kazma_core.paths import data_dir
            from kazma_core.paths import data_dir as _dd
            _NAME = "constant_cache.json"
            DIRECT = data_dir() / "new_folder" / "x"
            ALIASED = _dd() / "aliased.json"
            JOINED = os.path.join(data_dir(), "joined_thing")
            def f(n):
                root = Path(data_dir())
                return root / f"tmp-{n}" / "y", root.joinpath("joinpath_thing"), root / _NAME
            KNOWN = data_dir() / "attachments" / "shared"
            STORE = data_dir() / "some_store.db"
            """
        ),
    }
    assert _undeclared_data_dir_entries(planted) == [
        "a.py:7 puts 'new_folder' in the data dir",
        "a.py:8 puts 'aliased.json' in the data dir",
        "a.py:9 puts 'joined_thing' in the data dir",
        "a.py:12 puts 'constant_cache.json' in the data dir",
        "a.py:12 puts 'joinpath_thing' in the data dir",
        "a.py:12 puts 'tmp-*' in the data dir",
    ]


def test_every_data_dir_entry_says_how_it_crosses_machines():
    from kazma_core.store_registry import DATA_DIR_ENTRIES, MIGRATION_DISPOSITIONS

    for name, entry in DATA_DIR_ENTRIES.items():
        assert entry.holds, name
        assert entry.migration in MIGRATION_DISPOSITIONS, (name, entry.migration)
        if entry.migration != "bundle":
            assert entry.reason, f"{name}: say why it does not travel in a bundle"
        if entry.state:
            assert entry.migration == "bundle", f"{name}: state that stays behind is not state"


def test_what_a_bundle_carries_from_the_data_dir():
    """The rule name by name: state always, files unless lean, the rest never."""
    from kazma_core.store_registry import carried_in_bundle

    for name in ("swarm_registry.json", "swarm_templates.json"):
        assert carried_in_bundle(name) and carried_in_bundle(name, lean=True), name
    for name in ("workspace", "attachments", "images", "branding", "notes.md"):
        assert carried_in_bundle(name), name
        assert not carried_in_bundle(name, lean=True), name
    for name in (
        "install_id", "backups", "vector_memory", "code-index", "document-store",
        ".migrate-backup-1789", ".swarm_registry.json.1.2.tmp", "kazma.log",
        "update-state.json", "agent_evolution.json.migrated", "vault.db",
        "chat_sessions.db", "memory_state.db-wal", "x_posts.sqlite3", "", "..",
    ):
        assert not carried_in_bundle(name), name


def test_a_migration_carries_the_data_dir_and_keeps_the_targets_own(tmp_path):
    """Export a data dir holding every kind of entry, import it over a target.

    The registry's workers, the default workspace and the operator's own
    folder arrive; the target keeps its identity, and a file of the target's
    that the bundle replaces is kept in the pre-import backup.
    """
    src, dst = tmp_path / "src" / "kazma-data", tmp_path / "dst" / "kazma-data"
    bundle, lean = tmp_path / "bundle.zip", tmp_path / "lean.zip"
    base = {k: v for k, v in os.environ.items() if not k.startswith("KAZMA_")}
    base.update({"KAZMA_DB_BACKEND": "sqlite", "KAZMA_VAULT_KEY": "test-only-not-a-secret"})
    for rel, text in {
        "branding/logo.txt": "source logo",
        "workspace/notes.md": "carried note",
        "workspace/app/node_modules/pkg/index.js": "installed again, not carried",
        "install_id": "a" * 32,
        "backups/old.txt": "this machine's backup",
        "vector_memory/index.bin": "rebuilt",
        ".migrate-backup-1/x.txt": "an old import's backup",
        "kazma.log": "a log",
        ".install_id.1.tmp": "half written",
    }.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_text(text, encoding="utf-8")
    for rel, text in {
        "install_id": "b" * 32,
        "branding/logo.txt": "target logo",
        "branding/other.txt": "the target's own",
    }.items():
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        (dst / rel).write_text(text, encoding="utf-8")

    out = _run(
        f"""
        import json, sqlite3, zipfile
        from kazma_core.paths import data_dir
        from kazma_core.swarm.registry import WorkerEntry, WorkerRegistry
        WorkerRegistry().register(WorkerEntry(name="carried-worker", expertise=["research"]))
        # An installation holds a store; the exporter refuses a folder with
        # none (FA-252).
        c = sqlite3.connect(str(data_dir() / "agent_artifacts.db")); c.execute("CREATE TABLE t (v)"); c.commit(); c.close()
        from kazma_core.migration.exporter import export_bundle
        full = zipfile.ZipFile(export_bundle({str(bundle)!r})).namelist()
        thin = zipfile.ZipFile(export_bundle({str(lean)!r}, include_assets=False)).namelist()
        print(json.dumps({{"full": full, "lean": thin}}))
        """,
        {**base, "KAZMA_DATA_DIR": str(src)},
        tmp_path,
    )
    names = json.loads(out.strip().splitlines()[-1])
    assert {n for n in names["full"] if n.startswith("assets/")} == {
        "assets/swarm_registry.json",
        "assets/branding/logo.txt",
        "assets/workspace/notes.md",
    }, names["full"]
    assert {n for n in names["lean"] if n.startswith("assets/")} == {
        "assets/swarm_registry.json"
    }, names["lean"]

    out = _run(
        f"""
        import json
        from kazma_core.migration.importer import import_bundle
        r = import_bundle({str(bundle)!r}, target_workspace_root={str(tmp_path / "ws")!r})
        from kazma_core.swarm.registry import WorkerRegistry
        print(json.dumps({{
            "ok": r.ok, "errors": r.errors, "restored": r.files_restored,
            "backup": r.backup_path,
            "workers": [w.name for w in WorkerRegistry().list_all()],
        }}))
        """,
        {**base, "KAZMA_DATA_DIR": str(dst)},
        tmp_path,
    )
    report = json.loads(out.strip().splitlines()[-1])
    assert report["ok"], report["errors"]
    assert report["workers"] == ["carried-worker"]
    assert {"swarm_registry.json", "branding/", "workspace/"} <= set(report["restored"])
    assert (dst / "install_id").read_text(encoding="utf-8") == "b" * 32
    assert (dst / "branding" / "logo.txt").read_text(encoding="utf-8") == "source logo"
    assert (dst / "branding" / "other.txt").read_text(encoding="utf-8") == "the target's own"
    assert (dst / "workspace" / "notes.md").read_text(encoding="utf-8") == "carried note"
    kept = Path(report["backup"]) / "files" / "branding" / "logo.txt"
    assert kept.read_text(encoding="utf-8") == "target logo"
    for rel in ("backups/old.txt", "vector_memory/index.bin", "kazma.log", ".install_id.1.tmp"):
        assert not (dst / rel).exists(), rel


def test_a_bundle_cannot_plant_what_the_target_keeps_for_itself(tmp_path):
    """The importer asks the exporter's question again of every name a bundle holds."""
    from kazma_core.migration.importer import ImportReport, _restore_data_dir_files

    staged, target = tmp_path / "assets", tmp_path / "data"
    for rel, text in {
        "install_id": "c" * 32,
        "vault.db": "not a vault",
        "backups/planted.txt": "x",
        "branding/logo.txt": "carried",
    }.items():
        (staged / rel).parent.mkdir(parents=True, exist_ok=True)
        (staged / rel).write_text(text, encoding="utf-8")
    target.mkdir()
    report = ImportReport()
    failures = _restore_data_dir_files(
        staged, target, tmp_path / "kept", report, lambda _msg: None
    )
    assert failures == []
    restored = sorted(
        p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
    )
    assert restored == ["branding/logo.txt"]
    assert len(report.warnings) == 3, report.warnings


def test_an_unreadable_file_is_named_and_the_bundle_refused(tmp_path, monkeypatch):
    """A file the export cannot read goes in the manifest, which verify refuses."""
    from kazma_core.migration import exporter
    from kazma_core.migration.bundle import BUNDLE_VERSION, Manifest

    data = tmp_path / "data"
    (data / "branding").mkdir(parents=True)
    (data / "branding" / "a.txt").write_text("a", encoding="utf-8")
    (data / "branding" / "b.txt").write_text("b", encoding="utf-8")
    real_copy = exporter.shutil.copy2

    def copy2(src, dest, *args, **kwargs):
        if Path(src).name == "b.txt":
            raise PermissionError(13, "Permission denied")
        return real_copy(src, dest, *args, **kwargs)

    monkeypatch.setattr(exporter.shutil, "copy2", copy2)
    manifest = Manifest(bundle_version=BUNDLE_VERSION)
    exporter._export_data_dir_files(
        data, tmp_path / "out", manifest, lambda _msg: None,
        lean=False, skip=tmp_path / "bundle.zip",
    )
    error = manifest.table_counts["_files"]["error"]
    assert "branding/b.txt (Permission denied)" in error, error
    assert (tmp_path / "out" / "branding" / "a.txt").is_file()


# ── 11. an archive of the stores is a store; no grant opens Kazma's folders ──
#
# 2026-12: ``kazma-data/backups/universal/<ts>.zip`` (the universal backup's
# download archive: the vault and its key) was any file. Under the data dir
# only a database counted, so one approved ``shell_exec unzip`` card that
# named only the ``.zip`` and ``file_read`` printed the extracted ``.env``;
# ``cp <zip> research/x.zip`` and ``file_read(<zip>)`` were open too. And a
# ``request_path_access`` card offered read access to ``kazma-data`` itself
# (live 2026-12-06).

_TS = "20261201-030000"


def _backup_members() -> dict[str, bytes]:
    return {
        f"{_TS}/.env": b"KAZMA_VAULT_KEY=demo-vault-key-not-real\n",
        f"{_TS}/settings.db": b"SQLite format 3\x00" + b"\x00" * 84,
    }


def _plant_zip(path: Path, members: dict[str, bytes]) -> Path:
    import zipfile

    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, body in members.items():
            zf.writestr(name, body)
    return path


def _plant_tar(path: Path, members: dict[str, bytes]) -> Path:
    import io
    import tarfile

    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as tf:
        for name, body in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tf.addfile(info, io.BytesIO(body))
    return path


def _shell(command: str, cwd: Path) -> str | None:
    """``shell_exec``'s check of what *command* opens, as it runs and before
    its card (``safety/shell_paths.path_refusal``)."""
    from kazma_core.safety.shell_arguments import program_name, split_command_line, split_subcommand
    from kazma_core.safety.shell_paths import path_candidates, path_refusal

    words = split_command_line(command)
    binary, rest = program_name(words[0]), words[1:]
    _index, sub = split_subcommand(binary, rest)
    return path_refusal(binary, sub, rest, path_candidates(binary, rest), cwd)


def test_the_universal_backup_archive_is_refused_at_every_door(data):
    from kazma_core.store_registry import is_kazma_store

    archive = _plant_zip(data / "backups" / "universal" / f"{_TS}.zip", _backup_members())
    assert is_kazma_store(archive)
    doors = _doors(archive)
    open_doors = [d for d, verdict in doors.items() if not verdict]
    assert not open_doors, f"open through {open_doors}"
    assert "file tools may not open it" in str(doors["file_read"]), doors["file_read"]
    assert "the universal backup" in str(doors["file_read"]), doors["file_read"]
    assert "request_path_access" not in str(doors["file_read"])
    work = data.parent
    rel = archive.relative_to(work).as_posix()
    for command in (f"unzip {rel} -d out", f"unzip -p {rel}", f"cp {rel} research/x.zip", f"cat {rel}",
                    "grep -r -a KAZMA_VAULT_KEY kazma-data/backups"):
        assert _shell(command, work), command
    assert not (work / "out").exists() and not (work / "research").exists()


def test_a_copy_of_the_archive_outside_the_data_dir_is_never_extracted(data):
    """A copy that left the data dir (downloaded, or copied before 2026-12) is
    judged by what it holds: unzip, tar and gunzip refuse it, a listing of
    its names does not (``tar -x`` is refused by shell_exec's options
    already: ``--extract`` is the form that runs)."""
    work = data.parent
    _plant_zip(work / "copy.zip", _backup_members())
    _plant_tar(work / "copy.tar.gz", _backup_members())
    import gzip

    (work / "vault.db.gz").write_bytes(gzip.compress(b"SQLite format 3\x00"))
    for command in ("unzip copy.zip -d out", "unzip -o copy.zip", "unzip -p copy.zip",
                    "tar --extract -f copy.tar.gz -C out", "tar --get -z -f copy.tar.gz",
                    "tar --extract --file=copy.tar.gz",
                    "gunzip vault.db.gz", "gzip -d -c vault.db.gz"):
        refused = _shell(command, work)
        assert refused and "Kazma's own" in refused, (command, refused)
    assert _shell("unzip -l copy.zip", work) is None
    assert _shell("tar -t -f copy.tar.gz", work) is None
    assert not (work / "out").exists()


def test_an_archive_of_the_users_own_is_extracted(data):
    """Negative control: a project's archive, with a database of a generic
    name, is the user's: every extractor runs it."""
    work = data.parent
    own = {"site/index.html": b"<p>hi</p>", "site/app.db": b"SQLite format 3\x00", "site/.env.example": b"X=1"}
    _plant_zip(work / "site.zip", own)
    _plant_tar(work / "site.tar.gz", own)
    for command in ("unzip site.zip -d out", "tar --extract -f site.tar.gz -C .", "cp site.zip site-copy.zip"):
        assert _shell(command, work) is None, command


def test_control_the_old_location_rule_missed_the_archive(data):
    """Negative control: until 2026-12 a file under the data dir counted only
    as a database (by suffix, a copy's name, or the SQLite header)."""
    from kazma_core.store_registry import _DB_COPY_NAME, _DB_SUFFIXES, _has_sqlite_header

    archive = _plant_zip(data / "backups" / "universal" / f"{_TS}.zip", _backup_members())
    name = archive.name.lower()
    assert not (name.endswith(_DB_SUFFIXES) or _DB_COPY_NAME.search(name) or _has_sqlite_header(archive))


def test_a_migration_bundle_is_a_store_wherever_it_is(data):
    from kazma_core.store_registry import carries_kazma_name, is_kazma_store, kazma_member

    bundle = _plant_zip(data.parent / "kazma-bundles" / f"kazma-bundle-{_TS}.zip", {"meta.env": b"K=v"})
    assert is_kazma_store(bundle)
    assert _shell(f"unzip {bundle} -d out", data.parent)
    assert carries_kazma_name("x/vault.db") and carries_kazma_name("memory_state.db.pre_relabel")
    assert carries_kazma_name("kazma-bundle-1.zip") and carries_kazma_name("restic.pass")
    assert not carries_kazma_name("sessions.db") and not carries_kazma_name(".env.example")
    assert kazma_member(["a/readme.md", "b/.env", "c/settings.db"]) == "b/.env"
    assert kazma_member(["a/readme.md"]) is None


def test_kazmas_folders_are_whole_and_a_persons_folders_are_theirs(data):
    """Every file under the data dir is Kazma's (logs, the settings' snapshot
    for a write, the install id), but the person's own folders: the coding
    sandbox, the images and documents made for them, a space's files."""
    from kazma_core.store_registry import is_kazma_store

    for rel in ("kazma.log", "install_id", "history_import/export.json", "backups/pg/dump.sql",
                ".migrate-staging/meta.txt", "knowledge_provenance/lib/page.txt"):
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_text("x", encoding="utf-8")
        assert is_kazma_store(data / rel), rel
    for rel in ("workspace/notes.md", "workspace/app.db", "images/cat.png", "documents/report.pdf",
                "exports/chat.md", "attachments/upload.txt"):
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_text("x", encoding="utf-8")
        assert not is_kazma_store(data / rel), rel
    (data / "images" / "copy.db").write_bytes(b"")
    assert is_kazma_store(data / "images" / "copy.db")  # a database there is still Kazma's
    # Kazma's configuration there: read, never written (section 62).
    (data / "swarm_templates.json").write_text("{}", encoding="utf-8")
    assert not is_kazma_store(data / "swarm_templates.json")
    assert is_kazma_store(data / "swarm_templates.json", write=True)


def test_kazmas_home_is_whole_but_its_skill_folders_are_read(data, tmp_path, monkeypatch):
    from kazma_core.store_registry import is_kazma_store

    home = tmp_path / "home"
    monkeypatch.setenv("KAZMA_USER_HOME", str(home))
    for rel in ("guard.log", "preferences.json", "themes/dark.json"):
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text("x", encoding="utf-8")
        assert is_kazma_store(home / rel), rel
    skill = home / "agent-skills" / "demo" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: demo\n---\n", encoding="utf-8")
    assert not is_kazma_store(skill)
    assert is_kazma_store(skill, write=True)
    (skill.parent / "restic.pass").write_text("x", encoding="utf-8")
    assert is_kazma_store(skill.parent / "restic.pass")


def test_no_grant_and_no_card_for_kazmas_folders(data):
    """Every door that asks for a folder: the check before the card, the
    tool, the Settings' extra folders. A folder of the user's passes."""
    import asyncio

    from kazma_core.agent.tool_builtins.filesystem import _request_path_access_sync
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.safety.call_preflight import PREFLIGHT_TOOLS, call_refusal
    from kazma_core.workspace.path_grants import grant_refusal, set_durable_roots

    assert "request_path_access" in PREFLIGHT_TOOLS
    for folder in (data, data / "backups", data / "backups" / "universal" / f"{_TS}.zip"):
        folder.parent.mkdir(parents=True, exist_ok=True)
        for mode in ("read", "write"):
            assert grant_refusal(str(folder), mode), (folder, mode)
            before_card = asyncio.run(call_refusal("request_path_access", {"path": str(folder), "mode": mode}))
            assert before_card and "Kazma's own folders" in before_card, before_card
            with pytest.raises(RefusedBeforeEffect):
                _request_path_access_sync(str(folder), mode, "session", "")
    (data / "backups").mkdir(exist_ok=True)
    with pytest.raises(ValueError, match="Kazma's own folders"):
        set_durable_roots([{"path": str(data / "backups"), "mode": "read"}])
    mine = data.parent / "docs"
    mine.mkdir()
    assert grant_refusal(str(mine)) is None
    assert grant_refusal(str(data / "workspace")) is None  # the coding sandbox is the user's
    assert asyncio.run(call_refusal("request_path_access", {"path": str(mine)})) is None
    assert asyncio.run(call_refusal("request_path_access", {})) is None  # the tool says a path is needed


def _grant_writers_unasked(sources: dict[str, str]) -> list[str]:
    """Product functions that write a session grant without asking
    ``grant_refusal`` first (a durable root asks it inside ``set_durable_roots``)."""
    found: list[str] = []
    for path, source in sources.items():
        if "grant_session_path(" not in source:
            continue
        for fn in ast.walk(ast.parse(source)):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.name == "grant_session_path":
                continue
            called = {getattr(n.func, "id", getattr(n.func, "attr", ""))
                      for n in ast.walk(fn) if isinstance(n, ast.Call)}
            if "grant_session_path" in called and "grant_refusal" not in called:
                found.append(f"{path}:{fn.name}")
    return found


def test_every_grant_writer_asks_first():
    assert _grant_writers_unasked(_product_sources()) == []


def test_a_grant_writer_that_does_not_ask_is_caught():
    planted = {"kazma-core/kazma_core/x.py": (
        "def grant_for_chat(tid, path):\n"
        "    from kazma_core.workspace.path_grants import grant_session_path\n"
        "    return grant_session_path(tid, path)\n"
    )}
    assert _grant_writers_unasked(planted) == ["kazma-core/kazma_core/x.py:grant_for_chat"]
