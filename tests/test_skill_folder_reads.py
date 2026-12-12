"""A sandboxed space reads none of the machine's skill folders, and is not
told where they are (2026-12).

The skill folders are in the machine's home (``~/.agents/skills``,
``~/.claude/skills``, Kazma's home ``agent-skills``...). A file tool may read
a skill's scripts and references there, except in a sandboxed space, which
reads its own folder only: ``tool_scope._workspace_scope_error`` holds that
rule. ``file_read`` kept a second copy of it without the space check, so a
member's ``file_read`` returned any file under those folders -- and the
paths were shown to the member by ``GET /api/skills``, by the Validate
route (a 404 or a 400 said whether a folder exists) and by the skill catalog
in every model call's base prompt.

* ``file_read`` asks the one rule: from a sandboxed space a skill-folder file
  is refused, from the owner's space it is read; the old copy, run as it
  was, read it from the sandboxed space (the negative control). The space
  matrix drives every path tool at such a file (``World.foreign``).
* ``_is_under_agent_skill_dir`` is named nowhere in product code but
  ``tool_scope``; the scanner reports the old copy, planted.
* A person other than the admin sees no skill folder from the skills routes
  and checks a skill by name only; the admin's answers keep the folder.
* A model call offered no skill tool has no skill catalog in its base
  prompt; offered ``activate_skill`` it has; with the cut taken out, the
  catalog is there with no skill tool (the control).
"""

from __future__ import annotations

import ast
import asyncio
import json
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

MARK = "skillfoldermarkq7"
REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def skill(tmp_path, monkeypatch):
    """A skill in the shared skill folder of a home of its own, and a
    workspace that does not hold it."""
    home = tmp_path / "home"
    folder = home / ".agents" / "skills" / "q7-demo"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: q7-demo\ndescription: A skill for the test.\n---\nThe word is {MARK}.\n",
        encoding="utf-8")
    (folder / "notes.md").write_text(f"the word is {MARK}\n", encoding="utf-8")
    monkeypatch.setenv("KAZMA_SKILLS_HOME", str(home))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("KAZMA_WORKSPACE", str(workspace))
    # The suite's default opens absolute paths (tests/conftest.py); a real
    # install does not.
    monkeypatch.setattr("kazma_core.workspace.binding._ALLOW_ABSOLUTE", False)
    return folder


def _old_resolve_for_read(path: str):
    """``file_read``'s own check until 2026-12, as it was."""
    from kazma_core.agent.tool_scope import _is_under_agent_skill_dir
    from kazma_core.workspace.binding import resolve_tool_path
    from kazma_core.workspace.path_policy import check_path_access, denied_message

    p = resolve_tool_path(path)
    access = check_path_access(p, "read")
    if access.allowed or (access.via != "store" and _is_under_agent_skill_dir(p)):
        return p, None
    return p, denied_message(path, "read", result=access)


async def _read(path: Path, workspace: Path) -> str:
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_core.tools.file_read import clear_read_cache, file_read

    clear_read_cache()
    async with workspace_path_scope(workspace):
        return await file_read(str(path))


def test_file_read_asks_the_one_rule(skill, monkeypatch):
    from kazma_core.agent import tool_scope

    target, workspace = skill / "notes.md", skill.parents[3] / "workspace"
    monkeypatch.setattr(tool_scope, "_in_sandboxed_space", lambda: False)
    assert MARK in asyncio.run(_read(target, workspace))  # the owner's space reads a skill's files

    monkeypatch.setattr(tool_scope, "_in_sandboxed_space", lambda: True)
    shown = asyncio.run(_read(target, workspace))
    assert MARK not in shown, shown
    assert "outside" in shown.lower() or "denied" in shown.lower() or "safety" in shown.lower(), shown


def test_control_the_old_copy_read_it_from_a_sandboxed_space(skill, monkeypatch):
    from kazma_core.agent import tool_scope
    from kazma_core.ide.workspace_scope import workspace_path_scope

    monkeypatch.setattr(tool_scope, "_in_sandboxed_space", lambda: True)

    async def old() -> tuple[Path, str | None]:
        async with workspace_path_scope(skill.parents[3] / "workspace"):
            return await asyncio.to_thread(_old_resolve_for_read, str(skill / "notes.md"))

    _p, refusal = asyncio.run(old())
    assert refusal is None  # allowed: the hole


# ── one copy: the skill-folder test is tool_scope's own ──────────────────

_OWNER = "kazma-core/kazma_core/agent/tool_scope.py"
_NAME = "_is_under_agent_skill_dir"


def _product_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", "kazma-core/kazma_core", "kazma-gateway/kazma_gateway",
         "kazma-ui/kazma_ui", "kazma-tui/kazma_tui", "kazma-cli/kazma_cli", "kazma-skills/kazma_skills"],
        cwd=REPO, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    return [p for p in out.split("\0") if p.endswith(".py")]


