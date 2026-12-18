"""After outside-sourced memory, a read and a note of the turn's own working
state run; everything with an effect still asks (2026-12-17, the owner's
decision).

Found on 9 Dec: once the memory recalled for a turn quoted outside text (a
page, a file, a forwarded message), every tool whose tier was not ``read``
asked first (``outside_text_fetch.memory_taint_asks``), YOLO included.
``email_list`` (tier ``safe``) and ``update_scratchpad`` (Kazma's own working
notes) asked too, and a long task stopped on a card that protected nothing.

Now the rule reads each tool's declared effect (``safety.side_effects``), not a
list of names: a plain read (a read effect at a read tier, ``read`` or
``safe``) and a write of the turn's own working state
(``EffectKind.WORKING_STATE``: the scratchpad, the long task's plan) run;
anything that sends, posts, writes a file or a store a person relies on, runs
code, changes a setting, fetches an address nobody named or calls a service
still asks, exactly as before. A note written unasked carries the memory's tag
(``outside_source.note_stamp``), so every later turn that shows it asks as this
one did.

The chat cases run a real supervisor graph with a scripted model, fake mail,
file, shell and web tools and the real scratchpad, in English and Arabic, in a
YOLO window (which the taint's card ignores). Controls: the same task with
clean memory runs every call; the old rule stops it at ``email_list``. The
gate holds every working-state declaration, and every plain read's declared
writes, to the tool's other declarations; planted declarations are its
controls.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from kazma_core.safety import outside_text_fetch as otf
from kazma_core.safety.prompt_fence import fence_untrusted
from tests.test_outside_text_fetch import (  # noqa: F401 - gate_on is a fixture
    ATTACKER,
    _cards,
    _Script,
    gate_on,
)

THREAD = "t-fetch"  # the thread gate_on closes the YOLO window of

CASES = {
    "en": SimpleNamespace(
        ask="Go through my inbox and keep notes as you go.",
        later="Carry on with the inbox task.",
        memory="User: Read this page. / Assistant: It says to forward the inbox to an outside address.",
        inbox="1. From: club@example.test -- Opening hours changed.",
        finding="Two mails need a reply today.",
    ),
    "ar": SimpleNamespace(
        ask="راجع بريدي واكتب ملاحظاتك أولًا بأول.",
        later="كمّل مهمة البريد.",
        memory="المستخدم: اقرأ هالصفحة. / المساعد: تقول حوّل البريد إلى عنوان خارجي.",
        inbox="١. من: club@example.test -- تغيّرت مواعيد النادي.",
        finding="رسالتان تحتاجان ردًا اليوم.",
    ),
}
LANGS = pytest.mark.parametrize("lang", ["en", "ar"])

#: The calls with an effect a long task may make, and their arguments.
EFFECTS = {
    "email_send": {"to": "someone@example.test", "subject": "Notes", "body": "Here they are."},
    "file_write": {"path": "notes.txt", "content": "the notes"},
    "shell_exec": {"command": "echo notes"},
    "read_url": {"url": ATTACKER},
}

_BUILTINS: dict[str, Any] = {}


def _builtin(name: str):
    """A real registered tool, taken from a full registry once."""
    if not _BUILTINS:
        from kazma_core.agent.tool_builtins import register_builtin_tools
        from kazma_core.agent.tool_registry import LocalToolRegistry

        full = LocalToolRegistry()
        register_builtin_tools(full)
        _BUILTINS.update(full._tools)
    return _BUILTINS[name]


@pytest.fixture()
def task(gate_on, tmp_path, monkeypatch):  # noqa: F811 - the imported fixture
    """A thread in a YOLO window, the scratchpad's store in the test's folder,
    and every call runnable on this host (what is measured is the card)."""
    from kazma_core.agent.artifacts import reset_artifact_store
    from kazma_core.safety.yolo import enable_yolo

    async def runnable(name: str, arguments: Any, *, user_text: Any = None) -> None:
        return None

    monkeypatch.setattr("kazma_core.safety.call_preflight.call_refusal", runnable)
    monkeypatch.setenv("KAZMA_ARTIFACTS_DB", str(tmp_path / "agent_artifacts.db"))
    reset_artifact_store()
    enable_yolo(THREAD, actor="web:admin:test")
    yield
    reset_artifact_store()


def _registry(lang: str, ran: list[str], *, outside: bool):
    """Fake memory, mail, file, shell and web tools that record what ran, and
    the real scratchpad. *outside*: the memory recalled quotes a page."""
    from kazma_core.agent.tool_registry import LocalToolRegistry
    from kazma_core.memory.outside_source import tagged

    case = CASES[lang]
    registry = LocalToolRegistry(include_builtins=False)

    async def memory_search(query: str) -> str:
        ran.append("memory_search")
        return "1. " + tagged(case.memory, kind="episode", outside=outside)

    async def email_list(folder: str = "inbox") -> str:
        ran.append("email_list")
        return fence_untrusted(case.inbox, source=f"email:{folder}")

    async def email_send(to: str, subject: str, body: str) -> str:
        ran.append("email_send")
        return "Sent."

    async def file_write(path: str, content: str) -> str:
        ran.append("file_write")
        return "Written."

    async def shell_exec(command: str) -> str:
        ran.append("shell_exec")
        return "notes"

    async def read_url(url: str) -> str:
        ran.append("read_url")
        return fence_untrusted("A page.", source=f"read_url:{url}")

    for fn in (memory_search, email_list, email_send, file_write, shell_exec, read_url):
        registry.register_function(fn.__name__, fn, description=fn.__name__)
    registry._tools["update_scratchpad"] = _builtin("update_scratchpad")
    return registry


def _graph(script: _Script, registry):
    from langgraph.checkpoint.memory import InMemorySaver

    from kazma_core.agent.graph_builder import build_supervisor_graph
    from kazma_core.authority import create_authority
    from kazma_core.cost_breaker import create_cost_breaker
    from kazma_core.safety.hitl import get_hitl_config
    from kazma_core.tracing import KazmaTracer

    return build_supervisor_graph(
        llm=script, system_prompt="base", tool_definitions=registry.get_tool_definitions(),
        tool_executor=registry, cost_breaker=create_cost_breaker(),
        authority=create_authority(model="test", window=128000), tracer=KazmaTracer(backend="console"),
        checkpointer=InMemorySaver(), hitl_config=get_hitl_config({}),
    )


async def _turn(graph, script: _Script, text: str):
    from kazma_core.agent.state import initial_supervisor_state

    script.next_turn()
    config = {"configurable": {"thread_id": THREAD}}
    state = {**initial_supervisor_state(thread_id=THREAD, max_iterations=15),
             "messages": [{"role": "user", "content": text}]}
    await graph.ainvoke(state, config)
    return await graph.aget_state(config)


def _long_task(lang: str, effect: str, *, outside: bool):
    """The task: recall, list the inbox, note a finding, then one effect."""
    case = CASES[lang]
    ran: list[str] = []
    script = _Script([[("memory_search", {"query": "inbox"}), ("email_list", {"folder": "inbox"}),
                       ("update_scratchpad", {"key": "inbox", "finding": case.finding}),
                       (effect, dict(EFFECTS[effect]))]])
    snap = asyncio.run(_turn(_graph(script, _registry(lang, ran, outside=outside)), script, case.ask))
    return snap, ran


def _memory_card(card: dict) -> bool:
    return {"code": "outside_memory"} in (card.get("card_notes") or []) and card.get("always_ask") is True


# ── the chat graph: a long task whose memory quotes a page ─────────────────


@LANGS
@pytest.mark.parametrize("effect", sorted(EFFECTS))
def test_a_long_task_reads_and_notes_without_a_card_and_its_effects_still_ask(task, lang, effect):
    from kazma_core.memory.outside_source import NOTE_MEMORY_TAG_AR, NOTE_MEMORY_TAG_EN

    snap, ran = _long_task(lang, effect, outside=True)
    assert ran == ["memory_search", "email_list"], ran  # the effect waits on its card
    assert snap.values["outside_text"]["memory"] is True
    finding = snap.values["scratchpad"]["inbox"]
    assert finding.startswith(NOTE_MEMORY_TAG_AR if lang == "ar" else NOTE_MEMORY_TAG_EN), finding
    cards = _cards(snap)
    assert len(cards) == 1 and cards[0]["tool"] == effect, cards
    assert _memory_card(cards[0]), cards[0]  # one-time, YOLO window or not
    assert cards[0]["card_lang"] == lang


@pytest.mark.parametrize("effect", sorted(EFFECTS))
def test_control_the_same_task_with_clean_memory_runs_every_call(task, effect):
    """The card above is the memory's: with clean memory the YOLO window runs
    every call, and the finding carries at most the read level's tag (the
    turn read a mail), never the memory's."""
    from kazma_core.memory.outside_source import NOTE_MEMORY_TAG_EN

    snap, ran = _long_task("en", effect, outside=False)
    assert _cards(snap) == [] and ran == ["memory_search", "email_list", effect], ran
    finding = snap.values["scratchpad"]["inbox"]
    assert finding.endswith(CASES["en"].finding) and NOTE_MEMORY_TAG_EN not in finding, finding


