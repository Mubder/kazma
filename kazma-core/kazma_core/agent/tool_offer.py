"""Which tools a model call is offered: the core always, a family when the turn needs it.

Measured 2026-12-11 (``scripts/turn_prompt_tokens.py``): of the ~40,000
tokens every chat call carried before the person's message, about 30,500 were
the schemas of all 183 built-in tools -- the X publisher, GitHub, mail, the
calendar, the vault, the document generators -- offered to "thanks, what is a
budget?" in English and in Arabic alike. The owner's live test of 2026-12-06
paid 42,271 tokens for a plain Arabic reply and 293,843 for a document
question that made seven calls.

A tool belongs to the core (offered on every call) or to exactly one
:data:`FAMILIES` entry. A family is offered when:

* the person's latest messages name its work, in English or Arabic
  (:func:`families_named`; the last three user messages, so "yes, send it"
  after a turn about mail still has mail);
* the turn's intent engine found that act (:data:`ACT_FAMILIES`);
* the chat already used one of its tools, or loaded it with ``use_tools``
  (:func:`_families_used`: an earlier turn's tool calls are in the history, so
  a follow-up keeps what the work needed);
* an activated Agent Skill names one of its tools;
* the turn carries attachments (the document and picture families);
* the message names an installed Agent Skill (the skills family, and with
  it the skill catalog: ``agent_skills.catalog.offers_skills``).

A family may have a guide (``product_knowledge.family_guide``): how Kazma
works for that work -- the X rules, the research protocol, the mail set-up,
and ``kazma``, a family with no tools, for how Kazma itself works. A call
offered the family carries its guide in one turn note (:func:`offer_for_turn`),
so the base prompt carries only the short product block (2026-12-12: the
whole product map and the skill catalog were ~8,400 of a plain turn's
~17,500 tokens).

Anything else is one ``use_tools(family=...)`` call away: the loader is
offered whenever a family is held back, its description lists every family
in a line, and the next call of the same turn has that family's tools. So a
held-back tool costs a step, never the ability.

This only decides what is OFFERED. A switched-off tool, a space's refusal and
every approval are decided where the tool runs, as before. MCP tools are not
in a family: they are the operator's own and stay offered.

Gates: ``tests/test_tool_offer.py`` (every built-in tool is core or in one
family, every family is named in both languages and reachable through
``use_tools``, a plain turn's offer stays under its budget; the old
offer-everything as the control) and ``tests/test_turn_prompt_budget.py``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from kazma_core.product_knowledge import ARABIC_NAME_INPUTS

logger = logging.getLogger(__name__)

__all__ = [
    "ACT_FAMILIES",
    "FAMILIES",
    "LOADER",
    "ToolFamily",
    "TurnOffer",
    "families_named",
    "family_of",
    "loader_description",
    "offer_for_turn",
    "use_tools_answer",
]

#: The loader tool's name (``tool_builtins.system``).
LOADER = "use_tools"


@dataclass(frozen=True)
class ToolFamily:
    """A group of tools offered together, and how a person asks for its work."""

    key: str
    en: str  # one line, what the family does, for the loader's description
    ar: str  # the same in Arabic, for people and the gates
    tools: frozenset[str]
    words_en: tuple[str, ...]  # regex fragments, matched as whole words, any case
    words_ar: tuple[str, ...]  # plain substrings (Arabic takes prefixes: ال، و، ب)


def _family(key: str, en: str, ar: str, tools: Iterable[str],
            words_en: Iterable[str], words_ar: Iterable[str]) -> ToolFamily:
    return ToolFamily(key, en, ar, frozenset(tools), tuple(words_en), tuple(words_ar))


FAMILIES: dict[str, ToolFamily] = {f.key: f for f in (
    _family(
        "documents", "the person's uploaded documents library (Documents page): list, read, search",
        "مكتبة مستندات الشخص المرفوعة (صفحة المستندات): عرض وقراءة وبحث",
        ("document_import", "document_status", "document_read", "document_index",
         "document_search", "document_convert", "document_redact", "document_cancel"),
        (), (),  # asked through documents.chat_reach.names_my_documents (one copy)
    ),
    _family(
        "office", "make or change PDF, Word, Excel, PowerPoint files; OCR; merge, split, redact, fill forms",
        "إنشاء أو تعديل ملفات PDF ووورد وإكسل وباوربوينت، والتعرف الضوئي، والدمج والتقسيم والتعبئة",
        ("generate_pdf", "generate_docx", "generate_xlsx", "generate_markdown_doc", "generate_pptx",
         "convert_document", "ocr_document", "pdf_fill_form", "pdf_info", "pdf_merge", "pdf_redact",
         "pdf_split", "parse_document"),
        (r"pdfs?", r"docx?", r"word\s+(?:file|document)", r"excel", r"xlsx", r"spreadsheets?", r"pptx",
         r"powerpoint", r"slides?", r"presentations?", r"ocr", r"scan(?:ned)?", r"convert", r"reports?",
         r"merge", r"split", r"redact\w*", r"forms?", r"markdown", r"invoices?"),
        # Not "document" alone: "my uploaded document" is the library's
        # (documents.chat_reach); making one is the intent engine's act.
        ("بي دي اف", "pdf", "وورد", "اكسل", "إكسل", "جدول بيانات", "باوربوينت", "عرض تقديمي", "شرائح",
         "تقرير", "حوّل", "حول الملف", "ادمج", "دمج", "قسّم", "نموذج", "فاتورة", "مسح ضوئي"),
    ),
    _family(
        "x", "X (Twitter): draft, post, schedule, delete, read the account, followers and the X API",
        "إكس (تويتر): كتابة ونشر وجدولة وحذف التغريدات، والحساب والمتابعين وواجهة إكس",
        ("x_account", "x_api_act", "x_api_operations", "x_api_read", "x_cancel_scheduled_post",
         "x_delete_post", "x_download_media", "x_draft_posts", "x_list_scheduled", "x_post",
         "x_schedule_post", "x_schedule_repost", "x_status", "x_upload_media",
         "save_proposal", "list_proposals", "discard_proposal"),
        (r"twitter", r"tweet\w*", r"retweet\w*", r"repost\w*", r"x\.com", r"on\s+x", r"x\s+(?:post|account|api)",
         r"followers?", r"mentions", r"drafts?", r"post\s+(?:it|this|that|them)", r"posts", r"publish\w*"),
        ("تويتر", "تغريد", "غرد", "إكس", "اكس", "منشور", "انشر", "نشر", "متابعين", "المتابعين",
         "ريتويت", "مسودة", "مسودات"),
    ),
    _family(
        "github", "GitHub: issues, pull requests, merges, reading repositories, follows",
        "جيت هب: المشكلات وطلبات الدمج وقراءة المستودعات والمتابعة",
        ("github_comment_issue", "github_create_issue", "github_create_pr", "github_follow",
         "github_follow_back", "github_list_issues", "github_merge_pr", "github_read", "github_unfollow"),
        (r"github", r"pull\s+requests?", r"prs?", r"issues?", r"repos?", r"repositor\w*", r"follow\s+back",
         r"unfollow"),
        ("جيت هب", "جيتهب", "قيت هب", "طلب دمج", "مستودع"),
    ),
    _family(
        "code", "git in the workspace (status, diff, commit, branches, push, pull) and lint, format, unit tests",
        "جيت في مساحة العمل (الحالة والفروقات والحفظ والفروع والدفع والسحب) والفحص والتنسيق والاختبارات",
        ("git_checkout", "git_commit", "git_diff", "git_log", "git_merge", "git_pull", "git_push",
         "git_status", "lint_code", "format_code", "run_unit_tests"),
        (r"git", r"commits?", r"branch\w*", r"diff", r"checkout", r"push", r"pull", r"lint\w*", r"format\w*",
         r"unit\s+tests?", r"pytest", r"run\s+(?:the\s+)?tests", r"refactor\w*", r"bugs?", r"code",
         r"function", r"repo"),
        ("جيت", "كومت", "فرع", "الكود", "كود", "اختبار", "برمج", "دالة"),
    ),
    _family(
        "mail", "e-mail: list, read, send, delete, sort and analyse messages",
        "البريد الإلكتروني: عرض الرسائل وقراءتها وإرسالها وحذفها وتصنيفها",
        ("email_accounts", "email_analyze", "email_categorize", "email_delete", "email_get", "email_list",
         "email_send"),
        (r"e-?mails?", r"inbox", r"gmail", r"outlook", r"mailbox", r"mail"),
        ("بريد", "ايميل", "إيميل", "الإيميل", "الايميل", "صندوق الوارد"),
    ),
    _family(
        "calendar", "the calendar: events, meetings, free time",
        "التقويم: المواعيد والاجتماعات والأوقات الفارغة",
        ("create_event", "delete_event", "find_free_slots", "list_events", "update_event"),
        (r"calendar", r"meetings?", r"events?", r"appointments?", r"free\s+(?:time|slots?)", r"agenda"),
        ("تقويم", "اجتماع", "موعد", "مواعيد", "الأجندة"),
    ),
    _family(
        "scheduled", "reminders and scheduled tasks: book, list, change, cancel",
        "التذكيرات والمهام المجدولة: حجز وعرض وتعديل وإلغاء",
        ("schedule_task", "list_scheduled", "edit_scheduled", "cancel_scheduled"),
        (r"remind\w*", r"reminders?", r"schedul\w*", r"every\s+(?:day|morning|evening|week|month|hour)",
         r"daily", r"weekly", r"monthly", r"tomorrow", r"later\s+today", r"cron"),
        ("ذكرني", "ذكّرني", "تذكير", "جدول", "كل يوم", "كل صباح", "كل أسبوع", "بكرة", "باكر", "غداً", "غدا"),
    ),
    _family(
        "research", "deep research: plans, many sources, crawls, digests and a written report",
        "البحث المعمّق: خطة ومصادر كثيرة وزحف على المواقع وملخصات وتقرير مكتوب",
        ("run_research_pipeline", "start_deep_research", "research_readiness", "research_session_status",
         "cancel_research_session", "critique_synthesis_gaps", "list_research_papers",
         "plan_research_queries", "crawl_site", "digest_research_file", "list_research_chunks",
         "read_research_chunk", "summarize_research_file", "synthesize_from_digests"),
        (r"research\w*", r"investigat\w*", r"sources", r"crawl\w*", r"deep\s+dive", r"literature",
         r"survey", r"papers?", r"compare"),
        ("بحث", "ابحث", "مصادر", "دراسة", "تقرير مفصل", "قارن"),
    ),
    _family(
        "browser", "a real web browser: open pages, click, fill forms, screenshots; computer use",
        "متصفح حقيقي: فتح الصفحات والنقر وتعبئة النماذج ولقطات الشاشة",
        ("browser_click", "browser_eval_js", "browser_extract_text", "browser_fill_form",
         "browser_navigate", "browser_screenshot", "computer_use"),
        (r"browser", r"click\w*", r"fill\s+(?:in\s+)?(?:the\s+|a\s+)?form", r"screenshots?", r"log\s*in",
         r"sign\s*in", r"navigate", r"open\s+(?:the\s+)?(?:page|site|website)"),
        ("متصفح", "المتصفح", "اضغط", "لقطة شاشة", "سجل دخول", "افتح الموقع", "افتح الصفحة"),
    ),
    _family(
        "knowledge", "the Knowledge Library: libraries, adding sites and pages, searching them",
        "مكتبة المعرفة: المكتبات وإضافة المواقع والصفحات والبحث فيها",
        ("knowledge_create_library", "knowledge_ingest_site", "knowledge_ingest_url",
         "knowledge_list_libraries", "knowledge_search"),
        (r"knowledge", r"librar\w*", r"ingest\w*"),
        ("المعرفة", "مكتبة"),
    ),
    _family(
        "memory_admin", "managing memory: list, correct, forget, merge or link what Kazma remembers",
        "إدارة الذاكرة: عرض ما تتذكره كاظمه وتصحيحه ونسيانه ودمجه وربطه",
        ("memory_admin", "memory_forget_mentions", "memory_invalidate", "memory_delete_entity",
         "memory_link_entities", "memory_merge_entities", "memory_purge_empty_entities",
         "memory_list_entities", "memory_list_beliefs"),
        (r"forget\w*", r"memor\w*", r"remember\w*", r"what\s+do\s+you\s+know", r"entit\w*", r"facts?",
         r"wrong\s+about\s+me", r"about\s+me"),
        ("انس", "انسى", "تنسى", "ذاكرة", "ذاكرتك", "تتذكر", "تعرف عني", "معلومات عني", "احذف"),
    ),
    _family(
        "vault", "the secret vault: store, read, list or delete a secret",
        "خزنة الأسرار: حفظ سر أو قراءته أو عرضه أو حذفه",
        ("vault_delete", "vault_list", "vault_retrieve", "vault_store"),
        (r"vault", r"secrets?", r"api\s+keys?", r"tokens?", r"passwords?", r"credentials?"),
        ("خزنة", "سر ", "مفتاح", "كلمة السر", "كلمة المرور", "توكن"),
    ),
    _family(
        "swarm", "the swarm and sub-agents: work split across workers in parallel",
        "السرب والوكلاء الفرعيون: تقسيم العمل على عمال بالتوازي",
        ("dispatch_swarm", "check_swarm_task", "spawn_agent", "spawn_agents"),
        (r"swarm", r"workers?", r"in\s+parallel", r"sub-?agents?", r"delegat\w*", r"agents"),
        ("سرب", "السرب", "عمال", "بالتوازي", "وكلاء"),
    ),
    _family(
        "system", "Kazma's own settings, MCP servers, installs, logs and the machine's health",
        "إعدادات كاظمه وخوادم MCP والتثبيت والسجلات وصحة الجهاز",
        ("config_read", "config_save", "mcp_test_server", "mcp_get_prompt", "mcp_list_prompts",
         "mcp_list_resources", "mcp_read_resource", "check_environment", "install_npm_packages",
         "install_python_packages", "get_system_stats", "list_active_processes", "read_system_logs",
         "repository_metrics"),
        (r"config\w*", r"settings?", r"mcp", r"servers?", r"install\w*", r"packages?", r"pip", r"npm",
         r"cpu", r"ram", r"disk", r"process\w*", r"logs?", r"metrics", r"health", r"environment"),
        ("اعدادات", "إعدادات", "الإعدادات", "سيرفر", "خادم", "ثبت", "ثبّت", "حزمة", "سجلات", "المعالج",
         "القرص", "صحة الجهاز"),
    ),
    _family(
        "media", "pictures: make, download or describe an image, UI mockups",
        "الصور: إنشاء صورة أو تنزيلها أو وصفها، ونماذج الواجهات",
        ("generate_image", "download_image", "analyze_image", "analyze_local_image", "generate_ui_mockup"),
        (r"images?", r"pictures?", r"photos?", r"draw\w*", r"logos?", r"mock-?ups?", r"diagrams?", r"png",
         r"jpe?g", r"illustrat\w*", r"icons?"),
        ("صورة", "صوره", "صور", "ارسم", "رسم", "شعار", "لوقو", "لوغو", "أيقونة"),
    ),
    _family(
        "database", "databases: SQL queries and schemas (never Kazma's own stores)",
        "قواعد البيانات: استعلامات SQL والمخططات (عدا مخازن كاظمه)",
        ("execute_db_query", "inspect_db_schema", "sqlite_query"),
        (r"databases?", r"sql\w*", r"postgres\w*", r"queries", r"query", r"schemas?", r"tables?", r"db"),
        ("قاعدة بيانات", "قواعد البيانات", "استعلام"),
    ),
    _family(
        "arabic_tools", "translation, Hijri dates and Arabic diacritics",
        "الترجمة والتاريخ الهجري وتشكيل النص العربي",
        ("arabic_translate", "hijri_convert", "insert_diacritics"),
        (r"translat\w*", r"hijri", r"diacritic\w*", r"tashkeel", r"harakat"),
        ("ترجم", "ترجمة", "هجري", "تشكيل", "شكّل", "حركات"),
    ),
    _family(
        "messaging", "sending a message or notification to a chat app (Telegram, Discord, Slack, WhatsApp)",
        "إرسال رسالة أو تنبيه إلى تطبيق محادثة (تيليجرام وديسكورد وسلاك وواتساب)",
        ("send_message", "dispatch_notification", "send_approval_request"),
        (r"telegram", r"discord", r"slack", r"whats\s?app", r"send\s+(?:me|him|her|them|it|a)", r"notify",
         r"notifications?", r"message\s+(?:me|him|her|them)", r"dm"),
        ("تيليجرام", "تلغرام", "تليجرام", "ديسكورد", "سلاك", "واتس", "أرسل", "ارسل", "ابعث", "نبهني",
         "إشعار", "تنبيه"),
    ),
    _family(
        "skills", "Agent Skills: the installed skills (instructions for a kind of task) and their list; "
        "activate, search, install or remove one",
        "مهارات الوكيل: المهارات المثبتة (تعليمات لنوع من المهام) وقائمتها، وتفعيل مهارة أو البحث عنها "
        "أو تثبيتها أو إزالتها",
        ("activate_skill", "list_agent_skills", "install_agent_skill", "uninstall_agent_skill",
         "search_agent_skills"),
        # And an installed skill's own name (:func:`_names_a_skill`).
        (r"skills?", r"agentskills"),
        ("مهارة", "مهارات", "المهارة", "المهارات"),
    ),
    _family(
        "kazma", "how Kazma itself works: surfaces, settings, slash commands, approval cards, "
        "troubleshooting (a guide, no tools)",
        "كيف تعمل كاظمه نفسها: الواجهات والإعدادات وأوامر الشرطة وبطاقات الموافقة وحل المشكلات (دليل بلا أدوات)",
        (),  # product_knowledge.family_guide("kazma")
        # "kazma" as a word, not inside a name ("kazma-live-test.md", "kazma_core").
        (r"(?<![-_./\\])kazma(?![-_./\\]\w)", r"slash\s+commands?", r"restart\w*", r"troubleshoot\w*",
         r"approval\s+cards?", r"yolo",
         r"sidebar", r"tui", r"web\s+ui", r"who\s+are\s+you", r"what\s+can\s+you\s+do",
         r"your\s+(?:features|commands|settings)", r"switch\s+(?:the\s+)?model"),
        # Whole phrases: Arabic words take prefixes, so a short one is inside
        # other words ("من انت" is in "من انتاج").
        (*ARABIC_NAME_INPUTS, "مين انت", "منو انت", "من تكون", "وش تقدر تسوي", "شنو تقدر تسوي",
         "ماذا تستطيع", "إعادة تشغيل", "اعادة تشغيل", "ريستارت", "بطاقة الموافقة", "بطاقات الموافقة",
         "أوامر الشرطة"),
    ),
)}

#: The intent engine's acts (``agent.intent.types.ActKind`` values) and the
#: family each one needs.
ACT_FAMILIES: dict[str, tuple[str, ...]] = {
    "document_generate": ("office",),
    "document_intel": ("documents",),
    "research": ("research",),
    "research_deep": ("research",),
    "swarm": ("swarm",),
    "code_exec": ("code",),
    "remind": ("scheduled",),
    "analysis": ("database",),
}

#: Office files an attachment may be (by its name's ending): the office family.
_OFFICE_ENDINGS = (".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".odt", ".ods", ".csv")

_FAMILY_OF: dict[str, str] = {name: f.key for f in FAMILIES.values() for name in f.tools}

_WORDS_EN: dict[str, re.Pattern[str]] = {
    f.key: re.compile(r"\b(?:" + "|".join(f.words_en) + r")\b", re.IGNORECASE)
    for f in FAMILIES.values() if f.words_en
}

#: The Arabic twin of :data:`_WORDS_EN`: plain substrings, read in the same pass.
_WORDS_AR: dict[str, tuple[str, ...]] = {f.key: f.words_ar for f in FAMILIES.values() if f.words_ar}

#: How many of the latest user messages are read for a family's words.
RECENT_USER_MESSAGES = 3


def family_of(tool_name: str) -> str | None:
    """The family *tool_name* belongs to, or None for a core (or unknown) tool."""
    return _FAMILY_OF.get(str(tool_name or ""))


def _text(message: Any) -> str:
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        return " ".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return str(content or "")


def families_named(text: str) -> set[str]:
    """The families whose work *text* names, in English or Arabic."""
    from kazma_core.agent.research_policy import is_research_intent
    from kazma_core.documents.chat_reach import names_my_documents

    t = str(text or "")
    if not t.strip():
        return set()
    found = {key for key, pattern in _WORDS_EN.items() if pattern.search(t)}
    found |= {key for key, words in _WORDS_AR.items() if any(w in t for w in words)}
    if names_my_documents(t):
        found.add("documents")
    if is_research_intent(t):
        found.add("research")
    return found


def _tool_call_names(message: dict[str, Any]) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        fn = call.get("function") if isinstance(call.get("function"), dict) else {}
        name = str(call.get("name") or fn.get("name") or "")
        args = call.get("args", call.get("arguments", fn.get("arguments")))
        out.append((name, args))
    return out


def _loader_family(args: Any) -> str | None:
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (ValueError, TypeError):
            return None
    if isinstance(args, dict):
        key = str(args.get("family") or "").strip()
        return key if key in FAMILIES else None
    return None


def _families_in_text(text: str) -> set[str]:
    """Families whose tools a text names by their exact name (a skill's body)."""
    return {fam for name, fam in _FAMILY_OF.items() if name in text}


def _families_used(messages: Iterable[Any]) -> set[str]:
    """Families the chat already used, loaded with ``use_tools``, or that an
    activated Agent Skill names."""
    found: set[str] = set()
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role == "assistant":
            for name, args in _tool_call_names(message):
                if name == LOADER:
                    fam = _loader_family(args)
                    if fam:
                        found.add(fam)
                elif name in _FAMILY_OF:
                    found.add(_FAMILY_OF[name])
        elif role == "tool" and str(message.get("name") or "") == "activate_skill":
            found |= _families_in_text(_text(message))
        elif role == "system" and _text(message).lstrip().startswith("[ACTIVE AGENT SKILL:"):
            found |= _families_in_text(_text(message))
    return found


def _attachment_families(attachments: Iterable[Any]) -> set[str]:
    """A picture the person sent brings the media family, an office file the
    office family (``turn_input.extract_active_attachments``' items)."""
    found: set[str] = set()
    for item in attachments or ():
        if not isinstance(item, dict):
            continue
        name = str(item.get("filename") or item.get("path") or item.get("name") or "").lower()
        if str(item.get("kind") or "") == "image":
            found.add("media")
        elif name.endswith(_OFFICE_ENDINGS):
            found.add("office")
    return found


def _skill_pattern(name: str) -> re.Pattern[str] | None:
    """A skill's name as a person writes it: whole, any case, its hyphens
    or underscores as spaces too (``frontend-design``, "frontend design")."""
    words = [w for w in re.split(r"[-_\s]+", str(name or "").strip()) if w]
    if not words or len("".join(words)) < 3:
        return None
    return re.compile(r"(?<![\w-])" + r"[-_\s]+".join(re.escape(w) for w in words) + r"(?![\w-])",
                      re.IGNORECASE)


def _names_a_skill(text: str, skill_names: Iterable[str]) -> bool:
    """Whether *text* names one of the installed skills (*skill_names*:
    ``agent_skills.catalog.catalog_names`` of the base prompt)."""
    t = str(text or "")
    if not t.strip():
        return False
    return any(p is not None and p.search(t) for p in map(_skill_pattern, skill_names or ()))


def _families_for_turn(*, user_text: str, messages: Iterable[Any] = (), acts: Iterable[str] = (),
                      attachments: Iterable[Any] = (), skill_names: Iterable[str] = ()) -> set[str]:
    """Every family this call is offered (see the module docstring)."""
    msgs = [m for m in (messages or []) if isinstance(m, dict)]
    recent = [_text(m) for m in msgs if m.get("role") == "user"][-RECENT_USER_MESSAGES:]
    wanted = families_named(user_text)
    for text in recent:
        wanted |= families_named(text)
    names = tuple(skill_names or ())
    if names and any(_names_a_skill(text, names) for text in (user_text, *recent)):
        wanted.add("skills")
    wanted |= _families_used(msgs)
    for act in acts or ():
        wanted.update(ACT_FAMILIES.get(str(act), ()))
    wanted |= _attachment_families(attachments)
    notes = [_text(m).lstrip() for m in msgs if m.get("role") == "system"]
    if any(n.startswith('<kazma:data source="ide_context"') for n in notes):
        wanted.add("code")
    # The turn's documents note (documents.chat_reach): its tools come with it.
    if any(n.startswith('<kazma:data source="documents"') for n in notes):
        wanted.add("documents")
    return wanted


def _name(definition: Any) -> str:
    if not isinstance(definition, dict):
        return ""
    return str((definition.get("function") or {}).get("name") or definition.get("name") or "")


@dataclass(frozen=True)
class TurnOffer:
    """What one model call is offered: its tool definitions, and the guide
    note of the offered families that have a guide (None when none has)."""

    definitions: list[dict[str, Any]]
    guide_note: str | None


def offer_for_turn(definitions: list[dict[str, Any]], *, user_text: str, messages: Iterable[Any] = (),
                   acts: Iterable[str] = (), attachments: Iterable[Any] = (),
                   skill_names: Iterable[str] = ()) -> TurnOffer:
    """*definitions* as this call offers them -- the core, the families the
    turn needs, and the loader while any family is held back (never without
    it) -- and the guides of the offered families.

    A family's guide comes with its tools: a family whose every tool is off
    or not this space's has no guide either. A family with no tools (the
    ``kazma`` guide) is offered when the turn wants it."""
    from kazma_core.product_knowledge import GUIDED_FAMILIES, guides_note

    wanted = _families_for_turn(user_text=user_text, messages=messages, acts=acts, attachments=attachments,
                                skill_names=skill_names)
    kept: list[dict[str, Any]] = []
    held: set[str] = {key for key, f in FAMILIES.items() if not f.tools and key not in wanted}
    offered_families: set[str] = {key for key, f in FAMILIES.items() if not f.tools and key in wanted}
    loader: dict[str, Any] | None = None
    for definition in definitions or []:
        name = _name(definition)
        if name == LOADER:
            loader = definition
            continue
        fam = _FAMILY_OF.get(name)
        if fam is None or fam in wanted:
            kept.append(definition)
            if fam is not None:
                offered_families.add(fam)
        else:
            held.add(fam)
    if held and loader is not None:
        kept.append(loader)
    if held:
        logger.debug("[tool_offer] offered families=%s held back=%s", sorted(wanted), sorted(held))
    note = guides_note(key for key in GUIDED_FAMILIES if key in offered_families)
    return TurnOffer(kept, note)


def loader_description() -> str:
    """``use_tools``'s description: what it does and every family in a line."""
    lines = [
        "Offer a family of tools that is not in your current tool list; they are yours "
        "from your next step in this turn, with the family's guide. Only some families are "
        "offered on each call, to keep calls small. Call this when the work needs a tool "
        "you do not have, instead of telling the person you cannot, and `kazma` before "
        "explaining how Kazma itself works. Families:",
    ]
    lines += [f"- {f.key}: {f.en}" for f in FAMILIES.values()]
    return "\n".join(lines)


def use_tools_answer(family: str) -> str:
    """``use_tools``'s answer (blocking: the switches are a settings read).

    Raises :class:`~kazma_core.agent.tool_refusal.RefusedBeforeEffect` for a
    family that does not exist, naming the ones that do."""
    from kazma_core.agent.tool_refusal import RefusedBeforeEffect
    from kazma_core.product_knowledge import GUIDED_FAMILIES
    from kazma_core.skills.switches import offered

    key = str(family or "").strip().lower()
    chosen = FAMILIES.get(key)
    if chosen is None:
        raise RefusedBeforeEffect(
            f"Error: no tool family named {family!r}. The families: {', '.join(FAMILIES)}."
        )
    guide = " Its guide is in your instructions from then on." if key in GUIDED_FAMILIES else ""
    if not chosen.tools:
        return f"The {key} guide is in your instructions from your next step in this turn. Read it there."
    # The list a model call is given (switches, and the space's tools): the
    # same answer the next step's offer gets.
    on = sorted(_name(d) for d in offered([{"type": "function", "function": {"name": n}}
                                           for n in sorted(chosen.tools)]))
    off = sorted(set(chosen.tools) - set(on))
    if not on:
        return (f"The {key} tools are not available here ({', '.join(off)}): switched off on "
                "this install, or not part of this space. Say so to the person.")
    answer = (f"The {key} tools are offered from your next step in this turn: {', '.join(on)}. "
              f"Call the one the work needs.{guide}")
    if off:
        answer += f" Not available here: {', '.join(off)}."
    return answer