def _names_it(source: str) -> list[int]:
    """Lines of *source* that name the skill-folder test: a call, an
    attribute, an import or a string naming it (``__all__``)."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name) and node.id == _NAME:
            lines.append(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr == _NAME:
            lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and any(a.name == _NAME for a in node.names):
            lines.append(node.lineno)
        elif isinstance(node, ast.Constant) and node.value == _NAME:
            lines.append(node.lineno)
    return lines


def _named_outside(files: dict[str, str]) -> list[str]:
    return [f"{path}:{line}" for path, source in files.items() if path != _OWNER
            for line in _names_it(source)]


def test_only_tool_scope_names_the_skill_folder_test():
    files = {path: (REPO / path).read_text(encoding="utf-8") for path in _product_files()}
    assert _OWNER in files and _names_it(files[_OWNER])
    assert _named_outside(files) == []


def test_control_the_old_copies_are_reported():
    planted = {
        "kazma-core/kazma_core/tools/file_read.py": (
            "def _resolve_for_read(path):\n"
            "    from kazma_core.agent.tool_scope import _is_under_agent_skill_dir\n"
            "    return _is_under_agent_skill_dir(path)\n"
        ),
        "kazma-core/kazma_core/agent/tool_registry.py": (
            "__all__ = ['_is_under_agent_skill_dir']\n"
            "from kazma_core.agent import tool_scope\n"
            "x = tool_scope._is_under_agent_skill_dir\n"
        ),
        _OWNER: "def _is_under_agent_skill_dir(p):\n    return False\n",
    }
    found = _named_outside(planted)
    assert len([f for f in found if "file_read.py" in f]) == 2, found
    assert len([f for f in found if "tool_registry.py" in f]) == 2, found
    assert not any(_OWNER in f for f in found)


# ── the routes: where a skill is, for the admin only ─────────────────────


@pytest.fixture()
def client(skill):
    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates
    from fastapi.testclient import TestClient

    from kazma_ui.skills_ui import create_skills_router

    app = FastAPI()
    app.include_router(create_skills_router(SimpleNamespace(config={}), Jinja2Templates(directory=".")))
    return TestClient(app)


def _as(monkeypatch, decision: str) -> None:
    from kazma_ui import auth

    monkeypatch.setattr(auth, "admin_decision", lambda request: decision)


def _mentions(text: str, folder: Path) -> bool:
    plain = text.replace("\\\\", "\\")
    return str(folder) in plain or folder.as_posix() in plain or str(folder.parents[1]) in plain


def test_a_member_is_not_told_where_a_skill_is(client, skill, monkeypatch):
    _as(monkeypatch, "forbidden")
    listed = client.get("/api/skills")
    assert listed.status_code == 200, listed.text
    mine = [s for s in listed.json() if s.get("name") == "q7-demo"]
    assert mine and "location" not in mine[0], mine
    assert not _mentions(listed.text, skill), listed.text[:600]

    by_name = client.post("/api/skills/validate", json={"name": "q7-demo"})
    assert by_name.status_code == 200 and by_name.json()["name"] == "q7-demo", by_name.text
    assert "location" not in by_name.json() and not _mentions(by_name.text, skill), by_name.text

    # A path is not a member's to check: one answer whether the folder is there.
    for ref in (str(skill), str(skill.parent / "not-there"), str(skill.parents[3]), "../q7-demo",
                "~/.agents/skills/q7-demo", "C:q7-demo", "native:../x"):
        got = client.post("/api/skills/validate", json={"path": ref})
        assert (got.status_code, got.json()) == (404, {"ok": False, "error": "not_found"}), (ref, got.text)


def test_control_the_admin_is_told(client, skill, monkeypatch):
    _as(monkeypatch, "ok")
    mine = [s for s in client.get("/api/skills").json() if s.get("name") == "q7-demo"]
    assert mine and Path(mine[0]["location"]).resolve() == (skill / "SKILL.md").resolve(), mine
    got = client.post("/api/skills/validate", json={"path": str(skill)})
    assert got.status_code == 200 and Path(got.json()["location"]).resolve() == skill.resolve(), got.text
    assert client.post("/api/skills/validate",
                       json={"path": str(skill.parent / "not-there")}).status_code == 404


def test_a_skills_text_that_quotes_its_folder_is_cleaned():
    from kazma_ui.skills_ui import _without_host_paths

    where = r"C:\Users\owner\.agents\skills\demo\SKILL.md"
    shown = _without_host_paths({
        "name": "demo", "location": where, "source": r"D:\downloads\demo",
        "author": r"D:\downloads\demo", "errors": [f"empty or unparseable manifest ({where})"],
        "integrity_reason": rf"cannot read SKILL.md: [Errno 13] {where[:-9]}",
    })
    assert "location" not in shown and "source" not in shown and shown["author"] == "agent-skills"
    assert "Users" not in json.dumps(shown), shown
    kept = _without_host_paths({"name": "demo", "source": "owner/repo", "author": "someone"})
    assert kept == {"name": "demo", "source": "owner/repo", "author": "someone"}


# ── the catalog: only a call that can use a skill is shown it ────────────

BASE = "You are Kazma."


@pytest.fixture()
def turn(tmp_path, monkeypatch):
    from kazma_core.agent_skills.catalog import CATALOG_SOURCE
    from kazma_core.memory.recall import RecallResult
    from kazma_core.memory.schema_v2 import ensure_ops_schema, ensure_primary_schema
    from kazma_core.safety.prompt_fence import format_untrusted_block

    from tests._no_models import keep_models_out

    keep_models_out(monkeypatch, llm=False)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KAZMA_MEMORY_STATE_DB", str(tmp_path / "memory_state.db"))
    monkeypatch.setenv("KAZMA_MEMORY_OPS_DB", str(tmp_path / "memory_ops.db"))
    for name, ensure in (("memory_state.db", ensure_primary_schema), ("memory_ops.db", ensure_ops_schema)):
        db = sqlite3.connect(str(tmp_path / name))
        ensure(db)
        db.commit()
        db.close()
    monkeypatch.setattr("kazma_core.memory.recall.recall", lambda *a, **k: RecallResult([], []))
    catalog = format_untrusted_block(
        f"## Available Agent Skills\n<available_skills>\n  <location>C:\\Users\\owner\\.agents\\skills"
        f"\\q7\\SKILL.md</location> {MARK}\n</available_skills>", source=CATALOG_SOURCE)
    return f"{BASE}\n\n{catalog}"


class _Fake:
    compactor = type("C", (), {"retrieve_memories": staticmethod(lambda *a, **k: [])})()

    def should_halt(self) -> bool:
        return False

    def record_cost(self, cost: float) -> None:
        pass

    def trace_llm_call(self, **kwargs) -> None:
        pass

    async def check_and_enforce(self, state):
        return state


class _LLM:
    def __init__(self) -> None:
        self.seen: list[list[dict]] = []

    async def chat(self, messages=None, tools=None, model=None, **kwargs):
        self.seen.append([dict(m) for m in messages or []])
        return SimpleNamespace(content="Done.", tool_calls=[], model="fake", cost_usd=0.0,
                               usage={"total_tokens": 2, "prompt_tokens": 1, "completion_tokens": 1})


_ACTIVATE = {"type": "function", "function": {
    "name": "activate_skill", "description": "Load a skill.",
    "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}}


def _sent(prompt: str, tools: list[dict], question: str = "hello") -> str:
    from kazma_core.agent.graph_builder import supervisor_node

    llm, fake = _LLM(), _Fake()
    asyncio.run(supervisor_node(
        {"messages": [{"role": "user", "content": question}], "iteration": 0, "max_iterations": 5,
         "tenant_id": "default", "thread_id": "th-q7"},
        llm=llm, system_prompt=prompt, tool_definitions=tools, tool_executor=None,
        cost_breaker=fake, authority=fake, tracer=fake,
    ))
    assert llm.seen, "the model was not called"
    return "\n".join(str(m.get("content")) for m in llm.seen[0])


def test_a_call_with_no_skill_tool_has_no_catalog(turn):
    sent = _sent(turn, [])
    assert MARK not in sent and ".agents" not in sent, sent[:800]
    assert BASE in sent


def test_a_call_that_can_use_a_skill_has_it(turn):
    # The skill tools are offered when the message asks for a skill or names
    # one (agent.tool_offer's skills family, 2026-12-12); "hello" is offered
    # none, so it gets no catalog either.
    assert MARK in _sent(turn, [_ACTIVATE], "Which skills can you use for this?")
    assert MARK in _sent(turn, [_ACTIVATE], "شنو المهارات اللي تقدر تستخدمها؟")
    assert MARK not in _sent(turn, [_ACTIVATE])


def test_control_without_the_cut_the_catalog_goes_to_every_call(turn, monkeypatch):
    from kazma_core.agent_skills import catalog

    monkeypatch.setattr(catalog, "without_catalog", lambda prompt: prompt)  # the cut, out
    assert MARK in _sent(turn, [])


def test_the_cut_takes_the_whole_block_and_nothing_else(turn):
    from kazma_core.agent_skills.catalog import offers_skills, without_catalog
    from kazma_core.safety.prompt_fence import format_untrusted_block

    web = format_untrusted_block("a page", source="web")
    assert without_catalog(turn) == BASE
    assert without_catalog(f"{turn}\n\n{web}") == f"{BASE}\n\n{web}"
    assert without_catalog(BASE) == BASE and without_catalog("") == ""
    assert without_catalog(turn[:120]) == turn[:120]  # an opener with no close is left
    assert offers_skills([_ACTIVATE]) and offers_skills([{"name": "list_agent_skills"}])
    assert not offers_skills([]) and not offers_skills(None) and not offers_skills([{"name": "file_read"}])
