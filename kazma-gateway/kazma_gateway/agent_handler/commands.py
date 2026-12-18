"""Commands submodule — handling swarm slash-commands and interactive model selectors."""

from __future__ import annotations

import asyncio
import uuid
import logging
import re
from pathlib import Path
from typing import Any

from kazma_core.english_count import count_noun

from kazma_gateway.gateway import IncomingMessage, OutboundMessage, SessionStore

from .store import _build_target_id
from .swarm_dispatch import (
    _dispatch_auto_route,
    _dispatch_swarm_from_chat,
    _extract_swarm_task,
    _find_worker_prompt_split,
    _send_swarm_reply,
)

logger = logging.getLogger(__name__)


def _admin_hint() -> str:
    """``allowlists.admin_hint``: how one becomes able to run an admin-only
    command (S3-08). No I/O."""
    from kazma_gateway.allowlists import admin_hint

    return admin_hint()

__all__: list[str] = ["safe_repo_dir_name"]

# The last path segment of a repo slug becomes a directory name in the
# projects folder; validate it centrally (traversal guard, audit H14/H15).
_SAFE_REPO_DIR_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def safe_repo_dir_name(owner_repo: str) -> str | None:
    """Return the last ``/`` segment of *owner_repo* when safe as a directory
    name, else ``None``.

    Rejects empty segments, traversal ('..'), and any character outside
    ``[A-Za-z0-9._-]`` so a crafted slug can never escape the projects
    folder. Shared by the ``/ide repo clone`` command and the
    Web ``POST /api/github/repos/clone`` router.
    """
    if not owner_repo:
        return None
    segment = owner_repo.rsplit("/", 1)[-1]
    if segment in ("", ".", ".."):
        return None
    if not _SAFE_REPO_DIR_SEGMENT_RE.match(segment):
        return None
    return segment


async def _command_claimed(msg: IncomingMessage, store: SessionStore, manager: Any, thread_id: str,
                           feature: str, *, mine: bool) -> bool | None:
    """Whether a command handler takes *msg*, with *feature*'s check
    (Spaces S2-11): False when it is not the handler's command (*mine*, the
    handler's own reading of it: a prefix, a bot's name, a bare "use the
    swarm to ..."); True when it is, and the person has not got *feature*
    -- the refusal is said, in the message's language, and the command is
    handled; None to go on. Every command handler of a feature asks it
    first, so no spelling of a command passes. The feature is asked only
    where Spaces is enforced and a person is bound."""
    from kazma_core.spaces.scope import bound_asker, spaces_enforced

    if not mine:
        return False
    if not (spaces_enforced() and bound_asker()):
        return None
    from kazma_core.spaces.features import feature_refusal

    refused = await asyncio.to_thread(feature_refusal, feature, msg.text)
    if not refused:
        return None
    ctx = await store.get(thread_id) or msg.context_metadata
    sent = await manager.send(OutboundMessage(target_id=_build_target_id(msg.platform, ctx),
                                              text="⛔ " + refused, context_metadata=ctx))
    if not sent:
        logger.warning("[agent-handler] the %s refusal did not reach the chat thread=%s",
                       feature, thread_id[:12])
    return True


async def _try_swarm_command(
    msg: IncomingMessage,
    state: dict[str, Any],
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """Check if a message is a swarm command and handle it.

    Trigger patterns (case-insensitive):
        /swarm <worker> <task>               — dispatch to one worker
        /swarm pipeline|consult|fanout ...   — structured patterns
        /swarm broadcast <task>              — all workers
        /swarm status                        — show swarm status
        /swarm list                          — list workers
        /swarm <natural language task>       — auto-route via CapabilityRouter

        Also accepts bare mentions:
        "use the swarm to research X"
        "swarm: implement Y"
        "swarm analyze Z"

    Returns ``True`` if the message was handled (swarm intent detected),
    ``False`` to continue with normal graph processing.
    """
    text = (msg.text or "").strip()
    if not text:
        return False

    # ── Detect swarm intent ─────────────────────────────────────
    # Accept both "/swarm ..." and bare "swarm" mentions.
    is_slash = text.lower().startswith("/swarm")
    # Bare-word detection: only trigger on explicit intent patterns,
    # not just any message containing the word "swarm".
    # E.g. "use the swarm to X" → yes, "I saw a swarm of bees" → no.
    text_lower = text.lower()
    bare_swarm = False
    if not is_slash:
        import re
        # Only match specific command patterns, not arbitrary word usage
        bare_patterns = [
            r'(?:use|ask|tell)\s+(?:the\s+)?swarm\s+(?:to\s+)?',
            r'let\s+(?:the\s+)?swarm\s+',
            r'^swarm\s*:\s*',  # "swarm: task" (must be at start)
            r'^swarm\s+\S',    # "swarm <task>" (must be at start)
        ]
        for pat in bare_patterns:
            if re.match(pat, text_lower):
                bare_swarm = True
                break

    claimed = await _command_claimed(msg, store, manager, thread_id, "swarm", mine=is_slash or bare_swarm)
    if claimed is not None:
        return claimed

    # Lazy import — skip if swarm engine isn't available
    try:
        from kazma_core.swarm.engine import get_swarm_engine
        engine = get_swarm_engine()
    except Exception as _e:
        logger.debug("[AgentHandler] Swarm engine not available: %s", _e)
        return False  # swarm not initialized, fall through to graph

    # ── Extract the command body (everything after the trigger) ──
    if is_slash:
        # "/swarm ..." → take everything after "/swarm "
        parts = text.split(None, 2)  # ["/swarm", subcommand, rest]
        if len(parts) < 2:
            # Just "/swarm" with nothing else → show help
            await _send_swarm_reply(msg, store, manager, thread_id,
                "🐝 **Swarm Commands**\n\n"
                "/swarm `<worker>` `<task>` — dispatch to one worker\n"
                "/swarm pipeline `<w1,w2,...>` `<task>` — sequential pipeline\n"
                "/swarm consult `<w1,w2,...>` `<task>` — parallel consult\n"
                "/swarm fanout `<w1,w2,...>` `<task>` — parallel fan-out\n"
                "/swarm broadcast `<task>` — all workers\n"
                "/swarm `<task>` — auto-route to best workers\n"
                "/swarm status — show swarm status\n"
                "/swarm list — list workers\n"
                "/swarm config — show output routing config\n"
                "/swarm config group `<chat_id>` — route output to a Telegram group\n"
                "/swarm config clear — disable output routing\n\n"
                "Or just say: *use the swarm to <task>*\n\n"
                "Append `-> telegram:<chat_id>` to any task for one-off routing."
            )
            return True
        sub = parts[1].lower()
        task_body = parts[2] if len(parts) > 2 else ""
    else:
        # Bare mention: strip the trigger phrase, keep the rest as the task
        sub = ""
        task_body = _extract_swarm_task(text)

    # ── Known subcommands (only for /swarm prefix) ──────────────
    if is_slash:
        # /swarm status
        if sub == "status":
            try:
                worker_names = engine.worker_names
                status_lines = ["🐝 Swarm Status\n", f"Workers: {len(worker_names)}"]
                for name in worker_names:
                    w = engine.get_worker(name)
                    busy = " (busy)" if w and getattr(w, "busy", False) else ""
                    model = f" [{getattr(w, 'model', '?')}]" if w and getattr(w, 'model', "") else ""
                    status_lines.append(f"  • {name}{busy}{model}")
                await _send_swarm_reply(msg, store, manager, thread_id, "\n".join(status_lines))
            except Exception as exc:
                await _send_swarm_reply(msg, store, manager, thread_id, f"⚠️ Status error: {exc}")
            return True

        # /swarm list
        if sub == "list":
            try:
                names = engine.worker_names
                if not names:
                    await _send_swarm_reply(msg, store, manager, thread_id, "No workers registered.")
                else:
                    lines = [f"🐝 Workers ({len(names)}):"]
                    for name in names:
                        w = engine.get_worker(name)
                        role = getattr(w, "role", "") or ""
                        model = getattr(w, "model", "") or ""
                        lines.append(f"  • {name}" + (f" ({role})" if role else "") + (f" [{model}]" if model else ""))
                    await _send_swarm_reply(msg, store, manager, thread_id, "\n".join(lines))
            except Exception as exc:
                await _send_swarm_reply(msg, store, manager, thread_id, f"⚠️ List error: {exc}")
            return True

        # /swarm config [group <chat_id> | clear]
        if sub == "config":
            return await _handle_swarm_config_command(
                msg, store, manager, thread_id, task_body,
            )

        # /swarm broadcast <prompt>
        if sub == "broadcast":
            prompt = task_body
            if not prompt:
                await _send_swarm_reply(msg, store, manager, thread_id, "⚠️ Usage: /swarm broadcast <prompt>")
                return True
            return await _dispatch_swarm_from_chat(
                msg, store, manager, thread_id, engine,
                workers=[], task=prompt, pattern="broadcast",
            )

        # /swarm pipeline|consult|fanout <workers> <prompt>
        if sub in ("pipeline", "consult", "fanout", "dispatch"):
            if not task_body:
                await _send_swarm_reply(msg, store, manager, thread_id,
                    f"⚠️ Usage: /swarm {sub} <workers> <prompt>")
                return True

            if sub == "dispatch":
                worker_parts = task_body.split(None, 1)
                if len(worker_parts) < 2:
                    await _send_swarm_reply(msg, store, manager, thread_id,
                        "⚠️ Usage: /swarm dispatch <worker> <prompt>")
                    return True
                return await _dispatch_swarm_from_chat(
                    msg, store, manager, thread_id, engine,
                    workers=[worker_parts[0]], task=worker_parts[1], pattern="dispatch",
                )

            split_idx = _find_worker_prompt_split(task_body)
            if split_idx is None:
                await _send_swarm_reply(msg, store, manager, thread_id,
                    f"⚠️ Usage: /swarm {sub} <worker1,worker2,...> <prompt>")
                return True

            workers_str = task_body[:split_idx].strip()
            prompt = task_body[split_idx:].strip()
            workers = [w.strip() for w in workers_str.split(",") if w.strip()]
            if not workers or not prompt:
                await _send_swarm_reply(msg, store, manager, thread_id,
                    f"⚠️ Usage: /swarm {sub} <worker1,worker2,...> <prompt>")
                return True

            return await _dispatch_swarm_from_chat(
                msg, store, manager, thread_id, engine,
                workers=workers, task=prompt, pattern=sub,
            )

    # ── Natural language auto-route ─────────────────────────────
    # If we reach here, the message triggered swarm intent but didn't
    # match any known subcommand. Treat the full body as a task and
    # auto-route to the best-matching workers via CapabilityRouter.
    if not task_body:
        task_body = text  # fallback: use the full message

    # Skip if the extracted task is too short to be meaningful
    if len(task_body.strip()) < 3:
        await _send_swarm_reply(msg, store, manager, thread_id,
            "🐝 What would you like the swarm to do?\n\n"
            "Examples:\n"
            "  /swarm research the latest AI trends\n"
            "  /swarm implement a dark mode toggle\n"
            "  use the swarm to analyze this code\n"
            "  /swarm broadcast summarize today's news"
        )
        return True

    return await _dispatch_auto_route(
        msg, store, manager, thread_id, engine, task_body,
    )


async def _handle_swarm_config_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
    body: str,
) -> bool:
    """Handle ``/swarm config`` subcommands for output routing.

    Forms:
        /swarm config                       — show current config
        /swarm config group <chat_id>       — set Telegram group chat_id (enables routing)
        /swarm config disable               — disable routing (keep chat_id)
        /swarm config clear                 — clear output target entirely
    """
    parts = body.split(None, 1)
    action = parts[0].lower() if parts else ""
    arg = parts[1].strip() if len(parts) > 1 else ""

    try:
        from kazma_core.config_store import get_config_store
        cs = get_config_store()
    except ImportError:
        await _send_swarm_reply(msg, store, manager, thread_id,
            "⚠️ Config store unavailable.")
        return True

    key = "swarm.output_target"

    # ── /swarm config group <chat_id> ─────────────────────────────
    if action == "group":
        if not arg:
            await _send_swarm_reply(msg, store, manager, thread_id,
                "⚠️ Usage: /swarm config group <chat_id>\n\n"
                "Tip: group chat IDs are negative, e.g. -1001234567890")
            return True
        try:
            chat_id = int(arg)
        except ValueError:
            await _send_swarm_reply(msg, store, manager, thread_id,
                f"⚠️ Invalid chat_id: `{arg}`. It must be an integer "
                "(group IDs are negative, e.g. -1001234567890).")
            return True
        await asyncio.to_thread(cs.set, key, {
            "platform": "telegram",
            "chat_id": chat_id,
            "enabled": True,
        }, category="swarm")
        await _send_swarm_reply(msg, store, manager, thread_id,
            f"✅ Output routing enabled.\n"
            f"Swarm results will also be sent to Telegram group `{chat_id}`.\n\n"
            "Make sure the bot is a member of that group.")
        return True

    # ── /swarm config disable ─────────────────────────────────────
    if action == "disable":
        existing = await asyncio.to_thread(cs.get, key, None)
        if isinstance(existing, dict):
            existing["enabled"] = False
            await asyncio.to_thread(cs.set, key, existing, category="swarm")
        await _send_swarm_reply(msg, store, manager, thread_id,
            "✅ Output routing disabled (config retained).")
        return True

    # ── /swarm config clear ───────────────────────────────────────
    if action == "clear":
        await asyncio.to_thread(cs.delete, key)
        await _send_swarm_reply(msg, store, manager, thread_id,
            "✅ Output routing cleared.")
        return True

    # ── /swarm config (show current) ──────────────────────────────
    current = await asyncio.to_thread(cs.get, key, None)
    if not isinstance(current, dict) or not current.get("chat_id"):
        await _send_swarm_reply(msg, store, manager, thread_id,
            "🐝 **Output Routing**\n\n"
            "Status: *not configured*\n\n"
            "To route swarm output to a Telegram group:\n"
            "  /swarm config group -1001234567890\n\n"
            "The bot must be added to the group first.")
        return True

    status = "✅ enabled" if current.get("enabled") else "⏸ disabled"
    await _send_swarm_reply(msg, store, manager, thread_id,
        f"🐝 **Output Routing**\n\n"
        f"Status: {status}\n"
        f"Platform: `{current.get('platform', 'telegram')}`\n"
        f"Group chat_id: `{current.get('chat_id')}`\n\n"
        "Commands:\n"
        "  /swarm config group <chat_id> — change target\n"
        "  /swarm config disable — turn off\n"
        "  /swarm config clear — remove config")
    return True


