"""Durable, finite remote request allowances; never inferred provider charges.

Reservations precede dispatch and are never refunded. A missing completion
means unknown, including cancellation, process death and failed persistence.
Daily/job counters survive clipping of the bounded recent-attempt history.

Each reservation counts, in one transaction, against the install's UTC day,
its job, its provider's UTC day and its space's UTC day (``scoped``): one
space or one provider spending its day leaves the others theirs when the
operator narrows those two limits, and a refusal names the allowance that
ran out. Local acquisition is never refused by an allowance.

A provider's or space's row counts only on its own day: rows of a day that
is over go first. The registry is bounded (``_MAX_SCOPED``) and never makes
room by dropping today's spending: past it, a new provider or space is
refused (the install's day is still counted), and a refused request adds
no row.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import math
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from functools import wraps

from kazma_core.config_availability import _storage_failures
from kazma_core.web_acquire.durable_state import refuse_vaulted
from kazma_core.web_acquire.result import AcquisitionError, FetchErrorCode
from kazma_core.web_acquire import provider_usage

_KEY, _REV, _CATEGORY = 'acquisition.allowances', 'acquisition.allowances_revision', 'acquisition_allowances'
_scope = ContextVar('remote_acquisition_allowance_scope', default=None)
_RETENTION, _MAX_JOBS, _MAX_RECENT, _MAX_BYTES = 31 * 86400, 4096, 256, 4 * 1024**2
#: Per-provider and per-space day rows kept (``scoped``): today's, and of
#: today's only those that spent (an unused one makes room first).
_MAX_SCOPED = 2048
_GROUPS = frozenset({'days', 'jobs', 'recent', 'balances', 'scoped'})


@contextmanager
def remote_scope(job_id=None, started_at=None):
    """Nested page/browser/search work shares the caller's finite allowance."""
    value = _scope.get() or (job_id or uuid.uuid4().hex, started_at or time.time())
    token = _scope.set(value)
    try:
        yield
    finally:
        _scope.reset(token)


def remote_job(function):
    @wraps(function)
    async def run(*args, **kwargs):
        with remote_scope():
            return await function(*args, **kwargs)
    return run


def limits():
    try:
        job = int(os.environ.get('KAZMA_REMOTE_JOB_REQUESTS', '256'))
        day = int(os.environ.get('KAZMA_REMOTE_DAY_REQUESTS', '1024'))
        if not 0 <= job <= 1024 or not 0 <= day <= 4096:
            raise ValueError
        return job, day
    except ValueError:
        raise AcquisitionError(FetchErrorCode.POLICY,
            'Remote request limits must be integers: job 0–1024, UTC day 0–4096. No remote request was dispatched.') from None


def _scoped_limits(day_limit):
    """``(per provider, per space)`` requests a UTC day: the install's day
    unless narrowed (``KAZMA_REMOTE_PROVIDER_DAY_REQUESTS``,
    ``KAZMA_REMOTE_SPACE_DAY_REQUESTS``, 0-4096). Never wider than the
    install's day: that cap is counted too."""
    out = []
    for name in ('KAZMA_REMOTE_PROVIDER_DAY_REQUESTS', 'KAZMA_REMOTE_SPACE_DAY_REQUESTS'):
        raw = (os.environ.get(name) or '').strip()
        try:
            value = day_limit if not raw else int(raw)
            if not 0 <= value <= 4096:
                raise ValueError
        except ValueError:
            raise AcquisitionError(FetchErrorCode.POLICY,
                f'{name} must be an integer 0–4096. No remote request was dispatched.') from None
        out.append(min(value, day_limit))
    return tuple(out)


def _space_now():
    """The space a reservation is counted in: the bound space once Spaces is
    enforced, else none (the install's day is then the only space's)."""
    from kazma_core.spaces.scope import current_scope, spaces_enforced

    if not spaces_enforced():
        return ''
    bound = current_scope()
    return str(bound.space_id) if bound is not None and bound.space_id else ''


def _scoped_key(day, kind, name):
    return f'{day}|{kind}|{name}'


def _expire(state, now, day):
    """Drop what can never count again: days and jobs past retention, and
    provider and space rows of a UTC day that is over."""
    for group in ('days', 'jobs', 'scoped'):
        state[group] = {key: row for key, row in state[group].items() if now - row['created'] < _RETENTION}
    state['scoped'] = {key: row for key, row in state['scoped'].items() if key.split('|', 1)[0] >= day}


