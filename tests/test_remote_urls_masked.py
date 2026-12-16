"""A git remote's address is shown without its password or token (2026-12).

A repository writes its remotes itself, and a remote added by hand can carry
a credential in its address (``https://user:password@host/...``, or a token
alone as the user name). ``/api/github/status`` and the git tool's owner and
repository lookup echoed the address whole when it failed the GitHub
pattern -- exactly the hand-made remote a credential sits in -- and
``kazma update`` printed it in its refusal.

Behaviour: each echo, with a planted remote, says nothing of the credential
(and the same address without one still reads). Gate: every function in the
product that reads a remote's address from git is declared here, either as
one that never shows it or with the function that shows it, which must mask
it through ``url_credentials.mask_url_userinfo``; a planted reader and a
planted unmasked echo are the negative controls.
"""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import pytest

#: Credentials that must never appear in an answer (none is a real secret).
PASSWORD = "demo-remote-password-77"
TOKEN = "demo-remote-token-88"

REMOTES = (
    f"https://alice:{PASSWORD}@git.example.org/team/project.git",
    f"https://{TOKEN}@gitlab.example.org/team/project.git",
    f"https://bob:p@ss-{PASSWORD}@git.example.org/team/project.git",
)


def _repo(tmp_path: Path, remote: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "remote.origin.url", remote], check=True)
    return repo


def _leaks(text: str) -> bool:
    return PASSWORD in text or TOKEN in text or "p@ss" in text


# ── behaviour ──────────────────────────────────────────────────────────────


def test_the_masker_hides_every_form_of_credential():
    from kazma_core.security.url_credentials import mask_url_userinfo

    for remote in REMOTES:
        shown = mask_url_userinfo(f"Failed to parse: {remote}")
        assert not _leaks(shown), shown
        assert urlsplit(shown.removeprefix("Failed to parse: ")).hostname == urlsplit(remote).hostname
    # Negative control: what carries no credential is left as it was.
    for plain in ("git@github.com:team/project.git", "ssh://git@github.com/team/project",
                  "https://git.example.org/team/project.git?x=a@b"):
        assert mask_url_userinfo(plain) == plain


@pytest.mark.parametrize("remote", REMOTES)
async def test_the_status_route_never_echoes_a_remotes_credential(tmp_path, monkeypatch, remote):
    import kazma_gateway.routers.github as gh

    repo = _repo(tmp_path, remote)
    monkeypatch.setattr(gh, "_workspace_cwd", lambda: str(repo))
    response = await gh.github_status()
    body = response.body.decode("utf-8")
    assert '"is_github":false' in body.replace(" ", ""), body
    assert not _leaks(body), body
    assert urlsplit(json.loads(body)["remote_url"]).hostname == urlsplit(remote).hostname


@pytest.mark.parametrize("remote", REMOTES)
async def test_the_git_tool_never_echoes_a_remotes_credential(tmp_path, monkeypatch, remote):
    import kazma_gateway.routers.github_client as client
    from kazma_skills.native.git_github_manager import tools

    repo = _repo(tmp_path, remote)
    monkeypatch.setattr(client, "resolve_repo", lambda _cwd=None: None)
    monkeypatch.setattr(tools, "_get_workspace", lambda: str(repo))
    said = await tools._resolve_owner_repo()
    assert isinstance(said, str) and "Could not determine" in said, said
    assert not _leaks(said), said


def test_the_update_refusal_never_prints_a_remotes_credential():
    from kazma_cli.update import _shown_remote

    for remote in REMOTES:
        assert not _leaks(_shown_remote(remote.lower())), remote


# ── the gate: every reader of a remote's address is declared ──────────────

_ROOTS = ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-tui", "kazma-cli", "kazma-skills", "scripts")

#: Masks a remote's address for showing.
_MASKER = "mask_url_userinfo"

