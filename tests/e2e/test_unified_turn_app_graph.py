"""Four sequential approval/resume cycles through the real application graph.

``docs/plans/UNIFIED_TURN_BLOCK.md`` Phase 0 exit:

    Deterministic application graph harness supporting four approval/resume
    cycles. […] No claim that sequential approval works until the app-graph
    harness proves it.

``tests/e2e/test_hitl_view_model.py`` left incidents 1 and 4 unclaimed
because "``create_app()`` does not pause from preloaded
``tool_calls_pending``" — it seeds registry rows and proves rendering only.
This module makes the real graph pause, four times, and answers each pause
through ``POST /api/approve/{thread_id}``.

Nothing here is mocked except the model, and the model is mocked at the
provider boundary ``AGENTS.md`` §3 names as the single OpenAI-compatible
path every transport shares. The supervisor, the tool worker's
``interrupt()``, the checkpointer, the gate registry, ``close_turn``, the
journal and the SSE transport all run as they do in production. Plan §10
forbids the alternatives: "Do not mock the approval endpoint or manually
change the UI to make sequential approval tests pass."

Not a browser test. What the operator SEES is Phase 3/4 and needs
Playwright; this proves the lifecycle underneath it, which is what was
missing.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

pytest.importorskip("httpx")
pytest.importorskip("uvicorn")

from tests.e2e._unified_turn_harness import (  # noqa: E402
    Harness,
    drive_turn,
    four_gate_script,
    unified_turn_server,
)

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.fixture
def harness() -> Iterator[Harness]:
    """One app per test, not per module — see ``tests/e2e/conftest.py``."""
    with unified_turn_server(approved_fixture=True) as h:
        yield h


def _tools(run: object) -> list[str]:
    return [c.tool for c in run.cycles]  # type: ignore[attr-defined]


def test_four_sequential_gates_complete_the_turn(harness: Harness) -> None:
    """The headline: four pauses, four real approvals, one finished turn."""
    run = drive_turn(
        harness,
        "Set up the project scaffold.",
        [True, True, True, True],
        leg_timeout=120.0,
    )

    assert len(run.cycles) == 4, (
        f"expected four pauses, got {len(run.cycles)}: {_tools(run)}"
    )
    assert _tools(run) == ["file_write", "shell_exec", "file_write", "file_delete"], (
        "the graph did not ask for the scripted tools in order"
    )
    assert len(set(run.gate_ids)) == 4, (
        "gate ids repeated — two pauses shared one identity, which is the "
        "defect invariant U09 exists to prevent: " + str(run.gate_ids)
    )
    for cycle in run.cycles:
        assert cycle.ack.get("ok") is True, cycle.ack
        assert cycle.ack.get("running") is True, (
            f"the approval route did not resume the graph: {cycle.ack}"
        )
    assert run.finished, "the turn never reached a terminal frame"
    assert "Scaffold ready" in run.final_answer(), run.final_answer()


def test_two_gates_can_share_a_tool_and_stay_distinct(harness: Harness) -> None:
    """Steps 1 and 3 are both ``file_write``.

    Acceptance matrix, "Repeated identical tool/arguments": fresh gate ids
    produce separate rows. If the server collapsed them the turn would ask
    three times, not four — which is exactly the collapse
    ``turn_document.py:_part_key`` was changed to prevent, now checked
    against the graph instead of against a fixture.
    """
    run = drive_turn(
        harness,
        "Set up the project scaffold.",
        [True, True, True, True],
        leg_timeout=120.0,
    )
    writes = [c for c in run.cycles if c.tool == "file_write"]
    assert len(writes) == 2, _tools(run)
    assert writes[0].gate_id != writes[1].gate_id, (
        "two file_write pauses shared one gate id"
    )


def test_denial_does_not_end_the_turn(harness: Harness) -> None:
    """Plan §7: "Denial does not automatically mean the whole turn failed."

    The layout fixture denies step 2 on purpose. The turn must still pause
    for steps 3 and 4 and still finish.
    """
    run = drive_turn(
        harness,
        "Set up the project scaffold.",
        [True, False, True, True],
        leg_timeout=120.0,
    )
    assert len(run.cycles) == 4, (
        f"a denial cut the turn short: {_tools(run)}"
    )
    assert run.cycles[1].decision == "deny"
    assert run.cycles[1].ack.get("approved") is False, run.cycles[1].ack
    assert run.finished, "the turn did not finish after a denial"


def test_approved_tools_actually_execute(harness: Harness) -> None:
    """Approval is not a UI state change.

    An approved ``file_write`` really writes, inside the isolated data
    directory. Without this the harness could pass while the resume
    stopped short of execution, and "Approved" would mean nothing — which
    is the decision/execution conflation plan §3 separates.

    This is also the only test that notices whether the harness has a
    workspace at all. ``kazma_core/tools/file_write.py`` writes "within
    the agent workspace" and reports a refusal by RETURNING
    ``"Error: ..."`` rather than raising — so a refused write is logged
    by the worker as ``error=False`` and the turn sails on having
    written nothing.

    (2026-09-20: it did exactly that for every approved write in this
    harness. ``resolve_active_root()`` resolved to the operator's own
    checkout, because the WorkspaceStore bootstraps the working
    directory when it has no rows and that outranks ``KAZMA_WORKSPACE``.
    The scripted paths were outside it and were all refused. This test
    passed anyway, on a file an earlier test had left in the
    module-scoped harness's shared directory. Not the approve guard —
    it failed identically with ``KAZMA_GATE_REGISTRY=0``.)
    """
    script = four_gate_script(harness.workspace)
    target = script.steps[0].args["path"]
    run = drive_turn(
        harness,
        "Set up the project scaffold.",
        [True, True, True, True],
        leg_timeout=120.0,
    )
    assert run.finished

    assert os.path.isfile(target), (
        f"the approved file_write never ran: {target} does not exist. "
        "What IS under the isolated tree: "
        + repr(sorted(
            os.path.relpath(os.path.join(r, f), harness.workspace)
            for r, _d, fs in os.walk(harness.workspace) for f in fs
        )[:40])
    )
    assert os.path.getsize(target) > 0, (
        f"{target} was created empty; the write was announced but the "
        "content never landed"
    )
    assert os.path.isfile(os.path.join(harness.workspace, "src", "index.js"))
    assert not os.path.exists(os.path.join(harness.workspace, "src", "old.js"))


def test_failed_mutator_stops_before_followup_fixture_actions(
    harness: Harness, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An approved tool failure cannot be hidden by the scripted final answer.

    The failure comes AFTER the command started: an allowed command whose run
    times out. "npm init -y" no longer serves -- since 2026-10-18 a command
    the policy refuses is refused before anything runs, an ordinary error
    the turn carries on from (agent/tool_refusal), and this test failed from
    then on (found by bisecting, 2026-10-20)."""
    import subprocess

    from kazma_core.security import process_budget

    async def times_out(args, **_kw):
        raise subprocess.TimeoutExpired(args, 30)

    monkeypatch.setattr(process_budget, "run_bounded_async", times_out)
    harness.script.steps[1].args = {"command": "git --version"}
    run = drive_turn(harness, "Set up the project scaffold.", [True] * 4, leg_timeout=120.0)
    assert _tools(run) == ["file_write", "shell_exec"]
    assert run.finished
    # The turn ends on the plain unknown-outcome answer, in the person's
    # language (12 Dec; it ended on the journal's English note before).
    from kazma_ui.i18n import t

    assert t("task.unknown_outcome.unknown", "en") in run.final_answer()
    assert "shell_exec" in run.final_answer()
    assert "Scaffold ready" not in run.final_answer()
    assert not os.path.exists(os.path.join(harness.workspace, "src", "index.js"))


