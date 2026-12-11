"""A person's own space reads "My Space" on every page (2026-12).

The admin's People page makes a person's personal space named after them
(``people.create_person``). On live (11 Dec) a member's header read their own
name where the owner's read "My Space": the page showed a space's name first
and fell back to the page's word only for a space with no name
(``space.name || (space.personal ? word : id)``). The person's own space now
goes through one rule, ``space_scope.js`` ``spaceLabel`` (``kazmaSpace.label``
on a page); the behaviour is in ``tests/js/test_space_scope.js`` (English and
Arabic).

This gate reads every page script and template for the old shape: a space's
name shown before the question whether the space is the person's own. A
template that shows "This space's data" name must ask ``spaceData.personal``.

Negative control: the header script as it was before the fix is caught.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "kazma-ui" / "kazma_ui" / "static" / "js"
TEMPLATES = ROOT / "kazma-ui" / "kazma_ui" / "templates"

#: ``x.name || (x.personal ? ...`` / ``x.name || kazmaT("spaces.personal"`` --
#: a name before the own-space question.
_NAME_FIRST = re.compile(
    r"\b(?P<obj>[A-Za-z_$][\w$]*)\.name\s*\|\|\s*\(?\s*(?:(?P=obj)\.personal\b|kazmaT\(\s*['\"]spaces\.personal)")
#: A template showing this space's name with no personal question near it.
_SPACE_DATA_NAME = re.compile(r'x-text="spaceData\.name"')


def _git_listed(folder: Path, suffix: str) -> list[Path]:
    out = subprocess.run(["git", "ls-files", "--", str(folder.relative_to(ROOT)).replace("\\", "/")],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [ROOT / line for line in out.splitlines() if line.endswith(suffix)]


def name_first_sites(text: str) -> list[str]:
    """The places in *text* that show a space's name before asking whether
    it is the person's own space."""
    found = [m.group(0) for m in _NAME_FIRST.finditer(text)]
    for m in _SPACE_DATA_NAME.finditer(text):
        window = text[max(0, m.start() - 200):m.end() + 40]
        if "spaceData.personal" not in window:
            found.append(m.group(0))
    return found


def test_no_page_shows_a_space_name_before_the_own_space_rule() -> None:
    files = _git_listed(STATIC, ".js") + _git_listed(TEMPLATES, ".html")
    assert len(files) > 50, "the page sources were not found"
    offenders = {
        str(path.relative_to(ROOT)): sites
        for path in files
        if (sites := name_first_sites(path.read_text(encoding="utf-8")))
    }
    assert offenders == {}, offenders


def test_the_rule_is_the_one_in_space_scope() -> None:
    source = (STATIC / "space_scope.js").read_text(encoding="utf-8")
    assert "function spaceLabel(space, personalWord)" in source
    assert source.count("spaceLabel(") >= 4  # the rule, the switcher, the header, kazmaSpace.label


def test_control_the_header_of_before_is_caught() -> None:
    before = (
        "option.textContent = space.name || (space.personal ? personal : space.id);\n"
        "name.textContent = current.name || (current.personal ? label : current.id);\n"
        'const name = (target.name || kazmaT("spaces.personal", "My Space")).toString();\n'
        '<bdi translate="no" x-text="spaceData.name"></bdi>\n'
    )
    assert len(name_first_sites(before)) == 4, name_first_sites(before)
