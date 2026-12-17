"""Multi-label act detection — high precision, no first-match-wins."""
from __future__ import annotations

import logging
import re
from typing import Any

from kazma_core.agent.intent.types import (
    HIGH_PRECISION,
    NO_MATCH,
    ActKind,
    IntentAct,
)

__all__ = ["detect_acts", "has_several_asks"]

logger = logging.getLogger(__name__)

# ─── Several asks in one message ─────────────────────────────────────────
#
# A message that lists two or more steps, or chains its asks with "then",
# asks for more than any one shortcut does. The 2026-12-06 long task (seven
# numbered steps, the first "deep research") was answered by the research
# shortcut alone: the turn ended in 1.5 s and steps 2-7 never ran. Linear
# patterns only (§66): each is a run of bounded classes, no nesting.

# A list item at a line's start: "1." "2)" "٣-" "- " "* " "• ".
_LIST_ITEM_RE = re.compile(
    r"(?m)^[^\S\n]*(?:[0-9٠-٩۰-۹]{1,2}[.)\-:]|[-*•])[^\S\n]+\S"
)
# An item numbered inside a sentence: "do 1) research X 2) write a PDF".
_INLINE_ITEM_RE = re.compile(r"(?:^|\s)\(?[0-9٠-٩۰-۹]{1,2}\)[^\S\n]+\S")
# Asks chained in order. Arabic as a Gulf speaker says it too: ثم, بعدين,
# بعدها, بعد ذلك / بعد كذا, عقبها / عقب ما / عقب كذا, لما تخلص, وأخيراً
# (then, after that, once you finish, finally). A sentence that opens with
# "Next", "Finally" or "Lastly" starts another ask; a bare "and" does not
# ("the causes and effects" is one subject), nor "after you get a fine" or
# a bare عقب ("after the announcement"): those sit inside one question.
_THEN_RE = re.compile(
    r"\b(?:and\s+then|then|after\s+that|afterwards?|once\s+(?:it\s+is|it's|that's|that\s+is)\s+done"
    r"|once\s+you(?:'ve|\s+have)?\s+(?:finish|finished|are\s+done|done)"
    r"|once\s+you\s+have\s+the\s+(?:report|results?|research)"
    r"|after\s+(?:you|this|it)\s+(?:finish|finishes|are\s+done|is\s+done)"
    r"|when\s+(?:you(?:'re|\s+are)\s+done|you\s+finish|it(?:'s|\s+is)\s+done|done))\b"
    # The mark, then spaces but never a newline: "\n" in both the mark and
    # a \s* made a run of blank lines quadratic (the regex sweep, §66).
    r"|(?:^|[.!?;:\n])[^\S\n]*(?:next|finally|lastly)\b"
    r"|(?<![\w])(?:و?ثم|و?بعدين|و?بعدها|و?بعد\s+(?:ذلك|ذاك|كذا|هذا)|و?عقب(?:ها|\s+ما|\s+كذا|\s+ذلك)"
    r"|لما\s+تخلص|بعد\s+ما\s+تخلص|و?[أا]خير[اًا]+)(?![\w])",
    re.IGNORECASE,
)
# A request to hand text back as it is: "Return this exact example as data:
# <text>", "Repeat this word for word: <text>", "أعد هذا المثال كما هو: <text>".
# The text after it is the person's data, not their asks: a bulleted plan
# quoted there was read as two asks, and the task runtime's no-plan bounce
# sent the model back to plan it (one more model call, the same answer).
# Both are needed: a verb that hands text back, and a word that says it goes
# back as it is ("reproduce these steps exactly" is work, so not that verb).
_HAND_BACK_RE = re.compile(
    r"\b(?:return|repeat|echo|output|give\s+(?:me\s+)?back|send\s+(?:it\s+)?back|reply\s+with|respond\s+with)\b"
    r"|(?<![\w])(?:أعد|أعِد|اعد|أرجع|ارجع|كرر|كرّر|ردد|ردّد)(?![\w])",
    re.IGNORECASE,
)
_AS_IT_IS_RE = re.compile(
    r"\b(?:as\s+(?:data|is|written|given)|verbatim|word\s+for\s+word|unchanged|exact|exactly)\b"
    r"|(?<![\w])(?:كما\s+(?:هو|هي|ورد|وردت)|حرفي[اًا]*|بالحرف|كبيانات|بنصه|بنصها"
    r"|(?:بدون|دون|من\s+غير)\s+تغيير)(?![\w])",
    re.IGNORECASE,
)


