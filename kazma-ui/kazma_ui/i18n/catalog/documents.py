"""``documents`` UI strings (the /documents page).

One slice of the translation catalog; ``kazma_ui.i18n`` merges every slice
into ``TRANSLATIONS``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "documents.policy_restart_required": {
        "en": "Some saved settings need a service restart.",
        "ar": "تحتاج بعض الإعدادات المحفوظة إلى إعادة تشغيل الخدمة.",
    },
    "documents.choose_file": {"en": "Choose file", "ar": "اختيار ملف"},
    "documents.library_pick": {
        "ar": "اختر مكتبة…",
        "en": "Choose a library…",
    },
    "documents.library_new": {
        "ar": "مكتبة جديدة…",
        "en": "New library…",
    },
    "documents.add_to_library": {
        "ar": "أضف إلى المكتبة",
        "en": "Add to library",
    },
    "documents.library_new_title": {
        "ar": "مكتبة جديدة",
        "en": "New library",
    },
    "documents.library_new_prompt": {
        "ar": "اسم المكتبة التي سيُضاف إليها هذا المستند:",
        "en": "Name of the library to add this document to:",
    },
    "documents.library_added.zero": {
        "ar": "لم يُضف أي مقطع إلى «{library}».",
        "en": "Added {n} passages to “{library}”.",
    },
    "documents.library_added.one": {
        "ar": "أُضيف مقطع واحد إلى «{library}».",
        "en": "Added 1 passage to “{library}”.",
    },
    "documents.library_added.two": {
        "ar": "أُضيف مقطعان إلى «{library}».",
        "en": "Added {n} passages to “{library}”.",
    },
    "documents.library_added.few": {
        "ar": "أُضيفت {n} مقاطع إلى «{library}».",
        "en": "Added {n} passages to “{library}”.",
    },
    "documents.library_added.many": {
        "ar": "أُضيف {n} مقطعًا إلى «{library}».",
        "en": "Added {n} passages to “{library}”.",
    },
    "documents.library_added.other": {
        "ar": "أُضيف {n} مقطع إلى «{library}».",
        "en": "Added {n} passages to “{library}”.",
    },
    "documents.library_failed": {
        "ar": "تعذّرت الإضافة إلى المكتبة: {error}",
        "en": "Could not add it to the library: {error}",
    },
    "documents.library_none": {
        "ar": "لا توجد مكتبات بعد — اختر «مكتبة جديدة…».",
        "en": "No libraries yet — choose “New library…”.",
    },
    "documents.intro": {
        "ar": "ارفع مستندًا؛ يوضع في الحجر ويُتحقق منه ويُحلَّل في عملية منفصلة ثم يُتاح بمعرّف معتم. المعالجة دائمة وتصمد أمام إعادة التشغيل.",
        "en": "Upload a document; it is quarantined, validated, parsed out-of-process, and made available by opaque ID. Processing is durable and restart-safe.",
    },
    "documents.upload_region": {
        "ar": "رفع مستند",
        "en": "Upload document",
    },
    "documents.drop_hint": {
        "ar": "أفلت ملفًا هنا أو اضغط للاختيار",
        "en": "Drop a file here or click to choose",
    },
    "documents.uploading": {
        "ar": "جارٍ الرفع…",
        "en": "Uploading…",
    },
    "documents.force_ocr": {
        "ar": "فرض التعرّف الضوئي على هذا الرفع",
        "en": "Force OCR on this upload",
    },
    "documents.library": {
        "ar": "المكتبة",
        "en": "Library",
    },
    "documents.no_documents": {
        "ar": "لا توجد مستندات بعد.",
        "en": "No documents yet.",
    },
    "documents.audit_load_failed": {
        "ar": "تعذّر تحميل سجل التدقيق.",
        "en": "The audit history could not be loaded.",
    },
    # Moving one's own document between one's own space and a shared one
    # (Spaces S2-12).
    "documents.share_with": {"en": "Share with…", "ar": "مشاركة مع…"},
    "documents.share": {"en": "Share", "ar": "مشاركة"},
    "documents.share_title": {"en": "Share this document with {space}?", "ar": "مشاركة هذا المستند مع {space}؟"},
    "documents.share_confirm": {
        "en": "Everyone in that space will see it and can use it. It leaves your own space.",
        "ar": "سيراه كل من في تلك المساحة ويستطيع استخدامه. ويغادر مساحتك الخاصة.",
    },
    "documents.shared_done": {"en": "Shared with {space}.", "ar": "شوركت مع {space}."},
    "documents.take_out": {"en": "Take out", "ar": "إخراج"},
    "documents.take_out_hint": {
        "en": "Take your document back to your own space.",
        "ar": "أعد مستندك إلى مساحتك الخاصة.",
    },
    "documents.take_out_title": {"en": "Take this document out of {space}?", "ar": "إخراج هذا المستند من {space}؟"},
    "documents.take_out_confirm": {
        "en": "It goes back to your own space. The shared space keeps a line saying you took it out.",
        "ar": "يعود إلى مساحتك الخاصة. وتحتفظ المساحة المشتركة بسطر يذكر أنك أخرجته.",
    },
    "documents.taken_out_done": {"en": "Taken out to your own space.", "ar": "أُخرج إلى مساحتك الخاصة."},
    "documents.taken_out_title": {"en": "Taken out", "ar": "ما أُخرج"},
    "documents.taken_out_line": {"en": "taken out by {name} on {when}", "ar": "أخرجه {name} في {when}"},
    "documents.move_err.failed": {"en": "The document could not be moved.", "ar": "تعذّر نقل المستند."},
    "documents.move_err.not_movable": {
        "en": "Only your own document can be moved.",
        "ar": "لا يُنقل إلا مستندك أنت.",
    },
    "documents.move_err.move_in_progress": {
        "en": "This document is already being moved. Try again in a moment.",
        "ar": "يجري نقل هذا المستند الآن. حاول مجددًا بعد قليل.",
    },
    "documents.move_err.more_than_one_version": {
        "en": "This document has earlier versions, and a move would leave them behind, so it cannot be moved "
              "yet. Keep it where it is, or upload its current file in the other space.",
        "ar": "لهذا المستند نسخ سابقة، والنقل سيتركها خلفه، لذا لا يمكن نقله بعد. أبقِه في مكانه، أو ارفع ملفه "
              "الحالي في المساحة الأخرى.",
    },
    "documents.move_err.not_yours": {"en": "That is not yours to move there.", "ar": "ليس لك أن تنقله إلى هناك."},
    "documents.move_err.not_between_own_and_shared": {
        "en": "A document moves between your own space and a shared space you are in.",
        "ar": "ينتقل المستند بين مساحتك الخاصة ومساحة مشتركة أنت عضو فيها.",
    },
    "documents.move_err.identity_unavailable": {
        "en": "Accounts cannot be read right now. Try again.",
        "ar": "تتعذّر قراءة الحسابات الآن. حاول مجددًا.",
    },
    "documents.move_err.spaces_off": {
        "en": "Documents move between spaces once Spaces is on.",
        "ar": "تنتقل المستندات بين المساحات بعد تشغيل المساحات.",
    },
    "documents.delete_title": {
        "ar": "حذف هذا المستند / أرشفته",
        "en": "Delete / archive this document",
    },
    "documents.delete_hint": {
        "ar": "الحذف يؤرشف المستند (حذف مرن). تُزال النسخ المفهرسة، وتُستعاد مساحة الملف لاحقًا عند التنظيف.",
        "en": "Delete archives the document (soft-delete). Indexed copies are removed; file bytes are reclaimed later by GC.",
    },
    "documents.select_hint": {
        "ar": "اختر مستندًا لفحص محتواه وإصداراته ومهامه.",
        "en": "Select a document to inspect its content, versions, and jobs.",
    },
    "documents.delete_archive": {
        "ar": "حذف / أرشفة",
        "en": "Delete / Archive",
    },
    "documents.convert": {
        "ar": "تحويل",
        "en": "Convert",
    },
    "documents.no_renderer": {
        "ar": "لا يتوفر محرك عرض",
        "en": "No renderer engine available",
    },
    "documents.pdf_tools": {
        "ar": "أدوات PDF",
        "en": "PDF tools",
    },
    "documents.pdf_info": {
        "ar": "معلومات PDF",
        "en": "PDF info",
    },
    "documents.no_pdf_engine": {
        "ar": "لا يتوفر محرك PDF",
        "en": "No PDF engine available",
    },
    "documents.from": {
        "ar": "من",
        "en": "from",
    },
    "documents.to": {
        "ar": "إلى",
        "en": "to",
    },
    "documents.split": {
        "ar": "تقسيم",
        "en": "Split",
    },
    "documents.redact": {
        "ar": "تنقيح",
        "en": "Redact",
    },
    "documents.artifacts": {
        "ar": "المخرجات",
        "en": "Artifacts",
    },
    "documents.content_preview": {
        "ar": "معاينة المحتوى",
        "en": "Content preview",
    },
    "documents.pages_n.zero": {
        "ar": "لا صفحات",
        "en": "{n} pages",
    },
    "documents.pages_n.one": {
        "ar": "صفحة واحدة",
        "en": "1 page",
    },
    "documents.pages_n.two": {
        "ar": "صفحتان",
        "en": "{n} pages",
    },
    "documents.pages_n.few": {
        "ar": "{n} صفحات",
        "en": "{n} pages",
    },
    "documents.pages_n.many": {
        "ar": "{n} صفحة",
        "en": "{n} pages",
    },
    "documents.pages_n.other": {
        "ar": "{n} صفحة",
        "en": "{n} pages",
    },
    "documents.empty": {
        "ar": "(فارغ)",
        "en": "(empty)",
    },
    "documents.not_ready": {
        "ar": "غير جاهز — ما زالت المعالجة جارية.",
        "en": "Not ready — still processing.",
    },
    "documents.versions": {
        "ar": "الإصدارات",
        "en": "Versions",
    },
    "documents.jobs": {
        "ar": "المهام والتشخيص",
        "en": "Jobs & diagnostics",
    },
    "documents.events": {
        "ar": "الأحداث",
        "en": "Events",
    },
    "documents.capabilities": {
        "ar": "القدرات",
        "en": "Capabilities",
    },
    "documents.worker": {
        "ar": "العامل:",
        "en": "Worker:",
    },
    "documents.worker_running": {
        "ar": "يعمل",
        "en": "running",
    },
    "documents.worker_stopped": {
        "ar": "متوقف",
        "en": "stopped",
    },
    "documents.ocr": {
        "ar": "التعرّف الضوئي:",
        "en": "OCR:",
    },
    "documents.operations": {
        "ar": "العمليات",
        "en": "Operations",
    },
    "documents.status": {
        "ar": "الحالة:",
        "en": "status:",
    },
    "documents.queue_depth": {
        "ar": "عمق الطابور:",
        "en": "Queue depth:",
    },
    "documents.active_leases": {
        "ar": "الحجوزات النشطة:",
        "en": "Active leases:",
    },
    "documents.retry_waiting": {
        "ar": "بانتظار إعادة المحاولة:",
        "en": "Retry waiting:",
    },
    "documents.dead_letters": {
        "ar": "المتوقفة نهائيًا:",
        "en": "Dead letters:",
    },
    "documents.oldest_age": {
        "ar": "أقدم عمر (ث):",
        "en": "Oldest age (s):",
    },
    "documents.backlog": {
        "ar": "المتراكم:",
        "en": "Backlog:",
    },
    "documents.storage_logical": {
        "ar": "التخزين: المنطقي",
        "en": "Storage: logical",
    },
    "documents.storage_physical": {
        "ar": "· الفعلي",
        "en": "· physical",
    },
    "documents.storage_dedup": {
        "ar": "· إزالة التكرار",
        "en": "· dedup",
    },
    "documents.quota": {
        "ar": "الحصة:",
        "en": "Quota:",
    },
    "documents.storage_status": {
        "ar": "التخزين:",
        "en": "storage:",
    },
    "documents.jobs_backend": {
        "ar": "المهام: {backend}",
        "en": "jobs: {backend}",
    },
    "documents.multi_replica": {
        "ar": "متعدد النسخ",
        "en": "multi-replica",
    },
    "documents.single_node": {
        "ar": "عقدة واحدة",
        "en": "single-node",
    },
    "documents.run_gc": {
        "ar": "تشغيل تنظيف المساحة…",
        "en": "Run garbage collection…",
    },
    "documents.working": {
        "ar": "جارٍ العمل…",
        "en": "Working…",
    },
    "documents.reclaimed": {
        "ar": "استُعيد",
        "en": "reclaimed",
    },
    "documents.blobs": {
        "ar": "كتلة",
        "en": "blob(s)",
    },
    "documents.audit_history": {
        "ar": "سجل التدقيق",
        "en": "Audit history",
    },
    "documents.no_audit": {
        "ar": "لا أحداث تدقيق بعد.",
        "en": "No audit events yet.",
    },
    "documents.download": {
        "ar": "تنزيل",
        "en": "Download",
    },
    "documents.state_received": {
        "ar": "مُستلم",
        "en": "received",
    },
    "documents.state_quarantined": {
        "ar": "في الحجر",
        "en": "quarantined",
    },
    "documents.state_validating": {
        "ar": "قيد التحقق",
        "en": "validating",
    },
    "documents.state_ready_to_parse": {
        "ar": "جاهز للتحليل",
        "en": "ready to parse",
    },
    "documents.state_ocr_required": {
        "ar": "يحتاج تعرّفًا ضوئيًا",
        "en": "ocr required",
    },
    "documents.state_parsing": {
        "ar": "قيد التحليل",
        "en": "parsing",
    },
    "documents.state_ocr_running": {
        "ar": "تعرّف ضوئي جارٍ",
        "en": "ocr running",
    },
    "documents.state_normalizing": {
        "ar": "قيد التوحيد",
        "en": "normalizing",
    },
    "documents.state_indexing": {
        "ar": "قيد الفهرسة",
        "en": "indexing",
    },
    "documents.state_verifying": {
        "ar": "قيد التحقق النهائي",
        "en": "verifying",
    },
    "documents.state_ready": {
        "ar": "جاهز",
        "en": "ready",
    },
    "documents.state_retry_wait": {
        "ar": "بانتظار إعادة المحاولة",
        "en": "retry wait",
    },
    "documents.state_rejected": {
        "ar": "مرفوض",
        "en": "rejected",
    },
    "documents.state_cancelled": {
        "ar": "ملغى",
        "en": "cancelled",
    },
    "documents.state_dead_letter": {
        "ar": "متوقف نهائيًا",
        "en": "dead letter",
    },
    "documents.state_unknown": {
        "ar": "غير معروف",
        "en": "unknown",
    },
    "documents.state_needs_reprocessing": {
        "ar": "يحتاج إلى إعادة المعالجة",
        "en": "needs reprocessing",
    },
    "documents.reprocess_hint": {
        "ar": "تعذّر إثبات النص المستخرج الذي جعله جاهزًا، فلن يُعرض. اضغط «إعادة المحاولة» لمعالجته من جديد من الملف الأصلي المحفوظ.",
        "en": "The parse that made it ready cannot be proven, so it is not shown. Press Retry to process it again from the stored original.",
    },
    "documents.source_not_stored": {
        "ar": "الملف الأصلي غير محفوظ، فلا يمكن معالجته من جديد. ارفع المستند مرة أخرى.",
        "en": "The original file is not stored, so it cannot be processed again. Upload the document again.",
    },
    "documents.cap_ready": {
        "ar": "جاهز",
        "en": "ready",
    },
    "documents.cap_degraded": {
        "ar": "متدهور",
        "en": "degraded",
    },
    "documents.cap_unavailable": {
        "ar": "غير متاح",
        "en": "unavailable",
    },
    "documents.cap_ok": {
        "ar": "سليم",
        "en": "ok",
    },
    "documents.cap_blocked": {
        "ar": "محجوب",
        "en": "blocked",
    },
    "documents.cap_critical": {
        "ar": "حرج",
        "en": "critical",
    },
    "documents.js.failed_to_load_documents": {
        "ar": "تعذّر تحميل المستندات",
        "en": "Failed to load documents",
    },
    "documents.js.admin_privileges_required_to_run": {
        "ar": "يتطلب تنظيف المساحة صلاحيات المسؤول",
        "en": "Admin privileges required to run garbage collection",
    },
    "documents.js.garbage_collection_dry_run_failed": {
        "ar": "فشلت التجربة المسبقة لتنظيف المساحة",
        "en": "Garbage-collection dry-run failed",
    },
    "documents.js.nothing_to_reclaim_the_store": {
        "ar": "لا شيء لاستعادته — المخزن نظيف بالفعل",
        "en": "Nothing to reclaim — the store is already clean",
    },
    "documents.js.run_garbage_collection": {
        "ar": "تشغيل تنظيف المساحة؟",
        "en": "Run garbage collection?",
    },
    "documents.js.run_gc": {
        "ar": "تشغيل التنظيف",
        "en": "Run GC",
    },
    "documents.js.garbage_collection_failed": {
        "ar": "فشل تنظيف المساحة",
        "en": "Garbage collection failed",
    },
    "documents.js.garbage_collection_error": {
        "ar": "خطأ في تنظيف المساحة",
        "en": "Garbage collection error",
    },
    "documents.js.uploaded_processing_started": {
        "ar": "رُفع — بدأت المعالجة",
        "en": "Uploaded — processing started",
    },
    "documents.js.failed_to_load_document": {
        "ar": "تعذّر تحميل المستند",
        "en": "Failed to load document",
    },
    "documents.js.failed_to_load_events": {
        "ar": "تعذّر تحميل الأحداث",
        "en": "Failed to load events",
    },
    "documents.js.cancellation_requested": {
        "ar": "طُلب الإلغاء",
        "en": "Cancellation requested",
    },
    "documents.js.cancel_failed": {
        "ar": "فشل الإلغاء",
        "en": "Cancel failed",
    },
    "documents.js.retry_enqueued": {
        "ar": "أُضيفت إعادة المحاولة إلى الطابور",
        "en": "Retry enqueued",
    },
    "documents.js.job_not_found": {
        "ar": "لم يُعثر على مهمة المستند هذه.",
        "en": "That document job was not found.",
    },
    "documents.js.retry_failed": {
        "ar": "فشلت إعادة المحاولة",
        "en": "Retry failed",
    },
    "documents.js.choose_a_target_format": {
        "ar": "اختر صيغة الهدف",
        "en": "Choose a target format",
    },
    "documents.js.convert_failed": {
        "ar": "فشل التحويل",
        "en": "Convert failed",
    },
    "documents.js.pdf_info_failed": {
        "ar": "تعذّر جلب معلومات PDF",
        "en": "PDF info failed",
    },
    "documents.js.pdf_info_loaded": {
        "ar": "حُمّلت معلومات PDF",
        "en": "PDF info loaded",
    },
    "documents.js.split_failed": {
        "ar": "فشل التقسيم",
        "en": "Split failed",
    },
    "documents.js.redact_document": {
        "ar": "تنقيح المستند",
        "en": "Redact document",
    },
    "documents.js.enter_at_least_one_term": {
        "ar": "أدخل مصطلحًا واحدًا على الأقل",
        "en": "Enter at least one term",
    },
    "documents.js.confirm_redaction": {
        "ar": "تأكيد التنقيح",
        "en": "Confirm redaction",
    },
    "documents.js.redaction_failed": {
        "ar": "فشل التنقيح",
        "en": "Redaction failed",
    },
    "documents.js.delete_archive_document": {
        "ar": "حذف المستند / أرشفته؟",
        "en": "Delete / archive document?",
    },
    "documents.js.document_archived_soft_deleted": {
        "ar": "أُرشف المستند (حذف مرن)",
        "en": "Document archived (soft-deleted)",
    },
    "documents.js.delete_failed_network": {
        "ar": "فشل الحذف (الشبكة)",
        "en": "Delete failed (network)",
    },
    "documents.js.gc_confirm.zero": {
        "ar": "لم تجد التجربة المسبقة شيئًا للحذف (نحو {size} قابلة للاستعادة). لا يُزال أبدًا محتوى مُشار إليه ولا الإصدارات الحالية. هل تتابع؟",
        "en": "Dry-run found {n} items to delete (~{size} reclaimable). Referenced content and current versions are never removed. Proceed?",
    },
    "documents.js.gc_confirm.one": {
        "ar": "وجدت التجربة المسبقة عنصرًا واحدًا للحذف (نحو {size} قابلة للاستعادة). لا يُزال أبدًا محتوى مُشار إليه ولا الإصدارات الحالية. هل تتابع؟",
        "en": "Dry-run found 1 item to delete (~{size} reclaimable). Referenced content and current versions are never removed. Proceed?",
    },
    "documents.js.gc_confirm.two": {
        "ar": "وجدت التجربة المسبقة عنصرين للحذف (نحو {size} قابلة للاستعادة). لا يُزال أبدًا محتوى مُشار إليه ولا الإصدارات الحالية. هل تتابع؟",
        "en": "Dry-run found {n} items to delete (~{size} reclaimable). Referenced content and current versions are never removed. Proceed?",
    },
    "documents.js.gc_confirm.few": {
        "ar": "وجدت التجربة المسبقة {n} عناصر للحذف (نحو {size} قابلة للاستعادة). لا يُزال أبدًا محتوى مُشار إليه ولا الإصدارات الحالية. هل تتابع؟",
        "en": "Dry-run found {n} items to delete (~{size} reclaimable). Referenced content and current versions are never removed. Proceed?",
    },
    "documents.js.gc_confirm.many": {
        "ar": "وجدت التجربة المسبقة {n} عنصرًا للحذف (نحو {size} قابلة للاستعادة). لا يُزال أبدًا محتوى مُشار إليه ولا الإصدارات الحالية. هل تتابع؟",
        "en": "Dry-run found {n} items to delete (~{size} reclaimable). Referenced content and current versions are never removed. Proceed?",
    },
    "documents.js.gc_confirm.other": {
        "ar": "وجدت التجربة المسبقة {n} عنصر للحذف (نحو {size} قابلة للاستعادة). لا يُزال أبدًا محتوى مُشار إليه ولا الإصدارات الحالية. هل تتابع؟",
        "en": "Dry-run found {n} items to delete (~{size} reclaimable). Referenced content and current versions are never removed. Proceed?",
    },
    "documents.js.gc_done.zero": {
        "ar": "لم يستعد التنظيف أي كتلة، {size}",
        "en": "GC reclaimed {n} blobs, {size}",
    },
    "documents.js.gc_done.one": {
        "ar": "استعاد التنظيف كتلة واحدة، {size}",
        "en": "GC reclaimed 1 blob, {size}",
    },
    "documents.js.gc_done.two": {
        "ar": "استعاد التنظيف كتلتين، {size}",
        "en": "GC reclaimed {n} blobs, {size}",
    },
    "documents.js.gc_done.few": {
        "ar": "استعاد التنظيف {n} كتل، {size}",
        "en": "GC reclaimed {n} blobs, {size}",
    },
    "documents.js.gc_done.many": {
        "ar": "استعاد التنظيف {n} كتلة، {size}",
        "en": "GC reclaimed {n} blobs, {size}",
    },
    "documents.js.gc_done.other": {
        "ar": "استعاد التنظيف {n} كتلة، {size}",
        "en": "GC reclaimed {n} blobs, {size}",
    },
    "documents.js.upload_not_authed": {
        "ar": "فشل الرفع: غير مصادَق (أعد تسجيل الدخول / اضبط السر)",
        "en": "Upload failed: not authenticated (re-login / set secret)",
    },
    "documents.js.upload_http": {
        "ar": "فشل الرفع (HTTP {status})",
        "en": "Upload failed (HTTP {status})",
    },
    "documents.js.not_authed": {
        "ar": "غير مصادَق — أعد تسجيل الدخول أو تحقّق من KAZMA_SECRET",
        "en": "Not authenticated — re-login or check KAZMA_SECRET",
    },
    "documents.js.upload_failed_msg": {
        "ar": "فشل الرفع: {error}",
        "en": "Upload failed: {error}",
    },
    "documents.js.upload_failed_network": {
        "ar": "فشل الرفع (الشبكة)",
        "en": "Upload failed (network)",
    },
    "documents.js.artifact_ready": {
        "ar": "{label} — المخرج جاهز",
        "en": "{label} — artifact ready",
    },
    "documents.js.split_label": {
        "ar": "التقسيم",
        "en": "Split",
    },
    "documents.js.redaction_label": {
        "ar": "التنقيح",
        "en": "Redaction",
    },
    "documents.js.op_complete": {
        "ar": "اكتمل {label}",
        "en": "{label} complete",
    },
    "documents.js.redact_prompt": {
        "ar": "أدخل المصطلحات المراد تنقيحها (مفصولة بفواصل). ينشئ التنقيح مخرجًا جديدًا غير قابل للتعديل. ملفات PDF المختلطة (صور/متجهات) تُرفض احتياطًا.",
        "en": "Enter terms to redact (comma-separated). Redaction creates a new immutable artifact. Mixed image/vector PDFs fail closed and are refused.",
    },
    "documents.js.redact_ph": {
        "ar": "مثل رقم الحساب أو رقم الهوية",
        "en": "e.g. account number, SSN",
    },
    "documents.js.redact_confirm.zero": {
        "ar": "تنقيح المصطلحات فعليًا؟ ينتج هذا مخرجًا جديدًا متحققًا منه بشكل مستقل وغير قابل للتعديل، ولا يغيّر الأصل.",
        "en": "Physically redact {n} terms? This produces a new, independently-verified immutable artifact and cannot alter the original.",
    },
    "documents.js.redact_confirm.one": {
        "ar": "تنقيح مصطلح واحد فعليًا؟ ينتج هذا مخرجًا جديدًا متحققًا منه بشكل مستقل وغير قابل للتعديل، ولا يغيّر الأصل.",
        "en": "Physically redact 1 term? This produces a new, independently-verified immutable artifact and cannot alter the original.",
    },
    "documents.js.redact_confirm.two": {
        "ar": "تنقيح مصطلحين فعليًا؟ ينتج هذا مخرجًا جديدًا متحققًا منه بشكل مستقل وغير قابل للتعديل، ولا يغيّر الأصل.",
        "en": "Physically redact {n} terms? This produces a new, independently-verified immutable artifact and cannot alter the original.",
    },
    "documents.js.redact_confirm.few": {
        "ar": "تنقيح {n} مصطلحات فعليًا؟ ينتج هذا مخرجًا جديدًا متحققًا منه بشكل مستقل وغير قابل للتعديل، ولا يغيّر الأصل.",
        "en": "Physically redact {n} terms? This produces a new, independently-verified immutable artifact and cannot alter the original.",
    },
    "documents.js.redact_confirm.many": {
        "ar": "تنقيح {n} مصطلحًا فعليًا؟ ينتج هذا مخرجًا جديدًا متحققًا منه بشكل مستقل وغير قابل للتعديل، ولا يغيّر الأصل.",
        "en": "Physically redact {n} terms? This produces a new, independently-verified immutable artifact and cannot alter the original.",
    },
    "documents.js.redact_confirm.other": {
        "ar": "تنقيح {n} مصطلح فعليًا؟ ينتج هذا مخرجًا جديدًا متحققًا منه بشكل مستقل وغير قابل للتعديل، ولا يغيّر الأصل.",
        "en": "Physically redact {n} terms? This produces a new, independently-verified immutable artifact and cannot alter the original.",
    },
    "documents.js.archive_confirm": {
        "ar": "أرشفة «{label}»؟\n\nيغادر المستند مكتبتك (حذف مرن). تُزال مدخلات فهرس البحث. تبقى البيانات الأصلية حتى يستعيد التنظيف المساحة غير المُشار إليها — ولا يمكن التراجع عن ذلك من الواجهة.",
        "en": "Archive \"{label}\"?\n\nThe document leaves your library (soft-delete). Any search index entries are removed. Original bytes stay until garbage collection reclaims unreferenced storage — this cannot be undone from the UI.",
    },
    "documents.js.converted_to": {
        "ar": "حُوّل إلى {format}",
        "en": "Converted to {format}",
    },
    "documents.js.delete_failed_http": {
        "ar": "فشل الحذف (HTTP {status})",
        "en": "Delete failed (HTTP {status})",
    },
    "documents.cap_disabled": {
        "ar": "معطّل",
        "en": "Disabled",
    },
    "documents.in_libraries": {
        "ar": "في المكتبات:",
        "en": "In libraries:",
    },
    "documents.in_no_library": {
        "ar": "ليس في أي مكتبة",
        "en": "Not in any library",
    },
    "documents.library_remove_from": {
        "ar": "إزالة من «{library}»",
        "en": "Remove from “{library}”",
    },
    "documents.library_remove_title": {
        "ar": "إزالة من المكتبة؟",
        "en": "Remove from library?",
    },
    "documents.library_remove_confirm": {
        "ar": "إزالة «{title}» من «{library}»؟ تتوقف مقاطعه عن الإجابة من تلك المكتبة، ويبقى المستند نفسه هنا.",
        "en": "Remove “{title}” from “{library}”? Its passages stop answering from that library; the document itself stays here.",
    },
    "documents.library_remove": {
        "ar": "إزالة",
        "en": "Remove",
    },
    "documents.library_removed": {
        "ar": "أُزيل من «{library}».",
        "en": "Removed from “{library}”.",
    },
    "documents.library_remove_failed": {
        "ar": "تعذّرت إزالته من المكتبة: {error}",
        "en": "Could not remove it from the library: {error}",
    },
    # ── Where untrusted documents run (worker_container.isolation_report) ──
    "documents.isolation": {"en": "Isolation:", "ar": "العزل:"},
    "documents.isolation_mode_process": {
        "en": "local process (no file or network isolation)",
        "ar": "عملية محلية (بلا عزل للملفات أو الشبكة)",
    },
    "documents.isolation_mode_container": {
        "en": "a container per job",
        "ar": "حاوية لكل مهمة",
    },
    "documents.isolation_mode_invalid": {"en": "invalid setting", "ar": "إعداد غير صالح"},
    "documents.isolation_mode_unknown": {"en": "setting unreadable", "ar": "تعذّرت قراءة الإعداد"},
    "documents.broker": {"en": "Broker:", "ar": "الوسيط:"},
    "documents.broker_state_running": {"en": "running", "ar": "يعمل"},
    "documents.broker_state_starting": {"en": "starting", "ar": "يبدأ"},
    "documents.broker_state_idle": {"en": "not running", "ar": "متوقف"},
    "documents.broker_state_backoff": {"en": "failed, retrying", "ar": "فشل، تُعاد المحاولة"},
    "documents.broker_state_image_missing": {"en": "no image built", "ar": "لا توجد صورة مبنية"},
    "documents.broker_state_docker_unavailable": {"en": "Docker not answering", "ar": "Docker لا يستجيب"},
    "documents.broker_state_off": {"en": "turned off in the guard", "ar": "مُعطَّل في الحارس"},
    "documents.isolation_image_older": {
        "en": "an older image build serves",
        "ar": "تعمل صورة مبنية لإصدار أقدم",
    },
    "documents.isolation_open_settings": {
        "en": "Open Settings → Documents",
        "ar": "افتح الإعدادات ← المستندات",
    },
    "documents.isolation_action.use_container": {
        "en": "This install requires container isolation for documents: choose the container profile in Settings → Documents.",
        "ar": "يتطلّب هذا التثبيت عزل المستندات في حاويات: اختر نمط الحاوية من الإعدادات ← المستندات.",
    },
    "documents.isolation_action.remove_environment_override": {
        "en": "KAZMA_DOCUMENT_WORKER_ISOLATION in the environment overrides the setting: remove it from .env, then restart Kazma.",
        "ar": "المتغيّر KAZMA_DOCUMENT_WORKER_ISOLATION في البيئة يتقدّم على الإعداد: احذفه من ‎.env ثم أعد تشغيل كاظمه.",
    },
    "documents.isolation_action.fix_environment": {
        "en": "KAZMA_DOCUMENT_WORKER_ISOLATION must be process or container.",
        "ar": "يجب أن تكون قيمة KAZMA_DOCUMENT_WORKER_ISOLATION إما process أو container.",
    },
    "documents.isolation_action.settings_unavailable": {
        "en": "The document isolation setting could not be read; documents are refused until the settings store answers.",
        "ar": "تعذّرت قراءة إعداد عزل المستندات؛ تُرفض المستندات حتى يستجيب مخزن الإعدادات.",
    },
    "documents.isolation_action.build_image": {
        "en": "Build the document worker image for this code with the command below, in the install folder. The broker switches to it by itself.",
        "ar": "ابنِ صورة عامل المستندات لهذا الإصدار بالأمر أدناه في مجلد التثبيت. ينتقل الوسيط إليها من تلقاء نفسه.",
    },
    "documents.isolation_action.restart_guard": {
        "en": "The guard running Kazma started before it could run the document broker: restart the guard once (see the document processing operations guide).",
        "ar": "بدأ الحارس الذي يشغّل كاظمه قبل أن يصبح قادرًا على تشغيل وسيط المستندات: أعد تشغيل الحارس مرة واحدة (راجع دليل تشغيل معالجة المستندات).",
    },
    "documents.isolation_action.start_guard": {
        "en": "The guard that started Kazma is not running, so nothing runs the document broker: start it.",
        "ar": "الحارس الذي شغّل كاظمه متوقف، فلا شيء يشغّل وسيط المستندات: شغّله.",
    },
    "documents.isolation_action.wait": {
        "en": "The guard is starting the document broker; it checks its containers first.",
        "ar": "يبدأ الحارس تشغيل وسيط المستندات؛ يتحقّق من حاوياته أولًا.",
    },
    "documents.isolation_action.start_docker": {
        "en": "Docker does not answer: start Docker. The guard keeps trying.",
        "ar": "Docker لا يستجيب: شغّل Docker. يواصل الحارس المحاولة.",
    },
    "documents.isolation_action.start_kazma_engine": {
        "en": "Kazma's container engine does not answer: the guard runs its KazmaEngine task and keeps trying. If it stays down, repair it with the command below.",
        "ar": "محرّك الحاويات الخاص بـ كاظمه لا يستجيب: يشغّل الحارس مهمته KazmaEngine ويواصل المحاولة. إن بقي متوقفًا فأصلحه بالأمر أدناه.",
    },
    "documents.isolation_action.start_docker_desktop": {
        "en": "Docker Desktop does not answer: it starts only when someone signs in to this PC. Sign in, or start Docker Desktop; the guard keeps trying.",
        "ar": "Docker Desktop لا يستجيب: لا يبدأ إلا حين يسجّل أحدٌ الدخول إلى هذا الجهاز. سجّل الدخول أو شغّل Docker Desktop؛ يواصل الحارس المحاولة.",
    },
    "documents.isolation_action.check_broker_log": {
        "en": "The document broker keeps failing. Its log:",
        "ar": "يتكرّر فشل وسيط المستندات. سجلّه:",
    },
    "documents.isolation_action.enable_guard_broker": {
        "en": "The guard does not run a document broker here (KAZMA_GUARD_DOCUMENT_BROKER=off).",
        "ar": "لا يشغّل الحارس وسيط مستندات هنا (KAZMA_GUARD_DOCUMENT_BROKER=off).",
    },
    "documents.isolation_action.run_broker": {
        "en": "Nothing runs a document broker: run Kazma under the guard, which runs one, or run a broker and point Kazma at it.",
        "ar": "لا شيء يشغّل وسيط مستندات: شغّل كاظمه تحت الحارس فهو يشغّله، أو شغّل وسيطًا ووجّه كاظمه إليه.",
    },
    "documents.isolation_action.check_external_broker": {
        "en": "The document broker Kazma is set to use does not answer or is not attested: check it and its log.",
        "ar": "وسيط المستندات الذي تستخدمه كاظمه لا يستجيب أو لم يُثبت سلامة حاوياته: افحصه وسجلّه.",
    },
    "documents.convert_to": {
        "ar": "تحويل إلى",
        "en": "Convert to",
    },
    "documents.split_from": {
        "ar": "التقسيم من الصفحة",
        "en": "Split from page",
    },
    "documents.split_to": {
        "ar": "التقسيم حتى الصفحة",
        "en": "Split to page",
    },
    "documents.files.cut": {"en": "Some files are not listed: the folder holds more than is listed here, or part of it could not be read.", "ar": "بعض الملفات لا تظهر هنا: في المجلد أكثر مما يُعرض، أو تعذّرت قراءة جزء منه."},
    "documents.files.empty": {"en": 'No files in this space yet.', "ar": 'لا ملفات في هذه المساحة بعد.'},
    "documents.files.err.bad_name": {"en": "A file with this name stays in its space. Rename it first.", "ar": "الملف الذي يحمل هذا الاسم يبقى في مساحته. غيّر اسمه أولًا."},
    "documents.files.err.busy": {"en": "Other files are being moved. Try again in a moment.", "ar": "تُنقل ملفات أخرى الآن. حاول مرة أخرى بعد قليل."},
    "documents.files.err.changed_meanwhile": {"en": "The file changed while it was being moved. Look in both spaces, then try again.", "ar": "تغيّر الملف أثناء نقله. ابحث في المساحتين ثم حاول مرة أخرى."},
    "documents.files.err.changed_since": {"en": "This file changed after it was shared, so it stays in this space.", "ar": "تغيّر هذا الملف بعد مشاركته، فيبقى في هذه المساحة."},
    "documents.files.err.disk_full": {"en": "The disk is full, so the file stays where it was.", "ar": "القرص ممتلئ، فيبقى الملف في مكانه."},
    "documents.files.err.failed": {"en": 'The file could not be moved.', "ar": 'تعذّر نقل الملف.'},
    "documents.files.err.identity_unavailable": {"en": 'Accounts cannot be read right now. Try again.', "ar": 'تتعذّر قراءة الحسابات الآن. حاول مرة أخرى.'},
    "documents.files.err.in_use": {"en": "The file is open somewhere, or cannot be read. Close it and try again.", "ar": "الملف مفتوح في مكان ما أو تتعذّر قراءته. أغلقه وحاول مرة أخرى."},
    "documents.files.err.move_failed": {"en": "The file could not be moved. It is where it was.", "ar": "تعذّر نقل الملف. هو في مكانه."},
    "documents.files.err.move_in_progress": {"en": 'This file is already being moved. Try again in a moment.', "ar": 'يُنقل هذا الملف الآن. حاول مرة أخرى بعد قليل.'},
    "documents.files.err.name_taken": {"en": 'A file of that name is already in the other space. Rename one of them first.', "ar": 'في المساحة الأخرى ملف بهذا الاسم. غيّر اسم أحدهما أولًا.'},
    "documents.files.err.name_too_long": {"en": "The file's name and folders are too long for the other space.", "ar": "اسم الملف ومجلداته أطول مما تتسع له المساحة الأخرى."},
    "documents.files.err.not_a_file": {"en": "Only one file of this space moves at a time: never a folder, a link or a file with a second name.", "ar": "يُنقل ملف واحد من هذه المساحة في كل مرة: لا مجلد ولا رابط ولا ملف له اسم آخر."},
    "documents.files.err.not_between_own_and_shared": {"en": "A file moves between your own space and a shared space you are in.", "ar": "يُنقل الملف بين مساحتك الخاصة ومساحة مشتركة أنت فيها."},
    "documents.files.err.not_found": {"en": 'That file is no longer in this space.', "ar": 'هذا الملف لم يعد في هذه المساحة.'},
    "documents.files.err.not_the_sharer": {"en": 'Only the person who shared a file takes it out.', "ar": 'لا يُخرج الملف إلا من شاركه.'},
    "documents.files.err.not_yours": {"en": "That is not yours to move there. Check that you are still in both spaces.", "ar": "ليس لك أن تنقله إلى هناك. تحقق من أنك ما زلت في المساحتين."},
    "documents.files.err.owners_space": {"en": "The owner's space keeps this computer's own files: they are not moved between spaces.", "ar": 'مساحة المالك تحفظ ملفات هذا الحاسوب نفسه: لا تُنقل بين المساحات.'},
    "documents.files.err.project_folder": {"en": 'A space with a project folder keeps a repository: its files are not moved between spaces.', "ar": 'المساحة ذات مجلد المشروع تحفظ مستودعًا: لا تُنقل ملفاتها بين المساحات.'},
    "documents.files.err.space_limit": {"en": "The other space's files have reached their limit.", "ar": 'بلغت ملفات المساحة الأخرى حدّها.'},
    "documents.files.err.spaces_off": {"en": 'Files move between spaces once Spaces is on.', "ar": 'تُنقل الملفات بين المساحات بعد تشغيل المساحات.'},
    "documents.files.err.too_large": {"en": 'That file is larger than Kazma moves.', "ar": 'هذا الملف أكبر مما تنقله كاظمه.'},
    "documents.files.err.unfinished": {"en": "The move is not finished yet. Kazma finishes it by itself; look again in a while.", "ar": "لم يكتمل النقل بعد. تكمله كاظمه بنفسها؛ تحقق بعد قليل."},
    "documents.files.failed": {"en": "The files could not be read.", "ar": "تعذّرت قراءة الملفات."},
    "documents.files.intro": {"en": "The files Kazma keeps in this space's own folder. Share one of yours with a shared space, or take back one you shared.", "ar": 'الملفات التي تحفظها كاظمه في مجلد هذه المساحة. شارك ملفًا من ملفاتك مع مساحة مشتركة، أو استعد ملفًا شاركته.'},
    "documents.files.lost_gone": {"en": "The answer did not arrive. The file is no longer in this space: look for it in the other one.", "ar": "لم يصل الرد. لم يعد الملف في هذه المساحة: ابحث عنه في الأخرى."},
    "documents.files.lost_here": {"en": "The answer did not arrive. The file is still in this space; check again in a moment before you try again.", "ar": "لم يصل الرد. ما زال الملف في هذه المساحة؛ تحقق بعد قليل قبل أن تحاول مرة أخرى."},
    "documents.files.lost_unknown": {"en": "The answer did not arrive, and it is not known whether the file moved. Look in both spaces.", "ar": "لم يصل الرد، ولا يُعرف هل نُقل الملف. ابحث في المساحتين."},
    "documents.files.next": {"en": 'Next', "ar": 'التالي'},
    "documents.files.page": {"en": '{start}–{end} of {total}', "ar": '{start}–{end} من {total}'},
    "documents.files.previous": {"en": 'Previous', "ar": 'السابق'},
    "documents.files.share_confirm": {"en": 'Everyone in that space will see it and can change it, and it leaves your own space. Only you can take it back out, and only while nobody has changed it.', "ar": 'سيراه كل من في تلك المساحة ويستطيع تغييره، ويخرج من مساحتك الخاصة. لا يستطيع إخراجه إلا أنت، وما دام لم يغيّره أحد.'},
    "documents.files.share_title": {"en": 'Share this file with {space}?', "ar": 'مشاركة هذا الملف مع {space}؟'},
    "documents.files.shared_done": {"en": 'Shared with {space}.', "ar": 'شوركت مع {space}.'},
    "documents.files.stays": {"en": "A file with this name stays in its space.", "ar": "الملف الذي يحمل هذا الاسم يبقى في مساحته."},
    "documents.files.take_out_confirm": {"en": "It goes back to your own space and leaves this one. The shared space keeps a line saying you took it out.", "ar": "يعود إلى مساحتك الخاصة ويخرج من هذه المساحة. تحتفظ المساحة المشتركة بسطر يذكر أنك أخرجته."},
    "documents.files.take_out_title": {"en": 'Take this file out of {space}?', "ar": 'إخراج هذا الملف من {space}؟'},
    "documents.files.taken_out_done": {"en": 'Taken out to your own space.', "ar": 'أُخرج إلى مساحتك الخاصة.'},
    "documents.files.title": {"en": 'Files in this space', "ar": 'الملفات في هذه المساحة'},
}
