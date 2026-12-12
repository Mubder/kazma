"""Full-height areas are sized by the shell's layout, in one viewport unit (2026-12-06).

The owner saw a gap open between Edge's bottom edge and the chat's message
box while he talked to Kazma; the session list stood short of the foot too.
The chat's column could hold more than it showed, inside a box that hid its
overflow; a focus or the caret scrolled that box and lifted the composer and
the session list off the foot. Its height was also computed in places from
the viewport and an assumed header height (``calc(100vh -
var(--header-height))``, and on a phone ``calc(var(--app-ivh, 100dvh) -
var(--header-height) - var(--bottom-nav-height))``), which is wrong whenever
the header or a banner is not the assumed size. The behaviour is held by
``tests/e2e/test_chat_fills_the_window_browser.py``; this holds the source:

- **One unit.** A declaration in ``kazma.css``, ``kazma.v5.css`` or a
  template (``<style>`` and ``style=""``) that sizes with ``100vh`` is a
  fallback: the next declaration in the same rule is the same property in
  ``100dvh``. A custom property cannot fall back, so it never holds
  ``100vh`` or ``100dvh``.
- **The chat fills by layout.** No rule that styles ``.chat-container`` (the
  last compound of a selector) sets
  ``height`` or ``max-height``: it is ``flex: 1; min-height: 0`` in the page
  body's column.
- **The shell clips.** ``.app-layout``, ``.main-content``,
  ``.chat-container`` and the chat page's ``.page-body``: the last overflow
  declaration of their rules, media queries included, is ``overflow: clip`` (``hidden`` before it is the fallback), so nothing can
  scroll them.

Negative controls: the old rules, planted, are each found.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
STYLESHEETS = (UI / "static" / "css" / "kazma.css", UI / "static" / "css" / "kazma.v5.css")
TEMPLATES = UI / "templates"

_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_RULE = re.compile(r"([^{}]*)\{([^{}]*)\}")
_VH = re.compile(r"(?<![\w.-])100vh\b")
_ANY_VH = re.compile(r"(?<![\w.-])100d?vh\b")
_COMBINATOR = re.compile(r"\s*[>+~]\s*|\s+")
_STYLE_TAG = re.compile(r"<style[^>]*>(.*?)</style>", re.S | re.I)
_STYLE_ATTR = re.compile(r"""\sstyle\s*=\s*(["'])(.*?)\1""", re.S | re.I)

#: The shell boxes that must never scroll.
SHELL = (".app-layout", ".main-content", ".chat-container", ".app-layout.is-chat .page-body")


def rules(css: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Each innermost rule: its selector and its declarations, in order."""
    out = []
    for m in _RULE.finditer(_COMMENT.sub("", css)):
        decls = []
        for part in m.group(2).split(";"):
            prop, sep, value = part.partition(":")
            if sep:
                decls.append((prop.strip().lower(), " ".join(value.split())))
        out.append((" ".join(m.group(1).split()), decls))
    return out


def unit_problems(where: str, decls: list[tuple[str, str]]) -> list[str]:
    found = [f"{where}: {prop}: {value} -- a custom property cannot fall back; write the viewport unit"
             " on the property that uses it, 100vh then 100dvh"
             for prop, value in decls if prop.startswith("--") and _ANY_VH.search(value)]
    for i, (prop, value) in enumerate(decls):
        if not _VH.search(value):
            continue
        if prop.startswith("--"):
            continue  # held below, with dvh
        nxt = decls[i + 1] if i + 1 < len(decls) else None
        if nxt != (prop, _VH.sub("100dvh", value)):
            found.append(f"{where}: {prop}: {value} is not followed by the same in 100dvh")
    return found


def _last_compounds(selector: str) -> list[str]:
    """The compound each selector in a list ends on (the element it styles)."""
    out = []
    for one in selector.split(","):
        parts = [p for p in _COMBINATOR.split(one.strip()) if p]
        if parts:
            out.append(parts[-1])
    return out


def chat_height_problems(selector: str, decls: list[tuple[str, str]]) -> list[str]:
    """A rule that styles .chat-container itself (not something inside it)."""
    if not any(".chat-container" in re.findall(r"\.[\w-]+", c) for c in _last_compounds(selector)):
        return []
    return [f"{selector}: {prop}: {value} -- the chat fills by layout"
            for prop, value in decls if prop in ("height", "max-height")]


def shell_problems(css: str) -> list[str]:
    found = []
    for box in SHELL:
        # In source order, media queries included: the last one wins where it applies.
        overflow = [v for sel, decls in rules(css)
                    if box in [x.strip() for x in sel.split(",")]
                    for p, v in decls if p in ("overflow", "overflow-y")]
        if not overflow or overflow[-1] != "clip":
            found.append(f"{box} does not clip its overflow (it has {overflow or 'none'})")
    return found


def sources() -> list[tuple[str, str]]:
    """(name, css) for each stylesheet, each template <style>, each style attribute."""
    out = [(p.name, p.read_text(encoding="utf-8")) for p in STYLESHEETS]
    for path in sorted(TEMPLATES.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        name = path.relative_to(TEMPLATES).as_posix()
        out += [(f"{name} <style>", m.group(1)) for m in _STYLE_TAG.finditer(text)]
        out += [(f"{name} style=", "x{" + m.group(2) + "}") for m in _STYLE_ATTR.finditer(text)]
    return out


def problems_in(name: str, css: str) -> list[str]:
    found = []
    for selector, decls in rules(css):
        found += unit_problems(f"{name} {selector}", decls)
        found += [f"{name} {p}" for p in chat_height_problems(selector, decls)]
    return found


def test_sources_are_read() -> None:
    names = [n for n, _ in sources()]
    assert "kazma.css" in names and "kazma.v5.css" in names
    assert any(n.endswith("<style>") for n in names) and any(n.endswith("style=") for n in names)


def test_full_height_areas_use_one_unit_and_the_chat_fills_by_layout() -> None:
    found = []
    for name, css in sources():
        found += problems_in(name, css)
    assert not found, "\n".join(found)


def test_the_shell_clips() -> None:
    css = "\n".join(p.read_text(encoding="utf-8") for p in STYLESHEETS)
    assert not shell_problems(css)


def test_negative_controls_the_old_rules_are_found() -> None:
    old_base = """.chat-container { display: flex; flex: 1; overflow: hidden;
        height: calc(100vh - var(--header-height)); margin: calc(-1 * var(--sp-6)); }"""
    found = problems_in("planted", old_base)
    assert any("not followed by the same in 100dvh" in f for f in found), found
    assert any("the chat fills by layout" in f for f in found), found

    compact = """@media (max-width: 820px) { .app-layout.is-chat .chat-container {
        height: calc(var(--app-ivh, 100dvh) - var(--header-height)); } }"""
    assert any("the chat fills by layout" in f for f in problems_in("planted", compact))

    old_phone = """@media (max-width: 768px) { .app-layout.is-chat .chat-container {
        height: calc(var(--app-ivh, 100dvh) - var(--header-height) - var(--bottom-nav-height)) !important; } }"""
    assert any("the chat fills by layout" in f for f in problems_in("planted", old_phone))

    assert any("custom property" in f for f in problems_in(
        "planted", ".settings-shell { --settings-nav-height: calc(100vh - var(--header-height)); }"))
    assert any("not followed" in f for f in problems_in("planted", "x{height: calc(100vh - 160px)}"))
    # The fallback pattern itself is allowed.
    assert not problems_in("planted", "body { height: 100vh; height: 100dvh; }")

    old_shell = """.app-layout { overflow: hidden; } .main-content { overflow: hidden; overflow: clip; }
        .chat-container { overflow: hidden; } .app-layout.is-chat .page-body { overflow: hidden; overflow: clip; }"""
    assert sorted(f.split(" ")[0] for f in shell_problems(old_shell)) == [".app-layout", ".chat-container"]
    # A later rule (a media query) that hides again wins over the clip before it.
    later = """.app-layout { overflow: hidden; overflow: clip; } .main-content { overflow: clip; }
        .chat-container { overflow: clip; } .app-layout.is-chat .page-body { overflow: clip; }
        @media (max-width: 768px) { .chat-container { overflow: hidden; } }"""
    assert [f.split(" ")[0] for f in shell_problems(later)] == [".chat-container"]
    assert not shell_problems(later.split("@media")[0])

    # A custom property in dvh cannot fall back either (Chrome < 108, Safari < 15.4).
    assert any("custom property" in f for f in problems_in(
        "planted", ".settings-shell { --settings-nav-height: calc(100dvh - var(--header-height)); }"))

    # Only rules that style .chat-container itself: not something inside it.
    assert not problems_in("planted", ".chat-container > .col-resizer { height: 100%; }")
    assert not problems_in("planted", ".chat-container .chat-sidebar, .x { max-height: 40px; }")
    assert problems_in("planted", ".x, .app-layout.is-chat > .chat-container { height: 100%; }")
