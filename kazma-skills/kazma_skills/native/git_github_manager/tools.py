"""Git and GitHub Native Skill — tools for local repository and remote API operations."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import subprocess
from typing import Any
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit

import httpx
from kazma_core.tools.file_write import _get_workspace

# Network-bound git push/pull used to run ON the event loop (audit F-4).
from kazma_skills.native._subprocess import run_off_loop
from kazma_core.http_tls import shared_ssl_context
from kazma_core.agent.tool_refusal import RefusedBeforeEffect
from kazma_core.safety import git_read as _shared_git_read

# Disable interactive terminal credential prompts across all Git sub-processes
os.environ["GIT_TERMINAL_PROMPT"] = "0"
os.environ["GIT_ASKPASS"] = "echo"

logger = logging.getLogger(__name__)

#: One-shot latch for the ``git_push_pull`` deprecation warning. It is called
#: per git sync, so an unconditional warning would be log spam and the signal
#: would be tuned out — which is the same as not having it.
_GIT_PUSH_PULL_WARNED = False


async def git_status() -> str:
    """Get the current git repository status, branch, and staged/unstaged changes."""
    # Through _git_read: the repository's core.fsmonitor is a command the
    # repository chose, and `git status` runs it. This read-tier tool (no
    # card) ran it until 2026-10-26 (audit AUD-089); its siblings did not.
    try:
        code, out, _err, _card = await _git_read(["status", "--porcelain"], timeout=5)
        if code != 0:
            return "Not a git repository or git command failed."

        # Get active branch name
        _bcode, bout, _berr, _bcard = await _git_read(["branch", "--show-current"], timeout=5)
        branch = bout.strip() or "Detached HEAD"

        status_lines = out.strip()
        if not status_lines:
            return f"On branch {branch}\nWorking tree clean."

        return f"On branch {branch}\nChanges:\n{status_lines}"
    except Exception as e:
        logger.info("[git_status] git could not run: %s", type(e).__name__)
        return f"Error executing git status: {type(e).__name__}"


#: Bounds of the read-only history tools (the model's context, not git's).
_LOG_MAX_COMMITS = 100
_DIFF_MAX_CHARS = 60_000


#: The hardening every read shares lives in ``kazma_core.safety.git_read``
#: (the repository is whatever the agent was pointed at, and these tools run
#: with no approval card: 2026-11-10 audit; the fsmonitor half since AUD-089).
#: These names are kept for the tools and their tests.
_READ_CONFIG = _shared_git_read.READ_CONFIG
_NO_DIFF_PROGRAMS = _shared_git_read.NO_DIFF_PROGRAMS
_PROGRAM_ENV = _shared_git_read.PROGRAM_ENV
_no_hooks_dir = _shared_git_read.no_hooks_dir
_git_read_argv = _shared_git_read.read_argv


async def _git_read(args: list[str], *, timeout: int = 15) -> Any:
    """A card-less git read in the active workspace (a ``CardLessRead``:
    code, out, err, and ``card``, why it goes to the approval card instead).

    The command must be one of ``ide.git_policy``'s card-less forms, checked
    in the workspace, and is judged, run and filtered by
    ``safety.git_kazma_files.run_card_less``: these tools show no card. Each
    command runs with the read's argv (``_git_read_argv``) and its settings
    in the environment (``git_read.read_config_env``: the settings
    ``read_settings()`` lists and each filter driver key the configuration
    holds, emptied), through ``git_read.run_git``, whose bound holds for the
    programs git starts; the child gets the tool child environment without
    the variables that name a program or another repository
    (``_for_a_read``). Until 2026-11-10 only fsmonitor was switched off:
    ``git_diff`` on a repository whose ``.git/config`` set ``diff.external``
    ran that program with no approval card.
    """
    from pathlib import Path

    from kazma_core.ide.git_policy import card_less_form
    from kazma_core.safety.git_kazma_files import CardLessRead, run_card_less
    from kazma_core.safety.git_read import FILTER_KEYS, read_config_env, run_git
    from kazma_core.security.child_env import tool_child_env

    cwd = await asyncio.to_thread(_get_workspace)
    root = Path(str(cwd))
    form = await asyncio.to_thread(card_less_form, list(args), root)
    if form is None:
        return CardLessRead(0, "", "", "outside the card-less forms")
    env = tool_child_env()
    _for_a_read(env)

    def run() -> CardLessRead:
        # Reading the configuration starts nothing; every filter key it lists
        # is emptied, whole, for every command of the read.
        _code, listed, _err = run_git(["git", *FILTER_KEYS], cwd=str(cwd),
                                      env=read_config_env(dict(env)), timeout=timeout)
        asked_env = read_config_env(dict(env), listed)

        def ask(asked: Any) -> tuple[int, str, str]:
            return run_git(_git_read_argv(list(asked)), cwd=str(cwd), env=asked_env, timeout=timeout)

        return run_card_less(root, ask, form)

    return await asyncio.to_thread(run)


def _read_failed(verb: str, code: int, err: str) -> str:
    """The answer for a read git ran and failed: its exit code. Git's own
    error text goes to the log only, secrets masked by shape and cut: a
    repository's settings can make it quote what a file holds."""
    from kazma_core.errors import redact_secrets

    said = redact_secrets(err.strip())[:500] if err.strip() else "(no message)"
    logger.info("[git-read] git %s exited %d: %s", verb, code, said)
    return (f"Error: git {verb} failed (exit code {code}). Git's message is in Kazma's log; "
            "check that the workspace is a git repository and the revision exists.")


def _to_the_card(command: list[str], why: str) -> str:
    """The answer for a read these tools do not run without an approval."""
    import shlex

    return (f"Error: `git {shlex.join(command)}` is not a read Kazma runs without an approval ({why}). "
            "Ask for it with shell_exec: the operator sees the exact command on the approval card.")


#: A branch or remote name a tool passes to git: never an option ("-..."),
#: never a range, never a lock file name (2026-11-10 audit: ``branch=
#: "--receive-pack=<cmd>"`` ran a local program through git_push).
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@-]*$")
#: A revision git_diff shows: a ref, optionally with ``~n`` / ``^n``.
_REV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@~^-]*$")


def _checked_ref(
    value: str | None, what: str = "branch", *, optional: bool = False,
) -> str | None:
    """*value* as a ref name git cannot read as an option, or refuse.

    ``optional``: an empty value is None (the tool works the name out).
    """
    text = (value or "").strip()
    if optional and not text:
        return None
    if (
        not _REF_RE.match(text)
        or ".." in text
        or text.endswith(".lock")
        or text.endswith("/")
        or "//" in text
    ):
        raise RefusedBeforeEffect(
            f"Error: {what} {value!r} is not a plain {what} name "
            "(letters, digits, '.', '_', '/', '@', '-'; not starting with '-')."
        )
    return text


def _refuse_unknown_remote(remote: str, remote_url: str) -> None:
    """Refuse a remote the repository does not have (no ``remote.<x>.url``):
    git would take any other word, a URL among them, as where to push or
    pull (2026-11-10 audit)."""
    if not remote_url:
        raise RefusedBeforeEffect(
            f"Error: {remote!r} is not a remote of this repository "
            "(`git remote` lists them); a URL is not accepted."
        )


def _checked_revision(value: str) -> str:
    """A commit or range for git_diff: each side a ref, ``~n``/``^n`` allowed."""
    text = (value or "").strip()
    sides = re.split(r"\.{2,3}", text)
    if len(sides) > 2 or not all(
        _REV_RE.match(side) and not side.endswith(".lock") for side in sides if side
    ) or not any(sides):
        raise RefusedBeforeEffect(
            "Error: target must be a commit or a range, not an option"
        )
    return text


async def git_log(count: int = 10, path: str = "", oneline: bool = True) -> str:
    """Show the most recent commits of the workspace repository (read-only).

    The history had no tool: with host shell off and the Python sandbox
    refusing subprocess, "git log -3 --oneline" could not be answered at all
    (live 2026-10-19, Telegram).
    """
    n = max(1, min(int(count or 10), _LOG_MAX_COMMITS))
    fmt = "--pretty=format:%h %ad %an  %s" if oneline else "--pretty=format:commit %H%nAuthor: %an <%ae>%nDate:   %ad%n%n%w(0,4,4)%B"
    args = ["log", f"-{n}", "--date=iso-strict", fmt]
    if (path or "").strip():
        args += ["--", path.strip()]
    try:
        code, out, err, card = await _git_read(args)
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.info("[git_log] git could not run: %s", type(e).__name__)
        return f"Error executing git log: {type(e).__name__}"
    if card is not None:
        return _to_the_card(args, card)
    if code != 0:
        return _read_failed("log", code, err)
    from kazma_core.safety.prompt_fence import fence_untrusted

    # Commit messages are written by whoever committed: data, not instructions.
    return fence_untrusted(out.strip() or "No commits.", source="git_log")


#: git's own variables a read keeps: its configuration files' names, and no
#: prompt. Any other (GIT_DIR, GIT_INDEX_FILE, GIT_OBJECT_DIRECTORY,
#: GIT_ALTERNATE_OBJECT_DIRECTORIES...) would point a read at another
#: repository than the workspace's.
_GIT_ENV_KEPT = frozenset({"GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM",
                           "GIT_TERMINAL_PROMPT"})


def _for_a_read(env: dict[str, str]) -> None:
    """*env* (the tool child environment), in place, for a read: without the
    variables that name a program (``_PROGRAM_ENV``) and without git's own
    but those kept."""
    for name in _PROGRAM_ENV:
        env.pop(name, None)
    for key in list(env):
        if key.upper().startswith("GIT_") and key.upper() not in _GIT_ENV_KEPT:
            env.pop(key)


