"""Which client class speaks to which provider — one table, not three ladders.

The same four-way vendor branch was written three times in
``model_registry.py`` (``get_client``, ``get_model``, ``get_client_by_provider``),
each one a chain of ``provider_name.lower() == "anthropic"`` tests ending in a
fallback to the OpenAI-shaped client. Adding a provider that needs its own
wire format meant finding all three and hoping there were only three.

The capability schema already declares the answer. ``api_style`` is not a
vendor name — it is the wire format, and several providers share one — so the
selection is a lookup on that field rather than a branch on who the vendor is::

    capabilities("anthropic")["api_style"]  ->  "anthropic"
    capabilities("groq")["api_style"]       ->  "openai"

Registering a new wire format is one line in ``_ADAPTERS`` plus the declaration
in ``CAPABILITY_OVERRIDES``. Registering a new *provider* that speaks an
existing format is zero lines here, which is the point.

Imports stay lazy: the Google, Azure and Bedrock adapters each pull a vendor
SDK, and a Kazma that only ever talks to Ollama should not pay for any of them.
"""

from __future__ import annotations

import importlib
import logging
from typing import TYPE_CHECKING, Any, Callable, Mapping

if TYPE_CHECKING:  # pragma: no cover - typing only
    from kazma_core.llm_provider import LLMConfig, LLMProvider

__all__ = ["ADAPTER_STYLES", "build_client"]

logger = logging.getLogger(__name__)

#: api_style -> "module:ClassName". Resolved on first use.
_ADAPTERS: dict[str, str] = {
    "openai": "kazma_core.llm_provider:LLMProvider",
    "anthropic": "kazma_core.anthropic_llm:AnthropicProvider",
    "azure": "kazma_core.azure_llm:AzureProvider",
    "bedrock": "kazma_core.bedrock_llm:BedrockProvider",
    "google": "kazma_core.google_llm:GeminiProvider",
}

#: The wire formats Kazma can actually speak. A declared `api_style` outside
#: this set is a typo in the capability table, not a provider Kazma supports.
ADAPTER_STYLES = frozenset(_ADAPTERS)


def _google_kwargs(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Vertex AI is addressed by project and region, not by a base URL.

    ``us-central1`` is the long-standing default and stays the default here;
    an empty stored value must not become an empty location string, which
    Vertex rejects.
    """
    return {
        "project_id": str(entry.get("project_id", "") or ""),
        "location": str(entry.get("location", "") or "") or "us-central1",
        "google_mode": str(entry.get("google_mode", "") or ""),
    }


def _bedrock_kwargs(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Bedrock is addressed by region and signed with AWS keys: from the
    provider row (Settings' Bedrock form), else the standard AWS chain."""
    return {
        k: str(entry.get(k, "") or "")
        for k in ("region", "aws_access_key_id", "aws_secret_access_key", "aws_session_token")
    }


#: Styles whose client needs more than the LLMConfig to be constructed.
_EXTRA_KWARGS: dict[str, Callable[[Mapping[str, Any]], dict[str, Any]]] = {
    "google": _google_kwargs,
    "bedrock": _bedrock_kwargs,
}


def _resolve(style: str) -> type:
    module_path, _, class_name = _ADAPTERS[style].partition(":")
    return getattr(importlib.import_module(module_path), class_name)


def build_client(
    provider_name: str,
    config: LLMConfig,
    entry: Mapping[str, Any] | None = None,
) -> LLMProvider:
    """Construct the client for *provider_name* from its declared ``api_style``.

    *entry* is the stored provider record, needed only by styles that take
    deployment coordinates rather than a URL (Vertex AI). Passing ``None`` is
    fine for every other style.
    """
    from kazma_core.providers import capabilities

    # A row made from a preset under another name ("Work Azure") speaks its
    # preset's format (providers stage 2: the row records ``preset``).
    preset = str((entry or {}).get("preset") or "").strip() or provider_name
    style = str(capabilities(preset).get("api_style") or "openai").lower()
    if style not in _ADAPTERS:
        # A declared style Kazma has no adapter for. Falling back to the
        # OpenAI shape is what the old ladder did for anything unrecognised,
        # and it is right more often than not — but say so, because silently
        # speaking the wrong protocol is how a provider 400s with no clue why.
        logger.warning(
            "[providers] %r declares api_style=%r, which has no adapter; "
            "falling back to the OpenAI wire format",
            provider_name, style,
        )
        style = "openai"

    from kazma_core.providers import GOOGLE_API_KEY_HEADER, is_vertex_key, prepare_vertex_key_entry

    # The Agent Platform address and header are set before the client is
    # built: ``LLMProvider.__init__`` resolves the key and the egress.
    if is_vertex_key(preset) or is_vertex_key(entry or {}):
        row = dict(entry or {})
        # A member's own key sets this on a copy of the row. False: do not
        # fill blanks from the owner's VERTEX_* environment. The flag is
        # not a stored field and is not written back onto *entry*.
        use_environment = row.pop("_vertex_environment", True)
        if not isinstance(use_environment, bool):
            use_environment = True
        row.setdefault("preset", "vertex_key")
        if not str(row.get("api_key") or "").strip():
            row["api_key"] = str(config.api_key or "")
        prepare_vertex_key_entry(row, environment=use_environment)
        config.auth_header = GOOGLE_API_KEY_HEADER
        config.base_url = str(row.get("base_url") or "")
        if str(row.get("api_key") or "").strip():
            config.api_key = str(row["api_key"])
        if isinstance(entry, dict):
            entry["base_url"] = config.base_url
            entry["project_id"] = row.get("project_id", "")
            entry["location"] = row.get("location", "")
            if not str(entry.get("preset") or "").strip():
                entry["preset"] = "vertex_key"

    extra = _EXTRA_KWARGS.get(style)
    kwargs = extra(entry or {}) if extra else {}
    client = _resolve(style)(config, **kwargs)
    # The provider row it was built for: a model call is judged by
    # ``provider:model`` (Spaces S2-03, ``LLMProvider._refuse_a_model_not_allowed``).
    client.provider_name = provider_name
    # Whose service it is, whatever the row and its region are called
    # (``provider_endpoints.vendor_of``).
    client.provider_preset = preset
    return client
