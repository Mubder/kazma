"""Every route that takes a chat, a thread or a person's session declares
whose it may touch, and asks the one answer for it.

The 2026-09-22 audit found the same gap in three route families at once. The
approval route checked that the caller's tenant owns the thread; its siblings —
the replay reads and deletes, the chat stop/steer/abort controls, and the
dashboard's list/delete/clear-all — did not, and nothing compared them.

So this gate walks the real app's route table (``create_app``: every route it
serves, at the path it is served at) and takes every route whose path, inputs
(a path, query or body field, the fields of a body model included) or handler
names a thread id (``thread_id``), a chat id (``chat_id``: a chat named by its
session or thread id) or a session id (``session_id``: a chat's, a research
session's, or a person's sign-in session's). Each needs an entry in
``POLICY``: a new one fails here until someone decides, in writing, which rule
it follows. Until 2026-12-10 the gate read decorators in the source and saw a
``session_id`` only on a socket, so about twenty routes that take one --
research sessions, sign-in sessions, chat rename, pin and archive -- were in
no table. A route defined in the source that no app serves is reported too
(``NOT_SERVED``), so a route a switch mounts is not missed.

A rule is one part or several joined by ``+``:

``owner``      a chat or a thread: the handler asks ``kazma_ui.thread_ownership``
               (``caller_chat`` and the checks built on it) or
               ``get_by_thread_id``. ``tests/test_thread_ownership_routes.py``
               and ``tests/test_chat_route_owners.py`` are the behavioural half.
``research``   a research session: ``research_session.session_here`` (the
               request's space sees it) or ``session_to_change`` (that, and who
               may change it).
``sign_in``    a person's sign-in session: ``web_sessions.end_one_session``,
               which acts only on a session of the account it is given.
``admin``      an instance-wide view; the handler must require admin.
``session``    the id is looked up only in the caller's own tenant-scoped store
               (the chat store, the tenant's memory rows), and an id it does not
               hold reaches nothing. Not checkable by AST, so the reason is the
               review, and it is mandatory.
``not_taken``  the handler names the key, but takes no such id from the caller
               (a column it returns, a field of something else); the reason
               says which, and it is mandatory.
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import subprocess
import sys
import textwrap
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
_ROUTE_METHODS = {"get", "post", "put", "delete", "patch", "api_route", "websocket"}
#: The names a route takes a chat, a thread or a session by.
_IDS = frozenset({"thread_id", "chat_id", "session_id"})

#: The one answer of each rule that is checked by name: a handler declared
#: with the rule references one of these (an import alias counts as the name
#: it imports).
CHECKS: dict[str, frozenset[str]] = {
    "owner": frozenset({
        "require_thread_owned", "_require_thread_owned", "resolve_caller_thread",
        "caller_chat", "refused_chat", "owned_threads", "owned_threads_async",
        "get_by_thread_id",
    }),
    "research": frozenset({"session_here", "session_to_change"}),
    "sign_in": frozenset({"end_one_session"}),
    "admin": frozenset({"require_admin", "admin_decision", "_is_caller_admin", "_require_admin",
                        "_admin_refused"}),
}
_MISSING = {
    "owner": "never checks ownership",
    "research": "never asks whose research session it is",
    "sign_in": "never asks whose sign-in session it is",
    "admin": "never requires admin",
}
#: Rules that cannot be checked by AST: the reason is the review.
REASONED = frozenset({"session", "not_taken"})

SSE = "kazma-ui/kazma_ui/sse_chat/__init__.py"
REPLAY = "kazma-ui/kazma_ui/replay_routes.py"
MISC = "kazma-ui/kazma_ui/routes_direct/misc.py"
DASH = "kazma-ui/kazma_ui/dashboard.py"
MEMORY = "kazma-ui/kazma_ui/memory_api.py"
MEMORY_DIRECT = "kazma-ui/kazma_ui/routes_direct/memory.py"
RESEARCH = "kazma-ui/kazma_ui/research_panel/routes.py"
SIGN_IN = "kazma-ui/kazma_ui/sign_in_api.py"
MOVE = "kazma-ui/kazma_ui/chat_move.py"
SETTLE = "kazma-ui/kazma_ui/settle_card_api.py"

POLICY: dict[tuple[str, str, str], tuple[str, str]] = {
    ("POST", "/api/chat/sessions", SSE): (
        "session",
        "HTTP registers a caller-tenant shell; new nondefault tenants get a "
        "fresh graph id, and a missing gateway session cannot be claimed",
    ),
    # Replay: reads and rewrites conversation state.
    ("GET", "/api/replay/snapshots/{thread_id}", REPLAY): ("owner", ""),
    # A step is addressed by its snapshot id since 2026-10-14 (Time Travel
    # TT-01; was {iteration}, which restarts every turn).
    ("GET", "/api/replay/snapshots/{thread_id}/{snapshot_id}", REPLAY): ("owner", ""),
    ("POST", "/api/replay/restore", REPLAY): ("owner", ""),
    ("POST", "/api/replay/fork", REPLAY): ("owner", ""),
    ("POST", "/api/replay/compare", REPLAY): ("owner", ""),
    ("DELETE", "/api/replay/threads/{thread_id}", REPLAY): ("owner", ""),
    # Chat controls act on the caller's own running turn.
    ("POST", "/api/chat/stop", SSE): ("owner", ""),
    ("POST", "/api/chat/steer", SSE): ("owner", ""),
    ("POST", "/api/chat/abort", SSE): ("owner", ""),
    # The caller's own chat answers its snapshot; any other id a draft that
    # reads no chat, the same for another's chat as for none (2026-12-13).
    ("GET", "/api/chat/capacity", SSE): ("owner", ""),
    ("GET", "/api/chat/sessions/{session_id}/messages", SSE): ("owner", ""),
    # HITL approvals.
    ("POST", "/api/approve/{thread_id}", MISC): ("owner", ""),
    ("GET", "/api/pending-approvals", MISC): ("owner", ""),
    ("POST", "/api/pending-approvals/clear", MISC): ("admin+owner", ""),
    # Dashboard: the instance's whole checkpoint store.
    ("GET", "/api/sessions", DASH): ("admin", ""),
    ("GET", "/api/dashboard/answer-quality", DASH): ("admin", ""),
    ("DELETE", "/api/sessions/{thread_id}", DASH): ("admin", ""),
    # Thread resolved from the caller's own session.
    ("POST", "/api/chat/stream", SSE): (
        "session",
        "_resolve_session loads or creates the session inside the caller's "
        "tenant; the thread id comes from that session, never from the body",
    ),
    # Asked first since 2026-12: another space's id answers 404, as one that
    # does not exist (it answered 200 with an empty status).
    ("GET", "/api/chat/sessions/{session_id}/status", SSE): ("owner", ""),
    # A whole chat changed in the caller's own chat store: asked first since
    # 2026-12-10 (another space's id answers 404, as one that does not exist).
    ("PATCH", "/api/chat/sessions/{session_id}", SSE): ("owner", ""),
    ("POST", "/api/chat/sessions/{session_id}/archive", SSE): ("owner", ""),
    ("POST", "/api/chat/sessions/{session_id}/unarchive", SSE): ("owner", ""),
    ("POST", "/api/chat/sessions/{session_id}/pin", SSE): ("owner", ""),
    ("POST", "/api/chat/sessions/{session_id}/unpin", SSE): ("owner", ""),
    ("POST", "/api/sessions/clear-all", DASH): ("admin", ""),
    # A chat kept out of memory: forgetting it also clears the chat's steps,
    # task record and queued work, all keyed by the chat (2026-12-09).
    ("GET", "/api/memory/v2/chats/{chat_id}/memory", MEMORY): (
        "session",
        "reads only the caller's tenant's memory rows of the chat (a count and "
        "the kept-out mark, both held to the tenant); touches no store keyed "
        "by the chat. Its subject outlives the chat (a deleted chat's "
        "memories stay until forgotten), so it is not asked whose chat it is",
    ),
    ("PUT", "/api/memory/v2/chats/{chat_id}/memory", MEMORY): ("owner", ""),
    # Asked first since 2026-12 (it answered another space's id "ok").
    ("DELETE", "/api/chat/sessions/{session_id}", SSE): ("owner", ""),
    ("WEBSOCKET", "/ws/chat/{session_id}", "kazma-ui/kazma_ui/routes/ws_chat.py"): (
        "session",
        "the socket's session is the caller's and it watches only that "
        "session's own thread; it takes no thread id from a frame (turn "
        "control, approve_tool included, is refused -- AUD-026)",
    ),
    # Moving a chat to another space (Spaces only).
    ("GET", "/api/chat/sessions/{session_id}/move", MOVE): (
        "session",
        "reads the chat only as the bound space's chat store holds it "
        "(_snapshot_in binds the caller's space and account); another space's "
        "id is answered not_found, 404",
    ),
    ("POST", "/api/chat/sessions/{session_id}/move", MOVE): (
        "session",
        "moves the chat only from the caller's bound space, as its chat store "
        "holds it (_move reads it there first); another space's id is answered "
        "not_found, 404, and nothing moves",
    ),
    # The settle card a move or fork refusal offers (review 7, R7-2): the
    # caller's own chat; another space's thread answers 404.
    ("GET", "/api/chat/threads/{thread_id}/unknown-outcomes", SETTLE): ("owner", ""),
    ("POST", "/api/chat/threads/{thread_id}/unknown-outcomes", SETTLE): ("owner", ""),
    # Research sessions: research_session.session_here / session_to_change.
    ("GET", "/api/research/sessions/{session_id}", RESEARCH): ("research", ""),
    ("GET", "/api/research/sessions/{session_id}/stream", RESEARCH): ("research", ""),
    ("POST", "/api/research/sessions/{session_id}/export", RESEARCH): ("research", ""),
    ("GET", "/api/research/eval", RESEARCH): ("research", ""),
    ("POST", "/api/research/sessions/{session_id}/resume", RESEARCH): ("research", ""),
    ("POST", "/api/research/sessions/{session_id}/archive", RESEARCH): ("research", ""),
    ("POST", "/api/research/sessions/{session_id}/unarchive", RESEARCH): ("research", ""),
    ("POST", "/api/research/sessions/{session_id}/cancel", RESEARCH): ("research", ""),
    ("DELETE", "/api/research/sessions/{session_id}", RESEARCH): ("research", ""),
    # Sign-in sessions: one of the caller's own, or (the admin) one of the
    # person the path names -- never another person's.
    ("POST", "/api/account/sessions/{session_id}/end", SIGN_IN): ("sign_in", ""),
    ("POST", "/api/people/{account_id}/sessions/{session_id}/end", SIGN_IN): ("admin+sign_in", ""),
    # A chat id that only narrows the caller's own tenant's memory.
    ("POST", "/api/memory/v2/probe", MEMORY_DIRECT): (
        "session",
        "the chat id only ranks the caller's tenant's own memories higher "
        "(recall's session bias); recall reads that tenant's rows alone",
    ),
    ("POST", "/api/memory/v2/federated-search", MEMORY_DIRECT): (
        "session",
        "the chat id only ranks the caller's tenant's own memories higher "
        "(federated_search passes it to recall's session bias, tenant bound)",
    ),
    ("GET", "/api/memory/v2/episodes", MEMORY_DIRECT): (
        "not_taken",
        "session_id is a column of the caller's tenant's episodes it returns; "
        "the route takes no chat id",
    ),
    ("POST", "/api/voice/livekit/token", "kazma-ui/kazma_ui/routes_voice.py"): (
        "session",
        "the chat id names a voice room inside the caller's own space "
        "(_livekit_room digests the space, the asker and the chat id); no store is read",
    ),
    ("GET", "/api/swarm/output-target", "kazma-ui/kazma_ui/swarm_panel/routes_general.py"): (
        "not_taken",
        "chat_id is the swarm output target's chat-app destination in the "
        "install's settings, not a chat of Kazma's; the route takes no id",
    ),
}

#: Routes defined in the source that take a chat but that ``create_app``
#: does not serve, each with why: ``"METHOD path file"`` -> reason.
NOT_SERVED: dict[str, str] = {}


# ── what a handler is ────────────────────────────────────────────────────


@dataclass(frozen=True)
class Handler:
    """A served route's handler: whether it takes a chat, the names it
    references, and where it is defined (its file and first line)."""

    takes: bool
    refs: frozenset[str]
    where: tuple[str, int]


#: The package folders a handler's file is named from.
_PACKAGES = ("kazma-ui", "kazma-gateway", "kazma-core", "kazma-cli", "kazma-tui", "kazma-skills")


def _relative(file: str) -> str:
    """A handler's file as the repository names it; a file outside every
    package (a test's planted module) by its name."""
    parts = Path(file).resolve().parts
    for i in range(len(parts) - 1, -1, -1):
        if parts[i] in _PACKAGES:
            return "/".join(parts[i:])
    return Path(file).name


def _referenced(fn: ast.AST) -> frozenset[str]:
    """Every name and attribute the handler references; a name imported under
    another (``session_here as get_session``) also counts as the one it imports."""
    aliases = {
        alias.asname: alias.name
        for node in ast.walk(fn) if isinstance(node, ast.ImportFrom)
        for alias in node.names if alias.asname
    }
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)
    }
    return frozenset(names | {aliases[n] for n in names if n in aliases})


