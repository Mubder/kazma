"""Settings tab — SelectionList for feature toggles, persisted to ConfigStore.

Enhanced with theme switching and user preferences.
"""

from __future__ import annotations

import logging
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll, Container
from textual.widgets import SelectionList, Static, Label, Input

from kazma_tui.i18n import word, handoff
from kazma_tui.client import request
from kazma_tui.acquisition_status import AcquisitionStatus


__all__ = ["SettingsPanel"]

logger = logging.getLogger(__name__)

# Toggling this off removes the human-approval gate for danger tools
# (file writes, shell exec, code exec) — see AGENTS.md "HITL Approval
# Gates". Disabling it is a safety-relevant action, so it needs an
# explicit confirmation rather than taking effect on a single checkbox
# click like the other feature toggles.
_HITL_KEY = "safety.hitl_enabled"


class SettingsPanel(VerticalScroll):
    """Settings: SelectionList toggles read/written to ConfigStore.
    
    Features:
    - Feature toggles persisted to ConfigStore
    - Theme switching with preview
    - User preferences management
    """

    DEFAULT_CSS = """
    SettingsPanel {
        height: 1fr;
        background: $surface;
        padding: 1 2;
    }
    SettingsPanel .settings-section {
        margin: 1 0;
        padding: 1 2;
        background: $panel;
        border: tall $border;
    }
    SettingsPanel .settings-title {
        color: $primary;
        text-style: bold;
        margin-bottom: 1;
    }
    SettingsPanel .settings-hint {
        color: $text-muted;
        margin-bottom: 1;
        height: auto;
    }
    SettingsPanel .section-label {
        color: $primary;
        text-style: bold;
        height: 1;
        margin-bottom: 1;
    }
    SettingsPanel .theme-buttons {
        align: left middle;
        height: auto;
        padding: 1 0;
    }
    SettingsPanel .theme-buttons Button {
        margin: 0 1 0 0;
        min-width: 12;
    }
    """

    BINDINGS = [
        Binding("r", "refresh_settings", show=False),
    ]

    SETTINGS = [
        ("opt.memory.enabled", "memory.enabled", True),
        ("opt.memory.per_turn_retrieval", "memory.per_turn_retrieval", True),
        ("opt.memory.auto_store", "memory.auto_store", True),
        ("opt.memory.consolidation.enabled", "memory.consolidation.enabled", True),
        ("opt.memory.consolidation.use_llm", "memory.consolidation.use_llm", True),
        ("opt.memory.v2.use_new_stack", "memory.v2.use_new_stack", False),
        ("opt.memory.v2.skip_llm_if_heuristic_extracted", "memory.v2.skip_llm_if_heuristic_extracted", False),
        ("opt.cost.breaker_enabled", "cost.breaker_enabled", True),
        ("opt.safety.hitl_enabled", "safety.hitl_enabled", True),
    ]
    # Removed 2026-11 (roadmap theme 4, tests/test_settings_keys_have_readers.py):
    # "auto-summarization", "tracing" and "cron" switches wrote keys nothing
    # read -- the scheduler always runs and tracing has no on/off setting.

    # V2 numeric tunables: (label, configstore key, type, default)
    V2_NUMERIC = [
        ("opt.memory.v2.recall_ttl_days", "memory.v2.recall_ttl_days", int, "90"),
        ("opt.memory.v2.episodic_ttl_days", "memory.v2.episodic_ttl_days", int, "30"),
        ("opt.memory.v2.archive_after_days", "memory.v2.archive_after_days", int, "180"),
        ("opt.memory.v2.extraction_every_n_turns", "memory.v2.extraction_every_n_turns", int, "1"),
        ("opt.memory.v2.ppr_alpha", "memory.v2.ppr_alpha", float, "0.15"),
        ("opt.memory.v2.entity_vector_merge_threshold", "memory.v2.entity_vector_merge_threshold", float, "0.12"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._last_saved: dict[str, bool] = {}
        self._live_settings: dict[str, Any] | None = None
        self._settings_source = "unavailable"
        self._loading = False

    def _persist_setting(self, key: str, value: Any, category: str) -> str:
        """Write via the live server; when no server answers, to this
        process's ConfigStore through the same value check
        (kazma_core.settings_validation). A value the server refuses is
        refused here too -- never written locally behind its back.

        The payload went in positionally to a keyword-only parameter, so every
        save raised TypeError, was written locally and reported "server
        unreachable" (2026-10-01).

        Only "nothing listens" (``LocalApiUnreachable``) writes locally. Any
        other failure -- an answered refusal (``LocalApiRefused``), a
        401/403 from a mismatched secret, a 5xx, a slow server -- is a server
        that answered, and is raised for the panel to show: writing locally then skipped the server's admin check, its
        change listeners and its cache (audit 2026-10-26 AUD-035)."""
        from kazma_core.runtime.local_api import LocalApiUnreachable, request_json

        try:
            request_json(
                "PUT",
                "/api/settings/single",
                payload={"key": key, "value": value, "category": category},
                timeout=2.0,
            )
        except LocalApiUnreachable:
            logger.debug("TUI settings live PUT: no server answers", exc_info=True)
            from kazma_core.config_store import get_config_store
            from kazma_core.settings_validation import validate_setting

            checked, forced = validate_setting(key, value)
            get_config_store().set(key, checked, category=forced or category)
            return "local"
        if self._live_settings is not None:
            self._live_settings[key] = value
        self._settings_source = "server"
        return "server"

    def _v2_key_for_input(self, input_id: str) -> tuple[str, type] | None:
        """Resolve a v2-input widget id back to its (configstore key, cast)."""
        for _label, key, cast, _default in self.V2_NUMERIC:
            if input_id == "v2-input-" + key.replace(".", "-"):
                return key, cast
        return None

    def compose(self) -> ComposeResult:
        yield Static(word("nav.settings"), classes="section-label", id="settings-title")
        yield AcquisitionStatus()
        yield Static(handoff("settings.web"), markup=False, classes="settings-hint")
        yield Static("…", id="settings-state", markup=False)
        yield SelectionList(id="settings-toggles", disabled=True)
        with Container(classes="settings-section"):
            for label, key, _cast, _default in self.V2_NUMERIC:
                yield Label(word(label), markup=False, id="label-" + key.replace(".", "-"))
                yield Input(id="v2-input-" + key.replace(".", "-"), disabled=True, classes="v2-numeric-input")

    def on_mount(self) -> None:
        self.action_refresh_settings()

    def action_refresh_settings(self) -> None:
        if not self._loading:
            self.run_worker(self.refresh_data(), group="settings", exclusive=True)

    def _display(self) -> None:
        options = self.query_one("#settings-toggles", SelectionList)
        with options.prevent(SelectionList.SelectedChanged):
            options.clear_options()
            for label, key, default in self.SETTINGS:
                options.add_option((word(label), key, self._last_saved.get(key, default)))
        self.query_one("#settings-title", Static).update(word("nav.settings"))
        for label, key, _cast, default in self.V2_NUMERIC:
            suffix = key.replace(".", "-")
            self.query_one("#label-" + suffix, Label).update(word(label))
            self.query_one("#v2-input-" + suffix, Input).value = str((self._live_settings or {}).get(key, default))

    def _lock_controls(self, locked: bool) -> None:
        self._loading = locked
        self.query_one("#settings-toggles", SelectionList).disabled = locked
        for field in self.query(".v2-numeric-input"):
            field.disabled = locked

    async def refresh_data(self) -> None:
        if self._loading:
            return
        self._lock_controls(True)
        state = self.query_one("#settings-state", Static)
        state.update("…")
        try:
            grouped = await request("GET", "/api/settings")
            flat = {k: v for group in grouped.values() if isinstance(group, dict) for k, v in group.items()}
            if not flat:
                raise ValueError("Unavailable settings")
            self._live_settings = flat
            self._last_saved = {key: bool(flat.get(key, default)) for _, key, default in self.SETTINGS}
            self._settings_source = "server"
            self._display()
            state.update(word("settings.loaded"))
            self._lock_controls(False)
        except Exception as exc:
            logger.warning("Settings unavailable (%s)", type(exc).__name__)
            self._settings_source = "unavailable"
            self._loading = False
            state.update(word("settings.unavailable") + " " + handoff("settings.web"))

    async def _save(self, key: str, value: Any) -> bool:
        if self._settings_source != "server" or key == _HITL_KEY:
            self.notify(handoff("settings.web"), severity="warning")
            return False
        self._lock_controls(True)
        try:
            result = await request("PUT", "/api/settings/single",
                                   {"key": key, "value": value, "category": key.split(".", 1)[0]})
            if result.get("status") != "ok":
                raise ValueError("Unconfirmed settings update")
            if self._live_settings is not None:
                self._live_settings[key] = value
            self.notify(word("settings.saved"))
            return True
        except Exception as exc:
            logger.warning("Settings not confirmed (%s)", type(exc).__name__)
            self.notify(word("settings.refused") + " " + handoff("settings.web"), severity="error")
            return False
        finally:
            self._lock_controls(False)

    async def on_selection_list_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        if self._loading:
            return
        sel = event.selection_list
        for key, previous in self._last_saved.items():
            value = key in sel.selected
            if value != previous:
                if await self._save(key, value):
                    self._last_saved[key] = value
                else:
                    with sel.prevent(SelectionList.SelectedChanged):
                        (sel.select if previous else sel.deselect)(key)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        meta = self._v2_key_for_input(event.input.id or "")
        if meta is None or self._loading:
            return
        key, cast = meta
        try:
            saved = await self._save(key, cast(event.value.strip()))
        except (TypeError, ValueError):
            self.notify(word("settings.refused"), severity="error")
            saved = False
        if not saved:
            default = next(d for _, k, _, d in self.V2_NUMERIC if k == key)
            event.input.value = str((self._live_settings or {}).get(key, default))
