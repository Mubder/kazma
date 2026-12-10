"""``language`` UI strings: the interface language a person keeps (5 Dec 2026).

The switch on the sign-in and invitation pages (``sign_in_language.js``)
and the in-app switch's word when the account could not keep the choice
(``modules/components.js``).
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    # The switch shows the other language's own name; its accessible name
    # says what it does, in the page's language.
    "language.other_name": {"en": "عربي", "ar": "EN"},
    "language.switch_other": {"en": "Switch to Arabic", "ar": "التبديل إلى الإنجليزية"},
    "language.password_not_kept": {
        "en": "The page changed language: type your password again.",
        "ar": "تغيّرت لغة الصفحة: اكتب كلمة المرور مرة أخرى.",
    },
    "common.language_not_saved": {
        "en": "The language is set in this browser only: it could not be saved to your account.",
        "ar": "ضُبطت اللغة في هذا المتصفح فقط: تعذّر حفظها في حسابك.",
    },
}
