"""R0 baselines — golden topics + a deterministic rubric for research reports.

Does not require live network. Use after a pipeline run to score artifacts.

The rubric scores the report's content more than its shape (2026-11, FA-235):
it was structural only -- a title, headings, a Sources section, a length --
so a long report with every claim uncited and paragraphs repeated scored
100/100. Most of the score now comes from what the reader relies on: the
paragraphs cite their sources, the listed sources are used, every cited
link is listed, nothing is said twice, and the report covers the question.
Still no model judges it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "GOLDEN_TOPICS",
    "RubricScore",
    "score_report_markdown",
    "evaluate_report_path",
]

# Baseline topics for manual / live deep-research regression (not CI-gated).
GOLDEN_TOPICS: list[dict[str, str]] = [
    {
        "id": "python-gil",
        "topic": "Python GIL concurrency limitations and free-threading plans",
        "notes": "Should cite docs.python.org or PEPs when possible",
    },
    {
        "id": "sqlite-wal",
        "topic": "SQLite WAL mode benefits and concurrency caveats",
        "notes": "Prefer sqlite.org documentation",
    },
    {
        "id": "oauth2-pkce",
        "topic": "OAuth 2.0 PKCE why public clients need it",
        "notes": "RFC / OAuth specs preferred",
    },
    {
        "id": "rag-evaluation",
        "topic": "How to evaluate RAG systems: retrieval metrics and faithfulness",
        "notes": "Multi-source survey style",
    },
    {
        "id": "arabic-nlp",
        "topic": "Challenges in Arabic NLP dialect and morphology",
        "notes": "Academic + practical sources",
    },
]


# From the start of a path-character run, committed to its first "research/":
# a later one ends in the same run, so it cites a file only when the first
# does. Tried from every "research/" of a run, the old pattern read the rest
# of the run each time (quadratic; Sonar S8786 sweep, 2026-11-16).
_FILE_REF = re.compile(r"(?<![\w./-])(?>[\w./-]*?\bresearch/)[\w./-]+\.md\b")
#: A paragraph shorter than this is a caption or a list line, not a claim.
_SUBSTANTIVE_CHARS = 120


def _split_sources(text: str) -> tuple[str, str]:
    """``(body, sources section)``: the body is everything before the last
    ``## Sources`` heading (in either language), the section that heading's
    own lines -- up to the next section, never the claims or the pipeline log
    after it, whose discovery and failure lines named pages never read
    (``research_citations.split_sources``)."""
    from kazma_core.tools.research_citations import split_sources

    body, section, _rest = split_sources(text)
    return body, section


#: A line that begins with a bold label (``**Heat:** ...``): the label, and
#: what follows it on the line (its leading spaces are stripped by the reader).
_LABEL_LINE = re.compile(r"^\*\*([^*\n]{1,40}):\*\*(.*)")


def _report_fields() -> frozenset[str]:
    """The labels of the fields the synthesis writes in its header, in every
    language a report is written in (``research_synthesize.REPORT_WORDS``):
    the question, the sources loaded, the sources shortened."""
    from kazma_core.tools.research_synthesize import REPORT_WORDS

    return frozenset(words[key].casefold() for words in REPORT_WORDS.values()
                     for key in ("question", "loaded", "shortened"))


def _paragraphs(body: str) -> list[str]:
    """The body's paragraphs of prose: no heading, code, table or short line,
    and none of the report's own header fields.

    A field is the synthesis's own (``**Question:** ...``), above the first
    section: a line that only begins with a bold label is analysis, its
    label's prose kept. Every such line was dropped as a field, so an
    analysis written as labelled paragraphs ("**Heat:** ...", in English or
    Arabic) had no paragraphs, no topic and no citations."""
    body = re.sub(r"```.*?```", "", body, flags=re.S)
    fields = _report_fields()
    in_header = True
    out: list[str] = []
    for block in re.split(r"\n\s*\n", body):
        lines: list[str] = []
        for raw in block.strip().splitlines():
            line = raw.strip()
            if line.startswith("##"):
                in_header = False
            if not line or line.startswith(("#", "|", "---")):
                continue
            label = _LABEL_LINE.match(line)
            if label is not None:
                if in_header and label.group(1).strip().casefold() in fields:
                    continue  # the report's own field, never its analysis
                line = f"{label.group(1).strip()}: {label.group(2).lstrip()}".rstrip()
            lines.append(line)
        para = " ".join(lines)
        if len(para) >= _SUBSTANTIVE_CHARS:
            out.append(para)
    return out


def _without_addresses(text: str) -> str:
    """*text* without its links and cited files: the words of the analysis,
    never the topic a citation's address spells out."""
    for url in _urls(text):
        text = text.replace(url, " ")
    return _FILE_REF.sub(" ", text)


def _normal(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def _url_key(url: str) -> str:
    from kazma_core.tools.research_citations import page_identity

    return page_identity(url)


def _urls(text: str) -> list[str]:
    from kazma_core.tools.research_citations import urls_in_text

    return urls_in_text(text)


def _has_body(text: str) -> bool:
    """Whether the report has the analysis its outline asks for: one of its
    sections, in English or Arabic (an Arabic report's headings lost these
    points)."""
    from kazma_core.tools.research_synthesize import REPORT_WORDS, outline_sections

    lowered = text.lower()
    names = {name.lower() for language in REPORT_WORDS for name in outline_sections(language)}
    names |= {"key findings", "executive", "conclusion", "background"}
    return len(text) > 800 and any(name in lowered for name in names)


@dataclass
class RubricScore:
    """Deterministic checks of shape and content — not LLM-as-judge."""

    ok: bool
    score: float  # 0–100
    checks: dict[str, bool] = field(default_factory=dict)
    detail: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "score": self.score,
            "checks": self.checks,
            "detail": self.detail,
            "meta": self.meta,
        }


