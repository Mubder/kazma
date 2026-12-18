"""A research report cites only pages it read, and a page counts once.

* A link the synthesis cites that no fetch returned is not a source: the
  report's Sources list is the pages read, the citation is flagged before the
  report is published, and the rubric's citation check fails. The rubric
  compared the body's links with the report's own tail, which held the
  model's list and the pipeline log, so an unread link "resolved".
* An HTTP error page (a JSON 404 returned as-is) is never a source: it is
  kept as a failed receipt and the next ranked result fills its place.
* Two results that redirect to one article are one source: the second is
  counted once, as an address that reached it, and replaced.
"""
from __future__ import annotations

import json

import pytest

from tests._research_run import counted, install, page, receipts, run
from kazma_core.tools.research_eval import _split_sources
from kazma_core.tools.research_synthesize import report_words

TOPIC = "solar panel efficiency"
SOLAR = ("Solar panel efficiency measures how much sunlight a photovoltaic module converts into "
         "electricity. Monocrystalline silicon panels reach about 22 percent efficiency in the field, "
         "while perovskite tandem cells set laboratory records above 33 percent. ") * 6
WIND = ("Wind turbine capacity factors depend on hub height and site wind speed. Offshore turbines "
        "reach capacity factors near 50 percent at the best sites. ") * 6
A, B, C = "https://solar-a.example/panels", "https://solar-b.example/cells", "https://wind-c.example/turbines"
UNREAD = "https://unread.example/elsewhere"


def _synthesis(paragraph: str, listed: list[str]) -> str:
    return (
        "# Research synthesis\n\n**Question:** solar panel efficiency\n**Sources loaded:** 2/2\n\n"
        "## Key findings\n\n" + paragraph + "\n\n## Sources\n\n" + "\n".join(f"- {u}" for u in listed) + "\n"
    )


def _report(out):
    return (out / "report.md").read_text(encoding="utf-8")


