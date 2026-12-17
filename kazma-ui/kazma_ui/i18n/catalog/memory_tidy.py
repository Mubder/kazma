"""The memory tidy-up's words on the Memory page, in English and Arabic.

The section where Kazma's model proposes clean-ups and the person accepts or
rejects each one (``components/memory_tidy.html``, ``static/js/memory_tidy.js``).
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    # ── The section ──
    "memory.tidy.title": {"en": "Let Kazma propose a tidy-up", "ar": "دع كاظمه تقترح ترتيبًا"},
    "memory.tidy.intro": {
        "en": "Kazma's model reads your memory and proposes clean-ups: what kind each thing is, the main things "
              "in your life, links that are missing, duplicates, clutter and secrets. Nothing changes until you "
              "accept a proposal and apply it.",
        "ar": "يقرأ نموذج كاظمه ذاكرتك ويقترح ما يرتّبها: نوع كل شيء، والأشياء الرئيسية في حياتك، والروابط "
              "الناقصة، والمكرّرات، والفوضى، والأسرار. لا يتغيّر شيء حتى تقبل اقتراحًا وتطبّقه.",
    },
    "memory.tidy.start": {"en": "Review my memory", "ar": "راجع ذاكرتي"},
    "memory.tidy.again": {"en": "Review again", "ar": "راجع مجددًا"},
    "memory.tidy.stop": {"en": "Stop the review", "ar": "أوقف المراجعة"},
    "memory.tidy.cap_label": {"en": "Spend at most (US dollars)", "ar": "أنفق بحد أقصى (بالدولار الأمريكي)"},
    "memory.tidy.cap_hint": {
        "en": "A review makes about one model call per 60 things, plus one for the names. It stops before it "
              "would pass this amount, and keeps what it found.",
        "ar": "تُجري المراجعة نحو استدعاء واحد للنموذج لكل 60 شيئًا، وواحدًا للأسماء. وتتوقف قبل أن تتجاوز هذا "
              "المبلغ، وتحتفظ بما وجدته.",
    },
    "memory.tidy.refresh": {"en": "Refresh", "ar": "حدّث"},

    # ── Where the review stands ──
    "memory.tidy.running": {"en": "Reviewing: part {done} of {total}…", "ar": "جارٍ المراجعة: الجزء {done} من {total}…"},
    "memory.tidy.starting": {"en": "Starting the review…", "ar": "جارٍ بدء المراجعة…"},
    "memory.tidy.done": {"en": "The review finished.", "ar": "انتهت المراجعة."},
    "memory.tidy.capped": {
        "en": "The review stopped at its limit; what it found is below.",
        "ar": "توقفت المراجعة عند حدّها؛ وما وجدته أدناه.",
    },
    "memory.tidy.cancelled": {"en": "The review was stopped.", "ar": "أُوقفت المراجعة."},
    "memory.tidy.failed": {"en": "The review failed. Try again later.", "ar": "تعذّرت المراجعة. حاول لاحقًا."},
    "memory.tidy.outdated": {
        "en": "Something was forgotten while the review ran, so it kept nothing. Review again.",
        "ar": "نُسي شيء أثناء المراجعة، فلم تحتفظ بشيء. راجع مجددًا.",
    },
    "memory.tidy.interrupted": {
        "en": "The review was cut off when Kazma restarted. Review again.",
        "ar": "انقطعت المراجعة عند إعادة تشغيل كاظمه. راجع مجددًا.",
    },
    "memory.tidy.why_token_cap": {"en": "It reached its limit of tokens.", "ar": "بلغت حدّها من الرموز."},
    "memory.tidy.why_cost_cap": {"en": "It reached the spend limit.", "ar": "بلغت حدّ الإنفاق."},
    "memory.tidy.why_daily_limit": {
        "en": "It reached your daily limit for today.",
        "ar": "بلغت حدّك اليومي لهذا اليوم.",
    },
    "memory.tidy.why_time": {"en": "It reached its time limit.", "ar": "بلغت حدّها من الوقت."},
    "memory.tidy.why_unanswered": {
        "en": "Some parts got no answer from the model, so their proposals are missing. Run it again, or choose another model.",
        "ar": "لم يُرجع النموذج إجابة لبعض الأجزاء، فغابت مقترحاتها. أعد المراجعة، أو اختر نموذجًا آخر.",
    },
    "memory.tidy.why_truncated": {
        "en": "Your memory is larger than one review reads: it read the newest part.",
        "ar": "ذاكرتك أكبر مما تقرؤه مراجعة واحدة: فقرأت الجزء الأحدث.",
    },
    "memory.tidy.cost": {"en": "cost US$ {cost}", "ar": "التكلفة بالدولار الأمريكي: {cost}"},
    "memory.tidy.price_unknown": {
        "en": "this model's price is not known",
        "ar": "سعر هذا النموذج غير معروف",
    },
    "memory.tidy.model": {"en": "Model", "ar": "النموذج"},

    # ── Refusals ──
    "memory.tidy.err_no_model": {
        "en": "No model is set up to review with. Choose one in Settings.",
        "ar": "لا يوجد نموذج مُعدّ للمراجعة. اختر نموذجًا من الإعدادات.",
    },
    "memory.tidy.err_run_already_running": {"en": "A review is already running.", "ar": "هناك مراجعة جارية بالفعل."},
    "memory.tidy.err_not_owner": {
        "en": "Only an owner of this shared space can review its memory.",
        "ar": "لا يراجع ذاكرة هذه المساحة المشتركة إلا أحد مالكيها.",
    },
    "memory.tidy.err_identity_unavailable": {
        "en": "Kazma could not read who may change this space. Try again.",
        "ar": "تعذّر على كاظمه معرفة من يحق له تغيير هذه المساحة. حاول مجددًا.",
    },
    "memory.tidy.err_nothing_accepted": {"en": "Accept a proposal first.", "ar": "اقبل اقتراحًا أولًا."},
    "memory.tidy.err_generic": {"en": "That did not work. Try again.", "ar": "لم ينجح ذلك. حاول مجددًا."},

    # ── The proposals ──
    "memory.tidy.empty": {
        "en": "No proposals yet. Review your memory to get some.",
        "ar": "لا اقتراحات بعد. راجع ذاكرتك لتحصل عليها.",
    },
    "memory.tidy.none_found": {
        "en": "Nothing to tidy: the review proposed nothing.",
        "ar": "لا شيء للترتيب: لم تقترح المراجعة شيئًا.",
    },
    "memory.tidy.kind_type": {"en": "What kind of thing", "ar": "نوع الشيء"},
    "memory.tidy.kind_type_hint": {
        "en": "Most things were saved as a plain concept. A kind gives each its colour on the map.",
        "ar": "حُفظت معظم الأشياء مفهومًا عامًا. يمنح النوع كل شيء لونه على الخريطة.",
    },
    "memory.tidy.kind_major": {"en": "Main things", "ar": "الأشياء الرئيسية"},
    "memory.tidy.kind_major_hint": {
        "en": "The things your life is organised around. The map puts them on its inner ring.",
        "ar": "الأشياء التي تنتظم حياتك حولها. تضعها الخريطة في حلقتها الداخلية.",
    },
    "memory.tidy.kind_link": {"en": "Links to add", "ar": "روابط تُضاف"},
    "memory.tidy.kind_link_hint": {
        "en": "Things that hang only off you but belong to something else, shown by facts already kept. A link "
              "is saved as Kazma's reading, never as something you said.",
        "ar": "أشياء معلّقة بك وحدك وهي تتبع شيئًا آخر، كما تُظهر حقائق محفوظة. يُحفظ الرابط قراءةً من كاظمه، "
              "لا كلامًا قلته.",
    },
    "memory.tidy.kind_merge": {"en": "Duplicates to join", "ar": "مكرّرات تُدمج"},
    "memory.tidy.kind_merge_hint": {
        "en": "Two names for one thing. Joining moves the facts to the one kept, and cannot be undone.",
        "ar": "اسمان لشيء واحد. ينقل الدمج الحقائق إلى المحفوظ، ولا يمكن التراجع عنه.",
    },
    "memory.tidy.kind_retire": {"en": "Clutter to retire", "ar": "فوضى تُنهى"},
    "memory.tidy.kind_retire_hint": {
        "en": "Not things in your life: sentence pieces, work items, records. Their facts end and stay in the "
              "history.",
        "ar": "ليست أشياء من حياتك: أجزاء جمل، ومهام عمل، وسجلات. تنتهي حقائقها وتبقى في السجل.",
    },
    "memory.tidy.kind_forget": {"en": "To forget", "ar": "للنسيان"},
    "memory.tidy.kind_forget_hint": {
        "en": "Secrets and things you would not want kept. Forgetting is final and cannot be undone.",
        "ar": "أسرار وأشياء لا تريد الاحتفاظ بها. النسيان نهائي ولا يمكن التراجع عنه.",
    },
    "memory.tidy.becomes": {"en": "becomes", "ar": "يصبح"},
    "memory.tidy.into": {"en": "into", "ar": "في"},
    "memory.tidy.pred_part_of": {"en": "is part of", "ar": "جزء من"},
    "memory.tidy.pred_member_of": {"en": "is a member of", "ar": "عضو في"},
    "memory.tidy.pred_works_at": {"en": "works at", "ar": "يعمل في"},
    "memory.tidy.pred_located_in": {"en": "is in", "ar": "يقع في"},
    "memory.tidy.pred_uses": {"en": "uses", "ar": "يستخدم"},
    "memory.tidy.pred_about": {"en": "is about", "ar": "يتعلق بـ"},
    "memory.tidy.why": {"en": "Why", "ar": "السبب"},
    "memory.tidy.rule_credential_shape": {
        "en": "It holds something shaped like a password, a key or a token.",
        "ar": "يحمل شيئًا يشبه كلمة مرور أو مفتاحًا أو رمز دخول.",
    },
    "memory.tidy.facts": {"en": "Facts it touches", "ar": "الحقائق المعنية"},
    "memory.tidy.masked": {"en": "Shown masked", "ar": "معروضة مُقنّعة"},
    "memory.tidy.accept": {"en": "Accept", "ar": "اقبل"},
    "memory.tidy.reject": {"en": "Reject", "ar": "ارفض"},
    "memory.tidy.accept_all": {"en": "Accept all", "ar": "اقبل الكل"},
    "memory.tidy.reject_all": {"en": "Reject all", "ar": "ارفض الكل"},
    "memory.tidy.accepted": {"en": "Accepted", "ar": "مقبول"},
    "memory.tidy.gone": {"en": "Out of date", "ar": "لم يعد قائمًا"},
    "memory.tidy.accept_label": {"en": "Accept: {what}", "ar": "اقبل: {what}"},
    "memory.tidy.reject_label": {"en": "Reject: {what}", "ar": "ارفض: {what}"},

    # ── Applying ──
    "memory.tidy.apply_title": {"en": "Apply the accepted changes?", "ar": "تطبيق التغييرات المقبولة؟"},
    "memory.tidy.apply_irreversible": {
        "en": "These cannot be undone: {what}. Forgetting also clears the proposals you have not decided yet; "
              "review again for them.",
        "ar": "لا يمكن التراجع عن هذه: {what}. ويمسح النسيان أيضًا الاقتراحات التي لم تقرّر فيها بعد؛ راجع مجددًا "
              "للحصول عليها.",
    },
    "memory.tidy.apply_reversible": {
        "en": "Kinds, main things and links can be changed back on this page.",
        "ar": "يمكن إرجاع الأنواع والأشياء الرئيسية والروابط من هذه الصفحة.",
    },
    "memory.tidy.apply_go": {"en": "Apply", "ar": "طبّق"},
    "memory.tidy.applied": {
        "en": "Applied {applied}. Out of date and left alone: {stale}. Could not be done: {failed}.",
        "ar": "طُبّق {applied}. لم يعد قائمًا فتُرك: {stale}. تعذّر تطبيقه: {failed}.",
    },

    # ── The numbers ──
    "memory.tidy.numbers": {"en": "Before and after", "ar": "قبل وبعد"},
    "memory.tidy.col_now": {"en": "Now", "ar": "الآن"},
    "memory.tidy.col_accepted": {"en": "After the accepted", "ar": "بعد المقبول"},
    "memory.tidy.col_all": {"en": "If all were accepted", "ar": "لو قُبل الكل"},
    "memory.tidy.num_entities": {"en": "Things", "ar": "الأشياء"},
    "memory.tidy.num_typed": {"en": "Things with a kind", "ar": "أشياء لها نوع"},
    "memory.tidy.num_majors": {"en": "Main things", "ar": "أشياء رئيسية"},
    "memory.tidy.num_single_link": {"en": "Hanging by one link", "ar": "معلّقة برابط واحد"},
    "memory.tidy.num_hub_only": {"en": "Linked only to you", "ar": "مرتبطة بك وحدك"},
    "memory.tidy.num_text_facts": {"en": "Facts kept as text", "ar": "حقائق محفوظة نصًا"},

    # ── Counts ──
    "memory.tidy.proposals_n.zero": {"en": "No proposals", "ar": "لا اقتراحات"},
    "memory.tidy.proposals_n.one": {"en": "1 proposal", "ar": "اقتراح واحد"},
    "memory.tidy.proposals_n.two": {"en": "{n} proposals", "ar": "اقتراحان"},
    "memory.tidy.proposals_n.few": {"en": "{n} proposals", "ar": "{n} اقتراحات"},
    "memory.tidy.proposals_n.many": {"en": "{n} proposals", "ar": "{n} اقتراحًا"},
    "memory.tidy.proposals_n.other": {"en": "{n} proposals", "ar": "{n} اقتراح"},
    "memory.tidy.apply_n.zero": {"en": "Apply the accepted", "ar": "طبّق المقبول"},
    "memory.tidy.apply_n.one": {"en": "Apply 1 accepted", "ar": "طبّق اقتراحًا مقبولًا واحدًا"},
    "memory.tidy.apply_n.two": {"en": "Apply {n} accepted", "ar": "طبّق اقتراحين مقبولين"},
    "memory.tidy.apply_n.few": {"en": "Apply {n} accepted", "ar": "طبّق {n} اقتراحات مقبولة"},
    "memory.tidy.apply_n.many": {"en": "Apply {n} accepted", "ar": "طبّق {n} اقتراحًا مقبولًا"},
    "memory.tidy.apply_n.other": {"en": "Apply {n} accepted", "ar": "طبّق {n} اقتراح مقبول"},
    "memory.tidy.cleared_n.zero": {"en": "No forget has cleared this review's proposals.",
                                   "ar": "لم يمسح أي نسيان اقتراحات هذه المراجعة."},
    "memory.tidy.cleared_n.one": {
        "en": "A forget since this review cleared 1 of its proposals; review again for it.",
        "ar": "مسح نسيانٌ بعد هذه المراجعة اقتراحًا واحدًا منها؛ راجع مجددًا للحصول عليه.",
    },
    "memory.tidy.cleared_n.two": {
        "en": "A forget since this review cleared {n} of its proposals; review again for them.",
        "ar": "مسح نسيانٌ بعد هذه المراجعة اقتراحين منها؛ راجع مجددًا للحصول عليهما.",
    },
    "memory.tidy.cleared_n.few": {
        "en": "A forget since this review cleared {n} of its proposals; review again for them.",
        "ar": "مسح نسيانٌ بعد هذه المراجعة {n} اقتراحات منها؛ راجع مجددًا للحصول عليها.",
    },
    "memory.tidy.cleared_n.many": {
        "en": "A forget since this review cleared {n} of its proposals; review again for them.",
        "ar": "مسح نسيانٌ بعد هذه المراجعة {n} اقتراحًا منها؛ راجع مجددًا للحصول عليها.",
    },
    "memory.tidy.cleared_n.other": {
        "en": "A forget since this review cleared {n} of its proposals; review again for them.",
        "ar": "مسح نسيانٌ بعد هذه المراجعة {n} اقتراح منها؛ راجع مجددًا للحصول عليها.",
    },
    "memory.tidy.calls_n.zero": {"en": "no model calls", "ar": "لا استدعاءات للنموذج"},
    "memory.tidy.calls_n.one": {"en": "1 model call", "ar": "استدعاء واحد للنموذج"},
    "memory.tidy.calls_n.two": {"en": "{n} model calls", "ar": "استدعاءان للنموذج"},
    "memory.tidy.calls_n.few": {"en": "{n} model calls", "ar": "{n} استدعاءات للنموذج"},
    "memory.tidy.calls_n.many": {"en": "{n} model calls", "ar": "{n} استدعاءً للنموذج"},
    "memory.tidy.calls_n.other": {"en": "{n} model calls", "ar": "{n} استدعاء للنموذج"},
    "memory.tidy.tokens_n.zero": {"en": "no tokens", "ar": "لا رموز"},
    "memory.tidy.tokens_n.one": {"en": "1 token", "ar": "رمز واحد"},
    "memory.tidy.tokens_n.two": {"en": "{n} tokens", "ar": "رمزان"},
    "memory.tidy.tokens_n.few": {"en": "{n} tokens", "ar": "{n} رموز"},
    "memory.tidy.tokens_n.many": {"en": "{n} tokens", "ar": "{n} رمزًا"},
    "memory.tidy.tokens_n.other": {"en": "{n} tokens", "ar": "{n} رمز"},
    "memory.tidy.joins_n.zero": {"en": "no joins", "ar": "لا دمج"},
    "memory.tidy.joins_n.one": {"en": "1 join", "ar": "دمج واحد"},
    "memory.tidy.joins_n.two": {"en": "{n} joins", "ar": "عمليتا دمج"},
    "memory.tidy.joins_n.few": {"en": "{n} joins", "ar": "{n} عمليات دمج"},
    "memory.tidy.joins_n.many": {"en": "{n} joins", "ar": "{n} عملية دمج"},
    "memory.tidy.joins_n.other": {"en": "{n} joins", "ar": "{n} عملية دمج"},
    "memory.tidy.forgets_n.zero": {"en": "nothing to forget", "ar": "لا شيء للنسيان"},
    "memory.tidy.forgets_n.one": {"en": "1 thing to forget", "ar": "شيء واحد للنسيان"},
    "memory.tidy.forgets_n.two": {"en": "{n} things to forget", "ar": "شيئان للنسيان"},
    "memory.tidy.forgets_n.few": {"en": "{n} things to forget", "ar": "{n} أشياء للنسيان"},
    "memory.tidy.forgets_n.many": {"en": "{n} things to forget", "ar": "{n} شيئًا للنسيان"},
    "memory.tidy.forgets_n.other": {"en": "{n} things to forget", "ar": "{n} شيء للنسيان"},
    "memory.tidy.more_facts_n.zero": {"en": "no more", "ar": "لا مزيد"},
    "memory.tidy.more_facts_n.one": {"en": "and 1 more", "ar": "وحقيقة أخرى"},
    "memory.tidy.more_facts_n.two": {"en": "and {n} more", "ar": "وحقيقتان أخريان"},
    "memory.tidy.more_facts_n.few": {"en": "and {n} more", "ar": "و{n} حقائق أخرى"},
    "memory.tidy.more_facts_n.many": {"en": "and {n} more", "ar": "و{n} حقيقة أخرى"},
    "memory.tidy.more_facts_n.other": {"en": "and {n} more", "ar": "و{n} حقيقة أخرى"},
}
