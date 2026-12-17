"""Route sensitive mentions to a person before sharing content with a model."""

from __future__ import annotations

import logging
import time
from typing import Any

from kazma_core.x_api.consent import _words

logger = logging.getLogger(__name__)

# A high precision first pass. A non-match grants no authority to publish.
# Each English phrase has its Arabic, in the words people write: Gulf and
# standard Arabic, the future on its verb ("ساقتل") and as "راح". Spelled as
# ``_words`` leaves them. Pairs: tests/test_paired_languages.py.
_CATEGORIES = (
    ("safety", "urgent", 15, (
        "kill myself", "hurt myself", "end my life", "commit suicide", "kill you", "death threat",
        "اقتل نفسي", "ساقتل نفسي", "بقتل نفسي", "اؤذي نفسي", "ساؤذي نفسي", "انهي حياتي", "سانهي حياتي",
        "ابي انتحر", "بنتحر", "سانتحر", "اريد ان انتحر", "اريد الانتحار",
        "راح اقتلك", "ساقتلك", "بقتلك", "تهديد بالقتل",
    )),
    ("privacy", "urgent", 30, (
        "my password is", "my account was hacked", "my account got hacked", "my account has been hacked", "data breach",
        "private information leaked", "my data leaked", "my data was leaked",
        "كلمة مروري", "كلمة سري", "تهكر حسابي", "اخترق حسابي", "اختراق حسابي", "حسابي مخترق",
        "تسريب بيانات", "تسربت بياناتي", "تسربت معلوماتي",
    )),
    ("data_loss", "urgent", 30, (
        "lost my data", "my data disappeared", "deleted my files", "lost my files", "my files disappeared", "my files were deleted",
        "my conversations disappeared", "my chats disappeared", "my chats were deleted",
        "فقدت بياناتي", "ضاعت بياناتي", "اختفت بياناتي", "مسحت ملفاتي", "حذفت ملفاتي", "حذفتم ملفاتي", "فقدت ملفاتي", "ضاعت ملفاتي",
        "اختفت ملفاتي", "اختفت محادثاتي", "انمسحت محادثاتي", "حذفت محادثاتي",
    )),
    ("legal", "high", 120, (
        "legal notice", "my lawyer", "take legal action", "filing a lawsuit", "file a lawsuit", "court order",
        "اشعار قانوني", "انذار قانوني", "محامي", "اجراءات قانونية", "اجراء قانوني", "الاجراءات القانونية",
        "برفع قضية", "ارفع قضية", "سارفع قضية", "امر قضائي",
    )),
    ("official", "high", 120, (
        "official inquiry", "official request", "press inquiry", "request for comment",
        "طلب رسمي", "استفسار رسمي", "استفسار صحفي", "طلب تصريح",
    )),
    ("complaint", "normal", 240, (
        "formal complaint", "file a complaint", "i have a complaint", "i want a refund",
        "charged twice", "عندي شكوي", "لدي شكوي", "اقدم شكوي", "تقديم شكوي", "شكوي رسمية",
        "انخصم مرتين", "خصم المبلغ مرتين", "ابي استرجع فلوسي", "اريد استرداد اموالي", "اريد استرداد المبلغ",
    )),
)


def escalation_for(*texts: str, now: float | None = None) -> dict[str, Any] | None:
    """Match each source independently so phrases cannot cross author boundaries."""
    messages = [" " + " ".join(_words(text)) + " " for text in texts if text]
    for category, priority, minutes, phrases in _CATEGORIES:
        if any(" " + phrase + " " in message for message in messages for phrase in phrases):
            started = time.time() if now is None else now
            return {"category": category, "priority": priority, "opened_at": started,
                    "due_at": started + minutes * 60, "owner": "", "state": "open", "note": ""}
    return None
