"""Run staged Ruff or an explicit pytest gate from the shared project venv."""
from __future__ import annotations

import subprocess
import sys
import tomllib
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
    paths = argv[1:]
    if paths[:1] == ["--select"]:
        config = tomllib.loads((wt_pytest.REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        rules = config["tool"]["ruff"]["lint"]["select"]
        if paths[1:3] != [",".join(rules), "--"]:
            print("The staged Ruff selection must match pyproject.toml", file=sys.stderr)
            return 2
        paths = paths[3:]
    elif paths[:1] == ["--"]:
        paths = paths[1:]
    with wt_pytest.isolated_env() as env:
        # Treat even a staged name starting with '-' or '@' as a literal path.
        names = [str(wt_pytest.REPO_ROOT / name) for name in paths or ["."]]
        files = wt_pytest.argument_file(env, names)
        return subprocess.call([str(ruff), "check", "--", files], cwd=wt_pytest.REPO_ROOT, env=env)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
