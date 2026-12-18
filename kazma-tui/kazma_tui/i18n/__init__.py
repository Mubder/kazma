"""Terminal additions to the web catalog, keyed by purpose."""
from __future__ import annotations

import logging

from kazma_ui.i18n import t
from textual._context import active_app

logger = logging.getLogger(__name__)

CATALOG = {
    "swarm.usage": ("/swarm status · /swarm list · /swarm <task>", "/swarm status · /swarm list · /swarm <مهمة>"),
    "swarm.config": ("View swarm configuration on the web (/swarm).", "اعرض إعدادات السرب على الويب (/swarm)."),
    "swarm.workers": ("Workers · {count}", "العاملون · {count}"),
    "swarm.dispatch": ("Sending task to the swarm…", "جارٍ إرسال المهمة إلى السرب…"),
    "swarm.sent": ("Task submitted. Follow progress at /swarm.", "أُرسلت المهمة. تابع التقدّم في /swarm."),
    "gate.web": ("Review this request in web Chat (/chat).", "راجع هذا الطلب في محادثة الويب (/chat)."),
    "gate.expired": ("This request is no longer pending.", "لم يعد هذا الطلب معلّقًا."),
    "gate.thread": ("Chat", "المحادثة"),
    "gate.tool": ("Tool", "الأداة"),
    "gate.args": ("Arguments", "المعاملات"),
    "gate.failed": ("Could not verify the decision.", "تعذّر التحقّق من القرار."),
    "theme.help": ("Use :theme with one of {names}", "استخدم ‎:theme مع أحد الخيارات {names}"),
    "theme.changed": ("Theme changed to {name}", "تغيّر المظهر إلى {name}"),
    "theme.error": ("Could not apply the theme.", "تعذّر تطبيق المظهر."),
    "docs.title": ("Title", "العنوان"),
    "docs.state": ("State", "الحالة"),
    "docs.choose": ("Choose a document to preview", "اختر مستندًا لمعاينته"),
    "docs.web": ("Open Documents on the web (/documents).", "افتح المستندات على الويب (/documents)."),
    "docs.none": ("No documents yet.", "لا توجد مستندات بعد."),
    "docs.empty": ("No preview text.", "لا يوجد نص للمعاينة."),
    "swarm.active": ("Active tasks", "المهام الجارية"),
    "swarm.none": ("No active tasks", "لا توجد مهام جارية"),
    "swarm.local": ("Local events only. See server activity at /swarm.", "الأحداث المحلية فقط. نشاط الخادم في /swarm."),
    "swarm.report": ("Report · {status} ({ms} ms)", "تقرير · {status} ({ms} مللي ثانية)"),
    "swarm.unavailable": ("Swarm unavailable. Check /swarm.", "السرب غير متاح. راجع /swarm."),
    "turn.recover": ("Check the reply or continue in web Chat (/chat).", "تحقّق من الرد أو تابع في محادثة الويب (/chat)."),
    "turn.wait": ("Waiting for a decision in web Chat (/chat).", "بانتظار قرار في محادثة الويب (/chat)."),
    "turn.draft": ("Draft", "مسودة"),
    "turn.partial": ("Incomplete reply", "رد غير مكتمل"),
    "turn.failed": ("The turn failed.", "تعذّر إكمال الرد."),
    "turn.empty": ("No answer was returned.", "لم يصل رد."),
    "turn.input": ("Message · Enter to send · / for commands", "رسالة · Enter للإرسال · / للأوامر"),
    "turn.banner": ("Chat · / for commands · Ctrl+P for the palette", "المحادثة · / للأوامر · Ctrl+P لقائمة الأوامر"),
    "turn.busy": ("Wait for the current reply or use /stop.", "انتظر الرد الحالي أو استخدم /stop."),
    "turn.user": ("You", "أنت"),
    "turn.system": ("System", "النظام"),
}


def language() -> str:
    app = active_app.get(None)
    return getattr(getattr(app, "theme_manager", None), "language", "en")


def word(key: str, *, lang: str = "", **values: object) -> str:
    code = lang or language()
    if key in CATALOG:
        return CATALOG[key][code == "ar"].format(**values)
    return t(key, lang=code, **values)


def handoff(key: str) -> str:
    return "  ·  ".join(word(key, lang=lang) for lang in ("en", "ar"))
