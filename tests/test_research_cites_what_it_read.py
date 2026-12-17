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
    # One rule for an address on both sides: an escape of a character that
    # delimits nothing is that character (an apostrophe, a bracket, Arabic
    # written escaped or as letters), and an escape's hex has one case.
    assert page_identity("https://example.org/O%27Brien") == page_identity("https://example.org/O'Brien")
    assert (page_identity("https://en.wikipedia.org/wiki/Mercury_%28planet%29")
            == page_identity("https://en.wikipedia.org/wiki/Mercury_(planet)"))
    assert (page_identity("https://ar.example.org/wiki/%D9%83%D9%81%D8%A7%D8%A1%D8%A9")
            == page_identity("https://ar.example.org/wiki/كفاءة"))
    assert page_identity("https://example.org/a%2fb") == page_identity("https://example.org/a%2Fb")
    # The host: its DNS form, an IPv6 address in one spelling, a default port
    # written or not.
    assert page_identity("https://مثال.example/a") == page_identity("https://xn--mgbh0fb.example/a")
    assert (page_identity("https://[2001:0DB8:0:0::1]:443/study")
            == page_identity("https://[2001:db8::1]/study"))
    assert page_identity("http://example.org:80/a") == page_identity("http://example.org/a")


def test_negative_control_different_addresses_are_different_pages():
    from kazma_core.tools.research_citations import page_identity

    # No evidence makes these one document: a host, a trailing slash, an
    # escaped separator and a query each can name another page.
    assert page_identity("https://www.example.org/a") != page_identity("https://example.org/a")
    assert page_identity("https://example.org/a/") != page_identity("https://example.org/a")
    assert page_identity("https://example.org/a%2Fb") != page_identity("https://example.org/a/b")
    assert page_identity("https://example.org/a?id=1") != page_identity("https://example.org/a?id=2")
    assert page_identity("http://example.org/a") != page_identity("https://example.org/a")
    assert page_identity("https://example.org/a?x=1%26y=2") != page_identity("https://example.org/a?x=1&y=2")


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
    assert page_identity(broken) == page_identity(broken)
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
@pytest.mark.parametrize(("read", "cited", "link"), [
    ("https://solar-a.example/chapter/1", "https://solar-a.example/chapter%EF%BC%8F1", "[study]({})"),
    ("https://[2001:db8::1]:8443/study", "https://[2001:db8::1:8443]/study", "[study]({})"),
    ("https://solar-a.example/study!", "https://solar-a.example/study!", "<{}>"),
    ("https://solar-a.example/chapter/1", "https://solar-a.example/chapter/1", "[study]({})"),
    ("https://[2001:db8::1]:8443/study", "https://[2001:db8::1]:8443/study", "[study]({})"),
], ids=["fullwidth-separator", "ipv6-port", "autolink", "control-path", "control-ipv6"])
async def test_the_review_and_the_rubric_agree_on_the_page_read(monkeypatch, tmp_path, read, cited, link):
    """recheck 2, X2-X4: an unread look-alike passed both checks, and a read
    page cited as an autolink was flagged while the rubric passed it."""
    install(monkeypatch, tmp_path, {A: page(A, SOLAR, final=read), B: page(B, SOLAR.replace("22", "23"))},
            _synthesis(_STUDY + link.format(cited), [read]))
    result, out = await run(TOPIC)
    same = read == cited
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