async def git_diff(target: str = "", path: str = "", stat: bool = False) -> str:
    """Show uncommitted changes, or the changes of *target* (a commit, or a
    range like ``main..HEAD``), read-only. ``stat`` lists the files only.

    It shows no approval card, so it runs only as a card-less read
    (``_git_read``): every revision a commit of the repository's own
    history, the sections of Kazma's own files left out with a line saying
    how many. Anything else -- a tree, a blob, a note, a stash entry, a
    commit no ref holds, a path that is one of Kazma's -- is answered with
    the command to ask for through shell_exec, whose card shows it."""
    from kazma_core.workspace.remote_paths import remote_path_reason

    remote = remote_path_reason(path) if (path or "").strip() else None
    if remote:
        return f"Error: {remote}"
    command = ["diff"]
    ref = (target or "").strip()
    if ref:
        try:
            ref = _checked_revision(target)
        except RefusedBeforeEffect as refused:
            return str(refused)
        command = ["diff", ref] if ".." in ref else ["show", "--format=%h %s", ref]
    if stat:
        command.insert(1, "--stat")
    if (path or "").strip():
        command += ["--", path.strip()]
    try:
        code, out, err, card = await _git_read(command, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.info("[git_diff] git could not run: %s", type(e).__name__)
        return f"Error executing git diff: {type(e).__name__}"
    if card is not None:
        return _to_the_card(command, card)
    if code != 0:
        return _read_failed(command[0], code, err)
    text = out.strip() or "No changes."
    if len(text) > _DIFF_MAX_CHARS:
        text = text[:_DIFF_MAX_CHARS] + f"\n... [cut at {_DIFF_MAX_CHARS} characters; pass path= or stat=true]"
    from kazma_core.safety.prompt_fence import fence_untrusted

    return fence_untrusted(text, source="git_diff")


_DRY_RUN_ADD = re.compile(r"^add '(.*)'$")


def _kazma_file_to_stage(cwd: Any, files: list[str] | None) -> str | None:
    """Why staging *files* (all changes when None) is refused, or None.

    Asks git what it would stage (``git add --dry-run``: no index change,
    no hook) and refuses when that holds one of Kazma's own files
    (``store_registry.is_kazma_store``). A dry run git cannot answer is left
    to the real ``git add``, which fails the same way. Blocking: a thread.
    """
    from pathlib import Path

    from kazma_core.security.child_env import tool_child_env
    from kazma_core.security.git_auth import git_command_env
    from kazma_core.store_registry import is_kazma_store, store_refusal

    root = Path(str(cwd))
    argv = ["git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false",
            "add", "--dry-run", "--", *(files or ["."])]
    env = git_command_env(tool_child_env(), root)
    try:
        res = subprocess.run(  # noqa: S603 -- git, a fixed argv; nothing is staged
            argv, cwd=str(root), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("[git_commit] dry-run add could not run", exc_info=True)
        return None
    for line in (res.stdout or "").splitlines():
        match = _DRY_RUN_ADD.match(line.strip())
        if match and is_kazma_store(root / match.group(1)):
            return "git_commit would stage it. " + store_refusal(
                root / match.group(1), door="git_commit")
    return None


async def _refuse_in_install(cwd: Any, door: str) -> None:
    """Refuse, before anything runs, a git tool whose repository is Kazma's
    own install (``safety/install_edits``; live 2026-12-01): the one git
    reaches by walking up from the workspace, so the default workspace
    inside the checkout (``kazma-data/workspace``) does not lead there. A
    commit, a pull, a merge or a checkout there changes the install's tree
    or history, and a push publishes what was changed there."""
    from kazma_core.safety.install_edits import refuse_reached_install

    await asyncio.to_thread(refuse_reached_install, "git", cwd, door=door, tool=door)


async def git_commit(message: str, files: list[str] | None = None) -> str:
    """Commit modified or untracked files with a detailed commit message.

    When bot identity is enabled (``git.bot_identity`` in ``kazma.yaml``),
    the commit is authored as the bot (e.g. ``Kazma Agent [bot]``) via
    ``GIT_AUTHOR_*`` / ``GIT_COMMITTER_*`` env vars — without mutating the
    repo's ``.git/config``.
    """
    from kazma_core.security import git_auth

    cwd = await asyncio.to_thread(_get_workspace)
    await _refuse_in_install(cwd, "git_commit")
    # Before anything is staged: git add would put one of Kazma's own files
    # (restic.pass is not in Kazma's .gitignore) into the index and the
    # commit, where git_diff / git_log print it (2026-11 review).
    refusal = await asyncio.to_thread(_kazma_file_to_stage, cwd, files)
    if refusal:
        raise RefusedBeforeEffect(refusal)
    try:
        # Resolve bot identity env (no-op when disabled).
        from kazma_core.git_identity import get_commit_env

        commit_env = await asyncio.to_thread(get_commit_env)  # settings and a token lookup (audit 2026-10-26 AUD-111)
        commit_env = await asyncio.to_thread(git_auth.git_command_env, commit_env, cwd)

        # Stage files
        # "--": a file named like an option ("--pathspec-from-file=...") is
        # a path here, never an option.
        add_args = ["git", "add", "."] if not files else ["git", "add", "--", *files]
        await run_off_loop(add_args, cwd=cwd, check=True, env=commit_env)

        # Commit. A person other than the admin's commit runs no hook
        # (S2-12 review, finding 1): --no-verify, besides the empty hooks folder.
        res = await run_off_loop(
            ["git", "commit", *git_auth.no_verify(commit_env), "-m", message],
            cwd=cwd,
            capture_output=True,
            text=True,
            env=commit_env,
        )
        return res.stdout.strip() or res.stderr.strip()
    except RefusedBeforeEffect:
        raise
    except Exception as e:
        return f"Error committing changes: {e}"


async def _git_token() -> str:
    """The token a git push or pull authenticates with; refused when none.

    Prefer the GitHub App installation token (ghs_*): it is the credential
    designed for git HTTPS operations (sent as x-access-token:<token>@) and
    carries the App's granted permissions. OAuth/PAT tokens resolved via
    get_github_token() take precedence there (for the REST API), but a stale
    gho_ OAuth or ghp_ PAT would shadow the working App token here and get
    rejected by git as "Invalid username or token" — even though the App
    token works. So: App token first for git, then OAuth/PAT fallback.

    The sign-in is the space's (Spaces S1-17 part c, N26): the GitHub App and
    the process environment's token are the owner's space's only; any other
    space pushes with its own connected account, or not at all -- a
    friend's push never acts as the owner.
    """
    from kazma_core.spaces.connected_accounts import owners_environment

    token = await _owners_app_token()
    if not token:
        try:
            from kazma_gateway.routers.github_client import get_github_token

            # Settings and vault reads, maybe a GitHub App token mint: off the loop.
            token = await asyncio.to_thread(get_github_token)
        except ImportError:
            token = owners_environment("GITHUB_TOKEN") or owners_environment("GITHUB_PAT")

    if not token:
        raise RefusedBeforeEffect("Error: No active GitHub token or App credentials found. Please configure GitHub App or PAT in the Web UI.")

    # Strip token in case of whitespace/newlines from .env or db
    return token.strip()


async def _owners_app_token(*, fresh: bool = False) -> str:
    """The GitHub App's installation token in the owner's space; '' in any other.

    The App acts on the owner's repositories, so it is the owner's space's
    sign-in only (Spaces S1-17 part c, N26), and every call for its token
    asks here (``tests/test_github_account_spaces.py`` holds every caller of
    the App's token to asking the space first). *fresh* drops the cached
    token and mints a new one: a push GitHub refused is tried once more with
    it. Until the review of S1-17c that retry minted the App's token whatever
    the space, so a friend's push refused with their own token was pushed
    again as the owner's App.
    """
    if not _in_the_owners_space():
        return ""
    try:
        from kazma_core.git_identity import (
            get_app_installation_token,
            invalidate_app_token_cache,
            mint_app_installation_token,
        )

        if fresh:
            invalidate_app_token_cache()
            return (await asyncio.to_thread(mint_app_installation_token, force=True)) or ""
        return (await asyncio.to_thread(get_app_installation_token)) or ""
    except Exception:
        logger.debug("[git] the GitHub App's token could not be read", exc_info=True)
        return ""


async def _git_sync(action: str = "pull", branch: str | None = None, remote: str = "origin") -> str:
    """Synchronize local branch changes by executing git pull or git push.

    Internal implementation shared by :func:`git_push` and :func:`git_pull`.
    Prefer those explicit tools — calling this with the wrong/default action
    is exactly the footgun the split avoids.

    :param action: Must be 'push' or 'pull'.
    :param branch: Branch name to push or pull (e.g. 'main'). Auto-detected if omitted.
    :param remote: Remote name (default 'origin').
    """
    cwd = await asyncio.to_thread(_get_workspace)
    if action not in ("push", "pull"):
        return "Invalid action. Use 'push' or 'pull'."
    await _refuse_in_install(cwd, f"git_{action}")
    # Both reach git's argv: a branch "--receive-pack=<cmd>" ran a program,
    # and a URL as the remote pushed the repository there (2026-11-10 audit).
    branch = _checked_ref(branch, "branch", optional=True)
    remote = _checked_ref(remote, "remote")

    cmd = ["git"]
    token = await _git_token()
    from kazma_core.security import git_auth
    from kazma_core.security.child_env import tool_child_env

    # Every git command here runs in the space's own environment: outside
    # the owner's space none of the machine's credentials (S2-12 review,
    # finding 2), and a person other than the admin's with every program the
    # repository names switched off (finding 1).
    env = await asyncio.to_thread(
        git_auth.git_command_env, tool_child_env(git_auth.clone_auth_env(token)), cwd)

    target_branch = branch
    if action == "push":
        # Resolve active branch if not explicitly given
        if not target_branch:
            try:
                b_res = await run_off_loop(["git", "branch", "--show-current"], cwd=cwd, env=env, capture_output=True, text=True, timeout=5)
                target_branch = b_res.stdout.strip()
            except Exception:
                target_branch = ""

        # Check if upstream tracking branch exists
        has_upstream = False
        try:
            u_res = await run_off_loop(["git", "rev-parse", "--abbrev-ref", "@{u}"], cwd=cwd, env=env, capture_output=True, text=True, timeout=5)
            has_upstream = (u_res.returncode == 0 and bool(u_res.stdout.strip()))
        except Exception:
            has_upstream = False

    # Retrieve the remote URL (used to push the URL directly so the auth
    # http.extraheader applies to exactly this target — see auth note below).
    try:
        remote_res = await run_off_loop(["git", "config", "--get", f"remote.{remote}.url"], cwd=cwd, env=env, capture_output=True, text=True, timeout=5)
        remote_url = remote_res.stdout.strip()
    except Exception:
        remote_url = ""
    _refuse_unknown_remote(remote, remote_url)

    # ── Auth: Authorization: Basic via http.extraheader ──
    # The App installation token (ghs_*) authenticates git HTTPS as
    #   Authorization: Basic base64("x-access-token:<token>")
    # sent on EVERY request via http.extraheader. We do NOT embed the token in
    # the URL (https://x-access-token:TOKEN@host/...) because, on Windows git
    # (schannel), the URL userinfo is dropped on the initial unauthenticated
    # /info/refs probe and never re-attached — that request is sent with NO
    # Authorization header, gets 401, and git never recovers (confirmed via
    # GIT_CURL_VERBOSE). http.extraheader attaches the header from the first
    # request, so it works cross-platform.
    cmd.extend(["-c", "credential.helper="])

    # A pull fetches here; the merge comes after the files it would write are
    # checked (_merge_upstream).
    cmd.append(_git_verb(action))
    if action == "push":
        cmd.extend(git_auth.no_verify(env))

    if action == "push":
        # Push the URL directly when resolved (extraheader auth applies to it).
        push_target = remote_url if remote_url else remote
        if not has_upstream and target_branch:
            # --set-upstream needs the named remote, not a URL; use remote name
            # (extraheader still authenticates the underlying request).
            # "--": what follows is a remote and a refspec, never an option.
            cmd.extend(["--set-upstream", "--", remote, target_branch])
        elif target_branch:
            cmd.extend(["--", push_target, target_branch])

    # The server's environment without its secrets (above): a push or pull
    # runs the repository's hooks, which have no business with the vault key.
    env["GIT_TERMINAL_PROMPT"] = "0"
    # The App token is sent via http.extraheader. A globally-configured
    # credential helper (Git Credential Manager, osxkeychain, wincred) would
    # intercept the request and substitute its OWN stored credential, silently
    # replacing the App token — which git rejects with "Invalid username or
    # token". Passing -c credential.helper= only APPENDS an empty helper; it
    # does NOT clear the global/system one. The only reliable way to disable
    # ALL helpers for this subprocess is to point the global & system config
    # files at /dev/null so the http.extraheader credential is the sole auth.
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull

    def _looks_like_auth_failure(text: str) -> bool:
        t = text.lower()
        return any(
            s in t
            for s in (
                "could not read username",
                "authentication failed",
                "not authorized",
                "invalid username or password",
                "permission denied",
                "403",  # GH returns 403 for invalid installation tokens on push
                "401",
                "bad credentials",
                "remote: invalid",
                "support for password",
            )
        )

    def _safe_output(text: str) -> str:
        from kazma_core.errors import redact_secrets
        from kazma_core.security.url_credentials import mask_url_userinfo

        # Git may quote the remote's address (pushed by URL, above), a token
        # in its user name and all (2026-12).
        text = mask_url_userinfo(text)
        encoded = [
            value.rsplit(" ", 1)[-1] for key, value in env.items()
            if key.startswith("GIT_CONFIG_VALUE_") and value.startswith("AUTHORIZATION:")
        ]
        for value in (token, *encoded):
            if value:
                text = text.replace(value, "[REDACTED_TOKEN]")
        return redact_secrets(text)

    async def _run() -> tuple[int, str]:
        r = await run_off_loop(
            cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=30
        )
        # Capture BOTH streams — git often puts the real auth error on stderr
        # while stdout holds the benign "Already up to date" / refspec summary.
        stdout = _safe_output(r.stdout.strip())
        stderr = _safe_output(r.stderr.strip())
        out = (stdout + ("\n" + stderr if stderr else "")) if stderr else (stdout or stderr)
        # Verbose diagnostic: log exit code + token prefix + tail so the NEXT
        # failure shows exactly what git/GitHub returned (HTTP 401/403, etc.).
        token_prefix = (token[:4] + "***") if token else "none"
        logger.info(
            "[git_push_pull] action=%s returncode=%d token=%s stdout_tail=%r stderr_tail=%r",
            action,
            r.returncode,
            token_prefix,
            stdout[-200:],
            stderr[-200:],
        )
        return r.returncode, out

    async def _remote_has_commit(ref: str, sha: str) -> bool:
        """Verify the remote actually points at *sha* (don't trust local exit codes).

        Some auth failures make ``git push origin main`` print a benign
        "Everything up-to-date" / "Already up to date" with exit 0 while
        silently NOT contacting GitHub — so we query the live remote ref.
        """
        try:
            ls_cmd = ["git", "-c", "credential.helper="]
            ls_target = remote_url if remote_url else remote
            ls_cmd.extend(["ls-remote", ls_target, ref])
            r = await run_off_loop(
                ls_cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=20
            )
            out = _safe_output(r.stdout.strip())
            logger.info(
                "[git_push_pull] verify ls-remote %s returncode=%d out_tail=%r",
                ref,
                r.returncode,
                out[-200:],
            )
            # ls-remote output: "<sha>\t<ref>"
            return r.returncode == 0 and sha in out and bool(out)
        except Exception as exc:
            logger.warning("[git_push_pull] verify ls-remote failed: %s", _safe_output(str(exc)))
            return False

    try:
        returncode, output = await _run()

        async def _refresh_and_retry(prev_output: str) -> str | None:
            """Mint a fresh App token, rebuild cmd, retry once -- in the
            owner's space only (``_owners_app_token``): elsewhere the push
            used the space's own account, and the App is the owner's.

            Returns the retry output string if a retry happened, else None.
            Handles the rebuild + single retry shared by the exit-nonzero path
            and the verify-mismatch path.
            """
            nonlocal token
            fresh = await _owners_app_token(fresh=True)
            if fresh:
                logger.info(
                    "[git_push_pull] Push auth failure — a fresh App token for a single retry"
                )

            if not (fresh and fresh != token):
                return None  # No fresh token available; caller reports prev_output.

            # Refresh the URL-scoped header in the same child environment.
            token = fresh
            git_auth.set_token_header(env, token)
            new_cmd = ["git", "-c", "credential.helper="]
            new_cmd.append(_git_verb(action))
            if action == "push":
                new_cmd.extend(git_auth.no_verify(env))
            if action == "push":
                push_target = remote_url if remote_url else remote
                if not has_upstream and target_branch:
                    new_cmd.extend(["--set-upstream", "--", remote, target_branch])
                elif target_branch:
                    new_cmd.extend(["--", push_target, target_branch])
            # Rebuild cmd in place so _run() uses the fresh-token command, and
            # _remote_has_commit() uses the refreshed environment too.
            cmd[:] = new_cmd

            return (await _run())[1]

        token_prefix = (token[:4] + "***") if token else "none"

        # ── Path 1: explicit failure (non-zero exit) ──
        if returncode != 0:
            if action == "push" and _looks_like_auth_failure(output):
                retried = await _refresh_and_retry(output)
                if retried is not None:
                    # Verify the retry actually landed.
                    if target_branch:
                        try:
                            head_sha = (await run_off_loop(
                                ["git", "rev-parse", "HEAD"], cwd=cwd, env=env,
                                capture_output=True, text=True, timeout=5,
                            )).stdout.strip()
                            if head_sha and await _remote_has_commit(f"refs/heads/{target_branch}", head_sha):
                                return retried
                        except Exception:
                            pass
                    return retried
                diag = f"[Kazma] Auth failed or rejected. (Used token prefix: {token_prefix}). Ensure token/app is valid.\n"
                return diag + output

            diag = f"[Kazma] Auth failed or rejected. (Used token prefix: {token_prefix}). Ensure token/app is valid.\n"
            return diag + output

        # ── Path 2: push reported success — VERIFY it actually landed ──
        # Some auth failures make `git push origin main` print a benign
        # "Everything up-to-date" / "Already up to date" with exit 0 while
        # silently NOT contacting GitHub (the commit never reaches the remote).
        # We confirm the remote ref actually points at HEAD; if it doesn't AND
        # local is ahead, the push was a no-op and we treat it as an auth fail.
        if action == "push" and target_branch:
            looks_noop = ("up-to-date" in output.lower()) or ("already up to date" in output.lower())
            try:
                head_sha = (await run_off_loop(
                    ["git", "rev-parse", "HEAD"], cwd=cwd, env=env,
                    capture_output=True, text=True, timeout=5,
                )).stdout.strip()
                ahead = (await run_off_loop(
                    ["git", "rev-list", "--count", f"origin/{target_branch}..HEAD"],
                    cwd=cwd, env=env, capture_output=True, text=True, timeout=5,
                )).stdout.strip()
            except Exception:
                head_sha, ahead = "", ""
            ahead_n = 0
            try:
                ahead_n = int(ahead) if ahead else 0
            except ValueError:
                ahead_n = 0

            if looks_noop and ahead_n > 0 and head_sha:
                # Local is ahead but push said "up to date" — verify the remote.
                if not await _remote_has_commit(f"refs/heads/{target_branch}", head_sha):
                    logger.warning(
                        "[git_push_pull] Push reported up-to-date but HEAD is %d commit(s) "
                        "ahead and remote does NOT have %s — treating as auth failure",
                        ahead_n,
                        head_sha[:8],
                    )
                    synthetic = (
                        "[Kazma] Push reported 'up to date' but the commit did not reach GitHub "
                        "(local is ahead, remote unchanged). This is usually an auth/token failure "
                        "that git surfaced as a no-op. Attempting token refresh...\n"
                    )
                    retried = await _refresh_and_retry(synthetic)
                    if retried is not None:
                        # Verify the retry landed.
                        if await _remote_has_commit(f"refs/heads/{target_branch}", head_sha):
                            return retried
                        diag = (
                            "[Kazma] Auth failed or rejected after token refresh. "
                            f"(Used token prefix: {token_prefix}). The commit still did not reach GitHub. "
                            "Ensure token/app is valid and the App is installed on the repo.\n"
                        )
                        return diag + retried
                    diag = (
                        "[Kazma] Push did not reach GitHub and no fresh token could be minted. "
                        f"(Used token prefix: {token_prefix}). Ensure token/app is valid.\n"
                    )
                    return diag + synthetic + output

        # Self-healing: if push rejected because remote is ahead, auto-rebase and retry push!
        if action == "push" and ("fetch first" in output or "non-fast-forward" in output or "remote contains work" in output):
            logger.info("[git_push_pull] Push rejected (remote ahead) — auto-rebasing and retrying push")

            not_rebased = await _rebase_onto_remote(cwd, token, remote, target_branch or "main")
            if not_rebased is not None:
                return output + not_rebased

            # Retry push
            rc2, out2 = await _run()
            if rc2 != 0:
                diag = f"[Kazma] Auth failed or rejected after rebase. (Used token prefix: {token_prefix}).\n"
                return diag + out2

            return out2

        if action == "pull":
            return await _merge_upstream(cwd, output)
        return output
    except RefusedBeforeEffect:
        raise
    except Exception as e:
        err_msg = str(e)
        if token:
            err_msg = err_msg.replace(token, "[REDACTED_TOKEN]")
        return f"Error running git {action}: {err_msg}"


async def _rebase_onto_remote(cwd: str, token: str, remote: str, branch: str) -> str | None:
    """Rebase the local branch onto *remote*'s *branch*, for a push the
    remote refused as behind; None once rebased, else why not (to add to
    the push's answer).

    Fetched first, and rebased onto exactly the commit whose files were
    checked: a rebase writes the remote's files and replays the local
    commits (a branch tracking kazma.local.yaml must not land in an
    install-folder workspace, ``safety.git_tree_writes``). It ran
    ``git pull --rebase`` unchecked until 2026-11-16.
    """
    from kazma_core.safety.git_tree_writes import switch_refusal
    from kazma_core.security import git_auth
    from kazma_core.security.child_env import tool_child_env

    remote = _checked_ref(remote, "remote")
    branch = _checked_ref(branch, "branch")
    # As the push's own: no secrets, the token as a header, no helper; the
    # space's own environment (S2-12 review, findings 1 and 2).
    env = await asyncio.to_thread(
        git_auth.git_command_env, tool_child_env(git_auth.clone_auth_env(token)), cwd)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    fetch_cmd = ["git", "-c", "credential.helper=", "fetch", "--", remote, branch]
    await run_off_loop(fetch_cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
    fetched = await _fetched_commit(cwd)
    if not fetched:
        return ""
    refused = await asyncio.to_thread(switch_refusal, cwd, fetched, tool="git_push", rebase=True)
    if refused:
        return "\n[Kazma] Did not rebase onto the remote: " + refused
    await run_off_loop(["git", "rebase", *git_auth.no_verify(env), fetched],
                       cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
    return None


def _git_verb(action: str) -> str:
    """The git subcommand an action runs first: a pull fetches, then merges
    after the files are checked (:func:`_merge_upstream`)."""
    return "fetch" if action == "pull" else action


async def _fetched_commit(cwd: str) -> str:
    """The commit the last fetch brought (``FETCH_HEAD``), or ``""``."""
    from kazma_core.safety.git_read import run_read

    code, out, _err = await asyncio.to_thread(
        run_read, ["rev-parse", "--verify", "--quiet", "FETCH_HEAD^{commit}"], cwd,
    )
    return out.strip() if code == 0 else ""


async def _merge_upstream(cwd: str, fetch_output: str) -> str:
    """Merge the current branch's upstream, as ``git pull`` did, once the
    files the merge would write are checked.

    The commit is read once and merged by its hash, so what is merged is
    what was checked. A merge that would write one of Kazma's own files
    (``kazma.local.yaml`` from a branch tracking it, on a workspace that is
    the install folder) is refused; the fetch has run, nothing is merged.
    """
    from kazma_core.agent.tool_refusal import KnownEffectError
    from kazma_core.safety.git_read import run_read
    from kazma_core.safety.git_tree_writes import switch_refusal
    from kazma_core.security.child_env import tool_child_env

    code, sha, _err = await asyncio.to_thread(
        run_read, ["rev-parse", "--verify", "--quiet", "@{upstream}^{commit}"], cwd,
    )
    sha = sha.strip()
    if code != 0 or not sha:
        return (fetch_output + "\n" if fetch_output else "") + (
            "There is no tracking information for the current branch: fetched, "
            "nothing merged. Set an upstream (git branch --set-upstream-to) first."
        )
    _ncode, name, _nerr = await asyncio.to_thread(
        run_read, ["rev-parse", "--abbrev-ref", "@{upstream}"], cwd,
    )
    refused = await asyncio.to_thread(switch_refusal, cwd, sha, tool="git_pull")
    if refused:
        raise KnownEffectError(f"Fetched from the remote, but did not merge: {refused}")
    message = f"Merge remote-tracking branch '{name.strip() or sha[:12]}'"
    from kazma_core.security.git_auth import git_command_env, no_verify

    env = await asyncio.to_thread(git_command_env, tool_child_env(), cwd)
    res = await run_off_loop(
        ["git", "merge", "--no-edit", *no_verify(env), "-m", message, sha],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=30,
    )
    merged = (res.stdout or "").strip() or (res.stderr or "").strip()
    return "\n".join(part for part in (fetch_output, merged) if part)


async def git_push(branch: str | None = None, remote: str = "origin") -> str:
    """Push local commits to the remote repository on GitHub.

    Use this to publish local commits to GitHub. Uploads the current branch's
    commits to the named remote (default origin). If the branch has no upstream
    tracking, ``--set-upstream`` is added automatically.

    :param branch: Branch to push (e.g. 'main'). Auto-detected from the current
        branch if omitted.
    :param remote: Remote name (default 'origin').
    """
    return await _git_sync(action="push", branch=branch, remote=remote)


async def git_pull(branch: str | None = None, remote: str = "origin") -> str:
    """Fetch and merge remote changes into the local branch.

    Use this to pull the latest changes FROM GitHub into the local branch. This
    does NOT push anything — call :func:`git_push` to publish local commits.

    :param branch: Branch to pull (e.g. 'main'). Auto-detected from the current
        branch if omitted.
    :param remote: Remote name (default 'origin').
    """
    return await _git_sync(action="pull", branch=branch, remote=remote)


async def git_push_pull(action: str = "pull", branch: str | None = None, remote: str = "origin") -> str:
    """Synchronize local branch changes by executing git pull or git push.

    .. deprecated::
        Use the explicit :func:`git_push` or :func:`git_pull` tools instead.
        This merged tool defaults to ``action="pull"``, which previously caused
        the agent to run *pull* when it meant *push*. Kept for backward
        compatibility with direct callers/tests only — it is NOT exposed to the
        agent via the skill manifest.

    :param action: Must be 'push' or 'pull'. Set action='push' to push local commits to GitHub.
    :param branch: Branch name to push or pull (e.g. 'main'). Auto-detected if omitted.
    :param remote: Remote name (default 'origin').
    """
    # Say so, out loud, once per process.
    #
    # This wrapper is invisible: absent from the skill manifest, so the agent
    # cannot reach it, and reachable only by a direct import. That is exactly
    # why a caller can sit on it for a year unnoticed — and its default is
    # `action="pull"`, the footgun that made the agent PULL when it meant to
    # push. Without a signal, "no known callers" is an assumption rather than
    # an observation, and there is no safe moment to delete it.
    #
    # Asked for by AUDIT_360_GITHUB_2026-07-29 ("has no runtime deprecation
    # log. Consider a one-time logger.warning if it's ever called directly")
    # and not done until now. Once a release goes by with this silent, the
    # function can be deleted on evidence instead of on hope.
    global _GIT_PUSH_PULL_WARNED
    if not _GIT_PUSH_PULL_WARNED:
        _GIT_PUSH_PULL_WARNED = True
        logger.warning(
            "[git] git_push_pull(action=%r) is DEPRECATED and still being "
            "called. Use git_push() or git_pull() — the merged tool defaults "
            "to 'pull', which previously ran a pull when a push was meant. "
            "This warning fires once per process; please report the caller.",
            action,
            stack_info=True,
        )
    return await _git_sync(action=action, branch=branch, remote=remote)


async def git_checkout(branch: str, create: bool = False) -> str:
    """Switch branches or create a new branch locally."""
    # A branch git could read as an option (``--orphan=x``, ``-f``) is
    # refused; "--" ends the arguments, so the name is never taken for a path.
    branch = _checked_ref(branch, "branch")
    cwd = await asyncio.to_thread(_get_workspace)
    await _refuse_in_install(cwd, "git_checkout")
    if not create:
        # The branch's files are written, an ignored one too: never one of
        # Kazma's own (safety/git_tree_writes). A new branch writes nothing.
        from kazma_core.safety.git_tree_writes import git_command_refusal

        refused = await asyncio.to_thread(git_command_refusal, ["checkout", branch, "--"], cwd)
        if refused:
            raise RefusedBeforeEffect(refused)
    cmd = ["git", "checkout", "-b", branch, "--"] if create else ["git", "checkout", branch, "--"]
    # The space's own environment: a person other than the admin's checkout
    # runs no post-checkout hook and no filter (S2-12 review, finding 1).
    from kazma_core.security.child_env import tool_child_env
    from kazma_core.security.git_auth import git_command_env

    env = await asyncio.to_thread(git_command_env, tool_child_env(), cwd)
    try:
        res = await run_off_loop(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=10)
        return res.stdout.strip() or res.stderr.strip()
    except Exception as e:
        return f"Error running git checkout: {e}"


async def git_merge(source_branch: str) -> str:
    """Merge a branch into the currently active local branch."""
    source_branch = _checked_ref(source_branch, "branch")
    cwd = await asyncio.to_thread(_get_workspace)
    await _refuse_in_install(cwd, "git_merge")
    from kazma_core.safety.git_tree_writes import git_command_refusal

    refused = await asyncio.to_thread(git_command_refusal, ["merge", "--", source_branch], cwd)
    if refused:
        raise RefusedBeforeEffect(refused)
    from kazma_core.security.child_env import tool_child_env
    from kazma_core.security.git_auth import git_command_env, no_verify

    env = await asyncio.to_thread(git_command_env, tool_child_env(), cwd)
    argv = ["git", "merge", "--no-edit", *no_verify(env), "--", source_branch]
    try:
        res = await run_off_loop(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=15)
        return res.stdout.strip() or res.stderr.strip()
    except Exception as e:
        return f"Error merging branch {source_branch}: {e}"


async def github_create_pr(title: str, body: str, head: str, base: str = "main") -> str:
    """Create a new Pull Request on the GitHub repository."""
    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, str):
        return owner_repo  # error message

    owner, repo = owner_repo
    client = await asyncio.to_thread(_get_shared_client)
    _no_account_here(client)
    if client is not None:
        try:
            async with client as gh:
                data = await gh.request(
                    "POST", f"/repos/{owner}/{repo}/pulls",
                    json={"title": title, "body": body, "head": head, "base": base},
                )
            return f"Successfully created Pull Request: {data.get('html_url')}"
        except Exception as e:
            return f"Error creating Pull Request: {e}"

    # Fallback: direct httpx with env-var token (headless deployment).
    token = _env_token()
    if not token:
        raise RefusedBeforeEffect("Error: No GitHub token configured. Set GITHUB_TOKEN or connect GitHub in the Web UI.")
    try:
        async with httpx.AsyncClient(verify=shared_ssl_context()) as http:
            r = await http.post(
                f"https://api.github.com/repos/{owner}/{repo}/pulls",
                json={"title": title, "body": body, "head": head, "base": base},
                headers={"Authorization": f"token {token}",
                         "Accept": "application/vnd.github.v3+json"},
            )
            if r.status_code == 201:
                return f"Successfully created Pull Request: {r.json().get('html_url')}"
            return f"Failed to create PR (status {r.status_code}): {r.text}"
    except Exception as e:
        return f"Error creating Pull Request: {e}"


async def github_merge_pr(number: int, commit_title: str | None = None, merge_method: str = "squash") -> str:
    """Merge an open Pull Request on GitHub."""
    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, str):
        return owner_repo

    owner, repo = owner_repo
    client = await asyncio.to_thread(_get_shared_client)
    _no_account_here(client)
    payload: dict[str, Any] = {"merge_method": merge_method}
    if commit_title:
        payload["commit_title"] = commit_title

    if client is not None:
        try:
            async with client as gh:
                data = await gh.request(
                    "PUT", f"/repos/{owner}/{repo}/pulls/{number}/merge",
                    json=payload,
                )
            if data.get("merged"):
                return f"Successfully merged PR #{number}: {data.get('message', 'Merged')}"
            return f"Failed to merge PR #{number}: {data.get('message', 'Unknown error')}"
        except Exception as e:
            return f"Error merging PR #{number}: {e}"

    token = _env_token()
    if not token:
        raise RefusedBeforeEffect("Error: No GitHub token configured.")
    try:
        async with httpx.AsyncClient(verify=shared_ssl_context()) as http:
            r = await http.put(
                f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}/merge",
                json=payload,
                headers={"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"},
            )
            if r.status_code == 200:
                data = r.json()
                return f"Successfully merged PR #{number}: {data.get('message', 'Merged')}"
            return f"Failed to merge PR #{number} (status {r.status_code}): {r.text}"
    except Exception as e:
        return f"Error merging PR #{number}: {e}"


async def github_create_issue(title: str, body: str, labels: list[str] | None = None) -> str:
    """Create a new Issue on GitHub."""
    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, str):
        return owner_repo

    owner, repo = owner_repo
    client = await asyncio.to_thread(_get_shared_client)
    _no_account_here(client)
    payload = {"title": title, "body": body}
    if labels:
        payload["labels"] = labels

    if client is not None:
        try:
            async with client as gh:
                data = await gh.request("POST", f"/repos/{owner}/{repo}/issues", json=payload)
            return f"Successfully created Issue #{data.get('number')}: {data.get('html_url')}"
        except Exception as e:
            return f"Error creating issue: {e}"

    token = _env_token()
    if not token:
        raise RefusedBeforeEffect("Error: No GitHub token configured.")
    try:
        async with httpx.AsyncClient(verify=shared_ssl_context()) as http:
            r = await http.post(
                f"https://api.github.com/repos/{owner}/{repo}/issues",
                json=payload,
                headers={"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"},
            )
            if r.status_code == 201:
                data = r.json()
                return f"Successfully created Issue #{data.get('number')}: {data.get('html_url')}"
            return f"Failed to create issue (status {r.status_code}): {r.text}"
    except Exception as e:
        return f"Error creating issue: {e}"


