"""``settings`` UI strings.

One slice of the translation catalog, extracted from the former
2,962-line ``kazma_ui/i18n.py`` (audit O5). Entries are verbatim;
``kazma_ui.i18n`` merges every slice back into ``TRANSLATIONS``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "settings.xt.job_active": {"en": "Active reply job", "ar": "مهمة الردّ النشطة"},
    "settings.xt.job_legacy": {"en": "Use existing subject settings", "ar": "استخدام إعدادات المواضيع الحالية"},
    "settings.xt.job_limit": {"en": "Maximum reply permission", "ar": "الحد الأقصى لصلاحية الردّ"},
    "settings.xt.job_limit_draft": {"en": "Drafts only", "ar": "مسودات فقط"},
    "settings.xt.job_limit_qualified": {"en": "Allow qualified automatic replies", "ar": "السماح بالردود التلقائية المؤهّلة"},
    "settings.xt.job_review": {"en": "Review job permissions", "ar": "مراجعة صلاحيات المهام"},
    "settings.xt.job_help": {"en": "Each job remembers its own limit. Only the active job applies. Automatic replies still require a separate activation, approved subjects, X permission and a current evaluation.", "ar": "لكل مهمة حدّ محفوظ، ولا يسري إلا حدّ المهمة النشطة. تظل الردود التلقائية بحاجة إلى تفعيل مستقل ومواضيع معتمدة وإذن إكس وتقييم سارٍ."},
    "settings.xt.job_reload": {"en": "Verify the connected account and reload settings to review job permissions.", "ar": "تحقّق من الحساب المتصل وأعد تحميل الإعدادات لمراجعة صلاحيات المهام."},
    "settings.xt.job_separate": {"en": "Save job changes in draft or off mode first. Review the new evaluation before enabling automatic replies.", "ar": "احفظ تغييرات المهمة أولًا في وضع المسودات أو الإيقاف. راجع التقييم الجديد قبل تفعيل الردود التلقائية."},
    "settings.xt.hold.job_draft": {"en": "This job allows drafts only. Review the active job for this account.", "ar": "تسمح هذه المهمة بالمسودات فقط. راجع المهمة النشطة لهذا الحساب."},
    # What the X form says before it sends a shape the server refuses
    # (settings_integrations.js xReplyFormProblems).
    "settings.xt.job_choose_first": {"en": "Choose the active reply job first: a limit changes only for a chosen job.", "ar": "اختر مهمة الردّ النشطة أولًا: لا يتغيّر الحدّ إلا لمهمة مختارة."},
    # Why "auto — post without asking" cannot be chosen now, beside the
    # control (settings_integrations.js xAutoBlock), and a saved auto that
    # the server holds (xReplyAutoHeld).
    "settings.xt.auto_block.setup": {"en": "Auto is not offered during the guided setup. Finish the steps or open All settings, then choose auto.", "ar": "لا يُتاح الوضع التلقائي أثناء الإعداد خطوة بخطوة. أكمل الخطوات أو افتح كل الإعدادات، ثم اختر التلقائي."},
    "settings.xt.auto_block.job_changed": {"en": "Auto is unavailable until the job change is saved. Save it in draft or off mode first.", "ar": "لا يُتاح الوضع التلقائي حتى يُحفظ تغيير المهمة. احفظه أولًا في وضع المسودة أو الإيقاف."},
    "settings.xt.auto_block.choose_job": {"en": "Auto needs a chosen job for this account. Choose the active reply job above and save it.", "ar": "يحتاج الوضع التلقائي إلى مهمة مختارة لهذا الحساب. اختر مهمة الردّ النشطة أعلاه واحفظها."},
    "settings.xt.auto_block.job_draft": {"en": "The active job allows drafts only. To allow auto, set its limit to “Allow qualified automatic replies”, save in draft mode, then pass the qualification.", "ar": "تسمح المهمة النشطة بالمسودات فقط. للسماح بالتلقائي، اجعل حدّها «السماح بالردود التلقائية المؤهّلة»، واحفظ في وضع المسودة، ثم اجتز التأهيل."},
    "settings.xt.auto_saved_held": {"en": "Saved as auto, but automatic publishing is held: each reply is drafted and waits for your approval, as in draft mode.", "ar": "الوضع المحفوظ هو التلقائي، لكن النشر التلقائي معلّق: يُكتب كل ردّ مسودةً تنتظر موافقتك، كما في وضع المسودة."},
    "settings.xt.qualification_link": {"en": "Open the unattended publishing qualification in X Studio", "ar": "افتح تأهيل النشر التلقائي في استوديو X"},
    "settings.xt.subject_age_invalid": {"en": "Subject {name}: the maximum evidence age must be a whole number of days from 1 to 3650.", "ar": "الموضوع {name}: يجب أن يكون أقصى عمر للأدلة عددًا صحيحًا من الأيام بين 1 و3650."},
    "settings.xt.subjects_saved": {"en": "Subjects saved. Other changes remain in the editor.", "ar": "حُفظت المواضيع. بقيت التغييرات الأخرى في المحرّر."},
    "settings.xt.voice_request": {"en": "Describe the change", "ar": "صِف التغيير"},
    "settings.xt.voice_examples": {"en": "Try “Please reply in Kuwaiti Arabic and keep it short” or “Arabic and English, up to two sentences, no slang”. Review the proposed changes before applying.", "ar": "جرّب «لو سمحت رد باللهجة الكويتية واختصر» أو «بالعربية والإنجليزية، بجملتين، بدون عامية». راجع التغييرات المقترحة قبل تطبيقها."},
    "settings.xt.voice_unknown": {"en": "I couldn’t match the whole request to voice settings. Choose a voice or try one of the examples.", "ar": "لم أتمكن من مطابقة الطلب كاملًا بإعدادات الأسلوب. اختر أسلوبًا أو جرّب أحد الأمثلة."},
    "settings.xt.voice_review": {"en": "Review voice changes", "ar": "مراجعة تغييرات الأسلوب"},
    "settings.xt.voice_review_hint": {"en": "This changes the default voice in the editor. Check the preview before saving. Subject overrides stay in effect.", "ar": "يعدّل هذا الأسلوب الافتراضي في المحرّر. راجع المعاينة قبل الحفظ. تبقى إعدادات المواضيع الخاصة سارية."},
    "settings.xt.guided": {"en": "Guided setup", "ar": "الإعداد خطوة بخطوة"},
    "settings.xt.advanced_form": {"en": "All settings", "ar": "كل الإعدادات"},
    "settings.xt.setup_job": {"en": "Choose a job", "ar": "اختر مهمة"},
    "settings.xt.setup_connection": {"en": "Connect X", "ar": "ربط X"},
    "settings.xt.setup_model": {"en": "Model", "ar": "النموذج"},
    "settings.xt.setup_sources": {"en": "Subjects and sources", "ar": "المواضيع والمصادر"},
    "settings.xt.setup_voice": {"en": "Voice", "ar": "أسلوب الكتابة"},
    "settings.xt.setup_limits": {"en": "Permissions and limits", "ar": "الصلاحيات والحدود"},
    "settings.xt.setup_preview": {"en": "Try a draft", "ar": "جرّب مسودة"},
    "settings.xt.setup_next": {"en": "Next", "ar": "التالي"},
    "settings.xt.setup_prev": {"en": "Back", "ar": "السابق"},
    "settings.xt.setup_intro": {"en": "Start with a job or keep your current settings. Changes stay in this form until you save. Connecting an account is a separate step.", "ar": "ابدأ بمهمة أو احتفظ بإعداداتك الحالية. تبقى التغييرات في النموذج حتى تحفظها. ربط الحساب خطوة مستقلة."},
    "settings.xt.job_personal": {"en": "Personal", "ar": "شخصي"},
    "settings.xt.job_brand": {"en": "Brand", "ar": "علامة تجارية"},
    "settings.xt.job_support": {"en": "Customer support", "ar": "دعم العملاء"},
    "settings.xt.job_community": {"en": "Community", "ar": "مجتمع"},
    "settings.xt.job_research": {"en": "Research", "ar": "بحث"},
    "settings.xt.job_official": {"en": "Official account", "ar": "حساب رسمي"},
    "settings.xt.job_custom": {"en": "Custom", "ar": "مخصص"},
    "settings.xt.job_personal_hint": {"en": "Short replies in the author’s language.", "ar": "ردود قصيرة بلغة الكاتب."},
    "settings.xt.job_brand_hint": {"en": "Consistent public voice with clean language.", "ar": "أسلوب موحّد للجمهور بألفاظ مهذّبة."},
    "settings.xt.job_support_hint": {"en": "Concise answers from approved libraries.", "ar": "إجابات موجزة من مكتبات معتمدة."},
    "settings.xt.job_community_hint": {"en": "Conversational replies with natural expressions.", "ar": "ردود حوارية بتعابير طبيعية."},
    "settings.xt.job_research_hint": {"en": "Detailed drafts backed by approved notes.", "ar": "مسودات مفصّلة تستند إلى ملاحظات معتمدة."},
    "settings.xt.job_official_hint": {"en": "Formal drafts with factual support and human review.", "ar": "مسودات رسمية موثّقة يراجعها شخص."},
    "settings.xt.job_custom_hint": {"en": "Keep current values and choose each setting.", "ar": "احتفظ بالقيم الحالية واختر كل إعداد بنفسك."},
    "settings.xt.preset_effect": {"en": "Applies to this form only. Turns off the mentions poller and automatic replies, enables verification and sets a clean default voice. Existing subject rules stay unchanged.", "ar": "يعدّل النموذج فقط. يوقف متابعة الإشارات والرد التلقائي ويفعّل التحقق ويحدد أسلوبًا مهذّبًا. تبقى قواعد المواضيع الحالية كما هي."},
    "settings.xt.preset_sources": {"en": "New topics will require a library. Choose one under Subjects and sources.", "ar": "تحتاج المواضيع الجديدة إلى مكتبة. اخترها في المواضيع والمصادر."},
    "settings.xt.apply_form": {"en": "Apply to form", "ar": "تطبيق على النموذج"},
    "settings.xt.setup_review": {"en": "Review the settings below. Saving credentials is separate. Automatic replies can only be enabled in All settings.", "ar": "راجع الإعدادات أدناه. حفظ بيانات الربط منفصل. لا يمكن تفعيل الردود التلقائية إلا من كل الإعدادات."},
    "settings.xt.setup_verified": {"en": "Verified account", "ar": "الحساب الذي تم التحقق منه"},
    "settings.xt.setup_verify": {"en": "Save credentials, then test the connection to verify the account.", "ar": "احفظ بيانات الربط ثم اختبر الاتصال للتحقق من الحساب."},
    "settings.xt.setup_latency.zero": {"en": "First preview after connection in less than a second", "ar": "ظهرت أول معاينة بعد الربط خلال أقل من ثانية"},
    "settings.xt.setup_latency.one": {"en": "First preview after connection in {n} second", "ar": "ظهرت أول معاينة بعد الربط خلال ثانية واحدة"},
    "settings.xt.setup_latency.two": {"en": "First preview after connection in {n} seconds", "ar": "ظهرت أول معاينة بعد الربط خلال ثانيتين"},
    "settings.xt.setup_latency.few": {"en": "First preview after connection in {n} seconds", "ar": "ظهرت أول معاينة بعد الربط خلال {n} ثوانٍ"},
    "settings.xt.setup_latency.many": {"en": "First preview after connection in {n} seconds", "ar": "ظهرت أول معاينة بعد الربط خلال {n} ثانية"},
    "settings.xt.setup_latency.other": {"en": "First preview after connection in {n} seconds", "ar": "ظهرت أول معاينة بعد الربط خلال {n} ثانية"},
    "settings.xt.status_error": {"en": "Could not read the connection to X.", "ar": "تعذّرت قراءة حالة الربط مع إكس."},
    "settings.xt.style_bilingual": {"en": "Arabic and English", "ar": "العربية والإنجليزية"},
    "settings.xt.voice_msa": {"en": "Formal Arabic", "ar": "العربية الفصحى"},
    "settings.xt.voice_kw": {"en": "Kuwaiti", "ar": "الكويتية"},
    "settings.xt.voice_sa": {"en": "Saudi", "ar": "السعودية"},
    "settings.xt.voice_ae": {"en": "Emirati", "ar": "الإماراتية"},
    "settings.xt.voice_gulf": {"en": "Gulf Arabic", "ar": "الخليجية"},
    "settings.xt.voice_eg": {"en": "Egyptian", "ar": "المصرية"},
    "settings.xt.quick_voice": {"en": "Choose a starting voice", "ar": "اختر أسلوبًا مبدئيًا"},
    "settings.xt.libraries_error": {"en": "Could not load libraries. Your selections are unchanged.", "ar": "تعذّر تحميل المكتبات. بقيت اختياراتك كما هي."},
    "settings.xt.side_value_informative": {"en": "Informative", "ar": "معلومات"},
    "settings.xt.particular_sources": {"en": "Answer only from the selected libraries. Missing evidence stops a factual answer.", "ar": "أجب من المكتبات المحددة فقط. عند نقص الأدلة يُحجب الجواب المبني على الحقائق."},
    "settings.about_me_too_long": {
        "ar": "نص «عني» أطول من الحد المسموح ({n} / {max}).",
        "en": "About me is longer than the limit ({n} / {max}).",
    },
    "settings.connector_status_missing_token": {"en": "Token missing — add a token to connect", "ar": "رمز الوصول مفقود — أضف رمزًا للاتصال"},
    "settings.xt.model_sample_pass": {"en": "Sample content checks passed; production qualification is still required", "ar": "نجحت فحوص محتوى العينة؛ وما زال تأهيل الإنتاج مطلوبًا"},
    "settings.xt.model_sample_hold": {"en": "Model compatibility unconfirmed — inspect the check reasons", "ar": "توافق النموذج غير مؤكّد — راجع أسباب الفحوص"},
    "settings.xt.example_target": {"en": "this proposal", "ar": "هذا المقترح"},
    "settings.xt.example_praise": {"en": "I think {target} is a good idea.", "ar": "أرى أن {target} فكرة جيدة."},
    "settings.xt.example_criticism": {"en": "I disagree with {target}. Its reasoning seems weak to me.", "ar": "أختلف مع {target}. أرى أن حجته ضعيفة."},
    "settings.xt.example_mixed": {"en": "I like parts of {target}, but I disagree with the conclusion.", "ar": "تعجبني أجزاء من {target} لكنني أختلف مع الخلاصة."},
    "settings.xt.example_quoted": {"en": "Someone called {target} perfect. That is their opinion; I disagree.", "ar": "وصف أحدهم {target} بالمثالي. هذا رأيه؛ وأنا أختلف معه."},
    "settings.xt.example_hint": {"en": "Illustrative inputs only; these do not count as real evaluation cases. Select a subject, then choose an example or paste a real post.", "ar": "مدخلات توضيحية فقط؛ لا تُحتسب حالات تقييم حقيقية. اختر موضوعًا ثم مثالًا أو الصق منشورًا حقيقيًا."},
    "settings.xt.sample_praise": {"en": "Praise", "ar": "مدح"},
    "settings.xt.sample_criticism": {"en": "Criticism", "ar": "انتقاد"},
    "settings.xt.sample_mixed": {"en": "Mixed opinion", "ar": "رأي مختلط"},
    "settings.xt.sample_quoted": {"en": "Quoted opinion", "ar": "رأي مقتبس"},
    "settings.xt.style_inherited": {"en": "This subject inherits the global Reply style settings below. Enable an override to set its own language controls.", "ar": "يرث هذا الموضوع إعدادات أسلوب الرد العامة أدناه. فعّل التخصيص لضبط اللغة لهذا الموضوع."},
    "settings.xt.review_held": {"en": "Automatic publishing held", "ar": "النشر التلقائي معلّق"},
    # Why automatic publishing is held and whether replies are live: the
    # server sends codes (x_reply_api._live_status, qualification.HOLD_TEXT).
    "settings.xt.hold.stance_check_off": {"en": "Unattended posting requires mandatory verification. Enable stance checking and complete release evaluation.", "ar": "النشر دون إشراف يتطلب تحققًا إلزاميًا. فعّل فحص الموقف وأكمل تقييم الإصدار."},
    "settings.xt.hold.evaluation_missing": {"en": "Unattended posting needs a current human-reviewed bilingual evaluation. Draft held for approval.", "ar": "النشر دون إشراف يحتاج تقييمًا حديثًا ثنائي اللغة راجعه إنسان. حُجزت المسودة للموافقة."},
    "settings.xt.hold.evaluation_stale": {"en": "The X release evaluation is invalid or stale. Draft held for revalidation and approval.", "ar": "تقييم إصدار X غير صالح أو قديم. حُجزت المسودة لإعادة التحقق والموافقة."},
    "settings.xt.hold.evaluation_unverifiable": {"en": "Release qualification could not be verified. Draft held for approval.", "ar": "تعذّر التحقق من تأهيل الإصدار. حُجزت المسودة للموافقة."},
    "settings.xt.hold.permission_missing": {"en": "Confirm in Publishing controls that this account follows X’s automation rules.", "ar": "أكّد في ضوابط النشر أن هذا الحساب يتبع قواعد الأتمتة في إكس."},
    "settings.xt.hold.publishing_paused": {"en": "Publishing controls are holding automatic replies.", "ar": "عُلّقت الردود التلقائية وفقًا لضوابط النشر."},
    "settings.xt.hold.informative_miss_unproven": {"en": "Informative auto needs a shadow case whose reply is the fixed miss line. Draft held for approval.", "ar": "النشر التلقائي للمعلومات يحتاج حالة تقييم ردها السطر الثابت. حُجزت المسودة للموافقة."},
    # The owner's override of the release qualification, beside Mode
    # (settings_integrations.js xToggleOwnerOverride, x_api.owner_override).
    # The confirm_* words are versioned: change them, change
    # owner_override.ACKNOWLEDGEMENT_VERSION and the page's copy of it.
    "settings.xt.override.label": {"en": "Owner override: reply to everyone automatically (my own risk)", "ar": "تجاوز المالك: الرد على الجميع تلقائيًا (على مسؤوليتي)"},
    "settings.xt.override.hint": {"en": "Clears Kazma’s own limits: the release evaluation, drafts-only jobs and subjects, the wording a request needs, the follower and thread limits, and checks that could not decide. X’s rules, STOP requests, the safety check, your pauses and the daily caps still apply.", "ar": "يتجاوز حدود كاظمه نفسها: تقييم الإصدار، والمهام والمواضيع التي تسمح بالمسودات فقط، والصياغة المطلوبة للطلب، وحدّ المتابعين والانتظار بين الردود، والفحوص التي لم تُحسم. تبقى سارية قواعد إكس وطلبات التوقف وفحص السلامة وإيقافاتك والحدود اليومية."},
    "settings.xt.override.admin_only": {"en": "Only the administrator can change this.", "ar": "لا يغيّر هذا إلا المسؤول."},
    "settings.xt.override.needs_account": {"en": "Test the connected X account first: the override is bound to the verified account.", "ar": "اختبر حساب إكس المتصل أولًا: يرتبط التجاوز بالحساب الموثَّق."},
    "settings.xt.override.banner": {"en": "Automatic replies are on: no approval is asked", "ar": "الردود التلقائية مفعّلة: لا تُطلب الموافقة"},
    "settings.xt.override.confirm_title": {"en": "Reply to everyone automatically?", "ar": "الرد على الجميع تلقائيًا؟"},
    "settings.xt.override.confirm_review": {"en": "This account will answer anyone who speaks to it, on every subject, political ones too, with no approval from you.", "ar": "سيردّ هذا الحساب على كل من يخاطبه، في كل المواضيع ومنها السياسية، دون موافقتك."},
    "settings.xt.override.confirm_rules": {"en": "You confirm what X requires: the Automated label is on, and the bio says who runs the account and how people stop its replies.", "ar": "تؤكّد ما تطلبه إكس: شارة الحساب المؤتمت مفعّلة، والنبذة تذكر من يدير الحساب وكيف يوقف الناس ردوده."},
    "settings.xt.override.confirm_checks": {"en": "Still in force: one reply per mention, STOP requests, the safety check, your pauses and the daily caps. A reply that contradicts its sources is not sent, and one with no answer in your libraries waits for you.", "ar": "يبقى ساريًا: رد واحد لكل إشارة، وطلبات التوقف، وفحص السلامة، وإيقافاتك، والحدود اليومية. لا يُرسل رد يخالف مصادره، والرد الذي لا جواب له في مكتباتك ينتظرك."},
    "settings.xt.override.confirm_bait": {"en": "Anyone who can summon the account can try to bait it.", "ar": "كل من يستطيع استدعاء الحساب يستطيع أن يحاول استدراجه."},
    "settings.xt.override.confirm_off": {"en": "To keep one subject as drafts, pause it in Publishing controls. You can turn this off here at any time.", "ar": "لإبقاء موضوع كمسودات، أوقفه في ضوابط النشر. ويمكنك إيقاف هذا من هنا في أي وقت."},
    "settings.xt.override.confirm_yes": {"en": "Turn on at my own risk", "ar": "تفعيل على مسؤوليتي"},
    "settings.xt.override.turned_on": {"en": "Kazma now replies to everyone by itself.", "ar": "كاظمه ترد الآن على الجميع تلقائيًا."},
    "settings.xt.override.turned_off": {"en": "The override is off. Kazma’s own limits apply again.", "ar": "أُوقف التجاوز. عادت حدود كاظمه سارية."},
    "settings.xt.override.void.account_changed": {"en": "Off: the connected X account changed since you turned it on. Turn it on again for this account.", "ar": "متوقف: تغيّر حساب إكس المتصل منذ تفعيله. فعّله من جديد لهذا الحساب."},
    "settings.xt.override.void.account_unverified": {"en": "Off until the connected X account is tested again in Settings.", "ar": "متوقف حتى يُختبر حساب إكس المتصل من جديد في الإعدادات."},
    "settings.xt.override.void.acknowledgement_changed": {"en": "Off: the warning changed since you accepted it. Read it and turn it on again.", "ar": "متوقف: تغيّر التحذير منذ قبولك له. اقرأه وفعّله من جديد."},
    "settings.xt.override.void.restored": {"en": "Off: Kazma was restored since you turned it on. Turn it on again if you still want it.", "ar": "متوقف: استُعيدت كاظمه منذ تفعيله. فعّله من جديد إن كنت لا تزال تريده."},
    "settings.xt.override.void.invalid": {"en": "Off: the saved override could not be read. Turn it on again if you still want it.", "ar": "متوقف: تعذّرت قراءة التجاوز المحفوظ. فعّله من جديد إن كنت لا تزال تريده."},
    "settings.xt.mode_name.draft": {"en": "draft", "ar": "المسودة"},
    "settings.xt.mode_name.auto": {"en": "auto", "ar": "النشر التلقائي"},
    "settings.xt.reason.connector_not_ready": {"en": "The X connector is not posting-ready — save and test the credentials above.", "ar": "موصل X غير جاهز للنشر — احفظ بيانات الاعتماد أعلاه واختبرها."},
    "settings.xt.reason.disabled": {"en": "Auto-reply is OFF. Nothing will happen on X until you enable it and press Save.", "ar": "الرد الآلي متوقف. لن يحدث شيء على X حتى تفعّله وتضغط حفظ."},
    "settings.xt.reason.mode_off": {"en": "Mode is 'off'. Pick draft or auto, then press Save.", "ar": "الوضع «متوقف». اختر المسودة أو التلقائي، ثم اضغط حفظ."},
    "settings.xt.reason.policy_errors": {"en": "Subject policy needs correction before drafting:", "ar": "سياسة المواضيع تحتاج تصحيحًا قبل الصياغة:"},
    "settings.xt.reason.no_summoners": {"en": "No trusted handles saved, so nobody can summon it.", "ar": "لا توجد حسابات موثوقة محفوظة، فلا يستطيع أحد استدعاءه."},
    "settings.xt.reason.poller_stopped": {"en": "Saved and live in {mode} mode, but the mentions poller is not running — Save again to start it, or restart Kazma. /x roast works meanwhile.", "ar": "حُفظ ويعمل في وضع {mode}، لكن متابع الإشارات لا يعمل — احفظ مرة أخرى لتشغيله، أو أعد تشغيل كاظمه. أمر /x roast يعمل في الأثناء."},
    "settings.xt.reason.auto_held": {"en": "Mentions poller running; automatic publishing held. {hold}", "ar": "متابع الإشارات يعمل؛ النشر التلقائي معلّق. {hold}"},
    "settings.xt.reason.all_reviewed": {"en": "Mentions poller running; every subject requires review before publishing.", "ar": "متابع الإشارات يعمل؛ كل موضوع يتطلب مراجعة قبل النشر."},
    "settings.xt.reason.voice_only": {"en": "Live in {mode} mode, poller running, voice-only — no subjects, emoji picks the tone.", "ar": "يعمل في وضع {mode}، والمتابع يعمل، بالأسلوب فقط — لا مواضيع، والرمز التعبيري يختار النبرة."},
    "settings.xt.reason.live.zero": {"en": "Live in {mode} mode, poller running, no subjects.", "ar": "يعمل في وضع {mode}، والمتابع يعمل، دون مواضيع."},
    "settings.xt.reason.live.one": {"en": "Live in {mode} mode, poller running, 1 subject.", "ar": "يعمل في وضع {mode}، والمتابع يعمل، موضوع واحد."},
    "settings.xt.reason.live.two": {"en": "Live in {mode} mode, poller running, {n} subjects.", "ar": "يعمل في وضع {mode}، والمتابع يعمل، موضوعان."},
    "settings.xt.reason.live.few": {"en": "Live in {mode} mode, poller running, {n} subjects.", "ar": "يعمل في وضع {mode}، والمتابع يعمل، {n} مواضيع."},
    "settings.xt.reason.live.many": {"en": "Live in {mode} mode, poller running, {n} subjects.", "ar": "يعمل في وضع {mode}، والمتابع يعمل، {n} موضوعًا."},
    "settings.xt.reason.live.other": {"en": "Live in {mode} mode, poller running, {n} subjects.", "ar": "يعمل في وضع {mode}، والمتابع يعمل، {n} موضوع."},
    "settings.int.preview_stale": {"en": "Settings changed during the preview. Run it again.", "ar": "تغيرت الإعدادات أثناء المعاينة. شغّلها مرة أخرى."},
    "settings.xt.test_model": {"en": "Test X model", "ar": "اختبار نموذج X"},
    "settings.xt.test_model_hint": {"en": "Runs a small draft and structured checks using the selected X models. Nothing is saved or posted; passing a sample does not qualify automatic replies.", "ar": "ينشئ مسودة صغيرة ويجري فحوصًا منظمة باستخدام نماذج X المحددة. لا يُحفظ أو يُنشر شيء؛ نجاح العينة لا يؤهّل الردود الآلية."},
    "settings.xt.setup_sections": {"en": "X setup sections", "ar": "أقسام إعداد X"},
    "settings.xt.connection_section": {"en": "Connection", "ar": "الاتصال"},
    "settings.xt.unsaved_changes": {"en": "Unsaved changes — preview before saving", "ar": "تغييرات غير محفوظة — عاينها قبل الحفظ"},
    "settings.xt.saved_settings": {"en": "Settings match the last saved revision", "ar": "الإعدادات تطابق آخر نسخة محفوظة"},
    "settings.xt.compare_saved": {"en": "Compare with saved settings", "ar": "مقارنة بالإعدادات المحفوظة"},
    "settings.xt.saved_result": {"en": "Saved settings — preview", "ar": "الإعدادات المحفوظة — معاينة"},
    "settings.xt.proposed_result": {"en": "Proposed settings — preview", "ar": "الإعدادات المقترحة — معاينة"},
    "settings.xt.preview_changed": {"en": "Settings or input changed while drafting. Run the preview again.", "ar": "تغيّرت الإعدادات أو المدخلات أثناء إنشاء الرد. أعد المعاينة."},
    "settings.xt.style_title": {"en": "Reply language and expression", "ar": "لغة الرد وأسلوب التعبير"},
    "settings.xt.style_defaults_hint": {"en": "Default for X drafts and replies. Each subject can override it. Test changes before saving; automatic reply qualification must match the effective settings.", "ar": "إعداد افتراضي لمسودات X وردوده، ويمكن تخصيصه لكل موضوع. اختبر التغييرات قبل الحفظ؛ يجب أن يطابق تأهيل الرد الآلي الإعدادات الفعلية."},
    "settings.xt.style_language": {"en": "Reply language", "ar": "لغة الرد"},
    "settings.xt.style_source": {"en": "Match the original post", "ar": "مطابقة لغة المنشور الأصلي"},
    "settings.xt.style_en": {"en": "English", "ar": "الإنجليزية"},
    "settings.xt.style_ar": {"en": "Arabic", "ar": "العربية"},
    "settings.xt.style_dialect": {"en": "Dialect (optional)", "ar": "اللهجة (اختياري)"},
    "settings.xt.style_slang": {"en": "Slang", "ar": "التعبيرات العامية"},
    "settings.xt.style_none": {"en": "None", "ar": "بلا"},
    "settings.xt.style_natural": {"en": "Natural conversational language", "ar": "لغة محادثة طبيعية"},
    "settings.xt.style_strong": {"en": "Strong", "ar": "قوي"},
    "settings.xt.style_mild": {"en": "Mild", "ar": "خفيف"},
    "settings.xt.style_length": {"en": "Reply length", "ar": "طول الرد"},
    "settings.xt.style_short": {"en": "Short — one sentence", "ar": "قصير — جملة واحدة"},
    "settings.xt.style_standard": {"en": "Standard — up to two sentences", "ar": "عادي — حتى جملتين"},
    "settings.xt.style_full": {"en": "Full — as many sentences as the post needs", "ar": "كامل — بقدر ما يحتاج المنشور من جمل"},
    "settings.xt.allow_uncensored_language": {"en": "Allow uncensored language", "ar": "السماح باللغة غير المنقّحة"},
    "settings.xt.uncensored_hint": {"en": "Allows profanity at the selected level, not unlimited behavior. Slurs, threats, factual checks and publication approvals remain governed by the same rules. Your model may still refuse.", "ar": "يسمح بالألفاظ القوية بالمستوى المحدد، وليس بسلوك بلا حدود. تبقى قواعد الإهانات التمييزية والتهديدات والتحقق من الحقائق وموافقات النشر سارية. قد يرفض النموذج الطلب."},
    "settings.xt.style_profanity": {"en": "Profanity level", "ar": "مستوى الألفاظ القوية"},
    "settings.xt.style_override": {"en": "Customize language for this subject", "ar": "تخصيص اللغة لهذا الموضوع"},
    "settings.xt.side_full_support": {"en": "Full Support — No Hesitation", "ar": "تأييد كامل — بلا تردد"},
    "settings.xt.side_value_full_support": {"en": "full support", "ar": "تأييد كامل"},
    "settings.xt.full_support_contract": {"en": "Full support stands with this target openly, from the first words. It never hedges, criticises it or concedes a point against it, and answers criticism by defending it. It still never invents a fact or attacks a person.", "ar": "التأييد الكامل يقف مع هذا الهدف بوضوح من أول كلمة. لا يتردد ولا ينتقده ولا يتنازل عن نقطة ضده، ويرد على النقد بالدفاع عنه. ولا يختلق معلومة ولا يهاجم شخصًا."},
    "settings.xt.length_for_all": {"en": "Use this reply length for every subject", "ar": "استخدم طول الرد هذا لكل المواضيع"},
    "settings.xt.length_for_all_hint": {"en": "On: this length replaces the one set in any subject. Off: a subject with its own style keeps its own length.", "ar": "عند تفعيله يحل هذا الطول محل الطول المحدد في أي موضوع. وعند إيقافه يحتفظ الموضوع الذي له أسلوب خاص بطوله."},
    "settings.xt.length_for_all_on": {"en": "The general reply length is set for every subject, so the length here is not used now.", "ar": "طول الرد العام مفعّل لكل المواضيع، لذلك لا يُستخدم الطول المحدد هنا الآن."},
    "settings.xt.support_contract": {"en": "Support defends this target plainly, from the first sentence, and answers unsupported criticism. It admits a proven mistake only when the post raises it. Extra instructions are optional.", "ar": "الدعم يدافع عن هذا الهدف بوضوح من أول جملة ويرد على النقد غير المدعوم. ولا يقر بخطأ مثبت إلا إذا أثاره المنشور. التعليمات الإضافية اختيارية."},
    "settings.xt.against_contract": {"en": "Against challenges this target's claims and public conduct, concedes valid facts and never invents allegations. Extra instructions are optional.", "ar": "المعارضة تنتقد ادعاءات هذا الهدف وسلوكه العام وتقر بالحقائق الصحيحة دون اختلاق اتهامات. التعليمات الإضافية اختيارية."},
    "settings.xt.advanced_subject": {"en": "Advanced subject settings", "ar": "إعدادات الموضوع المتقدمة"},
    "settings.xt.mood_professional": {"en": "Professional", "ar": "مهني"},
    "settings.xt.mood_friendly": {"en": "Friendly", "ar": "ودّي"},
    "settings.xt.mood_humorous": {"en": "Humorous", "ar": "فكاهي"},
    "settings.about_me_title": {
        "ar": "عني",
        "en": "About me",
    },
    "settings.about_me_hint": {
        "ar": "ما تكتبه هنا تقرؤه كاظمه في بداية كل رد: اسمك، عملك، مكانك، وكيف تحب أن تجيبك. يكتبه أنت فقط، ولا تستنتجه كاظمه؛ وما تقوله في المحادثة لاحقًا يتقدم عليه.",
        "en": "Kazma reads this at the start of every reply: your name, your work, where you are, how you like to be answered. Only you write it; Kazma never infers it, and what you say later in a chat wins over it.",
    },
    "settings.about_me_placeholder": {
        "ar": "مثال: اسمي سارة، مديرة منتجات في دبي. أفضّل الإجابات المختصرة، وبالعربية إذا كتبت بالعربية.",
        "en": "e.g. I'm Sara, a product manager in Dubai. I prefer short answers, and Arabic when I write in Arabic.",
    },
    "settings.about_me_copy_personal": {
        "ar": "انسخ من مساحتي الشخصية",
        "en": "Copy from my personal space",
    },
    "settings.about_me_copied": {
        "ar": "نُسخ من مساحتك الشخصية.",
        "en": "Copied from your personal space.",
    },
    "settings.about_me_nothing_to_copy": {
        "ar": "قسم «عني» في مساحتك الشخصية فارغ.",
        "en": "Your personal space's About me is empty.",
    },
    "settings.about_me_save": {
        "ar": "حفظ",
        "en": "Save About me",
    },
    "settings.about_me_saved": {
        "ar": "تم حفظ «عني»",
        "en": "About me saved",
    },
    "settings.accent_color": {
        "ar": "لون التمييز",
        "en": "Accent Color",
    },
    "settings.active_model": {
        "ar": "النموذج النشط",
        "en": "Active Model",
    },
    "settings.own_keys_title": {
        "ar": "استخدم مفتاحي الخاص",
        "en": "Use my own key",
    },
    "settings.own_keys_help": {
        "ar": "تستدعي كاظمه النماذج بمفاتيح هذا التثبيت، ضمن حدك اليومي. يمكنك بدلًا من ذلك استخدام مفتاح خاص بك لمزوّد ما: يُحفظ مختومًا في مساحتك الشخصية، ولا يراه أحد غيرك، ولا المسؤول، وما تنفقه به لا يُحسب من حدك.",
        "en": "Kazma calls models with the install's keys, under your daily limit. You can use a key of your own for a provider instead: it is kept sealed in your personal space, nobody else sees it, the admin included, and what you spend with it does not count against your limit.",
    },
    "settings.own_keys_input": {
        "ar": "مفتاحك لهذا المزوّد",
        "en": "Your key for this provider",
    },
    "settings.own_keys_use": {
        "ar": "استخدم مفتاحي",
        "en": "Use my own key",
    },
    "settings.own_keys_remove": {
        "ar": "استخدم مفتاح التثبيت",
        "en": "Use the install's key",
    },
    "settings.own_keys_using_own": {
        "ar": "مفتاحك الخاص",
        "en": "Your own key",
    },
    "settings.own_keys_using_install": {
        "ar": "مفتاح التثبيت",
        "en": "The install's key",
    },
    "settings.own_keys_none": {
        "ar": "لا يوجد هنا مزوّد يقبل مفتاحًا خاصًا بك.",
        "en": "No provider here takes a key of your own.",
    },
    "settings.own_keys_unreadable": {
        "ar": "تعذّرت قراءة مفاتيحك الآن. حاول مرة أخرى.",
        "en": "Your keys cannot be read right now. Try again.",
    },
    "settings.own_keys_saved": {
        "ar": "حُفظ مفتاحك الخاص. طلباتك إلى {provider} تستخدمه الآن.",
        "en": "Your own key is kept. Your calls to {provider} use it now.",
    },
    "settings.own_keys_removed": {
        "ar": "طلباتك إلى {provider} تستخدم مفتاح التثبيت مرة أخرى.",
        "en": "Your calls to {provider} use the install's key again.",
    },
    "settings.own_keys_remove_confirm": {
        "ar": "هل تريد نسيان مفتاحك الخاص لـ {provider}؟ ستستخدم طلباتك إليه مفتاح التثبيت وتُحسب من حدك اليومي.",
        "en": "Forget your own key for {provider}? Your calls to it will use the install's key and count against your daily limit.",
    },
    "settings.own_keys_type_key": {
        "ar": "اكتب المفتاح الذي تريد حفظه.",
        "en": "Type the key to keep.",
    },
    "settings.own_keys_err_key_refused": {
        "ar": "رفض المزوّد هذا المفتاح. لم يُحفظ شيء.",
        "en": "The provider refused this key. Nothing was kept.",
    },
    "settings.own_keys_err_unreachable": {
        "ar": "تعذّر الوصول إلى المزوّد. لم يُحفظ شيء.",
        "en": "The provider could not be reached. Nothing was kept.",
    },
    "settings.own_keys_err_rate_limited": {
        "ar": "المزوّد يقيّد هذا المفتاح الآن. لم يُحفظ شيء.",
        "en": "The provider is limiting this key right now. Nothing was kept.",
    },
    "settings.own_keys_err_timeout": {
        "ar": "لم يُجب المزوّد في الوقت المحدد. لم يُحفظ شيء.",
        "en": "The provider did not answer in time. Nothing was kept.",
    },
    "settings.own_keys_err_unknown_provider": {
        "ar": "لا يمكنك استخدام مفتاح خاص لهذا المزوّد.",
        "en": "You cannot bring a key for this provider.",
    },
    "settings.own_keys_err_vault": {
        "ar": "خزنة كاظمه غير مُعدّة، فلا يمكن حفظ أي مفتاح.",
        "en": "Kazma's vault is not set up, so no key can be kept.",
    },
    "settings.own_keys_err_failed": {
        "ar": "لم يعمل المفتاح. لم يُحفظ شيء.",
        "en": "The key did not work. Nothing was kept.",
    },
    "settings.active_sessions": {
        "ar": "الجلسات النشطة",
        "en": "Active Sessions",
    },
    "settings.add_connector": {
        "ar": "إضافة موصل",
        "en": "Add Connector",
    },
    "settings.add_provider": {
        "ar": "إضافة مزود",
        "en": "Add Provider",
    },
    "settings.add_server": {
        "ar": "إضافة خادم",
        "en": "Add Server",
    },
    "settings.add_tenant": {
        "ar": "إضافة مستأجر",
        "en": "Add tenant",
    },
    "settings.add_user": {
        "ar": "إضافة مستخدم",
        "en": "Add user",
    },
    "settings.adding": {
        "ar": "جاري الإضافة…",
        "en": "Adding…",
    },
    "settings.agent_config": {
        "ar": "إعدادات الوكيل",
        "en": "Agent Configuration",
    },
    "settings.agent_name": {
        "ar": "اسم الوكيل",
        "en": "Agent Name",
    },
    "settings.all_none": {
        "ar": "الكل/لا شيء",
        "en": "All/None",
    },
    "settings.allowed_user_ids": {
        "ar": "معرّفات المستخدمين المسموح لهم (مفصولة بفواصل)",
        "en": "Allowed User IDs (comma-separated)",
    },
    "settings.api_key": {
        "ar": "مفتاح API",
        "en": "API Key",
    },
    "settings.api_tokens": {
        "ar": "رموز API",
        "en": "API Tokens",
    },
    "settings.app_token_xapp": {
        "ar": "رمز التطبيق (xapp-...)",
        "en": "App Token (xapp-...)",
    },
    "settings.approval_timeout_seconds": {
        "ar": "مهلة الموافقة (ثانية)",
        "en": "Approval Timeout (seconds)",
    },
    "settings.approval_timeout_hint": {
        "ar": "الافتراضي 300 ثانية. أقل من دقيقة يولّد بطاقات رفض متتالية إذا ابتعدت.",
        "en": "Default 300 seconds. Under a minute mints a deny-retry card storm if you step away.",
    },
    "settings.daily_cost_limit": {
        "ar": "أوقف الأدوار الجديدة إذا تجاوزت تكلفة اليوم (دولار)",
        "en": "Refuse new turns once today's cost passes (US dollars)",
    },
    "settings.daily_cost_limit_hint": {
        "ar": "تُحسب من سجل استدعاءات النموذج منذ منتصف الليل بتوقيتك. عند 80٪ يصلك تنبيه واحد في اليوم؛ وعند الحد تُرفض الأدوار الجديدة حتى منتصف الليل. القيمة 0 تعني بلا حد (الافتراضي).",
        "en": "Counted from the model-call ledger since midnight in your time zone. At 80% you get one alert a day; at the limit new turns are refused until midnight. 0 means no limit (the default).",
    },
    "settings.save_turn_spending": {
        "ar": "حفظ حدود الإنفاق",
        "en": "Save Spending Limits",
    },
    "settings.soul_requires_confirm": {
        "ar": "تأكيد دلتا الروح قبل التطبيق",
        "en": "Confirm Soul deltas before apply",
    },
    "settings.soul_requires_confirm_hint": {
        "ar": "عند التفعيل تُحفظ تحسينات الموجّه حتى تؤكدها أو ترفضها هنا. يُفعَّل تلقائياً في وضع الإنتاج / متعدد المستخدمين.",
        "en": "When on, supervisor Soul refinements wait here until you confirm or reject. Auto-on in production / multi-user.",
    },
    "settings.install_edits_allowed": {
        "ar": "السماح لـ كاظمه بتغيير تثبيتها",
        "en": "Let Kazma change its own install",
    },
    "settings.install_edits_allowed_hint": {
        "ar": "معطّل افتراضياً: لا تغيّر أدوات كاظمه شيفرة التثبيت العامل ولا تشغّل عليها اختبارات أو أدوات بناء، فالتغيير مكانه نسخة المطوّر الخاصة ثم النشر. عند التفعيل لا يمرّ تغيير إلا إذا وافقت عليه ببطاقته الخاصة في المحادثة، كل مرة. لا تمرّره نافذة YOLO ولا إذن دائم ولا تعطيل الموافقات ولا بطاقة من بيئة التطوير أو لوحة السرب أو kazma mcp، وتبقى الأدوات التي لا تسأل (حفظ صفحة ويب والتنزيلات والبحث) مرفوضة فيه.",
        "en": "Off by default: Kazma's tools do not change the running install's code or run tests or builds against it; such work belongs in the developer's own checkout, then a deploy. When on, a change goes through only when you approve it on its own card in a chat, each time. A YOLO window, a standing grant, approvals off, or a card from the IDE, the swarm board or kazma mcp never lets one through, and tools that do not ask (saving a web page, downloads, research) stay refused there.",
    },
    "settings.soul_pending": {
        "ar": "دلتا الروح بانتظار التأكيد",
        "en": "Pending Soul deltas",
    },
    "settings.soul_confirm": {
        "ar": "تأكيد",
        "en": "Confirm",
    },
    "settings.soul_reject": {
        "ar": "رفض",
        "en": "Reject",
    },
    "settings.soul_confirmed": {
        "ar": "تم تأكيد دلتا الروح.",
        "en": "Soul delta confirmed.",
    },
    "settings.soul_rejected": {
        "ar": "رُفضت دلتا الروح.",
        "en": "Soul delta rejected.",
    },
    "settings.soul_not_found": {
        "ar": "لم تعد دلتا الروح هذه بانتظار التأكيد.",
        "en": "This Soul delta is no longer waiting for confirmation.",
    },
    "settings.soul_not_confirmed": {
        "ar": "تعذّر تأكيد دلتا الروح، ولم يتغير شيء.",
        "en": "The Soul delta could not be confirmed; nothing changed.",
    },
    "settings.soul_not_applied": {
        "ar": "أُكِّدت دلتا الروح لكنها لم تُطبَّق (رُفضت عند التطبيق).",
        "en": "The Soul delta was confirmed but not applied (it was refused at apply).",
    },
    "settings.soul_apply_failed": {
        "ar": "أُكِّدت دلتا الروح لكن تطبيقها فشل. سجل الخادم يذكر السبب.",
        "en": "The Soul delta was confirmed but applying it failed. The server log names the cause.",
    },
    "settings.safety_saved": {
        "ar": "حُفظت إعدادات السلامة",
        "en": "Safety settings saved",
    },
    "settings.save_failed": {
        "ar": "فشل الحفظ",
        "en": "Save failed",
    },
    "settings.appearance_saved": {
        "ar": "حُفظ المظهر",
        "en": "Appearance saved",
    },
    "settings.agent_saved": {
        "ar": "حُفظت إعدادات الوكيل",
        "en": "Agent settings saved",
    },
    "settings.context_saved": {
        "ar": "حُفظت إعدادات السياق",
        "en": "Context settings saved",
    },
    "settings.arabic": {
        "ar": "العربية",
        "en": "Arabic",
    },
    "settings.auto": {
        "ar": "تلقائي",
        "en": "Auto",
    },
    "settings.auto_deny_on_timeout": {
        "ar": "رفض تلقائي عند انتهاء المهلة",
        "en": "Auto-deny on Timeout",
    },
    "settings.backend_label": {
        "ar": "الخلفية:",
        "en": "Backend:",
    },
    "settings.backup_desc": {
        "ar": "ينسخ بيانات كاظمه احتياطياً كل 6 ساعات: كل قواعد بيانات كاظمه، سجل المحادثات، الذاكرة، الإعدادات، المستندات ومساحة العمل. لقاعدة Postgres نسخة خاصة بها على الجدول نفسه، ويسجّل النسخ الاحتياطي إن كانت حديثة. متجهات البحث لا تُنسخ، فكاظمه تعيد بناءها. استخدم هذا الزر لتشغيله الآن.",
        "en": "Backs up Kazma's data every 6 hours: every Kazma database, chat history, memory, settings, documents and the workspace. Postgres gets its own dump on the same schedule, and the backup records whether it is fresh. Search vectors are not copied: Kazma rebuilds them. Use this button to run it now.",
    },
    "settings.backup_done": {
        "ar": "اكتمل:",
        "en": "Done:",
    },
    "settings.backup_failed": {
        "ar": "فشل:",
        "en": "Failed:",
    },
    "settings.backup_heading": {
        "ar": "النسخ الاحتياطي الشامل",
        "en": "Universal Backup",
    },
    "settings.backup_history": {
        "ar": "سجل النسخ الاحتياطي",
        "en": "Backup History",
    },
    "settings.backup_maintenance": {
        "ar": "النسخ الاحتياطي والصيانة",
        "en": "Backup & Maintenance",
    },
    "settings.backup_none": {
        "ar": "لا توجد نسخ بعد.",
        "en": "No backups yet.",
    },
    "settings.backup_now": {
        "ar": "نسخ احتياطي الآن",
        "en": "Back Up Now",
    },
    "settings.backup_retention": {
        "ar": "الاحتفاظ بالنسخ",
        "en": "Keep backups",
    },
    "settings.backup_retention_hint": {
        "ar": "عدد النسخ المحلية المطلوب الاحتفاظ بها. بعد كل تشغيل تُحذف النسخ الأقدم من هذا العدد نهائياً. للنسخ السحابية عددها الخاص أدناه.",
        "en": "How many local backups to keep. After every run, backups older than this are permanently deleted. Cloud copies have their own number, below.",
    },
    "settings.offsite_keep": {
        "ar": "الاحتفاظ بالنسخ السحابية",
        "en": "Keep cloud copies",
    },
    "settings.offsite_keep_hint": {
        "ar": "عدد النسخ التي تبقيها كاظمه في السحابة. بعد كل رفع ناجح تحذف نسخها الأقدم من هذا العدد من مجلد النسخ الاحتياطي (Google Drive وS3 وWebDAV وFTP تحذف فوراً؛ OneDrive ينقلها إلى سلة المحذوفات، وتبقى محسوبة من مساحتك حتى تُفرغ). 0 يحتفظ بكل النسخ. استخدم مجلداً سحابياً واحداً لكل تثبيت: تعدّ كاظمه كل نسخة تجدها فيه.",
        "en": "How many copies Kazma keeps in the cloud. After every upload that succeeds it deletes its copies older than this from the backup folder (Google Drive, S3, WebDAV and FTP delete at once; OneDrive moves them to its recycle bin, which counts against your storage until emptied). 0 keeps every copy. Use one cloud folder per install: Kazma counts every backup it finds there.",
    },
    # The backup folder on this computer (backup.folder_copy).
    "settings.bkf.heading": {
        "ar": "نسخة على قرص آخر",
        "en": "A copy on another drive",
    },
    "settings.bkf.desc": {
        "ar": "نسخ كاظمه الاحتياطية محفوظة على القرص نفسه الذي تعمل عليه، فلا تنجو إن تعطل. اختر مجلداً على قرص آخر أو قرص USB أو مجلد مشترك على الشبكة، فتُنسخ إليه كل نسخة احتياطية مشفرة بكلمة مرور النسخ الاحتياطي في كاظمه. النسخة التي لا تكتمل لا تُحسب، والنسخ القديمة لا تُحذف إلا بعد نسخة سليمة.",
        "en": "Kazma's backups are kept on the same disk Kazma runs on, so they do not survive that disk. Choose a folder on another drive, a USB disk or a network share, and every backup is also copied there, encrypted with Kazma's backup passphrase. A copy that does not finish is never counted, and old copies go only after a good one.",
    },
    "settings.bkf.enabled": {
        "ar": "انسخ كل نسخة احتياطية إلى هذا المجلد",
        "en": "Copy every backup to this folder",
    },
    "settings.bkf.path": {
        "ar": "المجلد",
        "en": "Folder",
    },
    "settings.bkf.path_placeholder": {
        "ar": "D:\\KazmaBackups",
        "en": "D:\\KazmaBackups",
    },
    "settings.bkf.path_hint": {
        "ar": "مسار كامل: حرف قرص أو مجلد مشترك على الشبكة (اكتب مسار المجلد المشترك بنفسك). تضع كاظمه نسخها في مجلد kazma-restic داخله.",
        "en": "A full path: a drive letter, or a network share (type a share's path yourself). Kazma keeps its copies in a kazma-restic folder inside it.",
    },
    "settings.bkf.browse": {
        "ar": "استعراض",
        "en": "Browse",
    },
    "settings.bkf.drives": {
        "ar": "الأقراص:",
        "en": "Drives:",
    },
    "settings.bkf.up": {
        "ar": "للأعلى",
        "en": "Up",
    },
    "settings.bkf.no_folders": {
        "ar": "لا توجد مجلدات هنا.",
        "en": "No folders here.",
    },
    "settings.bkf.more_folders": {
        "ar": "تُعرض أول 500 مجلد فقط: اكتب المسار إن لم تجد المجلد.",
        "en": "Only the first 500 folders are shown: type the path if the folder is not listed.",
    },
    "settings.bkf.use_folder": {
        "ar": "استخدم هذا المجلد",
        "en": "Use this folder",
    },
    "settings.bkf.close": {
        "ar": "إغلاق",
        "en": "Close",
    },
    "settings.bkf.keep": {
        "ar": "النسخ المحفوظة",
        "en": "Copies kept",
    },
    "settings.bkf.keep_hint": {
        "ar": "عدد النسخ التي يبقيها المجلد من كل نوع؛ تُحذف الأقدم بعد نسخة احتياطية سليمة. 0 يحتفظ بكل النسخ.",
        "en": "How many copies of each kind the folder keeps; older ones are removed after a good backup. 0 keeps every copy.",
    },
    "settings.bkf.keep_invalid": {
        "ar": "النسخ المحفوظة يجب أن تكون 0 (الاحتفاظ بكل النسخ) أو أكثر",
        "en": "Copies kept must be 0 (keep every copy) or more",
    },
    "settings.bkf.test": {
        "ar": "اختبر المجلد",
        "en": "Test the folder",
    },
    "settings.bkf.testing": {
        "ar": "جارٍ الاختبار…",
        "en": "Testing…",
    },
    "settings.bkf.saved": {
        "ar": "حُفظ مجلد النسخ الاحتياطي",
        "en": "Backup folder saved",
    },
    "settings.bkf.load_failed": {
        "ar": "تعذرت قراءة إعداد مجلد النسخ الاحتياطي.",
        "en": "The backup folder's setting could not be read.",
    },
    "settings.bkf.state_off": {
        "ar": "متوقف: لا تُنسخ النسخ الاحتياطية إلى مجلد.",
        "en": "Off: backups are not copied to a folder.",
    },
    "settings.bkf.state_new": {
        "ar": "جاهز: تنشئ النسخة الاحتياطية التالية نسخة كاظمه في {path}.",
        "en": "Ready: the next backup makes Kazma's copy in {path}.",
    },
    "settings.bkf.state_ready": {
        "ar": "يعمل: تُنسخ كل نسخة احتياطية إلى {repo}.",
        "en": "On: every backup is copied to {repo}.",
    },
    "settings.bkf.state_missing": {
        "ar": "المجلد {path} غير موجود الآن. تستمر النسخ الاحتياطية بدون هذه النسخة، وتخبرك كاظمه حين يعود.",
        "en": "The folder {path} is not there now. Backups go on without this copy; Kazma tells you when it is back.",
    },
    "settings.bkf.state_missing_since": {
        "ar": "المجلد {path} غير موجود منذ {since}. تستمر النسخ الاحتياطية بدون هذه النسخة، وتخبرك كاظمه حين يعود.",
        "en": "The folder {path} has not been there since {since}. Backups go on without this copy; Kazma tells you when it is back.",
    },
    "settings.bkf.test_ok": {
        "ar": "المجلد جاهز للنسخ الاحتياطية.",
        "en": "The folder is ready for backups.",
    },
    "settings.bkf.test_failed": {
        "ar": "لا يمكن للمجلد أن يحفظ النسخ الاحتياطية بعد.",
        "en": "The folder cannot hold backups yet.",
    },
    "settings.bkf.check_writable": {
        "ar": "تستطيع كاظمه الكتابة فيه",
        "en": "Kazma can write there",
    },
    "settings.bkf.check_made": {
        "ar": "أنشأت كاظمه المجلد وتستطيع الكتابة فيه",
        "en": "Kazma made the folder and can write there",
    },
    "settings.bkf.check_not_writable": {
        "ar": "لا تستطيع كاظمه الكتابة فيه",
        "en": "Kazma cannot write there",
    },
    "settings.bkf.check_free": {
        "ar": "المساحة الفارغة: {size} غيغابايت",
        "en": "Free space: {size} GB",
    },
    "settings.bkf.check_free_unknown": {
        "ar": "تعذرت قراءة المساحة الفارغة",
        "en": "The free space could not be read",
    },
    "settings.bkf.check_other_disk": {
        "ar": "على قرص غير قرص بيانات كاظمه",
        "en": "On another disk than Kazma's data",
    },
    "settings.bkf.check_same_disk": {
        "ar": "على القرص نفسه الذي عليه بيانات كاظمه: هذه النسخة لا تنجو إن تعطل",
        "en": "On the same disk as Kazma's data: this copy does not survive that disk",
    },
    "settings.bkf.check_restic": {
        "ar": "برنامج restic مثبت",
        "en": "restic is installed",
    },
    "settings.bkf.check_no_restic": {
        "ar": "برنامج restic غير مثبت: تحتاجه كاظمه لهذه النسخة",
        "en": "restic is not installed: Kazma needs it for this copy",
    },
    "settings.bkf.check_passphrase": {
        "ar": "كلمة مرور النسخ الاحتياطي موجودة",
        "en": "Kazma's backup passphrase is set",
    },
    "settings.bkf.check_no_passphrase": {
        "ar": "لا توجد كلمة مرور للنسخ الاحتياطي: ضعها في KAZMA_RESTIC_PASSWORD أو في الملف ‎.kazma/restic.pass",
        "en": "Kazma has no backup passphrase: set KAZMA_RESTIC_PASSWORD or the .kazma/restic.pass file",
    },
    "settings.bkf.problem_empty": {
        "ar": "اختر مجلداً أولاً.",
        "en": "Choose a folder first.",
    },
    "settings.bkf.problem_no_folder": {
        "ar": "اختر مجلداً قبل تشغيل النسخ إليه.",
        "en": "Choose a folder before switching the copy on.",
    },
    "settings.bkf.problem_device": {
        "ar": "هذا مسار جهاز وليس مجلداً: اكتب حرف قرص أو مجلداً مشتركاً مثل ‎\\\\server\\share.",
        "en": "That is a device path, not a folder: type a drive letter or a share such as \\\\server\\share.",
    },
    "settings.bkf.problem_relative": {
        "ar": "اكتب مساراً كاملاً: حرف قرص أو مجلداً مشتركاً على الشبكة.",
        "en": "Type a full path: a drive letter or a network share.",
    },
    "settings.bkf.problem_inside_data": {
        "ar": "هذا المجلد داخل مجلد بيانات كاظمه: اختر قرصاً آخر.",
        "en": "That folder is inside Kazma's data folder: choose another disk.",
    },
    "settings.bkf.problem_missing": {
        "ar": "قرص هذا المجلد غير موجود.",
        "en": "That folder's drive is not there.",
    },
    "settings.bkf.problem_browse_missing": {
        "ar": "هذا المجلد غير موجود.",
        "en": "That folder is not there.",
    },
    "settings.bkf.problem_cannot_create": {
        "ar": "تعذر على كاظمه إنشاء هذا المجلد.",
        "en": "Kazma could not make that folder.",
    },
    "settings.bkf.problem_network": {
        "ar": "لا يمكن استعراض مجلد مشترك على الشبكة: اكتب مساره.",
        "en": "A network share cannot be browsed: type its path.",
    },
    "settings.bkf.problem_unreadable": {
        "ar": "تعذر على كاظمه قراءة هذا المجلد.",
        "en": "Kazma could not read that folder.",
    },
    "settings.bkf.problem_other": {
        "ar": "تعذر استخدام المجلد ({code}).",
        "en": "The folder cannot be used ({code}).",
    },
    # The encrypted cloud copy in the S3 card's bucket (backup.encrypted_cloud).
    "settings.migrate.failed": {
        "ar": "فشل الاستيراد",
        "en": "Import failed",
    },
    "settings.migrate.stop": {
        "ar": "أوقف كاظمه قبل التراجع",
        "en": "Roll back with Kazma stopped",
    },
    "settings.migrate.files": {
        "ar": "أعد ملفات .db من النسخة نفسها",
        "en": "Restore the .db files from the same backup",
    },
    "settings.migrate.backup_path": {
        "ar": "النسخة السابقة للاستيراد في {path}",
        "en": "Pre-import backup at {path}",
    },
    "settings.migrate.failed_with_backup": {
        "ar": "فشل الاستيراد. النسخة السابقة في {path}",
        "en": "Import failed. Pre-import backup at {path}",
    },
    "settings.migrate.invalid_dump": {
        "ar": "نسخة قاعدة البيانات السابقة للاستيراد غير صالحة",
        "en": "Invalid pre-import dump",
    },
    "settings.migrate.backup_failed": {
        "ar": "فشل نسخ قاعدة بيانات Postgres وتوقف الاستيراد",
        "en": "Postgres backup failed. Import stopped",
    },
    "settings.migrate.backup": {
        "ar": "حُفظت نسخة قاعدة بيانات Postgres في {path}",
        "en": "Postgres backup saved to {path}",
    },
    "settings.migrate.rollback_failed": {
        "ar": "فشل التراجع عن استيراد Postgres. استرجع النسخة المحفوظة في {path}",
        "en": "Postgres rollback failed. Restore the saved dump at {path}",
    },
    "settings.migrate.rolled_back": {
        "ar": "أُعيدت قاعدة بيانات Postgres إلى ما قبل الاستيراد",
        "en": "Postgres rolled back",
    },
    "settings.migrate.sqlite_failed": {
        "ar": "فشل التراجع عن استيراد SQLite. النسخة المحفوظة في {path}",
        "en": "SQLite rollback failed. Saved copy at {path}",
    },
    "settings.migrate.missing_copy": {
        "ar": "نسخة الاسترجاع مفقودة في {path}",
        "en": "Missing recovery copy at {path}",
    },
    "settings.migrate.damaged": {
        "ar": "الملف {path} تالف ولا يمكن قراءته، ولم يتغير شيء. انقل الملف إلى مكان آخر ثم أعد المحاولة.",
        "en": "{path} is damaged and cannot be read. Nothing was changed. Move that file aside and run this again.",
    },
    "settings.migrate.damaged_opt_outs": {
        "ar": "الملف {path} تالف ولا يمكن قراءته، ولم يتغير شيء. انقل الملف إلى مكان آخر ثم أعد المحاولة. "
              "نقله يُفقد ما يحفظه وحده: من طلبوا إيقاف ردود إكس، والمحادثات التي انتهت مدة حفظها. "
              "وقد ترد كاظمه عليهم من جديد.",
        "en": "{path} is damaged and cannot be read. Nothing was changed. Move that file aside and run this again. "
              "Moving it aside loses what only that file holds: who asked for X replies to stop, and which "
              "conversations expired. Kazma could then reply to them again.",
    },
    "settings.migrate.damaged_forgets": {
        "ar": "الملف {path} تالف ولا يمكن قراءته، ولم يتغير شيء. انقل الملف إلى مكان آخر ثم أعد المحاولة. "
              "نقله يُفقد سجل ما طلبت نسيانه هنا بعد تلك النسخة، وقد يعود ما نُسي مع الذاكرة المستعادة.",
        "en": "{path} is damaged and cannot be read. Nothing was changed. Move that file aside and run this again. "
              "Moving it aside loses the forgets made here since that copy, so what was forgotten could come "
              "back with the restored memory.",
    },
    "settings.migrate.remove_failed": {
        "ar": "تعذّر حذف {path}",
        "en": "Could not remove {path}",
    },
    "settings.restore.expected": {
        "ar": "ملف قاعدة البيانات المطلوب هو {name}",
        "en": "Expected dump file {name}",
    },
    "settings.restore.copy_failed": {
        "ar": "فشل نسخ ملف قاعدة بيانات Postgres",
        "en": "Copy failed for the Postgres dump",
    },
    "settings.restore.no_match": {
        "ar": "لا توجد نسخة مطابقة لقاعدة بيانات Postgres للنسخة {generation}",
        "en": "No matching Postgres dump for {generation}",
    },
    "settings.restore.manifest": {
        "ar": "يُحدّد سجل النسخة ملف قاعدة البيانات عند الاسترجاع.",
        "en": "The manifest confirms the dump during restore.",
    },
    "settings.restore.not_private": {
        "ar": "تعذّر تأمين ملف النسخة الاحتياطية الذي أنشأه pg_dump",
        "en": "Cannot secure pg_dump output",
    },
    "settings.restore.exit": {
        "ar": "فشل استرجاع قاعدة البيانات عبر pg_restore (رمز الخروج {code})",
        "en": "pg_restore failed (exit {code})",
    },
    "settings.restore.failed": {
        "ar": "فشل استرجاع قاعدة البيانات عبر pg_restore",
        "en": "pg_restore failed",
    },
    "settings.restore.target": {
        "ar": "تعذّر التحقق من قاعدة بيانات كاظمه المحددة في الإعدادات. توقفت الاستعادة.",
        "en": "Cannot verify the configured Kazma database. Restore stopped.",
    },
    "settings.restore.preview": {
        "ar": "معاينة استرجاع {dump} إلى قاعدة بيانات كاظمه المحددة في الإعدادات.",
        "en": "Would restore {dump} into the configured Kazma database.",
    },
    "settings.restore.loading": {
        "ar": "جارٍ استرجاع {dump} إلى قاعدة بيانات كاظمه المحددة في الإعدادات.",
        "en": "Restoring {dump} into the configured Kazma database.",
    },
    "settings.restore.done": {
        "ar": "تم استرجاع قاعدة بيانات Postgres.",
        "en": "Done. Postgres restored.",
    },
    "settings.restore.diagnostics.zero": {
        "ar": "لم يكتب pg_restore أي سطر تشخيصي.",
        "en": "pg_restore wrote 0 diagnostic lines.",
    },
    "settings.restore.diagnostics.one": {
        "ar": "كتب pg_restore سطرًا تشخيصيًا واحدًا.",
        "en": "pg_restore wrote one diagnostic line.",
    },
    "settings.restore.diagnostics.two": {
        "ar": "كتب pg_restore سطرين تشخيصيين.",
        "en": "pg_restore wrote two diagnostic lines.",
    },
    "settings.restore.diagnostics.few": {
        "ar": "كتب pg_restore {n} أسطر تشخيصية.",
        "en": "pg_restore wrote {n} diagnostic lines.",
    },
    "settings.restore.diagnostics.many": {
        "ar": "كتب pg_restore {n} سطرًا تشخيصيًا.",
        "en": "pg_restore wrote {n} diagnostic lines.",
    },
    "settings.restore.diagnostics.other": {
        "ar": "كتب pg_restore {n} سطر تشخيصي.",
        "en": "pg_restore wrote {n} diagnostic lines.",
    },
    "settings.bkc.heading": {
        "ar": "نسخة سحابية مشفرة",
        "en": "Encrypted cloud copy",
    },
    "settings.bkc.desc": {
        "ar": "تُنسخ كل نسخة احتياطية أيضاً إلى حاوية بطاقة S3 / Backblaze B2 أدناه (وCloudflare R2 كذلك)، مشفرةً بكلمة مرور النسخ الاحتياطي في كاظمه قبل أن تغادر هذا الجهاز: من يستطيع قراءة الحاوية لا يرى إلا بيانات مشفرة. وعند تشغيلها يذهب أرشيف WAL لقاعدة البيانات إليها مشفراً أيضاً بدلاً من إرساله غير مشفر. النسخة التي لا تكتمل لا تُحسب، والنسخ القديمة لا تُحذف إلا بعد نسخة سليمة.",
        "en": "Every backup is also copied to the bucket of the S3 / Backblaze B2 card below (Cloudflare R2 too), encrypted with Kazma's backup passphrase before it leaves this machine: whoever can read the bucket sees only encrypted data. Switched on, the database's WAL archive goes there encrypted too, instead of unencrypted. A copy that does not finish is never counted, and old copies go only after a good one.",
    },
    "settings.bkc.enabled": {
        "ar": "انسخ كل نسخة احتياطية إلى السحابة مشفرة",
        "en": "Copy every backup to the cloud, encrypted",
    },
    "settings.bkc.hint": {
        "ar": "تستخدم مفتاح بطاقة S3 / Backblaze B2 وسرّها وحاويتها: لا شيء جديد تكتبه. تحفظ كاظمه هذه النسخ في مجلد kazma-restic داخل تلك الحاوية، بجانب مجلد kazma-backups للملفات المضغوطة غير المشفرة، وتحتفظ بالعدد الذي يحدده «الاحتفاظ بالنسخ السحابية».",
        "en": "It uses the S3 / Backblaze B2 card's key, secret and bucket: nothing new to type. Kazma keeps these copies in a kazma-restic folder in that bucket, beside the kazma-backups folder of the unencrypted zips, and keeps as many as Keep cloud copies says.",
    },
    "settings.bkc.load_failed": {
        "ar": "تعذرت قراءة إعداد النسخة السحابية المشفرة.",
        "en": "The encrypted cloud copy's setting could not be read.",
    },
    "settings.bkc.state_off": {
        "ar": "متوقفة: لا تغادر هذا الجهاز أي نسخة مشفرة.",
        "en": "Off: no encrypted copy leaves this machine.",
    },
    "settings.bkc.state_no_destination": {
        "ar": "مشغّلة، لكن بطاقة S3 / Backblaze B2 ليس لها حاوية صالحة ({problem}): لا يُنسخ شيء.",
        "en": "On, but the S3 / Backblaze B2 card has no usable bucket ({problem}): nothing is copied.",
    },
    "settings.bkc.state_new": {
        "ar": "مشغّلة: تنشئ النسخة الاحتياطية التالية نسخة كاظمه المشفرة في {where}. «نسخ احتياطي الآن» ينشئها الآن.",
        "en": "On: the next backup makes Kazma's encrypted copy in {where}. Back Up Now makes it now.",
    },
    "settings.bkc.state_ready": {
        "ar": "مشغّلة: تُنسخ كل نسخة احتياطية مشفرةً إلى {where}.",
        "en": "On: every backup is copied, encrypted, to {where}.",
    },
    "settings.bkc.state_failing": {
        "ar": "مشغّلة، لكن أحدث نسخة لم تكتمل: {error}. «اختبر النسخة السحابية» يبيّن السبب.",
        "en": "On, but the newest copy did not finish: {error}. Test the cloud copy shows what is wrong.",
    },
    "settings.bkc.state_unreadable": {
        "ar": "تعذرت قراءة إعدادات النسخ الاحتياطي.",
        "en": "The backup settings could not be read.",
    },
    "settings.bkc.problem_no_key": {
        "ar": "مفتاح الوصول غير محفوظ",
        "en": "the access key is not saved",
    },
    "settings.bkc.problem_no_bucket": {
        "ar": "لا توجد حاوية محفوظة",
        "en": "no bucket is saved",
    },
    "settings.bkc.problem_bad_bucket": {
        "ar": "اسم الحاوية ليس اسم حاوية واحدة",
        "en": "the bucket's name is not the name of one bucket",
    },
    "settings.bkc.problem_bad_endpoint": {
        "ar": "نقطة النهاية ليست عنواناً",
        "en": "the endpoint is not an address",
    },
    "settings.bkc.problem_no_secret": {
        "ar": "المفتاح السري غير محفوظ",
        "en": "the secret key is not saved",
    },
    "settings.bkc.problem_no_passphrase_offsite": {
        "ar": "لم تؤكد أن نسخة من كلمة مرور النسخ الاحتياطي محفوظة خارج هذا الجهاز",
        "en": "you have not confirmed a copy of the backup passphrase is kept off this machine",
    },
    "settings.bkc.problem_not_writable": {
        "ar": "لا تستطيع كاظمه الكتابة في الحاوية («اختبر النسخة السحابية» يبيّن السبب)",
        "en": "Kazma cannot write to the bucket (Test the cloud copy shows why)",
    },
    "settings.bkc.problem_wrong_passphrase": {
        "ar": "في الحاوية مجلد kazma-restic لا تفتحه كلمة مرور النسخ الاحتياطي",
        "en": "the bucket holds a kazma-restic folder the backup passphrase does not open",
    },
    "settings.bkc.problem_repo_unreadable": {
        "ar": "تعذرت قراءة ما في مجلد kazma-restic في الحاوية («اختبر النسخة السحابية» يبيّن السبب)",
        "en": "what is in the bucket's kazma-restic folder could not be read (Test the cloud copy shows why)",
    },
    "settings.bkc.passphrase_offsite": {
        "ar": "نسخة من كلمة مرور النسخ الاحتياطي محفوظة خارج هذا الجهاز",
        "en": "A copy of the backup passphrase is kept off this machine",
    },
    "settings.bkc.passphrase_where": {
        "ar": "كلمة المرور في {path}. انسخها إلى مكان خارج هذا الجهاز (مدير كلمات مرور أو ورقة) قبل أن تعلّم هذا: بدونها لا يمكن قراءة أي نسخة مشفرة.",
        "en": "The passphrase is in {path}. Copy it somewhere off this machine (a password manager, paper) before you tick this: without it no encrypted copy can be read.",
    },
    "settings.bkc.passphrase_from_env": {
        "ar": "كلمة المرور تأتي من KAZMA_RESTIC_PASSWORD. احفظ نسخة منها خارج هذا الجهاز قبل أن تعلّم هذا: بدونها لا يمكن قراءة أي نسخة مشفرة.",
        "en": "The passphrase comes from KAZMA_RESTIC_PASSWORD. Keep a copy of it off this machine before you tick this: without it no encrypted copy can be read.",
    },
    "settings.bkc.plain_provider": {
        "ar": "ما زال مزوّد سحابي محدداً، ويعدّه فحص تشغيل المساحات نسخة غير مشفرة (أرشيف WAL قد يذهب إليه): تشغيل هذه النسخة يحسم ذلك.",
        "en": "A cloud provider is still set, and the Spaces switch-on check counts it as an unencrypted copy (a WAL archive could go there): switching this copy on settles it.",
    },
    "settings.bkc.problem_no_restic": {
        "ar": "برنامج restic غير مثبت",
        "en": "restic is not installed",
    },
    "settings.bkc.problem_no_passphrase": {
        "ar": "لا توجد كلمة مرور للنسخ الاحتياطي",
        "en": "Kazma has no backup passphrase",
    },
    "settings.bkc.problem_nothing": {
        "ar": "لم يُحفظ شيء",
        "en": "nothing was saved",
    },
    "settings.bkc.problem_other": {
        "ar": "لا يمكن استخدامها ({code})",
        "en": "it cannot be used ({code})",
    },
    "settings.bkc.switch_refused": {
        "ar": "لا يمكن تشغيل النسخة السحابية المشفرة بعد: {problem}.",
        "en": "The encrypted cloud copy cannot be switched on yet: {problem}.",
    },
    "settings.bkc.fact_bucket": {
        "ar": "الحاوية: {where} على {host}",
        "en": "Bucket: {where} at {host}",
    },
    "settings.bkc.fact_no_bucket": {
        "ar": "لا توجد حاوية بعد: املأ بطاقة S3 / Backblaze B2 أدناه واحفظها.",
        "en": "No bucket yet: fill in the S3 / Backblaze B2 card below and save it.",
    },
    "settings.bkc.fact_keep_all": {
        "ar": "النسخ المحفوظة: كل النسخ («الاحتفاظ بالنسخ السحابية» = 0).",
        "en": "Copies kept: every copy (Keep cloud copies is 0).",
    },
    "settings.bkc.fact_keep.zero": {
        "ar": "النسخ المحفوظة: كل النسخ («الاحتفاظ بالنسخ السحابية» = 0).",
        "en": "Copies kept: every copy (Keep cloud copies is 0).",
    },
    "settings.bkc.fact_keep.one": {
        "ar": "النسخ المحفوظة: أحدث نسخة من كل نوع («الاحتفاظ بالنسخ السحابية»).",
        "en": "Copies kept: the newest one of each kind (Keep cloud copies).",
    },
    "settings.bkc.fact_keep.two": {
        "ar": "النسخ المحفوظة: أحدث نسختين من كل نوع («الاحتفاظ بالنسخ السحابية»).",
        "en": "Copies kept: the newest {n} of each kind (Keep cloud copies).",
    },
    "settings.bkc.fact_keep.few": {
        "ar": "النسخ المحفوظة: أحدث {n} نسخ من كل نوع («الاحتفاظ بالنسخ السحابية»).",
        "en": "Copies kept: the newest {n} of each kind (Keep cloud copies).",
    },
    "settings.bkc.fact_keep.many": {
        "ar": "النسخ المحفوظة: أحدث {n} نسخة من كل نوع («الاحتفاظ بالنسخ السحابية»).",
        "en": "Copies kept: the newest {n} of each kind (Keep cloud copies).",
    },
    "settings.bkc.fact_keep.other": {
        "ar": "النسخ المحفوظة: أحدث {n} نسخة من كل نوع («الاحتفاظ بالنسخ السحابية»).",
        "en": "Copies kept: the newest {n} of each kind (Keep cloud copies).",
    },
    "settings.bkc.last_none": {
        "ar": "لا توجد نسخة بعد.",
        "en": "No copy yet.",
    },
    "settings.bkc.last_ok": {
        "ar": "آخر نسخة: {time}.",
        "en": "Last copy: {time}.",
    },
    "settings.bkc.last_failed": {
        "ar": "لم تكتمل أحدث نسخة ({time}): {error}",
        "en": "The newest copy did not finish ({time}): {error}",
    },
    "settings.bkc.last_good": {
        "ar": "آخر نسخة سليمة: {time}.",
        "en": "Last good copy: {time}.",
    },
    "settings.bkc.wal_encrypted": {
        "ar": "يذهب أرشيف WAL لقاعدة البيانات (الاستعادة إلى لحظة محددة) ونسخه الأساسية الأسبوعية إلى هنا مشفرةً، كل 15 دقيقة ما دام شيء يتغير، ولا تذهب أبداً غير مشفرة.",
        "en": "The database's WAL archive (point-in-time restore) and its weekly base backups go here encrypted, every 15 minutes while anything changes, never unencrypted.",
    },
    "settings.bkc.wal_last": {
        "ar": "آخر نسخة منه: {time}.",
        "en": "Its last copy: {time}.",
    },
    "settings.bkc.wal_failed": {
        "ar": "لم تكتمل أحدث نسخة منه ({time}): {error}",
        "en": "Its newest copy did not finish ({time}): {error}",
    },
    "settings.bkc.wal_plain": {
        "ar": "يرسل أرشيف WAL لقاعدة البيانات مقاطعه ونسخه الأساسية الأسبوعية إلى مزود السحابة غير مشفرة. شغّل هذه النسخة لترسلها مشفرة بدلاً من ذلك.",
        "en": "The database's WAL archive sends its segments and weekly base backups to the cloud provider unencrypted. Switch this copy on to send them encrypted instead.",
    },
    "settings.bkc.wal_local": {
        "ar": "يبقى أرشيف WAL لقاعدة البيانات على هذا الجهاز: لا تغادره أي نسخة منه.",
        "en": "The database's WAL archive stays on this machine: no copy of it leaves.",
    },
    "settings.bkc.wal_none": {
        "ar": "لا يوجد في هذا التثبيت أرشيف WAL (الاستعادة إلى لحظة محددة غير مُعدّة).",
        "en": "This install has no WAL archive (point-in-time restore is not set up).",
    },
    "settings.bkc.plain_none": {
        "ar": "لا يغادر هذا الجهاز أي شيء غير مشفر.",
        "en": "Nothing leaves this machine unencrypted.",
    },
    "settings.bkc.plain_zip": {
        "ar": "ما زال غير مشفر: ملف النسخة الاحتياطية المضغوط. أطفئ «أرسل نسخة غير مشفرة (ملفاً مضغوطاً) بعد كل نسخة احتياطية» في «نسخ احتياطي خارجي» أدناه بعد أن تنجح هذه النسخة وإثبات استعادتها.",
        "en": "Still unencrypted: the backup's zip. Turn off \"Send an unencrypted copy (a zip) after each backup\" under Offsite Backup below once this copy and its restore proof pass.",
    },
    "settings.bkc.plain_wal": {
        "ar": "ما زال غير مشفر: أرشيف WAL لقاعدة البيانات المرسل إلى مزود السحابة. تشغيل هذه النسخة يرسله مشفراً بدلاً من ذلك.",
        "en": "Still unencrypted: the database's WAL archive, sent to the cloud provider. Switching this copy on sends it encrypted instead.",
    },
    "settings.bkc.drill_none": {
        "ar": "لم تُثبت بعد: «أثبت الاستعادة» يستعيد أحدث نسخة من الحاوية إلى مجلد مؤقت ويفحصها.",
        "en": "Not proven yet: Prove a restore restores the newest copy from the bucket into a scratch folder and checks it.",
    },
    "settings.bkc.drill_running": {
        "ar": "جارٍ إثبات الاستعادة… يُنزّل نسخة احتياطية كاملة، وقد يستغرق ذلك دقائق.",
        "en": "Proving a restore… It downloads a whole backup, which can take minutes.",
    },
    "settings.bkc.drill_pass": {
        "ar": "ثبتت الاستعادة في {time}: نجحت كل الفحوص.",
        "en": "Restore proven at {time}: every check passed.",
    },
    "settings.bkc.drill_fail": {
        "ar": "فشل إثبات الاستعادة في {time}: {summary}",
        "en": "The restore proof failed at {time}: {summary}",
    },
    "settings.bkc.drill_unverified": {
        "ar": "تعذر إكمال إثبات الاستعادة في {time}: {summary}",
        "en": "The restore proof at {time} could not be completed: {summary}",
    },
    # The proof found a copy still on its way to the bucket (a dump queued
    # by Back Up Now, the WAL archive's first copy after the switch-on):
    # not a failure, and said as such (restore_drill._missing_copy).
    "settings.bkc.drill_copying": {
        "ar": "إثبات الاستعادة في {time}: ما وصل إلى الحاوية استُعيد ونجح في كل الفحوص، لكن وصول {what} إليها لم يكتمل بعد. أعد «أثبت الاستعادة» بعد بضع دقائق.",
        "en": "Restore proof at {time}: what has reached the bucket restored and passed every check; still being copied there: {what}. Prove a restore again in a few minutes.",
    },
    "settings.bkc.copying_backup": {
        "ar": "أحدث نسخة احتياطية",
        "en": "the newest backup",
    },
    "settings.bkc.copying_postgres": {
        "ar": "نسخة قاعدة بيانات Postgres",
        "en": "the Postgres dump",
    },
    "settings.bkc.copying_wal": {
        "ar": "أرشيف WAL لقاعدة البيانات",
        "en": "the database's WAL archive",
    },
    "settings.bkc.drill_stopped": {
        "ar": "لم يكتمل آخر إثبات للاستعادة (توقفت كاظمه أثناءه). أعد «أثبت الاستعادة».",
        "en": "The last restore proof did not finish (Kazma stopped during it). Prove a restore again.",
    },
    "settings.bkc.drill_started": {
        "ar": "بدأ إثبات الاستعادة: تظهر النتيجة هنا.",
        "en": "Proving a restore: the result appears here.",
    },
    "settings.bkc.drill_busy": {
        "ar": "إثبات الاستعادة قيد التشغيل بالفعل.",
        "en": "A restore proof is already running.",
    },
    "settings.bkc.test": {
        "ar": "اختبر النسخة السحابية",
        "en": "Test the cloud copy",
    },
    "settings.bkc.testing": {
        "ar": "جارٍ الاختبار…",
        "en": "Testing…",
    },
    "settings.bkc.drill": {
        "ar": "أثبت الاستعادة",
        "en": "Prove a restore",
    },
    "settings.bkc.drilling": {
        "ar": "جارٍ الإثبات…",
        "en": "Proving…",
    },
    "settings.bkc.saved_on": {
        "ar": "شُغّلت النسخة السحابية المشفرة",
        "en": "Encrypted cloud copy switched on",
    },
    "settings.bkc.saved_off": {
        "ar": "أُطفئت النسخة السحابية المشفرة",
        "en": "Encrypted cloud copy switched off",
    },
    "settings.bkc.test_ok": {
        "ar": "النسخة السحابية المشفرة جاهزة.",
        "en": "The encrypted cloud copy is ready.",
    },
    "settings.bkc.test_failed": {
        "ar": "لا يمكن للنسخة السحابية المشفرة أن تعمل بعد.",
        "en": "The encrypted cloud copy cannot work yet.",
    },
    "settings.bkc.check_passphrase_offsite": {
        "ar": "أكدتَ أن نسخة من كلمة مرور النسخ الاحتياطي محفوظة خارج هذا الجهاز",
        "en": "You confirmed a copy of the backup passphrase is kept off this machine",
    },
    "settings.bkc.check_no_passphrase_offsite": {
        "ar": "احفظ نسخة من كلمة مرور النسخ الاحتياطي خارج هذا الجهاز: بدونها لا يمكن قراءة أي نسخة مشفرة",
        "en": "Keep a copy of the backup passphrase off this machine: without it no encrypted copy can be read",
    },
    "settings.bkc.check_bucket": {
        "ar": "الحاوية: {where}",
        "en": "Bucket: {where}",
    },
    "settings.bkc.check_no_bucket": {
        "ar": "لا توجد حاوية صالحة: {problem}",
        "en": "No usable bucket: {problem}",
    },
    "settings.bkc.check_secret": {
        "ar": "المفتاح السري محفوظ",
        "en": "The secret key is saved",
    },
    "settings.bkc.check_no_secret": {
        "ar": "المفتاح السري غير محفوظ (أو تعذرت قراءة الخزنة)",
        "en": "The secret key is not saved (or the vault could not be read)",
    },
    "settings.bkc.check_writable": {
        "ar": "تستطيع كاظمه الكتابة في الحاوية",
        "en": "Kazma can write to the bucket",
    },
    "settings.bkc.check_not_writable": {
        "ar": "لا تستطيع كاظمه الكتابة في الحاوية: {detail}",
        "en": "Kazma cannot write to the bucket: {detail}",
    },
    "settings.bkc.check_repo_ready": {
        "ar": "نسخة كاظمه المشفرة موجودة وتُفتح بكلمة مرور النسخ الاحتياطي",
        "en": "Kazma's encrypted copy is there and opens with the backup passphrase",
    },
    "settings.bkc.check_repo_missing": {
        "ar": "لا توجد نسخة هناك بعد: تنشئها النسخة الاحتياطية التالية",
        "en": "No copy there yet: the next backup makes it",
    },
    "settings.bkc.check_repo_wrong_passphrase": {
        "ar": "توجد نسخة هناك لا تفتحها كلمة مرور النسخ الاحتياطي",
        "en": "A copy is there that the backup passphrase does not open",
    },
    "settings.bkc.check_repo_error": {
        "ar": "تعذرت قراءة النسخة: {detail}",
        "en": "The copy could not be read: {detail}",
    },
    "settings.bkc.check_last_copy": {
        "ar": "أحدث نسخة في الحاوية: {time}",
        "en": "Newest copy in the bucket: {time}",
    },
    "settings.bkc.check_no_last_copy": {
        "ar": "لا توجد نسخة احتياطية في الحاوية بعد",
        "en": "No backup is in the bucket's copy yet",
    },
    "settings.bkc.restore_hint": {
        "ar": "احفظ مفتاح الحاوية وسرّها وكلمة مرور النسخ الاحتياطي في مكان خارج هذا الجهاز (مدير كلمات مرور): تحتاج الثلاثة للاستعادة على جهاز جديد. النسخ التي أُرسلت غير مشفرة تبقى في مجلد kazma-backups في الحاوية حتى تحذفها هناك.",
        "en": "Keep the bucket's key and secret and the backup passphrase somewhere off this machine (a password manager): to restore on a new machine you need all three. Copies already sent unencrypted stay in the bucket's kazma-backups folder until you delete them there.",
    },
    "settings.bkc.offsite_wal_plain": {
        "ar": "أياً كانت حالة هذا المفتاح، يرسل أرشيف WAL لقاعدة البيانات مقاطعه ونسخه الأساسية الأسبوعية إلى هذا المزود غير مشفرة. شغّل «نسخة سحابية مشفرة» أعلاه لترسلها مشفرة بدلاً من ذلك.",
        "en": "Whatever this switch says, the database's WAL archive sends its segments and weekly base backups to this provider unencrypted. Switch on Encrypted cloud copy above to send them encrypted instead.",
    },
    "settings.bkc.badge": {
        "ar": "مشفرة",
        "en": "encrypted",
    },
    "settings.bkc.badge_title": {
        "ar": "توجد نسخة مشفرة من هذه النسخة الاحتياطية في السحابة",
        "en": "An encrypted copy of this backup is in the cloud",
    },
    "settings.offsite_keep_invalid": {
        "ar": "يجب أن يكون عدد النسخ السحابية 0 (الاحتفاظ بكل النسخ) أو أكثر",
        "en": "Cloud copies kept must be 0 (keep every copy) or more",
    },
    "settings.offsite_keep_all_saved": {
        "ar": "حُفظ — تحتفظ كاظمه بكل النسخ السحابية",
        "en": "Saved — Kazma keeps every cloud copy",
    },
    "settings.offsite_keep_saved.zero": {
        "ar": "حُفظ — تحتفظ كاظمه بكل النسخ السحابية",
        "en": "Saved — Kazma keeps every cloud copy",
    },
    "settings.offsite_keep_saved.one": {
        "ar": "حُفظ — تحتفظ كاظمه بأحدث نسخة سحابية",
        "en": "Saved — Kazma keeps the newest cloud copy",
    },
    "settings.offsite_keep_saved.two": {
        "ar": "حُفظ — تحتفظ كاظمه بأحدث نسختين سحابيتين",
        "en": "Saved — Kazma keeps the newest {n} cloud copies",
    },
    "settings.offsite_keep_saved.few": {
        "ar": "حُفظ — تحتفظ كاظمه بأحدث {n} نسخ سحابية",
        "en": "Saved — Kazma keeps the newest {n} cloud copies",
    },
    "settings.offsite_keep_saved.many": {
        "ar": "حُفظ — تحتفظ كاظمه بأحدث {n} نسخة سحابية",
        "en": "Saved — Kazma keeps the newest {n} cloud copies",
    },
    "settings.offsite_keep_saved.other": {
        "ar": "حُفظ — تحتفظ كاظمه بأحدث {n} نسخة سحابية",
        "en": "Saved — Kazma keeps the newest {n} cloud copies",
    },
    "settings.backup_running": {
        "ar": "جاري النسخ…",
        "en": "Backing up…",
    },
    "settings.base_font_size": {
        "ar": "حجم الخط الأساسي:",
        "en": "Base Font Size:",
    },
    "settings.base_url": {
        "ar": "عنوان الخادم",
        "en": "Base URL",
    },
    "settings.bot_token": {
        "ar": "رمز البوت",
        "en": "Bot Token",
    },
    "settings.bot_token_xoxb": {
        "ar": "رمز البوت (xoxb-...)",
        "en": "Bot Token (xoxb-...)",
    },
    "settings.by": {
        "ar": "بواسطة",
        "en": "by",
    },
    "settings.cancel": {
        "ar": "إلغاء",
        "en": "Cancel",
    },
    "settings.category_automation": {
        "ar": "أتمتة",
        "en": "automation",
    },
    "settings.category_code": {
        "ar": "أكواد",
        "en": "code",
    },
    "settings.category_communication": {
        "ar": "تواصل",
        "en": "communication",
    },
    "settings.category_database": {
        "ar": "قاعدة بيانات",
        "en": "database",
    },
    "settings.category_delegation": {
        "ar": "تفويض",
        "en": "delegation",
    },
    "settings.category_diagnostics": {
        "ar": "تشخيص",
        "en": "diagnostics",
    },
    "settings.category_filesystem": {
        "ar": "نظام الملفات",
        "en": "filesystem",
    },
    "settings.category_general": {
        "ar": "عام",
        "en": "general",
    },
    "settings.category_git": {
        "ar": "Git",
        "en": "git",
    },
    "settings.category_media": {
        "ar": "وسائط",
        "en": "media",
    },
    "settings.category_memory": {
        "ar": "الذاكرة",
        "en": "memory",
    },
    "settings.category_nlp": {
        "ar": "معالجة اللغة",
        "en": "nlp",
    },
    "settings.category_search": {
        "ar": "بحث",
        "en": "search",
    },
    "settings.category_system": {
        "ar": "النظام",
        "en": "system",
    },
    "settings.category_utility": {
        "ar": "أدوات مساعدة",
        "en": "utility",
    },
    "settings.category_web": {
        "ar": "الويب",
        "en": "web",
    },
    "settings.change_password": {
        "ar": "تغيير كلمة المرور",
        "en": "Change Password",
    },
    "settings.check_updates": {
        "ar": "التحقق من التحديثات",
        "en": "Check for Updates",
    },
    "settings.checked_models_hint": {
        "ar": "النماذج المحددة فقط تظهر في الشريط الجانبي وقوائم المحادثة المنسدلة.",
        "en": "Only checked models appear in the sidebar & chat dropdowns.",
    },
    "settings.choose_preset": {
        "ar": "اختر قالباً (اختياري)",
        "en": "Choose a Preset (Optional)",
    },
    "settings.choose_preset_placeholder": {
        "ar": "-- اختر قالباً --",
        "en": "-- Choose a Preset --",
    },
    "settings.clear_discovered": {
        "ar": "مسح",
        "en": "Clear",
    },
    "settings.command_space_separated": {
        "ar": "الأمر (مفصول بمسافات)",
        "en": "Command (space-separated)",
    },
    "settings.config_data": {
        "ar": "بيانات الإعدادات",
        "en": "Configuration Data",
    },
    "settings.confirm_password": {
        "ar": "تأكيد كلمة المرور",
        "en": "Confirm Password",
    },
    "settings.conflicts_detected": {
        "ar": "تم اكتشاف تعارضات",
        "en": "Conflicts Detected",
    },
    "settings.connected": {
        "ar": "تم الاتصال!",
        "en": "Connected!",
    },
    "settings.connected_latency": {
        "ar": "تم الاتصال! زمن الاستجابة:",
        "en": "Connected! Latency:",
    },
    "settings.connected_model": {
        "ar": "تم الاتصال!",
        "en": "Connected!",
    },
    "settings.connector_name": {
        "ar": "اسم الموصل",
        "en": "Connector Name",
    },
    "settings.connectors_moved": {
        "ar": "تم نقل الموصلات",
        "en": "Connectors have moved",
    },
    "settings.connectors_moved_description": {
        "ar": "تم نقل مزودي النماذج وجميع رموز موصلات المنصات إلى تبويب \"المزودون والموصلات\" الموحد.",
        "en": "LLM providers and all platform connector tokens are now managed in the unified \"Providers & Connectors\" tab.",
    },
    "settings.context_window": {
        "ar": "نافذة السياق",
        "en": "Context Window",
    },
    "settings.create_token": {
        "ar": "إنشاء رمز",
        "en": "Create Token",
    },
    "settings.cron_tz_hint": {
        "ar": "المنطقة الزمنية للمهام المجدولة والتذكيرات — \"يومياً الساعة 9 صباحاً\" تُطلق 9 صباحاً بتوقيتها هنا. يسري التغيير من الموعد التالي لكل مهمة: موعد المهمة المتكررة التالي يُحسب بالمنطقة السارية حينها، والمهمة لمرة واحدة تحتفظ باللحظة التي حُجزت لها. اكتب اسم منطقة IANA (القائمة اختصار وليست حداً).",
        "en": "Timezone for scheduled tasks and reminders — \"daily at 9am\" fires at 9am here. A change applies from each job's next run: a recurring job's next time is reckoned in the zone in force then; a one-off keeps the moment it was booked for. Type an IANA zone (the list is a shortcut, not a limit).",
    },
    "settings.cron_tz_invalid": {
        "ar": "ليست منطقة زمنية يعرفها المتصفح. استخدم اسم IANA مثل Asia/Kuwait.",
        "en": "Not a timezone your browser recognises. Use an IANA name such as Asia/Kuwait.",
    },
    "settings.cron_tz_label": {
        "ar": "منطقة زمنية (IANA)",
        "en": "IANA timezone",
    },
    "settings.cron_tz_save": {
        "ar": "حفظ المنطقة الزمنية",
        "en": "Save schedule timezone",
    },
    "settings.cron_tz_save_failed": {
        "ar": "فشل الحفظ",
        "en": "Save failed",
    },
    "settings.cron_tz_saved": {
        "ar": "تم حفظ المنطقة الزمنية — تنطبق على المهام المجدولة الجديدة.",
        "en": "Schedule timezone saved — applies to newly scheduled tasks.",
    },
    "settings.cron_tz_source_config": {
        "ar": "مضبوطة من الإعدادات.",
        "en": "Set from Settings.",
    },
    "settings.cron_tz_source_default": {
        "ar": "الافتراضي: UTC. احفظ لضبط منطقتك المحلية.",
        "en": "Default: UTC. Save to set your local zone.",
    },
    "settings.cron_tz_source_env": {
        "ar": "مضبوطة عبر متغير البيئة KAZMA_TZ، ويُستعمل ما دام هذا الإعداد فارغاً (المنطقة المختارة هنا تتقدّم عليه).",
        "en": "Set via the KAZMA_TZ environment variable, used while this setting is empty (a zone chosen here takes precedence).",
    },
    "settings.cron_tz_title": {
        "ar": "المنطقة الزمنية للمهام المجدولة",
        "en": "Scheduled tasks timezone",
    },
    "settings.cron_tz_use_mine": {
        "ar": "استخدم منطقتي الزمنية",
        "en": "Use my timezone",
    },
    "settings.current": {
        "ar": "الحالي",
        "en": "Current",
    },
    "settings.current_password": {
        "ar": "كلمة المرور الحالية",
        "en": "Current Password",
    },
    "settings.custom": {
        "ar": "— مخصص —",
        "en": "— Custom —",
    },
    "settings.custom_css": {
        "ar": "CSS مخصص",
        "en": "Custom CSS",
    },
    "settings.dark": {
        "ar": "داكن",
        "en": "Dark",
    },
    "settings.default_models_per_task": {
        "ar": "النماذج الافتراضية حسب المهمة",
        "en": "Default Models per Task",
    },
    "settings.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "settings.depth_chat": {
        "ar": "محادثة · 15",
        "en": "Chat · 15",
    },
    "settings.depth_deep": {
        "ar": "عميق · 30",
        "en": "Deep · 30",
    },
    "settings.depth_research": {
        "ar": "بحث · 40",
        "en": "Research · 40",
    },
    "settings.disable": {
        "ar": "تعطيل",
        "en": "Disable",
    },
    "settings.disabled_label": {
        "ar": "معطّل",
        "en": "Disabled",
    },
    "settings.discord": {
        "ar": "ديسكورد",
        "en": "Discord",
    },
    "settings.discover": {
        "ar": "اكتشاف",
        "en": "Discover",
    },
    "settings.discovered_n": {
        "ar": "تم الاكتشاف ({n})",
        "en": "Discovered ({n})",
    },
    "settings.disk_free": {
        "ar": "مساحة فارغة",
        "en": "Disk Free",
    },
    "settings.display_name": {
        "ar": "اسم العرض",
        "en": "Display Name",
    },
    "settings.display_name_tenant": {
        "ar": "اسم العرض",
        "en": "Display name",
    },
    "settings.documents_hint": {
        "ar": "مفاتيح ConfigStore الحية لمنصة المستندات. تُطبَّق التغييرات دون إعادة تشغيل.",
        "en": "Live ConfigStore keys for the document platform. Changes apply without restart.",
    },
    "settings.documents_save": {
        "ar": "حفظ إعدادات المستندات",
        "en": "Save document settings",
    },
    "settings.documents_title": {
        "ar": "ذكاء المستندات",
        "en": "Document Intelligence",
    },
    "settings.download_backup": {
        "ar": "تنزيل نسخة احتياطية من الإعدادات",
        "en": "Download settings backup",
    },
    "settings.download_complete_config": {
        "ar": "نزّل إعداداتك في ملف. تظهر المفاتيح بأسمائها فقط، كإشارات إلى خزنة هذا التثبيت، ولا تظهر المفاتيح نفسها.",
        "en": "Download your settings as a file. Keys appear only by name, as references to this install's vault, never the keys themselves.",
    },
    "settings.download_config": {
        "ar": "تنزيل الإعدادات",
        "en": "Download Config",
    },
    "settings.edit_connector": {
        "ar": "تعديل الموصل",
        "en": "Edit Connector",
    },
    "settings.edit_profile": {
        "ar": "تعديل الملف",
        "en": "Edit Profile",
    },
    "settings.edit_provider": {
        "ar": "تعديل المزود",
        "en": "Edit Provider",
    },
    "settings.email": {
        "ar": "البريد الإلكتروني",
        "en": "Email",
    },
    "settings.email_active_provider": {
        "ar": "المزود النشط (تلقائي)",
        "en": "Active provider (auto)",
    },
    "settings.email_address": {
        "ar": "العنوان",
        "en": "Address",
    },
    "settings.email_always_on": {
        "ar": "متاح دائماً",
        "en": "Always available",
    },
    "settings.email_auto_hint": {
        "ar": "الدردشة تستخدم الوضع التلقائي: حساب حقيقي إن وُجد، وإلا sandbox. تظهر بادئة الوضع في الرد.",
        "en": "Chat uses auto: real account if connected, otherwise sandbox. Banner shows [sandbox|gmail|gmail_pop|microsoft_graph|microsoft_imap|imap|pop] mode.",
    },
    "settings.calendar_active": {
        "ar": "المزوّد النشط",
        "en": "Active backend",
    },
    "settings.calendar_connect_google": {
        "ar": "ربط تقويم Google",
        "en": "Connect Google Calendar",
    },
    "settings.calendar_desc": {
        "ar": "يستخدم المهارة الأصلية list_events / create_event تقويم Google الحقيقي عند الاتصال. بدون رمز تقويم كانت الأداة تسقط بصمت إلى sandbox وتبدو كتقويم فارغ.",
        "en": "The calendar skill (list_events / create_event) uses your real Google Calendar when connected. Without a calendar token it used to fall back silently to an empty sandbox.",
    },
    "settings.calendar_disconnect_confirm": {
        "ar": "فصل تقويم Google؟ تتوقف كاظمه عن قراءته وتعديله حتى تربطه من هنا مرة أخرى. يبقى Gmail مربوطًا.",
        "en": "Disconnect Google Calendar? Kazma stops reading and changing it until you connect it again here. Gmail stays connected.",
    },
    "settings.calendar_gmail_oauth_note": {
        "ar": "ربط Google يطلب أيضاً نطاق التقويم. فعّل Google Calendar API في مشروع Cloud.",
        "en": "Connect with Google also requests Calendar scope. Enable the Google Calendar API in the Cloud project.",
    },
    "settings.calendar_outlook_hint": {
        "ar": "زر ربط تقويم Outlook يسجّل الدخول إلى Microsoft للتقويم وحده، ولا يغيّر بريد Microsoft. ويُستخدم معرّف تطبيق Azure (client ID) المحفوظ في بطاقة بريد Microsoft.",
        "en": "Connect Outlook Calendar signs in to Microsoft for the calendar only; Microsoft mail is not changed. The Azure application (client) ID is the one saved on the Microsoft mail card.",
    },
    "settings.calendar_title": {
        "ar": "التقويم (Google / Outlook)",
        "en": "Calendar (Google / Outlook)",
    },
    "settings.email_connect_google": {
        "ar": "الربط مع Google",
        "en": "Connect with Google",
    },
    "settings.email_connect_microsoft": {
        "ar": "ربط Microsoft",
        "en": "Connect Microsoft",
    },
    "settings.email_connect_microsoft_browser": {
        "ar": "الربط مع Microsoft",
        "en": "Connect with Microsoft",
    },
    "settings.email_connect_microsoft_device": {
        "ar": "الربط برمز الجهاز",
        "en": "Connect via device code",
    },
    "settings.email_connected": {
        "ar": "متصل",
        "en": "Connected",
    },
    "settings.email_disconnect": {
        "ar": "قطع الاتصال",
        "en": "Disconnect",
    },
    "settings.email_disconnect_gmail_confirm": {
        "ar": "فصل Gmail؟ تتوقف كاظمه عن قراءة بريده والإرسال منه. ولتقويم Google زر فصل خاص به في بطاقة التقويم أدناه.",
        "en": "Disconnect Gmail? Kazma stops reading and sending its mail. Google Calendar has its own switch on the calendar card below.",
    },
    "settings.email_disconnect_ms_confirm": {
        "ar": "فصل بريد Microsoft؟ تتوقف كاظمه عن قراءة بريده والإرسال منه. ولتقويم Outlook زر فصل خاص به في بطاقة التقويم أدناه.",
        "en": "Disconnect Microsoft mail? Kazma stops reading and sending its mail. Outlook Calendar has its own switch on the calendar card below.",
    },
    "settings.email_docs_hint": {
        "ar": "تفاصيل الإعداد:",
        "en": "Full setup notes:",
    },
    "settings.email_docs_link": {
        "ar": "دليل تكامل البريد",
        "en": "Email integration guide",
    },
    "settings.email_gmail_address": {
        "ar": "عنوان Gmail",
        "en": "Gmail address",
    },
    "settings.email_gmail_app_password": {
        "ar": "كلمة مرور التطبيق",
        "en": "App password",
    },
    "settings.email_gmail_app_password_fallback": {
        "ar": "بديل: كلمة مرور التطبيق (Gmail شخصي / إن سمح المسؤول)",
        "en": "Fallback: app password (personal Gmail / if admin allows)",
    },
    "settings.email_gmail_app_password_help": {
        "ar": "حساب Google ← الأمان ← كلمات مرور التطبيقات. ليست كلمة مرور Gmail العادية.",
        "en": "Google Account → Security → App passwords. Not your normal Gmail password.",
    },
    "settings.email_gmail_desc": {
        "ar": "بديل فقط: كلمة مرور تطبيق Google (غالباً محظورة في Workspace). فضّل الربط عبر Google OAuth.",
        "en": "Fallback only: Google App Password (often blocked on Workspace). Prefer Connect with Google OAuth.",
    },
    "settings.email_gmail_imap_desc": {
        "ar": "IMAP + SMTP مع كلمة مرور تطبيق Google. Workspace غالباً يحظرها — فضّل OAuth.",
        "en": "IMAP + SMTP with a Google App Password (enable IMAP in Gmail settings). Workspace often blocks this — prefer OAuth.",
    },
    "settings.email_gmail_oauth_client_id": {
        "ar": "معرّف عميل Google OAuth",
        "en": "Google OAuth Client ID",
    },
    "settings.email_gmail_oauth_client_missing": {
        "ar": "غير محفوظ — الصق المعرّف والسر أولاً",
        "en": "Not saved yet — paste Client ID + secret first",
    },
    "settings.email_gmail_oauth_client_ready": {
        "ar": "محفوظ على الخادم — يمكنك الربط",
        "en": "Saved on server — you can Connect",
    },
    "settings.email_gmail_oauth_client_required": {
        "ar": "الصق معرّف وسر عميل Google OAuth، احفظ، ثم اربط مع Google.",
        "en": "Paste Google OAuth Client ID + secret, click Save OAuth client, then Connect with Google.",
    },
    "settings.email_gmail_oauth_client_secret": {
        "ar": "سر عميل Google OAuth",
        "en": "Google OAuth Client secret",
    },
    "settings.email_gmail_oauth_client_status": {
        "ar": "عميل OAuth",
        "en": "OAuth client",
    },
    "settings.email_gmail_oauth_desc": {
        "ar": "موصى به لـ Google Workspace: تسجيل الدخول عبر Google OAuth (بدون كلمة مرور تطبيق). يستخدم Gmail API ويطلب نطاق التقويم.",
        "en": "Recommended for Google Workspace: sign in with Google OAuth (no app password). Uses Gmail API and requests Calendar so list_events can use your Google Calendar.",
    },
    "settings.email_gmail_oauth_help": {
        "ar": "Google Cloud Console ← عميل OAuth ويب. يجب أن يتضمن Redirect URI المسار /api/email/oauth/gmail/callback (التقويم يستخدم نفس المسار). فعّل Gmail API و Google Calendar API.",
        "en": "Google Cloud Console → OAuth Web client. Authorized redirect URI must include /api/email/oauth/gmail/callback (Calendar uses the same callback). Enable Gmail API and Google Calendar API.",
    },
    "settings.email_gmail_oauth_secret_again": {
        "ar": "أعد إدخال سر العميل (أو امسح المعرّف لاستخدام المحفوظ).",
        "en": "Re-enter Client secret (or clear Client ID and use the already-saved client).",
    },
    "settings.email_gmail_pop_desc": {
        "ar": "POP3 + SMTP مع كلمة مرور تطبيق Google. صندوق الوارد فقط؛ فضّل IMAP أو OAuth.",
        "en": "POP3 + SMTP with a Google App Password (enable POP in Gmail). Inbox-only; prefer IMAP or OAuth when possible.",
    },
    "settings.email_gmail_required": {
        "ar": "البريد وكلمة مرور التطبيق مطلوبان",
        "en": "Email and app password are required",
    },
    "settings.email_mode_imap": {
        "ar": "IMAP",
        "en": "IMAP",
    },
    "settings.email_mode_oauth": {
        "ar": "OAuth",
        "en": "OAuth",
    },
    "settings.email_mode_pop": {
        "ar": "POP",
        "en": "POP",
    },
    "settings.email_ms_address": {
        "ar": "عنوان Microsoft / Outlook",
        "en": "Microsoft / Outlook address",
    },
    "settings.email_ms_client_id": {
        "ar": "معرّف تطبيق Azure (Client ID)",
        "en": "Azure application (client) ID",
    },
    "settings.email_ms_client_required": {
        "ar": "معرّف عميل Azure مطلوب",
        "en": "Azure client ID is required",
    },
    "settings.email_ms_client_secret": {
        "ar": "سر العميل (إن وُجد)",
        "en": "Client secret (if confidential app)",
    },
    "settings.email_ms_desc": {
        "ar": "Microsoft Graph عبر رمز الجهاز. سجّل تطبيقاً في Azure (عميل عام) بصلاحيات البريد + offline_access.",
        "en": "Microsoft Graph via device code. Register an Azure app (public client) with Mail.Read/ReadWrite/Send + offline_access.",
    },
    "settings.email_ms_device_fallback": {
        "ar": "بديل: رمز الجهاز (بدون إعادة توجيه)",
        "en": "Alternative: device code (no browser redirect)",
    },
    "settings.email_ms_device_hint": {
        "ar": "افتح الرابط وأدخل هذا الرمز ثم وافق على صلاحيات البريد:",
        "en": "Open the link and enter this code, then approve mail access:",
    },
    "settings.email_ms_enter_code": {
        "ar": "أدخل الرمز في Microsoft لإكمال الربط",
        "en": "Enter the code at Microsoft to finish connecting",
    },
    "settings.email_ms_imap_desc": {
        "ar": "IMAP + SMTP إلى Outlook/M365. كثير من المستأجرين يعطّلون المصادقة الأساسية — استخدم OAuth إن فشل الدخول.",
        "en": "IMAP + SMTP to Outlook/M365 (outlook.office365.com). Many tenants disable basic auth — use OAuth if login fails.",
    },
    "settings.email_ms_oauth_desc": {
        "ar": "تسجيل الدخول مع Microsoft في المتصفح. الأفضل لـ M365/Outlook. رمز الجهاز بديل اختياري.",
        "en": "Sign in with Microsoft in the browser (authorization code). Best for M365/Outlook. Device code is optional fallback.",
    },
    "settings.email_ms_password": {
        "ar": "كلمة المرور أو كلمة مرور التطبيق",
        "en": "Password or app password",
    },
    "settings.email_ms_polling": {
        "ar": "جارٍ انتظار التفويض… أبقِ هذه الصفحة مفتوحة.",
        "en": "Polling for authorization… keep this page open.",
    },
    "settings.email_ms_pop_desc": {
        "ar": "POP3 + SMTP إلى Outlook/M365. ميزات محدودة مقارنة بـ Graph/IMAP؛ قد تُحظر المصادقة الأساسية.",
        "en": "POP3 + SMTP to Outlook/M365. Limited features vs Graph/IMAP; basic auth may be blocked.",
    },
    "settings.email_ms_protocol_required": {
        "ar": "عنوان البريد وكلمة المرور مطلوبان لـ IMAP/POP",
        "en": "Email address and password are required for IMAP/POP",
    },
    "settings.email_ms_redirect_help": {
        "ar": "يجب أن يتضمن Redirect URI في Azure المسار /api/email/oauth/microsoft/callback.",
        "en": "Azure app redirect URI must include /api/email/oauth/microsoft/callback (and your public host).",
    },
    "settings.email_ms_tenant": {
        "ar": "معرّف المستأجر",
        "en": "Tenant ID",
    },
    "settings.email_not_connected": {
        "ar": "غير متصل",
        "en": "Not connected",
    },
    "settings.email_refresh": {
        "ar": "تحديث الحالة",
        "en": "Refresh status",
    },
    "settings.email_sandbox": {
        "ar": "تجريبي",
        "en": "Sandbox",
    },
    "settings.email_sandbox_desc": {
        "ar": "صندوق بريد تجريبي محلي — بلا بيانات اعتماد. آمن لاختبار القائمة والتحليل والمسودات.",
        "en": "Local SQLite demo mailbox — no credentials. Safe for testing list/analyze/send drafts.",
    },
    "settings.email_sandbox_try": {
        "ar": "جرّب في الدردشة: «اعرض بريدي» أو «حلّل رسالة اليانصيب».",
        "en": "Try in chat: “List my inbox” or “Analyze the lottery email”.",
    },
    "settings.email_save_gmail": {
        "ar": "حفظ Gmail",
        "en": "Save Gmail",
    },
    "settings.email_save_imap": {
        "ar": "حفظ IMAP",
        "en": "Save IMAP",
    },
    "settings.email_save_ms_client": {
        "ar": "حفظ معرّف التطبيق",
        "en": "Save app ID",
    },
    "settings.email_save_oauth_client": {
        "ar": "حفظ عميل OAuth",
        "en": "Save OAuth client",
    },
    "settings.email_save_pop": {
        "ar": "حفظ POP",
        "en": "Save POP",
    },
    "settings.email_subtitle": {
        "ar": "Gmail أو Microsoft 365/Outlook أو صندوق تجريبي (sandbox) للوكيل.",
        "en": "Gmail, Microsoft 365/Outlook, or sandbox demo mailbox for the agent.",
    },
    "settings.email_title": {
        "ar": "ربط البريد",
        "en": "Connect email",
    },
    "settings.email_waiting_auth": {
        "ar": "بانتظار تسجيل الدخول…",
        "en": "Waiting for sign-in…",
    },
    "settings.embedder_active_class": {
        "ar": "الواجهة النشطة",
        "en": "Active backend",
    },
    "settings.embedder_api_key_env": {
        "ar": "متغير بيئة مفتاح API",
        "en": "API key env var",
    },
    "settings.embedder_api_key_env_hint": {
        "ar": "يُقرأ المفتاح نفسه من متغير بيئة، ولا يُخزَّن أبدًا في الواجهة.",
        "en": "The key itself is read from an environment variable, never stored in the UI.",
    },
    "settings.embedder_base_url": {
        "ar": "الرابط الأساسي",
        "en": "Base URL",
    },
    "settings.embedder_config_title": {
        "ar": "الإعدادات",
        "en": "Configuration",
    },
    "settings.embedder_custom_model": {
        "ar": "اسم النموذج",
        "en": "Model name",
    },
    "settings.embedder_db_beliefs": {
        "ar": "المعتقدات",
        "en": "Beliefs",
    },
    "settings.embedder_db_empty": {
        "ar": "لا توجد صفوف ذاكرة بعد.",
        "en": "No memory rows yet.",
    },
    "settings.embedder_db_episodes": {
        "ar": "الأحداث",
        "en": "Episodes",
    },
    "settings.embedder_db_hint": {
        "ar": "تُجمَّع الصفوف حسب النموذج الذي ضمّنها. تعدد الإصدارات يضعف الاسترجاع — أعد البناء لتوحيدها.",
        "en": "Rows are grouped by the model that embedded them. Mixed versions degrade recall — rebuild to unify.",
    },
    "settings.embedder_db_title": {
        "ar": "تركيبة فضاء المتجهات في الذاكرة",
        "en": "Memory vector-space composition",
    },
    "settings.embedder_db_version": {
        "ar": "إصدار النموذج",
        "en": "Model version",
    },
    "settings.embedder_dim": {
        "ar": "البُعد",
        "en": "Dimension",
    },
    "settings.embedder_dim_hint": {
        "ar": "يجب أن يطابق حجم مخرجات النموذج. الإعدادات الجاهزة تملؤه تلقائيًا.",
        "en": "Must match the model's output size. Presets fill this automatically.",
    },
    "settings.embedder_hint": {
        "ar": "نموذج التضمين يشغّل استرجاع الذاكرة الدلالي. تُحفظ التغييرات هنا وتُطبَّق بعد إعادة تشغيل الخادم (يُحمَّل النموذج مرة واحدة عند الإقلاع).",
        "en": "The embedding model powers semantic memory recall. Changes are saved here and applied after a server restart (the model loads once at boot).",
    },
    "settings.embedder_manual_hint": {
        "ar": "فضّل الزر أعلاه. من جذر المستودع، يقوم سكربت CLI بنفس العمل (يتطلب إعادة تشغيل الخادم بعد ذلك):",
        "en": "Prefer the button above. From the repo root, the CLI script does the same (requires a server restart afterwards):",
    },
    "settings.embedder_manual_title": {
        "ar": "بديل يدوي",
        "en": "Manual fallback",
    },
    "settings.embedder_model": {
        "ar": "النموذج",
        "en": "Model",
    },
    "settings.embedder_model_custom": {
        "ar": "نموذج مخصص…",
        "en": "Custom model…",
    },
    "settings.embedder_model_does_not_exist": {
        "ar": "هذا النموذج غير موجود على Hugging Face، لذلك لا تصنع كاظمه به أي متجهات للبحث. اختر نموذجًا آخر.",
        "en": "This model does not exist on Hugging Face, so Kazma makes no search vectors with it. Choose another model.",
    },
    "settings.embedder_model_hint": {
        "ar": "BAAI/bge-m3 هو الافتراضي متعدد اللغات الموصى به (1024 بُعدًا). تغيير النموذج يتطلب إعادة بناء حتى تبقى كل الصفوف في نفس فضاء المتجهات.",
        "en": "BAAI/bge-m3 is the recommended multilingual default (1024-dim). Switching models requires a rebuild so all rows live in the same vector space.",
    },
    "settings.embedder_provider": {
        "ar": "المزود",
        "en": "Provider",
    },
    "settings.embedder_provider_hint": {
        "ar": "المحلي يعمل دون اتصال على هذا الجهاز. البعيد يستدعي نقطة /embeddings (NVIDIA NIM, TEI, …).",
        "en": "Local runs fully offline on this machine. Remote calls an /embeddings endpoint (NVIDIA NIM, TEI, …).",
    },
    "settings.embedder_provider_local": {
        "ar": "محلي (sentence-transformers)",
        "en": "Local (sentence-transformers)",
    },
    "settings.embedder_provider_remote": {
        "ar": "واجهة برمجية متوافقة مع OpenAI",
        "en": "OpenAI-compatible API",
    },
    "settings.embedder_rebuild_btn": {
        "ar": "إعادة بناء التضمينات",
        "en": "Rebuild embeddings",
    },
    "settings.embedder_rebuild_done": {
        "ar": "اكتملت إعادة البناء",
        "en": "Rebuild complete",
    },
    "settings.embedder_rebuild_error": {
        "ar": "فشلت إعادة البناء",
        "en": "Rebuild failed",
    },
    "settings.embedder_rebuild_hint": {
        "ar": "إعادة البناء تعيد ترميز الصفوف غير الموجودة أصلاً في فضاء المتجهات الحالي فقط (بعد تبديل النموذج يعني ذلك كل الصفوف)، ويحتفظ كل صف بمتجهه القديم حتى يُكتب الجديد. تُؤخذ نسخة احتياطية (memory_state.db.pre_reembed) عند كل إعادة بناء وتحل محل السابقة.",
        "en": "Rebuilding re-encodes only rows not already in the current vector space (after a model switch that is every row); each row keeps its old vector until the new one is written. A backup (memory_state.db.pre_reembed) is taken at each rebuild, replacing the last.",
    },
    "settings.embedder_rebuild_running": {
        "ar": "جارٍ إعادة البناء…",
        "en": "Rebuilding…",
    },
    "settings.embedder_restart_btn": {
        "ar": "إعادة تشغيل الخادم",
        "en": "Restart server",
    },
    "settings.embedder_restart_needed": {
        "ar": "إعادة تشغيل مطلوبة",
        "en": "Restart required",
    },
    "settings.embedder_restart_needed_hint": {
        "ar": "المُضمِّن الحالي يختلف عن الإعدادات المحفوظة. أعد تشغيل الخادم لتطبيق التغيير.",
        "en": "The running embedder differs from the saved config. Restart the server to apply the change.",
    },
    "settings.embedder_save": {
        "ar": "حفظ إعدادات المُضمِّن",
        "en": "Save embedder settings",
    },
    "settings.embedder_title": {
        "ar": "مُضمِّن الذاكرة",
        "en": "Memory Embedder",
    },
    # Standard or Light (embedding_profiles, 2026-12): the two named local
    # models, their measured costs, the machine's suggestion and the switch.
    "settings.embedder_profile_title": {
        "ar": "حجم النموذج",
        "en": "Model size",
    },
    "settings.embedder_profile_hint": {
        "ar": "تحفظ كاظمه كل ذكرى مع تضمينها: أرقام تمثّل معنى النص، فتجد الذكرى بمعناها لا بكلماتها وحدها. النموذج القياسي يجد أكثر ويحتاج ذاكرة أكبر، والخفيف لجهاز ذاكرته قليلة ويجد أقل قليلًا، ولا سيما بالعربية. يمكنك التبديل هنا متى شئت، والتبديل يعيد تضمين الذكريات المحفوظة.",
        "en": "Kazma keeps each memory with an embedding: numbers that stand for what the text means, so it finds a memory by its meaning and not only by its words. Standard finds the most and needs more memory; Light is for a PC with little memory and finds somewhat less, most of all in Arabic. You can switch here at any time; switching re-embeds the stored memories.",
    },
    "settings.embedder_profile_standard": {
        "ar": "قياسي (أفضل جودة)",
        "en": "Standard (best quality)",
    },
    "settings.embedder_profile_light": {
        "ar": "خفيف (للأجهزة الأصغر)",
        "en": "Light (for smaller PCs)",
    },
    "settings.embedder_profile_standard_what": {
        "ar": "النموذج الذي استخدمته كاظمه حتى الآن: الأفضل في إيجاد الذكريات، بالإنجليزية وبالعربية.",
        "en": "The model Kazma has used so far: the best at finding memories, in English and in Arabic.",
    },
    "settings.embedder_profile_light_what": {
        "ar": "لجهاز ذاكرته قليلة. يجد ذكريات أقل قليلًا من القياسي، ولا سيما بالعربية، ويُظهر معها ذكريات لا صلة لها أكثر.",
        "en": "For a PC with little memory. It finds somewhat fewer memories than Standard, most of all in Arabic, and shows more unrelated ones beside them.",
    },
    "settings.embedder_gb": {
        "ar": "{size} غيغابايت",
        "en": "{size} GB",
    },
    "settings.embedder_rows_here.zero": {
        "ar": "لا ذكريات هنا",
        "en": "{n} memories here",
    },
    "settings.embedder_rows_here.one": {
        "ar": "ذكرى واحدة هنا",
        "en": "{n} memory here",
    },
    "settings.embedder_rows_here.two": {
        "ar": "ذكريان هنا",
        "en": "{n} memories here",
    },
    "settings.embedder_rows_here.few": {
        "ar": "{n} ذكريات هنا",
        "en": "{n} memories here",
    },
    "settings.embedder_rows_here.many": {
        "ar": "{n} ذكرى هنا",
        "en": "{n} memories here",
    },
    "settings.embedder_rows_here.other": {
        "ar": "{n} ذكرى هنا",
        "en": "{n} memories here",
    },
    "settings.embedder_profile_cost": {
        "ar": "نحو {ram} من الذاكرة، وتنزيل {disk}.",
        "en": "About {ram} of memory, {disk} to download.",
    },
    "settings.embedder_profile_current": {
        "ar": "قيد الاستخدام",
        "en": "In use",
    },
    "settings.embedder_profile_custom_in_use": {
        "ar": "يستخدم هذا الخادم نموذجًا اخترته بنفسك في الإعدادات أدناه. اختر حجمًا هنا لتستبدله به، أو اتركه كما هو.",
        "en": "This server uses a model of your own, set in the form below. Pick a size here to replace it, or leave it as it is.",
    },
    "settings.embedder_suggest_low_ram": {
        "ar": "المقترح لهذا الجهاز: {name}. ذاكرته {ram}، والنموذج القياسي يحتاج منها نحو {need}.",
        "en": "Suggested for this PC: {name}. It has {ram} of memory, and the standard model needs about {need} of it.",
    },
    "settings.embedder_suggest_no_gpu_few_cores": {
        "ar": "المقترح لهذا الجهاز: {name}. لا بطاقة رسوميات فيه يستطيع النموذج استخدامها، وعدد أنوية معالجه {cores}، فسيكون النموذج القياسي بطيئًا عليه.",
        "en": "Suggested for this PC: {name}. It has no graphics card the model can use, and its processor core count is {cores}, so the standard model would be slow here.",
    },
    "settings.embedder_suggest_enough": {
        "ar": "المقترح لهذا الجهاز: {name}. ذاكرته {ram}، وهي تكفي النموذج القياسي.",
        "en": "Suggested for this PC: {name}. It has {ram} of memory, enough for the standard model.",
    },
    "settings.embedder_suggest_unknown": {
        "ar": "تعذّرت قراءة ذاكرة هذا الجهاز، فلا اقتراح: القياسي هو الافتراضي.",
        "en": "This PC's memory could not be read, so nothing is suggested: Standard is the default.",
    },
    "settings.embedder_switch_warning": {
        "ar": "التبديل يعيد تضمين كل ذكرى محفوظة بالنموذج الجديد ({rows}): نحو {time} على جهاز مكتبي سريع، وأطول على جهاز أبطأ. وإلى أن يُعاد تضمين الذكرى تجدها كاظمه بكلماتها وحدها.",
        "en": "Switching re-embeds every stored memory with the new model ({rows}): about {time} on a fast desktop, longer on a slower PC. Until a memory is re-embedded, Kazma finds it by its words only.",
    },
    "settings.embedder_switch_rows_unknown": {
        "ar": "التبديل يعيد تضمين كل ذكرى محفوظة بالنموذج الجديد، وتعذّر عدّها هنا. وإلى أن يُعاد تضمين الذكرى تجدها كاظمه بكلماتها وحدها.",
        "en": "Switching re-embeds every stored memory with the new model; how many could not be counted. Until a memory is re-embedded, Kazma finds it by its words only.",
    },
    "settings.embedder_switch_restart": {
        "ar": "يسري التبديل بعد إعادة التشغيل؛ ثم اضغط «إعادة بناء التضمينات»، وإلا نقلت الصيانة الذكريات قليلًا قليلًا. وتُرفض إعادة البناء قبل إعادة التشغيل، لأنها كانت ستعيد التضمين بالنموذج القديم.",
        "en": "The switch applies after a restart; then press Rebuild embeddings, or maintenance moves the memories over a few at a time. A rebuild before the restart is refused: it would re-embed with the old model.",
    },
    "settings.embedder_switch_download": {
        "ar": "النموذج الجديد ليس على هذا الجهاز بعد: أول تشغيل بعد التبديل ينزّله ({disk})، وينتظر البحث بالمعنى حتى يكتمل التنزيل.",
        "en": "The new model is not on this PC yet: the first start after the switch downloads it ({disk}), and meaning search waits until it has.",
    },
    "settings.embedder_switch_knowledge": {
        "ar": "تبدأ مكتبة المعرفة مستنداتها من جديد في فضاء النموذج الجديد: يتوقف البحث فيها بالمعنى حتى تعيد تضمينها، وهي تفعل ذلك بنفسها.",
        "en": "The Knowledge Library starts its documents over in the new model's space: its meaning search is off until it has re-embedded them, which it does on its own.",
    },
    "settings.embedder_switch_pgvector": {
        "ar": "متجهات الذاكرة في Postgres (جدول pgvector باسم {table}) تبقى بالحجم القديم، فيتوقف البحث المتجهي البعيد (عدم تطابق الأبعاد) حتى تسمّي الإعدادات ← الذاكرة جدولًا جديدًا وتُعاد بناء الذكريات.",
        "en": "Memory's vectors in Postgres (the pgvector table {table}) keep the old size, so remote vector search stops (dimension mismatch) until Settings → Memory names a new table and the memories are rebuilt.",
    },
    "settings.embedder_profile_saved": {
        "ar": "محفوظ: يسري بعد إعادة التشغيل",
        "en": "Saved: applies after a restart",
    },
    "settings.embedder_rebuild_restart_first": {
        "ar": "المحفوظ هو {saved}، لكن الذي ما زال يعمل هو {running}. أعد تشغيل الخادم أولًا ثم أعد البناء: إعادة البناء الآن كانت ستعيد التضمين بالنموذج القديم.",
        "en": "{saved} is saved, but {running} is still running. Restart the server first, then rebuild: a rebuild now would re-embed with the old model.",
    },
    "settings.embedder_switch_nothing_stored": {
        "ar": "لا ذكرى محفوظة بنموذج آخر، فلا شيء يحتاج إلى إعادة تضمين. يُستخدم النموذج الجديد بعد إعادة التشغيل.",
        "en": "No memory is stored with another model, so nothing needs re-embedding. The new model is used after a restart.",
    },
    "settings.embedder_switch_btn": {
        "ar": "التبديل إلى الحجم المختار",
        "en": "Switch to the size picked",
    },
    "settings.embedder_switch_title": {
        "ar": "التبديل إلى {name}؟",
        "en": "Switch to {name}?",
    },
    "settings.embedder_switch_confirm": {
        "ar": "بدّل",
        "en": "Switch",
    },
    "settings.embedder_switch_saved": {
        "ar": "حُفظ. أعد تشغيل الخادم ليستخدم النموذج الجديد، ثم اضغط «إعادة بناء التضمينات» لإعادة تضمين الذكريات.",
        "en": "Saved. Restart the server to use the new model, then press Rebuild embeddings to re-embed the memories.",
    },
    "settings.enable": {
        "ar": "تفعيل",
        "en": "Enable",
    },
    "settings.enable_hitl": {
        "ar": "تفعيل المشاركة البشرية",
        "en": "Enable Human-in-the-Loop",
    },
    "settings.enabled_label": {
        "ar": "مفعّل",
        "en": "Enabled",
    },
    "settings.english": {
        "ar": "الإنجليزية",
        "en": "English",
    },
    "settings.env_vars_json": {
        "ar": "متغيرات البيئة (JSON)",
        "en": "Environment Variables (JSON)",
    },
    "settings.export_config": {
        "ar": "تصدير الإعدادات",
        "en": "Export Configuration",
    },
    "settings.fetch": {
        "ar": "جلب",
        "en": "Fetch",
    },
    "settings.font_size": {
        "ar": "حجم الخط",
        "en": "Font Size",
    },
    "settings.gateway_adapters": {
        "ar": "محولات البوابة",
        "en": "Gateway Adapters",
    },
    "settings.gateway_adapters_desc": {
        "ar": "تُطبّق تغييرات المحولات تلقائياً عند الحفظ. استخدم هذا الزر لإعادة تحميل جميع المحولات يدوياً دون إعادة تشغيل الخادم.",
        "en": "Connector changes are auto-applied on save. Use this button to manually reload all adapters without restarting the server.",
    },
    "settings.gateway_restart_required": {
        "ar": "مطلوب إعادة تشغيل البوابة بعد حفظ تغييرات الموصلات.",
        "en": "Gateway restart required after saving connector changes.",
    },
    "settings.go_to_providers_connectors": {
        "ar": "انتقل إلى المزودون والموصلات",
        "en": "Go to Providers & Connectors",
    },
    "settings.guild_id": {
        "ar": "معرّف السيرفر",
        "en": "Guild ID",
    },
    "settings.imap_host": {
        "ar": "خادم IMAP",
        "en": "IMAP Host",
    },
    "settings.import_config": {
        "ar": "استيراد الإعدادات",
        "en": "Import Configuration",
    },
    "settings.import_configuration": {
        "ar": "استيراد الإعدادات",
        "en": "Import Configuration",
    },
    "settings.incoming_webhook_url": {
        "ar": "رابط الويب هوك الوارد",
        "en": "Incoming Webhook URL",
    },
    "settings.inject_custom_css": {
        "ar": "إدراج CSS مخصص (متقدم)",
        "en": "Inject custom CSS (advanced)",
    },
    "settings.installed_skills": {
        "ar": "المهارات المثبتة",
        "en": "Installed Skills",
    },
    "settings.kb_action.clear_chat": {
        "ar": "مسح المحادثة",
        "en": "clear chat",
    },
    "settings.kb_action.close_modal": {
        "ar": "إغلاق النافذة",
        "en": "close modal",
    },
    "settings.kb_action.focus_input": {
        "ar": "تركيز الإدخال",
        "en": "focus input",
    },
    "settings.kb_action.go_to_chat": {
        "ar": "الذهاب إلى المحادثة",
        "en": "go to chat",
    },
    "settings.kb_action.go_to_mcp": {
        "ar": "الذهاب إلى MCP",
        "en": "go to MCP",
    },
    "settings.kb_action.go_to_settings": {
        "ar": "الذهاب إلى الإعدادات",
        "en": "go to settings",
    },
    "settings.kb_action.go_to_skills": {
        "ar": "الذهاب إلى المهارات",
        "en": "go to skills",
    },
    "settings.kb_action.go_to_swarm": {
        "ar": "الذهاب إلى السرب",
        "en": "go to swarm",
    },
    "settings.kb_action.new_chat": {
        "ar": "محادثة جديدة",
        "en": "new chat",
    },
    "settings.kb_action.new_line": {
        "ar": "سطر جديد",
        "en": "new line",
    },
    "settings.kb_action.search_chats": {
        "ar": "بحث في المحادثات",
        "en": "search chats",
    },
    "settings.kb_action.send_message": {
        "ar": "إرسال رسالة",
        "en": "send message",
    },
    "settings.kb_action.toggle_sidebar": {
        "ar": "تبديل الشريط الجانبي",
        "en": "toggle sidebar",
    },
    "settings.kb_action.toggle_theme": {
        "ar": "تبديل المظهر",
        "en": "toggle theme",
    },
    "settings.kb_and": {
        "ar": "و",
        "en": "and",
    },
    "settings.kb_both_use": {
        "ar": "كلاهما يستخدم",
        "en": "both use",
    },
    "settings.kb_click_press": {
        "ar": "انقر واضغط المفاتيح",
        "en": "Click & press keys",
    },
    "settings.kb_press_keys": {
        "ar": "اضغط المفاتيح...",
        "en": "Press keys...",
    },
    "settings.keyboard_shortcuts": {
        "ar": "اختصارات لوحة المفاتيح",
        "en": "Keyboard Shortcuts",
    },
    "settings.language": {
        "ar": "اللغة",
        "en": "Language",
    },
    "settings.latest_version": {
        "ar": "(الحالي:",
        "en": "(current:",
    },
    "settings.layout": {
        "ar": "التخطيط",
        "en": "Layout",
    },
    "settings.left": {
        "ar": "يسار",
        "en": "Left",
    },
    "settings.light": {
        "ar": "فاتح",
        "en": "Light",
    },
    "settings.lines": {
        "ar": "سطور",
        "en": "lines",
    },
    "settings.llm_providers": {
        "ar": "مزودو النماذج",
        "en": "LLM Providers",
    },
    "settings.llm_providers_models": {
        "ar": "مزوّدو النماذج",
        "en": "LLM Providers",
    },
    "settings.models_subtab": {
        "ar": "النماذج",
        "en": "Models",
    },
    "settings.models_lede": {
        "ar": "ما تضبطه بنفسك للنماذج التي يمكنك اختيارها: أيها تستخدمه المحادثات الجديدة، وما يقدر عليه كل نموذج، وكم يكلّف. لا تغيّر كاظمه قيمك؛ ما يذكره المزوّد يملأ ما تتركه فارغًا فقط.",
        "en": "What you set by hand for the models you can choose: which one new chats use, what each model can do, and what it costs. Kazma never changes your values; what a provider reports fills in only what you leave empty.",
    },
    "settings.models_stat_models": {
        "ar": "النماذج",
        "en": "Models",
    },
    "settings.models_stat_used": {
        "ar": "مستخدمة خلال 30 يومًا",
        "en": "Used in 30 days",
    },
    "settings.models_stat_changed": {
        "ar": "بقيمك",
        "en": "Your values",
    },
    "settings.models_stat_unpriced": {
        "ar": "بلا سعر معروف",
        "en": "No known price",
    },
    "settings.models_change_default": {
        "ar": "غيّر النموذج الافتراضي",
        "en": "Change the default model",
    },
    "settings.models_filter_in_use": {
        "ar": "قيد الاستخدام",
        "en": "In use",
    },
    "settings.models_filter_all": {
        "ar": "كل النماذج",
        "en": "All models",
    },
    "settings.models_filter_provider": {
        "ar": "المزوّد",
        "en": "Provider",
    },
    "settings.models_all_providers": {
        "ar": "كل المزوّدين",
        "en": "All providers",
    },
    "settings.models_col_model": {
        "ar": "النموذج",
        "en": "Model",
    },
    "settings.models_col_window": {
        "ar": "نافذة السياق",
        "en": "Context window",
    },
    "settings.models_col_output": {
        "ar": "حد المخرجات",
        "en": "Output limit",
    },
    "settings.models_col_images": {
        "ar": "الصور",
        "en": "Images",
    },
    "settings.models_col_tools": {
        "ar": "الأدوات",
        "en": "Tools",
    },
    "settings.models_col_price": {
        "ar": "السعر لكل مليون رمز",
        "en": "Price per 1M tokens",
    },
    "settings.models_col_calls": {
        "ar": "الطلبات خلال 30 يومًا",
        "en": "Calls, 30 days",
    },
    "settings.models_tag_default": {
        "ar": "الافتراضي",
        "en": "Default",
    },
    "settings.models_cell_unknown": {
        "ar": "غير معروف",
        "en": "Not known",
    },
    "settings.models_price_pair": {
        "ar": "مدخلات ${input} · مخرجات ${output}",
        "en": "in ${input} · out ${output}",
    },
    "settings.models_none_match": {
        "ar": "لا نموذج يطابق.",
        "en": "No model matches.",
    },
    "settings.models_unsaved": {
        "ar": "تغييرات غير محفوظة",
        "en": "Unsaved changes",
    },
    "settings.models_edit_hint": {
        "ar": "اترك الحقل فارغًا ليُستخدم ما يقوله المزوّد أو كتالوج كاظمه.",
        "en": "Leave a field empty to use what the provider or Kazma's catalog says.",
    },
    "settings.load": {
        "ar": "تحميل",
        "en": "Load",
    },
    "settings.loading": {
        "ar": "جاري تحميل الإعدادات…",
        "en": "Loading settings…",
    },
    "settings.logging_format": {
        "ar": "تنسيق ملف السجل",
        "en": "File Log Format",
    },
    "settings.logging_format_json": {
        "ar": "JSON",
        "en": "JSON",
    },
    "settings.logging_format_text": {
        "ar": "نص",
        "en": "Text",
    },
    "settings.logging_level": {
        "ar": "مستوى السجل",
        "en": "Log Level",
    },
    "settings.logging_level_hint": {
        "ar": "يُطبّق فورًا. المستويات الأقل تسجّل تفاصيل أكثر.",
        "en": "Applies immediately. Lower levels log more detail.",
    },
    "settings.logging_restart_hint": {
        "ar": "تسري تغييرات التدوير والاحتفاظ بعد إعادة تشغيل الخادم. المستوى يُطبّق فورًا.",
        "en": "Rotation and retention changes take effect after a server restart. Level applies immediately.",
    },
    "settings.logging_retention": {
        "ar": "الاحتفاظ (أيام)",
        "en": "Retention (days)",
    },
    "settings.logging_retention_hint": {
        "ar": "يتدوير السجل يوميًا ويحذف تلقائيًا الملفات الأقدم من هذا عدد الأيام.",
        "en": "The log rotates daily and auto-deletes files older than this many days.",
    },
    "settings.logging_title": {
        "ar": "تسجيل الدخول",
        "en": "Logging",
    },
    "settings.task_runtime_on": {
        "ar": "وقت تشغيل المهام (مفعّل افتراضيًا)",
        "en": "Task runtime (on by default)",
    },
    "settings.task_runtime_help": {
        "ar": "مفعّل افتراضيًا. المحادثة تشغّل مهمة بخطة وميزانيات خطوات وبطاقة خطة. عند الإيقاف، كل دورة عادية بلا وقت تشغيل للمهام.",
        "en": "On by default. A chat runs a task with a plan, step budgets and a plan card. Off, every turn is a plain turn, with no task runtime.",
    },
    "settings.masked_placeholder_hint": {
        "ar": "اترك الحقل فارغًا للإبقاء على المفتاح الحالي. الصق المفتاح كاملًا فقط عند استبداله.",
        "en": "Leave blank to keep the current key. Paste a full key only when replacing it.",
    },
    "settings.max_context_tokens": {
        "ar": "أقصى رموز للسياق",
        "en": "Max Context Tokens",
    },
    "settings.max_tokens": {
        "ar": "أقصى عدد من الرموز",
        "en": "Max Tokens",
    },
    "settings.max_tool_rounds": {
        "ar": "الحد الأقصى لجولات الأدوات",
        "en": "Max tool rounds",
    },
    "settings.max_tool_rounds_help": {
        "ar": "كم جولة أدوات (ReAct) مسموحة لكل رسالة قبل أن يجب على كاظمه الإجابة. الافتراضي 15 (محادثة). استخدم عميق (30) أو بحث (40) للمهام الطويلة. النطاق 5–100. القيم الأعلى تستهلك رموزًا ووقتًا أكثر. احفظ إعدادات الوكيل بعد اختيار الإعداد المسبق.",
        "en": "How many supervisor tool rounds (ReAct) are allowed per chat turn before Kazma must answer. Default 15 (Chat). Use Deep (30) or Research (40) for long audits/smoke. Range 5–100. Higher values use more tokens and time. Click Save Agent after choosing a preset.",
    },
    "settings.max_tool_rounds_presets": {
        "ar": "إعدادات مسبقة للعمق",
        "en": "Depth presets",
    },
    "settings.mcp_servers": {
        "ar": "خوادم MCP",
        "en": "MCP Servers",
    },
    "settings.memory_backends_hint": {
        "ar": "الافتراضي SQLite محلي + تضمينات محلية. بدّل إلى تضمينات بعيدة أو قواعد متجهات دون تعديل YAML.",
        "en": "Default is local SQLite + local embeddings. Switch to remote embedders or vector DBs without editing YAML.",
    },
    "settings.memory_backends_title": {
        "ar": "خلفيات الذاكرة",
        "en": "Memory backends",
    },
    "settings.memory_embedder_crosslink": {
        "ar": "لإعادة بناء النموذج وتركيبة فضاء المتجهات، افتح المُضمِّن.",
        "en": "For model rebuild and vector-space composition, open Embedder.",
    },
    "settings.memory_explain_recall": {
        "ar": "شرح الاستدعاء — عرض قناة الاسترجاع لكل ذكرى في صف «الذاكرة المستخدمة» (fts5 / dense / ppr / session)",
        "en": "Explain recall — show each memory's retrieval channel in the Memory used row (fts5 / dense / ppr / session)",
    },
    "settings.memory_failover": {
        "ar": "التراجع عند تعطل البعيد",
        "en": "Failover if remote down",
    },
    "settings.memory_failover_empty": {
        "ar": "نتائج فارغة",
        "en": "Empty results",
    },
    "settings.memory_failover_local": {
        "ar": "الرجوع للمحلي",
        "en": "Fall back to local",
    },
    "settings.memory_failover_raise": {
        "ar": "إظهار الخطأ",
        "en": "Surface error",
    },
    "settings.memory_graph_neo4j": {
        "ar": "Neo4j (bolt — كتابة مزدوجة + طوبولوجيا عند الاتصال)",
        "en": "Neo4j (bolt — dual-write + primary topology when online)",
    },
    "settings.memory_graph_provider": {
        "ar": "مخزن الرسم البياني",
        "en": "Graph store",
    },
    "settings.memory_graph_sqlite": {
        "ar": "SQLite محلي (افتراضي — طوبولوجيا V2)",
        "en": "Local SQLite (default — V2 Belief Topology)",
    },
    "settings.memory_legacy_mode_button": {
        "ar": "استخدم ذاكرة واحدة",
        "en": "Use one memory",
    },
    "settings.memory_legacy_mode_notice": {
        "ar": "ما زال هذا التثبيت يحفظ الذاكرة لكل منصة أو لكل مستخدم، وهو إعداد قديم لم يعد متاحًا. تُحفظ الذاكرة الآن لكل مساحة. إذا أنهيته فستقرأ الأدوار ذاكرة واحدة من الدور التالي، وما حُفظ تحت الإعداد القديم يبقى في مكانه ويظهر عدده في صحة الذاكرة. لا يمكن اختيار الإعداد القديم مرة أخرى.",
        "en": "This install still keeps memory per platform or per user, an older setting that is no longer offered. Memory is kept per space now. If you end it, turns read one memory from the next turn; what was kept under the old setting stays where it is and is counted in memory health. The old setting cannot be chosen again.",
    },
    "settings.memory_isolation_title": {
        "ar": "عزل الذاكرة",
        "en": "Memory Isolation",
    },
    "settings.memory_kb_inject": {
        "ar": "حقن مكتبة المعرفة في كل دور محادثة (مع الذاكرة الشخصية)",
        "en": "Inject Knowledge Library into every chat turn (with personal memory)",
    },
    "settings.memory_kb_merge_hint": {
        "ar": "دمج مكتبة المعرفة في مسار المحادثة (حقن موسوم). المخازن تبقى منفصلة: لا يُحفظ نص المكتبة في ذاكرة المحادثة، والنتائج مسيّجة كمستندات غير موثوقة.",
        "en": "Merge Knowledge Library into the chat path (labeled inject). Stores stay separate: library text is never saved into chat memory, and hits are fenced as untrusted docs.",
    },
    "settings.memory_kb_merge_title": {
        "ar": "المعرفة + ذاكرة المحادثة",
        "en": "Knowledge + chat memory",
    },
    "settings.memory_kb_smart_search": {
        "ar": "بحث معرفة ذكي — حقن من كل المكتبات النشطة عند الأسئلة التقنية",
        "en": "Smart Knowledge search — inject from all active libraries on technical questions",
    },
    "settings.memory_kb_smart_search_hint": {
        "ar": "البحث الذكي يوسّع الحقن خارج auto-inject لكل مكتبة عندما تبدو الرسالة وثائق/API. شرح الاستدعاء يوسِم المصادر (fts5/dense/ppr) لمسبار لوحة التحكم.",
        "en": "Smart search expands inject beyond per-library auto-inject when the message looks like docs/API. Explain-recall tags hits (fts5/dense/ppr) for the Dashboard probe and debug.",
    },
    "settings.memory_mode": {
        "ar": "الوضع",
        "en": "Mode",
    },
    "settings.memory_mode_hybrid": {
        "ar": "هجين",
        "en": "Hybrid",
    },
    "settings.memory_mode_local": {
        "ar": "محلي فقط",
        "en": "Local only",
    },
    "settings.memory_mode_remote": {
        "ar": "بعيد أولًا",
        "en": "Remote-first",
    },
    "settings.memory_moved_hint": {
        "ar": "عزل الذاكرة ودمج المعرفة والخلفيات (Neo4j وQdrant وPostgres) في تبويب الذاكرة.",
        "en": "Memory isolation, Knowledge merge, and backends (Neo4j, Qdrant, Postgres) live on the Memory tab.",
    },
    "settings.memory_neo4j_driver_hint": {
        "ar": "يتطلب حزمة Python في بيئة كاظمه: pip install neo4j (تثبيت خادم Neo4j وحده لا يكفي).",
        "en": "Requires Python package in Kazma venv: pip install neo4j (installing the Neo4j Desktop/server alone is not enough).",
    },
    "settings.memory_neo4j_hint": {
        "ar": "الافتراضي SQLite (طوبولوجيا معتقدات V2). اختر Neo4j لكتابة مزدوجة واستخدامه في لوحة الرسم عند الاتصال. المعتقدات تبقى في SQLite.",
        "en": "Default is SQLite (V2 Belief Topology). Choose Neo4j to dual-write triples and use Neo4j for the Dashboard graph when online. Personal beliefs stay in SQLite.",
    },
    "settings.memory_neo4j_password": {
        "ar": "كلمة مرور Neo4j",
        "en": "Neo4j password",
    },
    "settings.memory_neo4j_step1": {
        "ar": "اختر Neo4j وأدخل رابط bolt وكلمة المرور",
        "en": "Select Neo4j in the dropdown, enter bolt URL + password",
    },
    "settings.memory_neo4j_step2": {
        "ar": "انقر حفظ الخلفيات (الحفظ إلزامي — كتابة الرابط وحده لا يكفي)",
        "en": "Click Save backends (must save — typing URL alone does nothing)",
    },
    "settings.memory_neo4j_step3": {
        "ar": "انقر اختبار Neo4j — يجب أن يظهر Connected",
        "en": "Click Test Neo4j — must say Connected",
    },
    "settings.memory_neo4j_step4": {
        "ar": "تُحدِّث كاظمه النسخة في Neo4j بنفسها كل 15 دقيقة؛ زر مزامنة المعتقدات يفعل ذلك الآن",
        "en": "Kazma brings the copy in Neo4j up to date by itself every 15 minutes; Sync beliefs → Neo4j does it now",
    },
    "settings.memory_neo4j_title": {
        "ar": "رسم المعتقدات — Neo4j (اختياري)",
        "en": "Belief graph — Neo4j (optional)",
    },
    "settings.memory_neo4j_url": {
        "ar": "رابط Neo4j bolt",
        "en": "Neo4j bolt URL",
    },
    "settings.memory_neo4j_user": {
        "ar": "اسم مستخدم Neo4j",
        "en": "Neo4j username",
    },
    "settings.memory_rebuild": {
        "ar": "إعادة بناء التضمينات…",
        "en": "Rebuild embeddings…",
    },
    "settings.memory_reset_local": {
        "ar": "إعادة ضبط للمحلي",
        "en": "Reset to local",
    },
    "settings.memory_save_backends": {
        "ar": "حفظ الخلفيات",
        "en": "Save backends",
    },
    "settings.memory_state_provider": {
        "ar": "حالة مشتركة (مرآة متعددة النسخ)",
        "en": "Shared state (multi-replica mirror)",
    },
    "settings.memory_sync_neo4j": {
        "ar": "مزامنة المعتقدات → Neo4j",
        "en": "Sync beliefs → Neo4j",
    },
    "settings.memory_sync_postgres": {
        "ar": "مزامنة المعتقدات + الحلقات → Postgres",
        "en": "Sync beliefs + episodes → Postgres",
    },
    "settings.memory_test_embed": {
        "ar": "اختبار التضمين",
        "en": "Test embed",
    },
    "settings.memory_test_neo4j": {
        "ar": "اختبار Neo4j",
        "en": "Test Neo4j",
    },
    "settings.memory_test_vector": {
        "ar": "اختبار المتجه",
        "en": "Test vector",
    },
    "settings.memory_vector_provider": {
        "ar": "مزود المتجهات",
        "en": "Vector provider",
    },
    "settings.min_8_chars": {
        "ar": "8 أحرف على الأقل",
        "en": "Min 8 characters",
    },
    "settings.model_comparison": {
        "ar": "مقارنة النماذج",
        "en": "Model Comparison",
    },
    "settings.model_name": {
        "ar": "اسم النموذج",
        "en": "Model Name",
    },
    "settings.models_comma": {
        "ar": "النماذج (مفصولة بفواصل، أو اتركها فارغة لاكتشاف تلقائي)",
        "en": "Models (comma-separated, or leave empty to auto-discover)",
    },
    "settings.models_label": {
        "ar": "النماذج:",
        "en": "Models:",
    },
    "settings.models_to_compare": {
        "ar": "النماذج للمقارنة (مفصولة بفواصل)",
        "en": "Models to compare (comma-separated)",
    },
    "settings.name_id": {
        "ar": "الاسم (المعرّف)",
        "en": "Name (ID)",
    },
    "settings.new_password": {
        "ar": "كلمة المرور الجديدة",
        "en": "New Password",
    },
    "settings.providers_load_failed": {"en": "Could not load the provider list.", "ar": "تعذّر تحميل قائمة المزوّدين."},
    "settings.connectors_load_failed": {"en": "Could not load connectors.", "ar": "تعذّر تحميل الموصلات."},
    "settings.profiles_load_failed": {"en": "Could not load saved model profiles.", "ar": "تعذّر تحميل ملفات النماذج المحفوظة."},
    "settings.mcp_servers_load_failed": {"en": "Could not load MCP servers.", "ar": "تعذّر تحميل خوادم MCP."},
    "settings.skills_load_failed": {"en": "Could not load skills.", "ar": "تعذّر تحميل المهارات."},
    "settings.tools_load_failed": {"en": "Could not load tools.", "ar": "تعذّر تحميل الأدوات."},
    "settings.logs_load_failed": {"en": "Could not load logs.", "ar": "تعذّر تحميل السجلات."},
    "settings.backups_load_failed": {"en": "Could not load backup history.", "ar": "تعذّر تحميل سجل النسخ الاحتياطية."},
    "settings.api_tokens_load_failed": {"en": "Could not load API tokens.", "ar": "تعذّر تحميل رموز API."},
    "settings.sessions_load_failed": {"en": "Could not load active sessions.", "ar": "تعذّر تحميل الجلسات النشطة."},
    "settings.platform_users_load_failed": {"en": "Could not load platform users.", "ar": "تعذّر تحميل مستخدمي المنصة."},
    "settings.tenants_load_failed": {"en": "Could not load tenants.", "ar": "تعذّر تحميل المستأجرين."},
    "settings.email_accounts_load_failed": {"en": "Could not load email accounts.", "ar": "تعذّر تحميل حسابات البريد الإلكتروني."},
    "settings.voices_load_failed": {"en": "Could not load voices.", "ar": "تعذّر تحميل الأصوات."},
    "settings.packages_load_failed": {"en": "Could not load packages.", "ar": "تعذّر تحميل الحزم."},
    "settings.no_active_sessions": {
        "ar": "لا توجد جلسات نشطة",
        "en": "No active sessions",
    },
    "settings.no_api_tokens": {
        "ar": "لا توجد رموز API",
        "en": "No API tokens",
    },
    "settings.no_connectors": {
        "ar": "لا توجد موصلات مُعدّة. انقر على \"إضافة موصل\" للبدء.",
        "en": "No connectors configured. Click \"Add Connector\" to get started.",
    },
    "settings.no_description": {
        "ar": "لا يوجد وصف",
        "en": "No description",
    },
    "settings.no_logs_available": {
        "ar": "لا توجد سجلات متاحة",
        "en": "No logs available",
    },
    "settings.no_mcp_servers": {
        "ar": "لا توجد خوادم MCP مُعدة. أضف واحداً لتوسيع قدرات أدوات كاظمه.",
        "en": "No MCP servers configured. Add one to extend Kazma's tool capabilities.",
    },
    "settings.no_platform_users": {
        "ar": "لا يوجد مستخدمون بعد. أضف مستخدماً أعلاه، أو استمر باستخدام سر الخادم.",
        "en": "No platform users yet. Add one above, or keep using the shared server secret.",
    },
    "settings.no_providers": {
        "ar": "لا يوجد مزودون مُعدّون. انقر على \"إضافة مزود\" للبدء.",
        "en": "No providers configured. Click \"Add Provider\" to get started.",
    },
    "settings.no_response": {
        "ar": "لا توجد استجابة",
        "en": "No response",
    },
    "settings.no_saved_profiles": {
        "ar": "لا توجد ملفات محفوظة. أدخل اسم ملف أعلاه وانقر على \"حفظ الملف\".",
        "en": "No saved profiles. Enter a profile name above and click \"Save Profile\".",
    },
    "settings.no_skills": {
        "ar": "لا توجد مهارات مثبتة. تصفح سوق المهارات لإضافة قدرات.",
        "en": "No skills installed. Browse the skill marketplace to add capabilities.",
    },
    "settings.no_tools": {
        "ar": "لا توجد أدوات مسجلة. تُضاف الأدوات عبر خوادم MCP أو تعريفات الأدوات المحلية.",
        "en": "No tools registered. Tools are added via MCP servers or local tool definitions.",
    },
    "settings.nonstop_backoff_base": {
        "ar": "أساس التراجع (ثانية)",
        "en": "Backoff Base (seconds)",
    },
    "settings.nonstop_backoff_max": {
        "ar": "أقصى تراجع (ثانية)",
        "en": "Backoff Max (seconds)",
    },
    "settings.nonstop_enabled": {
        "ar": "تفعيل الوضع المتواصل",
        "en": "Enable Non-Stop Mode",
    },
    "settings.nonstop_failover_chain": {
        "ar": "سلسلة التبديل الاحتياطي (معرّفات مفصولة بفواصل)",
        "en": "Failover Chain (comma-separated model ids)",
    },
    "settings.nonstop_failover_cooldown": {
        "ar": "فترة تهدئة التبديل (ثانية)",
        "en": "Failover Cooldown (seconds)",
    },
    "settings.nonstop_failover_enabled": {
        "ar": "تفعيل التبديل الاحتياطي للنموذج",
        "en": "Enable Model Failover",
    },
    "settings.nonstop_hint": {
        "ar": "تنفيذ خاضع للمراقبة: كشف التوقف، استرجاع نقاط الحفظ، استعادة تلقائية محدودة، وتبديل النموذج الاحتياطي. يعمل فورًا؛ معطّل افتراضيًا.",
        "en": "Supervised execution: stall detection, checkpoint rollback, bounded auto-recovery, and model failover. Applies live; off by default.",
    },
    "settings.nonstop_ledger": {
        "ar": "تسجيل سجل لكل استدعاء نموذج",
        "en": "Record per-call LLM ledger",
    },
    "settings.nonstop_max_recovery": {
        "ar": "أقصى محاولات استعادة",
        "en": "Max Recovery Attempts",
    },
    "settings.nonstop_stall": {
        "ar": "حد كشف التوقف (ثانية)",
        "en": "Stall Threshold (seconds)",
    },
    "settings.nonstop_title": {
        "ar": "التشغيل المتواصل والإصلاح الذاتي",
        "en": "Non-Stop & Self-Healing",
    },
    "settings.nonstop_tool_timeout": {
        "ar": "مهلة الأداة (ثانية، 0 = معطّل)",
        "en": "Per-Tool Timeout (seconds, 0 = disabled)",
    },
    "settings.offsite_desc": {
        "ar": "إرسال كل نسخة احتياطية مضغوطة وغير مشفرة إلى تخزينك السحابي — Google Drive أو OneDrive أو WD MyCloud/NAS أو S3/B2. من يستطيع قراءة ذلك التخزين يستطيع قراءة محادثاتك وذاكرتك وإعداداتك (ملف ‎.env لا يُرسل). لنسخة لا تفتحها إلا كلمة مرور النسخ الاحتياطي في كاظمه، استخدم «نسخة سحابية مشفرة» أعلاه.",
        "en": "Send every backup, zipped and not encrypted, to your cloud storage — Google Drive, OneDrive, WD MyCloud/NAS, or S3/B2. Anyone who can read that storage can read your chats, memory and settings (the .env file is left out). For a copy only Kazma's backup passphrase opens, use Encrypted cloud copy above.",
    },
    "settings.offsite_enabled": {
        "ar": "أرسل نسخة غير مشفرة (ملفاً مضغوطاً) بعد كل نسخة احتياطية",
        "en": "Send an unencrypted copy (a zip) after each backup",
    },
    "settings.offsite_heading": {
        "ar": "نسخ احتياطي خارجي (مزامنة سحابية) — غير مشفر",
        "en": "Offsite Backup (Cloud Sync) — not encrypted",
    },
    "settings.offsite_provider": {
        "ar": "مزود الخدمة السحابية",
        "en": "Cloud Provider",
    },
    "settings.offsite_provider_select": {
        "ar": "اختر مزوداً",
        "en": "Select a provider",
    },
    "settings.offsite_remote": {
        "ar": "المسار البعيد",
        "en": "Remote Path",
    },
    "settings.offsite_remote_hint": {
        "ar": "التنسيق: اسم-البعيد:المجلد (مثال: kazma-backup:kazma-backups)",
        "en": "Format: remote-name:folder (e.g. kazma-backup:kazma-backups)",
    },
    "settings.offsite_save": {
        "ar": "حفظ",
        "en": "Save",
    },
    "settings.offsite_saved": {
        "ar": "تم حفظ إعدادات النسخ الاحتياطي الخارجي.",
        "en": "Offsite backup configuration saved.",
    },
    "settings.offsite_test": {
        "ar": "اختبار الاتصال",
        "en": "Test Connection",
    },
    "settings.oidc_enabled": {
        "ar": "OIDC مفعّل",
        "en": "OIDC enabled",
    },
    "settings.outgoing_webhook_url": {
        "ar": "رابط الويب هوك الصادر",
        "en": "Outgoing Webhook URL",
    },
    "settings.parameters": {
        "ar": "المعاملات:",
        "en": "Parameters:",
    },
    "settings.password": {
        "ar": "كلمة المرور",
        "en": "Password",
    },
    "settings.password_min8": {
        "ar": "كلمة المرور (٨ على الأقل)",
        "en": "password (min 8)",
    },
    "settings.paste_yaml_json": {
        "ar": "الصق إعدادات YAML أو JSON هنا…",
        "en": "Paste YAML or JSON configuration here…",
    },
    "settings.personality_templates": {
        "ar": "قوالب الشخصية",
        "en": "Personality Templates",
    },
    "settings.platform_connectors": {
        "ar": "موصلات المنصات",
        "en": "Platform Connectors",
    },
    "settings.platform_users": {
        "ar": "مستخدمو المنصة",
        "en": "Platform users",
    },
    "settings.platform_users_help": {
        "ar": "التحكم متعدد المستخدمين (عارض / مشغّل / مسؤول).",
        "en": "Multi-user access control (viewer / operator / admin).",
    },
    "settings.postgres_ready": {
        "ar": "Postgres جاهز للتكرار",
        "en": "Postgres multi-replica ready",
    },
    "settings.preset": {
        "ar": "القالب",
        "en": "Preset",
    },
    "settings.profile_name": {
        "ar": "اسم الملف (حفظ باسم)",
        "en": "Profile Name (save as)",
    },
    "settings.provider": {
        "ar": "المزود",
        "en": "Provider",
    },
    "settings.proxy_country": {
        "ar": "الدولة (اختياري)",
        "en": "Country (optional)",
    },
    "settings.proxy_exit_ip": {
        "ar": "IP الخروج",
        "en": "Exit IP",
    },
    "settings.proxy_hint": {
        "ar": "إضافة اختيارية لمقاومة حظر IP. يمر كشط الويب عبر هذا البروكسي فقط عندما يضبط ملف ‎.env ‎KAZMA_ACQUISITION_MODE=local_first_with_remote_fallback ويحتوي ‎KAZMA_ACQUISITION_REMOTE_PROVIDERS على proxy، ثم يُعاد تحميل كاظمه. اتركه معطلاً للجلب المباشر.",
        "en": "Opt-in addon for resilience to IP blocks. Web scraping routes through this proxy only when .env sets KAZMA_ACQUISITION_MODE=local_first_with_remote_fallback and KAZMA_ACQUISITION_REMOTE_PROVIDERS includes proxy, then Kazma is reloaded. Leave disabled for direct fetching.",
    },
    "settings.proxy_policy_on": {
        "ar": "سياسة الجلب تسمح بالبروكسي: تستخدمه كاظمه عند تفعيله.",
        "en": "The acquisition policy allows the proxy: Kazma uses it when enabled.",
    },
    "settings.proxy_policy_off": {
        "ar": "لا تستخدم كاظمه هذا البروكسي الآن: اضبط ‎KAZMA_ACQUISITION_MODE=local_first_with_remote_fallback وأضف proxy إلى ‎KAZMA_ACQUISITION_REMOTE_PROVIDERS في ‎.env، ثم أعد تحميل كاظمه.",
        "en": "Kazma does not use this proxy now: set KAZMA_ACQUISITION_MODE=local_first_with_remote_fallback and add proxy to KAZMA_ACQUISITION_REMOTE_PROVIDERS in .env, then reload Kazma.",
    },
    "settings.proxy_host": {
        "ar": "المضيف",
        "en": "Host",
    },
    "settings.proxy_network": {
        "ar": "نوع الشبكة",
        "en": "Network type",
    },
    "settings.proxy_network_mixed": {
        "ar": "مختلط",
        "en": "Mixed",
    },
    "settings.proxy_network_mobile": {
        "ar": "محمول",
        "en": "Mobile",
    },
    "settings.proxy_network_residential": {
        "ar": "سكني",
        "en": "Residential",
    },
    "settings.proxy_none": {
        "ar": "لا شيء (مباشر)",
        "en": "None (direct)",
    },
    "settings.proxy_password": {
        "ar": "كلمة المرور",
        "en": "Password",
    },
    "settings.proxy_port": {
        "ar": "المنفذ",
        "en": "Port",
    },
    "settings.proxy_provider": {
        "ar": "المزود",
        "en": "Provider",
    },
    "settings.proxy_save": {
        "ar": "حفظ البروكسي",
        "en": "Save Proxy",
    },
    "settings.proxy_saved": {
        "ar": "تم حفظ إعدادات البروكسي",
        "en": "Proxy settings saved",
    },
    "settings.proxy_sticky": {
        "ar": "جلسة ثابتة (نفس IP عبر الطلبات)",
        "en": "Sticky session (same IP across requests)",
    },
    "settings.proxy_test": {
        "ar": "اختبار الاتصال",
        "en": "Test Connection",
    },
    "settings.proxy_title": {
        "ar": "مزود البروكسي",
        "en": "Proxy Provider",
    },
    "settings.proxy_username": {
        "ar": "اسم المستخدم",
        "en": "Username",
    },
    "settings.python": {
        "ar": "بايثون",
        "en": "Python",
    },
    "settings.refresh_gateway": {
        "ar": "تحديث البوابة",
        "en": "Refresh Gateway",
    },
    "settings.refreshing": {
        "ar": "جارٍ التحديث...",
        "en": "Refreshing...",
    },
    "settings.release_notes": {
        "ar": "ملاحظات الإصدار",
        "en": "Release notes",
    },
    "settings.remove_model": {
        "ar": "إزالة النموذج من القائمة",
        "en": "Remove model from list",
    },
    "settings.reset_to_defaults": {
        "ar": "إعادة التعيين للافتراضي",
        "en": "Reset to Defaults",
    },
    "settings.revoke": {
        "ar": "إلغاء",
        "en": "Revoke",
    },
    "settings.right": {
        "ar": "يمين",
        "en": "Right",
    },
    "settings.role": {
        "ar": "الدور",
        "en": "Role",
    },
    "settings.run_comparison": {
        "ar": "تشغيل المقارنة",
        "en": "Run Comparison",
    },
    "settings.running": {
        "ar": "جاري التشغيل…",
        "en": "Running…",
    },
    "settings.running_latest": {
        "ar": "تعمل بأحدث إصدار",
        "en": "Running the latest version",
    },
    "settings.safety_hitl": {
        "ar": "الأمان (الموافقة البشرية)",
        "en": "Safety (HITL)",
    },
    "settings.save": {
        "ar": "حفظ",
        "en": "Save",
    },
    "settings.save_agent": {
        "ar": "حفظ الوكيل",
        "en": "Save Agent",
    },
    "settings.save_appearance": {
        "ar": "حفظ المظهر",
        "en": "Save Appearance",
    },
    "settings.save_context": {
        "ar": "حفظ إعدادات السياق",
        "en": "Save Context Settings",
    },
    "settings.save_logging": {
        "ar": "حفظ إعدادات السجل",
        "en": "Save Logging",
    },
    "settings.save_nonstop": {
        "ar": "حفظ إعدادات التشغيل المتواصل",
        "en": "Save Non-Stop Settings",
    },
    "settings.save_profile": {
        "ar": "حفظ الملف",
        "en": "Save Profile",
    },
    "settings.save_safety": {
        "ar": "حفظ إعدادات الأمان",
        "en": "Save Safety Settings",
    },
    "settings.save_chat_reasoning": {
        "ar": "حفظ مستوى التفكير",
        "en": "Save reasoning level",
    },
    "settings.save_checkpoint_retention": {
        "ar": "حفظ مدة الاحتفاظ",
        "en": "Save Retention",
    },
    "settings.save_swarm_retention": {
        "ar": "حفظ مدة الاحتفاظ",
        "en": "Save Retention",
    },
    "settings.save_turn_timeout": {
        "ar": "حفظ حد الوقت",
        "en": "Save Time Limit",
    },
    "settings.saved": {
        "ar": "تم الحفظ",
        "en": "Saved",
    },
    "settings.provider_check.api_key_required": {
        "ar": "هذا المزوّد يحتاج إلى مفتاح API.",
        "en": "This provider needs an API key.",
    },
    "settings.provider_check.key_undecryptable": {
        "ar": "يوجد مفتاح محفوظ، لكن الخزنة لا تستطيع فك تشفيره: KAZMA_VAULT_KEY مفقود أو تغيّر. أعده بدل لصق المفتاح من جديد.",
        "en": "A key is saved, but the vault cannot decrypt it: KAZMA_VAULT_KEY is missing or changed. Restore it rather than pasting the key again.",
    },
    "settings.provider_check.unknown_provider": {
        "ar": "لا يوجد مزوّد بهذا الاسم.",
        "en": "There is no provider by that name.",
    },
    "settings.provider_check.no_base_url": {
        "ar": "ليس للمزوّد عنوان.",
        "en": "The provider has no address.",
    },
    "settings.provider_check.key_refused": {
        "ar": "رفض المزوّد هذا المفتاح.",
        "en": "The provider refused this key.",
    },
    "settings.provider_check.no_credit": {
        "ar": "لم يبقَ رصيد لهذا المفتاح (HTTP 402).",
        "en": "This key has no credit left (HTTP 402).",
    },
    "settings.provider_check.not_found": {
        "ar": "ليس لدى المزوّد هذا النموذج، أو أن العنوان خاطئ.",
        "en": "The provider has no such model, or the address is wrong.",
    },
    "settings.provider_check.rate_limited": {
        "ar": "المزوّد يحدّ من عدد الطلبات. اختبر بعد دقيقة.",
        "en": "The provider is limiting how often it may be called. Test again in a minute.",
    },
    "settings.provider_check.unreachable": {
        "ar": "تعذّر الوصول إلى المزوّد: تحقق من العنوان والشبكة.",
        "en": "The provider could not be reached: check the address and the network.",
    },
    "settings.provider_check.agent_key_refused": {
        "ar": "لم يقبل Google هذا المفتاح. أنشئ مفتاحًا جديدًا في بيانات الاعتماد، مقيّدًا بواجهة Agent Platform API.",
        "en": "Google did not accept this key. Make a new one in Credentials, restricted to Agent Platform API.",
    },
    "settings.provider_check.agent_api_off": {
        "ar": "فعّل Agent Platform API لهذا المشروع ({project}).",
        "en": "Turn on Agent Platform API for this project ({project}).",
    },
    "settings.provider_check.agent_model_location": {
        "ar": "النموذج {model} غير متاح في {location}، لكنه أجاب في global. اجعل المنطقة global، أو اختر نموذجًا آخر.",
        "en": "{model} is not served at {location}, but it answered at global. Set the location to global, or choose another model.",
    },
    "settings.provider_check.agent_model_unknown": {
        "ar": "لا يقدّم Google النموذج {model} في global (HTTP 404). ربما أُوقف أو كُتب اسمه خطأً: اختر نموذجًا آخر.",
        "en": "Google does not serve {model} at global (HTTP 404). It may be retired or misspelled: choose another model.",
    },
    "settings.provider_check.agent_model_nowhere": {
        "ar": "لا يقدّم Google النموذج {model} في {location} ولا في global (HTTP 404). ربما أُوقف أو كُتب اسمه خطأً: اختر نموذجًا آخر.",
        "en": "Google does not serve {model} at {location} or at global (HTTP 404). It may be retired or misspelled: choose another model.",
    },
    "settings.provider_check.agent_model_unchecked": {
        "ar": "النموذج {model} غير متاح في {location} (HTTP 404). وتعذّر فحص النموذج نفسه في global.",
        "en": "{model} is not served at {location} (HTTP 404). The same model could not be checked at global.",
    },
    "settings.provider_check.agent_prepaid": {
        "ar": "يُحتسب هذا كمفتاح AI Studio بلا رصيد مدفوع مسبقًا؛ استخدم هنا مفتاحًا من Cloud Console.",
        "en": "This is billed as an AI Studio key with no prepaid balance; use a Cloud Console key here.",
    },
    "settings.provider_check.agent_quota": {
        "ar": "يحد Google من هذا المفتاح (الحصة). انتظر ثم أعد المحاولة.",
        "en": "Google is limiting this key (quota). Wait and try again.",
    },
    "settings.provider_check.agent_unreachable": {
        "ar": "تعذّر الوصول إلى Google. تحقق من الشبكة ثم أعد المحاولة.",
        "en": "Google could not be reached. Check the network and try again.",
    },
    "settings.provider_check.agent_connected": {
        "ar": "تم الاتصال: أجاب {model}.",
        "en": "Connected: {model} answered.",
    },
    "settings.provider_check.studio_use_agent": {
        "ar": "يُحتسب هذا المفتاح كرصيد AI Studio المدفوع مسبقًا، وهذا الرصيد فارغ. يمكن استخدام المشروع نفسه عبر Google Agent Platform، ويُحتسب على حساب Cloud.",
        "en": "This key is billed as Google AI Studio prepaid, and that balance is empty. The same project can be used through Google Agent Platform, billed to the Cloud account.",
    },
    "settings.provider_check.empty": {
        "ar": "أجاب المزوّد بلا شيء.",
        "en": "The provider answered with nothing.",
    },
    "settings.provider_check.provider_error": {
        "ar": "أخفق المزوّد في الإجابة.",
        "en": "The provider failed to answer.",
    },
    "settings.provider_check.request_refused": {
        "ar": "رفض المزوّد الطلب.",
        "en": "The provider refused the request.",
    },
    "settings.provider_check.unusable_answer": {
        "ar": "أجاب المزوّد، لكن ليس بإجابة نموذج.",
        "en": "The provider answered, but not with a model answer.",
    },
    "settings.provider_check.timeout": {
        "ar": "لم يُجب النموذج خلال دقيقة.",
        "en": "The model did not answer within a minute.",
    },
    "settings.provider_check.failed": {
        "ar": "أخفق الاختبار.",
        "en": "The test failed.",
    },
    "settings.provider_check.speech_only": {
        "ar": "النماذج المعروضة نماذج كلام، لا محادثة. اكتب نموذج محادثة.",
        "en": "The listed models are speech models, not chat. Type a chat model.",
    },
    "settings.provider_check.speech_provider": {
        "ar": "هذا المزوّد يقدّم خدمات الكلام، لا الدردشة: لا ترسل له كاظمه رسالة دردشة، فلا شيء يُختبر هنا. اضبط الكلام في الإعدادات ← الصوت.",
        "en": "This provider serves speech, not chat: Kazma sends it no chat message, so there is nothing to test here. Set speech up in Settings → Voice.",
    },
    "settings.provider_check.list_failed": {
        "ar": "تعذّر عرض نماذج المزوّد. اكتب نموذجًا واختبر.",
        "en": "The provider's models could not be listed. Type a model and test.",
    },
    "settings.provider_check.no_model": {
        "ar": "لا نموذج لتجربته: اكتب واحدًا واختبر.",
        "en": "There is no model to try: type one and test.",
    },
    "settings.save_untested": {
        "ar": "احفظ على أي حال",
        "en": "Save anyway",
    },
    "settings.save_untested_title": {
        "ar": "الحفظ بلا اختبار ناجح؟",
        "en": "Save without a working test?",
    },
    "settings.save_untested_body": {
        "ar": "لم يحصل الاختبار على إجابة من هذا المزوّد. تحفظه كاظمه كما هو، وتفشل المحادثة معه حتى يُجيب.",
        "en": "The test did not get an answer from this provider. Kazma saves it as it is; chat will fail on it until it answers.",
    },
    "settings.backup_served_by": {
        "ar": "يخدمه",
        "en": "served by",
    },
    "settings.backup_unusable": {
        "ar": "لا مزوّد يمكن الاتصال به يخدم هذا النموذج: لن يعمل احتياطيًا.",
        "en": "no provider that can be called serves this model: it cannot answer as a backup.",
    },
    "settings.backup_same_vendor": {
        "ar": "من مزوّد النموذج المستخدم نفسه: انقطاع واحد يوقفهما معًا.",
        "en": "the same vendor as the model in use: one outage stops both.",
    },
    "settings.backup_suggest": {
        "ar": "نماذج احتياطية تعمل لديك الآن:",
        "en": "Backups that work for you now:",
    },
    "settings.provider_no_key_on": {
        "ar": "ليس لهذا المزوّد مفتاح API: أضف مفتاحه قبل تشغيله.",
        "en": "This provider has no API key: add its key before switching it on.",
    },
    "settings.provider_saved_off": {
        "ar": "حُفظ المزوّد، لكنه بقي متوقفًا: ليس له مفتاح API.",
        "en": "The provider is saved, but left off: it has no API key.",
    },
    "settings.provider_same_address": {
        "ar": "بالعنوان نفسه:",
        "en": "Same address as:",
    },
    "settings.use_profile": {
        "ar": "استخدمه",
        "en": "Use",
    },
    "settings.profile_in_use": {
        "ar": "تستخدم كاظمه الآن {model}",
        "en": "Kazma now uses {model}",
    },
    "settings.profile_not_used": {
        "ar": "تعذّر على كاظمه التحول إلى {model}: ",
        "en": "Kazma could not switch to {model}: ",
    },
    "settings.saved_profiles": {
        "ar": "ملفات النماذج المحفوظة",
        "en": "Saved Model Profiles",
    },
    "settings.saving": {
        "ar": "جاري الحفظ…",
        "en": "Saving…",
    },
    "settings.search_skills": {
        "ar": "ابحث في المهارات…",
        "en": "Search skills…",
    },
    "settings.search_tools": {
        "ar": "ابحث في الأدوات بالاسم أو الوصف أو الفئة…",
        "en": "Search tools by name, description, or category…",
    },
    "settings.select_connector": {
        "ar": "— اختر موصلاً —",
        "en": "— select connector —",
    },
    "settings.select_model": {
        "ar": "— اختر نموذجاً —",
        "en": "— select model —",
    },
    "settings.select_sections": {
        "ar": "اختر الأقسام للاستيراد",
        "en": "Select sections to import",
    },
    "settings.selective_import": {
        "ar": "استيراد انتقائي",
        "en": "Selective Import",
    },
    "settings.set": {
        "ar": "تعيين",
        "en": "Set",
    },
    "settings.sidebar_position": {
        "ar": "موضع الشريط الجانبي",
        "en": "Sidebar Position",
    },
    "settings.slack": {
        "ar": "سلاك",
        "en": "Slack",
    },
    "settings.sliding_window": {
        "ar": "النافذة المنزلقة",
        "en": "Sliding Window",
    },
    "settings.smtp_host": {
        "ar": "خادم SMTP",
        "en": "SMTP Host",
    },
    "settings.smtp_port": {
        "ar": "منفذ SMTP",
        "en": "SMTP Port",
    },
    "settings.sse_http": {
        "ar": "SSE (HTTP)",
        "en": "SSE (HTTP)",
    },
    "settings.status_active": {
        "ar": "نشط",
        "en": "active",
    },
    "settings.status_disabled": {
        "ar": "معطّل",
        "en": "disabled",
    },
    "settings.stdio_local": {
        "ar": "stdio (عملية محلية)",
        "en": "stdio (local process)",
    },
    "settings.strategy": {
        "ar": "الاستراتيجية",
        "en": "Strategy",
    },
    "settings.summarization_threshold": {
        "ar": "حد التلخيص:",
        "en": "Summarization Threshold:",
    },
    "settings.summarize_old": {
        "ar": "تلخيص الرسائل القديمة",
        "en": "Summarize Old Messages",
    },
    "settings.chat_reasoning_default": {
        "ar": "الافتراضي لدى المزوّد",
        "en": "The provider's default",
    },
    "settings.chat_reasoning_high": {
        "ar": "مرتفع: العمق المعتاد لدى DeepSeek",
        "en": "High: DeepSeek's usual depth",
    },
    "settings.chat_reasoning_hint": {
        "ar": "ينطبق على كل دور محادثة في كل الواجهات. التفكير الأقل يجيب أسرع ويكلف أقل، والأكثر يخطط للأعمال متعددة الخطوات بشكل أفضل. يصل بكل مستوياته إلى واجهة DeepSeek نفسها، ويصل «إيقاف» وحده إلى Qwen على Model Studio؛ المزوّدون الآخرون يستخدمون إعدادهم. مسودات X والبحث يبقى التفكير فيها متوقفًا.",
        "en": "Every chat turn on every surface uses it. Less thinking answers sooner and costs less; more plans multi-step work better. Every level reaches DeepSeek's own API, and Off alone reaches Qwen on Model Studio; other providers use their own setting. X drafting and research keep thinking off.",
    },
    "settings.chat_reasoning_label": {
        "ar": "مقدار تفكير النموذج قبل أن يجيب",
        "en": "How much the model thinks before it answers",
    },
    "settings.chat_reasoning_low": {
        "ar": "منخفض: تفكير قصير (أسرع)",
        "en": "Low: a short think (faster)",
    },
    "settings.chat_reasoning_max": {
        "ar": "أقصى: الأعمق (الأبطأ)",
        "en": "Max: the deepest (slowest)",
    },
    "settings.chat_reasoning_not_applied": {
        "ar": "المزوّد النشط لا يأخذ هذا الإعداد: يجيب بإعداده الافتراضي.",
        "en": "Your active provider does not take this setting: it answers with its own default.",
    },
    "settings.chat_reasoning_off": {
        "ar": "إيقاف: يجيب فورًا (الأسرع)",
        "en": "Off: answer at once (fastest)",
    },
    "settings.chat_reasoning_off_only": {
        "ar": "المزوّد النشط يأخذ «إيقاف» وحده: «إيقاف» يوقف تفكيره، والمستويات الأخرى لا ترسل شيئًا فيجيب بإعداده الافتراضي.",
        "en": "Your active provider takes Off only: Off turns its thinking off; the other levels send nothing, so it answers with its own default.",
    },
    "settings.chat_reasoning_saved": {
        "ar": "تم حفظ مستوى التفكير",
        "en": "Reasoning level saved",
    },
    # Whether the web chat shows the model's thinking text
    # (agent.show_thinking, kazma_core/agent/show_thinking.py).
    "settings.show_thinking_label": {
        "ar": "اعرض تفكير النموذج في المحادثة",
        "en": "Show the model's thinking in the chat",
    },
    "settings.show_thinking_hint": {
        "ar": "يظهر ما يفكّر به النموذج في كتلة «التفكير» فوق الرد، منفصلًا عنه، "
              "لكل نموذج يرسل تفكيره. لا يدخل في الرد ولا في الذاكرة ولا في تطبيقات المحادثة، "
              "ويبقى مع المحادثة فيُحذف بحذفها.",
        "en": "Shows what the model thinks in a \"Thinking\" block above the answer, apart from it, "
              "for every model that sends its thinking. It is never part of the answer, memory or "
              "the chat apps, and it stays with the chat, so deleting the chat deletes it.",
    },
    "settings.show_thinking_saved": {
        "ar": "حُفظ إعداد عرض التفكير",
        "en": "Thinking display saved",
    },
    "settings.save_show_thinking": {
        "ar": "حفظ عرض التفكير",
        "en": "Save thinking display",
    },
    "settings.chat_reasoning_title": {
        "ar": "التفكير قبل إجابة المحادثة",
        "en": "Reasoning before a chat answer",
    },
    "settings.containers_title": {
        "ar": "محرك الحاويات",
        "en": "Container engine",
    },
    "settings.containers_label": {
        "ar": "ما الذي يشغّل حاويات كاظمه",
        "en": "What runs Kazma's containers",
    },
    "settings.containers_current": {
        "ar": "ما يختاره Docker نفسه (دون اختيار)",
        "en": "Whatever Docker itself uses (no choice)",
    },
    "settings.containers_kazma": {
        "ar": "محرك كاظمه — يبدأ مع Windows دون تسجيل دخول",
        "en": "Kazma's engine — starts with Windows, no sign-in needed",
    },
    "settings.containers_desktop": {
        "ar": "Docker Desktop — ينتظر تسجيل الدخول",
        "en": "Docker Desktop — waits for a sign-in",
    },
    "settings.containers_hint": {
        "ar": "تستخدمه المستندات وبيئة تشغيل الشيفرة والبحث الخاص وشبكة الذاكرة. محرك كاظمه يعود بعد إعادة التشغيل حتى لو لم يسجّل أحد الدخول؛ أما Docker Desktop فيبدأ فقط بعد تسجيل الدخول.",
        "en": "Documents, the code sandbox, private search and the memory graph use it. Kazma's engine comes back after a restart even when nobody signs in; Docker Desktop starts only after a sign-in.",
    },
    "settings.containers_no_kazma": {
        "ar": "محرك كاظمه غير مثبّت على هذا الجهاز. يثبّته الإعداد عند اختيار ميزات تعمل بالحاويات: kazma setup engine",
        "en": "Kazma's engine is not set up on this machine. Setup installs it when you choose features that use containers: kazma setup engine",
    },
    "settings.save_containers": {
        "ar": "حفظ محرك الحاويات",
        "en": "Save container engine",
    },
    "settings.containers_saved": {
        "ar": "تم حفظ محرك الحاويات",
        "en": "Container engine saved",
    },
    "settings.checkpoint_retention_days": {
        "ar": "الاحتفاظ بكامل السجل بعد آخر رسالة (أيام)",
        "en": "Keep the full history after a chat's last message for (days)",
    },
    "settings.checkpoint_retention_env": {
        "ar": "هذه القيمة مضبوطة بالمتغير KAZMA_CHECKPOINT_RETENTION_DAYS في بيئة الخادم؛ غيّرها هناك.",
        "en": "Set by KAZMA_CHECKPOINT_RETENTION_DAYS in the server's environment; change it there.",
    },
    "settings.checkpoint_retention_hint": {
        "ar": "كل محادثة تحتفظ بآخر 200 خطوة من سجل خطواتها (ما يستخدمه التراجع والاستئناف)، والمحادثة الخاملة طوال هذه المدة تحتفظ بآخر 10 فقط. الرسائل نفسها والذاكرة لا تتأثر. تتم المراجعة كل 15 دقيقة. القيمة 0 تحتفظ بكل الخطوات.",
        "en": "Every chat keeps the newest 200 steps of its step history (what undo and resume use); a chat idle this long keeps its newest 10. The messages themselves and memory are not affected. The check runs every 15 minutes. 0 keeps every step.",
    },
    "settings.checkpoint_retention_saved": {
        "ar": "تم حفظ مدة الاحتفاظ بسجل الخطوات",
        "en": "Step history retention saved",
    },
    "settings.checkpoint_retention_title": {
        "ar": "سجل خطوات المحادثات",
        "en": "Chat step history",
    },
    "settings.swarm_retention_days": {
        "ar": "الاحتفاظ بالمهام المنتهية (أيام)",
        "en": "Keep finished tasks for (days)",
    },
    "settings.swarm_retention_hint": {
        "ar": "تُحذف مهام السرب المكتملة والفاشلة والملغاة والمنتهية المهلة الأقدم من هذه المدة، وتتم المراجعة كل 15 دقيقة. المهام المتوقفة والجارية لا تُحذف أبدًا. القيمة 0 تحتفظ بكل المهام.",
        "en": "Completed, failed, cancelled and timed-out swarm tasks older than this are deleted; the check runs every 15 minutes. Paused and running tasks are never deleted. 0 keeps every task.",
    },
    "settings.swarm_retention_saved": {
        "ar": "تم حفظ مدة الاحتفاظ بمهام السرب",
        "en": "Swarm task retention saved",
    },
    "settings.swarm_retention_title": {
        "ar": "سجل مهام السرب",
        "en": "Swarm task history",
    },
    "settings.system_diagnostics": {
        "ar": "تشخيص النظام",
        "en": "System Diagnostics",
    },
    "settings.system_logs": {
        "ar": "سجلات النظام",
        "en": "System Logs",
    },
    "settings.system_prompt": {
        "ar": "الموجه النظامي",
        "en": "System Prompt",
    },
    "settings.system_prompt_placeholder": {
        "ar": "أنت مساعد ذكاء اصطناعي مفيد...",
        "en": "You are a helpful AI assistant...",
    },
    "settings.area_account": {"en": "My account", "ar": "حسابي"},
    "settings.area_install": {"en": "Install", "ar": "التثبيت"},
    "settings.area_space": {"en": "This space", "ar": "هذه المساحة"},
    # People (Spaces S1-25).
    "settings.tab_people": {"en": "People", "ar": "الأشخاص"},
    "settings.people_title": {"en": "People", "ar": "الأشخاص"},
    "settings.people_help": {
        "en": "Each person signs in with their own name and password and gets a space of their own. You can reset a password or delete a person; you cannot open their space. A reset is recorded, and they are told at their next sign-in.",
        "ar": "يدخل كل شخص باسمه وكلمة مروره ويحصل على مساحة خاصة به. يمكنك إعادة تعيين كلمة مرور أو حذف شخص، ولا يمكنك فتح مساحته. تُسجَّل كل إعادة تعيين، ويُبلَّغ بها الشخص عند دخوله التالي.",
    },
    "settings.people_record_broken": {
        "en": "The record of changes to accounts was edited outside Kazma. Kazma keeps working, and this stays shown.",
        "ar": "عُدِّل سجل التغييرات على الحسابات من خارج كاظمه. تواصل كاظمه العمل، ويبقى هذا التنبيه ظاهرًا.",
    },
    "settings.people_name": {"en": "Name", "ar": "الاسم"},
    "settings.people_add": {"en": "Add person", "ar": "إضافة شخص"},
    "settings.people_made": {"en": "Added", "ar": "أُضيف في"},
    "settings.people_owner": {"en": "You (the admin)", "ar": "أنت (المسؤول)"},
    "settings.people_load_failed": {"en": "The people could not be read. Try again.", "ar": "تعذّرت قراءة الأشخاص. حاول مجددًا."},
    "settings.people_reset": {"en": "Reset password", "ar": "إعادة تعيين كلمة المرور"},
    "settings.people_reset_of": {"en": "Reset the password of {name}", "ar": "إعادة تعيين كلمة مرور {name}"},
    "settings.people_delete_of": {"en": "Delete {name}", "ar": "حذف {name}"},
    "settings.people_reset_prompt": {
        "en": "A new password for {name}. Their sessions end, and they are told at their next sign-in that you reset it.",
        "ar": "كلمة مرور جديدة لـ {name}. تنتهي جلساته، ويُبلَّغ عند دخوله التالي بأنك أعدت تعيينها.",
    },
    "settings.people_reset_done": {"en": "Password reset. {name} will be told.", "ar": "أُعيد تعيين كلمة المرور. سيُبلَّغ {name}."},
    "settings.people_created": {"en": "{name} can sign in now.", "ar": "يمكن لـ {name} الدخول الآن."},
    "settings.people_delete_title": {"en": "Delete {name}?", "ar": "حذف {name}؟"},
    "settings.people_delete_confirm": {
        "en": "They can no longer sign in and leave every space. Kazma disconnects the accounts they linked "
              "in each shared space. Their own space stays closed until it is erased.",
        "ar": "لن يتمكن من الدخول بعد الآن ويخرج من كل مساحة. تفصل كاظمه الحسابات التي ربطها في كل مساحة "
              "مشتركة. تبقى مساحته الخاصة مغلقة حتى تُمحى.",
    },
    "settings.people_deleted": {"en": "{name} was deleted.", "ar": "حُذف {name}."},
    "settings.people_closed_title": {"en": "Closed spaces of deleted people", "ar": "مساحات مغلقة لأشخاص محذوفين"},
    "settings.people_closed_help": {
        "en": "A deleted person's own space stays closed until it is erased. You never see what it holds.",
        "ar": "تبقى مساحة الشخص المحذوف مغلقة حتى تُمسح. لا ترى أبدًا ما فيها.",
    },
    "settings.people_erase": {"en": "Erase", "ar": "مسح"},
    "settings.people_erase_of": {"en": "Erase the space of {name}", "ar": "مسح مساحة {name}"},
    "settings.people_erase_title": {"en": "Erase the space of {name}?", "ar": "مسح مساحة {name}؟"},
    "settings.people_erase_confirm": {
        "en": "Everything their space holds is erased for good. You never see what it holds.",
        "ar": "يُمسح كل ما في مساحته نهائيًا. لا ترى أبدًا ما فيها.",
    },
    "settings.people_erased": {"en": "The space of {name} was erased.", "ar": "مُسحت مساحة {name}."},
    # Daily limits per person (Spaces S2-02).
    "settings.people_limits_title": {"en": "Daily limits", "ar": "الحدود اليومية"},
    "settings.people_limits_help": {
        "en": "What each person's model use may reach in a day, counted from midnight. Tokens count every "
              "call; dollars count the calls whose price is known. At their limit a person's requests stop "
              "until midnight, and they are told. You have no limit here: the install's own limit "
              "(Settings → System) covers your use.",
        "ar": "ما يمكن أن يبلغه استخدام كل شخص للنماذج في اليوم، محسوبًا من منتصف الليل. تُحسب الرموز لكل "
              "طلب، والدولارات للطلبات المعروف سعرها. عند بلوغ حده تتوقف طلبات الشخص حتى منتصف الليل، "
              "ويُبلَّغ بذلك. ليس لك حد هنا: حد التثبيت نفسه (الإعدادات ← النظام) يغطي استخدامك.",
    },
    "settings.people_limit_for_people": {"en": "The limit for people", "ar": "الحد للأشخاص"},
    "settings.people_limit_for_people_help": {
        "en": "For everyone who has no limit of their own. Kazma's own is {limit}.",
        "ar": "لكل من ليس له حد خاص. حد كاظمه نفسها: {limit}.",
    },
    "settings.people_limit_tokens": {"en": "Tokens a day", "ar": "الرموز في اليوم"},
    "settings.people_limit_usd": {"en": "Dollars a day (0: none)", "ar": "الدولارات في اليوم (0: بلا حد)"},
    "settings.people_limit_save": {"en": "Save limit", "ar": "حفظ الحد"},
    "settings.people_limit_shipped": {"en": "Use Kazma's own", "ar": "استخدام حد كاظمه"},
    "settings.people_limit_saved": {"en": "Limit saved.", "ar": "حُفظ الحد."},
    "settings.people_limit_col": {"en": "Limit", "ar": "الحد"},
    "settings.people_today_col": {"en": "Used today", "ar": "المستخدم اليوم"},
    "settings.people_limit_edit": {"en": "Change limit", "ar": "تغيير الحد"},
    "settings.people_limit_edit_of": {"en": "Change the limit of {name}", "ar": "تغيير حد {name}"},
    "settings.people_limit_tokens_of": {"en": "Tokens a day for {name}", "ar": "الرموز في اليوم لـ {name}"},
    "settings.people_limit_usd_of": {"en": "Dollars a day for {name}", "ar": "الدولارات في اليوم لـ {name}"},
    "settings.people_limit_clear": {"en": "Use the limit for people", "ar": "استخدام الحد للأشخاص"},
    "settings.people_limit_clear_admin": {"en": "No limit", "ar": "بلا حد"},
    "settings.people_limit_cancel": {"en": "Cancel", "ar": "إلغاء"},
    # Limits per space (Spaces S2-08).
    "settings.people_space_limits_title": {"en": "Limits per space", "ar": "حدود كل مساحة"},
    "settings.people_space_limits_help": {
        "en": "Each space has its own limits beside the install's, so one space at its limit never slows or stops another. Work running at once is a space's share of the install's slots; in a shared space each person may use at most half of it. Only counts and sizes are shown, never what a space holds.",
        "ar": "لكل مساحة حدودها الخاصة إلى جانب حدود التثبيت، فلا تُبطئ مساحة بلغت حدها مساحةً أخرى ولا توقفها. العمل الجاري في آن واحد هو حصة المساحة من خانات التثبيت، وفي المساحة المشتركة لا يستخدم الشخص الواحد أكثر من نصفها. تُعرض الأعداد والأحجام فقط، لا محتوى المساحة.",
    },
    "settings.people_space_limits_default": {"en": "The limits for spaces", "ar": "حدود المساحات"},
    "settings.people_space_usage_shared": {"en": "Shared", "ar": "مشتركة"},
    "settings.people_space_usage_personal": {"en": "Personal", "ar": "شخصية"},
    "settings.people_space_limits_edit_of": {"en": "Change the limits of {name}", "ar": "غيّر حدود {name}"},
    "settings.people_space_limit_of": {"en": "{limit} for {name}", "ar": "{name}: {limit}"},
    "settings.people_space_limits_clear": {"en": "Use the limits for spaces", "ar": "استخدم حدود المساحات"},
    "settings.people_space_limits_saved": {"en": "Limits saved.", "ar": "حُفظت الحدود."},
    "settings.people_space_mib": {"en": "{size} MiB", "ar": "{size} ميبيبايت"},
    # Each person's spaces, last sign-in and sessions (Spaces S2-10).
    "settings.people_spaces_of": {"en": "Spaces:", "ar": "المساحات:"},
    "settings.people_space_owner_mark": {"en": "(owner)", "ar": "(مالك)"},
    "settings.people_last_sign_in": {"en": "Last sign-in:", "ar": "آخر تسجيل دخول:"},
    "settings.people_never_signed_in": {"en": "Never", "ar": "لم يسجّل الدخول بعد"},
    "settings.people_sessions_open.zero": {"en": "No session open", "ar": "لا جلسات مفتوحة"},
    "settings.people_sessions_open.one": {"en": "1 session open", "ar": "جلسة واحدة مفتوحة"},
    "settings.people_sessions_open.two": {"en": "{n} sessions open", "ar": "جلستان مفتوحتان"},
    "settings.people_sessions_open.few": {"en": "{n} sessions open", "ar": "{n} جلسات مفتوحة"},
    "settings.people_sessions_open.many": {"en": "{n} sessions open", "ar": "{n} جلسة مفتوحة"},
    "settings.people_sessions_open.other": {"en": "{n} sessions open", "ar": "{n} جلسة مفتوحة"},
    "settings.people_end_sessions": {"en": "End sessions", "ar": "إنهاء الجلسات"},
    "settings.people_end_sessions_of": {"en": "End the sessions of {name}", "ar": "إنهاء جلسات {name}"},
    "settings.people_end_sessions_title": {"en": "Sign {name} out everywhere?", "ar": "تسجيل خروج {name} من كل مكان؟"},
    "settings.people_end_sessions_confirm": {
        "en": "Every session they have open ends, and they sign in again on each device. "
              "They are told the next time they sign in.",
        "ar": "تنتهي كل جلسة مفتوحة لهم، ويسجّلون الدخول من جديد على كل جهاز. ويُبلَّغون عند تسجيل دخولهم التالي.",
    },
    "settings.people_sessions_ended": {"en": "{name} is signed out everywhere.", "ar": "سُجّل خروج {name} من كل مكان."},
    "settings.people_err.owner_in_my_account": {
        "en": "Your own sessions are ended in My account.",
        "ar": "تُنهى جلساتك أنت من «حسابي».",
    },
    "settings.people_space_usage_of": {"en": "{used} of {limit}", "ar": "{used} من {limit}"},
    "settings.people_space_usage_unknown": {"en": "Not counted", "ar": "غير محسوب"},
    "settings.people_space_usage_install_files": {"en": "The install's own folders", "ar": "مجلدات التثبيت نفسها"},
    "settings.space_limit.disk_bytes": {"en": "Files (MiB)", "ar": "الملفات (ميبيبايت)"},
    "settings.space_limit.crawl_pages": {"en": "Pages per Knowledge crawl", "ar": "الصفحات لكل عملية زحف للمعرفة"},
    "settings.space_limit.documents_bytes": {"en": "Documents (MiB)", "ar": "المستندات (ميبيبايت)"},
    "settings.space_limit.knowledge_bytes": {"en": "Knowledge (MiB)", "ar": "المعرفة (ميبيبايت)"},
    "settings.space_limit.libraries": {"en": "Knowledge libraries", "ar": "مكتبات المعرفة"},
    "settings.space_limit.crawls": {"en": "Crawls at once", "ar": "عمليات الزحف في آن واحد"},
    "settings.space_limit.research": {"en": "Research at once", "ar": "الأبحاث في آن واحد"},
    "settings.space_limit.swarm": {"en": "Swarm tasks at once", "ar": "مهام السرب في آن واحد"},
    "settings.space_limit.turns": {"en": "Turns at once", "ar": "الطلبات في آن واحد"},
    "settings.people_code_title": {"en": "Code", "ar": "الشيفرة"},
    "settings.people_code_help": {
        "en": "Code Kazma runs for someone other than you runs only in a container, never on this machine, and with no network unless you allow it here. Allowed, it reaches the public internet only: never this computer, your local network or a cloud machine's metadata. Kazma can hold it there only on its own container engine. Your own code keeps its rules.",
        "ar": "الشيفرة التي تشغّلها كاظمه لغيرك تعمل في حاوية فقط، لا على هذا الجهاز، ومن دون شبكة إلا إذا سمحت بها هنا. وإن سمحت بها تصل إلى الإنترنت العام فقط: لا إلى هذا الجهاز ولا إلى شبكتك المحلية ولا إلى بيانات الجهاز السحابي. ولا تستطيع كاظمه حصرها هناك إلا على محرّك الحاويات الخاص بها. شيفرتك أنت تبقى على قواعدها.",
    },
    "settings.people_code_network": {"en": "Code may use the public internet", "ar": "يمكن للشيفرة استخدام الإنترنت العام"},
    "settings.people_code_network_of": {"en": "Code of {name} may use the public internet", "ar": "يمكن لشيفرة {name} استخدام الإنترنت العام"},
    "settings.people_code_network_title": {"en": "Let {name}'s code use the public internet?", "ar": "هل تسمح لشيفرة {name} باستخدام الإنترنت العام؟"},
    "settings.people_code_network_means": {
        "en": "Their code still runs only in a container, never on this machine, and reaches the public internet only, including this network's own public address: your router's public side, so anything it forwards and its admin page if it answers there. What it reads in their spaces could leave this install.",
        "ar": "تبقى شيفرته تعمل في حاوية فقط، لا على هذا الجهاز، ولا تصل إلا إلى الإنترنت العام، بما فيه العنوان العام لهذه الشبكة: الجهة العامة من الراوتر، أي كل ما يحوّله وصفحة إدارته إن كان يجيب عليها. ما تقرؤه في مساحاته قد يخرج من هذا التثبيت.",
    },
    "settings.people_code_network_allow": {"en": "Allow", "ar": "اسمح"},
    "settings.people_code_network_on": {"en": "{name}'s code may use the public internet.", "ar": "يمكن لشيفرة {name} استخدام الإنترنت العام."},
    "settings.people_code_network_off": {"en": "{name}'s code runs with no network.", "ar": "شيفرة {name} تعمل من دون شبكة."},
    "settings.people_err.bad_code_network": {"en": "The network is allowed or not.", "ar": "الشبكة إما مسموحة أو لا."},
    "settings.people_err.admin_code_rules": {"en": "Your own code keeps its own rules.", "ar": "شيفرتك أنت تبقى على قواعدها."},
    "settings.people_err.code_network_cloud": {
        "en": "Not on a public install (the cloud profile): members' code runs with no network.",
        "ar": "ليس في تثبيت عام (ملف السحابة): تعمل شيفرة الأعضاء من دون شبكة.",
    },
    "settings.people_err.code_network_trust_lan": {
        "en": "Not while KAZMA_TRUST_LAN is on: members' code runs with no network.",
        "ar": "ليس ما دام KAZMA_TRUST_LAN مفعّلًا: تعمل شيفرة الأعضاء من دون شبكة.",
    },
    "settings.people_err.code_network_engine": {
        "en": "Network for members' code needs Kazma's own container engine (kazma setup engine): only there can Kazma limit it to the public internet.",
        "ar": "تحتاج الشبكة لشيفرة الأعضاء محرّك الحاويات الخاص بـ كاظمه (kazma setup engine): هناك فقط تستطيع كاظمه حصرها في الإنترنت العام.",
    },
    "settings.people_err.code_network_no_filter": {
        "en": "Kazma's engine has no filtered network yet: run kazma setup engine to put it in.",
        "ar": "لا توجد شبكة مفلترة في محرّك كاظمه بعد: شغّل kazma setup engine لإضافتها.",
    },
    "settings.space_limit.scheduled": {"en": "Scheduled jobs at once", "ar": "المهام المجدولة في آن واحد"},
    "settings.space_limit.councils": {"en": "Councils at once", "ar": "المجالس في آن واحد"},
    "settings.people_err.unknown_limit": {"en": "There is no such limit.", "ar": "لا يوجد حد بهذا الاسم."},
    "settings.people_err.bad_limits": {"en": "Limits are a number for each limit.", "ar": "الحدود عدد لكل حد."},
    "settings.people_err.no_such_space": {"en": "There is no such space.", "ar": "لا توجد مساحة كهذه."},
    "settings.people_limit_none": {"en": "None: the install's own limit", "ar": "لا شيء: حد التثبيت نفسه"},
    "settings.people_limit_own": {"en": "Their own", "ar": "حده الخاص"},
    "settings.people_limit_from_default": {"en": "The limit for people", "ar": "الحد للأشخاص"},
    "settings.people_limit_text": {"en": "{tokens} and {usd} a day", "ar": "{tokens} و{usd} في اليوم"},
    "settings.people_limit_text_tokens": {"en": "{tokens} a day", "ar": "{tokens} في اليوم"},
    "settings.people_spent_text": {"en": "{tokens}, {usd}", "ar": "{tokens}، {usd}"},
    "settings.people_spent_unknown": {"en": "Not counted", "ar": "غير محسوب"},
    "settings.people_tokens.zero": {"en": "no tokens", "ar": "لا رموز"},
    "settings.people_tokens.one": {"en": "1 token", "ar": "رمز واحد"},
    "settings.people_tokens.two": {"en": "{n} tokens", "ar": "رمزان"},
    "settings.people_tokens.few": {"en": "{n} tokens", "ar": "{n} رموز"},
    "settings.people_tokens.many": {"en": "{n} tokens", "ar": "{n} رمزًا"},
    "settings.people_tokens.other": {"en": "{n} tokens", "ar": "{n} رمز"},
    # Features per person (Spaces S2-11).
    "settings.people_features_title": {"en": "Features", "ar": "الميزات"},
    "settings.people_features_help": {
        "en": "What each person may use. A new person starts with chat and its memory, documents, knowledge, "
              "web, research, and images and voice; the rest is off until you turn it on. A feature that is "
              "off is gone for them: no menu entry, its pages and commands refuse, and its tools are not "
              "offered. Their data stays. You have every feature; only Development is yours to switch off.",
        "ar": "ما يمكن لكل شخص استخدامه. يبدأ الشخص الجديد بالمحادثة وذاكرتها والمستندات والمعرفة والويب "
              "والبحث والصور والصوت؛ والباقي معطّل حتى تفعّله. الميزة المعطّلة تختفي عنده: لا مدخل لها في "
              "القائمة، وترفض صفحاتها وأوامرها، ولا تُعرض أدواتها. وتبقى بياناته. لديك كل الميزات؛ والتطوير "
              "وحده يمكنك تعطيله لنفسك.",
    },
    "settings.feature.x_studio": {"en": "X Studio", "ar": "استوديو X"},
    "settings.feature.email_calendar": {"en": "Email and calendar", "ar": "البريد والتقويم"},
    "settings.feature.documents": {"en": "Documents", "ar": "المستندات"},
    "settings.feature.knowledge": {"en": "Knowledge", "ar": "المعرفة"},
    "settings.feature.research": {"en": "Research", "ar": "البحث"},
    "settings.feature.swarm": {"en": "Swarm", "ar": "السرب"},
    "settings.feature.council": {"en": "Council", "ar": "مجلس النماذج"},
    "settings.feature.scheduled": {"en": "Scheduled", "ar": "المجدولة"},
    "settings.feature.code": {"en": "Code", "ar": "الكود"},
    "settings.feature.web": {"en": "Web", "ar": "الويب"},
    "settings.feature.browser": {"en": "Browser", "ar": "المتصفح"},
    "settings.feature.images_voice": {"en": "Images and voice", "ar": "الصور والصوت"},
    "settings.feature.chat_apps": {"en": "Chat apps", "ar": "تطبيقات المحادثة"},
    "settings.feature.development": {"en": "Development", "ar": "التطوير"},
    # What each feature switch covers (People, 2026-12-05): Research off with
    # Web on left Kazma searching and reading by hand, which the owner read
    # as Research still on. Held to features.FEATURES by
    # tests/test_feature_off_says_so.py.
    "settings.people_feature_means_title": {"en": "What each feature covers", "ar": "ما تشمله كل ميزة"},
    "settings.feature_means.x_studio": {
        "en": "Drafting, scheduling and posting on X.",
        "ar": "صياغة المنشورات على X وجدولتها ونشرها.",
    },
    "settings.feature_means.email_calendar": {
        "en": "Reading and sending mail and changing calendar events, with the accounts they connect.",
        "ar": "قراءة البريد وإرساله وتعديل مواعيد التقويم، بالحسابات التي يربطها.",
    },
    "settings.feature_means.documents": {
        "en": "The Documents page: reading, converting and making documents (PDF, Word, slides, sheets).",
        "ar": "صفحة المستندات: قراءة المستندات وتحويلها وإنشاؤها (PDF وWord والعروض والجداول).",
    },
    "settings.feature_means.knowledge": {
        "en": "Knowledge libraries: saving pages and sites to search later.",
        "ar": "مكتبات المعرفة: حفظ الصفحات والمواقع للبحث فيها لاحقًا.",
    },
    "settings.feature_means.research": {
        "en": "Deep research: research reports from many sources (the Research page and its tools). Off, Kazma "
              "does no research for them; with Web on it can still look a thing up quickly.",
        "ar": "البحث المعمّق: تقارير بحثية من مصادر عديدة (صفحة البحث وأدواتها). عند تعطيله لا تجري كاظمه بحثًا "
              "له؛ ومع تفعيل الويب يظل بإمكانها البحث السريع عن معلومة.",
    },
    "settings.feature_means.council": {
        "en": "Council: putting one subject to several models at once, which discuss it in rounds.",
        "ar": "مجلس النماذج: طرح موضوع واحد على عدة نماذج معًا تتناقش فيه على جولات.",
    },
    "settings.feature_means.swarm": {
        "en": "The swarm: sending work to several worker agents at once.",
        "ar": "السرب: توزيع العمل على عدة وكلاء في وقت واحد.",
    },
    "settings.feature_means.scheduled": {
        "en": "Reminders and scheduled tasks.",
        "ar": "التذكيرات والمهام المجدولة.",
    },
    "settings.feature_means.code": {
        "en": "Running Python code in a sandbox.",
        "ar": "تشغيل كود بايثون في بيئة معزولة.",
    },
    "settings.feature_means.web": {
        "en": "Searching the web and reading pages. It is also how Kazma looks a thing up by hand: turning "
              "Research off alone does not stop web lookups.",
        "ar": "البحث في الويب وقراءة الصفحات. وبه أيضًا تبحث كاظمه عن المعلومات بنفسها: تعطيل البحث وحده لا "
              "يوقف البحث في الويب.",
    },
    "settings.feature_means.browser": {
        "en": "Driving a real browser: opening pages, clicking and filling in forms.",
        "ar": "تشغيل متصفح فعلي: فتح الصفحات والنقر وملء النماذج.",
    },
    "settings.feature_means.images_voice": {
        "en": "Making and reading images, and talking by voice.",
        "ar": "إنشاء الصور وقراءتها، والتحدث بالصوت.",
    },
    "settings.feature_means.chat_apps": {
        "en": "Talking to Kazma from chat apps (Telegram, WhatsApp, Slack, Discord), linked in My account. "
              "Off, they cannot link one, Kazma does not answer the ones they linked, and reminders meant "
              "for them wait; the links are kept.",
        "ar": "التحدث مع كاظمه من تطبيقات المحادثة (تيليجرام وواتساب وسلاك وديسكورد)، ويربطها من حسابي. "
              "عند تعطيلها لا يمكنه ربط تطبيق، ولا ترد كاظمه على ما ربطه، وتنتظر التذكيرات المرسلة إليها؛ "
              "ويبقى الربط محفوظًا.",
    },
    "settings.feature_means.development": {
        "en": "The Workspace and the IDE, and the host's tools: files, git, running programs.",
        "ar": "مساحة العمل وبيئة التطوير، وأدوات الجهاز: الملفات وgit وتشغيل البرامج.",
    },
    "settings.people_feature_of": {"en": "{feature} for {name}", "ar": "{feature} لـ {name}"},
    "settings.feature_off_title": {"en": "Not available to you", "ar": "غير متاح لك"},
    "settings.feature_off_body": {
        "en": "{feature} is off for you. The admin turns it on in Settings → People.",
        "ar": "ميزة {feature} غير مفعّلة لك. يفعّلها المسؤول من الإعدادات ← الأشخاص.",
    },
    "settings.feature_off_back": {"en": "Back to chat", "ar": "العودة إلى المحادثة"},
    "settings.people_features_saved": {"en": "Features saved.", "ar": "حُفظت الميزات."},
    # Spaces S2-01: inside a feature, single tools per person.
    "settings.people_tools_title": {"en": "Tools", "ar": "الأدوات"},
    "settings.people_tools_help": {
        "en": "Inside the features a person has, switch single tools off: for example X Studio on, but "
              "posting off. A tool that is off is neither offered nor run for them, in chat, a scheduled job "
              "or a swarm worker. You have every tool.",
        "ar": "داخل الميزات التي لدى الشخص، عطّل أدوات بعينها: مثلًا استوديو X مفعّل والنشر معطّل. الأداة "
              "المعطّلة لا تُعرض عليه ولا تعمل له، في المحادثة أو مهمة مجدولة أو عامل في السرب. لديك أنت كل الأدوات.",
    },
    "settings.people_tools_saved": {"en": "Tools saved.", "ar": "حُفظت الأدوات."},
    "settings.people_tool_of": {"en": "{tool} for {name}", "ar": "{tool} لـ {name}"},
    "settings.people_tools_from_chat": {"en": "Chat", "ar": "المحادثة"},
    "settings.people_tools_from_memory": {"en": "Memory", "ar": "الذاكرة"},
    "settings.people_err.unknown_tool": {"en": "There is no such tool a person can have.",
                                         "ar": "لا توجد أداة بهذا الاسم يمكن أن تكون لشخص."},
    "settings.people_err.bad_tools": {"en": "Name the tools to switch off, as a list.",
                                      "ar": "حدّد الأدوات المراد تعطيلها في قائمة."},
    "settings.people_err.admin_has_every_tool": {"en": "The admin has every tool.",
                                                 "ar": "لدى المسؤول كل الأدوات."},
    # Spaces S2-07: the admin disables a person; their work waits.
    "settings.people_disabled": {"en": "Disabled", "ar": "معطّل"},
    "settings.people_disable": {"en": "Disable", "ar": "تعطيل"},
    "settings.people_enable": {"en": "Enable", "ar": "تفعيل"},
    "settings.people_disable_of": {"en": "Disable {name}", "ar": "تعطيل {name}"},
    "settings.people_enable_of": {"en": "Enable {name}", "ar": "تفعيل {name}"},
    "settings.people_disable_title": {"en": "Disable {name}?", "ar": "تعطيل {name}؟"},
    "settings.people_disable_confirm": {
        "en": "They can no longer sign in, and their scheduled jobs and other work wait until you enable "
              "them again. Their spaces and data stay.",
        "ar": "لن يستطيع تسجيل الدخول، وتنتظر مهامه المجدولة وأعماله الأخرى حتى تفعّله مجددًا. تبقى مساحاته وبياناته.",
    },
    "settings.people_disabled_done": {"en": "{name} is disabled.", "ar": "عُطّل {name}."},
    "settings.people_enabled_done": {"en": "{name} is enabled again.", "ar": "فُعّل {name} مجددًا."},
    "settings.people_err.bad_enabled": {"en": "A person is enabled or disabled.",
                                        "ar": "الشخص إما مفعّل أو معطّل."},
    # Spaces S2-03: the models a person may use, and their default.
    "settings.people_models_title": {"en": "Models", "ar": "النماذج"},
    "settings.people_models_help": {
        "en": "Which models each person may use, and their default. A model they may not use is not in "
              "their model picker, and is never called for them: not in chat, a scheduled job or a swarm "
              "worker. You have every model.",
        "ar": "النماذج التي يمكن لكل شخص استخدامها، ونموذجه الافتراضي. النموذج غير المتاح له لا يظهر في قائمة "
              "نماذجه، ولا يُستدعى له أبدًا: لا في المحادثة ولا في مهمة مجدولة ولا في عامل في السرب. لديك أنت كل النماذج.",
    },
    "settings.people_models_every": {"en": "Every model this install offers",
                                      "ar": "كل النماذج التي يتيحها هذا التثبيت"},
    "settings.people_models_every_of": {"en": "Every model for {name}", "ar": "كل النماذج لـ {name}"},
    "settings.people_model_of": {"en": "{model} for {name}", "ar": "{model} لـ {name}"},
    "settings.people_models_default": {"en": "Their default model", "ar": "نموذجه الافتراضي"},
    "settings.people_models_default_install": {"en": "This install's default, when they may use it",
                                               "ar": "النموذج الافتراضي لهذا التثبيت، إن كان متاحًا له"},
    "settings.people_models_default_not_served": {
        "en": "Their default in use, {model}, is not served at its provider's location: calls on it fail. "
              "Choose another model for them.",
        "ar": "نموذجه الافتراضي المستخدم، {model}، لا يُقدَّم في موقع مزوّده: تفشل الطلبات عليه. "
              "اختر له نموذجًا آخر.",
    },
    "settings.people_models_default_not_offered": {
        "en": "Their default in use, {model}, is offered by no working provider (removed, switched off or "
              "without a key): calls on it fail. Choose another model for them.",
        "ar": "نموذجه الافتراضي المستخدم، {model}، لا يقدّمه أي مزوّد عامل (محذوف أو متوقف أو بلا مفتاح): "
              "تفشل الطلبات عليه. اختر له نموذجًا آخر.",
    },
    "settings.people_models_saved": {"en": "Models saved.", "ar": "حُفظت النماذج."},
    "settings.people_err.bad_models": {"en": "Name the models as provider:model references.",
                                       "ar": "حدّد النماذج بصيغة المزوّد:النموذج."},
    "settings.people_err.default_not_allowed": {"en": "The default must be one of the models they may use.",
                                                "ar": "يجب أن يكون النموذج الافتراضي من النماذج المتاحة له."},
    "settings.people_err.no_models": {"en": "Leave a person at least one model.",
                                      "ar": "اترك للشخص نموذجًا واحدًا على الأقل."},
    "settings.people_err.admin_has_every_model": {"en": "The admin has every model.",
                                                  "ar": "لدى المسؤول كل النماذج."},
    "settings.people_err.unknown_feature": {"en": "There is no such feature.", "ar": "لا توجد ميزة بهذا الاسم."},
    "settings.people_err.bad_switch": {"en": "A feature is switched on or off.", "ar": "الميزة إما مفعّلة أو معطّلة."},
    "settings.people_err.bad_features": {"en": "Name the features to switch.", "ar": "حدّد الميزات المراد تبديلها."},
    "settings.people_err.admin_has_every_feature": {
        "en": "The admin has every feature; only Development can be switched off.",
        "ar": "لدى المسؤول كل الميزات؛ والتطوير وحده يمكن تعطيله.",
    },
    "settings.people_err.bad_tokens":{"en": "Tokens a day is a whole number above zero.", "ar": "الرموز في اليوم عدد صحيح أكبر من صفر."},
    "settings.people_err.bad_usd": {"en": "Dollars a day is a number, 0 or more.", "ar": "الدولارات في اليوم رقم، صفر أو أكثر."},
    "settings.people_err.bad_limit": {"en": "That is not a limit.", "ar": "هذا ليس حدًّا."},
    "settings.tab_space_data":{"en": "This space's data", "ar": "بيانات هذه المساحة"},
    "settings.space_data_title": {"en": "This space's data", "ar": "بيانات هذه المساحة"},
    "settings.space_data_help": {
        "en": "How much this space holds. Its owner can export everything in it, and delete a shared space.",
        "ar": "حجم ما تحويه هذه المساحة. يستطيع مالكها تصدير كل ما فيها، وحذف المساحة المشتركة.",
    },
    "settings.space_data_name": {"en": "Space", "ar": "المساحة"},
    "settings.space_data_rows": {"en": "Records", "ar": "السجلات"},
    "settings.space_data_chats": {"en": "Chats", "ar": "المحادثات"},
    "settings.space_data_files": {"en": "Files", "ar": "الملفات"},
    "settings.space_data_libraries": {"en": "Knowledge libraries", "ar": "مكتبات المعرفة"},
    "settings.space_data_settings": {"en": "Settings", "ar": "الإعدادات"},
    "settings.space_data_secrets": {"en": "Secrets", "ar": "الأسرار"},
    "settings.space_data_export": {"en": "Export this space", "ar": "تصدير هذه المساحة"},
    "settings.space_data_export_password": {
        "en": "Choose a password for the export (at least 12 characters). It opens with 7-Zip, WinZip or Keka, not with the zip tools built into Windows or macOS. Kazma does not keep it.",
        "ar": "اختر كلمة مرور للملف المُصدَّر (12 حرفًا على الأقل). يُفتح ببرنامج 7-Zip أو WinZip أو Keka، لا بأدوات الضغط المدمجة في ويندوز أو ماك. لا تحتفظ كاظمه بها.",
    },
    "settings.space_data_export_again": {"en": "Type the password again.", "ar": "اكتب كلمة المرور مرة أخرى."},
    "settings.space_data_err.password_too_short": {
        "en": "The export's password is at least 12 characters.",
        "ar": "كلمة مرور الملف المُصدَّر 12 حرفًا على الأقل.",
    },
    "settings.space_data_err.passwords_differ": {
        "en": "The two passwords differ. Nothing was exported.",
        "ar": "كلمتا المرور مختلفتان. لم يُصدَّر شيء.",
    },
    "settings.space_data_exported": {"en": "The space was exported.", "ar": "صُدّرت المساحة."},
    "settings.space_data_move": {"en": "Move this space", "ar": "نقل هذه المساحة"},
    "settings.space_data_move_title": {"en": "Move {name}?", "ar": "نقل {name}؟"},
    "settings.space_data_move_confirm": {
        "en": "Kazma makes a bundle of this space, sealed with a password you choose: its chats, memory, files, documents, libraries, settings and secrets. Only you arrive with it: the other members are invited again there, and what Kazma remembers about them, their work and the accounts they connected stay here. Its scheduled jobs, tasks and posts arrive stopped, to be started there. A project folder's files stay on this machine. On the other install, its admin brings the bundle in with that password and chooses who owns it there. Nothing leaves this install: the space stays here until you delete it.",
        "ar": "تصنع كاظمه حزمة بهذه المساحة مختومة بكلمة مرور تختارها: محادثاتها وذاكرتها وملفاتها ومستنداتها ومكتباتها وإعداداتها وأسرارها. لا يصل معها غيرك: يُدعى الأعضاء الآخرون من جديد هناك، ويبقى هنا ما تتذكره كاظمه عنهم وأعمالهم والحسابات التي ربطوها. وتصل مواعيدها ومهامها ومنشوراتها متوقفة، لتُشغَّل هناك. وتبقى ملفات مجلد المشروع على هذا الجهاز. وفي التثبيت الآخر، يُدخل مسؤوله الحزمة بكلمة المرور هذه ويختار من يملكها هناك. لا يغادر شيء هذا التثبيت: تبقى المساحة هنا حتى تحذفها.",
    },
    "settings.space_data_move_go": {"en": "Make the bundle", "ar": "إنشاء الحزمة"},
    "settings.space_data_move_password": {
        "en": "Choose a password for the bundle (at least 12 characters). Give it to the other install's admin another way than the file. Kazma does not keep it.",
        "ar": "اختر كلمة مرور للحزمة (12 حرفًا على الأقل). أعطها لمسؤول التثبيت الآخر بطريقة غير الملف. لا تحتفظ كاظمه بها.",
    },
    "settings.space_data_err.passwords_differ_move": {
        "en": "The two passwords differ. No bundle was made.",
        "ar": "كلمتا المرور مختلفتان. لم تُنشأ حزمة.",
    },
    "settings.space_data_moved": {
        "en": "The bundle was made. Bring it in on the other install.",
        "ar": "أُنشئت الحزمة. أدخِلها في التثبيت الآخر.",
    },
    "settings.space_data_err.admin_only": {"en": "Only the admin brings a space in.", "ar": "المسؤول وحده يُدخل مساحة."},
    "settings.space_data_err.wrong_password": {
        "en": "That is not the bundle's password. Nothing was brought in.",
        "ar": "ليست هذه كلمة مرور الحزمة. لم يُدخل شيء.",
    },
    "settings.space_data_err.changed": {
        "en": "The bundle was changed after it was made, so nothing was brought in.",
        "ar": "تغيّرت الحزمة بعد إنشائها، فلم يُدخل شيء.",
    },
    "settings.space_data_err.not_a_bundle": {"en": "That file is not a space's bundle.", "ar": "هذا الملف ليس حزمة مساحة."},
    "settings.space_data_err.too_big": {"en": "The bundle is larger than Kazma brings in.", "ar": "الحزمة أكبر مما تُدخله كاظمه."},
    "settings.space_data_err.space_exists": {
        "en": "This install already has that space, so nothing was brought in.",
        "ar": "في هذا التثبيت تلك المساحة أصلًا، فلم يُدخل شيء.",
    },
    "settings.space_data_err.id_collides": {
        "en": "Something in the bundle has the id of something already on this install, so nothing was brought in.",
        "ar": "في الحزمة شيء يحمل معرّف شيء موجود في هذا التثبيت، فلم يُدخل شيء.",
    },
    "settings.space_data_err.foreign_row": {
        "en": "The bundle holds a record of another space, so nothing was brought in.",
        "ar": "تحوي الحزمة سجلًا لمساحة أخرى، فلم يُدخل شيء.",
    },
    "settings.space_data_err.reserved_name": {
        "en": "The space's folder holds a file or folder named .kazma-arriving, a name Kazma uses itself, so nothing was moved. Rename it, then make the bundle again.",
        "ar": "في مجلد المساحة ملف أو مجلد اسمه .kazma-arriving، وهو اسم تستخدمه كاظمه نفسها، فلم يُنقل شيء. أعِد تسميته ثم أنشئ الحزمة من جديد.",
    },
    "settings.space_data_err.foreign_setting": {
        "en": "The bundle holds a setting of another space, so nothing was brought in.",
        "ar": "تحوي الحزمة إعدادًا لمساحة أخرى، فلم يُدخل شيء.",
    },
    "settings.space_data_err.foreign_secret": {
        "en": "The bundle points at a secret that is not the space's, so nothing was brought in.",
        "ar": "تشير الحزمة إلى سرّ ليس للمساحة، فلم يُدخل شيء.",
    },
    "settings.space_data_err.unknown_column": {
        "en": "The bundle was made by a Kazma that keeps something this one does not, so nothing was brought in. Update this install first.",
        "ar": "أنشأت الحزمةَ كاظمه تحفظ شيئًا لا تحفظه هذه، فلم يُدخل شيء. حدِّث هذا التثبيت أولًا.",
    },
    "settings.space_data_err.no_such_account": {
        "en": "There is no such person on this install.",
        "ar": "لا يوجد شخص كهذا في هذا التثبيت.",
    },
    "settings.space_data_err.personal_space_stays": {
        "en": "A personal space stays with its person: export it to keep a copy. A shared space can move.",
        "ar": "تبقى المساحة الخاصة مع صاحبها: صدّرها لتحتفظ بنسخة. أما المساحة المشتركة فيمكن نقلها.",
    },
    "settings.space_data_err.not_the_owner": {
        "en": "Only an owner of the space moves it.",
        "ar": "لا ينقل المساحة إلا أحد مالكيها.",
    },
    "settings.space_data_err.not_moved": {
        "en": "The bundle holds records that never move between installs, so nothing was brought in.",
        "ar": "تحوي الحزمة سجلات لا تُنقل بين التثبيتات أبدًا، فلم يُدخل شيء.",
    },
    "settings.space_data_err.foreign_member": {
        "en": "The bundle holds what Kazma remembers about someone who does not arrive with the space, so nothing was brought in.",
        "ar": "تحوي الحزمة ما تتذكره كاظمه عن شخص لا يصل مع المساحة، فلم يُدخل شيء.",
    },
    "settings.space_data_err.members_work": {
        "en": "The bundle holds work of someone who does not arrive with the space, so nothing was brought in.",
        "ar": "تحوي الحزمة عملًا لشخص لا يصل مع المساحة، فلم يُدخل شيء.",
    },
    "settings.space_data_err.foreign_person": {
        "en": "The bundle names a person of this install, so nothing was brought in.",
        "ar": "تذكر الحزمة شخصًا من هذا التثبيت، فلم يُدخل شيء.",
    },
    "settings.space_data_err.bad_setting": {
        "en": "The bundle holds a setting this install does not take, so nothing was brought in.",
        "ar": "تحوي الحزمة إعدادًا لا يقبله هذا التثبيت، فلم يُدخل شيء.",
    },
    "settings.space_data_err.secrets_unreadable": {
        "en": "A secret of this space cannot be opened, so no bundle was made. Save that connection again, or remove it.",
        "ar": "يتعذّر فتح سرّ من أسرار هذه المساحة، فلم تُنشأ حزمة. احفظ ذلك الاتصال من جديد أو أزِله.",
    },
    "settings.space_data_err.not_recorded": {
        "en": "This install could not record the space, so nothing was brought in.",
        "ar": "تعذّر على هذا التثبيت تسجيل المساحة، فلم يُدخل شيء.",
    },
    "settings.space_data_err.missing_secret": {
        "en": "The bundle points at a secret it does not carry, so nothing was brought in.",
        "ar": "تشير الحزمة إلى سرّ لا تحمله، فلم يُدخل شيء.",
    },
    "settings.space_data_delete": {"en": "Delete this space", "ar": "حذف هذه المساحة"},
    "settings.space_data_delete_title": {"en": "Delete {name}?", "ar": "حذف {name}؟"},
    "settings.space_data_delete_confirm": {
        "en": "Everything in it is erased for good: its chats, memory, files, documents, libraries, schedules and secrets. Its members leave it. Export it first if you want a copy.",
        "ar": "يُمسح كل ما فيها نهائيًا: محادثاتها وذاكرتها وملفاتها ومستنداتها ومكتباتها ومواعيدها وأسرارها. ويخرج منها أعضاؤها. صدّرها أولًا إن أردت نسخة.",
    },
    "settings.space_data_deleted": {"en": "{name} was deleted.", "ar": "حُذفت {name}."},
    "settings.space_data_personal_hint": {
        "en": "Your own space is erased when your account is deleted.",
        "ar": "تُمسح مساحتك الخاصة عند حذف حسابك.",
    },
    "settings.space_data_err.failed": {"en": "That did not work. Try again.", "ar": "لم ينجح ذلك. حاول مجددًا."},
    "settings.space_data_err.not_yours": {"en": "That is not yours to do in this space.", "ar": "ليس لك أن تفعل ذلك في هذه المساحة."},
    "settings.space_data_err.owners_space": {
        "en": "The admin's own space holds the install's data: it is backed up with the install, never exported or deleted on its own.",
        "ar": "مساحة المسؤول الخاصة تحوي بيانات التثبيت: تُنسخ احتياطيًا معه، ولا تُصدَّر ولا تُحذف وحدها.",
    },
    "settings.space_data_err.postgres_not_yet": {
        "en": "Moving a space to or from another install is not done on a Postgres install yet. Exporting and deleting it are.",
        "ar": "لا يتم بعد نقل مساحة إلى تثبيت آخر أو منه في تثبيت يعمل على Postgres. أما تصديرها وحذفها فممكنان.",
    },
    "settings.space_data_err.database_unavailable": {
        "en": "Kazma's database cannot be reached right now. Try again in a few minutes.",
        "ar": "يتعذّر الوصول إلى قاعدة بيانات كاظمه الآن. حاول مجددًا بعد دقائق.",
    },
    "settings.space_data_err.graph_unavailable": {
        "en": "Memory's graph (Neo4j) cannot be reached, so this space's facts there are not deleted yet. Try again later.",
        "ar": "يتعذّر الوصول إلى رسم الذاكرة (Neo4j)، فلم تُحذف حقائق هذه المساحة فيه بعد. حاول لاحقًا.",
    },
    "settings.space_data_err.vectors_unavailable": {
        "en": "Memory's vector index cannot be reached, so this space's vectors there are not deleted yet. Try again later.",
        "ar": "يتعذّر الوصول إلى فهرس متجهات الذاكرة، فلم تُحذف متجهات هذه المساحة فيه بعد. حاول لاحقًا.",
    },
    "settings.space_data_err.vectors_unknown": {
        "en": "Kazma cannot find this space's vectors in memory's vector index, so nothing was deleted.",
        "ar": "لا تستطيع كاظمه إيجاد متجهات هذه المساحة في فهرس متجهات الذاكرة، فلم يُحذف شيء.",
    },
    "settings.space_data_err.no_such_space": {"en": "There is no such space.", "ar": "لا توجد مساحة كهذه."},
    "settings.space_data_err.personal_space_lives": {
        "en": "A personal space is erased once its person is deleted.",
        "ar": "تُمسح المساحة الخاصة بعد حذف صاحبها.",
    },
    "settings.space_data_err.vault_unavailable": {
        "en": "The vault cannot be opened, so nothing was deleted. Try again later.",
        "ar": "تعذّر فتح الخزنة، فلم يُحذف شيء. حاول لاحقًا.",
    },
    "settings.space_data_err.files_moving": {
        "en": "A file of this space is being moved right now. Try again in a minute.",
        "ar": "يُنقل ملف من هذه المساحة الآن. حاول مجددًا بعد دقيقة.",
    },
    "settings.space_data_err.folder_elsewhere": {
        "en": "This space's folder is a link to another place, so its files would stay there. Nothing was deleted. Ask the admin to put the folder back.",
        "ar": "مجلد هذه المساحة رابط إلى مكان آخر، فستبقى ملفاتها هناك. لم يُحذف شيء. اطلب من المسؤول إعادة المجلد إلى مكانه.",
    },
    "settings.space_data_err.crawls_remain": {
        "en": "Saved crawls could not be erased. Retry the erase.",
        "ar": "تعذّر مسح عمليات الزحف المحفوظة. أعد محاولة المسح.",
    },
    "settings.space_data_err.files_remain": {
        "en": "A file of this space could not be deleted. Nobody can open the space; delete it again to finish.",
        "ar": "تعذّر حذف ملف من هذه المساحة. لا يستطيع أحد فتحها؛ احذفها مرة أخرى لإكمال الحذف.",
    },
    "settings.space_data_err.unknown_table": {
        "en": "Kazma does not know how to find this space's records in one of its stores, so nothing was done. Report this problem.",
        "ar": "لا تعرف كاظمه كيف تجد سجلات هذه المساحة في أحد مخازنها، فلم يُفعل شيء. أبلغ عن هذه المشكلة.",
    },
    "settings.space_data_err.spaces_off": {"en": "This is done once Spaces is on for this install.", "ar": "يتم ذلك بعد تشغيل المساحات في هذا التثبيت."},
    "settings.space_data_err.identity_unavailable": {"en": "Accounts cannot be read right now. Try again.", "ar": "تتعذّر قراءة الحسابات الآن. حاول مجددًا."},
    "settings.people_err.failed": {"en": "That did not work. Try again.", "ar": "لم ينجح ذلك. حاول مجددًا."},
    "settings.people_err.spaces_off": {"en": "People are added once Spaces is on for this install.", "ar": "يُضاف الأشخاص بعد تشغيل المساحات في هذا التثبيت."},
    "settings.people_err.preconditions_missing": {"en": "Not yet: what must be in place before another person is added is listed under the form.", "ar": "ليس بعد: ما يجب استيفاؤه قبل إضافة شخص آخر مذكور تحت النموذج."},
    "settings.people_missing_head": {"en": "Before another person is added:", "ar": "قبل إضافة شخص آخر:"},
    "settings.people_missing_more": {"en": "More on this computer: kazma spaces migrate --check", "ar": "المزيد على هذا الحاسوب: «kazma spaces migrate --check»"},
    "settings.people_pre.unbound_work": {"en": "Work with no space is refused", "ar": "رفض أي عمل بلا مساحة"},
    "settings.people_pre.vault_copies": {"en": "One value per secret", "ar": "قيمة واحدة لكل سر"},
    "settings.people_pre.daily_limits": {"en": "A daily limit per person", "ar": "حد يومي لكل شخص"},
    "settings.people_pre.feature_grants": {"en": "Features per person", "ar": "ميزات لكل شخص"},
    "settings.people_pre.encrypted_copy": {"en": "Copies that leave the machine are encrypted", "ar": "النسخ التي تغادر الجهاز مشفّرة"},
    "settings.people_pre.owner_token": {"en": "The deploy check signs in with an owner API token", "ar": "فحص النشر يسجّل الدخول برمز API خاص بالمالك"},
    "settings.people_pre.space_keys": {"en": "A key per space", "ar": "مفتاح لكل مساحة"},
    "settings.people_pre.earlier_mode": {"en": "Nothing left of the older multi-user mode", "ar": "لم يبقَ شيء من وضع تعدّد المستخدمين القديم"},
    "settings.people_pre.second_lock": {"en": "Spaces' second lock on Postgres is armed", "ar": "القفل الثاني للمساحات على Postgres مُفعَّل"},
    "settings.people_pre_why.off": {"en": "The switch is off: KAZMA_PG_ROW_SECURITY was not set when Kazma started. Make the role kazma_space (kazma setup postgres), add KAZMA_PG_ROW_SECURITY=1 to the install's .env, then reload Kazma when it is idle.", "ar": "المفتاح مطفأ: لم يكن «KAZMA_PG_ROW_SECURITY» مضبوطًا عند بدء كاظمه. أنشئ الدور «kazma_space» («kazma setup postgres»)، وأضف «KAZMA_PG_ROW_SECURITY=1» إلى ملف «.env» الخاص بالتثبيت، ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.switch_gone": {"en": "KAZMA_PG_ROW_SECURITY is not set, but the lock was armed before or people are in Spaces. Put KAZMA_PG_ROW_SECURITY=1 back in the install's .env, then reload Kazma when it is idle.", "ar": "«KAZMA_PG_ROW_SECURITY» غير مضبوط، مع أن القفل كان مُفعَّلًا من قبل أو أن في المساحات أشخاصًا. أعد «KAZMA_PG_ROW_SECURITY=1» إلى ملف «.env» الخاص بالتثبيت، ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.spaces_off": {"en": "Spaces was off when Kazma started: the lock arms only at a start with Spaces on. Reload Kazma when it is idle.", "ar": "كانت المساحات مطفأة عند بدء كاظمه، والقفل لا يُفعَّل إلا عند بدءٍ والمساحات مشغّلة. أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.no_driver": {"en": "The Postgres driver (psycopg) is not installed. Run kazma update --reinstall -y, then reload Kazma when it is idle.", "ar": "مشغّل Postgres («psycopg») غير مثبّت. شغّل «kazma update --reinstall -y»، ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.failed": {"en": "Its rules could not be put in place when Kazma started. python scripts/row_security.py apply, then prove, says what stops it; then reload Kazma when it is idle.", "ar": "تعذّر وضع قواعده في مكانها عند بدء كاظمه. يبيّن «python scripts/row_security.py apply» ثم «prove» ما يمنع ذلك؛ ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.rules": {"en": "Not all of its rules were in place when Kazma started. python scripts/row_security.py apply, then prove, says what stops it; then reload Kazma when it is idle.", "ar": "لم تكن كل قواعده في مكانها عند بدء كاظمه. يبيّن «python scripts/row_security.py apply» ثم «prove» ما يمنع ذلك؛ ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.backfill": {"en": "The saved chat states were not given their spaces when Kazma started. python scripts/row_security.py apply, then prove, says what stops it; then reload Kazma when it is idle.", "ar": "لم تُنسب حالات المحادثات المحفوظة إلى مساحاتها عند بدء كاظمه. يبيّن «python scripts/row_security.py apply» ثم «prove» ما يمنع ذلك؛ ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.proof": {"en": "Its proof did not hold when Kazma started. python scripts/row_security.py prove lists each row or table to fix first; then reload Kazma when it is idle.", "ar": "لم يثبت برهانه عند بدء كاظمه. يسرد «python scripts/row_security.py prove» كل صف أو جدول يجب إصلاحه أولًا؛ ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.budget": {"en": "Its connections would not fit the database server's limit. Lower KAZMA_PG_POOL_MAX or raise the server's max_connections, then reload Kazma when it is idle.", "ar": "لن تتسع اتصالاته لحدّ خادم قاعدة البيانات. اخفض «KAZMA_PG_POOL_MAX» أو ارفع «max_connections» في الخادم، ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.refused": {"en": "Spaces was switched off while the lock was arming. Switch Spaces on, then reload Kazma when it is idle.", "ar": "أُطفئت المساحات أثناء تفعيل القفل. شغّل المساحات، ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.not_here": {"en": "It was armed when Kazma started and is no longer armed in this Kazma. Reload Kazma when it is idle; its log says why if it does not arm.", "ar": "كان مُفعَّلًا عند بدء كاظمه ولم يعد مُفعَّلًا فيها. أعد تحميل كاظمه حين تكون خاملة؛ وسجلّها يبيّن السبب إن لم يُفعَّل."},
    "settings.people_pre_why.disarmed": {"en": "Spaces was switched off while Kazma ran, and the lock with it. Switch Spaces on, then reload Kazma when it is idle.", "ar": "أُطفئت المساحات أثناء عمل كاظمه، وأُلغي القفل معها. شغّل المساحات، ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.rules_missing": {"en": "It is armed, but some of its rules are not in place and Kazma could not put them back. Its check every 15 minutes tries again, but it only puts its own pieces back and takes away what opens a space's rows; anything else stays until it is fixed by hand. python scripts/row_security.py check lists them.", "ar": "هو مُفعَّل، لكن بعض قواعده ليست في مكانها ولم تستطع كاظمه إعادتها. يحاول فحصه مجددًا كل 15 دقيقة، لكنه لا يعيد إلا أجزاءه الخاصة ولا يزيل إلا ما يفتح صفوف مساحةٍ لغيرها؛ وما سوى ذلك يبقى حتى يُصلَح يدويًا. يسردها «python scripts/row_security.py check»."},
    "settings.people_pre_why.differ_now": {"en": "It is armed, but its rules in the database differ now. Kazma's next check (within 15 minutes) puts its own pieces back and takes away what opens a space's rows; anything else stays until it is fixed by hand. python scripts/row_security.py check lists them.", "ar": "هو مُفعَّل، لكن قواعده في قاعدة البيانات تختلف الآن. يعيد فحص كاظمه التالي (خلال 15 دقيقة) أجزاءه الخاصة ويزيل ما يفتح صفوف مساحةٍ لغيرها؛ وما سوى ذلك يبقى حتى يُصلَح يدويًا. يسردها «python scripts/row_security.py check»."},
    "settings.people_pre_why.reference_no_createdb": {"en": "Kazma could not make its own copy of the rules to compare its tables with: its database login may not create a database (CREATEDB). Run kazma setup postgres, which gives it. Then an armed Kazma tries again at its next check (within 15 minutes); one that is not armed, at its next start: reload it when it is idle.", "ar": "تعذّر على كاظمه إنشاء نسختها الخاصة من القواعد لتقارن بها جداولها: لا يحق لحساب دخولها إلى قاعدة البيانات إنشاء قاعدة بيانات («CREATEDB»). شغّل «kazma setup postgres» الذي يمنحه ذلك. بعدها تحاول كاظمه المُفعَّلة مجددًا في فحصها التالي (خلال 15 دقيقة)، وغير المُفعَّلة عند بدئها التالي: أعد تحميلها حين تكون خاملة."},
    "settings.people_pre_why.reference_no_template": {"en": "Kazma could not make its own copy of the rules to compare its tables with: pgvector's table is compared, only the database superuser may make pgvector, and the server has no kazma_vector_template. As the superuser, run deploy/postgres/kazma_vector_template.sql once. Then an armed Kazma tries again at its next check (within 15 minutes); one that is not armed, at its next start: reload it when it is idle.", "ar": "تعذّر على كاظمه إنشاء نسختها الخاصة من القواعد لتقارن بها جداولها: جدول pgvector مما يُقارن، ولا يُنشئ pgvector إلا المستخدم الأعلى صلاحية في قاعدة البيانات («superuser»)، وليس في الخادم «kazma_vector_template». شغّل «deploy/postgres/kazma_vector_template.sql» مرة واحدة بصفة المستخدم الأعلى صلاحية. بعدها تحاول كاظمه المُفعَّلة مجددًا في فحصها التالي (خلال 15 دقيقة)، وغير المُفعَّلة عند بدئها التالي: أعد تحميلها حين تكون خاملة."},
    "settings.people_pre_why.reference_template": {"en": "Kazma could not make its own copy of the rules to compare its tables with: the server's kazma_vector_template is not a template the database superuser owns and no one may connect to, or it holds more than pgvector. As the superuser, drop it and run deploy/postgres/kazma_vector_template.sql again. Then an armed Kazma tries again at its next check (within 15 minutes); one that is not armed, at its next start: reload it when it is idle.", "ar": "تعذّر على كاظمه إنشاء نسختها الخاصة من القواعد لتقارن بها جداولها: «kazma_vector_template» في الخادم ليس قالبًا يملكه المستخدم الأعلى صلاحية في قاعدة البيانات («superuser») ولا يتصل به أحد، أو أنه يحوي أكثر من pgvector. احذفه بصفة المستخدم الأعلى صلاحية وشغّل «deploy/postgres/kazma_vector_template.sql» من جديد. بعدها تحاول كاظمه المُفعَّلة مجددًا في فحصها التالي (خلال 15 دقيقة)، وغير المُفعَّلة عند بدئها التالي: أعد تحميلها حين تكون خاملة."},
    "settings.people_pre_why.reference_no_role": {"en": "Kazma could not compare its tables with its own copy of the rules: the role kazma_space does not exist on the database server. As the database superuser, run deploy/postgres/kazma_app_role.sql (kazma setup postgres does). Then an armed Kazma tries again at its next check (within 15 minutes); one that is not armed, at its next start: reload it when it is idle.", "ar": "تعذّر على كاظمه مقارنة جداولها بنسختها الخاصة من القواعد: الدور «kazma_space» غير موجود في خادم قاعدة البيانات. شغّل «deploy/postgres/kazma_app_role.sql» بصفة المستخدم الأعلى صلاحية في قاعدة البيانات («superuser»)، أو شغّل «kazma setup postgres» الذي يشغّله. بعدها تحاول كاظمه المُفعَّلة مجددًا في فحصها التالي (خلال 15 دقيقة)، وغير المُفعَّلة عند بدئها التالي: أعد تحميلها حين تكون خاملة."},
    "settings.people_pre_why.reference_failed": {"en": "Kazma could not make its own copy of the rules to compare its tables with. python scripts/row_security.py check says why (kazma.log too); fix that. Then an armed Kazma tries again at its next check (within 15 minutes); one that is not armed, at its next start: reload it when it is idle.", "ar": "تعذّر على كاظمه إنشاء نسختها الخاصة من القواعد لتقارن بها جداولها. يبيّن «python scripts/row_security.py check» السبب (و«kazma.log» أيضًا)؛ أصلحه. بعدها تحاول كاظمه المُفعَّلة مجددًا في فحصها التالي (خلال 15 دقيقة)، وغير المُفعَّلة عند بدئها التالي: أعد تحميلها حين تكون خاملة."},
    "settings.second_lock_now.armed": {"en": "The running Kazma armed the second lock at its start ({when}).", "ar": "فعّلت كاظمه العاملة القفل الثاني عند بدئها ({when})."},
    "settings.second_lock_now.armed_missing": {"en": "The running Kazma armed the second lock at its start ({when}), but some of its rules are not in place now.", "ar": "فعّلت كاظمه العاملة القفل الثاني عند بدئها ({when})، لكن بعض قواعده ليست في مكانها الآن."},
    "settings.second_lock_now.not_armed": {"en": "The running Kazma has not armed the second lock.", "ar": "لم تفعّل كاظمه العاملة القفل الثاني."},
    "settings.second_lock_now.unknown": {"en": "Whether a running Kazma armed the second lock is not known.", "ar": "لا يُعرف هل فعّلت كاظمه عاملةٌ القفل الثاني."},
    "settings.second_lock_now.unreadable": {"en": "Its record, second_lock.json in the data folder, could not be read. Kazma writes it again at its next start.", "ar": "تعذّرت قراءة سجلّه، «second_lock.json» في مجلد البيانات. تكتبه كاظمه من جديد عند بدئها التالي."},
    "settings.people_pre_why.nothing_kept": {"en": "No start of Kazma has said yet whether it is armed. Reload Kazma when it is idle.", "ar": "لم يُبيّن أي بدء لـ كاظمه بعدُ هل هو مُفعَّل. أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.stale": {"en": "What was kept about it comes from a Kazma that is no longer running. Reload Kazma when it is idle.", "ar": "ما حُفظ عنه صادر عن كاظمه لم تعد تعمل. أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_pre_why.not_postgres": {"en": "Does not apply: Kazma's database is not Postgres.", "ar": "لا ينطبق: قاعدة بيانات كاظمه ليست Postgres."},
    "settings.people_pre_why.unbound_answers": {"en": "Some of Kazma's own code still answers when no space is bound. It closes with a Kazma update, not a setting.", "ar": "ما زال بعض شيفرة كاظمه نفسها يجيب حين لا تكون أي مساحة مربوطة. يُغلق هذا بتحديث لـ كاظمه، لا بإعداد."},
    "settings.people_pre_why.unbound_fallbacks": {"en": "Places in Kazma's own code still fall back to the owner's space when no space is named. It closes with a Kazma update, not a setting.", "ar": "ما زالت مواضع في شيفرة كاظمه نفسها ترجع إلى مساحة المالك حين لا تُسمّى أي مساحة. يُغلق هذا بتحديث لـ كاظمه، لا بإعداد."},
    "settings.people_pre_why.vault_disagree": {"en": "Some secrets are held in copies that disagree. kazma spaces migrate gives each one value.", "ar": "بعض الأسرار محفوظة في نسخ لا تتطابق. يعطي «kazma spaces migrate» كلًّا منها قيمة واحدة."},
    "settings.people_pre_why.not_built": {"en": "It is not built in this version of Kazma: it comes with a Kazma update.", "ar": "ليس مبنيًّا في هذا الإصدار من كاظمه: يأتي مع تحديث لـ كاظمه."},
    "settings.people_pre_why.not_held": {"en": "It is built but does not hold yet: see its own setting.", "ar": "هو مبنيّ لكنه لا يتحقق بعد: راجع إعداده الخاص."},
    "settings.people_pre_why.plain_copy": {"en": "An unencrypted copy of the backup is set to leave the machine. In Settings, Backup, Encrypted cloud copy: keep a copy of the backup passphrase off this machine and tick \"A copy of the backup passphrase is kept off this machine\", switch on \"Copy every backup to the cloud, encrypted\", Save, then Back Up Now and Prove a restore. When both pass, under Offsite Backup (Cloud Sync) turn off \"Send an unencrypted copy (a zip) after each backup\".", "ar": "نسخة غير مشفّرة من النسخة الاحتياطية مضبوطة لتغادر الجهاز. في الإعدادات، النسخ الاحتياطي، «نسخة سحابية مشفرة»: احفظ نسخة من كلمة مرور النسخ الاحتياطي خارج هذا الجهاز وعلّم «نسخة من كلمة مرور النسخ الاحتياطي محفوظة خارج هذا الجهاز»، وشغّل «انسخ كل نسخة احتياطية إلى السحابة مشفرة» واحفظ، ثم «نسخ احتياطي الآن» و«أثبت الاستعادة». حين ينجح الاثنان، في «نسخ احتياطي خارجي (مزامنة سحابية)» أطفئ «أرسل نسخة غير مشفرة (ملفاً مضغوطاً) بعد كل نسخة احتياطية»."},
    "settings.people_pre_why.no_owner_token": {"en": "The deploy check has no owner API token: it signs in with the shared secret. kazma spaces migrate makes the token.", "ar": "ليس لفحص النشر رمز API خاص بالمالك: يسجّل الدخول بالسر المشترك. يُنشئ «kazma spaces migrate» الرمز."},
    "settings.people_pre_why.owner_token_unknown": {"en": "The deploy check's token is not one of this install's admin API tokens. kazma spaces migrate makes a new one.", "ar": "رمز فحص النشر ليس من رموز API الإدارية لهذا التثبيت. يُنشئ «kazma spaces migrate» رمزًا جديدًا."},
    "settings.people_pre_why.owner_token_expired": {"en": "The deploy check's owner API token has expired. kazma spaces migrate makes a new one.", "ar": "انتهت صلاحية رمز API الخاص بالمالك لفحص النشر. يُنشئ «kazma spaces migrate» رمزًا جديدًا."},
    "settings.people_pre_why.space_keys_missing": {"en": "Some spaces have no key, or their secrets are still under the install's key. kazma spaces migrate makes the keys and seals those secrets.", "ar": "بعض المساحات بلا مفتاح، أو أن أسرارها ما زالت تحت مفتاح التثبيت. يُنشئ «kazma spaces migrate» المفاتيح ويختم تلك الأسرار."},
    "settings.people_pre_why.space_key_lost": {"en": "Some secrets name a key that is lost, and cannot be recovered here. Restore the vault from a backup that holds the key.", "ar": "بعض الأسرار تشير إلى مفتاح مفقود ولا يمكن استعادتها هنا. استعد الخزنة من نسخة احتياطية تحوي المفتاح."},
    "settings.people_pre_why.earlier_accounts": {"en": "Accounts from the older multi-user mode are still here. Remove those users in Settings, or wait for the Kazma update that moves them.", "ar": "ما زالت هنا حسابات من وضع تعدّد المستخدمين القديم. احذف أولئك المستخدمين من الإعدادات، أو انتظر تحديث كاظمه الذي ينقلها."},
    "settings.people_pre_why.unchecked": {"en": "It could not be checked: kazma.log says why. Check again once that is fixed.", "ar": "تعذّر فحصه: يبيّن «kazma.log» السبب. افحصه مجددًا بعد إصلاح ذلك."},
    "settings.people_pre_why.switch_unread": {"en": "KAZMA_PG_ROW_SECURITY is not set, and whether Spaces is on with people in it could not be read when Kazma started. Kazma reads it again within 15 minutes once its settings database answers; if people are in Spaces, put KAZMA_PG_ROW_SECURITY=1 back in the install's .env, then reload Kazma when it is idle.", "ar": "«KAZMA_PG_ROW_SECURITY» غير مضبوط، وتعذّرت عند بدء كاظمه قراءة هل المساحات مشغّلة وفيها أشخاص. تعيد كاظمه قراءته خلال 15 دقيقة حين تجيب قاعدة بيانات إعداداتها؛ وإن كان في المساحات أشخاص فأعد «KAZMA_PG_ROW_SECURITY=1» إلى ملف «.env» الخاص بالتثبيت، ثم أعد تحميل كاظمه حين تكون خاملة."},
    "settings.people_err.bad_name": {"en": "A name is 1 to 64 characters.", "ar": "الاسم من حرف واحد إلى 64 حرفًا."},
    "settings.people_err.weak_password": {"en": "A password is at least 8 characters.", "ar": "كلمة المرور 8 أحرف على الأقل."},
    "settings.people_err.name_taken": {"en": "Someone already has that name.", "ar": "هذا الاسم مستخدم لشخص آخر."},
    "settings.people_err.is_the_owner": {"en": "Your own sign-in is changed in My account.", "ar": "تُغيَّر بيانات دخولك من «حسابي»."},
    "settings.people_err.no_such_account": {"en": "That person is not there any more.", "ar": "هذا الشخص لم يعد موجودًا."},
    "settings.people_err.identity_unavailable": {"en": "Accounts cannot be read right now. Try again.", "ar": "تتعذّر قراءة الحسابات الآن. حاول مجددًا."},
    # Shared spaces (Spaces S2-12, plan 4.11, N29).
    "settings.people_spaces_title": {"en": "Shared spaces", "ar": "المساحات المشتركة"},
    "settings.people_spaces_help": {
        "en": "A space you share with people you add to it. Everyone also keeps a personal space for what "
              "they do not share.",
        "ar": "مساحة تشاركها مع من تضيفهم إليها. ويحتفظ كل شخص أيضًا بمساحة شخصية لما لا يشاركه.",
    },
    "settings.people_spaces_none": {"en": "No shared space yet.", "ar": "لا توجد مساحة مشتركة بعد."},
    "settings.people_space_new": {"en": "New shared space", "ar": "مساحة مشتركة جديدة"},
    "settings.people_space_name": {"en": "Name", "ar": "الاسم"},
    "settings.people_space_kind": {"en": "Kind", "ar": "النوع"},
    "settings.people_space_kind_plain": {"en": "Plain shared space", "ar": "مساحة مشتركة عادية"},
    "settings.people_space_kind_plain_help": {
        "en": "For family and friends: shared chats, memory, documents and schedules. No project folder, no "
              "Development, no GitHub.",
        "ar": "للعائلة والأصدقاء: محادثات وذاكرة ومستندات وجداول مشتركة. دون مجلد مشروع، ودون التطوير، ودون GitHub.",
    },
    "settings.people_space_kind_project": {"en": "Shared space with a project folder", "ar": "مساحة مشتركة بمجلد مشروع"},
    "settings.people_space_kind_project_help": {
        "en": "For development. Only this kind can ever have Development or GitHub, and only for the people "
              "you turn it on for.",
        "ar": "للتطوير. هذا النوع وحده يمكن أن يكون فيه التطوير أو GitHub، ولمن تفعّله لهم فقط.",
    },
    "settings.people_space_folder": {"en": "Project folder", "ar": "مجلد المشروع"},
    "settings.people_space_folder_help": {
        "en": "A folder on this computer that the space works in. Never Kazma's own folders, and never "
              "another space's folder.",
        "ar": "مجلد على هذا الحاسوب تعمل فيه المساحة. ليس أحد مجلدات كاظمه نفسها، ولا مجلد مساحة أخرى.",
    },
    "settings.people_space_create": {"en": "Make the space", "ar": "إنشاء المساحة"},
    "settings.people_bring_in_title": {"en": "Bring in a space", "ar": "إدخال مساحة"},
    "settings.people_bring_in_help": {
        "en": "A shared space moved from another install: the bundle its owner made there, the password they chose, and who owns it here. It arrives as a plain shared space. Nothing is merged with what this install holds: a bundle whose space or ids are already here is refused.",
        "ar": "مساحة مشتركة نُقلت من تثبيت آخر: الحزمة التي أنشأها مالكها هناك، وكلمة المرور التي اختارها، ومن يملكها هنا. تصل مساحةً مشتركة عادية. لا يُدمج شيء مع ما في هذا التثبيت: تُرفض الحزمة إن كانت مساحتها أو معرّفاتها موجودة هنا.",
    },
    "settings.people_bring_in_file": {"en": "Bundle", "ar": "الحزمة"},
    "settings.people_bring_in_password": {"en": "Its password", "ar": "كلمة مرورها"},
    "settings.people_bring_in_owner": {"en": "Who owns it here", "ar": "من يملكها هنا"},
    "settings.people_bring_in_go": {"en": "Bring it in", "ar": "إدخالها"},
    "settings.people_bring_in_done": {"en": "{name} was brought in.", "ar": "أُدخلت {name}."},
    "settings.people_space_created": {"en": "{name} is made.", "ar": "أُنشئت {name}."},
    "settings.people_space_members.zero": {"en": "no members", "ar": "لا أعضاء"},
    "settings.people_space_members.one": {"en": "1 member", "ar": "عضو واحد"},
    "settings.people_space_members.two": {"en": "{n} members", "ar": "عضوان"},
    "settings.people_space_members.few": {"en": "{n} members", "ar": "{n} أعضاء"},
    "settings.people_space_members.many": {"en": "{n} members", "ar": "{n} عضوًا"},
    "settings.people_space_members.other": {"en": "{n} members", "ar": "{n} عضو"},
    "settings.people_err.admin_only": {"en": "Only the admin can do that.", "ar": "المسؤول وحده يستطيع ذلك."},
    "settings.people_err.bad_kind": {"en": "Choose the kind of space.", "ar": "اختر نوع المساحة."},
    "settings.people_err.folder_empty": {"en": "Name the project folder.", "ar": "حدّد مجلد المشروع."},
    "settings.people_err.folder_network": {
        "en": "Choose a folder on this computer, not a network or device path.",
        "ar": "اختر مجلدًا على هذا الحاسوب، لا مسارًا شبكيًا أو مسار جهاز.",
    },
    "settings.people_err.folder_relative": {"en": "Give the folder's full path.", "ar": "اكتب المسار الكامل للمجلد."},
    "settings.people_err.folder_missing": {"en": "That folder does not exist.", "ar": "هذا المجلد غير موجود."},
    "settings.people_err.folder_not_a_folder": {"en": "That is a file, not a folder.", "ar": "هذا ملف وليس مجلدًا."},
    "settings.people_err.folder_unreachable": {"en": "That folder cannot be read right now.", "ar": "تتعذّر قراءة هذا المجلد الآن."},
    "settings.people_err.folder_kazma_folder": {
        "en": "That folder is one of Kazma's own, inside one, or holds one. Choose another.",
        "ar": "هذا المجلد من مجلدات كاظمه، أو داخل أحدها، أو يحتوي أحدها. اختر غيره.",
    },
    "settings.people_err.folder_machine_workspace": {
        "en": "That folder is, or overlaps, your own workspace on this computer. Choose another.",
        "ar": "هذا المجلد هو مساحة عملك على هذا الحاسوب أو يتداخل معها. اختر غيره.",
    },
    "settings.people_err.folder_another_space": {
        "en": "That folder is, or overlaps, another space's folder. Choose another.",
        "ar": "هذا المجلد هو مجلد مساحة أخرى أو يتداخل معه. اختر غيره.",
    },
    "settings.people_err.not_shared": {"en": "That is not a shared space.", "ar": "هذه ليست مساحة مشتركة."},
    "settings.people_err.already_member": {"en": "That person is already in this space.", "ar": "هذا الشخص موجود في هذه المساحة بالفعل."},
    "settings.people_err.not_a_member": {"en": "That person is not in this space.", "ar": "هذا الشخص ليس في هذه المساحة."},
    "settings.people_err.last_owner": {
        "en": "A shared space keeps its owner: the owner does not leave it.",
        "ar": "تبقى المساحة المشتركة مع مالكها: المالك لا يغادرها.",
    },
    "settings.people_err.not_yours": {"en": "That is not yours to do in this space.", "ar": "ليس لك أن تفعل ذلك في هذه المساحة."},
    "settings.people_err.disconnect_failed": {
        "en": "Kazma could not finish disconnecting the accounts. Check membership and connections before trying again.",
        "ar": "تعذّر على كاظمه إكمال فصل الحسابات. تحقّق من العضوية والحسابات المرتبطة قبل المحاولة مجددًا.",
    },
    "settings.people_err.memory_unavailable": {
        "en": "Kazma could not record the memory cleanup. Membership is unchanged. Some accounts may already be disconnected.",
        "ar": "تعذّر على كاظمه تسجيل طلب محو المعلومات من الذاكرة. لم تتغيّر العضوية. ربما فُصلت بعض الحسابات بالفعل.",
    },
    "settings.people_err.membership_changed": {
        "en": "This person’s memberships changed. Review their spaces and try again.",
        "ar": "تغيّرت عضويات هذا الشخص. راجع مساحاته وحاول مجددًا.",
    },
    "settings.people_err.forget_failed": {
        "en": "The person is out of the space, but the facts Kazma filed under them there could not be "
              "forgotten yet. Tell the admin.",
        "ar": "خرج الشخص من المساحة، لكن تعذّر حتى الآن نسيان الحقائق التي سجّلتها كاظمه عنه فيها. أبلغ المسؤول.",
    },
    "settings.people_development_means": {
        "en": "Development, for someone other than you: in a shared space with a project folder that they are "
              "in, they get git, GitHub and that project's files. Nothing of the project's runs on this computer "
              "for them: no shell, no tests or package installs, git with its hooks and the project's own git "
              "programs switched off, and none of your MCP servers. They approve their own file and git steps. "
              "Their always-ask actions, such as posting on X, and their folder grants come to you to approve: "
              "only you can answer those cards.",
        "ar": "التطوير لشخص غيرك: في مساحة مشتركة بمجلد مشروع هو عضو فيها، يحصل على git وGitHub وملفات ذلك "
              "المشروع. ولا يعمل له شيء من المشروع على هذا الحاسوب: لا طرفية، ولا تشغيل اختبارات أو تثبيت حزم، "
              "ويعمل git وخطافاته وبرامج المشروع الخاصة به معطّلة، ولا يصل إلى أيّ من خوادم MCP التي أعددتها. "
              "يوافق بنفسه على خطوات الملفات وgit. أما الإجراءات التي تُطلب الموافقة عليها دائمًا، كالنشر على "
              "X، ومنح صلاحية المجلدات، فتأتيك أنت لتوافق عليها: لا يجيب عن تلك البطاقات غيرك.",
    },
    "settings.people_development_title": {"en": "Turn on Development for {name}?", "ar": "تفعيل التطوير لـ {name}؟"},
    "settings.people_development_turn_on": {"en": "Turn on", "ar": "تفعيل"},
    "settings.space_members_title": {"en": "Who is in this space", "ar": "من في هذه المساحة"},
    "settings.space_members_help": {
        "en": "Everyone here sees the space's chats, memory and documents. The admin adds people.",
        "ar": "يرى كل من هنا محادثات المساحة وذاكرتها ومستنداتها. المسؤول هو من يضيف الأشخاص.",
    },
    "settings.space_members_failed": {"en": "The members could not be read. Try again.", "ar": "تعذّرت قراءة الأعضاء. حاول مجددًا."},
    "settings.space_member_admin": {"en": "The admin", "ar": "المسؤول"},
    "settings.space_role_owner": {"en": "Owner", "ar": "المالك"},
    "settings.space_role_member": {"en": "Member", "ar": "عضو"},
    "settings.space_add_person": {"en": "Add a person", "ar": "إضافة شخص"},
    "settings.space_choose_person": {"en": "Choose a person", "ar": "اختر شخصًا"},
    "settings.space_add": {"en": "Add", "ar": "إضافة"},
    "settings.space_add_gender": {"en": "Gender", "ar": "الجنس"},
    "settings.space_gender_hint": {
        "en": "Arabic writes \"she says\" and \"you say\" alike. Kazma reads such a word after this person's name by this.",
        "ar": "العربية تكتب «هي تقول» و«أنت تقول» بنفس الكلمة. تقرأ كاظمه هذه الكلمة بعد اسم هذا الشخص بحسب هذا الاختيار.",
    },
    "settings.space_gender_unsaid": {"en": "Not said", "ar": "غير محدد"},
    "settings.people_gender_title": {"en": "Gender", "ar": "الجنس"},
    "settings.people_gender_of": {"en": "Gender of {name}", "ar": "جنس {name}"},
    "settings.people_gender_saved": {"en": "Gender saved.", "ar": "حُفظ الجنس."},
    "settings.space_gender_f": {"en": "Woman", "ar": "امرأة"},
    "settings.space_gender_m": {"en": "Man", "ar": "رجل"},
    "settings.space_added": {
        "en": "{name} was added. They are told at their next page load.",
        "ar": "أُضيف {name}. سيُبلَّغ عند تحميل صفحته التالية.",
    },
    "settings.space_remove": {"en": "Take out", "ar": "إخراج"},
    "settings.space_remove_title": {"en": "Take {name} out of {space}?", "ar": "إخراج {name} من {space}؟"},
    "settings.space_remove_confirm": {
        "en": "Kazma forgets every fact it filed under them in this space: what they said about themself and "
              "what others said about them. Kazma disconnects the accounts they linked here. "
              "Their messages stay in its chats. They are told at their next "
              "page load.",
        "ar": "تنسى كاظمه كل حقيقة سجّلتها عنه في هذه المساحة: ما قاله عن نفسه وما قاله الآخرون عنه. تبقى "
              "رسائله في محادثاتها. تفصل كاظمه الحسابات التي ربطها هنا. سيُبلَّغ عند تحميل صفحته التالية.",
    },
    "settings.space_removed": {"en": "{name} was taken out.", "ar": "أُخرج {name}."},
    "settings.space_leave": {"en": "Leave this space", "ar": "مغادرة هذه المساحة"},
    "settings.space_leave_title": {"en": "Leave {name}?", "ar": "مغادرة {name}؟"},
    "settings.space_leave_confirm": {
        "en": "When you leave, Kazma forgets every fact it filed under you in this space: what you said about "
              "yourself and what others said about you. Kazma disconnects the accounts you linked here. "
              "Your messages stay in its chats, as the "
              "conversation's history. To come back, the admin adds you again.",
        "ar": "عند مغادرتك تنسى كاظمه كل حقيقة سجّلتها عنك في هذه المساحة: ما قلته عن نفسك وما قاله الآخرون "
              "عنك. تفصل كاظمه الحسابات التي ربطتها هنا. تبقى رسائلك في محادثاتها، جزءًا من تاريخ المحادثة. "
              "وللعودة يضيفك المسؤول من جديد.",
    },
    "settings.space_left": {"en": "You left {name}.", "ar": "غادرت {name}."},
    "settings.space_owner_stays": {
        "en": "You own this space, so you stay in it. To end it, delete it above.",
        "ar": "أنت مالك هذه المساحة، لذا تبقى فيها. لإنهائها احذفها من الأعلى.",
    },
    "account.notice_added_title": {"en": "You were added to a space", "ar": "أُضفت إلى مساحة"},
    "account.notice_added_body": {
        "en": "The admin added you to {space} on {when}. Switch to it from the space menu at the top of the page.",
        "ar": "أضافك المسؤول إلى {space} في {when}. انتقل إليها من قائمة المساحات أعلى الصفحة.",
    },
    "account.notice_removed_title": {"en": "You were taken out of a space", "ar": "أُخرجت من مساحة"},
    "account.notice_removed_body": {
        "en": "You were taken out of {space} on {when}. Kazma forgot the facts it filed under you there; "
              "your messages stay in its chats.",
        "ar": "أُخرجت من {space} في {when}. نسيت كاظمه الحقائق التي سجّلتها عنك هناك، وتبقى رسائلك في محادثاتها.",
    },
    "account.notice_removed_body_pending": {
        "en": "You were taken out of {space} on {when}. Kazma is forgetting the facts it filed under you there; "
              "your messages stay in its chats.",
        "ar": "أُخرجت من {space} في {when}. تنسى كاظمه الحقائق التي سجّلتها عنك هناك، وتبقى رسائلك في محادثاتها.",
    },
    "account.notice_reset_title": {"en": "Your password was reset", "ar": "أُعيد تعيين كلمة مرورك"},
    "account.notice_signed_out_title": {"en": "You were signed out everywhere", "ar": "سُجّل خروجك من كل مكان"},
    "account.notice_signed_out_body": {
        "en": "The admin ended your sessions on {when}: you sign in again on each device. "
              "If you did not expect this, tell them.",
        "ar": "أنهى المسؤول جلساتك في {when}: تسجّل الدخول من جديد على كل جهاز. إن لم تتوقع ذلك، فأبلغه.",
    },
    "account.notice_reset_body": {
        "en": "The admin reset your password on {when}. If you did not ask for this, tell them.",
        "ar": "أعاد المسؤول تعيين كلمة مرورك في {when}. إن لم تطلب ذلك، فأبلغه.",
    },
    "settings.tab_account": {
        "ar": "الحساب",
        "en": "Account",
    },
    "settings.tab_agent": {
        "ar": "الوكيل",
        "en": "Agent",
    },
    "settings.tab_appearance": {
        "ar": "المظهر",
        "en": "Appearance",
    },
    "settings.tab_backup": {
        "ar": "النسخ الاحتياطي",
        "en": "Backup",
    },
    "settings.tab_connectors": {
        "ar": "الموصلات",
        "en": "Connectors",
    },
    "settings.tab_documents": {
        "ar": "المستندات",
        "en": "Documents",
    },
    "settings.tab_email": {
        "ar": "البريد",
        "en": "Email",
    },
    "settings.tab_embedder": {
        "ar": "المُضمِّن",
        "en": "Embedder",
    },
    "settings.tab_import": {
        "ar": "استيراد/تصدير",
        "en": "Import/Export",
    },
    "settings.tab_mcp": {
        "ar": "MCP",
        "en": "MCP",
    },
    "settings.tab_memory": {
        "ar": "الذاكرة",
        "en": "Memory",
    },
    "settings.tab_models": {
        "ar": "النماذج",
        "en": "Models",
    },
    "settings.tab_packages": {
        "ar": "الحزم",
        "en": "Packages",
    },
    "settings.tab_providers_connectors": {
        "ar": "المزودون والموصلات",
        "en": "Providers & Connectors",
    },
    "settings.tab_services": {
        "ar": "الخدمات",
        "en": "Services",
    },
    "settings.tab_shortcuts": {
        "ar": "الاختصارات",
        "en": "Shortcuts",
    },
    "settings.tab_skills": {
        "ar": "المهارات",
        "en": "Skills",
    },
    "settings.tab_system": {
        "ar": "النظام",
        "en": "System",
    },
    "settings.tab_tools": {
        "ar": "الأدوات",
        "en": "Tools",
    },
    "settings.tab_voice": {
        "ar": "الصوت",
        "en": "Voice",
    },
    "settings.tab_x": {
        "ar": "إكس",
        "en": "X",
    },
    "settings.telegram": {
        "ar": "تيليجرام",
        "en": "Telegram",
    },
    "settings.temperature": {
        "ar": "درجة الحرارة:",
        "en": "Temperature:",
    },
    "settings.tenant_id": {
        "ar": "معرّف المستأجر",
        "en": "tenant-id",
    },
    "settings.tenants": {
        "ar": "المستأجرون",
        "en": "Tenants",
    },
    "settings.test": {
        "ar": "اختبار",
        "en": "Test",
    },
    "settings.test_arguments_json": {
        "ar": "وسائط الاختبار (JSON)",
        "en": "Test Arguments (JSON)",
    },
    "settings.test_before_save": {
        "ar": "اختبر الاتصال قبل الحفظ.",
        "en": "Test the connection before saving.",
    },
    "settings.test_connection": {
        "ar": "اختبار الاتصال",
        "en": "Test Connection",
    },
    "settings.test_prompt": {
        "ar": "نص الاختبار",
        "en": "Test Prompt",
    },
    "settings.test_prompt_placeholder": {
        "ar": "أدخل نصاً لتجربته عبر النماذج…",
        "en": "Enter a prompt to test across models…",
    },
    "settings.testing": {
        "ar": "جاري الاختبار…",
        "en": "Testing…",
    },
    "settings.theme": {
        "ar": "السمة",
        "en": "Theme",
    },
    "settings.time_travel_auto_maintain": {
        "ar": "تنظيف تلقائي (يوميًا)",
        "en": "Clean up automatically (daily)",
    },
    "settings.time_travel_auto_maintain_hint": {
        "ar": "ينفّذ التنظيف + VACUUM كل 24 ساعة بعد الإقلاع. أوقفه لتشغيله يدويًا فقط من لوحة التحكم.",
        "en": "Runs the prune + VACUUM every 24h on boot-cadence. Turn off to only run it manually from the Dashboard.",
    },
    "settings.time_travel_hint": {
        "ar": "تلتقط كاظمه لقطات من كل محادثة لتتيح أمرَي /replay N و /fork N. هذا الحد يتحكم بعدد اللقطات المحفوظة لكل محادثة — القيم الأعلى تسمح بتراجع أعمق لكنها تزيد حجم snapshots.db (ينمو لكل محادثة).",
        "en": "Kazma snapshots each conversation turn so /replay N and /fork N can rewind it. This cap controls how many snapshots are kept per thread — higher values allow deeper rewinds but grow snapshots.db (it accumulates per thread).",
    },
    "settings.time_travel_max_snapshots": {
        "ar": "عدد اللقطات لكل محادثة",
        "en": "Snapshots per thread",
    },
    "settings.time_travel_max_snapshots_hint": {
        "ar": "الافتراضي 50. كل لقطة تخزّن حالة المحادثة الكاملة عند تكرار مشرف واحد. القيم الأقل تصغّر قاعدة اللقطات؛ تُحذف لقطات المحادثات القديمة فقط عند التقاط جديد لنفس المحادثة.",
        "en": "Default 50. Each snapshot stores the full conversation state at one supervisor iteration. Lower values shrink the snapshot DB; old threads' snapshots are evicted only when that thread captures again.",
    },
    "settings.time_travel_restart_btn": {
        "ar": "إعادة تشغيل الخادم",
        "en": "Restart server",
    },
    "settings.time_travel_restart_message": {
        "ar": "سيعاد تشغيل الخادم لتطبيق حد اللقطات الجديد. ستُعاد الصفحة الاتصال تلقائيًا. جلسات المحادثة غير المحفوظة محفوظة.",
        "en": "The server will restart to apply the new snapshot cap. The page will reconnect automatically. Unsaved chat sessions are persisted.",
    },
    "settings.time_travel_restart_needed": {
        "ar": "إعادة تشغيل مطلوبة للتطبيق",
        "en": "Restart required to apply",
    },
    "settings.time_travel_restart_needed_hint": {
        "ar": "يُقرأ حد اللقطات عند إقلاع الخادم. ستُعاد الصفحة الاتصال تلقائيًا بعد إعادة التشغيل.",
        "en": "The snapshot cap is read when the server boots. The page will reconnect automatically after restart.",
    },
    "settings.time_travel_restart_noop": {
        "ar": "لا حاجة لإعادة التشغيل — الحد الحالي مطابق.",
        "en": "No restart needed — the running cap already matches.",
    },
    "settings.time_travel_restart_title": {
        "ar": "إعادة تشغيل الخادم؟",
        "en": "Restart server?",
    },
    "settings.time_travel_retention_days": {
        "ar": "الاحتفاظ (أيام)",
        "en": "Retention (days)",
    },
    "settings.time_travel_retention_days_hint": {
        "ar": "تُحذف اللقطات الأقدم من هذا العدد بواسطة مهمة الصيانة. يُطبَّق في التشغيل التالي — لا حاجة لإعادة التشغيل.",
        "en": "Snapshots older than this are deleted by the maintenance job. Applies to the next run — no restart needed.",
    },
    "settings.time_travel_save": {
        "ar": "حفظ إعدادات السفر عبر الزمن",
        "en": "Save time travel settings",
    },
    "settings.time_travel_title": {
        "ar": "السفر عبر الزمن (إعادة / تفريع)",
        "en": "Time travel (replay / fork)",
    },
    "settings.timeout_seconds": {
        "ar": "مهلة الانتظار (ثانية)",
        "en": "Timeout (seconds)",
    },
    "settings.title": {
        "ar": "الإعدادات",
        "en": "Settings",
    },
    "settings.token": {
        "ar": "الرمز / المفتاح",
        "en": "Token / Key",
    },
    "settings.token_name": {
        "ar": "اسم الرمز",
        "en": "Token name",
    },
    "settings.tool_registry": {
        "ar": "سجل الأدوات",
        "en": "Tool Registry",
    },
    # Settings -> MCP, a server's state dot (its title and spoken label).
    "settings.mcp_state_running": {
        "ar": "يعمل",
        "en": "Running",
    },
    "settings.mcp_state_stopped": {
        "ar": "متوقف",
        "en": "Stopped",
    },
    # Settings -> MCP, the switch's spoken label.
    "settings.mcp_switch_label": {
        "ar": "تشغيل {name} أو إيقافه",
        "en": "Turn {name} on or off",
    },
    "settings.tools_requiring_approval": {
        "ar": "الأدوات التي تتطلب موافقة (مفصولة بفواصل)",
        "en": "Tools Requiring Approval (comma-separated)",
    },
    "settings.transport": {
        "ar": "نوع النقل",
        "en": "Transport",
    },
    "settings.truncate_oldest": {
        "ar": "اقتطاع الأقدم",
        "en": "Truncate Oldest",
    },
    "settings.turn_notify_hint": {
        "ar": "إشعار سطح المكتب وعلامة في عنوان التبويب عند انتهاء مهمة الوكيل في تبويب بالخلفية. ينطبق على محادثة الويب.",
        "en": "Desktop notification + tab-title marker when an agent turn completes in a background tab. Applies to the web chat.",
    },
    "settings.turn_notify_hint2": {
        "ar": "سيطلب المتصفح إذن الإشعارات عند إرسال أول مهمة. رفض الإذن هناك يعطل هذه الميزة أيضاً.",
        "en": "The browser will ask for notification permission the first time you send a task. Denying it there also disables this feature.",
    },
    "settings.turn_notify_label": {
        "ar": "أشعرني عند انتهاء المهمة الجارية",
        "en": "Notify me when a running task finishes",
    },
    "settings.turn_notify_save": {
        "ar": "حفظ تفضيل الإشعارات",
        "en": "Save notification preference",
    },
    "settings.turn_notify_title": {
        "ar": "إشعارات المهام",
        "en": "Task notifications",
    },
    "settings.push_state_on": {
        "ar": "الإشعارات المدفوعة (Web Push) تعمل: كل متصفح سمح بالإشعارات يُبلَّغ عند انتهاء مهمة، حتى إذا أُغلق تبويب كاظمه أو كان على الهاتف.",
        "en": "Web Push is on: each browser that allows notifications is told when a task finishes, even with Kazma's tab closed or on a phone.",
    },
    "settings.push_state_not_installed": {
        "ar": "الإشعارات المدفوعة (Web Push) متوقفة: هذا التثبيت ليس فيه جزء الإشعارات المدفوعة. لتشغيلها أضف «الإشعارات المدفوعة» من الإعدادات ← الحزم، ثم أعد تحميل الخادم. حتى ذلك الحين يُقال انتهاء المهمة في تبويب كاظمه المفتوح فقط.",
        "en": "Web Push is off: this install does not have the push notifications part. To turn it on, add “Push notifications” in Settings → Packages, then reload the server. Until then a finished task is said only in an open Kazma tab.",
    },
    "settings.push_state_no_key": {
        "ar": "الإشعارات المدفوعة (Web Push) متوقفة: تعذّر على كاظمه إنشاء مفتاح الإشعارات. السبب في السجل (الإعدادات ← النظام)؛ افتح هذه الصفحة مرة أخرى بعد إصلاحه. حتى ذلك الحين يُقال انتهاء المهمة في تبويب كاظمه المفتوح فقط.",
        "en": "Web Push is off: Kazma could not make its push key. The reason is in the log (Settings → System); open this page again once it is fixed. Until then a finished task is said only in an open Kazma tab.",
    },
    "settings.turn_spending_saved": {
        "ar": "تم حفظ حدود الإنفاق",
        "en": "Spending limits saved",
    },
    "settings.turn_spending_title": {
        "ar": "حدود الإنفاق",
        "en": "Spending limits",
    },
    "settings.outside_watch_hint": {
        "ar": "كل ما يراقب كاظمه غير هذا يعمل على هذا الجهاز نفسه، فلا شيء منه يستطيع أن يخبرك أن الجهاز توقف أو نام أو انقطع عن الشبكة. بعد الربط بالمراقب يرسل إليه الحارس نبضة كل دقيقة، ويراسلك المراقب من خارج الجهاز عبر بوت خاص به.",
        "en": "Everything else that watches Kazma runs on this machine, so none of it can say the machine is off, asleep or cut off from the network. Paired with the observer, the guard sends it a heartbeat every minute, and the observer messages you from outside through a bot of its own.",
    },
    "settings.outside_watch_observer": {
        "ar": "المراقب",
        "en": "Observer",
    },
    "settings.outside_watch_last_heartbeat": {
        "ar": "آخر نبضة استلمها المراقب",
        "en": "Last heartbeat the observer took",
    },
    "settings.outside_watch_never": {
        "ar": "لا شيء بعد",
        "en": "None yet",
    },
    "settings.outside_watch_guard": {
        "ar": "نبضة الحارس",
        "en": "The guard's heartbeat",
    },
    "settings.outside_watch_guard_reached": {
        "ar": "تصل",
        "en": "Delivered",
    },
    "settings.outside_watch_guard_reaching": {
        "ar": "تبدأ",
        "en": "Starting",
    },
    "settings.outside_watch_guard_unreachable": {
        "ar": "لم يرد المراقب",
        "en": "The observer did not answer",
    },
    "settings.outside_watch_guard_rejected": {
        "ar": "رفضها المراقب: أعد الربط",
        "en": "The observer refused it: pair again",
    },
    "settings.outside_watch_guard_key_unprotected": {
        "ar": "تعذّر حصر ملف المفتاح في هذا الحساب، فلا يُستخدم",
        "en": "The key file could not be restricted to this account, so it is not used",
    },
    "settings.outside_watch_guard_key_invalid": {
        "ar": "تعذّرت قراءة ملف المفتاح: أعد الربط",
        "en": "The key file cannot be read: pair again",
    },
    "settings.outside_watch_guard_bad_url": {
        "ar": "عنوان المراقب ليس https",
        "en": "The observer's address is not https",
    },
    "settings.outside_watch_guard_off": {
        "ar": "متوقفة",
        "en": "Off",
    },
    "settings.outside_watch_guard_none": {
        "ar": "لا سجل: لم يشغّل الحارس كاظمه",
        "en": "No record: Kazma was not started by the guard",
    },
    "settings.outside_watch_now": {
        "ar": "الآن",
        "en": "Now",
    },
    "settings.outside_watch_cond_up": {
        "ar": "يعمل",
        "en": "Up",
    },
    "settings.outside_watch_cond_maintenance": {
        "ar": "صيانة مخطط لها",
        "en": "Planned maintenance",
    },
    "settings.outside_watch_cond_machine_unreachable": {
        "ar": "لا يمكن الوصول إلى الجهاز (الكهرباء أو الشبكة أو السكون)",
        "en": "The machine is not reachable (power, network or sleep)",
    },
    "settings.outside_watch_cond_tunnel_down": {
        "ar": "النفق متوقف؛ كاظمه نفسها تعمل",
        "en": "The tunnel is down; Kazma itself is running",
    },
    "settings.outside_watch_cond_kazma_restarting": {
        "ar": "كاظمه متوقفة؛ الحارس يعيد تشغيلها",
        "en": "Kazma is down; the guard is restarting it",
    },
    "settings.outside_watch_cond_kazma_down": {
        "ar": "كاظمه متوقفة",
        "en": "Kazma is down",
    },
    "settings.outside_watch_cond_dependency_down": {
        "ar": "كاظمه تعمل؛ لكن أحد ما تعتمد عليه غائب",
        "en": "Kazma is up; a dependency is away",
    },
    "settings.outside_watch_cond_guard_gone": {
        "ar": "توقف الحارس؛ كاظمه بلا مراقبة",
        "en": "The guard stopped; Kazma is unsupervised",
    },
    "settings.outside_watch_cond_disk_critical": {
        "ar": "القرص ممتلئ تقريباً",
        "en": "The disk is almost full",
    },
    "settings.outside_watch_cond_observer_refused": {
        "ar": "لا يستطيع المراقب عبور Cloudflare Access",
        "en": "The observer cannot pass Cloudflare Access",
    },
    "settings.outside_watch_cond_unreachable": {
        "ar": "لا يمكن الوصول إلى كاظمه",
        "en": "Kazma is not reachable",
    },
    "settings.outside_watch_cond_heartbeat_silent": {
        "ar": "لا يسمع Kazma Watch شيئًا من كاظمه (الكهرباء أو الشبكة أو السكون أو حارسها)",
        "en": "Kazma Watch hears nothing from Kazma (power, network, sleep or its guard)",
    },
    "settings.outside_watch_week": {
        "ar": "هذا الأسبوع",
        "en": "This week",
    },
    "settings.outside_watch_up_pct": {
        "ar": "يعمل {pct}% من الوقت",
        "en": "Up {pct}% of the time",
    },
    "settings.outside_watch_no_readings": {
        "ar": "لا قراءات بعد",
        "en": "No readings yet",
    },
    "settings.outside_watch_incidents": {
        "ar": "الأعطال هذا الأسبوع",
        "en": "Incidents this week",
    },
    "settings.outside_watch_no_incidents": {
        "ar": "لا شيء",
        "en": "None",
    },
    "settings.outside_watch_started": {
        "ar": "بدأ {when}",
        "en": "began {when}",
    },
    "settings.outside_watch_ended": {
        "ar": "انتهى {when}",
        "en": "ended {when}",
    },
    "settings.outside_watch_ongoing": {
        "ar": "ما زال مستمراً",
        "en": "still going on",
    },
    "settings.outside_watch_observer_error": {
        "ar": "لم يرد المراقب. سجل الحارس نفسه أعلاه.",
        "en": "The observer did not answer. The guard's own record is above.",
    },
    "settings.turn_timeout_env": {
        "ar": "هذه القيمة مضبوطة بالمتغير KAZMA_TURN_TIMEOUT_SECONDS في بيئة الخادم؛ غيّرها هناك.",
        "en": "Set by KAZMA_TURN_TIMEOUT_SECONDS in the server's environment; change it there.",
    },
    "settings.turn_timeout_hint": {
        "ar": "ينطبق على كل الواجهات: محادثة الويب وتطبيقات المحادثة وسطر الأوامر والمهام المجدولة. يُحسب وقت تشغيل الدور فقط، ولا يُحسب أبدًا وقت انتظار موافقتك. الدور الذي يتجاوزه يتوقف ويقول ذلك، ويصلك تنبيه. تستخدم المهمة المتتبّعة ميزانيتها الخاصة عند بدئها. يبقى الحد ساريًا عند اختيار /long وحده. القيمة 0 تعني بلا حد (الافتراضي).",
        "en": "Every surface applies it: the web chat, the chat apps, the command line and scheduled tasks. Only the time a turn runs counts, never the time it waits for your approval. A turn that runs past it is stopped and says so, and you get an alert. A tracked task uses its own budget once it starts. /long alone keeps this limit. 0 means no limit (the default).",
    },
    "settings.turn_timeout_saved": {
        "ar": "تم حفظ حد وقت الدور",
        "en": "Turn time limit saved",
    },
    "settings.turn_timeout_seconds": {
        "ar": "أوقف الدور إذا استمر أكثر من (ثانية)",
        "en": "Stop a turn that runs longer than (seconds)",
    },
    "settings.turn_timeout_title": {
        "ar": "حد وقت الدور",
        "en": "Turn time limit",
    },
    "settings.turn_token_budget": {
        "ar": "أوقف الدور إذا أنفق أكثر من (رمز)",
        "en": "Stop a turn that spends more than (tokens)",
    },
    "settings.turn_token_budget_hint": {
        "ar": "يُحسب كل استدعاء للنموذج في دور محادثة واحد. عند 70٪ يُطلب من النموذج أن ينهي بما لديه؛ وعند الحد يتوقف الدور ويقول ذلك، والرد بـ «كمل» يبدأ دورًا جديدًا. تستخدم المهمة المتتبّعة ميزانيتها الخاصة عند بدئها. يبقى الحد ساريًا عند اختيار /long وحده. القيمة 0 تعني بلا حد؛ الافتراضي 500,000.",
        "en": "Every model call of one chat turn counts. At 70% the model is asked to finish with what it has; at the limit the turn stops and says so, and replying “continue” starts a new turn. A tracked task uses its own budget once it starts. /long alone keeps this limit. 0 means no limit; the default is 500,000.",
    },
    "settings.uninstall": {
        "ar": "إزالة",
        "en": "Uninstall",
    },
    "settings.unknown": {
        "ar": "غير معروف",
        "en": "unknown",
    },
    "settings.update_available": {
        "ar": "يتوفر تحديث:",
        "en": "Update available:",
    },
    "settings.update_check_failed": {
        "ar": "تعذّر التحقق من التحديثات:",
        "en": "Could not check for updates:",
    },
    "settings.upload_file": {
        "ar": "رفع ملف",
        "en": "Upload File",
    },
    "settings.upload_or_paste": {
        "ar": "ارفع ملف إعدادات أو الصقه (YAML أو JSON). سترى ما سيتغير قبل كتابة أي شيء، وتبقى المفاتيح التي لديك الآن.",
        "en": "Upload or paste a settings file (YAML or JSON). You see what will change before anything is written, and the keys you have now are kept.",
    },
    "settings.url": {
        "ar": "العنوان",
        "en": "URL",
    },
    "settings.username": {
        "ar": "اسم المستخدم",
        "en": "Username",
    },
    "settings.vector_status_checking": {
        "ar": "المتجهات: لم يُفحص المخزن بعد",
        "en": "Vector: not checked yet",
    },
    "settings.vector_status_full": {
        "ar": "المتجهات: كاملة (محلية)",
        "en": "Vector: full (local)",
    },
    "settings.vector_status_needs_setup": {
        "ar": "المتجهات: تحتاج إلى إعداد",
        "en": "Vector: needs setup",
    },
    "settings.vector_status_remote_ready": {
        "ar": "المتجهات: بحث وكتابة عن بُعد",
        "en": "Vector: remote search + write",
    },
    "settings.vector_status_unreachable": {
        "ar": "المتجهات: المخزن البعيد لا يستجيب",
        "en": "Vector: remote store not answering",
    },
    "settings.web": {
        "ar": "ويب",
        "en": "Web",
    },
    "settings.webhook_secret": {
        "ar": "سر الويب هوك",
        "en": "Webhook Secret",
    },
    "settings.webhooks": {
        "ar": "الويب هوك",
        "en": "Webhooks",
    },
    "settings.workspace": {
        "ar": "مساحة العمل",
        "en": "Workspace",
    },
    "settings.x_access_token": {
        "ar": "رمز الوصول",
        "en": "Access Token",
    },
    "settings.x_access_token_secret": {
        "ar": "سر رمز الوصول",
        "en": "Access Token Secret",
    },
    "settings.x_api_key": {
        "ar": "مفتاح API",
        "en": "API Key (consumer key)",
    },
    "settings.x_api_key_secret": {
        "ar": "سر مفتاح API",
        "en": "API Key Secret",
    },
    "settings.x_audit_action": {
        "ar": "العملية",
        "en": "Action",
    },
    "settings.x_audit_details": {
        "ar": "انقر لقراءة النص",
        "en": "Click a row to read the tweet",
    },
    "settings.x_audit_empty": {
        "ar": "لا يوجد نشاط مسجّل بعد — ستظهر العمليات هنا بعد أول استدعاء للواجهة.",
        "en": "No X activity recorded yet — entries appear here after the first API call.",
    },
    "settings.x_audit_hint": {
        "ar": "كل عملية من واجهة إكس — نشر، ردود، حذف، أخطاء — بالنص والوقت. انقر على صف لقراءة التغريدة.",
        "en": "Every X API call — posts, replies, deletes, errors — with the tweet text and timestamp. Click a row to read the tweet.",
    },
    "settings.x_audit_moved": {
        "ar": "كل طلب أرسلته كاظمه إلى إكس مع النص الكامل — أصبح الآن في صفحة المهام المجدولة بجوار المنشورات التي أنتجته.",
        "en": "Every X call Kazma made, with full content — now on the Scheduled page, next to the posts that produced it.",
    },
    "settings.x_audit_open": {
        "ar": "فتح نشاط إكس",
        "en": "Open X activity",
    },
    "settings.x_audit_refresh": {
        "ar": "تحديث",
        "en": "Refresh",
    },
    "settings.x_audit_status": {
        "ar": "الحالة",
        "en": "Status",
    },
    "settings.x_audit_text": {
        "ar": "نص المنشور",
        "en": "Post text",
    },
    "settings.x_audit_title": {
        "ar": "سجل التدقيق",
        "en": "Audit log",
    },
    "settings.x_audit_tweet": {
        "ar": "التغريدة",
        "en": "Tweet",
    },
    "settings.x_audit_when": {
        "ar": "الوقت",
        "en": "When",
    },
    "settings.x_configured": {
        "ar": "المفاتيح محفوظة",
        "en": "Keys stored",
    },
    "settings.x_disconnect": {
        "ar": "قطع الاتصال",
        "en": "Disconnect",
    },
    "settings.x_docs_hint": {
        "ar": "الدليل:",
        "en": "Guide:",
    },
    "settings.x_docs_link": {
        "ar": "ناشر إكس",
        "en": "X publisher",
    },
    "settings.x_enabled": {
        "ar": "تفعيل النشر (بعد حفظ المفاتيح)",
        "en": "Enable posting (after keys are saved)",
    },
    "settings.x_handle": {
        "ar": "المعرف (للعرض وتجاهل الإشارة الذاتية)",
        "en": "Handle (for display + mention skip)",
    },
    "settings.x_hitl_note": {
        "ar": "حماية: x_post وx_delete_post تتطلبان موافقة دائماً حتى في وضع YOLO. الواجهة الرسمية فقط — لا نشر عبر المتصفح.",
        "en": "Fail-safe: x_post / x_delete_post always interrupt for approval, even in YOLO. Official API only — no browser posting.",
    },
    "settings.x_howto": {
        "ar": "developer.x.com ← مشروع وتطبيق ← مصادقة المستخدم = قراءة وكتابة ← المفاتيح ← ولّد قيم OAuth 1.0a الأربع. رمز Bearer لا ينشر. ضع وسم الحساب الآلي في إعدادات إكس.",
        "en": "developer.x.com → Project + App → User authentication = Read and write → Keys and tokens → generate the four OAuth 1.0a values. The Bearer token cannot post. Label the account Automated in X settings.",
    },
    "settings.x_kill_switch": {
        "ar": "KAZMA_X_POST=0 مفعّل — النشر معطّل تماماً.",
        "en": "KAZMA_X_POST=0 is set — posting is hard-disabled.",
    },
    "settings.x_max_day": {
        "ar": "أقصى تغريدات في اليوم",
        "en": "Max posts per day (Kazma cap)",
    },
    "settings.x_max_month": {
        "ar": "أقصى تغريدات في 30 يوماً",
        "en": "Max posts per 30 days",
    },
    "settings.x_not_configured": {
        "ar": "غير مُعدّ",
        "en": "Not configured",
    },
    "settings.x_per_day": {
        "ar": "اليوم",
        "en": "today",
    },
    "settings.x_quota": {
        "ar": "حد كاظمه",
        "en": "Kazma cap",
    },
    "settings.x_refresh": {
        "ar": "تحديث",
        "en": "Refresh",
    },
    "settings.x_save": {
        "ar": "حفظ المفاتيح",
        "en": "Save keys",
    },
    "settings.x_show_keys": {
        "ar": "إظهار القيم أثناء الكتابة",
        "en": "Show values while typing",
    },
    "settings.x_status": {
        "ar": "الحالة",
        "en": "Status",
    },
    "settings.x_subtitle": {
        "ar": "انشر باسمك عبر OAuth 1.0a من developer.x.com (قراءة وكتابة). المفاتيح في الخزنة لا في الدردشة. كل تغريدة تحتاج موافقتك.",
        "en": "Tweet as you via developer.x.com OAuth 1.0a (Read + Write). Keys go in the vault — never in chat. Each post still needs your approval.",
    },
    "settings.x_test": {
        "ar": "اختبار (users/me)",
        "en": "Test (users/me)",
    },
    "settings.x_title": {
        "ar": "إكس (واجهة رسمية)",
        "en": "X (official API)",
    },
    "settings.outbound_allowed_targets": {
        "ar": "أهداف الإرسال المسموحة",
        "en": "Outbound allowed targets",
    },
    "settings.outbound_allowed_targets_hint": {
        "ar": "فارغ = مسموح (تبقى الموافقة كما هي). قائمة مفصولة بفواصل بالعناوين والمحادثات (مثل owner@example.com أو telegram:12345) التي ترسل إليها كاظمه دون سؤال إضافي: البريد (إلى ونسخة) ورسائل تيليجرام وديسكورد وسلاك. أي مستلم آخر تسألك عنه أولاً. الرد في المحادثة الحالية لا يخضع لها.",
        "en": "Empty = permissive (approvals still apply). A comma-separated list of the addresses and chats (e.g. owner@example.com or telegram:12345) Kazma may send to without asking again: email (To and Cc) and Telegram, Discord and Slack messages. Any other recipient is asked about first. Replies in the conversation you are in are not held by it.",
    },
    "settings.shortcut_updated": {
        "ar": "حُدّث اختصار \"{action}\"",
        "en": "Shortcut for \"{action}\" updated",
    },
    "settings.shortcuts_reset": {
        "ar": "أُعيدت الاختصارات",
        "en": "Shortcuts reset",
    },
    "settings.username_password_required": {
        "ar": "اسم المستخدم وكلمة المرور مطلوبان",
        "en": "Username and password required",
    },
    "settings.user_create_failed": {
        "ar": "فشل إنشاء المستخدم",
        "en": "Failed to create user",
    },
    "settings.user_created": {
        "ar": "أُنشئ المستخدم",
        "en": "User created",
    },
    "settings.failed_with_reason": {
        "ar": "فشل: {error}",
        "en": "Failed: {error}",
    },
    "settings.update_failed": {
        "ar": "فشل التحديث",
        "en": "Update failed",
    },
    "settings.user_updated": {
        "ar": "حُدّث المستخدم",
        "en": "User updated",
    },
    "settings.delete_failed": {
        "ar": "فشل الحذف",
        "en": "Delete failed",
    },
    "settings.user_deleted": {
        "ar": "حُذف المستخدم",
        "en": "User deleted",
    },
    "settings.tenant_id_required": {
        "ar": "معرّف المستأجر مطلوب",
        "en": "Tenant id required",
    },
    "settings.failed": {
        "ar": "فشل",
        "en": "Failed",
    },
    "settings.tenant_added": {
        "ar": "أُضيف المستأجر",
        "en": "Tenant added",
    },
    "settings.passwords_mismatch": {
        "ar": "كلمتا المرور غير متطابقتين",
        "en": "Passwords do not match",
    },
    "settings.password_min": {
        "ar": "يجب ألا تقل كلمة المرور عن 8 أحرف",
        "en": "Password must be at least 8 characters",
    },
    "settings.password_is_sign_in_secret": {
        "ar": "دخلت بسرّ تسجيل الدخول. هو KAZMA_SECRET في ملف .env للتثبيت؛ غيّره هناك.",
        "en": "You signed in with the sign-in secret. It is KAZMA_SECRET in the install's .env file; change it there.",
    },
    "settings.current_password_incorrect": {
        "ar": "كلمة المرور الحالية غير صحيحة",
        "en": "The current password is not correct",
    },
    "settings.session_login": {
        "ar": "تسجيل دخول",
        "en": "Sign-in",
    },
    "settings.session_oidc": {
        "ar": "تسجيل دخول موحّد",
        "en": "Single sign-on",
    },
    "settings.session_local": {
        "ar": "هذا الجهاز (وصول محلي)",
        "en": "This computer (local access)",
    },
    "settings.signed_in_at": {
        "ar": "وقت تسجيل الدخول",
        "en": "Signed in",
    },
    "settings.password_changed": {
        "ar": "غُيّرت كلمة المرور",
        "en": "Password changed",
    },
    "settings.token_name_required": {
        "ar": "اسم الرمز مطلوب",
        "en": "Token name required",
    },
    "settings.token_created_copy": {
        "ar": "أُنشئ الرمز — انسخه أدناه (يُعرض مرة واحدة)",
        "en": "Token created — copy it below (shown once)",
    },
    "settings.token_created": {
        "ar": "أُنشئ الرمز",
        "en": "Token created",
    },
    "settings.token_copied": {
        "ar": "نُسخ الرمز إلى الحافظة",
        "en": "Token copied to clipboard",
    },
    "settings.curl_copied": {
        "ar": "نُسخ مثال curl",
        "en": "curl example copied",
    },
    "settings.missing_token_id": {
        "ar": "معرّف الرمز مفقود",
        "en": "Missing token id",
    },
    "settings.revoke_failed": {
        "ar": "فشل الإلغاء: {error}",
        "en": "Revoke failed: {error}",
    },
    "settings.token_revoked": {
        "ar": "أُلغي الرمز",
        "en": "Token revoked",
    },
    "settings.invalid_json_args": {
        "ar": "وسائط JSON غير صالحة",
        "en": "Invalid JSON arguments",
    },
    "settings.backup_downloaded": {
        "ar": "حُمّل النسخ الاحتياطي",
        "en": "Backup downloaded",
    },
    "settings.backup_failed_reason": {
        "ar": "فشل النسخ الاحتياطي: {error}",
        "en": "Backup failed: {error}",
    },
    "settings.settings_backup_hint": {
        "ar": "هذه إعداداتك فقط. تذكر النسخة الاحتياطية مفاتيحك بأسمائها (إشارات إلى خزنة هذا التثبيت) ولا تحفظ المفاتيح نفسها. النسخ الاحتياطية الكاملة للمحادثات والذاكرة والملفات في تبويب النسخ الاحتياطي.",
        "en": "These are your settings only. A backup names your keys (references to this install's vault) and never holds the keys themselves. Full backups of chats, memory and files are on the Backup tab.",
    },
    "settings.restore_backup": {
        "ar": "استعادة نسخة احتياطية من الإعدادات…",
        "en": "Restore settings backup…",
    },
    "settings.restoring": {
        "ar": "جارٍ الاستعادة…",
        "en": "Restoring…",
    },
    "settings.undo_restore": {
        "ar": "التراجع عن آخر استعادة",
        "en": "Undo last restore",
    },
    "settings.select_a_section": {
        "ar": "اختر قسمًا واحدًا على الأقل للاستيراد.",
        "en": "Pick at least one section to import.",
    },
    "settings.restore_source_pasted": {
        "ar": "النص أعلاه",
        "en": "the text above",
    },
    "settings.restore_too_large": {
        "ar": "الملف أكبر مما يمكن أن تكون عليه نسخة احتياطية للإعدادات (10 ميغابايت).",
        "en": "The file is larger than a settings backup can be (10 MB).",
    },
    "settings.restore_and_more": {
        "ar": "… و{count} غيرها",
        "en": "… and {count} more",
    },
    "settings.restore_from": {
        "ar": "من: {source}",
        "en": "From: {source}",
    },
    "settings.restore_backup_made": {
        "ar": "أُنشئت النسخة في {date}.",
        "en": "Backup made {date}.",
    },
    "settings.restore_backup_version": {
        "ar": "إصدار كاظمه: {version}",
        "en": "Kazma version: {version}",
    },
    "settings.restore_will_change": {
        "ar": "الإعدادات التي ستتغير: {count}",
        "en": "Settings that will change: {count}",
    },
    "settings.restore_list_added": {
        "ar": "تعود إلى {list}: {names}",
        "en": "Back in {list}: {names}",
    },
    "settings.restore_list_updated": {
        "ar": "تُحدَّث في {list}: {names}",
        "en": "Updated in {list}: {names}",
    },
    "settings.restore_keys_back": {
        "ar": "مفاتيح تُستعاد من خزنة هذا التثبيت (دون إدخال شيء): {count}",
        "en": "Keys brought back from this install's vault (nothing to enter): {count}",
    },
    "settings.restore_keys_reenter": {
        "ar": "مفاتيح لم تعد في هذه الخزنة، أدخلها مجددًا من الإعدادات: {count}",
        "en": "Keys this vault no longer has, to enter again in Settings: {count}",
    },
    "settings.restore_keys_kept": {
        "ar": "المفاتيح التي لديك الآن تبقى كما هي: {count}",
        "en": "Keys you have now stay as they are: {count}",
    },
    "settings.restore_state_kept": {
        "ar": "تبقى كما هي: {count} من سجلات كاظمه الخاصة وسجلات تسجيل الدخول.",
        "en": "Left as they are: {count} of Kazma's own records and sign-in records.",
    },
    "settings.restore_learned_kept": {
        "ar": "ما تعلّمته كاظمه (الروح) يبقى كما هو الآن.",
        "en": "What Kazma learned (its Soul) stays as it is now.",
    },
    "settings.restore_retired_kept": {
        "ar": "القيم الافتراضية التي غيّرتها كاظمه بعد النسخة تبقى على قيمتها الجديدة: {count}",
        "en": "Defaults Kazma changed since the backup keep their new value: {count}",
    },
    "settings.restore_refused": {
        "ar": "لم تُستعد لأن القيمة غير مسموح بها: {count}",
        "en": "Not restored, the value is not allowed: {count}",
    },
    "settings.restore_unchanged": {
        "ar": "مطابقة للنسخة أصلًا: {count}",
        "en": "Already as in the backup: {count}",
    },
    "settings.restore_nothing_deleted": {
        "ar": "لا يُحذف شيء، ويمكنك التراجع عن هذه الاستعادة لاحقًا.",
        "en": "Nothing is deleted, and you can undo this restore afterwards.",
    },
    "settings.restore_restart_title": {
        "ar": "إعادة تشغيل كاظمه الآن؟",
        "en": "Restart Kazma now?",
    },
    "settings.restore_restart_message": {
        "ar": "بعض الإعدادات تُقرأ عند بدء تشغيل كاظمه: المزوّدون والنماذج وتطبيقات المحادثة. أعد التشغيل الآن ليستخدم كل جزء من كاظمه الإعدادات المستعادة.",
        "en": "Some settings are read when Kazma starts: providers, models, chat apps. Restart now so every part of Kazma uses the restored ones.",
    },
    "settings.restore_nothing_to_do": {
        "ar": "إعداداتك مطابقة لهذه النسخة بالفعل؛ لا شيء لاستعادته.",
        "en": "Your settings already match this backup; nothing to restore.",
    },
    "settings.restore_preview_title": {
        "ar": "استعادة الإعدادات؟",
        "en": "Restore settings?",
    },
    "settings.restore_confirm": {
        "ar": "استعادة",
        "en": "Restore",
    },
    "settings.restore_done": {
        "ar": "الإعدادات المستعادة: {count}",
        "en": "Settings restored: {count}",
    },
    "settings.restore_changed_since": {
        "ar": "تغيّرت إعداداتك بعد المعاينة؛ هذه الخطة كما هي الآن.",
        "en": "Your settings changed since the preview; here is the plan as it is now.",
    },
    "settings.restore_failed": {
        "ar": "فشلت الاستعادة: {error}",
        "en": "Restore failed: {error}",
    },
    "settings.undo_nothing": {
        "ar": "لا توجد استعادة للتراجع عنها.",
        "en": "There is no restore to undo.",
    },
    "settings.undo_restored_at": {
        "ar": "تمت الاستعادة في {date}.",
        "en": "Restored {date}.",
    },
    "settings.undo_will_revert": {
        "ar": "إعدادات تعود إلى ما كانت عليه: {count}",
        "en": "Settings that go back to what they were: {count}",
    },
    "settings.undo_changed_since": {
        "ar": "تغيّرت مجددًا بعد الاستعادة، وتبقى كما هي الآن: {count}",
        "en": "Changed again since the restore, left as they are now: {count}",
    },
    "settings.undo_keys_kept": {
        "ar": "المفاتيح التي أعادتها الاستعادة تبقى: {count}",
        "en": "Keys the restore brought back stay: {count}",
    },
    "settings.undo_title": {
        "ar": "التراجع عن آخر استعادة؟",
        "en": "Undo the last restore?",
    },
    "settings.undo_confirm": {
        "ar": "تراجع",
        "en": "Undo",
    },
    "settings.undo_done": {
        "ar": "الإعدادات التي عادت إلى ما كانت عليه: {count}",
        "en": "Settings put back: {count}",
    },
    "settings.undo_failed": {
        "ar": "فشل التراجع: {error}",
        "en": "Undo failed: {error}",
    },
    "settings.config_exported": {
        "ar": "صُدّر الإعداد",
        "en": "Configuration exported",
    },
    "settings.export_failed": {
        "ar": "فشل التصدير: {error}",
        "en": "Export failed: {error}",
    },
    "settings.paste_or_upload": {
        "ar": "الصق أو ارفع بيانات الإعداد",
        "en": "Paste or upload config data",
    },
    "settings.google_drive_failed": {
        "ar": "اتصلت جوجل، لكن دريف فشل: {error}. اختبر البطاقة لخطوات الإصلاح.",
        "en": "Google connected, but Drive access failed: {error}. Test the card for the fix steps.",
    },
    "settings.offsite_connected": {
        "ar": "☁️ {provider} متصل — النسخ الخارجي نشط",
        "en": "☁️ {provider} connected — offsite backup active",
    },
    "settings.cloud_connect_incomplete": {
        "ar": "لم يكتمل الاتصال السحابي — افتح بطاقة المزود وحاول مجدداً",
        "en": "Cloud connect did not complete — open the provider card and try again",
    },
    "settings.retention_min": {
        "ar": "يجب أن يكون الاحتفاظ بنسخة واحدة على الأقل",
        "en": "Backup retention must be at least 1",
    },
    "settings.retention_saved.zero": {
        "ar": "حُفظ الاحتفاظ — الإبقاء على {n} نسخة",
        "en": "Backup retention saved — keeping the newest {n} backups",
    },
    "settings.retention_saved.one": {
        "ar": "حُفظ الاحتفاظ — الإبقاء على أحدث نسخة",
        "en": "Backup retention saved — keeping the newest backup",
    },
    "settings.retention_saved.two": {
        "ar": "حُفظ الاحتفاظ — الإبقاء على أحدث نسختين",
        "en": "Backup retention saved — keeping the newest {n} backups",
    },
    "settings.retention_saved.few": {
        "ar": "حُفظ الاحتفاظ — الإبقاء على أحدث {n} نسخ",
        "en": "Backup retention saved — keeping the newest {n} backups",
    },
    "settings.retention_saved.many": {
        "ar": "حُفظ الاحتفاظ — الإبقاء على أحدث {n} نسخة",
        "en": "Backup retention saved — keeping the newest {n} backups",
    },
    "settings.retention_saved.other": {
        "ar": "حُفظ الاحتفاظ — الإبقاء على أحدث {n} نسخة",
        "en": "Backup retention saved — keeping the newest {n} backups",
    },
    "settings.backup_complete.zero": {
        "ar": "اكتمل النسخ: لا قواعد بيانات، {mb} ميغابايت",
        "en": "Backup complete: {n} databases, {mb} MB",
    },
    "settings.backup_complete.one": {
        "ar": "اكتمل النسخ: قاعدة بيانات واحدة، {mb} ميغابايت",
        "en": "Backup complete: 1 database, {mb} MB",
    },
    "settings.backup_complete.two": {
        "ar": "اكتمل النسخ: قاعدتا بيانات، {mb} ميغابايت",
        "en": "Backup complete: {n} databases, {mb} MB",
    },
    "settings.backup_complete.few": {
        "ar": "اكتمل النسخ: {n} قواعد بيانات، {mb} ميغابايت",
        "en": "Backup complete: {n} databases, {mb} MB",
    },
    "settings.backup_complete.many": {
        "ar": "اكتمل النسخ: {n} قاعدة بيانات، {mb} ميغابايت",
        "en": "Backup complete: {n} databases, {mb} MB",
    },
    "settings.backup_complete.other": {
        "ar": "اكتمل النسخ: {n} قاعدة بيانات، {mb} ميغابايت",
        "en": "Backup complete: {n} databases, {mb} MB",
    },
    "settings.backup_deleted": {
        "ar": "حُذف النسخ الاحتياطي",
        "en": "Backup deleted",
    },
    "settings.archived_mb": {
        "ar": "أُرشف: {mb} م.ب. اضغط تحميل للحفظ.",
        "en": "Archived: {mb} MB. Click Download to save.",
    },
    "settings.archive_failed": {
        "ar": "فشل الأرشفة: {error}",
        "en": "Archive failed: {error}",
    },
    # ── Providers control plane ─────────────────────────────────────────
    "settings.providers_lede": {
        "ar": "المزود «قابل للوصول» عندما تستجيب قائمة نماذجه، و«يعمل» فقط عندما تعود استجابة حقيقية. هذان سؤالان مختلفان، وهذه الصفحة تسأل كليهما.",
        "en": "A provider is reachable when its model list answers, and working only when a real completion comes back. Those are different questions, so this page asks both.",
    },
    "settings.state_working": {"ar": "يعمل", "en": "Working"},
    "settings.state_chat_failing": {"ar": "المحادثة تفشل", "en": "Chat failing"},
    "settings.state_unreachable": {"ar": "لا يمكن الوصول", "en": "Unreachable"},
    "settings.state_untested": {"ar": "لم يُختبر", "en": "Not tested"},
    "settings.state_off": {"ar": "متوقف", "en": "Off"},
    "settings.state_models_ok_chat_failing": {
        "ar": "النماذج تعمل · المحادثة تفشل",
        "en": "models ok · chat failing",
    },
    "settings.configured": {"ar": "مُهيّأ", "en": "Configured"},
    "settings.select_a_provider": {
        "ar": "اختر مزودًا من القائمة لعرض تفاصيله.",
        "en": "Select a provider from the list to see its details.",
    },
    "settings.api_style": {"ar": "نمط الواجهة", "en": "API style"},
    "settings.api_version": {"ar": "إصدار الواجهة", "en": "API version"},
    "settings.system_turn": {"ar": "دور النظام", "en": "System turn"},
    "settings.declared_not_inferred": {
        "ar": "معلن، غير مستنتج",
        "en": "declared, not inferred",
    },
    "settings.capabilities": {"ar": "القدرات", "en": "Capabilities"},
    "settings.not_verified": {"ar": "غير مُتحقق منه", "en": "Not verified"},
    "settings.not_verified_hint": {
        "ar": "لم يقس أحد هذه القدرة بعد. شغّل scripts/provider_conformance.py --live لتحويلها إلى قيمة مقيسة.",
        "en": "Nobody has measured this yet. Run scripts/provider_conformance.py --live to turn it into a measured value.",
    },
    "settings.checks": {"ar": "الفحوصات", "en": "Checks"},
    "settings.check_model_list": {"ar": "قائمة النماذج", "en": "Model list"},
    "settings.check_completion": {"ar": "استجابة حقيقية", "en": "Real completion"},
    "settings.not_run_yet": {"ar": "لم يُشغّل بعد", "en": "not run yet"},
    "settings.run_checks": {"ar": "شغّل الفحوصات", "en": "Run checks"},
    "settings.why_two_checks": {
        "ar": "لماذا فحصان",
        "en": "Why two checks",
    },
    "settings.why_two_checks_body": {
        "ar": "كان زر الاختبار يستعلم قائمة النماذج فقط. على مزود مدفوع حقيقي أعاد ذلك 200 بينما أعادت كل رسالة فعلية 404 — فظهر المزود أخضر ولم تصله رسالة واحدة. الفحص الذي لا يسلك المسار الذي يستخدمه المنتج ليس فحصًا.",
        "en": "The old Test button queried the model list only. On a real paid provider that returned 200 while every real message returned 404 — so the provider showed green and never answered a single chat. A check that does not exercise the path the product uses is not a check.",
    },
    "settings.selected_models_count": {
        "ar": "النماذج المختارة",
        "en": "Models selected",
    },
    "settings.key_not_decryptable": {
        "ar": "مخزّن، لكن تعذّر فك تشفيره",
        "en": "stored, but cannot be decrypted",
    },
    "settings.api_tokens_hint": {
        "ar": "استخدم هذه الرموز لاستدعاء الواجهات المحمية من السكربتات دون لصق <code>KAZMA_SECRET</code>. أرسلها بصيغة <code>Authorization: Bearer …</code> أو <code>X-Api-Token</code>.",
        "en": "Use these tokens to call protected APIs from scripts without pasting <code>KAZMA_SECRET</code>. Send as <code>Authorization: Bearer …</code> or <code>X-Api-Token</code>.",
    },
    # Settings -> Account -> API tokens: the role a new token acts with.
    "settings.token_role_hint": {
        "ar": "يعمل الرمز بالدور المختار هنا، وهو المشغّل افتراضيًا. لا تمنح دور المشرف إلا لبرنامج تأتمنه على الإعدادات وخوادم MCP والرموز الأخرى.",
        "en": "A token acts with the role chosen here: operator by default. Give admin only to a program you trust with the settings, MCP servers and other tokens.",
    },
    "settings.graph_budget_auto": {
        "ar": "ميزانية خطوات المخطط (تلقائية): ~{n} (متوافقة مع جولات الأدوات)",
        "en": "Graph step budget (auto): ~{n} (aligned with tool rounds)",
    },
    "settings.email_client_secret_ph": {
        "ar": "سرّ العميل (GOCSPX-…)",
        "en": "Client secret (GOCSPX-…)",
    },
    "settings.email_azure_client_id_ph": {
        "ar": "معرّف تطبيق Azure (العميل)",
        "en": "Azure app (client) ID",
    },
    "settings.email_public_client_ph": {
        "ar": "اختياري للعملاء العامّين",
        "en": "Optional for public clients",
    },
    "settings.bk.working": {
        "ar": "جارٍ العمل…",
        "en": "Working…",
    },
    "settings.bk.phase": {
        "ar": "المرحلة",
        "en": "Phase",
    },
    "settings.bk.phase_starting": {
        "ar": "البدء",
        "en": "starting",
    },
    "settings.bk.phase_databases": {
        "ar": "قواعد البيانات",
        "en": "databases",
    },
    "settings.bk.phase_assets": {
        "ar": "الملفات",
        "en": "files",
    },
    "settings.bk.phase_postgres": {
        "ar": "Postgres",
        "en": "Postgres",
    },
    "settings.bk.phase_done": {
        "ar": "اكتمل",
        "en": "done",
    },
    "settings.bk.done_summary.zero": {
        "ar": "لا قواعد بيانات، {mb} ميغابايت",
        "en": "{n} databases, {mb} MB",
    },
    "settings.bk.done_summary.one": {
        "ar": "قاعدة بيانات واحدة، {mb} ميغابايت",
        "en": "1 database, {mb} MB",
    },
    "settings.bk.done_summary.two": {
        "ar": "قاعدتا بيانات، {mb} ميغابايت",
        "en": "{n} databases, {mb} MB",
    },
    "settings.bk.done_summary.few": {
        "ar": "{n} قواعد بيانات، {mb} ميغابايت",
        "en": "{n} databases, {mb} MB",
    },
    "settings.bk.done_summary.many": {
        "ar": "{n} قاعدة بيانات، {mb} ميغابايت",
        "en": "{n} databases, {mb} MB",
    },
    "settings.bk.done_summary.other": {
        "ar": "{n} قاعدة بيانات، {mb} ميغابايت",
        "en": "{n} databases, {mb} MB",
    },
    "settings.bk.synced_to": {
        "ar": "☁ نُسخت إلى {remote}",
        "en": "☁ Synced to {remote}",
    },
    "settings.bk.cloud": {
        "ar": "السحابة",
        "en": "cloud",
    },
    "settings.bk.manual": {
        "ar": "يدوي",
        "en": "Manual",
    },
    "settings.bk.auto": {
        "ar": "تلقائي",
        "en": "Auto",
    },
    "settings.bk.synced_to_title": {
        "ar": "نُسخت إلى: {remote}",
        "en": "Synced to: {remote}",
    },
    "settings.bk.cloud_label": {
        "ar": "السحابة",
        "en": "Cloud",
    },
    "settings.bk.not_synced": {
        "ar": "لم تُنسخ إلى السحابة",
        "en": "Not synced to cloud",
    },
    "settings.bk.local_only": {
        "ar": "محلية فقط",
        "en": "local only",
    },
    "settings.bk.row_summary.zero": {
        "ar": "لا قواعد بيانات · {mb} ميغابايت",
        "en": "{n} databases · {mb} MB",
    },
    "settings.bk.row_summary.one": {
        "ar": "قاعدة بيانات واحدة · {mb} ميغابايت",
        "en": "1 database · {mb} MB",
    },
    "settings.bk.row_summary.two": {
        "ar": "قاعدتا بيانات · {mb} ميغابايت",
        "en": "{n} databases · {mb} MB",
    },
    "settings.bk.row_summary.few": {
        "ar": "{n} قواعد بيانات · {mb} ميغابايت",
        "en": "{n} databases · {mb} MB",
    },
    "settings.bk.row_summary.many": {
        "ar": "{n} قاعدة بيانات · {mb} ميغابايت",
        "en": "{n} databases · {mb} MB",
    },
    "settings.bk.row_summary.other": {
        "ar": "{n} قاعدة بيانات · {mb} ميغابايت",
        "en": "{n} databases · {mb} MB",
    },
    "settings.bk.incomplete": {
        "ar": "غير مكتملة",
        "en": "incomplete",
    },
    "settings.bk.download": {
        "ar": "تنزيل",
        "en": "Download",
    },
    "settings.bk.archive": {
        "ar": "أرشفة",
        "en": "Archive",
    },
    "settings.bk.sync_active": {
        "ar": "النسخة غير المشفرة مشغّلة",
        "en": "Unencrypted copy on",
    },
    "settings.bk.sync_disabled": {
        "ar": "النسخة غير المشفرة متوقفة",
        "en": "Unencrypted copy off",
    },
    "settings.bk.pick_card": {
        "ar": "اضغط بطاقة مزوّد لتختاره وجهةً للنسخ الاحتياطي، ثم اختبر واحفظ.",
        "en": "Click a provider card to select it as the backup destination, then Test + Save.",
    },
    "settings.bk.drive_blocked_title": {
        "ar": "الوصول إلى Drive محجوب",
        "en": "Drive access blocked",
    },
    "settings.bk.drive_warning": {
        "ar": "⚠ Drive",
        "en": "⚠ Drive",
    },
    "settings.bk.active": {
        "ar": "نشط",
        "en": "active",
    },
    "settings.bk.drive_hint": {
        "ar": "يستخدم تفويض Gmail لديك — اضغط «اتصال» للسماح بالوصول إلى Drive.",
        "en": "Uses your Gmail OAuth — click Connect to authorize Drive access.",
    },
    "settings.bk.reconnect": {
        "ar": "⚠ أعد الاتصال",
        "en": "⚠ Reconnect",
    },
    "settings.bk.connected": {
        "ar": "✓ متصل",
        "en": "✓ Connected",
    },
    "settings.bk.connect": {
        "ar": "اتصال",
        "en": "Connect",
    },
    "settings.bk.drive_blocked": {
        "ar": "Drive محجوب: {reason}. اختبر البطاقة لمعرفة خطوات الإصلاح.",
        "en": "Drive blocked: {reason}. Test the card for the fix steps.",
    },
    "settings.bk.unknown_reason": {
        "ar": "سبب غير معروف",
        "en": "unknown reason",
    },
    "settings.bk.onedrive_hint": {
        "ar": "يستخدم حساب Microsoft لديك — اضغط «اتصال» للسماح بالوصول إلى الملفات.",
        "en": "Uses your Microsoft account — click Connect to authorize Files access.",
    },
    "settings.bk.webdav_hint": {
        "ar": "WebDAV — يعمل مع WD MyCloud OS5 وأي جهاز NAS.",
        "en": "WebDAV — works with WD MyCloud OS5 and any NAS.",
    },
    "settings.bk.ftp_path_ph": {
        "ar": "المسار الأساسي على الخادم (اختياري، مثل Backups/كاظمه)",
        "en": "Base path on the server (optional, e.g. Backups/Kazma)",
    },
    "settings.bk.ftp_hint": {
        "ar": "FTP عادي — يعمل مع WD MyCloud OS3 (EX4100) وأي خادم FTP.",
        "en": "Plain FTP — works with WD MyCloud OS3 (EX4100) and any FTP server.",
    },
    "settings.bk.s3_key_ph": {
        "ar": "معرّف مفتاح الوصول",
        "en": "Access Key ID",
    },
    "settings.bk.s3_secret_ph": {
        "ar": "مفتاح الوصول السري",
        "en": "Secret Access Key",
    },
    "settings.bk.s3_bucket_ph": {
        "ar": "اسم الحاوية",
        "en": "Bucket name",
    },
    "settings.bk.s3_endpoint_ph": {
        "ar": "نقطة النهاية (اختيارية، لـ B2/MinIO)",
        "en": "Endpoint (optional, for B2/MinIO)",
    },
    "settings.bk.s3_hint": {
        "ar": "Amazon S3 أو أي تخزين متوافق مع S3. الأرخص للنسخ الاحتياطي.",
        "en": "Amazon S3 or any S3-compatible storage. Cheapest for backups.",
    },
    "settings.bk.pick_provider_first": {
        "ar": "اختر مزوّدًا أولًا لتشغيل النسخة غير المشفرة أو إطفائها",
        "en": "Select a provider first to switch the unencrypted copy on or off",
    },
    "settings.bk.test_ok": {
        "ar": "متصل",
        "en": "Connected",
    },
    "settings.bk.test_failed": {
        "ar": "فشل",
        "en": "Failed",
    },
    "settings.docs.open_documents_page": {
        "ar": "افتح صفحة المستندات ←",
        "en": "Open Documents page →",
    },
    "settings.docs.enabled_durable_writes": {
        "ar": "مفعّل (كتابة دائمة)",
        "en": "Enabled (durable writes)",
    },
    "settings.docs.shadow_mode": {
        "ar": "وضع الظل",
        "en": "Shadow mode",
    },
    "settings.docs.default_authoritative": {
        "ar": "مرجعي افتراضيًا",
        "en": "Default authoritative",
    },
    "settings.docs.mode_live": {
        "ar": "الوضع (الحالي)",
        "en": "Mode (live)",
    },
    "settings.docs.max_file_bytes": {
        "ar": "أقصى حجم للملف (بايت)",
        "en": "Max file bytes",
    },
    "settings.docs.max_files_request": {
        "ar": "أقصى عدد ملفات في الطلب",
        "en": "Max files / request",
    },
    "settings.docs.worker_timeout_s": {
        "ar": "مهلة العامل (ثوانٍ)",
        "en": "Worker timeout (s)",
    },
    "settings.docs.worker_memory_mb": {
        "ar": "ذاكرة العامل (ميغابايت)",
        "en": "Worker memory (MB)",
    },
    "settings.docs.storage_free_floor_bytes": {
        "ar": "الحد الأدنى للمساحة الحرة (بايت)",
        "en": "Storage free floor (bytes)",
    },
    "settings.docs.malware_scan": {
        "ar": "فحص البرمجيات الخبيثة",
        "en": "Malware scan",
    },
    "settings.docs.malware_fail_closed": {
        "ar": "الرفض عند تعذّر فحص البرمجيات الخبيثة",
        "en": "Malware fail-closed",
    },
    "settings.docs.ocr_enabled": {
        "ar": "التعرّف الضوئي مفعّل",
        "en": "OCR enabled",
    },
    "settings.docs.ocr_tables": {
        "ar": "قراءة جداول الصفحات الممسوحة خلية خلية",
        "en": "Read tables on scanned pages cell by cell",
    },
    "settings.docs.ocr_engine": {
        "ar": "محرك التعرف الضوئي على النصوص",
        "en": "OCR engine",
    },
    "settings.docs.ocr_engine_auto": {
        "ar": "تلقائي: المحرك العصبي متى ثُبّت، وإلا Tesseract",
        "en": "Automatic: the neural engine when installed, else Tesseract",
    },
    "settings.docs.ocr_engine_neural": {
        "ar": "المحرك العصبي (العربية والأرقام الهندية)",
        "en": "Neural (Arabic and Arabic-Indic digits)",
    },
    "settings.docs.ocr_engine_tesseract": {
        "ar": "Tesseract",
        "en": "Tesseract",
    },
    "settings.docs.ocr_engine_neural_ready": {
        "ar": "المحرك العصبي مثبّت وجاهز.",
        "en": "The neural engine is installed and ready.",
    },
    "settings.docs.ocr_engine_neural_missing": {
        "ar": "المحرك العصبي غير مثبّت، فيقرأ Tesseract الصفحات. تثبيته مشروح في دليل معالجة المستندات.",
        "en": "The neural engine is not installed, so Tesseract reads the pages. The Document processing guide says how to install it.",
    },
    "settings.docs.gc_enabled": {
        "ar": "تنظيف المساحة مفعّل",
        "en": "GC enabled",
    },
    "settings.docs.indexing_enabled": {
        "ar": "الفهرسة مفعّلة",
        "en": "Indexing enabled",
    },
    "settings.docs.scanner": {
        "ar": "الفاحص:",
        "en": "Scanner:",
    },
    "settings.docs.scanner_available": {
        "ar": "{scanner} متاح",
        "en": "{scanner} available",
    },
    "settings.docs.scanner_missing": {
        "ar": "غير موجود في PATH (الوضع التلقائي يتخطّاه ما لم يُفعَّل الرفض)",
        "en": "not on PATH (auto skips unless fail-closed)",
    },
    "settings.docs.worker_profile": {
        "ar": "أين تُعالَج المستندات غير الموثوقة",
        "en": "Where untrusted documents run",
    },
    "settings.docs.profile_process": {
        "ar": "عملية محلية: حدود للوقت والذاكرة، بلا عزل للملفات أو الشبكة",
        "en": "Local process: time and memory limits, no file or network isolation",
    },
    "settings.docs.profile_container": {
        "ar": "حاوية لكل مهمة: بلا شبكة وبلا ملفات هذا التثبيت",
        "en": "A container per job: no network, none of this install's files",
    },
    "settings.docs.profile_hint": {
        "ar": "نمط الحاوية يحتاج Docker وصورة عامل المستندات. يشغّل الحارس الوسيط الذي يبدأ الحاويات، وتعرض صفحة المستندات حالته.",
        "en": "The container profile needs Docker and the document worker image. The guard runs the broker that starts the containers; the Documents page shows its state.",
    },
    "settings.docs.profile_from_environment": {
        "ar": "يحدّده المتغيّر KAZMA_DOCUMENT_WORKER_ISOLATION في البيئة، وهو يتقدّم على هذا الإعداد.",
        "en": "Set by KAZMA_DOCUMENT_WORKER_ISOLATION in the environment, which wins over this setting.",
    },
    "settings.docs.profile_old_guard": {
        "ar": "بدأ الحارس الذي يشغّل كاظمه قبل أن يصبح قادرًا على تشغيل الوسيط: أعد تشغيل الحارس مرة واحدة.",
        "en": "The guard running Kazma started before it could run the broker: restart the guard once.",
    },
    "settings.docs.container_required_notice": {
        "ar": "يتطلّب هذا التثبيت العزل في حاويات (نمط التنفيذ الصارم): تُرفض المستندات حتى تُعالَج في نمط الحاوية.",
        "en": "This install requires container isolation (the strict execution profile): documents are refused until they run in the container profile.",
    },
    "settings.docs.use_container_profile": {
        "ar": "استخدم نمط الحاوية",
        "en": "Use the container profile",
    },
    "settings.docs.opt_auto": {
        "ar": "تلقائي",
        "en": "auto",
    },
    "settings.docs.opt_on": {
        "ar": "تشغيل",
        "en": "on",
    },
    "settings.docs.opt_off": {
        "ar": "إيقاف",
        "en": "off",
    },
    "settings.docs.mode_compatibility": {
        "ar": "التوافق",
        "en": "compatibility",
    },
    "settings.mem.leave_blank": {
        "ar": "اتركه فارغًا للإبقاء على الحالي",
        "en": "leave blank to keep",
    },
    "settings.mem.vector_url": {
        "ar": "عنوان اتصال المتجهات / DSN",
        "en": "Vector connection URL / DSN",
    },
    "settings.mem.vector_url_ph": {
        "ar": "postgresql://… أو http://qdrant:6333",
        "en": "postgresql://… or http://qdrant:6333",
    },
    "settings.mem.postgres_dsn": {
        "ar": "رابط اتصال Postgres (DSN)",
        "en": "Postgres DSN",
    },
    "settings.mem.mirror_hint": {
        "ar": "تنسخ المرآة كل ذكرى وحقيقة إلى Postgres: كل تغيير خلال دورة الصيانة التالية (كل 15 دقيقة)، ومقارنة كاملة مرة في اليوم ترسل كل ما اختلف. زر المزامنة يجري تلك المقارنة الآن.",
        "en": "The mirror copies every memory and fact to Postgres: each change within the next maintenance pass (every 15 minutes), and a full comparison once a day that sends whatever differs. Sync runs that comparison now.",
    },
    "settings.mem.opt_sqlite_vec": {
        "ar": "SQLite-vec (محلي)",
        "en": "SQLite-vec (local)",
    },
    "settings.mem.opt_sqlite_only": {
        "ar": "SQLite محلي فقط",
        "en": "Local SQLite only",
    },
    "settings.mem.opt_postgres_mirror": {
        "ar": "مرآة Postgres مزدوجة",
        "en": "Postgres dual-mirror",
    },
    "settings.mem.emb_multilingual_recommended": {
        "ar": "متعدد اللغات (موصى به)",
        "en": "multilingual (recommended)",
    },
    "settings.mem.emb_english": {
        "ar": "للإنجليزية",
        "en": "English",
    },
    "settings.mem.emb_lightweight_legacy": {
        "ar": "خفيف (قديم)",
        "en": "lightweight (legacy)",
    },
    "settings.cap_vector_local": {
        "ar": "sqlite-vec المحلي: بحث وكتابة",
        "en": "Local sqlite-vec: search + write",
    },
    "settings.cap_graph_local": {
        "ar": "رسم المعتقدات يُقدَّم من جدول المعتقدات في SQLite",
        "en": "Belief graph served from SQLite beliefs table",
    },
    "settings.cap_state_local": {
        "ar": "الحالة الأساسية في SQLite المحلي (memory_state.db)",
        "en": "Primary state is local SQLite (memory_state.db)",
    },
    "settings.prov_replied_in": {
        "ar": "ردّ خلال {ms}{model}",
        "en": "replied in {ms}{model}",
    },
    "settings.prov_chat_failing_detail": {
        "ar": "قائمة النماذج تستجيب، أما الرسالة الفعلية فلا",
        "en": "the model list answers, a real message does not",
    },
    "settings.prov_no_response": {
        "ar": "لا استجابة",
        "en": "no response",
    },
    "settings.prov_last_check": {
        "ar": "آخر فحص",
        "en": "last check",
    },
    "settings.prov_from_last_check": {
        "ar": "محفوظ من آخر فحص. شغّل الفحوص مرة أخرى لمعرفة التفاصيل.",
        "en": "Saved from the last check. Run the checks again for the details.",
    },
    "settings.cap_tools": {
        "ar": "الأدوات",
        "en": "Tools",
    },
    "settings.cap_streaming": {
        "ar": "البث المتدفق",
        "en": "Streaming",
    },
    "settings.cap_json_mode": {
        "ar": "وضع JSON",
        "en": "JSON mode",
    },
    "settings.cap_vision": {
        "ar": "الرؤية",
        "en": "Vision",
    },
    "settings.cap_title_yes": {
        "ar": "قيس مع هذا المزوّد وتأكّد.",
        "en": "Measured against this provider and confirmed.",
    },
    "settings.cap_title_no": {
        "ar": "قيس مع هذا المزوّد وتبيّن أنه غير مدعوم.",
        "en": "Measured against this provider and not supported.",
    },
    "settings.cap_title_unknown": {
        "ar": "لم يُتحقَّق منه. لم يقسه أحد بعد — شغّل scripts/provider_conformance.py --live.",
        "en": "Not verified. Nobody has measured this yet — run scripts/provider_conformance.py --live.",
    },
    "settings.fact_api": {
        "ar": "الواجهة",
        "en": "API",
    },
    "settings.fact_system_turn": {
        "ar": "دور النظام",
        "en": "System turn",
    },
    "settings.fact_context": {
        "ar": "السياق",
        "en": "Context",
    },
    "settings.hub.chat_failing_hint": {
        "ar": "قائمة النماذج استجابت، إذن المفتاح والمضيف سليمان. تحقّق من مقطع إصدار الواجهة في عنوان URL الأساسي ومن النموذج المختار — هذا الزوج هو ما يرفضه <code>/chat/completions</code>.",
        "en": "The model list answered, so the key and the host are fine. Check the base URL's API version segment and the selected model — that pair is what <code>/chat/completions</code> rejects.",
    },
    "settings.hub.discovered_n": {
        "ar": "المكتشفة ({n})",
        "en": "Discovered ({n})",
    },
    "settings.hub.selected_n": {
        "ar": "(المختارة: {n})",
        "en": "({n} selected)",
    },
    "settings.hub.search_models_n.zero": {
        "ar": "ابحث في النماذج…",
        "en": "Search {n} models…",
    },
    "settings.hub.search_models_n.one": {
        "ar": "ابحث في نموذج واحد…",
        "en": "Search 1 model…",
    },
    "settings.hub.search_models_n.two": {
        "ar": "ابحث في نموذجين…",
        "en": "Search {n} models…",
    },
    "settings.hub.search_models_n.few": {
        "ar": "ابحث في {n} نماذج…",
        "en": "Search {n} models…",
    },
    "settings.hub.search_models_n.many": {
        "ar": "ابحث في {n} نموذجًا…",
        "en": "Search {n} models…",
    },
    "settings.hub.search_models_n.other": {
        "ar": "ابحث في {n} نموذج…",
        "en": "Search {n} models…",
    },
    "settings.hub.models_discovered.zero": {
        "ar": "لم يُكتشف أي نموذج محادثة",
        "en": "{n} chat models discovered",
    },
    "settings.hub.models_discovered.one": {
        "ar": "اكتُشف نموذج محادثة واحد",
        "en": "1 chat model discovered",
    },
    "settings.hub.models_discovered.two": {
        "ar": "اكتُشف نموذجا محادثة",
        "en": "{n} chat models discovered",
    },
    "settings.hub.models_discovered.few": {
        "ar": "اكتُشفت {n} نماذج محادثة",
        "en": "{n} chat models discovered",
    },
    "settings.hub.models_discovered.many": {
        "ar": "اكتُشف {n} نموذج محادثة",
        "en": "{n} chat models discovered",
    },
    "settings.hub.models_discovered.other": {
        "ar": "اكتُشف {n} نموذج محادثة",
        "en": "{n} chat models discovered",
    },
    "settings.hub.speech_models_hidden.zero": {
        "ar": " (تحويل الكلام إلى نص في الإعدادات ← الصوت)",
        "en": " ({n} speech models hidden — speech-to-text is in Settings → Voice)",
    },
    "settings.hub.speech_models_hidden.one": {
        "ar": " (أُخفي نموذج كلام واحد؛ تحويل الكلام إلى نص في الإعدادات ← الصوت)",
        "en": " (1 speech model hidden — speech-to-text is in Settings → Voice)",
    },
    "settings.hub.speech_models_hidden.two": {
        "ar": " (أُخفي نموذجا كلام؛ تحويل الكلام إلى نص في الإعدادات ← الصوت)",
        "en": " ({n} speech models hidden — speech-to-text is in Settings → Voice)",
    },
    "settings.hub.speech_models_hidden.few": {
        "ar": " (أُخفيت {n} نماذج كلام؛ تحويل الكلام إلى نص في الإعدادات ← الصوت)",
        "en": " ({n} speech models hidden — speech-to-text is in Settings → Voice)",
    },
    "settings.hub.speech_models_hidden.many": {
        "ar": " (أُخفي {n} نموذج كلام؛ تحويل الكلام إلى نص في الإعدادات ← الصوت)",
        "en": " ({n} speech models hidden — speech-to-text is in Settings → Voice)",
    },
    "settings.hub.speech_models_hidden.other": {
        "ar": " (أُخفي {n} نموذج كلام؛ تحويل الكلام إلى نص في الإعدادات ← الصوت)",
        "en": " ({n} speech models hidden — speech-to-text is in Settings → Voice)",
    },
    "settings.hub.no_models_match": {
        "ar": "لا توجد نماذج مطابقة لبحثك",
        "en": "No models match your search",
    },
    "settings.hub.platform_adapters": {
        "ar": "محوّلات المنصات",
        "en": "Platform Adapters",
    },
    "settings.hub.adapters_blurb": {
        "ar": "بيانات الاعتماد والوجهات والتوجيه لكل منصة توصيل — في مكان واحد. الرموز مشفّرة في الخزنة؛ اترك النقاط المقنّعة للإبقاء على القيمة المحفوظة.",
        "en": "Credentials, destinations and routing for every delivery platform — all in one place. Tokens are vault-encrypted; leave the masked dots to keep the saved value.",
    },
    "settings.hub.saving": {
        "ar": "جارٍ الحفظ…",
        "en": "Saving…",
    },
    "settings.hub.tg_main": {
        "ar": "Telegram — البوت الرئيسي",
        "en": "Telegram — Main bot",
    },
    "settings.hub.configured": {
        "ar": "مُعدّ",
        "en": "Configured",
    },
    "settings.hub.not_configured": {
        "ar": "غير مُعدّ",
        "en": "Not configured",
    },
    "settings.hub.enable_adapter": {
        "ar": "تفعيل محوّل هذه المنصة",
        "en": "Enable this platform adapter",
    },
    "settings.hub.testing": {
        "ar": "جارٍ الاختبار…",
        "en": "Testing…",
    },
    "settings.hub.hide": {
        "ar": "إخفاء",
        "en": "Hide",
    },
    "settings.hub.show": {
        "ar": "إظهار",
        "en": "Show",
    },
    "settings.hub.masked_hint": {
        "ar": "القيمة المحفوظة تظهر كنقاط — اكتب لاستبدالها.",
        "en": "Saved value shows as dots — type to replace it.",
    },
    "settings.hub.chat_id": {
        "ar": "معرّف المحادثة",
        "en": "Chat ID",
    },
    "settings.hub.delivery_destination": {
        "ar": "(وجهة التوصيل)",
        "en": "(delivery destination)",
    },
    "settings.hub.tg_chat_ph": {
        "ar": "123456789 (معرّف مستخدمك) أو -100…",
        "en": "123456789 (your user id) or -100…",
    },
    "settings.hub.tg_chat_hint": {
        "ar": "حيث تصل التنبيهات وتقارير السرب عند اختيار هذا المسار.",
        "en": "Where alerts and swarm reports land when this route is selected.",
    },
    "settings.hub.allowed_user_ids": {
        "ar": "معرّفات المستخدمين المسموح لهم",
        "en": "Allowed User IDs",
    },
    "settings.hub.tg_allowed_ph": {
        "ar": "123456789 — مفصولة بفواصل؛ الفراغ يجعل البوت خاصًا: لا يرد إلا على حسابك الذي تعرفه كاظمه",
        "en": "123456789 — comma-separated; empty keeps the bot private: only your own account Kazma knows",
    },
    "settings.hub.tg_group": {
        "ar": "Telegram — مجموعة",
        "en": "Telegram — Group",
    },
    "settings.hub.active": {
        "ar": "نشط",
        "en": "Active",
    },
    "settings.hub.off": {
        "ar": "متوقف",
        "en": "Off",
    },
    "settings.hub.enable_group": {
        "ar": "تفعيل مسار المجموعة",
        "en": "Enable the group route",
    },
    "settings.hub.group_hint": {
        "ar": "مسار ثانٍ اختياري — اترك الرمز المخصص فارغًا لاستخدام البوت الرئيسي",
        "en": "optional second route — leave the dedicated token empty to use the main bot",
    },
    "settings.hub.group_chat_id": {
        "ar": "معرّف محادثة المجموعة",
        "en": "Group Chat ID",
    },
    "settings.hub.group_chat_ph": {
        "ar": "-100… (يعلنه البوت عند إضافته إلى مجموعة)",
        "en": "-100… (the bot announces it when added to a group)",
    },
    "settings.hub.dedicated_token": {
        "ar": "رمز بوت مخصص",
        "en": "Dedicated Bot Token",
    },
    "settings.hub.optional": {
        "ar": "(اختياري)",
        "en": "(optional)",
    },
    "settings.hub.discord_token_ph": {
        "ar": "MTIzNDU2… (من Developer Portal ← Bot ← Reset Token)",
        "en": "MTIzNDU2… (Developer Portal → Bot → Reset Token)",
    },
    "settings.hub.channel_id": {
        "ar": "معرّف القناة",
        "en": "Channel ID",
    },
    "settings.hub.discord_channel_ph": {
        "ar": "معرّف القناة (Developer Mode ← انقر القناة بالزر الأيمن ← Copy ID)",
        "en": "channel id (Developer Mode → right-click channel → Copy ID)",
    },
    "settings.hub.discord_guild_ph": {
        "ar": "معرّف الخادم (Developer Mode ← انقر الخادم بالزر الأيمن ← Copy ID)",
        "en": "server id (Developer Mode → right-click server → Copy ID)",
    },
    "settings.hub.discord_allowed_ph": {
        "ar": "111, 222 — مفصولة بفواصل",
        "en": "111, 222 — comma-separated",
    },
    "settings.hub.slack_token_ph": {
        "ar": "xoxb-… (من تثبيت تطبيق Slack)",
        "en": "xoxb-… (from the Slack app install)",
    },
    "settings.hub.app_token": {
        "ar": "رمز التطبيق",
        "en": "App Token",
    },
    "settings.hub.app_token_hint": {
        "ar": "(اختياري، Socket Mode)",
        "en": "(optional, Socket Mode)",
    },
    "settings.hub.slack_workspace": {
        "ar": "مساحة العمل",
        "en": "Workspace",
    },
    "settings.hub.slack_channel_ph": {
        "ar": "C… (انقر القناة بالزر الأيمن ← View channel details)",
        "en": "C… (right-click channel → View channel details)",
    },
    "settings.hub.slack_allowed_ph": {
        "ar": "U0123ABCD — مفصولة بفواصل",
        "en": "U0123ABCD — comma-separated",
    },
    "settings.hub.adapters_routes": {
        "ar": "المحوّلات والمسارات",
        "en": "Adapters & Routes",
    },
    "settings.hub.routes_blurb": {
        "ar": "توجيه التوصيل — اختر المنصات التي تستقبل كل نوع من الرسائل. لا يوصل المسار إلا إذا ضُبطت وجهته أعلاه.",
        "en": "Delivery routing — pick which platforms receive each kind of message. A route only delivers when its destination above is set.",
    },
    "settings.hub.test_alert": {
        "ar": "إرسال تنبيه تجريبي",
        "en": "Send a test alert",
    },
    "settings.hub.test_alert_sending": {
        "ar": "جارٍ الإرسال…",
        "en": "Sending…",
    },
    "settings.hub.test_alert_hint": {
        "ar": "يرسل رسالة واحدة عبر مسارات التنبيهات المحفوظة، بالطريقة نفسها التي يُرسَل بها أي تنبيه حقيقي. احفظ تغييراتك أولًا.",
        "en": "Sends one message along the saved alert routes, the way a real alert travels. Save your changes first.",
    },
    "settings.hub.test_alert_sent": {
        "ar": "وصل إلى {routes}.",
        "en": "Delivered to {routes}.",
    },
    "settings.hub.test_alert_failed": {
        "ar": "لم يصل إلى {routes}: زر «اختبار» الخاص به أعلاه يوضح السبب.",
        "en": "Not delivered to {routes}: its Test button above says why.",
    },
    "settings.hub.test_alert_nowhere": {
        "ar": "لا يرسل أي مسار تنبيهات إلى أي مكان. اختر قناة واحفظ، أو أعِدّ تطبيق محادثة أعلاه.",
        "en": "No alert route sends anywhere. Tick a channel and save, or set up a chat app above.",
    },
    "settings.hub.test_alert_error": {
        "ar": "لم يُرسَل التنبيه التجريبي: {error}",
        "en": "The test alert was not sent: {error}",
    },
    "settings.hub.swarm_goes_to": {
        "ar": "تذهب مخرجات السرب إلى",
        "en": "Swarm output goes to",
    },
    "settings.hub.swarm_hint": {
        "ar": "يُرسل تقرير السرب النهائي إلى كل مسار مختار. اترك الكل دون تحديد لإرساله إلى مجموعة Telegram فقط.",
        "en": "The final swarm report is mirrored to every selected route. Leave all unchecked for the single Telegram-group target only.",
    },
    "settings.hub.route_tg_group": {
        "ar": "Telegram (مجموعة)",
        "en": "Telegram (group)",
    },
    "settings.hub.restart_hint": {
        "ar": "أعد تشغيل محوّلات المنصات دون إعادة تشغيل الخادم. الحفظ يطبّق تغييرات بيانات الاعتماد تلقائيًا.",
        "en": "Restart the platform adapters without restarting the server. Saving applies credential changes automatically.",
    },
    "settings.hub.other_integrations": {
        "ar": "تكاملات أخرى",
        "en": "Other integrations",
    },
    "settings.hub.other_hint": {
        "ar": "موصلات البريد والـ Webhook. تُدار Telegram وDiscord وSlack في محوّلات المنصات أعلاه.",
        "en": "Email and webhook connectors. Telegram, Discord and Slack are managed in Platform Adapters above.",
    },
    "settings.connector_email": {
        "ar": "البريد الإلكتروني",
        "en": "Email",
    },
    "settings.connector_webhook": {
        "ar": "Webhook",
        "en": "Webhook",
    },
    "settings.connector_status_configured": {
        "ar": "مُعدّ",
        "en": "configured",
    },
    "settings.connector_status_missing": {
        "ar": "غير مُعدّ",
        "en": "missing",
    },
    "settings.hub.google_mode": {
        "ar": "منتج Google / طريقة المصادقة",
        "en": "Google Product / Authentication Mode",
    },
    "settings.hub.google_ai_studio": {
        "ar": "Google AI Studio (مفتاح API)",
        "en": "Google AI Studio (API Key)",
    },
    "settings.hub.keep_key": {
        "ar": "اتركه فارغًا للإبقاء على المفتاح الحالي",
        "en": "leave blank to keep current key",
    },
    "settings.hub.ai_studio_key_ph": {
        "ar": "مفتاح AI Studio (AIzaSy...)",
        "en": "AI Studio Key (AIzaSy...)",
    },
    "settings.hub.base_url_optional": {
        "ar": "عنوان URL الأساسي (اختياري)",
        "en": "Base URL (Optional)",
    },
    "settings.hub.gcp_project": {
        "ar": "معرّف مشروع GCP (اختياري — يُؤخذ من gcloud/ADC عند غيابه)",
        "en": "GCP Project ID (Optional - falls back to gcloud/ADC)",
    },
    "settings.hub.gcp_location": {
        "ar": "موقع / منطقة GCP",
        "en": "GCP Location / Region",
    },
    "settings.hub.adc_hint": {
        "ar": "يصادق بأمان عبر <strong>Application Default Credentials (ADC)</strong>. اترك معرّف المشروع فارغًا ليُحدَّد تلقائيًا من إعدادات gcloud المحلية.",
        "en": "Authenticates securely via <strong>Application Default Credentials (ADC)</strong>. Keep project ID empty to auto-resolve from local gcloud config.",
    },
    "settings.hub.vertex_key_hint": {
        "ar": "يُحتسب على رصيد Google Cloud الخاص بك. المنطقة الافتراضية هي global. لا تستخدم كاظمه Google AI Studio لهذا المفتاح.",
        "en": "Billed to your Google Cloud credits. Location defaults to global. Kazma does not use Google AI Studio for this key.",
    },
    "settings.hub.vertex_guide_1": {
        "ar": "افتح console.cloud.google.com واختر المشروع الذي يحمل حساب الفوترة رصيده.",
        "en": "Open console.cloud.google.com and pick the project whose billing account holds the credits.",
    },
    "settings.hub.vertex_guide_2": {
        "ar": "افتح واجهات برمجة التطبيقات والخدمات، ثم المكتبة، وفعّل Agent Platform API. هذا هو الاسم الجديد لدى Google لـ Vertex AI.",
        "en": "Open APIs & Services, then Library, and enable Agent Platform API. That is Google's new name for Vertex AI.",
    },
    "settings.hub.vertex_guide_3": {
        "ar": "افتح واجهات برمجة التطبيقات والخدمات، ثم بيانات الاعتماد. اختر إنشاء بيانات اعتماد، ثم مفتاح API. في قيود واجهة برمجة التطبيقات اختر Agent Platform API.",
        "en": "Open APIs & Services, then Credentials. Choose Create credentials, then API key. Under API restrictions, choose Agent Platform API.",
    },
    "settings.hub.vertex_guide_4": {
        "ar": "الصق المفتاح ومعرّف المشروع من منتقي المشاريع والمنطقة. المنطقة الافتراضية هي global. نماذج 3.x لا تجيب إلا في global: وفي منطقة واحدة مثل us-central1 تعرض كاظمه نماذج 2.5 وحدها.",
        "en": "Paste the key, the project ID from the project picker, and the location. The location defaults to global. The 3.x models answer only at global: in one region, such as us-central1, Kazma lists only the 2.5 models.",
    },
    "settings.hub.vertex_guide_header": {
        "ar": "ترسل كاظمه المفتاح في ترويسة Google الخاصة به نيابةً عنك.",
        "en": "Kazma sends the key in Google's own header for you.",
    },
    "settings.hub.vertex_guide_studio": {
        "ar": "مفتاح AI Studio من aistudio.google.com يُحتسب كرصيد مدفوع مسبقًا. مكانه هو إعداد Google Gemini الآخر.",
        "en": "An AI Studio key from aistudio.google.com is billed as prepaid. It belongs in the Google Gemini preset.",
    },
    "settings.hub.vertex_guide_docs": {
        "ar": "استخدم رصيد Google Cloud (Agent Platform)",
        "en": "Use your Google Cloud credits (Agent Platform)",
    },
    "settings.hub.open_agent_platform": {
        "ar": "افتح Google Agent Platform",
        "en": "Open Google Agent Platform",
    },
    "settings.hub.token_ph": {
        "ar": "رمز / مفتاح",
        "en": "token / key",
    },
    "settings.hub.app_password_ph": {
        "ar": "كلمة مرور التطبيق",
        "en": "App password",
    },
    "settings.hub.shared_secret_ph": {
        "ar": "سرّ مشترك",
        "en": "Shared secret",
    },
    "settings.sys.secret_vault": {
        "ar": "خزنة الأسرار",
        "en": "Secret Vault",
    },
    "settings.sys.vault_enabled": {
        "ar": "الخزنة مفعّلة",
        "en": "Vault Enabled",
    },
    "settings.sys.vault_disabled": {
        "ar": "الخزنة معطّلة",
        "en": "Vault Disabled",
    },
    "settings.sys.secrets_stored.zero": {
        "ar": "الأسرار المخزّنة: {n}",
        "en": "{n} secrets stored",
    },
    "settings.sys.secrets_stored.one": {
        "ar": "الأسرار المخزّنة: {n}",
        "en": "1 secret stored",
    },
    "settings.sys.secrets_stored.two": {
        "ar": "الأسرار المخزّنة: {n}",
        "en": "{n} secrets stored",
    },
    "settings.sys.secrets_stored.few": {
        "ar": "الأسرار المخزّنة: {n}",
        "en": "{n} secrets stored",
    },
    "settings.sys.secrets_stored.many": {
        "ar": "الأسرار المخزّنة: {n}",
        "en": "{n} secrets stored",
    },
    "settings.sys.secrets_stored.other": {
        "ar": "الأسرار المخزّنة: {n}",
        "en": "{n} secrets stored",
    },
    "settings.sys.vault_hint": {
        "ar": "اضبط KAZMA_VAULT_KEY في ‎.env. من دونه تولّد إعادة التشغيل مفتاحاً وتكتبه في ‎.env (وفي وضع الإنتاج يرفض الخادم البدء بدلاً من ذلك). احتفظ به: الأسرار المحفوظة بمفتاح آخر لا تُقرأ.",
        "en": "Set KAZMA_VAULT_KEY in .env. Without one, a restart generates a key and writes it to .env (in production mode the server refuses to start instead). Keep it: secrets saved under another key cannot be read.",
    },
    "settings.sys.vault_tools_hint": {
        "ar": "يستطيع الوكيل تخزين الأسرار المشفّرة واسترجاعها (مفاتيح API والرموز وكلمات المرور) عبر الأداتين <code>vault_store</code> و<code>vault_retrieve</code>. الاسترجاع يتطلب موافقة.",
        "en": "The agent can store and retrieve encrypted secrets (API keys, tokens, passwords) using the <code>vault_store</code> and <code>vault_retrieve</code> tools. Retrieval requires HITL approval.",
    },
    "settings.sys.proxy_test_failed": {
        "ar": "فشل الاختبار",
        "en": "Test failed",
    },
    "settings.xt.ai_title": {"ar": "نموذج الذكاء الاصطناعي لـ X", "en": "X AI model"},
    "settings.xt.ai_global": {"ar": "استخدم نموذج كاظمه العام", "en": "Use Kazma's global model"},
    "settings.xt.ai_specific": {"ar": "اختر نموذجاً خاصاً بـ X", "en": "Choose a model for X"},
    "settings.xt.ai_provider": {"ar": "المزوّد", "en": "Provider"},
    "settings.xt.ai_model": {"ar": "معرّف النموذج", "en": "Model ID"},
    "settings.xt.ai_choose": {"ar": "اختر مزوّداً", "en": "Choose a provider"},
    "settings.xt.ai_choose_model": {"ar": "اختر نموذجاً", "en": "Choose a model"},
    "settings.xt.ai_model_other": {"ar": "نموذج آخر…", "en": "Another model…"},
    "settings.xt.ai_used": {"ar": "النموذج المستخدم في المعاينة", "en": "Model used in preview"},
    "settings.xt.ai_hint": {
        "ar": "يُستخدم للتصنيف وصياغة الردود والتحقق من الموقف. يدعم مزوّداً محلياً مهيّأً دون تغيير النموذج العام. لا يُستخدم نموذج بديل إذا تعذّر تشغيل النموذج المحدد. اختبره بالمعاينة قبل الحفظ.",
        "en": "Used for classification, reply drafting and stance checks. Choose a configured local provider without changing the global model. An unavailable selected model never falls back. Test it with Try it before saving.",
    },
    "settings.xt.handle_ph": {
        "ar": "@حسابك",
        "en": "@yourhandle",
    },
    "settings.xt.auto_reply": {
        "ar": "الرد التلقائي",
        "en": "Auto-reply",
    },
    "settings.xt.intro": {
        "ar": "أشر إلى حسابك وتردّ كاظمه. لا يلزم تحديد موضوع — الرمز التعبيري في الإشارة يحدد النبرة (😂 سخرية، 🤬 غضب، 🙄 جفاف، ❤️ دعم). أضف موضوعًا فقط حين تريد رأيًا معلنًا في مسألة؛ فالمواضيع تتقدّم على الصوت الافتراضي.",
        "en": "Mention @yourhandle and Kazma replies. No subject is required — the emoji in the mention picks the tone (😂 roast, 🤬 angry, 🙄 dry, ❤️ supportive). Add a subject only when you want a declared view on a topic; those still win over the default voice.",
    },
    "settings.xt.live": {
        "ar": "يعمل",
        "en": "Live",
    },
    "settings.xt.not_live": {
        "ar": "لا يعمل",
        "en": "Not live",
    },
    "settings.xt.not_ready": {
        "ar": "موصل X غير جاهز للنشر بعد — احفظ بيانات الاعتماد أعلاه واختبرها أولًا.",
        "en": "The X connector is not posting-ready yet — save and test the credentials above first.",
    },
    "settings.xt.enable": {
        "ar": "تفعيل الرد التلقائي",
        "en": "Enable auto-reply",
    },
    "settings.xt.mode": {
        "ar": "الوضع",
        "en": "Mode",
    },
    "settings.xt.mode_off": {
        "ar": "إيقاف — لا ردود أبدًا",
        "en": "off — never reply",
    },
    "settings.xt.mode_draft": {
        "ar": "مسودة — اسألني قبل النشر",
        "en": "draft — ask me before posting",
    },
    "settings.xt.mode_auto": {
        "ar": "تلقائي — انشر دون سؤال",
        "en": "auto — post without asking",
    },
    "settings.xt.auto_warning": {
        "ar": "الوضع التلقائي ينشر نصًا لم تقرأه باسمك. ابدأ بالمسودة.",
        "en": "Auto publishes text you have not read, under your name. Start with draft.",
    },
    "settings.xt.who": {
        "ar": "من يمكنه استدعاؤه",
        "en": "Who can summon it",
    },
    "settings.xt.who_allowlist": {
        "ar": "الحسابات التي أحددها فقط",
        "en": "only the handles I list",
    },
    "settings.xt.who_anyone": {
        "ar": "أي شخص يشير إليّ",
        "en": "anyone who mentions me",
    },
    "settings.xt.anyone_warning": {
        "ar": "يستطيع أي غريب إطلاق رد. ومع ذلك تبقى مطابقة المواضيع والحدود وحد المتابعين الأدنى وفحص المحتوى سارية.",
        "en": "Any stranger can trigger a reply. Subject matching, the caps, the follower floor and the content screen all still apply.",
    },
    "settings.xt.trusted": {
        "ar": "الحسابات الموثوقة",
        "en": "Trusted handles",
    },
    "settings.xt.trusted_ph": {
        "ar": "حسابك, شريكك",
        "en": "yourhandle, cohost",
    },
    "settings.xt.trusted_hint": {
        "ar": "مفصولة بفواصل. الفراغ يعني لا أحد — خطأ في الإعداد يجب ألا يفتح الحساب للجميع.",
        "en": "Comma-separated. Empty means nobody — a config mistake must not open the account to the world.",
    },
    "settings.xt.anyone_hint": {
        "ar": "كل من يشير إلى الحساب يستطيع الاستدعاء. وتبقى الحدود والفحص ساريين.",
        "en": "Anyone who mentions the account can summon. Caps and the screen still apply.",
    },
    "settings.xt.open_marker": {
        "ar": "وسم فتح السلسلة (اختياري)",
        "en": "Open-thread marker (optional)",
    },
    "settings.xt.open_marker_hint": {
        "ar": "بدونه لا يحصل على رد إلا الحسابات الموثوقة. ضع الوسم في إشارتك <em>أنت</em> إن أردت أن يحصل كل من يرد على ذلك المنشور على كاظمه أيضًا. يُطابَق الوسم كاملًا: <code>#Open</code> لا يطابق <code>#OpenAI</code>. اتركه فارغًا = أنت فقط.",
        "en": "Without this, only trusted handles get a reply. Put the hashtag in <em>your</em> mention if you want anyone who replies on that post to get Kazma too. Matched as a whole tag: <code>#Open</code> does not match <code>#OpenAI</code>. Leave empty = strictly you.",
    },
    "settings.xt.close_marker": {
        "ar": "وسم إغلاق السلسلة (اختياري)",
        "en": "Close-thread marker (optional)",
    },
    "settings.xt.close_marker_hint": {
        "ar": "أشر إلى كاظمه بهذا الوسم لإيقاف الغرباء في تلك السلسلة. يبقى بإمكانك الحديث. مثال: <code>@KazmaAI #Close</code>.",
        "en": "Mention Kazma with this tag to stop strangers on that thread. You can still talk. Example: <code>@KazmaAI #Close</code>.",
    },
    "settings.xt.trigger": {
        "ar": "عبارة التشغيل (اختيارية)",
        "en": "Trigger phrase (optional)",
    },
    "settings.xt.trigger_ph": {
        "ar": "ما رأيك",
        "en": "what do you think",
    },
    "settings.xt.trigger_hint": {
        "ar": "عند ضبطها يجب أن تحتويها الإشارة لتُعدّ استدعاءً.",
        "en": "When set, a mention must contain this to count as a summon.",
    },
    "settings.xt.emoji_tone": {
        "ar": "دع الرمز التعبيري يحدد النبرة",
        "en": "Let an emoji set the tone",
    },
    "settings.xt.emoji_hint": {
        "ar": "«ما رأيك يا كاظمه؟ 😂» تحصل على سخرية؛ والعبارة نفسها مع 🤬 تحصل على رد غاضب. النبرة فقط — لا يستطيع الرمز التعبيري المساس برأي الموضوع أو خطوطه الحمراء، ولا يضبطه إلا الحسابات الموثوقة.",
        "en": "“what do you think Kazma? 😂” gets a roast; the same line with 🤬 gets an angry one. Tone only — an emoji can never reach the subject’s view or its hard lines, and only trusted handles can set it.",
    },
    "settings.xt.stance": {
        "ar": "تحقّق أن المسودة تدافع عن رأيك",
        "en": "Check the draft argues your view",
    },
    "settings.xt.stance_hint": {
        "ar": "يتطلب النشر التلقائي فحوص السياق والموضوع والموقف والأدلة والسلامة وتقييمًا ثنائي اللغة بمراجعة بشرية. يجوز الاعتراف بالحقائق المثبتة مع الحفاظ على موقفك. أي فحص غير متاح يحيل المسودة للمراجعة.",
        "en": "Auto requires context, target, position, evidence and safety checks plus a human-reviewed bilingual release evaluation. Supported facts may be conceded while retaining your position. An unavailable check holds the draft for review.",
    },
    "settings.xt.stance_off_warning": {
        "ar": "عند إيقاف هذا الخيار، تُحجز المسودات للموافقة البشرية حتى لو كان الوضع تلقائيًا.",
        "en": "With this off, auto mode holds drafts for human approval.",
    },
    "settings.xt.unmatched": {
        "ar": "إن لم يطابق أي موضوع",
        "en": "If no subject matches",
    },
    "settings.xt.unmatched_skip": {
        "ar": "التزم الصمت (صارم)",
        "en": "stay silent (strict)",
    },
    "settings.xt.unmatched_voice": {
        "ar": "ردّ على أي حال، والرمز التعبيري يحدد النبرة",
        "en": "reply anyway, emoji sets the tone",
    },
    "settings.xt.unmatched_hint": {
        "ar": "الإشارة التي لا تطابق موضوعًا تُكتب كموقف موضوعي. الرمز التعبيري يحدد النبرة فقط ولا يختار جانبًا. تحرير المواضيع في <a href=\"/x?tab=conversations\">استوديو إكس</a>.",
        "en": "A mention that matches no subject is drafted as Objective. Emoji sets the tone only and does not choose a side. Edit subjects in <a href=\"/x?tab=conversations\">X Studio</a>.",
    },
    "settings.xt.use_kb": {
        "ar": "الملاحظات تُختار على بطاقة المعلومات",
        "en": "Notes are chosen on the Informative card",
    },
    "settings.xt.use_kb_hint": {
        "ar": "مع وضد والموضوعي لا يبحثون في الملاحظات. موضوع المعلومات يستخدم مكتبات تلك البطاقة فقط، حتى ثمانية مقتطفات. أدخل مكتبة في <a href=\"/knowledge\">المكتبة المعرفية</a> أولًا.",
        "en": "Support, Against, and Objective do not search notes. An Informative subject uses only the libraries chosen on that card, up to eight snippets. Ingest a library on <a href=\"/knowledge\">Knowledge</a> first.",
    },
    "settings.xt.library": {
        "ar": "المكتبة",
        "en": "Library",
    },
    "settings.xt.all_libraries": {
        "ar": "كل المكتبات التي تحوي مقاطع",
        "en": "All libraries with chunks",
    },
    "settings.xt.lib_chunks.zero": {
        "ar": "{name} (لا مقاطع)",
        "en": "{name} ({n} chunks)",
    },
    "settings.xt.lib_chunks.one": {
        "ar": "{name} (مقطع واحد)",
        "en": "{name} (1 chunk)",
    },
    "settings.xt.lib_chunks.two": {
        "ar": "{name} (مقطعان)",
        "en": "{name} ({n} chunks)",
    },
    "settings.xt.lib_chunks.few": {
        "ar": "{name} ({n} مقاطع)",
        "en": "{name} ({n} chunks)",
    },
    "settings.xt.lib_chunks.many": {
        "ar": "{name} ({n} مقطعًا)",
        "en": "{name} ({n} chunks)",
    },
    "settings.xt.lib_chunks.other": {
        "ar": "{name} ({n} مقطع)",
        "en": "{name} ({n} chunks)",
    },
    "settings.xt.no_libraries": {
        "ar": "لا مكتبات بعد. أضف واحدة في صفحة المكتبة المعرفية ثم أعد تحميل هذا التبويب.",
        "en": "No libraries yet. Add one on the Knowledge page, then reload this tab.",
    },
    "settings.xt.post_length": {
        "ar": "طول المنشورات",
        "en": "Post length",
    },
    "settings.xt.post_length_hint": {
        "ar": "طول المنشورات التي يصوغها استوديو إكس والمحادثة. للردود طولها الخاص (طول الرد أدناه). دائمًا ضمن حد إكس.",
        "en": "How long the posts X Studio and chat draft may be. Replies keep their own length (Reply length below). Always within X's limit.",
    },
    "settings.xt.references": {
        "ar": "مستندات مرجعية لصياغة المنشورات",
        "en": "Reference documents for post drafting",
    },
    "settings.xt.references_hint": {
        "ar": "مسار ملف نصي في كل سطر، حتى ثلاثة ملفات (نسبةً إلى مساحة العمل النشطة، أو مسار كامل). يقرأها زر الإنشاء في استوديو إكس كاملةً في كل مرة، فلا تذكر المسودات إلا ما تدعمه هذه الملفات وفكرتك، ويستشهد بها فحص الحقائق. اتركه فارغًا لتصوغ من فكرتك وحدها.",
        "en": "One text file path per line, up to three (relative to the active workspace, or a full path). X Studio's Generate reads them whole every time, so drafts state only what they and your brief support, and the fact check cites them. Leave it empty to draft from your brief alone.",
    },
    "settings.xt.max_day": {
        "ar": "أقصى ردود في اليوم",
        "en": "Max replies / day",
    },
    "settings.xt.max_account": {
        "ar": "أقصى ردود لكل حساب في اليوم",
        "en": "Max per account / day",
    },
    "settings.xt.cooldown": {
        "ar": "فترة تهدئة السلسلة (ث)",
        "en": "Thread cooldown (s)",
    },
    "settings.xt.min_followers": {
        "ar": "أدنى عدد متابعين",
        "en": "Min follower count",
    },
    "settings.xt.poll": {
        "ar": "فاصل الاستطلاع (ث)",
        "en": "Poll interval (s)",
    },
    "settings.xt.first_read_hint": {
        "ar": "في المرة الأولى تقرأ كاظمه ما يصل إلى 800 إشارة سابقة، وتُحسب من حصة القراءة في إكس. تلتزم بطلبات إيقاف الردود فيها، ولا تكتب مسودات إلا لإشارات آخر 24 ساعة.",
        "en": "The first time, Kazma reads up to 800 earlier mentions, which count against your X read quota. It respects requests to stop in them and drafts replies only to mentions from the last 24 hours.",
    },
    "settings.xt.floor_hint": {
        "ar": "حد المتابعين الأدنى يمنع الردود غير المطلوبة على الحسابات الصغيرة. استطلاع الإشارات يتطلب خطة X مدفوعة ويستهلك حصة القراءة الشهرية.",
        "en": "The follower floor stops unsolicited replies at small accounts. Polling mentions needs a paid X plan and spends monthly read quota.",
    },
    "settings.xt.subjects": {
        "ar": "المواضيع",
        "en": "Subjects",
    },
    "settings.xt.add_subject": {
        "ar": "+ إضافة موضوع",
        "en": "+ Add subject",
    },
    "settings.xt.export_policy": {"ar": "تصدير السياسة", "en": "Export policy"},
    "settings.xt.import_policy": {"ar": "استيراد للمراجعة", "en": "Import for review"},
    "settings.xt.policy_changes": {"ar": "التغييرات منذ آخر حفظ", "en": "Changes since last save"},
    "settings.xt.policy_unchanged": {"ar": "لا تغييرات على السياسة.", "en": "No policy changes."},
    "settings.xt.policy_before": {"ar": "قبل", "en": "Before"},
    "settings.xt.policy_after": {"ar": "بعد", "en": "After"},
    "settings.xt.policy_apply": {"ar": "حفظ السياسة المراجعة بوضع المسودات", "en": "Save reviewed policy in draft mode"},
    "settings.xt.policy_owner": {"ar": "صاحب السياسة", "en": "Policy owner"},
    "settings.xt.change_reason": {"ar": "سبب التغيير", "en": "Reason for this revision"},
    "settings.xt.allowed_moods": {"ar": "النبرات المسموحة", "en": "Allowed tones"},
    "settings.xt.allowed_moods_hint": {"ar": "اختر النبرات المسموحة؛ تركها فارغة يسمح بكل النبرات المدرجة.", "en": "Select permitted tones; an empty selection permits all listed tones."},
    "settings.xt.counterexamples": {"ar": "أمثلة مضادة — مثال في كل سطر", "en": "Counterexamples — one per line"},
    "settings.xt.policy_staged": {
        "ar": "السياسة المستوردة قيد المراجعة. راجع التغييرات قبل الحفظ؛ إذن النشر التلقائي معطّل.",
        "en": "Imported policy is staged. Review changes before saving; automatic permission is disabled.",
    },
    "settings.xt.no_subjects": {
        "ar": "لا مواضيع — لا بأس. تبقى كاظمه ترد؛ ورمز الاستدعاء يحدد النبرة. أضف موضوعًا حين تريدها أن تدافع عن رأي كتبته، أو أعطِ موضوعًا الكلمة المفتاحية <code>*</code> لتكتب الصوت بنفسك.",
        "en": "No subjects — that is fine. Kazma still replies; the summon emoji picks the tone. Add a subject when you want it to argue a view you wrote, or give one the keyword <code>*</code> to write the voice yourself.",
    },
    "settings.xt.unnamed": {
        "ar": "(بلا اسم)",
        "en": "(unnamed)",
    },
    "settings.xt.id": {
        "ar": "المعرّف",
        "en": "Id",
    },
    "settings.xt.topic_ph": {
        "ar": "الموضوع",
        "en": "topic",
    },
    "settings.xt.side": {
        "ar": "الموقف ضمن النطاق — النبرة لا تغيره",
        "en": "Scoped Position — Tone Cannot Change It",
    },
    "settings.xt.side_against": {
        "ar": "معارضة — نقد مدعوم بالأدلة",
        "en": "Oppose — Evidence-Based Criticism",
    },
    "settings.xt.side_support": {
        "ar": "تأييد — دفاع مدعوم بالأدلة",
        "en": "Support — Evidence-Based Defense",
    },
    "settings.xt.side_legacy": {
        "ar": "(قديم: استخدم نص الرأي)",
        "en": "(legacy: use the view text)",
    },
    "settings.xt.side_value_against": {
        "ar": "ضد",
        "en": "against",
    },
    "settings.xt.side_value_support": {
        "ar": "مع",
        "en": "support",
    },
    "settings.xt.fallback_mood": {
        "ar": "المزاج الاحتياطي (إن خلا الاستدعاء من رمز تعبيري)",
        "en": "Fallback mood (if the summon has no emoji)",
    },
    "settings.xt.keywords": {
        "ar": "الكلمات المفتاحية",
        "en": "Keywords",
    },
    "settings.xt.keywords_ph": {
        "ar": "اسم، اسم بديل، كلمة مفتاحية  —  أو * وحدها",
        "en": "name, alias, keyword  —  or just *",
    },
    "settings.xt.keywords_hint": {
        "ar": "تُطابَق كلمات كاملة، فلا تنطلق «var» على «variable». استخدم <code>*</code> وحدها للرد على <strong>كل</strong> منشور — ثم يحدد رمز الاستدعاء النبرة. تُجرَّب المواضيع المحددة أولًا، فلا يضعفها الموضوع العام.",
        "en": "Matched as whole words, so \"var\" will not fire on \"variable\". Use <code>*</code> on its own to answer <strong>every</strong> post — the summon emoji then picks the tone. Specific subjects are still tried first, so a catch-all never blunts them.",
    },
    "settings.xt.extra": {
        "ar": "إضافة اختيارية (من / لماذا — الجانب نفسه)",
        "en": "Optional extra (who / why — still the same side)",
    },
    "settings.xt.extra_ph": {
        "ar": "اختياري: من أو ما الذي ينطبق عليه هذا الجانب",
        "en": "optional: who or what this side applies to",
    },
    "settings.xt.extra_hint": {
        "ar": "ضد + 😂 = سخرية من ذلك الموضوع. مع + 🤬 = غضب <em>لأجله</em> (غضب على منتقديه، لا على الموضوع أبدًا).",
        "en": "Against + 😂 = roast that subject. Support + 🤬 = angry <em>for</em> it (anger at its critics, never at the subject).",
    },
    "settings.xt.register": {
        "ar": "اللهجة (اختيارية)",
        "en": "Register (optional)",
    },
    "settings.xt.register_ph": {
        "ar": "خليجية",
        "en": "gulf arabic",
    },
    "settings.xt.hard_lines": {
        "ar": "الخطوط الحمراء — واحد في كل سطر",
        "en": "Hard lines — one per line",
    },
    "settings.xt.hard_lines_ph": {
        "ar": "لا تمدح الطرف الآخر أبدًا",
        "en": "never praise the other side",
    },
    "settings.xt.hard_lines_hint": {
        "ar": "أشياء يجب ألا يقولها أبدًا، إضافةً إلى القواعد العامة (لا إهانات ولا تهديدات).",
        "en": "Things it must never say, on top of the universal rules (no slurs, no threats).",
    },
    "settings.xt.examples": {
        "ar": "أمثلة — واحد في كل سطر",
        "en": "Examples — one per line",
    },
    "settings.xt.examples_ph": {
        "ar": "ردّ كتبته فعلًا.",
        "en": "A reply you actually wrote.",
    },
    "settings.xt.examples_hint": {
        "ar": "أنفع من الرأي في ضبط الصوت. اثنان أو ثلاثة تكفي.",
        "en": "Worth more than the view for voice. Two or three is enough.",
    },
    "settings.xt.save": {
        "ar": "حفظ الرد التلقائي",
        "en": "Save auto-reply",
    },
    "settings.xt.recent": {
        "ar": "الاستدعاءات الأخيرة",
        "en": "Recent summons",
    },
    "settings.xt.try_it": {
        "ar": "جرّبه",
        "en": "Try it",
    },
    "settings.xt.try_hint": {
        "ar": "يصوغ ردًا على منشور تلصقه. لا يُنشر شيء ولا يُسجَّل. اختر نبرة أدناه لترى أثر الرمز التعبيري.",
        "en": "Drafts against a pasted post. Nothing is published or recorded. Pick a tone below to see how the emoji would land.",
    },
    "settings.xt.try_open": {
        "ar": "يستخدم بطاقة الموضوع المفتوحة، بما فيها التعديلات غير المحفوظة.",
        "en": "Uses the subject card you have open, including edits you have not saved.",
    },
    "settings.xt.try_voice_only": {
        "ar": "لا موضوع مفتوح — الصياغة بوضع الصوت فقط (منتقي الرمز/النبرة).",
        "en": "No subject open — this drafts in voice-only mode (emoji/tone picker).",
    },
    "settings.xt.post_text": {
        "ar": "نص المنشور",
        "en": "Post text",
    },
    "settings.xt.post_ph": {
        "ar": "الصق المنشور الذي سترد عليه.",
        "en": "Paste the post you would be replying to.",
    },
    "settings.xt.their_handle": {
        "ar": "حسابه (اختياري)",
        "en": "Their handle (optional)",
    },
    "settings.xt.tone": {
        "ar": "النبرة (اختيارية)",
        "en": "Tone (optional)",
    },
    "settings.xt.tone_default": {
        "ar": "نبرة الموضوع نفسه",
        "en": "the subject's own",
    },
    "settings.xt.force_subject": {
        "ar": "فرض موضوع (اختياري)",
        "en": "Force a subject (optional)",
    },
    "settings.xt.auto_detect": {
        "ar": "اكتشاف تلقائي",
        "en": "auto-detect",
    },
    "settings.xt.drafting": {
        "ar": "جارٍ الصياغة…",
        "en": "Drafting…",
    },
    "settings.xt.draft_reply": {
        "ar": "صُغ ردًا",
        "en": "Draft a reply",
    },
    "settings.xt.subject_label": {
        "ar": "الموضوع:",
        "en": "subject:",
    },
    "settings.xt.kb_hits.zero": {
        "ar": "المكتبة: لا مقتطفات",
        "en": "KB: {n} snippets",
    },
    "settings.xt.kb_hits.one": {
        "ar": "المكتبة: مقتطف واحد",
        "en": "KB: 1 snippet",
    },
    "settings.xt.kb_hits.two": {
        "ar": "المكتبة: مقتطفان",
        "en": "KB: {n} snippets",
    },
    "settings.xt.kb_hits.few": {
        "ar": "المكتبة: {n} مقتطفات",
        "en": "KB: {n} snippets",
    },
    "settings.xt.kb_hits.many": {
        "ar": "المكتبة: {n} مقتطفًا",
        "en": "KB: {n} snippets",
    },
    "settings.xt.kb_hits.other": {
        "ar": "المكتبة: {n} مقتطف",
        "en": "KB: {n} snippets",
    },
    "settings.xt.kb_from": {
        "ar": "من {libs}",
        "en": "from {libs}",
    },
    "settings.xt.kb_none": {
        "ar": "· المكتبة مفعّلة، ولم يطابق أي مقتطف",
        "en": "· KB on, no snippets matched",
    },
    "settings.xt.full_guide": {
        "ar": "الدليل الكامل:",
        "en": "Full guide:",
    },
    "settings.xt.guide_link": {
        "ar": "الرد التلقائي على X",
        "en": "X auto-reply",
    },
    "settings.xt.mood_roast": {
        "ar": "سخرية",
        "en": "roast",
    },
    "settings.xt.mood_angry": {
        "ar": "غضب",
        "en": "angry",
    },
    "settings.xt.mood_dry": {
        "ar": "جاف",
        "en": "dry",
    },
    "settings.xt.mood_supportive": {
        "ar": "داعم",
        "en": "supportive",
    },
    "settings.xt.mood_neutral": {
        "ar": "محايد",
        "en": "neutral",
    },
    "settings.xt.mood_playful": {
        "ar": "مرح",
        "en": "playful",
    },
    "settings.xt.mood_serious": {
        "ar": "جاد",
        "en": "serious",
    },
    "settings.xt.mood_sarcastic": {
        "ar": "تهكّمي",
        "en": "sarcastic",
    },
    "settings.category_swarm": {
        "ar": "السرب",
        "en": "swarm",
    },
    "settings.category_browser": {
        "ar": "المتصفح",
        "en": "browser",
    },
    "settings.category_knowledge": {
        "ar": "المعرفة",
        "en": "knowledge",
    },
    "settings.category_research": {
        "ar": "البحث",
        "en": "research",
    },
    "settings.category_mcp": {
        "ar": "MCP",
        "en": "MCP",
    },
    "settings.category_skills": {
        "ar": "المهارات",
        "en": "skills",
    },
    "settings.category_calendar": {
        "ar": "التقويم",
        "en": "calendar",
    },
    "settings.category_document": {
        "ar": "المستندات",
        "en": "document",
    },
    "settings.category_email": {
        "ar": "البريد",
        "en": "email",
    },
    "settings.category_security": {
        "ar": "الأمان",
        "en": "security",
    },
    "settings.category_social": {
        "ar": "التواصل الاجتماعي",
        "en": "social",
    },
    "settings.xt.mood_deadpan": {
        "ar": "جامد",
        "en": "deadpan",
    },
    "settings.int.gcal_connected": {
        "ar": "تم ربط Google Calendar",
        "en": "Google Calendar connected",
    },
    "settings.int.as_account": {
        "ar": " بالحساب {email}",
        "en": " as {email}",
    },
    "settings.int.protocol_failed": {
        "ar": "فشل {protocol} في {provider}: {error}",
        "en": "{provider} {protocol} failed: {error}",
    },
    "settings.xapi.title": {
        "ar": "واجهة X كاملة",
        "en": "The whole X API",
    },
    "settings.xapi.intro": {
        "ar": "إلى جانب النشر، تستطيع كاظمه القراءة والتنفيذ عبر كل عمليات واجهة X الرسمية: الإعجابات والمتابعة والقوائم والإشارات المرجعية والرسائل الخاصة والمساحات وغيرها. كل إجراء على X يسألك أولاً ببطاقة تسمّيه. بعض العمليات تحتاج رمز Bearer الخاص بالتطبيق أو تسجيل الدخول بحساب X بدل المفاتيح الأربعة أعلاه.",
        "en": "Besides posting, Kazma can read and act through every operation of X's own API: likes, follows, lists, bookmarks, direct messages, Spaces and more. Every action on X asks you first, on a card that names it. Some operations take the app's Bearer token or Sign in with X instead of the four keys above.",
    },
    "settings.xapi.callable": {
        "ar": "عمليات واجهة X التي تستطيع كاظمه استدعاءها الآن:",
        "en": "X API operations Kazma can call now:",
    },
    "settings.xapi.auth_user": {
        "ar": "مفاتيح X \u200f(OAuth 1.0a)",
        "en": "X keys (OAuth 1.0a)",
    },
    "settings.xapi.auth_oauth2": {
        "ar": "تسجيل الدخول بحساب X \u200f(OAuth 2.0)",
        "en": "Sign in with X (OAuth 2.0)",
    },
    "settings.xapi.auth_app": {
        "ar": "رمز Bearer للتطبيق",
        "en": "App Bearer token",
    },
    "settings.xapi.have": {
        "ar": "مضبوط",
        "en": "set",
    },
    "settings.xapi.missing": {
        "ar": "غير مضبوط",
        "en": "not set",
    },
    "settings.xapi.bearer_label": {
        "ar": "رمز Bearer للتطبيق",
        "en": "App Bearer token",
    },
    "settings.xapi.bearer_hint": {
        "ar": "من لوحة مطوّري X: تطبيقك، ثم Keys and tokens، ثم Bearer token. يقرأ ما يراه الجميع (أعداد المنشورات والمساحات والرائج والاستخدام) وبثوث X.",
        "en": "From the X developer console: your app, Keys and tokens, Bearer token. It reads what anyone can see (post counts, Spaces, trends, usage) and X's streams.",
    },
    "settings.xapi.bearer_env": {
        "ar": "المتغير X_BEARER_TOKEN مضبوط في البيئة، وله الأولوية على هذا الحقل.",
        "en": "X_BEARER_TOKEN is set in the environment; it wins over this field.",
    },
    "settings.xapi.save": {
        "ar": "حفظ",
        "en": "Save",
    },
    "settings.xapi.saved": {
        "ar": "تم الحفظ.",
        "en": "Saved.",
    },
    "settings.xapi.save_failed": {
        "ar": "تعذّر الحفظ: {error}",
        "en": "Could not save: {error}",
    },
    "settings.xapi.remove": {
        "ar": "إزالة",
        "en": "Remove",
    },
    "settings.xapi.remove_bearer": {
        "ar": "إزالة رمز Bearer",
        "en": "Remove the Bearer token",
    },
    "settings.xapi.client_id": {
        "ar": "معرّف عميل OAuth 2.0",
        "en": "OAuth 2.0 client ID",
    },
    "settings.xapi.client_secret": {
        "ar": "سرّ عميل OAuth 2.0",
        "en": "OAuth 2.0 client secret",
    },
    "settings.xapi.client_hint": {
        "ar": "من لوحة مطوّري X: تطبيقك، ثم User authentication settings (فعّل OAuth 2.0 واختر Web App)، ثم Keys and tokens. السرّ للعميل السرّي فقط.",
        "en": "From the X developer console: your app, User authentication settings (OAuth 2.0 on, type Web App), then Keys and tokens. The secret is only for a confidential client.",
    },
    "settings.xapi.callback": {
        "ar": "عنوان الرجوع الذي تسجّله في تطبيق X:",
        "en": "Callback URI to register in your X app:",
    },
    "settings.xapi.every_scope": {
        "ar": "اطلب كل الأذونات التي يذكرها X (الأحدث منها قد يحتاج موافقة X على تطبيقك)",
        "en": "Ask for every permission X lists (the newer ones can need your app approved by X)",
    },
    "settings.xapi.save_client": {
        "ar": "حفظ العميل",
        "en": "Save client",
    },
    "settings.xapi.sign_in": {
        "ar": "تسجيل الدخول بحساب X",
        "en": "Sign in with X",
    },
    "settings.xapi.sign_out": {
        "ar": "تسجيل الخروج من X",
        "en": "Sign out of X",
    },
    "settings.xapi.signed_out": {
        "ar": "تم تسجيل الخروج من X \u200f(OAuth 2.0).",
        "en": "Signed out of X (OAuth 2.0).",
    },
    "settings.xapi.remove_client": {
        "ar": "إزالة عميل OAuth 2.0",
        "en": "Remove the OAuth 2.0 client",
    },
    "settings.xapi.remove_client_confirm": {
        "ar": "إزالة معرّف العميل وسرّه وتسجيل الخروج من X \u200f(OAuth 2.0)؟",
        "en": "Remove the client ID and secret, and sign out of X (OAuth 2.0)?",
    },
    "settings.xapi.signed_in_as": {
        "ar": "مسجّل الدخول بحساب X باسم",
        "en": "Signed in with X as",
    },
    "settings.xapi.not_signed_in": {
        "ar": "لم يُسجَّل الدخول بحساب X.",
        "en": "Not signed in with X.",
    },
    "settings.xapi.scopes": {
        "ar": "الأذونات الممنوحة:",
        "en": "Permissions granted:",
    },
    "settings.xapi.signed_in": {
        "ar": "تم تسجيل الدخول بحساب X{who}.",
        "en": "Signed in with X{who}.",
    },
    "settings.xapi.sign_in_failed": {
        "ar": "فشل تسجيل الدخول بحساب X: {error}",
        "en": "Sign in with X failed: {error}",
    },
    "settings.xapi.err.access_denied": {
        "ar": "رفضتَ الإذن على X",
        "en": "you declined on X",
    },
    "settings.xapi.err.invalid_scope": {
        "ar": "رفض X إذناً لا يملكه تطبيقك؛ سجّل الدخول دون طلب كل الأذونات",
        "en": "X refused a permission your app does not have; sign in without every permission",
    },
    "settings.xapi.err.invalid_request": {
        "ar": "رفض X الطلب؛ تحقّق من معرّف العميل وعنوان الرجوع في تطبيق X",
        "en": "X refused the request; check the client ID and the callback URI in your X app",
    },
    "settings.xapi.err.no_client": {
        "ar": "احفظ معرّف عميل OAuth 2.0 أولاً",
        "en": "save the OAuth 2.0 client ID first",
    },
    "settings.xapi.err.no_secret": {
        "ar": "المتغير KAZMA_SECRET غير مضبوط",
        "en": "KAZMA_SECRET is not set",
    },
    "settings.xapi.err.refused": {
        "ar": "رفض X تسجيل الدخول؛ تحقّق من معرّف العميل وسرّه وعنوان الرجوع",
        "en": "X refused the sign-in; check the client ID, its secret and the callback URI",
    },
    "settings.xapi.err.unreachable": {
        "ar": "تعذّر الوصول إلى X",
        "en": "X could not be reached",
    },
    "settings.xapi.err.missing_code": {
        "ar": "لم يُرجع X أي رد",
        "en": "X sent no answer back",
    },
    "settings.int.x_api_ok": {
        "ar": "تم التحقق من حساب X{who}. تحقق من إذن الكتابة في لوحة مطوّري X.",
        "en": "X account verified{who}. Confirm Write permission in the X developer console.",
    },
    "settings.int.server_name_is_required": {
        "ar": "اسم الخادم مطلوب",
        "en": "Server name is required",
    },
    "settings.int.mcp_server_added": {
        "ar": "أُضيف خادم MCP",
        "en": "MCP server added",
    },
    "settings.int.failed_to_add_server": {
        "ar": "فشلت إضافة الخادم: ",
        "en": "Failed to add server: ",
    },
    "settings.int.remove_mcp_server": {
        "ar": "إزالة خادم MCP",
        "en": "Remove MCP server",
    },
    "settings.int.remove": {
        "ar": "إزالة",
        "en": "Remove",
    },
    "settings.int.server_removed": {
        "ar": "أُزيل الخادم",
        "en": "Server removed",
    },
    "settings.int.delete_failed_http": {
        "ar": "فشل الحذف (HTTP {status})",
        "en": "Delete failed (HTTP {status})",
    },
    "settings.int.delete_failed": {
        "ar": "فشل الحذف: ",
        "en": "Delete failed: ",
    },
    "settings.int.toggle_failed": {
        "ar": "فشل التبديل: ",
        "en": "Toggle failed: ",
    },
    "settings.int.uninstall_skill": {
        "ar": "إلغاء تثبيت المهارة",
        "en": "Uninstall skill",
    },
    "settings.int.uninstall": {
        "ar": "إلغاء التثبيت",
        "en": "Uninstall",
    },
    "settings.int.skill_uninstalled": {
        "ar": "أُلغي تثبيت المهارة",
        "en": "Skill uninstalled",
    },
    "settings.int.uninstall_failed": {
        "ar": "فشل إلغاء التثبيت: ",
        "en": "Uninstall failed: ",
    },
    "settings.int.voice_settings_saved": {
        "ar": "حُفظت إعدادات الصوت",
        "en": "Voice settings saved",
    },
    "settings.int.failed_to_save_voice_settings": {
        "ar": "فشل حفظ إعدادات الصوت: ",
        "en": "Failed to save voice settings: ",
    },
    "settings.int.oauth_failed": {
        "ar": "فشل OAuth: ",
        "en": "OAuth failed: ",
    },
    "settings.int.calendar_oauth_failed": {
        "ar": "فشل OAuth للتقويم: ",
        "en": "Calendar OAuth failed: ",
    },
    "settings.int.google_oauth_client_saved": {
        "ar": "حُفظ عميل Google OAuth",
        "en": "Google OAuth client saved",
    },
    "settings.int.save_failed": {
        "ar": "فشل الحفظ: ",
        "en": "Save failed: ",
    },
    "settings.int.could_not_start_google_oauth": {
        "ar": "تعذّر بدء Google OAuth (هل حُفظ معرّف العميل والسر؟)",
        "en": "Could not start Google OAuth (is Client ID/secret saved?)",
    },
    "settings.int.gmail_oauth_failed": {
        "ar": "فشل OAuth لـ Gmail: ",
        "en": "Gmail OAuth failed: ",
    },
    "settings.int.could_not_start_microsoft_oauth": {
        "ar": "تعذّر بدء Microsoft OAuth",
        "en": "Could not start Microsoft OAuth",
    },
    "settings.int.microsoft_oauth_failed": {
        "ar": "فشل OAuth لـ Microsoft: ",
        "en": "Microsoft OAuth failed: ",
    },
    "settings.int.gmail_connected": {
        "ar": "تم ربط Gmail",
        "en": "Gmail connected",
    },
    "settings.int.gmail_protocol_connected": {
        "ar": "تم ربط Gmail عبر {protocol}",
        "en": "Gmail {protocol} connected",
    },
    "settings.int.microsoft_protocol_connected": {
        "ar": "تم ربط Microsoft عبر {protocol}",
        "en": "Microsoft {protocol} connected",
    },
    "settings.int.gmail_connect_failed": {
        "ar": "فشل ربط Gmail: ",
        "en": "Gmail connect failed: ",
    },
    "settings.int.could_not_start_google_calendar": {
        "ar": "تعذّر بدء OAuth لـ Google Calendar",
        "en": "Could not start Google Calendar OAuth",
    },
    "settings.int.failed": {
        "ar": "فشل",
        "en": "Failed",
    },
    "settings.int.google_calendar_disconnected": {
        "ar": "فُصل Google Calendar",
        "en": "Google Calendar disconnected",
    },
    "settings.int.disconnect_failed": {
        "ar": "فشل الفصل: ",
        "en": "Disconnect failed: ",
    },
    "settings.int.gmail_disconnected": {
        "ar": "فُصل Gmail",
        "en": "Gmail disconnected",
    },
    "settings.int.microsoft_app_saved": {
        "ar": "حُفظ تطبيق Microsoft",
        "en": "Microsoft app saved",
    },
    "settings.int.microsoft_connect_failed": {
        "ar": "فشل ربط Microsoft: ",
        "en": "Microsoft connect failed: ",
    },
    "settings.int.microsoft_connected": {
        "ar": "تم ربط Microsoft",
        "en": "Microsoft connected",
    },
    "settings.int.authorization_failed": {
        "ar": "فشل التفويض",
        "en": "Authorization failed",
    },
    "settings.int.microsoft_disconnected": {
        "ar": "فُصل Microsoft",
        "en": "Microsoft disconnected",
    },
    "settings.int.failed_to_load_x_status": {
        "ar": "فشل تحميل حالة X: ",
        "en": "Failed to load X status: ",
    },
    "settings.int.save_failed_2": {
        "ar": "فشل الحفظ",
        "en": "Save failed",
    },
    "settings.int.x_credentials_saved_vaulted_test": {
        "ar": "حُفظت بيانات اعتماد X (في الخزنة). اختبر الاتصال بعدها.",
        "en": "X credentials saved (vaulted). Test the connection next.",
    },
    "settings.int.x_test_failed": {
        "ar": "فشل اختبار X",
        "en": "X test failed",
    },
    "settings.int.x_test_failed_2": {
        "ar": "فشل اختبار X: ",
        "en": "X test failed: ",
    },
    "settings.int.disconnect_x": {
        "ar": "فصل X",
        "en": "Disconnect X",
    },
    "settings.int.remove_the_four_oauth_keys": {
        "ar": "إزالة مفاتيح OAuth الأربعة من الخزنة وتعطيل النشر؟",
        "en": "Remove the four OAuth keys from the vault and disable posting?",
    },
    "settings.int.disconnect": {
        "ar": "فصل",
        "en": "Disconnect",
    },
    "settings.int.disconnect_failed_2": {
        "ar": "فشل الفصل",
        "en": "Disconnect failed",
    },
    "settings.int.x_connector_disconnected": {
        "ar": "فُصل موصّل X.",
        "en": "X connector disconnected.",
    },
    "settings.int.failed_to_load_auto_reply": {
        "ar": "فشل تحميل إعدادات الرد التلقائي: ",
        "en": "Failed to load auto-reply settings: ",
    },
    "settings.int.auto_reply_saved_mentions_poller": {
        "ar": "حُفظ الرد التلقائي. متابِع الإشارات يعمل.",
        "en": "Auto-reply saved. Mentions poller is live.",
    },
    "settings.int.saved_restart_kazma_to_start": {
        "ar": "حُفظ. أعد تشغيل كاظمه لبدء متابِع الإشارات.",
        "en": "Saved. Restart Kazma to start the mentions poller.",
    },
    "settings.int.auto_reply_settings_saved": {
        "ar": "حُفظت إعدادات الرد التلقائي.",
        "en": "Auto-reply settings saved.",
    },
    "settings.int.paste_the_post_you_want": {
        "ar": "الصق المنشور الذي تريد الرد عليه.",
        "en": "Paste the post you want a reply to.",
    },
    "settings.int.preview_failed": {
        "ar": "فشلت المعاينة",
        "en": "Preview failed",
    },
    "settings.int.preview_failed_2": {
        "ar": "فشلت المعاينة: ",
        "en": "Preview failed: ",
    },
    "settings.int.remove_mcp_message": {
        "ar": "إزالة خادم MCP «{name}»؟ لا يمكن التراجع عن ذلك.",
        "en": "Remove MCP server \"{name}\"? This cannot be undone.",
    },
    # Settings -> MCP, Test: a count in each of its forms (kazmaCount).
    "settings.int.mcp_tools_found.zero": {
        "ar": "{name}: لم يُعثر على أدوات",
        "en": "{name}: 0 tools found",
    },
    "settings.int.mcp_tools_found.one": {
        "ar": "{name}: عُثر على أداة واحدة",
        "en": "{name}: 1 tool found",
    },
    "settings.int.mcp_tools_found.two": {
        "ar": "{name}: عُثر على أداتين",
        "en": "{name}: 2 tools found",
    },
    "settings.int.mcp_tools_found.few": {
        "ar": "{name}: عُثر على {n} أدوات",
        "en": "{name}: {n} tools found",
    },
    "settings.int.mcp_tools_found.many": {
        "ar": "{name}: عُثر على {n} أداة",
        "en": "{name}: {n} tools found",
    },
    "settings.int.mcp_tools_found.other": {
        "ar": "{name}: عُثر على {n} أداة",
        "en": "{name}: {n} tools found",
    },
    # Settings -> MCP, the switch: saved and applied to the running server.
    "settings.int.mcp_on_running": {
        "ar": "{name} مُفعَّل ويعمل الآن",
        "en": "{name} is on and running",
    },
    "settings.int.mcp_off_stopped": {
        "ar": "{name} مُعطَّل وأُوقف",
        "en": "{name} is off and stopped",
    },
    "settings.int.mcp_on_not_running": {
        "ar": "{name} مُفعَّل، لكنه لم يبدأ: {error}",
        "en": "{name} is on, but it did not start: {error}",
    },
    "settings.int.mcp_off_still_running": {
        "ar": "{name} مُعطَّل، لكنه ما زال يعمل: {error}",
        "en": "{name} is off, but it is still running: {error}",
    },
    "settings.int.test_failed": {
        "ar": "فشل الاختبار: {error}",
        "en": "Test failed: {error}",
    },
    "settings.int.uninstall_skill_message": {
        "ar": "إلغاء تثبيت المهارة «{name}»؟ لا يمكن التراجع عن ذلك.",
        "en": "Uninstall skill \"{name}\"? This cannot be undone.",
    },
    "settings.hub.default_set": {
        "ar": "صار الافتراضي لـ «{task}» هو {model}",
        "en": "Default for \"{task}\" set to {model}",
    },
    "settings.hub.delete_profile_message": {
        "ar": "حذف الملف الشخصي «{name}»؟ لا يمكن التراجع عن ذلك.",
        "en": "Delete profile \"{name}\"? This cannot be undone.",
    },
    "settings.hub.loaded_profile": {
        "ar": "حُمّل الملف الشخصي «{name}»",
        "en": "Loaded profile \"{name}\"",
    },
    "settings.hub.gateway_refreshed.zero": {
        "ar": "حُدّثت البوابة — لا محوّلات",
        "en": "Gateway refreshed — {n} adapters: {names}",
    },
    "settings.hub.gateway_refreshed.one": {
        "ar": "حُدّثت البوابة — محوّل واحد: {names}",
        "en": "Gateway refreshed — 1 adapter: {names}",
    },
    "settings.hub.gateway_refreshed.two": {
        "ar": "حُدّثت البوابة — محوّلان: {names}",
        "en": "Gateway refreshed — {n} adapters: {names}",
    },
    "settings.hub.gateway_refreshed.few": {
        "ar": "حُدّثت البوابة — {n} محوّلات: {names}",
        "en": "Gateway refreshed — {n} adapters: {names}",
    },
    "settings.hub.gateway_refreshed.many": {
        "ar": "حُدّثت البوابة — {n} محوّلًا: {names}",
        "en": "Gateway refreshed — {n} adapters: {names}",
    },
    "settings.hub.gateway_refreshed.other": {
        "ar": "حُدّثت البوابة — {n} محوّل: {names}",
        "en": "Gateway refreshed — {n} adapters: {names}",
    },
    "settings.hub.gateway_refreshed_none": {
        "ar": "حُدّثت البوابة — لا محوّلات تعمل",
        "en": "Gateway refreshed — no adapters are running",
    },
    "settings.hub.test_failed_error": {
        "ar": "فشل الاختبار: {error}",
        "en": "Test failed: {error}",
    },
    "settings.hub.delete_provider_message": {
        "ar": "حذف المزوّد «{name}»؟ لا يمكن التراجع عن ذلك.",
        "en": "Delete provider \"{name}\"? This cannot be undone.",
    },
    "settings.hub.model_not_in_list": {
        "ar": "{model} ليس في القائمة",
        "en": "{model} is not in the list",
    },
    # Toasts settings_hub.js wrote in English in every language (2026-10-01).
    "settings.hub.models_found": {
        "ar": "النماذج التي عُثر عليها: {n}",
        "en": "Models found: {n}",
    },
    "settings.hub.profile_saved": {
        "ar": "حُفظ الملف الشخصي «{name}»",
        "en": "Profile \"{name}\" saved",
    },
    "settings.hub.profile_deleted": {
        "ar": "حُذف الملف الشخصي «{name}»",
        "en": "Profile \"{name}\" deleted",
    },
    "settings.hub.model_removed": {
        "ar": "أُزيل {model}",
        "en": "Removed {model}",
    },
    "settings.hub.clear_models_message": {
        "ar": "مسح النماذج المكتشفة لـ «{name}»؟ ستُمسح أيضًا النماذج التي اخترتها لهذا المزوّد.",
        "en": "Clear discovered models for \"{name}\"? Your selected models for this provider will also be cleared.",
    },
    "settings.hub.delete_connector_message": {
        "ar": "حذف الموصّل «{name}»؟ لا يمكن التراجع عن ذلك.",
        "en": "Delete connector \"{name}\"? This cannot be undone.",
    },
    "settings.hub.connection_test_ok": {
        "ar": "نجح اختبار الاتصال",
        "en": "Connection test succeeded",
    },
    "settings.hub.enter_a_base_url_first": {
        "ar": "أدخل عنوان URL الأساسي أولًا",
        "en": "Enter a base URL first",
    },
    "settings.hub.no_models_returned_check_your": {
        "ar": "لم تُرجع أي نماذج. تحقّق من مفتاح API.",
        "en": "No models returned. Check your API key.",
    },
    "settings.hub.fetch_failed": {
        "ar": "فشل الجلب: ",
        "en": "Fetch failed: ",
    },
    "settings.hub.model_settings_saved": {
        "ar": "حُفظت إعدادات النموذج",
        "en": "Model settings saved",
    },
    "settings.hub.save_failed": {
        "ar": "فشل الحفظ",
        "en": "Save failed",
    },
    "settings.hub.enter_a_profile_name": {
        "ar": "أدخل اسمًا للملف الشخصي",
        "en": "Enter a profile name",
    },
    "settings.hub.failed_to_save_profile": {
        "ar": "فشل حفظ الملف الشخصي: ",
        "en": "Failed to save profile: ",
    },
    "settings.hub.delete_profile": {
        "ar": "حذف الملف الشخصي",
        "en": "Delete profile",
    },
    "settings.hub.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "settings.hub.failed_to_delete_profile": {
        "ar": "فشل حذف الملف الشخصي: ",
        "en": "Failed to delete profile: ",
    },
    "settings.hub.enter_a_prompt_and_select": {
        "ar": "اكتب طلبًا واختر النماذج",
        "en": "Enter a prompt and select models",
    },
    "settings.hub.comparison_failed": {
        "ar": "فشلت المقارنة: ",
        "en": "Comparison failed: ",
    },
    "settings.hub.gateway_refresh_failed": {
        "ar": "فشل تحديث البوابة: ",
        "en": "Gateway refresh failed: ",
    },
    "settings.hub.nothing_to_save_no_changes": {
        "ar": "لا شيء للحفظ — لا تغييرات.",
        "en": "Nothing to save — no changes.",
    },
    "settings.hub.saved": {
        "ar": "حُفظ.",
        "en": "Saved.",
    },
    "settings.hub.save_failed_2": {
        "ar": "فشل الحفظ: ",
        "en": "Save failed: ",
    },
    "settings.hub.test_failed": {
        "ar": "فشل الاختبار: ",
        "en": "Test failed: ",
    },
    "settings.hub.name_and_base_url_are": {
        "ar": "الاسم وعنوان URL الأساسي مطلوبان",
        "en": "Name and Base URL are required",
    },
    "settings.hub.provider_saved": {
        "ar": "حُفظ المزوّد",
        "en": "Provider saved",
    },
    "settings.hub.failed_to_save_provider": {
        "ar": "فشل حفظ المزوّد: ",
        "en": "Failed to save provider: ",
    },
    "settings.hub.delete_provider": {
        "ar": "حذف المزوّد",
        "en": "Delete provider",
    },
    "settings.hub.provider_removed": {
        "ar": "أُزيل المزوّد",
        "en": "Provider removed",
    },
    "settings.hub.failed_to_delete_provider": {
        "ar": "فشل حذف المزوّد: ",
        "en": "Failed to delete provider: ",
    },
    "settings.hub.toggle_failed": {
        "ar": "فشل التبديل: ",
        "en": "Toggle failed: ",
    },
    "settings.hub.enter_a_provider_name_and": {
        "ar": "أدخل اسم المزوّد وعنوان URL الأساسي أولًا",
        "en": "Enter a provider name and base URL first",
    },
    "settings.hub.connection_test_succeeded": {
        "ar": "نجح اختبار الاتصال",
        "en": "Connection test succeeded",
    },
    "settings.hub.discover_failed_reason": {
        "ar": "فشل الاكتشاف: {reason}.",
        "en": "Discovery failed: {reason}.",
    },
    "settings.hub.discover_cached_note": {
        "ar": "القائمة المعروضة من اكتشاف سابق.",
        "en": "The list shown is from an earlier discovery.",
    },
    "settings.hub.discovered_cached": {
        "ar": "من اكتشاف سابق",
        "en": "From an earlier discovery",
    },
    "settings.hub.discover_reason.http": {
        "ar": "ردّ المزوّد برمز HTTP {status}",
        "en": "the provider answered HTTP {status}",
    },
    "settings.hub.discover_reason.not_found": {
        "ar": "لم يُعثر على المزوّد",
        "en": "the provider was not found",
    },
    "settings.hub.discover_reason.no_base_url": {
        "ar": "ليس للمزوّد عنوان أساسي",
        "en": "the provider has no base URL",
    },
    "settings.hub.discover_reason.blocked_url": {
        "ar": "لا ترسل كاظمه طلبات إلى ذلك العنوان",
        "en": "Kazma does not send requests to that address",
    },
    "settings.hub.discover_reason.unreachable": {
        "ar": "تعذّر الوصول إلى المزوّد",
        "en": "the provider could not be reached",
    },
    "settings.hub.discover_reason.bad_answer": {
        "ar": "لم يكن ردّ المزوّد قائمة نماذج",
        "en": "the provider's answer was not a list of models",
    },
    "settings.hub.discover_failed": {
        "ar": "فشل الاكتشاف: ",
        "en": "Discover failed: ",
    },
    "settings.hub.failed_to_save_model_selection": {
        "ar": "فشل حفظ اختيار النماذج",
        "en": "Failed to save model selection",
    },
    "settings.hub.failed_to_remove_model": {
        "ar": "فشلت إزالة النموذج",
        "en": "Failed to remove model",
    },
    "settings.hub.failed_to_remove_model_2": {
        "ar": "فشلت إزالة النموذج: ",
        "en": "Failed to remove model: ",
    },
    "settings.hub.clear_discovered_models": {
        "ar": "مسح النماذج المكتشفة",
        "en": "Clear discovered models",
    },
    "settings.hub.clear": {
        "ar": "مسح",
        "en": "Clear",
    },
    "settings.hub.cleared_discovered_models": {
        "ar": "مُسحت النماذج المكتشفة",
        "en": "Cleared discovered models",
    },
    "settings.hub.failed_to_clear_models": {
        "ar": "فشل مسح النماذج",
        "en": "Failed to clear models",
    },
    "settings.hub.failed_to_clear_models_2": {
        "ar": "فشل مسح النماذج: ",
        "en": "Failed to clear models: ",
    },
    "settings.hub.connector_name_is_required": {
        "ar": "اسم الموصّل مطلوب",
        "en": "Connector name is required",
    },
    "settings.hub.connector_saved": {
        "ar": "حُفظ الموصّل",
        "en": "Connector saved",
    },
    "settings.hub.failed_to_save_connector": {
        "ar": "فشل حفظ الموصّل: ",
        "en": "Failed to save connector: ",
    },
    "settings.hub.delete_connector": {
        "ar": "حذف الموصّل",
        "en": "Delete connector",
    },
    "settings.hub.connector_removed": {
        "ar": "أُزيل الموصّل",
        "en": "Connector removed",
    },
    "settings.hub.failed_to_delete_connector": {
        "ar": "فشل حذف الموصّل: ",
        "en": "Failed to delete connector: ",
    },
    "settings.hub.select_a_connector_name_first": {
        "ar": "اختر اسم موصّل أولًا",
        "en": "Select a connector name first",
    },
    "settings.hub.profile_name_is_required": {
        "ar": "اسم الملف الشخصي مطلوب",
        "en": "Profile name is required",
    },
    "settings.agentjs.synced_neo4j.zero": {
        "ar": "لم يُزامَن أي معتقد إلى Neo4j",
        "en": "Synced {n} beliefs to Neo4j",
    },
    "settings.agentjs.synced_neo4j.one": {
        "ar": "زُومن معتقد واحد إلى Neo4j",
        "en": "Synced 1 belief to Neo4j",
    },
    "settings.agentjs.synced_neo4j.two": {
        "ar": "زُومن معتقدان إلى Neo4j",
        "en": "Synced {n} beliefs to Neo4j",
    },
    "settings.agentjs.synced_neo4j.few": {
        "ar": "زُومنت {n} معتقدات إلى Neo4j",
        "en": "Synced {n} beliefs to Neo4j",
    },
    "settings.agentjs.synced_neo4j.many": {
        "ar": "زُومن {n} معتقدًا إلى Neo4j",
        "en": "Synced {n} beliefs to Neo4j",
    },
    "settings.agentjs.synced_neo4j.other": {
        "ar": "زُومن {n} معتقد إلى Neo4j",
        "en": "Synced {n} beliefs to Neo4j",
    },
    "settings.agentjs.rebuild_started_status": {
        "ar": "بدأت إعادة البناء (راجع الحالة في صفحة المُضمِّن)",
        "en": "Rebuild started (see status on Embedder page)",
    },
    "settings.agentjs.status_failed": {
        "ar": "فشل",
        "en": "Failed",
    },
    "settings.agentjs.save_failed": {
        "ar": "فشل الحفظ: ",
        "en": "Save failed: ",
    },
    "settings.agentjs.non_stop_settings_saved_applies": {
        "ar": "حُفظت إعدادات التشغيل المتواصل — تُطبّق فورًا",
        "en": "Non-stop settings saved — applies live",
    },
    "settings.agentjs.save_failed_2": {
        "ar": "فشل الحفظ",
        "en": "Save failed",
    },
    "settings.agentjs.memory_one_memory_saved": {
        "ar": "حُفظ. تحفظ كاظمه ذاكرة واحدة من الدور التالي.",
        "en": "Saved. Kazma keeps one memory from the next turn.",
    },
    "settings.agentjs.memory_knowledge_settings_saved": {
        "ar": "حُفظت إعدادات الذاكرة / المعرفة",
        "en": "Memory / Knowledge settings saved",
    },
    "settings.agentjs.memory_backends_saved": {
        "ar": "حُفظت خلفيات الذاكرة",
        "en": "Memory backends saved",
    },
    "settings.agentjs.neo4j_connected": {
        "ar": "تم الاتصال بـ Neo4j",
        "en": "Neo4j connected",
    },
    "settings.agentjs.neo4j_test_failed": {
        "ar": "فشل اختبار Neo4j",
        "en": "Neo4j test failed",
    },
    "settings.agentjs.neo4j_sync_failed": {
        "ar": "فشلت المزامنة مع Neo4j",
        "en": "Neo4j sync failed",
    },
    "settings.agentjs.postgres_sync_failed": {
        "ar": "فشلت المزامنة مع Postgres",
        "en": "Postgres sync failed",
    },
    "settings.agentjs.memory_backends_reset_to_local": {
        "ar": "أُعيدت خلفيات الذاكرة إلى المحلية",
        "en": "Memory backends reset to local",
    },
    "settings.agentjs.reset_failed": {
        "ar": "فشلت إعادة الضبط",
        "en": "Reset failed",
    },
    "settings.agentjs.rebuild_embeddings": {
        "ar": "إعادة بناء التضمينات؟",
        "en": "Rebuild embeddings?",
    },
    "settings.agentjs.re_embed_episodes_beliefs_for": {
        "ar": "إعادة تضمين الحلقات والمعتقدات للنموذج الحالي. قد يستغرق دقائق.",
        "en": "Re-embed episodes/beliefs for the current model. May take minutes.",
    },
    "settings.agentjs.rebuild_failed": {
        "ar": "فشلت إعادة البناء",
        "en": "Rebuild failed",
    },
    "settings.agentjs.rebuild_started": {
        "ar": "بدأت إعادة البناء",
        "en": "Rebuild started",
    },
    "settings.agentjs.synced_rows_postgres.zero": {
        "ar": "لم يُزامَن أي صف إلى Postgres",
        "en": "Synced {n} rows to Postgres",
    },
    "settings.agentjs.synced_rows_postgres.one": {
        "ar": "زُومن صف واحد إلى Postgres",
        "en": "Synced 1 row to Postgres",
    },
    "settings.agentjs.synced_rows_postgres.two": {
        "ar": "زُومن صفّان إلى Postgres",
        "en": "Synced {n} rows to Postgres",
    },
    "settings.agentjs.synced_rows_postgres.few": {
        "ar": "زُومنت {n} صفوف إلى Postgres",
        "en": "Synced {n} rows to Postgres",
    },
    "settings.agentjs.synced_rows_postgres.many": {
        "ar": "زُومن {n} صفًّا إلى Postgres",
        "en": "Synced {n} rows to Postgres",
    },
    "settings.agentjs.synced_rows_postgres.other": {
        "ar": "زُومن {n} صف إلى Postgres",
        "en": "Synced {n} rows to Postgres",
    },
    "settings.agentjs.logging_settings_saved_restart_for": {
        "ar": "حُفظت إعدادات السجلات (أعد التشغيل لتطبيق تغييرات التدوير)",
        "en": "Logging settings saved (restart for rotation changes)",
    },
    "settings.agentjs.document_settings_saved": {
        "ar": "حُفظت إعدادات المستندات",
        "en": "Document settings saved",
    },
    "settings.agentjs.document_settings_save_failed": {
        "ar": "فشل حفظ إعدادات المستندات",
        "en": "Document settings save failed",
    },
    "settings.agentjs.model_is_required": {
        "ar": "النموذج مطلوب",
        "en": "Model is required",
    },
    "settings.agentjs.embedder_settings_saved_restart_the": {
        "ar": "حُفظت إعدادات المُضمِّن. أعد تشغيل الخادم لتطبيقها.",
        "en": "Embedder settings saved. Restart the server to apply.",
    },
    "settings.agentjs.all_memory_rows_not_in": {
        "ar": "ستُعاد ترميز كل صفوف الذاكرة غير الموجودة في فضاء المتجهات الحالي بالنموذج النشط. يعمل ذلك في الخلفية وقد يطول للمخازن الكبيرة. تُنشأ نسخة احتياطية تلقائيًا أولًا.",
        "en": "All memory rows not in the current vector space will be re-encoded with the active model. This runs in the background and can take a while for large stores. A backup is created automatically first.",
    },
    "settings.agentjs.rebuild_started_in_the_background": {
        "ar": "بدأت إعادة البناء في الخلفية.",
        "en": "Rebuild started in the background.",
    },
    "settings.agentjs.a_rebuild_is_already_running": {
        "ar": "إعادة بناء تعمل بالفعل.",
        "en": "A rebuild is already running.",
    },
    "settings.agentjs.failed_to_start_rebuild": {
        "ar": "تعذّر بدء إعادة البناء",
        "en": "Failed to start rebuild",
    },
    "settings.agentjs.rebuild_failed_to_start": {
        "ar": "تعذّر بدء إعادة البناء: ",
        "en": "Rebuild failed to start: ",
    },
    "settings.agentjs.embedding_rebuild_complete": {
        "ar": "اكتملت إعادة بناء التضمينات.",
        "en": "Embedding rebuild complete.",
    },
    "settings.agentjs.embedding_rebuild_failed": {
        "ar": "فشلت إعادة بناء التضمينات: ",
        "en": "Embedding rebuild failed: ",
    },
    "settings.agentjs.unknown_error": {
        "ar": "خطأ غير معروف",
        "en": "unknown error",
    },
    "settings.agentjs.notification_preference_saved": {
        "ar": "حُفظ تفضيل الإشعارات.",
        "en": "Notification preference saved.",
    },
    "settings.agentjs.snapshots_per_thread_must_be": {
        "ar": "يجب ألا تقل اللقطات لكل محادثة عن 1",
        "en": "Snapshots per thread must be at least 1",
    },
    "settings.agentjs.retention_days_must_be_at": {
        "ar": "يجب ألا تقل أيام الاحتفاظ عن 1",
        "en": "Retention days must be at least 1",
    },
    "settings.agentjs.time_travel_settings_saved_restart": {
        "ar": "حُفظت إعدادات السفر عبر الزمن. أعد تشغيل الخادم لتطبيقها.",
        "en": "Time travel settings saved. Restart the server to apply.",
    },
    "settings.ops.install_extra_message": {
        "ar": "تثبيت الحزمة الإضافية «{name}» في بيئة Python هذه؟ يعمل ذلك عبر uv/pip في الخلفية.",
        "en": "Install the \"{name}\" extra into this Python environment? This runs uv/pip in the background.",
    },
    "settings.ops.install_extra_native": {
        "ar": "تثبيت الحزمة الإضافية الاختيارية «{name}»؟",
        "en": "Install optional extra \"{name}\"?",
    },
    "settings.ops.delete_user_confirm": {
        "ar": "حذف المستخدم {name}؟",
        "en": "Delete user {name}?",
    },
    "settings.ops.install_failed_to_start": {
        "ar": "تعذّر بدء التثبيت",
        "en": "Install failed to start",
    },
    "settings.ops.installing_extra": {
        "ar": "جارٍ تثبيت «{name}» في الخلفية… حدّث هذا التبويب بعد دقيقة.",
        "en": "Installing \"{name}\" in the background… Refresh this tab in a minute.",
    },
    "settings.ops.network_error": {
        "ar": "خطأ في الشبكة",
        "en": "Network error",
    },
    "settings.ops.installed_extra": {
        "ar": "ثُبّتت «{name}». جارٍ إعادة تحميل قائمة الحزم…",
        "en": "Installed \"{name}\". Reloading package list…",
    },
    "settings.ops.install_failed": {
        "ar": "فشل التثبيت: {error}",
        "en": "Install failed: {error}",
    },
    "settings.ops.see_server_logs": {
        "ar": "راجع سجلات الخادم",
        "en": "see server logs",
    },
    "settings.ops.delete_backup_message": {
        "ar": "حذف النسخة الاحتياطية {date}؟ لا يمكن التراجع عن ذلك.",
        "en": "Delete backup {date}? This cannot be undone.",
    },
    "settings.drive_run_test": {
        "ar": "شغّل «اختبار» للتشخيص",
        "en": "run Test to diagnose",
    },
    "settings.ops.shortcut_not_saved": {
        "ar": "لم يُحفظ الاختصار: ",
        "en": "Shortcut not saved: ",
    },
    "settings.ops.reset_shortcuts": {
        "ar": "إعادة ضبط الاختصارات",
        "en": "Reset shortcuts",
    },
    "settings.ops.reset_all_shortcuts_to_defaults": {
        "ar": "إعادة كل الاختصارات إلى الافتراضي؟",
        "en": "Reset all shortcuts to defaults?",
    },
    "settings.ops.reset": {
        "ar": "إعادة ضبط",
        "en": "Reset",
    },
    "settings.ops.reset_failed": {
        "ar": "فشلت إعادة الضبط: ",
        "en": "Reset failed: ",
    },
    "settings.ops.revoke_token": {
        "ar": "إلغاء الرمز",
        "en": "Revoke token",
    },
    "settings.ops.revoke_this_token_this_cannot": {
        "ar": "إلغاء هذا الرمز؟ لا يمكن التراجع عن ذلك. ستحصل البرامج التي تستخدمه على 401.",
        "en": "Revoke this token? This cannot be undone. Scripts using it will get 401.",
    },
    "settings.ops.revoke": {
        "ar": "إلغاء",
        "en": "Revoke",
    },
    "settings.ops.copied_to_clipboard": {
        "ar": "نُسخ إلى الحافظة",
        "en": "Copied to clipboard",
    },
    "settings.ops.install_optional_dependency": {
        "ar": "تثبيت حزمة اختيارية",
        "en": "Install optional dependency",
    },
    "settings.ops.install": {
        "ar": "تثبيت",
        "en": "Install",
    },
    "settings.ops.delete_backup": {
        "ar": "حذف النسخة الاحتياطية",
        "en": "Delete backup",
    },
    "settings.ops.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "settings.core.no_restart_needed_config_already": {
        "ar": "لا حاجة لإعادة التشغيل — الإعدادات تطابق الخادم العامل.",
        "en": "No restart needed — config already matches the running server.",
    },
    "settings.core.restart_failed": {
        "ar": "فشلت إعادة التشغيل",
        "en": "Restart failed",
    },
    "settings.core.restarting_server_the_page_will": {
        "ar": "جارٍ إعادة تشغيل الخادم… ستُعاد تحميل الصفحة بعد قليل.",
        "en": "Restarting server… the page will reload shortly.",
    },
    "settings.core.server_did_not_come_back": {
        "ar": "لم يعد الخادم — تحقّق من الطرفية.",
        "en": "Server did not come back — check the terminal.",
    },
    "settings.core.restart_request_failed": {
        "ar": "فشل طلب إعادة التشغيل: ",
        "en": "Restart request failed: ",
    },
    "settings.token_created_once": {
        "ar": "أُنشئ الرمز — انسخه الآن (يظهر مرة واحدة)",
        "en": "Token created — copy now (shown once)",
    },
    "settings.copy_token": {
        "ar": "نسخ الرمز",
        "en": "Copy token",
    },
    "settings.copy_curl": {
        "ar": "نسخ مثال curl",
        "en": "Copy curl example",
    },
    "settings.token_prefix": {
        "ar": "البادئة",
        "en": "Prefix",
    },
    "settings.last_active": {
        "ar": "آخر نشاط",
        "en": "Last active",
    },
    "settings.stt_api_key": {
        "ar": "مفتاح API لتحويل الكلام إلى نص",
        "en": "STT API key",
    },
    "settings.keep_stored_key": {
        "ar": "اتركه فارغًا للإبقاء على المفتاح المحفوظ",
        "en": "Leave blank to keep the stored key",
    },
    "settings.keep_stored_secret": {
        "ar": "اتركه فارغًا للإبقاء على السر المحفوظ",
        "en": "Leave blank to keep the stored secret",
    },
    "settings.stored_in_vault_hint": {
        "ar": "يُحفظ مشفّرًا في الخزنة. يظهر هكذا <code>********</code> عند تعيينه — تفريغ الحقل لا يحذفه.",
        "en": "Stored encrypted in the vault. Shown as <code>********</code> when one is set — clearing the box does not delete it.",
    },
    "settings.voice_openai_stopped": {
        "ar": "أوقفت OpenAI نماذج تحويل النص إلى كلام في 6 يناير 2027 ولا تقدّم بديلًا تستطيع كاظمه استخدامه. تُقرأ الردود الآن بـ:",
        "en": "OpenAI stopped its text-to-speech models on 6 January 2027 and offers no replacement Kazma can use. Replies are read with:",
    },
    "settings.voice_auto_hint": {
        "ar": "يختار صوتًا لكل رد حسب نصه. أي خيار آخر هنا يثبّت صوتًا واحدًا لكل الردود، بكل اللغات.",
        "en": "Picks a voice per reply from the text. Anything else here pins one voice to every reply, in every language.",
    },
    "settings.english_voice": {
        "ar": "الصوت الإنجليزي",
        "en": "English voice",
    },
    "settings.arabic_voice": {
        "ar": "الصوت العربي",
        "en": "Arabic voice",
    },
    "settings.voice_default": {
        "ar": "الافتراضي ({voice})",
        "en": "Default ({voice})",
    },
    "settings.no_arabic_voices": {
        "ar": "لم يُبلغ هذا المزوّد عن أصوات عربية.",
        "en": "No Arabic voices reported by this provider.",
    },
    "settings.custom_voice_placeholder": {
        "ar": "أدخل معرّف صوت مخصص",
        "en": "Enter custom voice ID",
    },
    "settings.livekit_title": {
        "ar": "الصوت المباشر ثنائي الاتجاه (LiveKit)",
        "en": "Live duplex voice (LiveKit)",
    },
    "settings.livekit_hint": {
        "ar": "اختياري. مطلوب فقط للوضع المباشر الذي يمكن مقاطعته في أي وقت — التسجيل والقراءة بصوت عالٍ يعملان بدونه. يُستخدم رابط جديد في الصفحات التي تُفتح بعد حفظه: أعد تحميل الصفحات المفتوحة.",
        "en": "Optional. Only needed for the live, interrupt-anytime mode — recording and read-aloud work without it. A new address is used by pages opened after you save it: reload the pages you have open.",
    },
    "settings.livekit_url": {
        "ar": "رابط LiveKit",
        "en": "LiveKit URL",
    },
    "settings.livekit_api_key": {
        "ar": "مفتاح API لـ LiveKit",
        "en": "LiveKit API key",
    },
    "settings.livekit_api_secret": {
        "ar": "سر API لـ LiveKit",
        "en": "LiveKit API secret",
    },
    "settings.livekit_vault_hint": {
        "ar": "يُحفظ كلاهما مشفّرًا في الخزنة ويظهران هكذا <code>********</code> بعد التعيين.",
        "en": "Both are stored encrypted in the vault and shown as <code>********</code> once set.",
    },
    "settings.tts_voice_auto": {
        "ar": "تلقائي — بلغة الرسالة",
        "en": "Auto — match the message language",
    },
    "settings.agentjs.st_saving": {
        "ar": "جارٍ الحفظ…",
        "en": "Saving…",
    },
    "settings.agentjs.st_saved_next": {
        "ar": "حُفظ. التالي: اختبر Neo4j، ثم زامن المعتقدات ← Neo4j.",
        "en": "Saved. Next: Test Neo4j, then Sync beliefs → Neo4j.",
    },
    "settings.agentjs.st_save_failed": {
        "ar": "فشل الحفظ",
        "en": "Save failed",
    },
    "settings.agentjs.st_testing_neo4j": {
        "ar": "جارٍ اختبار Neo4j…",
        "en": "Testing Neo4j…",
    },
    "settings.agentjs.st_neo4j_connected": {
        "ar": "متصل · {ms}ms — {detail}",
        "en": "Connected · {ms}ms — {detail}",
    },
    "settings.agentjs.st_test_error": {
        "ar": "خطأ في الاختبار: {error}",
        "en": "Test error: {error}",
    },
    "settings.agentjs.st_syncing_neo4j": {
        "ar": "جارٍ مزامنة المعتقدات إلى Neo4j…",
        "en": "Syncing beliefs to Neo4j…",
    },
    "settings.agentjs.st_neo4j_more_follow": {
        "ar": "والباقي يُنسخ في دورات الصيانة التالية (كل 15 دقيقة).",
        "en": "The rest follow on the next maintenance passes (every 15 minutes).",
    },
    "settings.agentjs.st_synced_beliefs.zero": {
        "ar": "لم يُزامَن أي معتقد",
        "en": "Synced {n} beliefs",
    },
    "settings.agentjs.st_synced_beliefs.one": {
        "ar": "زُومن معتقد واحد",
        "en": "Synced 1 belief",
    },
    "settings.agentjs.st_synced_beliefs.two": {
        "ar": "زُومن معتقدان",
        "en": "Synced {n} beliefs",
    },
    "settings.agentjs.st_synced_beliefs.few": {
        "ar": "زُومنت {n} معتقدات",
        "en": "Synced {n} beliefs",
    },
    "settings.agentjs.st_synced_beliefs.many": {
        "ar": "زُومن {n} معتقدًا",
        "en": "Synced {n} beliefs",
    },
    "settings.agentjs.st_synced_beliefs.other": {
        "ar": "زُومن {n} معتقد",
        "en": "Synced {n} beliefs",
    },
    "settings.agentjs.st_sync_failed": {
        "ar": "فشلت المزامنة",
        "en": "Sync failed",
    },
    "settings.agentjs.st_sync_error": {
        "ar": "خطأ في المزامنة: {error}",
        "en": "Sync error: {error}",
    },
    "settings.agentjs.st_syncing_postgres": {
        "ar": "جارٍ مزامنة المعتقدات والحلقات إلى Postgres…",
        "en": "Syncing beliefs + episodes to Postgres…",
    },
    "settings.agentjs.st_synced_rows.zero": {
        "ar": "لم يُزامَن أي صف",
        "en": "Synced {n} rows",
    },
    "settings.agentjs.st_synced_rows.one": {
        "ar": "زُومن صف واحد",
        "en": "Synced 1 row",
    },
    "settings.agentjs.st_synced_rows.two": {
        "ar": "زُومن صفّان",
        "en": "Synced {n} rows",
    },
    "settings.agentjs.st_synced_rows.few": {
        "ar": "زُومنت {n} صفوف",
        "en": "Synced {n} rows",
    },
    "settings.agentjs.st_synced_rows.many": {
        "ar": "زُومن {n} صفًّا",
        "en": "Synced {n} rows",
    },
    "settings.agentjs.st_synced_rows.other": {
        "ar": "زُومن {n} صف",
        "en": "Synced {n} rows",
    },
    "settings.agentjs.st_testing_embedder": {
        "ar": "جارٍ اختبار المُضمِّن…",
        "en": "Testing embedder…",
    },
    "settings.agentjs.st_embed_ok": {
        "ar": "التضمين يعمل · {ms}ms · البُعد {dim}",
        "en": "Embed OK · {ms}ms · dim {dim}",
    },
    "settings.agentjs.st_embed_failed": {
        "ar": "فشل التضمين: {error}",
        "en": "Embed failed: {error}",
    },
    "settings.agentjs.st_embed_test_error": {
        "ar": "خطأ في اختبار التضمين",
        "en": "Embed test error",
    },
    "settings.agentjs.st_testing_vector": {
        "ar": "جارٍ اختبار خلفية المتجهات…",
        "en": "Testing vector backend…",
    },
    "settings.agentjs.st_vector_ok": {
        "ar": "المتجهات تعمل · {provider} · {ms}ms",
        "en": "Vector OK · {provider} · {ms}ms",
    },
    "settings.agentjs.st_vector_failed": {
        "ar": "فشلت المتجهات: {error}",
        "en": "Vector failed: {error}",
    },
    "settings.agentjs.st_vector_test_error": {
        "ar": "خطأ في اختبار المتجهات",
        "en": "Vector test error",
    },
    "settings.agentjs.st_reset_local": {
        "ar": "أُعيد الضبط إلى الافتراضيات المحلية",
        "en": "Reset to local defaults",
    },
    "settings.agentjs.st_unknown": {
        "ar": "غير معروف",
        "en": "unknown",
    },
    "settings.agentjs.st_saved": {
        "ar": "حُفظ",
        "en": "Saved",
    },
    "settings.ops.backup_starting": {
        "ar": "جارٍ البدء…",
        "en": "Starting…",
    },
    "settings.calendar_google": {
        "ar": "تقويم Google",
        "en": "Google Calendar",
    },
    "settings.calendar_outlook": {
        "ar": "تقويم Outlook",
        "en": "Outlook Calendar",
    },
    "settings.calendar_connect_outlook": {
        "ar": "ربط تقويم Outlook",
        "en": "Connect Outlook Calendar",
    },
    "settings.calendar_disconnect_google": {
        "ar": "فصل تقويم Google",
        "en": "Disconnect Google Calendar",
    },
    "settings.calendar_disconnect_outlook": {
        "ar": "فصل تقويم Outlook",
        "en": "Disconnect Outlook Calendar",
    },
    "settings.calendar_disconnect_outlook_confirm": {
        "ar": "فصل تقويم Outlook؟ تتوقف كاظمه عن قراءته وتعديله حتى تربطه من هنا مرة أخرى. يبقى بريد Microsoft مربوطًا.",
        "en": "Disconnect Outlook Calendar? Kazma stops reading and changing it until you connect it again here. Microsoft mail stays connected.",
    },
    "settings.email_account_signed_in": {
        "ar": "تم تسجيل الدخول",
        "en": "Signed in",
    },
    "settings.email_account_incomplete": {
        "ar": "تسجيل الدخول غير مكتمل",
        "en": "Sign-in incomplete",
    },
    "settings.int.outlook_calendar_connected": {
        "ar": "تم ربط تقويم Outlook",
        "en": "Outlook Calendar connected",
    },
    "settings.int.outlook_calendar_disconnected": {
        "ar": "فُصل تقويم Outlook",
        "en": "Outlook Calendar disconnected",
    },
    "settings.int.calendar_not_granted": {
        "ar": " — لم تُمنح صلاحية التقويم؛ استخدم زر ربط تقويم Google",
        "en": " — Calendar was not granted; use Connect Google Calendar",
    },
    "settings.calendar_outlook_code_fallback": {
        "ar": "ترفض Microsoft إعادة التوجيه؟ اربط برمز بدلًا من ذلك",
        "en": "Microsoft refuses the redirect? Connect with a code instead",
    },
    "settings.calendar_outlook_code_start": {
        "ar": "احصل على رمز لتقويم Outlook",
        "en": "Get a code for Outlook Calendar",
    },
    "settings.email_accounts_title": {
        "ar": "حسابات أخرى",
        "en": "Other accounts",
    },
    "settings.email_accounts_hint": {
        "ar": "صناديق بريد أخرى من Google أو Microsoft أو IMAP إلى جانب الحسابين الرئيسيين أعلاه. في المحادثة، اذكر اسم الحساب أو عنوانه («تحقق من بريد العمل»، «أرسل من you@example.com»)؛ وإن لم تذكر حسابًا تستخدم كاظمه الحساب الرئيسي. ويأتي تقويم حساب Google أو Microsoft مع تسجيل دخوله.",
        "en": "More Google, Microsoft or IMAP mailboxes beside the main ones above. In chat, name an account or its address (“check my work inbox”, “send from you@example.com”); with none named, Kazma uses the main account. A Google or Microsoft account's calendar comes with its sign-in.",
    },
    "settings.email_accounts_none": {
        "ar": "لا توجد حسابات أخرى بعد.",
        "en": "No other accounts yet.",
    },
    "settings.email_account_add_google": {
        "ar": "إضافة حساب Google",
        "en": "Add Google account",
    },
    "settings.email_account_add_microsoft": {
        "ar": "إضافة حساب Microsoft",
        "en": "Add Microsoft account",
    },
    "settings.email_account_add_password": {
        "ar": "إضافة بكلمة مرور",
        "en": "Add with a password",
    },
    "settings.email_account_code_fallback": {
        "ar": "ترفض Microsoft إعادة التوجيه؟ أضف حساب Microsoft برمز",
        "en": "Microsoft refuses the redirect? Add a Microsoft account with a code",
    },
    "settings.email_account_code_start": {
        "ar": "احصل على رمز لحساب Microsoft جديد",
        "en": "Get a code for a new Microsoft account",
    },
    "settings.email_account_reconnect": {
        "ar": "إعادة الربط",
        "en": "Reconnect",
    },
    "settings.email_account_remove": {
        "ar": "إزالة",
        "en": "Remove",
    },
    "settings.email_account_calendar": {
        "ar": "التقويم",
        "en": "Calendar",
    },
    "settings.email_account_env_hint": {
        "ar": "مضبوط في ‎.env، ويُغيَّر هناك.",
        "en": "Set in .env; change it there.",
    },
    "settings.email_account_app_password": {
        "ar": "كلمة مرور",
        "en": "Password",
    },
    "settings.email_account_name_title_google": {
        "ar": "إضافة حساب Google",
        "en": "Add a Google account",
    },
    "settings.email_account_name_title_microsoft": {
        "ar": "إضافة حساب Microsoft",
        "en": "Add a Microsoft account",
    },
    "settings.email_account_name_prompt": {
        "ar": "اسم قصير لهذا الحساب تستخدمه في المحادثة (مثل: work أو personal). بأحرف a–z وأرقام وشرطات.",
        "en": "A short name for this account, used in chat (for example: work, personal). Letters a–z, digits and hyphens.",
    },
    "settings.email_account_continue": {
        "ar": "متابعة إلى تسجيل الدخول",
        "en": "Continue to sign in",
    },
    "settings.email_account_remove_title": {
        "ar": "إزالة الحساب",
        "en": "Remove account",
    },
    "settings.email_account_remove_confirm": {
        "ar": "إزالة «{name}» ({address})؟ تنسى كاظمه تسجيل دخوله وتتوقف عن استخدامه، ولا يُمس صندوق البريد نفسه.",
        "en": "Remove “{name}” ({address})? Kazma forgets its sign-in and stops using it; the mailbox itself is not touched.",
    },
    "settings.email_account_form_name": {
        "ar": "الاسم المستخدم في المحادثة",
        "en": "Name used in chat",
    },
    "settings.email_account_form_type": {
        "ar": "المزوّد",
        "en": "Provider",
    },
    "settings.email_account_form_type_gmail": {
        "ar": "Gmail (كلمة مرور تطبيق)",
        "en": "Gmail (app password)",
    },
    "settings.email_account_form_type_microsoft": {
        "ar": "Microsoft (كلمة مرور)",
        "en": "Microsoft (password)",
    },
    "settings.email_account_form_type_imap": {
        "ar": "خادم بريد آخر (IMAP)",
        "en": "Other mail server (IMAP)",
    },
    "settings.email_account_form_type_pop": {
        "ar": "خادم بريد آخر (POP)",
        "en": "Other mail server (POP)",
    },
    "settings.email_account_form_address": {
        "ar": "عنوان البريد",
        "en": "Email address",
    },
    "settings.email_account_form_password": {
        "ar": "كلمة المرور (كلمة مرور تطبيق لـ Gmail)",
        "en": "Password (an app password for Gmail)",
    },
    "settings.email_account_form_host": {
        "ar": "خادم البريد (مضيف IMAP أو POP)",
        "en": "Mail server (IMAP or POP host)",
    },
    "settings.email_account_form_smtp_host": {
        "ar": "خادم الإرسال (مضيف SMTP)",
        "en": "Sending server (SMTP host)",
    },
    "settings.email_account_form_hint": {
        "ar": "تجرّب كاظمه تسجيل الدخول قبل حفظ الحساب. وليس لحساب كلمة المرور تقويم.",
        "en": "Kazma tries the login before keeping the account. A password account has no calendar.",
    },
    "settings.email_account_form_submit": {
        "ar": "إضافة الحساب",
        "en": "Add account",
    },
    "settings.int.email_account_connected": {
        "ar": "تم ربط الحساب «{name}»",
        "en": "Account “{name}” connected",
    },
    "settings.int.email_account_added": {
        "ar": "أُضيف الحساب «{name}»",
        "en": "Account “{name}” added",
    },
    "settings.int.email_account_removed": {
        "ar": "أُزيل الحساب «{name}»",
        "en": "Account “{name}” removed",
    },
    "settings.int.email_account_failed": {
        "ar": "تعذّرت إضافة الحساب: {error}",
        "en": "Could not add the account: {error}",
    },
    "settings.int.email_account_bad_name": {
        "ar": "سمِّ الحساب بأحرف a–z وأرقام وشرطات.",
        "en": "Name the account with letters a–z, digits and hyphens.",
    },
    "settings.hub.check_token": {
        "ar": "رمز البوت",
        "en": "Bot token",
    },
    "settings.hub.check_message_text": {
        "ar": "نص الرسائل",
        "en": "Message text",
    },
    "settings.hub.check_servers": {
        "ar": "الخوادم",
        "en": "Servers",
    },
    "settings.hub.check_channel": {
        "ar": "قناة التسليم",
        "en": "Delivery channel",
    },
    "settings.hub.check_latest": {
        "ar": "آخر رسالة كتبتها",
        "en": "Your latest message",
    },
    "settings.hub.check_allowed": {
        "ar": "المستخدمون المسموح لهم",
        "en": "Allowed users",
    },
    "settings.hub.check_listening": {
        "ar": "كاظمه تستمع",
        "en": "Kazma is listening",
    },
    "settings.hub.check_commands": {
        "ar": "تسجيل الأوامر",
        "en": "Command registration",
    },
    "settings.hub.discord_test_title": {
        "ar": "يفحص رمز البوت وصلاحياته وخوادمه وقناة التسليم، وهل وصلت آخر رسالة كتبتها هناك إلى كاظمه",
        "en": "Checks the bot token, its permissions and servers, the delivery channel, and whether your latest message there reached Kazma",
    },
    "settings.hub.check_direct_message": {
        "ar": "رسائلك المباشرة",
        "en": "Your direct messages",
    },
    "settings.hub.open_in_discord": {
        "ar": "افتح هذه المحادثة في Discord",
        "en": "Open this conversation in Discord",
    },
    "settings.hub.check_receiving": {
        "ar": "كيف تصل الرسائل",
        "en": "How messages arrive",
    },
    "settings.hub.check_groups": {
        "ar": "المجموعات",
        "en": "Groups",
    },
    "settings.hub.check_chat": {
        "ar": "محادثة التسليم",
        "en": "Delivery chat",
    },
    "settings.hub.check_group": {
        "ar": "مسار المجموعة",
        "en": "Group route",
    },
    "settings.hub.check_app_token": {
        "ar": "رمز Socket Mode",
        "en": "Socket Mode token",
    },
    "settings.hub.check_scopes": {
        "ar": "الصلاحيات",
        "en": "Permissions",
    },
    "settings.hub.open_in_slack": {
        "ar": "افتح هذه المحادثة في Slack",
        "en": "Open this conversation in Slack",
    },
    "settings.hub.telegram_test_title": {
        "ar": "يفحص رمز البوت وطريقة وصول الرسائل وخصوصية المجموعات ومحادثة التسليم ومسار المجموعة، وما حدث لآخر رسالة أرسلتها",
        "en": "Checks the bot token, how messages arrive, group privacy, the delivery chat and the group route, and what became of the last message you sent",
    },
    "settings.hub.slack_test_title": {
        "ar": "يفحص رمزي البوت والتطبيق والصلاحيات وقناة التسليم، وهل وصلت آخر رسائلك هناك وفي الرسائل المباشرة إلى كاظمه",
        "en": "Checks the bot and app tokens, the permissions, the delivery channel, and whether your latest messages there and in direct messages reached Kazma",
    },
    "settings.hub.status_messages": {
        "ar": "رسائل حالة الخادم",
        "en": "Server status messages",
    },
    "settings.hub.status_messages_hint": {
        "ar": "تُرسل حيث تذهب التنبيهات. تكفي في الغالب بطاقة واحدة عند عودة كاظمه: تذكر مدة التوقف وهل اتصل كل تطبيق محادثة.",
        "en": "Sent where alerts go. One card when Kazma is back up is enough for most: it says how long Kazma was down and whether each chat app connected.",
    },
    "settings.xt.target": {"en": "Actual target", "ar": "الهدف الفعلي"},
    "settings.xt.ai_advanced": {"en": "Models by role and local-only mode", "ar": "النماذج حسب الدور والوضع المحلي فقط"},
    "settings.xt.ai_local_only": {"en": "Keep X AI processing on local endpoints", "ar": "حصر معالجة ذكاء X في نقاط اتصال محلية"},
    "settings.xt.ai_local_only_hint": {"en": "Every AI role must use a loopback endpoint. Remote model fallbacks and query embeddings are blocked. This does not change the X API connection.", "ar": "يجب أن يستخدم كل دور عنواناً محلياً على الجهاز. تُمنع النماذج البديلة البعيدة وتضمينات الاستعلام. هذا لا يغيّر الاتصال بواجهة X."},
    "settings.xt.ai_inherit": {"en": "Use the X default model", "ar": "استخدام نموذج X الافتراضي"},
    "settings.xt.role_classification": {"en": "Subject routing", "ar": "تحديد الموضوع"},
    "settings.xt.role_drafting": {"en": "Reply drafting", "ar": "صياغة الردود"},
    "settings.xt.role_verification": {"en": "Stance verification", "ar": "التحقق من الموقف"},
    "settings.xt.role_post_drafting": {"en": "Post drafting", "ar": "صياغة المنشورات"},
    "settings.xt.role_evidence": {"en": "Evidence processing", "ar": "معالجة الأدلة"},
    "settings.xt.role_context_verification": {"en": "Context and target verification", "ar": "التحقق من السياق والهدف"},
    "settings.xt.role_factual_verification": {"en": "Factual verification", "ar": "التحقق من الحقائق"},
    "settings.xt.role_safety_verification": {"en": "Safety verification", "ar": "التحقق من السلامة"},
    "settings.xt.scope_permissions": {"en": "Scope and permissions", "ar": "نطاق التطبيق والصلاحيات"},
    "settings.xt.aliases": {"en": "Aliases (comma separated)", "ar": "الأسماء البديلة (تفصلها فواصل)"},
    "settings.xt.exclusions": {"en": "Exclude when these terms appear", "ar": "استبعاد البطاقة عند ظهور هذه الكلمات"},
    "settings.xt.scope": {"en": "Where this position applies", "ar": "متى ينطبق هذا الموقف"},
    "settings.xt.exceptions": {"en": "Exceptions (one per line)", "ar": "الاستثناءات (واحد في كل سطر)"},
    "settings.xt.allow_draft": {"en": "Allow drafts", "ar": "السماح بالمسودات"},
    "settings.xt.allow_auto": {"en": "Permit automatic publishing after all checks", "ar": "السماح بالنشر التلقائي بعد اجتياز جميع الفحوص"},
    "settings.xt.auto_checks_hint": {"en": "Legacy cards require review. Tone cannot change scope or evidence rules; contextual exceptions require review.", "ar": "البطاقات القديمة تحتاج إلى مراجعة. النبرة لا تغيّر النطاق أو قواعد الأدلة؛ والاستثناءات السياقية تحتاج إلى مراجعة."},
    "settings.xt.evidence": {"en": "Evidence policy", "ar": "سياسة الأدلة"},
    "settings.xt.side_written": {"en": "Use the written position", "ar": "استخدم الموقف المكتوب"},
    "settings.xt.evidence_age": {"en": "Maximum evidence age (days)", "ar": "أقصى عمر للأدلة (بالأيام)"},
    "settings.xt.evidence_age_hint": {"en": "Older, incomplete or undated sources require human review of factual claims.", "ar": "المصادر الأقدم أو الناقصة أو غير المؤرخة تتطلب مراجعة بشرية للادعاءات الواقعية."},
    "settings.xt.evidence_required": {"en": "Require support for factual claims", "ar": "اشتراط أدلة تدعم الادعاءات الواقعية"},
    "settings.xt.opinion_only": {"en": "Opinion only; no added factual claims", "ar": "رأي فقط؛ دون إضافة ادعاءات واقعية"},
    "settings.xt.target_hint": {"en": "The person, institution or claim this position applies to. The card ID is internal.", "ar": "الشخص أو المؤسسة أو الفكرة التي ينطبق عليها الموقف. معرّف البطاقة داخلي."},
    "settings.hub.status_started": {
        "ar": "عادت كاظمه للعمل (مع حالة اتصال كل تطبيق محادثة)",
        "en": "Kazma is back up (with each chat app's connection)",
    },
    "settings.hub.status_startup_failed": {
        "ar": "تعذّر تشغيل كاظمه",
        "en": "Kazma failed to start",
    },
    "settings.hub.status_starting": {
        "ar": "كاظمه قيد التشغيل",
        "en": "Kazma is starting",
    },
    "settings.hub.status_shutting_down": {
        "ar": "كاظمه تتوقف عن العمل",
        "en": "Kazma is shutting down",
    },
    "settings.hub.custom_endpoint": {
        "ar": "عنوان آخر (متوافق مع OpenAI)",
        "en": "Any other (an OpenAI-compatible address)",
    },
    "settings.hub.aws_region": {
        "ar": "منطقة AWS",
        "en": "AWS region",
    },
    "settings.hub.aws_access_key_id": {
        "ar": "معرّف مفتاح الوصول في AWS",
        "en": "AWS access key id",
    },
    "settings.hub.aws_secret_access_key": {
        "ar": "مفتاح الوصول السري في AWS",
        "en": "AWS secret access key",
    },
    "settings.hub.aws_session_token": {
        "ar": "رمز جلسة AWS (اختياري)",
        "en": "AWS session token (optional)",
    },
    "settings.hub.bedrock_hint": {
        "ar": "إذا تُركت فارغة تستخدم كاظمه بيانات اعتماد AWS على هذا الجهاز (متغيرات البيئة أو ملف بيانات الاعتماد المشترك أو دور IAM). ومعرّفات النماذج هي معرّفات Bedrock، مثل anthropic.claude-sonnet-5-5.",
        "en": "Left empty, Kazma uses the AWS credentials on this computer (environment, shared credentials file or an IAM role). Model ids are Bedrock's, such as anthropic.claude-sonnet-5-5.",
    },
    "settings.hub.azure_endpoint": {
        "ar": "عنوان Azure",
        "en": "Azure endpoint",
    },
    "settings.hub.azure_deployments": {
        "ar": "أسماء عمليات النشر (مفصولة بفواصل)",
        "en": "Deployment names (comma-separated)",
    },
    "settings.hub.api_version": {
        "ar": "إصدار الواجهة البرمجية",
        "en": "API version",
    },
    "settings.hub.api_key_optional": {
        "ar": "مفتاح API (اختياري)",
        "en": "API key (optional)",
    },
    "settings.hub.url_hint_account_id": {
        "ar": "استبدل ACCOUNT_ID في العنوان بمعرّف حسابك.",
        "en": "Replace ACCOUNT_ID in the address with your account id.",
    },
    "settings.hub.advanced": {
        "ar": "إعدادات متقدمة",
        "en": "Advanced",
    },
    "settings.hub.url_as_typed": {
        "ar": "استخدم هذا العنوان كما كُتب تمامًا",
        "en": "Use this address exactly as typed",
    },
    "settings.hub.url_as_typed_hint": {
        "ar": "تضيف كاظمه /v1 إلى العنوان الذي لا يذكر إصدارًا. ضع علامة هنا لخادم لا يحتوي مساره على إصدار.",
        "en": "Kazma adds /v1 to an address that names no version. Tick this for a server whose path has none.",
    },
    "settings.hub.headers": {
        "ar": "الترويسات",
        "en": "Headers",
    },
    "settings.hub.headers_hint": {
        "ar": "تُرسل مع كل طلب إلى هذا المزوّد. وتُحفظ قيمها كأسرار.",
        "en": "Sent with every request to this provider. Values are kept as secrets.",
    },
    "settings.hub.header_name": {
        "ar": "الترويسة",
        "en": "Header",
    },
    "settings.hub.header_value": {
        "ar": "القيمة",
        "en": "Value",
    },
    "settings.hub.add_header": {
        "ar": "أضف ترويسة",
        "en": "Add a header",
    },
    "settings.hub.remove": {
        "ar": "إزالة",
        "en": "Remove",
    },
    "settings.hub.extra_keys": {
        "ar": "مفاتيح إضافية",
        "en": "More keys",
    },
    "settings.hub.extra_keys_hint": {
        "ar": "حين يُرفض مفتاح أو ينفد رصيده أو عدد طلباته، تنتقل كاظمه إلى المفتاح التالي وتخبرك.",
        "en": "When a key is refused, out of credit or out of requests, Kazma switches to the next one and tells you.",
    },
    "settings.hub.extra_key_label": {
        "ar": "الوصف (اسم الحساب)",
        "en": "Label (an account's name)",
    },
    "settings.hub.add_key": {
        "ar": "أضف مفتاحًا",
        "en": "Add a key",
    },
    "settings.hub.kind_speech": {
        "ar": "هذا المزوّد يقدّم خدمات الكلام، لا الدردشة",
        "en": "This provider serves speech, not chat",
    },
    "settings.hub.kind_speech_hint": {
        "ar": "يُستبعد من كل قوائم نماذج الدردشة، وتستخدمه الإعدادات ← الصوت.",
        "en": "Kept out of every chat model list; Settings → Voice uses it.",
    },
    "settings.default_model": {
        "ar": "النموذج الافتراضي (الدردشات الجديدة وتطبيقات الدردشة)",
        "en": "Default model (new chats, chat apps)",
    },
    "settings.model_details_title": {
        "ar": "تفاصيل النماذج",
        "en": "Model details",
    },
    "settings.model_details_search": {
        "ar": "ابحث عن نموذج",
        "en": "Find a model",
    },
    "settings.model_details_short_hint": {
        "ar": "المعروض: النموذج الافتراضي، والنماذج المستخدمة في آخر 30 يومًا، والنماذج التي غيّرت تفاصيلها. ابحث لتجد أي نموذج آخر.",
        "en": "Listed: the default model, the models used in the last 30 days and the ones whose details you changed. Search to find any other.",
    },
    "settings.model_details_shown.zero": {
        "ar": "لا نماذج",
        "en": "No models",
    },
    "settings.model_details_shown.one": {
        "ar": "يُعرض {shown} من نموذج واحد",
        "en": "Showing {shown} of 1 model",
    },
    "settings.model_details_shown.two": {
        "ar": "يُعرض {shown} من نموذجين",
        "en": "Showing {shown} of {n} models",
    },
    "settings.model_details_shown.few": {
        "ar": "يُعرض {shown} من {n} نماذج",
        "en": "Showing {shown} of {n} models",
    },
    "settings.model_details_shown.many": {
        "ar": "يُعرض {shown} من {n} نموذجًا",
        "en": "Showing {shown} of {n} models",
    },
    "settings.model_details_shown.other": {
        "ar": "يُعرض {shown} من {n} نموذج",
        "en": "Showing {shown} of {n} models",
    },
    "settings.providers_off_hide": {
        "ar": "أخفِ المزوّدين المتوقفين بلا مفتاح",
        "en": "Hide the providers that are off and have no key",
    },
    "settings.providers_off_show.zero": {
        "ar": "لا مزوّدين متوقفين بلا مفتاح",
        "en": "No providers are off without a key",
    },
    "settings.providers_off_show.one": {
        "ar": "اعرض مزوّدًا واحدًا متوقفًا بلا مفتاح",
        "en": "Show 1 provider that is off and has no key",
    },
    "settings.providers_off_show.two": {
        "ar": "اعرض مزوّدَين متوقفَين بلا مفتاح",
        "en": "Show {n} providers that are off and have no key",
    },
    "settings.providers_off_show.few": {
        "ar": "اعرض {n} مزوّدين متوقفين بلا مفتاح",
        "en": "Show {n} providers that are off and have no key",
    },
    "settings.providers_off_show.many": {
        "ar": "اعرض {n} مزوّدًا متوقفًا بلا مفتاح",
        "en": "Show {n} providers that are off and have no key",
    },
    "settings.providers_off_show.other": {
        "ar": "اعرض {n} مزوّد متوقف بلا مفتاح",
        "en": "Show {n} providers that are off and have no key",
    },
    "settings.model_details_lede": {
        "ar": "ما تعرفه كاظمه عن كل نموذج يمكنك اختياره، ومن أين: قيمتك أنت، أو قائمة نماذج المزوّد، أو كتالوج كاظمه (أسعار الموردين المعلنة على واجهاتهم، مؤرخة). ونافذة السياق هي ما يذكره المزوّد أو ما تضعه أنت، لا تخمين أبدًا. ولا ترسل كاظمه أكثر من النافذة المعروفة للنموذج أو حد مخرجاته.",
        "en": "What Kazma knows about each model you can choose, and where from: your own value, the provider's model list, or Kazma's catalog (vendors' list prices on their own API, dated). A context window is the provider's own or yours, never a guess. Kazma sends no more than a model's known window or output limit.",
    },
    "settings.model_details_load_failed": {
        "ar": "تعذّرت قراءة تفاصيل النماذج.",
        "en": "Model details could not be read.",
    },
    "settings.model_details_empty": {
        "ar": "لا يوجد نموذج يمكن اختياره بعد: أضف مزوّدًا له مفتاح، أو خادمًا في شبكتك.",
        "en": "No model can be chosen yet: add a provider with a key, or a server on your network.",
    },
    "settings.model_details_edit": {
        "ar": "تعديل",
        "en": "Edit",
    },
    "settings.model_details_window": {
        "ar": "نافذة السياق (رموز)",
        "en": "Context window (tokens)",
    },
    "settings.model_details_output": {
        "ar": "حد المخرجات (رموز)",
        "en": "Output limit (tokens)",
    },
    "settings.model_details_vision": {
        "ar": "يرى الصور",
        "en": "Sees images",
    },
    "settings.model_details_tools": {
        "ar": "يستخدم الأدوات",
        "en": "Uses tools",
    },
    "settings.model_details_not_set": {
        "ar": "غير محدد",
        "en": "Not set",
    },
    "settings.model_details_yes": {
        "ar": "نعم",
        "en": "yes",
    },
    "settings.model_details_no": {
        "ar": "لا",
        "en": "no",
    },
    "settings.model_details_unknown": {
        "ar": "غير معروف",
        "en": "not known",
    },
    "settings.model_details_window_unknown": {
        "ar": "النافذة: غير معروفة",
        "en": "Window: not known",
    },
    "settings.model_details_window_is.zero": {
        "ar": "النافذة: لا رموز",
        "en": "Window: no tokens",
    },
    "settings.model_details_window_is.one": {
        "ar": "النافذة: رمز واحد",
        "en": "Window: 1 token",
    },
    "settings.model_details_window_is.two": {
        "ar": "النافذة: رمزان",
        "en": "Window: {n} tokens",
    },
    "settings.model_details_window_is.few": {
        "ar": "النافذة: {n} رموز",
        "en": "Window: {n} tokens",
    },
    "settings.model_details_window_is.many": {
        "ar": "النافذة: {n} رمزًا",
        "en": "Window: {n} tokens",
    },
    "settings.model_details_window_is.other": {
        "ar": "النافذة: {n} رمز",
        "en": "Window: {n} tokens",
    },
    "settings.model_details_free": {
        "ar": "مجاني (في شبكتك)",
        "en": "Free (on your network)",
    },
    "settings.model_details_price_unknown": {
        "ar": "السعر: غير معروف",
        "en": "Price: not known",
    },
    "settings.model_details_price_is": {
        "ar": "السعر لكل مليون رمز: المدخلات ${input}، والمخرجات ${output}",
        "en": "Price per million tokens: input ${input}, output ${output}",
    },
    "settings.model_details_source_owner": {
        "ar": "قيمتك",
        "en": "yours",
    },
    "settings.model_details_source_provider": {
        "ar": "من المزوّد",
        "en": "the provider's",
    },
    "settings.model_details_source_catalog": {
        "ar": "كتالوج كاظمه",
        "en": "Kazma's catalog",
    },
    "settings.model_details_save": {
        "ar": "احفظ تفاصيل النماذج",
        "en": "Save model details",
    },
    "settings.model_details_saved": {
        "ar": "حُفظت تفاصيل النماذج",
        "en": "Model details saved",
    },
    "settings.model_details_not_saved": {
        "ar": "لم تُحفظ تفاصيل النماذج: ",
        "en": "Model details not saved: ",
    },
    "settings.model_details_price_head": {
        "ar": "السعر بالدولار الأمريكي لكل مليون رمز",
        "en": "Price in US dollars per million tokens",
    },
    "settings.model_details_price_input": {
        "ar": "الإدخال: دولار لكل مليون رمز",
        "en": "Input: US$ per million tokens",
    },
    "settings.model_details_price_cached": {
        "ar": "الإدخال المخزَّن مؤقتًا: دولار لكل مليون رمز",
        "en": "Cached input: US$ per million tokens",
    },
    "settings.model_details_price_cached_ph": {
        "ar": "اختياري",
        "en": "Optional",
    },
    "settings.model_details_price_output": {
        "ar": "الإخراج: دولار لكل مليون رمز",
        "en": "Output: US$ per million tokens",
    },
    "settings.model_details_price_where": {
        "ar": "الأسعار في صفحة المزوّد. تسري على الطلبات القادمة، لا على ما سُجّل من قبل.",
        "en": "Prices are on the provider's own pricing page. They apply to calls from now on, not to calls already recorded.",
    },
    "settings.model_details_price_source_owner": {
        "ar": "سعرك",
        "en": "your price",
    },
    "settings.model_details_price_source_provider": {
        "ar": "قائمة المزوّد",
        "en": "the provider's list",
    },
    "settings.model_details_price_source_catalog": {
        "ar": "كتالوج كاظمه، بتاريخ {date}",
        "en": "Kazma's catalog, as of {date}",
    },
    "settings.model_details_price_source_catalog_ended": {
        "ar": "كتالوج كاظمه، بتاريخ {date}؛ انتهى هذا السعر في {ended}",
        "en": "Kazma's catalog, as of {date}; this price ended on {ended}",
    },
    "settings.model_details_stops_on": {
        "ar": "يتوقّف المزوّد عن تقديمه في {date}",
        "en": "Its provider stops serving it on {date}",
    },
    "settings.model_details_stopped_on": {
        "ar": "لم يعد المزوّد يقدّمه منذ {date}",
        "en": "No longer served since {date}",
    },
    "settings.model_details_stopped": {
        "ar": "لم يعد المزوّد يقدّمه",
        "en": "No longer served",
    },
    "settings.hub.models_stopped": {
        "ar": "لم يعد هذا المزوّد يقدّم النماذج التالية، فاختر غيرها:",
        "en": "This provider no longer serves these models. Choose others:",
    },
    "settings.model_details_price_unknown_note": {
        "ar": "لا تستطيع حدود الإنفاق اليومية بالدولار حساب تكلفة هذا النموذج، فلا تسري عليه إلا حدود الرموز.",
        "en": "Daily dollar limits can't count this model's cost, so only token limits apply to it.",
    },
    "settings.model_details_price_incomplete": {
        "ar": "السعر يحتاج إلى سعر إدخال وسعر إخراج معًا، كلٌّ منهما بالدولار الأمريكي لكل مليون رمز، من 0 حتى {max}.",
        "en": "A price needs an input and an output price, each in US dollars per million tokens, from 0 up to {max}.",
    },
    "settings.model_details_every_provider": {
        "ar": "بعض قيمك لهذا النموذج محفوظة باسمه وحده، فتسري عند كل مزوّد يقدّمه. حفظ هذا الصف يجعلها لهذا المزوّد وحده، ويُبقي لكل مزوّد آخر ما كان له.",
        "en": "Some of your values for this model are kept under its name alone, so they apply at every provider that serves it. Saving this row makes them this provider's own; every other provider keeps what it had.",
    },
    "settings.speech_services": {
        "ar": "خدمات الكلام",
        "en": "Speech services",
    },
    "settings.speech_services_hint": {
        "ar": "مزوّدو تحويل الكلام إلى نص. تُستبعد من كل قوائم نماذج الدردشة، وتختار الإعدادات ← الصوت ما تستخدمه كاظمه منها.",
        "en": "Speech-to-text providers. Kept out of every chat model list; Settings → Voice chooses which one Kazma uses.",
    },
    "settings.default_model_hint": {
        "ar": "تستخدمه الدردشات الجديدة وتطبيقات الدردشة التي ليس لها نموذج خاص. ومنتقي الدردشة يغيّر تلك الدردشة وحدها.",
        "en": "New chats and chat apps with no model of their own use it. A chat's own picker changes only that chat.",
    },
    "settings.default_model_saved": {
        "ar": "النموذج الافتراضي: {model}",
        "en": "Default model: {model}",
    },
    "settings.default_model_failed": {
        "ar": "لم يتغيّر النموذج الافتراضي: ",
        "en": "The default model was not changed: ",
    },
    "settings.hub.whatsapp_test_title": {
        "ar": 'يفحص رمز الوصول والرقم لدى Meta، وسرّ التطبيق، والـ webhook، وما حدث لآخر رسالة أُرسلت إلى الرقم',
        "en": 'Checks the access token and number with Meta, the app secret, the webhook, and what became of the last message sent to the number',
    },
    "settings.hub.whatsapp_intro": {
        "ar": 'واجهة WhatsApp Cloud من Meta. أنشئ تطبيقًا في developers.facebook.com وأضف إليه منتج WhatsApp، ثم انسخ قيمه هنا. ترسل Meta كل رسالة إلى webhook الخاص بـ كاظمه، لذا يجب أن يصل إليه الإنترنت.',
        "en": "Meta's WhatsApp Cloud API. Make an app at developers.facebook.com with the WhatsApp product, then copy its values here. Meta delivers each message to Kazma's webhook, so Kazma must be reachable over the internet.",
    },
    "settings.hub.whatsapp_token": {
        "ar": 'رمز الوصول',
        "en": 'Access token',
    },
    "settings.hub.whatsapp_token_hint": {
        "ar": '(دائم من مستخدم نظام؛ المؤقت يدوم 24 ساعة)',
        "en": '(a permanent one from a system user; a temporary one lasts 24 hours)',
    },
    "settings.hub.whatsapp_phone_id": {
        "ar": 'معرّف رقم الهاتف',
        "en": 'Phone number ID',
    },
    "settings.hub.whatsapp_phone_id_hint": {
        "ar": '(WhatsApp ← API Setup، وليس الرقم نفسه)',
        "en": '(WhatsApp → API Setup, not the number itself)',
    },
    "settings.hub.whatsapp_app_secret": {
        "ar": 'سرّ التطبيق',
        "en": 'App secret',
    },
    "settings.hub.whatsapp_app_secret_hint": {
        "ar": '(App settings ← Basic: تُوقّع Meta به كل استدعاء للـ webhook)',
        "en": '(App settings → Basic: Meta signs every webhook call with it)',
    },
    "settings.hub.whatsapp_verify_token": {
        "ar": 'رمز التحقق من الـ webhook',
        "en": 'Webhook verify token',
    },
    "settings.hub.whatsapp_verify_hint": {
        "ar": '(أي نص عشوائي طويل: نفسه في إعداد الـ webhook لدى Meta)',
        "en": "(any long random text: the same in Meta's webhook setup)",
    },
    "settings.hub.whatsapp_generate": {
        "ar": 'أنشئ رمزًا',
        "en": 'Make one',
    },
    "settings.hub.whatsapp_generated": {
        "ar": 'أُنشئ رمز تحقق ونُسخ. الصقه في إعداد الـ webhook لدى Meta، ثم احفظ هنا.',
        "en": "A verify token was made and copied. Paste it into Meta's webhook setup, then Save here.",
    },
    "settings.hub.whatsapp_webhook": {
        "ar": 'عنوان الـ webhook لـ Meta',
        "en": 'Webhook address for Meta',
    },
    "settings.hub.whatsapp_webhook_missing": {
        "ar": 'لا تعرف كاظمه عنوانها العام: اضبط KAZMA_PUBLIC_URL في ملف .env وأعد التشغيل، ثم يظهر العنوان هنا.',
        "en": 'Kazma does not know its public address: set KAZMA_PUBLIC_URL in .env and restart, then the address shows here.',
    },
    "settings.hub.whatsapp_allowed": {
        "ar": 'الأرقام المسموح لها',
        "en": 'Allowed numbers',
    },
    "settings.hub.whatsapp_allowed_ph": {
        "ar": '\u200e+965 9999 1234 — مع رمز الدولة، مفصولة بفواصل',
        "en": '+965 9999 1234 — with the country code, comma-separated',
    },
    "settings.hub.check_app_secret": {
        "ar": 'سرّ التطبيق',
        "en": 'App secret',
    },
    "settings.hub.check_webhook": {
        "ar": 'الـ webhook',
        "en": 'Webhook',
    },
    "settings.hub.check_window": {
        "ar": 'نافذة الـ 24 ساعة',
        "en": '24-hour window',
    },
    "settings.hub.enable_named": {
        "ar": "تفعيل {name}",
        "en": "Enable {name}",
    },
    "settings.hub.search_models": {
        "ar": "ابحث في النماذج",
        "en": "Search models",
    },
    "settings.accent_hex": {
        "ar": "رمز لون التمييز",
        "en": "Accent color code",
    },
    "settings.role_of": {
        "ar": "دور {name}",
        "en": "Role of {name}",
    },
    "settings.tenant_id_label": {
        "ar": "معرّف المستأجر",
        "en": "Tenant ID",
    },
    "settings.log_lines": {
        "ar": "عدد الأسطر المعروضة",
        "en": "Lines to show",
    },
    "settings.export_format": {
        "ar": "صيغة التصدير",
        "en": "Export format",
    },
    "settings.bk.webdav_url": {
        "ar": "عنوان WebDAV",
        "en": "WebDAV address",
    },
    "settings.bk.ftp_host": {
        "ar": "خادم FTP",
        "en": "FTP server",
    },
    # Settings' section list in groups (2026-12-04, components/settings_nav.html).
    "settings.group_ai": {"en": "AI & models", "ar": "الذكاء الاصطناعي والنماذج"},
    "settings.group_tools": {"en": "Tools & connections", "ar": "الأدوات والاتصالات"},
    "settings.group_interface": {"en": "Interface", "ar": "الواجهة"},
    "settings.group_operations": {"en": "Operations", "ar": "التشغيل"},
    "settings.nav_picker": {"en": "Settings section", "ar": "قسم الإعدادات"},
    # My account's session list (2026-12-04).
    "settings.sessions_help": {
        "en": "Where you are signed in: this device first, then the most recently used.",
        "ar": "الأجهزة التي سجّلت الدخول منها: هذا الجهاز أولاً، ثم الأحدث استخداماً.",
    },
    "settings.session_this_device": {"en": "This device", "ar": "هذا الجهاز"},
    "settings.session_device": {"en": "{browser} on {os}", "ar": "{browser} على {os}"},
    "settings.session_unknown_device": {"en": "Unknown device", "ar": "جهاز غير معروف"},
    "settings.session_last_active": {"en": "Active {when}", "ar": "آخر نشاط {when}"},
    "settings.session_started": {"en": "Signed in {when}", "ar": "تسجيل الدخول {when}"},
    "settings.session_end_label": {"en": "End the session on {device}", "ar": "إنهاء الجلسة على {device}"},
    "settings.sessions_show_less": {"en": "Show fewer", "ar": "عرض أقل"},
    "settings.sessions_show_more.zero": {"en": "Show {n} more sessions", "ar": "لا جلسات أخرى"},
    "settings.sessions_show_more.one": {"en": "Show {n} more session", "ar": "عرض جلسة أخرى"},
    "settings.sessions_show_more.two": {"en": "Show {n} more sessions", "ar": "عرض جلستين أخريين"},
    "settings.sessions_show_more.few": {"en": "Show {n} more sessions", "ar": "عرض {n} جلسات أخرى"},
    "settings.sessions_show_more.many": {"en": "Show {n} more sessions", "ar": "عرض {n} جلسةً أخرى"},
    "settings.sessions_show_more.other": {"en": "Show {n} more sessions", "ar": "عرض {n} جلسة أخرى"},
    # A vault pointer written where the settings store did not put it
    # (config_store.ForeignVaultPointer), and one in an MCP server's
    # configuration that is not an MCP server's own (mcp.secrets.resolve).
    "settings.vault_pointer_refused": {
        "ar": "لا يمكن أن تبدأ قيمة هنا بـ vault://.",
        "en": "A value here cannot start with vault://.",
    },
    "settings.mcp_foreign_pointer": {
        "ar": "خادم MCP «{server}»: الحقل «{field}» يشير إلى سرّ في خزنة كاظمه ليس من أسرار خوادم MCP نفسها، فلا يُرسَل. أدخل المفتاح نفسه.",
        "en": "MCP server '{server}': its field '{field}' names a secret in Kazma's vault that is not one of the MCP servers' own, so it is not sent. Enter the key itself.",
    },
}
