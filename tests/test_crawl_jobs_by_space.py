"""Every reader of the crawl journal names whose jobs it reads (2026-12).

The journal (``web_acquire.crawl_jobs``) holds every space's Knowledge
crawls and research jobs: each job's seed, its pages and their outcomes, and
its policy with the working folder. Only the research acquisition route
filtered it, by a rule of its own (``research_panel.routes``). The
readiness route (``GET /api/research/ready``) listed every space's jobs, and
the ``research_readiness`` tool read any job by its id: a member's agent
read the owner's seed, every page and the owner's folder.

The rule is the core's now: ``crawl_jobs.jobs_here()`` is the set of job ids
the bound space may see, and every reader outside ``crawl_jobs.py`` --
``inspect_jobs``, ``projection``, ``research_readiness``, ``cached_status``
-- passes the caller's set (``within=``), or is declared below as reading
every job, with why. A job outside the set is one that does not exist.

The gate reads the git-listed source of the six packages (each reader by
its import, its alias, or handed on to a helper such as ``call`` or
``asyncio.to_thread``). Negative controls: the readiness tool as it was,
a reader handed on without a set, and ``within=None`` written out. The
behaviour, with a real member: the owner starts a crawl; the member calls
the two routes and the tool, and no answer holds the owner's job id or
seed. Its control: the rule taken out, the tool shows the owner's seed.
"""

from __future__ import annotations

import ast
import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest
from kazma_core.security import platform_rbac
from kazma_core.security.web_sessions import SESSION_COOKIE, create_session
from kazma_core.spaces import scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID, OWNER_SPACE_ID
from kazma_ui import space_binding

from tests._secured_app import SECRET, call, secured_app
from tests._space_matrix import Matrix

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-tui", "kazma-cli", "kazma-skills")

#: The modules that read the journal, and the readers each defines.
READERS: dict[str, tuple[str, ...]] = {
    "kazma_core.web_acquire.crawl_jobs": ("inspect_jobs", "projection"),
    "kazma_core.tools.research_readiness": ("research_readiness",),
    "kazma_core.web_acquire.operations": ("cached_status",),
}

#: The journal itself: its own reads are what the rule is made of.
HOME = "kazma-core/kazma_core/web_acquire/crawl_jobs.py"

#: ``file:function`` -> why it reads every job: the install's own work, or a
#: job its caller found in its space before it asks.
READS_EVERY_JOB: dict[str, str] = {
    "kazma-cli/kazma_cli/acquisition.py:run": (
        "`kazma acquisition status`, the operator's own command on the machine: the install's journal"),
    "kazma-tui/kazma_tui/acquisition_status.py:_read_status": (
        "the terminal dashboard of the operator at the machine: the install's journal"),
    "kazma-ui/kazma_ui/health.py:_check_research_stack": (
        "/health/details, the admin's (an install route): the research stack's own health"),
    "kazma-ui/kazma_ui/kb_api.py:resume_interrupted_crawls": (
        "the start-up sweep that resumes every space's interrupted crawls, each as its own starter"),
    "kazma-core/kazma_core/web_acquire/canary.py:run_canary": (
        "the install's daily crawl check of its own private library"),
    "kazma-core/kazma_core/web_acquire/research_pipeline_job.py:pipeline_job": (
        "the job of the research run being resumed, by that run's own identity"),
    "kazma-core/kazma_core/web_acquire/research_pipeline_job.py:completed_summary": (
        "the job of the research run that just finished, by its own identity"),
    "kazma-core/kazma_core/tools/research_session.py:_job_resumable": (
        "the durable job a research session of the caller's own names (its durable_job_id), as it ends"),
    "kazma-core/kazma_core/stores/knowledge_ingest.py:_crawl_scope_for": (
        "a resume's own job, which the resume route found in the caller's space first (kb_api.resume_job)"),
    "kazma-core/kazma_core/agent/child_run_tool.py:note_crawl_ended": (
        "the crawl a Knowledge crawl task just ran, told by that task; the note goes to the job's own space"),
    "kazma-gateway/kazma_gateway/agent_handler/commands.py:_kb_crawl_outcome": (
        "the outcome of the crawl the same admin command started a moment before"),
}


# ── the scan ────────────────────────────────────────────────────────────


def _bindings(tree: ast.AST) -> tuple[dict[str, str], dict[str, str]]:
    """``(local name -> module)`` of the readers a module imports, and of the
    reader modules it imports whole (``from kazma_core.web_acquire import
    crawl_jobs``), aliases followed."""
    functions: dict[str, str] = {}
    modules: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                local = alias.asname or alias.name
                if node.module in READERS and alias.name in READERS[node.module]:
                    functions[local] = node.module
                elif f"{node.module}.{alias.name}" in READERS:
                    modules[local] = f"{node.module}.{alias.name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in READERS and alias.asname:
                    modules[alias.asname] = alias.name
    return functions, modules


def _names_its_jobs(use: ast.Call) -> bool:
    """A call that passes ``within=`` with a value that is not ``None``."""
    return any(kw.arg == "within" and not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
               for kw in use.keywords)


