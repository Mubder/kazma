"""Long-task notices the core sends: a parked approval, an unknown outcome, a child ending."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "task.approval_paused_step": {
        "en": "Paused at step {step} of {total}: waiting for your approval.",
        "ar": "توقفت المهمة عند الخطوة {step} من {total}: بانتظار موافقتك.",
    },
    "task.approval_paused": {
        "en": "Paused: waiting for your approval.",
        "ar": "توقفت المهمة: بانتظار موافقتك.",
    },
    "task.effect_uncertain": {
        "en": (
            "The outcome of {label} is unknown (interrupted before confirmation), "
            "so I did not retry it automatically. Reply: retry, mark done, or skip."
        ),
        "ar": (
            "نتيجة الأداة ({label}) غير مؤكدة (توقفت قبل التأكيد)، لذلك لم أعد تنفيذها تلقائياً. "
            "أجب بـ: أعد المحاولة، أو تم، أو تخطى."
        ),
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
}
