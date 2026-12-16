"""A button shows one icon.

The Knowledge page's Refresh buttons drew the refresh icon and the word
"↻ Refresh", so each had two; the Swarm history's Prev and Next had a drawn
chevron beside an arrow in the word (and in Arabic the two pointed opposite
ways). A symbol at either end of a button's word is its icon: no drawn one
stands beside it.

Held on every template, in both languages, and on the words the Knowledge
page's script puts on its buttons. Controls: the old buttons are caught.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path

import pytest

from kazma_ui.i18n import TRANSLATIONS

UI = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui"
KNOWLEDGE = UI / "templates" / "knowledge_base.html"

_BUTTON = re.compile(r"<(button|a)\b(?:\"[^\"]*\"|'[^']*'|[^>\"'])*>((?:(?!</\1>).)*)</\1>", re.S)
_ICON = re.compile(r"KazmaIcons|<svg|class=\"[^\"]*\bki\b")
_KEY = re.compile(r"\bt\('([a-z0-9_.]+)'")


def _drawn_in_words(text: str) -> bool:
    """Whether *text* begins or ends with a symbol (an arrow, a plus, an emoji)."""
    text = text.strip()
    return bool(text) and any(unicodedata.category(c) in ("So", "Sm", "Sk") for c in (text[0], text[-1]))


def _script_words(template: str) -> dict[str, str]:
    """``lib._t_x`` -> the catalog key the Knowledge page shows there."""
    script = (UI / "static" / "js" / "kb.js").read_text(encoding="utf-8")
    named = dict(re.findall(r"^\s*(\w+): \{\{ t\('([a-z0-9_.]+)'\)", template, re.M))
    return {field: named[name] for field, name in re.findall(r"^\s*(_t_\w+): S\.(\w+)", script, re.M) if name in named}


def two_icons(template: str, words: dict[str, str] | None = None) -> Iterator[str]:
    """The keys of *template*'s buttons whose word brings a symbol beside a drawn icon."""
    for _tag, inner in _BUTTON.findall(template):
        if not _ICON.search(inner):
            continue
        keys = _KEY.findall(inner) + [(words or {})[f] for f in re.findall(r"lib\.(_t_\w+)", inner) if f in (words or {})]
        for key in keys:
            entry = TRANSLATIONS.get(key, {})
            if any(_drawn_in_words(str(entry.get(lang) or "")) for lang in ("en", "ar")):
                yield key


def test_no_button_shows_two_icons() -> None:
    found = []
    for page in sorted((UI / "templates").rglob("*.html")):
        source = page.read_text(encoding="utf-8")
        found += [f"{page.name}: {key}" for key in two_icons(source, _script_words(source) if page == KNOWLEDGE else None)]
    assert found == []


def test_the_knowledge_buttons_are_read() -> None:
    """The instrument: the words the script puts on the buttons are found."""
    words = _script_words(KNOWLEDGE.read_text(encoding="utf-8"))
    assert words["_t_refresh"] == "knowledge.refresh_lib" and len(words) >= 8, words


@pytest.mark.parametrize("button", [
    """<button @click="a()"><span class="ki" data-icon="x"></span> {{ t('swarm.next') }}</button>""",
    """<button :disabled="a > b" class="btn"><span class="ki" x-html="KazmaIcons.get('refresh')"></span>
       <span x-text="lib._t_refresh"></span></button>""",
])
def test_control_an_icon_beside_a_symbol_is_caught(button: str, monkeypatch) -> None:
    monkeypatch.setitem(TRANSLATIONS, "knowledge.refresh_lib", {"en": "↻ Refresh", "ar": "↻ تحديث"})
    assert list(two_icons(button, {"_t_refresh": "knowledge.refresh_lib"})) != []


def test_control_one_icon_passes() -> None:
    assert list(two_icons("""<button>{{ t('swarm.next') }}</button>
                             <button><span class="ki"></span> {{ t('knowledge.refresh') }}</button>""")) == []
