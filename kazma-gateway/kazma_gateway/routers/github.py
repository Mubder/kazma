"""GitHub integration router — Personal Access Token setup, repo stats, and Action workflows.

Endpoints:
  GET  /api/github/status  — fetch repo details (stars, forks, open issues, PRs) and Action status.
  POST /api/github/token   — save Personal Access Token securely.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from kazma_core.errors import described_error, refusal_message, safe_error, validation_error
from kazma_core.git_identity import BOT_ENABLED_KEY
from kazma_core.http_tls import shared_ssl_context
from kazma_core.security.url_credentials import mask_url_userinfo

logger = logging.getLogger(__name__)

__all__ = [
    "CloneRepoRequest",
    "TokenSaveRequest",
    "create_github_router",
    "parse_github_slug",
    "bind_github_token_to_process",
]

router = APIRouter(prefix="/api/github", tags=["github"])


class TokenSaveRequest(BaseModel):
    token: str


#: GitHub's own rules: an account is letters, digits and single hyphens (at
#: most 39); a repository is letters, digits, ``.``, ``-`` and ``_`` (at most
#: 100), never ``.`` or ``..``. Every ``/repos/{owner}/{repo}`` path the router
#: builds takes names that passed this (a remote URL a repository wrote, or a
#: request's ``full_name``): ``..`` reached other API paths with the owner's
#: token (SonarCloud review, 2026-11-16).
_GITHUB_OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")
_GITHUB_REPO = re.compile(r"[A-Za-z0-9._-]{1,100}")


def github_names_ok(owner: str, repo: str) -> bool:
    """True when *owner* and *repo* are names GitHub can hold."""
    return bool(_GITHUB_OWNER.fullmatch(owner or "") and _GITHUB_REPO.fullmatch(repo or "")
                and repo not in (".", ".."))


def parse_github_slug(url: str) -> tuple[str, str] | None:
    """Parse a GitHub remote URL (HTTPS, SSH, or authenticated) into an (owner, repo) tuple."""
    url = url.strip()
    if not url:
        return None
    pattern = r"github\.com[:/]([^/]+)/([^/\.]+?)(?:\.git)?$"
    match = re.search(pattern, url)
    if match:
        owner, repo = match.groups()
        return (owner, repo) if github_names_ok(owner, repo) else None
    return None


def _parse_git_remote(url: str) -> tuple[str, str]:
    """Return ``(scheme, host)`` for common git remote forms.

    Handles ``https://host/path``, ``ssh://git@host/path`` and the scp-like
    ``git@host:owner/repo.git`` syntax. Unknown forms return ``("", "")``.
    """
    u = (url or "").strip()
    if not u:
        return ("", "")
    if "://" in u:
        parts = urlsplit(u)
        try:
            host = parts.hostname or ""
        except ValueError:
            host = ""
        return (parts.scheme.lower(), host.lower())
    scp_like = re.match(r"^(?:[^@/]+@)?([A-Za-z0-9._-]+):(.+)$", u)
    if scp_like:
        return ("ssh", scp_like.group(1).lower())
    return ("", "")


def _clone_host_allowed(url: str) -> bool:
    """L1 gate: only github.com remotes may be cloned.

    Accepts ``https://github.com/*``, ``https://*.github.com/*`` and SSH
    forms aimed at the same hosts. ``KAZMA_CLONE_HOSTS`` (comma-separated
    hostnames) extends the allowlist for GitHub Enterprise-style servers.
    Everything else — ``http://``, ``file://``, arbitrary internal git
    servers — is refused before any subprocess runs.
    """
    scheme, host = _parse_git_remote(url)
    if not host:
        return False
    extra = {
        h.strip().lower()
        for h in os.environ.get("KAZMA_CLONE_HOSTS", "").split(",")
        if h.strip()
    }
    if host in extra:
        return True
    github_family = host == "github.com" or host.endswith(".github.com")
    return github_family and scheme in ("https", "ssh")


def _redact_token(text: str | None, secret: str | None) -> str:
    """Remove *secret* from stderr / user-visible output (audit H15)."""
    body = text or ""
    if secret and secret in body:
        body = body.replace(secret, "[redacted]")
    return body


#: The answer of a route that sets what only the owner's space keeps: the
#: GitHub App and the bot identity (Spaces S1-17 part c).
_OWNERS_SPACE_ONLY = "owners_space_only"


#: The process environment's GitHub values from before the first saved token
#: was bound in this process (None: nothing bound). Disconnect puts them back.
#: Live 2026-11-30: Disconnect deleted the saved token but its binding stayed,
#: so the deleted token was still sent, named as the .env one.
_ENV_BEFORE_SAVE: tuple[str, str] | None = None
#: The token this process bound last: Disconnect restores the values above
#: only while it is still the one in place (nothing else set the
#: environment since).
_ENV_BOUND: str = ""
_ENV_LOCK = threading.Lock()


def bind_github_token_to_process(token: str) -> None:
    """Bind GITHUB_TOKEN for this process only (the owner's space: the only
    caller binds there).

    Persistence is ConfigStore (vault-encrypts sensitive keys). Writing the
    raw PAT into ``.env`` left a plaintext secret on disk (audit B8). The
    values the environment had before the first binding are read through the
    one reader and kept for :func:`_unbind_github_token_from_process`.
    """
    from kazma_core.spaces.connected_accounts import owners_environment

    global _ENV_BEFORE_SAVE, _ENV_BOUND
    with _ENV_LOCK:
        if _ENV_BEFORE_SAVE is None or owners_environment("GITHUB_TOKEN") != _ENV_BOUND:
            _ENV_BEFORE_SAVE = (owners_environment("GITHUB_TOKEN"), owners_environment("GITHUB_PAT"))
        os.environ["GITHUB_TOKEN"] = token
        os.environ["GITHUB_PAT"] = token
        _ENV_BOUND = token


def _unbind_github_token_from_process() -> None:
    """Put the environment back as it was before a saved token was bound:
    the token Kazma started with (its .env or the system), or empty. Nothing
    when no token was bound in this process, or when the environment no
    longer holds the token bound here (something else set it since: that
    value is left alone)."""
    from kazma_core.spaces.connected_accounts import owners_environment

    global _ENV_BEFORE_SAVE, _ENV_BOUND
    with _ENV_LOCK:
        before, bound = _ENV_BEFORE_SAVE, _ENV_BOUND
        _ENV_BEFORE_SAVE, _ENV_BOUND = None, ""
        if before is None or not bound or owners_environment("GITHUB_TOKEN") != bound:
            return
        token_before, pat_before = before
        os.environ["GITHUB_TOKEN"] = token_before
        os.environ["GITHUB_PAT"] = pat_before


class AppConfigSaveRequest(BaseModel):
    app_id: str
    app_installation_id: str
    app_slug: str = ""
    app_private_key: str = ""
    app_private_key_path: str = ""


@router.post("/token")
async def save_token(body: TokenSaveRequest) -> JSONResponse:
    """Save the GitHub PAT to the vault-backed ConfigStore and bind it for this process.

    Nothing is written to ``.env``: a raw PAT on disk was audit B8. The binding
    is process-local and does not survive a restart; ConfigStore is the store
    of record. The token is the space's (Spaces S1-17 part c): another space's
    is kept under its own key, and only the owner's space binds the process
    environment, which every space's work could read.
    """
    from kazma_gateway.routers.github_client import in_the_owners_space, github_key

    token = body.token.strip()
    if not token:
        raise HTTPException(status_code=422, detail="Token must not be empty.")

    # Save to SQLite ConfigStore
    key = github_key("connectors.github.token")
    try:
        from kazma_core.config_store import get_config_store
        await asyncio.to_thread(
            get_config_store().set, key, token, category="connectors",
        )
    except Exception as exc:
        logger.error("[github/token] Failed to write to ConfigStore: %s", exc)
        raise HTTPException(status_code=500, detail="Failed to save token to database.") from exc

    if in_the_owners_space():
        bind_github_token_to_process(token)

    return JSONResponse({"status": "ok", "message": "GitHub token saved to the vault-backed ConfigStore."})


@router.post("/app/config")
async def save_app_config(body: AppConfigSaveRequest) -> JSONResponse:
    """Save GitHub App credentials to ConfigStore. The GitHub App is the
    owner's space's (Spaces S1-17 part c, N26): its installation token acts on
    the owner's repositories, so another space connects its own account with
    a token or Sign in with GitHub instead."""
    from kazma_gateway.routers.github_client import in_the_owners_space

    if not await asyncio.to_thread(in_the_owners_space):
        return JSONResponse(
            {"ok": False, "code": _OWNERS_SPACE_ONLY,
             "error": "The GitHub App belongs to the owner's own space. Connect this space's own "
                      "GitHub account with a token or Sign in with GitHub."},
            status_code=409,
        )
    app_id = body.app_id.strip()
    app_inst = body.app_installation_id.strip()
    if not app_id or not app_inst:
        raise HTTPException(status_code=422, detail="app_id and app_installation_id are required.")

    try:
        from kazma_core.config_store import get_config_store
        await asyncio.to_thread(get_config_store().batch_set, [
            ("connectors.github.app_id", app_id, "connectors"),
            ("connectors.github.app_installation_id", app_inst, "connectors"),
            ("connectors.github.app_slug", body.app_slug.strip(), "connectors"),
            ("connectors.github.app_private_key", body.app_private_key.strip(), "connectors"),
            ("connectors.github.app_private_key_path", body.app_private_key_path.strip(), "connectors"),
            (BOT_ENABLED_KEY, True, "git"),
        ])
        return JSONResponse({"status": "ok", "message": "GitHub App credentials configured successfully."})
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=described_error("Failed to save GitHub App configuration", exc),
        ) from exc



#: One status per repository and token, shared by every open tab. The
#: workspace page polls every 10 s and a status is three GitHub API calls: one
#: open tab spent ~2,000 calls an hour of GitHub's 5,000 (2026-09-26). A
#: status card 30 s old is still a live one.
_STATUS_TTL_S = 30.0
_status_cache: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}
_status_inflight: dict[tuple[str, str, str], asyncio.Future] = {}


def _workspace_cwd() -> str:
    """The active workspace's root -- the folder the agent's tools work in
    (``resolve_active_root``, AGENTS.md §10A), never the server's CWD. Store
    reads: call it via to_thread."""
    from kazma_core.workspace.binding import resolve_active_root

    return str(resolve_active_root())


def _token_state() -> tuple[str, bool]:
    """(token, oauth_connected). Vault and ConfigStore reads: via to_thread."""
    from kazma_gateway.routers.github_client import get_github_token, is_oauth_connected

    return get_github_token() or "", bool(is_oauth_connected())


def _status_key(owner: str, repo: str, token: str) -> tuple[str, str, str]:
    fingerprint = hashlib.sha256(token.encode()).hexdigest()[:16] if token else ""
    return owner.lower(), repo.lower(), fingerprint


async def _status_once(key: tuple[str, str, str], fetch: Any) -> dict[str, Any]:
    """The status for *key* from the cache, else fetched -- once at a time:
    tabs that ask while a fetch is running await the same task. A client that
    goes away does not cancel the fetch the others are waiting on (shield)."""
    hit = _status_cache.get(key)
    if hit is not None and time.monotonic() - hit[0] < _STATUS_TTL_S:
        return hit[1]
    task = _status_inflight.get(key)
    if task is None or task.done():
        task = asyncio.ensure_future(fetch())
        _status_inflight[key] = task
        # Added before any waiter's callback, so the cache is filled before
        # the first waiter resumes.
        task.add_done_callback(lambda done, k=key: _status_settled(k, done))
    return await asyncio.shield(task)


def _status_settled(key: tuple[str, str, str], task: asyncio.Future) -> None:
    """Cache a fetch that succeeded; a failed one is only forgotten."""
    if _status_inflight.get(key) is task:
        del _status_inflight[key]
    if task.cancelled() or task.exception() is not None:  # exception(): retrieved
        return
    now = time.monotonic()
    for stale in [k for k, (at, _) in _status_cache.items() if now - at >= _STATUS_TTL_S]:
        del _status_cache[stale]
    _status_cache[key] = (now, task.result())


@router.get("/status")
async def github_status() -> JSONResponse:
    """Fetch live GitHub repository details, stats, and workflows."""
    # 1. Resolve workspace path (store reads, off the loop).
    cwd = await asyncio.to_thread(_workspace_cwd)

    # 2. Check if git repository and get remote URL
    git_dir = Path(cwd) / ".git"
    if not git_dir.exists():
        # ``code`` lets the page say it in its own language (2026-09-28).
        return JSONResponse({
            "is_github": False,
            "code": "not_git_repo",
            "error": "Workspace is not a Git repository."
        })

    # Run git config remote.origin.url — in a worker thread, since a git
    # invocation on a cold/networked filesystem can block for seconds and this
    # handler shares the loop with every SSE and WebSocket stream (audit F-06).
    try:
        # git's hardened read (safety/git_read): a workspace Kazma's
        # Low-integrity tools may have written runs no program of its own.
        from kazma_core.safety.git_read import run_read

        code, out, _err = await asyncio.to_thread(
            run_read, ["config", "--get", "remote.origin.url"], cwd, timeout=5,
        )
        remote_url = out.strip() if code == 0 else ""
    except Exception as exc:
        logger.error("[github/status] Failed to fetch remote origin: %s", exc)
        remote_url = ""

    if not remote_url:
        return JSONResponse({
            "is_github": False,
            "error": "No remote origin URL configured for this repository."
        })

    slug_info = parse_github_slug(remote_url)
    if not slug_info:
        # A remote the repository wrote may carry a password or a token in
        # its address; it is shown without either (2026-12: a remote that
        # failed the GitHub pattern was echoed whole).
        shown = mask_url_userinfo(remote_url)
        return JSONResponse({
            "is_github": False,
            "remote_url": shown,
            "error": f"Failed to parse GitHub owner/repo from remote URL: {shown}"
        })

    owner, repo = slug_info

    # 3. Shared token resolution (OAuth → PAT ConfigStore → env).
    # Must match GitHubClient / get_github_token() — the old path only read
    # connectors.github.token and ignored OAuth, which caused "Token Missing"
    # + unauthenticated 60/hr rate limits while the user was OAuth-connected.
    token, oauth_connected = await asyncio.to_thread(_token_state)

    payload = await _status_once(
        _status_key(owner, repo, token),
        lambda: _fetch_status(owner, repo, token, oauth_connected),
    )
    return JSONResponse(payload)


async def _fetch_status(
    owner: str, repo: str, token: str, oauth_connected: bool
) -> dict[str, Any]:
    """Repository details, open PRs and the latest workflow run, from GitHub."""
    # 4. Fetch details from GitHub API
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "Kazma-Agent-Framework",
    }
    if token:
        # Bearer works for OAuth + classic/fine-grained PATs.
        headers["Authorization"] = f"Bearer {token}"

    api_url = f"https://api.github.com/repos/{owner}/{repo}"
    pulls_url = f"https://api.github.com/repos/{owner}/{repo}/pulls?state=open&per_page=1"
    workflows_url = f"https://api.github.com/repos/{owner}/{repo}/actions/runs?per_page=1"

    def _base_payload(**extra: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "is_github": True,
            "owner": owner,
            "repo": repo,
            "has_token": bool(token),
            "oauth_connected": oauth_connected,
        }
        payload.update(extra)
        return payload

    async with httpx.AsyncClient(timeout=10.0, verify=shared_ssl_context()) as client:
        try:
            # Fetch repo metadata
            repo_resp = await client.get(api_url, headers=headers)
            if repo_resp.status_code == 401:
                return _base_payload(
                    token_valid=False,
                    error="Invalid GitHub Token (401 Unauthorized).",
                )
            elif repo_resp.status_code == 403:
                # Check rate limit
                rate_limit_remaining = repo_resp.headers.get("X-RateLimit-Remaining", "")
                if rate_limit_remaining == "0":
                    return _base_payload(
                        token_valid=bool(token),
                        rate_limited=True,
                        error=(
                            "GitHub API rate limit exceeded."
                            if token
                            else "GitHub API rate limit exceeded (unauthenticated 60/hr). "
                            "Connect GitHub OAuth or save a Personal Access Token."
                        ),
                    )
                return _base_payload(
                    token_valid=bool(token),
                    error="Access Forbidden (403). For private repositories, ensure your token has the correct scopes.",
                )
            elif repo_resp.status_code == 404:
                return _base_payload(
                    token_valid=bool(token),
                    error=(
                        "Repository not found (404). It may be private — configure a token with access, "
                        "or the remote owner/repo may be wrong."
                        if not token
                        else "Repository not found (404). Check remote URL and token scopes."
                    ),
                )
            elif repo_resp.status_code != 200:
                return _base_payload(
                    token_valid=bool(token),
                    error=f"Failed to retrieve repository details. HTTP {repo_resp.status_code}",
                )

            repo_data = repo_resp.json()

            # Open PRs and the latest workflow run are independent: one round
            # trip for both, not one after the other.
            pulls_resp, workflows_resp = await asyncio.gather(
                client.get(pulls_url, headers=headers),
                client.get(workflows_url, headers=headers),
            )
            open_prs_count = 0
            if pulls_resp.status_code == 200:
                link_header = pulls_resp.headers.get("Link", "")
                last_match = re.search(r"page=(\d+)>;\s*rel=\"last\"", link_header) if link_header else None
                open_prs_count = int(last_match.group(1)) if last_match else len(pulls_resp.json())

            latest_run = None
            if workflows_resp.status_code == 200:
                runs = workflows_resp.json().get("workflow_runs", [])
                if runs:
                    r = runs[0]
                    latest_run = {
                        "name": r.get("name", "Workflow"),
                        "status": r.get("status", ""),
                        "conclusion": r.get("conclusion", ""),
                        "html_url": r.get("html_url", ""),
                        "event": r.get("event", ""),
                        "branch": r.get("head_branch", ""),
                        "id": r.get("id", ""),
                    }

            # Subtract PRs from open_issues because GitHub api includes PRs in open_issues_count
            raw_issues = repo_data.get("open_issues_count", 0)
            net_issues = max(0, raw_issues - open_prs_count)

            return _base_payload(
                token_valid=True,
                private=repo_data.get("private", False),
                stars=repo_data.get("stargazers_count", 0),
                forks=repo_data.get("forks_count", 0),
                open_issues=net_issues,
                open_prs=open_prs_count,
                description=repo_data.get("description", ""),
                html_url=repo_data.get("html_url", ""),
                latest_workflow=latest_run,
            )

        except httpx.RequestError as exc:
            logger.error("[github/status] Connection error: %s", exc)
            return _base_payload(error="Failed to reach GitHub API.")


# ── OAuth flow (read-only integration) ────────────────────────────────
#
# The user clicks "Connect GitHub" → the page POSTs /oauth/start and goes to
# the GitHub URL it answers, in the same tab → the user authorizes → GitHub
# sends the browser to /oauth/callback → Kazma takes the attempt, exchanges
# the code for a token, stores it in ConfigStore only, and sends the browser
# back to the page it started from.


def _oauth_redirect_uri(request: Request) -> str:
    """Build the callback URL from operator-controlled config only.

    Prefer ``KAZMA_PUBLIC_URL`` (audit M4) so Host-header spoofing cannot
    redirect the OAuth callback to an attacker-controlled host.

    Production (``KAZMA_PRODUCTION=1``) **requires** ``KAZMA_PUBLIC_URL``.
    Dev fallback uses ``KAZMA_HOST``/``KAZMA_PORT`` only — never the request
    ``Host`` / ``X-Forwarded-*`` headers (same posture as email OAuth).
    """
    import os

    public = (os.environ.get("KAZMA_PUBLIC_URL") or "").strip().rstrip("/")
    if public:
        return f"{public}/api/github/oauth/callback"

    from kazma_core.security.boot_guard import env_flag

    prod = env_flag("KAZMA_PRODUCTION")
    if prod:
        raise ValueError(
            "KAZMA_PUBLIC_URL is required for GitHub OAuth when "
            "KAZMA_PRODUCTION=1 (refusing Host-header redirect construction)"
        )

    # Dev / loopback only — env config, not client Host
    host = (os.environ.get("KAZMA_HOST") or "").strip() or "127.0.0.1"
    if host in ("0.0.0.0", "::", "[::]"):
        host = "127.0.0.1"
    from kazma_core.server_port import server_port

    return f"http://{host}:{server_port()}/api/github/oauth/callback"


@router.get("/oauth/status")
def oauth_status() -> JSONResponse:
    """Report whether the OAuth App is configured and which token is in use.

    ``connected`` stays the OAuth sign-in. ``has_token`` is true when any
    token is in use. ``source`` is :func:`github_token_source` (``oauth``,
    ``pat``, ``app``, ``environment``, or empty): the answer never carries
    the token.
    """
    from kazma_gateway.routers.github_client import (
        github_token_source,
        is_oauth_connected,
        oauth_configured,
    )

    source = github_token_source()
    return JSONResponse({
        "configured": oauth_configured(),
        "connected": is_oauth_connected(),
        "has_token": bool(source),
        "source": source,
    })


class _OAuthStartRequest(BaseModel):
    #: The Kazma page to come back to (a path on this server; anything else
    #: is the Workspace page, ``oauth_attempts.safe_return_path``).
    return_to: str = ""


#: Where the sign-in comes back to when the start named nowhere usable.
_DEFAULT_RETURN = "/workspace"


@router.post("/oauth/start", response_model=None)
async def oauth_start(request: Request, body: _OAuthStartRequest | None = None) -> JSONResponse:
    """Start a GitHub sign-in from Kazma's own page (2026-11-11).

    It was a GET that wrote ONE install-wide state (``connectors.github.
    oauth_state``) compared with ``!=``: a second start replaced the first, a
    link on any page could start one, and the state was good in any browser.
    Now each start is an attempt of its own (``oauth_attempts``: ten minutes,
    bounded, bound to this browser by a cookie, taken once at the callback),
    and the answer is the GitHub URL, which the page opens in the SAME tab --
    the callback sends the browser back to *return_to* (no popup, no
    ``window.opener``).
    """
    from kazma_core.security.oauth_attempts import begin, safe_return_path

    from kazma_gateway.routers.github_client import build_authorize_url, oauth_configured

    if not oauth_configured():
        return JSONResponse(
            {
                "ok": False,
                "code": "not_configured",
                "setup_url": "/api/github/oauth/setup",
                "error": "GitHub OAuth App is not configured",
                "hint": "Set GITHUB_OAUTH_CLIENT_ID and GITHUB_OAUTH_CLIENT_SECRET in .env, "
                "or paste a Personal Access Token on the Workspace page.",
            },
            status_code=503,
        )
    try:
        redirect_uri = _oauth_redirect_uri(request)
    except ValueError as exc:
        logger.warning("[github/oauth] redirect URI refused: %s", exc)
        return JSONResponse(
            {
                "ok": False,
                "code": "public_url_required",
                "error": validation_error(exc),
                "hint": "Set KAZMA_PUBLIC_URL=https://your.public.host before OAuth.",
            },
            status_code=503,
        )
    return_to = safe_return_path(body.return_to if body else "", default=_DEFAULT_RETURN)

    def _start() -> dict[str, Any]:
        # A settings write (the attempt): in the thread answer_start runs it in.
        state = begin("github", redirect_uri=redirect_uri, return_to=return_to)
        return {
            "ok": True,
            "authorize_url": build_authorize_url(state=state, redirect_uri=redirect_uri),
            "state": state,
        }

    from kazma_ui.oauth_sign_in import answer_start

    logger.info("[github/oauth] starting a GitHub sign-in (redirect_uri=%s)", redirect_uri)
    return await answer_start(request, callback_url=redirect_uri, start=_start)


def _back_to(return_to: str, outcome: str, reason: str = "") -> str:
    """The page the sign-in started from, with its outcome for the page to
    say (``workspace.gh_oauth_*``): a code, never GitHub's own text."""
    from urllib.parse import quote

    from kazma_core.security.oauth_attempts import safe_return_path

    path = safe_return_path(return_to, default=_DEFAULT_RETURN)
    sep = "&" if "?" in path else "?"
    tail = f"&github_oauth_reason={quote(reason)}" if reason else ""
    return f"{path}{sep}github_oauth={outcome}{tail}"


