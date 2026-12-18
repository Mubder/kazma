---
id: faq
title: FAQ
sidebar_label: FAQ
description: Kazma FAQ — code-audited reference (unified docs, v0.9+)
---
> This page is published at [kazma.ai/docs/faq/](https://kazma.ai/docs/faq/) ([Arabic](https://kazma.ai/ar/docs/faq/)).

> Short answers to the questions operators and integrators actually ask.

---

## General

### Is Kazma production-ready?

The core agent, swarm orchestration, HITL gates, gateways, and chat memory (V2 cognitive engine — bi-temporal beliefs + per-turn PPR recall + auto-store) are implemented and wired. Install `pip install -e ".[rag]"` for full vector recall. Treat the safety layer as production-grade; memory is production-usable on single-node with health monitoring (see [Memory & RAG](memory-and-rag)).

### What language is the UI in by default?

Arabic, RTL (`agent.language: ar`, `agent.rtl: true`). Set to `en` for English. **Language** in the web app's account menu sets it per browser without a restart, and saves it on your account, so another browser or a private window signs you in to your own language.

### What's "Kazma" mean?

The name is **Kazma** in Latin script and **كاظمه** in Arabic. The Majlis protocol (`majlis.py`) implements Gulf Arabic conversational rhythms.

### Is web live voice a phone-call (duplex)?

The Live button runs live voice on `/ws/voice`: same LangGraph brain, same
chat thread/journal as typed messages, and you can interrupt while it talks.
TTS speaks only the final reply, one sentence clip at a time. **Typed** web
chat does **not** auto-play TTS — click **🔊** on the message. With LiveKit
configured (`LIVEKIT_URL` + API key/secret) the browser also gets WebRTC
echo cancellation and TTS is published into the room. Telegram/Discord/Slack
stay voice notes (`tts_reply` only after a voice inbound). See [Voice & media](voice-and-media). OpenAI Realtime /
Gemini Live are **not** used as the brain (and are skipped as codecs).
API keys stay on Settings → Providers; Whisper is picked on Settings → Voice,
not as the active chat model.

### Does `"barcode"` pick the coding model?

No. Classification uses word boundaries. An explicit
`models.defaults.code` (Settings → Models) wins over keyword routing.
`KAZMA_MODEL` still wins over both.

### Can an MCP server make Kazma call the LLM (sampling)?

Not automatically. Default off (`KAZMA_MCP_SAMPLING`). When on, you get a
HITL Once card; the sample call has **no tools**. Resource reads are fenced.
See [Skills, MCP & tools](skills-mcp-and-tools#57-resources-prompts-sampling-roots).

### Can I run the agent without the web server?

Yes. `kazma ask "…"` runs the LangGraph supervisor in-process (no uvicorn). Tokens stream to stdout; tool lines go to stderr. On a TTY, danger tools prompt `y/N`. Piped stdin / `kazma ask -` fail closed unless `--yolo`. Editors host Kazma with `kazma acp` (Agent Client Protocol: live `session/update` + `session/request_permission`). See [Quickstart](quickstart#kazma-ask-no-web-server) and [CLI Reference](cli-reference).

### How do I connect Gmail or Microsoft email?

See [Email integration](email-integration). Sandbox works with no setup.

**Settings → Email** (`/settings?tab=email`) has a mode switcher per provider: **OAuth | IMAP | POP**.

| Provider | Recommended | Alternatives |
|----------|-------------|--------------|
| **Gmail** | Browser **OAuth** (Gmail API) — Google Cloud OAuth Web client + Test user + `gmail.modify` scopes | IMAP/POP with a **Google App Password** (not your normal password) |
| **Microsoft 365** | Browser **OAuth** (Graph) or device-code fallback | IMAP/POP to `outlook.office365.com` if the tenant still allows basic auth |

Mutating tools (`email_send`, `email_delete`, `email_categorize`) need HITL approval. If Gmail returns **403 insufficient scopes**, add Gmail scopes on the OAuth consent screen, Disconnect, and Connect again.

### How does Kazma tweet on X?

Official X API only — [X publisher](x-publisher). Create a Read + Write app at developer.x.com, put the **four OAuth 1.0a keys** in **Settings → X** (not chat). Compose on **X Studio** (`/x`): Post now, Schedule, reschedule, thread hops, delete. Your click on that page is the approval. Chat tools (`x_post`, `x_schedule_post`, `x_delete_post`) still need a HITL card (YOLO cannot skip). **All clocks** on Studio opens `/scheduled` (cron + X together); the Studio planner is X-only. Kill-switch: `KAZMA_X_POST=0`.

**Mentions / auto-reply** is separate: [X auto-reply](x-auto-reply). Start in draft mode. A mention that matches no subject is drafted as Objective. Different targets are answered together; opposite sides of one target are held. Stranger `#Open` markers cannot grant authority. Unattended publishing needs a current human-reviewed bilingual qualification report; `KAZMA_X_REPLY=0` disables replies.

### How do I make the agent research the web?

Ask in **chat** (e.g. “Research X and cite sources”), or send **`/research deep <topic>`** (`/research <topic>` too): Kazma turns it into a chat message asking for a deep research report, so the same agent runs it with its tools and approvals, through `run_research_pipeline` or `start_deep_research`. `/research` alone answers with its usage. The **Research** page (`/research`) starts a deep run without chat, and **`/swarm research …`** dispatches to the swarm. The agent uses `web_search`, `read_url` / `read_url_to_file`, optional `crawl_site`, and `digest_research_file`. See [Web research](web-research).

### Why is a long page truncated?

`read_url` returns a **window** (default 16k, env `KAZMA_READ_URL_MAX_CHARS`) and supports `offset` / `max_chars` paging. For the full page, use `read_url_to_file` then `digest_research_file` or `read_research_chunk`. Graph results for research tools allow a higher truncate cap (`KAZMA_TOOL_RESULT_RESEARCH_MAX_CHARS`).

### How do I process PDFs / Office docs securely?

Use **Document Intelligence** — not a one-off script path:

1. Web: open **`/documents`**, upload, wait for state `ready`.
2. Agent: `document_import` (workspace-safe path) → `document_read` / `document_index`.
3. Chat gateway: `/documents list|read|…` (alias `/docs`).

Content is sniffed, parsed out-of-process, fenced for the LLM, and stored
content-addressed. PDFs with scripts, outside actions, attachments or links to
files and network shares are refused. The default worker is a child process
with memory and CPU limits but no filesystem or network confinement; for
documents you do not trust, run the `container` profile
(`KAZMA_DOCUMENT_WORKER_ISOLATION=container`: one container per job, no
network, no mounts). See [Document Intelligence](document-intelligence) and
[Document security](../security/document-security).

### What’s the difference between `generate_pdf` and `document_import`?

| Path | Skill / API | Stores |
|------|-------------|--------|
| **Simple / legacy** | `document-generator` tools (`generate_pdf`, …) | Files under `kazma-data/documents/` — no durable jobs/ACL |
| **Platform** | `document-platform` tools + `/api/documents/*` | Opaque IDs, jobs, tenants, restart-safe pipeline |

Prefer the platform for multi-user or production document work.

### How do I index an uploaded file into Knowledge Library?

After the document is `ready`: UI **Index** with a `library_id`, or
`document_index` / `POST /api/documents/{id}/index`. Auto-index is **off** by
default. Search with `document_search` or library tools. See
[Knowledge Library — document bridge](knowledge-library#document-intelligence--library-bridge).

### Why is convert / redact failing?

Optional engines may be missing. Install `pip install -e ".[document-platform]"`
and check `GET /api/documents/health` (renderers/mutators readiness). API returns
truthful **422/503** when degraded. In the `container` worker profile the
engines are the worker image's, not the host's: the health check reports what
the image has, a broker that is not ready answers the retryable
`worker_isolation_unavailable`, and `GET /api/documents/ops/readiness` shows
`document_worker_image_outdated` when the image was built from other document
code than Kazma runs (rebuild it and restart the broker).

### How do I enable malware scanning?

Kazma does not install ClamAV with pip. It scans through ClamAV's daemon (`clamd`) when one answers, and runs `clamscan` otherwise. Settings → Documents sets the mode (`auto`, `on`, or `off`) and the fail-closed switch. Readiness reports `malware.available`.

With `KAZMA_PRODUCTION=1`, fail-closed is on. A missing scanner, a missing virus database, or a scanner error rejects the upload. A queued job is scanned again before it is parsed (today's policy, not the one at upload); when that scan cannot run, the job is held and retried, then dead-lettered — never marked as unsafe content.

**Linux and Docker.** The image installs `clamav`, fetches the signatures when it is built, and its entrypoint starts `freshclam`'s daemon, which refreshes them 12 times a day. On a host, `kazma setup system` installs the distro ClamAV packages, keeps the signatures current with the distribution's service (`systemctl enable --now clamav-freshclam`) and starts the scanning daemon (`clamav-daemon` on Debian and Ubuntu, `clamd@scan` on Fedora). The container scans with `clamscan`.

**Windows.** From an elevated terminal (Run as administrator):

```powershell
kazma setup system
```

It installs ClamAV with winget if it is missing (`Cisco.ClamAV`, in `C:\Program Files\ClamAV`, a folder winget does not add to `PATH`; Kazma finds it there), makes its `freshclam.conf` from the sample without the `Example` line freshclam refuses, creates the `database` folder, downloads the signatures once and checks they are there, schedules the daily refresh (`KazmaFreshclam`), and installs and starts ClamAV's daemon as the `clamd` service (its `clamd.conf` made from the sample, listening on 127.0.0.1:3310). It needs the elevated terminal because it writes into `C:\Program Files\ClamAV`. Nothing goes on `PATH`.

Running `freshclam` once is not enough: new signatures come out several times a day, and a database more than 7 days old degrades document readiness (`malware_signatures_stale`). `kazma setup system --check` says "ok" for ClamAV only when the signatures are under 7 days old and the daily refresh's last run succeeded; otherwise it says what is wrong and what fixes it. Kazma also alerts when the refresh fails or uploads are refused because no scan can run.

Kazma uses the daemon only when it answers; without one every scan runs `clamscan`, which loads the whole signature database first (7-35 s per scan; the daemon answers a small file in milliseconds). `kazma setup system --check` and `kazma doctor` say whether the daemon answers. Readiness shows `malware.available` true, `scanner` `clamd` (or `clamscan`), and `malware.signatures` with the database's build date and age in days (`stale` past 7). Kazma reads the age on every check, so a `freshclam` run shows there without a restart.

---

## Providers & models

### Which LLM providers work?

Ten presets ship: OpenAI, Anthropic, DeepSeek, Google Gemini (ADC), xAI, OpenRouter, Ollama, LM Studio, NVIDIA NIM, Custom. Any OpenAI-compatible endpoint works. See [Configuration → provider presets](configuration#52-built-in-provider-presets).

### Do I need LiteLLM?

No. Kazma never `import litellm`. An optional **proxy** is enough: set
`KAZMA_LITELLM_URL=http://127.0.0.1:4000` (or `llm.gateway.url`). Only
OpenAI-compatible providers (OpenAI, DeepSeek, Groq, NIM, …) go through it.
Anthropic / Azure / Bedrock / Gemini stay native. Local Ollama / LM Studio
stay direct unless `KAZMA_LITELLM_LOCAL=1`. Kill-switch: `KAZMA_LITELLM=0`.
You can still point a single provider's `base_url` at the proxy instead.

### Why doesn't `DEEPSEEK_API_KEY` / `ANTHROPIC_API_KEY` work?

They're in `.env.example` but **no code reads them**. Key those providers via the ConfigStore provider list or `kazma.yaml`. Only `OPENAI_API_KEY` and `KAZMA_API_KEY` are generic env-var fallbacks.

### How do I switch models safely?

Use `set_active_model()` (auto-switches provider) or the Web UI / `POST /api/provider/switch`. Never set model without provider — `get_client()` auto-corrects, but explicit is safer.

### How do I use a local model?

Point the provider at Ollama (`http://127.0.0.1:11434/v1`) or LM Studio (`http://localhost:1234/v1`). No API key needed — dummy keys are injected automatically.

---

## Memory & RAG

### Why doesn't my agent remember things?

By default, memory **is** automatic:

1. **Per-turn RAG** injects relevant past facts on every user message (`memory.per_turn_retrieval`).
2. **Auto-store** writes durable user facts (and optional turn snapshots) after each reply (`memory.auto_store`).
3. The LLM can also call `memory_store` / `memory_search` tools explicitly.

If recall is empty: install the RAG extra (`pip install -e ".[rag]"`), confirm Dashboard memory health is `ACTIVE`, and ensure `memory.enabled` is true (TUI Settings or `kazma.yaml`). See [Memory & RAG](memory-and-rag).

### Is the "4-layer memory" real?

That was the **V1** stack (`UnifiedMemoryAdapter`: Chroma L1 + graph L2 + FTS5 L3 + sqlite-vec L4, RRF-blended). V1 was **removed** in the V1→V2 cutover. The current and only stack is the **V2 Cognitive Engine** — bi-temporal belief graph + 4-tier episodes + Local Ego-Graph PPR recall (`memory/recall.py:recall()`). It is the chat default for per-turn recall, tools, auto-store, and compaction.

### Do I need to install ChromaDB?

V2 recall on **one node** uses **sqlite-vec** (bundled via the `[rag]` extra), not ChromaDB. When `KAZMA_DATABASE_URL` (or the memory state DSN) is set, dense search auto-selects **pgvector** (`KAZMA_PGVECTOR=0` keeps sqlite-vec). Install `pip install -e ".[rag]"` for local embeddings (sqlite-vec + sentence-transformers; chromadb is still pulled in for embedder types and the semantic router). Without embeddings, V2 degrades to FTS5-only episode search; the Dashboard memory health board shows what is available.

### Why is `tiktoken` mentioned if it's not a dependency?

`TokenCounter` uses `tiktoken` if installed, else a chars/4 heuristic. Install it yourself (`pip install tiktoken`) for accurate counts.

---

## Safety & HITL

### A danger tool executed without asking — why?

Three things to check (see [Troubleshooting §3](troubleshooting-and-workarounds#3-hitl--safety-issues)):

1. Was `hitl_config` passed to your graph build? (Custom builds via `create_supervisor_graph()` without it = dormant gate.)
2. Is the tool on the **right** danger list? (Three lists: yaml, `_EXTENDED_DANGER`, `classify_mcp_tool`.)
3. Is `allow_headless_danger=True` set? (Should be `False` in production.)

### Why does Kazma refuse to change its own code?

Kazma's tools never change the code of the install the server runs from: its packages, scripts, tests, configuration templates and documents (everything its repository tracks), `.git`, its virtual environment and the caches a test run leaves. A file write, a patch, `shell_exec` (anything but a plain reader such as `cat`, `grep` or `git log`), `python_exec` on the host, the git tools, the test runner, the package installers, downloads and research saves all refuse such a path before they act, in English and Arabic, and say where the work belongs: the developer's own checkout, then a deploy. Reading Kazma's code is still fine. Programs that look upward for their project are judged by what they find: from Kazma's default sandbox (`kazma-data/workspace`, inside the install folder) `git`, `uv`, `pytest` and `ruff` would otherwise reach the install itself. On 2026-12-01 the agent fixed a real bug by editing its running install and running pytest there; the changed files and the folders the run left stopped every deploy.

Your own files in the install folder (notes, research, downloads), the data folder and Kazma's home are not its code. A workspace that is the install folder keeps working on them; a projects folder of its own outside the install is the better home for a workspace. To let Kazma change its own install anyway, turn on **Settings → Safety → Let Kazma change its own install** (admin only, off by default). A change then goes through only when you approve it on its own card in a chat, each time; a YOLO window, a standing grant, approvals turned off, or a card from the IDE, the swarm board or `kazma mcp` never lets one through.

### Do I need `KAZMA_SECRET`?

**Yes** for any non-localhost deployment. It protects `/api/approve`. Without it, approval endpoints are unauthenticated. `kazma serve` only binds `0.0.0.0` when it's set.

### Are skills cryptographically signed?

Yes. `kazma hub sign` writes an HMAC-SHA256 signature; the loader verifies it fail-closed with `hmac.compare_digest`. See [Skills, MCP & Tools](skills-mcp-and-tools#cryptographic-signing).

### Are MCP servers authenticated?

Only SSE transport (bearer/custom header). **Stdio has no auth** — sandbox it.

---

## Swarm

### How do I run a multi-worker task?

```bash
kazma swarm dispatch researcher "summarize X"
kazma swarm fanout --workers a,b,c --aggregation vote "question"
kazma swarm pipeline --workers researcher,builder "build Y"
```

See [CLI Reference → swarm](cli-reference#6-kazma-swarm).

### Why did my handoff loop break with an error?

Handoffs are capped at depth 5 and 2 visits per worker (`handoff_guards.py`). A→B→A→B… is intentionally blocked. Legitimate A→B→A *return* handoffs work (2 visits allowed).

### Is there Prometheus?

No. Metrics are in-memory + SQLite. See [Roadmap](roadmap-and-future#8-observability).

---

## Deployment

### Docker or bare metal?

Docker Compose is the primary path. Bare `kazma serve` works for single-host dev. See [Deployment](deployment).

### Can I deploy on Cloudflare Pages / edge?

No. Kazma is a stateful Python service. Don't attempt serverless packaging.

### Is there a Kubernetes manifest?

No. The old `kubernetes/` files described a separate Hub service this repo never built, and were removed. [Deployment §4](deployment#4-kubernetes) lists what a manifest for the main agent needs.

### Why does the container bind 0.0.0.0?

Required inside Docker so the published port reaches the service. Docker's network isolation is the security boundary (explained in the Dockerfile comment). For bare metal, use `127.0.0.1` + a reverse proxy.

---

## Concurrency

### I got "database is locked" — what now?

WAL + `busy_timeout=5000` is set everywhere. You likely have a long write transaction or a second connection. Use `batch_set()` for multi-key writes and always use `get_config_store()`. See [Troubleshooting §4](troubleshooting-and-workarounds#4-sqlite-concurrency).

### Can I run multiple Kazma processes on the same DB?

Not recommended. WAL allows one writer. If you scale horizontally, give each process its own `kazma-data/` or shard by tenant.

---

## Documentation audit notes

This FAQ reflects verified behavior. If an answer here contradicts older README text, this FAQ is the accurate one as of v0.9+.
