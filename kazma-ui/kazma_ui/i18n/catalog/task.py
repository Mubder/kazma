"""Long-task notices the core sends: a parked approval, an unknown outcome, a child ending."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "task.checkpoint_unavailable": {
        "en": "I couldn't read the saved progress after {tool}, so I stopped without repeating it. {check}",
        "ar": "تعذّرت قراءة التقدّم المحفوظ بعد {tool}، فتوقفت دون تكرارها. {check}",
    },
    "task.steer_missed": {
        "en": "I couldn't deliver that instruction. Check the task and send it again.",
        "ar": "تعذّر إيصال التوجيه. تحقّق من المهمة وأرسله مجددًا.",
    },
    "task.turn_timed_out": {
        "en": "⚠️ Turn timed out after {duration} and was stopped. Try a shorter request or {where}. /long sets the budget for a tracked task once it starts.",
        "ar": "⚠️ توقّف الدور بعد بلوغ الحد الزمني البالغ {duration}. جرّب طلبًا أقصر أو {where}. يحدّد الأمر /long ميزانية المهمة المتتبّعة عند بدئها.",
    },
    # The turn limit as a duration: the Arabic noun follows the count.
    "task.turn_seconds.zero": {"en": "{n}s", "ar": "{n} ثانية"},
    "task.turn_seconds.one": {"en": "{n}s", "ar": "ثانية واحدة"},
    "task.turn_seconds.two": {"en": "{n}s", "ar": "ثانيتين"},
    "task.turn_seconds.few": {"en": "{n}s", "ar": "{n} ثوانٍ"},
    "task.turn_seconds.many": {"en": "{n}s", "ar": "{n} ثانية"},
    "task.turn_seconds.other": {"en": "{n}s", "ar": "{n} ثانية"},
    "task.timeout_env": {
        "en": "raise {variable} in the server environment",
        "ar": "ارفع قيمة {variable} في بيئة الخادم",
    },
    "task.timeout_settings": {
        "en": "raise the turn time limit in Settings > System",
        "ar": "ارفع حد وقت الدور في الإعدادات > النظام",
    },
    "task.approval_paused_step": {
        "en": "Paused at step {step} of {total}: waiting for your approval.",
        "ar": "توقفت المهمة عند الخطوة {step} من {total}: بانتظار موافقتك.",
    },
    "task.approval_paused": {
        "en": "Paused: waiting for your approval.",
        "ar": "توقفت المهمة: بانتظار موافقتك.",
    },
    # A long task's step whose receipt never closed, found after a restart:
    # {check} is how to check it (agent/unknown_outcome.check_line).
    "task.effect_uncertain": {
        "en": (
            "The outcome of {label} is unknown (interrupted before confirmation), "
            "so I did not retry it automatically. {check} Reply: retry, mark done, or skip."
        ),
        "ar": (
            "نتيجة الأداة ({label}) غير مؤكدة (توقفت قبل التأكيد)، لذلك لم أعد تنفيذها تلقائياً. "
            "{check} أجب بـ: أعد المحاولة، أو تم، أو تخطى."
        ),
    },
    # A step whose effect is unknown ends its turn on one plain answer
    # (kazma_core/agent/unknown_outcome.py): what was tried, why its outcome
    # is not known, that it was not run again, how to check, ask again.
    "task.unknown_outcome.a_step": {"en": "a step", "ar": "خطوة"},
    "task.unknown_outcome.tried": {
        "en": "I started {tool}{target}, but {cause}.",
        "ar": "بدأتُ تنفيذ {tool}{target}، لكن {cause}.",
    },
    "task.unknown_outcome.cause.timeout": {
        "en": "it did not finish in time",
        "ar": "لم ينتهِ في الوقت المحدد",
    },
    "task.unknown_outcome.cause.dispatch": {
        "en": "it stopped before it confirmed what it did",
        "ar": "توقّف قبل أن يؤكد ما فعله",
    },
    "task.unknown_outcome.cause.receipt": {
        "en": "its result could not be saved after it finished",
        "ar": "تعذّر حفظ نتيجته بعد أن انتهى",
    },
    "task.unknown_outcome.cause.reported": {
        "en": "it reported a failure after it had started",
        "ar": "أبلغ عن خطأ بعد أن بدأ",
    },
    "task.unknown_outcome.cause.replay": {
        "en": "an earlier attempt of it was never confirmed",
        "ar": "لم تتأكد محاولة سابقة له",
    },
    "task.unknown_outcome.cause.recorded": {
        "en": "the record of an earlier attempt does not say what it did",
        "ar": "سجلّ محاولة سابقة له لا يبيّن ما فعلته",
    },
    # The tool's own safe error line, quoted as it said it.
    "task.unknown_outcome.reason": {
        "en": "It said: {reason}.",
        "ar": "وقد قال: {reason}.",
    },
    "task.unknown_outcome.unknown": {
        "en": "So it may or may not have happened. I did not run it again: a step whose outcome is unknown "
              "is never repeated.",
        "ar": "لذلك ربما تم وربما لم يتم. لم أُعِد تنفيذه: الخطوة التي لا تُعرف نتيجتها لا تُكرَّر أبدًا.",
    },
    "task.unknown_outcome.check.write_fs": {
        "en": "To check, open the file it would have changed and see whether it did.",
        "ar": "للتحقق، افتح الملف الذي كان سيغيّره وانظر هل تغيّر.",
    },
    "task.unknown_outcome.check.outbound": {
        "en": "To check, look where it would have arrived (the chat, the mailbox or the post) "
              "before you send it again.",
        "ar": "للتحقق، انظر حيث كان سيصل (المحادثة أو البريد أو المنشور) قبل أن ترسله مرة أخرى.",
    },
    "task.unknown_outcome.check.exec": {
        "en": "To check, look at what the command would have changed (files, programs or packages) "
              "before you run it again.",
        "ar": "للتحقق، انظر ما كان الأمر سيغيّره (الملفات أو البرامج أو الحزم) قبل أن تشغّله مرة أخرى.",
    },
    "task.unknown_outcome.check.identity": {
        "en": "To check, look at the account on the service itself.",
        "ar": "للتحقق، انظر إلى الحساب في الخدمة نفسها.",
    },
    "task.unknown_outcome.check.schedule": {
        "en": "To check, open Scheduled and see whether the job is there.",
        "ar": "للتحقق، افتح صفحة المهام المجدولة وانظر هل المهمة موجودة.",
    },
    "task.unknown_outcome.check.config": {
        "en": "To check, open Settings and see whether the value changed.",
        "ar": "للتحقق، افتح الإعدادات وانظر هل تغيّرت القيمة.",
    },
    "task.unknown_outcome.check.write_memory": {
        "en": "To check, open Memory and look for it.",
        "ar": "للتحقق، افتح صفحة الذاكرة وابحث عنه.",
    },
    "task.unknown_outcome.check.delegate": {
        "en": "To check, open Runs and see whether the work started.",
        "ar": "للتحقق، افتح صفحة التشغيلات وانظر هل بدأ العمل.",
    },
    "task.unknown_outcome.check.other": {
        "en": "To check, look yourself at what it would have changed.",
        "ar": "للتحقق، انظر بنفسك إلى ما كان سيغيّره.",
    },
    # How to check, with the step named first: an answer that does not name
    # it (a call whose chat went away after it started, runs.gate_fate.cut).
    "task.unknown_outcome.check_step": {
        "en": "The call was {tool}{target}. {check}",
        "ar": "كان الإجراء {tool}{target}. {check}",
    },
    "task.unknown_outcome.ask_again": {
        "en": "If it did not happen and you still want it, ask me again.",
        "ar": "إن لم يتم وما زلت تريده، فاطلبه مني مرة أخرى.",
    },
    # An action outside Kazma whose outcome is unknown is not run again until
    # the person answers the card that asks when it is called again
    # (effect_journal.repeat_of): the card's three answers, as its buttons say
    # them (chat.hitl_effect_*).
    "task.unknown_outcome.card_asks": {
        "en": "I will not try it again by myself. If it is asked for again, a card asks you first: "
              "Send it again, It went out, or Skip.",
        "ar": "لن أحاول تنفيذه مرة أخرى من تلقاء نفسي. إن طُلب مرة أخرى، فستسألك بطاقة أولًا: "
              "«أرسله مرة أخرى» أو «تم إرساله» أو «تخطَّ».",
    },
    # A repeat card's answer that ran nothing, by its real cause
    # (graph_tool_worker._answer_not_taken; the review-6 findings L2, L3).
    "task.repeat_answer.not_yours": {
        "en": "Not run: the answer to the card about {tool} did not come from the person whose request it is "
              "or from this space's owner, so it was not taken. Nothing was done.",
        "ar": "لم يُنفَّذ: الإجابة عن البطاقة الخاصة بـ {tool} لم تأتِ من صاحب الطلب ولا من مالك هذه المساحة، "
              "فلم تُعتمد. لم يُنفَّذ شيء.",
    },
    "task.repeat_answer.unread": {
        "en": "Not run: the answer to the card about {tool} could not be checked or kept just now. Nothing was "
              "done; if it is asked for again, the card asks again.",
        "ar": "لم يُنفَّذ: تعذّر الآن التحقق من الإجابة عن البطاقة الخاصة بـ {tool} أو حفظها. لم يُنفَّذ شيء، "
              "وإن طُلب مرة أخرى فستسأل البطاقة من جديد.",
    },
    # What Continue answers for a turn a restart cut whose chat or turn was
    # forgotten since (kazma_ui.turn_resume; the review-6 finding L1), in the
    # language of the cut turn's message.
    "task.cut_turn_forgotten": {
        "en": "This chat was forgotten after a restart cut its turn off, so the turn was closed: nothing of it "
              "runs again.",
        "ar": "نُسيت هذه المحادثة بعد أن قطعت إعادة التشغيل دورها، فأُغلق الدور: لن يُعاد تشغيل شيء منه.",
    },
    "task.cut_turn_forget_unread": {
        "en": "Whether this chat was forgotten could not be read right now; try again.",
        "ar": "تعذّرت الآن قراءة ما إذا كانت هذه المحادثة قد نُسيت؛ حاول مرة أخرى.",
    },
    "task.repeat_answer.forgotten": {
        "en": "Not run: the person chose on its card not to run {tool}. What the card asked about was forgotten "
              "while it waited, so the answer is kept for this request alone. Nothing was done.",
        "ar": "لم يُنفَّذ: اختار صاحب الطلب في البطاقة ألّا يُنفَّذ {tool}. ونُسي ما كانت البطاقة تسأل عنه وهي "
              "تنتظر، فحُفظت الإجابة لهذا الطلب وحده. لم يُنفَّذ شيء.",
    },
    "task.unknown_outcome.withheld": {
        "en": "I did not start {tool}{target}: it could not be recorded safely first, so nothing was done. "
              "Ask me again in a moment.",
        "ar": "لم أبدأ تنفيذ {tool}{target}: تعذّر تسجيله بأمان أولًا، فلم يُنفَّذ شيء. اطلبه مني مرة أخرى بعد قليل.",
    },
    "task.child_end": {
        "en": "Background {kind} job ({child_id}) finished ({state}).",
        "ar": "انتهت المهمة الخلفية ({kind}، {child_id}) بالحالة ({state}).",
    },
    # A task whose turn was gone (a restart, a cut-off turn), ended as the
    # next message's turn opens (agent/task_liveness.py, agent/turn_tasks.py).
    "task.ended_no_turn": {
        "en": (
            "The earlier task in this chat was ended: the turn that was running it had stopped "
            "(a restart or a cut-off turn) before it finished."
        ),
        "ar": (
            "انتهت المهمة السابقة في هذه المحادثة: توقّف الدور الذي كان ينفّذها "
            "(إعادة تشغيل أو دور انقطع) قبل أن تكتمل."
        ),
    },
    # Read through t_plural: {n} is the task's step count, {done} the steps done.
    "task.ended_steps.zero": {"en": "It had no steps.", "ar": "لم تكن فيها خطوات."},
    "task.ended_steps.one": {"en": "{done} of {n} step was done.", "ar": "أُنجزت {done} من خطوة واحدة."},
    "task.ended_steps.two": {"en": "{done} of {n} steps were done.", "ar": "أُنجزت {done} من خطوتين."},
    "task.ended_steps.few": {"en": "{done} of {n} steps were done.", "ar": "أُنجزت {done} من {n} خطوات."},
    "task.ended_steps.many": {"en": "{done} of {n} steps were done.", "ar": "أُنجزت {done} من {n} خطوةً."},
    "task.ended_steps.other": {"en": "{done} of {n} steps were done.", "ar": "أُنجزت {done} من {n} خطوة."},
    # Read through t_plural: {n} is how many messages sent to the task went unread.
    "task.ended_unread.zero": {
        "en": "No message you sent to it went unread.",
        "ar": "لم تبقَ رسالة أرسلتها إليها دون قراءة.",
    },
    "task.ended_unread.one": {
        "en": "{n} message you sent to it was never read; send it again if it still matters.",
        "ar": "لم تُقرأ رسالة واحدة أرسلتها إليها؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    "task.ended_unread.two": {
        "en": "{n} messages you sent to it were never read; send them again if they still matter.",
        "ar": "لم تُقرأ رسالتان أرسلتهما إليها؛ أعد إرسالهما إن كانتا ما زالتا تهمّانك.",
    },
    "task.ended_unread.few": {
        "en": "{n} messages you sent to it were never read; send them again if they still matter.",
        "ar": "لم تُقرأ {n} رسائل أرسلتها إليها؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    "task.ended_unread.many": {
        "en": "{n} messages you sent to it were never read; send them again if they still matter.",
        "ar": "لم تُقرأ {n} رسالةً أرسلتها إليها؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    "task.ended_unread.other": {
        "en": "{n} messages you sent to it were never read; send them again if they still matter.",
        "ar": "لم تُقرأ {n} رسالة أرسلتها إليها؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    # Read through t_plural: {n} is how many messages the person added as their
    # task ended, which no turn read (agent/turn_tasks.unread_notice).
    "task.unread_steers.zero": {
        "en": "No message you sent as the task was ending went unread.",
        "ar": "لم تبقَ رسالة أرسلتها والمهمة تنتهي دون قراءة.",
    },
    "task.unread_steers.one": {
        "en": "{n} message you sent as the task was ending was not read; send it again if it still matters.",
        "ar": "لم تُقرأ رسالة واحدة أرسلتها والمهمة تنتهي؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    "task.unread_steers.two": {
        "en": "{n} messages you sent as the task was ending were not read; send them again if they still matter.",
        "ar": "لم تُقرأ رسالتان أرسلتهما والمهمة تنتهي؛ أعد إرسالهما إن كانتا ما زالتا تهمّانك.",
    },
    "task.unread_steers.few": {
        "en": "{n} messages you sent as the task was ending were not read; send them again if they still matter.",
        "ar": "لم تُقرأ {n} رسائل أرسلتها والمهمة تنتهي؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    "task.unread_steers.many": {
        "en": "{n} messages you sent as the task was ending were not read; send them again if they still matter.",
        "ar": "لم تُقرأ {n} رسالةً أرسلتها والمهمة تنتهي؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    "task.unread_steers.other": {
        "en": "{n} messages you sent as the task was ending were not read; send them again if they still matter.",
        "ar": "لم تُقرأ {n} رسالة أرسلتها والمهمة تنتهي؛ أعد إرسالها إن كانت ما زالت تهمّك.",
    },
    "task.ended_answer_below": {
        "en": "Your new message is answered below.",
        "ar": "رسالتك الجديدة مُجاب عنها أدناه.",
    },
    # A long task's stopped summary (agent/task_check.format_stopped_task_summary),
    # in the language of the person's message. {reason} is the stop's code.
    "task.stopped.head": {
        "en": "Task stopped before completion (reason: {reason}).",
        "ar": "توقّفت المهمة قبل اكتمالها ({reason}).",
    },
    # The person declined a tool on its approval card and the model answered
    # without it (stop reason declined:<tools>). Read through t_plural: {n} is
    # how many tools were declined, {tools} their names.
    "task.stopped.declined.zero": {
        "en": "Task stopped before completion: you declined the tools {tools}, so they did not run, "
              "and anything above was written without them.",
        "ar": "توقّفت المهمة قبل اكتمالها: رُفض تشغيل الأدوات {tools}، فلم تعمل، وما ورد أعلاه كُتب من دونها.",
    },
    "task.stopped.declined.one": {
        "en": "Task stopped before completion: you declined the tool {tools}, so it did not run, "
              "and anything above was written without it.",
        "ar": "توقّفت المهمة قبل اكتمالها: رُفض تشغيل الأداة {tools}، فلم تعمل، وما ورد أعلاه كُتب من دونها.",
    },
    "task.stopped.declined.two": {
        "en": "Task stopped before completion: you declined the tools {tools}, so they did not run, "
              "and anything above was written without them.",
        "ar": "توقّفت المهمة قبل اكتمالها: رُفض تشغيل الأداتين {tools}، فلم تعملا، وما ورد أعلاه كُتب من دونهما.",
    },
    "task.stopped.declined.few": {
        "en": "Task stopped before completion: you declined the tools {tools}, so they did not run, "
              "and anything above was written without them.",
        "ar": "توقّفت المهمة قبل اكتمالها: رُفض تشغيل الأدوات {tools}، فلم تعمل، وما ورد أعلاه كُتب من دونها.",
    },
    "task.stopped.declined.many": {
        "en": "Task stopped before completion: you declined the tools {tools}, so they did not run, "
              "and anything above was written without them.",
        "ar": "توقّفت المهمة قبل اكتمالها: رُفض تشغيل الأدوات {tools}، فلم تعمل، وما ورد أعلاه كُتب من دونها.",
    },
    "task.stopped.declined.other": {
        "en": "Task stopped before completion: you declined the tools {tools}, so they did not run, "
              "and anything above was written without them.",
        "ar": "توقّفت المهمة قبل اكتمالها: رُفض تشغيل الأدوات {tools}، فلم تعمل، وما ورد أعلاه كُتب من دونها.",
    },
    "task.stopped.done": {
        "en": "- Completed steps ({done}/{total}): {steps}",
        "ar": "- الخطوات المكتملة ({done}/{total}): {steps}",
    },
    "task.stopped.open": {
        "en": "- Open steps ({n}): {steps}",
        "ar": "- الخطوات المتبقية ({n}): {steps}",
    },
    # One step in those lines: {status} is the plan card's word for it (chat.plan_*).
    "task.stopped.step": {"en": "{id}: {title} [{status}]", "ar": "{id}: {title} [{status}]"},
    "task.stopped.list_sep": {"en": ", ", "ar": "، "},
    "task.stopped.continue": {
        "en": "Reply with how you want to continue.",
        "ar": "للمتابعة، أرسل رسالة توضّح ما تريد استكماله.",
    },
    # Read through t_plural: {n} model calls of the task had no configured price.
    "task.unpriced_calls.zero": {
        "en": "Note: {n} model calls had no configured price ($0 recorded).",
        "ar": "ملاحظة: لم تتضمّن المهمة أي استدعاء بدون سعر مسجّل.",
    },
    "task.unpriced_calls.one": {
        "en": "Note: {n} model call had no configured price ($0 recorded).",
        "ar": "ملاحظة: تضمّنت المهمة استدعاءً واحدًا بدون سعر مسجّل.",
    },
    "task.unpriced_calls.two": {
        "en": "Note: {n} model calls had no configured price ($0 recorded).",
        "ar": "ملاحظة: تضمّنت المهمة استدعاءين بدون سعر مسجّل.",
    },
    "task.unpriced_calls.few": {
        "en": "Note: {n} model calls had no configured price ($0 recorded).",
        "ar": "ملاحظة: تضمّنت المهمة {n} استدعاءات بدون سعر مسجّل.",
    },
    "task.unpriced_calls.many": {
        "en": "Note: {n} model calls had no configured price ($0 recorded).",
        "ar": "ملاحظة: تضمّنت المهمة {n} استدعاءً بدون سعر مسجّل.",
    },
    "task.unpriced_calls.other": {
        "en": "Note: {n} model calls had no configured price ($0 recorded).",
        "ar": "ملاحظة: تضمّنت المهمة {n} استدعاء بدون سعر مسجّل.",
    },
    # The read-only question of a task whose plan writes ({names}: those steps).
    "task.read_only_question": {
        "en": "This task is currently set to read-only, but the plan includes write/external step(s) "
              "({names}). Keep read-only (blocking write steps), or allow writes for this task?",
        "ar": "هذه المحادثة مضبوطة على وضع القراءة فقط، لكن الخطة تتضمن خطوات كتابة أو إرسال ({names}). "
              "هل تريد الإبقاء على وضع القراءة فقط (تُعلّق خطوات الكتابة)، أم السماح بالكتابة لهذه المهمة؟",
    },
}
