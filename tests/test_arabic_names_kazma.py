"""Arabic text names Kazma كاظمه, never in Latin letters.

The owner's rule (14 Dec 2026): Kazma's Arabic name is كاظمه. On the live
install the Arabic pages still said "Kazma" in 378 catalog strings and in
every tab title (15 Dec 2026). A product name that is a name of its own
(Kazma Watch) and technical names (KazmaAI, KazmaEngine...) stay as written.
"""

from __future__ import annotations

import re
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "kazma-ui" / "kazma_ui"

#: The name in Latin letters as a word of its own, outside "Kazma Watch".
_LATIN = re.compile(r"\bKazma\b(?! Watch)")


def latin_names(arabic: str) -> list[str]:
    return [m.group(0) for m in _LATIN.finditer(arabic)]


def test_no_arabic_catalog_text_names_kazma_in_latin() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    found = {key: text for key, langs in TRANSLATIONS.items()
             if latin_names(text := str((langs or {}).get("ar") or ""))}
    assert not found, f"say كاظمه in Arabic: {dict(list(found.items())[:10])}"


def test_no_page_title_spells_the_name() -> None:
    titles = [p.name for p in UI.joinpath("templates").rglob("*.html")
              if re.search(r"\{% block title %\}Kazma\b", p.read_text(encoding="utf-8"))]
    assert not titles, f"use t('shell.brand') in these titles: {titles}"


def test_control_the_latin_name_is_found_and_the_others_are_kept() -> None:
    assert latin_names("يتذكر Kazma محادثاتك") == ["Kazma"]
    assert latin_names("اربط Kazma Watch و KazmaAI و KazmaEngine") == []
