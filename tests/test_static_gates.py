"""Static gates that would each have caught a finding in the 2026-08-29 audit.

These sit alongside ``tests/test_imports.py`` in the pre-commit hook: fast,
AST-only, no app boot. Each gate closes a *class* of defect rather than one
instance, because every one of them was found by grepping the tree rather than
by a failing test.

1. ``test_no_blocking_db_driver_in_async``  — audit F-06.
   A synchronous ``sqlite3.connect`` inside ``async def`` pins the event loop
   that also serves every SSE and WebSocket stream.

2. ``test_no_bare_create_task``             — audit F-07.
   ``asyncio`` holds only a weak reference to a task, so a discarded
   ``create_task(...)`` result can be garbage-collected mid-run.
   ``kazma_core.background.spawn_background`` retains it.

3. ``test_every_registered_tool_has_a_tier`` — audit F-04.
   HITL default-denies anything it cannot classify, so an untiered tool would
   start prompting for approval on a read. This keeps ``TOOL_TIERS``
   exhaustive.

4. ``test_no_unfenced_web_tool_output``      — audit F-09.
   Tools returning remote-authored text must fence it as untrusted.
"""

from __future__ import annotations

import ast
import functools
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

PRODUCT_DIRS = [
    REPO_ROOT / "kazma-core" / "kazma_core",
    REPO_ROOT / "kazma-ui" / "kazma_ui",
    REPO_ROOT / "kazma-gateway" / "kazma_gateway",
    REPO_ROOT / "kazma-cli" / "kazma_cli",
    REPO_ROOT / "kazma-tui" / "kazma_tui",
    REPO_ROOT / "kazma-skills" / "kazma_skills",
]


def _product_files() -> list[Path]:
    out: list[Path] = []
    for base in PRODUCT_DIRS:
        if not base.is_dir():
            continue
        for p in base.rglob("*.py"):
            if "__pycache__" in p.parts or "_tests" in str(p) or "/tests/" in p.as_posix():
                continue
            out.append(p)
    return out


def _rel(p: Path) -> str:
    return p.relative_to(REPO_ROOT).as_posix()


def _dotted(func: ast.expr) -> str | None:
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{func.value.id}.{func.attr}"
    if isinstance(func, ast.Name):
        return func.id
    return None


# ── 1. Blocking DB driver inside async def (F-06) ────────────────────────

#: Synchronous calls that pin the event loop for the duration of the work.
#:
#: This started as SQLite-only and that was the hole: the gate's own docstring
#: says a blocking call "stalls the event loop shared by every SSE/WebSocket
#: stream", but the rule only ever looked for ``sqlite3.connect``. Meanwhile
#: twenty ``subprocess.run`` calls sat inside ``async def`` agent tools with
#: timeouts up to ninety seconds — a far bigger stall than any SQLite query,
#: scanned by this very gate, and waved straight through (audit 2026-09-16
#: F-4). The rule is about *blocking the loop*, so it names every way we do it.
BLOCKING_CALLS = {
    "input", "open", "subprocess.Popen", "mkdir",
    # open()'s twin for a descriptor: its buffered writer's close() writes
    # what is left, so a `with os.fdopen(...)` block writes on the loop.
    "os.fdopen",
    "sqlite3.connect",
    "_sqlite3.connect",
    # Waits for a child process. Use kazma_skills.native._subprocess.run_off_loop
    # (skills) or `await asyncio.to_thread(subprocess.run, ...)` (core).
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    # Sync HTTP clients — use httpx.AsyncClient.
    "requests.get",
    "requests.post",
    "requests.put",
    "requests.delete",
    "requests.request",
    # Sleeps the whole loop. Use `await asyncio.sleep`.
    "time.sleep",
    # Sync DB drivers beyond SQLite.
    "psycopg.connect",
    "psycopg2.connect",
    "pymysql.connect",
}
#: Sync helpers whose body opens SQLite; calling them from async def is the
#: same pin as an inline connect (audit M-14 memory_api ``_conn()``).
BLOCKING_HELPERS = {"_conn", "_connect_sqlite"}

#: ``(file, function)`` pairs that are deliberately exempt, each with a reason.
#: (Empty since 2026-09-23: _handle_micro_consolidation was the only entry;
#: its SQLite halves now run in threads around the awaited LLM call.)
BLOCKING_ALLOWLIST: dict[tuple[str, str], str] = {}


def _blocking_calls(path: Path, tree: ast.AST) -> list[str]:
    offenders: list[str] = []
    stack: list[str | None] = []

    class Visitor(ast.NodeVisitor):
        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            stack.append(node.name)
            self.generic_visit(node)
            stack.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            stack.append(None)  # a sync def re-enters the threadpool
            self.generic_visit(node)
            stack.pop()

        def visit_Lambda(self, node: ast.Lambda) -> None:
            stack.append(None)
            self.generic_visit(node)
            stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            if stack and stack[-1] is not None:
                name = _dotted(node.func)
                if (isinstance(node.func, ast.Attribute) and node.func.attr == "mkdir"
                        and path.is_relative_to(REPO_ROOT / "kazma-ui")):
                    name = "mkdir"
                if name in BLOCKING_CALLS or (
                    isinstance(node.func, ast.Name)
                    and node.func.id in BLOCKING_HELPERS
                ):
                    key = (_rel(path), stack[-1])
                    if key not in BLOCKING_ALLOWLIST:
                        offenders.append(
                            f"{_rel(path)}:{node.lineno} async def "
                            f"{stack[-1]} calls {name or getattr(node.func, 'id', '?')}"
                        )
            self.generic_visit(node)

    Visitor().visit(tree)

    return offenders


def test_async_io_negative_control():
    tree = ast.parse("""async def bad():
    input()
    open(path)
    path.parent.mkdir()
    subprocess.Popen(args)
    with os.fdopen(fd, "wb") as handle:
        await asyncio.to_thread(handle.write, data)
    await asyncio.to_thread(open, path)
    await asyncio.to_thread(os.fdopen, fd, "wb")
""")
    calls = _blocking_calls(REPO_ROOT / "kazma-ui" / "example.py", tree)
    assert [line.split(" calls ")[1] for line in calls] == [
        "input", "open", "mkdir", "subprocess.Popen", "os.fdopen"]


def test_no_blocking_db_driver_in_async():
    """Synchronous I/O must run outside the event loop."""
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders.extend(_blocking_calls(path, tree))

    assert not offenders, (
        "Blocking call inside async def — this stalls the event loop shared "
        "by every SSE/WebSocket stream (audit F-06).\n"
        "Fix: drop `async` (FastAPI threadpools sync handlers), or wrap the "
        "blocking section in `await asyncio.to_thread(...)`.\n  "
        + "\n  ".join(offenders)
    )


# ── 2. Fire-and-forget asyncio tasks (F-07) ──────────────────────────────

def test_no_bare_create_task():
    """Background tasks must be retained via ``spawn_background`` (audit F-07)."""
    offenders: list[str] = []
    allowed_files = {
        "kazma-core/kazma_core/background.py",  # defines the helper
    }
    for path in _product_files():
        rel = _rel(path)
        if rel in allowed_files:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            # A bare expression statement discards the task object, leaving the
            # loop's weak reference as the only one.
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                continue
            dotted = _dotted(node.value.func)
            # Discarded `loop.create_task(...)` is the same GC-able fire-and-
            # forget (audit M-4 / M-14 embedder rebuild). Assigned tasks
            # (`task = loop.create_task`) stay allowed.
            is_loop_create = (
                isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == "create_task"
                and isinstance(node.value.func.value, ast.Name)
                and node.value.func.value.id == "loop"
            )
            if dotted in ("asyncio.create_task", "asyncio.ensure_future") or is_loop_create:
                offenders.append(f"{rel}:{node.lineno}")

    # create_task inside a Lambda is the same discard — the Call is not an
    # Expr statement, so the walk above misses
    # `call_soon_threadsafe(lambda: loop.create_task(...))` (audit 2026-09-17).
    for path in _product_files():
        rel = _rel(path)
        if rel in allowed_files:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Lambda):
                continue
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call):
                    continue
                dotted = _dotted(sub.func)
                is_loop_create = (
                    isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "create_task"
                    and isinstance(sub.func.value, ast.Name)
                    and sub.func.value.id == "loop"
                )
                if dotted in ("asyncio.create_task", "asyncio.ensure_future") or is_loop_create:
                    offenders.append(f"{rel}:lambda:{sub.lineno}")

    assert not offenders, (
        "Fire-and-forget asyncio task: the event loop keeps only a weak "
        "reference, so this can be garbage-collected mid-run (audit F-07).\n"
        "Fix: `from kazma_core.background import spawn_background` and call "
        "`spawn_background(coro, name=...)`, or assign the task to a variable "
        "that outlives it.\n  " + "\n  ".join(offenders)
    )


def test_no_unretained_thread_start():
    """``threading.Thread(...).start()`` must keep a handle (audit 2026-09-16).

    The raw-thread twin of F-07 above, and it is worse than a GC'd task: a
    daemon thread nobody holds cannot be waited for, so it outlives whatever
    spawned it and keeps writing. ops_alerts._dispatch did exactly this --
    started an unretained daemon thread that ran asyncio.run(_deliver(...)),
    did network I/O, and logged warnings from inside itself. On Linux it
    SEGFAULTED CPython by writing to stderr while pytest tore down its fd
    capture: tests/test_reply_sink.py exited 139, reproducibly, from the one
    test that reaches an alert.

    Chaining `.start()` straight onto the constructor is the tell -- the
    Thread object is discarded on the same line. Assign it, keep it
    somewhere, and give callers a way to join.
    """
    offenders: list[str] = []
    for path in _product_files():
        rel = _rel(path)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                continue
            func = node.value.func
            # Match `<something>(...).start()` where the receiver is a call to
            # Thread / threading.Thread / Timer / threading.Timer.
            if not (isinstance(func, ast.Attribute) and func.attr == "start"):
                continue
            recv = func.value
            if not isinstance(recv, ast.Call):
                continue
            ctor = _dotted(recv.func)
            if ctor in ("threading.Thread", "Thread", "threading.Timer", "Timer"):
                offenders.append(f"{rel}:{node.lineno} {ctor}(...).start()")

    assert not offenders, (
        "Unretained background thread: the Thread object is discarded on the "
        "same line it is started, so nothing can join or stop it. A daemon "
        "thread that outlives its owner and still writes to a descriptor "
        "segfaults CPython (audit 2026-09-16, ops_alerts).\n"
        "Fix: assign the thread, keep it in a module-level registry, and "
        "expose a drain/join -- see ops_alerts.drain_alerts().\n  "
        + "\n  ".join(offenders)
    )


# ── 2b. Deferred closures reading loop-rebound names (audit 2026-09-22) ──
#
# The Discord gateway defined its per-channel chain closure inside the
# ``async for`` receive loop and handed it to ``create_task``. The closure read
# the previous task and the parsed message only when it first ran, and
# ``websockets`` returns buffered frames without suspending — so a burst let the
# loop rebind both names first. A burst of four was delivered as the LAST
# message four times: three lost, one run four times. Slack and Telegram had
# the correct shape; nothing compared the siblings.
#
# The rule: a closure created in a loop and scheduled to run later (task,
# callback, thread, executor) must not read a name the loop rebinds. Bind it
# as a default argument, or pass it to a method. A closure that is awaited in
# the same iteration is fine — the loop cannot advance while it waits.

_SCHEDULERS = {
    "create_task", "ensure_future", "spawn_background", "add_done_callback",
    "call_soon", "call_soon_threadsafe", "call_later", "call_at",
    "run_in_executor", "submit", "run_coroutine_threadsafe", "start_soon",
    "Thread", "Timer",
}
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_LOOPS = (ast.For, ast.AsyncFor, ast.While)


def _own_nodes(stmts: list[ast.stmt]):
    """Walk statements without entering nested function or class bodies."""
    stack: list[ast.AST] = list(stmts)
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _SCOPES):
                yield child  # the definition itself, not its body
            else:
                stack.append(child)


def _loop_rebound(loop: ast.For | ast.AsyncFor | ast.While) -> set[str]:
    """Names each iteration of *loop* binds afresh."""
    names: set[str] = set()
    if isinstance(loop, (ast.For, ast.AsyncFor)):
        names |= {n.id for n in ast.walk(loop.target) if isinstance(n, ast.Name)}
    for n in _own_nodes(loop.body):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            names.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
        # An import inside a loop rebinds the same module object: harmless.
    return names


def _free_reads(fn: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) -> set[str]:
    """Names *fn*'s body reads from an enclosing scope (defaults excluded)."""
    body = [fn.body] if isinstance(fn, ast.Lambda) else fn.body
    params: set[str] = set()
    local: set[str] = set()
    reads: set[str] = set()
    for sub in [fn, *(n for stmt in body for n in ast.walk(stmt))]:
        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            a = sub.args
            params |= {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs)}
            params |= {x.arg for x in (a.vararg, a.kwarg) if x is not None}
            if sub is not fn and not isinstance(sub, ast.Lambda):
                local.add(sub.name)
        elif isinstance(sub, ast.Name):
            (reads if isinstance(sub.ctx, ast.Load) else local).add(sub.id)
        elif isinstance(sub, ast.ExceptHandler) and sub.name:
            local.add(sub.name)
        elif isinstance(sub, (ast.Import, ast.ImportFrom)):
            local |= {(a.asname or a.name).split(".")[0] for a in sub.names}
        elif isinstance(sub, ast.ClassDef):
            local.add(sub.name)
    return reads - params - local


def _deferred_loop_closures(tree: ast.AST) -> list[tuple[int, str, list[str]]]:
    """``(line, closure name, [late-read names])`` for every offending closure."""
    found: dict[tuple[int, str], set[str]] = {}
    for loop in ast.walk(tree):
        if not isinstance(loop, _LOOPS):
            continue
        rebound = _loop_rebound(loop)
        defs = {
            n.name: n
            for n in _own_nodes(loop.body)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        awaited = {id(n.value) for n in _own_nodes(loop.body) if isinstance(n, ast.Await)}
        for call in _own_nodes(loop.body):
            if not isinstance(call, ast.Call) or id(call) in awaited:
                continue
            func = call.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name not in _SCHEDULERS:
                continue
            for arg in (*call.args, *(k.value for k in call.keywords)):
                closure = None
                if isinstance(arg, ast.Lambda):
                    closure = arg
                elif isinstance(arg, ast.Name) and arg.id in defs:
                    closure = defs[arg.id]
                elif (
                    isinstance(arg, ast.Call)
                    and isinstance(arg.func, ast.Name)
                    and arg.func.id in defs
                ):
                    closure = defs[arg.func.id]
                if closure is None:
                    continue
                late = _free_reads(closure) & rebound
                if late:
                    key = (closure.lineno, getattr(closure, "name", "<lambda>"))
                    found.setdefault(key, set()).update(late)
    return sorted((line, label, sorted(names)) for (line, label), names in found.items())


def test_no_deferred_closure_reads_loop_rebound_names():
    """A closure scheduled from a loop must bind the loop's names (2026-09-22)."""
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for line, label, names in _deferred_loop_closures(tree):
            offenders.append(f"{_rel(path)}:{line} {label} reads {', '.join(names)}")

    assert not offenders, (
        "A closure defined in a loop is scheduled to run later but reads names "
        "the loop rebinds. By the time it runs, the next iteration may have "
        "replaced them — the Discord gateway delivered a burst of four "
        "messages as the last one four times (audit 2026-09-22).\n"
        "Fix: bind each name as a default (`def f(x=x)`, `lambda t, x=x: ...`) "
        "or pass it to a method, as Slack's `_chain_channel_work` does.\n  "
        + "\n  ".join(offenders)
    )


def test_loop_closure_gate_catches_the_discord_shape():
    """Negative control (§28): the gate flags the pre-fix Discord code."""
    source = '''
async def listen(ws, chains, queue):
    async for raw in ws:
        parsed = parse(raw)
        _prev = chains.get("c")

        async def _chained():
            if _prev is not None:
                await _prev
            await enqueue(parsed)

        chains["c"] = loop.create_task(_chained())
        task.add_done_callback(lambda t: unregister(parsed, t))
'''
    hits = _deferred_loop_closures(ast.parse(source))
    assert [(label, names) for _, label, names in hits] == [
        ("_chained", ["_prev", "parsed"]),
        ("<lambda>", ["parsed"]),
    ]


def test_loop_closure_gate_passes_correct_shapes():
    """The gate must not block the shapes it tells people to use."""
    source = '''
async def listen(ws, chains, loop):
    async for raw in ws:
        parsed = parse(raw)
        _prev = chains.get("c")

        async def _bound(_prev=_prev, parsed=parsed):
            await enqueue(parsed)

        chains["c"] = loop.create_task(_bound())
        chains["c"].add_done_callback(lambda t, p=parsed: unregister(p, t))
        self._chain_channel_work("c", self._process(parsed))
        # Awaited in the same iteration: the loop cannot advance meanwhile.
        await loop.run_in_executor(None, lambda: handle(parsed))
'''
    assert _deferred_loop_closures(ast.parse(source)) == []


# ── 2c. The environment is set by entry points, not imports (2026-09-22) ──
#
# ``cost_breaker`` ran a bare ``load_dotenv()`` at import time. Because
# ``kazma_core/__init__`` imports it, every process that imported kazma_core
# loaded a ``.env`` found by walking up from the package or the working
# directory — including the document sandbox, which had just scrubbed its
# environment before parsing an untrusted file (KAZMA_VAULT_KEY came back).
# The root conftest no-ops ``dotenv.load_dotenv``, so no test could see it.
# ``tests/test_env_loading.py`` holds the behavioural half of this gate.

_ENV_LOADER = "kazma-core/kazma_core/env_files.py"

#: Import-time ``os.environ`` writes that are deliberate: ``(file, key)``.
_IMPORT_TIME_ENV_WRITES: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/__init__.py", "GIT_TERMINAL_PROMPT"): (
        "git must fail instead of prompting for credentials in any process"
    ),
    ("kazma-core/kazma_core/__init__.py", "GIT_ASKPASS"): "same as GIT_TERMINAL_PROMPT",
    (
        "kazma-skills/kazma_skills/native/git_github_manager/tools.py",
        "GIT_ASKPASS",
    ): "same as GIT_TERMINAL_PROMPT, for the skill loaded without kazma_core",
    (
        "kazma-skills/kazma_skills/native/git_github_manager/tools.py",
        "GIT_TERMINAL_PROMPT",
    ): "same as GIT_TERMINAL_PROMPT, for the skill loaded without kazma_core",
    # Entry-point modules turning Hugging Face telemetry and a warning OFF
    # before any model library is imported. They remove behaviour; they add
    # nothing a sandbox would need to scrub.
    ("kazma-ui/kazma_ui/app.py", "HF_HUB_DISABLE_TELEMETRY"): "privacy: no hub telemetry",
    ("kazma-ui/kazma_ui/app.py", "HF_HUB_DISABLE_SYMLINKS_WARNING"): "Windows log noise",
    ("kazma-cli/kazma_cli/main.py", "HF_HUB_DISABLE_TELEMETRY"): "privacy: no hub telemetry",
    ("kazma-cli/kazma_cli/main.py", "HF_HUB_DISABLE_SYMLINKS_WARNING"): "Windows log noise",
}