async def github_comment_issue(number: int, body: str) -> str:
    """Post a comment on a GitHub Issue or Pull Request."""
    owner_repo = await _resolve_owner_repo()
    if isinstance(owner_repo, str):
        return owner_repo

    owner, repo = owner_repo
    client = await asyncio.to_thread(_get_shared_client)
    _no_account_here(client)
    if client is not None:
        try:
            async with client as gh:
                data = await gh.request(
                    "POST", f"/repos/{owner}/{repo}/issues/{number}/comments",
                    json={"body": body},
                )
            return f"Successfully posted comment on #{number}: {data.get('html_url')}"
        except Exception as e:
            return f"Error posting comment: {e}"

    token = _env_token()
    if not token:
        raise RefusedBeforeEffect("Error: No GitHub token configured.")
    try:
        async with httpx.AsyncClient(verify=shared_ssl_context()) as http:
            r = await http.post(
                f"https://api.github.com/repos/{owner}/{repo}/issues/{number}/comments",
                json={"body": body},
                headers={"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"},
            )
            if r.status_code == 201:
                data = r.json()
                return f"Successfully posted comment on #{number}: {data.get('html_url')}"
            return f"Failed to post comment (status {r.status_code}): {r.text}"
    except Exception as e:
        return f"Error posting comment: {e}"


