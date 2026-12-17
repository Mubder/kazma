"""A limit that refuses before anything is written is a refusal, never an
effect whose outcome is unknown (the many-spaces soak S4-09, finding 3).

At the per-space job cap (500) a chat's reminder answered "EffectUncertain
... its effects are unknown ... must not be repeated", and the turn ended:
``schedule_task`` caught the scheduler's ``CronLimitError`` and RETURNED
``{"ok": false}``, which the registry reads as a failure after invocation.
But the cap is counted before any job is written. Anyone could meet it, with
Spaces on or off. Now the tool raises ``RefusedBeforeEffect`` (AGENTS.md
§30 G): the model reads which limit it reached, in the job's language, and
the turn goes on.

The siblings, found by the gate at the end of this file from the real
source -- a limit raised before anything is written that a tool that changes
something turned into a returned error:

* ``knowledge_create_library`` at the install's ceiling of libraries or its
  space's own limit (``KnowledgeLibraryLimit``);
* ``knowledge_ingest_site`` when another library took the last place after
  its crawl was admitted (``create_library`` in ``_ensure_library``, caught by
  the tool's own ``except Exception``);
* ``send_file`` in a web chat at the space's disk limit (``share_file``
  turns ``SpaceOverLimit`` into ``ValueError`` before the copy);
* ``knowledge_ingest_url`` when its page's library lost the last place after
  admission (``ingest_url``'s ``_ensure_library``: two calls under the tool,
  found by the review; the gate now reads functions a tool imports, three
  calls deep).

The gate: every exception a limit refuses with is declared here, raised
before or after the action began; every place a tool that changes something
reaches a function that raises one of the "before" kind, directly or through
a nested function, must end in ``RefusedBeforeEffect`` -- a handler that
returns, or a limit that leaves the tool, is the soak's shape. Negative
controls: the old shapes, planted, are each found; the old answer through
``execute_effect`` is the EffectUncertain the soak saw.
"""

from __future__ import annotations

import ast
import asyncio
import builtins
import inspect
import json
import re
import subprocess
import textwrap
import uuid
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from kazma_core.agent.effect_journal import EffectUncertain, execute_effect
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.agent.tool_registry import LocalToolRegistry
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID

from tests.test_tools_refuse_before_effect import DELEGATES, _mutating_tools, _resolve

ROOT = Path(__file__).resolve().parents[1]


# ── the tool path a chat uses ────────────────────────────────────────────


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("KAZMA_WORKSPACE", str(ws))
    from kazma_core.workspace import binding

    monkeypatch.setattr(binding, "resolve_active_root", lambda *a, **k: ws)
    return ws


def _state(turn: str, tenant: str = OWNER_SPACE_ID) -> dict[str, Any]:
    return {"thread_id": "limit-thread", "tenant_id": tenant, "created_at": turn, "iteration": 1}


def _calls(registry: LocalToolRegistry, calls: list[tuple[str, dict[str, Any]]], *,
           platform: str = "telegram", thread: str = "limit-thread",
           cron: Any = None) -> list[dict[str, Any]]:
    """Each call made as the chat graph makes it -- ``execute_effect`` with
    the graph's own approval bound (``call_authority``: the card was asked
    before) -- in a conversation on *platform* with its delivery address and
    thread bound, in one event loop. *cron*: the scheduler the tool finds,
    its store opened here; it answers ``jobs`` after the calls."""
    from kazma_core.agent.tool_registry import _graph_hitl_gate_ctx
    from kazma_core.cron.scheduler import set_cron_scheduler
    from kazma_core.safety.call_authority import call_authority
    from kazma_core.safety.hitl import set_current_thread_id
    from kazma_core.tools.send_message import set_current_delivery_target, set_current_platform

    async def run() -> list[dict[str, Any]]:
        set_current_delivery_target("telegram:4242")
        set_current_platform(platform)
        set_current_thread_id(thread)
        bound = scope.current_scope()
        turn = f"turn-{uuid.uuid4().hex}"  # the receipts' store outlives one test
        if cron is not None:
            await cron._store.init()
            set_cron_scheduler(cron)
        try:
            out = []
            for n, (name, args) in enumerate(calls, 1):
                with call_authority(_graph_hitl_gate_ctx, name, args, f"call-{n}"):
                    out.append(await execute_effect(
                        registry, _state(turn, bound.space_id if bound else OWNER_SPACE_ID),
                        {"id": f"call-{n}", "name": name, "arguments": args}, args))
            if cron is not None:
                cron.jobs = await cron.list_jobs(scoped=False)
            return out
        finally:
            if cron is not None:
                set_cron_scheduler(None)
                await cron._store.close()

    return asyncio.run(run())