def _get_visible_providers() -> list[dict[str, Any]]:
    """The menu's groups (:func:`_model_menu`). Blocking."""
    return _model_menu()[0]


def _model_menu() -> tuple[list[dict[str, Any]], str]:
    """``(groups, default)``: the model list every picker reads (kazma_core.models.options,
    providers stage 3), by provider: ``{name, display_name, models, refs,
    unserved}`` (``unserved``: the references whose location does not serve
    them, the active model kept so the menu is never blank: marked).
    Only providers that can answer a chat: keyless cloud providers and
    speech services were offered here and failed when picked. ``default``
    is the default the person of this chat has (``offered``'s, the one rule
    their work runs on): the menu named the install's model, which a member
    may not use (review of 3b2daaed2). Blocking: callers run it off the
    loop."""
    try:
        from kazma_core.model_registry import get_model_registry
        from kazma_core.models.options import model_options
        from kazma_core.spaces.person_models import offered

        groups: dict[str, dict[str, Any]] = {}
        # The models the person of this chat may use (Spaces S2-03): one not
        # listed is not found, so /model cannot choose it.
        menu = offered(model_options(get_model_registry(), details=False))
        for o in menu["options"]:
            g = groups.setdefault(o["provider"], {
                "name": o["provider"], "display_name": o["provider_label"], "models": [], "refs": [],
                "unserved": [], "failing": {}})
            g["models"].append(o["model"])
            g["refs"].append(o["ref"])
            if o.get("served") is False:
                g["unserved"].append(o["ref"])
            if o.get("failing"):
                # Its provider's last check failed (live, 6 Dec): said.
                g["failing"][o["ref"]] = str(o["failing"])
        return list(groups.values()), str(menu.get("default") or "")
    except Exception as exc:
        logger.warning("[agent-handler] Failed to get providers: %s", exc)
        return [], ""


def _activate_workspace(ws_id: str) -> bool:
    """Make a workspace the active one and point the IDE at it.

    Blocking -- a workspace-store write, the binding bus it notifies (the
    MCP rebind) and the IDE root refresh -- so the chat commands run it with
    ``asyncio.to_thread``, never on the event loop every platform shares.
    """
    from kazma_core.ide.service import get_ide_service
    from kazma_core.stores import get_workspace_store

    ok = get_workspace_store().set_active_workspace(ws_id)
    if ok:
        get_ide_service().refresh_root()
    return bool(ok)


def _register_clone(dir_name: str, repo_dir: Path, url: str, slug: str) -> None:
    """Record a fresh clone as a workspace and activate it. Blocking."""
    from kazma_core.config_store import get_config_store
    from kazma_core.stores import get_workspace_store

    store_ws = get_workspace_store()
    record = store_ws.create_workspace(dir_name, str(repo_dir))
    try:
        owner, repo = slug.split("/", 1)
        store_ws.set_repo_identity(
            str(repo_dir), repo_url=url, owner=owner, repo=repo,
            default_branch="main", is_github=True,
        )
    except Exception:  # noqa: BLE001 -- identity is a cache; the clone stands
        logger.debug("[ide] repo identity for %s not recorded", slug, exc_info=True)
    get_config_store().set("workspace.selected_path", str(repo_dir), category="workspace")
    _activate_workspace(record["id"])


