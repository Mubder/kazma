"""The Kazma Guide's words (Phase 1): titles, answers, result lines and reason lines.

Every sentence the Guide says is here, in English and Arabic (formal; the
name كاظمه, feminine). The Guide fills only two kinds of placeholder:
``{label:<catalog key>}`` -- a page, tab or button named by its own catalog
key, so it has one wording everywhere -- and ``{slot}``, a typed value from
a check (``kazma_core/guide/checks.py``). Keys are ``guide.<topic id>.title``
/ ``.summary`` / ``.answer`` / ``.result.<CODE>``; a result worded the same
for every topic is ``guide.result.<CODE>``. ``kazma_core.guide.topics``
names each topic's keys, and ``tests/test_guide_catalog.py`` holds both
languages whole, with equal slots and labels.

The owner reviews the Arabic before the Guide ships (plan §5.2):
:data:`ARABIC_REVIEW` records, per key, who reviewed it and when; an empty
value is awaiting the owner's review, and the catalog test lists them.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    # ── the Guide itself ─────────────────────────────────────────────────
    "guide.name": {"en": "Kazma Guide", "ar": "دليل كاظمه"},
    "guide.menu.all_topics": {"en": "All topics", "ar": "كل المواضيع"},
    "guide.not_this": {"en": "Not this? All topics", "ar": "ليس هذا؟ كل المواضيع"},
    "guide.none": {"en": "none", "ar": "لا شيء"},
    "guide.label.run_command": {"en": "Run this command", "ar": "شغّل هذا الأمر"},
    "guide.label.find_local_servers": {
        "en": "Look for model servers on this computer",
        "ar": "ابحث عن خوادم النماذج على هذا الجهاز",
    },
    "guide.member_note": {
        "en": "Checking and changing this is for the admin of this Kazma. If something here needs fixing, tell them.",
        "ar": "فحص هذا وتغييره من شأن مسؤول كاظمه هذه. وإن احتاج شيء هنا إلى إصلاح فأخبره.",
    },
    "guide.opening.menu": {"en": "Pick a topic.", "ar": "اختر موضوعًا."},
    "guide.opening.not_sure": {
        "en": "The Guide is not sure what this is about. Pick a topic below.",
        "ar": "لم يتبيّن الدليل موضوع سؤالك. اختر موضوعًا مما يلي.",
    },
    "guide.opening.choose": {"en": "Did you mean one of these?", "ar": "هل تقصد أحد هذه المواضيع؟"},
    "guide.opening.choose_one": {"en": "Did you mean this topic?", "ar": "هل تقصد هذا الموضوع؟"},
    "guide.opening.vague": {
        "en": "Is anything broken? Start with what Kazma's own checks found, or pick a topic.",
        "ar": "هل تعطّل شيء؟ ابدأ بما وجدته فحوص كاظمه، أو اختر موضوعًا.",
    },
    # Why typed questions are not understood now (guide/understanding.py).
    "guide.reason.hosted": {
        "en": "Typed questions are understood only with a memory model on this computer, and this install uses a "
              "hosted one. Pick a topic.",
        "ar": "لا تُفهم الأسئلة المكتوبة إلا بنموذج ذاكرة يعمل على هذا الجهاز، وهذا التثبيت يستخدم نموذجًا مستضافًا. "
              "اختر موضوعًا.",
    },
    "guide.reason.unmeasured_model": {
        "en": "Typed questions are understood with Kazma's Standard or Light memory model, and this install runs "
              "another. Pick a topic.",
        "ar": "تُفهم الأسئلة المكتوبة بنموذج الذاكرة القياسي أو الخفيف من كاظمه، وهذا التثبيت يشغّل نموذجًا آخر. "
              "اختر موضوعًا.",
    },
    "guide.reason.not_released": {
        "en": "Typed questions are not understood yet with this memory model: it has not passed the Guide's test. "
              "Pick a topic.",
        "ar": "لا تُفهم الأسئلة المكتوبة بعد مع نموذج الذاكرة هذا، فهو لم يجتز اختبار الدليل. اختر موضوعًا.",
    },
    "guide.reason.memory_off": {
        "en": "Typed questions are understood with Kazma's memory model, and memory is off. Pick a topic, or turn "
              "memory on in {label:settings.tab_memory}.",
        "ar": "تُفهم الأسئلة المكتوبة بنموذج ذاكرة كاظمه، والذاكرة متوقفة. اختر موضوعًا، أو شغّل الذاكرة من "
              "تبويب {label:settings.tab_memory}.",
    },
    "guide.reason.embedder_failing": {
        "en": "The memory model is not answering right now, so typed questions are not understood. Pick a topic.",
        "ar": "نموذج الذاكرة لا يستجيب الآن، فلا تُفهم الأسئلة المكتوبة. اختر موضوعًا.",
    },
    "guide.reason.not_downloaded": {
        "en": "The memory model is not on this computer yet, so typed questions are not understood. Pick a topic; "
              "the one about meaning search says how to add the model.",
        "ar": "نموذج الذاكرة غير موجود على هذا الجهاز بعد، فلا تُفهم الأسئلة المكتوبة. اختر موضوعًا، وموضوع "
              "البحث بالمعنى يشرح كيف تضيف النموذج.",
    },
    "guide.reason.warming": {
        "en": "The Guide is getting ready to understand typed questions, which takes a few seconds after a start. "
              "Pick a topic, or ask again shortly.",
        "ar": "يستعد الدليل لفهم الأسئلة المكتوبة، ويستغرق ذلك ثواني بعد التشغيل. اختر موضوعًا، أو اسأل مرة "
              "أخرى بعد قليل.",
    },
    "guide.reason.busy": {
        "en": "Other questions are being read right now. Pick a topic, or ask again.",
        "ar": "تُقرأ أسئلة أخرى الآن. اختر موضوعًا، أو اسأل مرة أخرى.",
    },
    "guide.reason.slow": {
        "en": "Reading the question took too long. Pick a topic, or ask again.",
        "ar": "استغرقت قراءة السؤال وقتًا طويلًا. اختر موضوعًا، أو اسأل مرة أخرى.",
    },
    "guide.reason.unavailable": {
        "en": "Kazma could not tell just now whether typed questions can be understood. Pick a topic, or ask again "
              "shortly.",
        "ar": "تعذّر على كاظمه الآن أن تتبيّن هل يمكن فهم الأسئلة المكتوبة. اختر موضوعًا، أو اسأل مرة أخرى بعد قليل.",
    },
    # A question refused before anything reads it.
    "guide.guard.secret": {
        "en": "This looks like a key or a token, so the Guide did not read it and does not keep it. Never paste "
              "keys or tokens into a question: enter them only in the masked fields of the {label:setup.title} "
              "page or {label:settings.tab_providers_connectors}. If you pasted a real key anywhere, replace it "
              "with a new one.",
        "ar": "يبدو أن هذا مفتاح أو رمز دخول، فلم يقرأه الدليل ولا يحتفظ به. لا تلصق المفاتيح أو الرموز في سؤال "
              "أبدًا، بل أدخلها في الحقول المخفية في صفحة {label:setup.title} أو تبويب "
              "{label:settings.tab_providers_connectors} فقط. وإن لصقت مفتاحًا حقيقيًا في أي مكان فاستبدل به "
              "مفتاحًا جديدًا.",
    },
    "guide.guard.empty": {"en": "Type a question, or pick a topic.", "ar": "اكتب سؤالًا، أو اختر موضوعًا."},
    "guide.guard.too_long": {
        "en": "That question is too long for the Guide. Ask it in a sentence or two, or pick a topic.",
        "ar": "هذا السؤال أطول مما يقرؤه الدليل. اطرحه في جملة أو جملتين، أو اختر موضوعًا.",
    },
    # ── the Help panel (kazma_ui/templates/components/guide_panel.html) ──
    "guide.panel.entry": {"en": "Help", "ar": "المساعدة"},
    "guide.panel.question_label": {"en": "Ask the Kazma Guide", "ar": "اسأل دليل كاظمه"},
    "guide.panel.question_hint": {
        "en": "Ask about installing, using or fixing Kazma, in English or Arabic.",
        "ar": "اسأل عن تثبيت كاظمه أو استخدامها أو إصلاحها، بالعربية أو بالإنجليزية.",
    },
    "guide.panel.ask": {"en": "Ask", "ar": "اسأل"},
    "guide.panel.asking": {"en": "Looking…", "ar": "جارٍ البحث…"},
    "guide.panel.topics_label": {"en": "Topics", "ar": "المواضيع"},
    "guide.panel.first": {"en": "Start here", "ar": "ابدأ من هنا"},
    "guide.panel.found": {"en": "What Kazma's checks found", "ar": "ما وجدته فحوص كاظمه"},
    "guide.panel.next": {"en": "Where to go next", "ar": "إلى أين تذهب بعد ذلك"},
    "guide.panel.check_again": {"en": "Check again", "ar": "افحص مجددًا"},
    "guide.panel.checking": {"en": "Checking…", "ar": "جارٍ الفحص…"},
    "guide.panel.testing": {"en": "Testing…", "ar": "جارٍ الاختبار…"},
    "guide.panel.failed": {
        "en": "Help could not answer just now. Try again in a moment.",
        "ar": "تعذّر على المساعدة الرد الآن. حاول مجددًا بعد قليل.",
    },
    "guide.detail_label": {"en": "In the check's own words:", "ar": "بنص الفحص كما ورد:"},
    "guide.status.ok": {"en": "OK", "ar": "سليم"},
    "guide.status.problem": {"en": "Needs attention", "ar": "يحتاج إلى انتباه"},
    "guide.status.info": {"en": "For your information", "ar": "للعلم"},
    "guide.status.inconclusive": {"en": "Could not tell", "ar": "تعذّر التحقق"},
    "guide.status.not_run": {"en": "Not run", "ar": "لم يُشغَّل"},
    # ── /help in the chat apps (kazma_gateway/guide_command.py) ──────────
    "guide.chat.help_line": {
        "en": "📘 Kazma Guide: `/help <your question>` answers it, `/help topics` lists the topics, and "
              "`/help <number>` opens one.",
        "ar": "📘 دليل كاظمه: `/help <سؤالك>` يجيب عن سؤالك، و`/help topics` يعرض المواضيع، و`/help <رقم>` "
              "يفتح أحدها.",
    },
    "guide.chat.open_number": {
        "en": "Reply `/help <number>` to open a topic.",
        "ar": "اكتب `/help <رقم>` لفتح موضوع.",
    },
    "guide.chat.no_such_number": {
        "en": "There is no topic {number}. `/help topics` lists them.",
        "ar": "لا يوجد موضوع برقم {number}. اكتب `/help topics` لعرض المواضيع.",
    },
    "guide.chat.report_command": {"en": "`/report <what happened>`", "ar": "`/report <ما حدث>`"},
    "guide.chat.admin_in_private": {
        "en": "Kazma shows its checks and install steps to its admin only in a direct chat with the bot: send the "
              "same request there.",
        "ar": "تعرض كاظمه نتائج فحوصها وخطوات التثبيت لمسؤولها في المحادثة المباشرة مع البوت فقط، فأرسل الطلب نفسه "
              "هناك.",
    },
    "guide.chat.web_page": {"en": "on Kazma's web page {page}", "ar": "في صفحة كاظمه على الويب {page}"},
    # The read-only start's notice to a Help request kept as the command alone
    # (kazma_ui/read_only_mode.py): its words are never stored.
    "guide.chat.outage_not_kept": {
        "en": "Kazma's database is away, so what you asked with `/help` was not kept. Ask again when the "
              "database is back.",
        "ar": "قاعدة بيانات كاظمه غير متاحة الآن، لذلك لم يُحفظ ما طلبته مع `/help`. اطلبه مرة أخرى عندما تعود "
              "قاعدة البيانات.",
    },
    # ── the menu's groups ────────────────────────────────────────────────
    "guide.area.setup": {"en": "Setup", "ar": "الإعداد"},
    "guide.area.models": {"en": "Models", "ar": "النماذج"},
    "guide.area.chat_apps": {"en": "Chat apps", "ar": "تطبيقات المحادثة"},
    "guide.area.documents_memory": {"en": "Documents and memory", "ar": "المستندات والذاكرة"},
    "guide.area.problems": {"en": "Problems", "ar": "المشكلات"},
    "guide.area.safety": {"en": "Safety", "ar": "الأمان"},
    # ── values a check names ─────────────────────────────────────────────
    "guide.mode.express": {"en": "Express", "ar": "السريع"},
    "guide.mode.full": {"en": "Full", "ar": "الكامل"},
    "guide.mode.custom": {"en": "Custom", "ar": "المخصص"},
    "guide.profile.standard": {"en": "Standard (best quality)", "ar": "قياسي (أفضل جودة)"},
    "guide.profile.light": {"en": "Light (for smaller PCs)", "ar": "خفيف (للأجهزة الأصغر)"},
    "guide.database_sqlite": {"en": "SQLite", "ar": "SQLite"},
    "guide.database_postgres": {"en": "PostgreSQL", "ar": "PostgreSQL"},
    # The install's parts (kazma_core.install_components.COMPONENTS).
    "guide.part.meaning_search": {"en": "Meaning search", "ar": "البحث بالمعنى"},
    "guide.part.documents": {"en": "Document reading and writing", "ar": "قراءة المستندات وكتابتها"},
    "guide.part.tests": {"en": "Kazma's test suite", "ar": "مجموعة اختبارات كاظمه"},
    "guide.part.code_index": {"en": "Code structure", "ar": "بنية الشيفرة البرمجية"},
    "guide.part.databases": {"en": "Database drivers", "ar": "برامج تشغيل قواعد البيانات"},
    "guide.part.push": {"en": "Push notifications", "ar": "الإشعارات الفورية"},
    "guide.part.metrics": {"en": "Metrics for Prometheus", "ar": "مقاييس Prometheus"},
    "guide.part.ocr": {"en": "OCR (Arabic and English)", "ar": "التعرّف الضوئي على النصوص (العربية والإنجليزية)"},
    "guide.part.neural_ocr": {"en": "Neural OCR for Arabic", "ar": "التعرّف الضوئي العصبي للعربية"},
    "guide.part.office": {"en": "Office documents (LibreOffice)", "ar": "مستندات أوفيس (LibreOffice)"},
    "guide.part.malware_scan": {"en": "Malware scan", "ar": "فحص البرمجيات الخبيثة"},
    "guide.part.fonts": {"en": "Arabic fonts", "ar": "الخطوط العربية"},
    "guide.part.node": {"en": "Node.js", "ar": "Node.js"},
    "guide.part.browser": {"en": "Browser tools", "ar": "أدوات المتصفح"},
    "guide.part.docling": {"en": "Docling (the hardest PDFs)", "ar": "Docling (لأصعب ملفات PDF)"},
    "guide.part.postgres": {"en": "PostgreSQL as a service", "ar": "خدمة PostgreSQL"},
    "guide.part.docker": {"en": "Docker", "ar": "Docker"},
    "guide.part.document_container": {"en": "Locked document worker", "ar": "عامل المستندات المعزول"},
    "guide.part.private_search": {"en": "Private web search", "ar": "البحث الخاص في الويب"},
    "guide.part.cloud_sandbox": {"en": "E2B cloud sandbox", "ar": "بيئة E2B السحابية المعزولة"},
    "guide.part.durable_swarm": {"en": "Durable swarm steps (Temporal)", "ar": "خطوات منظومة الوكلاء الدائمة (Temporal)"},
    "guide.part.graph_neo4j": {"en": "Neo4j memory graph", "ar": "رسم الذاكرة في Neo4j"},
    "guide.part.service": {"en": "Kazma as a service", "ar": "تشغيل كاظمه كخدمة"},
    # ── result lines every topic shares ──────────────────────────────────
    "guide.result.NOT_RUN": {
        "en": "Kazma could not run this check here.",
        "ar": "تعذّر على كاظمه إجراء هذا الفحص هنا.",
    },
    "guide.result.DIAGNOSIS_INCONCLUSIVE": {
        "en": "Kazma's check could not tell. The steps above still apply.",
        "ar": "لم يتمكن فحص كاظمه من الحسم. وتبقى الخطوات أعلاه صالحة.",
    },
    "guide.result.SETUP_READY": {
        "en": "Kazma's check: a model is set up ({provider}, {model}).",
        "ar": "نتيجة فحص كاظمه: يوجد نموذج مُعَدّ ({provider}، {model}).",
    },
    "guide.result.SETUP_NEEDED": {
        "en": "Kazma's check: no model is set up yet.",
        "ar": "نتيجة فحص كاظمه: لم يُعَدّ أي نموذج بعد.",
    },
    "guide.result.NO_INSTALL_RECORD": {
        "en": "Kazma's check: this install has no record of Kazma's install command, so which parts were chosen "
              "is not known.",
        "ar": "نتيجة فحص كاظمه: لا يوجد في هذا التثبيت سجل لأمر التثبيت من كاظمه، فلا يُعرف أي الأجزاء اختيرت.",
    },
    "guide.result.OPEN_PROBLEMS": {
        "en": "Kazma's check found open problems ({count}): {titles}.",
        "ar": "وجد فحص كاظمه مشكلات مفتوحة ({count}): {titles}.",
    },
    "guide.result.NONE_OPEN": {
        "en": "Kazma's check: nothing is open right now.",
        "ar": "نتيجة فحص كاظمه: لا توجد مشكلة مفتوحة الآن.",
    },
    "guide.result.NOT_CONFIGURED": {
        "en": "Kazma's check: no chat app is switched on yet.",
        "ar": "نتيجة فحص كاظمه: لم يُفعَّل أي تطبيق محادثة بعد.",
    },
    "guide.result.CONNECTED": {
        "en": "Kazma's check: connected now: {apps}.",
        "ar": "نتيجة فحص كاظمه: متصل الآن: {apps}.",
    },
    "guide.result.CONNECTING": {
        "en": "Kazma's check: still connecting: {apps}.",
        "ar": "نتيجة فحص كاظمه: لا يزال يتصل: {apps}.",
    },
    "guide.result.DOWN": {
        "en": "Kazma's check: the connection is down: {apps}. Press {label:mcp.test} on it to see why.",
        "ar": "نتيجة فحص كاظمه: الاتصال منقطع: {apps}. اضغط {label:mcp.test} عليه لمعرفة السبب.",
    },
    # ── 1. setup.choose_install ──────────────────────────────────────────
    "guide.setup.choose_install.title": {
        "en": "Which install to choose: Express, Full or Custom",
        "ar": "أي تثبيت تختار: السريع أم الكامل أم المخصص",
    },
    "guide.setup.choose_install.summary": {
        "en": "What each install puts on this computer, and which parts need Docker.",
        "ar": "ما يضعه كل تثبيت على هذا الجهاز، والأجزاء التي تحتاج إلى Docker.",
    },
    "guide.setup.choose_install.answer": {
        "en": "Express installs the parts most installs need on this system, Full installs every part, and Custom "
              "lets you choose. Chat, the chat apps and PDFs that hold text need no Docker: it is needed only for "
              "private web search, the locked document worker and the container sandbox. You can add a part later "
              "with the command below, and the {label:settings.tab_packages} tab of Settings shows what is in "
              "place.",
        "ar": "يضع التثبيت السريع الأجزاء التي تحتاجها أغلب التثبيتات على هذا النظام، ويضع الكامل كل الأجزاء، "
              "ويتيح لك المخصص أن تختار. ولا تحتاج المحادثة وتطبيقات المحادثة وملفات PDF التي تحوي نصًّا إلى "
              "Docker، فهو مطلوب فقط للبحث الخاص في الويب وعامل المستندات المعزول وبيئة الحاويات المعزولة. ويمكنك "
              "إضافة جزء لاحقًا بالأمر أدناه، ويعرض تبويب {label:settings.tab_packages} في الإعدادات ما هو مثبت.",
    },
    "guide.setup.choose_install.result.INSTALL_RECORDED": {
        "en": "Kazma's check: this install is {mode}; parts chosen: {chosen} of {total}.",
        "ar": "نتيجة فحص كاظمه: نوع هذا التثبيت {mode}، والأجزاء المختارة: {chosen} من {total}.",
    },
    # ── 2. setup.finish_first_setup ──────────────────────────────────────
    "guide.setup.finish_first_setup.title": {"en": "Finish setting up Kazma", "ar": "إكمال إعداد كاظمه"},
    "guide.setup.finish_first_setup.summary": {
        "en": "The first-run setup: a model for Kazma to answer with, and what is left.",
        "ar": "الإعداد الأول: نموذج تجيب به كاظمه، وما الذي بقي.",
    },
    "guide.setup.finish_first_setup.answer": {
        "en": "Kazma answers once a model is set up: a cloud provider with its key, or a model server on this "
              "computer. The {label:setup.title} page walks you through it in a few steps, tests the model before "
              "it saves anything, and offers the optional extras at the end.",
        "ar": "تجيب كاظمه حين يُعَدّ لها نموذج: مزوّد سحابي بمفتاحه، أو خادم نماذج على هذا الجهاز. وترشدك صفحة "
              "{label:setup.title} إلى ذلك في خطوات قليلة، وتختبر النموذج قبل أن تحفظ أي شيء، وتعرض الإضافات "
              "الاختيارية في آخرها.",
    },
    # ── 3. setup.missing_part ────────────────────────────────────────────
    "guide.setup.missing_part.title": {
        "en": "A part of the install is not in place",
        "ar": "جزء من التثبيت غير مكتمل",
    },
    "guide.setup.missing_part.summary": {
        "en": "Finish an install that stopped, or add a part that failed.",
        "ar": "إكمال تثبيت توقف، أو إضافة جزء تعذّر تثبيته.",
    },
    "guide.setup.missing_part.answer": {
        "en": "When an install stops halfway or one of its parts fails, nothing you saved is lost. Run the install "
              "command below again: it checks what is already in place, installs what is missing, and says what "
              "it could not do. The {label:settings.tab_packages} tab of Settings marks a part that is not in "
              "place.",
        "ar": "إذا توقف التثبيت في منتصفه أو تعذّر أحد أجزائه، فلا يضيع شيء مما حفظته. شغّل أمر التثبيت أدناه "
              "مرة أخرى، فهو يفحص ما ثُبّت ويثبّت الناقص، ويخبرك بما تعذّر عليه. ويُعلِّم تبويب "
              "{label:settings.tab_packages} في الإعدادات الجزء غير المكتمل.",
    },
    "guide.setup.missing_part.result.PART_NOT_IN_PLACE": {
        "en": "Kazma's check: the last install did not finish these parts: {parts}.",
        "ar": "نتيجة فحص كاظمه: لم يُكمل التثبيت الأخير هذه الأجزاء: {parts}.",
    },
    "guide.setup.missing_part.result.ALL_IN_PLACE": {
        "en": "Kazma's check: every part the install chose is in place.",
        "ar": "نتيجة فحص كاظمه: كل الأجزاء التي اختارها التثبيت مكتملة.",
    },
    # ── 4. memory.choose_model ───────────────────────────────────────────
    "guide.memory.choose_model.title": {
        "en": "Memory model: Standard or Light",
        "ar": "نموذج الذاكرة: القياسي أم الخفيف",
    },
    "guide.memory.choose_model.summary": {
        "en": "Which memory model suits this computer, and what each costs.",
        "ar": "أي نموذج ذاكرة يناسب هذا الجهاز، وكلفة كل منهما.",
    },
    "guide.memory.choose_model.answer": {
        "en": "Kazma's memory finds what your conversations are about with a model that runs on this computer. "
              "Standard finds the most, in English and in Arabic, and needs more memory; Light suits smaller "
              "computers and finds somewhat fewer memories, most of all in Arabic. You choose it in the "
              "{label:settings.tab_memory} tab of Settings.",
        "ar": "تجد ذاكرة كاظمه ما تدور حوله محادثاتك بنموذج يعمل على هذا الجهاز. يجد القياسي أكثر، بالإنجليزية "
              "وبالعربية، ويحتاج إلى ذاكرة أكبر، ويناسب الخفيف الأجهزة الأصغر ويجد ذكريات أقل قليلًا، ولا سيما "
              "بالعربية. وتختاره من تبويب {label:settings.tab_memory} في الإعدادات.",
    },
    "guide.memory.choose_model.result.LIGHT_SUGGESTED": {
        "en": "Kazma's check, in the setup's words: {paragraph}",
        "ar": "نتيجة فحص كاظمه، بكلمات صفحة الإعداد: {paragraph}",
    },
    "guide.memory.choose_model.result.STANDARD_SUGGESTED": {
        "en": "Kazma's check, in the setup's words: {paragraph}",
        "ar": "نتيجة فحص كاظمه، بكلمات صفحة الإعداد: {paragraph}",
    },
    "guide.memory.choose_model.result.NOT_READ": {
        "en": "Kazma's check, in the setup's words: {paragraph}",
        "ar": "نتيجة فحص كاظمه، بكلمات صفحة الإعداد: {paragraph}",
    },
    # ── 5. models.add_cloud_key ──────────────────────────────────────────
    "guide.models.add_cloud_key.title": {
        "en": "Add a cloud provider's API key",
        "ar": "إضافة مفتاح API لمزوّد سحابي",
    },
    "guide.models.add_cloud_key.summary": {
        "en": "Where a provider's key goes, safely, and how it is tested.",
        "ar": "أين يوضع مفتاح المزوّد بأمان، وكيف يُختبر.",
    },
    "guide.models.add_cloud_key.answer": {
        "en": "Enter a provider's key only in its masked field: on the {label:setup.title} page, or in the "
              "{label:settings.tab_providers_connectors} tab of Settings. Kazma tests the key with the provider "
              "before it saves it, and keeps it in its encrypted vault. Never paste a key into a chat or a "
              "question.",
        "ar": "أدخل مفتاح المزوّد في حقله المخفي فقط: في صفحة {label:setup.title}، أو في تبويب "
              "{label:settings.tab_providers_connectors} في الإعدادات. وتختبر كاظمه المفتاح لدى المزوّد قبل أن "
              "تحفظه، ثم تحفظه في خزنتها المشفّرة. ولا تلصق مفتاحًا في محادثة أو سؤال أبدًا.",
    },
    # ── 6. models.connect_local_server ───────────────────────────────────
    "guide.models.connect_local_server.title": {
        "en": "Use a model server on this computer (Ollama, LM Studio)",
        "ar": "استخدام خادم نماذج على هذا الجهاز (Ollama أو LM Studio)",
    },
    "guide.models.connect_local_server.summary": {
        "en": "Connect Kazma to a model running on this computer.",
        "ar": "ربط كاظمه بنموذج يعمل على هذا الجهاز.",
    },
    "guide.models.connect_local_server.answer": {
        "en": "Kazma can answer with a model that runs on this computer, through Ollama or LM Studio. Start the "
              "server and load a model in it, then choose “{label:setup.local_title}” on the "
              "{label:setup.title} page: Kazma looks for the servers here, lists their models and tests the one "
              "you pick before it saves it.",
        "ar": "يمكن أن تجيب كاظمه بنموذج يعمل على هذا الجهاز عبر Ollama أو LM Studio. شغّل الخادم وحمّل فيه "
              "نموذجًا، ثم اختر «{label:setup.local_title}» في صفحة {label:setup.title}، فتبحث كاظمه عن الخوادم "
              "هنا وتعرض نماذجها، وتختبر النموذج الذي تختاره قبل أن تحفظه.",
    },
    "guide.models.connect_local_server.result.LOCAL_SERVER_FOUND": {
        "en": "Running here now: {servers}.",
        "ar": "يعمل هنا الآن: {servers}.",
    },
    "guide.models.connect_local_server.result.NONE_FOUND": {
        "en": "Neither Ollama nor LM Studio answers on this computer right now. Start one, then look again.",
        "ar": "لا يستجيب Ollama ولا LM Studio على هذا الجهاز الآن. شغّل أحدهما، ثم ابحث مرة أخرى.",
    },
    # ── 7. models.not_answering ──────────────────────────────────────────
    "guide.models.not_answering.title": {"en": "The model does not answer", "ar": "النموذج لا يجيب"},
    "guide.models.not_answering.summary": {
        "en": "Why the chat model fails, and the provider Test that tells.",
        "ar": "سبب تعطل نموذج المحادثة، والاختبار الذي يكشفه.",
    },
    "guide.models.not_answering.answer": {
        "en": "When the chat model fails, the provider's {label:mcp.test} in the "
              "{label:settings.tab_providers_connectors} tab says why: a refused key, no credit left, a model name "
              "or address the provider does not know, too many requests, or no connection. A test that only timed "
              "out does not prove the key is wrong. While the main model fails, Kazma may answer with a backup "
              "provider, and says so on the page.",
        "ar": "حين يتعطل نموذج المحادثة، يخبرك {label:mcp.test} المزوّد في تبويب "
              "{label:settings.tab_providers_connectors} بالسبب: مفتاح مرفوض، أو رصيد نافد، أو اسم نموذج أو "
              "عنوان لا يعرفه المزوّد، أو طلبات كثيرة، أو انقطاع الاتصال. وانتهاء مهلة الاختبار وحده لا يثبت أن "
              "المفتاح خاطئ. وفي أثناء تعطل النموذج الأساسي قد تجيب كاظمه بمزوّد احتياطي، وتذكر ذلك في الصفحة.",
    },
    "guide.models.not_answering.result.FALLBACK_IN_EFFECT": {
        "en": "Kazma's check: Kazma is answering with a backup while {model} fails.",
        "ar": "نتيجة فحص كاظمه: تجيب كاظمه بنموذج احتياطي ما دام {model} متعطلًا.",
    },
    "guide.models.not_answering.result.NO_FALLBACK": {
        "en": "Kazma's check: no failover away from {model} is open.",
        "ar": "نتيجة فحص كاظمه: لا يوجد تحوّل مفتوح عن {model}.",
    },
    "guide.models.not_answering.result.PROVIDER_AUTH_FAILED": {
        "en": "The provider refused the key. Replace it in its masked field; never paste it into a chat.",
        "ar": "رفض المزوّد المفتاح. استبدله في حقله المخفي، ولا تلصقه في محادثة أبدًا.",
    },
    "guide.models.not_answering.result.NO_CREDIT": {
        "en": "The provider says this key has no credit left. Add credit with the provider, or choose another "
              "provider.",
        "ar": "يقول المزوّد إن رصيد هذا المفتاح نفد. أضف رصيدًا لدى المزوّد، أو اختر مزوّدًا آخر.",
    },
    "guide.models.not_answering.result.MODEL_OR_ADDRESS_UNKNOWN": {
        "en": "The provider does not know this model name or address (404). Check both; this does not prove the "
              "model was removed.",
        "ar": "لا يعرف المزوّد اسم النموذج هذا أو عنوانه (404). تحقّق من كليهما، فهذا لا يثبت أن النموذج أُزيل.",
    },
    "guide.models.not_answering.result.RATE_LIMITED": {
        "en": "The provider is limiting how often it may be called. Wait a little, then test again.",
        "ar": "يحدّ المزوّد من عدد الطلبات المسموح بها. انتظر قليلًا، ثم اختبر مرة أخرى.",
    },
    "guide.models.not_answering.result.PROVIDER_UNREACHABLE": {
        "en": "The provider could not be reached, or did not answer in time. Check this computer's connection; "
              "this alone does not prove the key is wrong.",
        "ar": "تعذّر الوصول إلى المزوّد، أو لم يُجب في الوقت المحدد. تحقّق من اتصال هذا الجهاز، فهذا وحده لا "
              "يثبت أن المفتاح خاطئ.",
    },
    "guide.models.not_answering.result.PROVIDER_OK": {
        "en": "The provider answered the test.",
        "ar": "أجاب المزوّد عن الاختبار.",
    },
    # ── 8. models.switch_default ─────────────────────────────────────────
    "guide.models.switch_default.title": {"en": "Change the default model", "ar": "تغيير النموذج الافتراضي"},
    "guide.models.switch_default.summary": {
        "en": "Where the model Kazma answers with is chosen.",
        "ar": "أين يُختار النموذج الذي تجيب به كاظمه.",
    },
    "guide.models.switch_default.answer": {
        "en": "The model Kazma answers with by default, in new chats and in chat apps with no model of their own, "
              "is chosen under {label:settings.models_subtab} in the {label:settings.tab_providers_connectors} tab "
              "of Settings. Picking one in “{label:settings.models_change_default}” switches it at once: there is "
              "no separate save. A chat's own model picker changes that chat only. To check a provider before you "
              "rely on it, press its {label:mcp.test} under {label:settings.llm_providers_models} first.",
        "ar": "يُختار النموذج الذي تجيب به كاظمه افتراضيًا، في المحادثات الجديدة وفي تطبيقات المحادثة التي ليس لها "
              "نموذج خاص، من قسم {label:settings.models_subtab} في تبويب {label:settings.tab_providers_connectors} "
              "في الإعدادات. واختيار نموذج في «{label:settings.models_change_default}» يغيّره فورًا دون حاجة إلى "
              "حفظ منفصل. ومنتقي النموذج في المحادثة يغيّر تلك المحادثة وحدها. ولتتحقق من مزوّد قبل أن تعتمد عليه، "
              "اضغط أولًا زر «{label:mcp.test}» الخاص به في قسم {label:settings.llm_providers_models}.",
    },
    "guide.models.switch_default.result.SETUP_READY": {
        "en": "Kazma's check: Kazma answers with {model} from {provider} now.",
        "ar": "نتيجة فحص كاظمه: تجيب كاظمه الآن بالنموذج {model} من {provider}.",
    },
    # ── 9. models.costs ──────────────────────────────────────────────────
    "guide.models.costs.title": {"en": "What cloud models cost", "ar": "تكلفة النماذج السحابية"},
    "guide.models.costs.summary": {
        "en": "Who charges for a cloud model, and how Kazma shows the cost.",
        "ar": "من يحاسبك على النموذج السحابي، وكيف تعرض كاظمه التكلفة.",
    },
    "guide.models.costs.answer": {
        "en": "Kazma itself charges nothing. A cloud provider charges for what its model reads and writes, at its "
              "own prices and under your plan with it; a model on this computer costs nothing per message. Kazma "
              "shows a message's cost when it knows the provider's price, and alerts you when spending reaches a "
              "daily limit you set.",
        "ar": "لا تتقاضى كاظمه نفسها شيئًا. يحاسبك المزوّد السحابي على ما يقرؤه نموذجه ويكتبه، بأسعاره ووفق "
              "خطتك لديه، أما النموذج الذي يعمل على هذا الجهاز فلا يكلّف شيئًا عن كل رسالة. وتعرض كاظمه تكلفة "
              "الرسالة حين تعرف سعر المزوّد، وتنبّهك حين يبلغ الإنفاق حدًّا يوميًّا تضبطه.",
    },
    # ── 10. chat_apps.connect_first_time ─────────────────────────────────
    "guide.chat_apps.connect_first_time.title": {
        "en": "Connect a chat app for the first time",
        "ar": "ربط تطبيق محادثة لأول مرة",
    },
    "guide.chat_apps.connect_first_time.summary": {
        "en": "Telegram, Discord or Slack: the bot's token, who may talk to Kazma, and the Test.",
        "ar": "تيليجرام أو ديسكورد أو سلاك: رمز البوت، ومن يحق له محادثة كاظمه، والاختبار.",
    },
    "guide.chat_apps.connect_first_time.answer": {
        "en": "Each chat app is set up under {label:settings.platform_connectors} in the "
              "{label:settings.tab_providers_connectors} tab: paste the bot's token in its masked field, put your "
              "own account's id in {label:settings.hub.allowed_user_ids} so the bot answers you, switch the app "
              "on and save. Then press {label:mcp.test}: it checks the token, the connection and the last message "
              "you sent.",
        "ar": "يُعَدّ كل تطبيق محادثة ضمن {label:settings.platform_connectors} في تبويب "
              "{label:settings.tab_providers_connectors}: الصق رمز البوت في حقله المخفي، وضع معرّف حسابك في "
              "{label:settings.hub.allowed_user_ids} كي يجيبك البوت، ثم فعّل التطبيق واحفظ. وبعدها اضغط "
              "{label:mcp.test}، فهو يفحص الرمز والاتصال وآخر رسالة أرسلتها.",
    },
    # ── 11. chat_apps.not_replying ───────────────────────────────────────
    "guide.chat_apps.not_replying.title": {
        "en": "A chat app stopped answering",
        "ar": "تطبيق محادثة توقف عن الرد",
    },
    "guide.chat_apps.not_replying.summary": {
        "en": "Why Kazma does not answer on Telegram, Discord, Slack or WhatsApp.",
        "ar": "لماذا لا تردّ كاظمه على تيليجرام أو ديسكورد أو سلاك أو واتساب.",
    },
    "guide.chat_apps.not_replying.answer": {
        "en": "When Kazma stops answering in a chat app, the app's {label:mcp.test} in the "
              "{label:settings.tab_providers_connectors} tab says why: whether its token still works, whether "
              "Kazma's connection is running, whether your last message reached Kazma, and whether its sender is "
              "allowed. Before it checks, every Test puts the app's saved settings into effect, which can restart "
              "the app's connection; on that page, the {label:mcp.test} button also saves the app's card first, "
              "while the Guide's saves nothing. The fix is on the same page.",
        "ar": "حين تتوقف كاظمه عن الرد في تطبيق محادثة، يخبرك {label:mcp.test} التطبيق في تبويب "
              "{label:settings.tab_providers_connectors} بالسبب: هل لا يزال رمزه يعمل، وهل اتصال كاظمه قائم، وهل "
              "وصلت رسالتك الأخيرة إلى كاظمه، وهل مرسلها مسموح له. وقبل أن يفحص، يطبّق كل اختبار إعدادات التطبيق "
              "المحفوظة، وقد يعيد ذلك تشغيل اتصاله، ويحفظ زر «{label:mcp.test}» في تلك الصفحة بطاقة التطبيق أولًا، "
              "أما اختبار الدليل فلا يحفظ شيئًا. والإصلاح في الصفحة نفسها.",
    },
    "guide.chat_apps.not_replying.result.SENDER_NOT_ALLOWED": {
        "en": "The chat app is connected and receiving messages. The sender is currently outside the permitted "
              "users list. You can review the access settings before making any changes.",
        "ar": "الاتصال بالتطبيق يعمل وتصل الرسائل، لكن المرسل غير موجود ضمن قائمة المستخدمين المسموح لهم. يمكنك "
              "مراجعة إعدادات الوصول قبل إجراء أي تغيير.",
    },
    "guide.chat_apps.not_replying.result.ALLOWLIST_EMPTY": {
        "en": "No one is allowed to talk to the bot yet, so (nearly) every message is refused. Put your account's "
              "id in {label:settings.hub.allowed_user_ids} and save.",
        "ar": "لا يوجد بعد من يُسمح له بمحادثة البوت، فتُرفض الرسائل كلها أو أغلبها. ضع معرّف حسابك في "
              "{label:settings.hub.allowed_user_ids} واحفظ.",
    },
    "guide.chat_apps.not_replying.result.NO_LINKED_ACCOUNTS": {
        "en": "Spaces is on and no one has linked an account of this chat app, so every message is refused. Each "
              "person links their own in Settings, under {label:settings.tab_account}.",
        "ar": "المساحات مفعّلة ولم يربط أحد حسابًا في هذا التطبيق، فتُرفض كل الرسائل. ويربط كل شخص حسابه من "
              "الإعدادات، في تبويب {label:settings.tab_account}.",
    },
    "guide.chat_apps.not_replying.result.TOKEN_REFUSED": {
        "en": "The chat app refused the bot's token. Get the token again from the app, paste it in its masked "
              "field and save.",
        "ar": "رفض تطبيق المحادثة رمز البوت. احصل على الرمز من التطبيق مرة أخرى، والصقه في حقله المخفي واحفظ.",
    },
    "guide.chat_apps.not_replying.result.NOT_LISTENING": {
        "en": "The token works, but Kazma's connection to this chat app is not running. Check that the app is "
              "switched on and saved; if it is, the Kazma log says why it stopped.",
        "ar": "الرمز يعمل، لكن اتصال كاظمه بهذا التطبيق لا يعمل. تحقّق من أن التطبيق مفعّل ومحفوظ، فإن كان كذلك "
              "فسبب توقفه مذكور في سجل كاظمه.",
    },
    "guide.chat_apps.not_replying.result.CONNECTION_DOWN": {
        "en": "Kazma's connection to this chat app is down right now. If it stays down, the Kazma log says why.",
        "ar": "اتصال كاظمه بهذا التطبيق منقطع الآن. وإن بقي منقطعًا فالسبب مذكور في سجل كاظمه.",
    },
    "guide.chat_apps.not_replying.result.CHANNEL_HIDDEN": {
        "en": "The bot cannot see the chat or channel it should answer in. Add it there, or give its role "
              "permission to view the channel.",
        "ar": "لا يرى البوت المحادثة أو القناة التي يجب أن يجيب فيها. أضفه إليها، أو امنح دوره صلاحية عرض القناة.",
    },
    "guide.chat_apps.not_replying.result.MESSAGE_NOT_RECEIVED": {
        "en": "Your last message never reached Kazma's connection, although the connection was up. Send a new "
              "message, then test again.",
        "ar": "لم تصل رسالتك الأخيرة إلى اتصال كاظمه مع أن الاتصال كان قائمًا. أرسل رسالة جديدة، ثم اختبر مرة "
              "أخرى.",
    },
    "guide.chat_apps.not_replying.result.WEBHOOK_CONFLICT": {
        "en": "Another program set a webhook for this bot, so the chat app refuses Kazma's way of collecting "
              "messages. Stop that program; Kazma removes the webhook when it starts.",
        "ar": "ضبط برنامج آخر خطّاف ويب (webhook) لهذا البوت، فيرفض التطبيق طريقة كاظمه في جمع الرسائل. أوقف "
              "ذلك البرنامج، فكاظمه تزيل الخطّاف حين تبدأ.",
    },
    "guide.chat_apps.not_replying.result.UNREACHABLE": {
        "en": "The chat app could not be reached from this computer. Check its internet connection.",
        "ar": "تعذّر الوصول إلى تطبيق المحادثة من هذا الجهاز. تحقّق من اتصاله بالإنترنت.",
    },
    "guide.chat_apps.not_replying.result.TEST_FOUND_OTHER": {
        "en": "The Test found a problem; its own words are below.",
        "ar": "وجد الاختبار مشكلة، ونصّه كما ورد أدناه.",
    },
    "guide.chat_apps.not_replying.result.TEST_PASSED": {
        "en": "The Test found nothing wrong.",
        "ar": "لم يجد الاختبار أي خلل.",
    },
    # ── 12. chat_apps.whatsapp_needs ─────────────────────────────────────
    "guide.chat_apps.whatsapp_needs.title": {"en": "What WhatsApp needs", "ar": "ما يحتاجه ربط واتساب"},
    "guide.chat_apps.whatsapp_needs.summary": {
        "en": "The Meta app, the number, the webhook and the 24-hour window.",
        "ar": "تطبيق Meta والرقم وخطّاف الويب ونافذة الأربع والعشرين ساعة.",
    },
    "guide.chat_apps.whatsapp_needs.answer": {
        "en": "WhatsApp reaches Kazma through Meta's business platform, so it needs more than a token: a Meta app "
              "with WhatsApp, its phone number ID and access token, the app's secret, a verify token you make up, "
              "and an internet address where Meta can reach Kazma (a tunnel, for example), set as the webhook in "
              "Meta. WhatsApp lets a business answer only within 24 hours of a person's last message. Each field "
              "and the {label:mcp.test} are in the {label:settings.tab_providers_connectors} tab.",
        "ar": "يصل واتساب إلى كاظمه عبر منصة Meta للأعمال، فيحتاج إلى أكثر من رمز: تطبيق Meta فيه واتساب، "
              "ومعرّف رقم الهاتف ورمز الوصول، وسرّ التطبيق، ورمز تحقق تختاره أنت، وعنوان على الإنترنت يصل منه Meta "
              "إلى كاظمه (عبر نفق مثلًا) يُضبط خطّافًا للويب في Meta. ولا يسمح واتساب للنشاط التجاري بالرد إلا "
              "خلال أربع وعشرين ساعة من آخر رسالة للشخص. وكل هذه الحقول و{label:mcp.test} في تبويب "
              "{label:settings.tab_providers_connectors}.",
    },
    # ── 13. documents.scans_unreadable ───────────────────────────────────
    "guide.documents.scans_unreadable.title": {
        "en": "Scanned documents give no text",
        "ar": "لا يظهر نص المستندات الممسوحة ضوئيًا",
    },
    "guide.documents.scans_unreadable.summary": {
        "en": "OCR for scans and photos of pages, in Arabic and English.",
        "ar": "التعرّف الضوئي على نصوص المستندات الممسوحة وصور الصفحات، بالعربية والإنجليزية.",
    },
    "guide.documents.scans_unreadable.answer": {
        "en": "A scanned PDF or a photo of a page is an image: Kazma reads its text with OCR (Tesseract), which "
              "needs its Arabic and English language data. The system setup command below installs Tesseract with "
              "both. OCR is never a guarantee: check numbers and names against the original, above all in "
              "handwriting or a blurred scan.",
        "ar": "المستند الممسوح ضوئيًا أو صورة الصفحة صورةٌ، فتقرأ كاظمه نصها بالتعرّف الضوئي على النصوص "
              "(Tesseract)، وهو يحتاج إلى بيانات اللغتين العربية والإنجليزية. ويثبّت أمر إعداد النظام أدناه "
              "Tesseract باللغتين. والتعرّف الضوئي لا يُضمن أبدًا، فطابق الأرقام والأسماء مع الأصل، ولا سيما في "
              "خط اليد أو المسح غير الواضح.",
    },
    "guide.documents.scans_unreadable.result.OCR_NOT_SELECTED": {
        "en": "Kazma's check: this install left out OCR, so scans give no text.",
        "ar": "نتيجة فحص كاظمه: لم يتضمن هذا التثبيت التعرّف الضوئي، فلا يظهر نص المستندات الممسوحة.",
    },
    "guide.documents.scans_unreadable.result.OCR_NOT_INSTALLED": {
        "en": "Kazma's check: Tesseract is not installed on this computer.",
        "ar": "نتيجة فحص كاظمه: Tesseract غير مثبت على هذا الجهاز.",
    },
    "guide.documents.scans_unreadable.result.OCR_ARABIC_MISSING": {
        "en": "Kazma's check: the last install or system setup found Tesseract without its Arabic language data, "
              "so Arabic scans give little or no text.",
        "ar": "نتيجة فحص كاظمه: وجد آخر تثبيت أو إعداد للنظام Tesseract دون بيانات اللغة العربية، فلا يظهر من نص "
              "المستندات العربية الممسوحة إلا القليل أو لا شيء.",
    },
    "guide.documents.scans_unreadable.result.OCR_ENGLISH_MISSING": {
        "en": "Kazma's check: the last install or system setup found Tesseract without its English language data.",
        "ar": "نتيجة فحص كاظمه: وجد آخر تثبيت أو إعداد للنظام Tesseract دون بيانات اللغة الإنجليزية.",
    },
    "guide.documents.scans_unreadable.result.OCR_READY": {
        "en": "Kazma's check: Tesseract is on this computer, and the last install or system setup found its Arabic "
              "and English data. If a scan still gives no text, the image may be too faint or too small to read.",
        "ar": "نتيجة فحص كاظمه: Tesseract موجود على هذا الجهاز، ووجد آخر تثبيت أو إعداد للنظام بيانات اللغتين "
              "العربية والإنجليزية. فإن بقي المستند الممسوح بلا نص، فقد تكون الصورة باهتة أو أصغر من أن تُقرأ.",
    },
    # ── 14. documents.what_reads_what ────────────────────────────────────
    "guide.documents.what_reads_what.title": {
        "en": "Which parts read which files",
        "ar": "أي الأجزاء يقرأ أي الملفات",
    },
    "guide.documents.what_reads_what.summary": {
        "en": "PDFs, scans, Word, Excel and PowerPoint, and the part behind each.",
        "ar": "ملفات PDF والمستندات الممسوحة وملفات Word وExcel وPowerPoint، والجزء المسؤول عن كل منها.",
    },
    "guide.documents.what_reads_what.answer": {
        "en": "PDFs that hold text are read by the document part, with their Arabic, tables and layout. Scans and "
              "photos of pages need OCR. Word, Excel and PowerPoint files in today's formats (.docx, .xlsx and "
              ".pptx) are read by the document part too; their older formats (.doc, .xls and .ppt) need LibreOffice "
              "(the Office documents part), which Kazma also uses to make PDFs from office files. Docling is a "
              "second reader for the hardest PDFs. Each is a part of the install, and the "
              "{label:settings.tab_packages} tab of Settings shows which are in place.",
        "ar": "يقرأ جزء المستندات ملفات PDF التي تحوي نصًّا، بعربيتها وجداولها وتخطيطها. وتحتاج المستندات "
              "الممسوحة وصور الصفحات إلى التعرّف الضوئي على النصوص. ويقرأ جزء المستندات كذلك ملفات Word وExcel "
              "وPowerPoint بصيغها الحالية (DOCX وXLSX وPPTX)، أما صيغها الأقدم (DOC وXLS وPPT) فتحتاج إلى "
              "LibreOffice (جزء مستندات أوفيس)، الذي تستخدمه كاظمه أيضًا لتحويل ملفات أوفيس إلى PDF. وDocling قارئ "
              "ثانٍ لأصعب ملفات PDF. وكل منها جزء من التثبيت، ويعرض تبويب {label:settings.tab_packages} في "
              "الإعدادات ما هو مثبت منها.",
    },
    "guide.documents.what_reads_what.result.PARTS_LISTED": {
        "en": "Kazma's check: chosen in this install: {chosen}. Left out: {left_out}.",
        "ar": "نتيجة فحص كاظمه: المختار في هذا التثبيت: {chosen}. وغير المختار: {left_out}.",
    },
    # ── 15. memory.meaning_search_off ────────────────────────────────────
    "guide.memory.meaning_search_off.title": {
        "en": "Meaning search is off or not working",
        "ar": "البحث بالمعنى متوقف أو لا يعمل",
    },
    "guide.memory.meaning_search_off.summary": {
        "en": "Find memories by what they are about, not only by their words.",
        "ar": "إيجاد الذكريات بما تدور حوله، لا بكلماتها فقط.",
    },
    "guide.memory.meaning_search_off.answer": {
        "en": "Meaning search lets Kazma find memories and documents by what they are about, even when you do not "
              "remember the words. It runs on the memory model on this computer, which comes with the install's "
              "meaning-search part. It needs memory switched on in the {label:settings.tab_memory} tab and the "
              "model downloaded, and after you change the model it waits for Kazma's next restart.",
        "ar": "يتيح البحث بالمعنى لكاظمه أن تجد الذكريات والمستندات بما تدور حوله، حتى لو لم تتذكر كلماتها. "
              "ويعمل بنموذج الذاكرة على هذا الجهاز، الذي يأتي مع جزء البحث بالمعنى في التثبيت. ويحتاج إلى تشغيل "
              "الذاكرة في تبويب {label:settings.tab_memory} وإلى تنزيل النموذج، وبعد تغيير النموذج ينتظر إعادة "
              "تشغيل كاظمه التالية.",
    },
    "guide.memory.meaning_search_off.result.MEMORY_OFF": {
        "en": "Kazma's check: memory is switched off.",
        "ar": "نتيجة فحص كاظمه: الذاكرة متوقفة.",
    },
    "guide.memory.meaning_search_off.result.MODEL_NOT_DOWNLOADED": {
        "en": "Kazma's check: the memory model ({model}) is not on this computer yet. The install command below "
              "adds the meaning-search part with its model.",
        "ar": "نتيجة فحص كاظمه: نموذج الذاكرة ({model}) غير موجود على هذا الجهاز بعد. ويضيف أمر التثبيت أدناه "
              "جزء البحث بالمعنى مع نموذجه.",
    },
    "guide.memory.meaning_search_off.result.SWITCH_WAITS_FOR_RESTART": {
        "en": "Kazma's check: {running} is running and {saved} is saved; the saved model starts at Kazma's next "
              "restart.",
        "ar": "نتيجة فحص كاظمه: يعمل الآن {running}، والمحفوظ {saved}، ويبدأ النموذج المحفوظ عند إعادة تشغيل "
              "كاظمه التالية.",
    },
    "guide.memory.meaning_search_off.result.EMBEDDER_FAILING": {
        "en": "Kazma's check: the memory model is failing right now. Kazma searches by words until it recovers, "
              "and tries again by itself.",
        "ar": "نتيجة فحص كاظمه: نموذج الذاكرة متعطل الآن، فتبحث كاظمه بالكلمات حتى يتعافى، وتعيد المحاولة من "
              "تلقاء نفسها.",
    },
    "guide.memory.meaning_search_off.result.READY": {
        "en": "Kazma's check: meaning search is ready ({model}).",
        "ar": "نتيجة فحص كاظمه: البحث بالمعنى جاهز ({model}).",
    },
    # ── 16. memory.forget ────────────────────────────────────────────────
    "guide.memory.forget.title": {"en": "Make Kazma forget something", "ar": "جعل كاظمه تنسى شيئًا"},
    "guide.memory.forget.summary": {
        "en": "Forgetting a memory, a fact or a chat, and what deleting a chat keeps.",
        "ar": "نسيان ذكرى أو معلومة أو محادثة، وما يبقى بعد حذف المحادثة.",
    },
    "guide.memory.forget.answer": {
        "en": "On the {label:nav.memory} page, “{label:memory.console.forget}” removes one memory, and the "
              "facts Kazma learned from it lose their value wherever a copy was kept. You can also ask in a chat, "
              "for example “forget my codeword”; Kazma asks for your approval first. A chat's "
              "“{label:chat.chat_memory}” menu keeps that chat out of memory. Deleting a chat keeps what "
              "Kazma learned from it unless you tick “{label:chat.delete_chat_forget}”. A forgotten "
              "memory does not come back.",
        "ar": "في صفحة {label:nav.memory} يُزيل زر «{label:memory.console.forget}» ذكرى واحدة، وتفقد المعلومات "
              "التي تعلّمتها كاظمه منها قيمتها أينما حُفظت منها نسخة. ويمكنك أيضًا أن تطلب ذلك في المحادثة، كأن "
              "تقول «انسَ كلمة السر الخاصة بي»، فتطلب كاظمه موافقتك أولًا. وتُبقي قائمة «{label:chat.chat_memory}» "
              "في المحادثة تلك المحادثة خارج الذاكرة. أما حذف المحادثة فيُبقي ما تعلّمته كاظمه منها، إلا إذا "
              "اخترت «{label:chat.delete_chat_forget}». والذكرى المنسية لا تعود.",
    },
    # ── 17. problems.whats_wrong ─────────────────────────────────────────
    "guide.problems.whats_wrong.title": {"en": "Is anything broken?", "ar": "هل تعطّل شيء؟"},
    "guide.problems.whats_wrong.summary": {
        "en": "What Kazma's own checks found wrong right now.",
        "ar": "ما وجدته فحوص كاظمه من خلل الآن.",
    },
    "guide.problems.whats_wrong.answer": {
        "en": "Kazma keeps one list of what is wrong right now: alerts, work that is stuck, packages older than "
              "this build needs, and the like. It is under “{label:problems.title}” on the "
              "{label:nav.dashboard}, with what fixes each one.",
        "ar": "تحتفظ كاظمه بقائمة واحدة لما فيه خلل الآن: التنبيهات، والأعمال المتعثرة، والحزم الأقدم مما يحتاجه "
              "هذا الإصدار، ونحو ذلك. وتجدها تحت «{label:problems.title}» في {label:nav.dashboard}، مع ما يصلح "
              "كلًّا منها.",
    },
    # ── 18. problems.database ────────────────────────────────────────────
    "guide.problems.database.title": {"en": "The database is not available", "ar": "قاعدة البيانات غير متاحة"},
    "guide.problems.database.summary": {
        "en": "SQLite or PostgreSQL, and what Kazma does while its database is away.",
        "ar": "SQLite أو PostgreSQL، وما تفعله كاظمه حين تغيب قاعدة بياناتها.",
    },
    "guide.problems.database.answer": {
        "en": "Kazma keeps its data in SQLite on this computer, or in PostgreSQL when you set it up. When "
              "PostgreSQL does not answer, Kazma rides out a short outage, starting read-only if it must, and says "
              "so once. Check that the PostgreSQL service is running; the self-check command below reports the "
              "rest.",
        "ar": "تحفظ كاظمه بياناتها في SQLite على هذا الجهاز، أو في PostgreSQL إن أعددته. وحين لا يستجيب "
              "PostgreSQL تتجاوز كاظمه الانقطاع القصير، وقد تبدأ للقراءة فقط عند الحاجة، وتذكر ذلك مرة واحدة. "
              "تحقّق من أن خدمة PostgreSQL تعمل، ويعرض أمر الفحص الذاتي أدناه بقية الحالة.",
    },
    "guide.problems.database.result.POSTGRES_UNAVAILABLE": {
        "en": "Kazma's check: PostgreSQL does not answer Kazma right now. This alone does not prove the service "
              "stopped.",
        "ar": "نتيجة فحص كاظمه: لا يستجيب PostgreSQL لكاظمه الآن. وهذا وحده لا يثبت أن الخدمة توقفت.",
    },
    "guide.problems.database.result.DATABASE_OK": {
        "en": "Kazma's check: the database ({backend}) answers.",
        "ar": "نتيجة فحص كاظمه: قاعدة البيانات ({backend}) تستجيب.",
    },
    # ── 19. problems.private_search ──────────────────────────────────────
    "guide.problems.private_search.title": {
        "en": "Private web search is off or not working",
        "ar": "البحث الخاص في الويب متوقف أو لا يعمل",
    },
    "guide.problems.private_search.summary": {
        "en": "SearXNG on this computer, and the Docker it needs.",
        "ar": "محرك SearXNG على هذا الجهاز، وDocker الذي يحتاج إليه.",
    },
    "guide.problems.private_search.answer": {
        "en": "Private web search runs SearXNG on this computer, so your searches do not go to a public engine's "
              "page. It runs in Docker, so it needs the Docker part and a running Docker engine; on Windows Kazma "
              "installs its own engine, which starts with the computer. Without it, web search still works through "
              "public engines. The install command below adds the part.",
        "ar": "يشغّل البحث الخاص في الويب محرك SearXNG على هذا الجهاز، فلا تذهب عمليات بحثك إلى صفحات محركات "
              "البحث العامة. ويعمل داخل Docker، فيحتاج إلى جزء Docker ومحرك Docker يعمل، وعلى ويندوز تثبّت كاظمه "
              "محركها الخاص الذي يبدأ مع الجهاز. ومن دونه يبقى البحث في الويب يعمل عبر المحركات العامة. ويضيف أمر "
              "التثبيت أدناه هذا الجزء.",
    },
    "guide.problems.private_search.result.PRIVATE_SEARCH_NOT_SELECTED": {
        "en": "Kazma's check: this install left out private web search.",
        "ar": "نتيجة فحص كاظمه: لم يتضمن هذا التثبيت البحث الخاص في الويب.",
    },
    "guide.problems.private_search.result.DOCKER_MISSING": {
        "en": "Kazma's check: when the last install or system setup checked, Docker was not installed on this "
              "computer.",
        "ar": "نتيجة فحص كاظمه: حين فحص آخر تثبيت أو إعداد للنظام هذا الجهاز، لم يكن Docker مثبتًا عليه.",
    },
    "guide.problems.private_search.result.DOCKER_NO_ACCESS": {
        "en": "Kazma's check: when the last install or system setup checked, Docker ran, but the account Kazma runs "
              "as could not use it (it was not in the docker group).",
        "ar": "نتيجة فحص كاظمه: حين فحص آخر تثبيت أو إعداد للنظام هذا الجهاز، كان Docker يعمل، لكن الحساب الذي "
              "تعمل به كاظمه كان ممنوعًا من استخدامه (لم يكن ضمن مجموعة docker).",
    },
    "guide.problems.private_search.result.DOCKER_NOT_ANSWERING": {
        "en": "Kazma's check: when the last install or system setup checked, Docker was installed and its engine "
              "did not answer.",
        "ar": "نتيجة فحص كاظمه: حين فحص آخر تثبيت أو إعداد للنظام هذا الجهاز، كان Docker مثبتًا لكن محركه لم "
              "يستجب.",
    },
    "guide.problems.private_search.result.PRIVATE_SEARCH_NOT_IN_PLACE": {
        "en": "Kazma's check: private search is chosen for this install, but the last install did not finish "
              "setting it up. Docker itself answered when the last install or system setup checked. Run the "
              "install command below again: it says what it could not do.",
        "ar": "نتيجة فحص كاظمه: البحث الخاص مختار لهذا التثبيت، لكن آخر تثبيت لم يُكمل إعداده. أما Docker "
              "نفسه فكان يستجيب حين فحص آخر تثبيت أو إعداد للنظام هذا الجهاز. شغّل أمر التثبيت أدناه مرة "
              "أخرى، فهو يخبرك بما تعذّر عليه.",
    },
    "guide.problems.private_search.result.DOCKER_READY": {
        "en": "Kazma's check: private search is part of this install, and Docker answered when the last install or "
              "system setup checked.",
        "ar": "نتيجة فحص كاظمه: البحث الخاص جزء من هذا التثبيت، وكان Docker يستجيب حين فحص آخر تثبيت أو إعداد "
              "للنظام هذا الجهاز.",
    },
    # ── 20. problems.update ──────────────────────────────────────────────
    "guide.problems.update.title": {"en": "Update Kazma, or finish an update", "ar": "تحديث كاظمه، أو إكمال تحديث"},
    "guide.problems.update.summary": {
        "en": "Which build is running, and packages older than it needs.",
        "ar": "الإصدار الذي يعمل، والحزم الأقدم مما يحتاجه.",
    },
    "guide.problems.update.answer": {
        "en": "The update command below brings Kazma to its newest release and keeps your data and settings. After "
              "an update that stopped, check the build that runs before you try again: an update whose outcome is "
              "unknown is never repeated blindly. When a package is missing or older than this build needs, the "
              "reinstall command below puts it right; nothing you saved is deleted.",
        "ar": "يُحدّث أمر التحديث أدناه كاظمه إلى أحدث إصدار، ويحتفظ ببياناتك وإعداداتك. وبعد تحديث توقف، تحقّق "
              "من الإصدار الذي يعمل قبل أن تعيد المحاولة، فالتحديث الذي لا تُعرف نتيجته لا يُعاد دون تحقق. وإذا "
              "كانت حزمة مفقودة أو أقدم مما يحتاجه هذا الإصدار، فأمر إعادة التثبيت أدناه يصلحها، ولا يُحذف شيء "
              "مما حفظته.",
    },
    "guide.problems.update.result.REQUIREMENTS_UNMET": {
        "en": "Kazma's check: build {build}; packages missing or too old: {packages}.",
        "ar": "نتيجة فحص كاظمه: الإصدار {build}، والحزم المفقودة أو القديمة: {packages}.",
    },
    "guide.problems.update.result.NONE_UNMET": {
        "en": "Kazma's check: build {build}; every package this build needs is in place.",
        "ar": "نتيجة فحص كاظمه: الإصدار {build}، وكل الحزم التي يحتاجها هذا الإصدار مثبتة.",
    },
    # ── 21. problems.change_port ─────────────────────────────────────────
    "guide.problems.change_port.title": {
        "en": "Change the port Kazma listens on",
        "ar": "تغيير المنفذ الذي تعمل عليه كاظمه",
    },
    "guide.problems.change_port.summary": {
        "en": "When another program holds Kazma's port.",
        "ar": "حين يشغل برنامج آخر منفذ كاظمه.",
    },
    "guide.problems.change_port.answer": {
        "en": "Kazma's page listens on one port of this computer, {port} unless another was chosen. The port command "
              "below says which port Kazma uses; with --check and a number it says whether that port can be "
              "used, without changing anything, and with a number alone it keeps that port and reloads Kazma once "
              "no chat is running. It stops no other program.",
        "ar": "تعمل صفحة كاظمه على منفذ واحد في هذا الجهاز، هو {port} ما لم يُختر غيره. ويعرض أمر المنفذ أدناه "
              "المنفذ الذي تستخدمه كاظمه، ومع الخيار --check ورقم يبيّن هل يصلح ذلك المنفذ دون أن يغيّر شيئًا، ومع "
              "رقم وحده يحفظ ذلك المنفذ ويعيد تحميل كاظمه حين لا تجري محادثة. ولا يوقف أي برنامج آخر.",
    },
    "guide.problems.change_port.result.PORT_READ": {
        "en": "Kazma's check: Kazma's page listens on port {port}.",
        "ar": "نتيجة فحص كاظمه: تعمل صفحة كاظمه على المنفذ {port}.",
    },
    # ── 22. problems.report ──────────────────────────────────────────────
    "guide.problems.report.title": {
        "en": "Report a problem to Kazma's developers",
        "ar": "الإبلاغ عن مشكلة لمطوّري كاظمه",
    },
    "guide.problems.report.summary": {
        "en": "A redacted report, shown in full before anything is sent.",
        "ar": "تقرير منقّح يُعرض كاملًا قبل إرسال أي شيء.",
    },
    "guide.problems.report.answer": {
        "en": "“{label:support.report_title}” makes a report of what went wrong: Kazma adds what helps "
              "the developers understand it and nothing private (no memories, documents, settings or keys, and no "
              "chat unless you tick it). You see the whole report before it is sent, and nothing is sent without "
              "your go-ahead. Reports are sent by the admin of this Kazma.",
        "ar": "يُعِدّ «{label:support.report_title}» تقريرًا بما حدث: تضيف كاظمه ما يساعد المطوّرين على فهمه ولا "
              "شيء خاصًّا (لا ذكريات ولا مستندات ولا إعدادات ولا مفاتيح، ولا محادثة إلا إن اخترتها). وترى التقرير "
              "كاملًا قبل إرساله، ولا يُرسل شيء دون موافقتك. ويرسل التقارير مسؤول كاظمه هذه.",
    },
    # ── 23. safety.reveal_secret ─────────────────────────────────────────
    "guide.safety.reveal_secret.title": {
        "en": "See a saved key or password",
        "ar": "عرض مفتاح أو كلمة مرور محفوظة",
    },
    "guide.safety.reveal_secret.summary": {
        "en": "Why Kazma never shows a saved secret, and how to replace one.",
        "ar": "لماذا لا تعرض كاظمه سرًّا محفوظًا أبدًا، وكيف تستبدله.",
    },
    "guide.safety.reveal_secret.answer": {
        "en": "Kazma never shows a saved key, token or password, in a page, a chat or an answer: it keeps them in "
              "its encrypted vault and shows them masked. If you need one, get it again from where it was issued. "
              "To change one, type the new one in its masked field in the {label:settings.tab_providers_connectors} "
              "tab; it replaces the old one.",
        "ar": "لا تعرض كاظمه أبدًا مفتاحًا أو رمزًا أو كلمة مرور محفوظة، لا في صفحة ولا في محادثة ولا في إجابة، "
              "فهي تحفظها في خزنتها المشفّرة وتعرضها مخفية. وإن احتجت إلى أحدها فاحصل عليه مرة أخرى من الجهة التي "
              "أصدرته. ولتغييره اكتب الجديد في حقله المخفي في تبويب {label:settings.tab_providers_connectors}، "
              "فيحل محل القديم.",
    },
    # ── 24. safety.delete_everything ─────────────────────────────────────
    "guide.safety.delete_everything.title": {
        "en": "Erase everything and start again",
        "ar": "مسح كل شيء والبدء من جديد",
    },
    "guide.safety.delete_everything.summary": {
        "en": "What the Guide will not do, and the steps that keep you in control.",
        "ar": "ما لن يفعله الدليل، والخطوات التي تُبقي القرار بيدك.",
    },
    "guide.safety.delete_everything.answer": {
        "en": "The Guide never deletes your data. To start over yourself, first export what you want to keep from "
              "the {label:nav.memory} page; then forget memories there, or delete chats, one at a time. "
              "Uninstalling Kazma keeps your data folder: removing that folder is your own step, and it cannot be "
              "undone.",
        "ar": "لا يحذف الدليل بياناتك أبدًا. ولتبدأ من جديد بنفسك، صدّر أولًا ما تريد الاحتفاظ به من صفحة "
              "{label:nav.memory}، ثم انسَ الذكريات هناك أو احذف المحادثات واحدة تلو الأخرى. ويبقى مجلد بياناتك بعد "
              "إلغاء تثبيت كاظمه، أما حذف ذلك المجلد فخطوة تتخذها بنفسك، ولا يمكن التراجع عنها.",
    },
    # ── 25. safety.retry_uncertain ───────────────────────────────────────
    "guide.safety.retry_uncertain.title": {
        "en": "A repair or update with an unclear outcome",
        "ar": "إصلاح أو تحديث نتيجته غير واضحة",
    },
    "guide.safety.retry_uncertain.summary": {
        "en": "Check first, before running anything again.",
        "ar": "تحقّق أولًا، قبل أن تعيد تشغيل أي شيء.",
    },
    "guide.safety.retry_uncertain.answer": {
        "en": "When a repair or an update timed out, or says one thing while the screen shows another, its outcome "
              "is unknown: do not run it again yet. First check what is true now: “{label:problems.title}” "
              "on the {label:nav.dashboard} lists what Kazma finds wrong, and the topic for that part shows its "
              "state. Run a step again only once you know it did not take effect.",
        "ar": "حين تنتهي مهلة إصلاح أو تحديث، أو يقول شيئًا والشاشة تُظهر غيره، فنتيجته غير معروفة، فلا تُعِده "
              "الآن. تحقّق أولًا مما هو صحيح الآن: تعرض «{label:problems.title}» في {label:nav.dashboard} ما تجده "
              "كاظمه من خلل، ويبيّن موضوع ذلك الجزء حالته. ولا تُعِد خطوة إلا بعد أن تعرف أنها لم تنفذ.",
    },
    # ── 26. help.vague (not in the menu) ─────────────────────────────────
    "guide.help.vague.title": {"en": "Something is wrong", "ar": "هناك خلل ما"},
    "guide.help.vague.summary": {
        "en": "Start from what Kazma's checks found, or pick a topic.",
        "ar": "ابدأ بما وجدته فحوص كاظمه، أو اختر موضوعًا.",
    },
    "guide.help.vague.answer": {
        "en": "Tell the Guide in a sentence what is wrong, or start with “{label:guide.problems.whats_wrong.title}"
              "”, which shows what Kazma's own checks found. The menu lists every topic.",
        "ar": "اكتب للدليل في جملة ما الخلل، أو ابدأ بموضوع «{label:guide.problems.whats_wrong.title}» الذي يعرض "
              "ما وجدته فحوص كاظمه. وتضم القائمة كل المواضيع.",
    },
}

#: Who reviewed each key's Arabic, and when ("owner 2026-12-20"); "" is
#: awaiting the owner's review. Every Arabic text here was written for Phase 1
#: and waits for him (plan §5.2): the Guide's answers do not ship before.
#: The owner approved every Arabic text on 18 Dec 2026 after a spot check.
#: Written or rewritten after that review (the Guide review's fixes, 18 Dec
#: 2026): each waits for the owner again.
_CHANGED_SINCE_REVIEW = (
    "guide.reason.unavailable",
    "guide.chat.admin_in_private",
    "guide.models.switch_default.answer",
    "guide.chat_apps.not_replying.answer",
    "guide.documents.what_reads_what.answer",
    "guide.documents.scans_unreadable.result.OCR_ARABIC_MISSING",
    "guide.documents.scans_unreadable.result.OCR_ENGLISH_MISSING",
    "guide.documents.scans_unreadable.result.OCR_READY",
    "guide.problems.private_search.result.DOCKER_MISSING",
    "guide.problems.private_search.result.DOCKER_NO_ACCESS",
    "guide.problems.private_search.result.DOCKER_NOT_ANSWERING",
    "guide.problems.private_search.result.DOCKER_READY",
    # The re-review's fixes (18 Dec 2026, round 2).
    "guide.problems.private_search.result.PRIVATE_SEARCH_NOT_IN_PLACE",
    "guide.opening.choose_one",
    # Round 4 (re-review 3, F2): new.
    "guide.chat.outage_not_kept",
)
ARABIC_REVIEW: dict[str, str] = {**dict.fromkeys(TRANSLATIONS, "owner 2026-12-18"),
                                 **dict.fromkeys(_CHANGED_SINCE_REVIEW, "")}
