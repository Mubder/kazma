"""Voice API — STT and TTS endpoints for the Web UI.

Provides:
  POST /api/voice/stt  — Transcribe audio bytes to text
  POST /api/voice/tts  — Synthesize text to audio bytes
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from kazma_core.http_tls import shared_ssl_context
from pydantic import BaseModel

from kazma_ui.rate_limit import rate_limit
from kazma_ui.upload_limits import MAX_STT_BYTES

logger = logging.getLogger(__name__)


def _openai_stt_model() -> str:
    """OpenAI's transcription model, as the transcriber sends it."""
    from kazma_core.voice.stt import OPENAI_STT_MODEL

    return OPENAI_STT_MODEL


router = APIRouter(prefix="/api/voice", tags=["voice"])

#: STT providers cap the audio they accept (OpenAI Whisper: 25 MB). Bound the
#: read itself so one upload cannot exhaust process memory before rejection —
#: the sibling chat upload does the same (routes_chat_upload.py).
#: One limit, shared with the layer that refuses a larger body before it is
#: read (``kazma_ui.upload_limits``, FA-134).
_MAX_STT_BYTES = MAX_STT_BYTES

#: The audio-format token derived from a filename/Content-Type becomes a
#: temp-file suffix in the faster-whisper path (voice/stt.py) and the format
#: hint for every provider. Anything outside this allowlist is neither a real
#: audio extension nor safe to splice into a filename, so it falls back to the
#: safe default rather than reaching NamedTemporaryFile(suffix=...).
_AUDIO_EXTS = frozenset(
    {"ogg", "oga", "opus", "mp3", "mpga", "mpeg", "wav", "flac", "webm", "m4a", "mp4", "aac"}
)


#: MIME subtypes that name an allow-listed format by another spelling — so a
#: filename-less upload typed ``audio/x-wav`` is labelled wav, not the default.
_AUDIO_ALIASES = {
    "x-wav": "wav", "wave": "wav", "vnd.wave": "wav",
    "x-m4a": "m4a", "x-flac": "flac", "x-mpeg": "mp3",
}


def _audio_ext(filename: str | None, content_type: str | None) -> str:
    """A safe audio extension from the upload, always in ``_AUDIO_EXTS``."""
    ext = ""
    if filename and "." in filename:
        ext = filename.rsplit(".", 1)[-1]
    elif content_type:
        ext = content_type.split("/")[-1].split(";")[0]
    ext = ext.strip().lower()
    ext = _AUDIO_ALIASES.get(ext, ext)
    return ext if ext in _AUDIO_EXTS else "ogg"


def _read_settings(*keys: str) -> dict[str, Any]:
    """The voice settings one request needs, in one pass.

    Blocking (a Postgres round trip on a cache miss): the async routes run
    it with ``asyncio.to_thread``, never on the event loop.
    """
    from kazma_core.config_store import get_config_store

    cs = get_config_store()
    return {key: cs.get(key) for key in keys}


