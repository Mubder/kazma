"""What a research report may cite: the pages the run really read.

The one place that decides which page a citation names and whether the run
read it. The synthesis model is asked to cite its sources, and it can cite a
page no fetch ever returned, or list it under Sources; the report rubric then
compared the body's links with the report's own tail, which held that same
list and the pipeline log's discovery and failure lines, so an unread link
"resolved". Now:

* a page's identity is its address as read (the final address after
  redirects, when the backend established it: :func:`page_identity`); two
  requested addresses that reached one page are one source. Two different
  final addresses are two pages: a host, a port, a trailing slash or a
  query can name another document, and only a redirect seen by the fetch
  is evidence that two addresses name one. Both sides of a comparison --
  the address a citation writes and the address read -- are read by the
  one rule for an address, which merges only what RFC 3986 calls one
  request (:func:`page_identity`): the scheme and host case, the host's
  DNS form (UTS #46 non-transitional: ß, ς and the joiners stay), an IPv6
  address in one spelling, a default port, an escape's hex case, the
  escape of an unreserved character, and a character beyond ASCII written
  as its UTF-8 escapes (RFC 3987, as every client sends it). The escape of
  any other character stays, so ``%28`` is never ``(`` (recheck 3, Y1),
  dot-segments are left as written, and nothing is folded as text is: a
  look-alike of a separator, a ligature or a curled apostrophe is another
  character, and another address (recheck 2, X2);
* every cited link and source file in the body is checked against the run's
  manifest of sources read (:class:`ReadSource`): a page not among them is
  flagged ``not_read``; a passage whose words the page's material (what the
  synthesis was given) does not hold is flagged ``not_supported``, in either
  language -- a passage in another script than its page is not judged by
  words, only by having been read;
* the model's own Sources list is replaced by one made from the manifest,
  and flagged citations are listed in a section of their own before it, in
  the report's language.

Everything here is pure (no I/O): the pipeline reads the material.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import idna

from kazma_core.web_acquire.serp import urls_in_prose

__all__ = [
    "CitationReview",
    "Flagged",
    "ReadSource",
    "page_identity",
    "review_citations",
    "split_sources",
    "urls_in_text",
]

logger = logging.getLogger(__name__)

#: An address in running text, only to take it out of a passage's words
#: (the addresses themselves are read by ``serp.urls_in_prose``).
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"`]+", re.I)
#: RFC 3986's unreserved characters (section 2.3): the only ones whose
#: escape names the same request as the character (section 6.2.2.2).
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_HEX_DIGITS = frozenset("0123456789ABCDEFabcdef")
#: Ports a scheme names when it names none.
_DEFAULT_PORTS = {"http": 80, "https": 443}
#: Before the text of an address no parse could read: it names only itself,
#: never a parsed address (no parsed form holds a control character).
_UNPARSED = "\x00unparsed\x00"
#: A source file a passage may cite instead of a link.
_SOURCE_FILE = re.compile(r"(?<![\w-])(?:digest-)?(src-\d+)\.md\b")
#: Where a section ends: the next second-level heading or a rule.
_SECTION_END = re.compile(r"^(?:##\s|(?:---\s*$))", re.M)
#: A passage with fewer content words than this is not judged by its words.
_JUDGED_TERMS = 4
#: The share of a passage's content words its page's material must hold.
_SUPPORT_SHARE = 0.2
_EXCERPT = 120


def urls_in_text(text: str) -> list[str]:
    """The links in *text*, in order, each exactly as written: a Markdown
    link's destination whole, a bare address with its interior apostrophes
    and balanced brackets, without the punctuation that ends its sentence
    (``serp.urls_in_prose``, the one reader of addresses in prose)."""
    return urls_in_prose(text)


def _target_text(text: str, *, path: bool) -> str:
    """The one normal form of an address's path (*path*) or query, for both
    sides of every comparison, by RFC 3986 section 6.2.2 and nothing more:

    * an escape's hex in upper case (6.2.2.1);
    * the escape of an unreserved character is that character (6.2.2.2) --
      but an escaped dot stays in a path, where it could make a dot-segment;
    * the escape of every other character stays: a delimiter, a
      sub-delimiter (``%28`` is not ``(``: a server may route them apart,
      recheck 3, Y1), ``%`` itself, a control and any byte beyond ASCII;
    * a character beyond ASCII written as itself is its UTF-8 escapes (an
      IRI's address, RFC 3987 section 3.1, as every client sends it), so
      Arabic written as letters or escaped is one request;
    * every ASCII character written stays as written, and dot-segments
      (``/./``, ``/../``) are left alone: clients resolve them differently.

    No Unicode folding: NFKC made the escaped fullwidth solidus of
    ``/chapter%EF%BC%8F1`` a ``/`` (recheck 2, X2). Raises ValueError for
    text no request can carry as written (a ``%`` that starts no escape, a
    control character or a space, a lone surrogate): such an address is
    only itself (:func:`page_identity`)."""
    out: list[str] = []
    at = 0
    while at < len(text):
        char = text[at]
        if char == "%":
            pair = text[at + 1:at + 3]
            if len(pair) != 2 or not set(pair) <= _HEX_DIGITS:
                raise ValueError("a % that starts no escape")
            named = chr(int(pair, 16))
            out.append(named if named in _UNRESERVED and not (path and named == ".") else f"%{pair.upper()}")
            at += 3
            continue
        if char <= " " or char == "\x7f":
            raise ValueError("a control character or a space in an address")
        if char.isascii():
            out.append(char)
        else:
            out.append("".join(f"%{byte:02X}" for byte in char.encode("utf-8")))  # a surrogate raises
        at += 1
    return "".join(out)


def _host(name: str) -> str:
    """A host as the request names it: an IPv6 address in its one spelling
    in its brackets (so its last group is never a port), an ASCII name in
    lower case, and any other name in its DNS form by UTS #46
    non-transitional processing (case and width mapped as a browser maps
    them; ß, ς and the joiners kept, so ``faß.example`` is
    ``xn--fa-hia.example``, never ``fass.example`` -- the IDNA 2003 codec
    of the standard library folded them, recheck 3, R1/N11). A name no
    IDNA processing accepts stays as written: it names only itself."""
    if name.startswith("["):
        literal = name[1:-1]
        try:
            return f"[{ipaddress.IPv6Address(literal).compressed}]"
        except ValueError:
            return name
    if name.isascii():
        return name.lower()
    try:
        return idna.encode(name, uts46=True, transitional=False).decode("ascii")
    except (idna.IDNAError, UnicodeError):
        return name


def _authority(netloc: str) -> tuple[str, str]:
    """``(userinfo, host)`` of *netloc* as written (the case of the host
    kept for :func:`_host`; ``urlsplit``'s ``hostname`` lower-cases it by
    Python's own rules first). The userinfo is part of the request (its
    credentials go in a header): one address with it and one without are
    two."""
    userinfo, at, hostport = netloc.rpartition("@")
    if hostport.startswith("["):
        host = hostport[:hostport.index("]") + 1] if "]" in hostport else hostport
    else:
        host = hostport.partition(":")[0]
    return (userinfo + at, host)


def page_identity(url: str) -> str:
    """The page an address names, for comparing two exact addresses: the
    scheme in lower case, the userinfo kept, the host as the request names
    it (:func:`_host`), the port unless it is the scheme's default, no
    fragment (never sent), an empty path as ``/``, and the path and query
    in their normal form (:func:`_target_text`); a ``?`` with nothing
    after it stays (RFC 3986 section 6.2.3). Nothing else is merged:
    ``www.``, a trailing slash, a port, a reserved character's escape and
    the query can each name another page, and the run has no evidence that
    they do not. An address no parse can read is only itself. Prose
    punctuation is the reader's to take off (:func:`urls_in_text`), never
    this rule's: a receipt's address is exact."""
    raw = (url or "").strip()
    try:
        if any(char <= " " or char == "\x7f" for char in raw):
            raise ValueError("urlsplit drops a tab or a newline: the address is only itself")
        parts = urlsplit(raw)
        port = parts.port
        userinfo, name = _authority(parts.netloc)
        host = _host(name)
        scheme = parts.scheme.lower()
        if port is not None and _DEFAULT_PORTS.get(scheme) != port:
            host = f"{host}:{port}"
        path = _target_text(parts.path or ("/" if host else ""), path=True)
        query = _target_text(parts.query, path=False)
        userinfo = _target_text(userinfo, path=False)
    except ValueError:
        return _UNPARSED + raw
    identity = urlunsplit((scheme, userinfo + host, path, query, ""))
    if not query and "?" in raw.partition("#")[0]:
        identity += "?"  # an empty query is still a query
    return identity


def _sources_heading() -> re.Pattern[str]:
    """The Sources heading in every language a report is written in: the
    report's own word for it (``research_synthesize.REPORT_WORDS``)."""
    from kazma_core.tools.research_synthesize import REPORT_WORDS

    names = "|".join(sorted({re.escape(words["sources"]) for words in REPORT_WORDS.values()}))
    return re.compile(rf"^##\s+({names})\b.*$", re.I | re.M)


def split_sources(text: str) -> tuple[str, str, str]:
    """``(body, sources section, rest)``: the body is everything before the
    last Sources heading (in either language), the section runs from that
    heading to the next second-level heading or rule, and the rest is what
    follows (the claims and the pipeline log). Without the heading, the
    whole text is body."""
    text = text or ""
    found = list(_sources_heading().finditer(text))
    if not found:
        return text, "", ""
    cut = found[-1]
    tail = text[cut.end():]
    end = _SECTION_END.search(tail)
    if end is None:
        return text[: cut.start()], tail, ""
    return text[: cut.start()], tail[: end.start()], tail[end.start():]


@dataclass(frozen=True)
class ReadSource:
    """One source the run read and gave to the synthesis.

    *url*: the page as read (its final address when known); *aliases*: other
    addresses that reached the same page (the one asked for, a duplicate's);
    *path*: its saved extract; *material*: the text the synthesis was given
    for it (its digest); *identity_known*: False when the backend did not
    establish where the request ended (the address asked for stands in)."""

    url: str
    path: str = ""
    material: str = ""
    aliases: tuple[str, ...] = ()
    identity_known: bool = True

    def identities(self) -> set[str]:
        return {page_identity(u) for u in (self.url, *self.aliases) if u}

    def file_key(self) -> str:
        found = _SOURCE_FILE.search(self.path.replace("\\", "/").rsplit("/", 1)[-1])
        return found.group(1) if found else ""


@dataclass(frozen=True)
class Flagged:
    """A citation the sources read do not back: *cited* (a link or a source
    file), *reason* (``not_read`` / ``not_supported``) and the passage."""

    cited: str
    reason: str
    passage: str


@dataclass
class CitationReview:
    """The checked report text, what was flagged and which sources were cited."""

    text: str
    flagged: list[Flagged] = field(default_factory=list)
    cited: set[str] = field(default_factory=set)
    checked: int = 0


def _passages(body: str) -> list[str]:
    """The body's passages: paragraphs, and each list item on its own."""
    body = re.sub(r"```.*?```", "", body or "", flags=re.S)
    out: list[str] = []
    for block in re.split(r"\n\s*\n", body):
        current: list[str] = []
        for line in block.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if re.match(r"^(?:[-*+]|\d+[.)])\s", stripped) and current:
                out.append(" ".join(current))
                current = []
            current.append(stripped)
        if current:
            out.append(" ".join(current))
    return out


def _supports(passage: str, material: str) -> bool:
    """Whether *material* holds enough of *passage*'s content words to back
    it. A short passage, or one in another script than its material (an
    Arabic report over English pages), is not judged by words."""
    from kazma_core.documents.arabic import is_rtl_dominant
    from kazma_core.memory.query_terms import content_terms, coverage

    words = _URL_IN_TEXT.sub(" ", passage)
    words = _SOURCE_FILE.sub(" ", words)
    terms = content_terms(words)
    if len(terms) < _JUDGED_TERMS or not material.strip():
        return len(terms) < _JUDGED_TERMS
    if is_rtl_dominant(words) != is_rtl_dominant(material):
        return True
    # The passage as written: an Arabic word of it also meets the page's
    # word without the preposition or the "my" it carries (query_terms).
    return coverage(terms, material, asked=words) >= _SUPPORT_SHARE


def _excerpt(passage: str) -> str:
    text = _URL_IN_TEXT.sub("", passage)
    text = re.sub(r"\s+", " ", text).strip(" -*")
    return text if len(text) <= _EXCERPT else text[: _EXCERPT - 1].rstrip() + "…"


def _written_whole(url: str) -> str:
    """*url* written so the one reader of addresses (:func:`urls_in_text`)
    reads it back whole wherever it stands: bare when it does, else as an
    autolink (``<url>``). Bare, ``/study!`` was read back as ``/study``, and
    the rubric checked a citation against an address the run never read
    (recheck 2, X4)."""
    if urls_in_prose(f"({url}),") == [url] or any(mark in url for mark in "<> \t\n"):
        return url
    return f"<{url}>"


def _sources_section(sources: list[ReadSource], words: dict[str, str]) -> str:
    lines = [f"## {words['sources']}", ""]
    for number, source in enumerate(sources, 1):
        line = f"{number}. {_written_whole(source.url)}"
        if source.path:
            line += f" — `{source.path}`"
        others = [alias for alias in source.aliases if page_identity(alias) != page_identity(source.url)]
        if others:
            line += f" ({words['reached_from']}: " + ", ".join(map(_written_whole, others)) + ")"
        if not source.identity_known:
            line += f" ({words['address_unconfirmed']})"
        lines.append(line)
    if not sources:
        lines.append(f"_{words['no_sources']}_")
    return "\n".join(lines) + "\n"


def _flagged_section(flagged: list[Flagged], words: dict[str, str]) -> str:
    lines = [f"## {words['unbacked']}", ""]
    for item in flagged:
        reason = words[item.reason]
        cited = _written_whole(item.cited) if item.cited.lower().startswith(("http://", "https://")) else item.cited
        lines.append(f"- {cited} — {reason}: “{item.passage}”")
    return "\n".join(lines) + "\n"


def review_citations(text: str, sources: list[ReadSource], *, words: dict[str, str]) -> CitationReview:
    """Check *text*'s citations against *sources* (the pages read), replace
    its Sources list with the manifest's, and list what it cites that they
    do not back. *words*: the report's own words in its language
    (``research_synthesize.report_words``)."""
    body, _model_sources, rest = split_sources(text)
    by_identity: dict[str, ReadSource] = {}
    by_file: dict[str, ReadSource] = {}
    for source in sources:
        for identity in source.identities():
            by_identity.setdefault(identity, source)
        if source.file_key():
            by_file.setdefault(source.file_key(), source)
    review = CitationReview(text="")
    seen: set[tuple[str, str]] = set()
    for passage in _passages(body):
        cited: list[tuple[str, ReadSource | None]] = []
        for url in urls_in_text(passage):
            cited.append((url, by_identity.get(page_identity(url))))
        for match in _SOURCE_FILE.finditer(passage):
            cited.append((match.group(0), by_file.get(match.group(1))))
        for name, source in cited:
            review.checked += 1
            if source is None:
                reason = "not_read"
            elif not _supports(passage, source.material):
                reason = "not_supported"
            else:
                review.cited.add(source.url)
                continue
            if (name, reason) not in seen:
                seen.add((name, reason))
                review.flagged.append(Flagged(cited=name, reason=reason, passage=_excerpt(passage)))
    parts = [body.rstrip(), ""]
    if review.flagged:
        parts += [_flagged_section(review.flagged, words)]
    parts += [_sources_section(sources, words)]
    if rest.strip():
        parts += [rest.strip(), ""]
    review.text = "\n".join(parts)
    return review
