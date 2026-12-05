"""A coroutine run from synchronous code runs where no event loop runs (2026-12-05).

The server starts through uvicorn's app factory: uvicorn's ``Server._serve``
(a coroutine) calls ``create_app()`` on the event loop's own thread while
that loop runs. Spaces' second lock armed there, inline, and its proof's
reference made LangGraph's checkpoint tables with ``asyncio.Runner``:
"Cannot run the event loop while another loop is running". On the live
install the lock never armed at a real start (5 Dec 2026, ref 3dfb88dc); the
command line's ``prove`` runs with no loop and held, and every test built the
app with none.

The same shape was in more of the product: ``asyncio.run`` behind a guard
that let it through, ``nest_asyncio`` patched into a running loop (the skill
wizard, the hub command, the memory backfill), a backup that scheduled its
upload on the very loop it then blocked (``universal._offsite_sync``), an
executor thread that carried none of the caller's context (the swarm's
routing). Now product code runs a coroutine from sync code through
``kazma_core.eventloop.run_coroutine_sync`` -- on this thread when no loop
runs here, else on a thread of its own, joined, the caller's context copied
in -- and the server's start arms the lock through ``run_where_no_loop``.

**The gate.** Every call in Kazma's packages that runs or makes an event loop
-- ``asyncio.run``, ``asyncio.Runner``, ``asyncio.new_event_loop`` (by any
name they are imported under), and a loop's ``run_until_complete`` or
``run_forever`` -- is found from the source, and is one of:

* the helper's own runner in ``kazma_core/eventloop.py``;
* in the ``kazma`` command's package (``kazma-cli``), which no other
  package imports: a command runs on its process's main thread, before any
  loop (checked);
* a declared entry point (:data:`ENTRY_POINTS`), with its reason: a module's
  ``main()`` that no other package calls (checked: no product module outside
  ``kazma-cli`` imports it), or a module's ``if __name__ == "__main__"``
  block;
* a declared loop of a thread of its own (:data:`LOOP_THREADS`), with its
  reason: a loop made for a thread that runs it, never run on the caller's
  (checked: ``new_event_loop`` only).

``scripts/`` are entry points by definition and are not scanned. A
declaration the source no longer has fails too. Negative controls: the
reference's old maker, each alias shape, a declared ``main`` a server module
imports, the command's package imported by the server.
"""

from __future__ import annotations

import ast
import asyncio
import contextvars
import functools
import inspect
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

#: The one runner: ``run_coroutine_sync``'s own ``asyncio.Runner``.
HELPER = "kazma-core/kazma_core/eventloop.py"

#: The ``kazma`` command's package: no other package imports it
#: (:func:`test_no_package_but_the_command_imports_it`).
COMMAND = "kazma-cli/kazma_cli/"

#: Entry points outside the command's package, and why no loop runs where
#: they are called.
ENTRY_POINTS: dict[str, str] = {
    "kazma-core/kazma_core/agent_runner.py::<main block>":
        "python -m kazma_core.agent_runner: the program's own loop, on its main thread",
    "kazma-core/kazma_core/mcp/server.py::main":
        "kazma mcp (kazma_cli.main) and python -m: the stdio server's loop, on the command's main thread",
    "kazma-core/kazma_core/observability/failover_drill.py::main":
        "python -m kazma_core.observability.failover_drill: the drill sweep runs it as a child process",
}

#: Loops made for a thread of their own, and the thread that runs them.
LOOP_THREADS: dict[str, str] = {
    "kazma-core/kazma_core/playwright_loop.py::_new_loop":
        "the browser loop: run_forever on its own daemon thread (kazma-playwright-loop, "
        "kazma-interactive-browser); work reaches it by run_coroutine_threadsafe",
}

#: What runs or makes a loop: functions of ``asyncio``, and a loop's methods.
_ASYNCIO_RUNNERS = frozenset({"run", "Runner", "new_event_loop"})
_LOOP_METHODS = frozenset({"run_until_complete", "run_forever"})
#: asyncio's own modules those functions live in, reached by their names too
#: (``asyncio.runners.run``, ``from asyncio import events``; the review of
#: 1146b4148: the gate knew ``asyncio`` alone).
_ASYNCIO_SUBMODULES = frozenset({"runners", "events"})
_ASYNCIO_MODULES = frozenset({"asyncio", *(f"asyncio.{sub}" for sub in _ASYNCIO_SUBMODULES)})


