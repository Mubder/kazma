---
id: diagnosis-map
title: Diagnosis map (multi-path systems)
sidebar_label: Diagnosis map
description: X-relates-to-Y map of dual paths, shared elements, and first places to look when debugging Kazma
---

# Diagnosis map — multi-path systems

> This page is published at [kazma.ai/docs/diagnosis-map/](https://kazma.ai/docs/diagnosis-map/) ([Arabic](https://kazma.ai/ar/docs/diagnosis-map/)).

**Purpose:** When a bug “touches many files,” this doc answers: **what is the same element**, **how many paths serve it**, and **where to look first**.

**Audience:** operators, contributors, and coding agents.  
**Companion:** narrative [Architecture](../guide/architecture) · full module catalog [`docs/ARCHITECTURE_AND_SYSTEM_MAP.md`](https://github.com/Mubder/kazma/blob/main/docs/ARCHITECTURE_AND_SYSTEM_MAP.md) · agent rules [`AGENTS.md`](https://github.com/Mubder/kazma/blob/main/AGENTS.md).

> **How to use:** find the **symptom** in §1 → open the **element** in §2–10 → apply the **invariant** and **verify** step.  
> If you change a multi-path element, update **this page** in the same PR.

---

## 0. Mental model (one brain, many mouths)

### Answer-quality review signals

The Dashboard's answer-quality panel reads the administrator-only
`GET /api/dashboard/answer-quality`. Its metadata ledger is written off the
event loop at the shared graph terminal node (`agent/graph_respond.py` →
`observability/answer_quality.py`) for Web and gateway turns. It stores flags
and turn/chat identity, with no prompt, answer or tool-argument content, for
30 days and at most 10,000 turns. Recent signals link to existing chats.

Empty drafts, tool-argument rechecks and plan blocks can have valid or repaired
outcomes: inspect the linked turn rather than treating a counter as an accuracy
grade. Paragraph checks cover explicit English/Arabic one-paragraph prose only;
code, lists, JSON and quoted layouts opt out. Pauses, cancellations and usage
commands are outside this graph-terminal ledger. Storage errors show unavailable
and do not block reply delivery. This panel sends no external notifications.

```
User surfaces          Identity                 Brain                    Execution              Safety
─────────────          ────────                 ─────                    ─────────              ──────
Web SSE                session_id               build_supervisor_graph   UnifiedToolExecutor    HITL A graph interrupt
Web WS    ──►          ≠ thread_id   ──►        (LangGraph)       ──►    LocalToolRegistry ──►  HITL B swarm bus
Telegram/Discord/Slack gw-{platform}-…          checkpointer             IdeService._call_tool  HITL C pipeline
TUI / CLI              active_thread.*          agent_runner             MCP + native skills    YOLO / grants
```

**Golden rules**

1. Platform IDs never enter LangGraph state (gateway restores them on reply).  
2. Model **and** provider switch together (`model_registry`).  
3. Danger tools pass **one of** three HITL **execution** paths; **decision** truth is `hitl_gates.db`. Swarm FanOut is **tri-state**, not first-wins.  
4. Workspace root has **one** resolver: `workspace.binding.resolve_active_root()` (also `file_write._get_workspace`).  
5. Runtime settings SoT is **ConfigStore** (`get_config_store()`), not ad-hoc files.  
6. Turn Delivery: `close_turn` is the only closer; the client **projects**. No second painter.  
7. HITL **view**: join transcript + registry **before** paint. `resolve_gate_views` is the only answer to “what state is this gate in.” JS paints `part.view` / `status.gate_views`. Pending is the only interactive state.

---

## 1. Symptom → first place to look

| Symptom | Check first | Then | Related element |
|---------|-------------|------|-----------------|
| Web UI stuck on **Stop** / Enter dead | `chat.js` turn machine + `agentStore` `idle`/`stream_end` | Prefer WS vs SSE path; missing end event | §2 Chat transports |
| YOLO “on” but still asks approval | `thread_id` ContextVar vs session_id | WS resume uses `ainvoke` + `enable_yolo(thread)` | §2, §4 HITL A |
| Danger tools run with **no** prompt | Which **graph** is live (`_graph_holder` recompiled?) | `hitl_config` omitted at a build site | §3 Graph build |
| Approve button does nothing | Resume **thread_id** matches interrupt; registry **claim** 409? | Checkpointer present; `Command(resume=…)`; `hitl_gates.db` row state | §4 HITL A, gate registry |
| Ghost / pre-stamped **Approved** card / second question only on dashboard | `resolve_gate_views` + `gate_views`; `pending` is the only interactive state | Join `/messages` + `/status` before paint; never infer Approved from a missing row | §4 HITL view, gate registry |
| Double approval / hang after Approve | `_graph_hitl_gate_ctx` / `_hitl_approved_ctx` | Bus should skip when graph already approved; **H-8** no second gate from `execute()` | §4 double-gate |
| IDE write **denied by HITL** | IDE uses **bus** (HITL B), not graph interrupt | NullBus fail-closed without platform bus | §4 B, §7 Tools |
| Chats freeze 15–70 s; guard restarts with `unhealthy (probe error: timed out)` | `.kazma/stall-*.txt` — the event-loop thread's top Kazma frame names a sync helper doing I/O from async code | Add it to `_LOOP_STALL_HELPERS` (`tests/test_static_gates.py`); wrap every async call site in `asyncio.to_thread` | AGENTS §35; weekly report "event loop stall" |
| Health probes fail with `WinError 10048` / `10055` | The **machine** is out of ports, not Kazma: `guard.log` `health.probe_unrunnable` + `health.port_exhaustion` (socket owners) | Windows System log, Tcpip 4231 / 4227 / 4266; widen the range (`netsh int ipv4 set dynamicport tcp start=10000 num=55535`) | Guard — these probes never count toward a restart |
| Weekly resilience report says a mechanism is "silent" | Did the code log a **success** line? Does the signature match it (`test_every_ledger_signature_matches_a_line_the_code_emits`)? | The report reads rotated logs; search `kazma.log.*` for the line yourself | AGENTS §27C |
| Weekly report: **"Needs a look"** | A symptom that fired (restarts with their reasons, loop stalls) or a scheduled job below its schedule ("daily digest (2 of 7 scheduled)") | "The event loop was blocked in: …" names the function; that is the next `_LOOP_STALL_HELPERS` entry | AGENTS §27C, §35 |
| Guard page **"Kazma is up, but not ready"** | The dependency the page names — usually the database: `docker logs kazma-db-win` ("was interrupted", "not properly shut down"), Docker Desktop updates | The guard rides it out and restarts only after `KAZMA_GUARD_DEPENDENCY_OUTAGE_S` (10 min) | AGENTS §44 |
| Guard page **"Kazma stopped: process exited (code N)"** | Its last lines are in the page; the whole of it in `.kazma/server.stderr.log` | A native crash writes every thread's stack there (`faulthandler`) | AGENTS §39 |
| Agent "forgot" an old conversation | `episodes.tier = 'archived'` — only the `summary_text` stub remains | Archival needs created **and** unrecalled past `episodic_ttl_days`; restore text from a backup taken before the archive date | §9 Memory; `memory-and-rag` "Episode lifecycle" |
| Backup repository keeps growing | `restic forget` grouping — must be `--group-by host,tags` | `[restic] maintenance ok` in the log? | `ops/disaster-recovery` Retention |
| Settings toggle has **no effect** | Key names: YAML nested vs ConfigStore flat | Consumer function actually reads the key | §6 Config layers |
| Wrong model / 401 after switch | All **three** `model_registry` entry points | Provider class branch (not generic Bearer) | §5 Providers |
| File tools “outside workspace” | `_get_workspace()` precedence only | Do not reimplement in IdeService | §8 Workspace |
| Memory forgets / search ≠ chat recall | `recall()` empty / FTS drift / embedder down | Dashboard V2 health; `fts_health`; not a V1 adapter | §9 Memory |
| Empty `web_search` | SearXNG URL + JSON format | Backend chain notes in tool output | §10 Research |
| Thin `read_url` / bot wall | HTTP → local Chromium → explicitly allowed hosted recovery | Acquisition mode + allowlist; keys alone grant nothing; pin-IP when direct | §10 Research |
| Stale KB hits after docs shrink | Smart re-index skips unchanged pages and replaces changed content; missing discovery alone preserves retained pages | `KnowledgeIndex.index` / `purge_source`; inspect discovery errors and coverage | §10 Knowledge |
| KB inject empty / wrong tenant | `list_auto_inject_libraries` + `kb_mode=inject` federated RRF | `KAZMA_KB_AUTO_INJECT`, smart search, archive flag | §10 Knowledge |
| Swarm task stuck “paused” | HITL C checkpoint manager | Not A or B | §4 C |
| Agent **resumes old task** after subject change | `shift_explicit` vs `shift_inferred`; `task_status` superseded? | Only **explicit** pivot disarms recall; inferred re-ranks | §9 turn focus, AGENTS.md §29 |
| Agent **abandons** legit multi-step task mid-flow | `shift_inferred` on an interrogative check-in | Check-ins (EN + AR شنو/وش/…) must never classify as drift | §9 turn focus |
| `/replay` empty on one channel | `snapshot_recorder` at **all** graph build sites | Capture in supervisor node | §3 Time travel |
| Session in sidebar only after F5 | WS must refresh/upsert sessions like SSE | SessionManager shared? | §2 Sessions |
| Telegram: **approval expired after final answer** | Duplicate/late `approve_task` callback after resume | Soft message / debounce in `hitl.py` — work usually already ran | §4 HITL A |
| **Tool loop / recursion limit** (bilingual stop card) | `recursion_limit` vs `agent.max_iterations` misaligned | `/long on` or Settings long-task; `resolve_turn_budgets()` | §11 Long-task |
| **Proceed** redoes same work after budget hit | A Partial used to inject a "do not re-do" directive | Nothing stores that directive. A new command is not a continuation (`is_short_continuation`). An old copy in a checkpoint is stripped | §11 Long-task |
| Long audit dies with YOLO on | YOLO only skips HITL; still needs capacity | Enable **both** `/long on` and `/yolo` | §4, §11 |
| Bot acks **"Saved. Ready…"** instead of executing commands | Stale mission after a **Partial**: a "do not re-do" directive ahead of a NEW command | Since stage 6 nothing stores that directive and a Partial does not pause the preset. A new command is not a continuation. An older checkpoint's copy is stripped | §11 Long-task |
| Reminder / HITL card **never delivers** after ~5 min | SessionStore TTL is **300s** — do **not** look up `chat_id` at fire time | Cron uses `delivery_target` captured at schedule. Helper: `kazma_core.sessions.ttl.refuse_session_lookup_for_durable_job` | §2 Sessions, AGENTS.md §16 |
| Prompt with **"barcode"** routes to the coding model | `ModelRouter.classify` used to substring-match `code` | Word-boundary classify; `models.defaults.<kind>` wins over YAML keywords | §5 Providers |
| MCP resource text **obeyed as instructions** | Resource body must be fenced | `mcp_read_resource` → `format_untrusted_block(source=mcp_resource:…)` | §12 Injection |
| MCP server asked Kazma to **sample** (call our LLM) | `sampling/createMessage` must not auto-run | Denied without HITL; `KAZMA_MCP_SAMPLING` default off | §4 HITL |
| Plan drawn, **no reply** (memory save / tools) | `plan_fence.py` split/normalize; supervisor plan-only continue | SSE/WS `done.content` SoT; chat.js strip + always applyFinal | §2 Chat transports |
| Thoughts visible live, **gone after the turn** | Live Task Card was a second CoT that unmounted; `_answerFromDoc` stole reasoning as the answer | One workbench fold in the bubble; task card is a bar; thoughts are `reasoning` parts | `docs/plans/COT_AND_THOUGHTS.md` |

---

## 2. Chat transports (SSE ↔ WebSocket)

| Matter | Related to |
|--------|------------|
| Browser chat | **SSE graph** (`sse_chat/` package + `static/js/chat.js` projector) + **WS telemetry** (`routes/ws_chat.py`) |
| Preferred transport | **SSE** for turns and HITL. WS is cursor resume / live frames. |
| Turn control on WS | None: `send_prompt` / `approve_tool` / `stop` / `steer` / `abort` are refused with the HTTP route (`ws_chat._HTTP_ROUTE_FOR`). The `KAZMA_WS_GRAPH` escape hatch was removed 2026-09-30 (AUD-026). |
| Session store | **One** `SessionManager` / `chat_sessions.db` for both |
| LangGraph thread | `ChatSession.thread_id` (may **≠** `session_id` for plain web UUIDs) |
| Platform-linked web sessions | `session_id == thread_id` when `gw-*` |

### Must stay in sync

| Concern | SSE (graph SoT) | WebSocket (telemetry) |
|---------|-----|-----------|
| Endpoint | `POST /api/chat/stream` | `/ws/chat/{session_id}` |
| Graph source | `_graph_holder` (post-recompile) | same holder; read only (the HITL card on connect) |
| `recursion_limit` | long-task budgets | same helper (the connect-time HITL scan) |
| Turn end | SSE `event: done` | `idle` + `stream_end` (journaled) |
| HITL emit | SSE `hitl` frame carries `view` | telemetry `hitl_approval` (scan) |
| HITL resume | `POST /api/approve/{thread_id}` (200/409 carry `view` + `gate_id`) | none — `approve_tool` is refused |
| YOLO | `/yolo` slash in stream | none (no turns) |
| Env context | per-turn `build_env_context()` | none (no turns) |
| Soul inject | fenced self-improvement block | (see gateway for TG path) |
| Plan fence / final text | `plan_fence.pick_user_facing_text` on `done.content` + session persist | none (the socket persists nothing) |

### Invariants

- Adding a **new telemetry event** only on SSE or only on WS re-breaks the UI.  
- Graph turns belong on SSE. Do not add a third graph client.  
- `session_id` is UI/storage; **`thread_id` is LangGraph + YOLO + HITL**.  
- User-facing assistant text is never a glued ```plan closer (` ```Saved.`). `plan_fence.py` is the SoT.  
- HITL resume for custom LLMs: use **`ainvoke(Command)`**, not hanging `astream_events`.

### Key files

- `kazma-ui/kazma_ui/sse_chat/` (package)  
- `kazma-ui/kazma_ui/turn_runtime.py` (`close_turn`)  
- `kazma-ui/kazma_ui/routes/ws_chat.py`  
- `kazma-ui/kazma_ui/static/js/chat.js` (`renderTurn`, `_serverGateViews`, TurnView)  
- `kazma-ui/kazma_ui/static/js/modules/turn_document.js`  
- `kazma-ui/kazma_ui/static/js/stores/agentStore.js`  
- `kazma-ui/kazma_ui/session_manager.py`  
- `kazma-ui/kazma_ui/app.py` (mounts both routers + `_graph_holder`)

---

## 3. Graph build sites (silent failure if omitted)

`build_supervisor_graph(...)` is called from **multiple** sites. Omitting kwargs fails **only that path**.

| Site | hitl_config | checkpointer | snapshot_recorder | Used by |
|------|-------------|--------------|-------------------|---------|
| `agent_runner.get_streaming_graph` | yes + **`auto_deny`** | **no** (sync, checkpointer-less) | yes | Voice / boot-window only — cannot resume `interrupt()` |
| `agent_runner._ensure_graph` | yes | yes | yes | CLI / agent `run()` |
| `app.py` startup recompile | yes (or None if disabled) | yes (`checkpoints.db`) | reuse agent’s | Live Web SSE/WS |
| `build_child_graph` / sub-agent | auto-deny danger | no | yes | Child agents |
| Gateway handler | injected prebuilt graph | via graph | slash recorder | TG/Discord/Slack |

### Invariants

- After startup, Web traffic **must** use the recompiled graph in `_graph_holder`.  
- Time travel empty ⇒ recorder missing at a build site **or** supervisor not calling `capture`.  
- Pre-startup / failed recompile ⇒ HITL/state may not persist.

### Related

- `kazma-core/kazma_core/agent/graph_builder.py` (wires)  
- `kazma-core/kazma_core/agent/graph_supervisor.py` / `graph_tool_worker.py` / `graph_respond.py`  
- `kazma-core/kazma_core/agent_runner.py`  
- `kazma-ui/kazma_ui/app.py`  
- `kazma-core/kazma_core/time_travel.py`

---

## 4. HITL — three execution paths + one registry (do not conflate)

| Mechanism | When | Gate location | Resume |
|-----------|------|---------------|--------|
| **A. Graph interrupt** | Single-agent chat danger tools | `graph_tool_worker.tool_worker_node` | HTTP approve / gateway slash (never the WebSocket) |
| **B. Swarm bus** | Swarm tools + **IDE** `LocalToolRegistry.execute` | `tool_registry.execute` → `SafetyMiddleware` | Platform buttons / bus callbacks |
| **C. Pipeline checkpoint** | Swarm PIPELINE tasks | `checkpoint_manager` (+ `_gate_register_pipeline`) | `approve_checkpoint` + `settle_gate` |
| **Registry** | All of the above | `hitl_gates.db` CAS | Decision truth; checkpoint is execution truth |

### Double-gate (A then B)

After graph Approve, ContextVars prevent a second bus prompt. Breaking this = hang or double UI.

### Danger list SoT

| Source | Role |
|--------|------|
| `CANONICAL_DANGER_TOOLS` | Code SoT |
| `kazma.yaml` `safety.hitl.require_approval_for` | File defaults (parity-tested) |
| ConfigStore `safety.require_approval_for` | Settings UI override → **`get_hitl_config()`** |
| `_EXTENDED_DANGER` | **Alias** of CANONICAL (not a longer list) |
| MCP `classify_mcp_tool` | Name heuristics → UnifiedToolExecutor |

### Bus topology

- 0 platforms → `NullBusAdapter` (danger **fail-closed** unless headless).  
- 1 platform → that adapter.  
- 2+ platforms → **`FanOutBusAdapter`** (**tri-state**: `True` settles; `False` is a vote until `expected_voters` or deadline — not first-boolean-wins; not web `claim_gate`).

### View — join before paint, one resolver, one submit

`kazma_ui/gate_view.py` `resolve_gate_views(parts, live_rows, *, authoritative)` runs at the wire (`GET /messages` stamps `part.view`, `GET …/status` returns `gate_views`, journal `hitl` frames carry `view`, approve 200/409 carry `view` + `gate_id`). JS looks up `live_gate_views[id] ?? part.view` and omits chrome when there is none. It does not re-derive.

`loadSession` does `Promise.all` of `/messages?stats=1` and `/status` and ingests views **before** the first TurnView pass. Identity is `gate_id` (plus alias), not `thread_id`.

| Mouth | How it sees pending | How it submits |
|-------|---------------------|----------------|
| Web bubble | `gate_views` / `part.view` → TurnView | `POST /api/approve/{thread_id}` |
| Dashboard | `/api/pending-approvals`, dedup by `gate_id` / alias | same POST |
| TUI | same list; shown-set keyed by gate id | same POST |
| Telegram / Discord / Slack | native keyboard | `hitl approve {thread_id}` (graph has one open interrupt) |
| Swarm FanOut | in-memory Events | **tri-state** — do not retarget web `claim_gate` |
| Pipeline checkpoints | swarm panel | `approve_checkpoint` + `settle_gate` |

Do not flatten mouths that are already honest. Gateway sequential approve-by-thread is correct. FanOut first-wins was a named incident (H-12).

### Related files

- `safety/hitl.py`, `safety/yolo.py`, `safety/hitl_grants.py`  
- `agent/tool_registry.py`, `agent/graph_tool_worker.py`  
- `swarm/safety.py`, `swarm/bus.py`, `swarm/checkpoint_manager.py`  
- `safety/hitl_gates.py`, `kazma_ui/gate_view.py`, `kazma_ui/turn_runtime.py`, `chat.js` `_serverGateViews`  
- Gateway `*_bus.py` adapters  
- `tests/test_gate_view.py` (corpus) · `tests/e2e/test_hitl_view_model.py` (Playwright 2 and 3 — CI gate)  

---

## 5. Provider / model resolution

| Matter | Related to |
|--------|------------|
| Active model | **Must** update provider via `find_provider_for_model` / `set_active_model` |
| Dispatch | **Four** special classes: Google, Anthropic, Azure, Bedrock |
| Generic path | `LLMProvider` → Bearer `/chat/completions` only |
| Entry points | `get_client`, `get_model`, `get_client_by_provider` — **all three** need the same branches |

**Symptom of desync:** model name points at OpenAI-compatible API but provider is Anthropic (or reverse).

**File:** `kazma-core/kazma_core/model_registry.py` (+ provider modules).

---

## 6. Config layers (YAML vs ConfigStore vs env)

| Layer | Examples | Loaded by |
|-------|----------|-----------|
| Product YAML | `kazma.yaml` / `kazma.local.yaml` | `config_loader` at boot |
| ConfigStore | `settings.db` flat keys (`safety.hitl_enabled`) | Runtime UI + `get_config_store()` |
| Environment | `KAZMA_*` | Process env (often overrides / features) |

### Key naming traps

| Concept | YAML | ConfigStore / Settings |
|---------|------|-------------------------|
| HITL on/off | `safety.hitl.enabled` | `safety.hitl_enabled` |
| Approval list | `safety.hitl.require_approval_for` | `safety.require_approval_for` |
| Timeout | `safety.hitl.approval_timeout_seconds` (default 300) | `safety.approval_timeout` |
| SearXNG | (env `KAZMA_SEARXNG_URL`) | `search.searxng_url` |

**Consumer:** `get_hitl_config()` merges YAML **then** ConfigStore (and YOLO can force off).

Never construct `ConfigStore()` in app code — only `get_config_store()`.

---

## 7. Tool execution stack

| Path | Executor | MCP? | HITL |
|------|----------|------|------|
| Chat / graph | `UnifiedToolExecutor` (agent.tools) | yes | A (interrupt) + double-gate |
| IDE mutating ops | `get_tool_registry()` → `LocalToolRegistry` | **no** | B (bus) |
| Swarm worker helpers | often LocalToolRegistry | depends | B |
| Native skills | registered onto LocalToolRegistry | n/a | as tools |
| `python_exec` runtime | E2B (if keyed) → Docker jail → local blocklist | n/a | A or B before run |
| Codebase search | `code_index` SQLite symbols + live `rg` (Python grep fallback) | n/a | read |

**Invariants**

- IDE **must not** call raw `file_write` / `file_apply_patch` / shell functions — always `_call_tool` → registry.  
- Tool “exists in chat but not IDE” is often **MCP-only** on UnifiedToolExecutor.  
- The swarm package's `registry.py` is the worker registry — do not confuse it with the agent's `tool_registry.py`.

---

## 8. Workspace resolution (single ladder)

**One function:** `kazma_core.workspace.binding.resolve_active_root()`  
(also re-exported as `file_write._get_workspace` / `configure_workspace`).

Precedence (high → low):

1. Per-task `workspace_scope` ContextVar (`SwarmTask.workspace_id`)  
2. Active **WorkspaceStore** row (Switch Repo / clone — user intent)  
3. `configure_workspace()` process pin  
4. `KAZMA_WORKSPACE` env  
5. Default `{data_dir}/workspace` (project sandbox, not monorepo cwd)

**Binding bus:** `WorkspaceStore.set_active_workspace` → `notify_root_changed`  
→ process pin + MCP rebind for `workspace_bound` servers  
(`@modelcontextprotocol/server-filesystem` uses `${KAZMA_ACTIVE_WORKSPACE}`).

| Related module | Must |
|----------------|------|
| `IdeService._resolve_workspace_root` | **Delegate** same rules |
| `workspace_api` | **Delegate** `resolve_active_root` (no second ladder) |
| `env_context.build_env_context` | Same root awareness |
| `worker_dispatch` | Wrap with `workspace_scope` when task has id |
| All `file_*` tools | Use `_get_workspace` / `resolve_active_root` only |
| MCP filesystem | `workspace_bound: true` + rebind on switch |

---

## 9. Memory / RAG

V2 is the **only** chat memory stack (`recall()` in `memory/recall.py`). The V1
4-layer RRF adapter (`UnifiedMemoryAdapter` / `VectorMemory`) was **removed**.

| Layer | Role |
|-------|------|
| Recall | content-word FTS5 + dense (sqlite-vec, or **pgvector** when a Postgres DSN is set) candidates, ranked on evidence (`recall._rank_by_evidence`: nothing injected below the floor; `scripts/memory_bench.py` measures it) + session bias |
| Write | `mutate_belief` (single INSERT choke) + optional PG mirror + Neo4j dual-write |
| Per-turn | Supervisor inject when `memory.per_turn_retrieval` (ConfigStore ← yaml) |
| Post-turn | `turn_runtime.close_turn` → `consolidator.remember_turn` → extractor → `mutate_belief` + ego-anchor; missed turns: `turn_reconcile` |
| Health | `build_memory_health()` / `build_v2_health()` on Dashboard |
| Graph UI | `GET /api/memory/v2/graph` · `/memory` · `memory_console.js` |
| Entity rename / hub | `POST …/entities/{id}/rename` · `memory/self_hub.py` (User shells → hub `user`) |
| Belief edit | `PATCH /api/memory/v2/beliefs/{id}` |

**Disconnected concept on the canvas (subject with a literal object, no hub edge):**
payload-object beliefs used to mint a leaf with no `user → related_to → subject`.
Write-time ego-anchor + 6h backfill attach them (`memory/ego_anchor.py`). Restart
after the 2026-08-24 audit if you still see orphans from before the backfill.

**Orphaned duplicate node (same label twice):** belief object text equaled an
entity id → dual entity + virtual node. Fixed by server dedupe; unique ids required.

**Hub still says “You” after renaming person User:** rename must sync
`entities.user` (self_hub); list `graph_id` focuses hub.

**Truncation banner shows missing edges:** painter keeps the top-N nodes then
drops links whose endpoints were sliced. The banner reports **connections hidden
by slicing** — filter or raise `limit`, this is not lost data.

**Chat recall misses a fact that exists in SQLite:** FTS `content=` tables do
not expose partial desync via `COUNT(*)` on the virtual table. The 6h sweep
compares `*_docsize` vs base and rebuilds (`fts_health.fts_drift_check`).

**Postgres mirror would resurrect dead facts on `role=primary`:** invalidate /
supersede / archive / graph-clear now tombstone the mirror, and the 15-minute
mirror sync pushes what differs (memory health: `mirror`). A one-off full
reconcile: `python scripts/reconcile_memory_mirror.py`.

**“Could not deliver your message after several retries” (Web, V2 cursor):**
not a memory bug — a function-local `get_active_turn` import shadowed the
module binding on `?last_seq=` sockets (`ws_chat.py`, audit M-01). Fixed; restart.

If chat recall is empty: install `.[rag]`, check Dashboard health (embedder / V2),
confirm `memory.enabled`.  
If chat ≠ tool results: both should hit `recall()`; look for fail-closed empty
store or DEMO mode.  
Audit: [`AUDIT_MEMORY_SYSTEM_2026-08-24.md`](https://github.com/Mubder/kazma/blob/main/docs/audits/AUDIT_MEMORY_SYSTEM_2026-08-24.md).

---

## 10. Research / fetch / search

| Element | Cascade / order | Config |
|---------|-----------------|--------|
| `web_search` | SearXNG → DDG → Bing → Wikipedia | `KAZMA_SEARXNG_URL`, ConfigStore `search.searxng_url`, compose profile `search` :8088 |
| `read_url` / KB ingest | SSRF-validate → local httpx (pin-IP) → local Chromium → permitted hosted fallback | `KAZMA_ACQUISITION_MODE` + `KAZMA_ACQUISITION_REMOTE_PROVIDERS`; credentials are separate; never pin through permitted `proxy=` |

KB ingest and research use **`kazma_core.web_acquire`** (`fetch_text` / `search` / `crawl` profiles) over the shared recovery ladder in `read_url` — one I/O stack, product sinks stay separate.

### Knowledge Library (recall / inject — one hybrid stack)

| Path | Role |
|------|------|
| `KnowledgeIndex.search_all_sync` | **SoT retrieval** — Chroma semantic + FTS5 BM25 → RRF |
| `federated_search(..., kb_mode=inject\|all_active)` | Chat merge + tools; labels `store=knowledge` (no schema merge with V2) |
| `build_knowledge_inject` | Same RRF via `kb_mode=inject`; the supervisor fences and injects it once per turn (`graph_supervisor`) |
| Re-index | Unchanged page → skip; changed page → replaced in one transaction; a URL missing from discovery is kept |
| Isolation | Own `knowledge.db`; per-lib Chroma `kazma_kb_*`; archive on list/inject; single-operator installs only |

Live smoke: `scripts/smoke_research_stack.py`.

---

## 11. Identity & databases

| ID / DB | Purpose | Related |
|---------|---------|---------|
| `session_id` | Web UI chat session key | SessionManager |
| `thread_id` | LangGraph checkpoint + YOLO + HITL | Must match resume |
| `gw-{platform}-{sender}` | Gateway mint; often `session_id == thread_id` on web mirrors | SessionStore |
| `chat_sessions.db` | Web messages / sessions | SSE + WS |
| `sessions.db` | Gateway platform sessions | adapters |
| `checkpoints.db` | LangGraph durable state | HITL pause/resume |
| `snapshots.db` | Time travel | recorder |
| `settings.db` | ConfigStore | Settings UI |
| `swarm_tasks.db` | Swarm TaskStore | engine |

Deleting “a session” may need **both** SessionManager **and** checkpoint thread cleanup.

---

## 12. Injection sites (keep in lockstep)

| Injected content | Sites | Fence / guard |
|------------------|-------|---------------|
| Env / workspace block | agent init, SSE/WS per-turn, swarm worker, IDE swarm send | honesty about host |
| Soul / self-improvement | agent_runner, sse_chat, gateway graph | `format_untrusted_block` + `is_override_delta`; kill-switch `KAZMA_SELF_IMPROVEMENT=0` |
| Knowledge context | gateway (+ other chat paths as added) | untrusted fence |

Adding a **fourth** site without the fence is a security regression.

---

## 13. Packages at a glance

| Package | Owns | Does **not** own |
|---------|------|------------------|
| `kazma-core` | Graph, tools, swarm, ConfigStore, IDE service, safety | HTTP UI, platform APIs |
| `kazma-ui` | FastAPI, SSE/WS chat, settings, IDE page, static JS | Platform adapters |
| `kazma-gateway` | TG/Discord/Slack adapters, slash, session isolation | Web SessionManager |
| `kazma-tui` | Textual UI over core APIs | Separate agent brain |
| `kazma-cli` | `kazma` commands | Long-running gateway |
| `kazma-skills` | Native skill packages | Runtime HITL policy |
| `kazma-core` memory | V2 beliefs / FTS / `MSATokenizer` | Full RAG policy |

---

## 14. Verify / drift tests

| Concern | How to verify |
|---------|----------------|
| Danger list parity | `tests/test_agent_skills.py` / `scripts/check_docs_sync.py` |
| HITL wired at build sites | `kazma_core_tests/test_hitl_gates_wired.py` |
| Research stack | `python scripts/smoke_research_stack.py` |
| SearXNG / recovery unit | `tests/test_searxng_discovery.py`, `tests/test_hard_page_recovery.py` |
| Settings → HITL list | ConfigStore `safety.require_approval_for` → `get_hitl_config` |
| HITL view (join / paint / submit) | `tests/test_gate_view.py`; Playwright 2+3 in `tests/e2e/test_hitl_view_model.py` (CI gate) |
| Compile | `py_compile` on touched modules |

When you **merge** two paths into one, add a test that would have failed under the old dual-path bug.

---

## 15. Changelog of multi-path merges (living)

| Date | Merge / fix | What not to re-split |
|------|-------------|----------------------|
| 2026-07 | SessionManager shared SSE+WS | Do not add per-transport session dicts |
| 2026-07 | FanOut bus multi-platform | Docs must not claim exclusive TG>Discord>Slack only |
| 2026-07 | Workspace SoT + scope | Do not fork IdeService precedence |
| 2026-07 | WS recursion_limit=100 | Keep aligned with SSE/gateway |
| 2026-07 | Settings `require_approval_for` → `get_hitl_config` | Do not re-dead the Settings control plane |
| 2026-07 | Hard-page recovery shared by KB | Keep fetch in `read_url._fetch_full_text` |
| 2026-09 | HITL Gate Registry | Decision = `hitl_gates.db`; execution = checkpoint. No inferred Approved |
| 2026-09 | FanOut tri-state | Do not restore first-boolean-wins; web `claim_gate` stays 200/409 |
| 2026-09 | Turn Delivery V2 | `close_turn` only closer; no second `chat.js` painter |
| 2026-09 | HITL view model | Join before paint; `resolve_gate_views` only; submit through `POST /api/approve/{thread_id}` (gateway slash stays thread-id) |

---

## 11. Long-task mode & graph budgets

| Matter | SoT |
|--------|-----|
| Per-chat **budget** | ConfigStore `long_task.{thread_id}` via `/long on` (soft Research ~40 — may PARTIAL) |
| Per-chat **mission** | `/long mission` or `/mission on` — hard wall default **500** rounds / ~2500 steps |
| Baseline tool rounds | `agent.max_iterations` (Settings → Agent) |
| LangGraph step cap | **Derived** `resolve_turn_budgets()` → `recursion_limit` (mission uses `mission_recursion_limit()`) |
| Mission env knobs | `KAZMA_MISSION_MAX_ROUNDS`, `KAZMA_MISSION_RECURSION` |
| Continue after a budget stop | The next message is a new turn. A short "continue" / "كمّل" is a continuation of the open task (`turn_input.is_short_continuation`), not a stored directive |
| Partial behavior | A recursion Partial says the turn stopped, with the salvaged text in the reply. It does not store a continue blob and does not pause the chat's preset |
| Metrics | Prometheus `kazma_long_task_events_total{kind=…}` |
| HITL vs capacity | `/yolo` = danger bypass; `/long` = budgets only; mission ≠ infinite |

**Invariant:** raising Max tool rounds without deriving `recursion_limit` reintroduces `GraphRecursionError` on Research-depth tasks. Always go through `kazma_core.agent.long_task`. Budget mode is **not** “no limits”; use mission for run-until-done with a safety wall.

**Verify:** `/long` status; `/long mission` shows hard wall ≥100; Settings agent response includes `recursion_limit`; log `long_task` + `budget_recursion` / `mission_*` events.

---

## 16. Quick “X is related to Y” index

| If you touch… | Also check… |
|---------------|-------------|
| `sse_chat/` | `ws_chat.py`, `chat.js` projector, `turn_runtime.close_turn` |
| `long_task.py` / recursion | gateway, SSE, WS, agent_runner `recursion_limit` sites |
| HITL stale approve message | `hitl.py` debounce + soft copy; not “nothing executed” after success |
| `ws_chat.py` | same + YOLO ContextVar thread bind |
| `graph_tool_worker.py` HITL | all build sites, double-gate ContextVars, `hitl_gates.py` |
| `tool_registry.execute` | IDE service, swarm safety, MCP executor |
| `model_registry` one method | the other two methods + provider classes |
| `file_write._get_workspace` | IdeService, env_context, workspace_scope |
| `CANONICAL_DANGER_TOOLS` | kazma.yaml, Settings default, swarm alias, MCP patterns |
| `ConfigStore` safety keys | `get_hitl_config`, SettingsManager flat keys |
| `build_env_context` | agent_runner, SSE, WS, worker dispatch |
| Soul / self_improvement | all inject sites + prompt_fence |
| Swarm bus adapter | FanOut **tri-state** vs Null, IDE fail-closed UX |
| `read_url` recovery | knowledge_ingest, crawl, web_research |
| Document durable path | Web API, tools, gateway `/documents`, TUI — all → `DocumentIngestionService` only |
| Document parse execution | `DocumentService` (workers + chat transient attachments) — never import `documents.parsers` from gateway/UI |
| Document worker isolation | `process` profile: `sandbox.py` child; `container` profile: both worker call sites → `worker_container.run_container_worker` → `worker_broker.py`, the only holder of the Docker socket — no fallback between them |
| Document jobs vs metadata | `jobs_pg` multi-replica; `repository_pg` when metadata is on Postgres (`auto` follows the jobs backend); intake admission lives with the jobs (`admission.py`); GC is backend-agnostic (`repository.gc_mark`) |
| Document backup | `backup.py` (SQLite metadata + jobs) or `backup_pg.py` (Postgres) — chosen by where the installed service's stores are; the knowledge index is re-published at worker start (`reconcile_index`) |
| Document danger-ish redaction | UI `kazmaConfirm` only; API/tools ACL still apply |

### Document Intelligence symptoms

| Symptom | Related paths | Invariant |
|---------|---------------|-----------|
| Upload rejected 429/503/507/413 | `documents_api.py` (`precheck_upload` before the body), `capacity.py`, `admission.py`, Settings Documents | Truthful status; capacity refusals carry Retry-After |
| Upload 409 `intake_in_progress` / `intake_taken_over` | `admission.py` reservations and lease | Same key still reserved; a lapsed lease was taken over and fenced — retry |
| Readiness `document_intake_reservations_stranded` | `admission.py`, `ops/capacity` `admission.stranded` | A legacy or lapsed reservation no process can prove dead; never expires by age alone |
| Readiness `document_worker_isolation_unavailable` / `document_worker_image_outdated` | `worker_container.isolation_report`, broker log | Broker not attested or unreachable; image built from other code — rebuild, restart the broker |
| Job stuck | worker pool, leases, `recover_expired_leases` | Restart reclaim + heartbeat |
| Job retried then dead-lettered (`malware_scanner_unavailable`, `storage_full`, `metadata_unavailable`, `worker_isolation_*`) | `errors.py`, `worker.py` `_classify_failure` | Outages retry within the finite budget; only content is rejected |
| Job "not found" for a job that exists | `ingestion.job_status` actor check | An unreadable job reads exactly like an unknown one (no existence oracle) |
| Cross-tenant access | repository ACL | Tenant + actor on every read |
| Convert/redact unavailable | `GET /api/documents/health` renderers/mutators (the worker image's report in the container profile) | 422/503, no silent fake success |
| Multi-replica inconsistency | readiness metadata/jobs backends + shared blob volume | Check `ops/readiness` before scaling |
| Parser import from gateway | architecture compliance tests | Forbidden modules list |

Guide: [Document Intelligence](../guide/document-intelligence) · Ops: [Document processing](./document-processing).

---

*Keep this document shorter than a full module dump — point at files, state invariants, and relationships. Full catalogs stay in `ARCHITECTURE_AND_SYSTEM_MAP.md`.*

## Wrong reminder date / memory overwrite

**Symptom**: agent schedules a reminder for the wrong date, or overwrites a user-asserted memory belief with an invented date.

**Root cause**: the model treated a relative phrase ("in 2 days") as an absolute event date instead of anchoring to a memory event; the post-turn extractor wrote the invented date as an inferred belief.

**Fix layers** (all in place):
1. **Commitment gate** (`safety/commitment/authorize.py`): `resolve_remind` anchors relative phrases to memory events and rewrites the tool args to the correct `fire_at` before execution.
2. **Source-trust gate** (`memory/belief_mutation.py:_mutate_functional`): a `user_explicit` functional belief cannot be superseded by a lower-trust (`llm_inferred`) source.
3. **Conservative auto-store** (`memory/belief_extractor._apply_beliefs_to_v2`): low-confidence inferred beliefs are dropped post-turn.

**Kill-switch**: `KAZMA_COMMITMENT_ENABLED=0` disables the gate. Check the commitment audit: `SELECT * FROM commitments WHERE act='remind' ORDER BY created_at DESC LIMIT 10`.

## Intent Engine

**Element:** `kazma_core/agent/intent/` — classify_turn → execute/constrain/loop

**Symptoms:**
- Wrong pipeline triggered (e.g., "build a PDF parser" → document execute)
- HITL card skipped on document generation
- Research topic mangled or routed to wrong path
- Model ignores system-prompt tool guidance

**Diagnosis:**
1. Check supervisor log for `[Supervisor] Intent Engine: focus=X route=Y acts=Z reason=W`
2. Verify kill-switches: `KAZMA_INTENT_ENGINE`, `KAZMA_INTENT_EXECUTE`, `KAZMA_INTENT_TIER2` are not `0`
3. Test classification: `python -c "from kazma_core.agent.intent.classify import classify_turn_sync; d = classify_turn_sync('reproduce this PDF'); print(d.route, [a.kind for a in d.acts], d.reason)"`
4. If route is unexpected → check `heuristics.py` regex patterns
5. If execute but no result → check handler registration in `registry.py`

**Key files:**
- `agent/intent/heuristics.py` — act detection (multi-label)
- `agent/intent/policy.py` — route decision (execute allowlist)
- `agent/intent/entities.py` — file resolution
- `agent/intent/classify.py` — single entry point
- `agent/intent/handlers/` — execute handlers (document, research, composer)

## HITL gate registry (2026-09-01)

**Symptom → first place to look.** Ghost/duplicate approval cards, a card
pre-stamped "Approved — running" with no click, a second danger question
visible only on the dashboard, "approve did nothing", or a turn declared
done while a question was outstanding → `kazma_core/safety/hitl_gates.py`
(the single lifecycle SoT, `kazma-data/hitl_gates.db`).

- `pending` is the ONLY state that renders live buttons; readers use the
  registry (`hitl_thread_status`, `close_turn`, `/api/pending-approvals`,
  `status.gate_views`). Chat paints `part.view` / `gate_views`; it does
  not re-derive. Dashboard and TUI poll the pending list keyed by
  `gate_id`, not `thread_id`.
- A pending row + paused checkpoint ⇒ the turn stays OPEN (silence rule).
  Paused + no covering row ⇒ backfill from the snapshot and stay open.
  A pending row + NOT paused ⇒ orphan, settled in `close_turn`.
- Claim races: CAS — one winner, 409 carries the actual state/decision;
  same decision twice is 200.
- Watch `kazma_hitl_gate_reconciled_total`. Kill-switch
  `KAZMA_GATE_REGISTRY=0` is a thin execution fallback (live interrupt ⇒
  pending card), not a second decision author.
- Full spec: `docs/plans/HITL_GATE_REGISTRY_PLAN.md` + AGENTS.md §30.