def readers_without_a_set(source: str) -> list[tuple[int, str]]:
    """``(line, enclosing function)`` of every reader used without a job set:
    called, or handed to a helper call, with no ``within=`` (or ``None``)."""
    tree = ast.parse(source)
    functions, modules = _bindings(tree)
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        is_reader = (
            (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in functions)
            or (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id in modules and node.attr in READERS[modules[node.value.id]])
        )
        if not is_reader:
            continue
        use = parents.get(node)
        if isinstance(use, ast.Call) and (use.func is node or node in use.args) and _names_its_jobs(use):
            continue
        owner = use
        while owner is not None and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = parents.get(owner)
        found.append((node.lineno, owner.name if owner is not None else "<module>"))
    return found


def _product_files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "--", *(f"{p}/*.py" for p in PACKAGES)],
                            cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [path for path in listed if path != HOME]


def every_reader_without_a_set() -> dict[str, list[int]]:
    """``file:function -> lines`` over the product's source."""
    out: dict[str, list[int]] = {}
    for rel in _product_files():
        text = (ROOT / rel).read_text(encoding="utf-8")
        if not any(name in text for names in READERS.values() for name in names):
            continue
        for line, function in readers_without_a_set(text):
            out.setdefault(f"{rel}:{function}", []).append(line)
    return out


def test_every_reader_of_the_journal_names_whose_jobs_it_reads() -> None:
    undeclared = sorted(f"{key} (line {lines[0]})" for key, lines in every_reader_without_a_set().items()
                        if key not in READS_EVERY_JOB)
    assert not undeclared, (
        "A reader of the crawl journal names no job set: pass within=crawl_jobs.jobs_here() "
        "(the bound space's jobs), or declare it in READS_EVERY_JOB with why it reads every job:\n  "
        + "\n  ".join(undeclared))


def test_every_declared_reader_still_reads_every_job() -> None:
    found = every_reader_without_a_set()
    stale = sorted(key for key in READS_EVERY_JOB if key not in found)
    assert not stale, f"declared, but it passes a job set now or is gone: {stale}"
    assert all(len(why.split()) >= 4 for why in READS_EVERY_JOB.values())


# ── negative controls ───────────────────────────────────────────────────


def test_control_the_readiness_report_as_it_was_is_found() -> None:
    before = (
        "def _research_readiness(*, probe_search, job_id):\n"
        "    from kazma_core.web_acquire.crawl_jobs import inspect_jobs, projection\n"
        "    durable_jobs = projection(job_id) if job_id else inspect_jobs()\n"
    )
    assert readers_without_a_set(before) == [(3, "_research_readiness"), (3, "_research_readiness")]
    after = before.replace("projection(job_id)", "projection(job_id, within=within)").replace(
        "inspect_jobs()", "inspect_jobs(within=within)")
    assert readers_without_a_set(after) == []


def test_control_a_reader_handed_on_or_given_none_is_found() -> None:
    handed = (
        "async def status(job_id):\n"
        "    from kazma_core.web_acquire import crawl_jobs\n"
        "    return await crawl_jobs.call(crawl_jobs.inspect_jobs, job_id)\n"
    )
    assert readers_without_a_set(handed) == [(3, "status")]
    assert readers_without_a_set(handed.replace("job_id)\n", "job_id, within=None)\n")) == [(3, "status")]
    assert readers_without_a_set(handed.replace("job_id)\n", "job_id, within=mine)\n")) == []


def test_control_an_alias_is_followed() -> None:
    aliased = (
        "import asyncio\n"
        "async def tool(job_id):\n"
        "    from kazma_core.tools.research_readiness import research_readiness as _ready\n"
        "    return await asyncio.to_thread(_ready, probe_search=False, job_id=job_id)\n"
    )
    assert readers_without_a_set(aliased) == [(4, "tool")]


# ── the behaviour, with a real member ──────────────────────────────────


async def _research_job(seed: str, folder: Path) -> str:
    from kazma_core.web_acquire.research_crawl import research_job

    options = dict(max_pages=1, max_depth=0, same_domain_only=True, path_prefix="", delay_ms=0,
                   save=True, respect_robots=True)
    async with research_job(seed, folder, options) as owned:
        job_id = owned.job.job_id
        await owned.finish(partial=False)
    return str(job_id)


@pytest.fixture
def world(monkeypatch, tmp_path) -> Any:
    """The built app, Spaces enforced, a member A; the owner's crawl and A's."""
    monkeypatch.delenv("KAZMA_PRODUCTION", raising=False)
    monkeypatch.setattr(platform_rbac, "multi_user_enabled", lambda: False)
    app = secured_app(monkeypatch)
    monkeypatch.setattr(scope, "_enforced", True)
    with Matrix() as matrix:
        mark = matrix.plant("crawl")
        with scope.bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID):
            owner_seed = f"https://example.org/{mark.b}"
            owner_job = asyncio.run(_research_job(owner_seed, tmp_path / "owner"))
        with matrix.as_a():
            member_job = asyncio.run(_research_job(f"https://example.org/{mark.a}", tmp_path / "a"))
        person = matrix.principal_a
        sid = create_session(role="operator", actor="login", username=person["username"],
                             user_id=person["user_id"])
        yield {"app": app, "matrix": matrix, "owner_job": owner_job, "owner_seed": owner_seed,
               "member_job": member_job, "member_seed_mark": mark.a,
               "member": {"cookie": f"{SESSION_COOKIE}={sid}", space_binding.SPACE_HEADER: Matrix.SPACE_A,
                          "content-type": "application/json"}}


