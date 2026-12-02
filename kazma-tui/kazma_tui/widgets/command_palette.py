"""Enhanced command palette with fuzzy search and command categories."""

from __future__ import annotations

import logging
from textual.app import ComposeResult
from textual.containers import Container
from textual.screen import ModalScreen
from textual.widgets import Input, ListItem, ListView, Static, TabbedContent, RichLog
from textual.binding import Binding

from kazma_core.english_count import count_noun

logger = logging.getLogger(__name__)

__all__ = ["CommandPalette", "FuzzyMatcher"]


class FuzzyMatcher:
    """Simple fuzzy matching algorithm for command search."""

    @staticmethod
    def score(query: str, text: str) -> int:
        """Return match score (higher = better match)."""
        if not query:
            return 0
        
        query = query.lower()
        text = text.lower()
        
        # Exact match gets highest score
        if query == text:
            return 100
        
        # Starts with query
        if text.startswith(query):
            return 90
        
        # Contains query as substring
        if query in text:
            return 80
        
        # Fuzzy match - all chars present in order
        text_idx = 0
        matches = 0
        for char in query:
            idx = text.find(char, text_idx)
            if idx == -1:
                break
            matches += 1
            text_idx = idx + 1
        
        if matches == len(query):
            return 50
        
        return 0

    @staticmethod
    def highlight_match(text: str, query: str) -> str:
        """Add [bold] tags around matched characters."""
        if not query:
            return text
        
        query = query.lower()
        result = []
        text_idx = 0
        in_match = False
        
        for char in text:
            if text_idx < len(query) and char.lower() == query[text_idx]:
                if not in_match:
                    result.append("[bold $primary]")
                    in_match = True
                result.append(char)
                text_idx += 1
            else:
                if in_match:
                    result.append("[/]")
                    in_match = False
                result.append(char)
        
        if in_match:
            result.append("[/]")
        
        return "".join(result)


