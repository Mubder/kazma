"""Agent-facing document platform tools — thin delegates to the shared
``DocumentIngestionService`` (the sole orchestration boundary).

These tools never re-implement parsing, storage, or job logic. They resolve
tenant/workspace/actor scope from the request context (never hard-coded), and
only accept **workspace-safe local selections** or **opaque document IDs** —
no arbitrary server paths.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.documents.knowledge import SEARCH_PARTIAL_NOTE

logger = logging.getLogger(__name__)

_MAX_OUTPUT_CHARS = 20_000
_INGEST_WAIT_SECONDS = 30.0
_TERMINAL_STATES = frozenset({"ready", "cancelled", "dead_letter", "rejected"})


def _workspace() -> str:
    """The workspace the tool runs in: the task's, else the active one.
    Blocking (a store read)."""
    workspace = "default"
    try:
        from kazma_core.ide.workspace_scope import current_workspace_id

        scoped = current_workspace_id()
        if scoped:
            workspace = str(scoped)
        else:
            from kazma_core.stores import get_workspace_store

            active = get_workspace_store().get_active_workspace()
            if active and active.get("id"):
                workspace = str(active["id"])
    except Exception:  # pragma: no cover - defensive
        pass

    return workspace


def _document_scope(service: Any) -> tuple[str, str, str]:
    """(tenant, workspace, actor): the turn's space and its asker.

    Every document surface asks ``documents.principal.surface_scope`` (Spaces
    S1-12): a document uploaded on the Web page is the agent's to read in the
    same space, and the reverse, and nothing crosses spaces. The older
    multi-user mode, which does not enforce Spaces, raises
    ``DocumentsRefused`` (D1). *service* is the built service: the asker's
    share of the space's documents is granted through it before the tool
    reads anything (the first call of a process included). Blocking.
    """
    from kazma_core.documents.principal import surface_scope

    acting = surface_scope(service)
    return acting.tenant_id, _workspace(), acting.actor_id


async def _scope(service: Any) -> tuple[str, str, str] | str:
    """The tool's scope, or the refusal to answer with (off the event loop;
    the thread copies the turn's scope). Asked after ``_ensure_service``."""
    from kazma_core.documents.principal import DocumentsRefused

    try:
        return await asyncio.to_thread(_document_scope, service)
    except DocumentsRefused as exc:
        return f"Error: {exc}"


def _resolve_workspace_file(path: str) -> tuple[Path | None, str | None]:
    """Resolve a workspace-relative/absolute path with strict containment."""
    try:
        from kazma_core.workspace.binding import resolve_active_root, resolve_tool_path

        root = resolve_active_root().resolve()
    except Exception:  # pragma: no cover - defensive
        return None, "Error: workspace is unavailable"
    candidate = resolve_tool_path(path, root=root)
    try:
        candidate.relative_to(root)
    except ValueError:
        return None, f"Error: path is outside the active workspace: {path}"
    from kazma_core.store_registry import is_kazma_store, store_refusal

    # The workspace can be the install folder, which holds Kazma's .env
    # (audit 2026-11, FA-001).
    if is_kazma_store(candidate):
        return None, f"Safety: {store_refusal(candidate, door='the document tools')}"
    if not candidate.is_file():
        return None, f"Error: file not found: {path}"
    return candidate, None


async def _ensure_service():
    from kazma_core.documents.ingestion import get_ingestion_service

    # The first call builds the service: stores opened (audit 2026-10-26 AUD-111).
    svc = await asyncio.to_thread(get_ingestion_service)
    if not svc.worker_running:
        try:
            await svc.start_workers()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[document_platform] worker start failed: %s", type(exc).__name__)
    return svc


