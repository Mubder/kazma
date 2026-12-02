"""Starting code Kazma did not write with the install guard in its process.

``safety/install_guard`` is a PEP 578 audit hook; this module builds what a
child process runs first to install it: the guard's source and
``safety/local_paths``' (a child imports nothing of Kazma's, and
``python_exec``'s runner runs isolated), and the guard's settings from the
one answer for the install's code (``store_registry``) and this machine's
names. Every place Kazma starts such code uses it:

- ``python_exec`` on the host: the boot at the top of its runner
  (``tools/code_exec``), strict;
- every pytest run it starts: :func:`guarded_pytest_command` (a wrapper
  that installs the guard, then runs pytest in the same process), which
  also carries ``install_edits.pytest_isolation_args`` (gate: every product
  function that starts pytest uses it);
- pytest and mypy through ``shell_exec`` (pytest imports the tests, mypy
  its plugins): :func:`guard_site_folder`, a ``sitecustomize`` the child's
  interpreter runs at its start through ``PYTHONPATH``.

The owner's switch (``install_edits.install_changes_approved``) lets a call
a human approved on its own card change the install: its process then gets
no install roots. Starting a process and native code stay refused.
"""

from __future__ import annotations

import functools
import logging
import sys
from collections.abc import Iterable
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["guard_bootstrap", "guard_site_folder", "guard_spec", "guarded_pytest_command"]

_BOOT = '''\
# Kazma's install guard (safety/install_guard), before anything else runs.
def _kazma_install_guard_boot():
    import sys
    import types
    for _name, _source in %s.items():
        _module = types.ModuleType(_name)
        _module.__file__ = "<" + _name + ">"
        sys.modules[_name] = _module
        exec(compile(_source, _module.__file__, "exec"), _module.__dict__)
    sys.modules["_kazma_install_guard"].install(%s, sys.modules["_kazma_local_paths"])


_kazma_install_guard_boot()
del _kazma_install_guard_boot
'''

_PYTEST_MAIN = '''
import os as _os
import sys as _sys

_sys.path[0] = _os.getcwd()  # as ``python -m pytest``: the project's own modules import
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
        spec.loader.exec_module(module)


_kazma_next_sitecustomize()
del _kazma_next_sitecustomize
'''


def guard_spec(*, tool: str | None, strict: bool = False) -> dict[str, object]:
    """The guard's settings for a process a call of *tool* starts: the
    install's code roots (each also as it resolves, a junction's target),
    its checkout and code entries, this machine's names. With the owner's
    switch on and this call approved on its own card, no roots. Blocking
    (settings, the file system, the machine's names)."""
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
    return {"roots": roots, "checkout": checkout, "entries": sorted(INSTALL_CODE_ENTRIES),
            "names": machine_names().as_data(), "processes": True, "strict": strict}


@functools.lru_cache(maxsize=1)
def _sources() -> dict[str, str]:
    from kazma_core.safety import install_guard, local_paths

    return {"_kazma_local_paths": Path(local_paths.__file__).read_text(encoding="utf-8"),
            "_kazma_install_guard": Path(install_guard.__file__).read_text(encoding="utf-8")}


def guard_bootstrap(spec: dict[str, object]) -> str:
    """Python source that installs the guard with *spec* in the process
    that runs it, using nothing of Kazma's. Blocking (reads the sources
    once)."""
    return _BOOT % (repr(_sources()), repr(spec))


def guarded_pytest_command(
    cwd: str | Path, tests: Iterable[str | Path] = (), *, scratch: str | Path,
    tool: str | None,
) -> list[str]:
    """The command that runs pytest in *cwd* on *tests* with the guard in
    its process and out of Kazma's install's configuration
    (``install_edits.pytest_isolation_args``): this interpreter, a wrapper
    written into *scratch* (a folder of the caller's, outside every project)
    that installs the guard and then runs pytest. Append the tests and
    pytest's own options. Blocking."""
    from kazma_core.safety.install_edits import pytest_isolation_args

    tests = list(tests)
    wrapper = Path(scratch) / "kazma_guarded_pytest.py"
    wrapper.write_text(guard_bootstrap(guard_spec(tool=tool)) + _PYTEST_MAIN, encoding="utf-8")
    return [sys.executable, str(wrapper), *pytest_isolation_args(cwd, tests, scratch=scratch)]


def guard_site_folder(folder: str | Path, *, tool: str | None) -> Path:
    """Write a ``sitecustomize.py`` that installs the guard into *folder*
    (a fresh folder of the caller's) and return it, for ``PYTHONPATH``: a
    Python program started with it (pytest, mypy) installs the guard at its
    start, then runs any sitecustomize it hides. Blocking."""
    place = Path(folder)
    place.mkdir(parents=True, exist_ok=True)
    (place / "sitecustomize.py").write_text(
        guard_bootstrap(guard_spec(tool=tool)) + _NEXT_SITECUSTOMIZE, encoding="utf-8")
    return place
