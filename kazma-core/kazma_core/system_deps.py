"""Every system dependency, installed by Kazma (resilience plan K2).

``setup.ps1`` and ``setup.sh`` install uv and the Python packages only.
Tesseract (with Arabic and English), LibreOffice, ClamAV and its signature
updates, the Arabic fonts, Node.js and Docker were installed by hand, and a
missing one was found later, one failed document at a time. ``kazma setup system``
(``kazma_cli.setup``) does it the way ``kazma setup postgres`` does
Postgres: check each one, show the plan, ask, run it, record it.

One table per package manager (:data:`PACKAGES`); Postgres is
``kazma setup postgres`` (K1). Windows installs Tesseract without Arabic, so
the Arabic and English models are downloaded from a pinned release and
checked against their SHA-256 (:data:`TESSDATA`). The malware signatures get
a daily refresh of their own: a scheduled task (Windows), a launchd job
(macOS), the distribution's freshclam service (Linux). ClamAV's daemon
(clamd) keeps the signatures loaded, so an upload's scan takes milliseconds
instead of loading the whole database each time (7-35 s, the live install,
6 Dec 2026): setup configures it and runs it as a service on Windows and
Linux (:data:`CLAMD_SERVICE`, :func:`write_clamd_conf`). Nothing is installed
without the owner's yes (``-y`` for a scripted install), and a second run
changes nothing.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from kazma_core import host_programs
from kazma_core.postgres_service import Platform, Step

__all__ = ["CLAMD_SERVICE", "DEPENDENCIES", "PACKAGES", "TESSDATA", "ClamdState", "DepState", "DockerReadiness",
           "RefreshState", "check_all", "check_one", "clamd_state", "docker_readiness", "fetch_tessdata",
           "freshclam_agent_plist", "freshclam_refresh_state", "install_plan", "installs_package", "needed_here",
           "package_is_in", "record_system", "refresh_signatures_now", "tessdata_folder", "wait_for_clamd",
           "write_clamd_conf", "write_freshclam_conf"]

Runner = Callable[..., subprocess.CompletedProcess]

#: What Kazma needs from the system, in install order. ``vcruntime`` is
#: Windows only, and first: PyTorch and ONNX Runtime load it.
DEPENDENCIES = ("vcruntime", "ocr", "office", "malware", "fonts", "node", "docker")
#: Dependencies that exist on one OS only (the others never list them).
WINDOWS_ONLY = ("vcruntime",)
LABELS = {
    "vcruntime": "Microsoft Visual C++ runtime (PyTorch and ONNX Runtime need it)",
    "ocr": "OCR (Tesseract, Arabic and English)",
    "office": "Office conversion (LibreOffice)",
    "malware": "Malware scan (ClamAV and its daily signature refresh)",
    "fonts": "Arabic fonts",
    "node": "Node.js (MCP servers started with npx)",
    "docker": "Docker (the document container, the sandbox, SearXNG)",
}

#: Each dependency's packages per package manager. ``None``: no package to
#: install there. Kazma's own document font is a step of its own on every OS
#: (``house_font_install``, :func:`_house_font_steps`).
PACKAGES: dict[str, dict[str, tuple[str, ...] | None]] = {
    "winget": {
        "vcruntime": ("Microsoft.VCRedist.2015+.x64",),
        "ocr": ("UB-Mannheim.TesseractOCR",),
        "office": ("TheDocumentFoundation.LibreOffice",),
        "malware": ("Cisco.ClamAV",),
        "fonts": None,
        "node": ("OpenJS.NodeJS.LTS",),
        "docker": ("Docker.DockerDesktop",),
    },
    "brew": {
        "vcruntime": None,
        "ocr": ("tesseract", "tesseract-lang"),
        "office": ("--cask", "libreoffice"),
        "malware": ("clamav",),
        "fonts": None,
        "node": ("node",),
        "docker": ("--cask", "docker"),
    },
    "apt": {
        "vcruntime": None,
        "ocr": ("tesseract-ocr", "tesseract-ocr-ara", "tesseract-ocr-eng"),
        "office": ("libreoffice-writer",),
        "malware": ("clamav", "clamav-freshclam", "clamav-daemon"),
        "fonts": ("fonts-noto-core",),
        "node": ("nodejs", "npm"),
        "docker": ("docker.io",),
    },
    "dnf": {
        "vcruntime": None,
        "ocr": ("tesseract", "tesseract-langpack-ara"),
        "office": ("libreoffice-writer",),
        "malware": ("clamav", "clamav-update", "clamd"),
        "fonts": ("google-noto-sans-arabic-fonts",),
        "node": ("nodejs", "npm"),
        "docker": ("moby-engine",),
    },
}

#: Tesseract's models from the tessdata_fast 4.1.0 release, checked against
#: these digests before they are kept (Windows: the installer brings English
#: only). Recorded 2026-11-06.
TESSDATA: dict[str, tuple[str, int, str]] = {
    "ara": ("https://github.com/tesseract-ocr/tessdata_fast/raw/4.1.0/ara.traineddata", 1_432_056,
            "e3206d3dc87fd50c24a0fb9f01838615911d25168f4e64415244b67d2bb3e729"),
    "eng": ("https://github.com/tesseract-ocr/tessdata_fast/raw/4.1.0/eng.traineddata", 4_113_088,
            "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"),
}

#: The Windows task that refreshes the malware signatures every day.
FRESHCLAM_TASK = "KazmaFreshclam"
#: The macOS launchd job that does the same.
FRESHCLAM_AGENT = "ai.kazma.freshclam"
#: ClamAV's daemon as a service: the Windows service ``clamd --install-service``
#: registers; Debian's package's; Fedora's (its ``scan`` instance).
CLAMD_SERVICE = {"windows": "clamd", "debian": "clamav-daemon", "linux": "clamav-daemon", "fedora": "clamd@scan"}
#: The package that brings the daemon, where it is a package of its own.
CLAMD_PACKAGE = {"apt": ("clamav-daemon",), "dnf": ("clamd",)}
#: Fedora's daemon configuration (Debian's package writes its own, ready).
FEDORA_CLAMD_CONF = "/etc/clamd.d/scan.conf"
#: ``sc``'s exit codes: no such service; the service is already running.
_SC_NO_SERVICE = 1060
_SC_ALREADY_RUNNING = 1056
#: How long setup waits for a starting clamd to load the signatures and
#: answer (7.7 s on the dev PC; a cold disk, a slow VM take longer). Not a
#: deadline the install fails at: a daemon still loading is said and the
#: install goes on (uploads take the slow scan meanwhile).
CLAMD_START_WAIT_S = 180.0
#: How often the wait starts the daemon's service again while it does not
#: answer. Debian's clamav-daemon unit starts only once the signature files
#: are there (``ConditionPathExistsGlob``): started by setup before freshclam
#: had them, it was skipped and never started (the fresh Linux install of
#: 12 Dec 2026: the signatures came, the daemon never did). Starting a
#: service that runs or is starting changes nothing.
CLAMD_START_AGAIN_S = 30.0


@dataclass
class DepState:
    """One dependency as found: ``ok`` True, False, or None (cannot tell)."""

    name: str
    ok: bool | None
    detail: str
    missing: list[str] = field(default_factory=list)


def _out(run: Runner, argv: list[str], timeout: float = 30) -> tuple[int, str]:
    try:
        done = run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                   check=False, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return done.returncode, (done.stdout or "") + (done.stderr or "")


#: The oldest x64 Visual C++ runtime accepted (major, minor): Visual Studio
#: 2022's. A newer runtime runs what an older toolset built, never the reverse.
VCRUNTIME_MIN = (14, 40)
_VCRUNTIME_KEY = r"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64"


def _vcruntime_version() -> tuple[int, int] | None:
    """The x64 Visual C++ runtime installed on this Windows, as (major,
    minor), or None. A fresh Windows has none (Python brings vcruntime140.dll
    only), and PyTorch then fails to load c10.dll: on the clean VM
    (2026-11-08) the meaning-search model could not download. An earlier VM
    had it only because a winget install before it had brought it along."""
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _VCRUNTIME_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            installed = winreg.QueryValueEx(key, "Installed")[0]
            major = winreg.QueryValueEx(key, "Major")[0]
            minor = winreg.QueryValueEx(key, "Minor")[0]
    except OSError:
        return None
    return (int(major), int(minor)) if installed else None


def _check_vcruntime(find: Callable[[], tuple[int, int] | None]) -> DepState:
    version = find()
    if version is None:
        return DepState("vcruntime", False, "the Microsoft Visual C++ runtime is not installed", ["vcruntime"])
    shown = f"{version[0]}.{version[1]}"
    if tuple(version) < VCRUNTIME_MIN:
        return DepState("vcruntime", False, f"the Visual C++ runtime is {shown}, older than "
                        f"{VCRUNTIME_MIN[0]}.{VCRUNTIME_MIN[1]}", ["vcruntime"])
    return DepState("vcruntime", True, f"Microsoft Visual C++ runtime {shown}")


def needed_here(dep: str, platform: Platform) -> bool:
    """Whether *dep* exists on *platform* at all (the Visual C++ runtime is Windows's)."""
    return dep not in WINDOWS_ONLY or platform.os == "windows"


def _tesseract(which: Callable[[str], str | None]) -> str | None:
    return host_programs.find("tesseract", which=which)


def _check_ocr(run: Runner, which: Callable[[str], str | None]) -> DepState:
    exe = _tesseract(which)
    if not exe:
        return DepState("ocr", False, "tesseract is not installed", ["tesseract"])
    code, text = _out(run, [exe, "--list-langs"])
    if code != 0:
        return DepState("ocr", None, f"tesseract did not list its languages (exit {code})")
    langs = {line.strip() for line in text.splitlines()}
    missing = [lang for lang in ("ara", "eng") if lang not in langs]
    if missing:
        return DepState("ocr", False, f"tesseract has no {' or '.join(missing)} model", missing)
    _, version = _out(run, [exe, "--version"])
    first = (version.splitlines() or [""])[0].strip()
    return DepState("ocr", True, f"{first or 'tesseract'}, Arabic and English")


def _check_office(find: Callable[[], str | None]) -> DepState:
    exe = find()
    if not exe:
        return DepState("office", False, "LibreOffice is not installed", ["libreoffice"])
    return DepState("office", True, f"LibreOffice at {exe}")


def _host_os(os_name: str) -> str:
    """``Platform.os`` as :mod:`host_programs` names an OS."""
    return os_name if os_name in ("windows", "macos") else "linux"


@dataclass
class RefreshState:
    """The daily signature refresh as its scheduler last saw it.

    ``scheduled``: True, False (nothing runs freshclam daily), None (cannot
    tell). ``failed``: whether its last run failed (None: it has not run yet,
    or its result cannot be read: ``ran`` says which). ``said``: the result
    in words, for a check or an alert."""

    scheduled: bool | None
    failed: bool | None = None
    ran: bool | None = None
    said: str = ""


#: Asks Task Scheduler about the daily refresh, as one JSON line (the task's
#: own numbers: ``schtasks``'s words change with the Windows language).
_TASK_QUERY = (
    "try {{ $t = Get-ScheduledTask -TaskName '{task}' -ErrorAction Stop }} catch {{ "
    "if ($_.CategoryInfo.Category -eq 'ObjectNotFound') {{ '{{\"exists\":false}}' }} "
    "else {{ '{{\"exists\":null}}' }}; exit 0 }}; "
    "$i = $t | Get-ScheduledTaskInfo; "
    "[pscustomobject]@{{exists=$true; result=[int64]$i.LastTaskResult; ran=[string]$i.LastRunTime}} "
    "| ConvertTo-Json -Compress")
#: Task Scheduler's own results that are not the program's exit code.
_TASK_NOT_RUN = 0x41303
_TASK_RUNNING = 0x41301


def _windows_refresh(run: Runner) -> RefreshState:
    import json

    code, text = _out(run, ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            _TASK_QUERY.format(task=FRESHCLAM_TASK)])
    lines = [line for line in text.splitlines() if line.strip().startswith("{")]
    try:
        facts = json.loads(lines[-1]) if code == 0 and lines else None
    except ValueError:
        facts = None
    if not isinstance(facts, dict) or facts.get("exists") is None:
        return RefreshState(None, said="Task Scheduler did not say (run the check from an elevated terminal)")
    if facts.get("exists") is False:
        return RefreshState(False, said=f"no {FRESHCLAM_TASK} task")
    try:
        result = int(facts.get("result"))
    except (TypeError, ValueError):
        return RefreshState(True, said="its last result cannot be read")
    if result == _TASK_NOT_RUN:
        return RefreshState(True, None, False, "it has not run yet")
    if result == _TASK_RUNNING:
        return RefreshState(True, None, True, "it is running now")
    ran = str(facts.get("ran") or "").strip()
    if result in host_programs.FRESHCLAM_OK_CODES:
        return RefreshState(True, False, True, f"its last run ({ran or 'time unknown'}) succeeded")
    return RefreshState(True, True, True, f"its last run ({ran or 'time unknown'}) exited {result}")