async def document_import(path: str, title: str = "") -> str:
    """Ingest a workspace-safe local file and wait up to 30 s for processing.

    Returns the opaque ``document_id`` / ``job_id`` and the state the job has
    reached: final when processing finished within the wait, otherwise the
    state so far, said as such (``document_status`` follows it). Only
    files inside the active workspace are accepted.
    """

    resolved, error = await asyncio.to_thread(_resolve_workspace_file, path)
    if error:
        return error
    assert resolved is not None
    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, workspace, actor = scope

        def _ingest() -> Any:
            with resolved.open("rb") as source:
                return svc.ingest_stream(
                    source,
                    filename=resolved.name,
                    tenant_id=tenant,
                    workspace_id=workspace,
                    actor_id=actor,
                    title=title or resolved.name,
                )

        result = await asyncio.to_thread(_ingest)
        state = await _wait_terminal(svc, tenant, str(result.job_id), actor)
        reply = (
            f"Document ingested.\n"
            f"  document_id: {result.document_id}\n"
            f"  job_id: {result.job_id}\n"
            f"  state: {state}"
        )
        if state not in _TERMINAL_STATES:
            # DOC-A5: the wait ended before processing did; never imply final.
            reply += (
                f"\n  Still processing after {_INGEST_WAIT_SECONDS:g} s: "
                "check document_status with this job_id."
                "\n  A scanned document is OCR'd in the background, about 15-45 s "
                "a page (a 50-page scan takes half an hour or more). Do not wait for "
                "it in this turn: tell the user it is running, and check "
                "document_status when they ask."
            )
        return reply
    except Exception as exc:  # noqa: BLE001
        from kazma_core.documents.ingestion import DocumentIngestionError

        if isinstance(exc, DocumentIngestionError):
            return f"Error: {exc.safe_message}"
        logger.warning("[document_platform] import failed: %s", type(exc).__name__)
        return f"Error importing document: {type(exc).__name__}"


async def document_status(document_id: str = "", job_id: str = "", query: str = "", page: int = 1) -> str:
    """Report job state for an id, or the tenant's document-platform overview.

    Empty ``document_id`` / ``job_id`` is a health/catalog probe (enabled,
    workers, queue, the person's documents) — not an error: every document,
    newest first, :data:`STATUS_PAGE` a *page* (the oldest on the last), or
    those whose name has *query*. A specific id still returns that job's
    stage/attempts.
    """

    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, _ws, actor = scope
        if job_id.strip():
            status = await asyncio.to_thread(
                svc.job_status, tenant_id=tenant, job_id=job_id.strip(), actor_id=actor
            )
            if status is None:
                return "Error: job not found"
            return _format_status(status)
        if document_id.strip():
            jobs = await asyncio.to_thread(
                svc.jobs_for_document, tenant_id=tenant, document_id=document_id.strip(), actor_id=actor
            )
            if not jobs:
                return "Error: document not found or has no jobs"
            return _format_status(jobs[0])
        return await asyncio.to_thread(_platform_overview, svc, tenant, actor, query=query, page=page)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[document_platform] status failed: %s", type(exc).__name__)
        return f"Error reading status: {type(exc).__name__}"


async def document_read(
    document_id: str,
    page: int | None = None,
    offset: int = 0,
    max_chars: int = _MAX_OUTPUT_CHARS,
) -> str:
    """Read paged, fenced content of a processed document by opaque ID."""

    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, _ws, actor = scope
        data = await asyncio.to_thread(
            svc.get_content,
            tenant_id=tenant,
            actor_id=actor,
            document_id=document_id.strip(),
            page=page,
            offset=offset,
            max_chars=max_chars,
        )
        text = data["text"]
        cont = data["continuation"]
        if cont.get("has_more"):
            text += (
                f"\n[Document continuation: next_offset={cont['next_offset']}, "
                f"total_chars={cont['total_chars']}]"
            )
        return text
    except Exception as exc:  # noqa: BLE001
        from kazma_core.documents.ingestion import DocumentIngestionError

        if isinstance(exc, DocumentIngestionError):
            return f"Error: {exc.safe_message}"
        logger.warning("[document_platform] read failed: %s", type(exc).__name__)
        return f"Error reading document: {type(exc).__name__}"


async def document_index(document_id: str, library_id: str) -> str:
    """Publish a processed document's current version to a Knowledge library."""

    if not library_id.strip():
        return "Error: library_id is required"
    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, _ws, actor = scope
        result = await asyncio.to_thread(
            svc.index_document,
            tenant_id=tenant,
            actor_id=actor,
            document_id=document_id.strip(),
            library_id=library_id.strip(),
        )
        return (
            f"Indexed {result.get('chunk_count', 0)} chunk(s) into "
            f"'{result.get('library_id', library_id)}'."
        )
    except Exception as exc:  # noqa: BLE001
        from kazma_core.documents.ingestion import DocumentIngestionError

        if isinstance(exc, DocumentIngestionError):
            return f"Error: {exc.safe_message}"
        logger.warning("[document_platform] index failed: %s", type(exc).__name__)
        return f"Error indexing document: {type(exc).__name__}"


