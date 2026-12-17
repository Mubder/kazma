"""My account → Chat apps (Spaces stage 3): a person's own Telegram,
Discord, Slack and WhatsApp accounts, linked to their Kazma account."""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "chat_links.title": {"en": "Chat apps", "ar": "تطبيقات الدردشة"},
    "chat_links.intro": {
        "en": "Link your own Telegram, Discord, Slack or WhatsApp account to your Kazma account. "
              "What you send the bot from a linked account runs as you, in your space; nobody "
              "else's account can.",
        "ar": "اربط حسابك أنت في Telegram أو Discord أو Slack أو WhatsApp بحسابك في كاظمه. "
              "ما ترسله إلى البوت من حساب مربوط يُنفَّذ باسمك، في مساحتك؛ ولا يقدر على ذلك حساب غيرك.",
    },
    "chat_links.load_failed": {
        "en": "Your chat apps could not be read. Try again.",
        "ar": "تعذّرت قراءة تطبيقات الدردشة الخاصة بك. حاول مرة أخرى.",
    },
    "chat_links.col_app": {"en": "Chat app", "ar": "التطبيق"},
    "chat_links.col_account": {"en": "Your account there", "ar": "حسابك فيه"},
    "chat_links.col_linked": {"en": "Linked", "ar": "رُبط في"},
    "chat_links.switched_off": {
        "en": "Chat apps is off for you, so no chat app can be linked and Kazma does not answer the ones "
              "you linked. They are kept. The admin turns it on in Settings → People.",
        "ar": "ميزة «تطبيقات المحادثة» غير مفعّلة لك، فلا يمكن ربط تطبيق ولا ترد كاظمه على ما ربطته من قبل. "
              "يبقى ربطها محفوظًا. يفعّلها المسؤول من الإعدادات ← الأشخاص.",
    },
    "chat_links.none": {
        "en": "No chat app is linked to your account yet.",
        "ar": "لا يوجد تطبيق دردشة مربوط بحسابك بعد.",
    },
    "chat_links.no_platforms": {
        "en": "This Kazma runs no chat-app bot yet. The admin sets one up in Settings → Adapters & Routes.",
        "ar": "لا تشغّل كاظمه هذه أي بوت دردشة بعد. يُعدّه المشرف من الإعدادات ← المحوّلات والمسارات.",
    },
    "chat_links.link": {"en": "Link {platform}", "ar": "اربط {platform}"},
    "chat_links.send_hint": {
        "en": "Send this to the {platform} bot in a direct message:",
        "ar": "أرسل هذا إلى بوت {platform} في رسالة مباشرة:",
    },
    "chat_links.code_hint": {
        "en": "It works once. Kazma keeps only a fingerprint of it.",
        "ar": "يعمل مرة واحدة. لا تحفظ كاظمه منه إلا بصمته.",
    },
    "chat_links.expires_in": {"en": "Works for {time} more", "ar": "يعمل لمدة {time} أخرى"},
    "chat_links.waiting": {
        "en": "Waiting for your message to the bot…",
        "ar": "بانتظار رسالتك إلى البوت…",
    },
    "chat_links.expired": {
        "en": "That code has run out. Get a new one.",
        "ar": "انتهت مدة ذلك الرمز. احصل على رمز جديد.",
    },
    "chat_links.done": {
        "en": "Linked: your {platform} account {id}.",
        "ar": "تمّ الربط: حسابك في {platform} {id}.",
    },
    "chat_links.copy": {"en": "Copy", "ar": "نسخ"},
    "chat_links.copied": {"en": "Copied", "ar": "نُسخ"},
    "chat_links.copy_failed": {
        "en": "Could not copy. Select the text instead.",
        "ar": "تعذّر النسخ. حدّد النص بدلًا من ذلك.",
    },
    "chat_links.open_bot": {"en": "Open the bot", "ar": "افتح البوت"},
    "chat_links.err_spaces_off": {
        "en": "Chat apps are linked once Spaces is on for this install.",
        "ar": "تُربط تطبيقات الدردشة بعد تشغيل المساحات في هذا التثبيت.",
    },
    "chat_links.err_unavailable": {
        "en": "Accounts cannot be read right now. Try again.",
        "ar": "تعذّرت قراءة الحسابات الآن. حاول مرة أخرى.",
    },
    "chat_links.allowlist_retired": {
        "en": "Spaces is on: this bot answers the people who linked their own account here "
              "(each in My account → Chat apps). Allowed IDs are no longer read.",
        "ar": "المساحات مفعّلة: يرد هذا البوت على من ربط حسابه هنا (كلٌّ من حسابي ← تطبيقات "
              "الدردشة). لم تعد المعرّفات المسموح لها تُقرأ.",
    },
    "chat_links.people_links": {"en": "Chat apps:", "ar": "تطبيقات الدردشة:"},
    "chat_links.people_no_links": {"en": "none linked", "ar": "لا شيء مربوط"},
    "chat_links.err_code": {
        "en": "Could not get a code. Try again.",
        "ar": "تعذّر الحصول على رمز. حاول مرة أخرى.",
    },
    "chat_links.unlink": {
        "en": "Unlink",
        "ar": "فكّ الربط",
    },
    "chat_links.unlink_title": {
        "en": "Unlink {platform}?",
        "ar": "فكّ ربط {platform}؟",
    },
    "chat_links.unlink_confirm": {
        "en": ("Kazma will no longer answer this {platform} account, and replies waiting for it are "
               "dropped. You can link it again later."),
        "ar": "لن ترد كاظمه على حساب {platform} هذا بعد الآن، وتُلغى الردود التي تنتظر إرسالها إليه. يمكنك ربطه مرة أخرى لاحقًا.",
    },
    "chat_links.unlinked": {
        "en": "Unlinked: Kazma no longer answers that {platform} account.",
        "ar": "فُكّ الربط: لم تعد كاظمه ترد على حساب {platform} ذلك.",
    },
    "chat_links.unlink_failed": {
        "en": "Could not unlink. Try again.",
        "ar": "تعذّر فكّ الربط. حاول مرة أخرى.",
    },
    "chat_links.notice_linked_title": {
        "en": "A chat app was linked to your account",
        "ar": "رُبط تطبيق دردشة بحسابك",
    },
    "chat_links.notice_linked_body": {
        "en": ("On {when}, {platform} account {user} was linked to your Kazma account with a code you "
               "asked for. What it sends runs as you. If that was not you, unlink it now."),
        "ar": ("في {when} رُبط حساب {platform} رقم {user} بحسابك في كاظمه برمز طلبته. ما يرسله يُنفَّذ "
               "باسمك. إن لم يكن ذلك أنت ففكّ ربطه الآن."),
    },
    "chat_links.notice_linked_keep": {
        "en": "It was me",
        "ar": "كنتُ أنا",
    },
}
