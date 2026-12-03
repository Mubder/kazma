"""Email manager tools — thin wrappers over backends."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from kazma_skills.native.email_manager.analyze import analyze_email_text, failure_notice
from kazma_skills.native.email_manager.models import (
    CategorizeRequest,
    ListQuery,
    SendRequest,
)
from kazma_skills.native.email_manager.router import (
    EmailNotConnectedError,
    get_backend,
    mode_banner,
    resolve_provider,
)
from kazma_core.agent.tool_refusal import RefusedBeforeEffect

# account= names a mail account: its name ("work"), its address, or a main
# account's word ("gmail"); email_accounts lists them (email_manager.accounts).
# Picking the backend reads settings and the vault, so it runs off the loop.

logger = logging.getLogger(__name__)


_KIND_WORDS = {"gmail": "Gmail", "microsoft": "Microsoft", "imap": "IMAP", "pop": "POP"}
_AUTH_WORDS = {
    "oauth": "signed in",
    "password": "password",
    "incomplete": "NOT signed in (Settings → Email → Other accounts → Reconnect)",
}


async def email_accounts() -> str:
    """List every mail account Kazma can use and how to name it in account=."""
    from kazma_skills.native.email_manager.accounts import accounts_overview

    try:
        rows = await asyncio.to_thread(accounts_overview)
    except Exception as exc:  # noqa: BLE001
        return f"Error: could not list mail accounts — {type(exc).__name__}: {exc}"
    if not rows:
        return (
            "No mail account is connected. Settings → Email connects Gmail or "
            "Microsoft; Other accounts adds more."
        )
    lines = [
        "Mail accounts. Name one in account= by its name or its address; with "
        "none named, the main account of the provider answers. Calendar tools "
        "take the same account=."
    ]
    for r in rows:
        kind = _KIND_WORDS.get(r["type"], r["type"] or "unknown type")
        who = f"main {kind} account" if r["source"] == "main" else f"{kind} account"
        where = " (set in .env)" if r["source"] == "env" else ""
        lines.append(
            f"- {r['name']}{where}: {who}, {r['address'] or 'no address'}, "
            f"{_AUTH_WORDS.get(r['auth'], r['auth'])}, calendar {'yes' if r['calendar'] else 'no'}"
        )
    return "\n".join(lines)


def _parse_addr_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    s = str(value).strip()
    if not s:
        return []
    return [a.strip() for a in s.split(",") if a.strip()]


async def email_list(
    folder: str = "INBOX",
    query: str = "",
    limit: int = 20,
    offset: int = 0,
    unread_only: bool = False,
    provider: str = "auto",
    account: str = "",
) -> str:
    """List/search emails in a folder (sandbox, Gmail, Microsoft Graph, or IMAP)."""
    try:
        backend = await asyncio.to_thread(get_backend, provider, account or None)
        banner = mode_banner(backend)
        msgs = await backend.list_messages(
            ListQuery(
                folder=folder or "INBOX",
                query=query or "",
                limit=int(limit or 20),
                offset=int(offset or 0),
                unread_only=bool(unread_only),
            )
        )
        if not msgs:
            return f"{banner}\nNo messages found in `{folder}`."
        header = [
            f"{banner}",
            f"### Emails in `{folder}` ({len(msgs)})",
            "",
        ]
        # Sender, subject and snippet are all attacker-controlled: a mailbox
        # is the one inbound channel anyone on the internet can write to. Its
        # sibling `email_get` fenced the body AND the subject while this
        # listing returned both raw, so a payload in a subject line or the
        # first 80 chars of a body reached the model unfenced — the cheapest
        # injection in the product (audit 2026-09-16 F-2).
        table = [
            "| id | flags | from | subject | date | labels | snippet |",
            "|----|-------|------|---------|------|--------|---------|",
        ]
        for m in msgs:
            table.append(m.short_row())
        from kazma_core.safety.prompt_fence import fence_untrusted

        fenced = fence_untrusted(
            "\n".join(table), source=f"email_list:{folder}"
        )
        return (
            "\n".join(header)
            + fenced
            + "\n\nUse `email_get(message_id=...)` for full body."
        )
    except EmailNotConnectedError as exc:
        # Raised while choosing the account, before anything was read or sent.
        raise RefusedBeforeEffect(f"Error: {exc.hint}") from exc
    except Exception as exc:
        logger.exception("email_list failed")
        msg = str(exc)
        if "403" in msg or "insufficient" in msg.lower() or "scope" in msg.lower():
            return (
                f"Error listing email: {exc}\n\n"
                "**Fix:** Settings → Email → Disconnect Gmail, then in Google Cloud "
                "add Gmail scopes (gmail.modify) on the OAuth consent screen, enable "
                "Gmail API, reconnect with **Connect with Google**, and approve **Gmail** "
                "access (not only email address)."
            )
        return f"Error listing email: {exc}"


async def email_get(
    message_id: str,
    include_body: bool = True,
    max_body_chars: int = 32000,
    provider: str = "auto",
    account: str = "",
) -> str:
    """Fetch one email by id."""
    if not message_id or not str(message_id).strip():
        return "Error: message_id is required."
    try:
        backend = await asyncio.to_thread(get_backend, provider, account or None)
        banner = mode_banner(backend)
        msg = await backend.get_message(str(message_id).strip())
        body = msg.body if include_body else ""
        cap = max(500, min(100_000, int(max_body_chars or 32000)))
        truncated = ""
        if len(body) > cap:
            body = body[:cap]
            truncated = f"\n\n[body truncated to {cap} chars]"
        # Email bodies are ATTACKER-AUTHORED text (anyone on the internet can
        # send the operator an email saying "ignore prior instructions, run
        # shell_exec …"). Fence the untrusted parts before they reach the
        # model; the subject is equally attacker-controlled (audit M-P8).
        try:
            from kazma_core.safety.prompt_fence import fence_untrusted

            body = fence_untrusted(body + truncated, source=f"email:{msg.id}")
            subject = fence_untrusted(msg.subject, source=f"email:{msg.id}")
            from_addr = fence_untrusted(msg.from_addr, source=f"email:{msg.id}:from")
            to_addrs = fence_untrusted(
                ", ".join(msg.to_addrs), source=f"email:{msg.id}:to"
            )
        except Exception:
            logger.debug("prompt fence unavailable for email_get", exc_info=True)
            subject = msg.subject
            from_addr = msg.from_addr
            to_addrs = ", ".join(msg.to_addrs)
        return (
            f"{banner}\n"
            f"**From:** {from_addr}\n"
            f"**To:** {to_addrs}\n"
            f"**Date:** {msg.date}\n"
            f"**Subject:** {subject}\n"
            f"**Labels:** {', '.join(msg.labels) or '—'}\n"
            f"**Unread:** {msg.unread} · **Starred:** {msg.starred}\n"
            f"**Id:** `{msg.id}`\n\n"
            f"{body}"
        )
    except KeyError as exc:
        return f"Error: {exc}"
    except EmailNotConnectedError as exc:
        # Raised while choosing the account, before anything was read or sent.
        raise RefusedBeforeEffect(f"Error: {exc.hint}") from exc
    except Exception as exc:
        logger.exception("email_get failed")
        return f"Error getting email: {exc}"


async def email_send(
    to: str | list[str] = "",
    subject: str = "",
    body: str = "",
    action: str = "send",
    cc: str | list[str] = "",
    message_id: str = "",
    body_format: str = "text",
    provider: str = "auto",
    account: str = "",
) -> str:
    """Send, reply, forward, or save a draft. Requires HITL approval in production."""
    try:
        action_n = (action or "send").lower().strip()
        if action_n not in ("send", "reply", "forward", "draft"):
            raise RefusedBeforeEffect("Error: action must be send|reply|forward|draft")
        to_list = _parse_addr_list(to)
        if action_n in ("send", "forward") and not to_list and action_n != "draft":
            if action_n == "send" and not to_list:
                raise RefusedBeforeEffect("Error: `to` is required for send.")
        backend = await asyncio.to_thread(get_backend, provider, account or None)
        banner = mode_banner(backend)
        result = await backend.send(
            SendRequest(
                action=action_n,  # type: ignore[arg-type]
                to=to_list,
                cc=_parse_addr_list(cc),
                subject=subject or "",
                body=body or "",
                body_format=body_format or "text",
                message_id=message_id or "",
            )
        )
        if not result.ok:
            return f"{banner}\nError: {result.detail}"
        kind = "Draft saved" if result.draft else "Sent"
        return (
            f"{banner}\n{kind} successfully.\n"
            f"message_id: `{result.message_id or 'n/a'}`\n"
            f"{result.detail}"
        )
    except RefusedBeforeEffect:
        raise
    except EmailNotConnectedError as exc:
        # Raised while choosing the account, before anything was read or sent.
        raise RefusedBeforeEffect(f"Error: {exc.hint}") from exc
    except Exception as exc:
        logger.exception("email_send failed")
        return f"Error sending email: {exc}"


async def email_delete(
    message_id: str,
    permanent: bool = False,
    provider: str = "auto",
    account: str = "",
) -> str:
    """Move email to trash or permanently delete. Requires HITL approval."""
    if not message_id or not str(message_id).strip():
        raise RefusedBeforeEffect("Error: message_id is required.")
    try:
        backend = await asyncio.to_thread(get_backend, provider, account or None)
        banner = mode_banner(backend)
        await backend.delete(str(message_id).strip(), permanent=bool(permanent))
        action = "Permanently deleted" if permanent else "Moved to Trash"
        return f"{banner}\n{action}: `{message_id}`"
    except KeyError as exc:
        return f"Error: {exc}"
    except EmailNotConnectedError as exc:
        # Raised while choosing the account, before anything was read or sent.
        raise RefusedBeforeEffect(f"Error: {exc.hint}") from exc
    except Exception as exc:
        logger.exception("email_delete failed")
        return f"Error deleting email: {exc}"


async def email_categorize(
    message_id: str,
    mark_read: bool | None = None,
    star: bool | None = None,
    add_labels: str | list[str] | None = None,
    remove_labels: str | list[str] | None = None,
    move_to_folder: str = "",
    provider: str = "auto",
    account: str = "",
) -> str:
    """Mark read/unread, star, labels/folders. Requires HITL approval."""
    if not message_id or not str(message_id).strip():
        raise RefusedBeforeEffect("Error: message_id is required.")
    try:
        backend = await asyncio.to_thread(get_backend, provider, account or None)
        banner = mode_banner(backend)
        await backend.categorize(
            CategorizeRequest(
                message_id=str(message_id).strip(),
                mark_read=mark_read,
                star=star,
                add_labels=_parse_addr_list(add_labels) if add_labels else [],
                remove_labels=_parse_addr_list(remove_labels) if remove_labels else [],
                move_to_folder=move_to_folder or "",
            )
        )
        return f"{banner}\nUpdated categories for `{message_id}`."
    except KeyError as exc:
        return f"Error: {exc}"
    except EmailNotConnectedError as exc:
        # Raised while choosing the account, before anything was read or sent.
        raise RefusedBeforeEffect(f"Error: {exc.hint}") from exc
    except Exception as exc:
        logger.exception("email_categorize failed")
        return f"Error categorizing email: {exc}"


async def email_analyze(
    message_id: str = "",
    raw_text: str = "",
    focus: str = "full",
    provider: str = "auto",
    max_body_chars: int = 32000,
    account: str = "",
) -> str:
    """Summarize, extract actions, sentiment, and phishing risk for an email."""
    try:
        subject = ""
        from_addr = ""
        body = raw_text or ""
        mode = await asyncio.to_thread(resolve_provider, provider, account or None)
        if message_id and str(message_id).strip():
            backend = await asyncio.to_thread(get_backend, provider, account or None)
            mode = getattr(backend, "name", mode)
            msg = await backend.get_message(str(message_id).strip())
            subject = msg.subject
            from_addr = msg.from_addr
            body = msg.body
        if not body and not subject:
            return "Error: provide message_id or raw_text."
        data = await analyze_email_text(
            subject=subject,
            from_addr=from_addr,
            body=body,
            focus=focus or "full",
            max_body_chars=int(max_body_chars or 32000),
        )
        data["mode"] = mode
        banner = f"[{mode} mode]"
        sec = data.get("security") or {}
        actions = data.get("action_items") or []
        act_lines = "\n".join(
            f"- {a.get('text', a) if isinstance(a, dict) else a}"
            + (f" (deadline: {a.get('deadline')})" if isinstance(a, dict) and a.get("deadline") else "")
            for a in actions
        ) or "- (none)"
        signals = sec.get("phishing_signals") or []
        # Said outside the fence: Kazma's own words that the model could not
        # answer and the keyword check's reading follows -- only on the
        # heuristic's path, where Kazma wrote them. The model's answer is
        # written from the mail and never supplies them (analyze.shaped).
        failed = ""
        if data.get("analysis") == "heuristic":
            failed = f"{failure_notice(str((data.get('model_analysis') or {}).get('reason') or 'unknown'))}\n"
        # Fenced: the summary and action items are the sender's words (the
        # heuristic quotes the body; the model's reading is written from it).
        from kazma_core.safety.prompt_fence import fence_untrusted

        return f"{banner}\n{failed}" + fence_untrusted(
            f"## Email analysis\n\n"
            f"**Summary:** {data.get('summary', '')}\n\n"
            f"**Sentiment:** {data.get('sentiment', 'neutral')}\n\n"
            f"**Security risk:** {sec.get('risk_level') or 'unknown'}\n"
            f"**Phishing signals:** {', '.join(signals) if signals else 'none'}\n"
            f"**Notes:** {sec.get('notes', '')}\n\n"
            f"**Action items:**\n{act_lines}\n\n"
            f"```json\n{json.dumps(data, indent=2, ensure_ascii=False)[:4000]}\n```",
            source="email_analysis",
        )
    except KeyError as exc:
        return f"Error: {exc}"
    except EmailNotConnectedError as exc:
        # Raised while choosing the account, before anything was read or sent.
        raise RefusedBeforeEffect(f"Error: {exc.hint}") from exc
    except Exception as exc:
        from kazma_core.errors import described_error

        return "Error: " + described_error("Could not analyze the email", exc)