def _macos_refresh(run: Runner) -> RefreshState:
    code, text = _out(run, ["launchctl", "list", FRESHCLAM_AGENT])
    if code != 0:
        return RefreshState(False, said=f"no {FRESHCLAM_AGENT} job")
    found = re.search(r'"LastExitStatus"\s*=\s*(-?\d+)', text)
    if not found:
        return RefreshState(True, None, False, "it has not run yet")
    code, signal = _launchd_exit(int(found.group(1)))
    if signal is not None:
        return RefreshState(True, True, True, f"its last run was ended by signal {signal}")
    if code in host_programs.FRESHCLAM_OK_CODES:
        return RefreshState(True, False, True, "its last run succeeded")
    return RefreshState(True, True, True, f"its last run exited {code}")


def _launchd_exit(status: int) -> tuple[int | None, int | None]:
    """``(exit code, signal)`` from launchd's ``LastExitStatus``: a wait(2)
    status, not an exit code -- freshclam's exit 1 ("already current") is
    256, exit 2 is 512, a command not found 32512 (127 << 8); a signal is in
    the low seven bits (``SIGKILL``: 9), and launchctl shows some as their
    negative number. The old reading called 256 a failure (the review of
    5ed20a3bc)."""
    if status < 0:
        return None, -status
    if status & 0x7F:
        return None, status & 0x7F
    return status >> 8, None


