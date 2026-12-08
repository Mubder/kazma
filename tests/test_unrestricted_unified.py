"""``/unrestricted`` chooses the Unrestricted preset and arms YOLO.

The 2026-09-09 live self-check: a 3-turn envelope killed the promise that
unrestricted stayed armed. The preset now stays until ``/unrestricted off``.
YOLO keeps its own expiry (``safety.yolo``). The preset record has no clock,
so a forged expiry does not clear it and does not slide YOLO.
"""

from __future__ import annotations

import time

from kazma_core.agent.capacity_commands import apply_capacity_command
from kazma_core.agent.long_task import consume_long_task_turn, disable_long_task
from kazma_core.agent.task_preset import chat_preset, preset_record
from kazma_core.config_store import get_config_store, reset_config_store
from kazma_core.safety.yolo import disable_yolo, slide_yolo_expiry, yolo_status

import pytest


def _tid(name: str) -> str:
    return f"unr-{name}"


@pytest.fixture(autouse=True)
def _isolated_store(monkeypatch):
    """Fresh volatile ConfigStore per test — no writes to the real settings."""
    monkeypatch.setenv("KAZMA_SECRET", "unrestricted-test-secret")
    reset_config_store()
    yield
    reset_config_store()


def _cleanup(tid: str) -> None:
    disable_long_task(tid)
    disable_yolo(tid, actor="test")


def test_unrestricted_arms_the_preset_and_yolo() -> None:
    tid = _tid("arm")
    r = apply_capacity_command(tid, "/unrestricted", actor="t")
    assert r.handled and r.long_active and r.yolo_active
    assert chat_preset(tid) == "unrestricted"
    raw = preset_record(tid)
    assert raw is not None
    assert set(raw) == {"preset", "actor", "since"}
    assert yolo_status(tid)["active"] is True
    assert yolo_status(tid)["expires_at"] is not None
    _cleanup(tid)


def test_the_preset_stays_armed_across_turns() -> None:
    """2026-09-09: a few follow-up turns must not drop unrestricted."""
    tid = _tid("many-turns")
    apply_capacity_command(tid, "/unrestricted", actor="t")
    for _ in range(10):
        assert consume_long_task_turn(tid) is None
    assert chat_preset(tid) == "unrestricted"
    assert yolo_status(tid)["active"] is True
    _cleanup(tid)


def test_the_preset_has_no_clock_to_slide_yolo() -> None:
    """Negative control: YOLO's expiry is its own. The preset cannot move it."""
    tid = _tid("slide")
    apply_capacity_command(tid, "/unrestricted", actor="t")
    y_before = float(yolo_status(tid)["expires_at"])
    time.sleep(0.05)
    assert consume_long_task_turn(tid) is None
    assert float(yolo_status(tid)["expires_at"]) == y_before
    assert "expires_at" not in (preset_record(tid) or {})
    _cleanup(tid)


def test_a_forged_expiry_does_not_clear_the_preset() -> None:
    """Negative control for the old idle clock: a planted expires_at is ignored."""
    tid = _tid("expire")
    apply_capacity_command(tid, "/unrestricted", actor="t")
    key = f"long_task.{tid}"
    raw = dict(get_config_store().get(key))
    raw["expires_at"] = time.time() - 5
    get_config_store().set(key, raw, category="agent")
    assert consume_long_task_turn(tid) is None
    assert chat_preset(tid) == "unrestricted"
    _cleanup(tid)


def test_unrestricted_off_disables_both() -> None:
    tid = _tid("off")
    apply_capacity_command(tid, "/unrestricted", actor="t")
    r = apply_capacity_command(tid, "/unrestricted off", actor="t")
    assert r.long_active is False
    assert r.yolo_active is False
    assert chat_preset(tid) == "standard"
    _cleanup(tid)


def test_long_does_not_store_a_turn_count() -> None:
    tid = _tid("legacy")
    apply_capacity_command(tid, "/long on", actor="t")
    raw = preset_record(tid)
    assert raw is not None
    assert "remaining_turns" not in raw
    assert chat_preset(tid) == "long"
    disable_long_task(tid)


def test_standalone_yolo_is_not_slid() -> None:
    """A standalone /yolo keeps its OWN clock — slide is not a second writer."""
    tid = _tid("yolo-own")
    from kazma_core.safety.yolo import enable_yolo

    enable_yolo(tid, actor="t")
    yst = yolo_status(tid)
    assert yst["active"] is True
    expires = float(yst["expires_at"])

    slide_yolo_expiry(tid, expires + 9999)
    assert float(yolo_status(tid)["expires_at"]) == expires  # unchanged
    disable_yolo(tid, actor="t")