def _make_room(scoped, needed):
    """Room for *needed* new provider/space rows of today, made only from
    today's rows that never spent; None when there is room, else the
    refusal. Today's spending is never dropped: a dropped row would let its
    provider or space spend its day again."""
    short = len(scoped) + needed - _MAX_SCOPED
    if short <= 0:
        return None
    unused = sorted((key for key, row in scoped.items() if row['reserved'] == 0), key=lambda key: scoped[key]['created'])
    if len(unused) < short:
        return AcquisitionError(FetchErrorCode.LIMIT,
            f'The remote allowance registry is full: {len(scoped)} providers and spaces spent requests today '
            '(UTC). Remote dispatch for a new provider or space is refused until the next UTC day; local '
            'acquisition continues.')
    for key in unused[:short]:
        del scoped[key]
    return None


def account_fingerprint(provider, credential):
    return hashlib.sha256((provider + '\0' + credential).encode()).hexdigest()[:24]


def _storage_error():
    return AcquisitionError(FetchErrorCode.STORAGE,
        'Remote allowance ledger unavailable; remote dispatch refused. Check the settings database.')


def _read():
    from kazma_core import config_store

    store = config_store.get_config_store()
    if not isinstance(store, config_store.ConfigStore):
        raise _storage_error()
    data = store.get_category(_CATEGORY)
    state, revision = data.get(_KEY, {'days': {}, 'jobs': {}, 'recent': [], 'balances': {}}), data.get(_REV, 0)
    if isinstance(state, dict):
        state.setdefault('balances', {})  # first ledger version had no balance cache
        state.setdefault('scoped', {})  # nor per-provider and per-space days
    if (not isinstance(state, dict) or set(state) != _GROUPS
            or type(revision) is not int or revision < 0 or not _valid(state)):
        raise _storage_error()
    return store, copy.deepcopy(state), revision


def _valid(state):
    if (not isinstance(state['days'], dict) or len(state['days']) > 32
            or not isinstance(state['jobs'], dict) or len(state['jobs']) > _MAX_JOBS
            or not isinstance(state['balances'], dict) or len(state['balances']) > 16
            or not isinstance(state['scoped'], dict) or len(state['scoped']) > _MAX_SCOPED
            or any(not isinstance(key, str) or len(key) > 200 for key in state['scoped'])
            or not isinstance(state['recent'], list) or len(state['recent']) > _MAX_RECENT):
        return False
    for row in list(state['days'].values()) + list(state['jobs'].values()) + list(state['scoped'].values()):
        if (not isinstance(row, dict) or any(type(row.get(key)) is not int or row[key] < 0
                for key in ('reserved', 'limit')) or type(row.get('created')) not in (int, float)
                or not math.isfinite(row['created']) or row['reserved'] > 4096 or row['limit'] > 4096):
            return False
    if any(not _valid_balance(row) for row in state['balances'].values()):
        return False
    return all(isinstance(row, dict) and isinstance(row.get('id'), str)
        and row.get('state') in {'unknown', 'response_received'} and type(row.get('units')) is int
        and row['units'] > 0 and (row.get('provider_usage') is None or
            row.get('provider') == 'jina' and provider_usage._valid(row['provider_usage'])) for row in state['recent'])


def _valid_balance(row):
    return (isinstance(row, dict) and isinstance(row.get('claim'), str)
        and type(row.get('attempted_at')) in (int, float) and math.isfinite(row['attempted_at'])
        and (row.get('observed_at') is None or type(row['observed_at']) in (int, float) and math.isfinite(row['observed_at']))
        and row.get('status') in {'refreshing', 'observed', 'unavailable'}
        and (row.get('remaining') is None or type(row['remaining']) in (int, float) and math.isfinite(row['remaining'])))


def _read_evidence():
    try:
        return _read()[1]
    except _storage_failures() as exc:
        raise _storage_error() from exc
    except (ValueError, TypeError) as exc:
        raise _storage_error() from exc


