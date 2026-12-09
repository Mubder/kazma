"""An underscore inside a word is never emphasis (live burn-in, 2026-12-09).

Telegram showed a diagnostic table's ``config_read ×3 ... agent.max_iterations``
as ``configread ... maxiterations`` with the text between in italics: the
Markdown converter opened ``_`` emphasis inside a word. CommonMark never does
that for ``_``. The document renderer had the same rule. The class gate:
every underscore-emphasis pattern in the product carries the word-boundary
guard.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_NAMES = "config_read ×3 agent.max_iterations task_runtime chat_reasoning snake__case__name"


def test_telegram_keeps_names_and_still_styles_words():
    from kazma_gateway.telegram_format import md_to_tg_html

    html = md_to_tg_html(_NAMES)
    assert "<i>" not in html and "<b>" not in html, html
    for name in ("config_read", "agent.max_iterations", "task_runtime", "chat_reasoning", "snake__case__name"):
        assert name in html, name
    assert md_to_tg_html("an _italic_ word") == "an <i>italic</i> word"
    assert md_to_tg_html("__bold__ text") == "<b>bold</b> text"
    assert md_to_tg_html("_كلمة_ و config_read") == "<i>كلمة</i> و config_read"
    assert md_to_tg_html("*star* a*b*c") == "<i>star</i> a<i>b</i>c"


def test_documents_keep_names_and_still_style_words():
    from kazma_core.documents.rich_render import _inline_spans

    spans = _inline_spans(_NAMES)
    assert all(style is None for _text, style in spans), spans
    assert "".join(text for text, _style in spans) == _NAMES
    styled = _inline_spans("an _italic_ word and __bold__")
    assert ("italic", "i") in styled and ("bold", "b") in styled, styled


def _unguarded(source: str) -> list[str]:
    """Underscore-emphasis patterns in *source* without the word guard."""
    found = []
    for m in re.finditer(r"\(\?<!_\)_\(\?!_\)|(?<![\]\w])__\(\.\+\?\)__", source):
        found.append(m.group(0))
    return found


def test_no_underscore_emphasis_pattern_lacks_the_word_guard():
    """Every pattern that styles ``_x_`` or ``__x__`` is guarded by
    ``(?<![\\w_])``. The old patterns are caught (the control)."""
    old = r'_ITALIC_RE = re.compile(r"(?<!_)_(?!_)([^_\n]+?)(?<!_)_(?!_)")' + "\n" + r'r"\*\*(.+?)\*\*|__(.+?)__|"'
    assert len(_unguarded(old)) == 3
    raw = subprocess.check_output(
        ["git", "ls-files", "-z", "kazma-core", "kazma-gateway", "kazma-ui", "kazma-tui", "kazma-cli", "kazma-skills"],
        cwd=ROOT,
    )
    bad = []
    for name in raw.decode().split("\0"):
        if not name.endswith(".py") or "/tests/" in name or "_tests/" in name:
            continue
        hits = _unguarded((ROOT / name).read_text(encoding="utf-8", errors="replace"))
        bad.extend(f"{name}: {h}" for h in hits)
    assert bad == []