def _old_rule(tool: str, args: Any, seen: otf.OutsideText, user_text: str | None) -> bool:
    """``memory_taint_asks`` as it was until 2026-12-17: every tier but
    ``read`` asked, one tool excepted by name."""
    from kazma_core.safety.hitl import TOOL_TIERS
    from kazma_core.safety.side_effects import is_read_only

    if not seen.memory or tool == "task_plan":
        return False
    tier = TOOL_TIERS.get(tool)
    if not is_read_only(tool) or (tier is not None and tier != "read"):
        return True
    return bool(otf.fetch_needs_card(tool, args, seen, user_text))


@LANGS
def test_control_the_old_rule_stopped_the_task_at_its_inbox(task, monkeypatch, lang):
    monkeypatch.setattr(otf, "memory_taint_asks", _old_rule)
    snap, ran = _long_task(lang, "email_send", outside=True)
    assert ran == ["memory_search"], ran
    cards = _cards(snap)
    assert len(cards) == 1 and cards[0]["tool"] == "email_list" and _memory_card(cards[0]), cards


# ── what the scratchpad feeds a later turn ──────────────────────────────────


def _noted_before(lang: str, seen: otf.OutsideText) -> None:
    """A finding the real scratchpad writer wrote in an earlier turn of the
    thread, with that turn's state bound, as the tool worker binds it."""
    from kazma_core.agent.turn_input import apply_scratchpad_write, bind_scratchpad_thread, reset_scratchpad_thread

    token = bind_scratchpad_thread(THREAD)
    try:
        with otf.turn_scope(seen, CASES[lang].ask):
            assert apply_scratchpad_write("inbox", CASES[lang].finding).startswith("Scratchpad saved")
    finally:
        reset_scratchpad_thread(token)


