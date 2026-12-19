"""A digest and a synthesis read across every source, and say what they left.

A long saved page has more chunks than its digest's cap holds. The digest
walked them from the front, stopped at the cap a few dozen chunks in, and
still said every chunk was processed: a correction near the page's end
never reached the report. The synthesis then packed sources from the front,
so the last sources (and the run's own claims after them) were left out
without a word.
"""
from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

SENTENCE = "Solar cells convert light into electricity through the photovoltaic effect in doped silicon layers. "
MARKER = "Correction: the measured module efficiency was thirty one percent, not twenty two."


def _long_page(tmp_path):
    start = 249 * 4000  # the last of 250 default chunks
    prefix = (SENTENCE * (start // len(SENTENCE) + 1))[: start - 2] + ". "
    body = prefix + MARKER + " " + (SENTENCE * 40)[: 1_000_000 - start - len(MARKER) - 1]
    assert len(body) == 1_000_000
    path = tmp_path / "research" / "long.md"
    path.parent.mkdir(parents=True)
    path.write_text(body, encoding="utf-8")
    return "research/long.md"


@pytest.mark.asyncio
async def test_the_digest_reaches_the_last_chunk_and_says_what_it_read(monkeypatch, tmp_path):
    from kazma_core.tools import read_url

    monkeypatch.setattr(read_url, "_workspace_root", lambda: tmp_path)
    digest = await read_url.digest_research_file(_long_page(tmp_path))
    assert "chunks processed: 250 " not in digest and "chunks processed: 250 of" not in digest
    assert "of 250, spread across the whole file" in digest
    assert "- **[0]**" in digest and "- **[249]**" in digest
    assert "Correction: the measured module efficiency" in digest


@pytest.mark.asyncio
async def test_negative_control_a_short_page_is_read_whole(monkeypatch, tmp_path):
    from kazma_core.tools import read_url

    monkeypatch.setattr(read_url, "_workspace_root", lambda: tmp_path)
    path = tmp_path / "research" / "short.md"
    path.parent.mkdir(parents=True)
    path.write_text(SENTENCE * 100, encoding="utf-8")
    digest = await read_url.digest_research_file("research/short.md")
    assert "chunks processed: 3 of 3 ·" in digest and "spread across" not in digest


@pytest.mark.asyncio
@pytest.mark.parametrize("cap", ["1000", "1400"])
async def test_a_small_digest_reads_the_first_and_last_chunk(monkeypatch, tmp_path, cap):
    # Two chunks under the smallest cap allowed: the room was worked out for
    # one block, so the digest read chunk 0 and said it was "spread across
    # the whole file (0)", the correction in chunk 1 never read.
    from kazma_core.tools import read_url

    monkeypatch.setattr(read_url, "_workspace_root", lambda: tmp_path)
    monkeypatch.setenv("KAZMA_RESEARCH_DIGEST_MAX", cap)
    source = tmp_path / "research" / "two.md"
    source.parent.mkdir(parents=True)
    source.write_text("a" * 3998 + ". " + MARKER + " " + SENTENCE * 15, encoding="utf-8")
    digest = await read_url.digest_research_file("research/two.md")
    assert "- **[0]**" in digest and "- **[1]**" in digest, digest
    assert "Correction: the measured module" in digest
    assert "chunks processed: 2 of 2 ·" in digest and "spread across" not in digest


@pytest.mark.asyncio
async def test_a_digest_stopped_by_its_cap_names_what_it_read(monkeypatch, tmp_path):
    # However the visit ends, the header says the chunks really read, and
    # "spread across the whole file" only when the first and last are among them.
    from kazma_core.tools import read_url

    monkeypatch.setattr(read_url, "_workspace_root", lambda: tmp_path)
    # Every chunk planned from the front: the output cap ends the visit.
    monkeypatch.setattr(read_url, "_spread_chunks", lambda n, room: list(range(n)))
    monkeypatch.setenv("KAZMA_RESEARCH_DIGEST_MAX", "1000")
    digest = await read_url.digest_research_file(_long_page(tmp_path))
    read = [int(n) for n in re.findall(r"- \*\*\[(\d+)\]\*\*", digest)]
    assert read and read[-1] < 249 and f"chunks processed: {len(read)} of 250" in digest
    assert "spread across the whole file" not in digest, digest[:400]
    assert f"chunks processed: {len(read)} of 250 (0-{read[-1]})" in digest


@pytest.mark.asyncio
async def test_negative_control_a_spread_that_reaches_the_end_says_so(monkeypatch, tmp_path):
    from kazma_core.tools import read_url

    monkeypatch.setattr(read_url, "_workspace_root", lambda: tmp_path)
    monkeypatch.setenv("KAZMA_RESEARCH_DIGEST_MAX", "1000")
    digest = await read_url.digest_research_file(_long_page(tmp_path))
    read = [int(n) for n in re.findall(r"- \*\*\[(\d+)\]\*\*", digest)]
    assert (read[0], read[-1]) == (0, 249) and "spread across the whole file" in digest


def test_every_source_gets_room_in_the_synthesis(monkeypatch, tmp_path):
    from kazma_core.agent import resilient_chat as rc
    from kazma_core.tools import research_synthesize

    seen: dict[str, str] = {}

    async def fake(client, **kwargs):
        seen["user"] = kwargs["messages"][1]["content"]
        return SimpleNamespace(content="## Key findings\nText.")

    monkeypatch.setattr(rc, "resilient_chat", fake)
    monkeypatch.setattr("kazma_core.web_acquire.research_llm.resolved_route", lambda: (object(), "m", None))
    paths = []
    for number in range(1, 9):
        page = tmp_path / f"digest-src-{number:02d}.md"
        page.write_text(f"SOURCE{number}-START " + "evidence words " * 900 + f" SOURCE{number}-END",
                        encoding="utf-8")
        paths.append(str(page))
    claims = tmp_path / "claims-0.md"
    claims.write_text("CLAIMS-START " + "claim text " * 200, encoding="utf-8")
    monkeypatch.setattr(research_synthesize, "_resolve_under_workspace",
                        lambda p: next(x for x in [*map(type(tmp_path), paths), claims] if str(x) == p))
    report = asyncio.run(research_synthesize.synthesize_from_digests(
        [*paths, str(claims)], question="solar panels", source_count=8))
    assert not report.startswith("Error:"), report
    for number in range(1, 9):
        assert f"SOURCE{number}-START" in seen["user"], f"source {number} reached the model"
    assert "CLAIMS-START" in seen["user"], "the run's own claims reached the model"
    assert "shortened:" in seen["user"]
    assert "**Sources shortened to fit:** 8/8" in report and "**Sources loaded:** 8/8" in report
