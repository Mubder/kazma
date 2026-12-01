"""Shared GitHub API client — single source of truth for auth, repo
resolution, HTTP calls, pagination, and GraphQL.

Used by the ``github`` router (``/api/github/*``) and the
``git_github_manager`` native skill so they share one token-resolution
path and one set of rate-limit/error handling.

Token resolution order (:func:`_token_and_source`, the only copy;
:func:`get_github_token` and :func:`github_token_source` each take one half
of its answer), in the space the work is bound to:
    1. ``ConfigStore`` key ``connectors.github.oauth_token`` (OAuth flow)
    2. ``ConfigStore`` key ``connectors.github.token`` (legacy PAT)
    3. The GitHub App's installation token
    4. ``$GITHUB_TOKEN``, then ``$GITHUB_PAT``

The GitHub sign-in belongs to a space (Spaces S1-17 part c, decision N26).
The owner's space keeps today's keys, the install's GitHub App and the
process environment; every other space keeps only its own OAuth token and
PAT, under ``tenant.<space>.`` (``connected_accounts.space_setting_key``),
and has none of the rest: until it connects its own account, git push and
the GitHub tools refuse there. A friend's push never acts as the owner.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx
from kazma_core.http_tls import shared_ssl_context

logger = logging.getLogger(__name__)

__all__ = [
    "GitHubClient",
    "GitHubError",
    "build_authorize_url",
    "clear_oauth_token",
    "exchange_code_for_token",
    "forget_github_keys",
    "get_active_cwd",
    "get_github_token",
    "github_key",
    "github_token_source",
    "in_the_owners_space",
    "get_oauth_client_id",
    "get_oauth_client_secret",
    "is_oauth_connected",
    "oauth_configured",
    "parse_github_slug",
    "resolve_repo",
    "store_oauth_token",
]

_API_BASE = "https://api.github.com"
_GRAPHQL_URL = "https://api.github.com/graphql"
_DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=10.0)
_USER_AGENT = "Kazma-Agent-Framework"


def _transport_error(what: str, exc: httpx.RequestError) -> GitHubError:
    """A request that did not reach GitHub, said by kind: the network
    library's text (a host, an address, a proxy) is logged, never carried
    to the page that shows a GitHubError's message."""
    logger.warning("[github] transport error %s: %s: %s", what, type(exc).__name__, exc)
    return GitHubError(0, f"Transport error {what} ({type(exc).__name__}).")


