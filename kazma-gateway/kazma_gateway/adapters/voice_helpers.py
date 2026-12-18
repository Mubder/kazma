"""Shared voice (STT/TTS) pipeline for all gateway platforms.

Telegram historically had a deeper path (size caps, ConfigStore live settings,
markdown strip for TTS, language-aware STT). Discord/Slack used a thin wrapper.
This module is the **single SoT** for that depth so every platform behaves the
same when ``voice.enabled`` is on.

Env / ConfigStore keys (shared with Settings UI)::

    voice.enabled
    voice.tts_reply          # auto voice-note replies on platforms (after STT turns)
    voice.stt_provider / voice.stt_language / voice.stt_api_key / voice.stt_model
    voice.tts_provider / voice.tts_voice / voice.tts_output_format

**A person's switch (Spaces S2-11).** Once Spaces is enforced a voice note
is work of its sender's "Images and voice" (Settings → People), as the web's
voice routes are: :func:`voice_refusal` asks it before a voice note is
downloaded or transcribed, and :func:`voice_reply_refused` before a reply is
spoken. With it off nothing is transcribed or spoken; the sender is told once
per voice note, in their language, and the note is not handed on
(:data:`VOICE_OFF`). Both are the feature's admissions
(``kazma_core.spaces.features.ADMISSIONS``).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from kazma_gateway.gateway import TURN_OF_KEY, Attachment, IncomingMessage, OutboundMessage
from kazma_gateway.receive_log import logged_text

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_VOICE_BYTES",
    "VOICE_FEATURE",
    "VOICE_OFF",
    "download_audio_bytes",
    "find_audio_attachment",
    "live_voice_settings",
    "prepare_tts_text",
    "should_send_tts_reply",
    "synthesize_speech",
    "tell_voice_off",
    "transcribe_audio",
    "transcribe_inbound_message",
    "voice_refusal",
    "voice_refused",
    "voice_reply_refused",
]

#: The People switch a voice note and a spoken reply belong to.
VOICE_FEATURE = "images_voice"
#: The receive-log reason of a voice note not listened to for it, and the
#: context key that carries what its sender is told
#: (:func:`transcribe_inbound_message`).
VOICE_OFF = "voice_off"


def _as_bool(val: Any, default: bool = False) -> bool:
    """Parse ConfigStore / yaml bools that may be str/int/bool."""
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")

#: Same cap as Telegram (``telegram.MAX_VOICE_BYTES``).
MAX_VOICE_BYTES = 10 * 1024 * 1024  # 10 MB


def live_voice_settings() -> dict[str, str | bool]:
    """Read voice settings from ConfigStore with sensible defaults.

    Mirrors ``TelegramAdapter._live_voice_settings``. Returns a dict with
    keys: ``enabled``, ``tts_reply``, ``stt_provider``, ``stt_language``,
    ``stt_api_key``, ``stt_model``, ``tts_provider``, ``tts_voice``,
    ``tts_output_format``.
    """
    out: dict[str, str | bool] = {
        "enabled": False,
        # When True (default): after a voice inbound, also speak the reply.
        # Independent of STT — turn off to keep listening without voice notes.
        "tts_reply": True,
        "stt_provider": "openai",
        "stt_language": "auto",
        "stt_api_key": "",
        "stt_model": "default",
        "tts_provider": "edgetts",
        "tts_voice": "default",
        "tts_output_format": "mp3",
    }
    try:
        from kazma_core.config_store import get_config_store

        cs = get_config_store()
        mapping: tuple[tuple[str, str], ...] = (
            ("voice.enabled", "enabled"),
            ("voice.tts_reply", "tts_reply"),
            ("voice.stt_provider", "stt_provider"),
            ("voice.stt_language", "stt_language"),
            ("voice.stt_api_key", "stt_api_key"),
            ("voice.stt_model", "stt_model"),
            ("voice.tts_provider", "tts_provider"),
            ("voice.tts_voice", "tts_voice"),
            ("voice.tts_output_format", "tts_output_format"),
        )
        for key, attr in mapping:
            val = cs.get(key)
            if val is None:
                continue
            if attr in ("enabled", "tts_reply"):
                out[attr] = _as_bool(val, default=bool(out[attr]))
                continue
            sval = str(val).strip()
            if not sval or sval.lower() == "none":
                continue
            out[attr] = sval
    except Exception:
        logger.debug("[voice] live settings unavailable", exc_info=True)
    return out


def should_send_tts_reply(context_metadata: dict[str, Any] | None = None) -> bool:
    """True when platform adapters should synthesize a voice-note reply.

    Requires all of:
    - ``voice.enabled``
    - ``voice.tts_reply`` (Settings → Voice → auto voice-note replies)
    - This turn's inbound was transcribed voice (``voice_transcribed``)
    - The person of the turn may be spoken to (:func:`voice_reply_refused`)

    Blocking (settings, and the identity store once Spaces is enforced).
    """
    cfg = live_voice_settings()
    if not cfg.get("enabled") or not cfg.get("tts_reply", True):
        return False
    meta = context_metadata or {}
    return bool(meta.get("voice_transcribed")) and not voice_reply_refused(meta)


def _their_language(platform: str, user_id: Any, user_text: str | None) -> str:
    """The sender's language for what they are told: the words they sent
    with the note, else the one they chose for Kazma, else both
    (``approval_words.BOTH``). Memory only."""
    from kazma_core.language_lock import detect_user_language
    from kazma_core.spaces import chat_links

    from kazma_gateway.approval_words import BOTH, LANGS

    found = detect_user_language(user_text or "")
    if found in LANGS:
        return found
    chosen = chat_links.language_of_sender(platform, user_id)
    return chosen if chosen in LANGS else BOTH


def voice_refusal(platform: str, user_id: Any, user_text: str | None = None) -> str:
    """What the sender of a voice note on *platform* is told when it is not
    listened to, in their language; "" when it is.

    Once Spaces is enforced a voice note is the work of the linked person's
    "Images and voice" (People): with it off -- or when who may use it cannot
    be read -- nothing of it is downloaded or transcribed. Before Spaces
    nothing is read; a sender linked to no person is the sender rule's to
    refuse. Images and voice's admission on the chat apps
    (``features.ADMISSIONS``). Blocking (the identity store)."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return ""
    from kazma_core.spaces import chat_links, identity
    from kazma_core.spaces.features import work_refusal

    from kazma_gateway.approval_words import say_key

    account = chat_links._linked_account(platform, user_id)
    if not account:
        return ""
    lang = _their_language(platform, user_id, user_text)
    try:
        refused = work_refusal(VOICE_FEATURE, account)
    except identity.IdentityUnavailable:
        logger.warning("[voice] whether a %s voice note may be listened to cannot be read; it was not",
                       platform)
        return say_key("gateway.voice.unchecked", lang)
    if refused:
        logger.info("[voice] a %s voice note was not listened to: Images and voice is off for its sender",
                    platform)
        return say_key("gateway.voice.off", lang)
    return ""


