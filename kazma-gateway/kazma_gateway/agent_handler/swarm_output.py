"""Swarm output target adapters — platform-specific routing for swarm results.

This module provides a unified interface for sending swarm task results
to configured output targets (Telegram groups, Discord channels, Slack channels).

Each platform adapter implements the SwarmOutputTarget interface.
"""

from __future__ import annotations

import abc
import asyncio
import logging
from typing import Any

from kazma_core.tools.send_message import SendResult
from kazma_gateway.gateway import OutboundMessage, send_once
from kazma_gateway.telegram_format import md_to_tg_html
from kazma_core.http_tls import shared_ssl_context

logger = logging.getLogger(__name__)

__all__ = [
    "DiscordSwarmOutputTarget",
    "SlackSwarmOutputTarget",
    "SwarmOutputTarget",
    "TelegramSwarmOutputTarget",
    "send_swarm_output",
]


async def _send_via_manager(
    manager: Any,
    platform: str,
    chat_id: Any,
    text: str,
    context_metadata: dict[str, Any],
) -> SendResult:
    """A direct fallback is safe only when the gateway confirmed refusal."""
    try:
        receipt = await send_once(manager, OutboundMessage(
            target_id=f"{platform}:{chat_id}", text=text, context_metadata=context_metadata,
        ))
    except Exception:
        logger.warning("[swarm-output] Unconfirmed gateway send to %s", platform, exc_info=True)
        return SendResult.uncertain(text)
    if receipt.outcome != "sent":
        logger.warning("[swarm-output] %s gateway send: %s", platform, receipt.outcome)
    return receipt


class SwarmOutputTarget(abc.ABC):
    """Abstract base class for swarm output target adapters."""

    @abc.abstractmethod
    async def send(
        self,
        manager: Any,
        text: str,
        target_config: dict[str, Any],
        *,
        is_html: bool = False,
    ) -> bool:
        """Send swarm output to the target.

        Args:
            manager: GatewayManager instance for platform-agnostic sending.
            text: The message text to send.
            target_config: Configuration dict with platform, chat_id, etc.
            is_html: When True, ``text`` is already Telegram HTML and must
                not be re-converted (avoids double-escaping).

        Returns:
            True only when a platform took the message (§51).
        """
        pass

    @abc.abstractmethod
    def validate_config(self, config: dict[str, Any]) -> bool:
        """Validate that the config has required fields for this platform."""
        pass

    @staticmethod
    def get_adapter(platform: str) -> "SwarmOutputTarget | None":
        """Factory method to get the appropriate adapter for a platform."""
        platform = platform.lower()
        if platform == "telegram":
            return TelegramSwarmOutputTarget()
        elif platform == "discord":
            return DiscordSwarmOutputTarget()
        elif platform == "slack":
            return SlackSwarmOutputTarget()
        return None


