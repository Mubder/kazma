"""The paid OpenAI image option: GPT Image through the Images API
(``v1/images/generations``).

The option keeps the name ``dall-e`` people and settings already use
(``KAZMA_IMAGE_PROVIDER=dall-e``, ``provider="dall-e"``). OpenAI shut DALL-E 3
down on 2026-05-12; every request with it was refused from that day.
"""

from __future__ import annotations

import base64
import os
import re

from kazma_core.http_tls import shared_ssl_context
from kazma_core.tools.image_backends.base import BackendError, fetch_generated_image

#: OpenAI's image model for fast everyday images, read on its image
#: generation guide and model page on 2026-12-17 (GPT-Image-2.6 Flare; its
#: sibling Sunburst is for precise edits). Priced in tokens: $5 per million
#: text input, $30 per million image output.
MODEL = "gpt-image-2.6-flare"

#: The quality Kazma asks for, one of the words the model takes (``low``,
#: ``medium``, ``high``, ``xhigh``, ``max``, ``auto``). Medium has a price per
#: image that is known before the image is made (``auto`` depends on the
#: picture): by OpenAI's calculator, 1,449 image tokens, about $0.043, for
#: 1024x1024, and 1,132, about $0.034, for 1536x1024 or 1024x1536.
QUALITY = "medium"

#: The sizes Kazma asks for: the three OpenAI lists for its GPT Image models,
#: square, landscape and portrait (width, height).
SIZES = ((1024, 1024), (1536, 1024), (1024, 1536))

#: An error code OpenAI sends back: a short name of letters and underscores.
_CODE = re.compile(r"[a-z_]{1,64}")


def size_for(width: int, height: int) -> tuple[int, int]:
    """The size the model makes for a request of *width* x *height*: the one
    of :data:`SIZES` with its shape."""
    if width > height:
        return SIZES[1]
    if height > width:
        return SIZES[2]
    return SIZES[0]


def _refusal(resp: object) -> BackendError:
    """What a refused request tells the person: a prompt the safety system
    stopped is said as such (asking again unchanged is refused again); any
    other refusal by its status and OpenAI's error code. OpenAI's own
    message is not passed on: it is text from outside."""
    status = getattr(resp, "status_code", 0)
    try:
        error = resp.json().get("error") or {}  # type: ignore[attr-defined]
    except (ValueError, AttributeError):
        error = {}
    code = error.get("code") if isinstance(error, dict) else None
    code = code if isinstance(code, str) and _CODE.fullmatch(code) else ""
    if code == "moderation_blocked":
        return BackendError(
            "OpenAI's safety system refused this prompt. Change the prompt; the same one is refused again."
        )
    return BackendError(f"OpenAI refused the image request (HTTP {status}{', ' + code if code else ''}).")


class DallEBackend:
    """OpenAI image generation with :data:`MODEL`."""

    name = "dall-e"

    def __init__(self, api_key: str | None = None, model: str = MODEL) -> None:
        self._api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self._model = model

    size_for = staticmethod(size_for)

    async def generate(self, prompt: str, width: int, height: int) -> bytes:
        if not self._api_key:
            raise BackendError(
                "No OpenAI API key. Set OPENAI_API_KEY or configure the openai provider."
            )
        import httpx

        made = size_for(width, height)
        async with httpx.AsyncClient(
            base_url="https://api.openai.com/v1",
            headers={"Authorization": f"Bearer {self._api_key}"},
            timeout=180.0,
            verify=shared_ssl_context(),
        ) as client:
            # No response_format: GPT image models refuse it and always
            # answer in base64.
            resp = await client.post(
                "/images/generations",
                json={
                    "model": self._model,
                    "prompt": prompt,
                    "n": 1,
                    "size": f"{made[0]}x{made[1]}",
                    "quality": QUALITY,
                    "output_format": "png",
                },
            )
            if resp.status_code >= 400:
                raise _refusal(resp)
            data = resp.json()
        first = (data.get("data") or [{}])[0]
        b64 = first.get("b64_json")
        if b64:
            return base64.b64decode(b64)
        # An answer with an address instead: the image lives on another
        # host than the API, and the key never goes there (the API client
        # sent it to whatever host the answer named until 2026-11-15).
        url = first.get("url")
        if url:
            return await fetch_generated_image(url)
        raise BackendError("OpenAI returned no image data")