def _load_dotenv_calls(tree: ast.AST) -> list[int]:
    return [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and (
            (isinstance(n.func, ast.Name) and n.func.id == "load_dotenv")
            or (isinstance(n.func, ast.Attribute) and n.func.attr == "load_dotenv")
        )
    ]


def _is_os_environ(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "environ"
        and isinstance(node.value, ast.Name)
        and node.value.id == "os"
    )


def _import_time_env_writes(tree: ast.Module) -> list[tuple[int, str]]:
    """``(line, key or '?')`` for environment writes that run on import.

    Import time is the module body and class bodies, but not function bodies
    and not an ``if __name__ == "__main__":`` block, which only runs as a
    script.
    """
    out: list[tuple[int, str]] = []

    def is_main_guard(node: ast.stmt) -> bool:
        return (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and isinstance(node.test.left, ast.Name)
            and node.test.left.id == "__name__"
        )

    def key_of(sub: ast.expr) -> str:
        return sub.value if isinstance(sub, ast.Constant) and isinstance(sub.value, str) else "?"

    stack: list[ast.AST] = [s for s in tree.body if not is_main_guard(s)]
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.Delete)):
            targets = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
            for t in targets:
                if isinstance(t, ast.Subscript) and _is_os_environ(t.value):
                    out.append((node.lineno, key_of(t.slice)))
        elif isinstance(node, ast.Call):
            f = node.func
            if (
                isinstance(f, ast.Attribute)
                and _is_os_environ(f.value)
                and f.attr in {"update", "setdefault", "pop", "clear", "popitem", "__setitem__"}
            ):
                out.append((node.lineno, key_of(node.args[0]) if node.args else "?"))
            elif _dotted(f) in {"os.putenv", "os.unsetenv"}:
                out.append((node.lineno, key_of(node.args[0]) if node.args else "?"))
            elif (isinstance(f, ast.Name) and f.id == "load_dotenv") or (
                isinstance(f, ast.Attribute) and f.attr == "load_dotenv"
            ):
                out.append((node.lineno, "<load_dotenv>"))
        stack.extend(ast.iter_child_nodes(node))
    return out


def test_load_dotenv_lives_only_in_the_env_loader():
    """One ``.env`` loader: every other module calls ``load_env_files()``."""
    offenders: list[str] = []
    for path in [*_product_files(), REPO_ROOT / "serve.py"]:
        rel = _rel(path)
        if rel == _ENV_LOADER:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{rel}:{line}" for line in _load_dotenv_calls(tree)]
    assert not offenders, (
        "load_dotenv() outside kazma_core/env_files.py. Its default search walks "
        "up from the package or the working directory and loaded the "
        "installation's secrets into the document sandbox (audit 2026-09-22).\n"
        "Fix: call `kazma_core.env_files.load_env_files()` from the entry "
        "point instead.\n  " + "\n  ".join(offenders)
    )


def test_no_import_time_environment_writes():
    """Importing a module must not change ``os.environ`` (audit 2026-09-22)."""
    offenders: list[str] = []
    for path in _product_files():
        rel = _rel(path)
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for line, key in _import_time_env_writes(tree):
            if (rel, key) not in _IMPORT_TIME_ENV_WRITES:
                offenders.append(f"{rel}:{line} {key}")
    assert not offenders, (
        "Importing this module changes os.environ for the whole process — "
        "including sandboxed workers that scrubbed it on purpose.\n"
        "Fix: do it in a function the entry point calls, or add it to "
        "_IMPORT_TIME_ENV_WRITES with the reason it must happen on import.\n  "
        + "\n  ".join(offenders)
    )


def test_env_gates_catch_the_cost_breaker_shape():
    """Negative control (§28): both gates flag the pre-fix cost_breaker code."""
    source = '''
import os
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass
os.environ["KAZMA_X"] = "1"
os.environ.setdefault("KAZMA_Y", "2")

class Config:
    os.environ.update({"KAZMA_Z": "3"})

def fine():
    os.environ["INSIDE_A_FUNCTION"] = "ok"

if __name__ == "__main__":
    os.environ["SCRIPT_ONLY"] = "ok"
'''
    tree = ast.parse(source)
    assert _load_dotenv_calls(tree) == [5]
    assert sorted(k for _, k in _import_time_env_writes(tree)) == [
        "<load_dotenv>",
        "?",
        "KAZMA_X",
        "KAZMA_Y",
    ]
    assert _import_time_env_writes(ast.parse("import os\nos.putenv('K', '1')\n")) == [(2, "K")]


# ── 2d. "Is this caller an admin?" has one answer (2026-09-22) ─────────────
#
# The decision was copied into six route modules and the copies drifted: three
# denied when the check raised and three ALLOWED, backup download among them.
# kazma_ui.auth.admin_decision is the one copy and it fails closed; a route
# keeps its own response shape by wrapping it, never by re-deriving it.

_ADMIN_DECISION_HOME = "kazma-ui/kazma_ui/auth.py"
_ADMIN_REDERIVED = re.compile(
    r"""get\(\s*["']role["']\s*\)\s*(==|!=)\s*["']admin["']"""
    r"""|get\(\s*["']source["']\s*\)\s*==\s*["']secret["']"""
)


def _admin_rederivations(text: str) -> list[int]:
    return [i for i, line in enumerate(text.splitlines(), 1) if _ADMIN_REDERIVED.search(line)]


def test_the_admin_decision_lives_in_one_place():
    offenders: list[str] = []
    for path in _product_files():
        rel = _rel(path)
        if rel == _ADMIN_DECISION_HOME:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        offenders += [f"{rel}:{line}" for line in _admin_rederivations(text)]
    assert not offenders, (
        "The admin decision is re-derived here. Six copies of it drifted until "
        "half of them allowed access when the check failed (audit 2026-09-22).\n"
        "Fix: `from kazma_ui.auth import admin_decision` (or require_admin) "
        "and map its result to this route's response shape.\n  "
        + "\n  ".join(offenders)
    )


def test_admin_rederivation_gate_catches_the_drifted_copy():
    """Negative control (§28): the pre-fix backup gate, and the fix passes."""
    drifted = '''
        principal = get_request_principal(request) or {}
        if principal.get("source") == "secret":
            return None
        if principal.get("role") != "admin":
            return _JSONResponse({"error": "Admin role required"}, status_code=403)
'''
    fixed = '''
        decision = admin_decision(request)
        if decision == "ok":
            return None
'''
    assert _admin_rederivations(drifted) == [3, 5]
    assert _admin_rederivations(fixed) == []


# ── A project's week keys are read in one place (2026-11-28) ──────────────
#
# recall._project_weeks and the Memory page's span each ran MIN/MAX over
# memory_summary_parts. The page's copy filtered with a GLOB and recall's
# with level = 'week'. topic_summaries.project_week_keys is the one query.

_PROJECT_WEEK_HOME = "kazma-core/kazma_core/memory/topic_summaries.py"
_PROJECT_WEEK_MIN = re.compile(r"MIN\s*\(\s*(?:\w+\.)?period_key\s*\)")


def _project_week_queries(text: str) -> list[int]:
    return [i for i, line in enumerate(text.splitlines(), 1) if _PROJECT_WEEK_MIN.search(line)]


def test_a_projects_week_keys_are_read_in_one_place():
    found: list[str] = []
    for path in _product_files():
        rel = _rel(path)
        if rel == _PROJECT_WEEK_HOME:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        found += [f"{rel}:{line}" for line in _project_week_queries(text)]
    assert not found, (
        "A project's first and last week key is read in topic_summaries.project_week_keys. "
        "Recall and the page both call it.\n  " + "\n  ".join(found)
    )
    home = (REPO_ROOT / _PROJECT_WEEK_HOME).read_text(encoding="utf-8")
    assert len(_project_week_queries(home)) == 1


def test_control_a_second_project_week_query_is_found():
    """The negative control: recall's old query and the page's GLOB query."""
    old = (
        'found = conn.execute(\n'
        '    "SELECT p.rollup_id, MIN(s.period_key), MAX(s.period_key) FROM memory_summary_parts p "\n'
        ')\n'
        '"SELECT MIN(w.period_key) AS first_key, MAX(w.period_key) AS last_key "\n'
    )
    assert _project_week_queries(old) == [2, 4]
    assert _project_week_queries("from topic_summaries import project_week_keys\n") == []


def test_control_an_unaliased_project_week_query_is_found():
    """The same query written MIN(period_key), with no table alias."""
    bare = (
        'rows = conn.execute(\n'
        '    "SELECT MIN(period_key), MAX(period_key) FROM memory_summary_parts"\n'
        ')\n'
    )
    assert _project_week_queries(bare) == [2]
    assert _project_week_queries("MIN(period_key_start)") == []


# ── 2e. A write the server refused is not reported as saved (2026-09-22) ──
#
# 24 save/delete handlers in the web UI did `await fetch(...)`, threw the
# Response away and toasted success — a 403, 422 or 500 still said "saved",
# Settings → Safety (the HITL policy) among them. Seven more had no error path
# at all. The rule: never discard an awaited fetch. Use
# `window.kazmaSave(url, init)` (auth-guard.js), which rejects with the
# server's reason, or keep the Response and check `resp.ok`.
# tests/js/test_kazma_save.js holds the behavioural half.

_UI_SCRIPT_ROOTS = (
    REPO_ROOT / "kazma-ui" / "kazma_ui" / "static" / "js",
    REPO_ROOT / "kazma-ui" / "kazma_ui" / "templates",
)
_DISCARDED_FETCH = re.compile(r"^\s*await\s+fetch\s*\(")


def _discarded_fetches(text: str) -> list[int]:
    return [i for i, line in enumerate(text.splitlines(), 1) if _DISCARDED_FETCH.match(line)]


def test_no_discarded_fetch_results_in_the_ui():
    offenders: list[str] = []
    for root in _UI_SCRIPT_ROOTS:
        for path in sorted([*root.rglob("*.js"), *root.rglob("*.html")]):
            if path.name.endswith(".min.js") or "vendor" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            offenders += [f"{_rel(path)}:{line}" for line in _discarded_fetches(text)]
    assert not offenders, (
        "An awaited fetch() whose Response is thrown away cannot tell a refused "
        "write from a saved one (audit 2026-09-22).\n"
        "Fix: `await window.kazmaSave(url, init)` inside try/catch, or keep the "
        "Response and check `resp.ok`.\n  " + "\n  ".join(offenders)
    )


def test_discarded_fetch_gate_catches_the_audited_shape():
    """Negative control (§28): flags the pre-fix saveSafety, passes the fix."""
    js = """
        async saveSafety() {
            try {
                await fetch('/api/settings/agent/safety', { method: 'PUT' });
                showToast('Safety settings saved', 'success');
            } catch (e) {}
        },
        async fixed() {
            try {
                await window.kazmaSave('/api/settings/agent/safety', { method: 'PUT' });
                const resp = await fetch('/api/x');
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
            } catch (e) {}
        },
        async ping() {
            await fetch('/api/push/subscribe', {}).catch(function () {});
        },
    """
    assert _discarded_fetches(js) == [4, 16]


# ── 2f. Work sent to a thread keeps the caller's context (2026-09-22) ─────
#
# ``loop.run_in_executor`` does not copy ContextVars; ``asyncio.to_thread``
# does. The tenant, per-task workspace scope, thread id and HITL flags are all
# ContextVars, so a sync tool run through the executor read no tenant and the
# global workspace (tests/test_sync_tool_context.py). Every call is now
# to_thread; a custom executor drops the context just the same, so the whole
# API is off-limits in product code.


def _context_dropping_executor_calls(tree: ast.AST) -> list[int]:
    return [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "run_in_executor"
    ]


def test_no_context_dropping_executor_calls():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line}" for line in _context_dropping_executor_calls(tree)]
    assert not offenders, (
        "run_in_executor does not carry ContextVars into the thread — the "
        "tenant, workspace scope and HITL flags are lost (audit 2026-09-22).\n"
        "Fix: `await asyncio.to_thread(fn, *args)`.\n  " + "\n  ".join(offenders)
    )


def test_executor_gate_catches_the_tool_registry_shape():
    """Negative control (§28): the pre-fix sync-tool path, and the fix passes."""
    bad = "async def f(tool, args):\n    loop = asyncio.get_running_loop()\n    return await loop.run_in_executor(None, lambda: tool(**args))\n"
    good = "async def f(tool, args):\n    return await asyncio.to_thread(tool, **args)\n"
    assert _context_dropping_executor_calls(ast.parse(bad)) == [3]
    assert _context_dropping_executor_calls(ast.parse(good)) == []


# ── 2f'. No DNS resolution on the event loop (2026-09-23) ─────────────────
#
# ``validate_url`` resolves the host (``socket.getaddrinfo``) — milliseconds
# normally, the resolver timeout when a name does not answer. 23 async
# functions called it inline (read_url, web research, KB crawl, per-hop
# redirect checks, model discovery, provider tests), each stalling every SSE
# and WebSocket stream while it waited (AGENTS.md §26E). The fix keeps the
# name — ``await asyncio.to_thread(validate_url, url, ...)`` — so the tests
# that patch it still patch it.

_BLOCKING_DNS_CALLS = frozenset({"validate_url", "getaddrinfo", "gethostbyname", "gethostbyname_ex"})


def _blocking_dns_in_async(tree: ast.AST) -> list[int]:
    lines: list[int] = []

    def visit(node: ast.AST, in_async: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.AsyncFunctionDef):
                visit(child, True)
            elif isinstance(child, (ast.FunctionDef, ast.Lambda)):
                visit(child, False)  # a sync helper is what to_thread runs
            else:
                if in_async and isinstance(child, ast.Call):
                    fn = child.func
                    name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", "")
                    if name in _BLOCKING_DNS_CALLS:
                        lines.append(child.lineno)
                visit(child, in_async)

    visit(tree, False)
    return lines


def test_no_blocking_dns_in_async_functions():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line}" for line in _blocking_dns_in_async(tree)]
    assert not offenders, (
        "DNS resolution called directly inside an async function blocks the "
        "event loop for every chat stream until the resolver answers.\n"
        "Fix: `await asyncio.to_thread(validate_url, url, block_unresolved=True)`.\n  "
        + "\n  ".join(offenders)
    )


def test_dns_gate_catches_the_redirect_hop_shape():
    """Negative control (§28): the pre-fix redirect loop, and the fix passes."""
    bad = (
        "async def hops(client, url):\n"
        "    validate_url(url, block_unresolved=True)\n"
        "    ips = socket.getaddrinfo(url, None)\n"
        "    def later():\n"
        "        return validate_url(url)\n"
        "    return later\n"
    )
    good = (
        "async def hops(client, url):\n"
        "    await asyncio.to_thread(validate_url, url, block_unresolved=True)\n"
        "def sync_path(url):\n"
        "    validate_url(url)\n"
    )
    assert _blocking_dns_in_async(ast.parse(bad)) == [2, 3]
    assert _blocking_dns_in_async(ast.parse(good)) == []


# ── 2f'''. Helpers the loop-stall dumps caught stay off the loop (2026-09-23)
#
# The live install wrote 70 loop-stall dumps between 2026-08-30 and 09-23, one
# of which ended in a health-gated restart. None of the frames was a direct
# sqlite3.connect or DNS call in an async body -- the gates above cover those.
# Each was a synchronous helper that does I/O (a Postgres ConfigStore read, a
# SQLite write, a backup) called from async code: the HITL watchdog tick, the
# X scheduler and mentions poller, the per-request session lookup, queue
# handlers. The same helpers were then found at 17 more async call sites.
#
# This list is the helpers a dump has proven slow. It grows when a new dump
# names one; a call in an async body must go through asyncio.to_thread.

