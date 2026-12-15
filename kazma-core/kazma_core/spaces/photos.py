"""A person's profile photo (the owner's UI note 7, approved 10 Dec).

Uploaded and removed in My account: JPEG, PNG or WebP, at most 5 MB. Kazma
re-encodes it to a small square (:data:`SIZE` px, WebP), which also leaves
behind everything but the pixels -- the location and camera details a photo
file carries. It shows in the header avatar and beside the person's own
messages; in a shared space, co-members see it beside that person's
messages. Without a photo the initial stays.

New data per account, declared in ``store_registry`` (``photos``: the data
dir entry and its space rule). One file per account, named by a hash of the
account id (an id never becomes a path). It goes with the account
(``people.delete_person``), with its personal space's erase, and into that
space's export (``space_data``).

Who may see a photo: :func:`may_see` -- the person, the admin, and the
people who share a space with them. Blocking (files, the identity store,
Pillow): call it off the event loop.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = [
    "MAX_BYTES",
    "PHOTO_DIR_NAME",
    "PhotoRefused",
    "SIZE",
    "may_see",
    "photo_path",
    "photo_version",
    "remove_photo",
    "save_photo",
]

#: The data dir entry (``store_registry.DATA_DIR_ENTRIES``).
PHOTO_DIR_NAME = "photos"
#: The largest upload, in bytes (the owner's spec: 5 MB).
MAX_BYTES = 5 * 1024 * 1024
#: The side of the stored square, in pixels.
SIZE = 256
#: The most pixels a photo may have before it is decoded (a decompression
#: bomb is refused, not resized): 12 megapixels.
MAX_PIXELS = 12_000_000
_DECODER = threading.BoundedSemaphore(1)
#: What an upload may be, as Pillow names the format it read.
FORMATS = frozenset({"JPEG", "PNG", "WEBP"})


class PhotoRefused(ValueError):
    """An upload Kazma does not keep, with a code the page words."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _dir() -> Path:
    from kazma_core.paths import data_dir

    return data_dir() / PHOTO_DIR_NAME


def photo_path(account_id: str) -> Path:
    """Where *account_id*'s photo is kept (it may not exist)."""
    digest = hashlib.sha256(str(account_id).encode("utf-8")).hexdigest()[:32]
    return _dir() / f"{digest}.webp"


def photo_version(account_id: str) -> str:
    """A token that changes when the photo does (for the page's address), or
    '' when there is none."""
    try:
        return str(int(photo_path(account_id).stat().st_mtime_ns // 1_000_000))
    except OSError:
        return ""


def _square(raw: bytes) -> bytes:
    """*raw* as a :data:`SIZE` px WebP square, or :class:`PhotoRefused`."""
    try:
        from PIL import Image, ImageOps, UnidentifiedImageError
    except ImportError as exc:  # the install has no image library
        raise PhotoRefused("photo_unavailable") from exc
    if not _DECODER.acquire(blocking=False):
        raise PhotoRefused("photo_busy")
    try:
        if raw.startswith((b"GIF87a", b"GIF89a")) and raw.endswith(b";"):
            raise PhotoRefused("photo_format")
        with Image.open(io.BytesIO(raw), formats=tuple(FORMATS)) as probe:
            if probe.format not in FORMATS:
                raise PhotoRefused("photo_format")
            width, height = probe.size
            if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
                raise PhotoRefused("photo_too_large")
            # Keep enough pixels on the short side for the square crop.
            scale = min(1.0, SIZE * 2 / min(width, height))
            target = (max(1, round(width * scale)), max(1, round(height * scale)))
            probe.draft("RGB", target)
            probe.thumbnail(target, Image.Resampling.LANCZOS)
            # The camera's turn applied, then only the pixels are kept.
            image = ImageOps.exif_transpose(probe)
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            square = ImageOps.fit(image, (SIZE, SIZE), method=Image.Resampling.LANCZOS)
    except PhotoRefused:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as exc:
        raise PhotoRefused("photo_unreadable") from exc
    finally:
        _DECODER.release()
    out = io.BytesIO()
    # No exif=, no icc_profile=: the stored file carries the pixels alone.
    square.save(out, format="WEBP", quality=85, method=4)
    return out.getvalue()


def save_photo(account_id: str, raw: bytes) -> str:
    """Keep *raw* as *account_id*'s photo; returns its version. Refused
    (:class:`PhotoRefused`) when it is empty, too big, not a JPEG, PNG or
    WebP, or unreadable. Written whole or not at all."""
    if not account_id:
        raise PhotoRefused("no_account")
    if not raw:
        raise PhotoRefused("photo_empty")
    if len(raw) > MAX_BYTES:
        raise PhotoRefused("photo_too_large")
    body = _square(raw)
    target = photo_path(account_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    partial.write_bytes(body)
    os.replace(partial, target)
    logger.info("[photos] photo saved account=%s bytes=%d", account_id, len(body))
    return photo_version(account_id)


def remove_photo(account_id: str) -> bool:
    """Remove *account_id*'s photo; True when there was one."""
    if not account_id:
        return False
    target = photo_path(account_id)
    try:
        target.unlink()
    except FileNotFoundError:
        return False
    logger.info("[photos] photo removed account=%s", account_id)
    return True


def may_see(viewer: str | None, account_id: str, *, admin: bool = False) -> bool:
    """Whether *viewer* may see *account_id*'s photo: the person, the admin,
    and anyone who shares a space with them. An unreadable identity store
    raises (never guessed)."""
    if not viewer or not account_id:
        return False
    if viewer == account_id or admin:
        return True
    from kazma_core.spaces import identity

    theirs = {str(s.get("id")) for s in identity.spaces_of(account_id) if not s.get("erasing_at")}
    return any(str(s.get("id")) in theirs for s in identity.spaces_of(viewer))