class GitHubError(Exception):
    """Raised when a GitHub API call fails.

    Attributes:
        status_code: HTTP status from GitHub (0 for transport errors).
        message: Human-readable detail.
        rate_limited: True if this was a primary rate-limit (403 + remaining 0).
        rate_limit_reset: Epoch seconds when the limit resets (or None).
    """

    def __init__(
        self,
        status_code: int,
        message: str,
        *,
        rate_limited: bool = False,
        rate_limit_reset: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.rate_limited = rate_limited
        self.rate_limit_reset = rate_limit_reset


# ── Token + repo resolution (shared helpers) ──────────────────────────


def github_key(key: str) -> str:
    """The settings key of the GitHub sign-in's *key* in the space this work
    is bound to: *key* in the owner's space, ``tenant.<space>.<key>`` in any
    other (Spaces S1-17 part c). ``NoSpaceBound`` with Spaces enforced and
    none bound: no sign-in is read or written for no one."""
    from kazma_core.spaces.connected_accounts import space_setting_key

    return space_setting_key(key)


def in_the_owners_space() -> bool:
    """Whether this work is the owner's space's: the install's GitHub App and
    the process environment's token are the owner's sign-in (N26)."""
    from kazma_core.spaces.connected_accounts import connected_space
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    return connected_space() == OWNER_SPACE_ID


def _saved(key: str) -> str:
    """The settings value of *key* (already the space's), or empty."""
    from kazma_core.config_store import get_config_store

    return get_config_store().get(key, "") or ""


def _app_token() -> str:
    """The install's GitHub App token, the owner's space only.

    Empty when this space is not the owner's, when no App is configured, or
    when the lookup failed: the environment is the next source.
    """
    if not in_the_owners_space():
        return ""
    try:
        from kazma_core.git_identity import get_app_installation_token

        return get_app_installation_token() or ""
    except Exception:
        logger.debug("[github] GitHub App token lookup failed", exc_info=True)
        return ""


def _environment_token() -> str:
    """The owner's process environment, ``GITHUB_TOKEN`` then ``GITHUB_PAT``.

    Another space reads nothing: that environment is the owner's sign-in.
    """
    if not in_the_owners_space():
        return ""
    from kazma_core.spaces.connected_accounts import owners_environment

    return owners_environment("GITHUB_TOKEN") or owners_environment("GITHUB_PAT") or ""


def _token_and_source() -> tuple[str, str]:
    """``(token, source)`` of the space this work is bound to. The only order.

    *source* is ``oauth``, ``pat``, ``app``, ``environment``, or ``""`` (and
    the token is then empty). Each source is read once and the token that
    read found is the one returned: choosing a source by one read and taking
    its token by a second let a settings store that failed in between raise
    out of :func:`get_github_token` (the review of 2026-11-30), where the
    lookup has always fallen through. A settings-store failure skips both
    saved keys and falls through to the App and the environment, as it
    always has. The App and the environment are the owner's space only.
    ``NoSpaceBound`` when Spaces is enforced and none is bound (raised by
    :func:`github_key` before any read).
    """
    oauth_key = github_key("connectors.github.oauth_token")
    pat_key = github_key("connectors.github.token")
    try:
        token = _saved(oauth_key)
        if token:
            return token, "oauth"
        token = _saved(pat_key)
        if token:
            return token, "pat"
    except Exception:
        logger.debug("[github] ConfigStore token lookup failed", exc_info=True)
    if not in_the_owners_space():
        return "", ""
    token = _app_token()
    if token:
        return token, "app"
    token = _environment_token()
    if token:
        return token, "environment"
    return "", ""


def github_token_source() -> str:
    """Where :func:`get_github_token` reads: ``oauth``, ``pat``, ``app``,
    ``environment``, or ``""``. Never the token. The order is
    :func:`_token_and_source` alone."""
    return _token_and_source()[1]


def get_github_token() -> str:
    """Return the GitHub token of the space this work is bound to.

    The order is :func:`_token_and_source` alone. Empty if unset.
    """
    return _token_and_source()[0]



def parse_github_slug(url: str) -> tuple[str, str] | None:
    """Parse a GitHub remote URL (HTTPS, SSH, or authenticated) into an (owner, repo) tuple."""
    url = (url or "").strip()
    if not url:
        return None
    pattern = r"github\.com[:/]([^/]+)/([^/\.]+?)(?:\.git)?$"
    match = re.search(pattern, url)
    if match:
        return match.group(1), match.group(2)
    return None


def get_active_cwd() -> str:
    """The workspace directory to run git / read .git from.

    The one workspace ladder (``resolve_active_root``, AGENTS.md §10A): the
    folder the agent's tools work in, never the server's own CWD. Blocking
    (the workspace store): async callers use ``asyncio.to_thread``.
    """
    from kazma_core.workspace.binding import resolve_active_root

    return str(resolve_active_root())


def clone_auth_env(token: str | None) -> dict[str, str]:
    """git config variables that authenticate an https clone with *token*.

    The token travels as a header in git's config environment -- never in
    argv (the clone URL or a ``-c`` flag) -- so it cannot leak through a
    process listing or a failed clone's echoed stderr. Callers build the
    whole environment as ``tool_child_env(clone_auth_env(token))``: no server
    secrets for git or anything it starts.
    """
    from kazma_core.security import git_auth

    return git_auth.clone_auth_env(token)


def resolve_repo(cwd: str | None = None) -> tuple[str, str] | None:
    """Resolve the (owner, repo) slug from the workspace's git remote.

    Returns ``None`` if the cwd is not a git repo or has no GitHub remote.
    """
    work_dir = cwd or get_active_cwd()
    if not Path(work_dir, ".git").exists():
        return None
    try:
        from kazma_core.security.child_env import tool_child_env

        res = subprocess.run(
            ["git", "config", "--get", "remote.origin.url"],
            cwd=work_dir,
            capture_output=True,
            text=True,
            timeout=5,
            env=tool_child_env(),
        )
        if res.returncode != 0:
            return None
        return parse_github_slug(res.stdout.strip())
    except Exception as exc:
        logger.debug("[github] failed to resolve repo: %s", exc)
        return None


# ── GitHubClient ──────────────────────────────────────────────────────


class GitHubClient:
    """Async GitHub REST + GraphQL client.

    Use as an async context manager so all calls share one ``httpx`` client::

        async with await GitHubClient.of_this_space() as gh:
            repo = await gh.get(f"/repos/{owner}/{repo}")

    Made with no token, it reads the space's (:func:`get_github_token`:
    settings and vault reads, maybe a GitHub App token mint), so it blocks:
    async code makes it with :meth:`of_this_space`, which reads in a thread
    (a loop-stall helper, ``tests/test_static_gates.py``).

    Raises :class:`GitHubError` on non-2xx / rate-limit / transport errors.
    """

    def __init__(
        self,
        token: str | None = None,
        *,
        timeout: httpx.Timeout | None = None,
    ) -> None:
        self._token = token if token is not None else get_github_token()
        self._timeout = timeout or _DEFAULT_TIMEOUT
        self._client: httpx.AsyncClient | None = None

    @classmethod
    async def of_this_space(cls, *, timeout: httpx.Timeout | None = None) -> GitHubClient:
        """A client with the GitHub token of the space this work is bound to,
        read off the event loop (the thread carries the bound space)."""
        import asyncio

        return cls(token=await asyncio.to_thread(get_github_token), timeout=timeout)

    # ── lifecycle ───────────────────────────────────────────────────

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    def _headers(self) -> dict[str, str]:
        h = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": _USER_AGENT,
        }
        if self._token:
            # GitHub recommends Bearer for PATs; ``token`` is deprecated.
            h["Authorization"] = f"Bearer {self._token}"
        return h

    async def __aenter__(self) -> GitHubClient:
        self._client = httpx.AsyncClient(
            base_url=_API_BASE, timeout=self._timeout, headers=self._headers(),
            verify=shared_ssl_context(),
        )
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _require_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("GitHubClient must be used as an async context manager")
        return self._client

    # ── rate-limit + error mapping ──────────────────────────────────

    @staticmethod
    def _is_rate_limited(resp: httpx.Response) -> bool:
        if resp.status_code != 403:
            return False
        return resp.headers.get("X-RateLimit-Remaining", "1") == "0"

    @staticmethod
    def _rate_limit_reset(resp: httpx.Response) -> int | None:
        raw = resp.headers.get("X-RateLimit-Reset", "")
        if raw.isdigit():
            return int(raw)
        return None

    def _raise_for_status(self, resp: httpx.Response, *, method: str, path: str) -> None:
        if resp.status_code < 400:
            return
        rate_limited = self._is_rate_limited(resp)
        reset = self._rate_limit_reset(resp) if rate_limited else None
        try:
            body = resp.json()
            msg = str(body.get("message") or body)[:500]
        except Exception:
            msg = (resp.text or "")[:500] or f"HTTP {resp.status_code}"
        if rate_limited:
            when = f" (resets at {reset})" if reset else ""
            raise GitHubError(
                403, f"GitHub API rate limit exceeded{when}.", rate_limited=True, rate_limit_reset=reset
            )
        raise GitHubError(resp.status_code, f"{method} {path} → {resp.status_code}: {msg}")

    # ── core request ────────────────────────────────────────────────

    async def request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> Any:
        """Issue a request and return parsed JSON. Raises GitHubError on failure."""
        client = self._require_client()
        try:
            resp = await client.request(method, path, params=params, json=json)
        except httpx.RequestError as exc:
            raise _transport_error("calling GitHub", exc) from exc
        self._raise_for_status(resp, method=method, path=path)
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    async def get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, *, json: dict[str, Any] | None = None) -> Any:
        return await self.request("POST", path, json=json)

    async def patch(self, path: str, *, json: dict[str, Any] | None = None) -> Any:
        return await self.request("PATCH", path, json=json)

    async def put(self, path: str, *, json: dict[str, Any] | None = None) -> Any:
        return await self.request("PUT", path, json=json)

    async def delete(self, path: str) -> Any:
        return await self.request("DELETE", path)

    # ── pagination (Link-header following) ──────────────────────────

    @staticmethod
    def _next_link(link_header: str) -> str | None:
        for part in link_header.split(","):
            segment = part.strip()
            if 'rel="next"' in segment:
                m = re.search(r"<([^>]+)>", segment)
                if m:
                    return m.group(1)
        return None

    async def paginate(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        per_page: int = 30,
        max_pages: int = 10,
        key: str | None = None,
    ) -> list[Any]:
        """Walk Link-header pages and accumulate items.

        ``key``: if the JSON response is a dict (e.g. ``{"workflow_runs": [...]}``),
        pull the list from ``response[key]``.

        Bounded by ``max_pages`` so a huge repo can't exhaust the budget.
        """
        client = self._require_client()
        base_params = dict(params or {})
        base_params.setdefault("per_page", per_page)
        items: list[Any] = []
        next_url: str | None = None
        for _ in range(max_pages):
            try:
                if next_url:
                    resp = await client.get(next_url)
                else:
                    resp = await client.get(path, params=base_params)
            except httpx.RequestError as exc:
                raise _transport_error("paginating GitHub", exc) from exc
            self._raise_for_status(resp, method="GET", path=path)
            data = resp.json()
            chunk = data[key] if key and isinstance(data, dict) else data
            if isinstance(chunk, list):
                items.extend(chunk)
            link = resp.headers.get("Link", "")
            next_url = self._next_link(link)
            if not next_url:
                break
        return items

    # ── GraphQL ─────────────────────────────────────────────────────

    async def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run a GraphQL query against the GitHub GraphQL endpoint.

        Raises :class:`GitHubError` on transport/HTTP errors or GraphQL ``errors``.
        """
        client = self._require_client()
        payload: dict[str, Any] = {"query": query}
        if variables:
            payload["variables"] = variables
        try:
            resp = await client.post(_GRAPHQL_URL, json=payload)
        except httpx.RequestError as exc:
            raise _transport_error("in the GraphQL call", exc) from exc
        self._raise_for_status(resp, method="POST", path="/graphql")
        data = resp.json()
        if data.get("errors"):
            msgs = "; ".join(str(e.get("message", "")) for e in data["errors"])[:500]
            raise GitHubError(200, f"GraphQL errors: {msgs}")
        return data.get("data") or {}


# ── OAuth App helpers ─────────────────────────────────────────────────
#
# Read-only integration via a GitHub OAuth App. The user clicks "Connect
# GitHub", authorizes in their browser, and GitHub redirects back with a
# code that Kazma exchanges for a token. The token is stored ONLY in
# ConfigStore (never written to .env or any repo file).

_OAUTH_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
_OAUTH_TOKEN_URL = "https://github.com/login/oauth/access_token"
# ``repo`` reads public and private repositories (no public-only scope
# exists for OAuth Apps). ``user:follow`` is follow and unfollow. The
# parent ``user`` scope is not requested: it also grants email and profile.
# A token linked before this change has only ``repo`` until the account
# is re-linked on the Workspace page.
_OAUTH_SCOPE = "repo user:follow"


def get_oauth_client_id() -> str:
    """Return the OAuth App client id from env."""
    return os.environ.get("GITHUB_OAUTH_CLIENT_ID", "").strip()


def get_oauth_client_secret() -> str:
    """Return the OAuth App client secret from env."""
    return os.environ.get("GITHUB_OAUTH_CLIENT_SECRET", "").strip()


def oauth_configured() -> bool:
    """True if the OAuth client id + secret are present."""
    return bool(get_oauth_client_id() and get_oauth_client_secret())


def build_authorize_url(state: str, redirect_uri: str) -> str:
    """Build the GitHub authorization URL for the browser redirect."""
    from urllib.parse import urlencode

    params = {
        "client_id": get_oauth_client_id(),
        "redirect_uri": redirect_uri,
        "scope": _OAUTH_SCOPE,
        "state": state,
        "allow_signup": "true",
    }
    return f"{_OAUTH_AUTHORIZE_URL}?{urlencode(params)}"


async def exchange_code_for_token(code: str, redirect_uri: str) -> dict[str, Any]:
    """Exchange an OAuth ``code`` for an access token.

    Returns the token dict (``access_token``, ``token_type``, ``scope``).
    Raises :class:`GitHubError` on failure.
    """
    payload = {
        "client_id": get_oauth_client_id(),
        "client_secret": get_oauth_client_secret(),
        "code": code,
        "redirect_uri": redirect_uri,
    }
    headers = {"Accept": "application/json", "User-Agent": _USER_AGENT}
    try:
        async with httpx.AsyncClient(timeout=_DEFAULT_TIMEOUT, verify=shared_ssl_context()) as client:
            resp = await client.post(_OAUTH_TOKEN_URL, json=payload, headers=headers)
    except httpx.RequestError as exc:
        raise _transport_error("during the OAuth exchange", exc) from exc
    if resp.status_code != 200:
        raise GitHubError(resp.status_code, f"OAuth token exchange failed: HTTP {resp.status_code}")
    data = resp.json()
    if data.get("error"):
        raise GitHubError(400, f"OAuth error: {data.get('error_description') or data['error']}")
    return data


def store_oauth_token(token_data: dict[str, Any]) -> None:
    """Persist the OAuth access token to ConfigStore (never to .env), in the
    space this work is bound to."""
    access_token = token_data.get("access_token", "")
    if not access_token:
        return
    rows = [
        (github_key("connectors.github.oauth_token"), access_token, "connectors"),
        (github_key("connectors.github.oauth_scope"), token_data.get("scope", ""), "connectors"),
        (github_key("connectors.github.oauth_token_type"), token_data.get("token_type", ""), "connectors"),
    ]
    try:
        from kazma_core.config_store import get_config_store

        get_config_store().batch_set(rows)
    except Exception:
        logger.exception("[github] failed to persist OAuth token")


def forget_github_keys(keys: list[str]) -> None:
    """Delete each settings key of a GitHub sign-in, and every copy the vault
    keeps of it. Raises when one cannot be deleted.

    The GitHub names are not install-scoped, so the settings store's delete
    removes the vault copy of the request's scope only and leaves an
    encrypted copy in any other -- live keeps two of
    ``cfg:connectors.github.oauth_token`` (a global row and a ``default``
    one). Every copy goes: a name of another space (``tenant.<space>.``) is
    that space's alone, and the owner's bare names hold only the owner's
    sign-in (other spaces never write them). *keys* are already the space's
    (``github_key``) or the owner's space's own (the GitHub App's).
    """
    from kazma_core.config_store import get_config_store, is_sensitive_config_key
    from kazma_core.security.vault import CONFIG_SECRET_PREFIX, get_vault

    store = get_config_store()
    vault = get_vault()
    if vault is None and os.environ.get("KAZMA_VAULT_KEY"):
        # A vault this install has but could not open now: its copies stay.
        raise RuntimeError("the vault could not be opened")
    for key in keys:
        store.delete(key)
        if vault is not None and is_sensitive_config_key(key):
            vault.delete(f"{CONFIG_SECRET_PREFIX}{key}", every_scope=True)


def clear_oauth_token() -> None:
    """Remove the stored OAuth token (disconnect) of the space this work is
    bound to, every copy of it (:func:`forget_github_keys`). Deleted, never
    written empty: the settings store refuses to blank a stored secret, so
    the empty write left the token in place (the bug X's Disconnect had,
    2026-11-17). Raises when it could not be deleted: it logged and went on,
    and Disconnect answered "disconnected" over a token still held."""
    forget_github_keys([github_key(key) for key in (
        "connectors.github.oauth_token", "connectors.github.oauth_scope", "connectors.github.oauth_token_type")])


def is_oauth_connected() -> bool:
    """True if the space this work is bound to holds an OAuth access token."""
    key = github_key("connectors.github.oauth_token")
    try:
        from kazma_core.config_store import get_config_store

        return bool(get_config_store().get(key, ""))
    except Exception:
        return False