_LOOP_STALL_HELPERS = frozenset({
    # The identity store (kazma_core/spaces/identity.py, Spaces S1-01): every
    # one reads or writes the settings store, and the registry holds vault
    # pointers a read resolves.
    "read_registry", "update_registry", "move_platform_users", "prime_enforcement",
    "watch_enforcement", "enforcement_enabled", "local_users",
    "update_local_users", "list_accounts", "accounts_besides_owner", "spaces_of",
    "is_member", "create_space", "add_member", "remove_member", "_update_users",
    # Work for one row (kazma_core/spaces/row_work.py, S4-01): the same reads.
    "resolve_work_of", "resolve_act_of", "work_of",
    # The thread record (kazma_core/spaces/threads.py, S1-07) and the web's
    # space binding (kazma_ui/space_binding.py, S1-04/S1-06): a SQLite file
    # and the identity store.
    "scope_for_turn", "record_of", "record_thread", "thread_home",
    "forget_thread", "thread_refusal", "require_thread",
    "record_new_thread", "_in_this_space",
    "account_of", "space_for_request", "spaces_for_account",
    # PyJWT's key client fetches the issuer's JWKS over urllib, blocking: an
    # OIDC sign-in ran it in an async route (SonarCloud review, 2026-11-16).
    "get_signing_key_from_jwt", "get_signing_keys", "fetch_data",
    # The outside watch (observability/outside_watch.py): the pairing file,
    # the guard's state file and a signed request to the observer.
    "outside_status", "_observer_summary", "outside_digest_line", "pair_with_observer",
    "unpair_from_observer", "_read_pairing",
    # Outage pages owed a recovery note (observability/outage_pages.py): a
    # file in the data dir read and written whole.
    "note_outage_page", "outage_page_owed", "owed_outage_pages", "settle_outage_page",
    # The malware probe pings clamd and runs ``clamscan --version``
    # (FA-232/FA-233), and the sweep that alerts on stale signatures.
    "probe_malware_scanner", "signature_alert_sweep", "malware_blocks_intake",
    # A scan (12 Dec 2026): a socket to clamd (INSTREAM) or a clamscan run;
    # setup's daemon check and its wait.
    "scan_file", "scan_document_path", "scan_if_configured", "instream", "clean_scan", "clamd_state",
    "wait_for_clamd",
    # Run supervision (kazma_core.runs): the incident store's transactions
    # (SQLite, BEGIN IMMEDIATE), the bell's read of it, the runbooks' settings
    # read, the memory queue's retry and the document queue's listing.
    "open_incident", "claim_decision", "finish_decision", "claim_notification",
    "finish_notification", "pending_notifications", "open_for_run", "claim_auto_step",
    "claim_diagnosis", "finish_diagnosis", "bell_alerts", "retry_failed_task", "recent_jobs",
    # Waits up to 45 s for a test alert's delivery ON the loop: called on the
    # loop it would wait for itself (it refuses, but no async code may try).
    "send_test_alert",
    # Where ops alerts go: a settings read. `_deliver` called it on the loop
    # and a 35-second Postgres outage froze the server for 15.5 s while it
    # sent the outage's own alert (stall dump 2026-10-22 23:46:16).
    "_ops_channels",
    # The day's date for the base prompt: reads cron.timezone from settings,
    # on every supervisor call (2026-10-23).
    "daily_prompt_note",
    # Who a document surface acts as (Spaces S1-12): the identity store and
    # the platform-user list (settings reads), and the member's ACL grants (a
    # catalog walk and writes).
    "grant_member_access", "surface_scope", "owner_actor",
    # The document worker broker exchange waits for a whole container job
    # (the worker deadline plus start and removal); the readiness report
    # reads the broker's status over a socket.
    "run_container_worker", "isolation_report",
    # Which document worker profile runs: a settings read (2026-10-15). The
    # guard's broker request: that read and a file write; the outdated-image
    # alert: the broker's status, settings and an ops alert; the build
    # fingerprint: a hash of every file the worker image is built from.
    "worker_isolation_mode", "isolation_selection", "_publish_broker_request",
    "start_broker_requests", "_report_outdated_image", "document_broker_sweep",
    "local_build_fingerprint",
    # Document engine readiness: local binary probes (subprocess), or the
    # broker's capability report over a socket in the container profile.
    "get_parser_registry", "get_renderer_registry", "get_mutation_registry",
    "get_ocr_health",
    # Two git probes of up to 4 s each plus a workspace-store read; the IDE's
    # swarm dispatch ran it on the loop until 2026-10-02.
    "_build_env_context_sync",
    # Git listings (up to 15 s each) and the code index's stat-walk + SQLite.
    "git_project_files", "ensure_index",
    "get_hitl_config", "record_watcher", "get_reply_config", "get_x_config",
    "list_due", "perform_native_backups", "perform_document_backup",
    "export_nightly_snapshots", "run_gc_cycle", "gc_sweep", "log_x_event",
    "get_session_payload", "run_weekly_sweep", "build_report", "scan_log",
    # The daily digest reads a day of logs (rotated files too) and the
    # approval registry; its scheduler runs it in a thread. Whether any
    # channel takes ops messages is a settings read with a vault pointer.
    "build_digest", "gate_outcomes_since", "_has_any_sink",
    "mirror_drift_summary", "purge_completed_tasks", "expire_due_gates",
    "check_database", "perform_universal_backup",
    # The schedulers' tenant list (a SELECT DISTINCT over every episode) and
    # the digest's set time (settings reads, the operator's zone): 2026-11,
    # FA-150 found the tenant list on the loop in three schedulers.
    "_distinct_tenants", "_seconds_until_digest",
    # The stores' decided-row prunes (FA-141).
    "prune_decided_gates", "prune_completed_receipts", "prune_old_calls", "prune_pipeline_logs",
    # The saved-drafts store (agent/artifacts.py): each call opens SQLite,
    # several take BEGIN IMMEDIATE. X Studio's drafts route ran it on the
    # loop until 2026-09-25; the rest were found by adding these names.
    "save_proposal", "resolve_proposal", "stored_text_for", "list_proposals",
    "list_proposal_sets", "proposal_set", "proposal_posted", "discard_proposal",
    "list_scratchpad", "put_scratchpad", "heal_legacy_posted",
    "mark_proposals_posted", "_bind_proposal", "_mark_proposal_posted",
    # Shared-store peer registry: a Postgres round trip plus a file write.
    # Boot calls it through to_thread; the names keep the next caller honest.
    "check_shared_store_peers", "recent_peers",
    # pg tool discovery runs `docker exec ... which pg_dump` (15 s timeout),
    # and the dump itself is a subprocess: never on the loop.
    "pg_dump_tool_problem", "resolve_pg_dump", "resolve_pg_restore",
    "perform_pg_backup", "_pg_dump_is_stale",
    # Second pass (2026-09-26), 50 dumps since 09-10. The auth middleware was
    # the top one: 8 dumps of a per-request user-store / session read on the
    # loop (extract_provided_credential -> use_opaque_sessions ->
    # multi_user_enabled; is_authenticated -> validate_session), one of them
    # after the first pass. Then the MCP server list read by the reconnect
    # sweeper (49.7 s, 28.5 s), the readiness probe's ConfigStore and
    # provider checks, and the appearance read behind every page render.
    "multi_user_enabled", "_load_users_from_store", "use_opaque_sessions",
    "validate_session", "is_authenticated", "extract_provided_credential",
    "get_request_principal", "_should_auto_issue_cookie", "_mint_auth_cookie",
    "verify_api_token", "create_session",
    # Full audit 2026-09-30 (AUD-002/003): the login route ran the user-store
    # read + PBKDF2 at 600,000 iterations (0.2 s) inline, and logout the
    # session delete.
    "authenticate_local_user", "revoke_session",
    "get_mcp_servers_config", "list_mcp_servers",
    "check_config_store", "check_llm_provider",
    "get_appearance", "mint_soul_commitment", "apply_agent_mutation",
    # Memory (Stage 2 S2, 2026-09-26): recall is SQLite scans plus an
    # embedding of the question, federated search adds the knowledge
    # library, the health builders count every table, the past-chats search
    # reads every session. The supervisor ran its per-turn knowledge search
    # on the loop; the memory_search tool and the probe / federated-search
    # routes did too.
    "recall", "federated_search", "build_v2_health", "build_memory_health",
    "search_transcripts", "promote_working_memory", "run_golden_eval",
    # The memory restore: a file copy, the forget journal and turn reconcile.
    "restore_memory_backup",
    # One memory read whole or previewed, and the fill of text the old cut
    # left out: SQLite reads and a chat-store read (2026-11-19).
    "read_episode", "preview_episode", "run_text_fill_pass", "text_fill_counts",
    "count_current_facts", "backfill_vectors",
    # Writing a memory: a chat-store id read, an insert, embeddings, the
    # remote vector index, the Postgres mirror. The supervisor promoted
    # Knowledge Library hits through it inline, on the loop (Memory audit
    # M04); the promotion is gone, and so are the copies it left.
    "mirror_episode", "retire_knowledge_promotions",
    # The forget journal's work: SQLite on both files, the remote index and
    # the mirror (Memory audits M08-M10). Rewinds call it through
    # forget.rewind_memory, which threads it.
    "_forget_rewound_turns", "converge", "apply_pending", "enforce_ledger",
    # Deleting a Knowledge Library: every chunk and FTS row, then the Chroma
    # collection (which may start the client). /kb delete ran it on the loop.
    "delete_library",
    # The memory mirror and forget paths (2026-09-27): each reads SQLite and
    # makes Postgres round trips, one per row it pushes or removes.
    "sync_state_mirror", "remirror_episodes", "remirror_episode_by_id",
    "remirror_belief_by_id", "retire_copy", "legacy_copies", "forget_chat",
    "forget_episode", "chat_remembered", "_chat_kept_out",
    # "About me" (plan C1): the supervisor reads it on every model call.
    "get_about", "set_about",
    # Changes to facts the user stated (the audit's F1, memory/changes.py):
    # the chat apps' /memory changes and the turn's note read and write them.
    "open_changes", "decide_change", "list_changes", "read_changes_note", "mark_noted",
    # Checkpoint retention (2026-09-27): SQLite files and Postgres deletes,
    # one transaction per chat; the task store's single-task delete.
    "run_checkpoint_retention", "retention_setting", "delete_task",
    # A turn's time limit (2026-10-15): the chat's /long state and the
    # setting, both settings reads, asked at the start of every graph run.
    "resolve_turn_budget", "turn_timeout_setting",
    # Third pass (2026-09-30). The restic maintenance handler read its repos
    # on the loop while Postgres was away (a Docker Desktop update) and the
    # guard restarted Kazma. Beside it: the workspace ladder (the workspace
    # store, SQLite with a 5 s busy timeout), which six async tools called
    # directly, and the GitHub helpers -- a token lookup can mint a GitHub
    # App token over the network.
    "restic_available", "ensure_password", "repo_paths",
    "resolve_active_root", "get_active_cwd", "resolve_repo", "resolve_tool_path", "tool_path_or_reason",
    "check_path_access", "_workspace_scope_error", "_get_workspace",
    "notify_file_changed",
    # X drafting's reference documents (2026-10-26): the workspace lookup,
    # then each file read whole.
    "load_references",
    # Whether a file is one Kazma saved from the web (2026-11-15): its first
    # line, read by file_read before it answers.
    "saved_from_web",
    "get_github_token", "github_token_source", "is_oauth_connected", "store_oauth_token", "clear_oauth_token",
    # The GitHub client made with no token reads the space's (the review of
    # Spaces S1-17c): the routes and the GitHub tools made it on the loop.
    # Async code makes it with ``GitHubClient.of_this_space()``. Disconnect's
    # delete of every copy of a sign-in, too.
    "GitHubClient", "forget_github_keys",
    # Chat apps' /cost and /context (2026-10-01): the per-call ledger's
    # totals for a chat (SQLite), and the context report -- the active
    # profile, the window and the trim budget are settings reads, which the
    # context_info tool made on the loop.
    "thread_usage", "context_report",
    # The per-call ledger's write (2026-10-15): a SQLite insert per model
    # call. resilient_chat -- every swarm worker and research model call --
    # wrote it on the loop through a private wrapper; the supervisor and the
    # respond node threaded the write but read the ledger's switch (a
    # settings read) on the loop. Async code awaits arecord_llm_call. The
    # turn's totals and the recent rows are SQLite reads of the same file.
    "record_llm_call", "_record_if_enabled", "turn_usage", "turn_totals",
    "query_recent", "turn_started_epoch",
    # Settings' Models sub-tab (2026-11-08): the models used are a read of
    # the same file (the Model prices card's list of those with no known
    # price went with the card, 2026-12-05).
    "used_models",
    # The Dashboard's usage over time (2026-10-22): the same file, read by
    # a plain-def route.
    "usage_series",
    # The non-stop settings (2026-10-15): kazma.yaml's section, then the
    # settings store over it -- a Postgres round trip on a cache miss. The
    # supervisor's and resilient_chat's failover, the turn's envelope and the
    # runner read them on the loop at every transient failure and turn.
    "get_nonstop_config",
    # Switching the model or provider (2026-10-01): settings and vault
    # writes, then the agent rebinds and the graph is compiled again. The
    # Settings route, the chat's provider switch, setup and the /model menu
    # ran it on the loop.
    "switch_active_model", "switch_active_provider", "ensure_active_model",
    "maybe_activate_provider_for_chat", "switch_model_from_chat",
    # ... and the provider list writes around them: a provider's health after
    # a Test, a saved entry (its key goes to the vault). The Test route wrote
    # both on the loop.
    "set_provider_health", "upsert_provider", "_activate_tested_provider",
    # A settings backup, its restore and the undo (2026-10-01): every stored
    # row read, vault references opened, one batch written.
    "create_backup", "restore_backup", "undo_restore", "backup_text",
    # A chat app's adapter from the saved settings (2026-10-01): settings and
    # vault reads for each platform, and the allowlists applied from them.
    "_read_platform_settings", "_build_chat_adapter", "_build_swarm_sender",
    "apply_adapter_allowlists", "apply_gateway_allowlists",
    # The chat store's lookup by thread (2026-10-01): a Postgres round trip
    # under the store's lock whenever the session is not cached -- up to the
    # pool's 5 s while the database is away. The approve route, the
    # clear-approvals route, the approval timeout and reminder delivery
    # called it on the loop, and so did the helpers below through them.
    "get_by_thread_id", "resolve_session_id", "persisted_hitl_for_thread",
    "_hitl_parts_for_thread", "_resolve_turn",
    # ... and the session minted for a thread the web never opened (a read,
    # then a write, of the same store), and the reply turn a resume joins
    # (the store's copy of the session once the in-memory id is gone).
    "ensure_session_for_thread", "canonical_web_session", "resolve_reply_turn",
    # The reply's own write (2026-10-01): persist_reply -> upsert_reply ->
    # store.transact, which takes the session's thread lock and writes the
    # whole session (Postgres) before releasing it. During an outage every
    # call waited for the pool on the loop.
    "persist_reply", "upsert_reply", "close_reply_turn",
    # The full audit of 2026-10-26 (AUD-006/007/111): the web chat's own
    # wrappers around those writes and the settings reads the tenant
    # middleware, the rate limiter and the capacity bar made on every call.
    "record_instant_turn", "_persist_instant_turn", "_persist_reply",
    "client_tenant_spoof_allowed", "_per_minute", "snapshot_capacity",
    "stamp_last_platform",
    # ... and the capacity bar's draft (2026-12): the install's budgets,
    # read for a chat with nothing saved yet.
    "draft_capacity",
    # ... and the size of the chat's last prompt it shows (2026-12-16): the
    # call ledger and the chat store.
    "last_chat_prompt", "chat_began",
    # ... and the gate registry's sync API (kazma_core.safety.hitl_gates,
    # SQLite, several BEGIN IMMEDIATE): async code awaits its *_async twins.
    # The journal stamped every HITL and done frame through it on the loop
    # (gate_view), and the approve route's 200/409 body too (AUD-111). The
    # live-voice socket's session lookup is a chat-store read.
    "register_gate", "claim_gate", "mark_resuming", "settle_gate", "fail_gate",
    "supersede_gate", "gate_for", "live_gates", "display_gates", "pending_gates",
    "timeout_gate", "boot_sweep", "ensure_gate_schema", "resolve_voice_session", "end_gate",
    # The chat upload's write (up to 20 MB) and the documents settings
    # snapshot the maintenance loop read every pass (AUD-111): a file write
    # and ConfigStore.snapshot, which the names above cannot infer.
    "store_uploaded_attachment", "get_document_config", "get_document_rollout",
    # The document actions' own prelude and postlude (AUD-110): the rollout
    # read, the ACL'd version lookup, the manifest read, the copy of the
    # original, the artifact's catalog write and the whole intake.
    "_require_writes_enabled", "_resolve_current_version", "_ocr_text_payload",
    "_materialize_original", "_audited_artifact", "ingest_stream",
    # The MCP server list through its wrappers (2026-10-01): kazma.yaml, the
    # agent's config and the settings store merged (list_mcp_servers above),
    # which the /mcp page and /api/mcp/servers ran on the loop.
    "get_mcp_servers", "_get_configured_servers",
    # A server's stored OAuth token (settings and vault), read for its badge.
    "oauth_status",
    # Time Travel (audit TT-07/TT-11, 2026-10-14): the gateway fork recorded
    # the new chat's owner (a settings write) and saved its chat row on the
    # loop. The snapshot store's reads and deletes, the recorder built from
    # the settings, the web chat's /replay answer and the audit trail are
    # SQLite and settings reads too.
    "record_thread_owner", "_save_fork_chat", "forget_thread_snapshots",
    "forget_turn_snapshots", "process_recorder", "create_recorder",
    "time_travel_reply", "write_audit_row", "_recent_audit_rows",
    "live_maintenance_config",
    # The Knowledge Library (Knowledge audit KB-S06, 2026-10-14): its store
    # is SQLite under one process-wide lock an ingest holds, the index adds
    # the vector store and the embedder, the journal and the single-operator
    # rule are settings reads. The agent's tools and the gateway's /kb
    # helpers called them on the loop.
    "get_knowledge_store", "get_knowledge_index", "knowledge_index_for",
    "list_auto_inject_libraries", "list_archived_libraries", "archive_library",
    "library_exists", "library_document_ids", "closed_to_documents", "publish_page", "upsert_chunk",
    "fts_search", "fts_coverage", "rebuild_fts", "get_chunks_by_ids",
    "active_chunk_sizes", "list_source_content_hashes", "storage_status",
    "ensure_capacity", "set_vector_status", "vector_status", "search_sync",
    "search_all_sync", "nearest_sync", "build_knowledge_inject", "run_repair_sweep", "kb_refusal",
    "active_for_library", "purge_terminal", "copy_legacy_knowledge",
    # Swarm semantic routing (Swarm audit SW-E10, 2026-10-15): Kazma's
    # embedder on the task and every worker profile (a local model's first
    # call loads it), and its configuration read. The router runs it in a
    # thread within a deadline.
    "semantic_scores",
    # KB-Q01 (2026-10-15): the keyword index's merge after a delete, the
    # vector folders of dropped collections (a directory walk, a catalog
    # read, a client close that waits for calls in flight), and an index
    # rebuilt by copying its vectors.
    "purge_search_index", "release_dropped_vectors", "remove_orphan_segment_folders",
    "rebuild_collection",
    # KB-Q01 follow-up (2026-10-15): the vector catalog's rewrite after a
    # deletion of text (a VACUUM under the client's gate), what a collection
    # holds (catalog reads) and the start of Chroma's system.
    "compact_vectors", "compact_catalog", "holds_text", "only_model", "start_system",
    # KB-Q01's multi-day soak (2026-10-15): an FTS5 merge checked by the shape
    # it left and rebuilt when it kept deleted words, and the keyword-index
    # purge a killed delete left due (finished at open and by the pass).
    "purge_deleted_rows", "drop_deleted_rows", "finish_pending_purge",
    # The search breadth that follows a library's size (2026-10-15): a
    # catalog read, a change to it, and a client close that waits for the
    # calls in flight so every index loads again.
    "collection_size", "fit_search_breadth", "reload_vector_indexes",
    # The guard's dependency record (2026-11-04): settings reads, `docker
    # inspect` and a file write, at boot and on the maintenance sweep.
    "_publish_dependencies", "start_dependency_records",
    # The second lock's arming at start (2026-12-05): apply, a scratch
    # database made and dropped, the proof counting every table. The start
    # runs it through eventloop.run_where_no_loop; that helper and
    # run_coroutine_sync are not listed here -- a guarded branch reaches them
    # only where no loop runs (LLMProvider.reconfigure), which this gate
    # cannot tell -- and tests/test_loops_from_sync_code.py refuses an async
    # body that calls them.
    "arm_at_start",
})


def _called_name(call: ast.Call, aliases: dict[str, str]) -> str:
    fn = call.func
    name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
    return aliases.get(name, name)


def _module_stall_wrappers(tree: ast.AST, aliases: dict[str, str]) -> set[str]:
    """Private sync functions of the module that reach a listed helper.

    The list names functions; a wrapper under another name is invisible to
    it. document_processor's ``_resolve_input`` (the workspace lookup and the
    access check) was called on the loop by eight async tools until
    2026-10-02. Followed inside the module to a fixed point, private
    (``_``) module-level functions only, so a common public name elsewhere is
    never taken for one.
    """
    funcs = {
        node.name: node
        for node in getattr(tree, "body", [])
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_")
    }
    stalls: set[str] = set()
    changed = True
    while changed:
        changed = False
        for name, fn in funcs.items():
            if name in stalls:
                continue
            if any(
                isinstance(node, ast.Call)
                and (_called_name(node, aliases) in _LOOP_STALL_HELPERS
                     or _called_name(node, aliases) in stalls)
                for node in ast.walk(fn)
            ):
                stalls.add(name)
                changed = True
    return stalls


