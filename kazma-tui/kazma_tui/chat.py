"""Chat panel — RichLog + ProgressBar + Input + token-by-token streaming."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import Input, ListItem, ListView, ProgressBar, RichLog, Static

from kazma_core.english_count import count_noun
from kazma_core.errors import redact_secrets
from kazma_tui.client import request
from kazma_tui.i18n import handoff, word
from kazma_tui.turn import Turn

__all__ = ["ChatPanel", "ROLE_HEX"]

logger = logging.getLogger(__name__)

ROLE_HEX: dict[str, str] = {
    "user": "#e6edf3",
    "assistant": "#c084fc",
    "tool": "#f59e0b",
    "system": "#8b949e",
    "error": "#ef4444",
    "thinking": "#56b6c2",
}

# Conversation turns sent to the provider per chat (≈2 messages per turn).
# Bounds prompt size for long TUI sessions; older turns stay in
# self._messages for /context and /export.
_MAX_HISTORY_TURNS = 30


def _adopt(panel: ChatPanel, session: str, thread: str, rows: list[dict]) -> None:
    """Publish a session and its projection together, after successful loading."""
    panel._session_id = session
    panel._thread_id = thread or session
    panel._messages = rows
    panel._last_response = panel._session_model = panel._workspace_id = ""
    panel._model_cache = []
    panel._model_marks = {}
    panel._turn = None


class ChatPanel(Vertical):
    """Chat: RichLog + ProgressBar + Input. Supports token-by-token streaming."""

    ALLOW_SELECT = True

    SLASH_COMMANDS = [
        ("/help", "Show available commands"),
        ("/clear", "Clear chat history"),
        ("/reset", "Reset conversation context"),
        ("/sessions", "List seasons (same list as Web/Telegram/Discord)"),
        ("/session", "Switch onto a season (#short_id, n, or name)"),
        ("/model [set <name>]", "Show/switch active model (interactive picker)"),
        ("/models", "Alias for /model"),
        ("/status", "Gateway health overview"),
        ("/memory", "Memory store stats"),
        ("/cost", "Session token spend"),
        ("/context", "Season usage + server context window"),
        ("/personality [list|<name>]", "Show/switch live server personality"),
        ("/config [show|model|personality|memory|tools|export]", "Live server config"),
        ("/replay [list|clear|<step>]", "Time travel: list or restore this season"),
        ("/fork <step>", "Branch this season from a saved step (new thread)"),
        ("/export", "Export session to file"),
        ("/swarm [status|list|<task>]", "Swarm dispatch and management"),
        ("/quit", "Exit Kazma TUI"),
    ]

    DEFAULT_CSS = """
    ChatPanel {
        height: 1fr;
        border: none;
        background: $surface;
        padding: 0 1;
    }
    ChatPanel .chat-banner {
        height: 1;
        color: $primary;
        text-style: bold;
        padding: 0 1 1 1;
    }
    ChatPanel > RichLog {
        height: 1fr;
        background: $surface;
        border: tall $border;
        padding: 1 2;
        scrollbar-color: $border $panel;
        scrollbar-color-hover: $primary 50%;
    }
    #chat-draft { height: auto; max-height: 6; }
    ChatPanel > ProgressBar {
        height: 1;
        margin: 0 1;
        color: $primary;
    }
    ChatPanel > Input {
        dock: bottom;
        height: 3;
        margin: 0 0 1 0;
        background: $panel;
        border: tall $border;
        color: $text;
        padding: 0 1;
    }
    ChatPanel > Input:focus {
        border: tall $primary;
        background: $boost;
    }

    ChatPanel > #autocomplete {
        dock: bottom;
        offset: 0 -4;
        width: auto;
        min-width: 36;
        max-height: 16;
        background: $panel;
        border: tall $primary;
        display: none;
        padding: 0 1;
    }
    ChatPanel > #autocomplete ListItem {
        padding: 0 1;
        height: auto;
    }
    ChatPanel > #autocomplete ListItem.-highlight {
        background: $primary 18%;
    }
    ChatPanel > #autocomplete .ac-cmd { color: $primary; text-style: bold; }
    ChatPanel > #autocomplete .ac-desc { color: $text-muted; }
    """

    BINDINGS = [
        ("ctrl+a", "select_all", "Select All"),
        ("shift+enter", "insert_newline", "Newline"),
        ("ctrl+enter", "insert_newline", "Newline"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._last_response: str = ""
        self._messages: list[dict[str, Any]] = []
        self._pulse_timer = None
        self._busy: bool = False
        self._ac_matches: list[tuple[str, str]] = []
        self._ac_index: int = 0
        self._model_cache: list[str] = []
        # reference -> the words by a model its location does not serve.
        self._model_marks: dict[str, str] = {}
        self._ac_suppress: bool = False
        self._session_id: str = ""
        self._thread_id: str = ""
        self._session_model: str = ""
        self._workspace_id: str = ""

    def compose(self) -> ComposeResult:
        yield Static(
            word("turn.banner"), id="chat-banner",
            classes="chat-banner",
        )
        yield RichLog(id="chat-log", highlight=True, markup=True, wrap=True, auto_scroll=True, max_lines=500)
        bar = ProgressBar(id="chat-progress", total=100, show_eta=False)
        bar.display = False
        yield bar
        yield Static("", id="chat-draft", markup=False)
        yield Input(placeholder=word("turn.input"), id="chat-input")
        yield ListView(id="autocomplete")

    # ── Slash command autocomplete ─────────────────────────────────
    def on_input_changed(self, event: Input.Changed) -> None:
        """Show autocomplete suggestions when the user types /."""
        if event.input.id != "chat-input":
            return
        if self._ac_suppress:
            return
        val = event.value
        ac = self.query_one("#autocomplete", ListView)

        if not val.startswith("/"):
            ac.display = False
            self._ac_matches = []
            return

        parts = val.split(None, 2)
        cmd = parts[0].lower() if parts else val

        # /model set <partial> → show matching models
        if cmd in ("/model", "/models") and len(parts) >= 2 and parts[1].lower() == "set":
            partial = parts[2] if len(parts) > 2 else ""
            if not self._model_cache:
                self._refresh_model_cache()
            matches = [
                (m, self._model_marks.get(m, ""))
                for m in self._model_cache
                if partial.lower() in m.lower()
            ]
            self._ac_matches = matches[:15]
            self._ac_index = 0
            self._populate_ac_list(ac)
            return

        # Default: match slash commands. Hide once the user types args so
        # Enter on `/session 12` submits instead of filling `/sessions`.
        from kazma_tui.slash_complete import slash_matches

        matches = slash_matches(val, self.SLASH_COMMANDS)
        self._ac_matches = matches
        self._ac_index = 0
        self._populate_ac_list(ac)

    def _populate_ac_list(self, ac: ListView) -> None:
        """Fill the autocomplete ListView with current matches."""
        ac.clear()
        if not self._ac_matches:
            ac.display = False
            return
        for cmd, desc in self._ac_matches:
            if desc:
                label = f" [bold $primary]{cmd}[/]  [dim]{desc}[/]"
            else:
                label = f" [bold $primary]{cmd}[/]"
            ac.append(ListItem(Static(label)))
        ac.display = True
        # Highlight the current index
        if self._ac_index < len(self._ac_matches):
            ac.index = self._ac_index

    def _interface_language(self) -> str:
        """The terminal app's interface language (English without an app)."""
        try:
            return str(getattr(self.app.theme_manager, "language", "") or "en")
        except (RuntimeError, AttributeError):  # no running app (Textual's NoActiveAppError): English
            return "en"

    def _refresh_model_cache(self) -> None:
        """Load available model names for autocomplete."""
        try:
            from kazma_core.model_registry import get_model_registry
            from kazma_core.models.options import failing_mark, model_options, not_served_mark

            # provider:model, from the list every picker reads (stage 3).
            options = model_options(get_model_registry(), details=False)["options"]
            self._model_cache = [o["ref"] for o in options]
            lang = self._interface_language()
            mark = not_served_mark(lang)
            # The active model a location does not serve is kept, marked; so
            # is a model whose provider's last check failed (live, 6 Dec).
            self._model_marks = {o["ref"]: mark for o in options if o.get("served") is False}
            for o in options:
                failing = failing_mark(str(o.get("failing") or ""), lang)
                if failing:
                    self._model_marks[o["ref"]] = "; ".join(m for m in (self._model_marks.get(o["ref"]), failing) if m)
        except Exception:
            self._model_cache = []
            self._model_marks = {}

    def on_key(self, event) -> None:
        """Handle Tab/Arrow keys for autocomplete navigation."""
        ac = self.query_one("#autocomplete", ListView)
        if not ac.display or not self._ac_matches:
            return

        if event.key in ("tab", "down"):
            self._ac_index = (self._ac_index + 1) % len(self._ac_matches)
            ac.index = self._ac_index
            event.prevent_default()
        elif event.key == "up":
            self._ac_index = (self._ac_index - 1) % len(self._ac_matches)
            ac.index = self._ac_index
            event.prevent_default()
        elif event.key == "enter" and self._ac_matches:
            from kazma_tui.slash_complete import enter_completes_autocomplete

            inp = self.query_one("#chat-input", Input)
            if not enter_completes_autocomplete(inp.value, self._ac_matches):
                return
            idx = min(self._ac_index, len(self._ac_matches) - 1)
            self._apply_ac_match(idx)
            ac.display = False
            self._ac_matches = []
            event.prevent_default()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Mouse click on autocomplete item = select it."""
        ac = self.query_one("#autocomplete", ListView)
        if event.list_view is not ac:
            return
        idx = event.index if event.index is not None else self._ac_index
        if idx is not None and 0 <= idx < len(self._ac_matches):
            self._apply_ac_match(idx)
            ac.display = False
            self._ac_matches = []

    def _apply_ac_match(self, idx: int) -> None:
        """Fill the input with the selected autocomplete match."""
        if idx < 0 or idx >= len(self._ac_matches):
            return
        match_text = self._ac_matches[idx][0]
        inp = self.query_one("#chat-input", Input)

        # Check if we're in model set mode
        parts = inp.value.split(None, 2)
        if len(parts) >= 2 and parts[0].lower() in ("/model", "/models") and parts[1].lower() == "set":
            new_val = f"/model set {match_text}"
        else:
            new_val = match_text + " "

        # Set value, then immediately override the selection that _watch_value
        # stretches. Selection is applied synchronously in the reactive setter.
        self._ac_suppress = True
        inp.value = new_val
        pos = len(new_val)
        inp.selection = (pos, pos)
        inp.cursor_position = pos
        inp.focus()
        # Second pass: timer fires after all reactive watchers settle
        self.set_timer(0.05, lambda: self._clear_ac_selection(inp, pos))

    def _clear_ac_selection(self, inp: Input, pos: int) -> None:
        """Final selection clear after all reactive processing settles."""
        inp.selection = (pos, pos)
        inp.cursor_position = pos
        self._ac_suppress = False

    # ── Message display ────────────────────────────────────────────

    def write(self, role: str, text: str, *, ts: str | None = None) -> None:
        """Write a message to the chat log with role prefix."""
        log = self.query_one("#chat-log", RichLog)
        stamp = ts or datetime.now().strftime("%H:%M")
        c = ROLE_HEX.get(role, "#8b949e")
        # Escape Rich markup in user/LLM text to prevent injection
        from rich.text import Text
        label = {"user": "turn.user", "system": "turn.system", "error": "common.error"}.get(role)
        shown = word(label) if label else ("Kazma" if role == "assistant" else role)
        log.write(Text(stamp + " ", style="dim") + Text("▌ " + shown + " ", style=c) + Text(redact_secrets(text)))

    def add_message(self, role: str, text: str) -> None:
        """Alias for write() - adds a message to the chat log."""
        self.write(role, text)

    def show_progress(self, visible: bool) -> None:
        bar = self.query_one(ProgressBar)
        bar.display = visible
        if visible:
            bar.update(progress=0)
            # Stop any existing timer before creating a new one
            if self._pulse_timer is not None:
                self._pulse_timer.stop()
            self._pulse_timer = self.set_interval(0.3, self._pulse_progress)
        else:
            # Stop the timer when hiding the progress bar
            if self._pulse_timer is not None:
                self._pulse_timer.stop()
                self._pulse_timer = None

    def _pulse_progress(self) -> None:
        bar = self.query_one(ProgressBar)
        if bar.display:
            bar.advance(5)
            if bar.progress >= 100:
                bar.update(progress=0)

    # ── Streaming ──────────────────────────────────────────────────

    async def write_stream(self, prompt: str) -> None:
        from uuid import uuid4

        self._session_id = self._session_id or str(uuid4())
        self._thread_id = self._thread_id or self._session_id
        turn = Turn(self._session_id)
        self._turn = turn
        self._messages.append({"role": "user", "content": prompt})
        preview = self.query_one("#chat-draft", Static)
        self.show_progress(True)

        def paint() -> None:
            if turn.state == "wait":
                preview.update(handoff("turn.wait"))
            else:
                preview.update(word("turn.draft") + " · " + redact_secrets(turn.draft)[-600:])

        try:
            await turn.run(self.app.terminal_client, text=prompt, model=self._session_model,
                           workspace_id=await self._ensure_workspace_id(), paint=paint)
            self._thread_id = turn.thread or self._thread_id
            if turn.state == "closed":
                self._last_response = redact_secrets(turn.answer)
                self._messages.append({"role": "assistant", "content": self._last_response,
                                       "turn_id": turn.turn_id, "lifecycle": "closed"})
                self.write("assistant", self._last_response)
            else:
                if turn.draft:
                    self.write("system", word("turn.partial") + " · " + turn.draft)
                self.write("system", handoff("turn.wait" if turn.state == "wait" else "turn.recover"))
                if turn.state in ("failed", "empty"):
                    self.write("error", word("turn." + turn.state))
        except Exception as exc:
            logger.warning("Terminal turn unavailable (%s)", type(exc).__name__)
            self.write("error", handoff("turn.recover"))
        finally:
            self._busy = False
            preview.update("")
            self.show_progress(False)

    def _on_model_picked(self, model_name: str | None) -> None:
        """Callback when a model is selected from the picker."""
        if not model_name:
            return
        self._session_model = model_name
        self.write(
            "system",
            f"This season will use {model_name} (not a process-wide switch).",
        )
        try:
            self.query_one("#chat-input", Input).focus()
        except Exception:
            pass

    def on_input_submitted(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if not text:
            return
        # Block input while a response is being generated
        if text.lower() in ("/stop", "/abort", "/continue"):
            event.input.clear()
            self._handle_command(text)
            return
        if self._busy:
            self.write("system", word("turn.busy"))
            return
        event.input.clear()
        try:
            from kazma_core.agent.slash_turns import rewrite_work_slash

            _rw = rewrite_work_slash(text)
            if _rw:
                text = _rw
        except Exception:
            pass
        if text.startswith("/") and not rewrite_work_slash(text):
            self._handle_command(text)
        else:
            self.write("user", text)
            self._busy = True
            self.run_worker(self._generate_response(text), group="turn")

    @staticmethod
    def _is_swarm_mention(text: str) -> bool:
        """Detect bare 'swarm' mentions (not just /swarm commands).

        Matches patterns like:
            "swarm: do X"
            "use the swarm to do X"
            "swarm analyze Y"
        But NOT words that contain "swarm" as a substring (e.g. "swarmitude").
        """
        import re
        return bool(re.search(r'\bswarm\b', text, re.IGNORECASE))

    async def _stop_turn(self, turn: Turn) -> None:
        try:
            result = await self._api("POST", "/api/chat/abort", {"session_id": turn.session})
            if turn is self._turn:
                if result.get("ok") and result.get("cancelled"):
                    self.write("system", word("chat.stopped"))
                elif result.get("ok"):
                    self.write("system", word("stop.request"))
                else:
                    self.write("error", handoff("turn.recover"))
        except Exception:
            self.write("error", handoff("turn.recover"))
        finally:
            self._stopping = False

    def _handle_command(self, text: str) -> None:
        cmd = text.lower().split()[0]
        if cmd in ("/stop", "/abort"):
            turn = getattr(self, "_turn", None)
            if not turn or turn.state not in ("open", "wait"):
                self.write("system", word("stop.none"))
            elif not getattr(self, "_stopping", False):
                self._stopping = True
                self.run_worker(self._stop_turn(turn), group="abort")
        elif cmd == "/continue":
            self.write("system", handoff("turn.recover"))
        elif cmd == "/help":
            lines = ["Available commands:"]
            for c, d in self.SLASH_COMMANDS:
                lines.append(f"  {c:<14} {d}")
            lines.append("")
            lines.append("Tip: Type / and use Tab/arrows to autocomplete.")
            self.write("system", "\n".join(lines))
        elif cmd == "/clear":
            self.app.action_clear_chat()
        elif cmd == "/quit":
            self.app.exit()
        elif cmd in ("/model", "/models"):
            parts = text.split(None, 2)
            sub = parts[1].lower() if len(parts) > 1 else ""
            if sub == "set" and len(parts) > 2:
                model_name = parts[2].strip()
                self._session_model = model_name
                self.write(
                    "system",
                    f"This season will use {model_name} (sent on the next turn).",
                )
            else:
                active = self._session_model
                from kazma_tui.widgets.model_picker import ModelPicker
                self.app.push_screen(ModelPicker(active_model=active), self._on_model_picked)
        elif cmd == "/memory":
            self.app.call_later(self._cmd_memory)
        elif cmd == "/status":
            self.app.call_later(self._cmd_status)
        elif cmd == "/cost":
            self.app.call_later(self._cmd_cost)
        elif cmd == "/context":
            self.app.call_later(self._cmd_context)
        elif cmd == "/reset":
            self._new_session()
        elif cmd in ("/sessions", "/seasons", "/session", "/season", "/switch"):
            self.app.call_later(self._cmd_sessions, text)
        elif cmd == "/personality":
            self.app.call_later(self._cmd_personality, text)
        elif cmd == "/config":
            self.app.call_later(self._cmd_config, text)
        elif cmd == "/replay":
            self.app.call_later(self._cmd_replay, text)
        elif cmd == "/fork":
            self.app.call_later(self._cmd_fork, text)
        elif cmd == "/export":
            self.app.call_later(self._cmd_export)
        elif cmd == "/swarm":
            self.app.call_later(self._handle_swarm_command, text)
        else:
            self.write("system", f"Unknown: {cmd}")

    def _new_session(self) -> None:
        from uuid import uuid4

        sid = str(uuid4())
        _adopt(self, sid, sid, [])
        self._reset_chat_log()
        self.write("system", word("session.new"))

    async def _cmd_sessions(self, text: str) -> None:
        command, _, query = text.partition(" ")
        query = query.strip()
        if query.lower() in {"new", "start"}:
            self._new_session()
            return
        if query.lower().startswith(("new ", "start ")):
            self.write("system", handoff("turn.recover"))
            return
        try:
            rows = await self._api("GET", "/api/chat/sessions")
            if command.lower() in {"/sessions", "/seasons"} or query.lower() in {"", "list", "ls"}:
                lines = [word("session.list")]
                for index, row in enumerate(rows, 1):
                    lines.append(f"{index} · #{row['session_id'][-8:]} · {row.get('title') or '—'}")
                self.write("system", "\n".join(lines))
                return
            matches = [r for i, r in enumerate(rows, 1) if query == str(i)
                       or query.lstrip("#") in (r["session_id"], r["session_id"][-8:])
                       or query.casefold() == str(r.get("title") or "").casefold()]
            if len(matches) != 1:
                self.write("system", word("session.match"))
                return
            row = matches[0]
            sid = row["session_id"]
            count = await self._load_season_messages(sid, thread_id=row.get("thread_id") or sid)
            self._replay_season_log()
            self.write("system", word("session.loaded", title=row.get("title") or sid, count=count))
        except Exception as exc:
            logger.warning("Session unavailable (%s)", type(exc).__name__)
            self.write("error", handoff("turn.recover"))

    def _reset_chat_log(self) -> None:
        try:
            log = self.query_one("#chat-log", RichLog)
            log.clear()
        except Exception:
            logger.debug("TUI chat log clear failed", exc_info=True)

    def _replay_season_log(self) -> None:
        """Paint loaded history into the visible log (cap so huge threads fit)."""
        self._reset_chat_log()
        tail = self._messages[-40:]
        skipped = max(0, len(self._messages) - len(tail))
        if skipped:
            self.write("system", word("session.tail", shown=len(tail), total=len(self._messages)))
        for m in tail:
            role = str(m.get("role") or "assistant")
            content = str(m.get("content") or "")
            if m.get("lifecycle") == "open" or m.get("open") or m.get("pending") or m.get("interrupted"):
                content = word("turn.partial") + " · " + content + "\n" + handoff("turn.recover")
            if not content.strip():
                continue
            if len(content) > 4000:
                content = content[:4000] + "…"
            raw_ts = str(m.get("ts") or m.get("timestamp") or "")
            stamp = None
            if raw_ts:
                try:
                    stamp = datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).strftime("%H:%M")
                except Exception:
                    stamp = raw_ts[11:16] if len(raw_ts) >= 16 else None
            self.write(role, content, ts=stamp)

    async def _load_season_messages(
        self, session_id: str, *, thread_id: str = ""
    ) -> int:
        from kazma_tui.season_load import load_season_messages_async

        rows = await load_season_messages_async(session_id, thread_id)
        _adopt(self, session_id, thread_id, rows)
        return len(self._messages)

    async def _api(self, method: str, path: str, payload: Any | None = None) -> Any:
        return await request(method, path, payload)

    async def _ensure_workspace_id(self) -> str:
        if self._workspace_id:
            return self._workspace_id
        try:
            data = await self._api("GET", "/api/workspaces")
            self._workspace_id = str((data or {}).get("active_workspace_id") or "")
        except Exception:
            self._workspace_id = ""
        return self._workspace_id

    def _replay_thread_id(self) -> str:
        return self._thread_id or self._session_id or ""

    async def _cmd_memory(self) -> None:
        try:
            health = await self._api("GET", "/api/memory/v2/health")
            status = health.get("status", "?")
            lines = [f"Memory Status: {status} (live /api/memory/v2/health)", ""]
            beliefs = health.get("beliefs") or {}
            if beliefs:
                lines.append(
                    "  Beliefs: "
                    f"active={beliefs.get('active', 0)} "
                    f"superseded={beliefs.get('superseded', 0)} "
                    f"archived={beliefs.get('archived', 0)}"
                )
            episodes = health.get("episodes") or {}
            if episodes:
                lines.append(
                    "  Episodes: "
                    + " ".join(f"{k}={v}" for k, v in episodes.items())
                )
            queue = health.get("queue") or {}
            if queue:
                lines.append(
                    "  Queue: "
                    f"pending={queue.get('pending', 0)} "
                    f"processing={queue.get('processing', 0)} "
                    f"failed={queue.get('failed', 0)}"
                )
            lines.append(f"  Entities: {health.get('entities', 0)}")
            self.write("system", "\n".join(lines))
        except Exception as e:
            self.write("error", f"Memory health unavailable: {e}")

    async def _cmd_status(self) -> None:
        try:
            status = await self._api("GET", "/api/status")
            active: dict[str, Any] = {}
            try:
                active = await self._api("GET", "/api/provider/active")
            except Exception:
                active = {}
            swarm: dict[str, Any] = {}
            try:
                swarm = await self._api("GET", "/api/swarm/status")
            except Exception:
                swarm = {}
            lines = [
                "Server Status (live)",
                f"  Health:   {status.get('status', '?')}",
                f"  Provider: {active.get('provider') or 'none'}",
                f"  Model:    {self._session_model or active.get('model') or 'none'}"
                + (" (this season)" if self._session_model else " (server default)"),
                f"  Workers:  {swarm.get('count', 0)}",
            ]
            errs = status.get("init_errors") or []
            if errs:
                lines.append(f"  Init:     {len(errs)} subsystem warning(s)")
            self.write("system", "\n".join(lines))
        except Exception as e:
            self.write("error", f"Status unavailable: {e}")

    async def _cmd_cost(self) -> None:
        sid = self._session_id
        if not sid:
            self.write("system", "No season yet — send a message first.")
            return
        try:
            data = await self._api(
                "GET", f"/api/chat/sessions/{sid}/messages?stats=1"
            )
            if isinstance(data, list):
                cost = 0.0
                tokens = 0
            else:
                cost = float((data or {}).get("total_cost") or 0.0)
                tokens = int((data or {}).get("total_tokens") or 0)
            lines = [
                "Season Cost (live session totals)",
                f"  Total Cost:   ${cost:.4f}",
                f"  Total Tokens: {tokens:,}",
                f"  Season:       #{sid[-8:]}",
            ]
            self.write("system", "\n".join(lines))
        except Exception as e:
            self.write("error", f"Cost tracking unavailable: {e}")

    async def _session_message_payload(
        self,
    ) -> tuple[list[dict[str, Any]], int, float]:
        """Live session transcript + billed totals (not this TUI process)."""
        sid = self._session_id
        if not sid:
            return [], 0, 0.0
        data = await self._api("GET", f"/api/chat/sessions/{sid}/messages?stats=1")
        if isinstance(data, list):
            return list(data), 0, 0.0
        data = data or {}
        msgs = list(data.get("messages") or [])
        tokens = int(data.get("total_tokens") or 0)
        cost = float(data.get("total_cost") or 0.0)
        return msgs, tokens, cost

    async def _cmd_context(self) -> None:
        try:
            ctx = await self._api("GET", "/api/settings/agent/context") or {}
            window = int(ctx.get("max_context_tokens") or 128_000)
            msgs: list[dict[str, Any]] = []
            tokens = 0
            if self._session_id:
                msgs, tokens, _cost = await self._session_message_payload()
            pct = (tokens / window * 100) if window else 0
            bar_len = 20
            filled = max(0, min(bar_len, int(bar_len * pct / 100)))
            bar = "#" * filled + "-" * (bar_len - filled)
            sid = self._session_id or ""
            lines = [
                "Context Window (live server)",
                f"  Season tokens: {tokens:,} / {window:,} ({pct:.1f}%)",
                f"  [{bar}]",
                f"  Messages:      {len(msgs)}"
                + (f"  #{sid[-8:]}" if sid else "  (no season yet)"),
                "  Totals are billed session usage from /api/chat/sessions, "
                "not this TUI process's local buffer.",
            ]
            self.write("system", "\n".join(lines))
        except Exception as e:
            self.write("error", f"Context info unavailable: {e}")

    def _format_personality_row(self, item: dict[str, Any]) -> str:
        name = str(item.get("name") or "?")
        emoji = str(item.get("emoji") or "")
        desc = str(item.get("description") or "").strip()
        label = f"{name} {emoji}".strip()
        return f"{label} — {desc}" if desc else label

    async def _cmd_personality(self, text: str = "/personality") -> None:
        parts = text.strip().split()
        sub = parts[1].lower() if len(parts) > 1 else ""
        try:
            agent = await self._api("GET", "/api/settings/agent") or {}
            plist_raw = await self._api("GET", "/api/settings/agent/personalities") or []
            plist = [p for p in plist_raw if isinstance(p, dict)]
        except Exception as e:
            self.write("error", f"Personality API unavailable: {e}")
            return

        current = str(agent.get("personality") or "default")
        by_name = {
            str(p.get("name") or "").strip().lower(): p
            for p in plist
            if str(p.get("name") or "").strip()
        }
        cur = by_name.get(current.lower(), {"name": current, "emoji": "", "description": ""})

        if not sub or sub == "current":
            self.write(
                "system",
                f"Current personality (live server): {self._format_personality_row(cur)}\n"
                "Available: "
                + ", ".join(
                    f"{p.get('name')} {p.get('emoji') or ''}".strip() for p in plist
                )
                + "\nSwitch: /personality <name>",
            )
            return

        if sub == "list":
            lines = ["Available personalities (live server):"]
            for p in plist:
                mark = " *" if str(p.get("name") or "").lower() == current.lower() else ""
                lines.append(f"  {self._format_personality_row(p)}{mark}")
            lines.append("Switch: /personality <name>")
            self.write("system", "\n".join(lines))
            return

        hit = by_name.get(sub)
        if hit is None:
            available = ", ".join(str(p.get("name") or "") for p in plist) or "(none)"
            self.write(
                "system",
                f"Unknown personality {sub!r}. Available: {available}",
            )
            return
        name = str(hit.get("name") or sub)
        try:
            await self._api("PUT", "/api/settings/agent", {"personality": name})
        except Exception as e:
            self.write("error", f"Personality switch failed: {e}")
            return
        self.write(
            "system",
            f"Switched personality to {self._format_personality_row(hit)} (live server).",
        )

    async def _cmd_config(self, text: str = "/config") -> None:
        parts = text.strip().split()
        sub = parts[1].lower() if len(parts) > 1 else "show"

        if sub in ("help", "?"):
            self.write(
                "system",
                "Config (live /api/settings — protected keys stay denied):\n"
                "  /config show\n"
                "  /config model [name]\n"
                "  /config personality [name]\n"
                "  /config memory [on|off]\n"
                "  /config tools list | /config tools toggle <name>\n"
                "  /config export",
            )
            return

        if sub == "personality":
            rest = parts[2] if len(parts) > 2 else ""
            await self._cmd_personality(
                f"/personality {rest}".strip() if rest else "/personality"
            )
            return

        try:
            if sub in ("show", ""):
                agent = await self._api("GET", "/api/settings/agent") or {}
                active: dict[str, Any] = {}
                try:
                    active = await self._api("GET", "/api/provider/active") or {}
                except Exception:
                    active = {}
                mem_on = True
                try:
                    grouped = await self._api("GET", "/api/settings") or {}
                    for keys in grouped.values() if isinstance(grouped, dict) else []:
                        if isinstance(keys, dict) and "memory.enabled" in keys:
                            mem_on = bool(keys.get("memory.enabled"))
                            break
                except Exception:
                    pass
                model = (
                    self._session_model
                    or active.get("model")
                    or "none"
                )
                model_note = " (this season)" if self._session_model else " (server default)"
                lines = [
                    "Current configuration (live server)",
                    f"  Name:         {agent.get('name') or 'kazma'}",
                    f"  Language:     {agent.get('language') or '?'}",
                    f"  Model:        {model}{model_note}",
                    f"  Personality:  {agent.get('personality') or 'default'}",
                    f"  Max rounds:   {agent.get('max_iterations') or '?'}",
                    f"  Memory:       {'enabled' if mem_on else 'disabled'}",
                    "  Change: /config model|personality|memory|tools|export",
                ]
                self.write("system", "\n".join(lines))
                return

            if sub == "model":
                if len(parts) < 3:
                    active = {}
                    try:
                        active = await self._api("GET", "/api/provider/active") or {}
                    except Exception:
                        active = {}
                    current = self._session_model or active.get("model") or "none"
                    self.write(
                        "system",
                        f"Current model: {current}\n"
                        "Usage: /config model <name>  (server active model)\n"
                        "Season-only pin: /model set <name>",
                    )
                    return
                model_name = parts[2].strip()
                data = await self._api(
                    "PUT", "/api/settings/active_model", {"model": model_name}
                )
                if isinstance(data, dict) and data.get("status") == "error":
                    self.write(
                        "error",
                        data.get("error") or data.get("detail") or "model switch failed",
                    )
                    return
                self.write("system", f"Server active model → {model_name}")
                return

            if sub == "memory":
                if len(parts) < 3 or parts[2].lower() not in ("on", "off"):
                    grouped = await self._api("GET", "/api/settings") or {}
                    mem_on = True
                    for keys in grouped.values() if isinstance(grouped, dict) else []:
                        if isinstance(keys, dict) and "memory.enabled" in keys:
                            mem_on = bool(keys.get("memory.enabled"))
                            break
                    state = "enabled" if mem_on else "disabled"
                    self.write(
                        "system",
                        f"Memory is {state}. Usage: /config memory on|off",
                    )
                    return
                enabled = parts[2].lower() == "on"
                await self._api(
                    "PUT",
                    "/api/settings/single",
                    {
                        "key": "memory.enabled",
                        "value": enabled,
                        "category": "memory",
                    },
                )
                self.write(
                    "system",
                    f"Memory {'ON' if enabled else 'OFF'} (live ConfigStore).",
                )
                return

            if sub == "tools":
                action = parts[2].lower() if len(parts) > 2 else "list"
                tools = await self._api("GET", "/api/settings/tools") or []
                if not isinstance(tools, list):
                    tools = []
                if action == "list" or action == "":
                    if not tools:
                        self.write("system", "No tools reported by /api/settings/tools.")
                        return
                    lines = ["Tools (live server):"]
                    for t in tools[:80]:
                        if not isinstance(t, dict):
                            continue
                        name = t.get("name") or "?"
                        on = t.get("enabled", True)
                        lines.append(f"  {'on ' if on else 'off'}  {name}")
                    if len(tools) > 80:
                        lines.append(f"  … {len(tools) - 80} more")
                    lines.append("Toggle: /config tools toggle <name>")
                    self.write("system", "\n".join(lines))
                    return
                if action == "toggle" and len(parts) >= 4:
                    tool_name = parts[3]
                    current = next(
                        (
                            t
                            for t in tools
                            if isinstance(t, dict)
                            and str(t.get("name") or "").lower() == tool_name.lower()
                        ),
                        None,
                    )
                    if current is None:
                        self.write("system", f"Unknown tool: {tool_name}")
                        return
                    new_on = not bool(current.get("enabled", True))
                    await self._api(
                        "PUT",
                        f"/api/settings/tools/{current.get('name')}/toggle",
                        {"enabled": new_on},
                    )
                    self.write(
                        "system",
                        f"Tool {current.get('name')} "
                        f"{'enabled' if new_on else 'disabled'} (live server).",
                    )
                    return
                self.write(
                    "system",
                    "Usage: /config tools list | /config tools toggle <name>",
                )
                return

            if sub == "export":
                grouped = await self._api("GET", "/api/settings") or {}
                from datetime import datetime
                import json

                # exports_dir(), not a CWD-relative literal. It honours
                # KAZMA_DATA_DIR / KAZMA_EXPORTS_DIR and creates the dir.
                # The hardcoded path wrote wherever the TUI happened to be
                # STARTED from, and ignored a relocated data dir entirely —
                # so on a production layout the operator's exports landed
                # outside the data directory being backed up.
                from kazma_core.paths import exports_dir
                export_dir = exports_dir()
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                path = export_dir / f"config_{ts}.json"
                path.write_text(
                    json.dumps(grouped, indent=2, ensure_ascii=False, default=str),
                    encoding="utf-8",
                )
                self.write(
                    "system",
                    f"Wrote live /api/settings (secrets masked) to {path}",
                )
                return

            self.write(
                "system",
                "Unknown /config sub-command. Try /config help.",
            )
        except Exception as e:
            self.write("error", f"Config command failed: {e}")

    async def _replay_steps(self, thread_id: str) -> list[dict]:
        """This season's saved steps from the live server, oldest first."""
        data = await self._api("GET", f"/api/replay/snapshots/{thread_id}")
        return list((data or {}).get("snapshots") or [])

    async def _replay_step_id(self, thread_id: str, ref: str) -> str:
        """The full id of the step *ref* names (its first characters are
        enough); "" when none or more than one matches."""
        ref = (ref or "").strip().lower()
        if len(ref) < 6:
            return ""
        ids = [str(s.get("id") or "") for s in await self._replay_steps(thread_id)]
        hits = [i for i in ids if i.startswith(ref)]
        return hits[0] if len(hits) == 1 else ""

    async def _cmd_replay(self, text: str) -> None:
        parts = text.strip().split()
        sub = parts[1].lower() if len(parts) > 1 else ""

        if not sub:
            self.write("system",
                "Replay Commands:\n"
                "  /replay list          — this season's saved steps, with their ids\n"
                "  /replay <step>        — restore this season to that step\n"
                "  /replay show <step>   — a step's details (no restore)\n"
                "  /replay clear         — delete this season's saved steps")
            return

        thread_id = self._replay_thread_id()
        if not thread_id:
            self.write("system", "No season yet — send a message or /session first.")
            return

        try:
            if sub == "list":
                items = await self._replay_steps(thread_id)
                if not items and thread_id != self._session_id and self._session_id:
                    items = await self._replay_steps(self._session_id)
                    if items:
                        thread_id = self._session_id
                        self._thread_id = thread_id
                if not items:
                    self.write("system", "No steps of this season have been saved.")
                    return
                lines = ["Saved steps (live server), oldest first:", ""]
                for rec in items:
                    turn = rec.get("turn_index") or "?"
                    lines.append(
                        f"  {str(rec.get('id') or '')[:8]}  |  turn {turn}, step {rec.get('step')}  |  "
                        f"{rec.get('timestamp') or '?'}  |  model={rec.get('model_used') or '?'}  |  "
                        f"{count_noun(rec.get('message_count') or 0, 'message')}"
                    )
                self.write("system", "\n".join(lines))
                return

            if sub == "clear":
                data = await self._api("DELETE", f"/api/replay/threads/{thread_id}")
                count = (data or {}).get("cleared", 0)
                self.write("system", f"Deleted {count_noun(count, 'saved step')} of this season.")
                return

            show_only = sub == "show"
            ref = parts[2] if show_only and len(parts) > 2 else parts[1]
            snapshot_id = await self._replay_step_id(thread_id, ref)
            if not snapshot_id:
                self.write(
                    "system",
                    f"No step '{ref}' in this season. /replay list shows each step's id.",
                )
                return

            if show_only:
                data = await self._api(
                    "GET", f"/api/replay/snapshots/{thread_id}/{snapshot_id}"
                )
                self.write(
                    "system",
                    f"Step {snapshot_id[:8]}  |  turn {data.get('turn_index') or '?'}  |  "
                    f"model={data.get('model') or '?'}  |  "
                    f"{count_noun(data.get('message_count') or 0, 'message')}",
                )
                return

            data = await self._api(
                "POST",
                "/api/replay/restore",
                {"thread_id": thread_id, "snapshot_id": snapshot_id},
            )
            if not (data or {}).get("ok"):
                self.write("error", f"Restore refused: {(data or {}).get('detail') or (data or {}).get('error')}")
                return
            n = int((data or {}).get("message_count") or 0)
            try:
                loaded = await self._load_season_messages(
                    self._session_id, thread_id=thread_id
                )
                self._replay_season_log()
            except Exception:
                loaded = n
            self.write(
                "system",
                f"Restored season to step {snapshot_id[:8]} (turn {data.get('turn_index')}, "
                f"{count_noun(loaded, 'message')}). The later turns were taken back; files written, "
                "commands run and messages sent are not undone."
                + (" The chat still shows the later messages: where this step sits among them is not "
                   "known, so none was removed." if data.get("transcript_kept") else ""),
            )
        except Exception as e:
            self.write("error", f"Replay command failed: {e}")

    async def _cmd_fork(self, text: str) -> None:
        parts = text.strip().split()
        thread_id = self._replay_thread_id()
        if len(parts) != 2 or not thread_id:
            self.write("system", word("session.step"))
            return
        try:
            snapshot_id = await self._replay_step_id(thread_id, parts[1])
            if not snapshot_id:
                self.write("system", word("session.step"))
                return
            data = await self._api("POST", "/api/replay/fork",
                                   {"thread_id": thread_id, "snapshot_id": snapshot_id})
            new_tid = data.get("new_thread_id")
            if not new_tid or data.get("ok") is False:
                self.write("error", handoff("session.web"))
                return
            if data.get("chat_saved") is not True:
                self.write("error", word("session.unsaved", id=new_tid) + " " + handoff("session.web"))
                return
            sid = data.get("session_id") or new_tid
            await self._load_season_messages(sid, thread_id=new_tid)
            _adopt(self, sid, new_tid, self._messages)
            self._replay_season_log()
            self.write("system", word("session.fork", step=snapshot_id[:8], id=new_tid))
        except Exception as exc:
            logger.warning("Fork unavailable (%s)", type(exc).__name__)
            self.write("error", handoff("session.web"))

    async def _cmd_export(self) -> None:
        if not self._session_id:
            self.write("system", "No season yet — send a message or /session first.")
            return
        try:
            from datetime import datetime
            import json

            msgs, tokens, cost = await self._session_message_payload()
            # Same reason as the /config export above.
            from kazma_core.paths import exports_dir
            export_dir = exports_dir()
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            sid = self._session_id

            md_path = export_dir / f"chat_{ts}.md"
            lines = [
                "# Kazma Chat Export",
                f"Date: {datetime.now().isoformat()}",
                f"Season: {sid}",
                f"Tokens: {tokens}",
                f"Cost: ${cost:.4f}",
                "",
            ]
            for msg in msgs:
                role = str(msg.get("role") or "unknown").upper()
                content = str(msg.get("content") or "")
                lines.append(f"## {role}")
                lines.append("")
                lines.append(content)
                lines.append("")
            md_path.write_text("\n".join(lines), encoding="utf-8")

            json_path = export_dir / f"chat_{ts}.json"
            json_path.write_text(
                json.dumps(
                    {
                        "session_id": sid,
                        "total_tokens": tokens,
                        "total_cost": cost,
                        "messages": msgs,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.write(
                "system",
                f"Exported {count_noun(len(msgs), 'live-server message')} to:\n  {md_path}\n  {json_path}",
            )
        except Exception as e:
            self.write("error", f"Export failed: {e}")

    async def _handle_swarm_command(self, text: str) -> None:
        from kazma_core.agent.slash_turns import is_control_slash

        parts = text.split(None, 2)
        sub = parts[1].lower() if len(parts) > 1 else ""
        if is_control_slash(text):
            if sub == "config":
                self.write("system", handoff("swarm.config"))
            elif sub in {"list", "ls", "status"}:
                try:
                    data = await self._api("GET", "/api/swarm/status")
                    workers = data["workers"]
                    lines = [word("swarm.workers", count=len(workers))]
                    for worker in workers:
                        lines.append(" · ".join(str(worker.get(k) or "—") for k in ("name", "role", "model", "status")))
                    self.write("system", "\n".join(lines))
                except Exception:
                    self.write("error", handoff("swarm.unavailable"))
            else:
                self.write("system", word("swarm.usage"))
            return
        # Work slash turns are normally rewritten before this handler.
        if not sub or (sub in {"pipeline", "consult", "fanout", "broadcast"} and len(parts) < 3):
            self.write("system", word("swarm.usage"))
            return
        await self._dispatch_swarm(text.partition(" ")[2].strip())

    async def _dispatch_swarm(
        self,
        task: str,
        worker_name: str = "",
        broadcast: bool = False,
    ) -> None:
        """Dispatch a task via the live server API (same mouth as the Web UI)."""
        self.write("system", word("swarm.dispatch"))
        try:
            payload: dict[str, Any] = {"task": task}
            if broadcast:
                payload["type"] = "broadcast"
                payload["workers"] = ["all"]
            elif worker_name:
                payload["type"] = "dispatch"
                payload["workers"] = [worker_name]
            else:
                payload["type"] = "dispatch"
                payload["workers"] = ["auto"]

            data = await self._api("POST", "/api/swarm/dispatch", payload) or {}
            status = str(data.get("status") or "")
            output = (
                data.get("aggregated_output")
                or data.get("synthesized_output")
                or ""
            )
            if not output:
                for result in data.get("results") or []:
                    if isinstance(result, dict) and result.get("output"):
                        output = result["output"]
                        break
            if output:
                self._last_response = str(output)
                self.write("assistant", str(output))
            elif status == "ok" and not data.get("error"):
                self.write("system", word("swarm.sent"))
            else:
                self.write("error", handoff("swarm.unavailable"))
        except Exception:
            self.write("error", handoff("swarm.unavailable"))

    async def _generate_response(self, prompt: str) -> None:
        await self.write_stream(prompt)

    @staticmethod
    def _get_system_prompt() -> str:
        """The system prompt the agent runs with: Settings' ``agent.system_prompt``,
        else the install's kazma.yaml (``agent_runner.load_config``'s order).

        Unused by the live chat path (TUI posts to the supervisor).
        Kept for /context and export helpers. It read the top-level
        ``system_prompt`` row, which no agent reads: on the live install an
        817-character prompt from months before (2026-11, roadmap theme 4).
        """
        try:
            from kazma_core.config_store import get_config_store
            cs = get_config_store()
            prompt = cs.get("agent.system_prompt")
            if prompt:
                return str(prompt)
        except Exception as exc:
            logger.debug("ConfigStore system prompt read failed: %s", exc)
        # Fallback: the install's kazma.yaml (not the one in the working directory)
        try:
            from kazma_core.config_loader import install_yaml_section

            prompt = install_yaml_section().get("system_prompt")
            if prompt:
                return str(prompt)
        except Exception as exc:
            logger.debug("YAML system prompt read failed: %s", exc)
        return ""

    # ── Copy ───────────────────────────────────────────────────────

    def action_select_all(self) -> None:
        """Select all text in the chat log."""
        try:
            self.query_one("#chat-log", RichLog).text_select_all()
        except Exception as exc:
            logger.debug("Select all failed: %s", exc)

    def action_insert_newline(self) -> None:
        """Insert a newline character at the cursor in the chat input.

        Required so users can compose multi-line prompts without sending
        them prematurely on Enter.
        """
        try:
            chat_input = self.query_one("#chat-input", Input)
            chat_input.insert("\n")
        except Exception as exc:
            logger.debug("Insert newline failed: %s", exc)

    def copy_to_clipboard(self) -> bool:
        """Copy currently selected text or last KAZMA response to system clipboard.

        Returns True if something was copied, False otherwise.
        """
        try:
            selected = self.screen.get_selected_text()
            if selected:
                self.app.copy_to_clipboard(selected)
                return True
        except Exception as exc:
            logger.debug("Copy selected text failed: %s", exc)
        # Fallback: copy the last tracked KAZMA response
        if self._last_response:
            self.app.copy_to_clipboard(self._last_response)
            return True
        return False
