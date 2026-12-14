"""Every side-by-side layout a template declares has a resizer (2026-12-04).

The owner: "can we make all the columns in kazma resizable? like the side
menus and also the chat sessions column". One module does it for every page
(``static/js/modules/resizable_columns.js``), one macro draws every handle
(``components/col_resizer.html``). A new two-column page would have no
handle unless something looks, so this gate finds the layouts from the
source and holds each one:

- **Found:** every ``<aside>`` in a template (a side column by its tag), and
  every grid whose direct children hold two or more panels (a ``.card``, an
  ``<aside>``/``<main>``/``<section>``/``<nav>``, or a box holding a card).
  A template is read with its ``{% include %}`` files in place, so a column
  a component brings (Settings' section list) is a child of its layout; the
  component's own layouts are held where it is written. A grid is an
  element whose inline style, or whose class's top-level rule in
  ``kazma.css``, ``kazma.v5.css`` or a template's ``<style>``, sets
  ``grid-template-columns`` to two or more tracks (``repeat(auto-...)`` card
  grids excepted).
- **Held:** a grid has a handle among its direct children; an ``<aside>``
  is a column panel (``data-col-panel``) whose handle is in the template.
  Or it is in ``DECLARED`` with the reason it is not a column the reader
  sizes; a declaration that no longer matches a layout fails.
- **Each handle** names a column in the module's ``COLUMNS``, has its panel
  in the same template, its catalog name in English and Arabic, and CSS that
  reads its variable; every column in ``COLUMNS`` has a handle. Handles are
  drawn by the macro only.

Negative controls: a planted two-card grid and a planted ``<aside>`` with no
handle are found and fail; a handle naming no column fails.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
TEMPLATES = UI / "templates"
MODULE = UI / "static" / "js" / "modules" / "resizable_columns.js"
CSS_FILES = (UI / "static" / "css" / "kazma.css", UI / "static" / "css" / "kazma.v5.css")
MACRO = "components/col_resizer.html"

#: Side-by-side layouts that are not a column the reader sizes, by
#: "<template>: <tag>.<classes>", with the reason.
DECLARED: dict[str, str] = {
    "dashboard.html: div.charts-row.dash-grid-2":
        "two charts of one summary, each drawn to its card's width; not a working column",
    "dashboard.html: div.dash-pro-split.two-col-grid":
        "two summary cards of the Dashboard, read at a glance; not a working column",
    "workspace.html: div.workspace-grid":
        "a grid of six cards that wraps into rows, not two columns",
    "x_studio.html: div.two-col-grid":
        "the Studio tab's three cards wrap into rows (drafts, queue, published), not two columns",
    "components/sidebar.html: aside.chat-sidebar":
        "the side menu's Chats view: it fills the menu's own column, sized by the menu's one handle",
}

_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_HANDLE = re.compile(r"col_resizer\(\s*'([^']+)'")
_GRID = re.compile(r"grid-template-columns\s*:\s*([^;]+)")
_INCLUDE = re.compile(r"""\{%-?\s*include\s+(['"])([^'"]+)\1[^%]*-?%\}""")
# An included file's text is marked, so its own layouts are not held twice.
_INC_OPEN, _INC_CLOSE = "<!--col-gate:include-->", "<!--/col-gate:include-->"


def _drop_comments(text: str) -> str:
    """Jinja comments out, their lines kept: a comment's ``<id>`` is no tag."""
    return re.sub(r"\{#.*?#\}", lambda m: "\n" * m.group().count("\n"), text, flags=re.S)


def expand_includes(text: str, templates: dict[str, str], depth: int = 0) -> str:
    """The template, its Jinja comments dropped, with each
    ``{% include 'x.html' %}`` replaced by x's text."""
    text = _drop_comments(text)
    if depth > 4:
        return text

    def one(m: re.Match) -> str:
        inner = templates.get(m.group(2))
        if inner is None:
            return m.group(0)
        return _INC_OPEN + expand_includes(inner, templates, depth + 1) + _INC_CLOSE

    return _INCLUDE.sub(one, text)


def _tracks(value: str) -> int:
    value = value.replace("!important", "").strip().rstrip(";")
    if "auto-fill" in value or "auto-fit" in value:
        return 0
    parts, depth, cur = [], 0, ""
    for ch in value:
        depth += ch == "("
        depth -= ch == ")"
        if ch.isspace() and depth == 0:
            if cur:
                parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur:
        parts.append(cur)
    n = 0
    for p in parts:
        m = re.match(r"repeat\((\d+)", p)
        n += int(m.group(1)) if m else 1
    return n


def _top_level_rules(css: str) -> list[tuple[str, str]]:
    """(selector, body) of every rule that is not inside an at-rule."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, stack, start = [], [], 0
    for m in re.finditer(r"[{}]", css):
        if m.group() == "{":
            stack.append(css[start:m.start()].strip())
        else:
            prelude = stack.pop() if stack else ""
            if not prelude.startswith("@") and not any(p.startswith("@") for p in stack):
                out.append((prelude, css[start:m.start()]))
        start = m.end()
    return out


def grid_classes(css_texts: list[str]) -> set[str]:
    """Classes a top-level rule lays out as a grid of two or more tracks."""
    out = set()
    for css in css_texts:
        for selector, body in _top_level_rules(css):
            m = _GRID.search(body)
            if not m or _tracks(m.group(1)) < 2:
                continue
            for part in selector.split(","):
                words = part.strip().split()
                if words:
                    out.update(re.findall(r"\.([\w-]+)", words[-1]))
    return out


class _Layouts(HTMLParser):
    def __init__(self, grids: set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.grids = grids
        self.stack: list[dict] = []
        self.found: list[dict] = []
        self.included = 0

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "line": self.getpos()[0],
                "panels": 0, "has_card": False, "handles": [], "included": self.included > 0}
        if tag in _VOID:
            return
        self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        return

    def handle_comment(self, data):
        if f"<!--{data}-->" == _INC_OPEN:
            self.included += 1
        elif f"<!--{data}-->" == _INC_CLOSE:
            self.included -= 1

    def handle_data(self, data):
        if self.stack:
            self.stack[-1]["handles"].extend(_HANDLE.findall(data))

    def handle_endtag(self, tag):
        while self.stack:
            node = self.stack.pop()
            self._close(node)
            if node["tag"] == tag:
                break

    def _close(self, node):
        classes = (node["attrs"].get("class") or "").split()
        is_card = "card" in classes or node["has_card"]
        if self.stack and node["tag"] != "template":
            parent = self.stack[-1]
            is_panel = node["tag"] in ("aside", "main", "section", "nav")
            if is_panel or is_card:
                parent["panels"] += 1
            # A box holding a panel is a panel to its own parent (Settings'
            # page area holds the tabs' sections, no .card).
            if is_card or is_panel:
                parent["has_card"] = True
        style = node["attrs"].get("style") or ""
        m = _GRID.search(style)
        is_grid = bool(m and _tracks(m.group(1)) >= 2) or any(c in self.grids for c in classes)
        if node["included"]:
            return  # held in the file that writes it
        if node["tag"] == "aside" or (is_grid and node["panels"] >= 2):
            node["classes"] = classes
            self.found.append(node)


def _template_sources() -> dict[str, str]:
    return {p.relative_to(TEMPLATES).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(TEMPLATES.rglob("*.html"))}


def _css_texts(templates: dict[str, str]) -> list[str]:
    texts = [p.read_text(encoding="utf-8") for p in CSS_FILES]
    for text in templates.values():
        texts.extend(re.findall(r"<style[^>]*>(.*?)</style>", text, flags=re.S))
    return texts


def signature(name: str, node: dict) -> str:
    return f"{name}: " + ".".join([node["tag"], *node["classes"]])


def layout_problems(templates: dict[str, str], css_texts: list[str],
                    declared: dict[str, str]) -> list[str]:
    """Every found layout with no handle and no declaration, and stale declarations."""
    grids = grid_classes(css_texts)
    problems, matched = [], set()
    for name, text in templates.items():
        if name == MACRO:
            continue
        whole = expand_includes(text, templates)
        parser = _Layouts(grids)
        parser.feed(whole)
        handles = set(_HANDLE.findall(whole))
        for node in parser.found:
            sig = signature(name, node)
            if sig in declared:
                matched.add(sig)
                continue
            if node["tag"] == "aside":
                panel = node["attrs"].get("data-col-panel")
                if panel and panel in handles:
                    continue
                problems.append(f"{name}:{node['line']}: <aside> is a side column with no resizer ({sig})")
            elif not node["handles"]:
                problems.append(f"{name}:{node['line']}: a {node['panels']}-panel grid with no resizer ({sig})")
    for sig in sorted(set(declared) - matched):
        problems.append(f"DECLARED {sig!r} matches no layout any more")
    return problems


def registry() -> dict[str, dict[str, str]]:
    """COLUMNS from the module: id -> {cssVar, ...} as written."""
    text = MODULE.read_text(encoding="utf-8")
    body = text[text.index("var COLUMNS = {"):]
    body = body[:body.index("};")]
    out = {}
    for m in re.finditer(r"'([a-z0-9-]+)':\s*\{([^}]*)\}", body):
        fields = dict(re.findall(r"(\w+):\s*'?([^,']+)'?", m.group(2)))
        out[m.group(1)] = fields
    # Every entry is read: as many as the table writes a variable for.
    assert len(out) == body.count("cssVar:"), (sorted(out), body.count("cssVar:"))
    return out


def handle_problems(templates: dict[str, str], css_texts: list[str],
                    columns: dict[str, dict[str, str]], translations: dict) -> list[str]:
    problems = []
    used = set()
    all_css = "\n".join(css_texts)
    for name, text in templates.items():
        if name == MACRO:
            continue
        if re.search(r"class=\"[^\"]*\bcol-resizer\b", text):
            problems.append(f"{name}: a handle written by hand; use the col_resizer macro")
        for cid in _HANDLE.findall(text):
            used.add(cid)
            if cid not in columns:
                problems.append(f"{name}: col_resizer({cid!r}) names no column in COLUMNS")
                continue
            if f'data-col-panel="{cid}"' not in text:
                problems.append(f"{name}: {cid} has a handle but no data-col-panel")
            key = "columns." + cid.replace("-", "_")
            entry = translations.get(key) or {}
            if not entry.get("en") or not entry.get("ar"):
                problems.append(f"{name}: {cid}'s name {key} is not in the catalog in English and Arabic")
            reads = f"split_style('{cid}'" in text or f"var({columns[cid].get('cssVar', '?')}" in all_css
            if not reads:
                problems.append(f"{name}: no CSS reads {cid}'s width ({columns[cid].get('cssVar')})")
    for cid in sorted(set(columns) - used):
        problems.append(f"COLUMNS has {cid!r} but no template draws its handle")
    for cid, spec in columns.items():
        if spec.get("cssVar") != f"--col-{cid}":
            problems.append(f"{cid}: its variable must be --col-{cid}, not {spec.get('cssVar')}")
    return problems


def _translations() -> dict:
    from kazma_ui.i18n import TRANSLATIONS

    return TRANSLATIONS


# ── the gates ───────────────────────────────────────────────────────────────


def test_every_side_by_side_layout_has_a_resizer() -> None:
    templates = _template_sources()
    problems = layout_problems(templates, _css_texts(templates), DECLARED)
    assert not problems, "\n".join(problems)


def test_every_handle_is_whole() -> None:
    templates = _template_sources()
    problems = handle_problems(templates, _css_texts(templates), registry(), _translations())
    assert not problems, "\n".join(problems)


def test_the_gate_finds_the_layouts_it_holds() -> None:
    """The discovery is not empty: the known layouts are found and held."""
    templates = _template_sources()
    grids = grid_classes(_css_texts(templates))
    found = []
    for name, text in templates.items():
        parser = _Layouts(grids)
        parser.feed(expand_includes(text, templates))
        found += [signature(name, n) for n in parser.found if n["handles"] or n["tag"] == "aside"]
    for expected in ("ide.html: div.ide-layout", "documents.html: div.col-split",
                     "swarm.html: div.col-split", "partials/x_datasets.html: aside.card.xs-card",
                     "components/sidebar.html: aside.sidebar", "components/sidebar.html: aside.chat-sidebar",
                     "settings.html: div.settings-shell", "settings.html: div.pc-grid"):
        assert expected in found, (expected, found)
    assert len(registry()) >= 16


# ── negative controls ───────────────────────────────────────────────────────


def test_control_a_planted_two_card_grid_fails() -> None:
    templates = _template_sources()
    templates["planted.html"] = (
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">'
        '<div class="card">a</div><div class="card">b</div></div>'
    )
    problems = layout_problems(templates, _css_texts(templates), DECLARED)
    assert any(p.startswith("planted.html:") for p in problems), problems


def test_control_a_grid_by_class_fails() -> None:
    templates = _template_sources()
    templates["planted.html"] = '<div class="planted-split"><section>a</section><section>b</section></div>'
    css = _css_texts(templates) + [".planted-split { display: grid; grid-template-columns: 240px 1fr; }"]
    problems = layout_problems(templates, css, DECLARED)
    assert any(p.startswith("planted.html:") for p in problems), problems


def test_control_a_planted_aside_fails() -> None:
    templates = _template_sources()
    templates["planted.html"] = '<div class="x"><aside class="list">a</aside><main>b</main></div>'
    problems = layout_problems(templates, _css_texts(templates), DECLARED)
    assert any("planted.html" in p and "<aside>" in p for p in problems), problems


def test_control_a_card_grid_that_wraps_is_not_a_layout() -> None:
    templates = {"planted.html": (
        '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));">'
        '<div class="card">a</div><div class="card">b</div></div>')}
    assert layout_problems(templates, [], {}) == []


def test_control_a_stale_declaration_fails() -> None:
    templates = _template_sources()
    declared = dict(DECLARED, **{"nowhere.html: div.gone": "planted"})
    problems = layout_problems(templates, _css_texts(templates), declared)
    assert any("nowhere.html" in p for p in problems), problems


def test_control_a_handle_naming_no_column_fails() -> None:
    templates = _template_sources()
    templates["planted.html"] = "<div data-col-panel=\"nope-nope\"></div>{{ col_resizer('nope-nope') }}"
    problems = handle_problems(templates, _css_texts(templates), registry(), _translations())
    assert any("nope-nope" in p for p in problems), problems


def test_control_a_handle_by_hand_fails() -> None:
    templates = _template_sources()
    templates["planted.html"] = '<div class="col-resizer" data-col="ide-tree"></div>'
    problems = handle_problems(templates, _css_texts(templates), registry(), _translations())
    assert any("by hand" in p for p in problems), problems


def test_control_a_column_an_include_brings_is_held() -> None:
    """A grid whose side column comes from an included component is found;
    without a handle it fails, and the component alone is not held twice."""
    css = [".planted-shell { display: grid; grid-template-columns: 220px 1fr; }"]
    templates = {
        "planted.html": "<div class=\"planted-shell\">{% include 'parts/planted_nav.html' %}"
                        "<section>page</section></div>",
        "parts/planted_nav.html": "<nav class=\"planted-nav\">tabs</nav>",
    }
    problems = layout_problems(templates, css, {})
    assert problems == ["planted.html:1: a 2-panel grid with no resizer (planted.html: div.planted-shell)"], problems
    templates["parts/planted_nav.html"] += "{{ col_resizer('settings-nav') }}"
    assert layout_problems(templates, css, {}) == []