@router.get("/oauth/callback", response_model=None)
async def oauth_callback(request: Request) -> RedirectResponse:
    """GitHub sends the browser back here: take the attempt, exchange the
    code, and send the browser back to the page that started the sign-in."""
    from kazma_core.security.oauth_attempts import AttemptRefused

    from kazma_gateway.routers.github_client import (
        exchange_code_for_token,
        store_oauth_token,
        GitHubError,
    )
    from kazma_ui.oauth_sign_in import attempt_scope, forget_binding, take_attempt

    code = request.query_params.get("code", "")
    state = request.query_params.get("state", "")
    error = request.query_params.get("error", "")

    def _answer(outcome: str, reason: str = "", attempt: dict[str, Any] | None = None) -> RedirectResponse:
        response = RedirectResponse(
            _back_to(str((attempt or {}).get("return_to") or ""), outcome, reason), status_code=302
        )
        return forget_binding(response, request, state, attempt)  # type: ignore[return-value]

    # The attempt goes first, whatever GitHub answered: a state is good once.
    # The sign-in finishes in the space it started in (Spaces S1-17 part c):
    # GitHub's redirect names no space, and this route is open before sign-in.
    try:
        attempt = await take_attempt(request, state, providers=("github",))
        in_its_space = await asyncio.to_thread(attempt_scope, attempt)
    except AttemptRefused as exc:
        # Never the state itself: the log is readable by the agent's log tool
        # (AUD-024). The reason says enough (another browser, used, expired).
        logger.warning("[github/oauth] callback refused: %s", exc.reason)
        return _answer("error", exc.reason)

    # GitHub surfaces user-denial / errors as query params on the callback.
    if error:
        logger.warning("[github/oauth] authorization denied by GitHub")
        return _answer("error", "denied", attempt)
    if not code:
        return _answer("error", "no_code", attempt)

    redirect_uri = str(attempt.get("redirect_uri") or "") or _oauth_redirect_uri(request)
    try:
        token_data = await exchange_code_for_token(code=code, redirect_uri=redirect_uri)
    except GitHubError as exc:
        from kazma_core.errors import redact_secrets

        # GitHub's own words go to the log only: the page says a code (FA-130).
        logger.error("[github/oauth] token exchange failed: %s", redact_secrets(exc.message)[:200])
        return _answer("error", "exchange_failed", attempt)
    except Exception as exc:
        logger.error("[github/oauth] unexpected error during token exchange (%s)", type(exc).__name__)
        return _answer("error", "exchange_failed", attempt)

    with in_its_space:
        await asyncio.to_thread(store_oauth_token, token_data)
    logger.info("[github/oauth] successfully connected (scope=%s)", token_data.get("scope", ""))
    return _answer("ok", "", attempt)


