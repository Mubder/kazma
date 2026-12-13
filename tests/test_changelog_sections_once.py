"""Each CHANGELOG section appears once.

2026-11-26: a merge that took both sides of CHANGELOG.md kept a section
twice. The branch had merged main, so the Spaces "whose each database
statement is, counted" entry stood on both sides of the conflict, and the
union kept both copies. A reader sees the same news twice, and the website's
release notes would too.
"""

from __future__ import annotations

import collections
import re
from pathlib import Path

import pytest

from scripts import refresh_repository as refresh

CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"


def _repeated_headings(text: str) -> list[str]:
    heads = re.findall(r"^## [^\n]*$", text.replace("\r\n", "\n"), re.M)
    return sorted(h for h, n in collections.Counter(heads).items() if n > 1)


def test_no_changelog_section_appears_twice():
    assert _repeated_headings(CHANGELOG.read_text(encoding="utf-8")) == []


def test_control_a_section_kept_twice_is_found():
    twice = (
        "# CHANGELOG\n\n## Spaces: counted (2026-11-26)\n\n- a\n\n"
        "## Adding a provider (2026-11-25)\n\n- b\n\n## Spaces: counted (2026-11-26)\n\n- a\n"
    )
    assert _repeated_headings(twice) == ["## Spaces: counted (2026-11-26)"]
    assert _repeated_headings(twice.replace("\n", "\r\n")) == ["## Spaces: counted (2026-11-26)"]


BODY = "# CHANGELOG\n\n**December 2026**\n\n## First (2026-12-10)\n\nOld details\n\n"
NAME = "changelog.d/entry.md"
ENTRY = "## Next (2026-12-11)\n\n**Developer** · One sentence.\n\nMore details.\n"


def test_pending_entries_and_history_have_unique_headings():
    pending = refresh.fragments_at("HEAD")
    result = refresh.compile_entries(CHANGELOG.read_text(encoding="utf-8"), pending)
    assert _repeated_headings(result) == []


def test_compiler_preserves_release_and_sorts_across_months():
    body = BODY.replace("**December", "## v1.2.3 (2026-12-12)\n\n- Release\n\n**December")
    fragments = {
        NAME: ENTRY,
        "changelog.d/earlier.md": ENTRY.replace("12-11", "12-01"),
        "changelog.d/another.md": ENTRY.replace("Next", "Another"),
        "changelog.d/new.md": ENTRY.replace("2026-12-11", "2027-01-01"),
    }
    actual = refresh.compile_entries(body, fragments)
    assert actual.startswith(body.split("**December")[0] + "**January 2027**\n\n")
    assert actual.count("**December 2026**") == 1
    assert [line for line in actual.splitlines() if line.startswith("## ")] == [
        "## v1.2.3 (2026-12-12)", "## Next (2027-01-01)", "## Another (2026-12-11)",
        "## Next (2026-12-11)", "## First (2026-12-10)", "## Next (2026-12-01)",
    ]
    assert refresh.compile_entries(actual, {}) == actual


@pytest.mark.parametrize("bad", [
    ENTRY.replace("12-11", "02-30"), ENTRY.replace("Developer", "Unknown"),
    ENTRY.replace("More details.", ""), ENTRY.replace("One sentence.", ""),
    ENTRY + "\n## Second\n", ENTRY + "\n**January 2027**\n",
    ENTRY.replace("Next (2026-12-11)", "First (2026-12-10)"),
])
def test_invalid_entries_are_rejected(bad):
    with pytest.raises(ValueError):
        refresh.compile_entries(BODY, {NAME: bad})


def test_repeated_pending_heading_is_rejected():
    with pytest.raises(ValueError, match="repeated"):
        refresh.compile_entries(BODY, {NAME: ENTRY, "changelog.d/other.md": ENTRY})


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setattr(refresh, "ROOT", tmp_path)
    for name, value in (("ROOT", tmp_path), ("CHANGELOG", tmp_path / "CHANGELOG.md"),
                        ("PYPROJECT", tmp_path / "pyproject.toml"), ("KAZMA_YAML", tmp_path / "kazma.yaml")):
        monkeypatch.setattr(refresh.release, name, value)
    refresh.git("init", "-q")
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "kazma.yaml").write_text("agent:\n  version: 1.0.0\n", encoding="utf-8")
    (tmp_path / NAME).parent.mkdir()

    def commit(body, entry):
        (tmp_path / "CHANGELOG.md").write_text(body, encoding="utf-8")
        if entry is None:
            (tmp_path / NAME).unlink(missing_ok=True)
        else:
            (tmp_path / NAME).write_text(entry, encoding="utf-8")
        refresh.git("add", "-A")
        refresh.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
                    "commit", "-qm", "fixture")
        return refresh.git("rev-parse", "HEAD").strip()

    return commit


def test_gate_compares_git_trees_and_requires_matching_deletions(history, capsys):
    start = history(BODY, None)
    base = history(BODY, ENTRY)
    assert refresh.main(["--check-pr", start, base]) == 0
    compiled = refresh.compile_entries(BODY, {NAME: ENTRY})
    for body, entry in ((BODY + "edit", ENTRY), (compiled, ENTRY), (BODY, None), (compiled + "edit", None)):
        assert refresh.main(["--check-pr", base, history(body, entry)]) == 1
        assert "changelog.d/<short-slug>.md" in capsys.readouterr().err
    assert refresh.main(["--check-pr", base, history(compiled, None)]) == 0


def test_gate_recognizes_actual_release_but_no_extra_edit(history):
    base = history(BODY, None)
    assert refresh.release.main(["--write", "--confirm", "CONFIRM"]) == 0
    body = refresh.release.CHANGELOG.read_text(encoding="utf-8")
    assert refresh.main(["--check-pr", base, history(body, None)]) == 0
    assert refresh.main(["--check-pr", base, history(body + "extra", None)]) == 1


def test_failed_collection_leaves_pending_entries_and_history(history, monkeypatch, tmp_path):
    history(BODY, ENTRY)
    seen = []
    monkeypatch.setattr(refresh.metrics, "main", lambda args: seen.append(args) or 1)
    assert refresh.main([]) == 1
    assert seen == [["--write", "--require-collected"]]
    assert (tmp_path / NAME).read_text(encoding="utf-8") == ENTRY
    assert (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8") == BODY
