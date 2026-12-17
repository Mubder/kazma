"""What a page keeps in the browser never carries one person's place into
another's sign-in (2026-12-05).

On live, Spaces enforced, a browser tab remembered the owner's space in
``sessionStorage``; the member who signed in next in that tab was sent into
it and the server refused the page. The tab's space is now the account's
(``space_scope.js``: the entry names the account, and only one of the
person's spaces sends the tab anywhere). The chat page kept the open chat in
one browser-wide ``localStorage`` value, so the owner's last chat was opened
for the member, and one space's chat in another space's tab; it is now keyed
by account and space (``kazmaSpace.storageKey``).

This gate holds the class. Every ``getItem``/``setItem``/``removeItem`` in
the browser code (git-listed scripts and templates, the vendored and
minified ones aside) is declared in :data:`KEYS`, both ways, as one of:

* ``bound``: it names a place (a space, a chat to open, a thread, a
  workspace) and is keyed by the account and the space; *proof* is the text
  of the file that does it.
* ``per_chat``: its key is one chat's own id, read only while that chat is
  open, which the server opens only for its space's members; *proof* shows
  the id in the key.
* ``not_a_place``: a preference of the browser or one request's own
  bookkeeping, with why.

A key whose name or value reads as a place (:data:`PLACE`) may not be
``not_a_place``. Negative controls: a planted undeclared key, the chat page's
old browser-wide key declared as a preference, a ``bound`` key whose proof
is gone.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = "kazma-ui/kazma_ui/"

#: A key that names where the person is: a space, a chat, a thread, a
#: session, a workspace, a project.
PLACE = re.compile(r"space|session|chat|thread|workspace|project|\bsid\b", re.IGNORECASE)

_CALL = re.compile(r"\.(getItem|setItem|removeItem)\(")

KEYS: dict[tuple[str, str], tuple[str, str | None, str]] = {
    # ── bound: keyed by account and space ────────────────────────────────
    ("static/js/space_scope.js", "STORAGE_KEY"): (
        "bound", "JSON.stringify({ account: account, space: id })",
        "the tab's space, stored with the account it is for; another account's entry is dropped"),
    ("static/js/chat.js", "_detailsKey()"): (
        "bound", "window.kazmaSpace.storageKey('kazma.chatDetails')",
        "whether to keep the task panel open, per account and space"),
    ("static/js/chat.js", "_sessionLsKey()"): (
        "bound", "window.kazmaSpace.storageKey(SESSION_LS_KEY)",
        "the chat a page reopens: per account and space"),
    ("static/js/chat.js", "_reactionLsKey()"): (
        "bound", "window.kazmaSpace.storageKey(base)",
        "Helpful or Not helpful on a reply, per account and space"),
    # ── per_chat: the key is the chat's own id ───────────────────────────
    ("static/js/chat.js", "_chatModelKey(sid)"): (
        "per_chat", "function _chatModelKey(sid) { return 'kazma.chatModel.' + String(sid", "a chat's model"),
    ("static/js/chat.js", "_chatModelKey(chatSessionId)"): (
        "per_chat", "function _chatModelKey(sid) { return 'kazma.chatModel.' + String(sid", "a chat's model"),
    ("static/js/chat.js", "_chatEffortKey(chatSessionId)"): (
        "per_chat", "function _chatEffortKey(sid) { return 'kazma.chatEffort.' + String(sid",
        "a chat's thinking level"),
    ("static/js/chat.js", "_chatEffortKey(oldId)"): (
        "per_chat", "function _chatEffortKey(sid) { return 'kazma.chatEffort.' + String(sid",
        "a moved chat's thinking level"),
    ("static/js/chat.js", "_chatEffortKey(newId)"): (
        "per_chat", "function _chatEffortKey(sid) { return 'kazma.chatEffort.' + String(sid",
        "a moved chat's thinking level"),
    ("static/js/chat.js", "_chatModelKey(oldId)"): (
        "per_chat", "function _chatModelKey(sid) { return 'kazma.chatModel.' + String(sid", "a moved chat's model"),
    ("static/js/chat.js", "_chatModelKey(newId)"): (
        "per_chat", "function _chatModelKey(sid) { return 'kazma.chatModel.' + String(sid", "a moved chat's model"),
    ("static/js/chat.js", "_outboxKey()"): (
        "per_chat", "function _outboxKey() { return 'kazma_outbox_' + (chatSessionId",
        "a message parked before it was sent, read only in its own chat"),
    ("static/js/chat.js", "'kazma_outbox_' + oldId"): (
        "per_chat", "'kazma_outbox_' + oldId", "a moved chat's parked message ends with it"),
    ("static/js/modules/delivery_cursor.js", "LS_PREFIX + sessionKey"): (
        "per_chat", "LS_PREFIX + sessionKey", "how far one chat's frames were read"),
    ("static/js/modules/turn_preferences.js", "storageKey()"): (
        "per_chat", "return PREFIX + (sessionId || 'default');", "one chat's folded turns, for this tab"),
    ("static/js/modules/components.js", "key"): (
        "bound", "storageKey('kazma.shell.view')", "which sidebar view the person chose"),
    # ── not_a_place: preferences and one request's bookkeeping ───────────
    ("static/js/account_notices.js", "KEY"): (
        "not_a_place", None, "the account this tab asked once to add a second factor"),
    ("static/js/chat.js", "'kazma:hitl-resolved'"): (
        "not_a_place", None, "a time, to tell other tabs a card was answered"),
    ("static/js/hitl_approval.js", "'kazma:hitl-resolved'"): (
        "not_a_place", None, "a time, to tell other tabs a card was answered on the approvals panel"),
    ("static/js/chat.js", "MODEL_LS_KEY"): ("not_a_place", None, "the old install-wide model pick, removed"),
    ("static/js/ide.js", "slot"): (
        "not_a_place", None,
        "one request's idempotency key for its own retry; the server records who sent it (ide_effects)"),
    ("static/js/modules/components.js", "'kazma-font-size'"): ("not_a_place", None, "a preference"),
    ("static/js/modules/components.js", "'kazma-lang'"): ("not_a_place", None, "a preference"),
    ("static/js/modules/components.js", "'kazma-sidebar-collapsed'"): ("not_a_place", None, "a preference"),
    ("static/js/modules/components.js", "'kazma-theme'"): ("not_a_place", None, "a preference"),
    ("static/js/modules/components.js", "BANNER_DISMISSED_KEY"): (
        "not_a_place", None, "banner ids this browser closed"),
    ("static/js/modules/resizable_columns.js", "storageKey(id)"): ("not_a_place", None, "a column's width"),
    ("static/js/modules/stores.js", "KEY"): ("not_a_place", None, "alert ids already toasted here"),
    ("static/js/modules/turn_visibility.js", "'kazma.notifyOnComplete'"): ("not_a_place", None, "a preference"),
    ("static/js/settings_agent.js", "'kazma.notifyOnComplete'"): ("not_a_place", None, "a preference"),
    ("static/js/settings_core.js", "'kazma_offsite_connect_pending'"): (
        "not_a_place", None, "a provider name while its sign-in window is open"),
    ("static/js/settings_ops.js", "'kazma_offsite_connect_pending'"): (
        "not_a_place", None, "a provider name while its sign-in window is open"),
    ("static/js/settings_provider_setup.js", "DRAFT_KEY"): (
        "not_a_place", None, "the provider form's draft fields (DRAFT_FIELDS)"),
    ("static/js/sign_in_language.js", "'kazma-lang'"): ("not_a_place", None, "a preference"),
    ("static/js/sign_in_language.js", "KEPT"): (
        "not_a_place", None,
        "the sign-in form's typed fields across one language reload, read once and removed; never the password"),
    ("static/js/voice.js", "'kazma_tts_unavailable'"): ("not_a_place", None, "the server has no speech"),
    ("static/js/voice.js", "said"): (
        "not_a_place", None,
        "a notice flag: this browser was already told once that replies are read by another speech provider"),
    ("static/js/voice.js", "STT_PROVIDER_KEY"): ("not_a_place", None, "a preference"),
    ("static/js/voice.js", "TTS_ENABLED_KEY"): ("not_a_place", None, "a preference"),
    ("static/js/voice.js", "TTS_PROVIDER_KEY"): ("not_a_place", None, "a preference"),
}


def _sources() -> dict[str, str]:
    listed = subprocess.run(
        ["git", "ls-files", UI + "static", UI + "templates"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.split()
    out = {}
    for path in listed:
        if not path.endswith((".js", ".html")) or ".min." in path or "/vendor/" in path:
            continue
        out[path[len(UI):]] = (ROOT / path).read_text(encoding="utf-8")
    return out


def _first_argument(text: str, start: int) -> str:
    """The first argument of the call whose ``(`` ends at *start*, its spaces
    folded."""
    depth, j, quote = 0, start, None
    while j < len(text):
        c = text[j]
        if quote:
            if c == "\\":
                j += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif c == "," and depth == 0:
            break
        j += 1
    return " ".join(text[start:j].split())


def storage_accesses(sources: dict[str, str]) -> set[tuple[str, str]]:
    """``(file, key expression)`` of every browser-storage access."""
    return {(path, _first_argument(text, m.end()))
            for path, text in sources.items() for m in _CALL.finditer(text)}


def _resolved(text: str, key: str) -> str:
    """What *key* reads as: the expression, the literal a name is given, the
    body of a function that makes it."""
    parts = [key]
    name = re.fullmatch(r"([A-Za-z_$][\w$]*)", key)
    if name:
        parts += re.findall(rf"\b{re.escape(name.group(1))}\s*=\s*(['\"][^'\"]*['\"])", text)
    call = re.fullmatch(r"([A-Za-z_$][\w$]*)\(.*\)", key)
    if call:
        body = re.search(rf"function\s+{re.escape(call.group(1))}\s*\([^)]*\)\s*\{{(.*?)\n\s*\}}", text, re.S)
        if body:
            parts.append(body.group(1))
    return " ".join(parts)


def problems(sources: dict[str, str], keys: dict[tuple[str, str], tuple[str, str | None, str]]) -> list[str]:
    found = storage_accesses(sources)
    out = [f"{path}: {key} is kept in the browser and not declared in KEYS"
           for path, key in sorted(found - set(keys))]
    out += [f"{path}: {key} is declared but no longer used" for path, key in sorted(set(keys) - found)]
    for (path, key), (kind, proof, why) in sorted(keys.items()):
        if (path, key) not in found:
            continue
        if kind not in ("bound", "per_chat", "not_a_place") or not why:
            out.append(f"{path}: {key} has no class and reason")
            continue
        text = sources[path]
        if kind == "not_a_place" and PLACE.search(_resolved(text, key)):
            out.append(f"{path}: {key} names a place: key it by account and space (kazmaSpace.storageKey)")
        if kind in ("bound", "per_chat") and (not proof or " ".join(proof.split()) not in " ".join(text.split())):
            out.append(f"{path}: {key} is declared {kind} but {proof!r} is not in the file")
    return out


def test_every_browser_storage_key_is_declared_and_no_place_crosses_sign_ins() -> None:
    assert problems(_sources(), KEYS) == []


def test_the_scan_sees_the_keys_it_must() -> None:
    found = storage_accesses(_sources())
    assert ("static/js/space_scope.js", "STORAGE_KEY") in found
    assert ("static/js/chat.js", "_sessionLsKey()") in found
    assert len(found) >= 25


def test_control_a_planted_key_that_holds_a_space_is_found() -> None:
    sources = dict(_sources())
    sources["static/js/planted.js"] = "localStorage.setItem('kazma.lastSpace', id);\n"
    assert problems(sources, KEYS) == [
        "static/js/planted.js: 'kazma.lastSpace' is kept in the browser and not declared in KEYS"]
    declared = dict(KEYS)
    declared[("static/js/planted.js", "'kazma.lastSpace'")] = ("not_a_place", None, "a preference")
    assert problems(sources, declared) == [
        "static/js/planted.js: 'kazma.lastSpace' names a place: key it by account and space "
        "(kazmaSpace.storageKey)"]


def test_control_the_chat_pages_old_browser_wide_key_is_refused() -> None:
    """The chat page as it was: one value for every account and space."""
    sources = dict(_sources())
    sources["static/js/chat.js"] = sources["static/js/chat.js"].replace(
        "localStorage.getItem(_sessionLsKey())", "localStorage.getItem(SESSION_LS_KEY)")
    declared = dict(KEYS)
    declared[("static/js/chat.js", "SESSION_LS_KEY")] = ("not_a_place", None, "the open chat")
    assert ("static/js/chat.js: SESSION_LS_KEY names a place: key it by account and space "
            "(kazmaSpace.storageKey)") in problems(sources, declared)


def test_control_a_bound_key_without_its_proof_is_refused() -> None:
    sources = dict(_sources())
    sources["static/js/space_scope.js"] = sources["static/js/space_scope.js"].replace(
        "JSON.stringify({ account: account, space: id })", "id")
    assert problems(sources, KEYS) == [
        "static/js/space_scope.js: STORAGE_KEY is declared bound but "
        "'JSON.stringify({ account: account, space: id })' is not in the file"]