@router.get("/oauth/setup", response_model=None)
def oauth_setup(request: Request) -> Any:
    """How to create the GitHub OAuth App, for an install that has none: the
    Workspace page opens it when the owner asks for the guide."""
    return _oauth_setup_page(request)


@router.post("/oauth/revoke")
async def oauth_revoke() -> JSONResponse:
    """Disconnect: clear the space's GitHub credentials (OAuth, PAT) and, in
    the owner's space, the GitHub App's saved keys (Spaces S1-17 part c) --
    every copy the vault keeps (``forget_github_keys``). A delete that fails
    answers that it failed, never "disconnected" (the review of S1-17c: the
    failure was logged and the page told it was disconnected).

    The process environment and an App that still mints are not something
    this route can remove. The answer names whatever source is still in use
    (``remaining_source``) and ``has_token`` true when one is: never
    "connected false, no token" over a token the next request still sends.
    """
    from kazma_gateway.routers.github_client import (
        clear_oauth_token,
        forget_github_keys,
        github_key,
        github_token_source,
        in_the_owners_space,
    )

    def _clear() -> dict[str, Any]:
        # Deleted, never written empty: the settings store refuses to blank a
        # stored secret, and the empty batch left the token and the App's key
        # in place (S1-17 part c; X's Disconnect had the same bug).
        clear_oauth_token()
        keys = [github_key("connectors.github.token")]
        owners = in_the_owners_space()
        if owners:
            keys += ["connectors.github.app_id", "connectors.github.app_installation_id",
                     "connectors.github.app_slug", "connectors.github.app_private_key",
                     "connectors.github.app_private_key_path"]
        forget_github_keys(keys)
        if owners:
            from kazma_core.config_store import get_config_store

            # The saved token was also bound to this process (save_token):
            # the environment goes back to what Kazma started with, right
            # after the deletes and before any other write that could fail.
            _unbind_github_token_from_process()
            get_config_store().set(BOT_ENABLED_KEY, False, category="git")
        # Read after the deletes, in this same thread. ``connected`` is false
        # because this runs only when the deletes raised nothing, so the saved
        # sign-in is gone. What can remain is named, never returned.
        source = github_token_source()
        return {
            "status": "ok",
            "connected": False,
            "has_token": bool(source),
            "remaining_source": source,
        }

    try:
        cleared = await asyncio.to_thread(_clear)
    except Exception as exc:
        logger.error("[github/oauth] GitHub was not disconnected (%s)", type(exc).__name__)
        return JSONResponse(
            {"ok": False, "code": "disconnect_failed", "connected": None,
             "error": described_error("GitHub was not disconnected", exc)},
            status_code=503,
        )

    if cleared["remaining_source"]:
        logger.info(
            "[github/oauth] saved GitHub sign-in removed; still using %s",
            cleared["remaining_source"],
        )
    else:
        logger.info("[github/oauth] GitHub credentials cleared (disconnected)")
    return JSONResponse(cleared)