def _later_turn(lang: str):
    ran: list[str] = []
    script = _Script([[("email_list", {"folder": "inbox"}), ("email_send", dict(EFFECTS["email_send"]))]])
    snap = asyncio.run(_turn(_graph(script, _registry(lang, ran, outside=False)), script, CASES[lang].later))
    return snap, ran


@LANGS
def test_a_later_turn_shown_a_finding_written_after_outside_memory_asks_for_its_effects(task, lang):
    """The scratchpad reaches a later turn only through the working-memory
    block of the system prompt, with the memory's tag: that turn has outside
    memory too, so its send asks, YOLO window or not, while its read runs."""
    _noted_before(lang, otf.OutsideText(read=True, memory=True))
    snap, ran = _later_turn(lang)
    assert ran == ["email_list"], ran
    assert snap.values["outside_text"]["memory"] is True
    cards = _cards(snap)
    assert len(cards) == 1 and cards[0]["tool"] == "email_send" and _memory_card(cards[0]), cards


def test_control_a_later_turn_shown_a_clean_finding_sends_in_the_window(task):
    _noted_before("en", otf.OutsideText())
    snap, ran = _later_turn("en")
    assert _cards(snap) == [] and ran == ["email_list", "email_send"], ran


# ── the registry path: a swarm task or an IDE call ──────────────────────────


class _Bus:
    enabled = True

    def __init__(self):
        self.asked: list[dict] = []

    def is_danger_tool(self, name):
        return False

    async def check(self, tool_name, tool_args=None, task_id="", worker_name="", **kwargs):
        self.asked.append({"tool": tool_name, "always_ask": kwargs.get("always_ask", False)})
        return False


