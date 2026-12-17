"""When two calls of an action outside Kazma are the same request (2026-12).

The one reading of an outside call's request and destinations, for the
receipts that keep such an action to one run (``effect_journal``) and the
plan check that matches a call to the step it closes (``step_proof``).

* :func:`request_key` -- the request with what does not change it taken out:
  outer whitespace, the case of an address, ``Bob <bob@x.org>`` beside
  ``bob@x.org``, a one-item list beside its item, an empty optional field.
  The active workspace is not part of it: the action reaches outside.
* :func:`destination_key` -- the tool and where it goes (addresses, pages,
  chats and files), whatever the body says. Within one turn, a call the
  model rewrote after a restart lost its first result is the same request
  when it goes to the same place (``effect_journal``).
* :func:`words`, :func:`address`, :func:`page` -- how a title or an argument
  names a destination, trimmed of brackets, quotes and punctuation in both
  languages, ``mailto:`` and ``www.`` read as the address and host they are.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

__all__ = ["ADDRESS_KEYS", "CHAT_KEYS", "FILE_ENDINGS", "PAGE_KEYS", "address", "destination_key", "destinations",
           "file_name", "is_file_key", "page", "request_key", "words"]

#: Argument names whose values are a message's recipients.
ADDRESS_KEYS = frozenset({"to", "cc", "bcc", "recipient", "recipients", "email", "emails", "address",
                          "addresses"})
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
#: The deepest and the most values one request is read to.
MAX_DEPTH = 6
MAX_VALUES = 2000


def is_file_key(key: str) -> bool:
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
    """One walk over a request's arguments, bounded (:data:`MAX_VALUES`)."""

    def __init__(self) -> None:
        self.seen = 0
        self.cut = False
        self.named: dict[str, set[Any]] = {"address": set(), "page": set(), "file": set(), "chat": set()}

    def normal(self, key: str, value: Any, depth: int) -> Any:
        self.seen += 1
        if self.seen > MAX_VALUES or depth > MAX_DEPTH:
            self.cut = True
            return None
        if isinstance(value, dict):
            out = {}
            for k in sorted(value, key=str):
                v = self.normal(str(k).lower(), value[k], depth + 1)
                if v not in (None, "", [], {}):
                    out[str(k)] = v
            return out
        if isinstance(value, (list, tuple, set, frozenset)):
            items = [self.normal(key, v, depth + 1) for v in value]
            items = [v for v in items if v not in (None, "", [], {})]
            if key in ADDRESS_KEYS:
                items = sorted({str(v) for v in items})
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
            elif is_file_key(key) and (name := file_name(text)):
                self.named["file"].add(name)
            return text
        return value


def _read(arguments: Any) -> _Reading:
    reading = _Reading()
    reading.normal("", arguments if isinstance(arguments, dict) else {"": arguments}, 0)
    return reading


def destinations(arguments: Any) -> tuple[dict[str, set[Any]], bool]:
    """Where the call goes, by sort (``address``, ``page``, ``file``,
    ``chat``), and whether the reading was cut short (:data:`MAX_VALUES`)."""
    reading = _read(arguments)
    return reading.named, reading.cut


def request_key(tool: str, arguments: Any) -> str:
    """The request of *tool* with *arguments*, normalised (module doc)."""
    normal = _Reading().normal("", arguments, 0)
    blob = json.dumps([str(tool or ""), normal], sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def destination_key(tool: str, arguments: Any) -> str:
    """*tool* and where the call goes, or "" when it names no destination."""
    named, _cut = destinations(arguments)
    places = sorted(f"{sort}:{place}" for sort, found in named.items() for place in map(str, found))
    if not places:
        return ""
    return hashlib.sha256(json.dumps([str(tool or ""), places], ensure_ascii=False).encode()).hexdigest()
