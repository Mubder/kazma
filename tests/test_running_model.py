"""A turn asked "which model are you" names the model it runs on.

Live 2026-12-02 (21:21 UTC, ``kazma.log``): a web chat set to the local
``ollama:SparkLLM/Spark-X2.6-4B`` asked "And what model you are using?".
Every reply's footer named SparkLLM; the turn called ``context_info``, which
read the registry's active profile -- the install's default, deepseek-flash
on deepseek -- and the answer said "I'm running on deepseek-flash".

Every reader now asks ``kazma_core.runtime.running_model``: the model that
answered the turn's latest call (the tool worker binds the state's
``last_model``), else the turn's pin, else the chat's own ``/model``, else
the work's default -- with the install's default named beside it.

1. Behaviour: a chat on X, an install on Y. The real tool worker runs the
   real ``context_info``; ``config_read`` answers its model names; the chat
   apps' ``/context``, ``/config show`` and ``/config model`` answer. Each
   names X, says Y is the install's default, and the install stays on Y.
   The old reader (the active profile) is the negative control.
2. The gate: every read of the install's model (``get_active_profile()``,
   ``.active_model`` / ``.active_provider``, the ``registry.active_*`` and
   ``llm.*`` keys) in the code a turn's tools, chat commands, base prompt
   and notes are built from -- the folders below, and the module of every
   tool the real registry holds -- goes through the resolver or is declared
   here with why. A planted tool that reads the active profile, and a
   declaration with no reader, are the controls (AGENTS.md section 28).
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]

CHAT_MODEL = "SparkLLM/Spark-X2.6-4B"
CHAT_REF = f"ollama:{CHAT_MODEL}"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_REF = f"deepseek:{DEFAULT_MODEL}"


@pytest.fixture
def registry(tmp_path, monkeypatch):
    """A real registry: deepseek (the install's default) and a local Ollama
    that lists the chat's model."""
    from kazma_core.config_store import ConfigStore, set_config_store
    from kazma_core.model_registry import ModelRegistry

    store = ConfigStore(db_path=str(tmp_path / "settings.db"))
    set_config_store(store)
    reg = ModelRegistry(store)
    reg.upsert_provider({"name": "deepseek", "base_url": "https://api.deepseek.com/v1",
                         "models": [DEFAULT_MODEL], "enabled": True})
    reg.upsert_provider({"name": "ollama", "base_url": "http://127.0.0.1:11434/v1",
                         "models": [CHAT_MODEL], "enabled": True})
    reg._active_provider, reg._active_model = "deepseek", DEFAULT_MODEL
    monkeypatch.setattr("kazma_core.model_registry._registry", reg)
    # The window is the configured one: no provider is asked for its list.
    monkeypatch.setattr("kazma_core.token_counter.resolve_context_window", lambda *_a, **_k: 64_000)
    yield reg
    store.close()


def _install_stays_on_the_default(reg) -> None:
    profile = reg.get_active_profile()
    assert (profile["provider"], profile["model"]) == ("deepseek", DEFAULT_MODEL)


def _says_the_chat_model(text: str) -> None:
    assert f"Model: {CHAT_MODEL}  Provider: ollama" in text, text
    assert f"Install default: {DEFAULT_MODEL}  Provider: deepseek" in text, text


@pytest.fixture
def pinned():
    """The web chat's pin for the turn (``sse_chat`` pins the picker's model)."""
    from kazma_core.runtime.turn_model import pin_turn_model, reset_turn_model

    token = pin_turn_model(CHAT_REF)
    yield
    reset_turn_model(token)


# ── 1. Behaviour ────────────────────────────────────────────────────────


class _Tracer:
    def __getattr__(self, _name: str) -> Any:
        return lambda *a, **k: None


async def _tool_through_the_worker(name: str, arguments: dict[str, Any]) -> str:
    """The tool's answer as the turn gets it: the real tool worker, after a
    call SparkLLM answered (the state's ``last_model``), the real registry."""
    from kazma_core.agent.graph_builder import tool_worker_node
    from kazma_core.agent.state import initial_supervisor_state
    from kazma_core.agent.tool_registry import LocalToolRegistry

    state = initial_supervisor_state(thread_id="web-chat-1")
    state["last_model"] = CHAT_MODEL
    state["messages"] = [{"role": "user", "content": "And what model you are using?"}]
    state["tool_calls_pending"] = [{"id": "c1", "name": name, "arguments": arguments}]
    result = await tool_worker_node(state, tool_executor=LocalToolRegistry(include_builtins=True),
                                    tracer=_Tracer())
    (reply,) = [m for m in result["messages"] if m.get("role") == "tool"]
    return str(reply.get("content") or "")


@pytest.mark.asyncio
async def test_context_info_names_the_model_the_turn_runs_on(registry, pinned) -> None:
    answer = await _tool_through_the_worker("context_info", {})
    _says_the_chat_model(answer)
    assert f"Model: {DEFAULT_MODEL}" not in answer
    _install_stays_on_the_default(registry)


@pytest.mark.asyncio
async def test_the_model_that_answered_wins_over_the_pin(registry) -> None:
    """No pin at all (a chat app's turn on the default whose call a failover
    answered): the footer's model is the one named."""
    answer = await _tool_through_the_worker("context_info", {})
    _says_the_chat_model(answer)


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "value"), [
    ("model", CHAT_MODEL), ("agent.model", CHAT_MODEL), ("active_model", CHAT_MODEL),
    ("provider", "ollama"), ("agent.provider", "ollama"),
])
async def test_config_read_answers_the_turns_model(registry, pinned, key, value) -> None:
    out = json.loads(await _tool_through_the_worker("config_read", {"key": key}))
    assert out["status"] == "set" and out["value"] == value, out
    assert out["this_turn"] == CHAT_REF and out["install_default"] == DEFAULT_REF
    _says_the_chat_model(out["message"])
    _install_stays_on_the_default(registry)