def _asking_part(text: str) -> str:
    """The part of *text* that asks. For a request to hand text back as it
    is (:data:`_HAND_BACK_RE` and :data:`_AS_IT_IS_RE` in its first line, up
    to its colon), the request alone: what follows is data. Else all of it."""
    cut = len(text)
    for mark in (":", "\n"):
        at = text.find(mark)
        if 0 <= at < cut:
            cut = at
    lead = text[:cut]
    if cut < len(text) and _HAND_BACK_RE.search(lead) and _AS_IT_IS_RE.search(lead):
        return lead
    return text


def has_several_asks(text: str) -> bool:
    """True when the message asks for more than one piece of work.

    Two list items (at a line's start or numbered inside a sentence), or
    asks chained with "then" / ثم. A false yes only sends the turn to the
    normal loop, which does every kind of work; a false no lets a shortcut
    end the turn with work undone, so the test leans to yes. Text the
    person asks to have handed back as it is is data: only the request
    itself is read (:func:`_asking_part`).
    """
    t = _asking_part((text or "").strip())
    if not t:
        return False
    # The larger count, never the sum: "1) x" at a line's start is both.
    items = max(len(_LIST_ITEM_RE.findall(t)), len(_INLINE_ITEM_RE.findall(t)))
    return items >= 2 or bool(_THEN_RE.search(t))

# ─── Format tokens (whole words / extensions only — never docx?) ────────

_FORMAT_TOKENS = re.compile(
    r"\b(pdf|docx|xlsx|pptx|powerpoint)\b"
    r"|\.pdf\b|\.docx\b|\.xlsx\b|\.pptx\b"
    r"|\bms\s*word\b|\bword\s+doc\b|\bword\s+document\b|\bto\s+word\b"
    r"|\bexcel\b|\bspreadsheet\b"
    # (?:ال)? -- the article whole: "ال?" made only its ل optional, so a bare
    # مستند or وثيقة never matched (roadmap theme 6, 2026-11). And the names
    # the formats go by in Arabic, as English has "word document" and "excel".
    r"|(?:ال)?مستند|(?:ال)?وثيقة|ملف\s+pdf"
    r"|(?<![\w])(?:وورد|[اإأ]كسل|با?وربوينت|بي\s*دي\s*[اإ]ف)(?![\w])",
    re.IGNORECASE,
)

_FORMAT_MAP = {
    "pdf": "pdf", ".pdf": "pdf",
    "docx": "docx", ".docx": "docx",
    "xlsx": "xlsx", ".xlsx": "xlsx",
    "pptx": "pptx", ".pptx": "pptx",
    "powerpoint": "pptx",
    "ms word": "docx", "msword": "docx", "word doc": "docx",
    "word document": "docx", "to word": "docx",
    "excel": "xlsx", "spreadsheet": "xlsx",
    "مستند": "docx", "المستند": "docx", "وثيقة": "docx", "الوثيقة": "docx", "ملف pdf": "pdf",
    "وورد": "docx", "اكسل": "xlsx", "إكسل": "xlsx", "أكسل": "xlsx",
    "بوربوينت": "pptx", "باوربوينت": "pptx",
}

