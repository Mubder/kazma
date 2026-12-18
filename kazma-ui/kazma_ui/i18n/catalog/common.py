"""``common`` UI strings.

One slice of the translation catalog, extracted from the former
2,962-line ``kazma_ui/i18n.py`` (audit O5). Entries are verbatim;
``kazma_ui.i18n`` merges every slice back into ``TRANSLATIONS``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "shell.brand": {"en": "Kazma", "ar": "كاظمه"},
    "shell.manage_spaces": {"en": "Manage spaces", "ar": "إدارة المساحات"},
    "shell.my_account": {"en": "My account", "ar": "حسابي"},
    "shell.language": {"en": "Language", "ar": "اللغة"},
    "shell.english": {"en": "English", "ar": "English"},
    "shell.arabic": {"en": "العربية", "ar": "العربية"},
    "shell.theme": {"en": "Theme", "ar": "المظهر"},
    "shell.light": {"en": "Light", "ar": "فاتح"},
    "shell.dark": {"en": "Dark", "ar": "داكن"},
    "shell.auto": {"en": "System", "ar": "النظام"},
    "shell.about": {"en": "About Kazma", "ar": "عن كاظمه"},
    "shell.sign_out": {"en": "Sign out", "ar": "تسجيل الخروج"},
    "shell.details": {"en": "Chat details", "ar": "تفاصيل المحادثة"},
    "shell.memory_on": {"en": "On", "ar": "مفعّلة"},
    "shell.memory_off": {"en": "Off", "ar": "متوقفة"},
    "shell.pending": {"en": "Saving…", "ar": "جارٍ الحفظ…"},
    "shell.usage": {"en": "Budget and usage", "ar": "الميزانية والاستخدام"},
    "shell.theme_failed": {"en": "Theme applied in this browser only.", "ar": "طُبّق المظهر في هذا المتصفح فقط."},
    "common.send": {"en": "Send", "ar": "إرسال"},
    # A refusal of Kazma's own that carries no sentence (errors.refusal_message:
    # never expected, every class a route answers keeps one).
    "common.request_refused": {"en": "The request was refused.", "ar": "رُفض الطلب."},
    # A refused request's words (static/js/error_words.js, and the server's
    # English in error_envelope.worded_validation): one line per problem.
    "common.answer.field_problem": {"en": "{field}: {problem}", "ar": "{field}: {problem}"},
    # A save the server could not read (422) from a tab opened before an
    # update (modules/build_watch.js outdated()).
    "common.outdated_page": {"en": "This page is from an earlier version of Kazma. Reload the page, then try again.", "ar": "هذه الصفحة من إصدار أقدم من كاظمه. أعد تحميل الصفحة ثم حاول مرة أخرى."},
    "common.answer.field_item": {"en": "{field} {n}", "ar": "{field} {n}"},
    "common.answer.field_path": {"en": "{parent} › {field}", "ar": "{parent} › {field}"},
    "common.answer.field_named": {"en": "“{name}”", "ar": "«{name}»"},
    "common.answer.whole_request": {"en": "The request was not in the expected form.", "ar": "لم يكن الطلب بالشكل المتوقع."},
    "common.answer.problem.missing": {"en": "is required", "ar": "مطلوب"},
    "common.answer.problem.empty": {"en": "cannot be empty", "ar": "لا يمكن أن يكون فارغًا"},
    "common.answer.problem.string_too_short": {"en": "is shorter than allowed (minimum: {min_length})", "ar": "أقصر من المسموح (الحد الأدنى: {min_length})"},
    "common.answer.problem.string_too_long": {"en": "is longer than allowed (maximum: {max_length})", "ar": "أطول من المسموح (الحد الأقصى: {max_length})"},
    "common.answer.problem.too_short": {"en": "has fewer entries than allowed (minimum: {min_length})", "ar": "عدد العناصر أقل من المسموح (الحد الأدنى: {min_length})"},
    "common.answer.problem.too_long": {"en": "has more entries than allowed (maximum: {max_length})", "ar": "عدد العناصر أكثر من المسموح (الحد الأقصى: {max_length})"},
    "common.answer.problem.string_pattern_mismatch": {"en": "is not in the expected format", "ar": "ليس بالصيغة المتوقعة"},
    "common.answer.problem.literal_error": {"en": "must be one of the offered choices", "ar": "يجب أن يكون أحد الخيارات المتاحة"},
    "common.answer.problem.int_type": {"en": "must be a whole number", "ar": "يجب أن يكون عددًا صحيحًا"},
    "common.answer.problem.float_type": {"en": "must be a number", "ar": "يجب أن يكون رقمًا"},
    "common.answer.problem.bool_type": {"en": "must be on or off", "ar": "يجب أن يكون تشغيلًا أو إيقافًا"},
    "common.answer.problem.string_type": {"en": "must be text", "ar": "يجب أن يكون نصًا"},
    "common.answer.problem.list_type": {"en": "must be a list", "ar": "يجب أن يكون قائمة"},
    "common.answer.problem.dict_type": {"en": "is not in the expected form", "ar": "ليس بالشكل المتوقع"},
    "common.answer.problem.extra_forbidden": {"en": "is not accepted here", "ar": "غير مقبول هنا"},
    "common.answer.problem.greater_than_equal": {"en": "must be at least {ge}", "ar": "يجب ألا يقل عن {ge}"},
    "common.answer.problem.greater_than": {"en": "must be more than {gt}", "ar": "يجب أن يزيد على {gt}"},
    "common.answer.problem.less_than_equal": {"en": "must be at most {le}", "ar": "يجب ألا يزيد على {le}"},
    "common.answer.problem.less_than": {"en": "must be less than {lt}", "ar": "يجب أن يقل عن {lt}"},
    "common.answer.problem.invalid": {"en": "is not accepted", "ar": "غير مقبول"},
    # A field's name in a refused request, by its path (the answer's loc
    # without "body" and list positions). The X settings form's fields.
    "common.answer.field.job_review": {"en": "Job permissions", "ar": "صلاحيات المهام"},
    "common.answer.field.job_review.active": {"en": "Active reply job", "ar": "مهمة الردّ النشطة"},
    "common.answer.field.job_review.limits": {"en": "Maximum reply permission", "ar": "الحد الأقصى لصلاحية الردّ"},
    "common.answer.field.editorial_review": {"en": "Approved notes", "ar": "ملاحظات معتمدة"},
    "common.answer.field.editorial_review.notes": {"en": "Approved note", "ar": "ملاحظة معتمدة"},
    "common.answer.field.editorial_review.notes.kind": {"en": "Type", "ar": "النوع"},
    "common.answer.field.editorial_review.notes.title": {"en": "Title", "ar": "العنوان"},
    "common.answer.field.editorial_review.notes.text": {"en": "Public text", "ar": "النص العام"},
    "common.answer.field.editorial_review.notes.day": {"en": "Publication date", "ar": "تاريخ النشر"},
    "common.answer.field.editorial_review.notes.through": {"en": "Valid through", "ar": "آخر يوم للصلاحية"},
    "common.answer.field.subjects": {"en": "Subject", "ar": "الموضوع"},
    "common.answer.field.subjects.evidence_max_age_days": {"en": "Maximum evidence age (days)", "ar": "أقصى عمر للأدلة (بالأيام)"},
    "common.answer.field.expected_revision": {"en": "Settings version", "ar": "إصدار الإعدادات"},
    # The header's space switcher (space_scope.js, Spaces S1-06).
    "spaces.switcher": {"en": "Space", "ar": "المساحة"},
    "spaces.personal": {"en": "My Space", "ar": "مساحتي"},
    # The space's kind and "New private chat" in the header (Spaces S2-12).
    "spaces.kind_personal": {"en": "Personal", "ar": "شخصية"},
    "spaces.kind_shared": {"en": "Shared", "ar": "مشتركة"},
    "spaces.kind_project": {"en": "Shared, with a project", "ar": "مشتركة، بمشروع"},
    "spaces.new_private_chat": {"en": "New private chat", "ar": "محادثة خاصة جديدة"},
    "spaces.new_private_chat_title": {
        "en": "A new chat in your own space: only you see it.",
        "ar": "محادثة جديدة في مساحتك الخاصة: لا يراها غيرك.",
    },
    # A page navigation the tenant middleware refuses is a page in the
    # reader's language, never the API's JSON (refusal_page.py, 2026-12-05).
    "spaces.refused.not_member_title": {"en": "Not your space", "ar": "ليست مساحتك"},
    "spaces.refused.not_member_body": {
        "en": "You are not a member of that space. Your own space is one click away.",
        "ar": "لست عضوًا في تلك المساحة. مساحتك الخاصة على بُعد نقرة.",
    },
    "spaces.refused.space_required_body": {
        "en": "This page must say which of your spaces it is for. Open it from your own space.",
        "ar": "يجب أن تحدد هذه الصفحة أيّ مساحاتك تخصّ. افتحها من مساحتك الخاصة.",
    },
    "spaces.refused.no_account_title": {"en": "No account here", "ar": "لا حساب هنا"},
    "spaces.refused.no_account_body": {
        "en": "This sign-in is not an account of this Kazma. Ask its admin for one, then sign in with it.",
        "ar": "تسجيل الدخول هذا ليس حسابًا في كاظمه هذه. اطلب حسابًا من مسؤولها، ثم سجّل الدخول به.",
    },
    "spaces.refused.no_space_title": {"en": "No space yet", "ar": "لا مساحة بعد"},
    "spaces.refused.no_space_body": {
        "en": "This account is in no space yet. Ask the admin to add you to one.",
        "ar": "هذا الحساب ليس في أي مساحة بعد. اطلب من المسؤول إضافتك إلى مساحة.",
    },
    "spaces.refused.unavailable_title": {"en": "Accounts cannot be read", "ar": "تتعذّر قراءة الحسابات"},
    "spaces.refused.unavailable_body": {
        "en": "Accounts cannot be read right now, so this page cannot be opened. Try again in a moment.",
        "ar": "تتعذّر قراءة الحسابات الآن، لذا لا يمكن فتح هذه الصفحة. حاول مرة أخرى بعد قليل.",
    },
    "spaces.refused.host_only_title": {"en": "Not available in this space", "ar": "غير متاح في هذه المساحة"},
    "spaces.refused.host_only_body": {
        "en": "This page needs Development, which you do not have in this space.",
        "ar": "تحتاج هذه الصفحة إلى التطوير، وهو غير متاح لك في هذه المساحة.",
    },
    "spaces.refused.go_own_space": {"en": "Go to my space", "ar": "الذهاب إلى مساحتي"},
    "spaces.refused.sign_in_again": {"en": "Sign in with another account", "ar": "تسجيل الدخول بحساب آخر"},
    "spaces.refused.try_again": {"en": "Try again", "ar": "حاول مرة أخرى"},
    "spaces.refused.back_to_chat": {"en": "Back to chat", "ar": "العودة إلى المحادثة"},
    # A page the person's role may not open (auth._role_refusal, 2026-12-05).
    "refused.role_title": {"en": "Not available to you", "ar": "غير متاح لك"},
    "refused.role_body": {
        "en": "This page is for the admin of this Kazma. Ask them if you need something here.",
        "ar": "هذه الصفحة لمسؤول كاظمه هذه. اسأله إن احتجت شيئًا منها.",
    },
    # A page an operator may open, refused to a viewer (L4): it is not "the
    # admin's".
    "refused.role_body_operator": {
        "en": "Your sign-in can only view on this Kazma, and this page is for people who work in it. "
              "Ask the admin if you need it.",
        "ar": "تسجيل دخولك على كاظمه هذه للاطلاع فقط، وهذه الصفحة لمن يعمل فيها. اسأل المسؤول إن احتجتها.",
    },
    # OAuth sign-ins (GitHub, Google, Microsoft): auth-guard.js kazmaSignInProblem
    # and kazmaSignInFailed word what the start and the callback answer.
    "oauth.sign_in_from": {
        "en": "Open Kazma at {origin} to sign in: the provider sends you back there.",
        "ar": "افتح كاظمه على {origin} لتسجيل الدخول: المزوّد يعيدك إلى هناك.",
    },
    "oauth.failed.other_browser": {
        "en": "The sign-in was started in another browser. Start it again here.",
        "ar": "بدأ تسجيل الدخول في متصفح آخر. ابدأه من جديد هنا.",
    },
    "oauth.failed.unknown": {
        "en": "This sign-in was already used or never started. Start it again.",
        "ar": "تسجيل الدخول هذا استُخدم من قبل أو لم يبدأ. ابدأه من جديد.",
    },
    "oauth.failed.expired": {
        "en": "The sign-in took longer than ten minutes. Start it again.",
        "ar": "استغرق تسجيل الدخول أكثر من عشر دقائق. ابدأه من جديد.",
    },
    "oauth.failed.other_provider": {
        "en": "The sign-in came back to the wrong place. Start it again.",
        "ar": "عاد تسجيل الدخول إلى المكان الخطأ. ابدأه من جديد.",
    },
    "oauth.failed.no_space": {
        "en": "The sign-in belongs to no space you are in. Start it again from your space.",
        "ar": "تسجيل الدخول لا ينتمي إلى مساحة أنت فيها. ابدأه من جديد من مساحتك.",
    },
    "oauth.failed.identity_unavailable": {
        "en": "Kazma could not check your space just now, so nothing was kept. Start the sign-in again in a moment.",
        "ar": "لم تتمكن كاظمه من التحقق من مساحتك الآن، فلم يُحفظ شيء. ابدأ تسجيل الدخول من جديد بعد قليل.",
    },
    "oauth.failed.denied": {
        "en": "The sign-in was cancelled at the provider.",
        "ar": "أُلغي تسجيل الدخول لدى المزوّد.",
    },
    "oauth.failed.no_code": {
        "en": "The provider sent no sign-in code back. Start it again.",
        "ar": "لم يُرسل المزوّد رمز تسجيل الدخول. ابدأه من جديد.",
    },
    "oauth.failed.exchange_failed": {
        "en": "The provider refused to finish the sign-in. Start it again.",
        "ar": "رفض المزوّد إكمال تسجيل الدخول. ابدأه من جديد.",
    },
    "chat.slash.page_action": {"en": "Manage on its page", "ar": "الإدارة من صفحة الميزة"},
    "chat.slash.admin_options": {"en": "Some options require an administrator", "ar": "بعض الخيارات تتطلب صلاحية مسؤول"},
    "skill.desc.x-publisher": {"en": "Manage X accounts, reviewed drafts, publishing and scheduled posts.", "ar": "إدارة حسابات X والمسودات المعتمدة والنشر والمنشورات المجدولة."},
    "ide.dlg.leave_title": {"en": "Unsaved files", "ar": "ملفات غير محفوظة"},
    "ide.dlg.leave_message": {"en": "Leaving this page will discard your unsaved file edits.", "ar": "مغادرة هذه الصفحة ستتجاهل تعديلات الملفات غير المحفوظة."},
    "ide.dlg.leave_confirm": {"en": "Discard edits and leave", "ar": "تجاهل التعديلات والمغادرة"},
    "ide.parent_directory": {"en": "Open parent directory", "ar": "فتح المجلد الأعلى"},
    "skills.toggle_named": {"en": "Enable skill {name}", "ar": "تفعيل المهارة {name}"},
    "skill.desc.document-platform": {"en": "Manage durable document jobs, extraction, search and document generation.", "ar": "إدارة مهام المستندات الدائمة واستخراج المحتوى والبحث وإنشاء المستندات."},
    "skill.desc.document-processor": {"en": "Read and extract content from PDFs, office documents and images.", "ar": "قراءة المحتوى واستخراجه من ملفات PDF والمستندات المكتبية والصور."},
    "auth.relogin_hint": {
        "ar": "انتهت جلستك — سيتم توجيهك إلى صفحة تسجيل الدخول.",
        "en": "Your session expired — you'll be redirected to the login page.",
    },
    "auth.session_expired": {
        "ar": "انتهت جلستك. يرجى تسجيل الدخول مرة أخرى للمتابعة.",
        "en": "Your session has expired. Please sign in again to continue.",
    },
    "auth.session_expired_title": {
        "ar": "انتهت الجلسة",
        "en": "Session expired",
    },
    "common.actions": {
        "ar": "إجراءات",
        "en": "Actions",
    },
    "common.close": {
        "ar": "إغلاق",
        "en": "Close",
    },
    "common.confirm": {
        "ar": "تأكيد",
        "en": "Confirm",
    },
    "common.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "common.disable": {
        "ar": "تعطيل",
        "en": "Disable",
    },
    "common.disabled": {
        "ar": "معطّل",
        "en": "Disabled",
    },
    "common.edit": {
        "ar": "تعديل",
        "en": "Edit",
    },
    "common.enable": {
        "ar": "تفعيل",
        "en": "Enable",
    },
    "common.enabled": {
        "ar": "مفعّل",
        "en": "Enabled",
    },
    "common.error": {
        "ar": "خطأ",
        "en": "Error",
    },
    "common.loading": {
        "ar": "جاري التحميل…",
        "en": "Loading…",
    },
    "common.name": {
        "ar": "الاسم",
        "en": "Name",
    },
    "common.no": {
        "ar": "لا",
        "en": "No",
    },
    "common.search": {
        "ar": "بحث",
        "en": "Search",
    },
    "common.type": {
        "ar": "النوع",
        "en": "Type",
    },
    "common.update_available": {
        "ar": "تم تحديث كاظمه. حدّث الصفحة لتحميل الإصدار الجديد.",
        "en": "Kazma was updated. Refresh to load the new version.",
    },
    "common.yes": {
        "ar": "نعم",
        "en": "Yes",
    },
    "header.dashboard": {
        "ar": "لوحة التحكم",
        "en": "Dashboard",
    },
    "header.health_status": {
        "ar": "حالة النظام",
        "en": "Health Status",
    },
    "header.home": {
        "ar": "الرئيسية",
        "en": "Home",
    },
    "header.logout": {
        "ar": "تسجيل الخروج",
        "en": "Logout",
    },
    "header.new_chat": {
        "ar": "محادثة جديدة",
        "en": "New Chat",
    },
    "header.settings": {
        "ar": "الإعدادات",
        "en": "Settings",
    },
    "ide.chat": {
        "ar": "محادثة",
        "en": "Chat",
    },
    "ide.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "ide.patch_mismatch": {
        "en": "The patch does not match the file. Check the line numbers and surrounding text.",
        "ar": "لا يتطابق التعديل مع الملف. تحقّق من أرقام الأسطر والنص المحيط بها.",
    },
    "ide.diff": {
        "ar": "الفروقات",
        "en": "Diff",
    },
    "ide.files": {
        "ar": "الملفات",
        "en": "Files",
    },
    "ide.git_diff": {
        "ar": "فروقات Git",
        "en": "Git diff",
    },
    "ide.new": {
        "ar": "جديد",
        "en": "New",
    },
    "ide.no_file": {
        "ar": "لا يوجد ملف مفتوح",
        "en": "no file open",
    },
    "ide.run": {
        "ar": "تشغيل",
        "en": "Run",
    },
    "ide.save": {
        "ar": "حفظ",
        "en": "Save",
    },
    "ide.send_to_swarm": {
        "ar": "إرسال للسرب",
        "en": "Send to swarm",
    },
    "ide.skill": {
        "ar": "مهارة",
        "en": "Skill",
    },
    "ide.status": {
        "ar": "الحالة",
        "en": "Status",
    },
    "ide.title": {
        "ar": "بيئة التطوير المتكاملة",
        "en": "IDE",
    },
    "ide.unsaved": {
        "ar": "غير محفوظ",
        "en": "unsaved",
    },
    "ide.review_title": {
        "ar": "مراجعة التعديلات",
        "en": "Review patches",
    },
    "ide.review_accept": {
        "ar": "قبول الكل",
        "en": "Accept all",
    },
    "ide.review_reject": {
        "ar": "رفض واستعادة",
        "en": "Reject and restore",
    },
    "ide.review_reject_file": {
        "ar": "رفض هذا الملف",
        "en": "Reject this file",
    },
    "ide.review_reject_hunk": {
        "ar": "رفض هذا الجزء",
        "en": "Reject hunk",
    },
    # The checkpoint review leaves out a held path that names one of Kazma's
    # own files now (FileCheckpointStore.review).
    "ide.review_not_shown": {
        "ar": "بعض الملفات التي تحفظها نقطة الاستعادة هذه صارت من ملفات كاظمه الخاصة، فلا تُعرض هنا.",
        "en": "Some files this checkpoint holds are Kazma's own files now, so they are not shown here.",
    },
    # Git with no approval card (the IDE's git, /ide git, the agent's git
    # read tools): ide.git_policy's card-less forms, run by
    # safety.git_kazma_files. A read outside them goes to the card.
    "ide.git_needs_approval": {
        "ar": "أمر Git هذا ليس من القراءات التي تشغّلها كاظمه دون موافقة، فهو يذهب إلى بطاقة الموافقة التي تعرض الأمر كما هو.",
        "en": "This git command is not a read Kazma runs without an approval, so it goes to the approval card, which shows the exact command.",
    },
    # A card-less read that fails: git's own error text stays in Kazma's
    # log (it can quote what a file holds), the reader gets these.
    # A save, patch or delete in Kazma's own install (safety/install_edits).
    "ide.install_change_refused": {
        "ar": "{path} جزء من تثبيت كاظمه نفسها، فلا يغيّره المحرر. أجرِ التغيير في نسخة المطوّر الخاصة من المستودع ثم انشره. لم يتغيّر شيء.",
        "en": "{path} is part of Kazma's own install, so the editor does not change it. Make the change in the developer's own checkout, then deploy it. Nothing was changed.",
    },
    "ide.install_change_chat_only": {
        "ar": "{path} جزء من تثبيت كاظمه نفسها. لا تُقبل تغييراته إلا ببطاقة خاصة في المحادثة، فلا يغيّره المحرر. اطلب التغيير في محادثة. لم يتغيّر شيء.",
        "en": "{path} is part of Kazma's own install. Changes to it are approved only on their own card in a chat, so the editor does not change it. Ask for the change in a chat. Nothing was changed.",
    },
    "ide.git_read_failed": {
        "ar": "لم يُكمل Git هذه القراءة (رمز الخروج {code}). التفاصيل في سجل كاظمه.",
        "en": "Git could not complete this read (exit code {code}). The details are in Kazma's log.",
    },
    # A diff asked with --exit-code or --quiet that exits 1: an answer.
    "ide.git_read_differences": {
        "ar": "وجد Git فروقات (رمز الخروج 1).",
        "en": "Git found differences (exit code 1).",
    },
    "ide.git_read_timed_out": {
        "ar": "استغرقت قراءة Git وقتًا أطول من المسموح فتوقفت.",
        "en": "This git read took longer than allowed and was stopped.",
    },
    "ide.git_read_not_found": {
        "ar": "تعذّر تشغيل Git من مسار الأدوات الموثوق.",
        "en": "Git could not be started from the trusted tool path.",
    },
    "ide.git_read_needs_newer_git": {
        "ar": "قراءات Git دون موافقة تحتاج إصدارًا أحدث من Git يدعم ‎--no-lazy-fetch. حدّث Git، أو شغّل الأمر عبر بطاقة الموافقة.",
        "en": "Git reads without an approval need a Git that supports --no-lazy-fetch: upgrade Git, or run the command through the approval card.",
    },
    # The sections of Kazma's own files a card-less git read left out.
    "ide.git_items_not_shown.zero": {
        "ar": "(لم يُترك شيء من ملفات كاظمه الخاصة.)",
        "en": "(No items of Kazma's own files left out.)",
    },
    "ide.git_items_not_shown.one": {
        "ar": "(عنصر واحد لم يُعرض: من ملفات كاظمه الخاصة.)",
        "en": "({n} item not shown: one of Kazma's own files.)",
    },
    "ide.git_items_not_shown.two": {
        "ar": "(عنصران لم يُعرضا: من ملفات كاظمه الخاصة.)",
        "en": "({n} items not shown: Kazma's own files.)",
    },
    "ide.git_items_not_shown.few": {
        "ar": "({n} عناصر لم تُعرض: من ملفات كاظمه الخاصة.)",
        "en": "({n} items not shown: Kazma's own files.)",
    },
    "ide.git_items_not_shown.many": {
        "ar": "({n} عنصرًا لم يُعرض: من ملفات كاظمه الخاصة.)",
        "en": "({n} items not shown: Kazma's own files.)",
    },
    "ide.git_items_not_shown.other": {
        "ar": "({n} عنصر لم يُعرض: من ملفات كاظمه الخاصة.)",
        "en": "({n} items not shown: Kazma's own files.)",
    },
    "ide.undo_patch": {
        "ar": "تراجع عن الرقعة",
        "en": "Undo patch",
    },
    "lang.toggle_to_arabic": {
        "ar": "ع",
        "en": "ع",
    },
    "lang.toggle_to_english": {
        "ar": "EN",
        "en": "EN",
    },
    "load_failed": {
        "ar": "فشل التحميل",
        "en": "Failed to load",
    },
    "login.blurb": {
        "ar": "سجّل الدخول بمستخدم المنصة أو سر الخادم أو مزود الهوية المؤسسي.",
        "en": "Sign in with a platform user, the server secret, or your organization IdP.",
    },
    "login.or": {
        "ar": "أو",
        "en": "or",
    },
    "login.password": {
        "ar": "كلمة المرور",
        "en": "Password",
    },
    "login.server_secret": {
        "ar": "سر الخادم",
        "en": "Server secret",
    },
    "login.sign_in": {
        "ar": "تسجيل الدخول",
        "en": "Sign in",
    },
    "login.sso": {
        "ar": "المتابعة عبر SSO (OIDC)",
        "en": "Continue with SSO (OIDC)",
    },
    "login.tab_secret": {
        "ar": "سر",
        "en": "Secret",
    },
    "login.tab_user": {
        "ar": "مستخدم",
        "en": "User",
    },
    "login.username": {
        "ar": "اسم المستخدم",
        "en": "Username",
    },
    "login.with_secret": {
        "ar": "الدخول بالسر",
        "en": "Sign in with secret",
    },
    "mcp.add_btn": {
        "ar": "إضافة خادم",
        "en": "Add Server",
    },
    "mcp.add_server": {
        "ar": "إضافة خادم",
        "en": "Add Server",
    },
    "mcp.cancel": {
        "ar": "إلغاء",
        "en": "Cancel",
    },
    "mcp.command_label": {
        "ar": "الأمر:",
        "en": "Command:",
    },
    "mcp.empty": {
        "ar": "لا توجد خوادم MCP مهيأة. انقر إضافة خادم للبدء.",
        "en": "No MCP servers configured. Click \"Add Server\" to get started.",
    },
    "mcp.field_auth_token": {
        "ar": "رمز المصادقة (Bearer)",
        "en": "Auth Token (Bearer)",
    },
    "mcp.field_command": {
        "ar": "الأمر (مفصول بمسافات)",
        "en": "Command (space-separated)",
    },
    "mcp.field_env": {
        "ar": "متغيرات البيئة",
        "en": "Environment variables",
    },
    "mcp.field_name": {
        "ar": "اسم الخادم",
        "en": "Server Name",
    },
    "mcp.field_sse_url": {
        "ar": "عنوان SSE",
        "en": "SSE URL",
    },
    "mcp.field_transport": {
        "ar": "النقل",
        "en": "Transport",
    },
    "mcp.field_trust": {
        "ar": "مستوى الثقة",
        "en": "Trust Level",
    },
    "mcp.field_url": {
        "ar": "العنوان",
        "en": "URL",
    },
    "mcp.field_working_dir": {
        "ar": "مجلد العمل (اختياري)",
        "en": "Working Directory (optional)",
    },
    "mcp.hide_tools": {
        "ar": "إخفاء الأدوات",
        "en": "Hide Tools",
    },
    "mcp.modal_title": {
        "ar": "إضافة خادم MCP",
        "en": "Add MCP Server",
    },
    "mcp.no_tools": {
        "ar": "لا توجد أدوات محمّلة. شغّل الخادم لرؤية الأدوات.",
        "en": "No tools loaded. Start the server to see tools.",
    },
    "mcp.oauth_login": {
        "ar": "تسجيل الدخول",
        "en": "Login",
    },
    "mcp.preset_label": {
        "ar": "إضافة سريعة (قالب)",
        "en": "Quick add (preset)",
    },
    "mcp.preset_none": {
        "ar": "— مخصص —",
        "en": "— Custom —",
    },
    "mcp.show_tools": {
        "ar": "إظهار الأدوات",
        "en": "Show Tools",
    },
    "mcp.start": {
        "ar": "تشغيل",
        "en": "Start",
    },
    "mcp.stop": {
        "ar": "إيقاف",
        "en": "Stop",
    },
    "mcp.test": {
        "ar": "اختبار",
        "en": "Test",
    },
    "mcp.title": {
        "ar": "خوادم MCP",
        "en": "MCP Servers",
    },
    "mcp.tool_count.zero": {
        "ar": "لا أدوات",
        "en": "0 tools",
    },
    "mcp.tool_count.one": {
        "ar": "أداة واحدة",
        "en": "1 tool",
    },
    "mcp.tool_count.two": {
        "ar": "أداتان",
        "en": "2 tools",
    },
    "mcp.tool_count.few": {
        "ar": "{n} أدوات",
        "en": "{n} tools",
    },
    "mcp.tool_count.many": {
        "ar": "{n} أداة",
        "en": "{n} tools",
    },
    "mcp.tool_count.other": {
        "ar": "{n} أداة",
        "en": "{n} tools",
    },
    "mcp.transport_sse": {
        "ar": "SSE (HTTP)",
        "en": "SSE (HTTP)",
    },
    "mcp.transport_stdio": {
        "ar": "stdio (عملية محلية)",
        "en": "stdio (local process)",
    },
    "mcp.transport_streamable_http": {
        "ar": "HTTP قابل للتدفق",
        "en": "Streamable HTTP",
    },
    "mcp.trust_approval": {
        "ar": "يتطلب موافقة (HITL للأدوات الخطرة)",
        "en": "Approval Required (HITL for danger tools)",
    },
    "mcp.trust_trusted": {
        "ar": "موثوق (بدون HITL)",
        "en": "Trusted (no HITL)",
    },
    "mcp.url_label": {
        "ar": "العنوان:",
        "en": "URL:",
    },
    "nav.activity": {
        "ar": "النشاط",
        "en": "Activity",
    },
    "nav.agents": {
        "ar": "الوكلاء",
        "en": "Agents",
    },
    "nav.capabilities": {
        "ar": "القدرات",
        "en": "Capabilities",
    },
    "nav.chat": {
        "ar": "المحادثة",
        "en": "Chat",
    },
    "nav.configuration": {
        "ar": "الإعدادات",
        "en": "Settings",
    },
    "nav.dashboard": {
        "ar": "لوحة التحكم",
        "en": "Dashboard",
    },
    "nav.documents": {
        "ar": "المستندات",
        "en": "Documents",
    },
    "nav.ide": {
        "ar": "بيئة التطوير المتكاملة",
        "en": "IDE",
    },
    "nav.knowledge": {
        "ar": "المكتبة المعرفية",
        "en": "Knowledge",
    },
    "nav.mcp": {
        "ar": "خوادم MCP",
        "en": "MCP Servers",
    },
    "nav.memory": {
        "ar": "الذاكرة",
        "en": "Memory",
    },
    "common.mic_live": {"en": "Microphone live", "ar": "الميكروفون يعمل الآن"},
    "common.memory_unknown": {"en": "Unknown", "ar": "غير معروف"},
    "common.memory_unavailable": {
        "en": "Could not confirm whether Kazma will remember this chat.",
        "ar": "تعذّر التأكد مما إذا كانت كاظمه ستتذكّر هذه المحادثة.",
    },
    "common.add_files_voice": {"en": "Add files or use voice", "ar": "إضافة ملفات أو استخدام الصوت"},
    "common.message_kazma": {"en": "Message Kazma…", "ar": "راسل كاظمه…"},
    "common.saving": {"en": "Saving…", "ar": "جارٍ الحفظ…"},
    "common.unavailable": {"en": "Unavailable", "ar": "غير متاح"},
    "nav.agent_details": {"en": "Agent details", "ar": "تفاصيل الوكيل"},
    "nav.find_page": {"en": "Find a page", "ar": "ابحث عن صفحة"},
    "nav.no_pages": {"en": "No matching pages", "ar": "لا توجد صفحات مطابقة"},
    "nav.pages": {"en": "Pages", "ar": "الصفحات"},
    "nav.chats": {"en": "Chats", "ar": "المحادثات"},
    "nav.sessions": {"en": "Sessions", "ar": "الجلسات"},
    "nav.more": {
        "ar": "المزيد",
        "en": "More",
    },
    # Sidebar section headings. "Work", "Activity", "Capabilities" and
    # "Settings" already existed here, unused — the nav had been collapsed to
    # four links plus a "More" disclosure, so the categories were written and
    # never shown. These two complete the set.
    "nav.section_knowledge": {
        "ar": "المعرفة والذاكرة",
        "en": "Knowledge & memory",
    },
    "nav.section_automation": {
        "ar": "الوكلاء والأدوات",
        "en": "Agents & tools",
    },
    "nav.primary": {
        "ar": "العمل",
        "en": "Work",
    },
    "nav.replay": {
        "ar": "سجل التفرعات واللقطات",
        "en": "Time Travel",
    },
    "nav.council": {
        "ar": "مجلس النماذج",
        "en": "Council",
    },
    "nav.research": {
        "ar": "الأبحاث",
        "en": "Research",
    },
    "nav.scheduled": {
        "ar": "المهام المجدولة",
        "en": "Scheduled",
    },
    "nav.settings": {
        "ar": "الإعدادات",
        "en": "Settings",
    },
    "nav.build_word": {
        "ar": "البناء",
        "en": "build",
    },
    "nav.up_since": {
        "ar": "يعمل منذ {when}",
        "en": "up since {when}",
    },
    "nav.build_hint": {
        "ar": "الإصدار والبناء الذي يعمل الآن ووقت بدء الخادم: هل التقطت إعادة التشغيل آخر تحديث؟",
        "en": "The release and build running now, and when the server started: did the restart pick up the latest update?",
    },
    "nav.skills": {
        "ar": "المهارات",
        "en": "Skills",
    },
    "nav.swarm": {
        "ar": "منظومة الوكلاء المنسقة",
        "en": "Swarm",
    },
    "nav.tools": {
        "ar": "الأدوات",
        "en": "Tools",
    },
    "nav.x_studio": {
        "ar": "وكيل إكس",
        "en": "X Agent",
    },
    "nav.workspace": {
        "ar": "مساحة العمل",
        "en": "Workspace",
    },
    # The side menu each person arranges (kazma_ui/nav_menu.py, Edit mode in
    # components/sidebar.html).
    "nav.arrange": {
        "ar": "ترتيب القائمة",
        "en": "Arrange menu",
    },
    "nav.arrange_hint": {
        "ar": "اسحب العناصر، أو استخدم الأزرار: للأعلى وللأسفل، والمجموعة، والإخفاء. الإعدادات تبقى ظاهرة دائمًا.",
        "en": "Drag items, or use the buttons: up and down, the group, hide. Settings always stays shown.",
    },
    "nav.arrange_save": {
        "ar": "حفظ القائمة",
        "en": "Save menu",
    },
    "nav.arrange_cancel": {
        "ar": "إلغاء",
        "en": "Cancel",
    },
    "nav.arrange_reset": {
        "ar": "استعادة القائمة الافتراضية",
        "en": "Reset to default",
    },
    "nav.group_name": {
        "ar": "اسم المجموعة «{group}»",
        "en": "Name of the group “{group}”",
    },
    "nav.drag_item": {
        "ar": "اسحب «{item}» لنقله",
        "en": "Drag “{item}” to move it",
    },
    "nav.move_up": {
        "ar": "انقل «{item}» إلى الأعلى",
        "en": "Move “{item}” up",
    },
    "nav.move_down": {
        "ar": "انقل «{item}» إلى الأسفل",
        "en": "Move “{item}” down",
    },
    "nav.move_to_group": {
        "ar": "المجموعة التي فيها «{item}»",
        "en": "Group of “{item}”",
    },
    "nav.hide_item": {
        "ar": "إخفاء «{item}»",
        "en": "Hide “{item}”",
    },
    "nav.always_shown": {
        "ar": "«{item}» ظاهر دائمًا: لا يمكن إخفاؤه",
        "en": "“{item}” is always shown: it cannot be hidden",
    },
    "nav.menu_saved": {
        "ar": "حُفظت القائمة",
        "en": "Menu saved",
    },
    "nav.menu_reset": {
        "ar": "عادت القائمة إلى ترتيبها الافتراضي",
        "en": "The menu is back to the default",
    },
    "nav.menu_not_saved": {
        "ar": "لم تُحفظ قائمتك: {error}",
        "en": "Your menu was not saved: {error}",
    },
    "replay.about_browse": {
        "ar": "<strong>تصفّح</strong> الخطوات المحفوظة لمحادثة، دورًا بدور.",
        "en": "<strong>Browse</strong> a conversation's saved steps, turn by turn.",
    },
    "replay.about_compare": {
        "ar": "<strong>مقارنة</strong> خطوتين لرؤية كيف اختلفت الرسائل والتكلفة والنموذج والمسار.",
        "en": "<strong>Compare</strong> two steps to see how messages, cost, model, and routing diverged.",
    },
    "replay.about_desc": {
        "ar": "تلتقط كاظمه لقطة من حالة الوكيل بعد كل تكرار للإشراف. يمكنك من:",
        "en": "Kazma captures a snapshot of the agent's state after every supervisor iteration. This lets you:",
    },
    "replay.about_fork": {
        "ar": "<strong>تفريع</strong> من أي خطوة إلى محادثة جديدة تمامًا، مع بقاء الأصل سليمًا. تعرض المحادثة الجديدة الأسئلة والأجوبة حتى تلك الخطوة.",
        "en": "<strong>Fork</strong> from any step into a brand-new chat, keeping the original intact. The new chat shows the questions and answers up to that step.",
    },
    "replay.about_note": {
        "ar": "تُحفظ الخطوات في <code>snapshots.db</code> في مجلد البيانات وتُقرأ منه مباشرة. تُحفظ خطوة بعد كل تكرار للمشرف (وفي الدور الطويل أول عشرين خطوة، ثم كل عاشرة، والأخيرة)؛ وتحتفظ كل محادثة بأحدث 50، ويحذف التنظيف اليومي الخطوات الأقدم من مدة الاحتفاظ. لا تُنسخ الخطوات احتياطيًا ولا تنتقل مع الترحيل؛ وحذف المحادثة أو نسيانها يحذف خطواتها.",
        "en": "Steps are stored in <code>snapshots.db</code> in the data folder and read straight from it. A step is saved after each supervisor iteration (in a long turn, the first twenty, then every tenth, and the last); each chat keeps its newest 50, and the daily clean-up deletes steps older than the retention period. Steps are not backed up and do not travel in a migration; deleting or forgetting a chat deletes its steps.",
    },
    "replay.about_restore": {
        "ar": "<strong>استعادة</strong> المحادثة إلى أي خطوة: تُسترجع الأدوار اللاحقة من المحادثة ومما تذكّرته كاظمه منها ومن خطواتها المحفوظة، وتتابع الرسالة التالية من تلك الخطوة. تُرفض الاستعادة ما دام دور يجري أو طلب موافقة ينتظر.",
        "en": "<strong>Restore</strong> the chat to any step: the later turns are taken back from the chat, from what Kazma remembered of them, and from its saved steps, and the next message continues from that step. A restore is refused while a turn runs or an approval is waiting.",
    },
    "replay.about_title": {
        "ar": "السفر عبر الزمن",
        "en": "Time Travel Replay",
    },
    "replay.diff_desc": {
        "ar": "قارن خطوتين من نفس المحادثة لرؤية كيف تباعدت.",
        "en": "Compare two steps of the same conversation to see how it diverged.",
    },
    "replay.fork": {
        "ar": "تفريع",
        "en": "Fork",
    },
    "replay.iteration_a": {
        "ar": "الخطوة أ",
        "en": "Step A",
    },
    "replay.iteration_b": {
        "ar": "الخطوة ب",
        "en": "Step B",
    },
    "replay.restore": {
        "ar": "استعادة هنا",
        "en": "Restore here",
    },
    "replay.select_thread": {
        "ar": "— اختر محادثة —",
        "en": "— Select a thread —",
    },
    "replay.tab_about": {
        "ar": "حول",
        "en": "About",
    },
    "replay.tab_diff": {
        "ar": "مقارنة",
        "en": "Compare",
    },
    "replay.tab_timeline": {
        "ar": "الجدول الزمني",
        "en": "Timeline",
    },
    "replay.thread": {
        "ar": "المحادثة",
        "en": "Thread",
    },
    "replay.title": {
        "ar": "السفر عبر الزمن",
        "en": "Time Travel",
    },
    "research_no_archived": {
        "ar": "لا يوجد بحث مؤرشف.",
        "en": "No archived research.",
    },
    "research_no_results": {
        "ar": "لا توجد نتائج بحث بعد.",
        "en": "No research results yet.",
    },
    "search.cancel": {
        "ar": "إلغاء",
        "en": "Cancel",
    },
    "search.loading": {
        "ar": "جارٍ البحث…",
        "en": "Searching…",
    },
    "search.no_results": {
        "ar": "لا توجد نتائج لـ “{query}”",
        "en": "No results for “{query}”",
    },
    "search.pages": {
        "ar": "الصفحات",
        "en": "Pages",
    },
    "search.pinned_hint": {
        "ar": "مثبتة في الأعلى",
        "en": "Pinned to top",
    },
    "search.placeholder": {
        "ar": "ابحث في الجلسات والصفحات…",
        "en": "Search sessions, pages…",
    },
    "search.prompt": {
        "ar": "اكتب للبحث في جلساتك وصفحاتك",
        "en": "Type to search your sessions and pages",
    },
    "search.sessions": {
        "ar": "الجلسات",
        "en": "Sessions",
    },
    "skill.desc.advanced-web-crawler": {
        "ar": "جلب صفحة ويب + بحث + تحليل مستندات محلية.",
        "en": "Single-page web fetch + search + local document parse.",
    },
    "skill.desc.arabic-bilingual-nlp": {
        "ar": "معالجة ثنائية اللغة، ترجمة، تواريخ هجرية، وتشكيل عربي.",
        "en": "Bilingual processing, translation, Hijri dates, and Arabic diacritics.",
    },
    "skill.desc.browser-automation": {
        "ar": "أتمتة متصفح بلا واجهة عبر Playwright.",
        "en": "Headless browser automation via Playwright.",
    },
    "skill.desc.calendar": {
        "ar": "قراءة وإدارة أحداث التقويم (Google / Microsoft).",
        "en": "Read and manage calendar events (Google / Microsoft).",
    },
    "skill.desc.chat-platform-dispatcher": {
        "ar": "إشعارات متعددة القنوات وبطاقات موافقة HITL.",
        "en": "Multi-channel notifications and HITL action cards.",
    },
    "skill.desc.code-analyzer-linter": {
        "ar": "تحليل ثابت وفحص وتنسيق وتشغيل pytest.",
        "en": "Static analysis, linting, formatting, and pytest.",
    },
    "skill.desc.code-review": {
        "ar": "مراجعة ملف أو فرق وإرجاع النتائج (للقراءة فقط).",
        "en": "Review a file or diff and return findings (read-only).",
    },
    "skill.desc.database-client": {
        "ar": "استخراج المخطط واستعلامات قاعدة بيانات للقراءة فقط.",
        "en": "Schema extraction and read-only database queries.",
    },
    "skill.desc.document-generator": {
        "ar": "توليد مستندات PDF وDOCX وXLSX وMarkdown.",
        "en": "Generate PDF, DOCX, XLSX, and Markdown documents.",
    },
    "skill.desc.email-manager": {
        "ar": "تكامل بريد كامل: سرد، جلب، إرسال، حذف، تحليل.",
        "en": "Full email integration: list, get, send, delete, analyze.",
    },
    "skill.desc.environment-bootstrapper": {
        "ar": "تشخيص البيئة ومثبتات الحزم.",
        "en": "Environment diagnostics and package installers.",
    },
    "skill.desc.fix-lint": {
        "ar": "تشغيل فاحص المشروع وإصلاح المشاكل المبلّغ عنها.",
        "en": "Run the project linter and fix reported issues.",
    },
    "skill.desc.git-github-manager": {
        "ar": "إدارة مستودعات git وواجهات GitHub.",
        "en": "Manage local git repositories and GitHub APIs.",
    },
    "skill.desc.refactor-file": {
        "ar": "إعادة هيكلة ملف مصدر للوضوح ثم اختبار/فحص.",
        "en": "Refactor a source file for readability, then test/lint.",
    },
    "skill.desc.secret-vault": {
        "ar": "خزنة مشفّرة لمفاتيح API وبيانات الاعتماد.",
        "en": "Encrypted vault for API keys and credentials.",
    },
    "skill.desc.system-health-monitor": {
        "ar": "موارد المضيف والعمليات وتدفق السجلات.",
        "en": "Host resources, processes, and log streaming.",
    },
    "skill.desc.task-scheduler-cron": {
        "ar": "جدولة مهام خلفية متكررة ولمرة واحدة.",
        "en": "Schedule recurring and one-shot background tasks.",
    },
    "skill.desc.visual-interpreter-generator": {
        "ar": "تحليل لقطات الشاشة وتوليد نماذج واجهة.",
        "en": "Screenshot analysis and UI mockup generation.",
    },
    "skill.desc.write-tests": {
        "ar": "توليد وتشغيل اختبارات وحدة لملف مصدر.",
        "en": "Generate and run unit tests for a source file.",
    },
    "skills.empty_installed": {
        "ar": "لا توجد مهارات مثبتة. تصفح المركز للعثور على مهارات.",
        "en": "No skills installed yet. Browse the Hub to find skills.",
    },
    "skills.install": {
        "ar": "تثبيت",
        "en": "Install",
    },
    "skills.install_heading": {
        "ar": "تثبيت من agentskills.io / GitHub",
        "en": "Install from agentskills.io / GitHub",
    },
    "skills.install_hint": {
        "ar": "الصق owner/repo أو رابط GitHub (مثل shadcn/improve). يستخدم صيغة Agent Skills المفتوحة — بدون Node/npm.",
        "en": "Paste owner/repo or a GitHub URL (e.g. shadcn/improve). Uses the open Agent Skills format — no Node/npm required.",
    },
    "skills.install_ph": {
        "ar": "shadcn/improve أو https://github.com/shadcn/improve",
        "en": "shadcn/improve or https://github.com/shadcn/improve",
    },
    "skills.install_skill": {
        "ar": "تثبيت مهارة",
        "en": "Install Skill",
    },
    "skills.installing": {
        "ar": "جاري التثبيت…",
        "en": "Installing…",
    },
    "skills.marketplace_empty": {
        "ar": "لا توجد مهارات مطابقة. جرّب كلمات أعم.",
        "en": "No matching skills found. Try broader terms.",
    },
    "skills.marketplace_heading": {
        "ar": "سوق المهارات المفتوح",
        "en": "Open Agent Skills Marketplace",
    },
    "skills.marketplace_hint": {
        "ar": "ابحث في المنظومة العامة (GitHub topic:agent-skills) وثبّت بنقرة واحدة. راجع ملف SKILL.md قبل التثبيت.",
        "en": "Search the public ecosystem (GitHub topic:agent-skills) and install in one click. Review a repo's SKILL.md before installing.",
    },
    "skills.marketplace_ph": {
        "ar": "ابحث عن مهارات (مثل react، تصميم، اختبار)…",
        "en": "Search skills (e.g. react, design, testing)…",
    },
    "skills.search_ph": {
        "ar": "بحث في المهارات...",
        "en": "Search skills...",
    },
    "skills.tab_hub": {
        "ar": "تصفح المركز",
        "en": "Hub Browse",
    },
    "skills.tab_installed": {
        "ar": "المثبتة",
        "en": "Installed",
    },
    "skills.tab_marketplace": {
        "ar": "السوق",
        "en": "Marketplace",
    },
    "skills.tab_validate": {
        "ar": "تحقق",
        "en": "Validate",
    },
    "skills.title": {
        "ar": "المهارات",
        "en": "Skills",
    },
    "skills.uninstall": {
        "ar": "إزالة",
        "en": "Uninstall",
    },
    "skills.builtin": {
        "ar": "مدمج في كاظمه — أوقفه بالمفتاح",
        "en": "Built in — switch it off instead",
    },
    "skills.validate_refused.no_skill": {
        "ar": "اكتب اسم مهارة أو مسار مجلدها.",
        "en": "Type a skill's name or its folder.",
    },
    "skills.validate_refused.not_found": {
        "ar": "لا توجد مهارة بهذا الاسم، ولا مجلد مهارة بهذا المسار في مجلدات المهارات.",
        "en": "No skill by that name, and no skill folder at that path in the skill folders.",
    },
    "skills.validate_refused.outside_skill_folders": {
        "ar": "هذا المجلد خارج مجلدات المهارات التي تقرأها كاظمه.",
        "en": "That folder is outside the skill folders Kazma reads.",
    },
    "skills.validate_refused.failed": {
        "ar": "تعذّر إجراء الفحص.",
        "en": "The check could not run.",
    },
    "skills.validate_state.verified": {
        "ar": "موثّقة: تفعّلها كاظمه",
        "en": "Verified: Kazma activates it",
    },
    "skills.validate_state.unsigned": {
        "ar": "غير موقّعة: تفعّلها كاظمه مع تحذير",
        "en": "Unsigned: Kazma activates it with a warning",
    },
    "skills.validate_state.refused": {
        "ar": "مرفوضة: لن تفعّلها كاظمه",
        "en": "Refused: Kazma will not activate it",
    },
    "skills.validate_state.built_in": {
        "ar": "مهارة مدمجة",
        "en": "A built-in skill",
    },
    "skills.validate_state.unusable": {
        "ar": "غير صالحة: لا تقرؤها كاظمه",
        "en": "Unusable: Kazma cannot read it",
    },
    "skills.validate_btn": {
        "ar": "تحقق",
        "en": "Validate",
    },
    "skills.validate_failed": {
        "ar": "فشل",
        "en": "FAILED",
    },
    "skills.validate_heading": {
        "ar": "تحقق من مهارة محلية",
        "en": "Validate Local Skill",
    },
    "skills.validate_passed": {
        "ar": "نجح",
        "en": "PASSED",
    },
    "skills.validate_path": {
        "ar": "اسم المهارة أو مسار مجلدها",
        "en": "Skill name or folder",
    },
    "skills.validate_path_ph": {
        "ar": "my-skill أو ‎~/.agents/skills/my-skill",
        "en": "my-skill or ~/.agents/skills/my-skill",
    },
    "voice.audio_format": {
        "ar": "صيغة الصوت",
        "en": "Audio Format",
    },
    "voice.format_flac": {
        "ar": "FLAC (بدون فقدان)",
        "en": "FLAC (lossless)",
    },
    "voice.format_mp3": {
        "ar": "MP3 (قياسي)",
        "en": "MP3 (standard)",
    },
    "voice.format_opus": {
        "ar": "Opus (محسّن جداً)",
        "en": "Opus (highly optimized)",
    },
    "voice.format_wav": {
        "ar": "WAV (غير مضغوط)",
        "en": "WAV (uncompressed)",
    },
    "voice.master_help": {
        "ar": "المفتاح الرئيسي لـ STT/TTS. المفاتيح من الإعدادات ← المزودون (نفس بطاقة OpenAI/Groq). هنا تختار كيف تسمع كاظمه وتتكلم — لا تضع Whisper كنموذج محادثة.",
        "en": "Master switch for STT/TTS. API keys come from Settings → Providers (the same OpenAI/Groq card). This tab only picks how Kazma hears and speaks — never set Whisper as the chat model.",
    },
    "voice.keys_help": {
        "ar": "مفاتيح API مشتركة مع المزودين. نماذج الكلام (Whisper) ليست نماذج محادثة — اختبار المزود على /chat/completions سيرفضها عن قصد.",
        "en": "Keys are shared with Providers. Speech models (Whisper) are not chat models — Provider Test talks to /chat/completions and will refuse them on purpose.",
    },
    "voice.stt": {
        "ar": "تحويل الكلام إلى نص (STT)",
        "en": "Speech-to-Text (STT)",
    },
    "voice.stt_base_help": {
        "ar": "جذر OpenAI-compatible لـ Speech NIM (يجب أن يوفّر /v1/audio/transcriptions). لا تستخدم عنوان LLM.",
        "en": "OpenAI-compatible root of your Speech NIM (must expose /v1/audio/transcriptions). Do not use the LLM integrate.api.nvidia.com URL.",
    },
    "voice.stt_base_url": {
        "ar": "عنوان ASR الأساسي (Speech NIM)",
        "en": "NVIDIA ASR base URL (Speech NIM)",
    },
    "voice.stt_custom_help": {
        "ar": "اكتب أي اسم نموذج نسخ مخصص.",
        "en": "Type any specific custom transcription model name.",
    },
    "voice.stt_custom_id": {
        "ar": "معرّف نموذج STT مخصص",
        "en": "Custom STT Model ID",
    },
    "voice.stt_language": {
        "ar": "لغة STT",
        "en": "STT Language",
    },
    "voice.stt_language_code": {
        "ar": "رمز اللغة (ISO-639-1)",
        "en": "Language code (ISO-639-1)",
    },
    "voice.stt_language_help": {
        "ar": "تلقائي يترك الاكتشاف للمزوّد. العربية (ar) تفعّل مسار كوهير العربي.",
        "en": "Auto lets the provider detect. Arabic (ar) selects Cohere's Arabic STT path.",
    },
    "voice.lang_auto": {
        "ar": "تلقائي (كشف)",
        "en": "Auto (detect)",
    },
    "voice.lang_custom": {
        "ar": "رمز مخصص…",
        "en": "Custom code…",
    },
    "voice.stt_model": {
        "ar": "نموذج STT",
        "en": "STT Model",
    },
    "voice.stt_model_custom": {
        "ar": "معرّف نموذج مخصص...",
        "en": "Custom model ID...",
    },
    "voice.stt_model_empty": {
        "ar": "لا توجد نماذج — اختر مخصصاً أو غيّر المزوّد.",
        "en": "No models loaded — pick Custom or change provider.",
    },
    "voice.stt_model_loading": {
        "ar": "(جارٍ التحميل…)",
        "en": "(loading…)",
    },
    "voice.stt_nvidia_help": {
        "ar": "NVIDIA Whisper هو Speech NIM (مستضاف ذاتياً)، وليس نموذج محادثة. عيّن عنوان ASR أدناه، أو استخدم groq/openai لـ STT السحابي.",
        "en": "NVIDIA Whisper is a Speech NIM (self-hosted), not a chat model on integrate.api.nvidia.com. Set the ASR base URL below, or use groq/openai for cloud STT.",
    },
    "voice.stt_provider": {
        "ar": "مزوّد STT",
        "en": "STT Provider",
    },
    "voice.title": {
        "ar": "نظام الصوت",
        "en": "Voice Subsystem",
    },
    "voice.tts": {
        "ar": "تحويل النص إلى كلام (TTS)",
        "en": "Text-to-Speech (TTS)",
    },
    "voice.tts_custom_help": {
        "ar": "مثل معرّف صوت المزوّد أو مسار ملف محلي.",
        "en": "e.g. provider voice ID, or a local file path.",
    },
    "voice.tts_custom_id": {
        "ar": "معرّف صوت مخصص",
        "en": "Custom Voice ID",
    },
    "voice.tts_provider": {
        "ar": "مزوّد TTS",
        "en": "TTS Provider",
    },
    "voice.tts_reply_help": {
        "ar": "عند التفعيل: إذا أرسلت رسالة صوتية على تيليجرام/ديسكورد/سلاك، يرد الوكيل أيضاً بصوت. عند الإيقاف: الردود نصية فقط مع بقاء نسخ الصوت الوارد.",
        "en": "When on: if you send a voice note on Telegram/Discord/Slack, the agent also replies with a spoken voice note. When off: replies stay text-only; inbound STT still works.",
    },
    "voice.tts_reply_title": {
        "ar": "ردود صوتية تلقائية",
        "en": "Auto voice-note replies",
    },
    "voice.tts_voice": {
        "ar": "نموذج / معرّف الصوت",
        "en": "Voice Model / Voice ID",
    },
    "voice.tts_voice_custom": {
        "ar": "معرّف صوت مخصص...",
        "en": "Custom voice ID...",
    },
    "ws.task_completed": {
        "ar": "اكتملت المهمة.",
        "en": "Task completed.",
    },
    "ws.task_processing": {
        "ar": "اكتملت معالجة المهمة.",
        "en": "Task processing completed.",
    },
    "ws.tools_completed": {
        "ar": "تم التنفيذ: {tools}",
        "en": "Completed: {tools}",
    },
    "common.menu": {
        "ar": "القائمة",
        "en": "Menu",
    },
    "common.search_shortcut": {
        "ar": "بحث (Ctrl+K)",
        "en": "Search (Ctrl+K)",
    },
    "common.notifications": {
        "ar": "الإشعارات",
        "en": "Notifications",
    },
    "common.no_system_alerts": {
        "ar": "لا توجد تنبيهات للنظام",
        "en": "No system alerts",
    },
    "common.mark_all_read": {
        "ar": "تعليم الكل كمقروء",
        "en": "Mark all as read",
    },
    "common.alert": {
        "ar": "تنبيه",
        "en": "alert",
    },
    "common.switch_to_light": {
        "ar": "التبديل إلى الوضع الفاتح",
        "en": "Switch to light",
    },
    "common.switch_to_dark": {
        "ar": "التبديل إلى الوضع الداكن",
        "en": "Switch to dark",
    },
    "common.account": {
        "ar": "الحساب",
        "en": "Account",
    },
    "common.dismiss": {
        "ar": "إخفاء",
        "en": "Dismiss",
    },
    "common.dismiss_all": {
        "ar": "إخفاء الكل",
        "en": "Dismiss all",
    },
    "common.open": {
        "ar": "فتح",
        "en": "Open",
    },
    "common.resolve": {
        "ar": "معالجة",
        "en": "Resolve",
    },
    "common.installing": {
        "ar": "جارٍ التثبيت…",
        "en": "Installing…",
    },
    "common.primary_navigation": {
        "ar": "التنقل الرئيسي",
        "en": "Primary navigation",
    },
    "common.close_menu": {
        "ar": "إغلاق القائمة",
        "en": "Close menu",
    },
    "common.expand_sidebar": {
        "ar": "توسيع الشريط الجانبي (Ctrl+B)",
        "en": "Expand sidebar (Ctrl+B)",
    },
    "common.collapse_sidebar": {
        "ar": "طيّ الشريط الجانبي (Ctrl+B)",
        "en": "Collapse sidebar (Ctrl+B)",
    },
    "common.agent_name": {
        "ar": "وكيل كاظمه",
        "en": "Kazma Agent",
    },
    "common.no_model_selected": {
        "ar": "لم يُحدَّد نموذج",
        "en": "No model selected",
    },
    "common.cancel": {
        "ar": "إلغاء",
        "en": "Cancel",
    },
    "common.ok": {
        "ar": "حسنًا",
        "en": "OK",
    },
    "common.refresh": {
        "ar": "تحديث",
        "en": "Refresh",
    },
    "common.remove": {
        "ar": "إزالة",
        "en": "Remove",
    },
    "common.retry": {
        "ar": "إعادة المحاولة",
        "en": "Retry",
    },
    "common.approve": {
        "ar": "موافقة",
        "en": "Approve",
    },
    "common.deny": {
        "ar": "رفض",
        "en": "Deny",
    },
    "common.back": {
        "ar": "→ رجوع",
        "en": "← Back",
    },
    "common.detail": {
        "ar": "التفاصيل",
        "en": "Detail",
    },
    # A person's role, shown as a label (a badge, a choice in a list): it
    # starts with a capital. A sentence that names a role words it itself.
    "common.role_admin": {
        "ar": "مسؤول",
        "en": "Admin",
    },
    "common.role_operator": {
        "ar": "مشغّل",
        "en": "Operator",
    },
    "common.role_viewer": {
        "ar": "مشاهد",
        "en": "Viewer",
    },
    "common.error_title": {
        "ar": "خطأ {code}",
        "en": "Error {code}",
    },
    "common.error_404": {
        "ar": "الصفحة التي تبحث عنها غير موجودة أو نُقلت.",
        "en": "The page you're looking for doesn't exist or has been moved.",
    },
    "common.error_500": {
        "ar": "حدث خطأ لدينا. حاول مرة أخرى.",
        "en": "Something went wrong on our end. Please try again.",
    },
    "common.error_other": {
        "ar": "حدث خطأ غير متوقع.",
        "en": "An unexpected error occurred.",
    },
    "common.go_home": {
        "ar": "الصفحة الرئيسية",
        "en": "Go Home",
    },
    "common.go_back": {
        "ar": "رجوع",
        "en": "Go Back",
    },
    "common.input": {
        "ar": "إدخال",
        "en": "Input",
    },
    "common.notice": {
        "ar": "تنبيه",
        "en": "Notice",
    },
    "common.not_found": {
        "ar": "الصفحة غير موجودة",
        "en": "Page not found",
    },
    "common.server_error": {
        "ar": "خطأ داخلي في الخادم",
        "en": "Internal server error",
    },
    "replay.unavailable_option": {
        "ar": "السفر عبر الزمن غير متاح (الواجهة {status})",
        "en": "Time travel unavailable (API {status})",
    },
    "replay.unavailable_body": {
        "ar": "السفر عبر الزمن غير متاح على هذا الخادم (أعادت واجهة الإعادة {status}). ابحث في سجل الخادم عن \"[Replay] snapshot recorder creation failed\" ثم أعد تشغيل الخادم.",
        "en": "Time travel is unavailable on this server (replay API returned {status}). Check the server log for \"[Replay] snapshot recorder creation failed\" and restart the server.",
    },
    "replay.pick_thread_hint": {
        "ar": "اختر محادثة في الأعلى لعرض الجدول الزمني للقطاتها.",
        "en": "Select a thread above to see its snapshot timeline.",
    },
    "replay.snapshot_count": {
        "ar": "الخطوات المحفوظة: {n}",
        "en": "Saved steps: {n}",
    },
    "replay.iteration_n": {
        "ar": "التكرار {n}",
        "en": "Iteration {n}",
    },
    "replay.no_snapshots": {
        "ar": "لم تُحفظ أي خطوة من هذه المحادثة بعد. تُحفظ خطوة بعد كل تكرار للمشرف.",
        "en": "No steps of this chat have been saved yet. A step is saved after each supervisor iteration.",
    },
    "replay.messages_n": {
        "ar": "الرسائل: {n}",
        "en": "Messages: {n}",
    },
    "replay.load_failed": {
        "ar": "تعذّر التحميل: {error}",
        "en": "Failed to load: {error}",
    },
    "replay.snapshot_failed": {
        "ar": "تعذّر تحميل اللقطة",
        "en": "Could not load snapshot",
    },
    "replay.detail_failed": {
        "ar": "تعذّر تحميل تفاصيل اللقطة",
        "en": "Failed to load snapshot detail",
    },
    "replay.meta_model": {
        "ar": "النموذج",
        "en": "Model",
    },
    "replay.meta_cost": {
        "ar": "التكلفة",
        "en": "Cost",
    },
    "replay.role_user": {
        "ar": "المستخدم",
        "en": "user",
    },
    "replay.role_assistant": {
        "ar": "المساعد",
        "en": "assistant",
    },
    "replay.role_tool": {
        "ar": "أداة",
        "en": "tool",
    },
    "replay.role_system": {
        "ar": "النظام",
        "en": "system",
    },
    "replay.pick_snapshot": {
        "ar": "اختر خطوة أولًا",
        "en": "Select a step first",
    },
    "replay.confirm_restore": {
        "ar": "استعادة هذه المحادثة إلى الدور {turn}، الخطوة {step}؟ تُسترجع الأدوار اللاحقة: من المحادثة، ومما تذكّرته كاظمه منها، ومن خطواتها المحفوظة. لا يُتراجع عن الملفات المكتوبة ولا الأوامر المنفذة ولا الرسائل المرسلة. استخدم التفريع للاحتفاظ بالأدوار اللاحقة.",
        "en": "Restore this chat to turn {turn}, step {step}? The later turns are taken back: from the chat, from what Kazma remembered of them, and from its saved steps. Files written, commands run and messages sent are not undone. Use Fork to keep the later turns.",
    },
    "replay.restore_failed": {
        "ar": "فشلت الاستعادة: {error}",
        "en": "Restore failed: {error}",
    },
    "replay.restored.zero": {
        "ar": "استُعيدت المحادثة إلى الدور {turn}، الخطوة {step} (بلا رسائل)",
        "en": "Restored to turn {turn}, step {step} ({n} messages)",
    },
    "replay.restored.one": {
        "ar": "استُعيدت المحادثة إلى الدور {turn}، الخطوة {step} (رسالة واحدة)",
        "en": "Restored to turn {turn}, step {step} (1 message)",
    },
    "replay.restored.two": {
        "ar": "استُعيدت المحادثة إلى الدور {turn}، الخطوة {step} (رسالتان)",
        "en": "Restored to turn {turn}, step {step} ({n} messages)",
    },
    "replay.restored.few": {
        "ar": "استُعيدت المحادثة إلى الدور {turn}، الخطوة {step} ({n} رسائل)",
        "en": "Restored to turn {turn}, step {step} ({n} messages)",
    },
    "replay.restored.many": {
        "ar": "استُعيدت المحادثة إلى الدور {turn}، الخطوة {step} ({n} رسالة)",
        "en": "Restored to turn {turn}, step {step} ({n} messages)",
    },
    "replay.restored.other": {
        "ar": "استُعيدت المحادثة إلى الدور {turn}، الخطوة {step} ({n} رسالة)",
        "en": "Restored to turn {turn}, step {step} ({n} messages)",
    },
    "replay.transcript_kept": {
        "ar": "ما زالت المحادثة تعرض الرسائل اللاحقة: موضع هذه الخطوة بينها غير معروف، فلم يُحذف منها شيء. تُكمل كاظمه من الخطوة.",
        "en": "The chat still shows the later messages: where this step sits among them is not known, so none was removed. Kazma continues from the step.",
    },
    "replay.restore_request_failed": {
        "ar": "فشل طلب الاستعادة",
        "en": "Restore request failed",
    },
    "replay.fork_failed": {
        "ar": "فشل التفريع: {error}",
        "en": "Fork failed: {error}",
    },
    "replay.forked": {
        "ar": "فُرّعت إلى محادثة جديدة: {title}",
        "en": "Forked into a new chat: {title}",
    },
    "replay.fork_request_failed": {
        "ar": "فشل طلب التفريع",
        "en": "Fork request failed",
    },
    "replay.pick_thread_first": {
        "ar": "اختر محادثة أولًا",
        "en": "Select a thread first",
    },
    "replay.pick_two": {
        "ar": "اختر خطوتين",
        "en": "Pick two steps",
    },
    "replay.comparing": {
        "ar": "جارٍ المقارنة…",
        "en": "Comparing…",
    },
    "replay.no_diff": {
        "ar": "لا توجد فروق متاحة.",
        "en": "No diff available.",
    },
    "replay.col_metric": {
        "ar": "المقياس",
        "en": "Metric",
    },
    "replay.col_delta": {
        "ar": "الفرق",
        "en": "Delta",
    },
    "replay.row_messages": {
        "ar": "الرسائل",
        "en": "Messages",
    },
    "replay.row_iteration": {
        "ar": "رقم التكرار",
        "en": "Iteration #",
    },
    "replay.row_cost": {
        "ar": "التكلفة (USD)",
        "en": "Cost (USD)",
    },
    "replay.row_tool_calls": {
        "ar": "استدعاءات الأدوات",
        "en": "Tool calls",
    },
    "replay.row_next_node": {
        "ar": "العقدة التالية",
        "en": "Next node",
    },
    "replay.changed": {
        "ar": "تغيّر",
        "en": "changed",
    },
    "replay.same": {
        "ar": "بلا تغيير",
        "en": "same",
    },
    "replay.identical": {
        "ar": "الحالتان متطابقتان.",
        "en": "States are identical.",
    },
    "replay.compare_failed": {
        "ar": "فشلت المقارنة",
        "en": "Compare failed",
    },
    "replay.snapshot_detail": {
        "ar": "تفاصيل اللقطة",
        "en": "Snapshot detail",
    },
    "mcp.server_removed": {
        "ar": "أُزيل الخادم",
        "en": "Server removed",
    },
    "common.request_failed": {
        "ar": "فشل الطلب",
        "en": "Request failed",
    },
    "skills.cert_native": {
        "ar": "مدمجة",
        "en": "native",
    },
    "skills.cert_verified": {
        "ar": "موثّقة",
        "en": "verified",
    },
    "skills.cert_community": {
        "ar": "مجتمعية",
        "en": "community",
    },
    "skills.cert_unverified": {
        "ar": "غير موثّقة",
        "en": "unverified",
    },
    "skills.cert_agent-skills": {
        "ar": "مهارة وكيل",
        "en": "agent skill",
    },
    "skills.cert_basic": {
        "ar": "أساسية",
        "en": "basic",
    },
    "skills.integrity_verified": {
        "ar": "التوقيع موثّق",
        "en": "Signature verified",
    },
    "skills.integrity_unsigned": {
        "ar": "غير موقّعة: تُحمَّل مع تحذير",
        "en": "Unsigned: loads with a warning",
    },
    "skills.integrity_refused": {
        "ar": "يُرفض تفعيلها",
        "en": "Refused at activation",
    },
    "skills.integrity_unchecked": {
        "ar": "لم يُفحص: يُحمَّل مع تحذير",
        "en": "Not checked: loads with a warning",
    },
    "ide.new_file_title": {
        "ar": "إنشاء ملف جديد",
        "en": "Create a new file",
    },
    "ide.delete_file_title": {
        "ar": "حذف الملف المفتوح",
        "en": "Delete the open file",
    },
    "ide.run_skill_title": {
        "ar": "تشغيل مهارة البرمجة المختارة عبر السرب",
        "en": "Run selected coding skill via the swarm",
    },
    "ide.toggle_chat_title": {
        "ar": "إظهار لوحة المحادثة الذكية أو إخفاؤها",
        "en": "Toggle the AI chat panel",
    },
    "ide.root": {
        "ar": "(الجذر)",
        "en": "(root)",
    },
    "ide.empty": {
        "ar": "فارغ",
        "en": "Empty",
    },
    "ide.editor": {
        "ar": "المحرر",
        "en": "Editor",
    },
    "ide.plain_file": {
        "ar": "ملف عادي",
        "en": "plain file",
    },
    "ide.editor_features": {
        "ar": "أرقام الأسطر · تلوين الصياغة",
        "en": "line numbers · syntax",
    },
    "ide.close_tab": {
        "ar": "إغلاق التبويب",
        "en": "Close tab",
    },
    "ide.open_file_ph": {
        "ar": "افتح ملفًا من الشجرة…",
        "en": "Open a file from the tree…",
    },
    "ide.command_ph": {
        "ar": "أمر الطرفية (مثل pytest -q)",
        "en": "Shell command (e.g. pytest -q)",
    },
    "ide.run_command": {
        "ar": "تشغيل الأمر",
        "en": "Run command",
    },
    "ide.grep_ph": {
        "ar": "نمط البحث",
        "en": "Grep pattern",
    },
    "ide.glob_ph": {
        "ar": "نمط الملفات (*.py)",
        "en": "glob (*.py)",
    },
    "ide.grep": {
        "ar": "بحث",
        "en": "Grep",
    },
    "ide.swarm_ph": {
        "ar": "أرسل تعليمة إلى السرب…",
        "en": "Send instruction to swarm…",
    },
    "ide.output": {
        "ar": "المخرجات",
        "en": "Output",
    },
    "ide.clear": {
        "ar": "مسح",
        "en": "Clear",
    },
    "ide.no_output": {
        "ar": "(لا مخرجات بعد)",
        "en": "(no output yet)",
    },
    "ide.ai_chat": {
        "ar": "المحادثة الذكية",
        "en": "AI Chat",
    },
    "ide.clear_chat_title": {
        "ar": "مسح المحادثة",
        "en": "Clear conversation",
    },
    "ide.close_panel_title": {
        "ar": "إغلاق اللوحة",
        "en": "Close panel",
    },
    "ide.you": {
        "ar": "أنت",
        "en": "You",
    },
    "ide.thinking": {
        "ar": "يفكّر…",
        "en": "thinking…",
    },
    "ide.result": {
        "ar": "النتيجة",
        "en": "result",
    },
    "ide.approval_required": {
        "ar": "مطلوب موافقة",
        "en": "Approval required",
    },
    "ide.tool": {
        "ar": "الأداة: {tool}",
        "en": "Tool: {tool}",
    },
    "ide.approve_hint": {
        "ar": "وافق عبر المحادثة أو Telegram/Discord.",
        "en": "Approve via the chat or Telegram/Discord.",
    },
    "ide.chat_ph": {
        "ar": "اسأل عن الملف المفتوح أو اطلب تعديلات… (Enter للإرسال، Shift+Enter لسطر جديد)",
        "en": "Ask about the open file, request edits… (Enter to send, Shift+Enter for newline)",
    },
    "ide.welcome": {
        "ar": "اسأل عن الملف المفتوح أو اطلب تعديلات أو شغّل أوامر. يعرف الوكيل مساحة عملك ومستودعك وأدواتك.",
        "en": "Ask about the open file, request edits, or run commands. The agent knows your workspace, repo, and tools.",
    },
    "ide.toast_skill_dispatched": {
        "ar": "أُرسلت {skill}",
        "en": "{skill} dispatched",
    },
    "ide.toast_skill_failed": {
        "ar": "فشلت المهارة",
        "en": "Skill failed",
    },
    "ide.res_skill": {
        "ar": "المهارة: {skill}",
        "en": "Skill: {skill}",
    },
    "ide.task_id": {
        "ar": "معرّف المهمة: {id}",
        "en": "Task ID: {id}",
    },
    "ide.unknown": {
        "ar": "(غير معروف)",
        "en": "(unknown)",
    },
    "ide.unknown_error": {
        "ar": "خطأ غير معروف",
        "en": "Unknown error",
    },
    "ide.toast_list_failed": {
        "ar": "تعذّر عرض الملفات",
        "en": "Failed to list files",
    },
    "ide.res_read_failed": {
        "ar": "فشلت القراءة",
        "en": "Read failed",
    },
    "ide.toast_open_failed": {
        "ar": "فشل الفتح",
        "en": "Open failed",
    },
    "ide.toast_new_file": {
        "ar": "ملف جديد — اضغط «حفظ» لإنشائه",
        "en": "New file — press Save to create it",
    },
    "ide.toast_deleted": {
        "ar": "حُذف {path}",
        "en": "Deleted {path}",
    },
    "ide.res_delete_failed": {
        "ar": "فشل الحذف",
        "en": "Delete failed",
    },
    "ide.toast_delete_pending": {
        "ar": "فشل الحذف (قد تكون الموافقة معلّقة)",
        "en": "Delete failed (approval may be pending)",
    },
    "ide.toast_saved": {
        "ar": "حُفظ {path}",
        "en": "Saved {path}",
    },
    "ide.res_save": {
        "ar": "حفظ",
        "en": "Save",
    },
    "ide.ok": {
        "ar": "تم",
        "en": "OK",
    },
    "ide.res_save_failed": {
        "ar": "فشل الحفظ",
        "en": "Save failed",
    },
    "ide.toast_save_pending": {
        "ar": "فشل الحفظ (قد تكون الموافقة معلّقة)",
        "en": "Save failed (approval may be pending)",
    },
    "ide.toast_hunk_restored": {
        "ar": "استُعيد الجزء",
        "en": "Hunk restored",
    },
    "ide.toast_hunk_failed": {
        "ar": "فشلت استعادة الجزء",
        "en": "Hunk restore failed",
    },
    "ide.toast_restored_path": {
        "ar": "استُعيد {path}",
        "en": "Restored {path}",
    },
    "ide.res_restore_failed": {
        "ar": "فشلت الاستعادة",
        "en": "Restore failed",
    },
    "ide.toast_restored_checkpoint": {
        "ar": "استُعيدت نقطة الحفظ",
        "en": "Restored checkpoint",
    },
    "ide.toast_no_checkpoints": {
        "ar": "لا توجد نقاط حفظ بعد",
        "en": "No checkpoints yet",
    },
    "ide.res_restore": {
        "ar": "استعادة",
        "en": "Restore",
    },
    "ide.res_run": {
        "ar": "تشغيل: {path}",
        "en": "Run: {path}",
    },
    "ide.toast_run_failed": {
        "ar": "فشل التشغيل",
        "en": "Run failed",
    },
    "ide.toast_command_failed": {
        "ar": "فشل الأمر",
        "en": "Command failed",
    },
    "ide.clean": {
        "ar": "(نظيف)",
        "en": "(clean)",
    },
    "ide.toast_git_failed": {
        "ar": "فشل Git",
        "en": "Git failed",
    },
    "ide.res_diff": {
        "ar": "الفروقات: {path}",
        "en": "Diff: {path}",
    },
    "ide.no_changes": {
        "ar": "(لا تغييرات)",
        "en": "(no changes)",
    },
    "ide.toast_diff_failed": {
        "ar": "فشل عرض الفروقات",
        "en": "Diff failed",
    },
    "ide.res_grep": {
        "ar": "بحث: {pattern}",
        "en": "Grep: {pattern}",
    },
    "ide.no_matches": {
        "ar": "(لا نتائج)",
        "en": "(no matches)",
    },
    "ide.toast_grep_failed": {
        "ar": "فشل البحث",
        "en": "Grep failed",
    },
    "ide.res_swarm_dispatched": {
        "ar": "أُرسل إلى السرب",
        "en": "Swarm dispatched",
    },
    "ide.toast_sent_swarm": {
        "ar": "أُرسل إلى السرب",
        "en": "Sent to swarm",
    },
    "ide.res_swarm_failed": {
        "ar": "فشل السرب",
        "en": "Swarm failed",
    },
    "ide.toast_swarm_dispatch_failed": {
        "ar": "فشل الإرسال إلى السرب",
        "en": "Swarm dispatch failed",
    },
    "ide.toast_no_streaming": {
        "ar": "بثّ المحادثة غير متاح (لم يُحمَّل streaming.js)",
        "en": "Chat streaming unavailable (streaming.js not loaded)",
    },
    "ide.toast_file_deleted": {
        "ar": "حُذف {path}",
        "en": "{path} was deleted",
    },
    "ide.toast_open_deleted": {
        "ar": "حُذف الملف المفتوح",
        "en": "Open file was deleted",
    },
    "ide.toast_updated": {
        "ar": "حُدّث {path}",
        "en": "Updated {path}",
    },
    "ide.toast_changed_on_disk": {
        "ar": "تغيّر {path} على القرص — احفظ أو تجاهل للتحديث",
        "en": "{path} changed on disk — save or discard to refresh",
    },
    "ide.toast_modified": {
        "ar": "عُدّل {path} — انتقل إليه وأعد التحميل",
        "en": "{path} was modified — switch to it and reload",
    },
    "voice.ui.transcribed": {
        "ar": "نُسخ: «{text}...»",
        "en": "Transcribed: \"{text}...\"",
    },
    "voice.ui.please_stop_live_voice_mode": {
        "ar": "أوقف وضع الصوت المباشر أولًا",
        "en": "Please stop Live Voice Mode first",
    },
    "voice.ui.hold_the_mic_to_record": {
        "ar": "اضغط مطوّلًا على الميكروفون للتسجيل",
        "en": "Hold the mic to record",
    },
    "voice.ui.microphone_access_denied_please_allow": {
        "ar": "رُفض الوصول إلى الميكروفون. اسمح بالوصول إليه.",
        "en": "Microphone access denied. Please allow microphone access.",
    },
    "voice.ui.transcribing": {
        "ar": "جارٍ التفريغ…",
        "en": "Transcribing...",
    },
    "voice.ui.transcription_failed": {
        "ar": "فشل التفريغ: ",
        "en": "Transcription failed: ",
    },
    "voice.ui.no_speech_detected": {
        "ar": "لم يُكتشف كلام",
        "en": "No speech detected",
    },
    "voice.ui.transcription_request_failed": {
        "ar": "فشل طلب التفريغ",
        "en": "Transcription request failed",
    },
    "voice.ui.voice_output_unavailable_tts_not": {
        "ar": "إخراج الصوت غير متاح (تحويل النص إلى كلام غير مُعدّ) — صامت حتى /voice on.",
        "en": "Voice output unavailable (TTS not configured) — silenced until /voice on.",
    },
    "voice.ui.openai_voice_stopped": {
        "ar": "أوقفت OpenAI نماذج تحويل النص إلى كلام في 6 يناير 2027 ولا تقدّم بديلًا تستطيع كاظمه استخدامه، لذلك تُقرأ الردود الآن بـ {provider}. اختر مزوّد الكلام من الإعدادات ← الصوت.",
        "en": "OpenAI stopped its text-to-speech models on 6 January 2027 and offers no replacement Kazma can use, so replies are read with {provider}. Choose a speech provider in Settings → Voice.",
    },
    "voice.ui.voice_replies_enabled": {
        "ar": "فُعّلت الردود الصوتية",
        "en": "Voice replies enabled",
    },
    "voice.ui.voice_replies_disabled": {
        "ar": "عُطّلت الردود الصوتية",
        "en": "Voice replies disabled",
    },
    "voice.ui.stt_provider_set_to": {
        "ar": "مزوّد تحويل الكلام إلى نص: ",
        "en": "STT provider set to: ",
    },
    "voice.ui.tts_provider_set_to": {
        "ar": "مزوّد تحويل النص إلى كلام: ",
        "en": "TTS provider set to: ",
    },
    "voice.ui.starting_live_streaming_mode": {
        "ar": "جارٍ بدء وضع البث المباشر…",
        "en": "Starting live streaming mode...",
    },
    "voice.ui.live_mode_stopped": {
        "ar": "توقف الوضع المباشر",
        "en": "Live mode stopped",
    },
    "voice.ui.live_voice_mode_active_speak": {
        "ar": "وضع الصوت المباشر نشط — تحدّث؛ يمكنك المقاطعة",
        "en": "Live voice mode active — speak; you can interrupt",
    },
    "voice.ui.voice_connection_error": {
        "ar": "خطأ في اتصال الصوت",
        "en": "Voice connection error",
    },
    "voice.ui.cannot_access_microphone_for_streaming": {
        "ar": "تعذّر الوصول إلى الميكروفون للبث",
        "en": "Cannot access microphone for streaming",
    },
    "voice.ui.microphone_capture_failed": {
        "ar": "فشل التقاط الميكروفون",
        "en": "Microphone capture failed",
    },
    "voice.ui.listening": {
        "ar": "جارٍ الاستماع…",
        "en": "Listening...",
    },
    "voice.ui.tool": {
        "ar": "أداة: ",
        "en": "Tool: ",
    },
    "voice.ui.approval_needed_answer_the_card": {
        "ar": "مطلوب موافقة — أجب على البطاقة في المحادثة للمتابعة",
        "en": "Approval needed — answer the card in chat to continue",
    },
    "voice.ui.voice_error": {
        "ar": "خطأ صوتي: ",
        "en": "Voice error: ",
    },
    "voice.ui.voice_config_updated": {
        "ar": "حُدّثت إعدادات الصوت",
        "en": "Voice config updated",
    },
    "voice.ui.duplex_livekit_webrtc_brain_is": {
        "ar": "ثنائي الاتجاه: LiveKit WebRTC (العقل ما زال كاظمه)",
        "en": "Duplex: LiveKit WebRTC (brain is still Kazma)",
    },
    "voice.ui.live_voice_mode_stopped": {
        "ar": "توقف وضع الصوت المباشر",
        "en": "Live voice mode stopped",
    },
    # /voice status and the live button's title (2026-10-01): English in
    # every language until then.
    "voice.ui.status_line": {
        "ar": "تحويل الكلام إلى نص: {stt} | تحويل النص إلى كلام: {tts} | الردود المسموعة: {replies}",
        "en": "STT: {stt} | TTS: {tts} | Spoken replies: {replies}",
    },
    "voice.ui.replies_on": {
        "ar": "مفعّلة",
        "en": "on",
    },
    "voice.ui.replies_off": {
        "ar": "متوقفة",
        "en": "off",
    },
    "voice.ui.status_live": {
        "ar": "الوضع المباشر يعمل",
        "en": "live mode on",
    },
    "voice.ui.live_stop_title": {
        "ar": "أوقف الصوت المباشر",
        "en": "Stop live voice",
    },
    "ide.dlg.close_tab_title": {
        "ar": "إغلاق التبويب",
        "en": "Close tab",
    },
    "ide.dlg.close_tab_message": {
        "ar": "في «{name}» تغييرات غير محفوظة. أتغلقه على أي حال؟",
        "en": "\"{name}\" has unsaved changes. Close anyway?",
    },
    "ide.dlg.close": {
        "ar": "إغلاق",
        "en": "Close",
    },
    "ide.dlg.new_file_title": {
        "ar": "ملف جديد",
        "en": "New file",
    },
    "ide.dlg.new_file_message": {
        "ar": "المسار (بالنسبة إلى جذر مساحة العمل)",
        "en": "Path (relative to workspace root)",
    },
    "ide.dlg.new_file_placeholder": {
        "ar": "مثلًا src/new_module.py",
        "en": "e.g. src/new_module.py",
    },
    "ide.dlg.create": {
        "ar": "إنشاء",
        "en": "Create",
    },
    "ide.dlg.delete_file_title": {
        "ar": "حذف الملف",
        "en": "Delete file",
    },
    "ide.dlg.delete_file_message": {
        "ar": "حذف «{path}»؟\nلا يمكن التراجع عن ذلك.",
        "en": "Delete \"{path}\"?\nThis cannot be undone.",
    },
    "ide.dlg.reject_file_title": {
        "ar": "رفض هذا الملف",
        "en": "Reject this file",
    },
    "ide.dlg.reject_file_message": {
        "ar": "استعادة هذا الملف من نقطة الحفظ السابقة للتعديل؟",
        "en": "Restore this file from the pre-patch checkpoint?",
    },
    "ide.dlg.restore_file": {
        "ar": "استعادة الملف",
        "en": "Restore file",
    },
    "ide.dlg.reject_patches_title": {
        "ar": "رفض التعديلات",
        "en": "Reject patches",
    },
    "ide.dlg.reject_patches_message": {
        "ar": "استعادة نقطة الحفظ السابقة للتعديل؟ سيكتب هذا فوق الملفات على القرص.",
        "en": "Restore the pre-patch checkpoint? This overwrites files on disk.",
    },
    "ide.dlg.restore": {
        "ar": "استعادة",
        "en": "Restore",
    },
    "ide.dlg.restore_checkpoint_title": {
        "ar": "استعادة نقطة الحفظ",
        "en": "Restore checkpoint",
    },
    "ide.dlg.restore_checkpoint_message": {
        "ar": "استعادة آخر نقطة حفظ لملفات مساحة العمل؟ سيكتب هذا فوق الملفات على القرص.",
        "en": "Restore the last workspace file checkpoint? This overwrites files on disk.",
    },
    "ide.dlg.stream_error": {
        "ar": "خطأ في البث",
        "en": "Stream error",
    },
    "mcp.ui.oauth_failed": {
        "ar": "فشل تسجيل الدخول عبر OAuth",
        "en": "OAuth login failed",
    },
    "mcp.ui.test_failed_detail": {
        "ar": "فشل اختبار الاتصال: {error}",
        "en": "Connection test failed: {error}",
    },
    "mcp.ui.rewrite_npm": {
        "ar": "حُوِّل \"npm install {pkg}\" إلى أمر التشغيل \"npx -y {pkg}\" (يثبّت npm install الحزمة فقط ولا يشغّل خادم MCP).",
        "en": "Rewrote \"npm install {pkg}\" to the RUN command \"npx -y {pkg}\" (npm install only installs the package; it does not start the MCP server).",
    },
    "mcp.ui.rewrite_pip": {
        "ar": "حُوِّل \"pip install {pkg}\" إلى أمر التشغيل \"python -m {mod}\".",
        "en": "Rewrote \"pip install {pkg}\" to the RUN command \"python -m {mod}\".",
    },
    "mcp.ui.rewrite_pipx": {
        "ar": "حُوِّل \"pipx install {pkg}\" إلى \"pipx run {pkg}\".",
        "en": "Rewrote \"pipx install {pkg}\" to \"pipx run {pkg}\".",
    },
    "mcp.ui.no_error_detail": {
        "ar": "لا تفاصيل للخطأ",
        "en": "no error detail",
    },
    "mcp.ui.start_failed": {
        "ar": "فشل: {error}",
        "en": "Failed: {error}",
    },
    "mcp.ui.unable_to_start": {
        "ar": "تعذّر تشغيل الخادم",
        "en": "Unable to start server",
    },
    "mcp.ui.unable_to_stop": {
        "ar": "تعذّر إيقاف الخادم",
        "en": "Unable to stop server",
    },
    "mcp.ui.test_failed": {
        "ar": "فشل الاختبار: {error}",
        "en": "Test failed: {error}",
    },
    "mcp.ui.no_detail": {
        "ar": "لا تفاصيل",
        "en": "no detail",
    },
    "mcp.ui.unknown_error": {
        "ar": "خطأ غير معروف",
        "en": "unknown error",
    },
    "mcp.ui.request_failed_status": {
        "ar": "فشل الطلب ({status})",
        "en": "Request failed ({status})",
    },
    "mcp.ui.removal_unconfirmed": {
        "ar": "لم يؤكد الخادم الإزالة.",
        "en": "The server did not confirm the removal.",
    },
    "mcp.ui.remove_confirm_title": {
        "ar": "إزالة {name}؟",
        "en": "Remove {name}?",
    },
    "mcp.ui.remove_confirm_body": {
        "ar": "تُوقف كاظمه هذا الخادم وتنسى إعداداته وأي مفاتيح محفوظة له.",
        "en": "Kazma stops this server and forgets its settings and any keys saved for it.",
    },
    "mcp.ui.remove_error": {
        "ar": "تعذّرت إزالة الخادم: {error}",
        "en": "Failed to remove server: {error}",
    },
    "mcp.ui.test_failed_not_saved": {
        "ar": "فشل الاختبار — لم يُحفظ الخادم. انظر الخطأ في النموذج.",
        "en": "Test failed — server not saved. See the error in the form.",
    },
    "mcp.ui.added_tools": {
        "ar": "أُضيف الخادم. الأدوات: {n}",
        "en": "Server added. Tools: {n}",
    },
    "mcp.ui.started_tools": {
        "ar": "بدأ تشغيل الخادم. الأدوات: {n}",
        "en": "Server started. Tools: {n}",
    },
    "mcp.ui.start_error": {
        "ar": "تعذّر تشغيل الخادم: {error}",
        "en": "Failed to start server: {error}",
    },
    "mcp.ui.stopped": {
        "ar": "أُوقف الخادم",
        "en": "Server stopped",
    },
    "mcp.ui.stop_error": {
        "ar": "تعذّر إيقاف الخادم: {error}",
        "en": "Failed to stop server: {error}",
    },
    "mcp.ui.testing": {
        "ar": "جارٍ اختبار الاتصال…",
        "en": "Testing connection…",
    },
    "mcp.ui.connected_tools": {
        "ar": "تم الاتصال. الأدوات: {n}",
        "en": "Connected. Tools: {n}",
    },
    "mcp.ui.oauth_starting": {
        "ar": "يبدأ تسجيل الدخول عبر OAuth — أكمل الدخول في متصفحك…",
        "en": "Starting OAuth login — complete the sign-in in your browser…",
    },
    "mcp.ui.oauth_opened": {
        "ar": "فُتحت صفحة الدخول في المتصفح. ارجع إلى هنا بعد الدخول، ثم اضغط «تشغيل».",
        "en": "Browser login opened. Return here after signing in, then press Start.",
    },
    "common.ui.model_not_switched": {
        "ar": "لم يُبدَّل النموذج: {error}",
        "en": "Model not switched: {error}",
    },
    "common.ui.model_not_served_here": {
        "ar": "لا يُقدَّم في موقع هذا المزوّد",
        "en": "not served at this provider's location",
    },
    # A model whose provider's last check failed (models/options.py `failing`).
    "common.ui.model_provider_chat_failing": {
        "ar": "غير متاح: آخر فحص للمزوّد فشل في المحادثة",
        "en": "unavailable: its provider's last check failed to chat",
    },
    "common.ui.model_provider_down": {
        "ar": "غير متاح: تعذّر الوصول إلى المزوّد في آخر فحص",
        "en": "unavailable: its provider could not be reached at the last check",
    },
    "common.ui.model_not_offered": {
        "ar": "لا يقدّمه أي مزوّد عامل: تفشل الطلبات عليه",
        "en": "offered by no working provider: calls on it fail",
    },
    # Which model a turn runs on (kazma_core.runtime.running_model): the
    # context_info tool, config_read's "model", the chat apps' /context and
    # /config. The install's default is named beside it when they differ.
    "common.ui.model_running_line": {
        "ar": "النموذج: {model}  المزوّد: {provider}",
        "en": "Model: {model}  Provider: {provider}",
    },
    "common.ui.model_install_default_line": {
        "ar": "النموذج الافتراضي للتثبيت: {model}  المزوّد: {provider} (تستخدمه كل محادثة ليس لها نموذج خاص)",
        "en": "Install default: {model}  Provider: {provider} (a chat with no model of its own uses it)",
    },
    "common.ui.model_provider_unknown": {
        "ar": "غير معروف",
        "en": "unknown",
    },
    "common.ui.st_install_started": {
        "ar": "بدأ تثبيت sentence-transformers في الخلفية",
        "en": "Installation of sentence-transformers started asynchronously",
    },
    "common.ui.install_start_failed": {
        "ar": "تعذّر بدء التثبيت",
        "en": "Failed to start installation",
    },
    "common.ui.copied": {
        "ar": "نُسخ إلى الحافظة",
        "en": "Copied to clipboard",
    },
    # Copying text (static/js/copy_text.js, window.kazmaCopyText): what a copy
    # button says, and the dialog shown when the browser refuses to copy.
    "common.copy.copied": {"en": "Copied", "ar": "تم النسخ"},
    "common.copy.not_copied": {"en": "Not copied", "ar": "لم يُنسخ"},
    "common.copy.failed": {"en": "Could not copy", "ar": "تعذّر النسخ"},
    "common.copy.code": {"en": "Copy code", "ar": "نسخ الشيفرة"},
    "common.copy.manual_title": {"en": "Copy this text", "ar": "انسخ هذا النص"},
    "common.copy.manual_hint": {
        "en": "This browser did not allow copying. The text is selected: press Ctrl+C (⌘C on a Mac), "
              "or on a phone press and hold it, then choose Copy.",
        "ar": "لم يسمح هذا المتصفح بالنسخ. النص محدّد: اضغط Ctrl+C (أو ⌘C على Mac)، "
              "أو على الهاتف المس النص مطولًا ثم اختر «نسخ».",
    },
    "common.ui.messages_count.zero": {
        "ar": "لا رسائل",
        "en": "{n} msgs",
    },
    "common.ui.messages_count.one": {
        "ar": "رسالة واحدة",
        "en": "1 msg",
    },
    "common.ui.messages_count.two": {
        "ar": "رسالتان",
        "en": "{n} msgs",
    },
    "common.ui.messages_count.few": {
        "ar": "{n} رسائل",
        "en": "{n} msgs",
    },
    "common.ui.messages_count.many": {
        "ar": "{n} رسالة",
        "en": "{n} msgs",
    },
    "common.ui.messages_count.other": {
        "ar": "{n} رسالة",
        "en": "{n} msgs",
    },
    "common.ui.days.zero": {
        "ar": "{n} يوم",
        "en": "{n} days",
    },
    "common.ui.days.one": {
        "ar": "يوم واحد",
        "en": "1 day",
    },
    "common.ui.days.two": {
        "ar": "يومان",
        "en": "{n} days",
    },
    "common.ui.days.few": {
        "ar": "{n} أيام",
        "en": "{n} days",
    },
    "common.ui.days.many": {
        "ar": "{n} يومًا",
        "en": "{n} days",
    },
    "common.ui.days.other": {
        "ar": "{n} يوم",
        "en": "{n} days",
    },
    "common.ui.chars.zero": {
        "ar": "لا أحرف",
        "en": "{n} chars",
    },
    "common.ui.chars.one": {
        "ar": "حرف واحد",
        "en": "1 char",
    },
    "common.ui.chars.two": {
        "ar": "حرفان",
        "en": "{n} chars",
    },
    "common.ui.chars.few": {
        "ar": "{n} أحرف",
        "en": "{n} chars",
    },
    "common.ui.chars.many": {
        "ar": "{n} حرفًا",
        "en": "{n} chars",
    },
    "common.ui.chars.other": {
        "ar": "{n} حرف",
        "en": "{n} chars",
    },
    "common.ui.tokens.zero": {
        "ar": "لا رموز",
        "en": "{n} tokens",
    },
    "common.ui.tokens.one": {
        "ar": "رمز واحد",
        "en": "1 token",
    },
    "common.ui.tokens.two": {
        "ar": "رمزان",
        "en": "{n} tokens",
    },
    "common.ui.tokens.few": {
        "ar": "{n} رموز",
        "en": "{n} tokens",
    },
    "common.ui.tokens.many": {
        "ar": "{n} رمزًا",
        "en": "{n} tokens",
    },
    "common.ui.tokens.other": {
        "ar": "{n} رمز",
        "en": "{n} tokens",
    },
    "login.page_title": {
        "ar": "كاظمه — تسجيل الدخول",
        "en": "Kazma — Login",
    },
    "login.secret_placeholder": {
        "ar": "قيمة KAZMA_SECRET",
        "en": "KAZMA_SECRET value",
    },
    "login.busy": {
        "en": "Sign-in is busy. Try again in a moment.",
        "ar": "تسجيل الدخول مشغول الآن. حاول مرة أخرى بعد لحظات.",
    },
    "login.failed": {
        "ar": "فشل تسجيل الدخول",
        "en": "Login failed",
    },
    "login.network_error": {
        "ar": "خطأ في الشبكة — حاول مرة أخرى",
        "en": "Network error — try again",
    },
    "mcp.command_hint": {
        "ar": "الصق أمر <strong>التشغيل</strong> (عادةً <code>npx -y &lt;pkg&gt;</code>)، لا <code>npm install</code>. كثير من الوثائق تذكر <code>npm install</code> — وتحوّله كاظمه تلقائيًا إلى <code>npx -y</code>.",
        "en": "Paste the <strong>run</strong> command (usually <code>npx -y &lt;pkg&gt;</code>), not <code>npm install</code>. Common docs say <code>npm install</code> — Kazma auto-rewrites that to <code>npx -y</code>.",
    },
    "mcp.bearer_placeholder": {
        "ar": "رمز bearer اختياري",
        "en": "optional bearer token",
    },
    "mcp.env_value_placeholder": {
        "ar": "القيمة",
        "en": "value",
    },
    "mcp.add_variable": {
        "ar": "+ إضافة متغير",
        "en": "+ Add variable",
    },
    "mcp.env_hint": {
        "ar": "تحتاج معظم خوادم MCP إلى مفتاح API — راجع وثائق الخادم لمعرفة اسم متغير البيئة.",
        "en": "Most MCP servers need an API key — check the server's docs for the env var name.",
    },
    "mcp.validating": {
        "ar": "جارٍ التحقق…",
        "en": "Validating…",
    },
    "mcp.ui.name_required": {
        "ar": "اسم الخادم مطلوب.",
        "en": "Server name is required.",
    },
    "mcp.ui.command_required": {
        "ar": "الأمر مطلوب لنقل stdio.",
        "en": "Command is required for stdio transport.",
    },
    "mcp.ui.zero_tools": {
        "ar": "اتصل الخادم لكنه لم يعرض أي أداة. يعني هذا عادةً أن اسم الحزمة خاطئ أو أن الخادم فشل في التهيئة. لن يُحفظ.",
        "en": "Server connected but exposed 0 tools. This usually means the package name is wrong or the server failed to initialise. Not saving.",
    },
    "mcp.ui.zero_tools_toast": {
        "ar": "لا أدوات — لم يُحفظ الخادم",
        "en": "0 tools — server not saved",
    },
    "mcp.ui.validate_failed": {
        "ar": "تعذّر التحقق من الخادم: {error}",
        "en": "Could not validate server: {error}",
    },
    "mcp.ui.save_failed_unknown": {
        "ar": "فشل الحفظ (سبب غير معروف)",
        "en": "Save failed (unknown reason)",
    },
    "mcp.ui.save_failed": {
        "ar": "فشل الحفظ: {error}",
        "en": "Save failed: {error}",
    },
    "mcp.cat_ai": {
        "ar": "الذكاء الاصطناعي",
        "en": "AI",
    },
    "mcp.cat_arabic": {
        "ar": "العربية",
        "en": "Arabic",
    },
    "mcp.cat_code": {
        "ar": "البرمجة",
        "en": "Code",
    },
    "mcp.cat_communication": {
        "ar": "التواصل",
        "en": "Communication",
    },
    "mcp.cat_data": {
        "ar": "البيانات",
        "en": "Data",
    },
    "mcp.cat_database": {
        "ar": "قواعد البيانات",
        "en": "Databases",
    },
    "mcp.cat_devops": {
        "ar": "التشغيل والنشر",
        "en": "DevOps",
    },
    "mcp.cat_filesystem": {
        "ar": "الملفات",
        "en": "Files",
    },
    "mcp.cat_finance": {
        "ar": "المال",
        "en": "Finance",
    },
    "mcp.cat_media": {
        "ar": "الوسائط",
        "en": "Media",
    },
    "mcp.cat_productivity": {
        "ar": "الإنتاجية",
        "en": "Productivity",
    },
    "mcp.cat_web": {
        "ar": "الويب",
        "en": "Web",
    },
    "mcp.cat_general": {
        "ar": "عام",
        "en": "General",
    },
    "replay.chat_unavailable": {
        "ar": "السفر عبر الزمن غير متاح على هذا التثبيت: لم يبدأ مسجّل اللقطات (سجل الخادم يذكر السبب).",
        "en": "Time travel is unavailable on this install: the snapshot recorder did not start (the server log says why).",
    },
    "replay.chat_no_steps": {
        "ar": "لم تُحفظ أي خطوة من هذه المحادثة بعد: تُحفظ خطوة كلما عمل الوكيل على خطوة.",
        "en": "No steps of this chat have been saved yet: a step is saved each time the agent works through one.",
    },
    "replay.chat_page_note": {
        "ar": "هنا تستعيد صفحة السفر عبر الزمن الخطوات وتفرّع منها وتقارن بينها؛ أما `/{command} <step>` كأمر محادثة فيعمل في تيليجرام وديسكورد وسلاك.",
        "en": "Here, the Time Travel page restores, branches and compares steps; `/{command} <step>` as a chat command works on Telegram, Discord and Slack.",
    },
    "replay.chat_open_link": {
        "ar": "[افتح هذه المحادثة في السفر عبر الزمن]({link}) لقراءة أي خطوة، ثم استعادة المحادثة إليها أو تفريع محادثة جديدة منها.",
        "en": "[Open this chat in Time Travel]({link}) to read any step, then restore the chat to it or branch a new chat from it.",
    },
    "replay.chat_store_unreadable": {
        "ar": "تعذّرت قراءة الخطوات المحفوظة لهذه المحادثة: مخزن اللقطات غير مقروء (سجل الخادم يذكر السبب).",
        "en": "Could not read this chat's saved steps: the snapshot store is unreadable (the server log says why).",
    },
    "replay.chat_steps.zero": {
        "ar": "ليس لهذه المحادثة خطوات محفوظة.",
        "en": "This chat has no saved steps.",
    },
    "replay.chat_steps.one": {
        "ar": "لهذه المحادثة خطوة محفوظة واحدة، من {when}.",
        "en": "This chat has 1 saved step, from {when}.",
    },
    "replay.chat_steps.two": {
        "ar": "لهذه المحادثة خطوتان محفوظتان، آخرهما من {when}.",
        "en": "This chat has {n} saved steps, the latest from {when}.",
    },
    "replay.chat_steps.few": {
        "ar": "لهذه المحادثة {n} خطوات محفوظة، آخرها من {when}.",
        "en": "This chat has {n} saved steps, the latest from {when}.",
    },
    "replay.chat_steps.many": {
        "ar": "لهذه المحادثة {n} خطوة محفوظة، آخرها من {when}.",
        "en": "This chat has {n} saved steps, the latest from {when}.",
    },
    "replay.chat_steps.other": {
        "ar": "لهذه المحادثة {n} خطوة محفوظة، آخرها من {when}.",
        "en": "This chat has {n} saved steps, the latest from {when}.",
    },
    "replay.chat_cleared.zero": {
        "ar": "لم تكن لهذه المحادثة خطوات محفوظة لحذفها.",
        "en": "This chat had no saved steps to delete.",
    },
    "replay.chat_cleared.one": {
        "ar": "حُذفت خطوة محفوظة واحدة من هذه المحادثة.",
        "en": "Deleted 1 saved step of this chat.",
    },
    "replay.chat_cleared.two": {
        "ar": "حُذفت خطوتان محفوظتان من هذه المحادثة.",
        "en": "Deleted {n} saved steps of this chat.",
    },
    "replay.chat_cleared.few": {
        "ar": "حُذفت {n} خطوات محفوظة من هذه المحادثة.",
        "en": "Deleted {n} saved steps of this chat.",
    },
    "replay.chat_cleared.many": {
        "ar": "حُذفت {n} خطوة محفوظة من هذه المحادثة.",
        "en": "Deleted {n} saved steps of this chat.",
    },
    "replay.chat_cleared.other": {
        "ar": "حُذفت {n} خطوة محفوظة من هذه المحادثة.",
        "en": "Deleted {n} saved steps of this chat.",
    },
    "replay.turn_after_restore": {
        "ar": "استُعيدت هذه المحادثة أثناء تجهيز رسالتك، فلم تُرسل إلى الوكيل. أرسلها مرة أخرى.",
        "en": "This chat was restored while your message was being prepared, so it was not sent to the agent. Send it again.",
    },
    "replay.fork_title": {
        "ar": "تفريع من {title} (الدور {turn})",
        "en": "Fork of {title} (turn {turn})",
    },
    "replay.fork_untitled": {
        "ar": "هذه المحادثة",
        "en": "this chat",
    },
    "replay.turn_n": {
        "ar": "الدور {turn}",
        "en": "Turn {turn}",
    },
    "replay.turn_earlier": {
        "ar": "خطوات سابقة",
        "en": "Earlier steps",
    },
    "replay.step_n": {
        "ar": "الخطوة {step}",
        "en": "Step {step}",
    },
    "replay.step_label": {
        "ar": "الدور {turn}، الخطوة {step}",
        "en": "Turn {turn}, step {step}",
    },
    "replay.step_truncated": {
        "ar": "أكبر من أن تُستعاد",
        "en": "Too large to restore",
    },
    "replay.store_unavailable": {
        "ar": "تعذّرت قراءة الخطوات المحفوظة. سجل الخادم يذكر السبب.",
        "en": "The saved steps could not be read. The server log says why.",
    },
    "replay.load_error": {
        "ar": "تعذّر تحميل الخطوات (HTTP {status}).",
        "en": "Could not load the steps (HTTP {status}).",
    },
    "replay.refused_turn_running": {
        "ar": "يجري دور في هذه المحادثة. استعدها حين ينتهي.",
        "en": "A turn is running in this chat. Restore it when the turn ends.",
    },
    "replay.refused_approval_pending": {
        "ar": "طلب موافقة ينتظر في هذه المحادثة ({tools}). وافق عليه أو ارفضه أولًا.",
        "en": "An approval is waiting in this chat ({tools}). Approve or deny it first.",
    },
    "replay.refused_not_found": {
        "ar": "لم تعد هذه الخطوة موجودة. أعد تحميل القائمة.",
        "en": "This step no longer exists. Reload the list.",
    },
    "replay.refused_truncated": {
        "ar": "كانت هذه الخطوة أكبر من أن تُحفظ كاملة: يمكن قراءتها، لا استعادتها ولا التفريع منها.",
        "en": "This step was too large to keep whole: it can be read, not restored or forked.",
    },
    # A fork is a new chat, and the card that asks before an outside action
    # with an unknown outcome runs again is bound to this one (review-6 L6).
    # The refusal says which answers settle it and offers the settle card
    # (chat.settle_*; review 7, R7-2 and R7-2b).
    "replay.refused_effect_unknown": {
        "ar": "شيء أرسلته هذه المحادثة خارج كاظمه ربما تم وربما لم يتم، ولم يحسمه أحد بعد "
              "(أو تعذّرت قراءة ذلك الآن)، فلم يُنشأ فرع. تحقّق منه حيث أُرسل، ثم احسمه في بطاقته: «تم إرساله» "
              "أو «تخطَّ» يحسمه، وكذلك «أرسله مرة أخرى» في بطاقته حين يُطلب مرة أخرى في المحادثة. "
              "ثم أنشئ الفرع.",
        "en": "Something this chat sent outside Kazma may or may not have happened, and nobody has settled it yet "
              "(or that could not be read just now), so nothing was forked. Check it where it was sent, then "
              "settle it on its card: “It went out” or “Skip” settles it, and so does “Send it again” on its "
              "card when it is asked for again in the chat. Then fork.",
    },
    "replay.refused_memory_ledger": {
        "ar": "تعذّر نسخ ما تُبقيه هذه المحادثة خارج الذاكرة إلى الفرع، فلم يُنشأ شيء. سجل الخادم يذكر السبب.",
        "en": "What this chat keeps out of memory could not be copied to the fork, so nothing was forked. The server log says why.",
    },
    "replay.refused_thread_record": {
        "ar": "تعذّرت قراءة مكان هذه المحادثة أو تسجيله، فلم يتغيّر شيء. سجل الخادم يذكر السبب.",
        "en": "Where this chat lives could not be read or recorded, so nothing was changed. The server log says why.",
    },
    "replay.refused_no_space": {
        "ar": "هذا الطلب غير مرتبط بمساحة، فلم يُنشأ فرع.",
        "en": "This request is not tied to a space, so nothing was forked.",
    },
    # A shared space's chat is restored or forked by its opener or an owner.
    "replay.refused_not_your_chat": {
        "ar": "لا يستعيد هذه المحادثة أو يفرّعها أو يحذف خطواتها إلا من بدأها، أو مالك هذه المساحة.",
        "en": "Only the person who started this chat, or an owner of this space, can restore it, fork it or delete its steps.",
    },
    "replay.refused_identity": {
        "ar": "تعذّرت الآن معرفة صاحب هذه المحادثة، فلم يتغيّر شيء. حاول بعد قليل.",
        "en": "Whose chat this is could not be read right now, so nothing was changed. Try again in a moment.",
    },
    "replay.fork_open": {
        "ar": "افتح المحادثة الجديدة",
        "en": "Open the new chat",
    },
    "replay.about_not_undone": {
        "ar": "لا تتراجع الاستعادة عن العالم: تبقى الملفات التي كتبها الوكيل والأوامر التي نفّذها والرسائل والمنشورات التي أرسلها كما هي.",
        "en": "A restore does not undo the world: files the agent wrote, commands it ran, and messages and posts it sent stay done.",
    },
    "skills.marketplace_search": {
        "ar": "ابحث في سوق المهارات",
        "en": "Search the skills marketplace",
    },
    "mcp.env_name_label": {
        "ar": "اسم المتغير",
        "en": "Variable name",
    },
    "mcp.env_value_label": {
        "ar": "قيمة المتغير",
        "en": "Variable value",
    },
}
