"""One finder for each program Kazma runs from the machine (§35, §39, §19 E).

The live install, 5 Dec 2026: every document upload was refused, "a malware
scan is required and no scanner can run". ClamAV was installed, in
``C:\\Program Files\\ClamAV``, a folder winget does not put on the PATH.
``kazma setup system`` looked there and said "ok"; the scanner itself
(``documents.malware``) looked on the PATH only and found nothing. Two
copies of one decision gave two answers, and Tesseract (``documents.ocr``
on the PATH, setup also in ``Program Files\\Tesseract-OCR``) and npx (setup,
the MCP manager and Kazma Watch's setup, each with its own folders) had the
same split.

Here is the one answer: :func:`find` looks on the PATH (*which*, so a test
or setup's own lookup can stand in), then in the folders the program's
installer puts it in on this OS (:data:`_FOLDERS`). Every module asks it;
the gate ``tests/test_one_finder_per_host_program.py`` reads the product's
source and fails when a program is looked up in two modules, or a program
named in :data:`FINDERS` is looked up outside its finder.

Docker (``docker_cli.find_docker_cli``), uv (``uv_cli.find_uv``) and
LibreOffice (``documents.binaries.find_soffice``) keep their own finders,
which do more than look (pin an engine, prefer the console binary); they are
named in :data:`FINDERS` so nothing else looks for them either.

:func:`clamav_layout` says where ClamAV keeps its configuration, the sample
it is made from, and its signature database, for the scanner, setup and the
alerts alike.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["CLAMAV_PROGRAMS", "CLAMD_PORT", "FINDERS", "FRESHCLAM_OK_CODES", "SIGNATURE_MAX_AGE_DAYS",
           "ClamavLayout", "ClamdAddress", "clamav_layout", "clamd_address", "clamd_config_text", "expected_path", "find", "find_clamav", "freshclam_config_problem",
           "freshclam_config_text", "clean_scan", "locate", "parse_clam_version", "scan_argv", "this_os"]

Which = Callable[[str], str | None]

#: The ClamAV programs Kazma runs: the scanner, the daemon's client, the
#: signature refresh, and the daemon (setup installs it as a service).
CLAMAV_PROGRAMS = ("clamscan", "clamdscan", "freshclam", "clamd")

#: Which module is the one that looks for each program (repository paths).
#: A program not named here may be looked up in one module only (the gate).
FINDERS: dict[str, str] = {
    **{name: "kazma-core/kazma_core/host_programs.py" for name in (
        *CLAMAV_PROGRAMS, "tesseract", "npx", "npm", "node", "rclone", "fc-list", "fc-cache")},
    "docker": "kazma-core/kazma_core/docker_cli.py",
    "uv": "kazma-core/kazma_core/uv_cli.py",
    "soffice": "kazma-core/kazma_core/documents/binaries.py",
    "libreoffice": "kazma-core/kazma_core/documents/binaries.py",
}

#: Each program's Windows file names, in the order tried in a folder.
_WINDOWS_NAMES = {"npx": ("npx.cmd",), "npm": ("npm.cmd",), "node": ("node.exe",)}

_CLAMAV_HOME = "ClamAV"
_BREW_BINS = ("/opt/homebrew/bin", "/usr/local/bin")


def this_os() -> str:
    """``windows``, ``macos`` or ``linux`` (any other POSIX)."""
    if os.name == "nt":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def _program_files() -> list[Path]:
    """Both Program Files folders, as this process's environment names them."""
    roots = [os.environ.get("PROGRAMFILES") or r"C:\Program Files", os.environ.get("PROGRAMFILES(X86)") or ""]
    return [Path(root) for root in dict.fromkeys(roots) if root]


