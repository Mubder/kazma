"""Telegram send helpers — chat_id resolve, chunking, send-with-retry (S5)."""

from __future__ import annotations

import asyncio
import html as html_lib
import logging
import random
import re
from typing import Any, Awaitable, Callable

import httpx

from kazma_gateway import send_report
from kazma_gateway.adapters.message_parts import boundary

logger = logging.getLogger(__name__)

__all__ = [
    "SEND_BASE_DELAY",
    "SEND_MAX_RETRIES",
    "TELEGRAM_MAX_MESSAGE_LEN",
    "chunk_html_message",
    "chunk_message",
    "resolve_chat_id",
    "send_chunks_with_retry",
    "strip_telegram_html",
    "telegram_cut",
]

TELEGRAM_MAX_MESSAGE_LEN = 4096
SEND_MAX_RETRIES = 3
SEND_BASE_DELAY = 1.0

_HTML_TAG_RE = re.compile(r"<[^<>]+>")
_HTML_TOKEN = re.compile(
    r"<(/?)([A-Za-z][\w-]*)(?:\s[^<>]*)?>|&(?:#\d+|#x[\da-fA-F]+|[a-zA-Z]+);|[^<&\s]{1,128}|.",
    re.S,
)


def _telegram_units(text: str) -> int:
    """The length Telegram's 4096 limit counts: UTF-16 code units (FA-140).
    A character outside the Basic Multilingual Plane -- most emoji -- is two;
    ``len()`` counts it once, and a reply with emoji came out over the limit
    and lost its second half."""
    return len(text.encode("utf-16-le")) // 2


def telegram_cut(text: str, limit: int) -> int:
    """The longest prefix of *text* (an index into it) that is at most
    *limit* UTF-16 units; never splits a character."""
    if _telegram_units(text) <= limit:
        return len(text)
    units = 0
    for index, char in enumerate(text):
        units += 2 if ord(char) > 0xFFFF else 1
        if units > limit:
            return index
    return len(text)


def resolve_chat_id(
    context_metadata: dict[str, Any],
    target_id: str,
) -> int | None:
    """Resolve a numeric Telegram chat_id from metadata or target_id."""
    chat_id = context_metadata.get("chat_id")
    if chat_id:
        try:
            return int(chat_id)
        except (TypeError, ValueError):
            logger.error("[telegram] Invalid chat_id in metadata: %s", chat_id)
            return None
    if ":" in target_id:
        try:
            return int(target_id.split(":", 1)[1])
        except (ValueError, IndexError):
            logger.error(
                "[telegram] Cannot parse chat_id from target_id: %s",
                target_id,
            )
            return None
    logger.error("[telegram] No chat_id available for send()")
    return None


def strip_telegram_html(text: str) -> str:
    """Remove HTML tags and unescape entities for plain-text fallback."""
    if not text:
        return ""
    return html_lib.unescape(_HTML_TAG_RE.sub("", text))