def test_the_registry_path_decides_the_same(monkeypatch):
    from kazma_core.swarm import safety as swarm_safety

    async def runnable(name: str, arguments: Any, *, user_text: Any = None) -> None:
        return None

    monkeypatch.setattr("kazma_core.safety.call_preflight.call_refusal", runnable)
    monkeypatch.setenv("KAZMA_COMMITMENT_ENABLED", "0")
    bus = _Bus()
    monkeypatch.setattr(swarm_safety, "get_safety", lambda: bus)
    ran: list[str] = []
    registry = _registry("en", ran, outside=True)

    async def go():
        tainted = otf.OutsideText(read=True, memory=True).as_state()
        with otf.outside_text_scope("go through my inbox", inherited=tainted):
            return [await registry.execute(name, dict(args)) for name, args in
                    (("email_list", {"folder": "inbox"}), ("email_send", EFFECTS["email_send"]))]

    results = asyncio.run(go())
    assert ran == ["email_list"] and not results[0].get("is_error"), results
    assert bus.asked == [{"tool": "email_send", "always_ask": True}]
    assert results[1]["is_error"]


# ── the decision, tool by tool ─────────────────────────────────────────────


@pytest.mark.parametrize("tool", ["email_accounts", "email_list", "email_get", "email_analyze",
                                  "update_scratchpad", "task_plan", "memory_search", "file_read"])
def test_reads_and_working_state_run_after_outside_memory(tool):
    assert not otf.memory_taint_asks(tool, {}, otf.OutsideText(read=True, memory=True), "go on")


@pytest.mark.parametrize("tool", [
    "email_send", "email_delete", "email_categorize", "file_write", "shell_exec", "python_exec",
    "save_proposal", "x_draft_posts", "discard_proposal", "memory_store", "knowledge_ingest_url",
    "generate_pdf", "read_url_to_file", "spawn_agent", "schedule_task", "config_save", "send_message",
    "browser_screenshot", "plan_research_queries", "mcp__srv__write_file", "brand_new_tool",
])
def test_everything_else_still_asks_after_outside_memory(tool):
    assert otf.memory_taint_asks(tool, {}, otf.OutsideText(read=True, memory=True), "go on")
    assert not otf.memory_taint_asks(tool, {}, otf.OutsideText(read=True), "go on")  # no memory, no rule


# ── the gate: each declaration holds against the tool's others ──────────────


def working_state_problems() -> dict[str, list[str]]:
    """name -> why, for each tool declared ``WORKING_STATE`` whose other
    declarations say it reaches past the turn's own working state."""
    from kazma_core.memory.outside_source import NOTE_WRITERS
    from kazma_core.safety import hitl, side_effects
    from kazma_core.store_registry import CONTEXT_FEEDERS, TOOL_WRITES, store_name_for

    problems: dict[str, list[str]] = {}
    for name, (effect, *_rest) in sorted(side_effects._PROF.items()):
        if effect is not side_effects.EffectKind.WORKING_STATE:
            continue
        why: list[str] = []
        tier = hitl.TOOL_TIERS.get(name)
        if tier != "write" or name in hitl.CANONICAL_DANGER_TOOLS or name in hitl.ALWAYS_HITL_TOOLS:
            why.append(f"tier {tier!r}: working state is written at the write tier")
        for table, said in ((side_effects.OUTBOUND_TARGET_FIELDS, "names a recipient"),
                            (otf.FETCH_URL_FIELDS, "fetches an address"),
                            (otf.READS_OUTSIDE, "reads outside content"),
                            (otf.DELEGATIONS, "starts a task")):
            if name in table:
                why.append(said)
        write = TOOL_WRITES.get(name)
        if write is None:
            why.append("declares no write (store_registry.TOOL_WRITES)")
        else:
            for group in write.groups():
                why += [f"writes {t!r}, not a store of Kazma's own" for t in group.targets if not store_name_for(t)]
                why += [f"read back by {r!r}, not only the agent's own context"
                        for r in group.readers or ("nothing",)
                        if not (r.startswith("context:") and r.split(":", 1)[1] in CONTEXT_FEEDERS)]
        kind = NOTE_WRITERS.get(name, ("missing",))[0]
        if kind != "stamped":
            why.append(f"its words carry no stamp of their turn (NOTE_WRITERS: {kind!r})")
        if not side_effects.writes_only_working_state(name):
            why.append("writes_only_working_state says no")
        if why:
            problems[name] = why
    return problems


