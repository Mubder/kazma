"""Shared unified-turn fixtures — Python side, plus the cross-language diff.

``docs/plans/UNIFIED_TURN_BLOCK.md`` §6:

    Use shared JSON fixtures to prove Python normalization/serialization and
    JavaScript projection agree. Do not rely on two implementations with
    independently written examples.

Two independently written example sets is how the drift below survived:
``tests/test_turn_document.py`` and ``tests/js/test_turn_document.js`` were
both green while ``legacy_turn_id`` minted a different id in each language.
This module reads the same JSON files as ``tests/js/test_unified_turn_fixtures.js``
and then compares the two projections field by field.

Phase 0 found three divergences this way and Phase 1 closed them: the
``legacy_turn_id`` algorithm, the ``ts`` key on activity rows, and the
unknown-part-type fallback key. ``known_divergences`` remains as the only
sanctioned escape hatch, and it is deliberately loud — a field listed there
is excluded from the agreement check but immediately owned by
:func:`test_recorded_divergence_still_diverges`, which is
``xfail(strict=True)``. Align the two sides and that test XPASSes, the suite
goes red, and the stale record has to be deleted. A divergence cannot be
fixed quietly and it cannot be forgotten.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "unified_turn" / "messages"
JS_DRIVER = ROOT / "tests" / "js" / "test_unified_turn_fixtures.js"


def _fixtures() -> list[dict[str, Any]]:
    out = []
    for path in sorted(FIXTURES.glob("*.json")):
        out.append(json.loads(path.read_text(encoding="utf-8")))
    assert out, f"no fixtures under {FIXTURES}"
    return out


def _project(message: dict[str, Any]) -> dict[str, Any]:
    """The Python projection of one stored assistant row.

    Mirrors ``project()`` in the JavaScript driver. The part key is joined
    with ``":"`` because Python returns a tuple where JavaScript returns the
    equivalent string — see ``tests/fixtures/unified_turn/README.md``.
    """
    from kazma_ui.turn_document import (
        _part_key,
        activity_of,
        hydrate_message,
        text_of,
        _thinking_of,
    )

    hydrated = hydrate_message(message)
    parts = hydrated.get("parts") or []
    return {
        "turn_id": str(hydrated.get("turn_id") or ""),
        "text": text_of(parts),
        "part_keys": [":".join(str(x) for x in _part_key(p)) for p in parts],
        "gates": [
            {
                "interrupt_id": str(p.get("interrupt_id") or ""),
                "tool": str(p.get("tool") or ""),
                "state": str(p.get("state") or ""),
            }
            for p in parts
            if p.get("type") == "hitl"
        ],
        "activity": activity_of(parts),
        # The model's thinking text, drawn apart from the answer.
        "thinking": _thinking_of(parts),
    }


def _project_fixture(fixture: dict[str, Any]) -> dict[str, Any]:
    """:func:`_project` of the fixture's row, plus -- for a fixture that
    carries a ``memory_payload`` -- the ``memory`` part built from it
    (``memory_part``; ``memoryPartOf`` on the JavaScript side)."""
    out = _project(fixture["message"])
    if "memory_payload" in fixture:
        from kazma_ui.turn_document import memory_part

        out["memory_part"] = memory_part(fixture["memory_payload"])
    return out


def _dense(obj: Any) -> Any:
    """Drop null values so the comparison is about content, not about how
    each language spells "absent"."""
    if isinstance(obj, list):
        return [_dense(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _dense(v) for k, v in obj.items() if v is not None}
    return obj


def _js_projections() -> dict[str, Any]:
    node = shutil.which("node")
    if not node:  # pragma: no cover - CI always has node
        pytest.skip("node not available")
    assert JS_DRIVER.is_file(), JS_DRIVER
    proc = subprocess.run(
        [node, str(JS_DRIVER), "--emit"],
        capture_output=True,
        # Explicit UTF-8, not the locale. On Windows the default is cp1252,
        # which cannot decode the Arabic fixture: subprocess swallowed the
        # UnicodeDecodeError in its reader thread and handed back
        # ``stdout=None``, so the comparison failed with a TypeError instead
        # of a diff. A cross-language check for an Arabic-first product
        # cannot be ASCII-only.
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.parametrize("fixture", _fixtures(), ids=lambda f: f["name"])
def test_python_projection_matches_fixture(fixture: dict[str, Any]) -> None:
    """The Python normalizer produces what the shared fixture declares."""
    got = _dense(_project_fixture(fixture))
    diverged = {d["field"] for d in fixture.get("known_divergences", [])}
    for field, want in fixture["expect"].items():
        if field in diverged:
            continue
        assert got[field] == _dense(want), (
            f"{fixture['name']}.{field}: Python projection does not match "
            f"the shared fixture"
        )


def test_javascript_driver_self_check() -> None:
    """The JavaScript side agrees with the same files, under bare node."""
    node = shutil.which("node")
    if not node:  # pragma: no cover - CI always has node
        pytest.skip("node not available")
    proc = subprocess.run(
        [node, str(JS_DRIVER)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize("fixture", _fixtures(), ids=lambda f: f["name"])
def test_python_and_javascript_agree(fixture: dict[str, Any]) -> None:
    """The two implementations project the same row the same way.

    This is the test the drift needed. A field listed in the fixture's
    ``known_divergences`` is excluded here and owned by
    :func:`test_recorded_divergence_still_diverges` instead — excluding it
    silently would be the same mistake one layer down.
    """
    js_all = _js_projections()
    name = fixture["name"]
    assert name in js_all, f"JavaScript driver did not project {name}"
    py = _dense(_project_fixture(fixture))
    js = _dense(js_all[name])
    diverged = {d["field"] for d in fixture.get("known_divergences", [])}
    for field in sorted(set(py) | set(js)):
        if field in diverged:
            continue
        assert py.get(field) == js.get(field), (
            f"{name}.{field}: Python and JavaScript disagree\n"
            f"  python:     {py.get(field)!r}\n"
            f"  javascript: {js.get(field)!r}"
        )


_DIVERGENCES = [
    (fx["name"], d)
    for fx in _fixtures()
    for d in fx.get("known_divergences", [])
]


@pytest.mark.skipif(
    bool(_DIVERGENCES), reason="recorded divergences remain; see the test below"
)
def test_no_recorded_divergences_remain() -> None:
    """Phase 1 aligned both implementations; nothing is excluded any more.

    Kept rather than deleted: it is the assertion that the escape hatch is
    empty. A future fixture that adds a ``known_divergences`` entry skips
    this and lights up the strict-xfail below, so an exclusion cannot be
    added quietly.
    """
    assert _DIVERGENCES == []


@pytest.mark.xfail(
    strict=True,
    reason=(
        "A recorded cross-language divergence. When it is aligned this "
        "xfail flips to XPASS and the record must be deleted from the "
        "fixture. It is a removal obligation, never acceptance evidence."
    ),
)
@pytest.mark.parametrize(
    ("name", "divergence"),
    _DIVERGENCES or [pytest.param("", {}, marks=pytest.mark.skip(reason="none"))],
    ids=[n for n, _ in _DIVERGENCES] or ["none"],
)
def test_recorded_divergence_still_diverges(
    name: str, divergence: dict[str, Any]
) -> None:
    """Assert the aligned behavior the recorded divergence currently denies."""
    fixture = next(f for f in _fixtures() if f["name"] == name)
    py = _project_fixture(fixture)
    js = _js_projections()[name]
    field = divergence["field"]
    assert py.get(field) == js.get(field), (
        f"{name}.{field} still diverges ({divergence['cause']})"
    )


def test_layout_fixture_is_the_agreed_scenario() -> None:
    """The agreed layout fixture states the four-gate scenario unambiguously.

    Every layer of the plan — harness, acceptance matrix, convergence oracle,
    browser evidence — points at this one file, so "four requests, one group"
    cannot come to mean four different things in four suites.
    """
    path = (
        ROOT / "tests" / "fixtures" / "unified_turn" / "layout"
        / "four_sequential_gates.json"
    )
    fx = json.loads(path.read_text(encoding="utf-8"))
    assert len(fx["script"]) == 4
    assert len({step["tool"] for step in fx["script"]}) == 3, (
        "the fixture must repeat one tool, or it does not exercise "
        "'repeated identical tool, distinct gate ids'"
    )
    assert [s["decision"] for s in fx["script"]].count("deny") == 1, (
        "one denial is required: denial must not end the turn"
    )
    layout = fx["expect_layout"]
    assert layout["turn_blocks"] == 1
    assert layout["approval_groups"] == 1
    assert layout["approval_rows"] == 4
    assert layout["answer_regions"] == 1
    assert layout["bottom_status_bars"] == 0
    assert layout["activity_collapsed_by_default"] is True
    assert len(fx["expect_rows"]) == 4
    denied = [r for r in fx["expect_rows"] if r["decision"] == "Denied"]
    assert denied and denied[0]["execution"] == "Not run", (
        "decision and execution are separate columns (plan §3)"
    )
