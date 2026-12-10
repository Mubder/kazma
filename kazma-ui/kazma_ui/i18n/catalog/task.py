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
}
