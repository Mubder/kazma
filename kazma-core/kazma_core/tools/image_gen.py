"""Image generation tool — multi-provider AI image generation.

Backends are selected via the router in ``image_backends/router.py``:

* ``pollinations`` (default, keyless) — https://pollinations.ai
* ``dall-e``   — OpenAI's GPT Image (``image_backends.dall_e.MODEL``; needs OPENAI_API_KEY)
* ``flux``     — Flux via FAL.ai (needs FAL_KEY)

A backend whose service is gone (``router.RETIRED_BACKENDS``: Stability AI
since 2026-12-10) is said, never called.

``provider="auto"`` picks the first credentialed backend, else pollinations.
Images are saved to kazma-data/images/ under the extension of the format the
backend really sent, and the answer gives the format and size read from the
picture's own bytes (``picture_facts``) with the file path.

Usage:
    from kazma_core.tools.image_gen import generate_image
    result = await generate_image("a cat wearing sunglasses", width=512, height=512)
    result = await generate_image("a sunset", provider="dall-e")
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["DEFAULT_HEIGHT", "DEFAULT_WIDTH", "IMAGE_DIR", "MAX_HEIGHT", "MAX_PROMPT_CHARS", "MAX_WIDTH", "MIN_DIMENSION", "generate_image",
           "picture_facts"]

# ── Constants ──────────────────────────────────────────────────────────

MAX_PROMPT_CHARS = 1000
#: The largest edge asked for: OpenAI's GPT Image makes 1536x1024 and
#: 1024x1536 at most (DALL-E 3's 1792 went with it).
MAX_WIDTH = 1536
MAX_HEIGHT = 1536
MIN_DIMENSION = 64
DEFAULT_WIDTH = 1024
DEFAULT_HEIGHT = 1024
from kazma_core.paths import data_dir as _data_dir

#: Resolved via paths so KAZMA_DATA_DIR is honoured.
IMAGE_DIR = _data_dir() / "images"


def _slugify(text: str, max_len: int = 60) -> str:
    """Create a filesystem-safe slug from prompt text."""
    slug = text.lower().strip()
    # Keep only alphanumeric, spaces, hyphens
    slug = re.sub(r"[^a-z0-9\s-]", "", slug)
    # Collapse whitespace and hyphens
    slug = re.sub(r"[\s-]+", "-", slug)
    # Strip leading/trailing hyphens
    slug = slug.strip("-")
    if not slug:
        slug = "image"
    return slug[:max_len]


def _validate_dimensions(width: int, height: int) -> str | None:
    """Validate width/height. Returns error string or None if valid."""
    if not isinstance(width, int) or not isinstance(height, int):
        return f"Error: width and height must be integers, got {type(width).__name__}/{type(height).__name__}"
    if width < MIN_DIMENSION or height < MIN_DIMENSION:
        return f"Error: Dimensions must be at least {MIN_DIMENSION}x{MIN_DIMENSION}, got {width}x{height}"
    if width > MAX_WIDTH:
        return f"Error: Width exceeds maximum of {MAX_WIDTH}, got {width}"
    if height > MAX_HEIGHT:
        return f"Error: Height exceeds maximum of {MAX_HEIGHT}, got {height}"
    return None


#: Each picture format the tool saves: its name and its file extension.
_FORMATS = {"png": ("PNG", "png"), "jpeg": ("JPEG", "jpg"), "gif": ("GIF", "gif"), "webp": ("WebP", "webp")}

#: JPEG's start-of-frame markers: the frame header holds the size.
_JPEG_FRAMES = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from a JPEG's frame header, walking its segments
    (each step moves forward: linear in the bytes)."""
    i = 2
    while i + 9 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # markers with no length
            i += 2
            continue
        if marker in (0xD9, 0xDA):  # end of image, start of scan: no frame
            return None
        if marker in _JPEG_FRAMES:
            height = int.from_bytes(data[i + 5:i + 7], "big")
            width = int.from_bytes(data[i + 7:i + 9], "big")
            return (width, height) if width and height else None
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
    return None


