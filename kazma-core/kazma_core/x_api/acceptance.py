"""The locked reply bar (plan section 3, 2026-12-07).

Phase 0 writes the bar. Later phases make the pipeline meet it. Nothing
here changes how a mention is drafted.
"""

from __future__ import annotations

__all__ = ["BAR", "BEHAVIORS", "INFORMATIVE_MISS_EN", "informative_miss_line"]

#: The four behaviors. Objective is not a stored card.
BEHAVIORS = ("support", "against", "objective", "informative")

#: What a held draft must do. Samples stay neutral: no country, no politics.
BAR = (
    "A Support draft stays Support when the post attacks that target, and no knowledge lookup runs.",
    "An Against draft stays Against when the post praises that target.",
    "Two different targets in one post are one composed draft, not a skip.",
    "A post that hits no card is Objective and does not take a side from an emoji.",
    "A chip that appears only in an earlier reply does not match.",
    "An Informative hit uses only the libraries selected on that card.",
    "An Informative miss is one fixed line and the drafter is not called.",
    "Auto stays behind the qualification fingerprint.",
)

#: The English miss line. Arabic is the same sentence in
#: ``informative_miss.json`` and the catalog key ``x_studio.informative_miss``.
#: The reply uses the language of the mention it answers.
INFORMATIVE_MISS_EN = "The answer is not in the selected notes."


def _miss_lines() -> dict[str, str]:
    """Both fixed lines, read once when this module loads."""
    import json
    from pathlib import Path

    table = json.loads(Path(__file__).with_name("informative_miss.json").read_text(encoding="utf-8"))
    return {"en": str(table["en"]), "ar": str(table["ar"])}


_MISS_LINES = _miss_lines()


def informative_miss_line(text: str) -> str:
    """The fixed Informative miss, in the language of *text*."""
    from kazma_core.language_lock import detect_user_language

    lang = "ar" if detect_user_language(text or "") == "ar" else "en"
    return _MISS_LINES[lang]