def _loop_stall_helper_calls(tree: ast.AST, extra: frozenset[str] = frozenset()) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    # `from ... import recall as v2_recall` calls the helper by another name:
    # the memory_search tool ran recall on the loop that way until 2026-09-27,
    # after the S2 pass had listed it as fixed.
    aliases = {
        a.asname: a.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for a in node.names
        if a.asname and a.name in _LOOP_STALL_HELPERS
    }
    module_helpers = _LOOP_STALL_HELPERS | _module_stall_wrappers(tree, aliases) | extra

    def nested_wrappers(fn: ast.AsyncFunctionDef, known: frozenset[str]) -> frozenset[str]:
        """Sync functions defined inside *fn* that reach a helper.

        A nested sync def is what ``to_thread`` runs only when it is handed to
        it; called directly from the async body it runs on the loop. The SSE
        stream's ``_persist_now`` (a whole-session upsert) was called that way
        every 50 streamed characters and this gate counted it as threaded
        (audit 2026-10-26 AUD-006).
        """
        nested = [n for n in ast.walk(fn) if isinstance(n, ast.FunctionDef)]
        local: set[str] = set()
        changed = True
        while changed:
            changed = False
            for n in nested:
                if n.name in local:
                    continue
                reach = known | local
                if any(
                    isinstance(c, ast.Call) and _called_name(c, aliases) in reach
                    for c in ast.walk(n)
                ):
                    local.add(n.name)
                    changed = True
        return frozenset(local)

    def visit(node: ast.AST, in_async: bool, helpers: frozenset[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.AsyncFunctionDef):
                visit(child, True, helpers | nested_wrappers(child, helpers))
            elif isinstance(child, (ast.FunctionDef, ast.Lambda)):
                visit(child, False, helpers)  # what to_thread runs
            else:
                if in_async and isinstance(child, ast.Call):
                    name = _called_name(child, aliases)
                    if name in helpers:
                        found.append((child.lineno, name))
                visit(child, in_async, helpers)

    visit(tree, False, frozenset(module_helpers))
    return found


def test_a_nested_sync_def_called_from_async_code_is_on_the_loop():
    """The gate's AUD-006 blind spot, planted: calling the nested def is on
    the loop; handing it to to_thread is not."""
    src = (
        "import asyncio\n"
        "async def stream():\n"
        "    def _persist_now():\n"
        "        persist_reply('s', 1, 'x')\n"
        "    _persist_now()\n"
        "    await asyncio.to_thread(_persist_now)\n"
    )
    found = _loop_stall_helper_calls(ast.parse(src))
    assert found == [(5, "_persist_now")]


def test_loop_stall_helpers_are_not_called_on_the_loop():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line} {name}()" for line, name in _loop_stall_helper_calls(tree)]
    assert not offenders, (
        "A helper a loop-stall dump caught blocking the event loop is called "
        "directly in async code. Every SSE/WebSocket stream and the guard's "
        "health probe wait on it.\nFix: `await asyncio.to_thread(helper, ...)`.\n  "
        + "\n  ".join(offenders)
    )


#: The memory path (Memory audit M34): its async code must not reach a listed
#: helper through ANOTHER module's function either. Undo resolved its tenant
#: on the loop: ``_consume_undo`` -> ``_memory_tenant_id`` ->
#: ``tenant_isolation.multi_user_or_production`` -> ``multi_user_enabled``
#: (a settings read) -- three hops, two modules, invisible to the in-module
#: inference. Scoped to the memory path: product-wide it names ~130 sites
#: in other areas, each its own change.
_MEMORY_PATH = ("kazma-ui/kazma_ui/memory_api.py", "kazma-ui/kazma_ui/routes_direct/memory.py",
                "kazma-core/kazma_core/agent/tool_builtins/memory.py", "kazma-core/kazma_core/memory/")


def _module_of(path: Path) -> str:
    parts = _rel(path).split("/")
    if parts[0].startswith("kazma-"):
        parts = parts[1:]
    mod = ".".join(parts)[:-3]
    return mod[: -len(".__init__")] if mod.endswith(".__init__") else mod


def _kazma_imports(tree: ast.AST) -> dict[str, str]:
    """Local name -> ``module:function`` for every ``from kazma_x... import``."""
    return {
        a.asname or a.name: f"{node.module}:{a.name}"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("kazma_")
        for a in node.names
    }


def _qualified_stall_helpers(trees: dict[str, ast.AST]) -> set[str]:
    """Every ``module:function`` (public or private) that reaches a listed
    helper, following calls into other Kazma modules by their import, to a
    fixed point. A call is resolved through its module's own binding, never by
    a bare name, so another module's function of the same name is not taken."""
    graph: dict[str, set[str]] = {}
    for mod, tree in trees.items():
        imports = _kazma_imports(tree)
        local = {n.name for n in getattr(tree, "body", []) if isinstance(n, ast.FunctionDef)}
        for fn in getattr(tree, "body", []):
            if not isinstance(fn, ast.FunctionDef):
                continue
            callees: set[str] = set()
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    name = node.func.id
                    if name in _LOOP_STALL_HELPERS:
                        callees.add("<helper>")
                    elif name in local:
                        callees.add(f"{mod}:{name}")
                    elif name in imports:
                        callees.add(imports[name])
            graph[f"{mod}:{fn.name}"] = callees
    stalls = {q for q, callees in graph.items() if "<helper>" in callees}
    changed = True
    while changed:
        changed = False
        for q, callees in graph.items():
            if q not in stalls and callees & stalls:
                stalls.add(q)
                changed = True
    return stalls


def _bound_stall_names(mod: str, tree: ast.AST, stalls: set[str]) -> frozenset[str]:
    """Names in *mod* that call a qualified stall helper: its own functions and
    the ones it imports."""
    imports = _kazma_imports(tree)
    local = {n.name for n in getattr(tree, "body", []) if isinstance(n, ast.FunctionDef)}
    names = {n for n in local if f"{mod}:{n}" in stalls}
    names |= {n for n, q in imports.items() if q in stalls}
    return frozenset(names)


#: Each area held to the cross-module rule: its async code reaches no
#: loop-stall helper through another module's function, public or imported.
#: An area joins when its audit's loop-stall row closes -- one line each
#: (Memory M34; Swarm SW-E07; Scheduled SCH-E10, Knowledge KB-S06 and Time
#: Travel TT-07 add theirs).
_CROSS_MODULE_AREAS: dict[str, tuple[str, ...]] = {
    "memory": _MEMORY_PATH,
    "swarm": ("kazma-core/kazma_core/swarm/", "kazma-ui/kazma_ui/swarm_panel/",
              "kazma-ui/kazma_ui/swarm_sse.py"),
    # Scheduled audit SCH-E10 / S11: the zone, the tenant rule, the delivery
    # address and the graph build were read on the loop through wrappers.
    "scheduled": ("kazma-core/kazma_core/cron/", "kazma-ui/kazma_ui/scheduled_api.py",
                  "kazma-skills/kazma_skills/native/task_scheduler_cron/",
                  "kazma-skills/kazma_skills/native/x_publisher/tools.py"),
    "time_travel": ("kazma-core/kazma_core/time_travel.py", "kazma-core/kazma_core/time_travel_audit.py",
                    "kazma-ui/kazma_ui/thread_rewind.py", "kazma-ui/kazma_ui/thread_locks.py",
                    "kazma-ui/kazma_ui/replay_routes.py", "kazma-ui/kazma_ui/sse_chat/_time_travel.py"),
    "knowledge": ("kazma-core/kazma_core/stores/knowledge.py",
                  "kazma-core/kazma_core/stores/knowledge_index.py",
                  "kazma-core/kazma_core/stores/knowledge_ingest.py",
                  "kazma-core/kazma_core/stores/knowledge_lifecycle.py",
                  "kazma-core/kazma_core/agent/tool_builtins/knowledge.py",
                  "kazma-core/kazma_core/web_acquire/crawl_jobs.py",
                  "kazma-ui/kazma_ui/kb_api.py"),
    # The full audit of 2026-10-26 (AUD-111) closed the rest, package by
    # package, with the inference that follows methods, sibling closures,
    # modules imported whole and settings-store use (below): the web app
    # (routes, SSE chat, voice, X, settings, the journal's gate views), the
    # chat apps (adapters, the turn handler, slash commands), the core (the
    # supervisor, tool worker and registry, the LLM provider and model
    # registry, MCP, runs, documents, backup, observability, voice, web
    # acquisition, X, the CLI), the skills, the TUI and the CLI.
    "web_app": ("kazma-ui/kazma_ui/",),
    "chat_apps": ("kazma-gateway/kazma_gateway/",),
    "core": ("kazma-core/kazma_core/",),
    "skills": ("kazma-skills/kazma_skills/",),
    "tui": ("kazma-tui/kazma_tui/",),
    "cli": ("kazma-cli/kazma_cli/",),
}

#: The areas also held to the first, name-following inference (the memory
#: path's M34 rule: a call matched by a bound name, ``x._consume()`` too).
#: The rest are held to the resolving inference alone: matched by name, a
#: method named like a stalling function (``Path(...).resolve()`` beside an
#: imported ``resolve``) would be taken for it.
_NAME_FOLLOWING_AREAS = frozenset({"memory", "swarm", "scheduled", "time_travel", "knowledge"})


@functools.lru_cache(maxsize=1)
def _product_trees() -> tuple[dict[str, ast.AST], dict[str, Path], frozenset[str]]:
    trees: dict[str, ast.AST] = {}
    paths: dict[str, Path] = {}
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        trees[_module_of(path)] = tree
        paths[_module_of(path)] = path
    return trees, paths, frozenset(_qualified_stall_helpers(trees))


# ── The import-following inference, product-wide (audit 2026-10-26 AUD-111) ──
#
# The memory-path inference above follows only bare-name calls into
# module-level functions, from helper names alone. The audit found the same
# class everywhere else through shapes it cannot see:
#   * a method: ``self._live_voice_settings()``, ``LLMProvider._known_models_for(...)``
#     (settings, vault and discovered models on every model id with a "/");
#   * a sibling closure of the route: ``misc.py``'s ``_health_body`` ->
#     ``_is_caller_admin`` -> ``admin_decision`` -- nested defs of the SYNC
#     method that registers the routes, called from the async route beside them;
#   * a module imported whole: ``ops_alerts.alert(...)``;
#   * a settings-store read that is in no list: ``is_gateway_admin`` reads
#     ``get_config_store().get(...)`` on every chat-app button press.
# So a function is a stall when it calls a listed helper (by name, or by an
# import under another name) OR uses the settings store itself (the same
# receiver rule as the settings gate below), or calls such a function --
# resolved through its own module's bindings: a module function, an import,
# ``self``/``cls``/a class's method, a module imported whole -- to a fixed
# point. In async code a call is on the loop unless it is inside a nested def
# or lambda (what to_thread runs); a decorator or a default argument is
# evaluated where the function is defined, not in its body.


class _StallModule:
    """One module's bindings, enough to resolve a call to ``module:qualname``."""

    def __init__(self, name: str, tree: ast.AST, is_pkg: bool, module_names: set[str]) -> None:
        self.name, self.tree = name, tree
        self.imports: dict[str, str] = {}
        self.modules: dict[str, str] = {}
        pkg = name if is_pkg else name.rpartition(".")[0]
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = pkg.split(".")
                    if node.level > 1:
                        parts = parts[: -(node.level - 1)]
                    base = ".".join(parts + ([base] if base else []))
                if not base.startswith("kazma_"):
                    continue
                for a in node.names:
                    local, full = a.asname or a.name, f"{base}.{a.name}"
                    if full in module_names:
                        self.modules[local] = full
                    else:
                        self.imports[local] = f"{base}:{a.name}"
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.startswith("kazma_") and a.asname:
                        self.modules[a.asname] = a.name
        body = getattr(tree, "body", [])
        self.funcs = {n.name for n in body if isinstance(n, ast.FunctionDef)}
        self.classes = {n.name for n in body if isinstance(n, ast.ClassDef)}

    def resolve(self, call: ast.Call, cls: str | None) -> str | None:
        fn = call.func
        if isinstance(fn, ast.Name):
            if fn.id in self.funcs:
                return f"{self.name}:{fn.id}"
            return self.imports.get(fn.id)
        if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
            x, attr = fn.value.id, fn.attr
            if x in ("self", "cls") and cls:
                return f"{self.name}:{cls}.{attr}"
            if x in self.classes:
                return f"{self.name}:{x}.{attr}"
            if x in self.modules:
                return f"{self.modules[x]}:{attr}"
            if x in self.imports:
                return f"{self.imports[x]}.{attr}"
        return None


def _store_bound_names(fn: ast.AST, mod: _StallModule | None = None) -> set[str]:
    """Names a function binds from ``get_config_store()`` (or an alias of it)."""
    names: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            f = node.value.func
            called = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if mod is not None and isinstance(f, ast.Name) and f.id in mod.imports:
                called = mod.imports[f.id].rpartition(":")[2]
            if called == "get_config_store":
                names.update(t.id for t in node.targets if isinstance(t, ast.Name))
    return names


def _body_calls(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.Call]:
    """The calls made when *fn* runs: its own body, the lambdas in it, and the
    nested defs it calls by name -- never a nested def it only hands on
    (``Thread(target=...)``, ``to_thread(...)``): that runs elsewhere."""
    def own(nodes: list[ast.AST]) -> tuple[list[ast.Call], dict[str, ast.FunctionDef]]:
        calls: list[ast.Call] = []
        defs: dict[str, ast.FunctionDef] = {}
        stack = list(nodes)
        while stack:
            n = stack.pop()
            if isinstance(n, ast.FunctionDef):
                defs[n.name] = n
                continue
            if isinstance(n, (ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(n, ast.Call):
                calls.append(n)
            stack.extend(ast.iter_child_nodes(n))
        return calls, defs

    calls, defs = own(list(fn.body))
    done: set[str] = set()
    i = 0
    while i < len(calls):
        c = calls[i]
        i += 1
        if isinstance(c.func, ast.Name) and c.func.id in defs and c.func.id not in done:
            done.add(c.func.id)
            more, inner = own(list(defs[c.func.id].body))
            calls += more
            defs.update({k: v for k, v in inner.items() if k not in defs})
    return calls


def _is_stall_seed(call: ast.Call, bound: set[str], resolved: str | None) -> bool:
    """A listed helper by name (or reached under another name), or the settings store."""
    fn = call.func
    if _called_name(call, {}) in _LOOP_STALL_HELPERS:
        return True
    if resolved and resolved.rpartition(":")[2].rpartition(".")[2] in _LOOP_STALL_HELPERS:
        return True
    return (isinstance(fn, ast.Attribute) and fn.attr in _SYNC_STORE_METHODS
            and _is_store_receiver(fn.value, bound))


#: Sync functions that reach a helper only when NOT on a loop: called on one,
#: they hand every read to a task or a thread. Each names the behavioural test
#: that runs it on a real loop and proves it. The graph treats them as clean;
#: anything else they reach on the loop is still found through their callers.
_OFF_THE_LOOP_WHEN_ON_IT: dict[str, str] = {
    "kazma_core.observability.ops_alerts:_dispatch": (
        "on a running loop it spawns the delivery task, which asks _has_any_sink "
        "(a settings read) in a thread; only the off-loop branch asks it inline -- "
        "tests/test_ops_alert_delivery.py::test_an_alert_raised_on_the_loop_reads_no_setting_there"
    ),
    "kazma_core.swarm.engine:SwarmEngine._close_open_checkpoint": (
        "on a running loop it settles the pipeline's gate rows in a background "
        "to_thread task; only with no loop in the thread does it settle inline -- "
        "tests/test_hitl_gate_swarm_pipeline.py::"
        "test_closing_a_checkpoint_on_the_loop_settles_its_gates_in_a_thread"
    ),
    "kazma_core.swarm.shared_approvals:resolve_from_callback": (
        "on a running loop it decides in a background to_thread task (whose request "
        "it is, then the decision); only with no loop in the thread does it decide "
        "inline -- tests/test_swarm_spaces.py::"
        "test_a_chat_button_pressed_on_the_loop_reads_whose_request_off_it"
    ),
}


#: Calls, by (file, called name), that reach a helper only on a branch these
#: call sites never take, each with why. The function stays a stall for
#: every other caller.
_CALLS_THAT_READ_NOTHING_HERE: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/proxy/base.py", "get_scraping_client"): (
        "probe_proxy passes proxy=; the active-route lookup (a settings read) runs "
        "only without it. Building the client inside the 15 s deadline and after "
        "the capacity admission is what tests/test_proxy_routing_safety.py's "
        "deadline and refusal tests hold"
    ),
}


def _extended_stalls(mods: dict[str, _StallModule]) -> frozenset[str]:
    """Every ``module:function`` / ``module:Class.method`` (sync) reaching a seed."""
    graph: dict[str, set[str]] = {}
    for m, mod in mods.items():
        def add(q: str, fn: ast.FunctionDef, cls: str | None, mod: _StallModule = mod) -> None:
            if q in _OFF_THE_LOOP_WHEN_ON_IT:
                graph[q] = set()
                return
            bound = _store_bound_names(fn, mod)
            callees: set[str] = set()
            for node in _body_calls(fn):
                r = mod.resolve(node, cls)
                if _is_stall_seed(node, bound, r):
                    callees.add("<seed>")
                elif r:
                    callees.add(r)
            graph[q] = callees

        for n in getattr(mod.tree, "body", []):
            if isinstance(n, ast.FunctionDef):
                add(f"{m}:{n.name}", n, None)
            elif isinstance(n, ast.ClassDef):
                for k in n.body:
                    if isinstance(k, ast.FunctionDef):
                        add(f"{m}:{n.name}.{k.name}", k, n.name)
    stalls = {q for q, callees in graph.items() if "<seed>" in callees}
    changed = True
    while changed:
        changed = False
        for q, callees in graph.items():
            if q not in stalls and callees & stalls:
                stalls.add(q)
                changed = True
    return frozenset(stalls)


