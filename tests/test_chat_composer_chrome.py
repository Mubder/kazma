"""Composer chrome: grouped capacity bar + quiet metrics (no gold)."""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CHAT_HTML = _ROOT / "kazma-ui" / "kazma_ui" / "templates" / "chat.html"
_CHAT_JS = _ROOT / "kazma-ui" / "kazma_ui" / "static" / "js" / "chat.js"
_CSS = _ROOT / "kazma-ui" / "kazma_ui" / "static" / "css" / "kazma.css"


def test_capacity_bar_is_grouped_not_loose_pills() -> None:
    html = _CHAT_HTML.read_text(encoding="utf-8")
    assert 'class="composer-chrome"' in html
    assert 'class="capacity-group"' in html
    assert 'class="capacity-reset"' in html
    assert "capacity-pill-power" not in html
    assert "session-metrics" in html


def test_active_pills_use_muted_danger_not_gold() -> None:
    css = _CSS.read_text(encoding="utf-8")
    cap = css.split(".capacity-pill.is-on")[1].split(".capacity-reset")[0]
    assert "var(--danger)" in cap
    assert "#ca8a04" not in cap
    assert "#a16207" not in cap
    assert "#fff8e1" not in cap
    # Unrestricted must not look permanently on.
    assert "capacity-pill-power" not in html_power_block(css)


def html_power_block(css: str) -> str:
    if ".capacity-pill-power {" not in css:
        return ""
    return css.split(".capacity-pill-power")[1].split("}", 1)[0]


def test_metrics_share_button_row_and_shape() -> None:
    html = _CHAT_HTML.read_text(encoding="utf-8")
    css = _CSS.read_text(encoding="utf-8")
    js = _CHAT_JS.read_text(encoding="utf-8")
    assert 'class="capacity-group session-metrics"' in html
    assert "capacity-stat" in html
    assert ".session-metrics" in css
    assert "margin-inline-start: auto" in css.split(".session-metrics")[1][:80]
    assert "flex-wrap: wrap" in css.split(".capacity-bar {")[1][:160]
    assert ".capacity-bar .session-metrics" in css
    assert "flex: 1 0 100%" in css
    assert ".char-badge.is-empty { display: none; }" in css.replace("\n", " ")
    assert "formatCompactCount" in js
    # The unit and the word for an estimate are the reader's language's
    # (CHAT_I18N); tests/js/test_context_badge.js runs the badge.
    assert "formatCompactCount(sent) + ' ' + ti('ctx_unit', 'ctx')" in js
    assert "tiFmt('ctx_estimate', '~{n} estimated'" in js
    assert "charBadge.hidden = n === 0" in js
    assert "YOLO' : 'HITL'" not in js


def test_session_metrics_live_in_visible_capacity_row() -> None:
    """Desktop from 821 px keeps the full row. Phones keep the same visible metrics.
    Operator decision 2026-08-27: the usage counters (cost/tokens/context)
    sit in the always-visible capacity row under the composer — not tucked
    behind a ⋯ details popover (which previously hid them)."""
    html = _CHAT_HTML.read_text(encoding="utf-8")
    metrics_at = html.find('class="capacity-group session-metrics"')
    bar_at = html.find('id="capacity-bar"')
    assert 0 <= bar_at < metrics_at, "metrics must live inside the visible capacity-bar"
    assert "<details" not in html, "no details popover may wrap the composer metrics"


def _capacity_paths(source: str, html: str) -> set[str]:
    """Every template command uses one delegated path with an empty payload."""
    import re

    from tests._js_source import js_function_body

    buttons = re.findall(r"<button\b[^>]*\bdata-cap=\"[^\"]+\"[^>]*>", html)
    commands = set(re.findall(r'\bdata-cap="([^"]+)"', html))
    commands.update(re.findall(r'\bdata-off-command="([^"]+)"', html))
    assert commands and len(buttons) == html.count("data-cap=")
    for button in buttons:
        assert not re.search(r"(?:onclick|@click|x-on:click)\b", button)
    binding = js_function_body(source, "function bindCapacityBar()")
    dispatch = js_function_body(source, "function _dispatchChat(")
    assert "closest('[data-cap]')" in binding
    assert "_dispatchChat(cap, { commandOnly: true })" in binding
    for path in (binding, dispatch, js_function_body(source, "function _showOutgoing(")):
        assert not re.search(
            r"inputEl\.value\s*=|\b(?:pendingText\w*|pendingUploads|clearPendingAttachments"
            r"|_clearComposer|sendMessage)\b", path
        ), commands
    return commands


def test_capacity_commands_never_consume_the_composer() -> None:
    import pytest

    from tests._template_english import template_english

    source = _CHAT_JS.read_text(encoding="utf-8")
    html = template_english(_CHAT_HTML)
    commands = _capacity_paths(source, html)
    assert {"/long on", "/long off", "/plan off", "/yolo off", "/unrestricted off"} <= commands
    for planted in ("inputEl.value = cap;", "var files = pendingUploads;", "var file = pendingText;"):
        with pytest.raises(AssertionError):
            _capacity_paths(source.replace("_dispatchChat(cap,", planted + "\n      _dispatchChat(cap,"), html)
