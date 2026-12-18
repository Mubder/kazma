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
  the text, never what the call sends. The same place written another way is
  one place (the review-6 finding L4): a chat as ``telegram:42`` or as ``42``
  on Telegram (:func:`_chat_place`), a git remote by its name and by its
  address (:func:`remote_pages`, the repository's own config: one that
  cannot be read leaves the name, so the same text always meets -- R7-4), a
  push's branch as written and as it resolves (none named, ``HEAD``: the
  checked-out one, from ``HEAD`` -- R7-4b), and a command by what it
  reaches -- the remote and branch of its ``git push``, the pages it sends
  to, the addresses it names (:func:`_command_marks`); a command none of that
  names is compared by its whole text.
* :func:`git_pushes`, :func:`remote_pages` -- the ``git push`` segments of a
  command and the address of a remote, read from the workspace repository's
  config (read-only, never git itself or the network): the receipts and a
  plan step's proof (``step_proof``) read pushes by them.
* :func:`destinations`, :func:`words`, :func:`address`, :func:`page` -- how a
  plan step's title or a call's arguments name an address, a page or a file
  (``step_proof``), trimmed of brackets, quotes and punctuation in both
  languages, ``mailto:`` and ``www.`` read as the address and host they are.
"""

from __future__ import annotations

import configparser
import hashlib
import itertools
import json
import logging
import shlex
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

__all__ = ["ADDRESS_KEYS", "CHAT_KEYS", "FILE_ENDINGS", "PAGE_KEYS", "address", "destination_key", "destination_text",
           "destinations", "file_name", "git_pushes", "page", "remote_pages", "request_key", "same_destination",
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


def git_pushes(text: str) -> list[tuple[str, str]]:
    """``(remote, what)`` of each ``git push`` segment of the command *text*,
    as written: the remote (``origin`` when the push names none) and the
    refspecs after it (``""`` when none). Segments split at ``;``, ``&&``,
    ``||`` and ``|``; linear."""
    try:
        lexer = shlex.shlex(str(text or ""), posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        tokens = str(text or "").split()
    pushes: list[tuple[str, str]] = []
    segment: list[str] = []
    for token in [*tokens, ";"]:
        if token and set(token) <= set(";&|"):
            program = segment[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe") if segment else ""
            if program == "git" and "push" in segment[1:]:
                rest = [w for w in segment[segment.index("push") + 1:] if not w.startswith("-")]
                pushes.append((rest[0] if rest else "origin", " ".join(rest[1:])))
            segment = []
        else:
            segment.append(token)
    return pushes


def _git_folders(root: Path) -> tuple[Path, Path] | None:
    """``(its own folder, the common folder)`` of the repository at *root*:
    its ``.git`` folder twice, or for a worktree or submodule (``.git`` a
    file naming the folder) that folder and the one its ``commondir`` names.
    None when *root* holds no repository."""
    dot = root / ".git"
    if dot.is_dir():
        return dot, dot
    if not dot.is_file():
        return None
    line = dot.read_text(encoding="utf-8", errors="replace").strip()
    if not line.startswith("gitdir:"):
        return None
    folder = (root / line[len("gitdir:"):].strip()).resolve()
    common = folder / "commondir"
    if common.is_file():
        return folder, (folder / common.read_text(encoding="utf-8", errors="replace").strip()).resolve()
    return folder, folder


def _git_config(root: Path) -> Path | None:
    """The config file of the repository at *root*: the common folder's
    (:func:`_git_folders`)."""
    folders = _git_folders(root)
    if folders is None:
        return None
    config = folders[1] / "config"
    return config if config.is_file() else None


def _current_branch() -> str:
    """The branch checked out in the workspace's repository, read from its
    own ``HEAD`` file (read-only, never git itself); "" when detached, when
    there is no repository, or when it cannot be read (said). A push that
    names no branch, or ``HEAD``, pushes it (the review-7 finding R7-4b).
    Blocking (a file read)."""
    try:
        from kazma_core.workspace.binding import resolve_active_root

        folders = _git_folders(Path(resolve_active_root()))
        if folders is None:
            return ""
        head = (folders[0] / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
    except FileNotFoundError:
        return ""
    except (OSError, RuntimeError, ValueError):
        logger.warning("[outside] the workspace's checked-out branch could not be read", exc_info=True)
        return ""
    ref = head[len("ref:"):].strip() if head.startswith("ref:") else ""
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ""


def _branch_of(spec: str) -> str:
    """The branch a refspec pushes to, as written: ``+src:dst`` is ``dst``,
    ``refs/heads/`` dropped; ``HEAD`` and ``@`` stay (:func:`_pushed`)."""
    spec = spec.strip().lstrip("+")
    spec = spec.rsplit(":", 1)[1] if ":" in spec else spec
    return spec[len("refs/heads/"):] if spec.startswith("refs/heads/") else spec


def _pushed(what: str) -> list[str]:
    """How a push's refspecs *what* (as :func:`git_pushes` reads them) are
    compared: as written, and -- when it names no branch, ``HEAD`` or ``@``,
    or a ``src:dst`` -- the branches they push to, the checked-out one read
    from ``HEAD`` (:func:`_current_branch`). Any form two pushes share is the
    same place; the written form is always there, so the same text always
    meets, ``HEAD`` read or not. Blocking (``HEAD``, only when needed)."""
    written = what.casefold()
    specs = what.split() or [""]
    branches = [_branch_of(s) for s in specs]
    if any(b in ("", "HEAD", "@") for b in branches):
        here = _current_branch()
        branches = [here if b in ("", "HEAD", "@") else b for b in branches]
        if not all(branches):
            return [written]
    resolved = " ".join(sorted(b.casefold() for b in branches))
    return list(dict.fromkeys([written, resolved]))


def _remote_address(remote: str) -> tuple[str, str] | None:
    """The page an address of a git remote is (``git@host:owner/repo.git``
    and ``ssh://`` read as ``https://host/owner/repo``), or None."""
    url = str(remote or "").strip()
    if url.startswith("ssh://"):
        url = "https://" + url[len("ssh://"):].split("@", 1)[-1]
    elif "@" in url and ":" in url and "://" not in url:
        host_part, _, path = url.split("@", 1)[1].partition(":")
        url = f"https://{host_part}/{path}"
    found = page(url)
    if found is None:
        return None
    host, path = found
    return host.split(":", 1)[0], path.removesuffix(".git")


def remote_pages(remotes: list[str]) -> dict[str, tuple[str, str] | None]:
    """The page each of *remotes* is: an address as written, a remote's name
    by the workspace repository's own config (read-only, never git or the
    network); None for a name it does not hold. A config that cannot be read
    is said, and its names are None. Blocking (a file read)."""
    out: dict[str, tuple[str, str] | None] = {r: _remote_address(r) for r in dict.fromkeys(remotes)}
    named = [r for r, found in out.items() if found is None]
    if not named:
        return out
    try:
        from kazma_core.workspace.binding import resolve_active_root

        config_path = _git_config(Path(resolve_active_root()))
        if config_path is None:
            return out
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(config_path, encoding="utf-8")
    except (OSError, configparser.Error, RuntimeError, ValueError):
        logger.warning("[outside] the workspace's git remotes could not be read", exc_info=True)
        return out
    for name in named:
        url = config.get(f'remote "{name}"', "url", fallback="")
        out[name] = _remote_address(url) if url else None
    return out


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


#: Destination fields naming a chat or an account on a chat platform: a
#: value written ``telegram:42`` is chat 42 on Telegram (:func:`_chat_place`).
_CHAT_ID_FIELDS = frozenset({"targetid", "recipientid", "chatid", "channelid", "userid", "conversationid"})
#: Destination fields naming a git remote, by its name or its address.
_REMOTE_FIELDS = frozenset({"remote"})


def _chat_place(value: Any, platform: str, *, has_field: bool) -> tuple[str, Any]:
    """``(platform, chat)`` of a chat-id *value*: ``telegram:42`` is chat 42
    on Telegram -- the tool's own platform field (*platform*, its default
    filled in) when it names one, else the prefix; a prefix naming another
    platform than the field's is another place, kept as written. A tool with
    no platform field is its own platform: the prefix is only dropped."""
    from kazma_core.spaces.chat_links import PLATFORMS

    if not isinstance(value, str):
        return platform, value
    prefix, sep, rest = value.partition(":")
    if not sep or prefix not in PLATFORMS or not rest:
        return platform, value
    if not has_field:
        return platform, rest
    if not platform or platform == prefix:
        return prefix, rest
    return platform, value


def _remote_forms(remote: str, page_of: tuple[str, str] | None) -> list[Any]:
    """How a git remote is compared: always as written (its name, folded),
    and as its address when the repository's config or the text names one --
    any form two pushes share is the same place, so a config that cannot be
    read never makes the same text two places (the review-7 finding R7-4)."""
    forms: list[Any] = [remote.strip().casefold()]
    if page_of is not None:
        forms.append(list(page_of))
    return forms


def _command_marks(command: Any) -> set[str]:
    """What a command reaches, where the command parser says it: each ``git
    push``'s remote -- by its name and by its address, when the workspace's
    repository names one (:func:`remote_pages`) -- with the branches it
    pushes, as written and as they resolve (:func:`_pushed`); each page it
    names; each address it names. Empty when it names none: then it is
    compared by its whole text. Blocking (the repository's config and
    ``HEAD``, for a push)."""
    text = str(command or "")
    marks: set[str] = set()
    pushes = git_pushes(text)
    if pushes:
        pages = remote_pages([remote for remote, _what in pushes])
        for remote, what in pushes:
            marks.update(_digest(["push", where, branch])
                         for where in _remote_forms(remote, pages.get(remote)) for branch in _pushed(what))
    for word in words(text):
        if (found := page(word)) is not None:
            marks.add(_digest(["page", list(found)]))
        elif who := address(word):
            marks.add(_digest(["who", who]))
    return marks


def _destination_set(tool: str, arguments: Any) -> frozenset[str]:
    """Where the call goes, as a set: each receiver its own mark (a person
    in ``to``, ``cc`` or a list of guests), and the rest of what names the
    place -- a chat on its platform, a remote and a branch, an issue -- one
    mark together, the tool's defaults filled in. Empty when the tool
    declares no destination or the call names none. Two calls go to the same
    place when their sets share a mark (``effect_journal.Fence``): a cc added
    or one recipient dropped leaves the same person.

    The same place written another way is one place: a chat id with its
    platform's prefix (:func:`_chat_place`), a remote by its name or its
    address (:func:`remote_pages`), a command by what it reaches
    (:func:`_command_marks`; its whole text only when it names nothing).
    Blocking (a git remote's name is read in the repository's config)."""
    from kazma_core.safety.side_effects import destination_platform_field

    given = _given(tool, arguments)
    if not given:
        return frozenset()
    marks: set[str] = set()
    # Each field of the place with the forms it is compared in: one mark for
    # each choice of a form per field (a remote by its name and its address;
    # a branch as written and as it resolves).
    place: list[tuple[str, list[Any]]] = []
    values = dict(given)
    platform_field = _field_name(destination_platform_field(tool))
    platform = str(values.get(platform_field) or "").strip().casefold() if platform_field else ""
    for field, value in given:
        if field in _RECEIVER_FIELDS:
            sort = _RECEIVER_SORT.get(field, field)
            marks.update(_digest([sort, r]) for r in _receivers(value))
            continue
        if field in _COMMAND_FIELDS:
            reached = _command_marks(value) if field == "command" else set()
            if reached:
                marks.update(reached)
            else:
                place.append((field, [" ".join(str(value or "").split())]))
            continue
        if platform_field and field == platform_field:
            continue  # said once below, as the chat's platform
        try:
            normal: Any = _fold(_Reading().normal(field, value))
        except RecursionError:
            normal = "unreadable:" + uuid.uuid4().hex
        if field in _CHAT_ID_FIELDS:
            platform, normal = _chat_place(normal, platform, has_field=bool(platform_field))
        elif field in _REMOTE_FIELDS and isinstance(normal, str):
            name = str(value).strip()
            place.append((field, _remote_forms(name, remote_pages([name]).get(name))))
            continue
        elif field in _BRANCH_FIELDS and isinstance(normal, str) and _pushes_a_branch(tool):
            place.append((field, _pushed(str(value).strip())))
            continue
        place.append((field, [normal]))
    if _pushes_a_branch(tool) and not any(field in _BRANCH_FIELDS for field, _forms in place):
        # The tool pushes the checked-out branch when the call names none.
        place.append(("branch", [None, *_pushed("")[1:]]))
    if platform:
        place.append(("platform", [platform]))
    if place:
        for chosen in itertools.product(*(forms for _field, forms in place)):
            named = [(field, form) for (field, _forms), form in zip(place, chosen, strict=True) if form is not None]
            marks.add(_digest(["place", sorted(named, key=lambda p: p[0])]))
    return frozenset(m[:24] for m in marks)


#: Destination fields naming the branch a git tool pushes (:func:`_pushed`).
_BRANCH_FIELDS = frozenset({"branch"})


def _pushes_a_branch(tool: str) -> bool:
    """Whether *tool* declares a remote and a branch: a push, whose branch is
    the checked-out one when the call names none or ``HEAD``."""
    from kazma_core.safety.side_effects import destination_fields

    fields = {_field_name(f) for f in destination_fields(tool) or ()}
    return bool(fields & _REMOTE_FIELDS) and bool(fields & _BRANCH_FIELDS)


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