async def github_list_issues(repo: str | None = None, state: str = "open") -> str:
    """List issues on the repository.

    ``repo`` is optional — when omitted, the repo is inferred from the
    workspace's ``origin`` remote (consistent with ``github_create_pr``).
    Uses the shared ``GitHubClient`` when available.
    """
    from kazma_core.safety.prompt_fence import fence_untrusted

    def _ok(text: str) -> str:
        return fence_untrusted(text, source=f"github:issues:{state}")

    # Resolve repo: explicit arg → workspace remote.
    if not repo:
        owner_repo = await _resolve_owner_repo()
        if isinstance(owner_repo, str):
            return owner_repo
        slug = f"{owner_repo[0]}/{owner_repo[1]}"
    else:
        slug = repo

    params = {"state": state, "per_page": _ISSUES_PAGE}
    client = await asyncio.to_thread(_get_shared_client)
    _no_account_here(client)
    if client is not None:
        try:
            async with client as gh:
                items = await gh.request("GET", f"/repos/{slug}/issues", params=params)
                # An empty answer is checked against the repository's own
                # count before it is believed (see _format_issues).
                meta = None if _issues_of(items) else await gh.request("GET", f"/repos/{slug}")
            return _ok(_format_issues(items, state, repo_meta=meta))
        except Exception as e:
            return f"Error listing issues: {e}"

    # Fallback: direct httpx (headless).
    token = _env_token()
    headers = {"Accept": "application/vnd.github.v3+json"}
    if token:
        headers["Authorization"] = f"token {token}"
    try:
        async with httpx.AsyncClient(verify=shared_ssl_context()) as http:
            r = await http.get(
                f"https://api.github.com/repos/{slug}/issues", params=params, headers=headers,
            )
            if r.status_code != 200:
                return f"Failed to fetch issues (status {r.status_code}): {r.text}"
            items = r.json()
            meta = None
            if not _issues_of(items):
                m = await http.get(f"https://api.github.com/repos/{slug}", headers=headers)
                meta = m.json() if m.status_code == 200 else None
            return _ok(_format_issues(items, state, repo_meta=meta))
    except Exception as e:
        return f"Error listing issues: {e}"


