"""Text-to-Speech (TTS) provider abstraction and implementations.

All providers follow the same contract::

    async def synthesize(text: str, *, voice: str = "default",
                         api_key: str | None = None,
                         output_format: str = "mp3") -> bytes | None

Providers are registered via ``register_tts_provider()`` and discovered
via ``get_tts_provider()`` / ``list_tts_providers()``.

Supported providers:
- ``edgetts``   — EdgeTTS / Microsoft Neural TTS (free, no API key)
- ``openai``    — OpenAI TTS API (cloud)
- ``nvidia``    — NVIDIA NIM TTS (cloud API)
- ``kokoro``    — Kokoro neural TTS (local)
- ``coqui``     — Coqui TTS (local)

Streaming: :func:`synthesize_stream` yields audio bytes as the provider
produces them (EdgeTTS only — every other provider synthesizes a complete
clip and yields it as one chunk). Callers wanting low first-audio latency
without a streaming provider should chunk the TEXT into sentences via
:func:`split_sentences` and synthesize per sentence — each sentence clip
is a complete, independently decodable audio file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from collections.abc import AsyncIterator
from typing import Any, Protocol, runtime_checkable

import httpx
from kazma_core.http_tls import shared_ssl_context

__all__ = [
    "AUTO_VOICE",
    "OPENAI_TTS_MODEL",
    "TTSError",
    "TTSProvider",
    "detect_script",
    "get_tts_provider",
    "get_last_error",
    "get_replaced_provider",
    "list_tts_providers",
    "pick_voice_for_text",
    "register_tts_provider",
    "split_sentences",
    "stopped_tts_providers",
    "synthesize",
    "synthesize_stream",
    "tts_provider_instead",
]

logger = logging.getLogger(__name__)

#: Ask for a voice that matches the text instead of pinning one.
AUTO_VOICE = "auto"

#: Per-provider voice for each script we can detect. Only providers whose
#: voice names are locale-specific appear here: OpenAI's ``alloy``/``nova``
#: and Kokoro's voices are multilingual, so re-picking one by script would
#: change the speaker for no benefit.
_VOICE_BY_SCRIPT: dict[str, dict[str, str]] = {
    "edgetts": {
        "arabic": "ar-SA-HamedNeural",
        "latin": "en-US-AriaNeural",
    },
}

#: Arabic block, Arabic Supplement, Extended-A, and the Presentation Forms
#: that Word and PDF extraction leave behind.
_ARABIC_RANGES = (
    (0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF),
    (0xFB50, 0xFDFF), (0xFE70, 0xFEFF),
)


def detect_script(text: str) -> str:
    """``"arabic"``, ``"latin"``, or ``"unknown"`` for *text*.

    Counts letters only. Digits, punctuation and whitespace are ignored
    because they are script-neutral and would otherwise decide the answer
    for exactly the content that made this necessary: a reply that is mostly
    commit hashes, byte counts and table dashes, with a few words of prose.

    Arabic wins on presence rather than majority. A sentence of Arabic with
    an English product name in it is Arabic text; read in an English voice
    the Arabic is unintelligible, whereas Latin words in an Arabic voice are
    merely accented. The failure modes are not symmetric, so the threshold
    is not 50%.
    """
    if not text:
        return "unknown"
    arabic = latin = 0
    for ch in text:
        if not ch.isalpha():
            continue
        cp = ord(ch)
        if any(lo <= cp <= hi for lo, hi in _ARABIC_RANGES):
            arabic += 1
        elif cp < 0x0250:  # Latin, Latin-1 Supplement, Extended-A/B
            latin += 1
    total = arabic + latin
    if total == 0:
        return "unknown"
    if arabic and arabic * 100 >= total * 15:
        return "arabic"
    return "latin" if latin else "unknown"


def pick_voice_for_text(
    text: str,
    configured: str | None,
    provider: str,
    overrides: dict[str, str] | None = None,
) -> str:
    """Resolve the voice to synthesize *text* with.

    An explicit voice always wins — an operator who typed a voice name meant
    it. Only ``auto``, ``default``, empty and ``none`` delegate to the text.

    *overrides* maps a script name (``"arabic"`` / ``"latin"``) to the voice
    the operator chose for it in Settings, so "Arabic replies in this voice,
    English replies in that one" is expressible. Anything missing falls back
    to the built-in default for that script.

    Live, 2026-09-17: ``voice.tts_voice`` was pinned to ``ar-SA-HamedNeural``
    and the route applied it to every reply, so English answers full of git
    SHAs were read aloud in Arabic, letter by letter, for several minutes.
    """
    pinned = (configured or "").strip()
    if pinned and pinned.lower() not in {AUTO_VOICE, "default", "none"}:
        return pinned

    table = _VOICE_BY_SCRIPT.get((provider or "").strip().lower())
    if not table:
        # Provider's voices are not locale-named; let it use its own default.
        return "default"
    script = detect_script(text)
    if overrides:
        chosen = str(overrides.get(script) or "").strip()
        if chosen and chosen.lower() not in {AUTO_VOICE, "default", "none"}:
            return chosen
    return table.get(script) or table["latin"]


class TTSError(Exception):
    """Raised by a TTS provider when synthesis cannot proceed.

    Carries a ``hint`` (install/fix guidance shown to the operator) and an
    ``is_config`` flag distinguishing a misconfiguration / missing dependency
    (HTTP callers should map this to **503 Service Unavailable**) from a
    transient runtime failure (map to **502 Bad Gateway**).
    """

    def __init__(self, message: str, *, hint: str = "", is_config: bool = False) -> None:
        super().__init__(message)
        self.hint = hint
        self.is_config = is_config


# Last error recorded by ``synthesize`` for the current thread/task. HTTP/WS
# handlers inspect this (when synthesize returns None) to surface an accurate
# status code + install hint instead of a generic 502. ContextVar propagates
# across ``await`` points within one asyncio task and is copied into child
# tasks created in the same context.
from contextvars import ContextVar  # noqa: E402

_last_error: ContextVar[TTSError | None] = ContextVar("kazma_tts_last_error", default=None)
#: The provider asked for and the one that read aloud instead, for this task.
_replaced: ContextVar[tuple[str, str] | None] = ContextVar("kazma_tts_replaced", default=None)


def get_last_error() -> TTSError | None:
    """Return the most recent TTS error recorded for this task, if any."""
    return _last_error.get()


def get_replaced_provider() -> tuple[str, str] | None:
    """``(asked, instead)`` when the last synthesis of this task was read by
    another provider because the maker of the one asked for stopped it."""
    return _replaced.get()


def _get_provider_api_key_from_db(provider_name: str) -> str | None:
    """Fallback helper to fetch API key from unified providers database."""
    try:
        from kazma_core.config_store import get_config_store
        from kazma_core.model_registry import ModelRegistry
        registry = ModelRegistry(get_config_store())
        entry = registry.get_provider(provider_name)
        if entry and entry.get("api_key"):
            return str(entry["api_key"])
    except Exception:
        pass
    return None



# ── Provider protocol ──────────────────────────────────────────────────


@runtime_checkable
class TTSProvider(Protocol):
    """Any callable that synthesizes text to audio bytes."""

    async def __call__(
        self,
        text: str,
        *,
        voice: str = "default",
        api_key: str | None = None,
        output_format: str = "mp3",
    ) -> bytes | None: ...


# ── Provider registry ──────────────────────────────────────────────────

_providers: dict[str, TTSProvider] = {}


def register_tts_provider(name: str, provider: TTSProvider) -> None:
    """Register a TTS provider by name."""
    _providers[name] = provider
    logger.debug("[TTS] Registered provider: %s", name)


def get_tts_provider(name: str) -> TTSProvider | None:
    """Return the named provider, or None."""
    return _providers.get(name)


def list_tts_providers() -> list[str]:
    """The providers offered: every registered one but those whose maker
    stopped them (:func:`stopped_tts_providers`). No I/O."""
    stopped = stopped_tts_providers()
    return sorted(name for name in _providers if name not in stopped)


def stopped_tts_providers() -> frozenset[str]:
    """The providers whose maker stopped them: never offered, and one still
    saved reads aloud through :func:`tts_provider_instead`. No I/O."""
    return frozenset({"openai"}) if _openai_tts_stopped() else frozenset()


#: The providers that read aloud instead of a stopped one, in order: the
#: first the install has. Edge TTS needs no key.
_INSTEAD_ORDER = ("edgetts", "kokoro", "coqui", "nvidia")
#: The package each local provider needs.
_INSTEAD_PACKAGES = {"edgetts": "edge_tts", "kokoro": "kokoro", "coqui": "TTS"}
#: The replacements already written to the log, said once a process.
_said_replaced: set[tuple[str, str]] = set()


def tts_provider_instead(provider: str) -> str:
    """The provider that reads aloud for *provider*: itself while its maker
    serves it, else the first of :data:`_INSTEAD_ORDER` the install has (its
    package installed; NVIDIA with a key), else Edge TTS, which then says how
    to install it. Looks for packages and a key: call it off the loop."""
    if provider not in stopped_tts_providers():
        return provider
    import importlib.util

    for name in _INSTEAD_ORDER:
        package = _INSTEAD_PACKAGES.get(name)
        if package and importlib.util.find_spec(package) is not None:
            return name
        if name == "nvidia" and (os.environ.get("NVIDIA_API_KEY") or os.environ.get("NGC_API_KEY")
                                 or _get_provider_api_key_from_db("nvidia")):
            return name
    return "edgetts"


async def _speaker_for(provider: str, text: str, voice: str) -> tuple[str, str]:
    """The provider and voice that read *text*: a stopped provider hands over
    to :func:`tts_provider_instead`, with that provider's voice for the text
    (a stopped provider's voice names are its own)."""
    if provider not in stopped_tts_providers():
        return provider, voice
    instead = await asyncio.to_thread(tts_provider_instead, provider)
    _replaced.set((provider, instead))
    if (provider, instead) not in _said_replaced:
        _said_replaced.add((provider, instead))
        logger.warning("[TTS] %s no longer serves its speech models; replies are read with %s. "
                       "Choose a speech provider on Settings -> Voice.", provider, instead)
    return instead, pick_voice_for_text(text, AUTO_VOICE, instead)


# ── High-level API ─────────────────────────────────────────────────────


async def synthesize(
    text: str,
    *,
    provider: str = "edgetts",
    voice: str = "default",
    api_key: str | None = None,
    output_format: str = "mp3",
) -> bytes | None:
    """Synthesize text to audio using the named provider.

    Falls back to ``edgetts`` if the named provider is not registered.

    Returns ``None`` on failure (back-compat). When a provider raises
    :class:`TTSError`, the reason is recorded and retrievable via
    :func:`get_last_error` so HTTP/WS handlers can emit an accurate status
    code + install hint (503 config vs 502 runtime) instead of a bare 502.
    """
    # Reset per-call so a stale error from a previous call doesn't leak.
    _last_error.set(None)
    _replaced.set(None)
    provider, voice = await _speaker_for(provider, text, voice)
    p = get_tts_provider(provider)
    if p is None:
        logger.warning("[TTS] Unknown provider '%s' — falling back to edgetts", provider)
        p = get_tts_provider("edgetts")
    if p is None:
        err = TTSError(
            f"No TTS providers registered (provider '{provider}' unknown)",
            hint="Register a TTS provider, e.g. pip install edge-tts",
            is_config=True,
        )
        _last_error.set(err)
        logger.error("[TTS] %s", err)
        return None
    try:
        return await p(text, voice=voice, api_key=api_key, output_format=output_format)
    except TTSError as err:
        _last_error.set(err)
        if err.is_config:
            logger.error("[TTS/%s] %s", provider, err)
        else:
            logger.exception("[TTS/%s] %s", provider, err)
        return None
    except Exception as err:  # provider didn't raise TTSError
        wrapped = TTSError(str(err) or "TTS synthesis failed")
        _last_error.set(wrapped)
        logger.exception("[TTS/%s] Failed", provider)
        return None


async def synthesize_stream(
    text: str,
    *,
    provider: str = "edgetts",
    voice: str = "default",
    api_key: str | None = None,
    output_format: str = "mp3",
) -> AsyncIterator[bytes]:
    """Yield synthesized audio as the provider produces it.

    Only EdgeTTS has a native streaming transport — its chunks are yielded
    incrementally. Every other provider synthesizes the full clip and yields
    it as a single chunk; callers wanting earlier audio with those providers
    must chunk the TEXT (see :func:`split_sentences`) instead of pretending
    a completed buffer is a stream.

    Raises :class:`TTSError` on config failures (missing dependency/key).
    """
    _replaced.set(None)
    provider, voice = await _speaker_for(provider, text, voice)
    replaced = _replaced.get()
    name = provider if get_tts_provider(provider) is not None else "edgetts"
    if name == "edgetts":
        try:
            import edge_tts  # type: ignore[import-untyped]
        except ImportError:
            raise TTSError(
                "edge-tts is not installed",
                hint="pip install edge-tts",
                is_config=True,
            )
        resolved = "en-US-AriaNeural" if voice == "default" else voice
        communicate = edge_tts.Communicate(text, resolved)
        got_any = False
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                got_any = True
                yield chunk["data"]
        if not got_any:
            logger.warning("[TTS/edgetts] stream produced no audio (voice=%s)", resolved)
        return
    audio = await synthesize(
        text, provider=name, voice=voice, api_key=api_key, output_format=output_format
    )
    _replaced.set(replaced)
    if audio:
        yield audio


# Sentence terminators for :func:`split_sentences`: EN punctuation, the
# fullwidth variants, and the Arabic question mark.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.?!？！؟])\s+|\n+")


def split_sentences(text: str) -> list[str]:
    """Split text into speakable sentence units.

    Splits after ``. ? !`` (plus fullwidth ``！`` and Arabic ``؟``) on
    following whitespace, and on any newline (markdown lists / headings
    speak as separate clips). Terminators stay with their sentence so TTS
    prosody is preserved. Never splits mid-sentence.
    """
    if not text or not text.strip():
        return []
    parts = _SENTENCE_SPLIT_RE.split(text.strip())
    return [p.strip() for p in parts if p and p.strip()]


# ── Built-in providers ─────────────────────────────────────────────────


def _edgetts_provider() -> TTSProvider:
    """EdgeTTS provider — free Microsoft Neural TTS.

    No API key required. Supports many languages and voices.
    Install: ``pip install edge-tts``
    """

    async def _synthesize(
        text: str,
        *,
        voice: str = "default",
        api_key: str | None = None,
        output_format: str = "mp3",
    ) -> bytes | None:
        try:
            import edge_tts  # type: ignore[import-untyped]
        except ImportError:
            raise TTSError(
                "edge-tts is not installed",
                hint="pip install edge-tts",
                is_config=True,
            )
        if voice == "default":
            voice = "en-US-AriaNeural"
        try:
            communicate = edge_tts.Communicate(text, voice)
            audio_data = b""
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio_data += chunk["data"]
            if audio_data:
                logger.info(
                    "[TTS/edgetts] Synthesized %d bytes (voice=%s)",
                    len(audio_data),
                    voice,
                )
            return audio_data or None
        except Exception as err:
            raise TTSError(str(err) or "edge-tts synthesis failed") from err

    return _synthesize


#: OpenAI's speech model. OpenAI stops every model of its speech endpoint
#: (``tts-1``, ``tts-1-hd``, ``gpt-4o-mini-tts``) on 2027-01-06 and names a
#: Realtime model as the way on, which Kazma's voice does not use (a Realtime
#: session runs its own tool loop; ``tests/test_static_gates.py`` 2g).
OPENAI_TTS_MODEL = "tts-1"


def _openai_tts_stopped() -> bool:
    """Whether OpenAI no longer serves :data:`OPENAI_TTS_MODEL` (Kazma's
    price list; no I/O)."""
    from kazma_core.model_details import stopped_models

    return bool(stopped_models({"name": "openai"}, [OPENAI_TTS_MODEL]))


def _openai_tts_provider() -> TTSProvider:
    """OpenAI TTS API provider.

    Supports: alloy, echo, fable, onyx, nova, shimmer voices.
    """

    async def _synthesize(
        text: str,
        *,
        voice: str = "default",
        api_key: str | None = None,
        output_format: str = "mp3",
    ) -> bytes | None:
        if _openai_tts_stopped():
            raise TTSError(
                f"OpenAI no longer serves its speech model {OPENAI_TTS_MODEL}",
                hint="Choose another speech provider on Settings -> Voice (Edge TTS needs no key)",
                is_config=True,
            )
        key = api_key or os.environ.get("OPENAI_API_KEY") or _get_provider_api_key_from_db("openai")
        if not key:
            raise TTSError(
                "OpenAI API key not configured",
                hint="Set OPENAI_API_KEY or configure the openai provider in Settings",
                is_config=True,
            )
        if voice == "default":
            voice = "alloy"
        # OpenAI TTS output formats: mp3, opus, aac, flac, wav, pcm
        resp_format = output_format if output_format in ("mp3", "opus", "aac", "flac", "wav", "pcm") else "mp3"
        try:
            async with httpx.AsyncClient(timeout=60.0, verify=shared_ssl_context()) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/audio/speech",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": OPENAI_TTS_MODEL,
                        "input": text,
                        "voice": voice,
                        "response_format": resp_format,
                    },
                )
                resp.raise_for_status()
                audio = resp.content
                if audio:
                    logger.info("[TTS/openai] Synthesized %d bytes (voice=%s)", len(audio), voice)
                return audio or None
        except Exception as err:
            raise TTSError(str(err) or "OpenAI TTS request failed") from err

    return _synthesize


