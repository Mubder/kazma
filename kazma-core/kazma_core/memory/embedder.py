"""Pluggable embedding backend for Kazma's memory / RAG layer.

This module abstracts the embedding model so the system can use either:

  * **local** — ``sentence-transformers`` in-process (default, free, 1024-dim)
  * **openai-compatible** — any OpenAI-compatible ``/embeddings`` endpoint
    (NVIDIA NIM / NeMo Retriever, OpenAI, self-hosted TEI, etc.)

The contract is a single ``Embedder`` protocol with ``encode(text) -> list[float]``.
All call sites that previously did ``model.encode(text, convert_to_numpy=False)``
now go through ``get_embedder().encode(text)`` — a mechanical swap that keeps
the return type identical (``list[float]``).

ChromaDB collections (the Knowledge Library) are given vectors from here
directly and have no embedding function of their own
(``memory/vector_store_global.py``).

Config precedence (highest wins):

1. Env vars (``KAZMA_EMBED_PROVIDER`` / ``KAZMA_EMBED_MODEL`` / ``KAZMA_EMBED_DIM`` /
   ``KAZMA_EMBED_BASE_URL``; ``KAZMA_VECTOR_MODEL`` is accepted as a legacy alias
   for the model name)
2. ConfigStore override keys ``embedding.*`` (written by the Web UI Embedder
   settings page — live, no restart needed to *save*; the embedder singleton
   is per-process so a server restart is required to *apply*)
3. ``kazma.yaml`` under ``memory.embedding``
4. Built-in defaults: local + ``BAAI/bge-m3`` + 1024-dim (multilingual).

The default model was upgraded from the 384-dim ``all-MiniLM-L6-v2`` to the
1024-dim multilingual ``BAAI/bge-m3``. Existing stores keep their rows; run
the Embedder rebuild action (Web UI) or ``scripts/reembed.py`` after switching
so every row lives in the same vector space.
"""

from __future__ import annotations

import logging
import os
import struct
import threading
import time
from array import array
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "DEFAULT_DIM",
    "DEFAULT_MODEL",
    "DEFAULT_PROVIDER",
    "Embedder",
    "LocalSentenceTransformerEmbedder",
    "OpenAICompatibleEmbedder",
    "encode_text_to_blob",
    "HOSTED_PRESETS",
    "apply_hosted_fleet_defaults",
    "get_embedder",
    "get_embedding_config",
    "get_embedding_dim",
    "get_embedding_model_name",
    "get_embedder_status",
    "pending_model_switch",
    "scaled_cosine_distance",
    "scaled_similarity",
    "scaled_unit_l2",
    "reset_embedder",
    "resolve_unix_timestamp",
    "serialize_f32_embedding",
]

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "BAAI/bge-m3"
DEFAULT_DIM = 1024
DEFAULT_PROVIDER = "local"

#: The commit of ``DEFAULT_MODEL`` every load, download and cache check names
#: (2026-11, supply chain). Without a revision the Hugging Face libraries
#: follow the repository's ``main``, so whoever can push there changes the
#: weights every install loads next. This is the ``refs/main`` every install's
#: cache has held since the model shipped: pinning it downloads nothing again.
#: The weights at this commit are ``pytorch_model.bin``; the repository has no
#: ``model.safetensors`` there (its safetensors copy is a separate pull-request
#: commit), so the library's own choice of file is left as it is.
DEFAULT_MODEL_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"

#: The Light profile's model (2026-12, the owner: setup offers "a smaller one
#: in case their PC can't handle this one"): 97M parameters and 384
#: dimensions against bge-m3's 568M and 1024, Apache-2.0, Arabic among its
#: 52 languages of full support. Measured against bge-m3 on Kazma's memory
#: benchmarks in English and Arabic, with what it loses:
#: ``docs/plans/EMBEDDER_LIGHT_2026-12.md``. Never a default: an install uses
#: it only when its operator chooses Light (``embedding_profiles``).
LIGHT_MODEL = "ibm-granite/granite-embedding-97m-multilingual-r2"
LIGHT_DIM = 384
#: The commit measured (2026-12-01); every load, download and cache check of
#: the Light model names it, as for ``DEFAULT_MODEL`` (§21c).
LIGHT_MODEL_REVISION = "835ad14087e140460703cf0fae09f97d469d65c2"

#: The models Kazma ships, with their pinned commits. A model the owner
#: configured that is not here loads unpinned, unless they give a revision
#: (``KAZMA_EMBED_REVISION`` / ``memory.embedding.revision``).
_PINNED_REVISIONS: dict[str, str] = {
    DEFAULT_MODEL: DEFAULT_MODEL_REVISION,
    LIGHT_MODEL: LIGHT_MODEL_REVISION,
}

#: How much narrower a shipped model's similarity scale is than bge-m3's:
#: the a of the map c -> a*c + (1 - a) that puts the cosine its unrelated
#: memories reach where bge-m3's is (0.515), from its own vectors before any
#: question is scored (``scripts/embedder_compare.py``'s calibration: the
#: Light model's unrelated memories reach 0.8133, so a = 0.485 / 0.1867).
#: Values outside recall that were set on bge-m3's scale are read on the
#: running model's through it (:func:`scaled_cosine_distance`,
#: :func:`scaled_similarity`, :func:`scaled_unit_l2`): topic drift, the entity
#: merge and the roll-ups' bar floor, measured both ways with the Light model
#: (``docs/plans/EMBEDDER_LIGHT_2026-12.md`` section 7). 1 for bge-m3 and any
#: model not measured: its values are bge-m3's as they always were.
_SIMILARITY_SCALES: dict[str, float] = {LIGHT_MODEL: 2.5977}

