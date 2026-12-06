"""The patterns the regex sweep found once it read a pattern built from constants.

Until 2026-12-06 ``tests/test_regex_sweep.py`` read a ``re`` call only when
its pattern was a string literal. The old ``errors._REDACT_SECRETS`` was a
concatenation (``"(" + _SECRET_FRAGMENTS + ")"``) and took 107 s on 100,000
letters unseen. Read as the strings they make, three more patterns grew
faster than their input:

- ``answer_receipts._FILE`` and ``_PATHISH`` (an f-string over ``_EXT``),
  which read a model's answer and a tool's result: every start inside a run
  of name characters was tried again to the run's end. A start is now the
  run's first one; a later start fails wherever the first did, so the answers
  are the old ones.
- the ``rm`` entry of ``authorize._EXEC_DENYLIST`` (a concatenation with
  ``_TOKSTART``), which reads every ``shell_exec`` command: ``\\s+`` gave the
  blanks back one at a time. ``\\s++`` gives none back, and the lazy run after
  it reads the same blanks.

Each new pattern answers as the old one on random input, finishes linearly on
the input that grew, and the old pattern's growth is the control (counted,
never timed: ``tests/_growth.py``).
"""

from __future__ import annotations

import random
import re

from kazma_core.agent import answer_receipts
from kazma_core.safety.commitment import authorize

from tests._growth import grows_faster_than_linear, stays_linear

_EXT = answer_receipts._EXT
OLD_FILE = re.compile(rf"[\w؀-ۿ][\w؀-ۿ.\-]*\.{_EXT}\b", re.I)
OLD_PATHISH = re.compile(rf"[\w؀-ۿ.:\-/\\]*[\w؀-ۿ]\.{_EXT}\b", re.I)
OLD_RM = re.compile(authorize._RM_CATASTROPHIC.pattern.replace(r"\brm\s++", r"\brm\s+", 1),
                    authorize._RM_CATASTROPHIC.flags)


def _random(pieces: list[str], longest: int, rng: random.Random) -> str:
    return "".join(rng.choice(pieces) for _ in range(rng.randint(0, longest)))


_NAME_PIECES = ["a", "Z", "4", "_", ".", "-", ":", "/", "\\", " ", "md", "pdf", "docx", "x", "ملف",
                ".md", ".pdf", ".docx", ".json", "\n", "(", "`"]


def test_the_file_patterns_answer_as_before():
    rng = random.Random(20261206)
    for _ in range(40000):
        text = _random(_NAME_PIECES, 14, rng)
        assert answer_receipts._FILE.findall(text) == OLD_FILE.findall(text), text
        assert answer_receipts._PATHISH.findall(text) == OLD_PATHISH.findall(text), text
    sentence = "I saved report.md and C:\\out\\data-2.xlsx, then sent ملف.pdf and -notes.txt."
    assert answer_receipts._FILE.findall(sentence) == ["report.md", "data-2.xlsx", "ملف.pdf", "notes.txt"]
    assert answer_receipts._PATHISH.findall(sentence) == [
        "report.md", "C:\\out\\data-2.xlsx", "ملف.pdf", "-notes.txt"]


def test_the_rm_entry_decides_as_before():
    rng = random.Random(61202026)
    pieces = ["rm", " ", "\t", "\n", "-rf", "-r", "-f", "/", "/etc", "~", ".", "..", "*", "x", ";", "|",
              "'", '"', "C:\\", "$HOME", "build/", "--no-preserve-root"]
    for _ in range(40000):
        text = _random(pieces, 10, rng)
        assert bool(authorize._RM_CATASTROPHIC.search(text)) == bool(OLD_RM.search(text)), text
    for command in ("rm -rf /", "rm\t\t-rf ~", "sudo rm -fr /etc/", "rm -rf ./"):
        assert authorize._RM_CATASTROPHIC.search(command), command
    for command in ("rm -rf build/", "rm notes.txt", "rm -f /home/user/proj/x"):
        assert not authorize._RM_CATASTROPHIC.search(command), command


_HOSTILE = [
    (answer_receipts._FILE.findall, OLD_FILE.findall, lambda n: "4" * n),
    (answer_receipts._FILE.findall, OLD_FILE.findall, lambda n: "a-" * (n // 2)),
    (answer_receipts._FILE.findall, OLD_FILE.findall, lambda n: "a." * (n // 2)),
    (answer_receipts._PATHISH.findall, OLD_PATHISH.findall, lambda n: "-" * n),
    (answer_receipts._PATHISH.findall, OLD_PATHISH.findall, lambda n: "a/" * (n // 2)),
    (authorize._RM_CATASTROPHIC.search, OLD_RM.search, lambda n: "rm" + "\t" * n),
]


def test_the_new_patterns_stay_linear_and_the_old_ones_grew():
    for new, old, make in _HOSTILE:
        assert stays_linear(new, make, 2000), make(12)
        assert grows_faster_than_linear(old, make, 200), make(12)