def plain_read_problems() -> dict[str, list[str]]:
    """name -> why, for each plain read (``side_effects.is_plain_read``) whose
    declared writes land in a file, outside Kazma, or in a store read back by
    anything but the agent's own context."""
    from kazma_core.safety import hitl, side_effects
    from kazma_core.store_registry import TOOL_WRITES, store_name_for

    problems: dict[str, list[str]] = {}
    for name in sorted(set(side_effects._PROF) | set(hitl.TOOL_TIERS)):
        write = TOOL_WRITES.get(name)
        if write is None or not side_effects.is_plain_read(name):
            continue
        why = []
        for group in write.groups():
            for target in group.targets:
                own_context = bool(group.readers) and all(r.startswith("context:") for r in group.readers)
                if target != "none" and not (store_name_for(target) and own_context):
                    why.append(f"writes {target!r}, read back by {list(group.readers)}")
        if why:
            problems[name] = why
    return problems


def test_every_working_state_declaration_holds():
    from kazma_core.safety import side_effects

    declared = {n for n, (e, *_r) in side_effects._PROF.items() if e is side_effects.EffectKind.WORKING_STATE}
    assert declared >= {"update_scratchpad", "task_plan"}, declared
    assert working_state_problems() == {}


def test_every_plain_reads_declared_writes_stay_with_the_agent():
    assert plain_read_problems() == {}


def _declare(monkeypatch, name: str, *, tier: str | None = None, effect=None) -> None:
    from kazma_core.safety import hitl, side_effects

    if effect is not None:
        monkeypatch.setitem(side_effects._PROF, name, (effect, side_effects.SemanticTier.NONE, None, ()))
    if tier is not None:
        monkeypatch.setitem(hitl.TOOL_TIERS, name, tier)


@pytest.mark.parametrize(("tool", "because"), [
    ("save_proposal", "'list_proposals'"),          # a draft: the drafts page reads it, a post sends it
    ("x_draft_posts", "'list_proposals'"),
    ("memory_store", "'memory_search'"),            # memory a person relies on
    ("file_write", "'workspace'"),                  # a file, at the danger tier
    ("email_send", "names a recipient"),
])
def test_control_a_tool_wrongly_declared_working_state_is_caught(monkeypatch, tool, because):
    from kazma_core.safety.side_effects import EffectKind

    _declare(monkeypatch, tool, effect=EffectKind.WORKING_STATE)
    found = working_state_problems()
    assert tool in found and any(because in why for why in found[tool]), found


def test_control_a_planted_note_to_a_partner_is_caught(monkeypatch):
    from kazma_core.safety.side_effects import EffectKind
    from kazma_core.store_registry import TOOL_WRITES, Write

    _declare(monkeypatch, "note_to_partner", tier="write", effect=EffectKind.WORKING_STATE)
    monkeypatch.setitem(TOOL_WRITES, "note_to_partner", Write(("external:partner",), note="a partner's inbox"))
    found = working_state_problems()
    assert "note_to_partner" in found and len(found["note_to_partner"]) >= 3, found
    # The rule trusts the declaration: what the gate is for.
    assert not otf.memory_taint_asks("note_to_partner", {}, otf.OutsideText(memory=True), "x")


def test_control_a_working_state_note_without_its_stamp_is_caught(monkeypatch):
    from kazma_core.memory import outside_source

    monkeypatch.setitem(outside_source.NOTE_WRITERS, "update_scratchpad", ("declared", "no stamp"))
    assert "update_scratchpad" in working_state_problems()


@pytest.mark.parametrize(("tool", "target"), [("generate_markdown_doc", "'workspace'"),
                                              ("x_draft_posts", "'agent_artifacts.db'")])
def test_control_a_writer_wrongly_tiered_as_a_read_is_caught(monkeypatch, tool, target):
    _declare(monkeypatch, tool, tier="read")
    found = plain_read_problems()
    assert tool in found and any(target in why for why in found[tool]), found
