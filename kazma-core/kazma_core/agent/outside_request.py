"""How a call of an action outside Kazma is read: its request and where it
goes (2026-12).

* :func:`request_key` -- the request with what does not change it taken out:
  outer whitespace, the case of an address, ``Bob <bob@x.org>`` beside
  ``bob@x.org``, a one-item list beside its item, an empty optional field.
  Read whole, however deep: two requests that differ anywhere are two. The
  active workspace is not part of it: the action reaches outside. A
  receipt's own call is bound to it (``effect_journal``).
* :func:`_destination_set` / :func:`destination_key` / :func:`destination_text`
  -- where the call goes, by the argument fields its tool declares
  (``side_effects.DESTINATIONS``, read without case or ``_``, the tool's
  defaults filled in): each recipient a mark of its own, the rest of the
  place -- a chat, a page, an issue, a remote -- one mark. Within one turn,
  plan task or scheduled occurrence, a done call to a place sharing a mark is
  the same work, and the person is asked (``effect_journal``); a card shows
  the text, never what the call sends.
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
           "destinations", "file_name", "page", "request_key", "same_destination",
           "words"]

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


#: Destination fields whose values are each a receiver of their own: a
#: recipient added or dropped leaves the others where they were
#: (:func:`_destination_set`). Named as :func:`_field_name` reads them.
_RECEIVER_FIELDS = frozenset({"to", "cc", "bcc", "recipient", "recipients", "email", "emails", "address",
                              "addresses", "attendees", "users", "logins", "phone", "phonenumber"})
#: The receivers of a field all belong to one sort: a person in ``to`` is the
#: same person in ``cc``.
_RECEIVER_SORT = {name: "who" for name in ("to", "cc", "bcc", "recipient", "recipients", "email", "emails",
                                             "address", "addresses", "attendees")}


def _field_name(name: Any) -> str:
    """An argument field's name as destinations are read: lower case, with no
    ``_``, ``-`` or space -- ``teamId``, ``team_id`` and ``Team-ID`` are one
    field (an MCP server names its own)."""
    return "".join(ch for ch in str(name or "").lower() if ch.isalnum())


def _given(tool: str, arguments: Any) -> list[tuple[str, Any]]:
    """``(field, value)`` for each destination field *tool* declares
    (``side_effects.DESTINATIONS``) that the call fills -- read by
    :func:`_field_name` -- or that the tool fills by default
    (``side_effects._DESTINATION_DEFAULTS``)."""
    from kazma_core.safety.side_effects import destination_defaults, destination_fields

    fields = destination_fields(tool) or ()
    if not fields or not isinstance(arguments, dict):
        return []
    named = {_field_name(k): v for k, v in arguments.items()}
    defaults = {_field_name(k): v for k, v in destination_defaults(tool).items()}
    out: list[tuple[str, Any]] = []
    for field in dict.fromkeys(_field_name(f) for f in fields):
        value = named.get(field)
        if value in _EMPTY:
            value = defaults.get(field)
        if value not in _EMPTY:
            out.append((field, value))
    return out


def _receivers(value: Any) -> list[Any]:
    """The receivers a receiver field names: each address, else each word
    (``"alice, bob"`` is two logins); an item that is not text, as it is."""
    items = value if isinstance(value, (list, tuple, set, frozenset)) else [value]
    out: list[Any] = []
    for item in items:
        if isinstance(item, str):
            found = sorted(_addresses(item))
            out.extend(found or [w.casefold() for w in words(item.replace(",", " ").replace(";", " "))])
        elif item not in _EMPTY:
            out.append(_fold(item))
    return out


def _destination_set(tool: str, arguments: Any) -> frozenset[str]:
    """Where the call goes, as a set: each receiver its own mark (a person
    in ``to``, ``cc`` or a list of guests), and the rest of what names the
    place -- a chat on its platform, a remote and a branch, an issue -- one
    mark together, the tool's defaults filled in. Empty when the tool
    declares no destination or the call names none. Two calls go to the same
    place when their sets share a mark (``effect_journal.Fence``): a cc added
    or one recipient dropped leaves the same person."""
    given = _given(tool, arguments)
    if not given:
        return frozenset()
    marks: set[str] = set()
    place: list[tuple[str, Any]] = []
    values = dict(given)
    backend = str(values.get("backend") or "").strip().casefold()
    for field, value in given:
        if field in _RECEIVER_FIELDS:
            sort = _RECEIVER_SORT.get(field, field)
            marks.update(_digest([sort, r]) for r in _receivers(value))
            continue
        if field in _COMMAND_FIELDS:
            place.append((field, " ".join(str(value or "").split())))
            continue
        try:
            normal: Any = _fold(_Reading().normal(field, value))
        except RecursionError:
            normal = "unreadable:" + uuid.uuid4().hex
        if field == "targetid" and backend and isinstance(normal, str) and normal.startswith(backend + ":"):
            normal = normal[len(backend) + 1:]  # "telegram:42" on telegram is chat 42
        place.append((field, normal))
    if place:
        marks.add(_digest(["place", sorted(place, key=lambda p: p[0])]))
    return frozenset(m[:24] for m in marks)


def destination_key(tool: str, arguments: Any) -> str:
    """:func:`_destination_set` as a receipt keeps it: its marks, sorted and
    space-separated; "" when the call names no destination (then it is
    compared by its tool: ``effect_journal.Fence``)."""
    return " ".join(sorted(_destination_set(tool, arguments)))


def same_destination(one: str, other: str) -> bool:
    """Whether two kept destinations (:func:`destination_key`) are the same
    place: both name none, or they share a mark."""
    a, b = set(str(one or "").split()), set(str(other or "").split())
    return (not a and not b) or bool(a & b)


def destination_text(tool: str, arguments: Any) -> str:
    """Where the call goes, as a card shows it: the declared destination
    fields' values, bounded; "" when it names none. Never what the call
    sends."""
    from kazma_core.safety.side_effects import destination_fields

    if not isinstance(arguments, dict):
        return ""
    named = {_field_name(k): v for k, v in arguments.items()}
    shown: list[str] = []
    for field in dict.fromkeys(_field_name(f) for f in destination_fields(tool) or ()):
        value = named.get(field)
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
