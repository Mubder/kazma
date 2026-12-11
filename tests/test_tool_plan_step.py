"""Each tool records the plan step that was running when it started.

The owner's long-task steps, option B (10 Dec): every tool folds under its
plan step in the plan outline. The turn document did not say which step a
tool belonged to (a tool part had no step, and the one plan part is replaced
as the plan moves), so a stored turn could not be folded. Now the durable
writer stamps ``step`` (the running step's id, else its number) on a tool
the first time it is placed; its end keeps it. Mirrors the page's projector
(``tests/js/test_tool_plan_step.js``).
"""

from __future__ import annotations

from kazma_ui.sse_chat._streaming import DurablePresentation
from kazma_ui.turn_document import running_plan_step

PLAN = {
    "type": "plan",
    "steps": [
        {"n": 1, "id": "s1", "title": "Read", "status": "done"},
        {"n": 2, "id": "s2", "title": "Write", "status": "running"},
    ],
}


def test_the_running_step_is_the_latest_plans() -> None:
    older = {"type": "plan", "steps": [{"n": 1, "id": "s1", "status": "running"}]}
    assert running_plan_step([older, {"type": "tool"}, PLAN]) == "s2"
    assert running_plan_step([older]) == "s1"
    assert running_plan_step([]) == ""
    no_id = {"type": "plan", "steps": [{"n": 3, "status": "running"}]}
    assert running_plan_step([no_id]) == "3"
    # The latest plan with nothing running says no step, not an older one.
    idle = {"type": "plan", "steps": [{"n": 1, "status": "done"}]}
    assert running_plan_step([older, idle]) == ""


def test_a_tool_records_its_step_and_keeps_it_when_it_ends() -> None:
    durable = DurablePresentation("sess", "turn")
    flow: list[dict] = []
    durable._place(flow, {"type": "tool", "name": "web_search", "call_id": "c0", "state": "running"})
    durable._place(flow, dict(PLAN))
    durable._place(flow, {"type": "tool", "name": "file_write", "call_id": "c1", "state": "running"})
    durable._place(flow, {"type": "tool", "name": "file_write", "call_id": "c1", "state": "done", "result": "ok"})
    tools = [p for p in flow if p["type"] == "tool"]
    assert [t.get("step", "") for t in tools] == ["", "s2"]
    assert tools[1]["state"] == "done"


def test_a_tool_without_the_stamp_would_be_caught() -> None:
    """Negative control: the place step without the stamp leaves no step."""
    flow: list[dict] = [dict(PLAN)]
    flow.append({"type": "tool", "name": "file_write", "call_id": "c1", "state": "running"})
    assert "step" not in flow[-1]
    assert running_plan_step(flow) == "s2"