_GENERATE_VERBS = re.compile(
    r"\b(reproduce|recreat\w*|create|generat\w*|make|convert|export|"
    r"write|draft|produc\w*|prepar\w*)\b"
    r"|أنشئ|اصنع|أعد|أعيد|حول|صدر|أنجز|أكمل|استمر|تابع"
    # What English says with make / write / prepare, in the words a Gulf
    # (and Levantine, Egyptian) speaker uses (roadmap theme 6, 2026-11):
    # "سو لي تقرير PDF" was general chat while "Make a PDF report" was a
    # document request. Whole words: a bare سو must not match inside سوق.
    r"|(?<![\w])(?:سوّ?ي?(?:لي)?|سوو|[اأ]كتب(?:ي|لي)?|جهّ?ز(?:ي|لي)?|حضّ?ر(?:ي|لي)?"
    r"|[اإ]عمل(?:ي|لي)?|طلّع(?:ي|لي)?|طلع\s*لي)(?![\w])",
    re.IGNORECASE,
)

_NOT_GENERATE_VERBS = re.compile(
    r"\b(build|format|rebuild|run|finish)\b",
    re.IGNORECASE,
)

_DOCUMENT_ATTACHMENT_RE = re.compile(
    r"\.(pdf|docx|xlsx|pptx)$",
    re.IGNORECASE,
)

_DOCUMENT_MIME_RE = re.compile(
    r"^application/(pdf|vnd\.)",
    re.IGNORECASE,
)

_SEND_TO_RE = re.compile(
    r"\b(?:send|deliver|share|share\s+it)\s+(?:it\s+)?(?:to|on|via|through)\s+"
    r"(?:my\s+|the\s+|our\s+|your\s+)?(telegram|discord|slack|whatsapp|email)",
    re.IGNORECASE,
)

# ─── Research (delegate to research_policy) ─────────────────────────────

_SWARM_RE = re.compile(
    r"\bswarm\b|multi[-\s]?agent|delegate\s+to\s+(?:workers|agents)|fan[.\s]?out|/swarm"
    r"|جواق|عدة\s+وكلاء",
    re.IGNORECASE,
)

_CODE_EXEC_RE = re.compile(
    r"\b(run|execute|eval)\b.*\b(script|code|file|\.py|\.sh)\b"
    r"|شغل|نفذ",
    re.IGNORECASE,
)

_CODE_NEGATION_RE = re.compile(
    r"\b(what\s+is|explain|how\s+does|tell\s+me|describe|question)\b"
    r"|اشرح|ما هو|كيف",
    re.IGNORECASE,
)

_FILE_MGMT_RE = re.compile(
    r"\b(organize|move|copy|delete|rename|archive)\b.*\bfiles?\b"
    r"|نظم|انقل|احذف|أعد\s+تسمية",
    re.IGNORECASE,
)

_ANALYSIS_RE = re.compile(
    r"\b(analyz\w*|chart|visuali[sz]\w*|statistic\w*)\b.*\b(dataset|csv|xlsx|numbers|results?)\b"
    r"|حلل|قارن|رسم\s+بياني|إحصائيات",
    re.IGNORECASE,
)

_DOC_INTEL_RE = re.compile(
    r"\b(ingest|index\s+this\s+(?:document|pdf)|redact|document\s+search|document\s+library)\b"
    r"|/documents|/docs",
    re.IGNORECASE,
)

