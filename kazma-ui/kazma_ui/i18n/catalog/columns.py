"""``columns`` UI strings: the resizable columns' handles.

Each handle (``components/col_resizer.html``) is a focusable separator named
``columns.<column id>`` (its ``-`` written ``_``), the ids of ``static/js/modules/resizable_columns.js``
COLUMNS; ``columns.hint`` is its tooltip.
"""

from __future__ import annotations

TRANSLATIONS: dict[str, dict[str, str]] = {
    "columns.hint": {
        "en": "Drag to resize. Double-click to reset.",
        "ar": "اسحب لتغيير العرض. انقر مرتين للاستعادة.",
    },
    "columns.shell_sidebar": {"en": "Side menu width", "ar": "عرض القائمة الجانبية"},
    "columns.chat_details": {"en": "Task details width", "ar": "عرض تفاصيل المهمة"},
    "columns.chat_sessions": {"en": "Chat list width", "ar": "عرض قائمة المحادثات"},
    "columns.ide_tree": {"en": "File tree width", "ar": "عرض شجرة الملفات"},
    "columns.ide_chat": {"en": "AI chat panel width", "ar": "عرض لوحة محادثة الذكاء الاصطناعي"},
    "columns.documents_list": {"en": "Document list width", "ar": "عرض قائمة المستندات"},
    "columns.xstudio_collections": {"en": "Collections list width", "ar": "عرض قائمة المجموعات"},
    "columns.xstudio_composer": {"en": "Composer width", "ar": "عرض محرر المنشورات"},
    "columns.swarm_task": {"en": "Task settings width", "ar": "عرض إعدادات المهمة"},
    "columns.swarm_workflow": {"en": "Pipeline editor width", "ar": "عرض محرر خط العمل"},
    "columns.swarm_playground": {"en": "Playground settings width", "ar": "عرض إعدادات ساحة التجربة"},
    "columns.swarm_workers": {"en": "Workers list width", "ar": "عرض قائمة العاملين"},
    "columns.swarm_templates": {"en": "Templates list width", "ar": "عرض قائمة القوالب"},
    "columns.agents_tools": {"en": "Tool history width", "ar": "عرض سجل الأدوات"},
    "columns.agents_runtime": {"en": "Runtime overview width", "ar": "عرض نظرة التشغيل"},
    "columns.settings_nav": {"en": "Settings list width", "ar": "عرض قائمة الإعدادات"},
    "columns.settings_providers": {"en": "Provider list width", "ar": "عرض قائمة المزوّدين"},
}
