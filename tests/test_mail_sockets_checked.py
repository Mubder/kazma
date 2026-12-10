"""Gate: every mail connection and raw TCP connection in the product is a
checked one, or declared with why no member can choose where it goes
(2026-12).

A member's mail account opened ``imaplib.IMAP4_SSL`` / ``poplib.POP3_SSL`` /
``smtplib.SMTP`` to any host and port; ``tests/test_chosen_urls_fetched_pinned.py``
scans HTTP clients only, so nothing saw it. Every IMAP, POP and SMTP client
must come from ``kazma_core.security.ssrf_mail`` (which connects to the
address ``ssrf.checked_mail_address`` answers, the name kept for TLS). This
reads every git-listed module of the six packages and finds each call of, or
class built on, ``imaplib.IMAP4*``, ``poplib.POP3*``, ``smtplib.SMTP*`` /
``LMTP`` and ``socket.create_connection``, however imported. Anything
outside ``ssrf_mail`` must be in :data:`DECLARED` with its reason.

Negative controls: a planted module with a bare ``imaplib.IMAP4_SSL``, one
importing ``SMTP`` by name, one subclassing ``poplib.POP3_SSL``.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("kazma-core/kazma_core", "kazma-ui/kazma_ui", "kazma-gateway/kazma_gateway",
            "kazma-skills/kazma_skills", "kazma-cli/kazma_cli", "kazma-tui/kazma_tui")

#: What opens a connection to a host and port someone named.
CONNECTORS = {
    "imaplib": {"IMAP4", "IMAP4_SSL", "IMAP4_stream"},
    "poplib": {"POP3", "POP3_SSL"},
    "smtplib": {"SMTP", "SMTP_SSL", "LMTP"},
    "socket": {"create_connection"},
}

#: The one module that may build them: it connects to a checked address.
CHECKED = "kazma-core/kazma_core/security/ssrf_mail.py"

#: Every other connection, by (module, what it calls), and why no member
#: chooses its address.
DECLARED = {
    ("kazma-core/kazma_core/guard_dependencies.py", "socket.create_connection"):
        "a probe of this machine's own port (127.0.0.1) at the guard's start",
    ("kazma-core/kazma_core/postgres_service.py", "socket.create_connection"):
        "the install's own Postgres address, from the owner's configuration",
    ("kazma-core/kazma_core/postgres_upgrade.py", "socket.create_connection"):
        "a probe of this machine's own Postgres port (127.0.0.1) during an upgrade the owner runs",
    ("kazma-core/kazma_core/server_port.py", "socket.create_connection"):
        "whether Kazma's own port is taken on this machine, at start",
    ("kazma-cli/kazma_cli/install.py", "socket.create_connection"):
        "the install command the owner runs on this machine: whether its own services answer",
}


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Local name -> dotted name, for the modules and names this cares about."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in CONNECTORS:
                    names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module in CONNECTORS:
            for alias in node.names:
                if alias.name in CONNECTORS[node.module]:
                    names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _dotted(node: ast.AST, names: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return names.get(node.id, "")
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value, names)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _is_connector(dotted: str) -> bool:
    module, _, name = dotted.partition(".")
    return name in CONNECTORS.get(module, set())


def connections(source: str, module: str) -> set[tuple[str, str]]:
    """Every (module, connector) *source* calls or builds a class on."""
    tree = ast.parse(source)
    names = _aliases(tree)
    found: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        targets = [node.func] if isinstance(node, ast.Call) else (
            list(node.bases) if isinstance(node, ast.ClassDef) else [])
        for target in targets:
            dotted = _dotted(target, names)
            if _is_connector(dotted):
                found.add((module, dotted))
    return found


def _product_modules() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "--", *(f"{p}/*.py" for p in PACKAGES)], cwd=ROOT,
                            capture_output=True, text=True, check=True).stdout.split()
    return listed


def _all_connections() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for name in _product_modules():
        found |= connections((ROOT / name).read_text(encoding="utf-8", errors="replace"), name)
    return found


def test_every_mail_and_tcp_connection_is_checked_or_declared() -> None:
    found = _all_connections()
    stray = sorted(site for site in found if site[0] != CHECKED and site not in DECLARED)
    assert not stray, (
        "a mail or TCP connection to an address someone named: build it from "
        f"kazma_core.security.ssrf_mail, or declare why no member chooses it: {stray}")
    gone = sorted(set(DECLARED) - found)
    assert not gone, f"declared but no longer in the source (drop the entry): {gone}"
    # The gate sees what it guards: the checked clients themselves.
    assert {(CHECKED, f"{m}.{c}") for m, c in (("imaplib", "IMAP4_SSL"), ("poplib", "POP3_SSL"),
                                               ("smtplib", "SMTP"), ("smtplib", "SMTP_SSL"))} <= found


def test_the_mail_backends_build_only_checked_clients() -> None:
    backends = "kazma-skills/kazma_skills/native/email_manager/backends/"
    for name in ("imap_smtp.py", "pop_smtp.py"):
        source = (ROOT / backends / name).read_text(encoding="utf-8")
        assert not connections(source, name), name
        assert "from kazma_core.security.ssrf_mail import" in source, name


def test_negative_control_bare_clients_are_found() -> None:
    planted = {
        "a.py": "import imaplib\n\ndef open_box(h, p):\n    return imaplib.IMAP4_SSL(h, p, timeout=45)\n",
        "b.py": "from smtplib import SMTP as Mailer\n\ndef send(h, p):\n    with Mailer(h, p) as s:\n        pass\n",
        "c.py": "import poplib\n\nclass Box(poplib.POP3_SSL):\n    pass\n",
        "d.py": "import socket as s\n\ndef probe(h, p):\n    s.create_connection((h, p))\n",
        "e.py": "import smtplib\n\ndef said(exc):\n    raise smtplib.SMTPException('x')\n",
    }
    found = set()
    for module, source in planted.items():
        found |= connections(source, module)
    assert found == {("a.py", "imaplib.IMAP4_SSL"), ("b.py", "smtplib.SMTP"), ("c.py", "poplib.POP3_SSL"),
                     ("d.py", "socket.create_connection")}