@pytest.mark.asyncio
async def test_an_install_key_says_it_is_the_install_default(registry, pinned) -> None:
    registry._config_store.set("registry.active_model", DEFAULT_MODEL, category="registry")
    out = json.loads(await _tool_through_the_worker("config_read", {"key": "registry.active_model"}))
    assert out["value"] == DEFAULT_MODEL
    assert out["this_turn"] == CHAT_REF
    assert f"install's default ({DEFAULT_REF}); this turn runs on {CHAT_REF}" in out["message"]


def test_a_chat_on_the_default_is_said_once(registry) -> None:
    from kazma_core.runtime.running_model import running_model, running_model_lines

    running = running_model()
    assert running.is_default and running.ref == DEFAULT_REF
    assert running_model_lines(running) == [f"Model: {DEFAULT_MODEL}  Provider: deepseek"]


def test_the_install_default_is_not_named_to_a_person_not_allowed_it(registry, pinned,
                                                                      monkeypatch) -> None:
    """Spaces gives this person another default (they may not use the
    install's): "a chat with no model of its own uses it" would be untrue
    for them, so the line is left out. The same turn with the install's
    default theirs (None) is the control."""
    from kazma_core.runtime.running_model import running_model, running_model_lines

    theirs = {None: CHAT_REF, CHAT_REF: CHAT_REF}
    monkeypatch.setattr("kazma_core.spaces.person_models.model_for_work", lambda asked: theirs[asked])
    lines = running_model_lines(running_model())
    assert lines == [f"Model: {CHAT_MODEL}  Provider: ollama"], lines
    theirs[None] = None
    lines = running_model_lines(running_model())
    assert len(lines) == 2 and DEFAULT_MODEL in lines[1], lines


def test_the_lines_are_the_catalogs_in_both_languages(registry, pinned) -> None:
    from kazma_core.runtime.running_model import _FALLBACK, running_model, running_model_lines
    from kazma_ui.i18n import t

    for key, words in _FALLBACK.items():
        assert t(key, "en") == words["en"] and t(key, "ar") == words["ar"], key
        assert any("؀" <= c <= "ۿ" for c in words["ar"]), key
    arabic = running_model_lines(running_model(), "ar")
    assert len(arabic) == 2 and CHAT_MODEL in arabic[0] and DEFAULT_MODEL in arabic[1]
    assert all(any("؀" <= c <= "ۿ" for c in line) for line in arabic)


