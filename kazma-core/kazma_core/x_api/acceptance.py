"""The locked reply bar (plan section 3, 2026-12-07).

Phase 0 writes the bar. Later phases make the pipeline meet it. Nothing
here changes how a mention is drafted.
"""

from __future__ import annotations

__all__ = ["BAR", "BEHAVIORS", "INFORMATIVE_MISS_EN"]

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

#: The English miss line. Arabic is the catalog key ``x_studio.informative_miss``
#: (the same meaning). The reply uses the language of the mention it answers.
INFORMATIVE_MISS_EN = "The answer is not in the selected notes."