def _nvidia_tts_provider() -> TTSProvider:
    """NVIDIA NIM TTS cloud API provider.

    Uses the hosted NVIDIA TTS endpoint (Magpie TTS Multilingual).
    Requires an NGC API key.
    """

    async def _synthesize(
        text: str,
        *,
        voice: str = "default",
        api_key: str | None = None,
        output_format: str = "mp3",
    ) -> bytes | None:
        key = (
            api_key
            or os.environ.get("NVIDIA_API_KEY")
            or os.environ.get("NGC_API_KEY")
            or _get_provider_api_key_from_db("nvidia")
        )
        if not key:
            raise TTSError(
                "NVIDIA/NGC API key not configured",
                hint="Set NVIDIA_API_KEY (or NGC_API_KEY)",
                is_config=True,
            )
        if voice == "default":
            voice = "Magpie-Multilingual.EN-US.Aria"
        base_url = os.environ.get(
            "NVIDIA_TTS_URL",
            "https://ai.api.nvidia.com/v1/tts",
        )
        try:
            async with httpx.AsyncClient(timeout=60.0, verify=shared_ssl_context()) as client:
                resp = await client.post(
                    f"{base_url}/speech",
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                        "Accept": "audio/wav",
                    },
                    json={
                        "model": "magpie-tts-multilingual",
                        "text": text,
                        "voice": voice,
                    },
                )
                resp.raise_for_status()
                audio = resp.content
                if audio:
                    logger.info("[TTS/nvidia] Synthesized %d bytes (voice=%s)", len(audio), voice)
                return audio or None
        except Exception as err:
            raise TTSError(str(err) or "NVIDIA TTS request failed") from err

    return _synthesize


