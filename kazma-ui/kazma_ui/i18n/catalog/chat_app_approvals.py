"""A chat app's approval words (Telegram, Discord, Slack, WhatsApp): the
card, its buttons, and every reply to a press or a typed ``/hitl``.

Read by ``kazma_gateway/approval_words.py`` in the language of the
message the card answers (the card's ``card_lang``), both when it has none
-- Arabic first, each language its own line; a press by someone else in
theirs. They were English for everyone in ``agent_handler/hitl.py`` (the
delete-chat review, 2026-11-28). The adapters' own answer to a press
(``gateway.press.*``) and the admin hint (``gateway.admin_hint.*``) are in
the install's language: the adapter does not know the presser's -- but for a
person refused by their own linked account (``sender_rule``), told why in the
language they chose, else in both.
Words the web card already has are read from their own keys
(``chat.decision_chat_gone``, ``chat.hitl_public_<tool>``,
``chat.hitl_public_note``, ``chat.needs_clarification``,
``runs.gate_fate.<fate>``): one copy of each.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    # ── When something happened ─────────────────────────────────────────
    "gateway.hitl.earlier": {"en": "earlier", "ar": "في وقت سابق"},
    "gateway.hitl.just_now": {"en": "just now", "ar": "قبل لحظات"},
    "gateway.hitl.minutes_ago.zero": {"en": "{shown} minutes ago", "ar": "قبل لحظات"},
    "gateway.hitl.minutes_ago.one": {"en": "{shown} minute ago", "ar": "قبل دقيقة"},
    "gateway.hitl.minutes_ago.two": {"en": "{shown} minutes ago", "ar": "قبل دقيقتين"},
    "gateway.hitl.minutes_ago.few": {"en": "{shown} minutes ago", "ar": "قبل {shown} دقائق"},
    "gateway.hitl.minutes_ago.many": {"en": "{shown} minutes ago", "ar": "قبل {shown} دقيقة"},
    "gateway.hitl.minutes_ago.other": {"en": "{shown} minutes ago", "ar": "قبل {shown} دقيقة"},
    "gateway.hitl.minutes.zero": {"en": "{shown} minutes", "ar": "أقل من دقيقة"},
    "gateway.hitl.minutes.one": {"en": "{shown} minute", "ar": "دقيقة واحدة"},
    "gateway.hitl.minutes.two": {"en": "{shown} minutes", "ar": "دقيقتين"},
    "gateway.hitl.minutes.few": {"en": "{shown} minutes", "ar": "{shown} دقائق"},
    "gateway.hitl.minutes.many": {"en": "{shown} minutes", "ar": "{shown} دقيقة"},
    "gateway.hitl.minutes.other": {"en": "{shown} minutes", "ar": "{shown} دقيقة"},
    "gateway.hitl.the_tool": {"en": "the tool", "ar": "الأداة"},
    "gateway.hitl.unknown_tool": {"en": "unknown tool", "ar": "أداة غير معروفة"},
    # Why a card is no longer active (hitl_gates.GATE_STATES), never the
    # state's own name inside a sentence.
    "gateway.hitl.state.settled": {"en": "it was already answered", "ar": "سبق الرد عليها"},
    "gateway.hitl.state.timeout": {"en": "it expired", "ar": "انتهت مهلتها"},
    "gateway.hitl.state.superseded": {"en": "a newer card replaced it", "ar": "حلّت محلها بطاقة أحدث"},
    "gateway.hitl.state.error": {"en": "carrying it out failed", "ar": "تعذّر تنفيذها"},
    "gateway.hitl.state.other": {"en": "it is closed", "ar": "أُغلقت"},
    # ── A press on a card that is no longer waiting ─────────────────────
    "gateway.hitl.late_chat_gone": {
        "en": "⚠️ This approval's chat went away {when}: {fate}.",
        "ar": "⚠️ لم تعد محادثة طلب الموافقة هذا متاحة ({when}): {fate}.",
    },
    "gateway.hitl.late_expired": {
        "en": "⏱ This approval expired {when}: nobody answered in time, so {tool} was not run. "
              "Send the request again if you still want it.",
        "ar": "⏱ انتهت مهلة طلب الموافقة هذا {when}: لم يُجب أحد في الوقت المحدد، فلم يُشغَّل {tool}. "
              "أرسل الطلب مرة أخرى إن كنت لا تزال تريده.",
    },
    "gateway.hitl.late_denied": {
        "en": "🚫 This approval was denied {when}; {tool} was not run.",
        "ar": "🚫 رُفض طلب الموافقة هذا {when}، فلم يُشغَّل {tool}.",
    },
    "gateway.hitl.late_inactive": {
        "en": "⚠️ This approval card is no longer active ({state}); {tool} was not run from it. "
              "Send the request again if you still want it.",
        "ar": "⚠️ لم تعد بطاقة الموافقة هذه نشطة ({state})، ولم يُشغَّل {tool} منها. "
              "أرسل الطلب مرة أخرى إن كنت لا تزال تريده.",
    },
    "gateway.hitl.already_handled": {
        "en": "✅ Already handled — this approval was applied earlier and the turn finished. "
              "You can ignore this button (or send a new request).",
        "ar": "✅ تمت معالجته — طُبّقت هذه الموافقة من قبل وانتهى الطلب. "
              "يمكنك تجاهل هذا الزر (أو إرسال طلب جديد).",
    },
    "gateway.hitl.no_pending": {
        "en": "ℹ️ No pending approval on this chat (already resolved or expired).",
        "ar": "ℹ️ لا توجد موافقة معلّقة في هذه المحادثة (حُسمت أو انتهت مهلتها).",
    },
    "gateway.hitl.card_inactive": {
        "en": "⚠️ This approval card is no longer active (already resolved, or a newer turn replaced it). "
              "If you still need the action, send your request again.",
        "ar": "⚠️ لم تعد بطاقة الموافقة هذه نشطة (حُسمت، أو حلّ محلها طلب أحدث). "
              "إن كنت لا تزال تحتاج الإجراء، فأرسل طلبك مرة أخرى.",
    },
    "gateway.hitl.card_stale": {
        "en": "This approval card is stale. Use the current card or a new /hitl command for the pending request.",
        "ar": "بطاقة الموافقة هذه قديمة. استخدم البطاقة الحالية، أو أمر /hitl جديدًا للطلب المعلّق.",
    },
    # ── A patch or a file's content on the card ─────────────────────────
    "gateway.hitl.noop_nfc": {
        "en": "the two sides differ only in Unicode normalisation (NFC/NFD)",
        "ar": "الجانبان لا يختلفان إلا في تطبيع Unicode (NFC/NFD)",
    },
    "gateway.hitl.noop_crlf": {
        "en": "the two sides differ only in line endings (CRLF vs LF)",
        "ar": "الجانبان لا يختلفان إلا في نهايات الأسطر (CRLF مقابل LF)",
    },
    "gateway.hitl.noop_invisible": {
        "en": "the two sides differ only in invisible characters (bidi marks / zero-width / non-breaking spaces)",
        "ar": "الجانبان لا يختلفان إلا في محارف غير مرئية (علامات الاتجاه / محارف بلا عرض / مسافات غير فاصلة)",
    },
    "gateway.hitl.noop_whitespace": {
        "en": "the two sides differ only in leading/trailing whitespace",
        "ar": "الجانبان لا يختلفان إلا في المسافات في أولهما أو آخرهما",
    },
    "gateway.hitl.noop_identical": {
        "en": "this patch changes NOTHING — the two sides are identical",
        "ar": "هذا التعديل لا يغيّر شيئًا — الجانبان متطابقان",
    },
    "gateway.hitl.patch_files.zero": {"en": "{shown} files:", "ar": "لا ملفات:"},
    "gateway.hitl.patch_files.one": {"en": "{shown} file:", "ar": "ملف واحد:"},
    "gateway.hitl.patch_files.two": {"en": "{shown} files:", "ar": "ملفان:"},
    "gateway.hitl.patch_files.few": {"en": "{shown} files:", "ar": "{shown} ملفات:"},
    "gateway.hitl.patch_files.many": {"en": "{shown} files:", "ar": "{shown} ملفًا:"},
    "gateway.hitl.patch_files.other": {"en": "{shown} files:", "ar": "{shown} ملف:"},
    "gateway.hitl.characters.zero": {"en": "{shown} characters", "ar": "لا أحرف"},
    "gateway.hitl.characters.one": {"en": "{shown} character", "ar": "حرف واحد"},
    "gateway.hitl.characters.two": {"en": "{shown} characters", "ar": "حرفان"},
    "gateway.hitl.characters.few": {"en": "{shown} characters", "ar": "{shown} أحرف"},
    "gateway.hitl.characters.many": {"en": "{shown} characters", "ar": "{shown} حرفًا"},
    "gateway.hitl.characters.other": {"en": "{shown} characters", "ar": "{shown} حرف"},
    "gateway.hitl.lines.zero": {"en": "{shown} lines", "ar": "لا أسطر"},
    "gateway.hitl.lines.one": {"en": "{shown} line", "ar": "سطر واحد"},
    "gateway.hitl.lines.two": {"en": "{shown} lines", "ar": "سطران"},
    "gateway.hitl.lines.few": {"en": "{shown} lines", "ar": "{shown} أسطر"},
    "gateway.hitl.lines.many": {"en": "{shown} lines", "ar": "{shown} سطرًا"},
    "gateway.hitl.lines.other": {"en": "{shown} lines", "ar": "{shown} سطر"},
    "gateway.hitl.content_size": {"en": "{field}: {chars}, {lines}", "ar": "{field}: {chars}، {lines}"},
    "gateway.hitl.content_first": {
        "en": "--- first {shown} of {lines} ---",
        "ar": "--- أول {shown} من {lines} ---",
    },
    "gateway.hitl.content_more.zero": {"en": "--- {shown} more lines not shown ---", "ar": "--- لا أسطر أخرى ---"},
    "gateway.hitl.content_more.one": {"en": "--- {shown} more line not shown ---", "ar": "--- سطر آخر لا يظهر ---"},
    "gateway.hitl.content_more.two": {"en": "--- {shown} more lines not shown ---", "ar": "--- سطران آخران لا يظهران ---"},
    "gateway.hitl.content_more.few": {"en": "--- {shown} more lines not shown ---", "ar": "--- {shown} أسطر أخرى لا تظهر ---"},
    "gateway.hitl.content_more.many": {"en": "--- {shown} more lines not shown ---", "ar": "--- {shown} سطرًا آخر لا يظهر ---"},
    "gateway.hitl.content_more.other": {"en": "--- {shown} more lines not shown ---", "ar": "--- {shown} سطر آخر لا يظهر ---"},
    # ── A card cut at the chat app's length ─────────────────────────────
    "gateway.hitl.clip_hidden": {
        "en": "⚠️ {shown} MORE CHARACTERS ARE NOT SHOWN.",
        "ar": "⚠️ لا يظهر {shown} من الأحرف الإضافية.",
    },
    "gateway.hitl.clip_exec": {
        "en": "Do NOT approve this from chat — you would be authorising a command you cannot read. "
              "Open the web UI, which shows all of it.",
        "ar": "لا توافق على هذا من المحادثة — فستأذن بأمر لا يمكنك قراءته. "
              "افتح واجهة الويب، فهي تعرضه كاملًا.",
    },
    "gateway.hitl.clip_follow": {
        "en": "Do NOT approve this from chat — the login list is cut. Open the web UI, which shows all of it.",
        "ar": "لا توافق على هذا من المحادثة — قائمة الحسابات مقطوعة. افتح واجهة الويب، فهي تعرضها كاملة.",
    },
    "gateway.hitl.clip_other": {
        "en": "Open the web UI to see the rest before approving.",
        "ar": "افتح واجهة الويب لترى الباقي قبل الموافقة.",
    },
    # ── The card ────────────────────────────────────────────────────────
    "gateway.hitl.approval_required": {"en": "⚠️ Approval required", "ar": "⚠️ مطلوب موافقة"},
    "gateway.hitl.card_tool": {"en": "Tool: {tool}", "ar": "الأداة: {tool}"},
    "gateway.hitl.card_args": {"en": "Args:", "ar": "المعطيات:"},
    "gateway.hitl.asks_every_time": {
        "en": "This tool asks you every time: YOLO and grants cannot skip it.",
        "ar": "هذه الأداة تطلب موافقتك في كل مرة: لا يتخطاها YOLO ولا الأذونات.",
    },
    "gateway.hitl.actions_in_turn.zero": {"en": "{shown} actions in this turn:", "ar": "لا إجراءات في هذا الطلب:"},
    "gateway.hitl.actions_in_turn.one": {"en": "{shown} action in this turn:", "ar": "إجراء واحد في هذا الطلب:"},
    "gateway.hitl.actions_in_turn.two": {"en": "{shown} actions in this turn:", "ar": "إجراءان في هذا الطلب:"},
    "gateway.hitl.actions_in_turn.few": {"en": "{shown} actions in this turn:", "ar": "{shown} إجراءات في هذا الطلب:"},
    "gateway.hitl.actions_in_turn.many": {"en": "{shown} actions in this turn:", "ar": "{shown} إجراءً في هذا الطلب:"},
    "gateway.hitl.actions_in_turn.other": {"en": "{shown} actions in this turn:", "ar": "{shown} إجراء في هذا الطلب:"},
    "gateway.hitl.proposal": {
        "en": "📋 Content to publish — stored proposal {id} (verified against your approval):",
        "ar": "📋 المحتوى المراد نشره — المسودة المحفوظة {id} (يُتحقق منها مقابل موافقتك):",
    },
    "gateway.hitl.choose_option": {"en": "Choose an option below.", "ar": "اختر خيارًا أدناه."},
    "gateway.hitl.someone_else": {"en": "someone else", "ar": "شخص آخر"},
    "gateway.hitl.waiting_for": {
        "en": "⏳ Waiting for {names} to answer this approval.",
        "ar": "⏳ بانتظار ردّ {names} على طلب الموافقة هذا.",
    },
    "gateway.hitl.reply_approve": {"en": "Reply: hitl approve {id}", "ar": "للرد: hitl approve {id}"},
    "gateway.hitl.reply_deny": {"en": "   or: hitl deny {id}", "ar": "   أو: hitl deny {id}"},
    "gateway.hitl.login_list_cut": {
        "en": "The login list is cut. Open the web UI to approve it.",
        "ar": "قائمة الحسابات مقطوعة. افتح واجهة الويب للموافقة عليها.",
    },
    # The card's buttons (a button holds one language: a card with none
    # takes the install's, kazma_gateway/agent_handler/hitl_words.py).
    "gateway.hitl.btn_approve": {"en": "Approve", "ar": "موافقة"},
    "gateway.hitl.btn_deny": {"en": "Deny", "ar": "رفض"},
    "gateway.hitl.btn_task": {"en": "Approve for task", "ar": "موافقة للمهمة"},
    "gateway.hitl.buttons_prompt": {
        "en": "Approve or deny the request above?",
        "ar": "هل توافق على الطلب أعلاه أم ترفضه؟",
    },
    "gateway.hitl.options": {"en": "Options", "ar": "الخيارات"},
    "gateway.hitl.slack_heading": {"en": "Approval required", "ar": "مطلوب موافقة"},
    "gateway.hitl.details_cut": {
        "en": "More approval details are not shown. Do NOT approve this from chat; "
              "review the full request in Kazma web.",
        "ar": "لا تظهر بقية تفاصيل طلب الموافقة. لا توافق على هذا من المحادثة؛ "
              "راجع الطلب كاملًا في كاظمه على الويب.",
    },
    # ── An adapter's own answer to a press (the install's language) ─────
    "gateway.press.processing": {"en": "Processing...", "ar": "جارٍ المعالجة..."},
    "gateway.press.option_selected": {
        "en": "🔘 Option selected — processing...",
        "ar": "🔘 اختير الخيار — جارٍ المعالجة...",
    },
    "gateway.press.approved": {"en": "✅ Approved — processing...", "ar": "✅ تمت الموافقة — جارٍ المعالجة..."},
    "gateway.press.denied": {"en": "❌ Denied.", "ar": "❌ رُفض."},
    "gateway.press.answer_recorded": {"en": "Answer recorded.", "ar": "سُجّل ردك."},
    "gateway.press.working": {"en": "Working on it...", "ar": "جارٍ العمل عليه..."},
    "gateway.press.not_authorized": {"en": "Not authorized", "ar": "غير مصرّح"},
    # Why a person's own linked account is refused (sender_rule): a pop-up on
    # Telegram, at most 200 characters with both languages in it.
    "gateway.press.account_disabled": {
        "en": "Your Kazma account is disabled. Ask whoever runs this Kazma.",
        "ar": "حسابك في كاظمه معطّل. اسأل من يدير كاظمه هذه.",
    },
    "gateway.press.chat_apps_off": {
        "en": "Chat apps is off for you. The admin turns it on in Settings → People.",
        "ar": "ميزة «تطبيقات المحادثة» غير مفعّلة لك. يفعّلها المسؤول من الإعدادات ← الأشخاص.",
    },
    # A voice note not listened to (adapters/voice_helpers.voice_refusal):
    # the sender's "Images and voice" is off in People, or could not be read.
    "gateway.voice.off": {
        "en": "I did not listen to your voice note: Images and voice is off for you on this Kazma. "
              "Type your message instead, or ask the admin to turn it on in Settings → People.",
        "ar": "لم أستمع إلى رسالتك الصوتية: ميزة «الصور والصوت» غير مفعّلة لك في كاظمه. "
              "اكتب رسالتك بدلًا منها، أو اطلب من المسؤول تفعيلها من الإعدادات ← الأشخاص.",
    },
    "gateway.voice.unchecked": {
        "en": "I could not check just now whether voice notes are on for you, so I did not listen to "
              "this one. Send it again in a moment.",
        "ar": "تعذّر عليّ الآن التحقق من أن الرسائل الصوتية مفعّلة لك، فلم أستمع إلى هذه الرسالة. "
              "أرسلها مرة أخرى بعد قليل.",
    },
    "gateway.press.needs_admin": {
        "en": "Not authorized: approving a danger tool requires admin. {hint}",
        "ar": "غير مصرّح: الموافقة على أداة خطرة تتطلب صلاحية المسؤول. {hint}",
    },
    "gateway.press.needs_admin_discord": {
        "en": "⛔ Admin privilege required to approve a danger tool. {hint}",
        "ar": "⛔ الموافقة على أداة خطرة تتطلب صلاحية المسؤول. {hint}",
    },
    # How someone becomes able to run an admin-only chat command
    # (kazma_gateway/allowlists.py admin_hint).
    "gateway.admin_hint.spaces": {
        "en": "Only the admin may, from a chat app linked to the admin's Kazma account "
              "(Settings → My account → Chat apps).",
        "ar": "لا يقدر على ذلك إلا المسؤول، من تطبيق دردشة مربوط بحسابه في كاظمه "
              "(الإعدادات ← حسابي ← تطبيقات الدردشة).",
    },
    "gateway.admin_hint.lists": {
        "en": "Set `KAZMA_GATEWAY_ADMINS` or join the platform user allowlist.",
        "ar": "اضبط `KAZMA_GATEWAY_ADMINS` أو انضم إلى قائمة المستخدمين المسموح لهم في المنصة.",
    },
    # ── What a press or a /hitl is told ─────────────────────────────────
    "gateway.hitl.not_authorized": {
        "en": "⚠️ Not authorized: a gateway admin who owns this thread must decide this task. "
              "Thread ownership must be verifiable.",
        "ar": "⚠️ غير مخوّل: يقرر هذه المهمة مسؤول البوابة الذي يملك هذه المحادثة، "
              "ويجب أن تكون ملكيتها قابلة للتحقق.",
    },
    "gateway.hitl.not_yours": {
        "en": "This approval is not yours to answer; it waits for the person it asks.",
        "ar": "ليس لك أن تجيب عن طلب الموافقة هذا؛ فهو ينتظر ردّ من طُلب منه.",
    },
    "gateway.hitl.not_yours_names": {
        "en": "This approval is not yours to answer; it waits for {names}.",
        "ar": "ليس لك أن تجيب عن طلب الموافقة هذا؛ فهو ينتظر ردّ {names}.",
    },
    # A press on a card whose person can no longer act in its space (2026-12).
    "gateway.hitl.asker_left": {
        "en": ("This approval cannot be answered: the person it is for ({name}) can no longer act in this "
               "space. Kazma closes it as denied, and nothing it asked for runs."),
        "ar": ("لا يمكن الإجابة عن طلب الموافقة هذا: صاحبه ({name}) لم يعد قادرًا على العمل في هذه المساحة. "
               "تغلقه كاظمه مرفوضًا، ولا يُنفَّذ شيء مما طلبه."),
    },
    "gateway.hitl.identity_unavailable": {
        "en": "Approval remains paused: who answers it cannot be read right now. Try again in a moment.",
        "ar": "ما زال طلب الموافقة معلّقًا: تعذّرت الآن قراءة من يجيب عنه. حاول مرة أخرى بعد قليل.",
    },
    "gateway.hitl.storage_unavailable": {
        "en": "Approval remains paused: decision storage is unavailable. Retry after storage recovers.",
        "ar": "ما زال طلب الموافقة معلّقًا: حفظ القرار غير متاح. أعد المحاولة بعد أن يعود.",
    },
    "gateway.hitl.follow_cut_refused": {
        "en": "Nothing was approved: the login list is cut. Open the web UI to approve it.",
        "ar": "لم تتم الموافقة على شيء: قائمة الحسابات مقطوعة. افتح واجهة الويب للموافقة عليها.",
    },
    # A command or code a chat card cut is approved where it is read whole.
    "gateway.hitl.command_cut": {
        "en": "The command is cut. Open the web UI, which shows all of it, to approve it.",
        "ar": "الأمر مقطوع. افتح واجهة الويب، فهي تعرضه كاملًا، للموافقة عليه.",
    },
    "gateway.hitl.command_cut_refused": {
        "en": "Nothing was approved: the command is cut on this card. "
              "Open the web UI, which shows all of it, to approve it.",
        "ar": "لم تتم الموافقة على شيء: الأمر مقطوع في هذه البطاقة. "
              "افتح واجهة الويب، فهي تعرضه كاملًا، للموافقة عليه.",
    },
    # A typed approval that names no card: it answered whatever card was live.
    "gateway.hitl.approve_names_no_card": {
        "en": "Nothing was approved: name the card you approve. "
              "Reply with the line the card shows (hitl approve <id>) or press its button.",
        "ar": "لم تتم الموافقة على شيء: حدّد البطاقة التي توافق عليها. "
              "ردّ بالسطر الذي تعرضه البطاقة (hitl approve <id>) أو اضغط زرّها.",
    },
    # "Approve for task" on a question that asks about no tool.
    "gateway.hitl.no_tool_to_grant": {
        "en": "Nothing was approved: this question asks about no tool, so it takes no "
              "approval for the task. Use the card's own answers.",
        "ar": "لم تتم الموافقة على شيء: هذا السؤال لا يخص أي أداة، فلا يقبل الموافقة للمهمة. "
              "استخدم إجابات البطاقة نفسها.",
    },
    # "Approve for task" on a card asking whether to do something again.
    "gateway.hitl.repeat_card_own_answers": {
        "en": "Nothing was approved: this card asks whether to do something again, and only its own "
              "answers decide that. Use the card's buttons.",
        "ar": "لم تتم الموافقة على شيء: هذه البطاقة تسأل هل يُنفَّذ أمر مرة أخرى، ولا يحسم ذلك إلا "
              "إجاباتها هي. استخدم أزرار البطاقة.",
    },
    "gateway.hitl.one_time_only": {
        "en": "Nothing was approved: {tool} takes a one-time approval only. "
              "Use the card's Post now / Approve or Deny.",
        "ar": "لم تتم الموافقة على شيء: {tool} لا يقبل إلا موافقة لمرة واحدة. "
              "استخدم زر النشر أو الموافقة في البطاقة، أو الرفض.",
    },
    "gateway.hitl.approved_mark": {"en": "✅ Approved", "ar": "✅ تمت الموافقة"},
    "gateway.hitl.denied_mark": {"en": "🚫 Denied", "ar": "🚫 رُفض"},
    "gateway.hitl.rest_to_asker_chat": {
        "en": "{decision} -- the rest goes to the chat that asked.",
        "ar": "{decision} -- يذهب الباقي إلى المحادثة التي طلبته.",
    },
    "gateway.hitl.answered_rest_to_asker_chat": {
        "en": "{decision} -- answered. The rest goes to the chat that asked.",
        "ar": "{decision} -- تمت الإجابة. يذهب الباقي إلى المحادثة التي طلبته.",
    },
    "gateway.hitl.answered_rest_with_asker": {
        "en": "{decision} -- answered. The rest stays with the person who asked, not here.",
        "ar": "{decision} -- تمت الإجابة. يبقى الباقي مع من طلبه، لا هنا.",
    },
    "gateway.hitl.approved_continuing": {"en": "✅ Approved — continuing.", "ar": "✅ تمت الموافقة — يتابع الآن."},
    "gateway.hitl.denied_done": {"en": "🚫 Denied.", "ar": "🚫 رُفض."},
    "gateway.hitl.resume_failed": {
        "en": "⚠️ HITL resume failed — no paused task found for that session.",
        "ar": "⚠️ تعذّر استئناف طلب الموافقة — لا توجد مهمة متوقفة لهذه الجلسة.",
    },
    # ── An expiry, and a turn a restart cut ─────────────────────────────
    "gateway.hitl.expired_after": {
        "en": "⏱ The approval for {tool} expired after {minutes} with no answer, so it was not run.",
        "ar": "⏱ انتهت مهلة الموافقة على {tool} بعد {minutes} دون رد، فلم يُشغَّل.",
    },
    "gateway.hitl.nothing_else_run": {"en": "Nothing else was run.", "ar": "لم يُشغَّل شيء آخر."},
    "gateway.hitl.task_continue_failed": {
        "en": "Continuing the task failed; send your request again.",
        "ar": "تعذّرت متابعة المهمة؛ أرسل طلبك مرة أخرى.",
    },
    "gateway.hitl.restart_continues": {
        "en": "↻ Kazma restarted while it worked on your request; it continues now.",
        "ar": "↻ أُعيد تشغيل كاظمه أثناء عملها على طلبك؛ تتابع الآن.",
    },
    "gateway.hitl.continue_failed": {
        "en": "Continuing it failed; send your request again.",
        "ar": "تعذّرت المتابعة؛ أرسل طلبك مرة أخرى.",
    },
}