def _folders(name: str, os_name: str) -> list[Path]:
    """Where *name*'s installer puts it on *os_name*, besides the PATH.

    The machine's own folders: the root ``conftest.py`` hides them from a test
    that does not name its own ``PROGRAMFILES`` (no test finds this PC's
    real ClamAV, testing-1)."""
    if os_name == "windows":
        if name in CLAMAV_PROGRAMS:
            return [root / _CLAMAV_HOME for root in _program_files()]
        if name == "tesseract":
            local = os.environ.get("LOCALAPPDATA") or ""
            return [root / "Tesseract-OCR" for root in _program_files()] + (
                [Path(local) / "Programs" / "Tesseract-OCR"] if local else [])
        if name in ("npx", "npm", "node"):
            # Node updates can leave the PATH naming a removed folder
            # (2026-09-03: npx vanished machine-wide mid-update); nvm-windows
            # links the active version at NVM_SYMLINK.
            # nvm-windows' link only where NVM_SYMLINK names it: a folder at a
            # drive's root (C:\nvm4w) is one any local account can create.
            appdata = os.environ.get("APPDATA") or ""
            nvm = os.environ.get("NVM_SYMLINK") or ""
            return [*(root / "nodejs" for root in _program_files()),
                    *([Path(nvm)] if nvm else []),
                    *([Path(appdata) / "npm"] if appdata else [])]
        return []
    if name in (*CLAMAV_PROGRAMS, "tesseract", "npx", "npm", "node", "rclone"):
        # A service started by launchd or systemd has a short PATH: Homebrew's
        # folders are not on it, nor always /usr/local/bin.
        return [Path(p) for p in (_BREW_BINS if os_name == "macos" else ("/usr/bin", "/usr/local/bin"))]
    return []


def _file_names(name: str, os_name: str) -> tuple[str, ...]:
    if os_name != "windows":
        return (name,)
    return _WINDOWS_NAMES.get(name, (f"{name}.exe",))


def expected_path(name: str, os_name: str | None = None) -> str:
    """Where *name*'s installer puts it on this OS: for a step written before
    the program is installed (setup's daily signature task). The bare name
    where no folder is known."""
    os_name = os_name or this_os()
    folders = _folders(name, os_name)
    return str(folders[0] / _file_names(name, os_name)[0]) if folders else name


def _usable_hit(found: str | None) -> bool:
    """A PATH answer Kazma may run: an absolute path, not in the current
    folder. ``shutil.which`` on Windows looks in the current folder first
    (unless ``NoDefaultCurrentDirectoryInExePath`` is set) and can answer
    ``.\\freshclam.EXE``: a program whoever wrote that folder chose."""
    if not found:
        return False
    path = Path(found)
    if not path.root:  # ".\freshclam.EXE", "freshclam": relative to wherever this runs
        # Off Windows, a Windows path ("C:\Program Files\...") is absolute by
        # its own form and no folder of this host is its current folder: a
        # machine acted out on another system (the install tests on Linux).
        # On Windows it has a root, and is judged below like any other.
        windows_path = PureWindowsPath(found)
        return os.name != "nt" and bool(windows_path.drive and windows_path.root)
    try:
        return path.parent.resolve() != Path.cwd().resolve()
    except OSError:
        return False


def _path_search(name: str, os_name: str) -> str | None:
    """*name* in the PATH's own folders, never the current one (what
    ``shutil.which`` answers once a current-folder hit is set aside)."""
    try:
        here = Path.cwd().resolve()
    except OSError:
        here = None
    exts = [""] if os_name != "windows" else [e for e in (os.environ.get("PATHEXT") or ".EXE;.CMD;.BAT").split(";")
                                              if e]
    for entry in (os.environ.get("PATH") or "").split(os.pathsep):
        if not entry or entry == os.curdir or not Path(entry).is_absolute():
            continue
        try:
            if here is not None and Path(entry).resolve() == here:
                continue
        except OSError:
            continue
        for ext in exts:
            candidate = Path(entry) / (name if name.lower().endswith(ext.lower()) else name + ext)
            try:
                if candidate.is_file() and (os_name == "windows" or os.access(candidate, os.X_OK)):
                    return str(candidate)
            except OSError:
                continue
    return None


def find(name: str, *, which: Which | None = None, os_name: str | None = None) -> str | None:
    """*name* on the PATH (*which*, ``shutil.which`` by default), else in the
    folder its installer puts it in on this OS; None when it is in neither.
    Only an absolute path outside the current folder is an answer
    (:func:`_usable_hit`)."""
    os_name = os_name or this_os()
    found = (which or shutil.which)(name)
    if found and not _usable_hit(found):
        found = _path_search(name, os_name) if which is None else None
    if found:
        return found
    for folder in _folders(name, os_name):
        for file_name in _file_names(name, os_name):
            candidate = folder / file_name
            try:
                if candidate.is_file():
                    return str(candidate)
            except OSError:  # a folder this account may not read: not there
                continue
    return None


