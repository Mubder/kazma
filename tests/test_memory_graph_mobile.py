"""Memory graph inspect sheet stays compact on phones."""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_JS = _ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "memory_console.js"
_CSS = _ROOT / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css"
_HTML = _ROOT / "kazma-ui" / "kazma_ui" / "templates" / "components" / "memory_console.html"
_MAP_JS = _ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "memory_map.js"


def test_inspect_uses_sheet_class_not_always_on_canvas() -> None:
    html = _HTML.read_text(encoding="utf-8")
    assert 'id="v2g-inspect"' in html
    assert 'class="v2g-inspect"' in html
    assert "hidden" in html.split('id="v2g-inspect"', 1)[1].split(">", 1)[0]
    # Old overlay filled 88vw × 45% of the canvas
    assert "88vw" not in html
    assert "max-height: 45%" not in html


def test_inspect_css_is_a_phone_bottom_sheet() -> None:
    css = _CSS.read_text(encoding="utf-8")
    assert ".v2g-inspect {" in css
    assert "max-height: min(36vh, 220px)" in css
    assert "backdrop-filter: none" in css
    assert "#v2g-tooltip { display: none !important; }" in css


def test_inspect_js_closes_and_caps_phone_edges() -> None:
    js = _JS.read_text(encoding="utf-8")
    assert "function _v2gInspectClose()" in js
    assert "function _v2gInspectSet(" in js
    assert "function _v2gIsPhone()" in js
    assert "_v2gInspectClose();" in js
    assert 'edgeLimit = (phone && !_v2gInspectAllEdges) ? 4' in js
    assert "v2g-inspect-more-btn" in js


def idle_loops(map_js: str) -> list[str]:
    """What in the map would keep drawing while nobody does anything.

    The map draws only on a change (Cytoscape) and while an effect a person
    started runs. Since 2026-11-18 it has no idle animation: a "breathing" hub
    and a pulsing ring kept a frame loop running for as long as the page was
    open. The new-facts pulse (the owner's effect 4) beats a bounded number of
    times and rests; the path's flowing dashes run only while a path is shown.
    """
    found = []
    pulse = map_js.split("function startPulse() {", 1)[1].split("\n    }\n", 1)[0]
    if "PULSE_BEATS" not in pulse or "clearInterval(pulseTimer)" not in pulse:
        found.append("the new-facts pulse never rests")
    if "motion()" not in pulse or "document.hidden" not in pulse:
        found.append("the pulse runs with reduced motion or a hidden page")
    path = map_js.split("function pathTap(n) {", 1)[1].split("\n    }\n", 1)[0]
    if "dashTimer = setInterval" in path and "if (motion())" not in path:
        found.append("the path's dashes flow with reduced motion")
    if map_js.count("requestAnimationFrame(") > 2:
        found.append("a frame loop besides Watch it grow")
    return found


def test_the_map_has_no_idle_animation() -> None:
    assert idle_loops(_MAP_JS.read_text(encoding="utf-8")) == []


def test_negative_control_a_pulse_that_never_rests_is_seen() -> None:
    js = _MAP_JS.read_text(encoding="utf-8")
    forever = js.replace("if (pulseLeft <= 0) { clearInterval(pulseTimer); pulseTimer = 0; }", "")
    forever = forever.replace("pulseLeft = PULSE_BEATS;", "pulseLeft = Infinity;")
    assert "the new-facts pulse never rests" in idle_loops(forever.replace("PULSE_BEATS", "BEATS"))
