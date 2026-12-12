"""Run a focused pytest command against this checkout with private scratch space."""
from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-cli", "kazma-tui", "kazma-skills")


def find_python() -> Path:
    """Prefer the explicit override, then local, linked or shared environments."""
    override = os.environ.get("KAZMA_GATE_PYTHON", "").strip()
    if override:
        return Path(override)
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            cwd=REPO_ROOT, capture_output=True, text=True)
    roots = [REPO_ROOT]
    if common.returncode == 0:
        roots.append(Path(common.stdout.strip()).parent)
    if os.name == "nt":
        roots.append(Path("G:/GitHubRepos/kazma"))
    for root in roots:
        for folder in (".venv", "venv"):
            python = root / folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if python.is_file():
                return python
    return Path(sys.executable)


def checkout_path(root: Path) -> str:
    return os.pathsep.join(map(str, [root, *(root / name for name in PACKAGES)]))


def temp_root() -> Path:
    """A checkout-local TMP from an older builder prompt must not leak through."""
    local = os.environ.get("LOCALAPPDATA")
    # Shared plan and lock names need a user-owned parent on Unix.
    fallback = Path.home() / ("AppData/Local/Temp" if os.name == "nt" else ".cache/kazma-verification")
    root = Path(local) / "Temp" if local else fallback
    if root.resolve().is_relative_to(REPO_ROOT):
        root = fallback
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def temp_vars(path: Path) -> dict[str, str]:
    return dict.fromkeys(("TMP", "TEMP", "TMPDIR", "PYTEST_DEBUG_TEMPROOT"), str(path))


@contextlib.contextmanager
def isolated_env() -> Iterator[dict[str, str]]:
    """Own exactly one directory. Never reuse or clean another process's path."""
    base = temp_root() / "kazma-wt-pytest"
    base.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix=f"{REPO_ROOT.name}-{os.getpid()}-", dir=base))
    try:
        yield {**os.environ, **temp_vars(path), "PYTHONPATH": checkout_path(REPO_ROOT),
               "PYTHONIOENCODING": "utf-8"}
    finally:
        # Git leaves read-only objects in test repos on Windows. Only retry
        # unlinking regular files inside this process's private directory.
        def retry_unlink(func, name, error):
            if func is not os.unlink or not isinstance(error[1], PermissionError) or Path(name).is_symlink():
                raise error[1]
            os.chmod(name, stat.S_IWRITE)
            func(name)

        try:
            shutil.rmtree(path, onerror=retry_unlink)
        except OSError as exc:
            print(f"[wt_pytest] could not remove {path}: {exc}", file=sys.stderr)


def argument_file(env: dict[str, str], args: list[str]) -> str:
    """Give pytest and Ruff one argument per line in this invocation's private directory."""
    if any(arg.startswith("@") or arg.splitlines() != [arg] for arg in args):
        raise ValueError("Expected a single-line argument, not a nested argument file")
    path = Path(env["TEMP"]) / "args.txt"
    path.write_text("".join(arg + "\n" for arg in args), encoding="utf-8")
    return "@" + str(path)


def main(argv: list[str]) -> int:
    with isolated_env() as env:
        env["PYTHONUTF8"] = "1"
        args = argument_file(env, argv)
        return subprocess.call([str(find_python()), "-P", "-m", "pytest", "-q", "-p", "no:cacheprovider", args],
                               cwd=REPO_ROOT, env=env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
