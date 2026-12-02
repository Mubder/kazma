"""Tools at Windows' Low integrity level (``kazma_core.security.low_integrity``):
the refusals a runner gives, the security report's check and the open
problem. ``{tool}`` is a tool's name, ``{folders}`` folders as written."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "integrity.refused.unreadable": {
        "en": "{tool} did not run: Kazma could not read its switch for running tools at Windows' "
              "Low integrity level (security.tool_integrity), and it never runs them at its own "
              "level instead. Nothing was changed. Try again in a moment.",
        "ar": "لم يعمل {tool}: تعذّر على Kazma قراءة مفتاح تشغيل الأدوات بمستوى السلامة "
              "المنخفض في Windows (security.tool_integrity)، وهو لا يشغّلها بمستواه هو بدلاً من "
              "ذلك. لم يتغيّر شيء. حاول مرة أخرى بعد قليل.",
    },
    "integrity.refused.unlabelled": {
        "en": "{tool} did not run: on this install tools run at Windows' Low integrity level, and "
              "these folders are not marked for them: {folders}. Run `kazma setup integrity` to "
              "mark them (or turn security.tool_integrity off). Nothing was changed.",
        "ar": "لم يعمل {tool}: تعمل الأدوات في هذا التثبيت بمستوى السلامة المنخفض في Windows، "
              "وهذه المجلدات غير مُعلَّمة لها: {folders}. شغّل `kazma setup integrity` لتعليمها "
              "(أو أوقف security.tool_integrity). لم يتغيّر شيء.",
    },
    "integrity.refused.scratch": {
        "en": "{tool} did not run: its temporary folder {folders} could not be marked for a tool "
              "at Low integrity ({reason}). Nothing was changed.",
        "ar": "لم يعمل {tool}: تعذّر تعليم مجلده المؤقت {folders} لأداة بمستوى السلامة "
              "المنخفض ({reason}). لم يتغيّر شيء.",
    },
    "integrity.refused.no_python": {
        "en": "{tool} did not run: the Python that starts tools at Low integrity was not found "
              "({folders}). Nothing was changed.",
        "ar": "لم يعمل {tool}: لم يُعثر على Python الذي يشغّل الأدوات بمستوى السلامة المنخفض "
              "({folders}). لم يتغيّر شيء.",
    },
    # ── The security report's check ──────────────────────────────────────
    "integrity.check.unsupported": {
        "en": "Tools at Low integrity are a Windows protection; this system has no integrity "
              "levels, so the switch does nothing here.",
        "ar": "تشغيل الأدوات بمستوى السلامة المنخفض حماية خاصة بـ Windows؛ لا توجد مستويات "
              "سلامة في هذا النظام، فلا أثر للمفتاح هنا.",
    },
    "integrity.check.off": {
        "en": "Tools run at Kazma's own integrity level (security.tool_integrity is off): only "
              "Kazma's own checks keep them out of its install.",
        "ar": "تعمل الأدوات بمستوى سلامة Kazma نفسه (security.tool_integrity متوقف): لا يمنعها "
              "من تثبيت Kazma إلا فحوص Kazma نفسه.",
    },
    "integrity.check.on": {
        "en": "Tools run at Windows' Low integrity level: Windows refuses them every write to "
              "Kazma's install, whatever their code does. Marked folders: {folders}.",
        "ar": "تعمل الأدوات بمستوى السلامة المنخفض في Windows: يرفض Windows كل كتابة منها في "
              "تثبيت Kazma مهما فعلت شيفرتها. المجلدات المُعلَّمة: {folders}.",
    },
    "integrity.check.unmarked": {
        "en": "These folders lost their Low mark, so tools that work in them are refused: "
              "{folders}.",
        "ar": "فقدت هذه المجلدات علامة المستوى المنخفض، فتُرفض الأدوات التي تعمل فيها: "
              "{folders}.",
    },
    "integrity.check.probe_ok": {
        "en": "Probe: a Low-integrity child was refused a write to a planted file at Kazma's "
              "level and could write in a marked folder.",
        "ar": "الاختبار: رُفضت كتابة عملية فرعية بالمستوى المنخفض في ملف مزروع بمستوى Kazma، "
              "واستطاعت الكتابة في مجلد مُعلَّم.",
    },
    "integrity.check.probe_failed": {
        "en": "Probe failed: {reason}",
        "ar": "فشل الاختبار: {reason}",
    },
    "integrity.probe.wrote_up": {
        "en": "a Low-integrity child wrote to a file at Kazma's level",
        "ar": "كتبت عملية فرعية بالمستوى المنخفض في ملف بمستوى Kazma",
    },
    "integrity.probe.low_refused": {
        "en": "a Low-integrity child could not write in a marked folder",
        "ar": "لم تستطع عملية فرعية بالمستوى المنخفض الكتابة في مجلد مُعلَّم",
    },
    "integrity.probe.not_started": {
        "en": "the Low-integrity child did not start ({detail})",
        "ar": "لم تبدأ العملية الفرعية بالمستوى المنخفض ({detail})",
    },
    "integrity.check.fix_off": {
        "en": "Move the workspace out of Kazma's folder, run `kazma setup integrity`, then "
              "`kazma setup integrity --on`.",
        "ar": "انقل مساحة العمل خارج مجلد Kazma، وشغّل `kazma setup integrity`، ثم "
              "`kazma setup integrity --on`.",
    },
    "integrity.check.fix": {
        "en": "Run `kazma setup integrity` to mark the folders again.",
        "ar": "شغّل `kazma setup integrity` لتعليم المجلدات من جديد.",
    },
    "integrity.check.keep": {
        "en": "Nothing to do.",
        "ar": "لا شيء يلزم.",
    },
    # ── The open problem ─────────────────────────────────────────────────
    "integrity.problem.title": {
        "en": "Tools at Low integrity cannot run in every folder",
        "ar": "لا تعمل الأدوات بالمستوى المنخفض في كل المجلدات",
    },
    "integrity.problem.probe_title": {
        "en": "Windows did not refuse a Low-integrity tool's write",
        "ar": "لم يرفض Windows كتابة أداة بالمستوى المنخفض",
    },
}
