"""Kazma CLI main entry point."""

from __future__ import annotations

import warnings

warnings.filterwarnings("ignore", category=FutureWarning, module="typing_extensions")

import os

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

import logging

logging.getLogger("huggingface_hub").setLevel(logging.ERROR)

import sys
from pathlib import Path

from kazma_cli.banner import check_config, show_banner, show_help_brief, show_status

logger = logging.getLogger(__name__)

__all__ = ["main"]


def _print_utf8() -> None:
    """Print UTF-8 whatever the console's code page (2026-11, FA-225).

    Kazma's own text has em dashes, arrows and Arabic. On a Windows console
    or pipe in cp1252, ``kazma doctor`` died on its first em dash with a
    UnicodeEncodeError. A character the terminal cannot show is replaced,
    never a crash.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            continue


def main() -> None:
    """CLI entry point — supports wizard, hub, and docs commands."""
    _print_utf8()
    # Run as a tenant, the way an HTTP request does.
    #
    # Vault secrets are tenant-scoped, and everything saved through Settings
    # is written under the web request's tenant ("default" on a single-user
    # install). `retrieve` falls back tenant -> global and deliberately not
    # the reverse, so a CLI with no tenant reads None for every key the UI
    # holds. `kazma doctor` consequently reported the operator's DeepSeek key
    # as unreadable while it sat in this very vault, decrypting fine
    # (2026-09-16). A diagnostic that cannot see what the app sees is worse
    # than no diagnostic.
    #
    # KAZMA_TENANT_ID overrides for the multi-tenant case; the ContextVar is
    # set for the whole process and never reset, which is what we want for a
    # one-shot command.
    import os as _os

    # Every subcommand sees the installation's .env — doctor and migrate read
    # KAZMA_VAULT_KEY straight from os.environ. This used to happen as a side
    # effect of importing kazma_core, from a package-relative path.
    from kazma_core.env_files import load_env_files

    # `kazma mcp` is started by editors and MCP clients in whatever folder
    # they have open, and `kazma ask` runs inside a workspace: a .env there is
    # the folder's, not the operator's (audit 2026-10-26 AUD-084).
    _sub = next((a for a in sys.argv[1:] if not a.startswith("-")), "")
    # user_home() runs inside load_env_files, before the subcommand. On
    # self-check that call must not create the home folder: the command
    # reports a missing, empty, or mistyped install and leaves it untouched.
    from contextlib import nullcontext

    from kazma_core.diagnostic_scope import read_only_diagnostic

    _diag = read_only_diagnostic("kazma self-check") if _sub == "self-check" else nullcontext()
    with _diag:
        load_env_files(include_cwd=_sub not in ("mcp", "ask"))

    # An install whose data is in PostgreSQL, with no database address for
    # this command: it would read empty local stores, Spaces off. Stop first.
    from kazma_ui.database_reach import stop_without_the_database

    stop_without_the_database(_sub)

    from kazma_core.spaces.scope import OWNER_SPACE_ID
    from kazma_core.tenant_context import set_current_tenant_id

    # Work on the machine is the admin's (Spaces S1-20): the owner's space
    # unless KAZMA_TENANT_ID names another. A command that runs a turn
    # (`kazma ask`, `kazma mcp`) binds the owner's scope, or the space its
    # --space names, before it does anything (spaces.machine).
    set_current_tenant_id(_os.environ.get("KAZMA_TENANT_ID") or OWNER_SPACE_ID)

    # Parse --no-banner early (consume it if present)
    show_banner_flag = True
    args = sys.argv[1:]
    filtered: list[str] = []
    for index, a in enumerate(args):
        if a == "--":
            filtered.extend(args[index:])
            break
        if a == "--no-banner":
            show_banner_flag = False
        else:
            filtered.append(a)

    # No subcommand → startup experience
    if not filtered:
        _print_startup(show_banner_flag)
        return

    cmd = filtered[0]
    # Rebuild argv so subcommand handlers see a clean list
    sys.argv = [sys.argv[0]] + filtered

    if cmd in ("version", "--version", "-V"):
        from kazma_cli.banner import _get_version

        print(f"kazma {_get_version()}")
        return

    if cmd == "status":
        _run_status()

    elif cmd == "doctor":
        from kazma_cli.doctor import run as _run_doctor

        sys.exit(_run_doctor(sys.argv[2:]))

    elif cmd == "self-check":
        from kazma_cli.self_check import run as _run_self_check

        sys.exit(_run_self_check(sys.argv[2:]))

    elif cmd == "acquisition":
        from kazma_cli.acquisition import run as _run_acquisition

        sys.exit(_run_acquisition(sys.argv[2:]))

    elif cmd == "observer":
        from kazma_cli.observer import run as _run_observer

        sys.exit(_run_observer(sys.argv[2:]))

    elif cmd == "spaces":
        from kazma_cli.spaces import run as _run_spaces

        sys.exit(_run_spaces(sys.argv[2:]))

    elif cmd == "account":
        from kazma_cli.account import run as _run_account

        sys.exit(_run_account(sys.argv[2:]))

    elif cmd == "setup":
        from kazma_cli.setup import run as _run_setup

        sys.exit(_run_setup(sys.argv[2:]))

    elif cmd == "restore":
        from kazma_cli.setup import run_restore as _run_restore

        sys.exit(_run_restore(sys.argv[2:]))

    elif cmd == "maintenance":
        from kazma_cli.maintenance import run as _run_maintenance

        sys.exit(_run_maintenance(sys.argv[2:]))

    elif cmd == "uninstall":
        from kazma_cli.uninstall import main as _run_uninstall

        sys.exit(_run_uninstall(sys.argv[2:]))

    elif cmd == "import":
        from kazma_cli.history_import import main as _import_main

        sys.exit(_import_main(sys.argv[2:]))
    elif cmd == "report":
        from kazma_cli.report import main as _run_report

        sys.exit(_run_report(sys.argv[2:]))

    elif cmd == "open":
        # Kazma's page in the browser, on this install's port (the Windows
        # installer's Start-menu shortcut runs it with pythonw: no window).
        import webbrowser

        from kazma_core.server_port import server_port

        webbrowser.open(f"http://127.0.0.1:{server_port()}/")

    elif cmd == "serve":
        from kazma_core.server_port import server_port

        port = int(sys.argv[2]) if len(sys.argv) > 2 else server_port()
        _run_serve(port)

    elif cmd == "wizard":
        _run_wizard()

    elif cmd == "hub":
        _run_hub(sys.argv[2:])

    elif cmd in ("agent-skills", "agent_skills"):
        _run_agent_skills(sys.argv[2:])

    elif cmd == "docs":
        _run_docs(sys.argv[2:])

    elif cmd == "completion":
        _run_completion(sys.argv[2:])

    elif cmd == "project":
        _run_project(sys.argv[2:])

    elif cmd == "gateway":
        _run_gateway(sys.argv[2:])

    elif cmd == "swarm":
        _run_swarm(sys.argv[2:])

    elif cmd == "update":
        _run_update(sys.argv[2:])
    elif cmd == "migrate":
        _run_migrate(sys.argv[2:])

    elif cmd in ("ask", "acp"):
        _run_ask(cmd, sys.argv[2:])

    elif cmd == "mcp":
        _run_mcp(sys.argv[2:])

    elif cmd == "vault":
        from kazma_cli.vault_key import run as _run_vault

        sys.exit(_run_vault(sys.argv[2:]))

    elif cmd == "receipt":
        from kazma_cli.receipt import run as _run_receipt

        sys.exit(_run_receipt(sys.argv[2:]))

    elif cmd == "verify-receipt":
        from kazma_cli.receipt import run_verify

        sys.exit(run_verify(sys.argv[2:]))

    elif cmd in ("--help", "-h", "help"):
        from kazma_cli.banner import _get_version

        print(f"Kazma CLI v{_get_version()}")
        print("Commands:")
        print("  version    Print Kazma's version (also --version, -V)")
        print("  status     Show Kazma status")
        print("  doctor     Check provider/model resolution (which model, where, will it work)")
        print("  self-check Read-only report of health, security, backup, signatures and known gaps (--json)")
        print("  acquisition  Inspect cached crawler errors, usage and credits")
        print("  observer   Kazma Watch, the outside observer (setup, pair, status, unpair)")
        print("  spaces     Several people on one Kazma (spaces migrate --check: what is missing)")
        print("  account    What only this machine may do to an account (account second-factor off)")
        print("  vault      The vault's key: vault check-key (what KAZMA_VAULT_KEY opens; --reseal)")
        print("  setup      Set up what Kazma runs on (setup postgres: PostgreSQL as an OS service)")
        print("  restore    Restore the database to a point in time (restore postgres --to TIME)")
        print("  maintenance  An update window: begin (pause the guard when idle), end (resume and check)")
        print("  serve      Start the WebUI server (on KAZMA_PORT; kazma setup port shows it)")
        print("  open       Open Kazma's page in the browser (this install's port)")
        print("  wizard     Start interactive skill installation wizard")
        print("  hub        Kazma Hub commands (search, install, list, etc.)")
        print("  agent-skills  Agent Skills (sign, list, verify)")
        print("  docs       Documentation commands (build, serve)")
        print("  completion Shell tab completion (bash, zsh, powershell, install)")
        print("  project    Project-level config (.kazma/) — init, show, validate")
        print("  gateway    Gateway control (status, start, stop, restart, refresh)")
        print("  swarm      Swarm orchestration (workers, dispatch, metrics, ...)")
        print("  update     Check for and install Kazma CLI updates")
        print("  uninstall  Take Kazma off this computer (keeps your data unless --remove-data)")
        print("  import     Import a ChatGPT or Claude export into Kazma's memory")
        print("  report     Report a problem to Kazma's makers (you see the report first)")
        print("  migrate    Export/import a Kazma installation (cross-machine migration)")
        print("  ask        Run the agent on a prompt (no web server)")
        print("  acp        Agent Client Protocol JSON-RPC on stdio (Zed / JetBrains)")
        print("  mcp        Serve Kazma's tools over MCP (stdio), HITL-gated")
        print("  receipt    A signed receipt of one run (receipt <run-id>; --json or --html; --public-key)")
        print("  verify-receipt  Check a receipt (--public-key FILE, or this install's key)")
        print("")
        print("Options:")
        print("  serve [port]  Start server on specified port (default: KAZMA_PORT, see kazma setup port)")
        print("  ask [prompt]  kazma ask \"fix the tests\"  |  kazma ask --plan --json")

    else:
        print(f"Unknown command: {cmd}")
        print("Run 'kazma help' for available commands.")
        sys.exit(1)


def _run_serve(port: int) -> None:
    """Start the Kazma WebUI server."""
    # Windows: switch to WindowsSelectorEventLoopPolicy BEFORE uvicorn creates
    # its loop. ProactorEventLoop (the Windows default) is incompatible with
    # psycopg's async connections (used by AsyncPostgresSaver checkpointer) —
    # every connection logged "Psycopg cannot use the 'ProactorEventLoop'" and
    # Postgres-backed checkpoints never persisted. No-op on macOS/Linux.
    try:
        from kazma_core.eventloop import set_windows_selector_policy

        set_windows_selector_policy()
    except Exception:
        pass

    # The .env ladder (explicit paths, override=True) already ran at the top of
    # main(). override=True matters here: a stale empty shell value such as an
    # exported ``KAZMA_DATABASE_URL=''`` must not shadow the real one — that
    # shadow was the root cause of the "Postgres pool unavailable" boot crash.
    # Never rely on load_dotenv()'s default search: it walks up from the
    # package location, which under an editable install is another repo.

    # Initialise logging as the FIRST thing so every subsequent import
    # (app factory, agent, MCP manager, KB subsystem) records to
    # <repo>/.kazma/kazma.log. ``--debug`` is detected via KAZMA_LOG_LEVEL.
    try:
        from kazma_core.logging_config import setup_logging

        setup_logging()
    except Exception as _log_exc:
        # Logging must never block boot.
        print(f"[warn] logging setup failed: {_log_exc}", file=sys.stderr)

    try:
        import uvicorn
        from kazma_ui.app import create_app
    except ImportError as e:
        # The web UI's packages are Kazma's own dependencies (there is no
        # ``ui`` extra), so this is a broken install or an import bug -- never
        # a name to fetch from PyPI, where no Kazma package is published.
        print(f"Error: the web UI failed to import: {e}")
        print(
            "If a package is missing, reinstall Kazma from its folder "
            "(pip install -e .) or its release wheel; otherwise the error "
            "above is a bug."
        )
        sys.exit(1)

    from kazma_core.runtime_writer import RuntimeWriterBusy

    # Same shared posture check serve.py runs: a secret does not protect an
    # endpoint whose gate has been switched off. Imported rather than
    # re-implemented — the bind/secret logic below is already a copy of
    # serve.py's, and a check that lives in each caller goes missing from one.
    # Before create_app(), which refuses a sign-in switch whose bind no
    # launcher has checked (security audit 2026-11-10).
    import os as _os_posture

    from kazma_core.security.boot_guard import check_exposure_posture, note_launcher_checked

    _posture_host = (_os_posture.environ.get("KAZMA_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    _posture_ok, _posture_msg = check_exposure_posture(_posture_host)
    if _posture_msg:
        print(_posture_msg)
    if not _posture_ok:
        sys.exit(1)
    note_launcher_checked(_posture_host)

    try:
        app = create_app()
    except RuntimeWriterBusy as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(2)
    import os as _os_cli
    import socket as _socket

    # Default loopback for production safety (audit C2). Opt into LAN/webhooks:
    #   KAZMA_HOST=0.0.0.0  + strong KAZMA_SECRET
    host = (_os_cli.environ.get("KAZMA_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    _KNOWN_BAD = "kazma-local-dev-secret"
    _LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
    existing = (_os_cli.environ.get("KAZMA_SECRET") or "").strip()
    if existing == _KNOWN_BAD:
        print(
            "\n  [SECURITY] KAZMA_SECRET is the old hardcoded default — "
            "refusing to start. Unset it or set a strong random secret.\n"
        )
        sys.exit(1)
    is_loopback = host.lower() in _LOOPBACK
    if not existing:
        if not is_loopback:
            print(
                "\n  [SECURITY] Non-loopback bind requires KAZMA_SECRET.\n"
                "  Set a strong secret, or use: KAZMA_HOST=127.0.0.1\n"
                "  For webhooks/LAN: KAZMA_HOST=0.0.0.0 and pin KAZMA_SECRET.\n"
            )
            sys.exit(1)
        import secrets as _secrets

        generated = _secrets.token_urlsafe(32)
        _os_cli.environ["KAZMA_SECRET"] = generated
        print("\n  [SECURITY] Generated a temporary secret for this loopback process.")
        print("  Open the UI on this machine. For a stable login, set your own")
        print("  strong KAZMA_SECRET in .env before starting Kazma.\n")
    elif not is_loopback:
        print(
            f"\n  [SECURITY] Binding {host} — ensure KAZMA_SECRET is strong "
            "and reverse-proxy / firewall are configured.\n"
            "  YOLO is disabled when KAZMA_PRODUCTION=1 "
            "(override: KAZMA_ALLOW_YOLO=1).\n"
        )

    # The exposure check ran before create_app() above.

    # Print the browseable URL — 0.0.0.0 is a bind address, not browsable.
    browse_url = f"http://127.0.0.1:{port}"
    if host == "0.0.0.0":
        try:
            lan_ip = _socket.gethostbyname(_socket.gethostname())
            if lan_ip and not lan_ip.startswith("127."):
                print("\n  Kazma WebUI running:")
                print(f"    → Local:   {browse_url}")
                print(f"    → Network: http://{lan_ip}:{port}\n")
            else:
                print(f"\n  Kazma WebUI running: {browse_url}\n")
        except Exception:
            print(f"\n  Kazma WebUI running: {browse_url}\n")
    else:
        print(f"\n  Kazma WebUI running: http://{host}:{port}\n")

    import uvicorn

    # Windows: pass a SelectorEventLoop loop_factory so psycopg async
    # connections work (uvicorn 0.36+ hardcodes ProactorEventLoop on
    # Windows, bypassing the event-loop policy, which makes psycopg raise
    # "cannot use the ProactorEventLoop" on every async connection). On
    # non-Windows, uvicorn_loop_factory() returns None (uvicorn default).
    from kazma_core.eventloop import uvicorn_loop_factory
    from kazma_core.shutdown import uvicorn_graceful_s

    try:
        # Turn Delivery V2 (KD-7): pin server-side WS protocol pings — see
        # kazma_ui/app.py main() for rationale. ~40s worst-case death
        # detection for black-holed sockets; keeps broker registry + orphan
        # TTL semantics truthful.
        # proxy_headers=False: the app applies KAZMA_TRUSTED_PROXIES itself
        # (kazma_ui.proxy_headers); uvicorn's default trusts 127.0.0.1 and
        # hides the TCP peer from the undeclared-proxy check.
        uvicorn.run(app, host=host, port=port, log_level="info",
                    ws_ping_interval=20.0, ws_ping_timeout=20.0,
                    timeout_graceful_shutdown=uvicorn_graceful_s(), loop=uvicorn_loop_factory(),
                    proxy_headers=False, server_header=False)
    except OSError as exc:
        # Windows: port often "busy" via WSL/Docker portproxy (svchost), not another Kazma.
        err = str(exc).lower()
        if "address already in use" in err or "10048" in err or "errno 98" in err or "errno 48" in err:
            print(
                f"\n  [ERROR] Cannot bind {host}:{port} — port is already in use.\n"
                f"  Try:  kazma serve {port + 1}\n"
                "  On Windows, check WSL/Docker portproxy:\n"
                "    netsh interface portproxy show all\n"
                f"  If a portproxy rule forwards 127.0.0.1:{port} elsewhere, browsers get ERR_CONNECTION_RESET\n"
                "  even when Kazma is not running: choose another port with kazma setup port <N>.\n"
            )
            sys.exit(1)
        raise


def _run_wizard() -> None:
    """Run the interactive skill installation wizard."""
    from kazma_core.cli.wizard import SkillInstallationWizard

    wizard = SkillInstallationWizard()
    success = wizard.run_sync()
    sys.exit(0 if success else 1)


def _run_hub(args: list[str]) -> None:
    """Run hub commands."""
    from kazma_core.hub.cli import hub as hub_cli

    hub_cli(args, standalone_mode=True)


def _run_agent_skills(args: list[str]) -> None:
    """Run agent-skills commands (sign, list, verify)."""
    if not args or args[0] in ("--help", "-h", "help"):
        print("Usage: kazma agent-skills <command> [args]")
        print("Commands:")
        print("  sign <dir>... Sign Agent Skills (writes checksum + HMAC signature")
        print("               to .kazma-install.json next to each SKILL.md)")
        print("  verify <dir> Verify an Agent Skill's integrity")
        print("  list         List discovered Agent Skills with integrity status")
        return

    sub = args[0]
    if sub == "sign":
        if len(args) < 2:
            print("Usage: kazma agent-skills sign <skill-dir> [<skill-dir> ...]")
            sys.exit(1)
        # Each folder is signed or named as failed; one bad path does not
        # leave the folders after it unsigned.
        failed = [d for d in args[1:] if not _agent_skills_sign(d)]
        if failed:
            print(f"Not signed: {', '.join(failed)}")
            sys.exit(1)
    elif sub == "verify":
        if len(args) < 2:
            print("Usage: kazma agent-skills verify <skill-dir>")
            sys.exit(1)
        _agent_skills_verify(args[1])
    elif sub == "list":
        _agent_skills_list()
    else:
        print(f"Unknown agent-skills command: {sub}")
        print("Run 'kazma agent-skills help' for available commands.")
        sys.exit(1)


def _agent_skills_sign(skill_dir: str) -> bool:
    """Sign an Agent Skill directory (writes .kazma-install.json).

    False when the folder holds no SKILL.md. With no signing secret nothing
    can be signed, so that exits at once.
    """
    from pathlib import Path

    d = Path(skill_dir).expanduser().resolve()
    skill_md = d / "SKILL.md"
    if not skill_md.is_file():
        print(f"Error: SKILL.md not found in {d}")
        return False

    from kazma_core.agent_skills.integrity import (
        compute_skill_signature,
        read_install_meta,
        write_install_meta,
    )

    text = skill_md.read_text(encoding="utf-8")
    sig_fields = compute_skill_signature(text)
    if not sig_fields.get("signature"):
        print("Error: no signing secret available. Set KAZMA_SECRET or configure the vault.")
        sys.exit(1)

    meta = read_install_meta(d)
    meta.update(sig_fields)
    write_install_meta(d, meta)
    print(f"Signed '{d.name}': checksum={sig_fields['checksum'][:16]}… signature=present")
    return True


def _agent_skills_verify(skill_dir: str) -> None:
    """Verify an Agent Skill's integrity."""
    from pathlib import Path

    d = Path(skill_dir).expanduser().resolve()
    skill_md = d / "SKILL.md"
    if not skill_md.is_file():
        print(f"Error: SKILL.md not found in {d}")
        sys.exit(1)

    from kazma_core.agent_skills.integrity import verify_skill

    vr = verify_skill(skill_md)
    if vr.ok:
        status = "verified ✓" if vr.signed else "unsigned (loads with warning)"
        print(f"{d.name}: {status} — {vr.reason}")
    else:
        print(f"{d.name}: FAILED ✗ — {vr.reason}")
        sys.exit(1)


