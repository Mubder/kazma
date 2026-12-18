"""Kazma TUI — Professional terminal dashboard for the Kazma agent framework.

Architecture (v3 shell):
    KazmaHeader · NavRail + Tabs (Dashboard | Memory | Chat | …)
    · StatusBar · Footer

Visual system lives in ``theme.py`` (design tokens + global TCSS).
"""

from __future__ import annotations

import asyncio
import logging

import httpx
import sys
from typing import Any, Optional

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.widgets import Footer, RichLog, TabbedContent, TabPane

from kazma_tui.chat import ChatPanel
from kazma_tui.client import TerminalClient
from kazma_tui.dashboard import MetricsDashboard
from kazma_tui.documents import DocumentsPanel
from kazma_tui.files import FilesPanel
from kazma_tui.header import KazmaHeader
from kazma_tui.memory_panel import MemoryTab
from kazma_tui.nav_rail import NAV_ITEMS, TAB_LABELS, NavRail, NavSelected
from kazma_tui.settings_panel import SettingsPanel
from kazma_tui.swarm import SwarmPanel
from kazma_tui.traces import TracesPanel
from kazma_tui.theme import KAZMA_THEME
from kazma_tui.widgets.accessibility import FocusManager, HighContrastMode
from kazma_tui.widgets.command_bar import CommandConsole
from kazma_tui.widgets.command_palette import CommandPalette
from kazma_tui.widgets.confirm_dialog import ConfirmDialog
from kazma_tui.widgets.status_bar import KazmaStatusBar
from kazma_tui.widgets.toast import Toast
from kazma_tui.widgets.tutorial import TutorialScreen
from kazma_tui.widgets.hitl_modal import HitlApprovalScreen, card_notes_for, card_reasons_for
from kazma_tui.i18n import handoff, word
from kazma_core.safety import hitl
from urllib.parse import quote
import time

__all__ = ["KazmaTUI", "main"]

logger = logging.getLogger(__name__)

_TAB_ORDER = [tid for tid, _label, _key in NAV_ITEMS]