_REMIND_RE = re.compile(
    r"\bremind\s+me\b|\bschedule\s+a\s+(?:reminder|task)\b|\bset\s+a\s+reminder\b"
    r"|ذكرني|تذكير",
    re.IGNORECASE,
)
#: "Remind me what you said", "remind me of the website you recommended",
#: "ذكرني شنو قلت", "ذكرني بالموقع": asks Kazma to recall, not to book a
#: reminder -- "remind me" followed by a question word, "of" or "about"
#: (Arabic: a question word, or "ب" before a noun). Until 2026-11-22 every
#: "remind me" was a reminder to book: the turn was told to use
#: `schedule_task`, and the act sent it to the 4 s refinement (15 of the 200
#: LongMemEval dev questions; the memory plan's finding 13). Fixed words and
#: one bounded word: linear.
_RECALL_ASK_RE = re.compile(
    r"\bremind\s+me\s+(?:again\s+)?(?:what|who|whom|whose|where|which|how|why|whether|if|of|about)\b"
    r"|ذكرني\s+(?:مرة\s+ثانية\s+)?(?:شنو|وش|ايش|إيش|اش|ماذا|ما|مين|من|وين|أين|اين|كيف|شلون|ليش|لماذا|هل|أي|اي"
    r"|ب(?!عد)\w{2,})",
    re.IGNORECASE,
)
#: A time to book a reminder at, named anywhere in the message: a recall ask
#: with one is still a booking ("remind me about the dentist tomorrow",
#: "ذكرني بموعد الدكتور بكرة").
_BOOKING_TIME_RE = re.compile(
    r"\b(?:tomorrow|tonight|later\s+today|every\s+(?:day|week|month|morning|evening|night)|daily|weekly"
    r"|next\s+(?:week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r"|in\s+\d{1,3}\s*(?:min(?:ute)?s?|hours?|days?|weeks?)|at\s+\d{1,2}(?::\d{2})?"
    r"|\d{1,2}(?::\d{2})?\s*(?:am|pm)|on\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b"
    r"|بكرة|بكره|باجر|غدا|غداً|الليلة|الساعة\s*\d|الساعه\s*\d|كل\s+يوم|الأسبوع\s+الجاي|الاسبوع\s+الجاي"
    r"|بعد\s+(?:\d|ساعة|ساعه|ساعتين|شوي|يوم|يومين|أسبوع|اسبوع|دقيقة|دقيقه|دقايق|نص)|الصبح|المسا",
    re.IGNORECASE,
)


def _books_a_reminder(text: str) -> bool:
    """Whether *text* asks Kazma to book a reminder: "remind me" (or a
    reminder named) that is not only a request to recall what was said,
    or one that names a time to book at."""
    if not _REMIND_RE.search(text):
        return False
    if _BOOKING_TIME_RE.search(text):
        return True
    return bool(_REMIND_RE.search(_RECALL_ASK_RE.sub(" ", text)))


#: Words that say "a document" without naming its format: a format named
#: anywhere in the message wins over them ("مستند PDF" is a PDF; in English
#: the format comes first, in Arabic it follows the noun).
_GENERIC_DOCUMENT_TOKENS = frozenset({"مستند", "المستند", "وثيقة", "الوثيقة"})


def _format_of(token: str) -> str:
    if re.fullmatch(r"بي\s*دي\s*[اإ]ف", token):
        return "pdf"
    return _FORMAT_MAP.get(token, "")


def _extract_format(text: str) -> str:
    generic = ""
    for m in _FORMAT_TOKENS.finditer(text):
        token = m.group(0).lower().strip()
        found = _format_of(token)
        if not found:
            continue
        if token not in _GENERIC_DOCUMENT_TOKENS:
            return found
        generic = generic or found
    return generic


def _extract_delivery(text: str) -> str:
    m = _SEND_TO_RE.search(text)
    if m:
        return m.group(1).lower()
    return ""


def _has_document_attachment(attachments: list[dict] | None) -> tuple[bool, str]:
    """Return (has_doc_attachment, format_from_attachment)."""
    if not attachments:
        return False, ""
    for att in attachments:
        mime = str(att.get("mime") or "")
        filename = str(att.get("filename") or "")
        if _DOCUMENT_MIME_RE.match(mime) or _DOCUMENT_ATTACHMENT_RE.search(filename):
            ext = ""
            m = _DOCUMENT_ATTACHMENT_RE.search(filename)
            if m:
                ext = m.group(1).lower()
            elif "pdf" in mime:
                ext = "pdf"
            elif "word" in mime or "document" in mime:
                ext = "docx"
            elif "spreadsheet" in mime or "excel" in mime:
                ext = "xlsx"
            elif "presentation" in mime or "powerpoint" in mime:
                ext = "pptx"
            return True, ext
    return False, ""


