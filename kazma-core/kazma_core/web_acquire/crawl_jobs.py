"""Bounded durable KB frontiers and outcomes; persistence precedes acquisition.

Uses the install's ConfigStore backend and its conditional batch, including
first-writer contention. No raw database or second settings singleton.

Layout (Knowledge audit KB-E04, 2026-10-14). Each job is its own settings
row, ``acquisition.crawl.<digest of the job id>``, with its own revision
(``acquisition.crawl.<digest>.rev``): a page's state change reads and writes
ITS job only. Until then every job lived in one value, ``acquisition.crawls``,
and each ``begin_page``, ``receipt``, ``end_page`` and ``progress`` read and
rewrote all of them (8.3 MB per page update at a full registry), and terminal
jobs were evicted only by count -- three finished 1000-page crawls held the
8 MiB budget and every later crawl and research job was refused. Admission
(starting, resuming, evicting, recovering, purging) still takes one
registry-wide revision (``acquisition.crawls_revision``), so the four-active
limit and the byte budget are decided in one transaction. A registry in the
old single value is moved into this layout at the first read.

Bounds: a job holds at most :data:`_MAX_JOB_BYTES` (checked on every write
and estimated when its frontier is persisted, so a crawl too large is refused
before anything is fetched); this install's jobs together at most
:data:`_MAX_BYTES`, and a new job is admitted only with room for a full one --
terminal jobs are evicted, oldest first, by bytes as well as by count, never
an active one, and never one stopped with work left within its resume window
(:data:`RESUME_KEPT_S`): a stopped crawl's frontier is its only resume point.
A journal holding nothing else to evict refuses new work instead.
``purge_terminal`` is the operator's purge.

Ownership (KB-E07): an owner records its install, host, process id and
process start time, and a lease renewed by each of its writes. A job owned
on this install and host is taken over only when its process is gone; one
owned by another install or host only when its lease lapsed -- and the
takeover fences it: the claim changes and the job's revision jumps, so the
old owner's next write is refused. Every read is scoped to this install: the
Knowledge Library it describes is this install's own SQLite and Chroma, even
when the settings store is a Postgres database several installs share.
"""
from __future__ import annotations

import base64
import zlib
import copy
import asyncio
import hashlib
import json
import os
import random
import socket
import time
import uuid
import threading
from contextvars import ContextVar
from dataclasses import asdict

import psutil

from kazma_core import config_store, process_start
from kazma_core.config_store import ConfigRevisionConflict
from kazma_core.config_availability import _storage_failures
from kazma_core.diagnostic_scope import writes_suppressed
from kazma_core.web_acquire.durable_state import refuse_vaulted
from kazma_core.web_acquire.result import AcquisitionError, FetchErrorCode
from kazma_core.playwright_loop import finish_owned

#: The registry before 2026-10-14: one value holding every job (moved in).
_KEY = 'acquisition.crawls'
_REVISION, _CATEGORY = 'acquisition.crawls_revision', 'acquisition_crawls'
_JOB_PREFIX = 'acquisition.crawl.'
_MAX_JOBS, _MAX_ACTIVE = 24, 4
#: One job's bound, and this install's whole registry's.
_MAX_JOB_BYTES = 4 * 1024**2
_MAX_BYTES = _MAX_ACTIVE * _MAX_JOB_BYTES
#: The receipt a Knowledge page keeps; a longer one is kept in compact form.
_KB_RECEIPT_BYTES = 2048
#: A frontier page's share of a job's bytes, estimated at admission.
_PAGE_BUDGET_BYTES = _KB_RECEIPT_BYTES + 512
#: The longest stored-as address a page keeps (within its share above); a
#: longer one is not journaled, and a resume checks the page holding the
#: text when it would take another out (``KnowledgeStore.retire_page``).
_STORED_AS_MAX = 512
#: A remote owner keeps its job this long after its last write.
_LEASE_S = 300.0
#: How far a takeover moves a job's revision: an owner that wrote meanwhile
#: never expects this value, so its next write is refused (the fence).
_FENCE = 1 << 20
#: Knowledge Library crawl kinds (one at a time per library).
_KB_KINDS = frozenset({'site', 'refresh'})
#: The original research frontier bound. Knowledge is budgeted in bytes.
FRONTIER_MAX = 1000
current_crawl = ContextVar('current_acquisition_crawl', default=None)
_TERMINAL = {'completed', 'partial', 'failed', 'interrupted'}
_ACTIVE, _ACTIVE_LOCK = set(), threading.Lock()
#: Writers in this process take turns: a job's writes under its own lock, a
#: registry-wide change under one lock. The compare-and-set stays for other
#: processes (and installs on one Postgres), which wait a random moment
#: before trying again. Racing it in one process, the writers starved each
#: other: a research run fetches four pages at once and each records its
#: start, its receipt and its end on the job's row; 8 attempts with no wait
#: gave up as "journal is busy" on 16% of writes with 4 writers on Postgres
#: (35% with 8), and every live deep research failed after its searches
#: (2026-10-31).
_JOB_LOCKS: dict[str, threading.Lock] = {}
_JOB_LOCKS_GUARD = threading.Lock()
_REGISTRY_LOCK = threading.RLock()
#: How many idle per-job locks are kept before the unused ones are dropped.
_JOB_LOCKS_KEPT = 256


def _job_lock(job_id: str) -> threading.Lock:
    """The lock this process's writers of *job_id* take in turn."""
    with _JOB_LOCKS_GUARD:
        lock = _JOB_LOCKS.get(job_id)
        if lock is None:
            if len(_JOB_LOCKS) >= _JOB_LOCKS_KEPT:
                for key in [key for key, held in _JOB_LOCKS.items() if not held.locked()]:
                    del _JOB_LOCKS[key]
            lock = _JOB_LOCKS[job_id] = threading.Lock()
        return lock


def _retry_pause(attempt: int) -> None:
    """Before trying a write again: a writer in another process moved the
    revision. A short random wait, growing, so two do not collide again."""
    time.sleep(random.uniform(0, min(0.4, 0.02 * 2 ** attempt)))


class CrawlLibraryBusy(AcquisitionError):
    """A crawl of this Knowledge Library is already running (KB-E14)."""

    def __init__(self, library: str) -> None:
        super().__init__(FetchErrorCode.LIMIT,
                         'A crawl of this library is already running; wait for it to finish.',
                         transient=True)
        self.library = library


async def call(function, *args, on_cancel=None, **kwargs):
    """Join a bounded durable statement before acknowledging cancellation."""
    work = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    receipt = asyncio.gather(work, return_exceptions=True)
    try:
        result, = await asyncio.shield(receipt)
    except asyncio.CancelledError:
        try:
            await finish_owned(receipt)
        finally:
            if on_cancel is not None and receipt.done():
                result, = receipt.result()
                if not isinstance(result, BaseException):
                    await finish_owned(asyncio.to_thread(on_cancel, result))
        raise
    if isinstance(result, BaseException):
        raise result
    return result


def _storage_error():
    return AcquisitionError(FetchErrorCode.STORAGE, 'Durable crawl journal unavailable; acquisition stopped. Check storage/database readiness.')


def _job_key(job_id: str) -> str:
    return _JOB_PREFIX + hashlib.sha256(job_id.encode('utf-8')).hexdigest()[:32]


def _rev_key(job_id: str) -> str:
    return _job_key(job_id) + '.rev'


def _identity() -> tuple[str, str]:
    """(install, host) of this process."""
    try:
        from kazma_core.db.shared_store_peers import install_id

        install = install_id() or ''
    except (ImportError, OSError):
        install = ''
    return install, socket.gethostname()


def _owner() -> dict:
    install, host = _identity()
    return {'install': install, 'host': host, **process_start.own_fields(),
            'lease_until': time.time() + _LEASE_S}


def _mine(row: dict, install: str) -> bool:
    """A row of this install (a row from before install scoping is too)."""
    return row.get('install') in (None, '', install)


def _store():
    store = config_store.get_config_store()
    if not isinstance(store, config_store.ConfigStore):
        raise _storage_error()
    return store


def _encoded(row) -> int:
    return len(json.dumps(row, ensure_ascii=True))


def _pack_list(items):
    # Only typed lists of URLs / queue nodes, or pages already checked for
    # credential fields. Bound BOTH stored bytes and bytes after inflation.
    raw = json.dumps(items, ensure_ascii=True).encode('ascii')
    return [len(raw), base64.b64encode(zlib.compress(raw, 1)).decode('ascii')]


def _unpack_list(block):
    try:
        length, encoded = block
        if type(length) is not int or not 0 < length <= _MAX_JOB_BYTES:
            raise ValueError
        reader = zlib.decompressobj()
        raw = reader.decompress(base64.b64decode(encoded, validate=True), length + 1)
        if len(raw) != length or not reader.eof or reader.unused_data:
            raise ValueError
        items = json.loads(raw)
        if not isinstance(items, list):
            raise ValueError
        return items
    except (TypeError, ValueError, zlib.error, RecursionError) as exc:
        raise _storage_error() from exc


