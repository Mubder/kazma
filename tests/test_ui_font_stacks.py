"""Every Kazma draws its text in its own faces, code included (owner, 11 Dec 2026).

The owner saw the "Memory used" lines, and every other row of a turn's steps,
drawn in a plain system font: the rows were in the code stack
(``--font-mono``), and no font in it shipped with Kazma, so Latin fell to the
system's monospace and Arabic to whatever system font had the letters. The
owner's rule: every kind of text, in every install, is in the house faces.
Each part is held here with a negative control that plants the old shape:

- the faces ship with Kazma (``static/fonts``, git-listed, so in every
  install and release): IBM Plex Sans Arabic for text (its Latin too), IBM
  Plex Mono for code, and ``'Kazma Arabic'``, the same Arabic face limited to
  the Arabic letters by ``unicode-range``, for Arabic in code;
- every font stack reaches a shipped face before any font that is not a
  house face, and every code stack names ``'Kazma Arabic'``;
- every page that loads the stylesheets loads ``fonts.css``;
- no stylesheet, template or page script names a font of its own: a family
  is a ``var(--font-...)`` token (or the IDE's ``--ide-cm-font``), or
  ``inherit``;
- a step row is prose (memory used, a thought, a status, an error) and is in
  the text face; only a tool's output (``.step-tool``) is in the code face.

The behaviour, in the real page, English and Arabic:
``tests/e2e/test_memory_row_browser.py::test_memory_lines_and_arabic_code_are_in_kazmas_face``.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from tests.test_ui_color_tokens import parse_css

ROOT = Path(__file__).resolve().parents[1]
UI = "kazma-ui/kazma_ui"
FONTS_CSS = f"{UI}/static/css/fonts.css"
STYLESHEETS = (f"{UI}/static/css/kazma.css", f"{UI}/static/css/kazma.v5.css")

#: The faces every install ships: family -> the letters it is for.
HOUSE_FACES = {"IBM Plex Sans Arabic": "all", "IBM Plex Mono": "all", "Kazma Arabic": "arabic"}

#: The Arabic block the Arabic-only face must cover.
ARABIC_BLOCK = "U+0600-06FF"

#: A font named outside the tokens, with the reason it cannot use them.
LITERAL_FAMILY_ALLOWED = {
    # The memory map's "Save as SVG": a file opened outside the page, which
    # cannot reach the page's tokens or its web fonts.
    (f"{UI}/static/js/memory_console.js", "sans-serif"),
}

_GENERIC = ("monospace", "sans-serif", "serif", "system-ui", "ui-monospace")


def _git(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", *patterns], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.split()
    return sorted(set(out))


def _listed() -> dict[str, str]:
    files = _git(f"{UI}/static/css/*.css", f"{UI}/templates/*.html", f"{UI}/templates/**/*.html",
                 f"{UI}/static/js/*.js", f"{UI}/static/js/**/*.js")
    return {f: (ROOT / f).read_text(encoding="utf-8").replace("\r\n", "\n")
            for f in files if not f.endswith(".min.js")}


def _no_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", " ", text, flags=re.S)


# ── The faces ship with Kazma ──────────────────────────────────────────────


def _covers_below_arabic(ranges: str) -> bool:
    """True when any range reaches below the Arabic block (Latin, digits, Hebrew)."""
    starts = re.findall(r"U\+([0-9A-F?]+)", ranges.upper())
    return any(int(s.replace("?", "0"), 16) < 0x0600 for s in starts)


def declared_faces(fonts_css: str) -> dict[str, list[str]]:
    faces: dict[str, list[str]] = {}
    for block in re.findall(r"@font-face\s*\{([^}]*)\}", _no_comments(fonts_css)):
        fam = re.search(r"font-family\s*:\s*['\"]([^'\"]+)['\"]", block)
        if fam:
            faces.setdefault(fam.group(1), []).append(block)
    return faces


def face_problems(fonts_css: str, existing: set[str]) -> list[str]:
    faces = declared_faces(fonts_css)
    problems = []
    for family, letters in HOUSE_FACES.items():
        blocks = faces.get(family)
        if not blocks:
            problems.append(f"fonts.css declares no {family!r} face")
            continue
        weights = set()
        for block in blocks:
            rng = re.search(r"unicode-range\s*:\s*([^;]+)", block)
            if letters == "arabic":
                if not rng or ARABIC_BLOCK not in rng.group(1).upper():
                    problems.append(f"a {family!r} face has no unicode-range over {ARABIC_BLOCK}")
                if rng and _covers_below_arabic(rng.group(1)):
                    problems.append(f"a {family!r} face covers Latin: {rng.group(1).strip()}")
            elif rng:
                problems.append(f"a {family!r} face is limited to {rng.group(1).strip()}")
            urls = re.findall(r"url\(['\"]?/static/([^'\")]+)", block)
            if not urls:
                problems.append(f"a {family!r} face has no /static/ source")
            for url in urls:
                if f"{UI}/static/{url}" not in existing:
                    problems.append(f"{family!r} src is not a shipped file: /static/{url}")
            w = re.search(r"font-weight\s*:\s*([^;]+)", block)
            weights |= set(re.findall(r"\d{3}", w.group(1))) if w else {"400"}
        for need in ("400", "700"):
            if need not in weights:
                problems.append(f"no {family!r} face at weight {need}")
    return problems


def _shipped() -> set[str]:
    return set(_git(f"{UI}/static/fonts/"))


def test_the_house_faces_ship_with_every_install():
    assert face_problems(_listed()[FONTS_CSS], _shipped()) == []


def test_negative_control_a_missing_or_latin_face_is_caught():
    existing = {f"{UI}/static/fonts/IBMPlexSansArabic-Regular.ttf"}
    latin = ("@font-face { font-family: 'Kazma Arabic'; font-weight: 400 700;"
             " src: url('/static/fonts/IBMPlexSansArabic-Regular.ttf');"
             " unicode-range: U+0000-00FF, U+0600-06FF; }")
    problems = face_problems(latin, existing)
    assert any("covers Latin" in p for p in problems)
    assert any("no 'IBM Plex Mono' face" in p for p in problems)  # code had no house face
    remote = latin.replace("U+0000-00FF, ", "").replace("IBMPlexSansArabic-Regular.ttf", "Missing.ttf")
    assert any("not a shipped file" in p for p in face_problems(remote, existing))


# ── Every stack reaches a house face first ─────────────────────────────────

_STACK = re.compile(r"(--[a-z0-9-]*font[a-z0-9-]*)\s*:\s*([^;{}]+);")


def stack_problems(sources: dict[str, str], faces: dict[str, list[str]]) -> list[str]:
    full = {f for f, letters in HOUSE_FACES.items() if letters == "all" and f in faces}
    problems = []
    for name, text in sources.items():
        if not name.endswith((".css", ".html")):
            continue
        for prop, value in _STACK.findall(_no_comments(text)):
            families = [f.strip().strip("'\"") for f in " ".join(value.split()).split(",")]
            if families[-1] not in _GENERIC:
                continue  # not a stack (a size, a weight, a var() alias)
            for family in families:
                if family in full:
                    break
                if family in _GENERIC:
                    problems.append(f"{name}: {prop} reaches {family} before a shipped face")
                    break
                if not (family.startswith("IBM Plex") or family in HOUSE_FACES):
                    problems.append(f"{name}: {prop} names {family!r} before a shipped face")
                    break
            if families[-1] == "monospace" and "Kazma Arabic" not in families:
                problems.append(f"{name}: {prop} is a code stack without 'Kazma Arabic'")
    return problems


def test_every_font_stack_reaches_a_house_face():
    sources = _listed()
    found = {p for t in sources.values() for p, _ in _STACK.findall(_no_comments(t))}
    assert {"--font-mono", "--font-sans", "--font-arabic", "--ide-cm-font"} <= found  # the reader sees them
    assert stack_problems(sources, declared_faces(sources[FONTS_CSS])) == []


def test_negative_control_the_old_code_stack_is_caught():
    faces = declared_faces(_listed()[FONTS_CSS])
    old = {"x.css": ":root { --font-mono: 'JetBrains Mono', 'SF Mono', 'Fira Code', monospace;"
                    " --font-sans: 'Inter', system-ui, sans-serif; }"}
    problems = stack_problems(old, faces)
    assert any("--font-mono names 'JetBrains Mono'" in p for p in problems), problems
    assert any("--font-mono is a code stack without 'Kazma Arabic'" in p for p in problems), problems
    assert any("--font-sans names 'Inter'" in p for p in problems), problems
    bare = {"y.css": ":root { --font-mono: 'Kazma Arabic', monospace; }"}
    assert any("reaches monospace" in p for p in stack_problems(bare, faces))


# ── Every page loads the faces ─────────────────────────────────────────────

_LINK = re.compile(r"<link[^>]+href=\"/static/css/([a-z0-9.]+\.css)")


def page_problems(sources: dict[str, str]) -> list[str]:
    problems = []
    for name, text in sources.items():
        if not name.endswith(".html"):
            continue
        sheets = _LINK.findall(text)
        if "kazma.css" in sheets and ("fonts.css" not in sheets
                                      or sheets.index("fonts.css") > sheets.index("kazma.css")):
            problems.append(f"{name}: loads kazma.css without fonts.css before it")
    return problems


def test_every_page_with_the_stylesheets_loads_the_faces():
    sources = _listed()
    pages = [n for n, t in sources.items() if n.endswith(".html") and "kazma.css" in _LINK.findall(t)]
    assert len(pages) >= 3, pages  # base, login, invite: the reader sees them
    assert page_problems(sources) == []


def test_negative_control_a_page_without_the_faces_is_caught():
    planted = {"p.html": '<link rel="stylesheet" href="/static/css/kazma.css?v=1">'
                         '<link rel="stylesheet" href="/static/css/fonts.css?v=1">'}
    assert page_problems(planted) == ["p.html: loads kazma.css without fonts.css before it"]


# ── No font named outside the tokens ───────────────────────────────────────

_FAMILY = re.compile(r"font-family\s*(?::|=\s*[\"'])\s*([^;}\"\n]*)")
_FAMILY_JS = re.compile(r"\.fontFamily\s*=\s*['\"]([^'\"]*)['\"]")
_SHORTHAND = re.compile(r"(?<![-\w])font\s*:\s*([^;}\"\n]+)")


def _allowed_family(value: str) -> bool:
    v = value.strip().strip("'").strip()
    return v in ("", "inherit") or v.startswith(("var(--font-", "var(--ide-cm-font"))


def literal_family_problems(sources: dict[str, str]) -> list[str]:
    problems = []
    for name, text in sources.items():
        body = _no_comments(text) if name.endswith((".css", ".html")) else text
        body = re.sub(r"@font-face\s*\{[^}]*\}", " ", body)
        values = [v for v in _FAMILY.findall(body)] + _FAMILY_JS.findall(body)
        if name.endswith(".js"):
            values = [v.split("'")[0] for v in values]
        for value in values:
            if not _allowed_family(value) and (name, value.strip()) not in LITERAL_FAMILY_ALLOWED:
                problems.append(f"{name}: font-family {value.strip()!r} names a font of its own")
        for value in _SHORTHAND.findall(body):
            if re.search(r"['\"]|\b(monospace|sans-serif|serif)\b", value) and "var(--font-" not in value:
                problems.append(f"{name}: font shorthand {value.strip()!r} names a font of its own")
    return problems


def test_no_page_names_a_font_of_its_own():
    assert literal_family_problems(_listed()) == []


def test_negative_control_a_literal_family_is_caught():
    planted = {
        "a.html": '<div style="font-size:0.78rem;font-family:ui-monospace,monospace;"></div>',
        "b.js": "el.style.fontFamily = 'Consolas';",
        "c.css": ".x { font: 600 12px 'Courier New', monospace; }",
        "d.css": ".y { font-family: var(--font-mono); } .z { font: inherit; }",
    }
    problems = literal_family_problems(planted)
    assert [p.split(":")[0] for p in problems] == ["a.html", "b.js", "c.css"], problems


# ── A step row is prose; only a tool's output is code ──────────────────────


def step_row_problems(stylesheets: dict[str, str]) -> list[str]:
    problems = []
    base_is_sans = False
    for name, text in stylesheets.items():
        for rule in parse_css(text):
            fam = rule.get("font-family")
            for sel in rule.selectors:
                if ".step-detail" not in sel or not fam:
                    continue
                if sel == ".agent-progress-step .step-detail" and "--font-sans" in fam:
                    base_is_sans = True
                if "--font-mono" in fam and ".step-tool" not in sel:
                    problems.append(f"{name}: {sel} puts a step row that is not a tool's output in the code font")
    if not base_is_sans:
        problems.append("the step row (.agent-progress-step .step-detail) is not in Kazma's sans")
    return problems


def test_step_rows_are_prose_and_only_tool_output_is_code():
    sources = _listed()
    sheets = {n: sources[n] for n in STYLESHEETS}
    assert step_row_problems(sheets) == []
    assert any(".step-tool .step-detail" in s and "--font-mono" in (r.get("font-family") or "")
               for r in parse_css(sheets[STYLESHEETS[0]]) for s in r.selectors)


def test_negative_control_the_old_step_row_is_caught():
    old = {"k.css": ".agent-progress-step .step-detail { font-family: var(--font-mono, ui-monospace, monospace); }"}
    problems = step_row_problems(old)
    assert any("not a tool's output" in p for p in problems)
    assert any("not in Kazma's sans" in p for p in problems)
