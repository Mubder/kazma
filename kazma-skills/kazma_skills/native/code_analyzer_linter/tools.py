"""Code Analyzer Linter Native Skill — tools for linting, formatting, and running tests."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import tempfile

from kazma_core.agent.tool_scope import resolve_in_scope
from kazma_core.tools.file_write import _get_workspace

# `subprocess` stays imported for TimeoutExpired / PIPE; every RUN goes
# through run_off_loop so a 60s pytest does not freeze the whole server
# (audit 2026-09-16 F-4).
from kazma_skills.native._subprocess import run_off_loop
from kazma_core.agent.tool_refusal import RefusedBeforeEffect

logger = logging.getLogger(__name__)


async def lint_code(path: str) -> str:
    """Execute static checks on Python files using ruff linter to detect errors and unused imports.

    Args:
        path: Path to the file or directory to lint.

    Returns:
        Structured linter warnings or success messages.
    """
    p, scope_err = await resolve_in_scope(path, "searches")
    if scope_err:
        return scope_err

    if not p.exists():
        return f"Error: Path not found: {path}"

    ruff_path = shutil.which("ruff")
    if not ruff_path:
        # Fallback to basic python compile check
        if p.is_file() and p.suffix == ".py":
            import py_compile
            try:
                py_compile.compile(str(p), doraise=True)
                return f"[py_compile Fallback] File compiled successfully. No syntax errors in: {path}"
            except py_compile.PyCompileError as e:
                return f"[py_compile Fallback] Syntax error in file: {e}"
        return "Error: ruff linter command not found. Run 'pip install ruff' to enable complete static checks."

    # In the workspace, with no cache: run from the server's folder, ruff
    # left .ruff_cache in Kazma's install (safety/install_edits).
    cmd = [ruff_path, "check", "--no-cache", str(p)]
    try:
        workspace = await asyncio.to_thread(_get_workspace)
        # At Low integrity while Kazma's tools run there: it reads the
        # project's configuration, which Low tools can write.
        from kazma_core.security.low_integrity import low_command

        cmd = await asyncio.to_thread(low_command, cmd, tool="ruff_check", cwd=str(workspace))
        res = await run_off_loop(cmd, cwd=str(workspace), capture_output=True, text=True, timeout=30)
        # ruff check returns exit code 1 if errors found, which is normal behavior
        output = res.stdout.strip() or res.stderr.strip()
        if res.returncode == 0:
            return f"Linter passed! No issues detected in: {path}\n{output}"
        return f"Linter found potential issues (Exit code {res.returncode}):\n{output}"
    except Exception as e:
        logger.error("Error executing ruff check on %s: %s", path, e)
        return f"Error executing linter: {e}"


async def format_code(path: str) -> str:
    """Format source code files using ruff format to maintain styling guidelines.

    Args:
        path: Path to the file or directory to format.

    Returns:
        Success or failure message.
    """
    p, scope_err = await resolve_in_scope(path, "writes")
    if scope_err:
        raise RefusedBeforeEffect(scope_err)

    if not p.exists():
        raise RefusedBeforeEffect(f"Error: Path not found: {path}")

    ruff_path = shutil.which("ruff")
    if not ruff_path:
        raise RefusedBeforeEffect("Error: ruff formatter command not found. Run 'pip install ruff' to enable code formatting.")

    # In the workspace, with no cache (see lint_code).
    cmd = [ruff_path, "format", "--no-cache", str(p)]
    try:
        workspace = await asyncio.to_thread(_get_workspace)
        # At Low integrity while Kazma's tools run there: it writes files in a
        # folder Low tools can plant a junction in.
        from kazma_core.security.low_integrity import low_command

        cmd = await asyncio.to_thread(low_command, cmd, tool="ruff_format", cwd=str(workspace))
        res = await run_off_loop(cmd, cwd=str(workspace), capture_output=True, text=True, timeout=30)
        output = res.stdout.strip() or res.stderr.strip()
        if res.returncode == 0:
            return f"Formatting successfully completed on: {path}\n{output}"
        return f"Formatting failed (Exit code {res.returncode}):\n{output}"
    except Exception as e:
        logger.error("Error formatting code on %s: %s", path, e)
        return f"Error formatting code: {e}"


async def run_unit_tests(test_path: str) -> str:
    """Execute tests in the test path using pytest and return a structured summary of successes or traceback errors.

    Args:
        test_path: Path to the test file or folder.

    Returns:
        pytest execution summary.
    """
    p, scope_err = await resolve_in_scope(test_path, "searches")
    if scope_err:
        raise RefusedBeforeEffect(scope_err)

    if not p.exists():
        raise RefusedBeforeEffect(f"Error: Test path not found: {test_path}")

    # Never Kazma's own install (live 2026-12-01: a test run there left
    # folders that broke the deploy): neither the folder pytest runs in, nor
    # the tests it imports, nor a folder holding the install's code (its tests
    # and conftest.py would run). What pytest would reach above the workspace
    # is cut off below (pytest_isolation_args).
    from kazma_core.safety.install_edits import collected_install_refusal, refuse_install_path
    from kazma_core.safety.install_guard_boot import guarded_pytest_command

    workspace = await asyncio.to_thread(_get_workspace)
    for place in (workspace, p):
        await asyncio.to_thread(refuse_install_path, place, door="run_unit_tests", runs=True,
                                tool="run_unit_tests")
    collected = await asyncio.to_thread(collected_install_refusal, p, door="run_unit_tests",
                                        tool="run_unit_tests")
    if collected:
        raise RefusedBeforeEffect(collected)

    # A test run leaves nothing in the project: pytest's temporary folders
    # go to a fresh folder outside it, removed after, and no cache is
    # written. A run named ``kazma`` used to put ``.pytest_tmp_run_skills_tests``
    # in the folder it ran in; on live 2026-12-01 that folder, readable only
    # by the sandbox, broke the deploy's image build.
    scratch = await asyncio.to_thread(tempfile.mkdtemp, prefix="kazma_tests_")
    basetemp = os.path.join(scratch, "basetemp")

    try:
        # This interpreter's pytest, with the install guard in its process
        # (the tests are code the model may have written: a write into the
        # install, a process or a native call is refused as it happens), held
        # to the workspace and out of the install's configuration and
        # conftest.py (safety/install_guard_boot, install_edits).
        guarded = await asyncio.to_thread(guarded_pytest_command, workspace, [p],
                                          scratch=scratch, tool="run_unit_tests")
        cmd = [*guarded, str(p), "-v", "--basetemp", basetemp]
        # Limit test suite execution to 60 seconds to prevent hanging
        # In the workspace, like shell_exec: the server's own working
        # directory is the Kazma install, and relative imports and fixtures
        # belong to the project being tested.
        res = await run_off_loop(
            cmd, cwd=str(workspace), capture_output=True, text=True, timeout=60
        )
        output = res.stdout.strip()
        err = res.stderr.strip()
        combined = f"{output}\n{err}".strip()
        if len(combined) > 12000:
            combined = combined[:6000] + "\n\n[... TRUNCATED MIDDLE CONTENT ...]\n\n" + combined[-6000:]
        return f"Test results (Exit code {res.returncode}):\n{combined}"
    except subprocess.TimeoutExpired:
        return "Error: Test suite execution timed out (limit: 60s)."
    except Exception as e:
        logger.error("Error running pytest on %s: %s", test_path, e)
        return f"Error running tests: {e}"
    finally:
        from kazma_core.safety.install_guard_boot import remove_guard_folder

        await asyncio.to_thread(remove_guard_folder, scratch)