class TelegramSwarmOutputTarget(SwarmOutputTarget):
    """Telegram-specific swarm output target.

    Supports two delivery modes:
    1. Dedicated bot token (direct Bot API call) — "separate swarm bot" mode
    2. Gateway adapter (via manager.send) — standard group routing mode
    """

    async def send(
        self,
        manager: Any,
        text: str,
        target_config: dict[str, Any],
        *,
        is_html: bool = False,
    ) -> bool:
        platform = target_config.get("platform", "telegram")
        chat_id = target_config.get("chat_id")
        explicit_bot_token = target_config.get("bot_token", "")

        if not chat_id:
            return False
        from kazma_gateway.gateway import dropped_for_its_person

        if dropped_for_its_person(f"{platform}:{chat_id}"):
            # What the gateway drops is not posted to the Bot API instead.
            return False

        # When is_html=True the text is already Telegram HTML; skip the
        # markdown→HTML conversion to avoid double-escaping (e.g. <b> → &lt;b&gt;).
        html_text = text if is_html else md_to_tg_html(text)

        # Helper: Mode 1 - Direct Bot API send
        async def try_mode1_direct_send(token: str) -> SendResult:
            from kazma_gateway import send_report

            target = f"{platform}:{chat_id}"
            sent_parts = 0
            try:
                import httpx
                from kazma_gateway.adapters.telegram_send import (
                    chunk_html_message,
                    strip_telegram_html,
                )

                chunks = chunk_html_message(html_text)
                async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0), verify=shared_ssl_context()) as client:
                    for chunk in chunks:
                        chunk_ok = False
                        # HTML enables real Telegram Quote (<blockquote>) + bold headings
                        from kazma_gateway import outbound_flags

                        # Link previews off (FA-128): a worker's text is what it read.
                        payload = outbound_flags.telegram({"chat_id": chat_id, "text": chunk, "parse_mode": "HTML"})
                        resp = await client.post(
                            f"https://api.telegram.org/bot{token}/sendMessage",
                            json=payload,
                        )
                        if resp.status_code >= 500 or resp.status_code == 408:
                            resp.raise_for_status()
                        resp_json = resp.json()
                        if resp_json.get("ok") is True:
                            chunk_ok = True
                        elif resp_json.get("ok") is False:
                            desc = resp_json.get("description", "")
                            logger.warning(
                                "[swarm-output] Telegram HTML send failed: %s. Retrying in plain text...",
                                desc or "unknown",
                            )
                            # Strip tags so raw <b>/<blockquote> never reach the user
                            payload_plain = outbound_flags.telegram({
                                "chat_id": chat_id,
                                "text": strip_telegram_html(chunk),
                            })
                            resp_plain = await client.post(
                                f"https://api.telegram.org/bot{token}/sendMessage",
                                json=payload_plain,
                            )
                            resp_plain.raise_for_status()
                            resp_plain_json = resp_plain.json()
                            if resp_plain_json.get("ok") is True:
                                chunk_ok = True
                            elif resp_plain_json.get("ok") is False:
                                logger.warning(
                                    "[swarm-output] Telegram fallback plain send failed: %s",
                                    resp_plain_json.get("description", "unknown"),
                                )

                            else:
                                return SendResult.uncertain(text, partial=bool(sent_parts))
                        else:
                            return SendResult.uncertain(text, partial=bool(sent_parts))

                        if not chunk_ok:
                            if sent_parts:
                                return SendResult.uncertain(text, partial=True)
                            return SendResult.refused("Telegram rejected the message")
                        sent_parts += 1
                    return SendResult.sent(target)
            except Exception as exc:
                logger.warning("[swarm-output] Telegram send raised %s", type(exc).__name__)
                with send_report.reporting() as report:
                    report.parts = sent_parts
                    send_report.part_failed(exc)
                    return report.result(False, target, text)

        async def try_mode2_gateway_send() -> SendResult:
            if manager is None:
                return SendResult.refused("no gateway")
            return await _send_via_manager(
                manager, platform, chat_id, html_text,
                {
                    "chat_id": chat_id,
                    "parse_mode": "HTML",  # match direct Bot API path
                },
            )

        # Helper: Resolve primary bot token as fallback
        def resolve_primary_token() -> str:
            if platform != "telegram":
                return ""
            try:
                from kazma_core.config_store import get_config_store
                from kazma_core.env_files import env_credential
                cs = get_config_store()
                token = ""
                if cs:
                    token = cs.get("connectors.telegram.token", "")
                if not token:
                    token = env_credential("TELEGRAM_BOT_TOKEN")
                return token
            except Exception:
                return ""

        if explicit_bot_token:
            receipt = await try_mode1_direct_send(explicit_bot_token)
            if receipt.outcome == "not_sent":
                receipt = await try_mode2_gateway_send()
        else:
            receipt = await try_mode2_gateway_send()
            if receipt.outcome == "not_sent":
                primary_token = await asyncio.to_thread(resolve_primary_token)
                if primary_token:
                    receipt = await try_mode1_direct_send(primary_token)
        return receipt.outcome == "sent"

    def validate_config(self, config: dict[str, Any]) -> bool:
        """Validate Telegram output target config."""
        platform = config.get("platform", "telegram")
        chat_id = config.get("chat_id")
        if platform != "telegram":
            return False
        if chat_id is None:
            return False
        return True


