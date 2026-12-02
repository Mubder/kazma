"""Azure OpenAI provider.

Azure's OpenAI service is OpenAI-compatible but differs in auth:
  * Header ``api-key: <key>`` (NOT ``Authorization: Bearer``)
  * URL ``https://<resource>.openai.azure.com/openai/deployments/<deployment>``
  * Required ``api-version`` query parameter (e.g. ``2024-10-21``)

Configuration keys (from the provider entry or env):
  * ``AZURE_OPENAI_ENDPOINT`` — full resource endpoint, e.g.
    ``https://myresource.openai.azure.com`` (or set ``base_url``).
  * ``AZURE_OPENAI_API_KEY`` / ``api_key`` — the Azure key.
  * ``AZURE_OPENAI_API_VERSION`` / ``api_version`` — e.g. ``2024-10-21``.
  * ``AZURE_OPENAI_DEPLOYMENT`` / ``model`` — the deployment name (also used
    as the model id in Azure's path-based routing).
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from kazma_core.llm_provider import LLMConfig, LLMError, LLMProvider
from kazma_core.call_bounds import bound_request
from kazma_core.http_tls import shared_ssl_context

logger = logging.getLogger(__name__)

_DEFAULT_API_VERSION = "2024-10-21"


class AzureProvider(LLMProvider):
    """OpenAI-compatible Azure OpenAI client (api-key header + api-version)."""

    #: No reasoning switch Kazma knows on Azure's deployments: a call's level
    #: (``call_bounds``) leaves the model's own default.
    reasoning_switch = False

    def __init__(self, config: LLMConfig | None = None) -> None:
        super().__init__(config)
        endpoint = (
            self.config.base_url
            or os.getenv("AZURE_OPENAI_ENDPOINT", "")
        ).rstrip("/")
        # The generic URL normalization appends "/v1" to every base URL —
        # Azure's path form is ``/openai/deployments/<dep>`` with NO /v1
        # segment, so ``.../v1/openai/deployments/...`` 404s on every call.
        # Strip exactly that appended suffix (audit finding H-6).
        if endpoint.endswith("/v1"):
            endpoint = endpoint[: -len("/v1")].rstrip("/")
        self._endpoint = endpoint
        # Settings' own value first (providers stage 2: the Azure form), the
        # environment for an install configured by it.
        self._api_version = (
            self.config.api_version
            or os.getenv("AZURE_OPENAI_API_VERSION", "")
            or _DEFAULT_API_VERSION
        )
        if not self.config.api_key or self.config.api_key == "not-needed":
            self.config.api_key = os.getenv("AZURE_OPENAI_API_KEY", "")
        # The deployment doubles as the model id in Azure path routing.
        self._deployment = (
            self.config.model
            or os.getenv("AZURE_OPENAI_DEPLOYMENT", "")
        )
        self._http: httpx.AsyncClient | None = None
        logger.info(
            "AzureProvider initialized: endpoint=%s deployment=%s api_version=%s",
            self._endpoint, self._deployment, self._api_version,
        )

    async def _get_client(self) -> httpx.AsyncClient:
        """Return an httpx client whose base_url points at the deployment."""
        if self._http is None:
            if not self._endpoint:
                # Fail loud with a clear, actionable error instead of
                # silently posting an Azure api-key header to
                # api.openai.com (guaranteed 401, wrong vendor).
                raise LLMError(
                    "Azure provider requires an endpoint. Set "
                    "AZURE_OPENAI_ENDPOINT (e.g. https://myresource.openai.azure.com) "
                    "or the provider base_url in Settings.",
                    transient=False,
                )
            # Build the deployment-scoped base URL so the LLMProvider.chat()
            # payload posts to .../chat/completions?api-version=...
            base = f"{self._endpoint}/openai/deployments/{self._deployment}"
            self._http = httpx.AsyncClient(
                base_url=base,
                headers={
                    "api-key": self.config.api_key,
                    "Content-Type": "application/json",
                    **self.config.extra_headers,
                },
                timeout=httpx.Timeout(self.config.timeout, connect=10.0),
                params={"api-version": self._api_version},
                verify=shared_ssl_context(),
                # A background call's own bound (call_bounds, B1).
                event_hooks={"request": [bound_request]},
            )
        return self._http

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict[str, Any] | None = None,
    ):  # type: ignore[override]
        """Chat via Azure — same payload as OpenAI, but deployment-scoped URL."""
        # Azure ignores the `model` field (routing is path-based on the
        # deployment), so we can reuse the parent's chat() with the Azure
        # client. The parent reads self.config.model for the payload model
        # field, which Azure accepts but ignores.
        return await super().chat(
            messages, tools, max_tokens, temperature,
            model=self._deployment,  # keep deployment as the model id
            response_format=response_format,
        )

    async def chat_stream(
        self,
        messages: list,
        tools: list | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        model: str | None = None,
        response_format: dict | None = None,
    ):
        """Azure is OpenAI-compatible — stream via the parent SSE path."""
        async for delta in super().chat_stream(
            messages, tools, max_tokens, temperature,
            model=self._deployment,
            response_format=response_format,
        ):
            yield delta

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None
