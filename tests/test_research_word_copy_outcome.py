"""A research run asked for a Word copy says whether it made one.

A generator failure became "no copy" and the run said it was complete with
no word of the copy it was asked for. A saved path with a space in it was
read as the generator's whole message and failed the finished run after its
report was published. Now the copy's outcome is explicit: its path, or the
reason it was not made, with the Markdown report complete either way.
"""
from __future__ import annotations

import pytest

from tests._research_run import install, page, run

TOPIC = "solar panel efficiency"
TEXT = ("Solar panel efficiency measures how much sunlight a module converts into electricity; "
        "silicon panels reach about 22 percent in the field. ") * 6
PAGES = {"https://solar-a.example/a": None, "https://solar-b.example/b": None}
SYNTHESIS = "# Research synthesis\n\n## Key findings\n\nSilicon panels reach about 22 percent.\n"


def _pages():
    return {url: page(url, TEXT) for url in PAGES}


@pytest.mark.asyncio
async def test_a_failed_word_copy_is_said_and_the_report_stays(monkeypatch, tmp_path):
    async def broken(title, sections, **kwargs):
        raise RuntimeError("renderer worker crashed")

    install(monkeypatch, tmp_path, _pages(), SYNTHESIS, docx=broken)
    result, out = await run(TOPIC, export_docx=True)
    assert result.startswith("# Deep research complete"), result
    assert "**DOCX:** not made (" in result and "Export it to Word again" in result
    assert (out / "report.md").is_file()


@pytest.mark.asyncio
async def test_a_word_copy_saved_under_a_folder_with_spaces_is_kept(monkeypatch, tmp_path):
    folder = tmp_path / "Documents Export Folder"
    folder.mkdir()
    made = folder / "Research report.docx"
    made.write_bytes(b"PK\x03\x04 fixture docx")

    async def generator(title, sections, **kwargs):
        return f"DOCX generated successfully.\n  Artifact: a1\n  Saved to: {made}"

    install(monkeypatch, tmp_path, _pages(), SYNTHESIS, docx=generator)
    result, out = await run(TOPIC, export_docx=True)
    assert result.startswith("# Deep research complete"), result
    assert (out / "report.docx").read_bytes() == made.read_bytes()
    assert "**DOCX:** `" in result and "not made" not in result
    assert _word_files(out) == ["report.docx"], "no staging copy is left beside it"


def _word_files(out) -> list[str]:
    return sorted(p.name for p in out.iterdir() if "docx" in p.name.lower())


@pytest.mark.asyncio
async def test_a_word_copy_cut_short_leaves_no_file_under_its_name(monkeypatch, tmp_path):
    # The disk filled two bytes into the copy: the run said the copy was not
    # made, and a truncated report.docx stayed where the Research page lists
    # (and offers to download) a finished Word copy.
    import shutil

    made = tmp_path / "made.docx"
    made.write_bytes(b"PK\x03\x04 fixture docx")

    async def generator(title, sections, **kwargs):
        return f"DOCX generated successfully.\n  Saved to: {made}"

    def cut_short(src, dst, *args, **kwargs):
        with open(dst, "wb") as stream:
            stream.write(b"PK")
        raise OSError(28, "No space left on device")

    install(monkeypatch, tmp_path, _pages(), SYNTHESIS, docx=generator)
    monkeypatch.setattr(shutil, "copyfile", cut_short)
    result, out = await run(TOPIC, export_docx=True)
    assert result.startswith("# Deep research complete"), result
    assert "**DOCX:** not made (" in result and (out / "report.md").is_file()
    assert _word_files(out) == [], "neither the truncated copy nor its staging file is left"


def test_the_generator_s_saved_line_is_read_whatever_surrounds_it():
    from kazma_core.tools.research_pipeline import _saved_path

    assert _saved_path("DOCX generated successfully.\n  Artifact: a1\n  Saved to: C:/My Docs/a b.docx  \n") \
        == "C:/My Docs/a b.docx"
    assert _saved_path("\n" * 5000 + "no file here") is None
    assert _saved_path(None) is None


@pytest.mark.asyncio
async def test_negative_control_no_word_copy_asked_none_mentioned(monkeypatch, tmp_path):
    install(monkeypatch, tmp_path, _pages(), SYNTHESIS)
    result, out = await run(TOPIC)
    assert "DOCX" not in result and not (out / "report.docx").exists()