def _scope_defs(fn: ast.AST) -> list[ast.FunctionDef]:
    """The sync defs a function's own body defines (not those of nested defs)."""
    out: list[ast.FunctionDef] = []
    stack = list(getattr(fn, "body", []))
    while stack:
        n = stack.pop()
        if isinstance(n, ast.FunctionDef):
            out.append(n)
        elif not isinstance(n, (ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(n))
    return out


def _extended_loop_calls(mod: _StallModule, stalls: frozenset[str]) -> list[tuple[int, str]]:
    """Calls made on the event loop that reach a seed: (line, what was called)."""
    found: list[tuple[int, str]] = []

    def reaches(call: ast.Call, cls: str | None, bound: set[str], local: frozenset[str]) -> str | None:
        r = mod.resolve(call, cls)
        fn = call.func
        if isinstance(fn, ast.Name) and fn.id in local:
            return fn.id
        if _is_stall_seed(call, bound, r) or (r is not None and r in stalls):
            if isinstance(fn, ast.Name):
                return fn.id
            return (r.split(":", 1)[1] if r else getattr(fn, "attr", "?"))
        return None

    def scope_stalls(fn: ast.AST, cls: str | None, outer: frozenset[str]) -> frozenset[str]:
        """Nested sync defs of *fn* reaching a seed, through each other too."""
        defs = _scope_defs(fn)
        outer_bound = _store_bound_names(fn, mod)
        local: set[str] = set()
        changed = True
        while changed:
            changed = False
            for d in defs:
                if d.name in local:
                    continue
                bound = outer_bound | _store_bound_names(d, mod)
                known = outer | frozenset(local)
                if any(reaches(c, cls, bound, known) for c in _body_calls(d)):
                    local.add(d.name)
                    changed = True
        return outer | frozenset(local)

    def walk(node: ast.AST, in_async: bool, cls: str | None, local: frozenset[str]) -> None:
        if isinstance(node, ast.ClassDef):
            for d in node.decorator_list:
                walk(d, in_async, cls, local)
            for s in node.body:
                walk(s, False, node.name, local)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # Decorators and defaults run where the function is defined.
            for d in [*node.decorator_list, node.args]:
                walk(d, in_async, cls, local)
            inner = scope_stalls(node, cls, local)
            for s in node.body:
                walk(s, isinstance(node, ast.AsyncFunctionDef), cls, inner)
            return
        if isinstance(node, ast.Lambda):
            walk(node.args, in_async, cls, local)
            walk(node.body, False, cls, local)  # what to_thread runs
            return
        if in_async and isinstance(node, ast.Call):
            # A direct settings-store call in async code is the settings
            # gate's to report; this one names the wrappers it cannot see.
            fn = node.func
            direct_store = (isinstance(fn, ast.Attribute) and fn.attr in _SYNC_STORE_METHODS)
            what = None if direct_store else reaches(node, cls, set(), local)
            if what:
                found.append((node.lineno, what))
        for child in ast.iter_child_nodes(node):
            walk(child, in_async, cls, local)

    walk(mod.tree, False, None, frozenset())
    return sorted(found)


@functools.lru_cache(maxsize=1)
def _extended_index() -> tuple[dict[str, _StallModule], dict[str, Path], frozenset[str]]:
    trees, paths, _ = _product_trees()
    names = set(trees)
    mods = {m: _StallModule(m, t, paths[m].name == "__init__.py", names) for m, t in trees.items()}
    return mods, paths, _extended_stalls(mods)


def _in_area(rel: str, prefixes: tuple[str, ...]) -> bool:
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in prefixes)


@pytest.mark.parametrize("area", sorted(_CROSS_MODULE_AREAS))
def test_an_area_reaches_no_helper_through_another_module(area: str):
    trees, paths, stalls = _product_trees()
    mods, _, ext_stalls = _extended_index()
    offenders: list[str] = []
    for mod, tree in trees.items():
        rel = _rel(paths[mod])
        if not _in_area(rel, _CROSS_MODULE_AREAS[area]):
            continue
        found = {
            (line, name) for line, name in _extended_loop_calls(mods[mod], ext_stalls)
            if (rel, name.rpartition(".")[2]) not in _CALLS_THAT_READ_NOTHING_HERE
        }
        if area in _NAME_FOLLOWING_AREAS:
            extra = _bound_stall_names(mod, tree, set(stalls))
            found |= set(_loop_stall_helper_calls(tree, extra))
        offenders += [f"{rel}:{line} {name}()" for line, name in sorted(found)]
    assert not offenders, (
        f"Async {area} code reaches a loop-stall helper through another module's function.\n"
        "Fix: `await asyncio.to_thread(...)`, or make a route that never awaits a plain `def`.\n  "
        + "\n  ".join(offenders))


def test_every_product_module_is_in_an_area():
    """A new package or folder is held to the rule the day it is added."""
    _, paths, _ = _product_trees()
    prefixes = tuple(p for ps in _CROSS_MODULE_AREAS.values() for p in ps)
    outside = sorted(_rel(p) for p in paths.values() if not _in_area(_rel(p), prefixes))
    assert not outside, outside


def test_each_off_the_loop_declaration_names_a_function_and_its_proof():
    """A declaration that outlives its function, or names a test that does
    not exist, excuses nothing."""
    mods, _, _ = _extended_index()
    for qualname, reason in _OFF_THE_LOOP_WHEN_ON_IT.items():
        mod, _, name = qualname.partition(":")
        assert mod in mods, qualname
        cls, _, meth = name.rpartition(".")
        body = getattr(mods[mod].tree, "body", [])
        scope = next((n.body for n in body if isinstance(n, ast.ClassDef) and n.name == cls), body) if cls else body
        assert any(isinstance(n, ast.FunctionDef) and n.name == meth for n in scope), qualname
        test_file, _, test_name = reason.rpartition("tests/")[2].partition("::")
        source = (REPO_ROOT / "tests" / test_file).read_text(encoding="utf-8")
        assert f"def {test_name}(" in source, (qualname, test_file, test_name)
    # A call-site excuse is stale once that file no longer makes the call.
    mods, paths, stalls = _extended_index()
    by_rel = {_rel(p): m for m, p in paths.items()}
    for (rel, name), _why in _CALLS_THAT_READ_NOTHING_HERE.items():
        found = _extended_loop_calls(mods[by_rel[rel]], stalls)
        assert any(n.rpartition(".")[2] == name for _, n in found), (rel, name)


#: The shapes AUD-111 found, each in two modules: the first inference saw none.
_AUD111_SHAPES = {
    "kazma_x.store": (
        "from kazma_core.config_store import get_config_store\n"
        "def admin_decision(request):\n"
        "    return validate_session(request)\n"
        "def is_gateway_admin(sender):\n"
        "    return sender in get_config_store().get('connectors.x.allowed', '')\n"
        "class Provider:\n"
        "    def _known_models_for(self, url):\n"
        "        cs = get_config_store()\n"
        "        return cs.get('registry.discovered_models')\n"
    ),
    "kazma_x.routes": (
        "import asyncio\n"
        "from kazma_x import store\n"
        "from kazma_x.store import Provider, admin_decision, is_gateway_admin\n"
        "class Routes:\n"
        "    def register(self):\n"
        "        def _is_caller_admin(request):\n"
        "            return admin_decision(request) == 'ok'\n"
        "        def _health_body(request):\n"
        "            return {'admin': _is_caller_admin(request)}\n"
        "        async def health(request):\n"
        "            return _health_body(request)\n"                              # 11: sibling closure
        "        async def health_fixed(request):\n"
        "            return await asyncio.to_thread(_health_body, request)\n"
        "    def _voice(self):\n"
        "        return store.is_gateway_admin('x')\n"
        "    async def on_press(self, sender):\n"
        "        if not is_gateway_admin(sender):\n"                           # 17: settings-store seed
        "            return\n"
        "        return self._voice()\n"                                       # 19: a method
        "    async def chat(self, url):\n"
        "        return Provider._known_models_for(None, url)\n"               # 21: a class's method
        "    async def ops(self):\n"
        "        store.is_gateway_admin('x')\n"                                # 23: a module imported whole
        "        await asyncio.to_thread(store.is_gateway_admin, 'x')\n"
        "    @staticmethod\n"
        "    async def route(dep=store.is_gateway_admin('default')):\n"       # defined, not run, here
        "        return dep\n"
    ),
}


def _shape_modules() -> dict[str, _StallModule]:
    trees = {m: ast.parse(src) for m, src in _AUD111_SHAPES.items()}
    return {m: _StallModule(m, t, False, set(trees) | {"kazma_x"}) for m, t in trees.items()}


def test_the_resolving_inference_finds_each_aud111_shape():
    """Negative control: each planted wrapper is found, the threaded twin is
    not, and the first inference -- bare names into module functions -- sees
    none of them."""
    mods = _shape_modules()
    stalls = _extended_stalls(mods)
    assert {"kazma_x.store:admin_decision", "kazma_x.store:is_gateway_admin",
            "kazma_x.store:Provider._known_models_for", "kazma_x.routes:Routes._voice"} <= stalls
    found = _extended_loop_calls(mods["kazma_x.routes"], stalls)
    assert [line for line, _ in found] == [11, 17, 19, 21, 23], found

    trees = {m: ast.parse(src) for m, src in _AUD111_SHAPES.items()}
    old = _qualified_stall_helpers(trees)
    extra = _bound_stall_names("kazma_x.routes", trees["kazma_x.routes"], old)
    assert [line for line, _ in _loop_stall_helper_calls(trees["kazma_x.routes"], extra)] == []


def test_a_nested_def_handed_to_a_thread_is_not_its_parents_call():
    """consolidator's shape: a sync function starts a thread whose target does
    the I/O; calling the function is not the I/O. A nested def it CALLS is."""
    src = (
        "import asyncio, threading\n"
        "def schedule(msgs):\n"
        "    def _run():\n"
        "        recall(msgs)\n"
        "    threading.Thread(target=_run).start()\n"
        "def inline(msgs):\n"
        "    def _run():\n"
        "        recall(msgs)\n"
        "    return _run()\n"
        "async def turn(msgs):\n"
        "    schedule(msgs)\n"
        "    inline(msgs)\n"
    )
    mods = {"kazma_x.c": _StallModule("kazma_x.c", ast.parse(src), False, {"kazma_x.c"})}
    stalls = _extended_stalls(mods)
    assert "kazma_x.c:inline" in stalls and "kazma_x.c:schedule" not in stalls
    assert _extended_loop_calls(mods["kazma_x.c"], stalls) == [(12, "inline")]


def test_a_function_declared_off_the_loop_is_clean_and_its_callers_too(monkeypatch):
    """The declaration excuses the declared function alone."""
    src = (
        "def _dispatch(text):\n"
        "    return _has_any_sink()\n"
        "def alert(text):\n"
        "    _dispatch(text)\n"
        "    return _ops_channels()\n"
        "async def report():\n"
        "    alert('x')\n"
        "    _dispatch('x')\n"
    )
    mods = {"kazma_x.a": _StallModule("kazma_x.a", ast.parse(src), False, {"kazma_x.a"})}
    monkeypatch.setitem(_OFF_THE_LOOP_WHEN_ON_IT, "kazma_x.a:_dispatch", "planted")
    stalls = _extended_stalls(mods)
    assert "kazma_x.a:_dispatch" not in stalls
    # alert still reaches _ops_channels inline: found.
    assert _extended_loop_calls(mods["kazma_x.a"], stalls) == [(7, "alert")]


def test_the_cross_module_inference_follows_the_undo_chain():
    """Negative control: undo's shape -- two modules, three hops."""
    trees = {
        "kazma_x.tenancy": ast.parse(
            "def multi_user_or_production():\n    return multi_user_enabled()\n"),
        "kazma_x.api": ast.parse(
            "from kazma_x.tenancy import multi_user_or_production\n"
            "def _tenant():\n    return 'a' if multi_user_or_production() else 'b'\n"
            "def _consume(token):\n    return _tenant()\n"
            "async def undo(token):\n    return _consume(token)\n"
            "async def undo_fixed(token):\n    return await asyncio.to_thread(_consume, token)\n"),
    }
    stalls = _qualified_stall_helpers(trees)
    assert {"kazma_x.tenancy:multi_user_or_production", "kazma_x.api:_tenant", "kazma_x.api:_consume"} <= stalls
    extra = _bound_stall_names("kazma_x.api", trees["kazma_x.api"], stalls)
    assert _loop_stall_helper_calls(trees["kazma_x.api"], extra) == [(7, "_consume")]
    # Without following the import, the in-module inference sees nothing.
    assert _loop_stall_helper_calls(trees["kazma_x.api"]) == []


def test_loop_stall_gate_catches_the_watchdog_shape():
    """Negative control (§28): the pre-fix HITL watchdog tick."""
    bad = (
        "async def _watchdog_loop():\n"
        "    cfg = get_hitl_config()\n"
        "    record_watcher(kind='ui')\n"
        "    def later():\n"
        "        return get_hitl_config()\n"
    )
    good = (
        "async def _watchdog_loop():\n"
        "    cfg = await asyncio.to_thread(get_hitl_config)\n"
        "    await asyncio.to_thread(record_watcher, kind='ui')\n"
    )
    assert _loop_stall_helper_calls(ast.parse(bad)) == [(2, "get_hitl_config"), (3, "record_watcher")]
    assert _loop_stall_helper_calls(ast.parse(good)) == []
    # The memory_search shape: the helper under another name.
    aliased = (
        "async def memory_search(query):\n"
        "    from kazma_core.memory.recall import recall as v2_recall\n"
        "    return v2_recall(query)\n"
    )
    assert _loop_stall_helper_calls(ast.parse(aliased)) == [(3, "recall")]
    # file_read asked the document parser registry on the loop until
    # 2026-10-13 (local binary probes; a broker socket in the container
    # profile); it now asks from a thread.
    reads_a_registry = (
        "async def file_read(path):\n"
        "    from kazma_core.documents.registry import get_parser_registry\n"
        "    capability = get_parser_registry().capability_for_extension(path)\n"
    )
    assert _loop_stall_helper_calls(ast.parse(reads_a_registry)) == [(3, "get_parser_registry")]


def test_loop_stall_gate_follows_a_private_wrapper():
    """Negative control: document_processor's ``_resolve_input`` shape.

    A private sync function reaching a listed helper, through another private
    one, is a helper itself; a public name is never inferred (it could be any
    other module's function of that name).
    """
    bad = (
        "def _resolve_input(path):\n"
        "    p = resolve_tool_path(path)\n"
        "    return p, _workspace_scope_error(p, path, 'reads')\n"
        "def _outer(path):\n"
        "    return _resolve_input(path)\n"
        "async def read_document(path):\n"
        "    return _outer(path)\n"
    )
    good = bad.replace("    return _outer(path)\n", "    return await asyncio.to_thread(_outer, path)\n")
    public = bad.replace("_outer", "outer")
    assert _loop_stall_helper_calls(ast.parse(bad)) == [(7, "_outer")]
    assert _loop_stall_helper_calls(ast.parse(good)) == []
    assert _loop_stall_helper_calls(ast.parse(public)) == []


def test_loop_stall_gate_catches_the_old_ledger_write():
    """Negative control: resilient_chat's ledger row before 2026-10-15 -- a
    private sync wrapper around the SQLite write, called after every model
    call in async code."""
    old = (
        "def _record(**kwargs):\n"
        "    from kazma_core.observability.llm_ledger import record_llm_call\n"
        "    record_llm_call(**kwargs)\n"
        "async def resilient_chat(client, messages):\n"
        "    response = await client.chat(messages)\n"
        "    _record(thread_id='t', status='ok')\n"
        "    return response\n"
    )
    new = (
        "async def _record(**kwargs):\n"
        "    from kazma_core.observability.llm_ledger import arecord_llm_call\n"
        "    await arecord_llm_call(**kwargs)\n"
        "async def resilient_chat(client, messages):\n"
        "    response = await client.chat(messages)\n"
        "    await _record(thread_id='t', status='ok')\n"
        "    return response\n"
    )
    assert _loop_stall_helper_calls(ast.parse(old)) == [(6, "_record")]
    assert _loop_stall_helper_calls(ast.parse(new)) == []


# ── 2f'''. The settings store is never used on the event loop (2026-09-30) ──
#
# On Postgres a settings read that misses the cache, and every write, is a
# network round trip made with the store's lock held -- and during a
# database outage it waits the pool timeout (5 s) per call. On 2026-09-28 a
# Docker Desktop update took Postgres away for two minutes; the heartbeat's
# atomic_update and the restic maintenance handler's read sat on the loop,
# the health probe timed out, and the guard restarted Kazma. 93 direct calls
# in async code were converted that day. A call in async code goes through
# `asyncio.to_thread(store.get, ...)`, or the function is a plain `def`
# (FastAPI threadpools a sync route; the tool registry threads a sync tool).

_SYNC_STORE_METHODS = frozenset({
    "get", "set", "set_if_absent", "batch_set", "atomic_update", "delete",
    "get_category", "get_all", "transaction", "export_yaml", "import_yaml",
    "reconcile_from_yaml", "reset_all",
})


def _is_store_receiver(node: ast.expr, bound: set[str]) -> bool:
    """``get_config_store()``, a name bound from it, or ``*.config_store``."""
    if isinstance(node, ast.Call):
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
        return name == "get_config_store"
    if isinstance(node, ast.Name):
        return node.id in bound or "config_store" in node.id
    if isinstance(node, ast.Attribute):
        return "config_store" in node.attr
    return False


def _settings_calls_on_the_loop(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []

    def bound_names(fn: ast.AsyncFunctionDef) -> set[str]:
        names: set[str] = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                f = node.value.func
                if (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")) == "get_config_store":
                    names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        return names

    def visit(node: ast.AST, bound: set[str] | None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.AsyncFunctionDef):
                visit(child, bound_names(child))
                continue
            if isinstance(child, (ast.FunctionDef, ast.Lambda)):
                visit(child, None)  # what to_thread runs
                continue
            if (
                bound is not None
                and isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr in _SYNC_STORE_METHODS
                and _is_store_receiver(child.func.value, bound)
            ):
                found.append((child.lineno, child.func.attr))
            visit(child, bound)

    visit(tree, None)
    return found


def test_the_settings_store_is_not_used_on_the_loop():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line} .{meth}()" for line, meth in _settings_calls_on_the_loop(tree)]
    assert not offenders, (
        "A settings-store call runs on the event loop. On Postgres it is a "
        "round trip under the store's lock -- up to 5 s each while the "
        "database is away -- and every chat stream and the guard's health "
        "probe wait on it.\nFix: `await asyncio.to_thread(store.get, key)`, "
        "or make the function a plain `def`.\n  " + "\n  ".join(offenders)
    )


def test_the_settings_gate_sees_each_shape():
    """Negative control: the shapes converted on 2026-09-30 are all flagged."""
    bad = (
        "async def heartbeat():\n"
        "    get_config_store().atomic_update('k', lambda v: v)\n"
        "async def route(self):\n"
        "    cs = get_config_store()\n"
        "    cs.get('a')\n"
        "    self.config_store.set('b', 1)\n"
        "    ctx.config_store.batch_set([])\n"
    )
    good = (
        "async def heartbeat():\n"
        "    await asyncio.to_thread(get_config_store().atomic_update, 'k', lambda v: v)\n"
        "async def route(self):\n"
        "    cs = get_config_store()\n"
        "    def _read():\n"
        "        return cs.get('a')\n"
        "    await asyncio.to_thread(_read)\n"
        "def sync_route():\n"
        "    get_config_store().get('a')\n"
        "async def not_the_store(d):\n"
        "    return d.get('a')\n"
    )
    assert _settings_calls_on_the_loop(ast.parse(bad)) == [
        (2, "atomic_update"), (5, "get"), (6, "set"), (7, "batch_set"),
    ]
    assert _settings_calls_on_the_loop(ast.parse(good)) == []


# ── 2f''''. httpx clients built on the loop share one TLS context (2026-09-23)
#
# httpx.AsyncClient() with the default verify builds an SSLContext and loads
# the CA bundle in its constructor -- synchronously, on the loop, per client.
# 131 async call sites did it per request; kazma_core.http_tls holds one
# context built in a thread at boot.


def _unshared_async_clients(tree: ast.AST) -> list[int]:
    lines: list[int] = []

    def visit(node: ast.AST, in_async: bool) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.AsyncFunctionDef):
                visit(child, True)
            elif isinstance(child, (ast.FunctionDef, ast.Lambda)):
                visit(child, False)
            else:
                if (
                    in_async
                    and isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Attribute)
                    and child.func.attr == "AsyncClient"
                    and not any(k.arg == "verify" or k.arg is None for k in child.keywords)
                ):
                    lines.append(child.lineno)
                visit(child, in_async)

    visit(tree, False)
    return lines