def _linux_refresh(run: Runner) -> RefreshState:
    service = "clamav-freshclam"
    code, text = _out(run, ["systemctl", "is-enabled", service])
    if code == 127:
        return RefreshState(None, said="no systemd here")  # a container, WSL without it: cannot tell
    if not (code == 0 or "enabled" in text):
        return RefreshState(False, said=f"{service} is not enabled")
    code, text = _out(run, ["systemctl", "show", service, "--property=Result", "--value"])
    result = text.strip().splitlines()[0].strip() if code == 0 and text.strip() else ""
    if not result:
        return RefreshState(True, said="its result cannot be read")
    if result == "success":
        return RefreshState(True, False, True, "the service runs")
    return RefreshState(True, True, True, f"the service's result is {result}")


def freshclam_refresh_state(os_name: str, run: Runner = subprocess.run) -> RefreshState:
    """Whether something refreshes the signatures daily, and how its last run
    went: the ``KazmaFreshclam`` task's last result (Windows), the launchd
    job's last exit status (macOS), the distribution's freshclam service
    (Linux). A refresh that fails every day was said by nobody for 16 days
    (the live install, 19 Nov - 5 Dec 2026). Blocking: runs a program."""
    host = _host_os(os_name)
    if host == "windows":
        return _windows_refresh(run)
    if host == "macos":
        return _macos_refresh(run)
    return _linux_refresh(run)


def _elevated(os_name: str) -> str:
    return " from an elevated terminal (Run as administrator)" if os_name == "windows" else ""


@dataclass
class ClamdState:
    """ClamAV's daemon as found: where its configuration says it listens
    (``address``; None: ``why``), whether it ``answers`` a ping there, and
    whether its service is registered to run (``service``: True, False, None
    = cannot tell or not managed here)."""

    address: host_programs.ClamdAddress | None
    answers: bool
    service: bool | None
    why: str = ""


def _clamd_service(os_name: str, run: Runner) -> bool | None:
    """Whether the daemon's service is registered (Windows) or enabled
    (systemd). None: not known here (macOS, no systemd)."""
    name = CLAMD_SERVICE.get(os_name)
    if name is None:
        return None
    if os_name == "windows":
        code, _ = _out(run, ["sc", "query", name])
        return False if code == _SC_NO_SERVICE else (True if code == 0 else None)
    code, text = _out(run, ["systemctl", "is-enabled", name])
    if code == 127:
        return None
    return code == 0 or text.strip().startswith("enabled")


def clamd_state(os_name: str, layout: host_programs.ClamavLayout, run: Runner = subprocess.run) -> ClamdState:
    """The daemon on this machine: its address by the one finder
    (``host_programs.clamd_address``), a ping (``clamd_client.ping``), its
    service. Blocking: reads files, opens a socket, runs a program."""
    from kazma_core import clamd_client

    host = _host_os(os_name)
    address, why = host_programs.clamd_address(layout, os_name=host)
    answers = address is not None and clamd_client.ping(address)
    if address is not None and not answers:
        why = f"no clamd answers at {address.describe()}"
    return ClamdState(address, answers, _clamd_service(os_name, run), why)


def _clamd_missing(os_name: str, state: ClamdState) -> list[str]:
    """What the daemon lacks, by the names the plan reads. macOS: nothing
    (setup does not run clamd there; the detail says each scan loads the
    signatures)."""
    if _host_os(os_name) == "macos" or state.answers:
        return []
    missing: list[str] = []
    if state.address is None:
        missing.append("clamd config")
    if state.service is False:
        missing.append("clamd service")
    if not missing:
        missing.append("clamd stopped")
    return missing


def _check_malware(os_name: str, run: Runner, which: Callable[[str], str | None],
                   layout: Callable[[], host_programs.ClamavLayout] | None = None,
                   clamd: Callable[[host_programs.ClamavLayout], ClamdState] | None = None) -> DepState:
    """ClamAV, judged by what a scan needs: a scanner, a configuration
    freshclam can run with, signatures younger than
    ``host_programs.SIGNATURE_MAX_AGE_DAYS`` (what ``clamscan --version``
    names), and a daily refresh whose last run did not fail. The old check
    found the scanner and the task and said "ok" while the database did not
    exist and the task failed every day (the live install, 5 Dec 2026).
    On Windows and Linux also the daemon (*clamd*: :func:`clamd_state` by
    default): configured, its service registered, answering -- without it
    every upload's scan loads the whole signature database (7-35 s, the live
    install, 6 Dec 2026)."""
    host = _host_os(os_name)
    # The programs setup runs, as an administrator on Windows: the Program
    # Files install only (host_programs.find_clamav, elevated).
    where = layout() if layout is not None else host_programs.clamav_layout(which=which, os_name=host,
                                                                            elevated=True)
    scanner = where.scanner
    if not scanner:
        elsewhere = host_programs.find_clamav("clamscan", which=which, os_name=host)
        if elsewhere:
            return DepState("malware", False, f"ClamAV was found only at {elsewhere}, outside Program Files: setup "
                            "runs and schedules only the Program Files install, which it installs", ["clamav"])
        return DepState("malware", False, "ClamAV is not installed", ["clamav"])
    code, text = _out(run, [scanner, "--version"])
    sig = host_programs.parse_clam_version(text if code == 0 else "")
    refresh = freshclam_refresh_state(os_name, run)
    missing: list[str] = []
    wrong: list[str] = []
    config = host_programs.freshclam_config_problem(where)
    if config:
        missing.append("freshclam config")
        wrong.append(f"freshclam has no configuration ({config})")
    if sig["database"] is False:
        missing.append("signatures")
        wrong.append("it has no signature database" + (f" ({where.database} holds none)" if where.database else ""))
    elif sig["stale"]:
        missing.append("signatures")
        wrong.append(f"its signatures are {sig['age_days']} days old (out of date past "
                     f"{host_programs.SIGNATURE_MAX_AGE_DAYS:.0f})")
    daemon = clamd(where) if clamd is not None else clamd_state(os_name, where, run)
    if sig["database"] is True:
        # A scan, not its version line, proves the scanner scans (the review
        # of 5ed20a3bc: a scanner Windows will not start, a database it
        # cannot load) -- the way an upload is scanned: by the daemon when it
        # answers.
        scanned, said = host_programs.clean_scan(scanner, run, clamd=daemon.address if daemon.answers else None)
        if not scanned:
            missing.append("scan fails")
            wrong.append(said)
    if refresh.scheduled is False:
        missing.append("freshclam schedule")
        wrong.append("nothing refreshes its signatures daily")
    elif refresh.failed:
        missing.append("refresh failing")
        wrong.append(f"the daily signature refresh fails ({refresh.said})")
    # The daemon only makes a scan fast: what it lacks is planned (the
    # names go in ``missing``) and said, but never makes the scanner
    # "not installed" -- a fresh Linux install failed, and said "documents
    # are not scanned for malware", while clamscan scanned them (12 Dec
    # 2026). ``install_plan`` plans the daemon's steps from ``missing``
    # whatever ``ok`` says.
    no_daemon = _clamd_missing(os_name, daemon)
    engine = f"ClamAV {sig['engine']}" if sig["engine"] else "ClamAV"
    if daemon.answers:
        at = f" at {daemon.address.describe()}" if daemon.address is not None else ""
        speed = f"; clamd answers{at} (an upload's scan takes milliseconds)"
    elif no_daemon:
        speed = "; " + _clamd_not_ready(os_name, daemon.why or "clamd's service is not registered")
    else:
        speed = "; no clamd: each upload's scan loads the whole signature database first"
    if missing:
        return DepState("malware", False, f"{engine} is installed, but " + "; ".join(wrong)
                        + f". Fix: kazma setup system{_elevated(host)}{speed}", missing + no_daemon)
    if sig["database"] is None:
        return DepState("malware", None, f"{engine} is installed; {Path(scanner).name} --version did not answer, "
                                         f"so the signatures' age is not known{speed}", no_daemon)
    if refresh.scheduled is None or (refresh.failed is None and refresh.ran is not False):
        return DepState("malware", None, f"{engine}, signatures {sig['age_days']} days old; the daily refresh: "
                                         f"cannot tell here ({refresh.said}){speed}", no_daemon)
    return DepState("malware", True, f"{engine}, signatures {sig['age_days']} days old, refreshed daily "
                                     f"({refresh.said}){speed}", no_daemon)


