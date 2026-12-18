"""``packages`` UI strings.

One slice of the translation catalog, extracted from the former
2,962-line ``kazma_ui/i18n.py`` (audit O5). Entries are verbatim;
``kazma_ui.i18n`` merges every slice back into ``TRANSLATIONS``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "packages.update.cannot_verify_stash": {
        "ar": "تعذّر التحقق من حفظ التعديلات",
        "en": "Cannot verify saved edits",
    },
    "packages.update.saved": {
        "ar": "حُفظت التعديلات في نسخة Git المؤقتة {oid}",
        "en": "Saved edits in stash {oid}",
    },
    "packages.update.apply": {
        "ar": "لاستعادة التعديلات في نسخة عمل نظيفة",
        "en": "Apply saved edits to a clean checkout",
    },
    "packages.update.retained": {
        "ar": "راجع النسخة المحفوظة {oid}",
        "en": "Check the retained stash {oid}",
    },
    "packages.update.restored": {
        "ar": "أُعيدت التعديلات المحلية",
        "en": "Local edits restored",
    },
    "packages.update.not_restored": {
        "ar": "تعذّر استرجاع التعديلات المحلية",
        "en": "Local edits were NOT reapplied",
    },
    "packages.update.conflicts": {
        "ar": "عالج التعارضات قبل تشغيل كاظمه",
        "en": "Resolve conflicts before starting Kazma",
    },
    "packages.update.cannot_verify_head": {
        "ar": "تعذّر التحقق من نسخة العمل الحالية (HEAD)",
        "en": "Cannot verify HEAD",
    },
    "packages.update.failed": {
        "ar": "فشل التحديث عبر Git",
        "en": "Git update failed",
    },
    "packages.update.back": {
        "ar": "عادت نسخة العمل إلى الإصدار {commit}",
        "en": "Checkout back at {commit}",
    },
    "packages.update.rollback_failed": {
        "ar": "تعذّر التراجع عبر Git",
        "en": "Git rollback failed",
    },
    "packages.update.incomplete": {
        "ar": "تعذّر إكمال التراجع. HEAD = {head}",
        "en": "Rollback incomplete. HEAD = {head}",
    },
    "packages.update.unknown_head": {
        "ar": "تعذّر إكمال التراجع وتحديد الإصدار الحالي (HEAD).",
        "en": "Rollback incomplete. HEAD is unknown.",
    },
    "packages.update.reset_help": {
        "ar": "افحص حالة الملفات باستخدام git status واحفظ تعديلاتك وعالج أقفال الملفات قبل إعادة الضبط.",
        "en": "Check git status, copy local edits and resolve file locks before resetting.",
    },
    "packages.update.packages_incomplete": {
        "ar": "قد يكون استبدال الحزم غير مكتمل",
        "en": "Packages may be half replaced",
    },
    "packages.update.stash_help": {
        "ar": "تُحفظ التعديلات المحلية على الملفات المتتبَّعة وغير المتتبَّعة تلقائيًا ثم تُستعاد بالمعرّف.",
        "en": "Local edits (tracked and untracked) are saved automatically and restored by ID.",
    },
    "packages.browser": {"en": "Browser libraries", "ar": "مكتبات المتصفح"},
    "packages.browser_hint": {
        "en": "Shipped with Kazma and served from this server, each pinned to the file its record names.",
        "ar": "تأتي مع كاظمه ويقدّمها هذا الخادم، وكل منها مثبّت على الملف الذي يسمّيه سجله.",
    },
    "packages.browser.changed": {
        "en": "A file is not the one recorded",
        "ar": "أحد الملفات ليس الملف المسجّل",
    },
    "packages.browser.purpose_alpine": {
        "en": "Makes every page respond: buttons, menus, forms",
        "ar": "يجعل كل صفحة تستجيب: الأزرار والقوائم والنماذج",
    },
    "packages.browser.purpose_codemirror": {
        "en": "The code editor in the Workspace",
        "ar": "محرر الشيفرة في مساحة العمل",
    },
    "packages.browser.purpose_cytoscape": {
        "en": "Draws the memory map",
        "ar": "يرسم خريطة الذاكرة",
    },
    "packages.browser.purpose_livekit": {
        "en": "Live voice conversations",
        "ar": "المحادثات الصوتية المباشرة",
    },
    "packages.browser.purpose_mermaid": {
        "en": "Draws the Swarm's diagrams",
        "ar": "يرسم مخططات السرب",
    },
    "packages.advisories": {
        "ar": "تنبيهات أمنية",
        "en": "Security advisories",
    },
    "packages.advisories_hint": {
        "ar": "ما وجده الفحص اليومي ضد الحزم المثبتة. يذكر كل منها هل صدر إصدار يصلحه، وما تفعله كاظمه في الأثناء.",
        "en": "What the daily check found against the installed packages. Each says whether a fixed version is released, and what Kazma does meanwhile.",
    },
    "packages.advisory.fixed_in": {
        "ar": "صدر إصلاح في {fixed}: حدّث كاظمه لتثبيته.",
        "en": "Fixed in {fixed}: update Kazma to install it.",
    },
    "packages.advisory.no_fix": {
        "ar": "لم يصدر إصدار يصلحها بعد. المثبت: {version}.",
        "en": "No fixed version released yet. Installed: {version}.",
    },
    "packages.advisory.meanwhile_through": {
        "ar": "في الأثناء: لا يستخدم كود كاظمه نفسها {package}؛ يأتي فقط عبر {parents}. يُعلمك الفحص اليومي يوم صدور إصلاح.",
        "en": "Meanwhile: Kazma's own code does not use {package}; it comes in only through {parents}. The daily check names the release that fixes it the day it is out.",
    },
    "packages.advisory.meanwhile_direct": {
        "ar": "في الأثناء: تستخدم كاظمه {package} مباشرة. يُعلمك الفحص اليومي يوم صدور إصلاح.",
        "en": "Meanwhile: Kazma uses {package} directly. The daily check names the release that fixes it the day it is out.",
    },
    "packages.advisory.meanwhile_watch": {
        "ar": "في الأثناء: يُعلمك الفحص اليومي يوم صدور إصلاح.",
        "en": "Meanwhile: the daily check names the release that fixes it the day it is out.",
    },
    "packages.advisory.resolved_no_fix": {
        "ar": "تُغلق عندما يصدر إصدار يصلحها ويُثبَّت.",
        "en": "It closes when a fixed version is released and installed.",
    },
    "packages.col_description": {
        "ar": "الوصف",
        "en": "Description",
    },
    "packages.col_package": {
        "ar": "الحزمة",
        "en": "Package",
    },
    "packages.col_version": {
        "ar": "الإصدار",
        "en": "Version",
    },
    "packages.complete_install": {
        "ar": "إكمال التثبيت",
        "en": "Complete install",
    },
    "packages.core_deps": {
        "ar": "التبعيات الأساسية",
        "en": "Core Dependencies",
    },
    "packages.db_backend": {
        "ar": "خلفية قاعدة البيانات النشطة",
        "en": "Active DB backend",
    },
    "packages.db_postgres": {
        "ar": "Postgres (متعدد النسخ)",
        "en": "Postgres (multi-replica)",
    },
    "packages.db_sqlite": {
        "ar": "SQLite (عقدة محلية واحدة)",
        "en": "SQLite (local single-node)",
    },
    "packages.extra.convert.desc": {
        "ar": "تحويل WeasyPrint. يحتاج خطوط النظام.",
        "en": "WeasyPrint conversion. Needs OS fonts.",
    },
    "packages.extra.convert.title": {
        "ar": "HTML/Markdown ← PDF",
        "en": "HTML/Markdown → PDF",
    },
    "packages.extra.database.desc": {
        "ar": "مشغّلات MySQL/Mongo لمهارة عميل قاعدة البيانات.",
        "en": "MySQL/Mongo drivers for database_client skill.",
    },
    "packages.extra.database.title": {
        "ar": "مشغّلات قواعد بيانات إضافية",
        "en": "Extra DB drivers",
    },
    "packages.extra.dev.desc": {
        "ar": "أدوات التطوير — اختبار (pytest) وفحص (ruff) وأنواع (mypy) وخطافات Git (pre-commit).",
        "en": "Development tools — testing (pytest), linting (ruff), type checking (mypy), git hooks (pre-commit).",
    },
    "packages.extra.dev.title": {
        "ar": "التطوير",
        "en": "Development",
    },
    "packages.extra.docling.desc": {
        "ar": "استخراج Docling المحلي لملفات PDF الصعبة بعد PyMuPDF. اختياري.",
        "en": "Local Docling extract for hard PDFs after PyMuPDF. Optional; skip if unused.",
    },
    "packages.extra.docling.title": {
        "ar": "إنقاذ PDF عبر Docling",
        "en": "Docling PDF salvage",
    },
    "packages.extra.document.desc": {
        "ar": "توليد PDF/DOCX/XLSX لمهارة توليد المستندات.",
        "en": "PDF/DOCX/XLSX generation for document_generator skill.",
    },
    "packages.extra.document.title": {
        "ar": "توليد المستندات",
        "en": "Document generation",
    },
    "packages.extra.document_platform.desc": {
        "ar": "تحليل وتنقيح وعرض (PyMuPDF + PDFium) مع إضافات المستند/OCR/التحويل.",
        "en": "Parse/redact/render (PyMuPDF + PDFium) plus document/ocr/convert extras.",
    },
    "packages.extra.document_platform.title": {
        "ar": "محركات ذكاء المستندات",
        "en": "Document Intelligence engines",
    },
    "packages.extra.durable.desc": {
        "ar": "تشغيل السرب عبر Temporal: لكل تشغيل هوية وسجل دائمان، والتشغيل الذي انهار يُسجَّل بنتيجة غير "
              "معروفة ولا يُعاد تشغيله أبداً. يحتاج KAZMA_TEMPORAL_HOST. الافتراضي داخل العملية.",
        "en": "Temporal-wrapped swarm runs: each run gets a durable identity and history, and a crashed run is "
              "recorded as an unknown outcome, never run again. Needs KAZMA_TEMPORAL_HOST. Default is in-process.",
    },
    "packages.extra.durable.title": {
        "ar": "سرب Temporal الدائم",
        "en": "Temporal durable swarm",
    },
    "packages.extra.neo4j.desc": {
        "ar": "مشغّل Neo4j، لحفظ رسم الذاكرة البياني في Neo4j (الإعدادات ← الذاكرة ← مخزن الرسم البياني). بدونه يبقى الرسم البياني في SQLite.",
        "en": "The Neo4j driver, for keeping the memory graph in Neo4j (Settings → Memory → Graph store). Without it the graph stays in SQLite.",
    },
    "packages.extra.neo4j.title": {
        "ar": "مخزن الرسم البياني Neo4j",
        "en": "Neo4j graph store",
    },
    "packages.extra.index.desc": {
        "ar": "قواعد tree-sitter لـ codebase_search. البحث بالتعبير النمطي يعمل بدون هذه الإضافة.",
        "en": "tree-sitter grammars for codebase_search. Regex fallback works without this extra.",
    },
    "packages.extra.index.title": {
        "ar": "فهرس الشيفرة",
        "en": "Codebase index",
    },
    "packages.extra.observability.desc": {
        "ar": "تصدير مقاييس Prometheus لمراقبة الإنتاج.",
        "en": "Prometheus metrics export for production monitoring.",
    },
    "packages.extra.observability.title": {
        "ar": "المراقبة",
        "en": "Observability",
    },
    "packages.extra.ocr.desc": {
        "ar": "Tesseract للمستندات الممسوحة، والمحرك العصبي للعربية والأرقام الهندية (ثم ثبّت نماذجه: python scripts/ocr_models.py install). ثبّت tesseract-ocr على النظام أيضاً.",
        "en": "Tesseract OCR for scanned documents, and the neural OCR engine for Arabic and Arabic-Indic digits (then install its models: python scripts/ocr_models.py install). Also install system tesseract-ocr.",
    },
    "packages.extra.ocr.title": {
        "ar": "التعرّف الضوئي",
        "en": "OCR",
    },
    "packages.extra.postgres.desc": {
        "ar": "حالة مشتركة متعددة النسخ: ConfigStore والجلسات ومهام السرب ونقاط تحقق LangGraph على Postgres.",
        "en": "Multi-replica shared state: ConfigStore, sessions, swarm tasks, LangGraph checkpoints on Postgres.",
    },
    "packages.extra.postgres.title": {
        "ar": "Postgres (متعدد النسخ)",
        "en": "Postgres (multi-replica)",
    },
    "packages.extra.push.desc": {
        "ar": "pywebpush لإشعارات اكتمال الدورة. تتعطل الميزة تلقائياً إن غابت الحزمة.",
        "en": "pywebpush for turn-complete notifications. Feature self-disables if missing.",
    },
    "packages.extra.push.title": {
        "ar": "إشعارات الويب",
        "en": "Web Push",
    },
    "packages.extra.rag.desc": {
        "ar": "ذاكرة V2: تضمينات sentence-transformers + متجهات sqlite-vec محلية. chromadb اختياري قديم وليس مطلوباً لـ V2.",
        "en": "V2 cognitive memory: sentence-transformers embeddings + sqlite-vec local vectors. chromadb is optional legacy, not required for V2.",
    },
    "packages.extra.rag.title": {
        "ar": "الذاكرة وRAG",
        "en": "Memory & RAG",
    },
    "packages.extra.sandbox.desc": {
        "ar": "تنفيذ بايثون في Firecracker عبر E2B. يحتاج E2B_API_KEY. الافتراضي يبقى التنفيذ المحلي.",
        "en": "Firecracker python_exec via E2B. Needs E2B_API_KEY. Default remains local exec.",
    },
    "packages.extra.sandbox.title": {
        "ar": "عزل E2B",
        "en": "E2B sandbox",
    },
    "packages.extra.test.desc": {
        "ar": "تبعيات الاختبار (أخف من dev). تشمل pytest و pytest-timeout.",
        "en": "Test-specific dependencies (lighter than dev). Includes pytest + pytest-timeout.",
    },
    "packages.extra.test.title": {
        "ar": "اختبار",
        "en": "Test",
    },
    "packages.extra.tui.desc": {
        "ar": "واجهة الطرفية (Textual) مع نص ثنائي الاتجاه (python-bidi).",
        "en": "Terminal dashboard UI (Textual) with RTL/bidirectional text (python-bidi).",
    },
    "packages.extra.tui.title": {
        "ar": "لوحة TUI",
        "en": "TUI dashboard",
    },
    "packages.extra.web.desc": {
        "ar": "أتمتة المتصفح عبر Playwright لصفحات JavaScript.",
        "en": "Browser automation via Playwright for JS-heavy pages.",
    },
    "packages.extra.web.title": {
        "ar": "أتمتة المتصفح",
        "en": "Browser automation",
    },
    "packages.extras_active": {
        "ar": "إضافات نشطة",
        "en": "Extras Active",
    },
    "packages.extras_missing": {
        "ar": "مفقودة",
        "en": "Missing",
    },
    "packages.install_all_desc": {
        "ar": "لتثبيت كل أجزاء كاظمه (نمط الكامل، ومنه Docker وPostgreSQL)، شغّل أحد هذين في مجلد "
              "التثبيت (الثاني على Windows). يضيف ولا يزيل شيئًا، ويكمل من حيث توقف:",
        "en": "To install every part of Kazma (the Full install, Docker and PostgreSQL among them), run "
              "one of these in the install folder (the second on Windows). It adds, removes nothing, and "
              "continues where it stopped:",
    },
    # The install `kazma setup install` recorded (Express, Full or Custom).
    "packages.mode_express": {"ar": "السريع", "en": "Express"},
    "packages.mode_full": {"ar": "الكامل", "en": "Full"},
    "packages.mode_custom": {"ar": "المخصّص", "en": "Custom"},
    "packages.installed_as.zero": {
        "ar": "ثُبّتت كاظمه بنمط {mode} في {date}: {chosen} من دون أجزاء.",
        "en": "Installed as {mode} on {date}: {chosen} of 0 parts.",
    },
    "packages.installed_as.one": {
        "ar": "ثُبّتت كاظمه بنمط {mode} في {date}: {chosen} من جزء واحد.",
        "en": "Installed as {mode} on {date}: {chosen} of 1 part.",
    },
    "packages.installed_as.two": {
        "ar": "ثُبّتت كاظمه بنمط {mode} في {date}: {chosen} من جزأين.",
        "en": "Installed as {mode} on {date}: {chosen} of 2 parts.",
    },
    "packages.installed_as.few": {
        "ar": "ثُبّتت كاظمه بنمط {mode} في {date}: {chosen} من {n} أجزاء.",
        "en": "Installed as {mode} on {date}: {chosen} of {n} parts.",
    },
    "packages.installed_as.many": {
        "ar": "ثُبّتت كاظمه بنمط {mode} في {date}: {chosen} من {n} جزءًا.",
        "en": "Installed as {mode} on {date}: {chosen} of {n} parts.",
    },
    "packages.installed_as.other": {
        "ar": "ثُبّتت كاظمه بنمط {mode} في {date}: {chosen} من {n} جزء.",
        "en": "Installed as {mode} on {date}: {chosen} of {n} parts.",
    },
    "packages.not_chosen_badge": {"ar": "غير مختار", "en": "Not chosen"},
    "packages.new_in_express": {
        "ar": "صار نمط Express يشمل أيضًا، بعد هذا التثبيت:",
        "en": "Express now also includes, since this install:",
    },
    "packages.new_in_express_run": {
        "ar": "أضفها بالأمر",
        "en": "Add them with",
    },
    "packages.not_in_place": {
        "ar": "لم يكتمل تثبيت هذه الأجزاء التي اختارها التثبيت:",
        "en": "Chosen in this install and not in place:",
    },
    "packages.not_in_place_run": {
        "ar": "لإكمالها، شغّل",
        "en": "To finish them, run",
    },
    "packages.part_not_in_place_badge": {"ar": "الجزء غير مكتمل", "en": "Part not in place"},
    "packages.part_not_in_place_hint": {
        "ar": "حزم بايثون هنا، لكن هذا الجزء لم يكتمل:",
        "en": "Its Python packages are here, but this part is not in place:",
    },
    "packages.not_chosen_hint": {
        "ar": "تُرك خارج هذا التثبيت. لإضافته:",
        "en": "Left out of this install. To add it:",
    },
    "packages.install_all_title": {
        "ar": "تثبيت الكل",
        "en": "Install Everything",
    },
    "packages.install_btn": {
        "ar": "تثبيت",
        "en": "Install",
    },
    "packages.installed": {
        "ar": "حزمة مثبتة",
        "en": "packages installed",
    },
    "packages.installed_badge": {
        "ar": "مثبتة",
        "en": "Installed",
    },
    "packages.installing": {
        "ar": "جارٍ التثبيت…",
        "en": "Installing…",
    },
    "packages.layer.auto_store": {
        "ar": "تخزين تلقائي",
        "en": "Auto-store",
    },
    "packages.layer.consolidation": {
        "ar": "الموحّد",
        "en": "Consolidator",
    },
    "packages.layer.embedder": {
        "ar": "المضمّن",
        "en": "Embedder",
    },
    # The rows memory.health reports (V2): the V1 layer names they kept
    # (L1 Chroma, L2 Graph...) labelled facts, memories, procedures and
    # entities until 2026-10-17.
    "packages.layer.layer_l1": {
        "ar": "الحقائق",
        "en": "Facts",
    },
    "packages.layer.layer_l2": {
        "ar": "ذكريات المحادثات",
        "en": "Conversation memories",
    },
    "packages.layer.layer_l3": {
        "ar": "الإجراءات وقائمة المهام",
        "en": "Procedures and task queue",
    },
    "packages.layer.layer_l4": {
        "ar": "الكيانات",
        "en": "Entities",
    },
    "packages.layer.per_turn_retrieval": {
        "ar": "RAG لكل دورة",
        "en": "Per-turn RAG",
    },
    "packages.layer.vector_memory": {
        "ar": "محرك الذاكرة",
        "en": "Memory engine",
    },
    "packages.memory_hint": {
        "ar": "للبحث بالمعنى في الذاكرة ثبّت جزء البحث بالمعنى:",
        "en": "For recall by meaning, install the meaning-search part:",
    },
    "packages.memory_issues": {
        "ar": "مشاكل الذاكرة",
        "en": "Memory issues",
    },
    "packages.memory_stack": {
        "ar": "مكوّن الذاكرة (مباشر)",
        "en": "Memory stack (live)",
    },
    "packages.missing_badge": {
        "ar": "مفقودة",
        "en": "Missing",
    },
    "packages.no_match": {
        "ar": "لا توجد حزم مطابقة",
        "en": "No matching packages",
    },
    "packages.optional_deps": {
        "ar": "التبعيات الاختيارية",
        "en": "Optional Dependencies",
    },
    "packages.optional_deps_hint": {
        "ar": "الإضافات مرتبة حسب الأولوية. Memory & RAG أولاً — ثبّتها لمتجهات L1/L4.",
        "en": "Extras are sorted by priority. Memory & RAG is first — install it for L1/L4 vectors.",
    },
    "packages.partial_badge": {
        "ar": "جزئي",
        "en": "Partial",
    },
    "packages.search_ph": {
        "ar": "ابحث في الحزم…",
        "en": "Search packages…",
    },
    "packages.title": {
        "ar": "الحزم والتبعيات",
        "en": "Packages & Dependencies",
    },
    "packages.missing": {
        "ar": "مفقود",
        "en": "missing",
    },
    "packages.status_ACTIVE": {
        "ar": "نشط",
        "en": "ACTIVE",
    },
    "packages.status_DEGRADED": {
        "ar": "متدهور",
        "en": "DEGRADED",
    },
    "packages.status_INSTALLING": {
        "ar": "قيد التثبيت",
        "en": "INSTALLING",
    },
    "packages.status_DEMO": {
        "ar": "تجريبي",
        "en": "DEMO",
    },
    "packages.status_UNKNOWN": {
        "ar": "غير معروف",
        "en": "UNKNOWN",
    },
    "packages.copy": {
        "ar": "نسخ",
        "en": "Copy",
    },
    "skills.ui.enter_repo": {
        "ar": "أدخل owner/repo أو رابط GitHub",
        "en": "Enter owner/repo or a GitHub URL",
    },
    "skills.ui.installed": {
        "ar": "ثُبّتت المهارة",
        "en": "Skill installed",
    },
    "skills.ui.install_failed_error": {
        "ar": "فشل التثبيت: {error}",
        "en": "Install failed: {error}",
    },
    "skills.ui.install_failed": {
        "ar": "فشل التثبيت",
        "en": "Install failed",
    },
    "skills.ui.toggle_failed": {
        "ar": "تعذّر تبديل المهارة",
        "en": "Failed to toggle skill",
    },
    "skills.ui.uninstall_title": {
        "ar": "إلغاء تثبيت المهارة",
        "en": "Uninstall skill",
    },
    "skills.ui.uninstall_message": {
        "ar": "إلغاء تثبيت هذه المهارة؟ لا يمكن التراجع عن ذلك.",
        "en": "Uninstall this skill? This cannot be undone.",
    },
    "skills.ui.uninstall": {
        "ar": "إلغاء التثبيت",
        "en": "Uninstall",
    },
    "skills.ui.nothing_uninstalled": {
        "ar": "لم يُلغَ تثبيت أي شيء: {reason}",
        "en": "Nothing was uninstalled: {reason}",
    },
    "skills.ui.no_answer": {
        "ar": "لا رد",
        "en": "no answer",
    },
    "skills.ui.uninstalled": {
        "ar": "أُلغي تثبيت المهارة",
        "en": "Skill uninstalled",
    },
    "skills.ui.uninstall_failed": {
        "ar": "فشل إلغاء التثبيت",
        "en": "Failed to uninstall",
    },
    "skills.ui.uninstall_failed_error": {
        "ar": "فشل إلغاء التثبيت: {error}",
        "en": "Failed to uninstall: {error}",
    },
    "skills.ui.enabled": {
        "ar": "شُغّلت المهارة",
        "en": "Skill enabled",
    },
    "skills.ui.disabled": {
        "ar": "أُوقفت المهارة",
        "en": "Skill disabled",
    },
}