#: One page of GitHub's issues endpoint (its maximum), and how many are shown.
_ISSUES_PAGE = 100
_ISSUES_SHOWN = 10


def _issues_of(items: Any) -> list[dict]:
    """The issues in an issues-endpoint answer: it returns pull requests too."""
    if not isinstance(items, list):
        return []
    return [i for i in items if isinstance(i, dict) and "pull_request" not in i]


def _unlisted_open_count(repo_meta: Any, items: Any) -> int:
    """Open issues and pull requests the repository counts but the answer lacks.

    ``open_issues_count`` counts both; the answer's own open pull requests
    are subtracted.
    """
    if not isinstance(repo_meta, dict):
        return 0
    try:
        counted = int(repo_meta.get("open_issues_count") or 0)
    except (TypeError, ValueError):
        return 0
    listed_prs = sum(
        1 for i in (items if isinstance(items, list) else [])
        if isinstance(i, dict) and "pull_request" in i and i.get("state", "open") == "open"
    )
    return max(0, counted - listed_prs)


def _format_issues(items: Any, state: str, *, repo_meta: Any = None) -> str:
    """Render an issues list as a compact string.

    Pull requests are dropped BEFORE the list is cut: cutting the first ten
    items first meant ten newer pull requests hid every issue. And an empty
    answer is not taken at its word when the repository counts open issues
    it did not return: GitHub gives a token that may not read issues (a
    fine-grained token without "Issues") an empty list, not an error, and
    this tool said "No open issues found." over an open issue on the live
    install (2026-09-28).
    """
    issues = _issues_of(items)
    lines = [
        f"#{i.get('number')}: {i.get('title')} ({i.get('html_url')})"
        for i in issues[:_ISSUES_SHOWN]
    ]
    if len(issues) > _ISSUES_SHOWN:
        lines.append(f"... and {len(issues) - _ISSUES_SHOWN} more")
    if lines:
        return "\n".join(lines)
    unlisted = _unlisted_open_count(repo_meta, items) if state in ("open", "all") else 0
    if unlisted:
        return (
            f"GitHub returned no {state} issues, but the repository counts {unlisted} "
            "open issue(s) or pull request(s) that were not returned. The GitHub token "
            "Kazma uses may not be allowed to read issues (a fine-grained token needs the "
            "\"Issues: Read\" permission). Do not report that there are no issues."
        )
    return f"No {state} issues found."