#: Topic drift's own scale: the distance between two messages of a
#: conversation sits elsewhere on a model's scale than unrelated memories do,
#: and one number over-corrected it (the 7c0449138 review, Low 1: Light's
#: messages lie at a median 0.29 where bge-m3's lie at 0.64, so at 0.55 / 2.60
#: it flagged 97-100 % of the benchmark's message pairs against bge-m3's
#: 86-94 %). Measured where the value acts: 0.2496 is the distance at which
#: the Light model flags as many of those 450 pairs as bge-m3 does at 0.55
#: (89.8 %; each set then 88-91 %), and 0.55 / 0.2496 = 2.2033
#: (``scripts/embedder_compare.py thresholds``, ``drift.all.drift_scale``).
#: A model not here reads drift on its similarity scale.
_DISTANCE_SCALES: dict[str, float] = {LIGHT_MODEL: 2.2033}


def _model_named(model: str | None) -> str:
    return str(model if model is not None else get_embedding_model_name()).strip()


def _similarity_scale(model: str | None = None) -> float:
    """The scale of *model* (default: the running one) against bge-m3's."""
    return float(_SIMILARITY_SCALES.get(_model_named(model), 1.0))


def scaled_cosine_distance(distance: float, model: str | None = None) -> float:
    """A cosine distance (1 - c) between two messages, set on bge-m3's scale
    (topic drift), on *model*'s: divided by the model's measured drift scale,
    or by its similarity scale when drift was not measured for it."""
    name = _model_named(model)
    return float(distance) / float(_DISTANCE_SCALES.get(name) or _similarity_scale(name))


def scaled_similarity(similarity: float, model: str | None = None) -> float:
    """A cosine similarity set on bge-m3's scale, on *model*'s."""
    return 1.0 - (1.0 - float(similarity)) / _similarity_scale(model)


def scaled_unit_l2(distance: float, model: str | None = None) -> float:
    """An L2 distance of unit vectors set on bge-m3's scale, on *model*'s
    (its square is twice the cosine distance: divided by sqrt(a))."""
    return float(distance) / _similarity_scale(model) ** 0.5


#: The number type a shipped model is loaded in, where the library would
#: choose another. The Light model's weights are stored in bfloat16, and
#: sentence-transformers loads a model in the type its config names: on a
#: CPU without bfloat16 arithmetic every number is emulated (2026-11:
#: Qwen3-4B took 5.1 s a question in bfloat16 against 1.4 s in float32), and
#: its vectors are not the float32 ones Kazma measured. bge-m3's weights are
#: float32 already: its load is left as it always was.
_LOAD_DTYPES: dict[str, str] = {LIGHT_MODEL: "float32"}


def _load_kwargs(model_name: str) -> dict[str, Any]:
    """The keyword arguments a shipped model is loaded with besides its
    revision: its number type (:data:`_LOAD_DTYPES`, by name: transformers
    reads ``"float32"`` as ``torch.float32``, and naming it here imports no
    torch); {} for any other model, whose load stays the library's."""
    dtype = _LOAD_DTYPES.get(str(model_name or "").strip())
    return {"model_kwargs": {"dtype": dtype}} if dtype else {}


def _model_revision(model_name: str, configured: str | None = None) -> str | None:
    """The revision of *model_name* to load: the one the owner configured,
    else Kazma's pin of a model it ships, else None (the library's default
    branch). Every ``SentenceTransformer`` and ``snapshot_download`` call
    passes it (gate: ``tests/test_embedding_model_pinned.py``)."""
    given = str(configured or "").strip()
    if given:
        return given
    return _PINNED_REVISIONS.get(str(model_name or "").strip())

# Hosted embed-only fleet presets (MEMORY_REMAINING #78). Opt-in via
# KAZMA_EMBED_FLEET=1 or provider=openai|voyage — never surprise-switch a
# laptop's 1024-d sqlite-vec store.
HOSTED_PRESETS: dict[str, dict[str, Any]] = {
    "openai": {
        "provider": "openai-compatible",
        "model": "text-embedding-3-small",
        "dim": 1536,
        "base_url": "https://api.openai.com/v1",
        "key_envs": ("OPENAI_API_KEY", "KAZMA_EMBED_API_KEY"),
    },
    "voyage": {
        "provider": "openai-compatible",
        "model": "voyage-3",
        "dim": 1024,
        "base_url": "https://api.voyageai.com/v1",
        "key_envs": ("VOYAGE_API_KEY", "KAZMA_EMBED_API_KEY"),
    },
}


