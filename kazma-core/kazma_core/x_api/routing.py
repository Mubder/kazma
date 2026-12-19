"""Explainable subject candidates; card order never resolves multiple targets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from kazma_core.x_api.subject_policy import literal_match, literal_spans

if TYPE_CHECKING:
    from kazma_core.x_api.stance import Subject


@dataclass(frozen=True)
class RoutingDecision:
    state: str
    selected: Subject | None = None
    candidates: tuple[dict[str, Any], ...] = ()
    reason: str = ""
    #: Every card that matched. ``selected`` is set only when there is one.
    matched: tuple[Subject, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state, "subject_id": self.selected.id if self.selected else "",
                "target": (self.selected.target or self.selected.id) if self.selected else "",
                "candidates": list(self.candidates), "reason": self.reason,
                "matched": [subject.id for subject in self.matched]}


class AmbiguousSubjectError(ValueError):
    """An actual policy conflict, never a miss that permits voice fallback."""

    def __init__(self, decision: RoutingDecision) -> None:
        self.decision = decision
        super().__init__(decision.reason)


def route_subject(text: str, subjects: tuple[Subject, ...]) -> RoutingDecision:
    """Every literal card on *text*. No card is Objective.

    Match the text the caller passes. That text is the resolved target plus
    the summon, not the rest of the thread. Scope, exceptions and exclusions
    do not block. A legacy ``*`` card is not the fallback. Opposite sides of
    one target hold. Different targets compose. Card order does not pick a
    winner.
    """
    from kazma_core.x_api.subject_policy import normalize_match

    matched: list[Subject] = []
    evidence: list[dict[str, Any]] = []
    for subject in subjects:
        if subject.is_catch_all():
            continue
        hits = [alias for alias in (*subject.match, *subject.aliases) if literal_match(text, alias)]
        if not hits:
            continue
        matched.append(subject)
        evidence.append({"subject_id": subject.id, "target": subject.target or subject.id,
                         "aliases": hits, "spans": [{"alias": alias, **span} for alias in hits for span in literal_spans(text, alias)],
                         "side": subject.side, "revision": subject.revision})
    if not matched:
        return RoutingDecision("objective", reason="No declared subject matched.")
    by_target: dict[str, list[Subject]] = {}
    for subject in matched:
        by_target.setdefault(normalize_match(subject.target or subject.id), []).append(subject)
    for group in by_target.values():
        sides = {subject.side for subject in group}
        if sides & {"support", "full_support"} and "against" in sides:
            return RoutingDecision("hold", candidates=tuple(evidence),
                                   reason="Opposite sides of one target; do not compose.")
    if any(not subject.allow_draft for subject in matched):
        return RoutingDecision("rejected", candidates=tuple(evidence),
                               reason="Drafting is disabled for this subject.")
    if len(matched) == 1:
        return RoutingDecision("ready", matched[0], tuple(evidence),
                               "One unambiguous literal subject match.", matched=(matched[0],))
    return RoutingDecision("composed", None, tuple(evidence),
                           "Several targets match; the reply holds every side.",
                           matched=tuple(matched))