def locate(name: str) -> str | None:
    """*name* by its declared finder (:data:`FINDERS`): Docker's, uv's,
    LibreOffice's, ClamAV's, else :func:`find`. For code handed a program's
    name at run time (a document engine's manifest, a report of the
    environment): a name in a variable must give the same answer as the
    code that runs that program (the review of 5ed20a3bc)."""
    finder = FINDERS.get(name)
    if finder == FINDERS["docker"]:
        from kazma_core.docker_cli import find_docker_cli

        return find_docker_cli()
    if finder == FINDERS["uv"]:
        from kazma_core.uv_cli import find_uv

        return find_uv()
    if finder == FINDERS["soffice"]:
        from kazma_core.documents.binaries import find_soffice

        return find_soffice()
    if name in CLAMAV_PROGRAMS:
        return find_clamav(name)
    return find(name)


def _installed_clamav(program: str) -> str | None:
    """*program* in ClamAV's Windows install folders (Program Files, only an
    administrator may write there), else None."""
    for folder in _folders(program, "windows"):
        candidate = folder / _file_names(program, "windows")[0]
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def find_clamav(program: str, *, which: Which | None = None, os_name: str | None = None,
                elevated: bool = False) -> str | None:
    """``clamscan``, ``clamdscan``, ``freshclam`` or ``clamd``.

    On Windows the install folders come first (Program Files: only an
    administrator writes there), then the PATH. *elevated*: the program runs
    with an administrator's rights or goes into the daily task setup makes
    (``/RL HIGHEST``) -- then ONLY the install folders: a ``freshclam.exe``
    in a folder of the PATH this account can write must never become what
    an elevated task runs (the review of 5ed20a3bc). Elsewhere
    :func:`find`, then beside the other ClamAV programs found."""
    if program not in CLAMAV_PROGRAMS:
        raise ValueError(f"not a ClamAV program: {program}")
    os_name = os_name or this_os()
    if os_name == "windows":
        installed = _installed_clamav(program)
        if installed or elevated:
            return installed
    found = find(program, which=which, os_name=os_name)
    if found:
        return found
    for other in CLAMAV_PROGRAMS:
        if other == program:
            continue
        beside = find(other, which=which, os_name=os_name)
        if beside:
            sibling = Path(beside).with_name(_file_names(program, os_name)[0])
            if sibling.is_file():
                return str(sibling)
    return None


@dataclass(frozen=True)
class ClamavLayout:
    """Where ClamAV keeps what it needs: ``config`` (freshclam.conf), the
    ``sample`` setup makes it from, and the signature ``database`` folder.
    ``writes_config``: whether setup makes the configuration here (Windows
    and Homebrew ship only the samples; a Linux package ships its own).
    ``scanner`` and ``freshclam``: the programs setup runs (None: not
    installed where setup looks). ``clamd_config``: the daemon's
    configuration (where it listens), ``clamd_sample`` the sample setup makes
    it from (Windows), ``clamd`` the daemon's program (Windows: setup
    installs it as a service)."""

    config: Path | None
    sample: Path | None
    database: Path | None
    writes_config: bool
    scanner: str | None = None
    freshclam: str | None = None
    clamd_config: Path | None = None
    clamd_sample: Path | None = None
    clamd: str | None = None

    def signature_files(self) -> list[Path]:
        """The signature files in the database folder (``*.cvd``, ``*.cld``)."""
        if self.database is None:
            return []
        try:
            return sorted(p for p in self.database.iterdir() if p.suffix.lower() in (".cvd", ".cld", ".cud"))
        except OSError:
            return []


def _configured_database(config: Path | None) -> Path | None:
    """The ``DatabaseDirectory`` a freshclam.conf names, if it names one."""
    if config is None:
        return None
    try:
        lines = config.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        fields = line.strip().split(None, 1)
        if len(fields) == 2 and fields[0] == "DatabaseDirectory":
            return Path(fields[1].strip().strip('"'))
    return None


def _brew_prefix(program: str | None) -> Path:
    """The Homebrew prefix a ClamAV program belongs to, read from where it
    was FOUND, never where its link leads: ``/opt/homebrew/bin/freshclam``
    is a link into ``Cellar/clamav/<version>/bin``, and the old resolved
    path put the configuration in the Cellar (the review of 5ed20a3bc: on
    every Mac the check said the configuration was missing). A path inside
    the Cellar is read up to it. With no program: the first prefix there is
    (Apple silicon's ``/opt/homebrew``, Intel's ``/usr/local``)."""
    if program:
        path = Path(program)
        parts = path.parts
        if "Cellar" in parts:
            return Path(*parts[:parts.index("Cellar")])
        return path.parent.parent
    for folder in _BREW_BINS:
        if Path(folder).is_dir():
            return Path(folder).parent
    return Path(_BREW_BINS[0]).parent


