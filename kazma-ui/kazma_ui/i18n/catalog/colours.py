"""``colours`` UI strings: each person's colour (Spaces, 5 Dec 2026).

The colour picker in Settings -> My account (``person_colour_settings.js``),
the chat's name tags and the header's space chip (``person_colours.js``).
The palette itself is ``kazma_core.spaces.colours.PALETTE``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    # The palette's names, in its order.
    "colours.sky": {"en": "Sky", "ar": "سماوي"},
    "colours.amber": {"en": "Amber", "ar": "كهرماني"},
    "colours.rose": {"en": "Rose", "ar": "وردي"},
    "colours.mint": {"en": "Mint", "ar": "نعناعي"},
    "colours.violet": {"en": "Violet", "ar": "بنفسجي"},
    "colours.coral": {"en": "Coral", "ar": "مرجاني"},
    "colours.lime": {"en": "Lime", "ar": "ليموني"},
    "colours.teal": {"en": "Teal", "ar": "فيروزي"},
    # Settings -> My account -> Your colour.
    "colours.title": {"en": "Your colour", "ar": "لونك"},
    "colours.intro": {
        "en": "It marks your messages, and the thin line at the top while you are in your own space. "
              "In a shared space the line shows every member's colour. Each colour belongs to one "
              "person on this Kazma.",
        "ar": "يميّز رسائلك، والخط الرفيع أعلى الصفحة وأنت في مساحتك الخاصة. في المساحة المشتركة "
              "يُظهر الخط ألوان جميع أعضائها. كل لون لشخص واحد على كاظمه هذه.",
    },
    "colours.group": {"en": "Colours", "ar": "الألوان"},
    "colours.yours": {"en": "Yours", "ar": "لونك"},
    "colours.free": {"en": "Free", "ar": "متاح"},
    "colours.taken": {"en": "Taken", "ar": "محجوز"},
    # Followed by the holder's name, in its own isolate.
    "colours.taken_by": {"en": "Taken by", "ar": "محجوز لـ"},
    # A swatch's accessible name: the colour's name, then its state.
    "colours.label_yours": {"en": "{colour}, your colour", "ar": "{colour}، لونك"},
    "colours.label_free": {"en": "{colour}, free", "ar": "{colour}، متاح"},
    "colours.label_taken": {"en": "{colour}, taken", "ar": "{colour}، محجوز"},
    "colours.label_taken_by": {"en": "{colour}, taken by {name}", "ar": "{colour}، محجوز لـ {name}"},
    "colours.preview": {"en": "Preview", "ar": "معاينة"},
    "colours.preview_dark": {"en": "This is how your messages look.", "ar": "هكذا تبدو رسائلك."},
    "colours.kazma_blue": {
        "en": "Kazma's own blue is not offered: it stays Kazma's, for its replies and buttons.",
        "ar": "لون كاظمه الأزرق غير متاح: يبقى لـ كاظمه، لردودها وأزرارها.",
    },
    "colours.save": {"en": "Save", "ar": "حفظ"},
    "colours.saved": {"en": "Your colour is saved.", "ar": "حُفظ لونك."},
    "colours.load_failed": {
        "en": "The colours cannot be read right now. Try again.",
        "ar": "تعذّرت قراءة الألوان الآن. حاول مرة أخرى.",
    },
    "colours.err_colour_taken": {
        "en": "Someone took that colour a moment ago. Choose another.",
        "ar": "اختار أحدهم هذا اللون قبل لحظة. اختر لونًا آخر.",
    },
    "colours.err_save": {
        "en": "Your colour could not be saved. Try again.",
        "ar": "تعذّر حفظ لونك. حاول مرة أخرى.",
    },
    # The chat's name tag on a message of the person looking.
    "colours.you": {"en": "You", "ar": "أنت"},
    # My account -> Your photo (UI note 7, spaces.photos).
    "photo.title": {"en": "Your photo", "ar": "صورتك"},
    "photo.intro": {
        "en": "It shows in the header and beside your messages; people who share a space with you see it "
              "beside yours. JPEG, PNG or WebP, up to 5 MB. Kazma keeps a small square copy, without the "
              "location or camera details.",
        "ar": "تظهر في الشريط العلوي وبجانب رسائلك، ويراها من يشاركك مساحة بجانب رسائلك. JPEG أو PNG أو WebP "
              "حتى 5 ميغابايت. تحتفظ كاظمه بنسخة مربعة صغيرة دون الموقع أو تفاصيل الكاميرا.",
    },
    "photo.upload": {"en": "Upload a photo", "ar": "ارفع صورة"},
    "photo.replace": {"en": "Change photo", "ar": "غيّر الصورة"},
    "photo.remove": {"en": "Remove photo", "ar": "أزل الصورة"},
    "photo.none": {"en": "No photo: your initial shows.", "ar": "لا صورة: يظهر الحرف الأول من اسمك."},
    "photo.saved": {"en": "Your photo is saved.", "ar": "حُفظت صورتك."},
    "photo.removed": {"en": "Your photo is removed.", "ar": "أُزيلت صورتك."},
    "photo.failed": {"en": "The photo could not be saved.", "ar": "تعذّر حفظ الصورة."},
    "photo.load_failed": {"en": "Your photo could not be read.", "ar": "تعذّرت قراءة صورتك."},
    "photo.photo_format": {"en": "Choose a JPEG, PNG or WebP picture.", "ar": "اختر صورة JPEG أو PNG أو WebP."},
    "photo.photo_too_large": {
        "en": "Choose a picture up to 5 MB and 12 megapixels.",
        "ar": "اختر صورة لا تتجاوز 5 ميغابايت و12 ميغابكسل.",
    },
    "photo.photo_busy": {
        "en": "Another photo is being processed. Try again in a moment.",
        "ar": "تجري معالجة صورة أخرى. حاول مجددًا بعد قليل.",
    },
    "photo.photo_unreadable": {"en": "This picture could not be read.", "ar": "تعذّرت قراءة هذه الصورة."},
    "photo.photo_empty": {"en": "Choose a picture first.", "ar": "اختر صورة أولًا."},
    "photo.photo_unavailable": {
        "en": "This install cannot read pictures (its image library is not installed).",
        "ar": "لا يستطيع هذا التثبيت قراءة الصور (مكتبة الصور غير مثبّتة).",
    },
    "photo.alt": {"en": "Your photo", "ar": "صورتك"},
    # My account -> Your name (account_name_api, identity.set_display_name).
    "account_name.title": {"en": "Your name", "ar": "اسمك"},
    "account_name.intro": {
        "en": "The name Kazma shows for you: at the foot of the menu, beside your messages, and to the people "
              "who share a space with you.",
        "ar": "الاسم الذي تُظهره كاظمه لك: أسفل القائمة، وبجانب رسائلك، ولمن يشاركك مساحة.",
    },
    "account_name.label": {"en": "Display name", "ar": "الاسم المعروض"},
    "account_name.empty_note": {
        "en": "Leave it empty to show your username.",
        "ar": "اتركه فارغًا ليظهر اسم المستخدم.",
    },
    "account_name.username": {"en": "Username", "ar": "اسم المستخدم"},
    "account_name.username_note": {
        "en": "You sign in with it. It does not change here.",
        "ar": "تسجّل الدخول به، ولا يتغيّر من هنا.",
    },
    "account_name.save": {"en": "Save name", "ar": "احفظ الاسم"},
    "account_name.saved": {"en": "Your name is saved.", "ar": "حُفظ اسمك."},
    "account_name.load_failed": {"en": "Your name could not be read.", "ar": "تعذّرت قراءة اسمك."},
    "account_name.err_save": {
        "en": "Your name could not be saved. Try again.",
        "ar": "تعذّر حفظ اسمك. حاول مرة أخرى.",
    },
    "account_name.err_display_name_too_long": {"en": "That name is too long.", "ar": "هذا الاسم طويل جدًا."},
    "account_name.err_bad_display_name": {
        "en": "That name has a character that cannot be shown. Type it again.",
        "ar": "في هذا الاسم حرف لا يمكن عرضه. اكتبه مرة أخرى.",
    },
    "account_name.err_display_name_taken": {
        "en": "Someone on this Kazma already goes by that name. Choose another.",
        "ar": "هناك من يحمل هذا الاسم على كاظمه هذه. اختر اسمًا آخر.",
    },
    "account_name.err_own_sign_in_only": {
        "en": "Only your own sign-in can change your name.",
        "ar": "لا يغيّر اسمك إلا تسجيل دخولك أنت.",
    },
    "account_name.err_no_account": {
        "en": "This sign-in has no Kazma account, so it has no name to change.",
        "ar": "لا حساب في كاظمه لتسجيل الدخول هذا، فلا اسم له يتغيّر.",
    },
    # How many people a shared space has, after its kind in the header's
    # space chip ("Shared · 2 people").
    "spaces.people_count.zero": {"en": "No people", "ar": "لا أحد"},
    "spaces.people_count.one": {"en": "1 person", "ar": "شخص واحد"},
    "spaces.people_count.two": {"en": "{n} people", "ar": "شخصان"},
    "spaces.people_count.few": {"en": "{n} people", "ar": "{n} أشخاص"},
    "spaces.people_count.many": {"en": "{n} people", "ar": "{n} شخصًا"},
    "spaces.people_count.other": {"en": "{n} people", "ar": "{n} شخص"},
}
