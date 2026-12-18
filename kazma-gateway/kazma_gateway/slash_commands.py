"""Slash command router — resolves common commands without LLM calls.
agent.  This keeps responses instant (<50ms) and saves tokens.

Resolved here (every other command is handled by the gateway's handler
before this resolver runs, or returns None from it):
  /help         — list available commands grouped by category, then the Kazma
                  Guide's line; a chat app answers ``/help`` and its Guide
                  forms (``/help <question>``, ``/help <n>``) in the person's
                  language first (``kazma_gateway.guide_command``)
  /status       — the gateway: each chat app's connection, the queue, messages in progress
  /memory       — report memory stats; /memory off|on — keep this chat out of memory
  /cost         — this chat's model calls: tokens and cost, from the per-call ledger
  /replay       — time travel: list snapshots, replay, or compare
  /personality  — show, list, or switch agent personality (core tool)
  /context      — how much of the model's window this chat fills (core tool)
  /config       — interactive config wizard (show, model, personality, memory, tools, export)

What a command reports comes from ``agent_handler.commands._build_slash_ctx``,
which reads each fact from where it lives; ``tests/test_gateway_slash_facts.py``
fails on a key a command reads that nothing fills, or fills with a constant.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from kazma_core.agent.command_catalog import menu_commands
from kazma_core.english_count import count_noun

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

__all__ = [
    "BOT_MENU_COMMANDS",
    "changes_global_config",
    "decided_in_the_space",
    "help_text",
    "is_slash_command",
    "resolve_slash_command",
    "switch_model_from_chat",
]

# Telegram setMyCommands menu (and any other mouth that shows a "/" picker).
# Telegram only lists what we register here — handlers may accept more
# aliases, but if a command is missing from this list it will not appear
# next to the chat input. The menu and _cmd_help list the same commands
# (tests/test_slash_help_and_menu.py).
# Constraints: command 1–32 [a-z0-9_]; description 3–256 chars; max 100.
BOT_MENU_COMMANDS: list[dict[str, str]] = menu_commands()

# ── Config path / store ──────────────────────────────────────────────
#
# kazma.yaml is treated as a READ-ONLY bootstrap.  All runtime config
# mutations (slash commands, settings page, connector token updates) are
# routed through ``ConfigStore.set()`` which serializes every write with a
# ``threading.Lock`` and persists to the SQLite override DB.  This fixes
# the write-race that previously allowed concurrent slash commands to
# truncate or partially overwrite kazma.yaml (VAL-CRIT-006 / VAL-CRIT-007).

_CONFIG_PATH: Path | None = None


def _get_config_path() -> Path:
    """Locate the read-only ``kazma.yaml`` bootstrap file (cached)."""
    global _CONFIG_PATH
    if _CONFIG_PATH is not None:
        return _CONFIG_PATH
    # Walk up from this file to find kazma.yaml in repo root
    p = Path(__file__).resolve().parent
    while p != p.parent:
        candidate = p / "kazma.yaml"
        if candidate.exists():
            _CONFIG_PATH = candidate
            return candidate
        p = p.parent
    raise FileNotFoundError("kazma.yaml not found")


def _get_config_store() -> Any:
    """Return the shared ``ConfigStore`` (locked SQLite settings store).

    Lazily imported to avoid a hard gateway -> core import at module load.
    Tests may monkeypatch this attribute (``slash_commands._get_config_store``)
    to inject an isolated store.
    """
    from kazma_core.config_store import get_config_store

    return get_config_store()


def _read_bootstrap_yaml() -> dict[str, Any]:
    """Read shipped ``kazma.yaml`` + optional ``kazma.local.yaml`` (no caching)."""
    try:
        from kazma_core.config_loader import load_merged_yaml

        path = _get_config_path()
        return load_merged_yaml(path)
    except Exception:
        path = _get_config_path()
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}


def _apply_overrides(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    """Deeply merge ``overrides`` (dotted-key -> value) into a copy of ``base``."""
    result: dict[str, Any] = {k: v for k, v in base.items()}
    for dotted_key, value in overrides.items():
        parts = dotted_key.split(".")
        target = result
        for part in parts[:-1]:
            existing = target.get(part)
            if not isinstance(existing, dict):
                existing = {}
                target[part] = existing
            target = existing
        target[parts[-1]] = value
    return result


def _load_config() -> dict[str, Any]:
    """Return the effective config: bootstrap YAML overridden by ConfigStore DB values.

    kazma.yaml is treated as read-only here. What ``/config`` changes is
    written one key at a time to the settings store (never the whole
    merged configuration back) and read here on top of the bootstrap.
    """
    base = _read_bootstrap_yaml()
    try:
        store = _get_config_store()
    except Exception as exc:  # pragma: no cover - defensive: fall back to YAML
        logger.warning("[slash] ConfigStore unavailable, using YAML only: %s", exc)
        return base

    # What /config shows is an echo of every setting: once Spaces is
    # enforced, the install's settings and the bound space's only.
    from kazma_core.settings_scope import echo_view

    grouped = echo_view(store.get_all())
    overrides: dict[str, Any] = {}
    for settings in grouped.values():
        overrides.update(settings)
    return _apply_overrides(base, overrides)


# Time-travel components: the process's one recorder (kazma_core.time_travel.
# process_recorder) and an engine over it. The resolver kept a recorder of
# its own, whose clear left the agent's copy serving the cleared steps
# (Time Travel audit TT-05); the database is the only source of truth now.


def _get_replay_components():
    """``(recorder, engine)`` for the process, or ``(None, None)``."""
    try:
        from kazma_core.time_travel import ReplayEngine, process_recorder

        recorder = process_recorder()
        return recorder, ReplayEngine(recorder)
    except ImportError:
        logger.info("[slash] kazma_core.time_travel not available — /replay will show fallback")
        return None, None


def is_slash_command(text: str) -> bool:
    """Whether a message is a slash command, read the way the command
    parser reads one (``command_catalog.command_name``: leading whitespace
    skipped). " /status" was not one here while the parser and the Guide
    read it as one, so it went on to steer a running task (the Guide
    review, H6)."""
    from kazma_core.agent.command_catalog import command_name

    return command_name(text or "") is not None


def changes_global_config(text: str) -> bool:
    """Whether a command changes what every user and platform gets, and so
    needs a gateway admin (audit H-8; ``allowlists.is_gateway_admin``): with
    an empty allowlist anyone in a chat may talk to Kazma, and none of them
    may install or remove code, change the model or the configuration.

    ``/config model``, ``memory`` and ``tools`` are gated whole, as before.
    Until 2026-10-01 the rest of the class was open to any chat member: the
    personality switch (every reply, web chats included), ``/skill
    uninstall``, switching or cloning the active workspace (``/ide repo``) and
    the swarm's output routing (``/swarm config``). Showing and listing stay
    open. ``graph.py`` asks this before every slash command. ``/model``
    sets the model of the chat it is sent in (providers stage 3) and is not
    global; ``/model default`` changes the install's default and is: the
    model menu is handled before this and checks the same admin rule itself
    for it.
    """
    parts = (text or "").strip().split()
    head = parts[0].lower().split("@", 1)[0] if parts else ""
    sub = parts[1].lower() if len(parts) > 1 else ""
    arg = parts[2].lower() if len(parts) > 2 else ""
    if head == "/config":
        return sub in ("model", "memory", "tools") or (sub == "personality" and bool(arg))
    if head == "/personality":
        return bool(sub) and sub != "list"
    if head == "/skill":
        # `/skill owner/repo` (or a URL) installs too, as a shorthand: it was
        # open to any allowed sender until 2026-11-15.
        return sub in ("install", "add", "uninstall", "remove", "rm") or "/" in sub or sub.startswith("http")
    if head == "/ide":
        return sub == "repo" and (arg in ("switch", "clone") or "/" in arg)
    if head == "/swarm":
        # Every /swarm config word writes the global routing (group, disable,
        # clear); showing it takes none. The hand list missed `disable`
        # (2026-11, FA-153).
        return sub == "config" and bool(arg)
    if head == "/report":
        # A problem report carries the install's diagnostics out of it.
        return True
    if head == "/runs":
        # Acting on a run (cancel, retry, close, dismiss, diagnose) -- an
        # incident card's button arrives as "/runs act <incident> <action>".
        return sub == "act"
    if head == "/memory":
        # The changes to the tenant's facts: showing them shows the user's
        # facts to the chat, and a decision rewrites them (the audit's F1).
        return sub in MEMORY_CHANGE_WORDS
    if head == "/kb":
        # Changing the Knowledge Library every chat injects from (KB-S07):
        # adding, crawling, refreshing or deleting a library.
        return sub in ("add", "ingest", "crawl", "refresh", "delete")
    if head in ("/model", "/models"):
        return sub == "default" and bool(arg)
    if head == "/x":
        # The owner's X account (2026-11-15): approve and retry publish,
        # delete removes a post, deny drops a draft, roast drafts one, poll
        # spends the account's read quota -- each was open to any allowed
        # sender. Reading the drafts and the subjects stays open; any other
        # word is admin-only too, so a subcommand added later starts closed.
        return sub not in X_OPEN_SUBCOMMANDS
    return False


def decided_in_the_space(text: str) -> bool:
    """Whether a command :func:`changes_global_config` names acts, once
    Spaces is enforced, as the linked account in the chat's space rather
    than for everyone (S3-06): acting on a run (``/runs act``: its asker or
    an owner of its space, ``runs.decide``) and the changes to the space's
    own facts (the ``/memory`` change words: the bound space's tenant). The
    admin gate does not apply to them there. No I/O."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    parts = (text or "").strip().split()
    head = parts[0].lower().split("@", 1)[0] if parts else ""
    sub = parts[1].lower() if len(parts) > 1 else ""
    return (head == "/runs" and sub == "act") or (head == "/memory" and sub in MEMORY_CHANGE_WORDS)


#: The ``/x`` words any allowed sender may use: help and reading.
X_OPEN_SUBCOMMANDS = frozenset({"", "help", "?", "list", "subjects"})


def resolve_slash_command(text: str, context: dict[str, Any] | None = None) -> str | None:
    """Resolve a slash command to a response string.

    Args:
        text: The raw message text (e.g. "/help", "/reset").
        context: Optional dict with session data (token_count, model, etc.).

    Returns:
        Response string if the command is recognised, None otherwise.
    """
    cmd = text.strip().lower().split()[0]
    if "@" in cmd:
        cmd = cmd.split("@", 1)[0]
    ctx = context or {}

    if cmd == "/help":
        return _cmd_help()
    if cmd == "/reset":
        return None  # Handled by agent_handler directly (clears state)
    if cmd == "/new":
        return None  # Handled by session_commands (mint a season)
    if cmd in ("/sessions", "/seasons", "/session", "/season", "/switch"):
        return None  # Handled by session_commands (list / take-over)
    if cmd == "/compact":
        return None  # Handled by agent_handler directly (manual context compaction)
    if cmd == "/status":
        return _cmd_status(ctx)
    if cmd in ("/model", "/models"):
        return None  # Handled by agent_handler directly (interactive selector)
    if cmd == "/memory":
        return _cmd_memory(text, ctx)
    if cmd == "/cost":
        return _cmd_cost(ctx)
    if cmd == "/replay":
        return _cmd_replay(text, ctx)
    if cmd == "/config":
        return _cmd_config(text, ctx)
    if cmd == "/personality":
        return _config_personality(["/config", "personality", *text.split()[1:]])
    if cmd == "/context":
        return _cmd_context(text, ctx)

    # NOTE: /undo, /edit, /fork, /replay <n>, /steer, /steer!, and /abort
    # are intentionally NOT handled here. They target a running turn or
    # mutate LangGraph checkpoint state and are resolved by the graph
    # handler in agent_handler/graph.py (_handle_undo / _handle_edit /
    # _handle_replay / _handle_fork, and the /steer+/abort intercepts)
    # before this resolver runs. Returning None lets them fall through to
    # the graph on live platforms, and to the LLM otherwise.

    return None  # not a recognised command → passed to LLM


def help_text(language: str = "en") -> str:
    """Bare ``/help``: the command list, then the Kazma Guide's line in
    *language* (``ar`` or ``en``)."""
    return _cmd_help(language)


def _cmd_help(language: str = "en") -> str:
    from kazma_ui.i18n import t

    guide_line = t("guide.chat.help_line", "ar" if language == "ar" else "en")
    return (
        "*Available commands:*\n\n"
        "🔄 *Session*\n"
        "• `/sessions` (`/seasons`) — List every season (Web + Telegram + Discord + Slack)\n"
        "• `/session 2` (`/season`, `/switch`) — Continue that season here (take over)\n"
        "• `/session new [name]` — Start a fresh season (`/new` still works)\n"
        "• `/space [name]` — Which space this chat works in; a name or number moves it\n"
        "• `/research deep <topic>` — deep research via the same agent\n"
        "• `/swarm <task>` — dispatch workers via the same agent\n"
        "• `/reset` — Clear the conversation history and start fresh\n"
        "• `/compact` — Manually trigger context window compaction\n"
        "• `/undo` — Remove the last reply from the conversation\n"
        "• `/edit <text>` — Replace the last reply with your corrected text\n"
        "• `/replay list` — This chat's saved steps, turn by turn, with their ids\n"
        "• `/replay <step>` — Restore this chat to that step (later turns are taken back)\n"
        "• `/replay compare <a> <b>` — Compare two steps\n"
        "• `/replay clear` — Delete this chat's saved steps\n"
        "• `/fork <step>` — Branch that step into a new chat\n\n"
        "🧭 *Running task*\n"
        "• `/steer <text>` — Add context to the running task (applies next step)\n"
        "• `/steer! <text>` — Pause the task, inject a requirement, then resume\n"
        "• `/abort` or `/stop` — Stop and abandon the running task (won't continue unless re-asked)\n"
        "• `/hitl approve` · `/hitl deny` — Answer a pending approval "
        "(`/hitl approve_task` — every approval of this task)\n"
        "• `/runs` — Running work: what is stalled, failed or waiting for you "
        "(`/runs all`, `/runs show <id>`, `/runs act <incident> <action>`)\n\n"
        "⚡ *Capacity & YOLO*\n"
        "• `/long` · `/long on` · `/long mission` (`/mission`) — Long budget for the next task (approvals stay on)\n"
        "• `/yolo` — skip danger-tool approvals (does **not** change the task preset)\n"
        "• `/long yolo` — Long budget **and** YOLO\n"
        "• `/unrestricted` — Unrestricted budget and YOLO\n"
        "• `/long off` · `/yolo off` · `/unrestricted off`\n\n"
        "📋 *Plan mode*\n"
        "• `/plan on` · `/plan <task>` — inspect and propose (write/exec blocked)\n"
        "• `/plan go` · **Proceed** — approve and execute (HITL still on)\n"
        "• `/plan off` · `/plan status`\n\n"
        "🔧 *Tools*\n"
        "• `/personality` — Show current personality\n"
        "• `/personality list` — List all available personalities\n"
        "• `/personality <name>` — Switch personality\n"
        "• `/context` — Show context window usage\n"
        "• `/x` — X Studio: drafts, accounts, scheduled posts (`/x help`)\n"
        "• `/ide` — Workspace files, git and coding skills (`/ide help`)\n"
        "• `/kb` — Knowledge libraries: list, crawl, search (`/kb help`)\n"
        "• `/skill list` — List installed Agent Skills\n"
        "• `/skill install <owner/repo>` — Install from GitHub (agentskills.io)\n"
        "• `/skill activate <name>` — Arm a skill for this chat\n"
        "• `/skill deactivate` — Clear the active skill\n"
        "• `/skill uninstall <name>` — Remove an Agent Skill\n\n"
        "📄 *Documents*\n"
        "• `/documents list` (`/docs`) — List processed documents\n"
        "• `/documents status <id>` — Durable job state\n"
        "• `/documents read <id>` — Read a ready document\n"
        "• `/documents search <library> <query>` — Search indexed docs\n\n"
        "⚙️ *Config*\n"
        "• `/config show` — Display current configuration\n"
        "• `/config model <name>` — Switch model\n"
        "• `/config personality <name>` — Switch personality\n"
        "• `/config memory on|off` — Toggle memory\n"
        "• `/config tools list` — Show the MCP servers\n"
        "• `/config tools toggle <name>` — Turn an MCP server on or off (now and at every start)\n"
        "• `/config export` — Export config as JSON\n\n"
        "ℹ️ *Info*\n"
        "• `/help` — Show this list\n"
        "• `/status` — Gateway health overview\n"
        "• `/model` (`/models`) — This chat's model: show, pick, `reset`; `default` sets the install's (admin)\n"
        "• `/memory` — Report memory usage; `/memory off` / `/memory on` — keep this chat out of memory, or let it back in; "
        "`/memory changes` — what changed in facts you told Kazma (undo, confirm, dismiss)\n"
        "• `/cost` — Tokens and cost of this chat\n"
        "• `/report <what happened>` — Report a problem: shows what would be sent, then `/report send` (admin)\n\n"
        "For anything else, just ask the agent directly!\n\n"
        + guide_line
    )


def _cmd_context(text: str, ctx: dict[str, Any]) -> str:
    """``/context``: how much of the model's window this chat's saved
    conversation fills -- the ``context_info`` tool's report
    (``kazma_core.tools.context_cmd``); ``/context details`` adds the
    per-role breakdown. Until 2026-10-01 it measured the ``/context`` message
    itself against a fixed 128,000."""
    history = ctx.get("history")
    if not isinstance(history, list):
        return "📊 The size of this conversation could not be read."
    from kazma_core.tools.context_cmd import context_report

    parts = (text or "").strip().lower().split()
    detailed = len(parts) > 1 and parts[1] in ("details", "detail", "detailed")
    # The model this chat runs on (its own /model, else the default), never
    # the install's alone (kazma_core.runtime.running_model).
    return context_report(history, detailed=detailed, chat_ref=ctx.get("chat_model") or None)


def _cmd_status(ctx: dict[str, Any]) -> str:
    """``/status``: the gateway as it is -- each chat app's line is what its
    connection says (``GatewayManager.connection_report``), then the queue
    and the other messages being handled. What could not be read shows as
    ``?``. Until 2026-10-01 these were constants: running, the asking
    platform as the only adapter, queue 0, one thread."""
    parts = ["*Gateway Status*"]
    started = ctx.get("started")
    if started is None:
        parts.append("? Gateway: **unknown**")
    elif started:
        parts.append("● Gateway: **running**")
    else:
        parts.append("○ Gateway: **stopped**")
    adapters = ctx.get("adapters")
    if not isinstance(adapters, list):
        parts.append("• Chat apps: `?`")
    elif not adapters:
        parts.append("• Chat apps: none configured")
    for row in adapters if isinstance(adapters, list) else []:
        line = f"• {row.get('name') or '?'}: `{row.get('state') or '?'}`"
        detail = str(row.get("detail") or "").strip()
        if detail:
            line += f" — {detail[:160]}"
        parts.append(line)
    parts.append(f"• Queue depth: `{ctx.get('queue_depth', '?')}`")
    parts.append(f"• Messages in progress: `{ctx.get('in_progress', '?')}`")
    return "\n".join(parts)


def _cmd_memory(text: str, ctx: dict[str, Any]) -> str:
    """``/memory``: the facts held and whether Kazma remembers this chat.
    ``/memory off`` keeps the chat out of memory and forgets what it left;
    ``/memory on`` lets new messages back in (plan U1,
    ``kazma_core/memory/forget.py``). The resolver runs in a thread, so the
    ledger is read and written here directly."""
    from kazma_core.memory.forget import chat_remembered, forget_chat, set_chat_remembered

    parts = (text or "").strip().split()
    sub = parts[1].lower() if len(parts) > 1 else ""
    thread = str(ctx.get("thread_id") or "")
    tenant = str(ctx.get("memory_tenant") or "")
    if not tenant:
        # Whose memory this is could not be read. Falling back to "default"
        # would write the forget ledger under another tenant.
        return "💾 Memory could not be reached, so nothing was read or changed."
    if sub in MEMORY_CHANGE_WORDS:
        return _memory_changes(sub, parts, tenant)
    if sub in ("off", "on"):
        if not thread:
            return "💾 There is no chat here to set memory for."
        if sub == "off":
            confirm = parts[2].lower() if len(parts) > 2 else ""
            if confirm != "confirm":
                # Forgetting cannot be undone: asked first (Memory audit M36 --
                # one "/memory off" from any member forgot the whole chat).
                return ("🔕 This forgets what Kazma remembers from this chat, for good, and stops "
                        "remembering it or using its memory in it. Send `/memory off confirm` to do it.")
            set_chat_remembered(thread, False, tenant_id=tenant)
            n = int(forget_chat(thread, tenant_id=tenant).get("forgotten") or 0)
            forgot = f" Forgot {n} memor{'y' if n == 1 else 'ies'} from it." if n else ""
            return (f"🔕 Kazma won't remember this chat or use its memory in it.{forgot} "
                    "`/memory on` lets new messages back in.")
        set_chat_remembered(thread, True, tenant_id=tenant)
        return "💾 Kazma remembers this chat again. What it forgot stays forgotten."
    count = ctx.get("memory_count", "?")
    here = ""
    if thread:
        here = (
            " This chat is remembered (`/memory off` to stop)."
            if chat_remembered(thread, tenant_id=tenant)
            else " This chat is not remembered (`/memory on` to start again)."
        )
    return f"💾 Memory: `{count}` stored facts.{here}"


#: ``/memory`` words for the changes to facts the user stated (the audit's
#: F1, ``kazma_core/memory/changes.py``). Each shows or changes the tenant's
#: own facts, so each is a gateway admin's (:func:`changes_global_config`).
MEMORY_CHANGE_WORDS = frozenset({"changes", "undo", "confirm", "dismiss"})

_CHANGE_REFUSALS = {
    "not_found": "🔁 No change `{ref}` here. `/memory changes` lists them with their ids.",
    "ambiguous": "🔁 `{ref}` names more than one change: send more of its id.",
    "not_open": "🔁 That change was already decided.",
    "wrong_kind": "🔁 That is not what this change takes: `/memory changes` says what each one takes.",
    "replaced_since": "🔁 That fact has changed again since. Undo the newer change first.",
    "forgotten": "🔁 The earlier value was forgotten, so it cannot come back.",
    "not_written": "🔁 Kazma could not save the value. Nothing changed.",
    "not_theirs": "🔁 That is another member's fact: only they or an owner of this space decides on it.",
    "identity_unavailable": "🔁 Who may decide this could not be read right now. Nothing changed; try again.",
}


def _memory_changes(sub: str, parts: list[str], tenant: str) -> str:
    """``/memory changes`` lists the open changes to facts the user stated:
    an update Kazma made from their words (``/memory undo <id>`` takes it
    back) and a correction it was not sure was theirs (``/memory confirm
    <id>`` or ``/memory dismiss <id>``). Runs in the resolver's thread."""
    from kazma_core.memory import changes

    if sub == "changes":
        rows = changes.open_changes(tenant_id=tenant)
        if not rows:
            return "🔁 Nothing has changed in the facts you told Kazma, and nothing is waiting for your answer."
        lines = ["🔁 Changes to what you told Kazma:"]
        for change in rows:
            ref = changes.short_ref(change["id"])
            what = str(change["predicate"]).replace("_", " ")
            if change["kind"] == "update" and changes.is_ending(change):
                lines.append(f"• {what}: no longer {change['old_value']}. Undo it: `/memory undo {ref}`")
            elif change["kind"] == "update":
                lines.append(f"• {what}: was {change['old_value']}, now {change['new_value']}. "
                             f"Undo it: `/memory undo {ref}`")
            elif changes.is_ending(change):
                lines.append(f"• {what}: Kazma kept {change['old_value']}; you may have said it is no longer "
                             f"true. `/memory confirm {ref}` ends it, `/memory dismiss {ref}` keeps it.")
            elif change["kind"] == "reading":
                lines.append(f"• {what}: Kazma read {change['new_value']} in your message. "
                             f"`/memory confirm {ref}` if this is right, `/memory dismiss {ref}` if not you.")
            else:
                lines.append(f"• {what}: Kazma kept {change['old_value']}; you may have said "
                             f"{change['new_value']}. `/memory confirm {ref}` changes it, "
                             f"`/memory dismiss {ref}` keeps it.")
        return "\n".join(lines)
    ref = (parts[2] if len(parts) > 2 else "").replace("`", "")[:40]
    if not ref:
        return f"🔁 Which change? `/memory changes` lists them with their ids, then `/memory {sub} <id>`."
    try:
        out = changes.decide_change(ref, sub, tenant_id=tenant, actor="chat_command")
    except changes.ChangeRefusedError as refused:
        return _CHANGE_REFUSALS.get(refused.code, "🔁 That change could not be made.").format(ref=ref)
    change = out["change"]
    what = str(change["predicate"]).replace("_", " ")
    if sub == "undo":
        return f"↩️ Undone: {what} is {change['old_value']} again."
    reading = change["kind"] == "reading"
    if sub == "confirm":
        if reading:
            return f"✅ Kept as yours: {what} is {change['new_value']}."
        again = f" `/memory undo {out['update_ref']}` takes it back." if out.get("update_ref") else ""
        if changes.is_ending(change):
            return f"✅ Ended: {what} is no longer {change['old_value']}.{again}"
        return f"✅ Changed: {what} is now {change['new_value']}.{again}"
    if reading:
        return f"👍 Removed: Kazma no longer reads {what} as {change['new_value']}, and will not file it again."
    return f"👍 Nothing changed: {what} is still {change['old_value']}."


def _cmd_cost(ctx: dict[str, Any]) -> str:
    """``/cost``: this chat's model calls, summed from the per-call ledger
    (``llm_calls.db``). Until 2026-10-01 it said ``$0.0000`` whatever the
    chat had spent: the gateway set both numbers to zero."""
    if ctx.get("cost_tracking") is False:
        return (
            "💰 Cost tracking is off (`agent.nonstop.ledger.enabled`), so this "
            "chat's model calls are not recorded."
        )
    tokens, cost, calls = ctx.get("total_tokens"), ctx.get("total_cost"), ctx.get("total_calls")
    if not isinstance(tokens, int) or not isinstance(cost, (int, float)) or not isinstance(calls, int):
        return "💰 Session cost: unknown (the cost ledger could not be read)."
    # Calls with no known price are not in ``cost`` (kazma_core.model_prices):
    # every model was priced as gpt-4o-mini until 2026-11-08.
    unpriced = int(ctx.get("unpriced_calls") or 0)
    shown = f"`${cost:.4f}`" if not unpriced else (f"at least `${cost:.4f}`" if cost else "unknown")
    text = (
        f"💰 Session cost: {shown} ({count_noun(tokens, 'token')}, "
        f"{count_noun(calls, 'model call')})"
    )
    if unpriced:
        text += (
            f" — {count_noun(unpriced, 'call')} had no known price; set it in "
            "Settings → Providers & Connectors → Models → Model details"
        )
    return text


# ── Replay / Time Travel ────────────────────────────────────────────


def _cmd_replay(text: str, ctx: dict[str, Any]) -> str | None:
    """Handle /replay commands for time travel.

    Sub-commands:
        /replay list               — this chat's saved steps, turn by turn
        /replay <step>             — restore to that step (graph handler)
        /replay compare <a> <b>    — compare two steps
        /replay clear              — delete this chat's saved steps

    A step is named by its id as the list shows it (an iteration number is
    no address: it restarts every turn, TT-01). Returns None for
    ``/replay <step>`` so it falls through to the graph handler
    (``_handle_replay``), which restores through ``kazma_ui.thread_rewind``.
    """
    recorder, engine = _get_replay_components()
    if recorder is None or engine is None:
        return "⏳ Time travel not yet available."

    parts = text.strip().split()
    # parts[0] is "/replay"
    sub = parts[1].lower() if len(parts) > 1 else ""

    thread_id = ctx.get("thread_id", "default")

    if sub == "list" or sub == "":
        return _replay_list(recorder, thread_id)
    if sub == "compare":
        return _replay_compare(recorder, engine, parts, thread_id)
    if sub == "clear":
        return _replay_clear(recorder, thread_id, ctx)
    if len(parts) > 2:
        return "⚠️ Usage: `/replay <step>` — one step id from `/replay list`."
    return None  # graph handler (_handle_replay) does the restore


def _replay_list(recorder, thread_id: str) -> str:
    """This chat's saved steps, each turn once, each step once inside it."""
    from kazma_core.time_travel import SnapshotStoreError

    try:
        snapshots = recorder.list_snapshots(thread_id)
    except SnapshotStoreError as exc:
        logger.warning("[slash] /replay list failed: %s", exc)
        return "⚠️ The saved steps could not be read (the server log says why)."

    if not snapshots:
        return "📭 No steps of this chat have been saved."

    from kazma_ui.replay_routes import group_steps

    lines = ["🕰️ *Saved steps* (restore with `/replay <id>`, branch with `/fork <id>`):\n"]
    for turn in group_steps(snapshots):
        label = f"turn {turn['turn_index']}" if turn["turn_index"] else "an earlier turn"
        lines.append(f"*{label}*")
        for step in turn["steps"]:
            model = step.get("model_used") or "—"
            when = str(step.get("timestamp") or "")[:16].replace("T", " ")
            mark = " (too large to restore)" if step.get("truncated") else ""
            lines.append(f"• `{str(step['id'])[:8]}` step {step['step']} — {when} — {model}{mark}")
    return "\n".join(lines)


def _replay_compare(recorder, engine, parts: list, thread_id: str) -> str:
    """Compare two steps via ReplayEngine.compare_replays()."""
    from kazma_core.time_travel import SnapshotStoreError

    if len(parts) < 4:
        return "⚠️ Usage: `/replay compare <a> <b>` — two step ids from `/replay list`."
    try:
        a = recorder.resolve_ref(thread_id, parts[2])
        b = recorder.resolve_ref(thread_id, parts[3])
        if a is None or b is None:
            return f"📭 No step `{parts[2] if a is None else parts[3]}` in this chat. `/replay list` shows each step's id."
        state_a = engine.replay_from(thread_id, a)
        state_b = engine.replay_from(thread_id, b)
        if state_a is None or state_b is None:
            return "📭 Those steps could not be loaded."
        diff = engine.compare_replays(state_a, state_b)
    except SnapshotStoreError as exc:
        logger.warning("[slash] /replay compare failed: %s", exc)
        return "⚠️ The saved steps could not be read (the server log says why)."

    return _format_compare_diff(a[:8], b[:8], diff)


def _format_compare_diff(iter_a: str, iter_b: str, diff: dict[str, Any]) -> str:
    """Render a compare_replays() diff dict as a Markdown table."""
    def _arrow(delta: int | float) -> str:
        if delta > 0:
            return f"+{delta}"
        return str(delta)

    lines = [f"🕰️ *Comparison: step {iter_a} vs {iter_b}:*\n"]
    lines.append("| Metric | Step {} | Step {} | Delta |".format(iter_a, iter_b))
    lines.append("|---|---|---|---|")
    lines.append("| Messages | {} | {} | {} |".format(
        diff["original_message_count"], diff["replayed_message_count"],
        _arrow(diff["message_count_delta"])))
    lines.append("| Iteration | {} | {} | {} |".format(
        diff["original_iteration"], diff["replayed_iteration"],
        _arrow(diff["iteration_delta"])))
    lines.append("| Model | {} | {} | {} |".format(
        diff["original_model"], diff["replayed_model"],
        "changed" if diff["model_changed"] else "same"))
    lines.append("| Cost (USD) | {:.4f} | {:.4f} | {} |".format(
        diff["original_cost_usd"], diff["replayed_cost_usd"],
        _arrow(diff["cost_delta_usd"])))
    lines.append("| Tool calls | {} | {} | {} |".format(
        diff["original_tool_calls"], diff["replayed_tool_calls"],
        _arrow(diff["tool_calls_delta"])))
    lines.append("| Next node | {} | {} | {} |".format(
        diff["original_next_node"], diff["replayed_next_node"],
        "changed" if diff["routing_changed"] else "same"))
    if diff["identical"]:
        lines.append("\n✅ States are **identical**.")
    return "\n".join(lines)


def _replay_clear(recorder, thread_id: str, ctx: dict[str, Any] | None = None) -> str:
    """Delete every saved step of this chat, under each of its keys (TT-05)."""
    from kazma_core.english_count import count_noun
    from kazma_core.time_travel import SnapshotStoreError, forget_thread_snapshots
    from kazma_core.time_travel_audit import write_audit_row

    from kazma_ui.thread_rewind import RewindRefused, _theirs_to_change, chat_keys_for

    try:
        # The chat's opener or an owner of the space deletes its steps,
        # as on the web (``thread_rewind._theirs_to_change``).
        _theirs_to_change(thread_id)
    except RewindRefused as refused:
        if refused.code == "identity_unavailable":
            return "⚠️ Whose chat this is could not be read right now, so nothing was deleted. Try again."
        return "⛔ Only the person who started this chat, or an owner of this space, can delete its steps."
    try:
        count = forget_thread_snapshots(chat_keys_for(thread_id), recorder=recorder)
    except SnapshotStoreError as exc:
        logger.warning("[slash] /replay clear failed: %s", exc)
        return f"⚠️ Could not delete the saved steps: {exc}"
    platform = str((ctx or {}).get("platform") or "gateway")
    write_audit_row("clear", "ok", actor=f"{platform}:{(ctx or {}).get('sender_id') or ''}",
                    surface=platform, thread_id=thread_id, detail={"deleted": count})
    return f"🗑️ Deleted {count_noun(count, 'saved step')} of this chat."


# ── Config Wizard ──────────────────────────────────────────────────────


def _cmd_config(text: str, ctx: dict[str, Any]) -> str:
    """Handle /config sub-commands.

    Sub-commands:
        /config show                        — display current config table
        /config model <name>                — switch model
        /config personality <name>          — switch personality (delegates)
        /config memory on|off               — toggle memory
        /config tools list                  — show enabled tools
        /config tools toggle <name>         — enable/disable a tool
        /config export                      — export config as JSON
    """
    parts = text.strip().split()
    sub = parts[1].lower() if len(parts) > 1 else "show"

    if sub in ("show", ""):
        return _config_show(ctx)
    if sub == "model":
        return _config_model(parts, ctx)
    if sub == "personality":
        return _config_personality(parts)
    if sub == "memory":
        return _config_memory(parts)
    if sub == "tools":
        return _config_tools(parts, ctx)
    if sub == "export":
        return _config_export()
    return _config_usage()


def _config_show(ctx: dict[str, Any]) -> str:
    """Format current config as a table."""
    from kazma_core.memory.config import memory_enabled as _memory_enabled

    config = _load_config()
    model = _resolve_current_model(config, ctx)
    personality = _resolve_personality(config)
    memory_enabled = _memory_enabled()
    tools = [str(s["name"]) for s in _mcp_servers()]

    lines = [
        "⚙️ *Current Configuration*",
        "",
        "```",
        f"{'Setting':<20} {'Value':<30}",
        f"{'───────':<20} {'─────':<30}",
        f"{'Model':<20} {model:<30}",
        # The install's default, when this chat runs on another (its /model).
        *([f"{'Install default':<20} {ctx['default_model']:<30}"] if ctx.get("default_model") else []),
        f"{'Personality':<20} {personality:<30}",
        f"{'Memory':<20} {'enabled' if memory_enabled else 'disabled':<30}",
        f"{'MCP servers':<20} {', '.join(tools) if tools else '(none)':<30}",
        "```",
    ]
    return "\n".join(lines)


def _config_model(parts: list, ctx: dict[str, Any]) -> str:
    """Show or switch the active model (``switch_model_from_chat``)."""
    if len(parts) < 3:
        current = _resolve_current_model(_load_config(), ctx)
        default = f"\nInstall default: **{ctx['default_model']}**" if ctx.get("default_model") else ""
        return f"🧠 Current model: **{current}**{default}\n\nUsage: `/config model <name>`"
    return switch_model_from_chat(parts[2])  # model names are case-sensitive


def switch_model_from_chat(model_id: str) -> str:
    """Switch the process's model the one way, and say what happened.

    ``switch_active_model`` sets the model AND its provider and rebinds the
    live agent. The ``/model`` menu and ``/config model`` both come here.
    Until 2026-10-01 ``/config model`` wrote ``llm.model`` alone -- a legacy
    key the registry reads only when no profile is active, so the running
    agent kept its model -- and said "Switched" even when the write failed.
    Blocking (settings writes, a graph recompile): call it from a thread.
    """
    from kazma_core.agent_runner import KazmaAgent
    from kazma_core.runtime.model_switch import switch_active_model
    from kazma_core.service_container import get_container

    container = get_container()
    agent = container.get(KazmaAgent) if container.has(KazmaAgent) else None
    result = switch_active_model(model_id, agent=agent)
    if result.ok:
        return f"✅ Switched to **{result.model}** (provider: {result.provider or '—'})"
    return f"⚠️ Failed to switch model: {result.error or result.error_code or 'unknown'}"


def _config_personality(parts: list) -> str:
    """Delegate personality switching to kazma-core."""
    # Reconstruct the equivalent /personality command
    if len(parts) < 3:
        sub_text = "/personality"
    else:
        sub_text = f"/personality {parts[2]}"
    try:
        from kazma_core.tools.personality_cmd import handle_personality_command
        return handle_personality_command(sub_text)
    except ImportError:
        logger.info("[slash] kazma_core.tools.personality_cmd not available")
        return "🎭 Personality switching is handled by the agent. Try `/personality` directly."


def _config_memory(parts: list) -> str:
    """Turn memory on or off: ``memory.enabled``, the one key it changes
    (read live by ``kazma_core.memory.config``). It used to save the whole
    merged configuration back, every setting, to change this one."""
    from kazma_core.memory.config import memory_enabled

    if len(parts) < 3 or parts[2].lower() not in ("on", "off"):
        state = "enabled" if memory_enabled() else "disabled"
        return f"💾 Memory is currently **{state}**.\n\nUsage: `/config memory on` or `/config memory off`"

    toggle = parts[2].lower()
    try:
        _get_config_store().set("memory.enabled", toggle == "on", "memory")
    except Exception as exc:
        logger.warning("[slash] /config memory could not be saved: %s", exc)
        return f"⚠️ Memory was not changed: {exc}"
    return f"💾 Memory **{toggle.upper()}**."


def _mcp_servers() -> list[dict[str, Any]]:
    """The MCP servers as Settings -> MCP lists them (settings over kazma.yaml)."""
    from kazma_core.mcp_servers_store import list_mcp_servers

    return [s for s in list_mcp_servers() if isinstance(s, dict) and s.get("name")]


def _config_tools(parts: list, ctx: dict[str, Any]) -> str:
    """``/config tools list|toggle``: the MCP servers, switched the way
    Settings -> MCP switches them: saved (``set_mcp_server_enabled``) and
    applied now -- the server started or stopped through the running agent
    (``ctx["apply_mcp_server"]``, which the gateway fills). The toggle used
    to write ``mcp.disabled_servers``, which nothing reads, and report the
    server disabled; until 2026-10-02 it then applied at the next start."""
    if len(parts) < 3:
        return _config_usage()

    action = parts[2].lower()
    servers = _mcp_servers()

    from kazma_core.mcp_servers_store import server_enabled

    if action == "list":
        if not servers:
            return "🔧 No MCP servers are configured.\n\nAdd one in the Web UI under Settings → MCP."
        lines = ["🔧 *MCP servers:*", ""]
        for server in servers:
            line = f"• `{server['name']}`"
            if not server_enabled(server):
                line += " _(disabled)_"
            lines.append(line)
        return "\n".join(lines)

    if action == "toggle" and len(parts) >= 4:
        wanted = parts[3].lower()
        match = next((s for s in servers if str(s["name"]).lower() == wanted), None)
        if match is None:
            available = ", ".join(str(s["name"]) for s in servers) or "(none)"
            return f"❌ Unknown MCP server: `{parts[3]}`\n\nAvailable: {available}"
        from kazma_core.mcp_servers_store import set_mcp_server_enabled

        name, enable = str(match["name"]), not server_enabled(match)
        try:
            set_mcp_server_enabled(name, enable)
        except Exception as exc:
            logger.warning("[slash] /config tools toggle could not be saved: %s", exc)
            return f"⚠️ `{name}` was not changed: {exc}"
        state = "enabled" if enable else "disabled"
        switch = ctx.get("apply_mcp_server")
        if switch is None:
            return f"🔧 MCP server `{name}` **{state}**. It applies when Kazma next starts."
        verb = "start" if enable else "stop"
        try:
            outcome = switch(name, enable)
        except Exception as exc:  # noqa: BLE001 -- a timeout or a loop shutting down; said, not raised
            logger.warning("[slash] /config tools toggle could not %s %s now: %s", verb, name, exc)
            outcome = {"status": "error", "error": str(exc) or type(exc).__name__}
        if outcome.get("status") != "ok":
            return (
                f"🔧 MCP server `{name}` **{state}**, but it could not {verb} now: "
                f"{outcome.get('error') or 'no reason given'}. The setting applies when Kazma next starts."
            )
        return f"🔧 MCP server `{name}` **{state}**: {'running' if enable else 'stopped'} now."

    return "Usage: `/config tools list` or `/config tools toggle <name>`"


def _config_export() -> str:
    """Export current config as JSON."""
    try:
        config = _load_config()
        # Deep-redact sensitive keys at all nesting levels
        safe = _redact_secrets(config)
        return f"```json\n{json.dumps(safe, indent=2, ensure_ascii=False)}\n```"
    except Exception as exc:
        logger.warning("[slash] /config export failed: %s", exc)
        return f"⚠️ Could not export config: {exc}"


def _redact_secrets(obj: Any) -> Any:
    """Recursively redact sensitive keys in a nested dict/list.

    A key is a secret by the Settings masker's rule
    (``config_mask.key_is_secret``; this kept seven exact names, and
    ``client_secret``, ``access_token`` or an MCP server's ``OPENAI_KEY``
    were exported as they were). Leaves keep their value with any URL
    password and token-shaped value masked: a key rule cannot see those.
    """
    from kazma_core.security.config_mask import key_is_secret

    if isinstance(obj, dict):
        return {
            k: ("***REDACTED***" if key_is_secret(str(k)) and v else _redact_secrets(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_secrets(item) for item in obj]
    from kazma_core.security.url_credentials import mask_url_credentials_deep

    return mask_url_credentials_deep(obj)


def _config_usage() -> str:
    return (
        "⚙️ *Config Wizard — available sub-commands:*\n\n"
        "• `/config show` — Display current configuration\n"
        "• `/config model <name>` — Switch model\n"
        "• `/config personality <name>` — Switch personality\n"
        "• `/config memory on|off` — Toggle memory\n"
        "• `/config tools list` — Show the MCP servers\n"
        "• `/config tools toggle <name>` — Turn an MCP server on or off (now and at every start)\n"
        "• `/config export` — Export config as JSON"
    )


# ── Config helpers ────────────────────────────────────────────────────


def _resolve_current_model(config: dict[str, Any], ctx: dict[str, Any]) -> str:
    """The model this chat runs on, as the gateway read it (``ctx["model"]``:
    ``runtime.running_model``, the chat's own ``/model`` else the default).

    It fell back to the YAML's ``llm.model`` / ``models.default``: the
    install's model, shown in a chat set to another. A model that could not
    be read is said so (§46). *config* keeps the callers' shape."""
    del config
    return str(ctx.get("model") or "") or "(could not be read)"


def _resolve_personality(config: dict[str, Any]) -> str:
    """Resolve the current personality name."""
    try:
        from kazma_core.personalities import get_current_personality
        return get_current_personality(config=config).name
    except ImportError:
        return config.get("agent", {}).get("personality", "default")