async def _resolve_owner_repo() -> tuple[str, str] | str:
    """Resolve (owner, repo) from the workspace git remote.

    Returns an error-message string on failure (so callers can return it
    directly). Prefers the shared gateway resolver when available.
    """
    try:
        from kazma_gateway.routers.github_client import resolve_repo, get_active_cwd  # type: ignore

        slug = await asyncio.to_thread(lambda: resolve_repo(get_active_cwd()))
        if slug:
            return slug
    except Exception:
        pass
    # Fallback: parse locally.
    cwd = await asyncio.to_thread(_get_workspace)
    try:
        from kazma_core.safety.git_read import run_read

        _code, out, _err = await asyncio.to_thread(
            run_read, ["remote", "get-url", "origin"], str(cwd), timeout=5,
        )
        url = out.strip()
        m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$", url)
        if not m:
            # The remote's address may carry a password or a token; the
            # model sees it without either (2026-12: echoed whole).
            from kazma_core.security.url_credentials import mask_url_userinfo

            return f"Could not determine owner/repo from origin remote URL: {mask_url_userinfo(url)}"
        return m.group(1), m.group(2)
    except Exception as e:
        from kazma_core.errors import described_error

        return str(described_error("Error resolving repository", e))


def _in_the_owners_space() -> bool:
    """Whether this work is the owner's space's (Spaces S1-17 part c): the
    install's GitHub App and the process environment's token are its only."""
    from kazma_core.spaces.connected_accounts import connected_space
    from kazma_core.spaces.scope import OWNER_SPACE_ID

    return connected_space() == OWNER_SPACE_ID


def _env_token() -> str:
    """The process environment's GitHub token, where the gateway's client is
    not there (headless): the owner's space's only (Spaces S1-17 part c)."""
    from kazma_core.spaces.connected_accounts import owners_environment

    return owners_environment("GITHUB_TOKEN")


def _load_no_account() -> str:
    """The one no-account sentence, shared with the follow tools."""
    from kazma_core.safety.github_follow import NO_ACCOUNT

    return NO_ACCOUNT


_NO_ACCOUNT = _load_no_account()


def _no_account_here(client: Any) -> None:
    """Refuse before any request when this space has connected no GitHub
    account (Spaces S1-17 part c, N26: until one is connected, the GitHub
    tools refuse there). The owner's space is as before: a request with no
    token goes out and GitHub answers it."""
    if not _in_the_owners_space() and (client is None or not client.has_token):
        raise RefusedBeforeEffect(_NO_ACCOUNT)


def _get_shared_client():
    """Return a GitHubClient instance if the gateway is importable, else None.

    Lazy import so this skill (in ``kazma-skills``, which depends only on
    ``kazma_core``) doesn't hard-depend on ``kazma-gateway``. When the
    gateway is present, the returned client resolves the token via
    ConfigStore (OAuth → PAT → env), closing the gap where OAuth-saved
    tokens were invisible to these tools.

    Blocking: the client reads its token when it is made (settings and vault
    reads, maybe a GitHub App token mint), so async code calls this through
    ``asyncio.to_thread`` -- the thread carries the space bound to the work.
    """
    try:
        from kazma_gateway.routers.github_client import GitHubClient  # type: ignore

        return GitHubClient()
    except Exception:
        return None


# ── Read-only GitHub API (api.github.com, GET only, pinned) ─────────────
#
# Live 2026-11-30: a question about who the owner follows that does not
# follow back had no tool. The model opened api.github.com in the browser
# and the page's security policy blocked fetch, and the turn ended with no
# answer. These two reads use the account linked to the bound space.

_API_HOST = "api.github.com"
_API_ORIGIN = "https://api.github.com"
_SECRET_QUERY = frozenset({"access_token", "token", "password", "client_secret", "secret"})
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
_PAGE_HARD = 20
_FOLLOW_HARD = 40
_BODY_CAP = 12000
_UNAUTHENTICATED = (
    "No GitHub account is linked for this space, so this read is unauthenticated. "
    "The public API allows 60 requests an hour."
)


def _token_and_owner() -> tuple[str, bool]:
    """The bound space's GitHub token, and whether this is the owner's space.

    Blocking (settings and the vault). Async callers use ``asyncio.to_thread``.
    When the gateway is importable its ``get_github_token`` is the only
    source: a non-owner space never falls through to the process environment.
    """
    owner = _in_the_owners_space()
    try:
        from kazma_gateway.routers.github_client import get_github_token
    except ImportError:
        return _env_token(), owner
    return get_github_token() or "", owner


def _scrub(text: str, token: str) -> str:
    """Drop a linked token, and its URL-encoded form, from text we return or log."""
    if not text or not token or len(token) < 8:
        return text
    cleaned = text.replace(token, "[redacted]")
    encoded = quote(token, safe="")
    if encoded and encoded != token:
        cleaned = cleaned.replace(encoded, "[redacted]")
    return cleaned


def _safe_path(url: str, token: str) -> str:
    return _scrub(urlsplit(url).path or "/", token)


def _refuse_github(reason: str) -> None:
    raise RefusedBeforeEffect("Error: Nothing was requested. " + reason)


_USER_LISTS = frozenset({
    "followers", "following", "starred", "repos", "orgs", "subscriptions",
})
_ORG_LISTS = frozenset({"repos", "public_members"})
_REPO_LISTS = frozenset({
    "stargazers", "subscribers", "forks", "contributors",
    "releases", "tags", "topics", "languages",
})
_SEARCH_LISTS = frozenset({"users", "repositories"})
#: GitHub's Link headers name an account, an organization or a repository by
#: its number: page 2 of /users/NAME/following is /user/ID/following?page=2.
#: Live 2026-11-30: follow-back stopped at exactly 100 of 142 and 136 because
#: that page was refused. Each numbered form allows the lists of its named
#: form, no more.
_NUMBERED_FORMS: dict[str, frozenset[str]] = {
    "user": _USER_LISTS,
    "organizations": _ORG_LISTS,
    "repositories": _REPO_LISTS,
}
_READ_COVERS = (
    "GitHub reads cover /user, /user/followers, /user/following, "
    "/user/following/{login}, /user/starred, /user/repos, /user/orgs, "
    "/user/subscriptions, /users/{login}, "
    "/users/{login}/{followers|following|starred|repos|orgs|subscriptions}, "
    "/orgs/{org}, /orgs/{org}/{repos|public_members}, "
    "/search/users, /search/repositories, /repos/{owner}/{repo}, and "
    "/repos/{owner}/{repo}/{stargazers|subscribers|forks|contributors|"
    "releases|tags|topics|languages}; and the same by number "
    "(/user/{id}, /organizations/{id}, /repositories/{id}), the way "
    "GitHub links the next page. Anything else is refused."
)


def _read_path_allowed(path: str) -> bool:
    """Whole-path shapes ``github_read`` may GET. Anything else is not requested."""
    parts = [piece for piece in str(path or "").split("/") if piece]
    count = len(parts)
    if count in (2, 3) and parts[0] in _NUMBERED_FORMS and re.fullmatch(r"[0-9]{1,20}", parts[1]):
        return count == 2 or parts[2] in _NUMBERED_FORMS[parts[0]]
    if count == 1:
        return parts[0] == "user"
    if count == 2 and parts[0] == "user":
        return parts[1] in _USER_LISTS
    if count == 3 and parts[0] == "user":
        return parts[1] == "following"
    if count == 2 and parts[0] == "users":
        return True
    if count == 3 and parts[0] == "users":
        return parts[2] in _USER_LISTS
    if count == 2 and parts[0] == "orgs":
        return True
    if count == 3 and parts[0] == "orgs":
        return parts[2] in _ORG_LISTS
    if count == 2 and parts[0] == "search":
        return parts[1] in _SEARCH_LISTS
    if count == 3 and parts[0] == "repos":
        return True
    if count == 4 and parts[0] == "repos":
        return parts[3] in _REPO_LISTS
    return False


