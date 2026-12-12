"""Uploads are scanned through ClamAV's daemon when it answers (6 Dec 2026).

The live install: a tiny document upload took about 35 s, because every
scan ran clamscan, which loads the whole signature database first (7.4 s
warm on the dev PC; twice per upload: at intake and when its job runs).
``malware_scan.scan_file`` now sends the file to clamd over INSTREAM when
the probe found it answering, and falls back to clamscan when it does not.

A stub clamd (a local TCP socket speaking the ``z`` commands) stands in for
the daemon; a recording ``run`` stands in for clamscan. Each answer gets its
verdict: clean, infected, an error, a timeout, an answer not known, a
connection closed without one -- never "clean" but the first -- and a daemon
that cannot be reached, or whose stream limit the file passes, falls back to
clamscan. The old route (clamscan for every scan, with a stubbed database
load) is the measured control.
"""

from __future__ import annotations

import logging
import socket
import struct
import subprocess
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from kazma_core import clamd_client, host_programs
from kazma_core.documents import malware
from kazma_core.documents.config import DocumentConfig
from kazma_core.documents.errors import DocumentSecurityError
from kazma_core.host_programs import ClamavLayout, ClamdAddress
from kazma_core.malware_scan import scan_file


def _ctime(when: datetime) -> str:
    days = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    return f"{days[when.weekday()]} {months[when.month - 1]} {when.day:2d} {when:%H:%M:%S} {when.year}"