def _expand(row):
    '''Restore the logical job for readers, recovery and registry changes.'''
    if not isinstance(row, dict):
        return row
    if 'page_blocks' in row:
        blocks = row.pop('page_blocks')
        if not isinstance(blocks, list) or len(blocks) != 2 or not isinstance(row.get('pages'), list):
            raise _storage_error()
        row['pages'] = _unpack_list(blocks[0]) + row['pages'] + _unpack_list(blocks[1])
    if 'walk_lists' in row:
        lists = _unpack_list(row.pop('walk_lists'))
        if len(lists) != 4 or not isinstance(row.get('discovery'), dict):
            raise _storage_error()
        row['discovery'].update(zip(('known', 'queue', 'ordered', 'extra'), lists, strict=True))
    return row


def _window(row, url):
    '''Keep the current pages and last receipt visible on the hot write path.

    Crawl work is sequential. Rotate only when the next claim is outside
    this window. Every CAS still fences the entire frontier and its lease.
    '''
    pages = row['pages']
    if any(page['url'] == url for page in pages):
        if 'page_blocks' in row or len(pages) <= 128:
            return
    else:
        _expand(row)
        if not _valid_row(row):
            raise _storage_error()
        pages = row['pages']
    index = next(n for n, page in enumerate(pages) if page['url'] == url)
    lo, hi = max(0, index - 1), index + 64
    # Skip packing for out-of-order claims that would hide the last receipt.
    cold = pages[:lo] + pages[hi:]
    if any(p.get('receipt') or p['status'] == 'running' for p in cold):
        return
    refuse_vaulted([(_job_key(row['job_id']), {'pages': cold}, _CATEGORY)])
    row['page_blocks'] = [_pack_list(pages[:lo]), _pack_list(pages[hi:])]
    row['pages'] = pages[lo:hi]
    # Compression plus base64 can cost more than the original. A rotation
    # must never consume the space reserved at admission for outcomes.
    if _job_bytes(row) > _MAX_JOB_BYTES - 64 * 1024:
        row.pop('page_blocks')
        row['pages'] = pages


def _read_all(store):
    """Every job row (all installs) with its revision, the admission
    revision, and the old single-value registry when it is still there."""
    try:
        data = store.get_category(_CATEGORY)  # one fresh DB statement, bypasses read cache
    except (ValueError, TypeError) as exc:
        raise _storage_error() from exc
    revision = data.get(_REVISION, 0)
    if type(revision) is not int or revision < 0:
        raise _storage_error()
    rows, revs = {}, {}
    for key, value in data.items():
        if not key.startswith(_JOB_PREFIX):
            continue
        if key.endswith('.rev'):
            if type(value) is not int or value < 0:
                raise _storage_error()
            revs[key[:-4]] = value
        elif isinstance(value, dict) and value.get('evicted'):
            continue  # removed: its keys are deleted after the commit
        else:
            if not _valid_row(_expand(value)):
                raise _storage_error()
            rows[key] = value
    jobs = {row['job_id']: (row, revs.get(key, 0)) for key, row in rows.items()}
    legacy = data.get(_KEY)
    if legacy is not None and (not isinstance(legacy, dict) or len(legacy) > _MAX_JOBS
                               or any(not _valid_row(row) for row in legacy.values())):
        raise _storage_error()
    return jobs, revision, legacy


def _read():
    """(store, this install's jobs by id, admission revision) -- the view
    every reader of the journal takes."""
    store = _store()
    jobs, revision = _migrate_legacy(store)
    install, _host = _identity()
    return store, {job_id: copy.deepcopy(row) for job_id, (row, _rev) in jobs.items()
                   if _mine(row, install)}, revision


#: The Knowledge Library's second crawl registry, retired (KB-E14): the API,
#: the page and ``/kb status`` read crawl state from this journal only.
_RETIRED_KB_JOBS_KEY = 'kb.ingest_jobs'
_retired_cleared = False


def _clear_retired(store) -> None:
    """Remove the retired registry once per process. A read-only diagnostic
    (``kazma acquisition status``) leaves it for the next writer: it tried
    the delete and was refused (2026-11, FA-224)."""
    global _retired_cleared
    if _retired_cleared or writes_suppressed():
        return
    _retired_cleared = True
    try:
        store.delete(_RETIRED_KB_JOBS_KEY)
    except _storage_failures():
        _retired_cleared = False


def _migrate_legacy(store):
    """Move the old single-value registry into one row per job, once;
    returns ``(jobs, admission revision)`` as :func:`_read_all` read them."""
    _clear_retired(store)
    try:
        for _ in range(8):
            jobs, revision, legacy = _read_all(store)
            if not legacy:
                # A read-only diagnostic leaves the empty old value for the
                # next writer rather than try a delete it would be refused.
                if legacy is not None and not writes_suppressed():
                    store.delete(_KEY)
                return jobs, revision
            if writes_suppressed():
                # A read-only diagnostic: read the old value as it is.
                merged = dict(jobs)
                merged.update({job_id: (row, 0) for job_id, row in legacy.items() if job_id not in jobs})
                return merged, revision
            items = [(_REVISION, revision + 1, _CATEGORY)]
            for job_id, row in legacy.items():
                if job_id not in jobs:
                    items.append((_job_key(job_id), row, _CATEGORY))
                    items.append((_rev_key(job_id), 1, _CATEGORY))
            items.append((_KEY, {}, _CATEGORY))
            refuse_vaulted(items)
            try:
                store.batch_set(items, expected=(_REVISION, revision))
            except ConfigRevisionConflict:
                continue
            store.delete(_KEY)
        jobs, revision, _legacy = _read_all(store)
        return jobs, revision
    except _storage_failures() as exc:
        raise _storage_error() from exc