def score_report_markdown(
    report_md: str,
    *,
    min_sources: int = 4,
    min_chars: int = 1500,
    topic: str = "",
) -> RubricScore:
    """Score a research report: its shape a little, its content mostly.

    *topic*: the question the report answers; with it, the body must cover
    half of its content words (EN/AR, ``memory.query_terms``).
    """
    text = report_md or ""
    checks: dict[str, bool] = {}
    detail: list[str] = []

    checks["has_title"] = bool(re.search(r"^#\s+\S", text, re.M))
    checks["min_length"] = len(text) >= min_chars
    # Either language's heading (the Arabic report's "المصادر" failed the English-only check).
    checks["has_sources_section"] = bool(_split_sources(text)[1].strip())
    unique_urls = sorted(set(_urls(text)))
    checks["min_urls"] = len(unique_urls) >= max(1, min_sources // 2)
    domains = set()
    for u in unique_urls:
        m = re.match(r"https?://([^/]+)", u)
        if m:
            domains.add(m.group(1).lower().removeprefix("www."))
    checks["min_domains"] = len(domains) >= min(2, max(1, min_sources // 2))
    checks["has_headings"] = len(re.findall(r"^##\s+", text, re.M)) >= 3
    checks["not_error_only"] = not text.strip().lower().startswith("error:")
    # Pipeline log is fine but report should not be ONLY the log
    checks["has_body"] = _has_body(text)

    # ── content (FA-235) ─────────────────────────────────────────────
    body, sources_section = _split_sources(text)
    paragraphs = _paragraphs(body)
    cited = [p for p in paragraphs if _urls(p) or _FILE_REF.search(p)]
    checks["cited_paragraphs"] = bool(paragraphs) and len(cited) >= 0.5 * len(paragraphs)
    listed = {_url_key(u) for u in _urls(sources_section)}
    in_body = {_url_key(u) for u in _urls(body)}
    checks["sources_used"] = bool(listed) and len(listed & in_body) >= 0.5 * len(listed)
    checks["citations_resolve"] = bool(in_body) and bool(listed) and in_body <= listed
    normal = [_normal(p) for p in paragraphs]
    sentences = [s for s in (_normal(x) for x in re.split(r"(?<=[.!?\u061f])\s+", body)) if len(s) > 40]
    repeated = len(normal) - len(set(normal)) + (len(sentences) - len(set(sentences)))
    checks["no_repetition"] = repeated == 0
    if topic.strip():
        from kazma_core.memory.query_terms import content_terms, coverage

        # The analysis itself answers the topic: its prose paragraphs, never
        # the title or the question field, which repeat the topic in every
        # report whatever its body says, nor the addresses it cites.
        terms = content_terms(topic)
        analysis = _without_addresses("\n\n".join(paragraphs))
        checks["answers_topic"] = not terms or coverage(terms, analysis, asked=topic) >= 0.5
    else:
        checks["answers_topic"] = True  # nothing to compare: not held against the report

    # Shape is a small part of the score; the content is most of it.
    weights = {
        "has_title": 5,
        "min_length": 5,
        "has_sources_section": 5,
        "has_headings": 5,
        "not_error_only": 5,
        "has_body": 5,
        "min_urls": 5,
        "min_domains": 5,
        "cited_paragraphs": 20,
        "sources_used": 10,
        "citations_resolve": 10,
        "no_repetition": 10,
        "answers_topic": 10,
    }
    score = 0.0
    for k, w in weights.items():
        if checks.get(k):
            score += w
        else:
            detail.append(f"fail:{k}")

    ok = score >= 70 and checks.get("not_error_only", False) and checks.get("cited_paragraphs", False)
    return RubricScore(
        ok=ok,
        score=round(score, 1),
        checks=checks,
        detail=detail,
        meta={
            "chars": len(text),
            "url_count": len(unique_urls),
            "domain_count": len(domains),
            "min_sources_target": min_sources,
            "paragraphs": len(paragraphs),
            "cited_paragraphs": len(cited),
            "topic_checked": bool(topic.strip()),
        },
    )


def _score_report_file(path: str | Path, **kwargs: Any) -> RubricScore:
    p = Path(path)
    # Kazma's own databases are refused here as at every other door
    # (store_registry, AGENTS.md section 37): on an install whose workspace
    # holds kazma-data/, these read-tier readers returned raw store bytes
    # that file_read refuses (audit 2026-10-26 AUD-086).
    from kazma_core.store_registry import is_kazma_store

    if is_kazma_store(p):
        return RubricScore(ok=False, score=0.0, checks={"file_readable": False},
                           detail=["fail:kazma_store"])
    if not p.is_file():
        return RubricScore(
            ok=False,
            score=0.0,
            checks={"file_exists": False},
            detail=["fail:file_missing"],
        )
    try:
        body = p.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return RubricScore(
            ok=False,
            score=0.0,
            checks={"file_readable": False},
            detail=[f"fail:read:{exc}"],
        )
    return score_report_markdown(body, **kwargs)


def evaluate_report_path(
    path: str | Path,
    *,
    min_sources: int = 4,
    min_chars: int = 1500,
) -> dict[str, Any]:
    """Score a report and return a UI/API-friendly dict (R4)."""
    rub = _score_report_file(path, min_sources=min_sources, min_chars=min_chars)
    d = rub.to_dict()
    d["path"] = str(path)
    d["grade"] = (
        "pass"
        if rub.ok
        else ("weak" if rub.score >= 40 else "fail")
    )
    return d
