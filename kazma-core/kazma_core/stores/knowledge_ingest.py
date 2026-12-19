"""Knowledge ingestion — full-tree discovery + tiered fetch + chunk + index.

This module turns one URL into a fully indexed Knowledge Library.  It is
the most opinionated piece of the Knowledge Library subsystem because it
has to handle real-world doc sites (e.g. Meta WhatsApp Cloud API), which
combine four problems no off-the-shelf crawler solves well together:

1. **Depth.**  A doc site is a tree of dozens-to-hundreds of pages.  The
   shared research ``crawl_site`` caps at 8/50 pages — far too few.
2. **Tabs.**  Tabbed content is shipped in the DOM behind
   ``display:none``/``aria-hidden`` and revealed on click.  The default
   extractor (``trafilatura``) discards hidden DOM, so all per-tab
   parameter tables and examples vanish.
3. **SPA nav.**  Navigation links are injected by JavaScript and absent
   from the initial HTML a plain ``httpx`` fetch returns, so a naive BFS
   link-walker never sees half the tree.
4. **Scope.**  "Same-domain" is too lax — it would let a WhatsApp doc
   crawl wander into Facebook Marketing API docs.

The pipeline:

    discover_pages(seed)
       ├─ robots.txt → Sitemap: directives
       ├─ /sitemap.xml, /sitemap_index.xml, /docs/sitemap.xml
       └─ BFS + Playwright link-walk fallback (path-prefix scoped)

    per page →
       └─ fetch_text(url, purpose="kb", scope_check=...)
          (shared static/hidden-panel extraction and bounded local tab rendering)

    chunk_markdown_doc → KnowledgeIndex.index (SQLite + ChromaDB + FTS5)

The ingestion runs as a background ``asyncio`` task that yields progress
records (discovered / fetched / ingested / failed / current_url) which the
UI and the ``/kb`` slash commands surface live.

Text and link discovery use :func:`kazma_core.web_acquire.fetch_text` with
explicit scope. Knowledge extraction retains hidden panels and captures each
supported lazy tab through the shared bounded renderer. Hosted discovery is
refused when navigation scope cannot be enforced; no second KB text ladder
may bypass a failed or partial shared acquisition.
"""

from __future__ import annotations

from kazma_core.web_acquire.origins import polite_requests
from kazma_core.web_acquire.robots import crawl_policy, robots_for_job
from kazma_core.web_acquire.page_outcome import worth_retrying
from kazma_core.web_acquire.result import AcquisitionError, FetchErrorCode

import asyncio
import logging
import os
import re
import xml.etree.ElementTree as ET
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urljoin, urlparse

from kazma_core.stores.knowledge import HeldPage, get_knowledge_store
from kazma_core.stores.knowledge_chunker import chunk_markdown_doc, chunk_to_dict
from kazma_core.stores.knowledge_index import get_knowledge_index
from kazma_core.http_tls import shared_ssl_context
from kazma_core.web_acquire import fetch_text as _web_fetch_text

__all__ = [
    "IngestResult",
    "ProgressUpdate",
    "ingest_url",
    "ingest_site",
    "kb_discover_pages",
]

logger = logging.getLogger(__name__)

# ── Caps & policy (env-overridable) ─────────────────────────────────────────


def _env_int(name: str, default: int, *, lo: int, hi: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(lo, min(hi, int(raw)))
    except ValueError:
        return default


KB_PAGE_CEILING = 10_000
KB_MAX_PAGES_KEY = "knowledge.max_pages"


def _kb_max_pages() -> int:
    """Read the install setting afresh. Headless installs can still use the environment."""
    from kazma_core.config_store import get_config_store

    value = get_config_store().get(KB_MAX_PAGES_KEY)
    if value is None:
        return _env_int("KAZMA_KB_MAX_PAGES", 1000, lo=1, hi=KB_PAGE_CEILING)
    if type(value) is not int or not 1 <= value <= KB_PAGE_CEILING:
        raise AcquisitionError(FetchErrorCode.POLICY, "Invalid Knowledge page limit.")
    return value


def displayed_page_limit(*, install: bool = False) -> int | None:
    """An invalid saved value needs repair. Never use this for admission."""
    try:
        return _kb_max_pages() if install else _crawl_page_cap()
    except AcquisitionError as exc:
        if exc.code != FetchErrorCode.POLICY:
            raise
        return None


def _crawl_page_cap() -> int:
    from kazma_core.spaces.space_limits import crawl_pages

    return crawl_pages(_kb_max_pages())


def _may_lift_page_limit() -> bool:
    from kazma_core.spaces.identity import is_admin_account
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    return not spaces_enforced() or is_admin_account(bound_asker() or "")


def _kb_max_depth() -> int:
    """Max BFS depth when no sitemap is found.  Sitemap-driven crawls are
    flat lists, so depth is effectively irrelevant there."""
    return _env_int("KAZMA_KB_MAX_DEPTH", 10, lo=0, hi=20)


def _kb_delay_ms() -> int:
    return _env_int("KAZMA_KB_DELAY_MS", 300, lo=0, hi=5000)


def _kb_scope_mode() -> str:
    """``tree`` (default) | ``prefix`` | ``domain`` | ``exact``.

    - ``tree``  : same host AND shares at least one *topic* path segment
                  with the seed.  Robust to doc trees that span multiple
                  prefixes (e.g. Meta splits WhatsApp docs across
                  ``/documentation/business-messaging/whatsapp/...`` and
                  ``/docs/whatsapp/...``; ``tree`` accepts both because
                  they share the ``whatsapp`` topic segment).
    - ``prefix``: strict path-prefix (legacy, too narrow for cross-prefix
                  doc trees — kept for explicit opt-in).
    - ``domain``: same host, any path (loosest useful).
    - ``exact`` : single page only.
    """
    mode = (os.environ.get("KAZMA_KB_SCOPE_MODE") or "tree").strip().lower()
    if mode not in ("tree", "prefix", "domain", "exact"):
        mode = "tree"
    return mode


_SKIP_EXT = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf", ".zip",
    ".gz", ".mp4", ".mp3", ".css", ".js", ".ico", ".woff", ".woff2",
    # Source / machine-readable artifacts from Firecrawl /map — not doc pages.
    ".yaml", ".yml", ".map", ".wasm",
)

# Path suffixes that mark infra URLs (not doc pages).  Discovery output
# from Firecrawl /map sometimes includes these — e.g. Meta returns a URL
# like ``/documentation/.../whatsapp/overview/sitemap.xml``.  Fetching and
# chunking them produces garbage (nav boilerplate) and counts as a failed
# page.  Filter them at the discovery boundary.
_INFRA_SUFFIXES = (
    "/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml",
    "/robots.txt", "/ads.txt", "/humans.txt",
    ".xml.gz", ".xml",
    ".rss", ".atom", ".json",  # feeds / API endpoints, not docs
)


def _is_infra_url(url: str) -> bool:
    """Return True for sitemaps, robots.txt, feeds, binary/source assets.

    Firecrawl /map sometimes returns OpenAPI ``.yaml`` files and other
    non-HTML artifacts; fetching them wastes quota and produces garbage.
    """
    if not url:
        return True
    path = (urlparse(url).path or "").lower()
    if any(path.endswith(suf) for suf in _INFRA_SUFFIXES):
        return True
    if any(path.endswith(ext) for ext in _SKIP_EXT):
        return True
    return False