def clamav_layout(*, which: Which | None = None, os_name: str | None = None,
                  elevated: bool = False) -> ClamavLayout:
    """ClamAV's configuration, sample, database and programs on this machine.

    Windows (1.x): all in the install folder -- ``freshclam.conf``,
    ``conf_examples\\freshclam.conf.sample``, ``database``; *elevated*
    (setup writes or runs there): the Program Files install only.
    Homebrew: ``<prefix>/etc/clamav/freshclam.conf(.sample)``,
    ``<prefix>/var/lib/clamav`` (:func:`_brew_prefix`). Linux packages:
    ``/etc/clamav/freshclam.conf`` (the package's own) and
    ``/var/lib/clamav``. A freshclam.conf that names a ``DatabaseDirectory``
    is believed."""
    os_name = os_name or this_os()

    def program(name: str) -> str | None:
        return find_clamav(name, which=which, os_name=os_name, elevated=elevated)

    scanner = program("clamscan") or program("clamdscan")
    freshclam = program("freshclam")
    anchor = freshclam or scanner
    if os_name == "windows":
        home = Path(anchor).parent if anchor else None
        if home is None:
            return ClamavLayout(None, None, None, True)
        config = home / "freshclam.conf"
        database = _configured_database(config if config.is_file() else None) or home / "database"
        return ClamavLayout(config, home / "conf_examples" / "freshclam.conf.sample", database, True,
                            scanner, freshclam, home / "clamd.conf", home / "conf_examples" / "clamd.conf.sample",
                            program("clamd"))
    if os_name == "macos":
        prefix = _brew_prefix(anchor)
        config = prefix / "etc" / "clamav" / "freshclam.conf"
        database = _configured_database(config if config.is_file() else None) or prefix / "var" / "lib" / "clamav"
        # The daemon's address only beside a ClamAV found: never a prefix's
        # guessed folder (a test, a machine with no ClamAV).
        clamd_config = config.with_name("clamd.conf") if anchor else None
        return ClamavLayout(config, config.with_name("freshclam.conf.sample"), database, True, scanner, freshclam,
                            clamd_config, config.with_name("clamd.conf.sample"), program("clamd"))
    config = Path("/etc/clamav/freshclam.conf")  # Debian's; Fedora's is /etc/freshclam.conf
    if not config.is_file() and Path("/etc/freshclam.conf").is_file():
        config = Path("/etc/freshclam.conf")
    database = _configured_database(config if config.is_file() else None) or Path("/var/lib/clamav")
    clamd_config = next((Path(p) for p in LINUX_CLAMD_CONFIGS if Path(p).is_file()),
                        Path(LINUX_CLAMD_CONFIGS[0]) if LINUX_CLAMD_CONFIGS else None)
    return ClamavLayout(config, None, database, False, scanner, freshclam, clamd_config)


# -- where the daemon listens ------------------------------------------------------------

#: The daemon's configuration on Linux, in the order looked at: Debian's
#: (package clamav-daemon), Fedora's (package clamd, service clamd@scan).
#: The root ``conftest.py`` empties it: no test reaches this machine's clamd.
LINUX_CLAMD_CONFIGS: tuple[str, ...] = ("/etc/clamav/clamd.conf", "/etc/clamd.d/scan.conf")
#: The loopback port setup has clamd listen on (ClamAV's own default).
CLAMD_PORT = 3310
#: The addresses Kazma sends document bytes to: this machine only (§19 E).
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}
#: The clamd.conf options setup sets (each other line of the sample is kept).
_CLAMD_KEYS = ("Example", "TCPSocket", "TCPAddr", "LocalSocket", "DatabaseDirectory", "StreamMaxLength",
               "LogFile", "LogFileMaxSize", "LogRotate", "LogTime")
#: The biggest stream clamd takes. Past it, the scan is clamscan's (which
#: reads the file from disk): never a refusal, never "clean".
CLAMD_STREAM_MAX = "400M"


@dataclass(frozen=True)
class ClamdAddress:
    """Where a clamd listens: a local Unix ``socket``, or a loopback TCP
    ``host`` and ``port``. ``config``: the clamd.conf that said so."""

    socket: str | None = None
    host: str = "127.0.0.1"
    port: int | None = None
    config: Path | None = None

    def describe(self) -> str:
        if self.socket:
            return self.socket
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