async def document_search(library_id: str, query: str, top_k: int = 5) -> str:
    """Search a Knowledge library; results return inside one untrusted fence."""

    if not library_id.strip() or not query.strip():
        return "Error: library_id and query are required"
    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, _ws, actor = scope
        data = await svc.search_library(
            tenant_id=tenant,
            library_id=library_id.strip(),
            query=query.strip(),
            top_k=int(top_k) if top_k else 5,
            actor_id=actor,
        )
        context = data.get("prompt_context") or ""
        # An incomplete search says so, with hits or none: never a sure "nothing".
        note = f"\nNote: {SEARCH_PARTIAL_NOTE}" if data.get("partial") else ""
        return (context or "No matching document chunks found.") + note
    except Exception as exc:  # noqa: BLE001
        logger.warning("[document_platform] search failed: %s", type(exc).__name__)
        return f"Error searching documents: {type(exc).__name__}"


async def document_cancel(job_id: str) -> str:
    """Request cooperative cancellation of a running/pending document job."""

    if not job_id.strip():
        raise RefusedBeforeEffect("Error: job_id is required")
    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, _ws, actor = scope
        status = await asyncio.to_thread(
            svc.cancel_job, tenant_id=tenant, job_id=job_id.strip(), actor_id=actor
        )
        return f"Cancellation requested. Current state: {status['state']}"
    except Exception as exc:  # noqa: BLE001
        logger.warning("[document_platform] cancel failed: %s", type(exc).__name__)
        return f"Error cancelling job: {type(exc).__name__}"


async def document_convert(
    document_id: str, target_format: str, output_name: str = ""
) -> str:
    """Convert a processed document (by opaque ID) to another format.

    Delegates to the coordinator, which materializes only the immutable
    original bytes — no raw file path is accepted. The new file is saved
    under the data folder's ``documents`` and its path returned, ready for
    ``send_file``, with its ``artifact_id`` and any warnings.
    """


    if not document_id.strip() or not target_format.strip():
        return "Error: document_id and target_format are required"
    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, workspace, actor = scope
        data = await svc.convert_document(
            tenant_id=tenant,
            actor_id=actor,
            workspace_id=workspace,
            document_id=document_id.strip(),
            target_format=target_format.strip(),
            output_name=output_name.strip() or None,
        )
        saved = await _saved_copy(svc, tenant, actor, data, output_name.strip())
        return _format_artifact("Converted", data, saved)
    except Exception as exc:  # noqa: BLE001
        from kazma_core.documents.ingestion import DocumentIngestionError

        if isinstance(exc, DocumentIngestionError):
            return f"Error: {exc.safe_message}"
        logger.warning("[document_platform] convert failed: %s", type(exc).__name__)
        return f"Error converting document: {type(exc).__name__}"


async def document_redact(
    document_id: str, terms: list[str], output_name: str = ""
) -> str:
    """Physically redact terms from a processed PDF document by opaque ID.

    Redaction creates a new immutable artifact and independently verifies the
    result. Mixed image/vector PDFs fail closed. Terms are never logged.
    """

    if not document_id.strip():
        raise RefusedBeforeEffect("Error: document_id is required")
    if not isinstance(terms, (list, tuple)) or not terms:
        raise RefusedBeforeEffect("Error: at least one redaction term is required")
    try:
        svc = await _ensure_service()
        scope = await _scope(svc)
        if isinstance(scope, str):
            return scope
        tenant, workspace, actor = scope
        data = await svc.redact_document(
            tenant_id=tenant,
            actor_id=actor,
            workspace_id=workspace,
            document_id=document_id.strip(),
            terms=[str(term) for term in terms],
            output_name=output_name.strip() or None,
        )
        saved = await _saved_copy(svc, tenant, actor, data, output_name.strip())
        return _format_artifact("Redacted", data, saved)
    except Exception as exc:  # noqa: BLE001
        from kazma_core.documents.ingestion import DocumentIngestionError

        if isinstance(exc, DocumentIngestionError):
            return f"Error: {exc.safe_message}"
        logger.warning("[document_platform] redact failed: %s", type(exc).__name__)
        return f"Error redacting document: {type(exc).__name__}"