def _missing_package(exc: ModuleNotFoundError, packages: tuple[str, ...]) -> bool:
    """True when *exc* says one of *packages* is not installed (not some other
    import failing inside an installed package)."""
    return (exc.name or "").split(".")[0] in packages


#: Loaded Coqui models, kept for the life of the process: a load reads the
#: model from disk and takes seconds (audit 2026-10-26 AUD-036 -- it ran on
#: every synthesis, on the event loop).
_coqui_models: dict[str, Any] = {}
_coqui_lock = threading.Lock()


def _coqui_model(model_class: Any) -> Any:
    """The cached Coqui model, loaded once (blocking: call in a thread)."""
    with _coqui_lock:
        model = _coqui_models.get("default")
        if model is None:
            model = model_class()
            _coqui_models["default"] = model
        return model


def _kokoro_provider() -> TTSProvider:
    """Kokoro neural TTS provider — local, high quality.

    Requires ``pip install kokoro>=0.8`` and ``soundfile``.
    Runs the model in-process (no server needed): the import and the
    synthesis block for seconds, so both run in a worker thread (audit
    2026-10-26 AUD-036: they ran inside the ``async def``).
    """

    async def _synthesize(
        text: str,
        *,
        voice: str = "default",
        api_key: str | None = None,
        output_format: str = "mp3",
    ) -> bytes | None:
        if voice == "default":
            voice = "af_sarah"

        def _run() -> bytes:
            import io

            import kokoro  # type: ignore[import-untyped]
            import soundfile as sf  # type: ignore[import-untyped]

            # Kokoro returns (audio_numpy, sample_rate). NOTE (audit
            # 2026-10-26 AUD-036): this module-level ``create`` call is kept
            # as it was. kokoro is not installed where this was fixed, so its
            # API could not be checked; the audit says ``kokoro>=0.8``
            # exposes a pipeline instead (needs runtime verification).
            audio, sr = kokoro.create(text, voice=voice)
            buf = io.BytesIO()
            sf.write(buf, audio, sr, format="WAV")
            return buf.getvalue()

        try:
            audio_bytes = await asyncio.to_thread(_run)
        except ModuleNotFoundError as err:
            if not _missing_package(err, ("kokoro", "soundfile")):
                raise TTSError(str(err) or "kokoro synthesis failed") from err
            raise TTSError(
                "kokoro / soundfile not installed",
                hint="pip install 'kokoro>=0.8' soundfile",
                is_config=True,
            ) from err
        except Exception as err:
            raise TTSError(str(err) or "kokoro synthesis failed") from err
        if audio_bytes:
            logger.info("[TTS/kokoro] Synthesized %d bytes (voice=%s)", len(audio_bytes), voice)
        return audio_bytes or None

    return _synthesize