def detect_acts(
    text: str,
    attachments: list[dict] | None = None,
) -> tuple[IntentAct, ...]:
    """Multi-label act detection. Returns all matching acts, no first-match-wins."""
    t = (text or "").strip()
    if not t:
        return (IntentAct(kind=ActKind.GENERAL, confidence=NO_MATCH),)

    acts: list[IntentAct] = []
    fmt = _extract_format(t)
    has_gen_verb = bool(_GENERATE_VERBS.search(t))
    has_not_gen_verb = bool(_NOT_GENERATE_VERBS.search(t))
    has_doc_att, att_fmt = _has_document_attachment(attachments)

    # ── document_generate ────────────────────────────────────────────
    # Require: generate verb + (format token OR document attachment)
    # Negation: read verb only (no generate verb) → skip
    # Both read+generate ("don't just read, create") → emit
    if has_gen_verb and not (has_not_gen_verb and not fmt and not has_doc_att):
        effective_fmt = fmt or att_fmt
        if effective_fmt:
            slots: dict[str, Any] = {"format": effective_fmt}
            deliver = _extract_delivery(t)
            if deliver:
                slots["deliver_to"] = deliver
            # Inline content: no attachment but user provided content in the message
            if not has_doc_att and len(t) > 60:
                slots["inline_content"] = True
            acts.append(IntentAct(
                kind=ActKind.DOCUMENT_GENERATE,
                confidence=HIGH_PRECISION,
                slots=slots,
            ))
        elif has_doc_att:
            # Attachment + generate verb but no explicit format → use attachment format
            slots = {"format": att_fmt or "pdf"}
            deliver = _extract_delivery(t)
            if deliver:
                slots["deliver_to"] = deliver
            acts.append(IntentAct(
                kind=ActKind.DOCUMENT_GENERATE,
                confidence=HIGH_PRECISION,
                slots=slots,
            ))

    # ── research / research_deep (delegate to research_policy) ──────
    try:
        from kazma_core.agent.research_policy import (
            extract_topic_hint,
            has_extractable_topic,
            is_deep_research_intent,
            is_research_intent,
        )

        if is_deep_research_intent(t) and has_extractable_topic(t):
            # RESEARCH_DEEP is on the EXECUTE allowlist — the act fires the
            # pipeline automatically. Without an extractable SUBJECT the
            # old fallback fed the raw instruction to the web pipeline as
            # its own topic (2026-09-04 "reproduce a full report" incident);
            # no subject → no auto-execute, the normal loop handles it.
            acts.append(IntentAct(
                kind=ActKind.RESEARCH_DEEP,
                confidence=HIGH_PRECISION,
                slots={"topic": extract_topic_hint(t)},
            ))
        elif is_research_intent(t):
            acts.append(IntentAct(
                kind=ActKind.RESEARCH,
                confidence=0.70,
            ))
    except ImportError:
        logger.debug("[intent_heuristics] research_policy not available")

    # ── swarm ────────────────────────────────────────────────────────
    if _SWARM_RE.search(t):
        acts.append(IntentAct(kind=ActKind.SWARM, confidence=0.80))

    # ── code_exec ────────────────────────────────────────────────────
    if _CODE_EXEC_RE.search(t) and not _CODE_NEGATION_RE.search(t):
        acts.append(IntentAct(kind=ActKind.CODE_EXEC, confidence=0.70))

    # ── file_mgmt ────────────────────────────────────────────────────
    if _FILE_MGMT_RE.search(t):
        acts.append(IntentAct(kind=ActKind.FILE_MGMT, confidence=0.70))

    # ── analysis ─────────────────────────────────────────────────────
    if _ANALYSIS_RE.search(t):
        acts.append(IntentAct(kind=ActKind.ANALYSIS, confidence=0.70))

    # ── document_intel ───────────────────────────────────────────────
    # "My uploaded document", "الملف اللي رفعته": the one copy of that
    # decision (documents.chat_reach), so the plan note names document_read.
    from kazma_core.documents.chat_reach import names_my_documents

    if (_DOC_INTEL_RE.search(t) or names_my_documents(t)) and not (has_gen_verb and fmt):
        acts.append(IntentAct(kind=ActKind.DOCUMENT_INTEL, confidence=0.70))

    # ── remind ───────────────────────────────────────────────────────
    if _books_a_reminder(t):
        acts.append(IntentAct(kind=ActKind.REMIND, confidence=0.70))

    if not acts:
        return (IntentAct(kind=ActKind.GENERAL, confidence=NO_MATCH),)

    return tuple(acts)
