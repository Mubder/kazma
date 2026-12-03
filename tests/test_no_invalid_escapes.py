"""Every Python file compiles with no SyntaxWarning (an invalid escape such as
``"\\s"`` in a plain string).

Python 3.12 warns about an invalid escape, and a later Python makes it an
error, so a module with one would stop importing. Found in
``memory/mention_match.py`` (a docstring quoting a pattern, 3 Dec 2026): the
only one in the repository then. The files are read from git (AGENTS.md: a
gate reads git-listed files).
"""

from __future__ import annotations

import subprocess
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _python_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z", "*.py"], cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8")
    return [ROOT / name for name in out.split("\0") if name]


def _warnings_of(source: str, name: str) -> list[str]:
    """The SyntaxWarnings (and errors) compiling *source* raises."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", SyntaxWarning)
        try:
            compile(source, name, "exec")
        except (SyntaxWarning, SyntaxError) as exc:
            return [f"{name}: {exc}"]
    return []


def test_every_python_file_compiles_without_a_syntax_warning() -> None:
    files = _python_files()
    assert len(files) > 1000, "git listed too few Python files: the gate would read nothing"
    found: list[str] = []
    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        found += _warnings_of(source, str(path.relative_to(ROOT)))
    assert not found, "invalid escapes (make the string raw, or double the backslash):\n" + "\n".join(found)


def test_the_gate_finds_an_invalid_escape() -> None:
    """Negative control: the old docstring of mention_match is found."""
    planted = 'def f():\n    """Read by the characters: ``\\n\\s*$``."""\n'
    assert _warnings_of(planted, "planted.py")
    assert not _warnings_of(planted.replace('"""Read', 'r"""Read'), "planted.py")