def _chain(func: ast.expr) -> list[str]:
    """``a.b.c`` as ``["a", "b", "c"]``; [] for anything not a dotted name."""
    parts: list[str] = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    return [func.id, *reversed(parts)] if isinstance(func, ast.Name) else []


def _listed() -> dict[str, str]:
    """Every product module, as git lists it (stage a new one first): the
    packages' tests (``kazma_ui_tests``, ``tests/``) are not the product."""
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--",
                            "kazma-*/kazma_*/*.py"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    return {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in sorted(set(names))
            if "/tests/" not in rel and not rel.split("/")[1].endswith("_tests") and (ROOT / rel).exists()}


@functools.lru_cache(maxsize=4096)
def _parsed(source: str) -> ast.Module:
    """*source* parsed once for every test of the file."""
    return ast.parse(source)


def _is_main_guard(node: ast.AST) -> bool:
    """``if __name__ == "__main__":``."""
    if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
        return False
    test = node.test
    sides = [test.left, *test.comparators]
    return (any(isinstance(s, ast.Name) and s.id == "__name__" for s in sides)
            and any(isinstance(s, ast.Constant) and s.value == "__main__" for s in sides))


def loop_calls(rel: str, source: str) -> list[tuple[str, str, int]]:
    """Each call in *source* that runs or makes an event loop: (where, what,
    line), *where* ``rel::Qual.name``, ``rel::<module>`` or ``rel::<main
    block>``. ``asyncio``'s functions by any name they are imported under,
    through ``asyncio`` or its ``runners`` and ``events`` (any such import
    names ``asyncio``, any loop method names itself)."""
    if "asyncio" not in source and not any(m in source for m in _LOOP_METHODS):
        return []
    tree = _parsed(source)
    modules: set[str] = set()  # names bound to asyncio or one of its modules
    bare: dict[str, str] = {}  # names bound to a runner itself
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            # ``import asyncio.runners`` binds ``asyncio``; ``as x`` binds x.
            modules |= {a.asname or a.name.split(".")[0] for a in node.names if a.name in _ASYNCIO_MODULES}
        elif isinstance(node, ast.ImportFrom) and node.module == "asyncio":
            modules |= {a.asname or a.name for a in node.names if a.name in _ASYNCIO_SUBMODULES}
            bare |= {a.asname or a.name: a.name for a in node.names if a.name in _ASYNCIO_RUNNERS}
        elif isinstance(node, ast.ImportFrom) and node.module in _ASYNCIO_MODULES:
            bare |= {a.asname or a.name: a.name for a in node.names if a.name in _ASYNCIO_RUNNERS}
    found: list[tuple[str, str, int]] = []

    def what(call: ast.Call) -> str:
        func = call.func
        if isinstance(func, ast.Attribute) and func.attr in _LOOP_METHODS:
            return func.attr
        chain = _chain(func)
        if len(chain) == 1 and chain[0] in bare:
            return f"asyncio.{bare[chain[0]]}"
        if (len(chain) >= 2 and chain[0] in modules and chain[-1] in _ASYNCIO_RUNNERS
                and all(part in _ASYNCIO_SUBMODULES for part in chain[1:-1])):
            return f"asyncio.{chain[-1]}"
        return ""

    def visit(node: ast.AST, qual: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, f"{qual}.{child.name}" if qual and not qual.startswith("<") else child.name)
                continue
            if not qual and _is_main_guard(child):
                visit(child, "<main block>")
                continue
            if isinstance(child, ast.Call):
                kind = what(child)
                if kind:
                    found.append((f"{rel}::{qual or '<module>'}", kind, child.lineno))
            visit(child, qual)

    visit(tree, "")
    return found


def undeclared(found: list[tuple[str, str, int]]) -> list[str]:
    """The calls of *found* that are none of the four kinds."""
    out: list[str] = []
    for where, kind, line in found:
        rel, qual = where.split("::", 1)
        if rel == HELPER and qual.startswith("run_coroutine_sync"):
            continue
        if rel.startswith(COMMAND) or where in ENTRY_POINTS:
            continue
        if where in LOOP_THREADS and kind == "asyncio.new_event_loop":
            continue
        out.append(f"{where} line {line}: {kind}")
    return out


def _module_of(rel: str) -> str:
    return ".".join(rel.removesuffix(".py").split("/")[1:]).removesuffix(".__init__")


