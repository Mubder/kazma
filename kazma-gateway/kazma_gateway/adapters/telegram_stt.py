"""Telegram voice STT helpers — extracted from telegram adapter (S5).

Detection of a voice note, and the shared pipeline's names (:mod:`voice_helpers`):
size caps, language, ConfigStore keys, and the sender's "Images and voice"
switch (``voice_helpers.voice_refusal``), asked before anything is
transcribed. The direct OpenAI and Groq calls that lived here had no caller
and asked neither the settings nor the switch: removed 2026-12-17.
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