def _named_in(fn: ast.AST) -> set[str]:
    """Its parameters, the names it reads and the strings it holds."""
    args = fn.args  # type: ignore[attr-defined]
    params = {a.arg for a in (*args.args, *args.kwonlyargs)}
    names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
    strings = {n.value for n in ast.walk(fn) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return params | names | strings


def _takes(fn: ast.AST, paths: list[str], inputs: frozenset[str] | set[str] = frozenset()) -> bool:
    """Whether a route takes a chat, a thread or a session: a path field,
    an input, or a name or string of its handler."""
    return any(f"{{{key}}}" in path for key in _IDS for path in paths) or bool(
        (_named_in(fn) | set(inputs)) & _IDS
    )


def _first_line(fn: ast.AST) -> int:
    return min([d.lineno for d in fn.decorator_list] + [fn.lineno])  # type: ignore[attr-defined]


# ── the routes the app serves ────────────────────────────────────────────


def _all_routes(routes: Any) -> list[Any]:
    """Every route, with the path it is served at (an included router's
    prefix kept; ``tests/test_api_route_callers.py``)."""
    out: list[Any] = []
    for route in routes:
        effective = getattr(route, "effective_candidates", None)
        if callable(effective):
            out.extend(_all_routes(effective()))
            continue
        inner = getattr(route, "original_router", None)
        out.extend(_all_routes(inner.routes) if inner is not None else [route])
    return out


def _model_fields(annotation: Any) -> set[str]:
    out: set[str] = set()
    for kind in (annotation, *typing.get_args(annotation)):
        fields = getattr(kind, "model_fields", None)
        if isinstance(fields, dict):
            out |= set(fields)
    return out


def _inputs(dependant: Any) -> set[str]:
    """What the caller sends the route: its path, query and body fields, the
    fields of a body model, and those of every dependency."""
    if dependant is None:
        return set()
    out: set[str] = set()
    for group in ("path_params", "query_params", "header_params", "cookie_params", "body_params"):
        for field in getattr(dependant, group, None) or ():
            out.add(str(field.name))
            info = getattr(field, "field_info", None)
            out |= _model_fields(getattr(info, "annotation", None))
            out |= _model_fields(getattr(field, "type_", None))
    for sub in getattr(dependant, "dependencies", None) or ():
        out |= _inputs(sub)
    return out


def served_handlers(app: Any) -> tuple[dict[tuple[str, str, str], Handler], list[str]]:
    """``(METHOD, path, file) -> Handler`` for every route *app* serves, and
    the routes whose handler could not be read (each one a problem: a route
    the gate cannot read is not passed)."""
    found: dict[tuple[str, str, str], Handler] = {}
    unread: list[str] = []
    for route in _all_routes(app.routes):
        inner = getattr(route, "starlette_route", None) or route
        endpoint = getattr(route, "endpoint", None) or getattr(inner, "endpoint", None)
        if endpoint is None:
            continue  # a mount (static files): no handler of Kazma's
        path = getattr(route, "path", "") or getattr(inner, "path", "")
        methods = getattr(route, "methods", None) or getattr(inner, "methods", None)
        fn = inspect.unwrap(endpoint)
        try:
            tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
            file = inspect.getsourcefile(fn) or ""
        except (OSError, TypeError, SyntaxError) as exc:
            unread.append(f"{path}: {type(exc).__name__}")
            continue
        node = tree.body[0]
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            unread.append(f"{path}: not a function")
            continue
        handler = Handler(
            takes=_takes(node, [path], _inputs(getattr(route, "dependant", None))),
            refs=_referenced(node),
            where=(_relative(file), fn.__code__.co_firstlineno),
        )
        for method in sorted(methods) if methods else ["WEBSOCKET"]:
            found[(method.upper(), path, handler.where[0])] = handler
    return found, unread


def chat_routes(served: dict[tuple[str, str, str], Handler]) -> dict[tuple[str, str, str], frozenset[str]]:
    """The served routes that take a chat, a thread or a session, with the
    names each references."""
    return {key: handler.refs for key, handler in served.items() if handler.takes}


# ── routes in the source that no app serves ──────────────────────────────


def _route_paths(fn: ast.AST) -> list[tuple[str, str]]:
    out = []
    for dec in getattr(fn, "decorator_list", []):
        if (
            isinstance(dec, ast.Call)
            and isinstance(dec.func, ast.Attribute)
            and dec.func.attr in _ROUTE_METHODS
            and dec.args
            and isinstance(dec.args[0], ast.Constant)
            and isinstance(dec.args[0].value, str)
        ):
            out.append((dec.func.attr.upper(), dec.args[0].value))
    return out


def unserved_chat_routes(sources: dict[str, str], served_at: set[tuple[str, int]]) -> list[str]:
    """``"METHOD path file"`` for each route in *sources* that takes a chat
    and whose handler (its file and first line) is none of *served_at*."""
    out: list[str] = []
    for rel, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            paths = _route_paths(fn)
            if not paths or not _takes(fn, [p for _, p in paths]):
                continue
            if (rel, _first_line(fn)) in served_at:
                continue
            out.extend(f"{method} {path} {rel}" for method, path in paths)
    return sorted(out)


# ── the policy ───────────────────────────────────────────────────────────


def policy_violations(
    found: dict[tuple[str, str, str], frozenset[str]],
    policy: dict[tuple[str, str, str], tuple[str, str]],
) -> list[str]:
    problems: list[str] = []
    for key, refs in sorted(found.items()):
        where = " ".join(key)
        if key not in policy:
            problems.append(f"undeclared: {where}")
            continue
        rule, reason = policy[key]
        for part in rule.split("+"):
            if part in CHECKS:
                if not refs & CHECKS[part]:
                    problems.append(f"declared {rule} but {_MISSING[part]}: {where}")
            elif part in REASONED:
                if len(reason) < 40:
                    problems.append(f"'{part}' needs the reviewed reason: {where}")
            else:
                problems.append(f"unknown rule {rule!r}: {where}")
    for key in sorted(set(policy) - set(found)):
        problems.append(f"stale entry (route gone or no longer takes a thread): {' '.join(key)}")
    return problems


def unserved_problems(unserved: list[str], declared: dict[str, str]) -> list[str]:
    problems = [f"defined but served by no app: {route}" for route in unserved
                if len(declared.get(route, "")) < 40]
    problems += [f"stale NOT_SERVED entry: {route}" for route in sorted(set(declared) - set(unserved))]
    return problems


def _product_sources() -> dict[str, str]:
    files = subprocess.run(
        ["git", "ls-files", "kazma-ui/*.py", "kazma-gateway/*.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    return {
        rel: (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        for rel in files
        if "_tests" not in rel and "/tests/" not in rel and (REPO_ROOT / rel).is_file()
    }


# ── the gate ─────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def served() -> tuple[dict[tuple[str, str, str], Handler], list[str]]:
    import kazma_ui
    from kazma_ui.app import create_app

    # A handler is matched to its source by its first line: the app must be
    # this checkout's (a worktree run needs PYTHONPATH on its own packages).
    imported = Path(kazma_ui.__file__).resolve()
    assert imported.is_relative_to(REPO_ROOT), f"kazma_ui was imported from {imported}, not {REPO_ROOT}"
    return served_handlers(create_app())


def test_every_chat_route_declares_and_follows_its_policy(served) -> None:
    handlers, unread = served
    problems = [f"handler not readable: {route}" for route in unread]
    problems += policy_violations(chat_routes(handlers), POLICY)
    served_at = {handler.where for handler in handlers.values()}
    problems += unserved_problems(unserved_chat_routes(_product_sources(), served_at), NOT_SERVED)
    assert not problems, (
        "A route that takes a chat, a thread or a session must say whose it may "
        "touch (see this module's docstring), and do it.\n  " + "\n  ".join(problems)
    )


def test_the_walk_reads_the_app_it_is_given(served) -> None:
    """The walk is of the real table: the routes the docstring names are in
    it, at the paths they are served at, a body model's field included."""
    found = chat_routes(served[0])
    for key in (
        ("POST", "/api/research/sessions/{session_id}/cancel", RESEARCH),
        ("POST", "/api/account/sessions/{session_id}/end", SIGN_IN),
        ("POST", "/api/chat/sessions/{session_id}/pin", SSE),
        ("POST", "/api/voice/livekit/token", "kazma-ui/kazma_ui/routes_voice.py"),
    ):
        assert key in found, key


# ── the negative control (§28) ───────────────────────────────────────────

_PLANTED = '''
from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()


class Body(BaseModel):
    session_id: str = ""


@router.get("/api/research/sessions/{session_id}/peek")
def peek(session_id: str):
    return get_session(session_id)


@router.get("/api/research/sessions/{session_id}/seen")
def seen(session_id: str):
    from kazma_core.tools.research_session import session_here as get_session
    return get_session(session_id)


@router.post("/api/new/thing")
def new_thing(body: Body):
    return {"ok": True}


@router.post("/api/chat/sessions/{session_id}/pin")
def pin(session_id: str):
    return store.set_pinned(session_id, True)


@router.post("/api/chat/sessions/{session_id}/unpin")
def unpin(session_id: str):
    if (refused := refused_chat(session_id)) is not None:
        return refused
    return store.set_pinned(session_id, False)


@router.post("/api/account/sessions/{session_id}/end")
def end(session_id: str):
    return end_any_session(session_id)


@router.get("/api/chat/sessions/{session_id}/peek")
def short_reason(session_id: str):
    return {}


def unmounted() -> APIRouter:
    hidden = APIRouter()

    @hidden.get("/api/hidden/{thread_id}")
    def hidden_route(thread_id: str):
        return {}

    return hidden
'''


def test_policy_gate_catches_an_unchecked_chat_route(tmp_path) -> None:
    """Negative control (§28): a planted app with the unchecked shapes -- a
    research read through the unchecked store, a chat pin with no owner
    check, a sign-in session ended without the account's match, a route that
    takes a session id only in its body model, a reason too short to be a
    review, a stale entry, and a route the source defines but no app serves.
    The checked siblings pass."""
    from fastapi import FastAPI

    source = tmp_path / "planted_routes.py"
    source.write_text(_PLANTED, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("planted_routes", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["planted_routes"] = module
    try:
        spec.loader.exec_module(module)
        app = FastAPI()
        app.include_router(module.router)
        handlers, unread = served_handlers(app)
    finally:
        sys.modules.pop("planted_routes", None)
    rel = "planted_routes.py"
    policy = {
        ("GET", "/api/research/sessions/{session_id}/peek", rel): ("research", ""),
        ("GET", "/api/research/sessions/{session_id}/seen", rel): ("research", ""),
        ("POST", "/api/chat/sessions/{session_id}/pin", rel): ("owner", ""),
        ("POST", "/api/chat/sessions/{session_id}/unpin", rel): ("owner", ""),
        ("POST", "/api/account/sessions/{session_id}/end", rel): ("sign_in", ""),
        ("GET", "/api/chat/sessions/{session_id}/peek", rel): ("session", "it is fine"),
        ("GET", "/api/removed", rel): ("owner", ""),
    }
    assert unread == []
    assert policy_violations(chat_routes(handlers), policy) == [
        "'session' needs the reviewed reason: GET /api/chat/sessions/{session_id}/peek planted_routes.py",
        "declared research but never asks whose research session it is: "
        "GET /api/research/sessions/{session_id}/peek planted_routes.py",
        "declared sign_in but never asks whose sign-in session it is: "
        "POST /api/account/sessions/{session_id}/end planted_routes.py",
        "declared owner but never checks ownership: POST /api/chat/sessions/{session_id}/pin planted_routes.py",
        "undeclared: POST /api/new/thing planted_routes.py",
        "stale entry (route gone or no longer takes a thread): GET /api/removed planted_routes.py",
    ]
    served_at = {handler.where for handler in handlers.values()}
    unserved = unserved_chat_routes({rel: _PLANTED}, served_at)
    assert unserved == ["GET /api/hidden/{thread_id} planted_routes.py"]
    assert unserved_problems(unserved, {}) == [
        "defined but served by no app: GET /api/hidden/{thread_id} planted_routes.py"]
    assert unserved_problems(unserved, {unserved[0]: "mounted only with a switch this test leaves off"}) == []