def _agent_skills_list() -> None:
    """List discovered Agent Skills with what activation would do with each.

    INTEGRITY said "verified" whenever a checksum was recorded; a skill
    activation refuses (another key signed it) read as verified (2026-10-02).
    """
    from kazma_core.agent_skills.catalog import skill_integrity
    from kazma_core.agent_skills.discovery import discover_skills

    skills = discover_skills(include_disabled=True)
    if not skills:
        print("No Agent Skills discovered.")
        return
    print(f"{'NAME':<28} {'SCOPE':<10} {'INTEGRITY':<12} SOURCE")
    print("-" * 80)
    refused = []
    for s in sorted(skills.values(), key=lambda x: x.name):
        integrity, reason = skill_integrity(s)
        print(f"{s.name:<28} {s.scope:<10} {integrity:<12} {s.source or '-'}")
        if integrity == "refused":
            refused.append((s, reason))
    for s, reason in refused:
        print()
        print(f"{s.name}: refused at activation: {reason}")
        print(f"  folder: {s.base_dir}")


def _run_docs(args: list[str]) -> None:
    """Run documentation commands."""
    if not args:
        print("Usage: kazma docs <build|serve>")
        return

    subcmd = args[0]

    if subcmd == "build":
        _docs_build()

    elif subcmd == "serve":
        port = int(args[1]) if len(args) > 1 else 3000
        _docs_serve(port)

    else:
        print(f"Unknown docs command: {subcmd}")
        print("Available: build, serve")
        sys.exit(1)


