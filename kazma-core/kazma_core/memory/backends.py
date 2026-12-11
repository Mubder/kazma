"""Memory scale backends — ConfigStore-driven vector/embedder profiles.

Default on one node remains local SQLite + sqlite-vec. When the process
already has a Postgres DSN (``KAZMA_DATABASE_URL`` or
``memory.backends.state.url``), **pgvector is auto-selected** as the dense
search engine (hybrid dual-write, or remote-first when
``state.role=primary``). Explicit Qdrant still wins. Kill-switch:
``KAZMA_PGVECTOR=0``.

Factory re-reads ConfigStore live (mirrors ``get_proxy_provider`` / HITL).
Never break chat: remote failures fall back per ``failover.on_remote_error``.
"""

from __future__ import annotations

import functools
import importlib
import logging
import threading
import time
from contextlib import nullcontext
from typing import Any, Protocol, runtime_checkable

from kazma_core.spaces.row_work import door_hides, install_statements, row_statements
from kazma_core.spaces.scope import space_named_or_bound, space_of_record, spaces_enforced

logger = logging.getLogger(__name__)

# Liveness-probe cache TTL for remote vector backends' `available` property.
_READY_PROBE_TTL = 60.0

#: Last probe of each remote vector store, keyed ``(provider, target)``:
#: ``(checked_at, state)``. Shared by every backend instance — they are built
#: per call, so a per-instance cache probed on every search. A probe opens a
#: connection; :func:`vector_capability` only READS this (routes call it on
#: the event loop), and :func:`probe_vector_backend` fills it at boot.
_REMOTE_VECTOR_STATE: dict[tuple[str, str], tuple[float, str]] = {}

#: Probe states in which a remote vector store takes searches and writes.
#: The others: ``missing`` (no pgvector on that Postgres), ``not_permitted``
#: (the role may not create the extension or the table),
#: ``dimension_mismatch`` (the table holds another vector size),
#: ``unauthorized`` (Qdrant refused the key), ``unreachable``.
_USABLE_REMOTE_STATES = frozenset({"installed", "installable", "reachable"})
#: Probe states in which a Postgres holds no vector table at all: no
#: extension (``missing``), the extension not created yet (``installable``:
#: a vector column cannot outlive its extension), or no table and a role that
#: may not make one (``not_permitted``). A delete there has nothing to remove.
_NO_VECTOR_TABLE_STATES = frozenset({"missing", "installable", "not_permitted"})
#: Probes run on worker threads; one transition, one log line.
_REMOTE_VECTOR_LOCK = threading.Lock()

#: ``(dsn, table)`` pairs whose extension, table and index this process has
#: created or found. Dropped when an operation on the table fails, so a table
#: removed underneath (the 2026-08-14 shared-database incident) is recreated.
_PGVECTOR_TABLES_READY: set[tuple[str, str]] = set()
_PGVECTOR_INDEX_WARNED: set[tuple[str, str]] = set()

#: What a vector delete found (S4-01 H5, 0b review M1).
_VECTOR_GONE = "gone"
_VECTOR_KEPT = "kept under another space"
_VECTOR_UNSEEN = "asked from another space's door, which cannot see it once the lock is armed"
#: The (id, why) a "not gone" was said for in this process: once each (0b
#: review L1); a new reason for the same id is said again (delta review L-d).
_VECTOR_KEPT_SAID: set[tuple[str, str]] = set()


def _say_vector_kept(item_id: str, outcome: str) -> None:
    """WARNING the first time an id is not gone for this reason, DEBUG after:
    the forget journal retries it every pass."""
    key = (item_id, outcome)
    first = key not in _VECTOR_KEPT_SAID
    if first:
        if len(_VECTOR_KEPT_SAID) >= 10_000:
            _VECTOR_KEPT_SAID.clear()
        _VECTOR_KEPT_SAID.add(key)
    logger.log(logging.WARNING if first else logging.DEBUG,
               "[pgvector] the vector of %s is not known to be gone (%s); the forget journal retries it",
               item_id, outcome)

#: Read-only: the extension, whether the table exists or may be created,
#: and the existing table's vector size (``atttypmod`` is the dimension for
#: ``vector(n)``, -1 for an unsized column). Both parameters are the table.
_PGVECTOR_STATE_SQL = """
    SELECT
      EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector'),
      EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector'),
      COALESCE(has_schema_privilege(current_schema(), 'CREATE'), false),
      (SELECT a.atttypmod FROM pg_attribute a
        WHERE a.attrelid = pg_catalog.to_regclass(%s) AND a.attname = 'embedding'
          AND NOT a.attisdropped),
      pg_catalog.to_regclass(%s) IS NOT NULL
"""


def _remote_state_detail(provider: str, state: str, *, auto: bool = False) -> str:
    """What a probe state means for memory and what fixes it.

    Shared by the log line, Settings and the Test button, so they cannot say
    different things. Never names the URL or DSN: a DSN carries a password.
    ``auto``: Kazma picked pgvector from the DSN; the operator did not.
    """
    if state == "unchecked":
        return "configured, not checked yet (checked at boot and by every memory search)."
    if provider == "pgvector" and auto and state == "missing":
        return (
            "not used: this Postgres has no 'vector' extension, so memory vectors stay "
            "in local sqlite-vec (pgvector is picked automatically when a Postgres DSN "
            "is set). For vectors in Postgres, run an image that ships pgvector (e.g. "
            "pgvector/pgvector:pg16); KAZMA_PGVECTOR=0 skips this check."
        )
    if provider == "pgvector":
        return {
            "installed": "search + upsert enabled (the 'vector' extension is installed).",
            "installable": "search + upsert enabled (the 'vector' extension is created on first use).",
            "missing": (
                "this Postgres has no 'vector' extension, so remote vector search and "
                "writes are off and memory vectors stay in local sqlite-vec. Run a Postgres "
                "image that ships pgvector (e.g. pgvector/pgvector:pg16), or set "
                "KAZMA_PGVECTOR=0 to choose sqlite-vec on purpose."
            ),
            "not_permitted": (
                "this Postgres ships the 'vector' extension but Kazma's database role may "
                "not create the extension or its vector table, so remote vector search and "
                "writes are off. As a superuser, run CREATE EXTENSION vector; in this "
                "database and grant the role CREATE on its schema (Kazma re-checks within "
                "a minute), or set KAZMA_PGVECTOR=0."
            ),
            "dimension_mismatch": (
                "the vector table holds a different vector size than the embedder makes, "
                "so remote vector search and writes are off. Point "
                "memory.backends.vector.collection at a new table name and run Settings → "
                "Memory → Rebuild embeddings, or set KAZMA_PGVECTOR=0."
            ),
            "unreachable": (
                "Postgres did not answer the last check, so remote vector search and "
                "writes are off until it does."
            ),
        }.get(state, f"unexpected probe state {state!r}.")
    return {
        "reachable": "search + upsert enabled (the server answered).",
        "unauthorized": (
            "the server refused the API key, so remote vector search and writes are "
            "off until the key in Settings → Memory is fixed."
        ),
        "unreachable": (
            "the server did not answer the last check, so remote vector search and "
            "writes are off until it does."
        ),
    }.get(state, f"unexpected probe state {state!r}.")


def _record_remote_state(
    provider: str, target: str, state: str, note: str = "", *, auto: bool = False
) -> str:
    """Store a probe result, and say so when a store stops or starts working.

    A WARNING on each change into an unusable state — at boot, that is the
    one line naming a misconfigured store — and an INFO when it recovers.
    ``note`` adds specifics (never a URL or DSN). An auto-selected pgvector
    on a Postgres without the extension is the expected fallback, not a
    fault: that one is said at INFO.
    """
    key = (provider, target)
    with _REMOTE_VECTOR_LOCK:
        previous = _REMOTE_VECTOR_STATE.get(key)
        _REMOTE_VECTOR_STATE[key] = (time.monotonic(), state)
    before = previous[1] if previous else None
    if state != before:
        if state not in _USABLE_REMOTE_STATES:
            detail = _remote_state_detail(provider, state, auto=auto)
            level = logging.INFO if auto and state == "missing" else logging.WARNING
            logger.log(level, "[%s] %s%s", provider, detail, f" ({note})" if note else "")
        elif before is not None and before not in _USABLE_REMOTE_STATES:
            logger.info(
                "[%s] vector store usable again: %s",
                provider,
                _remote_state_detail(provider, state),
            )
    return state


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0][:200] if text else type(exc).__name__


@functools.lru_cache(maxsize=1)
def _pg_driver_errors() -> tuple[type[BaseException], ...]:
    """The ``Error`` base of each importable Postgres driver.

    Cached: a failed import is not remembered by Python, and retrying the
    one that is absent would search ``sys.path`` on every probe.
    """
    found: list[type[BaseException]] = []
    for name in ("psycopg", "psycopg2"):
        try:
            found.append(importlib.import_module(name).Error)
        except ImportError:
            continue
    return tuple(found)