def entry_callers(sources: dict[str, str], module: str) -> list[str]:
    """Product modules outside the command's package that reach *module*'s
    ``main``: by ``from module import main``, or ``<name>.main`` on a name
    *module* is imported as."""
    parent, _, leaf = module.rpartition(".")
    out: list[str] = []
    for rel, source in sources.items():
        if rel.startswith(COMMAND) or _module_of(rel) == module or leaf not in source:
            continue
        tree = _parsed(source)
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == module:
                if any(a.name in ("main", "*") for a in node.names):
                    out.append(rel)
            elif isinstance(node, ast.ImportFrom) and node.module == parent:
                names |= {a.asname or a.name for a in node.names if a.name == leaf}
            elif isinstance(node, ast.Import):
                names |= {a.asname for a in node.names if a.name == module and a.asname}
        if names and any(isinstance(n, ast.Attribute) and n.attr == "main" and isinstance(n.value, ast.Name)
                         and n.value.id in names for n in ast.walk(tree)):
            out.append(rel)
    return sorted(set(out))


def command_importers(sources: dict[str, str]) -> list[str]:
    """Product modules outside the command's package that import it."""
    out: list[str] = []
    for rel, source in sources.items():
        if rel.startswith(COMMAND) or "kazma_cli" not in source:
            continue
        for node in ast.walk(_parsed(source)):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "import_module":
                names = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            if any(n == "kazma_cli" or n.startswith("kazma_cli.") for n in names):
                out.append(rel)
                break
    return out


#: The helpers that wait for a whole loop of their own: never called from
#: an async body, which awaits the coroutine (or ``asyncio.to_thread``).
_BLOCKING_HELPERS = frozenset({"run_coroutine_sync", "run_where_no_loop"})


