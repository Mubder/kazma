"""``chat`` UI strings.

One slice of the translation catalog, extracted from the former
2,962-line ``kazma_ui/i18n.py`` (audit O5). Entries are verbatim;
``kazma_ui.i18n`` merges every slice back into ``TRANSLATIONS``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    # The model's thinking text above the answer (agent.show_thinking,
    # kazma_core/agent/show_thinking.py): its own block, never the answer.
    "chat.thinking_block": {
        "ar": "التفكير",
        "en": "Thinking",
    },
    # The inline thinking line in the turn flow (agent.show_thinking).
    "chat.thinking_now": {
        "ar": "يفكّر…",
        "en": "Thinking…",
    },
    "chat.thought_for": {
        "ar": "فكّر لمدة {n} ث",
        "en": "Thought for {n} s",
    },
    "chat.thinking_block_hint": {
        "ar": "ما فكّر به النموذج قبل الرد. ليس جزءًا من الرد.",
        "en": "What the model thought before answering. It is not part of the answer.",
    },
    "chat.restarting_notice": {
        "ar": "يُعاد تشغيل كاظمه. سيظهر الرد كاملًا في هذه المحادثة عند عودتها.",
        "en": "Kazma is restarting. The full answer will appear in this chat when it is back.",
    },
    # A turn a restart cut, ended when its chat was archived
    # (kazma_ui/chat_runs_end.py _say_cut_turn_ended): said in the chat, so
    # un-archiving it shows why the turn is not offered to continue.
    "chat.cut_turn_archived": {
        "ar": "قطعت إعادة تشغيل كاظمه هذا الطلب، وانتهى عند أرشفة المحادثة فلن يُستأنف. "
              "أرسل الطلب مرة أخرى إن كنت لا تزال تريده.",
        "en": "A restart of Kazma cut this request off, and it ended when the chat was archived, so it "
              "does not continue. Send the request again if you still want it.",
    },
    # An Approve or Deny whose chat went away before it was carried out
    # (/api/approve's 409 ``chat_gone``, chat_runs_end.begin_drive).
    "chat.decision_chat_gone": {
        "ar": "لم تعد هذه المحادثة متاحة، فلم يُنفَّذ ردك ولم يُشغَّل أي إجراء.",
        "en": "This chat is no longer available, so your answer was not carried out and nothing was run.",
    },
    # An Approve that names no card (/api/approve's 409 ``names_no_card``):
    # it answered whatever card was live, so a retry approved the next one.
    "chat.approve_names_no_card": {
        "ar": "لم تتم الموافقة على شيء: يجب أن تحدد الموافقة البطاقة التي تجيب عنها. وافق من البطاقة نفسها.",
        "en": "Nothing was approved: an approval must name the card it answers. Approve on the card itself.",
    },
    # An answer to a card whose person can no longer act in its space
    # (/api/approve's 409 ``asker_left``, 2026-12): it would have resumed their
    # turn as them. Nobody answers it; Kazma closes it as denied.
    "chat.approve_asker_left": {
        "ar": ("لا يمكن الإجابة عن طلب الموافقة هذا: صاحبه ({name}) لم يعد قادرًا على العمل في هذه المساحة. "
               "أغلقته كاظمه مرفوضًا، ولم يُنفَّذ شيء مما طلبه."),
        "en": ("This approval cannot be answered: the person it is for ({name}) can no longer act in this "
               "space. Kazma closed it as denied, and nothing it asked for ran."),
    },
    # Arguments with characters that are not drawn or that change the order
    # text is drawn in (bidi controls): each is shown as a mark on the card.
    "chat.hitl_hidden_marks": {
        "ar": "⚠️ في المعطيات محارف غير مرئية قد تغيّر قراءة النص، ويظهر كل منها بالشكل ⟨U+…⟩.",
        "en": "⚠️ The arguments hold invisible characters that can change how the text reads; "
              "each is shown as ⟨U+…⟩.",
    },
    "chat.actions": {
        "ar": "إجراءات",
        "en": "Actions",
    },
    "chat.activity": {
        "ar": "النشاط",
        "en": "Activity",
    },
    "chat.approval_complete": {
        "ar": "اكتملت الموافقة بنجاح!",
        "en": "Approval completed successfully!",
    },
    "chat.approved": {
        "ar": "تمت الموافقة ✓",
        "en": "Approved ✓",
    },
    "chat.chat_memory": {
        "ar": "الذاكرة…",
        "en": "Memory…",
    },
    # The turn's memory row (restored 2026-09-27): what memory the model was
    # shown, counted by kind, one line per hit.
    "chat.memory_used": {
        "ar": "الذاكرة المستخدمة",
        "en": "Memory used",
    },
    "chat.memory_nothing": {
        "ar": "لا شيء مطابق",
        "en": "nothing matched",
    },
    "chat.memory_kind_fact": {
        "ar": "حقيقة",
        "en": "Fact",
    },
    "chat.memory_kind_turn": {
        "ar": "ذكرى",
        "en": "Memory",
    },
    "chat.memory_kind_weekly": {
        "ar": "ملخص أسبوعي",
        "en": "Weekly summary",
    },
    "chat.memory_kind_knowledge": {
        "ar": "المكتبة",
        "en": "Library",
    },
    # Keys chat.js used with no catalog entry, so they showed in English in
    # every language (found 2026-09-27 by tests/test_chat_i18n_bridge.py).
    "chat.copy_id": {
        "ar": "نسخ المعرّف",
        "en": "Copy ID",
    },
    "chat.no_response": {
        "ar": "لا يوجد رد",
        "en": "No response",
    },
    "chat.no_signal_for": {
        "ar": "لا إشارة منذ {t}",
        "en": "No signal for {t}",
    },
    "chat.planning": {
        "ar": "يخطط…",
        "en": "Planning…",
    },
    "chat.reconnecting": {
        "ar": "يعيد الاتصال…",
        "en": "Reconnecting…",
    },
    "chat.sending_decision": {
        "ar": "يرسل القرار…",
        "en": "Sending decision…",
    },
    "chat.still_working_bg": {
        "ar": "ما زال يعمل في الخلفية…",
        "en": "Still working in background…",
    },
    "chat.synthesizing": {
        "ar": "يكتب الرد…",
        "en": "Composing response…",
    },
    "chat.thoughts": {
        "ar": "الأفكار",
        "en": "Thoughts",
    },
    # A step's tool, as the chat's steps name it (chat.js _TOOL_FRIENDLY).
    "chat.waiting_server": {
        "ar": "بانتظار الخادم…",
        "en": "Waiting for the server…",
    },
    "chat.delete_chat_title": {
        "ar": "حذف المحادثة",
        "en": "Delete chat",
    },
    "chat.delete_chat_body": {
        "ar": "حذف هذه المحادثة؟ لا يمكن التراجع عن ذلك. تُحذف معها خطواتها المحفوظة في السفر عبر الزمن. ما تعلّمته كاظمه منها يبقى في ذاكرتها إلا إذا اخترت المربع أدناه.",
        "en": "Delete this chat? This cannot be undone. Its saved Time Travel steps are deleted with it. What Kazma learned from it stays in its memory unless you tick the box below.",
    },
    "chat.delete_chat_confirm": {
        "ar": "حذف",
        "en": "Delete",
    },
    "chat.delete_chat_forget": {
        "ar": "انسَ أيضًا ما تعلّمته كاظمه من هذه المحادثة",
        "en": "Also forget what Kazma learned from this chat",
    },
    "chat.delete_chat_done": {
        "ar": "حُذفت المحادثة",
        "en": "Chat deleted",
    },
    "chat.delete_chat_forgot": {
        "ar": "حُذفت المحادثة ونُسي ما تعلّمته كاظمه منها",
        "en": "Chat deleted, and what Kazma learned from it forgotten",
    },
    "chat.delete_chat_nothing_held": {
        "ar": "حُذفت المحادثة. لم تكن كاظمه تتذكر شيئًا منها.",
        "en": "Chat deleted. Kazma held no memories of it.",
    },
    "chat.delete_chat_failed": {
        "ar": "تعذّر الحذف",
        "en": "Delete failed",
    },
    "chat.memory_off_title": {
        "ar": "ألا تتذكر كاظمه هذه المحادثة؟",
        "en": "Don't remember this chat?",
    },
    "chat.memory_off_body": {
        "ar": "تتوقف كاظمه عن تذكر الرسائل الجديدة في هذه المحادثة ولا تستعمل ذاكرتها فيها، وتنسى ما تتذكره منها الآن. المحادثة نفسها تبقى كما هي.",
        "en": "Kazma stops remembering new messages in this chat and does not use its memory in it, and forgets what it already remembers from it. The chat itself stays as it is.",
    },
    "chat.memory_off_confirm": {
        "ar": "لا تتذكر",
        "en": "Don't remember",
    },
    "chat.memory_off_indicator": {"ar": "الذاكرة متوقفة", "en": "Memory off"},
    "chat.memory_choice": {"ar": "لا تتذكر هذه المحادثة", "en": "Don't remember this chat"},
    "chat.memory_choice_set": {
        "ar": "لن تتذكر كاظمه هذه المحادثة · تذكّرها",
        "en": "Kazma won't remember this chat · Remember it",
    },
    # While the choice is on its way to the server, and when it did not get there.
    "chat.memory_choice_saving": {
        "ar": "جارٍ حفظ اختيارك للذاكرة…",
        "en": "Saving your memory choice…",
    },
    "chat.memory_choice_retry": {
        "ar": "لم يُحفظ اختيارك للذاكرة · أعد المحاولة",
        "en": "Your memory choice was not saved · Try again",
    },
    "chat.memory_choice_not_saved": {
        "ar": "تعذّر على كاظمه حفظ اختيارك للذاكرة في هذه المحادثة.",
        "en": "Kazma could not save your memory choice for this chat.",
    },
    # A first message held until the choice is saved: said, never sent later.
    "chat.memory_choice_wait": {
        "ar": "ما زال اختيارك للذاكرة في هذه المحادثة قيد الحفظ، لذا لم تُرسل رسالتك. أرسلها بعد حفظه.",
        "en": "Your memory choice for this chat is still being saved, so your message was not sent. Send it once the choice is saved.",
    },
    "chat.memory_choice_unsaved": {
        "ar": "لم يُحفظ اختيارك للذاكرة في هذه المحادثة، لذا لم تُرسل رسالتك. أعد محاولة اختيار الذاكرة ثم أرسلها.",
        "en": "Your memory choice for this chat was not saved, so your message was not sent. Try the memory choice again, then send.",
    },
    "chat.memory_off_done": {
        "ar": "لن تتذكر كاظمه هذه المحادثة",
        "en": "Kazma won't remember this chat",
    },
    "chat.memory_on_title": {
        "ar": "تتذكر كاظمه هذه المحادثة من جديد؟",
        "en": "Remember this chat again?",
    },
    "chat.memory_on_body": {
        "ar": "تتذكر كاظمه الرسائل الجديدة في هذه المحادثة من جديد. ما نسيته يبقى منسيًا.",
        "en": "Kazma remembers new messages in this chat again. What it forgot stays forgotten.",
    },
    "chat.memory_on_confirm": {
        "ar": "تذكر",
        "en": "Remember",
    },
    "chat.memory_on_done": {
        "ar": "تتذكر كاظمه هذه المحادثة من جديد",
        "en": "Kazma remembers this chat again",
    },
    "chat.archive": {
        "ar": "أرشفة",
        "en": "Archive",
    },
    "chat.archived": {
        "ar": "المؤرشفة",
        "en": "Archived",
    },
    "chat.archived_msg": {
        "ar": "تمت أرشفة الجلسة",
        "en": "Session archived",
    },
    "chat.attach_file": {
        "ar": "إرفاق ملف",
        "en": "Attach file",
    },
    "chat.attached": {
        "ar": "مرفق",
        "en": "Attached",
    },
    "chat.beliefs": {
        "ar": "معتقدات",
        "en": "beliefs",
    },
    "chat.composer_chars": {
        "ar": "عدد الأحرف",
        "en": "Characters typed",
    },
    "chat.context_size_hint": {
        "ar": "حجم ما أُرسل إلى النموذج في آخر استدعاء",
        "en": "What the last call to the model was sent",
    },
    "chat.continuing_after_deny": {
        "ar": "جارٍ المتابعة بعد الرفض…",
        "en": "Continuing after deny…",
    },
    "chat.cot_title": {
        "ar": "التفكير والنشاط",
        "en": "Thinking & Activity",
    },
    "chat.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "chat.delete_title": {
        "ar": "حذف الجلسة",
        "en": "Delete session",
    },
    "chat.deleted_msg": {
        "ar": "تم حذف الجلسة",
        "en": "Session deleted",
    },
    "chat.denied": {
        "ar": "تم الرفض ✗",
        "en": "Denied ✗",
    },
    "chat.denying_tool": {
        "ar": "جارٍ رفض الأداة…",
        "en": "Denying tool…",
    },
    "chat.done": {
        "ar": "تم",
        "en": "Done",
    },
    "chat.drop_files": {
        "ar": "أفلت الملفات للإرفاق",
        "en": "Drop files to attach",
    },
    "chat.episodes": {
        "ar": "حلقات",
        "en": "episodes",
    },
    "chat.error": {
        "ar": "خطأ",
        "en": "Error",
    },
    "chat.executing_approved": {
        "ar": "جارٍ تنفيذ الإجراء الموافق عليه…",
        "en": "Executing approved action…",
    },
    "chat.loading_sessions": {
        "ar": "جاري تحميل الجلسات…",
        "en": "Loading sessions…",
    },
    "chat.memory_context": {
        "ar": "سياق الذاكرة",
        "en": "Memory context",
    },
    "chat.messages_count.few": {
        "ar": "{n} رسائل",
        "en": "{n} messages",
    },
    "chat.messages_count.many": {
        "ar": "{n} رسالةً",
        "en": "{n} messages",
    },
    "chat.messages_count.one": {
        "ar": "رسالة واحدة",
        "en": "1 message",
    },
    "chat.messages_count.other": {
        "ar": "{n} رسالة",
        "en": "{n} messages",
    },
    "chat.messages_count.two": {
        "ar": "رسالتان",
        "en": "2 messages",
    },
    "chat.messages_count.zero": {
        "ar": "لا توجد رسائل",
        "en": "no messages",
    },
    "chat.model": {
        "ar": "النموذج",
        "en": "Model",
    },
    "chat.new": {
        "ar": "جديد",
        "en": "New",
    },
    "chat.newline_shortcut": {
        "ar": "سطر جديد",
        "en": "newline",
    },
    "chat.no_archived_sessions": {
        "ar": "لا توجد جلسات مؤرشفة",
        "en": "No archived sessions",
    },
    "chat.no_matching_sessions": {
        "ar": "لا توجد جلسات مطابقة",
        "en": "No matching sessions",
    },
    "chat.no_sessions_yet": {
        "ar": "لا توجد جلسات بعد",
        "en": "No sessions yet",
    },
    "chat.older": {
        "ar": "أقدم",
        "en": "Older",
    },
    "chat.phase_act": {
        "ar": "نفّذ",
        "en": "Act",
    },
    "chat.phase_think": {
        "ar": "فكر",
        "en": "Think",
    },
    "chat.phase_write": {
        "ar": "اكتب",
        "en": "Write",
    },
    "chat.pin": {
        "ar": "تثبيت",
        "en": "Pin",
    },
    "chat.pinned": {
        "ar": "مثبتة",
        "en": "Pinned",
    },
    "chat.placeholder": {
        "ar": "اكتب رسالة أو /yolo … (Enter للإرسال، / للأوامر)",
        "en": "Type a message or /yolo … (Enter to send, / for commands)",
    },
    "chat.plan": {
        "ar": "الخطة",
        "en": "Plan",
    },
    "chat.plan_locked.zero": {
        "ar": "تم قفل الخطة (بلا خطوات)",
        "en": "Plan locked ({n} steps)",
    },
    "chat.plan_locked.one": {
        "ar": "تم قفل الخطة (خطوة واحدة)",
        "en": "Plan locked (1 step)",
    },
    "chat.plan_locked.two": {
        "ar": "تم قفل الخطة (خطوتان)",
        "en": "Plan locked ({n} steps)",
    },
    "chat.plan_locked.few": {
        "ar": "تم قفل الخطة ({n} خطوات)",
        "en": "Plan locked ({n} steps)",
    },
    "chat.plan_locked.many": {
        "ar": "تم قفل الخطة ({n} خطوة)",
        "en": "Plan locked ({n} steps)",
    },
    "chat.plan_locked.other": {
        "ar": "تم قفل الخطة ({n} خطوة)",
        "en": "Plan locked ({n} steps)",
    },
    "chat.plan_progress": {
        "ar": "الخطة {done}/{total}",
        "en": "plan {done}/{total}",
    },
    "chat.preparing_n_tools.zero": {
        "ar": "جارٍ التحضير للتنفيذ…",
        "en": "Preparing to execute {n} tools…",
    },
    "chat.preparing_n_tools.one": {
        "ar": "جارٍ التحضير لتنفيذ أداة واحدة…",
        "en": "Preparing to execute 1 tool…",
    },
    "chat.preparing_n_tools.two": {
        "ar": "جارٍ التحضير لتنفيذ أداتين…",
        "en": "Preparing to execute {n} tools…",
    },
    "chat.preparing_n_tools.few": {
        "ar": "جارٍ التحضير لتنفيذ {n} أدوات…",
        "en": "Preparing to execute {n} tools…",
    },
    "chat.preparing_n_tools.many": {
        "ar": "جارٍ التحضير لتنفيذ {n} أداة…",
        "en": "Preparing to execute {n} tools…",
    },
    "chat.preparing_n_tools.other": {
        "ar": "جارٍ التحضير لتنفيذ {n} أداة…",
        "en": "Preparing to execute {n} tools…",
    },
    "chat.preparing_tool": {
        "ar": "جارٍ التحضير لتنفيذ {tool}…",
        "en": "Preparing to execute {tool}…",
    },
    "chat.previous_7_days": {
        "ar": "آخر 7 أيام",
        "en": "Previous 7 days",
    },
    "chat.processing_approval": {
        "ar": "جارٍ معالجة الموافقة…",
        "en": "Processing approval…",
    },
    "chat.reasoning": {
        "ar": "الاستدلال",
        "en": "Reasoning",
    },
    "chat.remove_attachment": {
        "ar": "إزالة المرفق",
        "en": "Remove attachment",
    },
    "chat.rename": {
        "ar": "إعادة تسمية",
        "en": "Rename",
    },
    "chat.rename_title": {
        "ar": "إعادة تسمية الجلسة",
        "en": "Rename session",
    },
    "chat.renamed_msg": {
        "ar": "تمت إعادة تسمية الجلسة",
        "en": "Session renamed",
    },
    "chat.restore": {
        "ar": "استرجاع",
        "en": "Restore",
    },
    "chat.restored_msg": {
        "ar": "تم استرجاع الجلسة",
        "en": "Session restored",
    },
    "chat.resuming_execution": {
        "ar": "جارٍ استئناف التنفيذ…",
        "en": "Resuming execution…",
    },
    "chat.resuming_graph": {
        "ar": "جارٍ استئناف تنفيذ المخطط…",
        "en": "Resuming graph execution…",
    },
    "chat.routing": {
        "ar": "التوجيه: {node}",
        "en": "Routing: {node}",
    },
    "chat.routing_arrow": {
        "ar": "التوجيه ← {node}",
        "en": "Routing → {node}",
    },
    "chat.running": {
        "ar": "جارٍ التنفيذ…",
        "en": "Running…",
    },
    "chat.running_after_approval": {
        "ar": "جارٍ التشغيل بعد موافقة {scope}…",
        "en": "Running after {scope} approval…",
    },
    "chat.running_tool": {
        "ar": "جارٍ تشغيل {tool}…",
        "en": "Running {tool}…",
    },
    "chat.search": {
        "ar": "بحث",
        "en": "Search",
    },
    "chat.session_filter_clear": {
        "ar": "امسح البحث وأظهر كل الجلسات",
        "en": "Clear the search and show every session",
    },
    "chat.send": {
        "ar": "إرسال",
        "en": "Send",
    },
    "chat.send_shortcut": {
        "ar": "إرسال",
        "en": "send",
    },
    "chat.session_title": {
        "ar": "عنوان الجلسة",
        "en": "Session title",
    },
    "chat.sessions": {
        "ar": "الجلسات",
        "en": "Sessions",
    },
    "chat.sessions_load_failed": {
        "ar": "تعذّر تحميل الجلسات",
        "en": "Failed to load sessions",
    },
    "chat.show_less": {
        "ar": "عرض أقل ▴",
        "en": "Show less ▴",
    },
    "chat.show_more": {
        "ar": "عرض المزيد ▾",
        "en": "Show more ▾",
    },
    "chat.start_new_chat": {
        "ar": "ابدأ محادثة جديدة",
        "en": "Start a new chat",
    },
    "chat.step": {
        "ar": "خطوة",
        "en": "step",
    },
    "chat.step_done": {
        "ar": "تم",
        "en": "Done",
    },
    "chat.step_failed": {
        "ar": "فشل",
        "en": "Failed",
    },
    "chat.steps": {
        "ar": "خطوات",
        "en": "steps",
    },
    "chat.still_working_approval": {
        "ar": "ما زال يعمل بعد الموافقة ({s}ث)…",
        "en": "Still working after approval ({s}s)…",
    },
    "chat.still_working_sec": {
        "ar": "ما زال يعمل… ({s}ث)",
        "en": "Still working… ({s}s)",
    },
    "chat.stop_generation": {
        "ar": "إيقاف التوليد",
        "en": "Stop generation",
    },
    "chat.stopped": {
        "ar": "توقف",
        "en": "Stopped",
    },
    # Count labels: every form, picked by chat.js tiCount with t_plural's
    # CLDR rule (i18n.plural_forms). One way to print a count -- the
    # hand-built ones printed "1 approvals", "3 3 tools" and, through the
    # wrong key, "1 step" for one tool (2026-09-24).
    "chat.count_tools.zero": {"ar": "لا أدوات", "en": "{n} tools"},
    "chat.count_tools.one": {"ar": "أداة واحدة", "en": "{n} tool"},
    "chat.count_tools.two": {"ar": "أداتان", "en": "{n} tools"},
    "chat.count_tools.few": {"ar": "{n} أدوات", "en": "{n} tools"},
    "chat.count_tools.many": {"ar": "{n} أداةً", "en": "{n} tools"},
    "chat.count_tools.other": {"ar": "{n} أداة", "en": "{n} tools"},
    "chat.count_steps.zero": {"ar": "لا خطوات", "en": "{n} steps"},
    "chat.count_steps.one": {"ar": "خطوة واحدة", "en": "{n} step"},
    "chat.count_steps.two": {"ar": "خطوتان", "en": "{n} steps"},
    "chat.count_steps.few": {"ar": "{n} خطوات", "en": "{n} steps"},
    "chat.count_steps.many": {"ar": "{n} خطوةً", "en": "{n} steps"},
    "chat.count_steps.other": {"ar": "{n} خطوة", "en": "{n} steps"},
    "chat.count_approvals.zero": {"ar": "لا موافقات", "en": "{n} approvals"},
    "chat.count_approvals.one": {"ar": "موافقة واحدة", "en": "{n} approval"},
    "chat.count_approvals.two": {"ar": "موافقتان", "en": "{n} approvals"},
    "chat.count_approvals.few": {"ar": "{n} موافقات", "en": "{n} approvals"},
    "chat.count_approvals.many": {"ar": "{n} موافقةً", "en": "{n} approvals"},
    "chat.count_approvals.other": {"ar": "{n} موافقة", "en": "{n} approvals"},
    "chat.count_requests.zero": {"ar": "لا طلبات", "en": "{n} requests"},
    "chat.count_requests.one": {"ar": "طلب واحد", "en": "{n} request"},
    "chat.count_requests.two": {"ar": "طلبان", "en": "{n} requests"},
    "chat.count_requests.few": {"ar": "{n} طلبات", "en": "{n} requests"},
    "chat.count_requests.many": {"ar": "{n} طلبًا", "en": "{n} requests"},
    "chat.count_requests.other": {"ar": "{n} طلب", "en": "{n} requests"},
    # The turn's memory row: what the model was shown, by kind.
    "chat.count_facts.zero": {"ar": "لا حقائق", "en": "{n} facts"},
    "chat.count_facts.one": {"ar": "حقيقة واحدة", "en": "{n} fact"},
    "chat.count_facts.two": {"ar": "حقيقتان", "en": "{n} facts"},
    "chat.count_facts.few": {"ar": "{n} حقائق", "en": "{n} facts"},
    "chat.count_facts.many": {"ar": "{n} حقيقةً", "en": "{n} facts"},
    "chat.count_facts.other": {"ar": "{n} حقيقة", "en": "{n} facts"},
    "chat.count_memories.zero": {"ar": "لا ذكريات", "en": "{n} memories"},
    "chat.count_memories.one": {"ar": "ذكرى واحدة", "en": "{n} memory"},
    "chat.count_memories.two": {"ar": "ذكريان", "en": "{n} memories"},
    "chat.count_memories.few": {"ar": "{n} ذكريات", "en": "{n} memories"},
    "chat.count_memories.many": {"ar": "{n} ذكرى", "en": "{n} memories"},
    "chat.count_memories.other": {"ar": "{n} ذكرى", "en": "{n} memories"},
    "chat.count_weekly.zero": {"ar": "لا ملخصات أسبوعية", "en": "{n} weekly summaries"},
    "chat.count_weekly.one": {"ar": "ملخص أسبوعي واحد", "en": "{n} weekly summary"},
    "chat.count_weekly.two": {"ar": "ملخصان أسبوعيان", "en": "{n} weekly summaries"},
    "chat.count_weekly.few": {"ar": "{n} ملخصات أسبوعية", "en": "{n} weekly summaries"},
    "chat.count_weekly.many": {"ar": "{n} ملخصًا أسبوعيًا", "en": "{n} weekly summaries"},
    "chat.count_weekly.other": {"ar": "{n} ملخص أسبوعي", "en": "{n} weekly summaries"},
    "chat.count_passages.zero": {"ar": "لا مقاطع من المكتبة", "en": "{n} library passages"},
    "chat.count_passages.one": {"ar": "مقطع واحد من المكتبة", "en": "{n} library passage"},
    "chat.count_passages.two": {"ar": "مقطعان من المكتبة", "en": "{n} library passages"},
    "chat.count_passages.few": {"ar": "{n} مقاطع من المكتبة", "en": "{n} library passages"},
    "chat.count_passages.many": {"ar": "{n} مقطعًا من المكتبة", "en": "{n} library passages"},
    "chat.count_passages.other": {"ar": "{n} مقطع من المكتبة", "en": "{n} library passages"},
    # A tool step's one-line gist of a result that is a list.
    "chat.count_results.zero": {"ar": "لا نتائج", "en": "{n} results"},
    "chat.count_results.one": {"ar": "نتيجة واحدة", "en": "{n} result"},
    "chat.count_results.two": {"ar": "نتيجتان", "en": "{n} results"},
    "chat.count_results.few": {"ar": "{n} نتائج", "en": "{n} results"},
    "chat.count_results.many": {"ar": "{n} نتيجةً", "en": "{n} results"},
    "chat.count_results.other": {"ar": "{n} نتيجة", "en": "{n} results"},
    "chat.awaiting_decisions": {
        "ar": "{n} بانتظار قرارك",
        "en": "{n} awaiting your decision",
    },
    "chat.approvals_title": {
        "ar": "الموافقات",
        "en": "Approvals",
    },
    "chat.thinking": {
        "ar": "كاظمه تفكر…",
        "en": "Kazma is thinking…",
    },
    "chat.thinking_queue": {
        "ar": "كاظمه تفكر… اكتب لترتيب رسالتك التالية",
        "en": "Kazma is thinking… type to queue your next message",
    },
    "chat.ws_login_expired": {
        "ar": "توقفت التحديثات المباشرة: انتهت صلاحية تسجيل الدخول. حدّث الصفحة.",
        "en": "Live updates stopped: your sign-in expired. Refresh the page.",
    },
    "chat.approval_expired_short": {
        "ar": "انتهت المهلة",
        "en": "expired",
    },
    "chat.approval_expired": {
        "ar": "انتهت مهلة الموافقة — سنكمل بدون هذه الأداة.",
        "en": "Approval timed out — continuing without this tool.",
    },
    "chat.auto_deny_in": {
        "ar": "رفض تلقائي إن لم يُرد خلال",
        "en": "Auto-denies if unanswered in",
    },
    "chat.task_auto_deny_in": {
        "ar": "رفض تلقائي خلال",
        "en": "auto-denies in",
    },
    "chat.task_awaiting": {
        "ar": "بانتظار موافقتك",
        "en": "Awaiting your approval",
    },
    "chat.task_checking": {
        "ar": "جارٍ التحقق…",
        "en": "checking…",
    },
    "chat.task_details": {
        "ar": "تفاصيل المهمة",
        "en": "Task details",
    },
    "chat.task_done": {
        "ar": "تم",
        "en": "Done",
    },
    "chat.task_error": {
        "ar": "فشلت الجولة",
        "en": "Turn failed",
    },
    "chat.task_in_tool": {
        "ar": "{d} في هذه الأداة",
        "en": "{d} in this tool",
    },
    "chat.task_no_reply": {
        "ar": "لم يصل أي رد",
        "en": "No reply received",
    },
    "chat.task_no_signal": {
        "ar": "لا توجد إشارة",
        "en": "no signal",
    },
    "chat.task_not_responding": {
        "ar": "لا يستجيب",
        "en": "not responding",
    },
    "chat.task_plan": {
        "ar": "خطة",
        "en": "plan",
    },
    "chat.plan_card": {
        "ar": "الخطة",
        "en": "Plan",
    },
    "chat.plan_pending": {
        "ar": "بانتظار",
        "en": "Pending",
    },
    "chat.plan_running": {
        "ar": "جارٍ",
        "en": "Running",
    },
    "chat.plan_done": {
        "ar": "تم",
        "en": "Done",
    },
    "chat.plan_blocked": {
        "ar": "موقوف",
        "en": "Blocked",
    },
    "chat.plan_failed": {
        "ar": "فشل",
        "en": "Failed",
    },
    # A step left open when its task ended (stopped or failed), or under a
    # finished turn: it is not running, and that task will not run it.
    "chat.plan_unfinished": {
        "ar": "لم تُنجز",
        "en": "Not done",
    },
    "chat.plan_waiting": {
        "ar": "بانتظارك",
        "en": "Waiting",
    },
    "chat.read_only_switch": {
        "ar": "للقراءة فقط",
        "en": "Read-only",
    },
    "chat.read_only_hint": {
        "ar": "هذه الجولة تقرأ فقط. لا تكتب ولا تغيّر شيئًا.",
        "en": "This turn only reads. It does not write or change anything.",
    },
    "chat.task_resuming": {
        "ar": "استئناف بعد الموافقة",
        "en": "Resuming after approval",
    },
    "chat.task_retry": {
        "ar": "إعادة المحاولة",
        "en": "Retry",
    },
    "chat.task_review": {
        "ar": "مراجعة ↑",
        "en": "Review ↑",
    },
    "chat.task_running_tool": {
        "ar": "تشغيل",
        "en": "Running",
    },
    "chat.task_step": {
        "ar": "خطوة",
        "en": "step",
    },
    "chat.task_thinking": {
        "ar": "تفكير",
        "en": "Thinking",
    },
    "chat.task_tool": {
        "ar": "أداة",
        "en": "tool",
    },
    "chat.task_tools": {
        "ar": "أدوات",
        "en": "tools",
    },
    "chat.task_writing": {
        "ar": "كتابة الرد…",
        "en": "Writing the reply…",
    },
    "chat.title": {
        "ar": "المحادثة",
        "en": "Chat",
    },
    "chat.today": {
        "ar": "اليوم",
        "en": "Today",
    },
    "chat.tool_allowed": {
        "ar": "تم السماح بالأداة ✓",
        "en": "Tool allowed ✓",
    },
    "chat.message_provider": {"ar": "راسل {provider}…", "en": "Message {provider}…"},
    "chat.usage_cost": {"ar": "التكلفة", "en": "Cost"},
    "chat.usage_tokens": {"ar": "الرموز", "en": "Tokens"},
    "chat.usage_context": {"ar": "السياق", "en": "Context"},
    "chat.type_message": {
        "ar": "اكتب رسالتك…",
        "en": "Type your message…",
    },
    "chat.unpin": {
        "ar": "إلغاء التثبيت",
        "en": "Unpin",
    },
    "chat.uploading": {
        "ar": "جارٍ الرفع…",
        "en": "Uploading…",
    },
    "chat.waiting_approval": {
        "ar": "بانتظار الموافقة",
        "en": "Waiting for approval",
    },
    "chat.welcome_subtitle": {
        "ar": "كيف يمكنني مساعدتك اليوم؟",
        "en": "How can I help you today?",
    },
    "chat.welcome_title": {
        "ar": "كاظمه",
        "en": "Kazma",
    },
    "chat.working": {
        "ar": "جارٍ العمل…",
        "en": "Working…",
    },
    "chat.writing_reply": {
        "ar": "جارٍ كتابة الرد…",
        "en": "Writing reply…",
    },
    "chat.yesterday": {
        "ar": "أمس",
        "en": "Yesterday",
    },
    "chat.yolo_on": {
        "ar": "YOLO مفعّل ✓",
        "en": "YOLO on ✓",
    },
    "chat.yolo_running": {
        "ar": "YOLO مفعّل — جارٍ التشغيل…",
        "en": "YOLO on — running…",
    },
    "chat.setup_title": {
        "ar": "أعدّ كاظمه",
        "en": "Set up Kazma",
    },
    "chat.setup_subtitle": {
        "ar": "تحتاج كاظمه إلى نموذج ذكاء اصطناعي قبل أن تجيب. يربط دليل الإعداد نموذجًا في بضع دقائق: "
              "مزوّدًا سحابيًا بمفتاح API، أو نموذجًا على هذا الجهاز.",
        "en": "Kazma needs an AI model before it can answer. The setup guide connects one in a few "
              "minutes: a cloud provider with an API key, or a model on this computer.",
    },
    "chat.setup_api_key": {
        "ar": "مفتاح API",
        "en": "API key",
    },
    "chat.setup_start": {
        "ar": "ابدأ دليل الإعداد",
        "en": "Start the setup guide",
    },
    "chat.notify_done_title": {
        "ar": "كاظمه — اكتملت المهمة",
        "en": "Kazma — task finished",
    },
    "chat.notify_done_body": {
        "ar": "اكتملت مهمتك.",
        "en": "Your task completed.",
    },
    "chat.placeholder_paused": {
        "ar": "وافق أعلاه — أو /steer /abort /long /yolo",
        "en": "Approve above — or /steer /abort /long /yolo",
    },
    "chat.send_title": {
        "ar": "إرسال (Enter / Ctrl+Enter)",
        "en": "Send (Enter / Ctrl+Enter)",
    },
    "chat.send_steer": {
        "ar": "إرسال توجيه أو أمر",
        "en": "Send steer or command",
    },
    "chat.session_empty": {
        "ar": "لا توجد رسائل في هذه الجلسة بعد.",
        "en": "No messages in this session yet.",
    },
    "chat.mode_chat": {
        "ar": "محادثة",
        "en": "Chat",
    },
    "chat.mode_long": {
        "ar": "مطوّل",
        "en": "Long",
    },
    "chat.mode_mission": {
        "ar": "مهمة",
        "en": "Mission",
    },
    "chat.hitl_on": {
        "ar": "الموافقات مفعّلة",
        "en": "HITL on",
    },
    "chat.tok_unit": {
        "ar": "رمز",
        "en": "tok",
    },
    "chat.cost_unknown": {
        "ar": "السعر غير معروف",
        "en": "price unknown",
    },
    # A reply's tokens per second, in its footer beside the time, tokens, cost
    # and model (kazma_ui.turn_usage.turn_rate): {rate} is a number, "42.3".
    "chat.tokens_per_second": {
        "ar": "{rate} رمز/ث",
        "en": "{rate} t/s",
    },
    "chat.tokens_per_second_title": {
        "ar": "رموز الإخراج في كل ثانية أمضاها النموذج في كتابة هذا الرد",
        "en": "Output tokens per second the model spent writing this reply",
    },
    "chat.cost_badge_unknown": {
        "ar": "$ —",
        "en": "$ —",
    },
    "chat.cost_unknown_title": {
        "ar": "بعض طلبات هذه المحادثة إلى النموذج ليس لها سعر معروف. حدّده في الإعدادات ← المزودون والموصلات ← النماذج ← تفاصيل النماذج.",
        "en": "Some of this chat’s model calls have no known price. Set it in Settings → Providers & Connectors → Models → Model details.",
    },
    "chat.ctx_sent": {
        "ar": "أُرسل إلى النموذج في آخر استدعاء: {tokens} (التعليمات والأدوات والذاكرة وهذه المحادثة)",
        "en": "Sent to the model in the last call: {tokens} (instructions, tools, memory and this conversation)",
    },
    "chat.ctx_estimate": {
        "ar": "تقدير ~{n}",
        "en": "~{n} estimated",
    },
    "chat.ctx_estimate_title": {
        "ar": "تقدير من النص الظاهر وحده: {size}. يظهر الحجم الحقيقي لما يُرسل إلى النموذج بعد جوابه التالي.",
        "en": "Estimated from the visible text only: {size}. What the model is really sent shows after its next answer.",
    },
    "chat.ctx_unit": {
        "ar": "سياق",
        "en": "ctx",
    },
    "chat.skip_approvals_session": {
        "ar": "تخطَّ موافقات الأدوات الخطرة في هذه الجلسة",
        "en": "Skip danger-tool approvals for this session",
    },
    "chat.cap_unrestricted": {
        "ar": "بلا قيود",
        "en": "Unrestricted",
    },
    "chat.cap_unrestricted_hint": {
        "ar": "مهمة + YOLO — أنجز هذا العمل دون أن تسأل",
        "en": "Mission + YOLO — finish this job without asking",
    },
    "chat.cap_unrestricted_short_hint": {
        "ar": "مهمة + YOLO — أنجز هذا العمل",
        "en": "Mission + YOLO — finish this job",
    },
    "chat.help_chip": {
        "ar": "مساعدة",
        "en": "help",
    },
    "chat.loading_models": {
        "ar": "— جارٍ تحميل النماذج —",
        "en": "— loading models —",
    },
    "chat.ws_status": {
        "ar": "الاتصال",
        "en": "Connection",
    },
    "chat.ws_connected": {
        "ar": "متصل",
        "en": "connected",
    },
    "chat.ws_connecting": {
        "ar": "جارٍ الاتصال",
        "en": "connecting",
    },
    "chat.ws_disconnected": {
        "ar": "غير متصل",
        "en": "disconnected",
    },
    "chat.record_voice": {
        "ar": "تسجيل صوتي",
        "en": "Record voice",
    },
    "chat.record_voice_hint": {
        "ar": "تسجيل صوتي (اضغط مطوّلًا للتسجيل)",
        "en": "Record voice (Hold to record)",
    },
    "chat.live_voice": {
        "ar": "محادثة صوتية مباشرة",
        "en": "Live duplex voice",
    },
    "chat.live_voice_hint": {
        "ar": "محادثة صوتية مباشرة (قاطع متى شئت)",
        "en": "Live duplex voice (interrupt anytime)",
    },
    "chat.modes": {"ar": "الأوضاع", "en": "Modes"},
    "chat.cap_toolbar": {
        "ar": "ميزانية الدور والموافقات",
        "en": "Turn budget and HITL",
    },
    "chat.cap_status_hint": {
        "ar": "ميزانية الدور الحالية",
        "en": "Current turn budget",
    },
    "chat.cap_budget": {
        "ar": "الميزانية",
        "en": "Budget",
    },
    "chat.cap_long_hint": {
        "ar": "ميزانية مطوّلة للمهمة التالية. الموافقات تبقى مفعّلة",
        "en": "Long budget for the next task. Approvals stay on",
    },
    "chat.cap_mission_hint": {
        "ar": "مثل مطوّل: ميزانية المهمة التالية المطوّلة",
        "en": "Same as Long: the Long budget for the next task",
    },
    "chat.cap_plan_hint": {
        "ar": "افحص واقترح — الكتابة والتنفيذ ممنوعان حتى /plan go",
        "en": "Inspect and propose — write/exec blocked until /plan go",
    },
    "chat.cap_approvals": {
        "ar": "الموافقات",
        "en": "Approvals",
    },
    "chat.cap_yolo_hint": {
        "ar": "تخطَّ موافقات الأدوات الخطرة",
        "en": "Skip danger-tool approvals",
    },
    "chat.inspect_turn": {"en": "Inspect this turn", "ar": "استعرض تفاصيل الجولة"},
    "chat.show_latest": {"en": "Show latest", "ar": "اعرض أحدث جولة"},
    "chat.pick_turn": {"en": "Choose a turn to see its details.", "ar": "اختر جولة لعرض تفاصيلها."},
    "chat.models_read_failed": {"en": "Could not load models", "ar": "تعذّر تحميل النماذج"},
    "chat.add_actions": {
        "ar": "إضافة ملف أو استخدام الصوت أو تغيير الوضع",
        "en": "Add files, use voice or change mode",
    },
    "chat.turn_off_mode": {
        "ar": "إيقاف {mode}",
        "en": "Turn off {mode}",
    },
    "chat.capacity_unavailable": {
        "ar": "تعذّر التحقق من الوضع والحدود",
        "en": "Could not check modes and limits",
    },
    "chat.cap_reset": {
        "ar": "إعادة الضبط",
        "en": "Reset",
    },
    "chat.cap_reset_hint": {
        "ar": "استعادة الميزانية الأساسية والموافقات",
        "en": "Restore baseline budget and HITL",
    },
    "chat.session_usage": {
        "ar": "استهلاك الجلسة",
        "en": "Session usage",
    },
    "chat.session_heading": {
        "ar": "الجلسة {id}",
        "en": "Session {id}",
    },
    "chat.yolo_active": {
        "ar": "YOLO مفعّل",
        "en": "YOLO on",
    },
    "chat.generation_stopped": {
        "ar": "توقف التوليد",
        "en": "Generation stopped",
    },
    "chat.file_read_failed": {
        "ar": "تعذّرت قراءة {name}",
        "en": "Failed to read {name}",
    },
    "chat.file_too_large": {
        "ar": "الملف كبير جدًا (الحد 20MB): {name}",
        "en": "File too large (max 20MB): {name}",
    },
    "chat.upload_failed": {
        "ar": "فشل الرفع: {error}",
        "en": "Upload failed: {error}",
    },
    "chat.provider_unknown": {
        "ar": "غير معروف",
        "en": "Unknown",
    },
    "chat.models_active": {
        "ar": "النشط",
        "en": "Active",
    },
    "chat.model_switch_failed": {
        "ar": "فشل طلب تبديل النموذج",
        "en": "Model switch request failed",
    },
    "chat.aborting_task": {
        "ar": "⛔ جارٍ إيقاف المهمة…",
        "en": "⛔ Aborting task…",
    },
    "chat.no_task_to_steer": {
        "ar": "لا مهمة نشطة لتوجيهها.",
        "en": "No active task to steer.",
    },
    "chat.steer_failed": {
        "ar": "فشل التوجيه: {reason}",
        "en": "Steer failed: {reason}",
    },
    # Steering, feedback, read-aloud, pin and session-load messages
    # (2026-10-01): chat.js wrote these in English in every language.
    "chat.abort_task_title": {
        "ar": "أوقف المهمة الجارية",
        "en": "Abort the running task",
    },
    "chat.send_steer_title": {
        "ar": "أرسل التوجيه (Enter)",
        "en": "Send steer (Enter)",
    },
    "chat.type_steer_title": {
        "ar": "اكتب توجيهك ثم اضغط Enter",
        "en": "Type your steer, then Enter",
    },
    "chat.steer_queued": {
        "ar": "التوجيه في الانتظار — أضف ملاحظتك ثم اضغط Enter لتطبيقها.",
        "en": "Steer queued — add your note, then Enter to apply.",
    },
    "chat.steer_no_task_send_first": {
        "ar": "لا مهمة نشطة لتوجيهها — أرسل رسالة أولًا.",
        "en": "No active task to steer — send a message first.",
    },
    "chat.steer_pausing": {
        "ar": "⏸️ جارٍ إيقاف المهمة مؤقتًا لتطبيق توجيهك…",
        "en": "⏸️ Pausing task to apply your steer…",
    },
    "chat.steer_noted": {
        "ar": "🧭 سُجّل التوجيه — يُطبَّق في الخطوة التالية.",
        "en": "🧭 Steer noted — applying on the next step.",
    },
    "chat.steer_no_paused_task": {
        "ar": "لا مهمة متوقفة — تُرسل كرسالة جديدة.",
        "en": "No paused task — sending as a new message.",
    },
    "chat.steer_next_step": {
        "ar": "سيُطبَّق التوجيه في الخطوة التالية (تعذّر الإيقاف في الوقت المناسب).",
        "en": "Steer will apply on the next step (could not pause in time).",
    },
    "chat.steer_steering_paused": {
        "ar": "🧭 جارٍ توجيه المهمة المتوقفة بملاحظتك.",
        "en": "🧭 Steering the paused task with your note.",
    },
    "chat.unknown_command": {
        "ar": "أمر غير معروف {command} — يُرسل على أي حال. يعرض /help الأوامر المتاحة هنا.",
        "en": "Unknown command {command} — sending anyway. /help lists what works here.",
    },
    "chat.feedback_thanks": {
        "ar": "👍 شكرًا على رأيك!",
        "en": "👍 Thanks for the feedback!",
    },
    "chat.feedback_improve": {
        "ar": "👎 فهمت. سأحاول أن أتحسّن.",
        "en": "👎 Got it. I'll try to improve.",
    },
    "chat.msg_stop_reading": {
        "ar": "أوقف القراءة",
        "en": "Stop reading",
    },
    "chat.session_pinned": {
        "ar": "ثُبّتت الجلسة",
        "en": "Session pinned",
    },
    "chat.session_unpinned": {
        "ar": "أُلغي تثبيت الجلسة",
        "en": "Session unpinned",
    },
    "chat.session_id_label": {
        "ar": "معرّف الجلسة",
        "en": "Session ID",
    },
    "chat.session_messages_failed": {
        "ar": "تعذّر تحميل الرسائل: {error}",
        "en": "Failed to load messages: {error}",
    },
    "chat.session_messages_retrying": {
        "ar": "تعذّر تحميل رسائل الجلسة{detail} — جارٍ إعادة المحاولة…",
        "en": "Failed to load session messages{detail} — retrying…",
    },
    "chat.model_default_option": {
        "ar": "— الافتراضي —",
        "en": "— default —",
    },
    "chat.clarification_needed": {
        "ar": "مطلوب توضيح",
        "en": "Clarification Needed",
    },
    "chat.gate_resolving": {
        "ar": "جارٍ التنفيذ…",
        "en": "Resolving…",
    },
    "chat.gate_failed_retry": {
        "ar": "فشل — أعد المحاولة",
        "en": "Failed — retry",
    },
    "chat.loading_messages": {
        "ar": "جارٍ تحميل الرسائل…",
        "en": "Loading messages…",
    },
    "chat.no_reply_title": {
        "ar": "انتهى الدور بلا رد — راجع منطقة الرسائل أو window.KazmaChat.diagnostics()",
        "en": "Turn ended without a reply — see the message area or window.KazmaChat.diagnostics()",
    },
    "chat.yolo_session_on": {
        "ar": "YOLO مفعّل لهذه الجلسة — تُعتمد الأدوات الخطرة تلقائيًا",
        "en": "YOLO on for this session — danger tools auto-approved",
    },
    "chat.tool_allowed_session": {
        "ar": "سُمح بـ {tool} لهذه الجلسة (~30 دقيقة)",
        "en": "Allowed {tool} for this session (~30m)",
    },
    "chat.edit_resend_hint": {
        "ar": "عدّل رسالتك واضغط Enter لإعادة الإرسال",
        "en": "Edit your message and press Enter to resend",
    },
    "chat.copied": {
        "ar": "نُسخ إلى الحافظة",
        "en": "Copied to clipboard",
    },
    "chat.nothing_to_read": {
        "ar": "لا شيء يُقرأ في هذه الرسالة",
        "en": "Nothing to read in this message",
    },
    "chat.memory_setting_failed": {
        "ar": "فشل ضبط الذاكرة",
        "en": "Memory setting failed",
    },
    "chat.pin_failed": {
        "ar": "فشل التثبيت",
        "en": "Pin failed",
    },
    "chat.session_archived": {
        "ar": "أُرشفت الجلسة",
        "en": "Session archived",
    },
    "chat.archive_failed": {
        "ar": "فشلت الأرشفة",
        "en": "Archive failed",
    },
    "chat.session_restored": {
        "ar": "استُرجعت الجلسة",
        "en": "Session restored",
    },
    "chat.restore_failed": {
        "ar": "فشل الاسترجاع",
        "en": "Restore failed",
    },
    "chat.copied_session_id": {
        "ar": "نُسخ المعرّف — /session {id} في Telegram/Discord",
        "en": "Copied ID — /session {id} on Telegram/Discord",
    },
    "chat.rename_session": {
        "ar": "إعادة تسمية الجلسة",
        "en": "Rename session",
    },
    "chat.session_title_label": {
        "ar": "عنوان الجلسة",
        "en": "Session title",
    },
    "chat.session_renamed": {
        "ar": "أُعيدت تسمية الجلسة",
        "en": "Session renamed",
    },
    "chat.rename_failed": {
        "ar": "فشلت إعادة التسمية",
        "en": "Rename failed",
    },
    "chat.wait_or_abort": {
        "ar": "انتظر حتى ينتهي التوليد أو أوقفه أولًا",
        "en": "Please wait for generation to finish or abort first",
    },
    "chat.forget_failed": {
        "ar": "فشل النسيان",
        "en": "Forget failed",
    },
    "chat.context_compacted": {
        "ar": "ضُغط السياق السابق",
        "en": "Earlier context compacted",
    },
    "chat.untitled_chat": {
        "ar": "محادثة جديدة",
        "en": "New chat",
    },
    "chat.context_was_compacted": {
        "ar": "ضُغط السياق السابق",
        "en": "Earlier context was compacted",
    },
    "chat.typing_thinking": {
        "ar": "يفكّر",
        "en": "Thinking",
    },
    "chat.needs_clarification": {
        "ar": "يحتاج إلى توضيح",
        "en": "Needs clarification",
    },
    "chat.approval_failed": {
        "ar": "فشلت الموافقة",
        "en": "Approval failed",
    },
    "chat.phase_queued": {
        "ar": "جارٍ البدء…",
        "en": "Starting…",
    },
    "chat.phase_approval_required": {
        "ar": "مطلوب موافقة",
        "en": "Approval required",
    },
    "chat.phase_resuming": {
        "ar": "جارٍ الاستئناف",
        "en": "Resuming",
    },
    "chat.phase_stopping": {
        "ar": "جارٍ الإيقاف…",
        "en": "Stopping…",
    },
    "chat.phase_no_answer": {
        "ar": "انتهى دون إجابة",
        "en": "Ended without an answer",
    },
    "chat.phase_completed": {
        "ar": "اكتمل",
        "en": "Completed",
    },
    "chat.phase_failed": {
        "ar": "فشل",
        "en": "Failed",
    },
    "chat.phase_cancelled": {
        "ar": "توقف",
        "en": "Stopped",
    },
    "chat.phase_recovering": {
        "ar": "جارٍ الاستعادة…",
        "en": "Recovering…",
    },
    "chat.phase_interrupted": {
        "ar": "انقطع",
        "en": "Interrupted",
    },
    "chat.hitl_title": {
        "ar": "⚠ مطلوب موافقة",
        "en": "⚠ Approval Required",
    },
    "chat.hitl_tool_label": {
        "ar": "الأداة:",
        "en": "Tool:",
    },
    "chat.hitl_args_label": {
        "ar": "المعاملات:",
        "en": "Args:",
    },
    "chat.hitl_tip_yolo": {
        "ar": "تلميح: <strong>السماح بالأداة</strong> يوقف تكرار الطلب لهذه الأداة فقط. <strong>جلسة YOLO</strong> تتخطى كل أداة خطرة (الأصلية وأدوات MCP) حتى <code>/yolo off</code> أو انتهاء المدة.",
        "en": "Tip: <strong>Allow tool</strong> stops repeat prompts for this tool only. <strong>YOLO session</strong> skips every danger tool (native + MCP) until you <code>/yolo off</code> or TTL.",
    },
    # Spaces S2-05: a card goes to the person it asks; anyone else watching
    # the chat sees it waiting, with no buttons.
    "chat.hitl_waiting_for": {
        "ar": "بانتظار ردّ {names}",
        "en": "Waiting for {names} to answer",
    },
    # A message to a chat that was deleted, or moved to another space
    # (Spaces S2-12): nothing written late brings a chat back.
    "chat.chat_was_deleted": {
        "ar": "حُذفت هذه المحادثة أو نُقلت إلى مساحة أخرى.",
        "en": "This chat was deleted or moved to another space.",
    },
    # A chat id that is not the caller's, answered as one that does not
    # exist (thread_ownership.not_callers_chat, 2026-12-10).
    "chat.chat_not_found": {
        "ar": "لم يُعثر على هذه المحادثة.",
        "en": "This chat was not found.",
    },
    "chat.chat_gone": {
        "ar": "حُذفت هذه المحادثة أو نُقلت إلى مساحة أخرى، فلم تُرسل رسالتك. أرسلها في محادثة جديدة.",
        "en": "This chat was deleted or moved to another space, so your message was not sent. Send it in a new chat.",
    },
    # Spaces S2-03: a model the person may not use is refused before the
    # turn runs.
    "chat.model_not_allowed": {
        "ar": "⚠️ النموذج {model} ليس من النماذج المتاحة لك، فلم يُرسل شيء. اختر نموذجًا آخر من قائمة النماذج، أو اطلب من المسؤول، فهو يختار نماذج كل شخص في الإعدادات > الأشخاص.",
        "en": "⚠️ The model {model} is not one you may use, so nothing was sent. Choose another model in the model picker, or ask the admin, who chooses each person's models in Settings > People.",
    },
    # What a one-time card takes (its answers): why it asked is its reasons'
    # (chat.hitl_note_*). It said "This tool always requires approval" on a
    # card that asked for another reason (the card's reasons, 2026-12-18).
    "chat.hitl_tip_always": {
        "ar": "هذه البطاقة تقبل <strong>موافقة لمرة واحدة</strong> فقط: لا يتخطاها YOLO ولا أذونات الجلسة.",
        "en": "This card takes a <strong>one-time approval</strong> only: YOLO and session grants cannot skip it.",
    },
    # The tip where YOLO is off for the install: Allow tool alone.
    "chat.hitl_tip_tool": {
        "ar": "تلميح: <strong>السماح بالأداة</strong> يوقف تكرار الطلب لهذه الأداة فقط.",
        "en": "Tip: <strong>Allow tool</strong> stops repeat prompts for this tool only.",
    },
    # The card's notes: the same words as kazma_core/safety/card_notes.py
    # NOTE_TEXT (tests/test_outside_text_fetch.py holds them equal).
    "chat.hitl_note_outside_fetch": {
        "ar": "هذا العنوان جاء من نص قرأته كاظمه، لا منك ولا من نتيجة بحث: {host}",
        "en": "This address came from text Kazma read, not from you or a search result: {host}",
    },
    "chat.hitl_note_outside_memory": {
        "ar": "استدعت هذه المحادثة ذكرى تقتبس نصًا من الخارج (صفحة ويب أو ملف أو رسالة محوّلة)، لذلك تستأذنك "
              "كاظمه قبل كل إجراء.",
        "en": "This chat recalled a memory that quotes outside text (a web page, a file or a forward), so Kazma "
              "asks before each action.",
    },
    # Why a card asked (card_notes.REASON_CODES), each said on every surface.
    "chat.hitl_note_repeat_unread": {
        "ar": "لم تستطع كاظمه التحقق إن كان هذا يكرر شيئًا تم من قبل في هذه المحادثة، لذلك لن تنفّذه الآن، "
              "وستسأل مرة أخرى حين تستطيع التحقق.",
        "en": "Kazma could not check whether this repeats something done earlier in this chat, so it will not "
              "run it now; it asks again once it can check.",
    },
    "chat.hitl_note_always_ask": {
        "ar": "هذه الأداة تطلب موافقتك في كل مرة: لا يتخطاها YOLO ولا الأذونات.",
        "en": "This tool asks you every time: YOLO and grants cannot skip it.",
    },
    "chat.hitl_note_git_write": {
        "ar": "أمر git هذا يغيّر المستودع، لذلك يطلب موافقتك في كل مرة، حتى في وضع YOLO.",
        "en": "This git command changes the repository, so it asks every time, YOLO included.",
    },
    "chat.hitl_note_set_to_ask": {
        "ar": "هذه الأداة في قائمة الأدوات التي تتطلب موافقة (الإعدادات)، لذلك تطلب موافقتك أولًا.",
        "en": "This tool is on the list of tools that require approval (Settings), so it asks first.",
    },
    "chat.hitl_note_risk_tier": {
        "ar": "هذه الأداة مصنّفة خطرة، لذلك تطلب موافقتك قبل أن تعمل.",
        "en": "This tool is marked as risky, so it asks before it runs.",
    },
    "chat.hitl_note_unclassified": {
        "ar": "لا تعرف كاظمه درجة خطورة هذه الأداة، لذلك تطلب موافقتك قبل أن تعمل.",
        "en": "Kazma has no risk level for this tool, so it asks before it runs.",
    },
    "chat.hitl_note_mcp_not_allowlisted": {
        "ar": "هذه الأداة من خادم MCP متصل، وليست في قائمة أدواته التي تعمل دون موافقة.",
        "en": "This tool comes from a connected MCP server and is not on the list of its tools that run "
              "without asking.",
    },
    "chat.hitl_note_mcp_outside_space": {
        "ar": "في هذه المساحة تطلب كل أداة من خادم MCP متصل موافقتك أولًا.",
        "en": "In this space every tool from a connected MCP server asks first.",
    },
    "chat.hitl_note_answered_card": {
        "ar": "كان هذا الاستدعاء في بطاقة أُجيب عنها، وتلك الإجابة هي التي تقرّر أمره.",
        "en": "This call was on a card that was already answered, and that answer decides it.",
    },
    "chat.hitl_note_reason_of": {
        "ar": "{reason} ({tools})",
        "en": "{reason} ({tools})",
    },
    "chat.hitl_note_git_programs": {
        "ar": "هذا المستودع يحدد برامج يشغّلها git لهذا الأمر: {items}",
        "en": "This repository sets programs git runs for this command: {items}",
    },
    "chat.hitl_note_readd_deletes": {
        "ar": "طلبت إعادة إضافة المنشورات أو جدولتها؛ هذا يحذف منشورات منشورة.",
        "en": "You asked to re-add or schedule posts; this deletes published ones.",
    },
    "chat.hitl_note_already_done": {
        "en": "Already done at {when}: {tool}{where}. Do this one too?",
        "ar": "تم هذا من قبل في {when}: {tool}{where}. هل تنفّذ هذا أيضًا؟",
    },
    "chat.hitl_note_repeat_unknown": {
        "en": "Tried at {when}: {tool}{where}, and whether it happened is unknown. Send it again, say it went "
              "out, or skip it.",
        "ar": "جرت محاولة في {when}: {tool}{where}، ولا يُعرف إن تمت. أرسله مرة أخرى، أو قل إنه تم إرساله، أو تخطَّه.",
    },
    "chat.hitl_note_note_where": {
        "en": " to {destination}",
        "ar": " إلى {destination}",
    },
    # The answers of a repeat card (effect_journal.CARD_ANSWERS), its buttons
    # on the chat page and in the chat apps.
    "chat.hitl_effect_again": {
        "ar": "أرسله مرة أخرى",
        "en": "Send it again",
    },
    "chat.hitl_effect_too": {
        "ar": "نفّذ هذا أيضًا",
        "en": "Do this one too",
    },
    "chat.hitl_effect_went_out": {
        "ar": "تم إرساله",
        "en": "It went out",
    },
    "chat.hitl_effect_skip": {
        "ar": "تخطَّ",
        "en": "Skip",
    },
    "chat.hitl_effect_no": {
        "ar": "لا",
        "en": "No",
    },
    "chat.hitl_effect_tip": {
        "ar": "قد يكرر هذا شيئًا تم من قبل، ولا تقرر كاظمه ذلك: لا يجيب هنا إلا صاحب المهمة أو مالك المساحة.",
        "en": "This may repeat something done before, and Kazma does not decide that: only the person whose "
              "task it is, or this space's owner, answers here.",
    },
    "chat.hitl_note_forget_mentions_forms": {
        "ar": "نسيان كل ما يذكر “{text}”. ما سينساه نهائيًا: {total}. كل صيغ الكلمات في الذاكرة (✓ تُنسى، ○ تبقى):",
        "en": "Forget everything that mentions “{text}”. What it forgets for good: {total}. Every form of the words in memory (✓ forgotten, ○ kept):",
    },
    "chat.hitl_note_forget_mentions_none": {
        "ar": "نسيان كل ما يذكر “{text}”. لن يُنسى شيء الآن.",
        "en": "Forget everything that mentions “{text}”. Nothing would be forgotten now.",
    },
    "chat.hitl_note_forget_not_shown": {
        "ar": "لم يُنسَ شيء: صيغ هذه البطاقة لم تُعرض هنا. أجب عليها حيث تُعرض كل صيغة تُنسى (المحادثة، تطبيق المحادثة، واجهة الطرفية أو kazma ask).",
        "en": "Nothing was forgotten: this card's forms were not shown here. Answer it where every form it forgets is listed (the chat, a chat app, the terminal UI or kazma ask).",
    },
    "chat.hitl_note_forget_receipt_stale": {
        "ar": "لم يُنسَ شيء: إيصال هذه الموافقة لا يطابق هذه البطاقة الآن. راجع صيغها هنا ووافق مرة أخرى.",
        "en": "Nothing was forgotten: this approval's receipt does not match this card now. Check its forms here and approve again.",
    },
    "chat.hitl_note_refs_settled": {
        "ar": "لا تُحفظ ملاحظات هذه البطاقة بعد الرد عليها.",
        "en": "This card's notes are not kept once it is answered.",
    },
    "chat.hitl_note_refs_unread": {
        "ar": "تعذّرت قراءة ملاحظات هذه البطاقة، فلا يمكن الموافقة عليها هنا: ارفضها، أو افتح هذه المحادثة من جديد.",
        "en": "This card's notes could not be read, so it cannot be approved here: deny it, or open this chat again.",
    },
    "chat.hitl_note_forget_form_chosen": {
        "ar": "✓ {form} — {count}، {kind}",
        "en": "✓ {form} — {count}, {kind}",
    },
    "chat.hitl_note_forget_form_kept": {
        "ar": "○ {form} — {count}، {kind}",
        "en": "○ {form} — {count}, {kind}",
    },
    "chat.hitl_note_forget_form_none_now": {
        "ar": "لا شيء الآن",
        "en": "none now",
    },
    "chat.hitl_note_forget_kind_exact": {
        "ar": "الكلمات كما كُتبت",
        "en": "the words as written",
    },
    "chat.hitl_note_forget_kind_chosen": {
        "ar": "مختارة",
        "en": "chosen",
    },
    "chat.hitl_note_forget_kind_start": {
        "ar": "حرف كبير في أول جملة",
        "en": "a capital that starts a sentence",
    },
    "chat.hitl_note_forget_kind_case": {
        "ar": "بحالة أحرف أخرى",
        "en": "another case",
    },
    "chat.hitl_note_forget_kind_spelling": {
        "ar": "بكتابة أخرى",
        "en": "another spelling",
    },
    "chat.hitl_note_forget_kind_joined": {
        "ar": "موصولة أو مفصولة",
        "en": "written joined or apart",
    },
    "chat.hitl_note_forget_kind_prefixed": {
        "ar": "مع سابقة",
        "en": "with a prefix",
    },
    "chat.hitl_note_forget_kind_article": {
        "ar": "مع أل التعريف أو دونها",
        "en": "with or without the article",
    },
    "chat.hitl_note_forget_kind_attached": {
        "ar": "داخل معرّف أو بجانب أرقام",
        "en": "inside a handle or beside digits",
    },
    "chat.hitl_note_forget_kind_id": {
        "ar": "في اسم أو معرّف تحفظه كاظمه",
        "en": "in a name or id Kazma keeps",
    },
    "chat.hitl_note_forget_kind_other_alphabet": {
        "ar": "الاسم بالحروف الأخرى",
        "en": "the name in the other alphabet",
    },
    "chat.hitl_note_forget_forms_more": {
        "ar": "صيغ لم تُذكر هنا: {more}.",
        "en": "Forms not listed here: {more}.",
    },
    "chat.hitl_note_forget_own_only": {
        "ar": "في هذه المساحة المشتركة تُنسى رسائلك أنت والحقائق عنك فقط؛ ويستطيع مالك المساحة نسيان الباقي.",
        "en": "In this shared space it forgets only your own messages and the facts about you; the space's owner can forget the rest.",
    },
    "chat.hitl_note_forget_too_many": {
        "ar": "الصيغ أكثر مما تتسع له هذه البطاقة: ضيّق الطلب، أو أجب على البطاقة في محادثة كاظمه على الويب، فهي تعرض كل صيغة تُنسى.",
        "en": "Too many forms to show here: narrow the request, or answer this card in Kazma's web chat, which lists every form it forgets.",
    },
    "chat.hitl_note_forget_turn_facts": {
        "ar": "كل ذكرى تُنسى تُنسى معها الحقائق التي تعلّمتها كاظمه من رسالتها.",
        "en": "Each memory forgotten takes with it the facts its message taught.",
    },
    "chat.hitl_note_forget_examples_web": {
        "ar": "أمثلة كل صيغة في هذه البطاقة في محادثة كاظمه على الويب.",
        "en": "Examples of each form are on this card in Kazma's web chat.",
    },
    # A forget card whose examples (and the receipt that they were delivered)
    # could not be read: it cannot be approved here (kazma_ui.forget_receipt).
    "chat.hitl_note_forget_unread": {
        "ar": "تعذّرت قراءة أمثلة الصيغ، فلا يمكن الموافقة على هذه البطاقة هنا: ارفضها، أو افتح هذه المحادثة من جديد.",
        "en": "The forms' examples could not be read, so this card cannot be approved here: "
              "deny it, or open this chat again.",
    },
    "chat.hitl_note_forget_forms_choose": {
        "ar": "لنسيان صيغ أخرى، ارفض، وقل لـ كاظمه أي الصيغ يُنسى.",
        "en": "To forget other forms, deny, and tell Kazma which forms to forget.",
    },
    "chat.hitl_approve_once": {
        "ar": "موافقة لمرة واحدة",
        "en": "Approve once",
    },
    "chat.hitl_approve_once_title": {
        "ar": "هذا الاستدعاء فقط",
        "en": "This call only",
    },
    "chat.hitl_allow_n.zero": {
        "ar": "السماح بهذه الأدوات للجلسة",
        "en": "Allow these {n} tools (session)",
    },
    "chat.hitl_allow_n.one": {
        "ar": "السماح بهذه الأداة للجلسة",
        "en": "Allow this tool (session)",
    },
    "chat.hitl_allow_n.two": {
        "ar": "السماح بهاتين الأداتين للجلسة",
        "en": "Allow these {n} tools (session)",
    },
    "chat.hitl_allow_n.few": {
        "ar": "السماح بهذه الأدوات ({n}) للجلسة",
        "en": "Allow these {n} tools (session)",
    },
    "chat.hitl_allow_n.many": {
        "ar": "السماح بهذه الأدوات ({n}) للجلسة",
        "en": "Allow these {n} tools (session)",
    },
    "chat.hitl_allow_n.other": {
        "ar": "السماح بهذه الأدوات ({n}) للجلسة",
        "en": "Allow these {n} tools (session)",
    },
    "chat.hitl_allow_n_title.zero": {
        "ar": "السماح بهذه الأدوات لمدة ~30 دقيقة في هذه الجلسة: {names}",
        "en": "Allow these {n} tools for ~30m in this session: {names}",
    },
    "chat.hitl_allow_n_title.one": {
        "ar": "السماح بهذه الأداة لمدة ~30 دقيقة في هذه الجلسة: {names}",
        "en": "Allow this tool for ~30m in this session: {names}",
    },
    "chat.hitl_allow_n_title.two": {
        "ar": "السماح بهاتين الأداتين لمدة ~30 دقيقة في هذه الجلسة: {names}",
        "en": "Allow these {n} tools for ~30m in this session: {names}",
    },
    "chat.hitl_allow_n_title.few": {
        "ar": "السماح بهذه الأدوات ({n}) لمدة ~30 دقيقة في هذه الجلسة: {names}",
        "en": "Allow these {n} tools for ~30m in this session: {names}",
    },
    "chat.hitl_allow_n_title.many": {
        "ar": "السماح بهذه الأدوات ({n}) لمدة ~30 دقيقة في هذه الجلسة: {names}",
        "en": "Allow these {n} tools for ~30m in this session: {names}",
    },
    "chat.hitl_allow_n_title.other": {
        "ar": "السماح بهذه الأدوات ({n}) لمدة ~30 دقيقة في هذه الجلسة: {names}",
        "en": "Allow these {n} tools for ~30m in this session: {names}",
    },
    "chat.hitl_allow_tool": {
        "ar": "السماح بالأداة (للجلسة)",
        "en": "Allow tool (session)",
    },
    "chat.hitl_allow_tool_title": {
        "ar": "السماح بهذه الأداة لمدة ~30 دقيقة في هذه الجلسة",
        "en": "Allow this tool for ~30m in this session",
    },
    "chat.hitl_yolo": {
        "ar": "جلسة YOLO",
        "en": "YOLO session",
    },
    "chat.hitl_yolo_title": {
        "ar": "تخطي كل الأدوات الخطرة لهذه الجلسة",
        "en": "Skip all danger tools for this session",
    },
    "chat.hitl_deny": {
        "ar": "رفض",
        "en": "Deny",
    },
    "chat.hitl_publish": {
        "ar": "المحتوى المراد نشره",
        "en": "Content to publish",
    },
    # An always-ask card names its public action (kazma_core.safety.public_actions).
    "chat.hitl_public_x_post": {
        "ar": "نشر على X — منشور عام لا يمكن التراجع عنه",
        "en": "Publish to X — public, can't be undone",
    },
    "chat.hitl_public_x_post_btn": {
        "ar": "انشر الآن",
        "en": "Post now",
    },
    "chat.hitl_public_x_schedule_post": {
        "ar": "جدولة منشور عام على X",
        "en": "Schedule a public post on X",
    },
    "chat.hitl_public_x_schedule_post_btn": {
        "ar": "جدولة المنشور",
        "en": "Schedule post",
    },
    "chat.hitl_public_x_schedule_repost": {
        "ar": "جدولة إعادة نشر على X",
        "en": "Schedule a repost on X",
    },
    "chat.hitl_public_x_schedule_repost_btn": {
        "ar": "جدولة إعادة النشر",
        "en": "Schedule repost",
    },
    "chat.hitl_public_x_delete_post": {
        "ar": "حذف منشور من X — لا يمكن التراجع عنه",
        "en": "Delete a post from X — can't be undone",
    },
    "chat.hitl_public_x_delete_post_btn": {
        "ar": "احذف المنشور",
        "en": "Delete post",
    },
    "chat.hitl_public_x_cancel_scheduled_post": {
        "ar": "إلغاء منشور مجدول على X",
        "en": "Cancel a scheduled X post",
    },
    "chat.hitl_public_x_cancel_scheduled_post_btn": {
        "ar": "ألغِ المنشور المجدول",
        "en": "Cancel scheduled post",
    },
    "chat.hitl_public_x_api_act": {
        "ar": "إجراء على X بحسابك — قد يراه الآخرون",
        "en": "Act on X with your account — others may see it",
    },
    "chat.hitl_public_x_api_act_btn": {
        "ar": "نفّذ على X",
        "en": "Run on X",
    },
    "chat.hitl_public_github_follow": {
        "ar": "متابعة مستخدمي جيت هاب هؤلاء — قد يراها الآخرون",
        "en": "Follow these GitHub users — others may see it",
    },
    "chat.hitl_public_github_follow_btn": {
        "ar": "تابع",
        "en": "Follow",
    },
    "chat.hitl_public_github_unfollow": {
        "ar": "إلغاء متابعة مستخدمي جيت هاب هؤلاء — قد يراها الآخرون",
        "en": "Unfollow these GitHub users — others may see it",
    },
    "chat.hitl_public_github_unfollow_btn": {
        "ar": "ألغِ المتابعة",
        "en": "Unfollow",
    },
    "chat.github_follow_heading": {
        "ar": "ستتم متابعة هذه الحسابات:",
        "en": "Will follow these logins:",
    },
    "chat.github_unfollow_heading": {
        "ar": "ستُلغى متابعة هذه الحسابات:",
        "en": "Will unfollow these logins:",
    },
    "chat.github_follow_more": {
        "ar": "و{n} غيرها، غير مشمولة",
        "en": "and {n} more, not included",
    },
    "chat.github_follow_unknown": {
        "ar": "غير معروف (لم يُكرَّر؛ تحقق منه في جيت هاب)",
        "en": "unknown (not repeated; check it on GitHub)",
    },
    "chat.github_follow_blocked": {
        "ar": "متوقف (نتيجة سابقة غير معروفة ولم يُتحقق منها؛ تحقق منها في جيت هاب)",
        "en": "blocked (an earlier outcome is unknown and could not be checked; check it on GitHub)",
    },
    "chat.hitl_public_note": {
        "ar": "هذا إجراء عام يُطلب له تأكيدك في كل مرة. اقرأ النص أعلاه قبل أن تجيب.",
        "en": "This is a public action and asks you every time. Read the text above before you answer.",
    },
    "chat.hitl_stored_proposal": {
        "ar": "المسودة المحفوظة {pid}",
        "en": "stored proposal {pid}",
    },
    "chat.hitl_verified": {
        "ar": "(مُطابق لما وافقت عليه):",
        "en": "(verified against what you approved):",
    },
    "chat.hitl_already_resolved": {
        "ar": "حُسم مسبقًا",
        "en": "Already resolved",
    },
    "chat.hitl_no_longer_pending": {
        "ar": "التنفيذ غير مؤكّد — تحقّق من نتيجة الأداة قبل بدء عمل جديد.",
        "en": "Execution unconfirmed — inspect the tool target before starting new work.",
    },
    "chat.hitl_status_denied": {
        "ar": "رُفض",
        "en": "Denied",
    },
    "chat.hitl_status_approved": {
        "ar": "تمت الموافقة",
        "en": "Approved",
    },
    "chat.hitl_status_running": {
        "ar": "جارٍ تطبيق القرار…",
        "en": "Applying decision…",
    },
    "chat.no_response_md": {
        "ar": "_لم يصل رد._ راجع سجلات الخادم أو الموافقات المعلّقة.",
        "en": "_No response received._ Check server logs or Pending Approvals.",
    },
    "chat.no_response_received": {
        "ar": "لم يصل رد.",
        "en": "No response received.",
    },
    "chat.you_avatar": {
        "ar": "أنت",
        "en": "You",
    },
    "chat.slash_commands_heading": {
        "ar": "أوامر الشرطة المائلة",
        "en": "Slash commands",
    },
    "chat.slash_allow_tool_tip": {
        "ar": "مع الأدوات الخطرة يمكنك أيضًا **السماح بالأداة (للجلسة)** لإيقاف تكرار الطلب دون تفعيل YOLO كاملًا.",
        "en": "On danger tools you can also **Allow tool (session)** to stop repeat prompts without full YOLO.",
    },
    "chat.msg_edit": {
        "ar": "تعديل",
        "en": "Edit",
    },
    "chat.msg_copy": {
        "ar": "نسخ",
        "en": "Copy",
    },
    "chat.msg_copied": {
        "ar": "تم النسخ",
        "en": "Copied",
    },
    "chat.msg_regenerate": {
        "ar": "إعادة التوليد",
        "en": "Regenerate",
    },
    "chat.msg_read_aloud": {
        "ar": "قراءة بصوت عالٍ",
        "en": "Read aloud",
    },
    "chat.msg_read_aloud_aria": {
        "ar": "اقرأ هذه الرسالة بصوت عالٍ",
        "en": "Read this message aloud",
    },
    "chat.msg_helpful": {
        "ar": "مفيد",
        "en": "Helpful",
    },
    "chat.msg_not_helpful": {
        "ar": "غير مفيد",
        "en": "Not helpful",
    },
    "chat.session_msgs.zero": {
        "ar": "لا رسائل",
        "en": "{n} msgs",
    },
    "chat.session_msgs.one": {
        "ar": "رسالة واحدة",
        "en": "1 msg",
    },
    "chat.session_msgs.two": {
        "ar": "رسالتان",
        "en": "{n} msgs",
    },
    "chat.session_msgs.few": {
        "ar": "{n} رسائل",
        "en": "{n} msgs",
    },
    "chat.session_msgs.many": {
        "ar": "{n} رسالة",
        "en": "{n} msgs",
    },
    "chat.session_msgs.other": {
        "ar": "{n} رسالة",
        "en": "{n} msgs",
    },
    "chat.hitl_wants_to_run": {
        "ar": "يريد الوكيل تشغيل:",
        "en": "Agent wants to run:",
    },
    "chat.hitl_wants_to_run_n.zero": {
        "ar": "يريد الوكيل تشغيل أدوات خطرة:",
        "en": "Agent wants to run {n} danger tools:",
    },
    "chat.hitl_wants_to_run_n.one": {
        "ar": "يريد الوكيل تشغيل أداة خطرة واحدة:",
        "en": "Agent wants to run 1 danger tool:",
    },
    "chat.hitl_wants_to_run_n.two": {
        "ar": "يريد الوكيل تشغيل أداتين خطرتين:",
        "en": "Agent wants to run {n} danger tools:",
    },
    "chat.hitl_wants_to_run_n.few": {
        "ar": "يريد الوكيل تشغيل {n} أدوات خطرة:",
        "en": "Agent wants to run {n} danger tools:",
    },
    "chat.hitl_wants_to_run_n.many": {
        "ar": "يريد الوكيل تشغيل {n} أداة خطرة:",
        "en": "Agent wants to run {n} danger tools:",
    },
    "chat.hitl_wants_to_run_n.other": {
        "ar": "يريد الوكيل تشغيل {n} أداة خطرة:",
        "en": "Agent wants to run {n} danger tools:",
    },
    "chat.node_label": {
        "ar": "العقدة",
        "en": "Node",
    },
    "chat.slash.yolo": {
        "ar": "تخطَّ موافقات الأدوات الخطرة في هذه الجلسة (مؤقتًا)",
        "en": "Skip danger-tool approvals for this session (TTL)",
    },
    "chat.slash.yolo_off": {
        "ar": "أعد الموافقات وامسح أذونات الأدوات",
        "en": "Restore HITL approvals + clear tool grants",
    },
    "chat.slash.yolo_status": {
        "ar": "اعرض حالة YOLO والأذونات في هذه الجلسة",
        "en": "Show YOLO / grant status for this session",
    },
    "chat.slash.long": {
        "ar": "ميزانية مطوّلة للمهمة التالية",
        "en": "Long budget for the next task",
    },
    "chat.slash.long_on": {
        "ar": "ميزانية مطوّلة — الموافقات تبقى مفعّلة",
        "en": "Long budget — approvals stay on",
    },
    "chat.slash.long_mission": {
        "ar": "مثل مطوّل: ميزانية المهمة التالية المطوّلة",
        "en": "Same as Long: the Long budget for the next task",
    },
    "chat.slash.long_yolo": {
        "ar": "ميزانية مطوّلة مع تخطي موافقات الأدوات الخطرة",
        "en": "Long budget and skip danger-tool approvals",
    },
    "chat.slash.unrestricted": {
        "ar": "ميزانية بلا قيود، مع YOLO",
        "en": "Unrestricted budget, and YOLO",
    },
    "chat.slash.unrestricted_off": {
        "ar": "ارجع إلى الميزانية العادية وأعد الموافقات",
        "en": "Back to Standard, and restore approvals",
    },
    "chat.slash.long_off": {
        "ar": "ارجع إلى الميزانية العادية (الموافقات كما هي)",
        "en": "Back to Standard (approvals unchanged)",
    },
    "chat.slash.plan": {
        "ar": "اعرض حالة وضع التخطيط (افحص ثم اقترح)",
        "en": "Show plan-mode status (inspect then propose)",
    },
    "chat.slash.plan_on": {
        "ar": "وضع التخطيط — أدوات الكتابة والتنفيذ محجوبة حتى ‎/plan go",
        "en": "Plan mode — write/exec tools blocked until /plan go",
    },
    "chat.slash.plan_go": {
        "ar": "اعتمد الخطة ونفّذ (الموافقات تبقى مفعّلة)",
        "en": "Approve the plan and execute (HITL still on)",
    },
    "chat.slash.plan_off": {
        "ar": "اخرج من وضع التخطيط",
        "en": "Leave plan mode",
    },
    "chat.slash.new": {
        "ar": "ابدأ محادثة جديدة",
        "en": "Start a new chat session",
    },
    "chat.slash.reset": {
        "ar": "امسح سجل هذه المحادثة",
        "en": "Clear this conversation history",
    },
    "chat.slash.steer": {
        "ar": "أضف ملاحظة للمهمة الجارية — عدّلها ثم اضغط Enter",
        "en": "Queue a note for the running task — edit, then Enter",
    },
    "chat.slash.steer_bang": {
        "ar": "أوقف المهمة الجارية مؤقتًا وأدخل متطلبًا",
        "en": "Pause the running task and inject a requirement",
    },
    "chat.slash.abort": {
        "ar": "أوقف المهمة الجارية وتخلَّ عنها",
        "en": "Stop and abandon the running task",
    },
    "chat.slash.help": {
        "ar": "اعرض أوامر الشرطة المائلة المتاحة",
        "en": "List available slash commands",
    },
    "chat.model_saved_profiles": {
        "ar": "الملفات المحفوظة",
        "en": "Saved profiles",
    },
    "chat.model_default_mark": {
        "ar": "الافتراضي",
        "en": "default",
    },
    "chat.model_picker": {
        "ar": "اختر نموذج هذه المحادثة",
        "en": "Choose this chat's model",
    },
    "chat.effort_label": {
        "ar": "مقدار تفكير النموذج في هذه المحادثة",
        "en": "How much the model thinks in this chat",
    },
    "chat.effort_default": {
        "ar": "التفكير: الافتراضي",
        "en": "Thinking: default",
    },
    "chat.effort_off": {
        "ar": "التفكير: إيقاف",
        "en": "Thinking: off",
    },
    "chat.effort_low": {
        "ar": "التفكير: منخفض",
        "en": "Thinking: low",
    },
    "chat.effort_high": {
        "ar": "التفكير: مرتفع",
        "en": "Thinking: high",
    },
    "chat.effort_max": {
        "ar": "التفكير: أقصى",
        "en": "Thinking: max",
    },
    "chat.model_this_chat": {
        "ar": "تستخدم هذه الدردشة الآن {model}. وتحتفظ الدردشات الأخرى بنماذجها.",
        "en": "This chat now uses {model}. Other chats keep theirs.",
    },
    "chat.message_label": {
        "ar": "الرسالة",
        "en": "Message",
    },
    # Moving a chat between one's own space and a shared one (Spaces S2-12).
    "chat.move_take_out": {
        "ar": 'انقلها إلى مساحتي',
        "en": 'Take out to my space',
    },
    "chat.move_share_with": {
        "ar": 'شاركها مع {name}',
        "en": 'Share with {name}',
    },
    "chat.move_err_turn_running": {
        "ar": 'كاظمه ترد في هذه المحادثة. انقلها بعد أن تنتهي.',
        "en": 'Kazma is answering in this chat. Move it when it is done.',
    },
    "chat.move_err_approval": {
        "ar": 'هذه المحادثة تنتظر موافقة. أجب عنها ثم انقل المحادثة.',
        "en": 'This chat waits for an approval. Answer it, then move the chat.',
    },
    "chat.move_err_in_progress": {
        "ar": 'هذه المحادثة تُنقل الآن.',
        "en": 'This chat is already being moved.',
    },
    "chat.move_err_unfinished": {
        "ar": 'انقطع رد في هذه المحادثة قبل أن يكتمل. أكمله أو أغلقه، ثم انقل المحادثة.',
        "en": 'An answer in this chat was cut off half way. Continue or close it, then move the chat.',
    },
    "chat.move_err_space_limit": {
        "ar": 'ملفات هذه المحادثة لا تتسع لها المساحة الجديدة.',
        "en": "The new space has no room for this chat's files.",
    },
    "chat.move_err_not_your_chat": {
        "ar": 'لا ينقل المحادثة إلا من بدأها.',
        "en": 'Only the person who started a chat moves it.',
    },
    "chat.move_failed": {
        "ar": 'لم تُنقل المحادثة. حاول مرة أخرى.',
        "en": 'The chat was not moved. Try again.',
    },
    "chat.move_others_wrote_title": {
        "ar": 'كتب آخرون في هذه المحادثة',
        "en": 'Others wrote in this chat',
    },
    "chat.move_others_wrote_offer": {
        "ar": 'كلامهم يخص هذه المساحة، فتبقى المحادثة هنا. هل تبدأ محادثة خاصة جديدة في مساحتك بدلًا من ذلك؟',
        "en": 'Their words belong to this space, so the chat stays here. Start a new private chat in your own space instead?',
    },
    "chat.move_new_private": {
        "ar": 'محادثة خاصة جديدة',
        "en": 'New private chat',
    },
    "chat.move_take_out_title": {
        "ar": 'تنقل هذه المحادثة إلى مساحتك؟',
        "en": 'Take this chat out to your space?',
    },
    "chat.move_share_title": {
        "ar": 'تشارك هذه المحادثة مع المساحة؟',
        "en": 'Share this chat with the space?',
    },
    "chat.move_take_out_body": {
        "ar": 'تنتقل إلى مساحتك. وتبقى في هذه المساحة إشارة إلى أنك نقلتها، مع عنوانها.',
        "en": 'It moves to your own space. This space keeps a line saying you took it out, with its title.',
    },
    "chat.move_share_body": {
        "ar": 'تنتقل إلى المساحة المشتركة، ويستطيع كل من في تلك المساحة قراءتها.',
        "en": 'It moves to the shared space: everyone in that space can read it.',
    },
    "chat.move_memory_note": {
        "ar": "نقل المحادثة ينقل الحوار نفسه. ما تذكّرته كاظمه منها يبقى حيث قيل، ومن الآن تتذكر ما تقوله في المساحة الجديدة. وإخراج محادثة من مساحة مشتركة يجعل تلك المساحة تنساها.",
        "en": "Moving a chat moves the conversation. What Kazma remembered from it stays where it was said, and from now on it remembers what you say in the new space. Taking a chat out of a shared space makes that space forget it.",
    },
    # What does not come along, and what Kazma kept beside the chat, said
    # once, for the direction it moves in.
    "chat.move_share_note": {
        "ar": "وتذهب معها الملفات التي شاركتها كاظمه فيها. ولا تأتي معها خطوات السفر عبر الزمن ولا الأفكار ولا بطاقات الموافقة، ولن تستطيع كاظمه فتح الملفات التي أرفقتها: أرفقها من جديد. وتبقى المسودات والتذكيرات والمهام المجدولة في مساحتك.",
        "en": "The files Kazma shared in it go with it. Its Time Travel steps, thoughts and approval cards do not come along, and Kazma can no longer open files you attached to it: attach them again. Drafts, reminders and scheduled tasks stay in your own space.",
    },
    "chat.move_take_out_note": {
        "ar": "وتأتي معها الملفات التي شاركتها كاظمه فيها. ولا تأتي معها خطوات السفر عبر الزمن ولا الأفكار ولا بطاقات الموافقة، ولن تستطيع كاظمه فتح الملفات التي أرفقتها: أرفقها من جديد. وتُزال مسوداتها وعمليات البحث على الويب التي أجريتها فيها من المساحة المشتركة (وتبقى القديمة التي حُفظت قبل أن تسجّل كاظمه محادثتها)، وتبقى تقارير البحث العميق فيها لأنها من ملفاتها. أما التذكيرات والمهام المجدولة التي حجزتها منها فتأتي معك.",
        "en": "The files Kazma shared in it come with it. Its Time Travel steps, thoughts and approval cards do not come along, and Kazma can no longer open files you attached to it: attach them again. Its drafts and the web searches you made in it are removed from the shared space (older ones, kept before Kazma noted their chat, stay); deep research reports stay there, they are files of the space. The reminders and scheduled tasks you booked in it come with you.",
    },
    "chat.move_err_swarm": {
        "ar": "مهمة سرب بدأتها هذه المحادثة لم تنتهِ بعد. انقل المحادثة بعد أن تنتهي.",
        "en": "A swarm task this chat started is not over. Move the chat when it is.",
    },
    "chat.move_err_plan": {
        "ar": "هذه المحادثة في وضع الخطة. وافق على الخطة أو ألغها، ثم انقل المحادثة.",
        "en": "This chat is in plan mode. Approve or cancel the plan, then move the chat.",
    },
    "chat.move_err_changed": {
        "ar": "كُتب شيء في هذه المحادثة أثناء نقلها، فبقيت هنا. حاول مرة أخرى.",
        "en": "Something was written in this chat while it was moved, so it stayed here. Try again.",
    },
    "chat.move_err_kept_both": {
        "ar": "كُتب في المحادثتين أثناء النقل، فبقيت كلتاهما: هذه هنا، والأخرى في المساحة الثانية.",
        "en": "Both chats were written in while this one was moved, so both are kept: this one here, the other in the other space.",
    },
    "chat.move_err_chat_app": {
        "ar": 'هذه محادثة من تطبيق دردشة، فتبقى في مساحتها.',
        "en": "This chat is a chat app's, so it stays in its space.",
    },
    "chat.move_err_approval_unknown": {
        "ar": 'تعذّر التحقق مما إذا كانت المحادثة تنتظر موافقة. حاول مرة أخرى بعد قليل.',
        "en": 'Kazma could not check whether this chat waits for an approval. Try again in a moment.',
    },
    # A chat holding an outside action whose outcome is unknown and that no
    # card settled is not moved: the card's guard lives on this chat
    # (effect_journal.unanswered_unknown; the review-6 finding L6). The
    # refusal says which answers settle it (review 7, R7-2b) and offers the
    # settle card (chat.settle_*).
    "chat.move_err_effect_unknown": {
        "ar": "شيء أرسلته هذه المحادثة خارج كاظمه ربما تم وربما لم يتم، ولم يحسمه أحد بعد "
              "(أو تعذّرت قراءة ذلك الآن). تحقّق منه حيث أُرسل، ثم احسمه في بطاقته: «تم إرساله» أو «تخطَّ» "
              "يحسمه، وكذلك «أرسله مرة أخرى» في بطاقته حين يُطلب مرة أخرى في هذه المحادثة. ثم انقل المحادثة.",
        "en": "Something this chat sent outside Kazma may or may not have happened, and nobody has settled it yet "
              "(or that could not be read just now). Check it where it was sent, then settle it on its card: “It "
              "went out” or “Skip” settles it, and so does “Send it again” on its card when it is asked for "
              "again in this chat. Then move the chat.",
    },
    # The settle card a move or fork refusal offers (effect_journal.settle_card;
    # kazma_ui/settle_card_api.py, static/js/modules/settle_card.js).
    "chat.settle_title": {
        "ar": "هل تم إرساله؟",
        "en": "Did it go out?",
    },
    "chat.settle_body": {
        "ar": "لا تعرف كاظمه إن تم ما يلي. تحقّق من كل واحد حيث أُرسل، ثم اختر: «تم إرساله» (يُعدّ منجزًا)، "
              "أو «تخطَّ» (رأيته وقررت؛ وتسأل كاظمه قبل أن تشغّل تلك الأداة مرة أخرى). أي الإجابتين تسمح "
              "بنقل المحادثة أو التفريع منها.",
        "en": "Kazma does not know whether these happened. Check each where it was sent, then choose: “It went "
              "out” (it stands as done), or “Skip” (you have seen it and decided; Kazma still asks before that "
              "tool runs again). Either answer lets the chat be moved or forked.",
    },
    "chat.settle_item": {
        "ar": "{tool} في {when}",
        "en": "{tool} at {when}",
    },
    "chat.settle_only": {
        "ar": "لا يحسم هذا إلا: {names}.",
        "en": "Only these can settle it: {names}.",
    },
    "chat.settle_only_unnamed": {
        "ar": "لا يحسم هذا إلا من طلبه أو مالك هذه المساحة.",
        "en": "Only the person who asked for it, or an owner of this space, can settle it.",
    },
    "chat.settle_done": {
        "ar": "حُسم. يمكنك الآن نقل المحادثة أو التفريع منها.",
        "en": "Settled. The chat can be moved or forked now.",
    },
    "chat.settle_none": {
        "ar": "لم يبق شيء ينتظر الحسم. حاول مرة أخرى.",
        "en": "Nothing is left to settle. Try again.",
    },
    "chat.settle_err_not_yours": {
        "ar": "لم يُحسم: لا يحسمه إلا من طلبه أو مالك هذه المساحة.",
        "en": "Not settled: only the person who asked for it, or an owner of this space, can settle it.",
    },
    "chat.settle_err_unread": {
        "ar": "لم يُحسم: تعذّرت قراءته الآن. حاول مرة أخرى بعد قليل.",
        "en": "Not settled: it could not be read just now. Try again in a moment.",
    },
    # A chat app's /fork refused the same way: the settle card is on the chat
    # page and the Time Travel page (the gateway's /fork, review 7).
    "chat.fork_app_effect_unknown": {
        "ar": "⏸️ شيء أرسلته هذه المحادثة خارج كاظمه ربما تم وربما لم يتم، ولم يحسمه أحد بعد "
              "(أو تعذّرت قراءة ذلك الآن)، فلم يُنشأ فرع. تحقّق منه حيث أُرسل، ثم احسمه في صفحة المحادثة "
              "أو صفحة السفر عبر الزمن: "
              "«تم إرساله» أو «تخطَّ» يحسمه، وكذلك «أرسله مرة أخرى» في بطاقته حين يُطلب مرة أخرى هنا. "
              "ثم أنشئ الفرع.",
        "en": "⏸️ Something this chat sent outside Kazma may or may not have happened, and nobody has settled it "
              "yet (or that could not be read just now), so nothing was forked. Check it where it was sent, then "
              "settle it on the chat page or the Time Travel page: “It went out” or “Skip” settles it, and so "
              "does “Send it again” on its card when it is asked for again here. Then fork.",
    },
    "chat.move_take_out_ok": {
        "ar": 'انقلها',
        "en": 'Take out',
    },
    "chat.move_share_ok": {
        "ar": 'شاركها',
        "en": 'Share',
    },
    "chat.move_taken_out": {
        "ar": 'نُقلت إلى مساحتك.',
        "en": 'Taken out to your space.',
    },
    "chat.move_shared": {
        "ar": 'شوركت مع المساحة.',
        "en": 'Shared with the space.',
    },
    "chat.taken_out_label": {
        "ar": 'نُقلت من هذه المساحة',
        "en": 'Taken out of this space',
    },
    "chat.taken_out_unnamed": {
        "ar": 'نُقلت',
        "en": 'Taken out',
    },
    "chat.taken_out_by": {
        "ar": 'نقلها {name}',
        "en": 'Taken out by {name}',
    },
    "chat.move_size.zero": {
        "ar": 'لا أسئلة لك في هذه المحادثة.',
        "en": 'This chat holds no questions of yours.',
    },
    "chat.move_size.one": {
        "ar": 'في هذه المحادثة سؤال واحد لك.',
        "en": 'This chat holds 1 question of yours.',
    },
    "chat.move_size.two": {
        "ar": 'في هذه المحادثة سؤالان لك.',
        "en": 'This chat holds {n} questions of yours.',
    },
    "chat.move_size.few": {
        "ar": 'في هذه المحادثة {n} أسئلة لك.',
        "en": 'This chat holds {n} questions of yours.',
    },
    "chat.move_size.many": {
        "ar": 'في هذه المحادثة {n} سؤالًا لك.',
        "en": 'This chat holds {n} questions of yours.',
    },
    "chat.move_size.other": {
        "ar": 'في هذه المحادثة {n} سؤال لك.',
        "en": 'This chat holds {n} questions of yours.',
    },
    # A file Kazma shared into a web chat (streaming.js, kazma_core.chat_files):
    # its Download button, the picture's full-size link, a card's type.
    "chat.file_download": {
        "ar": "تنزيل",
        "en": "Download",
    },
    "chat.file_download_named": {
        "ar": "تنزيل {name}",
        "en": "Download {name}",
    },
    "chat.file_open_full": {
        "ar": "فتح الصورة بحجمها الكامل في علامة تبويب جديدة",
        "en": "Open the picture full size in a new tab",
    },
    "chat.file_kind_file": {
        "ar": "ملف",
        "en": "File",
    },
}
