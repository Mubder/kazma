"""Telegram voice STT helpers — extracted from telegram adapter (S5).

Telegram transcribes through ``kazma_core.voice.stt.transcribe`` (same as
Discord/Slack via :mod:`voice_helpers`); its own copies of the OpenAI and
Groq calls, which nothing called and which named a model OpenAI stops on
2027-02-26, are gone. Shared depth: size caps, language, ConfigStore keys.
"""

from __future__ import annotations

import logging
from typing import Any

from kazma_gateway.adapters.voice_helpers import (
    MAX_VOICE_BYTES,
    live_voice_settings,
    prepare_tts_text,
    synthesize_speech,
    transcribe_audio,
)

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_VOICE_BYTES",
    "detect_voice_message",
    "live_voice_settings",
    "prepare_tts_text",
    "synthesize_speech",
    "transcribe_audio",
]


def detect_voice_message(message: dict[str, Any]) -> bool:
    """Return True if the Telegram message contains voice or audio."""
    return "voice" in message or "audio" in message