class KazmaTUI(App[None]):
    """Kazma Terminal Dashboard — professional ops console (v3 shell)."""

    TITLE = "Kazma"
    SUB_TITLE = "ops console"
    CSS = KAZMA_THEME

    BINDINGS = [
        # Core navigation
        Binding("ctrl+q", "quit", "Quit", priority=True),
        Binding("ctrl+p", "command_palette", "Commands"),
        Binding("ctrl+shift+c", "copy_clipboard", "Copy"),
        Binding("ctrl+f", "focus_input", "Focus Chat"),
        # Vim-style navigation
        Binding("j", "scroll_down", "Scroll Down", show=False),
        Binding("k", "scroll_up", "Scroll Up", show=False),
        Binding("g", "scroll_top", "Top", show=False),
        Binding("G", "scroll_bottom", "Bottom", show=False),
        # Tab navigation
        Binding("ctrl+n", "next_tab", "Next Tab"),
        Binding("ctrl+b", "prev_tab", "Prev Tab"),
        Binding("1", "goto_tab('dashboard')", "Dashboard", show=False),
        Binding("2", "goto_tab('memory')", "Memory", show=False),
        Binding("3", "goto_tab('chat')", "Chat", show=False),
        Binding("4", "goto_tab('files')", "Files", show=False),
        Binding("5", "goto_tab('traces')", "Traces", show=False),
        Binding("6", "goto_tab('swarm')", "Swarm", show=False),
        Binding("7", "goto_tab('settings')", "Settings", show=False),
        Binding("8", "goto_tab('documents')", "Documents", show=False),
        Binding("m", "goto_tab('memory')", "Memory", show=False),
        Binding("bracketleft", "toggle_nav", "Nav", show=True),
        # Help
        Binding("?", "help_screen", "Help", show=False),
        # Accessibility
        Binding("Tab", "focus_next", "Next Focus", show=False),
        Binding("shift+tab", "focus_previous", "Prev Focus", show=False),
        Binding("ctrl+h", "toggle_high_contrast", "High Contrast", show=False),
        Binding("ctrl+l", "toggle_language", "EN/AR"),
        Binding(":", "command_bar", "Console", show=False),
    ]

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        from kazma_tui.themes.theme_manager import ThemeManager
        self.theme_manager = ThemeManager()
        self.terminal_client = TerminalClient()
        self._focus_manager: Optional[FocusManager] = None
        self._high_contrast: Optional[HighContrastMode] = None
        self._status_bar: Optional[KazmaStatusBar] = None
        self._shown_approvals: set[str] = set()
        self._pending: dict[str, dict] = {}
        self._polling = False
        self._deciding = False
        self._nav_user_set: bool = False

    async def on_unmount(self) -> None:
        await self.terminal_client.close()

    def compose(self) -> ComposeResult:
        yield KazmaHeader(id="kazma-header")
        with Horizontal(id="body-row"):
            yield NavRail(id="nav-rail")
            with Vertical(id="main-column"):
                with TabbedContent(initial="dashboard", id="main-tabs"):
                    with TabPane(TAB_LABELS[self.theme_manager.language]["dashboard"], id="dashboard"):
                        yield MetricsDashboard()
                    with TabPane(TAB_LABELS[self.theme_manager.language]["memory"], id="memory"):
                        yield MemoryTab()
                    with TabPane(TAB_LABELS[self.theme_manager.language]["chat"], id="chat"):
                        yield ChatPanel()
                    with TabPane(TAB_LABELS[self.theme_manager.language]["files"], id="files"):
                        yield FilesPanel()
                    with TabPane(TAB_LABELS[self.theme_manager.language]["traces"], id="traces"):
                        yield TracesPanel()
                    with TabPane(TAB_LABELS[self.theme_manager.language]["swarm"], id="swarm"):
                        yield SwarmPanel()
                    with TabPane(TAB_LABELS[self.theme_manager.language]["settings"], id="settings"):
                        yield SettingsPanel()
                    with TabPane(TAB_LABELS[self.theme_manager.language]["documents"], id="documents"):
                        yield DocumentsPanel()
        yield KazmaStatusBar(id="status-bar")
        yield Footer()

    async def on_mount(self) -> None:
        """Initialize app state, core singletons, and show welcome notification."""
        # Apply the saved theme and language preference on startup
        try:
            self.theme_manager.apply_theme(self)
            self.update_localization()
        except Exception as e:
            logger.warning("Could not apply initial language (%s)", type(e).__name__)

        # ── Core initialization (ModelRegistry + SwarmEngine) ──────────
        # When the TUI is launched standalone (python -m kazma_tui), the
        # ModelRegistry and SwarmEngine singletons have not been created.
        # We initialize them here so chat, header, and swarm panel all work.
        self._status_bar = self.query_one("#status-bar", KazmaStatusBar)
        profile = await asyncio.to_thread(self._initialize_core)
        if profile:
            self._status_bar.set_model_info(profile.get("provider", "?"), profile.get("model", "?"))
            self.query_one(KazmaHeader).refresh_model()
        self.run_worker(self._server_status(), group="status")
        self.set_interval(15, self._server_status)

        self._focus_manager = FocusManager(
            [
                "chat-input",
                "chat-log",
                "worker-table",
                "file-tree",
                "trace-search",
                "trace-table",
                "settings-panel",
            ]
        )

        # Initialize high contrast mode
        self._high_contrast = HighContrastMode(self)

        # Check if first run - show tutorial
        try:
            if not await asyncio.to_thread(self.theme_manager.CONFIG_FILE.exists):
                self.push_screen(TutorialScreen())
            # No tutorial for returning users - silent start
        except Exception as e:
            logger.warning("Tutorial unavailable (%s)", type(e).__name__)

        # Periodic background polling to check for pending HITL approvals (every 3.0s)
        self.set_interval(3.0, self._poll_approvals)

        # Sync left rail highlight with initial tab
        try:
            tabs = self.query_one("#main-tabs", TabbedContent)
            self.query_one("#nav-rail", NavRail).set_active(tabs.active or "dashboard")
        except Exception:
            pass

    def on_nav_selected(self, event: NavSelected) -> None:
        """Left rail → switch main tab."""
        self.action_goto_tab(event.tab_id)

    def action_toggle_nav(self) -> None:
        """Collapse / expand the left nav rail (``[`` key)."""
        try:
            rail = self.query_one("#nav-rail", NavRail)
            rail.toggle()
            self._nav_user_set = True
        except Exception:
            pass

    def on_resize(self, event) -> None:  # type: ignore[no-untyped-def]
        """Auto-collapse nav on narrow terminals unless user overrode it."""
        if self._nav_user_set:
            return
        try:
            rail = self.query_one("#nav-rail", NavRail)
            width = getattr(event.size, "width", None) or self.size.width
            if width < 100 and not rail.collapsed:
                rail.collapsed = True
            elif width >= 120 and rail.collapsed:
                rail.collapsed = False
        except Exception:
            pass

    async def _server_status(self) -> None:
        if not self._status_bar:
            return
        try:
            state = await self.terminal_client.json("GET", "/api/status", timeout=3)
            if state.get("status") not in ("ok", "degraded"):
                raise ValueError("Missing status")
            self._status_bar.set_status("online")
            self._status_bar.set_operation(word("server.online" if state["status"] == "ok" else "server.degraded"))
        except Exception:
            self._status_bar.set_status("offline")
            self._status_bar.set_operation(word("server.offline"))

    def _initialize_core(self) -> dict | None:
        """Initialize ConfigStore + ModelRegistry if not already done.

        Swarm lives on the server. The TUI reads it over HTTP.
        """
        # ── ConfigStore ─────────────────────────────────────────────
        try:
            from kazma_core.config_store import get_config_store

            # get_config_store() lazily creates a singleton and never raises.
            # Check if the singleton is already set; if not, create one
            # and load values from kazma.yaml.
            # Always use the process-wide singleton (never ConfigStore() here).
            cs = get_config_store()
            try:
                cs.reconcile_from_yaml()
            except Exception:
                pass
            logger.info("[TUI] ConfigStore ready (singleton)")
        except Exception as e:
            logger.warning("Settings unavailable (%s)", type(e).__name__)

        # ── ModelRegistry ───────────────────────────────────────────
        try:
            from kazma_core.model_registry import get_model_registry, initialize_model_registry

            try:
                get_model_registry()
                # Already initialized
            except RuntimeError:
                from kazma_core.config_store import get_config_store
                initialize_model_registry(get_config_store())
                logger.info("[TUI] ModelRegistry initialized")
        except Exception as e:
            logger.warning("Model registry unavailable (%s)", type(e).__name__)

        # SwarmEngine is the *server's* brain. The TUI is only a mouth —
        # the Swarm tab and /swarm inspectors read GET /api/swarm/*.
        # Spinning up a second engine here blocked the UI thread (raw CSI
        # mouse dump / hung exit) and showed a stale local worker set.

        # Embedder warmup belongs on the server. Doing it here blocked the
        # UI thread (mouse tracking dumped raw CSI and the TUI would not exit).

        # ── Update status bar with active model info ──────────────────
        try:
            from kazma_core.model_registry import get_model_registry
            registry = get_model_registry()
            return registry.get_active_profile()
        except Exception as exc:
            logger.warning("No active profile (%s)", type(exc).__name__)
            return None

    def action_copy_clipboard(self) -> None:
        """Copy selected text or last KAZMA response to the system clipboard."""
        try:
            chat = self.query_one(ChatPanel)
            if chat.copy_to_clipboard():
                self.push_screen(Toast(word("ui.copied"), "success", duration=1.5))
            else:
                self.push_screen(Toast(word("ui.nocopy"), "warning", duration=1.5))
        except Exception as exc:
            logger.debug("Copy to clipboard failed: %s", exc)

    def action_command_palette(self) -> None:
        """Show enhanced command palette with fuzzy search."""
        self.push_screen(CommandPalette())

    def action_command_bar(self) -> None:
        """Show Vim/Tmux-style Command Console."""
        self.push_screen(CommandConsole())

    def action_clear_chat(self) -> None:
        """Clear the chat log."""
        try:
            from kazma_tui.chat import ChatPanel

            chat = self.query_one(ChatPanel)

            # Show confirmation dialog
            def on_confirm(confirmed: bool) -> None:
                if confirmed:
                    chat.query_one(RichLog).clear()
                    self.push_screen(Toast(word("ui.cleared"), "success", duration=1.5))

            dialog = ConfirmDialog(
                word("ui.clear"), title=word("nav.chat"), confirm_text=word("cmd.clear"),
                cancel_text=word("common.cancel"),
            )
            self.push_screen(dialog, on_confirm)
        except Exception as e:
            logger.exception(f"Error clearing chat: {e}")

    def action_show_help(self) -> None:
        """Show help information."""
        self.action_help_screen()

    def action_list_models(self) -> None:
        self.run_worker(self._show_models())

    async def _show_models(self) -> None:
        """List available models."""
        try:
            from kazma_tui.chat import ChatPanel

            chat = self.query_one(ChatPanel)
            from kazma_core.settings.model_registry import get_model_list_text

            listing = await asyncio.to_thread(lambda: get_model_list_text("tui", self.theme_manager.language))
            chat.write("system", listing)
            self.push_screen(Toast(word("ui.model_list"), "info", duration=2.0))
        except Exception:
            self.notify(handoff("settings.admin_web"), severity="error")

    def action_refresh_all(self) -> None:
        """Reload data panels without replacing the active chat or editor."""
        self.run_worker(self._refresh_panels(), group="refresh", exclusive=True)

    async def _refresh_panels(self) -> None:
        main = self.screen_stack[0]
        main.query_one(KazmaHeader).refresh_model()
        docs = main.query_one(DocumentsPanel)
        docs.run_worker(docs._load(), exclusive=True)
        results = await asyncio.gather(
            self._server_status(),
            main.query_one(MetricsDashboard)._do_refresh(),
            main.query_one(MemoryTab).refresh_data(),
            main.query_one(TracesPanel)._refresh_data(),
            main.query_one(SwarmPanel).refresh_data(),
            main.query_one(SettingsPanel).refresh_data(),
            return_exceptions=True,
        )
        if any(isinstance(result, BaseException) for result in results):
            self.notify(word("refresh.failure"), severity="warning")

    def action_focus_input(self) -> None:
        try:
            self.query_one("#chat-input").focus()
        except Exception as exc:
            logger.debug("Focus input failed: %s", exc)

    def action_scroll_down(self) -> None:
        """Scroll down in the focused widget."""
        focused = self.focused
        if focused:
            try:
                focused.scroll_relative(y=3)
            except Exception as exc:
                logger.debug("Scroll down failed: %s", exc)

    def action_scroll_up(self) -> None:
        """Scroll up in the focused widget."""
        focused = self.focused
        if focused:
            try:
                focused.scroll_relative(y=-3)
            except Exception as exc:
                logger.debug("Scroll up failed: %s", exc)

    def action_scroll_top(self) -> None:
        """Scroll to top of focused widget."""
        focused = self.focused
        if focused:
            try:
                focused.scroll_home()
            except Exception as exc:
                logger.debug("Scroll top failed: %s", exc)

    def action_scroll_bottom(self) -> None:
        """Scroll to bottom of focused widget."""
        focused = self.focused
        if focused:
            try:
                focused.scroll_end()
            except Exception as exc:
                logger.debug("Scroll bottom failed: %s", exc)

    def action_goto_tab(self, tab_id: str) -> None:
        """Jump to a main tab by id (bindings 1–7 / nav rail)."""
        try:
            tabs = self.query_one("#main-tabs", TabbedContent)
            tabs.active = tab_id
            try:
                self.query_one("#nav-rail", NavRail).set_active(tab_id)
            except Exception:
                pass
            if tab_id == "chat":
                try:
                    self.query_one("#chat-input").focus()
                except Exception:
                    pass
            else:
                # ChatPanel's Input keeps focus after a tab change; Textual
                # then snaps TabbedContent back to Chat on the next refresh.
                try:
                    self.query_one(f"#nav-{tab_id}").focus()
                except Exception:
                    pass
        except Exception:
            logger.debug("goto_tab failed for %s", tab_id, exc_info=True)

    def action_next_tab(self) -> None:
        """Switch to next tab."""
        try:
            tabs = self.query_one("#main-tabs", TabbedContent)
            current = tabs.active
            if current in _TAB_ORDER:
                next_idx = (_TAB_ORDER.index(current) + 1) % len(_TAB_ORDER)
                self.action_goto_tab(_TAB_ORDER[next_idx])
        except Exception as exc:
            logger.debug("Next tab switch failed: %s", exc)

    def action_prev_tab(self) -> None:
        """Switch to previous tab."""
        try:
            tabs = self.query_one("#main-tabs", TabbedContent)
            current = tabs.active
            if current in _TAB_ORDER:
                prev_idx = (_TAB_ORDER.index(current) - 1) % len(_TAB_ORDER)
                self.action_goto_tab(_TAB_ORDER[prev_idx])
        except Exception as exc:
            logger.debug("Prev tab switch failed: %s", exc)

    def action_help_screen(self) -> None:
        """Show contextual help based on current tab."""
        try:
            tabs = self.query_one("#main-tabs", TabbedContent)
            current = tabs.active
            help_keys = {"dashboard": "tour.nav", "files": "tour.files", "memory": "ui.memory_help",
                         "traces": "ui.traces_help", "chat": "turn.banner", "swarm": "tour.swarm",
                         "settings": "tour.settings", "documents": "docs.choose"}
            msg = word(help_keys.get(current, "tour.end"))
            self.push_screen(Toast(msg, "info", duration=3.0))
        except Exception as exc:
            logger.debug("Help screen failed: %s", exc)

    def action_focus_next(self) -> None:
        """Focus next widget in order (accessibility)."""
        if self._focus_manager:
            self._focus_manager.focus_next(self)
        else:
            # Fallback: let Textual handle default focus
            pass

    def action_focus_previous(self) -> None:
        """Focus previous widget in order (accessibility)."""
        if self._focus_manager:
            self._focus_manager.focus_previous(self)
        else:
            # Fallback: let Textual handle default focus
            pass

    def action_toggle_high_contrast(self) -> None:
        """Toggle high contrast mode for accessibility."""
        if not self._high_contrast:
            return
        try:
            enabled = self._high_contrast.toggle()
        except Exception:
            self.notify(word("theme.error"), severity="error")
            return
        self.notify(word("ui.contrast" if enabled else "ui.standard"))

    def action_toggle_language(self) -> None:
        """Switch the interface between English and Arabic; the choice is saved.

        Until 2026-10-01 nothing called ``ThemeManager.set_language``: the TUI
        had Arabic labels and right-to-left styles that only a hand edit of
        preferences.json could reach.
        """
        lang = "en" if self.theme_manager.language == "ar" else "ar"
        self.theme_manager.set_language(lang)
        try:
            self.theme_manager.apply_theme(self)  # adds or drops the RTL styles
        except ValueError:
            logger.warning("[tui] could not re-apply the theme for %s", lang, exc_info=True)
        self.update_localization()
        self.push_screen(Toast(word("ui.changed", lang=lang), "info", duration=2.0))

    def action_record_activity(self) -> None:
        """Record user activity (no-op — adaptive refresh removed)."""
        pass

    @staticmethod
    def _gate_key(item: dict) -> str:
        return str(item.get("gate_id") or item.get("interrupt_id") or "").strip()

    @staticmethod
    def _pending_now(item: dict) -> bool:
        deadline = item.get("approval_deadline")
        try:
            return item.get("state", "pending") == "pending" and (
                deadline is None or float(deadline) > time.time()
            )
        except (ValueError, TypeError):
            return False

    @staticmethod
    def _only_floor_reasons(notes: object) -> bool:
        """Whether a card's notes say no more than why the approval floor
        asked (``hitl.FLOOR_REASONS``, every card carries one since the
        cards say why): any other note -- outside text, a repeat, a forget,
        git programs, an always-asked tool -- is the web page's to show."""
        if not notes:
            return True
        plain = set(hitl.FLOOR_REASONS) - {"always_ask"}
        return isinstance(notes, list) and all(
            isinstance(note, dict) and set(note) == {"code"} and note.get("code") in plain for note in notes
        )

    def _own_read(self, item: dict) -> bool:
        """Only the named simple read that paused this terminal's live turn."""
        chat = next(iter(self.screen_stack[0].query(ChatPanel)), None)
        turn = getattr(chat, "_turn", None)
        return bool(
            turn and turn.state == "wait" and turn.gate and turn.thread
            and turn.session == chat._session_id and turn.thread == item.get("thread_id")
            and turn.gate == item.get("interrupt_id") == self._gate_key(item)
            and isinstance(item.get("arguments"), dict)
            and item.get("mechanism") == "graph" and item.get("kind") == "security"
            and not any(item.get(k) for k in ("items", "tools", "effect_card", "always_ask", "asker"))
            and self._only_floor_reasons(item.get("card_notes"))
            and hitl.get_tool_tier(item.get("tool_name", "")) == "read"
            and self._pending_now(item)
        )

    async def _poll_approvals(self) -> None:
        try:
            client = await self.terminal_client.http_client()
        except Exception as exc:
            logger.warning("Approval connection unavailable (%s)", type(exc).__name__)
            return
        await self._check_pending_approvals(client)

    async def _check_pending_approvals(self, client: httpx.AsyncClient) -> None:
        if self._polling or self._deciding:
            return
        self._polling = True
        try:
            response = await client.get(f"{str(client.base_url).rstrip('/')}/api/pending-approvals", timeout=3)
            response.raise_for_status()
            rows = response.json()["pending"]
            previous = self._pending
            self._pending = {self._gate_key(row): row for row in rows if self._pending_now(row)}
            self._shown_approvals.intersection_update(
                key for key, row in self._pending.items() if previous.get(key) == row
            )
            for modal in self.screen_stack:
                if isinstance(modal, HitlApprovalScreen):
                    key = modal.gate_key
                    item = self._pending.get(key)
                    if item != previous.get(key) or not item or self._own_read(item) != modal.actionable:
                        self._shown_approvals.discard(key)
                        modal.expire()
                    return
            for key, item in self._pending.items():
                if key in self._shown_approvals:
                    continue
                notes, shown = card_notes_for(item)
                screen = HitlApprovalScreen(
                    str(item.get("thread_id") or ""), str(item.get("tool_name") or ""),
                    item.get("arguments") or {}, item.get("message") or "", notes,
                    reasons=card_reasons_for(item),
                    gate_key=key, actionable=self._own_read(item),
                )

                def decide(choice: bool | None, _gid=key, _item=item, _receipt=shown) -> None:
                    if choice is None:
                        if self._pending.get(_gid) == _item and self._pending_now(_item):
                            self.notify(handoff("gate.web"))
                        return
                    if self._pending.get(_gid) != _item or not self._own_read(_item):
                        self.notify(word("gate.expired"), severity="warning")
                        return
                    self.run_worker(self._submit_hitl_decision(
                        client, _item["thread_id"], choice, gate_id=_gid,
                        interrupt_id=_item["interrupt_id"], forget_receipt=_receipt,
                    ))

                await self.push_screen(screen, decide)
                self._shown_approvals.add(key)
                if item.get("approval_deadline") is not None:
                    self.set_timer(max(0.01, float(item["approval_deadline"]) - time.time()),
                                   self._poll_approvals)
                break
        except Exception as exc:
            logger.debug("Pending approval refresh failed (%s)", type(exc).__name__)
            if self._pending:
                self.notify(handoff("gate.web"), severity="warning")
            self._pending.clear()
            self._shown_approvals.clear()
            for modal in self.screen_stack:
                if isinstance(modal, HitlApprovalScreen):
                    modal.expire()
        finally:
            self._polling = False

    async def _submit_hitl_decision(self, client: httpx.AsyncClient, thread_id: str, approved: bool | None, *,
                                    gate_id: str = "", interrupt_id: str = "",
                                    forget_receipt: str = "") -> None:
        item = self._pending.get(gate_id)
        if (self._deciding or approved is None or not item or not self._own_read(item)
                or thread_id != item.get("thread_id") or interrupt_id != item.get("interrupt_id")):
            return
        self._deciding = True
        body = {"action": "approve" if approved else "deny", "interrupt_id": interrupt_id}
        body["gate_id"] = gate_id
        if forget_receipt:
            body["forget_receipt"] = forget_receipt
        try:
            response = await client.post(
                f"{str(client.base_url).rstrip('/')}/api/approve/{quote(thread_id, safe='')}",
                json=body, timeout=5,
            )
            response.raise_for_status()
            result = response.json()
            if (result.get("ok") is not True or result.get("approved") is not approved
                    or result.get("thread_id", thread_id) != thread_id
                    or result.get("interrupt_id", interrupt_id) != interrupt_id):
                raise ValueError("Decision not confirmed")
            self.notify(word("chat.approved" if approved else "chat.denied"))
        except Exception as exc:
            logger.warning("Approval not confirmed (%s)", type(exc).__name__)
            self.notify(word("gate.failed") + " " + handoff("gate.web"), severity="warning")
        finally:
            self._deciding = False
            self._pending.pop(gate_id, None)
            self._shown_approvals.discard(gate_id)

    def update_localization(self) -> None:
        """Apply the preferred language: right-to-left styling and the labels.

        Works on the main screen, whatever is on top of it: the language can
        change from the command palette, a modal over the main screen, where
        ``self.query_one`` finds none of the main screen's widgets.
        """
        lang = self.theme_manager.language
        main = self.screen_stack[0] if self.screen_stack else self.screen

        # 1. Right-to-left styling on the main screen
        main.set_class(lang == "ar", "rtl-mode")
        from dataclasses import replace
        from rich.text import Text
        from textual.widgets import DataTable

        footer = {"quit": "cmd.quit", "command_palette": "ui.palette", "copy_clipboard": "ui.copy",
                  "focus_input": "ui.focus", "next_tab": "ui.next", "prev_tab": "ui.prev",
                  "toggle_nav": "ui.nav"}
        for bindings in self._bindings.key_to_bindings.values():
            for index, binding in enumerate(bindings):
                if binding.action in footer:
                    bindings[index] = replace(binding, description=word(footer[binding.action], lang=lang))
        self.refresh_bindings()

        for selector, key in ((".metrics-title", "nav.dashboard"), (".mem-title", "mem.health"),
                              (".mem-banner", "nav.memory"), (".swarm-banner", "ui.swarm"),
                              ("TracesPanel .section-label", "trace.title"), ("#settings-title", "nav.settings")):
            for label in main.query(selector):
                label.update(word(key, lang=lang))
        for selector, key in (("#trace-search", "trace.filter"), ("#mem-graph-search", "mem.search")):
            for field in main.query(selector):
                field.placeholder = word(key, lang=lang)
        for button in main.query("#mem-graph-search-btn"):
            button.label = word("common.search", lang=lang)
        for selector, keys in (
            (".mem-section-title", ("swarm.status_col", "mem.search", "mem.components")),
            (".swarm-metric-label", ("swarm.connected_workers", "swarm.active", "swarm.recent_tasks")),
            ("SwarmPanel .section-label", ("swarm.tab_worker_registry", "swarm.tab_active_tasks",
                                           "swarm.tab_task_history", "swarm.tree_view", "swarm.local")),
        ):
            for label, key in zip(main.query(selector), keys):
                label.update(word(key, lang=lang))
        for group in main.query("SwarmPanel TabbedContent"):
            for tab, key in (("workers", "swarm.workers"), ("active", "swarm.tab_active_tasks"),
                             ("history", "swarm.tab_task_history"), ("tree", "swarm.tree_view"), ("log", "swarm.logs")):
                group.get_tab(tab).label = word(key, lang=lang)
        columns = ("common.name", "swarm.role", "swarm.type", "swarm.status_col", "swarm.duration",
                   "swarm.workers", "swarm.task_id", "chat.model", "docs.title", "docs.state",
                   "mem.components", "mem.score", "mem.content", "trace.label", "trace.time", "trace.detail")
        localized = {word(k, lang=old): word(k, lang=lang) for old in ("en", "ar") for k in columns}
        for table in main.query(DataTable):
            for idx, column in enumerate(table.ordered_columns):
                if column.label.plain in localized:
                    column.label = Text(localized[column.label.plain])
                    column.width = max(column.width, column.label.cell_len)
                    table.refresh_column(idx)
            table.refresh(layout=True)


        # 2. Translate the tab labels, and the rail's, from one table. The tab
        # lookup was ``tabs.tabs.get_tab`` -- no such attribute -- and a blind
        # ``except`` logged it at DEBUG, so no tab was ever translated
        # (found 2026-10-01 by tests/test_tui_labels.py).
        labels = TAB_LABELS.get(lang, TAB_LABELS["en"])
        try:
            tabs = main.query_one("#main-tabs", TabbedContent)
        except NoMatches:
            tabs = None
            logger.debug("No main tabs to relabel")
        for tab_id, label in labels.items() if tabs is not None else ():
            try:
                tabs.get_tab(tab_id).label = label
            except (ValueError, NoMatches) as tab_exc:
                logger.debug("No tab %s to relabel: %s", tab_id, tab_exc)
        try:
            main.query_one(NavRail).set_labels(labels)
        except NoMatches:
            logger.debug("No nav rail to relabel")

        # 3. The header's right-to-left title, on for Arabic and off again
        try:
            main.query_one(KazmaHeader).set_class(lang == "ar", "header-title")
        except NoMatches:
            logger.debug("No header to relabel")

        from kazma_tui.acquisition_status import AcquisitionStatus

        for panel in main.query(ChatPanel):
            panel.query_one("#chat-input").placeholder = word("turn.input", lang=lang)
            panel.query_one("#chat-banner").update(word("turn.banner", lang=lang))
            panel._model_cache.clear()
        for settings in main.query(SettingsPanel):
            if settings._settings_source == "server" and not settings._loading:
                settings._display()
        for documents in main.query(DocumentsPanel):
            documents.query_one("#docs-refresh").label = word("common.refresh", lang=lang)
            documents.query_one(".docs-banner").update(word("nav.documents", lang=lang))
        for files in main.query(FilesPanel):
            files.query_one("#open-editor").label = word("files.open", lang=lang)
            files.query_one(".files-banner").update(word("files.title", lang=lang))
        for panel in main.query(AcquisitionStatus):
            panel.set_language(lang)


def _load_local_env() -> None:
    """Pick up the `.env` ladder so TUI mouths send the same KAZMA_SECRET as the server.

    Does not override variables already in the process environment.
    """
    try:
        from kazma_core.env_files import load_env_files

        load_env_files(override=False)
    except Exception:
        logger.debug("TUI .env load skipped", exc_info=True)


def main() -> None:
    _load_local_env()
    from kazma_ui.database_reach import stop_without_the_database

    stop_without_the_database("tui")
    try:
        KazmaTUI().run()
    except Exception:
        logger.exception("Kazma TUI crashed")
        sys.exit(1)
