"""Starting code Kazma did not write with the install guard in its process.

``safety/install_guard`` is a PEP 578 audit hook; this module builds what a
child process runs first to install it: the guard's source (a child imports
nothing of Kazma's, and ``python_exec``'s runner runs isolated), run in a
module that never enters ``sys.modules``, and the guard's settings from the
one answer for the install's code (``store_registry``) and this machine's
names. Every place Kazma starts such code uses it:

- ``python_exec`` on the host: the boot at the top of its runner
  (``tools/code_exec``), strict, no process may start;
- every pytest run it starts: :func:`guarded_pytest_command` (a wrapper
  that installs the guard, then runs pytest in the same process), which
  also carries ``install_edits.pytest_isolation_args`` (gate: every product
  function that starts pytest uses it). A test may start a Python of this
  install: the guard's ``sitecustomize`` folder is on its ``PYTHONPATH``, so
  the child runs under the same guard;
- pytest and mypy through ``shell_exec`` (pytest imports the tests, mypy
  its plugins): :func:`guard_site_folder`, a ``sitecustomize`` the child's
  interpreter runs at its start through ``PYTHONPATH``.

The owner's switch (``install_edits.install_changes_approved``) lets a call
a human approved on its own card change the install: its process then gets
no install roots. Starting other programs and native code stay refused.
"""

from __future__ import annotations

import functools
import logging
import os
import sys
from collections.abc import Iterable
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["guard_bootstrap", "guard_site_folder", "guard_spec", "guarded_pytest_command",
           "remove_guard_folder"]

_BOOT = '''\
# Kazma's install guard (safety/install_guard), before anything else runs.
def _kazma_install_guard_boot():
    import types
    _module = types.ModuleType("_kazma_install_guard")
    exec(compile(%s, "<kazma install guard>", "exec"), _module.__dict__)
    _module.install(%s)


_kazma_install_guard_boot()
del _kazma_install_guard_boot
'''

_PYTEST_MAIN = '''
import os as _os
import sys as _sys

_sys.path.insert(0, _os.getcwd())  # as ``python -m pytest``: the project's modules import
import pytest as _pytest

raise SystemExit(_pytest.main(_sys.argv[1:]))
'''

_NEXT_SITECUSTOMIZE = '''

def _kazma_next_sitecustomize():
    """Run the sitecustomize this one hides, if any."""
    import importlib.machinery
    import importlib.util
    import os
    import sys

    here = os.path.normcase(os.path.dirname(os.path.abspath(__file__)))
    rest = [p for p in sys.path if os.path.normcase(os.path.abspath(p or ".")) != here]
    spec = importlib.machinery.PathFinder.find_spec("sitecustomize", rest)
    if spec is not None and spec.loader is not None:
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # it takes this one's place
        spec.loader.exec_module(module)


_kazma_next_sitecustomize()
del _kazma_next_sitecustomize
'''


def _interpreters() -> list[str]:
    """This install's Python executables, resolved: the ones a guarded
    process may start (a child of one runs this install's site and so its
    guard)."""
    found: list[str] = []
    places = (getattr(sys, "_base_executable", ""), getattr(sys, "executable", ""),
              os.path.join(sys.base_prefix, "python.exe"),
              os.path.join(sys.base_prefix, "bin", "python3"))
    for place in places:
        if place and os.path.isfile(place):
            resolved = os.path.realpath(place)
            if resolved not in found:
                found.append(resolved)
    return found


def guard_spec(*, tool: str | None, strict: bool = False,
               site_folder: str | Path = "") -> dict[str, object]:
    """The guard's settings for a process a call of *tool* starts: the
    install's code roots (each also as it resolves, a junction's target),
    its checkout and code entries, this machine's names, this install's
    interpreters and *site_folder* (where a Python child finds the guard;
    none: no process may start). With the owner's switch on and this call
    approved on its own card, no roots. Blocking (settings, the file system,
    the machine's names)."""
    from kazma_core.safety.install_edits import install_changes_approved
    from kazma_core.safety.local_paths import machine_names
    from kazma_core.store_registry import (
        INSTALL_CODE_ENTRIES,
        _install_code_roots,
        install_checkout_root,
    )

    roots: list[str] = []
    checkout = ""
    if not install_changes_approved(tool):
        for root in _install_code_roots():
            roots.append(str(root))
            try:
                resolved = str(root.resolve())
            except (OSError, RuntimeError, ValueError):
                continue
            if resolved not in roots:
                roots.append(resolved)
        found = install_checkout_root()
        checkout = str(found) if found is not None else ""
    folder = os.path.realpath(str(site_folder)) if site_folder else ""
    return {"roots": roots, "checkout": checkout, "entries": sorted(INSTALL_CODE_ENTRIES),
            "names": machine_names().as_data(), "interpreters": _interpreters(),
            "site_folder": folder, "strict": strict}


