"""How a call of an action outside Kazma is read: its request and where it
goes (2026-12).

* :func:`request_key` -- the request with what does not change it taken out:
  outer whitespace, the case of an address, ``Bob <bob@x.org>`` beside
  ``bob@x.org``, a one-item list beside its item, an empty optional field.
  Read whole, however deep: two requests that differ anywhere are two. The
  active workspace is not part of it: the action reaches outside. A
  receipt's own call is bound to it (``effect_journal``).
* :func:`destination_key` / :func:`destination_text` -- where the call goes,
  by the argument fields its tool declares (``side_effects.DESTINATIONS``):
  recipients, a chat, a page, an issue, an event. An earlier receipt to the
  same destination is a call this one might repeat, and the person is asked
  (``effect_journal``); a card shows the text, never what the call sends.
* :func:`destinations`, :func:`words`, :func:`address`, :func:`page` -- how a
  plan step's title or a call's arguments name an address, a page or a file
  (``step_proof``), trimmed of brackets, quotes and punctuation in both
  languages, ``mailto:`` and ``www.`` read as the address and host they are.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

__all__ = ["ADDRESS_KEYS", "CHAT_KEYS", "FILE_ENDINGS", "PAGE_KEYS", "address", "destination_key", "destination_text",
           "destinations", "file_name", "page", "request_key", "words"]

#: Argument names whose values are a message's recipients.
ADDRESS_KEYS = frozenset({"to", "cc", "bcc", "recipient", "recipients", "email", "emails", "address",
                          "addresses", "attendees"})
#: Argument names whose values are pages.
PAGE_KEYS = frozenset({"url", "urls", "link", "links", "href", "page", "endpoint"})
#: Argument names whose values are a chat or an account a message goes to.
CHAT_KEYS = frozenset({"target_id", "recipient_id", "chat_id", "channel", "channel_id", "user_id", "handle",
                       "username", "login", "logins", "repo", "repository"})
#: Argument names (besides any naming a path or a file) whose values are files.
_FILE_KEYS = frozenset({"output", "dest", "destination", "filename"})
#: What a word is trimmed of: brackets, quotes (straight and typographic,
#: both languages) and punctuation.
_TRIM = "\"'`()[]{}<>,;:!?.،؛«»“”‘’„"
#: File endings a name is read as a file by ("e.g." is not one).
FILE_ENDINGS = frozenset({
    "md", "txt", "pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "csv", "tsv", "json", "jsonl", "yaml",
    "yml", "toml", "ini", "cfg", "xml", "html", "htm", "css", "js", "jsx", "ts", "tsx", "py", "ipynb", "sql",
    "sh", "ps1", "bat", "rs", "go", "java", "kt", "swift", "c", "h", "cpp", "hpp", "cs", "rb", "php", "log",
    "png", "jpg", "jpeg", "gif", "svg", "webp", "mp3", "mp4", "wav", "zip", "gz", "tar", "env", "lock", "odt",
    "rtf", "epub", "eml", "ics",
})
#: The most values a call's destinations are read to (:func:`destinations`,
#: for a plan step's proof); a request is hashed whole (:func:`request_key`).
MAX_VALUES = 2000
#: The longest destination a card shows (:func:`destination_text`).
_SHOWN_CHARS = 160
#: Argument fields whose text is a command: its case and words are its own.
_COMMAND_FIELDS = frozenset({"command", "code"})
#: Values that leave a field out of a request.
_EMPTY = (None, "", [], {})


def _is_file_key(key: str) -> bool:
    key = str(key or "").lower()
    return "path" in key or "file" in key or key in _FILE_KEYS


def words(text: str) -> list[str]:
    """*text*'s words, each trimmed of brackets, quotes and punctuation
    (``(bob@x.org).`` is ``bob@x.org``)."""
    out = []
    for raw in str(text or "").split():
        word = raw.strip(_TRIM)
        if word:
            out.append(word)
    return out


def address(word: str) -> str:
    """The e-mail address *word* is (folded), or "": ``mailto:`` and the
    brackets of ``Bob <bob@x.org>`` are not part of it."""
    word = str(word or "").strip(_TRIM)
    if word.lower().startswith("mailto:"):
        word = word[len("mailto:"):]
    name, at, host = word.partition("@")
    if not at or not name or "." not in host or "/" in word:
        return ""
    return word.casefold()


def page(word: str) -> tuple[str, str] | None:
    """A page as compared -- host (without ``www.``) and path, without query
    or fragment -- or None when *word* is not one."""
    word = str(word or "").strip(_TRIM)
    if not word.lower().startswith(("http://", "https://")):
        return None
    parts = urlsplit(word)
    host = parts.netloc.lower()
    host = host[4:] if host.startswith("www.") else host
    return host, parts.path.rstrip("/")


def file_name(value: str) -> str:
    """The file name *value* ends in (its last part, folded; a name may hold
    spaces), or "" when it names no file."""
    base = str(value or "").strip().replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].strip(_TRIM)
    stem, dot, ending = base.rpartition(".")
    if not dot or not stem.strip() or ending.lower() not in FILE_ENDINGS or "@" in base:
        return ""
    return base.casefold()


def _addresses(value: str) -> set[str]:
    return {a for a in (address(w) for w in words(value.replace(",", " ").replace(";", " "))) if a}


class _Reading:
    """One walk over a call's arguments. *bounded*: the destinations a plan
    step's proof reads stop at :data:`MAX_VALUES` (``cut``); a request is
    read whole, however deep (:func:`request_key`)."""

    def __init__(self, *, bounded: bool = False) -> None:
        self.bounded = bounded
        self.seen = 0
        self.cut = False
        self.named: dict[str, set[Any]] = {"address": set(), "page": set(), "file": set(), "chat": set()}

    def normal(self, key: str, value: Any) -> Any:
        self.seen += 1
        if self.bounded and self.seen > MAX_VALUES:
            self.cut = True
            return None
        if isinstance(value, dict):
            out = {}
            for k in sorted(value, key=str):
                v = self.normal(str(k).lower(), value[k])
                if v not in _EMPTY:
                    out[str(k)] = v
            return out
        if isinstance(value, (list, tuple, set, frozenset)):
            items = [self.normal(key, v) for v in value]
            items = [v for v in items if v not in _EMPTY]
            if key in ADDRESS_KEYS:
                items = sorted({v if isinstance(v, str) else json.dumps(v, sort_keys=True, ensure_ascii=False)
                                for v in items})
            return items[0] if len(items) == 1 else items
        if isinstance(value, str):
            text = value.strip()
            if key in ADDRESS_KEYS:
                found = sorted(_addresses(text))
                self.named["address"].update(found)
                return (found[0] if len(found) == 1 else found) if found else text.casefold()
            if key in PAGE_KEYS and (p := page(text)):
                self.named["page"].add(p)
            elif key in CHAT_KEYS and text:
                self.named["chat"].add(text.casefold())
            elif _is_file_key(key) and (name := file_name(text)):
                self.named["file"].add(name)
            return text
        return value


def destinations(arguments: Any) -> tuple[dict[str, set[Any]], bool]:
    """Where the call goes, by sort (``address``, ``page``, ``file``,
    ``chat``), and whether the reading was cut short (:data:`MAX_VALUES`).
    For a plan step's proof (``step_proof``)."""
    reading = _Reading(bounded=True)
    try:
        reading.normal("", arguments if isinstance(arguments, dict) else {"": arguments})
    except RecursionError:
        reading.cut = True
    return reading.named, reading.cut