def test_the_old_reader_names_the_install_model(registry, pinned) -> None:
    """Negative control: what ``context_report`` read until this fix, in
    the same turn."""
    from kazma_core.model_registry import get_model_registry

    old = get_model_registry().get_active_profile()
    old_line = f"Model: {old['model']}  Provider: {old['provider']}"
    with pytest.raises(AssertionError):
        _says_the_chat_model(old_line)


# The chat apps: /model gave this chat SparkLLM; the install stays on deepseek.


async def _chat_app_answer(text: str, **sources: Any) -> str:
    from kazma_core.chat_model_choice import set_chat_model
    from kazma_gateway.agent_handler.commands import _build_slash_ctx
    from kazma_gateway.gateway import IncomingMessage
    from kazma_gateway.slash_commands import resolve_slash_command

    thread = "gw-telegram-42"
    await asyncio.to_thread(set_chat_model, thread, CHAT_REF)
    msg = IncomingMessage(platform="telegram", sender_id="telegram:42", text=text,
                          context_metadata={"chat_id": "42"})
    ctx = await _build_slash_ctx(thread, msg, **sources)
    reply = await asyncio.to_thread(resolve_slash_command, text, context=ctx)
    assert reply is not None
    return reply


@pytest.mark.asyncio
async def test_chat_app_config_names_the_chats_model(registry) -> None:
    shown = await _chat_app_answer("/config show")
    assert CHAT_REF in shown and "Install default" in shown and DEFAULT_REF in shown
    current = await _chat_app_answer("/config model")
    assert f"Current model: **{CHAT_REF}**" in current and f"Install default: **{DEFAULT_REF}**" in current
    _install_stays_on_the_default(registry)


@pytest.mark.asyncio
async def test_chat_app_context_names_the_chats_model(registry) -> None:
    class _Snapshot:
        values = {"messages": [{"role": "user", "content": "And what model you are using?"}]}

    class _Graph:
        async def aget_state(self, _config):
            return _Snapshot()

    answer = await _chat_app_answer("/context", graph=_Graph(), config={"configurable": {}})
    _says_the_chat_model(answer)


# A swarm worker runs its tools in its own loop (``InProcessWorker``) on
# its own model: they name that model, never the parent chat's pin or the
# install's default.

WORKER_MODEL = "qwen3.7-plus"


async def _worker_context_info(registry, monkeypatch, tmp_path) -> str:
    from unittest.mock import AsyncMock, Mock

    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.llm_provider import LLMResponse, ToolCall
    from kazma_core.swarm.worker import InProcessWorker

    registry.upsert_provider({"name": "qwen", "base_url": "https://qwen.example.invalid/v1",
                              "models": [WORKER_MODEL], "enabled": True})
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path / "data"))
    tools = LocalToolRegistry(include_builtins=True)
    monkeypatch.setattr("kazma_core.agent.tool_registry.get_tool_registry", lambda: tools)
    safety = Mock(enabled=True)
    safety.is_danger_tool.return_value = False
    safety.check = AsyncMock(return_value=True)
    monkeypatch.setattr("kazma_core.swarm.safety.get_safety", lambda: safety)
    calls: list[list[dict[str, Any]]] = []

    async def _answer(_client, *, messages, **_kw):
        calls.append(list(messages))
        if len(calls) == 1:
            return LLMResponse(content="", model=WORKER_MODEL,
                               tool_calls=[ToolCall(id="c1", name="context_info", arguments={})])
        return LLMResponse(content="done", model=WORKER_MODEL)

    monkeypatch.setattr("kazma_core.agent.resilient_chat.resilient_chat", _answer)
    worker = InProcessWorker("probe", model=WORKER_MODEL, provider="qwen")
    await worker.dispatch("which model are you on?")
    assert len(calls) == 2, calls
    (reply,) = [m for m in calls[1] if m.get("role") == "tool"]
    return str(reply.get("content") or "")


@pytest.mark.asyncio
async def test_a_swarm_worker_names_its_own_model(registry, pinned, monkeypatch, tmp_path) -> None:
    answer = await _worker_context_info(registry, monkeypatch, tmp_path)
    assert f"Model: {WORKER_MODEL}  Provider: qwen" in answer, answer
    assert CHAT_MODEL not in answer.split("Install default")[0], answer
    _install_stays_on_the_default(registry)