async def _try_ide_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """Handle ``/ide`` coding commands across all chat platforms.

    Every subcommand drives the transport-neutral ``IdeService`` in
    ``kazma_core.ide``, so Web/TUI/chat all share one backend. Mutating
    operations (``edit``, ``run``, ``git``) flow through the shared tool
    registry and therefore trigger the same HITL danger-tool gate the agent
    and swarm use — no parallel, un-gated path is created.

    Subcommands::

        /ide                      — show help
        /ide ls [path]            — list a directory
        /ide open <file>          — read a file (shown in a code block)
        /ide edit <file> <text>   — write content to a file
        /ide delete <file>        — delete a file or directory
        /ide run <command>        — run a shell command in the workspace
        /ide runfile <file>       — run a script with its interpreter
        /ide grep <pattern> [glob]— regex search the workspace
        /ide git <subcommand>     — run a git subcommand
        /ide repo [list|switch <id>|clone <owner/repo>|<owner/repo>] — manage workspace
        /ide skill [name] [file]  — run a coding skill (refactor/tests/lint/review)
        /ide swarm <task>         — dispatch a coding task to the swarm

    Returns ``True`` if handled (so the caller skips the graph), else ``False``.
    """
    text = (msg.text or "").strip()
    claimed = await _command_claimed(msg, store, manager, thread_id, "development",
                                     mine=text.lower().startswith("/ide"))
    if claimed is not None:
        return claimed

    # Extract the command body (everything after "/ide").
    parts = text.split(None, 1)
    body = parts[1].strip() if len(parts) > 1 else ""
    tokens = body.split()
    sub = tokens[0].lower() if tokens else ""

    # The IDE is Development's, on the machine (Spaces S1-20): absent where
    # the work's space may not have it -- and, until chat apps are linked to
    # accounts (stage 3), wherever Spaces is enforced, since no space is
    # bound to a chat-app message.
    from kazma_core.spaces.scope import spaces_enforced

    if spaces_enforced():
        from kazma_core.spaces.tools import host_allowance

        allowance = await asyncio.to_thread(host_allowance)
        if not allowance.development:
            await _send_model_reply(
                msg, store, manager, thread_id,
                f"⚠️ /ide is not available here ({allowance.why_not}).",
            )
            return True

    try:
        from kazma_core.ide import get_ide_service

        ide = get_ide_service()
    except Exception as exc:
        logger.debug("[AgentHandler] IdeService unavailable: %s", exc)
        await _send_model_reply(
            msg, store, manager, thread_id,
            "⚠️ IDE service is unavailable in this deployment.",
        )
        return True

    # ── Help ────────────────────────────────────────────────────────
    if sub in ("", "help"):
        await _send_model_reply(
            msg, store, manager, thread_id,
            "🖥️ **Kazma IDE**\n\n"
            "All commands operate inside the active workspace.\n\n"
            "`/ide ls [path]` — list a directory\n"
            "`/ide open <file>` — read a file\n"
            "`/ide edit <file> <text>` — write content to a file\n"
            "`/ide delete <file>` — delete a file or directory\n"
            "`/ide run <command>` — run a shell command\n"
            "`/ide runfile <file>` — run a script with its interpreter\n"
            "`/ide grep <pattern> [glob]` — search the workspace\n"
            "`/ide git <subcommand>` — run git\n"
            "`/ide repo [list|switch <id>|clone <owner/repo>|<owner/repo>]` — manage workspace\n"
            "`/ide skill [name] [file]` — run a coding skill on a file\n"
            "    skills: refactor-file, write-tests, fix-lint, code-review\n"
            "`/ide swarm <task>` — dispatch a coding task to the swarm\n\n"
            "_Danger-tier operations (edit/run/git) require HITL approval._",
        )
        return True

    # ── /ide ls [path] ─────────────────────────────────────────────
    if sub == "ls":
        rel = " ".join(tokens[1:]).strip()
        res = await ide.list_path(rel)
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        if not res["files"]:
            await _send_model_reply(msg, store, manager, thread_id, f"📁 `{res['path'] or '/'}` is empty.")
            return True
        listed = "\n".join(f"  • {name}" for name in res["files"])
        await _send_model_reply(msg, store, manager, thread_id, f"📁 `{res['path'] or '/'}`\n{listed}")
        return True

    # ── /ide open <file> ───────────────────────────────────────────
    if sub == "open":
        rel = " ".join(tokens[1:]).strip()
        if not rel:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide open <file>")
            return True
        res = await ide.read_file(rel)
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        lang = res.get("lang", "plaintext")
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"📄 `{rel}` ({count_noun(res['lines'], 'line')})\n```{lang}\n{res['content']}\n```",
        )
        return True

    # ── /ide edit <file> <text> ────────────────────────────────────
    if sub == "edit":
        rest = body[len("edit"):].strip()
        if not rest:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide edit <file> <text>")
            return True
        sp = rest.split(None, 1)
        rel = sp[0]
        content = sp[1] if len(sp) > 1 else ""
        res = await ide.write_file(rel, content)
        if not res["ok"]:
            # HITL rejection surfaces here as a denied error.
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        await _send_model_reply(msg, store, manager, thread_id, f"✅ {res['output']}")
        return True

    # ── /ide delete <file> ─────────────────────────────────────────
    if sub == "delete":
        rel = " ".join(tokens[1:]).strip()
        if not rel:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide delete <file>")
            return True
        res = await ide.delete_file(rel)
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        await _send_model_reply(msg, store, manager, thread_id, f"🗑 Deleted `{rel}`.")
        return True

    # ── /ide run <command> ─────────────────────────────────────────
    if sub == "run":
        cmd = " ".join(tokens[1:]).strip()
        if not cmd:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide run <command>")
            return True
        res = await ide.run(cmd)
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"⚙️ `$ {cmd}`\n```\n{(res['output'] or '(no output)')[:4000]}\n```",
        )
        return True

    # ── /ide runfile <file> ────────────────────────────────────────
    if sub == "runfile":
        rel = " ".join(tokens[1:]).strip()
        if not rel:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide runfile <file>")
            return True
        res = await ide.run_file(rel)
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"⚙️ ran `{rel}`\n```\n{(res['output'] or '(no output)')[:4000]}\n```",
        )
        return True

    # ── /ide grep <pattern> [glob] ─────────────────────────────────
    if sub == "grep":
        rest = body[len("grep"):].strip()
        if not rest:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide grep <pattern> [glob]")
            return True
        gparts = rest.split(None, 1)
        pattern = gparts[0]
        glob = gparts[1].strip() if len(gparts) > 1 else "*.py"
        res = await ide.search(pattern, glob=glob)
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        if not res["matches"]:
            await _send_model_reply(msg, store, manager, thread_id, f"🔍 No matches for `{pattern}`.")
            return True
        matches = "\n".join(res["matches"])
        await _send_model_reply(msg, store, manager, thread_id, f"🔍 `{pattern}`\n```{matches[:4000]}\n```")
        return True

    # ── /ide git <subcommand> ──────────────────────────────────────
    if sub == "git":
        subcmd = " ".join(tokens[1:]).strip()
        if not subcmd:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide git <subcommand>")
            return True
        res = await ide.git(subcmd)
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"🌿 `git {subcmd}`\n```\n{(res['output'] or '(no output)')[:4000]}\n```",
        )
        return True

    # ── /ide skill [name] [file] ───────────────────────────────────
    if sub == "skill":
        rest = body[len("skill"):].strip()
        # No args → list available skills.
        if not rest:
            try:
                from kazma_skills.coding_skills import list_coding_skills

                skills = list_coding_skills()
            except Exception as exc:
                await _send_model_reply(msg, store, manager, thread_id, f"⚠️ Skills unavailable: {exc}")
                return True
            if not skills:
                await _send_model_reply(msg, store, manager, thread_id, "No coding skills available.")
                return True
            lines = ["🖥️ **Coding skills**\n"]
            for s in skills:
                lines.append(f"  • `{s['name']}` — {s['description']}")
            lines.append("\nUsage: `/ide skill <name> <file>`")
            await _send_model_reply(msg, store, manager, thread_id, "\n".join(lines))
            return True
        sp = rest.split(None, 1)
        skill_name = sp[0]
        target_file = sp[1].strip() if len(sp) > 1 else ""
        if not target_file:
            await _send_model_reply(
                msg, store, manager, thread_id,
                f"⚠️ Usage: /ide skill {skill_name} <file>",
            )
            return True
        try:
            from kazma_skills.coding_skills import render_instruction

            instruction = render_instruction(skill_name, target_file)
        except ValueError as exc:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {exc}")
            return True
        res = await ide.send_to_swarm(instruction, pattern="auto")
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"🔧 Skill `{skill_name}` dispatched on `{target_file}`.\nTask ID: `{res['task_id']}`",
        )
        return True

    # ── /ide repo [owner/repo | list | switch <id>] ────────────────
    # Point-and-target: activate a workspace by GitHub slug so subsequent
    # /ide and /swarm operations target that repo. This is the "work on
    # repo X from any input source" entry point (Phase 3).
    if sub == "repo":
        rest = body[len("repo"):].strip()
        if not rest:
            # List registered workspaces with their repo identity.
            try:
                from kazma_core.stores import get_workspace_store

                wsl = await asyncio.to_thread(get_workspace_store().list_workspaces)
            except Exception as exc:
                await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {exc}")
                return True
            if not wsl:
                await _send_model_reply(msg, store, manager, thread_id, "No workspaces registered.")
                return True
            lines = ["🖥️ **Workspaces**\n"]
            for w in wsl:
                marker = "🟢 " if w.get("is_active") else "   "
                slug = f"{w.get('owner')}/{w.get('repo')}" if w.get("owner") else "(no repo)"
                lines.append(f"{marker}`{w['name']}` — {slug}\n     `{w['id']}`")
            lines.append("\n`/ide repo switch <id>` to activate one.")
            lines.append("`/ide repo <owner/repo>` to clone + activate a new one.")
            await _send_model_reply(msg, store, manager, thread_id, "\n".join(lines))
            return True

        sp = rest.split(None, 1)
        action = sp[0].lower()

        # /ide repo switch <id>
        if action == "switch" and len(sp) > 1:
            ws_id = sp[1].strip()
            try:
                ok = await asyncio.to_thread(_activate_workspace, ws_id)
            except Exception as exc:
                await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {exc}")
                return True
            if ok:
                await _send_model_reply(msg, store, manager, thread_id, f"✅ Activated workspace `{ws_id}`.")
            else:
                await _send_model_reply(msg, store, manager, thread_id, f"⚠️ Workspace `{ws_id}` not found.")
            return True

        # /ide repo clone <owner/repo> — clone from GitHub + activate.
        if action == "clone" and len(sp) > 1:
            slug = sp[1].strip()
            if "/" not in slug:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⚠️ Usage: /ide repo clone <owner/repo>",
                )
                return True
            import subprocess

            from kazma_core.errors import described_error, refusal_message, validation_error
            from kazma_core.stores import get_workspace_store

            # Reuse an existing workspace if one already matches.
            existing = next(
                (w for w in await asyncio.to_thread(get_workspace_store().list_workspaces)
                 if w.get("owner") and f"{w['owner']}/{w['repo']}" == slug),
                None,
            )
            if existing:
                await asyncio.to_thread(_activate_workspace, existing["id"])
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    f"✅ `{slug}` already cloned — activated workspace `{existing['name']}`.",
                )
                return True

            dir_name = safe_repo_dir_name(slug)
            if not dir_name:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⚠️ Invalid repo slug — cannot derive a safe directory name.",
                )
                return True
            # A folder of its own in the projects folder (a counter added
            # when the name is taken): off the loop, a settings read and a mkdir.
            from kazma_core.workspace import projects_folder

            # A name GitHub allows but a folder cannot carry (".github",
            # "con") maps to one, else to "<owner>-<repo>" (review M2).
            try:
                repo_dir = await asyncio.to_thread(projects_folder.new_project_dir, dir_name,
                                                   fallback=slug.replace("/", "-"))
            except projects_folder.ProjectsFolderRefused as exc:
                await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {refusal_message(exc)}")
                return True
            except ValueError as exc:
                await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {validation_error(exc)}")
                return True
            except OSError as exc:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⚠️ " + described_error("The projects folder could not be made", exc),
                )
                return True
            url = f"https://github.com/{slug}.git"
            # Private repos: the token rides a git config header, never argv
            # (clone_auth_env); the lookup may reach the vault or mint a
            # GitHub App token over the network -- off the loop.

            from kazma_gateway.routers.github_client import get_github_token

            try:
                token = await asyncio.to_thread(get_github_token)
            except Exception:  # noqa: BLE001 -- a public repo clones without it
                logger.debug("[ide] no GitHub token for the clone", exc_info=True)
                token = ""
            from kazma_core.security import git_auth

            # S1-20: no machine credential outside the owner's space.
            clone_env = git_auth.clone_env(token)
            await _send_model_reply(
                msg, store, manager, thread_id, f"⏳ Cloning `{slug}`…",
            )
            try:
                # At Low integrity while Kazma's tools run there, from the
                # projects folder they can write (security/low_integrity).
                from kazma_core.security.low_integrity import low_command

                argv = await asyncio.to_thread(low_command, ["git", "clone", "--depth", "1", url, str(repo_dir)],
                                               tool="clone_chat", cwd=str(repo_dir.parent))
                # to_thread: a sync clone would freeze the shared event loop
                # (all platforms + web UI) for up to the 120s timeout.
                await asyncio.to_thread(
                    subprocess.run,
                    argv, cwd=str(repo_dir.parent),
                    check=True, capture_output=True, text=True, timeout=120,
                    env=clone_env,
                )
            except subprocess.CalledProcessError as exc:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    f"⚠️ Clone failed: {(exc.stderr or '')[:300]}",
                )
                return True
            except subprocess.TimeoutExpired:
                await _send_model_reply(msg, store, manager, thread_id, "⚠️ Clone timed out.")
                return True
            await asyncio.to_thread(_register_clone, dir_name, repo_dir, url, slug)
            await _send_model_reply(
                msg, store, manager, thread_id,
                f"✅ Cloned `{slug}` and activated it.\nPath: `{repo_dir}`",
            )
            return True

        # /ide repo <owner/repo> — try to match an existing workspace, else report.
        slug = rest.strip()
        try:
            from kazma_core.stores import get_workspace_store

            wsl = await asyncio.to_thread(get_workspace_store().list_workspaces)
        except Exception as exc:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {exc}")
            return True
        match = next(
            (w for w in wsl if w.get("owner") and f"{w['owner']}/{w['repo']}" == slug),
            None,
        )
        if match:
            await asyncio.to_thread(_activate_workspace, match["id"])
            await _send_model_reply(
                msg, store, manager, thread_id,
                f"✅ Activated `{slug}` (workspace `{match['name']}`).",
            )
            return True
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"ℹ️ No workspace matches `{slug}`. Clone it first via the Web UI GitHub panel, "
            f"or `/ide repo switch <id>`. Send `/ide repo` to list workspaces.",
        )
        return True

    # ── /ide swarm <task> ──────────────────────────────────────────
    if sub == "swarm":
        task = " ".join(tokens[1:]).strip()
        if not task:
            await _send_model_reply(msg, store, manager, thread_id, "⚠️ Usage: /ide swarm <task>")
            return True
        res = await ide.send_to_swarm(task, pattern="auto")
        if not res["ok"]:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {res['error']}")
            return True
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"🐝 Dispatched coding task to the swarm.\nTask ID: `{res['task_id']}`",
        )
        return True

    # Unknown subcommand → show help rather than falling through to the graph.
    await _send_model_reply(
        msg, store, manager, thread_id,
        f"⚠️ Unknown IDE subcommand `{sub}`. Send `/ide` for help.",
    )
    return True


# ── Knowledge Library commands ──────────────────────────────────────────────
#
# Knowledge audit KB-S07 (2026-10-14): ``/kb add|crawl|refresh|delete`` were
# rewritten into a model turn before this handler ran, so none of these
# branches was reachable from chat and no tool could delete a library. They
# are handled here now, deterministically: admin-only through
# ``slash_commands.changes_global_config``, every store call off the event
# loop (KB-S06), and every reply reports what the crawl journal or the store
# actually recorded -- never "complete" over a failed crawl or "ingested"
# over a failed page. Crawl state has one source: the crawl journal
# (``web_acquire.crawl_jobs``; the second registry, ``kb.ingest_jobs``, is
# retired, KB-E14).


async def _kb_crawl_outcome(job_id: str) -> dict[str, Any] | None:
    from kazma_core.web_acquire.crawl_jobs import projection

    return await asyncio.to_thread(projection, job_id)


def _kb_partial_note(found: Any) -> str:
    """A line for a search a layer of which failed while another answered:
    said, never a sure "nothing" (``KnowledgeResults.partial``, or a
    Documents search's ``partial``)."""
    partial = found.get("partial") if isinstance(found, dict) else getattr(found, "partial", False)
    if partial:
        return "\n⚠️ Part of the search could not run, so matches may be missing."
    return ""


def _kb_deleted_text(lib_id: str, outcome: dict[str, Any]) -> str:
    """The reply for a deleted library: a copy that could not be removed
    yet is named, never "deleted" alone (``knowledge_lifecycle``)."""
    documents = (f"; {count_noun(outcome['documents'], 'document')} unindexed"
                 if outcome["documents"] else "")
    pending = outcome.get("pending") or []
    if not pending:
        return f"🗑️ Deleted library `{lib_id}`, its chunks, vectors and fetched pages{documents}."
    words = {"vectors": "its meaning vectors", "fetched_pages": "its fetched pages", "crawl_jobs": "its saved crawls"}
    left = " and ".join(words.get(copy, copy) for copy in pending)
    return (f"🗑️ Deleted library `{lib_id}` and its chunks{documents}, but {left} could not be "
            "removed yet; Kazma keeps trying until they are gone.")


def _kb_outcome_text(lib_id: str, job: dict[str, Any] | None, verb: str) -> str:
    """The reply for a finished crawl, from the journal's own record."""
    if job is None:
        return f"⚠️ The {verb} of `{lib_id}` left no record; check `/kb status {lib_id}`."
    status = (job.get("acquisition") or {}).get("status", "unknown")
    counts = (f"{job.get('fetched', 0)} of {count_noun(job.get('discovered', 0), 'page')} stored, "
              f"{count_noun(job.get('ingested', 0), 'new chunk')}, failed: {job.get('failed', 0)}")
    if job.get("removed"):
        # Pages the site no longer has, taken out of the library (2026-11-13).
        counts += f", removed: {job['removed']}"
    if status == "completed":
        return f"✅ The {verb} of `{lib_id}` finished: {counts}."
    if status == "partial":
        return f"⚠️ The {verb} of `{lib_id}` finished with failures: {counts}. {job.get('message', '')}".strip()
    return f"⚠️ The {verb} of `{lib_id}` did not finish ({status}): {job.get('message', '') or counts}"