def _github_get_url(method: str, raw: str) -> str:
    """A GET URL on api.github.com, rebuilt by us. Anything else is refused
    before a request: another method, another host, userinfo, a fragment, or
    a secret in the query. A Link URL is outside text and goes through here
    too, so it cannot choose an address."""
    if str(method or "").strip().upper() != "GET":
        _refuse_github("GitHub reads accept GET only.")
    text = str(raw or "").strip()
    if not text or any(ch.isspace() or ord(ch) < 32 for ch in text):
        _refuse_github("The GitHub path is empty or not a single API path.")
    if "\\" in text or text.startswith("//"):
        _refuse_github("GitHub reads stay on https://api.github.com.")
    if "://" in text:
        parts = urlsplit(text)
    else:
        if not text.startswith("/"):
            text = "/" + text
        parts = urlsplit(_API_ORIGIN + text)
    host = (parts.hostname or "").lower()
    if (parts.scheme or "").lower() != "https" or host != _API_HOST:
        _refuse_github("GitHub reads stay on https://api.github.com.")
    if parts.username or parts.password or parts.fragment:
        _refuse_github("GitHub reads stay on https://api.github.com.")
    if parts.port not in (None, 443):
        _refuse_github("GitHub reads stay on https://api.github.com.")
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    for key, _value in pairs:
        if key.lower() in _SECRET_QUERY:
            _refuse_github("A GitHub read does not take a secret in the query.")
    path = parts.path or "/"
    if not path.startswith("/") or ".." in path.split("/"):
        _refuse_github("The GitHub path is not an API path.")
    if not _read_path_allowed(path):
        _refuse_github(_READ_COVERS)
    return urlunsplit(("https", _API_HOST, path, "&".join(
        f"{key}={quote(str(value), safe='')}" for key, value in pairs
    ), ""))


def _with_per_page(url: str) -> str:
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    segments = [piece for piece in path.split("/") if piece]
    one_object = segments == ["user"] or (len(segments) == 2 and segments[0] == "users")
    if one_object:
        return url
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if any(key == "per_page" for key, _value in pairs):
        return url
    pairs.append(("per_page", "100"))
    query = "&".join(f"{key}={quote(str(value), safe='')}" for key, value in pairs)
    return urlunsplit(("https", _API_HOST, parts.path or "/", query, ""))


def _clamp_pages(value: int, hard: int) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = 1
    if count < 1:
        count = 1
    if count > hard:
        count = hard
    return count


def _next_link(header: str) -> str:
    for piece in str(header or "").split(","):
        part = piece.strip()
        if not part.startswith("<"):
            continue
        end = part.find(">")
        if end < 1:
            continue
        if re.search(r'rel="?next"?', part[end + 1:]):
            return part[1:end]
    return ""


def _github_headers(token: str) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Kazma-Agent-Framework",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


def _compact_pages(pages: list[tuple[int, str]]) -> tuple[str, bool]:
    values: list[Any] = []
    all_lists = bool(pages)
    for _status, body in pages:
        try:
            parsed = json.loads(body) if body else None
        except json.JSONDecodeError:
            all_lists = False
            values.append(body)
            continue
        values.append(parsed)
        if not isinstance(parsed, list):
            all_lists = False
    if not values:
        return "", False
    if all_lists:
        merged: list[Any] = []
        for page in values:
            merged.extend(page)
        text = json.dumps(merged, separators=(",", ":"), ensure_ascii=False)
    elif len(values) == 1:
        text = json.dumps(values[0], separators=(",", ":"), ensure_ascii=False)
    else:
        text = json.dumps(values, separators=(",", ":"), ensure_ascii=False)
    truncated = len(text) > _BODY_CAP
    return (text[:_BODY_CAP] if truncated else text), truncated


def _account_line(token: str) -> str:
    if token:
        return "Using the GitHub account linked to this space."
    return _UNAUTHENTICATED


async def _collect_pages(
    start: str, *, token: str, max_pages: int,
) -> tuple[list[tuple[int, str]], bool, str]:
    """GET ``start`` and follow Link rel=next, up to ``max_pages``.

    A next URL that is not https://api.github.com stops the walk with a
    sentence. It is not requested. A transport failure after the host was
    checked is a described error, not a refusal: the call was attempted.
    """
    from kazma_core.errors import described_error
    from kazma_core.security.pinned_request import pinned_request
    from kazma_core.web_acquire.result import AcquisitionError

    pages: list[tuple[int, str]] = []
    url = _with_per_page(start)
    note = ""
    capped = False
    headers = _github_headers(token)
    for index in range(max_pages):
        try:
            response = await pinned_request(
                "GET", url, headers=headers, timeout=20.0,
            )
        except (AcquisitionError, httpx.HTTPError, TimeoutError, OSError, ValueError) as exc:
            logger.warning(
                "[github] GET %s failed (%s)", _safe_path(url, token), type(exc).__name__,
            )
            note = str(described_error(
                "GitHub could not be reached", RuntimeError(type(exc).__name__),
            ))
            break
        body = _scrub(response.text or "", token)
        status = int(response.status_code)
        logger.info("[github] GET %s status=%s", _safe_path(url, token), status)
        pages.append((status, body))
        if status == 401 and token:
            note = (
                "The linked GitHub account was refused (HTTP 401). "
                "The read was not retried without the account."
            )
            break
        if status >= 400:
            note = "GitHub answered HTTP " + str(status) + "."
            break
        nxt = _next_link(response.headers.get("link", ""))
        if not nxt:
            break
        try:
            url = _with_per_page(_github_get_url("GET", nxt))
        except RefusedBeforeEffect as exc:
            note = str(exc)
            break
        if index + 1 >= max_pages:
            capped = True
            break
    return pages, capped, _scrub(note, token)


def _preamble(token: str, pages: list[tuple[int, str]], capped: bool, note: str, truncated: bool) -> str:
    lines = [_account_line(token), "Read " + str(len(pages)) + " page(s)."]
    if capped:
        lines.append("The read is capped: GitHub had more pages than max_pages.")
    if note:
        lines.append(note)
    if truncated:
        lines.append("The answer is truncated.")
    return _scrub("\n".join(lines), token)


async def _read_github(method: str, path: str, max_pages: int = 10) -> tuple[str, str]:
    """GET pages, or refuse before any request. Returns (preamble, compact body)."""
    url = _github_get_url(method, path)
    token, owner = await asyncio.to_thread(_token_and_owner)
    if not token and not owner:
        raise RefusedBeforeEffect(_NO_ACCOUNT)
    pages, capped, note = await _collect_pages(
        url, token=token, max_pages=_clamp_pages(max_pages, _PAGE_HARD),
    )
    body, truncated = _compact_pages(pages)
    return _preamble(token, pages, capped, note, truncated), _scrub(body, token)


def _join(preamble: str, fenced: str) -> str:
    preamble = preamble.strip()
    if fenced:
        return preamble + "\n" + fenced
    return preamble


async def github_read(path: str, max_pages: int = 10) -> str:
    """Read GitHub with GET only: a user, who they follow, who follows them, stars, or lists.

    ``path`` is an api.github.com path such as ``/users/NAME/following``,
    ``/users/NAME/followers``, ``/users/NAME/starred``, or ``/users/NAME``.
    ``max_pages`` defaults to 10 and is at most 20. Pages follow the Link
    header. Uses the GitHub account linked to this space. With no linked
    account the public API is used unauthenticated (60 requests an hour).
    Use this for any GitHub question about users, followers, following,
    stars, or lists. Do not open api.github.com in the browser.
    """
    from kazma_core.safety.prompt_fence import format_untrusted_block

    preamble, body = await _read_github("GET", path, max_pages)
    return _join(preamble, format_untrusted_block(body, source="github:api"))


def _unique_logins(items: Any) -> list[str]:
    seen: dict[str, str] = {}
    if not isinstance(items, list):
        return []
    for item in items:
        if isinstance(item, dict):
            login = str(item.get("login") or "")
        elif isinstance(item, str):
            login = item
        else:
            continue
        if not login:
            continue
        key = login.casefold()
        if key not in seen:
            seen[key] = login
    return list(seen.values())


def _diff_logins(following: list[str], followers: list[str]) -> tuple[list[str], list[str]]:
    followed = {login.casefold(): login for login in following}
    follows_us = {login.casefold(): login for login in followers}
    not_back = sorted(
        (login for key, login in followed.items() if key not in follows_us),
        key=str.casefold,
    )
    not_followed = sorted(
        (login for key, login in follows_us.items() if key not in followed),
        key=str.casefold,
    )
    return not_back, not_followed


async def _login_of(token: str, user: str) -> tuple[str, str]:
    """The login to compare, and a note when it could not be read."""
    named = (user or "").strip()
    if named:
        if not _LOGIN.fullmatch(named):
            _refuse_github("The GitHub user name is not a login.")
        return named, ""
    if not token:
        return "", (
            "The linked GitHub login cannot be read without a connected account. "
            "Connect GitHub on the Workspace page, or pass the user name. "
            + _UNAUTHENTICATED
        )
    pages, _capped, note = await _collect_pages(
        _github_get_url("GET", "/user"), token=token, max_pages=1,
    )
    login = ""
    if pages and pages[0][0] < 400:
        try:
            data = json.loads(pages[0][1])
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            login = str(data.get("login") or "")
    if not _LOGIN.fullmatch(login):
        return "", note or "The linked GitHub login could not be read."
    return login, ""


async def _one_list(token: str, path: str) -> tuple[list[str], bool, str]:
    pages, capped, note = await _collect_pages(
        _github_get_url("GET", path), token=token, max_pages=_FOLLOW_HARD,
    )
    found: list[str] = []
    complete = not capped and not note
    for status, body in pages:
        try:
            parsed = json.loads(body) if body else []
        except json.JSONDecodeError:
            complete = False
            continue
        if status >= 400 or not isinstance(parsed, list):
            complete = False
            continue
        found.extend(_unique_logins(parsed))
    # A login seen on an earlier page keeps its casing.
    return _unique_logins(found), complete, note


