"""The report rubric judges the analysis, in English and Arabic alike.

* The topic check reads the analysis's own paragraphs: the pipeline repeats
  the topic in the report's title and question field, so every report
  "covered" its topic whatever its body said.
* The body check knows the outline's sections in both languages: an Arabic
  report's headings lost its points.
* A session keeps the run's own rubric: rescored without the topic it gave
  the topic check full credit.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from kazma_core.tools.research_eval import score_report_markdown

TOPIC = "solar panel efficiency"
UNRELATED = (
    "Medieval castle builders raised thick stone curtain walls and deep moats to defend the keep "
    "against siege engines, as surveys of surviving fortresses show (https://castles.example/walls).\n\n"
    "Later garrisons added gatehouses with portcullises and murder holes, which turned the entrance "
    "into the strongest point of the circuit (https://castles.example/gates).\n\n"
)
ON_TOPIC = (
    "Solar panel efficiency measures how much sunlight a module turns into electricity; monocrystalline "
    "silicon panels reach about 22 percent in the field (https://castles.example/walls).\n\n"
    "Perovskite tandem cells raised laboratory panel efficiency above 33 percent, though their "
    "durability outdoors is still being measured (https://castles.example/gates).\n\n"
)


def _report(analysis: str) -> str:
    return (
        f"# Research report: {TOPIC}\n\n_Generated · depth=deep_\n\n"
        f"# Research synthesis\n\n**Question:** {TOPIC}\n**Sources loaded:** 2/2\n\n"
        f"## Key findings\n\n{analysis}"
        "## Sources\n\n1. https://castles.example/walls\n2. https://castles.example/gates\n"
    )


def test_the_title_and_question_alone_do_not_answer_the_topic():
    rub = score_report_markdown(_report(UNRELATED), min_sources=2, min_chars=300, topic=TOPIC)
    assert rub.checks["answers_topic"] is False, rub.to_dict()


def test_negative_control_an_analysis_about_the_topic_answers_it():
    rub = score_report_markdown(_report(ON_TOPIC), min_sources=2, min_chars=300, topic=TOPIC)
    assert rub.checks["answers_topic"] is True, rub.to_dict()


ARABIC = (
    "# تقرير بحثي: كفاءة الألواح الشمسية\n\n"
    "## الملخص التنفيذي\n\n"
    + ("تقيس كفاءة الألواح الشمسية مقدار ما يحوّله اللوح من ضوء الشمس إلى كهرباء، وتبلغ ألواح السيليكون "
       "الأحادي نحو اثنين وعشرين في المئة في الميدان (https://solar.example/a).\n\n") * 4
    + "## النتائج الرئيسية\n\n"
    + ("رفعت خلايا البيروفسكايت الترادفية الكفاءة المخبرية فوق ثلاثة وثلاثين في المئة، وما زالت "
       "متانتها في الهواء الطلق قيد القياس (https://solar.example/b).\n\n") * 3
    + "## المصادر\n\n1. https://solar.example/a\n2. https://solar.example/b\n"
)


def test_an_arabic_report_s_sections_count_as_its_body():
    rub = score_report_markdown(ARABIC, min_sources=2, min_chars=300, topic="كفاءة الألواح الشمسية")
    assert rub.checks["has_body"] is True, rub.to_dict()


def test_negative_control_a_report_with_no_outline_section_has_no_body():
    plain = ARABIC.replace("## الملخص التنفيذي", "## أ").replace("## النتائج الرئيسية", "## ب")
    rub = score_report_markdown(plain, min_sources=2, min_chars=300)
    assert rub.checks["has_body"] is False


@pytest.mark.asyncio
async def test_a_session_keeps_the_run_s_own_rubric(tmp_path: Path, monkeypatch):
    from unittest.mock import patch

    import kazma_core.tools.research_session as rs
    from kazma_core.tools import research_pipeline

    monkeypatch.setattr(rs, "_db_path", lambda: tmp_path / "research_sessions.db")
    monkeypatch.setattr(rs, "_RUNNING", {})
    monkeypatch.setattr(rs, "_SUBS", {})
    monkeypatch.setattr(research_pipeline, "_get_ws_root", lambda: tmp_path)
    report = tmp_path / "research" / "reports" / "run" / "report.md"
    report.parent.mkdir(parents=True)
    report.write_text(_report(UNRELATED + UNRELATED.replace("walls", "towers")), encoding="utf-8")

    async def fake_pipeline(topic, **kwargs):
        return ("# Deep research complete\n\n"
                f"**Topic:** {topic}\n**Sources acquired:** 2\n"
                "**Report:** `research/reports/run/report.md`\n**Rubric:** 61/100 (needs work)\n")

    with patch("kazma_core.tools.research_pipeline.run_research_pipeline", new=fake_pipeline):
        sess = await rs.start_deep_research(TOPIC, depth="brief", max_sources=2)
        task = rs._RUNNING.get(sess.id)
        if task:
            await asyncio.wait_for(task, timeout=10)
    final = rs.get_session(sess.id)
    assert final.status == "done"
    assert (final.rubric_score, final.rubric_ok) == (61.0, False)