def _mutate(change):
    from kazma_core.config_store import ConfigRevisionConflict

    try:
        for _ in range(8):
            store, state, revision = _read()
            answer = change(state)
            if not _valid(state) or len(json.dumps(state, ensure_ascii=True)) > _MAX_BYTES:
                raise AcquisitionError(FetchErrorCode.LIMIT, 'Remote allowance ledger reached its storage limit; dispatch refused.')
            items = [(_KEY, state, _CATEGORY), (_REV, revision + 1, _CATEGORY)]
            refuse_vaulted(items)
            try:
                store.batch_set(items, expected=(_REV, revision))
                return answer
            except ConfigRevisionConflict:
                continue
        raise AcquisitionError(FetchErrorCode.LIMIT, 'Remote allowance ledger is busy; dispatch refused.', transient=True)
    except _storage_failures() as exc:
        raise _storage_error() from exc
    except (ValueError, TypeError) as exc:
        raise _storage_error() from exc


def reserve(provider, account, *, units=1):
    """Reserve a request or a proven upper bound before any remote effect."""
    from kazma_core.web_acquire import crawl_jobs
    from kazma_core.web_acquire.policy import acquisition_policy

    financial_cap = os.environ.get('KAZMA_ACQUISITION_MAX_COST_USD')
    if financial_cap is not None:
        from decimal import Decimal, InvalidOperation
        try:
            cap = Decimal(financial_cap)
            if not cap.is_finite() or cap < 0:
                raise InvalidOperation
        except InvalidOperation:
            raise AcquisitionError(FetchErrorCode.POLICY, 'Invalid acquisition financial cap; remote dispatch refused.') from None
        raise AcquisitionError(FetchErrorCode.POLICY, 'A financial cap was requested, but this service has no verified per-request monetary upper bound. Remote dispatch refused; use local extraction or provider-enforced spending controls.')
    if provider not in {'proxy', 'firecrawl', 'jina', 'tavily'} or type(units) is not int or not 1 <= units <= 6:
        raise AcquisitionError(FetchErrorCode.POLICY, 'Invalid remote allowance request; dispatch refused.')
    if not acquisition_policy().permits(provider):
        raise AcquisitionError(FetchErrorCode.POLICY, 'Remote service refused by acquisition policy.')
    if not isinstance(account, str) or len(account) != 24 or any(c not in '0123456789abcdef' for c in account):
        raise AcquisitionError(FetchErrorCode.POLICY, 'Invalid remote account identity; dispatch refused.')
    job = crawl_jobs.current_crawl.get()
    identity, started = (job.job_id, job.created_at) if job else (_scope.get() or (uuid.uuid4().hex, time.time()))
    now = time.time()
    if not isinstance(identity, str) or len(identity) > 200 or not 0 <= now - started < _RETENTION:
        raise AcquisitionError(FetchErrorCode.POLICY, 'Remote job allowance expired or invalid; start a new job.')
    job_limit, day_limit = limits()
    provider_limit, space_limit = _scoped_limits(day_limit)
    space = _space_now()
    day = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    reservation = uuid.uuid4().hex
    def change(state):
        _expire(state, now, day)
        if identity not in state['jobs'] and len(state['jobs']) >= _MAX_JOBS:
            raise AcquisitionError(FetchErrorCode.LIMIT, 'Remote job allowance registry is full; dispatch refused.')
        # Each allowance this request counts against, and how a refusal
        # names it: the install's day, the job, the provider's day, the
        # space's day (one transaction: all or none are counted).
        wanted = [('days', day, day_limit, started, "the install's {limit} requests for today (UTC) are reserved"),
                  ('jobs', identity, job_limit, started, "this job's {limit} requests are reserved"),
                  ('scoped', _scoped_key(day, 'provider', provider), provider_limit, now,
                   f"the {provider} allowance of {{limit}} requests for today (UTC) is reserved")]
        if space:
            wanted.append(('scoped', _scoped_key(day, 'space', space), space_limit, now,
                           "this space's {limit} requests for today (UTC) are reserved"))
        rows = []
        for group, key, cap, created, _words in wanted:
            row = state[group].get(key)
            if row is None:  # added only once the request is admitted
                row = dict(created=now if group == 'days' else created, reserved=0, limit=cap)
            row['limit'] = min(row['limit'], cap)  # a policy change cannot widen an active allowance
            rows.append(row)
        spent = next((words.format(limit=row['limit']) for row, (*_rest, words) in zip(rows, wanted, strict=True)
                      if row['reserved'] + units > row['limit']), None)
        if spent is not None:
            # Commit narrowed caps even when this dispatch is denied. Raising
            # inside change would discard them and permit a later widening.
            return AcquisitionError(FetchErrorCode.LIMIT,
                f'Remote request allowance exhausted: {spent}. Remote dispatch refused; local acquisition '
                'continues. Reserved requests include failed/uncertain attempts; provider credits are separate.')
        full = _make_room(state['scoped'], sum(group == 'scoped' and key not in state['scoped']
                                               for group, key, *_rest in wanted))
        if full is not None:
            return full
        for (group, key, *_rest), row in zip(wanted, rows, strict=True):
            state[group][key] = row
            row['reserved'] += units
        state['recent'].append(dict(id=reservation, job_id=identity, provider=provider, account=account,
            units=units, created=now, state='unknown', http_status=None, provider_usage=None, provider_credits=None))
        state['recent'] = state['recent'][-_MAX_RECENT:]
        return reservation
    outcome = _mutate(change)
    if isinstance(outcome, AcquisitionError):
        raise outcome
    return outcome


