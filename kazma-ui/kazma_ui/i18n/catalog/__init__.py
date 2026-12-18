"""Translation catalog slices (audit O5)."""

from __future__ import annotations

from kazma_ui.i18n.catalog import activity as _activity
from kazma_ui.i18n.catalog import agents as _agents
from kazma_ui.i18n.catalog import alerts as _alerts
from kazma_ui.i18n.catalog import chat as _chat
from kazma_ui.i18n.catalog import chat_app_approvals as _chat_app_approvals
from kazma_ui.i18n.catalog import chat_links as _chat_links
from kazma_ui.i18n.catalog import colours as _colours
from kazma_ui.i18n.catalog import columns as _columns
from kazma_ui.i18n.catalog import common as _common
from kazma_ui.i18n.catalog import council as _council
from kazma_ui.i18n.catalog import dashboard as _dashboard
from kazma_ui.i18n.catalog import documents as _documents
from kazma_ui.i18n.catalog import guide as _guide
from kazma_ui.i18n.catalog import knowledge as _knowledge
from kazma_ui.i18n.catalog import language as _language
from kazma_ui.i18n.catalog import memory as _memory
from kazma_ui.i18n.catalog import memory_page as _memory_page
from kazma_ui.i18n.catalog import memory_tidy as _memory_tidy
from kazma_ui.i18n.catalog import packages as _packages
from kazma_ui.i18n.catalog import provider_setup as _provider_setup
from kazma_ui.i18n.catalog import research as _research
from kazma_ui.i18n.catalog import runs as _runs
from kazma_ui.i18n.catalog import scheduled as _scheduled
from kazma_ui.i18n.catalog import settings as _settings
from kazma_ui.i18n.catalog import setup as _setup
from kazma_ui.i18n.catalog import sign_in as _sign_in
from kazma_ui.i18n.catalog import support as _support
from kazma_ui.i18n.catalog import web_app as _web_app
from kazma_ui.i18n.catalog import history_import as _history_import
from kazma_ui.i18n.catalog import integrity as _integrity
from kazma_ui.i18n.catalog import automations as _automations
from kazma_ui.i18n.catalog import swarm as _swarm
from kazma_ui.i18n.catalog import task as _task
from kazma_ui.i18n.catalog import tool as _tool
from kazma_ui.i18n.catalog import tool_steps as _tool_steps
from kazma_ui.i18n.catalog import workspace as _workspace
from kazma_ui.i18n.catalog import x_studio as _x_studio
from kazma_ui.i18n.catalog import x_dataset as _x_dataset

__all__ = ["CATALOG_MODULES", "merged"]

CATALOG_MODULES = (
    _activity,
    _agents,
    _alerts,
    _chat,
    _chat_app_approvals,
    _chat_links,
    _colours,
    _columns,
    _sign_in,
    _common,
    _council,
    _dashboard,
    _documents,
    _guide,
    _knowledge,
    _language,
    _memory,
    _memory_page,
    _memory_tidy,
    _packages,
    _provider_setup,
    _research,
    _runs,
    _scheduled,
    _settings,
    _setup,
    _support,
    _web_app,
    _history_import,
    _integrity,
    _automations,
    _swarm,
    _task,
    _tool,
    _tool_steps,
    _workspace,
    _x_studio,
    _x_dataset,
)


def merged() -> dict[str, dict[str, str]]:
    """Merge every catalog slice into one TRANSLATIONS dict."""
    out: dict[str, dict[str, str]] = {}
    for module in CATALOG_MODULES:
        out.update(module.TRANSLATIONS)
    return out