async def _saved_copy(
    svc: Any, tenant: str, actor: str, data: dict[str, Any], output_name: str
) -> Path | None:
    """The produced file, copied where the agent can send it, or None.

    A convert or redact stores its result as an artifact in the document
    store, and its answer named only the ``artifact_id``: no agent tool takes
    one, so the model had no file to send (live 2026-10-22: a converted Word
    file the model then hunted for on disk for two and a half minutes, and
    remade with ``generate_docx``). The copy goes where the generators write
    (``<data dir>/documents``), read through the artifact's own ACL check.
    """

    artifact_id = data.get("artifact_id") if isinstance(data, dict) else None
    if not artifact_id:
        return None

    def _copy() -> Path:
        from kazma_core.documents.operations import DocumentOperations
        from kazma_core.spaces.files import space_folder

        info = svc.resolve_artifact_blob(
            tenant_id=tenant, actor_id=actor, artifact_id=artifact_id
        )
        filename = Path(str(info["filename"]))
        return DocumentOperations._export_atomic(
            Path(info["path"]),
            space_folder("documents"),  # the bound space's own (S1-19)
            output_name or filename.stem,
            filename.suffix.lstrip(".") or "bin",
            artifact_id,
        )

    from kazma_core.documents.ingestion import DocumentIngestionError

    try:
        return await asyncio.to_thread(_copy)
    except (DocumentIngestionError, OSError, KeyError, ValueError) as exc:
        # The artifact stands; only the copy for sending failed.
        logger.warning(
            "[document_platform] artifact %s not copied for sending (%s)",
            artifact_id, type(exc).__name__, exc_info=True,
        )
        return None


def _format_artifact(
    action: str, data: dict[str, Any], saved: Path | None = None
) -> str:
    manifest = data.get("manifest", {}) if isinstance(data, dict) else {}
    output = manifest.get("output", {}) if isinstance(manifest, dict) else {}
    lines = [
        f"{action}. artifact_id: {data.get('artifact_id')}",
        f"  document_id: {data.get('document_id')}",
        f"  output: {output.get('extension')} ({output.get('size')} bytes)",
    ]
    if saved is not None:
        lines.append(f"  Saved to: {saved}")
        lines.append("  To give it to the user, call send_file with that path.")
    elif data.get("artifact_id"):
        lines.append(
            "  No file copy was saved; the artifact is in the Documents page "
            "for download."
        )
    warnings = data.get("warnings") or []
    if warnings:
        lines.append(f"  warnings: {'; '.join(str(w) for w in warnings)}")
    return "\n".join(lines)


async def _wait_terminal(svc, tenant: str, job_id: str, actor: str) -> str:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _INGEST_WAIT_SECONDS
    state = "unknown"
    terminal = _TERMINAL_STATES
    while loop.time() < deadline:
        status = await asyncio.to_thread(
            svc.job_status, tenant_id=tenant, job_id=job_id, actor_id=actor
        )
        if status is not None:
            state = status["state"]
            if state in terminal:
                return state
        await asyncio.sleep(0.2)
    return state


def _format_status(status: dict[str, Any]) -> str:
    lines = [
        f"Document job {status['job_id']}",
        f"  document_id: {status['document_id']}",
        f"  state: {status['state']} (stage: {status['stage']})",
        f"  attempt: {status['attempt']}/{status['max_attempts']}",
    ]
    progress = status.get("progress") or {}
    if progress:
        # A long scan is OCR'd a few pages per worker run (2026-10-22). Said
        # with its pace, and from the stage's start: a status that showed
        # nothing for the first minutes read as stuck, and the model gave up
        # on a job that was working.
        lines.append(_progress_line(progress))
    if status.get("error_code"):
        lines.append(f"  error: {status['error_code']} — {status.get('error_message')}")
    read = status.get("read") or {}
    if read and not read.get("complete", True):
        # What the read left out, said where the state is (never "ready" alone).
        if read.get("unread_pages"):
            lines.append(f"  pages not read: {', '.join(map(str, read['unread_pages'][:20]))}")
        for warning in read.get("warnings") or []:
            lines.append(f"  warning: {warning}")
        if not read.get("has_text", True):
            lines.append("  no text was found in it")
    return "\n".join(lines)


