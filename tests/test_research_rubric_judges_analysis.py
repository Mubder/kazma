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


#: The same five findings, word for word, in each language: only how each
#: paragraph's label is written changes.
FINDINGS = {
    "en": ("Solar panel efficiency", [
        ("Efficiency", "Solar panel efficiency is the share of sunlight a module converts into electricity, "
                       "and commercial silicon panels reach about twenty two percent of it."),
        ("Heat", "Hot cells in summer lose voltage, so leaving an air gap between the roof and the panels "
                 "limits how far the output of each panel falls."),
        ("Dust", "Dust blocks part of the light that reaches the panel surface, and how fast it settles "
                 "differs between cities and desert sites near sand sources."),
        ("Measurement", "Field output can be compared with rated panel capacity once readings are "
                        "corrected for irradiance and temperature, so sites are compared fairly."),
        ("Development", "Tandem cells raise the share of light converted with two layers that absorb "
                        "different wavelengths, though their long term durability is still studied."),
    ]),
    "ar": ("كفاءة الألواح الشمسية", [
        ("الكفاءة", "تقيس كفاءة الألواح الشمسية نسبة الطاقة التي تتحول من ضوء الشمس إلى كهرباء، وتبلغ هذه "
                    "النسبة في ألواح السيليكون التجارية نحو اثنين وعشرين في المئة."),
        ("الحرارة", "تؤدي زيادة حرارة الخلايا في أشهر الصيف إلى انخفاض الجهد الكهربائي، لذلك يفيد ترك مسافة "
                    "للتهوية بين السقف والألواح في الحد من تراجع الإنتاج."),
        ("الغبار", "يحجب الغبار جزءاً من الإشعاع الواصل إلى سطح اللوح، ويختلف معدل التراكم بين المدن والمناطق "
                   "الصحراوية القريبة من مصادر الرمال."),
        ("القياس", "يمكن مقارنة الإنتاج الفعلي بالقدرة الاسمية بعد تصحيح القراءات تبعاً للإشعاع ودرجة "
                   "الحرارة حتى تكون المقارنة بين مواقع التركيب عادلة."),
        ("التطوير", "ترفع الخلايا الترادفية نسبة تحويل الضوء باستخدام طبقتين تمتصان أطوالاً موجية مختلفة، "
                    "لكن متانتها على المدى الطويل ما زالت موضع دراسة."),
    ]),
}
LABELS = {
    "plain": lambda label: f"{label} - ",
    "bold": lambda label: f"**{label}:** ",
    "bold_line": lambda label: f"**{label}:**\n",
}


def _labelled(language: str, style: str) -> tuple[str, str]:
    from kazma_core.tools.research_synthesize import report_words

    topic, findings = FINDINGS[language]
    words = report_words(language)
    sections = [s.removeprefix("##").strip() for s in words["outline"].splitlines() if s.startswith("##")]
    lines = [f"# {words['report']}: {topic}", f"# {words['synthesis']}",
             f"**{words['question']}:** {topic}\n**{words['loaded']}:** 2/2", f"## {sections[0]}"]
    for number, (label, prose) in enumerate(findings):
        if number == 1:
            lines.append(f"## {sections[2]}")
        lines.append(LABELS[style](label) + prose + f" (https://solar.example/{'ab'[number % 2]}).")
    lines.append(f"## {words['sources']}\n\n1. https://solar.example/a\n2. https://solar.example/b")
    return "\n\n".join(lines), topic


@pytest.mark.parametrize("language", ["en", "ar"])
@pytest.mark.parametrize("style", ["bold", "bold_line"])
def test_labelled_analysis_is_read_whatever_its_label_s_formatting(language, style):
    # A bold label ("**Heat:**") made the whole paragraph a report field: the
    # analysis vanished, and with it the topic and the citations.
    plain_text, topic = _labelled(language, "plain")
    text, _topic = _labelled(language, style)
    plain = score_report_markdown(plain_text, min_sources=2, min_chars=300, topic=topic)
    labelled = score_report_markdown(text, min_sources=2, min_chars=300, topic=topic)
    assert plain.ok and plain.checks["answers_topic"], plain.to_dict()
    assert labelled.meta["paragraphs"] == plain.meta["paragraphs"] == 5, labelled.to_dict()
    assert labelled.checks == plain.checks and labelled.score == plain.score, labelled.to_dict()


@pytest.mark.parametrize("language", ["en", "ar"])
def test_negative_control_the_report_s_own_fields_are_still_not_analysis(language):
    from kazma_core.tools.research_synthesize import report_words

    words = report_words(language)
    topic, findings = FINDINGS[language]
    # A question field as long as a paragraph is still the report's field.
    question = f"**{words['question']}:** " + " ".join([topic] * 12)
    text = (f"# {words['report']}: {topic}\n\n# {words['synthesis']}\n\n{question}\n\n"
            f"## {words['sources']}\n\n1. https://solar.example/a\n")
    rub = score_report_markdown(text, min_sources=2, min_chars=100, topic=topic)
    assert rub.meta["paragraphs"] == 0 and rub.checks["answers_topic"] is False, rub.to_dict()


def test_topic_words_in_a_citation_s_address_do_not_answer_the_topic():
    # The analysis is about castles; its links name the topic in their paths.
    text = _report(UNRELATED).replace("castles.example/", "castles.example/solar/panel/efficiency/")
    rub = score_report_markdown(text, min_sources=2, min_chars=300, topic=TOPIC)
    assert rub.checks["answers_topic"] is False, rub.to_dict()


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
