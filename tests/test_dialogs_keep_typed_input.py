"""A dialog typed into is not closed by a click outside it without asking.

"Add a provider" closed on any click outside and lost what was typed (the
owner, 2026-11-22); the connector, profile, MCP, scheduled and workspace
dialogs did the same. Every overlay a click outside closes asks through
``KazmaDialogGuard`` (static/js/modules/dialog_guard.js), or is declared here
with its reason. A plain-script dialog (no Alpine) asks in its ``onclick``,
and its page script forgets what was filled in when it opens and asks on
Escape, both naming the overlay's id. The behaviour:
tests/e2e/test_provider_setup_browser.py.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = "kazma-ui/kazma_ui/templates"
SCRIPTS = "kazma-ui/kazma_ui/static/js"

#: Overlays a click outside closes as before, by template and a mark of the
#: overlay, with why.
DECLARED = {
    ("components/modal.html", "$store.modal.dismiss()"):
        "the shared question: one with something typed in it stays open (the store's dismiss, tests/js/test_modal_store.js)",
    ("components/provider_setup.html", "tidy.open = false"): "ticks only; nothing is typed",
    ("swarm.html", "closeTaskDetail"): "shows a task; nothing is typed",
    ("swarm.html", "closeLogs"): "shows a log; nothing is typed",
}

_OVERLAY = re.compile(r"<div\b(?:[^>\"']|\"[^\"]*\"|'[^']*')*\bclass=\"[^\"]*\bmodal-overlay\b[^\"]*\"(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")
_COMMENT = re.compile(r"<!--.*?-->|\{#.*?#\}", re.S)


def _templates() -> dict[str, str]:
    listed = subprocess.run(["git", "ls-files", TEMPLATES], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return {name.removeprefix(TEMPLATES + "/"): (ROOT / name).read_text(encoding="utf-8")
            for name in listed.split() if name.endswith(".html")}


def _scripts() -> str:
    listed = subprocess.run(["git", "ls-files", SCRIPTS], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return "\n".join((ROOT / name).read_text(encoding="utf-8") for name in listed.split() if name.endswith(".js"))


#: A template's own script: a <script> with no src, its text (4 Dec review:
#: a dialog whose page script is inline was not read).
_INLINE_SCRIPT = re.compile(r"<script\b(?![^>]*\bsrc=)[^>]*>(.*?)</script\s*>", re.S | re.I)


def _inline_scripts(text: str) -> str:
    return "\n".join(_INLINE_SCRIPT.findall(_COMMENT.sub("", text)))


_ID = re.compile(r'\bid="([^"]+)"')


def _plain_problems(name: str, tag: str, scripts: str) -> list[str]:
    """A plain-script overlay: the guard in its onclick, and its page script
    forgetting the filled-in values on open and asking on Escape."""
    found = _ID.search(tag)
    if "data-dialog-guard" not in tag or not found:
        return [f"{name}: what is typed is not noticed (no data-dialog-guard or id): {tag[:160]}"]
    ident = re.escape(found.group(1))
    out = []
    if not re.search(r"KazmaDialogGuard\.opened\(\$\('" + ident + r"'\)\)", scripts):
        out.append(f"{name}: what was filled in on open counts as typed, or is never forgotten: {tag[:160]}")
    if not re.search(r"KazmaDialogGuard\.escape\(\w+, \$\('" + ident + r"'\)", scripts):
        out.append(f"{name}: Escape closes it without asking: {tag[:160]}")
    return out


def _overlays(text: str) -> list[str]:
    return _OVERLAY.findall(_COMMENT.sub("", text))


def _problems(name: str, text: str, scripts: str | None = None) -> list[str]:
    out = []
    for tag in _overlays(text):
        if "@click.self" not in tag and "onclick" not in tag:
            continue  # closed by its own buttons only
        if any(t == name and mark in tag for t, mark in DECLARED):
            continue
        if "KazmaDialogGuard.close(this," in tag:
            read = _scripts() + "\n" + _inline_scripts(text) if scripts is None else scripts
            out.extend(_plain_problems(name, tag, read))
            continue
        guarded = "KazmaDialogGuard.close($el" in tag or "closeProviderSetup()" in tag
        if not guarded:
            out.append(f"{name}: a click outside closes it without asking: {tag[:160]}")
        elif "KazmaDialogGuard" in tag and "@keydown.escape" not in tag:
            out.append(f"{name}: Escape does nothing here: {tag[:160]}")
        elif "KazmaDialogGuard.close" in tag and ("data-dialog-guard" not in tag or "KazmaDialogGuard.opened($el)" not in tag):
            out.append(f"{name}: what is typed is not noticed, or is never forgotten: {tag[:160]}")
    return out


def test_every_dialog_a_click_outside_closes_asks_first():
    pages = _templates()
    found = [p for name, text in pages.items() for p in _problems(name, text)]
    assert found == []
    # The gate sees the dialogs: the settings page's four and the setup's two.
    assert len(_overlays(pages["settings.html"])) >= 4 and len(_overlays(pages["components/provider_setup.html"])) == 2


def test_every_declared_dialog_is_still_there():
    pages = _templates()
    for (name, mark), _why in DECLARED.items():
        assert any(mark in tag for tag in _overlays(pages[name])), (name, mark)


def test_the_gate_sees_the_old_dialog():
    old = '<div x-show="hubProviderModal" x-cloak class="modal-overlay" @click.self="hubProviderModal = false">'
    assert _problems("settings.html", old)
    half = ('<div class="modal-overlay" data-dialog-guard @click.self="KazmaDialogGuard.close($el, () => open = false)" '
            '@keydown.escape.window="open">')
    assert _problems("settings.html", half)
    # The swarm's plain-script dialog as it was: a click outside dropped it.
    old_swarm = ('<div id="edit-worker-modal" class="modal-overlay" style="display:none;" '
                 'onclick="if(event.target===this)KazmaSwarm.closeEditWorker()">')
    assert _problems("swarm.html", old_swarm)


def test_a_plain_script_dialog_needs_its_script_too():
    """The onclick alone is not enough: the page script must forget the
    filled-in values on open and ask on Escape, for that same overlay."""
    tag = ('<div id="edit-worker-modal" class="modal-overlay" data-dialog-guard style="display:none;" '
           'onclick="if(event.target===this)KazmaDialogGuard.close(this, KazmaSwarm.closeEditWorker)">')
    whole = ("window.KazmaDialogGuard.opened($('edit-worker-modal'));\n"
             "window.KazmaDialogGuard.escape(e, $('edit-worker-modal'), closeEditWorker);")
    assert _problems("swarm.html", tag, whole) == []
    no_escape = "window.KazmaDialogGuard.opened($('edit-worker-modal'));\nif (edit) closeEditWorker();"
    assert any("Escape" in p for p in _problems("swarm.html", tag, no_escape))
    no_open = "window.KazmaDialogGuard.escape(e, $('edit-worker-modal'), closeEditWorker);"
    assert any("on open" in p for p in _problems("swarm.html", tag, no_open))
    another_dialogs = whole.replace("edit-worker-modal", "logs-modal")
    assert len(_problems("swarm.html", tag, another_dialogs)) == 2
    assert _problems("swarm.html", tag.replace(" data-dialog-guard", ""), whole)


def test_the_swarm_edit_dialog_is_guarded():
    """It was declared unguarded until 2026-12-04; it is one of the gate's now."""
    tags = [t for t in _overlays(_templates()["swarm.html"]) if 'id="edit-worker-modal"' in t]
    assert len(tags) == 1 and "KazmaDialogGuard.close(this," in tags[0]
    assert not any("edit-worker-modal" in mark for _name, mark in DECLARED)


