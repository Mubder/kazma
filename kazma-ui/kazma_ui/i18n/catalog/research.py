"""``research`` UI strings.

One slice of the translation catalog, extracted from the former
2,962-line ``kazma_ui/i18n.py`` (audit O5). Entries are verbatim;
``kazma_ui.i18n`` merges every slice back into ``TRANSLATIONS``.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "research.ui.results_unavailable": {"en": "Some results could not be loaded. Displayed results may be incomplete; use Refresh to retry.", "ar": "تعذر تحميل بعض النتائج. قد تكون النتائج المعروضة ناقصة؛ أعد المحاولة بزر التحديث."},
    "research.ui.connection_interrupted": {"en": "Live progress connection interrupted; reconnecting. Displayed progress may be stale.", "ar": "انقطع اتصال التقدم المباشر؛ جارٍ إعادة الاتصال. قد يكون التقدم المعروض قديماً."},
    "research.monitor.alerts_unavailable": {"en": "Alerts could not be refreshed; displayed notifications may be stale.", "ar": "تعذر تحديث التنبيهات؛ قد تكون الإشعارات المعروضة قديمة."},
    "research.ui.acquisition_title": {"en": "Web acquisition usage and errors", "ar": "استخدام جلب الويب وأخطاؤه"},
    "research.ui.acquisition_hint": {"en": "Status reads saved evidence locally. Refresh credits explicitly contacts Firecrawl when permitted; unavailable balances and charges stay unknown.", "ar": "تقرأ الحالة الأدلة المحفوظة محلياً. يتصل تحديث الرصيد بـ Firecrawl عند السماح؛ تبقى الأرصدة والرسوم غير المتاحة مجهولة."},
    "research.ui.read_cached_status": {"en": "Read cached status", "ar": "قراءة الحالة المحفوظة"},
    "research.ui.refresh_credits": {"en": "Refresh Firecrawl credits", "ar": "تحديث رصيد Firecrawl"},
    "research.ui.status_unavailable": {"en": "Status unavailable; inspect storage and provider errors.", "ar": "الحالة غير متاحة؛ راجع أخطاء التخزين والمزود."},
    "research.ui.resume": {"en": "Resume", "ar": "استئناف"},
    "research.ui.resume_failed": {"en": "Resume failed", "ar": "تعذر الاستئناف"},
    "research.ui.state_interrupted": {"en": "Interrupted; explicit resume required", "ar": "توقف البحث؛ يلزم استئناف صريح"},
    "research.ui.state_partial": {"en": "Partial; inspect missing sources", "ar": "بحث جزئي؛ راجع المصادر الناقصة"},
    "research.about_browse": {
        "ar": "<strong>تصفّح</strong> أوراق المسار والجلسات الحية ومخرجات بحث السرب.",
        "en": "<strong>Browse</strong> pipeline papers, live sessions, and swarm research outputs.",
    },
    "research.about_compare": {
        "ar": "<strong>قارن</strong> تشغيلتي سرب جنباً إلى جنب — التكلفة والرموز والمدة ونص المخرج.",
        "en": "<strong>Compare</strong> two swarm runs side-by-side — cost, tokens, duration, and output text.",
    },
    "research.about_desc": {
        "ar": "تشغيلات البحث العميق من هذه اللوحة (أو المحادثة / <code>/research deep</code>) تنتج تقارير متعددة المصادر. مهام بحث السرب تظهر هنا أيضاً بكامل قابلية التتبع:",
        "en": "Deep research runs from this panel (or chat / <code>/research deep</code>) produce multi-source reports. Swarm research tasks also land here with full traceability:",
    },
    "research.about_export": {
        "ar": "<strong>صدّر</strong> أي نتيجة إلى DOCX أو PDF أو Markdown للاستخدام الأكاديمي أو التقارير.",
        "en": "<strong>Export</strong> any result to DOCX, PDF, or Markdown for academic or reporting use.",
    },
    "research.about_note": {
        "ar": "الجلسات العميقة: <code>kazma-data/research_sessions.db</code> + التقارير تحت <code>research/reports/</code>. مهام السرب: <code>metadata.kind=research</code> في TaskStore.",
        "en": "Deep sessions: <code>kazma-data/research_sessions.db</code> + reports under <code>research/reports/</code>. Swarm tasks: <code>metadata.kind=research</code> in TaskStore.",
    },
    "research.about_title": {
        "ar": "نتائج الأبحاث",
        "en": "Research Results",
    },
    "research.archive": {
        "ar": "أرشفة",
        "en": "Archive",
    },
    "research.archived": {
        "ar": "المؤرشف",
        "en": "Archived",
    },
    "research.archived_msg": {
        "ar": "تمت أرشفة البحث",
        "en": "Research archived",
    },
    "research.cancel": {
        "ar": "إلغاء",
        "en": "Cancel",
    },
    "research.cancelled": {
        "ar": "أُلغي البحث",
        "en": "Research cancelled",
    },
    "research.cmp_cost_usd": {
        "ar": "التكلفة (دولار أمريكي)",
        "en": "Cost (USD)",
    },
    "research.cmp_tokens": {
        "ar": "الرموز",
        "en": "Tokens",
    },
    "research.cmp_duration_s": {
        "ar": "المدة (ثانية)",
        "en": "Duration (s)",
    },
    "research.cmp_workers": {
        "ar": "العمّال",
        "en": "Workers",
    },
    "research.cmp_output_length": {
        "ar": "طول المخرجات",
        "en": "Output length",
    },
    "research.cmp_output_changed": {
        "ar": "تغيّرت المخرجات",
        "en": "Output changed",
    },
    "research.cmp_yes": {
        "ar": "نعم",
        "en": "yes",
    },
    "research.cmp_no": {
        "ar": "لا",
        "en": "no",
    },
    "research.compare_desc": {
        "ar": "قارن تشغيلتين بحثيتين لرؤية كيف تختلف المخرجات والتكلفة والمدة.",
        "en": "Compare two research runs to see how outputs, cost, and duration differ.",
    },
    "research.comparing": {
        "ar": "جارٍ المقارنة…",
        "en": "Comparing…",
    },
    "research.delta": {
        "ar": "الفرق",
        "en": "Delta",
    },
    "research.depth_brief": {
        "ar": "مختصر",
        "en": "Brief",
    },
    "research.depth_deep": {
        "ar": "عميق",
        "en": "Deep",
    },
    "research.web_search_tag": {
        "ar": "بحث ويب",
        "en": "Web search",
    },
    "research.depth_label": {
        "ar": "العمق",
        "en": "Depth",
    },
    "research.identical": {
        "ar": "النتائج متطابقة.",
        "en": "Results are identical.",
    },
    "research.metric": {
        "ar": "المقياس",
        "en": "Metric",
    },
    "research.no_archived": {
        "ar": "لا توجد أبحاث مؤرشفة.",
        "en": "No archived research.",
    },
    "research.no_results": {
        "ar": "لا توجد نتائج أبحاث بعد. اطلب من الوكيل البحث عن شيء ما باستخدام السرب.",
        "en": "No research results yet. Ask the agent to research something using the Swarm.",
    },
    "research.open_md": {
        "ar": "فتح التقرير",
        "en": "Open report",
    },
    "research.refresh": {
        "ar": "تحديث",
        "en": "Refresh",
    },
    "research.restore": {
        "ar": "استعادة",
        "en": "Restore",
    },
    "research.restored_msg": {
        "ar": "تمت استعادة البحث",
        "en": "Research restored",
    },
    "research.run_a": {
        "ar": "التشغيلة أ",
        "en": "Run A",
    },
    "research.run_b": {
        "ar": "التشغيلة ب",
        "en": "Run B",
    },
    "research.search_placeholder": {
        "ar": "ابحث في الأبحاث...",
        "en": "Search research...",
    },
    "research.sources_label": {
        "ar": "أقصى مصادر",
        "en": "Max sources",
    },
    "research.start_btn": {
        "ar": "ابدأ",
        "en": "Start",
    },
    "research.start_done": {
        "ar": "اكتمل البحث",
        "en": "Research complete",
    },
    "research.start_error": {
        "ar": "فشل البحث",
        "en": "Research failed",
    },
    "research.start_running": {
        "ar": "البحث جارٍ…",
        "en": "Research running…",
    },
    "research.start_title": {
        "ar": "بدء بحث عميق",
        "en": "Start deep research",
    },
    "research.tab_about": {
        "ar": "حول",
        "en": "About",
    },
    "research.tab_archived": {
        "ar": "المؤرشف",
        "en": "Archived",
    },
    "research.tab_compare": {
        "ar": "مقارنة",
        "en": "Compare",
    },
    "research.tab_results": {
        "ar": "النتائج",
        "en": "Results",
    },
    "research.text_diff": {
        "ar": "فروقات النص",
        "en": "Text Diff",
    },
    "research.title": {
        "ar": "نتائج الأبحاث",
        "en": "Research Results",
    },
    "research.topic_label": {
        "ar": "الموضوع",
        "en": "Topic",
    },
    "research.topic_placeholder": {
        "ar": "مثال: تطور GIL في بايثون والتحرير من الخيوط",
        "en": "e.g. Python GIL evolution and free-threading",
    },
    "research.view_report": {
        "ar": "عرض التقرير",
        "en": "View report",
    },
    "research.exporting_to": {
        "ar": "جارٍ التصدير إلى {format}…",
        "en": "Exporting to {format}…",
    },
    "research.export_failed_error": {
        "ar": "فشل التصدير: {error}",
        "en": "Export failed: {error}",
    },
    "research.exported": {
        "ar": "صُدّر: {name}",
        "en": "Exported: {name}",
    },
    "research.papers_list_error": {
        "ar": "قائمة الأوراق: {error}",
        "en": "Papers list: {error}",
    },
    "research.ui.no_running_session": {
        "ar": "لا جلسة تعمل",
        "en": "No running session",
    },
    "research.ui.cancel_failed": {
        "ar": "فشل الإلغاء",
        "en": "Cancel failed",
    },
    "research.ui.enter_a_research_topic": {
        "ar": "أدخل موضوع البحث",
        "en": "Enter a research topic",
    },
    "research.ui.could_not_start_research": {
        "ar": "تعذّر بدء البحث",
        "en": "Could not start research",
    },
    "research.ui.session_not_found": {
        "ar": "الجلسة غير موجودة",
        "en": "Session not found",
    },
    "research.ui.deep_research": {
        "ar": "بحث معمّق",
        "en": "Deep research",
    },
    "research.ui.could_not_load_session": {
        "ar": "تعذّر تحميل الجلسة",
        "en": "Could not load session",
    },
    "research.ui.paper_not_found": {
        "ar": "الورقة غير موجودة",
        "en": "Paper not found",
    },
    "research.ui.paper": {
        "ar": "ورقة",
        "en": "Paper",
    },
    "research.ui.loading": {
        "ar": "جارٍ التحميل…",
        "en": "Loading…",
    },
    "research.ui.could_not_load_report_file": {
        "ar": "تعذّر تحميل ملف التقرير.",
        "en": "Could not load report file.",
    },
    "research.ui.could_not_load_paper": {
        "ar": "تعذّر تحميل الورقة",
        "en": "Could not load paper",
    },
    "research.ui.could_not_load": {
        "ar": "تعذّر التحميل",
        "en": "Could not load",
    },
    "research.ui.research": {
        "ar": "بحث",
        "en": "Research",
    },
    "research.ui.select_a_research_result_first": {
        "ar": "اختر نتيجة بحث أولًا",
        "en": "Select a research result first",
    },
    "research.ui.export_request_failed": {
        "ar": "فشل طلب التصدير",
        "en": "Export request failed",
    },
    "research.ui.delete_failed": {
        "ar": "فشل الحذف: ",
        "en": "Delete failed: ",
    },
    "research.ui.deleted": {
        "ar": "حُذف",
        "en": "Deleted",
    },
    "research.ui.delete_failed_2": {
        "ar": "فشل الحذف",
        "en": "Delete failed",
    },
    "research.ui.archive_failed": {
        "ar": "فشلت الأرشفة: ",
        "en": "Archive failed: ",
    },
    "research.ui.archive_failed_2": {
        "ar": "فشلت الأرشفة",
        "en": "Archive failed",
    },
    "research.ui.restore_failed": {
        "ar": "فشل الاسترجاع: ",
        "en": "Restore failed: ",
    },
    "research.ui.restore_failed_2": {
        "ar": "فشل الاسترجاع",
        "en": "Restore failed",
    },
    "research.ui.pick_two_runs": {
        "ar": "اختر تشغيلتين",
        "en": "Pick two runs",
    },
    "research.ui.compare_failed": {
        "ar": "فشلت المقارنة",
        "en": "Compare failed",
    },
    "research.ui.no_prompt": {
        "ar": "(بلا طلب)",
        "en": "(no prompt)",
    },
    "research.ui.kind_session": {
        "ar": "جلسة",
        "en": "session",
    },
    "research.ui.kind_finished_paper": {
        "ar": "ورقة مكتملة",
        "en": "finished paper",
    },
    "research.ui.detail_finished_paper": {
        "ar": "ورقة مكتملة، كُتبت من عملية البحث هذه",
        "en": "Finished paper, written from this research run",
    },
    "research.ui.open_pdf": {
        "ar": "افتح الورقة (PDF)",
        "en": "Open the paper (PDF)",
    },
    "research.ui.working_report": {
        "ar": "تقرير العمل (المصادر والأدلة)",
        "en": "Working report (sources and evidence)",
    },
    "research.ui.kind_web_search": {
        "ar": "بحث ويب من المحادثة",
        "en": "web search from chat",
    },
    "research.ui.web_searches": {
        "ar": "عمليات البحث على الويب من المحادثة",
        "en": "Web searches from chat",
    },
    "research.ui.show_older": {
        "ar": "عرض الأقدم",
        "en": "Show older",
    },
    "research.ui.web_searches_note": {
        "ar": "كل واحدة منها قائمة نتائج بحث واحد على الويب أجراه كاظمه أثناء الرد في محادثة، وليست تقريرًا بحثيًا. التقارير وعمليات البحث المعمّق مدرجة أعلاه.",
        "en": "Each is the result list of one web search Kazma ran while answering in a chat, not a research report. Reports and research runs are listed above.",
    },
    "research.ui.detail_web_search": {
        "ar": "بحث ويب من المحادثة: نتائج بحث واحد، وليست تقريرًا بحثيًا",
        "en": "Web search from chat: the results of one search, not a research report",
    },
    "research.ui.results_n.zero": {
        "ar": "لا نتائج",
        "en": "{n} results",
    },
    "research.ui.results_n.one": {
        "ar": "نتيجة واحدة",
        "en": "1 result",
    },
    "research.ui.results_n.two": {
        "ar": "نتيجتان",
        "en": "{n} results",
    },
    "research.ui.results_n.few": {
        "ar": "{n} نتائج",
        "en": "{n} results",
    },
    "research.ui.results_n.many": {
        "ar": "{n} نتيجةً",
        "en": "{n} results",
    },
    "research.ui.results_n.other": {
        "ar": "{n} نتيجة",
        "en": "{n} results",
    },
    "research.ui.kind_pipeline": {
        "ar": "خط المعالجة",
        "en": "pipeline",
    },
    "research.ui.sources_n.zero": {
        "ar": "لا مصادر",
        "en": "{n} sources",
    },
    "research.ui.sources_n.one": {
        "ar": "مصدر واحد",
        "en": "1 source",
    },
    "research.ui.sources_n.two": {
        "ar": "مصدران",
        "en": "{n} sources",
    },
    "research.ui.sources_n.few": {
        "ar": "{n} مصادر",
        "en": "{n} sources",
    },
    "research.ui.sources_n.many": {
        "ar": "{n} مصدرًا",
        "en": "{n} sources",
    },
    "research.ui.sources_n.other": {
        "ar": "{n} مصدر",
        "en": "{n} sources",
    },
    "research.ui.rubric": {
        "ar": "التقييم {n}",
        "en": "rubric {n}",
    },
    "research.ui.rubric_passed": {
        "ar": "التقييم {n} ناجح",
        "en": "rubric {n} passed",
    },
    "research.ui.rubric_failed": {
        "ar": "التقييم {n} راسب",
        "en": "rubric {n} failed",
    },
    "research.ui.paper_tag": {
        "ar": "ورقة",
        "en": "Paper",
    },
    "research.ui.state_done": {
        "ar": "تم",
        "en": "done",
    },
    "research.ui.state_complete": {
        "ar": "اكتمل",
        "en": "complete",
    },
    "research.ui.state_running": {
        "ar": "قيد التشغيل",
        "en": "running",
    },
    "research.ui.state_pending": {
        "ar": "قيد الانتظار",
        "en": "pending",
    },
    "research.ui.state_error": {
        "ar": "خطأ",
        "en": "error",
    },
    "research.ui.state_failed": {
        "ar": "فشل",
        "en": "failed",
    },
    "research.ui.cancelling": {
        "ar": "جارٍ الإلغاء؛ بانتظار اكتمال التنظيف…",
        "en": "Cancelling; waiting for cleanup…",
    },
    "research.ui.state_cancelling": {
        "ar": "جارٍ الإلغاء",
        "en": "cancelling",
    },
    "research.ui.state_cancelled": {
        "ar": "أُلغي",
        "en": "cancelled",
    },
    "research.ui.state_paper": {
        "ar": "ورقة",
        "en": "paper",
    },
    "research.ui.state_queued": {
        "ar": "في الطابور",
        "en": "queued",
    },
    "research.ui.state_start": {
        "ar": "البدء",
        "en": "start",
    },
    "research.ui.state_preflight": {
        "ar": "فحص مسبق",
        "en": "preflight",
    },
    "research.ui.state_plan": {
        "ar": "التخطيط",
        "en": "plan",
    },
    "research.ui.state_discover": {
        "ar": "الاستكشاف",
        "en": "discover",
    },
    "research.ui.state_acquire": {
        "ar": "جلب الصفحات",
        "en": "acquire",
    },
    "research.ui.state_map": {
        "ar": "تلخيص المصادر",
        "en": "map",
    },
    "research.ui.state_reduce": {
        "ar": "التوليف",
        "en": "reduce",
    },
    "research.ui.state_verify": {
        "ar": "التحقق",
        "en": "verify",
    },
    "research.ui.state_assemble": {
        "ar": "كتابة التقرير",
        "en": "assemble",
    },
    "research.ui.state_export": {
        "ar": "التصدير",
        "en": "export",
    },
    "research.ui.detail_session": {
        "ar": "جلسة",
        "en": "Session",
    },
    "research.ui.detail_stage": {
        "ar": "المرحلة: {stage}",
        "en": "Stage: {stage}",
    },
    "research.ui.detail_sources": {
        "ar": "المصادر: {n}",
        "en": "Sources: {n}",
    },
    "research.ui.detail_paper": {
        "ar": "ورقة من خط المعالجة",
        "en": "Pipeline paper",
    },
    "research.ui.no_output_yet": {
        "ar": "(لا مخرجات بعد)",
        "en": "(no output yet)",
    },
    "research.ui.archive": {
        "ar": "أرشفة",
        "en": "Archive",
    },
    "research.ui.restore": {
        "ar": "استعادة",
        "en": "Restore",
    },
    "research.ui.delete": {
        "ar": "حذف",
        "en": "Delete",
    },
    "research.ui.delete_confirm": {
        "ar": "حذف نتيجة البحث هذه؟",
        "en": "Delete this research result?",
    },
    # A result's summary line (2026-10-01).
    "research.ui.meta_cost": {
        "ar": "التكلفة: {cost}",
        "en": "Cost: {cost}",
    },
    "research.ui.meta_tokens": {
        "ar": "الرموز: {n}",
        "en": "Tokens: {n}",
    },
    "research.ui.meta_duration": {
        "ar": "المدة: {s} ث",
        "en": "Duration: {s}s",
    },
    "research.ui.meta_workers": {
        "ar": "العاملون: {names}",
        "en": "Workers: {names}",
    },
    "research.ui.no_output": {
        "ar": "(لا مخرجات)",
        "en": "(no output)",
    },
    "research.canary.title": {"en": 'Daily crawl check', "ar": 'فحص الزحف اليومي'},
    "research.canary.hint": {"en": 'Once a day Kazma crawls one known page the way it crawls your libraries, into a private store, and alerts you the same day if it fails.', "ar": 'يزحف كاظمه مرة يومياً إلى صفحة معروفة بالطريقة التي يزحف بها إلى مكتباتك، في مخزن خاص، وينبهك في اليوم نفسه إن فشل.'},
    "research.canary.load": {"en": 'Show the daily check', "ar": 'عرض الفحص اليومي'},
    "research.canary.enabled": {"en": 'Run the check every day', "ar": 'تشغيل الفحص يومياً'},
    "research.canary.url": {"en": 'Page', "ar": 'الصفحة'},
    "research.canary.marker": {"en": 'Words the page holds', "ar": 'كلمات تحتويها الصفحة'},
    "research.canary.save": {"en": 'Save', "ar": 'حفظ'},
    "research.canary.run": {"en": 'Check now', "ar": 'افحص الآن'},
    "research.canary.passed": {"en": 'Last check passed: {when}', "ar": 'نجح آخر فحص: {when}'},
    "research.canary.failed": {"en": 'Last check failed: {when}', "ar": 'فشل آخر فحص: {when}'},
    "research.canary.never": {"en": 'Not checked yet', "ar": 'لم يُفحص بعد'},
    "research.canary.save_failed": {"en": 'Could not save the daily check', "ar": 'تعذر حفظ الفحص اليومي'},
    "research.canary.run_failed": {"en": 'The check could not run', "ar": 'تعذر تشغيل الفحص'},
    "research.monitor.title": {"en": "Progress and result alerts", "ar": "تنبيهات التقدم والنتائج"},
    "research.monitor.hint": {"en": "Alerts persist in the notification bell. Delivery uses your existing operational alert routes. This monitor only reads local evidence; it never refreshes provider balances.", "ar": "تُحفظ التنبيهات في جرس الإشعارات، ويستخدم الإرسال مسارات تنبيهات التشغيل الحالية. يقرأ المراقب الأدلة المحلية فقط ولا يحدّث رصيد الخدمات."},
    "research.monitor.load": {"en": "Read alert settings", "ar": "قراءة إعدادات التنبيهات"},
    "research.monitor.enabled": {"en": "Monitor research and crawls", "ar": "مراقبة الأبحاث والزحف"},
    "research.monitor.completed": {"en": "Notify when completed", "ar": "التنبيه عند الاكتمال"},
    "research.monitor.stall": {"en": "Warn after no observed progress (seconds)", "ar": "التنبيه بعد انقطاع التقدم المرصود (ثوانٍ)"},
    "research.monitor.credits": {"en": "Low-credit threshold (fresh balances only)", "ar": "حد تنبيه الرصيد المنخفض (للأرصدة الحديثة فقط)"},
    "research.monitor.save": {"en": "Save alert settings", "ar": "حفظ إعدادات التنبيهات"},
    "research.monitor.saved": {"en": "Alert settings saved.", "ar": "حُفظت إعدادات التنبيهات."},
    "research.monitor.save_failed": {"en": "Alert settings could not be saved; check values and retry.", "ar": "تعذّر حفظ إعدادات التنبيهات؛ راجع القيم وأعد المحاولة."},
    "research.monitor.last_checked": {"en": "Last local monitor check", "ar": "آخر فحص محلي للمراقب"},
    "research.monitor.not_observed": {"en": "No monitor check recorded yet.", "ar": "لم يُسجل فحص للمراقب بعد."},
    "research.search_archived": {
        "ar": "ابحث في الأبحاث المؤرشفة",
        "en": "Search archived research",
    },
}
