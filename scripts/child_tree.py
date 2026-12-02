"""A child process and every process it starts, killed together.

``scripts/memory_real_use.py`` runs a private Kazma in a child process; its
spend cap kills that child's whole tree past the stop. The review of
c3f3e24ec (2 Dec) found the kill listing the tree once, killing nothing when
the listing failed, never waiting, and on Windows missing the children of a
parent that was already gone (the venv's ``python`` is a launcher that
starts the interpreter as its own child).

On Windows the child starts suspended, is put in a Job Object that kills
every process in it when it is closed (``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE``)
and is then resumed: nothing it starts can run outside the job, whatever
becomes of its parent. The job is the truth: its members are listed from it
(``QueryInformationJobObject``) and killed by it (``TerminateJobObject``),
never by a pid looked up again. On POSIX the child leads its own session:
its process group, recorded at the start, is killed only while a member
seen in it (each held as the ``psutil.Process`` it was, which refuses a
reused pid) is still in it, and each member is killed by its own object.

The review of 6287371b4 (2 Dec) found the tree looked up by pid at every
reading: once the root had exited and Windows gave its pid to another
process, that process's children were taken into the tree and killed. No
pid is looked up again: the root is the object taken at the start.

The kill goes on (suspend, kill, list again, wait) until none is left or
its deadline passes; what survives is returned, and the caller stops the
run. A job that cannot be listed is no proof of an empty one: its pid is
returned as :data:`UNKNOWN` (the review of c8d3dfc4f). A kill and the
tree's close never run together (one lock).
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

#: ``CREATE_SUSPENDED``: the child's first thread waits until it is in its job.
SUSPENDED = 0x00000004 if os.name == "nt" else 0
#: The most job members one listing reads.
_MAX_MEMBERS = 4096
#: A survivor that could not be listed: the job's members are unknown.
UNKNOWN = -1


class _Job:
    """A Windows Job Object that kills every process in it when it is
    closed or terminated."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class Io(ctypes.Structure):
            _fields_ = [(name, ctypes.c_uint64) for name in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", Io),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        class Members(ctypes.Structure):
            _fields_ = [("NumberOfAssignedProcesses", wintypes.DWORD), ("NumberOfProcessIdsInList", wintypes.DWORD),
                        ("ProcessIdList", ctypes.c_size_t * _MAX_MEMBERS)]

        self._members_type = Members
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                       wintypes.DWORD, wintypes.LPVOID]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32 = kernel32
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        self.handle = handle
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "SetInformationJobObject failed")

    def assign(self, process_handle: int) -> None:
        import ctypes

        if not self._kernel32.AssignProcessToJobObject(self.handle, process_handle):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")

    def members(self) -> list[int]:
        """The pids of the processes in the job now (JobObjectBasicProcessIdList)."""
        import ctypes

        if not self.handle:
            return []
        listing = self._members_type()
        if not self._kernel32.QueryInformationJobObject(self.handle, 3, ctypes.byref(listing),
                                                        ctypes.sizeof(listing), None):
            raise OSError(ctypes.get_last_error(), "QueryInformationJobObject failed")
        return [int(listing.ProcessIdList[i]) for i in range(listing.NumberOfProcessIdsInList)]

    def terminate(self) -> None:
        if self.handle:
            self._kernel32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self._kernel32.CloseHandle(self.handle)
            self.handle = None


def _resume(process_handle: int) -> None:
    """Resume a process started with :data:`SUSPENDED` (every thread)."""
    import ctypes
    from ctypes import wintypes

    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    status = ntdll.NtResumeProcess(process_handle)
    if status != 0:
        raise OSError(status, "NtResumeProcess failed")