__all__ = [
    "DEFAULT_BACKENDS_CFG",
    "VectorBackend",
    "LocalSqliteVectorBackend",
    "get_backends_cfg",
    "get_vector_backend",
    "pgvector_table",
    "vector_capability",
    "save_backends_cfg",
    "mask_backends_cfg",
    "test_embedder_backend",
    "test_vector_backend",
    "reset_backends_to_local",
    "is_sensitive_backend_key",
]

DEFAULT_BACKENDS_CFG: dict[str, Any] = {
    "mode": "local",  # local | hybrid | remote
    "vector": {
        "provider": "sqlite_vec",  # sqlite_vec | pgvector | qdrant
        "url": "",
        "api_key": "",
        "collection": "kazma_memory",
        "dimension": 1024,
    },
    "embedder": {
        "provider": "local",  # local | openai_compat
        "model": "BAAI/bge-m3",
        "base_url": "",
        "api_key": "",
        "dim": 1024,
    },
    "graph": {
        "provider": "sqlite",  # sqlite | neo4j
        "url": "",
        "user": "neo4j",
        "password": "",
        "api_key": "",
    },
    # Shared cognitive state dual-mirror (multi-replica base)
    "state": {
        "provider": "sqlite",  # sqlite | postgres
        "url": "",  # Postgres DSN when provider=postgres
        "role": "mirror",  # mirror (assist) | primary (fail-closed recall)
        "region": "",  # optional region id for #77 conflict policy
        "conflict_policy": "last_write_wins",  # last_write_wins | origin_wins | fail_closed
    },
    "failover": {
        "on_remote_error": "local",  # local | empty | raise
        "timeout_ms": 5000,
    },
}

# Local is always write-ready. Remote becomes write-ready when URL is set
# and the adapter can open (probe/upsert/search implemented for Qdrant +
# pgvector optional driver).
_LOCAL_VECTOR = frozenset({"sqlite_vec", "local", "local_sqlite"})
_REMOTE_VECTOR = frozenset({"qdrant", "pgvector"})