@router.post("/stt", dependencies=[Depends(rate_limit("voice", 30))])
async def speech_to_text(
    file: UploadFile = File(...),
    provider: str = Form("openai"),
    language: str = Form("auto"),
) -> dict[str, Any]:
    """Transcribe an audio file to text.

    Accepts any audio format (ogg, mp3, wav, flac, webm, m4a).
    Returns ``{"text": "..."}`` on success.
    """
    import time

    from kazma_core.metrics import record_voice_stt, record_voice_utterance
    from kazma_core.voice.stt import sanitize_transcript, transcribe_preferring

    conf = await asyncio.to_thread(
        _read_settings, "voice.stt_provider", "voice.stt_language", "voice.stt_api_key",
    )
    db_provider = conf["voice.stt_provider"]
    if db_provider and str(db_provider).strip() and str(db_provider).strip().lower() != "none":
        provider = str(db_provider)

    db_language = conf["voice.stt_language"]
    if db_language and str(db_language).strip() and str(db_language).strip().lower() != "none":
        language = str(db_language)

    audio_bytes = await file.read(_MAX_STT_BYTES + 1)
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio file")
    if len(audio_bytes) > _MAX_STT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Audio too large (max {_MAX_STT_BYTES // (1024 * 1024)} MB)",
        )

    # Detect format from filename/Content-Type, constrained to an audio allowlist.
    ext = _audio_ext(file.filename, file.content_type)

    started = time.monotonic()
    try:
        stt_key = conf["voice.stt_api_key"]
        text = await transcribe_preferring(
            audio_bytes,
            provider=provider,
            language=language,
            api_key=str(stt_key).strip() if stt_key else None,
            audio_format=ext,
        )
    except Exception as e:
        # Never write diagnostics (API-key presence, filenames) to disk —
        # the log carries the sanitized failure under the provider name.
        from kazma_core.errors import safe_error

        record_voice_stt(provider, "error", time.monotonic() - started)
        record_voice_utterance("rest", "error")
        logger.exception("[STT] endpoint failure (provider=%s format=%s bytes=%d)", provider, ext, len(audio_bytes))
        raise HTTPException(status_code=500, detail=str(safe_error(e))) from e

    elapsed = time.monotonic() - started
    if text is None:
        record_voice_stt(provider, "error", elapsed)
        record_voice_utterance("rest", "error")
        logger.error(
            "[STT] provider '%s' returned no text (format=%s bytes=%d)",
            provider, ext, len(audio_bytes),
        )
        raise HTTPException(status_code=502, detail=f"STT provider '{provider}' failed")

    cleaned = sanitize_transcript(text)
    if not cleaned:
        record_voice_stt(provider, "empty", elapsed)
        record_voice_utterance("rest", "no_speech")
        return {"text": "", "provider": provider, "ignored": "no_speech"}
    record_voice_stt(provider, "ok", elapsed)
    record_voice_utterance("rest", "ok")
    return {"text": cleaned, "provider": provider}


@router.post("/tts", dependencies=[Depends(rate_limit("voice", 30))])
async def text_to_speech(
    text: str = Form(...),
    provider: str = Form("edgetts"),
    voice: str = Form("default"),
    output_format: str = Form("mp3"),
) -> Response:
    """Synthesize text to audio.

    Returns raw audio bytes with the appropriate content type.
    """
    import time

    from kazma_core.metrics import record_voice_tts, record_voice_utterance
    from kazma_core.voice.tts import get_last_error, get_replaced_provider, pick_voice_for_text, synthesize

    conf = await asyncio.to_thread(
        _read_settings, "voice.tts_provider", "voice.tts_voice", "voice.tts_voice_en",
        "voice.tts_voice_ar", "voice.tts_output_format",
    )
    db_provider = conf["voice.tts_provider"]
    if db_provider and str(db_provider).strip() and str(db_provider).strip().lower() != "none":
        provider = str(db_provider)

    # Match the voice to the TEXT, not to a global pin.
    #
    # This used to overwrite `voice` with `voice.tts_voice` unconditionally.
    # The operator's install had that pinned to `ar-SA-HamedNeural`, so every
    # English reply was spoken in Arabic — and because a technical answer is
    # mostly commit SHAs, byte counts and table dashes, an Arabic voice read
    # them out character by character for minutes (2026-09-17).
    #
    # A real voice name still wins: someone who typed one meant it. Only
    # `auto` / `default` / `none` / empty defer to the text's script.
    db_voice = conf["voice.tts_voice"]
    voice = pick_voice_for_text(
        text,
        str(db_voice) if db_voice is not None else voice,
        provider,
        {
            "latin": str(conf["voice.tts_voice_en"] or ""),
            "arabic": str(conf["voice.tts_voice_ar"] or ""),
        },
    )

    db_output_format = conf["voice.tts_output_format"]
    if db_output_format and str(db_output_format).strip() and str(db_output_format).strip().lower() != "none":
        output_format = str(db_output_format)

    if not text.strip():
        raise HTTPException(status_code=400, detail="Empty text")

    started = time.monotonic()
    audio = await synthesize(
        text,
        provider=provider,
        voice=voice,
        output_format=output_format,
    )
    elapsed = time.monotonic() - started
    if audio is None:
        record_voice_tts(provider, "error", elapsed)
        record_voice_utterance("rest", "tts_error")
        # Distinguish a misconfiguration (missing dep / API key) from a
        # transient runtime failure. Config issues are 503 (fixable by the
        # operator) with an install/config hint; runtime failures stay 502.
        err = get_last_error()
        if err is not None and getattr(err, "is_config", False):
            hint = getattr(err, "hint", "") or ""
            detail = f"TTS provider '{provider}' unavailable: {err}"
            if hint:
                detail += f" — fix: {hint}"
            raise HTTPException(status_code=503, detail=detail)
        if err is not None:
            raise HTTPException(status_code=502, detail=f"TTS provider '{provider}' failed: {err}")
        raise HTTPException(status_code=502, detail=f"TTS provider '{provider}' failed")

    record_voice_tts(provider, "ok", elapsed)

    # What the provider produced, not what Settings asked for: edge-tts
    # returns MP3 whatever the format setting says (kazma_core.voice.audio_format).
    from kazma_core.voice.audio_format import audio_label

    _ext, content_type = audio_label(audio, output_format)
    # Read by another provider: the page says so once (voice.js).
    replaced = get_replaced_provider()
    headers = {"X-Kazma-Voice-Instead": f"{replaced[0]} {replaced[1]}"} if replaced else None
    return Response(content=audio, media_type=content_type, headers=headers)


@router.get("/providers")
def list_providers() -> dict[str, Any]:
    """List available STT and TTS providers, and for a TTS provider whose
    maker stopped it, the one that reads aloud instead (Settings -> Voice
    says so where that provider is saved)."""
    from kazma_core.voice.stt import list_stt_providers
    from kazma_core.voice.tts import list_tts_providers, stopped_tts_providers, tts_provider_instead

    return {
        "stt": list_stt_providers(),
        "tts": list_tts_providers(),
        "tts_instead": {name: tts_provider_instead(name) for name in sorted(stopped_tts_providers())},
    }


@router.get("/status")
def voice_status() -> dict[str, Any]:
    """Voice readiness — separate from LLM providers (set-and-forget check).

    Returns current STT/TTS settings, whether keys look present, and
    recommended models. Does **not** list chat/LLM model IDs.
    """
    import os

    from kazma_core.config_store import get_config_store
    from kazma_core.voice.stt import list_stt_providers
    from kazma_core.voice.tts import list_tts_providers

    cs = get_config_store()

    def _g(key: str, default: str = "") -> str:
        val = cs.get(key)
        if val is None or str(val).strip().lower() in ("", "none"):
            return default
        return str(val).strip()

    stt = _g("voice.stt_provider", "openai")
    tts = _g("voice.tts_provider", "edgetts")
    enabled_raw = cs.get("voice.enabled")
    enabled = True if enabled_raw is None else str(enabled_raw).lower() in (
        "1", "true", "yes", "on",
    )

    def _key_present(provider: str) -> bool:
        env_map = {
            "openai": ("OPENAI_API_KEY",),
            "groq": ("GROQ_API_KEY",),
            "cohere": ("COHERE_API_KEY",),
            "nvidia": ("NVIDIA_API_KEY", "NGC_API_KEY"),
        }
        for env in env_map.get(provider, ()):
            if os.environ.get(env):
                return True
        try:
            from kazma_core.model_registry import ModelRegistry

            entry = ModelRegistry(cs).get_provider(provider)
            if entry and entry.get("api_key"):
                return True
        except Exception:
            pass
        # Free / local providers need no key
        if provider in ("edgetts", "faster-whisper", "kokoro", "coqui"):
            return True
        return False

    return {
        "enabled": enabled,
        "note": (
            "Voice (STT/TTS) is independent of chat LLM providers. "
            "Use Speech-to-Text models (e.g. whisper), not chat models "
            "(e.g. llama / gpt). NVIDIA ASR/TTS use modality-specific endpoints."
        ),
        "stt": {
            "provider": stt,
            "model": _g("voice.stt_model", "default"),
            "language": _g("voice.stt_language", "auto"),
            "key_present": _key_present(stt),
            "available_providers": list_stt_providers(),
            "recommended_models": {
                "openai": [_openai_stt_model()],
                "groq": ["whisper-large-v3"],
                "nvidia": ["nvidia/whisper-large-v3", "default"],
                "faster-whisper": ["base", "small", "medium"],
            }.get(stt, ["default"]),
        },
        "tts": {
            "provider": tts,
            "voice": _g("voice.tts_voice", "default"),
            "output_format": _g("voice.tts_output_format", "mp3"),
            "key_present": _key_present(tts),
            "available_providers": list_tts_providers(),
        },
        "ready": enabled and _key_present(stt) and _key_present(tts),
        "duplex": _livekit_public_status(),
    }


@router.get("/voices")
async def list_voices(provider: str = "edgetts") -> list[str]:
    """Get available voice models/ShortNames for a specific TTS provider."""
    p_lower = provider.strip().lower()
    if p_lower == "openai":
        return ["default", "alloy", "echo", "fable", "onyx", "nova", "shimmer"]
    elif p_lower == "nvidia":
        return [
            "default",
            "Magpie-Multilingual.EN-US.Aria",
            "Magpie-Multilingual.EN-US.Benjamin",
            "Magpie-Multilingual.ES-ES.Alba",
            "Magpie-Multilingual.FR-FR.Denise",
            "Magpie-Multilingual.ZH-CN.Xiaoxiao",
        ]
    elif p_lower == "edgetts":
        return await _edge_voices()
    return ["default"]


#: Microsoft's voice list for edge-tts, kept: it is fetched from Microsoft's
#: servers, and every visit to Settings -> Voice asked for it again
#: (2026-10-15). A list read is kept a day; a failed read answers the short
#: list below and is asked again after ten minutes.
_EDGE_VOICES_TTL_S = 24 * 3600
_EDGE_VOICES_RETRY_S = 600
_EDGE_FALLBACK_VOICES = [
    "default",
    "en-US-AriaNeural",
    "en-US-GuyNeural",
    "en-GB-SoniaNeural",
    "en-GB-RyanNeural",
    "es-ES-ElviraNeural",
    "fr-FR-DeniseNeural",
    "ar-EG-SalmaNeural",
    "ar-EG-ShakirNeural",
    "ar-SA-HamedNeural",
    "ar-SA-ZariyahNeural",
]
_edge_voices_cache: dict[str, Any] = {"voices": None, "until": 0.0}


async def _edge_voices() -> list[str]:
    import time

    now = time.monotonic()
    cached = _edge_voices_cache.get("voices")
    if cached is not None and now < float(_edge_voices_cache.get("until") or 0.0):
        return list(cached)
    try:
        import edge_tts  # type: ignore

        manager = await edge_tts.VoicesManager.create()
        voices = ["default"] + sorted(v["ShortName"] for v in manager.voices)
        _edge_voices_cache.update(voices=voices, until=now + _EDGE_VOICES_TTL_S)
    except Exception as exc:  # noqa: BLE001 -- no list: the short one, asked again later
        logger.info("[voice] edge-tts voice list unavailable (%s): showing the short list", type(exc).__name__)
        voices = list(_EDGE_FALLBACK_VOICES)
        _edge_voices_cache.update(voices=voices, until=now + _EDGE_VOICES_RETRY_S)
    return list(voices)


@router.get("/stt-models")
async def list_stt_models(provider: str = "openai") -> list[dict[str, str]]:
    """Get STT models as ``[{id, label}]`` for the Settings dropdown.

    Always returns a non-empty list so the UI never looks "broken".
    NVIDIA entries include NIM notes in the label.
    """
    p_lower = (provider or "openai").strip().lower()

    def _pack(ids: list[str], labels: dict[str, str] | None = None) -> list[dict[str, str]]:
        labels = labels or {}
        return [{"id": i, "label": labels.get(i, i)} for i in ids if i]

    if p_lower == "openai":
        return _pack([_openai_stt_model()])
    if p_lower == "groq":
        models = await _discover_groq_stt_models()
        if not models:
            models = [
                "whisper-large-v3",
                "whisper-large-v3-turbo",
                "distil-whisper-large-v3-en",
            ]
        return _pack(models)
    if p_lower == "nvidia":
        try:
            from kazma_core.voice.stt import list_nvidia_stt_models

            # The provider list and its key are settings reads (AUD-111).
            rich = await asyncio.to_thread(list_nvidia_stt_models)
            return [
                {
                    "id": str(m.get("id", "")),
                    "label": str(m.get("label") or m.get("id") or ""),
                }
                for m in rich
                if m.get("id")
            ] or _pack(["openai/whisper-large-v3", "whisper-large-v3"])
        except Exception:
            logger.exception("NVIDIA STT model catalog failed")
            return _pack(["openai/whisper-large-v3", "whisper-large-v3"])
    if p_lower == "faster-whisper":
        return _pack(["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"])
    if p_lower == "cohere":
        return _pack(
            ["cohere-transcribe-03-2026", "cohere-transcribe-arabic-07-2026"]
        )
    return _pack(["default"])


async def _discover_groq_stt_models() -> list[str]:
    """Best-effort list of Groq Whisper models via /v1/models."""
    import os

    key = os.environ.get("GROQ_API_KEY")
    if not key:
        try:
            from kazma_core.config_store import get_config_store
            from kazma_core.model_registry import ModelRegistry

            entry = ModelRegistry(get_config_store()).get_provider("groq")
            if entry:
                key = entry.get("api_key") or key
        except Exception:
            pass
    if not key:
        return []
    try:
        import httpx

        async with httpx.AsyncClient(timeout=10.0, verify=shared_ssl_context()) as client:
            resp = await client.get(
                "https://api.groq.com/openai/v1/models",
                headers={"Authorization": f"Bearer {key}"},
            )
            resp.raise_for_status()
            data = resp.json().get("data") or []
            whisper = sorted(
                m["id"]
                for m in data
                if isinstance(m, dict)
                and "whisper" in str(m.get("id", "")).lower()
            )
            return whisper
    except Exception:
        logger.debug("Groq STT model discovery failed", exc_info=True)
        return []


def _livekit_public_status() -> dict[str, Any]:
    try:
        from kazma_core.voice.livekit import livekit_status

        return livekit_status()
    except Exception:
        return {"enabled": False, "mode": "turn_based", "brain": "langgraph"}


@router.get("/livekit/status")
def livekit_voice_status() -> dict[str, Any]:
    """Whether LiveKit duplex is configured (no secrets)."""
    return _livekit_public_status()


#: How long a minted room token may be used to join, in seconds. A LiveKit
#: token cannot be taken back once given; the page joins at once.
LIVEKIT_TOKEN_TTL_S = 300


def _livekit_room(session_id: str, sanitize: Any) -> str:
    """The LiveKit room of a chat's live voice.

    A room carries live audio, so it is one person's, in one space, for one
    chat: its name is a digest of the space the request is bound to, the
    account asking and the chat id, the owner's space included. A request
    can never name a room of a space it is not in, nor another member's
    room in a shared space, whatever chat id it sends (2026-12: the owner's
    rooms carried no mark, so ``"<mark>-web"`` asked in the owner's space was
    a member's room, and two members of one space shared a chat's room).
    The digest is short enough that LiveKit's name rule never cuts it, so
    the room returned is the token's room.
    """
    import hashlib

    from kazma_core.spaces.scope import bound_asker, require_space_id

    parts = ("kazma-livekit-room", require_space_id(), bound_asker() or "", str(session_id or ""))
    digest = hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:32]
    return sanitize(f"kazma-{digest}")