def _coqui_provider() -> TTSProvider:
    """Coqui TTS provider — local neural TTS.

    Requires ``pip install TTS``. The model is loaded once and every load or
    synthesis runs in a worker thread (audit 2026-10-26 AUD-036).
    """

    async def _synthesize(
        text: str,
        *,
        voice: str = "default",
        api_key: str | None = None,
        output_format: str = "mp3",
    ) -> bytes | None:
        def _run() -> bytes:
            import io

            import soundfile as sf  # type: ignore[import-untyped]

            # ``TTS`` is a class in ``TTS.api``, not a module: the old
            # ``import TTS.api.TTS as coqui_tts`` always raised ImportError,
            # so this provider answered "not installed" even when it was
            # (audit 2026-10-26 AUD-036). The calls on the model are kept as
            # they were (Coqui is not installed where this was fixed).
            from TTS.api import TTS as CoquiTTS  # type: ignore[import-untyped]

            wav = _coqui_model(CoquiTTS).tts(text)
            buf = io.BytesIO()
            sf.write(buf, wav, 22050, format="WAV")
            return buf.getvalue()

        try:
            audio_bytes = await asyncio.to_thread(_run)
        except ModuleNotFoundError as err:
            if not _missing_package(err, ("TTS", "soundfile")):
                raise TTSError(str(err) or "Coqui TTS failed") from err
            raise TTSError(
                "Coqui TTS / soundfile not installed",
                hint="pip install TTS soundfile",
                is_config=True,
            ) from err
        except Exception as err:
            raise TTSError(str(err) or "Coqui TTS failed") from err
        if audio_bytes:
            logger.info("[TTS/coqui] Synthesized %d bytes", len(audio_bytes))
        return audio_bytes or None

    return _synthesize


# ── Auto-register built-in providers ───────────────────────────────────

register_tts_provider("edgetts", _edgetts_provider())
register_tts_provider("openai", _openai_tts_provider())
register_tts_provider("nvidia", _nvidia_tts_provider())
register_tts_provider("kokoro", _kokoro_provider())
register_tts_provider("coqui", _coqui_provider())
