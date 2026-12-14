---
id: intro
slug: /
title: Kazma Documentation
sidebar_label: Docs home
description: Map of all Kazma documentation — start here
---

# Kazma documentation

**Single source of truth** for the Kazma agent framework (v0.11+).  
Everything user-facing lives under this Docusaurus site (`docs/docs/`). Historical audits live in [`docs/audits/archive/`](https://github.com/KazmaAI/kazma/tree/main/docs/audits/archive).

**One operator per install.** Kazma is software you run for yourself: whoever
runs an install has full control of it and answers for what its agent does.
The safeguards protect the operator from the agent, not an install from its
operator. What that means: [Who Kazma is for](https://github.com/KazmaAI/kazma/blob/main/docs/THREAT_MODEL.md#who-kazma-is-for-one-operator-per-install-and-the-people-they-let-in).

Dated updates are in [Release notes](guide/release-notes). For an upgrade, follow
[Kazma Update](ops/kazma-update) and check the relevant smoke tests.

## Start here

| I want to… | Go to |
|------------|--------|
| Know what Kazma is and what it can do, on one page | [What Kazma is](guide/what-is-kazma) |
| Install and send a first message | [Quickstart](guide/quickstart) |
| Run the agent from the terminal (no web server) | `kazma ask "…"` · `kazma acp` (ACP stdio) — [Quickstart](guide/quickstart) |
| Understand the engine | [Architecture](guide/architecture) · [Engineering inside Kazma](guide/engineering) · [How a turn works](guide/how-a-turn-works) |
| Configure providers / YAML / env | [Configuration](guide/configuration) · [LLM providers](reference/llm-providers) · [Environment variables](reference/environment-variables) |
| Run in production | [Deployment](guide/deployment) · [Production checklist](ops/production-checklist) · [Full-system battery](ops/full-battery) · [Kazma Update](ops/kazma-update) · [Smoke matrix](ops/smoke-matrix) |
| Pick up code on a watched host | `python scripts/service/kazma_guard.py --reload` (wait for `Kazma is up. build …`; do not kill uvicorn by hand). `--reload` skips the crash backoff ladder. If it still waits minutes, restart **KazmaAgent** once so the guard is on the new code. |
| Move Kazma to a new machine | [Migration](ops/migration) · [Portability](ops/portability) · [Disaster recovery](ops/disaster-recovery) |
| Get server status alerts in chat | [Lifecycle notifications](guide/deployment#10-lifecycle-status-notifications) |
| Debug multi-path bugs ("X related to Y") | [Diagnosis map](ops/diagnosis-map) · [System map](reference/system-map) |
| Use tools safely | [Tools catalog](reference/tools-catalog) · [Security & HITL](guide/security-and-safety) · [Commitment Layer](guide/commitment-layer) |
| Use built-in skills (browser, calendar, docs, …) | [Native skills](guide/native-skills) |
| Send voice / images / documents | [Voice & media](guide/voice-and-media) |
| Connect MCP servers (stdio/sse/streamable_http) | [Skills, MCP & tools](guide/skills-mcp-and-tools) |
| Ingest documentation into a knowledge corpus | [Knowledge Library](guide/knowledge-library) |
| Process documents (parse, OCR, index, generate, redact) | [Document Intelligence](guide/document-intelligence) · [Phase map 0–10](guide/document-phases) |
| Run V2 memory + KB inject the recommended way | [Memory best path](guide/memory-best-path) · [Memory & RAG](guide/memory-and-rag) |
| Web search / scrape / research | [Web research](guide/web-research) |
| **New features tour** (local-first acquisition, completion alerts, durable recovery, sessions, KB) | [Recent features](guide/recent-features) |
| Email (Gmail / Microsoft / sandbox) | [Email integration](guide/email-integration) |
| Tweet via the official X API | **X Studio** (`/x`) · [X publisher](guide/x-publisher) · [X auto-reply](guide/x-auto-reply) |

## Documentation map

### Guide (concepts & how-to)

- [What Kazma is](guide/what-is-kazma) · [Quickstart](guide/quickstart) · [Architecture](guide/architecture) · [Engineering inside Kazma](guide/engineering) · [How a turn works](guide/how-a-turn-works) · [Configuration](guide/configuration)
- [Gateways & platforms](guide/gateways-and-platforms) · [CLI](guide/cli-reference) · [Skills, MCP & tools](guide/skills-mcp-and-tools)
- [Native skills](guide/native-skills) · [Voice & media](guide/voice-and-media)
- [Swarm](guide/swarm-orchestration) · [Memory & RAG](guide/memory-and-rag) · [Memory best path](guide/memory-best-path) · [Security](guide/security-and-safety) · [Commitment Layer](guide/commitment-layer)
- [Web research](guide/web-research) · [Knowledge Library](guide/knowledge-library) · [**Document Intelligence**](guide/document-intelligence) · [Document phases](guide/document-phases) · [**Recent features**](guide/recent-features) · [Email](guide/email-integration) · [X publisher](guide/x-publisher) · [X auto-reply](guide/x-auto-reply)
- [Arabic & cultural](guide/arabic-cultural-features) · [How Kazma handles Arabic](guide/arabic-engineering) · [Deployment](guide/deployment) · [Development](guide/development)
- [Troubleshooting](guide/troubleshooting-and-workarounds) · [FAQ](guide/faq) · [Glossary](guide/glossary) · [Roadmap](guide/roadmap-and-future) · [What Kazma does — a plain list](https://github.com/KazmaAI/kazma/blob/main/docs/FEATURES.md)

### Products (UI surfaces)

- [Web UI](products/web-ui) · [IDE](products/ide) · [TUI](products/tui)
- [Command Center / Swarm panel](products/command-center-swarm) · [Multi-user SaaS](products/multi-user-saas)

### Reference (exhaustive catalogs)

- [Tools catalog](reference/tools-catalog) · [LLM providers](reference/llm-providers) · [Slash commands](reference/slash-commands)
- [Environment variables](reference/environment-variables) · [API routes](reference/api-routes)
- [Skill manifest](reference/skill-manifest) · [System map](reference/system-map)

### Ops (production)

- [Production checklist](ops/production-checklist) · [**Full-system battery**](ops/full-battery) · [Kazma Update](ops/kazma-update) · [Smoke matrix](ops/smoke-matrix) · [**Diagnosis map**](ops/diagnosis-map) (multi-path X↔Y)
- [Postgres & SaaS](ops/postgres-and-saas) · [Disaster recovery](ops/disaster-recovery) · [Branch protection](ops/branch-protection)
- [Document processing ops](ops/document-processing) · [Multi-region / HA](ops/multi-region) · [OIDC](ops/oidc-setup)
- [Portability](ops/portability) · [Migration (`kazma migrate`)](ops/migration) · [WSL fixed access](ops/wsl-fixed-access)

### Skills · Security · Contributing

- Skill development & Hub sidebars in the navbar  
- [Security policy](security/security-policy) · [Vulnerability reporting](security/vulnerability-reporting)

## Engineering (not in this site)

| Path | Purpose |
|------|---------|
| `docs/audits/` | Security & architecture audits ([**2026-09-01 industrial exec**](https://github.com/KazmaAI/kazma/blob/main/docs/audits/AUDIT_DEEP_2026-09-01_EXEC.md) — waves 0–8 shipped; [industry stack 2026-08-25](https://github.com/KazmaAI/kazma/blob/main/docs/audits/AUDIT_INDUSTRY_STACK_2026-08-25.md); [memory system 2026-08-24](https://github.com/KazmaAI/kazma/blob/main/docs/audits/AUDIT_MEMORY_SYSTEM_2026-08-24.md) — M-01..M-17 closed) |
| `docs/plans/` | Implementation plans (email, [KB + research](https://github.com/KazmaAI/kazma/blob/main/docs/plans/KB_AND_RESEARCH_DEPTH_PLAN.md), [**Memory remaining**](https://github.com/KazmaAI/kazma/blob/main/docs/plans/MEMORY_REMAINING.md), [**Post-industry leftovers GOAL**](https://github.com/KazmaAI/kazma/blob/main/docs/plans/POST_INDUSTRY_NON_SAAS_GOAL.md) (done 2026-08-25; SaaS still parked), [**Chat as the product UI**](https://github.com/KazmaAI/kazma/blob/main/docs/plans/CHAT_AS_PRODUCT_UI_GOAL.md) (done 2026-08-26), [Document docs goal](https://github.com/KazmaAI/kazma/blob/main/docs/plans/DOCUMENT_DOCS_REMEDIATION_GOAL.md), [Document residuals](https://github.com/KazmaAI/kazma/blob/main/docs/plans/DOCUMENT_RESIDUALS_GOAL.md), [**Guard / ops alerting (deferred sprint)**](https://github.com/KazmaAI/kazma/blob/main/docs/plans/GUARD_OPS_ALERTING_CAUSE_QUALITY.md)) |
| `docs/audits/AUDIT_DOCUMENT_CERTIFICATION.md` | Document Intelligence certification report (historical, 2026-08-11; not a current qualification) |
| `docs/plans/DOCUMENTS_INDUSTRIAL_HARDENING_GOAL.md` | Documents hardening tracker (2026-10-13): what is implemented with evidence, and what is still open — a soak on the container profile and Postgres, multi-replica qualification, OCR on more real scans (the 48-hour soak on the default profile passed 2026-10-19; the independent review closed 2026-10-15) |
| `docs/ARCHITECTURE_AND_SYSTEM_MAP.md` | Full monorepo map (linked from [System map](reference/system-map)) |
| `docs/plans/done/DOCS_CONSOLIDATION_PLAN.md` | This docs consolidation plan (completed) |
| `AGENTS.md` | Build contract for coding agents: a short core and an index; each section is a file in `docs/agents/` (not the live Soul) |
| `CHANGELOG.md` | Sprint history |
| `docs/audits/archive/` | Archived audits (former docs-v2 / legacy trees) |

## Honesty policy

Docs distinguish **what the code does today** from **planned / library-only** features. Retired/unwired code is tracked in the audits [`UNWIRED_INVENTORY.md`](https://github.com/KazmaAI/kazma/blob/main/docs/audits/UNWIRED_INVENTORY.md) — see [Roadmap](guide/roadmap-and-future).