class ChildTree:
    """*proc* and every process it starts (module doc). *suspended*: *proc*
    was started with :data:`SUSPENDED`, and is resumed once it is in its
    job. A child that cannot be put in a job is killed, and the error
    raised: an uncapped tree never runs."""

    def __init__(self, proc: subprocess.Popen, *, suspended: bool = False) -> None:
        import psutil

        self.proc = proc
        self.pid = proc.pid
        self.known: dict[int, Any] = {}
        self.job: _Job | None = None
        self.pgid: int | None = None
        self._lock = threading.RLock()
        # The root as it is now: psutil refuses this object once its pid is
        # another process's (it holds the creation time).
        try:
            self.root: Any = psutil.Process(proc.pid)
        except psutil.Error:
            self.root = None
        if os.name == "nt":
            try:
                self.job = _Job()
                self.job.assign(int(proc._handle))  # type: ignore[attr-defined]  # noqa: SLF001 - Popen's own handle
                if suspended:
                    _resume(int(proc._handle))  # type: ignore[attr-defined]  # noqa: SLF001
            except OSError:
                proc.kill()
                if self.job is not None:
                    self.job.close()
                raise
        else:
            try:
                self.pgid = os.getpgid(proc.pid)
            except OSError:
                self.pgid = None
        self.snapshot()

    def snapshot(self) -> None:
        """Remember every process now in the tree (a parent that dies leaves
        its children; they are still killed). On Windows the job lists them;
        elsewhere they are found from objects already held, never from a
        pid looked up again."""
        import psutil

        if self.job is not None:
            for pid in self._job_members() or []:
                if pid not in self.known:
                    try:
                        self.known[pid] = psutil.Process(pid)
                    except psutil.Error:
                        pass
            return
        held = [p for p in [self.root, *self.known.values()] if p is not None]
        found = []
        for proc in held:
            try:
                if proc.is_running():
                    found.append(proc)
                    found.extend(proc.children(recursive=True))
            except psutil.Error:
                pass
        for proc in found:
            self.known.setdefault(proc.pid, proc)

    def _job_members(self) -> list[int] | None:
        """The job's members; None when they could not be listed."""
        try:
            return self.job.members() if self.job is not None else []
        except OSError:
            logger.warning("child tree: the job's members could not be listed")
            return None

    def alive(self) -> list[Any]:
        """The processes of the tree still running: on Windows the job's
        members, elsewhere the processes held that still run."""
        import psutil

        if self.job is not None:
            self.snapshot()
            members = set(self._job_members() or [])
            return [p for pid, p in self.known.items() if pid in members]
        out = []
        for proc in list(self.known.values()):
            try:
                if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                    out.append(proc)
            except psutil.Error:
                pass
        return out

    def _group_alive(self) -> bool:
        """Whether the recorded process group still holds a member of ours
        (only then is it ours to signal)."""
        if self.pgid is None:
            return False
        for proc in self.alive():
            try:
                if os.getpgid(proc.pid) == self.pgid:
                    return True
            except OSError:
                pass
        return False

    def kill(self, timeout_s: float = 15.0) -> list[int]:
        """Kill the whole tree and wait for it; the pids that survived
        *timeout_s* (none, when it worked; :data:`UNKNOWN` when the tree
        could not be listed)."""
        with self._lock:
            if self.job is not None:
                return self._kill_job(timeout_s)
            return self._kill_group(timeout_s)

    def _kill_group(self, timeout_s: float) -> list[int]:
        """POSIX: the recorded group, then each process held."""
        import psutil

        deadline = time.monotonic() + timeout_s
        while True:
            self.snapshot()
            if self._group_alive():
                try:
                    os.killpg(self.pgid, signal.SIGKILL)  # type: ignore[arg-type]
                except OSError:
                    pass
            procs = self.alive()
            if not procs:
                return []
            for proc in procs:
                for act in (proc.suspend, proc.kill):
                    try:
                        act()
                    except psutil.Error:
                        pass
            _gone, _left = psutil.wait_procs(procs, timeout=min(2.0, max(0.1, deadline - time.monotonic())))
            if time.monotonic() >= deadline:
                survivors = sorted(p.pid for p in self.alive())
                if survivors:
                    logger.warning("child tree: %d process(es) still running when the kill ended: %s",
                                   len(survivors), survivors)
                return survivors

    def _kill_job(self, timeout_s: float) -> list[int]:
        """Windows: the job kills its members, and is listed until empty. A
        process leaves the job's list as it is terminated and ends a moment
        later: once the list is empty, each process held is waited for (by
        the object it was), never killed again (its pid could be another
        process's by then; the review of c8d3dfc4f)."""
        import psutil

        deadline = time.monotonic() + timeout_s
        while True:
            self.snapshot()
            self.job.terminate()  # type: ignore[union-attr]
            members = self._job_members()
            if members == []:
                held = []
                for proc in self.known.values():
                    try:
                        if proc.is_running():
                            held.append(proc)
                    except psutil.Error:
                        pass
                _gone, left = psutil.wait_procs(held, timeout=max(0.1, deadline - time.monotonic()))
                survivors = sorted(p.pid for p in left)
                if survivors:
                    logger.warning("child tree: %d process(es) still running when the kill ended (the job "
                                   "emptied; never killed again): %s",
                                   len(survivors), survivors)
                return survivors
            if time.monotonic() >= deadline:
                survivors = sorted(members) if members is not None else [UNKNOWN]
                logger.warning("child tree: %d process(es) still running when the kill ended: %s",
                               len(survivors), survivors)
                return survivors
            time.sleep(0.1)

    def close(self) -> None:
        """End the tree: on Windows the job is closed (anything of it still
        running is killed with it); on POSIX what is left of it is killed.
        Never while a kill runs."""
        with self._lock:
            if self.job is not None:
                self.job.close()
                self.job = None
                return
            self._kill_group(timeout_s=5.0)
