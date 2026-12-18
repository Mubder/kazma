"""``dashboard`` UI strings.

One slice of the translation catalog, extracted from the former
2,962-line ``kazma_ui/i18n.py`` (audit O5). Entries are verbatim;
``kazma_ui.i18n`` merges every slice back into ``TRANSLATIONS``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "dashboard.quality_title": {"en": "Answer-quality signals", "ar": "مؤشرات جودة الإجابات"},
    "dashboard.quality_scope": {
        "en": "Structural review signals, including repaired drafts; not accuracy grades. Graph turns only: usage commands, paused approvals and cancellations are excluded. Prompt, answer and tool-argument text is not stored here. Paragraph checks cover explicit EN/AR one-paragraph prose requests only; protected code, lists and JSON are excluded.",
        "ar": "مؤشرات بنيوية للمراجعة تشمل المسودات المصححة؛ وليست درجات للدقة. تشمل أدوار الوكيل فقط، وتستثني أوامر الاستخدام والموافقات المعلقة والإلغاء. لا يُخزّن هنا نص السؤال أو الإجابة أو معاملات الأدوات. يقتصر فحص الفقرة على طلب صريح بالعربية أو الإنجليزية لفقرة نثرية واحدة، ويستثني الشيفرة والقوائم وJSON.",
    },
    "dashboard.quality_loading": {"en": "Loading quality signals…", "ar": "جارٍ تحميل مؤشرات الجودة…"},
    "dashboard.quality_window": {"en": "Retained graph turns: {count} (30 days, at most 10,000 turns).", "ar": "أدوار الوكيل المحفوظة: {count} (30 يومًا، بحد أقصى 10,000 دور)."},
    "dashboard.quality_empty_draft": {"en": "Empty drafts", "ar": "مسودات فارغة"},
    "dashboard.quality_empty_answer": {"en": "Empty terminal answers", "ar": "إجابات نهائية فارغة"},
    "dashboard.quality_argument_recheck": {"en": "Tool-argument rechecks (ambiguous)", "ar": "إعادة فحص معاملات أدوات محتملة"},
    "dashboard.quality_plan_block": {"en": "Plan blocks detected (review context)", "ar": "كتل خطة مرصودة (راجع السياق)"},
    "dashboard.quality_paragraph_miss": {"en": "Unresolved paragraph layout", "ar": "تنسيق فقرة غير مصحح"},
    "dashboard.quality_paragraph_repaired": {"en": "Paragraph layouts repaired", "ar": "تنسيق فقرة مصحح"},
    "dashboard.quality_turn_failed": {"en": "Failed turns", "ar": "أدوار فاشلة"},
    "dashboard.quality_open": {"en": "Open chat", "ar": "افتح المحادثة"},
    "dashboard.quality_stale": {"en": "Could not refresh; showing the last reading.", "ar": "تعذر التحديث؛ تُعرض آخر قراءة."},
    "dashboard.quality_unavailable": {"en": "Answer-quality monitoring is unavailable or requires administrator access.", "ar": "مراقبة جودة الإجابات غير متاحة أو تتطلب صلاحية المسؤول."},
    "dashboard.active_capabilities": {
        "ar": "القدرات النشطة",
        "en": "Active Capabilities",
    },
    "dashboard.active_model": {
        "ar": "النموذج النشط",
        "en": "Active model",
    },
    "dashboard.available_backups": {
        "ar": "النسخ الاحتياطية المتاحة",
        "en": "Available Backups",
    },
    # The tracing backend's name in place of {name}, in each language's order.
    "dashboard.backend_named": {
        "ar": "الخادم: {name}",
        "en": "{name} backend",
    },
    "dashboard.backup_failed": {
        "ar": "فشل النسخ الاحتياطي",
        "en": "Backup failed",
    },
    "dashboard.backup_maintenance": {
        "ar": "النسخ الاحتياطي وصيانة قاعدة البيانات",
        "en": "Backup & Database Maintenance",
    },
    "dashboard.backup_success": {
        "ar": "اكتملت النسخة الاحتياطية بنجاح",
        "en": "Backup completed successfully",
    },
    "dashboard.cap.cua": {
        "ar": "استخدام الحاسوب",
        "en": "Computer use",
    },
    "dashboard.cap.cua_desc": {
        "ar": "حلقة لقطة→إجراء؛ CUA من Anthropic أو Gemini عندما يكون النموذج نشطاً",
        "en": "Screenshot→action loop; Anthropic CUA / Gemini when that model is active",
    },
    "dashboard.cap.culture": {
        "ar": "العربية وRTL",
        "en": "Arabic & RTL",
    },
    "dashboard.cap.culture_desc": {
        "ar": "لهجة خليجية وواجهة RTL وبروتوكول المجلس وترجمة",
        "en": "Khaleeji dialect, RTL UI, Majlis protocol, i18n",
    },
    "dashboard.cap.doc": {
        "ar": "ذكاء المستندات",
        "en": "Document Intelligence",
    },
    "dashboard.cap.doc_desc": {
        "ar": "استلام وتعرّف ضوئي وفهرسة وتنقيح وتوليد PDF/DOCX — مهام دائمة وليست محللاً لمرة واحدة",
        "en": "Intake, OCR, index, redact, generate PDF/DOCX — durable jobs, not a one-shot parser",
    },
    "dashboard.cap.email": {
        "ar": "البريد",
        "en": "Email",
    },
    "dashboard.cap.email_desc": {
        "ar": "مصادقة Gmail وMicrosoft وصندوق حماية",
        "en": "Gmail / Microsoft OAuth + sandbox mailbox",
    },
    "dashboard.cap.hitl": {
        "ar": "HITL والالتزام",
        "en": "HITL + commitment",
    },
    "dashboard.cap.hitl_desc": {
        "ar": "ثلاث بوابات موافقة وتأكيد دلالي وHITL لعيّنات MCP",
        "en": "Three approval gates, semantic confirm, MCP sampling HITL",
    },
    "dashboard.cap.ide": {
        "ar": "IDE وفهرس الشيفرة",
        "en": "IDE + code index",
    },
    "dashboard.cap.ide_desc": {
        "ar": "محرر CodeMirror وترقيع الملفات وcodebase_search (tree-sitter أو regex)",
        "en": "CodeMirror editor, apply-patch, codebase_search (tree-sitter extra or regex)",
    },
    "dashboard.cap.mcp": {
        "ar": "MCP والمهارات",
        "en": "MCP + skills",
    },
    "dashboard.cap.mcp_desc": {
        "ar": "أدوات وموارد MCP؛ عيّنات HITL؛ تثبيت agentskills.io",
        "en": "MCP tools/resources/prompts; sampling HITL; agentskills.io install",
    },
    "dashboard.cap.memory": {
        "ar": "الذاكرة المعرفية",
        "en": "Cognitive memory",
    },
    "dashboard.cap.memory_desc": {
        "ar": "معتقدات V2 وحلقات ورسم PPR واسترجاع sqlite-vec / pgvector",
        "en": "V2 beliefs, episodes, PPR graph, sqlite-vec / pgvector recall",
    },
    "dashboard.cap.swarm": {
        "ar": "محرك السرب",
        "en": "Swarm engine",
    },
    "dashboard.cap.swarm_desc": {
        "ar": "توسيع تلقائي وقواطع دوائر وإرسال Temporal اختياري",
        "en": "Autoscaler, circuit breakers, optional Temporal durable dispatch",
    },
    "dashboard.cap.time": {
        "ar": "السفر عبر الزمن",
        "en": "Time travel",
    },
    "dashboard.cap.time_desc": {
        "ar": "إعادة تشغيل اللقطات وتفريع حالة المحادثة",
        "en": "Snapshot replay and fork of conversation state",
    },
    "dashboard.cap.voice": {
        "ar": "صوت ثنائي الاتجاه",
        "en": "Voice duplex",
    },
    "dashboard.cap.voice_desc": {
        "ar": "LiveKit مع إلغاء صدى ومقاطعة على الويب؛ STT/TTS عبر الرسم البياني",
        "en": "LiveKit AEC + barge-in on web; STT/TTS still through the graph",
    },
    "dashboard.cap.web": {
        "ar": "بحث الويب",
        "en": "Web research",
    },
    "dashboard.cap.web_desc": {
        "ar": "بحث وقراءة وزحف مع Firecrawl/Jina وبروكسي اختياري",
        "en": "web_search, read_url, crawl + Firecrawl/Jina salvage and optional proxy",
    },
    "dashboard.cap.x": {
        "ar": "ناشر إكس",
        "en": "X publisher",
    },
    "dashboard.cap.x_desc": {
        "ar": "تغريدات واجهة إكس الرسمية — OAuth 1.0a وموافقة دائمة وحدود شروط الاستخدام",
        "en": "Official X API v2 tweets — OAuth 1.0a, always-on HITL, ToU caps",
    },
    "dashboard.circuit_breaker": {
        "ar": "قاطع الدائرة",
        "en": "Circuit Breaker",
    },
    "dashboard.breaker_halted": {
        "ar": "متوقف",
        "en": "HALTED",
    },
    "dashboard.breaker_ok": {
        "ar": "سليم",
        "en": "OK",
    },
    "dashboard.breaker_warning": {
        "ar": "تحذير",
        "en": "WARNING",
    },
    "dashboard.clear_all": {
        "ar": "مسح الخطوات المحفوظة",
        "en": "Clear saved steps",
    },
    "dashboard.clear_all_confirm": {
        "ar": "مسح كل الموافقات المعلقة؟",
        "en": "Clear all pending approvals?",
    },
    "dashboard.col_action": {
        "ar": "إجراء",
        "en": "Action",
    },
    "dashboard.col_actions": {
        "ar": "إجراءات",
        "en": "Actions",
    },
    "dashboard.col_cost": {
        "ar": "التكلفة",
        "en": "Cost",
    },
    "dashboard.col_created": {
        "ar": "تاريخ الإنشاء",
        "en": "Created",
    },
    "dashboard.col_date": {
        "ar": "تاريخ الإنشاء",
        "en": "Date Created",
    },
    "dashboard.col_duration": {
        "ar": "المدة",
        "en": "Duration",
    },
    "dashboard.col_keyword": {
        "ar": "حجم الكلمات",
        "en": "Keyword Size",
    },
    "dashboard.col_label": {
        "ar": "الوصف",
        "en": "Label",
    },
    "dashboard.col_messages": {
        "ar": "الرسائل",
        "en": "Messages",
    },
    "dashboard.col_name": {
        "ar": "اسم النسخة",
        "en": "Backup Name",
    },
    "dashboard.col_platform": {
        "ar": "المنصة",
        "en": "Platform",
    },
    "dashboard.col_status": {
        "ar": "الحالة",
        "en": "Status",
    },
    "dashboard.col_thread_id": {
        "ar": "معرف الجلسة",
        "en": "Thread ID",
    },
    "dashboard.col_time": {
        "ar": "الوقت",
        "en": "Time",
    },
    "dashboard.col_tokens": {
        "ar": "الرموز",
        "en": "Tokens",
    },
    "dashboard.col_type": {
        "ar": "النوع",
        "en": "Type",
    },
    "dashboard.col_user": {
        "ar": "المستخدم",
        "en": "User",
    },
    "dashboard.col_vector": {
        "ar": "حجم المتجهات",
        "en": "Vector Size",
    },
    "dashboard.comp.auto_store": {
        "ar": "التخزين التلقائي",
        "en": "Auto-store",
    },
    "dashboard.comp.consolidation": {
        "ar": "الموحّد",
        "en": "Consolidator",
    },
    "dashboard.comp.embedder": {
        "ar": "المضمّن",
        "en": "Embedder",
    },
    # The rows memory.health reports (V2); see packages.layer.layer_l1.
    "dashboard.comp.layer_l1": {
        "ar": "الحقائق",
        "en": "Facts",
    },
    "dashboard.comp.layer_l2": {
        "ar": "ذكريات المحادثات",
        "en": "Conversation memories",
    },
    "dashboard.comp.layer_l3": {
        "ar": "الإجراءات وقائمة المهام",
        "en": "Procedures and task queue",
    },
    "dashboard.comp.layer_l4": {
        "ar": "الكيانات",
        "en": "Entities",
    },
    "dashboard.comp.memory_enabled": {
        "ar": "الذاكرة مفعّلة",
        "en": "Memory enabled",
    },
    "dashboard.comp.per_turn_retrieval": {
        "ar": "الاسترجاع لكل دورة",
        "en": "Per-turn retrieval",
    },
    "dashboard.comp.pkg_chromadb": {
        "ar": "حزمة: chromadb",
        "en": "Package: chromadb",
    },
    "dashboard.comp.pkg_sqlite_vec": {
        "ar": "حزمة: sqlite-vec",
        "en": "Package: sqlite-vec",
    },
    "dashboard.comp.pkg_st": {
        "ar": "حزمة: sentence-transformers",
        "en": "Package: sentence-transformers",
    },
    "dashboard.comp.vector_memory": {
        "ar": "محرك الذاكرة",
        "en": "Memory engine",
    },
    "dashboard.confirm_clear_all": {
        "ar": "مسح الخطوات المحفوظة لكل المحادثات؟ تبقى المحادثات ورسائلها، وتُستأنف كل محادثة من رسائلها. تُلغى الموافقات المعلّقة في أي محادثة، ولا يمكن التراجع عن ذلك.",
        "en": "Clear the saved steps of every chat? The chats and their messages stay, and each continues from its messages. Approvals waiting in any chat are cancelled. This cannot be undone.",
    },
    "dashboard.confirm_delete_session": {
        "ar": "حذف المحادثة «{title}»؟ تُحذف رسائلها وخطواتها المحفوظة، ويبقى في الذاكرة ما تعلّمته كاظمه منها.",
        "en": "Delete the chat “{title}”? Its messages and saved steps are deleted. What Kazma remembered from it stays in memory.",
    },
    "dashboard.confirm_restore": {
        "ar": "هل أنت متأكد تماماً من رغبتك في استعادة النسخة الاحتياطية",
        "en": "Are you absolutely sure you want to restore backup",
    },
    "dashboard.connecting": {
        "ar": "جاري الاتصال…",
        "en": "Connecting…",
    },
    "dashboard.control_plane": {
        "ar": "مستوى التحكم",
        "en": "Control plane",
    },
    "dashboard.cost_over_time": {
        "ar": "التكلفة عبر الوقت",
        "en": "Cost Over Time",
    },
    "dashboard.cpu": {
        "ar": "المعالج",
        "en": "CPU",
    },
    "dashboard.create_backup": {
        "ar": "إنشاء نسخة احتياطية ساخنة",
        "en": "Create Hot Backup",
    },
    "dashboard.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "dashboard.error_clearing": {
        "ar": "خطأ في مسح الجلسات",
        "en": "Error clearing sessions",
    },
    "dashboard.error_deleting": {
        "ar": "خطأ في حذف الجلسة",
        "en": "Error deleting session",
    },
    "dashboard.export": {
        "ar": "تصدير",
        "en": "Export",
    },
    "dashboard.fts5_db": {
        "ar": "الحلقات",
        "en": "Episodes",
    },
    "dashboard.halted_spent": {
        "ar": "متوقف — أُنفق ${amount}، وتجاوز صمت المستخدم الحد",
        "en": "Halted — ${amount} spent, user silence exceeded",
    },
    "dashboard.headroom_remaining": {
        "ar": "${amount} متبقية من الميزانية",
        "en": "${amount} headroom remaining",
    },
    "dashboard.hitl_allow_tool": {
        "ar": "السماح بالأداة",
        "en": "Allow tool",
    },
    "dashboard.hitl_approved": {
        "ar": "تمت الموافقة",
        "en": "Approved — complete",
    },
    "dashboard.hitl_approving": {
        "ar": "جاري الموافقة…",
        "en": "Approving…",
    },
    "dashboard.hitl_denied": {
        "ar": "مرفوض",
        "en": "Denied",
    },
    "dashboard.hitl_deny": {
        "ar": "رفض",
        "en": "Deny",
    },
    "dashboard.hitl_denying": {
        "ar": "جاري الرفض…",
        "en": "Denying…",
    },
    "dashboard.hitl_description": {
        "ar": "مراجعة تنفيذ الأدوات بمشاركة الإنسان",
        "en": "Human-in-the-Loop tool execution review",
    },
    "dashboard.hitl_dismiss": {
        "ar": "إغلاق",
        "en": "Dismiss",
    },
    "dashboard.hitl_executing": {
        "ar": "تنفيذ الأداة: {name}…",
        "en": "Executing tool: {name}…",
    },
    "dashboard.hitl_once": {
        "ar": "مرة واحدة",
        "en": "Once",
    },
    "dashboard.hitl_patch_files.zero": {
        "ar": "لا ملفات:",
        "en": "{n} files:",
    },
    "dashboard.hitl_patch_files.one": {
        "ar": "ملف واحد:",
        "en": "1 file:",
    },
    "dashboard.hitl_patch_files.two": {
        "ar": "ملفان:",
        "en": "{n} files:",
    },
    "dashboard.hitl_patch_files.few": {
        "ar": "{n} ملفات:",
        "en": "{n} files:",
    },
    "dashboard.hitl_patch_files.many": {
        "ar": "{n} ملفًا:",
        "en": "{n} files:",
    },
    "dashboard.hitl_patch_files.other": {
        "ar": "{n} ملف:",
        "en": "{n} files:",
    },
    "dashboard.hitl_patch_preview": {
        "ar": "معاينة التعديل",
        "en": "Patch preview",
    },
    "dashboard.hitl_running": {
        "ar": "تشغيل الأداة المعتمدة…",
        "en": "Running approved tool…",
    },
    "dashboard.hitl_stream_unavailable": {
        "ar": "البث غير متاح",
        "en": "Streaming unavailable",
    },
    "dashboard.hitl_yolo": {
        "ar": "YOLO",
        "en": "YOLO",
    },
    "dashboard.install_failed": {
        "ar": "فشل بدء التثبيت.",
        "en": "Failed to trigger installation.",
    },
    "dashboard.install_ml": {
        "ar": "تثبيت تبعيات التعلم الآلي",
        "en": "Install ML Dependencies",
    },
    "dashboard.installing": {
        "ar": "جارٍ التثبيت...",
        "en": "Installing...",
    },
    "dashboard.kpi_l1_chroma": {
        "ar": "معتقدات نشطة",
        "en": "active beliefs",
    },
    "dashboard.kpi_l2_graph": {
        "ar": "كيانات نشطة",
        "en": "active entities",
    },
    "dashboard.kpi_l3_bm25": {
        "ar": "حلقات نشطة",
        "en": "active episodes",
    },
    "dashboard.kpi_ok": {
        "ar": "سليم",
        "en": "OK",
    },
    "dashboard.loading_backups": {
        "ar": "جارٍ تحميل النسخ الاحتياطية...",
        "en": "Loading backups...",
    },
    "dashboard.memory": {
        "ar": "الذاكرة",
        "en": "Memory",
    },
    "dashboard.memory_active": {
        "ar": "نشط",
        "en": "ACTIVE",
    },
    "dashboard.memory_bitemporal": {
        "ar": "فرك زمني ثنائي",
        "en": "Bi-Temporal Scrub",
    },
    "dashboard.memory_bitemporal_hint": {
        "ar": "اسحب لرؤية الحالات السابقة.",
        "en": "Drag to see past states.",
    },
    "dashboard.memory_components": {
        "ar": "صحة المكوّنات",
        "en": "Component health",
    },
    "dashboard.memory_degraded": {
        "ar": "مخفّض",
        "en": "DEGRADED",
    },
    "dashboard.memory_desc_active": {
        "ar": "مكوّنات الذاكرة تعمل بشكل سليم.",
        "en": "Memory stack healthy.",
    },
    "dashboard.memory_desc_degraded": {
        "ar": "النظام يعمل في وضع مخفض باستخدام الكلمات المفتاحية فقط. تبعيات التعلم الآلي مفقودة.",
        "en": "System running in degraded mode using keyword-only fallback. ML dependencies missing.",
    },
    "dashboard.memory_desc_installing": {
        "ar": "جارٍ تثبيت تبعيات التعلم الآلي في الخلفية. يرجى الانتظار...",
        "en": "Installing ML dependencies in the background. Please wait...",
    },
    "dashboard.memory_governance": {
        "ar": "الذاكرة والحوكمة",
        "en": "Memory & Governance",
    },
    "dashboard.memory_graph_clear": {
        "ar": "مسح الرسم",
        "en": "Clear graph",
    },
    "dashboard.memory_graph_cleared": {
        "ar": "تم مسح الرسم",
        "en": "Graph cleared",
    },
    "dashboard.memory_graph_click_hint": {
        "ar": "انقر للتحديد · اسحب للتحريك · العجلة للتكبير",
        "en": "click to select · drag to move · wheel to zoom",
    },
    "dashboard.memory_graph_confirm_clear": {
        "ar": "مسح رسم العلاقات بالكامل؟ لا يمكن التراجع.",
        "en": "Clear the entire property graph? This cannot be undone.",
    },
    "dashboard.memory_graph_edges": {
        "ar": "حافة",
        "en": "edges",
    },
    "dashboard.memory_graph_empty": {
        "ar": "لا توجد عقد بعد. الذكريات الدائمة أو الدمج سيملآن الطبقة الثانية.",
        "en": "No graph nodes yet. Chat with durable facts or consolidation will populate L2.",
    },
    "dashboard.memory_graph_nodes": {
        "ar": "عقدة",
        "en": "nodes",
    },
    "dashboard.memory_graph_nodes_list": {
        "ar": "العقد",
        "en": "Nodes",
    },
    "dashboard.memory_graph_refresh": {
        "ar": "تحديث",
        "en": "Refresh",
    },
    "dashboard.memory_graph_search": {
        "ar": "بحث",
        "en": "Search",
    },
    "dashboard.memory_graph_search_ph": {
        "ar": "ابحث في العقد…",
        "en": "Search nodes…",
    },
    "dashboard.memory_graph_title": {
        "ar": "الكيانات",
        "en": "Entities",
    },
    "dashboard.memory_graph_truncated.zero": {
        "ar": "عرض أول {shown} من {n} عقدة",
        "en": "showing first {shown} of {n} nodes",
    },
    "dashboard.memory_graph_truncated.one": {
        "ar": "عرض أول {shown} من عقدة واحدة",
        "en": "showing first {shown} of 1 node",
    },
    "dashboard.memory_graph_truncated.two": {
        "ar": "عرض أول {shown} من عقدتين",
        "en": "showing first {shown} of {n} nodes",
    },
    "dashboard.memory_graph_truncated.few": {
        "ar": "عرض أول {shown} من {n} عقد",
        "en": "showing first {shown} of {n} nodes",
    },
    "dashboard.memory_graph_truncated.many": {
        "ar": "عرض أول {shown} من {n} عقدة",
        "en": "showing first {shown} of {n} nodes",
    },
    "dashboard.memory_graph_truncated.other": {
        "ar": "عرض أول {shown} من {n} عقدة",
        "en": "showing first {shown} of {n} nodes",
    },
    "dashboard.memory_group_features": {
        "ar": "الميزات",
        "en": "Features",
    },
    "dashboard.memory_group_layers": {
        "ar": "طبقات الذاكرة",
        "en": "Memory layers",
    },
    "dashboard.memory_group_packages": {
        "ar": "الحزم والمخازن",
        "en": "Packages & stores",
    },
    "dashboard.memory_health_kpi": {
        "ar": "الصحة",
        "en": "Health",
    },
    "dashboard.memory_include_kb": {
        "ar": "تضمين مكتبة المعرفة",
        "en": "Include Knowledge Library",
    },
    "dashboard.memory_installing": {
        "ar": "جارٍ التثبيت",
        "en": "INSTALLING",
    },
    "dashboard.memory_issues": {
        "ar": "يحتاج انتباهًا",
        "en": "Needs attention",
    },
    "dashboard.memory_legend_chunk": {
        "ar": "ذاكرة",
        "en": "memory",
    },
    "dashboard.memory_legend_entity": {
        "ar": "كيان",
        "en": "entity",
    },
    "dashboard.memory_legend_person": {
        "ar": "شخص",
        "en": "person",
    },
    "dashboard.memory_legend_tag": {
        "ar": "وسم",
        "en": "tag",
    },
    "dashboard.memory_live": {
        "ar": "مباشر",
        "en": "Live",
    },
    "dashboard.memory_live_now": {
        "ar": "مباشر (الآن)",
        "en": "Live (now)",
    },
    "dashboard.memory_pause": {
        "ar": "إيقاف",
        "en": "Pause",
    },
    "dashboard.memory_pipe_auto_store": {
        "ar": "تخزين تلقائي",
        "en": "Auto-store",
    },
    "dashboard.memory_pipe_consolidator": {
        "ar": "الموحّد",
        "en": "Consolidator",
    },
    "dashboard.memory_pipe_enabled": {
        "ar": "الذاكرة",
        "en": "Memory",
    },
    "dashboard.memory_pipe_per_turn": {
        "ar": "RAG لكل دورة",
        "en": "Per-turn RAG",
    },
    "dashboard.memory_play": {
        "ar": "تشغيل",
        "en": "Play",
    },
    "dashboard.memory_probe_federated": {
        "ar": "موحّد",
        "en": "Federated",
    },
    "dashboard.memory_probe_memory": {
        "ar": "الذاكرة",
        "en": "Memory",
    },
    "dashboard.memory_probing": {
        "ar": "جارٍ فحص أنظمة الذاكرة…",
        "en": "Probing memory subsystems…",
    },
    "dashboard.memory_refresh": {
        "ar": "تحديث",
        "en": "Refresh",
    },
    "dashboard.memory_search_all": {
        "ar": "البحث في كل المعرفة",
        "en": "Search all knowledge",
    },
    "dashboard.na": {
        "ar": "غير متوفر",
        "en": "N/A",
    },
    "dashboard.no_active_sessions": {
        "ar": "لا توجد جلسات نشطة",
        "en": "No active sessions",
    },
    "dashboard.no_backups": {
        "ar": "لا توجد نسخ احتياطية. أنشئ واحدة أعلاه!",
        "en": "No backups found. Create one above!",
    },
    "dashboard.no_component_data": {
        "ar": "لا توجد بيانات مكوّنات بعد.",
        "en": "No component data yet.",
    },
    "dashboard.no_pending_approvals": {
        "ar": "لا توجد موافقات معلقة",
        "en": "No pending approvals",
    },
    "dashboard.no_pending_approvals_hint": {
        "ar": "الأدوات التي تتطلب موافقة بشرية ستظهر هنا",
        "en": "Tools requiring human approval will appear here",
    },
    "dashboard.no_sessions": {
        "ar": "لا توجد جلسات",
        "en": "No sessions",
    },
    "dashboard.no_traces": {
        "ar": "لا توجد تتبعات بعد",
        "en": "No traces yet",
    },
    "dashboard.no_traces_hint": {
        "ar": "تظهر التتبعات عندما تعالج كاظمه الطلبات",
        "en": "Traces appear when Kazma processes requests",
    },
    "dashboard.observability": {
        "ar": "لوحة المراقبة",
        "en": "Observability Dashboard",
    },
    "dashboard.observability_sub": {
        "ar": "التكلفة والرموز والجلسات وصحة النظام مباشرة — عمليات الذاكرة في صفحة الذاكرة.",
        "en": "Live cost, tokens, sessions, and system health — memory ops live on the Memory page.",
    },
    "dashboard.open_chat": {
        "ar": "فتح المحادثة",
        "en": "Open chat",
    },
    "dashboard.optimize_db": {
        "ar": "تحسين قاعدة البيانات",
        "en": "Optimize Database",
    },
    "dashboard.optimize_failed": {
        "ar": "فشل التحسين",
        "en": "Optimization failed",
    },
    "dashboard.optimize_success": {
        "ar": "اكتمل التحسين بنجاح!",
        "en": "Optimization completed successfully!",
    },
    "dashboard.over_budget": {
        "ar": "تجاوز الميزانية — {seconds} ث حتى الإيقاف",
        "en": "Over budget — {seconds}s until halt",
    },
    "dashboard.pending_approvals": {
        "ar": "الموافقات المعلقة",
        "en": "Pending Approvals",
    },
    "dashboard.persistence": {
        "ar": "التخزين",
        "en": "Persistence",
    },
    "dashboard.provider": {
        "ar": "المزود",
        "en": "provider",
    },
    "dashboard.range_day": {
        "ar": "يوم",
        "en": "24H",
    },
    "dashboard.range_hour": {
        "ar": "ساعة",
        "en": "1H",
    },
    "dashboard.range_week": {
        "ar": "أسبوع",
        "en": "7D",
    },
    "dashboard.recent_traces": {
        "ar": "أحدث التتبعات",
        "en": "Recent Traces",
    },
    "dashboard.records": {
        "ar": "سجل",
        "en": "records",
    },
    "dashboard.refresh": {
        "ar": "تحديث",
        "en": "Refresh",
    },
    "dashboard.restore": {
        "ar": "استعادة",
        "en": "Restore",
    },
    "dashboard.restore_success": {
        "ar": "تمت الاستعادة وإعادة تحميل مخازن الذاكرة بنجاح!",
        "en": "Successfully restored and hot-reloaded memory stores!",
    },
    "dashboard.restore_warning": {
        "ar": "سيؤدي هذا إلى استبدال حالة قاعدة بيانات الذاكرة الحالية.",
        "en": "This will overwrite the current memory database state.",
    },
    "dashboard.restoring": {
        "ar": "جارٍ الاستعادة...",
        "en": "Restoring...",
    },
    "dashboard.session_management": {
        "ar": "إدارة الجلسات",
        "en": "Session Management",
    },
    "dashboard.count_sessions.zero": {"ar": "لا جلسات", "en": "0 sessions"},
    "dashboard.count_sessions.one": {"ar": "جلسة واحدة", "en": "1 session"},
    "dashboard.count_sessions.two": {"ar": "جلستان", "en": "2 sessions"},
    "dashboard.count_sessions.few": {"ar": "{n} جلسات", "en": "{n} sessions"},
    "dashboard.count_sessions.many": {"ar": "{n} جلسة", "en": "{n} sessions"},
    "dashboard.count_sessions.other": {"ar": "{n} جلسة", "en": "{n} sessions"},
    "dashboard.count_more_sessions.zero": {"ar": "لا جلسات أخرى", "en": "No more sessions"},
    "dashboard.count_more_sessions.one": {"ar": "عرض جلسة أخرى", "en": "Show 1 more session"},
    "dashboard.count_more_sessions.two": {"ar": "عرض جلستين أخريين", "en": "Show 2 more sessions"},
    "dashboard.count_more_sessions.few": {"ar": "عرض {n} جلسات أخرى", "en": "Show {n} more sessions"},
    "dashboard.count_more_sessions.many": {"ar": "عرض {n} جلسة أخرى", "en": "Show {n} more sessions"},
    "dashboard.count_more_sessions.other": {"ar": "عرض {n} جلسة أخرى", "en": "Show {n} more sessions"},
    "dashboard.count_llm_calls.zero": {"ar": "لا استدعاءات للنماذج", "en": "0 LLM calls"},
    "dashboard.count_llm_calls.one": {"ar": "استدعاء واحد للنماذج", "en": "1 LLM call"},
    "dashboard.count_llm_calls.two": {"ar": "استدعاءان للنماذج", "en": "2 LLM calls"},
    "dashboard.count_llm_calls.few": {"ar": "{n} استدعاءات للنماذج", "en": "{n} LLM calls"},
    "dashboard.count_llm_calls.many": {"ar": "{n} استدعاءً للنماذج", "en": "{n} LLM calls"},
    "dashboard.count_llm_calls.other": {"ar": "{n} استدعاء للنماذج", "en": "{n} LLM calls"},
    "dashboard.count_traces.zero": {"ar": "لا تتبعات", "en": "0 traces"},
    "dashboard.count_traces.one": {"ar": "تتبع واحد", "en": "1 trace"},
    "dashboard.count_traces.two": {"ar": "تتبعان", "en": "2 traces"},
    "dashboard.count_traces.few": {"ar": "{n} تتبعات", "en": "{n} traces"},
    "dashboard.count_traces.many": {"ar": "{n} تتبعًا", "en": "{n} traces"},
    "dashboard.count_traces.other": {"ar": "{n} تتبع", "en": "{n} traces"},
    "dashboard.sessions_hint": {
        "ar": "تظهر الجلسات هنا عندما يبدأ المستخدمون بالمحادثة",
        "en": "Sessions appear here when users start chatting",
    },
    "dashboard.sessions_showing_first": {
        "ar": "تعرض أول {n}",
        "en": "showing first {n}",
    },
    "dashboard.show_less_sessions": {
        "ar": "عرض أقل",
        "en": "Show less",
    },
    "dashboard.show_more_sessions": {
        "ar": "عرض المزيد من الجلسات",
        "en": "Show more sessions",
    },
    "dashboard.snapshot_maintain": {
        "ar": "تنظيف اللقطات",
        "en": "Clean Up Snapshots",
    },
    "dashboard.snapshot_maintain_confirm": {
        "ar": "ستُحذف اللقطات الأقدم من نافذة الاحتفاظ وتُضغط قاعدة البيانات لاستعادة مساحة القرص. يبقى سجل الإعادة داخل النافذة محفوظًا.",
        "en": "Snapshots older than the retention window will be deleted and the database vacuumed to reclaim disk space. Replay history inside the window is kept.",
    },
    "dashboard.snapshot_maintain_title": {
        "ar": "تنظيف لقطات السفر عبر الزمن؟",
        "en": "Clean up time-travel snapshots?",
    },
    "dashboard.spend_people": {
        "ar": "إنفاق كل شخص اليوم",
        "en": "Spent today, per person",
    },
    "dashboard.spend_people_calls": {
        "ar": "استدعاءات النموذج",
        "en": "Model calls",
    },
    "dashboard.spend_people_cost": {
        "ar": "التكلفة",
        "en": "Cost",
    },
    "dashboard.spend_people_hint": {
        "ar": "الإنفاق والأعداد فقط: لا محادثة ولا نص لأحد.",
        "en": "Spend and counts only: no one's chat or text.",
    },
    "dashboard.spend_people_kazma": {
        "ar": "عمل كاظمه نفسها",
        "en": "Kazma's own work",
    },
    "dashboard.spend_people_owner": {
        "ar": "المالك",
        "en": "The owner",
    },
    "dashboard.spend_people_person": {
        "ar": "الشخص",
        "en": "Person",
    },
    "dashboard.spend_today": {
        "ar": "إنفاق اليوم",
        "en": "Spent today",
    },
    "dashboard.spend_today_loading": {
        "ar": "جارٍ القراءة…",
        "en": "Reading…",
    },
    "dashboard.spend_today_no_limit": {
        "ar": "لا حد يومي مضبوط",
        "en": "No daily limit set",
    },
    "dashboard.spend_today_of_limit": {
        "ar": "{share}٪ من الحد اليومي ${limit}",
        "en": "{share}% of the ${limit} daily limit",
    },
    "dashboard.spend_today_unmeasured": {
        "ar": "غير مقاس: سجل الاستدعاءات متوقف أو تتعذر قراءته.",
        "en": "Not measured: the per-call ledger is off or unreadable.",
    },
    "dashboard.system_resources": {
        "ar": "موارد النظام",
        "en": "System Resources",
    },
    "dashboard.title": {
        "ar": "لوحة التحكم",
        "en": "Dashboard",
    },
    "dashboard.tokens_over_time": {
        "ar": "الرموز عبر الوقت",
        "en": "Tokens Over Time",
    },
    # The charts' own labels (drawn on the canvas): the scale's top value.
    "dashboard.chart_tokens_max.zero": {
        "ar": "الأقصى: لا رموز",
        "en": "{n} tokens max",
    },
    "dashboard.chart_tokens_max.one": {
        "ar": "الأقصى: رمز واحد",
        "en": "1 token max",
    },
    "dashboard.chart_tokens_max.two": {
        "ar": "الأقصى: رمزان",
        "en": "{n} tokens max",
    },
    "dashboard.chart_tokens_max.few": {
        "ar": "الأقصى: {n} رموز",
        "en": "{n} tokens max",
    },
    "dashboard.chart_tokens_max.many": {
        "ar": "الأقصى: {n} رمزًا",
        "en": "{n} tokens max",
    },
    "dashboard.chart_tokens_max.other": {
        "ar": "الأقصى: {n} رمز",
        "en": "{n} tokens max",
    },
    "dashboard.spend_unpriced.zero": {
        "ar": "لا طلبات بسعر غير معروف",
        "en": "no calls with no known price",
    },
    "dashboard.spend_unpriced.one": {
        "ar": "طلب واحد بسعر غير معروف",
        "en": "1 call with no known price",
    },
    "dashboard.spend_unpriced.two": {
        "ar": "طلبان بسعر غير معروف",
        "en": "{n} calls with no known price",
    },
    "dashboard.spend_unpriced.few": {
        "ar": "{n} طلبات بسعر غير معروف",
        "en": "{n} calls with no known price",
    },
    "dashboard.spend_unpriced.many": {
        "ar": "{n} طلبًا بسعر غير معروف",
        "en": "{n} calls with no known price",
    },
    "dashboard.spend_unpriced.other": {
        "ar": "{n} طلب بسعر غير معروف",
        "en": "{n} calls with no known price",
    },
    "dashboard.chart_cost_max": {
        "ar": "الأقصى {n}",
        "en": "{n} max",
    },
    "dashboard.tool_calls": {
        "ar": "استدعاءات الأدوات",
        "en": "Tool Calls",
    },
    "dashboard.total_cost": {
        "ar": "التكلفة الإجمالية",
        "en": "Total Cost",
    },
    "dashboard.total_tokens": {
        "ar": "إجمالي الرموز",
        "en": "Total Tokens",
    },
    "dashboard.uptime": {
        "ar": "وقت التشغيل",
        "en": "Uptime",
    },
    "dashboard.vector_store": {
        "ar": "المعتقدات",
        "en": "Beliefs",
    },
    "dashboard.vectors": {
        "ar": "متجه",
        "en": "vectors",
    },
    "dashboard.col_chat": {
        "ar": "المحادثة",
        "en": "Chat",
    },
    "dashboard.col_steps": {
        "ar": "الخطوات المحفوظة",
        "en": "Saved steps",
    },
    "dashboard.col_last_activity": {
        "ar": "آخر نشاط",
        "en": "Last activity",
    },
    "dashboard.no_chat": {
        "ar": "بلا محادثة",
        "en": "No chat",
    },
    "dashboard.chat_archived": {
        "ar": "مؤرشفة",
        "en": "Archived",
    },
    "dashboard.platform_web": {
        "ar": "الويب",
        "en": "Web",
    },
    "dashboard.platform_gateway": {
        "ar": "البوابة",
        "en": "Gateway",
    },
    "dashboard.delete_chat_title": {
        "ar": "حذف المحادثة",
        "en": "Delete chat",
    },
    "dashboard.confirm_delete_thread": {
        "ar": "حذف الخطوات المحفوظة للمسار {thread_id}؟ لا تنتمي إليه أي محادثة.",
        "en": "Delete the saved steps of thread {thread_id}? No chat belongs to it.",
    },
    "dashboard.clear_all_title": {
        "ar": "مسح الخطوات المحفوظة",
        "en": "Clear saved steps",
    },
    "dashboard.live_connected": {
        "ar": "• مباشر",
        "en": "• Live",
    },
    "dashboard.live_disconnected": {
        "ar": "• غير متصل",
        "en": "• Disconnected",
    },
    "dashboard.live_connecting": {
        "ar": "• جارٍ الاتصال…",
        "en": "• Connecting…",
    },
    "dashboard.live_reconnecting": {
        "ar": "• جارٍ إعادة الاتصال…",
        "en": "• Reconnecting…",
    },
    "dashboard.kpi_beliefs": {
        "ar": "المعتقدات",
        "en": "Beliefs",
    },
    "dashboard.kpi_entities": {
        "ar": "الكيانات",
        "en": "Entities",
    },
    "dashboard.kpi_empty": {
        "ar": "فارغة",
        "en": "Empty",
    },
    "dashboard.kpi_isolated": {
        "ar": "معزولة",
        "en": "Isolated",
    },
    # What a one-time card takes; why it asked is its reasons' (chat.hitl_note_*).
    "dashboard.hitl_always_note": {
        "ar": "هذه البطاقة تقبل موافقة لمرة واحدة فقط — لا يستطيع YOLO تخطّيها.",
        "en": "This card takes a one-time approval only — YOLO cannot skip it.",
    },
    # A forget by text is approved in the chat, where its card draws every
    # form it forgets; the approvals panel draws none (the high review's L3).
    "dashboard.hitl_forget_in_chat": {
        "ar": "هذا ينسى ذكريات نهائيًا: أجب عنه في المحادثة، حيث تعرض بطاقته كل صيغة سينساها.",
        "en": "This forgets memories for good: answer it in the chat, where its card shows every form it forgets.",
    },
    # A trace's type and status (dashboard and its cards); a value with no
    # key is shown as it is, marked as content.
    "dashboard.trace_type_llm": {
        "ar": "استدعاء النموذج",
        "en": "Model call",
    },
    "dashboard.trace_type_tool": {
        "ar": "أداة",
        "en": "Tool",
    },
    "dashboard.trace_type_state": {
        "ar": "تغيّر الحالة",
        "en": "State change",
    },
    "dashboard.trace_type_compaction": {
        "ar": "ضغط السياق",
        "en": "Compaction",
    },
    "dashboard.trace_status_success": {
        "ar": "نجح",
        "en": "Success",
    },
    "dashboard.trace_status_error": {
        "ar": "خطأ",
        "en": "Error",
    },
    "dashboard.trace_status_warning": {
        "ar": "تحذير",
        "en": "Warning",
    },
    "dashboard.crawls.title": {"en": 'Knowledge crawls', "ar": 'زحف المعرفة'},
    "dashboard.crawls.rate": {"en": 'Pages stored or kept out by a rule: {rate} (target {target})', "ar": 'الصفحات المخزنة أو المستبعدة بقاعدة: {rate} (الهدف {target})'},
    "dashboard.crawls.none": {"en": 'No finished crawl yet.', "ar": 'لا يوجد زحف منتهٍ بعد.'},
    "dashboard.crawls.reasons": {"en": 'Why pages were not stored', "ar": 'لماذا لم تُخزَّن صفحات'},
    "dashboard.crawls.canary_passed": {"en": 'Daily crawl check passed: {when}', "ar": 'نجح فحص الزحف اليومي: {when}'},
    "dashboard.crawls.canary_failed": {"en": 'Daily crawl check failed: {when}', "ar": 'فشل فحص الزحف اليومي: {when}'},
    "dashboard.crawls.canary_never": {"en": 'Daily crawl check: not run yet', "ar": 'فحص الزحف اليومي: لم يُشغَّل بعد'},
    "dashboard.crawls.unavailable": {"en": 'Crawl outcomes are unavailable right now.', "ar": 'نتائج الزحف غير متاحة حالياً.'},
    "dashboard.quality_chat_deleted": {"en": "Chat deleted", "ar": "حُذفت المحادثة"},
    # Open problems (resilience plan G2).
    "problems.title": {"en": "Open problems", "ar": "المشكلات المفتوحة"},
    "problems.description": {
        "en": "What is still wrong, from wherever it is reported. A resolved problem leaves by itself.",
        "ar": "ما زال خاطئاً، من أي مكان أُبلغ عنه. المشكلة التي تُحل تختفي من تلقاء نفسها.",
    },
    "problems.loading": {"en": "Reading open problems…", "ar": "جارٍ قراءة المشكلات المفتوحة…"},
    "problems.empty": {"en": "Nothing is wrong right now.", "ar": "لا توجد مشكلة الآن."},
    "problems.error": {"en": "Open problems could not be read right now.", "ar": "تعذّرت قراءة المشكلات المفتوحة الآن."},
    "problems.unreadable": {"en": "Could not be read:", "ar": "تعذّرت قراءة:"},
    "problems.fix": {"en": "What fixes it:", "ar": "ما يصلحها:"},
    "problems.names": {"en": "It concerns:", "ar": "يخصّ:"},
    "problems.open": {"en": "Open", "ar": "فتح"},
    "problems.ack": {"en": "Acknowledge", "ar": "إقرار"},
    "problems.snooze": {"en": "Snooze for a day", "ar": "تأجيل ليوم"},
    "problems.acknowledged": {"en": "Acknowledged", "ar": "تم الإقرار"},
    "problems.snoozed": {"en": "Snoozed", "ar": "مؤجلة"},
    "problems.decide_failed": {"en": "That could not be saved.", "ar": "تعذّر حفظ ذلك."},
    "problems.show_hidden": {"en": "Show acknowledged and snoozed", "ar": "إظهار المُقرّة والمؤجلة"},
    "problems.hide_hidden": {"en": "Hide acknowledged and snoozed", "ar": "إخفاء المُقرّة والمؤجلة"},
    "problems.source.alert": {"en": "Alert", "ar": "تنبيه"},
    "problems.source.incident": {"en": "Running work", "ar": "الأعمال الجارية"},
    "problems.source.acquisition": {"en": "Research and crawls", "ar": "البحث والزحف"},
    "problems.source.requirements": {"en": "Install requirements not met", "ar": "متطلبات تثبيت غير مستوفاة"},
    "problems.source.advisory": {"en": "Security advisory", "ar": "تنبيه أمني"},
    "problems.source.observer": {"en": "Outside watch", "ar": "المراقبة من الخارج"},
    "problems.source.integrity": {"en": "Tools at Low integrity", "ar": "الأدوات بالمستوى المنخفض"},
    "problems.source.documents": {"en": "Documents", "ar": "المستندات"},
    "problems.todo.documents": {
        "en": "Open it to see why the job failed; once the cause is fixed, press Retry on its document's Jobs "
              "list, or Delete / Archive the document if you no longer need it.",
        "ar": "افتحه لترى سبب فشل المهمة؛ بعد إصلاح السبب اضغط «إعادة المحاولة» في قائمة مهام المستند، "
              "أو «حذف / أرشفة» المستند إن لم تعد تحتاجه.",
    },
    "problems.resolved.documents": {
        "en": "It closes when the job is retried or its document is deleted, or when its keeping time ends and "
              "it is cleared.",
        "ar": "تُغلق عند إعادة محاولة المهمة أو حذف مستندها، أو عند انتهاء مدة حفظها ومسحها.",
    },
    "problems.documents.dead_letter.zero": {
        "en": "No document failed after every retry",
        "ar": "لم يتعذّر عمل أي مستند بعد كل المحاولات",
    },
    "problems.documents.dead_letter.one": {
        "en": "A document could not be processed after every retry",
        "ar": "تعذّرت معالجة مستند بعد كل المحاولات",
    },
    "problems.documents.dead_letter.two": {
        "en": "{n} documents could not be processed after every retry",
        "ar": "تعذّرت معالجة مستندين بعد كل المحاولات",
    },
    "problems.documents.dead_letter.few": {
        "en": "{n} documents could not be processed after every retry",
        "ar": "تعذّرت معالجة {n} مستندات بعد كل المحاولات",
    },
    "problems.documents.dead_letter.many": {
        "en": "{n} documents could not be processed after every retry",
        "ar": "تعذّرت معالجة {n} مستندًا بعد كل المحاولات",
    },
    "problems.documents.dead_letter.other": {
        "en": "{n} documents could not be processed after every retry",
        "ar": "تعذّرت معالجة {n} مستند بعد كل المحاولات",
    },
    "problems.resolved.alert": {"en": "It closes when the service recovers.", "ar": "تُغلق عندما تتعافى الخدمة."},
    "problems.todo.alert": {
        "en": "Open it: the page it names is where it is fixed.",
        "ar": "افتحه: الصفحة التي يذكرها هي مكان إصلاحه.",
    },
    "problems.todo.incident": {
        "en": "Open it to see why it stopped; once the cause is fixed, retry it there, or close it.",
        "ar": "افتحه لترى سبب توقفه؛ بعد إصلاح السبب أعد تشغيله من هناك أو أغلقه.",
    },
    "problems.todo.acquisition": {
        "en": "Open it to read what was saved, then resume it or dismiss it.",
        "ar": "افتحه لتقرأ ما حُفظ، ثم استأنفه أو تجاهله.",
    },
    "problems.todo.requirements": {
        "en": "Open Settings → Packages: it names the command that installs what is missing.",
        "ar": "افتح الإعدادات ← الحزم: تذكر الأمر الذي يثبّت الناقص.",
    },
    "problems.todo.advisory": {
        "en": "Open Settings → Packages: each advisory there says whether a fixed version is released, and what to do.",
        "ar": "افتح الإعدادات ← الحزم: كل تنبيه هناك يذكر هل صدر إصدار يصلحه، وما العمل.",
    },
    "problems.todo.integrity": {
        "en": "Run the command it names on the PC that runs Kazma, then open the security report.",
        "ar": "شغّل الأمر الذي تذكره على الحاسوب الذي يشغّل كاظمه، ثم افتح تقرير الأمان.",
    },
    "problems.todo.observer": {
        "en": "Open Settings → Alerts to see what Kazma Watch saw from outside.",
        "ar": "افتح الإعدادات ← التنبيهات لترى ما رآه Kazma Watch من الخارج.",
    },
    "problems.resolved.incident": {
        "en": "It closes when the work moves on or you decide it.",
        "ar": "تُغلق عندما يتقدم العمل أو تقرر بشأنه.",
    },
    "problems.resolved.acquisition": {
        "en": "It closes when the job finishes or you dismiss it.",
        "ar": "تُغلق عندما ينتهي العمل أو تتجاهله.",
    },
    "problems.resolved.requirements": {
        "en": "It closes when the next start finds every requirement met.",
        "ar": "تُغلق عندما يجد التشغيل التالي كل المتطلبات مستوفاة.",
    },
    "problems.resolved.advisory": {
        "en": "It closes when the installed version is past the fix.",
        "ar": "تُغلق عندما يتجاوز الإصدار المثبت الإصلاح.",
    },
    "problems.resolved.integrity": {
        "en": "It closes when every marked folder is Low again and the probe passes.",
        "ar": "تُغلق عندما تعود كل المجلدات المُعلَّمة منخفضة وينجح الاختبار.",
    },
    "problems.resolved.observer": {
        "en": "It closes when the outside observer sees Kazma healthy again.",
        "ar": "تُغلق عندما يرى المراقب الخارجي أن كاظمه سليمة مجدداً.",
    },
}