async def _kb_run_crawl(msg, store, manager, thread_id, lib_id: str, url: str, *,
                        max_pages: int | None, kind: str, name: str = "") -> None:
    """Admit a crawl in the journal, then run it in the background and
    report the journal's outcome when it ends."""
    from kazma_core.stores.knowledge import (
        KnowledgeStorageFull,
        KnowledgeUrlRefused,
        get_knowledge_store,
        validate_web_url,
    )
    from kazma_core.stores.knowledge_ingest import _prepare_ingest_site, ingest_site
    from kazma_core.web_acquire.crawl_jobs import call
    from kazma_core.web_acquire.result import AcquisitionError

    verb = "refresh" if kind == "refresh" else "crawl"
    try:
        url = validate_web_url(url)
    except KnowledgeUrlRefused as exc:
        await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {exc}")
        return
    job_id = f"{lib_id}:{uuid.uuid4().hex}"
    try:
        kb_store = await asyncio.to_thread(get_knowledge_store)
        if kind == "refresh":
            max_pages = await asyncio.to_thread(kb_store.crawl_page_limit, lib_id)
        prepared = await _prepare_ingest_site(lib_id, url, max_pages=max_pages, job_id=job_id,
                                              allow_unlimited=kind == "refresh" and max_pages == 0)
    except (AcquisitionError, KnowledgeStorageFull) as exc:
        await _send_model_reply(msg, store, manager, thread_id, f"⚠️ The {verb} was refused: {exc}")
        return
    try:
        await call(prepared[0].update, lambda row: row.update(kind=kind))

        def _ensure_library() -> None:
            # The library exists once its crawl was admitted (KB-S09).
            if kb_store.get_library(lib_id) is None:
                kb_store.create_library(lib_id, name or lib_id, seed_url=url)
            elif kind != "refresh":
                kb_store.update_library(lib_id, seed_url=url)
            if kind == "site" and max_pages is not None:
                kb_store.set_crawl_page_limit(lib_id, prepared[3])

        await asyncio.to_thread(_ensure_library)
    except Exception as exc:
        await call(prepared[0].finish, "interrupted")
        await _send_model_reply(msg, store, manager, thread_id, f"⚠️ The {verb} could not start: {exc}")
        return

    async def _run() -> None:
        try:
            async for _update in ingest_site(lib_id, url, max_pages=max_pages, job_id=job_id,
                                             _prepared=prepared):
                pass
        except Exception as exc:
            logger.warning("[AgentHandler] /kb %s of %s failed: %s", verb, lib_id, exc)
        await _send_model_reply(msg, store, manager, thread_id,
                                _kb_outcome_text(lib_id, await _kb_crawl_outcome(job_id), verb))

    from kazma_core.web_acquire.crawl_jobs import run_in_background

    # The task holds the crawl's claim, even when it is cancelled before it runs.
    run_in_background(prepared[0], _run(), name=f"kb-{verb}:{job_id}")
    await _send_model_reply(
        msg, store, manager, thread_id,
        f"🚀 Started the {verb} of `{url}` into library `{lib_id}` (background).\n"
        f"Progress: `/kb status {lib_id}`",
    )


async def _try_kb_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """Handle ``/kb`` Knowledge Library commands across all chat platforms.

    Subcommands::

        /kb                            — show help + library list
        /kb list                       — list libraries (id, chunks, seed)
        /kb add <id> <url>             — ingest ONE page (admin)
        /kb crawl <id> <url> [N]       — ingest a doc tree, background (admin)
        /kb refresh <id>               — re-crawl from the seed URL, background (admin)
        /kb search <id> <query>        — direct search
        /kb status <id>                — the latest crawl of a library, from its journal
        /kb delete <id>                — delete a library and everything derived from it (admin)

    Returns ``True`` if handled (so the caller skips the graph), else ``False``.
    """
    text = (msg.text or "").strip()
    claimed = await _command_claimed(msg, store, manager, thread_id, "knowledge",
                                     mine=text.lower().startswith("/kb"))
    if claimed is not None:
        return claimed

    parts = text.split(None, 1)
    body = parts[1].strip() if len(parts) > 1 else ""
    tokens = body.split()
    sub = tokens[0].lower() if tokens else ""

    async def _reply(text: str) -> None:
        await _send_model_reply(msg, store, manager, thread_id, text)

    try:
        from kazma_core.stores.knowledge import get_knowledge_store
        from kazma_core.stores.knowledge_index import get_knowledge_index
        from kazma_core.stores.knowledge_lifecycle import kb_refusal

        refusal = await asyncio.to_thread(kb_refusal)
        if refusal:
            await _reply(f"⚠️ {refusal}")
            return True
        kb_store = await asyncio.to_thread(get_knowledge_store)
        kb_index = await asyncio.to_thread(get_knowledge_index)
    except Exception as exc:
        logger.warning("[AgentHandler] Knowledge subsystem unavailable: %s", exc)
        await _reply("⚠️ Knowledge Library subsystem is unavailable in this deployment.")
        return True

    # ── Help / list ─────────────────────────────────────────────────
    if sub in ("", "help", "list"):
        libs = await asyncio.to_thread(kb_store.list_libraries)
        if not libs:
            await _reply(
                "📚 **Knowledge Library**\n\n"
                "No libraries yet. Ingest one:\n"
                "`/kb add <id> <url>` — single page\n"
                "`/kb crawl <id> <url>` — whole doc tree\n\n"
                "Example: `/kb crawl whatsapp_api "
                "https://developers.facebook.com/docs/whatsapp/cloud-api`",
            )
            return True
        lines = ["📚 **Knowledge Libraries**", ""]
        for lib in libs:
            lines.append(
                f"• `{lib['id']}` — {lib['name']} "
                f"({count_noun(lib['chunk_count'], 'chunk')})"
            )
            if lib.get("seed_url"):
                lines.append(f"   seed: {lib['seed_url']}")
        lines.append("")
        lines.append(
            "`/kb search <id> <query>` to consult one, or just ask me — "
            "I'll use the `knowledge_search` tool automatically."
        )
        await _reply("\n".join(lines))
        return True

    # ── /kb add <id> <url>  (single page) ───────────────────────────
    if sub in ("add", "ingest"):
        if len(tokens) < 3:
            await _reply("⚠️ Usage: `/kb add <library_id> <url>`")
            return True
        lib_id = kb_store.library_id_for(tokens[1])  # its space's (S1-13)
        url = tokens[2]
        await _reply(f"⏳ Ingesting page `{url}` into library `{lib_id}`…")
        try:
            from kazma_core.stores.knowledge_ingest import ingest_url

            # The library is created once the page was fetched (KB-S09).
            result = await ingest_url(lib_id, url, name=lib_id)
        except Exception as exc:
            logger.warning("[AgentHandler] /kb add failed: %s", exc)
            await _reply(f"⚠️ Ingest failed: {exc}")
            return True
        if result.pages_failed or not result.pages_fetched:
            reason = "; ".join(result.errors[:2]) or "the page could not be fetched"
            await _reply(f"⚠️ Nothing was ingested into `{lib_id}`: {reason}")
            return True
        if result.chunks_new:
            await _reply(f"✅ Ingested 1 page into `{lib_id}`: "
                         f"{count_noun(result.chunks_new, 'new chunk')}.")
        else:
            await _reply(f"✅ The page in `{lib_id}` is unchanged; nothing new was stored.")
        return True

    # ── /kb crawl <id> <url> [N]  (whole tree, background) ──────────
    if sub == "crawl":
        if len(tokens) < 3:
            await _reply("⚠️ Usage: `/kb crawl <library_id> <url> [max_pages]`")
            return True
        lib_id = kb_store.library_id_for(tokens[1])  # its space's (S1-13)
        max_pages = None
        if len(tokens) >= 4:
            try:
                max_pages = max(1, int(tokens[3]))
            except ValueError:
                await _reply("⚠️ `max_pages` must be a whole number.")
                return True
        await _kb_run_crawl(msg, store, manager, thread_id, lib_id, tokens[2],
                            max_pages=max_pages, kind="site", name=lib_id)
        return True

    # ── /kb refresh <id>  (re-crawl from seed_url, background) ──────
    if sub == "refresh":
        if len(tokens) < 2:
            await _reply("⚠️ Usage: `/kb refresh <library_id>`")
            return True
        lib_id = kb_store.library_id_for(tokens[1])  # its space's (S1-13)
        lib = await asyncio.to_thread(kb_store.get_library, lib_id)
        if not lib:
            await _reply(f"⚠️ Library `{lib_id}` not found.")
            return True
        seed = lib.get("seed_url") or ""
        if not seed:
            await _reply(f"⚠️ Library `{lib_id}` has no seed_url to refresh from.")
            return True
        await _kb_run_crawl(msg, store, manager, thread_id, lib_id, seed,
                            max_pages=None, kind="refresh")
        return True

    # ── /kb status <id> ─────────────────────────────────────────────
    if sub == "status":
        if len(tokens) < 2:
            await _reply("⚠️ Usage: `/kb status <library_id>`")
            return True
        lib_id = kb_store.library_id_for(tokens[1])  # its space's (S1-13)
        from kazma_core.web_acquire.result import AcquisitionError

        try:
            job = await _kb_status_job(lib_id)
        except AcquisitionError as exc:
            await _reply(f'⚠️ {exc}')
            return True
        if job is None:
            lib = await asyncio.to_thread(kb_store.get_library, lib_id)
            if lib is None:
                await _reply(f"⚠️ No library `{lib_id}` and no active job.")
            else:
                await _reply(f"📊 `{lib_id}`: {count_noun(lib['chunk_count'], 'chunk')} "
                             f"(no active crawl).")
            return True
        status = (job.get("acquisition") or {}).get("status") or job.get("phase", "?")
        await _reply(
            f"📊 `{lib_id}` — {status}\n"
            f"{job.get('message', '')}\n"
            f"discovered={job.get('discovered', 0)} "
            f"fetched={job.get('fetched', 0)} "
            f"ingested={job.get('ingested', 0)} "
            f"failed={job.get('failed', 0)}\n"
            + (f"current: {job.get('current_url', '')}" if job.get("current_url") else "")
            + _kb_acquisition_status(job),
        )
        return True

    # ── /kb search <id> <query> ─────────────────────────────────────
    if sub == "search":
        if len(tokens) < 3:
            await _reply("⚠️ Usage: `/kb search <library_id> <query>`")
            return True
        lib_id = kb_store.library_id_for(tokens[1])  # its space's (S1-13)
        query = " ".join(tokens[2:])[:2000]
        if not await asyncio.to_thread(kb_store.get_library, lib_id):
            await _reply(f"⚠️ Library `{lib_id}` not found.")
            return True
        try:
            hits = await kb_index.search(query, lib_id, top_k=3)
        except Exception as exc:
            await _reply(f"⚠️ Search failed: {exc}")
            return True
        partial = _kb_partial_note(hits)
        if not hits:
            await _reply(f"🔍 No hits in `{lib_id}` for: {query}" + partial)
            return True
        lines = [f"🔍 `{lib_id}` — {len(hits)} hit(s) for `{query}`" + partial, ""]
        for i, h in enumerate(hits, start=1):
            lines.append(
                f"[{i}] score={h.score:.4f} — {h.source_url}"
                + (f" ({h.section_header})" if h.section_header else "")
            )
            lines.append("```")
            lines.append(h.content[:800] + ("…" if len(h.content) > 800 else ""))
            lines.append("```")
            lines.append("")
        await _reply("\n".join(lines))
        return True

    # ── /kb delete <id> ─────────────────────────────────────────────
    if sub == "delete":
        if len(tokens) < 2:
            await _reply("⚠️ Usage: `/kb delete <library_id>`")
            return True
        lib_id = kb_store.library_id_for(tokens[1])  # its space's (S1-13)
        if not await asyncio.to_thread(kb_store.get_library, lib_id):
            await _reply(f"⚠️ Library `{lib_id}` not found.")
            return True
        from kazma_core.stores.knowledge_lifecycle import (
            KnowledgeDocumentsUnavailable,
            KnowledgeLibraryBusy,
            delete_library,
        )

        try:
            # Every chunk, vector and fetched page; its documents told: off the loop.
            outcome = await asyncio.to_thread(delete_library, lib_id)
        except (KnowledgeLibraryBusy, KnowledgeDocumentsUnavailable) as exc:
            await _reply(f"⚠️ `{lib_id}` was not deleted: {exc}")
            return True
        except Exception as exc:
            await _reply(f"⚠️ Delete failed: {exc}")
            return True
        if not outcome["deleted"]:
            await _reply(f"⚠️ Library `{lib_id}` not found.")
            return True
        await _reply(_kb_deleted_text(lib_id, outcome))
        return True

    # Unknown subcommand.
    await _reply(f"⚠️ Unknown `/kb` subcommand `{sub}`. Send `/kb` for help.")
    return True


def _chat_document_scope(svc: Any, msg: IncomingMessage) -> Any:
    """The scope of ``/documents`` in this chat (``documents.principal``):
    the asker, in the tenant this chat's own turns run in.

    A chat turn's tenant is the gateway's memory-tenant rule
    (``memory.config.resolve_tenant_id``, the one ``store.py`` puts in the
    turn's state and the agent's document tools read). With a retired memory
    mode stored (``per_platform``, ``per_user``) that is ``telegram`` or the
    sender, not ``default``: the command reads the same documents as the
    agent in the same chat, where chat put them, until Spaces is enforced or
    the owner presses "Use one memory" (Spaces S1-09's rule; the rule itself
    is memory's). A rule that cannot be read (the settings store away) means
    the owner's space, as before Spaces, with a WARNING. Enforced, the bound
    scope decides, and with none bound the command refuses. Blocking.
    """
    from kazma_core.db.pg_helpers import store_errors
    from kazma_core.documents.principal import surface_scope
    from kazma_core.spaces.scope import OWNER_SPACE_ID, spaces_enforced

    if spaces_enforced():
        return surface_scope(svc)
    from kazma_core.memory.config import resolve_tenant_id
    from kazma_core.tenant_context import tenant_scope

    try:
        tenant = resolve_tenant_id(msg.platform, msg.sender_id or "")
    except store_errors() as exc:
        logger.warning("[AgentHandler] /documents: the chat's tenant could not be read (%s); "
                       "reading the owner's space", type(exc).__name__)
        tenant = OWNER_SPACE_ID
    with tenant_scope(tenant):
        return surface_scope(svc)


