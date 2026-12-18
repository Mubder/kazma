"""Discord voice STT/TTS helpers — Telegram-depth path via voice_helpers."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from kazma_gateway.gateway import IncomingMessage

logger = logging.getLogger(__name__)

__all__ = ["send_voice_reply", "transcribe_message"]


async def transcribe_message(msg: IncomingMessage) -> IncomingMessage:
    """Run the shared deep STT pipeline on a Discord inbound message.

    The audio is downloaded on the pinned path, without the bot's API client
    (and its token)."""
    from kazma_gateway.adapters.voice_helpers import transcribe_inbound_message

    return await transcribe_inbound_message(msg)


async def send_voice_reply(
    *,
    http: httpx.AsyncClient,
    channel_id: str,
    text: str,
    rate_limiter: Any = None,
    context_metadata: dict[str, Any] | None,
) -> bool:
    """Synthesize *text* and upload as an audio attachment to Discord, when
    the reply's turn (*context_metadata*) may be spoken."""
    from kazma_gateway.adapters.voice_helpers import (
        live_voice_settings,
        should_send_tts_reply,
        synthesize_speech,
    )

    # Voice on, spoken replies on, a voice turn, and its person's "Images
    # and voice" on (People): the one rule Telegram's replies ask too.
    if not text or not await asyncio.to_thread(should_send_tts_reply, context_metadata):
        return False
    try:
        audio = await synthesize_speech(text, require_tts_reply=True)
        if not audio:
            return False
        if rate_limiter is not None:
            await rate_limiter.acquire()
        import json

        from kazma_core.voice.audio_format import audio_label

        ext, mime = audio_label(audio, str((await asyncio.to_thread(live_voice_settings)).get("tts_output_format") or ""))
        resp = await http.post(
            f"/channels/{channel_id}/messages",
            data={"payload_json": json.dumps({"content": ""})},
            files={"files[0]": (f"reply.{ext}", audio, mime)},
        )
        resp.raise_for_status()
        logger.info(
            "[discord] voice reply sent to %s (%d bytes)", channel_id, len(audio)
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("[discord] voice reply failed: %s", type(exc).__name__)
        return False