def test_the_guard_is_loaded_by_the_page_shell():
    app = (ROOT / "kazma-ui/kazma_ui/static/js/app.js").read_text(encoding="utf-8")
    assert "installDialogGuard();" in app


_PLANTED_TAG = ('<div id="notes-modal" class="modal-overlay" data-dialog-guard style="display:none;" '
                'onclick="if(event.target===this)KazmaDialogGuard.close(this, closeNotes)">')


def test_a_dialog_whose_script_is_inline_is_read():
    """A plain-script dialog whose page script is the template's own inline
    <script> passes: the gate reads it, not only static/js."""
    page = (_PLANTED_TAG + "</div>\n<script>\n"
            "function openNotes() { KazmaDialogGuard.opened($('notes-modal')); }\n"
            "document.addEventListener('keydown', function (e) {\n"
            "  if (e.key === 'Escape') KazmaDialogGuard.escape(e, $('notes-modal'), closeNotes);\n"
            "});\n</script>\n")
    assert _problems("planted.html", page) == []
    # Negative control: by static/js alone (the old reader) it was refused.
    assert len(_problems("planted.html", page, _scripts())) == 2


def test_negative_control_an_inline_script_without_the_guard_is_found():
    page = (_PLANTED_TAG + "</div>\n<script>\n"
            "function openNotes() { KazmaDialogGuard.opened($('notes-modal')); }\n"
            "document.addEventListener('keydown', function (e) { if (e.key === 'Escape') closeNotes(); });\n"
            "</script>\n")
    assert any("Escape" in p for p in _problems("planted.html", page))
    # A script loaded by src, or one only in a comment, is not the page's own text.
    loaded = (_PLANTED_TAG + "</div>\n<script src=\"/static/js/notes.js\">"
              "KazmaDialogGuard.opened($('notes-modal'));</script>\n"
              "<!-- <script>KazmaDialogGuard.escape(e, $('notes-modal'), closeNotes);</script> -->\n")
    assert len(_problems("planted.html", loaded)) == 2