async def github_follow_back(user: str = "") -> str:
    """Who a GitHub account follows that does not follow back, computed in code.

    ``user`` is the login. Leave it empty to use the GitHub account linked
    to this space. Also returns who follows that account that it does not
    follow back. Both lists are sorted. Use this for any question about
    followers, following, or who does not follow back. Read-only: when some
    do not follow back it may suggest unfollowing that count, and it never
    follows or unfollows anyone. That suggestion asks for approval on its
    own call. With no linked account and no user, the linked login cannot
    be read; the public API allows 60 requests an hour.
    """
    from kazma_core.safety.prompt_fence import format_untrusted_block

    token, owner = await asyncio.to_thread(_token_and_owner)
    if not token and not owner:
        raise RefusedBeforeEffect(_NO_ACCOUNT)
    login, blocked = await _login_of(token, user)
    if blocked:
        return _join(
            _scrub(blocked, token),
            format_untrusted_block("{}", source="github:follow-back"),
        )
    following, following_done, following_note = await _one_list(
        token, "/users/" + login + "/following",
    )
    followers, followers_done, followers_note = await _one_list(
        token, "/users/" + login + "/followers",
    )
    complete = following_done and followers_done
    not_back, not_followed = _diff_logins(following, followers)
    from kazma_core.safety.github_follow import next_step_lines, partial_comparison_lines

    partial = not complete
    lines = [
        _account_line(token),
        "Compared following and followers for " + login + " in code.",
        "following: " + ("partial" if partial else str(len(following))),
        "followers: " + ("partial" if partial else str(len(followers))),
        "follows that do not follow back: " + str(len(not_back)),
        "followed by accounts it does not follow: " + str(len(not_followed)),
    ]
    if partial:
        lines.extend(partial_comparison_lines())
    else:
        lines.extend(next_step_lines(len(not_back)))
    for extra in (following_note, followers_note):
        if extra:
            lines.append(extra)
    payload = {
        "login": login,
        "complete": complete,
        "following_partial": partial,
        "followers_partial": partial,
        "following_count": len(following),
        "followers_count": len(followers),
        "not_following_back": not_back,
        "not_followed_back": not_followed,
    }
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return _join(
        _scrub("\n".join(lines), token),
        format_untrusted_block(_scrub(body, token), source="github:follow-back"),
    )


def _follow_url(login: str) -> str:
    return _API_ORIGIN + "/user/following/" + quote(login, safe="")


def _user_url(login: str) -> str:
    return _API_ORIGIN + "/users/" + quote(login, safe="")


async def _exchange(method: str, url: str, token: str) -> int | None:
    """The HTTP status, or None when no response arrived.

    The timeout is ``github_follow.REQUEST_TIMEOUT_S``, the number a started
    receipt's in-flight bound is built from: the write passes what the
    bound assumes.
    """
    from kazma_core.safety import github_follow
    from kazma_core.security.pinned_request import pinned_request
    from kazma_core.web_acquire.result import AcquisitionError

    try:
        response = await pinned_request(
            method, url, headers=_github_headers(token), timeout=github_follow.REQUEST_TIMEOUT_S,
        )
    except (AcquisitionError, httpx.HTTPError, TimeoutError, OSError, ValueError) as exc:
        logger.warning(
            "[github] %s %s failed (%s)", method, _safe_path(url, token), type(exc).__name__,
        )
        return None
    status = int(response.status_code)
    logger.info("[github] %s %s status=%s", method, _safe_path(url, token), status)
    return status


async def _relation(action: str, login: str, token: str) -> int | None:
    """This login's following state: 204, 404, another status, or None."""
    del action
    return await _exchange("GET", _follow_url(login), token)


async def _send_one(
    action: str, login: str, token: str, last_write: float | None, *, over_unknown: bool,
    before: dict[str, Any],
) -> tuple[str, float | None]:
    """Send one PUT or DELETE under a new or reused receipt. No read here.

    *before* is the receipt read before this call's GET; a slot that changed
    since then is not sent. A finish that does not land (the row was no
    longer started) is not reported as followed. The receipt line says
    unknown.
    """
    from kazma_core.safety.github_follow import _open_for_send, _pace_before_write, complete_known

    _rec, opened = await _open_for_send(action, login, before)
    if not opened:
        return ("blocked" if over_unknown else "failed"), last_write
    effect_id = str(_rec.get("slot_id") or "")
    last_write = await _pace_before_write(last_write)
    method = "PUT" if action == "follow" else "DELETE"
    outcome = await _exchange(method, _follow_url(login), token)
    if outcome is None or outcome >= 500:
        return "unknown", last_write
    if 200 <= outcome < 300:
        status = "followed" if action == "follow" else "unfollowed"
    elif outcome in (401, 403):
        # GitHub refused before acting: the token may not follow (or a rate
        # limit). Known, not done; the caller stops the batch.
        status = "refused"
    elif outcome == 404:
        status = "not found"
    else:
        status = "failed"
    recorded = await complete_known(action, login, status, effect_id=effect_id)
    if not recorded:
        return "unknown", last_write
    return status, last_write


async def _act_held(
    action: str, login: str, token: str, last_write: float | None,
) -> tuple[str, float | None]:
    """The receipt, then the read, the settle, the send and the finish. The caller holds the login.

    The receipt is read before the GET: a GET is evidence only about writes
    that ended before it was sent (``github_follow._apply_started``). A write
    still in flight is ``blocked`` without a read.
    """
    from kazma_core.safety.github_follow import _apply_started, _read_receipt

    before = await _read_receipt(action, login)
    if before.get("in_flight"):
        return "blocked", last_write
    relation = await _relation(action, login, token)
    settled = await _apply_started(action, login, before, relation)
    if settled == "blocked":
        return "blocked", last_write
    if settled == "already":
        return "already", last_write
    if settled == "resend":
        return await _send_one(action, login, token, last_write, over_unknown=True, before=before)
    if relation in (401, 403):
        return "refused", last_write
    if relation is None or relation >= 500:
        return "failed", last_write
    if action == "follow" and relation == 204:
        return "already", last_write
    if action == "unfollow" and relation == 404:
        exists = await _exchange("GET", _user_url(login), token)
        if exists == 404:
            return "not found", last_write
        if exists is not None and 200 <= exists < 300:
            return "already", last_write
        return "failed", last_write
    writing = (
        (action == "follow" and relation == 404)
        or (action == "unfollow" and relation == 204)
    )
    if not writing:
        return "failed", last_write
    return await _send_one(action, login, token, last_write, over_unknown=False, before=before)


async def _act_one(
    action: str, login: str, token: str, last_write: float | None,
) -> tuple[str, float | None]:
    """One login's status, and the clock of the last write.

    One call per login at a time in this process, follow and unfollow
    together. A started receipt is settled by a read sent after it was read,
    when it was older than the write's bound: already, one new send, or
    blocked. A young one is blocked and nothing is sent. An unknown write
    leaves its receipt started and is not called failed.
    """
    from kazma_core.safety.github_follow import LOGIN_RE, _login_section, _space

    if not LOGIN_RE.fullmatch(login):
        return "failed", last_write
    space = await asyncio.to_thread(_space)
    async with _login_section(space, login) as held:
        if not held:
            return "blocked", last_write
        return await _act_held(action, login, token, last_write)


async def _change_follows(action: str, users: list[str] | str) -> str:
    from kazma_core.safety.github_follow import (
        NO_ACCOUNT,
        REFUSED_BY_GITHUB,
        _NO_SPACE,
        linked_token,
        permission_sentence,
        prepare_logins,
        render_receipt,
    )
    from kazma_core.spaces.scope import NoSpaceBound

    plan, problem = prepare_logins(users)
    if problem or plan is None:
        raise RefusedBeforeEffect(problem or NO_ACCOUNT)
    try:
        token = await asyncio.to_thread(linked_token)
    except NoSpaceBound:
        raise RefusedBeforeEffect(_NO_SPACE) from None
    if not token:
        raise RefusedBeforeEffect(NO_ACCOUNT)
    blocked = await permission_sentence(token)
    if blocked:
        raise RefusedBeforeEffect(blocked)
    rows: list[tuple[str, str]] = []
    last_write: float | None = None
    for index, login in enumerate(plan.act):
        status, last_write = await _act_one(action, login, token, last_write)
        rows.append((login, status))
        if status == "refused":
            # GitHub refused this account (permission or rate limit): the
            # rest would be refused the same way, so they are not sent.
            rows.extend((rest, "not sent") for rest in plan.act[index + 1:])
            break
    text = render_receipt(action, rows, extra=plan.extra)
    if any(status == "refused" for _login, status in rows):
        text += "\n" + REFUSED_BY_GITHUB
    return _scrub(text, token)


async def github_follow(users: list[str] | str) -> str:
    """Follow GitHub users with the account linked to this space.

    ``users`` is one login or many. A bare string is one login. Asks you to
    approve the whole list first, on your own channel; nothing is followed
    until you approve. One card names the first 50 logins and a count of the
    rest. At most 50 logins are followed per call. A list over 500 is refused
    before the card.
    """
    return await _change_follows("follow", users)


async def github_unfollow(users: list[str] | str) -> str:
    """Unfollow GitHub users with the account linked to this space.

    ``users`` is one login or many. A bare string is one login. Asks you to
    approve the whole list first, on your own channel; nothing is unfollowed
    until you approve. One card names the first 50 logins and a count of the
    rest. At most 50 logins are unfollowed per call. A list over 500 is
    refused before the card.
    """
    return await _change_follows("unfollow", users)
