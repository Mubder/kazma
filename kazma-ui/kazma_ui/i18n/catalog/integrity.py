"""Tools at Windows' Low integrity level (``kazma_core.security.low_integrity``):
the refusals a runner gives, the security report's check and the open
problem. ``{tool}`` is a tool's name, ``{folders}`` folders as written."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "integrity.refused.unreadable": {
        "en": "{tool} did not run: Kazma could not read its switch for running tools at Windows' "
              "Low integrity level (security.tool_integrity), and it never runs them at its own "
              "level instead. Nothing was changed. Try again in a moment.",
        "ar": "لم يعمل {tool}: تعذّر على كاظمه قراءة مفتاح تشغيل الأدوات بمستوى السلامة "
              "المنخفض في Windows (security.tool_integrity)، وهي لا تشغّلها بمستواها هي بدلاً من "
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
        "en": "{tool} did not run: its temporary folder could not be marked for a tool at Low "
              "integrity ({folders}: {reason}). Nothing was changed.",
        "ar": "لم يعمل {tool}: تعذّر تعليم مجلده المؤقت لأداة بمستوى السلامة "
              "المنخفض ({folders}: {reason}). لم يتغيّر شيء.",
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
        "ar": "تعمل الأدوات بمستوى سلامة كاظمه نفسها (security.tool_integrity متوقف): لا يمنعها "
              "من تثبيت كاظمه إلا فحوص كاظمه نفسها.",
    },
    "integrity.check.on": {
        "en": "Tools run at Windows' Low integrity level: Windows refuses them every write to "
              "Kazma's install, whatever their code does. Marked folders: {folders}.",
        "ar": "تعمل الأدوات بمستوى السلامة المنخفض في Windows: يرفض Windows كل كتابة منها في "
              "تثبيت كاظمه مهما فعلت شيفرتها. المجلدات المُعلَّمة: {folders}.",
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
        "ar": "الاختبار: رُفضت كتابة عملية فرعية بالمستوى المنخفض في ملف مزروع بمستوى كاظمه، "
              "واستطاعت الكتابة في مجلد مُعلَّم.",
    },
    "integrity.check.probe_failed": {
        "en": "Probe failed: {reason}",
        "ar": "فشل الاختبار: {reason}",
    },
    "integrity.probe.wrote_up": {
        "en": "a Low-integrity child wrote to a file at Kazma's level",
        "ar": "كتبت عملية فرعية بالمستوى المنخفض في ملف بمستوى كاظمه",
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
        "en": "Keep the workspace in the projects folder, outside Kazma's folder, run `kazma setup "
              "integrity`, then `kazma setup integrity --on`.",
        "ar": "أبقِ مساحة العمل في مجلد المشاريع خارج مجلد كاظمه، وشغّل `kazma setup integrity`، ثم "
              "`kazma setup integrity --on`.",
    },
    "integrity.check.mismatch": {
        "en": "This machine's marker says Kazma's tools run at Low integrity, but the switch "
              "security.tool_integrity reads off, absent or unreadable (a restore from before it, "
              "a settings store that fell back, or a change behind setup's back). Every tool is "
              "refused until they agree.",
        "ar": "تقول علامة هذا الجهاز إن أدوات كاظمه تعمل بمستوى السلامة المنخفض، لكن المفتاح "
              "security.tool_integrity يُقرأ متوقفًا أو غائبًا أو تتعذّر قراءته (استعادة من قبله، أو "
              "مخزن إعدادات رجع إلى بديل، أو تغيير من خلف أداة الإعداد). تُرفض كل أداة حتى يتفقا.",
    },
    "integrity.check.secrets_open": {
        "en": "Low-integrity tools can read these secrets of Kazma's: {folders}.",
        "ar": "تستطيع الأدوات بالمستوى المنخفض قراءة أسرار كاظمه هذه: {folders}.",
    },
    "integrity.refused.mismatch": {
        "en": "{tool} did not run: this machine's marker says Kazma's tools run at Windows' Low "
              "integrity level, but the switch security.tool_integrity does not read on. It never "
              "runs a tool at its own level instead. Run `kazma setup integrity --check`. Nothing "
              "was changed.",
        "ar": "لم يعمل {tool}: تقول علامة هذا الجهاز إن أدوات كاظمه تعمل بمستوى السلامة المنخفض في "
              "Windows، لكن المفتاح security.tool_integrity لا يُقرأ مفعّلًا. ولا تشغّل أداة بمستواها هي "
              "بدلاً من ذلك. شغّل `kazma setup integrity --check`. لم يتغيّر شيء.",
    },
    "integrity.refused.peer": {
        "en": "Refused: this request comes from a program below Kazma's own integrity level on "
              "this computer (one of its tools at Low integrity).",
        "ar": "مرفوض: يأتي هذا الطلب من برنامج على هذا الحاسوب بمستوى سلامة أدنى من مستوى كاظمه "
              "(إحدى أدواتها بالمستوى المنخفض).",
    },
    "integrity.refused.git": {
        "en": "This project's git configuration names a program git would run ({settings}). Kazma's "
              "tools run at Low integrity and can write this project, so git at Kazma's own level "
              "does not run it: remove it from .git/config, then try again.",
        "ar": "يسمّي إعداد git لهذا المشروع برنامجًا سيشغّله git ({settings}). تعمل أدوات كاظمه بمستوى "
              "السلامة المنخفض وتستطيع الكتابة في هذا المشروع، فلا يشغّله git بمستوى كاظمه: احذفه من "
              ".git/config ثم حاول مرة أخرى.",
    },
    "integrity.probe.read_up": {
        "en": "a Low-integrity child could read {folders}",
        "ar": "استطاعت عملية فرعية بالمستوى المنخفض قراءة {folders}",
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
        "en": "Windows did not refuse a Low-integrity tool's write or read",
        "ar": "لم يرفض Windows كتابة أو قراءة أداة بالمستوى المنخفض",
    },
    "integrity.problem.mismatch_title": {
        "en": "Tools at Low integrity: the switch reads off on a machine set up for them",
        "ar": "الأدوات بالمستوى المنخفض: المفتاح يُقرأ متوقفًا على جهاز مُعدّ لها",
    },
    "integrity.problem.secrets_title": {
        "en": "Low-integrity tools can read a secret of Kazma's",
        "ar": "تستطيع الأدوات بالمستوى المنخفض قراءة سرٍّ من أسرار كاظمه",
    },
}
