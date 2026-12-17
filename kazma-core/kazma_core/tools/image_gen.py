"""Image generation tool — multi-provider AI image generation.

Backends are selected via the router in ``image_backends/router.py``:

* ``pollinations`` (default, keyless) — https://pollinations.ai
* ``dall-e``   — OpenAI's GPT Image (``image_backends.dall_e.MODEL``; needs OPENAI_API_KEY)
* ``flux``     — Flux via FAL.ai (needs FAL_KEY)

A backend whose service is gone (``router.RETIRED_BACKENDS``: Stability AI
since 2026-12-10) is said, never called.

``provider="auto"`` picks the first credentialed backend, else pollinations.
Images are saved to kazma-data/images/ and the file path is returned.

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

__all__ = ["DEFAULT_HEIGHT", "DEFAULT_WIDTH", "IMAGE_DIR", "MAX_HEIGHT", "MAX_PROMPT_CHARS", "MAX_WIDTH", "MIN_DIMENSION", "generate_image"]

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

    # ── Save to disk ────────────────────────────────────────────────
    timestamp = int(time.time())
    slug = _slugify(prompt)
    ext = "png"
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
    # A backend that makes only some sizes says which one it made.
    made = getattr(type(backend), "size_for", None)
    made_w, made_h = made(width, height) if callable(made) else (width, height)
    result = (
        f"Image generated successfully.\n"
        f"  Description: {desc}\n"
        f"  Provider:    {chosen}\n"
        f"  Dimensions:  {made_w}x{made_h}\n"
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