def _find_docs_dir() -> Path:
    """The Docusaurus project to build or serve: ./docs, else the source checkout.

    This used to be ``Path(__file__).parents[2] / "docs"`` alone — right in a
    source checkout, and a path inside site-packages for anyone who installed
    the wheel (audit 2026-09-22). The wheel does not ship the docs site, so
    say so instead of failing on a directory that cannot exist.
    """
    for candidate in (Path.cwd() / "docs", Path(__file__).resolve().parents[2] / "docs"):
        if (candidate / "package.json").is_file():
            return candidate
    print(
        "Error: no docs/package.json found. `kazma docs` builds the Docusaurus "
        "site from a Kazma source checkout — run it from the repository root."
    )
    sys.exit(1)


def _npm_executable() -> str:
    """``npm`` by the one finder (``npm.cmd`` on Windows, which bare ``npm`` misses)."""
    from kazma_core.host_programs import find

    npm = find("npm")
    if not npm:
        print("Error: npm not found on PATH. Install Node.js to build the docs site.")
        sys.exit(1)
    return npm


def _docs_build() -> None:
    """Build documentation site."""
    import subprocess

    docs_dir = _find_docs_dir()
    npm = _npm_executable()

    print("Installing dependencies...")
    result = subprocess.run(
        [npm, "install"],
        cwd=str(docs_dir),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"npm install failed: {result.stderr}")
        sys.exit(1)

    print("Building documentation...")
    result = subprocess.run(
        [npm, "run", "build"],
        cwd=str(docs_dir),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"Build failed: {result.stderr}")
        sys.exit(1)

    print("Documentation built successfully!")