def _check_fonts(os_name: str, run: Runner, which: Callable[[str], str | None], house: Any) -> DepState:
    """Kazma's document font on this machine (``house_font_install``), and on
    Linux the Noto Arabic faces LibreOffice falls back to. The old check said
    "bundled with Kazma" on Windows and macOS whatever was installed: the
    owner's per-user IBM Plex, which Office's Protected View draws as wrong
    glyphs, passed it (2026-11-12)."""
    own = house.state()
    if os_name in ("windows", "macos"):
        return own
    if not host_programs.find("fc-list", which=which):
        return DepState("fonts", False, "fontconfig (fc-list) is not installed", ["fonts", *own.missing])
    _, text = _out(run, ["fc-list", ":lang=ar", "family"])
    noto = bool(re.search(r"Noto (Naskh|Sans|Kufi) Arabic", text))
    if noto and own.ok:
        return DepState("fonts", True, f"Noto Arabic fonts; {own.detail}")
    missing = ([] if noto else ["fonts"]) + list(own.missing)
    detail = "; ".join(part for part in ("" if noto else "no Noto Arabic font", "" if own.ok else own.detail) if part)
    return DepState("fonts", False, detail, missing)


#: The oldest Node.js major the MCP servers Kazma ships are run with.
NODE_MIN_MAJOR = 18


def _npx(which: Callable[[str], str | None]) -> str | None:
    # Installed in this run: Windows gives a new PATH to new processes only.
    return host_programs.find("npx", which=which)


def _check_node(run: Runner, which: Callable[[str], str | None]) -> DepState:
    npx = _npx(which)
    if not npx:
        return DepState("node", False, "Node.js is not installed (no npx)", ["node"])
    beside = Path(npx).with_name("node" + (".exe" if os.name == "nt" else ""))
    node = host_programs.find("node", which=which) or str(beside)
    code, text = _out(run, [node, "--version"])
    match = re.match(r"v?(\d+)\.", text.strip())
    if code != 0 or not match:
        return DepState("node", None, f"npx is installed; node did not say its version (exit {code})")
    if int(match.group(1)) < NODE_MIN_MAJOR:
        return DepState("node", False, f"Node.js {text.strip()} is older than {NODE_MIN_MAJOR}", ["node"])
    return DepState("node", True, f"Node.js {text.strip()}")


def _check_docker(run: Runner, find: Callable[[], str | None] | None, os_name: str = "") -> DepState:
    """*find* names a docker CLI (the tests'); None: Kazma's one route
    (``docker_cli.docker_argv``: its engine through wsl.exe, else the CLI)."""
    version = ["version", "--format", "{{.Server.Version}}"]
    if find is None:
        from kazma_core.docker_cli import docker_argv

        argv = docker_argv(version)
    else:
        exe = find()
        argv = [exe, *version] if exe else None
    if not argv:
        return DepState("docker", False, "Docker is not installed", ["docker"])
    code, text = _out(run, argv, timeout=20)
    if code != 0 and os_name in _LINUX and "permission denied" in text.lower():
        # The engine runs; this account may not use its socket (Kazma runs as
        # this account, so every container of Kazma's would fail).
        return DepState("docker", False, "Docker runs, but this account may not use it (not in the docker group)",
                        [DOCKER_GROUP])
    if code != 0:
        return DepState("docker", None, "Docker is installed; its engine does not answer now")
    return DepState("docker", True, f"Docker engine {text.strip()[:40]}")


def check_one(dep: str, platform: Platform, *, run: Runner = subprocess.run,
              which: Callable[[str], str | None] = shutil.which,
              soffice: Callable[[], str | None] | None = None,
              docker: Callable[[], str | None] | None = None,
              vcruntime: Callable[[], tuple[int, int] | None] | None = None,
              house_font: Any = None,
              clamav: Callable[[], host_programs.ClamavLayout] | None = None,
              clamd: Callable[[host_programs.ClamavLayout], ClamdState] | None = None) -> DepState:
    """One dependency (a name in :data:`DEPENDENCIES`) as found on this
    machine: the check :func:`check_all` runs for it, alone (ClamAV's and
    Docker's are seconds each). The finders are :func:`check_all`'s. The
    Kazma Guide starts no program: it reads what :func:`record_system`
    kept of these. A dependency this
    system does not have at all (the Visual C++ runtime off Windows) is not
    needed: ``ok`` True. Blocking (it starts the program): call it from a
    thread. Raises ValueError for a name not in :data:`DEPENDENCIES`."""
    if dep not in DEPENDENCIES:
        raise ValueError(f"no system dependency named {dep!r} (one of {', '.join(DEPENDENCIES)})")
    if not needed_here(dep, platform):
        return DepState(dep, True, f"not needed on {platform.os}")
    if dep == "vcruntime":
        return _check_vcruntime(vcruntime or _vcruntime_version)
    if dep == "ocr":
        return _check_ocr(run, which)
    if dep == "office":
        if soffice is None:
            from kazma_core.documents.binaries import find_soffice as soffice
        return _check_office(soffice)
    if dep == "malware":
        return _check_malware(platform.os, run, which, clamav, clamd)
    if dep == "fonts":
        if house_font is None:
            from kazma_core.house_font_install import HouseFont

            house_font = HouseFont(platform.os if platform.os in ("windows", "macos") else "linux")
        return _check_fonts(platform.os, run, which, house_font)
    if dep == "node":
        return _check_node(run, which)
    return _check_docker(run, docker, platform.os)