def test_async_http_clients_share_the_tls_context():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line}" for line in _unshared_async_clients(tree)]
    assert not offenders, (
        "httpx.AsyncClient built in async code without verify= loads the CA "
        "bundle on the event loop.\nFix: `verify=shared_ssl_context()` "
        "(from kazma_core.http_tls import shared_ssl_context).\n  " + "\n  ".join(offenders)
    )


def test_tls_gate_catches_a_default_client():
    """Negative control (§28)."""
    bad = "async def f():\n    async with httpx.AsyncClient(timeout=5) as c:\n        pass\n"
    good = (
        "async def f():\n"
        "    async with httpx.AsyncClient(timeout=5, verify=shared_ssl_context()) as c:\n"
        "        pass\n"
        "def sync_path():\n"
        "    return httpx.AsyncClient()\n"
    )
    assert _unshared_async_clients(ast.parse(bad)) == [2]
    assert _unshared_async_clients(ast.parse(good)) == []


# ── 2f'''''. JSON bound for Postgres is encoded NUL-free (2026-09-24)
#
# Postgres rejects the NUL escape in json/jsonb. A tool result carrying one
# made every later save of a chat fail ("A reply was produced but NOT saved
# to the transcript"). pg_helpers.json_dumps strips it; a raw json.dumps in a
# function that writes ::json / ::jsonb does not.

_JSON_CAST = re.compile(r"::jsonb?\b", re.IGNORECASE)


def _raw_json_dumps_beside_json_casts(tree: ast.AST) -> list[int]:
    lines: list[int] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        casts = any(
            isinstance(n, ast.Constant) and isinstance(n.value, str) and _JSON_CAST.search(n.value)
            for n in ast.walk(fn)
        )
        if not casts:
            continue
        for n in ast.walk(fn):
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "dumps"
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id in ("json", "_json")
            ):
                lines.append(n.lineno)
    return sorted(set(lines))


def test_postgres_json_is_encoded_without_nul():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line}" for line in _raw_json_dumps_beside_json_casts(tree)]
    assert not offenders, (
        "json.dumps next to a ::json/::jsonb write: a NUL in the data fails the "
        "whole statement on Postgres.\nFix: `from kazma_core.db.pg_helpers import "
        "json_dumps`.\n  " + "\n  ".join(offenders)
    )


def test_postgres_json_gate_catches_a_raw_dumps():
    """Negative control (§28): the pre-fix swarm task filter."""
    bad = (
        "def query(worker):\n"
        "    sql = 'SELECT * FROM t WHERE workers @> %s::jsonb'\n"
        "    return sql, [json.dumps([worker])]\n"
    )
    good = (
        "def query(worker):\n"
        "    sql = 'SELECT * FROM t WHERE workers @> %s::jsonb'\n"
        "    return sql, [json_dumps([worker])]\n"
        "def unrelated():\n"
        "    return json.dumps({})\n"
    )
    assert _raw_json_dumps_beside_json_casts(ast.parse(bad)) == [3]
    assert _raw_json_dumps_beside_json_casts(ast.parse(good)) == []


# ── 2f''''''. Every chat save can fall back to the spool (2026-09-24)
#
# A save the database refused used to live only in memory; a restart then
# discarded a finished answer. SessionManager._write_durably spools what the
# primary store refuses, so it is the only way in: _upsert_db is called by
# it and by the boot drain, and nothing else writes kazma_chat_sessions.

_SESSION_MANAGER = "kazma-ui/kazma_ui/session_manager.py"
_SESSION_PRIMARY_WRITERS = {"_write_durably", "_drain_spool"}
_SESSION_WRITE_SQL = re.compile(
    r"(INSERT(\s+OR\s+\w+)?\s+INTO|UPDATE|DELETE\s+FROM)\s+kazma_chat_sessions\b",
    re.IGNORECASE,
)


def _session_write_violations(tree: ast.AST, rel: str) -> list[str]:
    out: list[str] = []

    def visit(node: ast.AST, fn: str) -> None:
        for child in ast.iter_child_nodes(node):
            name = fn
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "_upsert_db"
                and (rel != _SESSION_MANAGER or fn not in _SESSION_PRIMARY_WRITERS)
            ):
                out.append(f"{rel}:{child.lineno} {fn or '<module>'}() calls _upsert_db")
            if (
                rel != _SESSION_MANAGER
                and isinstance(child, ast.Constant)
                and isinstance(child.value, str)
                and _SESSION_WRITE_SQL.search(child.value)
            ):
                out.append(f"{rel}:{child.lineno} writes kazma_chat_sessions directly")
            visit(child, name)

    visit(tree, "")
    return out


def test_chat_saves_go_through_the_spool():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += _session_write_violations(tree, _rel(path))
    assert not offenders, (
        "A chat-session write that bypasses SessionManager._write_durably: if "
        "the database refuses it, the reply lives only in memory and a restart "
        "loses it.\nFix: call put() / _write_durably().\n  " + "\n  ".join(offenders)
    )


def test_chat_save_gate_catches_a_bypass():
    """Negative control (§28): the pre-spool put(), and a second writer."""
    bypass = (
        "class SessionManager:\n"
        "    def put(self, s):\n"
        "        self._upsert_db(s)\n"
        "    def _write_durably(self, s):\n"
        "        self._upsert_db(s)\n"
    )
    assert _session_write_violations(ast.parse(bypass), _SESSION_MANAGER) == [
        f"{_SESSION_MANAGER}:3 put() calls _upsert_db"
    ]
    elsewhere = "SQL = 'INSERT INTO kazma_chat_sessions (session_id) VALUES (%s)'\n"
    assert _session_write_violations(ast.parse(elsewhere), "kazma-ui/kazma_ui/x.py")
    assert not _session_write_violations(ast.parse(elsewhere), _SESSION_MANAGER)


# ── 2f'''''''. Every tool activity row carries its call id (2026-09-24)
#
# A tool row or part without an id is keyed name + state + text
# (turn_document._part_key), so a call's running and done stamps can never
# merge: "Running..." stuck beside "Done" on every call two capturers wrote
# (tests/test_tool_activity_identity.py). Any dict literal that builds a
# tool row/part must carry "id" / "call_id", or a spread that adds one.

_TOOL_ID_KEYS = {"id", "call_id", "tool_call_id"}


def _tool_literals_without_identity(tree: ast.AST) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        is_tool = has_id = False
        for key, value in zip(node.keys, node.values):
            if key is None:
                src = ast.unparse(value)
                if "call_id" in src or "tool#" in src:
                    has_id = True
                continue
            if isinstance(key, ast.Constant) and key.value in _TOOL_ID_KEYS:
                has_id = True
            if (
                isinstance(key, ast.Constant)
                and key.value in ("kind", "type")
                and isinstance(value, ast.Constant)
                and value.value == "tool"
            ):
                is_tool = True
        if is_tool and not has_id:
            lines.append(node.lineno)
    return lines


def test_tool_rows_carry_their_call_id():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{n}" for n in _tool_literals_without_identity(tree)]
    assert not offenders, (
        "A tool activity row/part with no call id: its running and done "
        "stamps will never merge.\n  " + "\n  ".join(offenders)
    )


def test_tool_row_gate_catches_a_row_without_an_id():
    """Negative control (section 28): the pre-fix sse_chat capture."""
    bad = "rows.append({'kind': 'tool', 'title': 'x_post', 'state': 'running'})\n"
    assert _tool_literals_without_identity(ast.parse(bad)) == [1]
    keyed = "rows.append({'id': 'tool#' + cid, 'kind': 'tool', 'state': 'done'})\n"
    spread = "rows.append({**({'id': 'tool#' + cid} if cid else {}), 'kind': 'tool'})\n"
    part = "parts.append({'type': 'tool', 'name': 'x', 'call_id': cid})\n"
    for ok in (keyed, spread, part):
        assert not _tool_literals_without_identity(ast.parse(ok)), ok


# ── 2f''. One statement drops episode text, and it keeps a stub (2026-09-23)
#
# Archival nulls an episode's raw text. The one statement that did it used
# COALESCE(summary_text, ...) — and ordinary chat turns are written with
# summary_text = '' (not NULL), so every archived chat turn kept nothing at
# all. The fixed statement is memory/macro_sleep.py:_ARCHIVE_EPISODE_SQL; a
# second path that nulls episode text would have to re-solve the stub, and
# the first one got it wrong.

_EPISODE_TEXT_NULLED = re.compile(r"\b(?:user_text|assistant_text)\s*=\s*NULL\b", re.IGNORECASE)
_ARCHIVE_STATEMENT_HOME = "kazma-core/kazma_core/memory/macro_sleep.py"


def _episode_text_drops(text: str, *, allowed_name: str | None) -> list[int]:
    allowed: set[int] = set()
    if allowed_name:
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == allowed_name for t in node.targets
            ):
                allowed.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return [
        i for i, line in enumerate(text.splitlines(), 1)
        if _EPISODE_TEXT_NULLED.search(line) and i not in allowed
    ]


def test_only_the_archive_statement_drops_episode_text():
    offenders: list[str] = []
    for path in _product_files():
        rel = _rel(path)
        text = path.read_text(encoding="utf-8", errors="replace")
        if not _EPISODE_TEXT_NULLED.search(text):
            continue
        home = rel.replace("\\", "/") == _ARCHIVE_STATEMENT_HOME
        offenders += [
            f"{rel}:{line}"
            for line in _episode_text_drops(text, allowed_name="_ARCHIVE_EPISODE_SQL" if home else None)
        ]
    assert not offenders, (
        "Episode text is nulled outside macro_sleep._ARCHIVE_EPISODE_SQL. Archive "
        "through that statement: it keeps a stub, and the first hand-written "
        "version kept nothing (summary_text '' is not NULL).\n  " + "\n  ".join(offenders)
    )


def test_episode_text_gate_catches_a_second_archive_path():
    """Negative control (§28): the pre-fix statement outside the constant."""
    bad = (
        "_ARCHIVE_EPISODE_SQL = (\n"
        "    \"UPDATE episodes SET user_text=NULL, assistant_text=NULL WHERE id=?\"\n"
        ")\n"
        "SQL = \"UPDATE episodes SET tier='archived', user_text = NULL WHERE id=?\"\n"
    )
    assert _episode_text_drops(bad, allowed_name="_ARCHIVE_EPISODE_SQL") == [4]
    assert _episode_text_drops(bad, allowed_name=None) == [2, 4]


# ── 2g. Voice never hands the conversation to a Realtime/Live API ─────────
#
# OpenAI Realtime and Gemini Live run their own tool loop; Kazma cannot keep
# them codec-only without bypassing HITL, turn_failed and the commitment
# layer. voice/realtime_codec.py described that policy behind a
# KAZMA_REALTIME_CODEC flag nothing read (removed 2026-09-23). The policy is
# unconditional, so it is enforced here instead of in a flag.

_REALTIME_API_MARKERS = re.compile(
    r"v1/realtime|gpt-4o[\w.-]*realtime|BidiGenerateContent|live\.connect\(|aio\.live\b",
    re.IGNORECASE,
)


def _realtime_api_uses(text: str) -> list[int]:
    return [i for i, line in enumerate(text.splitlines(), 1) if _REALTIME_API_MARKERS.search(line)]


def test_no_realtime_or_live_conversation_apis():
    offenders: list[str] = []
    for path in _product_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        offenders += [f"{_rel(path)}:{line}" for line in _realtime_api_uses(text)]
    assert not offenders, (
        "A Realtime/Live API owns its own tool loop and would bypass HITL. "
        "Voice uses REST STT/TTS only (voice/mode.py).\n  " + "\n  ".join(offenders)
    )


# ── 2h. Untrusted XML goes through the guarded parser (2026-09-22) ────────
#
# The stdlib parsers accept a DTD, and a DTD is where entity expansion and
# external entities live. kazma_core.security.safe_xml refuses one before
# parsing; everything else must call it rather than ElementTree directly.

_SAFE_XML_HOME = "kazma-core/kazma_core/security/safe_xml.py"
_XML_MODULES = {"ET", "ElementTree", "cElementTree", "etree", "minidom", "expat", "sax", "pulldom"}
_XML_PARSE_CALLS = {"fromstring", "parse", "parseString", "iterparse", "XMLParser", "XML", "make_parser", "ParserCreate"}


def _raw_xml_parses(tree: ast.AST) -> list[int]:
    return [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr in _XML_PARSE_CALLS
        and isinstance(n.func.value, (ast.Name, ast.Attribute))
        and (getattr(n.func.value, "id", None) or getattr(n.func.value, "attr", None)) in _XML_MODULES
    ]


def test_untrusted_xml_uses_the_guarded_parser():
    offenders: list[str] = []
    for path in _product_files():
        if _rel(path) == _SAFE_XML_HOME:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line}" for line in _raw_xml_parses(tree)]
    assert not offenders, (
        "Raw stdlib XML parsing accepts a DTD (entity expansion, external "
        "entities). Use kazma_core.security.safe_xml.parse_untrusted_xml.\n  "
        + "\n  ".join(offenders)
    )


def test_xml_gate_catches_the_sitemap_shape():
    """Negative control (§28): the pre-fix sitemap parse, and the fix passes."""
    bad = "import xml.etree.ElementTree as ET\nroot = ET.fromstring(text)\ndoc = minidom.parseString(text)\n"
    good = "root = parse_untrusted_xml(text)\n"
    assert _raw_xml_parses(ast.parse(bad)) == [2, 3]
    assert _raw_xml_parses(ast.parse(good)) == []


# ── 2i. No Python between fork and exec (2026-09-22) ──────────────────────
#
# preexec_fn runs in the child after fork(); in a threaded process a lock held
# by another thread at the fork can deadlock it before exec. The server is
# always threaded. Limits go through kazma_core.security.rlimits instead.


def _preexec_uses(tree: ast.AST) -> list[int]:
    lines = [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and any(k.arg == "preexec_fn" for k in n.keywords)
    ]
    lines += [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and n.value == "preexec_fn"
    ]
    return sorted(lines)


def test_no_preexec_fn():
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        offenders += [f"{_rel(path)}:{line}" for line in _preexec_uses(tree)]
    assert not offenders, (
        "preexec_fn runs Python between fork and exec and can deadlock the "
        "child in a threaded server. Use "
        "kazma_core.security.rlimits.limited_command.\n  " + "\n  ".join(offenders)
    )


def test_preexec_gate_catches_both_spellings():
    """Negative control (§28): the sandbox keyword and the code_exec dict key."""
    bad = (
        "p = subprocess.Popen(cmd, preexec_fn=apply_limits)\n"
        'kwargs["preexec_fn"] = _set_limits\n'
    )
    assert _preexec_uses(ast.parse(bad)) == [1, 2]
    assert _preexec_uses(ast.parse("p = subprocess.Popen(limited_command(cmd))\n")) == []


def test_realtime_gate_catches_a_live_session():
    """Negative control (§28)."""
    assert _realtime_api_uses(
        'url = "wss://api.openai.com/v1/realtime?model=gpt-4o-realtime-preview"\n'
        "session = await client.aio.live.connect(model=m)\n"
        "text = await transcribe(audio)\n"
    ) == [1, 2]


# ── 3. Exhaustive HITL tool tiers (F-04) ─────────────────────────────────

def test_every_registered_tool_has_a_tier():
    """Every registered tool must be classified in ``TOOL_TIERS`` (audit F-04)."""
    pytest.importorskip("kazma_core.agent.tool_builtins")
    from kazma_core.agent.tool_builtins import register_builtin_tools
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.safety.hitl import TOOL_TIERS

    registry = LocalToolRegistry()
    register_builtin_tools(registry)
    untiered = sorted(set(registry._tools) - set(TOOL_TIERS))

    assert not untiered, (
        "Tool registered with no entry in kazma_core.safety.hitl.TOOL_TIERS. "
        "HITL default-denies unclassified tools (audit F-04), so this would "
        "prompt for approval on every call.\n"
        "Fix: add each to TOOL_TIERS as 'read' / 'write' / 'danger'; anything "
        "destructive, outbound, or credential-touching is 'danger' and also "
        "belongs in CANONICAL_DANGER_TOOLS.\n  " + ", ".join(untiered)
    )


def test_danger_tools_are_gated():
    """Every 'danger' tier tool must actually require approval (audit F-04)."""
    from kazma_core.safety.hitl import TOOL_TIERS, get_hitl_config, requires_approval

    cfg = get_hitl_config({})
    ungated = sorted(
        name
        for name, tier in TOOL_TIERS.items()
        if tier == "danger" and not requires_approval(name, cfg)
    )
    assert not ungated, (
        "Tools tiered 'danger' that do not require HITL approval:\n  "
        + ", ".join(ungated)
    )


# ── 4. Untrusted tool output must be fenced (F-09) ───────────────────────

FENCED_TOOL_MODULES = [
    "kazma-core/kazma_core/tools/read_url.py",
    "kazma-core/kazma_core/tools/web_search.py",
]


@pytest.mark.parametrize("rel", FENCED_TOOL_MODULES)
def test_no_unfenced_web_tool_output(rel):
    """Tools returning remote-authored text must fence it (audit F-09)."""
    src = (REPO_ROOT / rel).read_text(encoding="utf-8")
    assert "fence_untrusted" in src or "format_untrusted_block" in src, (
        f"{rel} returns fetched web content but never wraps it in an untrusted "
        "fence. A fetched page is the largest source of attacker-controlled "
        "text in the system (audit F-09).\n"
        "Fix: `from kazma_core.safety.prompt_fence import fence_untrusted` and "
        "return `fence_untrusted(text, source=...)`."
    )


# ── 4b. Per-FUNCTION fencing (audit 2026-09-16 F-2) ──────────────────────
#
# The module-level check above is necessary and not sufficient: it passes as
# soon as the string `fence_untrusted` appears ANYWHERE in the file. read_url.py
# is 1,500 lines with eleven public tools; one of them fenced, and that was
# enough to make the gate green while `digest_research_file`,
# `summarize_research_file` and `list_research_chunks` returned verbatim
# remote-authored text — and the tool descriptions steer the model to the
# digest, so the *recommended* research path was the unfenced one.
#
# This gate is per-function and closed by default: every public coroutine in a
# listed module must be classified, so a new reader cannot be added without a
# deliberate decision about its provenance.