async def _try_documents_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """Handle ``/documents`` commands across all chat platforms.

    Surfaces the shared ``DocumentIngestionService`` (the single durable
    document platform). Reads are opaque-ID based; no bytes are parsed on the
    platform adapter and platform isolation (§2) is preserved — no chat/user
    IDs enter graph state.

    Subcommands::

        /documents                     — help + recent documents
        /documents list                — list documents (id, title, state)
        /documents status <id>         — durable job state for a document/job id
        /documents read <id>           — paged fenced content of a ready document
        /documents search <lib> <q>    — search an indexed library
        /documents health              — capability + worker readiness

    Returns ``True`` if handled (so the caller skips the graph), else ``False``.
    """
    text = (msg.text or "").strip()
    low = text.lower()
    claimed = await _command_claimed(msg, store, manager, thread_id, "documents", mine=(
        low == "/documents" or low.startswith("/documents ") or low == "/docs" or low.startswith("/docs ")))
    if claimed is not None:
        return claimed

    parts = text.split(None, 1)
    body = parts[1].strip() if len(parts) > 1 else ""
    tokens = body.split()
    sub = tokens[0].lower() if tokens else ""

    try:
        from kazma_core.documents.ingestion import get_ingestion_service

        # The first call builds the service: stores opened (audit 2026-10-26 AUD-111).
        svc = await asyncio.to_thread(get_ingestion_service)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[AgentHandler] Document platform unavailable: %s", exc)
        await _send_model_reply(
            msg, store, manager, thread_id,
            "⚠️ Document platform is unavailable in this deployment.",
        )
        return True

    # Chat acts as the asker, in the asker's space, like the Web page and the
    # agent (Spaces S1-12, ``documents.principal``), in the tenant this chat's
    # own turns run in. The older multi-user mode, which does not enforce
    # Spaces, refuses (D1).
    from kazma_core.documents.principal import DocumentsRefused

    try:
        acting = await asyncio.to_thread(_chat_document_scope, svc, msg)
    except DocumentsRefused as exc:
        await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {exc}")
        return True
    tenant, actor = acting.tenant_id, acting.actor_id

    if sub in ("", "help"):
        docs = await asyncio.to_thread(svc.list_documents, tenant_id=tenant, actor_id=actor)
        lines = [
            "📄 **Kazma Documents**",
            "",
            "`/documents list` — list documents",
            "`/documents status <id>` — job state for a document/job",
            "`/documents read <id>` — read a ready document",
            "`/documents convert <id> <format>` — convert to pdf/html/docx/markdown",
            "`/documents pdf-info <id>` — structural report for a PDF",
            "`/documents redact <id> <term[,term...]>` — redact a PDF (new artifact)",
            "`/documents search <library> <query>` — search an indexed library",
            "`/documents health` — capability readiness",
            "",
            "Upload from the Web UI **Documents** page; every platform sees the "
            "same opaque `document_id`.",
        ]
        if docs:
            lines.append("")
            lines.append("**Recent:**")
            for d in docs[:8]:
                lines.append(f"• `{d['document_id'][:8]}` — {d['title']} ({d.get('state') or 'unknown'})")
        await _send_model_reply(msg, store, manager, thread_id, "\n".join(lines))
        return True

    if sub == "list":
        docs = await asyncio.to_thread(svc.list_documents, tenant_id=tenant, actor_id=actor)
        if not docs:
            await _send_model_reply(msg, store, manager, thread_id, "No documents yet.")
            return True
        lines = ["📄 **Documents**", ""]
        for d in docs:
            lines.append(f"• `{d['document_id']}` — {d['title']} ({d.get('state') or 'unknown'})")
        await _send_model_reply(msg, store, manager, thread_id, "\n".join(lines))
        return True

    if sub == "status":
        ident = tokens[1] if len(tokens) > 1 else ""
        if not ident:
            await _send_model_reply(msg, store, manager, thread_id, "Usage: `/documents status <id>`")
            return True
        try:
            status = await asyncio.to_thread(svc.job_status, tenant_id=tenant, job_id=ident, actor_id=actor)
            if status is None:
                from kazma_core.documents.repository import DocumentAccessError

                try:
                    jobs = await asyncio.to_thread(
                        svc.jobs_for_document, tenant_id=tenant, document_id=ident, actor_id=actor
                    )
                except DocumentAccessError:
                    jobs = []  # unreadable reads like unknown: no existence hint
                status = jobs[0] if jobs else None
            if status is None:
                await _send_model_reply(msg, store, manager, thread_id, "⚠️ Not found.")
                return True
            reply = (
                f"📄 Job `{status['job_id'][:8]}`\n"
                f"state: **{status['state']}** (stage: {status['stage']})\n"
                f"attempt: {status['attempt']}/{status['max_attempts']}"
            )
            if status.get("error_code"):
                reply += f"\nerror: {status['error_code']}"
            await _send_model_reply(msg, store, manager, thread_id, reply)
        except Exception as exc:  # noqa: BLE001
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {type(exc).__name__}")
        return True

    if sub == "read":
        ident = tokens[1] if len(tokens) > 1 else ""
        if not ident:
            await _send_model_reply(msg, store, manager, thread_id, "Usage: `/documents read <id>`")
            return True
        try:
            data = await asyncio.to_thread(
                svc.get_content, tenant_id=tenant, actor_id=actor, document_id=ident, max_chars=3000
            )
            await _send_model_reply(msg, store, manager, thread_id, data["text"] or "(empty)")
        except Exception as exc:  # noqa: BLE001
            from kazma_core.documents.ingestion import DocumentIngestionError

            reason = exc.safe_message if isinstance(exc, DocumentIngestionError) else type(exc).__name__
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {reason}")
        return True

    if sub in ("convert", "pdf-info", "pdfinfo", "redact"):
        workspace = "default"
        try:
            from kazma_core.stores import get_workspace_store

            active = get_workspace_store().get_active_workspace()
            if active and active.get("id"):
                workspace = str(active["id"]).strip() or "default"
        except Exception:  # pragma: no cover - defensive
            pass
        from kazma_core.documents.ingestion import DocumentIngestionError

        ident = tokens[1] if len(tokens) > 1 else ""
        try:
            if sub == "convert":
                fmt = tokens[2] if len(tokens) > 2 else ""
                if not ident or not fmt:
                    await _send_model_reply(
                        msg, store, manager, thread_id,
                        "Usage: `/documents convert <id> <format>`",
                    )
                    return True
                data = await svc.convert_document(
                    tenant_id=tenant, actor_id=actor, workspace_id=workspace,
                    document_id=ident, target_format=fmt,
                )
                out = data.get("manifest", {}).get("output", {})
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    (
                        f"📄 Converted → `{data.get('artifact_id')}`\n"
                        f"format: {out.get('extension')} ({count_noun(out.get('size') or 0, 'byte')})\n"
                        "Download from the Web UI Documents page."
                    ),
                )
            elif sub in ("pdf-info", "pdfinfo"):
                if not ident:
                    await _send_model_reply(
                        msg, store, manager, thread_id, "Usage: `/documents pdf-info <id>`"
                    )
                    return True
                data = await svc.pdf_info_document(
                    tenant_id=tenant, actor_id=actor, workspace_id=workspace,
                    document_id=ident,
                )
                report = data.get("report", {})
                pages = report.get("page_count") or report.get("pages")
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    f"📄 PDF info for `{ident[:8]}`\npages: {pages}\nencrypted: {report.get('encrypted')}",
                )
            else:  # redact
                if len(tokens) < 3:
                    await _send_model_reply(
                        msg, store, manager, thread_id,
                        "Usage: `/documents redact <id> <term[,term...]>`",
                    )
                    return True
                raw_terms = body.split(None, 2)[2]
                terms = [t.strip() for t in raw_terms.split(",") if t.strip()]
                data = await svc.redact_document(
                    tenant_id=tenant, actor_id=actor, workspace_id=workspace,
                    document_id=ident, terms=terms,
                )
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    (
                        f"📄 Redacted → `{data.get('artifact_id')}`\n"
                        "A new immutable artifact was created; the original is unchanged. "
                        "Mixed image/vector PDFs fail closed."
                    ),
                )
        except DocumentIngestionError as exc:
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {exc.safe_message}")
        except Exception as exc:  # noqa: BLE001
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {type(exc).__name__}")
        return True

    if sub == "search":
        if len(tokens) < 3:
            await _send_model_reply(msg, store, manager, thread_id, "Usage: `/documents search <library> <query>`")
            return True
        library = tokens[1]
        query = body.split(None, 2)[2]
        try:
            data = await svc.search_library(
                tenant_id=tenant, library_id=library, query=query, top_k=5,
                actor_id=actor,
            )
            context = data.get("prompt_context") or ""
            await _send_model_reply(
                msg, store, manager, thread_id, (context or "No matching chunks found.") + _kb_partial_note(data)
            )
        except Exception as exc:  # noqa: BLE001
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {type(exc).__name__}")
        return True

    if sub == "health":
        try:
            health = await asyncio.to_thread(svc.health)
            worker = health.get("worker", {})
            parsers = health.get("parsers", [])
            ready = sum(1 for p in parsers if p.get("readiness") == "ready")
            ocr = health.get("ocr", {}).get("readiness", "unavailable")
            await _send_model_reply(
                msg, store, manager, thread_id,
                (
                    "📄 **Document platform health**\n"
                    f"worker: {'running' if worker.get('running') else 'stopped'}\n"
                    f"parsers ready: {ready}/{len(parsers)}\n"
                    f"OCR: {ocr}"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            await _send_model_reply(msg, store, manager, thread_id, f"⚠️ {type(exc).__name__}")
        return True

    await _send_model_reply(
        msg, store, manager, thread_id,
        f"⚠️ Unknown `/documents` subcommand `{sub}`. Send `/documents` for help.",
    )
    return True


async def _try_research_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """Handle ``/research deep <topic>`` (and ``/research <topic>`` as deep)."""
    text = (msg.text or "").strip()
    low = text.lower()
    claimed = await _command_claimed(msg, store, manager, thread_id, "research",
                                     mine=low.startswith("/research"))
    if claimed is not None:
        return claimed
    parts = text.split(maxsplit=2)
    if len(parts) == 1:
        await _send_model_reply(
            msg, store, manager, thread_id,
            "🔬 *Deep research*\n\n"
            "`/research deep <topic>` — multi-query search, full-page acquire, "
            "digest, LLM synthesis, report under `research/reports/`.\n\n"
            "Also available as tool: `run_research_pipeline`.",
        )
        return True
    # /research deep TOPIC  or  /research TOPIC
    if parts[1].lower() in ("deep", "full", "paper", "comprehensive"):
        topic = parts[2] if len(parts) > 2 else ""
        depth = "deep"
    else:
        topic = text[len("/research") :].strip()
        depth = "deep"
    if not topic:
        await _send_model_reply(
            msg, store, manager, thread_id,
            "⚠️ Usage: `/research deep <topic>`",
        )
        return True
    await _send_model_reply(
        msg, store, manager, thread_id,
        f"🔬 Starting deep research on: *{topic}*\n"
        "This may take several minutes — progress updates follow…",
    )
    try:
        import asyncio
        import time as _time

        from kazma_core.tools.research_session import (
            get_session,
            start_deep_research,
        )

        sess = await start_deep_research(
            topic, depth=depth, max_sources=8, export_docx=True
        )
        # Poll session until terminal; emit stage changes (R4 progress UX)
        last_msg = ""
        deadline = _time.monotonic() + 900.0  # 15 min hard cap
        while _time.monotonic() < deadline:
            cur = get_session(sess.id)
            if cur is None:
                break
            stage_line = f"[{cur.stage}] {cur.message}".strip()
            if stage_line and stage_line != last_msg and cur.status == "running":
                last_msg = stage_line
                try:
                    await _send_model_reply(
                        msg, store, manager, thread_id,
                        f"… {stage_line}",
                    )
                except Exception:
                    pass
            if cur.status in ("done", "error", "cancelled"):
                break
            await asyncio.sleep(4.0)

        final = get_session(sess.id)
        if final is None:
            await _send_model_reply(
                msg, store, manager, thread_id,
                "⚠️ Research session disappeared.",
            )
            return True
        if final.status == "error":
            await _send_model_reply(
                msg, store, manager, thread_id,
                f"⚠️ Research failed: {final.error or final.message or 'unknown'}",
            )
            return True
        result = final.summary or final.message or "Research complete."
        rubric = ""
        if final.rubric_score is not None:
            grade = "pass" if final.rubric_ok else "needs work"
            rubric = f"\n**Rubric:** {final.rubric_score}/100 ({grade})"
        header = (
            f"# Deep research complete\n\n"
            f"**Session:** `{final.id}`\n"
            f"**Topic:** {final.topic}\n"
            f"**Sources:** {final.sources}\n"
            + (f"**Report:** `{final.report_path}`\n" if final.report_path else "")
            + rubric
            + "\n\n"
        )
        body = result if result.startswith("#") else header + result
        if len(body) > 3500:
            body = body[:3400] + "\n\n… (truncated — open the report / Research panel)"
        await _send_model_reply(msg, store, manager, thread_id, body)
    except Exception as exc:
        logger.warning("[AgentHandler] /research failed: %s", exc)
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"⚠️ Research pipeline failed: {exc}",
        )
    return True


async def _try_model_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """``/model``: this chat's model (providers stage 3).

        /model, /models          → this chat's model, then the providers
                                   (Telegram: buttons; elsewhere every model,
                                   numbered)
        /model <n | provider:model | model>
                                 → this chat runs with it from its next turn
        /model reset             → this chat follows the default again
        /model default <model>   → the install's default (admin)
        /_models_provider <p>    → a provider's model buttons (Telegram)
        /_models_select <ref>    → a button's pick: this chat's model

    A pick used to switch the model for the whole install (admin-only), and
    Discord and Slack listed five models per provider. Returns True if
    handled.
    """
    text = (msg.text or "").strip()
    if not text.startswith("/"):
        return False
    parts = text.split(None, 2)
    cmd = parts[0].lower().split("@", 1)[0]
    if cmd not in ("/models", "/model", "/_models_provider", "/_models_select"):
        return False

    ctx = await store.get(thread_id)
    if not ctx:
        ctx = msg.context_metadata
    from kazma_core.chat_model_choice import chat_model_for, clear_chat_model, set_chat_model
    from kazma_core.db.pg_helpers import store_errors

    groups, default = await asyncio.to_thread(_model_menu)
    refs = [ref for g in groups for ref in g["refs"]]
    from kazma_core.model_refs import ref_key

    unserved = {ref_key(ref) for g in groups for ref in g.get("unserved") or ()}
    from kazma_core.models.options import not_served_mark

    # The catalog's words in English, as the rest of this reply is until the
    # /model reply is in the catalog (an Arabic install got one Arabic
    # phrase inside English lines).
    not_served = f" ({not_served_mark('en')})" if unserved else ""
    from kazma_core.models.options import failing_mark

    failing = {ref_key(ref): failing_mark(why, "en") for g in groups for ref, why in (g.get("failing") or {}).items()}

    def _model_marks(ref: str) -> str:
        """The marks a listed reference carries, English as this reply."""
        key = ref_key(ref)
        return (not_served if key in unserved else "") + (f" ({failing[key]})" if key in failing else "")

    async def reply(body: str) -> None:
        await _send_model_reply(msg, store, manager, thread_id, body)

    async def choose(ref: str) -> None:
        try:
            await asyncio.to_thread(set_chat_model, thread_id, ref)
        except store_errors() as exc:  # said to the person who asked
            logger.warning("[agent-handler] /model could not keep this chat's model: %s", type(exc).__name__)
            await reply("⚠️ The model could not be saved for this chat; it is unchanged.")
            return
        await reply(f"✅ This chat now uses `{ref}`. Other chats keep theirs.")

    def resolve(arg: str) -> tuple[str, list[str]]:
        """``(ref, candidates)``: a number from the list, a reference, or a
        model name one provider offers."""
        a = arg.strip()
        if a.isdigit() and 1 <= int(a) <= len(refs):
            return refs[int(a) - 1], []
        if a in refs:
            return a, []
        by_name = [r for g in groups for r, m in zip(g["refs"], g["models"]) if m == a]
        if len(by_name) == 1:
            return by_name[0], []
        return "", by_name

    # ── A button's pick ───────────────────────────────────────────
    if cmd == "/_models_select":
        arg = parts[1].strip() if len(parts) > 1 else ""
        ref, _candidates = resolve(arg)
        if not ref:
            await reply(f"⚠️ `{arg}` is not offered any more. Send /model for the list.")
        else:
            await choose(ref)
        return True

    if cmd == "/_models_provider":
        provider_name = text.split(None, 1)[1].strip() if len(text.split(None, 1)) > 1 else ""
        group = next((g for g in groups if g["name"] == provider_name), None)
        if group is None:
            await reply(f"No models found for provider '{provider_name}'.")
            return True
        if msg.platform == "telegram":
            try:
                from kazma_gateway.adapters.telegram import TelegramAdapter

                keyboard = TelegramAdapter.build_model_keyboard(
                    provider_name, group["models"],
                    marked={m: _model_marks(r).strip() for r, m in zip(group["refs"], group["models"]) if _model_marks(r)})
                reply_ctx = dict(ctx)
                reply_ctx["reply_markup"] = keyboard
                await manager.send(OutboundMessage(
                    target_id=_build_target_id(msg.platform, ctx),
                    text=f"Pick a model from {group['display_name']} for this chat:",
                    context_metadata=reply_ctx,
                ))
                return True
            except Exception as exc:
                logger.debug("Interactive model selection failed: %s", exc)
        await reply("\n".join([f"Models for {group['display_name']}:",
                                *[f"  {r}{_model_marks(r)}" for r in group["refs"]]]))
        return True

    # ── /model ... ────────────────────────────────────────────────
    sub = parts[1].strip().lower() if len(parts) > 1 else ""
    if sub == "reset":
        try:
            await asyncio.to_thread(clear_chat_model, thread_id)
        except store_errors() as exc:  # said
            logger.warning("[agent-handler] /model reset failed: %s", type(exc).__name__)
            await reply("⚠️ This chat's model could not be reset; it is unchanged.")
            return True
        await reply("✅ This chat follows the default model again.")
        return True
    if sub == "default":
        # The install's default: every chat with no model of its own, the
        # web's new chats included -- admin-grade (audit H-8).
        from kazma_gateway.agent_handler.graph import _sender_is_gateway_admin

        if not await asyncio.to_thread(_sender_is_gateway_admin, msg):  # a settings read (AUD-111)
            await reply("⛔ Changing the default model is admin-only. `/model <model>` sets this chat's.")
            return True
        arg = text.split(None, 2)[2].strip() if len(text.split(None, 2)) > 2 else ""
        ref, candidates = resolve(arg)
        if not ref:
            await reply(_unresolved(arg, candidates))
            return True
        from kazma_gateway.slash_commands import switch_model_from_chat

        try:
            answer = await asyncio.to_thread(switch_model_from_chat, ref)
        except Exception as exc:
            answer = f"⚠️ Failed to switch the default model: {exc}"
        await reply(answer)
        return True
    if sub:
        arg = text.split(None, 1)[1].strip()
        ref, candidates = resolve(arg)
        if not ref:
            await reply(_unresolved(arg, candidates))
            return True
        await choose(ref)
        return True

    # The list.
    if not groups:
        await reply("No providers with models configured. Use the Web UI Settings to add providers.")
        return True
    own = await asyncio.to_thread(chat_model_for, thread_id)
    head = _model_menu_head(own, default, groups)
    if msg.platform == "telegram":
        try:
            from kazma_gateway.adapters.telegram import TelegramAdapter

            keyboard = TelegramAdapter.build_provider_keyboard(groups)
            reply_ctx = dict(ctx)
            reply_ctx["reply_markup"] = keyboard
            lines = "\n".join(f"  • {g['display_name']} ({count_noun(len(g['models']), 'model')})" for g in groups)
            await manager.send(OutboundMessage(
                target_id=_build_target_id(msg.platform, ctx),
                text=f"{head}\n\nPick a provider:\n\n{lines}",
                context_metadata=reply_ctx,
            ))
            return True
        except Exception as exc:
            logger.debug("Interactive provider selection failed: %s", exc, exc_info=True)
    lines = [head, ""]
    n = 0
    for g in groups:
        lines.append(f"{g['display_name']}:")
        for ref in g["refs"]:
            n += 1
            mark = " (this chat)" if ref_key(ref) == ref_key(own or default) else ""
            lines.append(f"  {n}. {ref}{mark}{not_served if ref_key(ref) in unserved else ''}")
    lines.append("\n`/model <number>` sets this chat's model; `/model reset` follows the default.")
    await reply("\n".join(lines))
    return True


def _model_menu_head(own: str, default: str, groups: list[dict[str, Any]]) -> str:
    """The /model menu's first line: the model this chat uses, marked when
    its provider's location does not serve it, or when no working provider
    offers it (a removed provider, a row with no key: People says calls on
    it fail; so does this line). English, as the rest of the reply."""
    from kazma_core.model_refs import ref_key
    from kazma_core.models.options import not_offered_mark, not_served_mark

    head = f"This chat uses `{own}`." if own else f"This chat uses the default, `{default}`."
    shown = own or default
    listed = {ref_key(r) for g in groups for r in g["refs"]} | {m for g in groups for m in g["models"]}
    unserved = {ref_key(r) for g in groups for r in g.get("unserved") or ()}
    if shown and ref_key(shown) not in listed and shown not in listed:
        return f"{head[:-1]} ({not_offered_mark('en')})."
    if ref_key(shown) in unserved:
        return f"{head[:-1]} ({not_served_mark('en')})."
    return head


def _unresolved(arg: str, candidates: list[str]) -> str:
    """Why a /model argument named no single model."""
    if candidates:
        return "`{}` is offered by more than one provider. Name one: {}".format(
            arg, ", ".join(f"`{c}`" for c in candidates))
    return f"⚠️ `{arg}` is not offered. Send /model for the list."


def _normalize_slash_text(text: str) -> str:
    """Strip Telegram ``/cmd@BotName`` suffix so intercepts match cleanly."""
    raw = (text or "").strip()
    if not raw.startswith("/"):
        return raw
    parts = raw.split(None, 1)
    cmd = parts[0]
    if "@" in cmd:
        cmd = cmd.split("@", 1)[0]
    if len(parts) == 1:
        return cmd
    return f"{cmd} {parts[1]}"


async def _try_skill_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """Handle ``/skill`` Agent Skills commands (agentskills.io / SKILL.md).

    Subcommands::

        /skill                     — help
        /skill list                — list installed Agent Skills
        /skill install <source>    — install from GitHub owner/repo or URL
        /skill activate <name>     — load full skill instructions into this chat
        /skill uninstall <name>    — remove a user-level skill
        /skill info <name>         — show skill metadata + location

    Returns ``True`` if handled (skip graph), else ``False``.
    """
    text = _normalize_slash_text(msg.text or "")
    low = text.lower()
    claimed = await _command_claimed(msg, store, manager, thread_id, "development",
                                     mine=low == "/skill" or low.startswith("/skill "))
    if claimed is not None:
        return claimed

    parts = text.split(None, 2)
    # parts: ["/skill"] | ["/skill", sub] | ["/skill", sub, rest]
    sub = parts[1].lower() if len(parts) > 1 else ""
    rest = parts[2].strip() if len(parts) > 2 else ""

    try:
        if sub in ("", "help"):
            await _send_model_reply(
                msg, store, manager, thread_id,
                "📦 **Agent Skills** (https://agentskills.io/)\n\n"
                "• `/skill list` — installed skills\n"
                "• `/skill install <owner/repo>` — install from GitHub\n"
                "    e.g. `/skill install shadcn/improve`\n"
                "• `/skill activate <name>` — arm skill for this chat\n"
                "    e.g. `/skill activate improve`\n"
                "• `/skill deactivate` — clear active skill\n"
                "• `/skill info <name>` — skill details\n"
                "• `/skill uninstall <name>` — remove a skill\n\n"
                "No Node/npm required — Kazma downloads SKILL.md bundles directly.\n"
                "Or ask in chat: *install skill shadcn/improve*.",
            )
            return True

        if sub == "list":
            from kazma_core.agent_skills.tools import list_agent_skills

            result = await list_agent_skills()
            await _send_model_reply(msg, store, manager, thread_id, result)
            return True

        if sub in ("install", "add"):
            if not rest:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⚠️ Usage: `/skill install <owner/repo>`\n"
                    "Example: `/skill install shadcn/improve`",
                )
                return True
            # Skill install pulls an arbitrary GitHub bundle whose body is
            # injected into every later system prompt — admin-only (audit H-8).
            from kazma_gateway.agent_handler.graph import _sender_is_gateway_admin

            if not await asyncio.to_thread(_sender_is_gateway_admin, msg):  # a settings read (AUD-111)
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⛔ Installing skills is admin-only. " + _admin_hint(),
                )
                return True
            from kazma_core.agent_skills.tools import install_agent_skill

            await _send_model_reply(
                msg, store, manager, thread_id,
                f"⏳ Installing skill from `{rest}`…",
            )
            result = await install_agent_skill(source=rest, scope="user")
            await _send_model_reply(msg, store, manager, thread_id, result)
            return True

        if sub in ("activate", "use", "load"):
            if not rest:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⚠️ Usage: `/skill activate <name>`\n"
                    "Example: `/skill activate improve`\n"
                    "See installed names with `/skill list`.",
                )
                return True
            name = rest.split()[0]
            from kazma_core.agent_skills.tools import activate_skill

            content = await activate_skill(name=name)
            if content.startswith("Error:"):
                await _send_model_reply(msg, store, manager, thread_id, content)
                return True

            # Remember for this thread so the next agent turn can prefer it.
            try:
                def _set_skill(c: dict[str, Any]) -> dict[str, Any]:
                    c["active_agent_skill"] = name
                    return c

                await store.update(thread_id, _set_skill)
            except Exception:
                logger.debug(
                    "[agent-handler] failed to persist active_agent_skill",
                    exc_info=True,
                )

            # Keep the chat reply short — full body is injected on next turn.
            await _send_model_reply(
                msg, store, manager, thread_id,
                f"✅ Skill **{name}** is now active for this chat.\n\n"
                f"Full instructions will load automatically on your next "
                f"message. Send your task (e.g. *audit the swarm engine* "
                f"or *run improve quick*).\n\n"
                f"• `/skill list` — see installed skills\n"
                f"• `/skill deactivate` — stop using this skill\n"
                f"• `/skill info {name}` — metadata",
            )
            return True

        if sub in ("deactivate", "off", "clear"):
            had = None
            try:
                def _clear_skill(c: dict[str, Any]) -> dict[str, Any]:
                    nonlocal had
                    had = c.pop("active_agent_skill", None)
                    return c

                await store.update(thread_id, _clear_skill)
            except Exception:
                had = None
            if had:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    f"✅ Deactivated skill **{had}** for this chat.",
                )
            else:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "No skill was active in this chat.",
                )
            return True

        if sub in ("uninstall", "remove", "rm"):
            if not rest:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⚠️ Usage: `/skill uninstall <name>`",
                )
                return True
            # Deletes the skill for every user and platform: admin-only, like
            # install (audit H-8). It was open to any chat member until
            # 2026-10-01.
            from kazma_gateway.agent_handler.graph import _sender_is_gateway_admin

            if not await asyncio.to_thread(_sender_is_gateway_admin, msg):  # a settings read (AUD-111)
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⛔ Uninstalling skills is admin-only. " + _admin_hint(),
                )
                return True
            from kazma_core.agent_skills.tools import uninstall_agent_skill

            result = await uninstall_agent_skill(name=rest.split()[0])
            await _send_model_reply(msg, store, manager, thread_id, result)
            return True

        if sub in ("info", "show"):
            if not rest:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⚠️ Usage: `/skill info <name>`",
                )
                return True
            from kazma_core.agent_skills.discovery import get_skill

            skill = await asyncio.to_thread(get_skill, rest.split()[0])  # a folder walk (audit 2026-10-26 AUD-111)
            if skill is None:
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    f"Skill `{rest}` not found. Try `/skill list`.",
                )
                return True
            lines = [
                f"**{skill.name}**",
                skill.description,
                f"Location: `{skill.location}`",
                f"Scope: {skill.scope}",
            ]
            if skill.author:
                lines.append(f"Author: {skill.author}")
            if skill.version:
                lines.append(f"Version: {skill.version}")
            if skill.source:
                lines.append(f"Source: {skill.source}")
            lines.append(
                f"\nActivate: `/skill activate {skill.name}`"
            )
            await _send_model_reply(
                msg, store, manager, thread_id, "\n".join(lines),
            )
            return True

        # Unknown subcommand — treat remainder as install source for convenience
        # e.g. /skill shadcn/improve
        source = text.split(None, 1)[1].strip() if len(parts) >= 2 else ""
        if source and ("/" in source or source.startswith("http")):
            # The same install as `/skill install`: admin-only (audit H-8).
            from kazma_gateway.agent_handler.graph import _sender_is_gateway_admin

            if not await asyncio.to_thread(_sender_is_gateway_admin, msg):  # a settings read (AUD-111)
                await _send_model_reply(
                    msg, store, manager, thread_id,
                    "⛔ Installing skills is admin-only. " + _admin_hint(),
                )
                return True
            from kazma_core.agent_skills.tools import install_agent_skill

            await _send_model_reply(
                msg, store, manager, thread_id,
                f"⏳ Installing skill from `{source}`…",
            )
            result = await install_agent_skill(source=source, scope="user")
            await _send_model_reply(msg, store, manager, thread_id, result)
            return True

        await _send_model_reply(
            msg, store, manager, thread_id,
            "Unknown `/skill` subcommand. Try `/skill help`.",
        )
        return True
    except Exception as exc:
        logger.exception("[agent-handler] /skill command failed")
        await _send_model_reply(
            msg, store, manager, thread_id,
            f"⚠️ Skill command failed: {exc}",
        )
        return True


