"""``kazma setup integrity``: Kazma's tools at Windows' Low integrity level.

The owner's trial of an operating-system boundary (2 Dec 2026): with the
switch ``security.tool_integrity`` on, every process that runs code Kazma did
not write starts at Low integrity, and Windows refuses it every write to a
file labelled higher -- Kazma's install first -- whatever its code does
(:mod:`kazma_core.security.low_integrity`).

* ``kazma setup integrity`` labels the workspace folders and the tool home
  Low (``icacls <folder> /setintegritylevel (OI)(CI)low``) and records them
  (:mod:`kazma_core.security.low_integrity_setup`). A folder inside Kazma's
  install, or one holding it, the data folder, the interpreter or the
  account's home, is refused and named.
* ``--on`` then runs the probe (a Low child must be refused a write to a
  planted file and allowed one in a Low folder) and turns the switch on;
  refused while a workspace folder could not be labelled (the workspace
  must leave Kazma's folder first). ``--off`` turns it off.
* ``--check`` reports the switch, the folders and the probe; changes nothing.
* ``--undo`` turns the switch off and restores Medium on every recorded
  folder.

Windows only; elsewhere it says so and changes nothing.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable

_ROLE = {"workspace": "workspace", "tool_home": "tool home"}


def add_integrity_parser(sub) -> None:
    parser = sub.add_parser("integrity", help="run Kazma's tools at Windows' Low integrity level: label "
                                              "the folders they write in, turn the switch on or off")
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask before acting")
    parser.add_argument("--check", action="store_true", help="report only; change nothing")
    parser.add_argument("--dry-run", action="store_true", help="print the commands; run nothing")
    parser.add_argument("--on", action="store_true",
                        help="after labelling, run the probe and turn security.tool_integrity on")
    parser.add_argument("--off", action="store_true", help="turn security.tool_integrity off; label nothing")
    parser.add_argument("--undo", action="store_true",
                        help="turn the switch off and restore Medium on every folder setup labelled")


def _say(text: str = "") -> None:
    print(text, flush=True)


def _mark(ok: bool | None) -> str:
    return "ok" if ok else ("??" if ok is None else "NO")


def _confirm(question: str, *, yes: bool, ask: Callable[[str], str]) -> bool:
    if yes:
        return True
    from kazma_cli.setup import _ask

    return _ask(ask, f"{question} [y/N] ").strip().lower() in ("y", "yes")


def _report(*, probe: bool) -> int:
    from kazma_core.security import low_integrity as li

    state = li.status()
    result = li.probe() if probe else None
    passed, message, fix = li.report_words(state, result)
    switch = "unreadable" if state.on is None else ("on" if state.on else "off")
    _say(f"  switch security.tool_integrity: {switch}")
    for folder in state.folders:
        _say(f"  {_mark(folder not in state.unmarked):4} labelled Low: {folder}")
    if result is not None:
        _say(f"  {_mark(result.passed):4} probe: {result.reason() or 'refused up, allowed in a Low folder'}")
    _say(message)
    _say(f"Next: {fix}")
    return 0 if passed else 1


def run(options, *, ask: Callable[[str], str] = input, run_command=subprocess.run) -> int:
    """``kazma setup integrity``; the exit code."""
    from kazma_core.security import low_integrity as li
    from kazma_core.security import low_integrity_setup as setup

    if not li.supported():
        _say("Integrity levels are a Windows protection: nothing to do on this system.")
        return 0
    if options.off:
        setup.set_switch(False)
        _say("security.tool_integrity is off: tools start at Kazma's own level again "
             "(the server reads it within 15 seconds).")
        return 0
    if options.undo:
        recorded = li.recorded_folders()
        _say("This turns security.tool_integrity off and restores Medium on:")
        for folder in recorded or ["(no folder recorded)"]:
            _say(f"  {folder}")
        if options.dry_run:
            for folder in recorded:
                _say(f'  icacls "{folder}" /setintegritylevel (OI)(CI)medium')
            return 0
        if not _confirm("Go ahead?", yes=options.yes, ask=ask):
            _say("Nothing changed.")
            return 1
        results = setup.undo(run=run_command)
        for folder, ok, detail in results:
            _say(f"  {_mark(ok):4} {folder}: {detail}")
        return 0 if all(ok for _f, ok, _d in results) else 1
    if options.check:
        return _report(probe=True)

    folders = setup.plan()
    _say("Folders Kazma's tools write in, to be labelled Low:")
    for item in folders:
        state = "Low already" if item.low_now else ("refused: " + item.refusal if item.refusal else "to label")
        _say(f"  {_mark(item.refusal is None):4} {_ROLE[item.role]}: {item.path} ({state})")
    _say("Each run's own temporary folder is labelled as the run starts; the system's temporary "
         "folder itself is not.")
    allowed = [item for item in folders if item.refusal is None]
    if options.dry_run:
        for item in allowed:
            _say(f'  icacls "{item.path}" /setintegritylevel (OI)(CI)low')
        return 0
    if allowed and not _confirm("Label these folders Low?", yes=options.yes, ask=ask):
        _say("Nothing changed.")
        return 1
    results = setup.label_folders(folders, run=run_command)
    for folder, ok, detail in results:
        granted = " (your account was given the right to label it: WRITE_OWNER)" if "WRITE_OWNER" in detail else ""
        _say(f"  {_mark(ok):4} {folder}: {'labelled Low' + granted if ok else detail}")
    failed =[folder for folder, ok, _ in results if not ok]
    if not options.on:
        if not failed:
            _say("Done. Turn the switch on with: kazma setup integrity --on")
        return 0 if not failed else 1
    workspaces_failed = [item.path for item in folders
                         if item.role == "workspace" and item.path in failed]
    if workspaces_failed or any(item.role == "tool_home" and item.path in failed for item in folders):
        _say("The switch stays off: tools would be refused in a folder that is not labelled "
             "(each one's reason is above; a workspace inside Kazma's folder must move out first).")
        return 1
    result = li.probe()
    if not result.passed:
        _say(f"The switch stays off: the probe failed ({result.reason()}).")
        return 1
    setup.set_switch(True)
    _say("security.tool_integrity is on: Kazma's tools start at Low integrity "
         "(the server reads it within 15 seconds).")
    return 0
