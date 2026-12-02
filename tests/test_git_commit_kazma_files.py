"""git_commit never stages one of Kazma's own files.

2026-11 review, the sibling of shell_exec reading a folder that holds
Kazma's secret files: on an install whose workspace IS its install folder,
``git_commit`` without ``files`` ran ``git add .``, and a secret file the
repository does not ignore (``restic.pass`` is not in Kazma's
``.gitignore``) went into the index and the next commit, where ``git_diff``
and ``git_log`` print it. Now the tool asks git what it would stage
(``git add --dry-run``, which changes nothing) and refuses, before anything
is staged, when that holds one of Kazma's files.

Since 2026-12-01 (safety/install_edits, section 37) a commit to Kazma's own
install is refused before that, by the install rule, unless the owner's
switch is on and this call was approved on its own chat card. So the secret
rule is proven where it is still the one that answers: a project repository
outside the install holding a copy of a Kazma secret (secret by name
anywhere), and the install itself with the change approved. The install
rule's own case is ``tests/test_install_edits_refused.py``; the last test
here pins the order.
"""

from __future__ import annotations

import shutil
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from kazma_core.agent.tool_refusal import RefusedBeforeEffect

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

SECRET = "demo-restic-passphrase"


@dataclass(frozen=True)
class Repo:
    root: Path
    is_install: bool

    @contextmanager
    def approved(self):
        """For the install: this git_commit approved on its own chat card, what
        the install rule asks once the owner's switch is on. A project outside
        the install needs no approval, so nothing is bound there."""
        if not self.is_install:
            yield
            return
        from kazma_core.safety.call_authority import CallAuthority, _hitl_approved_ctx

        token = _hitl_approved_ctx.set(CallAuthority("git_commit", consumed=True))
        try:
            yield
        finally:
            _hitl_approved_ctx.reset(token)


def _plant(tmp_path: Path, monkeypatch, where: str) -> Repo:
    """An install at ``tmp_path/install`` (the folder the packages run from),
    and a repository holding ``restic.pass`` and ``notes.txt``: the install
    itself (``where="install"``) or a project beside it (``"project"``)."""
    from kazma_core import git_identity, paths
    from kazma_core.security.child_env import tool_child_env

    install = tmp_path / "install"
    (install / "kazma-data" / "workspace").mkdir(parents=True)
    monkeypatch.setenv("KAZMA_DATA_DIR", str(install / "kazma-data"))
    monkeypatch.setenv("KAZMA_USER_HOME", str(install / ".kazma"))
    monkeypatch.setattr(paths, "installed_project_root", lambda: install)
    monkeypatch.setattr(paths, "get_project_root", lambda: install)
    monkeypatch.setattr(git_identity, "get_bot_identity", lambda: None)
    root = install if where == "install" else tmp_path / "project"
    root.mkdir(exist_ok=True)
    env = tool_child_env()
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "t@example.com"],
        ["git", "config", "user.name", "t"],
    ):
        subprocess.run(cmd, cwd=root, check=True, env=env)
    if where == "install":
        (root / ".gitignore").write_text("kazma-data/\n.kazma/\n", encoding="utf-8")
    (root / "restic.pass").write_text(SECRET + "\n", encoding="utf-8")
    (root / "notes.txt").write_text("hello\n", encoding="utf-8")
    return Repo(root=root, is_install=where == "install")


@pytest.fixture(params=["project", "install"], ids=["a project outside the install",
                                                    "the install, its change approved"])
def repo(request, tmp_path, monkeypatch) -> Repo:
    planted = _plant(tmp_path, monkeypatch, request.param)
    if planted.is_install:
        from kazma_core.safety import install_edits

        monkeypatch.setattr(install_edits, "install_edits_allowed", lambda: True)
    return planted


def _staged(root) -> str:
    return subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=root,
                          capture_output=True, text=True).stdout


async def test_committing_everything_refuses_a_kazma_secret(repo):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_skills.native.git_github_manager.tools import git_commit

    async with workspace_path_scope(repo.root):
        with repo.approved(), pytest.raises(RefusedBeforeEffect) as refused:
            await git_commit("everything")
    assert "restic.pass" in str(refused.value)
    assert "Kazma's own install" not in str(refused.value)
    assert SECRET not in str(refused.value)
    assert _staged(repo.root) == ""


async def test_naming_the_secret_is_refused_and_a_plain_file_commits(repo):
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_skills.native.git_github_manager.tools import git_commit

    async with workspace_path_scope(repo.root):
        with repo.approved():
            with pytest.raises(RefusedBeforeEffect) as refused:
                await git_commit("secret", files=["restic.pass"])
            assert "Kazma's own install" not in str(refused.value)
            assert _staged(repo.root) == ""
            await git_commit("notes", files=["notes.txt"])
    log = subprocess.run(["git", "log", "--name-only", "--format=%s"], cwd=repo.root,
                         capture_output=True, text=True).stdout
    assert "notes.txt" in log and "restic.pass" not in log


def test_control_git_itself_would_stage_the_secret(repo):
    """Negative control: without the check, ``git add .`` stages it."""
    from kazma_core.security.child_env import tool_child_env

    subprocess.run(["git", "add", "."], cwd=repo.root, check=True, env=tool_child_env())
    assert "restic.pass" in _staged(repo.root)


async def test_in_the_install_the_install_rule_answers_first(tmp_path, monkeypatch):
    """The owner's switch off (the default): a commit in Kazma's own install is
    refused as a change to the install, before git is asked what it would
    stage, and nothing is staged."""
    from kazma_core.ide.workspace_scope import workspace_path_scope
    from kazma_skills.native.git_github_manager.tools import git_commit

    planted = _plant(tmp_path, monkeypatch, "install")
    async with workspace_path_scope(planted.root):
        with pytest.raises(RefusedBeforeEffect) as refused:
            await git_commit("everything")
    assert "Kazma's own install" in str(refused.value)
    assert SECRET not in str(refused.value)
    assert _staged(planted.root) == ""