def _rubric(out):
    return json.loads((out / "rubric.json").read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_an_unread_link_never_passes_the_citation_check(monkeypatch, tmp_path):
    cited = (f"Perovskite tandem cells set laboratory efficiency records above 33 percent, "
             f"well beyond monocrystalline silicon panels ({UNREAD}).")
    install(monkeypatch, tmp_path, {A: page(A, SOLAR), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(cited, [UNREAD]))
    result, out = await run(TOPIC)
    assert not result.startswith("Error:"), result
    report = _report(out)
    _body, sources = _split_sources(report)
    assert UNREAD not in sources, "the model's own list is not the report's Sources"
    assert A in sources and B in sources, "the Sources are the pages read"
    words = report_words("en")
    assert words["unbacked"] in report and f"{UNREAD} — {words['not_read']}" in report
    assert _rubric(out)["checks"]["citations_resolve"] is False
    assert "**Citations flagged:** 1" in result


@pytest.mark.asyncio
async def test_negative_control_a_read_page_backing_its_passage_passes(monkeypatch, tmp_path):
    cited = (f"Monocrystalline silicon panels reach about 22 percent efficiency in the field, while "
             f"perovskite tandem cells set laboratory records above 33 percent ({A}).")
    install(monkeypatch, tmp_path, {A: page(A, SOLAR), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(cited, [A]))
    result, out = await run(TOPIC)
    report = _report(out)
    assert report_words("en")["unbacked"] not in report
    assert _rubric(out)["checks"]["citations_resolve"] is True
    assert "Citations flagged" not in result


def _sources(material_a: str = SOLAR):
    from kazma_core.tools.research_citations import ReadSource

    return [ReadSource(url=A, path="research/reports/run/src-01.md", material=material_a),
            ReadSource(url=C, path="research/reports/run/src-02.md", material=WIND)]


def test_a_read_page_that_does_not_hold_the_passage_is_flagged():
    from kazma_core.tools.research_citations import review_citations

    passage = (f"Medieval castle builders raised thick stone curtain walls and deep moats to defend "
               f"the keep against siege engines ({A}).")
    review = review_citations(_synthesis(passage, [A]), _sources(), words=report_words("en"))
    assert [(f.cited, f.reason) for f in review.flagged] == [(A, "not_supported")]


def test_a_cited_source_file_must_be_one_read():
    from kazma_core.tools.research_citations import review_citations

    passage = "Perovskite tandem cells set records above 33 percent (`research/reports/run/src-07.md`)."
    review = review_citations(_synthesis(passage, []), _sources(), words=report_words("en"))
    assert [(f.cited, f.reason) for f in review.flagged] == [("src-07.md", "not_read")]


ARABIC_SOLAR = ("تقيس كفاءة الألواح الشمسية مقدار ما يحوّله اللوح من ضوء الشمس إلى كهرباء، وتبلغ كفاءة "
                "ألواح السيليكون الأحادي نحو اثنين وعشرين في المئة، بينما سجّلت خلايا البيروفسكايت "
                "الترادفية أرقاماً مخبرية فوق ثلاثة وثلاثين في المئة. ") * 4


def test_arabic_passages_are_judged_by_their_words_too():
    from kazma_core.tools.research_citations import ReadSource, review_citations

    sources = [ReadSource(url=A, path="research/reports/run/src-01.md", material=ARABIC_SOLAR)]
    words = report_words("ar")
    backed = (f"سجّلت خلايا البيروفسكايت الترادفية أرقاماً مخبرية في كفاءة الألواح الشمسية تفوق "
              f"ألواح السيليكون الأحادي ({A}).")
    unbacked = f"بنى المعماريون القلاع الحجرية بأسوار سميكة وخنادق عميقة لصد الحصار عن الحصون ({A})."
    assert review_citations(_synthesis(backed, [A]), sources, words=words).flagged == []
    review = review_citations(_synthesis(unbacked, [A]), sources, words=words)
    assert [f.reason for f in review.flagged] == ["not_supported"]
    assert words["unbacked"] in review.text and words["sources"] in review.text


def test_an_arabic_passage_over_an_english_page_is_judged_only_by_the_read():
    from kazma_core.tools.research_citations import review_citations

    passage = f"تبلغ كفاءة ألواح السيليكون الأحادي نحو اثنين وعشرين في المئة في الميدان ({A})."
    review = review_citations(_synthesis(passage, [A]), _sources(), words=report_words("ar"))
    assert review.flagged == []


@pytest.mark.asyncio
async def test_an_http_error_page_is_not_a_source(monkeypatch, tmp_path):
    error = page(A, json.dumps({"error": "not found", "detail": "No such document"}), status=404,
                 quality="json")
    install(monkeypatch, tmp_path, {A: error, B: page(B, SOLAR), C: page(C, SOLAR.replace("22", "21"))},
            _synthesis("Silicon panels reach about 22 percent efficiency in the field.", []))
    result, out = await run(TOPIC)
    assert not result.startswith("Error:"), result
    assert [r["url"] for r in counted(out)] == [B, C], "the next ranked result filled the place"
    failed = next(r for r in receipts(out) if r["url"] == A)
    assert failed["ok"] is False and failed["http_status"] == 404 and failed["error_code"] == "http_error"


@pytest.mark.asyncio
async def test_an_http_error_page_never_meets_the_minimum(monkeypatch, tmp_path):
    error = page(A, json.dumps({"error": "not found"}), status=404, quality="json")
    install(monkeypatch, tmp_path, {A: error, B: page(B, SOLAR)},
            _synthesis("Silicon panels reach about 22 percent efficiency in the field.", []))
    result, _out = await run(TOPIC)
    assert result.startswith("Error: deep research aborted") and "only 1 sources acquired" in result


@pytest.mark.asyncio
async def test_the_save_refuses_an_error_page(monkeypatch, tmp_path):
    from kazma_core.tools import read_url

    error = page(A, json.dumps({"error": "not found"}), status=404, quality="json")

    async def fetch(url, **kwargs):
        return error

    monkeypatch.setattr(read_url, "fetch_result", fetch)
    monkeypatch.setattr(read_url, "_workspace_root", lambda: tmp_path)
    saved = await read_url.save_url_extract(A, path="research/a.md")
    assert not saved.ok and "HTTP 404" in saved.error
    assert not (tmp_path / "research" / "a.md").exists()


@pytest.mark.asyncio
async def test_two_redirects_to_one_article_count_once(monkeypatch, tmp_path):
    article = "https://solar-a.example/the-article"
    install(monkeypatch, tmp_path, {
        A: page(A, SOLAR, final=article),
        "https://solar-mirror.example/go": page("https://solar-mirror.example/go", SOLAR, final=article),
        C: page(C, SOLAR.replace("22", "21")),
    }, _synthesis("Silicon panels reach about 22 percent efficiency in the field.", []))
    result, out = await run(TOPIC)
    assert not result.startswith("Error:"), result
    pages_read = [r.get("final_url") or r["url"] for r in counted(out)]
    assert len(pages_read) == len(set(pages_read)) == 2, pages_read
    duplicate = next(r for r in receipts(out) if r.get("duplicate_of"))
    assert duplicate["url"] == "https://solar-mirror.example/go"
    _body, sources = _split_sources(_report(out))
    assert article in sources and "https://solar-mirror.example/go" in sources, "the alias is named with its page"


def test_page_identity_names_one_page_for_its_spellings():
    from kazma_core.tools.research_citations import page_identity

    assert page_identity("HTTPS://Example.org/a") == page_identity("https://example.org/a")
    assert page_identity("https://example.org/a#part") == page_identity("https://example.org/a")
    assert page_identity("https://example.org:443/a") == page_identity("https://example.org/a")
    assert page_identity("https://example.org") == page_identity("https://example.org/")
    # RFC 3986 section 6.2.2: an escape's hex has one case, and the escape
    # of an unreserved character is that character.
    assert page_identity("https://example.org/a%2fb") == page_identity("https://example.org/a%2Fb")
    assert page_identity("https://example.org/%7Euser%2Dx") == page_identity("https://example.org/~user-x")
    assert page_identity("https://example.org/a?q=%41%5f") == page_identity("https://example.org/a?q=A_")
    # A character beyond ASCII is its UTF-8 escapes (RFC 3987): Arabic
    # written as letters or escaped, in either hex case, is one request.
    assert (page_identity("https://ar.example.org/wiki/%D9%83%D9%81%D8%A7%D8%A1%D8%A9")
            == page_identity("https://ar.example.org/wiki/كفاءة")
            == page_identity("https://ar.example.org/wiki/%d9%83%d9%81%d8%a7%d8%a1%d8%a9"))
    # The host: its DNS form (UTS #46 non-transitional), an IPv6 address in
    # one spelling, a default port written or not.
    assert page_identity("https://مثال.example/a") == page_identity("https://xn--mgbh0fb.example/a")
    assert (page_identity("https://FAß.example/p") == page_identity("https://faß.example/p")
            == page_identity("https://xn--fa-hia.example/p"))
    assert (page_identity("https://[2001:0DB8:0:0::1]:443/study")
            == page_identity("https://[2001:db8::1]/study"))
    assert page_identity("http://example.org:80/a") == page_identity("http://example.org/a")


@pytest.mark.parametrize(("one", "other"), [
    # No evidence makes these one document: a host, a trailing slash, an
    # escaped separator and a query each can name another page.
    ("https://www.example.org/a", "https://example.org/a"),
    ("https://example.org/a/", "https://example.org/a"),
    ("https://example.org/a%2Fb", "https://example.org/a/b"),
    ("https://example.org/a?id=1", "https://example.org/a?id=2"),
    ("http://example.org/a", "https://example.org/a"),
    ("https://example.org/a?x=1%26y=2", "https://example.org/a?x=1&y=2"),
    # A reserved character's escape is not the character (RFC 3986
    # section 6.2.2.2): a server may route them apart (recheck 3, Y1).
    ("https://solar-a.example/item%28one%29", "https://solar-a.example/item(one)"),
    ("https://example.org/O%27Brien", "https://example.org/O'Brien"),
    ("https://en.wikipedia.org/wiki/Mercury_%28planet%29", "https://en.wikipedia.org/wiki/Mercury_(planet)"),
    # Dot-segments are left as written, and an escaped dot never makes one.
    ("https://example.org/a/./b", "https://example.org/a/b"),
    ("https://example.org/a/%2E%2E/b", "https://example.org/a/../b"),
    # An empty query is still a query; credentials make another request.
    ("https://example.org/a?", "https://example.org/a"),
    ("https://reader@example.org/a", "https://example.org/a"),
    # UTS #46 non-transitional keeps ß, final sigma and the joiners: the
    # IDNA 2003 codec folded faß into fass (recheck 3, R1/N11).
    ("https://faß.example/p", "https://fass.example/p"),
    ("https://faς.example/p", "https://faσ.example/p"),
    ("https://a\u200db.example/p", "https://ab.example/p"),
    ("https://a\u200cb.example/p", "https://ab.example/p"),
], ids=["www", "slash", "escaped-separator", "query", "scheme", "escaped-ampersand", "escaped-parenthesis",
        "escaped-apostrophe", "wikipedia-parenthesis", "dot-segment", "escaped-dot-segment", "empty-query",
        "userinfo", "sharp-s", "final-sigma", "zwj", "zwnj"])
def test_negative_control_different_addresses_are_different_pages(one, other):
    from kazma_core.tools.research_citations import page_identity

    assert page_identity(one) != page_identity(other)


# ── the rule as a property ────────────────────────────────────────────────
#
# Seeded draws, the property asserted on every one: two addresses whose
# path or query differ in a reserved character, or in an escape of anything
# but an unreserved character, are never one page; the spellings RFC 3986
# calls one request always are.

_UNRESERVED_TEXT = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_~"
_RESERVED = ":/?#[]@!$&'()*+,;="
_PROPERTY_DRAWS = 400


def _escape(char: str, rng) -> str:
    """*char*'s UTF-8 escapes, each in a random hex case."""
    out = []
    for byte in char.encode("utf-8"):
        hexed = f"{byte:02X}"
        out.append("%" + (hexed.lower() if rng.random() < 0.5 else hexed))
    return "".join(out)


def _word(rng, size: int = 6) -> str:
    return "".join(rng.choice(_UNRESERVED_TEXT) for _ in range(rng.randint(1, size)))


def _address(rng, middle: str) -> tuple[str, str]:
    """An address with *middle* inside its path or its query, as the
    (prefix, suffix) around it."""
    prefix = f"https://site-{rng.randint(1, 9)}.example/{_word(rng)}/{_word(rng)}"
    if rng.random() < 0.5:
        return prefix, f"{_word(rng)}"  # in the path
    return f"{prefix}?{_word(rng)}=", _word(rng)  # in the query


def test_a_reserved_character_or_an_escape_never_merges_two_addresses():
    import random

    from kazma_core.tools.research_citations import page_identity

    rng = random.Random(20261217)
    for draw in range(_PROPERTY_DRAWS):
        before, after = _address(rng, "")
        kind = draw % 4
        if kind == 0:  # a reserved character, written or escaped
            reserved = rng.choice(_RESERVED)
            one, other = reserved, _escape(reserved, rng)
        elif kind == 1:  # two different reserved characters
            one, other = rng.sample(_RESERVED, 2)
        elif kind == 2:  # an escape of anything but an unreserved character, and another one
            first, second = rng.sample([c for c in map(chr, range(0x21, 0x7F)) if c not in _UNRESERVED_TEXT
                                        and c != "."] + ["’", "／", "ﬁ", "ك"], 2)
            one, other = _escape(first, rng), _escape(second, rng)
        else:  # an escaped dot in a path, and a dot
            before, after = f"https://site.example/{_word(rng)}/", f"/{_word(rng)}"
            dots = rng.choice([".", ".."])
            one, other = dots, "".join(_escape(".", rng) if rng.random() < 0.5 else "." for _ in dots)
            if other == dots:
                other = _escape(".", rng) + dots[1:]
        assert one != other
        left, right = before + one + after, before + other + after
        assert page_identity(left) != page_identity(right), (draw, left, right)


def test_negative_control_the_spellings_of_one_request_always_merge():
    import random

    from kazma_core.tools.research_citations import page_identity

    rng = random.Random(20261218)
    for draw in range(_PROPERTY_DRAWS):
        before, after = _address(rng, "")
        text = _word(rng, 10) + rng.choice(["", "ك", "é", "’", "／"]) + _word(rng, 4)
        # Escape any unreserved character and every character beyond ASCII,
        # each escape in a random hex case; the written form is the control.
        spelled = "".join(_escape(c, rng) if (not c.isascii() or rng.random() < 0.4) else c for c in text)
        written = before + text + after
        other = before + spelled + after
        if rng.random() < 0.5:  # and the scheme and host in another case, the default port written
            other = other.replace("https://site-", "HTTPS://SITE-", 1).replace(".example/", ".EXAMPLE:443/", 1)
        assert page_identity(written) == page_identity(other), (draw, written, other)


@pytest.mark.parametrize(("read", "cited"), [
    # A separator's look-alike, escaped or written, never becomes the
    # separator: /chapter／1 is another address (recheck 2, X2).
    ("https://solar-a.example/chapter/1", "https://solar-a.example/chapter%EF%BC%8F1"),
    ("https://solar-a.example/chapter/1", "https://solar-a.example/chapter／1"),
    ("https://solar-a.example/a?x=1&y=2", "https://solar-a.example/a?x=1＆y=2"),
    # A compatibility form names another address: no NFKC on a path.
    ("https://solar-a.example/fi", "https://solar-a.example/ﬁ"),
    # A curled apostrophe is another character in the request.
    ("https://example.org/O'Brien", "https://example.org/O’Brien"),
    # An IPv6 address with a port is not another address's last group (X3).
    ("https://[2001:db8::1]:8443/study", "https://[2001:db8::1:8443]/study"),
    ("https://[2001:db8::1]:8443/study", "https://[2001:db8::1]/study"),
])
def test_an_address_that_only_looks_like_the_page_read_is_another_page(read, cited):
    from kazma_core.tools.research_citations import page_identity

    assert page_identity(cited) != page_identity(read)


def test_an_address_that_cannot_be_parsed_is_only_itself():
    from kazma_core.tools.research_citations import page_identity

    broken = "https://example.org／chapter/1"  # its host would hold a separator
    first, again = page_identity(broken), page_identity(broken)
    assert first == again  # the same unparsed text is one identity, however often it is read
    assert page_identity(broken) != page_identity("https://example.org/chapter/1")
    assert page_identity("https://example.org:99999/a") != page_identity("https://example.org/a")


@pytest.mark.asyncio
async def test_a_cited_spelling_of_another_address_is_not_the_page_read(monkeypatch, tmp_path):
    # The run read /panels; the report cites /panels/, an address no fetch
    # returned. It "resolved" because both sides lost the slash and "www".
    install(monkeypatch, tmp_path, {A: page(A, SOLAR), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(f"Solar panel efficiency ({A}/).", [A + "/"]))
    result, out = await run(TOPIC)
    assert "**Citations flagged:** 1" in result, result
    assert f"{A}/ — {report_words('en')['not_read']}" in _report(out)
    assert _rubric(out)["checks"]["citations_resolve"] is False


@pytest.mark.asyncio
async def test_two_different_final_addresses_are_two_sources(monkeypatch, tmp_path):
    # Reached independently, /study and /study/ served different figures:
    # neither redirect evidence nor identity makes them one document.
    study = "https://journal.example/study"
    install(monkeypatch, tmp_path, {
        A: page(A, SOLAR, final=study),
        B: page(B, SOLAR.replace("22", "28"), final=study + "/"),
    }, _synthesis("Silicon panels reach about 22 percent efficiency in the field.", []))
    result, out = await run(TOPIC)
    assert not result.startswith("Error:"), result
    assert sorted(r["read_url"] for r in counted(out)) == [study, study + "/"]
    assert not any(r.get("duplicate_of") for r in receipts(out))


@pytest.mark.asyncio
@pytest.mark.parametrize("cited", [
    "([the study]({url})).",                 # a Markdown link
    "(see {url}).",                           # a bare address in prose
    "(see <{url}>).",                         # an autolink
    "«{url}»، كما في الدراسة.",               # Arabic quotation marks and comma
])
async def test_a_read_page_with_an_apostrophe_is_the_page_read(monkeypatch, tmp_path, cited):
    real = "https://solar-a.example/O'Brien"
    text = "Solar panel efficiency " + cited.format(url=real)
    install(monkeypatch, tmp_path, {A: page(A, SOLAR, final=real), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(text, [real]))
    result, out = await run(TOPIC)
    assert "Citations flagged" not in result, _report(out)
    assert _rubric(out)["checks"]["citations_resolve"] is True


@pytest.mark.asyncio
async def test_an_arabic_address_cited_as_letters_is_the_escaped_page_read(monkeypatch, tmp_path):
    read = "https://ar.solar.example/wiki/%D9%83%D9%81%D8%A7%D8%A1%D8%A9"
    passage = "تبلغ كفاءة ألواح السيليكون نحو اثنين وعشرين في المئة (https://ar.solar.example/wiki/كفاءة)."
    install(monkeypatch, tmp_path, {A: page(A, SOLAR, final=read), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(passage, []))
    result, out = await run(TOPIC)
    assert "Citations flagged" not in result, _report(out)


_STUDY = "Solar panel efficiency in recent field studies has reached about 22 percent "


@pytest.mark.asyncio
@pytest.mark.parametrize(("read", "cited", "link", "same"), [
    ("https://solar-a.example/chapter/1", "https://solar-a.example/chapter%EF%BC%8F1", "[study]({})", False),
    ("https://[2001:db8::1]:8443/study", "https://[2001:db8::1:8443]/study", "[study]({})", False),
    ("https://solar-a.example/study!", "https://solar-a.example/study!", "<{}>", True),
    # recheck 3: faß.example was read and fass.example cited (R1/N11); an
    # escaped parenthesis read and the parenthesis cited (Y1).
    ("https://faß.example/p", "https://fass.example/p", "<{}>", False),
    ("https://solar-a.example/item%28one%29", "https://solar-a.example/item(one)", "<{}>", False),
    ("https://solar-a.example/chapter/1", "https://solar-a.example/chapter/1", "[study]({})", True),
    ("https://[2001:db8::1]:8443/study", "https://[2001:db8::1]:8443/study", "[study]({})", True),
    ("https://faß.example/p", "https://xn--fa-hia.example/p", "<{}>", True),
    ("https://solar-a.example/item%7Eone", "https://solar-a.example/item~one", "<{}>", True),
], ids=["fullwidth-separator", "ipv6-port", "autolink", "sharp-s-host", "escaped-parenthesis",
        "control-path", "control-ipv6", "control-sharp-s-dns-form", "control-unreserved-escape"])
async def test_the_review_and_the_rubric_agree_on_the_page_read(monkeypatch, tmp_path, read, cited, link, same):
    """recheck 2, X2-X4: an unread look-alike passed both checks, and a read
    page cited as an autolink was flagged while the rubric passed it."""
    install(monkeypatch, tmp_path, {A: page(A, SOLAR, final=read), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(_STUDY + link.format(cited), [read]))
    result, out = await run(TOPIC)
    assert ("Citations flagged" in result) is not same, _report(out)
    assert _rubric(out)["checks"]["citations_resolve"] is same


@pytest.mark.asyncio
async def test_another_name_with_an_apostrophe_is_not_the_page_read(monkeypatch, tmp_path):
    real = "https://solar-a.example/O'Brien"
    other = "https://solar-a.example/O'Neill"
    install(monkeypatch, tmp_path, {A: page(A, SOLAR, final=real), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(f"Solar panel efficiency ([study]({other})).", [other]))
    result, out = await run(TOPIC)
    assert "**Citations flagged:** 1" in result
    assert f"{other} — {report_words('en')['not_read']}" in _report(out)