@pytest.mark.asyncio
async def test_a_worker_that_binds_nothing_names_the_parents_pin(registry, pinned, monkeypatch,
                                                                tmp_path) -> None:
    """Negative control: the worker loop as it was (nothing bound, no pin of
    its own) names the parent chat's model."""
    from kazma_core.swarm.worker import InProcessWorker

    monkeypatch.setattr(InProcessWorker, "_answering_ref", lambda self, response, client: "")
    monkeypatch.setattr(InProcessWorker, "_own_ref", lambda self, registry, client: "")
    answer = await _worker_context_info(registry, monkeypatch, tmp_path)
    assert f"Model: {CHAT_MODEL}  Provider: ollama" in answer, answer


async def _worker_sub_call_client(registry, monkeypatch) -> Any:
    """The client a tool's own model call gets (``running_client``) inside
    a worker on qwen, run from a chat pinned to the local Ollama."""
    from kazma_core.llm_provider import LLMResponse
    from kazma_core.runtime.running_model import running_client
    from kazma_core.swarm.worker import InProcessWorker

    registry.upsert_provider({"name": "qwen", "base_url": "https://qwen.example.invalid/v1",
                              "api_key": "demo-qwen-token", "models": [WORKER_MODEL], "enabled": True})
    seen: list[Any] = []

    async def _answer(_client, *, messages, **_kw):
        seen.append(running_client())  # as a tool's sub-call would, inside the run
        return LLMResponse(content="done", model=WORKER_MODEL)

    monkeypatch.setattr("kazma_core.agent.resilient_chat.resilient_chat", _answer)
    await InProcessWorker("probe", model=WORKER_MODEL, provider="qwen").dispatch("summarize the mail")
    (client,) = seen
    return client


@pytest.mark.asyncio
async def test_a_workers_tool_sub_calls_run_on_the_worker_not_the_chats_pin(registry, pinned,
                                                                           monkeypatch) -> None:
    """The recheck of f13357c70: the chat's pin rode into the worker, so a
    worker on its own model sent its tools' model calls (mail analysis,
    research, translation) to the chat's provider."""
    from kazma_core.runtime.turn_model import current_turn_model

    client = await _worker_sub_call_client(registry, monkeypatch)
    assert client.config.base_url == "https://qwen.example.invalid/v1", client.config.base_url
    assert client.config.model == WORKER_MODEL
    assert current_turn_model() == CHAT_REF, "the chat's pin is back after the run"


@pytest.mark.asyncio
async def test_a_worker_that_pins_nothing_sends_sub_calls_to_the_chats_pin(registry, pinned,
                                                                          monkeypatch) -> None:
    """Negative control: the worker as it was (no pin of its own)."""
    from kazma_core.swarm.worker import InProcessWorker

    monkeypatch.setattr(InProcessWorker, "_own_ref", lambda self, registry, client: "")
    client = await _worker_sub_call_client(registry, monkeypatch)
    assert client.config.base_url == "http://127.0.0.1:11434/v1", client.config.base_url


# ── 2. The gate: every reader of the install's model ────────────────────

#: Where a turn's facts are built: the tools and their implementations, the
#: native skills, the chat apps' commands, the base prompt and the notes.
#: The module of every registered tool is added from the real registry.
_TURN_FACING = (
    "kazma-core/kazma_core/agent/tool_builtins/",
    "kazma-core/kazma_core/tools/",
    "kazma-skills/kazma_skills/native/",
    "kazma-gateway/kazma_gateway/slash_commands.py",
    "kazma-gateway/kazma_gateway/agent_handler/commands.py",
    "kazma-core/kazma_core/agent/graph_helpers.py",
    "kazma-core/kazma_core/agent/turn_input.py",
    "kazma-core/kazma_core/personalities.py",
    "kazma-core/kazma_core/turn_notes.py",
    "kazma-core/kazma_core/ide/env_context.py",
    "kazma-core/kazma_core/swarm/",
)

_INSTALL_KEYS = frozenset({
    "registry.active_model", "registry.active_chat_model", "registry.active_provider",
    "llm.model", "llm.provider",
})
_INSTALL_ATTRS = frozenset({"active_model", "_active_model", "active_provider", "_active_provider"})