def _tool_as(bound: Any, **kwargs: Any) -> str:
    from tests._chat_space_cases import _registry

    tool = _registry().get_tool("research_readiness")

    async def asked() -> str:
        with bound:
            return str(await tool.func(**kwargs))

    return asyncio.run(asked())


def _tool_as_a(matrix: Matrix, **kwargs: Any) -> str:
    return _tool_as(matrix.as_a(), **kwargs)


def _owner_shows_in(w: dict[str, Any], text: str) -> bool:
    return w["owner_job"] in text or w["owner_seed"] in text


def test_the_member_sees_none_of_the_owner_s_crawl(world) -> None:
    w = world
    app, member = w["app"], w["member"]
    ready = call(app, "GET", "/api/research/ready", headers=member)
    credits = call(app, "POST", "/api/research/acquisition/credits", body=b"{}", headers=member)
    assert ready.status == 403 and credits.status == 403, (ready.status, credits.status)
    listed = call(app, "GET", "/api/research/acquisition", headers=member)
    assert listed.status == 200 and w["member_job"] in listed.body.decode(), listed.body[:300]
    # Another space's id answers as an unknown one.
    theirs = call(app, "GET", "/api/research/acquisition", query=f"job_id={w['owner_job']}".encode(),
                  headers=member)
    unknown = call(app, "GET", "/api/research/acquisition", query=b"job_id=" + b"f" * 32, headers=member)
    # The same answer (its error reference aside: one per answer).
    assert theirs.status == unknown.status == 503
    assert theirs.json()["error"].split(" (ref")[0] == unknown.json()["error"].split(" (ref")[0]
    for answer in (ready, credits, listed, theirs):
        assert not _owner_shows_in(w, answer.body.decode()), answer.body[:300]
    # The tool, as the member's agent asks it.
    tool_list = _tool_as_a(w["matrix"])
    tool_theirs = _tool_as_a(w["matrix"], job_id=w["owner_job"])
    tool_unknown = _tool_as_a(w["matrix"], job_id="f" * 32)
    assert w["member_job"] in tool_list
    assert tool_theirs == tool_unknown and "not found" in tool_theirs, tool_theirs[:300]
    for text in (tool_list, tool_theirs):
        assert not _owner_shows_in(w, text), text[:300]
    assert w["member_seed_mark"] in _tool_as_a(w["matrix"], job_id=w["member_job"]), "control: their own"


def test_the_admin_s_readiness_lists_their_own_space_s_jobs(world) -> None:
    w = world
    ready = call(w["app"], "GET", "/api/research/ready",
                 headers={"x-kazma-secret": SECRET, space_binding.SPACE_HEADER: OWNER_SPACE_ID})
    shown = ready.body.decode()
    assert ready.status == 200 and w["owner_job"] in shown, shown[:300]
    assert w["member_job"] not in shown, "another space's job in the admin's own report"


@pytest.fixture
def balance_asked(monkeypatch) -> list[str]:
    """Firecrawl's balance refresh, stubbed: what asked it."""
    from kazma_core.web_acquire import credits

    asked: list[str] = []

    async def refresh() -> list[Any]:
        asked.append("firecrawl")
        return []

    monkeypatch.setattr(credits, "refresh_firecrawl_balance", refresh)
    return asked


def test_a_member_s_agent_asks_no_balance_with_the_install_s_key(world, balance_asked) -> None:
    """The tool's ``refresh_credits`` asks Firecrawl with the install's key,
    as the two credit routes do: the admin's once Spaces is enforced."""
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect

    with pytest.raises(RefusedBeforeEffect):
        _tool_as_a(world["matrix"], refresh_credits=True)
    assert balance_asked == []
    _tool_as(scope.bind_scope(OWNER_SPACE_ID, OWNER_ACCOUNT_ID), refresh_credits=True)
    assert balance_asked == ["firecrawl"], "the admin's own agent asks it"


def test_control_without_the_check_the_member_s_agent_asks_it(world, balance_asked, monkeypatch) -> None:
    from kazma_core.agent.tool_builtins import research

    monkeypatch.setattr(research, "_install_keys_here", lambda: True)
    _tool_as_a(world["matrix"], refresh_credits=True)
    assert balance_asked == ["firecrawl"]


def test_control_without_the_rule_the_member_reads_the_owner_s_seed(world, monkeypatch) -> None:
    from kazma_core.web_acquire import crawl_jobs

    monkeypatch.setattr(crawl_jobs, "jobs_here", lambda: None)
    assert world["owner_seed"] in _tool_as_a(world["matrix"], job_id=world["owner_job"])
