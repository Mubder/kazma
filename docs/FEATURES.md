# What Kazma does — a plain list

Written from the code on **2026-09-29** for the website: every line was
checked against the source, and each names where to look. It says what exists,
not what is planned. The changes below were checked again on **2026-10-12**, the document lines on **2026-10-15** and **2026-10-21**, the additions of **2026-11-14** that day, those of **2026-11-17** that day, those of **2026-11-21** that day, and `kazma self-check` and `kazma receipt` on **2026-11-27**. The pages for 27 and 28 November 2026 were checked against the code on **2026-11-28**. The code-execution and several-people lines were checked on **2026-12-17**. Disclosures about bounded bilingual review and deployment qualification are in [Known gaps](KNOWN_GAPS.md).

**Status words.** **Shipped**: works out of the box or one setting away.
**Opt-in**: works once you install or configure the named extra.
**Partial**: works, with the limit stated. **Not built**: people ask; it is
not there.

**Who it is for.** One operator per install: Kazma is software you run for
yourself, and whoever runs an install has full control of it and answers for
what its agent does ([THREAT_MODEL.md](THREAT_MODEL.md#who-kazma-is-for-one-operator-per-install-and-the-people-they-let-in)).
Every line below describes that setup.

---

## One assistant, everywhere you talk to it

| Feature | Status | Where |
|---|---|---|
| Web chat with streaming answers, a step-by-step activity view per answer, and approvals inline | Shipped | `/chat` |
| Telegram, Discord and Slack: text, photos and documents, voice notes transcribed, approve/deny buttons, per-platform allowed-user lists | Shipped | `kazma-gateway/` |
| WhatsApp, through Meta's WhatsApp Cloud API: text, photos, documents, voice notes, approve/deny buttons, allowed numbers; Meta's signature checked on every call | Opt-in — your own Meta app, number and token; Meta allows a reply only within 24 hours of your last message; live on a real business number since 2026-11-16 | Settings → Providers & Connectors → Platform Connectors → WhatsApp |
| Native Telegram command menus and Discord/Slack `/kazma` commands | Opt-in — external application registration is required; private continuation credentials expire on restart | [Documentation](docs/ops/native-slash-commands.md) |
| Each chat app's Test diagnoses the connection: the token, the chat or channel Kazma delivers to, direct messages, allowed users, and what became of the last message a person sent | Shipped | Settings → Providers & Connectors → Platform Connectors |
| Finalized chat replies delivered without gateway tone rewriting, with one terminal persistence owner | Shipped | [Documentation](docs/guide/recent-features.md) |
| Tables in an answer are rewritten as lines for Telegram, Discord and Slack, so they read on a phone | Shipped | `kazma_gateway/chat_tables.py` |
| Explicit English/Arabic one-paragraph prose and verbatim supplied-JSON output safeguards | Partial — conservative prose layout and literal JSON copies only; no general format guarantee | [Documentation](docs/guide/recent-features.md) |
| Terminal UI, including a file editor | Shipped | `kazma-tui` |
| Command line: one-shot questions (`kazma ask`), and the Agent Client Protocol for editors (`kazma acp`) | Shipped | `kazma-cli/` |
| An MCP server: other agents can use Kazma's tools, with the same approval gate (`kazma mcp`) | Shipped | `kazma_core/mcp/server.py` |
| Other AI agents can call Kazma over A2A (agent to agent), signed in with one of your API tokens; Kazma only reads for them (web, Knowledge Library, memory) and nothing they ask is remembered | Opt-in — off until switched on | Settings → System → Agent-to-agent, [API](docs/guide/api-and-extension-points.md#a2a) |
| Install Kazma as an app on a computer or phone (its own window and icon); while Kazma restarts the app shows a page that tries again by itself | Shipped — browsers install only from https or this computer | the browser's "Install app" / "Add to Home Screen" |
| Spoken replies (text-to-speech) and speech input; click-to-play in web chat | Shipped | Settings → Voice |
| Live two-way voice in the browser through LiveKit | Opt-in | `LIVEKIT_URL` + keys |
| A side menu each person arranges: move pages between groups and inside one, rename a group, hide a page (Settings always stays), by drag and drop or with buttons a keyboard reaches; kept per account, so per person with Spaces; Reset brings the default back | Shipped | the sidebar → Arrange menu |
| English and Arabic interface, full right-to-left layout; your words, the model's replies, names and server diagnostics are shown as written, each paragraph in its own language's direction (English left to right, Arabic right to left) in either interface | Shipped | every page, the login page included |

## Models

| Feature | Status | Where |
|---|---|---|
| 35 providers in one list: OpenAI, Anthropic, Google Gemini (AI Studio or Vertex), DeepSeek, xAI, Mistral, Cohere, Z.AI, Moonshot (Kimi), MiniMax, Qwen, Perplexity, AI21, OpenRouter, Groq, Cerebras, Together, Fireworks, DeepInfra, Hugging Face, NVIDIA, SambaNova, SiliconFlow, Novita, Hyperbolic, Cloudflare Workers AI, Azure OpenAI and AWS Bedrock (each with its own Settings form), Ollama, LM Studio, vLLM, llama.cpp, LocalAI, Jan, and any OpenAI-compatible endpoint, with headers of its own | Shipped | Settings → Providers |
| Each model's context window, output limit, image and tool support and price, from your value, the provider's own model list or Kazma's catalog | Shipped | Settings → Providers & Connectors → Models |
| A model per chat: models named `provider:model`, the chat's picker and `/model` in a chat app change that chat only; one default for the rest | Shipped | chat picker, `/model`, Settings |
| Several keys per provider: a refused, spent or rate-limited key gives way to the next, and you are told; providers checked hourly in the background | Shipped | Settings → Providers → Advanced |
| Local models through Ollama and LM Studio, and any OpenAI-compatible model server on your own network (vLLM, llama.cpp, LocalAI...), with no key | Shipped | Settings → Providers, the setup guide |
| A provider's Test sends a real message through the same client chat uses, before anything is saved | Shipped | Settings → Providers |
| The backup model is checked: Settings shows which provider would answer it, refuses one nothing serves, and suggests working ones | Shipped | Settings → System → Non-stop |
| Best model per task for multi-agent workers; image questions go to a vision-capable model | Shipped | `models/selection.py`, `vision_capability.py` |
| When a model fails over to another, you are told (page + banner) | Shipped | `observability/model_fallback.py` |
| The model's thinking text, shown in the web chat in its own "Thinking" block above the answer, for every model that sends it (a reasoning field, Anthropic's thinking, Bedrock's reasoning, a think block in the text); never part of the answer, memory or the chat apps, and kept with its chat | Shipped — off until switched on; chat apps show none | Settings → System → "Show the model's thinking in the chat" |
| Token and cost per answer, each cost the model's own price or shown as unknown (you can set a model's price); a cost breaker that halts runaway spending | Shipped | chat footer, dashboard, Settings → Providers & Connectors → Models → Model details |

## Safety and control

| Feature | Status | Where |
|---|---|---|
| Dangerous actions wait for your approval — on chat, multi-agent and pipeline paths alike; unclassified tools are gated by default | Shipped | [Threat model](THREAT_MODEL.md) |
| Durable mutation receipts and keyed IDE retries that hold uncertain outcomes for inspection | Partial — shared graph, IDE and swarm executors; external or custom effects are not atomic | [Documentation](docs/products/ide.md) |
| Plans checked against memory before they act: a reminder date is anchored to what you said, not what the model guessed; catastrophic shell commands are refused before the approval card | Shipped | [Commitment layer](docs/guide/commitment-layer.md) |
| Web pages, search results, documents and recalled memory are fenced as untrusted data; the effect is measured on a public benchmark | Shipped | [Prompt injection: the numbers](INJECTION.md) |
| Secrets in an encrypted vault (AES-256-GCM); never passed to programs a tool starts; masked on every screen and API | Shipped | `security/vault.py`, `security/child_env.py` |
| A credential phrase is masked by the value's shape, in English and Arabic, in an error, an approval, the log and a weekly summary. A plain word after "is", with no separator, stays | Shipped | [What Kazma masks](docs/docs/security/safety-design.md#what-kazma-masks) |
| Protections against server-side request forgery, cross-site requests, and request floods | Shipped | `security/ssrf.py`, `kazma_ui/csrf.py`, `rate_limit.py` |
| Login by secret, local users or OIDC single sign-on; admin, operator and viewer roles | Shipped | `/login`, [OIDC setup](docs/ops/oidc-setup.md) |
| Several people on one install, each kept apart from the others | Opt-in — Spaces (below): it keeps nothing from whoever runs the machine and has not been reviewed independently. Without Spaces, everyone let in acts with the operator's authority | [Spaces](docs/guide/spaces.md) |
| Code the agent runs in an isolated container | Partial — a Docker container whenever Docker is present, else the host; a container is guaranteed only with `KAZMA_CODE_EXEC_DOCKER=force`, `kazma setup policy --container-required on`, in production or multi-user mode, or for the code of anyone but the admin once Spaces is on. E2B is opt-in | `tools/code_exec.py`, `sandbox/e2b.py` |

## Memory

| Feature | Status | Where |
|---|---|---|
| Remembers conversations and the facts in them, across chats, with when each fact became true | Shipped | [Memory](docs/guide/memory-and-rag.md) |
| Recall shows the day each memory was said, when each fact began and the value it replaced; a fact you say has ended is ended (asked first when only the model read it), and every change to what you told Kazma can be undone | Shipped | Memory page → Changes to what you told Kazma, [Memory](docs/guide/memory-and-rag.md) |
| Recall by evidence: a memory is used only when it matches the question well enough — nothing when nothing does | Shipped | `memory/recall.py` |
| Every answer shows which memories it used | Shipped | chat activity: "Memory used" |
| "About me": a short text you write, read at the start of every reply | Shipped | Settings → Memory |
| Bring your history: a ChatGPT or Claude export imported into memory, each turn at its own date | Shipped — no facts are extracted from it | Memory page → Bring your history, `kazma import` |
| Weekly topic summaries of long threads | Shipped | Memory page |
| Forget one memory or a whole chat, from the page or by asking in chat ("forget everything that mentions X" reaches every memory holding it); keep a chat out of memory; export everything | Shipped | chat menu → Memory…, Memory page, `memory_forget_mentions` |
| Works in Arabic and English, Gulf dialect included | Shipped | `memory/query_terms.py` |
| A question that names three weeks ago, this year, the start of a month, a counted stretch through today, or the Gulf "آخر كم يوم" is answered from that period, in English and in Arabic (Gulf and MSA). A month or a year that says when it was said wins over a stretch that only names the topic | Shipped | [Memory](docs/guide/memory-and-rag.md#question-time) |
| The Memory page names a week, a month and a project from the period it stored, in the page's language. A June written in Kuwait stays June on a browser set to UTC | Shipped | [Memory](docs/guide/memory-and-rag.md#months-and-projects) |
| Nothing lost by accident: archiving never erases a memory's text | Shipped | `memory/macro_sleep.py` |
| Shared memory between installs through Postgres | Partial — memories and facts mirror; each install keeps its own vectors and graph | [Postgres](docs/ops/postgres-and-saas.md) |
| A copy of the memory graph in Neo4j (installed with Express on Windows and Linux), kept in step with Kazma's own store: a fact written, changed or forgotten while Neo4j was away reaches it at the next pass; edges Kazma did not write are never touched; Neo4j sends no usage data | Shipped | [Memory](docs/guide/memory-and-rag.md), Settings → Memory |

## Knowledge and documents

| Feature | Status | Where |
|---|---|---|
| Knowledge Library: add files, web pages or whole sites; search by keywords and by meaning; Arabic-aware | Shipped | `/knowledge` |
| Knowledge crawls that run for hours: the browser is renewed between pages, a site that keeps refusing stops the crawl (Resume continues it), a refresh removes pages the site removed (gone at once, not found confirmed an hour later), and each text is stored once | Shipped | [Knowledge library](docs/guide/knowledge-library.md) |
| Documents: upload into quarantine with file-type checks; macro-enabled Office files and PDFs with scripts, outside actions, attachments or links to files and network shares are refused; text from PDF, Word, Excel, PowerPoint, HTML, Markdown, CSV and plain text, Arabic included (legacy .doc/.xls/.ppt through LibreOffice) | Shipped | `/documents` |
| OCR of scanned PDFs and images, Arabic and Arabic-Indic digits included; ruled tables on a scanned page read cell by cell | Partial — Arabic is read by the neural engine (ONNX Runtime; its models installed by `scripts/ocr_models.py install`, and built into the document worker image); without them Tesseract reads, and it does not read Arabic-Indic digits. Every OCR case of Kazma's measured corpus qualifies with the neural engine; it is measured on one real scan so far | `documents/ocr/` |
| Virus scanning of uploads | Opt-in — needs ClamAV installed; with `KAZMA_PRODUCTION=1` an upload is refused until a scan can run | `documents/malware.py` |
| Convert, split, merge and redact documents; generate reports as Word, PDF or HTML in one house style, with correct Arabic typography and each paragraph and table in its own language's direction | Shipped — full-quality Arabic PDFs need LibreOffice; without it a limited fallback, with a warning | `/documents` |
| Pictures in generated Word, PDF and PowerPoint files: placed where the text names them, with a caption, beside a slide's text; each decoded and saved again in the document worker first, with its location data and other metadata dropped; a picture on the web saved first with `download_image` | Shipped — PNG, JPEG, GIF and WebP; 40 pictures, 20 MB each | [Document rendering](docs/guide/document-rendering.md#pictures-in-a-document) |
| Untrusted documents parsed in a separate worker with memory and CPU limits; optionally one container per job, with no network and no mounts | Partial — the default worker does not confine files or network and is not qualified for hostile documents; the container profile is a Settings choice that needs Docker, and the guard runs its broker | `KAZMA_DOCUMENT_WORKER_ISOLATION`, [Document security](docs/security/document-security.md) |
| Durable document jobs: limits answered before an upload is read, outages retried, interrupted uploads rolled back after a crash, a Postgres document store backed up as one point in time | Partial — a 48-hour soak passed on the default `process` profile with SQLite stores (12,865 documents, 190 restarts, 143 injected crashes, 0 errors); not soaked on the container profile or on Postgres, and multi-replica is not qualified. An independent security review found one issue, fixed and confirmed by the reviewer | [Document processing](docs/ops/document-processing.md) |
| A hard PDF sent to a third-party parser (LlamaParse, Reducto) when local extraction is weak | Opt-in — off by default; every upload is audited first | `documents.security.remote_parse` |
| Deep web research with sources: search, read, crawl, summarize | Shipped | `/research` |
| PDFs on the web (theses, articles, reports) read as their text layer by the sandboxed document worker, in chat and in research | Shipped — up to 20 MB, no OCR on a web read (a scan is refused); Knowledge crawls leave PDFs out | [Web research](docs/guide/web-research.md#pdf-sources) |
| Web search through SearXNG (self-hosted metasearch, installed with Express on Windows and Linux) | Shipped | `tools/web_search.py` |
| Search falls back to Bing, then Wikipedia's full-text search, when an engine answers with nothing or with results not about the query | Shipped — an answer counts only when at least half its results hold a word of the query | [Web research](docs/guide/web-research.md#stronger-search-searxng) |
| Web pages are read on your own machine: fetched directly, or rendered in a local browser when they need JavaScript; hosted reading services (Firecrawl, Jina) are used only if you allow them | Partial — the fully network-isolated browser needs Linux; on Windows the browser runs in a less isolated mode, not yet qualified for very long runs | [Web research](docs/guide/web-research.md) |
| Research and crawls survive a restart: every step is recorded, and an interrupted run continues where it stopped | Shipped — the storage for runs and reports is capped; a step whose outcome is unknown is never repeated by itself | [Web research](docs/guide/web-research.md) |
| An alert when research or a crawl finishes, linking to its saved results, and a warning when one stalls, recovers or ends early | Shipped — on by default; alerts reach your chat apps once an alert route is set | Settings → System → Web acquisition |
| What each paid web service used, its errors and its balance, in the web page, chat, command line and terminal app | Partial — a balance or charge a service does not report is shown as unknown; a balance is refreshed only when you ask | [Web research](docs/guide/web-research.md) |
| Crawls and research respect each site's robots.txt and pace their requests to every site | Shipped — a site whose robots.txt cannot be read is not crawled; switching the check off is shown | [Web research](docs/guide/web-research.md) |
| Scraping through a rotating residential proxy | Opt-in — allowed by name in the web acquisition settings, then set up in Settings | Settings → System → Proxy |
| Image generation (Pollinations with no key; OpenAI GPT Image, Flux with keys) and image understanding | Shipped | `tools/image_gen.py` |

## Work on code

| Feature | Status | Where |
|---|---|---|
| Web IDE: browse, edit, patch, run, git — every write through the approval gate | Shipped | `/ide` |
| Clone and switch repositories; the agent always works in the active one | Shipped | `/workspace` |
| GitHub: branches, commits, pull requests and issues, through a GitHub App or a token; read-only history and diffs (`git_log`, `git_diff`) need no approval | Shipped | `git_github_manager` skill |
| Code search across the repository (ripgrep plus symbols) | Shipped | `kazma_core/code_index/` |
| Steer a running task (`/steer`), abort it, plan first (`/plan`), long missions (`/long`) | Shipped | chat commands |
| Rewind or branch a conversation from any earlier step | Shipped | `/replay`, `/fork`, [Time travel](docs/guide/time-travel-and-replay.md) |

## Many agents at once

| Feature | Status | Where |
|---|---|---|
| Six ways to run workers: dispatch, broadcast, pipeline (with approval checkpoints), fan-out with voting, consult, conditional | Shipped | `/swarm`, `kazma swarm` |
| A swarm task keeps its place until its ending is stored. A task whose ending is recorded is not active to a caller while that write is still in flight | Shipped | [Swarm](docs/guide/swarm-orchestration.md#admission-slot) |
| Workers created on demand from templates — none need registering first | Shipped | `swarm/autoscaler.py` |
| Circuit breakers, retries, timeouts and output checks per worker | Shipped | `swarm/reliability.py` |
| Durable multi-step runs through Temporal | Opt-in | `swarm/durable_temporal.py` |
| A council: two to nine models discuss one subject in rounds after a blind opening, you write as the tenth seat; each seat bound to its exact model, a spending cap reserved per call, points worked out by code and marked not proven (stage 1: no web or sources) | Shipped | [Council](docs/guide/council.md), `/council` |

## Automation and connected accounts

| Feature | Status | Where |
|---|---|---|
| Reminders and scheduled tasks, delivered to the chat you asked from | Shipped | `/scheduled` |
| Ready-made automations in one click: a morning briefing, inbox triage, a weekly report, a news digest; each only reads | Shipped | `/scheduled` |
| X (Twitter): drafts, schedule, post through the official API, reply to mentions | Shipped | `/x` |
| The whole X API through the official API: every operation of X's own spec found, read or done (search, followers, likes, lists, bookmarks, direct messages, Spaces, streams...), each write asked on a card that names it; photos, GIFs and videos on posts; the app's Bearer token and Sign in with X (OAuth 2.0) besides the four keys | Shipped | Settings → X; `x_api_operations`, `x_api_read`, `x_api_act`, `x_upload_media` |
| X subject setup, scoped Support/Against, reply language and optional profanity; previews and model compatibility tests | Shipped | Settings → X; `/x` Conversations |
| X posts drafted from your brief and up to three reference documents you name (for example the page describing Kazma), in X Studio or by asking in chat; each draft is fact-checked against them and saved for review, never sent; posts have their own length setting | Shipped | Settings → X → Reference documents and Post length; `/x` Composer; `x_draft_posts` |
| Email (Gmail, Outlook) and calendar (Google, Microsoft) | Shipped | Settings → Email |
| More than one mail account (several Gmail, Outlook or IMAP), each with its own calendar, named in chat by name or address | Shipped | Settings → Email → Other accounts |
| Skills from the open agentskills.io ecosystem: search, install from GitHub, signed and verified | Shipped | `/skills` |
| MCP tools from any MCP server (stdio, SSE, streamable HTTP) | Shipped | `/mcp` |

## Shared with people you know: Spaces

Off until the owner of an install switches it on (`kazma spaces migrate --switch-on`). It keeps the people who
use an install apart from each other, never from the person who runs the machine, and it has not been reviewed
independently ([Spaces](docs/guide/spaces.md#what-spaces-does-not-promise)).

| Feature | Status | Where |
|---|---|---|
| A private space for each person: their own chats, memory, documents, files and connected accounts, which no other person on the install can open, the admin included | Opt-in — switch Spaces on; whoever runs the machine can still read its disk | [Spaces](docs/guide/spaces.md#what-a-space-keeps-apart) |
| Shared spaces, where several people talk with Kazma in the same chats; a colour and a name on each person's messages; what you say about yourself is kept as yours | Opt-in — the admin makes a shared space and adds its people | Settings → People → Shared spaces |
| Move your own chat, document or file into a shared space and back out; Kazma never moves one by itself | Opt-in — a chat someone else wrote in, or a file someone changed, stays | [Moving](docs/guide/spaces.md#moving-a-chat-a-document-or-a-file) |
| Features, tools, models and a daily spending limit per person; the admin sees what each person spent, never what they asked | Opt-in | Settings → People |
| Invitation links that make one account, work once and end within 72 hours | Opt-in | Settings → People |
| Each person links their own Telegram, Discord, Slack or WhatsApp; a group works in one shared space | Opt-in — the admin sets up the bots | [Chat apps](docs/guide/spaces.md#chat-apps) |
| A person's own model key, used for their work only and shown to nobody | Opt-in | Settings → My account |
| Export a space sealed with your own password, delete a shared space, or move one to another Kazma | Opt-in — moving is not done yet on a Postgres install | [Taking your space with you](docs/guide/spaces.md#taking-your-space-with-you-and-deleting-it) |

## Running it

| Feature | Status | Where |
|---|---|---|
| A supervisor that restarts on real failure, reloads gracefully and pages you over Telegram | Shipped | `scripts/service/kazma_guard.py` |
| Kazma Watch: a watcher outside the computer, on your own Cloudflare account, that tells you on Telegram when the machine, the tunnel or Kazma stops answering; set up in one command | Opt-in — a free Cloudflare account and a Telegram bot | `kazma observer setup`, [Outside watch](docs/ops/outside-watch.md) |
| Report a problem from anywhere: you see the whole report first, and it holds nothing private (a chat only if you tick it) | Shipped | Report a problem in the account menu, `kazma report`, `/report` |
| The port of Kazma's page chosen at install (9090 by default) and changed later with one command; the supervisor and every `kazma` command follow it | Shipped | `kazma setup port`, [Quickstart](docs/guide/quickstart.md) |
| On Windows, Kazma installs its own container engine (Docker as a service in a WSL distro of its own), which starts at boot with nobody signed in; Docker Desktop stays a choice | Shipped | `kazma setup engine`, Settings → System, [Quickstart](docs/guide/quickstart.md) |
| An install whose containers run on Docker Desktop moves them to Kazma's engine in one command: only Kazma's own, their data checked file by file, and everything put back if a step fails | Shipped | `kazma setup engine --move-from-desktop`, [CLI reference](docs/guide/cli-reference.md) |
| Kazma's container engine stops its containers cleanly when Windows shuts down or restarts, so nothing they just wrote is lost | Shipped | `kazma setup engine` |
| When an update leaves Docker stopped, the supervisor starts it again (Kazma's own engine or Docker Desktop) and then the stopped containers Kazma uses (never another project's) | Shipped | `kazma_guard.py --status`, [Document processing](docs/ops/document-processing.md) |
| One status card per restart: how long Kazma was down and whether each chat app connected (start and stop messages are optional) | Shipped | Settings → Alerts → Server status messages |
| Backups of everything every 6 hours, snapshotted locally and offsite (restic), checked daily, with a weekly restore rehearsal of the database; a zip copy to a cloud provider that keeps only the newest N copies | Shipped | [Disaster recovery](docs/ops/disaster-recovery.md) |
| A copy of every backup in a folder you choose (another drive, a USB disk or a network share), encrypted with the backup passphrase; a disk that is not plugged in never fails a backup | Shipped | Settings → Backup → A copy on another drive, [Disaster recovery](docs/ops/disaster-recovery.md) |
| Move an install to another machine or OS in one bundle | Shipped | `kazma migrate` |
| Back up your settings to a file and restore them: you see what will change first, the keys you have are never replaced, a lost key comes back from the vault without typing it, and the restore can be undone | Shipped | Settings → System, [Configuration](docs/guide/configuration.md#settings-backup) |
| Health checks that make a real round trip; alerts to Telegram, Discord or Slack; a daily digest and a weekly resilience report | Shipped | `/health/deep` |
| A daily check crawls one known page for real and renders it in Kazma's own browser; a failure is an alert the same day | Shipped | Settings → System → Web acquisition |
| Old chat step history pruned on a schedule you set | Shipped | Settings → System |
| Every task Kazma runs is watched (chat turns, swarm tasks, scheduled jobs, documents, research and crawls, X posts, memory, maintenance): when one stalls, gets stuck or fails, a card in the chat it started from offers Retry, Cancel, Dismiss or Ask Kazma to diagnose; one optional automatic first step | Shipped | [Running work](docs/guide/running-work.md), `/runs` |
| Deleting a chat ends that chat's running and waiting work. Archiving ends only what it is waiting on. A chat app's Approve does not run after the chat is deleted. Another chat on the same thread is left alone | Shipped | [Running work](docs/guide/running-work.md#when-a-chat-goes-away) |
| Postgres for settings, chats, tasks and checkpoints; SQLite with no setup | Shipped | [Postgres](docs/ops/postgres-and-saas.md) |
| Admin answer-quality signals without storing answer text in the signal record | Shipped | [Documentation](docs/guide/api-and-extension-points.md) |
| Prometheus metrics; OpenTelemetry and Langfuse traces | Shipped / Opt-in | `/metrics`, [OpenTelemetry](docs/ops/opentelemetry.md) |
| A Windows installer: no git and no terminal; it installs a release and runs the same setup, and `kazma update` keeps it current from each release's signed source | Partial — from the release after 0.21.2; Windows shows a SmartScreen notice for installers that aren't signed yet, and signed releases are on the way | [Quickstart](docs/guide/quickstart.md#windows-installer) |
| Updates in one command: on a supervised install it waits for the chats to go quiet, stops Kazma, installs and starts it again | Shipped | [`kazma update`](docs/ops/kazma-update.md) |
| Updates install the package versions Kazma was tested with, and every release is tested as an upgrade from the one before | Shipped | [`kazma update`](docs/ops/kazma-update.md) |
| Uninstall: takes off what setup put on; your data is kept unless you ask, and then moved aside (Kazma's database backed up first) | Shipped | `kazma uninstall`, [CLI reference](docs/guide/cli-reference.md) |
| A Postgres install moves to a new major version in one command, put back if a step fails | Shipped | `kazma setup postgres --upgrade`, [Postgres](docs/ops/postgres-and-saas.md) |
| Active-passive recovery preparation with one active runtime owner, fencing and paired backups | Partial — target-cluster drills are required; shared Postgres alone does not qualify concurrent runtimes | [Documentation](docs/ops/multi-region.md) |
| Fault injection to test retries and failover: slow or failing model calls, tool calls and reply saves (other targets have no injection point yet); off unless enabled | Opt-in | `KAZMA_CHAOS_ENABLED`, [Chaos testing](docs/ops/chaos-testing.md) |

## Trust you can check

| Feature | Status | Where |
|---|---|---|
| Every release signed with Sigstore, with build provenance (SLSA) and a list of everything inside it (SBOM); `kazma update` installs only a release whose signature holds | Shipped — from 0.21.2 on | [Supply chain](SUPPLY_CHAIN.md) |
| Installs and updates use the exact package versions Kazma was tested with, each checked by its hash | Shipped | [`kazma update`](docs/ops/kazma-update.md) |
| Checked on every change: CodeQL and SonarCloud code scanning, fuzzing of the code that reads outside text, and the test suite's coverage published on Codecov | Shipped | the README's badges |
| OpenSSF Best Practices passing badge (100%) and an OpenSSF Scorecard published weekly | Shipped | [bestpractices.dev](https://www.bestpractices.dev/projects/16743), the README's badges |
| A defensive security review of the whole code base, every gap it found fixed with a test | Shipped — 2026-11-15; the independent outside review is still to come | [Safety design](docs/docs/security/safety-design.md) |
| A read-only report you run: health, the security report, whether the latest backup can be restored now, the installed skills' signatures, the release signature, and which known gaps match this install's settings | Shipped — you run it; it does not run at startup. A check that did not run is reported as not run, never as passed. Where this install keeps no signature bundle, the release check is not applicable (a release install is not called a source checkout); a bundle that is present is still checked. The dependency check says so when it asked OSV. An empty or mistyped data folder is reported and not created. The command creates nothing, including Kazma's home folder | [`kazma self-check`](docs/guide/cli-reference.md#kazma-self-check) |
| A signed receipt of one run (`kazma receipt`), and a check of that file (`kazma verify-receipt`) with a public key or this install's key | Partial — one run is one turn, and the turn journal lives in the server process, so a separate command says the turn was not recorded instead of listing the whole chat; a memory record is keyed by a hash the command cannot rebuild; values are masked by name, by shape (including Arabic credential labels) and by vault value; a commitment result is a digest. A valid signature proves the key's holder wrote the file and it is unchanged, and does not prove an outside effect happened exactly once. The key is made once for this install and stays in the vault. With Spaces enforced, another space's run is refused. This is not signed delegation between agents | [CLI reference](docs/guide/cli-reference.md#kazma-receipt) |

## Not built

- A paid bug bounty (responsible disclosure only — [SECURITY.md](../SECURITY.md)).
- Cryptographic trust tiers for skills beyond HMAC verification, and signed delegation between agents.
- A security self-check at every start: the hardening report runs only when you ask for it.
- A security audit of multi-tenant, internet-facing deployments. Kazma is built for one trusted operator; what that means is written down in [THREAT_MODEL.md](THREAT_MODEL.md#who-kazma-is-for-one-operator-per-install-and-the-people-they-let-in).