async def voice_refused(platform: str, user_id: Any, user_text: str | None = None) -> str:
    """:func:`voice_refusal` off the loop; no thread while Spaces is not
    enforced."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return ""
    return await asyncio.to_thread(voice_refusal, platform, user_id, user_text)


def voice_reply_refused(context_metadata: dict[str, Any] | None) -> bool:
    """Whether a reply is not spoken for the person whose turn it ends: once
    Spaces is enforced, their "Images and voice" is off, or who they are
    (the reply's ``TURN_OF_KEY``) is not known or cannot be read -- nothing
    is spoken on a guess. Images and voice's admission for spoken replies
    (``features.ADMISSIONS``). Blocking (the identity store)."""
    from kazma_core.spaces.scope import spaces_enforced

    if not spaces_enforced():
        return False
    whose = (context_metadata or {}).get(TURN_OF_KEY)
    if not isinstance(whose, (list, tuple)) or len(whose) != 2 or not whose[1]:
        logger.info("[voice] a reply was not spoken: whose turn it ends is not known")
        return True
    from kazma_core.spaces import identity
    from kazma_core.spaces.features import work_refusal

    try:
        refused = work_refusal(VOICE_FEATURE, str(whose[1]), space=str(whose[0]))
    except identity.IdentityUnavailable:
        logger.warning("[voice] a reply was not spoken: whether its person may hear one cannot be read")
        return True
    if refused:
        logger.info("[voice] a reply was not spoken: Images and voice is off for its person")
    return bool(refused)


async def tell_voice_off(adapter: Any, target_id: str, context_metadata: dict[str, Any], words: str) -> None:
    """Tell the sender of a voice note that was not listened to why
    (:func:`voice_refusal`'s *words*), once, in the chat it came from. Best
    effort: the note's drop is recorded whatever becomes of this, and a
    notice the platform did not take is logged here."""
    import httpx

    meta = {k: v for k, v in (context_metadata or {}).items()
            if k not in (VOICE_OFF, "voice_transcribed", "native_reply_id")}
    why = "not taken"
    try:
        sent = bool(await adapter.send(OutboundMessage(target_id=target_id, text=words,
                                                       context_metadata=meta, durable=False)))
    except (httpx.HTTPError, OSError, RuntimeError, ValueError, TypeError) as exc:
        sent, why = False, type(exc).__name__
    if not sent:
        logger.warning("[voice] a %s sender was not told that their voice note was not listened to (%s)",
                       target_id.split(":", 1)[0], why)


def find_audio_attachment(msg: IncomingMessage) -> Attachment | None:
    """Return the first audio attachment (or video treated as voice note)."""
    for a in msg.attachments:
        if a.kind == "audio":
            return a
    # Discord sometimes labels voice messages as files with audio mime
    for a in msg.attachments:
        mime = (a.mime or "").lower()
        if mime.startswith("audio/"):
            return a
    return None


async def download_audio_bytes(
    *,
    data: bytes | None = None,
    url: str | None = None,
    slack_token: str = "",
    max_bytes: int = MAX_VOICE_BYTES,
) -> bytes | None:
    """Load audio bytes from memory or URL with Telegram-style size caps.

    A URL is the sender's attachment address, so it is downloaded on the
    pinned path (``downloads.public_attachment_download``: every hop checked
    public, the connection pinned to the checked address, the body bounded
    while it streams). A Slack bot token goes only to Slack's own hosts.
    Until 2026-11-15 the platform's API client fetched it -- with that
    client's credentials, to whatever host the address named.
    """
    if data is not None:
        if len(data) > max_bytes:
            logger.warning(
                "[voice] audio too large in-memory: %d > %d", len(data), max_bytes
            )
            return None
        return data
    if not url:
        return None
    from kazma_gateway.adapters.downloads import public_attachment_download

    try:
        return await public_attachment_download(url, slack_token=slack_token, max_bytes=max_bytes)
    except Exception as exc:
        logger.warning("[voice] audio download failed: %s", type(exc).__name__)
        return None


async def transcribe_audio(
    audio_bytes: bytes,
    *,
    api_key: str | None = None,
    filename: str = "voice.ogg",
) -> str | None:
    """Transcribe audio via the configured STT provider (full core pipeline).

    Uses ``kazma_core.voice.stt.transcribe`` so Discord/Slack get the same
    providers as Telegram (openai, groq, local faster-whisper, nvidia, …)
    plus language and model from ConfigStore.
    """
    if not audio_bytes:
        return None
    from kazma_core.voice.stt import sanitize_transcript, transcribe, transcribe_with_fallback

    cfg = await asyncio.to_thread(live_voice_settings)
    provider = str(cfg["stt_provider"])
    language = str(cfg["stt_language"])
    key = api_key or str(cfg.get("stt_api_key") or "") or None

    # Infer format from filename extension for the provider contract
    audio_format = "ogg"
    if "." in filename:
        audio_format = filename.rsplit(".", 1)[-1].lower()
        if audio_format == "mp3":
            audio_format = "mp3"
        elif audio_format in ("m4a", "mp4"):
            audio_format = "m4a"
        elif audio_format == "wav":
            audio_format = "wav"
        elif audio_format in ("webm",):
            audio_format = "webm"
        else:
            audio_format = "ogg"

    try:
        import time

        from kazma_core.metrics import record_voice_stt, record_voice_utterance

        _t0 = time.monotonic()
        text = await transcribe(
            audio_bytes,
            provider=provider,
            language=language,
            api_key=key,
            audio_format=audio_format,
        )
        if text:
            logger.info(
                "[voice] STT ok provider=%s lang=%s: %s",
                provider,
                language,
                logged_text(text),
            )
            record_voice_stt(provider, "ok", time.monotonic() - _t0)
            record_voice_utterance("gateway", "ok")
            return sanitize_transcript(text.strip())
        # Fallback chain if primary returns empty
        text = await transcribe_with_fallback(
            audio_bytes,
            providers=[provider, "openai", "groq"],
            language=language,
            api_key=key,
            audio_format=audio_format,
        )
        _status = "ok" if text else "empty"
        record_voice_stt(provider, _status, time.monotonic() - _t0)
        record_voice_utterance("gateway", _status)
        return sanitize_transcript((text or "").strip())
    except TypeError:
        # Older transcribe signature without audio_format
        try:
            text = await transcribe(
                audio_bytes,
                provider=provider,
                language=language,
                api_key=key,
            )
            return sanitize_transcript((text or "").strip())
        except Exception:
            logger.exception("[voice] STT failed provider=%s", provider)
            return None
    except Exception:
        logger.exception("[voice] STT failed provider=%s", provider)
        return None


async def transcribe_inbound_message(
    msg: IncomingMessage,
    *,
    slack_token: str = "",
    api_key: str | None = None,
) -> IncomingMessage:
    """Telegram-depth STT path for Discord/Slack (and any attachment-based platform).

    - Asks the sender's "Images and voice" first (:func:`voice_refusal`):
      with it off the audio is taken off the message, nothing is downloaded
      or transcribed, and ``VOICE_OFF`` carries what the sender is told --
      the adapter tells them and does not hand the message on
    - Respects ``voice.enabled``
    - Downloads with size caps
    - Transcribes with language + provider from ConfigStore
    - Tags ``voice_transcribed``, ``stt_provider``, ``stt_language``, byte size
    - Never drops the turn on STT failure
    """
    audio = find_audio_attachment(msg)
    if audio is None:
        return msg
    meta_in = msg.context_metadata or {}
    # The parsers' "[audio]" stands for no words: it says no language.
    said = "" if (msg.text or "").strip() == f"[{msg.attachments[0].kind}]" else msg.text
    refused = await voice_refused(msg.platform, meta_in.get("user_id"), said)
    if refused:
        msg.attachments = [a for a in msg.attachments if a is not audio]
        msg.context_metadata = {**meta_in, VOICE_OFF: refused}
        return msg

    cfg = await asyncio.to_thread(live_voice_settings)
    if not cfg.get("enabled"):
        return msg

    try:
        data = await download_audio_bytes(
            data=audio.data,
            url=audio.url,
            slack_token=slack_token,
        )
        if not data:
            return msg

        filename = audio.filename or "voice.ogg"
        transcript = await transcribe_audio(
            data, api_key=api_key, filename=filename
        )
        if transcript:
            # Prefer transcript; keep original text as caption if non-empty
            caption = (msg.text or "").strip()
            if caption and not caption.startswith("["):
                msg.text = f"{transcript}\n\n(caption: {caption})"
            else:
                msg.text = transcript
            meta = dict(msg.context_metadata or {})
            meta["voice_transcribed"] = True
            meta["stt_provider"] = str(cfg["stt_provider"])
            meta["stt_language"] = str(cfg["stt_language"])
            meta["voice_bytes"] = len(data)
            meta["voice_filename"] = filename
            msg.context_metadata = meta
            logger.info(
                "[voice] transcribed %d bytes platform=%s channel=%s",
                len(data),
                msg.platform,
                meta.get("channel_id"),
            )
    except Exception as exc:  # noqa: BLE001 — never drop a turn over STT
        logger.warning(
            "[voice] transcription failed platform=%s: %s",
            msg.platform,
            type(exc).__name__,
        )
    return msg


def prepare_tts_text(text: str) -> str:
    """Strip markdown/HTML for clean TTS input (Telegram parity)."""
    if not text:
        return ""
    clean = re.sub(r"```.*?```", "", text, flags=re.DOTALL)  # code blocks
    clean = re.sub(r"`[^`]*`", "", clean)  # inline code
    clean = re.sub(r"[*_~]+", "", clean)  # bold/italic/strike
    # Neither a tag nor a link holds its own opener: from every "<" or "[" the
    # old patterns read the rest of the reply (quadratic; Sonar S8786, 2026-11-16).
    clean = re.sub(r"<[^<>]+>", "", clean)  # HTML tags
    clean = re.sub(r"\[([^\][]+)\]\([^)[]+\)", r"\1", clean)  # markdown links
    clean = re.sub(r"\s+", " ", clean).strip()
    # Cap spoken length for UX
    if len(clean) > 2500:
        clean = clean[:2500] + "…"
    return clean


async def synthesize_speech(text: str, *, require_tts_reply: bool = False) -> bytes | None:
    """Synthesize text to audio bytes via the configured TTS provider.

    Args:
        text: Spoken content (markdown stripped).
        require_tts_reply: When True, also require ``voice.tts_reply`` (platform
            auto-replies). Web UI explicit TTS can pass False (enabled only).
    """
    from kazma_core.voice.tts import synthesize

    cfg = await asyncio.to_thread(live_voice_settings)
    if not cfg.get("enabled"):
        return None
    if require_tts_reply and not cfg.get("tts_reply", True):
        return None
    clean = prepare_tts_text(text)
    if not clean:
        return None
    try:
        audio = await synthesize(
            clean,
            provider=str(cfg["tts_provider"]),
            voice=str(cfg["tts_voice"]),
            output_format=str(cfg["tts_output_format"]),
        )
        if audio:
            logger.info(
                "[voice] TTS ok provider=%s format=%s (%d bytes)",
                cfg["tts_provider"],
                cfg["tts_output_format"],
                len(audio),
            )
        return audio
    except Exception:
        logger.exception("[voice] TTS failed")
        return None