def _run(registry: LocalToolRegistry, name: str, args: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return _calls(registry, [(name, args)], **kw)[0]


@pytest.fixture
def cron(tmp_path: Path) -> Iterator[Any]:
    """A real scheduler on a private store; caps of one job a tenant and
    three a thread."""
    from kazma_core.config_store import get_config_store
    from kazma_core.cron.scheduler import CronScheduler, SQLiteCronStore

    store = get_config_store()
    store.set("cron.max_jobs_per_tenant", 1)
    store.set("cron.max_jobs_per_thread", 3)
    try:
        yield CronScheduler(store=SQLiteCronStore(str(tmp_path / "cron.db")))
    finally:
        store.delete("cron.max_jobs_per_tenant")
        store.delete("cron.max_jobs_per_thread")


def _answer(out: dict[str, Any]) -> dict[str, Any]:
    return json.loads(str(out["content"]))


def test_a_reminder_at_the_job_cap_is_a_refusal_that_names_it(workspace, cron) -> None:
    registry = LocalToolRegistry(include_builtins=True)
    first, out = _calls(registry, [("schedule_task", {"timing": "2h", "prompt": "Drink water"}),
                                   ("schedule_task", {"timing": "3h", "prompt": "Stretch your legs"})],
                        cron=cron)
    assert not first.get("is_error"), first
    assert out.get("is_error") and out.get("refused"), out
    assert not out.get("effect_uncertain")
    answer = _answer(out)
    assert answer["ok"] is False and answer["code"] == "tenant_job_limit" and answer["limit"] == 1
    assert "this install holds as many scheduled jobs as its limit allows (1)" in answer["error"]
    assert "unknown" not in str(out["content"]).lower()
    assert len(cron.jobs) == 1  # nothing was written


def test_in_arabic_the_refusal_is_arabic(workspace, cron) -> None:
    registry = LocalToolRegistry(include_builtins=True)
    _first, out = _calls(registry, [("schedule_task", {"timing": "2h", "prompt": "اشرب الماء"}),
                                    ("schedule_task", {"timing": "3h", "prompt": "تمدد قليلاً"})], cron=cron)
    assert out.get("refused") and not out.get("effect_uncertain"), out
    answer = _answer(out)
    assert answer["limit"] == 1 and "المهام المجدولة في هذا التثبيت حدّها (1)" in answer["error"]
    assert "Not booked" not in answer["error"]


def test_a_conversation_at_its_cap_is_a_refusal_too(workspace, cron) -> None:
    from kazma_core.config_store import get_config_store

    get_config_store().set("cron.max_jobs_per_tenant", 50)
    get_config_store().set("cron.max_jobs_per_thread", 1)
    registry = LocalToolRegistry(include_builtins=True)
    _first, out = _calls(registry, [("schedule_task", {"timing": "2h", "prompt": "Call mum"}),
                                    ("schedule_task", {"timing": "3h", "prompt": "Call dad"})], cron=cron)
    assert out.get("refused") and not out.get("effect_uncertain"), out
    answer = _answer(out)
    assert answer["code"] == "thread_job_limit" and answer["limit"] == 1
    assert "this conversation holds as many scheduled jobs as its limit allows (1)" in answer["error"]


def test_with_spaces_on_the_cap_is_the_space_s(workspace, cron, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    registry = LocalToolRegistry(include_builtins=True)
    with scope.bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
        _first, out = _calls(registry, [("schedule_task", {"timing": "2h", "prompt": "Water the plants"}),
                                        ("schedule_task", {"timing": "3h", "prompt": "Feed the cat"})],
                             cron=cron)
    assert out.get("refused") and not out.get("effect_uncertain"), out
    answer = _answer(out)
    assert answer["code"] == "tenant_job_limit" and answer["limit"] == 1
    assert "this space holds as many scheduled jobs as its limit allows (1)" in answer["error"]


def test_a_timing_it_cannot_book_and_a_kind_it_does_not_know_are_refusals(workspace, cron) -> None:
    registry = LocalToolRegistry(include_builtins=True)
    late, odd = _calls(registry, [("schedule_task", {"timing": "yesterday at noon", "prompt": "x"}),
                                  ("schedule_task", {"timing": "2h", "prompt": "x", "kind": "alarm"})],
                       cron=cron)
    for out, code in ((late, "invalid_timing"), (odd, "invalid_request")):
        assert out.get("refused") and not out.get("effect_uncertain"), out
        assert _answer(out)["code"] == code
    assert cron.jobs == []


def test_control_the_old_returned_answer_failed_the_turn(workspace) -> None:
    """Negative control: the same refusal RETURNED, as the tool did before,
    is the soak's "effects unknown ... must not be repeated"."""
    registry = LocalToolRegistry(include_builtins=False)

    async def schedule_task(timing: str = "", prompt: str = "") -> str:
        return json.dumps({"ok": False, "code": "tenant_job_limit",
                           "error": "This install already holds 500 scheduled jobs"})

    registry.register_function("schedule_task", schedule_task)
    with pytest.raises(EffectUncertain) as ended:
        _run(registry, "schedule_task", {"timing": "1h", "prompt": "x"})
    assert "must not be repeated" in str(ended.value)


def test_a_library_past_the_ceiling_is_a_refusal(workspace, monkeypatch, tmp_path) -> None:
    from kazma_core.stores import knowledge as kb

    store = kb.KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    monkeypatch.setattr(kb, "_knowledge_store", store)
    monkeypatch.setattr(kb, "library_ceiling", lambda: 1)
    registry = LocalToolRegistry(include_builtins=True)
    try:
        made, out = _calls(registry, [("knowledge_create_library", {"library_id": "one"}),
                                      ("knowledge_create_library", {"library_id": "two"})])
        assert not made.get("is_error"), made
        assert out.get("refused") and not out.get("effect_uncertain"), out
        assert "limit of 1 libraries" in str(out["content"])
        assert store.get_library("two") is None
    finally:
        store.close()


def test_a_crawl_whose_library_lost_its_place_after_admission_is_a_refusal(workspace, monkeypatch,
                                                                         tmp_path) -> None:
    """Admitted under the ceiling; another library took the last place
    before this crawl's own was made."""
    from kazma_core.stores import knowledge as kb
    from kazma_core.stores import knowledge_ingest

    store = kb.KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    monkeypatch.setattr(kb, "_knowledge_store", store)
    finished: list[str] = []

    class _Job:
        job_id = "job-1"

        def finish(self, status: str) -> None:
            finished.append(status)

    async def admitted(*_a: Any, **_k: Any) -> tuple[Any, ...]:
        return (_Job(),)

    def full(*_a: Any, **_k: Any) -> Any:
        raise kb.KnowledgeLibraryLimit(1)

    monkeypatch.setattr(knowledge_ingest, "_prepare_ingest_site", admitted)
    monkeypatch.setattr(store, "create_library", full)
    registry = LocalToolRegistry(include_builtins=True)
    try:
        out = _run(registry, "knowledge_ingest_site", {"library_id": "docs",
                                                       "seed_url": "https://docs.example.test/"})
        assert out.get("refused") and not out.get("effect_uncertain"), out
        assert "limit of 1 libraries" in str(out["content"])
        assert finished == ["interrupted"]  # the admitted crawl ends
    finally:
        store.close()


def _page_whose_library_loses_its_place(monkeypatch: Any, tmp_path: Path) -> Any:
    """A store whose page ingest is admitted (``ensure_capacity`` passes),
    reads the page (no network: the address check and the fetch are stood
    in for), and then finds its space's last place taken when it makes the
    library."""
    from kazma_core.stores import knowledge as kb
    from kazma_core.stores import knowledge_ingest
    from kazma_core.web_acquire import dns_worker

    store = kb.KnowledgeStore(db_path=str(tmp_path / "knowledge.db"))
    monkeypatch.setattr(kb, "_knowledge_store", store)
    monkeypatch.setattr(knowledge_ingest, "_knowledge_index", lambda: None)

    async def public(url: str, **_k: Any) -> None:
        return None

    async def read(url: str, **_k: Any) -> tuple[str, str, str]:
        return "The page's words.", "ok", ""

    def taken(*_a: Any, **_k: Any) -> Any:
        raise kb.KnowledgeSpaceLibraryLimit(2)

    monkeypatch.setattr(dns_worker, "validate_public_url", public)
    monkeypatch.setattr(knowledge_ingest, "_extract_page", read)
    monkeypatch.setattr(store, "create_library", taken)
    return store


def test_a_page_whose_library_lost_its_place_after_admission_is_a_refusal(workspace, monkeypatch,
                                                                        tmp_path) -> None:
    """The S4-09 review: ``ingest_url`` let the limit leave it, and the tool
    answered "knowledge_ingest_url failed" (effects unknown)."""
    store = _page_whose_library_loses_its_place(monkeypatch, tmp_path)
    registry = LocalToolRegistry(include_builtins=True)
    try:
        out = _run(registry, "knowledge_ingest_url", {"library_id": "docs",
                                                      "url": "https://docs.example.test/page"})
        assert out.get("refused") and not out.get("effect_uncertain"), out
        assert "as its limit allows (2)" in str(out["content"]) and "refused" in str(out["content"])
        assert store.get_library("docs") is None
    finally:
        store.close()


def test_the_page_names_the_limit_it_lost_its_place_to(monkeypatch, tmp_path) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_ui import kb_api

    store = _page_whose_library_loses_its_place(monkeypatch, tmp_path)
    app = FastAPI()
    app.include_router(kb_api.create_kb_router())
    try:
        refused = TestClient(app).post("/api/kb/ingest", json={
            "library_id": "docs", "url": "https://docs.example.test/page", "mode": "page"})
        assert refused.status_code == 409, refused.text
        assert refused.json()["code"] == "kb_space_library_limit" and refused.json()["limit"] == 2
    finally:
        store.close()


def test_a_file_shared_at_the_space_s_disk_limit_is_a_refusal(workspace, monkeypatch) -> None:
    from kazma_core.spaces import space_limits

    (workspace / "report.txt").write_text("words", encoding="utf-8")

    def at_the_limit(_size: int = 0) -> None:
        raise space_limits.SpaceOverLimit("disk_bytes", "This space's files have reached their limit (1 MiB).")

    monkeypatch.setattr(space_limits, "refuse_write_for_disk", at_the_limit)
    registry = LocalToolRegistry(include_builtins=True)
    out = _run(registry, "send_file", {"file_path": str(workspace / "report.txt")}, platform="web")
    assert out.get("refused") and not out.get("effect_uncertain"), out
    assert "reached their limit" in str(out["content"]) and "File shared" not in str(out["content"])


# ── the class: every limit refused before anything is written ────────────

#: Every exception a limit refuses with, by class name: ``"before"`` when it
#: is raised before anything is written, sent or started (an admission check,
#: a cap counted before the row), else why it comes once the action began.
#: A new one is declared here (the gate below fails until it is).
LIMIT_REFUSALS: dict[str, str] = {
    "CronLimitError": "before",
    "KnowledgeStorageFull": "before",
    "KnowledgeSpaceFull": "before",
    "KnowledgeLibraryLimit": "before",
    "KnowledgeSpaceLibraryLimit": "before",
    "SpaceOverLimit": "before",
    "CapacityError": "before",
    "StorageQuotaExceededError": "before",
    "_ReferenceLimitExceeded": "before",
    "XBudgetUnavailable": "before",
    "XDailyLimitReached": "before",
    "LimitRefused": "before",
    "LimitsRefused": "before",
    "DocumentLimitError": "after: a document past a parser's bound, met while it is read (the intake began)",
    "OutputLimitExceeded": "after: the command ran; its output passed the budget",
    "_DriverLimitError": "after: the browser was already driving the page",
    "_TextLimit": "after: a page's text cut while it is read; never leaves web_acquire.document",
    "_LinkLimit": "after: a page's links cut while they are read; never leaves web_acquire.links",
}

_LIMIT_NAME = re.compile(r"Limit|Quota|Full|Exceeded|TooMany|Budget|Capacity")
_BEFORE = frozenset(n for n, why in LIMIT_REFUSALS.items() if why == "before")
_REFUSING = {"RefusedBeforeEffect", "KnownEffectError"}


@cache
def _sources() -> dict[str, ast.Module]:
    listed = subprocess.run(["git", "ls-files", "kazma-*"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.split()
    return {rel: ast.parse((ROOT / rel).read_text(encoding="utf-8"))
            for rel in listed if rel.endswith(".py") and "/tests/" not in rel}


def _name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _class_bases(trees: dict[str, ast.Module]) -> dict[str, set[str]]:
    bases: dict[str, set[str]] = {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases.setdefault(node.name, set()).update(_name(b) for b in node.bases)
    return bases


def _ancestors(name: str, bases: dict[str, set[str]], seen: frozenset[str] = frozenset()) -> set[str]:
    """*name* and every class it derives from, by name (the source's own
    classes, then Python's)."""
    if name in seen:
        return set()
    out = {name}
    if name in bases:
        for base in bases[name]:
            out |= _ancestors(base, bases, seen | {name})
        return out
    builtin = getattr(builtins, name, None)
    if isinstance(builtin, type):
        out |= {c.__name__ for c in builtin.__mro__}
    return out


def _is_exception(name: str, bases: dict[str, set[str]]) -> bool:
    found = _ancestors(name, bases)
    return "BaseException" in found or any(n.endswith(("Error", "Exception")) and n != name for n in found)


def limit_exceptions(trees: dict[str, ast.Module]) -> set[str]:
    """Every exception class the source declares whose name says it is a
    limit (a cap, a quota, a budget, something full)."""
    bases = _class_bases(trees)
    return {n for n in bases if _LIMIT_NAME.search(n) and _is_exception(n, bases)}


def _caught(handler: ast.ExceptHandler) -> set[str]:
    if handler.type is None:
        return {"BaseException"}
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return {_name(k) for k in kinds}


def limit_raisers(trees: dict[str, ast.Module], before: set[str]) -> dict[str, set[str]]:
    """Function name -> the exceptions it raises for a limit refused before
    anything is written: a ``raise`` of one of *before*, or a handler that
    turns one a raiser raised into another exception (``share_file``'s
    ``ValueError`` for ``SpaceOverLimit``)."""
    bases = _class_bases(trees)
    raisers: dict[str, set[str]] = {}
    functions = [fn for tree in trees.values() for fn in ast.walk(tree)
                 if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef)]
    for fn in functions:
        for node in ast.walk(fn):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and _name(node.exc.func) in before:
                raisers.setdefault(fn.name, set()).add(_name(node.exc.func))
    direct = {name: set(kinds) for name, kinds in raisers.items()}
    for fn in functions:
        for node in ast.walk(fn):
            if not isinstance(node, ast.Try):
                continue
            reached = set().union(*[direct[_name(n)] for s in node.body for n in ast.walk(s)
                                    if isinstance(n, ast.Name | ast.Attribute) and _name(n) in direct] or [set()])
            for handler in node.handlers:
                if not any(_caught(handler) & _ancestors(kind, bases) for kind in reached):
                    continue
                for inner in ast.walk(handler):
                    if (isinstance(inner, ast.Raise) and isinstance(inner.exc, ast.Call)
                            and _name(inner.exc.func) not in before | _REFUSING):
                        raisers.setdefault(fn.name, set()).add(_name(inner.exc.func))
    return raisers


def _refuses(raised: ast.AST, func: Any) -> bool:
    """A ``raise`` of a ``RefusedBeforeEffect``, or of what a helper of the
    module that says it returns one builds (``_booking_refused(...)``)."""
    if not isinstance(raised, ast.Call):
        return False
    callee = _name(raised.func)
    if callee in _REFUSING:
        return True
    helper = getattr(func, "__globals__", {}).get(callee)
    if inspect.isfunction(helper):
        returns = inspect.signature(helper).return_annotation
        return returns in (RefusedBeforeEffect, "RefusedBeforeEffect")
    return False


def _handler_end(handler: ast.ExceptHandler, func: Any, kind: str) -> tuple[str, set[str]]:
    """``refused``, ``raised`` (passed on, as the exceptions it raises: the
    same for a bare ``raise`` or the caught name, the new one for a
    conversion; the next handler out decides) or ``returned`` (the limit
    becomes the tool's returned error)."""
    raises = [n for n in ast.walk(handler) if isinstance(n, ast.Raise)]
    if any(_refuses(n.exc, func) for n in raises if n.exc is not None):
        return "refused", set()
    if not raises:
        return "returned", set()
    kinds = {_name(n.exc.func) if isinstance(n.exc, ast.Call) and _name(n.exc.func) else kind for n in raises}
    return "raised", kinds


#: How many calls deep the gate follows a function it can resolve: the tool,
#: what it imports by name, and what that imports (``knowledge_ingest_url``
#: -> ``ingest_url`` -> its own ``_ensure_library``: the S4-09 review's
#: sibling, a limit two hops under the tool).
_DEPTH = 3


def _imported(root: ast.AST, func: Any) -> dict[str, Any]:
    """The functions of Kazma's own packages *func* can name: imported in its
    body (``from kazma_core.stores.knowledge_ingest import ingest_url``) or
    in its module. (This file's own, for the planted controls.)"""
    import importlib

    own = ("kazma_", __name__)
    found: dict[str, Any] = {}
    for node in ast.walk(root):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith(own):
            try:
                module = importlib.import_module(node.module)
            except ImportError:
                continue
            for alias in node.names:
                found[alias.asname or alias.name] = getattr(module, alias.name, None)
    for name, value in getattr(func, "__globals__", {}).items():
        found.setdefault(name, value)
    return {name: value for name, value in found.items()
            if inspect.isfunction(value) and str(value.__module__).startswith(own)}


_LEAKS: dict[Any, set[str]] = {}


def _leaks(func: Any, raisers: dict[str, set[str]], bases: dict[str, set[str]], depth: int) -> set[str]:
    """The limits refused before anything is written that leave *func*."""
    func = inspect.unwrap(func)
    key = (func, depth)
    if key not in _LEAKS:
        _LEAKS[key] = set()  # a call back into itself adds nothing
        _LEAKS[key] = _analysed(func, raisers, bases, depth)[1]
    return _LEAKS[key]


def returned_limits(func: Any, raisers: dict[str, set[str]], bases: dict[str, set[str]]) -> list[tuple[int, str]]:
    """(line, what) of each limit refused before anything is written that
    *func* turns into a returned error, or lets leave it (the registry then
    answers "failed after invocation"): every name of a raiser it calls or
    hands on (``asyncio.to_thread(share_file, ...)``), every function of its
    own it hands on that reaches one, and every function it imports by name
    that lets one leave it, to :data:`_DEPTH` calls."""
    found, leaving = _analysed(func, raisers, bases, _DEPTH)
    start = inspect.getsourcelines(inspect.unwrap(func))[1]
    return found + [(start, f"{kind} leaves the tool") for kind in sorted(leaving)]


def _analysed(func: Any, raisers: dict[str, set[str]], bases: dict[str, set[str]],
              depth: int) -> tuple[list[tuple[int, str]], set[str]]:
    """What :func:`returned_limits` finds in *func*, and the limits that
    leave it."""
    func = inspect.unwrap(func)
    source = textwrap.dedent(inspect.getsource(func))
    start = inspect.getsourcelines(func)[1]
    root = ast.parse(source).body[0]
    callees = _imported(root, func) if depth > 1 else {}
    nested = {n.name: n for n in ast.walk(root) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n is not root}
    parents: dict[int, ast.AST] = {}
    for parent in ast.walk(root):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent

    def escaping(fn: ast.AST, seen: frozenset[str], found: list[tuple[int, str]]) -> set[str]:
        """The limits that leave *fn*; each one a handler of it returns is
        added to *found*. A site is a ``raise`` of a limit, or a name that
        reaches one: a function of its own, a function it imports (by its
        own analysis: a name it resolves is never matched by name alone --
        ``book_x_post``'s ``schedule`` is the X service's, not the
        scheduler's), else a raiser known by name (a method)."""
        leaving: set[str] = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and _name(node.exc.func) in _BEFORE:
                name, kinds = "raise", {_name(node.exc.func)}
            elif isinstance(node, ast.Name | ast.Attribute) and isinstance(node.ctx, ast.Load):
                name = _name(node)
                if name in nested and name not in seen and nested[name] is not fn:
                    kinds = escaping(nested[name], seen | {name}, found)
                elif isinstance(node, ast.Name) and name in callees:
                    kinds = set() if callees[name] is func else _leaks(callees[name], raisers, bases, depth - 1)
                else:
                    kinds = set(raisers.get(name, ()))
            else:
                continue
            if not kinds or _owner(node) is not fn:
                continue
            for kind in kinds:
                for end, as_kind in _travel(node, kind, fn):
                    if end == "returned":
                        found.append((node.lineno + start - 1, f"{name}: {as_kind} returned"))
                    elif end == "left":
                        leaving.add(as_kind)
        return leaving

    def _owner(node: ast.AST) -> ast.AST:
        here = parents.get(id(node))
        while here is not None and not isinstance(here, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            here = parents.get(id(here))
        return here if here is not None else root

    def _travel(node: ast.AST, kind: str, fn: ast.AST) -> list[tuple[str, str]]:
        """Where *kind*, raised at *node*, ends inside *fn*, and as what:
        ``refused``, ``returned``, or ``left`` (it leaves *fn*)."""
        child, here = node, parents.get(id(node))
        while here is not None and here is not parents.get(id(fn)):
            if isinstance(here, ast.Try) and child in here.body:
                for handler in here.handlers:
                    if _caught(handler) & _ancestors(kind, bases):
                        end, kinds = _handler_end(handler, func, kind)
                        if end != "raised":
                            return [(end, kind)]
                        return [out for new in sorted(kinds) for out in _travel(here, new, fn)]
            if here is fn:
                break
            child, here = here, parents.get(id(here))
        return [("left", kind)]

    found: list[tuple[int, str]] = []
    leaving = escaping(root, frozenset(), found)
    return found, leaving


@cache
def _read() -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """The source's classes and its raisers of a limit refused before
    anything is written, read once."""
    trees = _sources()
    before = {n for n, why in LIMIT_REFUSALS.items() if why == "before"}
    return _class_bases(trees), limit_raisers(trees, before)


#: (tool, function it calls) whose limit cannot reach the tool there, with
#: why: the read follows names, not the arguments a call is given.
ADMITTED: dict[tuple[str, str], str] = {
    ("knowledge_ingest_site", "ingest_site"): (
        "the tool admits the crawl first and hands ingest_site the admission (_prepared): "
        "ingest_site asks _prepare_ingest_site, the one place its limits come from, only "
        "when it is given none"),
}


def _violations() -> tuple[dict[str, list[tuple[int, str]]], set[tuple[str, str]]]:
    """Each tool's limits refused before it acted that it returns or lets
    leave it, and the :data:`ADMITTED` pairs that were met."""
    bases, raisers = _read()
    out: dict[str, list[tuple[int, str]]] = {}
    met: set[tuple[str, str]] = set()
    for name, func in _mutating_tools().items():
        hits = returned_limits(func, raisers, bases)
        for spec in DELEGATES.get(name, []):
            hits += returned_limits(_resolve(spec, func), raisers, bases)
        kept = []
        for line, what in hits:
            pair = (name, what.split(":", 1)[0])
            if pair in ADMITTED:
                met.add(pair)
            else:
                kept.append((line, what))
        if kept:
            out[name] = kept
    return out, met


def test_every_limit_exception_is_declared() -> None:
    found = limit_exceptions(_sources())
    missing = sorted(found - set(LIMIT_REFUSALS))
    assert not missing, f"limit exceptions not declared before or after the action: {missing}"
    stale = sorted(set(LIMIT_REFUSALS) - found)
    assert not stale, f"declared limit exceptions the source no longer has: {stale}"


def test_no_tool_that_changes_something_returns_a_limit_refused_before_it_acted() -> None:
    violations, met = _violations()
    assert not violations, "\n".join(
        f"{name}: line {line}: {what}" for name, hits in violations.items() for line, what in hits)
    stale = sorted(set(ADMITTED) - met)
    assert not stale, f"declared pairs the gate no longer meets (drop them): {stale}"


def test_the_raisers_are_read_from_the_source() -> None:
    """The four the soak's siblings reach, found without being named."""
    _bases, raisers = _read()
    assert "CronLimitError" in raisers["schedule"]
    assert "KnowledgeLibraryLimit" in raisers["create_library"]
    assert "SpaceOverLimit" in raisers["refuse_write_for_disk"]
    assert raisers["share_file"] == {"ValueError"}  # a conversion, one hop


# ── negative controls ───────────────────────────────────────────────────


def test_control_the_declaration_sees_a_new_limit_exception() -> None:
    planted = ast.parse(textwrap.dedent("""
        class PlantedQuotaExceeded(ValueError):
            pass

        class RateLimiter:
            pass

        class _SpaceTooMany(PlantedQuotaExceeded):
            pass
    """))
    assert limit_exceptions({"planted.py": planted}) == {"PlantedQuotaExceeded", "_SpaceTooMany"}


class CronLimitError(ValueError):  # the planted tools' own, by name like the product's
    pass


class KnowledgeStorageFull(RuntimeError):  # noqa: N818 -- the product's own name
    pass


async def _old_schedule_task(scheduler: Any) -> str:
    try:
        result = await scheduler.schedule(timing="1h", prompt="x")
        return json.dumps({"ok": True, **result})
    except CronLimitError as e:
        return json.dumps({"ok": False, "error": str(e)})
    except Exception as e:  # noqa: BLE001
        return f"Error scheduling task: {e}"


def _refusal(exc: Exception) -> RefusedBeforeEffect:
    return RefusedBeforeEffect(str(exc))


async def _new_schedule_task(scheduler: Any) -> str:
    try:
        result = await scheduler.schedule(timing="1h", prompt="x")
        return json.dumps({"ok": True, **result})
    except CronLimitError as e:
        raise _refusal(e) from None
    except Exception as e:  # noqa: BLE001
        return f"Error scheduling task: {e}"


async def _old_ingest_site(store: Any) -> str:
    try:
        def _ensure() -> None:
            store.create_library("docs", "Docs")

        try:
            await asyncio.to_thread(_ensure)
        except Exception:
            raise
        return "done"
    except RefusedBeforeEffect:
        raise
    except Exception as exc:  # noqa: BLE001
        return f"Error: knowledge_ingest_site failed — {exc}"


async def _old_send_file(path: Any) -> str:
    from kazma_core.chat_files import share_file

    try:
        shared = await asyncio.to_thread(share_file, path, thread_id="t")
    except (OSError, ValueError) as exc:
        return f"Error sharing file: {exc}"
    return str(shared)


async def _old_ingest_url_tool(url: str) -> str:
    """The S4-09 review's shape: the tool hands the page to a function it
    imports, which lets the library limit leave it."""
    try:
        from tests.test_limit_refusals_keep_the_turn import _old_ingest_url

        await _old_ingest_url(url)
        return "done"
    except RefusedBeforeEffect:
        raise
    except Exception as exc:  # noqa: BLE001
        return f"Error: knowledge_ingest_url failed — {exc}"


async def _old_ingest_url(url: str) -> None:
    store: Any = None

    def _ensure_library() -> None:
        store.create_library("docs", "Docs", seed_url=url)

    await asyncio.to_thread(_ensure_library)


async def _unguarded(store: Any) -> str:
    store.create_library("docs", "Docs")
    return "done"


@pytest.mark.parametrize("planted, kind", [
    (_old_schedule_task, "CronLimitError returned"),
    (_old_ingest_site, "KnowledgeLibraryLimit returned"),
    (_old_send_file, "ValueError returned"),
    (_unguarded, "KnowledgeLibraryLimit leaves the tool"),
    (_old_ingest_url_tool, "KnowledgeLibraryLimit returned"),
])
def test_control_the_gate_sees_each_old_shape(planted: Any, kind: str) -> None:
    bases, raisers = _read()
    hits = returned_limits(planted, raisers, bases)
    assert any(what.endswith(kind) for _line, what in hits), hits


def test_control_a_refusal_raised_in_the_handler_passes() -> None:
    bases, raisers = _read()
    assert returned_limits(_new_schedule_task, raisers, bases) == []
