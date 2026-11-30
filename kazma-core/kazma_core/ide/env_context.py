"""Environment-context provider — the IDE/workspace/repo awareness layer.

This module bridges the gap between Kazma's *tools* (file ops, exec, git,
GitHub) and its *brain* (the agent system prompt + dispatched worker
prompts). Before this module existed, the supervisor and every swarm worker
were "blind": they had the tools registered but nothing in any prompt told
them a workspace, repo, or IDE existed, so workers got stuck on discovery.

``build_env_context()`` resolves the *current* environment facts and
returns a markdown block suitable for prepending to a system prompt or
injecting as an environment message. It is intentionally cheap (a couple
of ``git`` subprocess calls at most) and re-read on every turn, because
the active workspace can be switched between turns.

Resolution precedence for the workspace root mirrors ``IdeService``:
``KAZMA_WORKSPACE`` env → active ``WorkspaceStore`` row →
``file_write._get_workspace()`` default. When a workspace_id is supplied
(Phase 3 per-task targeting), that specific workspace row is used.

All lookups are defensive: a non-git directory, a missing remote, or a
cold repo-identity cache each degrade gracefully to a minimal context
block rather than raising. The brain always gets *something* useful.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from pathlib import Path

__all__ = ["build_env_context", "detect_branch", "detect_repo_slug"]

logger = logging.getLogger(__name__)


def _sanitize_env_field(value: str, *, max_len: int = 120) -> str:
    """Sanitize an attacker-controllable env-context field before prompt injection.

    Workspace names, repo slugs, and branch names come from the filesystem /
    git config and are fully attacker-controlled (a cloned malicious repo can
    be named anything, or carry a crafted remote URL / branch name with embedded
    newlines and instruction text). This collapses to a single line, strips
    control chars, and caps length so none of these can break out of their
    markdown list-item line or inject prompt directives. (Audit AC3.)
    """
    if not value:
        return ""
    # Collapse all whitespace runs (incl. newlines/tabs) to single spaces,
    # drop other control characters, then cap length.
    cleaned = "".join(
        ch if (ch.isspace() or ch.isprintable()) else " " for ch in str(value)
    )
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_len]

# The subset of tools the brain should be told about. These are the
# workspace-scoped, IDE-relevant capabilities. Kept short on purpose —
# the full tool list is already passed as function-calling schemas; this
# is the *narrative* steer that names the high-value tools.
_ANNOUNCED_TOOLS = (
    "file_read",
    "file_write",
    "file_apply_patch",
    "file_apply_patch_set",
    "file_list",
    "file_search",
    "codebase_search",
    "shell_exec",
    "python_exec",
    "git_status",
    "git_log",
    "git_diff",
    "git_commit",
    "git_push",
    "git_pull",
    "github_create_pr",
    "github_list_issues",
    "github_read",
    "github_follow_back",
    "github_follow",
    "github_unfollow",
)


def _resolve_root(workspace_id: str | None = None) -> Path:
    """Resolve the workspace root, honoring an optional workspace_id.

    With ``workspace_id`` (Phase 3), the specific WorkspaceStore row is
    used. Without it, **must** match ``file_write._get_workspace()`` so the
    brain and tools never disagree (Switch Repo / clone).
    """
    if workspace_id:
        # A task that names its workspace must be told THAT workspace. The
        # fallback below names the process-wide one, so an id that does not
        # resolve is said out loud -- it used to be a DEBUG line, and a
        # targeted swarm task was silently handed another repository's root
        # (seen once on CI, 2026-09-26: the previous test's root). One retry
        # covers a store that is briefly busy.
        from kazma_core.db.pg_helpers import store_errors

        failure: BaseException | None = None
        for _attempt in (1, 2):
            try:
                from kazma_core.stores import get_workspace_store

                for ws in get_workspace_store().list_workspaces():
                    if ws.get("id") == workspace_id and ws.get("root_path"):
                        return Path(ws["root_path"]).resolve()
                failure = None
                break
            except store_errors() as exc:
                failure = exc
        logger.warning(
            "[env_context] workspace %s %s; the context names the active workspace instead",
            workspace_id,
            f"could not be read ({type(failure).__name__}: {failure})" if failure else "is not registered",
        )

    try:
        from kazma_core.tools.file_write import _get_workspace

        return _get_workspace().resolve()
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("[env_context] file_write workspace lookup failed: %s", exc)
        return Path.cwd().resolve()


def _git(command: str, root: Path) -> str | None:
    """Run a single git command in ``root``; return stripped stdout or None.

    Uses ``shlex.split`` + no shell to avoid command injection (the command
    is always a hardcoded literal today, but this is the safe pattern).
    """
    import shlex

    try:
        from kazma_core.security.child_env import tool_child_env

        res = subprocess.run(
            shlex.split(command),
            cwd=str(root),
            env=tool_child_env(),
            capture_output=True,
            text=True,
            timeout=4,
        )
        if res.returncode == 0:
            return res.stdout.strip() or None
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("[env_context] git %r failed in %s: %s", command, root, exc)
    return None


def detect_repo_slug(root: Path) -> str | None:
    """Return ``owner/repo`` for the workspace, preferring the persisted cache.

    Phase 2 stores repo identity in WorkspaceStore; if available we read it
    from there (one-shot, avoids a git subprocess per turn). Otherwise we
    fall back to a live ``git config --get remote.origin.url`` parse.
    """
    # Prefer the persisted cache (Phase 2).
    try:
        from kazma_core.stores import get_workspace_store

        store = get_workspace_store()
        identity = store.repo_for(str(root))
        if identity and identity.get("owner") and identity.get("repo"):
            slug = f"{identity['owner']}/{identity['repo']}"
            return slug
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("[env_context] repo_for cache lookup failed: %s", exc)

    # Fallback: live detection from the git remote.
    if not (root / ".git").exists():
        return None
    url = _git("git config --get remote.origin.url", root)
    if not url:
        return None
    return _parse_slug(url)


def _parse_slug(url: str) -> str | None:
    """Parse owner/repo out of a git remote URL (HTTPS or SSH).

    Delegates to the shared ``github_client.parse_github_slug`` so there is
    one canonical parser across the codebase. Falls back to a local regex
    if the gateway module isn't importable (headless / core-only deployments).
    """
    try:
        from kazma_gateway.routers.github_client import parse_github_slug  # type: ignore

        slug = parse_github_slug(url)
        if slug:
            return f"{slug[0]}/{slug[1]}"
    except Exception:
        pass
    # Fallback: local regex (handles HTTPS + SSH URLs).
    import re

    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$", url.strip())
    if m:
        return f"{m.group(1)}/{m.group(2)}"
    return None


def detect_branch(root: Path) -> str | None:
    """Return the current git branch, or None for a non-git workspace."""
    if not (root / ".git").exists():
        return None
    return _git("git branch --show-current", root)


def _list_available_tools() -> list[str]:
    """Return the subset of announced tools actually registered right now."""
    try:
        from kazma_core.agent.tool_registry import get_tool_registry

        registered = {t["name"] for t in get_tool_registry().list_tools()}
        return [t for t in _ANNOUNCED_TOOLS if t in registered]
    except Exception:
        # During early init the registry may not exist yet; announce the
        # canonical list so the brain still knows what *should* be there.
        return list(_ANNOUNCED_TOOLS)


def _identity_lines() -> list[str]:
    """Runtime identity -- stops the agent "diagnosing" that Kazma is offline
    while it is the process serving this chat (a common smoke-test failure)."""
    listen_hint = (
        os.environ.get("KAZMA_PUBLIC_URL")
        or os.environ.get("KAZMA_BASE_URL")
        or ""
    ).strip()
    from kazma_core.server_port import server_port

    port_hint = str(server_port())  # a number: nothing to escape in the URL
    lines: list[str] = [
        "## You are Kazma (this process)",
        "- You **are** the Kazma agent for this deployment — not an external inspector.",
        "- The web UI / API you serve is **already running in this process**.",
        f"- Default local URL: `http://127.0.0.1:{port_hint}` (and `http://localhost:{port_hint}`).",
    ]
    if listen_hint:
        lines.append(
            f"- Public / configured base URL: `{_sanitize_env_field(listen_hint, max_len=200)}`"
        )
    lines.extend(
        [
            "- Do **not** conclude the server is down just because `browser_navigate` "
            "to ports 3000/8000 fails — those are often wrong ports.",
            "- Prefer `file_*`, config tools, and in-app APIs over shell probes of "
            "unrelated ports when verifying yourself.",
        ]
    )
    return lines


def _max_rounds_lines() -> list[str]:
    try:
        from kazma_core.config_store import get_config_store

        raw_mi = get_config_store().get("agent.max_iterations", 15)
        max_iter = max(5, min(100, int(raw_mi)))
    except Exception:
        return []
    return [
        f"- **Max tool rounds this process:** {max_iter} "
        "(Settings → Agent; Chat≈15, Deep≈30, Research≈40)."
    ]


def _visible_work_lines() -> list[str]:
    return [
        "",
        "### Visible work (UI workbench) — required for multi-step tasks",
        "When you will use **2+ tools** (or any long mission), your **first** "
        "assistant message content in that turn MUST open with a plan fence "
        "(even if you also emit tool_calls in the same turn):",
        "",
        "```plan",
        "- Inspect project identity",
        "- Run the relevant tools",
        "- Write findings / deliverable",
        "```",
        "",
        "Rules: 3–7 bullets; concrete verbs; no empty plan. Close the fence "
        "with ``` alone on its own line, then a blank line, then the answer — "
        "never glue prose onto the ticks (wrong: ```Saved.). The UI pins this "
        "above Activity (tools/status). After tools, give a clear final answer. "
        "A plan with no tool_calls is not a finished turn.",
    ]


#: The announced tools that need approval before they run.
_APPROVAL_TOOLS = ("file_apply_patch_set", "file_apply_patch", "file_write", "shell_exec", "git_push")


def _sandboxed_space_note() -> str:
    """The note of a turn in a sandboxed space (Spaces S1-31), or a host space
    other than the owner's (S1-34): its own folder,
    named only by relative paths, and the tools it has. Never the install's
    folder, workspace, repository, MCP binding or host shell: a member's
    turn is told none of them."""
    from kazma_core.spaces.tools import host_allowance, tool_grants, tool_refusal

    lines = _identity_lines()
    lines.extend(
        [
            "",
            "## This space's folder (BINDING — not optional)",
            "- This space keeps its files in a folder of its own. `file_*` and "
            "`python_exec` work there: use **relative paths** (for example `notes/plan.md`).",
            "- Nothing outside this space's folder is reachable from here. This space "
            "has no shell, git, IDE or MCP servers: they act on the machine Kazma runs "
            "on, and do not exist here.",
        ]
    )
    lines.extend(_max_rounds_lines())
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.tools.code_exec import jail_note_for_tool

        lines.append("- **Python execution policy:** " + jail_note_for_tool("python_exec"))
    except policy_read_failures():
        lines.append("- **Execution policy:** unavailable; do not claim execution is permitted.")
    lines.extend(
        [
            "",
            "### Hard rules (must follow)",
            "1. **Only this space's folder is in scope.** Prefer relative paths; do not "
            "ask for or guess a path outside it.",
            "2. Do not claim to see the machine Kazma runs on, its other folders or its "
            "other people's work: none of it is reachable from this space.",
        ]
    )
    lines.extend(_visible_work_lines())
    allowance = host_allowance()
    grants = tool_grants()
    tools = [t for t in _list_available_tools() if tool_refusal(t, allowance, grants) is None]
    lines.append("")
    if tools:
        lines.append("Available tools in this space: " + ", ".join(tools) + ".")
    asking = [t for t in _APPROVAL_TOOLS if t in tools]
    if asking:
        lines.append(f"These ask for approval before they run: {', '.join(asking)}.")
    return "\n".join(lines)


def _build_env_context_sync(workspace_id: str | None = None) -> str:
    """Build the environment-awareness markdown block (blocking variant).

    Runs up to two ``git`` subprocess probes (4s timeout each) plus SQLite
    store lookups — up to ~8s worst case. Async callers MUST go through
    :func:`build_env_context` (which offloads this to a worker thread);
    only sync contexts (e.g. ``KazmaAgent.__init__``) call this directly.

    Args:
        workspace_id: Optional WorkspaceStore row id (Phase 3 targeting).
            When given, facts are resolved for that specific workspace
            rather than the process-wide active one.

    Returns:
        A markdown block describing the workspace, repo, branch, and
        available tools. Always non-empty. Safe to prepend to any prompt.
    """
    from kazma_core.spaces import files as space_files

    try:
        # A sandboxed space, or a host space other than the owner's (S1-34):
        # neither is told the machine's workspace, MCP root or host shell.
        sandboxed = (space_files.sandboxed_space() is not None
                     or space_files.host_space_root() is not None)
    except space_files.SpaceKindUnknown:
        sandboxed = True  # a space whose kind cannot be read is never told the machine's
    if sandboxed:
        if workspace_id:
            logger.debug("[env_context] a sandboxed space's task names a workspace; its own folder is told")
        return _sandboxed_space_note()
    try:
        root = _resolve_root(workspace_id)
    except Exception:  # pragma: no cover - defensive
        root = Path.cwd()

    ws_name = root.name
    ws_id = ""
    try:
        from kazma_core.stores import get_workspace_store

        active = get_workspace_store().get_active_workspace()
        if active and active.get("root_path"):
            try:
                if Path(active["root_path"]).resolve() == root.resolve():
                    ws_name = active.get("name") or ws_name
                    ws_id = str(active.get("id") or "")
            except Exception:
                pass
    except Exception:
        pass

    slug = _sanitize_env_field(detect_repo_slug(root))
    branch = _sanitize_env_field(detect_branch(root))

    lines = _identity_lines()
    lines.extend(
        [
            "",
            "## Active Workspace (BINDING — not optional)",
            f"- **Workspace name:** {_sanitize_env_field(ws_name)}",
            f"- **Workspace root:** `{_sanitize_env_field(str(root), max_len=240)}`",
            "- Native `file_*` / shell / git tools use this root (and per-task "
            "`workspace_scope` when a swarm task targets another workspace).",
            "- Workspace-bound MCP servers use a separate scoped instance when "
            "this task targets another root; the global instance stays bound to "
            "the global workspace. A missing scoped instance fails closed. "
            "A tool result, not the global binding, proves which root served a call.",
            "- Prefer `file_*` / `git_*` / `python_exec` over `shell_exec`. "
            "Shell cwd is already this workspace — do not use `cd`.",
        ]
    )
    lines.extend(_max_rounds_lines())
    try:
        from kazma_core.workspace.binding import get_bound_mcp_root

        mcp_root = get_bound_mcp_root()
        if mcp_root is not None:
            lines.append(f"- **MCP global root (not this task's scoped instance):** `{_sanitize_env_field(str(mcp_root), max_len=240)}`")
    except Exception:
        pass
    from kazma_core.safety.deployment_policy import policy_read_failures

    try:
        from kazma_core.tools.code_exec import jail_note_for_tool

        lines.append("- **Python execution policy:** " + jail_note_for_tool("python_exec"))
        lines.append("- **Host shell policy:** " + jail_note_for_tool("shell_exec"))
    except policy_read_failures():
        lines.append("- **Execution policy:** unavailable; do not claim execution is permitted.")
    if ws_id:
        lines.append(f"- **Workspace id:** `{ws_id}`")
    if slug:
        repo_part = f"- **Repository:** `{slug}`"
        if branch:
            repo_part += f" (branch: `{branch}`)"
        lines.append(repo_part)
    elif branch:
        lines.append(f"- **Branch:** `{branch}`")
    else:
        lines.append("- **Repository:** (not a git remote / unknown)")

    lines.extend(
        [
            "",
            "### Hard rules (must follow)",
            "1. **Only this root is in scope.** `file_*`, `shell_exec`, and git tools "
            "run inside the workspace root above. Prefer **relative paths**.",
            "2. **Do not audit or edit another project** (including the Kazma agent "
            "framework host) unless *this* workspace root / Repository line is "
            "actually that project.",
            "3. If the user names a repo (e.g. \"my-app\"), it must match the "
            "**Workspace name** or **Repository** lines above. If it does not match, "
            "**stop and ask** — do not invent findings for a different codebase.",
            "4. Before a multi-file audit, confirm identity: read this workspace's "
            "`README` / `pyproject.toml` / `package.json` and state the project name "
            "you found. If it conflicts with the user's request, report the conflict.",
            "5. Never claim the folder *name* is the product if package metadata "
            "says otherwise — report both.",
        ]
    )
    lines.extend(_visible_work_lines())

    # GitHub integration availability hint: the space's own sign-in (Spaces
    # S1-17 part c); the environment's token is the owner's space's only.
    try:
        from kazma_gateway.routers.github_client import get_github_token

        if get_github_token():
            lines.append("")
            lines.append("GitHub: authenticated (can create PRs, list issues).")
    except ImportError:
        # gateway may be absent in headless/core-only deployments
        from kazma_core.spaces.connected_accounts import owners_environment
        from kazma_core.spaces.scope import NoSpaceBound

        try:
            token = owners_environment("GITHUB_TOKEN") or owners_environment("GITHUB_PAT")
        except NoSpaceBound:
            token = ""
        if token:
            lines.append("")
            lines.append("GitHub: token detected in environment.")
    except Exception:
        # Work bound to no space, or a read that failed: no GitHub line.
        logger.debug("[env_context] GitHub sign-in not read", exc_info=True)

    tools = _list_available_tools()
    lines.append(
        "Kazma metrics requests: call `repository_metrics` first for fresh measured "
        "figures and provenance. `METRICS.md` is a cached snapshot, not current truth. "
        "Use verified collected_tests (including parameterized cases) for the test "
        "headline; never substitute source test_functions or claim tests passed. "
        "Do not bypass interpreter restrictions to refresh it. Omit unavailable counts rather than blocking "
        "a post using other verified metrics. X approval still applies."
    )
    lines.append("")
    if tools:
        lines.append(
            "Available workspace tools: " + ", ".join(tools) + "."
        )
    else:
        lines.append("Workspace tools are registered for relative paths under the root.")

    lines.append(
        "Danger-tier operations (file_apply_patch_set, file_apply_patch, file_write, shell_exec, git push) require "
        "HITL approval. Prefer file_apply_patch_set for multi-file edits."
    )

    return "\n".join(lines)


async def build_env_context(workspace_id: str | None = None) -> str:
    """Async facade over :func:`_build_env_context_sync`.

    The builder probes ``git`` via sync ``subprocess.run`` (up to 2 × 4s
    timeout) and consults SQLite-backed stores — all blocking. It is
    invoked on EVERY chat turn from multiple async sites (SSE/WS chat,
    swarm worker dispatch, IDE send-to-swarm), so it MUST run off the
    event loop: this wrapper offloads to a worker thread
    (AGENTS.md §23 pattern) and returns a string identical to the sync
    variant's output. Re-read per turn on purpose — the active workspace
    can switch between turns. Memoization opportunity (not taken): cache
    keyed by ``(resolved_root)`` with a ~1 turn TTL would collapse repeat
    git probes within one dispatch fan-out.
    """
    return await asyncio.to_thread(_build_env_context_sync, workspace_id=workspace_id)
