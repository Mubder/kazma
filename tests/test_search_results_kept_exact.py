"""A search result's address reaches the fetch exactly, and an empty search
is recorded as empty with its reason.

A results page names each result on a ``**URL:**`` line: that address is the
result, and ranking must not trim it like punctuation in prose (a Wikipedia
article ending in ``_(planet)`` was fetched as ``_(planet``). A search that
found nothing says why, instead of reading as a successful search with no
results.
"""
from __future__ import annotations

import pytest

from kazma_core.web_acquire.rank import rank_by_coverage, rank_urls
from kazma_core.web_acquire.serp import _trim_prose_url, extract_urls_from_search

PLANET = "https://en.wikipedia.org/wiki/Mercury_(planet)"
NESTED = "https://example.org/a_(b_(c))"


def _results_page(*urls: str) -> str:
    lines = ["# Search results for: mercury planet", "_Source: searxng_", ""]
    for i, url in enumerate(urls, 1):
        lines += [f"## {i}. Mercury", f"**URL:** {url}", "The smallest planet.", ""]
    return "\n".join(lines)


def test_a_result_address_ending_in_a_parenthesis_is_kept_whole():
    assert extract_urls_from_search(_results_page(PLANET, NESTED)) == [PLANET, NESTED]


def test_ranking_keeps_each_result_address_exactly():
    ranked = rank_by_coverage({"mercury planet": [PLANET]})
    assert [r.url for r in ranked] == [PLANET]
    assert [r.url for r in rank_urls([PLANET, NESTED], "mercury planet")] == [PLANET, NESTED]


@pytest.mark.parametrize(("prose", "url"), [
    (f"See {PLANET}.", PLANET),
    (f"(see {PLANET})", PLANET),
    ("(see https://example.org/page)", "https://example.org/page"),
    ("Read https://example.org/page, then stop.", "https://example.org/page"),
    ("اقرأ https://example.org/page، ثم توقف.", "https://example.org/page"),
    ("هل قرأت https://en.wikipedia.org/wiki/Mercury_(planet)؟", PLANET),
])
def test_prose_punctuation_is_trimmed_but_balanced_brackets_stay(prose, url):
    import re

    found = re.search(r"https?://\S+", prose).group(0)
    assert _trim_prose_url(found) == url


def test_negative_control_the_old_trim_cut_the_closing_parenthesis():
    assert PLANET.rstrip(".,;:)") != PLANET


@pytest.mark.parametrize(("text", "urls"), [
    (f"For a primer see {PLANET}.", [PLANET]),
    (f"Nested: {NESTED}, and more.", [NESTED]),
    (f"(see {PLANET})", [PLANET]),
    ("Read https://example.org/O'Brien, then stop.", ["https://example.org/O'Brien"]),
    ("انظر https://ar.example.org/wiki/Mercury_(planet)، ثم توقف.", ["https://ar.example.org/wiki/Mercury_(planet)"]),
    (f"«{PLANET}»؟", [PLANET]),
    (f"[Mercury]({PLANET}) and [Venus](https://en.wikipedia.org/wiki/Venus).",
     [PLANET, "https://en.wikipedia.org/wiki/Venus"]),
])
def test_plain_text_results_keep_their_exact_addresses(text, urls):
    # Markdown with no **URL:** lines is read for any address: the fallback
    # stopped at the first ")", so Mercury_(planet) was fetched as
    # Mercury_(planet, before the trim could keep it.
    assert extract_urls_from_search(text) == urls


def test_negative_control_prose_punctuation_is_still_not_part_of_an_address():
    assert extract_urls_from_search("Read https://example.org/page, then (https://example.org/b).") == [
        "https://example.org/page", "https://example.org/b"]


@pytest.mark.parametrize(("text", "url"), [
    ("A study <https://solar-a.example/study!> found it.", "https://solar-a.example/study!"),
    ("(<https://solar-a.example/notes.>).", "https://solar-a.example/notes."),
    (f"See <{PLANET}>, then stop.", PLANET),
    ("انظر <https://ar.example.org/wiki/دراسة؟>، ثم توقف.", "https://ar.example.org/wiki/دراسة؟"),
    ("[the study](<https://solar-a.example/study!>)", "https://solar-a.example/study!"),
])
def test_an_autolink_is_read_whole(text, url):
    """An address in angle brackets (a Markdown autolink) ends at its ``>``:
    what it holds is the address, its last mark included. The prose reader
    took the ``!`` of ``/study!`` for the end of a sentence (recheck 2, X4)."""
    from kazma_core.web_acquire.serp import urls_in_prose

    assert urls_in_prose(text) == [url]


def test_negative_control_the_same_address_bare_in_prose_loses_its_mark():
    from kazma_core.web_acquire.serp import urls_in_prose

    assert urls_in_prose("A study https://solar-a.example/study! found it.") == ["https://solar-a.example/study"]


def _empty_page(query: str) -> str:
    from kazma_core.tools.web_search import _format_empty

    return _format_empty(query, ["searxng:empty", "duckduckgo:rate_limited"])


@pytest.mark.asyncio
async def test_an_empty_search_is_recorded_empty_with_its_reason(monkeypatch):
    from kazma_core.tools import web_search
    from kazma_core.web_acquire import serp

    async def nothing(query, max_results=8):
        return _empty_page(query)

    monkeypatch.setattr(web_search, "web_search", nothing)
    result = await serp.search("solar panel efficiency")
    assert result.urls == []
    assert result.ok is False
    assert "searxng:empty" in (result.error or "") and "duckduckgo:rate_limited" in result.error


@pytest.mark.asyncio
async def test_a_search_with_results_is_still_ok(monkeypatch):
    from kazma_core.tools import web_search
    from kazma_core.web_acquire import serp

    async def found(query, max_results=8):
        return _results_page(PLANET)

    monkeypatch.setattr(web_search, "web_search", found)
    result = await serp.search("mercury planet")
    assert result.ok is True and result.urls == [PLANET] and result.error is None


def test_negative_control_the_old_empty_test_missed_this_page():
    # The old rule looked for "no results"; the page says "No web results".
    assert "no results" not in _empty_page("x").lower()
