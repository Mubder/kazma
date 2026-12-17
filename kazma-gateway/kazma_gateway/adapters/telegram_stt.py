"""Telegram voice STT helpers — extracted from telegram adapter (S5).

Detection of a voice note, and the shared pipeline's names (:mod:`voice_helpers`):
size caps, language, ConfigStore keys, and the sender's "Images and voice"
switch (``voice_helpers.voice_refusal``), asked before anything is
transcribed. Telegram transcribes through ``kazma_core.voice.stt.transcribe``
(same as Discord/Slack). Its own copies of the OpenAI and Groq calls had no
caller, asked neither the settings nor the switch, and named a model OpenAI
stops on 2027-02-26: removed 2026-12-17.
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