def _livekit_identity() -> str:
    """The participant a room token is for: the account asking, never a name
    the caller chose, with a random tail so two of their own tabs are two
    participants."""
    import secrets

    from kazma_core.spaces.scope import bound_asker

    return f"{bound_asker() or 'web'}-{secrets.token_hex(4)}"


class _LiveKitTokenBody(BaseModel):
    session_id: str = ""
    #: Ignored since 2026-12: the participant is the account asking
    #: (:func:`_livekit_identity`). Kept so a page that still sends it is
    #: not refused.
    identity: str = "web-user"


@router.post("/livekit/token", dependencies=[Depends(rate_limit("voice", 30))])
def livekit_voice_token(body: _LiveKitTokenBody | None = None) -> dict[str, Any]:
    """Mint a LiveKit room token for the browser participant.

    The agent brain is still LangGraph (STT → graph → TTS on ``/ws/voice``).
    LiveKit is WebRTC transport + AEC + barge-in, not a second LLM loop.
    """
    from kazma_core.voice.livekit import (
        get_livekit_config,
        mint_livekit_token,
        sanitize_room_name,
    )

    cfg = get_livekit_config()
    if not cfg.enabled:
        raise HTTPException(
            status_code=404,
            detail=(
                "LiveKit duplex is off. Set LIVEKIT_URL, LIVEKIT_API_KEY, "
                "and LIVEKIT_API_SECRET (or voice.livekit.*). "
                "Kill-switch: KAZMA_VOICE_DUPLEX=0."
            ),
        )
    payload = body or _LiveKitTokenBody()
    session_id = str(payload.session_id or "web").strip()
    room = _livekit_room(session_id, sanitize_room_name)
    identity = sanitize_room_name(_livekit_identity())
    try:
        token = mint_livekit_token(
            identity=identity, room=room, name="Kazma web", config=cfg,
            ttl_seconds=LIVEKIT_TOKEN_TTL_S,
        )
    except ValueError as exc:
        from kazma_core.errors import safe_error

        raise HTTPException(status_code=503, detail=str(safe_error(exc))) from exc
    return {
        "token": token,
        "url": cfg.url,
        "room": room,
        "identity": identity,
        "brain": "langgraph",
    }


