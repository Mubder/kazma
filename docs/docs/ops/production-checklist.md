---
id: production-checklist
title: Production Checklist
sidebar_label: Production Checklist
description: Go-live checklist for single-node and multi-user Kazma deployments
---

# Production checklist

> This page is published at [kazma.ai/docs/production-checklist/](https://kazma.ai/docs/production-checklist/) ([Arabic](https://kazma.ai/ar/docs/production-checklist/)).

Use this before exposing Kazma beyond loopback. Aligns with
[`AUDIT_DEEP_2026-09-01_EXEC.md`](https://github.com/KazmaAI/kazma/blob/main/docs/audits/AUDIT_DEEP_2026-09-01_EXEC.md)
(waves 0–8 shipped) and the historical
[`REMEDIATION_PLAN_2026-07-21.md`](https://github.com/KazmaAI/kazma/blob/main/docs/audits/archive/REMEDIATION_PLAN_2026-07-21.md)
(Phases 0–4). Invariants: [`AGENTS.md`](https://github.com/KazmaAI/kazma/blob/main/AGENTS.md).

**Feature smoke (research / KB / proxy / memory explain):** see [Smoke test matrix](./smoke-matrix) — run after related deploys.

**Is the install actually alive?** [Full-system battery](./full-battery) — chat tools (A), HTTP/ops (B), one HITL write (C). A green Part A is not a green Kazma.

## P0 — Secrets & bind

- [ ] `KAZMA_HOST` is intentional (`127.0.0.1` or proxy-only `0.0.0.0`)
- [ ] `KAZMA_SECRET` is strong, unique, **not** the historical `kazma-local-dev-secret`
- [ ] Non-loopback bind fails closed without secret (CLI / serve)
- [ ] `KAZMA_PRODUCTION=1`
- [ ] `KAZMA_VAULT_KEY` set
- [ ] Healthcheck uses **`/health/live`** (process) and **`/health/ready`** (critical deps). `/health/details` is **auth** (leaks model/MCP). Poll **`/health/deep`** as the silent-no-op canary (open, TTL 30s)

## P0 — Lifecycle & fail-closed

- [ ] Graceful shutdown drains swarm/cron (no orphan tasks)
- [ ] NullBus denies danger tools (no headless auto-approve)
- [ ] YOLO disabled unless `KAZMA_ALLOW_YOLO=1` (avoid in real prod)
- [ ] Circuit breaker half-open probe semantics intact (`_probe_in_flight`)
- [ ] Deploy via **`kazma_guard.py --reload`** — never hand-kill python/uvicorn (the guard respawns the old port holder)
- [ ] Behind nginx/Caddy/Docker: **`KAZMA_TRUSTED_PROXIES`** set; peer `127.0.0.1` is not a credential
- [ ] CSRF on: mismatched Origin/Referer host → 403 on non-GET `/api/*`

## P1 — Security depth

- [ ] Auth default-deny on `/api/*`
- [ ] Discovery SSRF protections enabled
- [ ] `code_exec` Docker force where required (`KAZMA_CODE_EXEC_DOCKER=force`; host-local disabled in prod/multi-user)
- [ ] Untrusted / multi-user code: E2B Firecracker (`E2B_API_KEY` + `pip install -e ".[sandbox]"`; `KAZMA_E2B=0` to disable)
- [ ] Multi-hour swarm: Temporal (`KAZMA_TEMPORAL_HOST` + `pip install -e ".[durable]"`)
- [ ] HA preparation: one active runtime, dedicated Postgres ownership session and complete fenced state volume; target-cluster drills passed before a recovery claim
- [ ] Shell allowlist + env scrub active
- [ ] Workspace root confinement in production
- [ ] Cron concurrency / stop / stale RUNNING handled
- [ ] Chat apps: each platform's Allowed User IDs set, and `KAZMA_GATEWAY_OPEN_TO_EVERYONE` not set (an empty allowlist is private since 2026-11-11: only the owner's own account Kazma knows; the switch lets anyone in)
- [ ] `KAZMA_HITL_CANONICAL_FLOOR` is not set to `0` (the floor is on by default since 2026-09-16: the danger list cannot narrow below canonical)
- [ ] Offsite/cloud-sync backups verify TLS (WebDAV default ON since 2026-08-19; `backups.offsite.webdav.tls_verify=false` only for self-signed labs)
- [ ] Offsite restic: **write probe** succeeds (`rclone:` and `s3:` — a read-only remote is a failed backup)
- [ ] New tools have a **`TOOL_TIERS`** entry (`read` / `write` / `danger`); unclassified = gated
- [ ] Scraping: pin-IP on the direct path; do not pin through `proxy=`
- [ ] Run `kazma self-check`. It is read-only and creates nothing, including Kazma's home folder. A check that did not run is not a pass ([CLI reference](../guide/cli-reference.md#kazma-self-check))

### Persisted workspace and execution policies

The operator sets both on the server with `kazma setup policy` instead of
editing an installation's environment file; both are saved together or not at
all:

```bash
kazma setup policy --workspace-root /srv/kazma-projects --container-required on
```

No Settings save writes them: since 2 Dec 2026 a generic save
(`PUT /api/settings`) refuses every `security.*` key, a credential and a tool
hook, in every mode.

Choose existing absolute directories on the server. Multiple explicit roots
can retain an existing workspace and confine new repositories separately.
Resolved symlinks must stay inside a configured root. If
`KAZMA_WORKSPACE_ROOT` is present, a path must also stay inside that environment
root; a Settings save cannot expand it. Production without either policy
refuses workspace creation and switching. Missing or invalid policy storage
fails closed.

The strict container profile requires Docker for `python_exec`, skips E2B,
disables `shell_exec`, and forbids local fallback even when legacy environment
flags allow it. It also refuses the local `process` profile for document
parsing, OCR, conversion and PDF mutation (`worker_isolation_required`):
choose the container profile in Settings → Documents (on a native install the
guard runs the document worker broker; see Document processing, "Isolated
document workers"). Native file and Git tools retain their approval gates. Check
the actual Docker daemon and run an approved disposable snippet before
qualifying execution; daemon readiness alone does not verify the image or
mount permissions. The strict profile makes `code_execution` a required
readiness capability automatically; an unavailable Docker daemon refuses traffic.
These install policies are protected from agent config tools and excluded
from portable settings backups with the other `security.*` values.

Runtime approval notes distinguish an authorization from a successful tool
result. Workspace-bound MCP servers use separate scoped instances when a task
targets a different root; the global binding does not describe that instance.
This supplies verified facts to the model, without guaranteeing every freeform
answer it generates.

## Multi-user / active-passive recovery (if applicable)

- [ ] `KAZMA_DATABASE_URL` set; migrate script run
- [ ] Opaque sessions / RBAC admin user created
- [ ] OIDC vars if SSO
- [ ] `KAZMA_PUBLIC_URL` correct for redirects
- [ ] HA compose / LB retains one active owner; Postgres and the complete state volume are backed up and restored together
- [ ] Memory: tenant scoping is automatic with `KAZMA_PRODUCTION=1`; set `KAZMA_MEMORY_ENFORCE_TENANT=1` for a multi-tenant install that is not flagged production
- [ ] Before `KAZMA_MEMORY_STATE_ROLE=primary`: `python scripts/reconcile_memory_mirror.py --dry-run` is clean (no dead-in-mirror rows)
- [ ] Document catalog, job and intake tables are on `KAZMA_PG_TABLES` when the document store is on Postgres (H-13)

## Document Intelligence (if enabled)

- [ ] `documents.enabled` intentional (default compatibility: enabled, not default-authoritative)
- [ ] Document metadata readiness verified with `GET /api/documents/ops/readiness`; Postgres metadata alone does not qualify concurrent active runtimes
- [ ] Readiness `degraded_reasons` empty, or each one understood (`stranded_intake_reservations` is 0)
- [ ] Execution profile chosen deliberately: the default `process` profile has **no filesystem or network isolation** (readiness `hostile_document_profile: unqualified`); for documents you do not trust, deploy the container broker ([Document processing → Isolated document workers](./document-processing#isolated-document-workers-container-profile)) and confirm `worker_isolation.ready` and `image_code_matches` are true
- [ ] `documents.capacity.storage_free_floor_bytes` set conservatively (default 512 MiB)
- [ ] Document backup path known (the 6-hourly backup: `kazma-data/backups/document-store-*` on SQLite, `document-pg-*` on Postgres) and a restore drilled once; document metadata and jobs on the **same** backend (SQLite metadata beside Postgres jobs has no coordinated document backup)
- [ ] Migration plan includes `documents.db` + content tree ([Migration](./migration)); a Postgres document store moves with `scripts/document_pg_backup.py`, not the bundle
- [ ] Optional engines understood (fitz / WeasyPrint / LibreOffice may be CONDITIONAL)
- [ ] PDF Arabic / electronic text: `pip install -e ".[document-platform]"` (PyMuPDF + pypdfium2); parser readiness (`GET /api/documents/health`) should be **ready**, not text-only degraded
- [ ] Scanned Arabic PDFs: system Tesseract + `ara` (and `eng`) traineddata on PATH; Arabic OCR is not qualified for release (Arabic-Indic digits are not read)
- [ ] Malware: install ClamAV (`clamscan`/`clamdscan` on PATH) and check readiness `malware.available`. With `KAZMA_PRODUCTION=1` the scan is fail-closed by default: without a scanner every upload is refused
- [ ] Remote parsing (`documents.security.remote_parse`) left off unless sending original documents to a third party is intended
- [ ] Cert smoke: `python scripts/certify_documents.py` exits non-FAIL; record report if promoting canary

Guide: [Document Intelligence](../guide/document-intelligence) · Ops: [Document processing](./document-processing).

## Upgrades (git install)

- [ ] Operators use **`kazma update`** (not ad-hoc `git pull`) — see [Kazma Update](./kazma-update)
- [ ] After update: `kazma --version` / HEAD matches `origin/main`; `import kazma_cli` works; `kazma serve` starts
- [ ] Optional extras still present (rag / document-platform); use `kazma update --reinstall -y` if wiped

## Smoke

```powershell
& .venv\Scripts\python.exe scripts\smoke_production.py --base http://127.0.0.1:9090 --secret $env:KAZMA_SECRET
# Document platform (optional but recommended when documents.enabled):
& .venv\Scripts\python.exe scripts\certify_documents.py
# Optional industry smoke (HITL card, health/deep):
# scripts\industry_smoke.ps1
```

Confirm `GET /health/deep` is 200 after reload. HITL: one Approve card, second click **409**.

Also run document rows in the [Smoke matrix](./smoke-matrix).

## Related ops

- [Postgres & SaaS](postgres-and-saas)  
- [Multi-replica & SaaS residual](multi-replica-and-saas)  
- [Disaster recovery](disaster-recovery)  
- [Multi-region](multi-region)  
- [OIDC](oidc-setup)  
- [Document processing](document-processing)  
- [Environment variables](../reference/environment-variables)  

## Commitment Layer

- [ ] **Kill-switch verified**: `KAZMA_COMMITMENT_ENABLED=0` disables the gate (fail-open)
- [ ] **GC cadence running**: `_start_commitment_gc_scheduler` every 15 min (check logs for `commitment GC:` summary)
- [ ] **Flags**: `swarm_scope_enforce` defaults **ON** (workers capped at HIGH since 2026-08-15); `enforce_unknown_mutators` defaults **ON**; `soul_requires_confirm` defaults OFF on a lab and auto-ON in production / multi-user — operators toggle via ConfigStore / env
- [ ] **Metrics endpoint**: `GET /metrics` shows `kazma_commitment_decisions_total{decision=...}` + `kazma_commitment_pending`
- [ ] **Soul confirm queue**: `GET /api/commitment/soul/pending` lists held deltas; `POST /api/commitment/soul/{cid}/confirm` approves
- [ ] Semantic-tool **exceptions fail closed** (kill-switch still fail-open)

## HITL Gate Registry & Turn Delivery

- [ ] `kazma-data/hitl_gates.db` is writing rows (`pending → claimed → settled`)
- [ ] Web paints from `_serverGates` — no ghost Approved stamp; second claim is **409**
- [ ] Swarm FanOut (2+ platforms) is **tri-state** (Deny is a vote, not an instant settle)
- [ ] `KAZMA_GATE_REGISTRY=0` is **not** set in prod (thin execution fallback only)
- [ ] `close_turn` keeps the turn open while a pending row exists

## Backup & ops alerting

- [ ] Universal + `native_pg_backup` cadence is **6h** (not 24h); local PG staging retention default **3** (restic keeps history)
- [ ] With Postgres, the weekly deep drill's **restore rehearsal** is on (default since 2026-09-27) and the database role has `CREATEDB`; the drill log names `postgres:restore`
- [ ] **Chat step history** retention is what you want (Settings → System; default 30 days, 0 keeps every checkpoint). An install upgrading with years of history: set it before the upgrade if you want to keep them
- [ ] Universal backup **checks** PG dump freshness — a missing/stale dump is not `"ok": true`
- [ ] `ops_alerts` reach Telegram (and FanOut if Discord/Slack configured): Settings → Alerts → **Send a test alert** names each route that took it, and **Send a test page** under the guard's pager proves the guard's own path; kill-switch `KAZMA_OPS_ALERTS=0` only during a noisy incident
- [ ] Guard Telegram is separate (child-down). 503 cause-quality (`database: …` vs `Service Unavailable`) is **deferred**: [`GUARD_OPS_ALERTING_CAUSE_QUALITY.md`](https://github.com/KazmaAI/kazma/blob/main/docs/plans/GUARD_OPS_ALERTING_CAUSE_QUALITY.md)