def _response_received(reservation, status, *, usage=None):
    if type(status) is not int or not 100 <= status <= 599:
        raise AcquisitionError(FetchErrorCode.PROVIDER_RESPONSE, 'Invalid remote response status.')
    if usage is not None and not provider_usage._valid(usage):
        raise AcquisitionError(FetchErrorCode.PROVIDER_RESPONSE, 'Invalid provider usage observation.')
    def change(state):
        row = next((row for row in state['recent'] if row['id'] == reservation), None)
        if row is not None:
            row.update(state='response_received', http_status=status, provider_usage=usage)
    _mutate(change)


def record_response(reservation, status):
    """Record the HTTP status a reserved request got (a request made outside
    an httpx client of this process: the search worker's Tavily call)."""
    _response_received(reservation, status)


def snapshot(job_id=None):
    """Read local evidence only: no provider call or estimated credit balance."""
    state = _read_evidence()
    day = datetime.now(timezone.utc).date().isoformat()
    recent = [row for row in state['recent'] if job_id is None or row['job_id'] == job_id]
    today = {kind: {key.split('|', 2)[2]: row['reserved'] for key, row in state['scoped'].items()
                    if key.startswith(f'{day}|{kind}|')} for kind in ('provider', 'space')}
    job_limit, day_limit = limits()
    provider_limit, space_limit = _scoped_limits(day_limit)
    return dict(unit='reserved_request_upper_bound',
        limits=dict(job=job_limit, utc_day=day_limit, provider_day=provider_limit, space_day=space_limit),
        provider_reserved=today['provider'], space_reserved=today['space'],
        day=day, day_reserved=state['days'].get(day, {}).get('reserved', 0),
        job_reserved=state['jobs'].get(job_id, {}).get('reserved') if job_id else None,
        day_limit=state['days'].get(day, {}).get('limit', limits()[1]),
        job_limit=state['jobs'].get(job_id, {}).get('limit', limits()[0]) if job_id else None,
        recent=recent, history_limit=_MAX_RECENT,
        provider_usage=provider_usage._summary([(row['id'], row.get('provider_usage')) for row in recent], complete=False),
        provider_credits=None)


def httpx_hooks(provider, credential, *, asynchronous):
    """Account redirects/retries individually, including proxy health probes."""
    account = account_fingerprint(provider, credential)
    def before(request):
        request.extensions['kazma_remote_reservation'] = reserve(provider, account)
    def after(response):
        usage = provider_usage._from_jina(response.headers) if provider == 'jina' else None
        _response_received(response.request.extensions['kazma_remote_reservation'], response.status_code, usage=usage)
    if not asynchronous:
        return {'request': [before], 'response': [after]}
    async def before_async(request):
        from kazma_core.web_acquire.crawl_jobs import call

        await call(before, request)
    async def after_async(response):
        from kazma_core.web_acquire.crawl_jobs import call

        await call(after, response)
    return {'request': [before_async], 'response': [after_async]}


def attach_hooks(kwargs, provider, credential, *, asynchronous):
    hooks = httpx_hooks(provider, credential, asynchronous=asynchronous)
    existing = kwargs.get('event_hooks') or {}
    kwargs['event_hooks'] = {key: hooks[key] + list(existing.get(key, [])) for key in hooks}