@functools.lru_cache(maxsize=1)
def _source() -> str:
    from kazma_core.safety import install_guard

    return Path(install_guard.__file__).read_text(encoding="utf-8")


def guard_bootstrap(spec: dict[str, object]) -> str:
    """Python source that installs the guard with *spec* in the process
    that runs it, using nothing of Kazma's and leaving no module behind.
    Blocking (reads the source once)."""
    return _BOOT % (repr(_source()), repr(spec))


def _write_site(folder: Path, spec: dict[str, object]) -> None:
    """The ``sitecustomize`` that carries the guard into a child, read-only:
    a guarded process may not change it (the guard holds its folder as
    install code, so a write, a mode change, a move or a delete of it or of
    the folder holding it is refused), and nothing else is meant to."""
    import stat

    folder.mkdir(parents=True, exist_ok=True)
    site = folder / "sitecustomize.py"
    site.write_text(guard_bootstrap(spec) + _NEXT_SITECUSTOMIZE, encoding="utf-8")
    site.chmod(stat.S_IREAD)


def remove_guard_folder(folder: str | Path) -> None:
    """Remove a scratch folder that holds a guard's read-only
    ``sitecustomize`` (its read-only flag cleared first); what cannot be
    removed is said. Blocking."""
    import shutil
    import stat

    def clear_and_retry(function, path, _info) -> None:  # type: ignore[no-untyped-def]
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            function(path)
        except OSError:
            logger.warning("[install_guard] a scratch file could not be removed: %s", path)

    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=clear_and_retry)
    else:  # pragma: no cover - 3.11
        shutil.rmtree(folder, onerror=clear_and_retry)
    if os.path.lexists(folder):
        logger.warning("[install_guard] a scratch folder was left: %s", folder)


def guarded_pytest_command(
    cwd: str | Path, tests: Iterable[str | Path] = (), *, scratch: str | Path,
    tool: str | None,
) -> list[str]:
    """The command that runs pytest in *cwd* on *tests* with the guard in
    its process and out of Kazma's install's configuration
    (``install_edits.pytest_isolation_args``): this interpreter, a wrapper
    written into *scratch* (a folder of the caller's, outside every project)
    that installs the guard and then runs pytest; a Python child a test
    starts carries the guard (a ``sitecustomize`` in *scratch*). Append the
    tests and pytest's own options. Blocking."""
    from kazma_core.safety.install_edits import pytest_isolation_args

    tests = list(tests)
    site = Path(scratch) / "kazma_guard_site"
    spec = guard_spec(tool=tool, site_folder=site)
    _write_site(site, spec)
    wrapper = Path(scratch) / "kazma_guarded_pytest.py"
    wrapper.write_text(guard_bootstrap(spec) + _PYTEST_MAIN, encoding="utf-8")
    # At Windows' Low integrity level while the owner's switch is on
    # (security/low_integrity): *scratch* is labelled Low and is the run's
    # temporary folder; the tests read the project and write there.
    from kazma_core.security.low_integrity import low_command

    return low_command([sys.executable, "-P", str(wrapper),
                        *pytest_isolation_args(cwd, tests, scratch=scratch)],
                       tool="pytest", scratch=[scratch], temp=Path(scratch) / "tmp")


def guard_site_folder(folder: str | Path, *, tool: str | None) -> Path:
    """Write a ``sitecustomize.py`` that installs the guard into *folder*
    (a fresh folder of the caller's) and return it, for ``PYTHONPATH``: a
    Python program started with it (pytest, mypy) installs the guard at its
    start, then runs any sitecustomize it hides; a Python child it starts
    carries the guard too. Blocking."""
    place = Path(folder)
    _write_site(place, guard_spec(tool=tool, site_folder=place))
    return place
