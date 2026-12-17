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
  final addresses are two pages: a host, a trailing slash or a query can
  name another document, and only a redirect seen by the fetch is evidence
  that two addresses name one. Both sides of a comparison -- the address a
  citation writes and the address read -- are read by the one rule for the
  text of an address (an escaped or typographic apostrophe or quote, Arabic
  written escaped or as letters);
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

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit, urlunsplit

from kazma_core.web_acquire.serp import urls_in_prose

__all__ = [
    "CitationReview",
    "Flagged",
    "ReadSource",
    "address_text",
    "page_identity",
    "review_citations",
    "split_sources",
    "urls_in_text",
]

logger = logging.getLogger(__name__)

#: An address in running text, only to take it out of a passage's words
#: (the addresses themselves are read by ``serp.urls_in_prose``).
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"`]+", re.I)
#: Typographic apostrophes and quotes, as their plain marks: a model curls
#: the apostrophe of ``/O'Brien`` in the address it cites.
_PLAIN_MARKS = str.maketrans({
    "‘": "'", "’": "'", "‛": "'", "ʼ": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
})
#: An escape that names a separator (``/ ? # & = + ;``) or the escape mark
#: itself: decoded, it would change what the address names, so it stays.
_STRUCTURAL_ESCAPE = re.compile(r"(%(?:2[3568BbFf]|3[BbDdFf]))")
#: A source file a passage may cite instead of a link.
_SOURCE_FILE = re.compile(r"(?<![\w-])(?:digest-)?(src-\d+)\.md\b")
#: Where a section ends: the next second-level heading or a rule.
_SECTION_END = re.compile(r"^(?:##\s|---\s*$)", re.M)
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


def address_text(text: str) -> str:
    """The one normal form of an address's text, for both sides of every
    comparison: escapes decoded (a separator's kept), compatibility forms
    composed (Arabic presentation forms are their letters) and typographic
    apostrophes and quotes plain."""
    pieces = _STRUCTURAL_ESCAPE.split(text or "")
    out: list[str] = []
    for index, piece in enumerate(pieces):
        if index % 2:
            out.append(piece.upper())  # a kept escape, its hex in one case
            continue
        try:
            piece = unquote(piece, encoding="utf-8", errors="strict")
        except UnicodeDecodeError:
            pass  # not text in UTF-8: compared as written
        out.append(unicodedata.normalize("NFKC", piece).translate(_PLAIN_MARKS))
    return "".join(out)


def _host(name: str) -> str:
    host = unicodedata.normalize("NFKC", name or "").lower()
    if host.isascii():
        return host
    try:
        return host.encode("idna").decode("ascii")  # an Arabic host as its DNS name
    except UnicodeError:
        return host


def page_identity(url: str) -> str:
    """The page an address names, for comparing two exact addresses: the
    scheme and host in lower case (a host in its DNS form), no default port,
    no fragment, an empty path as ``/``, and the path and query in their
    normal text (:func:`address_text`). Nothing else is merged: ``www.``, a
    trailing slash and the query can each name another page, and the run
    has no evidence that they do not. Prose punctuation is the reader's to
    take off (:func:`urls_in_text`), never this rule's: a receipt's address
    is exact."""
    raw = (url or "").strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return address_text(raw).casefold()
    scheme = parts.scheme.lower()
    host = _host(parts.hostname or "")
    if port is not None and (scheme, port) not in (("http", 80), ("https", 443)):
        host = f"{host}:{port}"
    path = parts.path or ("/" if host else "")
    return urlunsplit((scheme, host, address_text(path), address_text(parts.query), ""))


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
    return coverage(terms, material) >= _SUPPORT_SHARE


def _excerpt(passage: str) -> str:
    text = _URL_IN_TEXT.sub("", passage)
    text = re.sub(r"\s+", " ", text).strip(" -*")
    return text if len(text) <= _EXCERPT else text[: _EXCERPT - 1].rstrip() + "…"


def _sources_section(sources: list[ReadSource], words: dict[str, str]) -> str:
    lines = [f"## {words['sources']}", ""]
    for number, source in enumerate(sources, 1):
        line = f"{number}. {source.url}"
        if source.path:
            line += f" — `{source.path}`"
        others = [alias for alias in source.aliases if page_identity(alias) != page_identity(source.url)]
        if others:
            line += f" ({words['reached_from']}: " + ", ".join(others) + ")"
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
        lines.append(f"- {item.cited} — {reason}: “{item.passage}”")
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