@runtime_checkable
class VectorBackend(Protocol):
    """Pluggable dense-vector store for memory recall (SaaS base)."""

    name: str
    write_ready: bool

    @property
    def available(self) -> bool: ...

    def search(
        self,
        query_vec: list[float] | None,
        *,
        tenant_id: str | None = None,
        tier: str | list[str] | None = "recall",
        limit: int = 10,
        kind: str | None = None,
    ) -> list[tuple[str, float]]: ...

    def upsert(
        self,
        item_id: str,
        vec: list[float],
        *,
        tenant_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool: ...

    def delete(self, item_id: str, *, tenant_id: str | None = None) -> bool: ...

    def similarities(
        self,
        query_vec: list[float] | None,
        ids: list[str],
        *,
        tenant_id: str | None = None,
        kind: str | None = None,
    ) -> dict[str, float]:
        """Cosine of exactly these items with *query_vec*; an unknown one is absent."""
        ...


class LocalSqliteVectorBackend:
    """Default VectorBackend — wraps :class:`VectorEngine` on primary DB."""

    name = "sqlite_vec"
    write_ready = True

    def __init__(self, conn: Any) -> None:
        from kazma_core.memory.vector_engine import VectorEngine

        self._engine = VectorEngine(conn)
        self._conn = conn

    @property
    def available(self) -> bool:
        return bool(self._engine.available)

    def search(
        self,
        query_vec: list[float] | None,
        *,
        tenant_id: str | None = None,
        tier: str | list[str] | None = "recall",
        limit: int = 10,
        kind: str | None = None,
    ) -> list[tuple[str, float]]:
        tenant_id = space_named_or_bound(tenant_id)
        if str(kind or "") == "belief":
            return self._engine.search_beliefs(query_vec, tenant_id=tenant_id, limit=limit)
        return self._engine.search(
            query_vec, tenant_id=tenant_id, tier=tier, limit=limit
        )

    def upsert(
        self,
        item_id: str,
        vec: list[float],
        *,
        tenant_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        """Store the float32 embedding on its row (local path).

        ``meta["kind"] == "belief"`` targets the beliefs table; anything else
        is an episode. The model version is stamped with the vector, so the
        search never compares it with another model's vectors.
        """
        del tenant_id  # row id is global PK
        if not item_id or not vec:
            return False
        table = "beliefs" if str((meta or {}).get("kind") or "") == "belief" else "episodes"
        try:
            import struct

            from kazma_core.memory.embedder import get_embedding_model_name

            blob = struct.pack(f"{len(vec)}f", *vec)
            self._conn.execute(
                f"UPDATE {table} SET embedding=?, embedding_model_version=? WHERE id=?",
                (blob, get_embedding_model_name() or "", item_id),
            )
            self._conn.commit()
            return True
        except Exception:
            logger.debug("[vector_backend] local upsert failed", exc_info=True)
            return False

    def delete(self, item_id: str, *, tenant_id: str | None = None) -> bool:
        del tenant_id
        try:
            self._conn.execute(
                "UPDATE episodes SET embedding=NULL WHERE id=?", (item_id,)
            )
            self._conn.commit()
            return True
        except Exception:
            return False

    def similarities(
        self,
        query_vec: list[float] | None,
        ids: list[str],
        *,
        tenant_id: str | None = None,
        kind: str | None = None,
    ) -> dict[str, float]:
        del tenant_id  # row id is global PK
        return self._engine.similarities(
            query_vec, ids, kind="belief" if str(kind or "") == "belief" else "episode"
        )


class _EmptyVectorBackend:
    """Fail-open empty results (failover policy ``empty``)."""

    name = "empty"
    write_ready = False

    @property
    def available(self) -> bool:
        return False

    def search(self, query_vec, *, tenant_id=None, tier=None, limit=10, kind=None):
        return []

    def upsert(self, item_id, vec, *, tenant_id=None, meta=None):
        return False

    def delete(self, item_id, *, tenant_id=None):
        return False

    def similarities(self, query_vec, ids, *, tenant_id=None, kind=None):
        return {}


class QdrantVectorBackend:
    """Qdrant REST vector backend (search + upsert + delete).

    Uses httpx against the Collections/Points HTTP API. Collection is
    auto-created on first upsert when missing.
    """

    name = "qdrant"
    write_ready = True

    def __init__(
        self,
        *,
        url: str,
        api_key: str = "",
        collection: str = "kazma_memory",
        dimension: int = 1024,
        timeout_s: float = 5.0,
    ) -> None:
        self._url = (url or "").rstrip("/")
        self._api_key = api_key or ""
        self._collection = collection or "kazma_memory"
        self._dim = int(dimension or 1024)
        self._timeout = max(0.5, float(timeout_s))

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self._api_key:
            h["api-key"] = self._api_key
        return h

    def probe(self, *, force: bool = False) -> str:
        """``reachable`` / ``unauthorized`` / ``unreachable``, cached 60 s per URL.

        TTL-cached (audit finding): a once-set result was never re-probed, so
        a server that went down after boot stayed "available" forever. A 401 or
        403 used to count as up (``< 500``), and every call after it failed
        on the same refused key.
        """
        import httpx

        key = ("qdrant", self._url)
        hit = _REMOTE_VECTOR_STATE.get(key)
        if not force and hit is not None and (time.monotonic() - hit[0]) < _READY_PROBE_TTL:
            return hit[1]
        state = "unreachable"
        try:
            with httpx.Client(timeout=self._timeout) as client:
                r = client.get(
                    f"{self._url}/collections/{self._collection}",
                    headers=self._headers(),
                )
            # 404 = collection missing but server up → the first upsert makes it
            if r.status_code in (401, 403):
                state = "unauthorized"
            elif r.status_code < 500:
                state = "reachable"
        except (httpx.HTTPError, httpx.InvalidURL, OSError):
            logger.debug("[qdrant] probe failed", exc_info=True)
        return _record_remote_state("qdrant", self._url, state)

    @property
    def available(self) -> bool:
        return bool(self._url) and self.probe() in _USABLE_REMOTE_STATES

    def _ensure_collection(self, client: Any) -> None:
        r = client.get(
            f"{self._url}/collections/{self._collection}",
            headers=self._headers(),
        )
        if r.status_code == 200:
            return
        client.put(
            f"{self._url}/collections/{self._collection}",
            headers=self._headers(),
            json={
                "vectors": {
                    "size": self._dim,
                    "distance": "Cosine",
                }
            },
        )

    def search(
        self,
        query_vec: list[float] | None,
        *,
        tenant_id: str | None = None,
        tier: str | list[str] | None = "recall",
        limit: int = 10,
        kind: str | None = None,
    ) -> list[tuple[str, float]]:
        tenant_id = space_named_or_bound(tenant_id)
        if not query_vec or not self._url:
            return []
        try:
            import httpx

            with httpx.Client(timeout=self._timeout) as client:
                body: dict[str, Any] = {
                    "vector": list(query_vec),
                    "limit": max(1, int(limit)),
                    "with_payload": True,
                }
                # Optional filter by tenant in payload
                must: list[dict[str, Any]] = [
                    {"key": "tenant_id", "match": {"value": tenant_id}}
                ]
                if isinstance(tier, (list, tuple)) and tier:
                    must.append({"key": "tier", "match": {"any": list(tier)}})
                elif tier:
                    must.append({"key": "tier", "match": {"value": str(tier)}})
                if kind:
                    must.append({"key": "kind", "match": {"value": str(kind)}})
                body["filter"] = {"must": must}
                r = client.post(
                    f"{self._url}/collections/{self._collection}/points/search",
                    headers=self._headers(),
                    json=body,
                )
                if r.status_code >= 400:
                    return []
                out: list[tuple[str, float]] = []
                for hit in (r.json() or {}).get("result") or []:
                    pid = str(hit.get("id") or "")
                    score = float(hit.get("score") or 0.0)
                    # Prefer payload episode_id if present
                    pl = hit.get("payload") or {}
                    eid = str(pl.get("episode_id") or pid)
                    if eid:
                        out.append((eid, score))
                return out
        except Exception:
            logger.debug("[qdrant] search failed", exc_info=True)
            return []

    def similarities(
        self,
        query_vec: list[float] | None,
        ids: list[str],
        *,
        tenant_id: str | None = None,
        kind: str | None = None,
    ) -> dict[str, float]:
        """A search confined to these items: Qdrant scores exactly them."""
        tenant_id = space_named_or_bound(tenant_id)
        wanted = list(dict.fromkeys(str(i) for i in ids if i))
        if not query_vec or not wanted or not self._url:
            return {}
        try:
            import httpx

            must: list[dict[str, Any]] = [
                {"key": "tenant_id", "match": {"value": tenant_id}},
                {"key": "episode_id", "match": {"any": wanted}},
            ]
            if kind:
                must.append({"key": "kind", "match": {"value": str(kind)}})
            with httpx.Client(timeout=self._timeout) as client:
                r = client.post(
                    f"{self._url}/collections/{self._collection}/points/search",
                    headers=self._headers(),
                    json={
                        "vector": list(query_vec),
                        "limit": len(wanted),
                        "with_payload": True,
                        "filter": {"must": must},
                    },
                )
            if r.status_code >= 400:
                return {}
            out: dict[str, float] = {}
            for hit in (r.json() or {}).get("result") or []:
                eid = str((hit.get("payload") or {}).get("episode_id") or "")
                if eid in wanted:
                    out[eid] = float(hit.get("score") or 0.0)
            return out
        except Exception:
            logger.debug("[qdrant] similarity lookup failed", exc_info=True)
            return {}

    def upsert(
        self,
        item_id: str,
        vec: list[float],
        *,
        tenant_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        tenant_id = space_named_or_bound(tenant_id)
        if not item_id or not vec or not self._url:
            return False
        try:
            import httpx

            payload = {"tenant_id": tenant_id, "episode_id": item_id}
            if meta:
                payload.update({k: v for k, v in meta.items() if v is not None})
            # Qdrant point ids must be uuid or unsigned int — use hash string as uuid5-like hex
            import hashlib

            point_id = hashlib.md5(item_id.encode("utf-8"), usedforsecurity=False).hexdigest()
            # Format as UUID
            point_uuid = (
                f"{point_id[:8]}-{point_id[8:12]}-{point_id[12:16]}-"
                f"{point_id[16:20]}-{point_id[20:32]}"
            )
            with httpx.Client(timeout=self._timeout) as client:
                self._ensure_collection(client)
                r = client.put(
                    f"{self._url}/collections/{self._collection}/points"
                    "?wait=true",
                    headers=self._headers(),
                    json={
                        "points": [
                            {
                                "id": point_uuid,
                                "vector": list(vec),
                                "payload": payload,
                            }
                        ]
                    },
                )
                return r.status_code < 300
        except Exception:
            logger.debug("[qdrant] upsert failed", exc_info=True)
            return False

    def _tenant_call(self, op: str, body: dict[str, Any], tenant_id: str) -> Any:
        """One call over the points of *tenant_id* (``count``, ``delete``):
        every point carries its space in its payload (:meth:`upsert`).
        ``None`` when the collection does not exist; ``RuntimeError`` when
        Qdrant does not answer it -- read as nothing there, a space's erase
        would answer done over its vectors."""
        import httpx

        if not self._url or not str(tenant_id or ""):
            raise RuntimeError("no Qdrant index, or no space, to read")
        query = "?wait=true" if op == "delete" else ""
        tenant = {"must": [{"key": "tenant_id", "match": {"value": str(tenant_id)}}]}
        try:
            with httpx.Client(timeout=self._timeout) as client:
                r = client.post(f"{self._url}/collections/{self._collection}/points/{op}{query}",
                                headers=self._headers(), json={**body, "filter": tenant})
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Qdrant did not answer a {op} of a space's points") from exc
        if r.status_code == 404:
            return None
        if r.status_code >= 300:
            raise RuntimeError(f"Qdrant answered {r.status_code} to a {op} of a space's points")
        return r.json()

    def tenant_points(self, tenant_id: str) -> int:
        """How many points of *tenant_id* the collection holds (Spaces: a
        space's count and erase, ``space_data``)."""
        answer = self._tenant_call("count", {"exact": True}, tenant_id)
        return int(((answer or {}).get("result") or {}).get("count") or 0)

    def erase_tenant(self, tenant_id: str) -> int:
        """Delete every point of *tenant_id* (a space's erase). Returns how
        many there were."""
        there = self.tenant_points(tenant_id)
        if there:
            self._tenant_call("delete", {}, tenant_id)
        return there

    def delete(self, item_id: str, *, tenant_id: str | None = None) -> bool:
        del tenant_id
        if not item_id or not self._url:
            return False
        try:
            import hashlib

            import httpx

            point_id = hashlib.md5(item_id.encode("utf-8"), usedforsecurity=False).hexdigest()
            point_uuid = (
                f"{point_id[:8]}-{point_id[8:12]}-{point_id[12:16]}-"
                f"{point_id[16:20]}-{point_id[20:32]}"
            )
            with httpx.Client(timeout=self._timeout) as client:
                r = client.post(
                    f"{self._url}/collections/{self._collection}/points/delete"
                    "?wait=true",
                    headers=self._headers(),
                    json={"points": [point_uuid]},
                )
                return r.status_code < 300
        except Exception:
            return False


class PgvectorBackend:
    """Postgres + pgvector backend (optional ``psycopg`` / ``psycopg2``).

    Expects a table (auto-created)::

        CREATE TABLE IF NOT EXISTS kazma_memory_vectors (
          id TEXT PRIMARY KEY,
          tenant_id TEXT NOT NULL,
          tier TEXT,
          embedding vector(N),
          meta JSONB
        );
    """

    name = "pgvector"
    write_ready = True

    def __init__(
        self,
        *,
        dsn: str,
        collection: str = "kazma_memory_vectors",
        dimension: int = 1024,
        timeout_s: float = 5.0,
        auto: bool = False,
    ) -> None:
        self._dsn = dsn or ""
        # Auto-selected from the DSN rather than chosen (see vector_auto).
        self._auto = auto
        self._table = _pgvector_table_name(collection)
        self._dim = int(dimension or 1024)
        self._timeout = max(0.5, float(timeout_s))
        self._kazmas_database: bool | None = None

    def _connect(self) -> Any:
        kazmas = self._kazmas_database
        if kazmas is None:
            # The one answer (S4-01 step 5 review M1), read with this
            # backend's own timeout and kept only once it cannot change: told
            # by identity (armed), or Kazma's own by address. Not armed, "not
            # by address" is asked again, by address alone with no I/O (delta
            # review N1). None: not told; armed, refused (_armed_door).
            from kazma_core.db import row_security
            from kazma_core.db.availability import kazma_database

            told = row_security.armed()
            kazmas = kazma_database(self._dsn, timeout=self._timeout)
            if kazmas is not None and (told or kazmas):
                self._kazmas_database = kazmas
        from kazma_core.memory.state_backend import _armed_door

        held = _armed_door(kazmas, store="pgvector", dsn=self._dsn)
        if held is not None:
            return held
        if kazmas:
            # Kazma's own database: which door it goes through is counted
            # (Spaces S4-01 step 1, report mode; nothing is refused).
            from kazma_core.db import space_doors

            space_doors.checkout("pgvector")
        try:
            import psycopg

            return psycopg.connect(self._dsn, connect_timeout=int(self._timeout))
        except ImportError:
            import psycopg2

            return psycopg2.connect(self._dsn, connect_timeout=int(self._timeout))

    def probe(self, *, force: bool = False) -> str:
        """Whether this Postgres can hold vectors: cached 60 s, or fresh with ``force``.

        ``installed`` / ``installable`` (``CREATE EXTENSION`` will find it) /
        ``missing`` / ``not_permitted`` (this role may not create the
        extension or the table) / ``dimension_mismatch`` (the table holds
        another vector size) / ``unreachable``. Read-only: catalog queries,
        no DDL.

        The probe used to be ``SELECT 1``, which a Postgres without pgvector
        passes. The live install ran ``postgres:16-alpine``; pgvector was
        auto-selected from the DSN, and every search, upsert and delete paid
        a connection and a refused statement, logged only at DEBUG — 142
        ``CREATE TABLE``s and 63 ``DELETE``s a week — while Settings said
        "search + upsert enabled". Recall kept working only because it fell
        back to sqlite-vec (2026-09-25).
        """
        key = ("pgvector", self._dsn)
        hit = _REMOTE_VECTOR_STATE.get(key)
        if not force and hit is not None and (time.monotonic() - hit[0]) < _READY_PROBE_TTL:
            return hit[1]
        state, note = "unreachable", ""
        try:
            # The catalog, no row of any space (S4-01 review 41: unbound, it
            # read as "unreachable" for every space).
            with install_statements("a ping: whether this Postgres can hold vectors"):
                conn = self._connect()
                try:
                    cur = conn.cursor()
                    cur.execute(_PGVECTOR_STATE_SQL, (self._table, self._table))
                    installed, installable, may_create, table_dim, table_exists = cur.fetchone()
                    cur.close()
                finally:
                    conn.close()
            if not installed and not installable:
                state = "missing"
            elif table_exists and table_dim not in (None, -1) and int(table_dim) != self._dim:
                # CREATE TABLE IF NOT EXISTS never alters it: every write
                # would be refused for its size.
                state = "dimension_mismatch"
                note = f"table {self._table} holds {table_dim}, the embedder makes {self._dim}"
            elif not table_exists and not may_create:
                state = "not_permitted"
                note = f"no CREATE on the schema for table {self._table}"
            else:
                state = "installed" if installed else "installable"
        except Exception:  # noqa: BLE001 — on recall's path; see below
            # Broad on purpose: ``available`` is read inside every recall, and
            # a driver can fail outside its own hierarchy (psycopg2 raises
            # UnicodeDecodeError on a localized server's messages). Any
            # failure means "not usable now"; the state says so.
            logger.debug("[pgvector] extension probe failed", exc_info=True)
        # Creating the extension already failed for this role. The catalog
        # still says "installable"; only a superuser's CREATE EXTENSION (then
        # it says "installed") changes the answer, so do not retry each probe.
        if state == "installable" and hit is not None and hit[1] == "not_permitted":
            state = "not_permitted"
        return _record_remote_state("pgvector", self._dsn, state, note, auto=self._auto)

    @property
    def available(self) -> bool:
        """True only when this Postgres has, or can create, the extension."""
        return bool(self._dsn) and self.probe() in _USABLE_REMOTE_STATES

    def _table_failed(self) -> None:
        """Forget that the table is ready: the next call re-creates what is gone."""
        _PGVECTOR_TABLES_READY.discard((self._dsn, self._table))

    def _ensure_table(self) -> None:
        """Extension, table and index — checked once per process per table,
        on a connection of their own (S4-01 review 23: on the caller's, up to
        three commits came before the caller's statement, which then ran in a
        transaction of its own, no space's).

        Each statement commits or rolls back on its own. In one transaction a
        refused ``CREATE EXTENSION`` (the role may not) or ``CREATE INDEX``
        (HNSW stops at 2000 dimensions) aborted the block and took the
        ``CREATE TABLE`` down with it, so every later call failed the same way.
        """
        key = (self._dsn, self._table)
        if key in _PGVECTOR_TABLES_READY:
            return
        with install_statements("the vector table, made once for every space"):
            conn = self._connect()
            try:
                self._make_table(conn, key)
            finally:
                conn.close()

    def _make_table(self, conn: Any, key: tuple[str, str]) -> None:
        from kazma_core.db.pg_schema import ensure_schema

        errors = _pg_driver_errors()
        cur = conn.cursor()
        try:
            try:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
                conn.commit()
            except errors:
                conn.rollback()
                # A concurrent CREATE can lose the race and still leave it there.
                cur.execute(
                    "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
                )
                if not cur.fetchone()[0]:
                    _record_remote_state(
                        "pgvector", self._dsn, "not_permitted", "CREATE EXTENSION was refused"
                    )
                    raise
            # Named: the second lock keys pgvector's rule by its table (S4-01 M9).
            ensure_schema(cur, [
                f"""
                CREATE TABLE IF NOT EXISTS {self._table} (
                  id TEXT PRIMARY KEY,
                  tenant_id TEXT NOT NULL,
                  tier TEXT,
                  embedding vector({self._dim}),
                  meta JSONB DEFAULT '{{}}'::jsonb
                )
                """
            ], vector_table=self._table)
            conn.commit()
            try:
                ensure_schema(cur, [
                    f"""
                    CREATE INDEX IF NOT EXISTS {self._table}_hnsw
                    ON {self._table}
                    USING hnsw (embedding vector_cosine_ops)
                    """
                ])
                conn.commit()
            except errors as exc:
                conn.rollback()
                if key not in _PGVECTOR_INDEX_WARNED:
                    _PGVECTOR_INDEX_WARNED.add(key)
                    logger.warning(
                        "[pgvector] no HNSW index on %s (%s); vector search scans the table",
                        self._table,
                        _first_line(exc),
                    )
        finally:
            cur.close()
        _PGVECTOR_TABLES_READY.add(key)

    def search(
        self,
        query_vec: list[float] | None,
        *,
        tenant_id: str | None = None,
        tier: str | list[str] | None = "recall",
        limit: int = 10,
        kind: str | None = None,
    ) -> list[tuple[str, float]]:
        tenant_id = space_named_or_bound(tenant_id)
        if not query_vec or not self._dsn or not self.available:
            return []
        try:
            self._ensure_table()
            conn = self._connect()
            try:
                cur = conn.cursor()
                emb = "[" + ",".join(str(float(x)) for x in query_vec) + "]"
                kind_sql = ""
                kind_params: list[Any] = []
                if kind:
                    kind_sql = " AND COALESCE(meta->>'kind', 'episode') = %s"
                    kind_params = [str(kind)]
                if isinstance(tier, (list, tuple)) and tier:
                    placeholders = ",".join(["%s"] * len(tier))
                    cur.execute(
                        f"""
                        SELECT id, 1 - (embedding <=> %s::vector) AS score
                        FROM {self._table}
                        WHERE tenant_id = %s AND tier IN ({placeholders}){kind_sql}
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        [emb, tenant_id, *list(tier), *kind_params, emb, int(limit)],
                    )
                elif tier:
                    cur.execute(
                        f"""
                        SELECT id, 1 - (embedding <=> %s::vector) AS score
                        FROM {self._table}
                        WHERE tenant_id = %s AND tier = %s{kind_sql}
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        (emb, tenant_id, str(tier), *kind_params, emb, int(limit)),
                    )
                else:
                    cur.execute(
                        f"""
                        SELECT id, 1 - (embedding <=> %s::vector) AS score
                        FROM {self._table}
                        WHERE tenant_id = %s{kind_sql}
                        ORDER BY embedding <=> %s::vector
                        LIMIT %s
                        """,
                        (emb, tenant_id, *kind_params, emb, int(limit)),
                    )
                rows = cur.fetchall()
                cur.close()
                return [(str(r[0]), float(r[1] or 0.0)) for r in rows]
            finally:
                conn.close()
        except Exception:
            self._table_failed()
            logger.debug("[pgvector] search failed", exc_info=True)
            return []

    def similarities(
        self,
        query_vec: list[float] | None,
        ids: list[str],
        *,
        tenant_id: str | None = None,
        kind: str | None = None,
    ) -> dict[str, float]:
        """Cosine of exactly these rows with *query_vec* (one statement)."""
        tenant_id = space_named_or_bound(tenant_id)
        wanted = list(dict.fromkeys(str(i) for i in ids if i))
        if not query_vec or not wanted or not self._dsn or not self.available:
            return {}
        try:
            self._ensure_table()
            conn = self._connect()
            try:
                cur = conn.cursor()
                emb = "[" + ",".join(str(float(x)) for x in query_vec) + "]"
                kind_sql = ""
                params: list[Any] = [emb, tenant_id, wanted]
                if kind:
                    kind_sql = " AND COALESCE(meta->>'kind', 'episode') = %s"
                    params.append(str(kind))
                cur.execute(
                    f"""
                    SELECT id, 1 - (embedding <=> %s::vector) AS score
                    FROM {self._table}
                    WHERE tenant_id = %s AND id = ANY(%s){kind_sql}
                    """,
                    params,
                )
                rows = cur.fetchall()
                cur.close()
                return {str(r[0]): float(r[1]) for r in rows if r[1] is not None}
            finally:
                conn.close()
        except Exception:
            self._table_failed()
            logger.debug("[pgvector] similarity lookup failed", exc_info=True)
            return {}

    def upsert(
        self,
        item_id: str,
        vec: list[float],
        *,
        tenant_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        # The hybrid backend writes here on every upsert; on a Postgres with no
        # pgvector that was a refused CREATE TABLE each time.
        tenant_id = space_named_or_bound(tenant_id)
        if not item_id or not vec or not self._dsn or not self.available:
            return False
        try:
            self._ensure_table()
            # The vector of a row of *tenant_id*, in that space where Kazma
            # writes it itself (S4-01 review 20: the turns' vectors, the text
            # fill and the repair wrote them with nothing bound).
            with row_statements(tenant_id):
                return self._write_vector(item_id, vec, tenant_id, meta)
        except Exception:
            self._table_failed()
            logger.debug("[pgvector] upsert failed", exc_info=True)
            return False

    def _write_vector(self, item_id: str, vec: list[float], tenant_id: str, meta: dict[str, Any] | None) -> bool:
        from kazma_core.db.pg_helpers import json_dumps as _pg_json

        conn = self._connect()
        try:
            cur = conn.cursor()
            emb = "[" + ",".join(str(float(x)) for x in vec) + "]"
            tier = (meta or {}).get("tier") or "episodic"
            cur.execute(
                f"""
                INSERT INTO {self._table} (id, tenant_id, tier, embedding, meta)
                VALUES (%s, %s, %s, %s::vector, %s::jsonb)
                ON CONFLICT (id) DO UPDATE SET
                  tenant_id = EXCLUDED.tenant_id,
                  tier = EXCLUDED.tier,
                  embedding = EXCLUDED.embedding,
                  meta = EXCLUDED.meta
                """,
                (
                    item_id,
                    tenant_id,
                    tier,
                    emb,
                    _pg_json(meta or {}),  # NUL-free (pg_helpers.strip_nul)
                ),
            )
            conn.commit()
            cur.close()
            return True
        finally:
            conn.close()

    def delete(self, item_id: str, *, tenant_id: str | None = None) -> bool:
        """Delete the vector of *item_id*, of *tenant_id* (its row's own space:
        its door, and once Spaces is enforced named in the statement, an
        empty space the owner's; with Spaces off by id, as before: 0b review
        L1). True when it is gone: deleted now, or none of that id is left.
        Not gone -- False and a WARNING once per id, so the forget journal
        retries it -- when a vector of that id is kept under another space,
        or the door is a request's of another space, whose "nothing there"
        says nothing once the lock is armed (0b review M1). S4-01 H5: the
        tenant was dropped and "erased" answered whatever the statement found."""
        if not item_id or not self._dsn:
            return False
        named = space_of_record(tenant_id) if tenant_id else ""
        state = self.probe()
        if state in _NO_VECTOR_TABLE_STATES:
            # No table can hold the vector, so it is gone: no statement is sent
            # (the DELETE could only fail, 63 a week live). This answered "not
            # deleted", and every forget queued a remote retry no pass could
            # finish, a WARNING each 15 minutes (live 2026-10-14).
            return True
        if state not in _USABLE_REMOTE_STATES and state != "dimension_mismatch":
            return False  # unreachable: the forget journal retries it
        try:
            if state != "dimension_mismatch":
                # The table may not exist yet on a server where the
                # extension is installed but nothing has written. A table
                # of another size exists: the row is deleted from it as is.
                self._ensure_table()
            with row_statements(named) if named else nullcontext():
                outcome = self._delete_vector(str(item_id), named if spaces_enforced() else "")
        except Exception:
            self._table_failed()
            logger.debug("[pgvector] delete failed", exc_info=True)
            return False
        if outcome == _VECTOR_GONE:
            return True
        _say_vector_kept(str(item_id), outcome)
        return False

    def _delete_vector(self, item_id: str, space: str) -> str:
        """Delete it: :data:`_VECTOR_GONE`, or why it is not known to be gone."""
        conn = self._connect()
        try:
            cur = conn.cursor()
            if space:
                cur.execute(f"DELETE FROM {self._table} WHERE id = %s AND COALESCE(NULLIF(tenant_id, ''), "
                            "'default') = %s RETURNING id", (item_id, space))
            else:
                cur.execute(f"DELETE FROM {self._table} WHERE id = %s RETURNING id", (item_id,))
            outcome = _VECTOR_GONE
            if not cur.fetchall():
                if space and door_hides(space):
                    outcome = _VECTOR_UNSEEN
                else:
                    cur.execute(f"SELECT 1 FROM {self._table} WHERE id = %s", (item_id,))
                    outcome = _VECTOR_KEPT if cur.fetchone() is not None else _VECTOR_GONE
            conn.commit()
            cur.close()
            return outcome
        finally:
            conn.close()


class HybridVectorBackend:
    """Search both and merge; always dual-write to local + remote."""

    name = "hybrid"
    write_ready = True

    def __init__(self, remote: Any, local: Any) -> None:
        self._remote = remote
        self._local = local

    @property
    def available(self) -> bool:
        return bool(
            getattr(self._remote, "available", False)
            or getattr(self._local, "available", False)
        )

    def search(
        self,
        query_vec: list[float] | None,
        *,
        tenant_id: str | None = None,
        tier: str | list[str] | None = "recall",
        limit: int = 10,
        kind: str | None = None,
    ) -> list[tuple[str, float]]:
        """The remote index's nearest and the local store's, merged by id.

        It returned the remote's hits alone whenever there were any, so a
        memory not yet in the remote index -- written while it was down, or
        before it was set up -- could not be found by meaning at all (plan
        R8). The local store is the source of truth: its score wins.
        """
        local = self._local.search(
            query_vec, tenant_id=tenant_id, tier=tier, limit=limit, kind=kind
        )
        if not getattr(self._remote, "available", False):
            return local
        merged = dict(self._remote.search(
            query_vec, tenant_id=tenant_id, tier=tier, limit=limit, kind=kind
        ))
        merged.update(local)
        return sorted(merged.items(), key=lambda hit: hit[1], reverse=True)[:limit]

    def similarities(
        self,
        query_vec: list[float] | None,
        ids: list[str],
        *,
        tenant_id: str | None = None,
        kind: str | None = None,
    ) -> dict[str, float]:
        """The remote index's answer, and the local vectors for what it lacks."""
        out: dict[str, float] = {}
        for store in (self._remote, self._local):
            missing = [i for i in ids if i not in out]
            lookup = getattr(store, "similarities", None)
            if not missing or not callable(lookup) or not getattr(store, "available", False):
                continue
            try:
                out.update(lookup(query_vec, missing, tenant_id=tenant_id, kind=kind))
            except Exception:
                logger.debug("[hybrid] similarity lookup failed", exc_info=True)
        return out

    def upsert(
        self,
        item_id: str,
        vec: list[float],
        *,
        tenant_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> bool:
        ok_l = self._local.upsert(item_id, vec, tenant_id=tenant_id, meta=meta)
        ok_r = False
        try:
            ok_r = self._remote.upsert(item_id, vec, tenant_id=tenant_id, meta=meta)
        except Exception:
            logger.debug("[hybrid] remote upsert failed", exc_info=True)
        return bool(ok_l or ok_r)

    def delete(self, item_id: str, *, tenant_id: str | None = None) -> bool:
        a = self._local.delete(item_id, tenant_id=tenant_id)
        b = False
        try:
            b = self._remote.delete(item_id, tenant_id=tenant_id)
        except Exception:
            # Like the upsert above: a remote outage is reported by the probe;
            # the local store is the source of truth for recall.
            logger.debug("[hybrid] remote delete failed", exc_info=True)
        return bool(a or b)


def _pgvector_table_name(collection: str | None) -> str:
    """The table pgvector's vectors live in: the collection's name, letters,
    digits and ``_`` only."""
    default = "kazma_memory_vectors"
    # Lower case, as Postgres folds the unquoted name it is made with (step 2
    # review L1: the rules looked it up as written and found nothing).
    return ("".join(c for c in (collection or default) if c.isalnum() or c == "_") or default).lower()


def pgvector_table(cfg: dict[str, Any]) -> str | None:
    """The table memory's vectors are kept in when they are on pgvector, under
    the name the settings give it, else None. The second lock keys pgvector's
    rule by it (``db/row_security``, Spaces S4-01 review M9)."""
    vec = cfg.get("vector") or {}
    if str(vec.get("provider") or "").lower() != "pgvector" or not str(vec.get("url") or "").strip():
        return None
    return _pgvector_table_name(str(vec.get("collection") or "kazma_memory"))


def _embedding_dimension(vec: dict[str, Any]) -> int:
    """The vector size the embedder makes — the size the local sqlite-vec table uses.

    ``memory.backends.vector.dimension`` (default 1024, in no Settings form)
    used to size the remote table on its own, so an embedder of any other
    size had every pgvector write refused. It is now only the fallback.
    """
    try:
        from kazma_core.memory.embedder import get_embedding_dim

        dim = int(get_embedding_dim())
        if dim > 0:
            return dim
    except (ImportError, TypeError, ValueError):
        logger.debug("[backends] embedding dimension unreadable", exc_info=True)
    return int(vec.get("dimension") or 1024)


def _build_remote_backend(cfg: dict[str, Any]) -> Any | None:
    """Construct Qdrant or pgvector backend from config, or None."""
    vec = cfg.get("vector") or {}
    provider = str(vec.get("provider") or "").lower()
    url = str(vec.get("url") or "").strip()
    if not url:
        return None
    timeout_ms = int((cfg.get("failover") or {}).get("timeout_ms") or 5000)
    timeout_s = max(0.5, timeout_ms / 1000.0)
    dim = _embedding_dimension(vec)
    collection = str(vec.get("collection") or "kazma_memory")
    api_key = str(vec.get("api_key") or "")
    if provider == "qdrant":
        return QdrantVectorBackend(
            url=url,
            api_key=api_key,
            collection=collection,
            dimension=dim,
            timeout_s=timeout_s,
        )
    if provider == "pgvector":
        return PgvectorBackend(
            dsn=url,
            collection=collection,
            dimension=dim,
            timeout_s=timeout_s,
            auto=bool(cfg.get("vector_auto")),
        )
    return None


def vector_capability(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Honest capability matrix for Settings / Dashboard.

    A remote store is reported from its last probe, never from its URL alone
    — "search + upsert enabled (URL configured)" is what Settings said for
    weeks about a Postgres with no pgvector. Never probes: routes call this
    on the event loop. Boot and every memory search keep the probe fresh.
    """
    c = cfg or get_backends_cfg()
    provider = str((c.get("vector") or {}).get("provider") or "sqlite_vec")
    mode = c.get("mode") or "local"
    url = str((c.get("vector") or {}).get("url") or "").strip()
    remote_state: str | None = None
    # A remote provider is used even when mode was left at "local"
    # (get_vector_backend), so the provider decides, not the mode.
    if provider in _LOCAL_VECTOR:
        status = "full"
        write_ready = True
        search_ready = True
        detail = "Local sqlite-vec: search + write"
    elif provider in _REMOTE_VECTOR and url:
        hit = _REMOTE_VECTOR_STATE.get((provider, url))
        remote_state = hit[1] if hit else "unchecked"
        auto = bool(c.get("vector_auto"))
        write_ready = search_ready = remote_state in _USABLE_REMOTE_STATES
        if write_ready:
            status = "remote_ready"
        elif auto and remote_state == "missing":
            # Nobody asked for pgvector and it is not there: local sqlite-vec
            # serves every search and write, which is what "full" means.
            status = "full"
            write_ready = search_ready = True
        elif remote_state == "missing":
            status = "extension_missing"
        else:
            status = remote_state
        detail = (
            f"{provider}: {_remote_state_detail(provider, remote_state, auto=auto)} "
            f"Mode={mode}; failover={(c.get('failover') or {}).get('on_remote_error', 'local')}"
        )
    elif provider in _REMOTE_VECTOR:
        status = "needs_url"
        write_ready = False
        search_ready = False
        detail = f"{provider}: set connection URL to enable remote search/write"
    else:
        status = "unknown"
        write_ready = False
        search_ready = False
        detail = f"Unknown vector provider {provider!r}"
    return {
        "mode": mode,
        "vector_provider": provider,
        "vector_write_ready": write_ready,
        "vector_search_ready": search_ready,
        "vector_status": status,
        "vector_status_detail": detail,
        # The raw probe state (None for local stores), for callers that
        # need more than the status word.
        "vector_remote_state": remote_state,
        "embedder_provider": (c.get("embedder") or {}).get("provider") or "local",
        "failover": dict(c.get("failover") or {}),
    }


def probe_vector_backend() -> str | None:
    """Probe the configured remote vector store now; None when vectors are local.

    Blocking — call it off the event loop. Boot runs it so a store that
    cannot hold vectors is named in the log at startup, not at the first
    memory search, and Settings shows the real state from the first page.
    """
    remote = _build_remote_backend(get_backends_cfg())
    if remote is None:
        return None
    return remote.probe(force=True)


def get_remote_vector_backend() -> Any | None:
    """The remote vector index writes and deletes go to (``hybrid``/``remote``
    mode, or a pgvector/qdrant provider), up or not -- a delete to a down index
    is queued, not skipped; None when vectors are local only.

    Never opens the local store: a memory's local vector is the writer's own
    guarded write (``memory/vector_write.py``, Memory audit M15), and
    ``LocalSqliteVectorBackend.upsert`` committed the caller's transaction.
    """
    cfg = get_backends_cfg()
    provider = str((cfg.get("vector") or {}).get("provider") or "sqlite_vec").lower()
    mode = str(cfg.get("mode") or "local").lower()
    if mode not in ("hybrid", "remote") and provider not in _REMOTE_VECTOR:
        return None
    return _build_remote_backend(cfg)


def get_vector_backend(conn: Any | None = None) -> Any:
    """Return the active VectorBackend (live ConfigStore read).

    - sqlite-vec + ``mode=local`` → LocalSqliteVectorBackend
    - ``hybrid`` → Hybrid(remote + local) when remote URL set
    - ``remote`` **or** provider ``pgvector``/``qdrant`` → remote if up,
      else failover policy (default: local sqlite-vec)
    """
    cfg = get_backends_cfg()
    provider = str((cfg.get("vector") or {}).get("provider") or "sqlite_vec").lower()
    mode = str(cfg.get("mode") or "local").lower()
    failover = str(
        (cfg.get("failover") or {}).get("on_remote_error") or "local"
    ).lower()

    def _local() -> Any:
        if conn is not None:
            return LocalSqliteVectorBackend(conn)
        import sqlite3

        from kazma_core.memory.schema_v2 import ensure_primary_schema
        from kazma_core.paths import primary_memory_db

        c = sqlite3.connect(primary_memory_db(), check_same_thread=False)
        ensure_primary_schema(c)
        return LocalSqliteVectorBackend(c)

    def _failover() -> Any:
        if failover == "raise":
            raise RuntimeError(
                f"Vector provider {provider!r} unavailable (failover=raise)"
            )
        if failover == "empty":
            return _EmptyVectorBackend()
        try:
            return _local()
        except Exception:
            return _EmptyVectorBackend()

    remote = _build_remote_backend(cfg)

    if mode == "hybrid" and remote is not None:
        try:
            return HybridVectorBackend(remote, _local())
        except Exception:
            return remote if getattr(remote, "available", False) else _failover()

    # pgvector / qdrant even if mode was left at the default "local"
    if provider in _REMOTE_VECTOR:
        if remote is not None and getattr(remote, "available", False):
            return remote
        return _failover()

    if mode == "remote":
        if remote is not None and getattr(remote, "available", False):
            return remote
        return _failover()

    try:
        return _local()
    except Exception:
        logger.debug("[vector_backend] local open failed", exc_info=True)
        return _EmptyVectorBackend()

_SENSITIVE_SUFFIXES = ("api_key", "password", "token", "secret")


def is_sensitive_backend_key(key: str) -> bool:
    k = (key or "").lower()
    return any(s in k for s in _SENSITIVE_SUFFIXES)


def get_backends_cfg() -> dict[str, Any]:
    """Merged backends config: defaults ← ConfigStore ``memory.backends.*``."""
    out: dict[str, Any] = {
        "mode": DEFAULT_BACKENDS_CFG["mode"],
        "vector": dict(DEFAULT_BACKENDS_CFG["vector"]),
        "embedder": dict(DEFAULT_BACKENDS_CFG["embedder"]),
        "graph": dict(DEFAULT_BACKENDS_CFG["graph"]),
        "state": dict(DEFAULT_BACKENDS_CFG["state"]),
        "failover": dict(DEFAULT_BACKENDS_CFG["failover"]),
    }
    try:
        from kazma_core.config_store import get_config_store

        store = get_config_store()
        mode = store.get("memory.backends.mode")
        if mode is not None:
            out["mode"] = str(mode).strip().lower() or "local"
        for section in ("vector", "embedder", "graph", "state", "failover"):
            for k, default in DEFAULT_BACKENDS_CFG[section].items():
                val = store.get(f"memory.backends.{section}.{k}")
                if val is not None:
                    out[section][k] = val
                else:
                    out[section][k] = default
        # Align with embedding.* keys when backends embedder not set
        if not store.get("memory.backends.embedder.provider"):
            emb_p = store.get("embedding.provider")
            emb_m = store.get("embedding.model")
            emb_u = store.get("embedding.base_url")
            emb_k = store.get("embedding.api_key")
            emb_d = store.get("embedding.dim")
            if emb_p is not None:
                out["embedder"]["provider"] = emb_p
            if emb_m is not None:
                out["embedder"]["model"] = emb_m
            if emb_u is not None:
                out["embedder"]["base_url"] = emb_u
            if emb_k is not None:
                out["embedder"]["api_key"] = emb_k
            if emb_d is not None:
                out["embedder"]["dim"] = emb_d
    except Exception:
        logger.debug("[backends] ConfigStore read failed", exc_info=True)
    # Normalize mode
    if out["mode"] not in ("local", "hybrid", "remote"):
        out["mode"] = "local"
    _apply_state_env_overrides(out)
    _apply_pgvector_scale_defaults(out)
    # Install / env defaults for Neo4j (fail-open: still sqlite if unset)
    _apply_neo4j_env_defaults(out)
    return out


def _postgres_memory_dsn(out: dict[str, Any]) -> str:
    """DSN for pgvector / state — Settings URL, else process Postgres URL."""
    import os

    st = out.get("state") if isinstance(out.get("state"), dict) else {}
    url = str((st or {}).get("url") or "").strip()
    if url:
        return url
    return (
        os.environ.get("KAZMA_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or ""
    ).strip()


def _apply_pgvector_scale_defaults(out: dict[str, Any]) -> None:
    """When Postgres is already on, pgvector is the dense engine.

    Kill-switch ``KAZMA_PGVECTOR=0``. Explicit Qdrant is never overridden.
    ``state.role=primary`` → remote-first; otherwise hybrid dual-write.
    """
    import os

    raw = (os.environ.get("KAZMA_PGVECTOR") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return
    vec = out.get("vector")
    if not isinstance(vec, dict):
        return
    provider = str(vec.get("provider") or "sqlite_vec").strip().lower()
    if provider == "qdrant":
        return
    dsn = str(vec.get("url") or "").strip() or _postgres_memory_dsn(out)
    if not dsn:
        return
    if provider not in _LOCAL_VECTOR and provider not in ("", "pgvector"):
        return
    if provider != "pgvector":
        # Kazma chose it, not the operator: a Postgres without the extension
        # then means "stay local", not "misconfigured". Top level, so the
        # Settings form never saves it back as a choice.
        out["vector_auto"] = True
    vec["provider"] = "pgvector"
    if not str(vec.get("url") or "").strip():
        vec["url"] = dsn
    mode = str(out.get("mode") or "local").strip().lower()
    role = str((out.get("state") or {}).get("role") or "mirror").strip().lower()
    if mode == "local":
        out["mode"] = "remote" if role == "primary" else "hybrid"


def _apply_state_env_overrides(out: dict[str, Any]) -> None:
    """Live env overrides for Postgres-primary recall + conflict policy."""
    import os

    st = out.get("state")
    if not isinstance(st, dict):
        return
    role = (os.environ.get("KAZMA_MEMORY_STATE_ROLE") or "").strip().lower()
    if role in ("primary", "mirror"):
        st["role"] = role
    region = (os.environ.get("KAZMA_MEMORY_STATE_REGION") or "").strip()
    if region:
        st["region"] = region
    policy = (os.environ.get("KAZMA_MEMORY_CONFLICT_POLICY") or "").strip().lower()
    if policy in ("last_write_wins", "origin_wins", "fail_closed"):
        st["conflict_policy"] = policy
    raw_role = str(st.get("role") or "mirror").strip().lower()
    st["role"] = raw_role if raw_role in ("primary", "mirror") else "mirror"
    raw_pol = str(st.get("conflict_policy") or "last_write_wins").strip().lower()
    if raw_pol not in ("last_write_wins", "origin_wins", "fail_closed"):
        st["conflict_policy"] = "last_write_wins"


def _apply_neo4j_env_defaults(out: dict[str, Any]) -> None:
    """Prefer Neo4j when install env opts in — never require a live server.

    Triggers (any):
      - ``KAZMA_GRAPH_PROVIDER=neo4j``
      - ``KAZMA_NEO4J_URL`` / ``NEO4J_URI`` set
      - ``KAZMA_NEO4J_DEFAULT=1`` (docker-compose.neo4j profile)

    If ConfigStore already has an explicit non-sqlite graph.provider, leave it.
    Password/url from env only fill empty fields.
    """
    import os

    g = out.get("graph")
    if not isinstance(g, dict):
        return
    prov = str(g.get("provider") or "sqlite").strip().lower()
    # Respect explicit user choice of non-sqlite / non-empty remote already saved
    stored_explicit = prov not in ("sqlite", "local", "")
    env_prov = (os.environ.get("KAZMA_GRAPH_PROVIDER") or "").strip().lower()
    env_url = (
        os.environ.get("KAZMA_NEO4J_URL")
        or os.environ.get("NEO4J_URI")
        or os.environ.get("NEO4J_URL")
        or ""
    ).strip()
    want_default = (os.environ.get("KAZMA_NEO4J_DEFAULT") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    if not stored_explicit and (env_prov == "neo4j" or env_url or want_default):
        g["provider"] = "neo4j"
        if env_url:
            g["url"] = env_url
        elif not str(g.get("url") or "").strip():
            g["url"] = "bolt://localhost:7687"
        user = (
            os.environ.get("KAZMA_NEO4J_USER")
            or os.environ.get("NEO4J_USER")
            or ""
        ).strip()
        if user:
            g["user"] = user
        elif not str(g.get("user") or "").strip():
            g["user"] = "neo4j"
        pw = (
            os.environ.get("KAZMA_NEO4J_PASSWORD")
            or os.environ.get("NEO4J_PASSWORD")
            or ""
        ).strip()
        if pw and not str(g.get("password") or "").strip():
            g["password"] = pw
        out["graph"] = g
    elif prov == "neo4j":
        # Fill missing URL from env when provider already neo4j
        if not str(g.get("url") or "").strip() and env_url:
            g["url"] = env_url
        pw = (
            os.environ.get("KAZMA_NEO4J_PASSWORD")
            or os.environ.get("NEO4J_PASSWORD")
            or ""
        ).strip()
        if pw and (not str(g.get("password") or "").strip()
                   or (want_default and _same_local_server(str(g.get("url") or ""), env_url))):
            # The container `kazma setup install` made (KAZMA_NEO4J_DEFAULT,
            # at the address in KAZMA_NEO4J_URL) answers to the password setup
            # wrote for it: a different one stored in the settings -- an older
            # container's, or another machine's carried in by a migration
            # bundle -- is refused there (live 2026-11-20: "the sign-in was
            # refused", 17 changes waiting).
            g["password"] = pw
            user = (os.environ.get("KAZMA_NEO4J_USER") or os.environ.get("NEO4J_USER") or "").strip()
            if user and want_default:
                g["user"] = user
        out["graph"] = g


_LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def _same_local_server(stored: str, env_url: str) -> bool:
    """True when *stored* and *env_url* name the same Neo4j on this machine:
    both loopback (``localhost``, ``127.0.0.1``, ``::1`` are one machine)
    and the same port. A server elsewhere is never assumed to be setup's."""
    from urllib.parse import urlsplit

    if not stored or not env_url:
        return False
    try:
        a, b = urlsplit(stored), urlsplit(env_url)
        same_port = (a.port or 7687) == (b.port or 7687)
    except ValueError:
        return False
    return (same_port and (a.hostname or "").lower() in _LOOPBACK_NAMES
            and (b.hostname or "").lower() in _LOOPBACK_NAMES)


def mask_backends_cfg(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return config with secrets masked for API responses.

    By key (``api_key``/``password``/``token``/``secret``) and by value: a
    password inside a URL becomes ``****`` and the rest stays readable.
    ``state.url`` holds the Postgres DSN, and ``vector.url`` borrows it when
    pgvector is picked automatically; both went to the browser whole
    (2026-09-25).
    """
    import copy

    from kazma_core.security.url_credentials import mask_url_credentials

    c = copy.deepcopy(cfg if cfg is not None else get_backends_cfg())
    for section in ("vector", "embedder", "graph", "state"):
        sec = c.get(section) or {}
        for k, v in list(sec.items()):
            if is_sensitive_backend_key(k) and v:
                sec[k] = "***"
            else:
                sec[k] = mask_url_credentials(v)
        c[section] = sec
    return c


def save_backends_cfg(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist backends profile via batch_set. Never writes ``***`` as a secret.

    Only what the operator changed is saved. The form posts back every field
    GET showed, and GET shows what Kazma filled in itself: pgvector picked
    from the Postgres DSN, the DSN it borrowed, the mode that goes with it,
    env defaults. Saving those turned an automatic choice into an explicit
    one — ``KAZMA_PGVECTOR=0`` no longer undid it — and would have copied the
    DSN into the settings table. A field equal to what GET showed, when the
    store does not hold that value, is left alone.
    """
    from kazma_core.config_store import get_config_store, is_masked_secret_placeholder
    from kazma_core.security.url_credentials import mask_url_credentials

    store = get_config_store()
    shown = mask_backends_cfg(get_backends_cfg())

    def _filled_in(key: str, value: Any, shown_value: Any) -> bool:
        return value == shown_value and mask_url_credentials(store.get(key)) != shown_value

    pairs: list[tuple[str, Any]] = []
    mode = str(payload.get("mode") or "local").strip().lower()
    if mode not in ("local", "hybrid", "remote"):
        mode = "local"
    if not _filled_in("memory.backends.mode", mode, shown.get("mode")):
        pairs.append(("memory.backends.mode", mode))

    for section in ("vector", "embedder", "graph", "state", "failover"):
        sec = payload.get(section) or {}
        if not isinstance(sec, dict):
            continue
        for k, v in sec.items():
            key = f"memory.backends.{section}.{k}"
            if is_masked_secret_placeholder(v):
                continue  # shown masked, posted back: keep what is stored
            if is_sensitive_backend_key(str(k)):
                if v is None or str(v).strip() == "":
                    continue  # keep existing secret
            elif _filled_in(key, v, (shown.get(section) or {}).get(k)):
                continue
            pairs.append((key, v))

    # Mirror embedder into embedding.* so get_embedder() sees the change
    emb = payload.get("embedder") or {}
    if isinstance(emb, dict):
        if emb.get("provider") is not None:
            pairs.append(("embedding.provider", emb["provider"]))
        if emb.get("model") is not None:
            pairs.append(("embedding.model", emb["model"]))
        if emb.get("base_url") is not None:
            pairs.append(("embedding.base_url", emb.get("base_url") or ""))
        if emb.get("dim") is not None:
            pairs.append(("embedding.dim", emb["dim"]))
        key = emb.get("api_key")
        if key is not None and str(key).strip() not in ("", "***"):
            pairs.append(("embedding.api_key", key))

    items = [(k, v, "memory") for k, v in pairs]
    if hasattr(store, "batch_set"):
        store.batch_set(items)
    else:
        for k, v, cat in items:
            store.set(k, v, category=cat)

    # Invalidate embedder singleton so next call rebuilds
    try:
        from kazma_core.memory.embedder import reset_embedder

        reset_embedder()
    except Exception:
        logger.debug("[backends] reset_embedder failed", exc_info=True)
    try:
        from kazma_core.memory.graph_backend import reset_graph_backend_cache

        reset_graph_backend_cache()
    except Exception:
        logger.debug("[backends] reset_graph_backend_cache failed", exc_info=True)

    return mask_backends_cfg()


def reset_backends_to_local() -> dict[str, Any]:
    """Wipe remote backend keys → local defaults."""
    return save_backends_cfg(
        {
            "mode": "local",
            "vector": dict(DEFAULT_BACKENDS_CFG["vector"]),
            "embedder": dict(DEFAULT_BACKENDS_CFG["embedder"]),
            "graph": dict(DEFAULT_BACKENDS_CFG["graph"]),
            "state": dict(DEFAULT_BACKENDS_CFG["state"]),
            "failover": dict(DEFAULT_BACKENDS_CFG["failover"]),
        }
    )


def test_embedder_backend(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Probe embedder: encode a short string, return latency + dim."""
    t0 = time.perf_counter()
    try:
        from kazma_core.memory.embedder import get_embedder

        emb = get_embedder()
        if emb is None:
            return {"ok": False, "error": "embedder unavailable", "latency_ms": 0}
        vec = emb.encode("kazma memory backend probe")
        ms = (time.perf_counter() - t0) * 1000
        dim = len(vec) if vec else getattr(emb, "dim", 0)
        return {
            "ok": bool(vec),
            "latency_ms": round(ms, 1),
            "dim": dim,
            "provider": (cfg or get_backends_cfg()).get("embedder", {}).get("provider"),
        }
    except Exception as exc:
        # A remote embedder's error names its endpoint and quotes its answer:
        # logged under the reference, never sent (Settings shows "error").
        from kazma_core.errors import described_error

        ms = (time.perf_counter() - t0) * 1000
        return {
            "ok": False,
            "error": described_error("the embedder did not encode a test text", exc,
                                     level=logging.WARNING),
            "latency_ms": round(ms, 1),
        }


def _test_local_vector_store(provider: str, t0: float) -> dict[str, Any]:
    """Open the primary memory DB and report what VectorEngine can use."""
    import sqlite3

    from kazma_core.memory.schema_v2 import ensure_primary_schema
    from kazma_core.memory.vector_engine import VectorEngine
    from kazma_core.paths import primary_memory_db

    conn = sqlite3.connect(primary_memory_db(), check_same_thread=False)
    try:
        ensure_primary_schema(conn)
        ve = VectorEngine(conn)
        ms = (time.perf_counter() - t0) * 1000
        return {
            "ok": True,
            "provider": provider,
            "available": ve.available,
            "sqlite_vec": ve.has_sqlite_vec,
            "numpy": ve.has_numpy,
            "latency_ms": round(ms, 1),
        }
    finally:
        conn.close()


def test_vector_backend(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Test the vector store that serves memory now.

    For a remote store that is its own fresh probe. The exception is a
    pgvector KAZMA picked from the DSN on a Postgres without the extension:
    local sqlite-vec serves every search and write there (the banner says
    "full (local)"), so the button tests that store and adds the pgvector
    note. It used to report "Vector failed" for the fallback working as
    designed (2026-09-25). A pgvector the operator chose stays a failure.
    """
    t0 = time.perf_counter()
    c = cfg or get_backends_cfg()
    provider = (c.get("vector") or {}).get("provider") or "sqlite_vec"
    try:
        if provider in _LOCAL_VECTOR:
            return _test_local_vector_store(provider, t0)
        # Remote providers: the backend's own probe, run fresh. This used to
        # GET "<url>/collections" for every provider, which cannot reach a
        # postgresql:// DSN, and passed Qdrant on a refused key (401 < 500).
        remote = _build_remote_backend(c)
        if remote is None:
            return {
                "ok": False,
                "error": (
                    f"{provider} requires a connection URL"
                    if provider in _REMOTE_VECTOR
                    else f"Unknown vector provider {provider!r}"
                ),
                "latency_ms": 0,
            }
        state = remote.probe(force=True)
        auto = bool(c.get("vector_auto"))
        if provider == "pgvector" and auto and state == "missing":
            # The store in use is local; test it, and say why pgvector is not.
            local = _test_local_vector_store("sqlite_vec", t0)
            local.update(
                {
                    "state": state,
                    "remote_provider": provider,
                    "note": f"{provider} {_remote_state_detail(provider, state, auto=True)}",
                    "capability": vector_capability(c),
                }
            )
            return local
        ms = (time.perf_counter() - t0) * 1000
        result: dict[str, Any] = {
            "ok": state in _USABLE_REMOTE_STATES,
            "provider": provider,
            "state": state,
            "latency_ms": round(ms, 1),
            # The probe just refreshed what the Settings banner reads.
            "capability": vector_capability(c),
        }
        if not result["ok"]:
            result["error"] = _remote_state_detail(provider, state, auto=auto)
        return result
    except Exception as exc:
        # SQLite's or a driver's text names files, hosts and statements.
        from kazma_core.errors import described_error

        ms = (time.perf_counter() - t0) * 1000
        failover = (c.get("failover") or {}).get("on_remote_error", "local")
        return {
            "ok": False,
            "error": described_error("the vector store did not answer the test", exc,
                                     level=logging.WARNING),
            "latency_ms": round(ms, 1),
            "failover": failover,
        }
