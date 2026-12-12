"""Run staged Ruff or an explicit pytest gate from the shared project venv."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parent))

import wt_pytest  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: run_gates.py [--ruff] <args...>", file=sys.stderr)
        return 2
    if argv[0] != "--ruff":
        return wt_pytest.main(["--no-header", *argv])
    python = wt_pytest.find_python()
    ruff = python.with_name("ruff.exe" if python.suffix == ".exe" else "ruff")
    with wt_pytest.isolated_env() as env:
        return subprocess.call([str(ruff), "check", *argv[1:]], cwd=wt_pytest.REPO_ROOT, env=env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