def test_persisted_row_carries_the_protocol_contract(harness: Harness) -> None:
    """What ``/messages`` returns is what a refresh has to rebuild from.

    ``UNIFIED_TURN_BLOCK.md`` §6 lists what a turn record must carry. Unit
    tests assert each field in isolation; this asserts they all survive a
    real turn through the real routes, which is where a field gets dropped
    by a serializer nobody thought about.
    """
    from tests.e2e._unified_turn_harness import api_client

    run = drive_turn(
        harness,
        "Set up the project scaffold.",
        [True, True, True, True],
        leg_timeout=120.0,
    )
    assert run.finished

    with api_client(harness.base) as client:
        resp = client.get(
            f"{harness.base}/api/chat/sessions/{run.session_id}/messages",
            timeout=30.0,
        )
        assert resp.status_code == 200, resp.status_code
        messages = resp.json()

    assistant = [m for m in messages if m.get("role") == "assistant"]
    assert assistant, "the finished turn is not in the transcript"
    row = assistant[-1]

    assert str(row.get("turn_id") or "").strip(), "no stable turn id"
    assert int(row.get("rev") or 0) > 0, (
        "the durable row carries no revision, so a late snapshot cannot be "
        "told from a current one (invariant U05)"
    )
    assert int(row.get("schema") or 0) >= 2, (
        f"row written at schema {row.get('schema')!r}"
    )

    gates = [p for p in (row.get("parts") or []) if p.get("type") == "hitl"]
    assert len(gates) == 4, (
        f"four pauses persisted as {len(gates)} gate parts"
    )
    assert len({p.get("interrupt_id") for p in gates}) == 4, (
        "gate identities collapsed in storage"
    )

    rows = row.get("activity") or []
    assert rows, "the turn persisted no activity at all"
    tool_rows = [r for r in rows if r.get("kind") == "tool"]
    assert tool_rows, (
        "the turn ran tools and persisted none of them. Until Phase 1c the "
        "terminal write built parts from text and the HITL payload only, so "
        "'thoughts remain available after the final answer' (requirement 3) "
        "had nothing behind it for tool activity."
    )
    assert all(str(r.get("id") or "").startswith("tool#") for r in tool_rows), (
        "a persisted tool row is not keyed by its call id, so a reload "
        "would re-key it and the renderer would rebuild the row"
    )
    assert all(str(r.get("id") or "").strip() for r in rows), (
        "an activity row has no stable id, so the renderer cannot keep it "
        "expanded across an update (plan §3)"
    )
    assert len({r["id"] for r in rows}) == len(rows), (
        "two activity rows share an id"
    )