def _jina_opt_in() -> bool:
    """User explicitly enabled Jina Reader via ``KAZMA_JINA_READER``."""
    return (os.environ.get("KAZMA_JINA_READER") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _jina_hard_disabled() -> bool:
    """``KAZMA_JINA_READER=0|false|off`` refuses Jina even as last-resort."""
    return (os.environ.get("KAZMA_JINA_READER") or "").strip().lower() in (
        "0", "false", "no", "off",
    )


def _kb_jina_fallback_allowed() -> bool:
    """Hosted Jina requires policy permission; legacy flags only veto it."""
    from kazma_core.web_acquire.policy import acquisition_policy

    if not acquisition_policy().permits("jina") or _jina_hard_disabled():
        return False
    raw = (os.environ.get("KAZMA_KB_JINA_FALLBACK") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return True  # provider was explicitly allowed by acquisition policy above

# Below which an extract is considered "thin" and we retry with the
# Playwright full-DOM extractor (likely a tabbed / JS doc page).
MIN_USEFUL_CHARS = 200

_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


# ── Result / progress records ───────────────────────────────────────────────


@dataclass
class ProgressUpdate:
    """One progress tick yielded by :func:`ingest_site`."""

    phase: str               # "discover" | "fetch" | "ingest" | "done" | "error" | "interrupted"
    discovered: int = 0
    fetched: int = 0
    ingested: int = 0        # chunks written (after dedup)
    skipped: int = 0         # chunks skipped (dedup / unchanged pages)
    failed: int = 0          # pages that failed
    pages_unchanged: int = 0  # smart re-index full-page skips
    excluded: int = 0        # pages a rule kept out (robots, scope, login, gone, a duplicate)
    removed: int = 0         # pages the site removed, taken out of the library
    interrupted_by: str = ""  # phase "interrupted": why the crawl stopped ("site_refusing")
    current_url: str = ""
    message: str = ""
    errors: list[str] = field(default_factory=list)  # per-page failure reasons
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    job_id: str = ""


@dataclass
class IngestResult:
    """Final summary of an ingest (single page or whole tree)."""

    pages_discovered: int = 0
    pages_fetched: int = 0
    pages_failed: int = 0
    chunks_new: int = 0
    chunks_skipped: int = 0   # chunks of pages stored unchanged
    pages_unchanged: int = 0
    library_created: bool = False
    failed_urls: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    #: Refused before anything was fetched or stored (a URL that is not
    #: public http(s), a store at its quota): the caller may answer it as
    #: a correctable refusal, not a failure of unknown effect.
    refused: bool = False
    #: The store's own refusal when the page's library could not be made at
    #: a limit (the install's ceiling, its space's own; the soak S4-09), for
    #: a caller that answers it by its code (``kb_api._capacity_refusal``).
    capacity_refusal: Exception | None = field(default=None, repr=False, compare=False)


# ── URL helpers ─────────────────────────────────────────────────────────────


def _normalize_url(base: str, href: str) -> str | None:
    if not href or href.startswith(("#", "mailto:", "javascript:", "tel:", "data:")):
        return None
    from kazma_core.web_acquire.links import resolve_document_url

    abs_url = resolve_document_url(base, href)
    parsed = urlparse(abs_url)
    if parsed.scheme not in ("http", "https"):
        return None
    if any((parsed.path or "").lower().endswith(ext) for ext in _SKIP_EXT):
        return None
    return abs_url


def _canonical_page_url(url: str) -> str:
    """Drop fragments and fold authority case, preserving resource identity.

    A slash, .md suffix, matrix parameter, query order or escape can select
    different content. Only an observed redirect may establish an alias.
    """
    if not url:
        return ""
    abs_url = url.strip().partition('#')[0]
    try:
        parsed = urlparse(abs_url)
        if not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return ''
        parsed.port  # refuse malformed authorities before storing a frontier
    except ValueError:
        return ''
    if parsed.scheme not in ("http", "https"):
        return ''
    if any(ord(char) < 32 or ord(char) == 127 for char in abs_url):
        return ''
    rest = abs_url[abs_url.index('://') + 3 + len(parsed.netloc):]
    if not rest or rest.startswith('?'):
        rest = '/' + rest
    return f'{parsed.scheme}://{parsed.netloc.lower()}{rest}'


def _llms_txt_urls_for_seed(seed: str) -> list[str]:
    """Candidate llmstxt.org index URLs for a docs seed (origin first)."""
    parsed = urlparse(seed)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return []
    origin = f"{parsed.scheme}://{parsed.netloc}"
    out = [f"{origin}/llms-full.txt", f"{origin}/llms.txt"]
    path = parsed.path or "/"
    if path not in ("", "/"):
        parent = path.rsplit("/", 1)[0]
        if parent:
            out.append(f"{origin}{parent}/llms.txt")
    seen: set[str] = set()
    ordered: list[str] = []
    for u in out:
        if u not in seen:
            seen.add(u)
            ordered.append(u)
    return ordered


def _urls_from_llms_txt(text: str, base_url: str) -> list[str]:
    """Pull page URLs out of an llmstxt.org index (markdown links + bare URLs)."""
    if not text or not str(text).strip():
        return []
    return _extract_links_from_text(text, base_url)


async def _llms_txt_discover(seed: str) -> list[str]:
    """Fetch /llms-full.txt then /llms.txt and harvest linked pages.

    Missing/tiny files contribute no links. Durable storage/budget failures
    stop discovery; an interrupted metadata request is not blindly replayed.
    """
    found: list[str] = []
    from kazma_core.web_acquire.discovery_metadata import _acquire

    for url in _llms_txt_urls_for_seed(seed):
        async def acquire():
            text, final = await _http_get_text(url, timeout=15.0, scope_check=lambda target: _in_scope(seed, target, "domain"))
            pages = (_urls_from_llms_txt(text, final or url)
                     if text and len(text) >= 40 and not _looks_like_bot_block_html(text) else [])
            return dict(pages=list(dict.fromkeys(pages)), children=[], bytes=len((text or '').encode('utf-8')))

        result = await _acquire(url, acquire)
        if result is None:
            continue
        pages = result['pages']
        if pages:
            logger.info(
                "[kb_discover] %s contributed %d URLs", url, len(pages)
            )
            found.extend(pages)
            # llms-full.txt is the complete corpus; no need to also fetch
            # the shorter /llms.txt from the same origin.
            if url.endswith("llms-full.txt"):
                break
    return found


def _page_priority(seed: str, scope_mode: str):
    """Stable tiers within a site's scope, with an unprefixed language of its own."""
    def locale(path):
        first = path.lstrip("/").partition("/")[0]
        return first.lower() if re.fullmatch(r"[a-zA-Z]{2}(?:[-_][A-Za-z]{2,4})?", first) else ""

    prefix = _seed_prefix(seed)
    language = locale(urlparse(seed).path)
    canonical = _canonical_page_url(seed)

    def rank(url):
        if url == canonical:
            return 0
        path = urlparse(url).path
        if locale(path) != language:
            return 3
        # A tree crawl has already selected one section via _in_scope.
        # It may span prefixes (e.g. /book/ and /stable/book/). Keep
        # discovery order there, including across link-walk depths.
        return 1 if scope_mode == "tree" or path.startswith(prefix) else 2

    return rank


def _order_urls_seed_first(seed: str, urls: list[str], scope_mode: str = "domain") -> list[str]:
    """De-dupe by canonical form (seed first). Entries are canonical URLs."""
    seen: set[str] = set()
    ordered: list[str] = []
    for u in [seed, *urls]:
        if not u or _is_infra_url(u):
            continue
        key = _canonical_page_url(u)
        if not key or key in seen:
            continue
        seen.add(key)
        ordered.append(key)
    return sorted(ordered, key=_page_priority(seed, scope_mode))


def _is_sparse_discovery(seed: str, urls: list[str], *, min_others: int = 3) -> bool:
    """True when a discovery set is basically just the seed (not a real tree).

    Firecrawl ``/v1/map`` on a Meta *leaf* page (``.../whatsapp/overview``)
    returns only the page itself + trailing-slash + sitemap.xml — 3 URLs.
    Mapping the *section* parent (``.../whatsapp/``) returns ~280.  Treating
    sparse results as success short-circuits the better tiers.
    """
    if not urls:
        return True
    seed_key = _canonical_page_url(seed)
    others = {_canonical_page_url(u) for u in urls} - {seed_key, ""}
    return len(others) < min_others


def _section_map_url(seed_url: str) -> str | None:
    """Parent section URL to re-map when the seed is a leaf page.

    ``.../whatsapp/overview`` → ``.../whatsapp/``
    ``.../whatsapp/`` (already a directory) → ``None`` (no second hop)
    """
    parsed = urlparse(seed_url)
    path = parsed.path or "/"
    if path == "/" or path.endswith("/"):
        return None
    parent = path.rsplit("/", 1)[0]
    if not parent:
        return None
    return f"{parsed.scheme}://{parsed.netloc}{parent}/"


def _seed_prefix(seed_url: str) -> str:
    """Return the path prefix used for ``prefix`` scoping.

    Doc sites are organised as section trees: a seed like
    ``/docs/whatsapp/overview`` should crawl everything under
    ``/docs/whatsapp/`` (the section it belongs to), not just paths
    starting with ``/docs/whatsapp/overview``.  So we **always walk up one
    segment** unless the seed path already ends in ``/`` (an explicit
    directory).

    Examples:
      ``/docs/whatsapp/overview`` → ``/docs/whatsapp/``
      ``/docs/whatsapp/``         → ``/docs/whatsapp/``
      ``/api/v1/messages.json``   → ``/api/v1/``  (file → parent)
      ``/``                       → ``/``
    """
    parsed = urlparse(seed_url)
    path = parsed.path or "/"
    if path == "/" or path.endswith("/"):
        return path
    parent = path.rsplit("/", 1)[0]
    return (parent + "/") or "/"


def _seed_topic_segments(seed_url: str) -> set[str]:
    """Path segments that identify the doc *topic* (used by ``tree`` scope).

    For ``/documentation/business-messaging/whatsapp/overview`` this yields
    ``{'whatsapp'}`` — the topic word.  We drop generic path segments
    (``docs``, ``documentation``, ``guide``, ``reference``, ``api``,
    ``overview``, version numbers, language codes) so the topic is what
    survives.  This lets a crawl starting at a landing page reach the
    actual reference docs even when they live under a different prefix
    (Meta splits WhatsApp docs across ``/documentation/.../whatsapp/...``
    and ``/docs/whatsapp/...``).
    """
    parsed = urlparse(seed_url)
    segments = [s for s in (parsed.path or "").split("/") if s]
    _NOISE = {
        "docs", "documentation", "doc", "guide", "guides", "reference",
        "references", "api", "apis", "overview", "introduction", "intro",
        "start", "started", "getting-started", "tutorial", "learn",
        "en", "ar", "v1", "v2", "v3", "v4", "v5", "latest", "stable",
        "cloud-api",  # Meta-specific: appears in both prefixes
        "business-messaging",
    }
    # A version is not a topic: "3" in docs.python.org/3/tutorial/ made every
    # Python 3 page "this section" (live corpus, 2026-10-31).
    topic = {s.lower() for s in segments if s.lower() not in _NOISE and not s.startswith("v")
             and not re.fullmatch(r"[\d.]+", s)}
    return topic


def _in_scope(seed_url: str, candidate: str, mode: str) -> bool:
    if mode == "exact":
        return candidate == seed_url
    if mode == "domain":
        sh = (urlparse(seed_url).hostname or "").lower().removeprefix("www.")
        ch = (urlparse(candidate).hostname or "").lower().removeprefix("www.")
        return bool(sh) and sh == ch
    if mode == "tree":
        # Same host AND shares at least one topic segment with the seed.
        # This is the right default for doc trees that span multiple path
        # prefixes (e.g. Meta's /documentation/... + /docs/... split).
        sh = (urlparse(seed_url).hostname or "").lower().removeprefix("www.")
        ch = (urlparse(candidate).hostname or "").lower().removeprefix("www.")
        if not sh or sh != ch:
            return False
        seed_topic = _seed_topic_segments(seed_url)
        if not seed_topic:
            # Docs-root / noise-only seeds (`docs.typesafe.ai/`,
            # `/introduction`) have no product topic. Fail-closed used to
            # drop a 234-URL Firecrawl map to the seed page alone. Fall
            # back to path-prefix: a docs root prefixes `/` (whole host);
            # `/docs/overview` prefixes `/docs/`.
            return (urlparse(candidate).path or "").startswith(
                _seed_prefix(seed_url)
            )
        cand_segments = {s.lower() for s in (urlparse(candidate).path or "").split("/") if s}
        return bool(seed_topic & cand_segments)
    # prefix (legacy default — kept for explicit opt-in)
    seed_host = (urlparse(seed_url).hostname or "").lower().removeprefix("www.")
    cand_host = (urlparse(candidate).hostname or "").lower().removeprefix("www.")
    if seed_host != cand_host:
        return False
    return (urlparse(candidate).path or "").startswith(_seed_prefix(seed_url))


# ── Discovery: sitemap-first, BFS fallback ──────────────────────────────────


@polite_requests()
async def _http_get_text(url: str, *, timeout: float = 20.0, scope_check=None) -> tuple[str | None, str]:
    """Lightweight GET.  Returns (text, final_url).  None text on failure.

    Transparently handles gzip/deflate Content-Encoding AND ``.gz`` URLs
    (some sites — e.g. developers.facebook.com — ship sitemaps as
    ``sitemap.xml.gz`` even though the response is the raw gzip bytes).
    """
    try:
        from kazma_core.web_acquire.http import fetch_public

        limit = 5_000_000
        with crawl_policy(purpose='kb_discovery'):
            result = await fetch_public(url, timeout=timeout, max_bytes=limit, scope=scope_check,
                                        headers={"User-Agent": _BROWSER_UA, "Accept-Encoding": "gzip, deflate"})
        final = result.url
        if result.response.status_code >= 400 or result.truncated:
            return None, final
        if urlparse(final).path.lower().endswith(".gz"):
            from kazma_core.web_acquire.http import decompress_gzip

            # Content-Encoding may already have removed the gzip envelope.
            text = (await asyncio.to_thread(decompress_gzip, result.response.content, limit)
                    if result.response.content.startswith(b"\x1f\x8b") else result.text)
            return (text if text.lstrip().startswith("<") else None), final
        return result.text, final
    except AcquisitionError as exc:
        if exc.code in {FetchErrorCode.STORAGE, FetchErrorCode.LIMIT, FetchErrorCode.POLICY, FetchErrorCode.ROUTING}:
            raise
        logger.debug("[kb_discover] GET failed: %s", exc.code)
        return None, url
    except Exception as exc:
        logger.debug("[kb_discover] GET %s failed: %s", url, exc)
        return None, url


#: A private Knowledge store and its index that a crawl publishes into in
#: place of the install's (the daily canary, ``web_acquire.canary``): the
#: same code, its own file, never a library the owner sees.
_PRIVATE_KNOWLEDGE: ContextVar[tuple[Any, Any] | None] = ContextVar("kb_private_knowledge", default=None)


def _knowledge_store():
    private = _PRIVATE_KNOWLEDGE.get()
    return private[0] if private is not None else get_knowledge_store()


def _knowledge_index():
    private = _PRIVATE_KNOWLEDGE.get()
    return private[1] if private is not None else get_knowledge_index()


#: What a discovery found, for the crawl preview (:func:`preview_site`):
#: where its list came from, whether a sitemap was read in part, and -- when
#: the list came from a sitemap or llms.txt -- every URL before the scope.
_DISCOVERY_REPORT: ContextVar[dict | None] = ContextVar("kb_discovery_report", default=None)


def _report_discovery(**fields: Any) -> None:
    report = _DISCOVERY_REPORT.get()
    if report is not None:
        report.update(fields)


async def _note_partial_sitemap(on_progress, message):
    await _mark_sitemap_limited()
    await _safe_progress(on_progress, message)


async def _mark_sitemap_limited():
    """The sitemaps were read in part (``sitemap_limited``).

    It makes the crawl partial only when the sitemaps are its list of pages
    (``_sitemap_was_the_source``). A crawl that fell back to following links
    did not lose pages to the cut: every RFC 9110 crawl that found both its
    pages was reported "Partial results -- review missing sources" because
    rfc-editor.org's sitemap holds 6,000 URLs (live 2026-10-31).
    """
    from kazma_core.web_acquire import crawl_jobs

    _report_discovery(sitemap_limited=True)
    job = crawl_jobs.current_crawl.get()
    if job is not None:
        await crawl_jobs.call(job.update, lambda row: row.update(sitemap_limited=True))


async def _sitemap_was_the_source():
    from kazma_core.web_acquire import crawl_jobs

    job = crawl_jobs.current_crawl.get()
    if job is None:
        return

    def promote(row):
        if row.get('sitemap_limited'):
            row['metadata_limited'] = True
    await crawl_jobs.call(job.update, promote)


class _SitemapDocuments(list):
    def __init__(self):
        super().__init__()
        self.pages = []


async def _sitemap_links(text, final, docs, *, on_progress):
    from kazma_core.web_acquire import crawl_jobs
    from kazma_core.web_acquire.parser import parse_sitemap
    from kazma_core.web_acquire.links import resolve_document_url

    result = dict(pages=[], children=[], bytes=len((text or '').encode('utf-8')))
    if not text:
        return result
    try:
        parsed = await parse_sitemap(text, final)
    except AcquisitionError as exc:
        if exc.code is not FetchErrorCode.LIMIT:
            raise
        # One sitemap past the parser's budget leaves discovery partial; it
        # never fails the crawl (the seed and the other sitemaps still count).
        await _note_partial_sitemap(on_progress, 'a sitemap exceeded the parser budget and was skipped')
        return result
    if parsed['limited']:
        await _note_partial_sitemap(on_progress, f'a sitemap held more URLs than discovery reads; its first {len(parsed["urls"])} were kept')
    if parsed['kind'] == 'invalid':
        await _safe_progress(on_progress, 'invalid/unsafe sitemap ignored')
        return result
    kind = parsed['kind']
    if kind == 'urlset':
        result['pages'] = parsed['urls']
        # Keep the historical raw-document API for standalone discovery users.
        # Durable jobs retain parsed links only, never multi-megabyte bodies.
        if crawl_jobs.current_crawl.get() is None:
            docs.append(text)
    elif kind == 'sitemapindex':
        result['children'] = list(dict.fromkeys(resolve_document_url(final, url) for url in parsed['urls']))
    return result


async def _fetch_sitemaps(seed_url: str, *, on_progress: Any = None) -> list[str]:
    """Collect sitemap URLs from robots.txt + well-known locations.

    Follow indexes recursively; return leaf documents only. Bound the frontier,
    depth, total XML bytes and elapsed time independently of page-fetch caps.
    """
    from kazma_core.web_acquire.discovery_metadata import _acquire

    parsed = urlparse(seed_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    candidates: list[str] = []

    # 1. robots.txt Sitemap: directives (authoritative).
    metadata_scope = lambda target: _in_scope(seed_url, target, "domain")
    async def robots():
        text, _ = await _http_get_text(f"{origin}/robots.txt", timeout=10.0, scope_check=metadata_scope)
        children = [line.split(':', 1)[1].strip() for line in (text or '').splitlines()
                    if line.strip().lower().startswith('sitemap:')]
        return dict(pages=[], children=list(dict.fromkeys(child for child in children if child)), bytes=len((text or '').encode('utf-8')))

    control = await _acquire(f"{origin}/robots.txt", robots)
    if control is not None:
        candidates.extend(control['children'])

    # 2. Well-known sitemap locations.
    for path in ("/sitemap.xml", "/sitemap_index.xml", "/docs/sitemap.xml", "/docs/sitemap-index.xml"):
        candidates.append(f"{origin}{path}")

    seen: set[str] = set()
    docs = _SitemapDocuments()
    queue = deque((url, 0) for url in dict.fromkeys(candidates[:64]))
    queued = {url for url, _ in queue}
    total_bytes = 0
    limited = len(candidates) > 64
    try:
        async with asyncio.timeout(60):
            while queue and len(seen) < 64:
                url, depth = queue.popleft()
                if url in seen:
                    continue
                seen.add(url)
                async def acquire():
                    text, final = await _http_get_text(url, timeout=15.0, scope_check=metadata_scope)
                    return await _sitemap_links(text, final, docs, on_progress=on_progress)

                result = await _acquire(url, acquire)
                if result is None:
                    limited = True
                    continue
                size = result['bytes']
                if total_bytes + size > 20_000_000:
                    limited = True
                    break
                total_bytes += size
                docs.pages.extend(result['pages'])
                if result['children']:
                    if depth >= 4:
                        limited = True
                        continue
                    for child in result['children']:
                        if child in queued:
                            continue
                        if len(queued) >= 64:
                            limited = True
                            break
                        queued.add(child)
                        queue.append((child, depth + 1))
    except TimeoutError:
        limited = True
    if limited or queue:
        await _mark_sitemap_limited()
        await _safe_progress(on_progress, "partial sitemap discovery: time, document, depth or XML byte limit reached; retained pages are preserved")
    return docs


async def _firecrawl_map_site(
    seed_url: str,
    *,
    search: str | None = None,
) -> list[str] | None:
    """Use Firecrawl's ``/v1/map`` endpoint to enumerate all URLs on a site.

    This is the strongest discovery tier for bot-walled doc sites (Meta,
    Cloudflare-protected, etc.): Firecrawl runs the actual crawl server-side
    on their managed browser farm, so the target site's bot-wall never sees
    our IP.  ``/v1/map`` is purpose-built for "give me every URL on this
    site without scraping content" — exactly the discovery problem.

    Returns the list of URLs, or ``None`` if Firecrawl isn't configured or
    the call failed (caller falls through to sitemap/BFS tiers).

    Response shape (per Firecrawl OpenAPI spec):
        {"success": bool, "links": [{"url": "...", "title": "...", ...}, ...]}
    """
    from kazma_core.web_acquire.policy import acquisition_policy

    if not acquisition_policy().permits("firecrawl"):
        return None
    api_key = (os.environ.get("KAZMA_FIRECRAWL_API_KEY") or "").strip()
    if not api_key:
        return None
    base = (os.environ.get("KAZMA_FIRECRAWL_URL") or "https://api.firecrawl.dev").rstrip("/")
    try:
        import httpx
        from kazma_core.security.ssrf import validate_url

        from kazma_core.web_acquire.dns_worker import validate_public_url

        await validate_public_url(seed_url, validator=validate_url)
        # ``search`` ranks URLs by relevance; omit it for section-root maps
        # so Firecrawl returns the full URL set rather than a seed-ranked
        # slice.  ``limit`` caps the result set; we scope/filter locally.
        body: dict[str, Any] = {
            "url": seed_url,
            "limit": 2000,
            "includeSubdomains": False,
        }
        if search:
            body["search"] = search
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        from kazma_core.web_acquire import accounting
        from kazma_core.web_acquire.endpoint_transport import EndpointAsyncTransport

        async with httpx.AsyncClient(timeout=45.0, trust_env=False, verify=shared_ssl_context(),
                transport=EndpointAsyncTransport(verify=shared_ssl_context()),
                event_hooks=accounting.httpx_hooks('firecrawl', base + api_key, asynchronous=True)) as client:
            # Firecrawl has historically shipped both /v1 and /v2 of the
            # map endpoint (the scrape side is on /v1 in this codebase and
            # works).  Try /v1/map first (matches the working scrape path),
            # fall back to /v2/map if /v1 404s (some plans only have v2).
            r = await client.post(f"{base}/v1/map", headers=headers, json=body)
            if r.status_code == 404:
                logger.debug("[kb_discover] Firecrawl /v1/map 404, trying /v2/map")
                r = await client.post(f"{base}/v2/map", headers=headers, json=body)
            if r.status_code != 200:
                logger.debug("[kb_discover] Firecrawl /map status %s", r.status_code)
                return None
            data = r.json()
            if not data.get("success"):
                logger.debug("[kb_discover] Firecrawl /map success=false")
                return None
            links = data.get("links") or []
            # links may be list of {"url": ...} OR list of bare strings
            # depending on Firecrawl version — handle both.
            urls: list[str] = []
            for entry in links:
                if isinstance(entry, dict):
                    u = entry.get("url")
                else:
                    u = entry
                if u and isinstance(u, str):
                    urls.append(u)
            logger.info(
                "[kb_discover] Firecrawl /map returned %d URLs for %s",
                len(urls), seed_url,
            )
            return urls
    except ImportError:
        return None
    except Exception as exc:
        logger.debug("[kb_discover] Firecrawl /map failed: %s", exc)
        return None


async def _firecrawl_map_discover(seed: str) -> list[str] | None:
    """Firecrawl /map with parent-section retry for leaf seeds.

    Mapping a Meta leaf like ``.../whatsapp/overview`` returns ~3 URLs.
    Mapping the section parent ``.../whatsapp/`` returns ~280.  We try the
    seed first, then the parent section when the first result is sparse.
    """
    mapped = await _firecrawl_map_site(seed)
    if mapped and not _is_sparse_discovery(seed, mapped):
        return mapped

    parent = _section_map_url(seed)
    if parent and parent.rstrip("/") != seed.rstrip("/"):
        logger.info(
            "[kb_discover] Firecrawl /map sparse (%d) for leaf %s; retrying section %s",
            len(mapped or []), seed, parent,
        )
        parent_mapped = await _firecrawl_map_site(parent)
        if parent_mapped:
            # Merge seed + parent results (parent usually supersets).
            merged = list(mapped or []) + list(parent_mapped)
            if not _is_sparse_discovery(seed, merged):
                return merged
            return merged  # even if still sparse, return what we have

    return mapped  # may be sparse or None — caller decides fallthrough


_SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def _extract_urls_from_sitemap(xml_text: str) -> list[str]:
    """Pull every ``<loc>`` URL out of a sitemap XML (index or leaf)."""
    from kazma_core.security.safe_xml import UnsafeXMLError, parse_untrusted_xml

    urls: list[str] = []
    try:
        # Fetched from the web: DTDs/entities are refused before parsing.
        root = parse_untrusted_xml(xml_text)
    except (ET.ParseError, UnsafeXMLError) as exc:
        logger.debug("[kb_discover] sitemap parse failed: %s", exc)
        return urls
    # Sitemap URLs live in <url><loc> or <sitemap><loc>; just grab all <loc>.
    for loc in root.iter():
        tag = loc.tag.split("}")[-1].lower()  # strip namespace
        if tag == "loc" and loc.text:
            urls.append(loc.text.strip())
    return urls


@robots_for_job("kb_discovery")
async def kb_discover_pages(
    seed_url: str,
    *,
    mode: str | None = None,
    on_progress: Any = None,
) -> list[str]:
    """Discover the full set of in-scope URLs for a library.

    Local sitemaps, llms.txt and BFS run before explicitly permitted hosted
    mapping/seed expansion. Sparse discovery never authorizes data deletion.

    ``on_progress`` is an optional **plain async** callable ``async (msg) -> None``
    receiving a short human-readable status string (e.g. ``"fetching
    robots.txt…"``) so the caller can show live discovery activity
    instead of a silent 0/0/0.  It must NOT be a generator.

    Returns a de-duplicated, in-scope, ordered URL list, seed first.
    """
    if not seed_url.strip():
        return []
    from kazma_core.web_acquire.policy import acquisition_policy

    policy = acquisition_policy()
    seed = seed_url.strip()
    if not seed.startswith(("http://", "https://")):
        seed = "https://" + seed
    scope_mode = (mode or _kb_scope_mode()).lower()
    if scope_mode not in ("tree", "prefix", "domain", "exact"):
        scope_mode = "tree"
    if scope_mode == "exact":
        _report_discovery(source="single_page")
        return [_canonical_page_url(seed) or seed]
    from kazma_core.web_acquire import crawl_jobs

    checkpoint = crawl_jobs.current_crawl.get()
    if checkpoint is not None:
        saved = await crawl_jobs.call(checkpoint.read)
        if saved.get('discovery') is not None:
            retained = saved['discovery'].get('extra', [])
            resumed = await _bfs_discover(seed, scope_mode, on_progress=on_progress)
            in_scope = [url for url in resumed + retained if _in_scope(seed, url, scope_mode)]
            return _order_urls_seed_first(seed, in_scope, scope_mode)

    def _scope_and_order(raw: list[str]) -> list[str]:
        in_scope = [
            u for u in raw
            if not _is_infra_url(u) and _in_scope(seed, u, scope_mode)
        ]
        ordered = _order_urls_seed_first(seed, in_scope, scope_mode)
        dropped = max(0, len({_canonical_page_url(u) for u in raw if u}) - len(ordered))
        if dropped >= 10 and len(raw) >= 10 and len(ordered) < 5:
            logger.warning(
                "[kb_discover] scope=%s kept %d/%d URLs for %s "
                "(dropped %d — seed has no topic segment?)",
                scope_mode, len(ordered), len(raw), seed, dropped,
            )
        return ordered

    # llmstxt.org index: merge into every later tier so a docs host that
    # publishes /llms.txt is crawled as the author intended, not as whatever
    # a map/sitemap happened to return.
    llms_urls = await _llms_txt_discover(seed)
    if llms_urls:
        await _safe_progress(
            on_progress,
            f"llms.txt contributed {len(llms_urls)} URLs",
        )

    discovered: list[str] = []
    def _with_llms(raw: list[str] | None) -> list[str]:
        merged: list[str] = []
        if raw:
            merged.extend(raw)
        if llms_urls:
            merged.extend(llms_urls)
        merged.extend(discovered)
        return merged

    await _safe_progress(on_progress, f"acquisition policy: {policy.mode}; trying local discovery first")

    # ── 1. Sitemap discovery ─────────────────────────────────────────
    await _safe_progress(on_progress, "fetching robots.txt + sitemaps…")
    sitemap_docs = await _fetch_sitemaps(seed, on_progress=on_progress)
    if getattr(sitemap_docs, 'pages', None) is not None:
        discovered.extend(sitemap_docs.pages)
    if sitemap_docs or discovered:
        await _safe_progress(on_progress, f"parsing {len(sitemap_docs)} sitemap doc(s)…")
        if not hasattr(sitemap_docs, 'pages'):
            from kazma_core.web_acquire.parser import parse_sitemap

            for doc in sitemap_docs:
                discovered.extend((await parse_sitemap(doc, seed))['urls'])
        ordered = _scope_and_order(_with_llms(discovered))
        if ordered and not _is_sparse_discovery(seed, ordered):
            logger.info(
                "[kb_discover] sitemap yielded %d in-scope URLs for %s",
                len(ordered), seed,
            )
            await _sitemap_was_the_source()
            _report_discovery(source="sitemap", raw=_with_llms(discovered))
            return ordered
        await _safe_progress(on_progress, "sitemap had 0/sparse in-scope URLs; falling back")
    else:
        await _safe_progress(on_progress, "no sitemap reachable; falling back")

    # llms.txt alone may be enough when local sitemaps were sparse.
    if llms_urls:
        ordered = _scope_and_order(llms_urls)
        if ordered and not _is_sparse_discovery(seed, ordered):
            logger.info(
                "[kb_discover] llms.txt yielded %d in-scope URLs for %s",
                len(ordered), seed,
            )
            _report_discovery(source="llms_txt", raw=list(llms_urls))
            return ordered

    # ── 2. Local BFS link-walk fallback ─────────
    await _safe_progress(on_progress, "rendering seed page to discover nav links…")
    if checkpoint is not None:
        await crawl_jobs.call(checkpoint.discovery, dict(stage='bfs', queue=[[seed, 0]], known=[seed],
            ordered=[], extra=_scope_and_order(_with_llms([]))[:1000],
            ambiguous=[], inflight=None, visited=0, limited=False))
    bfs_urls = await _bfs_discover(seed, scope_mode, on_progress=on_progress)
    if bfs_urls and not _is_sparse_discovery(seed, bfs_urls):
        _report_discovery(source="link_walk")
        return _scope_and_order(_with_llms(bfs_urls))
    # Hosted map/seed services do not provide enforceable navigation scope.
    # Post-fetch URL filtering cannot undo an out-of-scope remote acquisition.
    if policy.permits("firecrawl") or policy.permits("jina"):
        await _safe_progress(on_progress, "hosted discovery refused: provider cannot enforce this crawl's navigation scope")

    if bfs_urls:
        # Sparse but non-empty — still better than seed-only.
        _report_discovery(source="link_walk")
        return _scope_and_order(_with_llms(bfs_urls))
    # BFS also found nothing usable — the seed page itself was unfetchable
    # (likely bot-walled).  Tell the user why this dropped to "just the
    # seed" so they know to enable a fetch backend rather than seeing an
    # unexplained discovered=1.
    await _safe_progress(
        on_progress,
        "link-walk found no nav links (seed page unreadable — site is likely "
        "bot-walled; check Chromium installation and acquisition policy)",
    )
    _report_discovery(source="seed_only")
    return [_canonical_page_url(seed) or seed]


async def _jina_expand_seed(seed: str) -> list[str] | None:
    """Fetch the seed via Jina Reader and harvest every linked URL.

    Returns ``None`` on failure, or the raw (unscoped) link list.
    """
    try:
        from kazma_core.web_acquire.fetch import jina_reader

        text = await jina_reader(seed)
    except Exception as exc:
        logger.debug("[kb_discover] Jina expand failed: %s", exc)
        return None
    if not text or len(text) < MIN_USEFUL_CHARS:
        return None
    return _extract_links_from_text(text, seed)  # type: ignore[arg-type]


async def _safe_progress(on_progress: Any, msg: str) -> None:
    """Invoke an optional progress callback, swallowing any error.

    The callback must be a plain ``async (str) -> None`` (NOT a generator).
    """
    if on_progress is not None:
        try:
            res = on_progress(msg)
            if hasattr(res, "__await__"):
                await res
        except Exception:
            pass


async def _bfs_discover(
    seed: str,
    scope_mode: str,
    *,
    on_progress: Any = None,
) -> list[str]:
    """Use links from the same scoped typed acquisition as the page text."""
    from kazma_core.web_acquire import crawl_jobs

    checkpoint = crawl_jobs.current_crawl.get()
    saved = await crawl_jobs.call(checkpoint.read) if checkpoint is not None else None
    max_pages = saved['policy']['max_pages'] if saved else await asyncio.to_thread(_crawl_page_cap)
    max_depth = saved['policy'].get('max_depth', _kb_max_depth()) if saved else _kb_max_depth()
    seed = _canonical_page_url(seed)
    queue: deque[tuple[str, int]] = deque([(seed, 0)])
    queued = dict.fromkeys([seed])
    ordered: list[str] = []
    visited = 0
    work_cap = max_pages * 4 if max_pages else None
    prior_known = (saved or {}).get('prior_known', 0)
    limited = False
    state = saved.get('discovery') if saved else None
    if state is not None:
        queue = deque((url, depth) for url, depth in state['queue'])
        queued, ordered = dict.fromkeys(state['known']), list(state['ordered'])
        visited, limited = state['visited'], state['limited']
    rank = _page_priority(seed, scope_mode)
    tiers = [deque() for _ in range(4)]
    for node in queue:
        tiers[rank(node[0])].append(node)

    async def persist(inflight=None):
        if checkpoint is not None:
            await crawl_jobs.call(checkpoint.discovery, dict(stage='bfs',
                queue=[list(node) for tier in tiers for node in tier],
                known=list(queued), ordered=ordered, extra=(state or {}).get('extra', []),
                ambiguous=(state or {}).get('ambiguous', []), inflight=inflight, visited=visited, limited=limited))
    checker = lambda target: _in_scope(seed, target, scope_mode)
    # A page's query-string addresses are walked a few at a time at most: a
    # calendar's links lead to every month (_QUERY_VARIANTS_PER_PATH).
    variants = _QueryVariants()
    for known in sorted(queued):
        variants.count(known)
    async with _pw_browser_scope():
        while any(tiers) and (not max_pages or len(ordered) < max_pages) and (work_cap is None or visited < work_cap):
            url, depth = next(tier for tier in tiers if tier).popleft()
            visited += 1
            await persist([url, depth])  # claim before acquisition; never replay an uncertain effect
            await _safe_progress(on_progress, f"link-walk depth {depth}: {url[:80]}")
            try:
                await _check_continuation(saved)
            except _ContinuationPaused:
                # No acquisition was dispatched. Restore the saved claim.
                tiers[rank(url)].appendleft((url, depth))
                visited -= 1
                await persist()
                raise
            result = await _web_fetch_text(url, purpose="kb_discovery", scope_check=checker)
            if not result.ok:
                await persist()
                if result.error_code in {FetchErrorCode.STORAGE, FetchErrorCode.LIMIT, FetchErrorCode.POLICY, FetchErrorCode.ROUTING}:
                    raise AcquisitionError(result.error_code, result.error or 'Discovery acquisition refused.')
                await _safe_progress(on_progress, f"link-walk failed: {url}: {result.error or result.error_code}")
                continue
            ordered.append(_canonical_page_url(result.final_url or url))
            if result.truncated or not result.links_complete:
                await _safe_progress(on_progress, f"partial link discovery: {url}; {', '.join(result.truncation_reasons) or 'link completeness unavailable'}")
            if depth >= max_depth:
                limited |= bool(result.links)
                await persist()
                continue
            candidates = (_canonical_page_url(href) for href in result.links)
            for key in sorted(filter(None, candidates), key=rank):
                if key in queued or _is_infra_url(key) or not checker(key):
                    continue
                if not variants.admit(key):
                    continue
                if work_cap is not None and len(queued) >= prior_known + work_cap:
                    limited = True
                    break
                queued[key] = None
                tiers[rank(key)].append((key, depth + 1))
            await persist()
    queue = deque(node for tier in tiers for node in tier)
    if limited or queue:
        await _safe_progress(on_progress, "partial link discovery: page, depth or frontier limit reached; retained pages are not a deletion manifest")
    if queue and checkpoint is None:
        _report_discovery(waiting=[url for url, _depth in queue])
    if queue and max_pages and len(ordered) >= max_pages and checkpoint is not None:
        # Pages left to walk at the owner's page cap: the cap's note. The
        # walk stops at the cap, so the frontier never holds more than it and
        # the crawl's own check (more pages than the cap) cannot see it
        # (live 2026-10-31: 6 of a tutorial's 18 pages, no note).
        await crawl_jobs.call(checkpoint.update, lambda row: row.update(page_capped=True))
    return list(dict.fromkeys(ordered))




def _extract_links_from_html(html: str, base_url: str) -> list[str]:
    hrefs = re.findall(r'''(?:href|data-href)\s*=\s*["']([^"']+)["']''', html, flags=re.I)
    out: list[str] = []
    seen: set[str] = set()
    for h in hrefs:
        u = _normalize_url(base_url, h)
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _extract_links_from_text(text: str, base_url: str) -> list[str]:
    """Extract links from HTML **or** markdown (Jina / Firecrawl output)."""
    if not text:
        return []
    # HTML hrefs
    hrefs = re.findall(r'''(?:href|data-href)\s*=\s*["']([^"']+)["']''', text, flags=re.I)
    # Markdown links: [label](url). Neither holds a "[" (the innermost link is
    # the link, as CommonMark): from every "[" the old pattern read the rest of
    # the page, quadratic on a run of them (Sonar S8786 sweep, 2026-11-16).
    hrefs.extend(re.findall(r"\[[^\][]*\]\(([^)\s[]+)\)", text))
    # Bare absolute URLs (same host preferred later via scope filter)
    try:
        host = (urlparse(base_url).hostname or "").removeprefix("www.")
        if host:
            # Escape dots for regex
            host_re = re.escape(host)
            hrefs.extend(re.findall(rf"https?://(?:www\.)?{host_re}[^\s\)\]\"'<>]+", text, flags=re.I))
    except Exception:
        pass

    out: list[str] = []
    seen: set[str] = set()
    for h in hrefs:
        h = (h or "").strip().rstrip(".,;)")
        # Drop markdown title suffix: url "title"
        if " " in h:
            h = h.split(" ", 1)[0]
        u = _normalize_url(base_url, h)
        if not u:
            continue
        key = _canonical_page_url(u)
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


async def _fetch_html_raw(url: str) -> str | None:
    text, _ = await _http_get_text(url)
    return text


def _looks_like_bot_block_html(html: str | None) -> bool:
    """Heuristic: did the server return an error/bot-block page instead of content?

    Many bot-walled sites (Meta especially) return HTTP 200 with a tiny
    ``<title>Error</title>`` HTML stub to non-browser clients.  Detecting
    this lets us fall through to Playwright instead of treating the stub
    as a (worthless) successful fetch.

    IMPORTANT: This is for **HTML** only. Do not pass already-extracted
    plain text/markdown — short real pages (example.com) look like
    ``len < 500`` without ``<p>`` tags and were false-positive bot walls.
    """
    if not html:
        return True
    sample = html[:2000].lower()
    # Plain text / markdown extract (no tags) with readable words = content
    if "<" not in sample[:80] and len(html.strip()) >= 40:
        return False
    if "<title>error</title>" in sample:
        return True
    if "<title>404</title>" in sample or "<title>403</title>" in sample:
        return True
    # Very short *HTML* with no real body content (challenge stubs).
    looks_html = (
        "<!doctype" in sample
        or "<html" in sample
        or "<body" in sample
        or "<head" in sample
    )
    if looks_html and len(html) < 500 and "<p>" not in sample and "<article" not in sample:
        # Allow tiny static pages that still have an h1 + some text
        if "<h1" in sample and len(re.sub(r"<[^>]+>", " ", html).split()) >= 8:
            return False
        return True
    return False


async def _fetch_html_playwright(url: str) -> str | None:
    """Render a page with Playwright and return its full HTML.

    Used for SPA doc sites whose nav links are absent from the static
    HTML.  Optional — returns None if Playwright isn't installed.
    """
    html = await _render_with_playwright(url, want_text=False)
    return html


# ── Page extraction (static + tabbed/JS) ────────────────────────────────────

# Compatibility names share the real acquisition owner/context; no parallel
# browser launch or network continuation lives in the KB layer.
from kazma_core.web_acquire.browser import BrowserJob as _pw_browser_scope
from kazma_core.web_acquire.browser import current_browser_job as _pw_scope


async def _render_with_playwright(url: str, *, want_text: bool) -> str | None:
    from kazma_core.playwright_loop import run_in_browser_loop

    return await run_in_browser_loop(_render_with_playwright_impl(url, want_text=want_text))


async def _render_with_playwright_impl(url: str, *, want_text: bool) -> str | None:
    from kazma_core.web_acquire.browser import render_document
    from kazma_core.tools.read_url import _looks_like_bot_block

    document = await render_document(url, challenge=_looks_like_bot_block,
                                     profile="knowledge" if want_text else "discovery")
    if not document.result.ok:
        logger.debug('[kb] local render refused: %s', document.result.error)
        return None
    return document.result.text if want_text else document.html


async def _extract_page(url: str, *, scope_check=None) -> tuple[str | None, str, str]:
    """One scoped knowledge-profile acquisition; never start a second ladder.

    The shared boundary owns static/hidden-panel extraction, local rendering,
    deadlines and policy. Partial or failed results never reach the index.
    """
    from kazma_core.web_acquire.page_outcome import judge

    checker = scope_check or (lambda target: _in_scope(url, target, "domain"))
    _OBSERVED_URL.set(None)
    _PAGE_FETCH.set(None)
    fr = await _web_fetch_text(url, purpose="kb", scope_check=checker)
    _PAGE_FETCH.set(fr)
    from kazma_core.web_acquire.crawl_jobs import call, current_crawl

    job = current_crawl.get()
    if job is not None:
        await call(job.receipt, fr)
    code = str(fr.error_code or "")
    if fr.truncated:
        # A part of a page is never stored. Past Kazma's size limit the page
        # is kept out by that rule (the Rust book's print.html, the recorded
        # corpus 2026-10-31); otherwise it is an incomplete page.
        verdict = judge(code, fr.http_status, truncated=True, reasons=tuple(fr.truncation_reasons))
        _PAGE_REASON.set(verdict.reason)
        if verdict.outcome == "excluded":
            return None, "excluded", (f"The page is larger than Kazma reads ({', '.join(fr.truncation_reasons)}); "
                                      "a part of a page is never stored.")
        return None, "error", f"Acquisition resource limit ({', '.join(fr.truncation_reasons)}); partial content was not indexed."
    if not fr.page_ok:
        verdict = judge(code, fr.http_status)
        _PAGE_REASON.set(verdict.reason)
        # A rule kept the page out (robots.txt, scope, a login wall, a page
        # the site no longer has): excluded, never a failure of the crawl.
        status = "excluded" if verdict.outcome == "excluded" else "error"
        return None, status, fr.error or f"Acquisition failed (HTTP {fr.http_status}); no page was indexed."
    text = (fr.text or "").strip()
    if not text:
        _PAGE_REASON.set("no_text")
        return None, "empty", "Acquisition produced no readable content."
    if len(text) < MIN_USEFUL_CHARS:
        if len(text.split()) >= 8:
            return text, "ok", f"short static page ({len(text)} chars)"
        _PAGE_REASON.set("no_text")
        return None, "error", f"Insufficient readable content ({len(text)} chars); no page was indexed."
    _PAGE_REASON.set("")
    _OBSERVED_URL.set(_observed_page_url(url, fr.final_url, checker))
    return text, "ok", ""


def _observed_page_url(requested: str, final: str | None, checker: Any) -> str | None:
    """The page an acquisition landed on, as page identity (KB-E14), when it
    was observed, is http(s) and is inside the crawl's scope."""
    if not final or final == requested:
        return None
    from kazma_core.stores.knowledge import KnowledgeUrlRefused, validate_web_url

    try:
        final = validate_web_url(final)
    except KnowledgeUrlRefused:
        return None
    try:
        if not checker(final):
            return None
    except Exception:
        return None
    return _canonical_page_url(final) or None


def _check_playwright_available() -> str:
    """Return ``""`` if Playwright + Chromium are usable, else a short reason.

    Distinguishes the two common silent failures:
      - Playwright Python package not installed (``ImportError``).
      - Package installed but Chromium binary missing (need
        ``playwright install chromium``).  This is the failure that produces
        the opaque "1 failed" — without this check the error stays at
        ``logger.debug`` and the user can't tell why.
    """
    try:
        from playwright.async_api import async_playwright  # noqa: F401
    except ImportError:
        from kazma_core.install_hint import extra_install_hint

        return f"playwright package not installed (the web extra: {extra_install_hint('web')})"
    # The Python package is present; check whether the Chromium binary is
    # actually installed by looking for the playwright driver cache.  We
    # can't easily run a launch() here (it's async), so probe the known
    # install locations.  If the user ran `playwright install chromium`
    # there will be a chromium-* dir under the playwright cache.
    import os
    import sys
    candidates = []
    env_dir = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if env_dir:
        candidates.append(os.path.join(env_dir, "chromium-*"))
    if sys.platform.startswith("win"):
        candidates.append(os.path.join(os.path.expanduser("~"), "AppData", "Local", "ms-playwright", "chromium-*"))
    else:
        candidates.append(os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright", "chromium-*"))
    import glob
    for pattern in candidates:
        if glob.glob(pattern):
            return ""  # Chromium binary looks present.
    return "Chromium binary not installed (run: playwright install chromium)"


async def _extract_playwright_full_dom(url: str) -> str | None:
    """Back-compat thin wrapper around :func:`_render_with_playwright`.

    Kept so external callers/tests that referenced the old name keep
    working.  New code should call ``_render_with_playwright`` directly.
    """
    return await _render_with_playwright(url, want_text=True)


# ── Ingestion: single page + whole tree ─────────────────────────────────────


#: The most pages one library keeps a fetched copy of (KB-E08); past it the
#: oldest copies go first.
_PROVENANCE_MAX_FILES = 5000


def _provenance_dir(library_id: str) -> Path:
    """Where a library's fetched pages are kept: ``<data dir>/
    knowledge_provenance/<library>``. They used to go into the ACTIVE
    WORKSPACE (``research/kb/<library>``) -- after a Switch Repo, the
    operator's own repository -- and stayed there after the library was
    deleted (Knowledge audit KB-E08). The folder's name keeps the space
    mark (``knowledge.library_name_part``): two spaces' libraries never share
    one, and a delete removes only its own library's pages."""
    from kazma_core.paths import data_dir
    from kazma_core.stores.knowledge import library_name_part

    return data_dir() / "knowledge_provenance" / library_name_part(library_id)


def _provenance_file(library_id: str, url: str) -> Path:
    """Where one page's fetched copy is kept (:func:`_save_provenance`)."""
    import hashlib

    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", url)[:80].strip("-") or "page"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:8]
    return _provenance_dir(library_id) / f"{slug}-{digest}.md"


def _drop_provenance(library_id: str, url: str, store: Any = None) -> None:
    """A page that left the library leaves with its fetched copy -- unless
    the library existing now holds that page (made again under the id and
    the page stored again), and never when no library exists (its delete
    removes the whole folder). Decided and done under the library's copies
    lock (``KnowledgeStore.copies``). A copy that cannot be deleted is a
    WARNING and owed: the repair pass removes every copy whose page the
    library does not hold (:func:`clear_fetched_pages`), and clears the
    debt only once it did. A decision that no longer stands at the unlink,
    checked as one step with it (``CopiesHeld.removing``), is made again
    (``knowledge.decided_again``)."""
    import sqlite3

    from kazma_core.stores.knowledge import CopiesMoved, decided_again

    store = store or _knowledge_store()

    def drop() -> None:
        with store.copies(library_id) as hold:
            if hold.generation is None or store.holds_page(library_id, url):
                return
            with hold.removing():
                _provenance_file(library_id, url).unlink(missing_ok=True)

    try:
        decided_again(drop)
    except (OSError, CopiesMoved) as exc:
        logger.warning("[kb_ingest] the fetched copy of removed page %s was not deleted (%s); the repair "
                       "sweep removes it", url[:120], exc)
        try:
            made = store.library_generation(library_id)
            if made is not None:
                store.owe_removal(library_id, "fetched_pages", made)
        except (sqlite3.Error, OSError):  # the WARNING above already says the copy stayed
            logger.debug("[kb_ingest] the owed removal was not recorded", exc_info=True)


def _save_provenance(library_id: str, url: str, text: str, store: Any = None,
                     generation: str | None = None) -> None:
    """Keep a fetched page's raw markdown with its library.

    ``<data dir>/knowledge_provenance/<library>/<slug>-<digest>.md``: the
    original page text, inspectable later (the chunker is lossy at the
    boundaries). Bounded at :data:`_PROVENANCE_MAX_FILES` per library and
    removed with the library (:func:`clear_fetched_pages`). Written under
    the library's copies lock (``KnowledgeStore.writing_copies``), and only
    while the library is still the *generation* the page was published
    into: one deleted meanwhile (or deleted and made again) raises
    :class:`~kazma_core.stores.knowledge.KnowledgeLibraryGone` and nothing
    is written. Any other failure is a WARNING; the page is stored either
    way. A removal this thread holds open on the library's copies is moved
    (``knowledge.copies_written``) and removes nothing written here.
    """
    from kazma_core.stores.knowledge import copies_lock, copies_written

    store = store or _knowledge_store()
    with store.writing_copies(library_id, generation) if generation is not None else copies_lock(library_id):
        copies_written(library_id)
        try:
            target = _provenance_file(library_id, url)
            folder = target.parent
            folder.mkdir(parents=True, exist_ok=True)
            new = not target.exists()
            header = (
                f"# Source: {url}\n"
                f"# Library: {library_id}\n"
                f"# Saved: {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
                f"# Chars: {len(text)}\n\n"
            )
            target.write_text(header + text, encoding="utf-8")
            if new:
                files = [entry for entry in os.scandir(folder) if entry.is_file()]
                if len(files) > _PROVENANCE_MAX_FILES:
                    files.sort(key=lambda entry: entry.stat().st_mtime)
                    for entry in files[: len(files) - _PROVENANCE_MAX_FILES]:
                        os.unlink(entry.path)
        except Exception as exc:
            logger.warning("[kb_ingest] the fetched copy of %s was not kept: %s", url[:120], exc)


def _note_checked(store: Any, library_id: str, url: str) -> None:
    """Record that this crawl asked the site for *url* (the order of the next
    refresh's checks, ``web_pages_due``). Bookkeeping: a store that refuses
    it is a WARNING, never the page's failure. Blocking."""
    import sqlite3

    try:
        store.mark_checked(library_id, url)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("[kb_ingest] when %s was last checked was not recorded (%s)", url[:200],
                       type(exc).__name__)


def _remove_unheld_copies(store: Any, library_id: str, *, before: float | None = None) -> tuple[int, bool]:
    """Remove each fetched copy in the library's folder whose page the
    library existing now does not hold (written before *before*, when
    given); returns how many went and whether none is left. Under the
    library's copies lock, read at that moment: a page is held before its
    copy is written (:func:`_store_page`), so a copy being written now is
    never taken, and with no library at all nothing is touched -- its
    delete removes the folder (:func:`clear_fetched_pages`). Each unlink
    is one step with its check that the decision still stands
    (``CopiesHeld.removing``): a page this thread wrote inside the hold, or
    the library made again, raises ``CopiesMoved`` there (the caller
    decides again). Raises what the store or the folder raises."""
    from kazma_core.workspace.real_paths import own_files

    folder = _provenance_dir(library_id)
    with store.copies(library_id) as hold:
        if hold.generation is None or not folder.is_dir():
            return 0, True
        held = {_provenance_file(library_id, url).name for url in store.web_page_urls(library_id)}
        unreadable: list[Path] = []
        gone, clean = 0, True
        for path in list(own_files(folder, unreadable=unreadable, keep=Path.is_file)):
            if path.name in held:
                continue
            try:
                if before is not None and path.stat().st_mtime >= before:
                    continue
                with hold.removing():
                    path.unlink()
                gone += 1
            except FileNotFoundError:
                continue
            except OSError as exc:
                logger.info("[kb_ingest] stale fetched copy %s not removed yet: %s", path.name, exc)
                clean = False
        return gone, clean and not unreadable


def _sweep_orphan_copies(store: Any, library_id: str, before: float) -> int:
    """Remove fetched copies of pages the library no longer holds -- a page
    removed or held elsewhere whose copy could not be deleted then -- that
    were written before *before* (:func:`_remove_unheld_copies`). Without
    asking the site again. A failure is a WARNING; returns how many went.
    Blocking."""
    import sqlite3

    from kazma_core.stores.knowledge import CopiesMoved, decided_again

    try:
        gone, clean = decided_again(lambda: _remove_unheld_copies(store, library_id, before=before))
    except (sqlite3.Error, OSError, CopiesMoved) as exc:
        logger.warning("[kb_ingest] the fetched copies of library %s were not swept: %s", library_id,
                       type(exc).__name__)
        return 0
    if not clean:
        logger.warning("[kb_ingest] a fetched copy of a page library %s no longer holds was not deleted",
                       library_id)
    return gone


def clear_fetched_pages(store: Any, library_id: str) -> bool:
    """Remove what the library existing now does not hold from its fetched
    pages (its delete and every owed removal, KB-E08): the whole folder
    when no library of this id exists, else each copy of a page it does not
    hold (:func:`_remove_unheld_copies`) -- a library made again under the
    id keeps its own. Decided and done under the library's copies lock
    (``KnowledgeStore.copies``); a decision that no longer stands at the
    removal, checked as one step with it (``CopiesHeld.removing``), removes
    nothing and is made again (``knowledge.decided_again``). True when
    nothing stale is left; a
    failure is a WARNING and False (the removal stays owed)."""
    import shutil

    from kazma_core.stores.knowledge import CopiesMoved, decided_again

    folder = _provenance_dir(library_id)

    def clear() -> bool:
        with store.copies(library_id) as hold:
            if not folder.exists():
                return True
            if hold.generation is None:
                with hold.removing():
                    shutil.rmtree(folder)
                return True
            return _remove_unheld_copies(store, library_id)[1]

    try:
        return decided_again(clear)
    except CopiesMoved:
        logger.info("[kb_ingest] the fetched pages of library %s kept changing while their removal was "
                    "decided; the next pass decides again", library_id)
        return False
    except OSError as exc:
        logger.warning("[kb_ingest] the fetched pages of library %s were not removed: %s",
                       library_id, exc)
        return False


#: The page a fetch landed on, when the acquisition observed it (set by
#: :func:`_extract_page`, read by the crawl in the same task): a page is
#: stored under where it was found, so two links that redirect to one page
#: index it once (KB-E14).
_OBSERVED_URL: ContextVar[str | None] = ContextVar("kb_observed_url", default=None)
#: Waits before a page's retries inside one crawl, and how many retries one
#: crawl may spend (a site that is down is reported, not hammered).
_PAGE_RETRY_WAITS = (5, 30)
_PAGE_RETRY_BUDGET = 20
#: The reason code of the last page ``_extract_page`` did not store
#: (``web_acquire.page_outcome``), and its fetch: the crawl records the code
#: and decides from the fetch whether a retry may clear it.
_PAGE_REASON: ContextVar[str] = ContextVar("kb_page_reason", default="")
_PAGE_FETCH: ContextVar[Any] = ContextVar("kb_page_fetch", default=None)


async def ingest_url(
    library_id: str,
    url: str,
    *,
    document_title: str = "",
    name: str = "",
) -> IngestResult:
    """Ingest a single page into a library.

    Fetches → chunks → publishes. Returns an :class:`IngestResult` summary.
    The library is created only once the page was fetched (KB-S09: a
    refused or failed first fetch left an empty library behind, with the
    refused URL as its seed). A URL that is not http(s), or a store at its
    quota, is refused before anything is fetched.

    The page is for the library that existed when the add was admitted
    (its generation, read before the fetch): deleted while the page was
    fetched, it is neither made again nor replaced by one made again under
    its id -- the page is not stored and the answer says so. Every write
    and every removal of the add (the old address's text, when the page
    redirected) is for that generation alone.
    """
    from kazma_core.errors import validation_error
    from kazma_core.stores.knowledge import (
        KnowledgeLibraryGone,
        KnowledgeStorageFull,
        KnowledgeUrlRefused,
        validate_web_url,
    )

    result = IngestResult(pages_discovered=1)
    try:
        url = validate_web_url(url)
    except KnowledgeUrlRefused as exc:
        result.errors.append(f"refused URL: {exc}")
        result.failed_urls.append(str(url)[:200])
        result.pages_failed = 1
        result.refused = True
        return result
    store = await asyncio.to_thread(_knowledge_store)
    try:
        await asyncio.to_thread(store.ensure_capacity, library_id)
    except KnowledgeStorageFull as exc:
        result.errors.append(str(exc))
        result.failed_urls.append(url)
        result.pages_failed = 1
        result.refused = True
        return result
    # The library the add is for, as it is now (None: the add makes it).
    admitted = await asyncio.to_thread(store.library_generation, library_id)
    index = await asyncio.to_thread(_knowledge_index)
    try:
        from kazma_core.security.ssrf import validate_url

        from kazma_core.web_acquire.dns_worker import validate_public_url

        await validate_public_url(url, validator=validate_url)
    except Exception as exc:
        # The address check's own refusals (SSRFError, a ValueError, and the
        # resolver's AcquisitionError) are Kazma's words and say what to
        # fix. Anything else is a library's, whose text the page never
        # shows: its type, the text logged.
        if isinstance(exc, (ValueError, AcquisitionError)):
            why = validation_error(exc)
        else:
            logger.warning("[kb_ingest] could not check %s: %s", url, exc)
            why = f"the address could not be checked ({type(exc).__name__})"
        result.errors.append(f"SSRF/invalid URL {url}: {why}")
        result.failed_urls.append(url)
        result.pages_failed = 1
        result.refused = True
        return result

    text, status, reason = await _extract_page(url)
    if text is None or status == "error":
        result.pages_failed = 1
        result.failed_urls.append(url)
        # Surface the actual reason (bot-wall vs. Chromium-missing vs.
        # timeout) instead of an opaque "fetch failed".
        msg = f"fetch failed: {url}"
        if reason:
            msg += f" — {reason}"
        result.errors.append(msg)
        return result

    page_url = _OBSERVED_URL.get() or url

    def _ensure_library() -> tuple[bool, str | None]:
        """Whether the library was made here, and the generation the page
        is for: the one admitted, which must still exist; or, when the add
        was admitted with none, the one there now or made here."""
        if admitted is not None:
            if not _still_the_library(store, library_id, admitted):
                raise KnowledgeLibraryGone(
                    f"knowledge library {library_id!r} was deleted while the page was fetched")
            return False, admitted
        created = False
        if store.get_library(library_id) is None:
            store.create_library(library_id, (name or "").strip() or library_id,
                                 description="", seed_url=url)
            created = True
        return created, store.library_generation(library_id)  # the id the page is published under

    try:
        result.library_created, generation = await asyncio.to_thread(_ensure_library)
    except KnowledgeStorageFull as exc:
        # Another library took the last place since ``ensure_capacity``
        # (the install's ceiling, or the space's own limit): the page was
        # read and nothing was stored, so a refusal naming the limit, never
        # a failure of unknown effect (the soak S4-09 review).
        result.errors.append(str(exc))
        result.failed_urls.append(url)
        result.pages_failed = 1
        result.refused = True
        result.capacity_refusal = exc
        return result
    except KnowledgeLibraryGone as exc:
        result.pages_failed = 1
        result.failed_urls.append(url)
        result.errors.append(f"not stored: {url} — {_not_stored_reason(exc, url)}")
        return result
    try:
        new, unchanged, _ = await asyncio.to_thread(
            _store_page, index, library_id, page_url, text, document_title, generation=generation
        )
        # The old address's text goes from the library the page went into,
        # never from one made again since (raises KnowledgeLibraryGone).
        clean = page_url == url or await asyncio.to_thread(
            _retire_superseded, index, library_id, [url], generation, keeper=page_url)
    except Exception as exc:
        result.pages_failed = 1
        result.failed_urls.append(url)
        result.errors.append(f"not stored: {url} — {_not_stored_reason(exc, url)}")
        return result
    if not clean:
        # Stored where it landed, but the address asked for still holds its
        # old text: said, never a clean add.
        result.errors.append(f"{url}: {_REMOVAL_FAILED}")
    result.pages_fetched = 1
    result.chunks_new += new
    result.chunks_skipped += unchanged
    result.pages_unchanged = int(bool(new == 0 and unchanged))
    return result


def _indexing_progress():
    """Record how far the page's embedding went, "N of M chunks", on the
    running crawl, or None (chunks the embedder made nothing for are a
    WARNING of ``KnowledgeIndex._write_vectors`` and left to the repair).

    Runs in ``_store_page``'s thread (the crawl's context travels with
    ``to_thread``). The research/crawl monitor reads it as progress: a long
    page embeds for minutes, and was reported as a stall.
    """
    from kazma_core.web_acquire import crawl_jobs

    job = crawl_jobs.current_crawl.get()
    if job is None:
        return None

    def note(done: int, total: int) -> None:
        try:
            job.update(lambda row: row['progress'].update(indexing=[done, total]))
        except AcquisitionError as exc:  # the chunks are stored; only the progress note is lost
            logger.warning("[kb_ingest] indexing progress not recorded: %s", exc)
    return note


def _store_page(
    index: Any, library_id: str, url: str, text: str, document_title: str = "", *,
    generation: str | None = None,
) -> tuple[int, int, int]:
    """Chunking, publication and provenance for one fetched page.

    Returns ``(new, unchanged, chunk_count)``. The page is published in one
    transaction (KB-E02); a page that could not be stored raises
    (:class:`~kazma_core.stores.knowledge_index.KnowledgePublishError`, or
    ``KnowledgeLibraryGone`` when the library was deleted) -- it is never
    counted as unchanged. Its rows, vectors and fetched copy all go to the
    library *generation* it was admitted for (the one there now when not
    given): a library deleted while the page was stored -- or deleted and
    made again under its id -- raises ``KnowledgeLibraryGone`` and keeps no
    copy of it. All of it blocks (the vector store, SQLite), so the async
    ingest paths run it through ``asyncio.to_thread``.
    """
    from kazma_core.stores.knowledge import KnowledgeLibraryGone

    chunks = chunk_markdown_doc(
        text,
        source_url=url,
        library_id=library_id,
        document_title=document_title or _derive_title(text, url),
    )
    if not chunks:
        return 0, 0, 0
    store = getattr(index, "store", None) or _knowledge_store()
    if generation is None:
        generation = store.library_generation(library_id)
        if generation is None:
            raise KnowledgeLibraryGone(f"knowledge library {library_id!r} no longer exists")
    new, unchanged = index.index(library_id, [chunk_to_dict(c) for c in chunks],
                                 on_vectors=_indexing_progress(), generation=generation)
    _save_provenance(library_id, url, text, store, generation)
    return new, unchanged, len(chunks)


def _refresh_chunk_count(store: Any, library_id: str) -> None:
    """Record the library's final chunk count after a crawl.

    A crawl never deletes a page it did not find (KB-S14): discovery is not
    an authoritative deletion manifest -- a sitemap or map can omit pages,
    and a page cap, a bot wall or a sparse fallback makes absence weaker
    still. Retained content stays until it is removed explicitly.
    Blocking (SQLite): called through ``asyncio.to_thread``.
    """
    try:
        store.set_chunk_count(library_id, store.count_chunks(library_id))
    except Exception as exc:
        logger.warning("[kb_ingest] the chunk count of %s was not refreshed: %s", library_id, exc)


async def _admit_public_seed(seed_url: str) -> None:
    """Refuse a crawl seed acquisition would refuse, before anything exists.

    The same check the crawl makes of its seed before discovery
    (``web_acquire.dns_worker.validate_public_url``: every address the host
    resolves to, in the owned resolver child; never ``to_thread``), made at
    admission. Until 2026-10-15 a seed on a private, loopback or link-local
    address was admitted: its library and journal row were created, the
    crawl then failed on the seed, and the library stayed empty with no
    refusal shown. A private address is ``security_blocked``; a host that
    resolves to nothing is ``connect_error`` (transient: the resolver may be
    down).
    """
    from kazma_core.security.ssrf import UnresolvedHostError, validate_url
    from kazma_core.web_acquire.dns_worker import validate_public_url
    from kazma_core.web_acquire.trace import classify_failure

    try:
        await validate_public_url(seed_url, validator=validate_url)
    except UnresolvedHostError as exc:
        raise AcquisitionError(FetchErrorCode.CONNECT, f"crawl seed refused: {exc}",
                               transient=True) from None
    except ValueError as exc:  # SSRFError is one: what validate_url refuses with
        code, transient = classify_failure(exc)
        raise AcquisitionError(code, f"crawl seed refused: {exc}", transient=transient) from None


#: The scopes a crawl may take (:func:`_in_scope`).
CRAWL_SCOPES = ("tree", "prefix", "domain", "exact")


def _crawl_scope_for(store, library_id: str, scope: str | None, *, resume_job_id: str | None) -> str:
    """The scope a crawl takes: the one asked for; on a resume, the one the
    crawl ran with; else the one the owner chose for the library (its
    refreshes keep it); else Kazma's default. Runs in a thread."""
    from kazma_core.web_acquire import crawl_jobs

    if scope is None and resume_job_id:
        row = crawl_jobs.inspect_jobs(resume_job_id)
        if row is not None:
            scope = row['policy'].get('scope')
    if scope is None:
        scope = store.crawl_scope(library_id) or None
    scope = scope or _kb_scope_mode()
    if scope not in CRAWL_SCOPES:
        raise AcquisitionError(FetchErrorCode.POLICY, f'Unknown crawl scope {scope!r}; crawl admission refused.')
    return scope


async def _prepare_ingest_site(library_id, seed_url, *, max_pages=None, job_id=None, resume=False, scope=None,
                               allow_unlimited=False, after=None):
    """Admit a crawl: a refused seed (not http(s), KB-S09; on a private
    network or not resolving, :func:`_admit_public_seed`) or a store at its
    quota (KB-E10) is refused here, before anything is fetched or created;
    the journal refuses a second crawl of the same library (KB-E14)."""
    from kazma_core.stores.knowledge import KnowledgeUrlRefused, validate_web_url
    from kazma_core.web_acquire import crawl_jobs
    from kazma_core.web_acquire.policy import acquisition_policy

    try:
        seed_url = validate_web_url(seed_url)
    except KnowledgeUrlRefused as exc:
        raise AcquisitionError(FetchErrorCode.INVALID_URL, str(exc)) from None
    store = await asyncio.to_thread(_knowledge_store)
    await asyncio.to_thread(store.ensure_capacity, library_id)  # KnowledgeStorageFull, typed
    scope = await asyncio.to_thread(_crawl_scope_for, store, library_id, scope,
                                    resume_job_id=job_id if resume else None)
    policy = acquisition_policy()
    with crawl_policy(purpose="kb") as robots:
        respect = robots.enforce()
    cap = await asyncio.to_thread(_crawl_page_cap)
    if max_pages is not None and (type(max_pages) is not int or max_pages < 0):
        raise AcquisitionError(FetchErrorCode.POLICY, 'max_pages must be a nonnegative integer.')
    if max_pages == 0 and (not allow_unlimited or not await asyncio.to_thread(_may_lift_page_limit)):
        raise AcquisitionError(FetchErrorCode.POLICY, 'Only an admin may remove the page limit.')
    page_cap = cap if max_pages is None else min(cap, max_pages)
    snapshot = dict(mode=policy.mode, providers=sorted(policy.providers), robots=respect,
        scope=scope, max_pages=page_cap, max_depth=_kb_max_depth(), delay_ms=_kb_delay_ms())
    # Last of the checks (it starts a resolver child), and before the
    # journal row: a refused seed leaves no job and, its callers creating
    # the library only after this returns, no library.
    generation = await asyncio.to_thread(store.library_generation, library_id)
    if resume and job_id:
        previous = await crawl_jobs.call(crawl_jobs.inspect_jobs, job_id, within=await crawl_jobs.call(crawl_jobs.jobs_here))
        if not generation or not previous or previous.get("generation") != generation:
            raise AcquisitionError(FetchErrorCode.POLICY, 'This library or crawl is no longer available to continue.')
    await _admit_public_seed(seed_url)

    @contextmanager
    def claim(library):
        from kazma_core.stores.knowledge import KnowledgeLibraryClosing

        try:
            with store.hold_crawl_generation(library) as active:
                if active != generation:
                    raise AcquisitionError(FetchErrorCode.POLICY, 'This library or crawl is no longer available to continue.')
                yield active
        except KnowledgeLibraryClosing as exc:
            raise AcquisitionError(FetchErrorCode.POLICY, 'This library or crawl is no longer available to continue.') from exc

    job = await crawl_jobs.call(crawl_jobs.start, library_id, seed_url, snapshot, job_id=job_id,
        resume=resume, after=after, hold_generation=claim,
        on_cancel=lambda created: created.finish('interrupted'))
    return job, policy, respect, page_cap


def crawl_verdict(status: str, row: dict) -> tuple[str, list[str]]:
    """The crawl's verdict and its notes, from the journal row.

    Partial only for what may have lost pages the owner expected: a failed
    page (``status`` already says it) or an uncertain discovery or metadata
    fetch, which a resume can settle. Exclusions (robots, scope, login,
    gone) and limits -- the owner's page cap, the link walk's depth and
    frontier bounds, a sitemap read in part -- are notes on a completed crawl.
    "Partial" used to cover them all, so nearly every real crawl read as a
    problem (live 2026-10-31).
    """
    state = row.get('discovery') or {}
    notes = []
    if row.get('excluded'):
        notes.append('excluded')
    if row.get('page_capped'):
        notes.append('page_cap')
    if state.get('limited'):
        notes.append('link_walk_bounded')
    if row.get('metadata_limited'):
        notes.append('sitemap_bounded')
    if row.get('query_variants_skipped'):
        notes.append('query_variants_capped')
    if any(page.get('reason') == 'duplicate' for page in row.get('pages', ())):
        notes.append('duplicates')
    if row.get('removed'):
        notes.append('removed')  # pages the site removed left the library
    if row.get('refusal'):
        notes.append('site_refusing')
    if status == 'completed' and not row.get('fetched') and row.get('excluded'):
        notes.append('nothing_stored')  # every page kept out: a warning, not a success
    if status == 'completed' and (state.get('ambiguous') or any(
            record['status'] == 'ambiguous' for record in row.get('metadata', {}).values())):
        status = 'partial'
    return status, notes


#: The scopes the Knowledge page offers, in the owner's words.
PREVIEW_SCOPES = {"section": "tree", "site": "domain", "page": "exact"}
#: How long a preview may take; a site slower than this is told to crawl.
_PREVIEW_DEADLINE_S = 90.0
#: How many of each scope's pages a preview names.
_PREVIEW_SAMPLE = 10


async def preview_site(seed_url: str, *, scope: str | None = None) -> dict[str, Any]:
    """What a crawl of *seed_url* would fetch, before it starts.

    Runs the crawl's own discovery -- sitemaps, llms.txt, then a link walk --
    behind the crawl's own admission (an http(s) address on a public
    network) and under its acquisition and robots policy, with no journal
    row, no library and nothing fetched page by page or indexed. Answers
    where the list came from (``source``), how many pages each scope the
    Knowledge page offers holds with a few of each (``None`` where only a
    crawl can tell: a link walk follows the chosen scope's links, so the
    other scopes are not walked), whether a sitemap was read in part, and
    the crawl's page cap. Robots rules, logins and dead links are found page
    by page during the crawl, so a preview's count is an upper bound.
    """
    from kazma_core.bounded_cancel import wait_for_bounded
    from kazma_core.stores.knowledge import KnowledgeUrlRefused, validate_web_url
    from kazma_core.web_acquire.policy import acquisition_policy, policy_scope

    try:
        seed = validate_web_url(seed_url)
    except KnowledgeUrlRefused as exc:
        raise AcquisitionError(FetchErrorCode.INVALID_URL, str(exc)) from None
    chosen = scope or _kb_scope_mode()
    if chosen not in CRAWL_SCOPES:
        raise AcquisitionError(FetchErrorCode.POLICY, f'Unknown crawl scope {chosen!r}; preview refused.')
    await _admit_public_seed(seed)
    policy = acquisition_policy()
    with crawl_policy(purpose="kb") as job_policy:
        job_policy.enforce()
    report: dict[str, Any] = {}
    token = _DISCOVERY_REPORT.set(report)
    try:
        # The task copies the context: its discovery writes into ``report``.
        with policy_scope(policy), crawl_policy(job=job_policy):
            task = asyncio.ensure_future(kb_discover_pages(seed, mode=chosen))
    finally:
        _DISCOVERY_REPORT.reset(token)
    try:
        pages = await wait_for_bounded(task, _PREVIEW_DEADLINE_S, what="crawl preview", cancel_timeout=15.0)
    except TimeoutError:
        raise AcquisitionError(FetchErrorCode.TIMEOUT, 'The site took too long to list its pages; '
                               'start the crawl, which lists them as it goes.', transient=True) from None
    raw = report.get("raw")
    scopes: dict[str, Any] = {}
    for word, mode in PREVIEW_SCOPES.items():
        if mode == "exact":
            urls = [_canonical_page_url(seed) or seed]
        elif mode == chosen:
            urls = list(dict.fromkeys(pages + report.get("waiting", [])))
        elif raw is not None:
            urls = _order_urls_seed_first(seed, [url for url in raw if _in_scope(seed, url, mode)], mode)
        else:
            urls = None
        scopes[word] = None if urls is None else {"pages": len(urls), "sample": urls[:_PREVIEW_SAMPLE]}
    source = report.get("source", "seed_only")
    return {"seed": seed, "scope": chosen, "source": source, "scopes": scopes, "page_cap": await asyncio.to_thread(_crawl_page_cap),
            "delay_ms": _kb_delay_ms(),
            "sitemap_limited": source == "sitemap" and bool(report.get("sitemap_limited"))}


#: Addresses of one page that differ only in their query string, at most:
#: a calendar's every month, a catalogue's every filter combination, a
#: search page's every term filled the page cap with one page's copies. The
#: page without a query string does not count (2026-11-13).
_QUERY_VARIANTS_PER_PATH = 5
#: Pages a refresh asks the site for again beyond what discovery found, at
#: most: the library's own pages, the ones asked about least recently first
#: (``web_pages_due``). They count against the crawl's page cap with the
#: pages discovery found (:func:`_revisit_turns`).
_REVISIT_MAX = 200


class _QueryVariants:
    """Counts each page's query-string addresses (scheme, host and path)."""

    def __init__(self) -> None:
        self.counts: dict[tuple[str, str, str], int] = {}

    @staticmethod
    def _key(url: str) -> tuple[str, str, str] | None:
        parsed = urlparse(url)
        if not parsed.query:
            return None
        return (parsed.scheme, (parsed.hostname or "").lower(), parsed.path or "/")

    def count(self, url: str) -> None:
        """Count *url*, already taken (a resumed walk's queue)."""
        key = self._key(url)
        if key is not None:
            self.counts[key] = self.counts.get(key, 0) + 1

    def admit(self, url: str) -> bool:
        """Whether *url* may be taken; counted when it may."""
        key = self._key(url)
        if key is None:
            return True
        if self.counts.get(key, 0) >= _QUERY_VARIANTS_PER_PATH:
            return False
        self.counts[key] = self.counts.get(key, 0) + 1
        return True


def _cap_query_variants(urls: list[str]) -> tuple[list[str], int]:
    """*urls* with at most :data:`_QUERY_VARIANTS_PER_PATH` query-string
    addresses per page (in their order), and how many were left out."""
    variants = _QueryVariants()
    kept = [url for url in urls if variants.admit(url)]
    return kept, len(urls) - len(kept)


def _revisit_turns(store: Any, library_id: str, page_cap: int, discovered: int) -> int:
    """How much of a refresh's page cap goes to asking for pages the library
    holds that discovery did not keep: what discovery leaves of the cap, and
    a quarter of it when discovery fills it -- a fraction a refresh when the
    cap is under four, carried over (``KnowledgeStore.take_revisit_turns``):
    one refresh in four at a cap of one, one in two at a cap of two. Never
    more than :data:`_REVISIT_MAX` nor the cap: the cap is the crawl's total,
    and a refresh never asks for more pages than the owner allowed.

    With least recently asked first (:func:`_pages_to_revisit`), each of the
    H held pages in scope that discovery does not keep is asked within
    ceil(4 * H / cap) refreshes when discovery fills a cap of up to four,
    and within ceil(H / ceil(r / 2)) refreshes of r turns each above it.
    A store that cannot keep the carried part costs it (a WARNING), never
    the crawl. Blocking (SQLite): through ``crawl_jobs.call``."""
    import sqlite3

    earned = max(page_cap - discovered, page_cap / 4)
    most = min(_REVISIT_MAX, page_cap)
    try:
        return store.take_revisit_turns(library_id, earned, most=most)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("[kb_ingest] the held-page turns of library %s were not carried over (%s)",
                       library_id, type(exc).__name__)
        return max(0, min(most, int(earned)))


def _pages_to_revisit(store: Any, library_id: str, seed_url: str, scope_mode: str,
                      discovered: list[str], room: int) -> list[str]:
    """Up to *room* pages the library holds that are not in *discovered*,
    inside the crawl's scope, that a refresh asks the site for again: the
    ones asked about least recently. Pages whose 404 a crawl can now confirm
    (``HeldPage.due``) go first but take at most half of the room, rounded
    down, so at least half of every refresh's turns -- the only one, when
    there is one -- go least recently asked first, and a page every crawl
    fails to settle never holds them: each ask moves it to the back
    (``_note_checked``). Blocking (SQLite): through ``crawl_jobs.call``."""
    if room <= 0:
        return []
    known = {_canonical_page_url(url) or url for url in discovered}
    held: list[HeldPage] = []
    for page in store.web_pages_due(library_id):
        key = _canonical_page_url(page.url) or page.url
        if key in known or not _in_scope(seed_url, page.url, scope_mode):
            continue
        known.add(key)
        held.append(page)
    first = [page.url for page in held if page.due][:room // 2]
    return first + [page.url for page in held if page.url not in first][:room - len(first)]


#: Waits before a removal the store refused is tried again in the same
#: crawl (a locked database), without asking the site again.
_REMOVAL_RETRY_WAITS = (0.5, 2.0)


def _with_store_retries(action: Any, what: str, library_id: str, url: str) -> Any:
    """*action()*, tried again after :data:`_REMOVAL_RETRY_WAITS` when the
    store refuses it; ``None`` when every try failed (a WARNING each).
    Blocking: through ``crawl_jobs.call``."""
    import sqlite3
    import time as _time

    for wait in (*_REMOVAL_RETRY_WAITS, None):
        try:
            return action()
        except (sqlite3.Error, OSError) as exc:
            logger.warning("[kb_ingest] %s of %s in library %s failed (%s)%s", what, url[:200], library_id,
                           type(exc).__name__, "; trying again" if wait is not None else "")
            if wait is None:
                return None
            _time.sleep(wait)
    return None


def _settle_gone_page(index: Any, library_id: str, url: str, fetch: Any, generation: str | None = None) -> str:
    """A page the site answered 404 or 410 for: ``removed`` when the library
    held it and the site's answer takes it out (its fetched copy goes too),
    ``pending`` when a 404 waits for a later crawl to confirm it, else
    ``not_held``. ``failed`` when the store would not take it out, even
    tried again: the page is still in the library and the crawl says so
    (a failed page), never a page kept out by a rule. With *generation*
    (the library the crawl is for), a library deleted since raises
    ``KnowledgeLibraryGone`` and nothing is touched. Blocking."""
    status = getattr(fetch, "http_status", None)
    answer = _with_store_retries(lambda: index.page_gone(library_id, url, status, generation=generation),
                                 "taking out a page the site no longer has", library_id, url)
    if answer is None:
        return "failed"
    if answer["outcome"] == "removed":
        _drop_provenance(library_id, url, getattr(index, "store", None))
    return answer["outcome"]


def _retire_for(index: Any, library_id: str, urls: Any, keeper: str, generation: str | None = None) -> str:
    """The library's old text under *urls*, whose page it now holds under
    *keeper* (a redirect, or the same text as another page), leaves the
    library with its vectors and its fetched copy. ``clean`` when none of
    it is left; ``failed`` when the store would not take one out, even tried
    again (its old text is still searchable, and the crawl says so);
    ``keeper_missing`` when the library does not hold *keeper* at the moment
    of retiring (``KnowledgeStore.retire_page``): nothing more is taken out,
    the old address may hold the text's only copy. With *generation* (the
    library the page went into), a library deleted since -- or deleted and
    made again -- raises ``KnowledgeLibraryGone`` and nothing of the new one
    is touched. Blocking."""
    clean = True
    for url in urls:
        answer = _with_store_retries(
            lambda url=url: index.retire_page(library_id, url, keeper=keeper, generation=generation),
            "taking out the old text of a page held elsewhere now", library_id, url)
        if answer is None:
            clean = False
        elif answer["outcome"] == "keeper_missing":
            return "keeper_missing"
        elif answer["outcome"] == "retired":
            _drop_provenance(library_id, url, getattr(index, "store", None))
    return "clean" if clean else "failed"


def _retire_superseded(index: Any, library_id: str, urls: Any, generation: str | None = None, *,
                       keeper: str) -> bool:
    """:func:`_retire_for` for a single page's add: True when none of the
    old text under *urls* is left; False when the store would not take one
    out, even tried again, or the library does not hold *keeper* -- the old
    text stays searchable, and the add says so. Blocking."""
    taken = _retire_for(index, library_id, urls, keeper, generation)
    if taken == "keeper_missing":
        logger.warning("[kb_ingest] the old text of %s stays: library %s does not hold %s, which should "
                       "hold it now", ", ".join(str(u)[:200] for u in urls), library_id, keeper[:200])
    return taken == "clean"


#: Why a page's outcome is a failure although the site answered: the
#: library still holds text it should no longer hold.
_REMOVAL_FAILED = ("The library still holds this page's old text: the store would not take it out. "
                   "A later Refresh tries again; the server log names the cause.")


def _text_digest(text: str) -> str:
    """A page's text, named for finding the same text under another address
    (whitespace does not count)."""
    import hashlib

    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()[:16]


class _RetryBudget:
    """The retries one crawl has left for all its pages (``_PAGE_RETRY_BUDGET``):
    a site that is down costs a bounded wait, never one per page. *used* is
    what the crawl spent before (its journal's ``retries_used``): a Resume
    never refills it."""

    def __init__(self, used: int = 0) -> None:
        self.used = max(0, int(used))
        self.left = max(0, _PAGE_RETRY_BUDGET - self.used)


class _ContinuationPaused(Exception):
    """The library is no longer the active generation this batch belongs to."""


async def _check_continuation(saved):
    if saved and 'continued_after' in saved:
        def active():
            return _knowledge_store().active_crawl_generation(saved['library_id'])

        if not saved.get('generation') or await asyncio.to_thread(active) != saved['generation']:
            raise _ContinuationPaused


async def _fetch_with_retries(url: str, checker: Any, job_policy: Any, budget: _RetryBudget, *, saved=None):
    """Fetch one crawl page, trying a hiccup again inside the crawl.

    A dropped connection, a server's "try later", a DNS answer that came back
    private while the line was down (live 2026-10-31) is tried again after
    ``_PAGE_RETRY_WAITS``, every check run again. Yields ``("retry", wait,
    None, reason)`` before each wait, then ``("done", text, status, reason)``
    from :func:`_extract_page`.
    """
    attempt = 0
    while True:
        await _check_continuation(saved)
        with crawl_policy(job=job_policy):
            text, status, reason = await _extract_page(url, scope_check=checker)
        fetch = _PAGE_FETCH.get()
        settled = (text is not None and status == "ok") or status == "excluded" or fetch is None
        if (settled or attempt >= len(_PAGE_RETRY_WAITS) or budget.left <= 0
                or not worth_retrying(fetch.error_code, fetch.http_status,
                                      transient=bool(getattr(fetch, "transient", False)))):
            yield "done", text, status, reason
            return
        wait = _PAGE_RETRY_WAITS[attempt]
        attempt += 1
        budget.left -= 1
        budget.used += 1
        yield "retry", wait, None, reason
        await asyncio.sleep(wait)


def _log_outcome(row: dict, status: str, notes: list[str]) -> None:
    """One line per crawl and one per page not stored, for the weekly
    report's tally by verdict and by reason (``observability.firing_ledger``)."""
    from kazma_core.web_acquire.crawl_jobs import page_outcomes

    pages = page_outcomes(row)
    counts = {name: sum(page["outcome"] == name for page in pages)
              for name in ("ingested", "unchanged", "excluded", "removed", "failed")}
    logger.info("[kb_ingest] crawl outcome: %s library=%s ingested=%d unchanged=%d excluded=%d removed=%d "
                "failed=%d notes=%s",
                status, row["library_id"], counts["ingested"], counts["unchanged"], counts["excluded"],
                counts["removed"], counts["failed"], ",".join(notes) or "-")
    for page in pages:
        if page["outcome"] in ("excluded", "failed"):
            logger.info("[kb_ingest] page %s (%s): %s", page["outcome"], page["reason"] or "other", page["url"])
        elif page["outcome"] == "removed":
            logger.info("[kb_ingest] page removed from the library (%s): %s", page["reason"] or "gone",
                        page["url"])


async def ingest_site(
    library_id: str,
    seed_url: str,
    *,
    max_pages: int | None = None,
    job_id: str | None = None,
    resume: bool = False,
    scope: str | None = None,
    _prepared=None,
) -> AsyncIterator[ProgressUpdate]:
    """Run a durable crawl; an explicit resume skips settled/ambiguous pages."""
    from kazma_core.web_acquire import crawl_jobs
    from kazma_core.web_acquire.policy import acquisition_policy, policy_scope
    from kazma_core.playwright_loop import finish_owned

    try:
        job, policy, respect, page_cap = _prepared or await _prepare_ingest_site(
            library_id, seed_url, max_pages=max_pages, job_id=job_id, resume=resume, scope=scope)
    except AcquisitionError as exc:
        if exc.code != FetchErrorCode.POLICY:
            raise
        yield ProgressUpdate(phase='error', message=f'{exc.code.value}: {exc}', errors=[f'{exc.code.value}: {exc}'])
        return
    iterator = _ingest_site_impl(library_id, seed_url, max_pages=page_cap, checkpoint=job)
    status = 'interrupted'
    interrupted_by = None
    try:
        while True:
            token = crawl_jobs.current_crawl.set(job)
            try:
                with policy_scope(policy), crawl_policy(respect=respect):
                    update = await anext(iterator)
            except _ContinuationPaused:
                update = ProgressUpdate(phase="interrupted", interrupted_by="library_inactive")
            except StopAsyncIteration:
                break
            finally:
                crawl_jobs.current_crawl.reset(token)
            update.job_id = job.job_id
            await crawl_jobs.call(job.progress, update)
            if update.phase in ('done', 'error', 'interrupted'):
                if update.phase == 'interrupted':
                    # The crawl stopped itself (a refusing site): its pages
                    # not reached wait for Resume, never auto-resumed.
                    status, interrupted_by = 'interrupted', update.interrupted_by or None
                else:
                    status = 'failed' if update.phase == 'error' else 'partial' if update.failed else 'completed'
                row = await crawl_jobs.call(job.read)
                status, notes = crawl_verdict(status, row)
                await crawl_jobs.call(job.update, lambda saved, notes=notes: saved.update(notes=notes))
                _log_outcome(row, status, notes)
            yield update
    finally:
        try:
            await finish_owned(iterator.aclose())
        finally:
            await finish_owned(crawl_jobs.call(job.finish, status, interrupted_by=interrupted_by))


async def _new_frontier(checkpoint, store, library_id: str, seed_url: str, scope_mode: str,
                        pages: list[str], page_cap: int, *, refresh: bool) -> list[str]:
    """The pages a new crawl takes, recorded in its journal."""
    from kazma_core.web_acquire.crawl_jobs import call

    # Addresses that differ only in their query string (a calendar's months,
    # a catalogue's filters) are kept to a few per page before the page cap,
    # so the cap is spent on pages (2026-11-13).
    pages, variants_skipped = _cap_query_variants(pages)
    if variants_skipped:
        await call(checkpoint.update, lambda row, n=variants_skipped: row.update(query_variants_skipped=n))
    revisits: list[str] = []
    if not page_cap:
        # Admin opted out of a page count. Admission, journal bytes, storage,
        # depth and disk checks still apply to the entire discovered set.
        page_cap = len(pages) + _REVISIT_MAX
    if refresh:
        # A refresh asks the site for the pages the library holds too, so a
        # page the site removed is seen even when it left the sitemap; only
        # the site's answer for it takes it out (page_gone). They share the
        # page cap with what discovery found: the cap is the crawl's total.
        share = await call(_revisit_turns, store, library_id, page_cap, len(pages))
        revisits = await call(_pages_to_revisit, store, library_id, seed_url, scope_mode,
                              pages[:page_cap - share], share)
    kept = pages[:page_cap - len(revisits)]
    remaining = pages[len(kept):]
    held = set(kept)
    pages = kept + [url for url in revisits if url not in held]
    await call(checkpoint.frontier, pages, remaining=remaining)
    return pages


async def _excluded_page_reason(index, library_id: str, url: str, generation: str | None = None) -> str:
    """Why an excluded page is excluded; ``removed`` when it was a page the
    library holds that the site no longer has (410 at once, a 404 once a
    later crawl finds it missing again), ``gone_unconfirmed`` for a first
    404, ``removal_failed`` when the store would not take it out (the
    page is a failure then, not an exclusion)."""
    from kazma_core.web_acquire.crawl_jobs import call

    page_reason = _PAGE_REASON.get()
    if page_reason != "gone":
        return page_reason
    gone = await call(_settle_gone_page, index, library_id, url, _PAGE_FETCH.get(), generation)
    if gone == "failed":
        return "removal_failed"
    if gone == "removed":
        return "removed"
    return "gone_unconfirmed" if gone == "pending" else page_reason


async def _record_failed_page(checkpoint, result: IngestResult, url: str, reason: str | None,
                              streak: Any) -> str | None:
    """A page that gave no text: in the result and the journal, with the
    run of refusals it extends (one write). The refusal class whose run
    reached the limit, or None."""
    from kazma_core.web_acquire.crawl_jobs import call

    result.failed_urls.append(url)
    if reason:
        result.errors.append(f"{url}: {reason}")
        logger.warning("[kb_ingest] page failed %s: %s", url, reason)
    else:
        result.errors.append(f"{url}: fetch returned no content")
    page_reason = _PAGE_REASON.get() or 'no_text'
    refused = streak.failed(page_reason)
    await call(checkpoint.end_page, url, error=reason or 'No readable content', reason=page_reason,
               streak=streak.counts)
    return refused


def _seen_in_this_crawl(url: str, text: str, stored_as: set[str],
                        texts: dict[str, str]) -> tuple[str, str, str, str | None]:
    """Whether this crawl already holds the fetched page: ``("stored", ...)``
    when it stored the page this fetch landed on (two links that redirect to
    one page index it once, KB-E14), ``("duplicate", ..., first)`` when it
    stored the same text under another address, else ``("new", ...)``;
    with the page's identity and its text's digest."""
    identity = _OBSERVED_URL.get() or url
    if identity in stored_as:
        return "stored", identity, "", None
    digest = _text_digest(text)
    first = texts.get(digest)
    if first is not None and first != identity:
        return "duplicate", identity, digest, first
    return "new", identity, digest, None


def _obsolete_addresses(seen: str, url: str, identity: str, first: str | None,
                        stored_as: set[str]) -> list[str]:
    """The addresses whose old text this answer makes obsolete: the one
    asked for when it redirects to a page held elsewhere, and, for a page
    whose text another page of this crawl holds, the address it landed on
    too. Never one this crawl stored, nor the page now holding the text."""
    keeper = first if seen == "duplicate" else identity
    named = (url, identity) if seen == "duplicate" else (url,)
    return [key for key in dict.fromkeys(named) if key not in stored_as and key != keeper]


async def _record_removal_failed(checkpoint, result: IngestResult, url: str, streak: Any = None) -> None:
    """A page whose old text the store would not take out: a failed page,
    said in the result and the journal, never a page kept out by a rule."""
    from kazma_core.web_acquire.crawl_jobs import call

    result.failed_urls.append(url)
    result.errors.append(f"{url}: {_REMOVAL_FAILED}")
    await call(checkpoint.end_page, url, error=_REMOVAL_FAILED, reason="removal_failed",
               streak=None if streak is None else streak.counts)


async def _obsolete_taken_out(checkpoint, result: IngestResult, index: Any, library_id: str, url: str,
                              obsolete: list[str], streak: Any, *, keeper: str,
                              generation: str | None) -> str:
    """Take *obsolete* addresses' old text out of the library, for the page
    *keeper* that holds it now (:func:`_retire_for`): ``clean``,
    ``keeper_missing`` (nothing taken out), or ``failed`` -- the page is
    then recorded failed (:func:`_record_removal_failed`)."""
    from kazma_core.web_acquire.crawl_jobs import call

    taken = await call(_retire_for, index, library_id, obsolete, keeper, generation) if obsolete else "clean"
    if taken == "failed":
        await _record_removal_failed(checkpoint, result, url, streak)
    return taken


async def _held_elsewhere(checkpoint, result: IngestResult, index: Any, library_id: str, url: str,
                          seen: tuple[str, str, str | None], stored_as: set[str], streak: Any,
                          generation: str | None) -> str:
    """A fetched page whose text this crawl holds already (*seen*, from
    :func:`_seen_in_this_crawl`: what, the page's identity, the page first
    holding the text): ``unchanged`` -- the page it landed on is one this
    crawl stored; ``duplicate`` -- another page holds its text; ``failed``
    -- an address it makes obsolete could not be taken out; ``store`` --
    new text, or the page that was to hold it is not in the library (an
    older resume point named the address asked for, not the page stored):
    the crawl stores it. The obsolete addresses go first, each for the page
    holding the text, checked when it is taken out; the page is settled in
    the journal here, but for ``store``."""
    from kazma_core.web_acquire.crawl_jobs import call

    what, identity, first = seen
    if what == "new":
        return "store"
    if what == "stored":
        # The site served a page this crawl holds: it is not refusing (a
        # duplicate's text is no such proof).
        streak.stored()
    keeper = first if what == "duplicate" else identity
    taken = await _obsolete_taken_out(checkpoint, result, index, library_id, url,
                                      _obsolete_addresses(what, url, identity, first, stored_as),
                                      streak if what == "stored" else None, keeper=keeper, generation=generation)
    if taken != "clean":
        return "failed" if taken == "failed" else "store"
    if what == "stored":
        await call(checkpoint.end_page, url, unchanged=True, streak=streak.counts)
        return "unchanged"
    await call(checkpoint.end_page, url, excluded=True, reason="duplicate",
               error=f"The same text as {first}"[:1000])
    return "duplicate"


def _still_the_library(store: Any, library_id: str, generation: str | None) -> bool:
    """Whether the library a crawl or a page add is for still exists: the
    same generation, not one deleted and made again under its id since. A
    crawl asks before each page; one that is gone stops it (KB-E02); an add
    asks before it publishes (:func:`ingest_url`). Blocking."""
    return generation is not None and store.library_generation(library_id) == generation


async def _crawl_generation(checkpoint, store: Any, library_id: str, saved: dict) -> str | None:
    """The library a crawl is for (``KnowledgeStore.library_generation``):
    the one its journal names -- a Resume works for the library the crawl
    began in, never one made again under its id since. Only the original
    claim can bind a library the caller created after admission."""
    from kazma_core.web_acquire.crawl_jobs import call

    if saved.get("generation") or not checkpoint.awaiting_library:
        return saved.get("generation")
    generation = await call(store.library_generation, library_id)
    if generation:
        await call(checkpoint.update, lambda row: row.update(generation=generation))
    return generation


def _page_unchanged(n_chunks: int, new: int, unchanged_chunks: int) -> bool:
    """The page's stored chunks equal the fetched ones; a page that could
    not be stored raises before this and is failed, never counted (KB-E02)."""
    return bool(n_chunks and new == 0 and unchanged_chunks >= n_chunks)


def _not_stored_reason(exc: BaseException, url: str) -> str:
    """Why a fetched page was not stored, said without a library's text.

    A Knowledge refusal (the store at its quota, the library deleted) or an
    acquisition refusal is Kazma's sentence. Anything else -- SQLite's or the
    vector store's error, whose text names files and statements -- is its
    type, logged with the text; the Knowledge page shows the reason.
    """
    from kazma_core.errors import validation_error
    from kazma_core.stores.knowledge import KnowledgeLibraryGone, KnowledgeStorageFull

    if isinstance(exc, (KnowledgeStorageFull, KnowledgeLibraryGone, AcquisitionError)):
        logger.warning("[kb_ingest] page failed %s: %s", url, exc)
        return validation_error(exc)
    logger.warning("[kb_ingest] page failed %s: %s", url, exc, exc_info=exc)
    return f"the store refused it ({type(exc).__name__}; the server log has the details)"


def _stops_the_crawl(exc: BaseException) -> bool:
    """An error of the crawl itself (its journal, its policy, its capacity),
    not of one page: it ends the crawl instead of failing a page."""
    return isinstance(exc, AcquisitionError) and exc.code.value in (
        'storage_error', 'policy_error', 'resource_limit')


def _knowledge_off_now(asker: str | None) -> str:
    """Why a crawl for *asker* may not fetch its next page: Knowledge is off
    for them (Spaces S2-11), or their features cannot be read; "" when it
    may. Knowledge's admission for a crawl in progress
    (``features.ADMISSIONS``). Blocking (the identity store)."""
    from kazma_core.spaces.features import work_refusal
    from kazma_core.spaces.identity import IdentityUnavailable

    try:
        return work_refusal("knowledge", asker) or ""
    except IdentityUnavailable:
        return "Accounts cannot be read right now; the crawl waits for a Resume."


async def _crawl_frontier(checkpoint, store: Any, library_id: str, seed_url: str, scope_mode: str,
                          saved: dict, pages: list[str], page_cap: int) -> tuple[list[str], set[str]]:
    """The pages this run of :func:`_ingest_site_impl` walks, and those of
    them already settled.

    A fresh discovery is recorded in the journal first
    (:func:`_new_frontier`), without the pages the job already holds."""
    if not saved['discovered']:
        seen = {page['url'] for page in saved['pages']}
        pages = await _new_frontier(checkpoint, store, library_id, seed_url, scope_mode,
                                    [url for url in pages if url not in seen],
                                    page_cap, refresh=not seen and saved.get('kind') == 'refresh')
    # History remains in the same job for counts, redirects and duplicate
    # text. A resume or continuation never claims a settled page again.
    settled = {page['url'] for page in saved['pages'] if page['status'] != 'pending'}
    if not saved['discovered'] and settled:
        pages = [page['url'] for page in saved['pages']] + pages
    return pages, settled


async def _ingest_site_impl(
    library_id: str,
    seed_url: str,
    *,
    max_pages: int | None = None,
    checkpoint=None,
) -> AsyncIterator[ProgressUpdate]:
    """Ingest a whole doc tree, yielding progress as it goes.

    Discovery is sitemap-first; per-page extraction is tiered with a
    Playwright full-DOM fallback for tabbed/JS pages.  Per-page dedup via
    content hash means a refresh only re-indexes changed pages.
    """
    # Capture job policy without leaving ContextVars set while yielding progress.
    try:
        with crawl_policy(purpose="kb") as job_policy:
            job_policy.enforce()
    except AcquisitionError as exc:
        yield ProgressUpdate(phase="error", message=f"crawl policy failed: {exc}")
        return
    from kazma_core.web_acquire.crawl_jobs import call

    saved = await call(checkpoint.read)
    store = await call(_knowledge_store)
    # A new library is created by the caller after seed admission. Bind
    # that first claim before any discovery, checkpoint or progress yield.
    generation = await _crawl_generation(checkpoint, store, library_id, saved)
    if not await call(_still_the_library, store, library_id, generation):
        yield ProgressUpdate(phase="error", message="the library was deleted; the crawl stopped")
        return
    page_cap = saved['policy']['max_pages']
    delay_ms = saved['policy']['delay_ms']
    began = datetime.now(UTC)
    started = began.isoformat()
    result = IngestResult()

    # ── Discover ─────────────────────────────────────────────────────
    yield ProgressUpdate(phase="discover", started_at=started, message=f"discovering pages under {seed_url}")

    # Discovery runs as a task so we can stream its progress messages to
    # the caller live (otherwise the slow robots.txt/sitemap/Playwright
    # sequence looks like a silent hang).  The callback pushes messages
    # into a queue; we drain it while awaiting the discovery result.
    import asyncio as _aio
    progress_q: _aio.Queue[str] = _aio.Queue(maxsize=64)

    async def _on_discovery_progress(msg: str) -> None:
        if progress_q.full():
            progress_q.get_nowait()
        progress_q.put_nowait(msg[:2000])

    try:
        from kazma_core.security.ssrf import validate_url

        from kazma_core.web_acquire.dns_worker import validate_public_url

        await validate_public_url(seed_url, validator=validate_url)
    except Exception as exc:
        yield ProgressUpdate(phase="error", message=f"invalid seed: {exc}", started_at=started)
        return

    scope_mode = saved['policy']['scope']
    # "Just this page" crawls only its seed, so a fetch may follow the seed's
    # redirects within the site: a page that moved is the page asked for
    # (rfc-editor.org moved every /rfc/rfcNNNN; the crawl refused it as out
    # of scope, live corpus 2026-10-31).
    fetch_scope = "domain" if scope_mode == "exact" else scope_mode
    checker = lambda target: _in_scope(seed_url, target, fetch_scope)
    async def discover_or_resume():
        await _check_continuation(saved)
        if saved['discovered']:
            return [page['url'] for page in saved['pages']]
        return await kb_discover_pages(seed_url, mode=scope_mode, on_progress=_on_discovery_progress)

    with crawl_policy(job=job_policy):
        disco_task = _aio.create_task(discover_or_resume())
    try:
        while not disco_task.done():
            # Drain any progress messages that arrived, with a short timeout
            # so we still poll the task promptly.
            try:
                msg = await _aio.wait_for(progress_q.get(), timeout=0.5)
                yield ProgressUpdate(
                    phase="discover", started_at=started,
                    message=f"discovery: {msg}",
                )
            except _aio.TimeoutError:
                # No message yet; yield control so the task can progress.
                await _aio.sleep(0.1)
        # Task finished — drain any remaining messages.
        while not progress_q.empty():
            msg = progress_q.get_nowait()
            yield ProgressUpdate(phase="discover", started_at=started, message=f"discovery: {msg}")
        pages = await disco_task
    except _ContinuationPaused:
        raise
    except Exception as exc:
        disco_task.cancel()
        yield ProgressUpdate(phase="error", message=f"discovery failed: {exc}", started_at=started)
        return
    finally:
        # Includes cancellation and async-generator close (BaseExceptions).
        # Await ownership cleanup so a cancelled crawl cannot keep discovering.
        if not disco_task.done():
            disco_task.cancel()
        await _aio.gather(disco_task, return_exceptions=True)

    from kazma_core.spaces.scope import bound_asker
    from kazma_core.stores.knowledge import KnowledgeLibraryGone, KnowledgeStorageFull
    from kazma_core.web_acquire.crawl_jobs import refusal_text, stop_refused
    from kazma_core.web_acquire.page_outcome import RefusalStreak

    crawl_asker = bound_asker()  # whom the crawl is for: its start's or its resume's scope

    index = await call(_knowledge_index)
    pages, settled = await _crawl_frontier(checkpoint, store, library_id, seed_url, scope_mode,
                                           saved, pages, page_cap)
    result.pages_discovered = len(pages)
    yield ProgressUpdate(
        phase="discover", discovered=len(pages), started_at=started,
        message=f"discovered {len(pages)} pages — starting fetch",
    )

    # ── Fetch + ingest each page (shared Playwright for the job) ─────
    fetched = saved['fetched']
    failed = saved['failed'] + sum(page['status'] == 'ambiguous' for page in saved['pages'])
    chunks_new = saved['ingested']
    chunks_skipped = saved['skipped']
    stored_as: set[str] = set()  # page identities stored by this run (KB-E14)
    # Each text is stored once: a page whose text another page of this crawl
    # already stored (the same article under several addresses) is a
    # duplicate. Kept in the journal, so a resumed crawl knows them too.
    # The page each text was stored under (a redirect's own address, when
    # the journal names it): a resumed crawl never takes it for a duplicate.
    texts: dict[str, str] = {page['digest']: page.get('stored_as') or page['url'] for page in saved['pages']
                             if page.get('digest') and page['status'] == 'completed'}
    stopped = ""  # why the crawl stopped early, if it did

    pages_unchanged = saved['pages_unchanged']
    excluded = saved.get('excluded', 0)
    removed = saved.get('removed', 0)
    # What the crawl spent before a stop stays spent: its retries and its run
    # of refusals are in its journal row (a Resume never refills them).
    budget = _RetryBudget(saved.get('retries_used', 0))
    streak = RefusalStreak(saved.get('refusal_streak'))
    refused = None  # the class of refusal that stopped the crawl, if one did
    feature_off = ""  # why the person's Knowledge stopped the crawl, if it did
    async with _pw_browser_scope():
        for i, url in enumerate(pages):
            if url in settled:
                continue
            # A deleted library stops its crawl before the next fetch: no
            # more egress, allowance or writes for it (KB-E02); nor for one
            # made again under its id since.
            await _check_continuation(saved)
            if not await call(_still_the_library, store, library_id, generation):
                stopped = "the library was deleted; the crawl stopped"
                break
            # Knowledge's admission, asked before every page (Spaces S2-11):
            # switched off for the person the crawl is for, the crawl stops
            # before the next fetch and its pages wait for a Resume.
            feature_off = await call(_knowledge_off_now, crawl_asker)
            if feature_off:
                break
            if not await call(checkpoint.begin_page, url):
                continue
            # Asked now, whatever the answer: the next refresh moves on.
            await call(_note_checked, store, library_id, url)
            yield ProgressUpdate(
                phase="fetch",
                discovered=len(pages), fetched=fetched, ingested=chunks_new,
                skipped=chunks_skipped, failed=failed, excluded=excluded, removed=removed,
                current_url=url,
                message=f"[{i + 1}/{len(pages)}] {url}",
                started_at=started,
            )
            try:
                async for event, text, status, reason in _fetch_with_retries(url, checker, job_policy, budget, saved=saved):
                    if event == "retry":
                        # Spent before the wait: a stop during it keeps it spent.
                        await call(checkpoint.update, lambda row, used=budget.used: row.update(retries_used=used))
                        yield ProgressUpdate(
                            phase="fetch", discovered=len(pages), fetched=fetched, ingested=chunks_new,
                            skipped=chunks_skipped, failed=failed, excluded=excluded, removed=removed,
                            current_url=url,
                            message=f"[{i + 1}/{len(pages)}] retrying in {text} s: {reason or 'no content'}",
                            started_at=started,
                        )
                if status == "excluded":
                    page_reason = await _excluded_page_reason(index, library_id, url, generation)
                    if page_reason == "removal_failed":
                        # Still in the library: said, never an exclusion.
                        failed += 1
                        await _record_removal_failed(checkpoint, result, url)
                        yield ProgressUpdate(
                            phase="fetch", discovered=len(pages), fetched=fetched, ingested=chunks_new,
                            skipped=chunks_skipped, failed=failed, excluded=excluded, removed=removed,
                            current_url=url,
                            message=f"[{i + 1}/{len(pages)}] failed: {_REMOVAL_FAILED}",
                            started_at=started,
                        )
                        continue
                    if page_reason == "removed":
                        removed += 1
                        await call(checkpoint.end_page, url, error=reason, removed=True, reason="removed")
                        yield ProgressUpdate(
                            phase="fetch", discovered=len(pages), fetched=fetched, ingested=chunks_new,
                            skipped=chunks_skipped, failed=failed, excluded=excluded, removed=removed,
                            current_url=url,
                            message=f"[{i + 1}/{len(pages)}] removed from the library: the site no longer has it",
                            started_at=started,
                        )
                        continue
                    excluded += 1
                    await call(checkpoint.end_page, url, error=reason, excluded=True, reason=page_reason)
                    yield ProgressUpdate(
                        phase="fetch", discovered=len(pages), fetched=fetched, ingested=chunks_new,
                        skipped=chunks_skipped, failed=failed, excluded=excluded, removed=removed,
                        current_url=url,
                        message=f"[{i + 1}/{len(pages)}] excluded: {reason}",
                        started_at=started,
                    )
                    continue
                if text is None or status == "error":
                    failed += 1
                    refused = await _record_failed_page(checkpoint, result, url, reason, streak)
                    yield ProgressUpdate(
                        phase="fetch",
                        discovered=len(pages), fetched=fetched, ingested=chunks_new,
                        skipped=chunks_skipped, failed=failed, excluded=excluded, removed=removed,
                        current_url=url,
                        message=f"[{i + 1}/{len(pages)}] failed: {reason or 'no content'}",
                        errors=list(result.errors[-5:]),
                        started_at=started,
                    )
                    if refused is not None:
                        break
                    continue
                # The page is stored under where the fetch landed: two links
                # that redirect to one page index it once (KB-E14).
                seen, identity, digest, first = _seen_in_this_crawl(url, text, stored_as, texts)
                held = await _held_elsewhere(checkpoint, result, index, library_id, url, (seen, identity, first),
                                             stored_as, streak, generation)
                if held == "failed":
                    failed += 1
                    continue
                if held != "store":  # settled: a page this crawl stored, or a duplicate
                    fetched += held == "unchanged"
                    result.pages_fetched += held == "unchanged"
                    excluded += held == "duplicate"
                    continue
                new, unchanged_chunks, n_chunks = await call(
                    _store_page, index, library_id, identity, text, generation=generation
                )
                stored_as.add(identity)
                texts[digest or _text_digest(text)] = identity
                await call(_note_checked, store, library_id, identity)
                chunks_new += new
                chunks_skipped += unchanged_chunks
                # Unchanged means the page's stored chunks equal the fetched
                # ones; a page that could not be stored raises below and is
                # failed, never counted here (KB-E02).
                unchanged = _page_unchanged(n_chunks, new, unchanged_chunks)
                pages_unchanged += int(unchanged)
                streak.stored()  # a stored page, the site's recovery confirmed
                if await _obsolete_taken_out(checkpoint, result, index, library_id, url,
                                             _obsolete_addresses("new", url, identity, None, stored_as), streak,
                                             keeper=identity, generation=generation) == "failed":
                    failed += 1
                    continue
                fetched += 1
                result.pages_fetched += 1
                await call(checkpoint.end_page, url, new=new, skipped=unchanged_chunks, unchanged=unchanged,
                           digest=digest or _text_digest(text), stored_as=identity, streak=streak.counts)
            except _ContinuationPaused:
                def release(row):
                    page = next(p for p in row['pages'] if p['url'] == url)
                    page.update(status="pending", receipt=None)
                await call(checkpoint.update, release)
                raise
            except KnowledgeLibraryGone:
                failed += 1
                result.failed_urls.append(url)
                await call(checkpoint.end_page, url, error="The library was deleted.", reason="library_gone")
                stopped = "the library was deleted; the crawl stopped"
                break
            except KnowledgeStorageFull as exc:
                failed += 1
                result.failed_urls.append(url)
                result.errors.append(f"{url}: {exc}")
                await call(checkpoint.end_page, url, error=str(exc), reason="storage_full")
                stopped = str(exc)
                break
            except Exception as exc:
                if _stops_the_crawl(exc):
                    raise
                failed += 1
                result.failed_urls.append(url)
                why = _not_stored_reason(exc, url)
                result.errors.append(f"{url}: not stored -- {why}")
                await call(checkpoint.end_page, url, error=f"Not stored: {why}", reason="other")

            if delay_ms:
                await asyncio.sleep(delay_ms / 1000.0)

    # Refresh counts. Absence from discovery never takes a page out: only the
    # site's own answer for the page does (page_gone).
    await call(_refresh_chunk_count, store, library_id)
    # A fetched copy whose deletion failed when its page left the library
    # goes now, without asking the site again.
    await call(_sweep_orphan_copies, store, library_id, began.timestamp())

    if feature_off:
        logger.info("[kb_ingest] crawl of %s waits: %s", library_id, feature_off)
        yield ProgressUpdate(
            phase="interrupted", interrupted_by="feature_off",
            discovered=len(pages), fetched=fetched, ingested=chunks_new,
            skipped=chunks_skipped, failed=failed, pages_unchanged=pages_unchanged, excluded=excluded,
            removed=removed, message=feature_off, errors=[feature_off],
            started_at=started,
        )
        return

    if stopped:
        yield ProgressUpdate(
            phase="error",
            discovered=len(pages), fetched=fetched, ingested=chunks_new,
            skipped=chunks_skipped, failed=failed, pages_unchanged=pages_unchanged, excluded=excluded,
            removed=removed,
            message=f"stopped: {stopped}", errors=list(result.errors) or [stopped],
            started_at=started,
        )
        return

    if refused is not None:
        # The site refused page after page: the crawl stops here, its pages
        # not reached wait for Resume (never resumed on their own).
        await call(stop_refused, checkpoint, refused, streak.counts[refused])
        message = refusal_text({"refusal": {"reason": refused, "pages": streak.counts[refused]}})
        logger.warning("[kb_ingest] crawl of %s stopped: %s", library_id, message)
        yield ProgressUpdate(
            phase="interrupted", interrupted_by="site_refusing",
            discovered=len(pages), fetched=fetched, ingested=chunks_new,
            skipped=chunks_skipped, failed=failed, pages_unchanged=pages_unchanged, excluded=excluded,
            removed=removed, message=message, errors=list(result.errors[-5:]),
            started_at=started,
        )
        return

    yield _finished_update(result, discovered=len(pages), fetched=fetched, ingested=chunks_new,
                           skipped=chunks_skipped, failed=failed, pages_unchanged=pages_unchanged,
                           excluded=excluded, removed=removed, started_at=started)


def _finished_update(result: IngestResult, **counts: Any) -> ProgressUpdate:
    """A crawl's last update, from its counts: ``done``, or ``error`` when
    nothing was fetched and something failed."""
    fetched, failed = counts["fetched"], counts["failed"]
    excluded, removed, unchanged = counts["excluded"], counts["removed"], counts["pages_unchanged"]
    # Every page kept out by a rule (or removed by the site) and none
    # failed: done, never "failed" (nothing stored is a warning,
    # ``nothing_stored``).
    done = bool(fetched or ((excluded + removed) and not failed))
    message = (
        f"{'done' if done else 'failed'}: "
        f"{fetched}/{counts['discovered']} pages, {counts['ingested']} new chunks"
        + (f", {unchanged} pages unchanged" if unchanged else "")
        + f", {failed} failed"
        + (f", {excluded} excluded by robots.txt, scope, login, removal, size or a duplicate" if excluded else "")
        + (f", {removed} removed from the library (the site no longer has them)" if removed else "")
    )
    if failed > 0 and fetched == 0 and result.errors:
        # All pages failed — append the first reason to the summary so the
        # user immediately sees *why* (bot-wall / Chromium-missing / etc.).
        message += f" — first failure: {result.errors[0]}"
    return ProgressUpdate(phase="done" if done else "error", message=message,
                          errors=list(result.errors), **counts)

# ── Helpers ─────────────────────────────────────────────────────────────────

_TITLE_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)

def _derive_title(text: str, url: str) -> str:
    """Best-effort page title from the first H1, else the URL's last segment."""
    m = _TITLE_RE.search(text[:2000])
    if m:
        return m.group(1).strip()[:200]
    path = urlparse(url).path.rstrip("/")
    return path.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").strip()[:200] or url
