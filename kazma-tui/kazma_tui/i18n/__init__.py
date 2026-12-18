"""Terminal additions to the web catalog, keyed by purpose."""
from __future__ import annotations

import logging

from kazma_ui.i18n import t
from textual._context import active_app

logger = logging.getLogger(__name__)

CATALOG = {
    "cmd.console": ("Command · theme, tab, help, q", "أمر · theme, tab, help, q"),
    "cmd.tabs": ("Choose a tab · {tabs}", "اختر علامة تبويب · {tabs}"),
    "cmd.console_help": ("Commands · :tab 1–8 · :theme · :clear · :toggle hc · :quit", "الأوامر · :tab 1–8 · :theme · :clear · :toggle hc · :quit"),
    "cmd.switch": ("Opened {name}", "فُتحت علامة التبويب {name}"),
    "refresh.failure": ("Some panels could not reload.", "تعذّر تحديث بعض اللوحات."),
    "mem.failed": ("Memory unavailable", "الذاكرة غير متاحة"),
    "mem.search_failed": ("Search failed", "تعذّر البحث"),
    "usage.context": ("Configured window · {size} tokens\nCurrent occupancy unavailable.", "حجم السياق المحدّد · {size} رمزًا\nالاستخدام الحالي غير متاح."),
    "usage.billed": ("Billed tokens · {tokens} · Messages · {count}", "الرموز المحتسبة · {tokens} · عدد الرسائل · {count}"),
    "usage.cost": ("Total cost · ${amount}", "التكلفة الإجمالية · ${amount}"),
    "usage.missing": ("Usage unavailable.", "بيانات الاستخدام غير متاحة."),
    "server.offline": ("Server unavailable", "الخادم غير متاح"),
    "server.online": ("Server online", "الخادم متصل"),
    "server.check": ("Checking server…", "جارٍ التحقّق من الخادم…"),
    "server.degraded": ("Server degraded", "الخادم يعمل جزئيًا"),
    "server.tokens": ("Tokens · {n}", "الرموز · {n}"),
    "server.nomodel": ("No model", "لا يوجد نموذج"),
    "metric.rpm": ("Local traces/min", "التتبّعات المحلية في الدقيقة"),
    "metric.latency": ("Worker latency (ms)", "زمن استجابة العامل (مللي ثانية)"),
    "metric.health": ("This TUI · CPU/Mem", "الطرفية · المعالج والذاكرة"),
    "metric.vram": ("This TUI · VRAM", "الطرفية · ذاكرة الرسومات"),
    "metric.error": ("Worker errors (%)", "أخطاء العاملين (%)"),
    "metric.agents": ("Workers", "العاملون"),
    "metric.uptime": ("Terminal uptime", "مدة تشغيل الطرفية"),
    "metric.provider": ("Configured provider", "المزوّد المحدّد"),
    "metric.tokens": ("Local trace tokens · total", "إجمالي الرموز في التتبّعات المحلية"),
    "opt.memory.enabled": ("Enable RAG memory", "تفعيل ذاكرة الاسترجاع"),
    "opt.memory.per_turn_retrieval": ("Per-turn memory retrieval", "استرجاع الذاكرة في كل دور"),
    "opt.memory.auto_store": ("Auto-store durable facts", "حفظ الحقائق الدائمة تلقائيًا"),
    "opt.memory.consolidation.enabled": ("Memory consolidator (librarian)", "دمج الذكريات"),
    "opt.memory.consolidation.use_llm": ("Consolidator use LLM", "استخدام النموذج لدمج الذكريات"),
    "opt.memory.v2.use_new_stack": ("V2 cognitive stack (use_new_stack)", "منظومة الذاكرة الثانية"),
    "opt.memory.v2.skip_llm_if_heuristic_extracted": ("V2 skip LLM if heuristic extracted", "تخطّي النموذج عند نجاح الاستخراج بالقواعد"),
    "opt.cost.breaker_enabled": ("Enable cost breaker", "تفعيل حدّ التكلفة"),
    "opt.safety.hitl_enabled": ("HITL approval (danger tools)", "الموافقة على الأدوات الخطرة"),
    "opt.memory.v2.recall_ttl_days": ("Recall TTL (days)", "مدة الاسترجاع بالأيام"),
    "opt.memory.v2.episodic_ttl_days": ("Episodic TTL (days)", "مدة الاحتفاظ بالأحداث بالأيام"),
    "opt.memory.v2.archive_after_days": ("Archive after (days)", "الأرشفة بعد عدد من الأيام"),
    "opt.memory.v2.extraction_every_n_turns": ("LLM extraction every N turns", "عدد الأدوار بين عمليات الاستخراج"),
    "opt.memory.v2.ppr_alpha": ("PPR alpha (restart)", "معامل إعادة البدء PPR"),
    "opt.memory.v2.entity_vector_merge_threshold": ("Entity merge threshold", "عتبة دمج الكيانات"),
    "settings.web": ("Manage administration and approvals on the web (/settings).", "أدِر إعدادات النظام والموافقات على الويب (/settings)."),
    "settings.saved": ("Setting saved.", "حُفظ الإعداد."),
    "settings.refused": ("Save not confirmed. Restored the previous display.", "لم يتأكد الحفظ. أُعيد عرض القيمة السابقة."),
    "settings.loaded": ("Server settings · r to refresh", "إعدادات الخادم · r للتحديث"),
    "settings.unavailable": ("Settings unavailable.", "الإعدادات غير متاحة."),
    "settings.preferences": ("Terminal preferences", "تفضيلات الطرفية"),
    "files.title": ("Files", "الملفات"),
    "files.open": ("Open in editor (e)", "فتح في المحرر (e)"),
    "files.select": ("Choose a file to preview", "اختر ملفًا لمعاينته"),
    "files.unavailable": ("Open the file in the web workspace (/workspace).", "افتح الملف في مساحة العمل على الويب (/workspace)."),
    "files.cut": ("Preview truncated", "معاينة مختصرة"),
    "cmd.help": ("Available commands", "الأوامر المتاحة"),
    "cmd.clear": ("Clear the display only", "مسح العرض فقط"),
    "cmd.reset": ("Start a fresh chat", "بدء محادثة جديدة"),
    "cmd.export": ("Export this chat", "تصدير هذه المحادثة"),
    "cmd.quit": ("Exit Kazma", "الخروج من كاظمه"),
    "cmd.continue": ("Open recovery in web Chat", "متابعة الاسترداد في محادثة الويب"),
    "cmd.unknown": ("Unknown command. Use /help.", "أمر غير معروف. استخدم /help."),
    "cmd.tip": ("Type / and use the arrows to choose a command.", "اكتب / واستخدم الأسهم لاختيار أمر."),
    "cmd.pin": ("Model for this chat · {model}", "نموذج هذه المحادثة · {model}"),
    "cmd.config": ("Inspect settings or open /settings to manage them", "عرض الإعدادات أو إدارتها في /settings"),
    "cmd.personal": ("View personalities", "عرض الشخصيات"),
    "stop.none": ("No active reply in this chat.", "لا يوجد رد جارٍ في هذه المحادثة."),
    "stop.request": ("Stop requested. Check the final state in /chat.", "أُرسل طلب الإيقاف. تحقّق من الحالة النهائية في /chat."),
    "session.new": ("Started a new chat. The old chat is unchanged.", "بدأت محادثة جديدة. لم تتغيّر المحادثة السابقة."),
    "session.none": ("No chat selected.", "لم تُحدّد محادثة."),
    "session.list": ("Choose a chat with /session and its ID.", "اختر محادثة باستخدام /session ومعرّفها."),
    "session.match": ("Choose one chat from /sessions.", "اختر محادثة واحدة من /sessions."),
    "session.loaded": ("Loaded {title} · {count} messages", "فُتحت المحادثة {title} · عدد الرسائل {count}"),
    "session.tail": ("Showing the last {shown} of {total} messages.", "آخر {shown} من أصل {total} رسالة."),
    "session.unsaved": ("Fork {id} was not saved to the chat list.", "لم يُحفظ الفرع {id} في قائمة المحادثات."),
    "session.fork": ("Forked step {step} → {id}", "تفرّعت الخطوة {step} ← {id}"),
    "session.step": ("Choose a saved step from /replay list.", "اختر خطوة محفوظة من /replay list."),
    "session.web": ("Check Time Travel on the web (/replay).", "راجع سجلّ الخطوات على الويب (/replay)."),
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