def chunk_html_message(text: str, max_len: int = TELEGRAM_MAX_MESSAGE_LEN) -> list[str]:
    """Keep tags and entities intact, budgeting for the entire open stack."""
    if _telegram_units(text) <= max_len:
        return [text]
    chunks: list[str] = []
    stack: list[tuple[str, str]] = []
    parts: list[str] = []
    used = reserve = 0
    content = False

    def flush() -> None:
        nonlocal parts, used, content
        if content:
            chunks.append("".join(parts) + "".join(close for _, close in reversed(stack)))
        parts = [opener for opener, _ in stack]
        used = sum(map(_telegram_units, parts))
        content = False

    for match in _HTML_TOKEN.finditer(text):
        token = match[0]
        if match[1] == "/" and stack and stack[-1][1].lower() == token.lower():
            _, closing = stack.pop()
            reserve -= _telegram_units(closing)
            parts.append(token)
            used += _telegram_units(token)
            continue
        closing = f"</{match[2]}>" if match[2] and not match[1] else ""
        extra = _telegram_units(closing)
        size = _telegram_units(token)
        if used + size + reserve + extra > max_len:
            flush()
        if used + size + reserve + extra > max_len:
            # A small retry budget can fit only part of a word. Never cut
            # through an entity or drop text to make room for formatting.
            if closing or token.startswith("&") or max_len - used - reserve < 2:
                plain = strip_telegram_html(text)
                return [html_lib.escape(p, quote=False) for p in chunk_message(plain, max(1, max_len // 5))]
            while used + size + reserve > max_len:
                take = telegram_cut(token, max_len - used - reserve)
                parts.append(token[:take])
                content = True
                token = token[take:]
                size = _telegram_units(token)
                flush()
        parts.append(token)
        used += size
        if closing:
            stack.append((token, closing))
            reserve += extra
        else:
            content = True
    flush()
    return chunks


def chunk_message(
    text: str,
    max_len: int = TELEGRAM_MAX_MESSAGE_LEN,
    *,
    parse_mode: str | None = None,
) -> list[str]:
    """Split *text* into Telegram-safe message chunks.

    When *parse_mode* is HTML, use tag-aware splitting so markup stays valid.
    Empty text yields NO chunks — the old ``[""]`` made Telegram 400 on
    "message text is empty" and the attachments after it were never sent.
    """
    if not text:
        return []
    if parse_mode and str(parse_mode).upper() == "HTML":
        return chunk_html_message(text, max_len=max_len)
    chunks: list[str] = []
    rest = text
    while rest:
        cut = max(1, telegram_cut(rest[:max_len], max_len))
        if cut < len(rest):
            cut = boundary(rest[:cut])
        chunks.append(rest[:cut])
        rest = rest[cut:]
    return chunks


def _too_long(response: Any) -> bool:
    """Telegram's answer to a message over its limit."""
    try:
        return "too long" in str(response.json().get("description", "")).lower()
    except (ValueError, AttributeError):  # not JSON, or not an object: not this answer
        return False


def _halves(text: str, parse_mode: str | None) -> list[str]:
    """*text* split in two by Telegram's own count, for a "too long" answer."""
    half = max(1, _telegram_units(text) // 2 + 1)
    return chunk_message(text, max_len=half, parse_mode=parse_mode)


async def send_chunks_with_retry(
    *,
    http: httpx.AsyncClient,
    chat_id: int,
    chunks: list[str],
    parse_mode: str | None,
    reply_markup: Any | None,
    rate_acquire: Callable[[], Awaitable[None]],
    max_retries: int = SEND_MAX_RETRIES,
    base_delay: float = SEND_BASE_DELAY,
    message_thread_id: Any = None,
) -> bool:
    """POST sendMessage for each chunk with 429 backoff and Markdown fallback.

    Returns True if every chunk was accepted by Telegram.
    """
    all_sent = True
    pending = list(chunks)
    chunk_idx = 0
    while chunk_idx < len(pending):
        chunk = pending[chunk_idx]
        is_last = chunk_idx == len(pending) - 1
        from kazma_gateway import outbound_flags

        # Link previews off: the platform would fetch any link the model
        # wrote, from its own servers, the moment the message lands (FA-128).
        payload: dict[str, Any] = outbound_flags.telegram({"chat_id": chat_id, "text": chunk})
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if is_last and reply_markup:
            payload["reply_markup"] = reply_markup
        if message_thread_id not in (None, "", 0, "0"):
            try:
                payload["message_thread_id"] = int(message_thread_id)
            except (TypeError, ValueError):
                payload["message_thread_id"] = message_thread_id

        parse_mode_fallback_done = False
        chunk_sent = False
        split_again = False

        for attempt in range(max_retries):
            try:
                await rate_acquire()
                resp = await http.post("/sendMessage", json=payload)

                if resp.status_code == 429:
                    try:
                        body = resp.json()
                        retry_after = body.get("parameters", {}).get(
                            "retry_after",
                            base_delay * (2**attempt),
                        )
                    except Exception:
                        retry_after = base_delay * (2**attempt)
                    wait = float(retry_after) + random.uniform(0.5, 1.5)
                    logger.warning(
                        "[telegram] Rate-limited (429) on send to %d — "
                        "retrying in %.1fs (attempt %d/%d)",
                        chat_id,
                        wait,
                        attempt + 1,
                        max_retries,
                    )
                    await asyncio.sleep(wait)
                    continue

                resp.raise_for_status()
                result = resp.json()
                if result.get("ok"):
                    chunk_sent = True
                    send_report.part_delivered()
                    break
                logger.error("[telegram] sendMessage not ok: %s", result)
                chunk_sent = False
                break

            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 400 and _too_long(exc.response):
                    # Over Telegram's limit after all: split this chunk in two
                    # and send the halves in its place -- resending the same
                    # text is refused again (FA-140).
                    halves = _halves(str(payload.get("text") or ""),
                                     payload.get("parse_mode"))
                    if len(halves) > 1:
                        logger.warning("[telegram] a chunk was too long for Telegram; sent in %d parts",
                                       len(halves))
                        pending[chunk_idx:chunk_idx + 1] = halves
                        split_again = True
                        break
                if (
                    exc.response.status_code == 400
                    and "parse_mode" in payload
                    and not parse_mode_fallback_done
                ):
                    logger.debug(
                        "[telegram] sendMessage 400 — retrying without parse_mode"
                    )
                    payload.pop("parse_mode", None)
                    # Strip markup so users don't see raw <b>/<blockquote> tags
                    if parse_mode and str(parse_mode).upper() == "HTML":
                        payload["text"] = strip_telegram_html(chunk)
                    parse_mode_fallback_done = True
                    continue
                send_report.part_failed(exc)
                try:
                    err_body = exc.response.text[:300]
                except Exception:
                    err_body = "<unreadable>"
                logger.error(
                    "[telegram] HTTP %d on send to %d: %s",
                    exc.response.status_code,
                    chat_id,
                    err_body,
                )
                chunk_sent = False
                break
            except Exception as exc:
                logger.exception("[telegram] Failed to send to %d", chat_id)
                # A read timeout after the request left: it may have arrived
                # (the chat outbox never sends such a reply twice).
                send_report.part_failed(exc)
                chunk_sent = False
                break

        if split_again:
            continue  # the same index now holds the first half
        if not chunk_sent:
            all_sent = False
            break
        chunk_idx += 1

    return all_sent