def async_helper_calls(rel: str, source: str) -> list[str]:
    """Each call of :data:`_BLOCKING_HELPERS` made in an ``async def``'s own
    body (a sync function nested in it is not its body: what ``to_thread``
    runs), by any name it is imported under."""
    if not any(name in source for name in _BLOCKING_HELPERS):
        return []
    tree = _parsed(source)
    names = {name: name for name in _BLOCKING_HELPERS} | {
        a.asname: a.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        for a in node.names if a.asname and a.name in _BLOCKING_HELPERS}
    out: list[str] = []

    def body_calls(node: ast.AST, qual: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            if isinstance(child, ast.Call):
                func = child.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name in names:
                    out.append(f"{rel}::{qual} line {child.lineno}: {names[name]}")
            body_calls(child, qual)

    def visit(node: ast.AST, qual: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{qual}.{child.name}" if qual else child.name
                if isinstance(child, ast.AsyncFunctionDef):
                    body_calls(child, name)
                visit(child, name)
            else:
                visit(child, qual)

    visit(tree, "")
    return out


# ── the gate ─────────────────────────────────────────────────────────────


def test_every_loop_in_the_product_runs_where_no_loop_runs() -> None:
    sources = _listed()
    found = [call for rel, source in sources.items() for call in loop_calls(rel, source)]
    assert len(found) >= 15, f"the gate saw too few loops to be reading the product: {found}"
    wrong = undeclared(found)
    assert not wrong, (
        "a loop run from sync code where a loop may already run on the thread (uvicorn's factory calls "
        "create_app() on the server's loop): use kazma_core.eventloop.run_coroutine_sync, or declare an entry "
        "point or a loop thread with its reason:\n  " + "\n  ".join(wrong))
    seen = {where for where, _kind, _line in found}
    stale = sorted((set(ENTRY_POINTS) | set(LOOP_THREADS)) - seen)
    assert not stale, f"declared, and no longer in the source: {stale}"
    assert any(rel == HELPER for rel in (w.split('::')[0] for w in seen)), "the helper's own runner was not seen"


def test_no_package_but_the_command_imports_it() -> None:
    assert command_importers(_listed()) == []


def test_no_async_body_waits_for_a_loop_of_its_own() -> None:
    """The helpers make a sync call work where a loop runs; they do not
    take it off the loop. An async body awaits the coroutine instead."""
    found = [hit for rel, source in _listed().items() for hit in async_helper_calls(rel, source)]
    assert found == [], found


def test_the_async_body_gate_finds_a_planted_call() -> None:
    planted = ("from kazma_core.eventloop import run_coroutine_sync as rcs\n"
               "from kazma_core import eventloop\n"
               "async def route():\n"
               "    eventloop.run_coroutine_sync(work())\n"
               "    def in_a_thread():\n"
               "        return eventloop.run_coroutine_sync(work())\n"
               "    return await asyncio.to_thread(in_a_thread)\n"
               "class Tool:\n"
               "    async def call(self):\n"
               "        return eventloop.run_where_no_loop(blocking)\n"
               "def plain():\n"
               "    return eventloop.run_coroutine_sync(work())\n"
               "async def aliased():\n"
               "    return rcs(work())\n")
    rel = "kazma-ui/kazma_ui/planted.py"
    assert async_helper_calls(rel, planted) == [f"{rel}::route line 4: run_coroutine_sync",
                                                f"{rel}::Tool.call line 10: run_where_no_loop",
                                                f"{rel}::aliased line 14: run_coroutine_sync"]


def test_a_declared_main_is_called_by_no_other_package() -> None:
    sources = _listed()
    for where in ENTRY_POINTS:
        rel, qual = where.split("::", 1)
        assert qual in ("main", "<main block>"), where
        if qual == "main":
            assert entry_callers(sources, _module_of(rel)) == [], where


# ── its negative controls (§28) ──────────────────────────────────────────

#: The reference's maker before the fix (fa88f9afd): the live failure.
_OLD_MAKER = '''
import asyncio

def _make_checkpoints(dsn):
    async def _setup():
        saver = await open_postgres_checkpointer(dsn, max_size=2)
        await close_postgres_checkpointer(saver)
    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        runner.run(_setup())
'''


def test_the_gate_finds_the_old_maker() -> None:
    rel = "kazma-core/kazma_core/db/reference_schema.py"
    assert undeclared(loop_calls(rel, _OLD_MAKER)) == [f"{rel}::_make_checkpoints line 8: asyncio.Runner"]


def test_the_gate_finds_every_alias_and_place() -> None:
    planted = (
        "import asyncio as aio\n"
        "from asyncio import Runner as R, run as go, new_event_loop\n"
        "class Store:\n"
        "    def close(self):\n"
        "        aio.run(self.aclose())\n"
        "def nested(coro):\n"
        "    with R() as r:\n"
        "        return r.run(coro)\n"
        "def guarded(coro):\n"
        "    try:\n"
        "        aio.get_running_loop()\n"
        "    except RuntimeError:\n"
        "        return go(coro)\n"
        "def own(coro):\n"
        "    loop = new_event_loop()\n"
        "    return loop.run_until_complete(coro)\n"
        "aio.get_event_loop().run_forever()\n"
        "if __name__ == '__main__':\n"
        "    aio.run(main())\n"
    )
    rel = "kazma-ui/kazma_ui/planted.py"
    assert [(w, k) for w, k, _ in loop_calls(rel, planted)] == [
        (f"{rel}::Store.close", "asyncio.run"),
        (f"{rel}::nested", "asyncio.Runner"),
        (f"{rel}::guarded", "asyncio.run"),
        (f"{rel}::own", "asyncio.new_event_loop"),
        (f"{rel}::own", "run_until_complete"),
        (f"{rel}::<module>", "run_forever"),
        (f"{rel}::<main block>", "asyncio.run"),
    ]
    assert len(undeclared(loop_calls(rel, planted))) == 7, "nothing undeclared passes, a main block included"
    # The kinds the gate lets through, each only where it is declared.
    assert undeclared(loop_calls("kazma-cli/kazma_cli/planted.py", planted)) == []
    thread = "kazma-core/kazma_core/playwright_loop.py"
    made = "def _new_loop():\n    return asyncio.new_event_loop()\n"
    ran = "def _new_loop():\n    asyncio.new_event_loop().run_until_complete(x())\n"
    assert undeclared(loop_calls(thread, "import asyncio\n" + made)) == []
    assert undeclared(loop_calls(thread, "import asyncio\n" + ran)) == [
        f"{thread}::_new_loop line 3: run_until_complete"], "a loop thread's loop is never run on the caller's"
    assert undeclared(loop_calls(HELPER, "import asyncio\ndef other():\n    asyncio.run(x())\n")) == [
        f"{HELPER}::other line 3: asyncio.run"], "only the helper's own runner"


def test_the_gate_finds_asyncios_own_modules() -> None:
    """The review of 1146b4148: ``asyncio.runners`` and ``asyncio.events``
    reach the same runners, by every import shape; a name that is not
    asyncio's, and asyncio's other functions, are not taken for one."""
    planted = (
        "import asyncio.runners\n"
        "import asyncio.events as ev\n"
        "from asyncio import events, runners as rn\n"
        "from asyncio.runners import run as run_it, Runner\n"
        "from asyncio.events import new_event_loop as fresh\n"
        "def chained(c):\n"
        "    return asyncio.runners.run(c)\n"
        "def renamed(c):\n"
        "    return run_it(c)\n"
        "def runner(c):\n"
        "    with Runner() as r:\n"
        "        return r.run(c)\n"
        "def made():\n"
        "    return events.new_event_loop(), ev.new_event_loop(), fresh(), rn.run(c())\n"
        "def not_asyncios(tool, c):\n"
        "    return tool.runners.run(c), asyncio.events.get_event_loop(), asyncio.sleep(0)\n"
    )
    rel = "kazma-core/kazma_core/planted.py"
    assert [(w, k) for w, k, _ in loop_calls(rel, planted)] == [
        (f"{rel}::chained", "asyncio.run"),
        (f"{rel}::renamed", "asyncio.run"),
        (f"{rel}::runner", "asyncio.Runner"),
        (f"{rel}::made", "asyncio.new_event_loop"),
        (f"{rel}::made", "asyncio.new_event_loop"),
        (f"{rel}::made", "asyncio.new_event_loop"),
        (f"{rel}::made", "asyncio.run"),
    ]


def test_a_main_a_server_module_calls_is_found() -> None:
    entry = "kazma_core.observability.failover_drill"
    sources = {
        "kazma-ui/kazma_ui/a.py": f"from {entry} import main\n",
        "kazma-ui/kazma_ui/b.py": "from kazma_core.observability import failover_drill as fd\nfd.main()\n",
        "kazma-ui/kazma_ui/c.py": f"import {entry} as drill\ndrill.main([])\n",
        "kazma-core/kazma_core/memory/ok.py": f"from {entry} import drill_sweep\n",
        "kazma-cli/kazma_cli/ok.py": f"from {entry} import main\n",
    }
    assert entry_callers(sources, entry) == ["kazma-ui/kazma_ui/a.py", "kazma-ui/kazma_ui/b.py",
                                             "kazma-ui/kazma_ui/c.py"]


def test_the_command_imported_by_the_server_is_found() -> None:
    sources = {"kazma-ui/kazma_ui/a.py": "from kazma_cli.doctor import rows\n",
               "kazma-ui/kazma_ui/b.py": "import importlib\nimportlib.import_module('kazma_cli.main')\n",
               "kazma-core/kazma_core/ok.py": "import kazma_core.cli\n"}
    assert command_importers(sources) == ["kazma-ui/kazma_ui/a.py", "kazma-ui/kazma_ui/b.py"]


# ── the helper's behaviour ───────────────────────────────────────────────

_ASKED = contextvars.ContextVar("asked", default="nobody")


async def _where(value: object = None) -> tuple[object, asyncio.AbstractEventLoop, str, str]:
    return value, asyncio.get_running_loop(), threading.current_thread().name, _ASKED.get()


def test_with_no_loop_it_runs_on_this_thread() -> None:
    from kazma_core.eventloop import _loop_runs_here, run_coroutine_sync, run_where_no_loop

    assert not _loop_runs_here()
    value, _loop, thread, _asked = run_coroutine_sync(_where(7))
    assert value == 7 and thread == threading.current_thread().name
    assert run_where_no_loop(lambda a, b=0: a + b, 2, b=3) == 5


def test_from_a_running_loop_it_runs_on_a_thread_of_its_own() -> None:
    """Called where a loop runs (``create_app()`` inside uvicorn's factory):
    the coroutine runs to completion on a loop and thread of its own, with
    the caller's context; the caller's loop waits for it. Control: there,
    ``asyncio.run`` and ``asyncio.Runner`` refuse -- the live failure."""
    from kazma_core.eventloop import _loop_runs_here, run_coroutine_sync

    async def server() -> tuple:
        assert _loop_runs_here()
        token = _ASKED.set("the start")
        try:
            got = run_coroutine_sync(_where("made"), selector=True, name="kazma-test-runner")
        finally:
            _ASKED.reset(token)
        refused = []
        for run in (lambda c: asyncio.run(c),
                    lambda c: asyncio.Runner(loop_factory=asyncio.SelectorEventLoop).run(c)):
            coroutine = _where()
            try:
                run(coroutine)
            except RuntimeError as exc:
                refused.append(str(exc))
            finally:
                coroutine.close()
        return got, asyncio.get_running_loop(), threading.current_thread().name, refused

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        (value, loop, thread, asked), server_loop, server_thread, refused = runner.run(server())
    assert value == "made" and asked == "the start", "the caller's context reached it"
    assert loop is not server_loop and thread.startswith("kazma-test-runner") and thread != server_thread
    assert isinstance(loop, asyncio.SelectorEventLoop) and loop.is_closed()
    assert len(refused) == 2 and all("loop" in r for r in refused), refused


def test_the_work_knows_the_loop_that_handed_it_over() -> None:
    """``calling_loop`` names the loop whose thread handed the work over --
    in the work, and in a loop it runs of its own -- and nothing anywhere
    else: not with no loop, not in the caller's own context after, not once
    that loop is closed."""
    from kazma_core import eventloop
    from kazma_core.eventloop import calling_loop, run_coroutine_sync, run_where_no_loop

    assert calling_loop() is None
    assert run_where_no_loop(calling_loop) is None, "no loop here: no one handed it over"
    seen: dict[str, object] = {}

    async def nested() -> object:
        return calling_loop()

    async def server() -> asyncio.AbstractEventLoop:
        seen["work"] = run_where_no_loop(calling_loop)
        seen["its own loop"] = run_where_no_loop(lambda: run_coroutine_sync(nested()))
        seen["the caller after"] = calling_loop()
        return asyncio.get_running_loop()

    with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
        loop = runner.run(server())
    assert seen["work"] is loop and seen["its own loop"] is loop, seen
    assert seen["the caller after"] is None
    closed = contextvars.copy_context()
    closed.run(eventloop._CALLED_FROM.set, loop)
    assert loop.is_closed() and closed.run(calling_loop) is None


def test_what_the_work_raised_is_raised_to_the_caller() -> None:
    from kazma_core.eventloop import run_coroutine_sync, run_where_no_loop

    class Refused(Exception):
        pass

    async def refuse() -> None:
        raise Refused("no")

    def blocking() -> None:
        raise Refused("not here")

    async def server() -> list[str]:
        said = []
        for call in (lambda: run_coroutine_sync(refuse()), lambda: run_where_no_loop(blocking)):
            with pytest.raises(Refused) as caught:
                call()
            said.append(str(caught.value))
            assert any(frame.name in ("refuse", "blocking") for frame in
                       __import__("traceback").extract_tb(caught.value.__traceback__)), "its traceback kept"
        return said

    assert asyncio.run(server()) == ["no", "not here"]
    with pytest.raises(Refused):
        run_coroutine_sync(refuse())  # the control: with no loop, on this thread


def test_a_coroutine_that_never_ran_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """No worker thread could be started: the coroutine is closed (no
    "never awaited" warning in place of the cause) and the cause raised."""
    from kazma_core.eventloop import run_coroutine_sync

    def cannot_start(self) -> None:
        raise RuntimeError("can't start new thread")

    async def server():
        coroutine = _where()
        monkeypatch.setattr(threading.Thread, "start", cannot_start)
        try:
            with pytest.raises(RuntimeError, match="can't start new thread"):
                run_coroutine_sync(coroutine)
        finally:
            monkeypatch.undo()
        return inspect.getcoroutinestate(coroutine)

    assert asyncio.run(server()) == inspect.CORO_CLOSED

    # No loop could be made, on this thread: closed too, the cause raised.
    def no_loop() -> None:
        raise OSError("no selector")

    coroutine = _where()
    monkeypatch.setattr(asyncio, "SelectorEventLoop", no_loop)
    with pytest.raises(OSError, match="no selector"):
        run_coroutine_sync(coroutine, selector=True)
    assert inspect.getcoroutinestate(coroutine) == inspect.CORO_CLOSED


def test_a_coroutine_and_nothing_else_as_asyncio_run() -> None:
    """What ``asyncio.run`` takes: a coroutine. A future or another
    awaitable is refused, here and on a thread of its own, and nothing
    waits for it."""
    from kazma_core.eventloop import run_coroutine_sync

    class Later:
        def __await__(self):
            yield from ()

    with pytest.raises(ValueError, match="coroutine was expected"):
        run_coroutine_sync(Later())

    async def server() -> None:
        with pytest.raises(ValueError, match="coroutine was expected"):
            run_coroutine_sync(Later())

    asyncio.run(server())