def test_gates_are_registered_and_settled(harness: Harness) -> None:
    """Every pause left a registry row, and none is still pending.

    The gate registry is the decision authority (AGENTS.md §30). A finished
    turn with a pending row would keep the turn open forever
    (``turn_runtime.close_turn``), and a pause with no row is the
    unregistered-gate class the bridge backfills.
    """
    from kazma_core.safety.hitl_gates import gate_for, live_gates

    run = drive_turn(
        harness,
        "Set up the project scaffold.",
        [True, True, True, True],
        leg_timeout=120.0,
    )
    assert run.finished
    for gate_id in run.gate_ids:
        row = gate_for(gate_id)
        assert row is not None, (
            f"gate {gate_id} paused the graph but left no registry row"
        )
        assert getattr(row, "state", "") != "pending", (
            f"gate {gate_id} is still pending after the turn finished"
        )
    # ``live_gates`` is the non-terminal query close_turn consults. A row
    # left in it after a finished turn is the "turn stays open forever"
    # condition, so emptiness here is the assertion, not an accident of the
    # query's scope.
    assert live_gates(run.thread_id) == [], (
        "the finished turn left a non-terminal gate row behind"
    )


def _slow_segment_tail(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold every segment open for a second after it journals its gate.

    The turn totals are read after the approval card is journaled; a slow
    read keeps the segment's task running while the card is on screen. The
    sleep runs in the worker thread the read already uses.
    """
    import time

    from kazma_ui import turn_usage

    real = turn_usage.turn_totals

    def slow(*args: object, **kwargs: object) -> object:
        time.sleep(1.0)
        return real(*args, **kwargs)

    monkeypatch.setattr(turn_usage, "turn_totals", slow)


def test_an_approve_sent_as_the_card_appears_is_taken(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A click on a card the human can see is a decision, however fast.

    The segment that shows a gate finishes AFTER it journals the card (the
    turn's totals, the reply's save), and until its task ends the thread
    counts as running. The approve route refused every decision in that
    window as "no longer pending" over a gate that was pending -- the button
    did nothing. The lifecycle job caught it on 2026-10-01, once the route's
    own checks became faster than that tail. Every approval here is sent the
    moment its card arrives, inside a tail held open for a second.
    """
    _slow_segment_tail(monkeypatch)
    run = drive_turn(
        harness, "Set up the project scaffold.", [True, True, True, True],
        leg_timeout=120.0,
    )
    assert run.finished
    assert [c.ack.get("_status") for c in run.cycles] == [200] * len(run.cycles)


def test_the_tail_window_is_real(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """Negative control: without the wait, the same turn's approvals are refused."""
    from kazma_ui.routes_direct import misc

    async def refuse(_thread_id: str, timeout: float = 0.0) -> bool:
        return False

    _slow_segment_tail(monkeypatch)
    monkeypatch.setattr(misc, "_await_segment_tail", refuse)
    with pytest.raises(AssertionError, match="no longer pending"):
        drive_turn(
            harness, "Set up the project scaffold.", [True, True, True, True],
            leg_timeout=120.0,
        )