def _docs_serve(port: int = 3000) -> None:
    """Serve documentation locally."""
    import subprocess

    docs_dir = _find_docs_dir()
    npm = _npm_executable()

    print(f"Starting documentation server on port {port}...")
    subprocess.run(
        [npm, "run", "start", "--", "--port", str(port)],
        cwd=str(docs_dir),
    )


def _print_startup(show_banner_flag: bool = True) -> None:
    """Print the full startup experience: banner, status, config checks, help hint."""
    # 1. Banner
    print(show_banner(suppress=not show_banner_flag))

    # 2. Config checks
    warnings = check_config()
    if warnings:
        for w in warnings:
            print(w)
        print()

    # 3. Status overview
    print(show_status())

    # 4. Quick help hint
    print(show_help_brief())


def _run_completion(args: list[str]) -> None:
    """Handle 'kazma completion' subcommands.

    Usage:
        kazma completion bash            — print bash completion script
        kazma completion zsh             — print zsh completion script
        kazma completion powershell      — print PowerShell completion script
        kazma completion install [bash|zsh|powershell]  — auto-install
        kazma completion --list-models   — print available model names
        kazma completion --list-providers — print available provider names
    """
    from kazma_cli.completions import (
        generate_completions,
        install_completion,
        list_available_models,
        list_available_providers,
    )

    if not args:
        print("Usage: kazma completion <bash|zsh|powershell|install>")
        print("")
        print("  bash         Print bash completion script")
        print("  zsh          Print zsh completion script")
        print("  powershell   Print PowerShell completion script")
        print("  install      Auto-detect shell and install completion")
        print("  install bash         Install bash completion")
        print("  install zsh          Install zsh completion")
        print("  install powershell   Install PowerShell completion")
        print("  --list-models        Print available model names")
        print("  --list-providers     Print available provider names")
        return

    subcmd = args[0]

    if subcmd == "--list-models":
        for model in list_available_models():
            print(model)
        return

    if subcmd == "--list-providers":
        for provider in list_available_providers():
            print(provider)
        return

    if subcmd == "bash":
        print(generate_completions("bash"))
        return

    if subcmd == "zsh":
        print(generate_completions("zsh"))
        return

    if subcmd in ("powershell", "pwsh", "ps"):
        print(generate_completions("powershell"))
        return

    if subcmd == "install":
        shell = args[1] if len(args) > 1 else _detect_shell()
        print(install_completion(shell))
        return

    print(f"Unknown completion command: {subcmd}")
    print("Available: bash, zsh, powershell, install")
    sys.exit(1)


