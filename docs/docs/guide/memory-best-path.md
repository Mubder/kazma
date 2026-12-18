---
title: Memory — best path (operator guide)
sidebar_label: Memory best path
---

# Memory — best path for Kazma

> This page is published at [kazma.ai/docs/memory-best-path/](https://kazma.ai/docs/memory-best-path/) ([Arabic](https://kazma.ai/ar/docs/memory-best-path/)).

Recommended way to run **V2 cognitive memory** + **Knowledge Library** after the memory program. **Do not merge stores into one table.** Use a **unified chat experience** on **separate stores**.

Deep architecture: [Memory & RAG](./memory-and-rag.md).

## Architecture (keep this)

```text
Chat turn
  ├─ Personal memory (V2): beliefs + episodes  → memory_state.db
  ├─ Knowledge Library (optional inject)       → knowledge_* stores
  └─ Optional scale adapters
       • pgvector (auto when Postgres DSN is set) / Qdrant
       • Postgres dual-mirror or state.role=primary
       • Neo4j (dual-write; Dashboard still paints SQLite)
```

| Store | Role | Default |
|-------|------|---------|
| V2 cognitive | “Who I am / what we said” | SQLite primary on one node |
| Knowledge Library | “What the docs say” + citations | Separate store |
| Dense vectors | Episode/belief embeddings | sqlite-vec → **pgvector** when you leave one node |
| Neo4j | Dual-write of belief triples | **Optional** |
| Postgres | Multi-process state mirror / primary | **Optional** |

## Operator checklist

1. **Personal memory** — defaults; chat “Remember my favorite color is teal.” then “What color?”  
2. **Docs** — ingest Knowledge Library; keep **Inject Knowledge into chat** on (Settings → **Memory**).  
3. **Federated search** — Dashboard → Search all knowledge → **Federated** (`MEM` / `KB` chips).  
4. **Explain recall** (on by default) — Settings → Memory → **Explain recall**; each turn's **Memory used** row names the channels that found each memory.  
5. **Smart Knowledge search** (optional) — expand inject to all active libs on technical questions.  
6. **Memory admin (`/memory`)** — graph + entities/beliefs (below).  
7. **Smoke** — `pwsh -File scripts/memory_smoke.ps1` · [Smoke matrix](../ops/smoke-matrix) · [Recent features](./recent-features)  
8. **Optional Neo4j** — only if you want graph dual-write (below).  
9. **Scale** — set `KAZMA_DATABASE_URL` on a Postgres that ships pgvector (`pgvector/pgvector:pg18`, not the compose files' `postgres:18.7-alpine`). pgvector becomes the dense engine automatically; Settings → Memory says if the server cannot hold vectors (`KAZMA_PGVECTOR=0` keeps sqlite-vec). Do **not** set `KAZMA_MEMORY_STATE_ROLE=primary` until `python scripts/reconcile_memory_mirror.py --dry-run` is clean.

## Memory admin page (`/memory`)

Use this page to clean topology without raw SQL.

| Goal | How |
|------|-----|
| See the belief graph | Top **Graph & health** canvas; Refresh if labels look stale. Truncation banner also reports **connections hidden by the node cap**. |
| Group / ungroup a node | Inspect → **Group under→** (click parent) or **Ungroup**. View-only — beliefs are untouched. |
| Find an entity beyond the top 150 | Entities search box → type the name/alias (FTS5, diacritic-insensitive); use **Load more** if "Showing X of Y" shows more |
| Rename hub “You” → brand name | Entities: find person **User** / `ent_…` or hub → **Rename** → e.g. `Mubder`. Canvas hub should show that name. |
| Rename a project node | Click node or entity row → **Rename** (id stays `shipx`; label becomes `ShipX`) |
| Focus list ↔ graph | Click a row to zoom the canvas; click a node to highlight the list |
| Fix a wrong belief | Beliefs tab → **Edit** (single modal: object / predicate / subject) |
| Undo a mistaken edit/invalidate | Click **[Undo]** on the action toast (60s window) — or restore from Maintenance → backups for older mistakes |
| Merge duplicate shells | Set Src + Tgt → **Merge** (beliefs rewired to target; receipt shows the count) |
| Link two entities | Src + Tgt + predicate → **Link** |
| Drop junk beliefs | Select → **Invalidate** |
| Why was a belief used? | Click a belief → drawer shows "recalled N× · last … · from `episode`"; **Probe from this belief** to see neighbors |

### Hub identity note

The canvas center node is always **`id=user`**. A separate person shell
(`ent_…` named User) is treated as the **same self**: rename updates the hub
display name, and list click focuses the hub (`graph_id: user`). Do not expect
a second “You” node for that shell.

Deep dive: [Memory & RAG — Memory admin UI](./memory-and-rag.md#memory-admin-ui-memory).

## Settings that matter

**UI:** Settings → **Memory** (`/settings?tab=memory`)  
Includes isolation, KB toggles, backends, Neo4j Test/Sync, **and embedder** (no separate Embedder tab).

| Setting | Effect |
|---------|--------|
| `merge_knowledge_into_chat` | Inject labeled KB into supervisor next to V2 memory |
| `memory.backends.*` | Vector / state / graph adapters + failover |
| Graph provider `neo4j` | Dual-write triples; topology **paint** stays SQLite |
| `tenant_mode` | Retired. Memory is kept per space. An install that stored `per_platform` or `per_user` keeps it until its owner ends it in Settings → Memory; nothing can choose one again. |
| `KAZMA_MEMORY_ENFORCE_TENANT=1` | Scope every `/api/memory` route by the request tenant -- reads, counts, mutations, undo, hygiene, graph-clear (always on in production and multi-user; off = `default`) |

## Neo4j

`kazma setup install` sets Neo4j up on Windows and Linux (Express and Full,
since 2026-11-13): a generated password in the install's `.env`, Neo4j on
Kazma's container engine, and Kazma pointed at it. By hand:

```bash
# KAZMA_NEO4J_PASSWORD=<a long random value> in .env, then:
docker compose -f deploy/docker-compose.neo4j.yml --env-file .env -p kazma-graph up -d kazma-neo4j

# Env install default (fail-open if server down):
export KAZMA_NEO4J_DEFAULT=1
```

Choose a strong password before starting Compose; an unset password refuses
startup. The published HTTP and Bolt ports bind to loopback. Its heap and page
cache are 512 MB each (`KAZMA_NEO4J_HEAP`, `KAZMA_NEO4J_PAGECACHE` in `.env`).

Or UI: Graph store **Neo4j** → Save → **Test Neo4j** → **Sync beliefs → Neo4j** (or wait for the next maintenance pass, within 15 minutes).

- Masked password `***` in the form does **not** wipe the vault secret on Test.  
- **Clear graph** invalidates SQLite beliefs **and** deletes that tenant's Neo4j edges written by this install. If Neo4j was down during the clear, the next maintenance pass removes them.  
- Do **not** make Neo4j a required install for single-user setups.

## Maintenance

| Job | Cadence |
|-----|---------|
| macro_sleep (rule-based tiers + archival; in-use memories are never archived) + ego-anchor backfill + FTS drift rebuild | ~6h |
| backup + export (beliefs, episodes, merges, archive, audit JSONL) + mirror-drift warning | ~6h |
| global reconsolidation (dedupe + re-embed + count recompute) | ~24h; **auto-partitions** large corpora |
| memory graph sync (the Neo4j copy: changed facts each pass, every fact daily) | 15 min, when Neo4j is the graph store |

Dashboard: **Run reconsolidation**, queue **retry** / **Clear failed**, component health board.

## What not to do

- Do **not** dump KB chunks into the `beliefs` table as raw SPO without provenance.  
- Do **not** require Neo4j for a normal install.  
- Do **not** set `KAZMA_MEMORY_STATE_ROLE=primary` until `python scripts/reconcile_memory_mirror.py --dry-run` reports no dead-in-mirror / only-in-mirror rows.  
- Do **not** treat “memory V2” as a product version entity (hygiene blocks subjects like `kazma_v2_4_0`).  
- Do **not** rewrite belief **subject** ids by hand to “fix” labels — use **Rename** (display) or **Merge** (identity).  
- Do **not** expect empty person shells with zero beliefs to appear as extra graph nodes — self shells focus the hub.

## Related

- [Memory and RAG](./memory-and-rag.md)  
- [Knowledge Library](./knowledge-library.md)  
- Plan: [`docs/plans/MEMORY_REMAINING.md`](https://github.com/KazmaAI/kazma/blob/main/docs/plans/MEMORY_REMAINING.md)\
- Audit: [`AUDIT_MEMORY_SYSTEM_2026-08-24.md`](https://github.com/KazmaAI/kazma/blob/main/docs/audits/AUDIT_MEMORY_SYSTEM_2026-08-24.md) (M-01..M-17 closed)\
- Scale: [#76](https://github.com/KazmaAI/kazma/issues/76) · [#77](https://github.com/KazmaAI/kazma/issues/77) · [#78](https://github.com/KazmaAI/kazma/issues/78)