def _valid_row(row):
    if not isinstance(row, dict):
        return False
    required = {'job_id', 'library_id', 'seed', 'policy', 'pages', 'discovered', 'claim', 'owner', 'status',
        'created_at', 'updated_at', 'fetched', 'failed', 'ingested', 'skipped', 'pages_unchanged', 'progress'}
    if not required <= row.keys() or not isinstance(row['status'], str) or row['status'] not in _TERMINAL | {'running'}:
        return False
    if row['owner'] is not None and not isinstance(row['owner'], (list, dict)):
        return False
    pages = row['pages']
    if (not isinstance(pages, list) or len(pages) > (_MAX_JOB_BYTES // 32 if row.get('kind', 'site') in _KB_KINDS else FRONTIER_MAX) or not isinstance(row['policy'], dict)
            or not isinstance(row['progress'], dict) or not isinstance(row['claim'], str) or len(row['claim']) != 32):
        return False
    if any(type(row[key]) is not int or row[key] < 0 for key in ('fetched', 'failed', 'ingested', 'skipped', 'pages_unchanged')):
        return False
    if ('walk_lists' not in row and row.get('discovery') is not None
            and not _valid_discovery(row['discovery'])):
        return False
    if not _valid_optional_fields(row):
        return False
    if not all(isinstance(page, dict) and isinstance(page.get('url'), str) and len(page['url']) <= 8192
            and page.get('status') in {'pending', 'running', 'completed', 'failed', 'ambiguous', 'excluded'} for page in pages):
        return False
    if row.get('kind') == 'research_crawl':
        from kazma_core.web_acquire.research_crawl import valid

        if not valid(row):
            return False
    if row.get('kind') == 'research_pipeline':
        from kazma_core.web_acquire.research_pipeline_job import valid

        if not valid(row):
            return False
    return True


def _valid_optional_fields(row):
    """The fields a row holds only once its crawl reached them."""
    if 'metadata' in row:
        from kazma_core.web_acquire.discovery_metadata import _valid

        if not _valid(row['metadata']):
            return False
    if any(key in row and type(row[key]) is not bool for key in ('metadata_limited', 'sitemap_limited', 'page_capped', 'auto_resumed')):
        return False
    if any(key in row and (type(row[key]) is not int or row[key] < 0)
           for key in ('excluded', 'removed', 'query_variants_skipped', 'retries_used', 'batch_id', 'continued_after')):
        return False
    if 'refusal_streak' in row:
        from kazma_core.web_acquire.page_outcome import valid_streak

        if not valid_streak(row['refusal_streak']):
            return False
    if 'refusal' in row and not (isinstance(row['refusal'], dict) and isinstance(row['refusal'].get('reason'), str)
                                 and len(row['refusal']['reason']) <= 40
                                 and type(row['refusal'].get('pages')) is int):
        return False
    if 'auto_resumes' in row and not _valid_auto_resumes(row['auto_resumes']):
        return False
    if 'failure' in row and (not isinstance(row['failure'], str) or len(row['failure']) > _FAILURE_MAX):
        return False
    if 'asker' in row and (not isinstance(row['asker'], str) or len(row['asker']) > 120):
        return False
    if 'space' in row and (not isinstance(row['space'], str) or len(row['space']) > 120):
        return False
    if 'generation' in row and (not isinstance(row['generation'], str) or len(row['generation']) > 64):
        return False
    return not ('notes' in row and (not isinstance(row['notes'], list) or len(row['notes']) > 16
                                    or any(not isinstance(note, str) for note in row['notes'])))


def _valid_auto_resumes(entries):
    return isinstance(entries, list) and len(entries) <= AUTO_RESUMES_PER_DAY and all(
        isinstance(entry, dict) and isinstance(entry.get('at'), (int, float))
        and type(entry.get('settled')) is int for entry in entries)


def _valid_discovery(state):
    if not isinstance(state, dict) or state.get('stage') not in {'bfs', 'complete'}:
        return False
    if type(state.get('limited')) is not bool:
        return False
    if state['stage'] == 'bfs' and (not {'queue', 'known', 'ordered', 'extra', 'ambiguous', 'inflight', 'visited'} <= state.keys()
            or type(state['visited']) is not int or not 0 <= state['visited'] <= _MAX_JOB_BYTES // 8):
        return False
    for key in ('known', 'ordered', 'extra', 'ambiguous'):
        values = state.get(key, [])
        if not isinstance(values, list) or len(values) > _MAX_JOB_BYTES // 8 or any(not isinstance(url, str) or len(url) > 8192 for url in values):
            return False
    queue = state.get('queue', [])
    if not isinstance(queue, list) or len(queue) > _MAX_JOB_BYTES // 8:
        return False
    nodes = queue + ([state['inflight']] if state.get('inflight') is not None else [])
    return all(isinstance(node, list) and len(node) == 2 and isinstance(node[0], str) and len(node[0]) <= 8192
        and type(node[1]) is int and 0 <= node[1] <= 20 for node in nodes)


def _settle_discovery_unknown(row):
    from kazma_core.web_acquire.discovery_metadata import _settle

    _settle(row)
    if row.get('kind') == 'research_pipeline':
        from kazma_core.web_acquire.research_pipeline_job import settle_unknown

        settle_unknown(row)
    state = row.get('discovery')
    if state is not None and state.get('inflight') is not None:
        state['ambiguous'].append(state['inflight'][0])
        state.update(inflight=None, limited=True)


def _job_bytes(row) -> int:
    """One charge for admission, retention, and comparison with a previous row."""
    encoded = expanded = _encoded(row)
    blocks = [row[key] for key in ('walk_lists', 'remainder') if key in row]
    for block in row.get('page_blocks', []) + blocks:
        if (not isinstance(block, list) or len(block) != 2 or type(block[0]) is not int
                or block[0] <= 0 or not isinstance(block[1], str)):
            raise _storage_error()
        # Replace the ASCII payload with its expanded length. Retain the
        # small envelope as headroom, never count both copies of the data.
        expanded += block[0] - len(block[1])
    if 'walk_lists' in row:
        # The packed array omits these four names from the discovery object.
        expanded += _encoded({name: [] for name in ('known', 'queue', 'ordered', 'extra')})
    return max(encoded, expanded)


def _check_job_bytes(row) -> int:
    size = _job_bytes(row)
    if size > _MAX_JOB_BYTES:
        raise AcquisitionError(FetchErrorCode.LIMIT, f'Durable crawl job reached its {_MAX_JOB_BYTES // 1024**2}MiB budget; no further work was dispatched.')
    return size


def _mutate(change):
    """Registry-wide change under the admission revision: start, resume,
    evict, recover, purge. Only the rows it changes are written; a changed
    existing row's revision is moved by :data:`_FENCE`."""
    _REGISTRY_LOCK.acquire()
    try:
        store = _store()
        all_jobs, revision = _migrate_legacy(store)
        install, _host = _identity()
        for attempt in range(8):
            if attempt:
                _retry_pause(attempt)
                all_jobs, revision, _legacy = _read_all(store)
            mine = {job_id: entry for job_id, entry in all_jobs.items() if _mine(entry[0], install)}
            jobs = {job_id: copy.deepcopy(row) for job_id, (row, _rev) in mine.items()}
            answer = change(jobs)
            before_total = sum(_job_bytes(row) for row, _rev in mine.values())
            total = 0
            items = [(_REVISION, revision + 1, _CATEGORY)]
            for job_id, row in jobs.items():
                before = mine.get(job_id)
                if before is not None and before[0] == row:
                    total += _job_bytes(row)
                    continue
                total += _check_job_bytes(row)
                items.append((_job_key(job_id), row, _CATEGORY))
                items.append((_rev_key(job_id), (before[1] + _FENCE) if before else 1, _CATEGORY))
            if total > _MAX_BYTES and total > before_total:  # recovery and purges always pass
                raise AcquisitionError(FetchErrorCode.LIMIT, f'Durable crawl registry reached its {_MAX_BYTES // 1024**2}MiB budget; no further work was dispatched.')
            gone = [job_id for job_id in mine if job_id not in jobs]
            for job_id in gone:
                items.append((_job_key(job_id), {'evicted': True}, _CATEGORY))
                items.append((_rev_key(job_id), mine[job_id][1] + _FENCE, _CATEGORY))
            refuse_vaulted(items)
            try:
                store.batch_set(items, expected=(_REVISION, revision))
            except ConfigRevisionConflict:
                continue
            for job_id in gone:
                _forget_job_keys(store, job_id)
            return copy.deepcopy(answer)
        raise AcquisitionError(FetchErrorCode.LIMIT, 'Durable crawl journal is busy; retry after active work finishes.', transient=True)
    except _storage_failures() as exc:
        raise _storage_error() from exc
    finally:
        _REGISTRY_LOCK.release()


def _forget_job_keys(store, job_id):
    """Delete an evicted job's two keys, its revision first.

    The row was already written ``{'evicted': True}`` with its revision in the
    batch that evicted it. A read between two separate deletes must still see
    that: the settings store answers a missing key with its stored children
    merged, so with the row deleted first the job read as ``{'rev': N}`` --
    an invalid row, "journal unavailable" -- to a crawl finishing at that
    moment (CI 2026-11-13: a library deleted as its crawl ended). With the
    revision deleted first the row reads evicted, and then gone."""
    store.delete(_rev_key(job_id))
    store.delete(_job_key(job_id))


def _read_job(store, job_id, *, hot=False):
    snap = store.snapshot(_job_key(job_id))
    row = snap.get(_job_key(job_id))
    revision = snap.get(_rev_key(job_id), 0)
    if isinstance(row, dict) and row.get('evicted'):
        row = None
    if not hot:
        _expand(row)
    if row is not None and (not _valid_row(row) or type(revision) is not int):
        raise _storage_error()
    return row, revision


def _mutate_job(job_id, change, *, hot=False):
    """Change ONE job under its own revision: bytes written stay those of
    this job, whatever the other jobs hold (KB-E04)."""
    lock = _job_lock(job_id)
    lock.acquire()
    try:
        store = _store()
        for attempt in range(8):
            if attempt:
                _retry_pause(attempt)
            row, revision = _read_job(store, job_id, hot=hot)
            answer = change(row)
            if row is None:
                return copy.deepcopy(answer)
            _check_job_bytes(row)
            items = [(_job_key(job_id), row, _CATEGORY), (_rev_key(job_id), revision + 1, _CATEGORY)]
            refuse_vaulted(items)
            try:
                store.batch_set(items, expected=(_rev_key(job_id), revision))
                return copy.deepcopy(answer)
            except ConfigRevisionConflict:
                continue
        raise AcquisitionError(FetchErrorCode.LIMIT, 'Durable crawl journal is busy; retry after active work finishes.', transient=True)
    except _storage_failures() as exc:
        raise _storage_error() from exc
    finally:
        lock.release()


def _alive(identity):
    """Whether ``[pid, start(, stamp)]`` names a process of this host that
    still runs (compared through :mod:`kazma_core.process_start`: a reading of
    the start moves with the wall clock on Linux, 2026-11-27)."""
    try:
        process = psutil.Process(identity[0])
        stamp = identity[2] if len(identity) > 2 else None
        return (process_start.is_start_of(process, identity[1], stamp) and process.is_running()
                and process.status() != psutil.STATUS_ZOMBIE)
    except psutil.NoSuchProcess:
        return False
    except (psutil.AccessDenied, TypeError, ValueError, IndexError):
        raise AcquisitionError(FetchErrorCode.STORAGE, 'Crawl owner identity could not be verified; concurrent resume was refused.') from None


def _owner_gone(row, now):
    """Whether a running job's owner may be taken over (KB-E07).

    This install and host: its process is gone (or it is this process and
    no longer holds the claim). Another install or host: its lease lapsed --
    a process elsewhere cannot be probed, and a live one keeps its job.
    """
    owner = row['owner']
    if owner is None:
        return True
    if isinstance(owner, list):
        # A row written before install scoping: it may be another install's
        # (a shared settings store), so its process is not probed -- it is
        # taken over once its last write is a lease old.
        with _ACTIVE_LOCK:
            if owner[0] == os.getpid() and row['claim'] not in _ACTIVE:
                return True
        return now - float(row.get('updated_at') or 0.0) > _LEASE_S
    install, host = _identity()
    if owner.get('install') == install and owner.get('host') == host:
        with _ACTIVE_LOCK:
            # This process, as it recorded itself: by its stamp, or its start
            # read once -- never a second reading (it moved by a whole second
            # when the Linux boot time stepped, and the Knowledge ingest took
            # a live crawl over -- prepush, 2026-11-27).
            if process_start.is_this_process(owner.get('pid'), owner.get('started'), owner.get('stamp')):
                return row['claim'] not in _ACTIVE
        return not _alive([owner.get('pid'), owner.get('started'), owner.get('stamp')])
    return float(owner.get('lease_until') or 0.0) < now


def _recover_row(row, now):
    """End a running job no live owner holds any more; whether it did."""
    if row['status'] != 'running' or not _owner_gone(row, now):
        return False
    # ``process_ended``: a restart, not the owner, stopped it -- a
    # Knowledge crawl this recent resumes on its own (auto_resume_due).
    row.update(status='interrupted', owner=None, updated_at=now, interrupted_by='process_ended')
    _settle_discovery_unknown(row)
    for page in row['pages']:
        if page['status'] == 'running':
            page.update(status='ambiguous', error='Process ended during acquisition/indexing; automatic replay refused.')
    return True


def _recover(jobs):
    now = time.time()
    for row in jobs.values():
        _recover_row(row, now)


#: How long a job stopped with work left keeps its place in the journal for
#: Resume (shown as ``resume_until``). Inside it the job is never evicted to
#: make room or purged as finished: its frontier is its only resume point.
#: Past it, it is history like a finished job. An explicit discard (the
#: library's delete, ``purge_terminal(include_interrupted=True)``) ends it
#: sooner.
RESUME_KEPT_S = 30 * 86400


def _resume_blocked(row):
    """The stages that refuse a research pipeline's resume (a failed stage,
    an uncertain one other than a source's); none for a crawl."""
    if row.get('kind') != 'research_pipeline':
        return []
    return [key for key, effect in (row.get('effects') or {}).items() if effect['status'] == 'failed'
            or (effect['status'] == 'ambiguous' and not key.startswith('acquire:'))]


def _resume_until(row):
    """Until when an interrupted job keeps its place for Resume; None for a
    job that cannot resume (finished, refused, or the canary's own, which it
    removes itself)."""
    if (row.get('status') != 'interrupted' or row.get('kind', 'site') == 'canary'
            or (row.get('kind', 'site') in _KB_KINDS and not row.get('generation'))
            or _resume_blocked(row)):
        return None
    return float(row.get('updated_at') or 0.0) + RESUME_KEPT_S


def _waits_for_resume(row, now):
    """A job stopped before it finished that can resume, still inside its
    resume window."""
    until = _resume_until(row)
    return until is not None and now < until


def _terminal_bytes_to_free(jobs, job_id):
    # Other owners can grow their rows without taking the admission lock.
    total = sum(_MAX_JOB_BYTES if row['status'] == 'running' else _job_bytes(row)
                for key, row in jobs.items() if key != job_id)
    return total + _MAX_JOB_BYTES - _MAX_BYTES


def next_pages(row):
    """The action a finished Knowledge run can offer. Its offset fences stale clicks."""
    if (row.get('kind', 'site') not in _KB_KINDS or row['status'] not in {'completed', 'partial'}
            or not row.get('generation') or not row.get('remainder') or not row.get('page_capped')):
        return {}
    left = row['pages_left']
    # Old rows used a page count. Do not reissue a consumed legacy offset
    # if all links in the last batch redirected to already stored pages.
    legacy = max(len(row['pages']), row.get('continued_after', -1) + 1)
    return dict(pages_left=left, next_pages=min(left, row['policy']['max_pages']),
                after=row.get('batch_id', legacy))


def _advance(row, after):
    if next_pages(row).get('after') != after:
        raise AcquisitionError(FetchErrorCode.POLICY, 'This crawl has no matching continuation.')
    urls, queue, known = _unpack_list(row.pop('remainder'))
    row.pop('pages_left')
    if (not isinstance(urls, list) or any(not isinstance(url, str) or len(url) > 8192 for url in urls)
            or not isinstance(queue, list) or not isinstance(known, list)):
        raise _storage_error()
    # Consume the token together with the queue under the admission CAS.
    # An empty walk must advance it just as far as a full batch would.
    row.update(page_capped=False, progress={}, continued_after=after,
               batch_id=after + max(1, row['policy']['max_pages']))
    if queue:
        # Continue the walk from its pending nodes. Keep visited identities
        # (including failures) but give this batch its own visit allowance.
        old = row['discovery']
        state = dict(stage='bfs', queue=queue, known=known, ordered=[], extra=urls,
                     ambiguous=old['ambiguous'], limited=old['limited'], inflight=None, visited=0)
        if not _valid_discovery(state):
            raise _storage_error()
        row.update(discovered=False, discovery=state, prior_known=len(known) - len(queue))
    else:
        cap = row['policy']['max_pages']
        row['pages'].extend(_pending(urls[:cap]))
        _save_tail(row, urls[cap:])
        _reserve_outcomes(row, min(len(urls), cap))


def _reserve_outcomes(row, count):
    if _check_job_bytes(row) + 180 * count > _MAX_JOB_BYTES - 64 * 1024:
        raise AcquisitionError(FetchErrorCode.LIMIT, 'Durable crawl frontier exceeds the job budget.')


def _pending(urls):
    return [{'url': url, 'status': 'pending', 'receipt': None} for url in urls]


def _save_tail(row, urls):
    state = row.get('discovery') or {}
    held = {p['url'] for p in row['pages']}
    urls = list(dict.fromkeys(url for url in urls if url not in held))
    held.update(urls)
    queue = [node for node in state.get('queue', []) if node[0] not in held]
    if urls or queue:
        if any(not isinstance(url, str) or len(url) > 8192 for url in urls):
            raise AcquisitionError(FetchErrorCode.LIMIT, 'Crawl tail exceeds its URL budget.')
        known = state['known'] if queue else []
        row.setdefault('batch_id', len(row['pages']))
        row.update(page_capped=True, pages_left=len(urls) + len(queue), remainder=_pack_list([urls, queue, known]))


def _evict_for_room(jobs, job_id, row, now):
    """Evict finished jobs from *jobs* (in place) until *job_id* fits, or
    refuse it. Part of :func:`start`'s change: it runs inside the one
    revision-checked :func:`_mutate`.

    Retain a bounded number of outcomes, by count AND bytes, never an
    active job and never one waiting for Resume: room is kept for this
    job to grow to its full budget, or the job is refused."""
    old = sorted((key for key, other in jobs.items() if other['status'] in _TERMINAL and key != job_id
                  and not _waits_for_resume(other, now)),
        key=lambda key: jobs[key]['updated_at'])
    while old:
        need = _terminal_bytes_to_free(jobs, job_id)
        if need <= 0 and (row is not None or len(jobs) < _MAX_JOBS):
            break
        # Keep small jobs when evicting one older large job is enough.
        victim = max(old, key=lambda key: min(need, _job_bytes(jobs[key])))
        old.remove(victim)
        del jobs[victim]
    if (row is None and len(jobs) >= _MAX_JOBS) or _terminal_bytes_to_free(jobs, job_id) > 0:
        raise AcquisitionError(FetchErrorCode.LIMIT,
            'The crawl journal is full of running work and stopped crawls waiting for Resume; resume or '
            'remove one (kazma acquisition purge-finished --include-interrupted), or retry after a job '
            'finishes.', transient=True)


def _new_row(job_id, library, seed, policy, now, *, asker, space, own_keys):
    """A new job's journal row, before :func:`start` claims it."""
    row = dict(job_id=job_id, library_id=library, seed=seed, policy=policy, pages=[], discovered=False,
        created_at=now, fetched=0, failed=0, ingested=0, skipped=0, pages_unchanged=0, progress={})
    if asker:
        # Who started it (Spaces S2-11): a resume after a restart
        # runs as them and is held to their features.
        row['asker'] = asker
    if space:
        # Whose share it runs in (S2-08).
        row['space'] = space
    if own_keys:
        # Started in a turn past its person's daily limit (S2-04): a
        # resume after a restart is held to the same rule
        # (kb_api.resume_job binds it), never the install's paid keys.
        row['own_keys_only'] = True
    return row


def _reopen_knowledge_row(row):
    """Clear a resumed Knowledge crawl's stop, in place, before
    :func:`start` claims it again."""
    if row.get('interrupted_by') == 'site_refusing':
        # The owner's Resume of a crawl the refusing site stopped
        # asks the site again from a clean run. Any other resume
        # keeps the run it stopped with, and the retries it spent.
        row.pop('refusal_streak', None)
    row.pop('interrupted_by', None)
    row.pop('refusal', None)  # the site is asked again (a refusing site stopped it)
    row.pop('notes', None)  # the resumed crawl's own, written when it ends (crawl_verdict)
    # A Knowledge page's effect is idempotent (one transaction per
    # page, KB-E02): an explicit resume replays the pages a crash
    # left uncertain.
    for page in row['pages']:
        if page['status'] == 'ambiguous':
            page.update(status='pending', receipt=None, error='')


def start(library, seed, policy, *, job_id=None, resume=False, kind=None, after=None, hold_generation=None):
    from kazma_core.web_acquire.policy import acquisition_policy
    policy = dict(policy, browser_network=acquisition_policy().browser_network)
    if not isinstance(seed, str) or len(seed) > 8192 or not isinstance(library, str) or len(library) > 200:
        raise AcquisitionError(FetchErrorCode.LIMIT, 'Crawl seed or library identity exceeds its input budget.')
    job_id = job_id or uuid.uuid4().hex
    if not isinstance(job_id, str) or not 1 <= len(job_id) <= 200:
        raise AcquisitionError(FetchErrorCode.INVALID_URL, 'Invalid crawl job identity.')
    token = uuid.uuid4().hex
    owner = _owner()
    install, host = owner['install'], owner['host']
    now = time.time()
    from kazma_core.spaces.scope import bound_asker

    asker = str(bound_asker() or '')[:120]
    from kazma_core.spaces.daily_limits import own_keys_only
    from kazma_core.spaces.space_limits import share_refusal

    own_keys = own_keys_only()
    space, share = _space_share()
    def change(jobs):
        _recover(jobs)
        row = jobs.get(job_id)
        if resume:
            if hold_generation is not None and (not active or row is None or row.get('generation') != active):
                raise AcquisitionError(FetchErrorCode.POLICY, 'This library or crawl is no longer available to continue.')
            if after is not None and row is not None:
                _advance(row, after)
            elif row is None or row['status'] != 'interrupted':
                raise AcquisitionError(FetchErrorCode.POLICY, 'Only an interrupted durable crawl can resume; active or completed work was refused.')
            if (row['library_id'], row['seed'], row['policy']) != (library, seed, policy):
                raise AcquisitionError(FetchErrorCode.POLICY, 'Crawl scope, limits or acquisition policy changed; start a new crawl.')
            if kind is not None and row.get('kind', 'site') != kind:
                raise AcquisitionError(FetchErrorCode.POLICY, 'Crawl kind changed; resume was refused.')
        elif row is not None:
            raise AcquisitionError(FetchErrorCode.EXISTS, 'Crawl job already exists; resume an interrupted job explicitly.')
        # The space's share of the install's crawls first (Spaces S2-08), and
        # its person's share of the space's (S4-04): a space at its share is
        # refused here and never holds a slot another space's crawl could run in.
        if share is not None and (kind or (row or {}).get('kind')) != 'research_pipeline':
            others = [other for key, other in jobs.items() if key != job_id and _a_running_crawl_of(other, space)]
            refused = share_refusal('crawls', len(others), share, person=asker,
                                    person_running=sum(bool(asker) and other.get('asker') == asker
                                                       for other in others))
            if refused:
                raise AcquisitionError(FetchErrorCode.LIMIT, refused, transient=True)
        if sum(other['status'] == 'running' for other in jobs.values()) >= _MAX_ACTIVE:
            raise AcquisitionError(FetchErrorCode.LIMIT, 'Installation crawl limit reached (four active jobs); retry after a job finishes.', transient=True)
        if (kind or (row or {}).get('kind') or 'site') in _KB_KINDS and any(
                other['status'] == 'running' and other['library_id'] == library
                and other.get('kind', 'site') in _KB_KINDS and key != job_id for key, other in jobs.items()):
            raise CrawlLibraryBusy(library)
        _evict_for_room(jobs, job_id, row, now)
        if row is None:
            row = _new_row(job_id, library, seed, policy, now, asker=asker, space=space, own_keys=own_keys)
            if hold_generation is not None and active:
                row['generation'] = active
            jobs[job_id] = row
        elif (row.get('kind', 'site') in _KB_KINDS):
            _reopen_knowledge_row(row)
        if kind is not None:
            row['kind'] = kind
        if space and not row.get('space'):
            row['space'] = space
        row.pop('failure', None)
        row.update(status='running', claim=token, owner=owner, install=install, host=host, updated_at=now)
        return row
    with _ACTIVE_LOCK:
        _ACTIVE.add(token)
    started = False
    try:
        if hold_generation is None:
            row = _mutate(change)
        else:
            # Same lock order as forget_library. Hold the original active
            # generation through the queue CAS, including revision retries.
            with _REGISTRY_LOCK, hold_generation(library) as active:
                row = _mutate(change)
        started = True
    finally:
        if not started:
            with _ACTIVE_LOCK:
                _ACTIVE.discard(token)
    return _CrawlJob(job_id, token, row['created_at'],
                     awaiting_library=not resume and hold_generation is not None and not row.get('generation'))


class _CrawlJob:
    def __init__(self, job_id, token, created_at, *, awaiting_library):
        # Only the original claim may bind a library created after admission.
        # This permission never travels through a restart or resume.
        self.awaiting_library = awaiting_library
        self.job_id, self.token = job_id, token
        self.created_at = created_at

    def held_by(self, task):
        """Bind this job's claim to the task that runs it.

        When the task ends this process no longer holds the claim -- also
        when it was cancelled before its first step, so its own clean-up
        never ran (a Stop or the server's drain right after the start): the
        row still ``running`` is then settled by recovery (:func:`stop`, the
        next admission) instead of being trusted for the life of the
        process, which refused every later crawl of the library."""
        token = self.token

        def release(_task):
            with _ACTIVE_LOCK:
                _ACTIVE.discard(token)

        task.add_done_callback(release)
        return task

    def read(self):
        try:
            row, _revision = _read_job(_store(), self.job_id)
        except _storage_failures() as exc:
            raise _storage_error() from exc
        if row is None or row['claim'] != self.token:
            raise AcquisitionError(FetchErrorCode.POLICY, 'Crawl ownership changed; further work was refused.')
        return row

    def update(self, change, *, hot=False):
        def apply(row):
            if row is None or row['claim'] != self.token or row['status'] != 'running':
                raise AcquisitionError(FetchErrorCode.POLICY, 'Crawl ownership ended; further work was refused.')
            answer = change(row)
            now = time.time()
            row['updated_at'] = now
            if isinstance(row.get('owner'), dict):
                row['owner']['lease_until'] = now + _LEASE_S  # every write renews the lease
            return answer
        return _mutate_job(self.job_id, apply, hot=hot)

    def frontier(self, urls, *, remaining=()):
        urls = list(dict.fromkeys(urls))
        if any(not isinstance(url, str) or len(url) > 8192 for url in urls):
            raise AcquisitionError(FetchErrorCode.LIMIT, 'Durable crawl frontier exceeds its URL budget.')
        def change(row):
            kb = row.get('kind', 'site') in _KB_KINDS
            # Knowledge retains only the latest receipt. Reserve room for
            # outcomes and refuse oversized frontiers before the first claim.
            allowance = 256 if kb else _PAGE_BUDGET_BYTES
            if ((not kb and len(urls) > FRONTIER_MAX)
                    or _encoded(urls) + len(urls) * allowance > _MAX_JOB_BYTES - 64 * 1024):
                raise AcquisitionError(FetchErrorCode.LIMIT, 'Durable crawl frontier exceeds the job budget; crawl fewer pages.')
            if row['discovered']:
                raise AcquisitionError(FetchErrorCode.POLICY, 'Persisted crawl frontier is immutable.')
            row['pages'].extend(_pending(urls))
            row['discovered'] = True
            if kb:
                _save_tail(row, remaining)
            state = row.get('discovery')
            if state is not None:
                row['discovery'] = dict(stage='complete', ambiguous=state['ambiguous'], limited=state['limited'])
            # With the frontier saved, a sitemap's parsed list is read again by
            # nothing: only an uncertain fetch matters (the verdict, a resume).
            # A Knowledge crawl of MDN kept 4,000 URLs a sitemap (2026-10-31).
            if row.get('kind', 'site') in _KB_KINDS and 'metadata' in row:
                row['metadata'] = {url: record for url, record in row['metadata'].items()
                                   if record['status'] != 'completed'}
            if kb:
                _reserve_outcomes(row, len(urls))
        self.update(change)

    def discovery(self, state):
        if not _valid_discovery(state):
            raise AcquisitionError(FetchErrorCode.LIMIT, 'Durable discovery frontier exceeds its URL/depth/work budget.')
        def change(row):
            if row['discovered']:
                raise AcquisitionError(FetchErrorCode.POLICY, 'Completed discovery cannot be replaced.')
            row.pop('walk_lists', None)
            if state['stage'] == 'bfs' and len(state['known']) > 128:
                rest = dict(state)
                row['walk_lists'] = _pack_list([rest.pop(k) for k in ('known', 'queue', 'ordered', 'extra')])
                row['discovery'] = rest
            else:
                row['discovery'] = copy.deepcopy(state)
        self.update(change, hot=True)

    def begin_page(self, url):
        def change(row):
            if row.get('kind', 'site') in _KB_KINDS:
                _window(row, url)
            page = next(page for page in row['pages'] if page['url'] == url)
            if page['status'] != 'pending':
                return False
            page['status'] = 'running'
            return True
        return self.update(change, hot=True)

    def receipt(self, result, *, url=None):
        data = result.evidence()
        # No page body, links or credentials in status; faithful URL identity
        # stays in the frontier, while observed evidence remains bounded.
        data['attempts_clipped'] = len(data['attempts']) > 8
        data['attempts'] = data['attempts'][-8:]
        data['source_digest'] = hashlib.sha256(result.url.encode()).hexdigest()
        compact = dict(ok=result.ok, error_code=result.error_code, backend=result.backend,
                       source_digest=data['source_digest'], evidence_clipped=True, quality=result.quality,
                       truncated=result.truncated, provider_usage=None, provider_credits=None)
        size = len(json.dumps(data, ensure_ascii=True, default=str))
        if size > 16 * 1024:
            data = compact
        def change(row):
            page = next((page for page in row['pages'] if page['url'] == (url or result.url)), None)
            if page is not None and page['status'] == 'running':
                # A Knowledge page keeps a short receipt, so 1000 pages fit
                # one job's budget (KB-E04).
                kb = row.get('kind', 'site') in _KB_KINDS
                page['receipt'] = compact if kb and size > _KB_RECEIPT_BYTES else data
                if kb:
                    # Only the latest receipt is read (the job card's last
                    # fetch); each page's outcome and reason stay on the page.
                    for other in row['pages']:
                        if other is not page and other.get('receipt') is not None:
                            other['receipt'] = None
        self.update(change, hot=True)

    def end_page(self, url, *, error='', new=0, skipped=0, unchanged=False, excluded=False, reason='',
                 removed=False, digest='', stored_as='', streak=None):
        """Settle one page: stored, ``excluded`` by a rule (robots, scope,
        login, gone -- never a failure), or failed; ``reason`` is the code
        the report words (``page_outcome``). ``removed``: the site no longer
        has a page the library held, and its text was taken out of the
        library (counted apart from ``excluded``). ``digest`` names a stored
        page's text, so a resumed crawl still stores each text once, and
        ``stored_as`` the page it was stored under when that is not *url*
        (a redirect): a resumed crawl knows which page holds the text, and
        never takes that page out as a duplicate of *url*.
        ``streak``: the crawl's run of refusals after this page
        (``page_outcome.RefusalStreak``), kept with it in the same write."""
        def change(row):
            if streak is not None:
                row['refusal_streak'] = dict(streak)
            page = next(page for page in row['pages'] if page['url'] == url)
            if page['status'] != 'running':
                raise AcquisitionError(FetchErrorCode.POLICY, 'Page outcome already settled; duplicate completion refused.')
            status = 'excluded' if excluded or removed else 'failed' if error else 'completed'
            page.update(status=status, error=str(error)[:1000])
            # A reason is this outcome's own: a page a stopped crawl left
            # pending ("site_refusing") and a resume stored has none.
            page.pop('reason', None)
            if reason:
                page['reason'] = str(reason)[:40]
            if digest:
                page['digest'] = str(digest)[:16]
            if stored_as and stored_as != url and len(stored_as) <= _STORED_AS_MAX:
                page['stored_as'] = stored_as
            if unchanged:
                page['unchanged'] = True
            if removed:
                page['removed'] = True
                row['removed'] = row.get('removed', 0) + 1
                return
            if excluded:
                row['excluded'] = row.get('excluded', 0) + 1
                return
            row['failed' if error else 'fetched'] += 1
            row['ingested'] += new
            row['skipped'] += skipped
            row['pages_unchanged'] += int(unchanged)
        self.update(change, hot=True)

    def progress(self, update):
        data = asdict(update)
        data['errors'] = data['errors'][-5:]
        data['message'] = data['message'][:2000]
        self.update(lambda row: row.update(progress=data), hot=True)

    def finish(self, status, *, interrupted_by=None, failure=''):
        """End the job with *status*.

        *failure* is the job's own one-line reason for ending ``failed``
        (a research pipeline's "no URLs found"), kept on the row as
        ``failure`` for ``failure_reason`` to read.

        An interruption while the process shuts down is the process's end,
        not the owner's Stop: it is recorded ``interrupted_by:
        process_ended``, as recovery records one whose owner died, so a
        Knowledge crawl resumes at the next start (``auto_resume_due``).
        Every caller that ends a cancelled crawl comes here -- the ingest's
        own clean-up, the route's -- and both finished a reload's crawl as
        if its owner had stopped it: every deploy during a crawl stranded it
        until Resume (FA-263).
        """
        if interrupted_by is None and status == 'interrupted' and _process_is_ending():
            interrupted_by = 'process_ended'

        def change(row):
            _settle_discovery_unknown(row)
            for page in row['pages']:
                if page['status'] == 'running':
                    page.update(status='ambiguous', error='Crawl interrupted during acquisition/indexing; automatic replay refused.')
            row.update(status=status, owner=None)
            if interrupted_by is not None:
                row['interrupted_by'] = interrupted_by
            if failure:
                row['failure'] = _one_line(failure)
        try:
            self.update(change)
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE.discard(self.token)


def run_in_background(job, coro, *, name):
    """Run a crawl's coroutine as a retained background task that holds
    *job*'s claim (:meth:`_CrawlJob.held_by`): every surface that starts a
    crawl in the background starts it here."""
    from kazma_core.background import spawn_background

    return job.held_by(spawn_background(coro, name=name))


async def stop(job_id, *, wait_s=5.0):
    """Stop a crawl as its owner's Stop (long tasks, part 3d).

    A background crawl runs in this process as the task ``kb-crawl:<id>``
    (the Knowledge route). That task is cancelled and waited for at most
    *wait_s* (``cancel_and_wait``); its own clean-up ends the row
    ``interrupted``, and the row is then marked ``interrupted_by: stopped``,
    never ``process_ended``, so it does not resume on its own at the next
    start (:func:`auto_resume_due`). True when the crawl no longer runs;
    False when its task did not end in time, or the row still runs with no
    task here (another process owns it: nothing was stopped)."""
    from kazma_core.background import background_tasks
    from kazma_core.bounded_cancel import cancel_and_wait

    name = f"kb-crawl:{job_id}"
    ended = True
    for task in [t for t in background_tasks() if t.get_name() == name and not t.done()]:
        ended = await cancel_and_wait(task, what=f"crawl {job_id}", timeout=wait_s) and ended
    if not ended:
        return False

    def change(row):
        if row is None:
            return True
        # A crawl whose task ended before it ran (its clean-up never ran)
        # holds no live claim: it is settled here as the owner's Stop.
        if row['status'] == 'running' and not _recover_row(row, time.time()):
            return False
        if row['status'] == 'interrupted':
            row['interrupted_by'] = 'stopped'
        return True

    return bool(await call(_mutate_job, job_id, change))


def _process_is_ending():
    """True once the server began its shutdown (``kazma_core.shutdown``)."""
    from kazma_core.shutdown import is_shutting_down

    return is_shutting_down()


#: Pages a report lists, newest last.
_REPORT_PAGES = 1000


def page_outcomes(row):
    """Each page's outcome for the report: the page, what happened, why.

    ``outcome`` is ``ingested`` / ``unchanged`` / ``excluded`` / ``removed``
    / ``failed`` / ``uncertain`` / ``pending``; ``reason`` is
    ``page_outcome``'s code. ``removed``: the library held the page, the site
    no longer has it, and its text left the library.
    """
    names = {'completed': 'ingested', 'ambiguous': 'uncertain', 'running': 'pending'}
    out = []
    for page in row['pages'][-_REPORT_PAGES:]:
        outcome = names.get(page['status'], page['status'])
        if outcome == 'ingested' and page.get('unchanged'):
            outcome = 'unchanged'
        if page.get('removed'):
            outcome = 'removed'
        out.append({'url': page['url'], 'outcome': outcome, 'reason': page.get('reason', ''),
                    'error': str(page.get('error') or '')[:300]})
    return out


#: The crawl target (2026-10-31): of every page a Knowledge crawl reached,
#: this share ends stored (ingested or unchanged) or kept out by a rule.
PAGE_TARGET = 0.99
#: The outcomes the target counts as handled (a page the site removed and
#: the library let go of is handled as much as one a rule kept out).
_HANDLED = ('ingested', 'unchanged', 'excluded', 'removed')


def outcome_summary(libraries=None):
    """Every retained, finished Knowledge crawl's pages by outcome and by
    reason, and the share handled (the Dashboard, /metrics, the guide).
    *libraries*, when given, holds it to the crawls of those libraries (a
    space's, Spaces S1-13)."""
    from collections import Counter

    rows = [row for row in _read()[1].values()
            if row.get('kind', 'site') in _KB_KINDS and row['status'] in _TERMINAL
            and (libraries is None or row.get('library_id') in libraries)]
    statuses, outcomes, reasons = Counter(), Counter(), Counter()
    for row in rows:
        statuses[row['status']] += 1
        for page in page_outcomes(row):
            outcomes[page['outcome']] += 1
            if page['outcome'] not in ('ingested', 'unchanged'):
                reasons[(page['outcome'], page['reason'] or 'other')] += 1
    total = sum(outcomes.values())
    handled = sum(outcomes[name] for name in _HANDLED)
    return dict(crawls=len(rows), statuses=dict(statuses), pages=total, outcomes=dict(outcomes),
                reasons=[dict(outcome=outcome, reason=reason, pages=count)
                         for (outcome, reason), count in reasons.most_common()],
                rate=round(handled / total, 4) if total else None, target=PAGE_TARGET)


def metric_lines():
    """Prometheus gauges of :func:`outcome_summary` (``/metrics``)."""
    summary = outcome_summary()
    lines = [
        "# HELP kazma_kb_crawl_pages Pages of the retained Knowledge crawls, by outcome",
        "# TYPE kazma_kb_crawl_pages gauge",
        *(f'kazma_kb_crawl_pages{{outcome="{name}"}} {count}' for name, count in sorted(summary['outcomes'].items())),
        "# HELP kazma_kb_crawl_page_reasons Pages not stored, by outcome and reason",
        "# TYPE kazma_kb_crawl_page_reasons gauge",
        *(f'kazma_kb_crawl_page_reasons{{outcome="{r["outcome"]}",reason="{r["reason"]}"}} {r["pages"]}'
          for r in summary['reasons']),
    ]
    if summary['rate'] is not None:
        lines += ["# HELP kazma_kb_crawl_page_handled_ratio Share of pages stored or kept out by a rule "
                  f"(target {PAGE_TARGET})",
                  "# TYPE kazma_kb_crawl_page_handled_ratio gauge",
                  f"kazma_kb_crawl_page_handled_ratio {summary['rate']}"]
    return lines


_FAILURE_MAX = 300


def _one_line(text):
    """The first line of *text*, without an ``Error:`` prefix, secrets
    redacted, at most ``_FAILURE_MAX`` characters."""
    from kazma_core.errors import redact_secrets

    line = next((part.strip() for part in str(text).splitlines() if part.strip()), '')
    if line.lower().startswith('error:'):
        line = line[len('error:'):].strip()
    line = redact_secrets(line)
    return line if len(line) <= _FAILURE_MAX else line[:_FAILURE_MAX - 1].rstrip() + '…'


def failure_reason(row):
    """Why a job that did not finish well ended, in one line ('' if unknown).

    The one answer for the Running work card, the run incidents and their
    chat cards: a pipeline counting "0 failed, 0 uncertain" over a run that
    failed because the search found no addresses said nothing (live
    2026-11-05). In order: the reason the job recorded when it finished, an
    interruption, a stage that failed, a crawl's error message, then its
    page counts.
    """
    if row.get('failure'):
        return str(row['failure'])
    if row.get('status') == 'interrupted':
        if row.get('interrupted_by') == 'site_refusing':
            return refusal_text(row)
        if row.get('interrupted_by') == 'feature_off':
            return ('Knowledge is off for the person this crawl is for; '
                    'it waits for a Resume once the admin turns it on (Settings → People)')
        return ('Kazma restarted while it ran' if row.get('interrupted_by') == 'process_ended'
                else 'Stopped before it finished')
    for key, effect in (row.get('effects') or {}).items():
        if effect.get('status') == 'failed':
            return f"Stage {key} failed ({effect.get('error') or 'error'})"
    progress = row.get('progress') or {}
    if progress.get('phase') == 'error' and progress.get('message'):
        return _one_line(progress['message'])
    counts = _summary_counts(row)
    if counts['failed'] or counts['ambiguous']:
        return f"{counts['failed']} failed, {counts['ambiguous']} uncertain"
    return ''


#: How each class of refusal reads in the crawl's one-line reason.
_REFUSAL_WORDS = {'bot_wall': 'a bot check', 'http_error': 'an HTTP refusal',
                  'server_error': 'a server error', 'network': 'a failed connection'}


def refusal_text(row):
    """Why a crawl a refusing site stopped (``interrupted_by: site_refusing``)."""
    refusal = row.get('refusal') or {}
    words = _REFUSAL_WORDS.get(refusal.get('reason'), 'a refusal')
    return (f"The site refused {refusal.get('pages', 0)} pages in a row ({words}); the crawl stopped. "
            "Resume continues with the pages not reached.")


def stop_refused(job, reason, pages):
    """Record that the site refused *pages* pages in a row (class *reason*):
    the pages not reached keep ``pending`` with the reason
    ``site_refusing``, for Resume. The caller ends the job ``interrupted``
    with ``interrupted_by='site_refusing'``."""
    def change(row):
        row['refusal'] = {'reason': str(reason)[:40], 'pages': int(pages)}
        for page in row['pages']:
            if page['status'] == 'pending':
                page['reason'] = 'site_refusing'
    job.update(change)


def _summary_counts(row):
    if row.get('kind') != 'research_pipeline':
        return dict(discovered=len(row['pages']), fetched=row['fetched'], failed=row['failed'],
                    ambiguous=sum(page['status'] == 'ambiguous' for page in row['pages']))
    effects = row.get('effects', {})
    sources = [effect for key, effect in effects.items() if key.startswith('acquire:')]
    return dict(discovered=len(sources),
        fetched=sum(effect['status'] == 'completed' and bool((effect.get('receipt') or {}).get('ok')) for effect in sources),
        failed=sum(effect['status'] == 'failed' for effect in effects.values())
               + sum(effect['status'] == 'completed' and (effect.get('outcome_ok') is False
                     or (effect.get('receipt') or {}).get('ok') is False) for effect in sources),
        ambiguous=sum(effect['status'] == 'ambiguous' for effect in effects.values()))


def inspect_jobs(job_id=None, *, within=None):
    """One job's row (*job_id*; None when there is none) or every job's
    summary. *within* is the set of job ids the caller may see
    (:func:`jobs_here`): a job outside it is one that does not exist. None
    reads every job -- the install's own work, which its caller declares
    (``tests/test_crawl_jobs_by_space.py``)."""
    try:
        jobs = _read()[1]
        if within is not None:
            jobs = {key: row for key, row in jobs.items() if key in within}
        if job_id is not None:
            row = jobs.get(job_id)
            if row is None:
                return None
            row.pop('claim', None)
            row.pop('owner', None)
            return row
        return [{'job_id': row['job_id'], 'library_id': row['library_id'], 'kind': row.get('kind', 'site'), 'status': row['status'],
            **_summary_counts(row),
            'updated_at': row['updated_at']} for row in jobs.values()]
    except _storage_failures() as exc:
        raise _storage_error() from exc


def jobs_here():
    """The ids of the journal's jobs the bound space may see once Spaces is
    enforced; None while it is not (the journal is the install's, S1-13).

    A job stamped with its space (``space``: every job started once Spaces
    is enforced, S2-08) is that space's. One from before: a research job by
    the working folder it was started in -- a sandboxed space's folder is
    its own alone -- and a Knowledge crawl by its library. With no space
    bound, none. The research routes kept this rule for themselves until
    2026-12, while the readiness route and tool listed every space's jobs
    and read any job by its id. Blocking (the journal, the workspace, the
    Knowledge store)."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if not spaces_enforced():
        return None
    bound = current_scope()
    space = bound.space_id if bound is not None else ''
    if not space:
        return frozenset()
    try:
        jobs = _read()[1]
    except _storage_failures() as exc:
        raise _storage_error() from exc
    mine = {key for key, row in jobs.items() if row.get('space') == space}
    older = {key: row for key, row in jobs.items() if not row.get('space')}
    return frozenset(mine | _older_jobs_here(older)) if older else frozenset(mine)


def _older_jobs_here(rows):
    """Which of *rows* (jobs with no space stamped) are the bound space's:
    a research job by its working folder, a Knowledge crawl by its library."""
    from pathlib import Path

    from kazma_core.stores.knowledge import get_knowledge_store
    from kazma_core.workspace.binding import resolve_active_root

    here = resolve_active_root().resolve()
    libraries = None
    found = set()
    for key, row in rows.items():
        folder = (row.get('policy') or {}).get('workspace')
        if isinstance(folder, str) and folder:
            try:
                if Path(folder).resolve() == here:
                    found.add(key)
            except (OSError, RuntimeError):
                continue
            continue
        if libraries is None:
            libraries = {lib['id'] for lib in get_knowledge_store().list_libraries(include_archived=True)}
        if row.get('library_id') in libraries:
            found.add(key)
    return found


def _space_share():
    """``(space, shares)`` a new crawl is counted against: the bound space
    and ``(how many crawls it may run at once, how many its person may)``
    (``spaces.fairness.shares``), or ``("", None)`` while the install does
    not enforce Spaces. Blocking (the identity store)."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if not spaces_enforced():
        return '', None
    from kazma_core.spaces.fairness import shares

    bound = current_scope()
    space = bound.space_id if bound is not None else ''
    return space, shares('crawls', space)


def _a_running_crawl_of(row, space_id):
    """A running crawl of *space_id*: a research run's journal row is its
    research run's, counted in that share, never a crawl's."""
    return (row['status'] == 'running' and row.get('space') == space_id
            and row.get('kind', 'site') != 'research_pipeline')


def running_for(space_id, account):
    """Running Knowledge jobs belonging to this person in this space only."""
    return [key for key, row in _read()[1].items()
            if _a_running_crawl_of(row, space_id) and row.get("asker") == account]


def running_in(space_id):
    """How many crawls *space_id* runs now (the journal's rows that name it)."""
    return sum(1 for row in _read()[1].values() if _a_running_crawl_of(row, space_id))


def active_for_library(library_id, snapshot=None):
    """Refuse a delete during a crawl. Under the library closure also
    capture the jobs to remove, distinguishing later reuse of a job id."""
    rows = [row for row in _read()[1].values() if row['library_id'] == library_id
            and row.get('kind', 'site') in _KB_KINDS]
    if snapshot is not None:
        snapshot.update((row['job_id'], row['created_at']) for row in rows)
    return [row['job_id'] for row in rows if row['status'] == 'running']


def recover():
    """Reconcile dead owners; live processes remain exclusive owners."""
    _mutate(_recover)


#: How recent a crawl a restart cut off may be to resume on its own. Older,
#: the owner decides (the Knowledge page's Resume).
AUTO_RESUME_WITHIN_S = 24 * 3600
#: How many times a crawl resumes on its own within :data:`AUTO_RESUME_WITHIN_S`
#: (2026-11-13). Once was not enough: a Windows update restarts the machine
#: twice, and the second restart left the crawl waiting for Resume.
AUTO_RESUMES_PER_DAY = 3


def _settled_pages(row):
    """The pages a crawl has finished with -- stored, kept out, removed or
    failed: what grows while it makes progress."""
    return sum(page['status'] in ('completed', 'excluded', 'failed') for page in row.get('pages', ()))


def _auto_resumes(row, now):
    """This crawl's automatic resumes in the last day, oldest first. A row
    from before the count (``auto_resumed: true``) resumed once, with its
    progress then unknown."""
    entries = row.get('auto_resumes')
    if entries is None:
        entries = [{'at': float(row.get('updated_at') or 0), 'settled': -1}] if row.get('auto_resumed') else []
    return [entry for entry in entries if now - float(entry['at']) <= AUTO_RESUME_WITHIN_S]


def auto_resume_due(row, now=None):
    """A Knowledge crawl a restart cut off, recently: it resumes at the next
    start on its own, up to :data:`AUTO_RESUMES_PER_DAY` times a day, each
    time only if it settled more pages since its last automatic resume (a
    crawl that dies on the same page every time waits for the owner). A
    crawl the owner stopped, an older one, a research crawl, or one a site
    refused (``site_refusing``) are not."""
    now = time.time() if now is None else now
    if not (row.get('status') == 'interrupted' and row.get('interrupted_by') == 'process_ended'
            and row.get('kind', 'site') in _KB_KINDS and _resume_until(row) is not None
            and now - float(row.get('updated_at') or 0) <= AUTO_RESUME_WITHIN_S):
        return False
    history = _auto_resumes(row, now)
    if len(history) >= AUTO_RESUMES_PER_DAY:
        return False
    return not history or _settled_pages(row) > int(history[-1]['settled'])


def claim_auto_resume(job_id):
    """Count a due crawl's automatic resume, with its progress at that
    moment (compare-and-set): two starts never resume it twice."""
    def change(row):
        now = time.time()
        if row is None or not auto_resume_due(row, now):
            return False
        history = _auto_resumes(row, now)
        history.append({'at': now, 'settled': _settled_pages(row)})
        row['auto_resumes'] = history[-AUTO_RESUMES_PER_DAY:]
        row.pop('auto_resumed', None)
        # A changed row: if the resume is refused, the monitor reports the
        # crawl interrupted (an older row would read as quiet history).
        row['updated_at'] = now
        return True
    return _mutate_job(job_id, change)


def purge_terminal(*, kinds=None, include_interrupted=False):
    """The operator's purge: remove this install's finished jobs (of
    *kinds*, every kind when None). Never an active one, and a job waiting
    for Resume only when *include_interrupted* (the operator's explicit
    discard). Returns how many."""
    now = time.time()

    def change(jobs):
        gone = [key for key, row in jobs.items() if row['status'] in _TERMINAL
                and (include_interrupted or not _waits_for_resume(row, now))
                and (kinds is None or row.get('kind', 'site') in kinds)]
        for key in gone:
            del jobs[key]
        return len(gone)
    return _mutate(change)


def forget_space(space):
    """Erase even orphaned crawls on retry, after the library rows are gone."""
    from kazma_core.stores.knowledge import library_of_space

    def change(jobs):
        gone = [key for key, row in jobs.items()
                if row.get('space') == space or (not row.get('space')
                    and row.get('kind', 'site') in _KB_KINDS and library_of_space(row['library_id'], space))]
        _recover({key: jobs[key] for key in gone})
        if any(jobs[key]['status'] == 'running' for key in gone):
            raise AcquisitionError(FetchErrorCode.POLICY, 'A crawl is still running in the space.')
        for key in gone:
            del jobs[key]
        return len(gone)
    return _mutate(change)


def _library_jobs(jobs, library_id, snapshot):
    return {key: row for key, row in jobs.items()
            if row['library_id'] == library_id and row.get('kind', 'site') in _KB_KINDS
            and (snapshot is None or snapshot.get(key) == row['created_at'])}


def library_jobs_remain(library_id, snapshot, made_now):
    """Read back from storage after purge. An older debt without a
    snapshot cannot vouch for an unbound job after library id reuse."""
    if snapshot == {}:
        return False
    jobs = _library_jobs(_read()[1], library_id, snapshot)
    if snapshot is not None:
        return bool(jobs)
    now = made_now()
    return any(not now or row.get('generation') != now for row in jobs.values())


def forget_library(library_id, *, made_now=None, snapshot=None):
    """A deleted Knowledge library's finished crawls leave the journal.

    Nothing can resume them (the resume route refuses a library that is
    gone), so kept they only paged "explicit recovery required" for a
    library the owner had deleted (live 2026-11-05). A running crawl is
    never removed: the delete refuses while one runs. Returns how many.

    A deletion snapshot identifies even unbound legacy jobs. Without
    one, protect unbound jobs while a library exists (monitor and older
    removal obligations). Always protect the current generation."""
    def change(jobs):
        now = made_now() if made_now is not None else None
        candidates = _library_jobs(jobs, library_id, snapshot)
        gone = [key for key, row in candidates.items()
                if now is None or (row.get('generation') != now
                                   and (snapshot is not None or row.get('generation')))]
        if any(jobs[key]['status'] == 'running' for key in gone):
            raise CrawlLibraryBusy(library_id)
        for key in gone:
            del jobs[key]
        return len(gone)
    return _mutate(change)


def projection(job_id, *, within=None):
    """What a job shows: its seed, pages, policy and usage. *within* as in
    :func:`inspect_jobs`: a job outside it is None, as an unknown one."""
    from kazma_core.web_acquire import accounting, credits

    row = inspect_jobs(job_id, within=within)
    if row is None:
        return None
    pipeline = row.get('kind') == 'research_pipeline'
    effects = row.get('effects', {}) if pipeline else {}
    pages = [effect for key, effect in effects.items() if key.startswith('acquire:')] if pipeline else row['pages']
    ambiguous = [page for page in pages if page['status'] == 'ambiguous']
    blocked = _resume_blocked(row)
    resume_until = _resume_until(row)
    stages = {state: sum(effect['status'] == state for effect in effects.values())
              for state in ('running', 'completed', 'failed', 'ambiguous')}
    fetched = sum(page['status'] == 'completed' and bool((page.get('receipt') or {}).get('ok'))
                  for page in pages) if pipeline else row['fetched']
    failed = _summary_counts(row)['failed'] if pipeline else row['failed']
    recent = next((page['receipt'] for page in reversed(pages) if page.get('receipt') is not None), None)
    allowance = accounting.snapshot(job_id) if row['policy'].get('mode') == 'local_first_with_remote_fallback' else None
    status = row['status']
    phase = row['progress'].get('phase', 'starting') if status == 'running' else {
        'completed': 'done', 'partial': 'done', 'failed': 'error', 'interrupted': 'interrupted'}[status]
    return {**row['progress'], **next_pages(row), 'job_id': job_id, 'library_id': row['library_id'], 'url': row['seed'], 'kind': row.get('kind', 'site'),
        'phase': phase, 'fetched': fetched, 'failed': failed + len(ambiguous),
        'excluded': 0 if pipeline else row.get('excluded', 0),
        'removed': 0 if pipeline else row.get('removed', 0),
        'notes': list(row.get('notes', [])),
        'pages': [] if pipeline else page_outcomes(row),
        'ingested': row['ingested'], 'skipped': row['skipped'], 'discovered': len(pages),
        'resume_available': resume_until is not None, 'finished_at': None if status == 'running' else row['updated_at'],
        'resume_until': resume_until,
        'acquisition': {'durable': True, 'status': status, 'policy': row['policy'],
            'scope': 'this_install',
            'discovery_ambiguous': len((row.get('discovery') or {}).get('ambiguous', [])),
            'metadata_ambiguous': sum(record['status'] == 'ambiguous' for record in row.get('metadata', {}).values()),
            'discovery_limited': bool(row.get('metadata_limited') or (row.get('discovery') or {}).get('limited')),
            'pending': sum(page['status'] == 'pending' for page in pages),
            'ambiguous': stages['ambiguous'] if pipeline else len(ambiguous),
            **({'stages': stages, 'resume_blocked_stages': blocked,
                'resume_tool': 'run_research_pipeline', 'unstarted_stage_count': None} if pipeline else {}),
            'last_receipt': recent, 'usage': allowance.get('provider_usage') if allowance else None, 'credits': None,
            'provider_balances': credits.snapshot(),
            'allowances': allowance},
        'message': ('Research resume refused: a required stage is failed or uncertain.' if blocked else
                    'Research interrupted; explicit resume reuses verified stages and skips uncertain sources.')
            if pipeline and status == 'interrupted' else
            refusal_text(row) if status == 'interrupted' and row.get('interrupted_by') == 'site_refusing' else
            'Crawl interrupted; resume continues pending pages and retries uncertain Knowledge pages.'
            if resume_until is not None else row['progress'].get('message', '')}
