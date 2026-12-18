"""A holder whose recorded start cannot be read is unknown, never dead.

The sixth outside re-check (B1): a library delete's closure to new documents
records its holder -- install, host, pid and start
(``documents.admission.current_owner``) -- and so does a document intake's
reservation. Whether that holder is gone is one answer,
``admission.owner_state``, which compares the start through
``process_start.start_verdict``. A recorded start that was not a number (or
a stamp that was not one Kazma writes) read as "another process has this pid
now": the holder, still running, was "dead". Its closure was cleared while
its delete ran, and a document published then was indexed into the library
being deleted; an intake was rolled back under the upload writing it.

Only positive evidence says "dead" now: the process ended, or its pid is
another process's whose start can be read and differs. A start or stamp
that cannot be read settles nothing ("unknown": a closure stays, an intake's
lease decides). And a closure or an intake that code in this process holds
is never cleared, whatever its record reads (``admission.provably_over``).
Each rule has its control: positive evidence still proves a holder gone, and
a record this process no longer holds is still cleared.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid

import psutil
import pytest
from kazma_core import process_start
from kazma_core.documents import admission
from kazma_core.documents.config import DocumentConfig
from kazma_core.documents.ingestion import DocumentIngestionService
from kazma_core.documents.models import new_job_id
from kazma_core.stores.knowledge import KnowledgeStore

from tests._as_request import own
from tests.test_knowledge_delete_closes_to_documents import (  # noqa: F401 - fixtures
    _publish,
    _recorded,
    library,
    same_install,
)
from tests.test_process_start import fake_proc, linux_rule, other_process  # noqa: F401 - fixtures

#: Recorded starts that are not a number of seconds.
UNREADABLE = ["unreadable", "", None, "nan", "inf", True, [], {}]
#: Stamps no Kazma writes (``linux:<boot id>:<ticks>``, ``run:<id>``).
MALFORMED_STAMPS = ["linux:", "linux:boot-a", "linux:boot-a:", "linux:boot-a:x9", "linux::5150",
                    "linux:boot-a:5150:7", "run:", "garbage", 5150]


def _ended_pid() -> int:
    """A pid whose process ran and ended (nothing has it now)."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=60)
    assert not psutil.pid_exists(child.pid), "the pid was given to another process at once"
    return child.pid


@pytest.fixture
def holder(tmp_path, monkeypatch):
    """``holder(pid, started, **extra)``: an owner record of this install and
    host, as ``current_owner`` writes one."""
    monkeypatch.setenv("KAZMA_DATA_DIR", str(tmp_path))
    admission._process_identity.cache_clear()
    install, host, _pid, _started = admission._process_identity()
    assert install, "an install id in the test's own data folder"

    def record(pid: int, started, **extra) -> str:
        return json.dumps({"install": install, "host": host, "pid": pid, "started": started, **extra},
                          sort_keys=True)

    yield record
    admission._process_identity.cache_clear()


# ── the verdict: a start that cannot be read settles nothing ──────────────


@pytest.mark.parametrize("started", UNREADABLE)
def test_an_unreadable_start_of_this_process_settles_nothing(started):
    me = psutil.Process(os.getpid())
    assert process_start.start_verdict(me, started) is None
    assert process_start.start_verdict(me, process_start.own_start()) is True  # control: its own
    assert process_start.start_verdict(me, process_start.own_start() - 60) is False  # control: another's


@pytest.mark.parametrize("started", UNREADABLE)
def test_an_unreadable_start_of_another_running_process_settles_nothing(other_process, monkeypatch, started):
    process, real = other_process
    assert process_start.start_verdict(process, started) is None
    assert process_start.start_verdict(process, real) is True  # control: its own start
    monkeypatch.setattr(process_start, "_START_KEPT_BY_KERNEL", True)
    assert process_start.start_verdict(process, started) is None
    assert process_start.start_verdict(process, real - 60) is False, "control: a start read and differing"