def check_all(platform: Platform, *, run: Runner = subprocess.run,
              which: Callable[[str], str | None] = shutil.which,
              soffice: Callable[[], str | None] | None = None,
              docker: Callable[[], str | None] | None = None,
              vcruntime: Callable[[], tuple[int, int] | None] | None = None,
              house_font: Any = None,
              clamav: Callable[[], host_programs.ClamavLayout] | None = None,
              clamd: Callable[[host_programs.ClamavLayout], ClamdState] | None = None) -> list[DepState]:
    """Every dependency as found on this machine (:func:`check_one` for each
    in :data:`DEPENDENCIES`). *soffice*, *docker* and *vcruntime* find those
    (Kazma's own finders by default); *house_font* checks and installs
    Kazma's document font (``house_font_install.HouseFont``); *clamav* says
    where ClamAV keeps its configuration and signatures
    (``host_programs.clamav_layout`` by default); *clamd* finds its daemon
    (:func:`clamd_state` by default).
    The Visual C++ runtime is listed on Windows only, first: what loads it
    comes after."""
    if soffice is None:
        from kazma_core.documents.binaries import find_soffice as soffice
    if house_font is None:
        from kazma_core.house_font_install import HouseFont

        house_font = HouseFont(platform.os if platform.os in ("windows", "macos") else "linux")
    return [check_one(dep, platform, run=run, which=which, soffice=soffice, docker=docker, vcruntime=vcruntime,
                      house_font=house_font, clamav=clamav, clamd=clamd)
            for dep in DEPENDENCIES if needed_here(dep, platform)]


def _install(platform: Platform, packages: tuple[str, ...]) -> tuple[str, ...]:
    manager = platform.manager
    if manager == "winget":
        # --disable-interactivity: winget asks nothing (it has no keyboard here,
        # kazma_cli.setup._run_step gives it none).
        return ("winget", "install", "--exact", "--silent", "--disable-interactivity",
                "--accept-package-agreements", "--accept-source-agreements", "--id", packages[0])
    if manager == "brew":
        return ("brew", "install", *packages)
    if manager == "apt":
        return ("sudo", "apt-get", "install", "-y", "--no-install-recommends", *packages)
    if manager == "dnf":
        return ("sudo", "dnf", "install", "-y", *packages)
    raise ValueError(f"no package manager for {platform.os}")


#: Platform.os on Linux (``postgres_service.detect_platform``).
_LINUX = ("debian", "fedora", "linux")
#: What ``missing`` names when Docker runs but this account may not use it.
DOCKER_GROUP = "docker group"


def _docker_access_steps(platform: Platform) -> list[Step]:
    """Linux: Docker started at boot (Kazma's engine there is the system's
    Docker service), and this account let use its socket. The group applies
    from the account's next sign-in; Kazma's service, started at boot, has it."""
    if platform.os not in _LINUX:
        return []
    import getpass

    user = getpass.getuser()
    return [Step("start Docker at boot", ("sudo", "systemctl", "enable", "--now", "docker"), dep="docker"),
            Step(f"let {user} use Docker (the docker group; it applies from the next sign-in)",
                 ("sudo", "usermod", "-aG", "docker", user), dep="docker")]


def _freshclam_steps(platform: Platform) -> list[Step]:
    return [replace(step, dep="malware") for step in _freshclam_commands(platform)]


def _clamav_repair_steps(platform: Platform, missing: list[str], *, fresh_install: bool = False) -> list[Step]:
    """What makes an installed ClamAV scan (Windows and Homebrew ship it with
    no configuration and no signatures): its freshclam.conf made from the
    sample, the signatures downloaded once and checked, the daily refresh.
    Writing into ``Program Files`` needs an elevated terminal. A Linux
    package brings its configuration, and its freshclam service downloads the
    signatures once started; a failing service is restarted."""
    host = _host_os(platform.os)
    windows = host == "windows"
    steps: list[Step] = []
    if host != "linux":
        if "freshclam config" in missing or "refresh failing" in missing:
            steps.append(Step("make ClamAV's freshclam.conf from its sample", action="clamav:config",
                              admin=windows, dep="malware",
                              shown="copy freshclam.conf.sample to freshclam.conf without its Example line, "
                                    "and create the signature database folder"))
        if {"freshclam config", "signatures", "refresh failing"} & set(missing):
            steps.append(Step("download the malware signatures now (freshclam)", action="clamav:refresh",
                              admin=windows, dep="malware",
                              shown="run freshclam once, then check the database folder holds signatures"))
    elif not fresh_install and {"signatures", "refresh failing"} & set(missing):
        steps.append(Step("restart the signature refresh (clamav-freshclam)",
                          ("sudo", "systemctl", "restart", "clamav-freshclam"), dep="malware"))
    if "freshclam schedule" in missing:
        steps.extend(_freshclam_steps(platform))
    elif "refresh failing" in missing and host != "linux":
        # Its last result stays the failure until it runs again: run it once
        # now, so the check after setup reads the repaired refresh, not the
        # last night's (the live task exited 2 every day from 19 Nov).
        argv = (("schtasks", "/Run", "/TN", FRESHCLAM_TASK) if windows
                else ("launchctl", "start", FRESHCLAM_AGENT))
        steps.append(Step("run the daily signature refresh once now", argv, admin=windows, dep="malware"))
    # The daemon comes last: it loads the signatures the steps above put in.
    steps.extend(_clamd_steps(platform, missing, fresh_install=fresh_install))
    return steps