def apply_hosted_fleet_defaults(
    cfg: dict[str, Any],
    *,
    environ: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Fill hosted embedder fields when the operator opts into a fleet.

    ``KAZMA_EMBED_FLEET=1`` + an API key switches local/auto → OpenAI or
    Voyage. Named ``provider=openai|voyage`` fills URL/model/dim when empty.
    """
    env = environ if environ is not None else os.environ
    out = dict(cfg)
    provider = str(out.get("provider") or DEFAULT_PROVIDER).strip().lower()

    if provider in HOSTED_PRESETS:
        preset = HOSTED_PRESETS[provider]
        out["provider"] = "openai-compatible"
        if not str(out.get("base_url") or "").strip():
            out["base_url"] = str(preset["base_url"])
        if not str(out.get("model") or "").strip() or out.get("model") == DEFAULT_MODEL:
            out["model"] = str(preset["model"])
            out["dim"] = int(preset["dim"])
        if not str(out.get("api_key") or "").strip():
            for key_env in preset["key_envs"]:
                val = str(env.get(key_env, "") or "").strip()
                if val:
                    out["api_key"] = val
                    break
        return out

    fleet = str(env.get("KAZMA_EMBED_FLEET", "")).strip().lower() in (
        "1",
        "true",
        "on",
        "yes",
    )
    if not fleet or provider not in ("local", "auto", ""):
        if provider == "auto":
            out["provider"] = DEFAULT_PROVIDER
        return out

    for name in ("openai", "voyage"):
        preset = HOSTED_PRESETS[name]
        key = ""
        for key_env in preset["key_envs"]:
            key = str(env.get(key_env, "") or "").strip()
            if key:
                break
        if not key:
            continue
        out["provider"] = "openai-compatible"
        out["model"] = str(preset["model"])
        out["dim"] = int(preset["dim"])
        out["base_url"] = str(preset["base_url"])
        out["api_key"] = key
        logger.info(
            "[Embedder] fleet default → %s (%s dim=%s)",
            name,
            preset["model"],
            preset["dim"],
        )
        return out
    if provider == "auto":
        out["provider"] = DEFAULT_PROVIDER
    return out


# ══════════════════════════════════════════════════════════════════════════
# Embedder protocol
# ══════════════════════════════════════════════════════════════════════════


@runtime_checkable
class Embedder(Protocol):
    """The embedding contract every backend must satisfy.

    ``encode`` returns ``list[float]`` (never raw numpy/torch tensors).
    ``dim`` is the vector dimensionality (used for sqlite-vec table DDL).
    """

    dim: int

    def encode(self, text: str) -> list[float]: ...

    def encode_batch(self, texts: list[str]) -> list[list[float]]: ...


# ══════════════════════════════════════════════════════════════════════════
# Providers
# ══════════════════════════════════════════════════════════════════════════


#: Texts up to this long are remembered by the local embedder, at most this
#: many (a 1,024-dimension float32 vector is 4 KB: 16 MB at most).
_SHORT_TEXT_CHARS = 256
_SHORT_TEXT_CACHE = 4096


class _EmbedderBreaker:
    """A circuit breaker for one embedder (Memory audit M16).

    After a failed call the breaker opens: callers get ``[]`` at once, with
    no model call and no log line, until the period ends (30 s, doubling to
    ten minutes while the failures continue). One call then tries again. A
    broken local install retried a multi-GB model load on every call and
    logged it four times a recall; a hanging remote endpoint cost each caller
    two 60-second attempts.
    """

    def __init__(self, *, base_s: float = 30.0, cap_s: float = 600.0) -> None:
        self._lock = threading.Lock()
        self._base_s = base_s
        self._cap_s = cap_s
        self.failures = 0
        self.open_until = 0.0
        self.last_error = ""
        self.last_failure_at: float | None = None

    def allow(self) -> bool:
        """Whether a call may be made now."""
        with self._lock:
            return time.monotonic() >= self.open_until

    def success(self) -> None:
        with self._lock:
            self.failures = 0
            self.open_until = 0.0

    def failure(self, error: str) -> float:
        """Record a failure; returns the seconds the breaker stays open."""
        with self._lock:
            self.failures += 1
            period = min(self._cap_s, self._base_s * 2 ** (self.failures - 1))
            self.open_until = time.monotonic() + period
            self.last_error = str(error)[:300]
            self.last_failure_at = time.time()
            return period

    def state(self) -> dict[str, Any]:
        with self._lock:
            left = max(0.0, self.open_until - time.monotonic())
            return {
                "state": "open" if left > 0 else "closed",
                "failures": self.failures,
                "retry_in_s": round(left, 1),
                "last_error": self.last_error or None,
                "last_failure_at": self.last_failure_at,
            }


class LocalSentenceTransformerEmbedder:
    """Local in-process embedder backed by ``sentence-transformers``.

    Wraps the same ``SentenceTransformer(model_name)`` the codebase already
    used, preserving the lazy-singleton behavior. Returns ``list[float]``.

    ``allow_download`` (default True) controls whether constructing the
    model may pull it from HuggingFace when it is not in the local cache.
    FALLBACK embedders (unknown provider / broken remote config) get
    ``allow_download=False`` — a misconfiguration must not stall the
    process on a live ~2GB model download (deep-audit 2026-08-19; force
    with ``KAZMA_EMBED_ALLOW_DOWNLOAD=1``).
    """

    #: Encodings worth running at once: the model runs on the CPU, and more
    #: in parallel only share it (recall's embedding slots, FA-276).
    concurrency = 2

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        dim: int = DEFAULT_DIM,
        *,
        allow_download: bool = True,
        revision: str | None = None,
    ) -> None:
        self._model_name = model_name
        #: Kazma's pin of a model it ships unless *revision* names another.
        self._revision = _model_revision(model_name, revision)
        self._dim = dim
        self._model: Any = None
        self._model_lock = threading.Lock()
        self._allow_download = allow_download
        # Short texts are embedded again and again: every entity name of the
        # tenant on each extraction that finds a fact (93 names, seconds of
        # CPU per turn on the live install, 2026-09-27), repeated questions.
        # A vector of a text never changes under one model; kept as float32.
        self._short: OrderedDict[str, array] = OrderedDict()
        self._short_lock = threading.Lock()
        self.breaker = _EmbedderBreaker()

    def _ensure_model(self, *, local_only: bool = False) -> Any:
        """The model, loaded on first use. *local_only*: from this
        computer's cache only, and a failed load is not the breaker's
        (:meth:`load_from_disk`)."""
        if self._model is not None:
            return self._model
        # Double-checked lock: concurrent first .encode() calls (e.g. a
        # fan-out dispatching workers simultaneously) would each construct
        # SentenceTransformer and double-load the ~2.3GB model without this.
        with self._model_lock:
            if self._model is not None:
                return self._model
            if not local_only and not self._allow_download and not _model_in_hf_cache(self._model_name,
                                                                                         self._revision):
                period = self.breaker.failure("model not in the local cache, downloads disabled")
                logger.warning(
                    "[Embedder:local] %s is not in the local HF cache and "
                    "downloads are disabled for fallback embedders (set "
                    "KAZMA_EMBED_ALLOW_DOWNLOAD=1 to permit) — degrading to "
                    "no local embeddings; next try in %.0f s",
                    self._model_name, period,
                )
                return None
            local = {"local_files_only": True} if local_only else {}
            try:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self._model_name, revision=self._revision, **local,
                                                  **_load_kwargs(self._model_name))
                logger.info("[Embedder:local] Loaded %s (revision %s)%s", self._model_name,
                            self._revision or "unpinned", " from this computer" if local_only else "")
            except Exception as exc:
                if local_only:
                    logger.warning("[Embedder:local] %s could not be loaded from this computer (%s)",
                                   self._model_name, type(exc).__name__)
                elif isinstance(exc, ImportError):
                    period = self.breaker.failure("sentence-transformers not installed")
                    logger.warning("[Embedder:local] sentence-transformers not installed; next try in %.0f s",
                                   period)
                else:
                    period = self.breaker.failure(f"load failed: {exc}")
                    logger.warning("[Embedder:local] load failed: %s; next try in %.0f s", exc, period)
            return self._model

    def load_from_disk(self) -> bool:
        """Load the model from this computer's model cache only -- never a
        download -- under the model lock every load takes, and say whether
        it is in memory now. For a reader that may not reach the network
        (the Kazma Guide's Help): a cache that went away between its check
        and this load is a refusal here, never a fetch (the Guide re-review,
        R2). A failed load leaves the breaker alone, so memory's own next
        encode loads as it always did (``allow_download``). Blocking."""
        return self._ensure_model(local_only=True) is not None

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def model_name(self) -> str:
        """The model this embedder loads (its vectors are this model's)."""
        return self._model_name

    @property
    def revision(self) -> str | None:
        """The revision it loads (Kazma's pin of a model it ships, unless
        another was configured)."""
        return self._revision

    @property
    def loaded(self) -> bool:
        """Whether its model is in memory (else its first encode loads it)."""
        return self._model is not None

    def encode(self, text: str) -> list[float]:
        short = len(text) <= _SHORT_TEXT_CHARS
        if short:
            with self._short_lock:
                hit = self._short.get(text)
                if hit is not None:
                    self._short.move_to_end(text)
                    return hit.tolist()
        if not self.breaker.allow():
            return []  # failed recently: no model call, no log (_EmbedderBreaker)
        model = self._ensure_model()
        if model is None:
            return []
        try:
            emb = model.encode(text, convert_to_numpy=False)
        except (RuntimeError, ValueError, OSError, MemoryError) as exc:
            # Its type only: a library's message may quote the text it was
            # given -- a memory, a Help question (the Guide review, H4) --
            # and the breaker's last error is shown and logged again.
            period = self.breaker.failure(f"encode failed: {type(exc).__name__}")
            logger.warning("[Embedder:local] encode failed: %s; next try in %.0f s", type(exc).__name__, period)
            return []
        self.breaker.success()
        if isinstance(emb, list):
            vec = emb
        elif hasattr(emb, "tolist"):
            vec = emb.tolist()
        else:
            vec = list(emb)
        if short and vec:
            with self._short_lock:
                self._short[text] = array("f", vec)
                while len(self._short) > _SHORT_TEXT_CACHE:
                    self._short.popitem(last=False)
        return vec

    def encode_batch(self, texts: list[str]) -> list[list[float]]:
        model = self._ensure_model()
        if model is None:
            return [[] for _ in texts]
        embs = model.encode(texts, convert_to_numpy=False)
        result: list[list[float]] = []
        for emb in embs:
            if isinstance(emb, list):
                result.append(emb)
            elif hasattr(emb, "tolist"):
                result.append(emb.tolist())
            else:
                result.append(list(emb))
        return result


class OpenAICompatibleEmbedder:
    """Remote embedder for any OpenAI-compatible ``/embeddings`` endpoint.

    Covers NVIDIA NIM (NeMo Retriever, e.g. nvidia/llama-3.2-nv-embedqa-1b-v1), OpenAI, self-hosted
    Text Embeddings Inference (TEI), etc. Uses a synchronous ``httpx.Client``
    because the swarm callers are sync; the supervisor's retrieval path goes
    through ``AsyncMemoryAdapter`` which already offloads to a thread executor.

    Includes a small in-memory cache so identical queries aren't re-embedded.
    """

    #: A remote endpoint serves several requests at once (recall's slots).
    concurrency = 8

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        dim: int,
        *,
        timeout: float = 60.0,
        cache_size: int = 512,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._dim = dim
        self._timeout = timeout
        self._client: Any = None
        self.breaker = _EmbedderBreaker()
        # Simple LRU-ish cache (dict + size cap; good enough for query dedup).
        self._cache: dict[str, list[float]] = {}
        self._cache_size = cache_size
        # Guards _cache — encode() is called from the consolidator's per-turn
        # threads AND recall threads concurrently (audit finding).
        self._cache_lock = threading.Lock()

    def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        import httpx

        self._client = httpx.Client(
            base_url=self._base_url,
            timeout=httpx.Timeout(self._timeout),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
        )
        return self._client

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def model_name(self) -> str:
        """The model the endpoint is asked for (its vectors are this model's)."""
        return self._model

    def encode(self, text: str) -> list[float]:
        """Embed a single text via the remote endpoint.

        Retries once on failure (NIM endpoints can be slow / rate-limited).
        Returns ``[]`` if both attempts fail. Results are cached so identical
        queries don't re-hit the API.
        """
        # Cache lookup (thread-safe)
        with self._cache_lock:
            cached = self._cache.get(text)
        if cached is not None:
            return cached
        if not self.breaker.allow():
            return []  # failed recently: no request, no log (_EmbedderBreaker)
        client = self._ensure_client()
        emb: list[float] = []  # initialized to prevent UnboundLocalError
        # Retry once on failure (NIM endpoints can be slow / rate-limited).
        for attempt in range(2):
            try:
                resp = client.post(
                    "/embeddings",
                    json={"model": self._model, "input": text},
                )
                resp.raise_for_status()
                data = resp.json()
                emb = data["data"][0]["embedding"]
                break
            except Exception as exc:
                if attempt == 0:
                    logger.debug("[Embedder:openai-compatible] retrying after: %s", exc)
                else:
                    period = self.breaker.failure(f"encode failed: {exc}")
                    logger.warning("[Embedder:openai-compatible] encode failed: %s; next try in %.0f s",
                                   exc, period)
                    return []
        self.breaker.success()
        # Cache store — only successful (non-empty) results, so a transient
        # empty/malformed response doesn't poison the cache permanently. The
        # httpx call above runs WITHOUT the lock (don't serialize encodes);
        # only dict mutation is guarded (audit finding).
        if emb:
            with self._cache_lock:
                if len(self._cache) >= self._cache_size:
                    self._cache.pop(next(iter(self._cache)), None)
                self._cache[text] = emb
        return emb

    def encode_batch(self, texts: list[str]) -> list[list[float]]:
        """Embed multiple texts in one API call. Returns ``[[]]`` on failure."""
        client = self._ensure_client()
        results: list[list[float]] = []
        try:
            resp = client.post(
                "/embeddings",
                json={"model": self._model, "input": texts},
            )
            resp.raise_for_status()
            data = resp.json()
            # The API returns one embedding per input, in order.
            for item in sorted(data["data"], key=lambda d: d.get("index", 0)):
                results.append(item["embedding"])
        except Exception as exc:
            logger.warning("[Embedder:openai-compatible] batch encode failed: %s", exc)
            results = [[] for _ in texts]
        return results


# ══════════════════════════════════════════════════════════════════════════
# Config + factory
# ══════════════════════════════════════════════════════════════════════════


def _store_embedding_overrides() -> dict[str, Any]:
    """Read embedding overrides from the ConfigStore singleton, if initialized.

    Uses the module-level singleton directly (never constructs the store) so
    standalone scripts / tests that never boot the app are unaffected. The
    Web UI Embedder settings page writes these keys via ``SettingsManager``;
    they take effect on the next server start (the embedder is a per-process
    singleton).
    """
    overrides: dict[str, Any] = {}
    import kazma_core.config_store as _cs_mod

    store = getattr(_cs_mod, "_config_store", None)
    if store is None:
        return overrides
    for key in ("provider", "model", "revision", "dim", "base_url", "api_key_env"):
        # The one handler: a store read that fails is a key not set. (An
        # outer handler around the import and this loop caught nothing more.)
        try:
            val = store.get(f"embedding.{key}")
        except Exception:
            val = None
        if val is not None and str(val).strip() != "":
            overrides[key] = val
    return overrides


def _read_embedding_config() -> dict[str, Any]:
    """Read the embedding config: env vars > ConfigStore > kazma.yaml > defaults.

    Returns a dict with keys: provider, model, dim, base_url, api_key.
    """
    yaml_cfg: dict[str, Any] = {}

    # From kazma.yaml (memory.embedding block): the install's file, parsed
    # once per version -- this runs several times per recall.
    try:
        from kazma_core.config_loader import install_yaml_section

        yaml_cfg = install_yaml_section("memory", "embedding")
    except Exception:
        logger.debug("[Embedder] kazma.yaml embedding block unreadable", exc_info=True)

    # From ConfigStore (Web UI Embedder settings page) — wins over yaml.
    store = _store_embedding_overrides()
    cfg = {**yaml_cfg, **store}

    provider = (
        os.environ.get("KAZMA_EMBED_PROVIDER", "")
        or cfg.get("provider", DEFAULT_PROVIDER)
    ).strip().lower()
    env_model = os.environ.get("KAZMA_EMBED_MODEL", "") or os.environ.get("KAZMA_VECTOR_MODEL", "")
    model = env_model or cfg.get("model", DEFAULT_MODEL)
    # A revision the owner gave for the model (a commit, tag or branch); none
    # means Kazma's pin of a model it ships (``_model_revision``). A revision
    # names a commit of ONE model, so it is read from the place that named the
    # model, never carried to a model named elsewhere (2026-12 review: a
    # revision in kazma.yaml or KAZMA_EMBED_REVISION, given for bge-m3, would
    # have loaded the Light model chosen in Settings at bge-m3's commit). The
    # variable goes with the variable's model, or with the operator's own
    # files when no variable names one; Settings' revision with Settings' model.
    env_revision = os.environ.get("KAZMA_EMBED_REVISION", "")
    if env_model:
        revision = env_revision
    elif store.get("model"):
        revision = store.get("revision", "")
    else:
        revision = env_revision or yaml_cfg.get("revision", "")
    revision = str(revision or "").strip()
    dim = cfg.get("dim", DEFAULT_DIM)
    try:
        dim = int(os.environ.get("KAZMA_EMBED_DIM", "") or dim)
    except (ValueError, TypeError):
        dim = DEFAULT_DIM
    base_url = os.environ.get("KAZMA_EMBED_BASE_URL", "") or cfg.get("base_url", "")
    # api_key: read from the env var named in config (api_key_env), then
    # common aliases (NVIDIA NIM / OpenAI). Never inline the key in yaml.
    api_key_env = cfg.get("api_key_env", "KAZMA_EMBED_API_KEY")
    if api_key_env and not embedding_key_env_allowed(str(api_key_env)):
        # Kazma's own variables (the vault key, the database URL...) are
        # never sent to an embedding endpoint (FA-126).
        logger.warning("[embedder] embedding.api_key_env names %s, one of Kazma's own variables; "
                       "it is not sent. Name the variable that holds the embedding key.",
                       api_key_env)
        api_key_env = ""
    api_key = os.environ.get(str(api_key_env), "") if api_key_env else ""
    if not api_key:
        for _alias in ("KAZMA_EMBED_API_KEY", "NVIDIA_API_KEY", "NGC_API_KEY", "OPENAI_API_KEY"):
            api_key = os.environ.get(_alias, "")
            if api_key:
                break

    return apply_hosted_fleet_defaults(
        {
            "provider": provider,
            "model": model,
            "revision": revision,
            "dim": dim,
            "base_url": base_url,
            "api_key": api_key,
            "api_key_env": api_key_env,
        }
    )


#: The setting naming the variable that holds the embedding key (FA-126).
API_KEY_ENV_KEY = "embedding.api_key_env"

#: The one Kazma variable that may name the embedding key.
_EMBED_KEY_ENV = "KAZMA_EMBED_API_KEY"


def embedding_key_env_allowed(name: str) -> bool:
    """Whether ``embedding.api_key_env`` may name *name*: a variable name, and
    not one of Kazma's own (``KAZMA_*``, but the embedding key's own)."""
    name = (name or "").strip()
    if not name or not name.replace("_", "").isalnum():
        return False
    return name == _EMBED_KEY_ENV or not name.upper().startswith("KAZMA_")


def get_embedding_config() -> dict[str, Any]:
    """Return the resolved embedding config WITHOUT secrets.

    Same resolution as :func:`get_embedder` uses, minus the API key (the
    caller only learns whether one is present). Used by the Web UI Embedder
    settings page and health checks.
    """
    cfg = _read_embedding_config()
    cfg["api_key_present"] = bool(cfg.get("api_key"))
    cfg.pop("api_key", None)
    return cfg


def get_embedding_model_name() -> str:
    """The model whose vectors this process makes (no side effects, no load).

    Used to stamp ``embedding_model_version`` on new rows, and by recall and
    the repair pass to tell which stored vectors they can compare. It names
    the embedder this process has built (:func:`_active_model_name`), else the
    one it would build (:func:`_plan_embedder`) -- never only the saved
    setting: between a Save on the Embedder page and the restart, the running
    model kept making bge-m3's vectors while every new row, recall's filter
    and the 15-minute repair named the saved model, so recall compared none
    of the old rows and the repair re-stamped them all (2026-12 review). A
    Knowledge vector names its embedder instance for the same reason (§24 F).
    """
    running = _active_model_name()
    if running is not None:
        return running
    return str(_plan_embedder(_read_embedding_config())["model"])


def get_embedder_status() -> dict[str, Any]:
    """Return the embedder configuration + live-singleton state (no model load).

    ``active`` is None until the embedder has actually been instantiated in
    this process (config is not enough to know the class). The UI uses this
    to show the "restart required" banner when ``active`` disagrees with the
    resolved ``config``.
    """
    config = get_embedding_config()
    active: dict[str, Any] | None = None
    if _embedder is not None:
        active = {
            "class": type(_embedder).__name__,
            "dim": getattr(_embedder, "dim", None),
            "model": _active_model_name(),
        }
    return {"config": config, "active": active}


_embedder: Embedder | None = None


def embedder_health() -> dict[str, Any]:
    """The live embedder's breaker (``_EmbedderBreaker.state``), for memory
    health; ``not_loaded`` before the embedder is built. Builds nothing."""
    breaker = getattr(_embedder, "breaker", None)
    if breaker is None:
        return {"state": "not_loaded" if _embedder is None else "unknown"}
    return breaker.state()


def held_embedder() -> Embedder | None:
    """The embedder this process has built, or None. Builds nothing: for a
    reader that must not load the model (health, status)."""
    return _embedder


def embedder_readiness() -> dict[str, Any]:
    """Whether meaning search can run now, from what this process already
    holds. Builds nothing (2026-10-15): memory health and the quality score
    called :func:`get_embedder` to answer "ready", which LOADS the model -- a
    multi-gigabyte local one -- on a status poll. ``state`` is
    ``not_loaded`` (the first recall builds it), ``loaded`` or ``open`` (its
    breaker is open: recall answers from keywords); ``ready`` is ``loaded``."""
    if _embedder is None:
        return {"state": "not_loaded", "ready": False}
    breaker = getattr(_embedder, "breaker", None)
    try:
        opened = breaker is not None and breaker.state().get("state") == "open"
    except Exception:  # noqa: BLE001 -- a breaker that cannot answer is not "ready"
        logger.warning("[Embedder] the breaker's state could not be read", exc_info=True)
        return {"state": "unknown", "ready": False}
    return {"state": "open" if opened else "loaded", "ready": not opened}


def local_model_downloaded(model_name: str = DEFAULT_MODEL) -> bool:
    """Whether the local embedding model is on disk at the revision the
    server loads (no network)."""
    return _model_in_hf_cache(model_name, _model_revision(model_name))


def download_local_model(model_name: str = DEFAULT_MODEL) -> None:
    """Download the local embedding model as the server will load it.

    `kazma setup install` runs this for the meaning-search part, so the
    model arrives during the install. Left to the server's first start, the
    clean Windows VM (2026-11-07) waited 5.5 minutes for 4.3 GB before Kazma
    answered at all, with nothing on screen saying why. It downloads the
    pinned commit the server loads (``_model_revision``).
    """
    from sentence_transformers import SentenceTransformer

    SentenceTransformer(model_name, revision=_model_revision(model_name), **_load_kwargs(model_name))


def _model_in_hf_cache(model_name: str, revision: str | None) -> bool:
    """Whether *model_name* at *revision* resolves from the local HF cache
    (no network).

    ``snapshot_download(local_files_only=True)`` raises when the model is
    not cached and never touches the network — the guard that lets
    fallback embedders degrade instead of stalling on a live download.
    """
    try:
        from huggingface_hub import snapshot_download

        snapshot_download(repo_id=model_name, revision=revision, local_files_only=True)
        return True
    except Exception:
        return False


_embedder_lock = threading.Lock()


def get_embedder() -> Embedder | None:
    """Return the shared Embedder singleton, built once under a lock (Memory
    audit M26: concurrent first calls each built one, and a local model is
    gigabytes). See :func:`_create_embedder`."""
    if _embedder is not None:
        return _embedder
    with _embedder_lock:
        if _embedder is not None:
            return _embedder
        return _create_embedder()


_REMOTE_PROVIDERS = ("openai-compatible", "openai", "nim", "remote", "voyage")


def _plan_embedder(cfg: dict[str, Any]) -> dict[str, Any]:
    """What :func:`_create_embedder` builds for *cfg*, decided once: the kind
    (``remote`` / ``local``), the model and its size, the revision, and why a
    configured remote fell back to the local default (``fell_back``).

    The model name every vector is stamped with comes from here too
    (:func:`get_embedding_model_name` before an embedder is built), so a
    remote config that falls back never names the remote model on bge-m3's
    vectors.

    When a remote provider is configured but missing ``base_url``/API key,
    the plan is the **default local model** (``BAAI/bge-m3`` / 1024-d), not
    the remote model name. Previously we kept the remote model's name (an
    NVIDIA NIM one) and tried to load it via sentence-transformers, which
    fails (no such public HF repo) and silently kills store + per-turn recall.
    """
    provider = cfg["provider"]
    why = ""
    if provider in _REMOTE_PROVIDERS:
        # Allow common NVIDIA/OpenAI env aliases when api_key_env is unset.
        api_key = (cfg.get("api_key") or "").strip()
        if not api_key:
            for env_name in ("KAZMA_EMBED_API_KEY", "NVIDIA_API_KEY", "NGC_API_KEY", "OPENAI_API_KEY"):
                api_key = os.environ.get(env_name, "").strip()
                if api_key:
                    break
        base_url = (cfg.get("base_url") or "").strip()
        if not base_url:
            why = "no_base_url"
        elif not api_key:
            why = "no_api_key"
        else:
            return {"kind": "remote", "provider": provider, "model": cfg["model"], "dim": cfg["dim"],
                    "revision": None, "base_url": base_url, "api_key": api_key, "fell_back": False, "why": ""}
    elif provider not in ("local", ""):
        why = "unknown_provider"
    if why:
        # Critical: when leaving a remote config, do NOT keep the remote
        # model name (e.g. nvidia/llama-3.2-nv-embedqa-1b-v1) -- ST would try
        # to download a model HF does not serve and every encode returns []. A configured revision
        # was the remote model's.
        return {"kind": "local", "provider": provider, "model": DEFAULT_MODEL, "dim": DEFAULT_DIM,
                "revision": None, "fell_back": True, "why": why}
    return {"kind": "local", "provider": provider, "model": cfg.get("model") or DEFAULT_MODEL,
            "dim": int(cfg.get("dim") or DEFAULT_DIM), "revision": cfg.get("revision") or None,
            "fell_back": False, "why": ""}


def _create_embedder() -> Embedder | None:
    """Build the shared Embedder singleton (callers hold ``_embedder_lock``).

    Reads config once, instantiates the right provider (:func:`_plan_embedder`),
    caches it. All vector backends MUST use this function so the
    model/endpoint is never loaded twice. Returns None if the provider can't
    initialize (the callers already handle None gracefully).
    """
    global _embedder
    if _embedder is not None:
        return _embedder

    cfg = _read_embedding_config()
    plan = _plan_embedder(cfg)
    if plan["kind"] == "remote":
        _embedder = OpenAICompatibleEmbedder(
            base_url=plan["base_url"], api_key=plan["api_key"], model=plan["model"], dim=plan["dim"],
        )
        logger.info("[Embedder] Using openai-compatible: %s (dim=%d, base=%s)",
                    plan["model"], plan["dim"], plan["base_url"])
        return _embedder
    if plan["why"] == "no_base_url":
        logger.warning("[Embedder] provider=%s but base_url is empty — falling back to local %s",
                       plan["provider"], DEFAULT_MODEL)
    elif plan["why"] == "no_api_key":
        logger.warning("[Embedder] provider=%s but api_key is empty (set %s or NVIDIA_API_KEY) — "
                       "falling back to local %s", plan["provider"],
                       cfg.get("api_key_env") or "KAZMA_EMBED_API_KEY", DEFAULT_MODEL)
    elif plan["why"] == "unknown_provider":
        logger.warning("[Embedder] Unknown provider '%s' — falling back to local. "
                       "Valid: local, openai-compatible", plan["provider"])

    # Fallback embedders (unknown provider / broken remote config) may NOT
    # surprise-download the ~2GB model — only a deliberate local config
    # may (deep-audit 2026-08-19). KAZMA_EMBED_ALLOW_DOWNLOAD force-allows.
    allow_download = not plan["fell_back"]
    if os.environ.get("KAZMA_EMBED_ALLOW_DOWNLOAD", "").strip().lower() in (
        "1", "true", "yes", "on",
    ):
        allow_download = True

    _embedder = LocalSentenceTransformerEmbedder(
        model_name=plan["model"], dim=plan["dim"], allow_download=allow_download,
        revision=plan["revision"],
    )
    logger.info("[Embedder] Using local: %s (dim=%d)", plan["model"], plan["dim"])
    return _embedder


def _active_model_name() -> str | None:
    """The model of the embedder this process has built, or None before one
    is built. Builds nothing."""
    emb = _embedder
    if emb is None:
        return None
    name = getattr(emb, "model_name", None)
    return str(name) if isinstance(name, str) and name else None


def pending_model_switch() -> dict[str, str] | None:
    """A model saved but not yet running: ``{"running", "saved"}`` when this
    process's embedder makes another model's vectors than the settings would
    build after a restart, else None (they agree, or nothing is built yet).

    A rebuild then must wait for the restart: it would re-embed with the
    running model (2026-12 review: a Rebuild pressed between Save and the
    restart stamped bge-m3's vectors with the Light model's name, and the
    rebuild after the restart found nothing to do)."""
    running = _active_model_name()
    if running is None:
        return None
    saved = str(_plan_embedder(_read_embedding_config())["model"])
    return None if saved == running else {"running": running, "saved": saved}


def get_embedding_dim() -> int:
    """The vector size this process makes (without loading the model): the
    built embedder's, else the one it would build (:func:`_plan_embedder`).

    Used by sqlite-vec table DDL and semantic_router before the embedder is
    instantiated; defaults to 1024 (DEFAULT_DIM). Like
    :func:`get_embedding_model_name`, never a saved size waiting for a restart.
    """
    running = _embedder
    if running is not None and _active_model_name() is not None:
        try:
            return int(getattr(running, "dim"))
        except (TypeError, ValueError, AttributeError):
            logger.debug("[Embedder] the running embedder's size is unreadable", exc_info=True)
    return int(_plan_embedder(_read_embedding_config())["dim"])


#: How many times the shared embedder was let go (:func:`reset_embedder`):
#: a saved embedding model drops it, and every holder of the old one -- each
#: Knowledge library's vector store -- takes the new one at its next use
#: (:func:`embedder_generation`). Holders kept the old model until a restart,
#: and one search encoded the question with one model and compared it with
#: vectors another had made.
_GENERATION = 0


def embedder_generation() -> int:
    """The shared embedder's generation: it changes when the embedder is
    let go, so a holder of the old one knows to ask for the new one."""
    return _GENERATION


def reset_embedder() -> None:
    """Drop the singleton reference: a saved embedding model (and test
    teardown). Every holder takes the new one at its next use."""
    global _embedder, _GENERATION
    _embedder = None
    _GENERATION += 1


def serialize_f32_embedding(embedding: list[float]) -> bytes:
    """Pack a float list as little-endian float32 BLOB (L3 memories.embedding)."""
    if not embedding:
        return b""
    return struct.pack(f"<{len(embedding)}f", *embedding)


def encode_text_to_blob(text: str) -> bytes | None:
    """Encode *text* with the shared embedder → float32 BLOB, or None on failure.

    Used by L3 (memory.db) so semantic search can run without Chroma/L4.
    Empty / whitespace-only input returns None (no zero-vector pollution).
    """
    body = (text or "").strip()
    if not body:
        return None
    try:
        emb = get_embedder()
        if emb is None:
            return None
        vec = emb.encode(body)
        if not vec:
            return None
        blob = serialize_f32_embedding(list(vec))
        return blob or None
    except Exception:
        logger.debug("[Embedder] encode_text_to_blob failed", exc_info=True)
        return None


def resolve_unix_timestamp(metadata: dict[str, Any] | None = None) -> int:
    """Resolve a unix-seconds timestamp from metadata or *now*.

    Accepts ``timestamp`` / ``ts`` as int/float, ISO-8601 string, or numeric
    string. Never returns 0 for new writes (0 is reserved for "unknown/legacy").
    """
    meta = metadata if isinstance(metadata, dict) else {}
    for key in ("timestamp", "ts", "created_at", "time"):
        raw = meta.get(key)
        if raw is None or raw == "" or raw == 0:
            continue
        if isinstance(raw, bool):
            continue
        if isinstance(raw, (int, float)):
            val = int(raw)
            # ms → s if looks like epoch millis
            if val > 10_000_000_000:
                val = val // 1000
            if val > 0:
                return val
        if isinstance(raw, str):
            s = raw.strip()
            if not s:
                continue
            try:
                if s.isdigit() or (s[0] == "-" and s[1:].isdigit()):
                    val = int(s)
                    if val > 10_000_000_000:
                        val = val // 1000
                    if val > 0:
                        return val
            except ValueError:
                pass
            try:
                # Support trailing Z
                iso = s.replace("Z", "+00:00") if s.endswith("Z") else s
                dt = datetime.fromisoformat(iso)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                val = int(dt.timestamp())
                if val > 0:
                    return val
            except ValueError:
                pass
    return int(time.time())
