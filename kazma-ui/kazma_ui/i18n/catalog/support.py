"""The problem report: the ``?`` beside the bell and "Report this"."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "support.report_title": {"en": "Report a problem", "ar": "الإبلاغ عن مشكلة"},
    # /report on a member's chat (2026-12-05): a report carries the install's
    # diagnostics, so only the admin sends one.
    "support.report_admin_only": {
        "en": "Problem reports are sent by the admin of this Kazma. Tell them what happened.",
        "ar": "يرسل مسؤول Kazma هذا تقارير المشكلات. أخبره بما حدث.",
    },
    "support.report_intro": {
        "en": "Tell us what happened. Kazma adds what helps us understand it and nothing private: no "
              "memories, documents, settings or keys, no chat unless you tick it, and home folders, emails and "
              "IP addresses are taken out. You see all of it before it is sent.",
        "ar": "أخبرنا بما حدث. يضيف Kazma ما يساعدنا على فهمه ولا شيء خاصًّا: لا ذكريات ولا مستندات "
              "ولا إعدادات ولا مفاتيح، ولا محادثة إلا إن اخترتها، وتُحذف مجلدات المستخدم والبريد الإلكتروني وعناوين IP. "
              "ترى كل ذلك قبل الإرسال.",
    },
    "support.note_label": {"en": "What happened?", "ar": "ماذا حدث؟"},
    "support.note_placeholder": {
        "en": "What you did, what you expected, what happened instead.",
        "ar": "ما الذي فعلته، وما الذي توقعته، وما الذي حدث بدلًا منه.",
    },
    "support.show": {"en": "Show what will be sent", "ar": "اعرض ما سيُرسل"},
    "support.preparing": {"en": "Preparing the report…", "ar": "جارٍ إعداد التقرير…"},
    "support.preview_label": {"en": "This is the whole report", "ar": "هذا هو التقرير كاملًا"},
    "support.send": {"en": "Send", "ar": "إرسال"},
    "support.sending": {"en": "Sending…", "ar": "جارٍ الإرسال…"},
    # Where it went, said every time (2026-12-04: "Sent" said not to whom).
    "support.sent": {
        "en": "Sent to Kazma's developers ({host}). Your report's number is {id}: mention it if you write to us.",
        "ar": "أُرسل إلى مطوّري Kazma ({host}). رقم تقريرك {id}: اذكره إن راسلتنا.",
    },
    "support.sent_to": {
        "en": "Sent to {host}. Your report's number is {id}: mention it if you write to them.",
        "ar": "أُرسل إلى {host}. رقم تقريرك {id}: اذكره إن راسلتهم.",
    },
    "support.saved": {
        "en": "Not sent ({why}). It is saved at {path}: you can attach it to a GitHub issue.",
        "ar": "لم يُرسل ({why}). حُفظ في {path}: يمكنك إرفاقه في بلاغ على GitHub.",
    },
    "support.failed": {
        "en": "The report could not be made. Try again, or run kazma report in a terminal.",
        "ar": "تعذّر إعداد التقرير. حاول مرة أخرى، أو شغّل kazma report في الطرفية.",
    },
    "support.expired": {
        "en": "This report is no longer kept for sending. Show it again, then send it.",
        "ar": "لم يعد هذا التقرير محفوظًا للإرسال. اعرضه مرة أخرى ثم أرسله.",
    },
    "support.report_this": {"en": "Report this", "ar": "أبلغ عن هذا"},
    "support.include_chat": {
        "en": "Include this chat's last 10 messages (they are shown below before anything is sent)",
        "ar": "أرفق آخر 10 رسائل من هذه المحادثة (تظهر أدناه قبل أن يُرسل أي شيء)",
    },
    "support.save_file": {"en": "Save to file", "ar": "احفظ في ملف"},
    "support.failed_turn": {
        "en": "A chat turn failed or ended without an answer.",
        "ar": "فشل دور في المحادثة أو انتهى دون إجابة.",
    },
    "support.stuck_work": {"en": "Stuck or failed work: {title}", "ar": "عمل متعثر أو فاشل: {title}"},
    "support.error_report": {"en": "Report", "ar": "أبلغ"},
    "support.report_footer": {"en": "Something wrong? Report it", "ar": "هناك خطأ؟ أبلغ عنه"},
    "settings.report_url_title": {"en": "Problem reports", "ar": "بلاغات المشكلات"},
    "settings.report_url_label": {"en": "Where problem reports go", "ar": "وجهة بلاغات المشكلات"},
    "settings.report_url_hint": {
        "en": "Kazma's own private inbox by default. Empty: reports are only saved on this computer "
              "(in the data folder's problem_reports), for you to attach to a GitHub issue.",
        "ar": "صندوق Kazma الخاص افتراضيًا. إذا تُرك فارغًا: تُحفظ البلاغات على هذا الجهاز فقط "
              "(في المجلد problem_reports داخل مجلد البيانات)، لترفقها في بلاغ على GitHub.",
    },
    "settings.report_url_saved": {"en": "Saved: where problem reports go", "ar": "حُفظت وجهة بلاغات المشكلات"},
    # Where reports go now (problem_report.destination), under the field.
    "settings.report_url_goes_developers": {
        "en": "Problem reports now go to Kazma's developers ({host}).",
        "ar": "تذهب بلاغات المشكلات الآن إلى مطوّري Kazma ({host}).",
    },
    "settings.report_url_goes_elsewhere": {
        "en": "Problem reports now go to {host}, not to Kazma's developers.",
        "ar": "تذهب بلاغات المشكلات الآن إلى {host}، لا إلى مطوّري Kazma.",
    },
    "settings.report_url_goes_none": {
        "en": "Problem reports are now only saved on this computer: none is sent.",
        "ar": "تُحفظ بلاغات المشكلات الآن على هذا الجهاز فقط: لا يُرسل أيّ منها.",
    },
    "settings.report_url_goes_not_https": {
        "en": "This address is not https, so problem reports are only saved on this computer.",
        "ar": "هذا العنوان ليس https، لذا تُحفظ بلاغات المشكلات على هذا الجهاز فقط.",
    },
}
