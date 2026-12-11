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
              "يُظهر الخط ألوان جميع أعضائها. كل لون لشخص واحد على Kazma هذا.",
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
        "ar": "لون Kazma الأزرق غير متاح: يبقى لـ Kazma، لردوده وأزراره.",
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
              "حتى 5 ميغابايت. يحتفظ Kazma بنسخة مربعة صغيرة دون الموقع أو تفاصيل الكاميرا.",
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
    "photo.photo_too_large": {"en": "The picture is larger than 5 MB.", "ar": "الصورة أكبر من 5 ميغابايت."},
    "photo.photo_unreadable": {"en": "This picture could not be read.", "ar": "تعذّرت قراءة هذه الصورة."},
    "photo.photo_empty": {"en": "Choose a picture first.", "ar": "اختر صورة أولًا."},
    "photo.photo_unavailable": {
        "en": "This install cannot read pictures (its image library is not installed).",
        "ar": "لا يستطيع هذا التثبيت قراءة الصور (مكتبة الصور غير مثبّتة).",
    },
    "photo.alt": {"en": "Your photo", "ar": "صورتك"},
    # How many people a shared space has, after its kind in the header's
    # space chip ("Shared · 2 people").
    "spaces.people_count.zero": {"en": "No people", "ar": "لا أحد"},
    "spaces.people_count.one": {"en": "1 person", "ar": "شخص واحد"},
    "spaces.people_count.two": {"en": "{n} people", "ar": "شخصان"},
    "spaces.people_count.few": {"en": "{n} people", "ar": "{n} أشخاص"},
    "spaces.people_count.many": {"en": "{n} people", "ar": "{n} شخصًا"},
    "spaces.people_count.other": {"en": "{n} people", "ar": "{n} شخص"},
}