def _minutes(seconds: float) -> str:
    minutes = max(1, round(float(seconds) / 60))
    return "about 1 minute" if minutes == 1 else f"about {minutes} minutes"


def _progress_line(progress: dict[str, Any]) -> str:
    """The job's OCR so far, its pace and the time left, and what to do."""

    done = int(progress.get("ocr_pages_done") or 0)
    total = int(progress.get("ocr_pages_total") or 0)
    elapsed = float(progress.get("elapsed_seconds") or 0)
    advice = (
        "  The job is working. Do not wait for it in this turn: tell the user it "
        "is running and when to expect it, and check again when they ask."
    )
    if not total:
        return (
            f"  OCR: started {_minutes(elapsed)} ago; the first pages are being read "
            "(a scanned document takes about 15-45 s a page).\n" + advice
        )
    line = f"  OCR: {done} of {total} pages read in {_minutes(elapsed)}"
    if progress.get("seconds_left") is not None and done < total:
        line += f"; {_minutes(progress['seconds_left'])} left at this pace"
    return line + ("\n" + advice if done < total else "")


#: How many documents one page of the no-id ``document_status`` lists.
STATUS_PAGE = 20


def _platform_overview(svc: Any, tenant: str, actor: str, *, query: str = "", page: int = 1) -> str:
    """No-id ``document_status``: prove the coordinator answers, and list the
    person's documents a page at a time (or those whose name has *query*).
    It listed the newest eight with no way to the rest, while chat's note
    sent the model here to find an older one."""
    from kazma_core.documents.config import get_document_rollout

    rollout = get_document_rollout()
    workers = "running" if getattr(svc, "worker_running", False) else "stopped"
    concurrency = getattr(getattr(svc, "config", None), "worker_concurrency", "?")
    storage = ""
    try:
        health = svc.health()
        storage = str((health or {}).get("storage_root") or "")
    except Exception:
        logger.debug("[document_platform] health() skipped", exc_info=True)
    queue_bit = ""
    try:
        cap = svc.capacity_snapshot(tenant_id=tenant)
        q = (cap or {}).get("queue") or {}
        if isinstance(q, dict) and "error" not in q:
            queue_bit = (
                f"  queue: depth={q.get('depth', 0)} "
                f"leases={q.get('active_leases', 0)} "
                f"dead_letter={q.get('dead_letter', 0)}"
            )
    except Exception:
        logger.debug("[document_platform] capacity_snapshot skipped", exc_info=True)

    try:
        rows = list(svc.list_documents(tenant_id=tenant, actor_id=actor) or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning("[document_platform] list_documents failed: %s", type(exc).__name__)
        return f"Error listing documents: {type(exc).__name__}"

    lines = [
        "Document platform overview",
        f"  enabled: {bool(rollout.enabled)}  mode: {rollout.mode}",
        f"  workers: {workers} (concurrency={concurrency})",
    ]
    if storage:
        lines.append(f"  storage_root: {storage}")
    if queue_bit:
        lines.append(queue_bit)
    lines.append(f"  documents: {len(rows)}")
    if not rows:
        lines.append("  catalog: empty")
        return "\n".join(lines)
    newest = sorted(rows, key=lambda row: str(row.get("created_at") or ""), reverse=True)
    wanted = " ".join(str(query or "").split()).casefold()
    if wanted:
        newest = [row for row in newest if wanted in str(row.get("title") or "").casefold()]
        lines.append(f"  named with {wanted!r}: {len(newest)}")
    pages = max(1, -(-len(newest) // STATUS_PAGE))
    try:
        number = min(max(1, int(page)), pages)
    except (TypeError, ValueError):
        number = 1
    shown = newest[(number - 1) * STATUS_PAGE: number * STATUS_PAGE]
    lines.append(f"  page {number} of {pages}, newest first:")
    for row in shown:
        title = str(row.get("title") or "").replace("\n", " ").strip()[:80]
        state = row.get("state") or "unknown"
        did = row.get("document_id") or "?"
        uploaded = str(row.get("created_at") or "")[:10]
        lines.append(f"    - {did}  state={state}  uploaded={uploaded}  {title}".rstrip())
    if number < pages:
        lines.append(f"  older: document_status(page={number + 1}); the oldest are on page {pages}")
    if not wanted:
        lines.append("  find one by name: document_status(query='a word of its name')")
    return "\n".join(lines)