#: Readers of the install's model that tell the turn nothing about its own,
#: each with why.
_DECLARED: dict[tuple[str, str], str] = {
    ("kazma-core/kazma_core/agent/tool_builtins/system.py", "<module>"): (
        "_INSTALL_MODEL_KEYS names the install's keys so that config_read of one says it is the "
        "install's default and names the model this turn runs on (_install_model_note)"),
    ("kazma-core/kazma_core/swarm/dispatch_inner.py", "dispatch_inner"): (
        "an ad-hoc worker is created on the install's default model: that is the worker's own "
        "model, which its tools then name (InProcessWorker binds its answering model)"),
    ("kazma-core/kazma_core/swarm/tracing.py", "start_llm_span"): (
        "\"llm.model\" is a tracing span's attribute name, not a read of the setting"),
}


def _is_install_model_read(node: ast.AST) -> bool:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr == "get_active_profile"
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
        return node.attr in _INSTALL_ATTRS
    return isinstance(node, ast.Constant) and node.value in _INSTALL_KEYS


def install_model_readers(source: str) -> set[str]:
    """The functions (``<module>`` for top-level code) whose own body reads
    the install's model."""
    found: set[str] = set()

    def visit(node: ast.AST, owner: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner
            if _is_install_model_read(child):
                found.add(owner)
            visit(child, inner)

    visit(ast.parse(source), "<module>")
    return found


def _registered_tool_files() -> set[str]:
    from kazma_core.agent.tool_registry import LocalToolRegistry

    files: set[str] = set()
    for tool in LocalToolRegistry(include_builtins=True)._tools.values():
        func = getattr(tool, "func", None)
        if func is None:
            continue
        path = Path(inspect.getsourcefile(inspect.unwrap(func)) or "").resolve()
        try:
            files.add(path.relative_to(ROOT).as_posix())
        except ValueError:  # installed elsewhere: not this checkout's source
            continue
    return files


def _turn_facing_files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True,
                            check=True).stdout.split()
    chosen = {rel for rel in listed if rel.startswith(_TURN_FACING)} | _registered_tool_files()
    return sorted(rel for rel in chosen if "/tests/" not in rel and not rel.startswith("tests/"))


def readers_in(files: dict[str, str]) -> set[tuple[str, str]]:
    return {(rel, owner) for rel, source in files.items() for owner in install_model_readers(source)}


def test_the_gate_reads_the_turn_facing_code() -> None:
    files = _turn_facing_files()
    for wanted in ("kazma-core/kazma_core/tools/context_cmd.py",
                   "kazma-core/kazma_core/agent/tool_builtins/system.py",
                   "kazma-gateway/kazma_gateway/agent_handler/commands.py",
                   "kazma-core/kazma_core/agent_skills/tools.py"):
        assert wanted in files, wanted


def test_every_reader_of_the_install_model_is_the_resolver_or_declared() -> None:
    files = {rel: (ROOT / rel).read_text(encoding="utf-8") for rel in _turn_facing_files()}
    readers = readers_in(files)
    undeclared = sorted(readers - set(_DECLARED))
    assert not undeclared, (
        "Reads the install's model where a turn's tools, commands or notes are built. Ask "
        "kazma_core.runtime.running_model (the model this turn runs on), or declare it here "
        f"with why: {undeclared}"
    )
    stale = sorted(set(_DECLARED) - readers)
    assert not stale, f"declared, no longer a reader: {stale}"


def test_the_gate_catches_a_planted_reader_and_the_old_context_report() -> None:
    """Negative controls: a new tool that reads the active profile, and
    ``context_report`` as it was before this fix."""
    planted = '''
def register(registry):
    @registry.register(description="Say which model")
    def which_model() -> str:
        from kazma_core.model_registry import get_model_registry
        return get_model_registry().get_active_profile()["model"]
'''
    old_context = '''
def context_report(messages, detailed=False):
    prof = get_model_registry().get_active_profile() or {}
    return f"Model: {prof.get('model')}"
'''
    old_alias = '''
def config_read(key):
    aliases = {"model": ["registry.active_model", "llm.model"]}
'''
    found = readers_in({"planted.py": planted, "context_cmd.py": old_context, "system.py": old_alias})
    assert found == {("planted.py", "which_model"), ("context_cmd.py", "context_report"),
                     ("system.py", "config_read")}
    # The resolver's own way of asking is not a read of the install's model.
    assert not install_model_readers("def f():\n    return running_model().model\n")