def _clamd_steps(platform: Platform, missing: list[str], *, fresh_install: bool = False) -> list[Step]:
    """ClamAV's daemon, set up to run as a service: Windows -- clamd.conf
    from its sample (a loopback TCP port, the signature folder), the service
    ``clamd --install-service`` registers, started with Windows and now;
    Linux -- the distribution's daemon package and its service (Fedora's
    configuration made to listen on the loopback first). Then a wait until
    it has loaded the signatures and answers, starting the service again
    while it does not (its argv). macOS: none (each scan loads the
    signatures, as before).

    Every step is ``optional``: the daemon only makes an upload's scan fast
    (clamscan scans without it), so none of them fails an install. A daemon
    not ready yet is said, with what brings it, and the open problem
    ``documents.malware_scan_slow`` stays the signal."""
    host = _host_os(platform.os)
    wanted = {"clamd config", "clamd service", "clamd stopped"} & set(missing)
    if not wanted or host == "macos":
        return []
    service = CLAMD_SERVICE.get(platform.os, CLAMD_SERVICE["linux"])
    steps: list[Step] = []

    def add(title: str, argv: tuple[str, ...] = (), **kw: Any) -> None:
        steps.append(Step(title, argv, dep="malware", optional=True, **kw))

    if host == "windows":
        start = ("sc", "start", service)
        if "clamd config" in wanted:
            add("make ClamAV's clamd.conf (the scanning daemon) from its sample", action="clamav:clamd-config",
                admin=True, shown="copy clamd.conf.sample to clamd.conf without its Example line; clamd listens "
                                  f"on 127.0.0.1:{host_programs.CLAMD_PORT} and reads the signatures freshclam fills")
        if "clamd service" in wanted:
            # Run as an administrator: the Program Files install only.
            exe = host_programs.find_clamav("clamd", os_name="windows", elevated=True) or \
                host_programs.expected_path("clamd", "windows")
            add("install clamd as a Windows service", (exe, "--install-service"), admin=True)
            add("start clamd with Windows", ("sc", "config", service, "start=", "auto"), admin=True)
        add("start clamd now", start, admin=True, ok_codes=(0, _SC_ALREADY_RUNNING))
    else:
        start = ("sudo", "systemctl", "start", service)
        manager = platform.manager or ""
        if {"clamd config", "clamd service"} & wanted:
            if not fresh_install and manager in CLAMD_PACKAGE:
                add("install ClamAV's scanning daemon", _install(platform, CLAMD_PACKAGE[manager]))
            if platform.os == "fedora":
                add(f"let clamd listen on 127.0.0.1:{host_programs.CLAMD_PORT} ({FEDORA_CLAMD_CONF})",
                    ("sudo", "sed", "-i", "-e", "s/^Example/#Example/",
                     "-e", f"s/^#\\?TCPSocket .*/TCPSocket {host_programs.CLAMD_PORT}/",
                     "-e", "s/^#\\?TCPAddr .*/TCPAddr 127.0.0.1/", FEDORA_CLAMD_CONF))
            add("start clamd now and at every boot", ("sudo", "systemctl", "enable", "--now", service))
        else:
            add("restart clamd", ("sudo", "systemctl", "restart", service))
    # The wait's argv starts the service again while it does not answer
    # (CLAMD_START_AGAIN_S): a unit skipped before the signatures came.
    add("wait for clamd to load the signatures and answer", start, action="clamav:clamd-wait", admin=host == "windows",
        ok_codes=(0, _SC_ALREADY_RUNNING) if host == "windows" else (0,),
        shown=f"ping clamd until it answers (at most {CLAMD_START_WAIT_S:.0f} s; it is started again every "
              f"{CLAMD_START_AGAIN_S:.0f} s it does not)")
    return steps


def write_freshclam_conf(layout: host_programs.ClamavLayout) -> tuple[bool, str]:
    """Make ``freshclam.conf`` from ClamAV's sample, without its ``Example``
    line, and the signature database folder (setup's ``clamav:config``). A
    configuration that is there and has no Example line is kept as it is."""
    if layout.config is None:
        return False, "ClamAV was not found after its install"
    try:
        if host_programs.freshclam_config_problem(layout) is not None:
            if layout.config.is_file():
                text = layout.config.read_text(encoding="utf-8", errors="replace")
            elif layout.sample is not None and layout.sample.is_file():
                text = layout.sample.read_text(encoding="utf-8", errors="replace")
            else:
                return False, (f"ClamAV's sample {layout.sample} is not there: reinstall ClamAV "
                               "(kazma setup system)")
            from kazma_core.atomic_files import atomic_write_text

            atomic_write_text(layout.config, host_programs.freshclam_config_text(text))
        if layout.database is not None:
            layout.database.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        return False, f"{layout.config.parent} may not be written by this account: run it from an elevated terminal"
    except OSError as exc:
        return False, f"{layout.config} could not be written ({type(exc).__name__}: {exc})"
    return True, f"{layout.config} is ready; signatures go to {layout.database}"


def write_clamd_conf(layout: host_programs.ClamavLayout) -> tuple[bool, str]:
    """Make the daemon's ``clamd.conf`` (setup's ``clamav:clamd-config``):
    from ClamAV's sample, or the configuration there when it names no
    address Kazma can use, without the ``Example`` line, listening on the
    loopback port and reading the signature folder freshclam fills
    (``host_programs.clamd_config_text``). One that names a usable address
    is kept as it is."""
    path = layout.clamd_config
    if path is None:
        return False, "ClamAV was not found after its install"
    address, _ = host_programs.clamd_address(layout)
    if address is not None:
        return True, f"{path} is kept: clamd listens at {address.describe()}"
    try:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
        elif layout.clamd_sample is not None and layout.clamd_sample.is_file():
            text = layout.clamd_sample.read_text(encoding="utf-8", errors="replace")
        else:
            return False, f"ClamAV's sample {layout.clamd_sample} is not there: reinstall ClamAV (kazma setup system)"
        from kazma_core.atomic_files import atomic_write_text

        atomic_write_text(path, host_programs.clamd_config_text(text, layout.database, path.parent))
    except PermissionError:
        return False, f"{path.parent} may not be written by this account: run it from an elevated terminal"
    except OSError as exc:
        return False, f"{path} could not be written ({type(exc).__name__}: {exc})"
    return True, f"{path} is ready: clamd listens on 127.0.0.1:{host_programs.CLAMD_PORT}"


def _clamd_not_ready(os_name: str | None, why: str) -> str:
    """What setup says when the daemon is not answering yet: plainly that
    the fast scan is not ready, that uploads are scanned the slow way
    meanwhile, and what brings it. One text for the wait and the check."""
    host = _host_os(os_name or ("windows" if os.name == "nt" else "linux"))
    return (f"the fast malware scan is not ready yet ({why}). On a new machine clamd starts once freshclam has "
            "downloaded the signatures. Until it answers, each upload is scanned the slow way (the whole "
            "signature database is loaded first, 7-35 s) and the Dashboard says so; that clears by itself "
            f"when clamd answers. To finish it now: kazma setup system{_elevated(host)}")