#: Every function that reads a remote's address from git: None when it never
#: shows the address (with why, in the comment), else the function that
#: shows it, which must mask it.
READERS: dict[tuple[str, str], tuple[str, str] | None] = {
    # Shows it: the status route's answer when the address is not GitHub's.
    ("kazma-gateway/kazma_gateway/routers/github.py", "github_status"):
        ("kazma-gateway/kazma_gateway/routers/github.py", "github_status"),
    # Compares it with the asked repository; says only "Already open locally".
    ("kazma-gateway/kazma_gateway/routers/github.py", "clone_repo"): None,
    # Parses it into (owner, repo); the address itself is never returned.
    ("kazma-gateway/kazma_gateway/routers/github_client.py", "resolve_repo"): None,
    # Parses it into "owner/repo".
    ("kazma-core/kazma_core/ide/env_context.py", "detect_repo_slug"): None,
    # Shows it: the owner and repository lookup's answer to the model.
    ("kazma-skills/kazma_skills/native/git_github_manager/tools.py", "_resolve_owner_repo"):
        ("kazma-skills/kazma_skills/native/git_github_manager/tools.py", "_resolve_owner_repo"),
    # Pushes to it by address; git's output, which may quote it, is shown.
    ("kazma-skills/kazma_skills/native/git_github_manager/tools.py", "_git_sync"):
        ("kazma-skills/kazma_skills/native/git_github_manager/tools.py", "_git_sync"),
    # Returns it to the update's trust check, whose refusal prints it.
    ("kazma-cli/kazma_cli/update.py", "_origin_remote_url"):
        ("kazma-cli/kazma_cli/update.py", "do_git_update"),
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--", *(f"{root}/*.py" for root in _ROOTS)],
        cwd=_repo_root(), capture_output=True, text=True, check=True,
    ).stdout.split()
    return [p for p in out if "/tests/" not in p and not p.startswith("tests/")]


def _reads_a_remote(text: str) -> bool:
    return "get-url" in text or ("remote." in text and ".url" in text)


def _functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


def _own_nodes(func: ast.AST):
    """The nodes of *func*'s own body (a lambda is part of it; a nested
    function is its own)."""
    stack = list(ast.iter_child_nodes(func))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _strings(func: ast.AST) -> list[str]:
    """The string literals of *func*'s own body, its docstring left out (a
    mention is not a read); an f-string's literal parts joined."""
    body = getattr(func, "body", [])
    doc = body[0].value if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) else None
    found: list[str] = []
    for node in _own_nodes(func):
        if node is doc:
            continue
        if isinstance(node, ast.JoinedStr):
            found.append("".join(
                v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)
            ))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append(node.value)
    return found


def readers_in(source: str) -> set[str]:
    """The functions in *source* that read a remote's address."""
    return {f.name for f in _functions(ast.parse(source)) if any(_reads_a_remote(s) for s in _strings(f))}


def _calls(func: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Call):
            f = node.func
            names.add(f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", ""))
    return names


def masks(source: str, name: str) -> bool:
    """True when function *name* in *source* masks: it calls the masker, or a
    function of the same file that does."""
    tree = ast.parse(source)
    funcs = {f.name: f for f in _functions(tree)}
    wrappers = {n for n, f in funcs.items() if _MASKER in _calls(f)}
    func = funcs.get(name)
    return func is not None and bool(_calls(func) & (wrappers | {_MASKER}))


def test_every_reader_of_a_remotes_address_is_declared():
    root = _repo_root()
    found: set[tuple[str, str]] = set()
    for rel in _tracked():
        text = (root / rel).read_text(encoding="utf-8")
        if "remote" not in text:
            continue
        found |= {(rel, name) for name in readers_in(text)}
    assert found - set(READERS) == set(), (
        "a function reads a remote's address from git: declare it in READERS -- None when it never "
        f"shows the address, else the function that shows it (masked): {sorted(found - set(READERS))}"
    )
    assert set(READERS) - found == set(), f"declared but gone: {sorted(set(READERS) - found)}"


def test_every_function_that_shows_one_masks_it():
    root = _repo_root()
    for reader, shower in READERS.items():
        if shower is None:
            continue
        source = (root / shower[0]).read_text(encoding="utf-8")
        assert masks(source, shower[1]), f"{shower} shows the address of {reader} unmasked"


# ── negative controls: the gate sees what it must ─────────────────────────


def test_control_a_new_reader_is_found():
    planted = (
        "def where_is_origin(cwd):\n"
        "    return run(['git', 'config', '--get', 'remote.origin.url'], cwd=cwd).stdout\n"
        "def other(remote):\n"
        "    return run(['git', 'config', f'remote.{remote}.url'])\n"
        "def mention():\n"
        "    '''reads git config remote.origin.url in a docstring only'''\n"
    )
    assert readers_in(planted) == {"where_is_origin", "other"}


def test_control_the_old_unmasked_echo_fails_the_gate():
    old = (
        "async def _resolve_owner_repo():\n"
        "    url = run(['git', 'remote', 'get-url', 'origin']).stdout\n"
        "    return f'Could not determine owner/repo from origin remote URL: {url}'\n"
    )
    assert not masks(old, "_resolve_owner_repo")
    new = old.replace("{url}", "{mask_url_userinfo(url)}")
    assert masks(new, "_resolve_owner_repo")
