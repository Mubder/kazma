"""Every address the browser requests by itself names the tab's space (2026-12-18).

Live, Spaces enforced: the owner, a member of two spaces, asked the web chat
for a picture. The reply's ``<img src="/api/chat/files/...">`` was answered
400 nineteen times and the picture was an empty box, on his phone and in
Edge. The page's ``fetch`` names the space in the ``X-Kazma-Space`` header
(``space_scope.js``), but an image, a link opened in a new tab or
downloaded, ``window.open``, a location change and a CSS ``url()`` are
requests the browser makes by itself, with no header -- and a ``space``
route that names no space is refused for a person in more than one
(``space_binding.space_for_request``: ``space_required``).

Such an address names the space in its query instead: through the one page
helper ``window.kazmaSpaceUrl(url)`` (or a page's own wrapper whose body
calls it), or, fixed in a template, by carrying ``data-space-named``, which
``space_scope.js`` names when the page is there.

The gate reads every page script (``static/js``) and template, finds each
place that hands the browser an address to request by itself, follows a
variable or a function one step back to the ``/api/`` address it holds, and
asks ``route_scopes`` -- not a list kept here -- whose route it is. Only a
``space`` route needs the space: an ``install``, ``account`` or ``open``
route (a backup download, a person's photo, the SSO start) answers a person
in any number of spaces. An address the server hands the page (a report's
``download_url``) is out of a static reader's reach; the pages that follow
one route it through the helper too (``research.js``).

Each rule has a negative control below; the live bug's own line is one.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
UI = REPO / "kazma-ui" / "kazma_ui"
JS_DIR = UI / "static" / "js"
TEMPLATES = UI / "templates"

#: Bundled libraries: no address of Kazma's in them.
_VENDOR = ("vendor/", "mermaid.min.js", "alpine.min.js", "cytoscape")

#: (file, address) -> why the address may stay as it is. Each entry must
#: still be found (a stale one fails), and each needs a reason.
ALLOWED: dict[tuple[str, str], str] = {}

_HELPER = re.compile(r"\bkazmaSpaceUrl\b|\bkazmaSpace\.url\s*\(|\bkazmaSpace\.nameLinks\b")
_ADDRESS = re.compile(r"""(?P<q>['"`])(?P<lit>/api/(?:[^'"`\s\\$]|\$(?!\{))*)""")
_ATTRS = "src|href|poster|action|formaction|srcset|data"


@dataclass(frozen=True)
class Unnamed:
    file: str
    line: int
    address: str
    scope: str
    how: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line} {self.address} ({self.scope} route) via {self.how}"


# ── reading the sources ──────────────────────────────────────────────────


def _blank(text: str, pattern: re.Pattern[str]) -> str:
    """*text* with every match of *pattern* turned to spaces, its line
    breaks kept (positions and line numbers stay true)."""
    return pattern.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)


_JS_COMMENTS = re.compile(r"/\*.*?\*/|^[ \t]*//[^\n]*", re.S | re.M)
_TEMPLATE_COMMENTS = re.compile(r"\{#.*?#\}|<!--.*?-->", re.S)


def page_sources() -> dict[str, str]:
    """Every page script and template, relative path -> text."""
    out: dict[str, str] = {}
    for path in sorted([*JS_DIR.rglob("*.js"), *TEMPLATES.rglob("*.html")]):
        rel = path.relative_to(UI).as_posix()
        if any(part in rel for part in _VENDOR):
            continue
        out[rel] = path.read_text(encoding="utf-8")
    return out


def _uncommented(name: str, text: str) -> str:
    text = _blank(text, _JS_COMMENTS)
    return _blank(text, _TEMPLATE_COMMENTS) if name.endswith(".html") else text


# ── one expression: which /api/ addresses it holds, unnamed ──────────────


def _call_args(text: str, at: int) -> str:
    """The text of the call whose '(' is at *at*, up to its matching ')'."""
    depth = 0
    for i in range(at, min(len(text), at + 2000)):
        if text[i] in "([{":
            depth += 1
        elif text[i] in ")]}":
            depth -= 1
            if depth == 0:
                return text[at + 1:i]
    return text[at + 1:at + 400]