def picture_facts(data: bytes) -> tuple[str, tuple[int, int] | None] | None:
    """The format of the picture in *data* (a key of ``_FORMATS``) and its
    width and height, read from the picture's own header -- None for the
    size when the header does not say, and None in all for bytes that are
    not a PNG, JPEG, GIF or WebP picture.

    What the backend was asked for is not what it made: on live pollinations
    answered a 1024x1024 request with a 768x768 JPEG, and the tool said
    "Dimensions: 1024x1024" and saved it as ``.png`` (2026-12-18)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        if data[12:16] == b"IHDR" and len(data) >= 24:
            size = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
            return "png", size if all(size) else None
        return "png", None
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg", _jpeg_size(data)
    if data[:6] in (b"GIF87a", b"GIF89a"):
        size = int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        return "gif", size if len(data) >= 10 and all(size) else None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", _webp_size(data)
    return None


def _friendly_error(exc: Exception) -> str:
    """Map low-level exceptions to user-friendly messages."""
    exc_name = type(exc).__name__
    if "ConnectError" in exc_name:
        return "Error: Could not connect to the image provider. Check your internet connection."
    if "TimeoutException" in exc_name:
        return "Error: Image generation request timed out."
    if "HTTPStatusError" in exc_name:
        status = getattr(exc, "response", None)
        code = getattr(status, "status_code", "unknown")
        return f"Error: Image generation server returned HTTP {code}."
    if isinstance(exc, OSError):
        return f"Error: Network or file error — {exc}"
    return f"Error: Image generation failed — {exc}"


async def generate_image(
    prompt: str,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    *,
    provider: str = "auto",
    description: str | None = None,
) -> str:
    """Generate an AI image and save it locally.

    Args:
        prompt:      Text description of the image to generate (max 1000 chars).
        width:       Image width in pixels (64–1536, default 1024).
        height:      Image height in pixels (64–1536, default 1024).
        provider:    Image backend — ``"auto"`` (first credentialed),
                     ``"pollinations"`` (keyless default), ``"dall-e"``
                     (OpenAI), or ``"flux"``.
        description: Optional human-readable label for what was generated.
                     If omitted, derived from the prompt.

    Returns:
        Success message with file path and description, or a friendly error.
    """
    # ── Validate prompt ─────────────────────────────────────────────
    if not prompt or not prompt.strip():
        return "Error: No prompt provided. Please describe the image you want to generate."

    prompt = prompt.strip()

    if len(prompt) > MAX_PROMPT_CHARS:
        return f"Error: Prompt too long ({len(prompt)} chars). Maximum is {MAX_PROMPT_CHARS}."

    # ── Validate dimensions ─────────────────────────────────────────
    dim_error = _validate_dimensions(width, height)
    if dim_error:
        return dim_error

    # ── Determine description ───────────────────────────────────────
    desc = description if description else prompt[:120]

    # ── A turn on the person's own key only (Spaces S2-04) ──────────
    # A paid backend asked by name would use the install's key: refused
    # before anything is made (the card's preflight refuses it first).
    from kazma_core.spaces.install_paid import own_key_refusal

    refused = own_key_refusal("generate_image", {"provider": provider})
    if refused:
        from kazma_core.agent.tool_refusal import RefusedBeforeEffect

        raise RefusedBeforeEffect(refused)

    # ── Resolve backend ─────────────────────────────────────────────
    try:
        from kazma_core.tools.image_backends.router import RETIRED_BACKENDS, get_backend, resolve_provider

        retired = RETIRED_BACKENDS.get(resolve_provider(provider))
        if retired:
            return f"Error: {retired}. Use 'auto', 'pollinations', 'dall-e' (OpenAI) or 'flux' (FAL)."
        backend = get_backend(provider)
        # The backend that draws: a paid one without its key, or in a turn
        # on the person's own key, hands over to the keyless one.
        drew = getattr(type(backend), "name", "")
        chosen = drew if isinstance(drew, str) and drew else resolve_provider(provider)
    except Exception as exc:  # noqa: BLE001
        return f"Error: Could not initialise image backend — {exc}"

    # ── The space's disk limit (Spaces S2-08) ───────────────────────
    # Asked before the provider is: a space whose folder is at its limit
    # gets no image made that could not be saved.
    from kazma_core.spaces.space_limits import SpaceOverLimit, refuse_write_for_disk

    try:
        await asyncio.to_thread(refuse_write_for_disk, 0)
    except SpaceOverLimit as exc:
        return f"Error: {exc}"

    # ── Generate ────────────────────────────────────────────────────
    try:
        image_bytes = await backend.generate(prompt, width, height)
    except Exception as exc:
        return _friendly_error(exc)

    if not image_bytes:
        return "Error: Image backend returned no image data."

    # ── What the backend made, from its own bytes ───────────────────
    facts = picture_facts(image_bytes)
    if facts is None:
        return ("Error: The image backend's answer is not a picture (PNG, JPEG, GIF or WebP); "
                "nothing was saved.")
    picture_format, measured = facts
    format_name, ext = _FORMATS[picture_format]

    # ── Save to disk ────────────────────────────────────────────────
    timestamp = int(time.time())
    slug = _slugify(prompt)
    filename = f"{timestamp}_{slug}.{ext}"
    from kazma_core.spaces.files import space_folder

    # The bound space's own images (Spaces S1-19); IMAGE_DIR for the owner's
    # space and for an install that does not enforce Spaces.
    image_dir = await asyncio.to_thread(space_folder, "images", install=IMAGE_DIR)
    filepath = image_dir / filename

    try:
        await asyncio.to_thread(filepath.write_bytes, image_bytes)  # off the loop (FA-139)
    except OSError as exc:
        return f"Error: Could not save image to {filepath} — {exc}"

    size_kb = len(image_bytes) / 1024
    if measured is not None:
        made_w, made_h = measured
        dimensions = f"{made_w}x{made_h}"
        if (made_w, made_h) != (width, height):
            dimensions += f" (asked {width}x{height})"
    else:
        # A header that does not say: what the backend says it makes (one
        # that makes only some sizes says which), marked as not measured.
        made = getattr(type(backend), "size_for", None)
        made_w, made_h = made(width, height) if callable(made) else (width, height)
        dimensions = f"{made_w}x{made_h} (not read from the file)"
    result = (
        f"Image generated successfully.\n"
        f"  Description: {desc}\n"
        f"  Provider:    {chosen}\n"
        f"  Format:      {format_name}\n"
        f"  Dimensions:  {dimensions}\n"
        f"  Size:        {size_kb:.1f} KB\n"
        f"  Saved to:    {filepath}"
    )
    return result + await _shown_in_web_chat(filepath)


async def _shown_in_web_chat(filepath: Path) -> str:
    """On a web turn, the line that shows the image in the chat.

    A web chat never displayed a generated image: the agent had to send it,
    and ``send_file`` sent a web chat's files to Telegram (2026-09-28). The
    image is the tool's own output, so sharing it into the chat that asked
    for it needs no second step.
    """
    from kazma_core.chat_files import share_file, web_chat_thread

    thread = web_chat_thread()
    if not thread:
        return ""
    try:
        shared = await asyncio.to_thread(share_file, filepath, thread_id=thread)
    except (OSError, ValueError) as exc:
        logger.warning("[image_gen] could not show the image in the web chat: %s", exc)
        return ""
    # Worded so the model does not also send the file: on live it called
    # send_file after this line was offered, and the user had to approve a
    # send of an image the answer could already show.
    return (
        "\n  Already in this chat -- no send_file needed. The user sees it where "
        f"your answer includes this line, exactly as it is: {shared.markdown()}"
    )