class StubClamd:
    """A clamd on 127.0.0.1 that answers INSTREAM as *mode* says:
    ``clean``, ``infected``, ``error``, ``too_large``, ``garbage``,
    ``close`` (no answer), ``hang`` (never answers)."""

    def __init__(self, mode: str = "clean") -> None:
        self.mode = mode
        self.streams: list[bytes] = []
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(8)
        self.port = self.server.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @property
    def address(self) -> ClamdAddress:
        return ClamdAddress(port=self.port)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    @staticmethod
    def _read_exact(conn: socket.socket, n: int) -> bytes:
        got = b""
        while len(got) < n:
            chunk = conn.recv(n - len(got))
            if not chunk:
                raise ConnectionError("closed")
            got += chunk
        return got

    def _one(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(10)
            command = b""
            while not command.endswith(b"\0"):
                chunk = conn.recv(1)
                if not chunk:
                    return
                command += chunk
            if command == b"zPING\0":
                conn.sendall(b"PONG\0")
                return
            if command == b"zVERSION\0":
                built = _ctime(datetime.now() - timedelta(hours=3))
                conn.sendall(f"ClamAV 1.5.5/28207/{built}\0".encode())
                return
            if command != b"zINSTREAM\0":
                conn.sendall(b"UNKNOWN COMMAND\0")
                return
            data = b""
            try:
                while True:
                    (size,) = struct.unpack(">I", self._read_exact(conn, 4))
                    if size == 0:
                        break
                    data += self._read_exact(conn, size)
            except ConnectionError:
                return
            self.streams.append(data)
            answers = {"clean": b"stream: OK\0", "infected": b"stream: Eicar-Test-Signature FOUND\0",
                       "error": b"stream: Can't allocate memory ERROR\0",
                       "too_large": b"INSTREAM size limit exceeded. ERROR\0",
                       "garbage": b"what is this\0"}
            if self.mode == "hang":
                self._stop.wait(5)
                return
            if self.mode == "close":
                return
            conn.sendall(answers[self.mode])

    def close(self) -> None:
        self._stop.set()
        self.server.close()


@pytest.fixture
def clamd():
    stub = StubClamd()
    yield stub
    stub.close()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Clamscan:
    """``subprocess.run``'s shape, answering as clamscan would: exit *code*,
    after *load_s* (the signature database it loads first)."""

    def __init__(self, code: int = 0, load_s: float = 0.0, raises: BaseException | None = None) -> None:
        self.code, self.load_s, self.raises = code, load_s, raises
        self.ran: list[list[str]] = []

    def __call__(self, argv, **kw):
        self.ran.append(list(argv))
        if self.raises is not None:
            raise self.raises
        if self.load_s:
            time.sleep(self.load_s)
        out = f"{argv[-1]}: Eicar-Signature FOUND\n" if self.code == 1 else ""
        return subprocess.CompletedProcess(argv, self.code, out, "LibClamAV Error: x\n" if self.code == 2 else "")


@pytest.fixture
def upload(tmp_path) -> Path:
    path = tmp_path / "upload.txt"
    path.write_bytes(b"SECRET-TEXT-7719 a small document\n")
    return path


# -- the daemon's answers -----------------------------------------------------------------


def test_a_clean_answer_is_clean_and_clamscan_never_runs(clamd, upload):
    clamscan = Clamscan()
    verdict = scan_file(upload, clamscan="clamscan", clamd=clamd.address, run=clamscan)
    assert (verdict.status, verdict.route) == ("clean", "clamd")
    assert clamd.streams == [upload.read_bytes()], "the file's bytes went over INSTREAM"
    assert clamscan.ran == []


def test_an_infected_answer_names_the_signature(clamd, upload):
    clamd.mode = "infected"
    verdict = scan_file(upload, clamscan="clamscan", clamd=clamd.address, run=Clamscan())
    assert (verdict.status, verdict.route, verdict.signature) == ("infected", "clamd", "Eicar-Test-Signature")


@pytest.mark.parametrize("mode", ["error", "garbage", "close"])
def test_a_daemon_that_answers_no_verdict_is_an_error_never_clean(clamd, upload, mode):
    clamd.mode = mode
    clamscan = Clamscan()
    verdict = scan_file(upload, clamscan="clamscan", clamd=clamd.address, run=clamscan)
    assert (verdict.status, verdict.route) == ("error", "clamd")
    assert clamscan.ran == [], "a daemon that was reached and failed is not retried the slow way"


def test_a_daemon_that_does_not_answer_in_time_is_an_error(clamd, upload):
    clamd.mode = "hang"
    started = time.monotonic()
    verdict = scan_file(upload, clamscan="clamscan", clamd=clamd.address, run=Clamscan(), timeout=0.5)
    assert (verdict.status, verdict.route) == ("error", "clamd")
    assert "within" in verdict.detail
    assert time.monotonic() - started < 4.0


def test_an_unreachable_daemon_falls_back_to_clamscan(upload):
    clamscan = Clamscan()
    verdict = scan_file(upload, clamscan="clamscan", clamd=ClamdAddress(port=_free_port()), run=clamscan)
    assert (verdict.status, verdict.route) == ("clean", "clamscan")
    assert verdict.fell_back and len(clamscan.ran) == 1


def test_an_unreachable_daemon_and_no_clamscan_scans_nothing(upload):
    verdict = scan_file(upload, clamscan=None, clamd=ClamdAddress(port=_free_port()), run=Clamscan())
    assert verdict.status == "skipped" and verdict.route is None


def test_a_file_past_the_stream_limit_is_scanned_by_clamscan(clamd, upload):
    clamd.mode = "too_large"
    clamscan = Clamscan(code=1)
    verdict = scan_file(upload, clamscan="clamscan", clamd=clamd.address, run=clamscan)
    assert (verdict.status, verdict.route, verdict.signature) == ("infected", "clamscan", "Eicar-Signature")
    assert "StreamMaxLength" in verdict.fell_back


@pytest.mark.parametrize("run, status", [
    (Clamscan(code=0), "clean"),
    (Clamscan(code=1), "infected"),
    (Clamscan(code=2), "error"),
    (Clamscan(raises=subprocess.TimeoutExpired("clamscan", 1)), "error"),
    (Clamscan(raises=OSError(4551, "blocked")), "error"),
])
def test_clamscan_alone_answers_as_before(upload, run, status):
    verdict = scan_file(upload, clamscan="clamscan", clamd=None, run=run)
    assert (verdict.status, verdict.route) == (status, "clamscan")


def test_the_daemon_route_is_faster_than_the_per_scan_load(clamd, upload):
    """The measurement, stubbed: clamscan loads its database (0.3 s here, 7-35 s
    on a real machine) for every scan; the daemon has it loaded."""
    slow = scan_file(upload, clamscan="clamscan", clamd=None, run=Clamscan(load_s=0.3))
    fast = scan_file(upload, clamscan="clamscan", clamd=clamd.address, run=Clamscan(load_s=0.3))
    assert slow.route == "clamscan" and fast.route == "clamd"
    assert slow.seconds >= 0.3 > fast.seconds


def test_ping_and_version_read_the_daemon(clamd):
    assert clamd_client.ping(clamd.address) is True
    assert clamd_client.version(clamd.address).startswith("ClamAV 1.5.5/28207/")
    assert clamd_client.ping(ClamdAddress(port=_free_port())) is False


# -- where the daemon listens: the one finder ---------------------------------------------


def _layout(tmp_path, text: str | None) -> ClamavLayout:
    conf = tmp_path / "clamd.conf"
    if text is not None:
        conf.write_text(text, encoding="utf-8")
    return ClamavLayout(None, None, tmp_path / "database", True, clamd_config=conf,
                        clamd_sample=tmp_path / "clamd.conf.sample")


@pytest.mark.parametrize("text, expected", [
    ("TCPSocket 3310\nTCPAddr 127.0.0.1\n", "127.0.0.1:3310"),
    ("TCPSocket 3310\nTCPAddr localhost\n", "127.0.0.1:3310"),
    ("TCPSocket 3311\n", "127.0.0.1:3311"),
    ("TCPSocket 3310\nTCPAddr 0.0.0.0\n", "127.0.0.1:3310"),
    ("#TCPSocket 3310\n", None),
    ("Example\nTCPSocket 3310\n", None),
    ("TCPSocket 3310\nTCPAddr 10.1.2.3\n", None),
    (None, None),
])
def test_the_address_is_read_from_clamd_conf(tmp_path, text, expected):
    address, why = host_programs.clamd_address(_layout(tmp_path, text), os_name="windows")
    assert (address.describe() if address else None) == expected
    assert bool(why) is (expected is None)


def test_a_local_socket_is_used_where_the_os_has_them(tmp_path):
    text = "LocalSocket /run/clamav/clamd.ctl\nTCPSocket 3310\n"
    linux, _ = host_programs.clamd_address(_layout(tmp_path, text), os_name="linux")
    windows, _ = host_programs.clamd_address(_layout(tmp_path, text), os_name="windows")
    assert linux.socket == "/run/clamav/clamd.ctl"
    assert windows.describe() == "127.0.0.1:3310"


# -- the probe and the upload's policy ----------------------------------------------------


@pytest.fixture
def daemon_found(monkeypatch, clamd):
    monkeypatch.setattr(malware, "_clamd", lambda: (clamd.address, ""))
    monkeypatch.setattr(host_programs, "find_clamav", lambda program, **kw: None)
    malware._reset_probe_cache()
    malware._reset_said()
    yield clamd
    malware._reset_probe_cache()
    malware._reset_said()


@pytest.fixture
def alerts(monkeypatch):
    raised: list[str] = []
    monkeypatch.setattr("kazma_core.observability.ops_alerts.alert",
                        lambda key, title, detail, **kw: raised.append(key) or True)
    return raised


def _required(tmp_path) -> DocumentConfig:
    return replace(DocumentConfig(storage_root=tmp_path / "ingest"), security_malware_scan="on",
                   security_malware_fail_closed=True)


def test_the_probe_scans_with_an_answering_daemon(daemon_found):
    probe = malware.probe_malware_scanner()
    assert probe["available"] and probe["daemon"] and probe["scanner"] == "clamd"
    assert probe["per_scan_load"] is False and probe["runs"] is True
    assert probe["database"] is True and probe["signatures"]["stale"] is False, "the daemon's own VERSION"


def test_a_daemon_that_does_not_answer_is_not_the_scanner(monkeypatch):
    monkeypatch.setattr(malware, "_clamd", lambda: (ClamdAddress(port=_free_port()), ""))
    monkeypatch.setattr(host_programs, "find_clamav", lambda program, **kw: None)
    malware._reset_probe_cache()
    probe = malware.probe_malware_scanner()
    malware._reset_probe_cache()
    assert probe["available"] is False and probe["daemon"] is False and "no clamd answers" in probe["no_daemon"]


def test_an_upload_is_scanned_by_the_daemon_and_logged_with_its_route(daemon_found, upload, tmp_path, caplog,
                                                                     alerts):
    caplog.set_level(logging.INFO, logger="kazma_core.documents.malware")
    result = malware.scan_if_configured(upload, _required(tmp_path), label="job 1234abcd")
    assert (result.status, result.route) == ("clean", "clamd")
    lines = [r.getMessage() for r in caplog.records if r.name == "kazma_core.documents.malware"]
    assert any("job 1234abcd: clean via clamd" in line for line in lines), lines
    assert not any("SECRET-TEXT-7719" in line for line in lines), "never the file's text"
    assert alerts == []


def test_an_infected_upload_is_refused(daemon_found, upload, tmp_path):
    daemon_found.mode = "infected"
    with pytest.raises(DocumentSecurityError) as err:
        malware.scan_if_configured(upload, _required(tmp_path))
    assert "Eicar-Test-Signature" in str(err.value)


@pytest.mark.parametrize("mode", ["error", "garbage", "close"])
def test_a_daemon_error_holds_a_required_upload(daemon_found, upload, tmp_path, alerts, mode):
    daemon_found.mode = mode
    with pytest.raises(malware.MalwareScannerUnavailable):
        malware.scan_if_configured(upload, _required(tmp_path))
    assert alerts == ["documents.malware_scan_failing"]


def test_the_slow_route_is_said_once_and_the_daemon_clears_it(monkeypatch, upload, tmp_path, alerts):
    monkeypatch.setattr(malware, "_clamd", lambda: (None, "clamd.conf is missing"))
    monkeypatch.setattr(host_programs, "find_clamav",
                        lambda program, **kw: "clamscan" if program == "clamscan" else None)
    monkeypatch.setattr(malware, "_run_short",
                        lambda cmd, timeout: subprocess.CompletedProcess(cmd, 0, "ClamAV 1.5.5/1/"
                                                                         + _ctime(datetime.now()) + "\n", ""))
    monkeypatch.setattr("kazma_core.malware_scan.subprocess.run", Clamscan())
    malware._reset_probe_cache()
    malware._reset_said()
    try:
        for _ in range(2):
            assert malware.scan_if_configured(upload, _required(tmp_path)).route == "clamscan"
        assert alerts == ["documents.malware_scan_slow"]
        assert [row["key"] for row in malware.open_problems()] == ["documents.malware_scan_slow"]
        assert "clamd.conf is missing" in malware.open_problems()[0]["what"]

        stub = StubClamd()
        try:
            monkeypatch.setattr(malware, "_clamd", lambda: (stub.address, ""))
            malware._reset_probe_cache()
            assert malware.scan_if_configured(upload, _required(tmp_path)).route == "clamd"
        finally:
            stub.close()
        assert malware.open_problems() == []
    finally:
        malware._reset_probe_cache()
        malware._reset_said()


def test_control_the_old_route_paid_the_load_on_every_scan(monkeypatch, upload, tmp_path):
    """Negative control: before the daemon route, every scan was clamscan's,
    each paying its database load -- the per-upload cost the live install saw."""
    clamscan = Clamscan(load_s=0.1)
    for _ in range(2):
        verdict = scan_file(upload, clamscan="clamscan", clamd=None, run=clamscan)
        assert verdict.route == "clamscan" and verdict.seconds >= 0.1
    assert len(clamscan.ran) == 2