def _conf_options(text: str) -> dict[str, str]:
    """A ClamAV configuration's set options (the last line of each wins),
    quotes taken off; ``Example`` is there when the line is."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        fields = line.strip().split(None, 1)
        if not fields or fields[0].startswith("#"):
            continue
        out[fields[0]] = fields[1].strip().strip('"') if len(fields) == 2 else ""
    return out


def clamd_address(layout: ClamavLayout | None = None, *, os_name: str | None = None) -> tuple[ClamdAddress | None, str]:
    """The one answer to "where does clamd listen?": read from the daemon's
    configuration (*layout*'s ``clamd_config``, :func:`clamav_layout` by
    default). ``(address, "")``, or ``(None, why there is none)``.

    A local socket is used where this OS has them; otherwise a TCP port, on
    a loopback address only -- a clamd that listens on every address is
    asked on 127.0.0.1, one bound to another machine's address is never sent
    a document (§19 E: document bytes stay on this machine). Whether the
    daemon is running is :func:`kazma_core.clamd_client.ping`'s answer."""
    os_name = os_name or this_os()
    where = layout if layout is not None else clamav_layout(os_name=os_name)
    path = where.clamd_config
    if path is None:
        return None, "ClamAV was not found, so neither was its clamd.conf"
    try:
        options = _conf_options(path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return None, f"{path} is missing"
    except OSError as exc:
        return None, f"{path} cannot be read ({type(exc).__name__})"
    if "Example" in options:
        return None, f"{path} still holds the sample's Example line"
    sock = options.get("LocalSocket")
    if sock and os_name != "windows":
        return ClamdAddress(socket=sock, config=path), ""
    port_text = options.get("TCPSocket", "")
    if not port_text.isdigit():
        return None, f"{path} names no TCPSocket" + ("" if os_name == "windows" else " or LocalSocket")
    host = options.get("TCPAddr", "") or "127.0.0.1"
    if host in ("0.0.0.0", "::"):  # every address: this machine's loopback among them
        host = "127.0.0.1" if host == "0.0.0.0" else "::1"
    if host not in _LOOPBACK and not host.startswith("127."):
        return None, (f"{path} has clamd listen on {host}, not this machine's loopback: Kazma sends "
                      "document bytes to a clamd on this machine only")
    return ClamdAddress(host="127.0.0.1" if host == "localhost" else host, port=int(port_text), config=path), ""


def clamd_config_text(base_text: str, database: Path | None, log_folder: Path | None) -> str:
    """clamd.conf made from *base_text* (the sample, or a configuration that
    names no address Kazma can use): without the ``Example`` line, and with
    the options Kazma needs set -- a loopback TCP port, the signature folder
    freshclam fills, a stream limit above the upload limit, a small log.
    Every other line is kept as it was."""
    kept = [line for line in base_text.splitlines()
            if (line.strip().split(None, 1) or [""])[0] not in _CLAMD_KEYS]
    ours = ["", "# Set by kazma setup system: Kazma scans each upload through this daemon.",
            f"TCPSocket {CLAMD_PORT}", "TCPAddr 127.0.0.1", f"StreamMaxLength {CLAMD_STREAM_MAX}"]
    if database is not None:
        ours.append(f'DatabaseDirectory "{database}"')
    if log_folder is not None:
        ours += [f'LogFile "{log_folder / "clamd.log"}"', "LogFileMaxSize 10M", "LogRotate yes", "LogTime yes"]
    return "\n".join(kept + ours) + "\n"


# -- what ClamAV says about its signatures ---------------------------------------------

#: Signatures older than this are out of date (ClamAV's own warning threshold;
#: freshclam publishes several a day).
SIGNATURE_MAX_AGE_DAYS = 7.0
#: freshclam's exit codes that mean the signatures are current: 0 downloaded,
#: 1 already current.
FRESHCLAM_OK_CODES = (0, 1)
_MONTHS = {name: i for i, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}


def _ctime(text: str) -> datetime | None:
    """``Tue Sep 22 09:27:06 2026`` (C ``ctime``, local time), read without
    the process locale."""
    fields = text.split()
    if len(fields) != 5:
        return None
    month = _MONTHS.get(fields[1][:3].lower())
    try:
        hour, minute, second = (int(x) for x in fields[3].split(":"))
        return datetime(int(fields[4]), month or 0, int(fields[2]), hour, minute, second)
    except (TypeError, ValueError):
        return None


def parse_clam_version(text: str, *, now: datetime | None = None) -> dict[str, Any]:
    """What ``clamscan --version`` says: ``ClamAV <engine>/<daily>/<built>``.

    A scanner with no signature database prints the engine alone, and cannot
    scan: ``database`` False. ``database`` None: no ClamAV line at all (the
    program did not answer)."""
    first = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    if not first.startswith("ClamAV "):
        return {"engine": None, "daily_version": None, "built": None, "age_days": None, "stale": None,
                "database": None}
    parts = first[len("ClamAV "):].split("/", 2)
    built = _ctime(parts[2]) if len(parts) == 3 else None
    age = None
    if built is not None:
        age = round(max(0.0, ((now or datetime.now()) - built).total_seconds() / 86400.0), 1)
    return {
        "engine": parts[0].strip() or None,
        "daily_version": int(parts[1]) if len(parts) == 3 and parts[1].strip().isdigit() else None,
        "built": built.isoformat(timespec="seconds") if built else None,
        "age_days": age,
        # None: no database the version line names -- not known to be fresh.
        "stale": None if age is None else age > SIGNATURE_MAX_AGE_DAYS,
        "database": len(parts) == 3,
    }


def freshclam_config_problem(layout: ClamavLayout) -> str | None:
    """Why freshclam cannot run with *layout*'s configuration, or None.

    ClamAV on Windows and Homebrew ship only ``freshclam.conf.sample``, whose
    ``Example`` line freshclam refuses: with no configuration it exits 2 (the
    live install's KazmaFreshclam task, every day from 19 Nov to 5 Dec 2026).
    A Linux package ships its own configuration: not judged here."""
    if not layout.writes_config or layout.config is None:
        return None
    try:
        lines = layout.config.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return f"{layout.config} is missing"
    except OSError as exc:
        return f"{layout.config} cannot be read ({type(exc).__name__})"
    if any(line.strip() == "Example" for line in lines):
        return f"{layout.config} still holds the sample's Example line"
    return None


def freshclam_config_text(sample_text: str) -> str:
    """freshclam.conf made from its sample: the sample without its ``Example``
    line (the line that marks an unedited sample, which freshclam refuses)."""
    kept = [line for line in sample_text.splitlines() if line.strip() != "Example"]
    return "\n".join(kept) + "\n"


# -- a scan that proves the scanner scans ------------------------------------------------

#: What a clean-scan check scans: plain text no signature matches.
CLEAN_SAMPLE = b"Kazma's malware scanner check: a plain text file with nothing in it.\n"
#: How long one scan may take (the scanner loads its whole database first:
#: 6.5-7 s on the live install).
SCAN_TIMEOUT_S = 120.0


def scan_argv(binary: str, path: str) -> list[str]:
    """How Kazma runs a ClamAV scan of *path*: exit 0 clean, 1 infected,
    anything else an error. ``clamdscan`` passes the open file to its
    daemon."""
    if Path(binary).stem.lower() == "clamdscan":
        return [binary, "--fdpass", "--no-summary", "--stdout", path]
    return [binary, "--no-summary", "--stdout", path]


def clean_scan(binary: str | None, run: Callable[..., Any], *,
               clamd: ClamdAddress | None = None) -> tuple[bool, str]:
    """Scan a small clean file the way an upload is scanned
    (``malware_scan.scan_file``: the daemon at *clamd* when given, else
    *binary*, through *run*, ``subprocess.run``'s shape) and expect it clean:
    ``--version`` and a database folder holding files do not prove a scan
    works (a scanner Windows does not let start, a database it cannot load, a
    scan past its time). ``(ok, what happened)``."""
    import tempfile

    from kazma_core.malware_scan import scan_file

    fd, name = tempfile.mkstemp(prefix="kazma-clean-scan-", suffix=".txt")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(CLEAN_SAMPLE)
        verdict = scan_file(name, clamscan=binary, clamd=clamd, run=run, timeout=SCAN_TIMEOUT_S)
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    how = f" (through {verdict.route})" if verdict.route == "clamd" else ""
    if verdict.status == "clean":
        return True, f"a scan of a small clean file passed{how}"
    if verdict.status == "infected":
        return False, f"it named a threat in a small clean file{how}" + (
            f": {verdict.signature}" if verdict.signature else "")
    if "timed out" in verdict.detail or "did not finish" in verdict.detail:
        return False, f"a scan of a small clean file took longer than {SCAN_TIMEOUT_S:.0f} s{how}"
    if verdict.status == "skipped":
        return False, f"no scanner could scan a small clean file ({verdict.detail})"
    return False, f"a scan of a small clean file failed{how}: {verdict.detail[:200]}"