#: module → {function: must_fence}. False means "this function returns only
#: our own text" and needs a reason in the comment beside it.
FENCED_TOOL_FUNCTIONS: dict[str, dict[str, bool]] = {
    # Swarm audit SW-S10 (2026-10-14): a swarm worker's text is what it read
    # and wrote -- web pages, files, other tools -- and reached the chat model
    # raw through check_swarm_task.
    "kazma-core/kazma_core/agent/tool_builtins/system.py": {
        "check_swarm_task": True,
        # The server's own tool names.
        "mcp_test_server": True,
        "current_datetime": False,
        # Kazma's own list of a tool family's names (agent.tool_offer).
        "use_tools": False,
        # Kazma's own message: the task id and where to look.
        "dispatch_swarm": False,
        # Output of a command or snippet run on this machine, not remote text.
        "shell_exec": False,
        "python_exec": False,
        # The sub-agent's answer: its own tool reads are fenced where read.
        "spawn_agent": False,
        "spawn_agents": False,
        "repository_metrics": False,
        "context_info": False,
        # Another chat's messages are the person's words, fenced in the tool.
        "read_my_chats": True,
        "computer_use": False,
    },
    # The run registry (kazma_core.runs): a run's title and failure reason are
    # its own data -- a prompt, a file name, an error a service wrote.
    "kazma-core/kazma_core/agent/tool_builtins/runs.py": {
        "list_runs": True,
        "run_status": True,
    },
    "kazma-core/kazma_core/mcp/spec_tools.py": {
        # Body already fenced in AsyncMCPManager.read_resource (fence_resource).
        "mcp_read_resource": False,
        "mcp_get_prompt": True,
        "mcp_list_prompts": True,
        # Server-supplied names/URIs are the same untrusted channel as prompt
        # descriptions — an MCP server can put a payload in a resource name.
        "mcp_list_resources": True,
    },
    "kazma-skills/kazma_skills/native/calendar/tools.py": {
        "list_events": True,
        "create_event": False,
        "update_event": False,
        "delete_event": False,
        "find_free_slots": False,
    },
    "kazma-skills/kazma_skills/native/git_github_manager/tools.py": {
        "git_status": False,
        # Commit messages and file contents are whoever committed them.
        "git_log": True,
        "git_diff": True,
        "git_commit": False,
        "git_push": False,
        "git_pull": False,
        "git_push_pull": False,
        "git_checkout": False,
        "git_merge": False,
        "github_create_pr": False,
        "github_merge_pr": False,
        "github_create_issue": False,
        "github_comment_issue": False,
        "github_list_issues": True,
        # GitHub's own JSON: users, followers, stars, lists.
        "github_read": True,
        "github_follow_back": True,
        # The receipt is Kazma's own per-login statuses, not GitHub's body.
        "github_follow": False,
        "github_unfollow": False,
    },
    "kazma-skills/kazma_skills/native/database_client/tools.py": {
        "inspect_db_schema": True,
        "execute_db_query": True,
        # Thin alias of execute_db_query — that function fences.
        "sqlite_query": False,
        "execute_db_query_any": True,
    },
    "kazma-core/kazma_core/tools/read_url.py": {
        # Return remote-authored bytes in some form — all must fence.
        "read_url": True,
        "read_research_chunk": True,
        "digest_research_file": True,
        "summarize_research_file": True,
        "list_research_chunks": True,
        # Writes to disk and returns OUR path/byte-count receipt, not the body.
        "read_url_to_file": False,
        # Internal typed service APIs, not registered agent tools. They retain
        # raw content for extraction/storage; read_url/chunk tools fence it
        # when it crosses the model boundary.
        "fetch_result": False,
        "save_url_extract": False,
    },
    "kazma-skills/kazma_skills/native/email_manager/tools.py": {
        # The owner's own account list: names they chose, addresses their
        # sign-ins returned. No sender's text.
        "email_accounts": False,
        # A mailbox is the one inbound channel anyone on the internet can
        # write to. Anything echoing a sender's text must fence.
        "email_list": True,
        "email_get": True,
        # Our own send/delete/categorise receipts.
        "email_send": False,
        "email_delete": False,
        "email_categorize": False,
        # Its summary and action items are the sender's words (the keyword
        # check quotes the body): fenced since 2026-12-03.
        "email_analyze": True,
    },
    # Crawled documentation read back to the model (Knowledge KB-S01, fixed
    # with Memory M11). The rest return the operator's names and our receipts.
    "kazma-core/kazma_core/agent/tool_builtins/knowledge.py": {
        "knowledge_search": True,
        "knowledge_list_libraries": False,
        "knowledge_create_library": False,
        "knowledge_ingest_url": False,
        "knowledge_ingest_site": False,
    },
    # Memory read back to the model: what turns, pages and tools once wrote
    # (Memory audit M11 -- memory_search returned it raw). The tools are
    # registered inside register_memory_tools.
    "kazma-core/kazma_core/agent/tool_builtins/memory.py": {
        "memory_search": True,
        # One memory whole, a page at a time (2026-11-19): what a turn said.
        "memory_read": True,
        # Every memory about some words or a period, a page at a time (part F).
        "memory_list": True,
        "memory_list_beliefs": True,
        "memory_list_entities": True,
        # Its list actions return the same lists as the two tools above.
        "memory_admin": True,
        # Our own receipts: ids, counts, status.
        "memory_merge_entities": False,
        "memory_link_entities": False,
        "memory_invalidate": False,
        "memory_forget_mentions": False,
        "memory_delete_entity": False,
        "memory_purge_empty_entities": False,
        "memory_store": False,
    },
    # A translation of text the model chose -- a fetched page, a memory --
    # by the model or (opted into) a remote service (FA-124: returned raw).
    "kazma-skills/kazma_skills/native/arabic_bilingual_nlp/tools.py": {
        "arabic_translate": True,
        # Our own conversions of the date and text the call names.
        "hijri_convert": False,
        "insert_diacritics": False,
    },
}


def _fences_somewhere(node: ast.AST) -> bool:
    """True if this function body calls a fence helper anywhere."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            name = _dotted(sub.func)
            if name in {
                "fence_untrusted",
                "format_untrusted_block",
                "fence_resource",
                "_fence_result",
            }:
                return True
    return False


@pytest.mark.parametrize("rel", sorted(FENCED_TOOL_FUNCTIONS))
def test_untrusted_readers_fence_per_function(rel):
    """Every classified reader fences; every public coroutine is classified."""
    path = REPO_ROOT / rel
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    expected = FENCED_TOOL_FUNCTIONS[rel]

    # Tools registered inside a module-level ``register_*`` function count
    # too (the memory tools are; a gate reading only the module's top level
    # saw none of them).
    nodes = list(tree.body)
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name.startswith("register_"):
            nodes.extend(n.body)
    public_async = {
        n.name: n
        for n in nodes
        if isinstance(n, ast.AsyncFunctionDef) and not n.name.startswith("_")
    }

    unclassified = sorted(set(public_async) - set(expected))
    assert not unclassified, (
        f"{rel} defines public tool coroutine(s) with no entry in "
        "FENCED_TOOL_FUNCTIONS. This gate is closed by default: decide whether "
        "each one returns remote-authored text and add it as True/False with a "
        "reason (audit 2026-09-16 F-2).\n  " + ", ".join(unclassified)
    )

    offenders = [
        name
        for name, must in expected.items()
        if must and name in public_async and not _fences_somewhere(public_async[name])
    ]
    assert not offenders, (
        f"{rel}: function(s) declared to return remote-authored text but "
        "calling no fence helper. A module-level grep for `fence_untrusted` "
        "does NOT cover this — one fenced sibling made the whole file pass "
        "while the recommended research path shipped unfenced (F-2).\n"
        "Fix: `from kazma_core.safety.prompt_fence import fence_untrusted` and "
        "wrap the remote-authored portion, keeping your own scaffolding "
        "outside the fence.\n  " + ", ".join(sorted(offenders))
    )


#: Name fragments that mark an env var as a security switch — something that
#: weakens a default and therefore has to be discoverable.
SECURITY_ENV_MARKERS = (
    "AUTH_DISABLED", "BYPASS", "ALLOW_UNGATED", "ALLOW_LOCAL", "ALLOW_MUTATE",
    "GATEWAY_ADMINS", "CANONICAL_FLOOR", "DEMO_MODE", "TRUSTED_IN_PROD",
    "AUTOLOGIN_HOSTS", "STRICT_ALLOWLIST", "CHAOS_ENABLED",
    "DISABLE_COST_BREAKER", "YOLO_TTL", "SAFE_ALLOWLIST",
)

#: Security switches whose names carry none of the fragments above. Reading
#: every variable on 2026-09-25 found twenty-one the name net had missed — the
#: WebSocket Origin check, the tenant filter, the commitment layer's own
#: kill-switch among them. A switch is here when some value of it turns a
#: protection off or widens who or what is trusted.
SECURITY_ENV_NAMES = (
    "KAZMA_ACQUISITION_MODE", "KAZMA_ACQUISITION_REMOTE_PROVIDERS", "KAZMA_TRANSLATION_REMOTE",
    "KAZMA_WS_ORIGIN_CHECK", "KAZMA_WS_EXTRA_ORIGINS", "KAZMA_OPAQUE_SESSIONS",
    "KAZMA_RATE_LIMIT_ENABLED", "KAZMA_TENANT_FILTER", "KAZMA_SESSION_OPEN_TAKEOVER",
    "KAZMA_MCP_INHERIT_ENV",
    "KAZMA_CLONE_HOSTS", "KAZMA_UPDATE_REMOTE_ALLOWLIST",
    "KAZMA_HITL_GRANT_TTL_SECONDS", "KAZMA_SHELL_STRICT",
    "KAZMA_SHELL_ALLOW_ARCHIVE", "KAZMA_GATE_REGISTRY", "KAZMA_COMMITMENT_ENABLED",
    "KAZMA_COMMITMENT_MODE", "KAZMA_COMMITMENT_SWARM_SCOPE_ENFORCE",
    "KAZMA_COMMITMENT_SOUL_REQUIRES_CONFIRM", "KAZMA_CHILD_ENV_ALLOW",
    "KAZMA_GATEWAY_OPEN_TO_EVERYONE",
)


def _security_env_names(names: set[str]) -> set[str]:
    """Which of *names* are security switches: marked by name, or listed."""
    return {
        n for n in names
        if n in SECURITY_ENV_NAMES or any(marker in n for marker in SECURITY_ENV_MARKERS)
    }


def _mentions(text: str, name: str) -> bool:
    """*name* appears as a whole variable name, not as the start of a longer one."""
    return re.search(rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])", text) is not None


#: Operator-facing documentation for security switches. BOTH are required.
#:
#: The gate originally checked ``.env.example`` alone. That is the file a
#: developer copies, not the page an operator reads: on 2026-09-20 ten of the
#: fifteen security switches — including ``KAZMA_DEV_WS_BYPASS``, which skips
#: authentication on every WebSocket handshake — were in ``.env.example`` and
#: absent from the reference page, and the one row that page *did* carry for a
#: security default (``KAZMA_REMOTE_PARSE``) documented it as ON when the
#: product defaults it OFF. A gate that watches one of two surfaces is how the
#: docs come to teach the opposite of the policy.
SECURITY_ENV_DOC_SURFACES = (
    ".env.example",
    "docs/docs/reference/environment-variables.md",
)


def test_security_env_vars_are_documented():
    """Every security-weakening ``KAZMA_*`` switch is documented for operators.

    The 2026-09-16 audit found the code reading 272 ``KAZMA_*`` variables
    while ``.env.example`` documented 43 — and none of the sixteen that turn a
    safety default off. A switch nobody can discover is a switch nobody can
    audit, including the operator who set it two years ago.

    Both surfaces are checked: ``.env.example`` (what a developer copies) and
    the environment-variables reference (what an operator reads).
    """
    surfaces = {
        rel: (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        for rel in SECURITY_ENV_DOC_SURFACES
    }
    read: set[str] = set()
    for path in _product_files():
        src = path.read_text(encoding="utf-8", errors="replace")
        read.update(re.findall(r"KAZMA_[A-Z0-9_]+", src))
    found = _security_env_names(read)

    stale = sorted(set(SECURITY_ENV_NAMES) - read)
    assert not stale, (
        f"SECURITY_ENV_NAMES lists {stale}, which no product code reads any more. "
        "Drop them from the list (and from both surfaces if the switch is gone)."
    )

    missing: list[str] = []
    for name in sorted(found):
        absent = [rel for rel, text in surfaces.items() if not _mentions(text, name)]
        if absent:
            missing.append(f"{name}  (missing from: {', '.join(absent)})")

    assert not missing, (
        "Security-relevant env var read by the code but not documented for "
        "operators (audit 2026-09-16 F-8; second surface added 2026-09-20). "
        "Each of these weakens a default; document it with what it turns "
        "OFF — not just what it does — and when it is safe to set.\n  "
        + "\n  ".join(missing)
    )


def test_the_security_switch_net_catches_listed_and_marked_names():
    """Negative control for the gate above: listed names and marked names are
    caught, an ordinary variable is not, and a longer name that merely starts
    with a switch's name does not document the switch."""
    assert _security_env_names(
        {"KAZMA_WS_ORIGIN_CHECK", "KAZMA_NEW_BYPASS", "KAZMA_LOG_LEVEL"}
    ) == {"KAZMA_WS_ORIGIN_CHECK", "KAZMA_NEW_BYPASS"}
    page = "| `KAZMA_SEMANTIC_CACHE_TTL_SECONDS` | `86400` | ... |"
    assert not _mentions(page, "KAZMA_SEMANTIC_CACHE")
    assert _mentions(page, "KAZMA_SEMANTIC_CACHE_TTL_SECONDS")


def test_every_websocket_endpoint_authenticates():
    """Every socket handler must validate auth or obtain a verified principal.

    WebSocket handshakes do not pass through the HTTP auth middleware, so a WS
    endpoint's authentication lives *inside its handler* and nothing structural
    enforces that it is there. An external route sweep cannot tell a protected
    WS endpoint from an open one — during the 2026-09-16 audit all three
    (``/ws/chat``, ``/ws/dashboard``, ``/ws/voice``) looked ungated from
    outside and all three were in fact fine. This makes that checkable, so the
    next WS endpoint cannot ship without a decision.
    """
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            decorated_ws = any(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and d.func.attr == "websocket"
                for d in node.decorator_list
            )
            if not decorated_ws:
                continue
            body = ast.dump(node)
            # "websocket_principal" covers get_websocket_principal and
            # auth.websocket_principal (authenticated, then the principal).
            if not any(name in body for name in ("websocket_is_authenticated", "websocket_principal")):
                offenders.append(f"{_rel(path)}:{node.lineno} {node.name}")

    assert not offenders, (
        "WebSocket endpoint with no authentication check. WS handshakes bypass "
        "the HTTP auth middleware entirely, so the check must be in the handler "
        "(audit 2026-09-16 F-8).\n"
        "Fix: use websocket_is_authenticated or get_websocket_principal, then "
        "`await websocket.accept()` and close 4003 when it returns False.\n  "
        + "\n  ".join(offenders)
    )


def test_shipped_mcp_servers_can_actually_run():
    """No MCP entry in the shipped kazma.yaml may name a shell builtin.

    `test-mcp` ran `echo hello`. echo is a shell builtin, not an
    executable, so the server could never start -- and because it shipped
    ENABLED, every install alerted its operator about a fixture. It was
    disabled once in 683d5198 and silently re-enabled by de6ef2cb, which is
    the reason this is a gate and not another config edit: a value a commit
    can flip back needs a test, not a fix.
    """
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[1]
    cfg = yaml.safe_load((root / "kazma.yaml").read_text(encoding="utf-8")) or {}
    mcp = cfg.get("mcp")
    servers = mcp.get("servers", []) if isinstance(mcp, dict) else (mcp or [])

    # Builtins of cmd.exe / POSIX shells: never real executables.
    builtins = {"echo", "cd", "set", "dir", "type", "exit", "true", "false"}
    offenders = []
    for srv in servers:
        if not isinstance(srv, dict) or not srv.get("enabled", True):
            continue
        cmd = srv.get("command") or []
        head = str(cmd[0]).lower() if cmd else ""
        if head in builtins:
            offenders.append(f"{srv.get('name')} -> {head}")

    assert not offenders, (
        "shipped MCP servers that cannot start: " + ", ".join(offenders)
    )


# ── 11. Unbounded settings-store scans on the event loop ─────────────────

#: ConfigStore / WorkspaceStore methods that scan or rewrite the WHOLE store.
#:
#: This gate exists because the 2026-09-20 audit asked for the opposite rule:
#: extend BLOCKING_HELPERS so that ``ConfigStore.get`` / ``get_config_store()``
#: inside ``async def`` becomes visible. Measured before implementing, against
#: a 900-key store on the reference box:
#:
#:     get(key) warm .............      1.0 us   (TTL cache hit, dict lookup)
#:     get(key) cold .............      6.9 us   (one indexed SELECT, p99 19us)
#:     get_category(cat) .........    122.0 us
#:     get_all() .................  1_865.0 us   (p99 7.6 ms)
#:     export_yaml() ............. 129_743.0 us  (p99 165 ms)
#:
#: ``get`` is a cached single-key read six orders of magnitude cheaper than the
#: ``subprocess.run`` calls this file's sibling gate was widened to catch. It
#: appears inside ``async def`` at 67 call sites. A rule that reddens 67 sites
#: over one microsecond is a rule that gets 67 allowlist entries and teaches
#: nobody anything — the "green gate next to a sibling that is wrong" failure
#: with the colours swapped. So ``get`` is deliberately NOT gated, and the
#: number is written down here so the next audit re-raises it with evidence or
#: not at all.
#:
#: What IS gated is the unbounded set. ``export_yaml`` at 130 ms blocks every
#: SSE token stream and WebSocket heartbeat open at that moment; ``get_all``
#: at 7.6 ms p99 is a visible hitch on every Settings page load. Three call
#: sites existed when this gate was written and all three were fixed, so the
#: allowlist below is empty on purpose: this gate is closed by default.
UNBOUNDED_STORE_SCANS = {
    "get_all",
    "get_category",
    "export_yaml",
    "import_yaml",
    "reconcile_from_yaml",
    "reset_all",
}

#: ``(file, function)`` pairs deliberately exempt, each with a reason.
#: Empty by design — add an entry only with a measurement, not a hunch.
UNBOUNDED_SCAN_ALLOWLIST: dict[tuple[str, str], str] = {}