class DiscordSwarmOutputTarget(SwarmOutputTarget):
    """Discord-specific swarm output target."""

    async def send(
        self,
        manager: Any,
        text: str,
        target_config: dict[str, Any],
        *,
        is_html: bool = False,
    ) -> bool:
        platform = target_config.get("platform", "discord")
        chat_id = target_config.get("chat_id")

        if not chat_id:
            return False

        if manager is None:
            logger.warning("[swarm-output] No gateway manager for Discord output")
            return False

        receipt = await _send_via_manager(
            manager, platform, chat_id, text, {"chat_id": chat_id},
        )
        return receipt.outcome == "sent"

    def validate_config(self, config: dict[str, Any]) -> bool:
        platform = config.get("platform", "discord")
        chat_id = config.get("chat_id")
        if platform != "discord":
            return False
        if chat_id is None:
            return False
        return True


class SlackSwarmOutputTarget(SwarmOutputTarget):
    """Slack-specific swarm output target."""

    async def send(
        self,
        manager: Any,
        text: str,
        target_config: dict[str, Any],
        *,
        is_html: bool = False,
    ) -> bool:
        platform = target_config.get("platform", "slack")
        chat_id = target_config.get("chat_id")

        if not chat_id:
            return False

        if manager is None:
            logger.warning("[swarm-output] No gateway manager for Slack output")
            return False

        receipt = await _send_via_manager(
            manager, platform, chat_id, text, {"chat_id": chat_id},
        )
        return receipt.outcome == "sent"

    def validate_config(self, config: dict[str, Any]) -> bool:
        platform = config.get("platform", "slack")
        chat_id = config.get("chat_id")
        if platform != "slack":
            return False
        if chat_id is None:
            return False
        return True


async def send_swarm_output(
    manager: Any,
    text: str,
    target_config: dict[str, Any] | None = None,
    *,
    is_html: bool = False,
) -> bool:
    """High-level function to send swarm output using the appropriate adapter.

    Resolution order: per-dispatch target_config override → ConfigStore entry.

    Args:
        manager: GatewayManager instance.
        text: Message text to send.
        target_config: Optional per-dispatch override (platform, chat_id, bot_token, enabled).
        is_html: When True, ``text`` is already Telegram HTML (skip conversion).

    Returns:
        True only when a platform took the message; False when no target is
        configured or every route refused it (§51).
    """
    # Never send real swarm output under pytest: tests call create_app() with
    # the real kazma.yaml, so the configured output target (a live Telegram
    # bot + chat) would otherwise receive real messages from every test
    # dispatch. This is the single chokepoint for all output-target sends.
    import sys
    import os
    if "pytest" in sys.modules and os.getenv("KAZMA_TEST_FORCE_OUTPUT_ROUTING") != "1":
        logger.debug("[swarm-output] pytest detected — skipping real output send")
        return False

    if not target_config:
        # Try to get from ConfigStore
        try:
            from kazma_core.config_store import get_config_store
            target_config = await asyncio.to_thread(
                get_config_store().get, "swarm.output_target", None,
            )
            if not isinstance(target_config, dict):
                return False
            if not target_config.get("enabled", False):
                return False
            if not target_config.get("chat_id"):
                return False
            target_config.setdefault("platform", "telegram")
        except Exception:
            logger.debug("[swarm-output] Failed reading swarm.output_target", exc_info=True)
            return False

    platform = target_config.get("platform", "telegram")
    adapter = SwarmOutputTarget.get_adapter(platform)
    if adapter is None:
        logger.warning("[swarm-output] No adapter for platform %r", platform)
        return False

    if not adapter.validate_config(target_config):
        logger.warning("[swarm-output] Invalid config for platform %r: %s", platform, target_config)
        return False

    return await adapter.send(manager, text, target_config, is_html=is_html)