def wait_for_clamd(layout: host_programs.ClamavLayout, *, os_name: str | None = None,
                   ping: Callable[[host_programs.ClamdAddress], bool] | None = None,
                   sleep: Callable[[float], None] | None = None, timeout: float | None = None,
                   clock: Callable[[], float] | None = None,
                   start: Callable[[], object] | None = None) -> tuple[bool, str]:
    """Wait until the daemon answers at the address its configuration names
    (setup's ``clamav:clamd-wait``): a started service is not a running
    scanner until it has loaded the signatures. While it does not answer,
    *start* starts its service again every :data:`CLAMD_START_AGAIN_S`
    (a unit skipped before the signatures came starts once they are in).
    Not answering within *timeout* (:data:`CLAMD_START_WAIT_S`) is
    ``(False, _clamd_not_ready(...))``: the step is optional, and the
    install goes on."""
    import time

    from kazma_core import clamd_client

    ping = ping or clamd_client.ping
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    timeout = CLAMD_START_WAIT_S if timeout is None else timeout
    address, why = host_programs.clamd_address(layout, os_name=os_name)
    if address is None:
        return False, _clamd_not_ready(os_name, why)
    began = clock()
    deadline = began + timeout
    started = began
    while True:
        if ping(address):
            return True, f"clamd answers at {address.describe()}"
        now = clock()
        if now >= deadline:
            return False, _clamd_not_ready(os_name, f"clamd did not answer at {address.describe()} within "
                                                   f"{timeout:.0f} s")
        if start is not None and now - started >= CLAMD_START_AGAIN_S:
            started = now
            start()
        sleep(2.0)


#: How long one freshclam download may take (about 110 MB of signatures).
FRESHCLAM_TIMEOUT_S = 900.0


def refresh_signatures_now(layout: host_programs.ClamavLayout, *, run: Runner = subprocess.run,
                           which: Callable[[str], str | None] | None = None,
                           os_name: str | None = None) -> tuple[bool, str]:
    """Run freshclam once and check it put signatures in the database folder
    (setup's ``clamav:refresh``): its exit code alone is not the proof."""
    freshclam = layout.freshclam
    if freshclam is None:
        return False, "freshclam was not found beside ClamAV's scanner"
    problem = host_programs.freshclam_config_problem(layout)
    if problem:
        return False, f"freshclam has no configuration ({problem})"
    argv = [freshclam] + ([f"--config-file={layout.config}"] if layout.writes_config and layout.config else [])
    code, text = _out(run, argv, timeout=FRESHCLAM_TIMEOUT_S)
    if code not in host_programs.FRESHCLAM_OK_CODES:
        said = [line.strip() for line in text.splitlines() if line.strip()]
        return False, f"freshclam exited {code}" + (f": {said[-1][:200]}" if said else "")
    found = layout.signature_files()
    if not found:
        return False, f"freshclam answered {code}, but {layout.database} holds no signatures"
    return True, f"{len(found)} signature files in {layout.database}"


def _freshclam_commands(platform: Platform) -> list[Step]:
    if platform.os == "windows":
        # The task runs with the highest rights: its program is the Program
        # Files install only, never one found on the PATH (the review of
        # 5ed20a3bc).
        exe = host_programs.find_clamav("freshclam", os_name="windows", elevated=True) or \
            host_programs.expected_path("freshclam", "windows")
        return [Step("refresh the malware signatures daily",
                     ("schtasks", "/Create", "/TN", FRESHCLAM_TASK, "/SC", "DAILY", "/ST", "04:00",
                      "/RL", "HIGHEST", "/TR", f'"{exe}"', "/F"), admin=True)]
    if platform.os == "macos":
        return [Step("refresh the malware signatures daily (launchd)", action="freshclam_agent")]
    service = "clamav-freshclam"
    return [Step("refresh the malware signatures daily", ("sudo", "systemctl", "enable", "--now", service),
                 ok_codes=(0, 1))]


def _house_font_steps(platform: Platform, state: DepState) -> list[Step]:
    """Kazma's document font, from the bundle (``house_font_install``): for all
    users on Windows (administrator rights), the user's font folder elsewhere."""
    from kazma_core.house_font_install import NOT_INSTALLED, PER_USER_COPY

    if NOT_INSTALLED not in state.missing and PER_USER_COPY not in state.missing:
        return []
    windows = platform.os == "windows"
    title = ("install IBM Plex Sans Arabic for all users" + (
        ", retiring the per-user copy" if PER_USER_COPY in state.missing else "")) if windows \
        else "install IBM Plex Sans Arabic"
    shown = ("copy Kazma's bundled IBM Plex Sans Arabic (regular, bold) into the Windows Fonts folder "
             "and list it for all users" + (
                 "; unregister and delete the per-user copy" if PER_USER_COPY in state.missing else "")) \
        if windows else ("copy Kazma's bundled IBM Plex Sans Arabic into " + (
            "~/Library/Fonts" if platform.os == "macos" else "~/.local/share/fonts/kazma, then fc-cache"))
    return [Step(title, action="fonts:house", admin=windows, dep="fonts", shown=shown)]


def install_plan(platform: Platform, states: list[DepState]) -> list[Step]:
    """The steps that put in what *states* found missing, nothing more."""
    if platform.manager is None:
        return []
    table = PACKAGES[platform.manager]
    steps: list[Step] = []
    if platform.manager == "apt" and any(
            s.ok is False and table.get(s.name) and (s.name != "fonts" or "fonts" in s.missing)
            and s.missing != [DOCKER_GROUP] for s in states):
        steps.append(Step("refresh the package lists", ("sudo", "apt-get", "update")))
    for state in states:
        if state.ok is not False:
            if state.name == "malware":
                # A scanner that scans, without its daemon: only the daemon's
                # steps (all optional, :func:`_clamd_steps`).
                steps.extend(_clamd_steps(platform, state.missing))
            continue
        packages = table.get(state.name)
        if state.name == "malware" and "clamav" not in state.missing:
            steps.extend(_clamav_repair_steps(platform, state.missing))
            continue
        if state.name == "ocr" and platform.manager == "winget" and state.missing != ["tesseract"]:
            steps.extend(Step(f"download Tesseract's {lang} model", action=f"tessdata:{lang}", dep="ocr")
                         for lang in state.missing if lang in TESSDATA)
            continue
        if state.name == "fonts":
            if packages and "fonts" in state.missing:
                steps.append(Step(f"install {LABELS['fonts']}", _install(platform, packages), dep="fonts"))
            steps.extend(_house_font_steps(platform, state))
            continue
        if state.name == "docker" and state.missing == [DOCKER_GROUP]:
            steps.extend(_docker_access_steps(platform))
            continue
        if packages is None:
            continue
        steps.append(Step(f"install {LABELS[state.name]}", _install(platform, packages),
                          admin=platform.manager in ("winget",), dep=state.name))
        if state.name == "docker":
            steps.extend(_docker_access_steps(platform))
        if state.name == "ocr" and platform.manager == "winget":
            steps.extend(Step(f"download Tesseract's {lang} model", action=f"tessdata:{lang}", dep="ocr")
                         for lang in TESSDATA)
        if state.name == "malware":
            steps.extend(_clamav_repair_steps(platform, ["freshclam config", "signatures", "freshclam schedule",
                                                         "clamd config", "clamd service"], fresh_install=True))
    return steps