def test_no_unbounded_store_scan_on_the_event_loop():
    """Whole-store scans must not run inline in ``async def``.

    A single ``get`` is a cached indexed read and is fine on the loop. A scan
    of every row, or a rewrite of the whole store, is not: it is unbounded in
    the number of settings the operator has, and it stalls the one loop that
    also serves every stream. Use ``await asyncio.to_thread(...)``.
    """
    offenders: list[str] = []
    for path in _product_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        stack: list[str | None] = []

        class Visitor(ast.NodeVisitor):
            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
                stack.append(node.name)
                self.generic_visit(node)
                stack.pop()

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                # A sync def re-enters the threadpool, and `asyncio.to_thread`
                # targets are sync defs — both are off the loop.
                stack.append(None)
                self.generic_visit(node)
                stack.pop()

            def visit_Lambda(self, node: ast.Lambda) -> None:
                stack.append(None)
                self.generic_visit(node)
                stack.pop()

            def visit_Call(self, node: ast.Call) -> None:
                func = node.func
                if (
                    stack
                    and stack[-1] is not None
                    and isinstance(func, ast.Attribute)
                    and func.attr in UNBOUNDED_STORE_SCANS
                ):
                    key = (_rel(path), stack[-1])
                    if key not in UNBOUNDED_SCAN_ALLOWLIST:
                        offenders.append(
                            f"{_rel(path)}:{node.lineno} async def "
                            f"{stack[-1]} calls .{func.attr}()"
                        )
                self.generic_visit(node)

        Visitor().visit(tree)

    assert not offenders, (
        "Whole-store scan inside async def — this stalls the event loop that "
        "serves every SSE and WebSocket stream. Measured: get_all() 1.9ms "
        "mean / 7.6ms p99, export_yaml() 130ms mean, against a 900-key store.\n"
        "Fix: `await asyncio.to_thread(store.get_all)`. If the handler then "
        "writes back per row, move the whole read-modify-write into ONE "
        "threaded function -- splitting it puts the writes back on the loop.\n  "
        + "\n  ".join(offenders)
    )


# ── 12. CWD-relative data paths that ignore KAZMA_DATA_DIR ───────────────

#: Files that still hardcode a ``kazma-data/...`` string instead of going
#: through ``kazma_core.paths``. This is a DEBT REGISTER, not an exemption.
#:
#: ``paths.py`` is the single source of truth and offers 32 helpers
#: (``settings_db()``, ``checkpoints_db()``, ``swarm_tasks_db()``, …), each
#: resolving under ``data_dir()`` and therefore honouring ``KAZMA_DATA_DIR``.
#: A literal ``"kazma-data/x.db"`` resolves against the process CWD instead,
#: so the same logical store lands in different files depending on who opened
#: it and from where — a cron job, a systemd unit and the server can each get
#: their own copy, and the backup routine (which uses ``data_dir()``) copies
#: only one of them.
#:
#: This was not theoretical. ``KnowledgeStore`` and ``BookmarkStore`` both
#: hardcoded ``"kazma-data/settings.db"`` while ``ConfigStore`` resolved the
#: SAME filename through ``paths.settings_db()``. On any install with
#: ``KAZMA_DATA_DIR`` set they were different files. Fixed 2026-09-20; the
#: reference install had escaped it only because that variable is unset there
#: and the server's CWD happens to be the install root.
#:
#: The remaining entries are deliberately NOT migrated in the same change.
#: Repointing a default path moves where an existing install looks for its
#: data, and doing 28 of those at once, unverified, is how you turn a
#: correctness fix into a data-loss incident. They should be migrated in small
#: batches, each with a check that the old location is empty or the file is
#: moved. **Delete entries from this list as they are fixed; never add one.**
CWD_RELATIVE_DATA_PATH_DEBT: frozenset[str] = frozenset()
#: **Empty as of 2026-09-21 — all 40 literals across 20 files migrated.**
#: Verified by resolving each migrated constant and comparing against the
#: path the old literal produced: 14/14 identical. The migration is a
#: no-op wherever KAZMA_DATA_DIR is unset and the CWD is the repo root
#: (the reference install), and a correctness fix everywhere else.
#: Keep this empty. If an entry is ever needed, it needs a reason.


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    """Ids of Constant nodes that are module/class/function docstrings."""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                out.add(id(body[0].value))
    return out


def test_no_new_cwd_relative_data_paths():
    """New code must resolve data paths through ``kazma_core.paths``.

    A ``"kazma-data/x.db"`` literal is relative to the process CWD and blind
    to ``KAZMA_DATA_DIR``, so the store it names is a different file depending
    on who opened it and from where.

    Docstrings are excluded deliberately — the fixed modules quote the old
    literal in their own explanation of why it was wrong, and a gate that
    fires on its own tombstone teaches people to delete the explanation.
    """
    offenders: list[str] = []
    for path in _product_files():
        rel = _rel(path)
        if rel in CWD_RELATIVE_DATA_PATH_DEBT:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        docs = _docstring_node_ids(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value.startswith("kazma-data/")
                and id(node) not in docs
            ):
                offenders.append(f"{rel}:{node.lineno} -> {node.value!r}")

    assert not offenders, (
        "CWD-relative data path in new code. This resolves against the "
        "process working directory and ignores KAZMA_DATA_DIR, so a cron "
        "job, a systemd unit and the server can each open a DIFFERENT file "
        "for the same logical store — and the backup routine, which uses "
        "data_dir(), copies only one of them.\n"
        "Fix: use the matching helper in kazma_core.paths (settings_db(), "
        "checkpoints_db(), swarm_tasks_db(), exports_dir(), ...), resolved "
        "lazily inside a function rather than bound at import.\n  "
        + "\n  ".join(offenders)
    )


#: Files that still bet on a duration: `sleep(<2s)` immediately followed by an
#: `assert`, at statement level (a sleep INSIDE a loop is a poll, and correct).
#:
#: A ledger, not an endorsement. Two of these bets went red in CI on
#: 2026-09-21 and were converted to polling; the rest are untouched because
#: many are legitimate — where the sleep IS the stimulus, such as a watchdog
#: that must fire after N seconds, polling would test nothing. Telling those
#: apart needs reading each one, and none of them has failed.
#:
#: The gate exists so the number cannot GROW quietly. Deleting an entry when a
#: file is fixed is the intended direction; adding one needs a reason.
SLEEP_THEN_ASSERT_DEBT: dict[str, int] = {
    "tests/e2e/test_unified_turn_browser.py": 2,
    "tests/test_audit_deep_structure_fixes.py": 5,
    "tests/test_document_operations_phase9.py": 1,
    "tests/test_gateway.py": 1,
    "tests/test_hitl_gates.py": 1,
    "tests/test_loop_stall_watchdog.py": 2,
    "tests/test_procedural_recorder_worker.py": 1,
    "tests/test_swarm_reliability.py": 3,
    "tests/test_swarm_timeout_validation_concurrency.py": 2,
    "tests/test_typing_keepalive.py": 2,
    "tests/test_unrestricted_unified.py": 1,
}


def _sleep_seconds(node: ast.stmt) -> float | None:
    """Seconds, if *node* is a bare `sleep(...)` / `wait_for_timeout(...)`."""
    val = node.value if isinstance(node, ast.Expr) else None
    if isinstance(val, ast.Await):
        val = val.value
    if not isinstance(val, ast.Call) or not isinstance(val.func, ast.Attribute):
        return None
    name = val.func.attr
    if name not in ("sleep", "wait_for_timeout"):
        return None
    if not val.args or not isinstance(val.args[0], ast.Constant):
        return None
    raw = val.args[0].value
    if not isinstance(raw, (int, float)) or raw == 0:
        return None
    return float(raw) / (1000.0 if name == "wait_for_timeout" else 1.0)


def _timed_worker_checks(tree: ast.AST) -> list[str]:
    """Even a polling loop can end before a handoff target starts."""
    offenders = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)):
            continue
        reads_state = sleeps = False
        for node in _own_nodes([fn]):
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                reads_state |= node.attr in {"busy", "in_flight"}
            if isinstance(node, ast.Call):
                sleeps |= _called_name(node, {}) == "sleep"
        if reads_state and sleeps:
            offenders.append(fn.name)
    return offenders


def test_timed_worker_check_detects_both_a_delay_and_polling():
    tree = ast.parse("""
async def delayed():
    await asyncio.sleep(0.05)
    assert worker.busy

async def polling():
    for _ in range(200):
        if target.in_flight:
            break
        await asyncio.sleep(0.01)

async def signalled():
    async def fake():
        await asyncio.sleep(1)
    await entered.wait()
    assert worker.in_flight == 1
""")
    assert _timed_worker_checks(tree) == ["delayed", "polling"]


def test_no_new_sleep_then_assert_in_tests():
    """A test must not wait a fixed duration and then assert once.

    Both CI flakes fixed on 2026-09-21 were this shape. The journaled-frames
    e2e waited for the client's render pipeline to mount and asserted once; the
    swarm checkpoint test waited 300ms for a 100ms timeout and asserted once.
    Neither was waiting for TIME — one waited for a mount, the other for the
    scheduler to reach a task — and neither has a fixed upper bound on a loaded
    runner. Both failed in CI, passed locally, and read as regressions in
    whatever commit happened to be running.

    A longer sleep is the same bet at better odds. Polling to a deadline
    removes the bet without weakening anything: the assertion is unchanged, and
    a condition that never arrives still fails, at the deadline.

    Not every sleep is wrong — where the sleep IS the stimulus it is exactly
    right, which is why the existing ones are ledgered rather than banned. This
    gate stops the count growing.
    """
    offenders: list[str] = []
    counts: dict[str, int] = {}

    for path in sorted((REPO_ROOT / "tests").rglob("*.py")):
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(source)
        except (SyntaxError, OSError):
            continue

        if "kazma_core.swarm" in source and (".busy" in source or ".in_flight" in source):
            timed = _timed_worker_checks(tree)
            assert not timed, f"{_rel(path)}: wait for dispatch entry instead of sleeping in {timed}"

        in_loop: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.While, ast.For, ast.AsyncFor)):
                for d in ast.walk(node):
                    in_loop.add(id(d))

        rel = _rel(path)
        for parent in ast.walk(tree):
            for field in ("body", "orelse", "finalbody"):
                block = getattr(parent, field, None)
                if not isinstance(block, list):
                    continue
                for i, stmt in enumerate(block):
                    secs = _sleep_seconds(stmt)
                    if secs is None or secs > 2.0 or id(stmt) in in_loop:
                        continue
                    nxt = block[i + 1] if i + 1 < len(block) else None
                    if isinstance(nxt, ast.Assert):
                        counts[rel] = counts.get(rel, 0) + 1
                        if counts[rel] > SLEEP_THEN_ASSERT_DEBT.get(rel, 0):
                            offenders.append(f"{rel}:{stmt.lineno} sleep({secs})")

    assert not offenders, (
        "a test sleeps for a fixed duration and then asserts once. That is a "
        "bet that the work finishes in time — it passes on an idle machine and "
        "fails on a loaded CI runner, and the failure looks like a regression "
        "in whoever's commit is running.\n"
        "Fix: poll to a deadline instead. Keep the assertion; a condition that "
        "never arrives still fails, at the deadline, with a message saying "
        "which it was.\n"
        "If the sleep IS the stimulus (a watchdog that must fire after N "
        "seconds), add the file to SLEEP_THEN_ASSERT_DEBT with that reason.\n  "
        + "\n  ".join(offenders)
    )

    stale = {
        rel: n for rel, n in SLEEP_THEN_ASSERT_DEBT.items()
        if counts.get(rel, 0) < n
    }
    assert not stale, (
        "the ledger claims more sleep-then-assert sites than exist — someone "
        "fixed these and did not lower the number, which is how a ledger stops "
        "meaning anything:\n  "
        + "\n  ".join(f"{r}: ledger {n}, actual {counts.get(r, 0)}"
                      for r, n in stale.items())
    )


def test_the_write_veto_is_checked_by_every_caller():
    """A refusal returned as ``None`` must be honoured by whoever asked.

    ``_prepare_value_for_storage`` signals "do not write this" by returning
    ``None``. ``set()`` had always honoured that. ``atomic_update`` fed the
    result straight into ``json.dumps`` and wrote the string ``"null"`` over
    the row it had just refused to blank — **while logging the refusal**. A
    guard that fires, logs, and is overruled by its own caller is worse than
    no guard, because the log says it worked.

    That instance was fixed on 2026-09-14. The class was not: a sentinel
    return is only as good as the callers that check it.

    So: every call must be followed immediately by a test of what came back —
    ``isinstance(x, _Veto)`` directly, or ``_refused_the_write``, which exists
    to make the same decision in the two places that need to unwind a
    transaction first. Five call sites today, all five compliant.

    Since 2026-09-25 the veto is a ``_Veto``, not ``None``: it cannot be
    serialized, so a caller that slips past this gate raises instead of
    writing. ``None`` had also been a legitimate value -- ``atomic_update``
    could not tell "the guard said no" from "the updater asked for null",
    chose null, and wrote it over a stored secret (measured on both
    backends; ``tests/test_diagnostics_are_read_only.py``).
    """
    path = REPO_ROOT / _CONFIG_STORE
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))

    def _is_the_call(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "_prepare_value_for_storage"
        )

    offenders: list[str] = []
    checked = 0
    for parent in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(parent, field, None)
            if not isinstance(block, list):
                continue
            for i, stmt in enumerate(block):
                if not (
                    isinstance(stmt, ast.Assign)
                    and _is_the_call(stmt.value)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                ):
                    continue
                name = stmt.targets[0].id
                nxt = block[i + 1] if i + 1 < len(block) else None
                guarded = isinstance(nxt, ast.If) and any(
                    isinstance(n, ast.Name) and n.id == name
                    for n in ast.walk(nxt.test)
                )
                if guarded:
                    checked += 1
                else:
                    offenders.append(
                        f"{_CONFIG_STORE}:{stmt.lineno} -> {name!r} is used "
                        "without testing it first"
                    )

    assert checked, (
        "no checked call sites found — this gate has stopped matching the "
        "code it guards, which makes it decoration"
    )
    assert not offenders, (
        "the result of _prepare_value_for_storage is used without being "
        "checked. It returns None to REFUSE a write; using it unchecked "
        "writes the refusal itself to the database — that is how "
        "atomic_update once stored the string 'null' over a secret it had "
        "just declined to blank, while logging that it had declined.\n"
        "Fix: follow the call with `if isinstance(x, _Veto):` or "
        "`if self._refused_the_write(...)`.\n  " + "\n  ".join(offenders)
    )


#: SQL that writes a configuration row, in either backend's table.
_CONFIG_WRITE_RE = re.compile(
    r"\b(?:INSERT\s+(?:OR\s+REPLACE\s+)?INTO|UPDATE|DELETE\s+FROM)\s+"
    r"(?:settings|kazma_settings)\b",
    re.I,
)

#: The one module allowed to write configuration rows.
_CONFIG_STORE = "kazma-core/kazma_core/config_store.py"


def test_config_writes_stay_inside_the_chokepoint():
    """Only ``config_store`` may write a configuration row.

    Pressing **Test** on a provider once deleted every saved API key.
    ``set_provider_health`` was a read-modify-write over the whole provider
    list through the vault-*resolved* view, and a pointer that could not be
    decrypted resolved to ``None`` -> ``""``, so one write from a process
    without the key blanked every pointer on disk. Permanently, with a single
    WARNING as the only symptom, after which the UI truthfully reported that
    no key was stored.

    The fix put the refusal in ``_prepare_value_for_storage`` — the chokepoint
    every writer inside ``ConfigStore`` passes through. That protects the
    writers that exist. It does nothing about a future one that opens the
    database directly and never reaches the chokepoint at all, and
    ``KNOWN_GAPS`` recorded exactly that: "no test or lint asserts that a
    diagnostic path may not call a mutating one".

    This is that lint, in the form that is actually checkable: the guard
    cannot be bypassed if there is nowhere else to write from. Ten write
    sites exist today and all ten are inside ``config_store``, so this gate
    starts closed with no debt — the cheapest moment to install one.
    """
    offenders: list[str] = []
    for path in _product_files():
        rel = _rel(path)
        if rel == _CONFIG_STORE:
            continue
        try:
            src = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src)
        except (SyntaxError, OSError):
            continue
        docs = _docstring_node_ids(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docs
                and _CONFIG_WRITE_RE.search(node.value)
            ):
                snippet = " ".join(node.value.split())[:70]
                offenders.append(f"{rel}:{node.lineno} -> {snippet!r}")

    assert not offenders, (
        "configuration row written outside kazma_core.config_store. Every "
        "writer must go through ConfigStore so it passes "
        "_prepare_value_for_storage, which refuses to blank a stored secret. "
        "A writer that opens the database directly skips that refusal, and "
        "the failure mode is silent and permanent: a vault pointer that "
        "cannot be decrypted resolves to the empty string, and the UI then "
        "truthfully reports that no key is stored.\n"
        "Fix: call ConfigStore.set / atomic_update instead of writing SQL.\n  "
        + "\n  ".join(offenders)
    )


#: Extensions whose files are genuinely binary and must not be scanned.
_BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".docx", ".xlsx",
    ".ttf", ".otf", ".woff", ".woff2", ".zip", ".gz", ".db", ".sqlite",
    ".sqlite3", ".pyc", ".so", ".dll", ".exe", ".webp", ".mp4", ".wasm",
    ".npz", ".npy",  # NumPy arrays (the memory benchmark's recorded vectors)
}


def test_no_literal_nul_bytes_in_source():
    """A source file must not contain a raw NUL byte.

    ``turn_preferences.js`` used U+0000 as a composite-key separator — a
    reasonable choice, since it cannot occur in a turn id — but wrote it as a
    LITERAL NUL in the file rather than as an escape. Git classifies any file
    with a NUL in its first 8000 bytes as binary, so that module shipped with
    no diffs, no line-ending normalisation and no merge support, and nobody
    noticed until a ``git ls-files --eol`` sweep on 2026-09-21 turned up one
    ``i/-text`` entry that was not an image or a font.

    The escape compiles to exactly the same string, so this costs nothing at
    runtime and keeps the file reviewable.

    Scans the whole file, not just the header: git's own detection stops at
    8000 bytes, so a NUL deeper in a large module would be invisible to it
    while still corrupting a copy/paste or an editor round-trip.
    """
    import subprocess

    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=True,
    ).stdout

    offenders: list[str] = []
    for raw in out.split(b"\x00"):
        if not raw:
            continue
        rel = raw.decode("utf-8", "surrogateescape")
        path = REPO_ROOT / rel
        if path.suffix.lower() in _BINARY_EXT or not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        count = data.count(b"\x00")
        if count:
            offenders.append(f"{rel} ({count} NUL byte(s))")

    assert not offenders, (
        "Literal NUL byte in a source file. Git treats the file as binary: "
        "no diff, no line-ending normalisation, no merge — the change is "
        "invisible in review.\n"
        "Fix: write the character as an escape (JavaScript and Python both "
        "accept a \\u0000 / \\x00 escape, which produces the identical "
        "string at runtime, so stored data stays compatible).\n  "
        + "\n  ".join(offenders)
    )
