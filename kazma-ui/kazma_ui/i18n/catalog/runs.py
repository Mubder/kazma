"""Running work: the Dashboard's Runs card and the web chat's ``/runs``."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "runs.title": {"en": "Running work", "ar": "الأعمال الجارية"},
    "runs.description": {
        "en": "Work that stalled, got stuck or failed, and what you can do about it.",
        "ar": "الأعمال التي توقفت أو علقت أو فشلت، وما يمكنك فعله حيالها.",
    },
    "runs.loading": {"en": "Reading running work…", "ar": "جارٍ قراءة الأعمال الجارية…"},
    "runs.empty": {
        "en": "Nothing is running and nothing needs attention.",
        "ar": "لا يوجد عمل جارٍ ولا شيء يحتاج انتباهك.",
    },
    "runs.load_failed": {
        "en": "Could not read running work. Trying again shortly.",
        "ar": "تعذّرت قراءة الأعمال الجارية. ستُعاد المحاولة قريبًا.",
    },
    "runs.supervisor_off": {
        "en": "The run supervisor is not running: stuck or failed work is not being reported.",
        "ar": "مراقب الأعمال متوقف: لا يُبلَّغ عن الأعمال العالقة أو الفاشلة.",
    },
    "runs.kind_unreadable": {
        "en": "{kind}: could not be read ({reason})",
        "ar": "{kind}: تعذّرت القراءة ({reason})",
    },
    "runs.noticed": {"en": "Noticed {when}", "ar": "رُصد {when}"},
    "runs.progress": {"en": "Last progress {when}", "ar": "آخر تقدم {when}"},
    "runs.reason": {"en": "Reason: {detail}", "ar": "السبب: {detail}"},
    "runs.effects_unknown": {
        "en": "Its effects outside Kazma are unknown: check them before you retry.",
        "ar": "آثاره خارج كاظمه غير معروفة: تحقّق منها قبل إعادة المحاولة.",
    },
    "runs.decided": {"en": "{action}: {outcome}", "ar": "{action}: {outcome}"},
    "runs.outcome_resolved": {"en": "Settled by itself: {reason}", "ar": "انتهى من تلقاء نفسه: {reason}"},
    "runs.outcome_dismissed": {"en": "Dismissed", "ar": "تم التجاهل"},
    "runs.outcome_expired": {"en": "Expired unanswered", "ar": "انتهت مدته دون رد"},
    "runs.outcome_interrupted": {
        "en": "Kazma stopped while the action ran; check the run before acting again.",
        "ar": "توقفت كاظمه أثناء تنفيذ الإجراء؛ تحقّق من العمل قبل أن تتخذ إجراءً آخر.",
    },
    "runs.automatic": {"en": "Kazma's automatic first step", "ar": "الخطوة الأولى التلقائية من كاظمه"},
    # What a run judged dead is, for a kind that says it its own way
    # (kazma_core/runs/kinds.py ``dead_key``, kazma_core/runs/text.state_word).
    "runs.dead.chat_task": {
        "en": "Left over: no turn is running it; the chat's next message ends it",
        "ar": "متروكة: لا يعمل عليها أي دور؛ تُنهيها الرسالة التالية في المحادثة",
    },
    # Why a run ended when its chat went away (kazma_ui/chat_runs_end.py,
    # REASONS; the run's ``ended_reason``, kazma_core/runs/text.ended_word).
    "runs.ended.chat_deleted": {"en": "The chat was deleted", "ar": "حُذفت المحادثة"},
    "runs.ended.chat_archived": {"en": "The chat was archived", "ar": "أُرشفت المحادثة"},
    "runs.ended.chat_cleared": {"en": "The chat was cleared", "ar": "مُسحت المحادثة"},
    "runs.ended.approvals_cleared": {
        "en": "Its waiting approvals were cleared",
        "ar": "مُسحت الموافقات التي كانت بانتظارها",
    },
    "runs.ended.chat_moved": {"en": "The chat moved to another space", "ar": "نُقلت المحادثة إلى مساحة أخرى"},
    "runs.ended.space_erased": {"en": "Its space was erased", "ar": "مُحيت مساحتها"},
    "runs.ended.chat_store_full": {
        "en": "The chat store's limit removed the chat",
        "ar": "أزال حدّ مخزن المحادثات هذه المحادثة",
    },
    "runs.ended.asker_left": {
        "en": "The person who asked can no longer work in this space",
        "ar": "لم يعد بإمكان صاحب الطلب العمل في هذه المساحة",
    },
    # What became of the approval a chat's turn waited on when the chat went
    # away (kazma_core/safety/hitl_gates.py CHAT_GONE_FATES; the run's
    # ``ended_gate`` and the gate's own message), per decision. They never
    # name the cause: ``runs.ended.<reason>`` says it beside them.
    "runs.gate_fate.not_needed": {
        "en": "its approval was never answered, and the call did not run",
        "ar": "لم يُجَب عن طلب الموافقة، ولم يُنفَّذ الإجراء",
    },
    "runs.gate_fate.not_run": {
        "en": "it was approved, but the call had not started, and it did not run",
        "ar": "تمت الموافقة عليه، لكن الإجراء لم يكن قد بدأ، فلم يُنفَّذ",
    },
    "runs.gate_fate.cut": {
        "en": "it was approved, and the call had started: whether it ran is not known",
        "ar": "تمت الموافقة عليه، وكان الإجراء قد بدأ: لا يُعرف إن كان قد نُفِّذ",
    },
    "runs.gate_fate.denied": {
        "en": "it was denied, and the call did not run",
        "ar": "رُفض الطلب، ولم يُنفَّذ الإجراء",
    },
    "runs.gate_fate.expired": {
        "en": "its approval expired unanswered, and the call did not run",
        "ar": "انتهت مهلة الموافقة دون رد، ولم يُنفَّذ الإجراء",
    },
    "runs.diagnosis_title": {"en": "Diagnosis", "ar": "التشخيص"},
    "runs.diagnosis_running": {"en": "Diagnosing…", "ar": "جارٍ التشخيص…"},
    "runs.open_page": {"en": "Open its page", "ar": "افتح صفحته"},
    "runs.history_title": {"en": "Recent incidents", "ar": "الحوادث الأخيرة"},
    "runs.message_delivered": {"en": "Sent to your chat", "ar": "أُرسل إلى محادثتك"},
    "runs.message_refused": {"en": "The message could not be sent", "ar": "تعذّر إرسال الرسالة"},
    "runs.message_uncertain": {"en": "The message may not have arrived", "ar": "ربما لم تصل الرسالة"},
    "runs.message_announced": {
        "en": "No message: another Kazma notice already reports this",
        "ar": "بلا رسالة: يُبلغك به تنبيه آخر من كاظمه",
    },
    "runs.message_before_start": {
        "en": "No message: it ended before Kazma started watching",
        "ar": "بلا رسالة: انتهى قبل أن تبدأ كاظمه المراقبة",
    },
    "runs.message_kept_in_space": {
        "en": "No message: it stays in its space",
        "ar": "بلا رسالة: يبقى في مساحته",
    },
    "runs.message_pending": {"en": "Waiting to be sent", "ar": "بانتظار الإرسال"},
    "runs.message_sending": {"en": "Being sent", "ar": "قيد الإرسال"},
    "runs.action_done": {"en": "Done: {message}", "ar": "تم: {message}"},
    "runs.action_refused": {"en": "Not done: {message}", "ar": "لم يتم: {message}"},
    "runs.runbooks_title": {"en": "Automatic first steps", "ar": "الخطوات الأولى التلقائية"},
    "runs.runbooks_hint": {
        "en": "Each one is off until you switch it on. Kazma takes at most one such step per piece of "
              "work a day, never on work whose effects are unknown, and then tells you what it did.",
        "ar": "كل منها متوقف حتى تشغّله. تتخذ كاظمه خطوة واحدة على الأكثر لكل عمل في اليوم، ولا تتخذها "
              "أبدًا على عمل آثاره غير معروفة، ثم تخبرك بما فعلت.",
    },
    "runs.runbook.swarm_task.failed": {
        "en": "Retry a failed swarm task that changed nothing outside Kazma",
        "ar": "أعد محاولة مهمة سرب فاشلة لم تغيّر شيئًا خارج كاظمه",
    },
    "runs.runbook.document_job.failed": {
        "en": "Retry a document job that ran out of attempts",
        "ar": "أعد محاولة مهمة مستند استنفدت محاولاتها",
    },
    "runs.runbook.memory_task.failed": {
        "en": "Retry a memory task that ran out of attempts",
        "ar": "أعد محاولة مهمة ذاكرة استنفدت محاولاتها",
    },
    "runs.runbook.chat_turn.dead": {
        "en": "Close a chat turn left open with nothing running it",
        "ar": "أغلق دورة محادثة بقيت مفتوحة ولا شيء يشغّلها",
    },
    "runs.runbook_saved": {"en": "Saved", "ar": "تم الحفظ"},
    "runs.runbook_failed": {"en": "Not saved: {message}", "ar": "لم يُحفظ: {message}"},
    "runs.count_attention.zero": {"en": "nothing needs attention", "ar": "لا شيء يحتاج انتباهك"},
    "runs.count_attention.one": {"en": "1 needs attention", "ar": "واحد يحتاج انتباهك"},
    "runs.count_attention.two": {"en": "2 need attention", "ar": "اثنان يحتاجان انتباهك"},
    "runs.count_attention.few": {"en": "{n} need attention", "ar": "{n} تحتاج انتباهك"},
    "runs.count_attention.many": {"en": "{n} need attention", "ar": "{n} تحتاج انتباهك"},
    "runs.count_attention.other": {"en": "{n} need attention", "ar": "{n} تحتاج انتباهك"},
    "runs.count_active.zero": {"en": "nothing running", "ar": "لا عمل جارٍ"},
    "runs.count_active.one": {"en": "1 running", "ar": "عمل واحد جارٍ"},
    "runs.count_active.two": {"en": "2 running", "ar": "عملان جاريان"},
    "runs.count_active.few": {"en": "{n} running", "ar": "{n} أعمال جارية"},
    "runs.count_active.many": {"en": "{n} running", "ar": "{n} عملًا جاريًا"},
    "runs.count_active.other": {"en": "{n} running", "ar": "{n} عمل جارٍ"},
    # The web chat's /runs (sse_chat/_runs.py)
    "runs.chat_single_operator": {
        "en": "Running work is shown on a single-operator install only.",
        "ar": "تُعرض الأعمال الجارية في التثبيت ذي المشغّل الواحد فقط.",
    },
    "runs.chat_no_space": {
        "en": "Running work is shown inside a space, and this chat is not tied to one yet.",
        "ar": "تُعرض الأعمال الجارية داخل مساحة، وهذه المحادثة غير مرتبطة بمساحة بعد.",
    },
    "runs.chat_dashboard_link": {
        "en": "[Open Running work on the Dashboard](/dashboard#runs-panel) to act on a run.",
        "ar": "[افتح الأعمال الجارية في لوحة المعلومات](/dashboard#runs-panel) لاتخاذ إجراء على عمل.",
    },
    "runs.chat_not_a_run": {
        "en": "'{id}' is not a run id. /runs lists them.",
        "ar": "'{id}' ليس معرّف عمل. يعرضها الأمر /runs.",
    },
    "runs.chat_not_listed": {
        "en": "No run {id} is listed now: it finished more than a day ago or was removed.",
        "ar": "العمل {id} غير موجود الآن: انتهى قبل أكثر من يوم أو أُزيل.",
    },
    "runs.chat_unreadable": {
        "en": "Running work could not be read (the server log says why).",
        "ar": "تعذّرت قراءة الأعمال الجارية (سجل الخادم يذكر السبب).",
    },
}
