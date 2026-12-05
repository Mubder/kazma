#!/usr/bin/env python
"""Spaces' second lock on Kazma's Postgres (S4-01): its rules, by hand.

``kazma_core.db.row_security`` holds the rules: which of Kazma's tables is a
space's (a policy), which the install's, and what the role ``kazma_space`` may
do on each. Nothing arms the lock yet; this is how the owner (or a session
preparing the arming) looks at a database and puts the rules in place:

* ``check`` -- the catalog against the rules, both ways (role, membership,
  function, row security, policies, rights, the schema), and each table
  against what Kazma makes: that reference is made in a scratch database
  on the same server and dropped (Kazma's login needs CREATEDB). Changes
  nothing in Kazma's own database.
* ``rows`` -- every row whose space the registry does not know, by table and
  space (review M6): such rows would be no space's once armed. Reads only, as
  the owner; ``--known`` names the spaces instead of reading the registry.
* ``prove`` -- ``check`` and ``rows``, then a connection as the space role:
  each space's table is under row security, raises with no space set, and
  shows nothing of a space that does not exist. Reads only (every statement
  on the space connection is rolled back).
* ``apply`` -- what is missing, as the tables' owner: the role when the login
  may make it, the function, row security, policies, rights; then every
  checkpoint row gets its thread's space (the backfill, from this install's
  thread records). Asks first (``--yes`` does not). A table another session
  holds is left and said.

The address is this install's (``KAZMA_DATABASE_URL``, read from its
``.env`` as the server reads it), or the one held by the environment variable
``--url-from`` names -- never an address on the command line, where its
password would be in the process list and the shell's history (§26 D). Its
password is never printed. This command's own lines never print the address;
Kazma's ``[log]`` lines (below) may name the server and the login, as
kazma.log does, with any password masked.

``rows`` and ``prove`` count and group every space's table in full, the
checkpoints' included: on a live install, run them when it is idle.

Kazma's warnings and errors print on this console as ``[log]`` lines, masked
(``logging_config.command_console``): a finding "logged under the ref above"
is there, never in the install's kazma.log, which this command does not
write.

Usage (repo root, the dev checkout's Python)::

    python scripts/row_security.py check
    python scripts/row_security.py rows
    python scripts/row_security.py prove
    python scripts/row_security.py apply --url-from KAZMA_SCRATCH_URL

Exit code: 0 when the answer is clean (or the rules were put in place whole),
1 otherwise.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import NoReturn

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def _url(variable: str | None) -> str:
    """This install's address, or the one in the environment variable named.

    This install's own files are read either way: the backfill trusts its
    thread records on its own database only (``availability.is_kazma_database``),
    and with ``--url-from`` naming that very database, unread files made it
    "another database", backfilled nothing and said so in a note (step 4 delta
    review N3). The variable is read before them, as the shell holds it."""
    import os

    from kazma_core.db.backend import get_database_url
    from kazma_core.env_files import load_env_files

    named = (os.environ.get(variable) or "").strip() if variable else ""
    load_env_files(include_cwd=False)
    return named if variable else (get_database_url() or "")


class _Parser(argparse.ArgumentParser):
    """argparse, whose errors never repeat an address typed on the command
    line: a refused ``--url postgresql://user:password@...`` came back on
    stderr, password included (§26 D; step 2 delta review N3)."""

    def error(self, message: str) -> NoReturn:
        from kazma_core.security.url_credentials import mask_urls_in_text

        if message.startswith("unrecognized arguments"):
            message = ("unrecognized arguments (not repeated here: one may hold a password); another "
                       "database's address is read only from --url-from VARIABLE")
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {mask_urls_in_text(message)}\n")


def _known(given: str | None) -> set[str]:
    if given is not None:
        return {s.strip() for s in given.split(",") if s.strip()}
    from kazma_core.diagnostic_scope import read_only_diagnostic
    from kazma_core.spaces import identity

    with read_only_diagnostic("scripts/row_security.py"):
        return set(identity.read_registry()["spaces"])


def _print_findings(found: list) -> int:
    blocking = [f for f in found if f.blocking]
    for f in found:
        print(f"  [{'MISSING' if f.blocking else 'note'}] {f.subject}: {f.problem}")
        if f.fix:
            print(f"        fix: {f.fix}")
    print(f"{len(blocking)} difference(s) from the rules." if blocking else "Every table holds its rule.")
    return len(blocking)


def _print_strays(strays: list) -> int:
    for s in strays:
        print(f"  {s.table}: {s.rows} row(s) of {s.space!r} ({s.why})")
    print(f"{len(strays)} group(s) of rows whose space is unknown." if strays
          else "Every row's space is one the registry knows.")
    return len(strays)


def main(argv: list[str] | None = None) -> int:
    # No abbreviations: ``--url`` must not pass for ``--url-from`` (step 2 review L4).
    parser = _Parser(description=__doc__.split("\n", 1)[0], allow_abbrev=False)
    parser.add_argument("action", choices=("check", "rows", "prove", "apply"))
    parser.add_argument("--url-from", metavar="VARIABLE",
                        help="the environment variable that holds the database's address (default: this install's)")
    parser.add_argument("--known", help="the spaces there are, comma-separated (default: the registry's)")
    parser.add_argument("--yes", action="store_true", help="apply without asking")
    args = parser.parse_args(argv)
    # stderr too: Kazma's [log] lines go there, a finding's words with them.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    # Kazma's warnings and errors on this console, masked, one line each: a
    # finding that says "logged under the ref above" means here (2026-12-05;
    # it named kazma.log, which this command never writes).
    from kazma_core.logging_config import command_console

    command_console()
    url = _url(args.url_from)
    if args.url_from and not url:
        print(f"The environment variable {args.url_from} is not set, or empty: no address to read.",
              file=sys.stderr)
        return 1
    if not url.startswith(("postgres://", "postgresql://")):
        print("Kazma's database is not Postgres here: there is no second lock to look at.", file=sys.stderr)
        return 1
    import psycopg
    from kazma_core.db import row_security

    try:
        if args.action == "check":
            return 1 if _print_findings(row_security.check(url, reference=True)) else 0
        if args.action == "rows":
            return 1 if _print_strays(row_security.space_rows(url, _known(args.known))) else 0
        if args.action == "prove":
            proof = row_security.prove(url, _known(args.known))
            _print_findings(proof.findings)
            _print_strays(proof.strays)
            for failure in proof.failed:
                print(f"  [FAILED] {failure}")
            for problem in proof.copies:
                print(f"  [MEMORY] {problem}")
            for note in proof.notes:
                print(f"  [note] {note}")
            print("The lock holds." if proof.holds else "The lock does not hold: it must not be armed.")
            return 0 if proof.holds else 1
        if not args.yes:
            print("This puts the second lock's rules in place in that database (the owner sees every row as "
                  "before). Type yes to go on: ", end="", flush=True)
            try:
                answer = input().strip().lower()
            except EOFError:
                answer = ""
            if answer != "yes":
                print("Nothing was changed.")
                return 1
        done = row_security.apply(url)
    except (psycopg.Error, OSError) as exc:
        print(f"the database could not be read: {type(exc).__name__}", file=sys.stderr)
        return 1
    if done.refused:
        print(f"Nothing was changed: {done.refused}")
        return 1
    for change in done.changed:
        print(f"  {change}")
    for problem in done.unresolved:
        print(f"  [NOT IN PLACE] {problem}")
    for note in done.notes:
        if note != done.not_backfilled:
            print(f"  [NOTE] {note}")
    for table in done.left:
        print(f"  [LEFT] {table}: its lock was not had in time; run this again when Kazma is idle")
    if not done.complete:
        print("The rules are not all in place.")
    elif not done.not_backfilled:
        print("The rules are in place.")
    if done.not_backfilled:
        # One message, and not a success (second delta review L2).
        print("NOT BACKFILLED. The rules are in place, but this is not the database this install's own address "
              "names (compared by server and database), so no checkpoint row was given its thread's space. "
              "Before arming, run apply with this install's own address.")
    return 0 if done.complete and not done.not_backfilled else 1


if __name__ == "__main__":
    sys.exit(main())
