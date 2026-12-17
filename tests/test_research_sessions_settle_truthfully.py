"""A research session ends in the state its work is really in.

* A restart that found a finished run restores it complete only with the
  report it names: a lost or changed report leaves the summary, partial,
  pointing to no file.
* A graceful restart that cancels a running session leaves it resumable
  (``interrupted``), never ``cancelled``; the owner's own Stop still cancels.
* A resume refused before its job was claimed (a changed policy) leaves the
  session resumable with the reason, and a resume after the fix succeeds.
* The live stream ends with the session's whole result.
* Every retained session can be listed, a page at a time.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from kazma_core.tools import research_session as rs
from kazma_core.web_acquire import resources
from kazma_core.web_acquire import research_pipeline_job as stages
from tests._research_run import install, page, run

TOPIC = "solar panel efficiency"
TEXT = ("Solar panel efficiency measures how much sunlight a module converts into electricity; "
        "silicon panels reach about 22 percent in the field. ") * 6
SYNTHESIS = "# Research synthesis\n\n## Key findings\n\nSilicon panels reach about 22 percent.\n"


@pytest.fixture
def sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "_db_path", lambda: tmp_path / "research_sessions.db")
    monkeypatch.setattr(rs, "_RUNNING", {})
    monkeypatch.setattr(rs, "_SUBS", {})
    monkeypatch.setattr(resources, "_RESEARCH_SESSIONS", resources._CapacityPool("background research sessions", 2, 0))
    root = (tmp_path / "workspace")
    root.mkdir(exist_ok=True)
    monkeypatch.setattr("kazma_core.workspace.binding.resolve_active_root", lambda: root.resolve())
    return root.resolve()


def _pages():
    return {u: page(u, TEXT) for u in ("https://solar-a.example/a", "https://solar-b.example/b")}


async def _settled(session_id: str, timeout: float = 20.0):
    task = rs._RUNNING.get(session_id)
    if task is not None:
        await asyncio.wait({task}, timeout=timeout)  # a cancelled task ends cancelled
    async with asyncio.timeout(timeout):
        while rs._RUNNING.get(session_id) is not None:
            await asyncio.sleep(0.01)
    return rs.get_session(session_id)


def _interrupted_session(root: Path, job_id: str):
    sess = rs.create_session(TOPIC, depth="deep", max_sources=2,
                             meta=dict(workspace=str(root), export_docx=False))
    rs.update_session(sess.id, status="interrupted", stage="interrupted",
                      meta={**rs.get_session(sess.id).meta, "durable_job_id": job_id})
    return sess


@pytest.mark.asyncio
async def test_a_restored_session_never_points_to_a_missing_report(sessions, monkeypatch, tmp_path):
    install(monkeypatch, tmp_path, _pages(), SYNTHESIS)
    result, out = await run(TOPIC)
    assert result.startswith("# Deep research complete"), result
    job_id = re.search(r"\*\*Durable job:\*\* `([0-9a-f]{32})`", result).group(1)
    # The process ended after the job finished, before the session's last write.
    sess = _interrupted_session(sessions, job_id)
    (out / "report.md").unlink()
    await rs.start_deep_research("", resume_session_id=sess.id)
    final = await _settled(sess.id)
    assert final.status != "done", final.to_dict()
    assert final.report_path == ""
    assert final.status == "partial" and "report" in final.message and "missing or changed" in final.message
    assert "Deep research complete" in final.summary, "the summary is kept"


@pytest.mark.asyncio
async def test_negative_control_a_restored_session_with_its_report_is_done(sessions, monkeypatch, tmp_path):
    install(monkeypatch, tmp_path, _pages(), SYNTHESIS)
    result, out = await run(TOPIC)
    job_id = re.search(r"\*\*Durable job:\*\* `([0-9a-f]{32})`", result).group(1)
    sess = _interrupted_session(sessions, job_id)
    await rs.start_deep_research("", resume_session_id=sess.id)
    final = await _settled(sess.id)
    assert final.status == "done" and final.report_path.endswith("report.md")
    assert (sessions / final.report_path).is_file()


async def _word_run(sessions, monkeypatch, tmp_path):
    made = tmp_path / "my document.docx"
    made.write_bytes(b"PK\x03\x04 fixture docx")

    async def word(title, sections, **kwargs):
        return f"DOCX generated successfully.\n  Saved to: {made}"

    install(monkeypatch, tmp_path, _pages(), SYNTHESIS, docx=word)
    result, out = await run(TOPIC, export_docx=True)
    assert (out / "report.docx").is_file(), result
    job_id = re.search(r"\*\*Durable job:\*\* `([0-9a-f]{32})`", result).group(1)
    return _interrupted_session(sessions, job_id), out


@pytest.mark.asyncio
async def test_a_lost_word_copy_never_hides_the_markdown_report(sessions, monkeypatch, tmp_path):
    # Only the Word copy went: the report it was made from is intact and
    # verified, yet the restored session pointed to no report at all.
    sess, out = await _word_run(sessions, monkeypatch, tmp_path)
    (out / "report.docx").unlink()
    await rs.start_deep_research("", resume_session_id=sess.id)
    final = await _settled(sess.id)
    assert final.status == "partial", final.to_dict()
    assert final.report_path.endswith("report.md") and (sessions / final.report_path).is_file()
    assert "Word copy" in final.message and "missing or changed" in final.message
    assert "Markdown report is intact" in final.message
    assert final.meta.get("missing_outputs") == ["Word copy"]
    assert "report.docx`" not in final.summary, "the summary names no file that is gone"


@pytest.mark.asyncio
async def test_negative_control_a_lost_report_still_points_to_nothing(sessions, monkeypatch, tmp_path):
    sess, out = await _word_run(sessions, monkeypatch, tmp_path)
    (out / "report.md").unlink()
    await rs.start_deep_research("", resume_session_id=sess.id)
    final = await _settled(sess.id)
    assert final.status == "partial" and final.report_path == ""
    assert final.meta.get("missing_outputs") == ["report"]


async def _held_session(monkeypatch):
    started = asyncio.Event()

    async def held(topic, **kwargs):
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr("kazma_core.tools.research_pipeline.run_research_pipeline", held)
    sess = await rs.start_deep_research(TOPIC, depth="brief", max_sources=2)
    await asyncio.wait_for(started.wait(), 10)
    return sess


@pytest.mark.asyncio
async def test_a_graceful_restart_leaves_running_research_resumable(sessions, monkeypatch):
    from kazma_core.background import drain_background
    from kazma_core.shutdown import reset_shutdown, signal_shutdown

    sess = await _held_session(monkeypatch)
    try:
        signal_shutdown()
        await drain_background(timeout=0.05)
        final = await _settled(sess.id)
    finally:
        reset_shutdown()
    assert final.status == "interrupted", final.to_dict()
    assert "Resume it from the Research page" in final.message


@pytest.mark.asyncio
async def test_negative_control_the_owner_s_stop_still_cancels(sessions, monkeypatch):
    sess = await _held_session(monkeypatch)
    rs.cancel_session(sess.id)
    final = await _settled(sess.id)
    assert final.status == "cancelled"


@pytest.mark.asyncio
async def test_a_resume_refused_before_work_stays_resumable(sessions, monkeypatch, tmp_path):
    from kazma_core.tools import read_url

    # Two pages are in flight when the process ends (their outcome is unknown,
    # never repeated); the other two are read on the resume.
    pages = {u: page(u, TEXT) for u in (f"https://solar-{n}.example/p" for n in "abcd")}
    install(monkeypatch, tmp_path, pages, SYNTHESIS)
    fetching = asyncio.Event()

    async def hang(url, **kwargs):
        fetching.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(read_url, "fetch_result", hang)
    from kazma_core.tools import research_pipeline

    # The options a session's run uses, so its resume names the same scope.
    crashed = asyncio.create_task(research_pipeline.run_research_pipeline(TOPIC, depth="deep", max_sources=2))
    await asyncio.wait_for(fetching.wait(), 10)
    crashed.cancel()
    with pytest.raises(asyncio.CancelledError):
        await crashed
    from kazma_core.web_acquire import crawl_jobs

    job = next(r for r in crawl_jobs.inspect_jobs() if r.get("status") == "interrupted")
    sess = _interrupted_session(sessions, job["job_id"])

    monkeypatch.setattr(stages, "_scope_signature", lambda: "a-changed-scope")
    await rs.start_deep_research("", resume_session_id=sess.id)
    refused = await _settled(sess.id)
    assert refused.status == "interrupted", refused.to_dict()
    assert "refused before any work started" in refused.message and "changed" in refused.message
    assert crawl_jobs.inspect_jobs(job["job_id"])["status"] == "interrupted"

    # The cause fixed, the same session resumes.
    monkeypatch.setattr(stages, "_scope_signature", lambda: "fixed-fixture-scope")
    monkeypatch.setattr(read_url, "fetch_result", lambda url, **kwargs: _fetched(pages[url]))
    await rs.start_deep_research("", resume_session_id=sess.id)
    resumed = await _settled(sess.id)
    assert resumed.status in ("done", "partial"), resumed.message


async def _fetched(result):
    return result


@pytest.mark.asyncio
async def test_a_restart_before_the_job_existed_offers_a_resume_that_works(sessions, monkeypatch, tmp_path):
    # Held before its durable job was made, the run was stopped by a restart:
    # the session said "Resume it", and the resume refused ("no durable job").
    from kazma_core.shutdown import reset_shutdown, signal_shutdown

    install(monkeypatch, tmp_path, _pages(), SYNTHESIS)
    entered, release = threading.Event(), threading.Event()

    def held_scope():
        entered.set()
        release.wait(10)
        return "fixed-fixture-scope"

    monkeypatch.setattr(stages, "_scope_signature", held_scope)
    sess = await rs.start_deep_research(TOPIC, depth="deep", max_sources=2)
    assert await asyncio.to_thread(entered.wait, 10)
    try:
        signal_shutdown()
        rs._RUNNING[sess.id].cancel()
        await asyncio.sleep(0.02)
        release.set()
        stopped = await _settled(sess.id)
    finally:
        reset_shutdown()
    assert stopped.status == "interrupted" and not stopped.meta.get("durable_job_id"), stopped.to_dict()
    assert "before this research began" in stopped.message and "Resume it" in stopped.message
    monkeypatch.setattr(stages, "_scope_signature", lambda: "fixed-fixture-scope")
    # A resume refused before any work (the stack not ready) changes nothing:
    # the session still did nothing, and stays resumable with the reason.
    with monkeypatch.context() as patched:
        patched.setattr("kazma_core.tools.research_readiness.research_readiness",
                        lambda **kw: {"ready": False, "checks": []})
        await rs.start_deep_research("", resume_session_id=sess.id)
        refused = await _settled(sess.id)
    assert refused.status == "interrupted", refused.to_dict()
    assert "refused before any work started" in refused.message and not refused.meta.get("durable_job_id")
    await rs.start_deep_research("", resume_session_id=sess.id)
    resumed = await _settled(sess.id)
    assert resumed.status in ("done", "partial") and resumed.report_path, resumed.to_dict()
    assert resumed.meta.get("durable_job_id")


@pytest.mark.asyncio
async def test_negative_control_an_older_session_with_no_job_is_still_refused(sessions):
    # A session from before durable jobs may have done work: nothing proves
    # it unstarted, so it is never started again on its own.
    sess = rs.create_session(TOPIC, meta=dict(workspace=str(sessions)))
    rs.update_session(sess.id, status="interrupted", stage="interrupted")
    with pytest.raises(rs.AcquisitionError, match="no durable job"):
        await rs.start_deep_research("", resume_session_id=sess.id)


async def _stopped_while_reading(sessions, monkeypatch, tmp_path):
    """A run interrupted by a restart while it read its pages: ``(session,
    job id, the pages)``."""
    from kazma_core.shutdown import reset_shutdown, signal_shutdown
    from kazma_core.tools import read_url

    pages = {u: page(u, TEXT) for u in (f"https://solar-{n}.example/p" for n in range(6))}
    install(monkeypatch, tmp_path, pages, SYNTHESIS)
    busy = asyncio.Event()

    async def blocked(url, **kwargs):
        busy.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(read_url, "fetch_result", blocked)
    sess = await rs.start_deep_research(TOPIC, depth="deep", max_sources=2)
    await asyncio.wait_for(busy.wait(), 12)
    job_id = rs.get_session(sess.id).meta["durable_job_id"]
    try:
        signal_shutdown()
        rs._RUNNING[sess.id].cancel()
        stopped = await _settled(sess.id)
    finally:
        reset_shutdown()
    assert stopped.status == "interrupted", stopped.to_dict()
    monkeypatch.setattr(read_url, "fetch_result", lambda url, **kwargs: _fetched(pages[url]))
    return sess, job_id


@pytest.mark.asyncio
async def test_negative_control_a_restart_after_the_job_began_resumes_that_job(sessions, monkeypatch, tmp_path):
    from kazma_core.web_acquire import crawl_jobs

    sess, job_id = await _stopped_while_reading(sessions, monkeypatch, tmp_path)
    assert "outcome is unknown is never repeated" in rs.get_session(sess.id).message
    assert crawl_jobs.inspect_jobs(job_id)["status"] == "interrupted"
    await rs.start_deep_research("", resume_session_id=sess.id)
    resumed = await _settled(sess.id)
    assert resumed.status in ("done", "partial") and resumed.report_path
    assert resumed.meta["durable_job_id"] == job_id


def _refuse_storage(kind):
    from kazma_core.web_acquire import artifact_storage
    from kazma_core.web_acquire.result import AcquisitionError, FetchErrorCode

    real = artifact_storage.reserve

    async def refused(*args, **kwargs):
        raise AcquisitionError(FetchErrorCode.LIMIT, "Temporary storage refusal")

    async def full(*args, **kwargs):
        with pytest.MonkeyPatch.context() as shrunk:
            shrunk.setattr(artifact_storage, "_LIMIT", artifact_storage._RESERVATION - 1)  # shrank meanwhile
            return await real(*args, **kwargs)

    return refused if kind == "refused" else full


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["refused", "allowance"])
async def test_a_refused_reservation_on_resume_keeps_the_session_resumable(sessions, monkeypatch, tmp_path, kind):
    # Claimed, then refused its storage before any stage ran: the job went
    # back to interrupted, and the session was closed as an error that no
    # resume accepts.
    from kazma_core.web_acquire import artifact_storage, crawl_jobs

    sess, job_id = await _stopped_while_reading(sessions, monkeypatch, tmp_path)
    with monkeypatch.context() as patched:
        patched.setattr(artifact_storage, "reserve", _refuse_storage(kind))
        await rs.start_deep_research("", resume_session_id=sess.id)
        refused = await _settled(sess.id)
    assert refused.status == "interrupted", refused.to_dict()
    assert "refused before any work started" in refused.message
    assert crawl_jobs.inspect_jobs(job_id)["status"] == "interrupted"
    await rs.start_deep_research("", resume_session_id=sess.id)
    resumed = await _settled(sess.id)
    assert resumed.status in ("done", "partial") and resumed.report_path, resumed.to_dict()


@pytest.mark.asyncio
async def test_a_new_run_refused_its_reservation_can_be_resumed(sessions, monkeypatch, tmp_path):
    from kazma_core.web_acquire import artifact_storage, crawl_jobs

    install(monkeypatch, tmp_path, _pages(), SYNTHESIS)
    with monkeypatch.context() as patched:
        patched.setattr(artifact_storage, "reserve", _refuse_storage("refused"))
        sess = await rs.start_deep_research(TOPIC, depth="deep", max_sources=2)
        refused = await _settled(sess.id)
    assert refused.status == "interrupted", refused.to_dict()
    assert crawl_jobs.inspect_jobs(refused.meta["durable_job_id"])["status"] == "interrupted"
    await rs.start_deep_research("", resume_session_id=sess.id)
    assert (await _settled(sess.id)).status in ("done", "partial")


@pytest.mark.asyncio
async def test_negative_control_a_run_that_failed_for_good_ends_as_an_error(sessions, monkeypatch, tmp_path):
    # Too few sources: the job failed, so the session ends, never resumable.
    install(monkeypatch, tmp_path, {"https://solar-a.example/a": page("https://solar-a.example/a", TEXT)},
            SYNTHESIS)
    sess = await rs.start_deep_research(TOPIC, depth="deep", max_sources=2)
    final = await _settled(sess.id)
    assert final.status == "error" and "only 1 sources acquired" in final.error


def _frames(body: str) -> list[dict]:
    out = []
    for block in body.split("\n\n"):
        data = [line[5:].strip() for line in block.splitlines() if line.startswith("data:")]
        if data:
            out.append(json.loads("\n".join(data)))
    return out


@pytest.mark.asyncio
async def test_the_live_stream_ends_with_the_whole_result(sessions, monkeypatch):
    from kazma_ui.research_panel.routes import create_research_router

    release = asyncio.Event()

    async def pipeline(topic, **kwargs):
        await release.wait()
        return ("# Deep research complete\n\n**Topic:** x\n**Sources acquired:** 2\n"
                "**Report:** `research/reports/x/report.md`\n**Rubric:** 80/100 (pass)\n\n"
                "## Executive extract\n\nTHE-WHOLE-RESULT\n")

    monkeypatch.setattr("kazma_core.tools.research_pipeline.run_research_pipeline", pipeline)
    sess = await rs.start_deep_research(TOPIC, depth="brief", max_sources=2)
    app = FastAPI()
    app.include_router(create_research_router())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://fixture") as client:
        stream = asyncio.create_task(client.get(f"/api/research/sessions/{sess.id}/stream"))
        async with asyncio.timeout(10):
            while not rs._SUBS.get(sess.id):
                await asyncio.sleep(0.01)
        release.set()
        response = await asyncio.wait_for(stream, 20)
    frames = _frames(response.text)
    last = frames[-1]
    assert last["type"] == "done" and last["status"] == "done"
    assert last.get("session") and "THE-WHOLE-RESULT" in last["session"]["summary"], last


def test_every_retained_session_can_be_listed(sessions):
    made = [rs.create_session(f"topic {n}") for n in range(205)]
    seen, cursor, pages = [], "", 0
    while True:
        page_rows, cursor, total = rs.page_sessions(limit=200, kind="research", cursor=cursor)
        seen.extend(s.id for s in page_rows)
        pages += 1
        assert total == 205
        if not cursor:
            break
    assert pages == 2 and sorted(seen) == sorted(s.id for s in made) and len(seen) == len(set(seen))


def test_negative_control_one_page_holds_only_the_newest(sessions):
    for n in range(205):
        rs.create_session(f"topic {n}")
    assert len(rs.list_sessions(limit=500, kind="research")) == 200


@pytest.mark.asyncio
async def test_the_list_route_pages_with_a_cursor_and_a_total(sessions):
    from kazma_ui.research_panel.routes import create_research_router

    for n in range(5):
        rs.create_session(f"topic {n}")
    app = FastAPI()
    app.include_router(create_research_router())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://fixture") as client:
        first = (await client.get("/api/research/sessions?limit=3&kind=research")).json()
        assert first["count"] == 3 and first["total"] == 5 and first["next_cursor"]
        second = (await client.get("/api/research/sessions", params={
            "limit": 3, "kind": "research", "cursor": first["next_cursor"]})).json()
        assert second["count"] == 2 and second["next_cursor"] == ""
        assert not {s["id"] for s in first["sessions"]} & {s["id"] for s in second["sessions"]}
        bad = await client.get("/api/research/sessions?cursor=not-a-cursor")
        assert bad.status_code == 400
