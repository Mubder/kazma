"""A chat turn keeps one id from its user message to its memories (H-4).

The Fable audit (2026-12, H-2/H-4/H-5/H-6) found one root cause behind four
"forgetting is not final" bugs: a turn was named by its number, a count of
the user messages in whatever list a writer held. ``agent/turn_identity.py``
gives every turn an id when its message is accepted. These tests hold the
carry from the surfaces to the graph and the stored chat; the memory side is
in ``tests/test_forget_by_turn_identity.py``.
"""

from __future__ import annotations

import asyncio

from kazma_core.agent.turn_identity import KEY, open_turn, uid_of


def test_a_new_turn_is_named_once_and_keeps_the_id_its_surface_gave() -> None:
    given = {"messages": [{"role": "user", "content": "hello", KEY: "web-1"}]}
    assert open_turn(given) == "web-1"
    assert given[KEY] == "web-1" and given["messages"][-1][KEY] == "web-1"

    bare = {"messages": [{"role": "assistant", "content": "hi"}, {"role": "user", "content": "مرحبا"}]}
    uid = open_turn(bare)
    assert len(uid) == 32 and bare["messages"][-1][KEY] == uid and bare[KEY] == uid
    assert KEY not in bare["messages"][0]


def test_a_resume_or_a_state_without_a_new_question_opens_no_turn() -> None:
    from langgraph.types import Command

    assert open_turn(Command(resume={"action": "approve"})) == ""
    patch = {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]}
    assert open_turn(patch) == "" and KEY not in patch
    assert open_turn({"iteration": 0}) == ""


def test_every_turn_the_driver_runs_is_named(monkeypatch) -> None:
    """``drive_turn`` is the one function that runs the graph: a turn from a
    surface that minted nothing (a chat app, the CLI, A2A, a scheduled task)
    is named there."""
    from kazma_core.agent import task_driver

    seen: list[dict] = []

    class _Graph:
        async def ainvoke(self, state, cfg):
            seen.append(state)
            return state

    monkeypatch.setattr(task_driver, "_apply_runtime_config", lambda config, **_k: dict(config or {}))
    monkeypatch.setattr(task_driver.task_runtime_config, "task_runtime_enabled", lambda: False)
    state = {"messages": [{"role": "user", "content": "what is my plan?"}]}
    asyncio.run(task_driver.drive_turn(
        graph=_Graph(), thread_id="", graph_input=state, config={},
        surface=task_driver.SurfaceProfile(name="turn"), enforce_budget=False, wrap_workspace=False,
    ))
    assert seen and seen[0][KEY] and seen[0]["messages"][-1][KEY] == seen[0][KEY]


def test_the_id_never_reaches_a_model() -> None:
    """A provider is sent the state's dicts as they are; a strict endpoint
    refuses a field it does not know."""
    from kazma_core.llm_provider import LLMConfig, LLMProvider

    provider = LLMProvider(LLMConfig(base_url="https://api.example.com/v1", api_key="sk-turn-id", model="m"))
    message = {"role": "user", "content": "hi", KEY: "u-1"}
    payload = provider._chat_payload([message], None, None, None, "m")
    assert all(KEY not in m for m in payload["messages"])
    assert message[KEY] == "u-1"  # the state's own copy keeps it


def test_the_history_and_the_trim_keep_each_question_named() -> None:
    from kazma_core.agent.turn_input import _with_conversation_skeleton, normalize_history_messages

    rows = [{"role": "user", "content": "first", KEY: "u-1", "ts": "t"},
            {"role": "assistant", "content": "one", "turn_id": "u-1"}]
    history = normalize_history_messages(rows)
    assert history[0] == {"role": "user", "content": "first", KEY: "u-1"}
    kept = _with_conversation_skeleton([{"role": "user", "content": "now"}], history, anchor_count=0,
                                       max_tokens=10_000)
    assert [uid_of(m) for m in kept if m["role"] == "user"] == ["u-1", ""]


def test_build_turn_messages_names_the_new_question_and_a_resent_one() -> None:
    from kazma_core.agent.turn_input import build_turn_messages

    out = asyncio.run(build_turn_messages(None, {}, user_text="سؤال", fallback_history=[], turn_uid="u-2"))
    assert out[-1] == {"role": "user", "content": "سؤال", KEY: "u-2"}
    again = asyncio.run(build_turn_messages(
        None, {}, user_text="same", turn_uid="u-4",
        fallback_history=[{"role": "user", "content": "same", KEY: "u-3"}]))
    assert uid_of(again[-1]) == "u-4"


def test_a_chat_apps_stored_question_keeps_its_turn_id() -> None:
    """The gateway's stored chat is made from the graph's state: each user row
    takes its message's id, and a row the web wrote keeps its own."""
    from kazma_gateway.agent_handler.graph import _convert_messages_to_dicts, _merge_transcript

    state = [{"role": "user", "content": "my diagnosis is X", KEY: "u-9"},
             {"role": "assistant", "content": "noted"}]
    rows = _convert_messages_to_dicts(state)
    assert rows[0][KEY] == "u-9" and KEY not in rows[1]
    merged = _merge_transcript([{"role": "user", "content": "older", KEY: "u-8"}],
                               [{"role": "user", "content": "older"}])
    assert merged[0][KEY] == "u-8"