def _oauth_setup_page(request: Request) -> HTMLResponseType:
    """HTML guide when OAuth App env vars are missing (browser-friendly)."""
    from fastapi.responses import HTMLResponse

    # Display-only callback hint — never trust Host for the real redirect URI.
    try:
        callback = _oauth_redirect_uri(request)
    except ValueError:
        import os as _os_disp

        public = (_os_disp.environ.get("KAZMA_PUBLIC_URL") or "").strip().rstrip("/")
        callback = (
            f"{public}/api/github/oauth/callback"
            if public
            else "https://YOUR_PUBLIC_HOST/api/github/oauth/callback"
        )
    from urllib.parse import urlparse

    _cb = urlparse(callback)
    scheme = _cb.scheme or "https"
    host = _cb.netloc or "YOUR_PUBLIC_HOST"
    html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>GitHub OAuth setup</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #0f1117; color: #e5e7eb;
         display: flex; align-items: center; justify-content: center; min-height: 100vh; margin: 0; padding: 24px; }}
  .card {{ padding: 28px 32px; border-radius: 12px; background: #1a1d27; border: 1px solid #2a2f3e;
           max-width: 560px; line-height: 1.5; }}
  h1 {{ font-size: 1.15rem; margin: 0 0 12px; color: #fbbf24; }}
  code {{ background: #0f1117; padding: 2px 6px; border-radius: 4px; font-size: 0.85rem; color: #67e8f9; }}
  ol {{ margin: 12px 0; padding-left: 1.25rem; color: #cbd5e1; font-size: 0.9rem; }}
  li {{ margin-bottom: 8px; }}
  .cb {{ display: block; margin: 10px 0 16px; padding: 10px 12px; background: #0f1117;
         border: 1px solid #2a2f3e; border-radius: 8px; word-break: break-all; font-family: ui-monospace, monospace;
         font-size: 0.8rem; color: #a5f3fc; }}
  a.btn {{ display: inline-block; margin-top: 8px; margin-right: 8px; padding: 8px 14px; border-radius: 8px;
           background: #22d3ee; color: #0a0f14; font-weight: 600; text-decoration: none; font-size: 0.88rem; }}
  a.btn2 {{ background: transparent; color: #94a3b8; border: 1px solid #334155; }}
  .alt {{ margin-top: 18px; padding-top: 14px; border-top: 1px solid #2a2f3e; font-size: 0.88rem; color: #94a3b8; }}
</style></head>
<body><div class="card">
  <h1>GitHub OAuth App is not configured</h1>
  <p style="margin:0 0 8px;font-size:0.9rem;color:#cbd5e1">
    Create a free GitHub OAuth App, put the credentials in <code>.env</code>, restart Kazma, then try again.
  </p>
  <ol>
    <li>Open <a href="https://github.com/settings/developers" style="color:#67e8f9" target="_blank" rel="noopener">GitHub → Developer settings → OAuth Apps</a> → <strong>New OAuth App</strong>.</li>
    <li>Application name: <code>Kazma</code> (any name).</li>
    <li>Homepage URL: <code>{scheme}://{host}/</code></li>
    <li><strong>Authorization callback URL</strong> (must match exactly):</li>
  </ol>
  <code class="cb">{callback}</code>
  <ol start="5">
    <li>Create the app → copy <strong>Client ID</strong>.</li>
    <li>Generate a new <strong>Client secret</strong> and copy it.</li>
    <li>Add to your Kazma <code>.env</code> file:</li>
  </ol>
  <code class="cb">GITHUB_OAUTH_CLIENT_ID=Iv1.xxxxxxxx<br>GITHUB_OAUTH_CLIENT_SECRET=xxxxxxxxxxxxxxxx</code>
  <ol start="8">
    <li>Restart the Kazma server, then click <strong>Connect GitHub</strong> again.</li>
  </ol>
  <div class="alt">
    <strong>Faster alternative:</strong> on the Workspace page use a
    <a href="https://github.com/settings/tokens" style="color:#67e8f9" target="_blank" rel="noopener">Personal Access Token</a>
    (classic, scopes <code>repo</code> and <code>user:follow</code>) via the PAT field — no OAuth App required.
  </div>
  <a class="btn" href="/workspace">Back to Workspace</a>
  <a class="btn btn2" href="https://github.com/settings/developers" target="_blank" rel="noopener">Open GitHub OAuth Apps</a>
</div></body></html>"""
    return HTMLResponse(html)


# Type alias for readability (HTMLResponse imported lazily above).
HTMLResponseType = Any


# ── Read-only GitHub data endpoints ───────────────────────────────────
#
# All GET, all read-only. They resolve the active workspace's repo and
# use the shared GitHubClient. Each returns a JSONResponse; failures are
# surfaced as {"error": ..., "rate_limited": ...} with HTTP 200 so the
# frontend can render them inline (matching the existing /status style).


async def _resolve_owner_repo() -> tuple[str, str] | JSONResponse:
    """Resolve (owner, repo) for the active workspace, or an error response."""
    from kazma_gateway.routers.github_client import resolve_repo

    # A workspace-store read and a git subprocess: off the loop.
    slug = await asyncio.to_thread(resolve_repo)
    if not slug:
        return JSONResponse({"error": "Workspace is not a GitHub repository (no GitHub remote found)."}, status_code=200)
    return slug


def _gh_error_response(exc: Exception) -> JSONResponse:
    """Map a GitHubError (or any error) to an inline JSONResponse."""
    rate_limited = getattr(exc, "rate_limited", False)
    reset = getattr(exc, "rate_limit_reset", None)
    return JSONResponse({
        "error": safe_error(exc),
        "rate_limited": rate_limited,
        "rate_limit_reset": reset,
    }, status_code=200)


@router.get("/pulls")
async def list_pulls(state: str = "open", limit: int = 20) -> JSONResponse:
    """Open/closed PRs with author, branch, draft + mergeable state."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    limit = max(1, min(limit, 100))
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            pulls = await gh.get(
                f"/repos/{owner}/{repo}/pulls",
                params={"state": state, "per_page": limit, "sort": "updated", "direction": "desc"},
            )
        items = [
            {
                "number": p.get("number"),
                "title": p.get("title"),
                "state": p.get("state"),
                "draft": p.get("draft", False),
                "author": (p.get("user") or {}).get("login", ""),
                "head": (p.get("head") or {}).get("ref", ""),
                "base": (p.get("base") or {}).get("ref", ""),
                "html_url": p.get("html_url"),
                "updated_at": p.get("updated_at"),
            }
            for p in (pulls or [])
        ]
        return JSONResponse({"pulls": items, "count": len(items)})
    except Exception as exc:
        logger.warning("[github/pulls] failed: %s", exc)
        return _gh_error_response(exc)


@router.get("/pulls/{number}")
async def get_pull(number: int) -> JSONResponse:
    """Single PR detail: metadata, files, plus head-commit checks via GraphQL."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            pr = await gh.get(f"/repos/{owner}/{repo}/pulls/{number}")
            if not pr:
                return JSONResponse({"error": f"PR #{number} not found."})
            # Reviews + checks (best-effort GraphQL; fall back to REST).
            reviews: list[dict[str, Any]] = []
            try:
                raw_reviews = await gh.get(f"/repos/{owner}/{repo}/pulls/{number}/reviews", params={"per_page": 30})
                reviews = [
                    {"user": (r.get("user") or {}).get("login", ""), "state": r.get("state"), "body": r.get("body", "")}
                    for r in (raw_reviews or [])
                ]
            except Exception:
                pass
        result = {
            "number": pr.get("number"),
            "title": pr.get("title"),
            "state": pr.get("state"),
            "draft": pr.get("draft", False),
            "merged": pr.get("merged", False),
            "mergeable_state": pr.get("mergeable_state"),
            "author": (pr.get("user") or {}).get("login", ""),
            "head": (pr.get("head") or {}).get("ref", ""),
            "base": (pr.get("base") or {}).get("ref", ""),
            "body": pr.get("body", ""),
            "html_url": pr.get("html_url"),
            "additions": pr.get("additions", 0),
            "deletions": pr.get("deletions", 0),
            "changed_files": pr.get("changed_files", 0),
            "commits": pr.get("commits", 0),
            "created_at": pr.get("created_at"),
            "updated_at": pr.get("updated_at"),
            "reviews": reviews,
        }
        return JSONResponse(result)
    except Exception as exc:
        logger.warning("[github/pulls/%s] failed: %s", number, exc)
        return _gh_error_response(exc)


class MergePRRequest(BaseModel):
    commit_title: str | None = None
    merge_method: str = "squash"


@router.put("/pulls/{number}/merge")
async def merge_pull(number: int, body: MergePRRequest) -> JSONResponse:
    """Merge an open Pull Request."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo

    payload: dict[str, Any] = {"merge_method": body.merge_method}
    if body.commit_title:
        payload["commit_title"] = body.commit_title

    try:
        async with (await GitHubClient.of_this_space()) as gh:
            res = await gh.put(f"/repos/{owner}/{repo}/pulls/{number}/merge", json=payload)
        return JSONResponse(res)
    except Exception as exc:
        logger.warning("[github/pulls/%s/merge] failed: %s", number, exc)
        return _gh_error_response(exc)


class CreateIssueRequest(BaseModel):
    title: str
    body: str = ""
    labels: list[str] = []


@router.post("/issues")
async def create_issue(body: CreateIssueRequest) -> JSONResponse:
    """Create a new Issue on GitHub."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo

    payload: dict[str, Any] = {"title": body.title, "body": body.body}
    if body.labels:
        payload["labels"] = body.labels

    try:
        async with (await GitHubClient.of_this_space()) as gh:
            res = await gh.post(f"/repos/{owner}/{repo}/issues", json=payload)
        return JSONResponse(res)
    except Exception as exc:
        logger.warning("[github/issues] create failed: %s", exc)
        return _gh_error_response(exc)


@router.get("/issues")
async def list_issues(state: str = "open", limit: int = 30) -> JSONResponse:
    """Open/closed issues (PRs excluded via the issues API's pull_request filter)."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    limit = max(1, min(limit, 100))
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            raw = await gh.get(
                f"/repos/{owner}/{repo}/issues",
                params={"state": state, "per_page": limit, "sort": "updated", "direction": "desc"},
            )
        # The issues API includes PRs; filter them out.
        items = [
            {
                "number": i.get("number"),
                "title": i.get("title"),
                "state": i.get("state"),
                "author": (i.get("user") or {}).get("login", ""),
                "labels": [l.get("name") for l in (i.get("labels") or [])],
                "comments": i.get("comments", 0),
                "html_url": i.get("html_url"),
                "updated_at": i.get("updated_at"),
            }
            for i in (raw or [])
            if "pull_request" not in i
        ]
        return JSONResponse({"issues": items, "count": len(items)})
    except Exception as exc:
        logger.warning("[github/issues] failed: %s", exc)
        return _gh_error_response(exc)


@router.get("/commits")
async def list_commits(limit: int = 20) -> JSONResponse:
    """Recent commits: sha, message, author, date."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    limit = max(1, min(limit, 100))
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            raw = await gh.get(f"/repos/{owner}/{repo}/commits", params={"per_page": limit})
        items = [
            {
                "sha": c.get("sha", "")[:7],
                "full_sha": c.get("sha", ""),
                "message": (c.get("commit") or {}).get("message", "").split("\n")[0][:160],
                "author": (c.get("author") or {}).get("login") or ((c.get("commit") or {}).get("author") or {}).get("name", ""),
                "date": ((c.get("commit") or {}).get("author") or {}).get("date", ""),
                "html_url": c.get("html_url"),
            }
            for c in (raw or [])
        ]
        return JSONResponse({"commits": items, "count": len(items)})
    except Exception as exc:
        logger.warning("[github/commits] failed: %s", exc)
        return _gh_error_response(exc)


@router.get("/workflows")
async def list_workflows(limit: int = 10) -> JSONResponse:
    """Recent workflow runs (history, not just the latest)."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    limit = max(1, min(limit, 30))
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            runs = await gh.paginate(
                f"/repos/{owner}/{repo}/actions/runs",
                params={"per_page": limit},
                key="workflow_runs",
                max_pages=1,
            )
        items = [
            {
                "id": r.get("id"),
                "name": r.get("name", ""),
                "status": r.get("status", ""),
                "conclusion": r.get("conclusion"),
                "event": r.get("event", ""),
                "branch": (r.get("head_branch") or ""),
                "html_url": r.get("html_url"),
                "created_at": r.get("created_at"),
            }
            for r in (runs or [])[:limit]
        ]
        return JSONResponse({"workflows": items, "count": len(items)})
    except Exception as exc:
        logger.warning("[github/workflows] failed: %s", exc)
        return _gh_error_response(exc)


@router.get("/branches")
async def list_branches(limit: int = 30) -> JSONResponse:
    """Repository branches."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    limit = max(1, min(limit, 100))
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            raw = await gh.get(f"/repos/{owner}/{repo}/branches", params={"per_page": limit})
        items = [
            {
                "name": b.get("name"),
                "protected": b.get("protected", False),
                "sha": (b.get("commit") or {}).get("sha", "")[:7],
            }
            for b in (raw or [])
        ]
        return JSONResponse({"branches": items, "count": len(items)})
    except Exception as exc:
        logger.warning("[github/branches] failed: %s", exc)
        return _gh_error_response(exc)


@router.get("/releases")
async def list_releases(limit: int = 10) -> JSONResponse:
    """Published releases + draft releases (for collaborators)."""
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    limit = max(1, min(limit, 50))
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            raw = await gh.get(f"/repos/{owner}/{repo}/releases", params={"per_page": limit})
        items = [
            {
                "id": r.get("id"),
                "tag": r.get("tag_name", ""),
                "name": r.get("name", ""),
                "prerelease": r.get("prerelease", False),
                "draft": r.get("draft", False),
                "html_url": r.get("html_url"),
                "published_at": r.get("published_at"),
            }
            for r in (raw or [])
        ]
        return JSONResponse({"releases": items, "count": len(items)})
    except Exception as exc:
        logger.warning("[github/releases] failed: %s", exc)
        return _gh_error_response(exc)


# ── Repo picker (list + clone) ───────────────────────────────────────


@router.get("/repos")
async def list_user_repos(limit: int = 50) -> JSONResponse:
    """List the authenticated user's repos for the picker dropdown."""
    from kazma_gateway.routers.github_client import GitHubClient

    try:
        async with (await GitHubClient.of_this_space()) as gh:
            raw = await gh.get("/user/repos", params={
                "affiliation": "owner,collaborator",
                "sort": "updated",
                "per_page": max(1, min(limit, 100)),
            })
        items = [
            {
                "full_name": r.get("full_name", ""),
                "name": r.get("name", ""),
                "private": r.get("private", False),
                "default_branch": r.get("default_branch", "main"),
                "html_url": r.get("html_url", ""),
                "clone_url": r.get("clone_url", ""),
                "ssh_url": r.get("ssh_url", ""),
                "updated_at": r.get("updated_at", ""),
            }
            for r in (raw or [])
        ]
        return JSONResponse({"repos": items, "count": len(items)})
    except Exception as exc:
        logger.warning("[github/repos] failed: %s", exc)
        return _gh_error_response(exc)


class CloneRepoRequest(BaseModel):
    full_name: str
    use_ssh: bool = False
    clone_url: str = ""
    ssh_url: str = ""


def _register_clone(store: Any, repo_name: str, repo_dir: Path, url: str, full_name: str) -> dict[str, Any]:
    """Register a fresh clone as the active workspace. Blocking; via to_thread."""
    from kazma_core.config_store import get_config_store

    record = store.create_workspace(repo_name, str(repo_dir))
    store.set_active_workspace(record["id"])
    cs = get_config_store()
    cs.set("workspace.selected_path", str(repo_dir), category="workspace")
    # Persist the repo identity so it doesn't have to be re-derived from
    # `git remote` on every call (Phase 2). full_name is "owner/repo".
    try:
        owner, repo = full_name.split("/", 1)
        store.set_repo_identity(
            str(repo_dir), repo_url=url, owner=owner, repo=repo,
            default_branch="main", is_github=True,
        )
    except Exception:
        logger.debug("[github/repos/clone] repo identity cache failed", exc_info=True)
    return record


@router.post("/repos/clone", status_code=201)
async def clone_repo(body: CloneRepoRequest) -> JSONResponse:
    """Clone a GitHub repo and activate it as the workspace.

    If the repo is already open locally (a workspace root with a matching
    remote), just activates that workspace. Otherwise clones into a folder of
    its own in the projects folder (``workspace.projects_folder``) and
    registers it.
    """
    from kazma_gateway.agent_handler.commands import safe_repo_dir_name
    from kazma_gateway.routers.github_client import GitHubClient

    full_name = body.full_name.strip()
    owner_part, _, repo_part = full_name.partition("/")
    if not github_names_ok(owner_part, repo_part):
        return JSONResponse({"error": "Invalid full_name (expected 'owner/repo')."}, status_code=422)

    # Traversal guard: the slug's last segment becomes a directory under the
    # clone dir — validate it before anything touches the filesystem (H14).
    repo_name = safe_repo_dir_name(full_name)
    if not repo_name:
        return JSONResponse({"error": "Invalid full_name (unsafe repository name)."}, status_code=422)

    # Resolve the clone URL.
    if body.clone_url and not body.use_ssh:
        url = body.clone_url
    elif body.use_ssh and body.ssh_url:
        url = body.ssh_url
    else:
        # Fetch from the API if not provided.
        try:
            async with (await GitHubClient.of_this_space()) as gh:
                repo_info = await gh.get(f"/repos/{full_name}")
            url = (repo_info.get("ssh_url") if body.use_ssh else repo_info.get("clone_url")) or ""
        except Exception as exc:
            return JSONResponse(
                {"error": described_error("Could not resolve the clone URL from GitHub", exc,
                                          level=logging.WARNING)},
                status_code=502,
            )
    if not url:
        return JSONResponse({"error": "Could not determine clone URL."}, status_code=422)
    # Scheme/host allowlist — no http/file/arbitrary-host remotes (L1).
    if not _clone_host_allowed(url):
        return JSONResponse(
            {"error": "Clone refused: only github.com https/ssh URLs are allowed "
                      "(set KAZMA_CLONE_HOSTS to extend)."},
            status_code=422,
        )

    # Check if already open locally — match by remote.origin.url.
    from kazma_core.stores import get_workspace_store

    store = get_workspace_store()
    try:
        for ws in await asyncio.to_thread(store.list_workspaces):
            root = str(ws.get("root_path", ""))
            if not Path(root).joinpath(".git").exists():
                continue
            from kazma_core.safety.git_read import run_read

            code, out, _err = await asyncio.to_thread(
                run_read, ["config", "--get", "remote.origin.url"], root, timeout=5,
            )
            if code == 0 and full_name in out:
                await asyncio.to_thread(store.set_active_workspace, ws["id"])
                return JSONResponse({"status": "ok", "message": "Already open locally.", "path": root, "workspace_id": ws["id"]}, status_code=200)
    except Exception as exc:
        logger.debug("[github/repos/clone] local-check failed: %s", exc)

    # Clone into a folder of its own in the projects folder (a counter
    # added when the name is taken, never written over). Off the loop: a
    # settings read and the folder's making.
    from kazma_core.workspace import projects_folder

    # A name GitHub allows but a folder cannot carry (".github", "x-",
    # "con") maps to one, else to "<owner>-<repo>" (the 538b42073 review, M2).
    try:
        repo_dir = await asyncio.to_thread(projects_folder.new_project_dir, repo_name,
                                           fallback=f"{owner_part}-{repo_part}")
    except projects_folder.ProjectsFolderRefused as exc:
        return JSONResponse({"error": refusal_message(exc), "code": "projects_folder_refused",
                             "problem": exc.code}, status_code=409)
    except ValueError:
        # Neither the repository's name nor "<owner>-<repo>" can be a folder
        # name: the sentence the workspace create route answers, not the
        # exception's text; the page words its code in the reader's language.
        return JSONResponse({"error": "That name cannot be a folder name.", "code": "bad_folder_name"},
                            status_code=422)
    except OSError as exc:
        return JSONResponse({"error": described_error("The projects folder could not be made", exc)},
                            status_code=500)

    gh_token: str | None = None
    try:
        # Private clones: the token rides a git config header, never argv
        # (H14/H15, clone_auth_env). The lookup may mint a GitHub App token
        # over the network: off the loop.
        if not body.use_ssh:
            try:
                from kazma_gateway.routers.github_client import get_github_token

                gh_token = await asyncio.to_thread(get_github_token) or None
            except Exception:
                logger.debug("[github/repos/clone] token lookup failed, cloning anonymously", exc_info=True)
        from kazma_core.security import git_auth

        # S1-20: no machine credential outside the owner's space.
        clone_env = git_auth.clone_env(gh_token)

        # At Low integrity while Kazma's tools run there, from the projects
        # folder they can write: a junction one of them put at the new
        # folder's name then leads nowhere (security/low_integrity).
        from kazma_core.security.low_integrity import low_command

        argv = await asyncio.to_thread(low_command, ["git", "clone", "--depth", "1", url, str(repo_dir)],
                                       tool="clone_web", cwd=str(repo_dir.parent))
        # to_thread: a sync clone would freeze the shared event loop for up
        # to the 120s timeout (mirrors agent_handler/commands.py).
        await asyncio.to_thread(
            subprocess.run,
            argv, cwd=str(repo_dir.parent),
            check=True, capture_output=True, text=True, timeout=120,
            env=clone_env,
        )
    except subprocess.CalledProcessError as exc:
        return JSONResponse(
            {"error": f"git clone failed: {_redact_token(exc.stderr, gh_token)[:300]}"},
            status_code=502,
        )
    except subprocess.TimeoutExpired:
        return JSONResponse({"error": "git clone timed out."}, status_code=504)
    except Exception as exc:
        # Not git's own answer (that is the CalledProcessError above): an
        # OS or library failure, whose text can name paths -- logged, never
        # sent.
        return JSONResponse(
            {"error": described_error("git clone could not run", exc)},
            status_code=502,
        )

    # Register + activate the cloned repo as a workspace -- store writes
    # and the binding bus they notify: off the loop.
    record = await asyncio.to_thread(_register_clone, store, repo_name, repo_dir, url, full_name)

    logger.info("[github/repos/clone] cloned %s → %s", full_name, repo_dir)
    return JSONResponse({"status": "ok", "path": str(repo_dir), "workspace_id": record["id"]}, status_code=201)


# ── Activity timeline (GraphQL, single call) ─────────────────────────


@router.get("/activity")
async def repo_activity(limit: int = 30) -> JSONResponse:
    """Unified recent-activity feed: commits + PRs + issues + CI runs.

    Uses a single GraphQL query (1 API call) to avoid the rate-limit cost
    of merging 4 REST endpoints. Falls back to a small REST merge on error.
    """
    from kazma_gateway.routers.github_client import GitHubClient

    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, JSONResponse):
        return owner_repo
    owner, repo = owner_repo
    limit = max(1, min(limit, 50))
    # Per-type cap so high-volume types (commits/CI) don't crowd out PRs/
    # issues after the merge+sort+truncate. Each type gets up to `per_type`.
    per_type = max(5, limit // 4)

    # GraphQL: fetch recent commits, PRs, and issues in one round-trip.
    query = """
    query($owner: String!, $repo: String!, $lim: Int!) {
      repository(owner: $owner, name: $repo) {
        defaultBranchRef { target { ... on Commit { history(first: $lim) {
          nodes { oid messageHeadline author { user { login } name } committedDate url } } } } }
        pullRequests(first: $lim, orderBy: {field: UPDATED_AT, direction: DESC}) {
          nodes { number title author { login } updatedAt url state } }
        issues(first: $lim, orderBy: {field: UPDATED_AT, direction: DESC}) {
          nodes { number title author { login } updatedAt url state } }
      }
    }"""
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            data = await gh.graphql(query, {"owner": owner, "repo": repo, "lim": per_type})
        items: list[dict[str, Any]] = []
        repo_node = data.get("repository") or {}

        # Commits (capped per-type)
        for c in (((((repo_node.get("defaultBranchRef") or {}).get("target") or {}).get("history") or {}).get("nodes")) or [])[:per_type]:
            author = c.get("author") or {}
            items.append({
                "type": "commit", "descriptor": (c.get("oid", "") or "")[:7] + " " + (c.get("messageHeadline") or "")[:100],
                "actor": (author.get("user") or {}).get("login") or author.get("name") or "",
                "timestamp": c.get("committedDate") or "", "html_url": c.get("url") or "",
            })
        # PRs
        for p in (((repo_node.get("pullRequests") or {}).get("nodes")) or [])[:per_type]:
            items.append({
                "type": "pr", "descriptor": f"#{p.get('number')} {p.get('title', '')[:100]}",
                "actor": (p.get("author") or {}).get("login") or "", "timestamp": p.get("updatedAt") or "",
                "html_url": p.get("url") or "", "state": p.get("state") or "",
            })
        # Issues
        for i in (((repo_node.get("issues") or {}).get("nodes")) or [])[:per_type]:
            items.append({
                "type": "issue", "descriptor": f"#{i.get('number')} {i.get('title', '')[:100]}",
                "actor": (i.get("author") or {}).get("login") or "", "timestamp": i.get("updatedAt") or "",
                "html_url": i.get("url") or "", "state": i.get("state") or "",
            })

        # CI runs — separate REST call (actions has no GraphQL equivalent
        # in the public schema); bounded per-type so CI doesn't dominate.
        try:
            async with (await GitHubClient.of_this_space()) as gh:
                runs = await gh.get(f"/repos/{owner}/{repo}/actions/runs", params={"per_page": per_type})
            for r in ((runs or {}).get("workflow_runs") or [])[:per_type]:
                items.append({
                    "type": "ci", "descriptor": f"{r.get('name', 'workflow')} ({r.get('conclusion') or r.get('status', '')})",
                    "actor": (r.get("actor") or {}).get("login", ""),
                    "timestamp": r.get("created_at") or "", "html_url": r.get("html_url") or "",
                })
        except Exception:
            pass  # CI is best-effort; don't fail the whole feed.

        items.sort(key=lambda x: x.get("timestamp") or "", reverse=True)
        return JSONResponse({"activity": items[:limit], "count": len(items[:limit])})
    except Exception as exc:
        logger.warning("[github/activity] GraphQL failed: %s — trying REST fallback", exc)
        return await _activity_rest_fallback(owner, repo, limit)


async def _activity_rest_fallback(owner: str, repo: str, limit: int) -> JSONResponse:
    """Merge small slices of commits/pulls/issues/workflows via REST."""
    from kazma_gateway.routers.github_client import GitHubClient

    items: list[dict[str, Any]] = []
    try:
        async with (await GitHubClient.of_this_space()) as gh:
            commits = await gh.get(f"/repos/{owner}/{repo}/commits", params={"per_page": min(limit, 10)})
            pulls = await gh.get(f"/repos/{owner}/{repo}/pulls", params={"state": "all", "per_page": min(limit, 10)})
            issues = await gh.get(f"/repos/{owner}/{repo}/issues", params={"state": "all", "per_page": min(limit, 10)})
        for c in (commits or []):
            items.append({"type": "commit", "descriptor": (c.get("sha") or "")[:7] + " " + ((c.get("commit") or {}).get("message") or "").split("\n")[0][:100], "actor": (c.get("author") or {}).get("login", ""), "timestamp": ((c.get("commit") or {}).get("author") or {}).get("date", ""), "html_url": c.get("html_url", "")})
        for p in (pulls or []):
            items.append({"type": "pr", "descriptor": f"#{p.get('number')} {p.get('title', '')[:100]}", "actor": (p.get("user") or {}).get("login", ""), "timestamp": p.get("updated_at", ""), "html_url": p.get("html_url", "")})
        for i in (issues or []):
            if "pull_request" in i:
                continue
            items.append({"type": "issue", "descriptor": f"#{i.get('number')} {i.get('title', '')[:100]}", "actor": (i.get("user") or {}).get("login", ""), "timestamp": i.get("updated_at", ""), "html_url": i.get("html_url", "")})
    except Exception as exc:
        return _gh_error_response(exc)
    items.sort(key=lambda x: x.get("timestamp") or "", reverse=True)
    return JSONResponse({"activity": items[:limit], "count": len(items[:limit])})


def create_github_router() -> APIRouter:
    """Helper method to return the APIRouter instance."""
    return router
