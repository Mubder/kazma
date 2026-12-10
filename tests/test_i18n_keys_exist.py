"""Every catalog key a page names exists, in English and Arabic (2026-09-28).

A template's ``t('memory.pg.x')`` for a key the catalog does not have shows
the raw key in every language; a script's ``tOr('settings.x', 'English')`` or
``kazmaT('chat.x', 'English')`` shows English to an Arabic reader. Both
happened on the live install (``workspace.bookmark_title``,
``x_studio.refresh``, a Knowledge heading whose ``| default`` never applied),
and nothing caught them: the catalog tests (``tests/test_i18n.py``) check that
each KEY has both languages, not that each key a page USES is a key.

Held from the sources: every call in a template or a page script whose first
argument is a whole key of one of the catalog's namespaces --
``t('ns.key')``, ``tOr('ns.key', ...)``, ``_k('ns.key', ...)`` whatever the
helper is called -- names a key the catalog has, in English and Arabic. A key
built at run time (``'settings.category_' + name``) is not a whole literal
and is not checked. Negative control: a synthetic use of a missing key is
caught.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"

# helper('ns.key' ...) with the literal complete: a comma or ")" follows.
_CALL = re.compile(
    r"""(?<![\w$])([A-Za-z_$][\w$]*)\(\s*(['"])([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+)\2\s*[,)]"""
)
# A plural's key is the base of its six CLDR forms (``chat.count_tools`` ->
# ``chat.count_tools.one`` ...); tests/test_chat_i18n_bridge.py holds the
# chat's, tests/test_kazma_count.py every ``kazmaCount`` key's.
_PLURAL_HELPERS = {"plural_forms", "t_plural", "tiCount", "kazmaCount"}
_FILE_SUFFIXES = {"js", "css", "html", "json", "py", "md", "png", "svg", "txt", "yaml", "yml", "db"}


def _sources() -> list[tuple[str, str]]:
    out = []
    for path in sorted((UI / "templates").rglob("*.html")):
        out.append((str(path.relative_to(REPO)), path.read_text(encoding="utf-8")))
    for path in sorted((UI / "static" / "js").rglob("*.js")):
        if path.name.endswith(".min.js") or "vendor" in path.parts or "codemirror" in path.parts:
            continue
        out.append((str(path.relative_to(REPO)), path.read_text(encoding="utf-8")))
    return out


def used_keys(text: str, namespaces: set[str]) -> set[str]:
    keys = set()
    for m in _CALL.finditer(text):
        if m.group(1) in _PLURAL_HELPERS:
            continue
        key = m.group(3)
        if key.split(".", 1)[0] not in namespaces:
            continue
        if key.rsplit(".", 1)[-1] in _FILE_SUFFIXES or key.endswith("_"):
            continue
        keys.add(key)
    return keys


def missing(sources: list[tuple[str, str]], translations: dict) -> list[str]:
    namespaces = {k.split(".", 1)[0] for k in translations}
    out = []
    for name, text in sources:
        for key in sorted(used_keys(text, namespaces)):
            entry = translations.get(key)
            if not entry:
                out.append(f"{name}: {key} is not in the catalog")
            elif not entry.get("en") or not entry.get("ar"):
                out.append(f"{name}: {key} lacks English or Arabic")
    return out


def test_every_key_a_page_names_is_in_the_catalog() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    sources = _sources()
    assert len(sources) > 40, [n for n, _ in sources]
    problems = missing(sources, TRANSLATIONS)
    assert not problems, f"{len(problems)} keys a page names are missing:\n  " + "\n  ".join(problems)


def test_the_scan_sees_the_helpers_pages_use() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    namespaces = {k.split(".", 1)[0] for k in TRANSLATIONS}
    seen = set()
    for _name, text in _sources():
        seen |= used_keys(text, namespaces)
    # Keys named through different helpers in different places (the third
    # through ``{{ t('...') | safe }}``; the Memory page's own such key went
    # with its rework, 2026-11-19).
    for key in ("memory.console.expand_all", "settings.proxy_saved", "replay.about_browse"):
        assert key in seen, key


def test_negative_control_a_missing_key_is_caught() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    sources = [
        ("synthetic.html", "<p>{{ t('memory.pg.no_such_key_2026') }}</p>"),
        ("synthetic.js", "showToast(_k('settings.no_such_key_2026', 'Saved'), 'success');"
                         " tOr('settings.category_' + name, name); _mtData('memory.console.ptype_', v);"
                         " load('memory.js'); t('chat.thinking'); plural_forms('chat.count_tools');"),
    ]
    assert missing(sources, TRANSLATIONS) == [
        "synthetic.html: memory.pg.no_such_key_2026 is not in the catalog",
        "synthetic.js: settings.no_such_key_2026 is not in the catalog",
    ]


# ── Every t('...') literal in a template, whatever its shape (2026-12-04) ──
#
# The scan above checks only a dotted key of a known namespace. A rename that
# turned ``t('ide.chat')`` into ``t('ide-chat')`` (the resizable columns'
# ids) passed it: a dashed key is no key's shape, so it was never read, and
# the IDE's Chat button and the Swarm workers tile showed the raw text in
# both languages. Inside a Jinja expression (``{{ ... }}``, ``{% ... %}``)
# ``t`` is the catalog's call and nothing else, so EVERY literal it is given
# there is held here. An Alpine expression's ``t()`` is a component's own
# helper (x_datasets' ``t('reviewed')`` prefixes its namespace), and a
# script's comment is not a call: both are outside Jinja and not read.

_TEMPLATE_T = re.compile(r"""(?<![\w$.])t\(\s*(['"])([^'"\n]+)\1\s*[,)]""")


_JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}", re.S)


def template_t_literals(text: str) -> list[str]:
    """Every whole literal a template's Jinja expressions pass to ``t(...)``."""
    return [m.group(2) for block in _JINJA.findall(text) for m in _TEMPLATE_T.finditer(block)]


def missing_template_literals(sources: list[tuple[str, str]], translations: dict) -> list[str]:
    out = []
    for name, text in sources:
        if not name.endswith(".html"):
            continue
        for key in sorted(set(template_t_literals(text))):
            entry = translations.get(key)
            if not entry:
                out.append(f"{name}: t({key!r}) is not in the catalog")
            elif not entry.get("en") or not entry.get("ar"):
                out.append(f"{name}: t({key!r}) lacks English or Arabic")
    return out


def test_every_t_literal_in_a_template_is_in_the_catalog() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    sources = _sources()
    seen = sum(len(template_t_literals(t)) for n, t in sources if n.endswith(".html"))
    assert seen > 1000, seen
    problems = missing_template_literals(sources, TRANSLATIONS)
    assert not problems, f"{len(problems)} t() literals name no key:\n  " + "\n  ".join(problems)


def test_negative_control_a_dashed_template_key_is_caught() -> None:
    from kazma_ui.i18n import TRANSLATIONS

    sources = [("synthetic.html", "<button>{{ t('ide-chat') }}</button>"
                                  "<div>{{ t('swarm-workers') }}</div><p>{{ t('ide.chat') }}</p>"
                                  "<i>{{ KazmaIcons.t('x-y') }}</i>"
                                  "<small x-text=\"t('reviewed')\"></small>"
                                  "{% set label = t('no-such-key') %}")]
    assert missing_template_literals(sources, TRANSLATIONS) == [
        "synthetic.html: t('ide-chat') is not in the catalog",
        "synthetic.html: t('no-such-key') is not in the catalog",
        "synthetic.html: t('swarm-workers') is not in the catalog",
    ]