#: The name each check puts in ``missing`` while the dependency's own package
#: is not installed (the models and the signature schedule come after it).
_PACKAGE_MISSING = {"vcruntime": "vcruntime", "ocr": "tesseract", "office": "libreoffice", "malware": "clamav",
                    "fonts": "fonts", "node": "node", "docker": "docker"}


def installs_package(step: Step) -> bool:
    """Whether *step* is the one that installs its dependency's package (not a
    model download or the signature schedule that follows it)."""
    return bool(step.dep) and step.title == f"install {LABELS.get(step.dep, step.dep)}"


def package_is_in(state: DepState) -> bool:
    """Whether the dependency's package is installed now, whatever is still
    missing after it. An installer can fail after it installed (winget answers
    a cancelled or interrupted run with an error), so a failed install step is
    judged by a check, never by its exit code alone."""
    return state.ok is not False or _PACKAGE_MISSING.get(state.name, state.name) not in state.missing


def fetch_tessdata(lang: str, folder: Path, *, opener: Callable[..., Any] | None = None) -> Path:
    """Download Tesseract's *lang* model into *folder*, kept only when its
    size and SHA-256 are the pinned ones (:data:`TESSDATA`)."""
    if opener is None:
        from kazma_core.http_tls import open_download as opener
    url, size, digest = TESSDATA[lang]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{lang}.traineddata"
    partial = target.with_suffix(".traineddata.partial")
    hasher = hashlib.sha256()
    got = 0
    with opener(url, timeout=120) as response, open(partial, "wb") as out:  # noqa: S310 -- a pinned https URL
        while chunk := response.read(1 << 16):
            got += len(chunk)
            if got > size:
                break
            hasher.update(chunk)
            out.write(chunk)
    if got != size or hasher.hexdigest() != digest:
        partial.unlink(missing_ok=True)
        raise ValueError(f"{lang}.traineddata did not match its pinned size and SHA-256; nothing was kept")
    os.replace(partial, target)
    return target


def tessdata_folder(which: Callable[[str], str | None] = shutil.which) -> Path | None:
    """Where the Tesseract that is installed reads its models."""
    exe = _tesseract(which)
    return Path(exe).parent / "tessdata" if exe else None


def record_system(states: list[DepState], path: Path | None = None) -> Path:
    """Record what ``kazma setup system`` found (atomically), beside the
    Postgres record: ``{"system": {name: {ok, detail, missing, at}}}``.
    ``missing`` is the typed list (a program, a language, the docker group)
    a reader may act on -- the Kazma Guide reads these instead of starting
    the programs again; ``detail`` is words."""
    import json
    import time

    from kazma_core.atomic_files import atomic_write_text
    from kazma_core.postgres_service import _record_path, read_record

    target = path or _record_path()
    data = read_record(target)
    now = time.time()
    data.update({"version": 1, "system": {s.name: {"ok": s.ok, "detail": s.detail, "missing": list(s.missing),
                                                  "at": now} for s in states}})
    atomic_write_text(target, json.dumps(data, indent=2))
    return target


def freshclam_agent_plist(freshclam: str) -> str:
    """The macOS launchd job: freshclam every day at 04:00."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>{FRESHCLAM_AGENT}</string>
<key>ProgramArguments</key><array><string>{freshclam}</string></array>
<key>StartCalendarInterval</key><dict><key>Hour</key><integer>4</integer><key>Minute</key><integer>0</integer></dict>
</dict></plist>
"""


#: Words in a computer's maker or model that say it is a virtual machine.
_VM_MARKERS = ("virtual machine", "vmware", "virtualbox", "kvm", "qemu", "parallels", "xen")

#: Asks Windows what it is and whether the CPU's virtualization is on, as one
#: JSON line (CIM: no WMIC, which newer Windows no longer ships).
_VIRTUALIZATION_QUERY = (
    "$cs = Get-CimInstance Win32_ComputerSystem; "
    "$p = Get-CimInstance Win32_Processor | Select-Object -First 1; "
    "[pscustomobject]@{model = ($cs.Manufacturer + ' ' + $cs.Model); "
    "hypervisor = [bool]$cs.HypervisorPresent; firmware = [bool]$p.VirtualizationFirmwareEnabled} "
    "| ConvertTo-Json -Compress")


@dataclass
class DockerReadiness:
    """Whether Docker can run here, asked before it is installed: ``ok``
    True, False (it cannot: ``problem`` says why and what to do) or None
    (cannot tell: ``note`` says what to check). ``wsl_missing``: Windows needs
    WSL 2 first, and a restart after it."""

    ok: bool | None
    problem: str = ""
    note: str = ""
    wsl_missing: bool = False


def docker_readiness(platform: Platform, *, run: Runner = subprocess.run) -> DockerReadiness:
    """What stands between this machine and a running Docker engine.

    On Windows Docker Desktop runs its engine in WSL 2, which needs the CPU's
    virtualization: turned on in the firmware, and passed through by the host
    when Windows is itself a virtual machine (the drill VM, 2026-11-07: no
    WSL could start there, and Docker Desktop asked for one at every sign-in).
    Elsewhere Docker runs on the kernel: nothing to ask before the install.
    With a hypervisor running (Hyper-V on), Windows no longer reports the
    firmware's switch, so only a switch reported off is a refusal."""
    if platform.os != "windows":
        return DockerReadiness(True)
    import json

    code, text = _out(run, ["powershell", "-NoProfile", "-NonInteractive", "-Command", _VIRTUALIZATION_QUERY])
    facts: dict[str, Any] = {}
    if code == 0:
        lines = [line for line in text.splitlines() if line.strip().startswith("{")]
        try:
            facts = json.loads(lines[-1]) if lines else {}
        except ValueError:
            facts = {}
    wsl_code, _ = _out(run, ["wsl", "--status"])
    wsl_missing = wsl_code != 0
    model = str(facts.get("model") or "").lower()
    if any(marker in model for marker in _VM_MARKERS):
        return DockerReadiness(None, note=(
            "this Windows is a virtual machine: Docker runs here only when its host passes "
            "virtualization through (Hyper-V, with the VM off: Set-VMProcessor -VMName <name> "
            "-ExposeVirtualizationExtensions $true)"), wsl_missing=wsl_missing)
    if facts and not facts.get("hypervisor") and facts.get("firmware") is False:
        return DockerReadiness(False, problem=(
            "virtualization is turned off in this computer's firmware (BIOS/UEFI): turn on Intel VT-x "
            "or AMD-V there, then run setup again"), wsl_missing=wsl_missing)
    if not facts:
        return DockerReadiness(None, note="Windows did not say whether virtualization is on",
                               wsl_missing=wsl_missing)
    return DockerReadiness(True, wsl_missing=wsl_missing)

