"""Centralized web search for research, agents, and future KB discovery.

The package re-exports :func:`search`; this module is ``serp`` (the results
page it returns) so that ``kazma_core.web_acquire.search`` names one thing,
the function (``tests/test_package_namespaces.py``).
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

__all__ = ["SearchResult", "extract_urls_from_search", "search", "urls_in_prose"]

logger = logging.getLogger(__name__)

#: An address in running text, up to a space or a mark no address holds
#: unescaped. Brackets and apostrophes stay in (``Mercury_(planet)``,
#: ``O'Brien``): what ends its sentence comes off after (:func:`_trim_prose_url`).
_PROSE_URL_RE = re.compile(r"https?://[^\s<>\"`]+", re.I)
#: A Markdown link's destination, ``[label](address)``: the address may hold
#: balanced parentheses, two levels deep.
_MD_LINK_RE = re.compile(r"\]\((https?://(?:[^\s()<>]|\((?:[^\s()<>]|\([^\s()<>]*\))*\))+)\)", re.I)
#: An address in angle brackets (a Markdown autolink, and RFC 3986's way to
#: set an address apart in text, ``<https://...>``): it ends at its ``>``,
#: and every mark before that is its own.
_AUTOLINK_RE = re.compile(r"<(https?://[^\s<>]+)>", re.I)


@dataclass
class SearchResult:
    """Markdown SERP plus parsed URLs for pipelines."""

    ok: bool
    query: str
    markdown: str = ""
    urls: list[str] = field(default_factory=list)
    #: Each result's title and snippet, by its URL (bounded): what the
    #: research ranker reads as evidence that a result is about its query.
    snippets: dict[str, str] = field(default_factory=dict)
    error: str | None = None
    latency_ms: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)


#: A result's own address in ``web_search``'s markdown.
_RESULT_URL_RE = re.compile(r"^\*\*URL:\*\*\s*(https?://\S+)", re.I | re.M)
#: How ``web_search`` begins a search that found nothing.
_EMPTY_PREFIX = "No web results for:"
#: The backends a search tried, on the line web_search writes them (read stripped).
_TRIED_RE = re.compile(r"^\*\*Backends tried:\*\*(.+)", re.M)
_CLOSERS = {")": "(", "]": "["}


#: What may end a sentence, a quotation or Markdown emphasis right after a
#: URL, in English and Arabic (the Arabic comma, semicolon and question
#: mark, the closing guillemet), straight or typographic.
_SENTENCE_END = ".,;:!?'\"*`،؛؟»’”›"


def _trim_prose_url(raw: str) -> str:
    """A URL found in running text, without the punctuation that ends its
    sentence: a trailing ``.``/``,``/``;``/``:``/``!``/``?``/quote (Arabic
    ones too), and a closing bracket only when it closes nothing inside the
    URL (``(see https://x.org/a)`` loses its ``)``; ``.../Mercury_(planet)``
    keeps it). Never for a result's own ``**URL:**`` line: that address is
    exact."""
    url = (raw or "").strip()
    while url:
        last = url[-1]
        if last in _SENTENCE_END:
            url = url[:-1]
        elif last in _CLOSERS and url.count(last) > url.count(_CLOSERS[last]):
            url = url[:-1]
        else:
            break
    return url


def urls_in_prose(text: str) -> list[str]:
    """The addresses in running text, in order, each exactly as written: an
    autolink's address (``<https://...>``) and a Markdown link's
    destination whole, and a bare address with its interior brackets and
    apostrophes, less the punctuation that ends its sentence
    (:func:`_trim_prose_url`). The one reader of addresses out of prose -- a
    search page with no result lines, a report's citations and its Sources
    list, a page's text.

    The old pattern stopped at the first ``)``, ``]`` or ``'``: before any
    trim could keep a balanced bracket, ``Mercury_(planet)`` was
    ``Mercury_(planet`` and ``/O'Brien`` was ``/O``. An autolink was read
    as prose: ``<https://x.example/study!>`` lost its ``!`` (recheck 2, X4)."""
    text = text or ""
    found: list[tuple[int, str]] = []
    masked = list(text)
    for pattern in (_AUTOLINK_RE, _MD_LINK_RE):
        for link in pattern.finditer("".join(masked)):
            found.append((link.start(1), link.group(1)))
            # Read once, as written: what is left of the text never reads it
            # again (a link's label that is an address ends at its "]").
            masked[link.start():link.end()] = " " * (link.end() - link.start())
    for bare in _PROSE_URL_RE.finditer("".join(masked)):
        url = _trim_prose_url(bare.group(0))
        if len(url) > len("https://"):
            found.append((bare.start(), url))
    return [url for _start, url in sorted(found, key=lambda item: item[0])]


def extract_urls_from_search(markdown: str) -> list[str]:
    """Extract unique http(s) URLs from search markdown (order preserved).

    ``web_search``'s markdown names each result on a ``**URL:**`` line; when
    it has those lines they are the results, kept exactly as the engine gave
    them. Every other URL in it is not a result: a snippet's text, or the
    backends it tried ("searxng:empty@http://host.docker.internal:8088"),
    which made an empty search "ok" with one candidate -- the search engine's
    own address (live 2026-10-31, a deep research). An empty search's text
    has no result. Markdown with no such lines is read for any URL as prose
    is (:func:`urls_in_prose`): each address whole, its sentence punctuation
    trimmed.
    """
    text = markdown or ""
    if text.lstrip().startswith(_EMPTY_PREFIX):
        return []
    structured = [m.group(1).strip() for m in _RESULT_URL_RE.finditer(text)]
    found = structured or urls_in_prose(text)
    seen: set[str] = set()
    out: list[str] = []
    for u in found:
        if u in seen:
            continue
        # Skip obvious non-content
        host = (urlparse(u).hostname or "").lower()
        if not host or host in ("example.com", "localhost"):
            continue
        seen.add(u)
        out.append(u)
    return out


#: Characters of a result's title and snippet kept for ranking.
_SNIPPET_MAX = 400


def _snippets_by_url(markdown: str) -> dict[str, str]:
    """Each result's title and snippet from ``web_search``'s markdown
    (``## n. title`` / ``**URL:** href`` / body), by URL."""
    out: dict[str, str] = {}
    title, url, body = "", "", []

    def flush() -> None:
        if url and url not in out:
            out[url] = " ".join([title, *body]).strip()[:_SNIPPET_MAX]

    for line in (markdown or "").splitlines():
        heading = re.match(r"^##\s+\d+\.\s*(.*)$", line)
        if heading:
            flush()
            title, url, body = heading.group(1).strip(), "", []
            continue
        found = _RESULT_URL_RE.match(line)
        if found:
            url = found.group(1).strip()
        elif title and line.strip():
            body.append(line.strip())
    flush()
    return out


async def search(
    query: str,
    *,
    max_results: int = 8,
    purpose: str = "generic",
) -> SearchResult:
    """Run multi-backend web search (SearXNG → DuckDuckGo → …).

    Args:
        query: Search string.
        max_results: Cap (tool clamps 1–15).
        purpose: Caller tag — ``research`` | ``kb`` | ``generic``.
    """
    q = (query or "").strip()
    t0 = time.perf_counter()
    if not q:
        return SearchResult(
            ok=False, query="", error="empty query", meta={"purpose": purpose}
        )

    try:
        from kazma_core.tools.web_search import web_search

        md = await web_search(q, max_results=max_results)
    except Exception as exc:
        ms = (time.perf_counter() - t0) * 1000
        logger.debug("[web_acquire] search failed purpose=%s", purpose, exc_info=True)
        return SearchResult(
            ok=False,
            query=q,
            error=f"{type(exc).__name__}: {exc}"[:300],
            latency_ms=round(ms, 1),
            meta={"purpose": purpose},
        )

    ms = (time.perf_counter() - t0) * 1000
    md = md if isinstance(md, str) else str(md or "")
    if md.startswith("Error:"):
        return SearchResult(
            ok=False,
            query=q,
            markdown=md,
            error=md[6:].strip() or md,
            latency_ms=round(ms, 1),
            meta={"purpose": purpose},
        )
    urls = extract_urls_from_search(md)
    # A search is empty when it gave no result address, whatever its text
    # says: the empty page begins "No web results", which the old test for
    # "no results" missed, and recorded the search as a success.
    return SearchResult(
        ok=bool(urls),
        query=q,
        markdown=md,
        urls=urls,
        snippets={u: t for u, t in _snippets_by_url(md).items() if u in urls},
        error=None if urls else _empty_reason(md),
        latency_ms=round(ms, 1),
        meta={"purpose": purpose, "url_count": len(urls)},
    )


def _empty_reason(markdown: str) -> str:
    """Why a search gave no result address: the backends it tried, as
    ``web_search`` lists them, when it says."""
    tried = _TRIED_RE.search(markdown or "")
    if tried:
        return f"no results (backends tried: {tried.group(1).strip()[:240]})"
    return "no results"
