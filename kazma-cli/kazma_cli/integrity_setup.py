"""``kazma setup integrity``: Kazma's tools at Windows' Low integrity level.

The owner's trial of an operating-system boundary (2 Dec 2026): with the
switch ``security.tool_integrity`` on and this machine's marker armed, every
process that runs code Kazma did not write starts at Low integrity, and
Windows refuses it every write to a file labelled higher -- Kazma's install
first -- whatever its code does (:mod:`kazma_core.security.low_integrity`).

* ``kazma setup integrity`` labels the admin's projects folder and the tool
  home Low, and Kazma's data folder, secret files and container engine keys
  no-read-up, recording each change for the undo
  (:mod:`kazma_core.security.low_integrity_setup`). Each workspace row is
  shown with its space; one outside the projects folder, and any folder the
  allow-list refuses, is named with why.
* ``--on`` then runs the probe and turns tools at Low on (the switch and the
  marker); refused while a folder could not be labelled. ``--off`` turns it
  off (the record stays for the undo).
* ``--check`` reports the switch, the marker, the labels and the probe;
  changes nothing.
* ``--undo`` turns it off and puts back exactly what setup changed.

Windows only; elsewhere it says so and changes nothing.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable

_ROLE = {"projects": "projects folder", "workspace": "workspace", "tool_home": "tool home",
         "secret_folder": "secret folder", "secret_file": "secret file"}


def add_integrity_parser(sub) -> None:
    parser = sub.add_parser("integrity", help="run Kazma's tools at Windows' Low integrity level: label "
                                              "what they may write and what they may not read, turn the "
                                              "switch on or off")
    parser.add_argument("-y", "--yes", action="store_true", help="do not ask before acting")
    parser.add_argument("--check", action="store_true", help="report only; change nothing")
    parser.add_argument("--dry-run", action="store_true", help="print the plan; change nothing")
    parser.add_argument("--on", action="store_true",
                        help="after labelling, run the probe and turn tools at Low on")
    parser.add_argument("--off", action="store_true", help="turn tools at Low off; label nothing")
    parser.add_argument("--undo", action="store_true",
                        help="turn it off and put back exactly what setup changed")


def _say(text: str = "") -> None:
    from kazma_core.errors import redact_secrets

    print(redact_secrets(text), flush=True)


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
    result = li.probe(state.secrets) if probe else None
    passed, _message, fix = li.report_words(state, result)
    switch = "unreadable" if state.on is None else ("on" if state.on else "off")
    marker = "unreadable" if state.armed is None else ("armed" if state.armed else "not armed")
    _say(f"  switch security.tool_integrity: {switch}; this machine's marker: {marker}")
    for folder in state.folders:
        _say(f"  {_mark(folder not in state.unmarked):4} labelled Low: {folder}")
    if state.secrets:
        protected = len(state.secrets) - len(state.secrets_open)
        _say(f"  {_mark(not state.secrets_open):4} no-read-up: {protected}/{len(state.secrets)} protected")
    if result is not None:
        _say(f"  {_mark(result.passed):4} probe")
    _say("Integrity checks passed." if passed else "Integrity checks failed. See the security report for details.")
    _say(f"Next: {fix}")
    return 0 if passed else 1


def _show_plan(targets) -> None:
    _say("What Kazma's tools may write (labelled Low) and may not read (labelled no-read-up):")
    for number, item in enumerate(targets, start=1):
        space = f" [space {item.space}]" if item.space else ""
        state = "refused: " + item.refusal if item.refusal else item.state
        _say(f"  [{number}] {_mark(item.refusal is None):4} {_ROLE[item.role]}{space}: {item.path} ({state})")
    _say("Each run's own temporary folder is labelled as the run starts; the system's temporary "
         "folder itself is not.")


def run(options, *, ask: Callable[[str], str] = input, run_command=subprocess.run) -> int:
    """``kazma setup integrity``; the exit code."""
    from kazma_core.security import low_integrity as li
    from kazma_core.security import low_integrity_setup as setup

    if not li.supported():
        _say("Integrity levels are a Windows protection: nothing to do on this system.")
        return 0
    if options.off:
        setup.set_switch(False)
        _say("Tools at Low integrity are off: tools start at Kazma's own level again (the server reads "
             "it within 15 seconds). `kazma setup integrity --undo` puts the labels back.")
        return 0
    if options.undo:
        from kazma_core.security import low_integrity_marker as lm

        marker = lm.read() or lm.Marker()
        _say("This turns tools at Low off and puts back what setup changed:")
        for change in marker.journal or [lm.Change("(nothing recorded)", "")]:
            _say(f"  {change.kind:10} {change.path}")
        if options.dry_run:
            return 0
        if not _confirm("Go ahead?", yes=options.yes, ask=ask):
            _say("Nothing changed.")
            return 1
        results = setup.undo(run=run_command)
        for path, ok, detail in results:
            _say(f"  {_mark(ok):4} {path}: {detail}")
        return 0 if all(ok for _p, ok, _d in results) else 1
    if options.check:
        return _report(probe=True)

    targets = setup.plan()
    _show_plan(targets)
    if options.dry_run:
        return 0
    if any(t.labels for t in targets) and not _confirm("Label these?", yes=options.yes, ask=ask):
        _say("Nothing changed.")
        return 1
    results = setup.apply(targets, run=run_command)
    for number, (target, ok, detail) in enumerate(results, start=1):
        # The plan above identifies what the operator approved. A refusal
        # from a later check can include a private path or command output.
        label = _ROLE[target.role] if target.secret else str(target.path)
        if not ok:
            status = "label not applied; review the setup plan and permissions"
        elif "WRITE_OWNER" in detail:
            status = "label applied with WRITE_OWNER"
        else:
            status = "label applied" if target.labels else "unchanged"
        _say(f"  [{number}] {_mark(ok):4} {label}: {status}")
    failed = [target for target, ok, _ in results if not ok]
    if not options.on:
        if not failed:
            _say("Done. Turn tools at Low on with: kazma setup integrity --on")
        return 0 if not failed else 1
    blocking = [t for t in failed if t.role in ("projects", "tool_home") or t.secret]
    if blocking:
        _say("Tools at Low stay off: a folder they need, or a secret they must not read, is not "
             "labelled. Review the setup plan and permissions.")
        return 1
    state = li.status()
    result = li.probe(state.secrets)
    if not result.passed:
        _say("Tools at Low stay off: the probe failed. See the security report for details.")
        return 1
    setup.set_switch(True)
    _say("Tools at Low integrity are on: Kazma's tools start at Low (the server reads it within "
         "15 seconds).")
    if failed:
        _say("Workspace rows outside the projects folder stay unlabelled: tools refuse to start there.")
    return 0