def _run_project(args: list[str]) -> None:
    """Handle 'kazma project' subcommands.

    Usage:
        kazma project init       — create .kazma/ with default templates
        kazma project show       — display current project configuration
        kazma project validate   — check config validity
    """
    from kazma_cli.project import init_project, show_project, validate_project

    if not args:
        print("Usage: kazma project <init|show|validate>")
        return

    subcmd = args[0]

    if subcmd == "init":
        path = args[1] if len(args) > 1 else "."
        kazma_dir = init_project(path)
        print(f"Initialized .kazma/ project directory at {kazma_dir}")
        print("Created: rules.yaml, context.md, personality.yaml, tools.yaml, history/")

    elif subcmd == "show":
        path = args[1] if len(args) > 1 else "."
        print(show_project(path))

    elif subcmd == "validate":
        path = args[1] if len(args) > 1 else "."
        is_valid, issues = validate_project(path)
        if is_valid:
            print("Project config is valid.")
        else:
            print("Project config has issues:")
            for issue in issues:
                print(f"  - {issue}")
            sys.exit(1)

    else:
        print(f"Unknown project command: {subcmd}")
        print("Available: init, show, validate")
        sys.exit(1)


def _run_gateway(args: list[str]) -> None:
    """Handle 'kazma gateway' subcommands (delegates to kazma_cli.gateway)."""
    from kazma_cli.gateway import run as gateway_run

    gateway_run(args)