async def _send_model_reply(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
    text: str,
) -> bool:
    """Send a model command reply through the gateway; whether it was
    delivered (``GatewayManager.send``).

    For Telegram, converts Markdown to HTML so command output (e.g. /help,
    /models) renders bold/code instead of showing literal markers.
    """
    ctx = await store.get(thread_id)
    if not ctx:
        ctx = msg.context_metadata
    if msg.platform == "telegram":
        from kazma_gateway.telegram_format import md_to_tg_html

        out_ctx = dict(ctx)
        out_ctx["parse_mode"] = "HTML"
        out_text: str = md_to_tg_html(text)
    else:
        out_ctx, out_text = ctx, text
    return bool(await manager.send(OutboundMessage(
        target_id=_build_target_id(msg.platform, ctx),
        text=out_text,
        context_metadata=out_ctx,
    )))


async def _build_slash_ctx(
    thread_id: str,
    msg: IncomingMessage,
    *,
    manager: Any = None,
    graph: Any = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The facts a slash command reports, each read from where it lives.

    A command gets what it shows: ``/status`` the gateway (``manager``),
    ``/cost`` the per-call ledger, ``/context`` the chat's saved conversation
    (``graph`` + ``config``), ``/memory`` the fact count, ``/config`` the
    active model. A fact that cannot be read is left out, and the command
    says so. Until 2026-10-01 ``/status`` and ``/cost`` reported constants
    (every chat app running, queue 0, $0.0000) and ``/context`` measured
    the ``/context`` message itself against a fixed 128,000.
    ``tests/test_gateway_slash_facts.py`` fails on a key a command reads that
    this function does not fill, or fills with a constant.
    """
    ctx: dict[str, Any] = {
        "thread_id": thread_id,
        "platform": msg.platform,
    }
    head = (msg.text or "").strip().lower().split(maxsplit=1)
    head_cmd = head[0].split("@", 1)[0] if head else ""

    try:
        if head_cmd == "/memory":
            # The facts held for this sender. It read a V1 agent memory
            # through an import that no longer resolved
            # (agent_runner.get_agent), so /memory answered "?" from the V1
            # removal until 2026-09-26.
            from kazma_core.memory.config import resolve_tenant_id
            from kazma_core.memory.v2_health import count_current_facts

            # Off the loop: the tenant mode is a memory-settings read.
            tenant = await asyncio.to_thread(
                resolve_tenant_id,
                msg.platform or "unknown",
                sender_id=str(msg.sender_id or ""),
                prefer_context=True,
            )
            ctx["memory_tenant"] = tenant  # /memory off|on writes the ledger under it
            count = await asyncio.to_thread(count_current_facts, tenant)
            if count is not None:
                ctx["memory_count"] = count

        elif head_cmd == "/cost":
            usage = await asyncio.to_thread(_chat_cost, thread_id)
            ctx["cost_tracking"] = usage is not None
            if usage:
                ctx["total_tokens"] = usage["tokens"]
                ctx["total_cost"] = usage["cost"]
                ctx["total_calls"] = usage["calls"]
                ctx["unpriced_calls"] = int(usage.get("unpriced") or 0)

        elif head_cmd == "/status":
            if manager is not None:
                stats = manager.stats
                ctx["started"] = bool(stats["started"])
                ctx["queue_depth"] = int(stats["queue_depth"])
                ctx["adapters"] = manager.connection_report()
                ctx["in_progress"] = manager.messages_in_progress(exclude=asyncio.current_task())

        elif head_cmd == "/context":
            if graph is not None and config is not None:
                snapshot = await graph.aget_state(config)
                values = getattr(snapshot, "values", None) or {}
                ctx["history"] = [m for m in (values.get("messages") or []) if isinstance(m, dict)]
            # This chat's own model (/model), so the report names the model
            # the chat runs on and sizes its window, never the install's.
            from kazma_core.chat_model_choice import chat_model_for

            ctx["chat_model"] = await asyncio.to_thread(chat_model_for, thread_id)

        elif head_cmd in ("/config", "/personality"):
            running = await asyncio.to_thread(_chat_running_model, thread_id)
            if running.model:
                ctx["model"] = running.ref
            if not running.is_default and running.default_model:
                ctx["default_model"] = _ref_of(running.default_provider, running.default_model)
            if head_cmd == "/config":
                switcher = _mcp_switcher(asyncio.get_running_loop())
                if switcher is not None:
                    ctx["apply_mcp_server"] = switcher
    except Exception as exc:  # the fact stays out; the command says it could not read it
        logger.warning(
            "[agent-handler] %s could not read what it reports (thread=%s): %s",
            head_cmd, thread_id[:12], exc,
        )

    return ctx


def _chat_cost(thread_id: str) -> dict[str, Any] | None:
    """This chat's model calls from the ledger: ``None`` when the ledger is
    switched off (nothing is recorded), ``{}`` when it cannot be read."""
    from kazma_core.agent.nonstop import get_nonstop_config
    from kazma_core.observability.llm_ledger import thread_usage

    if not get_nonstop_config().ledger_enabled:
        return None
    return thread_usage(thread_id) or {}


#: How long ``/config tools toggle`` waits for a server to start (an ``npx``
#: server may download its package first).
_MCP_SWITCH_TIMEOUT_S = 120.0


def _mcp_switcher(loop: asyncio.AbstractEventLoop) -> Any:
    """``(name, on) -> outcome`` for ``/config tools toggle``: the running
    agent's ``start_mcp_server`` / ``stop_mcp_server`` (the MCP page's Start
    and Stop, Settings' switch), run on *loop* from the resolver's thread.
    None when no agent runs in this process; the command then says the change
    applies at the next start.
    """
    try:
        from kazma_core.agent_runner import KazmaAgent
        from kazma_core.service_container import get_container

        agent = get_container().get(KazmaAgent)
    except (ImportError, KeyError):
        return None

    def switch(name: str, on: bool) -> dict[str, Any]:
        coro = agent.start_mcp_server(name) if on else agent.stop_mcp_server(name)
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=_MCP_SWITCH_TIMEOUT_S)

    return switch


def _chat_running_model(thread_id: str) -> Any:
    """The model this chat's next turn runs on -- its own ``/model``, else
    the default -- with the install's default beside it
    (``runtime.running_model``). Blocking: call it in a thread.

    It read the active profile, so ``/config`` named the install's model in a
    chat that ``/model`` had set to another (the web chat's twin of that
    told a local model it was deepseek-flash, live 2026-12-02). An empty
    profile model once made ``/config show`` say "default"; the running
    model is the install's then, named."""
    from kazma_core.chat_model_choice import chat_model_for
    from kazma_core.runtime.running_model import running_model

    return running_model(chat_ref=chat_model_for(thread_id))


def _ref_of(provider: str, model: str) -> str:
    """``provider:model`` (``kazma_core.model_refs.format_ref``)."""
    from kazma_core.model_refs import format_ref

    return format_ref(provider, model)



async def _x_read_command(sub: str, cfg: Any, _send: Any) -> bool:
    if sub == "subjects":
        if not cfg.subjects:
            await _send(
                "No subjects declared — voice-only. Mentions still get a "
                "reply; the emoji picks the tone.\n\n"
                "Add a subject in Settings → Integrations → X → Auto-reply "
                "when you want a declared view on a topic."
            )
            return True
        lines = [f"*{len(cfg.subjects)} subject(s)* (mode: `{cfg.mode}`)\n"]
        for s in cfg.subjects:
            view = s.view.strip().replace("\n", " ")
            lines.append(
                f"• `{s.id}` — {s.mood}\n"
                f"  matches: {', '.join(s.match[:6])}\n"
                f"  view: {view[:160]}{'…' if len(view) > 160 else ''}"
            )
        await _send("\n".join(lines))
        return True

    if sub == "list":
        from kazma_core.x_api.reply_store import get_reply_store

        rows = await asyncio.to_thread(get_reply_store().recent, limit=10)
        if not rows:
            await _send("No summons recorded yet.")
            return True
        lines = ["*Recent summons*\n"]
        for r in rows:
            mark = {
                "posted": "✅", "awaiting_approval": "⏳",
                "skipped": "⏭️", "failed": "❌",
            }.get(r.status, "•")
            lines.append(
                f"{mark} `{r.summon_id}` {r.status}"
                + (f" — {r.subject_id}" if r.subject_id else "")
                + (f"\n   {r.reason[:120]}" if r.reason else "")
                + (f"\n   {r.draft_text}" if r.draft_text else "")
                + (f"\n   /x approve {r.summon_id} {r.approval_token}" if r.status == "awaiting_approval" else "")
                + (f"\n   /x deny {r.summon_id} {r.approval_token}" if r.status == "awaiting_approval" else "")
                + f"\n   /x delete {r.summon_id} {r.approval_token}"
            )
        await _send("\n".join(lines))
        return True

    return False


def _x_notice(res: Any) -> str:
    """What a reply's result says of its sources, in both languages; "" for nothing."""
    said = getattr(res, "notice", None) or {}
    return f"\n\n{said['en']}\n{said['ar']}" if said else ""


def _x_draft(res: Any) -> str:
    """A held reply as ``/x retry`` and ``/x roast`` show it."""
    return (f"📝 *Draft* (subject: `{res.subject_id}`)\n\n{res.draft}{_x_notice(res)}\n\n"
            f"Post it: `/x approve {res.summon_id} {res.approval_token}`")


async def _try_x_command(
    msg: IncomingMessage,
    store: SessionStore,
    manager: Any,
    thread_id: str,
) -> bool:
    """Handle ``/x`` — the paste-driven summon path for X auto-reply.

    This is the trigger that works on every API tier. The operator sends a
    tweet link (and, on a read-less tier, its text) instead of the poller
    discovering the mention, so the whole drafting pipeline is exercisable
    without spending read quota — and keeps working if the plan is ever
    downgraded.

    Subcommands::

        /x roast <url> | <post text>  — draft a reply to that post
        /x approve <summon_id> <revision>        — publish a held draft
        /x deny <summon_id> <revision>           — discard a held draft
        /x retry <summon_id>          — re-run a skipped/failed summon
        /x delete <summon_id> <revision>         — delete the posted reply on X and drop the log row
        /x list                       — recent summons and their state
        /x poll                       — force one mentions poll when supported
        /x subjects                   — the declared subjects

    ``roast`` always runs in ``draft`` mode regardless of the configured
    mode: an operator typing the command by hand is the approval step, and
    silently auto-posting from a manual command would be a different feature
    than the one they invoked.
    """
    text = (msg.text or "").strip()
    low = text.lower()
    claimed = await _command_claimed(msg, store, manager, thread_id, "x_studio",
                                     mine=low == "/x" or low.startswith("/x "))
    if claimed is not None:
        return claimed

    parts = text.split(maxsplit=2)
    sub = parts[1].lower() if len(parts) > 1 else ""
    rest = parts[2].strip() if len(parts) > 2 else ""

    def _send(body: str):
        return _send_model_reply(msg, store, manager, thread_id, body)

    if not sub or sub in ("help", "?"):
        await _send(
            "𝕏 *Auto-reply*\n\n"
            "`/x roast <url> | <post text>` — draft a reply to that post\n"
            "`/x approve <summon_id> <revision>` — publish a held draft\n"
            "`/x deny <summon_id> <revision>` — discard a held draft\n"
            "`/x retry <summon_id>` — re-run a skipped/failed summon\n"
            "`/x delete <summon_id> <revision>` — delete the posted reply on X (or drop the log row)\n"
            "`/x list` — recent summons\n"
            "`/x subjects` — declared subjects and views\n"
            "`/x poll` — force one mentions poll when the connected account supports it\n\n"
            "No subject is required — emoji picks the tone. Add a subject "
            "only when you want a declared view on a topic.\n\n"
            "Every command but `list`, `subjects` and help acts on the owner's X "
            "account, so it is a gateway admin's."
        )
        return True

    # Every word but reading acts on the owner's X account: admin-only, the
    # rule graph.py asks before every slash command (here too, so no other
    # caller of this handler can skip it).
    from kazma_gateway.slash_commands import changes_global_config

    if changes_global_config(text):
        from kazma_gateway.agent_handler.graph import _sender_is_gateway_admin

        if not await asyncio.to_thread(_sender_is_gateway_admin, msg):  # a settings read (AUD-111)
            await _send(
                f"⛔ `/x {sub}` acts on the owner's X account, so it is admin-only. " + _admin_hint()
            )
            return True

    from kazma_core.spaces.chat_apps import chat_app_work

    # Connector credentials and provider keys are tenant-scoped vault rows
    # (measured live: 0/4 without a tenant). One rule for every chat-app
    # command (kazma_core.spaces.chat_apps): the owner's tenant before
    # Spaces; once enforced the scope the handler bound, never a default.
    with chat_app_work():
        from kazma_core.x_api.stance import get_reply_config

        cfg = await asyncio.to_thread(get_reply_config)

        if sub in ("subjects", "list"):
            return await _x_read_command(sub, cfg, _send)

        if sub == "approve":
            if len(rest.split()) != 2:
                await _send("Usage: `/x approve <summon_id> <revision>` (review the current draft in X Studio or `/x list`).")
                return True
            from kazma_core.x_api.reply import approve_summon

            res = await approve_summon(rest.split()[0], approval_token=rest.split()[1], actor=f"{msg.platform}:{msg.sender_id}")
            if res.ok:
                await _send(f"✅ Posted.\n{res.url or res.tweet_id}{_x_notice(res)}")
            else:
                await _send(f"❌ {res.reason}")
            return True

        if sub == "deny":
            if len(rest.split()) != 2:
                await _send("Usage: `/x deny <summon_id> <revision>` (see `/x list`).")
                return True
            from kazma_core.x_api.reply import deny_summon

            res = await deny_summon(rest.split()[0], approval_token=rest.split()[1], actor=f"{msg.platform}:{msg.sender_id}")
            if res.ok:
                await _send("⏭️ Denied — nothing posted.")
            else:
                await _send(f"❌ {res.reason}")
            return True

        if sub == "delete":
            if len(rest.split()) != 2:
                await _send("Usage: `/x delete <summon_id> <revision>` (see `/x list`).")
                return True
            from kazma_core.x_api.reply import forget_summon

            res = await forget_summon(rest.split()[0], approval_token=rest.split()[1])
            if res.ok:
                await _send(f"🗑️ {res.reason}")
            else:
                await _send(f"❌ {res.reason}")
            return True

        if sub == "retry":
            if not rest:
                await _send("Usage: `/x retry <summon_id>` (see `/x list`).")
                return True
            from kazma_core.x_api.reply import retry_summon

            res = await retry_summon(rest.split()[0], actor=f"{msg.platform}:{msg.sender_id}")
            if res.action == "awaiting_approval":
                await _send(_x_draft(res))
            elif res.ok and res.action == "posted":
                await _send(f"✅ Posted.\n{res.url or res.tweet_id}")
            else:
                await _send(f"⏭️ {res.reason or res.action}")
            return True

        if sub == "poll":
            from kazma_core.x_api.mentions_fire import poll_once

            try:
                rows = await poll_once(cfg=cfg, ignore_cursor=True)
            except Exception as exc:  # noqa: BLE001
                await _send(
                    f"❌ Poll failed: {exc}\n\n"
                    "A 401/403 here usually means the X plan cannot read the "
                    "mentions timeline (Free cannot)."
                )
                return True
            if not rows:
                await _send(
                    "No mentions in X's latest window. If you just posted, "
                    "wait a few seconds and `/x poll` again."
                )
                return True
            lines = [f"*Polled — {len(rows)} mention(s)*\n"]
            for r in rows:
                lines.append(
                    f"• `{r.get('mention')}` {r.get('action')} — {r.get('reason', '')}"[:200]
                )
            await _send("\n".join(lines))
            return True

        if sub == "roast":
            if not rest:
                await _send(
                    "Usage: `/x roast <url> | <post text>`\n\n"
                    "The text after `|` is the post you are replying to. On a "
                    "paid plan you can omit it and Kazma will fetch the post."
                )
                return True

            from kazma_core.x_api.reply import handle_summon, parse_tweet_url

            url_part, _, pasted = rest.partition("|")
            parent_id, handle = parse_tweet_url(url_part.strip())
            if not parent_id:
                await _send(
                    "Could not find a tweet id in that. Paste the full post URL."
                )
                return True

            parent_text = pasted.strip()
            followers = None
            who: dict[str, Any] = {}
            if not parent_text:
                # No pasted text — try to fetch it. Fails cleanly on Free.
                try:
                    from kazma_core.x_api.client import XClient
                    from kazma_core.x_api.config import get_x_config
                    from kazma_core.x_api.consent import mention_facts
                    from kazma_core.x_api.context import source_text

                    xcfg = await asyncio.to_thread(get_x_config)
                    tweet, includes = await XClient(xcfg.credentials).get_tweet(parent_id)
                    parent_text = source_text(tweet)
                    who = mention_facts(tweet, account_id=xcfg.account_id, handle=xcfg.verified_username)
                    users = includes.get("users") or []
                    if users and isinstance(users[0], dict):
                        handle = str(users[0].get("username") or handle).lower()
                        metrics = users[0].get("public_metrics") or {}
                        if "followers_count" in metrics:
                            followers = int(metrics["followers_count"])
                except Exception as exc:  # noqa: BLE001
                    await _send(
                        f"Could not fetch that post ({exc}).\n\n"
                        "Paste its text instead:\n`/x roast <url> | <post text>`"
                    )
                    return True
            if not parent_text:
                await _send("That post has no text to react to.")
                return True

            res = await handle_summon(
                summon_id=f"manual:{parent_id}",
                parent_id=parent_id,
                parent_text=parent_text,
                parent_handle=handle,
                # Recorded for the log, NOT matched against the X
                # allowlist -- this is a gateway identity, not a handle.
                summoner=str(getattr(msg, "sender_id", "") or ""),
                trusted=True,
                target_followers=followers,
                cfg=cfg,
                force_mode="draft",
                # An emoji anywhere in the command dials the tone, the same
                # way it would in a real summon on X.
                summon_text=text,
                recipient_facts=who,
            )
            if res.action == "awaiting_approval":
                await _send(_x_draft(res))
            elif res.action == "posted":
                await _send(f"✅ Posted.\n{res.url}")
            else:
                await _send(f"⏭️ {res.reason}")
            return True

    await _send(f"Unknown subcommand `{sub}`. Try `/x help`.")
    return True


def _kb_acquisition_status(job):
    evidence = job.get('acquisition')
    if not evidence:
        return ''
    receipt = evidence.get('last_receipt') or {}
    lines = [f"Durable job: {job.get('job_id')}; status={evidence.get('status', 'unknown')}; "
        f"pending={evidence['pending']}; ambiguous={evidence['ambiguous']}",
        f"Discovery uncertain={evidence.get('metadata_ambiguous', 0) + evidence.get('discovery_ambiguous', 0)}; "
        f"limited={evidence.get('discovery_limited', False)}",
        f"Service: {receipt.get('backend', 'unknown')}; charges for these requests: unavailable."]
    allowance = evidence.get('allowances')
    for observation in (evidence.get('usage') or {}).get('observations', []):
        lines.append(f"Provider=jina; reported tokens={observation['reported']}; scope=observed service response; charges unavailable.")
    if allowance:
        lines.append(f"Request reservations (upper bound): job={allowance['job_reserved'] if allowance['job_reserved'] is not None else 'unknown'}/{allowance['job_limit']}; "
            f"installation UTC day={allowance['day_reserved']}/{allowance['day_limit']}")
    for balance in evidence.get('provider_balances') or []:
        value = balance['remaining'] if balance.get('fresh') else 'unavailable'
        lines.append(f"Provider={balance['provider']}; account credits={value}; status={balance['status']}; "
            f"observed_at={balance.get('observed_at') or 'unknown'}; fresh={bool(balance.get('fresh'))}")
    return '\n' + '\n'.join(lines)


async def _kb_status_job(lib_id):
    """The latest Knowledge crawl of *lib_id*, from the crawl journal -- the
    one source of crawl state (KB-E14)."""
    from kazma_core.web_acquire.crawl_jobs import inspect_jobs, jobs_here, projection

    # The bound space's jobs only (the rule every journal reader passes).
    mine = await asyncio.to_thread(jobs_here)
    durable = await asyncio.to_thread(inspect_jobs, within=mine)
    latest = max((row for row in durable if row['library_id'] == lib_id
                  and row.get('kind', 'site') in ('site', 'refresh')),
                 key=lambda row: row['updated_at'], default=None)
    if latest is None:
        return None
    return await asyncio.to_thread(projection, latest['job_id'], within=mine)
