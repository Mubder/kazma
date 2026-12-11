"""Text in the web UI is in Kazma's own face, code included (owner, 11 Dec 2026).

The owner saw the "Memory used" lines, and every other row of a turn's steps,
drawn in a plain system font: the rows were in the code stack
(``--font-mono``), and no font in it ships with Kazma, so Latin fell to the
system's monospace and Arabic to whatever system font had the letters. Two
changes, each held here with a negative control that plants the old shape:

- a step row is prose (memory used, a thought, a status, an error) and is in
  Kazma's sans; only a tool's output (``.step-tool``) is in the code font;
- every code stack starts with ``'Kazma Arabic'``, the vendored IBM Plex Sans
  Arabic limited to the Arabic letters by ``unicode-range``, so Arabic in
  code is Kazma's face while Latin and digits fall through to the code font;
  every sans stack carries IBM Plex Sans Arabic; and no stylesheet, template
  or page script names a font of its own: a family is a ``var(--font-...)``
  token (or the IDE's ``--ide-cm-font``), or ``inherit``.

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

#: The Arabic block every code stack must reach in Kazma's face.
ARABIC_BLOCK = "U+0600-06FF"

#: A font named outside the tokens, with the reason it cannot use them.
LITERAL_FAMILY_ALLOWED = {
    # The memory map's "Save as SVG": a file opened outside the page, which
    # cannot reach the page's tokens or its web fonts.
    (f"{UI}/static/js/memory_console.js", "sans-serif"),
}

_GENERIC = ("monospace", "sans-serif", "serif", "system-ui", "ui-monospace")


def _listed() -> dict[str, str]:
    out = subprocess.run(
        ["git", "ls-files", "--", f"{UI}/static/css/*.css", f"{UI}/templates/*.html",
         f"{UI}/templates/**/*.html", f"{UI}/static/js/*.js", f"{UI}/static/js/**/*.js"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.split()
    files = sorted({f for f in out if not f.endswith(".min.js")})
    return {f: (ROOT / f).read_text(encoding="utf-8").replace("\r\n", "\n") for f in files}


def _no_comments(text: str) -> str:
    return re.sub(r"/\*.*?\*/", " ", text, flags=re.S)


# ── The Arabic face for code ───────────────────────────────────────────────


def _covers_below_arabic(ranges: str) -> bool:
    """True when any range reaches below the Arabic block (Latin, digits, Hebrew)."""
    starts = re.findall(r"U\+([0-9A-F?]+)", ranges.upper())
    return any(int(s.replace("?", "0"), 16) < 0x0600 for s in starts)


def arabic_face_problems(fonts_css: str, existing: set[str]) -> list[str]:
    faces = [b for b in re.findall(r"@font-face\s*\{([^}]*)\}", _no_comments(fonts_css))
             if re.search(r"font-family\s*:\s*['\"]Kazma Arabic['\"]", b)]
    if not faces:
        return ["fonts.css declares no 'Kazma Arabic' face"]
    problems = []
    weights = set()
    for block in faces:
        rng = re.search(r"unicode-range\s*:\s*([^;]+)", block)
        if not rng or ARABIC_BLOCK not in rng.group(1).upper():
            problems.append(f"a 'Kazma Arabic' face has no unicode-range over {ARABIC_BLOCK}")
        if rng and _covers_below_arabic(rng.group(1)):
            problems.append(f"a 'Kazma Arabic' face covers Latin: {rng.group(1).strip()}")
        for url in re.findall(r"url\(['\"]?/static/([^'\")]+)", block):
            if f"{UI}/static/{url}" not in existing:
                problems.append(f"'Kazma Arabic' src is not a vendored file: /static/{url}")
        w = re.search(r"font-weight\s*:\s*([^;]+)", block)
        weights |= set(re.findall(r"\d{3}", w.group(1))) if w else {"400"}
    for need in ("400", "700"):
        if need not in weights:
            problems.append(f"no 'Kazma Arabic' face at weight {need}")
    return problems


def test_the_arabic_face_for_code_is_vendored_and_arabic_only():
    fonts = subprocess.run(["git", "ls-files", "--", f"{UI}/static/fonts/"], cwd=ROOT,
                           capture_output=True, text=True, check=True).stdout.split()
    assert arabic_face_problems(_listed()[FONTS_CSS], set(fonts)) == []


def test_negative_control_a_face_over_latin_or_missing_is_caught():
    existing = {f"{UI}/static/fonts/IBMPlexSansArabic-Regular.ttf"}
    latin = ("@font-face { font-family: 'Kazma Arabic'; font-weight: 400 700;"
             " src: url('/static/fonts/IBMPlexSansArabic-Regular.ttf');"
             " unicode-range: U+0000-00FF, U+0600-06FF; }")
    assert any("covers Latin" in p for p in arabic_face_problems(latin, existing))
    assert arabic_face_problems("@font-face { font-family: 'Other'; }", existing)
    remote = latin.replace("U+0000-00FF, ", "").replace("/static/fonts/IBMPlexSansArabic-Regular.ttf",
                                                       "/static/fonts/Missing.ttf")
    assert any("not a vendored file" in p for p in arabic_face_problems(remote, existing))


# ── Every stack reaches Kazma's faces ──────────────────────────────────────

_STACK = re.compile(r"(--[a-z0-9-]*font[a-z0-9-]*)\s*:\s*([^;{}]+);")


def stack_problems(sources: dict[str, str]) -> list[str]:
    problems = []
    for name, text in sources.items():
        if not name.endswith((".css", ".html")):
            continue
        for prop, value in _STACK.findall(_no_comments(text)):
            families = [f.strip().strip("'\"") for f in " ".join(value.split()).split(",")]
            last = families[-1]
            if last not in _GENERIC:
                continue  # not a stack (a size, a weight, a var() alias)
            if last == "monospace" and families[0] != "Kazma Arabic":
                problems.append(f"{name}: {prop} is a code stack that does not start with 'Kazma Arabic'")
            if last in ("sans-serif", "serif") and "IBM Plex Sans Arabic" not in families:
                problems.append(f"{name}: {prop} has no IBM Plex Sans Arabic")
    return problems


def test_every_font_stack_reaches_kazmas_faces():
    sources = _listed()
    found = [p for f, t in sources.items() for p, _ in _STACK.findall(_no_comments(t))
             if p in ("--font-mono", "--font-sans", "--ide-cm-font")]
    assert {"--font-mono", "--font-sans", "--ide-cm-font"} <= set(found)  # the reader sees them
    assert stack_problems(sources) == []


def test_negative_control_the_old_code_stack_is_caught():
    old = {"x.css": ":root { --font-mono: 'JetBrains Mono', 'SF Mono', 'Fira Code', monospace;"
                    " --font-sans: 'Inter', system-ui, sans-serif; }"}
    problems = stack_problems(old)
    assert any("--font-mono" in p for p in problems)
    assert any("--font-sans" in p for p in problems)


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