def _run_swarm(args: list[str]) -> None:
    """Handle 'kazma swarm' subcommands (delegates to kazma_cli.swarm)."""
    from kazma_cli.swarm import run as swarm_run

    swarm_run(args)


def _run_ask(cmd: str, args: list[str]) -> None:
    """Handle ``kazma ask`` / ``kazma acp`` (in-process graph, no uvicorn)."""
    from kazma_cli.ask import run as ask_run

    argv = list(args)
    options = argv[:argv.index("--")] if "--" in argv else argv
    if cmd == "acp" and "--acp" not in options:
        argv = ["--acp", *argv]
    sys.exit(ask_run(argv))


def _run_mcp(args: list[str]) -> None:
    """Handle ``kazma mcp`` — Kazma's tools as an MCP server on stdio.

    The inverse of the MCP client: other agents call Kazma, and every
    danger-tier call goes through the same HITL gate the chat path uses.
    """
    from kazma_core.mcp.server import main as mcp_main

    sys.exit(mcp_main(list(args)))


def _run_migrate(args: list[str]) -> None:
    """Handle 'kazma migrate' subcommands (delegates to kazma_cli.migrate)."""
    from kazma_cli.migrate import run as migrate_run

    migrate_run(args)


def _run_update(args: list[str]) -> None:
    """Handle 'kazma update' subcommand (delegates to kazma_cli.update)."""
    from kazma_cli.update import run as update_run

    update_run(args)


