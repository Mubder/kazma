"""Every page script that sets the interface language saves it on the account.

The language is kept on the person's account (``spaces.account_language``)
so it follows them to another browser. The Setup guide's own switch wrote
only the ``kazma-lang`` cookie and localStorage (the review of 5 Dec, L1):
the choice made there stayed in that browser. Every script or template that
writes the cookie now goes through ``kazmaSaveLanguage``
(``modules/components.js`` ``saveLanguage``), or is declared below with why
it may not.

Enumerated from the source: any file under ``static/js`` or ``templates``
that writes ``kazma-lang=`` into ``document.cookie``. Negative control: a
planted writer that does not save is caught.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "kazma-ui" / "kazma_ui"

#: path under kazma_ui -> why it writes the cookie without saving it.
DECLARED: dict[str, str] = {
    "static/js/modules/components.js": "it is the helper itself (saveLanguage): it saves",
    "static/js/sign_in_language.js": "the sign-in and invitation pages: nobody is signed in yet; the "
    "sign-in that follows saves a choice pressed there (page_language, the review's L5)",
}

_WRITE = re.compile(r"""document\.cookie\s*=\s*['"]kazma-lang=""")
_SAVES = re.compile(r"kazmaSaveLanguage\s*\(")


def unsaved_writers(sources: dict[str, str]) -> list[str]:
    return sorted(rel for rel, text in sources.items()
                  if _WRITE.search(text) and not _SAVES.search(text) and rel not in DECLARED)


def _sources() -> dict[str, str]:
    files = sorted((UI / "static" / "js").rglob("*.js")) + sorted((UI / "templates").rglob("*.html"))
    return {p.relative_to(UI).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in files if not p.name.endswith(".min.js")}


def test_every_language_cookie_writer_saves_the_choice() -> None:
    assert unsaved_writers(_sources()) == []


def test_every_declaration_still_writes_the_cookie() -> None:
    sources = _sources()
    stale = [rel for rel in DECLARED if not _WRITE.search(sources.get(rel, ""))]
    assert stale == []


def test_the_writers_are_found() -> None:
    writers = {rel for rel, text in _sources().items() if _WRITE.search(text)}
    assert {"static/js/setup_guide.js", "static/js/modules/components.js",
            "static/js/sign_in_language.js"} <= writers, writers


def test_negative_control_a_writer_that_does_not_save_is_caught() -> None:
    sources = dict(_sources())
    sources["static/js/planted.js"] = (
        "function setLang(next) {\n"
        "  document.cookie = 'kazma-lang=' + next + ';path=/';\n"
        "  window.location.reload();\n}\n")
    assert unsaved_writers(sources) == ["static/js/planted.js"]
    # The Setup guide's switch as it shipped (f55ff0896) is caught too.
    shipped = ("setLang(next) {\n  try { localStorage.setItem('kazma-lang', next); } catch (e) {}\n"
               "  document.cookie = 'kazma-lang=' + next + ';path=/;max-age=31536000';\n"
               "  window.location.reload();\n}\n")
    assert unsaved_writers({"static/js/setup_guide.js": shipped}) == ["static/js/setup_guide.js"]