@pytest.mark.parametrize("stamp", MALFORMED_STAMPS)
def test_a_stamp_kazma_never_writes_is_no_stamp(fake_proc, other_process, stamp):
    """A malformed stamp proves nothing either way: the start decides, and
    one that cannot be read settles nothing. Well-formed stamps still settle
    it exactly (the controls)."""
    process, started = other_process
    fake_proc[process.pid] = 5_150
    me = psutil.Process(os.getpid())
    assert process_start.start_verdict(process, started, stamp) is True
    assert process_start.start_verdict(process, "unreadable", stamp) is None
    assert process_start.start_verdict(me, process_start.own_start(), stamp) is True
    assert process_start.start_verdict(me, "unreadable", stamp) is None
    assert process_start.start_verdict(process, started, "linux:boot-a:5150") is True
    assert process_start.start_verdict(process, started, "linux:boot-a:5149") is False
    assert process_start.start_verdict(me, process_start.own_start(), "linux:boot-a:4199") is False


# ── the one answer: owner_state ──────────────────────────────────────────


@pytest.mark.parametrize("started", ["unreadable", None, "nan"])
def test_this_process_with_an_unreadable_start_is_unknown(holder, started):
    assert admission.owner_state(holder(os.getpid(), started)) == "unknown"
    assert admission.owner_state(admission.current_owner()) == "self"  # control


def test_another_running_process_with_an_unreadable_start_is_unknown(holder, other_process):
    process, real = other_process
    assert admission.owner_state(holder(process.pid, "unreadable")) == "unknown"
    assert admission.owner_state(holder(process.pid, f"{real:.3f}")) == "alive"  # control


def test_positive_evidence_still_proves_a_holder_dead(holder, other_process, monkeypatch):
    """The process ended; or its pid is a process whose start can be read and
    differs -- this one, or another where the kernel keeps the start."""
    assert admission.owner_state(holder(_ended_pid(), "unreadable")) == "dead"
    assert admission.owner_state(holder(os.getpid(), f"{process_start.own_start() - 60:.3f}")) == "dead"
    monkeypatch.setattr(process_start, "_START_KEPT_BY_KERNEL", True)
    process, real = other_process
    assert admission.owner_state(holder(process.pid, f"{real - 60:.3f}")) == "dead"


# ── a library delete's closure to new documents ─────────────────────────


def _closure_row(store, holder: str) -> None:
    store._get_conn().execute(
        "INSERT INTO knowledge_library_closures (token, library_id, generation, holder, since) "
        "VALUES (?, 'docs', ?, ?, '2026-12-18T00:00:00+00:00')",
        (uuid.uuid4().hex, store.library_generation("docs"), holder))


def test_a_closure_whose_record_reads_an_unreadable_start_stays_while_its_delete_runs(
        library, same_install, monkeypatch):
    """The re-check's probe: the running holder's start recorded as text.
    Neither an open nor a publication clears it; its own end does."""
    recorded = json.loads(admission.current_owner())
    recorded.pop("stamp", None)
    recorded["started"] = "unreadable"
    monkeypatch.setattr(admission, "current_owner", lambda: json.dumps(recorded, sort_keys=True))
    with library.store.closed_to_documents("docs", library.store.library_generation("docs")):
        assert admission.owner_state(json.dumps(recorded)) == "unknown"
        assert library.store.clear_closures_left_behind() == 0
        KnowledgeStore(str(library.store.path)).close()  # another part of Kazma opens the store
        assert len(library.store.library_closures("docs")) == 1
        assert _publish(library, library.second) == "library_not_found"
        assert _recorded(library, library.second) == ()
    assert library.store.library_closures() == []
    assert _publish(library, library.second) == "indexed"