def _run_status() -> None:
    """Show real Kazma status: server health, gateway, swarm, and environment."""
    import platform

    from kazma_cli.banner import _find_project_root, _get_version, show_banner

    version = _get_version()
    print(show_banner(suppress=True))
    print()

    # --- Server / gateway / swarm health (best-effort) ---------------------
    from kazma_core.server_port import server_port

    port = server_port()

    server_running = False
    gateway_summary = "n/a"
    swarm_count = "n/a"

    try:
        import httpx
    except ImportError:
        httpx = None  # type: ignore[assignment]

    if httpx is not None:
        base_url = f"http://localhost:{port}"
        try:
            with httpx.Client(base_url=base_url, timeout=5.0) as client:
                gw = client.get("/api/gateway/status")
                if gw.status_code == 200:
                    server_running = True
                    gw_data = gw.json()
                    adapters = gw_data.get("adapters", []) or []
                    active = [
                        a.get("platform", "?")
                        for a in adapters
                        if a.get("status") in ("running", "connected")
                    ]
                    gateway_summary = (
                        f"{len(active)} adapter(s) active"
                        + (f": {', '.join(active)}" if active else "")
                    )
                else:
                    server_running = True
                    gateway_summary = f"unreachable (HTTP {gw.status_code})"
        except Exception:
            server_running = False

        if server_running:
            try:
                with httpx.Client(base_url=base_url, timeout=5.0) as client:
                    sw = client.get("/api/swarm/status")
                    if sw.status_code == 200:
                        swarm_count = str(sw.json().get("count", 0))
            except Exception:
                swarm_count = "n/a"

    print("─" * 52)
    print("  Server Status")
    if server_running:
        print(f"  Server:    running on http://localhost:{port}")
        print(f"  Gateway:   {gateway_summary}")
        print(f"  Swarm:     {swarm_count} worker(s) registered")
    else:
        print("  Server:    [!] not running")
        print("  Start with: kazma serve")
    print("─" * 52)

    # --- Environment -------------------------------------------------------
    root = _find_project_root()
    config_path = root / "kazma.yaml"
    print("  Environment")
    print(f"  Python:    {platform.python_version()}")
    print(f"  Kazma:     v{version}")
    print(f"  Config:    {config_path if config_path.exists() else '[!] not found'}")

    # Package versions
    pkg_versions = _collect_package_versions()
    if pkg_versions:
        print(f"  Packages:  {', '.join(pkg_versions)}")

    print("─" * 52)
    print("  Run 'kazma --help' for available commands.")


def _collect_package_versions() -> list[str]:
    """Return 'name==version' strings for kazma packages, best-effort."""
    try:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as pkg_version
    except ImportError:  # pragma: no cover
        return []

    results: list[str] = []
    for dist in ("kazma", "kazma-core", "kazma-cli", "kazma-ui", "kazma-gateway"):
        try:
            ver = pkg_version(dist)
            results.append(f"{dist}=={ver}")
        except PackageNotFoundError:
            continue
    return results


def _detect_shell() -> str:
    """Detect the current shell, defaulting to bash on POSIX / powershell on Windows."""
    import os
    import sys

    # On Windows, default to PowerShell
    if sys.platform == "win32":
        ps_module = os.environ.get("PSModulePath", "")
        if ps_module:
            return "powershell"
        return "powershell"

    shell_path = os.environ.get("SHELL", "")
    if "zsh" in shell_path:
        return "zsh"
    return "bash"


if __name__ == "__main__":
    main()
