<!-- AGENTS.md, piece 19e-documents-isolation. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**E. Fences and isolation**

- Fence all model-visible document text including reorganization prompts as `document` or `document_attachment` (`tests/test_document_text_fenced_to_model.py`).
- Default auto-indexing off. Require web confirmation for redaction and enforce ACLs on API and tools (`DocumentIngestionService`).

**Malware checks**

- Use local ClamAV only through `scan_if_configured` during quarantine. Honor auto, on, off and fail-closed policy. Resolve through `host_programs.find_clamav` (`tests/test_malware_scanner_found_and_said.py`).
- Only `scan_document_path` and `host_programs.clean_scan` may call `kazma_core.malware_scan.scan_file`. Isolate tests from machine daemons (`tests/test_one_malware_scanner.py`).
- Use INSTREAM via `host_programs.clamd_address` only on local socket or loopback. Fall back to clamscan for unreachable daemon or oversized file (`tests/test_one_malware_scanner.py`).
- Treat daemon error, timeout or unknown verdict as failure. Refuse required intake without signatures. Log verdict, route and duration without text (`tests/test_malware_scanner_found_and_said.py`).
- Probe hourly on clean file. Report slow route, blocking, recovery, failed scans, failed daily refresh and stale signatures once per incident via `malware.open_problems`.

**Worker profiles**

- Scrub process environment. Start Windows children suspended and assign Job Object before resume. Fail closed. Cap memory, processes and one core via `security.process_budget.job_cpu_rate` (`tests/test_job_objects_hold_suspended_children.py`).
- Use Unix `setrlimit` for memory and CPU time only. Report process profile unqualified for hostile files because filesystem and network remain accessible (`tests/test_document_sandbox.py`).
- Enforce `security.execution.container_required` before worker creation. Refuse unreadable policy, invalid modes and process fallback (`tests/test_document_worker_container.py`).
- Route parsing, mutation and rendering through `worker_container.run_container_worker`. Only stdlib `documents/worker_broker.py` holds Docker socket. Never mount into Kazma.
- Attest each job's fixed policy inside image before serving. Require exact UID/GID, UID 10001, no capabilities including bounding set, mounts or network (`tests/test_document_worker_container_docker.py`).
- Use read-only root, tmpfs and cgroup limits. Check both bundle digests, distrust output and report streamless crashes as `parser_result_missing`. Keep pumping during termination. `worker_bundle.py`
- Require live image capabilities for parser, renderer, mutation and OCR readiness. Refuse missing reports. Return retryable `worker_isolation_unavailable` or `worker_isolation_busy` (`tests/test_document_worker_container.py`).
- Compare document code fingerprints in readiness. Flag `document_worker_image_outdated` on mismatch. Keep remote parsing in host and local salvage outside container (`tests/test_document_worker_container.py`).
- Install neural models via hash-locked CPU `scripts/ocr_models.py install` build stage. Verify read-only final models. Send container paths only via `parser_container_request` (`tests/test_document_worker_locks.py`).
- Report both OCR engines. Treat absent neural capabilities as unavailable. Match direct pins to `uv.lock` and both locks to dependency and advisory floors (`tests/test_document_worker_locks.py`).
- Exclude httpx, Docling and torch from engine lock. Rebuild image after lock changes (`tests/test_document_worker_locks.py`).
- Probe actual rendering imports. Restrict WeasyPrint `URLFetcher` to data URLs and approved asset files (`tests/test_weasyprint_renderer.py`).
- Use `binaries.run_soffice_cli` for all LibreOffice processes. Kill whole tree on timeout and bound final wait (`tests/test_soffice_call_bounded.py`).

**E1. Profile selection and broker**

- Resolve `KAZMA_DOCUMENT_WORKER_ISOLATION` before protected admin `security.execution.document_worker_isolation`, default process. Reject unreadable settings, agent writes and restore overrides (`tests/test_document_worker_profile.py`).
- Call `worker_process.mark()` first in every worker entry. Use local engines without reading settings inside workers. `test_every_worker_entry_point_marks_itself_first`
- Publish changed broker requests off-loop at boot, through retained setting listener and maintenance sweep via `documents/broker_supervision.py`. Retain previous request on unreadable policy.
- Leave external broker URLs unmanaged. Report guard, old guard, external or none through `supervisor_report` (`tests/test_guard_document_broker.py`).
- Expose `isolation_action` with localized code, English message and command. Offer required container profile in Settings without environment edits (`tests/test_document_worker_profile.py`).
- Tag `kazma-document-worker:src-<16 hex>` from line-ending-independent Dockerfile, ignore file, requirements and exact sent core inputs via stdlib `documents/worker_image.py`. `test_the_tag_covers_exactly_what_the_build_sends`
- Build and label explicitly via `scripts/document_worker_image.py build`, never during boot. Prune older builds unless `--no-prune`. Report removal failures without failing build (`tests/test_document_worker_image.py`).
- Preserve current, requested, served, in-use and newest alternate images via `_prune_older`. Serve newest labelled fallback temporarily then exit 6 when idle to switch (`tests/test_document_worker_image.py`).
- Expose fallback source. Flag outdated or fallback images and alert once per build using `system.documents.worker_image_alerted` (`tests/test_guard_document_broker.py`).
- Test bind before attestation and check engine before image. Map startup failure, policy, missing image, missing engine, update and bind to exits 2–7. `worker_broker.py`
- Handle CTRL_BREAK and SIGTERM even during attestation. Remove job containers on exit (`tests/test_document_broker_guard_docker.py`).

**E2. Deletion**

- Hold publication lock from `DocumentKnowledgeAdapter.libraries_holding` through tombstone. Unindex every library first. Refuse unavailable adapters for indexed rows and name failed libraries (`tests/test_document_library_membership.py`).

**E3. PDF policy**

- Apply `documents/pdf_policy.assert_pdf_safe` inside workers on intake, every mutation input and output and all rendered PDFs (`tests/test_document_pdf_policy.py`).
- Walk PDF objects case-insensitively, excluding page streams and extracted text. Refuse unreadable graphs, over 100,000 objects or depth exceeding 128 (`tests/test_document_pdf_policy.py`).
- Reject scripts, XFA, execution, external navigation, submission, imports, rich media, sound, movie, renditions, embedded files including bare `/EF` and file-bearing GoTo/Thread (`tests/test_document_pdf_policy.py`).
- Permit internal navigation and absolute HTTP, HTTPS or mailto links only (`tests/test_document_pdf_policy.py`).
- Keep PDF opening, preflight and local salvage worker-side via `DocumentService`. Declare generated-output check exceptions. `tests/test_pdf_openers_stay_in_workers.py` `tests/test_document_worker_preflight.py`