def _digest(parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def request_key(tool: str, arguments: Any) -> str:
    """The request of *tool* with *arguments*, normalised (module doc), read
    whole: two requests that differ anywhere, however deep, are two. One too
    deep to read at all is a request of its own (never another's)."""
    try:
        return _digest([str(tool or ""), _Reading().normal("", arguments)])
    except RecursionError:
        logger.warning("[outside] a %s request too deep to read is taken as a request of its own", tool)
        return _digest([str(tool or ""), "unreadable", uuid.uuid4().hex])


def _fold(value: Any) -> Any:
    """*value* with its text compared without case."""
    if isinstance(value, str):
        return value.casefold()
    if isinstance(value, list):
        return sorted((_fold(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True, default=str))
    if isinstance(value, dict):
        return {k: _fold(v) for k, v in value.items()}
    return value


def _named_places(tool: str, arguments: Any) -> list[tuple[str, Any]]:
    """The destination fields *tool* declares (``side_effects.DESTINATIONS``)
    that this call fills, each with its normalised value."""
    from kazma_core.safety.side_effects import destination_fields

    fields = destination_fields(tool) or ()
    if not fields or not isinstance(arguments, dict):
        return []
    lowered = {str(k).lower(): v for k, v in arguments.items()}
    places: list[tuple[str, Any]] = []
    for field in fields:
        if field not in lowered:
            continue
        if field in _COMMAND_FIELDS:
            value: Any = " ".join(str(lowered[field] or "").split())
        else:
            try:
                value = _fold(_Reading().normal(field, lowered[field]))
            except RecursionError:
                value = "unreadable:" + uuid.uuid4().hex
        if value not in _EMPTY:
            places.append((field, value))
    return places


def destination_key(tool: str, arguments: Any) -> str:
    """*tool* and where the call goes, by the fields it declares
    (``side_effects.DESTINATIONS``), whatever the rest says; "" when the
    tool declares none or the call names none (then the same tool in the
    same task or turn is the same destination: ``effect_journal.Fence``)."""
    places = _named_places(tool, arguments)
    return _digest([str(tool or ""), places]) if places else ""


def destination_text(tool: str, arguments: Any) -> str:
    """Where the call goes, as a card shows it: the declared destination
    fields' values, bounded; "" when it names none. Never what the call
    sends."""
    from kazma_core.safety.side_effects import destination_fields

    if not isinstance(arguments, dict):
        return ""
    lowered = {str(k).lower(): v for k, v in arguments.items()}
    shown: list[str] = []
    for field in destination_fields(tool) or ():
        value = lowered.get(field)
        if value in _EMPTY:
            continue
        if isinstance(value, (list, tuple, set, frozenset)):
            text = ", ".join(str(v) for v in value)
        elif isinstance(value, dict):
            text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
        else:
            text = str(value)
        shown.append(" ".join(text.split()))
    line = "; ".join(s for s in shown if s)
    return line if len(line) <= _SHOWN_CHARS else line[:_SHOWN_CHARS - 1] + "\u2026"
