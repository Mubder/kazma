"""Chat attachment endpoints for the Web UI.

Provides:
  POST /api/chat/upload  — accept a media/file upload, persist it under
  ``kazma-data/attachments/``, and return a descriptor the chat client
  attaches to the next ``/api/chat/stream`` turn.
  GET /api/chat/files/{id} — a file the agent shared into a web chat
  (``kazma_core.chat_files``), for the owner of that chat only;
  ``?download=1`` as an attachment, ``?info=1`` its name and size.

The returned descriptor mirrors the :class:`~kazma_gateway.gateway.Attachment`
shape so the SSE handler and the gateway path both consume the same fields.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from kazma_ui.chat_attachments import MAX_UPLOAD_BYTES, store_uploaded_attachment
from kazma_ui.rate_limit import rate_limit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["chat"])

# Coarse classification by MIME prefix.
def _classify(mime: str) -> str:
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    return "file"


def _sniff_mime(data: bytes, declared: str) -> str:
    """Lightweight magic-byte check for common upload types (audit L-13).

    The client-declared Content-Type used to be stored verbatim; a renamed
    executable or a mislabelled file kept its false label downstream. Only
    OVERRIDES on a confident signature mismatch — unknown bytes keep the
    declared type (no false positives for rare formats).
    """
    sig = data[:16]
    checks = (
        (b"\x89PNG\r\n\x1a\n", "image/png"),
        (b"\xff\xd8\xff", "image/jpeg"),
        (b"GIF87a", "image/gif"),
        (b"GIF89a", "image/gif"),
        (b"RIFF", None),  # handled below (WEBP/WAV/AVI by extension bytes)
        (b"%PDF-", "application/pdf"),
        (b"PK\x03\x04", None),  # zip-family (docx/xlsx/epub…) — keep declared
        (b"\x1a\x45\xdf\xa3", "video/webm"),  # often matroska; webm common
        (b"ID3", "audio/mpeg"),
        (b"OggS", "audio/ogg"),
        (b"fLaC", "audio/flac"),
        (b"\x00\x00\x00\x18ftyp", "video/mp4"),
        (b"\x00\x00\x00\x20ftyp", "video/mp4"),
    )
    for prefix, mime in checks:
        if sig.startswith(prefix):
            if prefix == b"RIFF" and data[8:12] == b"WEBP":
                return "image/webp"
            return mime or declared
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    if sig.startswith(b"BM") and declared.startswith("image/"):
        return "image/bmp"
    return declared


@router.post("/upload", dependencies=[Depends(rate_limit("chat_upload", 20))])
async def upload_attachment(file: UploadFile = File(...)) -> dict[str, Any]:
    """Persist an uploaded file and return an attachment descriptor.

    Returns ``{id, kind, mime, filename}``. The opaque ``id`` is the only
    server-side file reference the client may send with a chat turn.
    """
    # Bound the read itself so a missing or dishonest Content-Length cannot
    # make an upload consume arbitrary process memory before rejection.
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)",
        )

    declared = (file.content_type or "application/octet-stream").lower()
    mime = _sniff_mime(data, declared)
    kind = _classify(mime)
    original = file.filename or "upload"
    # Up to 20 MB written to disk (and the data folder resolved): off the
    # loop (audit 2026-10-26 AUD-111).
    from kazma_core.errors import validation_error
    from kazma_core.spaces.space_limits import SpaceOverLimit

    try:
        attach_id = await asyncio.to_thread(store_uploaded_attachment, data, original)
    except SpaceOverLimit as exc:
        # The space's files are at its disk limit (Spaces S2-08): Kazma's own
        # refusal, worded by space_limits.
        raise HTTPException(status_code=507, detail={"code": exc.code, "limit": exc.limit,
                                                     "message": validation_error(exc)}) from exc
    logger.info(
        "[chat-upload] stored %s (%s, %d bytes) as %s",
        original, mime, len(data), attach_id,
    )
    return {
        "id": attach_id,
        "kind": kind,
        "mime": mime,
        "filename": original,
    }


#: Served files never run in the page: no script, no plugins, no framing,
#: and the browser may not second-guess the type.
_SHARED_FILE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; img-src 'self'; sandbox",
    "Cache-Control": "private, max-age=86400",
}


@router.get("/files/{file_id}")
async def shared_file(file_id: str, download: bool = False, info: bool = False) -> Response:
    """A file the agent shared into a web chat, for whoever may read that chat.

    Raster images are shown in the page; anything else is a download.
    ``?download=1`` is the chat's Download button: any file, a picture too,
    as an attachment under its stored name (a phone saves it; the HTML
    ``download`` attribute alone is not honoured everywhere). ``?info=1`` is
    what the file's card says: its name and size, as JSON. An id that is
    unknown, malformed, or belongs to a chat the caller may not read is the
    same 404 in every form.
    """
    from kazma_core.chat_files import load_shared

    from kazma_ui.thread_ownership import require_thread_owned

    found = await asyncio.to_thread(load_shared, file_id)
    if found is None:
        raise HTTPException(status_code=404, detail="not found")
    shared, path = found
    denied = await require_thread_owned(shared.thread_id)
    if denied is not None:
        return denied
    if info:
        return JSONResponse({"ok": True, "name": shared.name, "size": shared.size},
                            headers={"Cache-Control": "no-store"})
    inline = shared.inline and not download
    headers = dict(_SHARED_FILE_HEADERS)
    if not inline:
        # A document, or any file saved by its button, is fetched when the
        # person asks for it and kept nowhere else: a shared computer's
        # browser cache held one for a day. Images drawn in the chat keep the
        # private cache (they repaint often).
        headers["Cache-Control"] = "no-store"
    return FileResponse(
        path,
        media_type=shared.mime if inline else "application/octet-stream",
        filename=shared.name,
        content_disposition_type="inline" if inline else "attachment",
        headers=headers,
    )