class CommandPalette(ModalScreen[str | None]):
    """Enhanced modal overlay with fuzzy-searchable categorized command list.
    
    Features:
        - Fuzzy search with scoring and highlighting
        - Command categorization (Navigation, Chat, System, etc.)
        - Keyboard shortcuts display
        - Recent commands tracking
        - Context-aware command filtering
    """

    BINDINGS = [
        Binding("up", "cursor_up", "Up", show=False),
        Binding("down", "cursor_down", "Down", show=False),
        Binding("enter", "select", "Select", show=False),
        Binding("escape", "dismiss", "Close", show=False),
        Binding("ctrl+k", "delete_prev_word", "Del Word", show=False),
    ]

    # Categorized commands with icons
    COMMANDS = {
        "Navigation": [
            ("tab:chat", "Switch to Chat tab", None),
            ("tab:files", "Switch to Files tab", None),
            ("tab:swarm", "Switch to Swarm tab", None),
            ("tab:settings", "Switch to Settings", None),
            ("next-tab", "Next tab", "Ctrl+N"),
            ("prev-tab", "Previous tab", "Ctrl+B"),
        ],
        "Chat": [
            ("/clear", "Clear chat history", None),
            ("/help", "Show help", None),
            ("/model", "List models", None),
            ("copy-selection", "Copy selection", "Ctrl+Shift+C"),
        ],
        "System": [
            ("toggle-language", "Switch language (English / Arabic)", "Ctrl+L"),
            ("quit", "Exit Kazma", "Ctrl+Q"),
            ("refresh", "Refresh", None),
        ],
    }

    DEFAULT_CSS = """
    CommandPalette {
        align: center middle;
    }
    CommandPalette > Container {
        width: 60%;
        max-width: 70;
        max-height: 60%;
        background: $panel;
        border: solid $primary;
        padding: 1 2;
    }
    CommandPalette .palette-header {
        text-align: center;
        text-style: bold;
        color: $primary;
        margin-bottom: 1;
        padding: 1 0;
        border-bottom: solid $border;
    }
    CommandPalette Input {
        width: 100%;
        margin-bottom: 1;
        background: $boost;
        border: solid $border;
        padding: 0 1;
    }
    CommandPalette .search-info {
        text-align: right;
        color: $text-muted;
        margin-bottom: 1;
        height: 1;
    }
    CommandPalette ListView {
        height: 1fr;
        background: transparent;
        border: solid $border;
    }
    CommandPalette ListItem {
        padding: 0 1;
        color: $text-muted;
        height: auto;
    }
    CommandPalette ListItem.-highlight {
        background: $primary 20%;
        color: $text;
    }
    CommandPalette .command-category {
        text-style: bold;
        color: $primary;
        padding: 1 1 0 1;
        background: $surface;
    }
    CommandPalette .command-name {
        color: $text;
    }
    CommandPalette .command-desc {
        color: $text-muted;
        padding-left: 1;
    }
    CommandPalette .command-shortcut {
        color: $primary;
        text-align: right;
        padding-right: 1;
    }
    """

    def __init__(self, context: str | None = None) -> None:
        super().__init__()
        self.context = context  # Current tab/panel context
        self.matcher = FuzzyMatcher()
        self._recent_commands: list[str] = []
        self._all_commands: list[tuple[str, str, str | None, str]] = []
        self._build_command_list()

    def _build_command_list(self) -> None:
        """Flatten categorized commands into searchable list."""
        self._all_commands = []
        for category, cmds in self.COMMANDS.items():
            for cmd_id, desc, shortcut in cmds:
                searchable_text = f"{category} {cmd_id} {desc}"
                self._all_commands.append((cmd_id, desc, shortcut, searchable_text))

    def compose(self) -> ComposeResult:
        with Container():
            yield Static("🔍 Command Palette", classes="palette-header")
            yield Input(placeholder="Type to search commands...", id="palette-search")
            yield Static("", id="search-info", classes="search-info")
            items: list[ListItem] = []
            for cmd_id, desc, shortcut, _ in self._all_commands:
                item = self._create_list_item(cmd_id, desc, shortcut)
                items.append(item)
            yield ListView(*items, id="palette-list")

    def _create_list_item(self, cmd_id: str, desc: str, shortcut: str | None) -> ListItem:
        """Create a formatted list item with command details."""
        content = f"  {cmd_id:<20} {desc}"
        if shortcut:
            content += f"  [{shortcut:>10}]"
        item = ListItem(Static(content))
        item._cmd_id = cmd_id
        item._cmd_desc = desc
        return item

    def on_mount(self) -> None:
        """Focus the search input on mount."""
        self.query_one(Input).focus()
        self._update_search_info("")

    def on_input_changed(self, event: Input.Changed) -> None:
        """Filter commands based on search query with fuzzy matching."""
        query = event.value.strip()
        lst = self.query_one(ListView)
        lst.clear()
        
        if not query:
            # Show all commands when no query
            for cmd_id, desc, shortcut, _ in self._all_commands:
                item = self._create_list_item(cmd_id, desc, shortcut)
                lst.append(item)
        else:
            # Score and sort commands
            scored = []
            for cmd_id, desc, shortcut, search_text in self._all_commands:
                score = self.matcher.score(query, search_text)
                if score > 0:
                    scored.append((score, cmd_id, desc, shortcut))
            
            # Sort by score descending
            scored.sort(key=lambda x: -x[0])
            
            for score, cmd_id, desc, shortcut in scored:
                item = self._create_list_item(cmd_id, desc, shortcut)
                lst.append(item)
        
        self._update_search_info(query, len(lst))

    def _update_search_info(self, query: str, count: int | None = None) -> None:
        """Update search info label with match count."""
        try:
            info = self.query_one("#search-info", Static)
            if query:
                total = len(self._all_commands)
                info.update(f"{count_noun(count or 0, 'match', 'matches')} of {total} • ESC to close")
            else:
                info.update(f"{count_noun(len(self._all_commands), 'command')} • Type to filter")
        except Exception as exc:
            logger.debug("Search info update failed: %s", exc)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Handle command selection."""
        if event.item is None:
            return
        
        cmd_id = getattr(event.item, "_cmd_id", "")
        if not cmd_id:
            # Fallback to standard Textual render string extraction (Textual 8.2.7 compliant):
            try:
                text = str(event.item.query_one(Static).render()).strip()
                # Parse cmd_id from rendered text, e.g. "  /clear    Clear chat"
                parts = text.split()
                if parts:
                    cmd_id = parts[0].strip()
            except Exception as exc:
                logger.debug("Failed to extract command via render fallback: %s", exc)
                return
        
        if not cmd_id:
            return
        
        # Track recent command
        if cmd_id not in self._recent_commands:
            self._recent_commands.insert(0, cmd_id)
            self._recent_commands = self._recent_commands[:10]
        
        self._execute_command(cmd_id)

    def _execute_command(self, cmd_id: str) -> None:
        """Route and execute the selected command."""
        # Tab switches
        if cmd_id.startswith("tab:"):
            tab_map = {
                "tab:chat": "chat",
                "tab:files": "files",
                "tab:swarm": "swarm",
                "tab:settings": "settings",
            }
            self._switch_tab(tab_map.get(cmd_id, "chat"))
            self._safe_dismiss(cmd_id)
            return
        
        # Navigation commands
        if cmd_id == "next-tab":
            try:
                self.app.action_next_tab()
            except Exception as exc:
                logger.debug("Next tab action failed: %s", exc)
            self._safe_dismiss(cmd_id)
            return
        
        if cmd_id == "prev-tab":
            try:
                self.app.action_prev_tab()
            except Exception as exc:
                logger.debug("Prev tab action failed: %s", exc)
            self._safe_dismiss(cmd_id)
            return
        
        # Built-in actions
        action_map = {
            "/clear": "clear_chat",
            "/help": "show_help",
            "/model": "list_models",
            "quit": "quit",
            "copy-selection": "copy_clipboard",
            "refresh": "refresh_all",
            "toggle-language": "toggle_language",
        }
        
        if cmd_id in action_map:
            action_name = action_map[cmd_id]
            try:
                action_method = getattr(self.app, f"action_{action_name}", None)
                if action_method:
                    action_method()
            except Exception as exc:
                logger.debug("Command action failed: %s", exc)
            self._safe_dismiss(cmd_id)
            return
        
        # Pass command to chat panel
        if cmd_id.startswith("/"):
            self._route_to_chat(cmd_id)
            self._safe_dismiss(cmd_id)
            return
        
        self._safe_dismiss(cmd_id)

    def _safe_dismiss(self, result=None) -> None:
        """Dismiss without returning AwaitComplete (crash fix for Textual 8.x).

        Screen.dismiss() returns AwaitComplete.  When used as a timer or
        call_next callback, Textual's invoke() awaits it, raising
        ScreenError.  This wrapper returns None instead.
        """
        try:
            self.dismiss(result)
        except Exception as exc:
            logger.debug("Palette dismiss failed: %s", exc)

    def _switch_tab(self, tab_id: str) -> None:
        """Switch to specified tab."""
        try:
            tabs = self.app.query_one(TabbedContent)
            tabs.active = tab_id
        except Exception as exc:
            logger.debug("Tab switch failed: %s", exc)

    def _route_to_chat(self, cmd: str) -> None:
        """Send slash command to chat panel."""
        try:
            from kazma_tui.chat import ChatPanel
            chat = self.app.query_one(ChatPanel)
            
            if cmd == "/clear":
                try:
                    self.app.query_one("#chat-log", RichLog).clear()
                except Exception as exc:
                    logger.debug("Chat log clear failed: %s", exc)
            elif cmd == "/help":
                chat.write("system", "Commands: /clear, /help, /model, /export")
            elif cmd == "/model":
                try:
                    from kazma_core.settings.model_registry import get_model_list_text
                    chat.write("system", get_model_list_text(
                        "tui", getattr(getattr(self.app, "theme_manager", None), "language", "en")))
                except Exception:
                    chat.write("error", "Model registry unavailable")
        except Exception as exc:
            logger.debug("Route to chat failed: %s", exc)

    def key_escape(self) -> None:
        """Dismiss on escape."""
        self._safe_dismiss(None)

    def action_cursor_up(self) -> None:
        """Move cursor up in list."""
        try:
            lst = self.query_one(ListView)
            lst.action_cursor_up()
        except Exception as exc:
            logger.debug("Cursor up failed: %s", exc)

    def action_cursor_down(self) -> None:
        """Move cursor down in list."""
        try:
            lst = self.query_one(ListView)
            lst.action_cursor_down()
        except Exception as exc:
            logger.debug("Cursor down failed: %s", exc)

    def action_select(self) -> None:
        """Select highlighted item."""
        try:
            lst = self.query_one(ListView)
            child = lst.highlighted_child
            if child is not None:
                self.on_list_view_selected(
                    ListView.Selected(lst, child, lst.index)
                )
        except Exception as exc:
            logger.debug("Select action failed: %s", exc)

    def action_delete_prev_word(self) -> None:
        """Delete previous word in search input."""
        try:
            input_widget = self.query_one(Input)
            words = input_widget.value.rsplit(" ", 1)
            if len(words) > 1:
                input_widget.value = words[0]
            else:
                input_widget.value = ""
        except Exception as exc:
            logger.debug("Delete prev word failed: %s", exc)