@pytest.mark.parametrize("process", ["running", "control_ended"])
def test_a_closure_another_running_process_holds_stays_when_its_start_cannot_be_read(
        library, same_install, other_process, process):
    pid = other_process[0].pid if process == "running" else _ended_pid()
    recorded = {**json.loads(admission.current_owner()), "pid": pid, "started": "unreadable"}
    recorded.pop("stamp", None)
    _closure_row(library.store, json.dumps(recorded, sort_keys=True))
    if process == "running":
        assert library.store.clear_closures_left_behind() == 0
        assert _publish(library, library.second) == "library_not_found"
        assert len(library.store.library_closures("docs")) == 1
    else:
        assert library.store.clear_closures_left_behind() == 1
        assert _publish(library, library.second) == "indexed"


@pytest.mark.parametrize("held", ["held_here", "control_no_longer_held"])
def test_a_closure_this_process_holds_is_never_cleared_whatever_its_record_reads(
        library, same_install, monkeypatch, held):
    """Even a record that reads as a dead process: the delete holding it here
    is running. The control: the same record, held by no delete here, goes."""
    monkeypatch.setattr(admission, "owner_state", lambda owner: "dead")
    if held == "held_here":
        with library.store.closed_to_documents("docs", library.store.library_generation("docs")):
            assert library.store.clear_closures_left_behind() == 0
            assert _publish(library, library.second) == "library_not_found"
        assert library.store.library_closures() == []
    else:
        _closure_row(library.store, admission.current_owner())
        assert library.store.clear_closures_left_behind() == 1
        assert _publish(library, library.second) == "indexed"


# ── a document intake's reservation: the same answer ─────────────────────


@pytest.fixture
def intake(tmp_path, holder):
    """A reserved intake; the upload reserving it holds its token here."""
    svc = DocumentIngestionService(config=DocumentConfig(
        storage_root=tmp_path / "documents", security_malware_scan="off", security_local_salvage=False,
        ocr_enabled=False,
    ))
    token = svc.admissions.reserve(tenant_id="t", request_key=uuid.uuid4().hex, request_digest="d",
                                   job_id=str(new_job_id()), byte_size=16, config=svc.config)
    assert admission.is_live(token)
    try:
        yield svc, token
    finally:
        admission._drop(token)
        svc.close()


def _set_owner(svc, token: str, owner: str) -> None:
    with svc.admissions._transaction() as cur:
        svc.admissions._execute(cur, "UPDATE document_intake_reservations SET owner = ? WHERE token = ?",
                                (owner, token))


def _held(svc, token: str) -> bool:
    return bool(int(own(svc.admissions).get(token)["active"]))


def test_an_intake_this_process_writes_is_not_rolled_back_when_its_start_cannot_be_read(intake, holder):
    svc, token = intake
    _set_owner(svc, token, holder(os.getpid(), "unreadable"))
    assert svc._recover_stranded_intakes() == 0
    assert _held(svc, token) and admission.is_live(token)


@pytest.mark.parametrize("process", ["running", "control_ended"])
def test_an_intake_another_running_process_holds_keeps_its_lease_when_its_start_cannot_be_read(
        intake, holder, other_process, process):
    svc, token = intake
    admission._drop(token)  # another process's intake: no code here works on it
    pid = other_process[0].pid if process == "running" else _ended_pid()
    _set_owner(svc, token, holder(pid, "unreadable"))
    if process == "running":
        assert svc._recover_stranded_intakes() == 0  # its lease is current: the lease decides
        assert _held(svc, token)
    else:
        assert svc._recover_stranded_intakes() == 1
        assert not _held(svc, token)


@pytest.mark.parametrize("held", ["held_here", "control_no_longer_held"])
def test_an_intake_this_process_holds_is_never_rolled_back_whatever_its_record_reads(
        intake, monkeypatch, held):
    from kazma_core.documents import ingestion

    svc, token = intake
    monkeypatch.setattr(admission, "owner_state", lambda owner: "dead")
    monkeypatch.setattr(ingestion, "owner_state", lambda owner: "dead", raising=False)  # its own name
    if held == "control_no_longer_held":
        admission._drop(token)
    rolled_back = svc._recover_stranded_intakes()
    assert (rolled_back, _held(svc, token)) == ((0, True) if held == "held_here" else (1, False))