def _function_bodies(text: str) -> dict[str, str]:
    """name -> the first ~600 characters of its body, for each function or
    object method the text defines."""
    out: dict[str, str] = {}
    for m in re.finditer(
        r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(|^\s*(?:async\s+)?([A-Za-z_$][\w$]*)\s*\([^)\n]*\)\s*\{"
        r"|\b([A-Za-z_$][\w$]*)\s*[:=]\s*(?:async\s+)?function\s*\(",
        text, re.M,
    ):
        name = m.group(1) or m.group(2) or m.group(3)
        if name in ("if", "for", "while", "switch", "catch", "function", "return"):
            continue
        out.setdefault(name, text[m.end():m.end() + 600])
    return out


@dataclass
class _Context:
    """What one scan knows: the names that name the space, the functions
    that return an unnamed address."""

    wrappers: set[str]
    producers: dict[str, list[str]]


def _context(sources: dict[str, str]) -> _Context:
    bodies: dict[str, str] = {}
    for name, text in sources.items():
        for fn, body in _function_bodies(_uncommented(name, text)).items():
            bodies.setdefault(fn, body)
    wrappers: set[str] = set()
    changed = True
    while changed:  # a wrapper of a wrapper names the space too
        changed = False
        for fn, body in bodies.items():
            if fn in wrappers:
                continue
            if _HELPER.search(body) or any(re.search(rf"\b{re.escape(w)}\s*\(", body) for w in wrappers):
                wrappers.add(fn)
                changed = True
    producers: dict[str, list[str]] = {}
    for fn, body in bodies.items():
        if fn in wrappers:
            continue
        ret = re.search(r"\breturn\b([^;]*)", body)
        if ret:
            found = _literals(ret.group(1))
            if found:
                producers[fn] = found
    return _Context(wrappers=wrappers, producers=producers)


def _literals(expr: str) -> list[str]:
    """The /api/ literals in *expr*; one that ends in '/' with more of the
    path after it (``'/api/x/' + id``, ``/api/x/${id}``) gets a segment."""
    found = []
    for m in _ADDRESS.finditer(expr):
        lit = m.group("lit")
        tail = expr[m.end("lit"):m.end("lit") + 4]
        if lit.endswith("/") and (tail.startswith("${") or re.match(r"['\"`]\s*\+", tail)):
            lit += "x1"
        found.append(lit)
    return found


def _named(expr: str, ctx: _Context) -> bool:
    return bool(_HELPER.search(expr)) or any(
        re.search(rf"\b{re.escape(w)}\s*\(", expr) for w in ctx.wrappers)


def _addresses(expr: str, ctx: _Context, text: str, at: int, hops: int = 1) -> list[str]:
    """The /api/ addresses *expr* puts in the browser's hands unnamed: its
    own literals, those of a function it calls, and -- one step back -- those
    of a variable it reads."""
    if _named(expr, ctx):
        return []
    found = _literals(expr)
    for fn, addresses in ctx.producers.items():
        if re.search(rf"(?<![\w$.]){re.escape(fn)}\s*\(|\.{re.escape(fn)}\s*\(", expr):
            found += addresses
    if hops:
        for ident in set(re.findall(r"(?<![\w$.'\"`])([A-Za-z_$][\w$]*)(?![\w$(])", expr)):
            if ident in ("window", "document", "this", "true", "false", "null", "undefined", "typeof"):
                continue
            before = text[max(0, at - 4000):at]
            assigned = list(re.finditer(rf"(?<![\w$.]){re.escape(ident)}\s*=(?!=)\s*([^;\n]+)", before))
            if assigned:
                found += _addresses(assigned[-1].group(1), ctx, text, at, hops - 1)
    return found


# ── the places that hand the browser an address ──────────────────────────


def _tag_around(text: str, at: int) -> str:
    start = text.rfind("<", 0, at)
    end = text.find(">", at)
    return text[start:end + 1] if start >= 0 and end >= 0 else ""


def _sinks(name: str, text: str, ctx: _Context) -> list[tuple[int, str, str]]:
    """``(offset, address, how)`` for each unnamed /api/ address *text*
    hands the browser to request by itself."""
    out: list[tuple[int, str, str]] = []
    template = name.endswith(".html")

    def take(at: int, expr: str, how: str) -> None:
        out.extend((at, address, how) for address in _addresses(expr, ctx, text, at))

    # An attribute written with the address in it: a template's fixed link
    # (named by data-space-named) or markup a script builds.
    for m in re.finditer(rf"(?<![\w:-])({_ATTRS})\s*=\s*\\?[\"']\s*(/api/[^\"'\s\\]*)", text):
        if template and "data-space-named" in _tag_around(text, m.start()):
            continue
        out.append((m.start(), (_literals(text[m.start(2) - 1:m.end(2) + 4]) or [m.group(2)])[0], f"a {m.group(1)}= attribute"))
    # Markup a script builds: href="' + expr + '", src="${expr}".
    for m in re.finditer(rf"(?<![\w:-])({_ATTRS})=\\?\"(?:'|\")\s*\+\s*(.+?)\s*\+\s*['\"]", text):
        take(m.start(), m.group(2), f"a {m.group(1)}= attribute built from a value")
    for m in re.finditer(rf"(?<![\w:-])({_ATTRS})=\\?\"\$\{{([^}}]*)\}}", text):
        take(m.start(), m.group(2), f"a {m.group(1)}= attribute built from a value")
    # A template's binding: :href="expr".
    if template:
        for m in re.finditer(rf"(?:(?<=\s):|x-bind:)({_ATTRS})\s*=\s*\"([^\"]*)\"", text):
            take(m.start(), m.group(2), f"a :{m.group(1)} binding")
    # A property or attribute a script sets.
    for m in re.finditer(rf"\.({_ATTRS})\s*=(?!=)\s*([^;\n]+)", text):
        take(m.start(), m.group(2), f"setting .{m.group(1)}")
    for m in re.finditer(rf"\bsetAttribute\(\s*['\"]({_ATTRS})['\"]\s*,", text):
        take(m.start(), _call_args(text, text.index("(", m.start())), f"setAttribute('{m.group(1)}')")
    for m in re.finditer(r"\blocation\s*=(?!=)\s*([^;\n]+)", text):
        take(m.start(), m.group(1), "a location change")
    # A call the browser follows: a new tab, a navigation, a sound, a beacon.
    for m in re.finditer(r"\b(window\.open|location\.assign|location\.replace|new\s+Audio|new\s+Image"
                         r"|navigator\.sendBeacon)\s*\(", text):
        args = _call_args(text, m.end() - 1)
        take(m.start(), args.split(",")[0] if "(" not in args.split(",")[0] else args, m.group(1))
    # A stylesheet address.
    for m in re.finditer(r"(?<![\w$.])url\(\s*['\"]?(/api/[^'\")\s]*)", text):
        out.append((m.start(), m.group(1), "a CSS url()"))
    return out


def unnamed_addresses(sources: dict[str, str]) -> list[Unnamed]:
    """Each place in *sources* that hands the browser an address of a
    ``space`` route (or of no route the table knows) without its space."""
    from kazma_ui.route_scopes import scope_of

    texts = {name: _uncommented(name, text) for name, text in sources.items()}
    ctx = _context(texts)
    found: list[Unnamed] = []
    seen: set[tuple[str, int, str]] = set()
    for name, text in texts.items():
        for at, address, how in _sinks(name, text, ctx):
            path = re.split(r"[?#]", address, maxsplit=1)[0]
            scope = scope_of("GET", path) or "unclassed"
            if scope not in ("space", "unclassed"):
                continue
            line = text.count("\n", 0, at) + 1
            if (name, line, address) in seen:
                continue
            seen.add((name, line, address))
            found.append(Unnamed(name, line, address, scope, how))
    return found


# ── the gate ─────────────────────────────────────────────────────────────


@functools.lru_cache(maxsize=1)
def _tree() -> tuple[int, tuple[Unnamed, ...]]:
    """The page sources' count and their findings, read once per run."""
    sources = page_sources()
    return len(sources), tuple(unnamed_addresses(sources))


def test_every_address_the_browser_requests_by_itself_names_its_space():
    count, found = _tree()
    assert count > 100, count  # the enumeration itself is not blind
    open_ = [u for u in found if (u.file, u.address) not in ALLOWED]
    assert not open_, (
        "These addresses are requested by the browser itself (an image, a link, a download, a new tab, "
        "a navigation), which sends no X-Kazma-Space header: a person in two spaces is refused "
        "(400 space_required). Route each through window.kazmaSpaceUrl(url) -- or a wrapper whose "
        "body calls it -- or, in a template's fixed link, add data-space-named:\n  "
        + "\n  ".join(map(str, open_))
    )


def test_no_allowance_is_stale_or_unexplained():
    found = {(u.file, u.address) for u in _tree()[1]}
    for key, reason in ALLOWED.items():
        assert len(reason.split()) >= 4, key
        assert key in found, f"stale allowance, nothing needs it any more: {key}"


# ── negative controls ────────────────────────────────────────────────────


def _found(name: str, text: str, *extra: tuple[str, str]) -> list[str]:
    return [u.address for u in unnamed_addresses({name: text, **dict(extra)})]


def test_control_the_live_bugs_image_is_caught():
    """The planted line of the live bug: a chat picture as a bare <img>."""
    assert _found("templates/planted.html", '<img src="/api/chat/files/att_x" alt="">') == [
        "/api/chat/files/att_x"]
    assert _found("static/js/planted.js", "html += '<img src=\"/api/chat/files/' + id + '\">';") == [
        "/api/chat/files/x1"]


def test_control_each_way_of_handing_the_browser_an_address_is_caught():
    js = {
        "img.src = '/api/chat/files/' + id;": "/api/chat/files/x1",
        "window.open('/api/research/download?path=' + p, '_blank', 'noopener');": "/api/research/download?path=",
        "location.assign('/api/github/oauth/setup');": "/api/github/oauth/setup",
        "a.setAttribute('href', '/api/memory/v2/export');": "/api/memory/v2/export",
        "var audio = new Audio('/api/chat/files/' + id);": "/api/chat/files/x1",
        "el.style.background = 'url(/api/chat/files/att_x)';": "/api/chat/files/att_x",
        "html += `<a href=\"${'/api/documents/x'}\">`;": "/api/documents/x",
    }
    for line, address in js.items():
        assert address in _found("static/js/planted.js", line), line


def test_control_a_variable_or_a_function_one_step_back_is_followed():
    exported = ("var url = '/api/swarm/tasks/export?format=csv';\n"
                "if (q) url += '&q=' + q;\nwindow.location.href = url;\n")
    assert _found("static/js/planted.js", exported) == ["/api/swarm/tasks/export?format=csv"]
    producer = ("function paperUrl(p) {\n  return '/api/research/papers/file?path=' + p;\n}\n"
                "html += '<a href=\"' + esc(paperUrl(x)) + '\">';\n")
    assert _found("static/js/planted.js", producer) == ["/api/research/papers/file?path="]
    # A template binding to a page script's method.
    bound = _found("templates/planted.html", '<a :href="artifactUrl(a.id)" download>x</a>',
                   ("static/js/planted.js", "artifactUrl(id) {\n  return `/api/documents/artifacts/${id}/download`;\n},"))
    assert bound == ["/api/documents/artifacts/x1"]


def test_control_an_address_that_names_its_space_passes():
    named = {
        "img.src = window.kazmaSpaceUrl('/api/chat/files/' + id);",
        "window.open(window.kazmaSpace.url('/api/research/download?path=' + p));",
        "function spaceUrl(u) { return window.kazmaSpaceUrl ? window.kazmaSpaceUrl(u) : u; }\n"
        "link.href = spaceUrl('/api/research/papers/file?path=' + p);",
        "function paperUrl(p) {\n  return spaceUrl('/api/research/papers/file?path=' + p);\n}\n"
        "function spaceUrl(u) { return window.kazmaSpaceUrl(u); }\n"
        "html += '<a href=\"' + esc(paperUrl(x)) + '\">';",
    }
    for line in named:
        assert _found("static/js/planted.js", line) == [], line
    assert _found("templates/planted.html",
                  '<a href="/api/memory/v2/export" data-space-named download>x</a>') == []


def test_control_a_route_that_needs_no_space_passes():
    """An install, account or open route answers a person in any number of
    spaces: the table, not this file, says which."""
    for line in (
        "window.open('/api/backup/' + encodeURIComponent(d) + '/download', '_blank');",  # install
        "img.setAttribute('src', '/api/account/photos/' + who);",  # account
        "location.href = '/api/auth/oidc/start';",  # open
    ):
        assert _found("static/js/planted.js", line) == [], line
    assert _found("templates/planted.html", '<a href="/api/auth/oidc/start">x</a>') == []


def test_control_a_comment_is_not_a_request():
    assert _found("static/js/planted.js", "// img.src = '/api/chat/files/' + id;\n") == []
    assert _found("templates/planted.html", '{# <img src="/api/chat/files/x"> #}') == []
